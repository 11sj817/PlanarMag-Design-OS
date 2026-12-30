"""V1 winding topology, stack-up, connection and MMF designer (offline, L0/L1).

Public API
----------
``design_winding(project, options=None) -> dict``
    Build a deterministic winding design from a project dict and optional
    options.  ``options`` accepts a layer-sequence string (``"SPPS"``,
    ``"PSSP"``, ``"PSPS"``, ``"SPS"``, ``"PSP"``, block/partial/interleaved
    custom sequences, arbitrary length >= 2 including 4/6/8/10/12/14/16 and
    extended stacks), explicit per-layer specs, explicit series/parallel
    wiring, centre tap / rectifier selection and ``groups`` for multiple
    transformers.

``validate_winding_design(design) -> dict``
    Re-run the structural / connectivity / polarity / MMF checks on a
    serialized design.

``winding_to_table(design) -> dict``
    Flatten the layer list into ``{columns, rows}`` for display/export.

Key semantic rule
-----------------
A sequence such as ``"SPPS"`` describes **layer order only**.  It does not
determine vias, series/parallel connections, taps, dots or the rectifier.  If
the caller supplies only a sequence (or layers without wiring), a clearly
marked *teaching default* is generated (1 turn/layer, primary series,
secondary parallel, layers chained head-to-tail in stack order).  The
assumptions list always records that this wiring was assumed, never inferred
from the sequence string.

Relationship to existing modules
--------------------------------
* ``planarmag.winding.graph.check_winding_graph`` is imported read-only and
  applied when the design fits its contract (integer turns >= 1, per-winding
  pure series/parallel, no centre tap, no fractional turns, auto-wired).  For
  centre taps, fractional turns, custom explicit wiring and multi-turn parallel
  anomalies the internal checker is authoritative and the legacy adapter is
  skipped with an explicit assumption note.
* ``planarmag.solvers.dowell.engine`` is called only analytically (classical
  Dowell F_R and 1-D layer-resolved foil loss) when copper thickness, width,
  frequency and currents are available.  No FEMM/Maxwell/PLECS solver, RPC or
  network call is ever made.

All outputs are research-only; hardware status is ``NOT_RELEASED``.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict, deque
from typing import Any, Iterable, Mapping

from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.core.models import (
    ConnectionEdge,
    ConnectionGraph,
    ConnectionNode,
    LayerSpec,
    Provenance,
    SourceKind,
    ValidationStatus,
    WindingSpec,
)
from planarmag.solvers.dowell.engine import (
    FoilLayer,
    dowell_foil_factor,
    foil_layer_sequence_loss,
    penetration_ratio,
)
from planarmag.winding.graph import check_winding_graph

SCHEMA_VERSION = "1.0.0"
HARDWARE_STATUS = "NOT_RELEASED"
MODEL_VERSION = "1.0.0"
_SIDE_NAMES = {"P": "primary", "S": "secondary", "A": "auxiliary"}
_SIDE_CODES = {
    "p": "P", "pri": "P", "prim": "P", "primary": "P", "原边": "P", "一次": "P",
    "s": "S", "sec": "S", "second": "S", "secondary": "S", "副边": "S", "二次": "S",
    "a": "A", "aux": "A", "auxiliary": "A", "辅助": "A", "tertiary": "A",
}
_ALLOWED_CONNECTIONS = ("series", "parallel", "custom")
_DEFAULT_CONNECTIONS = {"P": "series", "S": "parallel", "A": "series"}
_RECTIFIER_ALIASES = {
    "none": "none", "": "none", "no": "none", "无": "none", None: "none",
    "full-bridge": "full-bridge", "full_bridge": "full-bridge", "fullbridge": "full-bridge",
    "bridge": "full-bridge", "全桥": "full-bridge",
    "center-tap": "center-tap", "center_tap": "center-tap", "centertap": "center-tap",
    "centre-tap": "center-tap", "centre_tap": "center-tap", "ct": "center-tap",
    "中心抽头": "center-tap",
}
_VIA_TYPES = ("through", "buried", "blind")
_LENGTH_UNITS = {"m": 1.0, "mm": 1e-3, "um": 1e-6, "µm": 1e-6, "cm": 1e-2, "mil": 2.54e-5}
_FREQ_UNITS = {"hz": 1.0, "khz": 1e3, "mhz": 1e6, "ghz": 1e9}
_CURRENT_UNITS = {"a": 1.0, "ma": 1e-3, "ka": 1e3}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _num(value: Any) -> float | None:
    if _is_number(value):
        return float(value)
    return None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float):
            if not math.isfinite(value):
                return None
            return float(value)
        return value
    return value


def _norm_side_code(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return None
    text = str(value).strip()
    if not text:
        return None
    low = text.lower()
    if low in _SIDE_CODES:
        return _SIDE_CODES[low]
    if low[0] in _SIDE_CODES:
        return _SIDE_CODES[low[0]]
    if low[:3] in _SIDE_CODES:
        return _SIDE_CODES[low[:3]]
    return None


def _side_name(code: str | None) -> str:
    return _SIDE_NAMES.get(code or "", "unknown")


def _norm_sequence(seq: str) -> str:
    return seq.strip()


# ---------------------------------------------------------------------------
# Config source lookup and physical-parameter extraction
# ---------------------------------------------------------------------------


def _winding_sources(project: Any, options: Any, group_cfg: Any) -> list[dict[str, Any]]:
    """Ordered config sources, highest priority first."""
    sources: list[dict[str, Any]] = []
    if isinstance(group_cfg, dict):
        sources.append(group_cfg)
    if isinstance(options, dict):
        sources.append(options)
        for key in ("winding", "winding_design", "design"):
            sub = options.get(key)
            if isinstance(sub, dict):
                sources.append(sub)
            elif isinstance(sub, str) and key == "winding":
                sources.append({"layer_sequence": sub})
    if isinstance(project, dict):
        for key in ("winding", "winding_design"):
            sub = project.get(key)
            if isinstance(sub, dict):
                sources.append(sub)
            elif isinstance(sub, str) and key == "winding":
                sources.append({"layer_sequence": sub})
        design = project.get("design")
        if isinstance(design, dict):
            sub = design.get("winding")
            if isinstance(sub, dict):
                sources.append(sub)
            sources.append(design)
        sources.append(project)
    return sources


def _physical_sources(project: Any, options: Any, group_cfg: Any) -> list[dict[str, Any]]:
    """Ordered physical-parameter sources, highest priority first.

    Order: group config (flat then nested physical containers), options (flat,
    winding sub-dicts, nested physical containers), project (winding sub-dicts,
    physical containers such as requirements/operating_point/geometry, root).
    """
    sources: list[dict[str, Any]] = []
    if isinstance(group_cfg, dict):
        sources.append(group_cfg)
        for key in ("physical", "coil", "constraints"):
            sub = group_cfg.get(key)
            if isinstance(sub, dict):
                sources.append(sub)
    if isinstance(options, dict):
        sources.append(options)
        for key in ("winding", "winding_design", "design"):
            sub = options.get(key)
            if isinstance(sub, dict):
                sources.append(sub)
            elif isinstance(sub, str) and key == "winding":
                sources.append({"layer_sequence": sub})
        for key in ("physical", "coil", "constraints"):
            sub = options.get(key)
            if isinstance(sub, dict):
                sources.append(sub)
    if isinstance(project, dict):
        for key in ("winding", "winding_design"):
            sub = project.get(key)
            if isinstance(sub, dict):
                sources.append(sub)
            elif isinstance(sub, str) and key == "winding":
                sources.append({"layer_sequence": sub})
        design = project.get("design")
        if isinstance(design, dict):
            sub = design.get("winding")
            if isinstance(sub, dict):
                sources.append(sub)
            sources.append(design)
        for key in ("physical", "coil", "stackup", "geometry", "operating_point",
                    "operating", "requirements", "constraints", "inputs", "parameters"):
            sub = project.get(key)
            if isinstance(sub, dict):
                sources.append(sub)
        sources.append(project)
    # de-duplicate by identity while preserving order
    seen: set[int] = set()
    out: list[dict[str, Any]] = []
    for src in sources:
        if id(src) not in seen:
            seen.add(id(src))
            out.append(src)
    return out


def _find_in_sources(
    sources: Iterable[dict[str, Any]],
    keys: Iterable[str],
    predicate: Any = None,
) -> tuple[Any, int | None, str | None]:
    keys = tuple(keys)
    for idx, src in enumerate(sources):
        if not isinstance(src, dict):
            continue
        for key in keys:
            if key not in src or src[key] is None:
                continue
            value = src[key]
            if predicate is not None and not predicate(value):
                continue
            return value, idx, key
    return None, None, None


def _source_name(idx: int | None, group_index: int | None = None) -> str:
    if idx is None:
        return "none"
    if group_index is not None and idx == 0:
        return "group"
    return "options" if idx <= 3 else "project"


def _unwrap_scalar(value: Any, dimension: str | None = None) -> float | None:
    """Unwrap numeric or Param-like ``{value, unit}`` dict into a float."""
    unit = None
    if isinstance(value, dict) and "value" in value:
        unit = value.get("unit")
        value = value.get("value")
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except (TypeError, ValueError):
            return None
    if not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        return None
    val = float(value)
    if dimension and unit:
        u = str(unit).strip().lower()
        table = {"length": _LENGTH_UNITS, "frequency": _FREQ_UNITS, "current": _CURRENT_UNITS}.get(dimension)
        if table:
            factor = table.get(u)
            if factor is not None:
                val *= factor
    return val


def _find_physical_scalar(
    sources: Iterable[dict[str, Any]],
    spec: list[tuple[str, str | None, float]],
) -> tuple[float | None, dict[str, Any] | None]:
    """Find first matching physical scalar.

    ``spec`` is a list of ``(key, dimension, implicit_factor)`` where
    ``implicit_factor`` is applied when the value is a bare number (the key
    suffix already encodes the unit, e.g. ``_mm``).
    """
    for src in sources:
        if not isinstance(src, dict):
            continue
        for key, dim, factor in spec:
            if key not in src or src[key] is None:
                continue
            raw = src[key]
            # If Param dict carries an explicit unit, let _unwrap_scalar convert.
            if isinstance(raw, dict) and "value" in raw:
                val = _unwrap_scalar(raw, dim)
            else:
                val = _unwrap_scalar(raw, None)
                if val is not None:
                    val *= factor
            if val is not None:
                return val, src
    return None, None


def _resolve_physical_values(
    project: Any, options: Any, group_cfg: Any, layer_specs: list[dict[str, Any]],
) -> dict[str, Any]:
    sources = _physical_sources(project, options, group_cfg)
    thickness, _ = _find_physical_scalar(sources, [
        ("copper_thickness_m", "length", 1.0),
        ("copper_thickness_mm", "length", 1e-3),
        ("copper_thickness_um", "length", 1e-6),
        ("copper_thickness_µm", "length", 1e-6),
        ("copper_thickness", "length", 1.0),
        ("foil_thickness_m", "length", 1.0),
        ("foil_m", "length", 1.0),
        ("copper_foil_thickness_m", "length", 1.0),
        ("thickness_m", "length", 1.0),
    ])
    width, _ = _find_physical_scalar(sources, [
        ("copper_width_m", "length", 1.0),
        ("copper_width_mm", "length", 1e-3),
        ("copper_width_um", "length", 1e-6),
        ("copper_width", "length", 1.0),
        ("foil_width_m", "length", 1.0),
        ("winding_width_m", "length", 1.0),
        ("conductor_width_m", "length", 1.0),
        ("width_m", "length", 1.0),
    ])
    frequency, _ = _find_physical_scalar(sources, [
        ("frequency_hz", "frequency", 1.0),
        ("operating_frequency_hz", "frequency", 1.0),
        ("freq_hz", "frequency", 1.0),
        ("fsw_hz", "frequency", 1.0),
        ("frequency_khz", "frequency", 1e3),
        ("frequency_mhz", "frequency", 1e6),
        ("frequency", "frequency", 1.0),
    ])
    primary_current, _ = _find_physical_scalar(sources, [
        ("primary_current_rms_a", "current", 1.0),
        ("i_primary_rms_a", "current", 1.0),
        ("primary_current_a", "current", 1.0),
        ("primary_load_rms_a", "current", 1.0),
    ])
    secondary_current, _ = _find_physical_scalar(sources, [
        ("secondary_current_rms_a", "current", 1.0),
        ("i_secondary_rms_a", "current", 1.0),
        ("secondary_current_a", "current", 1.0),
        ("secondary_load_rms_a", "current", 1.0),
    ])
    rho, _ = _find_physical_scalar(sources, [
        ("copper_resistivity_ohm_m", None, 1.0),
        ("rho_ohm_m", None, 1.0),
        ("rho_cu_ohm_m", None, 1.0),
    ])
    winding_currents = None
    for src in sources:
        if isinstance(src, dict):
            for key in ("winding_currents_a", "winding_rms_currents_a", "currents_a"):
                val = src.get(key)
                if isinstance(val, dict) and val:
                    winding_currents = dict(val)
                    break
        if winding_currents is not None:
            break

    per_layer: list[dict[str, float | None]] = []
    for spec in layer_specs:
        if not isinstance(spec, dict):
            spec = {}
        th, _ = _find_physical_scalar([spec], [
            ("copper_thickness_m", "length", 1.0),
            ("copper_thickness_mm", "length", 1e-3),
            ("copper_thickness_um", "length", 1e-6),
            ("thickness_m", "length", 1.0),
            ("foil_m", "length", 1.0),
        ])
        wd, _ = _find_physical_scalar([spec], [
            ("copper_width_m", "length", 1.0),
            ("copper_width_mm", "length", 1e-3),
            ("width_m", "length", 1.0),
        ])
        per_layer.append({"copper_thickness_m": th, "copper_width_m": wd})

    return {
        "copper_thickness_m": thickness,
        "copper_width_m": width,
        "frequency_hz": frequency,
        "primary_current_rms_a": primary_current,
        "secondary_current_rms_a": secondary_current,
        "rho_ohm_m": rho,
        "winding_currents_a": winding_currents,
        "per_layer": per_layer,
        "sources": sources,
    }


# ---------------------------------------------------------------------------
# Input parsing: windings, layers, sequence, explicit connections
# ---------------------------------------------------------------------------


def _normalize_windings_entries(raw: Any) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for idx, item in enumerate(raw):
            if isinstance(item, str):
                text = item.strip()
                if ":" in text:
                    wid, conn = text.split(":", 1)
                    entries.append({"id": wid.strip(), "connection": conn.strip()})
                else:
                    entries.append({"id": text})
            elif isinstance(item, dict):
                entries.append(dict(item))
    elif isinstance(raw, dict):
        for key, val in raw.items():
            if isinstance(val, str):
                entries.append({"id": str(key), "connection": val})
            elif isinstance(val, dict):
                entry = dict(val)
                entry.setdefault("id", str(key))
                entries.append(entry)
    return entries


def _parse_bool_flag(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "yes", "1", "on", "enabled"):
            return True
        if low in ("false", "no", "0", "off", "disabled", "none"):
            return False
    return None


def _parse_center_tap_request(raw: Any) -> dict[str, Any]:
    request: dict[str, Any] = {
        "requested": False, "target": "S", "net": None, "raw": raw,
        "invalid_reason": None, "specified": raw is not None,
    }
    if raw is None:
        return request
    if isinstance(raw, bool):
        request["requested"] = raw
        return request
    if isinstance(raw, str):
        low = raw.strip().lower()
        flag = _parse_bool_flag(raw)
        if flag is not None:
            request["requested"] = flag
            return request
        if low in ("secondary", "s", "sec", "auto", "center", "ct", "中心抽头"):
            request["requested"] = True
            request["target"] = "S"
            return request
        if low in ("primary", "p", "pri", "原边"):
            request["requested"] = True
            request["target"] = "P"
            return request
        request["requested"] = True
        request["invalid_reason"] = f"unrecognized center_tap value {raw!r}"
        return request
    if isinstance(raw, dict):
        enabled = raw.get("enabled")
        if enabled is None:
            enabled = True
        flag = _parse_bool_flag(enabled)
        request["requested"] = bool(flag) if flag is not None else bool(enabled)
        target = raw.get("winding") or raw.get("side") or raw.get("target") or "S"
        code = _norm_side_code(target)
        if code is None and isinstance(target, str):
            code = target
        request["target"] = code or "S"
        net = raw.get("net") or raw.get("center_net") or raw.get("center_tap_net")
        if isinstance(net, str) and net.strip():
            request["net"] = net.strip()
        half_windings = raw.get("half_windings")
        if isinstance(half_windings, (list, tuple)):
            request["half_windings"] = [str(x) for x in half_windings]
        return request
    request["requested"] = True
    request["invalid_reason"] = f"unsupported center_tap value type {type(raw).__name__}"
    return request


def _parse_rectifier(raw: Any) -> tuple[str, bool, Any]:
    """Return (normalized, valid, raw)."""
    if raw is None:
        return "none", True, raw
    if isinstance(raw, str):
        norm = _RECTIFIER_ALIASES.get(raw.strip().lower())
        if norm is not None:
            return norm, True, raw
        return raw.strip(), False, raw
    return str(raw), False, raw


def _parse_expected_ratio(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, dict) and "value" in raw:
        raw = raw["value"]
    if _is_number(raw):
        return float(raw)
    if isinstance(raw, str):
        text = raw.strip()
        if ":" in text:
            try:
                a, b = text.split(":", 1)
                a, b = float(a), float(b)
                if b != 0:
                    return a / b
            except Exception:
                return None
        try:
            return float(text)
        except Exception:
            return None
    if isinstance(raw, (list, tuple)) and len(raw) == 2 and all(_is_number(x) for x in raw) and float(raw[1]) != 0:
        return float(raw[0]) / float(raw[1])
    return None


def _parse_polarity_spec(spec: Mapping[str, Any], kind: str = "layer") -> dict[str, Any]:
    """Parse ``polarity`` / ``dot`` / ``expected_polarity`` into +1/-1.

    For layers: polarity +1 means dot at ``start_net``; -1 means dot at
    ``end_net``.  ``dot`` string "start"/"end" also maps to +/-1.
    """
    out: dict[str, Any] = {
        "polarity": 1, "present": False, "invalid": False,
        "conflict": False, "invalid_detail": None, "dot_terminal": None,
    }
    pol_key = "polarity" if kind == "layer" else "expected_polarity"
    pol_val = spec.get(pol_key)
    if pol_val is None and kind != "layer":
        pol_val = spec.get("polarity")
    dot_val = spec.get("dot")
    if dot_val is None:
        dot_val = spec.get("dot_terminal") or spec.get("dot_side")
    parsed_pol: int | None = None
    if pol_val is not None:
        if isinstance(pol_val, bool):
            parsed_pol = 1 if pol_val else -1
        elif _is_number(pol_val) and float(pol_val) in (-1.0, 1.0):
            parsed_pol = int(float(pol_val))
        elif isinstance(pol_val, str):
            low = pol_val.strip().lower()
            if low in ("+1", "1", "+", "positive", "normal", "in_phase", "in-phase", "start", "a"):
                parsed_pol = 1
            elif low in ("-1", "-", "negative", "reverse", "reversed", "inverted", "end", "b"):
                parsed_pol = -1
        if parsed_pol is None:
            out["invalid"] = True
            out["invalid_detail"] = f"invalid polarity value {pol_val!r}; expected +1 or -1"
    parsed_dot: int | None = None
    dot_terminal = None
    if dot_val is not None:
        if isinstance(dot_val, bool):
            parsed_dot = 1 if dot_val else -1
        elif _is_number(dot_val) and float(dot_val) in (-1.0, 1.0):
            parsed_dot = int(float(dot_val))
        elif isinstance(dot_val, str):
            low = dot_val.strip().lower()
            if low in ("start", "a", "begin", "top", "dot", "+", "s"):
                parsed_dot = 1
                dot_terminal = "A"
            elif low in ("end", "b", "bottom", "undot", "-", "e"):
                parsed_dot = -1
                dot_terminal = "B"
        if parsed_dot is None and not out["invalid"]:
            out["invalid"] = True
            out["invalid_detail"] = f"invalid dot value {dot_val!r}; expected start/end or +/-1"
    if parsed_pol is not None and parsed_dot is not None and parsed_pol != parsed_dot:
        out["conflict"] = True
        out["invalid_detail"] = (
            f"polarity {parsed_pol:+d} conflicts with dot {dot_val!r} ({parsed_dot:+d})"
        )
    if parsed_pol is not None:
        out["polarity"] = parsed_pol
        out["present"] = True
    elif parsed_dot is not None:
        out["polarity"] = parsed_dot
        out["present"] = True
    out["dot_terminal"] = dot_terminal
    return out


def _parse_direction(value: Any) -> tuple[int | None, bool]:
    if value is None:
        return None, True
    if isinstance(value, bool):
        return (1 if value else -1), True
    if _is_number(value) and float(value) in (-1.0, 1.0):
        return int(float(value)), True
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("+1", "1", "+", "forward", "fwd", "start_to_end", "start->end", "ccw", "up", "in"):
            return 1, True
        if low in ("-1", "-", "reverse", "rev", "end_to_start", "end->start", "cw", "down", "out"):
            return -1, True
    return None, False


def _normalize_connection_value(value: Any) -> str | None:
    if isinstance(value, dict):
        for key in ("connection", "wiring", "topology", "mode", "type"):
            if key in value:
                return _normalize_connection_value(value[key])
        return None
    if not isinstance(value, str):
        return None
    low = value.strip().lower().replace("_", "-")
    if low in ("series", "串", "串联", "serial"):
        return "series"
    if low in ("parallel", "并", "并联", "parallel-connected"):
        return "parallel"
    if low in ("custom", "explicit", "manual", "自定义"):
        return "custom"
    return None


def _parse_sequence_tokens(
    seq: str,
    entry_by_symbol: Mapping[str, dict[str, Any]],
    side_default_wid: Mapping[str, str],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Tokenize a layer sequence.

    Supported forms:
    * compact symbols: ``"SPPS"``, ``"PSPSPSPS"``, arbitrary length >= 2;
    * declared multi-character symbols: ``"PRI,SEC,PRI,SEC"``;
    * named tokens separated by comma/space/semicolon/pipe/slash:
      ``"P1,S1,P2,S2"`` or ``"P1 S1 P2 S2"``.
    """
    raw = seq.strip()
    errors: list[str] = []
    if not raw:
        return [], ["empty layer sequence"]
    sep_mode = bool(re.search(r"[,;|/\s]", raw))
    tokens_out: list[dict[str, Any]] = []
    if sep_mode:
        parts = [p for p in re.split(r"[,;|/\s]+", raw) if p]
        for part in parts:
            entry = entry_by_symbol.get(part)
            if entry is not None:
                sc = entry["side_code"]
                sym = entry.get("symbol") or entry.get("id") or part
                is_bare_symbol = part in (entry.get("symbol"), entry.get("id"))
                tokens_out.append({
                    "token": part, "symbol": sym, "side_code": sc,
                    "winding_id": entry["id"],
                    "explicit_name": part if (len(part) > 1 and not is_bare_symbol) else None,
                })
                continue
            if len(part) == 1 and part in ("P", "S", "A"):
                sc = part
                tokens_out.append({
                    "token": part, "symbol": part, "side_code": sc,
                    "winding_id": side_default_wid.get(sc, sc), "explicit_name": None,
                })
                continue
            upper = part.upper()
            prefix = None
            for pfx, code in (("PRIMARY", "P"), ("PRI", "P"), ("SECONDARY", "S"), ("SEC", "S"),
                              ("AUXILIARY", "A"), ("AUX", "A")):
                if upper.startswith(pfx):
                    prefix = (pfx, code)
                    break
            if prefix is not None:
                rest = upper[len(prefix[0]):]
                if rest == "" or re.fullmatch(r"[0-9A-Za-z_\-]*", rest):
                    sc = prefix[1]
                    tokens_out.append({
                        "token": part, "symbol": part[: len(prefix[0])], "side_code": sc,
                        "winding_id": side_default_wid.get(sc, sc),
                        "explicit_name": part,
                    })
                    continue
            first = upper[0]
            if first in ("P", "S", "A") and re.fullmatch(r"[0-9A-Za-z_\-]+", upper):
                sc = first
                tokens_out.append({
                    "token": part, "symbol": part[:1] if len(part) > 1 else first, "side_code": sc,
                    "winding_id": side_default_wid.get(sc, sc),
                    "explicit_name": part if len(part) > 1 else None,
                })
                continue
            errors.append(f"unknown layer token {part!r}")
        return tokens_out, errors

    # compact mode: greedy match declared symbols (longest first), else single chars
    multi_symbols = sorted((s for s in entry_by_symbol if len(s) > 1), key=len, reverse=True)
    allowed_single = set(entry_by_symbol) | {"P", "S", "A"}
    i = 0
    while i < len(raw):
        matched = None
        for sym in multi_symbols:
            if raw.startswith(sym, i):
                matched = sym
                break
        if matched is not None:
            entry = entry_by_symbol[matched]
            sc = entry["side_code"]
            tokens_out.append({
                "token": matched, "symbol": matched, "side_code": sc,
                "winding_id": entry["id"], "explicit_name": None,
            })
            i += len(matched)
            continue
        ch = raw[i]
        entry = entry_by_symbol.get(ch)
        if entry is not None:
            sc = entry["side_code"]
            tokens_out.append({
                "token": ch, "symbol": ch, "side_code": sc,
                "winding_id": entry["id"], "explicit_name": None,
            })
        elif ch in allowed_single:
            sc = ch if ch in _SIDE_NAMES else _norm_side_code(ch)
            if sc is None:
                errors.append(f"unknown layer symbol {ch!r}")
                i += 1
                continue
            tokens_out.append({
                "token": ch, "symbol": ch, "side_code": sc,
                "winding_id": side_default_wid.get(sc, sc), "explicit_name": None,
            })
        else:
            errors.append(f"invalid layer symbol {ch!r}")
        i += 1
    return tokens_out, errors


