"""L4 low-energy measurement intake, validation and observation-only comparison (V0.1.6, hardened V0.1.8).

This module implements the intake gate planned in
``docs/workflows/l4_validation_plan_v015.md`` (sections 4.1, 4.2 and 5.2 item 3)
and specified in ``docs/workflows/l4_measurement_intake_v016.md``.
V0.1.8 hardening (``docs/workflows/l4_measurement_hardening_v018.md``) keeps the
record schema at 0.1.0 and adds explicit strict/preflight intake modes,
``formal_acceptance`` gates, and synthetic-record conversion quarantine.

Non-negotiable rules
--------------------
* No L4 measurement data exist in this repository.  This module never
  fabricates measurement values and never writes to the primary database or
  to ``datasets/`` / ``artifacts/`` on import; loading is read-only.
* Imported records are always ``UNVERIFIED_L4_IMPORT``.  Import can never
  promote a record to a verified/reviewed state.
* ``strict=False`` (default) is preflight only: legacy ``ok`` may stay ``True``
  for schema-valid records with missing/unverified raw files, but results are
  explicitly marked ``mode='preflight'`` / ``strict=False`` /
  ``formal_acceptance=False``.  Only ``strict=True`` with an explicit
  ``archive_root`` and all raw files present and SHA-256 verified can yield
  ``formal_acceptance=True``; persistence/calibration gates must check it
  (or call :func:`require_formal_acceptance`) and use
  ``IntakeResult.formally_accepted_records``.
* ``MeasurementResult`` (``planarmag.core.models``) is reused unchanged.  The
  richer ``L4MeasurementRecord`` attaches the extra L4 traceability fields
  (target quantity, SI value, k=1 uncertainty, temperature, instrument/operator,
  coupon tie, raw-file SHA-256, verification status) and converts to the core
  protocol object through :meth:`L4MeasurementRecord.to_measurement_result`.
  Synthetic records (``SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`` or any
  ``SYNTHETIC_*`` tag) are quarantined and never converted to
  ``MeasurementResult`` unless ``allow_synthetic_demo=True`` is explicitly
  passed, and that demo result remains obviously marked as not evidence.
* Comparison with reference model values is observation-only: it computes
  signed relative error and uncertainty-band coverage, and never calibrates,
  refits, promotes a model or releases hardware (hardware stays NOT_RELEASED).
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Literal, Mapping, Sequence

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from planarmag.core.io import sha256_file
from planarmag.core.models import (
    ArtifactRef,
    MeasurementResult,
    Provenance,
    SourceKind,
    ValidationStatus,
    now_utc,
)

# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------

L4_INTAKE_SCHEMA_VERSION = "0.1.0"
L4_RECORD_TYPE = "L4_MEASUREMENT_RECORD_V016"
L4_BATCH_TYPE = "L4_MEASUREMENT_BATCH_V016"
L4_EXAMPLE_ARTIFACT_TYPE = "L4_MEASUREMENT_INTAKE_EXAMPLE_V016"
COMPARISON_REPORT_TYPE = "L4_REFERENCE_COMPARISON_OBSERVATION_V016"

TIER_L4 = "L4_EXPERIMENT"
DEFAULT_VERIFICATION_STATUS = "UNVERIFIED_L4_IMPORT"
SYNTHETIC_EXAMPLE_MARKER = "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT"
MEASURED_DATA_CLASS = "MEASURED_L4"
HARDWARE_STATUS = "NOT_RELEASED"

#: Intake modes.  ``preflight`` is the backwards-compatible default and is
#: useful for schema checks before raw files are archived, but it can NEVER
#: grant formal intake acceptance.  ``strict`` requires an explicit
#: ``archive_root`` and passing hash/size/presence checks for every raw file.
INTAKE_MODE_PREFLIGHT = "preflight"
INTAKE_MODE_STRICT = "strict"

#: Formal intake acceptance status (software intake gate only; records remain
#: ``UNVERIFIED_L4_IMPORT`` and hardware remains ``NOT_RELEASED``).
ACCEPTANCE_STRICT_FORMAL = "STRICT_INTAKE_ACCEPTED_RAW_HASH_VERIFIED"
ACCEPTANCE_PREFLIGHT_ONLY = "PREFLIGHT_ONLY_NOT_FORMAL_ACCEPTANCE"
ACCEPTANCE_SYNTHETIC_DEMO = "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT"
ACCEPTANCE_REJECTED = "REJECTED"

#: Explicit synthetic tags such as ``SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`` or
#: ``SYNTHETIC_ONLY``.  Any record carrying such a tag is treated as synthetic
#: demo material, never as measured L4 evidence.
_SYNTHETIC_TAG_RE = re.compile(r"\bSYNTHETIC_[A-Z0-9_]+\b")

#: Low-energy bench plausibility window (roughly -100 degC .. +200 degC).
TEMPERATURE_MIN_K = 173.15
TEMPERATURE_MAX_K = 473.15

#: Verification statuses that would imply review/validation and therefore must
#: never be accepted from an imported record (only independent review outside
#: this module may change the state of a data package).
RESERVED_VERIFICATION_STATUSES = frozenset(
    {
        "VERIFIED",
        "VALIDATED",
        "VALIDATED_INTERNAL",
        "VALIDATED_EXTERNAL",
        "REVIEWED",
        "UNVALIDATED",
        "REJECTED",
        "SUPERSEDED",
    }
)

TargetQuantity = Literal[
    "r_dc",
    "r_ac",
    "leakage_inductance",
    "temperature_rise",
    "magnetizing_inductance",
    "thermal_resistance",
    "r_ac_over_r_dc",
]

MeasurementType = Literal[
    "dc_4wire",
    "ac_impedance",
    "short_circuit_lcr",
    "open_circuit_lcr",
    "temperature_rise",
    "thermal_resistance",
]

RawFileKind = Literal[
    "instrument_csv",
    "instrument_export",
    "test_log",
    "calibration_record",
    "thermal_image",
    "photo",
    "other",
]


@dataclass(frozen=True)
class QuantitySpec:
    """Allowed SI unit, convertible engineering units and semantics per quantity."""

    quantity: str
    si_unit: str
    #: unit label -> multiplicative factor to the SI unit
    units: Mapping[str, float]
    measurement_types: frozenset[str]
    #: "dc": frequency_hz must be 0.0; "ac": > 0.0; "any": >= 0.0
    frequency_rule: Literal["dc", "ac", "any"]
    sign: Literal["positive", "non_negative"]


QUANTITY_SPECS: dict[str, QuantitySpec] = {
    "r_dc": QuantitySpec(
        quantity="r_dc",
        si_unit="ohm",
        units={"ohm": 1.0, "mohm": 1e-3, "uohm": 1e-6, "kohm": 1e3},
        measurement_types=frozenset({"dc_4wire"}),
        frequency_rule="dc",
        sign="positive",
    ),
    "r_ac": QuantitySpec(
        quantity="r_ac",
        si_unit="ohm",
        units={"ohm": 1.0, "mohm": 1e-3, "uohm": 1e-6, "kohm": 1e3},
        measurement_types=frozenset({"ac_impedance"}),
        frequency_rule="ac",
        sign="positive",
    ),
    "leakage_inductance": QuantitySpec(
        quantity="leakage_inductance",
        si_unit="H",
        units={"H": 1.0, "mH": 1e-3, "uH": 1e-6, "nH": 1e-9},
        measurement_types=frozenset({"short_circuit_lcr"}),
        frequency_rule="ac",
        sign="positive",
    ),
    "temperature_rise": QuantitySpec(
        quantity="temperature_rise",
        si_unit="K",
        # A temperature *difference* in degC equals the same number in K and
        # one degF interval equals 5/9 K; the conversion is explicit and
        # carries provenance (no absolute-temperature offsets here).
        units={"K": 1.0, "mK": 1e-3, "degC": 1.0, "degF": 5.0 / 9.0},
        measurement_types=frozenset({"temperature_rise"}),
        frequency_rule="any",
        sign="non_negative",
    ),
    "magnetizing_inductance": QuantitySpec(
        quantity="magnetizing_inductance",
        si_unit="H",
        units={"H": 1.0, "mH": 1e-3, "uH": 1e-6, "nH": 1e-9},
        measurement_types=frozenset({"open_circuit_lcr"}),
        frequency_rule="ac",
        sign="positive",
    ),
    "thermal_resistance": QuantitySpec(
        quantity="thermal_resistance",
        si_unit="K/W",
        units={"K/W": 1.0, "mK/W": 1e-3, "degC/W": 1.0},
        measurement_types=frozenset({"thermal_resistance"}),
        frequency_rule="any",
        sign="positive",
    ),
    "r_ac_over_r_dc": QuantitySpec(
        quantity="r_ac_over_r_dc",
        si_unit="1",
        units={"1": 1.0, "%": 0.01},
        measurement_types=frozenset({"ac_impedance"}),
        frequency_rule="ac",
        sign="positive",
    ),
}

SI_UNITS: frozenset[str] = frozenset(spec.si_unit for spec in QUANTITY_SPECS.values())


# ---------------------------------------------------------------------------
# Low-level helpers and validators
# ---------------------------------------------------------------------------


def _coerce_finite_float(value: Any) -> float:
    """Accept only JSON numbers (int/float, not bool) that are finite."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("must be a finite number (boolean and string values are rejected)")
    try:
        result = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError("must be a finite number within float range") from exc
    if not math.isfinite(result):
        raise ValueError("must be finite (NaN/Infinity rejected)")
    return result


FiniteFloat = Annotated[float, BeforeValidator(_coerce_finite_float)]
PositiveFiniteFloat = Annotated[float, BeforeValidator(_coerce_finite_float), Field(gt=0)]
NonNegativeFiniteFloat = Annotated[float, BeforeValidator(_coerce_finite_float), Field(ge=0)]

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
ShortNote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
MeasurementIdStr = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=3, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$"),
]
SampleIdStr = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=3, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$"),
]

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_WIN_DRIVE_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]")
_UNC_RE = re.compile(r"\\\\[A-Za-z0-9_.\-$]+\\")
_POSIX_HOST_PREFIX_RE = re.compile(r"(?<![A-Za-z0-9_.\-/])/(?:home|Users|users|root|mnt|media|tmp|var|etc|opt|srv|data)/")
_FILE_URI_RE = re.compile(r"file://", re.IGNORECASE)


