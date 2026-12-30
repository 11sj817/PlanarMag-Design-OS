"""Studio V1 core/material library and offline core-selection screening.

This module is a **research-only, offline** application layer on top of the
existing analytical package.  It never calls a solver, network service or EDA
tool and it never writes to the repository's datasets/, databases/ or source
directories.

Three provenance classes are kept strictly apart
------------------------------------------------
1. **Vendor-published material fits** (``data_status =
   "VENDOR_PUBLISHED_FIT_REFERENCE"``).  Reused read-only from
   :mod:`planarmag.analytical.core_materials` and
   ``datasets/core_loss/steinmetz_parameters_v013.jsonl`` (41 records, 10
   materials, 3 manufacturers).  These are manufacturer-reported/fitted
   sinusoidal Steinmetz coefficients, not raw measurements and not validated
   design allowables.  There is **no default material and no default
   temperature**.
2. **Teaching-example core geometry** (``data_status =
   "TEACHING_EXAMPLE_ASSUMPTION"``, ``verification_status =
   "UNVERIFIED_EXAMPLE"``).  The repository contains no core geometry dataset
   (``databases/cores/README.md`` is an empty seed), so the bundled E / ETD /
   EQ / UI shapes are explicitly flagged, round-number *teaching examples*.
   They are **not** manufacturer catalogue or datasheet values.
3. **User-imported geometry** (``data_status = "USER_IMPORTED_GEOMETRY"``,
   ``verification_status = "UNVERIFIED_USER_IMPORTED"``).  Created through
   :func:`make_core_record`, which requires explicit SI ``Ae/Aw/Ve/le`` and a
   ``source`` string.  The library records the caller's provenance but does not
   independently verify it and refuses records that claim manufacturer /
   vendor verification status.

Material loss is delegated to
:func:`planarmag.analytical.core_materials.steinmetz_loss_density` and
:func:`planarmag.analytical.core_loss.core_loss_w`.  Out-of-domain or
under-specified queries return ``status="UNVERIFIED"`` with explicit reasons;
they are never silently extrapolated or filled with defaults.  In particular,
most Ferroxcube rows in v013 do not declare ``b_max_t``, so a strict loss query
for those materials is UNVERIFIED until the caller explicitly requests
extrapolation with ``record_id`` (still flagged and never design-verified).

All selection results are L0 screening only and hardware is **NOT_RELEASED**.
"""

from __future__ import annotations

import copy
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any

from planarmag.analytical.core_loss import core_loss_w as _core_loss_w
from planarmag.analytical.core_materials import (
    DEFAULT_DATASET_PATH,
    POLYNOMIAL_TEMPERATURE_BOUNDS_C,
    find_steinmetz_records,
    load_steinmetz_records,
    steinmetz_loss_density,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]

HARDWARE_STATUS = "NOT_RELEASED"

MATERIAL_DATA_STATUS = "VENDOR_PUBLISHED_FIT_REFERENCE"
TEACHING_DATA_STATUS = "TEACHING_EXAMPLE_ASSUMPTION"
TEACHING_VERIFICATION_STATUS = "UNVERIFIED_EXAMPLE"
USER_DATA_STATUS = "USER_IMPORTED_GEOMETRY"
USER_VERIFICATION_STATUS = "UNVERIFIED_USER_IMPORTED"

SI_UNITS = {
    "ae_m2": "m^2",
    "aw_m2": "m^2",
    "ve_m3": "m^3",
    "le_m": "m",
}

DEFAULT_CURRENT_DENSITY_A_MM2 = 4.0
DEFAULT_FILL_FACTOR = 0.3
DEFAULT_EFFICIENCY = 1.0
DEFAULT_H_W_M2K = 10.0

REQUIRED_REQUIREMENT_KEYS = (
    "output_power_w",
    "frequency_hz",
    "input_voltage_v",
    "output_voltage_v",
    "bmax_t",
)

OPTIONAL_REQUIREMENT_KEYS = (
    "primary_turns",
    "current_density_a_mm2",
    "fill_factor",
    "efficiency",
    "ambient_c",
    "max_temp_c",
    "operating_temp_c",
    "max_height_m",
    "max_footprint_m",
    "max_footprint_area_m2",
    "min_ae_m2",
    "max_volume_m3",
    "max_core_loss_w",
    "h_w_m2k",
    "thermal_resistance_k_per_w",
)

_KNOWN_REQUIREMENT_KEYS = frozenset(REQUIRED_REQUIREMENT_KEYS + OPTIONAL_REQUIREMENT_KEYS)

SELECTION_WEIGHTS = {
    "compactness": 0.30,
    "flux_margin": 0.20,
    "window_quality": 0.20,
    "area_product_quality": 0.15,
    "thermal_quality": 0.15,
}

CHECK_PASS = "PASS"
CHECK_FAIL = "FAIL"
CHECK_UNVERIFIED = "UNVERIFIED"
CHECK_NOT_APPLICABLE = "NOT_APPLICABLE"

__all__ = [
    "HARDWARE_STATUS",
    "MATERIAL_DATA_STATUS",
    "TEACHING_DATA_STATUS",
    "TEACHING_VERIFICATION_STATUS",
    "USER_DATA_STATUS",
    "USER_VERIFICATION_STATUS",
    "SI_UNITS",
    "DEFAULT_CURRENT_DENSITY_A_MM2",
    "DEFAULT_FILL_FACTOR",
    "DEFAULT_EFFICIENCY",
    "DEFAULT_H_W_M2K",
    "SELECTION_WEIGHTS",
    "list_materials",
    "get_material",
    "material_loss",
    "make_core_record",
    "load_cores",
    "list_cores",
    "get_core",
    "save_example_library",
    "select_cores",
]

_MATERIAL_LIMITS = [
    (
        "Vendor-published sinusoidal Steinmetz fit/reference parameters only; not guaranteed "
        "material limits and not validated design inputs."
    ),
    (
        "Classical sinusoidal Steinmetz (P_v = k * f^alpha * B_pk^beta); no DC bias, "
        "non-sinusoidal waveform, harmonic, gap/fringing, aging or thermal-runaway model."
    ),
    (
        "Dataset v013 contains no core geometry (Ae/Aw/Ve/le), permeability, saturation or "
        "B-H data; core geometry is a separate library with its own provenance status."
    ),
    (
        "Missing frequency / flux-density / temperature bounds are not coverage: they yield "
        "UNVERIFIED instead of extrapolation or defaults."
    ),
    "Results are L0 research estimates only; hardware remains NOT_RELEASED.",
]

_LOSS_LIMITS = [
    "Classical sinusoidal Steinmetz equation with vendor-published fit parameters; research reference only.",
    "No extrapolation or default material/temperature is applied unless the caller explicitly passes allow_extrapolation=True (result stays UNVERIFIED).",
    "Hardware remains NOT_RELEASED.",
]

_SELECTION_LIMITS = [
    "L0 geometry/electrical screening only; not a winding, loss, thermal, insulation or manufacturing design.",
    "Teaching-example core geometry is UNVERIFIED_EXAMPLE and not a manufacturer catalogue value.",
    "Material loss is UNVERIFIED whenever the v013 record does not declare the requested frequency/B/T domain; candidates are then flagged, not silently extrapolated.",
    "Copper/winding loss, proximity effect, core gap/fringing, leakage, insulation clearances and transient thermal behavior are not modeled.",
    "No via/perforation or current-density standard is defined or implied by this module; J and fill_factor are user inputs or flagged teaching-screening assumptions.",
    "Hardware remains NOT_RELEASED.",
]


# ---------------------------------------------------------------------------
# Small validation helpers
# ---------------------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _require_number(
    name: str,
    value: Any,
    *,
    positive: bool = False,
    nonnegative: bool = False,
) -> float:
    if not _is_number(value):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    number = float(value)
    if positive and not number > 0.0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    if nonnegative and number < 0.0:
        raise ValueError(f"{name} must be >= 0, got {value!r}")
    return number