def _parse_explicit_layer_specs(
    raw_layers: list[Any],
    entry_by_symbol: Mapping[str, dict[str, Any]],
    entry_by_id: Mapping[str, dict[str, Any]],
    side_default_wid: Mapping[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    layers: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    auto_counts: dict[str, int] = defaultdict(int)
    used_names: set[str] = set()
    for idx, raw_item in enumerate(raw_layers):
        if isinstance(raw_item, str):
            spec: dict[str, Any] = {"name": raw_item}
        elif isinstance(raw_item, Mapping):
            spec = dict(raw_item)
        else:
            issues.append({"code": "INVALID_LAYER_TOKEN", "detail": f"layer entry #{idx + 1} is not a string or object"})
            continue
        name_raw = spec.get("name") or spec.get("id") or spec.get("layer") or spec.get("label")
        raw_wid = spec.get("winding_id") or spec.get("winding") or spec.get("winding_name")
        side_raw = spec.get("side") if spec.get("side") is not None else spec.get("winding_side")
        if side_raw is None:
            side_raw = spec.get("side_code")
        sc_from_side = _norm_side_code(side_raw) if side_raw is not None else None
        if side_raw is not None and sc_from_side is None:
            issues.append({"code": "INVALID_SIDE", "detail": f"layer #{idx + 1}: invalid side {side_raw!r}"})
        entry = None
        if raw_wid is not None:
            entry = entry_by_symbol.get(str(raw_wid)) or entry_by_id.get(str(raw_wid))
        wid = entry["id"] if entry is not None else (str(raw_wid).strip() if raw_wid is not None else None)
        sc = sc_from_side
        if sc is None and entry is not None:
            sc = entry["side_code"]
        if sc is None and wid:
            base = str(wid).split("_")[0]
            sc = _norm_side_code(base) or _norm_side_code(str(wid)[:1])
        if sc is None and isinstance(name_raw, str) and name_raw:
            sc = _norm_side_code(name_raw[0])
        if entry is not None and sc is not None and entry["side_code"] and sc != entry["side_code"]:
            issues.append({
                "code": "LAYER_SIDE_CONFLICT",
                "detail": f"layer #{idx + 1}: side {sc} conflicts with winding {entry['id']} ({entry['side_code']})",
            })
        if wid is None:
            wid = side_default_wid.get(sc or "", sc)
        if wid is None:
            issues.append({"code": "INVALID_SIDE", "detail": f"layer #{idx + 1}: cannot determine side or winding"})
            continue
        # If side still missing, infer from winding registry/prefix.
        if sc is None:
            entry2 = entry_by_id.get(str(wid))
            if entry2 is not None:
                sc = entry2["side_code"]
            else:
                sc = _norm_side_code(str(wid).split("_")[0]) or _norm_side_code(str(wid)[:1])
        if sc is None:
            issues.append({"code": "INVALID_SIDE", "detail": f"layer #{idx + 1}: invalid or missing side"})
            continue
        wid = str(wid)
        auto_counts[wid] += 1
        if name_raw is None or not str(name_raw).strip():
            auto_name = f"{sc}{auto_counts[wid]}"
            base = auto_name
            n = 2
            while base in used_names:
                base = f"{auto_name}_{n}"
                n += 1
            name = base
        else:
            name = str(name_raw).strip()
            if name in used_names:
                issues.append({"code": "DUPLICATE_LAYER_NAME", "detail": f"duplicate layer name {name!r}"})
                base = f"{name}_{idx + 1}"
                while base in used_names:
                    base += "_x"
                name = base
        used_names.add(name)
        turns_raw = spec.get("turns")
        if turns_raw is None:
            turns_raw = spec.get("turns_per_layer")
        pol = _parse_polarity_spec(spec, kind="layer")
        dir_val, dir_valid = _parse_direction(
            spec.get("current_direction") if "current_direction" in spec else spec.get("direction")
        )
        start_net = spec.get("start_net") if spec.get("start_net") is not None else spec.get("net_start")
        end_net = spec.get("end_net") if spec.get("end_net") is not None else spec.get("net_end")
        layers.append({
            "name": name,
            "order": idx + 1,
            "side_code": sc,
            "winding_id": wid,
            "turns_raw": turns_raw,
            "turns_given": turns_raw is not None,
            "fractional_requested": bool(spec.get("fractional", False)),
            "polarity": pol["polarity"],
            "polarity_present": pol["present"],
            "polarity_invalid": pol["invalid"],
            "polarity_invalid_detail": pol["invalid_detail"],
            "polarity_conflict": pol["conflict"],
            "current_direction_input": dir_val,
            "direction_invalid": not dir_valid,
            "start_net_input": str(start_net).strip() if isinstance(start_net, str) and start_net.strip() else None,
            "end_net_input": str(end_net).strip() if isinstance(end_net, str) and end_net.strip() else None,
            "current_rms_a_input": _num(spec.get("current_rms_a") if "current_rms_a" in spec else spec.get("current_a")),
            "from_explicit_spec": True,
            "raw_spec": dict(spec),
        })
    return layers, issues


def _layers_from_sequence_tokens(
    tokens: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    layers: list[dict[str, Any]] = []
    errors: list[str] = []
    counts: dict[str, int] = defaultdict(int)
    used: set[str] = set()
    for idx, tok in enumerate(tokens):
        wid = tok["winding_id"]
        sc = tok["side_code"]
        counts[wid] += 1
        prefix = tok["symbol"] or sc
        if tok.get("explicit_name"):
            name = tok["explicit_name"]
            if name in used:
                errors.append(f"duplicate layer name {name!r} in sequence")
                n = 2
                base = f"{name}_{n}"
                while base in used:
                    n += 1
                    base = f"{name}_{n}"
                name = base
        else:
            name = f"{prefix}{counts[wid]}"
            n = 2
            base = name
            while base in used:
                name = f"{base}_{n}"
                n += 1
        if sc not in _SIDE_NAMES:
            errors.append(f"invalid side code {sc!r} for layer {name}")
        used.add(name)
        layers.append({
            "name": name, "order": idx + 1, "side_code": sc, "winding_id": wid,
            "turns_raw": None, "turns_given": False, "fractional_requested": False,
            "polarity": 1, "polarity_present": False, "polarity_invalid": False,
            "polarity_invalid_detail": None, "polarity_conflict": False,
            "current_direction_input": None, "direction_invalid": False,
            "start_net_input": None, "end_net_input": None,
            "current_rms_a_input": None, "from_explicit_spec": False, "raw_spec": {},
        })
    return layers, errors


def _parse_explicit_connection_entries(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, Mapping):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    entries = []
    for item in raw:
        if isinstance(item, Mapping):
            entries.append(dict(item))
        elif isinstance(item, str):
            # "P1.end -> P2.start" shorthand
            text = item.replace("->", ">").replace("→", ">")
            if ">" in text:
                a, b = text.split(">", 1)
                entries.append({"from": a.strip(), "to": b.strip()})
    return entries


def _pad_ref(text: str, layer_names: set[str], default_end: str) -> tuple[str | None, str | None, str]:
    """Resolve ``"P1.end"`` / ``"P1:end"`` / ``"P1"`` to (layer, end, kind)."""
    t = str(text).strip()
    for sep in (".", ":", "@"):
        if sep in t:
            layer, end = t.rsplit(sep, 1)
            low = end.strip().lower()
            if low in ("start", "s", "a", "begin"):
                end_norm = "start"
            elif low in ("end", "e", "b", "finish"):
                end_norm = "end"
            else:
                end_norm = None
            if layer.strip() in layer_names and end_norm:
                return layer.strip(), end_norm, "pad"
            return None, None, "net"
    if t in layer_names:
        return t, default_end, "pad"
    return None, None, "net"


# ---------------------------------------------------------------------------
# DSU helper for net resolution
# ---------------------------------------------------------------------------


class _DSU:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}
        self.order: dict[str, int] = {}

    def add(self, x: str) -> None:
        if x not in self.parent:
            self.parent[x] = x
            self.order[x] = len(self.order)

    def find(self, x: str) -> str:
        self.add(x)
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            nxt = self.parent[x]
            self.parent[x] = root
            x = nxt
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if self.order[ra] <= self.order[rb]:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


# ---------------------------------------------------------------------------
# Wiring: nets, connections and centre tap construction
# ---------------------------------------------------------------------------


def _via_type_for_layers(
    layer_names: Iterable[str],
    layer_by_name: Mapping[str, dict[str, Any]],
    n_layers: int,
    explicit_type: str | None = None,
) -> tuple[str, str | None]:
    norm_explicit = None
    if isinstance(explicit_type, str):
        low = explicit_type.strip().lower().replace("_", "-")
        if low in ("through", "through-hole", "thru", "pth"):
            norm_explicit = "through"
        elif low in ("buried",):
            norm_explicit = "buried"
        elif low in ("blind",):
            norm_explicit = "blind"
        elif low in ("via", "interconnect", "wire", "microvia"):
            norm_explicit = low
    if norm_explicit in _VIA_TYPES:
        return norm_explicit, norm_explicit
    orders = [layer_by_name[n]["order"] for n in layer_names if n in layer_by_name]
    if orders and n_layers > 0:
        lo, hi = min(orders), max(orders)
        if n_layers == 1:
            vtype = "through"
        elif lo == 1 and hi == n_layers:
            vtype = "through"
        elif lo == 1 or hi == n_layers:
            vtype = "blind"
        elif lo == hi:
            vtype = "through" if lo in (1, n_layers) else "buried"
        else:
            vtype = "buried"
        return vtype, norm_explicit
    if norm_explicit in _VIA_TYPES:
        return norm_explicit, norm_explicit
    return "via", norm_explicit


def _wire_group(
    layers_raw: list[dict[str, Any]],
    windings: dict[str, dict[str, Any]],
    explicit_entries: list[dict[str, Any]],
    ct_request: dict[str, Any],
    assumptions: list[str],
    assumption_codes: list[str],
    input_issues: list[dict[str, str]],
    net_prefix: str,
) -> dict[str, Any]:
    dsu = _DSU()
    layer_names = {ly["name"] for ly in layers_raw}
    layer_by_name = {ly["name"]: ly for ly in layers_raw}
    terminal_names: list[str] = []
    explicit_net_names: list[str] = []
    joint_names: list[str] = []
    token_order = [0]

    def add_named(name: str, kind: str) -> str:
        token = f"N:{name}"
        dsu.add(token)
        if kind == "terminal" and name not in terminal_names:
            terminal_names.append(name)
        elif kind == "explicit" and name not in explicit_net_names:
            explicit_net_names.append(name)
        elif kind == "joint" and name not in joint_names:
            joint_names.append(name)
        return token

    def add_ep(name: str, end: str) -> str:
        token = f"EP:{name}:{end}"
        dsu.add(token)
        return token

    def add_nc(name: str, end: str) -> str:
        token = f"NC:{name}:{end}"
        dsu.add(token)
        return token

    planned: list[dict[str, Any]] = []  # internal planned connections

    def add_plan(
        kind: str, layers_seq: list[str], pad_from: str | None, pad_to: str | None,
        token_from: str | None, token_to: str | None, winding_id: str | None,
        explicit_type: str | None = None, covered: list[tuple[str, str]] | None = None,
        raw_nets: tuple[str | None, str | None] = (None, None), explicit_entry: dict[str, Any] | None = None,
    ) -> None:
        planned.append({
            "kind": kind, "layers": list(dict.fromkeys(layers_seq)),
            "pad_from": pad_from, "pad_to": pad_to,
            "token_from": token_from, "token_to": token_to,
            "winding_id": winding_id, "explicit_type": explicit_type,
            "covered": covered or [], "raw_nets": raw_nets,
            "explicit_entry": explicit_entry,
        })

    # ---- 1. layer endpoints and explicit layer-level nets ------------------
    for ly in layers_raw:
        name = ly["name"]
        dsu.add(f"EP:{name}:start")
        dsu.add(f"EP:{name}:end")
        if ly.get("start_net_input"):
            tok = add_named(ly["start_net_input"], "explicit")
            dsu.union(f"EP:{name}:start", tok)
        if ly.get("end_net_input"):
            tok = add_named(ly["end_net_input"], "explicit")
            dsu.union(f"EP:{name}:end", tok)
        ly["_had_explicit_net"] = bool(ly.get("start_net_input") or ly.get("end_net_input"))

    # ---- 2. determine which windings are explicitly wired ------------------
    referenced_wids: set[str] = set()
    referenced_layers: set[str] = set()
    referenced_terminals: set[str] = set()
    parsed_ops: list[dict[str, Any]] = []  # (pairs to union, planned specs)

    def wid_from_layer(lname: str | None) -> str | None:
        if lname and lname in layer_by_name:
            return layer_by_name[lname]["winding_id"]
        return None

    def infer_wid_from_name_or_layers(entry: Mapping[str, Any], pads: list[str], layers_seq: list[str]) -> str | None:
        w = entry.get("winding_id") or entry.get("winding")
        if w is not None:
            w = str(w)
            if w in windings:
                return w
            for wid, wd in windings.items():
                if w == wd.get("symbol") or w == wd.get("side_code") or w == wd.get("side_name"):
                    return wid
        for lname in layers_seq:
            if lname in layer_by_name:
                return layer_by_name[lname]["winding_id"]
        for pad in pads:
            lay, _end, _kind = _pad_ref(pad, layer_names, "end")
            if lay:
                return wid_from_layer(lay)
        return None

    for entry in explicit_entries:
        kind_raw = entry.get("kind") or entry.get("role") or entry.get("semantic") or ""
        type_raw = entry.get("type") or entry.get("via_type") or entry.get("connection_type")
        kind_low = str(kind_raw).strip().lower() if isinstance(kind_raw, str) else ""
        if kind_low in ("via", "through", "buried", "blind", "interconnect", "wire") and type_raw is None:
            type_raw = kind_raw
            kind_low = ""
        if type_raw is not None and kind_low in ("", "via", "interconnect", "wire"):
            # 'kind' might itself hold via information already handled above
            pass
        layers_seq = entry.get("layers")
        layers_seq = [str(x) for x in layers_seq] if isinstance(layers_seq, (list, tuple)) else []
        for lname in layers_seq:
            if lname in layer_names:
                referenced_layers.add(lname)

        # --- chain / series shorthand on layers list
        if kind_low in ("series", "chain", "series_chain") and len(layers_seq) >= 2:
            pairs = []
            for a, b in zip(layers_seq[:-1], layers_seq[1:]):
                if a not in layer_names or b not in layer_names:
                    input_issues.append({"code": "EXPLICIT_CONNECTION_INVALID", "detail": f"unknown layer in series chain {a!r}->{b!r}"})
                    continue
                tok_a, tok_b = add_ep(a, "end"), add_ep(b, "start")
                dsu.union(tok_a, tok_b)
                wid = wid_from_layer(a) or wid_from_layer(b)
                add_plan("series_link", [a, b], f"{a}.end", f"{b}.start", tok_a, tok_b, wid,
                         explicit_type=type_raw, covered=[(a, "end"), (b, "start")],
                         explicit_entry=entry)
                pairs.append((a, b))
            if layers_seq:
                w = wid_from_layer(layers_seq[0])
                if w:
                    referenced_wids.add(w)
            continue

        # --- parallel shorthand on layers list
        if kind_low == "parallel" and len(layers_seq) >= 2:
            valid = [n for n in layers_seq if n in layer_names]
            if len(valid) >= 2:
                tok0s, tok0e = add_ep(valid[0], "start"), add_ep(valid[0], "end")
                for other in valid[1:]:
                    dsu.union(tok0s, add_ep(other, "start"))
                    dsu.union(tok0e, add_ep(other, "end"))
                wid = wid_from_layer(valid[0])
                if wid:
                    referenced_wids.add(wid)
                add_plan("parallel_tap", valid, f"{valid[0]}.start", f"{valid[1]}.start",
                         tok0s, add_ep(valid[1], "start"), wid, explicit_type=type_raw,
                         covered=[(n, "start") for n in valid], explicit_entry=entry)
                add_plan("parallel_tap", valid, f"{valid[0]}.end", f"{valid[1]}.end",
                         tok0e, add_ep(valid[1], "end"), wid, explicit_type=type_raw,
                         covered=[(n, "end") for n in valid], explicit_entry=entry)
            continue

        # --- center tap shorthand on layers list
        if kind_low in ("center_tap", "centertap", "ct", "tap") and len(layers_seq) >= 2:
            center_name = entry.get("net") or entry.get("center_net") or entry.get("net_from") or "CT"
            center_tok = add_named(str(center_name), "explicit")
            a, b = layers_seq[0], layers_seq[-1]
            if a in layer_names and b in layer_names:
                a_end = "end"
                b_start = "start"
                tok_a, tok_b = add_ep(a, a_end), add_ep(b, b_start)
                dsu.union(tok_a, center_tok)
                dsu.union(tok_b, center_tok)
                wid = wid_from_layer(a) or wid_from_layer(b)
                add_plan("center_tap", [a, b], f"{a}.{a_end}", f"{b}.{b_start}",
                         tok_a, tok_b, wid, explicit_type=type_raw,
                         covered=[(a, a_end), (b, b_start)], raw_nets=(str(center_name), str(center_name)),
                         explicit_entry=entry)
                if wid:
                    referenced_wids.add(wid)
            continue

        # --- explicit pad-to-pad / explicit layer keys
        from_layer = entry.get("from_layer")
        to_layer = entry.get("to_layer")
        from_end = entry.get("from_end") if entry.get("from_end") is not None else "end"
        to_end = entry.get("to_end") if entry.get("to_end") is not None else "start"
        from_end = "start" if str(from_end).lower() in ("start", "a", "s") else "end"
        to_end = "start" if str(to_end).lower() in ("start", "a", "s") else "end"
        from_tok = to_tok = None
        from_pad = to_pad = None
        pair_layers: list[str] = []
        raw_nets: list[str | None] = [None, None]
        if from_layer is not None and to_layer is not None:
            fl, tl = str(from_layer), str(to_layer)
            if fl in layer_names and tl in layer_names:
                from_tok, to_tok = add_ep(fl, from_end), add_ep(tl, to_end)
                from_pad, to_pad = f"{fl}.{from_end}", f"{tl}.{to_end}"
                pair_layers = [fl, tl]
            else:
                input_issues.append({"code": "EXPLICIT_CONNECTION_INVALID", "detail": f"unknown from_layer/to_layer {fl!r}/{tl!r}"})
        else:
            from_ref = entry.get("from_pad") or entry.get("from")
            to_ref = entry.get("to_pad") or entry.get("to")
            if from_ref is not None:
                fl, fe, fk = _pad_ref(str(from_ref), layer_names, from_end)
                if fk == "pad":
                    from_tok, from_pad = add_ep(fl, fe), f"{fl}.{fe}"
                    pair_layers.append(fl)
                else:
                    raw_nets[0] = str(from_ref)
                    from_tok = add_named(str(from_ref), "explicit")
                    from_pad = str(from_ref)
            elif entry.get("net_from") is not None:
                raw_nets[0] = str(entry.get("net_from"))
                from_tok = add_named(raw_nets[0], "explicit")
                from_pad = raw_nets[0]
            if to_ref is not None:
                tl, te, tk = _pad_ref(str(to_ref), layer_names, to_end)
                if tk == "pad":
                    to_tok, to_pad = add_ep(tl, te), f"{tl}.{te}"
                    pair_layers.append(tl)
                else:
                    raw_nets[1] = str(to_ref)
                    to_tok = add_named(str(to_ref), "explicit")
                    to_pad = str(to_ref)
            elif entry.get("net_to") is not None:
                raw_nets[1] = str(entry.get("net_to"))
                to_tok = add_named(raw_nets[1], "explicit")
                to_pad = raw_nets[1]
            if layers_seq and not pair_layers:
                pair_layers = list(layers_seq)

        if from_tok is not None and to_tok is not None:
            dsu.union(from_tok, to_tok)
            explicit_nets_in_entry = [n for n in raw_nets if n]
            for nm in explicit_nets_in_entry:
                if nm in terminal_names or any(nm in (w.get("terminal_a"), w.get("terminal_b"), (w.get("center_tap") or {}).get("net")) for w in windings.values()):
                    referenced_terminals.add(nm)
            # If compatibility requires terminal names, mark them as explicit too.
            covered: list[tuple[str, str]] = []
            for pad in (from_pad, to_pad):
                if pad and "." in pad:
                    lay, en = pad.rsplit(".", 1)
                    if lay in layer_names and en in ("start", "end"):
                        covered.append((lay, en))
            all_layers = list(dict.fromkeys(layers_seq + pair_layers))
            wid = infer_wid_from_name_or_layers(entry, [p for p in (from_pad, to_pad) if p], all_layers)
            kind = kind_low if kind_low in ("series_link", "parallel_tap", "center_tap", "net_join") else ""
            if not kind:
                if len(pair_layers) == 2 and pair_layers[0] in layer_by_name and pair_layers[1] in layer_by_name:
                    wl0, wl1 = wid_from_layer(pair_layers[0]), wid_from_layer(pair_layers[1])
                    if wl0 == wl1 and from_pad and to_pad and from_pad.endswith(".end") and to_pad.endswith(".start"):
                        kind = "series_link"
                    elif from_pad and to_pad and from_pad.rsplit(".", 1)[0] == to_pad.rsplit(".", 1)[0] and from_pad.endswith(".end") and to_pad.endswith(".end"):
                        kind = "parallel_tap"
                    elif from_pad and to_pad and from_pad.endswith(".start") and to_pad.endswith(".start"):
                        kind = "parallel_tap"
                    else:
                        kind = "net_join"
                else:
                    kind = "net_join"
            add_plan(kind, all_layers, from_pad, to_pad, from_tok, to_tok, wid,
                     explicit_type=type_raw, covered=covered,
                     raw_nets=(raw_nets[0], raw_nets[1]), explicit_entry=entry)
            if wid:
                referenced_wids.add(wid)
        elif kind_low or entry.get("net_from") is not None or entry.get("net_to") is not None:
            input_issues.append({"code": "EXPLICIT_CONNECTION_INVALID", "detail": f"could not resolve explicit connection entry: {entry!r}"})

    for lay in referenced_layers:
        w = wid_from_layer(lay)
        if w:
            referenced_wids.add(w)
    for wd in windings.values():
        if wd.get("terminal_a") in referenced_terminals or wd.get("terminal_b") in referenced_terminals:
            referenced_wids.add(wd["id"])

    # ---- 3. classify explicit-wired windings -------------------------------
    for wid, wd in windings.items():
        w_layers = [ly for ly in layers_raw if ly["winding_id"] == wid]
        explicit = bool(
            wd.get("configured_connection") == "custom"
            or any(ly.get("_had_explicit_net") for ly in w_layers)
            or wid in referenced_wids
            or any(ly["name"] in referenced_layers for ly in w_layers)
        )
        wd["explicit_wired"] = explicit
        wd["layer_names"] = [ly["name"] for ly in sorted(w_layers, key=lambda x: x["order"])]

    # ---- 4. auto-wire non-explicit windings --------------------------------
    def auto_wire_path(
        wid: str, w_layers: list[dict[str, Any]], start_name: str, end_name: str,
        mode: str, joint_prefix: str, attach_terminal_tokens: bool = True,
    ) -> None:
        """Wire a list of layers in series or parallel between two named nets."""
        if not w_layers:
            return
        start_tok = add_named(start_name, "terminal")
        end_tok = add_named(end_name, "terminal")
        ordered = sorted(w_layers, key=lambda x: x["order"])
        if mode == "series":
            n = len(ordered)
            joint_toks: list[str] = []
            for k in range(1, n):
                jname = f"{joint_prefix}_J{k}"
                joint_toks.append(add_named(jname, "joint"))
            for k, ly in enumerate(ordered):
                s_tok = start_tok if k == 0 else joint_toks[k - 1]
                e_tok = end_tok if k == n - 1 else joint_toks[k]
                dsu.union(add_ep(ly["name"], "start"), s_tok)
                dsu.union(add_ep(ly["name"], "end"), e_tok)
            for k in range(n - 1):
                a, b = ordered[k]["name"], ordered[k + 1]["name"]
                tok_a, tok_b = add_ep(a, "end"), add_ep(b, "start")
                add_plan("series_link", [a, b], f"{a}.end", f"{b}.start", tok_a, tok_b, wid,
                         covered=[(a, "end"), (b, "start")])
        else:  # parallel
            for ly in ordered:
                dsu.union(add_ep(ly["name"], "start"), start_tok)
                dsu.union(add_ep(ly["name"], "end"), end_tok)
            if len(ordered) >= 2:
                names = [ly["name"] for ly in ordered]
                add_plan("parallel_tap", names, f"{names[0]}.start", f"{names[1]}.start",
                         add_ep(names[0], "start"), add_ep(names[1], "start"), wid,
                         covered=[(nm, "start") for nm in names])
                add_plan("parallel_tap", names, f"{names[0]}.end", f"{names[1]}.end",
                         add_ep(names[0], "end"), add_ep(names[1], "end"), wid,
                         covered=[(nm, "end") for nm in names])

    # resolve CT target
    ct_target_wid = None
    ct_requested = bool(ct_request.get("requested"))
    ct_invalid_reason = ct_request.get("invalid_reason")
    if ct_requested:
        target = ct_request.get("target") or "S"
        target_code = _norm_side_code(target)
        if target_code is None and isinstance(target, str):
            if target in windings:
                ct_target_wid = target
            else:
                for wid, wd in windings.items():
                    if target == wd.get("symbol") or target == wd.get("id"):
                        ct_target_wid = wid
                        break
        if ct_target_wid is None:
            if target_code == "P" or target_code not in ("S", None):
                ct_target_wid = next((wid for wid, wd in windings.items() if wd["side_code"] == target_code), None)
            elif target_code == "S":
                ct_target_wid = next((wid for wid, wd in windings.items() if wd["side_code"] == "S"), None)
        if ct_target_wid is None and target_code == "S":
            ct_target_wid = next((wid for wid, wd in windings.items() if wd["side_code"] == "S"), None)
        if ct_target_wid is None:
            ct_invalid_reason = ct_invalid_reason or "no secondary winding available for center tap"
        elif windings[ct_target_wid]["side_code"] != "S":
            ct_invalid_reason = ct_invalid_reason or "center tap is only supported on a secondary winding"
        elif "half_windings" in ct_request:
            ct_invalid_reason = ct_invalid_reason or "explicit half_windings are not supported; use explicit layer nets/connections"
        if ct_target_wid in windings:
            windings[ct_target_wid]["center_tap_requested"] = True

    # assign terminals & center tap metadata before wiring
    for wid, wd in windings.items():
        if not wd.get("terminal_a"):
            wd["terminal_a"] = f"{wid}_A"
        if not wd.get("terminal_b"):
            wd["terminal_b"] = f"{wid}_B"
        if "center_tap" not in wd:
            wd["center_tap"] = None
        # register terminal tokens always so dangling terminals are visible
        add_named(wd["terminal_a"], "terminal")
        add_named(wd["terminal_b"], "terminal")

    for wid, wd in windings.items():
        w_layers = [ly for ly in layers_raw if ly["winding_id"] == wid]
        if wd.get("explicit_wired"):
            # endpoints without explicit nets become isolated named pads
            for ly in w_layers:
                if not ly.get("start_net_input"):
                    dsu.union(f"EP:{ly['name']}:start", add_nc(ly["name"], "start"))
                if not ly.get("end_net_input"):
                    dsu.union(f"EP:{ly['name']}:end", add_nc(ly["name"], "end"))
            if ct_requested and wid == ct_target_wid and not ct_invalid_reason:
                ct_net = ct_request.get("net") or wd.get("center_net") or f"{wid}_CT"
                add_named(ct_net, "terminal")
                wd["center_tap"] = {
                    "enabled": True, "mode": "explicit", "net": ct_net,
                    "half_a_layers": None, "half_b_layers": None,
                }
                wd["connection"] = "center-tap"
            continue

        mode = wd.get("configured_connection") or _DEFAULT_CONNECTIONS.get(wd["side_code"], "series")
        if mode not in ("series", "parallel"):
            mode = "series"
            wd["connection"] = "series"
        else:
            wd["connection"] = mode

        if ct_requested and wid == ct_target_wid and not ct_invalid_reason:
            n = len(w_layers)
            if n < 2 or n % 2 != 0:
                ct_invalid_reason = (
                    f"center tap requires an even number of secondary layers >= 2 (got {n}); "
                    "cannot split into two symmetric halves"
                )
                wd["center_tap"] = None
                # fall back to ordinary wiring so the rest of the design is inspectable
                if mode == "series":
                    auto_wire_path(wid, w_layers, wd["terminal_a"], wd["terminal_b"], "series", wid)
                else:
                    auto_wire_path(wid, w_layers, wd["terminal_a"], wd["terminal_b"], "parallel", wid)
                continue
            ordered = sorted(w_layers, key=lambda x: x["order"])
            half_n = n // 2
            half_a = ordered[:half_n]
            half_b = ordered[half_n:]
            ct_net = ct_request.get("net") or wd.get("center_net") or f"{wid}_CT"
            ct_tok = add_named(ct_net, "terminal")
            term_a_tok = add_named(wd["terminal_a"], "terminal")
            term_b_tok = add_named(wd["terminal_b"], "terminal")
            # half A: terminal_a -> CT ; half B: CT -> terminal_b
            auto_wire_path(wid, half_a, wd["terminal_a"], ct_net, mode, f"{wid}_A")
            auto_wire_path(wid, half_b, ct_net, wd["terminal_b"], mode, f"{wid}_B")
            # center-tap via between last layer of half A and first layer of half B
            a_last = sorted(half_a, key=lambda x: x["order"])[-1]["name"]
            b_first = sorted(half_b, key=lambda x: x["order"])[0]["name"]
            a_tok, b_tok = add_ep(a_last, "end"), add_ep(b_first, "start")
            add_plan("center_tap", [a_last, b_first], f"{a_last}.end", f"{b_first}.start",
                     a_tok, b_tok, wid, covered=[(a_last, "end"), (b_first, "start")],
                     raw_nets=(ct_net, ct_net))
            wd["center_tap"] = {
                "enabled": True, "mode": mode, "net": ct_net,
                "half_a_layers": [ly["name"] for ly in half_a],
                "half_b_layers": [ly["name"] for ly in half_b],
                "auto_split": True,
            }
            wd["connection"] = "center-tap"
            assumptions.append(
                f"Center tap on secondary winding '{wid}': layers split automatically into two symmetric halves "
                f"{[ly['name'] for ly in half_a]} (S_A->CT) and {[ly['name'] for ly in half_b]} (CT->S_B); "
                "each half follows the declared connection mode and only one half conducts on each half-cycle."
            )
            assumption_codes.append("CENTER_TAP_AUTO_SPLIT")
            continue

        if mode == "series":
            auto_wire_path(wid, w_layers, wd["terminal_a"], wd["terminal_b"], "series", wid)
        else:
            auto_wire_path(wid, w_layers, wd["terminal_a"], wd["terminal_b"], "parallel", wid)

    # For explicit-wired windings whose layers carry NO explicit net names, bind the
    # two free ends of a complete explicit connection graph to terminal_a/terminal_b.
    for wid, wd in windings.items():
        if not wd.get("explicit_wired"):
            continue
        w_layers = [ly for ly in layers_raw if ly["winding_id"] == wid]
        if not w_layers:
            continue
        if any(ly.get("start_net_input") or ly.get("end_net_input") for ly in w_layers):
            continue
        if ct_requested and wid == ct_target_wid:
            continue
        # map root -> list of (layer, end) for this winding's endpoints
        ep_by_root: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for ly in w_layers:
            for en in ("start", "end"):
                tok = f"EP:{ly['name']}:{en}"
                ep_by_root[dsu.find(tok)].append((ly["name"], en))
        named_roots: set[str] = set()
        for tok in dsu.parent:
            if tok.startswith("N:"):
                named_roots.add(dsu.find(tok))
        if any(root in named_roots for root in ep_by_root):
            continue  # some endpoints already carry named nets; do not infer terminal binding
        # build component graph (nodes = endpoint components, edges = layers)
        comp_adj: dict[str, set[str]] = {root: set() for root in ep_by_root}
        degree: dict[str, int] = defaultdict(int)
        bad_graph = False
        for ly in w_layers:
            ra = dsu.find(f"EP:{ly['name']}:start")
            rb = dsu.find(f"EP:{ly['name']}:end")
            if ra == rb:
                bad_graph = True
                break
            comp_adj.setdefault(ra, set()).add(rb)
            comp_adj.setdefault(rb, set()).add(ra)
            degree[ra] += 1
            degree[rb] += 1
        if bad_graph or not comp_adj:
            continue
        # connectivity over component graph
        start_node = next(iter(comp_adj))
        seen_nodes = {start_node}
        q = deque([start_node])
        while q:
            u = q.popleft()
            for nb in comp_adj.get(u, ()):
                if nb not in seen_nodes:
                    seen_nodes.add(nb)
                    q.append(nb)
        if len(seen_nodes) != len(comp_adj):
            continue
        roots = list(ep_by_root.keys())
        free_roots: list[str] = []
        if len(roots) == 2:
            free_roots = roots
        else:
            leaves = [r for r in roots if degree.get(r, 0) == 1]
            if len(leaves) == 2 and all(degree.get(r, 0) >= 2 for r in roots if r not in leaves):
                free_roots = leaves
        if len(free_roots) == 2:
            # order: component containing the start endpoint of the lowest-order layer is terminal A
            first_layer = sorted(w_layers, key=lambda x: x["order"])[0]
            first_tok = f"EP:{first_layer['name']}:start"
            root_a = dsu.find(first_tok) if dsu.find(first_tok) in free_roots else free_roots[0]
            root_b = free_roots[0] if free_roots[1] == root_a else free_roots[1]
            if root_a == root_b:
                continue
            tok_a = add_named(wd["terminal_a"], "terminal")
            tok_b = add_named(wd["terminal_b"], "terminal")
            for ly_name, en in ep_by_root[root_a]:
                dsu.union(f"EP:{ly_name}:{en}", tok_a)
            for ly_name, en in ep_by_root[root_b]:
                dsu.union(f"EP:{ly_name}:{en}", tok_b)
            assumptions.append(
                f"Winding '{wid}': explicit connection graph without layer net names has exactly two free ends; "
                f"they were bound to terminal_a / terminal_b ({wd['terminal_a']} / {wd['terminal_b']})."
            )
            assumption_codes.append("EXPLICIT_TERMINALS_BOUND")

    if ct_requested and not ct_invalid_reason and ct_target_wid is None:
        ct_invalid_reason = "no secondary winding available for center tap"
    ct_request["target_wid"] = ct_target_wid
    ct_request["invalid_reason"] = ct_invalid_reason
    ct_request["enabled_wid"] = ct_target_wid if (ct_requested and not ct_invalid_reason) else None

    # ---- 5. resolve canonical net names ------------------------------------
    comp_tokens: dict[str, list[str]] = defaultdict(list)
    for tok in list(dsu.parent.keys()):
        root = dsu.find(tok)
        comp_tokens[root].append(tok)

    # deterministic ordering key for tokens: position in dsu.order
    canonical_by_root: dict[str, str] = {}
    aliases_by_root: dict[str, list[str]] = {}
    for root, toks in comp_tokens.items():
        named = [t for t in toks if t.startswith("N:")]
        nc = [t for t in toks if t.startswith("NC:")]
        def sort_key(t: str) -> tuple[int, int]:
            if t.startswith("N:"):
                nm = t[2:]
                if nm in terminal_names:
                    pr = 0
                elif nm in explicit_net_names:
                    pr = 1
                elif nm in joint_names:
                    pr = 2
                else:
                    pr = 3
            elif t.startswith("NC:"):
                pr = 4
            else:
                pr = 9
            return (pr, dsu.order.get(t, 0))
        if named:
            ordered_toks = sorted(named, key=sort_key)
            base_name = ordered_toks[0][2:]
            aliases = [t[2:] for t in ordered_toks]
        elif nc:
            ordered_toks = sorted(nc, key=sort_key)
            # canonical name from first NC token: NC:layer:end -> layer.end
            parts = ordered_toks[0].split(":", 2)
            base_name = f"{parts[1]}.{parts[2]}" if len(parts) == 3 else ordered_toks[0]
            aliases = []
            for t in ordered_toks:
                pr = t.split(":", 2)
                if len(pr) == 3:
                    aliases.append(f"{pr[1]}.{pr[2]}")
        else:
            base_name = f"ROOT_{root}"
            aliases = [base_name]
        canonical_by_root[root] = f"{net_prefix}{base_name}"
        aliases_by_root[root] = [f"{net_prefix}{a}" for a in aliases]

    def canon_of(token: str) -> str:
        return canonical_by_root[dsu.find(token)]

    net_aliases: dict[str, list[str]] = {}
    for root, aliases in aliases_by_root.items():
        if len(aliases) > 1:
            net_aliases[canonical_by_root[root]] = aliases

    # keep winding terminal/center-tap metadata consistent with the resolved
    # (possibly group-prefixed) canonical net names
    for wid, wd in windings.items():
        for key in ("terminal_a", "terminal_b"):
            val = wd.get(key)
            if isinstance(val, str) and f"N:{val}" in dsu.parent:
                wd[key] = canon_of(f"N:{val}")
        ct = wd.get("center_tap")
        if isinstance(ct, dict) and isinstance(ct.get("net"), str) and f"N:{ct['net']}" in dsu.parent:
            ct["net"] = canon_of(f"N:{ct['net']}")

    # ---- 6. finalize layer nets --------------------------------------------
    for ly in layers_raw:
        ly["start_net"] = canon_of(f"EP:{ly['name']}:start")
        ly["end_net"] = canon_of(f"EP:{ly['name']}:end")
        ly.pop("_had_explicit_net", None)

    # ---- 7. resolve planned connections ------------------------------------
    connections: list[dict[str, Any]] = []
    used_pad_tokens: set[tuple[str, str]] = set()
    cid = 0

    def layer_of_pad(pad: str | None) -> str | None:
        if pad and "." in pad:
            lay = pad.rsplit(".", 1)[0]
            if lay in layer_names:
                return lay
        return None

    for plan in planned:
        cid += 1
        w = plan.get("winding_id") or wid_from_layer(layer_of_pad(plan.get("pad_from"))) or wid_from_layer(layer_of_pad(plan.get("pad_to")))
        vtype, explicit_vtype = _via_type_for_layers(plan["layers"], layer_by_name, len(layers_raw), plan.get("explicit_type"))
        net_from = canon_of(plan["token_from"]) if plan.get("token_from") else (plan["raw_nets"][0] or "")
        net_to = canon_of(plan["token_to"]) if plan.get("token_to") else (plan["raw_nets"][1] or "")
        for lay_name, en in plan.get("covered", []):
            used_pad_tokens.add((lay_name, en))
        connections.append({
            "id": f"C{cid}",
            "kind": plan["kind"],
            "type": vtype,
            "explicit_type": explicit_vtype,
            "net_from": net_from,
            "net_to": net_to,
            "raw_net_from": plan["raw_nets"][0] if plan["raw_nets"][0] is not None else None,
            "raw_net_to": plan["raw_nets"][1] if plan["raw_nets"][1] is not None else None,
            "pad_from": plan.get("pad_from"),
            "pad_to": plan.get("pad_to"),
            "layers": plan["layers"],
            "winding_id": w,
            "group": None,  # filled by caller
        })

    # generate net_join entries for shared net endpoints not already covered
    net_endpoints: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for ly in sorted(layers_raw, key=lambda x: x["order"]):
        net_endpoints[ly["start_net"]].append((ly["name"], "start"))
        net_endpoints[ly["end_net"]].append((ly["name"], "end"))
    ct_nets = {wd["center_tap"]["net"] for wd in windings.values()
               if isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("net")}
    ct_nets_full = {f"{net_prefix}{n}" for n in ct_nets} | ct_nets
    for net, endpoints in net_endpoints.items():
        if len(endpoints) < 2:
            continue
        uncovered = [(lay, en) for lay, en in endpoints if (lay, en) not in used_pad_tokens]
        if not uncovered:
            continue
        cid += 1
        names = [lay for lay, _ in endpoints]
        wids = {layer_by_name[lay]["winding_id"] for lay, _ in endpoints}
        ends = {en for _, en in endpoints}
        kind = "net_join"
        if net in ct_nets_full:
            kind = "center_tap"
        elif len(wids) == 1 and len(ends) == 1:
            kind = "parallel_tap"
        elif len(wids) == 1 and ends == {"start", "end"}:
            kind = "series_link"
        vtype, explicit_vtype = _via_type_for_layers(names, layer_by_name, len(layers_raw), None)
        first = endpoints[0]
        second = endpoints[1]
        connections.append({
            "id": f"C{cid}",
            "kind": kind,
            "type": vtype,
            "explicit_type": explicit_vtype,
            "net_from": net,
            "net_to": net,
            "raw_net_from": None,
            "raw_net_to": None,
            "pad_from": f"{first[0]}.{first[1]}",
            "pad_to": f"{second[0]}.{second[1]}",
            "layers": list(dict.fromkeys(names)),
            "winding_id": next(iter(wids)) if len(wids) == 1 else None,
            "group": None,
        })
        for lay, en in endpoints:
            used_pad_tokens.add((lay, en))

    return {
        "layers": layers_raw,
        "connections": connections,
        "net_aliases": net_aliases,
        "ct_invalid_reason": ct_invalid_reason,
        "ct_request": ct_request,
        "terminal_names": terminal_names,
        "explicit_net_names": explicit_net_names,
        "joint_names": joint_names,
    }


# ---------------------------------------------------------------------------
# Layer finalization
# ---------------------------------------------------------------------------


def _finalize_layer_fields(
    layers_raw: list[dict[str, Any]],
    windings: dict[str, dict[str, Any]],
    input_issues: list[dict[str, str]],
    assumptions: list[str],
    assumption_codes: list[str],
) -> None:
    n = len(layers_raw)
    default_turns_used = False
    for ly in layers_raw:
        wd = windings[ly["winding_id"]]
        turns_raw = ly.get("turns_raw")
        turns_given = bool(ly.get("turns_given"))
        if turns_raw is None:
            default = wd.get("turns_per_layer_expected")
            if default is None:
                default = 1.0
                if not turns_given:
                    default_turns_used = True
            turns_value = float(default)
            turns_given = False
        else:
            if isinstance(turns_raw, bool) or not isinstance(turns_raw, (int, float)) or not math.isfinite(float(turns_raw)):
                input_issues.append({
                    "code": "INVALID_TURNS",
                    "detail": f"layer {ly['name']}: turns must be a positive finite number, got {turns_raw!r}",
                })
                turns_value = 1.0
                turns_calc = 0.0
                valid = False
            else:
                turns_value = float(turns_raw)
                if turns_value <= 0:
                    input_issues.append({
                        "code": "INVALID_TURNS",
                        "detail": f"layer {ly['name']}: turns must be > 0, got {turns_raw!r}",
                    })
                    turns_calc = turns_value
                    valid = False
                else:
                    turns_calc = turns_value
                    valid = True
        if turns_raw is None:
            turns_calc = turns_value
            valid = turns_value > 0
            if not valid:
                input_issues.append({"code": "INVALID_TURNS", "detail": f"layer {ly['name']}: invalid default turns {turns_value!r}"})
        is_frac = valid and abs(turns_calc - round(turns_calc)) > 1e-9
        frac_req = bool(ly.get("fractional_requested"))
        if is_frac and not frac_req:
            input_issues.append({
                "code": "FRACTIONAL_TURNS_UNFLAGGED",
                "detail": (
                    f"layer {ly['name']}: fractional turns {turns_calc} require explicit fractional=True "
                    "(and are UNVERIFIED assumptions)"
                ),
            })
        ly["turns"] = turns_value if turns_raw is None or isinstance(turns_raw, (int, float)) and not isinstance(turns_raw, bool) else turns_raw
        ly["turns_calc"] = turns_calc
        ly["turns_valid"] = valid
        ly["fractional"] = bool(is_frac)
        ly["fractional_requested"] = frac_req
        ly["turns_given"] = turns_given
        ly["polarity"] = int(ly.get("polarity", 1))
        ly["polarity_valid"] = not bool(ly.get("polarity_invalid"))
        if ly.get("polarity_invalid"):
            input_issues.append({"code": "INVALID_POLARITY", "detail": f"layer {ly['name']}: {ly.get('polarity_invalid_detail')}"})
        if ly.get("polarity_conflict"):
            input_issues.append({"code": "POLARITY_CONFLICT", "detail": f"layer {ly['name']}: {ly.get('polarity_invalid_detail')}"})
        if ly.get("direction_invalid"):
            input_issues.append({"code": "INVALID_DIRECTION", "detail": f"layer {ly['name']}: invalid current_direction"})
        order = ly["order"]
        ly["z_role"] = "top" if order == 1 else ("bottom" if order == n else "inner")
        ly["side_name"] = _side_name(ly["side_code"])
        if ly["side_code"] not in _SIDE_NAMES:
            input_issues.append({"code": "INVALID_SIDE", "detail": f"layer {ly['name']}: invalid side {ly['side_code']!r}"})
    if default_turns_used:
        assumptions.append(
            "Layers without an explicit 'turns' value default to 1 turn/layer (or the winding's declared "
            "turns_per_layer); this is a design assumption, not derived from the layer sequence."
        )
        assumption_codes.append("DEFAULT_TURNS")


# ---------------------------------------------------------------------------
# Topology analysis
# ---------------------------------------------------------------------------


def _build_edges(layers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for ly in layers:
        turns = float(ly.get("turns_calc", 0.0)) if _is_number(ly.get("turns_calc")) else 0.0
        pol = int(ly.get("polarity", 1)) if ly.get("polarity") in (-1, 1) else 1
        out.append({
            "name": ly["name"], "u": ly.get("start_net"), "v": ly.get("end_net"),
            "turns": turns, "polarity": pol, "signed_turns": turns * pol,
            "winding_id": ly.get("winding_id"), "order": ly.get("order", 0),
        })
    return out


def _bfs_path(edges: list[dict[str, Any]], start: Any, end: Any) -> dict[str, Any]:
    if start == end:
        return {"found": True, "path": [], "signed_turns": 0.0, "zero_length": True}
    adj: dict[Any, list[tuple[Any, dict[str, Any], int]]] = defaultdict(list)
    for e in edges:
        if e["u"] == e["v"]:
            continue
        adj[e["u"]].append((e["v"], e, 1))
        adj[e["v"]].append((e["u"], e, -1))
    prev: dict[Any, tuple[Any, dict[str, Any], int]] = {}
    seen = {start}
    q = deque([start])
    while q:
        u = q.popleft()
        if u == end:
            break
        for nb, e, sgn in adj.get(u, []):
            if nb in seen:
                continue
            seen.add(nb)
            prev[nb] = (u, e, sgn)
            q.append(nb)
    if end not in seen:
        return {"found": False, "path": [], "signed_turns": None}
    path = []
    cur = end
    while cur != start:
        p, e, sgn = prev[cur]
        path.append((e, sgn))
        cur = p
    path.reverse()
    signed = sum(sgn * e["signed_turns"] for e, sgn in path)
    return {"found": True, "path": path, "signed_turns": signed}


def _reachable_nets(edges: list[dict[str, Any]], start: Any) -> set[Any]:
    adj: dict[Any, list[Any]] = defaultdict(list)
    for e in edges:
        if e["u"] == e["v"]:
            adj[e["u"]].append(e["u"])
        else:
            adj[e["u"]].append(e["v"])
            adj[e["v"]].append(e["u"])
    seen = {start}
    q = deque([start])
    while q:
        u = q.popleft()
        for nb in adj.get(u, []):
            if nb not in seen:
                seen.add(nb)
                q.append(nb)
    return seen


def _bfs_distances(edges: list[dict[str, Any]], start: Any, skip_name: str | None = None) -> dict[Any, int]:
    adj: dict[Any, list[Any]] = defaultdict(list)
    for e in edges:
        if e["name"] == skip_name or e["u"] == e["v"]:
            continue
        adj[e["u"]].append(e["v"])
        adj[e["v"]].append(e["u"])
    dist = {start: 0}
    q = deque([start])
    while q:
        u = q.popleft()
        for nb in adj.get(u, []):
            if nb not in dist:
                dist[nb] = dist[u] + 1
                q.append(nb)
    return dist


def _direction_for_layer(
    edges: list[dict[str, Any]], layer_name: str, start: Any, end: Any,
    path_sign: int | None,
) -> int:
    e = next((x for x in edges if x["name"] == layer_name), None)
    if e is None:
        return 1
    if start == end:
        return 1
    dist_a = _bfs_distances(edges, start, skip_name=layer_name)
    dist_b = _bfs_distances(edges, end, skip_name=layer_name)
    inf = 10 ** 9
    fwd = dist_a.get(e["u"], inf) + 1 + dist_b.get(e["v"], inf)
    rev = dist_a.get(e["v"], inf) + 1 + dist_b.get(e["u"], inf)
    if fwd < rev and fwd < inf:
        return 1
    if rev < fwd and rev < inf:
        return -1
    if path_sign is not None:
        return path_sign
    # direct layer between start and end
    if e["u"] == start and e["v"] == end:
        return 1
    if e["v"] == start and e["u"] == end:
        return -1
    return 1


def _tree_path_edges(
    u: Any, v: Any, parent_node: Mapping[Any, Any],
    parent_edge: Mapping[Any, tuple[dict[str, Any], int]],
) -> list[str]:
    if u == v:
        return []
    anc_u: list[Any] = []
    cur = u
    seen = set()
    while cur in parent_node and cur not in seen:
        seen.add(cur)
        anc_u.append(cur)
        cur = parent_node[cur]
    anc_u.append(cur)
    anc_set = set(anc_u)
    cur_v = v
    seen_v = set()
    while cur_v not in anc_set and cur_v in parent_node and cur_v not in seen_v:
        seen_v.add(cur_v)
        cur_v = parent_node[cur_v]
    lca = cur_v if cur_v in anc_set else None
    if lca is None:
        return []
    names: list[str] = []
    cur = u
    while cur != lca and cur in parent_edge:
        e, _sgn = parent_edge[cur]
        names.append(e["name"])
        cur = parent_node[cur]
    cur = v
    while cur != lca and cur in parent_edge:
        e, _sgn = parent_edge[cur]
        names.append(e["name"])
        cur = parent_node[cur]
    return names


def _analyze_topology(layers: list[dict[str, Any]], windings: dict[str, dict[str, Any]]) -> dict[str, Any]:
    edges = _build_edges(layers)
    layer_by_name = {ly["name"]: ly for ly in layers}
    edges_by_w: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in edges:
        edges_by_w[e["winding_id"]].append(e)

    topo: dict[str, Any] = {"winding_info": {}, "loops": [], "cross_shorts": [], "parallel_findings": [],
                            "terminal_shorts": [], "derived_directions": {}}
    tol_abs = 1e-9
    for wid, wd in windings.items():
        # reset topology-derived fields
        wd["connected"] = False
        wd["effective_turns"] = None
        wd["path_signed_turns"] = None
        wd["floating_layers"] = []
        wd["open_reasons"] = []
        w_edges = sorted(edges_by_w.get(wid, []), key=lambda x: x["order"])
        info: dict[str, Any] = {"winding_id": wid, "connection": wd.get("connection"), "layers": [e["name"] for e in w_edges]}
        term_a, term_b = wd.get("terminal_a"), wd.get("terminal_b")
        ct = wd.get("center_tap")
        is_ct = bool(isinstance(ct, dict) and ct.get("enabled"))
        if is_ct:
            ct_net = ct.get("net")
            half_a_names = ct.get("half_a_layers")
            half_b_names = ct.get("half_b_layers")
            all_names = [e["name"] for e in w_edges]
            if half_a_names is None and half_b_names is None:
                # explicit centre tap: derive halves from paths
                full_edges = w_edges
                path_a = _bfs_path(full_edges, term_a, ct_net)
                path_b = _bfs_path(full_edges, ct_net, term_b)
                if path_a["found"] and path_b["found"]:
                    ha_names = [e["name"] for e, _ in path_a["path"]]
                    hb_names = [e["name"] for e, _ in path_b["path"]]
                    assigned = set(ha_names) | set(hb_names)
                    leftovers = [n for n in all_names if n not in assigned]
                    for n in leftovers:
                        e = next(x for x in w_edges if x["name"] == n)
                        # parallel duplicate of a path edge?
                        placed = False
                        for target_list, path in ((ha_names, path_a["path"]), (hb_names, path_b["path"])):
                            for pe, _ in path:
                                if {e["u"], e["v"]} == {pe["u"], pe["v"]}:
                                    target_list.append(n)
                                    placed = True
                                    break
                            if placed:
                                break
                        if not placed:
                            info["ct_unassigned_layers"] = info.get("ct_unassigned_layers", []) + [n]
                    half_a_names = ha_names
                    half_b_names = hb_names
                else:
                    half_a_names = []
                    half_b_names = []
            def half_analysis(names: list[str] | None, s_net: Any, e_net: Any) -> dict[str, Any]:
                names = list(names or [])
                h_edges = [e for e in w_edges if e["name"] in names]
                path = _bfs_path(h_edges, s_net, e_net) if h_edges else {"found": False, "path": [], "signed_turns": None}
                reach = _reachable_nets(h_edges, s_net) if h_edges else {s_net}
                floating = []
                for e in h_edges:
                    if e["u"] not in reach or e["v"] not in reach:
                        floating.append(e["name"])
                attached_start = any(e["u"] == s_net or e["v"] == s_net for e in h_edges)
                attached_end = any(e["u"] == e_net or e["v"] == e_net for e in h_edges)
                return {
                    "layers": names, "start_net": s_net, "end_net": e_net,
                    "path": path, "connected": bool(path["found"] and not floating and attached_start and attached_end),
                    "signed_turns": path.get("signed_turns"),
                    "effective_turns": abs(path["signed_turns"]) if path["found"] and path.get("signed_turns") is not None else None,
                    "floating_layers": floating,
                    "start_attached": attached_start, "end_attached": attached_end,
                    "edge_list": h_edges,
                }
            ha = half_analysis(half_a_names, term_a, ct_net)
            hb = half_analysis(half_b_names, ct_net, term_b)
            info["half_a"] = {k: v for k, v in ha.items() if k != "edge_list"}
            info["half_b"] = {k: v for k, v in hb.items() if k != "edge_list"}
            info["center_net"] = ct_net
            info["ct_unassigned_layers"] = info.get("ct_unassigned_layers", [])
            if half_a_names is not None:
                ct["half_a_layers"] = list(half_a_names)
            if half_b_names is not None:
                ct["half_b_layers"] = list(half_b_names)
            # derived directions per half
            for half_names, half, h_edges in ((half_a_names, ha, ha["edge_list"]), (half_b_names, hb, hb["edge_list"])):
                path_sign_by_name = {e["name"]: sgn for e, sgn in half["path"].get("path", [])}
                for nm in (half_names or []):
                    d = _direction_for_layer(h_edges, nm, half["start_net"], half["end_net"], path_sign_by_name.get(nm))
                    topo["derived_directions"][nm] = d
            connected = bool(ha["connected"] and hb["connected"] and not info["ct_unassigned_layers"])
            eff = None
            if ha["effective_turns"] is not None and hb["effective_turns"] is not None:
                eff = ha["effective_turns"] + hb["effective_turns"]
            wd["connected"] = connected
            wd["effective_turns"] = eff
            wd["path_signed_turns"] = (
                (ha["signed_turns"] + hb["signed_turns"])
                if ha["signed_turns"] is not None and hb["signed_turns"] is not None else None
            )
            wd["floating_layers"] = sorted(set(ha["floating_layers"] + hb["floating_layers"]))
            if not ha["connected"] or not hb["connected"] or info["ct_unassigned_layers"]:
                wd["open_reasons"].append("center-tap half path missing or layer floating")
            ct["half_a_turns"] = ha["effective_turns"]
            ct["half_b_turns"] = hb["effective_turns"]
            ct["total_turns"] = eff
            ct["half_a_path_signed_turns"] = ha["signed_turns"]
            ct["half_b_path_signed_turns"] = hb["signed_turns"]
            info["effective_turns"] = eff
        else:
            path = _bfs_path(w_edges, term_a, term_b)
            reach = _reachable_nets(w_edges, term_a) if w_edges else {term_a}
            floating = []
            for e in w_edges:
                if e["u"] != e["v"] and (e["u"] not in reach or e["v"] not in reach):
                    floating.append(e["name"])
                elif e["u"] == e["v"] and e["u"] not in reach:
                    floating.append(e["name"])
            attached_a = any(e["u"] == term_a or e["v"] == term_a for e in w_edges)
            attached_b = any(e["u"] == term_b or e["v"] == term_b for e in w_edges)
            reasons = []
            if not w_edges:
                reasons.append("winding has no layers")
            if not path["found"]:
                reasons.append("no conductive terminal_a -> terminal_b path")
            if floating:
                reasons.append(f"floating layer endpoints: {sorted(set(floating))}")
            if not attached_a:
                reasons.append("terminal_a not attached to any layer")
            if not attached_b:
                reasons.append("terminal_b not attached to any layer")
            connected = bool(path["found"] and not floating and attached_a and attached_b)
            path_sign_by_name = {e["name"]: sgn for e, sgn in path.get("path", [])}
            for e in w_edges:
                d = _direction_for_layer(w_edges, e["name"], term_a, term_b, path_sign_by_name.get(e["name"]))
                topo["derived_directions"][e["name"]] = d
            wd["connected"] = connected
            wd["effective_turns"] = abs(path["signed_turns"]) if path["found"] and path["signed_turns"] is not None else None
            wd["path_signed_turns"] = path.get("signed_turns")
            wd["floating_layers"] = sorted(set(floating))
            wd["open_reasons"] = reasons
            info.update({
                "path": path, "floating_layers": sorted(set(floating)),
                "attached_a": attached_a, "attached_b": attached_b,
                "connected": connected, "effective_turns": wd["effective_turns"],
                "path_signed_turns": wd["path_signed_turns"],
            })
        topo["winding_info"][wid] = info

    # ---- cycle / shorted-loop detection ------------------------------------
    adj: dict[Any, list[tuple[Any, dict[str, Any], int]]] = defaultdict(list)
    for e in edges:
        if e["u"] == e["v"]:
            topo["loops"].append({
                "kind": "self_loop", "layers": [e["name"]], "residual_turns": e["signed_turns"],
                "net": e["u"], "winding_id": e["winding_id"],
            })
            continue
        adj[e["u"]].append((e["v"], e, 1))
        adj[e["v"]].append((e["u"], e, -1))
    visited: set[Any] = set()
    pot: dict[Any, float] = {}
    parent_node: dict[Any, Any] = {}
    parent_edge: dict[Any, tuple[dict[str, Any], int]] = {}
    tree_edges: set[str] = set()
    all_nets = set()
    for e in edges:
        all_nets.add(e["u"])
        all_nets.add(e["v"])
    for root in sorted(all_nets, key=lambda x: str(x)):
        if root in visited:
            continue
        visited.add(root)
        pot[root] = 0.0
        stack = [root]
        while stack:
            u = stack.pop()
            for nb, e, sgn in adj.get(u, []):
                if nb not in visited:
                    visited.add(nb)
                    pot[nb] = pot[u] + sgn * e["signed_turns"]
                    parent_node[nb] = u
                    parent_edge[nb] = (e, sgn)
                    tree_edges.add(e["name"])
                    stack.append(nb)
    seen_loop_keys: set[frozenset[str]] = set()
    for e in edges:
        if e["u"] == e["v"] or e["name"] in tree_edges:
            continue
        residual = pot.get(e["u"], 0.0) + e["signed_turns"] - pot.get(e["v"], 0.0)
        scale = max(1.0, abs(e["signed_turns"]))
        if abs(residual) > max(tol_abs, 1e-7 * scale):
            tree_names = _tree_path_edges(e["u"], e["v"], parent_node, parent_edge)
            names = list(dict.fromkeys([e["name"]] + tree_names))
            key = frozenset(names)
            if key in seen_loop_keys:
                continue
            seen_loop_keys.add(key)
            topo["loops"].append({
                "kind": "closed_loop", "layers": names, "residual_turns": residual,
                "net": e["u"], "winding_id": e["winding_id"],
            })
    # terminal shorts
    for wid, wd in windings.items():
        names = [("terminal_a", wd.get("terminal_a")), ("terminal_b", wd.get("terminal_b"))]
        ct = wd.get("center_tap")
        if isinstance(ct, dict) and ct.get("enabled"):
            names.append(("center_tap", ct.get("net")))
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                if names[i][1] is not None and names[i][1] == names[j][1]:
                    topo["terminal_shorts"].append({
                        "winding_id": wid, "nets": [names[i][0], names[j][0]],
                        "net": names[i][1],
                    })

    # ---- cross-winding shorts ----------------------------------------------
    net_endpoints: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for e in edges:
        ly = layer_by_name[e["name"]]
        net_endpoints[e["u"]].append({"winding_id": e["winding_id"], "side_code": ly["side_code"], "layer": e["name"], "end": "start"})
        net_endpoints[e["v"]].append({"winding_id": e["winding_id"], "side_code": ly["side_code"], "layer": e["name"], "end": "end"})
    for net, eps in net_endpoints.items():
        wids = sorted({ep["winding_id"] for ep in eps})
        if len(wids) > 1:
            sides = {ep["side_code"] for ep in eps}
            code = "PRIMARY_SECONDARY_SHORT" if ("P" in sides and "S" in sides) else "CROSS_WINDING_SHORT"
            topo["cross_shorts"].append({
                "code": code, "net": net, "winding_ids": wids,
                "layers": sorted({ep["layer"] for ep in eps}), "sides": sorted(sides),
            })

    # ---- parallel branch imbalance -----------------------------------------
    # declared parallel windings
    for wid, wd in windings.items():
        is_ct = bool(isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled"))
        mode = wd.get("configured_connection") if not is_ct else (wd.get("center_tap") or {}).get("mode")
        w_layers = [ly for ly in layers if ly["winding_id"] == wid]
        if mode == "parallel" and len(w_layers) >= 2:
            if is_ct:
                # check each half separately
                half_groups = [
                    (wd["center_tap"].get("half_a_layers") or [], "half_a"),
                    (wd["center_tap"].get("half_b_layers") or [], "half_b"),
                ]
            else:
                half_groups = [([ly["name"] for ly in w_layers], "full")]
            for names, half_name in half_groups:
                group = [ly for ly in w_layers if ly["name"] in names]
                if len(group) < 2:
                    continue
                turns_vals = [float(ly.get("turns_calc", 0.0)) for ly in group]
                pols = [int(ly.get("polarity", 1)) for ly in group]
                if any(abs(t - turns_vals[0]) > 1e-9 for t in turns_vals[1:]):
                    topo["parallel_findings"].append({
                        "code": "PARALLEL_TURNS_MISMATCH", "winding_id": wid,
                        "layers": [ly["name"] for ly in group], "turns": turns_vals,
                        "detail": f"parallel layers of winding {wid} ({half_name}) have unequal turns {turns_vals}",
                    })
                if len(set(pols)) > 1:
                    topo["parallel_findings"].append({
                        "code": "PARALLEL_POLARITY_MISMATCH", "winding_id": wid,
                        "layers": [ly["name"] for ly in group], "polarities": pols,
                        "detail": f"parallel layers of winding {wid} ({half_name}) have mixed polarity {pols}",
                    })
    # graph-level direct parallel edges between same net pair (any winding)
    pair_groups: dict[tuple[str, str, str], list[tuple[dict[str, Any], int]]] = defaultdict(list)
    for e in edges:
        if e["u"] == e["v"]:
            continue
        key = (e["winding_id"],) + tuple(sorted([str(e["u"]), str(e["v"])]))
        sign = 1 if str(e["u"]) <= str(e["v"]) else -1
        pair_groups[key].append((e, sign))
    for key, items in pair_groups.items():
        if len(items) < 2:
            continue
        rel = [e["signed_turns"] * sgn for e, sgn in items]
        mags = [abs(x) for x in rel]
        names = [e["name"] for e, _ in items]
        if any(abs(m - mags[0]) > 1e-9 for m in mags[1:]):
            # avoid duplicating the declared-parallel finding
            already = any(f["code"] == "PARALLEL_TURNS_MISMATCH" and set(f["layers"]) == set(names)
                          for f in topo["parallel_findings"])
            if not already:
                topo["parallel_findings"].append({
                    "code": "PARALLEL_TURNS_MISMATCH", "winding_id": key[0], "layers": names,
                    "turns": [e["turns"] for e, _ in items],
                    "detail": f"parallel conductive paths between the same nets have unequal turns: {names} -> {rel}",
                })
        elif any((rel[0] > 0) != (x > 0) for x in rel[1:]) and any(abs(x) > 0 for x in rel):
            already = any(f["code"] == "PARALLEL_POLARITY_MISMATCH" and set(f["layers"]) == set(names)
                          for f in topo["parallel_findings"])
            if not already:
                topo["parallel_findings"].append({
                    "code": "PARALLEL_POLARITY_MISMATCH", "winding_id": key[0], "layers": names,
                    "detail": f"parallel conductive paths between the same nets have opposite polarity/orientation: {names} -> {rel}",
                })

    return topo


def _compute_layer_shares(
    layers: list[dict[str, Any]], windings: dict[str, dict[str, Any]], topo: dict[str, Any],
    parallel_unbalanced_wids: set[str],
) -> None:
    for wid, wd in windings.items():
        w_layers = [ly for ly in layers if ly["winding_id"] == wid]
        is_ct = bool(isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled"))
        mode = wd.get("configured_connection") if not is_ct else (wd.get("center_tap") or {}).get("mode")
        if mode == "custom" or (wd.get("explicit_wired") and mode not in ("series", "parallel")):
            mode = None
        eff = wd.get("effective_turns")
        if is_ct:
            half_map = {}
            ct = wd["center_tap"]
            for half_key in ("half_a_layers", "half_b_layers"):
                for nm in (ct.get(half_key) or []):
                    half_map[nm] = half_key
        for ly in w_layers:
            turns = float(ly.get("turns_calc", 0.0)) if _is_number(ly.get("turns_calc")) else 0.0
            if is_ct:
                half_key = half_map.get(ly["name"])
                half_layers = [n for n in (wd["center_tap"].get(half_key) or [])] if half_key else []
                n_parallel = max(1, len(half_layers))
                if mode == "parallel":
                    cur_share = 1.0 / n_parallel if n_parallel else None
                else:
                    cur_share = 1.0
                volt_share = (turns / eff) if eff and eff > 0 else None
                unbalanced = wid in parallel_unbalanced_wids and mode == "parallel"
                share_status = "UNVERIFIED_UNBALANCED" if unbalanced else ("EQUAL_SHARING" if mode == "parallel" else "SERIES_PATH")
            elif mode == "parallel":
                n = max(1, len(w_layers))
                cur_share = 1.0 / n
                volt_share = (turns / eff) if eff and eff > 0 else 1.0
                unbalanced = wid in parallel_unbalanced_wids
                share_status = "UNVERIFIED_UNBALANCED" if unbalanced else "EQUAL_SHARING"
            elif mode == "series":
                cur_share = 1.0
                volt_share = (turns / eff) if eff and eff > 0 else None
                share_status = "SERIES_PATH"
            else:
                # heuristic for explicit custom topology
                n = max(1, len(w_layers))
                info = topo["winding_info"].get(wid, {})
                path_layers = [e["name"] for e, _ in info.get("path", {}).get("path", [])] if info.get("path") else []
                if path_layers and len(path_layers) == len(w_layers):
                    cur_share = 1.0
                    volt_share = (turns / eff) if eff and eff > 0 else None
                    share_status = "SERIES_PATH_INFERRED"
                else:
                    cur_share = 1.0 / n
                    volt_share = None
                    share_status = "NOT_COMPUTED_CUSTOM"
            ly["current_share"] = cur_share
            ly["voltage_share"] = volt_share
            ly["share_status"] = share_status


# ---------------------------------------------------------------------------
# Current resolution and MMF
# ---------------------------------------------------------------------------


def _current_sources(project: Any, options: Any, group_cfg: Any) -> list[dict[str, Any]]:
    return _physical_sources(project, options, group_cfg)


def _match_winding_key(key: Any, windings: Mapping[str, dict[str, Any]]) -> str | None:
    k = str(key)
    if k in windings:
        return k
    code = _norm_side_code(k)
    for wid, wd in windings.items():
        if k in (wd.get("symbol"), wd.get("id"), wd.get("name")):
            return wid
        if code and wd.get("side_code") == code and k.lower() in ("primary", "secondary", "auxiliary", "p", "s", "a",
                                                                   "pri", "sec", "aux"):
            return wid
    return None


def _resolve_currents(
    layers: list[dict[str, Any]],
    windings: dict[str, dict[str, Any]],
    current_sources: list[dict[str, Any]],
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "basis": "normalized_unit_primary_current",
        "primary_current_a": 1.0,
        "winding_currents_a": {},
        "layer_currents_a": None,
        "complete_for_dowell": False,
        "notes": [],
        "missing": [],
    }
    # 1) explicit per-layer current values
    if layers and all(_num(ly.get("current_rms_a_input")) is not None for ly in layers):
        result["basis"] = "explicit_layer_currents"
        result["layer_currents_a"] = {ly["name"]: float(ly["current_rms_a_input"]) for ly in layers}
        result["complete_for_dowell"] = True
        result["primary_current_a"] = None
        result["notes"].append("Per-layer explicit current_rms_a values used directly.")
        return result

    # 2) explicit winding current mapping
    mapping = None
    for src in current_sources:
        if not isinstance(src, dict):
            continue
        for key in ("winding_currents_a", "winding_rms_currents_a", "currents_a"):
            val = src.get(key)
            if isinstance(val, dict) and val:
                mapping = val
                break
        if mapping is not None:
            break
    mapped: dict[str, float] = {}
    if mapping is not None:
        for k, v in mapping.items():
            wid = _match_winding_key(k, windings)
            val = _unwrap_scalar(v, "current") if not _is_number(v) else float(v)
            if wid is not None and val is not None:
                mapped[wid] = val
    primary_wids = [wid for wid, wd in windings.items() if wd["side_code"] == "P"]
    secondary_wids = [wid for wid, wd in windings.items() if wd["side_code"] == "S"]
    aux_wids = [wid for wid, wd in windings.items() if wd["side_code"] not in ("P", "S")]
    ct_wids = [wid for wid in secondary_wids if isinstance(windings[wid].get("center_tap"), dict) and windings[wid]["center_tap"].get("enabled")]
    non_ct_secondary_wids = [wid for wid in secondary_wids if wid not in ct_wids]

    def derive_secondary_currents(ip: float, primary_map: dict[str, float] | None = None) -> tuple[dict[str, float], list[str]]:
        currents: dict[str, float] = {}
        notes: list[str] = []
        p_map = primary_map or {wid: ip for wid in primary_wids}
        primary_mmf = 0.0
        for wid in primary_wids:
            neff = windings[wid].get("effective_turns")
            if neff is None:
                return currents, ["primary winding effective turns unknown"]
            primary_mmf += float(neff) * p_map.get(wid, 0.0)
        sec_targets = [wid for wid in secondary_wids if wid not in ct_wids and windings[wid].get("effective_turns")]
        if sec_targets:
            share = len(sec_targets)
            for wid in sec_targets:
                neff = float(windings[wid]["effective_turns"])
                if neff <= 0:
                    return currents, [f"secondary winding {wid} has zero effective turns"]
                currents[wid] = -primary_mmf / (neff * share)
            notes.append("Secondary currents derived from equal-and-opposite ampere-turn balance (100% power transfer).")
        return currents, notes

    if mapping is not None and mapped:
        # Determine completeness
        needed = list(primary_wids) + non_ct_secondary_wids + aux_wids
        missing = [wid for wid in needed if wid not in mapped]
        if not missing:
            result["basis"] = "explicit_winding_currents"
            result["winding_currents_a"] = dict(mapped)
            result["primary_current_a"] = mapped.get(primary_wids[0]) if primary_wids else None
            result["complete_for_dowell"] = True
            result["notes"].append("Explicit signed winding_currents_a mapping used (positive enters terminal A / dot).")
            return result
        result["notes"].append(f"winding_currents_a incomplete (missing {missing}); trying scalar currents.")
        result["missing"].extend(f"winding_current:{w}" for w in missing)

    # 3) scalar primary (and optional scalar secondary)
    primary_val, _ = _find_physical_scalar(current_sources, [
        ("primary_current_rms_a", "current", 1.0),
        ("i_primary_rms_a", "current", 1.0),
        ("primary_current_a", "current", 1.0),
        ("primary_load_rms_a", "current", 1.0),
    ])
    secondary_val, _ = _find_physical_scalar(current_sources, [
        ("secondary_current_rms_a", "current", 1.0),
        ("i_secondary_rms_a", "current", 1.0),
        ("secondary_current_a", "current", 1.0),
        ("secondary_load_rms_a", "current", 1.0),
    ])
    if primary_val is not None:
        ip = float(primary_val)
        if ip == 0.0:
            result["notes"].append("primary current is zero; using normalized 1 A for MMF.")
        else:
            p_map = {wid: ip for wid in primary_wids}
            wcurr: dict[str, float] = dict(p_map)
            notes: list[str] = []
            basis = "explicit_winding_currents"
            missing: list[str] = []
            non_ct_sec = [wid for wid in secondary_wids if wid not in ct_wids]
            if secondary_val is not None and len(non_ct_sec) == 1 and len(secondary_wids) == 1:
                wcurr[non_ct_sec[0]] = -abs(float(secondary_val))
                notes.append("secondary_current_rms_a magnitude treated as opposing-MMF signed terminal current.")
            elif secondary_val is not None and len(non_ct_sec) >= 1 and not ct_wids:
                share = len(non_ct_sec)
                for wid in non_ct_sec:
                    wcurr[wid] = -abs(float(secondary_val)) / share
                notes.append("secondary_current_rms_a split equally across secondary windings.")
            else:
                derived, dnotes = derive_secondary_currents(ip)
                if derived:
                    wcurr.update(derived)
                    notes.extend(dnotes)
                    basis = "derived_secondary_currents"
                elif non_ct_sec:
                    missing.append("secondary current could not be derived")
            for wid in aux_wids:
                missing.append(f"winding:{wid} (auxiliary current missing)")
            # CT winding terminal current is not needed (halves derived from primary MMF)
            result["basis"] = basis
            result["primary_current_a"] = ip
            result["winding_currents_a"] = wcurr
            result["notes"].extend(notes)
            result["missing"].extend(missing)
            if not missing:
                result["complete_for_dowell"] = True
            else:
                # still usable for MMF, but Dowell must mark unverified
                result["notes"].append("Current set incomplete for Dowell screening: " + ", ".join(missing))
            return result

    # 4) normalized unit primary current
    ip = 1.0
    p_map = {wid: ip for wid in primary_wids}
    derived, dnotes = derive_secondary_currents(ip)
    wcurr = dict(p_map)
    wcurr.update(derived)
    result["basis"] = "normalized_unit_primary_current"
    result["primary_current_a"] = ip
    result["winding_currents_a"] = wcurr
    result["notes"].append(
        "No explicit currents supplied: MMF uses a normalized primary current of 1 A rms and secondary currents "
        "derived from ampere-turn balance (screening basis only, not an operating point)."
    )
    result["complete_for_dowell"] = False
    result["missing"].append("currents (primary/secondary RMS or winding_currents_a)")
    return result


def _layer_mmf_for_mode(
    layers: list[dict[str, Any]],
    windings: dict[str, dict[str, Any]],
    currents: dict[str, Any],
    derived_directions: Mapping[str, int],
    mode: str = "nominal",
    layer_currents_override: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Return per-layer currents and MMF contributions for one excitation mode."""
    layer_current_map: dict[str, float] = {}
    if layer_currents_override is not None:
        layer_current_map = dict(layer_currents_override)
    else:
        basis = currents["basis"]
        if basis == "explicit_layer_currents" and currents.get("layer_currents_a"):
            layer_current_map = dict(currents["layer_currents_a"])
        else:
            ip = currents.get("primary_current_a") or 1.0
            wcurr = dict(currents.get("winding_currents_a") or {})
            primary_wids = [wid for wid, wd in windings.items() if wd["side_code"] == "P"]
            secondary_wids = [wid for wid, wd in windings.items() if wd["side_code"] == "S"]
            ct_wids = [wid for wid in secondary_wids if isinstance(windings[wid].get("center_tap"), dict) and windings[wid]["center_tap"].get("enabled")]
            # primary MMF at this mode's sign
            sign = -1.0 if mode == "half_b" else 1.0
            primary_mmf_total = 0.0
            for wid in primary_wids:
                wd = windings[wid]
                neff = wd.get("effective_turns") or 0.0
                primary_mmf_total += float(neff) * float(wcurr.get(wid, ip)) * sign
            for wid, wd in windings.items():
                w_layers = [ly for ly in layers if ly["winding_id"] == wid]
                is_ct = wid in ct_wids
                if is_ct and mode in ("half_a", "half_b"):
                    ct = wd["center_tap"]
                    active_half = ct.get("half_a_layers") if mode == "half_a" else ct.get("half_b_layers")
                    t_half = (ct.get("half_a_turns") if mode == "half_a" else ct.get("half_b_turns")) or 0.0
                    if t_half and t_half > 0:
                        if mode == "half_a":
                            i_half = -primary_mmf_total / float(t_half)
                        else:
                            i_half = -primary_mmf_total / float(t_half)
                    else:
                        i_half = 0.0
                    for ly in w_layers:
                        nm = ly["name"]
                        if active_half and nm in active_half:
                            share = ly.get("current_share")
                            if share is None:
                                share = 1.0 / max(1, len(active_half)) if (ct.get("mode") == "parallel") else 1.0
                            layer_current_map[nm] = i_half * float(share) * int(derived_directions.get(nm, 1))
                        else:
                            layer_current_map[nm] = 0.0
                elif is_ct:
                    # nominal (non-CT-mode) for CT winding: use terminal current if provided or derive total
                    if wid in wcurr:
                        for ly in w_layers:
                            share = ly.get("current_share") or 1.0
                            layer_current_map[ly["name"]] = float(wcurr[wid]) * float(share) * int(derived_directions.get(ly["name"], 1))
                    else:
                        for ly in w_layers:
                            layer_current_map[ly["name"]] = 0.0
                else:
                    iw = float(wcurr.get(wid, 0.0)) * (sign if wid in primary_wids and mode == "half_b" else 1.0)
                    if mode == "half_b" and wid in secondary_wids:
                        iw = 0.0
                    for ly in w_layers:
                        share = ly.get("current_share")
                        if share is None:
                            share = 1.0 / max(1, len(w_layers)) if wd.get("configured_connection") == "parallel" else 1.0
                        layer_current_map[ly["name"]] = iw * float(share) * int(derived_directions.get(ly["name"], 1))
            if mode == "half_a":
                # inactive half B and other CT halves are already zero
                pass
    # compute per-layer MMF in stack order
    rows = []
    cum = 0.0
    cumulative_seq: list[float] = []
    zero_zones: list[dict[str, Any]] = []
    for ly in sorted(layers, key=lambda x: x["order"]):
        turns = float(ly.get("turns_calc", 0.0)) if _is_number(ly.get("turns_calc")) else 0.0
        pol = int(ly.get("polarity", 1)) if ly.get("polarity") in (-1, 1) else 1
        signed_turns = turns * pol
        i_layer = float(layer_current_map.get(ly["name"], 0.0))
        mmf = signed_turns * i_layer
        before = cum
        cum += mmf
        cumulative_seq.append(cum)
        rows.append({
            "order": ly["order"], "name": ly["name"], "side": ly["side_code"],
            "winding_id": ly["winding_id"], "turns": turns, "polarity": pol,
            "current_direction": int(ly.get("current_direction", 1)),
            "layer_current_a": i_layer, "signed_turns": signed_turns,
            "mmf_at_turns": mmf, "mmf_magnitude_turns": abs(mmf),
            "cumulative_before": before, "cumulative_after": cum,
            "cumulative_magnitude_turns": abs(cum),
        })
    tol = 1e-9 * max(1.0, sum(abs(r["mmf_at_turns"]) for r in rows))
    for idx, row in enumerate(rows):
        if abs(row["cumulative_after"]) <= tol:
            zero_zones.append({
                "after_layer": row["name"], "order": row["order"],
                "before_layer": rows[idx + 1]["name"] if idx + 1 < len(rows) else None,
                "cumulative_mmf": row["cumulative_after"],
            })
    max_mmf = max((abs(r["cumulative_after"]) for r in rows), default=0.0)
    max_rows = [r for r in rows if abs(abs(r["cumulative_after"]) - max_mmf) <= tol] if rows else []
    closes = abs(cum) <= tol if rows else True
    return {
        "layers": rows,
        "cumulative_sequence": cumulative_seq,
        "zero_mmf_zones": zero_zones,
        "max_mmf_turns": max_mmf,
        "max_mmf_after_layer": max_rows[-1]["name"] if max_rows else None,
        "max_mmf_order": max_rows[-1]["order"] if max_rows else None,
        "final_cumulative_mmf": cum,
        "closes": closes,
    }


def _build_mmf(
    layers: list[dict[str, Any]],
    windings: dict[str, dict[str, Any]],
    currents: dict[str, Any],
    derived_directions: Mapping[str, int],
) -> dict[str, Any]:
    ct_wids = [wid for wid, wd in windings.items()
               if isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled")]
    base = {
        "basis": currents["basis"],
        "primary_current_a": currents.get("primary_current_a"),
        "winding_currents_a": dict(currents.get("winding_currents_a") or {}),
        "current_notes": list(currents.get("notes") or []),
        "tol_turns": None,
    }
    if ct_wids:
        ha = _layer_mmf_for_mode(layers, windings, currents, derived_directions, mode="half_a")
        hb = _layer_mmf_for_mode(layers, windings, currents, derived_directions, mode="half_b")
        nominal = _layer_mmf_for_mode(layers, windings, currents, derived_directions, mode="nominal")
        base.update({
            "mode_used": "half_a",
            "basis": currents["basis"],
            "modes": {"half_a": ha, "half_b": hb},
            "nominal": nominal,
            "note": "Center-tapped secondary: half_a (S_A->CT conducts, primary current +Ip) and half_b "
                    "(CT->S_B conducts, primary current -Ip) are evaluated separately; top-level fields mirror half_a.",
        })
        for key, val in ha.items():
            base[key] = val
        base["tol_turns"] = 1e-9 * max(1.0, sum(abs(r["mmf_at_turns"]) for r in ha["layers"]))
        return base
    nominal = _layer_mmf_for_mode(layers, windings, currents, derived_directions, mode="nominal")
    base.update(nominal)
    base["mode_used"] = "nominal"
    base["tol_turns"] = 1e-9 * max(1.0, sum(abs(r["mmf_at_turns"]) for r in nominal["layers"]))
    return base


# ---------------------------------------------------------------------------
# Dowell 1-D screening (L1 analytical)
# ---------------------------------------------------------------------------


def _compute_dowell(
    layers: list[dict[str, Any]],
    windings: dict[str, dict[str, Any]],
    physical: dict[str, Any],
    currents: dict[str, Any],
    derived_directions: Mapping[str, int],
    group_id: str,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "UNVERIFIED",
        "model_level": "L1_ANALYTICAL",
        "model": "Dowell 1-D foil (classical + layer-resolved); no external solver",
        "solver_invoked": False,
        "missing": [],
        "inputs": {},
        "classical": None,
        "layer_resolved": None,
        "classical_f_r": None,
        "layer_resolved_f_r": None,
        "assumptions": [
            "Dowell 1-D foil model: infinite width, sinusoidal steady state, tangential field, uniform material; "
            "excludes ends, vias/terminations, fringing, 3-D effects and core loss (L1 analytical only).",
        ],
        "notes": list(currents.get("notes") or []),
    }
    per_layer_phys = physical.get("per_layer") or []
    thickness = physical.get("copper_thickness_m")
    width = physical.get("copper_width_m")
    freq = physical.get("frequency_hz")
    # layer-level overrides
    layer_thickness: dict[str, float | None] = {}
    layer_width: dict[str, float | None] = {}
    for idx, ly in enumerate(sorted(layers, key=lambda x: x["order"])):
        pl = per_layer_phys[idx] if idx < len(per_layer_phys) else {}
        th = pl.get("copper_thickness_m") if pl and pl.get("copper_thickness_m") is not None else thickness
        wd = pl.get("copper_width_m") if pl and pl.get("copper_width_m") is not None else width
        layer_thickness[ly["name"]] = th
        layer_width[ly["name"]] = wd
    uniform_thickness = thickness
    uniform_width = width
    if thickness is None and layer_thickness:
        vals = [v for v in layer_thickness.values() if v is not None]
        if vals and len(vals) == len(layer_thickness) and all(abs(v - vals[0]) <= 1e-15 for v in vals):
            uniform_thickness = vals[0]
    if width is None and layer_width:
        vals = [v for v in layer_width.values() if v is not None]
        if vals and len(vals) == len(layer_width) and all(abs(v - vals[0]) <= 1e-15 for v in vals):
            uniform_width = vals[0]

    missing: list[str] = []
    if not layers:
        missing.append("layers")
    if uniform_thickness is None or not (uniform_thickness > 0):
        missing.append("copper_thickness_m")
    if uniform_width is None or not (uniform_width > 0):
        missing.append("copper_width_m")
    if freq is None or not (freq > 0):
        missing.append("frequency_hz")
    cur_complete = bool(currents.get("complete_for_dowell"))
    if not cur_complete:
        for item in currents.get("missing") or ["currents"]:
            if item not in missing:
                missing.append(item)
    rho = physical.get("rho_ohm_m")
    if rho is None:
        rho = float(COPPER_RHO_20_OHM_M)
        result["assumptions"].append(
            f"Copper resistivity not supplied; engine default COPPER_RHO_20_OHM_M={COPPER_RHO_20_OHM_M} ohm*m (20 degC) used."
        )
    if rho <= 0:
        missing.append("rho_ohm_m (must be > 0)")
    result["missing"] = missing
    result["inputs"] = {
        "copper_thickness_m": uniform_thickness,
        "copper_width_m": uniform_width,
        "frequency_hz": freq,
        "rho_ohm_m": rho,
        "mu_r": 1.0,
        "current_basis": currents.get("basis"),
        "winding_currents_a": dict(currents.get("winding_currents_a") or {}),
    }
    if missing:
        result["status"] = "UNVERIFIED"
        result["layer_resolved"] = {"status": "UNVERIFIED", "reason": "missing inputs: " + ", ".join(missing)}
        return result

    try:
        delta = penetration_ratio(float(uniform_thickness), float(freq), float(rho), 1.0)
        n_layers = len(layers)
        fr_classical = dowell_foil_factor(float(uniform_thickness), float(freq), m_layers=n_layers,
                                          rho_ohm_m=float(rho), mu_r=1.0)
        by_winding = {}
        for wid, wd in windings.items():
            n_w = len([ly for ly in layers if ly["winding_id"] == wid])
            if n_w >= 1:
                by_winding[wid] = dowell_foil_factor(float(uniform_thickness), float(freq), m_layers=n_w,
                                                     rho_ohm_m=float(rho), mu_r=1.0)
        result["classical"] = {
            "f_r": float(fr_classical),
            "m_layers": n_layers,
            "penetration_ratio": float(delta),
            "thickness_m": float(uniform_thickness),
            "frequency_hz": float(freq),
            "rho_ohm_m": float(rho),
            "by_winding_block_f_r": by_winding,
            "label": "Dowell 1966 classical block F_R with m = total stack layers (conservative screening)",
        }
        result["classical_f_r"] = float(fr_classical)
    except Exception as exc:  # pragma: no cover - defensive
        result["status"] = "FAILED"
        result["notes"].append(f"classical Dowell calculation failed: {exc}")
        return result

    # Layer-resolved loss factor
    try:
        ct_wids = [wid for wid, wd in windings.items()
                   if isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled")]
        multi_turn = [ly["name"] for ly in layers if abs(float(ly.get("turns_calc", 0.0)) - 1.0) > 1e-9]
        if multi_turn:
            result["layer_resolved"] = {
                "status": "NOT_APPLICABLE",
                "reason": "1-D FoilLayer contract models one turn per copper layer; multi/fractional-turn layers: "
                          + ", ".join(multi_turn),
            }
            result["status"] = "COMPUTED_CLASSICAL_ONLY"
            result["notes"].append("Layer-resolved Dowell skipped; classical block F_R only.")
            return result

        if currents["basis"] == "explicit_layer_currents":
            layer_currents = dict(currents["layer_currents_a"])
            mode_note = "explicit_layer_currents"
        else:
            mode = "half_a" if ct_wids else "nominal"
            mode_res = _layer_mmf_for_mode(layers, windings, currents, derived_directions, mode=mode)
            layer_currents = {r["name"]: r["layer_current_a"] for r in mode_res["layers"]}
            mode_note = mode
        foil_layers = []
        for ly in sorted(layers, key=lambda x: x["order"]):
            th = layer_thickness.get(ly["name"]) or uniform_thickness
            wd = layer_width.get(ly["name"]) or uniform_width
            foil_layers.append(FoilLayer(
                layer_id=ly["name"], thickness_m=float(th), width_m=float(wd),
                current_rms_a=float(layer_currents.get(ly["name"], 0.0)),
            ))
        res = foil_layer_sequence_loss(foil_layers, float(freq), rho_ohm_m=float(rho), mu_r=1.0)
        rows = []
        for ly, row in zip(sorted(layers, key=lambda x: x["order"]), res["layers"]):
            rows.append({
                "order": ly["order"], "name": ly["name"], "layer_id": row["layer_id"],
                "i_rms_a": float(row["i_rms_a"]),
                "f_r": float(row["f_r"]),
                "p_dc_w_per_m": float(row["p_dc_w_per_m"]),
                "p_ac_w_per_m": float(row["p_ac_w_per_m"]),
                "h_bottom_a_per_m": float(row["h_bottom_a_per_m"]),
                "h_top_a_per_m": float(row["h_top_a_per_m"]),
            })
        result["layer_resolved"] = {
            "status": "COMPUTED",
            "mode": mode_note,
            "f_r_total": float(res["f_r_total"]),
            "total_p_dc_w_per_m": float(res["total_p_dc_w_per_m"]),
            "total_p_ac_w_per_m": float(res["total_p_ac_w_per_m"]),
            "layers": rows,
            "model": res.get("model"),
        }
        result["layer_resolved_f_r"] = float(res["f_r_total"])
        result["status"] = "COMPUTED"
        if ct_wids:
            result["notes"].append("Center-tap layer-resolved Dowell evaluated in half_a conduction mode.")
    except ValueError as exc:
        result["layer_resolved"] = {"status": "UNVERIFIED", "reason": str(exc)}
        result["status"] = "COMPUTED_CLASSICAL_ONLY"
        result["notes"].append(f"Layer-resolved Dowell unavailable: {exc}")
    except Exception as exc:  # pragma: no cover - defensive
        result["layer_resolved"] = {"status": "UNVERIFIED", "reason": str(exc)}
        result["status"] = "COMPUTED_CLASSICAL_ONLY"
        result["notes"].append(f"Layer-resolved Dowell error: {exc}")
    return result


def _dowell_check(dowell: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(dowell, dict):
        dowell = {"status": "UNVERIFIED", "missing": ["dowell inputs"]}
    status = dowell.get("status")
    if status == "COMPUTED":
        cl = dowell.get("classical") or {}
        lr = dowell.get("layer_resolved") or {}
        return {
            "name": "dowell_1d_screening", "status": "PASS", "codes": [],
            "detail": (
                f"Dowell 1-D L1 analytical screening computed: classical F_R={cl.get('f_r')} "
                f"(m={cl.get('m_layers')}), layer-resolved F_R={lr.get('f_r_total')} "
                "(no external solver)."
            ),
        }
    if status == "COMPUTED_CLASSICAL_ONLY":
        cl = dowell.get("classical") or {}
        lr = dowell.get("layer_resolved") or {}
        return {
            "name": "dowell_1d_screening", "status": "WARN", "codes": ["DOWELL_LAYER_MODEL_NOT_APPLICABLE"],
            "detail": (
                f"Classical Dowell F_R={cl.get('f_r')} computed; layer-resolved model not applied: "
                f"{lr.get('reason', 'not applicable')}."
            ),
        }
    if status == "FAILED":
        return {
            "name": "dowell_1d_screening", "status": "FAIL", "codes": ["DOWELL_CALCULATION_FAILED"],
            "detail": "; ".join(dowell.get("notes") or ["Dowell calculation failed"]),
        }
    missing = dowell.get("missing") or []
    return {
        "name": "dowell_1d_screening", "status": "WARN", "codes": ["DOWELL_INPUTS_MISSING"],
        "detail": (
            "Dowell 1-D screening UNVERIFIED: missing/insufficient inputs: "
            + (", ".join(str(m) for m in missing) if missing else "unspecified")
        ),
    }


# ---------------------------------------------------------------------------
# Legacy ConnectionGraph adapter (reuses planarmag.winding.graph)
# ---------------------------------------------------------------------------


def _legacy_graph_check(
    layers: list[dict[str, Any]],
    windings: dict[str, dict[str, Any]],
    group_id: str,
) -> dict[str, Any]:
    prov = Provenance(
        source_kind=SourceKind.CALCULATED,
        source_ref="planarmag.studio.winding_designer",
        version=MODEL_VERSION,
        validation_status=ValidationStatus.UNVALIDATED,
        note="V1 winding designer adapter; research-only, hardware NOT_RELEASED.",
    )
    nodes: list[ConnectionNode] = []
    edges: list[ConnectionEdge] = []
    wspecs: list[WindingSpec] = []
    node_ids: set[str] = set()

    def add_node(nid: str, kind: str) -> None:
        if nid not in node_ids:
            node_ids.add(nid)
            nodes.append(ConnectionNode(node_id=nid, kind=kind, label=nid))

    for wid, wd in windings.items():
        w_layers = sorted([ly for ly in layers if ly["winding_id"] == wid], key=lambda x: x["order"])
        if not w_layers:
            continue
        mode = wd.get("configured_connection") or ("series" if wd["side_code"] == "P" else "parallel")
        if mode not in ("series", "parallel"):
            mode = "series"
        term_a = f"{group_id}:{wid}_A"
        term_b = f"{group_id}:{wid}_B"
        add_node(term_a, "terminal")
        add_node(term_b, "terminal")
        layer_specs: list[LayerSpec] = []
        if mode == "series":
            n = len(w_layers)
            for j in range(1, n):
                add_node(f"{group_id}:{wid}_J{j}_lo", "via")
                add_node(f"{group_id}:{wid}_J{j}_hi", "via")
            for k, ly in enumerate(w_layers):
                start = term_a if k == 0 else f"{group_id}:{wid}_J{k}_hi"
                end = term_b if k == n - 1 else f"{group_id}:{wid}_J{k + 1}_lo"
                turns_int = int(round(ly.get("turns_calc", 1.0))) if _is_number(ly.get("turns_calc")) else 1
                edges.append(ConnectionEdge(
                    edge_id=f"E_{group_id}_{ly['name']}", kind="layer", start_node=start, end_node=end,
                    winding_id=wid, layer_id=ly["name"], turns=max(1, turns_int),
                    polarity=int(ly.get("polarity", 1)) if ly.get("polarity") in (-1, 1) else 1,
                ))
                layer_specs.append(LayerSpec(
                    layer_id=ly["name"], order_index=int(ly["order"]) - 1, layer_role="copper",
                    winding_id=wid, side=wd["side_name"], polarity=int(ly.get("polarity", 1)),
                    net_start=start, net_end=end,
                ))
            for j in range(1, n):
                edges.append(ConnectionEdge(
                    edge_id=f"V_{group_id}_{wid}_{j}", kind="via",
                    start_node=f"{group_id}:{wid}_J{j}_lo", end_node=f"{group_id}:{wid}_J{j}_hi",
                    winding_id=wid, layer_id=None, turns=0, polarity=1,
                ))
            expected_turns = (
                int(round(wd["expected_turns"]))
                if _is_number(wd.get("expected_turns")) else int(round(sum(float(ly.get("turns_calc", 1.0)) for ly in w_layers)))
            )
        else:
            for ly in w_layers:
                turns_int = int(round(ly.get("turns_calc", 1.0))) if _is_number(ly.get("turns_calc")) else 1
                edges.append(ConnectionEdge(
                    edge_id=f"E_{group_id}_{ly['name']}", kind="layer", start_node=term_a, end_node=term_b,
                    winding_id=wid, layer_id=ly["name"], turns=max(1, turns_int),
                    polarity=int(ly.get("polarity", 1)) if ly.get("polarity") in (-1, 1) else 1,
                ))
                layer_specs.append(LayerSpec(
                    layer_id=ly["name"], order_index=int(ly["order"]) - 1, layer_role="copper",
                    winding_id=wid, side=wd["side_name"], polarity=int(ly.get("polarity", 1)),
                    net_start=term_a, net_end=term_b,
                ))
            first_turns = int(round(w_layers[0].get("turns_calc", 1.0))) if _is_number(w_layers[0].get("turns_calc")) else 1
            expected_turns = int(round(wd["expected_turns"])) if _is_number(wd.get("expected_turns")) else max(1, first_turns)
        expected_pol = int(wd.get("expected_polarity", 1)) if wd.get("expected_polarity") in (-1, 1) else 1
        wspecs.append(WindingSpec(
            winding_id=wid, name=wd.get("name") or wid, side=wd.get("side_name") or _side_name(wd["side_code"]),
            topology=mode, expected_turns=expected_turns, expected_polarity=expected_pol,
            terminal_a=term_a, terminal_b=term_b, layers=layer_specs,
            notes="V1 winding designer legacy adapter check.", provenance=prov,
        ))
    graph = ConnectionGraph(windings=wspecs, nodes=nodes, edges=edges, provenance=prov)
    try:
        res = check_winding_graph(graph)
    except Exception as exc:  # pragma: no cover - defensive
        return {
            "name": "legacy_connection_graph", "status": "FAIL", "codes": ["LEGACY_ADAPTER_ERROR"],
            "detail": f"planarmag.winding.graph adapter raised {type(exc).__name__}: {exc}",
        }
    if res.ok:
        codes = sorted({f.code for f in res.findings})
        return {
            "name": "legacy_connection_graph", "status": "PASS", "codes": codes,
            "detail": (
                "planarmag.winding.graph.check_winding_graph PASS on adapted ConnectionGraph "
                f"({len(wspecs)} winding(s)); terminal turns summary: "
                + ", ".join(f"{k}={v.get('terminal_path_signed_turns')}" for k, v in res.winding_summary.items())
            ),
        }
    codes = sorted({f.code for f in res.findings if f.severity == "ERROR"})
    detail = "; ".join(f"{f.code}: {f.message}" for f in res.findings if f.severity == "ERROR")[:800]
    return {
        "name": "legacy_connection_graph", "status": "FAIL", "codes": codes,
        "detail": f"planarmag.winding.graph.check_winding_graph FAIL: {detail}",
    }


# ---------------------------------------------------------------------------
# Check evaluation (shared by design_winding and validate_winding_design)
# ---------------------------------------------------------------------------


def _fmt_list(items: Iterable[Any]) -> str:
    return ", ".join(str(x) for x in items)


def _evaluate_checks(
    model: dict[str, Any],
    topo: dict[str, Any],
    mmf: dict[str, Any],
    dowell: dict[str, Any],
    legacy_check: dict[str, Any] | None,
    inputs_issues: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    layers = model["layers"]
    windings = model["windings"]
    issues = list(inputs_issues)
    issue_codes = {it["code"] for it in issues}
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []

    def add(name: str, status: str, codes: list[str], detail: str, **extra: Any) -> None:
        entry = {"name": name, "status": status, "codes": sorted(set(codes)), "detail": detail}
        entry.update(extra)
        checks.append(entry)

    # 1. layer_sequence_valid
    seq_codes = []
    details = []
    for code in ("NO_LAYERS", "LAYER_COUNT_TOO_SMALL", "INVALID_LAYER_TOKEN", "DUPLICATE_LAYER_NAME",
                 "SEQUENCE_LAYER_MISMATCH", "LAYER_SIDE_CONFLICT", "INVALID_SIDE"):
        for it in issues:
            if it["code"] == code:
                seq_codes.append(code)
                details.append(it["detail"])
    if not layers:
        seq_codes.append("NO_LAYERS")
        details.append("no layer sequence or explicit layer list provided")
    elif len(layers) < 2:
        seq_codes.append("LAYER_COUNT_TOO_SMALL")
        details.append(f"layer stack has {len(layers)} layer(s); at least 2 required for a transformer stack")
    names = [ly["name"] for ly in layers]
    if len(set(names)) != len(names):
        seq_codes.append("DUPLICATE_LAYER_NAME")
        details.append("duplicate layer names present")
    if seq_codes:
        add("layer_sequence_valid", "FAIL", seq_codes, "; ".join(dict.fromkeys(details)))
    else:
        add("layer_sequence_valid", "PASS", [],
            f"layer stack valid: {len(layers)} layer(s) in order {[ly['name'] for ly in sorted(layers, key=lambda x: x['order'])]}")

    # 2. winding_sides_valid
    side_codes = []
    side_details = []
    sides_present = {wd["side_code"] for wd in windings.values()} | {ly["side_code"] for ly in layers if ly.get("side_code")}
    if not any(ly.get("side_code") == "P" for ly in layers):
        side_codes.append("MISSING_PRIMARY")
        side_details.append("no primary (P) layer present")
    if not any(ly.get("side_code") == "S" for ly in layers):
        side_codes.append("MISSING_SECONDARY")
        side_details.append("no secondary (S) layer present")
    for it in issues:
        if it["code"] in ("INVALID_SIDE", "INVALID_CONNECTION"):
            side_codes.append(it["code"])
            side_details.append(it["detail"])
    for wid, wd in windings.items():
        if wd.get("configured_connection") not in (None, "series", "parallel", "custom"):
            side_codes.append("INVALID_CONNECTION")
            side_details.append(f"winding {wid}: invalid connection {wd.get('configured_connection')!r}")
    if side_codes:
        add("winding_sides_valid", "FAIL", side_codes, "; ".join(dict.fromkeys(side_details)))
    else:
        add("winding_sides_valid", "PASS", [],
            f"sides present: primary={sum(1 for ly in layers if ly['side_code'] == 'P')} layer(s), "
            f"secondary={sum(1 for ly in layers if ly['side_code'] == 'S')} layer(s), "
            f"auxiliary={sum(1 for ly in layers if ly['side_code'] == 'A')} layer(s)")

    # 3. turns_valid
    turn_codes = []
    turn_details = []
    for ly in layers:
        val = ly.get("turns")
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or float(val) <= 0:
            turn_codes.append("INVALID_TURNS")
            turn_details.append(f"layer {ly['name']}: turns={val!r} must be a finite number > 0")
        elif not ly.get("turns_valid", True):
            turn_codes.append("INVALID_TURNS")
            turn_details.append(f"layer {ly['name']}: turns invalid")
    for it in issues:
        if it["code"] in ("INVALID_TURNS", "INVALID_TURNS_PER_LAYER"):
            turn_codes.append(it["code"])
            turn_details.append(it["detail"])
    if turn_codes:
        add("turns_valid", "FAIL", turn_codes, "; ".join(dict.fromkeys(turn_details)))
    else:
        add("turns_valid", "PASS", [], f"all {len(layers)} layer turn values are finite and > 0")

    # 4. fractional_turns_policy
    frac_layers = [ly for ly in layers if ly.get("fractional")]
    unflagged = [ly for ly in frac_layers if not ly.get("fractional_requested")] or [
        ly for ly in layers if ly.get("fractional") and "FRACTIONAL_TURNS_UNFLAGGED" in issue_codes
    ]
    if any(it["code"] == "FRACTIONAL_TURNS_UNFLAGGED" for it in issues):
        frac_codes = ["FRACTIONAL_TURNS_UNFLAGGED"]
        frac_details = [it["detail"] for it in issues if it["code"] == "FRACTIONAL_TURNS_UNFLAGGED"]
        for ly in frac_layers:
            frac_details.append(f"layer {ly['name']} has fractional turns {ly.get('turns')}")
        add("fractional_turns_policy", "FAIL", frac_codes, "; ".join(dict.fromkeys(frac_details)))
    elif frac_layers:
        names_f = [f"{ly['name']}={ly.get('turns')}" for ly in frac_layers]
        add("fractional_turns_policy", "WARN", ["FRACTIONAL_TURNS_ASSUMPTION"],
            f"fractional turns explicitly flagged fractional=True (UNVERIFIED assumption): {_fmt_list(names_f)}; "
            "physical realization (partial turn / spiral geometry) is not verified")
        warnings.append("FRACTIONAL_TURNS_UNVERIFIED: fractional turns flagged as assumption: " + _fmt_list(names_f))
    else:
        add("fractional_turns_policy", "PASS", [], "no fractional turns present")

    # 5. turns_consistency
    tc_codes = []
    tc_details = []
    tol = 1e-7
    for wid, wd in windings.items():
        w_layers = [ly for ly in layers if ly["winding_id"] == wid]
        tpl = wd.get("turns_per_layer_expected")
        if _is_number(tpl):
            for ly in w_layers:
                tval = float(ly.get("turns_calc", 0.0)) if _is_number(ly.get("turns_calc")) else None
                if tval is not None and abs(tval - float(tpl)) > tol:
                    tc_codes.append("TURNS_MISMATCH")
                    tc_details.append(
                        f"winding {wid}: layer {ly['name']} has {tval} turns but declared turns_per_layer={tpl}"
                    )
        exp = wd.get("expected_turns")
        eff = wd.get("effective_turns")
        if exp is not None:
            if not _is_number(exp):
                tc_codes.append("TURNS_MISMATCH")
                tc_details.append(f"winding {wid}: expected_turns {exp!r} is not a finite number")
            elif eff is not None and abs(float(eff) - float(exp)) > tol:
                tc_codes.append("TURNS_MISMATCH")
                tc_details.append(f"winding {wid}: effective terminal turns {eff} != expected_turns {exp}")
        elif eff is not None:
            is_ct = bool(isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled"))
            mode = wd.get("configured_connection") if not is_ct else (wd.get("center_tap") or {}).get("mode")
            explicit_wired = bool(wd.get("explicit_wired"))
            if mode == "series" and not explicit_wired:
                expected = sum(float(ly.get("turns_calc", 0.0)) for ly in w_layers)
                if abs(float(eff) - expected) > tol:
                    tc_codes.append("TURNS_MISMATCH")
                    tc_details.append(
                        f"winding {wid}: series terminal turns {eff} != sum of layer turns {expected}"
                    )
            elif is_ct and mode == "series" and not explicit_wired:
                expected = sum(float(ly.get("turns_calc", 0.0)) for ly in w_layers)
                if abs(float(eff) - expected) > tol:
                    tc_codes.append("TURNS_MISMATCH")
                    tc_details.append(
                        f"winding {wid}: centre-tap series total turns {eff} != sum of layer turns {expected}"
                    )
    exp_ratio = model.get("expected_turns_ratio")
    if _is_number(exp_ratio):
        prim = [wd for wd in windings.values() if wd["side_code"] == "P" and wd.get("effective_turns")]
        sec = [wd for wd in windings.values() if wd["side_code"] == "S" and wd.get("effective_turns")]
        if prim and sec:
            n_p = sum(float(wd["effective_turns"]) for wd in prim)
            n_s = sum(float(wd["effective_turns"]) for wd in sec)
            if n_s > 0 and abs(n_p / n_s - float(exp_ratio)) > max(1e-6, 1e-4 * abs(float(exp_ratio))):
                tc_codes.append("TURNS_RATIO_MISMATCH")
                tc_details.append(
                    f"effective turns ratio {n_p:g}/{n_s:g}={n_p / n_s:.6g} != expected {float(exp_ratio):.6g}"
                )
    if tc_codes:
        add("turns_consistency", "FAIL", tc_codes, "; ".join(dict.fromkeys(tc_details)))
    else:
        summary = ", ".join(
            f"{wid}: effective={wd.get('effective_turns')} expected={wd.get('expected_turns')}"
            for wid, wd in windings.items()
        )
        add("turns_consistency", "PASS", [], f"turn counts consistent ({summary})")

    # 6. open_circuit
    oc_codes = []
    oc_details = []
    for wid, wd in windings.items():
        info = topo["winding_info"].get(wid, {})
        is_ct = bool(isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled"))
        if not wd.get("layer_names") and not [ly for ly in layers if ly["winding_id"] == wid]:
            oc_codes.append("OPEN_CIRCUIT")
            oc_details.append(f"winding {wid}: no layers")
        if is_ct:
            ha, hb = info.get("half_a", {}), info.get("half_b", {})
            if not ha.get("connected"):
                oc_codes.append("OPEN_CIRCUIT")
                oc_details.append(f"winding {wid}: centre-tap half A (S_A->CT) open/floating: "
                                  f"floating={ha.get('floating_layers')} path_found={ha.get('path', {}).get('found')}")
                if not ha.get("start_attached"):
                    oc_codes.append("MISSING_TERMINAL")
                    oc_details.append(f"winding {wid}: terminal_a {wd.get('terminal_a')} not attached to half A")
                if not ha.get("end_attached"):
                    oc_codes.append("MISSING_TERMINAL")
                    oc_details.append(f"winding {wid}: center tap {info.get('center_net')} not attached to half A")
            if not hb.get("connected"):
                oc_codes.append("OPEN_CIRCUIT")
                oc_details.append(f"winding {wid}: centre-tap half B (CT->S_B) open/floating: "
                                  f"floating={hb.get('floating_layers')} path_found={hb.get('path', {}).get('found')}")
                if not hb.get("start_attached"):
                    oc_codes.append("MISSING_TERMINAL")
                    oc_details.append(f"winding {wid}: center tap {info.get('center_net')} not attached to half B")
                if not hb.get("end_attached"):
                    oc_codes.append("MISSING_TERMINAL")
                    oc_details.append(f"winding {wid}: terminal_b {wd.get('terminal_b')} not attached to half B")
            for lay in info.get("ct_unassigned_layers", []):
                oc_codes.append("OPEN_CIRCUIT")
                oc_details.append(f"winding {wid}: layer {lay} not assigned to either centre-tap half")
        else:
            if not wd.get("connected"):
                oc_codes.append("OPEN_CIRCUIT")
                for reason in wd.get("open_reasons") or ["winding not conductively closed"]:
                    oc_details.append(f"winding {wid}: {reason}")
                    if "terminal_a not attached" in reason or "terminal_b not attached" in reason:
                        oc_codes.append("MISSING_TERMINAL")
                    if "floating layer" in reason:
                        oc_codes.append("FLOATING_LAYER_ENDPOINT")
    if oc_codes:
        add("open_circuit", "FAIL", oc_codes, "; ".join(dict.fromkeys(oc_details)))
    else:
        add("open_circuit", "PASS", [], "all windings have closed terminal-to-terminal paths with no floating layers")

    # 7. cross_winding_short
    cw_codes = []
    cw_details = []
    for cs in topo.get("cross_shorts", []):
        cw_codes.append(cs["code"])
        cw_details.append(
            f"{cs['code']}: net {cs['net']!r} shared by windings {cs['winding_ids']} via layers {cs['layers']}"
        )
    # terminal-name alias components
    terminal_owner: dict[str, str] = {}
    for wid, wd in windings.items():
        for nm in (wd.get("terminal_a"), wd.get("terminal_b")):
            if isinstance(nm, str):
                terminal_owner[nm] = wid
        ct = wd.get("center_tap")
        if isinstance(ct, dict) and ct.get("enabled") and isinstance(ct.get("net"), str):
            terminal_owner[ct["net"]] = wid
    for canon, aliases in (model.get("net_aliases") or {}).items():
        owners = {terminal_owner[a] for a in aliases if a in terminal_owner}
        all_names = set(aliases) | {canon}
        owners |= {terminal_owner[n] for n in all_names if n in terminal_owner}
        if len(owners) > 1:
            sides = {windings[w]["side_code"] for w in owners if w in windings}
            code = "PRIMARY_SECONDARY_SHORT" if ("P" in sides and "S" in sides) else "CROSS_WINDING_SHORT"
            # de-duplicate if already reported by layer net sharing
            if not any(cs["code"] == code and cs["net"] in all_names for cs in topo.get("cross_shorts", [])):
                cw_codes.append(code)
                cw_details.append(f"{code}: terminal/net names {sorted(all_names)} merged across windings {sorted(owners)}")
    if cw_codes:
        add("cross_winding_short", "FAIL", cw_codes, "; ".join(dict.fromkeys(cw_details)))
    else:
        add("cross_winding_short", "PASS", [], "no conductive net shared between different windings")

    # 8. shorted_turn_loop
    st_codes = []
    st_details = []
    for loop in topo.get("loops", []):
        if loop["kind"] == "self_loop":
            st_codes.extend(["SHORTED_TURN_LOOP", "LAYER_SELF_SHORT"])
            st_details.append(
                f"layer {loop['layers'][0]} starts and ends on the same net {loop['net']!r} "
                f"(shorted turn, signed turns {loop['residual_turns']})"
            )
        else:
            st_codes.append("SHORTED_TURN_LOOP")
            st_details.append(
                f"closed conductive loop through layers {loop['layers']} carries non-zero net turns "
                f"{loop['residual_turns']:g} (shorted-turn loop)"
            )
    for ts in topo.get("terminal_shorts", []):
        st_codes.append("SHORTED_TERMINAL")
        st_details.append(
            f"winding {ts['winding_id']}: {ts['nets'][0]} and {ts['nets'][1]} resolve to the same net {ts['net']!r}"
        )
    if st_codes:
        add("shorted_turn_loop", "FAIL", st_codes, "; ".join(dict.fromkeys(st_details)))
    else:
        add("shorted_turn_loop", "PASS", [], "no self-shorted layer, shorted terminal or non-zero-turn closed loop")

    # 9. parallel_balance
    pb_codes = []
    pb_details = []
    for f in topo.get("parallel_findings", []):
        pb_codes.append(f["code"])
        pb_details.append(f["detail"])
    # explicit current_direction mismatch between parallel layers
    for wid, wd in windings.items():
        is_ct = bool(isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled"))
        mode = wd.get("configured_connection") if not is_ct else (wd.get("center_tap") or {}).get("mode")
        if mode != "parallel" or is_ct:
            continue
        w_layers = [ly for ly in layers if ly["winding_id"] == wid]
        dirs = {int(ly.get("current_direction_input")) for ly in w_layers if ly.get("current_direction_input") is not None}
        if len(dirs) > 1:
            pb_codes.append("PARALLEL_CURRENT_DIRECTION_MISMATCH")
            pb_details.append(f"winding {wid}: parallel layers declare conflicting current_direction values {sorted(dirs)}")
    # parallel-capable edge pairs with same magnitude but opposite current_direction input
    if pb_codes:
        add("parallel_balance", "FAIL", pb_codes, "; ".join(dict.fromkeys(pb_details)))
    else:
        add("parallel_balance", "PASS", [], "all parallel layers/branches share equal turns and consistent polarity/direction")

    # 10. dot_polarity
    dp_codes = []
    dp_details = []
    for it in issues:
        if it["code"] in ("INVALID_POLARITY", "POLARITY_CONFLICT", "INVALID_DIRECTION"):
            dp_codes.append(it["code"])
            dp_details.append(it["detail"])
    derived = topo.get("derived_directions", {})
    for wid, wd in windings.items():
        w_layers = [ly for ly in layers if ly["winding_id"] == wid]
        if not w_layers:
            continue
        exp_pol = int(wd.get("expected_polarity", 1)) if wd.get("expected_polarity") in (-1, 1) else 1
        pols = [int(ly.get("polarity", 1)) for ly in w_layers]
        if any(p != exp_pol for p in pols):
            bad = [ly["name"] for ly in w_layers if int(ly.get("polarity", 1)) != exp_pol]
            if all(p == -exp_pol for p in pols):
                dp_codes.append("POLARITY_REVERSED")
                dp_details.append(
                    f"winding {wid}: all layer polarities {pols} are opposite to expected polarity {exp_pol:+d} "
                    "(dot/polarity reversed)"
                )
            else:
                dp_codes.append("LAYER_POLARITY_MISMATCH")
                dp_details.append(
                    f"winding {wid}: layer(s) {bad} have polarity inconsistent with expected {exp_pol:+d}"
                )
        # effective path sign check
        is_ct = bool(isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled"))
        if is_ct:
            ct = wd["center_tap"]
            for label, key in (("half A", "half_a_path_signed_turns"), ("half B", "half_b_path_signed_turns")):
                signed = ct.get(key)
                if signed is not None and abs(signed) > tol and (signed > 0) != (exp_pol > 0):
                    if "POLARITY_REVERSED" not in dp_codes:
                        dp_codes.append("POLARITY_REVERSED")
                    dp_details.append(
                        f"winding {wid} centre-tap {label}: path signed turns {signed:g} opposite expected polarity {exp_pol:+d}"
                    )
        else:
            signed = wd.get("path_signed_turns")
            if signed is not None and abs(signed) > tol and (signed > 0) != (exp_pol > 0):
                dp_codes.append("POLARITY_REVERSED")
                dp_details.append(
                    f"winding {wid}: terminal-to-terminal signed turns {signed:g} has opposite sign to expected polarity {exp_pol:+d}"
                )
        # current_direction input vs derived
        for ly in w_layers:
            inp = ly.get("current_direction_input")
            if inp in (-1, 1):
                d = derived.get(ly["name"])
                if d is not None and int(inp) != int(d):
                    dp_codes.append("CURRENT_DIRECTION_CONFLICT")
                    dp_details.append(
                        f"layer {ly['name']}: declared current_direction {inp:+d} conflicts with topology-derived "
                        f"direction {d:+d}"
                    )
    if dp_codes:
        add("dot_polarity", "FAIL", dp_codes, "; ".join(dict.fromkeys(dp_details)))
    else:
        add("dot_polarity", "PASS", [],
            "dot/polarity conventions consistent: dots at declared terminals, layer polarities and current directions agree")

    # 11. center_tap_validity
    ct_req = model.get("ct_request") or {}
    rectifier = model.get("rectifier") or "none"
    ct_wids = [wid for wid, wd in windings.items()
               if isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled")]
    ct_codes = []
    ct_details = []
    if rectifier == "center-tap" and not ct_wids:
        ct_codes.append("CENTER_TAP_MISSING")
        ct_details.append("rectifier='center-tap' requires an enabled secondary center tap")
    if ct_req.get("requested"):
        invalid_reason = ct_req.get("invalid_reason")
        if invalid_reason:
            ct_codes.append("CENTER_TAP_INVALID")
            ct_details.append(f"center tap request invalid: {invalid_reason}")
        elif not ct_wids:
            ct_codes.append("CENTER_TAP_MISSING")
            ct_details.append("center tap requested but no center-tapped winding was constructed")
    for wid in ct_wids:
        wd = windings[wid]
        ct = wd["center_tap"]
        info = topo["winding_info"].get(wid, {})
        ha, hb = info.get("half_a", {}), info.get("half_b", {})
        if wd.get("side_code") != "S":
            ct_codes.append("CENTER_TAP_INVALID")
            ct_details.append(f"winding {wid}: center tap on non-secondary side {wd.get('side_code')}")
        if not ha.get("connected") and not hb.get("connected"):
            ct_codes.append("CENTER_TAP_MISSING")
            ct_details.append(f"winding {wid}: center-tap net {ct.get('net')!r} is not conductively connected to both halves")
        elif not ha.get("connected") or not hb.get("connected"):
            ct_codes.append("CENTER_TAP_MISSING")
            bad = "half A (S_A->CT)" if not ha.get("connected") else "half B (CT->S_B)"
            ct_details.append(f"winding {wid}: center tap missing/incomplete on {bad}")
        if info.get("ct_unassigned_layers"):
            ct_codes.append("CENTER_TAP_INVALID")
            ct_details.append(f"winding {wid}: layers not assigned to a center-tap half: {info['ct_unassigned_layers']}")
        ta = ct.get("half_a_turns")
        tb = ct.get("half_b_turns")
        if ta is not None and tb is not None and abs(float(ta) - float(tb)) > 1e-7:
            ct_codes.append("CENTER_TAP_ASYMMETRIC")
            ct_details.append(f"winding {wid}: center-tap half turns differ: half A={ta}, half B={tb}")
        # polarity between halves: signed turns should be equal (aiding) for series
        sa = ct.get("half_a_path_signed_turns")
        sb = ct.get("half_b_path_signed_turns")
        if sa is not None and sb is not None and abs(float(sa) - float(sb)) > 1e-7:
            ct_codes.append("CENTER_TAP_ASYMMETRIC")
            ct_details.append(
                f"winding {wid}: center-tap half signed turns differ (half A={sa}, half B={sb}); halves not symmetric/aiding"
            )
    if ct_codes:
        add("center_tap_validity", "FAIL", ct_codes, "; ".join(dict.fromkeys(ct_details)))
    elif ct_wids:
        wid = ct_wids[0]
        ct = windings[wid]["center_tap"]
        add("center_tap_validity", "PASS", [],
            f"center tap valid on winding {wid}: net={ct.get('net')}, half turns={ct.get('half_a_turns')}/"
            f"{ct.get('half_b_turns')}, total turns={ct.get('total_turns')}")
    else:
        add("center_tap_validity", "PASS", [], "no center tap requested")

    # 12. rectifier_validity
    rect_valid = bool(model.get("rectifier_valid", True))
    if not rect_valid:
        add("rectifier_validity", "FAIL", ["RECTIFIER_INVALID"],
            f"invalid rectifier specification {model.get('rectifier_raw')!r}; expected full-bridge, center-tap or none")
    elif rectifier == "full-bridge" and ct_wids:
        add("rectifier_validity", "WARN", ["CENTER_TAP_UNUSED_BY_FULL_BRIDGE"],
            "rectifier='full-bridge' with an enabled center tap: full-bridge uses the two secondary terminals; "
            "the center tap is not used by the bridge rectifier")
        warnings.append("CENTER_TAP_UNUSED_BY_FULL_BRIDGE: full-bridge rectifier does not use the center tap")
    else:
        note = {
            "full-bridge": "full-bridge rectifier: two-terminal secondary, 4-diode bridge, no center tap used",
            "center-tap": "center-tap rectifier: two-diode full-wave rectifier on the center-tapped secondary",
            "none": "no rectifier specified; topology only",
        }.get(rectifier, rectifier)
        add("rectifier_validity", "PASS", [], f"rectifier={rectifier!r}: {note}")

    # 13. mmf_window_balance
    if ct_wids and isinstance(mmf.get("modes"), dict):
        modes = mmf["modes"]
        bad_modes = [k for k, v in modes.items() if not v.get("closes")]
        if bad_modes:
            add("mmf_window_balance", "WARN", ["MMF_NOT_CLOSED"],
                f"MMF cumulative does not close for mode(s) {bad_modes}; explicit currents may not satisfy ampere-turn balance")
            warnings.append("MMF_NOT_CLOSED: " + ", ".join(bad_modes))
        else:
            add("mmf_window_balance", "PASS", [],
                f"MMF closes to zero at end of stack for modes half_a/half_b (basis={mmf.get('basis')})")
    else:
        if mmf.get("closes", True):
            add("mmf_window_balance", "PASS", [],
                f"MMF cumulative closes to {mmf.get('final_cumulative_mmf', 0.0):.6g} at end of stack "
                f"(basis={mmf.get('basis')}, max |MMF|={mmf.get('max_mmf_turns')} A-turn)")
        else:
            add("mmf_window_balance", "WARN", ["MMF_NOT_CLOSED"],
                f"MMF cumulative ends at {mmf.get('final_cumulative_mmf')} A-turn (not closed); "
                "explicit currents do not satisfy ampere-turn balance (magnetizing current not modelled)")
            warnings.append(f"MMF_NOT_CLOSED: final cumulative MMF {mmf.get('final_cumulative_mmf')} A-turn")

    # 14. legacy_connection_graph
    if legacy_check is not None:
        checks.append(dict(legacy_check))
    else:
        # omitted by contract; record explanation as assumption elsewhere (not a warning)
        pass

    # 15. dowell_1d_screening
    checks.append(_dowell_check(dowell))

    return checks, warnings, []


# ---------------------------------------------------------------------------
# Equivalent circuit summary
# ---------------------------------------------------------------------------


def _build_winding_equivalent(wd: dict[str, Any], topo_info: dict[str, Any]) -> dict[str, Any]:
    wid = wd["id"]
    is_ct = bool(isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled"))
    eff = wd.get("effective_turns")
    layers_turns = wd.get("layer_turns") or []
    side = wd["side_code"]
    record: dict[str, Any] = {
        "winding_id": wid,
        "side": wd.get("side_name") or _side_name(side),
        "side_code": side,
        "connection": wd.get("connection"),
        "configured_connection": wd.get("configured_connection"),
        "connection_explicit": bool(wd.get("connection_explicit")),
        "layer_count": len(wd.get("layer_names") or []),
        "layer_names": list(wd.get("layer_names") or []),
        "turns_per_layer": list(layers_turns),
        "layer_turns_sum": sum(float(t) for t in layers_turns) if layers_turns else 0.0,
        "effective_turns": eff,
        "total_turns": eff,
        "terminal_a": wd.get("terminal_a"),
        "terminal_b": wd.get("terminal_b"),
        "dot_terminal": wd.get("dot_terminal", "A"),
        "expected_polarity": wd.get("expected_polarity", 1),
        "path_signed_turns": wd.get("path_signed_turns"),
        "connected": bool(wd.get("connected")),
        "center_tap": None,
    }
    if is_ct:
        ct = wd["center_tap"]
        record["center_tap"] = {
            "enabled": True,
            "mode": ct.get("mode"),
            "net": ct.get("net"),
            "half_a_layers": list(ct.get("half_a_layers") or []),
            "half_b_layers": list(ct.get("half_b_layers") or []),
            "half_a_turns": ct.get("half_a_turns"),
            "half_b_turns": ct.get("half_b_turns"),
            "turns_per_half": ct.get("half_a_turns") if ct.get("half_a_turns") == ct.get("half_b_turns") else None,
            "total_turns": ct.get("total_turns"),
            "auto_split": bool(ct.get("auto_split")),
        }
        record["series_layers"] = 2
        record["parallel_layers"] = (
            max(1, len(ct.get("half_a_layers") or []) if ct.get("mode") == "parallel" else 1)
            if ct.get("mode") == "parallel" else 1
        )
    else:
        n = len(wd.get("layer_names") or [])
        if wd.get("configured_connection") == "series":
            record["series_layers"] = n
            record["parallel_layers"] = 1
        elif wd.get("configured_connection") == "parallel":
            record["series_layers"] = 1
            record["parallel_layers"] = n
        else:
            record["series_layers"] = None
            record["parallel_layers"] = None
    return record


def _build_equivalent(
    windings: dict[str, dict[str, Any]],
    layers: list[dict[str, Any]],
    topo: dict[str, Any],
    rectifier: str,
) -> dict[str, Any]:
    winfo = {}
    for wid, wd in windings.items():
        wd_out = dict(wd)
        wd_out["layer_turns"] = [float(ly.get("turns_calc", 0.0)) for ly in sorted(
            [ly for ly in layers if ly["winding_id"] == wid], key=lambda x: x["order"])]
        winfo[wid] = _build_winding_equivalent(wd_out, topo["winding_info"].get(wid, {}))
    primaries = [w for w in winfo.values() if w["side_code"] == "P"]
    secondaries = [w for w in winfo.values() if w["side_code"] == "S"]
    primary = primaries[0] if primaries else None
    secondary = secondaries[0] if secondaries else None
    n_p = primary.get("effective_turns") if primary else None
    n_s = secondary.get("effective_turns") if secondary else None
    ratio = None
    ratio_half = None
    ratio_str = None
    if _is_number(n_p) and _is_number(n_s) and float(n_s) > 0:
        ratio = float(n_p) / float(n_s)
        ratio_str = f"{float(n_p):g}:{float(n_s):g}"
        if secondary and secondary.get("center_tap") and secondary["center_tap"].get("turns_per_half"):
            ratio_half = float(n_p) / float(secondary["center_tap"]["turns_per_half"])
    rect_note = {
        "full-bridge": "Full-bridge rectifier on the two-terminal secondary (4 diodes); no center tap required.",
        "center-tap": "Center-tapped secondary with full-wave center-tap rectifier (2 diodes): each half conducts on "
                      "alternate half-cycles; total secondary turns = 2 x half-winding turns; turns_ratio uses total turns, "
                      "turns_ratio_half uses Np / N_half.",
        "none": "No rectifier specified; equivalent reports winding topology only.",
    }.get(rectifier, "")
    return {
        "windings": winfo,
        "primary": primary,
        "secondary": secondary,
        "primary_connection": primary.get("connection") if primary else None,
        "secondary_connection": secondary.get("connection") if secondary else None,
        "primary_turns": n_p,
        "secondary_turns": n_s,
        "turns_ratio": ratio,
        "turns_ratio_string": ratio_str,
        "turns_ratio_half": ratio_half,
        "rectifier": rectifier,
        "rectifier_note": rect_note,
        "center_tap": secondary.get("center_tap") if secondary else None,
        "dot_convention": "Layer polarity +1 places the dot at start_net; winding dot_terminal defaults to A. "
                          "Primary and secondary dots at A are in-phase.",
    }


def _build_coil_summary(
    layers: list[dict[str, Any]],
    windings: dict[str, dict[str, Any]],
    physical: dict[str, Any],
) -> dict[str, Any]:
    th_vals = [ly.get("copper_thickness_m") for ly in layers if _is_number(ly.get("copper_thickness_m"))]
    wd_vals = [ly.get("copper_width_m") for ly in layers if _is_number(ly.get("copper_width_m"))]
    uniform_th = th_vals[0] if len(th_vals) == len(layers) and layers and all(abs(v - th_vals[0]) <= 1e-15 for v in th_vals) else None
    uniform_wd = wd_vals[0] if len(wd_vals) == len(layers) and layers and all(abs(v - wd_vals[0]) <= 1e-15 for v in wd_vals) else None
    if uniform_th is None and physical.get("copper_thickness_m") is not None:
        uniform_th = physical["copper_thickness_m"]
    if uniform_wd is None and physical.get("copper_width_m") is not None:
        uniform_wd = physical["copper_width_m"]
    missing = []
    if uniform_th is None:
        missing.append("copper_thickness_m")
    if uniform_wd is None:
        missing.append("copper_width_m")
    prim = [wd for wd in windings.values() if wd["side_code"] == "P"]
    sec = [wd for wd in windings.values() if wd["side_code"] == "S"]
    n_p = sum(float(wd["effective_turns"]) for wd in prim if _is_number(wd.get("effective_turns"))) if prim else None
    n_s = sum(float(wd["effective_turns"]) for wd in sec if _is_number(wd.get("effective_turns"))) if sec else None
    ratio = (n_p / n_s) if (_is_number(n_p) and _is_number(n_s) and n_s > 0) else None
    per_layer = []
    for ly in sorted(layers, key=lambda x: x["order"]):
        per_layer.append({
            "order": ly["order"], "name": ly["name"], "side": ly["side_code"],
            "winding_id": ly["winding_id"], "turns": ly.get("turns"),
            "turns_effective_for_dowell": ly.get("turns_calc"),
            "copper_thickness_m": ly.get("copper_thickness_m"),
            "copper_width_m": ly.get("copper_width_m"),
            "current_share": ly.get("current_share"),
            "voltage_share": ly.get("voltage_share"),
        })
    return {
        "layer_count": len(layers),
        "layers_per_winding": {wid: len([ly for ly in layers if ly["winding_id"] == wid]) for wid in windings},
        "primary_turns": n_p,
        "secondary_turns": n_s,
        "turns_ratio": ratio,
        "turns_by_winding": {wid: wd.get("effective_turns") for wid, wd in windings.items()},
        "primary_connection": prim[0].get("connection") if prim else None,
        "secondary_connection": sec[0].get("connection") if sec else None,
        "copper_thickness_m": uniform_th,
        "copper_width_m": uniform_wd,
        "per_layer": per_layer,
        "si_units": True,
        "status": "COMPLETE" if not missing else "PARTIAL_UNVERIFIED",
        "missing": missing,
    }


# ---------------------------------------------------------------------------
# Top-level group builder
# ---------------------------------------------------------------------------


def _strip_layer_for_output(ly: dict[str, Any], group_id: str, n_layers: int) -> dict[str, Any]:
    return {
        "group": group_id,
        "order": ly["order"],
        "order_index": ly["order"] - 1,
        "group_order": ly["order"],
        "name": ly["name"],
        "side": ly["side_code"],
        "side_name": _side_name(ly["side_code"]),
        "winding_id": ly["winding_id"],
        "turns": ly.get("turns"),
        "fractional": bool(ly.get("fractional")),
        "fractional_requested": bool(ly.get("fractional_requested")),
        "start_net": ly.get("start_net"),
        "end_net": ly.get("end_net"),
        "current_direction": int(ly.get("current_direction", 1)),
        "current_direction_input": ly.get("current_direction_input"),
        "polarity": int(ly.get("polarity", 1)),
        "dot": "start" if int(ly.get("polarity", 1)) >= 0 else "end",
        "dot_net": ly.get("start_net") if int(ly.get("polarity", 1)) >= 0 else ly.get("end_net"),
        "z_role": ly.get("z_role"),
        "current_share": ly.get("current_share"),
        "voltage_share": ly.get("voltage_share"),
        "share_status": ly.get("share_status"),
        "interlayer_connection": ly.get("interlayer_connection"),
        "copper_thickness_m": ly.get("copper_thickness_m"),
        "copper_width_m": ly.get("copper_width_m"),
        "current_rms_a": ly.get("current_rms_a_input"),
    }


def _strip_winding_for_output(wd: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "id", "name", "symbol", "side", "side_code", "connection", "configured_connection",
        "connection_explicit", "center_tap_requested", "center_tap", "terminal_a", "terminal_b",
        "dot_terminal", "expected_polarity", "expected_turns", "turns_per_layer_expected",
        "layer_names", "layer_count", "total_turns", "layer_turns_sum", "effective_turns",
        "path_signed_turns", "connected", "polarity_ok", "floating_layers", "explicit_wired",
        "open_reasons", "series_layers", "parallel_layers",
    ]
    out = {k: wd.get(k) for k in keys if k in wd}
    if "center_tap" in out and isinstance(out["center_tap"], dict):
        ct = dict(out["center_tap"])
        out["center_tap"] = ct
    return out


def _build_group(
    group_cfg: dict[str, Any] | None,
    project: Any,
    options: Any,
    group_id: str,
    group_name: str,
    net_prefix: str,
    multi_group: bool,
) -> dict[str, Any]:
    sources = _winding_sources(project, options, group_cfg)
    assumptions: list[str] = []
    assumption_codes: list[str] = []
    input_issues: list[dict[str, str]] = []

    def add_assumption(text: str, code: str) -> None:
        if text not in assumptions:
            assumptions.append(text)
        if code not in assumption_codes:
            assumption_codes.append(code)

    # ---- windings config entries
    raw_windings_val, w_src_idx, _ = _find_in_sources(sources, ("windings", "winding_configs", "winding_defs"))
    entries = _normalize_windings_entries(raw_windings_val)
    # connections may be a mapping shorthand {P: series, S: parallel}
    raw_conn_val, conn_src_idx, _ = _find_in_sources(
        sources, ("connections", "wiring", "interconnects", "explicit_connections"),
    )
    explicit_entries: list[dict[str, Any]] = []
    conn_shorthand: dict[str, Any] = {}
    if isinstance(raw_conn_val, Mapping):
        if raw_conn_val and all(isinstance(v, str) and _normalize_connection_value(v) for v in raw_conn_val.values()):
            conn_shorthand = dict(raw_conn_val)
        elif any(k in raw_conn_val for k in ("primary", "secondary", "P", "S", "p", "s")):
            for k, v in raw_conn_val.items():
                if isinstance(v, str) and _normalize_connection_value(v):
                    conn_shorthand[k] = v
                elif isinstance(v, Mapping) and _normalize_connection_value(v):
                    conn_shorthand[k] = v
    elif isinstance(raw_conn_val, (list, tuple)):
        if raw_conn_val and all(isinstance(v, str) and _normalize_connection_value(v) for v in raw_conn_val):
            # e.g. winding_connections=("series", "parallel") -> primary, secondary
            for idx_side, side_code in enumerate(("P", "S")):
                if idx_side < len(raw_conn_val):
                    conn_shorthand[side_code] = raw_conn_val[idx_side]
        else:
            explicit_entries = _parse_explicit_connection_entries(list(raw_conn_val))
    # existing PM020-experiment style: winding_connections=("series", "parallel")
    wc_val, _, _ = _find_in_sources(sources, ("winding_connections",))
    if isinstance(wc_val, Mapping):
        for k, v in wc_val.items():
            if _normalize_connection_value(v):
                conn_shorthand.setdefault(k, v)
    elif isinstance(wc_val, (list, tuple)):
        for idx_side, side_code in enumerate(("P", "S")):
            if idx_side < len(wc_val) and _normalize_connection_value(wc_val[idx_side]):
                conn_shorthand.setdefault(side_code, wc_val[idx_side])
    elif isinstance(wc_val, str) and _normalize_connection_value(wc_val):
        conn_shorthand.setdefault("P", wc_val)
    # shorthand primary/secondary keys
    for key, side_code in (("primary_connection", "P"), ("primary_wiring", "P"), ("secondary_connection", "S"),
                           ("secondary_wiring", "S")):
        val, _idx, _k = _find_in_sources(sources, (key,))
        if val is not None and _normalize_connection_value(val):
            conn_shorthand.setdefault(side_code, val)
    for key, side_code in (("primary", "P"), ("secondary", "S")):
        val, _idx, _k = _find_in_sources(sources, (key,))
        if isinstance(val, Mapping):
            norm = _normalize_connection_value(val)
            if norm:
                conn_shorthand.setdefault(side_code, val)
            elif val.get("connection") or val.get("wiring") or val.get("topology"):
                conn_shorthand.setdefault(side_code, val)
        elif isinstance(val, str) and val.strip().lower() in ("series", "parallel"):
            conn_shorthand.setdefault(side_code, val)

    # ---- normalise windings entries and declared symbols
    entry_by_id: dict[str, dict[str, Any]] = {}
    entry_by_symbol: dict[str, dict[str, Any]] = {}
    side_default_wid: dict[str, str] = {}
    norm_entries: list[dict[str, Any]] = []
    for idx, raw in enumerate(entries):
        e = dict(raw)
        wid = e.get("id") if e.get("id") is not None else (
            e.get("winding_id") if e.get("winding_id") is not None else e.get("name")
        )
        side_code = _norm_side_code(e.get("side") or e.get("side_code") or e.get("winding_side"))
        if side_code is None and wid is not None:
            side_code = _norm_side_code(str(wid).split("_")[0]) or _norm_side_code(str(wid)[:1])
        if wid is None or not str(wid).strip():
            wid = side_code or f"W{idx + 1}"
        wid = str(wid).strip()
        if side_code is None:
            side_code = _norm_side_code(wid[:1]) or "A"
        symbol = e.get("symbol")
        symbol = str(symbol).strip() if isinstance(symbol, str) and symbol.strip() else wid
        norm_entry = {"id": wid, "symbol": symbol, "side_code": side_code, "raw": e}
        norm_entries.append(norm_entry)
        entry_by_id.setdefault(wid, norm_entry)
        entry_by_symbol[symbol] = norm_entry
        entry_by_symbol.setdefault(wid, norm_entry)
        side_default_wid.setdefault(side_code, wid)

    # ---- sequence and explicit layers
    seq_val, seq_idx, _ = _find_in_sources(
        sources,
        ("layer_sequence", "sequence", "layer_order", "winding_sequence", "layer_stack",
         "spps", "layer_sequence_string", "layers"),
        predicate=lambda v: isinstance(v, str),
    )
    seq = str(seq_val).strip() if isinstance(seq_val, str) else None
    raw_explicit_val, exp_idx, _ = _find_in_sources(
        sources, ("layer_specs", "layers", "explicit_layers", "layer_list"),
        predicate=lambda v: isinstance(v, (list, tuple)),
    )

    seq_tokens: list[dict[str, Any]] = []
    layers_from_seq: list[dict[str, Any]] = []
    if seq is not None:
        seq_tokens, tok_errs = _parse_sequence_tokens(seq, entry_by_symbol, side_default_wid)
        for err in tok_errs:
            input_issues.append({"code": "INVALID_LAYER_TOKEN", "detail": err})
        if not seq.strip():
            input_issues.append({"code": "NO_LAYERS", "detail": "empty layer sequence string"})
        elif len(seq_tokens) < 2:
            input_issues.append({
                "code": "LAYER_COUNT_TOO_SMALL",
                "detail": f"layer sequence {seq!r} yields {len(seq_tokens)} valid layer(s); at least 2 required",
            })
        layers_from_seq, name_errs = _layers_from_sequence_tokens(seq_tokens)
        for err in name_errs:
            code = "DUPLICATE_LAYER_NAME" if "duplicate layer name" in err else "INVALID_LAYER_TOKEN"
            input_issues.append({"code": code, "detail": err})

    layers_raw: list[dict[str, Any]] = []
    explicit_layers = False
    if raw_explicit_val is not None:
        explicit_layers = True
        layers_raw, exp_issues = _parse_explicit_layer_specs(
            list(raw_explicit_val), entry_by_symbol, entry_by_id, side_default_wid
        )
        input_issues.extend(exp_issues)
        if len(layers_raw) < 2:
            input_issues.append({
                "code": "LAYER_COUNT_TOO_SMALL",
                "detail": f"explicit layer list has {len(layers_raw)} valid layer(s); at least 2 required",
            })
        if seq is not None:
            seq_sides = [t["side_code"] for t in seq_tokens]
            exp_sides = [ly["side_code"] for ly in layers_raw]
            if len(seq_tokens) != len(layers_raw) or seq_sides != exp_sides:
                input_issues.append({
                    "code": "SEQUENCE_LAYER_MISMATCH",
                    "detail": f"sequence {seq!r} (sides {''.join(seq_sides)}) does not match explicit layers "
                              f"(sides {''.join(exp_sides)}, count {len(layers_raw)})",
                })
    elif seq is not None:
        layers_raw = layers_from_seq
    else:
        input_issues.append({"code": "NO_LAYERS", "detail": "no layer_sequence or explicit layers provided"})

    # ---- windings registry from entries + observed layers
    windings: dict[str, dict[str, Any]] = {}
    for entry in norm_entries:
        wid = entry["id"]
        if wid in windings:
            continue
        raw = entry["raw"]
        windings[wid] = {
            "id": wid,
            "name": str(raw.get("name") or wid),
            "symbol": entry["symbol"],
            "side_code": entry["side_code"],
            "side_name": _side_name(entry["side_code"]),
            "configured_connection": None,
            "connection_explicit": False,
            "connection": None,
            "turns_per_layer_expected": None,
            "expected_turns": None,
            "expected_polarity": 1,
            "dot_terminal": "A",
            "terminal_a": None,
            "terminal_b": None,
            "center_tap_requested": False,
            "center_tap": None,
            "layer_names": [],
            "explicit_wired": False,
            "_raw": raw,
        }
    # observed windings from layers
    for ly in layers_raw:
        wid = ly["winding_id"]
        if wid not in windings:
            windings[wid] = {
                "id": wid, "name": wid, "symbol": wid, "side_code": ly["side_code"],
                "side_name": _side_name(ly["side_code"]), "configured_connection": None,
                "connection_explicit": False, "connection": None, "turns_per_layer_expected": None,
                "expected_turns": None, "expected_polarity": 1, "dot_terminal": "A",
                "terminal_a": None, "terminal_b": None, "center_tap_requested": False,
                "center_tap": None, "layer_names": [], "explicit_wired": False, "_raw": {},
            }
        else:
            if windings[wid]["side_code"] != ly["side_code"]:
                input_issues.append({
                    "code": "LAYER_SIDE_CONFLICT",
                    "detail": f"layer {ly['name']} side {ly['side_code']} conflicts with winding {wid} side "
                              f"{windings[wid]['side_code']}",
                })

    # apply windings config fields
    global_tpl, _, _ = _find_in_sources(sources, ("turns_per_layer", "turns_each"))
    global_tpl_val = _num(global_tpl)
    if global_tpl is not None and global_tpl_val is None:
        input_issues.append({"code": "INVALID_TURNS_PER_LAYER", "detail": f"invalid global turns_per_layer {global_tpl!r}"})
    elif global_tpl_val is not None and global_tpl_val <= 0:
        input_issues.append({"code": "INVALID_TURNS_PER_LAYER", "detail": f"turns_per_layer must be > 0, got {global_tpl_val}"})
        global_tpl_val = None
    explicit_turns_map, _, _ = _find_in_sources(sources, ("expected_turns", "turns_expected"),
                                              predicate=lambda v: isinstance(v, Mapping))
    for wid, wd in windings.items():
        raw = wd.get("_raw") or {}
        # connection from entry
        conn_val = raw.get("connection") if raw.get("connection") is not None else (
            raw.get("wiring") if raw.get("wiring") is not None else raw.get("topology")
        )
        if conn_val is not None:
            norm = _normalize_connection_value(conn_val)
            if norm is None:
                input_issues.append({"code": "INVALID_CONNECTION", "detail": f"winding {wid}: invalid connection {conn_val!r}"})
            else:
                wd["configured_connection"] = norm
                wd["connection_explicit"] = True
        # global scalar turns_per_layer applies if winding did not set one
        tpl_raw = raw.get("turns_per_layer")
        if tpl_raw is not None:
            tpl_val = _num(tpl_raw)
            if tpl_val is None or tpl_val <= 0:
                input_issues.append({"code": "INVALID_TURNS_PER_LAYER",
                                     "detail": f"winding {wid}: invalid turns_per_layer {tpl_raw!r}"})
            else:
                wd["turns_per_layer_expected"] = tpl_val
        elif global_tpl_val is not None:
            wd["turns_per_layer_expected"] = global_tpl_val
        # expected turns
        exp_turns = raw.get("expected_turns") if raw.get("expected_turns") is not None else raw.get("turns_expected")
        if exp_turns is None and isinstance(explicit_turns_map, Mapping):
            for key in (wid, wd.get("symbol"), wd.get("side_name"), wd.get("side_code")):
                if key in explicit_turns_map:
                    exp_turns = explicit_turns_map[key]
                    break
        if exp_turns is not None:
            if _num(exp_turns) is not None and float(exp_turns) > 0:
                wd["expected_turns"] = float(exp_turns)
            else:
                input_issues.append({"code": "INVALID_TURNS_PER_LAYER",
                                     "detail": f"winding {wid}: invalid expected_turns {exp_turns!r}"})
        # expected polarity / dot terminal
        pol = _parse_polarity_spec(raw, kind="winding")
        if pol["invalid"] or pol["conflict"]:
            input_issues.append({"code": "POLARITY_CONFLICT" if pol["conflict"] else "INVALID_POLARITY",
                                 "detail": f"winding {wid}: {pol['invalid_detail']}"})
        else:
            wd["expected_polarity"] = pol["polarity"] if pol["present"] else 1
            if pol.get("dot_terminal") == "B" or wd["expected_polarity"] == -1:
                wd["dot_terminal"] = "B"
            else:
                wd["dot_terminal"] = "A"
        for key, tkey in (("terminal_a", "terminal_a"), ("terminal_b", "terminal_b")):
            if isinstance(raw.get(key), str) and raw[key].strip():
                wd[tkey] = raw[key].strip()
        if isinstance(raw.get("center_net"), str) and raw["center_net"].strip():
            wd["center_net"] = raw["center_net"].strip()

    # apply shorthand connections (only if not explicitly set on the winding entry)
    for key, val in conn_shorthand.items():
        norm = _normalize_connection_value(val)
        if norm is None:
            input_issues.append({"code": "INVALID_CONNECTION", "detail": f"connections[{key!r}] invalid value {val!r}"})
            continue
        # resolve target windings
        targets = []
        code = _norm_side_code(key)
        if str(key) in windings:
            targets = [str(key)]
        elif str(key) in entry_by_symbol and entry_by_symbol[str(key)]["id"] in windings:
            targets = [entry_by_symbol[str(key)]["id"]]
        elif code and key in ("primary", "secondary", "P", "S", "p", "s", "pri", "sec"):
            targets = [wid for wid, wd in windings.items() if wd["side_code"] == code]
        elif key in ("P", "S", "A"):
            targets = [wid for wid, wd in windings.items() if wd["side_code"] == key]
        if not targets:
            input_issues.append({"code": "INVALID_CONNECTION", "detail": f"connections[{key!r}] does not match any winding"})
            continue
        for wid in targets:
            wd = windings[wid]
            if wd["connection_explicit"] and wd["configured_connection"] != norm:
                input_issues.append({
                    "code": "CONNECTION_CONFLICT",
                    "detail": f"winding {wid}: explicit connection {wd['configured_connection']!r} overridden by conflict "
                              f"with shorthand {norm!r}; keeping explicit winding setting",
                })
                continue
            wd["configured_connection"] = norm
            wd["connection_explicit"] = True

    # defaults for connection + assumptions
    for wid, wd in windings.items():
        if wd["configured_connection"] is None:
            default = _DEFAULT_CONNECTIONS.get(wd["side_code"], "series")
            wd["configured_connection"] = default
            wd["connection_explicit"] = False
            add_assumption(
                f"Default {wd['side_name']} connection '{default}' assumed for winding '{wid}' because wiring was not "
                "specified; a layer sequence string alone does not determine series/parallel connections.",
                f"DEFAULT_{wd['side_code']}_CONNECTION",
            )
        wd["connection"] = wd["configured_connection"]

    # ---- layer defaults & finalization
    _finalize_layer_fields(layers_raw, windings, input_issues, assumptions, assumption_codes)
    if layers_raw and len(layers_raw) > 16:
        assumptions.append(f"Extended layer stack: {len(layers_raw)} layers (>16) accepted.")

    # ---- physical layer values attached to layers
    physical = _resolve_physical_values(project, options, group_cfg, [ly.get("raw_spec", {}) for ly in layers_raw])
    for idx, ly in enumerate(layers_raw):
        pl = physical["per_layer"][idx] if idx < len(physical["per_layer"]) else {}
        ly["copper_thickness_m"] = pl.get("copper_thickness_m") if pl.get("copper_thickness_m") is not None else physical.get("copper_thickness_m")
        ly["copper_width_m"] = pl.get("copper_width_m") if pl.get("copper_width_m") is not None else physical.get("copper_width_m")

    # ---- centre tap & rectifier options
    ct_raw, _, _ = _find_in_sources(sources, ("center_tap", "centre_tap", "ct"))
    ct_request = _parse_center_tap_request(ct_raw)
    rect_raw, _, _ = _find_in_sources(sources, ("rectifier", "rectifier_type", "secondary_rectifier"))
    rectifier, rect_valid, _ = _parse_rectifier(rect_raw)
    if not rect_valid:
        input_issues.append({"code": "RECTIFIER_INVALID", "detail": f"invalid rectifier {rect_raw!r}"})
    if rectifier == "center-tap" and not ct_request["requested"]:
        # rectifier implies the requirement for a centre tap; record an explicit request so construction
        # can fail clearly with CENTER_TAP_MISSING if impossible, or build one if layers allow.
        # Per contract: rectifier=center-tap does NOT silently create a tap; missing CT is a FAIL check.
        pass
    expected_ratio_raw, _, _ = _find_in_sources(sources, ("expected_turns_ratio", "turns_ratio_expected", "turns_ratio"))
    expected_ratio = _parse_expected_ratio(expected_ratio_raw)

    # determine order-only (no explicit wiring at all) by scanning every config source
    wiring_explicit = False
    for src in sources:
        if isinstance(src, dict) and any(k in src and src[k] is not None for k in (
            "windings", "winding_configs", "winding_defs", "connections", "wiring", "interconnects",
            "explicit_connections", "winding_connections",
            "primary_connection", "primary_wiring", "secondary_connection", "secondary_wiring",
            "center_tap", "centre_tap", "ct",
        )):
            wiring_explicit = True
            break
    if any(ly.get("from_explicit_spec") for ly in layers_raw):
        wiring_explicit = True
    if seq is not None and not explicit_layers and not wiring_explicit:
        add_assumption(
            f"Layer sequence {seq!r} describes layer order only. Generated connections are a teaching default "
            "(1 turn per layer, primary series, secondary parallel, layers chained head-to-tail in stack order); "
            "they are NOT inferred from the sequence string. Provide explicit windings/connections/center_tap/"
            "rectifier options to define the real wiring.",
            "LAYER_SEQUENCE_ORDER_ONLY",
        )

    # ---- wiring
    wiring = _wire_group(
        layers_raw, windings, explicit_entries, ct_request, assumptions, assumption_codes,
        input_issues, net_prefix,
    )
    connections = wiring["connections"]
    for c in connections:
        c["group"] = group_id

    # update windings edges metadata & counts
    for wid, wd in windings.items():
        w_layers = [ly for ly in layers_raw if ly["winding_id"] == wid]
        wd["layer_names"] = [ly["name"] for ly in sorted(w_layers, key=lambda x: x["order"])]
        wd["layer_count"] = len(w_layers)
        wd["layer_turns_sum"] = sum(float(ly.get("turns_calc", 0.0)) for ly in w_layers)
        wd["side_name"] = _side_name(wd["side_code"])

    # ---- topology analysis
    topo = _analyze_topology(layers_raw, windings)
    # derived directions assigned to layers (respect explicit input for output comparison, use derived)
    for ly in layers_raw:
        d = topo["derived_directions"].get(ly["name"])
        ly["current_direction"] = int(d) if d in (-1, 1) else (int(ly.get("current_direction_input")) if ly.get("current_direction_input") in (-1, 1) else 1)

    # effective turns, polarity ok & counts into windings
    for wid, wd in windings.items():
        exp_pol = int(wd.get("expected_polarity", 1))
        w_layers = [ly for ly in layers_raw if ly["winding_id"] == wid]
        is_ct = bool(isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled"))
        if is_ct:
            ct = wd["center_tap"]
            sa, sb = ct.get("half_a_path_signed_turns"), ct.get("half_b_path_signed_turns")
            ok = all(s is not None and (abs(s) <= 1e-9 or (s > 0) == (exp_pol > 0)) for s in (sa, sb))
            ok = ok and all(int(ly.get("polarity", 1)) == exp_pol for ly in w_layers)
            wd["series_layers"] = 2
            wd["parallel_layers"] = 1
        else:
            signed = wd.get("path_signed_turns")
            ok = (signed is None) or abs(signed) <= 1e-9 or ((signed > 0) == (exp_pol > 0))
            ok = ok and all(int(ly.get("polarity", 1)) == exp_pol for ly in w_layers)
            n = len(w_layers)
            if wd.get("configured_connection") == "series":
                wd["series_layers"], wd["parallel_layers"] = n, 1
            elif wd.get("configured_connection") == "parallel":
                wd["series_layers"], wd["parallel_layers"] = 1, n
            else:
                wd["series_layers"] = None
                wd["parallel_layers"] = None
        wd["polarity_ok"] = bool(ok)
        wd["total_turns"] = wd.get("effective_turns")

    # shares
    unbalanced_wids = {f["winding_id"] for f in topo.get("parallel_findings", []) if f.get("winding_id")}
    _compute_layer_shares(layers_raw, windings, topo, unbalanced_wids)

    # ---- currents, MMF
    current_sources = _current_sources(project, options, group_cfg)
    currents = _resolve_currents(layers_raw, windings, current_sources)
    mmf = _build_mmf(layers_raw, windings, currents, topo["derived_directions"])

    # ---- Dowell
    dowell = _compute_dowell(layers_raw, windings, physical, currents, topo["derived_directions"], group_id)
    if dowell.get("status") == "UNVERIFIED":
        warnings_pre = ["DOWELL_UNVERIFIED: missing " + ", ".join(dowell.get("missing") or [])]
    else:
        warnings_pre = []

    # ---- legacy graph adapter applicability
    ct_any = any(isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled") for wd in windings.values())
    frac_any = any(ly.get("fractional") for ly in layers_raw)
    nonint_turns = any(
        not _is_number(ly.get("turns_calc")) or abs(float(ly.get("turns_calc")) - round(float(ly.get("turns_calc")))) > 1e-9
        or float(ly.get("turns_calc", 0.0)) < 1.0 for ly in layers_raw
    )
    custom_conn = any(wd.get("configured_connection") not in ("series", "parallel") for wd in windings.values())
    explicit_wired_any = any(wd.get("explicit_wired") for wd in windings.values())
    legacy_applicable = bool(layers_raw) and not ct_any and not frac_any and not nonint_turns and not custom_conn and not explicit_wired_any
    legacy_skip_reason = None
    if not legacy_applicable:
        reasons = []
        if ct_any:
            reasons.append("center tap is a 3-terminal topology outside ConnectionGraph's 2-terminal winding contract")
        if frac_any or nonint_turns:
            reasons.append("fractional or non-integer/multi-turn layers outside the integer >= 1 layer-edge contract")
        if custom_conn or explicit_wired_any:
            reasons.append("explicit/custom wiring is checked by the internal graph checker")
        legacy_skip_reason = "; ".join(reasons)
        if layers_raw:
            assumptions.append(
                "Existing planarmag.winding.graph.check_winding_graph was not applied: " + legacy_skip_reason + "."
            )
            assumption_codes.append("LEGACY_GRAPH_SKIPPED")

    legacy_check = _legacy_graph_check(layers_raw, windings, group_id) if legacy_applicable else None

    # ---- interlayer connection annotations
    for ly in layers_raw:
        start_conns = []
        end_conns = []
        for c in connections:
            pads = {c.get("pad_from"), c.get("pad_to")}
            if f"{ly['name']}.start" in pads:
                start_conns.append({"connection_id": c["id"], "type": c["type"], "kind": c["kind"], "net": c["net_from"]})
            if f"{ly['name']}.end" in pads:
                end_conns.append({"connection_id": c["id"], "type": c["type"], "kind": c["kind"], "net": c["net_to"]})
            elif c.get("layers") and ly["name"] in c["layers"] and c["kind"] == "parallel_tap":
                # tap involving multiple layers: attach if net matches
                if c["net_from"] == ly.get("start_net") and not any(x["connection_id"] == c["id"] for x in start_conns):
                    start_conns.append({"connection_id": c["id"], "type": c["type"], "kind": c["kind"], "net": c["net_from"]})
                if c["net_from"] == ly.get("end_net") and not any(x["connection_id"] == c["id"] for x in end_conns):
                    end_conns.append({"connection_id": c["id"], "type": c["type"], "kind": c["kind"], "net": c["net_from"]})
        ly["interlayer_connection"] = {
            "start": start_conns[0] if start_conns else None,
            "end": end_conns[0] if end_conns else None,
            "all_start": start_conns,
            "all_end": end_conns,
        }

    # ---- checks
    model_for_checks = {
        "layers": layers_raw,
        "windings": windings,
        "net_aliases": wiring["net_aliases"],
        "rectifier": rectifier,
        "rectifier_valid": rect_valid,
        "rectifier_raw": rect_raw,
        "ct_request": ct_request,
        "expected_turns_ratio": expected_ratio,
        "net_prefix": net_prefix,
    }
    checks, warnings, _ = _evaluate_checks(model_for_checks, topo, mmf, dowell, legacy_check, input_issues)
    warnings = warnings_pre + warnings
    # assumption / warning for fractional / CT extras
    if any(ly.get("fractional") for ly in layers_raw):
        add_assumption(
            "Fractional turns are flagged with fractional=True; their physical realization and geometry are UNVERIFIED "
            "assumptions, not a manufacturing-ready turn geometry.",
            "FRACTIONAL_TURNS_ASSUMPTION",
        )
    if not rect_valid:
        warnings.append(f"RECTIFIER_INVALID: {rect_raw!r} not recognised; treated as {rectifier!r}")

    # ---- output assembly
    layers_out = [_strip_layer_for_output(ly, group_id, len(layers_raw)) for ly in layers_raw]
    windings_out = {}
    for wid, wd in windings.items():
        item = _strip_winding_for_output(wd)
        item["name"] = wd.get("name") or wid
        item["side"] = wd.get("side_name") or _side_name(wd["side_code"])
        item["side_code"] = wd["side_code"]
        item["layer_count"] = len(wd.get("layer_names") or [])
        item["layer_turns_sum"] = wd.get("layer_turns_sum")
        item["total_turns"] = wd.get("effective_turns")
        windings_out[wid] = item
    equivalent = _build_equivalent(windings, layers_raw, topo, rectifier)
    coil = _build_coil_summary(layers_raw, windings, physical)

    status = "FAIL" if any(c["status"] == "FAIL" for c in checks) else (
        "PASS_WITH_WARNINGS" if any(c["status"] == "WARN" for c in checks) else "PASS"
    )
    ok = status != "FAIL"

    # order-only / explicit source tags
    source = {
        "layer_sequence": seq,
        "explicit_layers_provided": bool(explicit_layers),
        "explicit_wiring_provided": bool(wiring_explicit),
        "semantics": (
            "spps_order_only_teaching_default"
            if (seq is not None and not explicit_layers and not wiring_explicit)
            else ("explicit_layers_and_or_wiring" if layers_raw else "invalid")
        ),
        "assumption_codes": assumption_codes,
    }

    group = {
        "group_id": group_id,
        "name": group_name,
        "sequence": seq,
        "source": source,
        "layers": layers_out,
        "connections": connections,
        "windings": windings_out,
        "mmf": _jsonable(mmf),
        "equivalent": _jsonable(equivalent),
        "coil": _jsonable(coil),
        "dowell": _jsonable(dowell),
        "checks": checks,
        "warnings": warnings,
        "assumptions": assumptions,
        "assumption_codes": assumption_codes,
        "status": status,
        "ok": ok,
        "input_issues": input_issues,
        "net_aliases": wiring["net_aliases"],
        "legacy_applicable": legacy_applicable,
        "legacy_skip_reason": legacy_skip_reason,
        "rectifier": rectifier,
        "ct_request": _jsonable(ct_request),
        "expected_turns_ratio": expected_ratio,
        # internal metadata needed by validate_winding_design (serialized inside group output)
        "_internal_windings": {wid: {
            k: wd.get(k) for k in (
                "configured_connection", "expected_turns", "turns_per_layer_expected", "expected_polarity",
                "dot_terminal", "terminal_a", "terminal_b", "center_tap", "explicit_wired",
                "connection_explicit", "side_code", "side_name", "symbol", "id",
            )
        } for wid, wd in windings.items()},
    }
    return group


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def design_winding(project: dict, options: dict | None = None) -> dict:
    """Design a planar transformer winding stack, connections, MMF and checks.

    Parameters
    ----------
    project:
        Project dictionary.  Winding-relevant keys may live under
        ``project["winding"]``, ``project["winding_design"]`` or at the top
        level; physical parameters may also live under ``requirements``,
        ``operating_point``, ``geometry``, ``coil``, ``stackup`` etc.
    options:
        Explicit design options.  See ``docs/v1/winding_designer.md``.

    Returns
    -------
    dict
        JSON-serializable design with ``layers``, ``connections``, ``mmf``,
        ``equivalent``, ``checks``, ``warnings``, ``assumptions``, ``dowell``,
        ``coil``, ``groups`` and ``hardware_status="NOT_RELEASED"``.
    """
    if project is None:
        project = {}
    if not isinstance(project, dict):
        project = {}
    if options is None:
        options = {}
    if not isinstance(options, dict):
        options = {}

    groups_cfg = options.get("groups")
    if groups_cfg is None and isinstance(project.get("groups"), list):
        groups_cfg = project.get("groups")
    multi = isinstance(groups_cfg, list) and len(groups_cfg) > 0
    groups: list[dict[str, Any]] = []
    if multi:
        used_ids: set[str] = set()
        for idx, gcfg in enumerate(groups_cfg):
            gcfg = dict(gcfg) if isinstance(gcfg, dict) else {}
            gid = str(gcfg.get("group_id") or gcfg.get("id") or f"G{idx + 1}")
            base = gid
            n = 2
            while gid in used_ids:
                gid = f"{base}_{n}"
                n += 1
            used_ids.add(gid)
            gname = str(gcfg.get("name") or gid)
            group = _build_group(
                gcfg, project, options, group_id=gid, group_name=gname,
                net_prefix=f"{gid}:", multi_group=True,
            )
            groups.append(group)
    else:
        group = _build_group(
            None, project, options, group_id="G1", group_name="Winding group 1",
            net_prefix="", multi_group=False,
        )
        groups.append(group)

    # strip internal keys from serialized groups but keep validation metadata
    # (we keep '_internal_windings' accessible under a non-underscore key for transparency)
    serialized_groups = []
    for g in groups:
        g2 = dict(g)
        g2["winding_meta"] = g2.pop("_internal_windings", {})
        serialized_groups.append(g2)

    if not multi:
        g = serialized_groups[0]
        design = {
            "schema_version": SCHEMA_VERSION,
            "kind": "winding_design",
            "model_version": MODEL_VERSION,
            "status": g["status"],
            "ok": g["ok"],
            "hardware_status": HARDWARE_STATUS,
            "hardware": HARDWARE_STATUS,
            "sequence": g["sequence"],
            "layer_sequence": g["sequence"],
            "source": g["source"],
            "layers": g["layers"],
            "connections": g["connections"],
            "windings": g["windings"],
            "mmf": g["mmf"],
            "equivalent": g["equivalent"],
            "coil": g["coil"],
            "summary": g["coil"],
            "dowell": g["dowell"],
            "checks": g["checks"],
            "warnings": g["warnings"],
            "assumptions": g["assumptions"],
            "assumption_codes": g["assumption_codes"],
            "input_issues": g["input_issues"],
            "net_aliases": g["net_aliases"],
            "rectifier": g["rectifier"],
            "ct_request": g["ct_request"],
            "expected_turns_ratio": g["expected_turns_ratio"],
            "legacy_applicable": g["legacy_applicable"],
            "legacy_skip_reason": g["legacy_skip_reason"],
            "group_id": g["group_id"],
            "winding_meta": g["winding_meta"],
            "groups": [g],
            "provenance": {
                "source_kind": "CALCULATED",
                "source_ref": "planarmag.studio.winding_designer.design_winding",
                "version": MODEL_VERSION,
                "model_level": "L0_topology_plus_L1_Dowell_optional",
                "solver_invoked": False,
                "validation_status": "UNVALIDATED",
                "note": "Offline deterministic winding topology/MMF designer; hardware NOT_RELEASED.",
            },
        }
        design = _jsonable(design)
        return design

    # multi-group aggregation
    all_layers: list[dict[str, Any]] = []
    global_order = 0
    for g in serialized_groups:
        for ly in g["layers"]:
            global_order += 1
            copy = dict(ly)
            copy["group_order"] = ly["order"]
            copy["order"] = global_order
            copy["order_index"] = global_order - 1
            all_layers.append(copy)
    all_connections: list[dict[str, Any]] = []
    for g in serialized_groups:
        for c in g["connections"]:
            cc = dict(c)
            cc["id"] = f"{g['group_id']}:{c['id']}"
            all_connections.append(cc)
    windings_flat: dict[str, Any] = {}
    for g in serialized_groups:
        for wid, wd in g["windings"].items():
            item = dict(wd)
            item["group"] = g["group_id"]
            windings_flat[f"{g['group_id']}:{wid}"] = item
    checks_all: list[dict[str, Any]] = []
    for g in serialized_groups:
        for c in g["checks"]:
            cc = dict(c)
            cc["group"] = g["group_id"]
            checks_all.append(cc)
    warnings_all: list[str] = []
    assumptions_all: list[str] = []
    for g in serialized_groups:
        warnings_all.extend(f"[{g['group_id']}] {w}" for w in g["warnings"])
        assumptions_all.extend(f"[{g['group_id']}] {a}" for a in g["assumptions"])
    any_fail = any(g["status"] == "FAIL" for g in serialized_groups)
    any_warn = any(g["status"] == "PASS_WITH_WARNINGS" for g in serialized_groups)
    status = "FAIL" if any_fail else ("PASS_WITH_WARNINGS" if any_warn else "PASS")
    main = serialized_groups[0]
    mmf_top = dict(main["mmf"])
    mmf_top["by_group"] = {g["group_id"]: g["mmf"] for g in serialized_groups}
    dowell_statuses = {g["group_id"]: g["dowell"].get("status") for g in serialized_groups}
    if all(s == "COMPUTED" for s in dowell_statuses.values()):
        dowell_status = "COMPUTED"
    elif all(s in ("COMPUTED", "COMPUTED_CLASSICAL_ONLY") for s in dowell_statuses.values()):
        dowell_status = "COMPUTED_CLASSICAL_ONLY"
    elif any(s == "FAILED" for s in dowell_statuses.values()):
        dowell_status = "FAILED"
    else:
        dowell_status = "UNVERIFIED"
    design = {
        "schema_version": SCHEMA_VERSION,
        "kind": "winding_design",
        "model_version": MODEL_VERSION,
        "status": status,
        "ok": status != "FAIL",
        "hardware_status": HARDWARE_STATUS,
        "hardware": HARDWARE_STATUS,
        "sequence": None,
        "layer_sequence": None,
        "source": {
            "multi_group": True,
            "group_ids": [g["group_id"] for g in serialized_groups],
            "semantics": "multi_group_explicit",
        },
        "layers": all_layers,
        "connections": all_connections,
        "windings": windings_flat,
        "mmf": _jsonable(mmf_top),
        "equivalent": {
            "groups": {g["group_id"]: g["equivalent"] for g in serialized_groups},
            "primary": main["equivalent"].get("primary"),
            "secondary": main["equivalent"].get("secondary"),
            "turns_ratio": main["equivalent"].get("turns_ratio"),
            "note": "Multi-group design: per-transformer equivalent circuits are under 'groups'; top-level "
                    "primary/secondary mirror the first group for convenience.",
        },
        "coil": {
            "group_count": len(serialized_groups),
            "layer_count": len(all_layers),
            "groups": {g["group_id"]: g["coil"] for g in serialized_groups},
        },
        "summary": {
            "group_count": len(serialized_groups),
            "layer_count": len(all_layers),
            "groups": {g["group_id"]: g["coil"] for g in serialized_groups},
        },
        "dowell": {
            "status": dowell_status,
            "groups": {g["group_id"]: g["dowell"] for g in serialized_groups},
            "solver_invoked": False,
            "model_level": "L1_ANALYTICAL",
        },
        "checks": checks_all,
        "warnings": warnings_all,
        "assumptions": assumptions_all,
        "groups": serialized_groups,
        "provenance": {
            "source_kind": "CALCULATED",
            "source_ref": "planarmag.studio.winding_designer.design_winding",
            "version": MODEL_VERSION,
            "model_level": "L0_topology_plus_L1_Dowell_optional",
            "solver_invoked": False,
            "validation_status": "UNVALIDATED",
            "note": "Offline deterministic multi-group winding topology/MMF designer; hardware NOT_RELEASED.",
        },
    }
    return _jsonable(design)


# ---------------------------------------------------------------------------
# Validation of a serialized design
# ---------------------------------------------------------------------------


def _model_from_group_dict(group: Mapping[str, Any]) -> dict[str, Any]:
    """Reconstruct the checker model from a serialized group/design dict."""
    gid = str(group.get("group_id") or group.get("group") or "G1")
    raw_layers = [dict(ly) for ly in (group.get("layers") or [])]
    raw_layers.sort(key=lambda x: int(x.get("order", 0)))
    # renumber locally if global order was flattened (multi group)
    for idx, ly in enumerate(raw_layers):
        ly.setdefault("order", idx + 1)
        ly["side_code"] = ly.get("side") if ly.get("side") in ("P", "S", "A") else _norm_side_code(ly.get("side_code") or ly.get("side_name"))
        ly["turns"] = ly.get("turns")
        tval = ly.get("turns")
        valid = _is_number(tval) and float(tval) > 0
        ly["turns_valid"] = valid
        ly["turns_calc"] = float(tval) if valid else 0.0
        actual_frac = valid and abs(float(tval) - round(float(tval))) > 1e-9
        ly["fractional"] = bool(ly.get("fractional", actual_frac)) or actual_frac
        ly["fractional_requested"] = bool(ly.get("fractional_requested", False))
        ly["polarity"] = int(ly.get("polarity", 1)) if ly.get("polarity") in (-1, 1) else 1
        ly["polarity_valid"] = True
        ly["current_direction_input"] = ly.get("current_direction_input")
        ly["copper_thickness_m"] = ly.get("copper_thickness_m")
        ly["copper_width_m"] = ly.get("copper_width_m")
        ly["current_rms_a_input"] = ly.get("current_rms_a")
        ly["share_status"] = ly.get("share_status")
        ly["current_share"] = ly.get("current_share")
        ly["voltage_share"] = ly.get("voltage_share")

    # winding metadata: prefer winding_meta + windings output
    w_meta = group.get("winding_meta") or {}
    w_out = group.get("windings") or {}
    if isinstance(w_out, list):
        w_out = {w.get("id") or w.get("winding_id"): w for w in w_out if isinstance(w, Mapping)}
    if isinstance(w_meta, dict) and w_meta and all(isinstance(v, Mapping) and "id" not in v for v in w_meta.values()):
        # normal keyed meta
        pass
    windings: dict[str, dict[str, Any]] = {}
    # collect windings from layers too (in case windings were hand-edited)
    layer_wids = []
    for ly in raw_layers:
        wid = str(ly.get("winding_id") or ly.get("side_code") or "W")
        ly["winding_id"] = wid
        if wid not in layer_wids:
            layer_wids.append(wid)
    for wid in layer_wids:
        wo = w_out.get(wid) if isinstance(w_out, Mapping) else None
        wm = w_meta.get(wid) if isinstance(w_meta, Mapping) else None
        wo = dict(wo) if isinstance(wo, Mapping) else {}
        wm = dict(wm) if isinstance(wm, Mapping) else {}
        side_code = wo.get("side_code") or wm.get("side_code") or next(
            (ly["side_code"] for ly in raw_layers if ly["winding_id"] == wid), None
        )
        if side_code not in ("P", "S", "A"):
            side_code = _norm_side_code(wo.get("side") or wm.get("side") or side_code) or "A"
        ct = wo.get("center_tap") if wo.get("center_tap") is not None else wm.get("center_tap")
        windings[wid] = {
            "id": wid,
            "name": wo.get("name") or wid,
            "symbol": wo.get("symbol") or wid,
            "side_code": side_code,
            "side_name": _side_name(side_code),
            "configured_connection": (
                wo.get("configured_connection") if "configured_connection" in wo else wm.get("configured_connection")
            ),
            "connection_explicit": (
                wo.get("connection_explicit") if "connection_explicit" in wo else wm.get("connection_explicit", False)
            ),
            "connection": wo.get("connection") or wm.get("configured_connection"),
            "turns_per_layer_expected": (
                wo.get("turns_per_layer_expected") if "turns_per_layer_expected" in wo
                else wm.get("turns_per_layer_expected")
            ),
            "expected_turns": wo.get("expected_turns") if "expected_turns" in wo else wm.get("expected_turns"),
            "expected_polarity": wo.get("expected_polarity", wm.get("expected_polarity", 1)),
            "dot_terminal": wo.get("dot_terminal", wm.get("dot_terminal", "A")),
            "terminal_a": wo.get("terminal_a") or wm.get("terminal_a") or f"{wid}_A",
            "terminal_b": wo.get("terminal_b") or wm.get("terminal_b") or f"{wid}_B",
            "center_tap_requested": bool(wo.get("center_tap_requested", isinstance(ct, Mapping) and ct.get("enabled"))),
            "center_tap": dict(ct) if isinstance(ct, Mapping) else None,
            "layer_names": [ly["name"] for ly in raw_layers if ly["winding_id"] == wid],
            "explicit_wired": bool(wo.get("explicit_wired") if "explicit_wired" in wo else wm.get("explicit_wired", False)),
            "layer_count": len([ly for ly in raw_layers if ly["winding_id"] == wid]),
            "layer_turns_sum": sum(float(ly["turns_calc"]) for ly in raw_layers if ly["winding_id"] == wid),
        }
        if windings[wid]["configured_connection"] is None:
            windings[wid]["configured_connection"] = _DEFAULT_CONNECTIONS.get(side_code, "series")
        if not windings[wid]["connection"]:
            windings[wid]["connection"] = (
                "center-tap" if isinstance(ct, Mapping) and ct.get("enabled") else windings[wid]["configured_connection"]
            )
    # Any windings declared in windings output but with no layers (to catch empty winding)
    if isinstance(w_out, Mapping):
        for wid, wo in w_out.items():
            if wid not in windings and isinstance(wo, Mapping):
                side_code = wo.get("side_code") or _norm_side_code(wo.get("side")) or "A"
                windings[wid] = {
                    "id": wid, "name": wo.get("name") or wid, "symbol": wo.get("symbol") or wid,
                    "side_code": side_code, "side_name": _side_name(side_code),
                    "configured_connection": wo.get("configured_connection") or _DEFAULT_CONNECTIONS.get(side_code, "series"),
                    "connection_explicit": bool(wo.get("connection_explicit")),
                    "connection": wo.get("connection") or wo.get("configured_connection"),
                    "turns_per_layer_expected": wo.get("turns_per_layer_expected"),
                    "expected_turns": wo.get("expected_turns"),
                    "expected_polarity": wo.get("expected_polarity", 1),
                    "dot_terminal": wo.get("dot_terminal", "A"),
                    "terminal_a": wo.get("terminal_a") or f"{wid}_A",
                    "terminal_b": wo.get("terminal_b") or f"{wid}_B",
                    "center_tap_requested": bool(wo.get("center_tap_requested")),
                    "center_tap": dict(wo["center_tap"]) if isinstance(wo.get("center_tap"), Mapping) else None,
                    "layer_names": [], "explicit_wired": bool(wo.get("explicit_wired")),
                    "layer_count": 0, "layer_turns_sum": 0.0,
                }
    return {
        "group_id": gid,
        "layers": raw_layers,
        "windings": windings,
        "net_aliases": group.get("net_aliases") or {},
        "rectifier": group.get("rectifier") or "none",
        "rectifier_valid": not any(it.get("code") == "RECTIFIER_INVALID" for it in (group.get("input_issues") or []) if isinstance(it, Mapping)),
        "rectifier_raw": group.get("rectifier"),
        "ct_request": group.get("ct_request") or {},
        "expected_turns_ratio": group.get("expected_turns_ratio"),
        "input_issues": [dict(it) for it in (group.get("input_issues") or []) if isinstance(it, Mapping)],
        "legacy_applicable": bool(group.get("legacy_applicable", False)),
        "dowell": group.get("dowell") or {"status": "UNVERIFIED", "missing": ["dowell inputs"]},
    }


def validate_winding_design(design: dict) -> dict:
    """Re-run structural/connectivity/polarity/MMF checks on a serialized design.

    Dowell screening is carried over from ``design['dowell']`` (input parameters
    are not re-derived here); all topology/electrical checks are recomputed from
    the serialized layers and winding metadata, so tampering with layer turns,
    polarity, nets or direction is detected.
    """
    if not isinstance(design, Mapping):
        return {"ok": False, "status": "FAIL", "checks": [{
            "name": "legacy_connection_graph", "status": "PASS", "codes": [], "detail": "not applicable",
        }], "warnings": [], "assumptions": [], "error": "design must be a mapping"}
    groups_list = design.get("groups")
    single_group = not (isinstance(groups_list, list) and len(groups_list) > 1)
    if single_group:
        # top-level is authoritative for single group
        group_src = dict(design)
        group_src.setdefault("group_id", design.get("group_id", "G1"))
        if "winding_meta" not in group_src and isinstance(groups_list, list) and groups_list:
            g0 = groups_list[0]
            if isinstance(g0, Mapping):
                group_src["winding_meta"] = g0.get("winding_meta") or g0.get("_internal_windings")
        models = [_model_from_group_dict(group_src)]
    else:
        models = [_model_from_group_dict(g) for g in groups_list if isinstance(g, Mapping)]

    all_checks: list[dict[str, Any]] = []
    all_warnings: list[str] = []
    for model in models:
        layers = model["layers"]
        windings = model["windings"]
        # recompute derived directions & topology
        topo = _analyze_topology(layers, windings)
        for ly in layers:
            d = topo["derived_directions"].get(ly["name"])
            if d in (-1, 1):
                ly["current_direction"] = int(d)
        for wid, wd in windings.items():
            exp_pol = int(wd.get("expected_polarity", 1))
            w_layers = [ly for ly in layers if ly["winding_id"] == wid]
            is_ct = bool(isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled"))
            if is_ct:
                ct = wd["center_tap"]
                sa, sb = ct.get("half_a_path_signed_turns"), ct.get("half_b_path_signed_turns")
                ok = all(s is None or abs(s) <= 1e-9 or (s > 0) == (exp_pol > 0) for s in (sa, sb))
                ok = ok and all(int(ly.get("polarity", 1)) == exp_pol for ly in w_layers)
            else:
                signed = wd.get("path_signed_turns")
                ok = (signed is None) or abs(signed) <= 1e-9 or ((signed > 0) == (exp_pol > 0))
                ok = ok and all(int(ly.get("polarity", 1)) == exp_pol for ly in w_layers)
            wd["polarity_ok"] = bool(ok)
            wd["total_turns"] = wd.get("effective_turns")
        unbalanced = {f["winding_id"] for f in topo.get("parallel_findings", []) if f.get("winding_id")}
        _compute_layer_shares(layers, windings, topo, unbalanced)
        # currents/mmf re-derived from serialized layer current_rms_a if present, else normalized
        currents = _resolve_currents(layers, windings, [])
        mmf = _build_mmf(layers, windings, currents, topo["derived_directions"])
        legacy_check = None
        if model.get("legacy_applicable"):
            ct_any = any(isinstance(wd.get("center_tap"), dict) and wd["center_tap"].get("enabled") for wd in windings.values())
            frac_any = any(ly.get("fractional") for ly in layers)
            nonint = any(not _is_number(ly.get("turns_calc")) or abs(float(ly.get("turns_calc")) - round(float(ly.get("turns_calc")))) > 1e-9 or float(ly.get("turns_calc", 0)) < 1 for ly in layers)
            if layers and not ct_any and not frac_any and not nonint:
                legacy_check = _legacy_graph_check(layers, windings, model["group_id"])
        checks, warnings, _ = _evaluate_checks(model, topo, mmf, model.get("dowell"), legacy_check, model["input_issues"])
        all_checks.extend(checks)
        all_warnings.extend(warnings)

    status = "FAIL" if any(c["status"] == "FAIL" for c in all_checks) else (
        "PASS_WITH_WARNINGS" if any(c["status"] == "WARN" for c in all_checks) else "PASS"
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "winding_design_validation",
        "ok": status != "FAIL",
        "status": status,
        "checks": all_checks,
        "warnings": all_warnings,
        "group_count": len(models),
        "hardware_status": HARDWARE_STATUS,
        "note": "Recomputed structural/electrical checks from serialized layers; Dowell screening carried over from design.",
    }


def winding_to_table(design: dict) -> dict:
    """Return layer table ``{columns, rows}`` for a design (or group) dict."""
    if not isinstance(design, Mapping):
        return {"columns": [], "rows": [], "row_count": 0}
    layers = design.get("layers") or []
    columns = [
        "group", "order", "name", "side", "winding_id", "turns", "fractional",
        "start_net", "end_net", "current_direction", "polarity", "dot", "dot_net", "z_role",
        "current_share", "voltage_share", "share_status",
        "interlayer_start_type", "interlayer_end_type",
    ]
    rows: list[dict[str, Any]] = []
    for ly in layers:
        if not isinstance(ly, Mapping):
            continue
        ic = ly.get("interlayer_connection") or {}
        st = ic.get("start") if isinstance(ic, Mapping) else None
        en = ic.get("end") if isinstance(ic, Mapping) else None
        rows.append({
            "group": ly.get("group"),
            "order": ly.get("order"),
            "name": ly.get("name"),
            "side": ly.get("side"),
            "winding_id": ly.get("winding_id"),
            "turns": ly.get("turns"),
            "fractional": bool(ly.get("fractional")),
            "start_net": ly.get("start_net"),
            "end_net": ly.get("end_net"),
            "current_direction": ly.get("current_direction"),
            "polarity": ly.get("polarity"),
            "dot": ly.get("dot"),
            "dot_net": ly.get("dot_net"),
            "z_role": ly.get("z_role"),
            "current_share": ly.get("current_share"),
            "voltage_share": ly.get("voltage_share"),
            "share_status": ly.get("share_status"),
            "interlayer_start_type": st.get("type") if isinstance(st, Mapping) else None,
            "interlayer_end_type": en.get("type") if isinstance(en, Mapping) else None,
        })
    return _jsonable({"columns": columns, "rows": rows, "row_count": len(rows)})
