"""Explicit, traceable access to the v013 vendor Steinmetz parameter dataset.

This module turns ``datasets/core_loss/steinmetz_parameters_v013.jsonl`` into a
read-only lookup + classical-Steinmetz calculation layer.  It is deliberately
conservative:

* **No default material.**  :func:`steinmetz_loss_density` requires an explicit
  ``material`` argument; nothing is auto-selected.
* **Read-only, no mutable global cache.**  :func:`load_steinmetz_records` parses
  the JSONL on every call, validates every row strictly and returns fresh
  dictionaries that keep all provenance fields.
* **Missing bounds are never coverage.**  A record only covers a queried
  frequency / flux-density / temperature condition when it actually declares
  the matching field or reference point.  Anything else is rejected unless the
  caller passes ``allow_extrapolation=True`` explicitly, in which case the
  result is flagged ``extrapolation=True`` and every reason is listed in
  ``warnings``.
* **Record semantics (as stored in the dataset):**

  - Ferroxcube workbook rows carry ``temperature_factor``
    (``k_SI(T) = Cm * (ct2*T_c^2 - ct1*T_c + ct0)``) and follow the workbook
    frequency rule ``f_min_hz <= f < f_max_hz``.  The vendor polynomial is
    evaluated at the requested temperature only inside a temperature bound: a
    recorded ``temperature_range_c`` when present, otherwise the conservative
    implementation default ``POLYNOMIAL_TEMPERATURE_BOUNDS_C`` (-40..200 degC),
    which is explicitly marked as an implementer boundary, NOT a vendor
    statement (v013 records no temperature range field).  Outside the bound a
    ``ValueError`` is raised unless ``allow_extrapolation=True``.
  - TDK PC95 datasheet rows have discrete temperatures (``temp_c``), a closed
    printed calculation range ``f_min_hz <= f <= f_max_hz`` and
    ``calculation_range_b_t`` (50-200 mT).  No temperature interpolation rule
    is defined, so the requested temperature must match a stored ``temp_c``.
  - TDK MDT (N87) rows have no frequency / flux-density range; they are tied to
    their recorded reference point (``reference_f_hz``, ``reference_b_t``,
    ``temp_c``) and only cover an exact reference-point query.  Their ``k`` is
    not printed by the tool; ``k_SI`` is derived from the printed ``P_vsin``
    with the tool formula and a warning is attached.

Additional transparency metadata / warnings (they do not change numeric
values or the existing rejection logic):

* overlapping declared frequency bands of same-material records (e.g. 3C98
  ``[100000, 100001)`` and ``[300000, 300001)`` Hz) are reported by
  ``find_steinmetz_records`` (``diagnostics.overlap`` + ``'overlap:'`` match
  warnings) and by ``steinmetz_loss_density`` (``'overlap:'`` warnings and
  ``conditions.frequency_overlap``) even when an explicit ``record_id`` is
  passed or only one record matches after filtering;
* gaps between same-material declared bands (e.g. the 1 Hz 3F36 gaps
  ``[499999, 500000)`` and ``[799999, 800000)`` Hz) are reported in
  ``diagnostics.frequency_gap`` / error notes / ``'gap:'`` warnings while the
  existing refusal/ambiguity logic is preserved unchanged;
* 1 Hz single-point/extension segments (3C94 row16, 3F4 row30) carry a
  dedicated warning; and the inferred lower flux-density floor 0 T for rows
  that only declare ``b_max_t`` (3F4) is labelled in
  ``conditions.record_b_range_basis`` as an implementation inference rather
  than a vendor-declared lower bound.

All returned values are *research-only reference estimates* (L0 numerical
work); the dataset rows are NOT validated design inputs and hardware remains
NOT_RELEASED.
"""

from __future__ import annotations

import copy
import datetime as _dt
import json
import math
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from planarmag.analytical.core_loss import volumetric_loss_steinmetz

__all__ = [
    "DATASET_RELATIVE_PATH",
    "DEFAULT_DATASET_PATH",
    "ALLOWED_VERIFICATION_STATUSES",
    "POLYNOMIAL_TEMPERATURE_BOUNDS_C",
    "load_steinmetz_records",
    "find_steinmetz_records",
    "steinmetz_loss_density",
]

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DATASET_RELATIVE_PATH = Path("datasets") / "core_loss" / "steinmetz_parameters_v013.jsonl"
DEFAULT_DATASET_PATH = PROJECT_ROOT / DATASET_RELATIVE_PATH

ALLOWED_VERIFICATION_STATUSES = frozenset(
    {
        "PRIMARY_DATASHEET_READ",
        "PRIMARY_MANUFACTURER_FILE_READ",
        "PRIMARY_MANUFACTURER_TOOL_READ",
        "SECONDARY_VERIFIED",
    }
)

# Scale factors to SI: Hz per frequency unit, T per flux-density unit,
# W/m^3 per power-density unit (identical to tests/test_core_loss_dataset.py).
F_UNIT_SCALE = {"Hz": 1.0, "kHz": 1.0e3}
B_UNIT_SCALE = {"T": 1.0, "mT": 1.0e-3}
P_UNIT_SCALE = {"W/m^3": 1.0, "mW/cm^3": 1.0e3, "kW/m^3": 1.0e3}

# Implementation-side temperature boundary for records with a vendor
# ``temperature_factor`` polynomial (the 21 Ferroxcube workbook rows).
# The v013 dataset records NO temperature validity range field (only ``temp_c``
# evaluation points and the polynomial coefficients; see README section 4), so
# this conservative [-40, 200] degC limit is an IMPLEMENTER boundary, NOT a
# vendor statement.  If a record provides ``temperature_range_c`` [min, max],
# that recorded range is used instead (the field does not occur in v013).
POLYNOMIAL_TEMPERATURE_BOUNDS_C = (-40.0, 200.0)
_TEMPERATURE_BOUND_DEFAULT_SOURCE = "implementation_default_not_vendor_declared"
_TEMPERATURE_BOUND_FIELD_SOURCE = "record_field:temperature_range_c"

# Required fields of a dataset row.  ``k_value_SI_per_m3_Hz_T`` is handled
# separately: it may be absent/null on an incomplete record, which loads but
# cannot be used for a loss calculation unless the record has computable k
# fields of its own.
_REQUIRED_STRING_FIELDS = (
    "record_id",
    "material",
    "manufacturer",
    "f_unit_as_reported",
    "b_unit_as_reported",
    "p_unit_as_reported",
    "waveform",
    "source_url",
    "source_title",
    "source_page_or_table",
    "retrieved_at",
    "verification_status",
    "notes",
)
_REQUIRED_NUMERIC_OR_NULL_FIELDS = (
    "k_value_as_reported",
    "f_min_hz",
    "f_max_hz",
    "b_max_t",
)
_NUMERIC_REQUIRED_FIELDS = ("alpha", "beta", "temp_c")
_OPTIONAL_POSITIVE_FIELDS = (
    "reference_f_hz",
    "reference_b_t",
    "reference_pv_kw_per_m3",
    "k_value_derived_source_units",
    "source_size_bytes",
    "mdt_response_size_bytes",
)
_DERIVED_K_FIELDS = (
    "reference_f_hz",
    "reference_b_t",
    "reference_pv_kw_per_m3",
    "k_value_derived_source_units",
)
_DERIVED_K_UNITS = ("kHz", "mT", "kW/m^3")
_TEMPERATURE_FACTOR_MODEL = "ct2*T_c^2 - ct1*T_c + ct0"
_DATE_PATTERN_LEN = 10
_REL_TOL_CONSISTENCY = 1e-9

# Materialistic caveats tied to known dataset rows / materials (see
# datasets/core_loss/README.md section 4 and docs/research/core_loss_materials_v013.md).
_KNOWN_RECORD_CAVEATS = {
    "ferroxcube_3c90_row7": (
        "3C90 workbook coefficients differ materially from the 2008 3C90 "
        "datasheet (formula about 764 kW/m^3 at 100 kHz / 200 mT / 100 C vs "
        "datasheet approx. 450 kW/m^3; about 114 vs <=80 kW/m^3 at 100 kHz / "
        "100 mT); source-reported fit, not validated design data."
    ),
}


# ---------------------------------------------------------------------------
# Small validation helpers
# ---------------------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _reject_non_finite(token: str) -> None:
    raise ValueError(f"JSON constant {token!r} is not allowed (NaN/Infinity)")


def _iter_numbers(value: Any):
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_numbers(item)


def _num(value: Any) -> str:
    """Compact deterministic number formatting for messages/metadata."""
    return format(float(value), ".12g")


def _rel_close(observed: float, expected: float, rel_tol: float) -> bool:
    return (
        math.isfinite(observed)
        and math.isfinite(expected)
        and abs(observed - expected) <= rel_tol * max(abs(observed), abs(expected))
    )


def _close(observed: float, expected: float, *, rel_tol: float = 1e-12) -> bool:
    return math.isclose(
        float(observed), float(expected), rel_tol=rel_tol, abs_tol=1e-9
    )


def _eq_ci(left: str, right: str) -> bool:
    return left.strip().casefold() == right.strip().casefold()


def _k_to_si(
    k: float,
    alpha: float,
    beta: float,
    f_unit: str,
    b_unit: str,
    p_unit: str,
) -> float:
    """Convert a source-unit k to the SI convention of ``core_loss.py``.

    Source convention ``P[p_unit] = k * f[f_unit]^alpha * B[b_unit]^beta`` maps to
    ``k_SI = k * p_scale * f_scale**(-alpha) * b_scale**(-beta)``.
    """
    return (
        k
        * P_UNIT_SCALE[p_unit]
        * (F_UNIT_SCALE[f_unit] ** (-alpha))
        * (B_UNIT_SCALE[b_unit] ** (-beta))
    )