def _rel_close(a: float, b: float, rel_tol: float = 1e-9) -> bool:
    if not (math.isfinite(a) and math.isfinite(b)):
        return False
    return abs(a - b) <= rel_tol * max(abs(a), abs(b), 1e-300)


def _is_json_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _normalize_relative_path(path: Any) -> str:
    """Validate and normalize an archive-relative POSIX path."""
    if not isinstance(path, str):
        raise ValueError("raw file path must be a string")
    if not path or path != path.strip():
        raise ValueError("raw file path must be a non-empty string without surrounding whitespace")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in path):
        raise ValueError("raw file path must not contain control characters")
    lowered = path.lower()
    if lowered.startswith("file:") or "://" in path:
        raise ValueError("raw file path must be a relative archive path, not a URI")
    if ":" in path:
        raise ValueError("raw file path must not contain ':' (drive letter or URI scheme)")
    if path.startswith(("/", "\\", "~")):
        raise ValueError(
            "raw file path must be relative to the L4 archive root (no leading slash, backslash, drive or '~')"
        )
    if "<" in path or ">" in path:
        raise ValueError("raw file path must be a concrete archive-relative path, not a <PLACEHOLDER>")
    if "$" in path:
        raise ValueError("raw file path must be concrete; environment-variable placeholders are not allowed")
    normalized = path.replace("\\", "/")
    if normalized.endswith("/"):
        raise ValueError("raw file path must point to a file, not a directory")
    parts = normalized.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("raw file path must not contain empty, '.' or '..' segments")
    return normalized


def _find_host_path_offenders(value: Any, path: str = "") -> list[str]:
    """Recursively flag absolute host paths, file URIs and control characters."""
    offenders: list[str] = []
    if isinstance(value, str):
        label = path or "<record>"
        if (
            _WIN_DRIVE_RE.search(value)
            or _UNC_RE.search(value)
            or _POSIX_HOST_PREFIX_RE.search(value)
            or _FILE_URI_RE.search(value)
        ):
            offenders.append(f"{label}: absolute host path or file URI is not allowed")
        if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in value):
            offenders.append(f"{label}: control character is not allowed")
    elif isinstance(value, Mapping):
        for key, item in value.items():
            child = f"{path}.{key}" if path else str(key)
            offenders.extend(_find_host_path_offenders(item, child))
    elif isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            offenders.extend(_find_host_path_offenders(item, f"{path}[{idx}]"))
    return offenders


def _parse_iso_datetime(value: Any, field_name: str) -> datetime:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{field_name} must be a non-empty ISO-8601 string without surrounding whitespace")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be ISO-8601 (e.g. 2026-01-15T09:30:00Z): {exc}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field_name} must include a timezone offset (e.g. 'Z' or '+00:00')")
    if not (2000 <= parsed.year <= 2100):
        raise ValueError(f"{field_name} year {parsed.year} is outside the supported range 2000..2100")
    return parsed


def convert_to_si(quantity: str, value: float, unit: str) -> float:
    """Convert a reported value to the SI unit of ``quantity``.

    Only explicitly supported units are accepted; unknown quantities or units
    raise ``ValueError``.  This is a pure arithmetic helper: records still
    require ``unit_conversion`` provenance whenever a non-SI reported unit is
    used.
    """
    spec = QUANTITY_SPECS.get(quantity)
    if spec is None:
        raise ValueError(f"unknown target_quantity {quantity!r}; supported: {', '.join(sorted(QUANTITY_SPECS))}")
    if not _is_json_number(value):
        raise ValueError("value must be a finite JSON number")
    try:
        numeric = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError("value must be a finite number within float range") from exc
    if not math.isfinite(numeric):
        raise ValueError("value must be finite (NaN/Infinity rejected)")
    if unit not in spec.units:
        raise ValueError(
            f"unit {unit!r} is not accepted for {quantity!r}; accepted units: {', '.join(spec.units)}"
        )
    result = numeric * spec.units[unit]
    if not math.isfinite(result):
        raise ValueError("converted value is not finite")
    if result < 0.0:
        raise ValueError(f"converted value must be non-negative for L4 target quantity {quantity!r}")
    if spec.sign == "positive" and not result > 0.0:
        raise ValueError(
            f"converted value must be strictly positive for L4 target quantity {quantity!r} "
            "(zero or underflowed values are rejected; record validation also rejects zero)"
        )
    return result


# ---------------------------------------------------------------------------
# Pydantic models: extended L4 record (the core MeasurementResult is untouched)
# ---------------------------------------------------------------------------


class L4Excitation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["current", "voltage"]
    level: PositiveFiniteFloat
    unit: Literal["A_dc", "A_rms", "A_peak", "V_dc", "V_rms", "V_peak"]
    convention: Literal["dc", "rms", "peak"]
    reversed: bool = False

    @field_validator("reversed", mode="before")
    @classmethod
    def _check_reversed_bool(cls, value: Any) -> Any:
        if not isinstance(value, bool):
            raise ValueError("excitation.reversed must be a JSON boolean")
        return value

    @model_validator(mode="after")
    def _check_excitation_unit(self) -> "L4Excitation":
        prefix = "A" if self.kind == "current" else "V"
        expected = f"{prefix}_{self.convention}"
        if self.unit != expected:
            raise ValueError(
                f"excitation.unit {self.unit!r} is inconsistent with kind={self.kind!r} and "
                f"convention={self.convention!r}; expected {expected!r}"
            )
        return self


class L4Calibration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    open: bool | None = None
    short: bool | None = None
    load: bool | None = None
    reference_check: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("open", "short", "load", mode="before")
    @classmethod
    def _check_bool_flags(cls, value: Any) -> Any:
        if value is not None and not isinstance(value, bool):
            raise ValueError("calibration open/short/load flags must be JSON booleans or null")
        return value


class L4Conditions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    measurement_type: MeasurementType
    frequency_hz: FiniteFloat = Field(ge=0)
    excitation: L4Excitation
    calibration: L4Calibration | None = None
    sop_id: NonEmptyStr | None = None
    humidity_rh: FiniteFloat | None = Field(default=None, ge=0, le=100)
    ambient_temperature_k: FiniteFloat | None = Field(
        default=None, ge=TEMPERATURE_MIN_K, le=TEMPERATURE_MAX_K
    )
    repetitions: int | None = Field(default=None, ge=1, le=1000)
    fixture: NonEmptyStr | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("repetitions", mode="before")
    @classmethod
    def _check_repetitions(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("conditions.repetitions must be an integer")
        return value


class L4Instrument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: NonEmptyStr
    serial: NonEmptyStr
    cal_due_utc: NonEmptyStr
    fixture: NonEmptyStr | None = None

    @field_validator("cal_due_utc")
    @classmethod
    def _check_cal_due(cls, value: str) -> str:
        if not _DATE_RE.fullmatch(value):
            raise ValueError("instrument.cal_due_utc must be an ISO date YYYY-MM-DD")
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"instrument.cal_due_utc is not a valid calendar date: {exc}") from exc
        return value


class L4Uncertainty(BaseModel):
    model_config = ConfigDict(extra="forbid")

    standard_k1_si: NonNegativeFiniteFloat
    coverage_factor: FiniteFloat = Field(ge=1.0, le=10.0)
    expanded_si: NonNegativeFiniteFloat | None = None
    method: NonEmptyStr
    budget_id: NonEmptyStr

    @model_validator(mode="after")
    def _check_expanded(self) -> "L4Uncertainty":
        if self.expanded_si is None:
            return self
        expected = self.coverage_factor * self.standard_k1_si
        if self.expanded_si < self.standard_k1_si:
            raise ValueError("uncertainty.expanded_si must be >= uncertainty.standard_k1_si")
        if self.standard_k1_si == 0.0 and self.expanded_si != 0.0:
            raise ValueError("uncertainty.expanded_si must be 0 when standard_k1_si is 0")
        if not _rel_close(self.expanded_si, expected, rel_tol=1e-6):
            raise ValueError(
                f"uncertainty.expanded_si {self.expanded_si!r} is inconsistent with "
                f"coverage_factor {self.coverage_factor!r} * standard_k1_si {self.standard_k1_si!r} = {expected!r}"
            )
        return self


class L4UnitConversion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_unit: NonEmptyStr
    to_unit: NonEmptyStr
    factor: PositiveFiniteFloat
    provenance: NonEmptyStr