def _require_string(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string, got {value!r}")
    return value.strip()


def _append_unique(items: list[str], message: str) -> None:
    if message not in items:
        items.append(message)


def _clamp01(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return max(0.0, min(1.0, value))


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"JSON constant {token!r} is not allowed (NaN/Infinity)")


def _check(status: str, detail: str, **extra: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {"status": status, "detail": detail}
    entry.update(extra)
    return entry


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------
# Materials (vendor-published Steinmetz reference fits from v013)
# ---------------------------------------------------------------------------


def _load_records() -> list[dict[str, Any]]:
    return load_steinmetz_records(DEFAULT_DATASET_PATH)


def _caveats_by_record(records: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Per-record caveat warnings taken from the public core_materials query API."""
    out: dict[str, list[str]] = {}
    for material in sorted({record["material"] for record in records}):
        found = find_steinmetz_records(material=material, records=records)
        for detail in found["diagnostics"]["match_details"]:
            out[detail["record_id"]] = list(detail["warnings"])
    return out


def _record_frequency_range(record: dict[str, Any]) -> dict[str, Any] | None:
    low = record.get("f_min_hz")
    high = record.get("f_max_hz")
    if low is not None and high is not None:
        inclusive = "temperature_factor" not in record
        return {
            "min": float(low),
            "max": float(high),
            "upper_inclusive": inclusive,
            "rule": "[f_min, f_max]" if inclusive else "[f_min, f_max)",
        }
    reference = record.get("reference_f_hz")
    if reference is not None:
        return {
            "reference_only_hz": float(reference),
            "note": "local reference point only; no frequency range is declared",
        }
    return None


def _record_b_range(record: dict[str, Any]) -> dict[str, Any] | None:
    high = record.get("b_max_t")
    if high is not None:
        calc = record.get("calculation_range_b_t")
        if calc is not None:
            return {
                "min": float(calc[0]),
                "max": float(high),
                "min_declared": True,
                "max_declared": True,
            }
        return {
            "min": 0.0,
            "max": float(high),
            "min_declared": False,
            "min_inferred": True,
            "max_declared": True,
            "note": "lower bound 0 T is an implementation inference, not vendor-declared",
        }
    reference = record.get("reference_b_t")
    if reference is not None:
        return {
            "reference_only_t": float(reference),
            "note": "local reference point only; no b_max_t is declared",
        }
    return None


def _build_material_summary(
    records: list[dict[str, Any]],
    temperature_c: float | None,
    caveats: dict[str, list[str]],
) -> dict[str, Any]:
    ordered = sorted(records, key=lambda r: r["record_id"])
    material = ordered[0]["material"]
    manufacturers = sorted({r["manufacturer"] for r in ordered})
    verification_statuses = sorted({r["verification_status"] for r in ordered})
    has_poly = any("temperature_factor" in r for r in ordered)
    has_discrete = any("temperature_factor" not in r for r in ordered)
    if has_poly and has_discrete:
        temperature_model = "mixed"
    elif has_poly:
        temperature_model = "vendor_temperature_polynomial"
    else:
        temperature_model = "discrete_exact"

    record_entries: list[dict[str, Any]] = []
    frequency_bands: list[dict[str, Any]] = []
    b_bounds: list[dict[str, Any]] = []
    poly_bounds: list[dict[str, Any]] = []
    discrete_temps: set[float] = set()
    matching_ids: list[str] = []
    warnings_order: list[str] = []

    for record in ordered:
        record_id = record["record_id"]
        tf = record.get("temperature_factor")
        if tf is not None:
            declared = record.get("temperature_range_c")
            if declared is not None:
                low = float(declared[0])
                high = float(declared[1])
                declared_flag = True
                bound_source = "record_field:temperature_range_c"
            else:
                low = float(POLYNOMIAL_TEMPERATURE_BOUNDS_C[0])
                high = float(POLYNOMIAL_TEMPERATURE_BOUNDS_C[1])
                declared_flag = False
                bound_source = "implementation_default_not_vendor_declared"
            covered = None if temperature_c is None else (low <= temperature_c <= high)
            k_si_value: float | None = None
            k_source: str | None = None
            if covered:
                factor = (
                    float(tf["ct2"]) * temperature_c * temperature_c
                    - float(tf["ct1"]) * temperature_c
                    + float(tf["ct0"])
                )
                if math.isfinite(factor) and factor > 0.0:
                    k_si_value = float(record["k_value_as_reported"]) * factor
                    k_source = "vendor_temperature_polynomial_at_queried_temperature"
            temp_applicability = {
                "type": "vendor_temperature_polynomial",
                "min_c": low,
                "max_c": high,
                "bound_declared_by_vendor": declared_flag,
                "bound_source": bound_source,
                "temperature_covered": covered,
            }
            bound_entry = {
                "min_c": low,
                "max_c": high,
                "bound_declared_by_vendor": declared_flag,
                "bound_source": bound_source,
            }
            if bound_entry not in poly_bounds:
                poly_bounds.append(bound_entry)
            bound_note = "vendor-declared" if declared_flag else "implementation bound, not vendor-declared"
            temperature_summary = (
                f"vendor temperature polynomial evaluated for {low:g}..{high:g} C ({bound_note})"
            )
        else:
            stored_temp = float(record["temp_c"])
            discrete_temps.add(stored_temp)
            covered = (
                None
                if temperature_c is None
                else abs(temperature_c - stored_temp) <= 1e-9
            )
            stored_k = record.get("k_value_SI_per_m3_Hz_T")
            k_si_value = (
                float(stored_k) if (covered and stored_k is not None) else None
            )
            k_source = (
                "dataset_stored_k_si_at_discrete_temperature"
                if k_si_value is not None
                else None
            )
            temp_applicability = {
                "type": "discrete_exact",
                "temp_c": stored_temp,
                "temperature_covered": covered,
            }
            temperature_summary = f"discrete exact temp_c={stored_temp:g} C (no interpolation defined)"
        if covered:
            matching_ids.append(record_id)

        frequency_range = _record_frequency_range(record)
        b_range = _record_b_range(record)
        frequency_bands.append({"record_id": record_id, "frequency_range_hz": frequency_range})
        b_bounds.append({"record_id": record_id, "b_range_t": b_range})

        record_warnings = list(caveats.get(record_id, []))
        for warning in record_warnings:
            _append_unique(warnings_order, warning)
        stored_k_si = record.get("k_value_SI_per_m3_Hz_T")
        record_entries.append(
            {
                "record_id": record_id,
                "manufacturer": record["manufacturer"],
                "alpha": float(record["alpha"]),
                "beta": float(record["beta"]),
                "stored_temp_c": float(record["temp_c"]),
                "stored_k_si": None if stored_k_si is None else float(stored_k_si),
                "k_si_at_queried_temperature": k_si_value,
                "k_source_at_queried_temperature": k_source,
                "temperature_applicability": temp_applicability,
                "temperature_summary": temperature_summary,
                "frequency_range_hz": frequency_range,
                "b_range_t": b_range,
                "verification_status": record["verification_status"],
                "source_type": record.get("source_type"),
                "vendor_material_status": record.get("vendor_material_status"),
                "warnings": record_warnings,
            }
        )

    discrete_list = sorted(discrete_temps)
    matching_sorted = sorted(matching_ids)
    if temperature_c is None:
        temperature_covered: bool | None = None
        detail = (
            "temperature_c not supplied: temperature applicability not evaluated "
            "(no default temperature is assumed)."
        )
        unverified_reason: str | None = None
    elif matching_sorted:
        temperature_covered = True
        detail = (
            f"temperature_c={temperature_c:g} C is covered by record(s) {matching_sorted}."
        )
        unverified_reason = None
    else:
        temperature_covered = False
        unverified_reason = (
            f"temperature_c={temperature_c:g} C is not covered by any record of material "
            f"{material!r}: stored discrete temperatures={discrete_list}; "
            f"polynomial bounds={poly_bounds}; no interpolation or extrapolation is applied "
            "(UNVERIFIED)."
        )
        detail = unverified_reason
        _append_unique(warnings_order, unverified_reason)

    temperature_applicability: dict[str, Any] = {
        "temperature_model": temperature_model,
        "discrete_temperatures_c": discrete_list,
        "polynomial_bounds_c": poly_bounds,
        "queried_temperature_c": temperature_c,
        "temperature_covered": temperature_covered,
        "matching_record_ids": matching_sorted,
        "detail": detail,
    }
    if unverified_reason is not None:
        temperature_applicability["unverified_reason"] = unverified_reason

    return {
        "material": material,
        "manufacturer": manufacturers[0] if len(manufacturers) == 1 else " / ".join(manufacturers),
        "manufacturers": manufacturers,
        "data_status": MATERIAL_DATA_STATUS,
        "verification_status": (
            verification_statuses[0]
            if len(verification_statuses) == 1
            else "+".join(verification_statuses)
        ),
        "verification_statuses": verification_statuses,
        "record_count": len(record_entries),
        "record_ids": [entry["record_id"] for entry in record_entries],
        "temperature_model": temperature_model,
        "temperature_applicability": temperature_applicability,
        "frequency_bands_hz": frequency_bands,
        "b_bounds_t": b_bounds,
        "records": record_entries,
        "steinmetz_parameters": [
            {
                "record_id": entry["record_id"],
                "k_si_at_queried_temperature": entry["k_si_at_queried_temperature"],
                "k_source_at_queried_temperature": entry["k_source_at_queried_temperature"],
                "alpha": entry["alpha"],
                "beta": entry["beta"],
                "temperature_summary": entry["temperature_summary"],
                "frequency_range_hz": entry["frequency_range_hz"],
                "b_range_t": entry["b_range_t"],
            }
            for entry in record_entries
        ],
        "warnings": warnings_order,
        "sources": [
            {
                "record_id": r["record_id"],
                "source_url": r["source_url"],
                "source_title": r["source_title"],
                "source_page_or_table": r["source_page_or_table"],
                "retrieved_at": r["retrieved_at"],
                "verification_status": r["verification_status"],
                "source_type": r.get("source_type"),
            }
            for r in ordered
        ],
        "limits": list(_MATERIAL_LIMITS),
        "usage": "research_reference_only_not_released",
        "hardware": HARDWARE_STATUS,
    }


def list_materials(
    temperature_c: float | None = None,
    material: str | None = None,
) -> list[dict[str, Any]]:
    """List v013 Steinmetz materials (vendor-published reference fits).

    ``temperature_c`` optionally evaluates temperature applicability and the
    SI ``k`` coefficient at that temperature (polynomial rows inside their
    bound, discrete rows only at an exact stored temperature).  ``material``
    optionally filters to one material name (case-insensitive).  No default
    material or temperature is applied.
    """
    if temperature_c is not None:
        temperature_c = _require_number("temperature_c", temperature_c)
    if material is not None:
        material = _require_string("material", material)
    records = _load_records()
    if material is not None:
        key = material.casefold()
        records = [r for r in records if r["material"].strip().casefold() == key]
    if not records:
        return []
    caveats = _caveats_by_record(records)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        grouped.setdefault(record["material"], []).append(record)
    return [
        _build_material_summary(grouped[name], temperature_c, caveats)
        for name in sorted(grouped)
    ]


def get_material(name: str, temperature_c: float | None = None) -> dict[str, Any]:
    """Return one material summary or a structured UNVERIFIED not-found record."""
    name = _require_string("name", name)
    if temperature_c is not None:
        temperature_c = _require_number("temperature_c", temperature_c)
    all_records = _load_records()
    key = name.casefold()
    selected = [r for r in all_records if r["material"].strip().casefold() == key]
    if not selected:
        available = sorted({r["material"] for r in all_records})
        return {
            "found": False,
            "material": name,
            "queried_temperature_c": temperature_c,
            "data_status": MATERIAL_DATA_STATUS,
            "status": "UNVERIFIED",
            "error": "unknown_material",
            "warnings": [
                f"material {name!r} is not in the v013 Steinmetz dataset; available materials: "
                f"{available}; no default material is selected."
            ],
            "available_materials": available,
            "usage": "research_reference_only_not_released",
            "hardware": HARDWARE_STATUS,
        }
    summary = _build_material_summary(selected, temperature_c, _caveats_by_record(selected))
    summary["found"] = True
    summary["queried_temperature_c"] = temperature_c
    if temperature_c is None:
        status = "TEMPERATURE_NOT_SPECIFIED"
    elif summary["temperature_applicability"]["temperature_covered"]:
        status = "APPLICABLE_AT_TEMPERATURE"
    else:
        status = "UNVERIFIED_TEMPERATURE_NOT_COVERED"
    summary["status"] = status
    return summary


def material_loss(
    material: str | None,
    frequency_hz: float | None,
    b_t: float | None,
    temperature_c: float | None,
    volume_m3: float | None = None,
    *,
    record_id: str | None = None,
    allow_extrapolation: bool = False,
) -> dict[str, Any]:
    """Strictly-evaluated sinusoidal Steinmetz loss through ``core_materials``.

    ``b_t`` is the sinusoidal **peak** flux density in tesla, matching
    ``core_materials.steinmetz_loss_density(b_pk_t=...)``.  Missing material
    or conditions, unknown materials, temperatures not covered by the stored
    model, and undeclared frequency/flux-density domains return
    ``status="UNVERIFIED"`` with reasons and no numeric result.  Only an
    explicit ``allow_extrapolation=True`` (forwarded to core_materials) can
    produce numbers outside declared coverage; such a result keeps
    ``status="UNVERIFIED"``, ``extrapolation=True`` and lists why.

    Invalid numeric arguments (negative/NaN/non-numeric) raise ``ValueError``.
    """
    if not isinstance(allow_extrapolation, bool):
        raise ValueError(f"allow_extrapolation must be a bool, got {allow_extrapolation!r}")

    base: dict[str, Any] = {
        "status": "UNVERIFIED",
        "material": material,
        "frequency_hz": frequency_hz,
        "b_t": b_t,
        "b_basis": "peak_tesla_sinusoidal_classical_steinmetz",
        "temperature_c": temperature_c,
        "volume_m3": volume_m3,
        "pv_w_m3": None,
        "core_loss_w": None,
        "record_id": record_id,
        "k_si": None,
        "alpha": None,
        "beta": None,
        "extrapolation": False,
        "coverage": None,
        "unverified_reasons": [],
        "warnings": [],
        "domain_diagnostics": None,
        "data_status": MATERIAL_DATA_STATUS,
        "usage": "research_reference_only_not_released",
        "hardware": HARDWARE_STATUS,
        "units": {
            "pv_w_m3": "W/m^3",
            "frequency_hz": "Hz",
            "b_t": "T (peak, sinusoidal)",
            "temperature_c": "degC",
            "volume_m3": "m^3",
            "core_loss_w": "W",
            "formula": "P_v[W/m^3] = k_SI * frequency_hz^alpha * b_t^beta",
        },
        "limits": list(_LOSS_LIMITS),
    }

    if not isinstance(material, str) or not material.strip():
        base["unverified_reasons"].append(
            "material must be an explicit non-empty string; no default material is assumed"
        )
        return base
    material_q = material.strip()

    all_materials = sorted({r["material"] for r in _load_records()})
    canonical = next((m for m in all_materials if m.casefold() == material_q.casefold()), None)
    if canonical is None:
        base["material"] = material_q
        base["available_materials"] = all_materials
        base["unverified_reasons"].append(
            f"material {material_q!r} is not present in the v013 Steinmetz dataset; "
            f"available materials: {all_materials}; no default material is selected"
        )
        return base
    base["material"] = canonical

    if record_id is not None:
        record_id = _require_string("record_id", record_id)
        base["record_id"] = record_id

    missing = [
        name
        for name, value in (
            ("frequency_hz", frequency_hz),
            ("b_t", b_t),
            ("temperature_c", temperature_c),
        )
        if value is None
    ]
    if missing:
        base["unverified_reasons"].append(
            "missing required condition(s): "
            + ", ".join(missing)
            + "; explicit frequency, flux density and temperature are required (no defaults)"
        )
        return base

    frequency = _require_number("frequency_hz", frequency_hz, positive=True)
    b_value = _require_number("b_t", b_t, nonnegative=True)
    temperature = _require_number("temperature_c", temperature_c)
    base["frequency_hz"] = frequency
    base["b_t"] = b_value
    base["temperature_c"] = temperature
    volume: float | None = None
    if volume_m3 is not None:
        volume = _require_number("volume_m3", volume_m3, positive=True)
        base["volume_m3"] = volume

    same_material = find_steinmetz_records(material=canonical)
    same_ids = {r["record_id"] for r in same_material["matches"]}
    diag = find_steinmetz_records(
        material=canonical,
        temperature_c=temperature,
        frequency_hz=frequency,
        b_pk_t=b_value,
    )
    matches = diag["matches"]
    exclusions = [
        {"record_id": e["record_id"], "reasons": list(e["reasons"])}
        for e in diag["diagnostics"]["exclusions"]
        if e["record_id"] in same_ids
    ]
    base["domain_diagnostics"] = {
        "matched_count": len(matches),
        "matched_record_ids": [m["record_id"] for m in matches],
        "exclusions": exclusions,
        "frequency_overlap": bool(diag["diagnostics"]["overlap"]["has_overlap"]),
        "in_declared_frequency_gap": bool(diag["diagnostics"]["frequency_gap"]["in_declared_gap"]),
    }

    if record_id is None:
        if len(matches) == 0 and not allow_extrapolation:
            reasons: list[str] = []
            for exclusion in exclusions:
                for reason in exclusion["reasons"]:
                    _append_unique(reasons, f"{exclusion['record_id']}: {reason}")
            if not reasons:
                reasons.append(
                    "no record for this material covers the requested conditions within its "
                    "declared/reference domain"
                )
            base["unverified_reasons"] = reasons
            base["warnings"].append(
                "UNVERIFIED: requested conditions are outside or lack declared coverage in every "
                "v013 record for this material; no extrapolation or default is applied. Pass "
                "allow_extrapolation=True (and record_id when needed) to override explicitly "
                "(result remains UNVERIFIED)."
            )
            return base
        if len(matches) > 1:
            ids = [m["record_id"] for m in matches]
            base["unverified_reasons"].append(
                f"ambiguous: {len(ids)} records cover the requested conditions ({ids}); pass "
                "record_id explicitly; no record is chosen silently"
            )
            base["warnings"].append(
                "UNVERIFIED: multiple covering records for the same material at this condition; "
                "explicit record_id is required."
            )
            return base

    try:
        result = steinmetz_loss_density(
            canonical,
            frequency,
            b_value,
            temperature,
            record_id=record_id,
            allow_extrapolation=allow_extrapolation,
        )
    except ValueError as exc:
        base["unverified_reasons"].append(str(exc))
        base["warnings"].append(
            "UNVERIFIED: core_materials.steinmetz_loss_density rejected the query; no "
            "extrapolation or default was applied."
        )
        return base

    extrapolated = bool(result["extrapolation"])
    base.update(
        {
            "status": "EVALUATED" if not extrapolated else "UNVERIFIED",
            "coverage": "within_declared_domain" if not extrapolated else "explicit_extrapolation",
            "extrapolation": extrapolated,
            "pv_w_m3": result["pv_w_m3"],
            "record_id": result["record_id"],
            "k_si": result["k_si"],
            "alpha": result["alpha"],
            "beta": result["beta"],
            "k_source": result["k_source"],
            "record_material": result["material"],
            "manufacturer": result["manufacturer"],
            "verification_status": result["verification_status"],
            "conditions": result["conditions"],
            "provenance": result["provenance"],
            "source_url": result["source_url"],
            "warnings": list(result["warnings"]),
            "unverified_reasons": list(result["extrapolation_reasons"]) if extrapolated else [],
        }
    )
    if extrapolated:
        _append_unique(
            base["warnings"],
            "UNVERIFIED: result was computed only because allow_extrapolation=True was passed "
            "explicitly; it lies outside or lacks declared coverage in the source record.",
        )

    if volume is not None:
        try:
            loss_w = _core_loss_w(
                frequency,
                b_value,
                result["k_si"],
                result["alpha"],
                result["beta"],
                volume,
            )
        except ValueError as exc:
            base["unverified_reasons"].append(f"core_loss_w failed: {exc}")
            _append_unique(base["warnings"], f"UNVERIFIED: core_loss_w failed: {exc}")
            if not extrapolated:
                base["status"] = "UNVERIFIED"
                base["coverage"] = "core_loss_not_computed"
        else:
            base["core_loss_w"] = loss_w
    else:
        _append_unique(
            base["warnings"],
            "volume_m3 not supplied: core_loss_w not computed (P_v only).",
        )
    return base


# ---------------------------------------------------------------------------
# Core geometry library (teaching examples + user-imported records)
# ---------------------------------------------------------------------------

_TEACHING_SOURCE = (
    "TEACHING_EXAMPLE_ASSUMPTION: illustrative parametric example generated inside "
    "core_library.py; NOT a manufacturer datasheet, catalogue or measured core "
    "(non-vendor; no manufacturer geometry is bundled)."
)

_TEACHING_NOTES = (
    "Round illustrative numbers chosen only to exercise E/ETD/EQ/UI core-selection "
    "screening; replace with user-imported datasheet geometry via make_core_record() "
    "before any engineering use."
)

_TEACHING_ASSUMPTIONS = [
    "TEACHING_EXAMPLE_ASSUMPTION: geometry values are round illustrative numbers, not a "
    "manufacturer catalogue or datasheet value.",
    "Material pairing is an illustrative teaching assignment, not a vendor-qualified "
    "core+material product.",
    "Effective parameters are assumed internally consistent: Ve = Ae * le and "
    "area_product = Ae * Aw.",
    "Height/width/depth are illustrative envelope dimensions; surface_area_m2 is a "
    "bounding-box estimate 2*(w*d + w*h + d*h) used only for lumped thermal screening.",
]

_TEACHING_WARNINGS = [
    "UNVERIFIED_EXAMPLE: not for hardware design; import real datasheet geometry with "
    "make_core_record() and verify it before engineering use.",
    "No manufacturer core geometry is bundled (databases/cores is an empty seed).",
]

# core_id, display name, shape, paired material, Ae [mm^2], Aw [mm^2], le [mm],
# outer width [mm], outer depth [mm], outer height [mm]
_TEACHING_SPECS: tuple[tuple[str, str, str, str, float, float, float, float, float, float], ...] = (
    (
        "teach_e_small_3c90",
        "Teaching Example E Small (3C90 pairing)",
        "E",
        "3C90",
        40.0,
        25.0,
        40.0,
        13.0,
        13.0,
        11.0,
    ),
    (
        "teach_e_medium_3c94",
        "Teaching Example E Medium (3C94 pairing)",
        "E",
        "3C94",
        80.0,
        60.0,
        55.0,
        18.0,
        15.0,
        14.0,
    ),
    (
        "teach_e_large_3c95",
        "Teaching Example E Large (3C95 pairing)",
        "E",
        "3C95",
        180.0,
        140.0,
        80.0,
        30.0,
        22.0,
        22.0,
    ),
    (
        "teach_etd_low_3c96",
        "Teaching Example ETD Low-Profile (3C96 pairing)",
        "ETD",
        "3C96",
        95.0,
        90.0,
        60.0,
        25.0,
        25.0,
        12.5,
    ),
    (
        "teach_etd_medium_3c98",
        "Teaching Example ETD Medium (3C98 pairing)",
        "ETD",
        "3C98",
        150.0,
        130.0,
        75.0,
        30.0,
        30.0,
        18.0,
    ),
    (
        "teach_etd_large_3c96",
        "Teaching Example ETD Large (3C96 pairing)",
        "ETD",
        "3C96",
        250.0,
        260.0,
        90.0,
        40.0,
        40.0,
        26.0,
    ),
    (
        "teach_eq_low_pc95",
        "Teaching Example EQ Low-Profile (PC95 pairing)",
        "EQ",
        "PC95",
        70.0,
        140.0,
        52.0,
        26.0,
        20.0,
        10.0,
    ),
    (
        "teach_eq_medium_3c96",
        "Teaching Example EQ Medium (3C96 pairing)",
        "EQ",
        "3C96",
        130.0,
        260.0,
        70.0,
        32.0,
        25.0,
        14.0,
    ),
    (
        "teach_ui_slim_3f3",
        "Teaching Example UI Slim (3F3 pairing)",
        "UI",
        "3F3",
        55.0,
        200.0,
        45.0,
        38.0,
        16.0,
        8.0,
    ),
    (
        "teach_ui_wide_3f36",
        "Teaching Example UI Wide (3F36 pairing)",
        "UI",
        "3F36",
        120.0,
        420.0,
        62.0,
        50.0,
        22.0,
        12.0,
    ),
    (
        "teach_eq_hf_3f4",
        "Teaching Example EQ High-Frequency (3F4 pairing)",
        "EQ",
        "3F4",
        45.0,
        70.0,
        40.0,
        22.0,
        18.0,
        9.0,
    ),
    (
        "teach_ui_micro_n87",
        "Teaching Example UI Micro (N87 pairing)",
        "UI",
        "N87",
        25.0,
        120.0,
        32.0,
        30.0,
        13.0,
        6.0,
    ),
)


def _build_teaching_cores() -> list[dict[str, Any]]:
    cores: list[dict[str, Any]] = []
    for (
        core_id,
        name,
        shape,
        material,
        ae_mm2,
        aw_mm2,
        le_mm,
        width_mm,
        depth_mm,
        height_mm,
    ) in _TEACHING_SPECS:
        ae_m2 = ae_mm2 * 1.0e-6
        aw_m2 = aw_mm2 * 1.0e-6
        le_m = le_mm * 1.0e-3
        width_m = width_mm * 1.0e-3
        depth_m = depth_mm * 1.0e-3
        height_m = height_mm * 1.0e-3
        footprint_m2 = width_m * depth_m
        cores.append(
            {
                "core_id": core_id,
                "name": name,
                "shape": shape,
                "material": material,
                "ae_m2": ae_m2,
                "aw_m2": aw_m2,
                "ve_m3": ae_m2 * le_m,
                "le_m": le_m,
                "area_product_m4": ae_m2 * aw_m2,
                "height_m": height_m,
                "width_m": width_m,
                "depth_m": depth_m,
                "footprint_m2": footprint_m2,
                "footprint_max_dim_m": max(width_m, depth_m),
                "surface_area_m2": 2.0
                * (
                    width_m * depth_m
                    + width_m * height_m
                    + depth_m * height_m
                ),
                "gap_m": None,
                "units": dict(SI_UNITS),
                "source": _TEACHING_SOURCE,
                "data_status": TEACHING_DATA_STATUS,
                "verification_status": TEACHING_VERIFICATION_STATUS,
                "material_data_status": MATERIAL_DATA_STATUS,
                "assumptions": list(_TEACHING_ASSUMPTIONS),
                "warnings": list(_TEACHING_WARNINGS),
                "notes": _TEACHING_NOTES,
            }
        )
    return cores


_REQUIRED_CORE_STRING_FIELDS = (
    "core_id",
    "name",
    "shape",
    "material",
    "source",
    "data_status",
    "verification_status",
)
_REQUIRED_CORE_NUMBER_FIELDS = ("ae_m2", "aw_m2", "ve_m3", "le_m", "area_product_m4")
_OPTIONAL_CORE_DIMENSION_FIELDS = (
    "height_m",
    "width_m",
    "depth_m",
    "footprint_m2",
    "footprint_max_dim_m",
    "surface_area_m2",
    "gap_m",
)


def _validate_core_record(record: Any, loc: str = "core") -> dict[str, Any]:
    """Validate and normalise one core geometry record (teaching or user-import)."""
    if not isinstance(record, dict):
        raise ValueError(f"{loc}: core record must be an object, got {type(record).__name__}")
    rec = copy.deepcopy(record)
    for field in _REQUIRED_CORE_STRING_FIELDS:
        if field not in rec:
            raise ValueError(f"{loc}: missing required field {field!r}")
        rec[field] = _require_string(f"{loc}.{field}", rec[field])
    for field in _REQUIRED_CORE_NUMBER_FIELDS:
        if field not in rec:
            raise ValueError(f"{loc}: missing required field {field!r}")
        rec[field] = _require_number(f"{loc}.{field}", rec[field], positive=True)

    units = rec.get("units")
    if not isinstance(units, dict):
        raise ValueError(
            f"{loc}: 'units' must be the explicit SI unit mapping {SI_UNITS}, got {units!r}"
        )
    if set(units) != set(SI_UNITS) or any(units[key] != SI_UNITS[key] for key in SI_UNITS):
        raise ValueError(
            f"{loc}: unsupported units {units!r}; only SI units {SI_UNITS} are accepted "
            "(convert mm/cm values to SI before import)"
        )

    data_status = rec["data_status"]
    verification_status = rec["verification_status"]
    if data_status == TEACHING_DATA_STATUS:
        if verification_status != TEACHING_VERIFICATION_STATUS:
            raise ValueError(
                f"{loc}: data_status {data_status!r} requires verification_status "
                f"{TEACHING_VERIFICATION_STATUS!r}, got {verification_status!r}"
            )
    elif data_status == USER_DATA_STATUS:
        if verification_status != USER_VERIFICATION_STATUS:
            raise ValueError(
                f"{loc}: data_status {data_status!r} requires verification_status "
                f"{USER_VERIFICATION_STATUS!r}, got {verification_status!r}"
            )
    else:
        raise ValueError(
            f"{loc}: data_status {data_status!r} is not accepted; this library stores only "
            f"teaching examples ({TEACHING_DATA_STATUS!r}) and user imports "
            f"({USER_DATA_STATUS!r}); no manufacturer/vendor core geometry is bundled or accepted"
        )

    expected_ap = rec["ae_m2"] * rec["aw_m2"]
    if not math.isclose(rec["area_product_m4"], expected_ap, rel_tol=1e-6, abs_tol=0.0):
        raise ValueError(
            f"{loc}: area_product_m4={rec['area_product_m4']!r} is inconsistent with "
            f"ae_m2*aw_m2={expected_ap!r}"
        )

    for field in _OPTIONAL_CORE_DIMENSION_FIELDS:
        if field in rec:
            if rec[field] is None:
                continue
            rec[field] = _require_number(f"{loc}.{field}", rec[field], positive=True)

    for field in ("assumptions", "warnings"):
        value = rec.get(field)
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise ValueError(f"{loc}: field {field!r} must be a list of strings, got {value!r}")

    assumptions = list(rec["assumptions"])
    warnings_list = list(rec["warnings"])

    width = rec.get("width_m")
    depth = rec.get("depth_m")
    height = rec.get("height_m")
    if width is not None and depth is not None:
        derived_footprint = width * depth
        if rec.get("footprint_m2") is None:
            rec["footprint_m2"] = derived_footprint
        elif not math.isclose(rec["footprint_m2"], derived_footprint, rel_tol=0.05, abs_tol=0.0):
            _append_unique(
                warnings_list,
                f"footprint_m2={rec['footprint_m2']!r} differs from width_m*depth_m="
                f"{derived_footprint!r} by more than 5%; the supplied footprint_m2 is kept.",
            )
        if rec.get("footprint_max_dim_m") is None:
            rec["footprint_max_dim_m"] = max(width, depth)
    if rec.get("surface_area_m2") is None and width is not None and depth is not None and height is not None:
        rec["surface_area_m2"] = 2.0 * (width * depth + width * height + depth * height)
        _append_unique(
            assumptions,
            "surface_area_m2 not supplied: estimated as bounding-box area "
            "2*(w*d + w*h + d*h) for lumped thermal screening only.",
        )

    derived_ve = rec["ae_m2"] * rec["le_m"]
    if abs(rec["ve_m3"] - derived_ve) > 0.35 * max(rec["ve_m3"], derived_ve):
        _append_unique(
            warnings_list,
            f"ve_m3={rec['ve_m3']!r} differs from ae_m2*le_m={derived_ve!r} by more than "
            "35%; check provenance (screening uses the supplied ve_m3).",
        )

    rec["assumptions"] = assumptions
    rec["warnings"] = warnings_list
    rec.setdefault("gap_m", None)
    rec.setdefault("notes", "")
    if rec["notes"] is not None and not isinstance(rec["notes"], str):
        raise ValueError(f"{loc}: 'notes' must be a string or null, got {rec['notes']!r}")
    rec.setdefault("material_data_status", MATERIAL_DATA_STATUS)
    return rec


def make_core_record(
    core_id: str,
    name: str,
    shape: str,
    material: str,
    ae_m2: float,
    aw_m2: float,
    ve_m3: float,
    le_m: float,
    source: str,
    units: dict[str, str] | None = None,
    height_m: float | None = None,
    width_m: float | None = None,
    depth_m: float | None = None,
    footprint_m2: float | None = None,
    footprint_max_dim_m: float | None = None,
    surface_area_m2: float | None = None,
    gap_m: float | None = None,
    assumptions: list[str] | None = None,
    warnings: list[str] | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Build a user-imported real-geometry core record (SI units required).

    All of ``ae_m2``, ``aw_m2``, ``ve_m3``, ``le_m`` must be positive finite
    SI numbers and ``source`` must be a non-empty description of the real
    datasheet/measurement provenance.  Non-SI ``units``, missing/empty
    strings, negative/zero/NaN values and non-numeric values raise
    ``ValueError``.  The returned record is always marked
    ``USER_IMPORTED_GEOMETRY`` / ``UNVERIFIED_USER_IMPORTED``: this library
    records the caller-supplied source but does not verify it.
    """
    core_id_v = _require_string("core_id", core_id)
    name_v = _require_string("name", name)
    shape_v = _require_string("shape", shape)
    material_v = _require_string("material", material)
    source_v = _require_string("source", source)
    ae = _require_number("ae_m2", ae_m2, positive=True)
    aw = _require_number("aw_m2", aw_m2, positive=True)
    ve = _require_number("ve_m3", ve_m3, positive=True)
    le = _require_number("le_m", le_m, positive=True)

    if units is not None:
        if not isinstance(units, dict):
            raise ValueError(f"units must be a dict equal to {SI_UNITS}, got {units!r}")
        if set(units) != set(SI_UNITS) or any(units[key] != SI_UNITS[key] for key in SI_UNITS):
            raise ValueError(
                f"unsupported units {units!r}; only SI units {SI_UNITS} are accepted "
                "(convert mm/cm values to SI before import)"
            )

    width = None if width_m is None else _require_number("width_m", width_m, positive=True)
    depth = None if depth_m is None else _require_number("depth_m", depth_m, positive=True)
    height = None if height_m is None else _require_number("height_m", height_m, positive=True)
    footprint = (
        None if footprint_m2 is None else _require_number("footprint_m2", footprint_m2, positive=True)
    )
    footprint_max_dim = (
        None
        if footprint_max_dim_m is None
        else _require_number("footprint_max_dim_m", footprint_max_dim_m, positive=True)
    )
    surface_area = (
        None if surface_area_m2 is None else _require_number("surface_area_m2", surface_area_m2, positive=True)
    )
    gap = None if gap_m is None else _require_number("gap_m", gap_m, positive=True)

    assumptions_list: list[str] = []
    if assumptions is not None:
        if not isinstance(assumptions, list) or any(not isinstance(item, str) for item in assumptions):
            raise ValueError("assumptions must be a list of strings or None")
        assumptions_list.extend(assumptions)
    warnings_list: list[str] = []
    if warnings is not None:
        if not isinstance(warnings, list) or any(not isinstance(item, str) for item in warnings):
            raise ValueError("warnings must be a list of strings or None")
        warnings_list.extend(warnings)
    if notes is not None and not isinstance(notes, str):
        raise ValueError(f"notes must be a string or None, got {notes!r}")

    _append_unique(
        assumptions_list,
        "User-supplied geometry and source text are unverified by this library "
        "(verification_status=UNVERIFIED_USER_IMPORTED).",
    )
    _append_unique(
        warnings_list,
        "User-imported geometry: confirm Ae/Aw/Ve/le against the cited source before any "
        "engineering use; not a manufacturer-verified record.",
    )

    if width is not None and depth is not None:
        derived_footprint = width * depth
        if footprint is None:
            footprint = derived_footprint
        elif not math.isclose(footprint, derived_footprint, rel_tol=0.05, abs_tol=0.0):
            _append_unique(
                warnings_list,
                f"footprint_m2={footprint!r} differs from width_m*depth_m={derived_footprint!r} "
                "by more than 5%; the supplied footprint_m2 is kept.",
            )
        if footprint_max_dim is None:
            footprint_max_dim = max(width, depth)
    elif footprint is not None and footprint_max_dim is None:
        footprint_max_dim = math.sqrt(footprint)
        _append_unique(
            assumptions_list,
            "footprint_max_dim_m not supplied: approximated as sqrt(footprint_m2).",
        )
    if surface_area is None and width is not None and depth is not None and height is not None:
        surface_area = 2.0 * (width * depth + width * height + depth * height)
        _append_unique(
            assumptions_list,
            "surface_area_m2 not supplied: estimated as bounding-box area "
            "2*(w*d + w*h + d*h) for lumped thermal screening only.",
        )

    try:
        known_materials = sorted({r["material"] for r in _load_records()})
    except (OSError, ValueError):
        known_materials = []
    if known_materials and material_v.casefold() not in {m.casefold() for m in known_materials}:
        _append_unique(
            warnings_list,
            f"material {material_v!r} is not in the v013 Steinmetz dataset ({known_materials}); "
            "material_loss and thermal screening for this record will be UNVERIFIED.",
        )

    record: dict[str, Any] = {
        "core_id": core_id_v,
        "name": name_v,
        "shape": shape_v,
        "material": material_v,
        "ae_m2": ae,
        "aw_m2": aw,
        "ve_m3": ve,
        "le_m": le,
        "area_product_m4": ae * aw,
        "height_m": height,
        "width_m": width,
        "depth_m": depth,
        "footprint_m2": footprint,
        "footprint_max_dim_m": footprint_max_dim,
        "surface_area_m2": surface_area,
        "gap_m": gap,
        "units": dict(SI_UNITS),
        "source": source_v,
        "data_status": USER_DATA_STATUS,
        "verification_status": USER_VERIFICATION_STATUS,
        "material_data_status": MATERIAL_DATA_STATUS,
        "assumptions": assumptions_list,
        "warnings": warnings_list,
        "notes": "" if notes is None else notes,
    }
    return _validate_core_record(record, loc=f"core {core_id_v!r}")


def load_cores(path: str | os.PathLike[str] | None = None) -> list[dict[str, Any]]:
    """Load core records from ``path`` or return the bundled teaching examples.

    ``path=None`` returns fresh copies of the 12 flagged teaching examples
    (never vendor geometry).  A JSON list, a JSON object with a ``cores``
    list, or JSONL is accepted from ``path``; every record is strictly
    validated (SI units, status pairs, positive values, consistent area
    product, unique ``core_id``).
    """
    if path is None:
        return _build_teaching_cores()
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"core library file not found: {file_path}")
    text = file_path.read_text(encoding="utf-8")
    raw_records: Any
    if file_path.suffix.lower() == ".jsonl":
        raw_records = []
        for line_no, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                raw_records.append(json.loads(line, parse_constant=_reject_json_constant))
            except ValueError as exc:
                raise ValueError(f"{file_path}:{line_no}: invalid strict JSON: {exc}") from exc
    else:
        try:
            data = json.loads(text, parse_constant=_reject_json_constant)
        except ValueError as exc:
            raise ValueError(f"{file_path}: invalid strict JSON: {exc}") from exc
        if isinstance(data, dict) and "cores" in data:
            raw_records = data["cores"]
        else:
            raw_records = data
        if not isinstance(raw_records, list):
            raise ValueError(
                f"{file_path}: expected a JSON list of core records or an object with a "
                "'cores' list"
            )
    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_records):
        record = _validate_core_record(raw, loc=f"{file_path}:cores[{index}]")
        if record["core_id"] in seen_ids:
            raise ValueError(f"{file_path}: duplicate core_id {record['core_id']!r}")
        seen_ids.add(record["core_id"])
        records.append(record)
    return records


def list_cores(
    query: str | None = None,
    material: str | None = None,
    shape: str | None = None,
) -> list[dict[str, Any]]:
    """Filter the bundled teaching-example core library (returns copies)."""
    if query is not None and not isinstance(query, str):
        raise ValueError(f"query must be a string or None, got {query!r}")
    if material is not None and not isinstance(material, str):
        raise ValueError(f"material must be a string or None, got {material!r}")
    if shape is not None and not isinstance(shape, str):
        raise ValueError(f"shape must be a string or None, got {shape!r}")
    query_key = query.strip().casefold() if query is not None and query.strip() else None
    material_key = material.strip().casefold() if material is not None and material.strip() else None
    shape_key = shape.strip().casefold() if shape is not None and shape.strip() else None
    out: list[dict[str, Any]] = []
    for core in _build_teaching_cores():
        if material_key is not None and core["material"].casefold() != material_key:
            continue
        if shape_key is not None and core["shape"].casefold() != shape_key:
            continue
        if query_key is not None:
            haystack = " | ".join(
                str(core.get(field, ""))
                for field in ("core_id", "name", "shape", "material", "source", "notes")
            ).casefold()
            if query_key not in haystack:
                continue
        out.append(copy.deepcopy(core))
    return out


def get_core(core_id: str) -> dict[str, Any] | None:
    """Return one bundled core record (copy) or ``None`` when not found."""
    core_id = _require_string("core_id", core_id)
    for core in _build_teaching_cores():
        if core["core_id"] == core_id:
            return copy.deepcopy(core)
    return None


def _resolve_allowed_export_path(path: str | os.PathLike[str]) -> Path:
    target = Path(path).resolve()
    roots = [Path(tempfile.gettempdir()).resolve(), (PROJECT_ROOT / "artifacts").resolve(), (PROJECT_ROOT / "projects").resolve()]
    extra_root = Path(r"D:\Temp\19863\opencode")
    if extra_root.exists():
        roots.append(extra_root.resolve())
    if not any(_is_relative_to(target, root) for root in roots):
        raise ValueError(
            f"refusing to write core library to {target}: only temporary directories and the "
            "project's artifacts/ or projects/ directories are allowed"
        )
    if target.suffix.lower() != ".json":
        raise ValueError(f"refusing to write core library to {target}: '.json' suffix is required")
    return target


def save_example_library(path: str | os.PathLike[str]) -> str:
    """Atomically write the teaching-example library JSON to an allowed directory."""
    target = _resolve_allowed_export_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "planarmag.studio.core_library.example_library.v1",
        "data_status": TEACHING_DATA_STATUS,
        "verification_status": TEACHING_VERIFICATION_STATUS,
        "hardware": HARDWARE_STATUS,
        "cores": load_cores(),
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return str(target)


# ---------------------------------------------------------------------------
# Core selection screening
# ---------------------------------------------------------------------------


def _normalize_requirements(
    requirements: dict[str, Any],
) -> tuple[dict[str, Any], list[str], list[str], dict[str, Any], list[str]]:
    if not isinstance(requirements, dict):
        raise ValueError(f"requirements must be a dict, got {type(requirements).__name__}")
    unknown_keys = sorted(set(requirements) - _KNOWN_REQUIREMENT_KEYS)
    missing_keys = [key for key in REQUIRED_REQUIREMENT_KEYS if requirements.get(key) is None]
    if missing_keys:
        raise ValueError(
            f"requirements missing required key(s): {missing_keys}; required: "
            f"{list(REQUIRED_REQUIREMENT_KEYS)}"
        )
    req: dict[str, Any] = {}
    req["output_power_w"] = _require_number(
        "requirements.output_power_w", requirements["output_power_w"], positive=True
    )
    req["frequency_hz"] = _require_number(
        "requirements.frequency_hz", requirements["frequency_hz"], positive=True
    )
    req["input_voltage_v"] = _require_number(
        "requirements.input_voltage_v", requirements["input_voltage_v"], positive=True
    )
    req["output_voltage_v"] = _require_number(
        "requirements.output_voltage_v", requirements["output_voltage_v"], positive=True
    )
    bmax = _require_number("requirements.bmax_t", requirements["bmax_t"], positive=True)
    if bmax > 1.0:
        raise ValueError(f"requirements.bmax_t must be <= 1.0 T for screening, got {bmax!r}")
    req["bmax_t"] = bmax

    assumptions: list[str] = [
        "Waveform/shape screening assumption: symmetric square-wave primary voltage, "
        "B_peak = input_voltage_v / (4 * frequency_hz * Np * Ae).",
        "Simple two-winding transformer assumption: input_voltage_v across the primary and "
        "output_voltage_v at the secondary; no taps, magnetizing current, leakage or "
        "skin/proximity effect is modeled.",
        "Window screening assumption: only bare copper area (Np*I_pri_rms + Ns*I_sec_rms)/J "
        "is compared with fill_factor*Aw; insulation, termination and clearance area is not modeled.",
        "Thermal screening assumption: steady-state lumped model, core loss only (winding/copper "
        "loss excluded), single constant h over an assumed isothermal surface or a user-supplied "
        "R_th; not a thermal simulation.",
        "Material parameters are vendor-published Steinmetz reference fits from dataset v013; "
        "undeclared or exceeded frequency/flux/temperature domains make material loss UNVERIFIED "
        "and are never silently extrapolated.",
    ]
    unverified: list[str] = [
        "Cooling conditions (airflow, mounting, copper loss, emissivity, ambient definition) are "
        "not supplied; temperature-rise estimates use a lumped core-loss-only assumption or a "
        "user-supplied R_th and remain screening estimates.",
        "Winding/copper loss, AC proximity effect and temperature-dependent resistivity are not "
        "modeled in this module; total transformer loss and hotspot temperature are UNVERIFIED here.",
    ]
    defaults: dict[str, Any] = {}

    primary_turns = requirements.get("primary_turns")
    if primary_turns is None:
        req["primary_turns"] = None
        assumptions.append(
            "primary_turns not given: Np = ceil(Vin / (4 * f * Ae * bmax_t)) under the "
            "square-wave assumption; secondary turns Ns = max(1, round(Np * Vout / Vin))."
        )
    else:
        if isinstance(primary_turns, bool) or not isinstance(primary_turns, int) or primary_turns < 1:
            raise ValueError(
                f"requirements.primary_turns must be a positive integer, got {primary_turns!r}"
            )
        req["primary_turns"] = primary_turns

    current_density = requirements.get("current_density_a_mm2")
    if current_density is None:
        req["current_density_a_mm2"] = DEFAULT_CURRENT_DENSITY_A_MM2
        defaults["current_density_a_mm2"] = DEFAULT_CURRENT_DENSITY_A_MM2
        assumptions.append(
            f"current_density_a_mm2 not given: teaching-screening default "
            f"{DEFAULT_CURRENT_DENSITY_A_MM2:g} A/mm^2 assumed (NOT a standard or vendor limit; "
            "UNVERIFIED assumption)."
        )
    else:
        req["current_density_a_mm2"] = _require_number(
            "requirements.current_density_a_mm2", current_density, positive=True
        )

    fill_factor = requirements.get("fill_factor")
    if fill_factor is None:
        req["fill_factor"] = DEFAULT_FILL_FACTOR
        defaults["fill_factor"] = DEFAULT_FILL_FACTOR
        assumptions.append(
            f"fill_factor not given: teaching-screening default {DEFAULT_FILL_FACTOR:g} assumed "
            "as the maximum bare-copper fraction of Aw (NOT a standard or manufacturing rule; "
            "UNVERIFIED assumption)."
        )
    else:
        fill_factor_v = _require_number("requirements.fill_factor", fill_factor, positive=True)
        if fill_factor_v > 1.0:
            raise ValueError(f"requirements.fill_factor must be <= 1.0, got {fill_factor!r}")
        req["fill_factor"] = fill_factor_v

    efficiency = requirements.get("efficiency")
    if efficiency is None:
        req["efficiency"] = DEFAULT_EFFICIENCY
        defaults["efficiency"] = DEFAULT_EFFICIENCY
        assumptions.append(
            "efficiency not given: ideal efficiency 1.0 assumed (optimistic; input current and "
            "primary copper area are underestimated; UNVERIFIED assumption)."
        )
    else:
        efficiency_v = _require_number("requirements.efficiency", efficiency, positive=True)
        if efficiency_v > 1.0:
            raise ValueError(f"requirements.efficiency must be <= 1.0, got {efficiency!r}")
        req["efficiency"] = efficiency_v

    for key in ("ambient_c", "max_temp_c", "operating_temp_c"):
        value = requirements.get(key)
        if value is None:
            req[key] = None
            continue
        number = _require_number(f"requirements.{key}", value)
        if number <= -273.15:
            raise ValueError(f"requirements.{key} must be above absolute zero, got {value!r}")
        req[key] = number
    if req["ambient_c"] is not None and req["max_temp_c"] is not None:
        if req["max_temp_c"] < req["ambient_c"]:
            raise ValueError(
                f"requirements.max_temp_c ({req['max_temp_c']!r}) must be >= ambient_c "
                f"({req['ambient_c']!r})"
            )
    if req["ambient_c"] is None:
        unverified.append(
            "ambient_c not supplied: temperature-rise and absolute temperature estimates cannot be completed."
        )
    if req["max_temp_c"] is None:
        unverified.append(
            "max_temp_c not supplied: maximum-temperature screening check cannot be completed."
        )
    if req["ambient_c"] is None or req["max_temp_c"] is None:
        assumptions.append(
            "Temperature-rise envelope screening is incomplete because ambient_c and max_temp_c "
            "were not both supplied."
        )

    for key in (
        "max_height_m",
        "max_footprint_m",
        "max_footprint_area_m2",
        "min_ae_m2",
        "max_volume_m3",
        "max_core_loss_w",
        "h_w_m2k",
        "thermal_resistance_k_per_w",
    ):
        value = requirements.get(key)
        req[key] = (
            None
            if value is None
            else _require_number(f"requirements.{key}", value, positive=True)
        )
    return req, assumptions, unverified, defaults, unknown_keys


def _evaluate_candidate(core: dict[str, Any], req: dict[str, Any]) -> dict[str, Any]:
    ae = float(core["ae_m2"])
    aw = float(core["aw_m2"])
    ve = float(core["ve_m3"])
    le = float(core["le_m"])
    ap = float(core["area_product_m4"])
    f = req["frequency_hz"]
    vin = req["input_voltage_v"]
    vout = req["output_voltage_v"]
    pout = req["output_power_w"]
    bmax = req["bmax_t"]
    eta = req["efficiency"]
    current_density = req["current_density_a_mm2"] * 1.0e6
    ku = req["fill_factor"]

    checks: dict[str, dict[str, Any]] = {}
    reasons: list[str] = []
    warnings_list: list[str] = []
    assumptions_list: list[str] = []
    unverified_required: list[str] = []

    # --- Ae / volt-second flux density / turns -----------------------------
    np_continuous = vin / (4.0 * f * ae * bmax)
    if req["primary_turns"] is not None:
        np_used = req["primary_turns"]
        np_source = "user_supplied_primary_turns"
        b_peak = vin / (4.0 * f * np_used * ae)
        minimum_np = max(1, math.ceil(np_continuous - 1e-12))
        if b_peak <= bmax * (1.0 + 1e-12):
            checks["flux_density"] = _check(
                CHECK_PASS,
                f"B_peak={b_peak:.6g} T <= bmax_t={bmax:.6g} T at user Np={np_used}; "
                f"Ae={ae:.6g} m^2.",
                b_peak_t=b_peak,
                bmax_t=bmax,
                primary_turns=np_used,
                minimum_primary_turns=minimum_np,
            )
        else:
            detail = (
                f"B_peak={b_peak:.6g} T exceeds bmax_t={bmax:.6g} T at user Np={np_used}; "
                f"minimum primary turns for this core is {minimum_np}."
            )
            checks["flux_density"] = _check(
                CHECK_FAIL,
                detail,
                b_peak_t=b_peak,
                bmax_t=bmax,
                primary_turns=np_used,
                minimum_primary_turns=minimum_np,
            )
            reasons.append(f"flux_density: {detail}")
    else:
        np_used = max(1, math.ceil(np_continuous - 1e-12))
        np_source = "derived_minimum_turns_square_wave"
        b_peak = vin / (4.0 * f * np_used * ae)
        checks["flux_density"] = _check(
            CHECK_PASS,
            f"Derived Np={np_used} gives B_peak={b_peak:.6g} T <= bmax_t={bmax:.6g} T "
            f"(Ae={ae:.6g} m^2; continuous minimum Np={np_continuous:.6g}).",
            b_peak_t=b_peak,
            bmax_t=bmax,
            primary_turns=np_used,
            minimum_primary_turns=np_used,
        )
        assumptions_list.append(
            f"Np={np_used} derived as ceil(Vin/(4*f*Ae*bmax_t)) under symmetric square-wave assumption."
        )

    ns_ideal = np_used * vout / vin
    ns_used = max(1, int(round(ns_ideal)))
    if abs(ns_used - ns_ideal) > 1e-9:
        warnings_list.append(
            f"Secondary turns rounded to integer Ns={ns_used} (ideal Np*Vout/Vin={ns_ideal:.6g}); "
            "winding/turns-ratio error is not evaluated here."
        )

    # --- currents / window fill (Aw) ---------------------------------------
    i_in = pout / (eta * vin)
    i_out = pout / vout
    a_cu_req = (np_used * i_in + ns_used * i_out) / current_density
    window_utilization = a_cu_req / aw
    fill_ratio = a_cu_req / (ku * aw)
    if not math.isfinite(fill_ratio) or fill_ratio > 1.0 + 1e-9:
        detail = (
            f"required bare-copper area {a_cu_req:.6g} m^2 exceeds fill_factor*Aw={ku * aw:.6g} m^2 "
            f"(window_fill_ratio={fill_ratio:.6g} > 1; window_utilization={window_utilization:.6g})."
        )
        checks["window_fill"] = _check(
            CHECK_FAIL,
            detail,
            required_copper_area_m2=a_cu_req,
            available_copper_area_m2=ku * aw,
            window_utilization=window_utilization,
            window_fill_ratio=fill_ratio if math.isfinite(fill_ratio) else None,
        )
        reasons.append(f"window_fill: {detail}")
    else:
        checks["window_fill"] = _check(
            CHECK_PASS,
            f"required bare-copper area {a_cu_req:.6g} m^2 <= fill_factor*Aw={ku * aw:.6g} m^2 "
            f"(window_fill_ratio={fill_ratio:.6g}; window_utilization={window_utilization:.6g}).",
            required_copper_area_m2=a_cu_req,
            available_copper_area_m2=ku * aw,
            window_utilization=window_utilization,
            window_fill_ratio=fill_ratio,
        )

    # --- area product (Ae*Aw) ---------------------------------------------
    ap_required = pout * (1.0 + eta) / (4.0 * f * bmax * current_density * eta * ku)
    ap_ratio = ap_required / ap
    area_product_power_limit_w = ap * 4.0 * f * bmax * current_density * eta * ku / (1.0 + eta)
    if not math.isfinite(ap_ratio) or ap_ratio > 1.0 + 1e-9:
        detail = (
            f"required area product {ap_required:.6g} m^4 exceeds core Ae*Aw={ap:.6g} m^4 "
            f"(ratio={ap_ratio:.6g}; estimated power capability under assumptions="
            f"{area_product_power_limit_w:.6g} W < output_power_w={pout:.6g} W)."
        )
        checks["area_product"] = _check(
            CHECK_FAIL,
            detail,
            area_product_required_m4=ap_required,
            area_product_ratio=ap_ratio if math.isfinite(ap_ratio) else None,
            area_product_power_limit_w=area_product_power_limit_w,
        )
        reasons.append(f"area_product: {detail}")
    else:
        checks["area_product"] = _check(
            CHECK_PASS,
            f"required area product {ap_required:.6g} m^4 <= core Ae*Aw={ap:.6g} m^4 "
            f"(ratio={ap_ratio:.6g}; estimated power capability under assumptions="
            f"{area_product_power_limit_w:.6g} W).",
            area_product_required_m4=ap_required,
            area_product_ratio=ap_ratio,
            area_product_power_limit_w=area_product_power_limit_w,
        )

    # --- optional explicit envelope / minimum-Ae / volume checks -----------
    if req["min_ae_m2"] is not None:
        if ae >= req["min_ae_m2"] * (1.0 - 1e-12):
            checks["min_ae"] = _check(
                CHECK_PASS,
                f"Ae={ae:.6g} m^2 >= min_ae_m2={req['min_ae_m2']:.6g} m^2.",
                value_m2=ae,
                limit_m2=req["min_ae_m2"],
            )
        else:
            detail = f"Ae={ae:.6g} m^2 < min_ae_m2={req['min_ae_m2']:.6g} m^2."
            checks["min_ae"] = _check(CHECK_FAIL, detail, value_m2=ae, limit_m2=req["min_ae_m2"])
            reasons.append(f"min_ae: {detail}")
    else:
        checks["min_ae"] = _check(CHECK_NOT_APPLICABLE, "min_ae_m2 not supplied.")

    if req["max_volume_m3"] is not None:
        if ve <= req["max_volume_m3"] * (1.0 + 1e-12):
            checks["max_volume"] = _check(
                CHECK_PASS,
                f"Ve={ve:.6g} m^3 <= max_volume_m3={req['max_volume_m3']:.6g} m^3.",
                value_m3=ve,
                limit_m3=req["max_volume_m3"],
            )
        else:
            detail = f"Ve={ve:.6g} m^3 > max_volume_m3={req['max_volume_m3']:.6g} m^3."
            checks["max_volume"] = _check(CHECK_FAIL, detail, value_m3=ve, limit_m3=req["max_volume_m3"])
            reasons.append(f"max_volume: {detail}")
    else:
        checks["max_volume"] = _check(CHECK_NOT_APPLICABLE, "max_volume_m3 not supplied.")

    if req["max_height_m"] is not None:
        height = core.get("height_m")
        if height is None:
            detail = (
                "height_m is not available in the core record; cannot verify max_height_m "
                f"({req['max_height_m']:.6g} m) (UNVERIFIED data gap)."
            )
            checks["height"] = _check(
                CHECK_UNVERIFIED, detail, value_m=None, limit_m=req["max_height_m"]
            )
            reasons.append(f"height: {detail}")
            unverified_required.append("height")
        elif height <= req["max_height_m"] * (1.0 + 1e-12):
            checks["height"] = _check(
                CHECK_PASS,
                f"height_m={height:.6g} m <= max_height_m={req['max_height_m']:.6g} m.",
                value_m=height,
                limit_m=req["max_height_m"],
            )
        else:
            detail = f"height_m={height:.6g} m > max_height_m={req['max_height_m']:.6g} m."
            checks["height"] = _check(
                CHECK_FAIL, detail, value_m=height, limit_m=req["max_height_m"]
            )
            reasons.append(f"height: {detail}")
    else:
        checks["height"] = _check(CHECK_NOT_APPLICABLE, "max_height_m not supplied.")

    if req["max_footprint_m"] is not None:
        footprint_dim = core.get("footprint_max_dim_m")
        if footprint_dim is None:
            detail = (
                "footprint_max_dim_m is not available in the core record; cannot verify "
                f"max_footprint_m ({req['max_footprint_m']:.6g} m) (UNVERIFIED data gap)."
            )
            checks["footprint_max_dim"] = _check(
                CHECK_UNVERIFIED, detail, value_m=None, limit_m=req["max_footprint_m"]
            )
            reasons.append(f"footprint_max_dim: {detail}")
            unverified_required.append("footprint_max_dim")
        elif footprint_dim <= req["max_footprint_m"] * (1.0 + 1e-12):
            checks["footprint_max_dim"] = _check(
                CHECK_PASS,
                f"footprint_max_dim_m={footprint_dim:.6g} m <= "
                f"max_footprint_m={req['max_footprint_m']:.6g} m.",
                value_m=footprint_dim,
                limit_m=req["max_footprint_m"],
            )
        else:
            detail = (
                f"footprint_max_dim_m={footprint_dim:.6g} m > "
                f"max_footprint_m={req['max_footprint_m']:.6g} m."
            )
            checks["footprint_max_dim"] = _check(
                CHECK_FAIL, detail, value_m=footprint_dim, limit_m=req["max_footprint_m"]
            )
            reasons.append(f"footprint_max_dim: {detail}")
    else:
        checks["footprint_max_dim"] = _check(
            CHECK_NOT_APPLICABLE, "max_footprint_m not supplied."
        )

    if req["max_footprint_area_m2"] is not None:
        footprint = core.get("footprint_m2")
        if footprint is None:
            detail = (
                "footprint_m2 is not available in the core record; cannot verify "
                f"max_footprint_area_m2 ({req['max_footprint_area_m2']:.6g} m^2) "
                "(UNVERIFIED data gap)."
            )
            checks["footprint_area"] = _check(
                CHECK_UNVERIFIED, detail, value_m2=None, limit_m2=req["max_footprint_area_m2"]
            )
            reasons.append(f"footprint_area: {detail}")
            unverified_required.append("footprint_area")
        elif footprint <= req["max_footprint_area_m2"] * (1.0 + 1e-12):
            checks["footprint_area"] = _check(
                CHECK_PASS,
                f"footprint_m2={footprint:.6g} m^2 <= "
                f"max_footprint_area_m2={req['max_footprint_area_m2']:.6g} m^2.",
                value_m2=footprint,
                limit_m2=req["max_footprint_area_m2"],
            )
        else:
            detail = (
                f"footprint_m2={footprint:.6g} m^2 > "
                f"max_footprint_area_m2={req['max_footprint_area_m2']:.6g} m^2."
            )
            checks["footprint_area"] = _check(
                CHECK_FAIL, detail, value_m2=footprint, limit_m2=req["max_footprint_area_m2"]
            )
            reasons.append(f"footprint_area: {detail}")
    else:
        checks["footprint_area"] = _check(
            CHECK_NOT_APPLICABLE, "max_footprint_area_m2 not supplied."
        )

    # --- core loss via strict material_loss --------------------------------
    loss_temp = req["operating_temp_c"]
    loss_temp_source: str | None = "user_supplied_operating_temp_c" if loss_temp is not None else None
    if loss_temp is None and req["max_temp_c"] is not None:
        loss_temp = req["max_temp_c"]
        loss_temp_source = "max_temp_c_assumed_operating_temperature"
        assumptions_list.append(
            "operating_temp_c not supplied: core loss evaluated at max_temp_c as the assumed "
            "operating temperature (screening assumption; not a self-consistent thermal-electrical "
            "solution)."
        )
    elif loss_temp is None and req["ambient_c"] is not None:
        loss_temp = req["ambient_c"]
        loss_temp_source = "ambient_c_assumed_operating_temperature"
        assumptions_list.append(
            "operating_temp_c and max_temp_c not supplied: core loss evaluated at ambient_c as "
            "the assumed operating temperature (screening assumption)."
        )

    if loss_temp is None:
        loss_result: dict[str, Any] = {
            "status": "UNVERIFIED",
            "material": core["material"],
            "frequency_hz": f,
            "b_t": b_peak,
            "temperature_c": None,
            "volume_m3": ve,
            "pv_w_m3": None,
            "core_loss_w": None,
            "record_id": None,
            "extrapolation": False,
            "unverified_reasons": [
                "no operating_temp_c / max_temp_c / ambient_c supplied; no default temperature "
                "is assumed"
            ],
            "warnings": [],
            "data_status": MATERIAL_DATA_STATUS,
            "usage": "research_reference_only_not_released",
            "hardware": HARDWARE_STATUS,
        }
    else:
        loss_result = material_loss(core["material"], f, b_peak, loss_temp, volume_m3=ve)
    core_loss_value: float | None = (
        loss_result.get("core_loss_w") if loss_result.get("status") == "EVALUATED" else None
    )
    if core_loss_value is not None:
        warnings_list.append(
            f"Core loss uses vendor-published Steinmetz reference-fit record "
            f"{loss_result.get('record_id')!r} at {loss_temp:g} C; see material_loss.provenance "
            "and material_loss.warnings (not a guaranteed limit)."
        )

    if req["max_core_loss_w"] is not None:
        if core_loss_value is not None:
            if core_loss_value <= req["max_core_loss_w"] * (1.0 + 1e-12):
                checks["core_loss_limit"] = _check(
                    CHECK_PASS,
                    f"core_loss_w={core_loss_value:.6g} W <= max_core_loss_w="
                    f"{req['max_core_loss_w']:.6g} W.",
                    value_w=core_loss_value,
                    limit_w=req["max_core_loss_w"],
                )
            else:
                detail = (
                    f"core_loss_w={core_loss_value:.6g} W > max_core_loss_w="
                    f"{req['max_core_loss_w']:.6g} W."
                )
                checks["core_loss_limit"] = _check(
                    CHECK_FAIL, detail, value_w=core_loss_value, limit_w=req["max_core_loss_w"]
                )
                reasons.append(f"core_loss_limit: {detail}")
        else:
            first_reason = "; ".join(loss_result.get("unverified_reasons", [])[:2]) or "unknown"
            detail = (
                f"core loss is UNVERIFIED ({first_reason}); cannot verify max_core_loss_w="
                f"{req['max_core_loss_w']:.6g} W."
            )
            checks["core_loss_limit"] = _check(
                CHECK_UNVERIFIED, detail, value_w=None, limit_w=req["max_core_loss_w"]
            )
            unverified_required.append("core_loss_limit")
            warnings_list.append(detail)
    else:
        checks["core_loss_limit"] = _check(CHECK_NOT_APPLICABLE, "max_core_loss_w not supplied.")

    # --- lumped core-loss-only temperature rise ----------------------------
    ambient = req["ambient_c"]
    max_temp = req["max_temp_c"]
    thermal: dict[str, Any] = {
        "status": "NOT_EVALUATED",
        "ambient_c": ambient,
        "max_temp_c": max_temp,
        "core_loss_w": core_loss_value,
        "thermal_resistance_k_per_w": None,
        "thermal_resistance_source": None,
        "temperature_rise_k": None,
        "estimated_temperature_c": None,
        "includes_copper_loss": False,
        "assumptions": [],
        "warnings": [],
    }
    if core_loss_value is None:
        unverified_required.append("material_loss")
    if ambient is None:
        checks["temperature_rise"] = _check(
            CHECK_NOT_APPLICABLE,
            "ambient_c not supplied: temperature rise cannot be referenced to an ambient temperature.",
        )
        thermal["status"] = "NOT_APPLICABLE_NO_AMBIENT"
        if max_temp is not None:
            unverified_required.append("temperature_rise")
    elif core_loss_value is None:
        first_reason = "; ".join(loss_result.get("unverified_reasons", [])[:2]) or "unknown"
        detail = (
            f"core loss is UNVERIFIED ({first_reason}); temperature rise cannot be estimated."
        )
        checks["temperature_rise"] = _check(
            CHECK_UNVERIFIED, detail, estimated_temperature_c=None, temperature_rise_k=None
        )
        thermal["status"] = "UNVERIFIED_NO_CORE_LOSS"
        thermal["warnings"].append(detail)
        warnings_list.append("temperature_rise UNVERIFIED: " + detail)
        if max_temp is not None:
            unverified_required.append("temperature_rise")
    else:
        r_th: float | None = None
        r_source: str | None = None
        if req["thermal_resistance_k_per_w"] is not None:
            r_th = req["thermal_resistance_k_per_w"]
            r_source = "user_supplied_thermal_resistance_k_per_w"
        else:
            surface_area = core.get("surface_area_m2")
            if surface_area is not None:
                if req["h_w_m2k"] is not None:
                    h_used = req["h_w_m2k"]
                    thermal["assumptions"].append(
                        f"user-supplied h_w_m2k={h_used:g} W/(m^2*K) applied over "
                        f"surface_area_m2={surface_area:.6g} m^2 (isothermal lumped assumption)."
                    )
                else:
                    h_used = DEFAULT_H_W_M2K
                    thermal["assumptions"].append(
                        f"h_w_m2k not supplied: teaching-screening default {DEFAULT_H_W_M2K:g} "
                        "W/(m^2*K) assumed for lumped convection/radiation (NOT a measured cooling "
                        "condition; UNVERIFIED assumption)."
                    )
                r_th = 1.0 / (h_used * surface_area)
                r_source = "lumped_surface_convection_assumption"
                thermal["assumptions"].append(
                    f"surface_area_m2={surface_area:.6g} m^2 is taken from the core record; see its "
                    "assumptions/warnings (it may be a bounding-box estimate)."
                )
        if r_th is None:
            detail = (
                "no thermal_resistance_k_per_w and no surface_area_m2 are available: "
                "temperature rise is UNVERIFIED."
            )
            checks["temperature_rise"] = _check(CHECK_UNVERIFIED, detail)
            thermal["status"] = "UNVERIFIED_NO_THERMAL_PATH"
            thermal["warnings"].append(detail)
            warnings_list.append("temperature_rise UNVERIFIED: " + detail)
            if max_temp is not None:
                unverified_required.append("temperature_rise")
        else:
            rise_k = core_loss_value * r_th
            estimated_c = ambient + rise_k
            thermal.update(
                {
                    "status": "ESTIMATED_CORE_LOSS_ONLY",
                    "thermal_resistance_k_per_w": r_th,
                    "thermal_resistance_source": r_source,
                    "temperature_rise_k": rise_k,
                    "estimated_temperature_c": estimated_c,
                }
            )
            if max_temp is not None:
                if estimated_c <= max_temp * (1.0 + 1e-12):
                    checks["temperature_rise"] = _check(
                        CHECK_PASS,
                        f"estimated temperature {estimated_c:.6g} C (ambient {ambient:.6g} C + "
                        f"core-loss-only rise {rise_k:.6g} K) <= max_temp_c={max_temp:.6g} C.",
                        estimated_temperature_c=estimated_c,
                        temperature_rise_k=rise_k,
                        thermal_resistance_k_per_w=r_th,
                    )
                else:
                    detail = (
                        f"estimated temperature {estimated_c:.6g} C (ambient {ambient:.6g} C + "
                        f"core-loss-only rise {rise_k:.6g} K) > max_temp_c={max_temp:.6g} C."
                    )
                    checks["temperature_rise"] = _check(
                        CHECK_FAIL,
                        detail,
                        estimated_temperature_c=estimated_c,
                        temperature_rise_k=rise_k,
                        thermal_resistance_k_per_w=r_th,
                    )
                    reasons.append(f"temperature_rise: {detail}")
            else:
                checks["temperature_rise"] = _check(
                    CHECK_NOT_APPLICABLE,
                    f"estimated temperature {estimated_c:.6g} C reported but max_temp_c not "
                    "supplied; limit check not applicable.",
                    estimated_temperature_c=estimated_c,
                    temperature_rise_k=rise_k,
                    thermal_resistance_k_per_w=r_th,
                )

    unverified_unique = list(dict.fromkeys(unverified_required))
    feasible = len(reasons) == 0
    checks_complete = feasible and not unverified_unique
    if not feasible:
        candidate_status = "REJECTED"
    elif checks_complete:
        candidate_status = "FEASIBLE_ALL_CHECKS_EVALUATED"
    else:
        candidate_status = "FEASIBLE_WITH_UNVERIFIED_CHECKS"

    metrics: dict[str, Any] = {
        "primary_turns": np_used,
        "primary_turns_source": np_source,
        "primary_turns_continuous_minimum": np_continuous,
        "secondary_turns": ns_used,
        "secondary_turns_ideal": ns_ideal,
        "b_peak_t": b_peak,
        "bmax_t": bmax,
        "primary_rms_current_a": i_in,
        "secondary_rms_current_a": i_out,
        "current_density_a_m2": current_density,
        "required_copper_area_m2": a_cu_req,
        "window_utilization": window_utilization,
        "window_fill_ratio": fill_ratio if math.isfinite(fill_ratio) else None,
        "fill_factor": ku,
        "efficiency_assumed": eta,
        "area_product_required_m4": ap_required,
        "area_product_ratio": ap_ratio if math.isfinite(ap_ratio) else None,
        "area_product_power_limit_w": area_product_power_limit_w,
        "core_loss_w": core_loss_value,
        "core_loss_status": loss_result.get("status"),
        "core_loss_record_id": loss_result.get("record_id"),
        "core_loss_temperature_c": loss_result.get("temperature_c"),
        "core_loss_temperature_source": loss_temp_source if loss_temp is not None else None,
        "estimated_temperature_c": thermal.get("estimated_temperature_c"),
        "temperature_rise_k": thermal.get("temperature_rise_k"),
    }

    geometry = {
        "ae_m2": ae,
        "aw_m2": aw,
        "ve_m3": ve,
        "le_m": le,
        "area_product_m4": ap,
        "height_m": core.get("height_m"),
        "width_m": core.get("width_m"),
        "depth_m": core.get("depth_m"),
        "footprint_m2": core.get("footprint_m2"),
        "footprint_max_dim_m": core.get("footprint_max_dim_m"),
        "surface_area_m2": core.get("surface_area_m2"),
        "gap_m": core.get("gap_m"),
    }

    return {
        "core_id": core["core_id"],
        "name": core["name"],
        "shape": core["shape"],
        "material": core["material"],
        "data_status": core["data_status"],
        "verification_status": core["verification_status"],
        "source": core["source"],
        "geometry": geometry,
        "feasible": feasible,
        "feasible_checks_complete": checks_complete,
        "status": candidate_status,
        "rank": None,
        "score": None,
        "score_breakdown": None,
        "checks": checks,
        "rejection_reasons": reasons,
        "unverified_checks": unverified_unique if feasible else [],
        "warnings": warnings_list + list(core.get("warnings", [])),
        "assumptions": assumptions_list,
        "metrics": metrics,
        "material_loss": loss_result,
        "thermal": thermal,
    }


def select_cores(
    requirements: dict[str, Any],
    materials: list[str] | None = None,
    *,
    cores: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Screen and rank core/material candidates against electrical requirements.

    ``requirements`` must supply ``output_power_w``, ``frequency_hz``,
    ``input_voltage_v``, ``output_voltage_v`` and ``bmax_t``.  Optional keys
    are ``primary_turns``, ``current_density_a_mm2``, ``fill_factor``,
    ``efficiency``, ``ambient_c``, ``max_temp_c``, ``operating_temp_c``,
    ``max_height_m``, ``max_footprint_m``, ``max_footprint_area_m2``,
    ``min_ae_m2``, ``max_volume_m3``, ``max_core_loss_w``, ``h_w_m2k`` and
    ``thermal_resistance_k_per_w``.  Unsupplied values become explicit,
    flagged teaching-screening assumptions (never implied standards).

    Hard geometry/electrical violations set ``feasible=False`` with
    ``rejection_reasons``.  A constraint that cannot be evaluated because the
    material record lacks declared domain or the geometry lacks data is marked
    ``UNVERIFIED``; a candidate with no known violation but unverified checks
    keeps ``feasible=True``, ``feasible_checks_complete=False`` and status
    ``FEASIBLE_WITH_UNVERIFIED_CHECKS``.  It is never presented as verified.
    """
    req, assumptions, unverified, defaults, unknown_keys = _normalize_requirements(requirements)

    if cores is None:
        all_cores = load_cores()
    else:
        if not isinstance(cores, (list, tuple)):
            raise ValueError(f"cores must be a list of core records or None, got {cores!r}")
        all_cores = []
        seen_core_ids: set[str] = set()
        for index, raw in enumerate(cores):
            record = _validate_core_record(raw, loc=f"cores[{index}]")
            if record["core_id"] in seen_core_ids:
                raise ValueError(f"cores[{index}]: duplicate core_id {record['core_id']!r}")
            seen_core_ids.add(record["core_id"])
            all_cores.append(record)

    warnings_top: list[str] = []
    if unknown_keys:
        warnings_top.append(
            f"unknown requirement key(s) ignored: {unknown_keys}; supported keys: "
            f"{sorted(_KNOWN_REQUIREMENT_KEYS)}"
        )
    if defaults:
        warnings_top.append(
            "defaults applied as flagged teaching-screening assumptions (not standards): "
            + ", ".join(f"{k}={v:g}" for k, v in sorted(defaults.items()))
        )
    warnings_top.append(
        "No manufacturer core geometry is bundled; bundled cores are TEACHING_EXAMPLE_ASSUMPTION "
        "(UNVERIFIED_EXAMPLE). Import real datasheet geometry with make_core_record()."
    )
    warnings_top.append(
        "Cooling is not specified by this module: thermal screening uses core loss only over an "
        "assumed isothermal surface with h=10 W/(m^2*K) (or the supplied h_w_m2k / "
        "thermal_resistance_k_per_w); copper loss is excluded and results are UNVERIFIED for "
        "thermal design."
    )

    known_materials = sorted({r["material"] for r in _load_records()})
    known_cf = {m.casefold() for m in known_materials}
    if materials is None:
        selected_cores = list(all_cores)
        material_filter: dict[str, Any] = {
            "requested": None,
            "unknown_names": [],
            "matched_core_count": len(selected_cores),
        }
    else:
        if isinstance(materials, str) or not isinstance(materials, (list, tuple, set, frozenset)):
            raise ValueError(
                f"materials must be a list of material names or None, got {materials!r}"
            )
        requested: list[str] = []
        for item in materials:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"materials entries must be non-empty strings, got {item!r}")
            requested.append(item.strip())
        requested_cf = {m.casefold() for m in requested}
        unknown_names = sorted({m for m in requested if m.casefold() not in known_cf})
        selected_cores = [c for c in all_cores if c["material"].casefold() in requested_cf]
        material_filter = {
            "requested": requested,
            "unknown_names": unknown_names,
            "matched_core_count": len(selected_cores),
        }
        if unknown_names:
            warnings_top.append(
                f"materials filter contains name(s) not in the v013 Steinmetz dataset: "
                f"{unknown_names}; available dataset materials: {known_materials}."
            )

    candidates = [_evaluate_candidate(core, req) for core in selected_cores]
    feasible = [c for c in candidates if c["feasible"]]

    if feasible:
        ve_min = min(c["geometry"]["ve_m3"] for c in feasible)
        for candidate in feasible:
            geometry = candidate["geometry"]
            metrics = candidate["metrics"]
            compactness = _clamp01(ve_min / geometry["ve_m3"])
            flux_margin = _clamp01(
                (metrics["bmax_t"] - metrics["b_peak_t"]) / metrics["bmax_t"]
            )
            fill_ratio = metrics["window_fill_ratio"]
            ap_ratio = metrics["area_product_ratio"]
            window_quality = (
                _clamp01(1.0 - abs(fill_ratio - 0.7) / 0.7) if fill_ratio is not None else 0.0
            )
            ap_quality = (
                _clamp01(1.0 - abs(ap_ratio - 0.7) / 0.7) if ap_ratio is not None else 0.0
            )
            thermal = candidate["thermal"]
            if (
                thermal.get("estimated_temperature_c") is not None
                and req["max_temp_c"] is not None
                and req["ambient_c"] is not None
                and req["max_temp_c"] > req["ambient_c"]
            ):
                thermal_quality = _clamp01(
                    (req["max_temp_c"] - thermal["estimated_temperature_c"])
                    / (req["max_temp_c"] - req["ambient_c"])
                )
                thermal_basis = "estimated_core_loss_only_temperature_headroom"
            else:
                thermal_quality = 0.0
                thermal_basis = "not_available_unverified_or_not_applicable_zero_points"
            weighted = (
                SELECTION_WEIGHTS["compactness"] * compactness
                + SELECTION_WEIGHTS["flux_margin"] * flux_margin
                + SELECTION_WEIGHTS["window_quality"] * window_quality
                + SELECTION_WEIGHTS["area_product_quality"] * ap_quality
                + SELECTION_WEIGHTS["thermal_quality"] * thermal_quality
            )
            score = round(100.0 * weighted, 6)
            candidate["score"] = score
            candidate["score_breakdown"] = {
                "formula": (
                    "100*(0.30*compactness + 0.20*flux_margin + 0.20*window_quality + "
                    "0.15*area_product_quality + 0.15*thermal_quality)"
                ),
                "weights": dict(SELECTION_WEIGHTS),
                "compactness": {
                    "value": compactness,
                    "definition": "min_ve_m3_among_feasible / ve_m3",
                    "min_ve_m3": ve_min,
                },
                "flux_margin": {
                    "value": flux_margin,
                    "definition": "(bmax_t - b_peak_t) / bmax_t",
                },
                "window_quality": {
                    "value": window_quality,
                    "definition": "clamp(1 - |window_fill_ratio - 0.7| / 0.7, 0, 1)",
                },
                "area_product_quality": {
                    "value": ap_quality,
                    "definition": "clamp(1 - |area_product_ratio - 0.7| / 0.7, 0, 1)",
                },
                "thermal_quality": {
                    "value": thermal_quality,
                    "definition": (
                        "clamp((max_temp_c - estimated_temperature_c) / (max_temp_c - ambient_c), 0, 1)"
                    ),
                    "basis": thermal_basis,
                },
                "weighted_total": score,
            }

        ranked = sorted(
            feasible,
            key=lambda c: (-c["score"], c["geometry"]["ve_m3"], c["core_id"]),
        )
        for index, candidate in enumerate(ranked, start=1):
            candidate["rank"] = index
        rejected = sorted(
            (c for c in candidates if not c["feasible"]), key=lambda c: c["core_id"]
        )
        ordered = ranked + rejected
    else:
        ranked = []
        ordered = sorted(candidates, key=lambda c: c["core_id"])

    all_complete = bool(feasible) and all(c["feasible_checks_complete"] for c in feasible)
    if not feasible:
        status = "NO_FEASIBLE_CORE"
    elif all_complete:
        status = "FEASIBLE_SCREENING_ONLY"
    else:
        status = "FEASIBLE_WITH_UNVERIFIED_CHECKS"

    top_rejection_reasons: list[str] = []
    if not feasible:
        if not ordered:
            top_rejection_reasons.append(
                "no core candidates available (empty core library or material filter matched nothing)"
            )
        else:
            for candidate in ordered:
                if candidate["rejection_reasons"]:
                    top_rejection_reasons.append(
                        f"{candidate['core_id']}: " + "; ".join(candidate["rejection_reasons"])
                    )
                else:
                    top_rejection_reasons.append(
                        f"{candidate['core_id']}: rejected without a recorded reason"
                    )

    unverified_candidates = [
        c["core_id"] for c in feasible if c["unverified_checks"]
    ]
    if unverified_candidates:
        warnings_top.append(
            f"{len(unverified_candidates)} feasible candidate(s) have UNVERIFIED checks and are "
            f"not fully screened: {unverified_candidates}."
        )

    normalized_requirements = dict(req)
    normalized_requirements["defaults_applied"] = dict(defaults)

    return {
        "status": status,
        "feasible": bool(feasible),
        "hardware": HARDWARE_STATUS,
        "best": ranked[0] if ranked else None,
        "ranked": ranked,
        "candidates": ordered,
        "candidate_count": len(ordered),
        "feasible_count": len(feasible),
        "feasible_all_checks_evaluated_count": sum(
            1 for c in feasible if c["feasible_checks_complete"]
        ),
        "rejected_count": len(ordered) - len(feasible),
        "top_rejection_reasons": top_rejection_reasons,
        "requirements": normalized_requirements,
        "material_filter": material_filter,
        "available_materials": known_materials,
        "assumptions": assumptions,
        "unverified": unverified,
        "warnings": warnings_top,
        "limits": list(_SELECTION_LIMITS),
        "data_basis": {
            "geometry": "TEACHING_EXAMPLE_ASSUMPTION (bundled) or USER_IMPORTED_GEOMETRY (caller supplied); no manufacturer geometry bundled",
            "materials": "VENDOR_PUBLISHED_FIT_REFERENCE from datasets/core_loss/steinmetz_parameters_v013.jsonl via core_materials",
            "material_loss": "strict core_materials.steinmetz_loss_density; undeclared domains yield UNVERIFIED",
            "thermal": "lumped core-loss-only estimate with assumed cooling; copper loss excluded",
        },
    }
