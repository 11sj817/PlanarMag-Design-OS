#!/usr/bin/env python
"""Independent read-only validator for compact Maxwell 3D eddy-current results.

Scope
-----
Reads ``artifacts/maxwell_v012/*.json`` (or ``--input-dir``), never modifies any
input file, and writes a compact validation summary to
``artifacts/validation/maxwell_validation_summary.json`` (override with
``--output``).  Exit codes: ``0`` = VERIFIED, ``1`` = FAILED, ``2`` = UNVERIFIED.

Per file the validator checks:
  * required fields: model geometry, material, frequency list, loss or R_ac,
    solve status/evidence, timestamp, raw-file cleanup record;
  * finite positive numbers (frequency, R_ac/loss, optional R_dc/current);
  * objective solved evidence (solved/converged status, explicit executed flag,
    convergence/passes evidence, non-empty report quantities, >= 2 frequency
    points, declared count consistency) instead of trusting a self-reported
    ``verified_live``/``status`` field;
  * arithmetic sanity: R_ac must not decrease with frequency, R_ac must not be
    below DC resistance, reported solid loss must agree with I_rms^2 * R_ac
    when both are provided;
  * DC / low-frequency resistance against ``R_dc = rho * length / (width * thickness)``
    (default threshold 5 %);
  * 1-D slab analytic comparison (default threshold 15 % relative error,
    independent of the run-time post-check's 20 % band).

Accepted input schemas (flexible key aliases, case-insensitive): the compact
record emitted by ``planarmag.solvers.maxwell.live_benchmark`` (model.conductors
size_mm, model.sigma_s_per_m, model.matching_reference, postchecks,
solve.analyze_returned/is_solved, mesh_and_convergence.adaptive_passes,
report_quantities_available, results[*].r_ac_total_ohm / r_ac_per_foil_ohm /
raw_solid_loss_w, amplitude_convention "peak"/"rms", raw_cleanup,
solve.finished_at_utc) as well as simpler ad-hoc result JSON using
``geometry``/``material``/``frequencies_hz``/``results``/``status``/
``timestamp_utc``/``raw_file_cleanup``.  Live-benchmark records with status
``UNVERIFIED_LIVE`` (or failing recorded postchecks) are not promoted to
VERIFIED.  Auxiliary non-result JSON files in the directory (session cleanup
manifests, exploratory derived probes) are listed as UNVERIFIED with their
artifact role and never fabricate an analytic comparison; an auxiliary file
falsely claiming VERIFIED is FAILED.

1-D slab analytic reference (sinusoidal steady state, linear material)
----------------------------------------------------------------------
``delta = sqrt(rho / (pi * f * mu0 * mu_r))``; ``Delta = thickness / delta``.

  * one-sided field (Dowell m = 1; H = 0 at back face, H = K at front face)::

        F_R = Re[z coth(z)] = Delta (sinh 2Delta + sin 2Delta) / (cosh 2Delta - cos 2Delta)
        z = (1 + j) Delta ; high-frequency limit -> Delta

  * isolated plate with symmetric fields on both faces (H = +/- K/2)::

        F_R = Re[(z/2) coth(z/2)] ; high-frequency limit -> Delta / 2

    with ``R_ac = F_R * R_dc``.  Both forms use the same complex function
    ``slab_factor(arg) = Re[(1+j) arg coth((1+j) arg)]`` with ``arg = Delta``
    (one-sided) or ``arg = Delta / 2`` (two-sided).

The boundary convention is taken from JSON metadata (``boundary_condition``,
``field_symmetry``, ``slab_convention``, ``geometry_type``, ...).  If the JSON
does not record a convention, both references are computed and reported in
``comparison`` and the slab check is marked UNVERIFIED -- it is never reported
as FAILED merely for a missing convention, and no reference is fabricated.

For ``maxwell_3d_two_foils.json`` frequency trends are mandatory checks; the
slab analytic comparison and the structural (spacing/gap cases) trend are only
evaluated when the JSON unambiguously defines the reported quantity scope and
the boundary condition, otherwise they are marked UNVERIFIED.

This validator proves only software/data consistency of the supplied JSON
artifacts; physical hardware remains NOT_RELEASED.
"""

from __future__ import annotations

import argparse
import cmath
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
DEFAULT_INPUT_DIR = ROOT / "artifacts" / "maxwell_v012"
DEFAULT_OUTPUT = ROOT / "artifacts" / "validation" / "maxwell_validation_summary.json"
SCHEMA_VERSION = "maxwell_validation_summary_v1"
HARDWARE_RELEASE_STATUS = "NOT_RELEASED"

MU_0_H_PER_M = 4.0e-7 * math.pi
COPPER_RHO_20_OHM_M = 1.724e-8
COPPER_ALPHA_20_PER_K = 3.93e-3
REFERENCE_TEMP_C = 20.0

DEFAULT_DC_REL_TOL = 0.05
DEFAULT_SLAB_REL_TOL = 0.15
DEFAULT_LOSS_CONSISTENCY_TOL = 0.02
DEFAULT_MONOTONIC_TOL = 0.005
DEFAULT_STRUCTURE_TOL = 0.02
R_AC_FLOOR_TOL = 0.02
LOW_FREQ_DELTA_LIMIT = 0.5
MAX_DIMENSION_M = 10.0
MIN_CONDUCTOR_RHO = 1e-10
MAX_CONDUCTOR_RHO = 1e-4

_SKIP_EVIDENCE_TOKENS = {
    "cleanup",
    "raw_file",
    "raw_files",
    "raw_file_cleanup",
    "raw_files_cleanup",
    "hardware",
    "release",
    "reference",
    "analytic",
    "analytical",
    "validation",
    "comparison",
    "expected",
}
_SKIP_RESULT_TOKENS = {
    "reference",
    "analytic",
    "analytical",
    "expected",
    "validation",
    "comparison",
    "threshold",
    "thresholds",
    "cleanup",
    "raw_file",
    "raw_files",
}

_MISSING = object()


# ---------------------------------------------------------------------------
# Small generic helpers
# ---------------------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    return _is_number(value) and math.isfinite(float(value))


def _round_sig(value: Any, digits: int = 6) -> Any:
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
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


def _norm_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key).strip().lower()).strip("_")


def _nkeys(keys: Any) -> set[str]:
    return {_norm_key(k) for k in keys}


def _iter_entries(node: Any, path: tuple[str, ...] = (), depth: int = 0, max_depth: int = 12):
    """Yield ``(path, normalized_key, value, parent)`` for every dict entry."""
    if depth > max_depth:
        return
    if isinstance(node, dict):
        for key, value in node.items():
            nk = _norm_key(key)
            npath = path + (nk,)
            yield npath, nk, value, node
            if isinstance(value, (dict, list)):
                yield from _iter_entries(value, npath, depth + 1, max_depth)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            npath = path + (f"#{index}",)
            if isinstance(value, (dict, list)):
                yield from _iter_entries(value, npath, depth + 1, max_depth)


def _path_has(path: tuple[str, ...], tokens: set[str]) -> bool:
    return any(any(tok in component for tok in tokens) for component in path)


def _path_str(path: tuple[str, ...]) -> str:
    return "/".join(path)


def _compact_for_observation(value: Any, max_list: int = 4) -> Any:
    if isinstance(value, dict):
        # Keep all keys: checks such as solve_evidence must expose every evidence field.
        return {str(key): _compact_for_observation(item, max_list) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        items = [_compact_for_observation(v, max_list) for v in list(value)[:max_list]]
        if len(value) > max_list:
            items.append(f"... {len(value) - max_list} more")
        return items
    if isinstance(value, float):
        return _round_sig(value)
    return value


def _nonempty(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict)):
        return len(value) > 0
    return True


# ---------------------------------------------------------------------------
# 1-D slab analytic reference
# ---------------------------------------------------------------------------


def copper_resistivity_ohm_m(temp_c: float = REFERENCE_TEMP_C) -> float:
    """Linear annealed-copper resistivity model used only when no numeric material property exists."""
    return COPPER_RHO_20_OHM_M * (1.0 + COPPER_ALPHA_20_PER_K * (temp_c - REFERENCE_TEMP_C))


def skin_depth_m(frequency_hz: float, rho_ohm_m: float, mu_r: float = 1.0) -> float:
    """Electromagnetic skin depth in metres; infinite at DC."""
    if frequency_hz == 0.0:
        return math.inf
    return math.sqrt(rho_ohm_m / (math.pi * frequency_hz * MU_0_H_PER_M * mu_r))


def slab_factor(delta_argument: float) -> float:
    """``Re[(1+j) * a * coth((1+j) * a)]`` for the slab argument ``a``.

    ``a = thickness / skin_depth`` gives the one-sided-field (Dowell m=1)
    factor; ``a = thickness / (2 * skin_depth)`` gives the symmetric
    two-sided-field factor.  At ``a = 0`` the DC limit 1 is returned.
    """
    if not _is_finite_number(delta_argument) or delta_argument < 0.0:
        raise ValueError(f"delta argument must be finite and >= 0, got {delta_argument!r}")
    a = float(delta_argument)
    if a == 0.0:
        return 1.0
    if a > 20.0:
        # coth(z) = 1 + O(exp(-2a)); Re[(1+j)a] = a.  Correction < 1e-16 relative.
        return a
    z = complex(a, a)
    return (z * (cmath.cosh(z) / cmath.sinh(z))).real


def slab_factor_one_sided(thickness_m: float, frequency_hz: float, rho_ohm_m: float, mu_r: float = 1.0) -> float:
    if frequency_hz <= 0.0:
        return 1.0
    return slab_factor(thickness_m / skin_depth_m(frequency_hz, rho_ohm_m, mu_r))


def slab_factor_two_sided(thickness_m: float, frequency_hz: float, rho_ohm_m: float, mu_r: float = 1.0) -> float:
    if frequency_hz <= 0.0:
        return 1.0
    return slab_factor(thickness_m / (2.0 * skin_depth_m(frequency_hz, rho_ohm_m, mu_r)))


def slab_factor_closed_form(thickness_m: float, frequency_hz: float, rho_ohm_m: float, convention: str, mu_r: float = 1.0) -> float:
    """Explicit hyperbolic closed form (used for clarity in reports and tests)."""
    if frequency_hz <= 0.0:
        return 1.0
    big_delta = thickness_m / skin_depth_m(frequency_hz, rho_ohm_m, mu_r)
    if convention == "one_sided":
        d = big_delta
    elif convention == "two_sided":
        d = big_delta / 2.0
    else:
        raise ValueError(f"unknown convention {convention!r}")
    if d > 20.0:
        return d
    x = 2.0 * d
    return d * (math.sinh(x) + math.sin(x)) / (math.cosh(x) - math.cos(x))


def analytic_dc_resistance_ohm(rho_ohm_m: float, length_m: float, width_m: float, thickness_m: float) -> float:
    return rho_ohm_m * length_m / (width_m * thickness_m)


# ---------------------------------------------------------------------------
# Geometry extraction
# ---------------------------------------------------------------------------

_GEOM_CONTAINER_KEYS = _nkeys(
    {
        "geometry",
        "model_geometry",
        "geom",
        "conductor_geometry",
        "foil_geometry",
        "block_geometry",
        "plate_geometry",
        "geometry_spec",
        "geometry_m",
        "dimensions",
        "conductor",
        "foil",
        "block",
        "plate",
    }
)
_GEOM_SKIP_TOKENS = {
    "reference",
    "analytic",
    "analytical",
    "expected",
    "validation",
    "comparison",
    "summary",
    "threshold",
    "cleanup",
    "material",
    "report",
    "solver",
}
_DIM_BASE_MAP = {
    "thickness": "thickness",
    "foil_thickness": "thickness",
    "copper_thickness": "thickness",
    "conductor_thickness": "thickness",
    "block_thickness": "thickness",
    "slab_thickness": "thickness",
    "sheet_thickness": "thickness",
    "plate_thickness": "thickness",
    "layer_thickness": "thickness",
    "metal_thickness": "thickness",
    "trace_thickness": "thickness",
    "width": "width",
    "foil_width": "width",
    "block_width": "width",
    "conductor_width": "width",
    "strip_width": "width",
    "plate_width": "width",
    "copper_width": "width",
    "trace_width": "width",
    "length": "length",
    "foil_length": "length",
    "block_length": "length",
    "conductor_length": "length",
    "bar_length": "length",
    "plate_length": "length",
    "current_length": "length",
    "copper_length": "length",
    "gap": "gap",
    "gap_between_foils": "gap",
    "foil_gap": "gap",
    "foil_spacing": "gap",
    "spacing": "gap",
    "separation": "gap",
    "pitch": "gap",
    "air_gap": "gap",
    "isolated_gap": "gap",
    "distance": "gap",
    "distance_between_foils": "gap",
    "center_to_center": "gap",
    "ctc": "gap",
}
_SIZE_LIST_BASES = {
    "size",
    "sizes",
    "dims",
    "dimensions",
    "box_size",
    "box_sizes",
    "conductor_size",
    "conductor_sizes",
    "foil_size",
    "foil_sizes",
    "block_size",
    "block_sizes",
    "size_xyz",
    "dimensions_xyz",
}
_UNIT_SCALES = {
    "m": 1.0,
    "mm": 1e-3,
    "um": 1e-6,
    "micron": 1e-6,
    "microns": 1e-6,
    "cm": 1e-2,
    "nm": 1e-9,
}
_UNIT_HINT_KEYS = _nkeys({"unit", "units", "length_unit", "length_units", "dimension_unit", "dimension_units", "geometry_unit", "geometry_units"})


def _split_unit_suffix(nk: str) -> tuple[str, str | None, float | None]:
    for suffix in ("micron", "microns", "mm", "um", "cm", "nm", "m"):
        tail = "_" + suffix
        if nk.endswith(tail):
            return nk[: -len(tail)], suffix, _UNIT_SCALES[suffix]
    return nk, None, None


def _unit_hint_scale(parent: dict[str, Any] | None) -> tuple[float | None, str | None]:
    if not isinstance(parent, dict):
        return None, None
    for key, value in parent.items():
        if _norm_key(key) in _UNIT_HINT_KEYS and isinstance(value, str):
            hint = value.strip().lower()
            if hint in _UNIT_SCALES:
                return _UNIT_SCALES[hint], hint
            if hint in {"meter", "meters", "metre", "metres"}:
                return 1.0, hint
            if hint in {"millimeter", "millimeters", "millimetre", "millimetres"}:
                return 1e-3, hint
            if hint in {"micrometer", "micrometers", "micrometre", "micrometres"}:
                return 1e-6, hint
    return None, None


_SIZE_ORDER_KEYS = _nkeys(
    {"size_order", "sizes_order", "size_mm_order", "dimension_order", "dimensions_order", "axis_order", "size_convention", "dimension_convention", "dims_order", "size_axis_order"}
)
_SIZE_DESC_KEYS = _nkeys({"description", "geometry_description", "model_description", "geometry_note", "geometry_notes", "dimension_note"})
_SIZE_WORD_ORDER = ("length", "width", "thickness")


def _infer_size_list_order(doc: Any) -> tuple[list[str] | None, str | None]:
    """Infer what a 3-element size list means from metadata recorded in the JSON itself.

    Accepted evidence, in priority order:
    1. an explicit order list/string (``size_order`` / ``dimension_order`` ...);
    2. a description that names length, width and thickness once each in order
       (e.g. "length X = current direction, width Y, thickness Z");
    3. conductors with current direction along x whose origins stack along z
       (two parallel foils), which fixes length=x, thickness=z, width=y.

    If none is recorded, ``(None, None)`` is returned and the size list stays
    unordered (no analytic geometry mapping is fabricated).
    """
    # 1. explicit size-order metadata
    for path, nk, value, _parent in _iter_entries(doc, max_depth=8):
        if _path_has(path[:-1], _SKIP_RESULT_TOKENS | _SKIP_EVIDENCE_TOKENS):
            continue
        if nk not in _SIZE_ORDER_KEYS:
            continue
        names: list[str] = []
        if isinstance(value, str):
            for word in re.findall(r"[a-zA-Z]+", value.lower()):
                if word in _SIZE_WORD_ORDER:
                    names.append(word)
                elif word == "height":
                    names.append("thickness")
        elif isinstance(value, (list, tuple)):
            for item in value:
                word = str(item).strip().lower()
                if word in _SIZE_WORD_ORDER:
                    names.append(word)
                elif word == "height":
                    names.append("thickness")
        if len(names) == 3 and set(names) == set(_SIZE_WORD_ORDER):
            return names, f"{_path_str(path)} (explicit size order metadata)"
    # 2. ordered dimension words in a recorded description
    for path, nk, value, _parent in _iter_entries(doc, max_depth=8):
        if _path_has(path[:-1], _SKIP_RESULT_TOKENS | _SKIP_EVIDENCE_TOKENS):
            continue
        if nk not in _SIZE_DESC_KEYS or not isinstance(value, str):
            continue
        words = re.findall(r"\b(length|width|thickness)\b", value.lower())
        if len(words) == 3 and set(words) == set(_SIZE_WORD_ORDER):
            return words, f"{_path_str(path)} (ordered dimension words in description)"
    # 3. conductor stacking heuristic (two parallel foils along z with current along x)
    conductors: list[dict[str, Any]] = []
    for _path, nk, value, parent in _iter_entries(doc, max_depth=8):
        if nk != "current_direction" or not isinstance(value, str):
            continue
        direction = value.strip().lower()
        if direction not in {"+x", "-x", "x"}:
            continue
        origin = None
        size = None
        for key, item in parent.items():
            k = _norm_key(key)
            if k in {"origin_mm", "origin"} and isinstance(item, (list, tuple)) and len(item) == 3 and all(_is_finite_number(v) for v in item):
                origin = [float(v) for v in item]
            elif k in {"size_mm", "size"} and isinstance(item, (list, tuple)) and len(item) == 3 and all(_is_finite_number(v) and float(v) > 0 for v in item):
                size = [float(v) for v in item]
        if origin is not None and size is not None:
            conductors.append({"origin": origin, "size": size})
    if len(conductors) >= 2:
        first_size = conductors[0]["size"]
        sizes_equal = all(all(math.isclose(c["size"][i], first_size[i], rel_tol=1e-12, abs_tol=0.0) for i in range(3)) for c in conductors)
        xs = {round(c["origin"][0], 12) for c in conductors}
        ys = {round(c["origin"][1], 12) for c in conductors}
        zs = {round(c["origin"][2], 12) for c in conductors}
        if sizes_equal and len(xs) == 1 and len(ys) == 1 and len(zs) >= 2:
            return ["length", "width", "thickness"], "inferred from current_direction along x and conductor origins stacked along z"
    return None, None