class L4Coupon(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sample_id: SampleIdStr
    coupon_class: Literal["A_single_foil", "B_stack", "C_via", "D_transformer"]
    geometry_id: NonEmptyStr
    geometry_basis: Literal["as_built", "nominal"]
    material_id: NonEmptyStr
    material_name: NonEmptyStr
    geometry_version: NonEmptyStr | None = None
    material_version: NonEmptyStr | None = None


class L4RawFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: RawFileKind
    path: str
    sha256: str
    size_bytes: int | None = None
    description: str | None = Field(default=None, max_length=500)

    @field_validator("path")
    @classmethod
    def _check_path(cls, value: str) -> str:
        return _normalize_relative_path(value)

    @field_validator("sha256")
    @classmethod
    def _check_sha256(cls, value: str) -> str:
        if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
            raise ValueError("sha256 must be 64 lowercase hexadecimal characters")
        if len(set(value)) <= 1:
            raise ValueError("sha256 placeholder (single repeated character) is not allowed")
        return value

    @field_validator("size_bytes", mode="before")
    @classmethod
    def _check_size_bytes(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("raw_files.size_bytes must be a non-negative integer")
        return value


class L4Provenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_ref: NonEmptyStr
    version: NonEmptyStr | None = None
    note: str | None = Field(default=None, max_length=1000)


class L4MeasurementRecord(BaseModel):
    """Strict, extended L4 measurement record (intake schema v016).

    Field names without an engineering-unit suffix are SI
    (``value_si``, ``uncertainty.standard_k1_si``, ``uncertainty.expanded_si``,
    ``temperature_k``, ``conditions.frequency_hz``,
    ``conditions.ambient_temperature_k``).  Engineering units are only allowed
    in ``reported_value`` / ``reported_unit`` together with an explicit
    ``unit_conversion`` carrying provenance.
    """

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["0.1.0"] = "0.1.0"
    record_type: Literal["L4_MEASUREMENT_RECORD_V016"] = "L4_MEASUREMENT_RECORD_V016"
    data_class: Literal["MEASURED_L4", "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT"] = MEASURED_DATA_CLASS

    measurement_id: MeasurementIdStr
    sample_id: SampleIdStr
    coupon: L4Coupon

    target_quantity: TargetQuantity
    value_si: FiniteFloat
    unit: NonEmptyStr
    reported_value: FiniteFloat | None = None
    reported_unit: NonEmptyStr | None = None
    unit_conversion: L4UnitConversion | None = None

    uncertainty: L4Uncertainty
    temperature_k: FiniteFloat
    conditions: L4Conditions

    measured_at: str
    operator: NonEmptyStr
    instrument: L4Instrument

    tier: Literal["L4_EXPERIMENT"]
    raw_files: list[L4RawFile] = Field(min_length=1)
    verification_status: NonEmptyStr = DEFAULT_VERIFICATION_STATUS
    provenance: L4Provenance | None = None
    notes: str | None = Field(default=None, max_length=4000)

    # -- field validators ---------------------------------------------------

    @field_validator("verification_status", mode="before")
    @classmethod
    def _check_verification_status(cls, value: Any) -> str:
        if value == DEFAULT_VERIFICATION_STATUS:
            return DEFAULT_VERIFICATION_STATUS
        label = repr(value) if isinstance(value, str) else type(value).__name__
        raise ValueError(
            f"verification_status {label} is not allowed at intake: imported L4 records must be "
            f"{DEFAULT_VERIFICATION_STATUS!r}; they cannot self-declare a verified/reviewed status "
            f"(reserved: {', '.join(sorted(RESERVED_VERIFICATION_STATUSES))})"
        )

    # -- cross-field checks -------------------------------------------------

    @model_validator(mode="after")
    def _check_consistency(self) -> "L4MeasurementRecord":
        spec = QUANTITY_SPECS[self.target_quantity]

        if self.unit != spec.si_unit:
            raise ValueError(
                f"unit must be the SI unit {spec.si_unit!r} for target_quantity {self.target_quantity!r} "
                f"(got {self.unit!r}); use reported_value/reported_unit/unit_conversion for engineering units"
            )
        if spec.sign == "positive" and not self.value_si > 0.0:
            raise ValueError(f"value_si must be strictly positive for {self.target_quantity!r} (got {self.value_si!r})")
        if spec.sign == "non_negative" and self.value_si < 0.0:
            raise ValueError(f"value_si must be non-negative for {self.target_quantity!r} (got {self.value_si!r})")

        self._check_reported_conversion(spec)

        if self.coupon.sample_id != self.sample_id:
            raise ValueError(
                f"coupon.sample_id {self.coupon.sample_id!r} must match top-level sample_id {self.sample_id!r}"
            )
        if not (TEMPERATURE_MIN_K <= self.temperature_k <= TEMPERATURE_MAX_K):
            raise ValueError(
                f"temperature_k {self.temperature_k!r} is outside the supported low-energy bench range "
                f"[{TEMPERATURE_MIN_K}, {TEMPERATURE_MAX_K}] K"
            )

        self._check_conditions(spec)

        measured_dt = _parse_iso_datetime(self.measured_at, "measured_at")
        due = date.fromisoformat(self.instrument.cal_due_utc)
        measured_date_utc = measured_dt.astimezone(timezone.utc).date()
        if due < measured_date_utc:
            raise ValueError(
                f"instrument.cal_due_utc {self.instrument.cal_due_utc} is before the measurement date "
                f"{measured_date_utc.isoformat()} (instrument calibration expired)"
            )

        self._check_uncertainty_relation()

        paths = [raw.path for raw in self.raw_files]
        if len(set(paths)) != len(paths):
            raise ValueError("raw_files paths must be unique within a record")

        offenders = _find_host_path_offenders(self.model_dump(mode="python"))
        if offenders:
            raise ValueError("; ".join(offenders))
        return self

    def _check_reported_conversion(self, spec: QuantitySpec) -> None:
        reported_value = self.reported_value
        reported_unit = self.reported_unit
        conversion = self.unit_conversion
        if (reported_value is None) != (reported_unit is None):
            raise ValueError("reported_value and reported_unit must be provided together")
        if reported_value is None:
            if conversion is not None:
                raise ValueError("unit_conversion requires reported_value and reported_unit")
            return
        if reported_unit not in spec.units:
            raise ValueError(
                f"reported_unit {reported_unit!r} is not an accepted unit for {self.target_quantity!r}; "
                f"accepted: {', '.join(spec.units)}"
            )
        factor = spec.units[reported_unit]
        expected_si = reported_value * factor
        if not math.isfinite(expected_si) or not _rel_close(self.value_si, expected_si, rel_tol=1e-9):
            raise ValueError(
                f"value_si {self.value_si!r} is inconsistent with reported_value {reported_value!r} * "
                f"factor {factor!r} = {expected_si!r} for reported_unit {reported_unit!r}"
            )
        if reported_unit != spec.si_unit and conversion is None:
            raise ValueError(
                f"reported_unit {reported_unit!r} is not the SI unit {spec.si_unit!r}; "
                "an explicit unit_conversion block with provenance is required"
            )
        if conversion is not None:
            if conversion.from_unit != reported_unit:
                raise ValueError(
                    f"unit_conversion.from_unit {conversion.from_unit!r} must equal reported_unit {reported_unit!r}"
                )
            if conversion.to_unit != spec.si_unit:
                raise ValueError(
                    f"unit_conversion.to_unit {conversion.to_unit!r} must equal the SI unit {spec.si_unit!r}"
                )
            if not _rel_close(conversion.factor, factor, rel_tol=1e-9):
                raise ValueError(
                    f"unit_conversion.factor {conversion.factor!r} must equal {factor!r} for "
                    f"{reported_unit!r} -> {spec.si_unit!r}"
                )
            if len(conversion.provenance) < 3:
                raise ValueError("unit_conversion.provenance must be a meaningful non-empty string")

    def _check_conditions(self, spec: QuantitySpec) -> None:
        cond = self.conditions
        if cond.measurement_type not in spec.measurement_types:
            raise ValueError(
                f"conditions.measurement_type {cond.measurement_type!r} is not valid for "
                f"{self.target_quantity!r}; expected one of {sorted(spec.measurement_types)}"
            )
        freq = cond.frequency_hz
        if spec.frequency_rule == "dc" and freq != 0.0:
            raise ValueError(f"conditions.frequency_hz must be 0.0 for DC quantity {self.target_quantity!r}")
        if spec.frequency_rule == "ac" and not freq > 0.0:
            raise ValueError(f"conditions.frequency_hz must be > 0 for AC quantity {self.target_quantity!r}")
        convention = cond.excitation.convention
        if freq > 0.0 and convention == "dc":
            raise ValueError("conditions.excitation.convention 'dc' is inconsistent with frequency_hz > 0")
        if freq == 0.0 and convention != "dc":
            raise ValueError("conditions.excitation.convention must be 'dc' when frequency_hz == 0.0")

    def _check_uncertainty_relation(self) -> None:
        u1 = self.uncertainty.standard_k1_si
        if self.value_si != 0.0 and u1 >= abs(self.value_si):
            raise ValueError(
                f"uncertainty.standard_k1_si {u1!r} must be < |value_si| {abs(self.value_si)!r} "
                "(relative standard uncertainty >= 100% is not plausible)"
            )

    # -- synthetic tag detection -------------------------------------------

    def synthetic_tags(self) -> tuple[str, ...]:
        """Return explicit synthetic tags found in this record (sorted).

        ``data_class == SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`` and any string
        field containing an uppercase ``SYNTHETIC_*`` tag (for example
        ``SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`` or ``SYNTHETIC_ONLY``) mark the
        record as synthetic demo material, never measured L4 evidence.
        """
        tags: set[str] = set()
        if self.data_class == SYNTHETIC_EXAMPLE_MARKER:
            tags.add(SYNTHETIC_EXAMPLE_MARKER)

        def walk(value: Any) -> None:
            if isinstance(value, str):
                tags.update(_SYNTHETIC_TAG_RE.findall(value))
            elif isinstance(value, Mapping):
                for key, item in value.items():
                    if isinstance(key, str):
                        tags.update(_SYNTHETIC_TAG_RE.findall(key))
                    walk(item)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    walk(item)

        walk(self.model_dump(mode="json"))
        return tuple(sorted(tags))

    # -- adapter to the core protocol --------------------------------------

    def to_measurement_result(
        self,
        *,
        allow_synthetic_demo: bool = False,
    ) -> "MeasurementResult | SyntheticRecordQuarantine":
        """Convert to the unchanged core ``MeasurementResult`` protocol object.

        Measured (non-synthetic) records convert exactly as before: L4-specific
        fields are attached inside ``conditions`` (an open dict in
        ``MeasurementResult``), raw files become ``ArtifactRef`` entries with
        mandatory SHA-256, and provenance is ``source_kind=MEASUREMENT``,
        ``validation_status=UNVALIDATED``.  Direct record conversion does NOT
        prove strict archive verification; downstream persistence/calibration
        gates must check ``IntakeResult.formal_acceptance`` from a strict,
        archive-root-verified intake instead.

        Synthetic records (``SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`` or any
        ``SYNTHETIC_*`` tag) are NEVER converted to the core
        :class:`MeasurementResult` by default: a
        :class:`SyntheticRecordQuarantine` marker is returned instead.  Only an
        explicit ``allow_synthetic_demo=True`` returns a ``MeasurementResult``
        for demonstration, and even then provenance uses
        ``source_kind=PENDING_VALIDATION`` (not ``MEASUREMENT``) and explicit
        synthetic/not-evidence markers are attached in ``conditions`` and the
        provenance note.
        """
        if not isinstance(allow_synthetic_demo, bool):
            raise ValueError("allow_synthetic_demo must be a JSON boolean")
        tags = self.synthetic_tags()
        is_synthetic = bool(tags)
        if is_synthetic and not allow_synthetic_demo:
            return SyntheticRecordQuarantine(
                measurement_id=self.measurement_id,
                data_class=self.data_class,
                synthetic_tags=tags,
                provenance=Provenance(
                    source_kind=SourceKind.PENDING_VALIDATION,
                    source_ref=f"l4-intake:{self.measurement_id}",
                    version="synthetic-example-not-measurement",
                    validation_status=ValidationStatus.UNVALIDATED,
                    note=(
                        f"{SYNTHETIC_EXAMPLE_MARKER}; NOT_A_MEASUREMENT_RESULT; synthetic demo "
                        "material is quarantined and is not converted to the core MeasurementResult "
                        "unless allow_synthetic_demo=True; hardware NOT_RELEASED"
                    ),
                ),
            )
        cond = self.conditions
        conditions: dict[str, Any] = {
            "measurement_type": cond.measurement_type,
            "frequency_hz": cond.frequency_hz,
            "temperature_k": self.temperature_k,
            "excitation": cond.excitation.model_dump(mode="json"),
            "operator": self.operator,
            "test_date_utc": self.measured_at,
            "instrument": self.instrument.model_dump(mode="json"),
            "uncertainty": {
                "coverage_factor": self.uncertainty.coverage_factor,
                "expanded_si": self.uncertainty.expanded_si,
                "method": self.uncertainty.method,
                "budget_id": self.uncertainty.budget_id,
                "standard_k1_si": self.uncertainty.standard_k1_si,
            },
            "coupon": self.coupon.model_dump(mode="json"),
            "tier": self.tier,
            "verification_status": self.verification_status,
            "data_class": self.data_class,
            "reported_value": self.reported_value,
            "reported_unit": self.reported_unit,
            "formal_acceptance": False,
            "formal_acceptance_note": (
                "direct L4MeasurementRecord.to_measurement_result() conversion does not prove "
                "strict archive-root raw-file verification; use strict intake formal_acceptance"
            ),
            "synthetic_demo": bool(is_synthetic and allow_synthetic_demo),
            "not_measurement_evidence": bool(is_synthetic),
            "synthetic_tags_detected": list(tags),
            "l4_intake": {
                "schema": L4_RECORD_TYPE,
                "schema_version": self.schema_version,
                "target_quantity": self.target_quantity,
                "unit_conversion": (
                    self.unit_conversion.model_dump(mode="json") if self.unit_conversion is not None else None
                ),
                "formal_acceptance": False,
                "strict_archive_verification_proven": False,
                "synthetic_tags_detected": list(tags),
                "synthetic_demo_allowed": bool(is_synthetic and allow_synthetic_demo),
            },
        }
        for key in (
            "calibration",
            "sop_id",
            "humidity_rh",
            "ambient_temperature_k",
            "repetitions",
            "fixture",
            "notes",
        ):
            value = getattr(cond, key)
            if value is not None:
                conditions[key] = value.model_dump(mode="json") if isinstance(value, BaseModel) else value

        raw_artifacts = [
            ArtifactRef(
                kind=raw.kind,
                path=raw.path,
                sha256=raw.sha256,
                description=raw.description or f"L4 raw file ({raw.kind})",
            )
            for raw in self.raw_files
        ]

        if self.provenance is not None:
            source_ref = self.provenance.source_ref
            version = self.provenance.version or "l4-intake-v016"
            prov_note = self.provenance.note or ""
        else:
            source_ref = f"l4-intake:{self.measurement_id}"
            version = "l4-intake-v016"
            prov_note = ""
        if is_synthetic:
            note_parts = [
                f"{SYNTHETIC_EXAMPLE_MARKER}; SYNTHETIC_DEMO_NOT_MEASUREMENT_EVIDENCE",
                f"verification_status={self.verification_status}",
                "allow_synthetic_demo=True explicit demonstration conversion; not measurement evidence; "
                "independent review pending; not released",
                f"synthetic_tags={','.join(tags)}",
            ]
            source_kind = SourceKind.PENDING_VALIDATION
            version = "synthetic-demo-not-measurement"
        else:
            note_parts = [
                f"verification_status={self.verification_status}",
                "imported by l4_measurements; independent review pending; not released",
                "direct record conversion is not strict archive verification; formal acceptance not implied",
            ]
            source_kind = SourceKind.MEASUREMENT
        if prov_note:
            note_parts.append(prov_note)
        provenance = Provenance(
            source_kind=source_kind,
            source_ref=source_ref,
            version=version,
            validation_status=ValidationStatus.UNVALIDATED,
            note="; ".join(note_parts),
        )

        return MeasurementResult(
            measurement_id=self.measurement_id,
            sample_id=self.sample_id,
            geometry_id=self.coupon.geometry_id,
            conditions=conditions,
            values={self.target_quantity: self.value_si},
            uncertainties={self.target_quantity: self.uncertainty.standard_k1_si},
            units={self.target_quantity: self.unit},
            raw_artifacts=raw_artifacts,
            provenance=provenance,
        )


@dataclass(frozen=True)
class SyntheticRecordQuarantine:
    """Quarantine marker for synthetic L4 records (NOT a ``MeasurementResult``).

    Returned by :meth:`L4MeasurementRecord.to_measurement_result` when the
    record carries a ``SYNTHETIC_*`` tag and ``allow_synthetic_demo`` was not
    explicitly set to ``True``.  It deliberately carries no measurement values,
    samples or units, so downstream code cannot treat it as a core measurement
    object; ``not_measurement_evidence`` is always ``True``.
    """

    measurement_id: str
    data_class: str
    synthetic_tags: tuple[str, ...]
    provenance: Provenance
    is_measurement_result: bool = False
    not_measurement_evidence: bool = True
    quarantine_reason: str = (
        "synthetic record cannot be converted to core MeasurementResult unless "
        "allow_synthetic_demo=True is explicitly requested for demonstration"
    )


# ---------------------------------------------------------------------------
# Runtime validation (schema + raw file SHA-256)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RawFileCheck:
    path: str
    kind: str
    sha256_declared: str
    status: str
    sha256_actual: str | None = None
    size_bytes_declared: int | None = None
    size_bytes_actual: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RecordValidation:
    index: int
    input_measurement_id: str | None
    record: L4MeasurementRecord | None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    raw_file_checks: list[RawFileCheck] = field(default_factory=list)
    strict: bool = False
    archive_root_provided: bool = False

    @property
    def ok(self) -> bool:
        """True only when the record parsed and had no errors.

        In the default preflight mode (``strict=False``) this legacy flag can
        be ``True`` even when ``archive_root`` is missing or a raw file is
        absent/hash-unverified.  It is NOT formal intake acceptance: check
        :attr:`formal_acceptance` (requires ``strict=True`` and an explicit
        ``archive_root`` with every raw file ``HASH_VERIFIED``).
        """
        return self.record is not None and not self.errors

    @property
    def mode(self) -> str:
        return INTAKE_MODE_STRICT if self.strict else INTAKE_MODE_PREFLIGHT

    @property
    def preflight(self) -> bool:
        return not self.strict

    @property
    def synthetic_tags(self) -> tuple[str, ...]:
        return self.record.synthetic_tags() if self.record is not None else ()

    @property
    def formal_acceptance_blockers(self) -> list[str]:
        blockers: list[str] = []
        if not self.strict:
            blockers.append("strict_mode_disabled_preflight_only")
        if not self.archive_root_provided:
            blockers.append("archive_root_not_provided")
        if self.record is None:
            blockers.append("record_schema_invalid")
        if self.errors:
            blockers.append("record_errors_present")
        if self.synthetic_tags:
            blockers.append("synthetic_record_not_measurement")
        if not self.raw_file_checks:
            blockers.append("no_raw_file_checks")
        for check in self.raw_file_checks:
            if check.status != "HASH_VERIFIED":
                blockers.append(f"raw_file_not_hash_verified:{check.path}:{check.status}")
        return blockers

    @property
    def formal_acceptance(self) -> bool:
        """True only for strict + archive_root + error-free + all raw hashes verified.

        Synthetic/demo and synthetic-contaminated records are never accepted.
        This is a software raw-file intake gate only: ``verification_status``
        stays ``UNVERIFIED_L4_IMPORT`` and hardware stays ``NOT_RELEASED``.
        """
        return self.ok and not self.formal_acceptance_blockers

    @property
    def acceptance_status(self) -> str:
        if self.formal_acceptance:
            return ACCEPTANCE_STRICT_FORMAL
        if self.ok and self.synthetic_tags:
            return ACCEPTANCE_SYNTHETIC_DEMO
        if not self.ok:
            return ACCEPTANCE_REJECTED
        return ACCEPTANCE_PREFLIGHT_ONLY

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "measurement_id": self.input_measurement_id,
            "ok": self.ok,
            "mode": self.mode,
            "strict": self.strict,
            "preflight": self.preflight,
            "archive_root_provided": self.archive_root_provided,
            "formal_acceptance": self.formal_acceptance,
            "acceptance_status": self.acceptance_status,
            "formal_acceptance_blockers": list(self.formal_acceptance_blockers),
            "data_class": self.record.data_class if self.record is not None else None,
            "verification_status": self.record.verification_status if self.record is not None else None,
            "synthetic_tags": list(self.synthetic_tags),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "raw_file_checks": [check.as_dict() for check in self.raw_file_checks],
        }


@dataclass
class IntakeResult:
    source_name: str | None
    format: str
    artifact_status: str | None
    batch_errors: list[str] = field(default_factory=list)
    batch_warnings: list[str] = field(default_factory=list)
    validations: list[RecordValidation] = field(default_factory=list)
    strict: bool = False
    archive_root_provided: bool = False

    @property
    def records(self) -> list[L4MeasurementRecord]:
        """Schema/error-valid records; empty if the batch itself has errors.

        Legacy accessor: in default preflight mode this can include records
        whose raw files were not verified.  It is not formal acceptance; use
        :attr:`formally_accepted_records` for persistence/calibration gates.
        """
        if self.batch_errors:
            return []
        return [v.record for v in self.validations if v.ok and v.record is not None]

    @property
    def ok(self) -> bool:
        """Legacy batch validity flag; preflight mode can still be ``ok``.

        Check :attr:`formal_acceptance` before persisting records or using
        them for calibration.
        """
        return not self.batch_errors and bool(self.validations) and all(v.ok for v in self.validations)

    @property
    def mode(self) -> str:
        return INTAKE_MODE_STRICT if self.strict else INTAKE_MODE_PREFLIGHT

    @property
    def preflight(self) -> bool:
        return not self.strict

    @property
    def valid_record_count(self) -> int:
        return len(self.records)

    @property
    def formally_accepted_records(self) -> list[L4MeasurementRecord]:
        """Records only when strict archive-root formal acceptance passed.

        Always empty for preflight results (the default), for batches with
        missing/unverified raw files and for synthetic demo batches.  This is
        the only record accessor intended for persistence/calibration gates.
        """
        return list(self.records) if self.formal_acceptance else []

    @property
    def error_count(self) -> int:
        return len(self.batch_errors) + sum(len(v.errors) for v in self.validations)

    @property
    def warning_count(self) -> int:
        return len(self.batch_warnings) + sum(len(v.warnings) for v in self.validations)

    @property
    def is_synthetic_example(self) -> bool:
        if not self.validations:
            return False
        if self.artifact_status != SYNTHETIC_EXAMPLE_MARKER:
            return False
        records = [v.record for v in self.validations]
        return all(r is not None and r.data_class == SYNTHETIC_EXAMPLE_MARKER for r in records)

    @property
    def contains_synthetic_records(self) -> bool:
        return any(v.synthetic_tags for v in self.validations)

    @property
    def formal_acceptance_blockers(self) -> list[str]:
        blockers: list[str] = []
        if not self.strict:
            blockers.append("strict_mode_disabled_preflight_only")
        if not self.archive_root_provided:
            blockers.append("archive_root_not_provided")
        if not self.validations:
            blockers.append("no_validations")
        if self.batch_errors:
            blockers.append("batch_errors_present")
        for validation in self.validations:
            label = validation.input_measurement_id or f"index_{validation.index}"
            for blocker in validation.formal_acceptance_blockers:
                blockers.append(f"record[{label}]:{blocker}")
        if self.contains_synthetic_records:
            blockers.append("synthetic_records_present")
        return blockers

    @property
    def formal_acceptance(self) -> bool:
        """True only when the whole batch passed strict archive-root verification.

        Requires ``strict=True``, an explicit archive root, no batch/record
        errors, at least one record and every raw file of every record in
        status ``HASH_VERIFIED``.  Synthetic records are never formally
        accepted.  Preflight results (the default) always return ``False``.
        """
        return (
            self.strict
            and self.archive_root_provided
            and self.ok
            and bool(self.validations)
            and all(validation.formal_acceptance for validation in self.validations)
        )

    @property
    def acceptance_status(self) -> str:
        if self.formal_acceptance:
            return ACCEPTANCE_STRICT_FORMAL
        if self.ok and (self.is_synthetic_example or self.contains_synthetic_records):
            return ACCEPTANCE_SYNTHETIC_DEMO
        if not self.ok:
            return ACCEPTANCE_REJECTED
        return ACCEPTANCE_PREFLIGHT_ONLY

    def summary(self) -> dict[str, Any]:
        return {
            "source_name": self.source_name,
            "format": self.format,
            "artifact_status": self.artifact_status,
            "mode": self.mode,
            "strict": self.strict,
            "preflight": self.preflight,
            "archive_root_provided": self.archive_root_provided,
            "formal_acceptance": self.formal_acceptance,
            "acceptance_status": self.acceptance_status,
            "formal_acceptance_blockers": list(self.formal_acceptance_blockers),
            "contains_synthetic_records": self.contains_synthetic_records,
            "is_synthetic_example": self.is_synthetic_example,
            "ok": self.ok,
            "record_count": len(self.validations),
            "valid_record_count": self.valid_record_count,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "batch_errors": list(self.batch_errors),
            "batch_warnings": list(self.batch_warnings),
            "records": [v.as_dict() for v in self.validations],
        }


def _format_validation_error(exc: ValidationError) -> list[str]:
    messages: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ())) or "<record>"
        msg = str(err.get("msg", "invalid value")).removeprefix("Value error, ")
        messages.append(f"{loc}: {msg}")
    return messages or ["record failed validation"]