def _optional_string(name: str, value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be None or a non-empty string, got {value!r}")
    return value.strip()


def _optional_number(
    name: str,
    value: Any,
    *,
    positive: bool = False,
    nonnegative: bool = False,
) -> float | None:
    if value is None:
        return None
    if not _is_number(value) or not math.isfinite(float(value)):
        raise ValueError(f"{name} must be None or a finite number, got {value!r}")
    number = float(value)
    if positive and not number > 0.0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    if nonnegative and number < 0.0:
        raise ValueError(f"{name} must be >= 0, got {value!r}")
    return number


def _required_number(
    name: str,
    value: Any,
    *,
    positive: bool = False,
    nonnegative: bool = False,
) -> float:
    number = _optional_number(
        name, value, positive=positive, nonnegative=nonnegative
    )
    if number is None:
        raise ValueError(f"{name} is required and must be a finite number, got None")
    return number


# ---------------------------------------------------------------------------
# Record validation
# ---------------------------------------------------------------------------


def _validate_pair(
    loc: str,
    field: str,
    value: Any,
    *,
    allow_zero_low: bool,
) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"{loc}: field {field!r} must be a two-element numeric list, got {value!r}")
    for item in value:
        if not _is_number(item) or not math.isfinite(float(item)):
            raise ValueError(f"{loc}: field {field!r} must contain finite numbers, got {value!r}")
    low, high = float(value[0]), float(value[1])
    low_ok = low >= 0.0 if allow_zero_low else low > 0.0
    if (not low_ok) or not high > low:
        raise ValueError(f"{loc}: field {field!r} must satisfy 0 <= low < high (or low > 0), got {value!r}")
    return low, high


def _validate_derived_fields(
    obj: dict[str, Any],
    loc: str,
    k_si: float | None,
    alpha: float,
    beta: float,
    units: tuple[str, str, str],
) -> None:
    for field in _DERIVED_K_FIELDS:
        value = obj.get(field)
        if field not in obj or value is None:
            raise ValueError(f"{loc}: derived-k record is missing required field {field!r}")
        if not _is_number(value) or not math.isfinite(float(value)) or not float(value) > 0.0:
            raise ValueError(f"{loc}: field {field!r} must be a positive finite number, got {value!r}")
    if units != _DERIVED_K_UNITS:
        raise ValueError(
            f"{loc}: derived-k records require source units {_DERIVED_K_UNITS}, got {units!r}"
        )
    f_khz = float(obj["reference_f_hz"]) / F_UNIT_SCALE["kHz"]
    b_mt = float(obj["reference_b_t"]) / B_UNIT_SCALE["mT"]
    expected_src = float(obj["reference_pv_kw_per_m3"]) / ((f_khz**alpha) * (b_mt**beta))
    recorded_src = float(obj["k_value_derived_source_units"])
    if not _rel_close(recorded_src, expected_src, _REL_TOL_CONSISTENCY):
        raise ValueError(
            f"{loc}: k_value_derived_source_units={recorded_src!r} inconsistent with "
            f"P_vsin/(f_b^alpha * B_m^beta)={expected_src!r}"
        )
    if k_si is not None:
        expected_si = _k_to_si(recorded_src, alpha, beta, *units)
        if not _rel_close(k_si, expected_si, _REL_TOL_CONSISTENCY):
            raise ValueError(
                f"{loc}: k_value_SI_per_m3_Hz_T={k_si!r} inconsistent with converted "
                f"derived k {expected_si!r}"
            )


def _validate_record(obj: Any, loc: str) -> None:
    """Strictly validate one record; raises ValueError with location context."""
    if not isinstance(obj, dict):
        raise ValueError(f"{loc}: record must be a JSON object, got {type(obj).__name__}")

    for field in _REQUIRED_STRING_FIELDS:
        if field not in obj:
            raise ValueError(f"{loc}: missing required field {field!r}")
        value = obj[field]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{loc}: field {field!r} must be a non-empty string, got {value!r}")
    for field in _REQUIRED_NUMERIC_OR_NULL_FIELDS:
        if field not in obj:
            raise ValueError(f"{loc}: missing required field {field!r}")
        value = obj[field]
        if value is not None and not _is_number(value):
            raise ValueError(f"{loc}: field {field!r} must be numeric or null, got {value!r}")
    for field in _NUMERIC_REQUIRED_FIELDS:
        if field not in obj:
            raise ValueError(f"{loc}: missing required field {field!r}")
        if not _is_number(obj[field]):
            raise ValueError(f"{loc}: field {field!r} must be numeric, got {obj[field]!r}")

    for value in _iter_numbers(obj):
        if not math.isfinite(value):
            raise ValueError(f"{loc}: non-finite numeric value {value!r} is not allowed")

    if obj["waveform"] != "sinusoidal":
        raise ValueError(
            f"{loc}: field 'waveform' must be 'sinusoidal' (classical Steinmetz model), "
            f"got {obj['waveform']!r}"
        )
    if not obj["source_url"].startswith("https://"):
        raise ValueError(f"{loc}: source_url must start with 'https://', got {obj['source_url']!r}")
    retrieved_at = obj["retrieved_at"]
    if len(retrieved_at) != _DATE_PATTERN_LEN:
        raise ValueError(f"{loc}: retrieved_at must be YYYY-MM-DD, got {retrieved_at!r}")
    try:
        _dt.date.fromisoformat(retrieved_at)
    except ValueError as exc:
        raise ValueError(f"{loc}: retrieved_at must be a valid YYYY-MM-DD date, got {retrieved_at!r}") from exc
    if obj["verification_status"] not in ALLOWED_VERIFICATION_STATUSES:
        raise ValueError(
            f"{loc}: unknown verification_status {obj['verification_status']!r}; "
            f"allowed: {sorted(ALLOWED_VERIFICATION_STATUSES)}"
        )
    units = (
        obj["f_unit_as_reported"],
        obj["b_unit_as_reported"],
        obj["p_unit_as_reported"],
    )
    for field, scale in (
        ("f_unit_as_reported", F_UNIT_SCALE),
        ("b_unit_as_reported", B_UNIT_SCALE),
        ("p_unit_as_reported", P_UNIT_SCALE),
    ):
        if obj[field] not in scale:
            raise ValueError(f"{loc}: unsupported {field} {obj[field]!r}; supported: {sorted(scale)}")

    alpha = float(obj["alpha"])
    beta = float(obj["beta"])
    temp_c = float(obj["temp_c"])
    if not alpha > 0.0:
        raise ValueError(f"{loc}: alpha must be > 0, got {obj['alpha']!r}")
    if not beta > 0.0:
        raise ValueError(f"{loc}: beta must be > 0, got {obj['beta']!r}")
    if not (-40.0 <= temp_c <= 200.0):
        raise ValueError(f"{loc}: temp_c must be within [-40, 200] degC, got {obj['temp_c']!r}")

    k_reported = obj["k_value_as_reported"]
    if k_reported is not None and not float(k_reported) > 0.0:
        raise ValueError(f"{loc}: k_value_as_reported must be > 0 or null, got {k_reported!r}")
    f_min = None if obj["f_min_hz"] is None else float(obj["f_min_hz"])
    f_max = None if obj["f_max_hz"] is None else float(obj["f_max_hz"])
    for field, value in (("f_min_hz", f_min), ("f_max_hz", f_max)):
        if value is not None and not value > 0.0:
            raise ValueError(f"{loc}: {field} must be > 0 or null, got {obj[field]!r}")
    if f_min is not None and f_max is not None and not f_min < f_max:
        raise ValueError(f"{loc}: f_min_hz ({f_min!r}) must be < f_max_hz ({f_max!r})")
    b_max = None if obj["b_max_t"] is None else float(obj["b_max_t"])
    if b_max is not None and not (0.0 < b_max <= 1.0):
        raise ValueError(f"{loc}: b_max_t must be in (0, 1] T or null, got {obj['b_max_t']!r}")

    for field in _OPTIONAL_POSITIVE_FIELDS:
        value = obj.get(field)
        if value is not None and (not _is_number(value) or not float(value) > 0.0):
            raise ValueError(f"{loc}: field {field!r} must be a positive finite number when present, got {value!r}")

    k_si = obj.get("k_value_SI_per_m3_Hz_T")
    if k_si is not None:
        if not _is_number(k_si) or not float(k_si) > 0.0:
            raise ValueError(
                f"{loc}: field 'k_value_SI_per_m3_Hz_T' must be a positive finite number, null or absent, got {k_si!r}"
            )
        k_si = float(k_si)

    if "temperature_factor" in obj:
        tf = obj["temperature_factor"]
        if not isinstance(tf, dict):
            raise ValueError(f"{loc}: 'temperature_factor' must be an object, got {tf!r}")
        for key in ("model", "ct0", "ct1", "ct2", "value_at_temp_c"):
            if key not in tf:
                raise ValueError(f"{loc}: temperature_factor is missing {key!r}")
        if tf["model"] != _TEMPERATURE_FACTOR_MODEL:
            raise ValueError(
                f"{loc}: unsupported temperature_factor model {tf['model']!r}; "
                f"supported: {_TEMPERATURE_FACTOR_MODEL!r}"
            )
        for key in ("ct0", "ct1", "ct2", "value_at_temp_c"):
            if not _is_number(tf[key]) or not math.isfinite(float(tf[key])):
                raise ValueError(f"{loc}: temperature_factor.{key} must be a finite number, got {tf[key]!r}")
        if k_reported is None:
            raise ValueError(f"{loc}: temperature_factor requires numeric k_value_as_reported (Cm)")
        factor = float(tf["ct2"]) * temp_c * temp_c - float(tf["ct1"]) * temp_c + float(tf["ct0"])
        if not math.isfinite(factor):
            raise ValueError(f"{loc}: temperature_factor polynomial is non-finite at temp_c={temp_c!r}")
        if not _rel_close(float(tf["value_at_temp_c"]), factor, _REL_TOL_CONSISTENCY):
            raise ValueError(
                f"{loc}: temperature_factor.value_at_temp_c={tf['value_at_temp_c']!r} is inconsistent "
                f"with the polynomial value {factor!r} at temp_c={temp_c!r}"
            )
        if k_si is not None:
            expected = float(k_reported) * factor
            if not _rel_close(k_si, expected, _REL_TOL_CONSISTENCY):
                raise ValueError(
                    f"{loc}: k_value_SI_per_m3_Hz_T={k_si!r} is inconsistent with "
                    f"Cm*temperature_factor={expected!r}"
                )

    if obj.get("temperature_range_c") is not None:
        # Optional future/declared temperature range [min, max] degC for
        # polynomial rows; not present in v013.  It takes precedence over the
        # implementation default boundary when recorded.
        if "temperature_factor" not in obj:
            raise ValueError(f"{loc}: temperature_range_c is only supported on temperature_factor rows")
        tr = obj["temperature_range_c"]
        if not isinstance(tr, (list, tuple)) or len(tr) != 2:
            raise ValueError(
                f"{loc}: field 'temperature_range_c' must be a two-element numeric list [min, max] degC, got {tr!r}"
            )
        for item in tr:
            if not _is_number(item) or not math.isfinite(float(item)):
                raise ValueError(f"{loc}: temperature_range_c must contain finite numbers, got {tr!r}")
        tr_low, tr_high = float(tr[0]), float(tr[1])
        if not (-273.15 < tr_low < tr_high):
            raise ValueError(f"{loc}: temperature_range_c must satisfy -273.15 < min < max, got {tr!r}")
        if not (tr_low <= temp_c <= tr_high):
            raise ValueError(
                f"{loc}: temp_c={temp_c!r} is outside the recorded temperature_range_c {tr!r}"
            )

    if obj.get("calculation_range_hz") is not None:
        lo, hi = _validate_pair(loc, "calculation_range_hz", obj["calculation_range_hz"], allow_zero_low=False)
        if f_min is not None and f_max is not None:
            if not (_close(lo, f_min, rel_tol=1e-12) and _close(hi, f_max, rel_tol=1e-12)):
                raise ValueError(
                    f"{loc}: calculation_range_hz {obj['calculation_range_hz']!r} is inconsistent "
                    f"with f_min_hz/f_max_hz ({f_min!r}, {f_max!r})"
                )
    if obj.get("calculation_range_b_t") is not None:
        lo, hi = _validate_pair(loc, "calculation_range_b_t", obj["calculation_range_b_t"], allow_zero_low=True)
        if hi > 1.0:
            raise ValueError(f"{loc}: calculation_range_b_t upper bound must be <= 1 T, got {hi!r}")
        if b_max is not None and not _close(hi, b_max, rel_tol=1e-12):
            raise ValueError(
                f"{loc}: calculation_range_b_t upper bound {hi!r} is inconsistent with b_max_t={b_max!r}"
            )

    if k_reported is None:
        if k_si is not None or any(obj.get(field) is not None for field in _DERIVED_K_FIELDS):
            _validate_derived_fields(obj, loc, k_si, alpha, beta, units)
    elif k_si is not None and "temperature_factor" not in obj:
        expected = _k_to_si(float(k_reported), alpha, beta, *units)
        if not _rel_close(k_si, expected, _REL_TOL_CONSISTENCY):
            raise ValueError(
                f"{loc}: k_value_SI_per_m3_Hz_T={k_si!r} is inconsistent with the reported-unit "
                f"conversion {expected!r}"
            )


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def _resolve_dataset_path(path: Any) -> Path:
    if path is None:
        return DEFAULT_DATASET_PATH
    try:
        return Path(path)
    except TypeError as exc:
        raise TypeError(f"path must be path-like or None, got {type(path).__name__}") from exc


