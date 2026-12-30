"""Studio V1 lumped thermal network and electro-thermal coupling (research-only).

Scope
-----
This module builds a deterministic 1-D lumped thermal-resistance network from
explicit caller inputs, solves steady state ``G theta = P`` and optionally
iterates copper-loss / temperature feedback (electro-thermal coupling) and
first-order transient response.  It is a research / teaching / screening tool:
it is NOT a 3-D CFD / FEA thermal solver, it is NOT experimentally calibrated,
and hardware remains ``NOT_RELEASED``.  No external solver, RPC or network call
is made.

No fabricated defaults
----------------------
Every thermal resistance, convection coefficient, area, interface resistance,
thermal conductivity, thermal capacitance, loss, ambient temperature and
network topology must be supplied explicitly by the caller.  A ``cooling``
string (``"natural"`` / ``"forced_air"`` / ``"liquid"``) is stored as a label
only; it is never converted into an ``h`` or ``Rth``.  Conventional copper
constants (``COPPER_RHO_20_OHM_M``, ``COPPER_ALPHA_20_PER_K`` from
``planarmag.core.constants``) are used for the linear copper resistivity model
``rho(T) = rho20 * [1 + alpha * (T - 20 degC)]`` unless explicit overrides are
supplied; their provenance is always recorded in the result.  No other
material constant is built in.

Network input (``project["thermal"]``)
--------------------------------------
All numeric values are finite real numbers (booleans rejected); negative,
zero-where-positive-required, NaN or infinite values raise ``ValueError``.
Missing numeric values produce ``UNVERIFIED`` with a ``missing`` list instead
of a fabricated number.

* ``edges`` / ``network.edges``: list of ``{node_a, node_b, rth_k_per_w}``
  (aliases ``from/to/a/b``, ``rth`` / ``resistance_k_per_w``).  Repeated edges
  between the same nodes are parallel branches and add conductances.
* ``network.nodes`` (or ``nodes`` as a list): optional declared node names;
  every declared non-ambient node must have a resistance path.
* ``rth_k_per_w``: mapping ``"winding-core": 2.0`` (separators ``->``, ``-``,
  ``:``, ``~`` or a single ``_``).
* Named keys ``rth_<node_a>_<node_b>_k_per_w`` (or
  ``rth_<node_a>_to_<node_b>_k_per_w``), e.g. ``rth_winding_ambient_k_per_w``,
  ``rth_core_ambient_k_per_w``, ``rth_winding_core_k_per_w``.
* ``topology``:
  - ``"series"``: requires ``series_order`` (ending at ``ambient``) and
    ``series_rth_k_per_w`` with ``len(order) - 1`` elements;
  - ``"star"`` / ``"parallel"``: requires ``star_rth_k_per_w`` /
    ``parallel_rth_k_per_w`` / ``rth_to_ambient_k_per_w`` mapping each
    non-ambient node to its resistance to ``ambient``;
  - explicit ``edges`` cover general graphs (series chains, stars, parallel
    branches).  The derived topology label is reported in ``network.topology``.
* ``via_array`` (object or list): ``{node_a, node_b, count, finished_diameter_m,
  plating_thickness_m, length_m, k_w_m_k}`` with optional
  ``parallel_extra_paths_k_per_w``.  Geometry/count may be taken from
  ``project["vias"]`` when absent from the via spec, but ``k_w_m_k`` is never
  defaulted.  Single-via resistance uses
  ``analytical.thermal.via_barrel_thermal_resistance``; the array uses
  ``analytical.thermal_dynamic.via_array_thermal_resistance``.
* ``pcb_conduction`` / ``pcb``: optional anisotropic PCB edge
  ``{node_a, node_b, area_m2, k_z_w_m_k or k_xy_w_m_k, thickness_m (z) or
  length_m (xy), direction: "z"|"xy"}`` computed with
  ``analytical.thermal.plane_wall_thermal_resistance``.  If only ``k_z`` /
  ``k_xy`` are supplied without geometry they are recorded as metadata only.
* Boundary conditions (to the fixed ``ambient`` node): ``boundary`` /
  ``boundaries`` entries ``{node, rth_ext_k_per_w}`` or ``{node,
  h_conv_w_m2_k, area_m2}``, optional ``rth_interface_k_per_w`` (added in
  series), ``cooling`` / ``mode`` labels; or top-level shorthand
  ``boundary_node`` + ``rth_ext_k_per_w`` / ``h_conv_w_m2_k`` + ``area_m2`` /
  ``rth_interface_k_per_w``.
* ``c_th_j_per_k``: optional mapping ``node -> C_th [J/K]`` (strictly positive).
  Without any Cth the transient block is ``UNVERIFIED``.
* ``losses`` (explicit): ``p_cu_w``, ``p_core_w``, ``p_via_w``, ``p_other_w``
  (non-negative), optional ``copper_loss_ref_temp_c``, ``other_node``.
* ``loss_nodes``: optional explicit source-to-node override mapping.
* Ambient: ``ambient_c`` (or ``ambient_temperature_k``) from options,
  operating, ``project.thermal`` or ``project``; ``max_temp_c`` optional limit.

Loss source precedence
----------------------
``loss_result`` > explicit ``options.losses`` > ``operating.losses`` >
``project.thermal.losses`` > ``project.losses`` > read-only
``studio.loss_analyzer.analyze_losses`` > read-only
``studio.design_theory.calculate_all`` fallback.  ``p_cu_w`` heats ``winding``,
``p_core_w`` heats ``core``, ``p_via_w`` heats ``via`` if present else ``pcb``,
``p_other_w`` heats its explicit target else ``pcb``.  Missing copper or core
loss is reported in ``missing`` and the result stays ``UNVERIFIED``.

Electro-thermal coupling
------------------------
Enable with ``options={"electrothermal": True}`` (or ``coupling={...}`` /
``mode="electrothermal"``) or call :func:`iterate_electrothermal`.  Copper
resistivity follows ``rho(T) = rho20 * [1 + alpha * (T - 20)]`` evaluated at
the winding node temperature; ``method="scale_copper"`` scales the supplied
copper loss by ``rho(T)/rho(T_ref)``, ``method="reanalyze_losses"`` re-runs
``loss_analyzer.analyze_losses`` with ``operating.copper_temperature_c =
T_winding``.  R2 defaults to re-analysis and applies the selected material
record's temperature polynomial when available. An explicit linear or
exponential core model overrides this. Other core losses stay fixed.
Iteration uses optional damping, configurable tolerances / ``max_iter`` and
records every iterate; divergence / thermal runaway returns ``FAIL`` and
non-convergence returns ``WARN`` with ``converged=False``.  No convergence is
fabricated.

Transient
---------
With explicit ``c_th_j_per_k``: a single node with Cth uses the exact first
order response from ``analytical.thermal_dynamic`` (with Schur-complement
driving-point resistance when other nodes are quasi-static); if every
non-ambient node has explicit Cth the exact multi-node linear matrix
exponential via symmetric eigendecomposition (numpy) is used.  Supports step
and rectangular pulse at time ``t_s``.  Without Cth the transient result is
``UNVERIFIED``.
"""

from __future__ import annotations

from collections.abc import Mapping
import copy
import json
import math
import re
from numbers import Integral, Real
from typing import Any

import numpy as np

from planarmag.analytical.conductor import copper_resistivity
from planarmag.analytical.thermal import (
    ThermalResistanceEdge,
    plane_wall_thermal_resistance,
    solve_thermal_network_1d,
    thermal_resistance_series,
    via_barrel_thermal_resistance,
)
from planarmag.analytical.thermal_dynamic import (
    pulse_temperature_rise_k,
    step_response_temperature_rise_k,
    via_array_thermal_resistance,
)
from planarmag.core.constants import (
    COPPER_ALPHA_20_PER_K,
    COPPER_RHO_20_OHM_M,
    REFERENCE_TEMP_C,
)

__all__ = [
    "SCHEMA_VERSION",
    "MODEL_VERSION",
    "HARDWARE_STATUS",
    "analyze_thermal",
    "iterate_electrothermal",
    "build_thermal_network",
    "transient_step_response",
    "thermal_to_json",
]

SCHEMA_VERSION = "1.0.0"
MODEL_VERSION = "1.0.0"
HARDWARE_STATUS = "NOT_RELEASED"

_CANONICAL_LOSS = ("p_cu_w", "p_core_w", "p_via_w", "p_other_w")
_CANONICAL_NODE_ORDER = ("winding", "core", "pcb", "via", "hotspot")
_NODE_ALIASES = {"board": "pcb", "amb": "ambient", "ambient_node": "ambient"}
_RESERVED_RTH_KEYS = {
    "rth_k_per_w",
    "rth_ext_k_per_w",
    "rth_interface_k_per_w",
    "rth_tim_k_per_w",
    "rth_contact_k_per_w",
    "rth_to_ambient_k_per_w",
}

_AMB_C_KEYS = ("ambient_c", "ambient_temp_c", "t_ambient_c", "ta_c", "ambient_temperature_c")
_AMB_K_KEYS = ("ambient_temperature_k", "ambient_k", "t_ambient_k")
_MAX_TEMP_KEYS = ("max_temp_c", "max_temperature_c", "t_max_c", "max_allowed_temp_c", "hotspot_limit_c")
_POWER_OUT_KEYS = ("output_power_w", "pout_w", "output_power", "p_out_w")

_LOSS_KEY_SYNONYMS = {
    "p_cu_w": (
        "p_cu_harmonic_total_w",
        "p_cu_with_harmonics_w",
        "p_cu_total_w",
        "p_cu_w",
        "pcu_w",
        "p_cu",
        "pcu",
        "p_cu_loss_w",
    ),
    "p_core_w": ("core_loss_w", "p_core_w", "pcore_w", "p_core", "pcore", "p_core_loss_w"),
    "p_via_w": ("p_via_w", "pvia_w", "via_loss_w", "p_via", "pvia", "p_via_loss_w"),
    "p_other_w": ("p_other_w", "p_other", "other_loss_w", "p_extra_w", "other_w", "p_misc_w", "other"),
}

_LOSS_NODE_ALIASES = {
    "p_cu_w": "p_cu_w",
    "p_cu": "p_cu_w",
    "pcu": "p_cu_w",
    "pcu_w": "p_cu_w",
    "copper": "p_cu_w",
    "copper_loss": "p_cu_w",
    "p_core_w": "p_core_w",
    "p_core": "p_core_w",
    "pcore": "p_core_w",
    "pcore_w": "p_core_w",
    "core": "p_core_w",
    "core_loss": "p_core_w",
    "p_via_w": "p_via_w",
    "p_via": "p_via_w",
    "pvia": "p_via_w",
    "via": "p_via_w",
    "via_loss": "p_via_w",
    "p_other_w": "p_other_w",
    "p_other": "p_other_w",
    "other": "p_other_w",
    "other_loss": "p_other_w",
    "extra": "p_other_w",
}

_TRANSIENT_LIMITATIONS = [
    "Lumped first-order / linear multi-node lumped-capacitance transient only; no spatial diffusion, no 3-D FEA/CFD and no experimental calibration.",
    "Constant thermal capacitance and constant thermal resistances; radiation, phase change and temperature-dependent properties are not modelled.",
    "Losses are held constant during the transient step/pulse (no electro-thermal feedback during the transient).",
    "Hardware NOT_RELEASED; research/teaching/screening use only.",
]

_LIMITATIONS = [
    "1-D lumped thermal-resistance network only: nodes are isothermal, spatial gradients inside a node, spreading/constriction resistance, 3-D conduction, CFD/convection correlations and radiation are NOT modelled; this is not a 3-D CFD/FEA thermal solver.",
    "Not experimentally calibrated or validated: every Rth/h/area/k/Cth value is a caller-supplied input whose provenance is the caller's responsibility; results are only as good as those inputs.",
    "Steady state assumes constant linear thermal resistances (G theta = P) with a single fixed ambient boundary node; temperature-dependent Rth and nonlinear convection/radiation are not modelled.",
    "Cooling labels (natural/forced_air/liquid) are metadata only; no default convection coefficient or external thermal resistance is fabricated from them.",
    "Copper uses linear rho(T) scaling or Dowell re-analysis. Core loss uses the selected material temperature polynomial or a supplied factor when available. Other core losses stay fixed.",
    "Transient response is limited to a first-order reduction (one node with Cth, others quasi-static) or an exact linear multi-node lumped matrix exponential when every node has explicit Cth; losses are held fixed during the transient.",
    "No FEMM/Maxwell/PLECS solver, RPC or network call is made by this module. Hardware NOT_RELEASED.",
]


# ---------------------------------------------------------------------------
# Validation and small helpers
# ---------------------------------------------------------------------------


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        text = str(item)
        if text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _is_real(value: Any) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool)


def _req_real(name: str, value: Any) -> float:
    if not _is_real(value):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite real number, got {value!r}") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _req_positive(name: str, value: Any) -> float:
    result = _req_real(name, value)
    if not result > 0.0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    return result


def _req_nonnegative(name: str, value: Any) -> float:
    result = _req_real(name, value)
    if result < 0.0:
        raise ValueError(f"{name} must be >= 0, got {value!r}")
    return result


def _req_int_positive(name: str, value: Any, maximum: int = 10_000_000) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    result = int(value)
    if result < 1:
        raise ValueError(f"{name} must be >= 1, got {value!r}")
    if result > maximum:
        raise ValueError(f"{name} must be <= {maximum}, got {value!r}")
    return result