def _collect_record_warnings(record: L4MeasurementRecord) -> list[str]:
    warnings: list[str] = []
    if record.uncertainty.standard_k1_si == 0.0:
        warnings.append(
            "uncertainty.standard_k1_si is 0: no uncertainty budget recorded; coverage cannot be evaluated"
        )
    cond = record.conditions
    if cond.measurement_type in {"ac_impedance", "short_circuit_lcr", "open_circuit_lcr"}:
        cal = cond.calibration
        if cal is None:
            warnings.append("conditions.calibration block missing for AC/LCR measurement")
        else:
            if cal.open is not True or cal.short is not True:
                warnings.append("conditions.calibration open/short compensation not both recorded as true")
            ref = (cal.reference_check or "").strip().lower()
            if ref not in {"pass", "passed", "ok"}:
                warnings.append(f"conditions.calibration.reference_check is {cal.reference_check!r} (not 'pass')")
    if cond.measurement_type == "dc_4wire" and cond.excitation.reversed is not True:
        warnings.append(
            "conditions.excitation.reversed is not true for dc_4wire measurement "
            "(forward/reverse reversal expected by the v015 plan)"
        )
    if record.coupon.geometry_basis == "nominal":
        warnings.append("coupon.geometry_basis is 'nominal'; as-built geometry is preferred for model comparison")
    return warnings