def extract_geometry(doc: Any) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    size_candidates: list[dict[str, Any]] = []
    issues: list[str] = []

    for path, nk, value, parent in _iter_entries(doc, max_depth=8):
        if _path_has(path[:-1], _GEOM_SKIP_TOKENS):
            continue
        base, unit_suffix, unit_scale = _split_unit_suffix(nk)
        if base not in _DIM_BASE_MAP and base not in _SIZE_LIST_BASES:
            continue
        # ignore keys that are obviously unrelated geometry-like names
        if any(tok in nk for tok in ("mesh", "padding", "skin_depth", "diameter", "radius", "margin", "offset", "region")):
            continue
        ancestors = path[:-1]
        list_case = next((a for a in ancestors if a.startswith("#")), None)
        if any(a in _GEOM_CONTAINER_KEYS or a in {"geometry", "geometries"} for a in ancestors if not a.startswith("#")):
            priority = 0
        elif len(path) == 1:
            priority = 1
        else:
            priority = 2
        if list_case is not None:
            priority += 10

        if base in _SIZE_LIST_BASES:
            if not isinstance(value, (list, tuple)) or not (2 <= len(value) <= 4):
                continue
            scale = unit_scale
            hint = None
            if scale is None:
                scale, hint = _unit_hint_scale(parent)
            assumed_si = False
            if scale is None:
                scale = 1.0
                assumed_si = True
            nums: list[float] = []
            valid = True
            for j, item in enumerate(value):
                if not _is_finite_number(item) or float(item) <= 0.0 or float(item) > MAX_DIMENSION_M / scale:
                    issues.append(f"{_path_str(path)}[{j}]={item!r} is not a positive finite dimension")
                    valid = False
                else:
                    nums.append(float(item) * scale)
            size_candidates.append(
                {
                    "path": _path_str(path),
                    "key": nk,
                    "raw": list(value),
                    "values_m": nums if valid else None,
                    "priority": priority,
                    "list_case": list_case,
                    "assumed_si": assumed_si,
                }
            )
            continue

        field = _DIM_BASE_MAP[base]
        entry = {
            "field": field,
            "path": _path_str(path),
            "key": nk,
            "raw": value,
            "priority": priority,
            "list_case": list_case,
            "value_m": None,
            "valid": False,
            "unit": unit_suffix,
            "assumed_si": False,
        }
        if not _is_number(value):
            issues.append(f"{_path_str(path)}={value!r} is not numeric")
            candidates.append(entry)
            continue
        scale = unit_scale
        if scale is None:
            scale, hint = _unit_hint_scale(parent)
            if scale is None:
                scale = 1.0
                entry["assumed_si"] = True
            else:
                entry["unit"] = hint
        fval = float(value)
        if not math.isfinite(fval):
            issues.append(f"{_path_str(path)}={value!r} is not finite")
        elif fval <= 0.0:
            issues.append(f"{_path_str(path)}={value!r} must be > 0")
            entry["value_m"] = fval * scale
        elif fval * scale > MAX_DIMENSION_M:
            issues.append(f"{_path_str(path)}={value!r} exceeds {MAX_DIMENSION_M} m sanity bound")
            entry["value_m"] = fval * scale
        else:
            entry["value_m"] = fval * scale
            entry["valid"] = True
        candidates.append(entry)

    fields: dict[str, dict[str, Any]] = {}
    for field_name in ("thickness", "width", "length", "gap"):
        relevant = [c for c in candidates if c["field"] == field_name]
        if not relevant:
            continue
        non_list = [c for c in relevant if c["list_case"] is None]
        if non_list:
            pool = non_list
        else:
            # Structural cases each carry their own geometry; use only the first case here.
            first_tag = sorted(c["list_case"] for c in relevant if c["list_case"] is not None)[0]
            pool = [c for c in relevant if c["list_case"] == first_tag]
        best_priority = min(c["priority"] for c in pool)
        best = [c for c in pool if c["priority"] == best_priority]
        valid_best = [c for c in best if c["valid"]]
        distinct = {round(c["value_m"], 15) for c in valid_best if c["value_m"] is not None}
        if len(distinct) > 1:
            issues.append(
                f"conflicting {field_name} values at same priority: "
                + ", ".join(f"{c['path']}={c['value_m']}" for c in valid_best)
            )
        chosen = best[0]
        fields[field_name] = {
            "value_m": chosen["value_m"] if chosen["valid"] else None,
            "raw": chosen["raw"],
            "path": chosen["path"],
            "key": chosen["key"],
            "valid": chosen["valid"],
            "assumed_si": chosen["assumed_si"],
            "alternatives": [
                {"path": c["path"], "value_m": _round_sig(c["value_m"], 8), "priority": c["priority"]}
                for c in relevant
                if c is not chosen
            ],
        }

    unordered_sizes = None
    non_list_sizes = [c for c in size_candidates if c["list_case"] is None]
    if non_list_sizes:
        ordered_sizes = sorted(non_list_sizes, key=lambda c: (c["priority"], len(c["path"])))
    elif size_candidates:
        first_tag = sorted(c["list_case"] for c in size_candidates if c["list_case"] is not None)[0]
        ordered_sizes = sorted([c for c in size_candidates if c["list_case"] == first_tag], key=lambda c: (c["priority"], len(c["path"])))
    else:
        ordered_sizes = []
    size_order: list[str] | None = None
    size_order_source: str | None = None
    if ordered_sizes:
        chosen_sizes = ordered_sizes[0]
        unordered_sizes = chosen_sizes["values_m"]
        if unordered_sizes is None:
            issues.append(f"unordered size list at {chosen_sizes['path']} contains invalid entries")
        else:
            size_order, size_order_source = _infer_size_list_order(doc)
            if size_order is not None and len(unordered_sizes) == len(size_order):
                for idx, dim_name in enumerate(size_order):
                    if dim_name not in fields:
                        fields[dim_name] = {
                            "value_m": unordered_sizes[idx],
                            "raw": chosen_sizes["raw"],
                            "path": chosen_sizes["path"],
                            "key": chosen_sizes["key"],
                            "valid": True,
                            "assumed_si": chosen_sizes["assumed_si"],
                            "from_size_list": True,
                            "size_order": list(size_order),
                            "size_order_source": size_order_source,
                            "alternatives": [],
                        }

    present = bool(fields) or unordered_sizes is not None
    return {
        "present": present,
        "thickness_m": fields.get("thickness", {}).get("value_m"),
        "width_m": fields.get("width", {}).get("value_m"),
        "length_m": fields.get("length", {}).get("value_m"),
        "gap_m": fields.get("gap", {}).get("value_m"),
        "fields": fields,
        "unordered_sizes_m": unordered_sizes,
        "size_source": ordered_sizes[0]["path"] if ordered_sizes else None,
        "size_order": size_order,
        "size_order_source": size_order_source,
        "issues": issues,
    }


def _geometry_observation(geom: dict[str, Any]) -> dict[str, Any]:
    found = {}
    for field_name, info in geom["fields"].items():
        found[field_name] = {
            "value_m": _round_sig(info["value_m"], 8),
            "raw": info["raw"],
            "path": info["path"],
            "valid": info["valid"],
            "assumed_si": info["assumed_si"],
        }
        if info.get("from_size_list"):
            found[field_name]["from_size_list"] = True
            found[field_name]["size_order_source"] = info.get("size_order_source")
    if geom.get("unordered_sizes_m") is not None:
        found["unordered_sizes_m"] = [_round_sig(v, 8) for v in geom["unordered_sizes_m"]]
    out = {"found": found, "issues": geom["issues"][:10], "n_issues": len(geom["issues"])}
    if geom.get("size_order"):
        out["size_order"] = geom["size_order"]
        out["size_order_source"] = geom["size_order_source"]
    return out


# ---------------------------------------------------------------------------
# Material extraction
# ---------------------------------------------------------------------------

_MATERIAL_CONTAINER_KEYS = _nkeys(
    {
        "material",
        "materials",
        "conductor_material",
        "material_properties",
        "material_spec",
        "conductor_properties",
        "coil_material",
        "winding_material",
        "copper",
        "conductor",
        "metal",
        "model",
        "conductor_model",
        "maxwell_model",
    }
)
_MATERIAL_SKIP_TOKENS = {
    "reference",
    "analytic",
    "analytical",
    "expected",
    "validation",
    "comparison",
    "cleanup",
    "threshold",
}
_CONDUCTIVITY_KEYS: dict[str, float] = {
    "conductivity": 1.0,
    "conductivity_s_per_m": 1.0,
    "conductivity_s_m": 1.0,
    "conductivity_siemens_per_m": 1.0,
    "electrical_conductivity": 1.0,
    "electrical_conductivity_s_per_m": 1.0,
    "sigma": 1.0,
    "sigma_s_per_m": 1.0,
    "sigma_s_m": 1.0,
    "sigma_siemens_per_m": 1.0,
    "conductivity_ms_per_m": 1e3,
    "sigma_ms_per_m": 1e3,
}
_RESISTIVITY_KEYS: dict[str, float] = {
    "resistivity": 1.0,
    "resistivity_ohm_m": 1.0,
    "rho": 1.0,
    "rho_ohm_m": 1.0,
    "electrical_resistivity": 1.0,
    "electrical_resistivity_ohm_m": 1.0,
    "resistivity_ohm_cm": 1e-2,
    "rho_ohm_cm": 1e-2,
}
_MU_R_KEYS = _nkeys({"mu_r", "relative_permeability", "relative_permeability_mu_r", "magnetic_permeability_relative"})
_TEMP_KEYS = _nkeys({"temperature_c", "temp_c", "temperature_degc", "temperature_celsius", "t_c"})


def _material_from_value(value: Any) -> dict[str, Any]:
    cand: dict[str, Any] = {
        "name": None,
        "sigma": None,
        "sigma_path": None,
        "rho": None,
        "rho_path": None,
        "mu_r": 1.0,
        "mu_r_path": None,
        "temperature_c": None,
        "temp_path": None,
        "issues": [],
        "has_numeric": False,
    }

    def scan(obj: Any, prefix: tuple[str, ...] = ()) -> None:
        for path, nk, v, _parent in _iter_entries(obj, max_depth=5):
            full_path = prefix + path
            pstr = _path_str(full_path)
            if nk in _CONDUCTIVITY_KEYS:
                if cand["sigma"] is None and cand["sigma_path"] is None:
                    cand["sigma_path"] = pstr
                    cand["sigma_raw"] = v
                if not _is_finite_number(v):
                    cand["issues"].append(f"{pstr}={v!r} is not a finite number")
                    cand["has_numeric"] = True
                elif float(v) <= 0.0:
                    cand["issues"].append(f"{pstr}={v!r} must be > 0")
                    cand["has_numeric"] = True
                else:
                    cand["sigma"] = float(v) * _CONDUCTIVITY_KEYS[nk]
                    cand["has_numeric"] = True
            elif nk in _RESISTIVITY_KEYS:
                if cand["rho"] is None and cand["rho_path"] is None:
                    cand["rho_path"] = pstr
                    cand["rho_raw"] = v
                if not _is_finite_number(v):
                    cand["issues"].append(f"{pstr}={v!r} is not a finite number")
                    cand["has_numeric"] = True
                elif float(v) <= 0.0:
                    cand["issues"].append(f"{pstr}={v!r} must be > 0")
                    cand["has_numeric"] = True
                else:
                    cand["rho"] = float(v) * _RESISTIVITY_KEYS[nk]
                    cand["has_numeric"] = True
            elif nk in _MU_R_KEYS:
                if not _is_finite_number(v) or float(v) <= 0.0 or float(v) > 1e5:
                    cand["issues"].append(f"{pstr}={v!r} is not a finite positive relative permeability")
                else:
                    cand["mu_r"] = float(v)
                    cand["mu_r_path"] = pstr
            elif nk in _TEMP_KEYS:
                if not _is_finite_number(v) or float(v) <= -273.15 or float(v) > 1000.0:
                    cand["issues"].append(f"{pstr}={v!r} is not a valid temperature in degC")
                else:
                    cand["temperature_c"] = float(v)
                    cand["temp_path"] = pstr
            elif nk in {"name", "material", "material_name", "label"} and isinstance(v, str) and v.strip():
                if cand["name"] is None:
                    cand["name"] = v.strip()

    if isinstance(value, str):
        cand["name"] = value.strip() or None
    elif isinstance(value, dict):
        for key, v in value.items():
            if _norm_key(key) in {"name", "material", "material_name", "label", "id"} and isinstance(v, str) and v.strip():
                cand["name"] = v.strip()
        scan(value)
    return cand


def _material_score(cand: dict[str, Any], depth: int) -> tuple:
    name = (cand.get("name") or "").lower()
    sigma = cand.get("sigma") or (1.0 / cand["rho"] if cand.get("rho") else None)
    return (
        3 if (cand.get("sigma") is not None or cand.get("rho") is not None) else 0,
        2 if "copper" in name else 0,
        1 if (sigma is not None and sigma > 1e4) else 0,
        1 if cand.get("name") else 0,
        -depth,
    )


def extract_material(doc: Any) -> dict[str, Any]:
    candidates: list[tuple[tuple, int, dict[str, Any], str]] = []
    for path, nk, value, _parent in _iter_entries(doc, max_depth=6):
        if nk not in _MATERIAL_CONTAINER_KEYS:
            continue
        if _path_has(path[:-1], _MATERIAL_SKIP_TOKENS):
            continue
        if isinstance(value, list):
            for idx, item in enumerate(value):
                if isinstance(item, (dict, str)):
                    cand = _material_from_value(item)
                    candidates.append((_material_score(cand, len(path)), len(path), cand, f"{_path_str(path)}[#{idx}]"))
        elif isinstance(value, (dict, str)):
            cand = _material_from_value(value)
            candidates.append((_material_score(cand, len(path)), len(path), cand, _path_str(path)))

    result: dict[str, Any] = {
        "present": bool(candidates),
        "name": None,
        "sigma_s_per_m": None,
        "rho_ohm_m": None,
        "mu_r": 1.0,
        "temperature_c": None,
        "properties": [],
        "property_status": "MISSING",
        "rho_source": None,
        "issues": [],
        "source": None,
    }
    if not candidates:
        return result

    candidates.sort(key=lambda item: item[0], reverse=True)
    _, _, best, source = candidates[0]
    result["source"] = source
    result["name"] = best.get("name")
    result["mu_r"] = best.get("mu_r", 1.0)
    result["temperature_c"] = best.get("temperature_c")
    result["issues"] = list(best.get("issues") or [])

    sigma = best.get("sigma")
    rho = best.get("rho")
    if sigma is not None and rho is not None:
        if abs(sigma * rho - 1.0) > 0.02:
            result["issues"].append(
                f"conductivity {sigma!r} S/m and resistivity {rho!r} ohm*m are inconsistent (sigma*rho={sigma * rho:.4g})"
            )
        else:
            result["sigma_s_per_m"] = sigma
            result["rho_ohm_m"] = rho
            result["rho_source"] = best.get("rho_path") or best.get("sigma_path")
    elif sigma is not None:
        result["sigma_s_per_m"] = sigma
        result["rho_ohm_m"] = 1.0 / sigma
        result["rho_source"] = best.get("sigma_path")
    elif rho is not None:
        result["rho_ohm_m"] = rho
        result["sigma_s_per_m"] = 1.0 / rho
        result["rho_source"] = best.get("rho_path")

    if result["issues"]:
        result["property_status"] = "INVALID"
        return result

    if result["rho_ohm_m"] is not None:
        if not (MIN_CONDUCTOR_RHO <= result["rho_ohm_m"] <= MAX_CONDUCTOR_RHO):
            result["issues"].append(
                f"resistivity {result['rho_ohm_m']!r} ohm*m outside conductor plausibility range "
                f"[{MIN_CONDUCTOR_RHO}, {MAX_CONDUCTOR_RHO}]"
            )
            result["property_status"] = "INVALID"
            return result
        result["property_status"] = "OK"
        return result

    name = (result.get("name") or "").lower()
    if "copper" in name:
        temp = result["temperature_c"] if result["temperature_c"] is not None else REFERENCE_TEMP_C
        result["rho_ohm_m"] = copper_resistivity_ohm_m(temp)
        result["sigma_s_per_m"] = 1.0 / result["rho_ohm_m"]
        result["rho_source"] = f"builtin_copper_resistivity_model(T={temp} C)"
        result["property_status"] = "FALLBACK_COPPER"
        return result

    result["property_status"] = "MISSING"
    return result


# ---------------------------------------------------------------------------
# Boundary convention and quantity scope extraction
# ---------------------------------------------------------------------------

_BOUNDARY_KEYS = _nkeys(
    {
        "boundary_condition",
        "boundary_conditions",
        "field_boundary",
        "field_boundary_condition",
        "magnetic_boundary",
        "magnetic_boundary_condition",
        "field_symmetry",
        "matching_reference",
        "primary_reference",
        "primary_analytic_reference",
        "reference_condition",
        "analytic_field_condition",
        "field_condition",
        "slab_convention",
        "slab_model",
        "slab_boundary",
        "slab_delta_convention",
        "analytic_convention",
        "symmetry",
        "h_boundary_condition",
        "excitation_boundary",
        "field_configuration",
        "plate_configuration",
        "foil_configuration",
        "conductor_configuration",
        "slab_symmetry",
        "geometry_type",
        "model_geometry_type",
        "model_type",
        "model_kind",
        "geometry_kind",
        "configuration",
        "arrangement",
        "case_type",
        "one_sided_field",
        "one_sided",
        "two_sided_field",
        "symmetric_field",
        "isolated_plate",
        "dowell_m1",
    }
)
_CONVENTION_SKIP_TOKENS = {
    "reference",
    "analytic",
    "analytical",
    "expected",
    "validation",
    "comparison",
    "summary",
    "cleanup",
    "threshold",
    "raw_file",
    "raw_files",
    "result",
}
_GEOM_PARENT_TOKENS = {"geometry", "model", "boundary", "slab", "conductor", "foil", "plate", "configuration", "arrangement", "analysis"}