def _req_bool(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean, got {value!r}")
    return value


def _assert_json_finite(value: Any, path: str = "result") -> None:
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise ValueError(f"{path} contains a non-finite number: {value!r}")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{path} contains a non-string JSON key: {key!r}")
            _assert_json_finite(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _assert_json_finite(item, f"{path}[{idx}]")
        return
    raise ValueError(f"{path} contains a non-JSON-serializable value of type {type(value).__name__}")


def _finalize_json(payload: dict[str, Any]) -> dict[str, Any]:
    _assert_json_finite(payload)
    json.dumps(payload, allow_nan=False)
    return payload


def _normalise_node_name(raw: Any, path: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{path} must be a non-empty node name string, got {raw!r}")
    name = raw.strip().lower()
    name = _NODE_ALIASES.get(name, name)
    if not all(ch.isalnum() or ch == "_" for ch in name):
        raise ValueError(f"{path} is not a valid node name: {raw!r}")
    return name


def _order_nodes(node_set: set[str]) -> list[str]:
    known = [n for n in _CANONICAL_NODE_ORDER if n in node_set]
    custom = sorted(n for n in node_set if n not in _CANONICAL_NODE_ORDER and n != "ambient")
    ordered = known + custom
    ordered.append("ambient")
    return ordered


def _make_edge(
    node_a: str,
    node_b: str,
    rth_k_per_w: float,
    *,
    source: str,
    method: str,
    label: str | None = None,
    cooling: str | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if node_a == node_b:
        raise ValueError(f"thermal edge self-loop at node {node_a!r} is not allowed")
    r = _req_positive(f"{source}.rth_k_per_w", rth_k_per_w)
    conductance = 1.0 / r
    if not (math.isfinite(conductance) and conductance > 0.0):
        raise ValueError(f"{source}: conductance 1/Rth is non-finite for Rth={r!r}")
    return {
        "node_a": node_a,
        "node_b": node_b,
        "rth_k_per_w": float(r),
        "g_w_per_k": float(conductance),
        "source": source,
        "method": method,
        "label": label,
        "cooling": cooling,
        "details": details or {},
    }


def _conductance_matrix(nodes_order: list[str], net_edges: list[dict[str, Any]]) -> np.ndarray:
    unknown = [n for n in nodes_order if n != "ambient"]
    if not unknown:
        raise ValueError("thermal network has no unknown nodes besides ambient")
    pos = {n: i for i, n in enumerate(unknown)}
    matrix = np.zeros((len(unknown), len(unknown)), dtype=float)
    for edge in net_edges:
        g = 1.0 / edge["rth_k_per_w"]
        a = pos.get(edge["node_a"])
        b = pos.get(edge["node_b"])
        if a is not None and b is not None:
            matrix[a, a] += g
            matrix[b, b] += g
            matrix[a, b] -= g
            matrix[b, a] -= g
        elif a is not None:
            matrix[a, a] += g
        elif b is not None:
            matrix[b, b] += g
        else:
            raise ValueError("thermal edge connects two fixed boundary nodes")
    return matrix


# ---------------------------------------------------------------------------
# Ambient / limit / power resolution
# ---------------------------------------------------------------------------


def _resolve_ambient(
    project: dict[str, Any], operating: dict[str, Any] | None, options: dict[str, Any]
) -> tuple[float | None, float | None, str | None]:
    thermal = project.get("thermal") if isinstance(project.get("thermal"), dict) else {}
    sources: list[tuple[str, Mapping[str, Any]]] = [
        ("options", options),
        ("operating", operating or {}),
        ("project.thermal", thermal),
        ("project", project),
    ]
    for label, src in sources:
        for key in _AMB_C_KEYS:
            if key in src and src[key] is not None:
                value = _req_real(f"{label}.{key}", src[key])
                if not value > -273.15:
                    raise ValueError(f"{label}.{key} must be above absolute zero (-273.15 degC), got {value!r}")
                return float(value), float(value + 273.15), f"{label}.{key}"
        for key in _AMB_K_KEYS:
            if key in src and src[key] is not None:
                value_k = _req_real(f"{label}.{key}", src[key])
                if not value_k > 0.0:
                    raise ValueError(f"{label}.{key} must be an absolute temperature > 0 K, got {value_k!r}")
                return float(value_k - 273.15), float(value_k), f"{label}.{key}"
    return None, None, None


def _resolve_max_temp(
    project: dict[str, Any], operating: dict[str, Any] | None, options: dict[str, Any]
) -> tuple[float | None, str | None]:
    thermal = project.get("thermal") if isinstance(project.get("thermal"), dict) else {}
    sources: list[tuple[str, Mapping[str, Any]]] = [
        ("options", options),
        ("operating", operating or {}),
        ("project.thermal", thermal),
        ("project", project),
    ]
    for label, src in sources:
        for key in _MAX_TEMP_KEYS:
            if key in src and src[key] is not None:
                value = _req_real(f"{label}.{key}", src[key])
                if not value > -273.15:
                    raise ValueError(f"{label}.{key} must be above absolute zero (-273.15 degC), got {value!r}")
                return float(value), f"{label}.{key}"
    return None, None


def _resolve_output_power(
    project: dict[str, Any], operating: dict[str, Any] | None, options: dict[str, Any]
) -> float | None:
    sources: list[tuple[str, Mapping[str, Any]]] = [
        ("options", options),
        ("operating", operating or {}),
        ("project", project),
    ]
    for label, src in sources:
        for key in _POWER_OUT_KEYS:
            if key in src and src[key] is not None:
                value = _req_positive(f"{label}.{key}", src[key])
                return float(value)
    return None


# ---------------------------------------------------------------------------
# Thermal network builder
# ---------------------------------------------------------------------------


def _parse_node_list(raw: Any, path: str) -> list[str]:
    if isinstance(raw, (str, bytes, Mapping)):
        raise ValueError(f"{path} must be a list of node names")
    try:
        items = list(raw)
    except TypeError as exc:
        raise ValueError(f"{path} must be a list of node names") from exc
    if not items:
        raise ValueError(f"{path} must contain at least one node name")
    out: list[str] = []
    for idx, item in enumerate(items):
        name = _normalise_node_name(item, f"{path}[{idx}]")
        if name not in out:
            out.append(name)
    return out


def _parse_edge_list(raw: Any, path: str, missing: list[str]) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise ValueError(f"{path} must be a list of thermal edge objects")
    edges: list[dict[str, Any]] = []
    for idx, item in enumerate(raw):
        item_path = f"{path}[{idx}]"
        if not isinstance(item, dict):
            raise ValueError(f"{item_path} must be an object")
        a_raw = item.get("node_a", item.get("from", item.get("a")))
        b_raw = item.get("node_b", item.get("to", item.get("b")))
        if a_raw is None or b_raw is None:
            raise ValueError(f"{item_path} requires node_a and node_b")
        node_a = _normalise_node_name(a_raw, f"{item_path}.node_a")
        node_b = _normalise_node_name(b_raw, f"{item_path}.node_b")
        if node_a == node_b:
            raise ValueError(f"{item_path} is a self-loop at node {node_a!r}")
        r_raw = item.get("rth_k_per_w", item.get("rth", item.get("resistance_k_per_w")))
        if r_raw is None:
            missing.append(f"{item_path}.rth_k_per_w")
            continue
        rth = _req_positive(f"{item_path}.rth_k_per_w", r_raw)
        label = item.get("label")
        if label is not None and not isinstance(label, str):
            raise ValueError(f"{item_path}.label must be a string")
        method = item.get("method")
        if method is not None and not isinstance(method, str):
            raise ValueError(f"{item_path}.method must be a string")
        edges.append(
            _make_edge(node_a, node_b, rth, source=item_path, method=method or "explicit_edge", label=label)
        )
    return edges


def _parse_pair_key(pair_key: str, path: str) -> tuple[str, str]:
    text = pair_key.strip()
    parts = [p for p in re.split(r"\s*(?:->|:|-|~)\s*", text) if p]
    if len(parts) == 1 and "_" in parts[0]:
        pieces = parts[0].split("_")
        if len(pieces) == 2:
            parts = pieces
    if len(parts) != 2:
        raise ValueError(f"{path} key {pair_key!r} must identify exactly two nodes (e.g. 'winding-core')")
    return _normalise_node_name(parts[0], f"{path} key"), _normalise_node_name(parts[1], f"{path} key")


def _parse_boundary_spec(
    spec: Any,
    path: str,
    missing: list[str],
    boundary_entries: list[dict[str, Any]],
    edges_out: list[dict[str, Any]],
) -> None:
    if not isinstance(spec, dict):
        raise ValueError(f"{path} must be an object")
    node_raw = spec.get("node", spec.get("boundary_node"))
    if node_raw is None:
        missing.append(f"{path}.node")
        return
    node = _normalise_node_name(node_raw, f"{path}.node")
    if node == "ambient":
        raise ValueError(f"{path}.node must not be the fixed ambient node")
    cooling = spec.get("cooling", spec.get("mode"))
    if cooling is not None and not isinstance(cooling, str):
        raise ValueError(f"{path}.cooling/mode must be a string label")
    label = spec.get("label")
    if label is not None and not isinstance(label, str):
        raise ValueError(f"{path}.label must be a string")

    r_ext_raw = spec.get("rth_ext_k_per_w")
    r_ext_alias = spec.get("rth_k_per_w")
    r_ext_candidate = r_ext_raw if r_ext_raw is not None else r_ext_alias
    h_raw = spec.get("h_conv_w_m2_k", spec.get("h_w_m2_k"))
    area_raw = spec.get("area_m2")
    has_h_key = ("h_conv_w_m2_k" in spec) or ("h_w_m2_k" in spec)
    has_area_key = "area_m2" in spec
    r_int_raw = spec.get(
        "rth_interface_k_per_w",
        spec.get("rth_tim_k_per_w", spec.get("rth_contact_k_per_w")),
    )

    h_val: float | None = None
    area_val: float | None = None
    if r_ext_candidate is not None:
        if h_raw is not None or area_raw is not None:
            raise ValueError(
                f"{path}: provide either rth_ext_k_per_w or h_conv_w_m2_k + area_m2, not both"
            )
        r_ext = _req_positive(f"{path}.rth_ext_k_per_w", r_ext_candidate)
        kind = "rth_ext"
    elif has_h_key or has_area_key or h_raw is not None or area_raw is not None:
        if h_raw is None:
            missing.append(f"{path}.h_conv_w_m2_k")
            return
        if area_raw is None:
            missing.append(f"{path}.area_m2")
            return
        h_val = _req_positive(f"{path}.h_conv_w_m2_k", h_raw)
        area_val = _req_positive(f"{path}.area_m2", area_raw)
        h_area = h_val * area_val
        if not (math.isfinite(h_area) and h_area > 0.0):
            raise ValueError(f"{path}: h_conv_w_m2_k * area_m2 is non-finite")
        r_ext = 1.0 / h_area
        if not (math.isfinite(r_ext) and r_ext > 0.0):
            raise ValueError(f"{path}: convective resistance 1/(h*A) is non-finite")
        kind = "convection_h_area"
    else:
        missing.append(f"{path}.rth_ext_k_per_w (or h_conv_w_m2_k and area_m2)")
        return

    r_int: float | None = None
    if r_int_raw is not None:
        r_int = _req_positive(f"{path}.rth_interface_k_per_w", r_int_raw)
    r_total = thermal_resistance_series([r_ext, r_int]) if r_int is not None else r_ext
    method = "boundary_" + kind + ("+rth_interface" if r_int is not None else "")
    edge = _make_edge(
        node,
        "ambient",
        r_total,
        source=path,
        method=method,
        label=label,
        cooling=cooling,
        details={
            "boundary_kind": kind,
            "rth_ext_k_per_w": float(r_ext),
            "rth_interface_k_per_w": float(r_int) if r_int is not None else None,
            "h_conv_w_m2_k": float(h_val) if h_val is not None else None,
            "area_m2": float(area_val) if area_val is not None else None,
        },
    )
    edges_out.append(edge)
    boundary_entries.append(
        {
            "node": node,
            "boundary_kind": kind,
            "rth_ext_k_per_w": float(r_ext),
            "h_conv_w_m2_k": float(h_val) if h_val is not None else None,
            "area_m2": float(area_val) if area_val is not None else None,
            "rth_interface_k_per_w": float(r_int) if r_int is not None else None,
            "rth_total_k_per_w": float(r_total),
            "cooling": cooling,
            "label": label,
            "source": path,
        }
    )


def _parse_boundaries(
    thermal: dict[str, Any],
    missing: list[str],
    boundary_entries: list[dict[str, Any]],
    edges_out: list[dict[str, Any]],
) -> None:
    raw_specs: list[tuple[str, Any]] = []
    if thermal.get("boundaries") is not None:
        raw = thermal["boundaries"]
        if isinstance(raw, list):
            for idx, item in enumerate(raw):
                raw_specs.append((f"project.thermal.boundaries[{idx}]", item))
        elif isinstance(raw, dict):
            if "node" in raw or "boundary_node" in raw:
                raw_specs.append(("project.thermal.boundaries", raw))
            else:
                for name, item in raw.items():
                    if isinstance(item, dict):
                        merged = dict(item)
                        merged.setdefault("label", str(name))
                        raw_specs.append((f"project.thermal.boundaries[{name!r}]", merged))
                    else:
                        raise ValueError(f"project.thermal.boundaries[{name!r}] must be an object")
        else:
            raise ValueError("project.thermal.boundaries must be an object or list of boundary objects")
    if thermal.get("boundary") is not None:
        raw = thermal["boundary"]
        if isinstance(raw, list):
            for idx, item in enumerate(raw):
                raw_specs.append((f"project.thermal.boundary[{idx}]", item))
        elif isinstance(raw, dict):
            if "node" in raw or "boundary_node" in raw:
                raw_specs.append(("project.thermal.boundary", raw))
            else:
                for name, item in raw.items():
                    if isinstance(item, dict):
                        merged = dict(item)
                        merged.setdefault("label", str(name))
                        raw_specs.append((f"project.thermal.boundary[{name!r}]", merged))
                    else:
                        raise ValueError(f"project.thermal.boundary[{name!r}] must be an object")
        else:
            raise ValueError("project.thermal.boundary must be an object or list of boundary objects")

    shorthand_numeric_keys = (
        "rth_ext_k_per_w",
        "h_conv_w_m2_k",
        "h_w_m2_k",
        "area_m2",
        "rth_interface_k_per_w",
        "rth_tim_k_per_w",
        "rth_contact_k_per_w",
    )
    if any(key in thermal for key in shorthand_numeric_keys) or (
        "boundary_node" in thermal and thermal.get("boundary_node") is not None
    ):
        spec: dict[str, Any] = {"node": thermal.get("boundary_node")}
        if "cooling" in thermal:
            spec["cooling"] = thermal.get("cooling")
        if "rth_ext_k_per_w" in thermal:
            spec["rth_ext_k_per_w"] = thermal.get("rth_ext_k_per_w")
        if "h_conv_w_m2_k" in thermal:
            spec["h_conv_w_m2_k"] = thermal.get("h_conv_w_m2_k")
        if "h_w_m2_k" in thermal:
            spec["h_w_m2_k"] = thermal.get("h_w_m2_k")
        if "area_m2" in thermal:
            spec["area_m2"] = thermal.get("area_m2")
        for key in ("rth_interface_k_per_w", "rth_tim_k_per_w", "rth_contact_k_per_w"):
            if key in thermal:
                spec[key] = thermal.get(key)
        raw_specs.append(("project.thermal.boundary(shorthand)", spec))

    for path, spec in raw_specs:
        _parse_boundary_spec(spec, path, missing, boundary_entries, edges_out)


def _parse_via_arrays(
    project: dict[str, Any],
    thermal: dict[str, Any],
    missing: list[str],
    edges_out: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    raw = thermal.get("via_array")
    if raw is None:
        return []
    if isinstance(raw, dict):
        specs = [("project.thermal.via_array", raw)]
    elif isinstance(raw, list):
        specs = [(f"project.thermal.via_array[{i}]", item) for i, item in enumerate(raw)]
    else:
        raise ValueError("project.thermal.via_array must be an object or list of objects")
    vias_project = project.get("vias") if isinstance(project.get("vias"), dict) else {}
    records: list[dict[str, Any]] = []
    for path, spec in specs:
        if not isinstance(spec, dict):
            raise ValueError(f"{path} must be an object")
        node_a_raw = spec.get("node_a", spec.get("from"))
        node_b_raw = spec.get("node_b", spec.get("to"))
        missing_fields: list[str] = []
        if node_a_raw is None:
            missing_fields.append(f"{path}.node_a")
        if node_b_raw is None:
            missing_fields.append(f"{path}.node_b")
        node_a = _normalise_node_name(node_a_raw, f"{path}.node_a") if node_a_raw is not None else None
        node_b = _normalise_node_name(node_b_raw, f"{path}.node_b") if node_b_raw is not None else None
        if node_a is not None and node_b is not None and node_a == node_b:
            raise ValueError(f"{path}: via_array node_a and node_b must be distinct")

        count_raw = spec.get("count", spec.get("n_vias"))
        count_source = f"{path}.count"
        if count_raw is None and vias_project.get("count") is not None:
            count_raw = vias_project.get("count")
            count_source = "project.vias.count"
        diameter_raw = spec.get("finished_diameter_m", spec.get("diameter_m", spec.get("via_diameter_m")))
        diameter_source = f"{path}.finished_diameter_m"
        if diameter_raw is None and vias_project.get("finished_diameter_m") is not None:
            diameter_raw = vias_project.get("finished_diameter_m")
            diameter_source = "project.vias.finished_diameter_m"
        plating_raw = spec.get("plating_thickness_m", spec.get("plating_m"))
        plating_source = f"{path}.plating_thickness_m"
        if plating_raw is None and vias_project.get("plating_thickness_m", vias_project.get("plating_m")) is not None:
            plating_raw = vias_project.get("plating_thickness_m", vias_project.get("plating_m"))
            plating_source = "project.vias.plating_thickness_m|plating_m"
        length_raw = spec.get("length_m")
        length_source = f"{path}.length_m"
        if length_raw is None and vias_project.get("length_m") is not None:
            length_raw = vias_project.get("length_m")
            length_source = "project.vias.length_m"
        k_raw = spec.get("k_w_m_k")
        k_source = f"{path}.k_w_m_k"

        for field_name, value in (
            ("count", count_raw),
            ("finished_diameter_m", diameter_raw),
            ("plating_thickness_m", plating_raw),
            ("length_m", length_raw),
            ("k_w_m_k", k_raw),
        ):
            if value is None:
                missing_fields.append(f"{path}.{field_name}")
        if missing_fields:
            missing.extend(missing_fields)
            if node_a is not None and node_b is not None:
                records.append(
                    {
                        "node_a": node_a,
                        "node_b": node_b,
                        "status": "UNVERIFIED",
                        "missing": list(missing_fields),
                    }
                )
            continue

        count = _req_int_positive(f"{path}.count", count_raw)
        diameter = _req_positive(f"{path}.finished_diameter_m", diameter_raw)
        plating = _req_positive(f"{path}.plating_thickness_m", plating_raw)
        length = _req_positive(f"{path}.length_m", length_raw)
        k_value = _req_positive(f"{path}.k_w_m_k", k_raw)
        extras_raw = spec.get("parallel_extra_paths_k_per_w")
        extras: list[float] | None = None
        if extras_raw is not None:
            if isinstance(extras_raw, (str, bytes, Mapping)):
                raise ValueError(f"{path}.parallel_extra_paths_k_per_w must be a list of positive resistances")
            try:
                extra_items = list(extras_raw)
            except TypeError as exc:
                raise ValueError(
                    f"{path}.parallel_extra_paths_k_per_w must be a list of positive resistances"
                ) from exc
            extras = [
                _req_positive(f"{path}.parallel_extra_paths_k_per_w[{i}]", item)
                for i, item in enumerate(extra_items)
            ] or None
        single_r = float(via_barrel_thermal_resistance(diameter, plating, length, k_value))
        array_r = float(via_array_thermal_resistance(count, single_r, extras))
        edge = _make_edge(
            node_a,
            node_b,
            array_r,
            source=path,
            method="via_barrel_thermal_resistance+via_array_thermal_resistance",
            label=spec.get("label") if isinstance(spec.get("label"), str) else None,
            details={
                "count": int(count),
                "single_via_r_th_k_per_w": single_r,
                "parallel_extra_paths_k_per_w": extras,
                "finished_diameter_m": diameter,
                "plating_thickness_m": plating,
                "length_m": length,
                "k_w_m_k": k_value,
                "sources": {
                    "count": count_source,
                    "finished_diameter_m": diameter_source,
                    "plating_thickness_m": plating_source,
                    "length_m": length_source,
                    "k_w_m_k": k_source,
                },
            },
        )
        edges_out.append(edge)
        records.append(
            {
                "node_a": node_a,
                "node_b": node_b,
                "status": "USED",
                "count": int(count),
                "single_via_r_th_k_per_w": single_r,
                "r_eq_k_per_w": array_r,
                "g_eq_w_per_k": float(1.0 / array_r),
                "parallel_extra_paths_k_per_w": extras,
                "k_w_m_k": k_value,
                "sources": edge["details"]["sources"],
            }
        )
    return records


def _parse_pcb_conduction(
    thermal: dict[str, Any],
    missing: list[str],
    warnings: list[str],
    edges_out: list[dict[str, Any]],
) -> dict[str, Any] | None:
    spec = thermal.get("pcb_conduction") if thermal.get("pcb_conduction") is not None else thermal.get("pcb")
    if spec is None:
        return None
    path = "project.thermal.pcb_conduction" if thermal.get("pcb_conduction") is not None else "project.thermal.pcb"
    if not isinstance(spec, dict):
        raise ValueError(f"{path} must be an object")
    kz_raw = spec.get("k_z_w_m_k", spec.get("kz_w_m_k"))
    kxy_raw = spec.get("k_xy_w_m_k", spec.get("kxy_w_m_k"))
    structural_keys = ("node_a", "node_b", "from", "to", "thickness_m", "length_m", "area_m2", "direction")
    has_geom = any(spec.get(key) is not None for key in structural_keys)
    if not has_geom:
        if kz_raw is None and kxy_raw is None:
            raise ValueError(f"{path} must provide k_z_w_m_k/k_xy_w_m_k and/or edge geometry")
        kz = _req_positive(f"{path}.k_z_w_m_k", kz_raw) if kz_raw is not None else None
        kxy = _req_positive(f"{path}.k_xy_w_m_k", kxy_raw) if kxy_raw is not None else None
        warnings.append(
            "PCB effective conductivities (k_z/k_xy) recorded as metadata only: no node endpoints/geometry supplied, so no PCB conduction edge was added."
        )
        return {
            "status": "METADATA_ONLY",
            "k_z_w_m_k": kz,
            "k_xy_w_m_k": kxy,
            "note": "no node_a/node_b/thickness_m|length_m/area_m2 supplied; no edge added",
        }

    missing_fields: list[str] = []
    node_a_raw = spec.get("node_a", spec.get("from"))
    node_b_raw = spec.get("node_b", spec.get("to"))
    if node_a_raw is None:
        missing_fields.append(f"{path}.node_a")
    if node_b_raw is None:
        missing_fields.append(f"{path}.node_b")
    node_a = _normalise_node_name(node_a_raw, f"{path}.node_a") if node_a_raw is not None else None
    node_b = _normalise_node_name(node_b_raw, f"{path}.node_b") if node_b_raw is not None else None
    if node_a is not None and node_b is not None and node_a == node_b:
        raise ValueError(f"{path}: node_a and node_b must be distinct")
    direction_raw = spec.get("direction")
    if direction_raw is not None:
        if not isinstance(direction_raw, str) or direction_raw.strip().lower() not in ("z", "xy"):
            raise ValueError(f"{path}.direction must be 'z' or 'xy', got {direction_raw!r}")
        direction = direction_raw.strip().lower()
    else:
        direction = None
    kz = _req_positive(f"{path}.k_z_w_m_k", kz_raw) if kz_raw is not None else None
    kxy = _req_positive(f"{path}.k_xy_w_m_k", kxy_raw) if kxy_raw is not None else None

    if direction is None:
        if kz is not None and kxy is not None:
            raise ValueError(f"{path}.direction is required when both k_z_w_m_k and k_xy_w_m_k are given")
        if kz is not None:
            direction = "z"
        elif kxy is not None:
            direction = "xy"
    k_value: float | None = None
    length_value: float | None = None
    area_raw = spec.get("area_m2")
    if direction == "z":
        k_value = kz
        if k_value is None:
            missing_fields.append(f"{path}.k_z_w_m_k")
        length_raw = spec.get("thickness_m", spec.get("length_m"))
        if length_raw is None:
            missing_fields.append(f"{path}.thickness_m (or length_m)")
        else:
            length_value = _req_positive(f"{path}.thickness_m", length_raw)
    elif direction == "xy":
        k_value = kxy
        if k_value is None:
            missing_fields.append(f"{path}.k_xy_w_m_k")
        length_raw = spec.get("length_m")
        if length_raw is None:
            missing_fields.append(f"{path}.length_m")
        else:
            length_value = _req_positive(f"{path}.length_m", length_raw)
    else:
        missing_fields.append(f"{path}.k_z_w_m_k or {path}.k_xy_w_m_k")
    if area_raw is None:
        missing_fields.append(f"{path}.area_m2")
    area_value = _req_positive(f"{path}.area_m2", area_raw) if area_raw is not None else None
    if missing_fields:
        missing.extend(missing_fields)
        return {
            "status": "UNVERIFIED",
            "missing": list(missing_fields),
            "k_z_w_m_k": kz,
            "k_xy_w_m_k": kxy,
        }
    assert k_value is not None and length_value is not None and area_value is not None
    assert node_a is not None and node_b is not None and direction is not None
    resistance = float(plane_wall_thermal_resistance(length_value, area_value, k_value))
    edge = _make_edge(
        node_a,
        node_b,
        resistance,
        source=path,
        method=f"plane_wall_thermal_resistance({direction})",
        details={
            "direction": direction,
            "k_w_m_k": k_value,
            "length_m": length_value,
            "area_m2": area_value,
            "k_z_w_m_k": kz,
            "k_xy_w_m_k": kxy,
        },
    )
    edges_out.append(edge)
    return {
        "status": "USED",
        "node_a": node_a,
        "node_b": node_b,
        "direction": direction,
        "rth_k_per_w": resistance,
        "k_z_w_m_k": kz,
        "k_xy_w_m_k": kxy,
    }


def _derive_topology(nodes: list[str], edges: list[dict[str, Any]], ambient: str = "ambient") -> str | None:
    if not edges:
        return None
    unknown = [n for n in nodes if n != ambient]
    pair_counts: dict[tuple[str, str], int] = {}
    for edge in edges:
        pair = tuple(sorted((edge["node_a"], edge["node_b"])))
        pair_counts[pair] = pair_counts.get(pair, 0) + 1
    if len(unknown) == 1:
        only_pair = tuple(sorted((unknown[0], ambient)))
        if set(pair_counts) == {only_pair}:
            return "single_node_parallel" if pair_counts[only_pair] > 1 else "single_node"
    all_incident_ambient = all(ambient in pair for pair in pair_counts)
    if all_incident_ambient:
        if any(count > 1 for count in pair_counts.values()):
            return "star_parallel"
        return "star"
    if len(pair_counts) == len(nodes) - 1:
        degree = {n: 0 for n in nodes}
        for a, b in pair_counts:
            degree[a] += 1
            degree[b] += 1
        leaves = [n for n, d in degree.items() if d == 1]
        if (
            len(leaves) == 2
            and degree.get(ambient) == 1
            and sum(1 for d in degree.values() if d == 2) == len(nodes) - 2
        ):
            return "series_chain"
    if any(count > 1 for count in pair_counts.values()):
        return "general_with_parallel_edges"
    return "general"


def _build_network_core(
    project: dict[str, Any], options: dict[str, Any], warnings: list[str], missing: list[str]
) -> dict[str, Any]:
    thermal_raw = project.get("thermal", None)
    if thermal_raw is None:
        thermal: dict[str, Any] = {}
    elif isinstance(thermal_raw, dict):
        thermal = thermal_raw
    else:
        raise ValueError(f"project.thermal must be an object, got {type(thermal_raw).__name__}")

    cooling_label = thermal.get("cooling")
    if cooling_label is not None and not isinstance(cooling_label, str):
        raise ValueError("project.thermal.cooling must be a string label")

    edges: list[dict[str, Any]] = []
    boundary_entries: list[dict[str, Any]] = []
    declared_nodes: list[str] | None = None
    declared_topo: str | None = None

    network_spec = thermal.get("network")
    if network_spec is not None:
        if not isinstance(network_spec, dict):
            raise ValueError("project.thermal.network must be an object")
        if network_spec.get("ambient_node") is not None:
            ambient_decl = _normalise_node_name(
                network_spec["ambient_node"], "project.thermal.network.ambient_node"
            )
            if ambient_decl != "ambient":
                raise ValueError("fixed boundary node name must normalize to 'ambient'")
        if network_spec.get("edges") is not None:
            edges.extend(
                _parse_edge_list(network_spec["edges"], "project.thermal.network.edges", missing)
            )
        if network_spec.get("nodes") is not None:
            declared_nodes = _parse_node_list(network_spec["nodes"], "project.thermal.network.nodes")
        if network_spec.get("topology") is not None:
            if not isinstance(network_spec["topology"], str):
                raise ValueError("project.thermal.network.topology must be a string")
            declared_topo = network_spec["topology"].strip().lower()
    elif thermal.get("topology") is not None:
        if not isinstance(thermal["topology"], str):
            raise ValueError("project.thermal.topology must be a string")
        declared_topo = thermal["topology"].strip().lower()

    if thermal.get("edges") is not None:
        edges.extend(_parse_edge_list(thermal["edges"], "project.thermal.edges", missing))
    if thermal.get("nodes") is not None:
        raw_nodes = thermal["nodes"]
        if isinstance(raw_nodes, list):
            parsed = _parse_node_list(raw_nodes, "project.thermal.nodes")
            if declared_nodes is None:
                declared_nodes = parsed
            else:
                for name in parsed:
                    if name not in declared_nodes:
                        declared_nodes.append(name)
        elif isinstance(raw_nodes, dict):
            warnings.append(
                "project.thermal.nodes as an object is ignored; provide network.nodes (list) or c_th_j_per_k."
            )
        else:
            raise ValueError("project.thermal.nodes must be a list of node names")

    # rth_k_per_w mapping
    if thermal.get("rth_k_per_w") is not None:
        raw_map = thermal["rth_k_per_w"]
        if not isinstance(raw_map, dict):
            raise ValueError("project.thermal.rth_k_per_w must be an object mapping node-pair -> Rth")
        for pair_key, value in raw_map.items():
            if not isinstance(pair_key, str):
                raise ValueError(f"project.thermal.rth_k_per_w key must be a string, got {pair_key!r}")
            node_a, node_b = _parse_pair_key(pair_key, "project.thermal.rth_k_per_w")
            if node_a == node_b:
                raise ValueError(f"project.thermal.rth_k_per_w[{pair_key!r}] is a self-loop")
            if value is None:
                missing.append(f"project.thermal.rth_k_per_w[{pair_key!r}]")
                continue
            rth = _req_positive(f"project.thermal.rth_k_per_w[{pair_key!r}]", value)
            edges.append(
                _make_edge(node_a, node_b, rth, source=f"project.thermal.rth_k_per_w[{pair_key!r}]", method="named_pair_mapping")
            )

    # Named rth_<a>_<b>_k_per_w keys
    for key, value in thermal.items():
        if not isinstance(key, str):
            continue
        if not (key.startswith("rth_") and key.endswith("_k_per_w")):
            continue
        if key in _RESERVED_RTH_KEYS:
            continue
        middle = key[len("rth_") : -len("_k_per_w")]
        if "_to_" in middle:
            a_raw, b_raw = middle.split("_to_", 1)
        elif middle.count("_") == 1:
            a_raw, b_raw = middle.split("_", 1)
        else:
            warnings.append(f"Unrecognized thermal key project.thermal.{key} ignored (not a node-pair resistance).")
            continue
        node_a = _normalise_node_name(a_raw, f"project.thermal.{key}")
        node_b = _normalise_node_name(b_raw, f"project.thermal.{key}")
        if node_a == node_b:
            raise ValueError(f"project.thermal.{key} is a self-loop at node {node_a!r}")
        if value is None:
            missing.append(f"project.thermal.{key}")
            continue
        rth = _req_positive(f"project.thermal.{key}", value)
        edges.append(
            _make_edge(node_a, node_b, rth, source=f"project.thermal.{key}", method="named_rth_key")
        )

    # Topology presets
    if declared_topo is not None and declared_topo not in (
        "general",
        "auto",
        "series",
        "chain",
        "star",
        "parallel",
    ):
        raise ValueError(
            f"Unsupported thermal topology {declared_topo!r}; expected 'series', 'star', 'parallel', 'general' or 'auto'"
        )
    if declared_topo in ("series", "chain"):
        order_raw = thermal.get("series_order", thermal.get("node_order"))
        rths_raw = thermal.get("series_rth_k_per_w")
        if order_raw is None:
            missing.append("project.thermal.series_order")
        if rths_raw is None:
            missing.append("project.thermal.series_rth_k_per_w")
        if order_raw is not None:
            order = _parse_node_list(order_raw, "project.thermal.series_order")
            if len(order) < 2:
                raise ValueError("project.thermal.series_order must contain at least two nodes")
            if order[-1] != "ambient":
                raise ValueError("project.thermal.series_order must end at 'ambient'")
            if len(set(order)) != len(order):
                raise ValueError("project.thermal.series_order must not repeat nodes")
            if rths_raw is not None:
                if isinstance(rths_raw, (str, bytes, Mapping)):
                    raise ValueError("project.thermal.series_rth_k_per_w must be a list of resistances")
                try:
                    rth_items = list(rths_raw)
                except TypeError as exc:
                    raise ValueError("project.thermal.series_rth_k_per_w must be a list of resistances") from exc
                if len(rth_items) != len(order) - 1:
                    raise ValueError(
                        f"project.thermal.series_rth_k_per_w must have len(series_order)-1={len(order)-1} entries, got {len(rth_items)}"
                    )
                for idx, value in enumerate(rth_items):
                    path = f"project.thermal.series_rth_k_per_w[{idx}]"
                    if value is None:
                        missing.append(path)
                        continue
                    rth = _req_positive(path, value)
                    edges.append(
                        _make_edge(
                            order[idx],
                            order[idx + 1],
                            rth,
                            source=path,
                            method="topology_series",
                        )
                    )
    elif declared_topo in ("star", "parallel"):
        mapping = (
            thermal.get("star_rth_k_per_w")
            if declared_topo == "star"
            else thermal.get("parallel_rth_k_per_w")
        )
        if mapping is None:
            mapping = thermal.get("rth_to_ambient_k_per_w")
        if mapping is None:
            missing.append(f"project.thermal.{'star' if declared_topo == 'star' else 'parallel'}_rth_k_per_w")
        elif not isinstance(mapping, dict):
            raise ValueError(f"project.thermal.{declared_topo}_rth_k_per_w must be an object mapping node -> Rth")
        else:
            for node_raw, value in mapping.items():
                path = f"project.thermal.{declared_topo}_rth_k_per_w[{node_raw!r}]"
                node = _normalise_node_name(node_raw, path)
                if node == "ambient":
                    raise ValueError(f"{path}: cannot connect ambient to itself")
                if value is None:
                    missing.append(path)
                    continue
                rth = _req_positive(path, value)
                edges.append(
                    _make_edge(node, "ambient", rth, source=path, method=f"topology_{declared_topo}_to_ambient")
                )

    via_records = _parse_via_arrays(project, thermal, missing, edges)
    pcb_meta = _parse_pcb_conduction(thermal, missing, warnings, edges)
    _parse_boundaries(thermal, missing, boundary_entries, edges)

    # c_th_j_per_k
    c_th: dict[str, float] = {}
    raw_c = thermal.get("c_th_j_per_k")
    if raw_c is not None:
        if not isinstance(raw_c, dict):
            raise ValueError("project.thermal.c_th_j_per_k must be an object mapping node -> Cth [J/K]")
        for key, value in raw_c.items():
            path = f"project.thermal.c_th_j_per_k[{key!r}]"
            node = _normalise_node_name(key, path)
            if node == "ambient":
                raise ValueError("fixed ambient node cannot have a thermal capacitance")
            if value is None:
                continue
            c_th[node] = _req_positive(path, value)

    edge_nodes: set[str] = set()
    for edge in edges:
        edge_nodes.add(edge["node_a"])
        edge_nodes.add(edge["node_b"])
    if declared_nodes is not None and edges:
        for name in declared_nodes:
            if name != "ambient" and name not in edge_nodes:
                raise ValueError(
                    f"declared thermal node {name!r} has no resistance edge (isolated node -> singular network)"
                )

    if edges:
        all_nodes = set(edge_nodes) | {"ambient"}
        if declared_nodes:
            all_nodes |= set(declared_nodes)
        for node in c_th:
            if node not in all_nodes:
                raise ValueError(
                    f"c_th_j_per_k references node {node!r} that has no resistance edge in the thermal network"
                )
        nodes = _order_nodes(all_nodes)
        # Connectivity check (singular network rejection) before any solve.
        adjacency: dict[str, set[str]] = {n: set() for n in nodes}
        for edge in edges:
            adjacency[edge["node_a"]].add(edge["node_b"])
            adjacency[edge["node_b"]].add(edge["node_a"])
        reached = {"ambient"}
        stack = ["ambient"]
        while stack:
            current = stack.pop()
            for neighbor in adjacency[current]:
                if neighbor not in reached:
                    reached.add(neighbor)
                    stack.append(neighbor)
        unreachable = [n for n in nodes if n not in reached]
        if unreachable:
            raise ValueError(
                "thermal network is singular: node(s) "
                + ", ".join(repr(n) for n in unreachable)
                + " are not connected to the fixed ambient boundary"
            )
    else:
        all_nodes = set(declared_nodes or []) | set(c_th.keys()) | {"winding", "core", "pcb", "ambient"}
        nodes = _order_nodes(all_nodes)
        if cooling_label is not None:
            warnings.append(
                f"Cooling label {cooling_label!r} is metadata only; no default convection coefficient h or external Rth is fabricated from it."
            )
        missing.append(
            "thermal network resistance: thermal.edges / thermal.boundary (rth_ext_k_per_w or h_conv_w_m2_k+area_m2) / rth_<node_a>_<node_b>_k_per_w / via_array / pcb_conduction"
        )

    topology = _derive_topology(nodes, edges)
    boundary = {
        "cooling_label": cooling_label,
        "cooling_label_is_label_only": cooling_label is not None,
        "ambient_temp_c": None,
        "ambient_temp_k": None,
        "ambient_source": None,
        "numeric_boundary_supplied": bool(boundary_entries),
        "entries": boundary_entries,
        "any_boundary_path_wired": any(
            edge["node_a"] == "ambient" or edge["node_b"] == "ambient" for edge in edges
        ),
    }
    return {
        "nodes": nodes,
        "edges": edges,
        "ambient_node": "ambient",
        "topology": topology,
        "topology_declared": declared_topo,
        "c_th": c_th,
        "via_array": via_records or None,
        "pcb_effective_k": pcb_meta,
        "boundary": boundary,
        "thermal": thermal,
        "cooling_label": cooling_label,
    }


# ---------------------------------------------------------------------------
# Loss resolution
# ---------------------------------------------------------------------------


def _extract_losses_from_mapping(
    mapping: Any, label: str, path_prefix: str
) -> dict[str, Any]:
    if not isinstance(mapping, dict):
        raise ValueError(f"{path_prefix} must be an object")
    direct: dict[str, Any] = {}
    for key, value in mapping.items():
        if isinstance(key, str):
            direct[key.strip().lower()] = value
    summary: dict[str, Any] = {}
    raw_summary = mapping.get("summary")
    if isinstance(raw_summary, dict):
        for key, value in raw_summary.items():
            if isinstance(key, str):
                summary[key.strip().lower()] = value

    sources: dict[str, dict[str, Any]] = {}
    for name in _CANONICAL_LOSS:
        value: float | None = None
        origin: str | None = None
        for layer_name, layer_map in (("direct", direct), ("summary", summary)):
            for key in _LOSS_KEY_SYNONYMS[name]:
                if key in layer_map and layer_map[key] is not None:
                    value = _req_nonnegative(f"{path_prefix}.{layer_name}.{key}", layer_map[key])
                    origin = f"{label}.{layer_name}.{key}"
                    break
            if value is not None:
                break
        sources[name] = {"power_w": value, "origin": origin}

    ref_temp_c: float | None = None
    ref_temp_source: str | None = None
    for layer_name, layer_map in (("direct", direct), ("summary", summary)):
        for key in (
            "copper_loss_ref_temp_c",
            "copper_temperature_c",
            "copper_temp_c",
            "winding_temperature_c",
            "t_ref_c",
            "ref_temp_c",
        ):
            if key in layer_map and layer_map[key] is not None:
                temp = _req_real(f"{path_prefix}.{layer_name}.{key}", layer_map[key])
                if not temp > -273.15:
                    raise ValueError(f"{path_prefix}.{layer_name}.{key} must be above absolute zero")
                ref_temp_c = float(temp)
                ref_temp_source = f"{label}.{layer_name}.{key}"
                break
        if ref_temp_c is not None:
            break

    other_node: str | None = None
    other_node_source: str | None = None
    for layer_name, layer_map in (("direct", direct), ("summary", summary)):
        for key in ("p_other_node", "other_node", "other_target_node"):
            if key in layer_map and layer_map[key] is not None:
                other_node = _normalise_node_name(layer_map[key], f"{path_prefix}.{layer_name}.{key}")
                other_node_source = f"{label}.{layer_name}.{key}"
                break
        if other_node is not None:
            break

    recognized = any(sources[n]["origin"] is not None for n in _CANONICAL_LOSS) or (
        ref_temp_c is not None
    ) or (other_node is not None)
    return {
        "sources": sources,
        "ref_temp_c": ref_temp_c,
        "ref_temp_source": ref_temp_source,
        "other_node": other_node,
        "other_node_source": other_node_source,
        "recognized": recognized,
    }


def _resolve_losses(
    project: dict[str, Any],
    operating: dict[str, Any] | None,
    loss_result: dict[str, Any] | None,
    options: dict[str, Any],
    thermal: dict[str, Any],
    warnings: list[str],
) -> dict[str, Any]:
    explicit_candidates: list[tuple[str, Any]] = [
        ("options.losses", options.get("losses")),
        ("operating.losses", (operating or {}).get("losses")),
        ("project.thermal.losses", thermal.get("losses")),
        ("project.losses", project.get("losses")),
    ]
    if loss_result is not None:
        if any(mapping is not None for _, mapping in explicit_candidates):
            warnings.append(
                "Both loss_result and explicit losses were supplied; loss_result takes precedence."
            )
        ext = _extract_losses_from_mapping(loss_result, "loss_result", "loss_result")
        if not ext["recognized"]:
            raise ValueError(
                "loss_result does not contain recognized loss fields (p_cu_w/p_core_w/p_via_w/p_other_w or summary.*)"
            )
        raw_status = loss_result.get("status")
        status = raw_status if isinstance(raw_status, str) else "PROVIDED"
        if status not in ("VALID", "PROVIDED"):
            warnings.append(
                f"Loss source loss_result has status {status}; the thermal result inherits this caveat."
            )
        ext.update({"origin": "loss_result", "source_status": status})
        if project.get("design_schema") == "PM-V1-R2":
            summary = loss_result.get("summary") or {}
            if summary.get("geometry_hash"):
                ext["design_inputs"] = {
                    key: summary.get(key) for key in ("geometry_hash", "layout_hash", "frequency_hz",
                                                       "primary_current_rms_a", "secondary_current_rms_a")
                }
        return ext

    for label, mapping in explicit_candidates:
        if mapping is None:
            continue
        if not isinstance(mapping, dict):
            raise ValueError(f"{label} must be an object")
        ext = _extract_losses_from_mapping(mapping, label, label)
        if not ext["recognized"]:
            raise ValueError(
                f"{label} contains no recognized loss fields (p_cu_w/p_core_w/p_via_w/p_other_w)"
            )
        ext.update({"origin": "explicit", "source_status": "EXPLICIT"})
        return ext

    geometry_required = project.get("design_schema") == "PM-V1-R2"
    auto_ext: dict[str, Any] | None = None
    auto_origin: str | None = None
    auto_status: str | None = None
    try:
        from planarmag.studio import loss_analyzer as _la

        auto_res = _la.analyze_losses(project, operating)
        if geometry_required and auto_res.get("ok") is False:
            raise ValueError(f"geometry loss rejected: {auto_res.get('status')}")
        ext = _extract_losses_from_mapping(auto_res, "analyze_losses", "analyze_losses")
        if geometry_required:
            ext["core"] = auto_res.get("core")
        usable = any(ext["sources"][n]["power_w"] is not None for n in ("p_cu_w", "p_core_w", "p_via_w"))
        if ext["recognized"] and usable:
            auto_ext = ext
            auto_origin = "auto.analyze_losses"
            raw_status = auto_res.get("status") if isinstance(auto_res, dict) else None
            auto_status = raw_status if isinstance(raw_status, str) else "UNKNOWN"
        else:
            warnings.append(
                "Auto loss source analyze_losses returned no usable copper/core/via loss values."
            )
    except Exception as exc:  # noqa: BLE001 - read-only optional dependency fallback
        warnings.append(
            f"Auto loss source analyze_losses unavailable/failed ({type(exc).__name__}: {exc})."
        )

    if auto_ext is None and not geometry_required:
        try:
            from planarmag.studio import design_theory as _dt

            dt_res = _dt.calculate_all(project)
            if isinstance(dt_res, dict) and dt_res.get("ok") and isinstance(dt_res.get("summary"), dict):
                ext = _extract_losses_from_mapping(dt_res, "design_theory", "design_theory")
                usable = any(
                    ext["sources"][n]["power_w"] is not None for n in ("p_cu_w", "p_core_w", "p_via_w")
                )
                if ext["recognized"] and usable:
                    auto_ext = ext
                    auto_origin = "auto.design_theory"
                    raw_status = dt_res.get("status")
                    auto_status = raw_status if isinstance(raw_status, str) else "UNKNOWN"
                else:
                    warnings.append(
                        "Auto loss source design_theory returned no usable copper/core/via loss values."
                    )
            else:
                ok_val = dt_res.get("ok") if isinstance(dt_res, dict) else None
                st_val = dt_res.get("status") if isinstance(dt_res, dict) else None
                warnings.append(
                    f"Auto loss source design_theory did not produce a valid calculation (ok={ok_val!r}, status={st_val!r})."
                )
        except Exception as exc:  # noqa: BLE001 - read-only optional dependency fallback
            warnings.append(
                f"Auto loss source design_theory unavailable/failed ({type(exc).__name__}: {exc})."
            )

    if auto_ext is None:
        empty = {
            "sources": {n: {"power_w": None, "origin": None} for n in _CANONICAL_LOSS},
            "ref_temp_c": None,
            "ref_temp_source": None,
            "other_node": None,
            "other_node_source": None,
            "recognized": False,
            "origin": "none",
            "source_status": None,
        }
        return empty
    if auto_status != "VALID":
        warnings.append(
            f"Loss source {auto_origin} has status {auto_status}; the thermal result inherits this caveat (see that source's warnings/limitations)."
        )
    auto_ext.update({"origin": auto_origin, "source_status": auto_status})
    return auto_ext


def _parse_loss_nodes(thermal: dict[str, Any], options: dict[str, Any]) -> dict[str, str]:
    raw = options.get("loss_nodes") if options.get("loss_nodes") is not None else thermal.get("loss_nodes")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("loss_nodes must be an object mapping loss name -> node name")
    out: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            raise ValueError(f"loss_nodes key must be a string, got {key!r}")
        canonical = _LOSS_NODE_ALIASES.get(key.strip().lower())
        if canonical is None:
            raise ValueError(
                f"loss_nodes has unknown loss key {key!r}; expected p_cu_w/p_core_w/p_via_w/p_other_w"
            )
        node = _normalise_node_name(value, f"loss_nodes[{key!r}]")
        if node == "ambient":
            raise ValueError(f"loss_nodes[{key!r}] cannot target the fixed ambient node")
        out[canonical] = node
    return out


# ---------------------------------------------------------------------------
# Options: coupling, core temperature model, transient request
# ---------------------------------------------------------------------------


def _parse_coupling_config(options: dict[str, Any], ambient_c: float | None) -> dict[str, Any]:
    coupling_raw = options.get("coupling", None)
    if coupling_raw is not None and not isinstance(coupling_raw, (dict, bool)):
        raise ValueError("options.coupling must be an object or boolean")
    coupling_dict: dict[str, Any] = coupling_raw if isinstance(coupling_raw, dict) else {}

    flags: list[bool] = []
    if isinstance(coupling_raw, bool):
        flags.append(coupling_raw)
    elif isinstance(coupling_raw, dict):
        if "enabled" in coupling_raw and coupling_raw["enabled"] is not None:
            flags.append(_req_bool("options.coupling.enabled", coupling_raw["enabled"]))
        else:
            flags.append(True)
    for key in ("electrothermal", "iterate"):
        if key in options and options[key] is not None:
            flags.append(_req_bool(f"options.{key}", options[key]))
    if "mode" in options and options["mode"] is not None:
        if not isinstance(options["mode"], str):
            raise ValueError("options.mode must be a string")
        mode = options["mode"].strip().lower()
        if mode in ("electrothermal", "coupled", "coupled_iteration", "iterate"):
            flags.append(True)
        elif mode in ("steady", "direct", "steady_state", "uncoupled"):
            flags.append(False)
        else:
            raise ValueError(
                f"Unsupported options.mode {options['mode']!r}; expected 'electrothermal' or 'steady'"
            )
    enabled = any(flags)

    def pick(keys: tuple[str, ...]) -> tuple[Any, str | None]:
        for key in keys:
            if key in coupling_dict and coupling_dict[key] is not None:
                return coupling_dict[key], f"options.coupling.{key}"
        for key in keys:
            if key in options and options[key] is not None:
                return options[key], f"options.{key}"
        return None, None

    method_raw, method_src = pick(("method", "coupling_method"))
    if method_raw is None:
        method = "scale_copper"
        method_src = "default"
    else:
        if not isinstance(method_raw, str):
            raise ValueError("coupling method must be a string")
        method_norm = method_raw.strip().lower()
        if method_norm in ("scale_copper", "scaling", "rho_scaling"):
            method = "scale_copper"
        elif method_norm in ("reanalyze_losses", "reanalyze", "analyze_losses"):
            method = "reanalyze_losses"
        else:
            raise ValueError(
                f"Unsupported coupling method {method_raw!r}; expected 'scale_copper' or 'reanalyze_losses'"
            )

    max_iter_raw, _ = pick(("max_iter", "max_iterations"))
    max_iter = 50 if max_iter_raw is None else _req_int_positive("max_iter", max_iter_raw, maximum=100_000)

    tol_temp_raw, _ = pick(("tol_temp_k", "tol_temperature_k"))
    tol_temp_k = 0.01 if tol_temp_raw is None else _req_positive("tol_temp_k", tol_temp_raw)

    tol_loss_raw, _ = pick(("tol_loss_w", "tol_power_w"))
    tol_loss_w = 1e-4 if tol_loss_raw is None else _req_positive("tol_loss_w", tol_loss_raw)

    damping_raw, _ = pick(("damping",))
    damping = 1.0 if damping_raw is None else _req_real("damping", damping_raw)
    if not (0.0 < damping <= 1.0):
        raise ValueError(f"damping must satisfy 0 < damping <= 1, got {damping!r}")

    initial_raw, _ = pick(("initial_winding_temp_c", "initial_temp_c"))
    initial_winding_temp_c: float | None = None
    if initial_raw is not None:
        initial_winding_temp_c = _req_real("initial_winding_temp_c", initial_raw)
        if not initial_winding_temp_c > -273.15:
            raise ValueError("initial_winding_temp_c must be above absolute zero")

    ref_temp_raw, ref_temp_src = pick(("copper_loss_ref_temp_c", "ref_temp_c", "loss_ref_temp_c"))
    copper_loss_ref_temp_c: float | None = None
    if ref_temp_raw is not None:
        copper_loss_ref_temp_c = _req_real("copper_loss_ref_temp_c", ref_temp_raw)
        if not copper_loss_ref_temp_c > -273.15:
            raise ValueError("copper_loss_ref_temp_c must be above absolute zero")

    runaway_raw, _ = pick(("runaway_temp_c", "temperature_cap_c"))
    runaway_temp_c = 1500.0 if runaway_raw is None else _req_real("runaway_temp_c", runaway_raw)
    if not runaway_temp_c > -273.15:
        raise ValueError("runaway_temp_c must be above absolute zero")
    if ambient_c is not None and not runaway_temp_c > ambient_c:
        raise ValueError(
            f"runaway_temp_c ({runaway_temp_c!r}) must be greater than ambient_c ({ambient_c!r})"
        )

    rho20_raw, rho20_src = pick(("rho20_ohm_m", "copper_rho20_ohm_m"))
    rho20 = _req_positive("rho20_ohm_m", rho20_raw) if rho20_raw is not None else None

    alpha_raw, alpha_src = pick(("alpha_per_k", "copper_alpha_per_k", "temperature_coefficient_per_k"))
    alpha = _req_positive("alpha_per_k", alpha_raw) if alpha_raw is not None else None

    core_model_raw, core_model_src = pick(("core_loss_temperature_model",))
    return {
        "enabled": enabled,
        "method": method,
        "method_source": method_src,
        "max_iter": max_iter,
        "tol_temp_k": tol_temp_k,
        "tol_loss_w": tol_loss_w,
        "damping": damping,
        "initial_winding_temp_c": initial_winding_temp_c,
        "copper_loss_ref_temp_c": copper_loss_ref_temp_c,
        "copper_loss_ref_temp_source": ref_temp_src,
        "runaway_temp_c": runaway_temp_c,
        "rho20_ohm_m": rho20,
        "rho20_source": rho20_src,
        "alpha_per_k": alpha,
        "alpha_source": alpha_src,
        "core_loss_temperature_model": core_model_raw,
        "core_loss_temperature_model_source": core_model_src,
    }


def _parse_core_temp_model(raw: Any, source_label: str | None, warnings: list[str]) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("core_loss_temperature_model must be an object")
    mtype = raw.get("type", raw.get("model"))
    if not isinstance(mtype, str):
        raise ValueError("core_loss_temperature_model requires a string 'type' ('linear' or 'exponential')")
    kind_raw = mtype.strip().lower()
    if kind_raw in ("linear", "linear_factor"):
        kind = "linear"
    elif kind_raw in ("exponential", "exp", "exp_factor", "exponential_factor"):
        kind = "exponential"
    else:
        raise ValueError(
            f"Unsupported core_loss_temperature_model type {mtype!r}; expected 'linear' or 'exponential'"
        )
    t_ref_raw = raw.get("t_ref_c", raw.get("reference_temp_c"))
    slope_raw = raw.get("slope_per_k", raw.get("slope_per_c", raw.get("k_per_k")))
    if t_ref_raw is None:
        raise ValueError("core_loss_temperature_model requires t_ref_c (or reference_temp_c)")
    if slope_raw is None:
        raise ValueError("core_loss_temperature_model requires slope_per_k (or slope_per_c)")
    t_ref = _req_real("core_loss_temperature_model.t_ref_c", t_ref_raw)
    if not t_ref > -273.15:
        raise ValueError("core_loss_temperature_model.t_ref_c must be above absolute zero")
    slope = _req_real("core_loss_temperature_model.slope_per_k", slope_raw)
    limits = raw.get("temperature_range_c")
    if limits is not None:
        if not isinstance(limits, (tuple, list)) or len(limits) != 2:
            raise ValueError("core_loss_temperature_model.temperature_range_c requires [min_c, max_c]")
        lower, upper = (_req_real("temperature_range_c", t) for t in limits)
        if not (-273.15 < lower < upper and lower <= t_ref <= upper):
            raise ValueError("temperature_range_c must include the core loss reference temperature")
        limits = [lower, upper]
    source = raw.get("source")
    if source is not None and not isinstance(source, str):
        raise ValueError("core_loss_temperature_model.source must be a string")
    if source is None or not source.strip():
        warnings.append(
            "Explicit core_loss_temperature_model has no 'source' provenance string; numeric factor used as supplied."
        )
    return {
        "type": kind,
        "t_ref_c": float(t_ref),
        "temperature_range_c": limits,
        "slope_per_k": float(slope),
        "source": source,
        "model_source": source_label or "project.thermal.core_loss_temperature_model",
        "formula": (
            "factor(T)=1+slope_per_k*(T-t_ref_c)"
            if kind == "linear"
            else "factor(T)=exp(slope_per_k*(T-t_ref_c))"
        ),
    }


def _material_temp_model(core, project, reference_w):
    """Keep the very same material record, frequency and B during iteration."""
    lookup = core.get("lookup") or {}
    if lookup.get("k_source") != "vendor_temperature_polynomial" or not reference_w:
        return None
    from planarmag.analytical.core_materials import steinmetz_loss_density

    conditions = {
        "material": core["material"], "record_id": lookup["record_id"],
        "frequency_hz": core["frequency_hz"], "b_pk_t": core["b_pk_t"],
        "allow_extrapolation": lookup.get("extrapolation") is True,
    }
    if project["frequency_hz"] != conditions["frequency_hz"]:
        raise ValueError("Stale core loss: frequency changed")
    expected = {"material": core["material"], "ve_m3": core["ve_m3"], "b_pk_t": core["b_pk_t"],
                "record_id": lookup["record_id"], "temperature_c": core["temperature_c"]}
    for key, value in expected.items():
        if key in project["core"] and project["core"][key] != value:
            raise ValueError(f"Stale core loss: {key} changed")
    if conditions["allow_extrapolation"] and project["core"].get("allow_extrapolation") is False:
        raise ValueError("Stale core loss: extrapolation disabled")
    ref = steinmetz_loss_density(**conditions, temperature_c=core["temperature_c"])
    if not math.isclose(ref["pv_w_m3"] * core["ve_m3"], reference_w, rel_tol=1e-8):
        raise ValueError("Stale core loss: reference power differs from the selected material record")
    model = ref["conditions"]["record_temperature_model"]
    bounds = model["temperature_bound_c"]
    return {
        "type": model["type"], "source": lookup["record_id"], "model_source": lookup.get("source_url"),
        "t_ref_c": core["temperature_c"], "temperature_range_c": [bounds["min"], bounds["max"]],
        "bounds_declared": model["temperature_validity_range_declared"],
        "reference_pv_w_m3": ref["pv_w_m3"], "conditions": conditions,
    }


def _core_temp_factor(model: dict[str, Any], temp_c: float) -> float:
    limits = model.get("temperature_range_c")
    if limits and not limits[0] <= temp_c <= limits[1]:
        raise ValueError(f"Core temperature {temp_c:g} degC outside temperature_range_c={limits}")
    if model["type"] == "vendor_temperature_polynomial":
        from planarmag.analytical.core_materials import steinmetz_loss_density

        current = steinmetz_loss_density(**model["conditions"], temperature_c=temp_c)
        return current["pv_w_m3"] / model["reference_pv_w_m3"]
    delta = temp_c - model["t_ref_c"]
    if model["type"] == "linear":
        return 1.0 + model["slope_per_k"] * delta
    try:
        return math.exp(model["slope_per_k"] * delta)
    except OverflowError:
        return float("inf")


def _parse_transient_request(options: dict[str, Any]) -> dict[str, Any] | None:
    raw = options.get("transient")
    t_raw = options.get("t_s", options.get("time_s"))
    pulse_raw = options.get("pulse_duration_s", options.get("time_on_s"))
    node_raw = options.get("transient_node", options.get("node"))
    requested = False
    if raw is not None and raw is not False:
        if raw is True:
            requested = True
        elif isinstance(raw, dict):
            if raw.get("enabled") is False:
                requested = False
                raw = None
            else:
                requested = True
                if raw.get("t_s") is not None:
                    t_raw = raw["t_s"]
                if raw.get("time_s") is not None:
                    t_raw = raw["time_s"]
                if raw.get("pulse_duration_s") is not None:
                    pulse_raw = raw["pulse_duration_s"]
                if raw.get("time_on_s") is not None:
                    pulse_raw = raw["time_on_s"]
                if raw.get("node") is not None:
                    node_raw = raw["node"]
                if raw.get("transient_node") is not None:
                    node_raw = raw["transient_node"]
        elif raw is False:
            pass
        else:
            raise ValueError("options.transient must be an object or boolean")
    if t_raw is not None or pulse_raw is not None:
        requested = True
    if not requested:
        return None
    t_s: float | None = None
    if t_raw is not None:
        t_s = _req_nonnegative("t_s", t_raw)
    pulse_s: float | None = None
    if pulse_raw is not None:
        pulse_s = _req_positive("pulse_duration_s", pulse_raw)
        if t_s is None:
            raise ValueError("pulse_duration_s requires t_s (evaluation time)")
    node: str | None = None
    if node_raw is not None:
        node = _normalise_node_name(node_raw, "transient_node")
        if node == "ambient":
            raise ValueError("transient_node cannot be the fixed ambient node")
    return {"t_s": t_s, "pulse_duration_s": pulse_s, "node": node}


def _resolve_copper_model(
    project: dict[str, Any],
    cfg: dict[str, Any],
    loss_info: dict[str, Any],
    warnings: list[str],
) -> dict[str, Any]:
    thermal = project.get("thermal") if isinstance(project.get("thermal"), dict) else {}
    winding = project.get("winding") if isinstance(project.get("winding"), dict) else {}

    rho20: float | None = None
    rho20_source: str | None = None
    if cfg["rho20_ohm_m"] is not None:
        rho20 = _req_positive("rho20_ohm_m", cfg["rho20_ohm_m"])
        rho20_source = cfg["rho20_source"]
    else:
        for label, src in (("project.thermal", thermal), ("project.winding", winding)):
            for key in ("copper_rho20_ohm_m", "rho20_ohm_m"):
                if key in src and src[key] is not None:
                    rho20 = _req_positive(f"{label}.{key}", src[key])
                    rho20_source = f"{label}.{key}"
                    break
            if rho20 is not None:
                break
    if rho20 is None and project.get("design_schema") == "PM-V1-R2" and winding.get("sigma_s_m") is not None:
        rho20 = 1.0 / _req_positive("project.winding.sigma_s_m", winding["sigma_s_m"])
        rho20_source = "1/project.winding.sigma_s_m at 20 degC"
    if rho20 is None:
        rho20 = float(COPPER_RHO_20_OHM_M)
        rho20_source = "planarmag.core.constants.COPPER_RHO_20_OHM_M (conventional copper at 20 degC)"

    alpha: float | None = None
    alpha_source: str | None = None
    if cfg["alpha_per_k"] is not None:
        alpha = _req_positive("alpha_per_k", cfg["alpha_per_k"])
        alpha_source = cfg["alpha_source"]
    else:
        for label, src in (("project.thermal", thermal), ("project.winding", winding)):
            for key in ("copper_alpha_per_k", "alpha_per_k", "temperature_coefficient_per_k"):
                if key in src and src[key] is not None:
                    alpha = _req_positive(f"{label}.{key}", src[key])
                    alpha_source = f"{label}.{key}"
                    break
            if alpha is not None:
                break
    if alpha is None:
        alpha = float(COPPER_ALPHA_20_PER_K)
        alpha_source = "planarmag.core.constants.COPPER_ALPHA_20_PER_K (conventional copper alpha)"

    t_ref: float | None = None
    t_ref_source: str | None = None
    if cfg["copper_loss_ref_temp_c"] is not None:
        t_ref = float(cfg["copper_loss_ref_temp_c"])
        t_ref_source = cfg["copper_loss_ref_temp_source"] or "options.copper_loss_ref_temp_c"
    elif loss_info.get("ref_temp_c") is not None:
        t_ref = float(loss_info["ref_temp_c"])
        t_ref_source = loss_info.get("ref_temp_source") or "loss source copper temperature"
    else:
        for key in ("copper_loss_ref_temp_c", "copper_temperature_c"):
            if key in thermal and thermal[key] is not None:
                t_ref = _req_real(f"project.thermal.{key}", thermal[key])
                if not t_ref > -273.15:
                    raise ValueError(f"project.thermal.{key} must be above absolute zero")
                t_ref_source = f"project.thermal.{key}"
                break
    if t_ref is None:
        t_ref = float(REFERENCE_TEMP_C)
        t_ref_source = "default 20.0 degC reference temperature of the rho20 model"
        warnings.append(
            "Copper loss reference temperature not supplied; assumed 20.0 degC (the rho20 reference). "
            "Provide copper_loss_ref_temp_c explicitly if the copper loss was evaluated at another temperature."
        )
    if not t_ref > -273.15:
        raise ValueError("copper loss reference temperature must be above absolute zero")
    rho_ref = float(copper_resistivity(t_ref, rho20, alpha))
    return {
        "formula": "rho(T)=rho20*[1+alpha*(T-20)]",
        "rho20_ohm_m": float(rho20),
        "alpha_per_k": float(alpha),
        "reference_temp_c": float(REFERENCE_TEMP_C),
        "rho20_source": rho20_source,
        "alpha_source": alpha_source,
        "loss_reference_temp_c": float(t_ref),
        "loss_reference_temp_source": t_ref_source,
        "rho_at_loss_reference_ohm_m": rho_ref,
    }


# ---------------------------------------------------------------------------
# Steady-state solver and electro-thermal iteration
# ---------------------------------------------------------------------------


def _assemble_power_by_node(
    nodes_order: list[str], targets: dict[str, str], values: dict[str, float | None]
) -> dict[str, float]:
    power = {n: 0.0 for n in nodes_order}
    for name in _CANONICAL_LOSS:
        value = values.get(name)
        if value is not None and float(value) != 0.0:
            power[targets[name]] += float(value)
    return power


def _evaluate_steady(
    nodes_order: list[str],
    net_edges: list[dict[str, Any]],
    ambient_c: float,
    ambient_k: float,
    power_by_node: dict[str, float],
) -> dict[str, Any]:
    index = {n: i for i, n in enumerate(nodes_order)}
    edge_objects = [
        ThermalResistanceEdge(index[e["node_a"]], index[e["node_b"]], e["rth_k_per_w"]) for e in net_edges
    ]
    powers = [0.0] * len(nodes_order)
    for node, value in power_by_node.items():
        if node not in index:
            raise ValueError(f"power assigned to unknown thermal node {node!r}")
        powers[index[node]] += float(value)
    if powers[index["ambient"]] != 0.0:
        raise ValueError("cannot inject heat into the fixed ambient node")
    fixed = {index["ambient"]: ambient_k}
    solve = solve_thermal_network_1d(len(nodes_order), edge_objects, powers, fixed)
    temps_k = [float(t) for t in solve.node_temperatures_k]
    for i, temp_k in enumerate(temps_k):
        if not (math.isfinite(temp_k) and temp_k > 0.0):
            raise ValueError(f"thermal network temperature at node {nodes_order[i]!r} is non-finite or <= 0 K")
    temps_c = [t - 273.15 for t in temps_k]
    rises_k = [t - ambient_k for t in temps_k]
    flows = [float(f) for f in solve.branch_heat_flows_w]
    flow_residual = 0.0
    for edge, flow in zip(net_edges, flows):
        ta = temps_k[index[edge["node_a"]]]
        tb = temps_k[index[edge["node_b"]]]
        expected = (ta - tb) / edge["rth_k_per_w"]
        residual = abs(flow - expected)
        if not math.isfinite(residual):
            raise ValueError("thermal edge flow consistency residual is non-finite")
        flow_residual = max(flow_residual, residual)
    matrix = _conductance_matrix(nodes_order, net_edges)
    cond = float(np.linalg.cond(matrix))
    if not (math.isfinite(cond) and cond > 0.0):
        raise ValueError("thermal conductance matrix is singular or ill-conditioned")
    if cond > 1e14:
        raise ValueError(f"thermal conductance matrix is too ill-conditioned (cond={cond:.3e})")
    total_power = sum(powers[i] for i, n in enumerate(nodes_order) if n != "ambient")
    return {
        "temperatures_k": temps_k,
        "temperatures_c": temps_c,
        "rises_k": rises_k,
        "branch_flows_w": flows,
        "boundary_heat_out_w": float(solve.boundary_heat_out_w),
        "energy_residual_w": float(solve.energy_residual_w),
        "total_power_injection_w": float(solve.total_power_injection_w),
        "total_power_w": float(total_power),
        "max_edge_flow_residual_w": float(flow_residual),
        "condition_number": cond,
        "conductance_matrix_w_per_k": [[float(x) for x in row] for row in matrix.tolist()],
    }


def _make_iter_record(
    iteration: int,
    mode: str,
    *,
    converged: bool,
    status: str,
    node_inputs: dict[str, float] | None,
    node_temps: dict[str, float] | None,
    p_cu_w: float | None,
    p_core_w: float | None,
    p_via_w: float | None,
    p_other_w: float | None,
    max_map_change_k: float | None,
    winding_map_change_k: float | None,
    delta_p_cu_w: float | None,
    delta_p_core_w: float | None,
    driving_node: str | None,
    error: str | None = None,
) -> dict[str, Any]:
    t_winding = None if node_temps is None else node_temps.get("winding")
    t_core = None if node_temps is None else node_temps.get("core")
    if node_temps:
        hotspot_node = max(node_temps, key=lambda n: node_temps[n])
        max_temp = float(node_temps[hotspot_node])
    else:
        hotspot_node = None
        max_temp = None
    total_power: float | None
    if any(v is not None for v in (p_cu_w, p_core_w, p_via_w, p_other_w)):
        total_power = float(sum(v for v in (p_cu_w, p_core_w, p_via_w, p_other_w) if v is not None))
    else:
        total_power = None
    return {
        "iteration": int(iteration),
        "mode": mode,
        "converged": bool(converged),
        "status": status,
        "node_temperatures_input_c": node_inputs,
        "node_temperatures_c": node_temps,
        "t_winding_c": t_winding,
        "t_core_c": t_core,
        "max_temp_c": max_temp,
        "hotspot_node": hotspot_node,
        "p_cu_w": p_cu_w,
        "p_core_w": p_core_w,
        "p_via_w": p_via_w,
        "p_other_w": p_other_w,
        "p_total_w": total_power,
        "max_map_change_k": max_map_change_k,
        "winding_map_change_k": winding_map_change_k,
        "delta_p_cu_w": delta_p_cu_w,
        "delta_p_core_w": delta_p_core_w,
        "driving_node": driving_node,
        "error": error,
    }


def _iterate_electrothermal_core(
    project: dict[str, Any],
    operating: dict[str, Any] | None,
    cfg: dict[str, Any],
    net: dict[str, Any],
    loss_info: dict[str, Any],
    targets: dict[str, str],
    ambient_c: float,
    ambient_k: float,
    core_model: dict[str, Any] | None,
    warnings: list[str],
) -> dict[str, Any]:
    nodes_order: list[str] = net["nodes"]
    unknown = [n for n in nodes_order if n != "ambient"]
    base = {name: loss_info["sources"][name]["power_w"] for name in _CANONICAL_LOSS}
    p_cu_ref = base["p_cu_w"]
    p_core_ref = base["p_core_w"]
    p_via = base["p_via_w"]
    p_other = base["p_other_w"]
    method = cfg["method"]

    copper_model: dict[str, Any] | None = None
    update_via = project.get("design_schema") == "PM-V1-R2" and bool(p_via)
    if (method == "scale_copper" and p_cu_ref is not None) or update_via:
        copper_model = _resolve_copper_model(project, cfg, loss_info, warnings)
    if core_model is None and p_core_ref is not None and p_core_ref > 0.0:
        warnings.append(
            "Core loss is held temperature-independent during electro-thermal iteration "
            "(no explicit core_loss_temperature_model / Steinmetz temperature factor supplied)."
        )

    t_in = {n: float(ambient_c) for n in unknown}
    if cfg["initial_winding_temp_c"] is not None:
        if "winding" not in unknown:
            raise ValueError("initial_winding_temp_c requires a 'winding' node in the thermal network")
        t_in["winding"] = float(cfg["initial_winding_temp_c"])

    history: list[dict[str, Any]] = []
    prev_p: dict[str, float | None] | None = None
    converged = False
    failed = False
    termination = "max_iter_reached"
    last_solved: dict[str, Any] | None = None
    last_power_by_node: dict[str, float] = {n: 0.0 for n in nodes_order}
    last_vals: dict[str, float | None] = dict(base)
    signed_residuals: list[float] = []
    sign_changes = 0
    prev_sign = 0
    reanalyze_statuses: list[str | None] = []
    core_node = targets["p_core_w"] if targets["p_core_w"] in unknown else None
    winding_node = targets["p_cu_w"]

    for k in range(1, cfg["max_iter"] + 1):
        try:
            p_cu = p_cu_ref
            if p_cu_ref is not None:
                if method == "scale_copper":
                    assert copper_model is not None
                    rho_t = float(
                        copper_resistivity(t_in[winding_node], copper_model["rho20_ohm_m"], copper_model["alpha_per_k"])
                    )
                    p_cu = float(p_cu_ref * (rho_t / copper_model["rho_at_loss_reference_ohm_m"]))
                else:
                    op = dict(operating) if operating else {}
                    op["copper_temperature_c"] = t_in[winding_node]
                    from planarmag.studio import loss_analyzer as _la

                    re_res = _la.analyze_losses(project, op)
                    if project.get("design_schema") == "PM-V1-R2" and re_res.get("ok") is False:
                        raise ValueError(f"geometry loss rejected: {re_res.get('status')}")
                    if k == 1 and loss_info.get("design_inputs"):
                        summary = re_res.get("summary") or {}
                        for key, expected in loss_info["design_inputs"].items():
                            if summary.get(key) != expected:
                                raise ValueError(f"Stale geometry loss: {key} changed")
                    reanalyze_statuses.append(re_res.get("status") if isinstance(re_res, dict) else None)
                    ext = _extract_losses_from_mapping(
                        re_res, f"reanalyze_losses[iter {k}]", f"reanalyze_losses[iter {k}]"
                    )
                    p_cu_new = ext["sources"]["p_cu_w"]["power_w"]
                    if p_cu_new is None:
                        raise ValueError("analyze_losses returned no copper loss during electro-thermal iteration")
                    p_cu = float(p_cu_new)
                if not (math.isfinite(p_cu) and p_cu >= 0.0):
                    raise ValueError("copper loss is non-finite or negative during electro-thermal iteration")
            if update_via:
                # Scale once from the reference, at the node carrying via heat.
                via_rho = copper_resistivity(t_in[targets["p_via_w"]], copper_model["rho20_ohm_m"], copper_model["alpha_per_k"])
                p_via = base["p_via_w"] * via_rho / copper_model["rho_at_loss_reference_ohm_m"]
            if update_via and project.get('routing') == 'winding_board' and base['p_other_w']:
                lead_rho = copper_resistivity(t_in[targets['p_other_w']], copper_model['rho20_ohm_m'],
                                              copper_model['alpha_per_k'])
                p_other = base['p_other_w'] * lead_rho / copper_model['rho_at_loss_reference_ohm_m']
            p_core = p_core_ref
            if p_core_ref is not None and core_model is not None:
                t_core_in = t_in[core_node] if core_node is not None else float(ambient_c)
                factor = _core_temp_factor(core_model, t_core_in)
                if not (math.isfinite(factor) and factor > 0.0):
                    raise ValueError(
                        f"core loss temperature factor is non-positive/non-finite ({factor!r}) at T_core={t_core_in} degC"
                    )
                p_core = float(p_core_ref * factor)
                if not (math.isfinite(p_core) and p_core >= 0.0):
                    raise ValueError("core loss is non-finite during electro-thermal iteration")
            vals = {"p_cu_w": p_cu, "p_core_w": p_core, "p_via_w": p_via, "p_other_w": p_other}
            power_by_node = _assemble_power_by_node(nodes_order, targets, vals)
            solved = _evaluate_steady(nodes_order, net["edges"], ambient_c, ambient_k, power_by_node)
            if core_model and core_node and p_core_ref is not None:
                _core_temp_factor(core_model, solved["temperatures_c"][nodes_order.index(core_node)])
        except Exception as exc:  # noqa: BLE001 - evaluation failure is reported as FAIL
            failed = True
            termination = f"evaluation_failed: {type(exc).__name__}: {exc}"
            history.append(
                _make_iter_record(
                    k,
                    "coupled",
                    converged=False,
                    status="FAIL",
                    node_inputs={n: t_in[n] for n in unknown},
                    node_temps=None,
                    p_cu_w=None,
                    p_core_w=None,
                    p_via_w=None,
                    p_other_w=None,
                    max_map_change_k=None,
                    winding_map_change_k=None,
                    delta_p_cu_w=None,
                    delta_p_core_w=None,
                    driving_node="winding" if "winding" in unknown else None,
                    error=termination,
                )
            )
            break

        temps_map = {n: solved["temperatures_c"][i] for i, n in enumerate(nodes_order)}
        changes = {n: temps_map[n] - t_in[n] for n in unknown}
        max_change = max(abs(v) for v in changes.values())
        driving_node = (
            "winding" if "winding" in unknown else max(unknown, key=lambda n: (temps_map[n], -unknown.index(n)))
        )
        drv_res = changes[driving_node]

        def _delta(new: float | None, old: float | None) -> float | None:
            if old is None or new is None:
                return None
            return abs(float(new) - float(old))

        delta_p_cu = None if prev_p is None else _delta(p_cu, prev_p["p_cu_w"])
        delta_p_core = None if prev_p is None else _delta(p_core, prev_p["p_core_w"])
        delta_p_via = None if prev_p is None else _delta(p_via, prev_p["p_via_w"])
        loss_converged = True
        if delta_p_cu is not None and delta_p_cu > cfg["tol_loss_w"]:
            loss_converged = False
        if delta_p_core is not None and delta_p_core > cfg["tol_loss_w"]:
            loss_converged = False
        if delta_p_via is not None and delta_p_via > cfg["tol_loss_w"]:
            loss_converged = False
        conv_now = (max_change <= cfg["tol_temp_k"]) and loss_converged

        sign = 0 if abs(drv_res) <= 1e-15 else (1 if drv_res > 0.0 else -1)
        if prev_sign != 0 and sign != 0 and sign != prev_sign:
            sign_changes += 1
        if sign != 0:
            prev_sign = sign
        signed_residuals.append(drv_res)
        growing = False
        if len(signed_residuals) >= 4:
            last4 = signed_residuals[-4:]
            same_sign = all(v > 0.0 for v in last4) or all(v < 0.0 for v in last4)
            if (
                same_sign
                and all(abs(last4[i + 1]) > abs(last4[i]) for i in range(3))
                and abs(last4[-1]) > 100.0 * cfg["tol_temp_k"]
            ):
                growing = True
        runaway = max(temps_map[n] for n in unknown) > cfg["runaway_temp_c"]

        record = _make_iter_record(
            k,
            "coupled",
            converged=bool(conv_now),
            status="CONVERGED" if conv_now else "ITERATING",
            node_inputs={n: t_in[n] for n in unknown},
            node_temps={n: temps_map[n] for n in unknown},
            p_cu_w=p_cu,
            p_core_w=p_core,
            p_via_w=p_via,
            p_other_w=p_other,
            max_map_change_k=float(max_change),
            winding_map_change_k=(float(changes["winding"]) if "winding" in changes else None),
            delta_p_cu_w=delta_p_cu,
            delta_p_core_w=delta_p_core,
            driving_node=driving_node,
        )
        history.append(record)
        last_solved = solved
        last_power_by_node = power_by_node
        last_vals = dict(vals)

        if runaway:
            failed = True
            termination = "thermal_runaway_temperature_cap_exceeded"
            record["status"] = "FAIL"
            record["converged"] = False
            record["error"] = (
                f"max node temperature {max(temps_map[n] for n in unknown):.6g} degC exceeded runaway_temp_c={cfg['runaway_temp_c']:.6g} degC"
            )
            break
        if growing:
            failed = True
            termination = "diverging_iteration"
            record["status"] = "FAIL"
            record["converged"] = False
            record["error"] = "successive iteration residuals grew monotonically (diverging fixed-point iteration)"
            break
        if conv_now:
            converged = True
            termination = "converged"
            break

        prev_p = dict(vals)
        t_in = {n: t_in[n] + cfg["damping"] * changes[n] for n in unknown}
    else:
        termination = "oscillation_detected" if sign_changes >= 3 else "max_iter_reached"

    if not converged and not failed and history:
        history[-1]["status"] = "WARN"
        history[-1]["converged"] = False

    if method == "reanalyze_losses" and reanalyze_statuses:
        bad = sorted({str(s) for s in reanalyze_statuses if s not in (None, "VALID")})
        if bad:
            warnings.append(
                f"reanalyze_losses returned non-VALID status {bad} during electro-thermal iteration; see loss analyzer caveats."
            )

    return {
        "iterations": history,
        "solved": last_solved,
        "final_vals": last_vals,
        "power_by_node": last_power_by_node,
        "converged": converged,
        "failed": failed,
        "termination": termination,
        "method": method,
        "copper_model": copper_model,
    }


# ---------------------------------------------------------------------------
# Transient
# ---------------------------------------------------------------------------


def _transient_unavailable(reason: str, missing: list[str] | None = None) -> dict[str, Any]:
    return {
        "status": "UNVERIFIED",
        "evaluated": False,
        "method": None,
        "node": None,
        "t_s": None,
        "pulse_duration_s": None,
        "ambient_temp_c": None,
        "steady_rise_k": None,
        "steady_temperature_c": None,
        "rise_k": None,
        "temperature_c": None,
        "node_rises_k": {},
        "node_temperatures_c": {},
        "tau_s": None,
        "time_constant_s": None,
        "time_constants_s": [],
        "r_eq_k_per_w": None,
        "c_th_j_per_k": None,
        "quasi_static_nodes": [],
        "missing": list(missing or []),
        "warnings": [],
        "reason": reason,
        "limitations": list(_TRANSIENT_LIMITATIONS),
        "hardware": HARDWARE_STATUS,
    }


def _compute_transient(
    net_edges: list[dict[str, Any]],
    nodes_order: list[str],
    ambient_c: float,
    power_by_node: dict[str, float],
    steady_temps_c: dict[str, float],
    c_th: dict[str, float],
    request: dict[str, Any] | None,
) -> dict[str, Any]:
    unknown = [n for n in nodes_order if n != "ambient"]
    evaluated = bool(request is not None and request.get("t_s") is not None)
    t_s = request.get("t_s") if request is not None else None
    pulse_s = request.get("pulse_duration_s") if request is not None else None
    node_opt = request.get("node") if request is not None else None
    transient_warnings: list[str] = []
    transient_missing: list[str] = []

    if not unknown:
        return _transient_unavailable("thermal network has no non-ambient nodes", ["thermal network"])
    if not c_th:
        return _transient_unavailable(
            "no node thermal capacitance c_th_j_per_k supplied; transient analysis is UNVERIFIED",
            ["c_th_j_per_k"],
        )
    if node_opt is not None:
        if node_opt not in unknown:
            raise ValueError(f"transient_node {node_opt!r} is not a non-ambient node in the thermal network")
        if node_opt not in c_th:
            return _transient_unavailable(
                f"node {node_opt!r} has no explicit c_th_j_per_k; transient analysis is UNVERIFIED",
                [f"c_th_j_per_k[{node_opt}]"],
            )

    matrix = _conductance_matrix(nodes_order, net_edges)
    power_vec = np.array([float(power_by_node.get(n, 0.0)) for n in unknown], dtype=float)
    steady_rises = {n: float(steady_temps_c[n] - ambient_c) for n in unknown}

    if len(unknown) > 1 and all(n in c_th for n in unknown):
        c_vec = np.array([c_th[n] for n in unknown], dtype=float)
        scale = np.sqrt(c_vec)
        a_matrix = matrix / np.outer(scale, scale)
        a_matrix = 0.5 * (a_matrix + a_matrix.T)
        eigvals, eigvecs = np.linalg.eigh(a_matrix)
        if not np.all(np.isfinite(eigvals)) or np.any(eigvals <= 0.0):
            raise ValueError("transient eigenproblem has non-positive or non-finite eigenvalues")
        theta_ss = np.linalg.solve(matrix, power_vec)
        if not np.all(np.isfinite(theta_ss)):
            raise ValueError("transient steady-state rise is non-finite")
        coeff = eigvecs.T @ (scale * theta_ss)

        def _step(time_value: float) -> np.ndarray:
            if time_value <= 0.0:
                return np.zeros_like(theta_ss)
            decayed = eigvecs @ (np.exp(-eigvals * time_value) * coeff)
            return theta_ss - decayed / scale

        node = node_opt
        if node is None:
            node = max(unknown, key=lambda n: (steady_temps_c[n], -unknown.index(n)))
        rises_vec: np.ndarray | None = None
        if evaluated and t_s is not None:
            if pulse_s is None or t_s <= pulse_s:
                rises_vec = _step(float(t_s))
            else:
                rises_vec = _step(float(t_s)) - _step(float(t_s) - float(pulse_s))
            if not np.all(np.isfinite(rises_vec)):
                raise ValueError("transient temperature rise is non-finite")
            if np.any(rises_vec < -1e-7):
                raise ValueError("transient temperature rise is negative beyond numerical tolerance")
            rises_vec = np.where(rises_vec < 0.0, 0.0, rises_vec)
        time_constants = sorted(float(1.0 / float(w)) for w in eigvals)
        tau_s = float(time_constants[-1])
        node_rises: dict[str, float] = {}
        node_temps: dict[str, float] = {}
        if rises_vec is not None:
            for i, name in enumerate(unknown):
                rise_val = float(rises_vec[i])
                node_rises[name] = rise_val
                node_temps[name] = float(ambient_c + rise_val)
        rise_k = node_rises.get(node) if evaluated else None
        return {
            "status": "VALID",
            "evaluated": evaluated,
            "method": "multinode_linear_matrix_exponential_eigh",
            "node": node,
            "t_s": float(t_s) if t_s is not None else None,
            "pulse_duration_s": float(pulse_s) if pulse_s is not None else None,
            "ambient_temp_c": float(ambient_c),
            "steady_rise_k": float(steady_rises[node]),
            "steady_temperature_c": float(ambient_c + steady_rises[node]),
            "rise_k": rise_k,
            "temperature_c": float(ambient_c + rise_k) if rise_k is not None else None,
            "node_rises_k": node_rises,
            "node_temperatures_c": node_temps,
            "tau_s": tau_s,
            "time_constant_s": tau_s,
            "time_constants_s": time_constants,
            "r_eq_k_per_w": None,
            "c_th_j_per_k": float(c_th[node]),
            "quasi_static_nodes": [],
            "missing": [],
            "warnings": transient_warnings,
            "limitations": list(_TRANSIENT_LIMITATIONS),
            "hardware": HARDWARE_STATUS,
        }

    # Partial Cth: reduced first-order model at one designated node, other nodes quasi-static.
    if "winding" in c_th:
        node = "winding"
    else:
        node = max(c_th.keys(), key=lambda n: (steady_temps_c[n], -unknown.index(n)))
    if node_opt is not None:
        node = node_opt
    c_node = float(c_th[node])
    pos = unknown.index(node)
    if len(unknown) == 1:
        g_nn = float(matrix[0, 0])
        schur = g_nn
        quasi_static: list[str] = []
    else:
        others = [i for i in range(len(unknown)) if i != pos]
        sub = matrix[np.ix_(others, others)]
        coupling_vec = matrix[pos, others]
        schur = float(matrix[pos, pos] - coupling_vec @ np.linalg.solve(sub, coupling_vec))
        quasi_static = [unknown[i] for i in others]
        transient_warnings.append(
            f"Only node {node!r} has integrated thermal capacitance; node(s) "
            + ", ".join(repr(n) for n in quasi_static)
            + " are treated as quasi-static (zero thermal capacitance)."
        )
    if not (math.isfinite(schur) and schur > 0.0):
        raise ValueError("reduced thermal conductance at transient node is non-positive/non-finite")
    r_eq = 1.0 / schur
    tau_s = float(r_eq * c_node)
    if not (math.isfinite(tau_s) and tau_s > 0.0):
        raise ValueError("transient time constant R_eq*C_th is non-finite")
    steady_rise = float(steady_rises[node])
    if steady_rise < -1e-7:
        raise ValueError("steady-state rise at transient node is negative")
    steady_rise = max(0.0, steady_rise)
    p_eff = steady_rise / r_eq
    rise_k: float | None = None
    if evaluated and t_s is not None:
        if pulse_s is None:
            rise_k = float(step_response_temperature_rise_k(float(t_s), p_eff, r_eq, c_node))
        else:
            rise_k = float(pulse_temperature_rise_k(float(t_s), p_eff, float(pulse_s), r_eq, c_node))
    method = (
        "single_node_first_order_thermal_dynamic"
        if len(unknown) == 1
        else "quasi_static_reduction_first_order_thermal_dynamic"
    )
    node_rises = {node: rise_k} if rise_k is not None else {}
    node_temps = {node: float(ambient_c + rise_k)} if rise_k is not None else {}
    return {
        "status": "VALID",
        "evaluated": evaluated,
        "method": method,
        "node": node,
        "t_s": float(t_s) if t_s is not None else None,
        "pulse_duration_s": float(pulse_s) if pulse_s is not None else None,
        "ambient_temp_c": float(ambient_c),
        "steady_rise_k": steady_rise,
        "steady_temperature_c": float(ambient_c + steady_rise),
        "rise_k": rise_k,
        "temperature_c": float(ambient_c + rise_k) if rise_k is not None else None,
        "node_rises_k": node_rises,
        "node_temperatures_c": node_temps,
        "tau_s": tau_s,
        "time_constant_s": tau_s,
        "time_constants_s": [tau_s],
        "r_eq_k_per_w": float(r_eq),
        "c_th_j_per_k": c_node,
        "quasi_static_nodes": quasi_static,
        "missing": [],
        "warnings": transient_warnings,
        "limitations": list(_TRANSIENT_LIMITATIONS),
        "hardware": HARDWARE_STATUS,
    }


# ---------------------------------------------------------------------------
# Output builders
# ---------------------------------------------------------------------------


def _build_nodes_output(
    nodes_order: list[str],
    net_edges: list[dict[str, Any]],
    ambient_c: float | None,
    power_by_node: dict[str, float],
    c_th: dict[str, float],
    sources_by_node: dict[str, list[str]],
    solved: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    index = {n: i for i, n in enumerate(nodes_order)}
    neighbors: dict[str, list[str]] = {n: [] for n in nodes_order}
    for edge in net_edges:
        a, b = edge["node_a"], edge["node_b"]
        if a in neighbors and b not in neighbors[a]:
            neighbors[a].append(b)
        if b in neighbors and a not in neighbors[b]:
            neighbors[b].append(a)
    out: dict[str, dict[str, Any]] = {}
    for name in nodes_order:
        idx = index[name]
        if name == "ambient":
            temp_c = ambient_c
            record = {
                "name": name,
                "index": idx,
                "kind": "boundary",
                "fixed": True,
                "status": "FIXED" if ambient_c is not None else "UNSOLVED",
                "temperature_c": float(temp_c) if temp_c is not None else None,
                "temperature_k": float(temp_c + 273.15) if temp_c is not None else None,
                "temperature_rise_k": 0.0 if temp_c is not None else None,
                "power_w": 0.0,
                "power_sources": [],
                "c_th_j_per_k": None,
                "connected_to": neighbors[name],
            }
        else:
            power = float(power_by_node.get(name, 0.0))
            record = {
                "name": name,
                "index": idx,
                "kind": "dissipating" if power > 0.0 else "passive",
                "fixed": False,
                "status": "SOLVED" if solved is not None else "UNSOLVED",
                "temperature_c": float(solved["temperatures_c"][idx]) if solved is not None else None,
                "temperature_k": float(solved["temperatures_k"][idx]) if solved is not None else None,
                "temperature_rise_k": float(solved["rises_k"][idx]) if solved is not None else None,
                "power_w": power,
                "power_sources": list(sources_by_node.get(name, [])),
                "c_th_j_per_k": float(c_th[name]) if name in c_th else None,
                "connected_to": neighbors[name],
            }
        out[name] = record
    return out


def _build_sources_list(
    loss_info: dict[str, Any],
    targets: dict[str, str],
    final_vals: dict[str, float | None],
    coupled: bool,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for name in _CANONICAL_LOSS:
        info = loss_info["sources"][name]
        base_power = info["power_w"]
        final_power = final_vals.get(name)
        if name in ("p_cu_w", "p_core_w") and final_power is None:
            final_power = base_power
        adjusted = bool(
            coupled
            and name in ("p_cu_w", "p_core_w")
            and base_power is not None
            and final_power is not None
            and abs(float(final_power) - float(base_power)) > 1e-15
        )
        entry = {
            "name": name,
            "power_w": float(final_power) if final_power is not None else None,
            "base_power_w": float(base_power) if base_power is not None else None,
            "node": targets.get(name),
            "status": "USED" if final_power is not None else "MISSING",
            "origin": info["origin"],
            "coupling_adjusted": adjusted,
        }
        if final_power is None:
            entry["note"] = "no loss value supplied or computed; not fabricated"
        out.append(entry)
    return out


def _efficiency_hint(output_power_w: float | None, total_loss_w: float, complete: bool) -> dict[str, Any] | None:
    if output_power_w is None:
        return None
    denom = output_power_w + total_loss_w
    efficiency = output_power_w / denom if denom > 0.0 else None
    return {
        "output_power_w": float(output_power_w),
        "total_loss_w": float(total_loss_w),
        "efficiency_estimate": float(efficiency) if efficiency is not None else None,
        "efficiency_percent": float(100.0 * efficiency) if efficiency is not None else None,
        "status": "VALID" if complete else "UNVERIFIED_PARTIAL",
        "note": (
            "Efficiency hint = P_out / (P_out + P_cu + P_core + P_via + P_other) using the supplied losses."
            if complete
            else "At least one required loss input, material domain or convergence check is unverified."
        ),
    }


def _check(check_id: str, status: str, detail: str) -> dict[str, str]:
    return {"id": check_id, "status": status, "detail": detail}


def _unsolved_checks(net: dict[str, Any], missing: list[str]) -> list[dict[str, str]]:
    has_edges = bool(net["edges"])
    missing_text = ", ".join(_dedupe(missing)) if missing else "required inputs missing"
    return [
        _check(
            "inputs_valid",
            "PASS",
            "All supplied numeric inputs are finite; illegal values raise ValueError. Missing numeric inputs are reported in 'missing'.",
        ),
        _check(
            "thermal_network_defined",
            "PASS" if has_edges else "UNVERIFIED",
            f"{len(net['edges'])} explicit thermal resistance edge(s) built." if has_edges else "No thermal resistance edge or numeric boundary supplied.",
        ),
        _check(
            "resistances_positive",
            "PASS" if has_edges else "UNVERIFIED",
            f"All {len(net['edges'])} edge resistances are finite and > 0 K/W." if has_edges else "Not evaluated (no edges).",
        ),
        _check(
            "network_connected_to_ambient",
            "PASS" if has_edges else "UNVERIFIED",
            "Every non-ambient node is connected to the fixed ambient boundary." if has_edges else "Not evaluated (no edges).",
        ),
        _check("loss_sources_present", "UNVERIFIED", f"Missing: {missing_text}"),
        _check(
            "steady_state_solution",
            "UNVERIFIED",
            "Steady-state thermal solve not executed because required explicit inputs are missing.",
        ),
        _check(
            "transient_available",
            "UNVERIFIED",
            "Transient analysis requires a solved steady state and explicit Cth.",
        ),
    ]


def _build_checks_solved(
    *,
    coupling: bool,
    net: dict[str, Any],
    nodes_order: list[str],
    solved: dict[str, Any],
    ambient_c: float,
    final_vals: dict[str, float | None],
    missing: list[str],
    converged: bool,
    failed: bool,
    termination: str,
    max_limit: float | None,
    margin: float | None,
    hotspot_temp_c: float,
    hotspot_node: str,
    core_model: dict[str, Any] | None,
    transient_req: dict[str, Any] | None,
    transient_out: dict[str, Any],
) -> list[dict[str, str]]:
    checks: list[dict[str, str]] = []
    checks.append(
        _check(
            "inputs_valid",
            "PASS",
            "All supplied numeric inputs are finite and physically valid; illegal values raise ValueError.",
        )
    )
    checks.append(
        _check("thermal_network_defined", "PASS", f"{len(net['edges'])} explicit thermal resistance path(s) built.")
    )
    checks.append(
        _check(
            "resistances_positive",
            "PASS",
            f"All {len(net['edges'])} edge resistances are finite and > 0 K/W.",
        )
    )
    checks.append(
        _check(
            "network_connected_to_ambient",
            "PASS",
            f"All {len(nodes_order) - 1} non-ambient nodes are connected to the fixed ambient boundary.",
        )
    )
    loss_missing = [
        item
        for item in missing
        if item in ("p_cu_w", "p_core_w", "p_via_w") or item.startswith("thermal path for")
    ]
    complete_losses = (
        final_vals.get("p_cu_w") is not None
        and final_vals.get("p_core_w") is not None
        and not loss_missing
    )
    checks.append(
        _check(
            "loss_sources_present",
            "PASS" if complete_losses else "UNVERIFIED",
            "Both copper and core loss sources are present."
            if complete_losses
            else "Incomplete or missing loss inputs: "
            + (", ".join(_dedupe(loss_missing)) if loss_missing else "p_cu_w/p_core_w"),
        )
    )
    all_nonneg = all(
        final_vals[name] is None or final_vals[name] >= 0.0 for name in _CANONICAL_LOSS
    )
    checks.append(
        _check(
            "power_nonnegative",
            "PASS" if all_nonneg else "FAIL",
            "All thermal power sources are finite and >= 0 W."
            if all_nonneg
            else "A negative power source was encountered.",
        )
    )
    cond = solved["condition_number"]
    checks.append(
        _check(
            "matrix_conditioning",
            "PASS" if cond <= 1e10 else "WARN",
            f"2-norm condition number of the reduced conductance matrix G is {cond:.6g}.",
        )
    )
    total_power = solved["total_power_w"]
    scale = max(1.0, total_power)
    balance_error = abs(solved["boundary_heat_out_w"] - total_power)
    checks.append(
        _check(
            "power_balance",
            "PASS" if balance_error <= 1e-7 * scale else "FAIL",
            f"|sum(P) - boundary heat out| = {balance_error:.3e} W; sum(P) = {total_power:.6g} W.",
        )
    )
    residual = solved["energy_residual_w"]
    checks.append(
        _check(
            "energy_balance_residual",
            "PASS" if residual <= 1e-7 * scale else "FAIL",
            f"Maximum nodal/global energy residual = {residual:.3e} W.",
        )
    )
    flow_residual = solved["max_edge_flow_residual_w"]
    checks.append(
        _check(
            "edge_flow_consistency",
            "PASS" if flow_residual <= 1e-7 * scale else "FAIL",
            f"max |flow_edge - (T_a - T_b)/R| = {flow_residual:.3e} W across {len(net['edges'])} edge(s).",
        )
    )
    temps_k = solved["temperatures_k"]
    above_abs_zero = all(math.isfinite(t) and t > 0.0 for t in temps_k)
    checks.append(
        _check(
            "temperatures_finite_above_0k",
            "PASS" if above_abs_zero else "FAIL",
            f"All node temperatures are finite and > 0 K; min = {min(temps_k):.6g} K.",
        )
    )
    unknown_idx = [i for i, n in enumerate(nodes_order) if n != "ambient"]
    min_rise = min(solved["rises_k"][i] for i in unknown_idx)
    checks.append(
        _check(
            "temperatures_not_below_ambient",
            "PASS" if min_rise >= -1e-7 else "FAIL",
            f"Minimum non-ambient node rise above ambient ({ambient_c:.6g} degC) is {min_rise:.6g} K.",
        )
    )
    if coupling:
        if failed:
            checks.append(
                _check(
                    "electrothermal_convergence",
                    "FAIL",
                    f"Electro-thermal iteration FAILED ({termination}); reported temperatures are the last iterate, not a converged solution.",
                )
            )
        elif converged:
            checks.append(
                _check(
                    "electrothermal_convergence",
                    "PASS",
                    "Electro-thermal fixed-point iteration converged within the configured temperature and loss tolerances.",
                )
            )
        else:
            checks.append(
                _check(
                    "electrothermal_convergence",
                    "WARN",
                    f"Electro-thermal iteration did not converge ({termination}); reported temperatures are the last iterate, not a converged solution.",
                )
            )
        p_core_val = final_vals.get("p_core_w")
        if p_core_val is not None and p_core_val > 0.0:
            checks.append(
                _check(
                    "core_loss_temperature_dependence",
                    "PASS" if core_model is not None else "WARN",
                    f"Core loss adjusted with {core_model['type']} at its assigned thermal node."
                    if core_model is not None
                    else "Core loss held fixed (temperature-independent); no explicit core_loss_temperature_model supplied.",
                )
            )
        else:
            checks.append(
                _check(
                    "core_loss_temperature_dependence",
                    "PASS",
                    "No positive core loss source; core loss temperature dependence not applicable.",
                )
            )
    if max_limit is None or margin is None:
        checks.append(
            _check(
                "max_temperature_limit",
                "UNVERIFIED",
                "No explicit max_temp_c limit supplied; hotspot vs limit not evaluated.",
            )
        )
    else:
        checks.append(
            _check(
                "max_temperature_limit",
                "PASS" if margin >= -1e-9 else "FAIL",
                f"Hotspot node {hotspot_node!r} at {hotspot_temp_c:.6g} degC vs max_temp_c={max_limit:.6g} degC (margin {margin:.6g} K).",
            )
        )
    checks.append(
        _check(
            "transient_available",
            "PASS" if net["c_th"] else "UNVERIFIED",
            "Explicit c_th_j_per_k supplied for: " + ", ".join(sorted(net["c_th"]))
            if net["c_th"]
            else "No explicit c_th_j_per_k supplied; transient analysis is UNVERIFIED.",
        )
    )
    if transient_req is not None:
        if transient_out["status"] == "VALID":
            checks.append(
                _check(
                    "transient_response",
                    "PASS",
                    "Transient response computed ("
                    + str(transient_out.get("method"))
                    + (") at t_s=" + str(transient_out.get("t_s")) + " s." if transient_out.get("evaluated") else "); capability/time constant only."),
                )
            )
        elif transient_out["status"] == "FAIL":
            checks.append(_check("transient_response", "FAIL", "Transient response computation failed."))
        else:
            checks.append(
                _check(
                    "transient_response",
                    "UNVERIFIED",
                    "Transient response unavailable: "
                    + (", ".join(transient_out.get("missing", [])) or str(transient_out.get("reason", "missing Cth"))),
                )
            )
    return checks


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def build_thermal_network(project: dict[str, Any], options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build and validate the explicit lumped thermal network without solving for losses."""
    if not isinstance(project, dict):
        raise ValueError(f"project must be a dict, got {type(project).__name__}")
    if options is not None and not isinstance(options, dict):
        raise ValueError(f"options must be a dict or None, got {type(options).__name__}")
    opts = options or {}
    warnings: list[str] = []
    missing: list[str] = []
    ambient_c, ambient_k, ambient_source = _resolve_ambient(project, None, opts)
    if ambient_c is None:
        missing.append("ambient_c (explicit project/thermal/options ambient temperature)")
    net = _build_network_core(project, opts, warnings, missing)
    boundary = dict(net["boundary"])
    boundary["ambient_temp_c"] = ambient_c
    boundary["ambient_temp_k"] = ambient_k
    boundary["ambient_source"] = ambient_source
    status = "VALID" if not missing else "UNVERIFIED"
    nodes_list = [
        {
            "name": name,
            "index": idx,
            "fixed": name == "ambient",
            "c_th_j_per_k": net["c_th"].get(name),
        }
        for idx, name in enumerate(net["nodes"])
    ]
    payload = {
        "ok": True,
        "status": status,
        "schema_version": SCHEMA_VERSION,
        "model_version": MODEL_VERSION,
        "nodes": nodes_list,
        "node_order": net["nodes"],
        "ambient_node": "ambient",
        "ambient_temp_c": ambient_c,
        "ambient_temp_k": ambient_k,
        "ambient_source": ambient_source,
        "edges": net["edges"],
        "network": {
            "status": status,
            "node_order": net["nodes"],
            "unknown_nodes": [n for n in net["nodes"] if n != "ambient"],
            "fixed_nodes": ["ambient"],
            "edges": net["edges"],
            "topology": net["topology"],
            "topology_declared": net["topology_declared"],
            "c_th_j_per_k": net["c_th"],
            "via_array": net["via_array"],
            "pcb_effective_k": net["pcb_effective_k"],
            "solver": "planarmag.analytical.thermal.solve_thermal_network_1d",
            "n_edges": len(net["edges"]),
        },
        "boundary": boundary,
        "c_th_j_per_k": net["c_th"],
        "via_array": net["via_array"],
        "pcb_effective_k": net["pcb_effective_k"],
        "topology": net["topology"],
        "topology_declared": net["topology_declared"],
        "missing": _dedupe(missing),
        "warnings": _dedupe(warnings),
        "limitations": list(_LIMITATIONS),
        "hardware": HARDWARE_STATUS,
    }
    return _finalize_json(payload)


def analyze_thermal(
    project: dict[str, Any],
    operating: dict[str, Any] | None = None,
    loss_result: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Analyze a 1-D lumped thermal network with explicit sources/boundaries.

    Returns a JSON-safe dict containing at least ``ok, status, nodes, network,
    boundary, sources, iterations, result, hotspot, checks, warnings,
    limitations, hardware="NOT_RELEASED"`` plus ``missing, transient,
    loss_source, assumptions, provenance, schema_version, model_version``.
    Illegal numeric/structural inputs raise ``ValueError``; missing numeric
    inputs or missing losses return ``status="UNVERIFIED"`` with a ``missing``
    list and no fabricated numbers.
    """
    if not isinstance(project, dict):
        raise ValueError(f"project must be a dict, got {type(project).__name__}")
    if operating is not None and not isinstance(operating, dict):
        raise ValueError(f"operating must be a dict or None, got {type(operating).__name__}")
    if loss_result is not None and not isinstance(loss_result, dict):
        raise ValueError(f"loss_result must be a dict or None, got {type(loss_result).__name__}")
    if options is not None and not isinstance(options, dict):
        raise ValueError(f"options must be a dict or None, got {type(options).__name__}")
    opts = options or {}
    warnings: list[str] = []
    missing: list[str] = []
    assumptions: list[str] = [
        "Steady state solves the linear lumped network G theta = P with a single fixed ambient boundary node and constant, caller-supplied thermal resistances.",
    ]

    ambient_c, ambient_k, ambient_source = _resolve_ambient(project, operating, opts)
    if ambient_c is None:
        missing.append("ambient_c (explicit project/thermal/operating/options ambient temperature)")
    max_temp_c, max_temp_source = _resolve_max_temp(project, operating, opts)
    output_power_w = _resolve_output_power(project, operating, opts)
    geometry_required = project.get("design_schema") == "PM-V1-R2"
    if geometry_required:
        opts = dict(opts)
        if not any(k in opts for k in ("mode", "coupling", "electrothermal", "iterate")):
            opts["electrothermal"] = True
        if "coupling_method" not in opts:
            opts.setdefault("method", "reanalyze_losses")
    cfg = _parse_coupling_config(opts, ambient_c)
    transient_req = _parse_transient_request(opts)

    thermal_raw = project.get("thermal", None)
    if thermal_raw is None:
        thermal: dict[str, Any] = {}
    elif isinstance(thermal_raw, dict):
        thermal = thermal_raw
    else:
        raise ValueError(f"project.thermal must be an object, got {type(thermal_raw).__name__}")
    core_model_raw = cfg["core_loss_temperature_model"]
    core_model_source = cfg["core_loss_temperature_model_source"]
    if core_model_raw is None and thermal.get("core_loss_temperature_model") is not None:
        core_model_raw = thermal.get("core_loss_temperature_model")
        core_model_source = "project.thermal.core_loss_temperature_model"
    core_model = _parse_core_temp_model(core_model_raw, core_model_source, warnings)
    if geometry_required and cfg["enabled"] and core_model:
        ref = project.get("core", {}).get("temperature_c")
        if ref is not None and not math.isclose(core_model["t_ref_c"], _req_real("core.temperature_c", ref)):
            raise ValueError("core_loss_temperature_model.t_ref_c must match the reference loss temperature")
        if not core_model["temperature_range_c"]:
            warnings.append("Core thermal factor has no declared temperature_range_c. Its domain is unverified.")

    net = _build_network_core(project, opts, warnings, missing)
    boundary = dict(net["boundary"])
    boundary["ambient_temp_c"] = ambient_c
    boundary["ambient_temp_k"] = ambient_k
    boundary["ambient_source"] = ambient_source

    loss_info = _resolve_losses(project, operating, loss_result, opts, thermal, warnings)
    if geometry_required and cfg["enabled"]:
        core = (loss_result or loss_info).get("core") or {}
        if core.get("status") == "COMPUTED_WITH_EXTRAPOLATION":
            missing.append("core loss within the declared material domain (extrapolated estimate only)")
        if core_model is None and net["edges"]:
            core_model = _material_temp_model(core, project, loss_info["sources"]["p_core_w"]["power_w"])
            if core_model and not core_model["bounds_declared"]:
                warnings.append("Core polynomial uses implementation temperature bounds. Vendor range unverified.")
    loss_nodes_override = _parse_loss_nodes(thermal, opts)
    nodes_order: list[str] = list(net["nodes"])
    node_set = set(nodes_order)

    targets: dict[str, str] = {}
    placement_missing: list[str] = []
    for name in _CANONICAL_LOSS:
        if name == "p_cu_w":
            default_target = "winding"
        elif name == "p_core_w":
            default_target = "core"
        elif name == "p_via_w":
            default_target = "via" if "via" in node_set else "pcb"
        else:
            default_target = loss_info.get("other_node") or "pcb"
        if name in loss_nodes_override:
            target = loss_nodes_override[name]
            if target not in node_set:
                raise ValueError(
                    f"thermal.loss_nodes[{name}] references node {target!r} not present in the thermal network"
                )
        else:
            target = default_target
        if target == "ambient":
            raise ValueError(f"loss source {name} cannot target the fixed ambient node")
        targets[name] = target

    available: dict[str, float] = {}
    for name in _CANONICAL_LOSS:
        value = loss_info["sources"][name]["power_w"]
        if value is None:
            continue
        if float(value) == 0.0:
            # A zero-power source injects no heat and needs no thermal path to be placed.
            available[name] = 0.0
            continue
        target = targets[name]
        if target not in node_set:
            placement_missing.append(
                f"thermal path for {name}: target node {target!r} is not in the thermal network"
            )
        else:
            available[name] = float(value)
    if loss_info["sources"]["p_cu_w"]["power_w"] is None:
        missing.append("p_cu_w")
    if loss_info["sources"]["p_core_w"]["power_w"] is None:
        missing.append("p_core_w")
    if geometry_required and project.get("vias") and loss_info["sources"]["p_via_w"]["power_w"] is None:
        missing.append("p_via_w")
    if loss_info["other_node"] is not None and loss_info["other_node"] not in node_set:
        # Explicit other_node not explicitly wired: reported through placement if p_other is present,
        # otherwise a metadata warning keeps the missing topology visible.
        if loss_info["sources"]["p_other_w"]["power_w"] is not None:
            token = f"thermal path for p_other_w: target node {loss_info['other_node']!r} is not in the thermal network"
            if token not in placement_missing:
                placement_missing.append(token)
        else:
            warnings.append(
                f"losses.other_node {loss_info['other_node']!r} is not present in the thermal network (no p_other_w supplied)."
            )
    if placement_missing:
        missing.extend(placement_missing)

    loss_source_block = {
        "kind": loss_info.get("origin"),
        "status": loss_info.get("source_status"),
        "ref_temp_c": loss_info.get("ref_temp_c"),
        "ref_temp_source": loss_info.get("ref_temp_source"),
    }

    # When the network is not defined, keep source target nodes visible in the node skeleton.
    if not net["edges"]:
        expanded = set(nodes_order) | {t for t in targets.values() if t != "ambient"}
        nodes_order = _order_nodes(expanded)
        net["nodes"] = nodes_order
        node_set = set(nodes_order)

    def _sources_by_node(values: dict[str, float | None]) -> dict[str, list[str]]:
        mapping: dict[str, list[str]] = {}
        for name in _CANONICAL_LOSS:
            if values.get(name) is None:
                continue
            node = targets[name]
            if node in node_set:
                mapping.setdefault(node, []).append(name)
        return mapping

    unsolved_reasons: list[str] = []
    if ambient_c is None:
        unsolved_reasons.append("ambient temperature missing")
    if not net["edges"]:
        unsolved_reasons.append("thermal network/boundary resistances missing")
    if placement_missing:
        unsolved_reasons.append("loss source cannot be placed on the thermal network")
    if not available:
        unsolved_reasons.append("no usable non-negative heat source loss supplied")

    if unsolved_reasons:
        power_by_node = {n: 0.0 for n in nodes_order}
        for name, value in available.items():
            if targets[name] in power_by_node:
                power_by_node[targets[name]] += value
        base_vals: dict[str, float | None] = {n: loss_info["sources"][n]["power_w"] for n in _CANONICAL_LOSS}
        nodes_out = _build_nodes_output(
            nodes_order,
            net["edges"],
            ambient_c,
            power_by_node,
            net["c_th"],
            _sources_by_node(base_vals),
            None,
        )
        sources_out = _build_sources_list(loss_info, targets, base_vals, coupled=False)
        checks = _unsolved_checks(net, missing)
        missing_dedup = _dedupe(missing)
        warnings_dedup = _dedupe(warnings)
        transient_out = _transient_unavailable(
            "steady-state thermal solve not available: " + "; ".join(unsolved_reasons),
            ["thermal network/boundary/losses"] + (["c_th_j_per_k"] if not net["c_th"] else []),
        )
        if transient_req is not None:
            missing_dedup = _dedupe(missing_dedup + list(transient_out["missing"]))
            warnings_dedup = _dedupe(
                warnings_dedup
                + [f"Transient requested but unavailable: {transient_out['reason']}"]
            )
        status = "UNVERIFIED"
        payload = {
            "ok": True,
            "status": status,
            "schema_version": SCHEMA_VERSION,
            "model_version": MODEL_VERSION,
            "nodes": nodes_out,
            "network": {
                "status": "UNVERIFIED" if not net["edges"] or missing_dedup else "VALID",
                "node_order": nodes_order,
                "unknown_nodes": [n for n in nodes_order if n != "ambient"],
                "fixed_nodes": ["ambient"],
                "edges": net["edges"],
                "topology": net["topology"],
                "topology_declared": net["topology_declared"],
                "c_th_j_per_k": net["c_th"],
                "via_array": net["via_array"],
                "pcb_effective_k": net["pcb_effective_k"],
                "solver": "planarmag.analytical.thermal.solve_thermal_network_1d",
                "solved": False,
                "n_edges": len(net["edges"]),
            },
            "boundary": boundary,
            "sources": sources_out,
            "iterations": [],
            "iterations_count": 0,
            "result": None,
            "hotspot": None,
            "checks": checks,
            "warnings": warnings_dedup,
            "missing": missing_dedup,
            "assumptions": _dedupe(assumptions),
            "limitations": list(_LIMITATIONS),
            "transient": transient_out,
            "loss_source": loss_source_block,
            "max_temp_c_limit": max_temp_c,
            "max_temp_c_limit_source": max_temp_source,
            "solve_not_executed_reasons": unsolved_reasons,
            "provenance": {
                "module": "planarmag.studio.thermal_coupled",
                "schema_version": SCHEMA_VERSION,
                "model_version": MODEL_VERSION,
                "analysis_type": "offline_deterministic_lumped_1D_thermal",
                "solver_invoked": False,
                "rpc_or_network_invoked": False,
                "hardware": HARDWARE_STATUS,
            },
            "hardware": HARDWARE_STATUS,
        }
        return _finalize_json(payload)

    # ------------------------- solved branch -------------------------
    coupling = bool(cfg["enabled"])
    base_vals = {name: loss_info["sources"][name]["power_w"] for name in _CANONICAL_LOSS}
    cu_model_info: dict[str, Any] | None = None
    if coupling:
        run = _iterate_electrothermal_core(
            project=project,
            operating=operating,
            cfg=cfg,
            net=net,
            loss_info=loss_info,
            targets=targets,
            ambient_c=ambient_c,
            ambient_k=ambient_k,
            core_model=core_model,
            warnings=warnings,
        )
        iterations = run["iterations"]
        solved = run["solved"]
        final_vals = run["final_vals"]
        power_by_node = run["power_by_node"]
        converged = bool(run["converged"])
        failed = bool(run["failed"])
        termination = run["termination"]
        method_used: str | None = run["method"]
        cu_model_info = run["copper_model"]
    else:
        power_by_node = _assemble_power_by_node(nodes_order, targets, base_vals)
        solved = _evaluate_steady(nodes_order, net["edges"], ambient_c, ambient_k, power_by_node)
        final_vals = dict(base_vals)
        converged = True
        failed = False
        termination = "steady_state_direct"
        method_used = None
        temps_map0 = {n: solved["temperatures_c"][i] for i, n in enumerate(nodes_order) if n != "ambient"}
        iterations = [
            _make_iter_record(
                1,
                "steady_state_direct",
                converged=True,
                status="CONVERGED",
                node_inputs=None,
                node_temps=temps_map0,
                p_cu_w=final_vals["p_cu_w"],
                p_core_w=final_vals["p_core_w"],
                p_via_w=final_vals["p_via_w"],
                p_other_w=final_vals["p_other_w"],
                max_map_change_k=None,
                winding_map_change_k=None,
                delta_p_cu_w=None,
                delta_p_core_w=None,
                driving_node=None,
            )
        ]

    if solved is None:
        # Coupled evaluation failed before any steady solve (e.g. reanalyze_losses error).
        warnings.append(
            f"Electro-thermal iteration FAILED before producing a solved state: {termination}."
        )
        nodes_out = _build_nodes_output(
            nodes_order, net["edges"], ambient_c, {n: 0.0 for n in nodes_order}, net["c_th"],
            _sources_by_node(base_vals), None,
        )
        checks = _unsolved_checks(net, missing)
        checks.append(
            _check(
                "electrothermal_convergence",
                "FAIL",
                f"Electro-thermal iteration FAILED ({termination}); no solved thermal state exists.",
            )
        )
        missing_dedup = _dedupe(missing)
        transient_out = _transient_unavailable(
            "steady-state thermal solve failed during electro-thermal iteration"
        )
        payload = {
            "ok": False,
            "status": "FAIL",
            "schema_version": SCHEMA_VERSION,
            "model_version": MODEL_VERSION,
            "nodes": nodes_out,
            "network": {
                "status": "UNVERIFIED",
                "node_order": nodes_order,
                "unknown_nodes": [n for n in nodes_order if n != "ambient"],
                "fixed_nodes": ["ambient"],
                "edges": net["edges"],
                "topology": net["topology"],
                "topology_declared": net["topology_declared"],
                "c_th_j_per_k": net["c_th"],
                "via_array": net["via_array"],
                "pcb_effective_k": net["pcb_effective_k"],
                "solver": "planarmag.analytical.thermal.solve_thermal_network_1d",
                "solved": False,
                "n_edges": len(net["edges"]),
            },
            "boundary": boundary,
            "sources": _build_sources_list(loss_info, targets, base_vals, coupled=True),
            "iterations": iterations,
            "iterations_count": len(iterations),
            "result": None,
            "hotspot": None,
            "checks": checks,
            "warnings": _dedupe(warnings),
            "missing": missing_dedup,
            "assumptions": _dedupe(assumptions),
            "limitations": list(_LIMITATIONS),
            "transient": transient_out,
            "loss_source": loss_source_block,
            "max_temp_c_limit": max_temp_c,
            "max_temp_c_limit_source": max_temp_source,
            "provenance": {
                "module": "planarmag.studio.thermal_coupled",
                "schema_version": SCHEMA_VERSION,
                "model_version": MODEL_VERSION,
                "analysis_type": "offline_deterministic_lumped_1D_thermal",
                "solver_invoked": False,
                "rpc_or_network_invoked": False,
                "hardware": HARDWARE_STATUS,
            },
            "hardware": HARDWARE_STATUS,
        }
        return _finalize_json(payload)

    index = {n: i for i, n in enumerate(nodes_order)}
    unknown_nodes = [n for n in nodes_order if n != "ambient"]
    temps_map = {n: solved["temperatures_c"][i] for i, n in enumerate(nodes_order)}
    temps_k_map = {n: solved["temperatures_k"][i] for i, n in enumerate(nodes_order)}
    rises_map = {n: solved["rises_k"][i] for i, n in enumerate(nodes_order)}
    hotspot_node = max(unknown_nodes, key=lambda n: (temps_map[n], -unknown_nodes.index(n)))
    hotspot_temp_c = float(temps_map[hotspot_node])
    hotspot_temp_k = float(temps_k_map[hotspot_node])
    hotspot_rise_k = float(rises_map[hotspot_node])
    margin = (max_temp_c - hotspot_temp_c) if max_temp_c is not None else None
    total_loss = float(sum(v for v in final_vals.values() if v is not None))
    losses_complete = final_vals["p_cu_w"] is not None and final_vals["p_core_w"] is not None
    losses_complete = losses_complete and "p_via_w" not in missing
    efficiency = _efficiency_hint(output_power_w, total_loss, losses_complete and converged and not missing)

    if coupling:
        if failed:
            warnings.append(
                f"Electro-thermal iteration FAILED: {termination}; the reported temperatures are the last iterate and are NOT converged."
            )
        elif not converged:
            warnings.append(
                f"Electro-thermal iteration did not converge within max_iter={cfg['max_iter']} ({termination}); last iterate reported as WARN, not a converged solution."
            )
    if max_temp_c is not None and margin is not None and margin < -1e-9:
        warnings.append(
            f"Hotspot temperature {hotspot_temp_c:.6g} degC at node {hotspot_node!r} exceeds max_temp_c={max_temp_c:.6g} degC by {-margin:.6g} K."
        )

    transient_out = _compute_transient(
        net["edges"],
        nodes_order,
        ambient_c,
        power_by_node,
        temps_map,
        net["c_th"],
        transient_req,
    )
    if transient_req is not None:
        warnings.extend(transient_out["warnings"])
        if transient_out["status"] == "UNVERIFIED":
            missing.extend(transient_out["missing"])
            warnings.append(
                "Transient response was requested but is UNVERIFIED: " + ", ".join(transient_out["missing"])
            )
        elif transient_out["status"] == "FAIL":
            warnings.append("Transient response computation FAILED.")

    sources_by_node = _sources_by_node(final_vals)
    nodes_out = _build_nodes_output(
        nodes_order,
        net["edges"],
        ambient_c,
        power_by_node,
        net["c_th"],
        sources_by_node,
        solved,
    )
    sources_out = _build_sources_list(loss_info, targets, final_vals, coupled=coupling)

    checks = _build_checks_solved(
        coupling=coupling,
        net=net,
        nodes_order=nodes_order,
        solved=solved,
        ambient_c=ambient_c,
        final_vals=final_vals,
        missing=missing,
        converged=converged,
        failed=failed,
        termination=termination,
        max_limit=max_temp_c,
        margin=margin,
        hotspot_temp_c=hotspot_temp_c,
        hotspot_node=hotspot_node,
        core_model=core_model,
        transient_req=transient_req,
        transient_out=transient_out,
    )
    any_check_failed = any(c["status"] == "FAIL" for c in checks)
    missing_dedup = _dedupe(missing)
    warnings_dedup = _dedupe(warnings)
    if any_check_failed:
        status = "FAIL"
    elif missing_dedup:
        status = "UNVERIFIED"
    elif warnings_dedup:
        status = "WARN"
    else:
        status = "VALID"
    ok = status != "FAIL"

    hotspot = {
        "node": hotspot_node,
        "temperature_c": hotspot_temp_c,
        "temperature_k": hotspot_temp_k,
        "temperature_rise_k": hotspot_rise_k,
        "power_w": float(power_by_node.get(hotspot_node, 0.0)),
        "from_converged_iteration": bool(converged),
        "converged": bool(converged),
    }
    if max_temp_c is not None and margin is not None:
        hotspot["max_temp_c_limit"] = float(max_temp_c)
        hotspot["margin_k"] = float(margin)

    core_treated_as = (
        "temperature_factor_applied"
        if (coupling and core_model is not None and final_vals["p_core_w"] is not None)
        else ("temperature_independent_fixed" if coupling else "as_supplied_fixed")
    )
    converged_iteration = None
    if coupling and converged:
        for rec in iterations:
            if rec.get("converged"):
                converged_iteration = rec["iteration"]
    elif not coupling:
        converged_iteration = 1

    compute_relative_residual = (
        solved["energy_residual_w"] / max(1e-30, solved["total_power_w"])
        if solved["total_power_w"] > 0.0
        else solved["energy_residual_w"]
    )
    result: dict[str, Any] = {
        "steady_state": True,
        "converged": bool(converged),
        "converged_iteration": converged_iteration,
        "coupled": coupling,
        "coupling_method": method_used,
        "termination_reason": termination,
        "iterations_count": len(iterations),
        "ambient_temp_c": float(ambient_c),
        "ambient_temp_k": float(ambient_k),
        "ambient_source": ambient_source,
        "max_temp_c": hotspot_temp_c,
        "max_rise_k": hotspot_rise_k,
        "hotspot_node": hotspot_node,
        "node_temperatures_c": {n: float(temps_map[n]) for n in nodes_order},
        "node_temperatures_k": {n: float(temps_k_map[n]) for n in nodes_order},
        "node_rises_k": {n: float(rises_map[n]) for n in nodes_order},
        "power_by_node_w": {n: float(power_by_node.get(n, 0.0)) for n in unknown_nodes},
        "power_total_w": total_loss,
        "p_cu_w": final_vals["p_cu_w"],
        "p_core_w": final_vals["p_core_w"],
        "p_via_w": final_vals["p_via_w"],
        "p_other_w": final_vals["p_other_w"],
        "total_loss_w": total_loss,
        "losses_complete": bool(losses_complete),
        "efficiency_hint": efficiency,
        "boundary_heat_out_w": solved["boundary_heat_out_w"],
        "energy_residual_w": solved["energy_residual_w"],
        "energy_relative_residual": float(compute_relative_residual),
        "max_edge_flow_residual_w": solved["max_edge_flow_residual_w"],
        "condition_number": solved["condition_number"],
        "hotspot_to_ambient_rth_k_per_w": (
            float(hotspot_rise_k / total_loss) if total_loss > 0.0 else None
        ),
        "max_temp_c_limit": float(max_temp_c) if max_temp_c is not None else None,
        "max_temp_margin_k": float(margin) if margin is not None else None,
        "copper_resistivity_model": cu_model_info,
        "copper_loss_reference_temp_c": (
            cu_model_info["loss_reference_temp_c"] if cu_model_info is not None else None
        ),
        "core_loss_temperature_model": core_model,
        "core_loss_temperature_model_applied": bool(coupling and core_model and final_vals["p_core_w"] is not None),
        "core_loss_treated_as": core_treated_as,
        "coupling_tolerances": {
            "max_iter": cfg["max_iter"],
            "tol_temp_k": cfg["tol_temp_k"],
            "tol_loss_w": cfg["tol_loss_w"],
            "damping": cfg["damping"],
            "runaway_temp_c": cfg["runaway_temp_c"],
        }
        if coupling
        else None,
    }

    payload = {
        "ok": ok,
        "status": status,
        "schema_version": SCHEMA_VERSION,
        "model_version": MODEL_VERSION,
        "nodes": nodes_out,
        "network": {
            "status": "VALID",
            "node_order": nodes_order,
            "unknown_nodes": unknown_nodes,
            "fixed_nodes": ["ambient"],
            "edges": net["edges"],
            "topology": net["topology"],
            "topology_declared": net["topology_declared"],
            "c_th_j_per_k": net["c_th"],
            "via_array": net["via_array"],
            "pcb_effective_k": net["pcb_effective_k"],
            "conductance_matrix_w_per_k": solved["conductance_matrix_w_per_k"],
            "condition_number": solved["condition_number"],
            "solver": "planarmag.analytical.thermal.solve_thermal_network_1d",
            "solved": True,
            "n_edges": len(net["edges"]),
        },
        "boundary": boundary,
        "sources": sources_out,
        "iterations": iterations,
        "iterations_count": len(iterations),
        "result": result,
        "hotspot": hotspot,
        "checks": checks,
        "warnings": warnings_dedup,
        "missing": missing_dedup,
        "assumptions": _dedupe(assumptions),
        "limitations": list(_LIMITATIONS),
        "transient": transient_out,
        "loss_source": loss_source_block,
        "max_temp_c_limit": float(max_temp_c) if max_temp_c is not None else None,
        "max_temp_c_limit_source": max_temp_source,
        "inputs": {
            "ambient_source": ambient_source,
            "max_temp_source": max_temp_source,
            "output_power_w": output_power_w,
            "cooling_label": net["cooling_label"],
            "transient_requested": transient_req is not None,
        },
        "provenance": {
            "module": "planarmag.studio.thermal_coupled",
            "schema_version": SCHEMA_VERSION,
            "model_version": MODEL_VERSION,
            "analysis_type": "offline_deterministic_lumped_1D_thermal",
            "engine_modules": [
                "planarmag.analytical.thermal",
                "planarmag.analytical.thermal_dynamic",
                "planarmag.analytical.conductor",
                "planarmag.studio.loss_analyzer (read-only, optional)",
                "planarmag.studio.design_theory (read-only fallback, optional)",
            ],
            "solver_invoked": False,
            "rpc_or_network_invoked": False,
            "hardware": HARDWARE_STATUS,
        },
        "hardware": HARDWARE_STATUS,
    }
    return _finalize_json(payload)


def iterate_electrothermal(
    project: dict[str, Any],
    options: dict[str, Any] | None = None,
    operating: dict[str, Any] | None = None,
    loss_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run :func:`analyze_thermal` with electro-thermal coupling enabled."""
    if options is not None and not isinstance(options, dict):
        raise ValueError(f"options must be a dict or None, got {type(options).__name__}")
    opts = dict(options or {})
    if isinstance(opts.get("coupling"), dict):
        coupling = dict(opts["coupling"])
        coupling["enabled"] = True
        opts["coupling"] = coupling
    opts["electrothermal"] = True
    return analyze_thermal(project, operating=operating, loss_result=loss_result, options=opts)


def transient_step_response(
    project: dict[str, Any],
    options: dict[str, Any] | None = None,
    loss_result: dict[str, Any] | None = None,
    operating: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """First-order / lumped-capacitance transient step or pulse response.

    ``options`` must provide ``t_s`` (or ``transient.t_s``) and may provide
    ``pulse_duration_s``, ``transient_node``, ``operating`` and any
    :func:`analyze_thermal` options (losses / coupling / ambient).
    """
    if not isinstance(project, dict):
        raise ValueError(f"project must be a dict, got {type(project).__name__}")
    if options is not None and not isinstance(options, dict):
        raise ValueError(f"options must be a dict or None, got {type(options).__name__}")
    if operating is not None and not isinstance(operating, dict):
        raise ValueError(f"operating must be a dict or None, got {type(operating).__name__}")
    opts = copy.deepcopy(options or {})
    if operating is None and isinstance(opts.get("operating"), dict):
        operating = opts.pop("operating")
    has_t = (
        opts.get("t_s") is not None
        or opts.get("time_s") is not None
        or (isinstance(opts.get("transient"), dict) and (opts["transient"].get("t_s") is not None or opts["transient"].get("time_s") is not None))
    )
    if not has_t:
        raise ValueError(
            "transient_step_response requires options.t_s (or options.time_s / options.transient.t_s)"
        )
    steady = analyze_thermal(project, operating=operating, loss_result=loss_result, options=opts)
    tr = steady["transient"]
    missing = list(steady.get("missing", []))
    for item in tr.get("missing", []):
        if item not in missing:
            missing.append(item)
    steady_status = steady["status"]
    tr_status = tr["status"]
    if steady_status == "FAIL" or tr_status == "FAIL":
        status = "FAIL"
    elif steady_status == "UNVERIFIED" or tr_status == "UNVERIFIED":
        status = "UNVERIFIED"
    elif steady_status == "WARN" or tr.get("warnings"):
        status = "WARN"
    else:
        status = "VALID"
    out = dict(tr)
    out.update(
        {
            "ok": status != "FAIL",
            "status": status,
            "steady_status": steady_status,
            "steady_missing": list(steady.get("missing", [])),
            "steady_warnings": list(steady.get("warnings", [])),
            "missing": _dedupe(missing),
            "hotspot": steady.get("hotspot"),
            "result": {
                "p_cu_w": steady["result"]["p_cu_w"] if steady.get("result") else None,
                "p_core_w": steady["result"]["p_core_w"] if steady.get("result") else None,
                "total_loss_w": steady["result"]["total_loss_w"] if steady.get("result") else None,
                "ambient_temp_c": steady["result"]["ambient_temp_c"] if steady.get("result") else None,
                "coupled": steady["result"]["coupled"] if steady.get("result") else False,
                "converged": steady["result"]["converged"] if steady.get("result") else False,
            },
            "loss_source": steady.get("loss_source"),
            "schema_version": SCHEMA_VERSION,
            "model_version": MODEL_VERSION,
            "provenance": steady.get("provenance"),
            "hardware": HARDWARE_STATUS,
        }
    )
    return _finalize_json(out)


def thermal_to_json(result: dict[str, Any]) -> str:
    """Strict JSON serialization (no NaN/Infinity) of a thermal result payload."""
    _assert_json_finite(result)
    return json.dumps(result, allow_nan=False, ensure_ascii=False)