def _check_raw_files(
    record: L4MeasurementRecord,
    archive_root: str | Path | None,
    require_raw_files_present: bool,
    strict: bool = False,
) -> tuple[list[RawFileCheck], list[str], list[str]]:
    checks: list[RawFileCheck] = []
    errors: list[str] = []
    warnings: list[str] = []
    root: Path | None = Path(archive_root).resolve() if archive_root is not None else None
    for raw in record.raw_files:
        if root is None:
            checks.append(
                RawFileCheck(
                    path=raw.path,
                    kind=raw.kind,
                    sha256_declared=raw.sha256,
                    status="ARCHIVE_ROOT_NOT_PROVIDED",
                    size_bytes_declared=raw.size_bytes,
                )
            )
            message = f"raw_files[{raw.path}]: SHA-256 not verified (no archive_root provided)"
            if strict:
                errors.append(message + " (strict mode requires archive_root)")
            else:
                warnings.append(message)
            continue
        candidate = (root / raw.path).resolve()
        if not candidate.is_relative_to(root):
            checks.append(
                RawFileCheck(
                    path=raw.path,
                    kind=raw.kind,
                    sha256_declared=raw.sha256,
                    status="PATH_ESCAPES_ARCHIVE_ROOT",
                    size_bytes_declared=raw.size_bytes,
                )
            )
            errors.append(f"raw_files[{raw.path}]: resolved path escapes archive_root")
            continue
        if not candidate.exists():
            checks.append(
                RawFileCheck(
                    path=raw.path,
                    kind=raw.kind,
                    sha256_declared=raw.sha256,
                    status="FILE_ABSENT",
                    size_bytes_declared=raw.size_bytes,
                )
            )
            message = f"raw_files[{raw.path}]: file absent under archive_root; SHA-256 cannot be verified"
            if require_raw_files_present:
                errors.append(message + " (require_raw_files_present=True)")
            elif strict:
                errors.append(message + " (strict mode requires present raw files)")
            else:
                warnings.append(message)
            continue
        if not candidate.is_file():
            checks.append(
                RawFileCheck(
                    path=raw.path,
                    kind=raw.kind,
                    sha256_declared=raw.sha256,
                    status="NOT_A_FILE",
                    size_bytes_declared=raw.size_bytes,
                )
            )
            errors.append(f"raw_files[{raw.path}]: archive entry is not a regular file")
            continue
        actual_sha = sha256_file(candidate)
        actual_size = candidate.stat().st_size
        status = "HASH_VERIFIED" if actual_sha == raw.sha256 else "HASH_MISMATCH"
        checks.append(
            RawFileCheck(
                path=raw.path,
                kind=raw.kind,
                sha256_declared=raw.sha256,
                status=status,
                sha256_actual=actual_sha,
                size_bytes_declared=raw.size_bytes,
                size_bytes_actual=actual_size,
            )
        )
        if actual_sha != raw.sha256:
            errors.append(
                f"raw_files[{raw.path}]: SHA-256 mismatch (declared {raw.sha256}, actual {actual_sha})"
            )
        if raw.size_bytes is not None and raw.size_bytes != actual_size:
            errors.append(
                f"raw_files[{raw.path}]: size_bytes mismatch (declared {raw.size_bytes}, actual {actual_size})"
            )
    return checks, errors, warnings


def validate_l4_record(
    raw: Any,
    *,
    archive_root: str | Path | None = None,
    require_raw_files_present: bool = False,
    allow_synthetic_example: bool = False,
    index: int = 0,
    strict: bool = False,
) -> RecordValidation:
    """Validate one L4 record mapping.

    Schema errors, NaN/Inf, wrong units, missing fields, absolute paths,
    invalid verification status, non-positive resistance, placeholder hashes
    and synthetic ``SYNTHETIC_*`` tags (unless ``allow_synthetic_example=True``
    for demo use) are hard errors.

    Modes
    -----
    * Default ``strict=False`` (``mode='preflight'``): when ``archive_root`` is
      given, existing raw files are hashed and mismatches are hard errors;
      missing files are only warnings unless ``require_raw_files_present=True``.
      Without ``archive_root`` hashes are not verified (warning).  ``ok`` is a
      legacy preflight flag: it is **not** formal intake acceptance and
      ``formal_acceptance`` is always ``False`` in this mode.
    * ``strict=True`` (``mode='strict'``): an explicit ``archive_root`` is
      required, every raw file must exist as a regular file under the root
      with matching SHA-256 (and size if declared), and synthetic records are
      never accepted.  Only then can ``formal_acceptance`` become ``True``
      (software raw-file gate only; record status stays
      ``UNVERIFIED_L4_IMPORT``).
    """
    if not isinstance(strict, bool):
        raise ValueError("strict must be a JSON boolean")
    archive_root_provided = archive_root is not None
    if not isinstance(raw, Mapping):
        return RecordValidation(
            index=index,
            input_measurement_id=None,
            record=None,
            errors=["<record>: must be a JSON object"],
            strict=strict,
            archive_root_provided=archive_root_provided,
        )
    input_id = raw.get("measurement_id") if isinstance(raw.get("measurement_id"), str) else None
    try:
        record = L4MeasurementRecord.model_validate(dict(raw))
    except ValidationError as exc:
        return RecordValidation(
            index=index,
            input_measurement_id=input_id,
            record=None,
            errors=_format_validation_error(exc),
            strict=strict,
            archive_root_provided=archive_root_provided,
        )

    errors: list[str] = []
    warnings = _collect_record_warnings(record)
    tags = record.synthetic_tags()
    if tags:
        tag_text = ", ".join(tags)
        if not allow_synthetic_example:
            errors.append(
                f"data_class/tags: {tag_text} record is synthetic example material, "
                "not measurement data, and cannot be imported as measured L4 data"
            )
        elif record.data_class != SYNTHETIC_EXAMPLE_MARKER:
            errors.append(
                f"data_class/tags: synthetic tag(s) {tag_text} present but data_class is "
                f"{record.data_class!r}; inconsistent synthetic demo record"
            )
    if strict and tags:
        errors.append(
            f"strict intake: synthetic/synthetic-tagged record is not measurement data (tags: {', '.join(tags)})"
        )

    checks, raw_errors, raw_warnings = _check_raw_files(
        record,
        archive_root,
        require_raw_files_present,
        strict=strict,
    )
    errors.extend(raw_errors)
    warnings.extend(raw_warnings)

    return RecordValidation(
        index=index,
        input_measurement_id=record.measurement_id,
        record=record,
        errors=errors,
        warnings=warnings,
        raw_file_checks=checks,
        strict=strict,
        archive_root_provided=archive_root_provided,
    )