_BOOL_BOUNDARY_KEYS_ONE = _nkeys({"one_sided_field", "one_sided", "dowell_m1"})
_BOOL_BOUNDARY_KEYS_TWO = _nkeys({"two_sided_field", "symmetric_field", "isolated_plate"})


def _classify_boundary_text(value: Any) -> str | None:
    if isinstance(value, (dict, list)):
        text = json.dumps(_json_safe(value), ensure_ascii=False).lower()
    else:
        text = str(value).lower()
    flat = re.sub(r"[\s\"'{}()\[\],;:]+", "_", text)
    one_tokens = (
        "one_sided",
        "one-sided",
        "onesided",
        "single_sided",
        "single-sided",
        "one_side",
        "single_side",
        "dowell",
        "unilateral",
        "open_back",
        "free_back",
        "one_surface",
        "single_surface",
        "h=0",
        "h_0",
    )
    two_tokens = (
        "two_sided",
        "two-sided",
        "twosided",
        "double_sided",
        "double-sided",
        "symmetric",
        "symmetry",
        "bilateral",
        "isolated",
        "free_space",
        "both_sides",
        "both_surfaces",
        "sandwich",
        "half_thickness",
        "halves",
        "k/2",
        "h_pm",
        "+/-",
        "±",
    )
    has_one = any(tok in text or tok in flat for tok in one_tokens)
    has_two = any(tok in text or tok in flat for tok in two_tokens)
    # Structured boundary descriptions such as {"front": "H=K", "back": "H=0"}.
    compact = re.sub(r"[^a-z0-9=+\-/]", "", text)
    if ("h=0" in compact or "h_0" in compact) and ("h=k" in compact or "h_k" in compact or "k_front" in compact):
        has_one = True
    if "h=+k/2" in compact or "h=-k/2" in compact:
        has_two = True
    if has_one and has_two:
        return None
    if has_one:
        return "one_sided"
    if has_two:
        return "two_sided"
    return None


def resolve_boundary_convention(doc: Any) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    for path, nk, value, _parent in _iter_entries(doc, max_depth=8):
        if _path_has(path[:-1], _CONVENTION_SKIP_TOKENS):
            continue
        is_boundary_key = nk in _BOUNDARY_KEYS
        is_nested_type_key = nk in {"type", "kind", "convention", "boundary", "symmetry"} and any(
            any(tok in ancestor for tok in _GEOM_PARENT_TOKENS) for ancestor in path[:-1]
        )
        if not (is_boundary_key or is_nested_type_key):
            continue
        classified = None
        note = None
        if isinstance(value, bool):
            if nk in _BOOL_BOUNDARY_KEYS_ONE:
                classified = "one_sided" if value else None
            elif nk in _BOOL_BOUNDARY_KEYS_TWO:
                classified = "two_sided" if value else None
            else:
                note = "boolean value without explicit one/two-sided semantics"
        elif isinstance(value, (str, dict, list)):
            classified = _classify_boundary_text(value)
            if classified is None and isinstance(value, str) and value.strip():
                # Record unclassified boundary text for transparency, but do not use it.
                note = "text does not uniquely identify one-sided or two-sided field"
        if classified is not None or note is not None:
            candidates.append(
                {
                    "path": _path_str(path),
                    "value": _compact_for_observation(value, max_list=3),
                    "classified": classified,
                    "note": note,
                }
            )

    found_classes = [c["classified"] for c in candidates if c["classified"] is not None]
    unique = set(found_classes)
    conflict = len(unique) > 1
    convention = found_classes[0] if len(unique) == 1 else None
    source = None
    if convention is not None:
        source = next(c["path"] for c in candidates if c["classified"] == convention)
    return {
        "convention": convention,
        "source": source,
        "conflict": conflict,
        "candidates": candidates[:8],
        "reason": None
        if convention is not None
        else ("conflicting boundary conventions recorded" if conflict else "boundary_condition/geometry type not recorded or not classifiable"),
    }


_SCOPE_KEYS = _nkeys(
    {
        "r_ac_scope",
        "r_ac_definition",
        "rac_scope",
        "resistance_scope",
        "quantity_scope",
        "value_scope",
        "reported_r_ac_scope",
        "r_ac_quantity_definition",
        "loss_scope",
        "quantity_definition",
        "result_scope",
        "reported_quantity_scope",
        "normalization",
        "r_ac_normalization",
        "reported_quantity",
        "reported_quantity_definition",
        "r_ac_quantity",
        "quantity_description",
    }
)


def resolve_quantity_scope(doc: Any) -> dict[str, Any]:
    entries = []
    for path, nk, value, _parent in _iter_entries(doc, max_depth=8):
        if nk not in _SCOPE_KEYS or _path_has(path[:-1], _CONVENTION_SKIP_TOKENS | {"formula", "one_sided", "two_sided"}):
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        text = value.lower()
        scope = None
        if any(tok in text for tok in ("per_foil", "per foil", "per-foil", "each_foil", "each foil", "single_foil", "single foil", "one_foil", "per_conductor", "per conductor", "single_conductor", "each_conductor")):
            scope = "per_foil"
        elif any(tok in text for tok in ("pair", "series", "loop", "both_foils", "both foils", "two_foils_total", "two foils total", "combined", "total")):
            scope = "pair" if ("pair" in text or "series" in text or "loop" in text or "both" in text or "two" in text) else "total"
        if scope is not None:
            entries.append({"path": _path_str(path), "value": value, "scope": scope})
    scopes = {e["scope"] for e in entries}
    if len(scopes) == 1:
        scope = entries[0]["scope"]
        # "total" without pair/series wording is ambiguous for two foils; keep only explicit.
        if scope == "total":
            scope = "pair"
        return {"scope": scope, "source": entries[0]["path"], "candidates": entries[:4], "reason": None}
    return {
        "scope": None,
        "source": None,
        "candidates": entries[:4],
        "reason": "reported R_ac scope (per foil vs series pair) not recorded unambiguously" if not entries else "conflicting R_ac scope metadata",
    }


# ---------------------------------------------------------------------------
# Frequency / result extraction
# ---------------------------------------------------------------------------

_FREQ_ITEM_SPECS: list[tuple[str, float]] = [
    ("frequency_hz", 1.0),
    ("freq_hz", 1.0),
    ("f_hz", 1.0),
    ("frequency", 1.0),
    ("freq", 1.0),
    ("frequency_khz", 1e3),
    ("f_khz", 1e3),
    ("frequency_mhz", 1e6),
    ("f", 1.0),
]
_RAC_ITEM_SPECS: list[tuple[str, float]] = [
    ("r_ac_per_foil_ohm", 1.0),
    ("r_ac_total_ohm", 1.0),
    ("r_ac_ohm", 1.0),
    ("rac_ohm", 1.0),
    ("r_ac", 1.0),
    ("rac", 1.0),
    ("ac_resistance_ohm", 1.0),
    ("resistance_ac_ohm", 1.0),
    ("r_ac_ohm_per_m", 1.0),
    ("r_ac_mohm", 1e-3),
    ("rac_mohm", 1e-3),
    ("ac_resistance", 1.0),
    ("resistance_ohm", 1.0),
    ("r_ohm", 1.0),
]
_LOSS_ITEM_SPECS: list[tuple[str, float]] = [
    ("raw_solid_loss_w", 1.0),
    ("solid_loss_w", 1.0),
    ("ohmic_loss_w", 1.0),
    ("copper_loss_w", 1.0),
    ("winding_loss_w", 1.0),
    ("ac_loss_w", 1.0),
    ("loss_w", 1.0),
    ("p_loss_w", 1.0),
    ("total_loss_w", 1.0),
    ("power_loss_w", 1.0),
    ("p_ac_w", 1.0),
    ("real_power_w", 1.0),
    ("dissipated_power_w", 1.0),
    ("solid_loss", 1.0),
    ("solidloss", 1.0),
    ("ohmicloss", 1.0),
    ("loss", 1.0),
    ("p_loss", 1.0),
    ("p_ac", 1.0),
    ("losses_w", 1.0),
]
_CURRENT_ITEM_SPECS: list[tuple[str, float]] = [
    ("current_a", 1.0),
    ("current_rms_a", 1.0),
    ("rms_current_a", 1.0),
    ("excitation_current_a", 1.0),
    ("driving_current_a", 1.0),
    ("coil_current_a", 1.0),
    ("terminal_current_a", 1.0),
    ("i_rms_a", 1.0),
    ("current_rms", 1.0),
    ("current", 1.0),
    ("i_rms", 1.0),
]
_RDC_ITEM_SPECS: list[tuple[str, float]] = [
    ("r_dc_uniform_per_foil_ohm", 1.0),
    ("r_dc_uniform_total_ohm", 1.0),
    ("r_dc_uniform_single_conductor_ohm", 1.0),
    ("r_dc_ohm", 1.0),
    ("rdc_ohm", 1.0),
    ("r_dc", 1.0),
    ("dc_resistance_ohm", 1.0),
    ("resistance_dc_ohm", 1.0),
    ("r_dc_mohm", 1e-3),
    ("rdc_mohm", 1e-3),
]
_AMPLITUDE_CONVENTION_SPECS: list[tuple[str, float]] = [
    ("amplitude_convention", 1.0),
    ("current_convention", 1.0),
    ("phasor_convention", 1.0),
    ("excitation_amplitude_convention", 1.0),
    ("current_amplitude_convention", 1.0),
]
_LIST_FREQ_SPECS = _nkeys(
    {
        "frequencies_hz",
        "frequency_list_hz",
        "frequencies",
        "frequency_points_hz",
        "sweep_frequencies_hz",
        "freqs_hz",
        "frequencies_hz_list",
        "frequency_sweep_hz",
        "frequency_hz",
        "freq_hz",
        "frequencies_khz",
        "frequencies_mhz",
        "sweep_hz",
        "f_hz",
    }
)
_LIST_RAC_SPECS = _nkeys(
    {
        "r_ac_per_foil_ohm",
        "r_ac_total_ohm",
        "r_ac_ohm",
        "rac_ohm",
        "r_ac",
        "rac",
        "ac_resistance_ohm",
        "resistance_ac_ohm",
        "r_ac_list_ohm",
        "r_ac_mohm",
        "rac_mohm",
        "r_ac_ohm_list",
        "r_values",
        "resistance_ohm",
    }
)
_LIST_LOSS_SPECS = _nkeys(
    {
        "loss_w",
        "solid_loss_w",
        "ohmic_loss_w",
        "power_loss_w",
        "p_loss_w",
        "total_loss_w",
        "ac_loss_w",
        "winding_loss_w",
        "copper_loss_w",
        "losses_w",
        "solid_loss",
        "loss",
        "solid_loss_list_w",
        "p_ac_w",
        "real_power_w",
        "loss_values_w",
        "raw_solid_loss_w",
    }
)
_LIST_SKIP_TOKENS = _SKIP_RESULT_TOKENS | {"cases", "case", "raw_extraction", "raw_points", "pyaedt_solution_data"}


def _list_unit_scale(nk: str, base: str) -> float:
    if nk.endswith("_khz"):
        return 1e3
    if nk.endswith("_mhz"):
        return 1e6
    if nk.endswith("_mohm"):
        return 1e-3
    return 1.0


def _lookup_dict_field(d: dict[str, Any], specs: list[tuple[str, float]]) -> tuple[bool, Any, str | None]:
    norm = {_norm_key(k): (k, v) for k, v in d.items()}
    for nk, scale in specs:
        if nk in norm:
            _key, value = norm[nk]
            if _is_number(value):
                return True, float(value) * scale, nk
            return True, value, nk
    return False, None, None


def _item_values(item: dict[str, Any]) -> dict[str, Any]:
    containers = [item] + [v for v in item.values() if isinstance(v, dict)]
    out: dict[str, Any] = {}
    for name, specs in (
        ("frequency", _FREQ_ITEM_SPECS),
        ("rac", _RAC_ITEM_SPECS),
        ("loss", _LOSS_ITEM_SPECS),
        ("current", _CURRENT_ITEM_SPECS),
        ("rdc", _RDC_ITEM_SPECS),
        ("amp", _AMPLITUDE_CONVENTION_SPECS),
    ):
        present, value, key = False, None, None
        for container in containers:
            present, value, key = _lookup_dict_field(container, specs)
            if present:
                break
        if not present and name == "loss":
            # Generic fallback: any *_loss_w / loss-looking numeric key except core/iron/hysteresis.
            for container in containers:
                for raw_key, raw_value in container.items():
                    nk = _norm_key(raw_key)
                    if "loss" not in nk and "power" not in nk:
                        continue
                    if any(tok in nk for tok in ("core", "iron", "hysteresis", "magnetic", "steel", "probe", "reference", "analytic", "expected")):
                        continue
                    if nk in {"loss_scope", "loss_model", "loss_type"}:
                        continue
                    if _is_number(raw_value) or raw_value is None or isinstance(raw_value, str):
                        present, value, key = True, raw_value, nk
                        break
                if present:
                    break
        out[f"{name}_present"] = present
        out[f"{name}_raw"] = value
        out[f"{name}_key"] = key
    return out


def _new_record(index: int, vals: dict[str, Any]) -> dict[str, Any]:
    return {
        "index": index,
        "frequency_present": vals["frequency_present"],
        "frequency_hz": vals["frequency_raw"],
        "frequency_key": vals.get("frequency_key"),
        "rac_present": vals["rac_present"],
        "r_ac_ohm": vals["rac_raw"],
        "rac_key": vals.get("rac_key"),
        "loss_present": vals["loss_present"],
        "loss_w": vals["loss_raw"],
        "loss_key": vals.get("loss_key"),
        "current_present": vals.get("current_present", False),
        "current_a": vals.get("current_raw"),
        "current_key": vals.get("current_key"),
        "rdc_present": vals.get("rdc_present", False),
        "r_dc_ohm": vals.get("rdc_raw"),
        "rdc_key": vals.get("rdc_key"),
        "amp_present": vals.get("amp_present", False),
        "amplitude_convention": vals.get("amp_raw"),
    }


def _extract_list_of_dicts(doc: Any) -> dict[str, Any] | None:
    best = None
    for path, nk, value, _parent in _iter_entries(doc, max_depth=8):
        if not isinstance(value, list) or not value:
            continue
        if _path_has(path[:-1], _LIST_SKIP_TOKENS):
            continue
        if any(tok in {"cases", "structures", "configurations", "variants"} for tok in path[:-1]):
            continue
        dict_items = [item for item in value if isinstance(item, dict)]
        if len(dict_items) < max(1, int(math.ceil(0.6 * len(value)))):
            continue
        records = []
        freq_count = 0
        result_count = 0
        for idx, item in enumerate(value):
            if not isinstance(item, dict):
                continue
            vals = _item_values(item)
            has_result = bool(vals["rac_present"] or vals["loss_present"])
            if vals["frequency_present"] or has_result:
                if vals["frequency_present"]:
                    freq_count += 1
                if has_result:
                    result_count += 1
                records.append(_new_record(idx, vals))
        if freq_count == 0 or result_count == 0 or result_count < len(value):
            continue
        score = (result_count, freq_count, -len(path))
        if best is None or score > best[0]:
            best = (score, path, records)
    if best is None:
        return None
    _score, path, records = best
    return {"records": records, "source": "list_of_dicts", "path": _path_str(path)}


def _match_list_spec(nk: str, specs: set[str]) -> bool:
    if nk in specs:
        return True
    base, unit_suffix, _scale = _split_unit_suffix(nk)
    if unit_suffix is not None and base in specs:
        return True
    return False