def _normalize_verify_status(verify_status: Any) -> frozenset[str] | None:
    if verify_status is None:
        return None
    if isinstance(verify_status, str):
        items = (verify_status,)
    else:
        if isinstance(verify_status, (bytes, bytearray)):
            raise ValueError("verify_status must be a status string or an iterable of status strings")
        try:
            items = tuple(verify_status)
        except TypeError as exc:
            raise ValueError("verify_status must be a status string or an iterable of status strings") from exc
    if not items:
        raise ValueError("verify_status must not be empty")
    for item in items:
        if not isinstance(item, str) or item not in ALLOWED_VERIFICATION_STATUSES:
            raise ValueError(
                f"unknown verification_status {item!r}; allowed: {sorted(ALLOWED_VERIFICATION_STATUSES)}"
            )
    return frozenset(items)


def _read_jsonl_entries(path: Path) -> list[tuple[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Steinmetz dataset file not found: {path}")
    entries: list[tuple[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            loc = f"{path}:{line_no}"
            try:
                obj = json.loads(line, parse_constant=_reject_non_finite)
            except ValueError as exc:
                raise ValueError(f"{loc}: invalid strict JSON: {exc}") from exc
            entries.append((loc, obj))
    return entries


def load_steinmetz_records(path: Any = None, verify_status: Any = None) -> list[dict[str, Any]]:
    """Read and strictly validate Steinmetz records from the JSONL dataset.

    Parameters
    ----------
    path:
        Path to a JSONL file.  ``None`` uses the project-root-relative default
        ``datasets/core_loss/steinmetz_parameters_v013.jsonl``.
    verify_status:
        Optional verification status string or iterable of status strings used
        to filter records (e.g. ``"PRIMARY_DATASHEET_READ"``).

    Returns
    -------
    list[dict]
        Fresh dictionaries (one per record) preserving every provenance field
        (``source_url``, ``source_title``, ``source_page_or_table``,
        ``retrieved_at``, ``verification_status``, ``notes``, hashes, ...).
        No global cache is used, so callers may mutate the returned objects
        without affecting later calls.

    Raises
    ------
    FileNotFoundError
        If the file does not exist.
    ValueError
        On invalid JSON, NaN/Infinity, missing/ill-typed fields, non-finite
        numbers, out-of-range values, duplicate ``record_id`` or inconsistent
        units / conversion metadata.  A record missing ``k_value_SI_per_m3_Hz_T``
        is accepted at load time (it cannot be used for a loss calculation
        unless it has computable k fields of its own).
    """
    resolved = _resolve_dataset_path(path)
    wanted = _normalize_verify_status(verify_status)
    records: list[dict[str, Any]] = []
    seen: dict[str, str] = {}
    for loc, obj in _read_jsonl_entries(resolved):
        _validate_record(obj, loc)
        record_id = obj["record_id"]
        if record_id in seen:
            raise ValueError(f"{loc}: duplicate record_id {record_id!r} (first seen at {seen[record_id]})")
        seen[record_id] = loc
        if wanted is None or obj["verification_status"] in wanted:
            records.append(copy.deepcopy(obj))
    return records


def _prepare_records(
    records: Iterable[Any] | None,
    path: Any,
    verify_status: Any,
) -> list[dict[str, Any]]:
    wanted = _normalize_verify_status(verify_status)
    if records is None:
        return load_steinmetz_records(path, verify_status=wanted)
    if isinstance(records, (str, bytes, bytearray)) or not isinstance(records, Iterable):
        raise ValueError("records must be an iterable of record mappings or None")
    prepared: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(records):
        loc = f"records[{index}]"
        _validate_record(item, loc)
        record_id = item["record_id"]
        if record_id in seen:
            raise ValueError(f"{loc}: duplicate record_id {record_id!r}")
        seen.add(record_id)
        if wanted is None or item["verification_status"] in wanted:
            prepared.append(copy.deepcopy(item))
    return prepared


# ---------------------------------------------------------------------------
# Domain assessment
# ---------------------------------------------------------------------------


def _frequency_range(record: dict[str, Any]) -> tuple[float, float, bool] | None:
    """Return (f_min, f_max, upper_inclusive) or None when not declared.

    Ferroxcube workbook rows (carrying ``temperature_factor`` / vendor formula)
    follow ``f_min <= f < f_max``; other range-declared rows (TDK PC95 printed
    calculation range) are closed ``f_min <= f <= f_max``.
    """
    low = record.get("f_min_hz")
    high = record.get("f_max_hz")
    if low is None or high is None:
        return None
    return float(low), float(high), ("temperature_factor" not in record)


def _b_range(record: dict[str, Any]) -> tuple[float, float, bool] | None:
    """Return (b_min, b_max, b_min_declared) or None when b_max_t is absent.

    ``b_max_t`` is always the recorded upper bound.  A recorded lower bound
    exists only through ``calculation_range_b_t`` (TDK PC95: 0.05 T); when that
    field is absent, ``b_min = 0`` is an implementation inference from the
    physical non-negativity of flux density, NOT a vendor-declared bound.
    """
    high = record.get("b_max_t")
    if high is None:
        return None
    calc = record.get("calculation_range_b_t")
    if calc is not None:
        return float(calc[0]), float(high), True
    return 0.0, float(high), False


def _assess_frequency(record: dict[str, Any], frequency_hz: float) -> dict[str, Any]:
    declared = _frequency_range(record)
    if declared is not None:
        low, high, inclusive = declared
        inside = (low <= frequency_hz <= high) if inclusive else (low <= frequency_hz < high)
        bracket = "]" if inclusive else ")"
        detail = f"declared frequency range [{_num(low)}, {_num(high)}{bracket} Hz"
        if inside:
            return {"status": "in_declared_range", "covered": True, "detail": detail}
        return {
            "status": "violation",
            "covered": False,
            "detail": detail,
            "reason": f"frequency_hz={_num(frequency_hz)} is outside {detail}",
        }
    reference = record.get("reference_f_hz")
    if reference is not None:
        detail = f"reference_f_hz={_num(reference)} Hz (no frequency range declared)"
        if _close(frequency_hz, reference):
            return {"status": "reference_point_exact", "covered": True, "detail": detail}
        return {
            "status": "reference_mismatch",
            "covered": False,
            "detail": detail,
            "reason": (
                f"frequency_hz={_num(frequency_hz)} does not equal {detail} and no frequency range is declared"
            ),
        }
    return {
        "status": "undeclared",
        "covered": False,
        "detail": "no frequency range or reference point declared",
        "reason": (
            "frequency range is not declared (f_min_hz/f_max_hz null and no reference_f_hz); "
            "a missing bound is not treated as coverage"
        ),
    }


def _assess_flux_density(record: dict[str, Any], b_pk_t: float) -> dict[str, Any]:
    declared = _b_range(record)
    if declared is not None:
        low, high, low_declared = declared
        if low_declared:
            detail = (
                f"declared flux-density range [{_num(low)}, {_num(high)}] T "
                f"(calculation_range_b_t / b_max_t={_num(high)} T)"
            )
        else:
            detail = (
                f"declared upper bound b_max_t={_num(high)} T; lower bound 0 T is an implementation "
                "inference (not vendor-declared)"
            )
        if low <= b_pk_t <= high:
            return {"status": "in_declared_range", "covered": True, "detail": detail}
        if b_pk_t < low:
            if low_declared:
                reason = (
                    f"b_pk_t={_num(b_pk_t)} is below the declared calculation range minimum "
                    f"{_num(low)} T (declared range {detail})"
                )
            else:
                reason = (
                    f"b_pk_t={_num(b_pk_t)} is below the inferred lower bound 0 T "
                    f"(only b_max_t={_num(high)} T is vendor-declared)"
                )
        else:
            reason = f"b_pk_t={_num(b_pk_t)} exceeds declared b_max_t={_num(high)} T"
        return {"status": "violation", "covered": False, "detail": detail, "reason": reason}
    reference = record.get("reference_b_t")
    if reference is not None:
        detail = f"reference_b_t={_num(reference)} T (no b_max_t declared)"
        if _close(b_pk_t, reference):
            return {"status": "reference_point_exact", "covered": True, "detail": detail}
        return {
            "status": "reference_mismatch",
            "covered": False,
            "detail": detail,
            "reason": (
                f"b_pk_t={_num(b_pk_t)} does not equal {detail} and no b_max_t is declared"
            ),
        }
    return {
        "status": "undeclared",
        "covered": False,
        "detail": "no b_max_t or reference_b_t declared",
        "reason": (
            "b_max_t is not declared (and no reference_b_t); a missing bound is not treated as coverage"
        ),
    }


def _temperature_bound(record: dict[str, Any]) -> dict[str, Any] | None:
    """Temperature applicability bound for a ``temperature_factor`` row.

    Prefers a recorded ``temperature_range_c`` [min, max] when present.  v013
    has no such field, so the conservative implementation default
    ``POLYNOMIAL_TEMPERATURE_BOUNDS_C`` = (-40, 200) degC applies and is marked
    as an implementer boundary, NOT a vendor declaration.
    """
    if "temperature_factor" not in record:
        return None
    declared = record.get("temperature_range_c")
    if declared is not None:
        low, high = float(declared[0]), float(declared[1])
        return {
            "min_c": low,
            "max_c": high,
            "declared": True,
            "source": _TEMPERATURE_BOUND_FIELD_SOURCE,
            "note": f"recorded in field 'temperature_range_c' [{_num(low)}, {_num(high)}] C",
        }
    low, high = POLYNOMIAL_TEMPERATURE_BOUNDS_C
    return {
        "min_c": low,
        "max_c": high,
        "declared": False,
        "source": _TEMPERATURE_BOUND_DEFAULT_SOURCE,
        "note": (
            f"implementation temperature bound [{_num(low)}, {_num(high)}] C applied because "
            "the dataset declares no temperature validity range for temperature_factor rows; "
            "this bound is an implementer limit, not a vendor statement"
        ),
    }


def _assess_temperature(record: dict[str, Any], temperature_c: float) -> dict[str, Any]:
    if "temperature_factor" in record:
        bound = _temperature_bound(record)
        assert bound is not None  # temperature_factor present
        detail = (
            "vendor temperature_factor polynomial k_SI(T) = Cm*(ct2*T_c^2 - ct1*T_c + ct0); "
            + bound["note"]
        )
        if bound["min_c"] <= temperature_c <= bound["max_c"]:
            return {"status": "temperature_polynomial", "covered": True, "detail": detail}
        if bound["declared"]:
            reason = (
                f"temperature_c={_num(temperature_c)} is outside the record's declared "
                f"temperature_range_c [{_num(bound['min_c'])}, {_num(bound['max_c'])}] C"
            )
        else:
            reason = (
                f"temperature_c={_num(temperature_c)} is outside the implementation temperature "
                f"bound [{_num(bound['min_c'])}, {_num(bound['max_c'])}] C applied to "
                "temperature_factor rows (the dataset declares no temperature validity range; "
                "this bound is an implementer limit, not a vendor statement)"
            )
        return {
            "status": "temperature_out_of_range",
            "covered": False,
            "detail": detail,
            "reason": reason,
        }
    stored = float(record["temp_c"])
    if _close(temperature_c, stored, rel_tol=0.0):
        detail = f"discrete temp_c={_num(stored)} C"
        return {"status": "discrete_exact", "covered": True, "detail": detail}
    return {
        "status": "discrete_mismatch",
        "covered": False,
        "detail": f"discrete temp_c={_num(stored)} C",
        "reason": (
            f"temperature_c={_num(temperature_c)} does not match the record's discrete "
            f"temp_c={_num(stored)} and no temperature interpolation rule is declared"
        ),
    }


def _assess_record(
    record: dict[str, Any],
    frequency_hz: float,
    b_pk_t: float,
    temperature_c: float,
) -> dict[str, dict[str, Any]]:
    return {
        "frequency_hz": _assess_frequency(record, frequency_hz),
        "b_pk_t": _assess_flux_density(record, b_pk_t),
        "temperature_c": _assess_temperature(record, temperature_c),
    }


def _frequency_range_metadata(record: dict[str, Any]) -> dict[str, Any] | None:
    declared = _frequency_range(record)
    if declared is None:
        return None
    low, high, inclusive = declared
    return {
        "min": low,
        "max": high,
        "upper_inclusive": inclusive,
        "rule": "[f_min, f_max]" if inclusive else "[f_min, f_max)",
    }


def _frequency_range_text(record: dict[str, Any]) -> str:
    declared = _frequency_range(record)
    if declared is None:
        return "(no declared frequency range)"
    low, high, inclusive = declared
    bracket = "]" if inclusive else ")"
    return f"[{_num(low)}, {_num(high)}{bracket} Hz"


def _declared_frequency_covers(record: dict[str, Any], frequency_hz: float) -> bool:
    declared = _frequency_range(record)
    if declared is None:
        return False
    low, high, inclusive = declared
    return (low <= frequency_hz <= high) if inclusive else (low <= frequency_hz < high)


def _temperature_overlap_key(
    record: dict[str, Any], temperature_c: float | None
) -> tuple[Any, ...] | None:
    """Group key separating mutually-exclusive discrete-temperature variants.

    Without a query temperature, discrete-temperature rows at different
    ``temp_c`` are variants (e.g. PC95 25..140 C), not frequency overlaps;
    rows with a vendor temperature polynomial are grouped together.  When a
    query temperature is supplied, all records compatible with that
    temperature share one group (polynomial rows plus exact-matching discrete
    rows) so overlapping declared bands at that temperature are detected.
    """
    if "temperature_factor" in record:
        return ("polynomial",) if temperature_c is None else ("query_compatible",)
    if temperature_c is not None:
        if _close(temperature_c, float(record["temp_c"]), rel_tol=0.0):
            return ("query_compatible",)
        return None
    return ("discrete", float(record["temp_c"]))


def _overlap_groups(
    records: list[dict[str, Any]],
    frequency_hz: float,
    *,
    temperature_c: float | None = None,
    material: str | None = None,
    manufacturer: str | None = None,
) -> list[dict[str, Any]]:
    """Same-material records whose declared frequency bands all cover a query.

    Only groups with at least two non-mutually-exclusive records are returned.
    ``record_id`` filtering is intentionally NOT applied by callers before this
    helper so explicit ``record_id`` selection still reports overlaps.
    """
    buckets: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for record in records:
        if material is not None and not _eq_ci(record["material"], material):
            continue
        if manufacturer is not None and not _eq_ci(record["manufacturer"], manufacturer):
            continue
        if not _declared_frequency_covers(record, frequency_hz):
            continue
        temp_key = _temperature_overlap_key(record, temperature_c)
        if temp_key is None:
            continue
        key = (
            record["material"].strip().casefold(),
            record["manufacturer"].strip().casefold(),
            temp_key,
        )
        buckets.setdefault(key, []).append(record)

    groups: list[dict[str, Any]] = []
    for records_in_group in buckets.values():
        if len(records_in_group) < 2:
            continue
        ordered = sorted(
            records_in_group,
            key=lambda rec: (float(rec["f_min_hz"]), float(rec["f_max_hz"]), rec["record_id"]),
        )
        ranges = {rec["record_id"]: _frequency_range_metadata(rec) for rec in ordered}
        record_ids = [rec["record_id"] for rec in ordered]
        description = "; ".join(
            f"{rec['record_id']} {_frequency_range_text(rec)}" for rec in ordered
        )
        groups.append(
            {
                "material": ordered[0]["material"],
                "manufacturer": ordered[0]["manufacturer"],
                "frequency_hz": float(frequency_hz),
                "record_ids": record_ids,
                "ranges": ranges,
                "message": (
                    f"frequency_hz={_num(frequency_hz)} lies in overlapping declared frequency "
                    f"ranges of {len(record_ids)} same-material record(s) for material "
                    f"{ordered[0]['material']!r}: {description}; multiple same-material records "
                    "cover this frequency (overlap/ambiguity)"
                ),
            }
        )
    return groups


def _material_frequency_gaps(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Positive gaps between declared frequency bands of same material/manufacturer.

    Uses only the recorded ``f_min_hz``/``f_max_hz`` bounds and their documented
    interval convention; nothing is widened or invented.
    """
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for record in records:
        if _frequency_range(record) is None:
            continue
        key = (record["material"].strip().casefold(), record["manufacturer"].strip().casefold())
        grouped.setdefault(key, []).append(record)

    gaps: list[dict[str, Any]] = []
    for records_in_group in grouped.values():
        ordered = sorted(
            records_in_group,
            key=lambda rec: (float(rec["f_min_hz"]), float(rec["f_max_hz"]), rec["record_id"]),
        )
        end: float | None = None
        end_record: dict[str, Any] | None = None
        for record in ordered:
            declared = _frequency_range(record)
            assert declared is not None
            low, high, _inclusive = declared
            if end is not None and low > end and end_record is not None:
                description = (
                    f"{record['material']} declared frequency bands leave a gap "
                    f"[{_num(end)}, {_num(low)}) Hz (width {_num(low - end)} Hz) between "
                    f"{end_record['record_id']} ({_frequency_range_text(end_record)}) and "
                    f"{record['record_id']} ({_frequency_range_text(record)}); recorded bounds are "
                    "kept unchanged and no record is invented for this gap"
                )
                gaps.append(
                    {
                        "material": record["material"],
                        "manufacturer": record["manufacturer"],
                        "gap_hz": [end, low],
                        "width_hz": low - end,
                        "lower_band_record_id": end_record["record_id"],
                        "upper_band_record_id": record["record_id"],
                        "lower_band_range": _frequency_range_metadata(end_record),
                        "upper_band_range": _frequency_range_metadata(record),
                        "message": description,
                    }
                )
            if end is None or high > end:
                end = high
                end_record = record
    return gaps


def _gaps_covering_frequency(
    gaps: list[dict[str, Any]],
    frequency_hz: float,
    *,
    material: str | None = None,
    manufacturer: str | None = None,
) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for gap in gaps:
        if material is not None and not _eq_ci(gap["material"], material):
            continue
        if manufacturer is not None and not _eq_ci(gap["manufacturer"], manufacturer):
            continue
        low, high = gap["gap_hz"]
        if low <= frequency_hz < high:
            hits.append(gap)
    return hits


# ---------------------------------------------------------------------------
# Warnings derived from dataset fields
# ---------------------------------------------------------------------------


def _record_caveat_warnings(record: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    record_id = record["record_id"]
    material = record["material"].strip().upper()
    manufacturer = record["manufacturer"].strip().lower()
    notes = str(record.get("notes", ""))

    if record.get("k_value_as_reported") is None:
        warnings.append(
            "k is not printed by the vendor: k_SI is derived from the TDK MDT printed P_vsin "
            "using the tool formula k = P_vsin/(f_b^alpha * B_m^beta) in source units, then "
            "converted to SI (fields k_value_derived_source_units, "
            f"reference_pv_kw_per_m3={record.get('reference_pv_kw_per_m3')}, "
            f"reference_f_hz={record.get('reference_f_hz')}, "
            f"reference_b_t={record.get('reference_b_t')}); local coefficients valid at the "
            "reference point only, no validity range is published."
        )
    elif record.get("source_type") == "manufacturer_tool":
        warnings.append(
            "Source is a manufacturer online tool table; verify applicability against the "
            "tool's reference point and terms."
        )

    if record_id in _KNOWN_RECORD_CAVEATS:
        warnings.append(_KNOWN_RECORD_CAVEATS[record_id])
    elif material == "3C90" and "ferroxcube" in manufacturer:
        warnings.append(_KNOWN_RECORD_CAVEATS["ferroxcube_3c90_row7"])
    elif material == "3C90" and "noticeably higher" in notes.lower() and "datasheet" in notes.lower():
        warnings.append(_KNOWN_RECORD_CAVEATS["ferroxcube_3c90_row7"])

    if "ferroxcube" in manufacturer:
        warnings.append(
            "Ferroxcube coefficients are typical values for a non-stressed toroid (T25/15/10); "
            "eddy currents are not considered, results above 1000 mW/cm^3 are stated unreliable, "
            "and values are not a guaranteed limit or corrected for a specific planar core shape."
        )
    if record.get("vendor_material_status") == "Obsolete":
        warnings.append("Vendor workbook marks this material's status as 'Obsolete'.")

    if material == "PC95" and "tdk" in manufacturer:
        warnings.append(
            "TDK PC95 constants are manufacturer reference-fit values: the formula deviates from "
            "the same document's p.4 overview table at 100 kHz / 200 mT (up to about -16%, e.g. "
            "236 vs 280 kW/m^3 at 100 C) and applies to the T20X5X10 test core; reference estimate only."
        )

    bound = _temperature_bound(record)
    if bound is not None:
        if bound["declared"]:
            warnings.append(
                "Temperature applicability: record declares temperature_range_c "
                f"[{_num(bound['min_c'])}, {_num(bound['max_c'])}] C; inside that range k_SI uses "
                "the vendor temperature_factor polynomial."
            )
        else:
            warnings.append(
                "Temperature applicability: the dataset declares no temperature validity range for "
                "Ferroxcube temperature_factor rows; this module enforces an implementation "
                f"temperature bound [{_num(bound['min_c'])}, {_num(bound['max_c'])}] C "
                "(not vendor-declared, not a vendor statement)."
            )

    freq_range = _frequency_range(record)
    if freq_range is not None:
        f_low, f_high, f_inclusive = freq_range
        if not f_inclusive and abs((f_high - f_low) - 1.0) <= 1e-9:
            warnings.append(
                f"Single-point / extension frequency segment [{_num(f_low)}, {_num(f_high)}) Hz "
                f"(1 Hz wide): intended only for the stated boundary frequency ({_num(f_low)} Hz); "
                "do not treat it as a broad frequency band or extrapolate beyond it."
            )

    b_range = _b_range(record)
    if b_range is not None and not b_range[2]:
        warnings.append(
            f"Flux-density applicability: only b_max_t={_num(b_range[1])} T is vendor-declared; "
            "the lower bound 0 T used for checking is an implementation inference (not vendor-declared)."
        )

    if float(record["beta"]) < float(record["alpha"]):
        warnings.append(
            f"beta ({_num(record['beta'])}) < alpha ({_num(record['alpha'])}): classical Steinmetz "
            "only; this record cannot be converted to iGSE k_i."
        )
    return warnings


def _resolve_k_si(
    record: dict[str, Any],
    temperature_c: float,
    extra_warnings: list[str],
) -> tuple[float, str, float | None]:
    """Return (k_si, k_source, temperature_factor_value_or_None)."""
    record_id = record["record_id"]
    alpha = float(record["alpha"])
    beta = float(record["beta"])

    if "temperature_factor" in record:
        factor_spec = record["temperature_factor"]
        cm = record.get("k_value_as_reported")
        if not _is_number(cm) or not float(cm) > 0.0:
            raise ValueError(
                f"record {record_id!r}: temperature_factor rows require a positive numeric "
                f"k_value_as_reported (Cm), got {cm!r}"
            )
        factor = (
            float(factor_spec["ct2"]) * temperature_c * temperature_c
            - float(factor_spec["ct1"]) * temperature_c
            + float(factor_spec["ct0"])
        )
        if not math.isfinite(factor) or not factor > 0.0:
            raise ValueError(
                f"record {record_id!r}: vendor temperature_factor polynomial gives a non-positive "
                f"or non-finite factor {factor!r} at temperature_c={temperature_c!r}; k_SI cannot be evaluated"
            )
        k_si = float(cm) * factor
        if not math.isfinite(k_si) or not k_si > 0.0:
            raise ValueError(
                f"record {record_id!r}: k_SI from temperature_factor is non-positive or non-finite "
                f"({k_si!r}) at temperature_c={temperature_c!r}"
            )
        if not _close(temperature_c, float(record["temp_c"]), rel_tol=0.0):
            extra_warnings.append(
                f"k_SI recomputed at temperature_c={_num(temperature_c)} C from the vendor "
                f"temperature_factor polynomial; record temp_c={_num(record['temp_c'])} C is the "
                "workbook default evaluation point and the workbook declares no temperature validity range."
            )
        return k_si, "vendor_temperature_polynomial", factor

    stored = record.get("k_value_SI_per_m3_Hz_T")
    if stored is not None:
        k_si = float(stored)
        if not math.isfinite(k_si) or not k_si > 0.0:  # defensive; validated on load
            raise ValueError(f"record {record_id!r}: k_value_SI_per_m3_Hz_T is invalid ({stored!r})")
        if record.get("k_value_as_reported") is None:
            source = "derived_from_vendor_tool_output"
        elif (
            record["f_unit_as_reported"],
            record["b_unit_as_reported"],
            record["p_unit_as_reported"],
        ) == ("Hz", "T", "W/m^3"):
            source = "vendor_reported_k_SI"
        else:
            source = "vendor_reported_k_converted_to_SI"
        return k_si, source, None

    units = (
        record["f_unit_as_reported"],
        record["b_unit_as_reported"],
        record["p_unit_as_reported"],
    )
    if _is_number(record.get("k_value_as_reported")):
        k_si = _k_to_si(float(record["k_value_as_reported"]), alpha, beta, *units)
        extra_warnings.append(
            "k_value_SI_per_m3_Hz_T is missing; k_SI was derived from the record's "
            "k_value_as_reported and reported units using the SI conversion."
        )
        source = "derived_from_k_value_as_reported"
    elif _is_number(record.get("k_value_derived_source_units")):
        k_si = _k_to_si(float(record["k_value_derived_source_units"]), alpha, beta, *units)
        extra_warnings.append(
            "k_value_SI_per_m3_Hz_T is missing; k_SI was derived from the record's "
            "k_value_derived_source_units (vendor tool formula) and reported units."
        )
        source = "derived_from_k_value_derived_source_units"
    else:
        raise ValueError(
            f"record {record_id!r} has no k_value_SI_per_m3_Hz_T and no computable k fields "
            "(k_value_as_reported / k_value_derived_source_units with supported units); "
            "loss density cannot be computed."
        )
    if not math.isfinite(k_si) or not k_si > 0.0:
        raise ValueError(f"record {record_id!r}: derived k_SI is non-positive or non-finite ({k_si!r})")
    return k_si, source, None


# ---------------------------------------------------------------------------
# Query
# ---------------------------------------------------------------------------


def _not_evaluated_basis() -> dict[str, dict[str, Any]]:
    return {
        "frequency_hz": {"status": "not_evaluated", "detail": None},
        "b_pk_t": {"status": "not_evaluated", "detail": None},
        "temperature_c": {"status": "not_evaluated", "detail": None},
    }


def find_steinmetz_records(
    material: Any = None,
    manufacturer: Any = None,
    temperature_c: Any = None,
    frequency_hz: Any = None,
    b_pk_t: Any = None,
    require_k_si: bool = True,
    *,
    record_id: Any = None,
    verify_status: Any = None,
    path: Any = None,
    records: Iterable[Any] | None = None,
) -> dict[str, Any]:
    """Filter Steinmetz records and return ``{"matches": ..., "diagnostics": ...}``.

    Matching rules
    --------------
    * ``material`` / ``manufacturer`` / ``record_id``: exact, case-insensitive
      for material/manufacturer (non-empty strings).
    * ``frequency_hz``: declared range only (Ferroxcube workbook rows:
      ``f_min <= f < f_max``; other rows with range fields: ``f_min <= f <= f_max``),
      or an exact declared ``reference_f_hz``.  A record without either is
      excluded -- missing bounds are never treated as coverage.
    * ``b_pk_t``: declared ``b_max_t`` (with lower bound from
      ``calculation_range_b_t`` when present, else 0) or an exact declared
      ``reference_b_t``.  A record with neither is excluded.
    * ``temperature_c``: discrete-temperature rows require an exact ``temp_c``
      match (no interpolation is invented); rows carrying a vendor
      ``temperature_factor`` polynomial match only inside their temperature
      bound -- a recorded ``temperature_range_c`` when present, otherwise the
      conservative implementation default ``POLYNOMIAL_TEMPERATURE_BOUNDS_C``
      (-40..200 degC, explicitly not a vendor-declared validity range).
    * ``require_k_si=True`` requires a stored ``k_value_SI_per_m3_Hz_T``.

    The returned matches are deep copies; ``diagnostics`` records the query,
    counts, per-record exclusion reasons and per-match applicability basis.
    ``diagnostics`` also exposes ``overlap`` (same-material declared frequency
    bands covering ``frequency_hz``; computed independently of any
    ``record_id`` filter), ``multiple_matches`` (same-material groups with more
    than one matched record) and ``frequency_gap`` (gaps between declared
    bands, e.g. the 1 Hz 3F36 gaps).
    """
    material_q = _optional_string("material", material)
    manufacturer_q = _optional_string("manufacturer", manufacturer)
    record_id_q = _optional_string("record_id", record_id)
    if not isinstance(require_k_si, bool):
        raise ValueError(f"require_k_si must be a bool, got {require_k_si!r}")
    temperature_q = _optional_number("temperature_c", temperature_c)
    frequency_q = _optional_number("frequency_hz", frequency_hz, positive=True)
    b_q = _optional_number("b_pk_t", b_pk_t, nonnegative=True)

    pool = _prepare_records(records, path, verify_status)
    queried = {
        name
        for name, value in (
            ("temperature_c", temperature_q),
            ("frequency_hz", frequency_q),
            ("b_pk_t", b_q),
        )
        if value is not None
    }
    overlap_groups = (
        _overlap_groups(
            pool,
            frequency_q,
            temperature_c=temperature_q,
            material=material_q,
            manufacturer=manufacturer_q,
        )
        if frequency_q is not None
        else []
    )
    overlap_by_record: dict[str, list[str]] = {}
    for overlap_group in overlap_groups:
        for overlap_record_id in overlap_group["record_ids"]:
            overlap_by_record.setdefault(overlap_record_id, []).append(overlap_group["message"])
    gap_hits = (
        _gaps_covering_frequency(
            _material_frequency_gaps(pool),
            frequency_q,
            material=material_q,
            manufacturer=manufacturer_q,
        )
        if frequency_q is not None
        else []
    )

    matches: list[dict[str, Any]] = []
    exclusions: list[dict[str, Any]] = []
    match_details: list[dict[str, Any]] = []

    for record in pool:
        reasons: list[str] = []
        if material_q is not None and not _eq_ci(record["material"], material_q):
            reasons.append(f"material {record['material']!r} does not match requested material {material_q!r}")
        if manufacturer_q is not None and not _eq_ci(record["manufacturer"], manufacturer_q):
            reasons.append(
                f"manufacturer {record['manufacturer']!r} does not match requested manufacturer {manufacturer_q!r}"
            )
        if record_id_q is not None and record["record_id"] != record_id_q:
            reasons.append(f"record_id {record['record_id']!r} does not match requested record_id {record_id_q!r}")
        if require_k_si:
            stored_k = record.get("k_value_SI_per_m3_Hz_T")
            if stored_k is None:
                reasons.append(
                    "k_value_SI_per_m3_Hz_T is missing/null and require_k_si=True "
                    "(pass require_k_si=False to inspect incomplete records)"
                )
            elif not _is_number(stored_k) or not float(stored_k) > 0.0:
                reasons.append("k_value_SI_per_m3_Hz_T is not a positive finite number")

        if reasons:
            exclusions.append({"record_id": record["record_id"], "reasons": reasons})
            continue

        basis = _not_evaluated_basis()
        condition_reasons: list[str] = []
        if temperature_q is not None:
            assessment = _assess_temperature(record, temperature_q)
            basis["temperature_c"] = {"status": assessment["status"], "detail": assessment["detail"]}
            if not assessment["covered"]:
                condition_reasons.append(assessment["reason"])
        if frequency_q is not None:
            assessment = _assess_frequency(record, frequency_q)
            basis["frequency_hz"] = {"status": assessment["status"], "detail": assessment["detail"]}
            if not assessment["covered"]:
                condition_reasons.append(assessment["reason"])
        if b_q is not None:
            assessment = _assess_flux_density(record, b_q)
            basis["b_pk_t"] = {"status": assessment["status"], "detail": assessment["detail"]}
            if not assessment["covered"]:
                condition_reasons.append(assessment["reason"])

        if condition_reasons:
            if gap_hits:
                for gap in gap_hits:
                    if _eq_ci(gap["material"], record["material"]) and _eq_ci(
                        gap["manufacturer"], record["manufacturer"]
                    ):
                        condition_reasons.append(gap["message"])
            exclusions.append({"record_id": record["record_id"], "reasons": condition_reasons})
            continue

        matches.append(copy.deepcopy(record))
        notes: list[str] = []
        if temperature_q is not None and "temperature_factor" in record:
            bound = _temperature_bound(record)
            assert bound is not None
            notes.append(
                "temperature_c filter matched via the vendor temperature_factor polynomial; "
                f"temperature bound [{_num(bound['min_c'])}, {_num(bound['max_c'])}] C applied "
                f"({bound['note']}); record temp_c is only the workbook evaluation point."
            )
        if any(entry["status"] == "reference_point_exact" for entry in basis.values()):
            notes.append(
                "Matched at the record's declared reference point only; no frequency/flux-density "
                "validity range is declared for this record."
            )
        overlap_warnings: list[str] = []
        for message in overlap_by_record.get(record["record_id"], []):
            suffix = (
                f" (record_id={record['record_id']!r} selected explicitly; overlap warning persists)"
                if record_id_q is not None
                else ""
            )
            overlap_warnings.append(f"overlap: {message}{suffix}")
        match_details.append(
            {
                "record_id": record["record_id"],
                "range_basis": basis,
                "warnings": notes + overlap_warnings + _record_caveat_warnings(record),
            }
        )

    multiple_groups: list[dict[str, Any]] = []
    matches_by_material: dict[tuple[str, str], list[str]] = {}
    for record in matches:
        matches_by_material.setdefault((record["material"], record["manufacturer"]), []).append(
            record["record_id"]
        )
    for (match_material, match_manufacturer), record_ids in matches_by_material.items():
        if len(record_ids) > 1:
            multiple_groups.append(
                {
                    "material": match_material,
                    "manufacturer": match_manufacturer,
                    "record_ids": record_ids,
                }
            )
    diagnostic_notes = [
        "Records without a declared range/reference for a queried condition are excluded; "
        "missing bounds are never treated as coverage.",
        "No default material or automatic material selection is performed by this function.",
    ]
    if len(matches) > 1:
        diagnostic_notes.append(
            f"matched_count={len(matches)} > 1: multiple records satisfy the query; inspect "
            "matches/match_details and pass record_id when a single record is required."
        )
    if overlap_groups:
        diagnostic_notes.append(
            "frequency_hz lies in overlapping declared frequency ranges of multiple same-material "
            "records; see diagnostics.overlap and the 'overlap:' warnings in match_details."
        )
    if gap_hits:
        diagnostic_notes.append(
            "frequency_hz lies in a gap between declared same-material frequency bands; no record "
            "was invented or widened (see diagnostics.frequency_gap)."
        )

    diagnostics: dict[str, Any] = {
        "query": {
            "material": material_q,
            "manufacturer": manufacturer_q,
            "temperature_c": temperature_q,
            "frequency_hz": frequency_q,
            "b_pk_t": b_q,
            "require_k_si": require_k_si,
            "record_id": record_id_q,
        },
        "conditions_queried": sorted(queried),
        "total_records_considered": len(pool),
        "matched_count": len(matches),
        "excluded_count": len(exclusions),
        "exclusions": exclusions,
        "match_details": match_details,
        "overlap": {
            "frequency_hz": frequency_q,
            "has_overlap": bool(overlap_groups),
            "groups": overlap_groups,
        },
        "multiple_matches": {
            "matched_count": len(matches),
            "has_multiple_matches": len(matches) > 1,
            "groups_with_multiple_matches": multiple_groups,
        },
        "frequency_gap": {
            "frequency_hz": frequency_q,
            "in_declared_gap": bool(gap_hits),
            "gaps": gap_hits,
        },
        "notes": diagnostic_notes,
    }
    return {"matches": matches, "diagnostics": diagnostics}


# ---------------------------------------------------------------------------
# Calculation
# ---------------------------------------------------------------------------


def _append_domain_notes(message: str, notes: list[str]) -> str:
    if not notes:
        return message
    return message + "\nNotes:\n" + "\n".join(f"  - {note}" for note in notes)


def _domain_error_message(
    material: str,
    frequency_hz: float,
    b_pk_t: float,
    temperature_c: float,
    candidates: list[tuple[dict[str, Any], dict[str, dict[str, Any]]]],
    *,
    extra_notes: list[str] | None = None,
) -> str:
    lines = [
        f"no record for material {material!r} covers the requested conditions "
        f"(frequency_hz={_num(frequency_hz)} Hz, b_pk_t={_num(b_pk_t)} T, "
        f"temperature_c={_num(temperature_c)} C) within its declared/reference domain; "
        "missing bounds are not treated as coverage (allow_extrapolation=False)."
    ]
    for record, assessment in candidates:
        reasons = [
            f"{dimension}: {assessment[dimension]['reason']}"
            for dimension in ("frequency_hz", "b_pk_t", "temperature_c")
            if not assessment[dimension]["covered"]
        ]
        lines.append(f"  - {record['record_id']}: " + "; ".join(reasons))
    lines.append(
        "Pass allow_extrapolation=True (and record_id=<id> if more than one record remains) "
        "to override explicitly."
    )
    return _append_domain_notes("\n".join(lines), extra_notes or [])


def _discrete_temperature_error(
    material: str,
    temperature_c: float,
    material_pool: list[dict[str, Any]],
    *,
    for_extrapolation: bool,
    extra_notes: list[str] | None = None,
) -> str:
    discrete = sorted(
        {float(record["temp_c"]) for record in material_pool if "temperature_factor" not in record}
    )
    available = ", ".join(_num(value) for value in discrete) if discrete else "none"
    base = (
        f"no record for material {material!r} at temperature_c={_num(temperature_c)} C: "
        f"stored discrete temperatures are [{available}] C and no temperature interpolation rule is declared"
    )
    if for_extrapolation:
        message = (
            base
            + "; allow_extrapolation=True without record_id does not choose among records. "
            "Pass record_id=<id> with allow_extrapolation=True to use one record outside its "
            "stored temperature explicitly."
        )
    else:
        message = (
            base
            + ". Pass record_id=<id> with allow_extrapolation=True to use one record outside its "
            "stored temperature explicitly."
        )
    return _append_domain_notes(message, extra_notes or [])


def steinmetz_loss_density(
    material: Any,
    frequency_hz: Any,
    b_pk_t: Any,
    temperature_c: Any,
    record_id: Any = None,
    *,
    manufacturer: Any = None,
    allow_extrapolation: bool = False,
    path: Any = None,
    records: Iterable[Any] | None = None,
    verify_status: Any = None,
) -> dict[str, Any]:
    """Compute classical sinusoidal Steinmetz loss density from dataset records.

    ``material``, ``frequency_hz``, ``b_pk_t`` and ``temperature_c`` are all
    required; there is no default material and no default temperature.  A
    record is used only when it covers all three conditions within its
    declared range/reference point.  If not, ``ValueError`` is raised unless
    ``allow_extrapolation=True`` is passed explicitly, in which case
    ``extrapolation`` is ``True`` and every unmet/undeclared condition is
    listed in ``warnings``.  ``allow_extrapolation=True`` never interpolates
    discrete temperatures and never chooses between multiple equally
    compatible records: pass ``record_id`` to select explicitly.

    Polynomial (``temperature_factor``) rows are additionally bounded to a
    temperature range: a recorded ``temperature_range_c`` if present, else the
    implementation default ``POLYNOMIAL_TEMPERATURE_BOUNDS_C`` (-40..200 degC,
    not vendor-declared); outside it the call raises unless
    ``allow_extrapolation=True``.  Overlapping same-material declared bands
    (e.g. 3C98 at 100/300 kHz) and gaps between declared bands (3F36 1 Hz gaps)
    are reported as ``'overlap:'``/``'gap:'`` warnings and in
    ``conditions['frequency_overlap']``/``conditions['frequency_gap']`` even
    when ``record_id`` is explicit; they never alter the existing rejection or
    numeric behaviour.

    The calculation calls :func:`planarmag.analytical.core_loss.volumetric_loss_steinmetz`
    with the SI coefficient ``k_SI``, ``alpha`` and ``beta``.

    Returns a dict with ``pv_w_m3``, ``record_id``, ``material``,
    ``manufacturer``, ``source_url``, ``conditions``, ``units``, ``warnings``,
    ``extrapolation``, ``extrapolation_reasons``, ``k_si``, ``alpha``,
    ``beta``, ``k_source``, ``verification_status`` and ``provenance``.
    """
    if not isinstance(material, str) or not material.strip():
        raise ValueError(
            f"material must be an explicit non-empty string; no default material is assumed, got {material!r}"
        )
    material_q = material.strip()
    frequency = _required_number("frequency_hz", frequency_hz, positive=True)
    b_value = _required_number("b_pk_t", b_pk_t, nonnegative=True)
    temperature = _required_number("temperature_c", temperature_c)
    record_id_q = _optional_string("record_id", record_id)
    manufacturer_q = _optional_string("manufacturer", manufacturer)
    if not isinstance(allow_extrapolation, bool):
        raise ValueError(f"allow_extrapolation must be a bool, got {allow_extrapolation!r}")

    pool = _prepare_records(records, path, verify_status)
    material_pool = [
        record
        for record in pool
        if _eq_ci(record["material"], material_q)
        and (manufacturer_q is None or _eq_ci(record["manufacturer"], manufacturer_q))
    ]
    if not material_pool:
        available_materials = sorted({record["material"] for record in pool})
        suffix = f" and manufacturer {manufacturer_q!r}" if manufacturer_q is not None else ""
        raise ValueError(
            f"no Steinmetz records found for material {material_q!r}{suffix}; "
            f"available materials: {available_materials}; no default material is selected"
        )

    # Overlap and gap information is derived from the full material pool before
    # any record_id selection, so explicit record_id use still surfaces them.
    overlap_groups = _overlap_groups(material_pool, frequency, temperature_c=temperature)
    gap_hits = _gaps_covering_frequency(_material_frequency_gaps(material_pool), frequency)
    domain_notes = [f"overlap: {group['message']}" for group in overlap_groups] + [
        f"gap: {gap['message']}" for gap in gap_hits
    ]

    extrapolation_reasons: list[str] = []
    selected: dict[str, Any]
    assessment: dict[str, dict[str, Any]]

    if record_id_q is not None:
        id_matches = [record for record in pool if record["record_id"] == record_id_q]
        if not id_matches:
            raise ValueError(f"record_id {record_id_q!r} was not found in the dataset")
        selected = id_matches[0]
        if not _eq_ci(selected["material"], material_q):
            raise ValueError(
                f"record_id {record_id_q!r} belongs to material {selected['material']!r}, "
                f"not the requested material {material_q!r}"
            )
        if manufacturer_q is not None and not _eq_ci(selected["manufacturer"], manufacturer_q):
            raise ValueError(
                f"record_id {record_id_q!r} belongs to manufacturer {selected['manufacturer']!r}, "
                f"not the requested manufacturer {manufacturer_q!r}"
            )
        assessment = _assess_record(selected, frequency, b_value, temperature)
        extrapolation_reasons = [
            assessment[dimension]["reason"]
            for dimension in ("frequency_hz", "b_pk_t", "temperature_c")
            if not assessment[dimension]["covered"]
        ]
        if extrapolation_reasons and not allow_extrapolation:
            details = "\n".join(f"  - {reason}" for reason in extrapolation_reasons)
            raise ValueError(
                _append_domain_notes(
                    f"record {record_id_q!r} does not cover the requested conditions within its "
                    f"declared/reference domain:\n{details}\n"
                    "Pass allow_extrapolation=True to use this record explicitly outside/without declared coverage.",
                    domain_notes,
                )
            )
    else:
        assessed = [
            (record, _assess_record(record, frequency, b_value, temperature))
            for record in material_pool
        ]
        temperature_compatible = [
            (record, result)
            for record, result in assessed
            if result["temperature_c"]["status"] != "discrete_mismatch"
        ]
        full_matches = [
            (record, result)
            for record, result in temperature_compatible
            if all(result[dimension]["covered"] for dimension in ("frequency_hz", "b_pk_t", "temperature_c"))
        ]
        if len(full_matches) == 1:
            selected, assessment = full_matches[0]
        elif len(full_matches) > 1:
            ids = [record["record_id"] for record, _ in full_matches]
            raise ValueError(
                _append_domain_notes(
                    f"ambiguous: {len(full_matches)} records for material {material_q!r} cover "
                    f"frequency_hz={_num(frequency)}, b_pk_t={_num(b_value)}, "
                    f"temperature_c={_num(temperature)} ({ids}); pass record_id explicitly",
                    domain_notes,
                )
            )
        elif not allow_extrapolation:
            if not temperature_compatible:
                raise ValueError(
                    _discrete_temperature_error(
                        material_q,
                        temperature,
                        material_pool,
                        for_extrapolation=False,
                        extra_notes=domain_notes,
                    )
                )
            raise ValueError(
                _domain_error_message(
                    material_q,
                    frequency,
                    b_value,
                    temperature,
                    temperature_compatible,
                    extra_notes=domain_notes,
                )
            )
        else:
            if not temperature_compatible:
                raise ValueError(
                    _discrete_temperature_error(
                        material_q,
                        temperature,
                        material_pool,
                        for_extrapolation=True,
                        extra_notes=domain_notes,
                    )
                )

            def _violations(result: dict[str, dict[str, Any]]) -> int:
                return sum(
                    1
                    for dimension in ("frequency_hz", "b_pk_t", "temperature_c")
                    if result[dimension]["status"]
                    in ("violation", "reference_mismatch", "discrete_mismatch", "temperature_out_of_range")
                )

            minimum = min(_violations(result) for _, result in temperature_compatible)
            best = [
                (record, result)
                for record, result in temperature_compatible
                if _violations(result) == minimum
            ]
            if len(best) != 1:
                ids = [record["record_id"] for record, _ in best]
                raise ValueError(
                    _append_domain_notes(
                        f"extrapolation is ambiguous for material {material_q!r} at "
                        f"frequency_hz={_num(frequency)}, b_pk_t={_num(b_value)}, "
                        f"temperature_c={_num(temperature)}: {len(best)} equally compatible records "
                        f"({ids}); allow_extrapolation=True does not invent a record choice. "
                        "Pass record_id explicitly with allow_extrapolation=True.",
                        domain_notes,
                    )
                )
            selected, assessment = best[0]
            extrapolation_reasons = [
                f"{dimension}: {assessment[dimension]['reason']}"
                for dimension in ("frequency_hz", "b_pk_t", "temperature_c")
                if not assessment[dimension]["covered"]
            ]

    extrapolation = bool(extrapolation_reasons)
    k_extra_warnings: list[str] = []
    k_si, k_source, factor_value = _resolve_k_si(selected, temperature, k_extra_warnings)
    alpha = float(selected["alpha"])
    beta = float(selected["beta"])
    try:
        pv_w_m3 = volumetric_loss_steinmetz(frequency, b_value, k_si, alpha, beta)
    except ValueError as exc:
        raise ValueError(f"record {selected['record_id']!r}: {exc}") from exc

    overlap_warnings: list[str] = []
    for overlap_group in overlap_groups:
        suffix = (
            f" (record_id={selected['record_id']!r} selected explicitly; overlap warning persists)"
            if record_id_q is not None and selected["record_id"] in overlap_group["record_ids"]
            else ""
        )
        overlap_warnings.append(f"overlap: {overlap_group['message']}{suffix}")
    gap_warnings = [f"gap: {gap['message']}" for gap in gap_hits]

    warnings: list[str] = [f"extrapolation: {reason}" for reason in extrapolation_reasons]
    warnings.extend(overlap_warnings)
    warnings.extend(gap_warnings)
    warnings.extend(k_extra_warnings)
    warnings.extend(_record_caveat_warnings(selected))
    notes = str(selected.get("notes", ""))
    if pv_w_m3 > 1.0e6 and "1000 mW/cm^3" in notes and "not reliable" in notes:
        warnings.append(
            "computed pv_w_m3 exceeds 1e6 W/m^3 (1000 mW/cm^3); the Ferroxcube workbook remarks "
            "state that results above this limit are not reliable."
        )

    declared_frequency = _frequency_range(selected)
    declared_b = _b_range(selected)
    temperature_factor = selected.get("temperature_factor")
    temperature_bound = _temperature_bound(selected)
    reference_point = None
    if any(selected.get(field) is not None for field in ("reference_f_hz", "reference_b_t", "reference_pv_kw_per_m3")):
        reference_point = {
            "frequency_hz": selected.get("reference_f_hz"),
            "b_t": selected.get("reference_b_t"),
            "pv_kw_per_m3": selected.get("reference_pv_kw_per_m3"),
        }

    if declared_b is None:
        b_range_basis = None
    elif declared_b[2]:
        b_range_basis = {
            "min_declared": True,
            "min_inferred": False,
            "min_source": "calculation_range_b_t",
            "max_source": "b_max_t",
            "note": "both bounds are recorded in the dataset (calculation_range_b_t / b_max_t).",
        }
    else:
        b_range_basis = {
            "min_declared": False,
            "min_inferred": True,
            "min_source": "inferred_nonnegative_floor_not_vendor_declared",
            "max_source": "b_max_t",
            "note": (
                "b_max_t is the only vendor-declared flux-density bound; the lower bound 0 T used "
                "for checking is an implementation inference, not vendor-declared."
            ),
        }

    if temperature_factor is not None:
        assert temperature_bound is not None
        temperature_model: dict[str, Any] = {
            "type": "vendor_temperature_polynomial",
            "model": temperature_factor["model"],
            "evaluated_factor_at_temperature_c": factor_value,
            "temperature_validity_range_declared": temperature_bound["declared"],
            "temperature_bound_c": {
                "min": temperature_bound["min_c"],
                "max": temperature_bound["max_c"],
            },
            "temperature_bound_source": temperature_bound["source"],
            "temperature_bound_is_implementation_default": not temperature_bound["declared"],
            "temperature_bound_note": temperature_bound["note"],
        }
    else:
        temperature_model = {"type": "discrete_exact", "temperature_interpolation": "not_defined"}

    conditions: dict[str, Any] = {
        "frequency_hz": frequency,
        "b_pk_t": b_value,
        "temperature_c": temperature,
        "waveform": "sinusoidal",
        "record_frequency_range_hz": (
            None
            if declared_frequency is None
            else {
                "min": declared_frequency[0],
                "max": declared_frequency[1],
                "upper_inclusive": declared_frequency[2],
                "rule": "[f_min, f_max]" if declared_frequency[2] else "[f_min, f_max)",
            }
        ),
        "record_b_range_t": None if declared_b is None else {"min": declared_b[0], "max": declared_b[1]},
        "record_b_range_basis": b_range_basis,
        "record_temp_c": float(selected["temp_c"]),
        "record_temperature_model": temperature_model,
        "frequency_overlap": {
            "frequency_hz": frequency,
            "has_overlap": bool(overlap_groups),
            "groups": overlap_groups,
        },
        "frequency_gap": {
            "frequency_hz": frequency,
            "in_declared_gap": bool(gap_hits),
            "gaps": gap_hits,
        },
        "reference_point": reference_point,
        "vendor_material_status": selected.get("vendor_material_status"),
        "domain_assessment": {
            dimension: {"status": assessment[dimension]["status"], "detail": assessment[dimension]["detail"]}
            for dimension in ("frequency_hz", "b_pk_t", "temperature_c")
        },
    }

    units = {
        "pv_w_m3": "W/m^3",
        "frequency_hz": "Hz",
        "b_pk_t": "T (peak, sinusoidal)",
        "temperature_c": "degC",
        "k_SI": "W/m^3 / (Hz^alpha * T^beta)",
        "formula": "P_v[W/m^3] = k_SI * frequency_hz^alpha * b_pk_t^beta",
    }

    provenance = {
        "record_id": selected["record_id"],
        "material": selected["material"],
        "manufacturer": selected["manufacturer"],
        "source_url": selected["source_url"],
        "source_title": selected["source_title"],
        "source_page_or_table": selected["source_page_or_table"],
        "retrieved_at": selected["retrieved_at"],
        "verification_status": selected["verification_status"],
        "source_type": selected.get("source_type"),
        "source_sha256": selected.get("source_sha256"),
        "mdt_response_sha256": selected.get("mdt_response_sha256"),
        "license_note": selected.get("license_note"),
        "usage_note": selected.get("usage_note"),
        "notes": selected.get("notes"),
    }

    return {
        "pv_w_m3": pv_w_m3,
        "record_id": selected["record_id"],
        "material": selected["material"],
        "manufacturer": selected["manufacturer"],
        "source_url": selected["source_url"],
        "conditions": conditions,
        "units": units,
        "warnings": warnings,
        "extrapolation": extrapolation,
        "extrapolation_reasons": extrapolation_reasons,
        "k_si": k_si,
        "alpha": alpha,
        "beta": beta,
        "k_source": k_source,
        "verification_status": selected["verification_status"],
        "provenance": provenance,
    }