# ---------------------------------------------------------------------------
# Strict JSON / JSONL loading
# ---------------------------------------------------------------------------


def _reject_non_finite_constant(token: str) -> Any:
    raise ValueError(f"JSON constant {token!r} is not allowed (NaN/Infinity rejected)")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _strict_json_loads(text: str) -> Any:
    try:
        return json.loads(
            text,
            parse_constant=_reject_non_finite_constant,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except json.JSONDecodeError as exc:
        raise ValueError(f"{exc.msg} at line {exc.lineno} column {exc.colno}") from exc


def _finalize_intake(
    *,
    source_name: str | None,
    fmt: str,
    artifact_status: str | None,
    batch_errors: list[str],
    batch_warnings: list[str],
    validations: list[RecordValidation],
    strict: bool = False,
    archive_root_provided: bool = False,
) -> IntakeResult:
    if not validations and not batch_errors:
        batch_errors.append("no L4 records found")
    seen: dict[str, int] = {}
    for validation in validations:
        if validation.record is None:
            continue
        mid = validation.record.measurement_id
        if mid in seen:
            batch_errors.append(
                f"duplicate measurement_id {mid!r} in batch (indices {seen[mid]} and {validation.index})"
            )
        else:
            seen[mid] = validation.index
    return IntakeResult(
        source_name=source_name,
        format=fmt,
        artifact_status=artifact_status,
        batch_errors=batch_errors,
        batch_warnings=batch_warnings,
        validations=validations,
        strict=strict,
        archive_root_provided=archive_root_provided,
    )


def parse_l4_text(
    text: str,
    *,
    fmt: Literal["json", "jsonl"],
    archive_root: str | Path | None = None,
    require_raw_files_present: bool = False,
    allow_synthetic_example: bool = False,
    require_synthetic_example: bool = False,
    source_name: str | None = None,
    strict: bool = False,
) -> IntakeResult:
    """Parse strict JSON/JSONL text into validated L4 records (read-only).

    * JSON may be a single record, a batch object
      ``{"batch_type": "L4_MEASUREMENT_BATCH_V016", "records": [...]}`` or a
      JSON array of records.
    * JSONL has one record object per non-empty line.
    * NaN/Infinity tokens and duplicate keys are rejected at parse time.
    * The synthetic-example marker is rejected unless
      ``allow_synthetic_example=True`` (used only by the example validator).
    * ``strict=False`` (default) is preflight only: the result is explicitly
      marked ``mode='preflight'``, ``preflight=True``,
      ``formal_acceptance=False`` and can never be treated as formal intake.
      ``strict=True`` requires an explicit ``archive_root`` and all raw files
      present with matching SHA-256 before ``formal_acceptance`` can be true.
    """
    if not isinstance(strict, bool):
        raise ValueError("strict must be a JSON boolean")
    if fmt not in {"json", "jsonl"}:
        raise ValueError(f"unsupported format {fmt!r}; expected 'json' or 'jsonl'")
    if require_synthetic_example and not allow_synthetic_example:
        raise ValueError("require_synthetic_example needs allow_synthetic_example=True")

    archive_root_provided = archive_root is not None
    batch_errors: list[str] = []
    batch_warnings: list[str] = []
    validations: list[RecordValidation] = []
    artifact_status: str | None = None
    marker_text = SYNTHETIC_EXAMPLE_MARKER

    if strict and archive_root is None:
        batch_errors.append(
            "strict mode requires an explicit archive_root for raw-file presence/path/SHA-256 verification"
        )
    if strict and allow_synthetic_example:
        batch_errors.append(
            "strict measured-data intake cannot be combined with allow_synthetic_example=True"
        )

    if fmt == "json":
        try:
            payload = _strict_json_loads(text)
        except ValueError as exc:
            return IntakeResult(
                source_name=source_name,
                format=fmt,
                artifact_status=None,
                batch_errors=[f"invalid JSON: {exc}"],
                batch_warnings=[],
                validations=[],
                strict=strict,
                archive_root_provided=archive_root_provided,
            )

        raw_records: list[Any] = []
        if isinstance(payload, dict):
            if "records" in payload:
                if not allow_synthetic_example and marker_text in text:
                    batch_errors.append(
                        f"{marker_text} marker present: synthetic examples are not measurement data "
                        "and are rejected by the measured-data intake path"
                    )
                raw_list = payload.get("records")
                if not isinstance(raw_list, list):
                    batch_errors.append("batch 'records' must be a JSON array")
                    raw_list = []
                raw_records = raw_list
                status_value = payload.get("artifact_status")
                if status_value is not None:
                    if isinstance(status_value, str):
                        artifact_status = status_value
                    else:
                        batch_errors.append("artifact_status must be a string")
                if require_synthetic_example:
                    if artifact_status != marker_text:
                        batch_errors.append(
                            f"example artifact must declare artifact_status == {marker_text!r}"
                        )
                    if payload.get("artifact_type") != L4_EXAMPLE_ARTIFACT_TYPE:
                        batch_errors.append(
                            f"example artifact must declare artifact_type == {L4_EXAMPLE_ARTIFACT_TYPE!r}"
                        )
                    if payload.get("contains_real_measurements") is not False:
                        batch_errors.append("example artifact must declare contains_real_measurements == false")
                elif not allow_synthetic_example:
                    if artifact_status is not None:
                        batch_errors.append(f"unsupported artifact_status {artifact_status!r} for measured-data intake")
                    batch_type = payload.get("batch_type")
                    if batch_type is not None and batch_type != L4_BATCH_TYPE:
                        batch_errors.append(f"unsupported batch_type {batch_type!r}")
            elif require_synthetic_example:
                batch_errors.append("example artifact must be a batch object with synthetic marker fields")
            else:
                if not allow_synthetic_example and marker_text in text:
                    batch_errors.append(
                        f"{marker_text} marker present: synthetic examples are not measurement data "
                        "and are rejected by the measured-data intake path"
                    )
                raw_records = [payload]
        elif isinstance(payload, list):
            if require_synthetic_example:
                batch_errors.append("example artifact must be a batch object with synthetic marker fields")
            elif not allow_synthetic_example and marker_text in text:
                batch_errors.append(
                    f"{marker_text} marker present: synthetic examples are not measurement data "
                    "and are rejected by the measured-data intake path"
                )
            raw_records = payload
        else:
            batch_errors.append("top-level JSON must be an object or array")

        for raw in raw_records:
            validations.append(
                validate_l4_record(
                    raw,
                    archive_root=archive_root,
                    require_raw_files_present=require_raw_files_present,
                    allow_synthetic_example=allow_synthetic_example,
                    index=len(validations),
                    strict=strict,
                )
            )
    else:  # jsonl
        if not allow_synthetic_example and marker_text in text:
            batch_errors.append(
                f"{marker_text} marker present: synthetic examples are not measurement data "
                "and are rejected by the measured-data intake path"
            )
        for lineno, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                obj = _strict_json_loads(line)
            except ValueError as exc:
                validations.append(
                    RecordValidation(
                        index=len(validations),
                        input_measurement_id=None,
                        record=None,
                        errors=[f"line {lineno}: invalid JSON: {exc}"],
                        strict=strict,
                        archive_root_provided=archive_root_provided,
                    )
                )
                continue
            if not isinstance(obj, dict):
                validations.append(
                    RecordValidation(
                        index=len(validations),
                        input_measurement_id=None,
                        record=None,
                        errors=[f"line {lineno}: JSONL line must be a JSON object"],
                        strict=strict,
                        archive_root_provided=archive_root_provided,
                    )
                )
                continue
            validations.append(
                validate_l4_record(
                    obj,
                    archive_root=archive_root,
                    require_raw_files_present=require_raw_files_present,
                    allow_synthetic_example=allow_synthetic_example,
                    index=len(validations),
                    strict=strict,
                )
            )
        if require_synthetic_example:
            batch_errors.append("synthetic example artifacts must use the marked JSON batch format")

    if require_synthetic_example:
        for validation in validations:
            if validation.record is not None and validation.record.data_class != marker_text:
                validation.errors.append(
                    f"data_class: synthetic example records must declare data_class == {marker_text!r}"
                )

    return _finalize_intake(
        source_name=source_name,
        fmt=fmt,
        artifact_status=artifact_status,
        batch_errors=batch_errors,
        batch_warnings=batch_warnings,
        validations=validations,
        strict=strict,
        archive_root_provided=archive_root_provided,
    )


def load_l4_records(
    path: str | Path,
    *,
    archive_root: str | Path | None = None,
    require_raw_files_present: bool = False,
    fmt: Literal["json", "jsonl"] | None = None,
    strict: bool = False,
) -> IntakeResult:
    """Read-only loader for measured L4 records (JSON or JSONL).

    Synthetic example artifacts are always rejected by this entry point.
    Format is inferred from the suffix (``.jsonl``/``.ndjson`` -> JSONL,
    anything else -> JSON) unless ``fmt`` is given.

    ``strict=False`` (default) is a preflight/schema check only and never
    grants formal intake acceptance.  Set ``strict=True`` with an explicit
    ``archive_root`` and check ``result.formal_acceptance`` before persisting
    records or using them for calibration.
    """
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8-sig")
    if fmt is None:
        fmt = "jsonl" if file_path.suffix.lower() in {".jsonl", ".ndjson"} else "json"
    return parse_l4_text(
        text,
        fmt=fmt,
        archive_root=archive_root,
        require_raw_files_present=require_raw_files_present,
        allow_synthetic_example=False,
        require_synthetic_example=False,
        source_name=file_path.name,
        strict=strict,
    )


def require_formal_acceptance(result: IntakeResult | RecordValidation) -> None:
    """Guard for downstream accept/persist/calibration paths.

    Raises ``ValueError`` unless ``result.formal_acceptance`` is true, i.e. the
    validation/intake ran with ``strict=True``, an explicit ``archive_root``,
    no schema/raw errors and every raw file ``HASH_VERIFIED`` (and was not
    synthetic).  Preflight results (the default) always fail this guard.
    """
    if not isinstance(result, (IntakeResult, RecordValidation)):
        raise TypeError("result must be an IntakeResult or RecordValidation")
    if not result.formal_acceptance:
        blockers = result.formal_acceptance_blockers
        raise ValueError(
            "L4 formal intake acceptance is required for accept/persist/calibration paths; "
            f"record remains {DEFAULT_VERIFICATION_STATUS} and hardware {HARDWARE_STATUS}; "
            f"blockers: {', '.join(blockers[:8]) or 'unknown'}"
        )


def validate_l4_example_artifact(
    path: str | Path,
    *,
    archive_root: str | Path | None = None,
) -> IntakeResult:
    """Validate the clearly-marked synthetic example artifact (read-only).

    Requires ``artifact_type == L4_MEASUREMENT_INTAKE_EXAMPLE_V016``,
    ``artifact_status == SYNTHETIC_EXAMPLE_NOT_MEASUREMENT``,
    ``contains_real_measurements == false`` and every record tagged with
    ``data_class == SYNTHETIC_EXAMPLE_NOT_MEASUREMENT``.
    """
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8-sig")
    return parse_l4_text(
        text,
        fmt="json",
        archive_root=archive_root,
        require_raw_files_present=False,
        allow_synthetic_example=True,
        require_synthetic_example=True,
        source_name=file_path.name,
    )


# ---------------------------------------------------------------------------
# Observation-only comparison with reference model values
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ModelReference:
    """A reference model value in SI units for one measurement_id."""

    measurement_id: str
    model_value_si: float
    model_id: str = "unspecified_reference"
    model_version: str | None = None
    source: str | None = None
    target_quantity: str | None = None
    unit: str | None = None
    model_uncertainty_k1_si: float | None = None
    note: str | None = None


_REFERENCE_KEYS = frozenset(
    {
        "measurement_id",
        "model_value_si",
        "model_id",
        "model_version",
        "source",
        "target_quantity",
        "unit",
        "model_uncertainty_k1_si",
        "note",
    }
)


def _validate_reference_text(value: Any, name: str, *, required: bool) -> str | None:
    if value is None:
        if required:
            raise ValueError(f"reference {name} must be a non-empty string")
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"reference {name} must be a non-empty string")
    offenders = _find_host_path_offenders(value)
    if offenders:
        raise ValueError(f"reference {name}: " + "; ".join(offenders))
    return value