def _extract_parallel_arrays(doc: Any) -> dict[str, Any] | None:
    freq_lists: list[tuple[tuple[str, ...], list[Any], float]] = []
    result_lists: list[tuple[tuple[str, ...], str, list[Any], float, str]] = []
    keyed_dicts: list[tuple[tuple[str, ...], str, dict[str, Any], float, str]] = []

    for path, nk, value, _parent in _iter_entries(doc, max_depth=8):
        if _path_has(path[:-1], _LIST_SKIP_TOKENS):
            continue
        if any(tok.startswith("#") for tok in path[:-1]):
            continue
        if isinstance(value, list) and value and all(_is_number(v) or v is None for v in value):
            if _match_list_spec(nk, _LIST_FREQ_SPECS):
                scale = 1e3 if nk.endswith("_khz") else (1e6 if nk.endswith("_mhz") else 1.0)
                freq_lists.append((path, value, scale))
                continue
            if _match_list_spec(nk, _LIST_RAC_SPECS):
                scale = 1e-3 if nk.endswith("_mohm") else 1.0
                result_lists.append((path, "rac", value, scale, nk))
                continue
            if _match_list_spec(nk, _LIST_LOSS_SPECS) or ("loss" in nk and nk.endswith("_w")):
                if not any(tok in nk for tok in ("core", "iron", "hysteresis", "magnetic", "steel")):
                    result_lists.append((path, "loss", value, 1.0, nk))
                    continue
        elif isinstance(value, dict) and value and len(value) >= 2:
            if all(_parse_freq_key(k) is not None for k in value.keys()):
                if _match_list_spec(nk, _LIST_RAC_SPECS):
                    keyed_dicts.append((path, "rac", value, 1e-3 if nk.endswith("_mohm") else 1.0, nk))
                elif _match_list_spec(nk, _LIST_LOSS_SPECS) or ("loss" in nk and nk.endswith("_w")):
                    keyed_dicts.append((path, "loss", value, 1.0, nk))

    best_group = None
    for fpath, fvals, fscale in freq_lists:
        compatible = [
            item
            for item in result_lists
            if len(item[2]) == len(fvals) and item[0] != fpath
        ]
        if not compatible:
            continue
        # group result lists by parent container (all but last token)
        groups: dict[tuple[str, ...], list[tuple]] = {}
        for item in compatible:
            groups.setdefault(item[0][:-1], []).append(item)
        for container, items in groups.items():
            shared = 0
            for a, b in zip(fpath, container):
                if a == b:
                    shared += 1
                else:
                    break
            kinds = {it[1] for it in items}
            score = (
                2 if ("rac" in kinds and "loss" in kinds) else 1,
                2 if "rac" in kinds else 0,
                shared,
                -len(fpath) - len(container),
                len(fvals),
            )
            candidate = (score, fpath, fvals, fscale, items)
            if best_group is None or score > best_group[0]:
                best_group = candidate

    if best_group is not None:
        _score, fpath, fvals, fscale, items = best_group
        records = []
        for idx in range(len(fvals)):
            freq_val = float(fvals[idx]) * fscale if _is_number(fvals[idx]) else fvals[idx]
            rec = {
                "index": idx,
                "frequency_present": True,
                "frequency_hz": freq_val,
                "frequency_key": fpath[-1],
                "rac_present": False,
                "r_ac_ohm": None,
                "rac_key": None,
                "loss_present": False,
                "loss_w": None,
                "loss_key": None,
                "current_present": False,
                "current_a": None,
                "current_key": None,
                "rdc_present": False,
                "r_dc_ohm": None,
                "rdc_key": None,
            }
            for _rpath, kind, rvals, rscale, rnk in items:
                rv = rvals[idx]
                if kind == "rac":
                    rec["rac_present"] = True
                    rec["r_ac_ohm"] = float(rv) * rscale if _is_number(rv) else rv
                    rec["rac_key"] = rnk
                else:
                    rec["loss_present"] = True
                    rec["loss_w"] = float(rv) * rscale if _is_number(rv) else rv
                    rec["loss_key"] = rnk
            records.append(rec)
        return {"records": records, "source": "parallel_arrays", "path": _path_str(fpath)}

    if keyed_dicts:
        by_kind: dict[str, tuple[tuple[str, ...], dict[str, float], float, str]] = {}
        for path, kind, value, scale, nk in keyed_dicts:
            parsed = {}
            for k, v in value.items():
                fk = _parse_freq_key(k)
                if fk is None:
                    continue
                parsed[fk] = float(v) * scale if _is_number(v) else v
            if parsed and kind not in by_kind:
                by_kind[kind] = (path, parsed, scale, nk)
        freq_set: set[float] | None = None
        for _path, mapping, _scale, _nk in by_kind.values():
            keys = set(mapping.keys())
            freq_set = keys if freq_set is None else (freq_set & keys)
        if freq_set:
            records = []
            for idx, freq in enumerate(sorted(freq_set)):
                rec = {
                    "index": idx,
                    "frequency_present": True,
                    "frequency_hz": float(freq),
                    "frequency_key": "dict_key",
                    "rac_present": False,
                    "r_ac_ohm": None,
                    "rac_key": None,
                    "loss_present": False,
                    "loss_w": None,
                    "loss_key": None,
                    "current_present": False,
                    "current_a": None,
                    "current_key": None,
                    "rdc_present": False,
                    "r_dc_ohm": None,
                    "rdc_key": None,
                }
                for kind, (path, mapping, _scale, nk) in by_kind.items():
                    if kind == "rac":
                        rec["rac_present"] = True
                        rec["r_ac_ohm"] = mapping[freq]
                        rec["rac_key"] = nk
                    else:
                        rec["loss_present"] = True
                        rec["loss_w"] = mapping[freq]
                        rec["loss_key"] = nk
                records.append(rec)
            return {"records": records, "source": "frequency_dict", "path": _path_str(keyed_dicts[0][0])}
    return None


def _parse_freq_key(key: Any) -> float | None:
    if _is_number(key):
        f = float(key)
        return f if math.isfinite(f) or math.isnan(f) else None
    try:
        f = float(str(key).strip())
        return f
    except Exception:
        return None


def _extract_explicit_frequencies(doc: Any) -> dict[str, Any] | None:
    best = None
    for path, nk, value, _parent in _iter_entries(doc, max_depth=6):
        if not isinstance(value, list) or not value:
            continue
        if any(tok.startswith("#") for tok in path):
            continue
        if _path_has(path[:-1], _LIST_SKIP_TOKENS):
            continue
        if not _match_list_spec(nk, _LIST_FREQ_SPECS):
            continue
        if not all(_is_number(v) or v is None for v in value):
            continue
        scale = 1e3 if nk.endswith("_khz") else (1e6 if nk.endswith("_mhz") else 1.0)
        score = -len(path)
        if best is None or score > best[0]:
            best = (score, path, value, scale)
    if best is None:
        return None
    _score, path, value, scale = best
    vals = [float(v) * scale if _is_number(v) else v for v in value]
    return {"path": _path_str(path), "values": vals, "count": len(vals)}


def extract_frequency_records(doc: Any) -> dict[str, Any]:
    notes: list[str] = []
    explicit = _extract_explicit_frequencies(doc)
    found = _extract_list_of_dicts(doc)
    if found is None:
        found = _extract_parallel_arrays(doc)
    if found is None:
        return {"records": [], "source": None, "path": None, "explicit_frequencies": explicit, "notes": ["no frequency/result table found"]}
    return {
        "records": found["records"],
        "source": found["source"],
        "path": found["path"],
        "explicit_frequencies": explicit,
        "notes": notes,
    }


def _extract_doc_scalar(doc: Any, specs: list[tuple[str, float]]) -> dict[str, Any]:
    best = None
    for path, nk, value, _parent in _iter_entries(doc, max_depth=6):
        if any(tok.startswith("#") for tok in path):
            continue
        if _path_has(path[:-1], _LIST_SKIP_TOKENS):
            continue
        for idx, (spec_key, scale) in enumerate(specs):
            if nk == spec_key:
                if isinstance(value, (dict, list)):
                    continue
                score = (idx, len(path))
                cand = (score, path, nk, value, scale)
                if best is None or score < best[0]:
                    best = cand
                break
    if best is None:
        return {"present": False, "value": None, "raw": None, "path": None, "key": None}
    _score, path, nk, value, scale = best
    scaled = float(value) * scale if _is_number(value) else value
    return {"present": True, "value": scaled, "raw": value, "path": _path_str(path), "key": nk}


# ---------------------------------------------------------------------------
# Solve evidence, timestamp, cleanup record
# ---------------------------------------------------------------------------

_STATUS_KEYS = _nkeys(
    {
        "status",
        "solve_status",
        "solver_status",
        "simulation_status",
        "run_status",
        "result_status",
        "convergence_status",
        "solve_result",
        "solver_run_status",
        "solve_outcome",
        "analysis_status",
        "overall_status",
        "live_status",
    }
)
_EXECUTED_KEYS = _nkeys(
    {
        "analyze_executed",
        "solve_executed",
        "analyze_called",
        "solve_called",
        "solver_executed",
        "solve_performed",
        "executed",
        "live_solve_executed",
        "solved",
        "is_solved",
        "setup_solved",
        "analysis_executed",
        "analyzed",
        "analyze_returned",
    }
)
_POSTCHECK_KEYS = _nkeys({"postchecks", "post_checks", "validation_postchecks", "postcheck_results"})
_WARNING_KEYS = _nkeys({"adaptive_converged_warning_present", "non_convergence_warning_present", "convergence_warning_present"})
_CONVERGED_KEYS = _nkeys(
    {"converged", "is_converged", "convergence_ok", "adaptive_converged", "fully_converged", "mesh_converged"}
)
_CONVERGENCE_CONTAINER_KEYS = _nkeys({"convergence", "convergence_info", "convergence_status", "solve_convergence", "adaptive_convergence"})
_PASSES_KEYS = _nkeys({"num_passes", "passes", "passes_completed", "adaptive_passes", "solve_passes", "max_passes_used", "number_of_passes", "n_passes", "iterations"})
_REPORT_KEYS = _nkeys(
    {
        "report_quantities",
        "reported_quantities",
        "report_quantity_names",
        "quantity_names",
        "quantities",
        "exported_quantities",
        "post_quantities",
        "reports",
        "report_names",
        "report_list",
        "reported_quantities_names",
        "report_variables",
        "report_quantities_available",
    }
)
_REPORT_COUNT_KEYS = _nkeys({"n_reports", "report_count", "num_reports", "n_quantities", "quantity_count"})
_COUNT_KEYS = _nkeys(
    {
        "frequency_points_solved",
        "solved_frequency_points",
        "n_frequencies_solved",
        "num_solved_frequencies",
        "n_frequency_points",
        "num_frequency_points",
        "frequency_point_count",
        "n_points_solved",
        "num_points_solved",
        "solved_points",
        "points_solved",
        "n_solved_frequencies",
        "num_solved_points",
        "n_frequencies",
        "num_frequencies",
        "n_points",
        "num_points",
    }
)
_CLAIM_BOOL_KEYS = _nkeys({"verified_live", "verified", "is_verified", "live_verified", "solver_verified"})
_SOLVER_KEYS = _nkeys({"solver", "solver_name", "software", "solver_software", "tool", "application", "engine", "solver_engine"})
_SOLUTION_TYPE_KEYS = _nkeys(
    {"solution_type", "solver_solution_type", "analysis_type", "physics", "study_type", "maxwell_solution_type", "solution_type_runtime", "solution_type_requested"}
)
_FAILURE_STATUS_TOKENS = (
    "FAIL",
    "ERROR",
    "ABORT",
    "CANCEL",
    "TIMEOUT",
    "TIMED_OUT",
    "DIVERG",
    "NOT_CONVERGED",
    "UNCONVERGED",
    "INCOMPLETE",
    "PARTIAL",
    "BLOCKED",
)
_NOT_SOLVED_STATUS_TOKENS = ("NOT_RUN", "NOT_SOLVED", "UNSOLVED", "UNVERIFIED", "PENDING", "SKIP", "NONE", "IDLE", "CREATED", "READY", "NOT_EXECUTED", "NO_SOLVE")
_SUCCESS_STATUS_TOKENS = (
    "SOLVED",
    "CONVERGED",
    "COMPLETED",
    "COMPLETE",
    "SUCCESS",
    "SUCCEEDED",
    "DONE",
    "OK",
    "PASS",
    "FINISHED",
    "ANALYZED",
    "VERIFIED_LIVE",
)