def _validate_reference(ref: ModelReference) -> ModelReference:
    measurement_id = _validate_reference_text(ref.measurement_id, "measurement_id", required=True)
    assert measurement_id is not None
    try:
        model_value = float(ref.model_value_si) if _is_json_number(ref.model_value_si) else None
    except (OverflowError, ValueError):
        model_value = None
    if model_value is None or not math.isfinite(model_value):
        raise ValueError(f"reference model_value_si for {measurement_id!r} must be a finite number")
    model_id = _validate_reference_text(ref.model_id, "model_id", required=True)
    assert model_id is not None
    model_version = _validate_reference_text(ref.model_version, "model_version", required=False)
    source = _validate_reference_text(ref.source, "source", required=False)
    note = _validate_reference_text(ref.note, "note", required=False)
    if ref.target_quantity is not None:
        if not isinstance(ref.target_quantity, str) or ref.target_quantity not in QUANTITY_SPECS:
            raise ValueError(f"reference target_quantity {ref.target_quantity!r} is not supported")
    if ref.unit is not None:
        if not isinstance(ref.unit, str) or ref.unit not in SI_UNITS:
            raise ValueError(
                f"reference unit {ref.unit!r} must be an SI unit ({', '.join(sorted(SI_UNITS))}); "
                "convert reference values to SI before comparison"
            )
        if ref.target_quantity is not None and ref.unit != QUANTITY_SPECS[ref.target_quantity].si_unit:
            raise ValueError(
                f"reference unit {ref.unit!r} does not match SI unit "
                f"{QUANTITY_SPECS[ref.target_quantity].si_unit!r} of {ref.target_quantity!r}"
            )
    model_uncertainty: float | None = None
    if ref.model_uncertainty_k1_si is not None:
        try:
            model_uncertainty = (
                float(ref.model_uncertainty_k1_si) if _is_json_number(ref.model_uncertainty_k1_si) else None
            )
        except (OverflowError, ValueError):
            model_uncertainty = None
        if model_uncertainty is None or not math.isfinite(model_uncertainty) or model_uncertainty < 0.0:
            raise ValueError("reference model_uncertainty_k1_si must be a finite number >= 0")
    return ModelReference(
        measurement_id=measurement_id,
        model_value_si=model_value,
        model_id=model_id,
        model_version=model_version,
        source=source,
        target_quantity=ref.target_quantity,
        unit=ref.unit,
        model_uncertainty_k1_si=model_uncertainty,
        note=note,
    )


def _reference_from_mapping(data: Mapping[str, Any], default_measurement_id: str | None = None) -> ModelReference:
    unknown = sorted(set(data) - _REFERENCE_KEYS)
    if unknown:
        raise ValueError(f"unknown reference key(s): {', '.join(unknown)}")
    if "measurement_id" in data:
        measurement_id = data["measurement_id"]
        if default_measurement_id is not None and measurement_id != default_measurement_id:
            raise ValueError(
                f"reference mapping key {default_measurement_id!r} does not match inner "
                f"measurement_id {measurement_id!r}"
            )
    elif default_measurement_id is not None:
        measurement_id = default_measurement_id
    else:
        raise ValueError("reference entry is missing 'measurement_id'")
    if "model_value_si" not in data:
        raise ValueError(f"reference for {measurement_id!r} is missing 'model_value_si'")
    return _validate_reference(
        ModelReference(
            measurement_id=measurement_id,
            model_value_si=data["model_value_si"],
            model_id=data.get("model_id", "unspecified_reference"),
            model_version=data.get("model_version"),
            source=data.get("source"),
            target_quantity=data.get("target_quantity"),
            unit=data.get("unit"),
            model_uncertainty_k1_si=data.get("model_uncertainty_k1_si"),
            note=data.get("note"),
        )
    )


def _normalize_references(references: Any) -> dict[str, ModelReference]:
    normalized: dict[str, ModelReference] = {}

    def add(ref: ModelReference) -> None:
        if ref.measurement_id in normalized:
            raise ValueError(f"duplicate reference measurement_id {ref.measurement_id!r}")
        normalized[ref.measurement_id] = _validate_reference(ref)

    if isinstance(references, Mapping):
        for mid, item in references.items():
            if not isinstance(mid, str) or not mid.strip():
                raise ValueError("reference measurement_id keys must be non-empty strings")
            if isinstance(item, ModelReference):
                ref = _validate_reference(item)
                if ref.measurement_id != mid:
                    raise ValueError(
                        f"reference mapping key {mid!r} does not match ModelReference.measurement_id "
                        f"{ref.measurement_id!r}"
                    )
                if mid in normalized:
                    raise ValueError(f"duplicate reference measurement_id {mid!r}")
                normalized[mid] = ref
            elif isinstance(item, Mapping):
                add(_reference_from_mapping(item, default_measurement_id=mid))
            elif _is_json_number(item):
                add(
                    _validate_reference(
                        ModelReference(measurement_id=mid, model_value_si=item)
                    )
                )
            else:
                raise ValueError(
                    f"reference for {mid!r} must be a number, mapping or ModelReference"
                )
    elif isinstance(references, Sequence) and not isinstance(references, (str, bytes, bytearray)):
        for item in references:
            if isinstance(item, ModelReference):
                add(item)
            elif isinstance(item, Mapping):
                add(_reference_from_mapping(item))
            else:
                raise ValueError("reference sequence items must be mappings or ModelReference")
    else:
        raise ValueError("references must be a mapping or a sequence")
    return normalized