def _classify_status_text(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    compact = re.sub(r"[^A-Z0-9]+", "_", value.strip().upper()).strip("_")
    if any(tok in compact for tok in _FAILURE_STATUS_TOKENS):
        return "failure"
    if any(tok in compact for tok in _NOT_SOLVED_STATUS_TOKENS):
        return "not_solved"
    if any(tok in compact for tok in _SUCCESS_STATUS_TOKENS):
        return "success"
    return None


def _claims_verified_text(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    up = value.strip().upper()
    if "UNVERIFIED" in up or "NOT_VERIFIED" in up or "NOT VERIFIED" in up:
        return False
    return bool(re.search(r"(?<![A-Z])VERIFIED", up))


def _report_quantity_names(value: Any, depth: int = 0) -> list[str]:
    names: list[str] = []
    if depth > 3 or value is None:
        return names
    if isinstance(value, str):
        text = value.strip()
        if text and not text.lower().startswith("error"):
            names.append(text)
    elif isinstance(value, dict):
        for key, val in value.items():
            if val is None:
                continue
            if isinstance(val, str):
                low = val.strip().lower()
                if val.strip() and not low.startswith("error"):
                    names.append(val.strip())
            elif isinstance(val, (dict, list, tuple)):
                names.extend(_report_quantity_names(val, depth + 1))
            else:
                names.append(str(key))
        if not names:
            # {quantity_name: non-empty detail} style dictionaries
            for key, val in value.items():
                if isinstance(val, dict) and set(_norm_key(k) for k in val.keys()) <= {"error"}:
                    continue
                if val is not None:
                    names.append(str(key))
    elif isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, str) and item.strip():
                names.append(item.strip())
            elif isinstance(item, dict):
                found = False
                for key in ("name", "quantity", "report", "quantity_name", "label"):
                    for k, v in item.items():
                        if _norm_key(k) == key and isinstance(v, str) and v.strip():
                            names.append(v.strip())
                            found = True
                            break
                    if found:
                        break
                if not found:
                    names.extend(_report_quantity_names(item, depth + 1))
            elif item is not None and not isinstance(item, (int, float, bool)):
                names.append(str(item))
    return names


def _report_names_plausible(names: list[str]) -> bool:
    pattern = re.compile(r"(?i)(r_ac|rac|r\s*ac|loss|power|matrix|resistance|solid|ohmic|winding|copper|inductance|ohm|\bw\b|^\s*r\s*$|^\s*p\s*$|energy|terminal)")
    return any(isinstance(n, str) and pattern.search(n) for n in names)


def collect_solve_evidence(doc: Any, observed_frequency_count: int) -> dict[str, Any]:
    status_strings: list[dict[str, Any]] = []
    status_other: list[dict[str, Any]] = []
    executed_true: list[str] = []
    executed_false: list[str] = []
    conv_true: list[str] = []
    conv_false: list[str] = []
    passes_values: list[dict[str, Any]] = []
    report_entries: list[dict[str, Any]] = []
    report_counts: list[dict[str, Any]] = []
    count_entries: list[dict[str, Any]] = []
    claim_bools: list[str] = []
    claim_statuses: list[dict[str, Any]] = []
    solver_strings: list[str] = []
    solution_type_strings: list[str] = []
    postcheck_passed: list[str] = []
    postcheck_failed: list[str] = []

    for path, nk, value, _parent in _iter_entries(doc, max_depth=8):
        if _path_has(path[:-1], _SKIP_EVIDENCE_TOKENS):
            continue
        pstr = _path_str(path)
        if nk in _CLAIM_BOOL_KEYS and isinstance(value, bool):
            if value:
                claim_bools.append(pstr)
            continue
        if nk in {"hardware_release_status", "release_status"}:
            continue
        if nk in _STATUS_KEYS:
            if isinstance(value, str):
                status_strings.append({"path": pstr, "value": value, "class": _classify_status_text(value)})
                if _claims_verified_text(value):
                    claim_statuses.append({"path": pstr, "value": value})
            elif isinstance(value, bool):
                status_other.append({"path": pstr, "value": value})
            continue
        if nk in _EXECUTED_KEYS:
            if isinstance(value, bool):
                (executed_true if value else executed_false).append(pstr)
            elif _is_number(value) and value in (0, 1):
                (executed_true if value == 1 else executed_false).append(pstr)
            continue
        if nk in _POSTCHECK_KEYS and isinstance(value, dict):
            for name, item in value.items():
                if not isinstance(item, dict):
                    continue
                passed = item.get("passed", item.get("ok", item.get("pass")))
                if not isinstance(passed, bool):
                    continue
                item_key = _norm_key(name)
                item_path = f"{pstr}/{item_key}"
                (postcheck_passed if passed else postcheck_failed).append(item_path)
                if item_key in {"adaptive_mesh_converged", "mesh_converged", "solve_completed"}:
                    (conv_true if passed else conv_false).append(item_path)
            continue
        if nk in _WARNING_KEYS and isinstance(value, bool):
            # non-convergence warning present == True is negative evidence; absent == False is positive.
            (conv_false if value else conv_true).append(pstr)
            continue
        if nk in _CONVERGED_KEYS:
            if isinstance(value, bool):
                (conv_true if value else conv_false).append(pstr)
            continue
        if nk in _CONVERGENCE_CONTAINER_KEYS and isinstance(value, str):
            cls = _classify_status_text(value)
            if cls == "success":
                conv_true.append(pstr)
            elif cls in {"failure", "not_solved"}:
                conv_false.append(pstr)
            continue
        if nk in _PASSES_KEYS:
            if _is_number(value):
                passes_values.append({"path": pstr, "value": value})
                if _is_finite_number(value) and float(value) > 0:
                    conv_true.append(pstr)
                elif _is_finite_number(value) and float(value) <= 0:
                    conv_false.append(pstr)
            elif isinstance(value, (list, tuple)):
                passes_values.append({"path": pstr, "count": len(value)})
                if len(value) > 0:
                    conv_true.append(pstr + "[non_empty]")
            continue
        if nk in _REPORT_KEYS and isinstance(value, (list, tuple, dict, str)):
            names = _report_quantity_names(value)
            if names:
                report_entries.append({"path": pstr, "names": names[:12], "count": len(names)})
            continue
        if nk in _REPORT_COUNT_KEYS and _is_number(value):
            report_counts.append({"path": pstr, "value": value})
            continue
        if nk in _COUNT_KEYS and _is_number(value):
            if nk in {"n_points", "num_points"} and any(
                any(tok in anc for tok in ("mesh", "geometry", "modeler", "convergence_mesh")) for anc in path[:-2]
            ):
                continue
            count_entries.append({"path": pstr, "value": value})
            continue
        if nk in _SOLVER_KEYS:
            if isinstance(value, str) and value.strip():
                solver_strings.append(value.strip())
            elif isinstance(value, dict):
                for k2, v2 in value.items():
                    if _norm_key(k2) in {"name", "software", "product", "tool", "solver", "solver_name", "engine"} and isinstance(v2, str) and v2.strip():
                        solver_strings.append(v2.strip())
            continue
        if nk in _SOLUTION_TYPE_KEYS and isinstance(value, str) and value.strip():
            solution_type_strings.append(value.strip())
            continue

    # Status classification
    status_success = [s for s in status_strings if s["class"] == "success"]
    status_failure = [s for s in status_strings if s["class"] == "failure"]
    status_not_solved = [s for s in status_strings if s["class"] == "not_solved"]
    # Explicit executed=False on analyze/solve flags is failure/incomplete evidence.
    executed_ok = bool(executed_true) and not executed_false
    # Convergence
    convergence_ok = bool(conv_true)
    convergence_false = bool(conv_false)

    # Report quantities
    all_report_names: list[str] = []
    for entry in report_entries:
        all_report_names.extend(entry["names"])
    plausible_reports = _report_names_plausible(all_report_names)
    report_count_pos = any(_is_finite_number(e["value"]) and float(e["value"]) > 0 for e in report_counts)
    report_quantities_ok = bool(report_entries) and any(e["count"] > 0 for e in report_entries) and plausible_reports
    if not report_entries and report_count_pos:
        report_quantities_ok = True

    # Declared frequency count
    declared_counts = []
    for entry in count_entries:
        val = entry["value"]
        if _is_finite_number(val) and float(val) == int(val) and int(val) >= 0:
            declared_counts.append({"path": entry["path"], "value": int(val)})
        else:
            declared_counts.append({"path": entry["path"], "value": val, "invalid": True})

    claims_verified = bool(claim_bools) or bool(claim_statuses) or any(
        s["class"] == "success" and _claims_verified_text(s["value"]) for s in status_strings
    )

    # Composite evidence
    status_success_present = bool(status_success)
    status_failure_present = bool(status_failure) or bool(status_not_solved and not status_success)
    success_contradicted = bool(status_success) and (bool(executed_false) or bool(conv_false) or bool(status_failure))
    missing: list[str] = []
    if not status_success_present:
        missing.append("success status (solved/converged/completed)")
    if not executed_true:
        missing.append("explicit executed/analyze flag == true")
    if executed_false:
        missing.append("an executed/analyze flag is false")
    if not convergence_ok:
        missing.append("convergence/passes evidence")
    if convergence_false and not convergence_ok:
        missing.append("convergence flag indicates not converged")
    if not report_entries and not report_count_pos:
        missing.append("non-empty report quantities")
    elif not report_quantities_ok:
        missing.append("plausible report quantity names")
    if postcheck_failed:
        missing.append(f"all recorded postchecks passed (failed: {', '.join(postcheck_failed[:6])})")

    claim_problem = claims_verified and (
        bool(status_failure)
        or bool(executed_false)
        or bool(conv_false)
        or bool(postcheck_failed)
        or not status_success_present
    )
    if status_failure or claim_problem or (status_success_present and executed_false):
        evidence_state = "FAILED"
    elif status_success_present and executed_ok and convergence_ok and report_quantities_ok and not postcheck_failed:
        evidence_state = "COMPLETE"
    elif status_not_solved and not status_success:
        evidence_state = "NOT_SOLVED"
    elif (executed_false or (conv_false and not conv_true)) and not status_success:
        # Honest not-run/not-converged record without any success status: no solved result, but no false claim.
        evidence_state = "NOT_SOLVED"
    else:
        evidence_state = "INCOMPLETE"

    return {
        "claims_verified": claims_verified,
        "claim_sources": claim_bools + [c["path"] for c in claim_statuses],
        "status_strings": status_strings[:12],
        "status_success": bool(status_success),
        "status_failure": bool(status_failure),
        "status_not_solved": bool(status_not_solved),
        "executed_true": executed_true[:8],
        "executed_false": executed_false[:8],
        "executed_ok": executed_ok,
        "conv_true": conv_true[:8],
        "conv_false": conv_false[:8],
        "convergence_ok": convergence_ok,
        "passes": passes_values[:6],
        "postcheck_passed": postcheck_passed[:12],
        "postcheck_failed": postcheck_failed[:12],
        "report_quantities": all_report_names[:16],
        "report_quantities_ok": report_quantities_ok,
        "report_entries_count": len(report_entries),
        "declared_frequency_counts": declared_counts[:8],
        "observed_frequency_count": observed_frequency_count,
        "missing": missing,
        "state": evidence_state,
        "solver_strings": solver_strings[:6],
        "solution_type_strings": solution_type_strings[:6],
    }


_TIMESTAMP_KEYS = _nkeys(
    {
        "timestamp_utc",
        "timestamp",
        "solved_at_utc",
        "solved_at",
        "finished_at_utc",
        "finished_at",
        "started_at_utc",
        "started_at",
        "completed_at_utc",
        "completed_at",
        "generated_at_utc",
        "generated_at",
        "created_at_utc",
        "created_at",
        "run_timestamp_utc",
        "run_timestamp",
        "solve_timestamp_utc",
        "solve_timestamp",
        "date_utc",
        "time_utc",
        "run_at_utc",
        "run_time_utc",
    }
)


def _parse_timestamp(value: Any) -> tuple[bool, str | None, str | None]:
    if isinstance(value, bool) or value is None:
        return False, None, "timestamp is not a string or epoch number"
    if _is_number(value):
        v = float(value)
        if not math.isfinite(v):
            return False, None, "timestamp is not finite"
        if v > 1e11:  # milliseconds
            v = v / 1000.0
        if not (946684800.0 <= v <= 4102444800.0):  # 2000-01-01 .. 2100-01-01
            return False, None, f"epoch timestamp {value!r} outside 2000..2100"
        dt = datetime.fromtimestamp(v, tz=timezone.utc)
        return True, dt.isoformat(), None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return False, None, "empty timestamp string"
        candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            dt = datetime.fromisoformat(candidate)
        except Exception as exc:
            return False, None, f"not ISO-8601: {exc}"
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if not (2000 <= dt.year <= 2100):
            return False, None, f"timestamp year {dt.year} outside 2000..2100"
        return True, dt.astimezone(timezone.utc).isoformat(), None
    return False, None, f"unsupported timestamp type {type(value).__name__}"


def extract_timestamp(doc: Any) -> dict[str, Any]:
    best = None
    for path, nk, value, _parent in _iter_entries(doc, max_depth=6):
        if nk not in _TIMESTAMP_KEYS or _path_has(path[:-1], _SKIP_EVIDENCE_TOKENS):
            continue
        if isinstance(value, (dict, list)) or value is None:
            continue
        depth = sum(1 for tok in path if not tok.startswith("#"))
        score = (0 if "utc" in nk or "timestamp" in nk else 1, depth, len(path))
        if best is None or score < best[0]:
            best = (score, path, nk, value)
    if best is None:
        return {"present": False, "valid": False, "raw": None, "parsed_utc": None, "path": None, "error": "timestamp field not found"}
    _score, path, _nk, value = best
    ok, parsed, err = _parse_timestamp(value)
    return {"present": True, "valid": ok, "raw": value, "parsed_utc": parsed, "path": _path_str(path), "error": err}


def _cleanup_record_ok(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return len(value) > 0 and any(_nonempty(item) for item in value)
    if isinstance(value, dict):
        nonempty = {k: v for k, v in value.items() if _nonempty(v)}
        if not nonempty:
            return False
        if set(nonempty.keys()) <= {"cleaned"} and nonempty.get("cleaned") is False:
            return False
        return True
    return False


def extract_cleanup_record(doc: Any) -> dict[str, Any]:
    candidates = []
    for path, nk, value, _parent in _iter_entries(doc, max_depth=6):
        if "cleanup" not in nk and nk not in _nkeys({"raw_file_removal", "raw_files_removal", "raw_file_cleanup_log", "removed_raw_files"}):
            continue
        if _path_has(path[:-1], {"reference", "analytic", "analytical", "expected", "validation", "comparison"}):
            continue
        if not isinstance(value, (dict, list, str)):
            continue
        depth = len(path)
        priority = 0 if ("raw" in nk or "file" in nk) else 1
        candidates.append(((priority, depth), path, value))
    if not candidates:
        return {"present": False, "ok": False, "path": None, "record": None, "reason": "raw file cleanup record not found"}
    candidates.sort(key=lambda item: item[0])
    _score, path, value = candidates[0]
    ok = _cleanup_record_ok(value)
    reason = None
    if not ok:
        reason = "cleanup record field is empty or only reports cleaned=false without details"
    return {"present": True, "ok": ok, "path": _path_str(path), "record": _compact_for_observation(value, max_list=4), "reason": reason}


# ---------------------------------------------------------------------------
# Kind detection and structure cases (two foils)
# ---------------------------------------------------------------------------

_CASE_LIST_KEYS = _nkeys(
    {
        "cases",
        "structures",
        "configurations",
        "variants",
        "structure_cases",
        "spacing_cases",
        "parameter_sweep",
        "sweep_cases",
        "structure_variants",
        "spacing_variants",
    }
)


def _detect_kind(path: Path, doc: Any) -> str:
    texts = [path.stem, path.name]
    for _p, nk, value, _parent in _iter_entries(doc, max_depth=3):
        if nk in {"model_type", "model_kind", "model", "kind", "case_type", "geometry_type", "name", "case_name", "title", "design", "benchmark_id"} and isinstance(value, str):
            texts.append(value)
    blob = " ".join(texts).lower()
    if re.search(r"two[_\- ]?foils?|twofoil|two.*foils?|pair[_\- ]?of[_\- ]?foils|dual[_\- ]?foil|foil[_\- ]?pair", blob):
        return "two_foils"
    if re.search(r"block|eddy|single[_\- ]?conductor|slab", blob):
        return "block_eddy"
    return "unknown"


def _classify_auxiliary_record(path: Path, doc: dict[str, Any]) -> tuple[str, str] | None:
    """Identify non-result JSON files that may live beside the Maxwell result records.

    A session cleanup manifest or an exploratory derived probe record is not a
    Maxwell result with geometry/material/frequency sweep/solve evidence; it must
    be listed as UNVERIFIED (and must never claim VERIFIED) instead of being
    silently dropped or forced through geometry checks.
    """
    name = path.name.lower()
    keys = {_norm_key(k) for k in doc.keys()}
    results = doc.get("results")
    has_full_results = isinstance(results, list) and len(results) > 0 and any(isinstance(item, dict) for item in results)
    has_model_solve = isinstance(doc.get("model"), dict) and isinstance(doc.get("solve"), dict)
    if has_full_results or has_model_solve:
        return None
    manifest_keys = _nkeys(
        {"removed_workdirs", "removed_dirs", "cleanup_manifest", "session_manifest", "deleted_workdirs", "removed", "deleted_files"}
    )
    if "removed_workdirs" in keys or (("manifest" in name or "cleanup" in name) and bool(keys & manifest_keys)):
        return "cleanup_manifest", "session/cleanup manifest, not a Maxwell result record"
    record_type = None
    for key, value in doc.items():
        if _norm_key(key) in {"record_type", "artifact_type", "record_kind"} and isinstance(value, str) and value.strip():
            record_type = value.strip()
            break
    if record_type:
        low = record_type.lower()
        if any(tok in low for tok in ("manifest", "cleanup", "index", "catalog")):
            return "cleanup_manifest", f"manifest record_type={record_type!r}, not a Maxwell result record"
        if any(tok in low for tok in ("probe", "derived", "exploratory", "summary", "supplement", "comparison", "partial")):
            return "auxiliary_probe_record", f"auxiliary record_type={record_type!r} without full model/solve/results arrays"
    if ("manifest" in name or "index" in name) and not (keys & _nkeys({"status", "solve", "model", "results", "geometry"})):
        return "auxiliary_manifest", "auxiliary manifest/summary file, not a Maxwell result record"
    return None


def extract_cases(doc: Any) -> dict[str, Any]:
    best = None
    for path, nk, value, _parent in _iter_entries(doc, max_depth=4):
        if nk not in _CASE_LIST_KEYS or not isinstance(value, list) or len(value) < 2:
            continue
        if not all(isinstance(item, dict) for item in value):
            continue
        informative = 0
        for item in value:
            norm_keys = {_norm_key(k) for k in item.keys()}
            has_sweep = bool(norm_keys & _nkeys({"results", "frequency_points", "frequencies_hz", "sweep", "points", "per_frequency"}))
            has_geom = bool(norm_keys & _nkeys({"geometry", "spacing_m", "gap_m", "thickness_m", "spacing_mm", "gap_mm", "foil_spacing_m"}))
            if has_sweep or has_geom:
                informative += 1
        if informative < len(value):
            continue
        cand = (len(value), -len(path), path, value)
        if best is None or cand[:2] > best[:2]:
            best = cand
    if best is None:
        return {"path": None, "cases": []}
    return {"path": _path_str(best[2]), "cases": best[3]}


# ---------------------------------------------------------------------------
# Series helpers
# ---------------------------------------------------------------------------


def _amplitude_factor(convention: Any) -> tuple[float | None, str | None]:
    """Return (P / (I^2 R) factor, normalized convention).

    Maxwell AC Magnetic phasor excitations use peak amplitudes, so time-average
    power is 0.5 * I_peak^2 * R; an RMS convention uses 1.0 * I_rms^2 * R.
    """
    if not isinstance(convention, str) or not convention.strip():
        return 1.0, None  # conventional RMS relation when no convention is recorded
    low = convention.strip().lower()
    if "peak" in low:
        return 0.5, "peak"
    if "rms" in low:
        return 1.0, "rms"
    return None, low


def _build_series(records: list[dict[str, Any]], current_doc: Any, rdc_doc: Any, amp_doc: Any = None) -> list[dict[str, Any]]:
    series = []
    for rec in records:
        cur = rec["current_a"] if rec.get("current_present") else current_doc
        rdc = rec["r_dc_ohm"] if rec.get("rdc_present") else rdc_doc
        amp = rec.get("amplitude_convention") if rec.get("amp_present") else amp_doc
        rac = rec["r_ac_ohm"] if rec["rac_present"] else None
        derived = False
        if not rec["rac_present"] and rec["loss_present"] and _is_finite_number(rec["loss_w"]) and _is_finite_number(cur) and float(cur) > 0:
            factor, _norm = _amplitude_factor(amp)
            if factor and factor > 0:
                rac = float(rec["loss_w"]) / (factor * float(cur) ** 2)
                derived = True
        series.append(
            {
                "index": rec["index"],
                "frequency_hz": rec["frequency_hz"],
                "r_ac_ohm": rac,
                "r_ac_explicit": bool(rec["rac_present"]),
                "r_ac_derived": derived,
                "rac_key": rec.get("rac_key"),
                "loss_w": rec["loss_w"] if rec["loss_present"] else None,
                "loss_explicit": bool(rec["loss_present"]),
                "current_a": cur,
                "r_dc_ohm": rdc,
                "rdc_explicit": bool(rec.get("rdc_present")) or bool(rdc is not None),
                "amplitude_convention": amp,
            }
        )
    return series


def _finite_freq(value: Any) -> bool:
    return _is_finite_number(value) and float(value) >= 0.0


def _ordered_finite(series: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    if all(_finite_freq(item["frequency_hz"]) for item in series):
        return sorted(series, key=lambda item: float(item["frequency_hz"])), True
    return list(series), False


# ---------------------------------------------------------------------------
# Check builder and per-file validator
# ---------------------------------------------------------------------------


def _check(cid: str, status: str, observed: Any, threshold: Any, *, required: bool = True) -> dict[str, Any]:
    return {
        "id": cid,
        "required": bool(required),
        "status": status,
        "observed": _compact_for_observation(observed, max_list=6),
        "threshold": threshold,
    }


def _check_problems(check: dict[str, Any]) -> list[str]:
    status = check["status"]
    if status == "PASS":
        return []
    obs = check["observed"]
    summary = ""
    if isinstance(obs, dict):
        for key in ("reason", "issues", "missing", "message", "error"):
            if key in obs and obs[key]:
                summary = f" ({obs[key]})"
                break
        if not summary:
            summary = f" ({json.dumps(obs, ensure_ascii=False, default=str)[:240]})"
    elif obs is not None:
        summary = f" ({obs})"
    return [f"{check['id']} {status}: threshold={check['threshold']}{summary}"]


def validate_file(
    path: Path,
    *,
    dc_tol: float = DEFAULT_DC_REL_TOL,
    slab_tol: float = DEFAULT_SLAB_REL_TOL,
    loss_tol: float = DEFAULT_LOSS_CONSISTENCY_TOL,
    monotonic_tol: float = DEFAULT_MONOTONIC_TOL,
    structure_tol: float = DEFAULT_STRUCTURE_TOL,
) -> dict[str, Any]:
    raw_bytes = path.read_bytes()
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    result: dict[str, Any] = {
        "file": path.name,
        "path": str(path),
        "sha256": sha256,
        "bytes": len(raw_bytes),
        "kind": None,
        "status": "FAILED",
        "checks": [],
        "comparison": {"status": "UNVERIFIED", "reason": "not evaluated"},
        "problems": [],
    }
    checks: list[dict[str, Any]] = result["checks"]

    def finish() -> dict[str, Any]:
        hard_fail = any(c["status"] == "FAIL" for c in checks)
        req_unverified = any(c["status"] == "UNVERIFIED" and c["required"] for c in checks)
        if hard_fail:
            file_status = "FAILED"
        elif req_unverified:
            file_status = "UNVERIFIED"
        else:
            file_status = "VERIFIED"
        result["status"] = file_status
        problems: list[str] = []
        for c in checks:
            problems.extend(_check_problems(c))
        result["problems"] = problems
        return result

    # --- Parse ------------------------------------------------------------
    try:
        text = raw_bytes.decode("utf-8-sig")
        doc = json.loads(text)
        parse_ok = True
        parse_error = None
    except Exception as exc:  # noqa: BLE001
        doc = None
        parse_ok = False
        parse_error = f"{type(exc).__name__}: {exc}"
    checks.append(
        _check(
            "json_parse",
            "PASS" if parse_ok and isinstance(doc, dict) else "FAIL",
            {"valid_json": parse_ok, "is_object": isinstance(doc, dict), "error": parse_error},
            "valid JSON object",
        )
    )
    if not parse_ok or not isinstance(doc, dict):
        result["comparison"] = {"status": "UNVERIFIED", "reason": "input is not a valid JSON object"}
        return finish()

    kind = _detect_kind(path, doc)
    result["kind"] = kind

    auxiliary = _classify_auxiliary_record(path, doc)
    if auxiliary is not None:
        role, reason = auxiliary
        claim_sources: list[str] = []
        for aux_path, aux_nk, aux_value, _aux_parent in _iter_entries(doc, max_depth=6):
            if _path_has(aux_path[:-1], _SKIP_EVIDENCE_TOKENS):
                continue
            if aux_nk in _CLAIM_BOOL_KEYS and aux_value is True:
                claim_sources.append(_path_str(aux_path))
            elif aux_nk in _STATUS_KEYS and isinstance(aux_value, str) and _claims_verified_text(aux_value):
                claim_sources.append(f"{_path_str(aux_path)}={aux_value}")
        result["kind"] = "auxiliary"
        result["artifact_role"] = role
        checks.append(
            _check(
                "artifact_role",
                "UNVERIFIED",
                {"role": role, "reason": reason, "record_type": doc.get("record_type"), "status": doc.get("status")},
                "full Maxwell result record with model geometry, material, frequency sweep, solve evidence and loss/R_ac",
                required=False,
            )
        )
        ts_aux = extract_timestamp(doc)
        if ts_aux["present"]:
            checks.append(
                _check(
                    "timestamp",
                    "PASS" if ts_aux["valid"] else "UNVERIFIED",
                    {"present": True, "raw": ts_aux["raw"], "parsed_utc": ts_aux["parsed_utc"], "path": ts_aux["path"], "error": ts_aux["error"]},
                    "parseable ISO-8601 timestamp for auxiliary record",
                    required=False,
                )
            )
        cleanup_aux = extract_cleanup_record(doc)
        if cleanup_aux["present"]:
            checks.append(
                _check(
                    "raw_file_cleanup_record",
                    "PASS" if cleanup_aux["ok"] else "UNVERIFIED",
                    {"present": True, "path": cleanup_aux["path"], "record": cleanup_aux["record"], "reason": cleanup_aux["reason"]},
                    "non-empty raw-file cleanup/retention record for auxiliary record",
                    required=False,
                )
            )
        checks.append(
            _check(
                "auxiliary_no_verified_claim",
                "FAIL" if claim_sources else "PASS",
                {"claims_verified": bool(claim_sources), "claim_sources": claim_sources[:4]},
                "auxiliary/non-result record must not claim VERIFIED/verified_live",
                required=True,
            )
        )
        result["status"] = "FAILED" if claim_sources else "UNVERIFIED"
        result["comparison"] = {
            "status": "UNVERIFIED",
            "reason": "auxiliary record (not a full Maxwell result); no analytic comparison or trend fabricated",
        }
        result["problems"] = [f"artifact_role UNVERIFIED: {role} ({reason})"]
        if claim_sources:
            result["problems"].append(f"auxiliary_no_verified_claim FAIL: {claim_sources[:4]}")
        return result

    geom = extract_geometry(doc)
    mat = extract_material(doc)
    conv = resolve_boundary_convention(doc)
    scope = dict(resolve_quantity_scope(doc))
    cases_info = extract_cases(doc)

    extraction = extract_frequency_records(doc)
    records = extraction["records"]
    source_note = extraction["source"]
    explicit_freqs = extraction["explicit_frequencies"]
    if not records and kind == "two_foils" and cases_info["cases"]:
        # Fall back to the first structural case for the main evidence/numeric checks.
        case0 = cases_info["cases"][0]
        case_extraction = extract_frequency_records(case0)
        records = case_extraction["records"]
        source_note = "first_case" if records else None
        explicit_freqs = None
        result.setdefault("notes", []).append("top-level frequency table absent; main checks use first structural case")

    # For two foils, the extracted R_ac field name itself records the quantity scope
    # (r_ac_per_foil_ohm vs r_ac_total_ohm).  Use it when explicit scope metadata is absent,
    # and flag a conflict if metadata and field name disagree.
    if kind == "two_foils":
        rac_keys = {r.get("rac_key") for r in records if r.get("rac_present") and r.get("rac_key")}
        inferred_scope = None
        inferred_source = None
        if rac_keys == {"r_ac_per_foil_ohm"}:
            inferred_scope, inferred_source = "per_foil", "results field r_ac_per_foil_ohm"
        elif rac_keys == {"r_ac_total_ohm"}:
            inferred_scope, inferred_source = "pair", "results field r_ac_total_ohm (total for two foils)"
        if inferred_scope is not None:
            if scope["scope"] and scope["scope"] != inferred_scope:
                scope.update(scope=None, source=None, reason="conflicting R_ac scope: metadata says %s, results field implies %s" % (scope["scope"], inferred_scope))
            elif not scope["scope"]:
                scope.update(scope=inferred_scope, source=inferred_source, reason=None)

    current_doc_info = _extract_doc_scalar(doc, _CURRENT_ITEM_SPECS)
    rdc_doc_info = _extract_doc_scalar(doc, _RDC_ITEM_SPECS)
    amp_doc_info = _extract_doc_scalar(doc, _AMPLITUDE_CONVENTION_SPECS)
    current_doc = current_doc_info["value"] if current_doc_info["present"] else None
    rdc_doc = rdc_doc_info["value"] if rdc_doc_info["present"] else None
    amp_doc = amp_doc_info["value"] if amp_doc_info["present"] else None

    series = _build_series(records, current_doc, rdc_doc, amp_doc)
    ordered, order_ok = _ordered_finite(series)

    # --- Required fields --------------------------------------------------
    geom_obs = _geometry_observation(geom)
    checks.append(
        _check(
            "field_geometry",
            "PASS" if geom["present"] else "FAIL",
            geom_obs if geom["present"] else {"found": {}, "reason": "no geometry dimensions found"},
            "geometry with positive finite dimensions (thickness/width/length; SI metres or explicit unit suffix)",
        )
    )
    valid_geom = geom["present"] and not geom["issues"]
    checks.append(
        _check(
            "geometry_valid",
            "PASS" if valid_geom else "FAIL",
            {"issues": geom["issues"][:10], "n_issues": len(geom["issues"]), "found": geom_obs["found"]},
            "all geometry dimensions finite, > 0 and <= 10 m; no conflicting duplicates",
        )
    )

    mat_present = mat["present"]
    checks.append(
        _check(
            "field_materials",
            "PASS" if mat_present else "FAIL",
            {"source": mat["source"], "name": mat["name"]} if mat_present else {"reason": "no material field found"},
            "material specification present (name and/or conductivity/resistivity)",
        )
    )
    props_status = mat["property_status"]
    if props_status == "INVALID":
        mat_check_status = "FAIL"
    elif props_status in {"OK", "FALLBACK_COPPER"}:
        mat_check_status = "PASS"
    else:
        mat_check_status = "UNVERIFIED"
    checks.append(
        _check(
            "material_properties",
            mat_check_status,
            {
                "property_status": props_status,
                "name": mat["name"],
                "rho_ohm_m": _round_sig(mat["rho_ohm_m"], 8) if mat["rho_ohm_m"] is not None else None,
                "sigma_s_per_m": _round_sig(mat["sigma_s_per_m"], 8) if mat["sigma_s_per_m"] is not None else None,
                "mu_r": mat["mu_r"],
                "rho_source": mat["rho_source"],
                "issues": mat["issues"][:6],
            },
            "numeric conductivity/resistivity finite, positive, reciprocal-consistent and conductor-plausible (or copper fallback at stated temperature)",
        )
    )

    have_frequencies = bool(records) and any(r["frequency_present"] for r in records)
    checks.append(
        _check(
            "field_frequencies",
            "PASS" if have_frequencies else "FAIL",
            {
                "n_rows": len(records),
                "source": source_note,
                "explicit_frequency_list": None
                if explicit_freqs is None
                else {"path": explicit_freqs["path"], "count": explicit_freqs["count"]},
                "frequency_range_hz": [
                    _round_sig(min((float(r["frequency_hz"]) for r in records if _is_finite_number(r["frequency_hz"])), default=None)),
                    _round_sig(max((float(r["frequency_hz"]) for r in records if _is_finite_number(r["frequency_hz"])), default=None)),
                ]
                if have_frequencies
                else None,
            }
            if have_frequencies
            else {"reason": "no frequency list found", "source": source_note},
            "frequency list present (>= 2 finite positive points)",
        )
    )

    have_results = bool(records) and any(r["rac_present"] or r["loss_present"] for r in records)
    checks.append(
        _check(
            "field_results",
            "PASS" if have_results else "FAIL",
            {
                "n_rows": len(records),
                "rows_with_r_ac": sum(1 for r in records if r["rac_present"]),
                "rows_with_loss": sum(1 for r in records if r["loss_present"]),
                "source": source_note,
                "source_path": extraction["path"],
            }
            if have_results
            else {"reason": "no loss or R_ac values found", "source": source_note},
            "loss or R_ac values present for each frequency point",
        )
    )

    # --- Numeric finite / positive ---------------------------------------
    numeric_issues: list[str] = []
    for rec in records:
        idx = rec["index"]
        if not rec["frequency_present"]:
            numeric_issues.append(f"row[{idx}]: frequency missing")
        else:
            f = rec["frequency_hz"]
            if not _is_number(f):
                numeric_issues.append(f"row[{idx}]: frequency={f!r} is not numeric")
            elif not math.isfinite(float(f)):
                numeric_issues.append(f"row[{idx}]: frequency={f!r} is not finite")
            elif float(f) < 0.0:
                numeric_issues.append(f"row[{idx}]: frequency={f!r} is negative")
        if not rec["rac_present"] and not rec["loss_present"]:
            numeric_issues.append(f"row[{idx}]: neither R_ac nor loss present")
        if rec["rac_present"]:
            v = rec["r_ac_ohm"]
            if not _is_number(v):
                numeric_issues.append(f"row[{idx}]: R_ac={v!r} is not numeric")
            elif not math.isfinite(float(v)):
                numeric_issues.append(f"row[{idx}]: R_ac={v!r} is not finite")
            elif float(v) <= 0.0:
                numeric_issues.append(f"row[{idx}]: R_ac={v!r} must be > 0")
        if rec["loss_present"]:
            v = rec["loss_w"]
            if not _is_number(v):
                numeric_issues.append(f"row[{idx}]: loss={v!r} is not numeric")
            elif not math.isfinite(float(v)):
                numeric_issues.append(f"row[{idx}]: loss={v!r} is not finite")
            elif float(v) <= 0.0:
                numeric_issues.append(f"row[{idx}]: loss={v!r} must be > 0")
        if rec.get("current_present"):
            v = rec["current_a"]
            if not _is_finite_number(v) or float(v) <= 0.0:
                numeric_issues.append(f"row[{idx}]: current={v!r} must be finite and > 0")
        if rec.get("rdc_present"):
            v = rec["r_dc_ohm"]
            if not _is_finite_number(v) or float(v) <= 0.0:
                numeric_issues.append(f"row[{idx}]: R_dc={v!r} must be finite and > 0")
    if current_doc_info["present"]:
        v = current_doc_info["value"]
        if not _is_finite_number(v) or float(v) <= 0.0:
            numeric_issues.append(f"current ({current_doc_info['path']})={v!r} must be finite and > 0")
    if rdc_doc_info["present"]:
        v = rdc_doc_info["value"]
        if not _is_finite_number(v) or float(v) <= 0.0:
            numeric_issues.append(f"R_dc ({rdc_doc_info['path']})={v!r} must be finite and > 0")

    checks.append(
        _check(
            "numeric_finite_positive",
            "PASS" if not numeric_issues else "FAIL",
            {"issues": numeric_issues[:10], "n_issues": len(numeric_issues)}
            if numeric_issues
            else {
                "n_points": len(records),
                "all_finite_positive": True,
                "r_ac_or_loss_finite": True,
            },
            "all frequencies, R_ac/loss (and any R_dc/current) finite; frequencies >= 0; R_ac/loss/current/R_dc > 0",
        )
    )

    # --- Frequencies validity / counts ------------------------------------
    valid_freqs = [float(r["frequency_hz"]) for r in records if _finite_freq(r["frequency_hz"])]
    duplicate_freqs = len(set(valid_freqs)) != len(valid_freqs)
    sorted_flag = valid_freqs == sorted(valid_freqs)
    freq_ok = bool(valid_freqs) and len(valid_freqs) == len(records) and not duplicate_freqs
    checks.append(
        _check(
            "frequencies_valid",
            "PASS" if freq_ok else "FAIL",
            {
                "n_frequencies": len(valid_freqs),
                "duplicates": duplicate_freqs,
                "ascending": sorted_flag,
                "note": None if sorted_flag else "not ascending in file; sorted for analysis",
            },
            "distinct finite non-negative frequencies covering every result row",
        )
    )

    solve = collect_solve_evidence(doc, len(records))
    declared_counts = solve["declared_frequency_counts"]
    count_problem = None
    if declared_counts:
        bad = [c for c in declared_counts if c.get("invalid") or c["value"] != len(records)]
        if bad:
            count_problem = f"declared count(s) {bad} do not match observed {len(records)}"
    count_ok = len(records) >= 2 and count_problem is None
    checks.append(
        _check(
            "frequency_point_count",
            "PASS" if count_ok else "FAIL",
            {
                "observed": len(records),
                "declared": declared_counts if declared_counts else None,
                "problem": count_problem,
            },
            ">= 2 frequency points; any declared solved-count field equals observed count",
        )
    )

    if source_note == "first_case" or explicit_freqs is None:
        freq_list_ok = True
        freq_list_obs = {"explicit_frequency_list": None if explicit_freqs is None else {"path": explicit_freqs["path"], "count": explicit_freqs["count"]}, "n_rows": len(records)}
    else:
        freq_list_ok = explicit_freqs["count"] == len(records)
        freq_list_obs = {
            "explicit_frequency_list": {"path": explicit_freqs["path"], "count": explicit_freqs["count"]},
            "n_rows": len(records),
            "match": freq_list_ok,
        }
    checks.append(
        _check(
            "frequency_list_consistency",
            "PASS" if freq_list_ok else "FAIL",
            freq_list_obs,
            "explicit frequency list length equals number of result rows",
        )
    )

    # --- Solve evidence checks -------------------------------------------
    status_field_present = bool(solve["status_strings"]) or bool(solve["executed_true"] or solve["executed_false"]) or bool(solve["conv_true"] or solve["conv_false"]) or bool(solve["passes"])
    checks.append(
        _check(
            "field_solve_status",
            "PASS" if status_field_present else "FAIL",
            {
                "status_fields": solve["status_strings"][:6],
                "executed_true": solve["executed_true"][:4],
                "executed_false": solve["executed_false"][:4],
                "executed_ok": solve["executed_ok"],
                "convergence_ok": solve["convergence_ok"],
                "conv_true": solve["conv_true"][:4],
                "conv_false": solve["conv_false"][:4],
                "passes": solve["passes"][:4],
                "report_quantities": solve["report_quantities"][:8],
                "declared_frequency_counts": solve["declared_frequency_counts"],
                "claims_verified": solve["claims_verified"],
            }
            if status_field_present
            else {"reason": "no solve status, executed flag or convergence fields found"},
            "solve status/execution/convergence fields present",
        )
    )

    evidence_state = solve["state"]
    claims_verified = solve["claims_verified"]
    evidence_obs = {
        "state": evidence_state,
        "claims_verified": claims_verified,
        "claim_sources": solve["claim_sources"][:6],
        "statuses": [{"path": s["path"], "value": s["value"], "class": s["class"]} for s in solve["status_strings"][:6]],
        "executed_true": solve["executed_true"][:4],
        "executed_false": solve["executed_false"][:4],
        "conv_true": solve["conv_true"][:4],
        "conv_false": solve["conv_false"][:4],
        "report_quantities": solve["report_quantities"][:12],
        "report_quantities_ok": solve["report_quantities_ok"],
        "postcheck_passed": solve["postcheck_passed"][:8],
        "postcheck_failed": solve["postcheck_failed"][:8],
        "missing": solve["missing"],
        "observed_frequency_count": len(records),
    }
    if evidence_state == "COMPLETE":
        ev_status = "PASS"
    elif evidence_state == "FAILED" or claims_verified:
        ev_status = "FAIL"
    else:
        ev_status = "UNVERIFIED"
    checks.append(
        _check(
            "solve_evidence",
            ev_status,
            evidence_obs,
            "objective solved evidence: success status + executed flag true + convergence/passes evidence + non-empty plausible report quantities + >= 2 result points",
        )
    )

    claim_status = "PASS"
    if claims_verified and evidence_state != "COMPLETE":
        claim_status = "FAIL"
    checks.append(
        _check(
            "claim_consistency",
            claim_status,
            {
                "claims_verified": claims_verified,
                "claim_sources": solve["claim_sources"][:6],
                "evidence_state": evidence_state,
                "missing_evidence": solve["missing"],
            },
            "self-reported VERIFIED/verified_live requires complete objective solve evidence",
        )
    )

    # --- Solver identity (optional but must not be wrong) ------------------
    solver_strings = solve["solver_strings"]
    solution_types = solve["solution_type_strings"]
    identity_issues = []
    for text_val in solver_strings:
        low = text_val.lower()
        if not any(tok in low for tok in ("maxwell", "aedt", "ansys")):
            identity_issues.append(f"solver={text_val!r} is not Ansys Maxwell/AEDT")
    for text_val in solution_types:
        low = text_val.lower()
        if not any(tok in low for tok in ("eddy", "ac magnetic", "ac_magnetic", "acmagnetic", "eddycurrent")):
            identity_issues.append(f"solution_type={text_val!r} is not EddyCurrent/AC Magnetic")
    if identity_issues:
        identity_status = "FAIL"
    elif solver_strings and solution_types:
        identity_status = "PASS"
    else:
        identity_status = "UNVERIFIED"
    checks.append(
        _check(
            "solver_identity",
            identity_status,
            {
                "solver": solver_strings[:4],
                "solution_type": solution_types[:4],
                "issues": identity_issues,
                "note": None if identity_status != "UNVERIFIED" else "solver name and/or solution_type not recorded",
            },
            "if recorded: solver is Ansys Maxwell/AEDT and solution_type is EddyCurrent/AC Magnetic",
            required=False,
        )
    )

    # --- Timestamp & cleanup record ----------------------------------------
    ts = extract_timestamp(doc)
    checks.append(
        _check(
            "timestamp",
            "PASS" if ts["present"] and ts["valid"] else "FAIL",
            {"present": ts["present"], "raw": ts["raw"], "parsed_utc": ts["parsed_utc"], "path": ts["path"], "error": ts["error"]},
            "parseable ISO-8601 timestamp (or epoch seconds in 2000..2100) recorded",
        )
    )
    cleanup = extract_cleanup_record(doc)
    checks.append(
        _check(
            "raw_file_cleanup_record",
            "PASS" if cleanup["present"] and cleanup["ok"] else "FAIL",
            {"present": cleanup["present"], "path": cleanup["path"], "record": cleanup["record"], "reason": cleanup["reason"]},
            "non-empty raw-file cleanup/retention record (object/list/string with details)",
        )
    )

    # ------------------------------------------------------------------
    # Analytic mapping and arithmetic checks
    # ------------------------------------------------------------------
    thickness = geom["thickness_m"]
    width = geom["width_m"]
    length = geom["length_m"]
    rho = mat["rho_ohm_m"] if props_status in {"OK", "FALLBACK_COPPER"} else None
    mu_r = float(mat["mu_r"]) if _is_finite_number(mat["mu_r"]) and float(mat["mu_r"]) > 0 else 1.0

    analytic_geometry_ok = thickness is not None and width is not None and length is not None
    geometry_reason = None
    if not analytic_geometry_ok:
        missing = [name for name, v in (("thickness", thickness), ("width", width), ("length", length)) if v is None]
        geometry_reason = f"explicit geometry dimensions missing/unusable for analytic mapping: {missing}"
        if geom.get("unordered_sizes_m") is not None:
            geometry_reason += " (unordered size list present; orientation ambiguous)"
    material_reason = None if rho is not None else f"material rho unavailable (property_status={props_status})"

    rdc_analytic = None
    scope_factor = None
    scope_reason = None
    if kind == "two_foils":
        if scope["scope"] == "per_foil":
            scope_factor = 1.0
        elif scope["scope"] == "pair":
            scope_factor = 2.0
        else:
            scope_reason = scope["reason"]
    else:
        scope_factor = 1.0

    if analytic_geometry_ok and rho is not None and scope_factor is not None:
        rdc_analytic = analytic_dc_resistance_ohm(rho, float(length), float(width), float(thickness)) * scope_factor

    # Map series by index for lookup
    series_by_index = {item["index"]: item for item in series}

    def _finite_series_r_ac() -> bool:
        return bool(ordered) and all(
            _is_finite_number(item["r_ac_ohm"]) and float(item["r_ac_ohm"]) > 0 for item in ordered
        )

    # --- DC / low-frequency analytic check --------------------------------
    dc_check_required = False
    dc_obs: dict[str, Any] = {}
    dc_status = "UNVERIFIED"
    if rdc_analytic is None:
        dc_obs = {"reason": "analytic R_dc not computable", "geometry_reason": geometry_reason, "material_reason": material_reason, "scope_reason": scope_reason}
    else:
        # Explicit reported R_dc (first record with rdc_present or doc-level)
        reported_rdc = None
        reported_rdc_source = None
        for item in ordered:
            if item.get("rdc_explicit") and _is_finite_number(item.get("r_dc_ohm")):
                reported_rdc = float(item["r_dc_ohm"])
                reported_rdc_source = "per_frequency_record"
                break
        if reported_rdc is None and rdc_doc_info["present"] and _is_finite_number(rdc_doc):
            reported_rdc = float(rdc_doc)
            reported_rdc_source = rdc_doc_info["path"]
        if reported_rdc is not None:
            rel = abs(reported_rdc - rdc_analytic) / rdc_analytic
            dc_status = "PASS" if rel <= dc_tol else "FAIL"
            dc_obs = {
                "source": "reported_r_dc",
                "reported_path": reported_rdc_source,
                "reported_r_dc_ohm": _round_sig(reported_rdc, 8),
                "analytic_r_dc_ohm": _round_sig(rdc_analytic, 8),
                "relative_error": _round_sig(rel, 6),
                "n_points_checked": 1,
            }
        elif _finite_series_r_ac():
            zero_pts = [item for item in ordered if float(item["frequency_hz"]) == 0.0]
            low = zero_pts[0] if zero_pts else ordered[0]
            f_low = float(low["frequency_hz"])
            delta_low = (float(thickness) / skin_depth_m(f_low, rho, mu_r)) if f_low > 0 else 0.0
            obs_val = float(low["r_ac_ohm"])
            if f_low == 0.0 or (geometry_reason is None and delta_low <= LOW_FREQ_DELTA_LIMIT):
                rel = abs(obs_val - rdc_analytic) / rdc_analytic
                dc_status = "PASS" if rel <= dc_tol else "FAIL"
                dc_obs = {
                    "source": "dc_point" if f_low == 0.0 else "low_frequency_point",
                    "frequency_hz": _round_sig(f_low, 8),
                    "delta_thickness_over_skin_depth": _round_sig(delta_low, 6) if f_low > 0 else 0.0,
                    "observed_r_ac_ohm": _round_sig(obs_val, 8),
                    "analytic_r_dc_ohm": _round_sig(rdc_analytic, 8),
                    "relative_error": _round_sig(rel, 6),
                    "n_points_checked": 1,
                }
            else:
                dc_obs = {
                    "reason": "no DC point / reported R_dc and lowest frequency point is not in the low-frequency regime (Delta > 0.5)",
                    "lowest_frequency_hz": _round_sig(f_low, 8),
                    "delta_thickness_over_skin_depth": _round_sig(delta_low, 6),
                    "analytic_r_dc_ohm": _round_sig(rdc_analytic, 8),
                }
        else:
            dc_obs = {"reason": "no finite R_ac series (or reported R_dc) available for DC comparison", "analytic_r_dc_ohm": _round_sig(rdc_analytic, 8)}
    checks.append(
        _check(
            "dc_analytic_resistance",
            dc_status,
            dc_obs,
            f"relative error <= {dc_tol:.3f} between FE R_dc/low-frequency R_ac and analytic rho*length/(width*thickness){' * scope_factor' if kind == 'two_foils' else ''}",
            required=dc_check_required,
        )
    )

    # --- Monotonic R_ac / loss with frequency ------------------------------
    def _monotonic_status(items: list[dict[str, Any]], value_key: str, label: str) -> tuple[str, dict[str, Any]]:
        usable = [it for it in sorted(items, key=lambda x: float(x["frequency_hz"])) if _finite_freq(it["frequency_hz"]) and _is_finite_number(it[value_key])]
        if len(usable) < 2:
            return "UNVERIFIED", {"reason": f"fewer than 2 finite {label} points"}
        violations = []
        ratios = []
        for prev, nxt in zip(usable[:-1], usable[1:]):
            v0 = float(prev[value_key])
            v1 = float(nxt[value_key])
            ratio = v1 / v0
            ratios.append(_round_sig(ratio, 6))
            if v1 < v0 * (1.0 - monotonic_tol):
                violations.append(
                    {
                        "from_frequency_hz": _round_sig(prev["frequency_hz"], 8),
                        "to_frequency_hz": _round_sig(nxt["frequency_hz"], 8),
                        "from_value": _round_sig(v0, 8),
                        "to_value": _round_sig(v1, 8),
                        "ratio": _round_sig(ratio, 6),
                    }
                )
        if violations:
            return "FAIL", {"quantity": label, "violations": violations[:6], "n_violations": len(violations), "ratios": ratios[:12]}
        return "PASS", {
            "quantity": label,
            "n_points": len(usable),
            "min_ratio": _round_sig(min(ratios), 6),
            "max_ratio": _round_sig(max(ratios), 6),
            "ratios": ratios[:12],
        }

    if _finite_series_r_ac():
        mon_status, mon_obs = _monotonic_status(ordered, "r_ac_ohm", "R_ac_ohm")
        mon_threshold = f"non-decreasing with frequency (tolerance {monotonic_tol:.3f} relative)"
        mon_required = True
    elif ordered and all(_is_finite_number(it["loss_w"]) for it in ordered):
        mon_status, mon_obs = _monotonic_status(ordered, "loss_w", "loss_w")
        mon_threshold = f"non-decreasing with frequency when only loss is reported (tolerance {monotonic_tol:.3f} relative)"
        mon_required = True
    else:
        mon_status, mon_obs = "UNVERIFIED", {"reason": "no finite R_ac or loss series available"}
        mon_threshold = "R_ac (or loss) non-decreasing with frequency"
        mon_required = True
    checks.append(_check("resistance_monotonic_vs_frequency", mon_status, mon_obs, mon_threshold, required=mon_required))

    # explicit loss trend (adds tamper detection and two-foil loss trend)
    if ordered and all(_is_finite_number(it["loss_w"]) for it in ordered):
        loss_trend_status, loss_trend_obs = _monotonic_status(ordered, "loss_w", "loss_w")
        loss_trend_obs["note"] = None if order_ok else "sorted by frequency for analysis"
    else:
        loss_trend_status, loss_trend_obs = "UNVERIFIED", {"reason": "explicit loss series absent or non-finite"}
    checks.append(
        _check(
            "loss_trend_vs_frequency",
            loss_trend_status,
            loss_trend_obs,
            f"loss non-decreasing with frequency (tolerance {monotonic_tol:.3f} relative)",
            required=False,
        )
    )

    # --- R_ac floor vs DC ---------------------------------------------------
    floor_ref = None
    floor_ref_source = None
    reported_rdc_for_floor = None
    for item in ordered:
        if item.get("rdc_explicit") and _is_finite_number(item.get("r_dc_ohm")):
            reported_rdc_for_floor = float(item["r_dc_ohm"])
            break
    if reported_rdc_for_floor is None and rdc_doc_info["present"] and _is_finite_number(rdc_doc):
        reported_rdc_for_floor = float(rdc_doc)
    if kind == "two_foils":
        if reported_rdc_for_floor is not None:
            floor_ref, floor_ref_source = reported_rdc_for_floor, "reported_r_dc"
        else:
            floor_ref = None
    else:
        if reported_rdc_for_floor is not None:
            floor_ref, floor_ref_source = reported_rdc_for_floor, "reported_r_dc"
        elif rdc_analytic is not None:
            floor_ref, floor_ref_source = rdc_analytic, "analytic_r_dc"
    if floor_ref is None or not _finite_series_r_ac():
        floor_status = "UNVERIFIED"
        floor_obs = {"reason": "no common R_dc reference or finite R_ac series", "r_dc_reference_source": floor_ref_source}
    else:
        ratios = [float(it["r_ac_ohm"]) / floor_ref for it in ordered]
        min_ratio = min(ratios)
        if min_ratio < 1.0 - R_AC_FLOOR_TOL:
            floor_status = "FAIL"
            worst = min(ordered, key=lambda it: float(it["r_ac_ohm"]))
            floor_obs = {
                "r_dc_reference_ohm": _round_sig(floor_ref, 8),
                "r_dc_reference_source": floor_ref_source,
                "min_r_ac_over_r_dc": _round_sig(min_ratio, 6),
                "worst_frequency_hz": _round_sig(worst["frequency_hz"], 8),
                "observed_r_ac_ohm": _round_sig(worst["r_ac_ohm"], 8),
            }
        else:
            floor_status = "PASS"
            floor_obs = {
                "r_dc_reference_ohm": _round_sig(floor_ref, 8),
                "r_dc_reference_source": floor_ref_source,
                "min_r_ac_over_r_dc": _round_sig(min_ratio, 6),
                "max_r_ac_over_r_dc": _round_sig(max(ratios), 6),
            }
    checks.append(
        _check(
            "resistance_not_below_dc",
            floor_status,
            floor_obs,
            f"R_ac(f) >= (1 - {R_AC_FLOOR_TOL:.2f}) * R_dc for every frequency point",
            required=False,
        )
    )

    # --- Loss vs R_ac consistency ------------------------------------------
    if kind == "two_foils":
        lr_status = "UNVERIFIED"
        lr_obs = {"reason": "loss vs R_ac consistency is not evaluated for two-foil records (total loss vs per-foil/pair R_ac mapping left unchecked here)"}
    else:
        lr_points = []
        for item in ordered:
            if not (item.get("r_ac_explicit") and item.get("loss_explicit") and _is_finite_number(item.get("r_ac_ohm")) and _is_finite_number(item.get("loss_w"))):
                continue
            cur = item.get("current_a")
            if not (_is_finite_number(cur) and float(cur) > 0):
                continue
            amp_factor, amp_norm = _amplitude_factor(item.get("amplitude_convention"))
            if amp_factor is None:
                lr_points.append({"frequency_hz": _round_sig(item["frequency_hz"], 8), "unrecognized_amplitude_convention": item.get("amplitude_convention")})
                continue
            expected = amp_factor * float(cur) ** 2 * float(item["r_ac_ohm"])
            observed_loss = float(item["loss_w"])
            rel = abs(observed_loss - expected) / max(abs(expected), abs(observed_loss), 1e-300)
            lr_points.append(
                {
                    "frequency_hz": _round_sig(item["frequency_hz"], 8),
                    "current_a": _round_sig(cur, 6),
                    "amplitude_convention": amp_norm or "rms_default",
                    "observed_loss_w": _round_sig(observed_loss, 8),
                    "expected_loss_w": _round_sig(expected, 8),
                    "relative_error": _round_sig(rel, 6),
                }
            )
        bad_amp = [p for p in lr_points if "unrecognized_amplitude_convention" in p]
        valid_points = [p for p in lr_points if "relative_error" in p]
        if not valid_points:
            lr_status = "UNVERIFIED"
            lr_obs = {
                "reason": "explicit R_ac, explicit loss, positive current and recognized amplitude convention are required for loss = f*I^2*R_ac consistency",
                "unrecognized_amplitude_conventions": bad_amp[:4],
            }
        else:
            max_rel = max(p["relative_error"] for p in valid_points)
            lr_status = "PASS" if max_rel <= loss_tol and not bad_amp else "FAIL"
            lr_obs = {"n_points_checked": len(valid_points), "max_relative_error": max_rel, "points": valid_points[:8]}
            if bad_amp:
                lr_obs["unrecognized_amplitude_conventions"] = bad_amp[:4]
    checks.append(
        _check(
            "loss_resistance_consistency",
            lr_status,
            lr_obs,
            f"|loss - I_rms^2 * R_ac| / max(loss, I_rms^2 R_ac) <= {loss_tol:.3f} (where explicit values and current exist)",
            required=False,
        )
    )

    # ------------------------------------------------------------------
    # Slab analytic comparison
    # ------------------------------------------------------------------
    comparison: dict[str, Any] = {
        "status": "UNVERIFIED",
        "kind": kind,
        "convention": conv["convention"],
        "convention_source": conv["source"],
        "convention_reason": conv["reason"],
        "boundary_candidates": conv["candidates"],
        "quantity_scope": scope["scope"] if kind == "two_foils" else "single_conductor",
        "quantity_scope_source": scope["source"] if kind == "two_foils" else None,
        "quantity_scope_reason": scope["reason"] if kind == "two_foils" else None,
        "rho_ohm_m": _round_sig(rho, 8) if rho is not None else None,
        "rho_source": mat["rho_source"],
        "mu_r": mu_r,
        "r_dc_analytic_ohm": _round_sig(rdc_analytic, 8) if rdc_analytic is not None else None,
        "slab_threshold": slab_tol,
        "dc_threshold": dc_tol,
        "formula": {
            "one_sided": "F_R = Re[z coth(z)], z=(1+j)*Delta, Delta=thickness/skin_depth; Re[z coth z]=Delta*(sinh2Delta+sin2Delta)/(cosh2Delta-cos2Delta)",
            "two_sided": "F_R = Re[(z/2) coth(z/2)], z=(1+j)*Delta, Delta=thickness/skin_depth",
            "R_ac": "F_R * rho * length / (width * thickness) * scope_factor",
            "skin_depth": "sqrt(rho / (pi * f * mu0 * mu_r))",
        },
        "points": [],
    }

    slab_required = kind != "two_foils"
    slab_status = "UNVERIFIED"
    slab_obs: dict[str, Any] = {}
    slab_threshold: Any = slab_tol

    unverified_reasons: list[str] = []
    if not analytic_geometry_ok:
        unverified_reasons.append(geometry_reason or "geometry not mappable")
    if rho is None:
        unverified_reasons.append(material_reason or "material rho unavailable")
    if kind == "two_foils" and scope_factor is None:
        unverified_reasons.append(scope_reason or "reported R_ac scope not recorded unambiguously")
    if not _finite_series_r_ac():
        unverified_reasons.append("finite explicit/derived R_ac series unavailable")
    if not ordered:
        unverified_reasons.append("no valid frequency points")

    if not unverified_reasons:
        points_out = []
        for item in ordered:
            f = float(item["frequency_hz"])
            obs = float(item["r_ac_ohm"])
            sd = skin_depth_m(f, rho, mu_r) if f > 0 else math.inf
            delta = (float(thickness) / sd) if f > 0 else 0.0
            f_one = slab_factor(delta) if f > 0 else 1.0
            f_two = slab_factor(delta / 2.0) if f > 0 else 1.0
            ana_one = rdc_analytic * f_one
            ana_two = rdc_analytic * f_two
            rel_one = abs(obs - ana_one) / ana_one if ana_one > 0 else math.inf
            rel_two = abs(obs - ana_two) / ana_two if ana_two > 0 else math.inf
            points_out.append(
                {
                    "frequency_hz": _round_sig(f, 8),
                    "skin_depth_m": _round_sig(sd, 8) if math.isfinite(sd) else None,
                    "delta_thickness_over_skin_depth": _round_sig(delta, 6),
                    "observed_r_ac_ohm": _round_sig(obs, 8),
                    "analytic_r_dc_ohm": _round_sig(rdc_analytic, 8),
                    "observed_fr_over_analytic_rdc": _round_sig(obs / rdc_analytic, 8),
                    "one_sided": {
                        "fr": _round_sig(f_one, 8),
                        "analytic_r_ac_ohm": _round_sig(ana_one, 8),
                        "relative_error": _round_sig(rel_one, 6),
                    },
                    "two_sided": {
                        "fr": _round_sig(f_two, 8),
                        "analytic_r_ac_ohm": _round_sig(ana_two, 8),
                        "relative_error": _round_sig(rel_two, 6),
                    },
                }
            )
        max_one = max(p["one_sided"]["relative_error"] for p in points_out)
        max_two = max(p["two_sided"]["relative_error"] for p in points_out)
        worst_one = max(points_out, key=lambda p: p["one_sided"]["relative_error"])
        worst_two = max(points_out, key=lambda p: p["two_sided"]["relative_error"])
        comparison["points"] = points_out
        comparison["one_sided_max_relative_error"] = max_one
        comparison["two_sided_max_relative_error"] = max_two
        comparison["n_points"] = len(points_out)
        comparison["max_delta"] = _round_sig(max(p["delta_thickness_over_skin_depth"] for p in points_out), 6)
        comparison["mean_relative_error"] = None  # filled below for chosen reference

        if conv["convention"] in {"one_sided", "two_sided"}:
            chosen = conv["convention"]
            if chosen == "one_sided":
                max_err = max_one
                worst = worst_one
                ana_key = "one_sided"
            else:
                max_err = max_two
                worst = worst_two
                ana_key = "two_sided"
            comparison["status"] = "PASS" if max_err <= slab_tol else "FAIL"
            comparison["max_relative_error"] = max_err
            comparison["worst_frequency_hz"] = worst["frequency_hz"]
            comparison["mean_relative_error"] = _round_sig(
                sum(p[ana_key]["relative_error"] for p in points_out) / len(points_out), 6
            )
            comparison["delta_definition"] = "Delta = thickness/skin_depth" + (" (one-sided arg = Delta)" if chosen == "one_sided" else " (two-sided arg = Delta/2)")
            slab_status = comparison["status"]
            slab_obs = {
                "convention": chosen,
                "convention_source": conv["source"],
                "max_relative_error": max_err,
                "mean_relative_error": comparison["mean_relative_error"],
                "worst_frequency_hz": worst["frequency_hz"],
                "at_worst_observed_r_ac_ohm": worst["observed_r_ac_ohm"],
                "at_worst_analytic_r_ac_ohm": worst[ana_key]["analytic_r_ac_ohm"],
                "n_points": len(points_out),
                "other_convention_max_relative_error": max_two if chosen == "one_sided" else max_one,
            }
            comparison["reason"] = None
        else:
            # Convention not recorded (or conflicting): compute and report BOTH references, mark UNVERIFIED.
            comparison["status"] = "UNVERIFIED"
            comparison["max_relative_error"] = None
            comparison["reason"] = conv["reason"] or "boundary convention not recorded"
            comparison["delta_definition"] = "both references: one_sided arg=Delta; two_sided arg=Delta/2; convention not recorded"
            slab_status = "UNVERIFIED"
            slab_obs = {
                "convention": None,
                "reason": comparison["reason"],
                "one_sided_max_relative_error": max_one,
                "two_sided_max_relative_error": max_two,
                "one_sided_worst_frequency_hz": worst_one["frequency_hz"],
                "two_sided_worst_frequency_hz": worst_two["frequency_hz"],
                "n_points": len(points_out),
                "note": "both analytic references reported; declare boundary_condition/geometry type to select one; not failed for missing convention",
            }
    else:
        comparison["status"] = "UNVERIFIED"
        comparison["reason"] = "; ".join(unverified_reasons)
        slab_status = "UNVERIFIED"
        slab_obs = {"reason": comparison["reason"]}

    checks.append(
        _check(
            "slab_analytic_comparison",
            slab_status,
            slab_obs,
            f"max relative error <= {slab_tol:.3f} vs selected 1-D slab reference" if conv["convention"] else "boundary convention must be recorded to select one-sided vs two-sided reference; both references reported",
            required=slab_required,
        )
    )

    # slab regime sensitivity (non-blocking)
    if comparison.get("points"):
        max_delta = comparison["max_delta"]
        if max_delta >= LOW_FREQ_DELTA_LIMIT:
            regime_status = "PASS"
            regime_obs = {"max_delta_thickness_over_skin_depth": max_delta, "n_points_delta_ge_0p5": sum(1 for p in comparison["points"] if p["delta_thickness_over_skin_depth"] >= LOW_FREQ_DELTA_LIMIT)}
        else:
            regime_status = "UNVERIFIED"
            regime_obs = {"max_delta_thickness_over_skin_depth": max_delta, "reason": "all points have Delta < 0.5; slab comparison has low sensitivity to skin/proximity physics"}
    else:
        regime_status = "UNVERIFIED"
        regime_obs = {"reason": "slab comparison not computed"}
    checks.append(
        _check(
            "slab_regime_sensitivity",
            regime_status,
            regime_obs,
            "at least one frequency point with thickness/skin_depth >= 0.5",
            required=False,
        )
    )

    # ------------------------------------------------------------------
    # Two-foil structural trend
    # ------------------------------------------------------------------
    if kind == "two_foils":
        st_status, st_obs = _evaluate_structure_trend(doc, cases_info, structure_tol, current_doc, rdc_doc)
        checks.append(
            _check(
                "structure_trend",
                st_status,
                st_obs,
                {
                    "expected": "at common frequency: value at larger spacing/gap <= value at smaller spacing * (1 + tolerance); each case monotonic in frequency",
                    "relative_tolerance": structure_tol,
                },
                required=False,
            )
        )

    result["comparison"] = comparison
    result["extraction"] = {
        "records_source": source_note,
        "records_path": extraction["path"],
        "n_records": len(records),
        "current_doc": {"present": current_doc_info["present"], "value": _round_sig(current_doc, 8), "path": current_doc_info["path"]},
        "r_dc_doc": {"present": rdc_doc_info["present"], "value": _round_sig(rdc_doc, 8), "path": rdc_doc_info["path"]},
        "material_source": mat["source"],
    }
    return finish()


def _scalar_gap_value(geom: dict[str, Any], case: dict[str, Any]) -> tuple[float | None, str | None]:
    if geom.get("gap_m") is not None:
        info = geom["fields"].get("gap", {})
        return float(geom["gap_m"]), info.get("path", "geometry.gap")
    specs = [
        ("gap_m", 1.0),
        ("spacing_m", 1.0),
        ("separation_m", 1.0),
        ("pitch_m", 1.0),
        ("foil_spacing_m", 1.0),
        ("gap_between_foils_m", 1.0),
        ("distance_m", 1.0),
        ("center_to_center_m", 1.0),
        ("gap_mm", 1e-3),
        ("spacing_mm", 1e-3),
        ("separation_mm", 1e-3),
        ("pitch_mm", 1e-3),
        ("foil_spacing_mm", 1e-3),
        ("gap_between_foils_mm", 1e-3),
    ]
    info = _extract_doc_scalar(case, specs)
    if info["present"] and _is_finite_number(info["value"]) and float(info["value"]) > 0:
        return float(info["value"]), info["path"]
    return None, None


def _evaluate_structure_trend(
    doc: Any,
    cases_info: dict[str, Any],
    structure_tol: float,
    current_doc: Any,
    rdc_doc: Any,
) -> tuple[str, dict[str, Any]]:
    cases = cases_info.get("cases") or []
    if len(cases) < 2:
        return "UNVERIFIED", {
            "reason": "single structure / no structural variants (cases) present; structural trend cannot be verified from this file",
            "cases_path": cases_info.get("path"),
        }
    case_summaries = []
    invalid_issues = []
    for idx, case in enumerate(cases):
        extraction = extract_frequency_records(case)
        recs = extraction["records"]
        series = _build_series(recs, current_doc, rdc_doc)
        geom = extract_geometry(case)
        gap, gap_source = _scalar_gap_value(geom, case)
        label = None
        for key in ("name", "label", "id", "case", "case_name", "config"):
            for k, v in case.items():
                if _norm_key(k) == key and isinstance(v, str) and v.strip():
                    label = v.strip()
                    break
            if label:
                break
        label = label or f"case_{idx}"
        freq_ok = all(_finite_freq(it["frequency_hz"]) for it in series)
        r_ac_ok = all(_is_finite_number(it["r_ac_ohm"]) and float(it["r_ac_ohm"]) > 0 for it in series)
        loss_ok = all(_is_finite_number(it["loss_w"]) and float(it["loss_w"]) > 0 for it in series)
        if not recs or not freq_ok:
            invalid_issues.append(f"case {label!r}: missing/non-finite frequency or result rows")
        if not (r_ac_ok or loss_ok):
            invalid_issues.append(f"case {label!r}: non-finite or missing R_ac/loss values")
        quantity = "r_ac_ohm" if r_ac_ok else ("loss_w" if loss_ok else None)
        # per-case monotonicity
        mono_status = "UNVERIFIED"
        if quantity is not None and len(series) >= 2:
            ordered = sorted(series, key=lambda it: float(it["frequency_hz"]))
            violation = False
            for prev, nxt in zip(ordered[:-1], ordered[1:]):
                v0, v1 = float(prev[quantity]), float(nxt[quantity])
                if v1 < v0 * (1.0 - DEFAULT_MONOTONIC_TOL):
                    violation = True
                    invalid_issues.append(
                        f"case {label!r}: {quantity} decreases from {v0:.6g} @ {prev['frequency_hz']:.6g} Hz to {v1:.6g} @ {nxt['frequency_hz']:.6g} Hz"
                    )
            mono_status = "FAIL" if violation else "PASS"
        case_summaries.append(
            {
                "index": idx,
                "label": label,
                "n_points": len(series),
                "quantity": quantity,
                "gap_m": _round_sig(gap, 8) if gap is not None else None,
                "gap_source": gap_source,
                "series": series,
                "monotonic": mono_status,
            }
        )

    if invalid_issues:
        return "FAIL", {"reason": "invalid case data", "issues": invalid_issues[:8], "cases": _case_summary_obs(case_summaries)}

    gaps = [(c["gap_m"], c) for c in case_summaries if c["gap_m"] is not None]
    if len(gaps) < 2 or len({round(g, 15) for g, _ in gaps}) < 2:
        return "UNVERIFIED", {
            "reason": "cases do not expose a common spacing/gap parameter with at least two distinct values",
            "cases": _case_summary_obs(case_summaries),
        }
    # Use the cases with minimum and maximum spacing; require comparable quantity and common frequency.
    min_gap, case_min = min(gaps, key=lambda item: item[0])
    max_gap, case_max = max(gaps, key=lambda item: item[0])
    quantities = {c["quantity"] for c in (case_min, case_max)}
    if len(quantities) != 1 or None in quantities:
        return "UNVERIFIED", {
            "reason": "spacing cases do not report the same finite quantity (R_ac or loss)",
            "cases": _case_summary_obs(case_summaries),
        }
    quantity = next(iter(quantities))
    map_min = {round(float(it["frequency_hz"]), 9): float(it[quantity]) for it in case_min["series"] if _finite_freq(it["frequency_hz"]) and _is_finite_number(it[quantity])}
    map_max = {round(float(it["frequency_hz"]), 9): float(it[quantity]) for it in case_max["series"] if _finite_freq(it["frequency_hz"]) and _is_finite_number(it[quantity])}
    common = sorted(set(map_min) & set(map_max))
    if not common:
        return "UNVERIFIED", {
            "reason": "min-spacing and max-spacing cases share no common frequency point",
            "cases": _case_summary_obs(case_summaries),
        }
    f_check = common[-1]
    v_small = map_min[f_check]
    v_large = map_max[f_check]
    ratio = v_large / v_small if v_small > 0 else math.inf
    passed = v_large <= v_small * (1.0 + structure_tol)
    observed = {
        "quantity": quantity,
        "parameter": "spacing/gap",
        "min_spacing_m": _round_sig(min_gap, 8),
        "max_spacing_m": _round_sig(max_gap, 8),
        "frequency_hz": _round_sig(f_check, 8),
        "value_at_min_spacing": _round_sig(v_small, 8),
        "value_at_max_spacing": _round_sig(v_large, 8),
        "ratio_max_over_min_spacing": _round_sig(ratio, 6),
        "cases": _case_summary_obs(case_summaries),
    }
    return ("PASS" if passed else "FAIL"), observed


def _case_summary_obs(case_summaries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for c in case_summaries:
        out.append(
            {
                "label": c["label"],
                "n_points": c["n_points"],
                "quantity": c["quantity"],
                "gap_m": c["gap_m"],
                "monotonic": c["monotonic"],
            }
        )
    return out


# ---------------------------------------------------------------------------
# Directory-level validation, output and CLI
# ---------------------------------------------------------------------------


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


def validate_directory(
    input_dir: Path,
    output_path: Path | None = None,
    *,
    dc_tol: float = DEFAULT_DC_REL_TOL,
    slab_tol: float = DEFAULT_SLAB_REL_TOL,
    loss_tol: float = DEFAULT_LOSS_CONSISTENCY_TOL,
    monotonic_tol: float = DEFAULT_MONOTONIC_TOL,
    structure_tol: float = DEFAULT_STRUCTURE_TOL,
) -> tuple[dict[str, Any], int]:
    input_dir = Path(input_dir)
    output_resolved = Path(output_path).resolve() if output_path is not None else None
    problems: list[str] = []
    files_out: list[dict[str, Any]] = []
    input_files: list[Path] = []
    if not input_dir.exists() or not input_dir.is_dir():
        problems.append(f"input directory not found: {input_dir}")
    else:
        for candidate in sorted(input_dir.glob("*.json"), key=lambda p: p.name):
            if not candidate.is_file():
                continue
            if output_resolved is not None and candidate.resolve() == output_resolved:
                continue
            input_files.append(candidate)

    for file_path in input_files:
        file_result = validate_file(
            file_path,
            dc_tol=dc_tol,
            slab_tol=slab_tol,
            loss_tol=loss_tol,
            monotonic_tol=monotonic_tol,
            structure_tol=structure_tol,
        )
        files_out.append(file_result)
        for problem in file_result["problems"]:
            problems.append(f"{file_result['file']}: {problem}")

    statuses = [f["status"] for f in files_out]
    n_verified = statuses.count("VERIFIED")
    n_failed = statuses.count("FAILED")
    n_unverified = statuses.count("UNVERIFIED")

    if input_files:
        if n_failed > 0:
            overall = "FAILED"
            reason = f"{n_failed} file(s) failed required validation checks (n_verified={n_verified}, n_unverified={n_unverified})"
        elif n_verified > 0:
            overall = "VERIFIED"
            reason = f"{n_verified} real solved model file(s) passed all required checks (n_failed=0, n_unverified={n_unverified})"
        else:
            overall = "UNVERIFIED"
            reason = f"no file passed all required checks (n_verified=0, n_failed=0, n_unverified={n_unverified})"
    else:
        overall = "UNVERIFIED"
        if not input_dir.exists() or not input_dir.is_dir():
            reason = f"input directory not found: {input_dir}; no Maxwell result JSON validated"
        else:
            reason = f"no JSON files found in {input_dir}; no Maxwell result validated"
            problems.append(reason)

    exit_code = {"VERIFIED": 0, "FAILED": 1, "UNVERIFIED": 2}[overall]
    summary = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "validator": "scripts/validate_maxwell_results.py",
        "input_dir": str(input_dir),
        "output_path": str(output_path) if output_path is not None else None,
        "n_input_files": len(input_files),
        "thresholds": {
            "dc_relative_error_max": dc_tol,
            "slab_relative_error_max": slab_tol,
            "loss_resistance_relative_error_max": loss_tol,
            "monotonic_relative_tolerance": monotonic_tol,
            "structure_trend_relative_tolerance": structure_tol,
            "r_ac_floor_relative_tolerance": R_AC_FLOOR_TOL,
            "low_frequency_delta_limit": LOW_FREQ_DELTA_LIMIT,
        },
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "overall_status": overall,
        "overall_reason": reason,
        "counts": {"verified": n_verified, "failed": n_failed, "unverified": n_unverified},
        "files": files_out,
        "problems": problems,
    }
    if output_path is not None:
        _atomic_write_json(Path(output_path), summary)
    return summary, exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Independent read-only validator for Maxwell 3D eddy-current compact result JSON files."
    )
    parser.add_argument("--input-dir", default=str(DEFAULT_INPUT_DIR), help="directory containing Maxwell result JSON files (default: artifacts/maxwell_v012)")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="validation summary JSON output path (default: artifacts/validation/maxwell_validation_summary.json)")
    parser.add_argument("--dc-tolerance", type=float, default=DEFAULT_DC_REL_TOL, help="relative tolerance for DC/low-frequency analytic resistance check")
    parser.add_argument("--slab-tolerance", type=float, default=DEFAULT_SLAB_REL_TOL, help="relative tolerance for 1-D slab analytic comparison")
    args = parser.parse_args(argv)

    input_dir = Path(args.input_dir)
    output_path = Path(args.output)
    # Safety: never allow the output path to overwrite an input JSON in the input directory.
    if output_path.exists() or output_path.resolve().parent == input_dir.resolve():
        out_res = output_path.resolve()
        if input_dir.exists() and input_dir.is_dir():
            for cand in input_dir.glob("*.json"):
                if cand.is_file() and cand.resolve() == out_res:
                    print(f"ERROR: --output {output_path} points at an input JSON file; refusing to overwrite", file=sys.stderr)
                    return 2
    for name, value in (("--dc-tolerance", args.dc_tolerance), ("--slab-tolerance", args.slab_tolerance)):
        if not (math.isfinite(value) and 0.0 < value < 1.0):
            print(f"ERROR: {name} must be in (0, 1), got {value!r}", file=sys.stderr)
            return 2

    summary, exit_code = validate_directory(
        input_dir,
        output_path,
        dc_tol=args.dc_tolerance,
        slab_tol=args.slab_tolerance,
    )
    concise = {
        "overall_status": summary["overall_status"],
        "exit_code": exit_code,
        "n_input_files": summary["n_input_files"],
        "counts": summary["counts"],
        "output": str(output_path),
        "problems_count": len(summary["problems"]),
        "overall_reason": summary["overall_reason"],
    }
    print(json.dumps(concise, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