def compare_l4_to_reference(
    records: "IntakeResult | Sequence[L4MeasurementRecord | Mapping[str, Any]]",
    references: Any,
    *,
    observation_tolerance_fraction: float | None = None,
    allow_synthetic_example: bool = False,
) -> dict[str, Any]:
    """Compare L4 records against given reference model values (observation only).

    Parameters
    ----------
    records:
        An :class:`IntakeResult` (only fully valid records are compared; invalid
        ones are counted and excluded) or a sequence of validated
        :class:`L4MeasurementRecord` / record mappings.
    references:
        Mapping ``measurement_id -> value_si | {"model_value_si": ...}`` or a
        sequence of :class:`ModelReference` / reference mappings.  Reference
        values must already be in SI units.
    observation_tolerance_fraction:
        Optional relative tolerance (e.g. ``0.10`` for 10 %) used only for an
        observation label.  Following the v015 J10 pre-condition, a record whose
        declared coverage band ``k * u1`` exceeds ``tolerance / 3`` is labelled
        ``UNVERIFIED_UNCERTAINTY_EXCEEDS_TOLERANCE_GATE`` instead of being
        compared against the tolerance.  No PASS/FAIL acceptance is issued.
    allow_synthetic_example:
        Synthetic example records (``SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`` or
        any ``SYNTHETIC_*`` tag) are refused unless explicitly set to True for
        demonstration; their rows are marked as not measurement evidence.
        Reference values must also be free of absolute host paths/file URIs.

    The returned report always declares ``observation_only=True``,
    ``calibration_performed=False``, ``model_updated=False`` and
    ``hardware_status='NOT_RELEASED'``.  When an :class:`IntakeResult` is
    supplied, the report also records its source intake mode/strict/
    formal_acceptance status as metadata; comparison never grants formal
    intake acceptance or permits calibration.
    """
    invalid_excluded = 0
    source_intake_ok: bool | None = None
    source_intake_mode: str | None = None
    source_intake_strict: bool | None = None
    source_intake_formal_acceptance: bool | None = None
    source_intake_acceptance_status: str | None = None
    items: list[L4MeasurementRecord] = []
    if isinstance(records, IntakeResult):
        source_intake_ok = records.ok
        source_intake_mode = records.mode
        source_intake_strict = records.strict
        source_intake_formal_acceptance = records.formal_acceptance
        source_intake_acceptance_status = records.acceptance_status
        invalid_excluded = sum(1 for v in records.validations if not v.ok)
        items = list(records.records)
    else:
        if isinstance(records, (str, bytes, bytearray, Mapping)):
            raise TypeError("records must be an IntakeResult or a sequence of L4 records")
        for item in records:
            if isinstance(item, L4MeasurementRecord):
                items.append(item)
            elif isinstance(item, Mapping):
                items.append(L4MeasurementRecord.model_validate(dict(item)))
            else:
                raise TypeError("record sequence items must be L4MeasurementRecord or mappings")
    if not items:
        raise ValueError("no valid L4 records to compare")
    seen_item_ids: set[str] = set()
    for item in items:
        if item.measurement_id in seen_item_ids:
            raise ValueError(f"duplicate measurement_id {item.measurement_id!r} in records sequence")
        seen_item_ids.add(item.measurement_id)

    contains_synthetic = any(item.synthetic_tags() for item in items)
    if contains_synthetic and not allow_synthetic_example:
        raise ValueError(
            f"{SYNTHETIC_EXAMPLE_MARKER} / SYNTHETIC_* tagged records are not measurement evidence and "
            "are refused by compare_l4_to_reference; pass allow_synthetic_example=True only for demonstration"
        )

    if observation_tolerance_fraction is not None:
        if (
            not _is_json_number(observation_tolerance_fraction)
            or not math.isfinite(float(observation_tolerance_fraction))
            or float(observation_tolerance_fraction) <= 0.0
        ):
            raise ValueError("observation_tolerance_fraction must be a finite number > 0")
        observation_tolerance_fraction = float(observation_tolerance_fraction)

    refs = _normalize_references(references)

    rows: list[dict[str, Any]] = []
    missing_reference_ids: list[str] = []
    record_ids = {item.measurement_id for item in items}

    for record in items:
        record_synthetic_tags = record.synthetic_tags()
        is_synthetic = bool(record_synthetic_tags)
        u1 = record.uncertainty.standard_k1_si
        coverage_factor = record.uncertainty.coverage_factor
        coverage_band = coverage_factor * u1
        row: dict[str, Any] = {
            "measurement_id": record.measurement_id,
            "sample_id": record.sample_id,
            "coupon_class": record.coupon.coupon_class,
            "geometry_id": record.coupon.geometry_id,
            "geometry_basis": record.coupon.geometry_basis,
            "target_quantity": record.target_quantity,
            "unit": record.unit,
            "value_si": record.value_si,
            "uncertainty_k1_si": u1,
            "coverage_factor": coverage_factor,
            "coverage_band_si": coverage_band,
            "temperature_k": record.temperature_k,
            "frequency_hz": record.conditions.frequency_hz,
            "measured_at": record.measured_at,
            "verification_status": record.verification_status,
            "data_class": record.data_class,
            "synthetic_tags": list(record_synthetic_tags),
            "not_measurement_evidence": is_synthetic,
            "evidence_status": SYNTHETIC_EXAMPLE_MARKER if is_synthetic else record.verification_status,
            "model_id": None,
            "model_version": None,
            "model_source": None,
            "model_value_si": None,
            "model_uncertainty_k1_si": None,
            "model_note": None,
            "signed_error_si": None,
            "abs_error_si": None,
            "signed_relative_error": None,
            "signed_relative_error_pct": None,
            "normalized_residual_sigma": None,
            "within_coverage_band": None,
            "coverage_status": "NO_REFERENCE",
            "tolerance_status": "NOT_EVALUATED",
            "comparison_note": None,
        }

        ref = refs.get(record.measurement_id)
        if ref is None:
            missing_reference_ids.append(record.measurement_id)
            if is_synthetic:
                row["coverage_status"] = SYNTHETIC_EXAMPLE_MARKER
            rows.append(row)
            continue

        row.update(
            model_id=ref.model_id,
            model_version=ref.model_version,
            model_source=ref.source,
            model_value_si=ref.model_value_si,
            model_uncertainty_k1_si=ref.model_uncertainty_k1_si,
            model_note=ref.note,
        )

        mismatch: str | None = None
        if ref.target_quantity is not None and ref.target_quantity != record.target_quantity:
            mismatch = (
                f"reference target_quantity {ref.target_quantity!r} != record target_quantity "
                f"{record.target_quantity!r}"
            )
        elif ref.unit is not None and ref.unit != record.unit:
            mismatch = f"reference unit {ref.unit!r} != record unit {record.unit!r}"
        if mismatch is not None:
            row["coverage_status"] = "NOT_EVALUATED_REFERENCE_MISMATCH"
            row["tolerance_status"] = "NOT_EVALUATED_REFERENCE_MISMATCH"
            row["comparison_note"] = mismatch
            rows.append(row)
            continue

        diff = ref.model_value_si - record.value_si
        abs_error = abs(diff)
        rel = (diff / record.value_si) if record.value_si != 0.0 else None

        if u1 == 0.0:
            within: bool | None = None
            coverage_status = "UNVERIFIED_ZERO_UNCERTAINTY"
        else:
            within = abs_error <= coverage_band * (1.0 + 1e-12)
            coverage_status = "WITHIN_UNCERTAINTY_BAND" if within else "OUTSIDE_UNCERTAINTY_BAND"

        tolerance_status = "NOT_EVALUATED"
        if observation_tolerance_fraction is not None:
            if u1 == 0.0:
                tolerance_status = "UNVERIFIED_ZERO_UNCERTAINTY"
            elif coverage_band > (observation_tolerance_fraction / 3.0) * (1.0 + 1e-12):
                tolerance_status = "UNVERIFIED_UNCERTAINTY_EXCEEDS_TOLERANCE_GATE"
            elif rel is None:
                tolerance_status = "NOT_EVALUATED_ZERO_MEASURED_VALUE"
            elif abs(rel) <= observation_tolerance_fraction * (1.0 + 1e-12):
                tolerance_status = "WITHIN_TOLERANCE_OBSERVATION"
            else:
                tolerance_status = "OUTSIDE_TOLERANCE_OBSERVATION"

        if is_synthetic:
            coverage_status = SYNTHETIC_EXAMPLE_MARKER
            if observation_tolerance_fraction is not None:
                tolerance_status = SYNTHETIC_EXAMPLE_MARKER

        row.update(
            signed_error_si=diff,
            abs_error_si=abs_error,
            signed_relative_error=rel,
            signed_relative_error_pct=(rel * 100.0 if rel is not None else None),
            normalized_residual_sigma=(diff / u1 if u1 > 0.0 else None),
            within_coverage_band=within,
            coverage_status=coverage_status,
            tolerance_status=tolerance_status,
        )
        rows.append(row)

    coverage_counts = Counter(row["coverage_status"] for row in rows)
    tolerance_counts = Counter(row["tolerance_status"] for row in rows)
    summary = {
        "rows_total": len(rows),
        "coverage_status_counts": dict(sorted(coverage_counts.items())),
        "tolerance_status_counts": dict(sorted(tolerance_counts.items())),
        "within_uncertainty_band_rows": [
            row["measurement_id"] for row in rows if row["coverage_status"] == "WITHIN_UNCERTAINTY_BAND"
        ],
        "outside_uncertainty_band_rows": [
            row["measurement_id"] for row in rows if row["coverage_status"] == "OUTSIDE_UNCERTAINTY_BAND"
        ],
        "no_reference_rows": list(missing_reference_ids),
        "synthetic_example_rows": [
            row["measurement_id"] for row in rows if row["not_measurement_evidence"]
        ],
    }

    return {
        "report_type": COMPARISON_REPORT_TYPE,
        "schema_version": L4_INTAKE_SCHEMA_VERSION,
        "generated_at": now_utc(),
        "tier": TIER_L4,
        "observation_only": True,
        "calibration_performed": False,
        "model_updated": False,
        "model_status_changed": False,
        "hardware_status": HARDWARE_STATUS,
        "verification_status_effect": "NONE_RECORDS_REMAIN_UNVERIFIED_L4_IMPORT",
        "contains_synthetic_examples": contains_synthetic,
        "observation_tolerance_fraction": observation_tolerance_fraction,
        "source_intake_ok": source_intake_ok,
        "source_intake_mode": source_intake_mode,
        "source_intake_strict": source_intake_strict,
        "source_intake_formal_acceptance": source_intake_formal_acceptance,
        "source_intake_acceptance_status": source_intake_acceptance_status,
        "formal_acceptance_required_for_calibration": True,
        "invalid_records_excluded": invalid_excluded,
        "missing_reference_ids": missing_reference_ids,
        "unmatched_reference_ids": [mid for mid in refs if mid not in record_ids],
        "summary": summary,
        "rows": rows,
        "limitations": [
            "Observation only: this report never calibrates, refits, promotes or releases a model.",
            "Records remain UNVERIFIED_L4_IMPORT; independent review is outside this module.",
            "Comparison does not replace the intake gate: persistence or calibration requires a "
            "separate strict=True + archive_root intake with formal_acceptance=True; preflight "
            "results are not formal acceptance.",
            "Uncertainty coverage compares |model - meas| with coverage_factor * standard_k1_si "
            "from the record; model uncertainty is not folded into the band.",
            "Hardware status remains NOT_RELEASED.",
        ],
    }


__all__ = [
    "ACCEPTANCE_PREFLIGHT_ONLY",
    "ACCEPTANCE_REJECTED",
    "ACCEPTANCE_STRICT_FORMAL",
    "ACCEPTANCE_SYNTHETIC_DEMO",
    "COMPARISON_REPORT_TYPE",
    "DEFAULT_VERIFICATION_STATUS",
    "HARDWARE_STATUS",
    "INTAKE_MODE_PREFLIGHT",
    "INTAKE_MODE_STRICT",
    "IntakeResult",
    "L4_BATCH_TYPE",
    "L4_EXAMPLE_ARTIFACT_TYPE",
    "L4_INTAKE_SCHEMA_VERSION",
    "L4_RECORD_TYPE",
    "L4Calibration",
    "L4Conditions",
    "L4Coupon",
    "L4Excitation",
    "L4Instrument",
    "L4MeasurementRecord",
    "L4Provenance",
    "L4RawFile",
    "L4Uncertainty",
    "L4UnitConversion",
    "MEASURED_DATA_CLASS",
    "ModelReference",
    "QUANTITY_SPECS",
    "QuantitySpec",
    "RawFileCheck",
    "RecordValidation",
    "SYNTHETIC_EXAMPLE_MARKER",
    "SyntheticRecordQuarantine",
    "TIER_L4",
    "compare_l4_to_reference",
    "convert_to_si",
    "load_l4_records",
    "parse_l4_text",
    "require_formal_acceptance",
    "validate_l4_example_artifact",
    "validate_l4_record",
]
