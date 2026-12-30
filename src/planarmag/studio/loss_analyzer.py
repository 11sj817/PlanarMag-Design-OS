"""Studio V1 loss analyzer: Dowell 1-D copper loss, harmonics, gap sensitivity and comparisons.

Public API
----------
``analyze_losses(project, operating=None) -> dict``
    Deterministic, offline loss analysis for one operating point.
``compare_loss_models``
    Alias of :func:`analyze_losses`.

The module is a *thin orchestration layer* over existing project engines:

* :func:`planarmag.solvers.dowell.engine.foil_layer_sequence_loss` for the
  layer-resolved 1-D foil diffusion model (preferred when every copper layer
  is one turn, currents close the magnetic window and geometry/currents are
  complete);
* :func:`planarmag.solvers.dowell.engine.dowell_foil_factor` and
  :func:`planarmag.solvers.dowell.engine.dowell_harmonic_loss` for the
  classical Dowell closed-form fallback / harmonic weighting;
* :func:`planarmag.analytical.conductor.copper_resistivity` for the copper
  temperature model;
* :func:`planarmag.analytical.core_loss.volumetric_loss_steinmetz` and
  :func:`planarmag.analytical.core_materials.steinmetz_loss_density` for the
  separate core-loss estimate.

No solver (FEMM/Maxwell/PLECS), RPC, network or git operation is invoked.
External comparisons are read-only against compact JSON/CSV artifacts already
present in the repository.  All physical designs remain ``NOT_RELEASED``.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from planarmag.analytical.conductor import copper_resistivity
from planarmag.analytical.core_loss import volumetric_loss_steinmetz
from planarmag.core.constants import (
    COPPER_ALPHA_20_PER_K,
    COPPER_RHO_20_OHM_M,
    MU_0_H_PER_M,
    REFERENCE_TEMP_C,
)
from planarmag.solvers.dowell.engine import (
    FoilLayer,
    dowell_foil_factor,
    dowell_harmonic_loss,
    foil_layer_sequence_loss,
)

__all__ = [
    "SCHEMA_VERSION",
    "MODEL_VERSION",
    "HARDWARE_STATUS",
    "REFERENCE_ROOT",
    "analyze_losses",
    "compare_loss_models",
]

SCHEMA_VERSION = "1.0.0"
MODEL_VERSION = "1.0.0"
HARDWARE_STATUS = "NOT_RELEASED"

PROJECT_ROOT = Path(__file__).resolve().parents[3]
# Patchable in tests; all reads below this root are read-only.
REFERENCE_ROOT = PROJECT_ROOT

_FEMM_V015_REL = Path("artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json")
_FEMM_V017_REL = Path("artifacts/data_factory/femm_ac_probe/multilayer_mesh_400k_v017.json")
_V016_REL = Path("artifacts/validation/dowell_vs_femm_multilayer_v016.json")
_PM020_FOIL_REL = Path("artifacts/experiments/PM020-20261229-01a2c024/foil")
_PM020_SCOPE_SOURCE = "PM020 foil comparison (20 x 5 x 0.5 mm, sigma 58 MS/m, 20 C reference)"
# PM020 foil coupon: length x width x thickness = 20 x 5 x 0.5 mm; verified
# against its stored dc_ohm = rho*L/(w*t) with rho = 1/58e6 ohm*m.
_PM020_LENGTH_M = 0.020
_PM020_WIDTH_M = 0.005
_PM020_THICKNESS_M = 0.0005
_PM020_RHO_OHM_M = 1.0 / 58.0e6
_TARGET_REFERENCE_FREQUENCIES_HZ = (100_000.0, 400_000.0)

_MISSING = object()

_LIMITATIONS: tuple[str, ...] = (
    "Dowell 1-D foil approximation (Dowell 1966): infinite-width foil, uniform "
    "linear material, purely tangential magnetic field, sinusoidal steady state "
    "at each analyzed harmonic frequency and a closed 1-D magnetic window; it "
    "excludes finite-width edges, layer ends, vias/pads/solder/terminations, "
    "air-gap fringing fields, 3-D current crowding, core interaction and "
    "temperature feedback.",
    "Finite-width edge effects, ends/vias/terminations and 3-D fields are NOT "
    "modeled; the existing 4-layer FEMM 2-D scan reports total F_R below the "
    "Dowell 1-D closed-window value (16-30% in the V0.1.6 reanalysis), so "
    "Dowell is not an exact loss predictor and these comparisons are not field "
    "validation.",
    "Layer-resolved 1-D analysis requires one turn per copper layer, equal "
    "parallel branch conventions and ampere-turn closure sum(I_layer/width)=0; "
    "when this convention, the layer count, turns or currents is not satisfied "
    "the analyzer falls back to classical block Dowell F_R and marks the result "
    "UNVERIFIED rather than silently assigning layer-resolved losses.",
    "Harmonics are weighted with Dowell F_R at each frequency h*f and a DC "
    "component is added separately; a spectrum/waveform is applied as a common "
    "normalized shape to all layers (different primary/secondary spectra and "
    "phase shifts are not modeled). Missing harmonic input defaults to a "
    "sinusoidal fundamental assumption, never an invented waveform.",
    "Core loss is kept separate from copper loss: it is classical sinusoidal "
    "Steinmetz only (explicit SI k/alpha/beta or an explicit read-only v013 "
    "material record), with no DC bias, iGSE, waveform, temperature feedback or "
    "core-shape factor; missing/out-of-domain core inputs remain UNVERIFIED.",
    "Classical Dowell has no air-gap parameter. A project gap_m alone is not "
    "used; the optional linear gap sensitivity in this module is only applied "
    "with an explicitly supplied source-backed parameter and remains an "
    "UNVERIFIED sensitivity, not a field-validated fringe correction. 3-D "
    "ends, vias, finite width and air-gap fringing require FEMM/Maxwell/"
    "experiment.",
    "External comparison rows are read-only existing L2 FEMM / L3 Maxwell "
    "artifacts (no solver, RPC or network call in this run); they cover only "
    "the stated coupon geometries/frequencies/meshes and are research "
    "comparisons, not surrogate training data, design rules or hardware "
    "validation.",
    "All outputs are research-only. Hardware is NOT_RELEASED; no result is "
    "fabrication-ready, insulation-qualified or safe to energize.",
)

_COMPARISON_DISCLAIMER = (
    "Read-only existing FEMM/Maxwell results compared against L1 Dowell "
    "analytical calculations; no solver was invoked and no field validation "
    "or design release is claimed."
)


# ---------------------------------------------------------------------------
# Validation and small generic helpers
# ---------------------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _unwrap_scalar(value: Any, name: str) -> Any:
    if isinstance(value, dict) and "value" in value:
        return value["value"]
    return value


def _req_real(name: str, value: Any) -> float:
    raw = _unwrap_scalar(value, name)
    if not _is_number(raw):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    try:
        number = float(raw)
    except OverflowError as exc:
        raise ValueError(f"{name} must be a finite real number, got {value!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    return number


def _req_positive(name: str, value: Any) -> float:
    number = _req_real(name, value)
    if not number > 0.0:
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")
    return number


def _req_nonnegative(name: str, value: Any) -> float:
    number = _req_real(name, value)
    if number < 0.0:
        raise ValueError(f"{name} must be a finite number >= 0, got {value!r}")
    return number


def _req_int_like(name: str, value: Any, minimum: int = 1) -> int:
    raw = _unwrap_scalar(value, name)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")
    if not math.isfinite(float(raw)):
        raise ValueError(f"{name} must be a finite integer >= {minimum}, got {value!r}")
    number = float(raw)
    if not number.is_integer() or number < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")
    return int(number)


def _req_bool(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {value!r}")
    return value


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _assert_all_finite(value: Any, path: str = "result") -> None:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains a non-finite number: {value!r}")
        return
    if isinstance(value, int):
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _assert_all_finite(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_all_finite(item, f"{path}[{index}]")
        return


def _rel_close(a: float, b: float, rel_tol: float) -> bool:
    return abs(a - b) <= rel_tol * max(abs(a), abs(b), 1e-300)


def _safe_sha256(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(65536), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def _reject_nonfinite_json(token: str) -> None:
    raise ValueError(f"non-finite JSON constant {token!r} is not allowed")


def _load_json_readonly(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle, parse_constant=_reject_nonfinite_json)


# ---------------------------------------------------------------------------
# Source lookup helpers
# ---------------------------------------------------------------------------


def _add_source(out: list[tuple[str, dict[str, Any]]], label: str, obj: Any) -> None:
    if isinstance(obj, dict) and all(obj is not existing[1] for existing in out):
        out.append((label, obj))


def _winding_sources(project: dict[str, Any], operating: dict[str, Any] | None) -> list[tuple[str, dict[str, Any]]]:
    """Ordered sources, highest priority first: operating overrides project."""
    out: list[tuple[str, dict[str, Any]]] = []
    if operating is not None:
        _add_source(out, "operating", operating)
        for key in ("winding", "winding_design"):
            _add_source(out, f"operating.{key}", operating.get(key))
        design = operating.get("design")
        if isinstance(design, dict):
            _add_source(out, "operating.design.winding", design.get("winding"))
            _add_source(out, "operating.design", design)
        _add_source(out, "operating.operating", operating.get("operating"))
        _add_source(out, "operating.operating_point", operating.get("operating_point"))
    for key in ("winding", "winding_design", "coil"):
        _add_source(out, f"project.{key}", project.get(key))
    design = project.get("design")
    if isinstance(design, dict):
        _add_source(out, "project.design.winding", design.get("winding"))
        _add_source(out, "project.design", design)
    for key in ("operating", "operating_point", "inputs", "parameters"):
        _add_source(out, f"project.{key}", project.get(key))
    _add_source(out, "project", project)
    return out


def _core_sources(project: dict[str, Any], operating: dict[str, Any] | None) -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    if operating is not None:
        _add_source(out, "operating", operating)
        _add_source(out, "operating.core", operating.get("core"))
        _add_source(out, "operating.operating", operating.get("operating"))
        _add_source(out, "operating.operating_point", operating.get("operating_point"))
    _add_source(out, "project.core", project.get("core"))
    design = project.get("design")
    if isinstance(design, dict):
        _add_source(out, "project.design.core", design.get("core"))
    for key in ("operating", "operating_point"):
        _add_source(out, f"project.{key}", project.get(key))
    _add_source(out, "project", project)
    return out


def _numeric_alias(
    sources: Sequence[tuple[str, dict[str, Any]]],
    specs: Sequence[tuple[str, float]],
    display_name: str,
    *,
    required: bool = False,
    constraint: str = "positive",
) -> tuple[float | None, str | None]:
    for label, src in sources:
        for key, factor in specs:
            if key not in src or src[key] is None:
                continue
            raw = _unwrap_scalar(src[key], f"{label}.{key}")
            value = _req_real(f"{label}.{key}", raw) * factor
            if constraint == "positive":
                if not value > 0.0:
                    raise ValueError(f"{label}.{key} must be a positive finite number, got {src[key]!r}")
            elif constraint == "nonnegative":
                if not value >= 0.0:
                    raise ValueError(f"{label}.{key} must be a finite number >= 0, got {src[key]!r}")
            elif constraint == "real":
                pass
            else:  # pragma: no cover - internal misuse
                raise ValueError(f"unknown constraint {constraint!r}")
            return float(value), f"{label}.{key}"
    if required:
        raise ValueError(f"missing required input: {display_name}")
    return None, None


def _int_alias(
    sources: Sequence[tuple[str, dict[str, Any]]],
    keys: Sequence[str],
    display_name: str,
    *,
    required: bool = False,
    minimum: int = 1,
) -> tuple[int | None, str | None]:
    for label, src in sources:
        for key in keys:
            if key not in src or src[key] is None:
                continue
            value = _req_int_like(f"{label}.{key}", src[key], minimum=minimum)
            return value, f"{label}.{key}"
    if required:
        raise ValueError(f"missing required input: {display_name}")
    return None, None


def _string_alias(
    sources: Sequence[tuple[str, dict[str, Any]]],
    keys: Sequence[str],
    display_name: str,
    *,
    allow_none: bool = True,
) -> tuple[str | None, str | None]:
    for label, src in sources:
        for key in keys:
            if key not in src or src[key] is None:
                continue
            raw = src[key]
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError(f"{label}.{key} must be a non-empty string, got {raw!r}")
            return raw.strip(), f"{label}.{key}"
    if not allow_none:
        raise ValueError(f"missing required input: {display_name}")
    return None, None


def _raw_alias(
    sources: Sequence[tuple[str, dict[str, Any]]],
    keys: Sequence[str],
) -> tuple[Any, str | None]:
    for label, src in sources:
        for key in keys:
            if key in src and src[key] is not None:
                return src[key], f"{label}.{key}"
    return _MISSING, None


# ---------------------------------------------------------------------------
# Layer sequence, turns and currents
# ---------------------------------------------------------------------------


def _norm_side_token(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip().upper()
    if not text:
        return None
    if text.startswith("+"):
        text = text[1:]
    elif text.startswith("-"):
        text = text[1:]
    if text.endswith("+") or text.endswith("-"):
        text = text[:-1]
    if text in ("P", "PRIMARY", "PRI", "PRIM", "原边", "一次", "初级"):
        return "P"
    if text in ("S", "SECONDARY", "SEC", "SECOND", "副边", "二次", "次级"):
        return "S"
    if re.fullmatch(r"PRI(?:MARY)?[0-9_]*", text):
        return "P"
    if re.fullmatch(r"SEC(?:ONDARY)?[0-9_]*", text):
        return "S"
    if re.fullmatch(r"P(?:_?[0-9]+)?", text):
        return "P"
    if re.fullmatch(r"S(?:_?[0-9]+)?", text):
        return "S"
    return None


def _parse_sequence_string(raw: str, path: str) -> list[dict[str, Any]]:
    text = raw.strip()
    if not text:
        raise ValueError(f"{path} must not be empty")
    repeat = 1
    match = re.search(r"(?:[×xX*]\s*(\d+))\s*$", text)
    if match:
        repeat = _req_int_like(f"{path} repeat count", int(match.group(1)), minimum=1)
        text = text[: match.start()].strip()
        if not text:
            raise ValueError(f"{path}: invalid repeated layer sequence {raw!r}")
        if repeat > 128:
            raise ValueError(f"{path}: repeat count too large: {repeat}")
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
        if not text:
            raise ValueError(f"{path} must not be empty")

    # Compact form (SPPS, PSPS...) after ignoring separators.
    compact = re.sub(r"[\s,;|/\-_]+", "", text).upper()
    tokens: list[dict[str, Any]] = []
    if compact and all(ch in ("P", "S") for ch in compact):
        for ch in compact:
            tokens.append({"side": ch, "layer_id": None})
    else:
        parts = [part for part in re.split(r"[\s,;|/\-]+", text) if part]
        if not parts:
            raise ValueError(f"{path}: invalid empty layer sequence {raw!r}")
        for part in parts:
            side = _norm_side_token(part)
            if side is None:
                raise ValueError(
                    f"{path}: unknown layer token {part!r}; expected P/S (e.g. SPPS, PSPS, 'SPPS x 2')"
                )
            # Keep explicit P1/S1 style ids when supplied.
            explicit_id = part if re.fullmatch(r"[PpSs][0-9]+", part) else None
            tokens.append({"side": side, "layer_id": explicit_id})
    if repeat > 1:
        tokens = tokens * repeat
    if not tokens:
        raise ValueError(f"{path}: layer sequence has no tokens")
    if len(tokens) > 128:
        raise ValueError(f"{path}: layer count {len(tokens)} exceeds supported maximum 128")
    return tokens


def _parse_layers(
    winding_sources: Sequence[tuple[str, dict[str, Any]]],
    warnings: list[str],
) -> dict[str, Any]:
    sequence_raw, sequence_path = _raw_alias(
        winding_sources,
        (
            "layer_sequence",
            "layers_sequence",
            "winding_layer_sequence",
            "layer_order",
            "layer_roles",
            "layer_stack",
            "sequence",
            "stack",
        ),
    )
    explicit_raw, explicit_path = _raw_alias(
        winding_sources,
        ("layer_specs", "explicit_layers", "layer_list"),
    )
    layers_value = _MISSING
    layers_value_path = None
    for label, src in winding_sources:
        if isinstance(src.get("layers"), list):
            layers_value = src["layers"]
            layers_value_path = f"{label}.layers"
            break
    if explicit_raw is _MISSING and isinstance(layers_value, list):
        explicit_raw = layers_value
        explicit_path = layers_value_path

    parsed: list[dict[str, Any]] = []
    tokens: list[dict[str, Any]] = []
    if explicit_raw is not _MISSING:
        if not isinstance(explicit_raw, (list, tuple)) or not explicit_raw:
            raise ValueError(f"{explicit_path or 'layers'} must be a non-empty list")
        for index, item in enumerate(explicit_raw):
            loc = f"{explicit_path or 'layers'}[{index}]"
            if isinstance(item, str):
                side = _norm_side_token(item)
                if side is None:
                    raise ValueError(f"{loc}: unknown layer token {item!r}")
                parsed.append(
                    {
                        "side": side,
                        "layer_id": None,
                        "turns": None,
                        "current_raw": None,
                        "direction": None,
                        "explicit": True,
                    }
                )
                tokens.append({"side": side, "layer_id": None})
            elif isinstance(item, dict):
                side_raw = item.get("side", item.get("winding_side", item.get("side_code")))
                if side_raw is None:
                    side_raw = item.get("role", item.get("winding", item.get("type")))
                side = _norm_side_token(side_raw)
                if side is None:
                    # Try id / name prefix.
                    id_hint = item.get("layer_id", item.get("id", item.get("name", item.get("label"))))
                    side = _norm_side_token(id_hint)
                if side is None:
                    raise ValueError(f"{loc}: cannot determine P/S side from {item!r}")
                layer_id_raw = item.get("layer_id", item.get("id", item.get("name", item.get("label"))))
                layer_id = None
                if layer_id_raw is not None:
                    if not isinstance(layer_id_raw, str) or not layer_id_raw.strip():
                        raise ValueError(f"{loc}.layer_id must be a non-empty string, got {layer_id_raw!r}")
                    layer_id = layer_id_raw.strip()
                turns = None
                if item.get("turns") is not None:
                    turns = _req_int_like(f"{loc}.turns", item.get("turns"), minimum=1)
                elif item.get("turns_per_layer") is not None:
                    turns = _req_int_like(f"{loc}.turns_per_layer", item.get("turns_per_layer"), minimum=1)
                current_raw = None
                if item.get("current_rms_a") is not None:
                    current_raw = _req_real(f"{loc}.current_rms_a", item.get("current_rms_a"))
                elif item.get("current_a") is not None:
                    current_raw = _req_real(f"{loc}.current_a", item.get("current_a"))
                direction = None
                dir_raw = item.get("current_direction", item.get("direction", item.get("sign")))
                if dir_raw is not None:
                    direction = _parse_direction(f"{loc}.direction", dir_raw)
                parsed.append(
                    {
                        "side": side,
                        "layer_id": layer_id,
                        "turns": turns,
                        "current_raw": current_raw,
                        "direction": direction,
                        "explicit": True,
                    }
                )
                tokens.append({"side": side, "layer_id": layer_id})
            else:
                raise ValueError(f"{loc}: layer entry must be a string or object, got {type(item).__name__}")
        if isinstance(sequence_raw, str):
            seq_tokens = _parse_sequence_string(sequence_raw, sequence_path or "layer_sequence")
            explicit_sides = [layer["side"] for layer in parsed]
            seq_sides = [token["side"] for token in seq_tokens]
            if explicit_sides != seq_sides:
                raise ValueError(
                    f"{explicit_path or 'layers'} side order {''.join(explicit_sides)} conflicts with "
                    f"{sequence_path or 'layer_sequence'} side order {''.join(seq_sides)}"
                )
    elif isinstance(sequence_raw, str):
        tokens = _parse_sequence_string(sequence_raw, sequence_path or "layer_sequence")
    elif sequence_raw is not _MISSING and sequence_raw is not None:
        raise ValueError(f"{sequence_path or 'layer_sequence'} must be a string or list of layers")
    else:
        warnings.append(
            "No layer sequence / explicit layer list supplied; layer-resolved 1-D model cannot be used "
            "(classical fallback or UNVERIFIED)."
        )

    if tokens:
        counts = {"P": 0, "S": 0}
        used_ids: set[str] = set()
        for idx, token in enumerate(tokens):
            side = token["side"]
            counts[side] += 1
            generated = f"{side}{counts[side]}"
            lid = token.get("layer_id") or generated
            if lid in used_ids:
                if token.get("layer_id"):
                    raise ValueError(f"duplicate layer id {lid!r}")
                suffix = 2
                base = lid
                while f"{base}_{suffix}" in used_ids:
                    suffix += 1
                lid = f"{base}_{suffix}"
            used_ids.add(lid)
            if idx < len(parsed):
                parsed[idx]["layer_id"] = parsed[idx]["layer_id"] or lid
                parsed[idx]["side"] = parsed[idx]["side"] or side
            else:
                parsed.append(
                    {
                        "side": side,
                        "layer_id": lid,
                        "turns": None,
                        "current_raw": None,
                        "direction": None,
                        "explicit": False,
                    }
                )
    # Ensure every parsed layer has a unique id in stack order.
    counts = {"P": 0, "S": 0}
    seen_ids: set[str] = set()
    for idx, layer in enumerate(parsed):
        side = layer["side"]
        counts[side] += 1
        if not layer.get("layer_id"):
            lid = f"{side}{counts[side]}"
            while lid in seen_ids:
                lid += "_x"
            layer["layer_id"] = lid
        if layer["layer_id"] in seen_ids:
            raise ValueError(f"duplicate layer id {layer['layer_id']!r}")
        seen_ids.add(layer["layer_id"])
        layer["order"] = idx + 1

    layer_count_value = _MISSING
    layer_count_path = None
    for label, src in winding_sources:
        for key in ("layer_count", "num_layers", "n_layers"):
            if key in src and src[key] is not None:
                layer_count_value = src[key]
                layer_count_path = f"{label}.{key}"
                break
        if layer_count_value is not _MISSING:
            break
        if isinstance(src.get("layers"), (int, float)) and not isinstance(src.get("layers"), bool):
            layer_count_value = src["layers"]
            layer_count_path = f"{label}.layers"
            break
    layer_count_input = None
    if layer_count_value is not _MISSING:
        layer_count_input = _req_int_like(layer_count_path or "layer_count", layer_count_value, minimum=1)
        if layer_count_input > 128:
            raise ValueError(f"{layer_count_path}: layer count {layer_count_input} exceeds supported maximum 128")
        if parsed and len(parsed) != layer_count_input:
            raise ValueError(
                f"layer count mismatch: {layer_count_path}={layer_count_input} but sequence/list has {len(parsed)} layers"
            )

    if parsed:
        sides = [layer["side"] for layer in parsed]
        runs = 1 + sum(1 for a, b in zip(sides, sides[1:]) if a != b)
        if len(sides) >= 2 and all(a != b for a, b in zip(sides, sides[1:])):
            topology = "interleaved"
        elif runs <= 2:
            topology = "block"
        else:
            topology = "partial"
        sequence_display = "".join(sides)
    else:
        topology = "unknown"
        sequence_display = None

    return {
        "layers": parsed,
        "layer_count": len(parsed) if parsed else layer_count_input,
        "layer_count_input": layer_count_input,
        "sequence": sequence_display,
        "topology": topology,
        "sequence_supplied": bool(parsed),
    }


def _parse_direction(name: str, raw: Any) -> int:
    if isinstance(raw, bool):
        return 1 if raw else -1
    if _is_number(raw):
        value = _req_real(name, raw)
        if value in (-1.0, 1.0):
            return int(value)
        raise ValueError(f"{name} must be +1 or -1, got {raw!r}")
    if isinstance(raw, str):
        text = raw.strip().lower()
        if text in ("+1", "1", "+", "positive", "normal", "forward", "fwd", "start", "a"):
            return 1
        if text in ("-1", "-", "negative", "reverse", "rev", "end", "b"):
            return -1
    raise ValueError(f"{name} must be +1 or -1 (or forward/reverse), got {raw!r}")


def _normalize_id_key(raw: Any) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "", str(raw)).upper()


def _side_keys(sources: Sequence[tuple[str, dict[str, Any]]], side: str) -> list[dict[str, Any]]:
    """Return nested ``windings`` P/S sub-dicts, highest priority first."""
    out: list[dict[str, Any]] = []
    for _label, src in sources:
        nested = src.get("windings")
        if not isinstance(nested, dict):
            continue
        for key, value in nested.items():
            if isinstance(value, dict) and _norm_side_token(key) == side:
                if all(value is not existing for existing in out):
                    out.append(value)
    return out


def _resolve_turns(
    winding_sources: Sequence[tuple[str, dict[str, Any]]],
    layers: list[dict[str, Any]],
    warnings: list[str],
    assumptions: list[str],
) -> dict[str, Any]:
    n = len(layers)
    turn_overrides: dict[int, tuple[int, str]] = {}
    for idx, layer in enumerate(layers):
        if layer.get("turns") is not None:
            turn_overrides[idx] = (int(layer["turns"]), "layer_spec")

    # Top-level turns_per_layer scalar / list / mapping.
    tpl_raw, tpl_path = _raw_alias(
        winding_sources,
        ("turns_per_layer", "turns_per_layer_list"),
    )
    if tpl_raw is not _MISSING and isinstance(tpl_raw, dict):
        norm_map = {_normalize_id_key(k): v for k, v in tpl_raw.items()}
        side_map = {
            _norm_side_token(k): v
            for k, v in tpl_raw.items()
            if _norm_side_token(k) in ("P", "S")
        }
        if side_map and len(side_map) == len(tpl_raw):
            for idx, layer in enumerate(layers):
                if idx not in turn_overrides and layer["side"] in side_map:
                    value = _req_int_like(f"{tpl_path}.{layer['side']}", side_map[layer["side"]], minimum=1)
                    turn_overrides[idx] = (value, str(tpl_path))
        else:
            matched = 0
            for idx, layer in enumerate(layers):
                if idx in turn_overrides:
                    continue
                keys = [_normalize_id_key(layer["layer_id"]), _normalize_id_key(f"L{idx + 1}")]
                for key in keys:
                    if key in norm_map:
                        value = _req_int_like(f"{tpl_path}.{layer['layer_id']}", norm_map[key], minimum=1)
                        turn_overrides[idx] = (value, str(tpl_path))
                        matched += 1
                        break
            matched_existing = sum(1 for k in norm_map if k in {_normalize_id_key(x["layer_id"]) for x in layers})
            if norm_map and matched_existing == 0:
                raise ValueError(
                    f"{tpl_path} keys {list(tpl_raw)} do not match layer ids "
                    f"{[x['layer_id'] for x in layers]}"
                )
    elif tpl_raw is not _MISSING and isinstance(tpl_raw, (list, tuple)):
        if len(tpl_raw) != n:
            raise ValueError(f"{tpl_path} list length {len(tpl_raw)} does not match layer count {n}")
        for idx, value in enumerate(tpl_raw):
            if idx not in turn_overrides:
                turn_overrides[idx] = (_req_int_like(f"{tpl_path}[{idx}]", value, minimum=1), str(tpl_path))
    elif tpl_raw is not _MISSING:
        value = _req_int_like(str(tpl_path), tpl_raw, minimum=1)
        for idx in range(n):
            turn_overrides.setdefault(idx, (value, str(tpl_path)))

    # Nested windings.P / windings.S entries.
    for side in ("P", "S"):
        sub_dicts = _side_keys(winding_sources, side)
        for sub in sub_dicts:
            if sub.get("turns_per_layer") is not None:
                raw = sub["turns_per_layer"]
                labels = [idx for idx, layer in enumerate(layers) if layer["side"] == side]
                if isinstance(raw, dict):
                    norm_map = {_normalize_id_key(k): v for k, v in raw.items()}
                    for idx in labels:
                        if idx in turn_overrides:
                            continue
                        key = _normalize_id_key(layers[idx]["layer_id"])
                        if key in norm_map:
                            turn_overrides[idx] = (
                                _req_int_like(f"windings.{side}.turns_per_layer.{layers[idx]['layer_id']}", norm_map[key], minimum=1),
                                f"windings.{side}.turns_per_layer",
                            )
                        else:
                            raise ValueError(f"windings.{side}.turns_per_layer keys do not match layer ids")
                elif isinstance(raw, (list, tuple)):
                    if len(raw) != len(labels):
                        raise ValueError(
                            f"windings.{side}.turns_per_layer length {len(raw)} does not match {len(labels)} layers"
                        )
                    for pos, idx in enumerate(labels):
                        turn_overrides.setdefault(
                            idx,
                            (_req_int_like(f"windings.{side}.turns_per_layer[{pos}]", raw[pos], minimum=1), f"windings.{side}.turns_per_layer"),
                        )
                else:
                    value = _req_int_like(f"windings.{side}.turns_per_layer", raw, minimum=1)
                    for idx in labels:
                        turn_overrides.setdefault(idx, (value, f"windings.{side}.turns_per_layer"))

    # Total turns per winding and parallel counts.
    totals: dict[str, int | None] = {}
    total_sources: dict[str, str | None] = {}
    parallels: dict[str, int | None] = {}
    parallel_sources: dict[str, str | None] = {}
    for side in ("P", "S"):
        if side == "P":
            total_keys = ("primary_turns", "primary_turns_total", "n_primary_turns", "n_p")
            parallel_keys = ("parallel_primary", "primary_parallel", "p_primary", "primary_parallel_branches")
        else:
            total_keys = ("secondary_turns", "secondary_turns_total", "n_secondary_turns", "n_s")
            parallel_keys = ("parallel_secondary", "secondary_parallel", "p_secondary", "secondary_parallel_branches")
        total, total_src = _int_alias(winding_sources, total_keys, f"{side} turns", minimum=1)
        for sub in _side_keys(winding_sources, side):
            if total is None:
                for key in ("expected_turns", "total_turns", "turns_total"):
                    if sub.get(key) is not None:
                        total = _req_int_like(f"windings.{side}.{key}", sub[key], minimum=1)
                        total_src = f"windings.{side}.{key}"
                        break
        parallel, parallel_src = _int_alias(winding_sources, parallel_keys, f"{side} parallel", minimum=1)
        for sub in _side_keys(winding_sources, side):
            if parallel is None:
                for key in ("parallel", "parallel_count", "branches"):
                    if sub.get(key) is not None:
                        parallel = _req_int_like(f"windings.{side}.{key}", sub[key], minimum=1)
                        parallel_src = f"windings.{side}.{key}"
                        break
        totals[side] = total
        total_sources[side] = total_src
        parallels[side] = parallel
        parallel_sources[side] = parallel_src

    turns_by_layer: list[int | None] = [turn_overrides.get(i, (None, None))[0] for i in range(n)]
    turns_sources: list[str | None] = [turn_overrides.get(i, (None, None))[1] for i in range(n)]
    resolved_parallel: dict[str, int | None] = dict(parallels)
    reasons: list[str] = []
    side_summary: dict[str, dict[str, Any]] = {}
    for side in ("P", "S"):
        indices = [i for i, layer in enumerate(layers) if layer["side"] == side]
        if not indices:
            side_summary[side] = {"layer_count": 0, "turns_total": totals[side], "parallel": resolved_parallel[side]}
            continue
        n_side = len(indices)
        total = totals[side]
        parallel = resolved_parallel[side]
        missing_idx = [i for i in indices if turns_by_layer[i] is None]
        if missing_idx:
            if total is not None and parallel is not None:
                numerator = total * parallel
                if numerator % n_side != 0:
                    reasons.append(
                        f"{side} winding: total_turns({total}) * parallel({parallel}) is not divisible by "
                        f"{n_side} layers; cannot assign integer turns per layer"
                    )
                else:
                    value = numerator // n_side
                    for i in missing_idx:
                        turns_by_layer[i] = value
                        turns_sources[i] = "derived_total_turns_parallel"
            elif total is not None and parallel is None:
                if total % n_side == 0:
                    value = total // n_side
                    resolved_parallel[side] = 1
                    parallel_sources[side] = "inferred_series_branch"
                    for i in missing_idx:
                        turns_by_layer[i] = value
                        turns_sources[i] = "derived_total_turns"
                elif n_side % total == 0:
                    resolved_parallel[side] = n_side // total
                    parallel_sources[side] = "inferred_parallel_branches"
                    for i in missing_idx:
                        turns_by_layer[i] = 1
                        turns_sources[i] = "inferred_one_turn_per_layer"
                else:
                    reasons.append(
                        f"{side} winding: cannot resolve integer turns-per-layer / parallel branches from "
                        f"total_turns={total} and {n_side} layers"
                    )
            else:
                for i in missing_idx:
                    turns_by_layer[i] = 1
                    turns_sources[i] = "assumed_one_turn_per_layer"
                if parallel is None:
                    resolved_parallel[side] = 1
                    parallel_sources[side] = "assumed_one_parallel_branch"
                assumptions.append(
                    f"{side} winding turns per layer not supplied; assumed 1 turn per layer "
                    f"and parallel={resolved_parallel[side]} for layer-resolved applicability screening."
                )
        # Validate any turns_per_layer values resolved.
        for i in indices:
            if turns_by_layer[i] is not None and turns_by_layer[i] < 1:
                raise ValueError(f"turns per layer must be >= 1, got {turns_by_layer[i]!r}")
        if all(turns_by_layer[i] is not None for i in indices):
            tpl_sum = sum(int(turns_by_layer[i]) for i in indices)  # type: ignore[arg-type]
            if total is not None and resolved_parallel[side] is not None:
                expected_sum = total * int(resolved_parallel[side])
                if tpl_sum != expected_sum:
                    reasons.append(
                        f"{side} winding: sum(turns_per_layer)={tpl_sum} != total_turns*parallel="
                        f"{total}*{resolved_parallel[side]}={expected_sum}"
                    )
        side_summary[side] = {
            "layer_count": n_side,
            "turns_total": total,
            "turns_total_source": total_sources[side],
            "parallel": resolved_parallel[side],
            "parallel_source": parallel_sources[side],
            "turns_per_layer": [turns_by_layer[i] for i in indices],
        }
        multi = [layers[i]["layer_id"] for i in indices if turns_by_layer[i] not in (None, 1)]
        if multi:
            reasons.append(
                f"{side} winding layers {multi} have turns_per_layer != 1; "
                "foil_layer_sequence_loss contract expects one turn per copper layer"
            )
        if not missing_idx and turns_by_layer[indices[0]] == 1 and total is not None and resolved_parallel[side] is not None:
            if n_side != total * int(resolved_parallel[side]):
                reasons.append(
                    f"{side} winding: {n_side} layers != total_turns({total}) * parallel({resolved_parallel[side]})"
                )
    if not any(layer["side"] == "P" for layer in layers) or not any(layer["side"] == "S" for layer in layers):
        if layers:
            reasons.append("layer stack must contain both P and S sides for ampere-turn closure")
    return {
        "turns_by_layer": turns_by_layer,
        "turns_sources": turns_sources,
        "totals": totals,
        "parallels": resolved_parallel,
        "side_summary": side_summary,
        "reasons": _dedupe(reasons),
    }


def _currents_from_mapping(
    raw: Any,
    layers: list[dict[str, Any]],
    path: str,
    name: str,
    *,
    numeric: bool = True,
) -> dict[int, Any] | None:
    n = len(layers)
    if n == 0:
        return None
    result: dict[int, Any] = {}

    def _value(key: str, value: Any) -> Any:
        if numeric:
            return _req_real(key, value)
        return value

    if isinstance(raw, dict):
        norm_map = {_normalize_id_key(k): v for k, v in raw.items()}
        side_map = {_norm_side_token(k): v for k, v in raw.items() if _norm_side_token(k) in ("P", "S")}
        if side_map and len(side_map) == len(raw) and all(not isinstance(v, (list, tuple, dict)) for v in side_map.values()):
            for idx, layer in enumerate(layers):
                if layer["side"] not in side_map:
                    return None
                result[idx] = _value(f"{path}.{layer['side']}", side_map[layer["side"]])
            return result
        matched = 0
        for idx, layer in enumerate(layers):
            keys = [_normalize_id_key(layer["layer_id"]), _normalize_id_key(f"L{idx + 1}")]
            for key in keys:
                if key in norm_map:
                    result[idx] = _value(f"{path}.{layer['layer_id']}", norm_map[key])
                    matched += 1
                    break
        if matched == n:
            return result
        if matched == 0:
            return None
        raise ValueError(f"{path} does not provide a value for every layer ({matched}/{n} matched)")
    if isinstance(raw, (list, tuple)):
        if len(raw) != n:
            raise ValueError(f"{path} list length {len(raw)} does not match layer count {n}")
        for idx, value in enumerate(raw):
            result[idx] = _value(f"{path}[{idx}]", value)
        return result
    if isinstance(raw, dict):
        return None
    value = _value(path, raw)
    for idx in range(n):
        result[idx] = value
    return result


def _resolve_currents(
    winding_sources: Sequence[tuple[str, dict[str, Any]]],
    layers: list[dict[str, Any]],
    turn_info: dict[str, Any],
    warnings: list[str],
    assumptions: list[str],
) -> dict[str, Any]:
    n = len(layers)
    # Per-layer current overrides from explicit layer specs.
    current_by_idx: dict[int, float] = {}
    direction_by_idx: dict[int, int] = {}
    for idx, layer in enumerate(layers):
        if layer.get("current_raw") is not None:
            current_by_idx[idx] = _req_real(f"layer[{idx}].current_rms_a", layer["current_raw"])
        if layer.get("direction") is not None:
            direction_by_idx[idx] = _parse_direction(f"layer[{idx}].direction", layer["direction"])

    current_raw, current_path = _raw_alias(
        winding_sources,
        ("layer_currents_a", "layer_current_a", "layer_rms_currents_a", "currents_a"),
    )
    explicit_layer_currents_complete = False
    if current_raw is not _MISSING:
        parsed_currents = _currents_from_mapping(current_raw, layers, str(current_path), "layer currents")
        if parsed_currents is None:
            warnings.append(
                f"{current_path} keys do not match layer ids {[layer['layer_id'] for layer in layers]}; "
                "explicit per-layer currents ignored."
            )
        else:
            for idx, value in parsed_currents.items():
                current_by_idx.setdefault(idx, value)
    if n and len(current_by_idx) == n:
        explicit_layer_currents_complete = True
    elif current_by_idx:
        warnings.append(
            f"Incomplete explicit per-layer currents ({len(current_by_idx)}/{n} layers); ignored for layer-resolved solve."
        )

    direction_raw, direction_path = _raw_alias(
        winding_sources,
        ("current_direction", "layer_current_direction", "layer_directions", "current_directions"),
    )
    if direction_raw is not _MISSING:
        parsed_dirs = _currents_from_mapping(
            direction_raw, layers, str(direction_path), "current direction", numeric=False
        )
        if parsed_dirs is not None:
            for idx, value in parsed_dirs.items():
                direction_by_idx.setdefault(idx, _parse_direction(f"{direction_path}[{idx}]", value))
        else:
            warnings.append(
                f"{direction_path} keys do not match layer ids; current-direction mapping ignored for unmatched layers."
            )

    # Terminal RMS currents.
    primary_current, primary_cur_src = _numeric_alias(
        winding_sources,
        (
            ("primary_current_rms_a", 1.0),
            ("primary_rms_current_a", 1.0),
            ("i_primary_rms_a", 1.0),
            ("primary_current_a", 1.0),
            ("primary_load_rms_a", 1.0),
            ("ip_rms_a", 1.0),
            ("i_p_rms_a", 1.0),
        ),
        "primary_current_rms_a",
        constraint="positive",
    )
    secondary_current, secondary_cur_src = _numeric_alias(
        winding_sources,
        (
            ("secondary_current_rms_a", 1.0),
            ("secondary_rms_current_a", 1.0),
            ("i_secondary_rms_a", 1.0),
            ("secondary_current_a", 1.0),
            ("secondary_load_rms_a", 1.0),
            ("is_rms_a", 1.0),
            ("i_s_rms_a", 1.0),
        ),
        "secondary_current_rms_a",
        constraint="positive",
    )
    winding_currents_raw, winding_cur_path = _raw_alias(
        winding_sources,
        ("winding_currents_a", "winding_rms_currents_a"),
    )
    if isinstance(winding_currents_raw, dict):
        for key, value in winding_currents_raw.items():
            if value is None:
                continue
            side = _norm_side_token(key)
            if side == "P" and primary_current is None:
                primary_current = _req_positive(f"{winding_cur_path}.{key}", value)
                primary_cur_src = f"{winding_cur_path}.{key}"
            elif side == "S" and secondary_current is None:
                secondary_current = _req_positive(f"{winding_cur_path}.{key}", value)
                secondary_cur_src = f"{winding_cur_path}.{key}"

    totals = turn_info["totals"]
    derived_terminal = False
    if primary_current is not None and secondary_current is None:
        if totals.get("P") is not None and totals.get("S") is not None:
            secondary_current = primary_current * totals["P"] / totals["S"]
            secondary_cur_src = "derived_from_ideal_ampere_turn_balance"
            derived_terminal = True
            assumptions.append(
                "secondary_current_rms_a missing; derived from primary current and ideal ampere-turn balance Np*Ip = Ns*Is."
            )
            warnings.append("Secondary RMS current derived from primary current and turns ratio (ideal transformer assumption).")
    elif secondary_current is not None and primary_current is None:
        if totals.get("P") is not None and totals.get("S") is not None:
            primary_current = secondary_current * totals["S"] / totals["P"]
            primary_cur_src = "derived_from_ideal_ampere_turn_balance"
            derived_terminal = True
            assumptions.append(
                "primary_current_rms_a missing; derived from secondary current and ideal ampere-turn balance Np*Ip = Ns*Is."
            )
            warnings.append("Primary RMS current derived from secondary current and turns ratio (ideal transformer assumption).")

    signed_currents: list[float] | None = None
    current_source: str | None = None
    if explicit_layer_currents_complete:
        signed: list[float] = []
        for idx in range(n):
            raw = current_by_idx[idx]
            if raw == 0.0:
                raise ValueError(f"layer {layers[idx]['layer_id']!r} current must be non-zero, got {raw!r}")
            if idx in direction_by_idx:
                signed.append(raw * direction_by_idx[idx])
            elif raw < 0.0:
                signed.append(raw)
            else:
                default_sign = 1 if layers[idx]["side"] == "P" else -1
                signed.append(raw * default_sign)
        if not any(idx in direction_by_idx for idx in range(n)) and all(current_by_idx[i] > 0 for i in range(n)):
            assumptions.append(
                "Per-layer current directions omitted; applied transformer convention P=+1, S=-1 to positive layer current magnitudes."
            )
        signed_currents = signed
        current_source = "explicit_layer_currents"
    elif primary_current is not None and secondary_current is not None and n:
        signed = []
        missing_parallel = False
        for idx, layer in enumerate(layers):
            side = layer["side"]
            current_side = primary_current if side == "P" else secondary_current
            parallel = turn_info["parallels"].get(side)
            if parallel is None:
                parallel = 1
                missing_parallel = True
            magnitude = current_side / int(parallel)
            sign = direction_by_idx.get(idx, 1 if side == "P" else -1)
            signed.append(magnitude * sign)
        if missing_parallel:
            assumptions.append("Parallel branch count missing for a winding; assumed parallel=1 when splitting terminal RMS current.")
        signed_currents = signed
        current_source = "winding_terminal_rms_currents"

    closure_reason: str | None = None
    if signed_currents is not None:
        scale = sum(abs(value) for value in signed_currents)
        net = math.fsum(signed_currents)
        if abs(net) > 1e-9 * max(scale, 1e-300) + 1e-12:
            closure_reason = (
                f"signed layer currents do not close ampere turns: sum(I_layer)={net:.6g} A "
                f"(sum|I|={scale:.6g} A); layer-resolved model requires sum(I_layer/width)=0"
            )
    elif n:
        closure_reason = "missing per-layer or primary/secondary RMS currents"

    return {
        "layer_currents": signed_currents,
        "layer_current_source": current_source,
        "primary_current_rms_a": primary_current,
        "primary_current_source": primary_cur_src,
        "secondary_current_rms_a": secondary_current,
        "secondary_current_source": secondary_cur_src,
        "terminal_current_derived": derived_terminal,
        "directions": [direction_by_idx.get(i) for i in range(n)] if n else [],
        "closure_reason": closure_reason,
        "explicit_currents_raw": current_by_idx,
    }


# ---------------------------------------------------------------------------
# Copper loss model
# ---------------------------------------------------------------------------


def _resolve_copper_rho(
    winding_sources: Sequence[tuple[str, dict[str, Any]]],
    warnings: list[str],
    assumptions: list[str],
) -> tuple[float, float | None, str]:
    """Resolve copper rho with operating-source precedence.

    Sources are scanned in priority order; inside one source an explicit
    resistivity wins over conductivity, which wins over temperature.  Thus an
    ``operating`` temperature override is not shadowed by a project-level
    explicit resistivity, while a project value is still used when operating
    supplies none.
    """
    rho_keys = (
        ("copper_resistivity_ohm_m", 1.0),
        ("resistivity_ohm_m", 1.0),
        ("rho_ohm_m", 1.0),
        ("rho_cu_ohm_m", 1.0),
    )
    sigma_keys = (
        ("sigma_s_m", 1.0),
        ("conductivity_s_m", 1.0),
        ("sigma_s_per_m", 1.0),
        ("copper_sigma_s_m", 1.0),
        ("sigma_s_per_meter", 1.0),
    )
    temp_keys = (
        ("copper_temperature_c", 1.0),
        ("winding_temperature_c", 1.0),
        ("copper_temp_c", 1.0),
        ("temperature_c", 1.0),
        ("temperature_deg_c", 1.0),
    )
    for label, src in winding_sources:
        for key, factor in rho_keys:
            if key in src and src[key] is not None:
                raw = _unwrap_scalar(src[key], f"{label}.{key}")
                rho = _req_positive(f"{label}.{key}", raw) * factor
                return float(rho), None, f"{label}.{key} (explicit resistivity)"
        for key, factor in sigma_keys:
            if key in src and src[key] is not None:
                raw = _unwrap_scalar(src[key], f"{label}.{key}")
                sigma = _req_positive(f"{label}.{key}", raw) * factor
                return 1.0 / float(sigma), None, f"{label}.{key} (rho = 1/sigma)"
        for key, factor in temp_keys:
            if key in src and src[key] is not None:
                raw = _unwrap_scalar(src[key], f"{label}.{key}")
                temp = _req_real(f"{label}.{key}", raw) * factor
                rho = copper_resistivity(float(temp))
                return float(rho), float(temp), f"{label}.{key} via copper_resistivity(T)"
    rho = float(COPPER_RHO_20_OHM_M)
    assumptions.append(
        "Neither copper conductivity/resistivity nor winding temperature supplied; used "
        f"COPPER_RHO_20_OHM_M={COPPER_RHO_20_OHM_M} ohm*m at 20 degC."
    )
    warnings.append("Copper conductivity/temperature missing; assumed copper rho at 20 degC.")
    return rho, REFERENCE_TEMP_C, "assumed_copper_rho_20C"


def _row_runtime_fields(
    layer: dict[str, Any],
    thickness_m: float | None,
    width_m: float | None,
    length_m: float | None,
    rho: float | None,
) -> dict[str, Any]:
    turns = layer.get("turns")
    r_per_m = None
    r_turn = None
    r_dc = None
    if rho is not None and thickness_m is not None and width_m is not None:
        r_per_m = rho / (width_m * thickness_m)
        if length_m is not None:
            r_turn = r_per_m * length_m
            if turns is not None:
                r_dc = r_turn * turns
    return {
        "order": layer.get("order"),
        "layer_id": layer.get("layer_id"),
        "side": layer.get("side"),
        "role": {"P": "primary", "S": "secondary"}.get(layer.get("side"), "unknown"),
        "turns": turns,
        "turns_source": layer.get("turns_source"),
        "thickness_m": thickness_m,
        "width_m": width_m,
        "length_m": length_m,
        "i_rms_a": layer.get("current_signed"),
        "r_dc_ohm_per_m": r_per_m,
        "r_dc_per_turn_ohm": r_turn,
        "r_dc_ohm": r_dc,
        "r_ac_ohm": None,
        "h_bottom_a_per_m": None,
        "h_top_a_per_m": None,
        "p_dc_w_per_m": None,
        "p_total_w_per_m": None,
        "p_dc_w": None,
        "p_total_w": None,
        "p_ac_excess_w": None,
        "f_r": None,
        "loss_share": None,
        "method": "uncomputed",
    }


def _compute_copper_loss(
    frequency_hz: float | None,
    thickness_m: float | None,
    width_m: float | None,
    mean_turn_length_m: float | None,
    rho: float | None,
    layers: list[dict[str, Any]],
    turn_info: dict[str, Any],
    current_info: dict[str, Any],
    layer_parse: dict[str, Any],
    warnings: list[str],
    assumptions: list[str],
) -> dict[str, Any]:
    n = len(layers)
    currents = current_info["layer_currents"]
    reasons: list[str] = []
    if not layers:
        reasons.append("layer sequence/list missing or empty")
    elif not layer_parse.get("sequence_supplied"):
        reasons.append("layer sequence not supplied")
    if layer_parse.get("sequence_supplied") and not any(l["side"] == "P" for l in layers):
        reasons.append("no primary (P) layers in sequence")
    if layer_parse.get("sequence_supplied") and not any(l["side"] == "S" for l in layers):
        reasons.append("no secondary (S) layers in sequence")
    reasons.extend(turn_info.get("reasons") or [])
    if currents is None:
        reasons.append(current_info.get("closure_reason") or "missing layer currents")
    elif current_info.get("closure_reason"):
        # Only count the non-closure reason here; missing currents already handled.
        cr = current_info["closure_reason"]
        if "do not close" in cr:
            reasons.append(cr)
    # Re-check closure including width (engine uses sheet current I/width).
    closure_reason = None
    if currents is not None and width_m is not None:
        k_values = [value / width_m for value in currents]
        net_k = math.fsum(k_values)
        scale_k = math.fsum(abs(k) for k in k_values)
        tolerance = max(1e-6, 1e-9 * scale_k)
        if abs(net_k) > tolerance:
            closure_reason = (
                f"signed layer sheet currents do not close the magnetic window: "
                f"sum(I_layer/width)={net_k:.6g} A/m (tolerance {tolerance:.3g} A/m)"
            )
            reasons.append(closure_reason)
    layer_applicable = bool(layers) and not reasons
    # Attach resolved turns/currents to layer records for row output.
    for idx, layer in enumerate(layers):
        layer["turns"] = turn_info["turns_by_layer"][idx]
        layer["turns_source"] = turn_info["turns_sources"][idx]
        if currents is not None:
            layer["current_signed"] = currents[idx]
        else:
            layer["current_signed"] = None

    can_f_r = bool(
        frequency_hz is not None
        and frequency_hz > 0
        and thickness_m is not None
        and thickness_m > 0
        and width_m is not None
        and width_m > 0
        and rho is not None
        and rho > 0
    )
    missing_for_copper: list[str] = []
    if frequency_hz is None:
        missing_for_copper.append("frequency_hz")
    if thickness_m is None:
        missing_for_copper.append("copper_thickness_m")
    if width_m is None:
        missing_for_copper.append("copper_width_m")
    if mean_turn_length_m is None:
        missing_for_copper.append("mean_turn_length_m")

    layer_rows: list[dict[str, Any]] = []
    primary_used = False
    fallback_reason = None
    f_r_total: float | None = None
    p_dc_total_w: float | None = None
    p_total_w: float | None = None
    p_dc_per_m: float | None = None
    p_total_per_m: float | None = None
    model_method = "unavailable"
    m_classical: int | None = None

    if layer_applicable and can_f_r:
        try:
            foil_layers = [
                FoilLayer(
                    layer_id=str(layer["layer_id"]),
                    thickness_m=float(thickness_m),
                    width_m=float(width_m),
                    current_rms_a=float(currents[idx]),
                )
                for idx, layer in enumerate(layers)
            ]
            engine_result = foil_layer_sequence_loss(foil_layers, float(frequency_hz), rho_ohm_m=float(rho), mu_r=1.0)
            layer_rows = []
            for idx, (layer, engine_row) in enumerate(zip(layers, engine_result["layers"])):
                row = _row_runtime_fields(layer, thickness_m, width_m, mean_turn_length_m, rho)
                p_dc_m = float(engine_row["p_dc_w_per_m"])
                p_total_m = float(engine_row["p_ac_w_per_m"])
                f_r_layer = float(engine_row["f_r"])
                row.update(
                    {
                        "i_rms_a": float(engine_row["i_rms_a"]),
                        "h_bottom_a_per_m": float(engine_row["h_bottom_a_per_m"]),
                        "h_top_a_per_m": float(engine_row["h_top_a_per_m"]),
                        "p_dc_w_per_m": p_dc_m,
                        "p_total_w_per_m": p_total_m,
                        "p_dc_w": p_dc_m * mean_turn_length_m if mean_turn_length_m is not None else None,
                        "p_total_w": p_total_m * mean_turn_length_m if mean_turn_length_m is not None else None,
                        "f_r": f_r_layer,
                        "r_ac_ohm": row["r_dc_ohm"] * f_r_layer if row["r_dc_ohm"] is not None else None,
                        "method": "layer_resolved",
                    }
                )
                if row["p_total_w"] is not None and row["p_dc_w"] is not None:
                    row["p_ac_excess_w"] = row["p_total_w"] - row["p_dc_w"]
                layer_rows.append(row)
            f_r_total = float(engine_result["f_r_total"])
            p_dc_per_m = float(engine_result["total_p_dc_w_per_m"])
            p_total_per_m = float(engine_result["total_p_ac_w_per_m"])
            if mean_turn_length_m is not None:
                p_dc_total_w = p_dc_per_m * mean_turn_length_m
                p_total_w = p_total_per_m * mean_turn_length_m
            model_method = "layer_resolved"
            primary_used = True
        except (ValueError, OverflowError, ZeroDivisionError) as exc:
            fallback_reason = f"layer-resolved Dowell call failed: {exc}"
            warnings.append(fallback_reason + "; falling back to classical Dowell F_R.")
            layer_applicable = False
            layer_rows = []
    elif reasons:
        fallback_reason = "; ".join(_dedupe(reasons))

    if not primary_used:
        # Classical closed-form fallback (block of m identical layers).
        m_classical = len(layers) if layers else layer_parse.get("layer_count")
        if m_classical is not None and m_classical >= 1 and can_f_r:
            f_r_total = float(
                dowell_foil_factor(
                    float(thickness_m),
                    float(frequency_hz),
                    m_layers=int(m_classical),
                    rho_ohm_m=float(rho),
                    mu_r=1.0,
                )
            )
            model_method = "classical_fallback"
            if fallback_reason:
                warnings.append(f"Classical Dowell fallback (UNVERIFIED): {fallback_reason}")
            else:
                warnings.append(
                    "Classical Dowell fallback (UNVERIFIED): layer-resolved 1-D convention not satisfied."
                )
            # Per-layer DC loss when currents/turns are known; otherwise rows show available data only.
            if layers:
                layer_rows = []
                total_pdc_rows = 0.0
                rows_pdc_complete = True
                for idx, layer in enumerate(layers):
                    row = _row_runtime_fields(layer, thickness_m, width_m, mean_turn_length_m, rho)
                    row["method"] = "classical_block_fallback_not_layer_resolved"
                    if (
                        row["i_rms_a"] is not None
                        and row["r_dc_ohm"] is not None
                    ):
                        pdc = float(row["i_rms_a"]) ** 2 * float(row["r_dc_ohm"])
                        row["p_dc_w"] = pdc
                        total_pdc_rows += pdc
                    else:
                        rows_pdc_complete = False
                    layer_rows.append(row)
                if rows_pdc_complete and layers:
                    p_dc_total_w = total_pdc_rows
            # Else winding-level formula if explicit per-layer data incomplete.
            if p_dc_total_w is None and mean_turn_length_m is not None and can_f_r:
                ip = current_info.get("primary_current_rms_a")
                is_ = current_info.get("secondary_current_rms_a")
                np_ = turn_info["totals"].get("P")
                ns_ = turn_info["totals"].get("S")
                pp_ = turn_info["parallels"].get("P")
                ps_ = turn_info["parallels"].get("S")
                if None not in (ip, is_, np_, ns_) and pp_ and ps_:
                    r_per_turn = float(rho) * mean_turn_length_m / (float(width_m) * float(thickness_m))
                    p_dc_total_w = (
                        float(np_) * float(ip) ** 2 * r_per_turn / float(pp_)
                        + float(ns_) * float(is_) ** 2 * r_per_turn / float(ps_)
                    )
                    assumptions.append(
                        "Classical fallback DC copper loss computed from terminal RMS currents and winding turns/parallel counts."
                    )
            if p_dc_total_w is not None:
                p_total_w = f_r_total * p_dc_total_w
                p_dc_per_m = p_dc_total_w / mean_turn_length_m if mean_turn_length_m else None
                p_total_per_m = p_total_w / mean_turn_length_m if mean_turn_length_m else None
                if layer_rows:
                    for row in layer_rows:
                        if row["p_dc_w"] is not None:
                            row["p_dc_w_per_m"] = row["p_dc_w"] / mean_turn_length_m
                            row["p_total_w_per_m"] = row["p_dc_w_per_m"] * f_r_total
                            # Per-layer total is not resolved in classical fallback; keep p_total_w None.
            else:
                p_total_w = None
        else:
            model_method = "unavailable"
            if not can_f_r:
                warnings.append(
                    "Copper Dowell F_R unavailable (UNVERIFIED): missing/invalid "
                    + ", ".join(missing_for_copper or ["frequency_hz", "copper_thickness_m", "copper_width_m"])
                )
            else:
                warnings.append("Copper Dowell model unavailable (UNVERIFIED): missing valid layer count.")

    # If no parsed layers but fallback computed, emit generic layer rows for display.
    if not layer_rows and m_classical:
        for idx in range(int(m_classical)):
            layer_rows.append(
                {
                    "order": idx + 1,
                    "layer_id": f"L{idx + 1}",
                    "side": None,
                    "role": "unknown",
                    "turns": None,
                    "turns_source": None,
                    "thickness_m": thickness_m,
                    "width_m": width_m,
                    "length_m": mean_turn_length_m,
                    "i_rms_a": None,
                    "r_dc_ohm_per_m": (rho / (width_m * thickness_m)) if (rho is not None and width_m and thickness_m) else None,
                    "r_dc_per_turn_ohm": (rho * mean_turn_length_m / (width_m * thickness_m)) if (rho is not None and width_m and thickness_m and mean_turn_length_m is not None) else None,
                    "r_dc_ohm": None,
                    "r_ac_ohm": None,
                    "h_bottom_a_per_m": None,
                    "h_top_a_per_m": None,
                    "p_dc_w_per_m": None,
                    "p_total_w_per_m": None,
                    "p_dc_w": None,
                    "p_total_w": None,
                    "p_ac_excess_w": None,
                    "f_r": None,
                    "loss_share": None,
                    "method": "classical_block_fallback_not_layer_resolved",
                }
            )

    # Shares for layer-resolved rows.
    if p_total_w is not None and p_total_w > 0:
        for row in layer_rows:
            if row.get("p_total_w") is not None:
                row["loss_share"] = float(row["p_total_w"]) / p_total_w

    # Effective resistance referred to primary RMS current when available, else max |I_layer|.
    i_ref = None
    i_ref_source = None
    if current_info.get("primary_current_rms_a") is not None:
        i_ref = float(current_info["primary_current_rms_a"])
        i_ref_source = current_info.get("primary_current_source") or "primary_current_rms_a"
    elif currents is not None and currents:
        i_ref = max(abs(x) for x in currents)
        i_ref_source = "max_abs_layer_current_a"
    r_dc_eff = p_dc_total_w / i_ref**2 if (p_dc_total_w is not None and i_ref) else None
    r_ac_eff = p_total_w / i_ref**2 if (p_total_w is not None and i_ref) else None
    r_dc_per_m = rho / (width_m * thickness_m) if (rho is not None and width_m and thickness_m) else None
    r_dc_per_turn = r_dc_per_m * mean_turn_length_m if (r_dc_per_m is not None and mean_turn_length_m is not None) else None

    # Status for the copper part.
    if model_method == "layer_resolved" and f_r_total is not None:
        if p_total_w is None:
            copper_status = "UNVERIFIED"
            if mean_turn_length_m is None:
                warnings.append("mean_turn_length_m missing; layer-resolved F_R and per-metre loss computed, total copper Pcu in W is UNVERIFIED.")
        else:
            copper_status = "VALID"
    elif model_method == "classical_fallback" and f_r_total is not None:
        copper_status = "UNVERIFIED"
    else:
        copper_status = "UNVERIFIED"

    return {
        "layer_rows": layer_rows,
        "f_r_total": f_r_total,
        "p_dc_total_w": p_dc_total_w,
        "p_total_w": p_total_w,
        "p_dc_w_per_m": p_dc_per_m,
        "p_total_w_per_m": p_total_per_m,
        "r_dc_ohm_per_m": r_dc_per_m,
        "r_dc_per_turn_ohm": r_dc_per_turn,
        "i_ref_a": i_ref,
        "i_ref_source": i_ref_source,
        "r_dc_effective_ohm": r_dc_eff,
        "r_ac_effective_ohm": r_ac_eff,
        "model_method": model_method,
        "layer_resolved_used": primary_used,
        "layer_resolved_applicable": bool(layer_applicable),
        "fallback_reason": fallback_reason,
        "m_classical": m_classical,
        "copper_status": copper_status,
        "closure_reason": closure_reason,
        "reasons": _dedupe(reasons),
        "missing_for_copper": missing_for_copper,
    }


# ---------------------------------------------------------------------------
# Core loss (separate from copper)
# ---------------------------------------------------------------------------


def _core_loss(
    core_sources: Sequence[tuple[str, dict[str, Any]]],
    frequency_hz: float | None,
    warnings: list[str],
    assumptions: list[str],
) -> dict[str, Any]:
    material, material_src = _string_alias(
        core_sources,
        ("material", "core_material"),
        "core material",
        allow_none=True,
    )
    record_id, record_src = _string_alias(
        core_sources,
        ("record_id", "steinmetz_record_id"),
        "core record_id",
        allow_none=True,
    )
    ve_m3, ve_src = _numeric_alias(
        core_sources,
        (
            ("ve_m3", 1.0),
            ("volume_m3", 1.0),
            ("core_volume_m3", 1.0),
            ("ve_cm3", 1.0e-6),
            ("volume_mm3", 1.0e-9),
        ),
        "core volume",
        constraint="positive",
    )
    b_pk_t, b_src = _numeric_alias(
        core_sources,
        (
            ("b_pk_t", 1.0),
            ("b_peak_t", 1.0),
            ("b_pk", 1.0),
            ("b_peak", 1.0),
        ),
        "core B_pk",
        constraint="nonnegative",
    )
    if b_pk_t is None:
        delta_b, delta_src = _numeric_alias(
            core_sources,
            (("delta_b_t", 1.0), ("b_pp_t", 1.0)),
            "core DeltaB",
            constraint="nonnegative",
        )
        if delta_b is not None:
            b_pk_t = 0.5 * delta_b
            b_src = f"{delta_src}/2"
    core_temp, temp_src = _numeric_alias(
        core_sources,
        (
            ("core_temperature_c", 1.0),
            ("core_temp_c", 1.0),
            ("temperature_c", 1.0),
            ("temp_c", 1.0),
            ("steinmetz_temperature_c", 1.0),
        ),
        "core temperature",
        constraint="real",
    )
    # Explicit nested Steinmetz parameters.
    stz_obj = None
    stz_path = None
    for label, src in core_sources:
        for key in ("steinmetz", "steinmetz_parameters"):
            if isinstance(src.get(key), dict):
                stz_obj = src[key]
                stz_path = f"{label}.{key}"
                break
        if stz_obj is not None:
            break
    k = alpha = beta = None
    stz_missing: list[str] = []
    if stz_obj is not None:
        for field in ("k", "steinmetz_k"):
            if field in stz_obj and stz_obj[field] is not None:
                k = _req_positive(f"{stz_path}.{field}", stz_obj[field])
                break
        for field in ("alpha", "steinmetz_alpha"):
            if field in stz_obj and stz_obj[field] is not None:
                alpha = _req_positive(f"{stz_path}.{field}", stz_obj[field])
                break
        for field in ("beta", "steinmetz_beta"):
            if field in stz_obj and stz_obj[field] is not None:
                beta = _req_positive(f"{stz_path}.{field}", stz_obj[field])
                break
        for name, val in (("k", k), ("alpha", alpha), ("beta", beta)):
            if val is None:
                stz_missing.append(name)
        unit_note = stz_obj.get("unit_note")
        if isinstance(unit_note, str) and unit_note.strip():
            low = unit_note.lower()
            if any(tok in low for tok in ("khz", "mhz", "mt", "mw/cm", "kw/m")):
                raise ValueError(f"{stz_path}.unit_note indicates non-SI Steinmetz units: {unit_note!r}")
    else:
        k, k_src = _numeric_alias(core_sources, (("steinmetz_k", 1.0),), "steinmetz_k", constraint="positive")
        alpha, a_src = _numeric_alias(core_sources, (("steinmetz_alpha", 1.0),), "steinmetz_alpha", constraint="positive")
        beta, b_src2 = _numeric_alias(core_sources, (("steinmetz_beta", 1.0),), "steinmetz_beta", constraint="positive")
        # Also accept flat k/alpha/beta inside explicit core blocks (e.g. project.core.k).
        if k is None or alpha is None or beta is None:
            for label, src in core_sources:
                if not label.endswith(".core"):
                    continue
                if k is None and src.get("k") is not None:
                    k = _req_positive(f"{label}.k", src["k"])
                    k_src = f"{label}.k"
                if alpha is None and src.get("alpha") is not None:
                    alpha = _req_positive(f"{label}.alpha", src["alpha"])
                    a_src = f"{label}.alpha"
                if beta is None and src.get("beta") is not None:
                    beta = _req_positive(f"{label}.beta", src["beta"])
                    b_src2 = f"{label}.beta"
        if k is not None or alpha is not None or beta is not None:
            stz_path = ",".join(str(x) for x in (k_src, a_src, b_src2) if x)
            for name, val in (("k", k), ("alpha", alpha), ("beta", beta)):
                if val is None:
                    stz_missing.append(name)

    allow_extrapolation = False
    raw_allow, allow_src = _raw_alias(core_sources, ("allow_extrapolation", "steinmetz_allow_extrapolation"))
    if raw_allow is not _MISSING:
        allow_extrapolation = _req_bool(str(allow_src), raw_allow)

    any_core_input = bool(material or stz_obj is not None or stz_missing or b_pk_t is not None or ve_m3 is not None)
    result: dict[str, Any] = {
        "status": "NOT_PROVIDED",
        "p_core_w": None,
        "pv_w_m3": None,
        "method": None,
        "material": material,
        "record_id": record_id,
        "frequency_hz": frequency_hz,
        "b_pk_t": b_pk_t,
        "temperature_c": core_temp,
        "ve_m3": ve_m3,
        "k_si": k,
        "alpha": alpha,
        "beta": beta,
        "missing": [],
        "reasons": [],
        "warnings": [],
        "source": None,
        "data_tier": "L0_STEINMETZ_ANALYTICAL_SEPARATE_FROM_COPPER",
        "hardware": HARDWARE_STATUS,
    }
    if not any_core_input:
        return result
    if frequency_hz is None or frequency_hz <= 0:
        result["missing"].append("frequency_hz")
    if b_pk_t is None:
        result["missing"].append("b_pk_t")
    if ve_m3 is None:
        result["missing"].append("ve_m3/volume_m3")

    if stz_obj is not None or stz_missing or k is not None or alpha is not None or beta is not None:
        if stz_missing or k is None or alpha is None or beta is None:
            result["status"] = "UNVERIFIED"
            result["missing"].extend(f"steinmetz.{m}" for m in _dedupe(stz_missing))
            result["reasons"].append("explicit Steinmetz parameters incomplete")
            warnings.append("Core loss UNVERIFIED: explicit Steinmetz parameters are incomplete.")
            return result
        if frequency_hz is None or b_pk_t is None or ve_m3 is None:
            result["status"] = "UNVERIFIED"
            result["reasons"].append("missing " + ", ".join(_dedupe(result["missing"])))
            warnings.append("Core loss UNVERIFIED: missing " + ", ".join(_dedupe(result["missing"])) + ".")
            return result
        try:
            pv = float(volumetric_loss_steinmetz(float(frequency_hz), float(b_pk_t), float(k), float(alpha), float(beta)))
            p_core = pv * float(ve_m3)
            if not (math.isfinite(p_core) and p_core >= 0.0):
                raise ValueError("core loss is non-finite")
        except (ValueError, OverflowError) as exc:
            result["status"] = "UNVERIFIED"
            result["reasons"].append(f"explicit Steinmetz evaluation failed: {exc}")
            warnings.append(f"Core loss UNVERIFIED: {exc}")
            return result
        result.update(
            {
                "status": "COMPUTED_ANALYTICAL",
                "p_core_w": p_core,
                "pv_w_m3": pv,
                "method": "explicit_steinmetz",
                "source": stz_path or "explicit_steinmetz",
            }
        )
        assumptions.append(
            "Core loss uses caller-supplied SI Steinmetz k/alpha/beta with classical sinusoidal Steinmetz; "
            "kept separate from copper F_R/Pcu."
        )
        return result

    # Material lookup path (read-only dataset via core_materials, no default material/temp).
    if material is None:
        result["status"] = "UNVERIFIED"
        result["missing"].append("core.material or explicit Steinmetz k/alpha/beta")
        result["reasons"].append("no explicit Steinmetz parameters and no core material")
        warnings.append("Core loss UNVERIFIED: no explicit Steinmetz parameters or core material.")
        return result
    if core_temp is None:
        result["missing"].append("core temperature_c")
    if frequency_hz is None or b_pk_t is None or core_temp is None:
        result["status"] = "UNVERIFIED"
        result["reasons"].append("missing " + ", ".join(_dedupe(result["missing"])))
        warnings.append(
            "Core loss UNVERIFIED for material "
            f"{material!r}: missing " + ", ".join(_dedupe(result["missing"])) + "."
        )
        return result
    try:
        from planarmag.analytical.core_materials import steinmetz_loss_density

        lookup = steinmetz_loss_density(
            material=material,
            frequency_hz=float(frequency_hz),
            b_pk_t=float(b_pk_t),
            temperature_c=float(core_temp),
            record_id=record_id,
            allow_extrapolation=allow_extrapolation,
        )
    except FileNotFoundError as exc:
        result["status"] = "UNVERIFIED"
        result["reasons"].append(f"Steinmetz material dataset not found: {exc}")
        warnings.append(f"Core loss UNVERIFIED: {exc}")
        return result
    except (ValueError, TypeError, KeyError) as exc:
        result["status"] = "UNVERIFIED"
        result["reasons"].append(f"material record lookup rejected/failed: {exc}")
        warnings.append(f"Core loss UNVERIFIED for material {material!r}: {exc}")
        return result
    pv = float(lookup.get("pv_w_m3", float("nan")))
    if not (math.isfinite(pv) and pv >= 0.0):
        result["status"] = "UNVERIFIED"
        result["reasons"].append("material lookup returned non-finite pv_w_m3")
        warnings.append("Core loss UNVERIFIED: material lookup returned non-finite pv_w_m3.")
        return result
    result["pv_w_m3"] = pv
    if ve_m3 is None:
        result["status"] = "UNVERIFIED"
        result["reasons"].append("p_v computed but core volume ve_m3/volume_m3 missing")
        warnings.append("Core loss estimate p_v available but total core P_core UNVERIFIED: core volume missing.")
        result["source"] = lookup.get("record_id")
        result["lookup"] = {k: lookup.get(k) for k in ("record_id", "material", "manufacturer", "verification_status", "extrapolation", "source_url", "warnings")}
        return result
    p_core = pv * float(ve_m3)
    result.update(
        {
            "status": "COMPUTED_WITH_EXTRAPOLATION" if lookup.get("extrapolation") else "COMPUTED_MATERIAL_RECORD",
            "p_core_w": p_core,
            "method": "core_materials.steinmetz_loss_density",
            "source": lookup.get("record_id"),
            "lookup": {
                key: lookup.get(key)
                for key in (
                    "record_id",
                    "material",
                    "manufacturer",
                    "verification_status",
                    "extrapolation",
                    "extrapolation_reasons",
                    "k_si",
                    "alpha",
                    "beta",
                    "k_source",
                    "source_url",
                    "warnings",
                )
            },
        }
    )
    for note in lookup.get("extrapolation_reasons") or []:
        result["reasons"].append(f"extrapolation: {note}")
    for note in lookup.get("warnings") or []:
        result["warnings"].append(note)
    if lookup.get("extrapolation"):
        warnings.append(
            f"Core loss material {material!r} used allow_extrapolation=True; result marked UNVERIFIED/extrapolated."
        )
    if lookup.get("warnings"):
        warnings.append("Core material lookup warnings: " + "; ".join(str(x) for x in lookup.get("warnings")[:3]))
    assumptions.append(
        "Core loss is classical sinusoidal Steinmetz from the read-only material dataset record; "
        "separate from copper F_R/Pcu and not a validated design input."
    )
    return result


# ---------------------------------------------------------------------------
# Gap fringe / sensitivity
# ---------------------------------------------------------------------------


def _gap_analysis(
    core_sources: Sequence[tuple[str, dict[str, Any]]],
    winding_sources: Sequence[tuple[str, dict[str, Any]]],
    f_r_total: float | None,
    p_total_w: float | None,
    warnings: list[str],
    assumptions: list[str],
) -> dict[str, Any]:
    combined: list[tuple[str, dict[str, Any]]] = []
    for item in list(core_sources) + list(winding_sources):
        if all(item[1] is not existing[1] for existing in combined):
            combined.append(item)
    gap_m, gap_src = _numeric_alias(
        combined,
        (
            ("gap_m", 1.0),
            ("magnetic_gap_m", 1.0),
            ("air_gap_m", 1.0),
            ("gap_mm", 1.0e-3),
        ),
        "gap_m",
        constraint="nonnegative",
    )
    # Optional explicit source-backed sensitivity configuration.
    cfg: dict[str, Any] | None = None
    cfg_label: str | None = None
    raw_cfg, raw_cfg_path = _raw_alias(
        combined,
        ("gap_correction", "gap_fringe_model", "gap_sensitivity", "gap_sensitivity_model"),
    )
    if raw_cfg is not _MISSING:
        if isinstance(raw_cfg, dict):
            cfg = dict(raw_cfg)
            cfg_label = raw_cfg_path
        elif isinstance(raw_cfg, str):
            cfg = {"model": raw_cfg}
            cfg_label = raw_cfg_path
        elif raw_cfg is not None:
            raise ValueError(f"{raw_cfg_path} must be a dict or model string, got {raw_cfg!r}")
    if cfg is None:
        flat_keys = {
            "model": ("gap_correction_model", "gap_sensitivity_model"),
            "source": ("gap_correction_source", "gap_sensitivity_source"),
            "coefficient_per_m": ("gap_correction_coefficient_per_m", "gap_sensitivity_coefficient_per_m"),
            "reference_gap_m": ("gap_correction_reference_gap_m", "gap_sensitivity_reference_gap_m"),
        }
        flat: dict[str, Any] = {}
        for out_key, aliases in flat_keys.items():
            val, path = _raw_alias(combined, aliases)
            if val is not _MISSING:
                flat[out_key] = val
                cfg_label = path if cfg_label is None else cfg_label
        if flat:
            cfg = flat
    result: dict[str, Any] = {
        "gap_m": gap_m,
        "gap_source": gap_src,
        "classical_dowell_has_gap_parameter": False,
        "status": "NOT_PROVIDED" if gap_m is None else "NOT_APPLIED_NO_VALIDATED_MODEL",
        "applied": False,
        "model": None,
        "source": None,
        "coefficient_per_m": None,
        "reference_gap_m": None,
        "factor": None,
        "f_r_gap_adjusted": None,
        "p_cu_gap_adjusted_w": None,
        "reason": None,
        "design_guidance": [
            "Classical Dowell 1-D has no air-gap parameter; never substitute gap_m directly into F_R or claim a fringe-field correction.",
            "Air-gap fringing produces field components normal to foils and additional proximity loss; evaluate with FEMM/Maxwell or experiment.",
            "Possible qualitative mitigations: distributed or stepped gaps, moving gaps away from the winding window, increased foil-to-gap clearance, partial shielding, and interleaved layers; these are unverified heuristics.",
        ],
        "unverified_items": [
            "3-D end/termination fields",
            "via/pad/solder proximity",
            "finite-width edge crowding",
            "air-gap fringing field",
            "core interaction and thermal feedback",
        ],
    }
    if gap_m is None:
        if cfg is not None:
            warnings.append("Gap correction parameters supplied but gap_m is missing; gap sensitivity not applied.")
            result["reason"] = "gap_m missing"
        return result
    if cfg is None:
        warnings.append(
            f"gap_m={gap_m!r} m supplied but classical Dowell 1-D has no gap parameter; gap fringe effect is NOT modeled. "
            "Provide an explicit source-backed gap_correction model for sensitivity only, or evaluate with FEMM/Maxwell/experiment."
        )
        result["reason"] = "classical Dowell has no gap parameter; no source-backed correction model supplied"
        return result

    model_raw = cfg.get("model", cfg.get("type"))
    model = str(model_raw).strip().lower() if isinstance(model_raw, str) else ""
    if not model or model in ("none", "classical_dowell"):
        warnings.append("Gap correction model set to none/classical; gap_m is not applied.")
        result["reason"] = "gap correction disabled"
        return result
    if model not in ("explicit_linear_sensitivity", "linear_gap_sensitivity"):
        warnings.append(f"Unsupported gap correction model {model_raw!r}; gap_m not applied (UNVERIFIED).")
        result["reason"] = f"unsupported gap correction model {model_raw!r}"
        return result
    source_raw = cfg.get("source", cfg.get("citation", cfg.get("reference")))
    if not isinstance(source_raw, str) or not source_raw.strip():
        warnings.append(
            "Gap correction model source/citation missing or empty; refusing to apply it (UNVERIFIED)."
        )
        result["reason"] = "source/citation missing"
        return result
    coeff_raw = cfg.get("coefficient_per_m")
    if coeff_raw is None:
        warnings.append("Gap correction model missing coefficient_per_m; gap_m not applied (UNVERIFIED).")
        result["reason"] = "coefficient_per_m missing"
        return result
    coeff = _req_real(f"{cfg_label}.coefficient_per_m", coeff_raw)
    ref_gap = 0.0
    if cfg.get("reference_gap_m") is not None:
        ref_gap = _req_nonnegative(f"{cfg_label}.reference_gap_m", cfg.get("reference_gap_m"))
    factor = 1.0 + coeff * (float(gap_m) - ref_gap)
    if not (math.isfinite(factor) and factor > 0.0):
        raise ValueError(
            f"{cfg_label}: gap sensitivity yields non-positive/non-finite F_R multiplier {factor!r} "
            f"at gap_m={gap_m!r} m"
        )
    result.update(
        {
            "status": "UNVERIFIED_SENSITIVITY_ONLY",
            "applied": True,
            "model": "explicit_linear_sensitivity",
            "source": source_raw.strip(),
            "coefficient_per_m": coeff,
            "reference_gap_m": ref_gap,
            "factor": factor,
            "reason": "source-backed user/literature sensitivity only; not field-validated",
        }
    )
    if f_r_total is not None:
        result["f_r_gap_adjusted"] = f_r_total * factor
    if p_total_w is not None:
        result["p_cu_gap_adjusted_w"] = p_total_w * factor
    warnings.append(
        "Gap sensitivity model explicitly supplied with source; applied as UNVERIFIED sensitivity only "
        f"(linear F_R multiplier={factor:.6g}). Not a field-validated fringe correction."
    )
    assumptions.append(
        "Gap sensitivity uses caller-supplied linear factor 1 + coefficient_per_m*(gap_m-reference_gap_m); "
        "classical Dowell itself remains gap-independent."
    )
    return result


# ---------------------------------------------------------------------------
# Harmonics
# ---------------------------------------------------------------------------


def _parse_declared_total(raw_meta: Mapping[str, Any], sources: Sequence[tuple[str, dict[str, Any]]]) -> tuple[float | None, str | None]:
    for key in ("i_rms_total_a", "rms_total_a", "total_rms_a", "i_rms_a"):
        if key in raw_meta and raw_meta[key] is not None:
            return _req_nonnegative(f"harmonics.{key}", raw_meta[key]), f"harmonics.{key}"
    for label, src in sources:
        for key in ("i_rms_total_a", "harmonic_rms_total_a", "current_rms_total_a", "rms_current_total_a"):
            if key in src and src[key] is not None:
                return _req_nonnegative(f"{label}.{key}", src[key]), f"{label}.{key}"
    return None, None


def _harmonic_spec(
    project: dict[str, Any],
    operating: dict[str, Any] | None,
    frequency_hz: float | None,
    warnings: list[str],
    assumptions: list[str],
) -> dict[str, Any]:
    sources: list[tuple[str, dict[str, Any]]] = []
    if operating is not None:
        _add_source(sources, "operating", operating)
        _add_source(sources, "operating.operating", operating.get("operating"))
        _add_source(sources, "operating.operating_point", operating.get("operating_point"))
        _add_source(sources, "operating.winding", operating.get("winding"))
    for key in ("winding", "operating", "operating_point"):
        _add_source(sources, f"project.{key}", project.get(key))
    _add_source(sources, "project", project)

    harmonic_raw, harmonic_path = _raw_alias(
        sources,
        ("harmonics", "current_harmonics", "harmonic_spectrum", "current_spectrum"),
    )
    waveform_raw = _MISSING
    waveform_path = None
    for label, src in sources:
        for key in ("current_waveform", "waveform_params", "waveform_spec"):
            if key in src and src[key] is not None:
                waveform_raw = src[key]
                waveform_path = f"{label}.{key}"
                break
        if waveform_raw is _MISSING:
            raw = src.get("waveform")
            if isinstance(raw, dict):
                waveform_raw = raw
                waveform_path = f"{label}.waveform"
        if waveform_raw is not _MISSING:
            break
    if harmonic_raw is not _MISSING and waveform_raw is not _MISSING:
        raise ValueError(
            f"provide either {harmonic_path} or {waveform_path}, not both"
        )

    default_parseval = {
        "checked": True,
        "consistent": True,
        "tolerance_rel": 0.0,
        "declared_total_rms_a": 1.0,
        "spectrum_total_rms_a": 1.0,
        "relative_error": 0.0,
        "source": "normalized sinusoidal fundamental assumption",
    }

    def _make_default_sine() -> dict[str, Any]:
        assumptions.append(
            "No harmonic spectrum or current waveform supplied; assumed sinusoidal fundamental only "
            "(normalized fundamental=1; DC=0; THD=0). Non-sinusoidal operation is NOT analyzed."
        )
        warnings.append(
            "Harmonic input missing: assumed sinusoidal fundamental only (THD=0 assumption); "
            "provide harmonics {h: I_rms_h} or explicit rectangular/trapezoidal waveform for non-sinusoidal loss."
        )
        return {
            "source": "assumed_sinusoidal_fundamental",
            "assumed_sinusoidal": True,
            "components": {1: 1.0},
            "dc_a": 0.0,
            "fundamental_a": 1.0,
            "parseval": default_parseval,
            "waveform": None,
            "notes": ["Sinusoidal fundamental assumption (normalized); no waveform fabricated."],
        }

    if harmonic_raw is _MISSING and waveform_raw is _MISSING:
        return _make_default_sine()

    if harmonic_raw is not _MISSING:
        meta: dict[str, Any] = {}
        spectrum_raw: Any = harmonic_raw
        harmonic_meta_keys = {
            "i_rms_total_a",
            "rms_total_a",
            "total_rms_a",
            "i_rms_a",
            "dc_current_a",
            "dc_a",
            "i_dc_a",
            "parseval_tolerance_rel",
            "rms_tolerance_rel",
        }
        def _is_order_key(raw_key: Any) -> bool:
            if isinstance(raw_key, bool):
                return False
            if isinstance(raw_key, int):
                return True
            if isinstance(raw_key, float):
                return raw_key.is_integer()
            return isinstance(raw_key, str) and raw_key.strip().isdigit()

        if isinstance(harmonic_raw, dict) and any(
            key in harmonic_raw for key in ("components", "spectrum", "harmonics", "values")
        ):
            meta = dict(harmonic_raw)
            for key in ("components", "spectrum", "harmonics", "values"):
                if key in harmonic_raw:
                    spectrum_raw = harmonic_raw[key]
                    break
        elif isinstance(harmonic_raw, dict):
            # Accept optional metadata alongside a flat {h: I_rms_h} mapping.
            for key, value in harmonic_raw.items():
                if not _is_order_key(key) and key in harmonic_meta_keys:
                    meta[key] = value
        if isinstance(spectrum_raw, Mapping):
            if len(spectrum_raw) == 0:
                return _make_default_sine()
            components: dict[int, float] = {}
            dc_from_zero = None
            for raw_h, raw_i in spectrum_raw.items():
                if not _is_order_key(raw_h):
                    if raw_h in harmonic_meta_keys and isinstance(harmonic_raw, dict):
                        continue
                    raise ValueError(f"{harmonic_path}: harmonic order must be an integer >= 0, got {raw_h!r}")
                if isinstance(raw_h, int):
                    h = raw_h
                elif isinstance(raw_h, str):
                    h = int(raw_h.strip())
                else:
                    h = int(raw_h)
                if h < 0:
                    raise ValueError(f"{harmonic_path}: harmonic order must be >= 0, got {h!r}")
                i_val = _req_nonnegative(f"{harmonic_path}[{h!r}]", raw_i)
                if h == 0:
                    dc_from_zero = i_val
                else:
                    if i_val == 0.0:
                        continue
                    components[h] = float(i_val)
            if not components:
                raise ValueError(f"{harmonic_path}: at least one non-zero harmonic h>=1 is required")
            if 1 not in components or components[1] <= 0:
                raise ValueError(f"{harmonic_path}: harmonic h=1 (non-zero fundamental) is required for harmonic scaling")
            dc_meta_raw = meta.get("dc_current_a", meta.get("dc_a", meta.get("i_dc_a")))
            if dc_meta_raw is not None:
                dc_meta = _req_nonnegative(f"{harmonic_path}.dc_current_a", dc_meta_raw)
                if dc_from_zero is not None and not math.isclose(dc_meta, dc_from_zero, rel_tol=1e-9, abs_tol=1e-12):
                    raise ValueError(
                        f"{harmonic_path}: conflicting DC components h=0 ({dc_from_zero}) and dc_current_a ({dc_meta})"
                    )
                dc = dc_meta
            else:
                dc = dc_from_zero if dc_from_zero is not None else 0.0
            # Allow metadata in operating/project only when explicitly harmonic-specific.
            declared_total, declared_src = _parse_declared_total(meta, sources)
            tol = 1e-3
            tol_raw = meta.get("parseval_tolerance_rel", meta.get("rms_tolerance_rel"))
            if tol_raw is not None:
                tol = _req_nonnegative(f"{harmonic_path}.parseval_tolerance_rel", tol_raw)
            spectrum_rms = math.sqrt(dc * dc + math.fsum(v * v for v in components.values()))
            relative_error = None
            if declared_total is not None:
                if declared_total == 0.0 and spectrum_rms == 0.0:
                    relative_error = 0.0
                elif declared_total == 0.0:
                    relative_error = float("inf")
                else:
                    relative_error = abs(spectrum_rms - declared_total) / max(declared_total, spectrum_rms)
                if relative_error > tol:
                    raise ValueError(
                        f"Parseval/RMS inconsistency for {harmonic_path}: spectrum RMS {spectrum_rms:.9g} A "
                        f"vs declared {declared_total:.9g} A ({relative_error*100:.4g}% > tolerance {tol*100:.4g}%)"
                    )
                parseval = {
                    "checked": True,
                    "consistent": True,
                    "tolerance_rel": tol,
                    "declared_total_rms_a": declared_total,
                    "declared_total_source": declared_src,
                    "spectrum_total_rms_a": spectrum_rms,
                    "dc_rms_a": dc,
                    "harmonics_rms_excluding_dc_a": math.sqrt(math.fsum(v * v for v in components.values())),
                    "relative_error": relative_error,
                    "source": "explicit_harmonic_spectrum",
                }
            else:
                parseval = {
                    "checked": False,
                    "consistent": None,
                    "tolerance_rel": tol,
                    "declared_total_rms_a": None,
                    "declared_total_source": None,
                    "spectrum_total_rms_a": spectrum_rms,
                    "dc_rms_a": dc,
                    "harmonics_rms_excluding_dc_a": math.sqrt(math.fsum(v * v for v in components.values())),
                    "relative_error": None,
                    "source": "explicit_harmonic_spectrum_no_declared_total_rms",
                    "note": "No declared total RMS supplied; Parseval consistency with an external RMS cannot be checked.",
                }
            ordered = dict(sorted(components.items()))
            return {
                "source": "explicit_harmonic_spectrum",
                "assumed_sinusoidal": False,
                "components": ordered,
                "dc_a": float(dc),
                "fundamental_a": float(ordered[1]),
                "parseval": parseval,
                "waveform": None,
                "notes": ["Explicit harmonic spectrum input (RMS values); layer losses scaled by I_h / I_1."],
            }
        if isinstance(spectrum_raw, (list, tuple)):
            if not spectrum_raw:
                return _make_default_sine()
            # Support list of dicts {h, i_rms_a} or pairs (h, I).
            conv: dict[int, float] = {}
            for idx, item in enumerate(spectrum_raw):
                if isinstance(item, dict):
                    h_raw = item.get("h", item.get("harmonic", item.get("order")))
                    i_raw = item.get("i_rms_a", item.get("i_rms", item.get("current_rms_a")))
                    if h_raw is None or i_raw is None:
                        raise ValueError(f"{harmonic_path}[{idx}] needs h and i_rms_a")
                elif isinstance(item, (list, tuple)) and len(item) == 2:
                    h_raw, i_raw = item
                else:
                    raise ValueError(f"{harmonic_path}[{idx}] must be an object or (h, I) pair, got {item!r}")
                h = _req_int_like(f"{harmonic_path}[{idx}].h", h_raw, minimum=0)
                conv[h] = _req_nonnegative(f"{harmonic_path}[{idx}].i_rms_a", i_raw)
            return _harmonic_spec(
                {"harmonics": {str(k): v for k, v in conv.items()}},
                None,
                frequency_hz,
                warnings,
                assumptions,
            )
        raise ValueError(f"{harmonic_path} must be a mapping {{h: I_rms_h}} or list of harmonic rows")

    # Waveform generation
    if not isinstance(waveform_raw, dict):
        raise ValueError(f"{waveform_path} must be an object describing an explicit rectangular/trapezoidal waveform")
    wf = waveform_raw
    type_raw = wf.get("type", wf.get("shape", wf.get("waveform_type")))
    if not isinstance(type_raw, str):
        raise ValueError(f"{waveform_path}.type is required (rectangular or trapezoidal)")
    wtype = type_raw.strip().lower()
    if wtype in ("rect", "rectangle", "rectangular", "square_pulse"):
        kind = "rectangular"
    elif wtype in ("trap", "trapezoid", "trapezoidal"):
        kind = "trapezoidal"
    else:
        raise ValueError(f"{waveform_path}.type must be rectangular or trapezoidal, got {type_raw!r}")
    amp = None
    for key in ("i_amplitude_a", "i_peak_a", "amplitude_a", "peak_current_a"):
        if key in wf and wf[key] is not None:
            amp = _req_positive(f"{waveform_path}.{key}", wf[key])
            break
    if amp is None:
        raise ValueError(f"{waveform_path} requires an explicit i_amplitude_a / i_peak_a")
    duty = None
    for key in ("duty", "duty_cycle", "d"):
        if key in wf and wf[key] is not None:
            duty = _req_real(f"{waveform_path}.{key}", wf[key])
            break
    if duty is None:
        raise ValueError(f"{waveform_path} requires explicit duty / duty_cycle")
    if not (0.0 < duty <= 1.0):
        raise ValueError(f"{waveform_path}.duty must satisfy 0 < duty <= 1, got {duty!r}")
    rise_fraction = 0.0
    if kind == "rectangular":
        for key in ("rise_time_s", "rise_time_fraction", "rise_fraction", "tr_fraction"):
            if key in wf and wf[key] is not None:
                raise ValueError(f"{waveform_path}: rise/fall time is only supported for trapezoidal waveforms")
    else:
        rt_s_raw = None
        rt_f_raw = None
        for key in ("rise_time_s", "risetime_s"):
            if key in wf and wf[key] is not None:
                rt_s_raw = wf[key]
                break
        for key in ("rise_time_fraction", "rise_fraction", "tr_fraction", "rise_ratio"):
            if key in wf and wf[key] is not None:
                rt_f_raw = wf[key]
                break
        if rt_s_raw is None and rt_f_raw is None:
            raise ValueError(f"{waveform_path}: trapezoidal waveform requires explicit rise_time_s or rise_time_fraction")
        if rt_s_raw is not None and rt_f_raw is not None:
            raise ValueError(f"{waveform_path}: provide either rise_time_s or rise_time_fraction, not both")
        if rt_s_raw is not None:
            rt_s = _req_nonnegative(f"{waveform_path}.rise_time_s", rt_s_raw)
            if frequency_hz is None or frequency_hz <= 0:
                raise ValueError("frequency_hz is required to convert rise_time_s to a fraction of period")
            rise_fraction = rt_s * float(frequency_hz)
        else:
            rise_fraction = _req_nonnegative(f"{waveform_path}.rise_fraction", rt_f_raw)
        if 2.0 * rise_fraction > duty + 1e-12:
            raise ValueError(
                f"{waveform_path}: 2*rise_fraction ({2.0*rise_fraction!r}) must be <= duty ({duty!r})"
            )
    max_h = 100
    for key in ("max_harmonic", "max_harmonics", "harmonic_count", "n_harmonics"):
        if key in wf and wf[key] is not None:
            max_h = _req_int_like(f"{waveform_path}.{key}", wf[key], minimum=1)
            if max_h > 2000:
                raise ValueError(f"{waveform_path}.{key} must be <= 2000, got {max_h}")
            break
    tol = 0.02
    for key in ("parseval_tolerance_rel", "rms_tolerance_rel"):
        if key in wf and wf[key] is not None:
            tol = _req_nonnegative(f"{waveform_path}.{key}", wf[key])
            break

    components: dict[int, float] = {}
    if kind == "rectangular":
        dc = amp * duty
        for h in range(1, max_h + 1):
            value = math.sqrt(2.0) * amp * abs(math.sin(math.pi * h * duty)) / (math.pi * h)
            if value > 1e-15:
                components[h] = value
        expected_rms = amp * math.sqrt(duty)
    else:
        tr = rise_fraction
        dc = amp * max(0.0, duty - tr)
        if tr <= 1e-12:
            for h in range(1, max_h + 1):
                value = math.sqrt(2.0) * amp * abs(math.sin(math.pi * h * duty)) / (math.pi * h)
                if value > 1e-15:
                    components[h] = value
        else:
            for h in range(1, max_h + 1):
                value = (
                    math.sqrt(2.0)
                    * amp
                    * abs(math.sin(math.pi * h * tr) * math.sin(math.pi * h * (duty - tr)))
                    / (math.pi**2 * h**2 * tr)
                )
                if value > 1e-15:
                    components[h] = value
        expected_rms = amp * math.sqrt(max(0.0, duty - 4.0 * tr / 3.0))
    if 1 not in components or components[1] <= 0.0:
        raise ValueError(f"{waveform_path}: generated waveform has zero fundamental component; cannot analyze harmonic losses")
    spectrum_rms = math.sqrt(dc * dc + math.fsum(v * v for v in components.values()))
    residual = (expected_rms - spectrum_rms) / expected_rms if expected_rms > 0 else 0.0
    consistent = abs(residual) <= tol
    parseval = {
        "checked": True,
        "consistent": consistent,
        "tolerance_rel": tol,
        "declared_total_rms_a": expected_rms,
        "declared_total_source": f"analytic_time_domain_rms_of_{kind}_waveform",
        "spectrum_total_rms_a": spectrum_rms,
        "dc_rms_a": dc,
        "harmonics_rms_excluding_dc_a": math.sqrt(math.fsum(v * v for v in components.values())),
        "relative_error": abs(residual),
        "signed_residual_expected_minus_truncated_over_expected": residual,
        "truncated_at_max_harmonic": max_h,
        "tail_energy_fraction": max(0.0, (expected_rms * expected_rms - spectrum_rms * spectrum_rms) / (expected_rms * expected_rms)) if expected_rms > 0 else 0.0,
        "source": f"generated_{kind}_waveform_fourier_series",
        "note": (
            "Parseval comparison uses the analytic time-domain RMS; a positive residual is the finite-harmonic tail."
        ),
    }
    if not consistent:
        warnings.append(
            f"Generated {kind} waveform truncated at max_harmonic={max_h}: Parseval residual "
            f"{abs(residual)*100:.3g}% exceeds tolerance {tol*100:.3g}%; increase max_harmonic for better RMS consistency."
        )
    assumptions.append(
        f"Current waveform explicitly supplied as unipolar {kind} pulse (amplitude={amp} A, duty={duty}, "
        f"rise_fraction={rise_fraction}, harmonics=1..{max_h}); Fourier RMS harmonics and DC computed analytically."
    )
    return {
        "source": f"generated_{kind}_waveform",
        "assumed_sinusoidal": False,
        "components": components,
        "dc_a": float(dc),
        "fundamental_a": float(components[1]),
        "parseval": parseval,
        "waveform": {
            "type": kind,
            "amplitude_a": amp,
            "duty": duty,
            "rise_time_fraction": rise_fraction,
            "rise_time_s": rise_fraction / frequency_hz if frequency_hz else None,
            "max_harmonic": max_h,
            "expected_time_domain_rms_a": expected_rms,
        },
        "notes": [
            "Waveform generated from explicit user parameters only; no default waveform is invented.",
            "Harmonics above max_harmonic are omitted and disclosed via Parseval residual/tail energy.",
        ],
    }


def _harmonic_losses(
    spec: dict[str, Any],
    frequency_hz: float | None,
    thickness_m: float | None,
    width_m: float | None,
    mean_turn_length_m: float | None,
    rho: float | None,
    copper: dict[str, Any],
    layer_count_for_classical: int | None,
    layer_currents: list[float] | None,
    layer_ids: list[str] | None,
    warnings: list[str],
) -> dict[str, Any]:
    components: dict[int, float] = spec["components"]
    dc_spec = float(spec["dc_a"])
    fundamental = float(spec["fundamental_a"])
    ratios = {h: value / fundamental for h, value in components.items()}
    s_dc = dc_spec / fundamental
    base_pdc = copper.get("p_dc_total_w")
    base_ptotal = copper.get("p_total_w")
    base_fr = copper.get("f_r_total")
    method = copper.get("model_method")

    rows: list[dict[str, Any]] = []
    per_layer_harmonic_total: list[float] | None = None
    harmonic_complete = True
    dc_loss = None
    total_harmonic = None
    if base_pdc is not None and mean_turn_length_m is not None and frequency_hz is not None:
        dc_loss = base_pdc * s_dc * s_dc
        if method == "layer_resolved" and copper.get("layer_resolved_used") and layer_currents is not None and layer_ids is not None:
            if thickness_m is None or width_m is None or rho is None:
                harmonic_complete = False
            else:
                per_layer_harmonic_total = [0.0] * len(layer_currents)
                for h in sorted(components):
                    amp = components[h]
                    ratio = ratios[h]
                    if h == 1 and base_fr is not None:
                        # Base fundamental engine result; row loss uses its per-layer losses.
                        layer_losses = [
                            float(row["p_total_w"]) * (ratio * ratio) if row.get("p_total_w") is not None else None
                            for row in copper["layer_rows"]
                        ]
                        f_r_h = base_fr
                    else:
                        try:
                            foil_layers = [
                                FoilLayer(layer_id=str(lid), thickness_m=float(thickness_m), width_m=float(width_m), current_rms_a=float(curr))
                                for lid, curr in zip(layer_ids, layer_currents)
                            ]
                            res = foil_layer_sequence_loss(foil_layers, float(h) * float(frequency_hz), rho_ohm_m=float(rho), mu_r=1.0)
                            if mean_turn_length_m is None or any(r.get("p_total_w") is None for r in copper["layer_rows"]):
                                layer_losses = None
                            else:
                                layer_losses = [
                                    float(engine_row["p_ac_w_per_m"]) * float(mean_turn_length_m) * (ratio * ratio)
                                    for engine_row in res["layers"]
                                ]
                            f_r_h = float(res["f_r_total"])
                        except (ValueError, OverflowError, ZeroDivisionError) as exc:
                            harmonic_complete = False
                            warnings.append(f"Harmonic h={h} layer-resolved Dowell failed: {exc}")
                            layer_losses = None
                            f_r_h = None
                    if layer_losses is None:
                        harmonic_complete = False
                        rows.append(
                            {
                                "h": h,
                                "frequency_hz": float(h) * float(frequency_hz),
                                "i_rms_a": amp,
                                "scale_relative_to_fundamental": ratio,
                                "f_r_effective": f_r_h,
                                "loss_w": None,
                                "loss_share": None,
                                "method": "layer_resolved_harmonic",
                            }
                        )
                        continue
                    loss_h = math.fsum(layer_losses)
                    for idx, val in enumerate(layer_losses):
                        per_layer_harmonic_total[idx] += val
                    rows.append(
                        {
                            "h": h,
                            "frequency_hz": float(h) * float(frequency_hz),
                            "i_rms_a": amp,
                            "scale_relative_to_fundamental": ratio,
                            "f_r_effective": f_r_h,
                            "loss_w": loss_h,
                            "loss_share": None,
                            "method": "layer_resolved_harmonic",
                        }
                    )
                if harmonic_complete and s_dc != 0.0:
                    for idx, row in enumerate(copper["layer_rows"]):
                        if row.get("p_dc_w") is not None:
                            per_layer_harmonic_total[idx] += float(row["p_dc_w"]) * s_dc * s_dc
        else:
            # Classical fallback harmonic weighting via engine's dowell_harmonic_loss.
            if method != "classical_fallback" or base_pdc <= 0 or thickness_m is None or width_m is None or rho is None:
                harmonic_complete = False
                rows = [
                    {
                        "h": h,
                        "frequency_hz": float(h) * float(frequency_hz) if frequency_hz is not None else None,
                        "i_rms_a": components[h],
                        "scale_relative_to_fundamental": ratios[h],
                        "f_r_effective": None,
                        "loss_w": None,
                        "loss_share": None,
                        "method": "classical_dowell_harmonic_unavailable",
                    }
                    for h in sorted(components)
                ]
            else:
                m_layers = copper.get("m_classical") or layer_count_for_classical or 1
                try:
                    harmonic_engine = dowell_harmonic_loss(
                        r_dc_ohm=float(base_pdc),
                        thickness_m=float(thickness_m),
                        harmonics=[(int(h), float(ratios[h])) for h in sorted(components)],
                        fundamental_hz=float(frequency_hz),
                        m_layers=int(m_layers),
                        rho_ohm_m=float(rho),
                        mu_r=1.0,
                    )
                    engine_rows = harmonic_engine["harmonics"]
                    for engine_row in engine_rows:
                        h = int(engine_row["h"])
                        rows.append(
                            {
                                "h": h,
                                "frequency_hz": float(engine_row["frequency_hz"]),
                                "i_rms_a": components[h],
                                "scale_relative_to_fundamental": ratios[h],
                                "f_r_effective": float(engine_row["f_r"]),
                                "loss_w": float(engine_row["p_ac_w"]),
                                "loss_share": None,
                                "method": "classical_dowell_harmonic",
                            }
                        )
                    # base_pdc is the fundamental DC loss; engine total is harmonic loss excluding DC component.
                    total_harmonic = float(harmonic_engine["total_p_ac_w"]) + (dc_loss if dc_loss is not None else 0.0)
                except (ValueError, OverflowError, ZeroDivisionError) as exc:
                    harmonic_complete = False
                    warnings.append(f"Classical Dowell harmonic weighting failed: {exc}")
                    rows = []
    else:
        harmonic_complete = False
    if not rows and (components or base_pdc is None):
        # If loss could not be computed, still expose spectrum rows with null loss.
        for h in sorted(components):
            rows.append(
                {
                    "h": h,
                    "frequency_hz": float(h) * float(frequency_hz) if frequency_hz is not None else None,
                    "i_rms_a": components[h],
                    "scale_relative_to_fundamental": ratios[h],
                    "f_r_effective": None,
                    "loss_w": None,
                    "loss_share": None,
                    "method": "unavailable",
                }
            )

    if per_layer_harmonic_total is not None and harmonic_complete:
        total_harmonic = math.fsum(per_layer_harmonic_total)
    if harmonic_complete and base_pdc is not None and total_harmonic is None:
        if all(row["loss_w"] is not None for row in rows):
            total_harmonic = math.fsum(float(row["loss_w"]) for row in rows) + (dc_loss or 0.0)
        else:
            harmonic_complete = False
    if not harmonic_complete:
        total_harmonic = None
    # Shares
    if total_harmonic is not None and total_harmonic > 0:
        for row in rows:
            if row["loss_w"] is not None:
                row["loss_share"] = float(row["loss_w"]) / total_harmonic
        dc_share = (dc_loss / total_harmonic) if dc_loss is not None else None
    else:
        dc_share = None
    components_higher = [v for h, v in components.items() if h >= 2]
    thd_percent = (
        100.0 * math.sqrt(math.fsum(v * v for v in components_higher)) / fundamental
        if fundamental > 0
        else None
    )
    harmonic_rms_excl_dc = math.sqrt(math.fsum(v * v for v in components.values()))
    rms_total = math.sqrt(dc_spec * dc_spec + harmonic_rms_excl_dc * harmonic_rms_excl_dc)
    dc_block = {
        "i_dc_a": dc_spec,
        "scale_relative_to_fundamental": s_dc,
        "loss_w": dc_loss,
        "loss_share": dc_share,
        "method": "dc_i2r_separate" if dc_loss is not None else "unavailable",
    }
    return {
        "fundamental_frequency_hz": frequency_hz,
        "source": spec["source"],
        "assumed_sinusoidal": spec["assumed_sinusoidal"],
        "waveform": spec.get("waveform"),
        "relative_to_base_layer_currents": True,
        "normalization_note": (
            "Explicit harmonic/waveform amplitudes define the current waveform shape; layer currents "
            "from the project are treated as the fundamental base and scaled by I_h / I_1 at each harmonic. "
            "For the default sinusoidal assumption I_1 is normalized to 1 and losses equal the base fundamental result."
        ),
        "fundamental_a": fundamental,
        "dc": dc_block,
        "components": rows,
        "components_all_positive_harmonics": [int(h) for h in sorted(components)],
        "thd_percent": thd_percent,
        "thd_including_dc_percent": (
            100.0 * math.sqrt(math.fsum(v * v for v in components_higher) + dc_spec * dc_spec) / fundamental
            if fundamental > 0
            else None
        ),
        "rms_from_spectrum_a": rms_total,
        "rms_ac_excluding_dc_a": harmonic_rms_excl_dc,
        "parseval": spec["parseval"],
        "total_copper_loss_w": total_harmonic,
        "base_fundamental_copper_loss_w": base_ptotal,
        "dc_loss_w": dc_loss,
        "harmonic_only_copper_loss_w": (
            total_harmonic - (dc_loss or 0.0) if total_harmonic is not None else None
        ),
        "complete": harmonic_complete,
        "per_layer_applied": per_layer_harmonic_total is not None and harmonic_complete,
        "per_layer_harmonic_totals_w": per_layer_harmonic_total if harmonic_complete else None,
        "notes": list(spec.get("notes") or []),
        "hardware": HARDWARE_STATUS,
    }


# ---------------------------------------------------------------------------
# External read-only comparisons
# ---------------------------------------------------------------------------


def _make_skip(
    skips: list[dict[str, Any]],
    *,
    kind: str,
    source: str,
    path: str,
    reason: str,
    case_id: str | None = None,
    model: str | None = None,
) -> None:
    skips.append(
        {
            "kind": kind,
            "source": source,
            "path": path,
            "case_id": case_id,
            "model": model,
            "reason": reason,
            "skipped": True,
        }
    )


def _project_context(
    layer_parse: dict[str, Any],
    copper: dict[str, Any],
    turn_info: dict[str, Any],
    current_info: dict[str, Any],
    frequency_hz: float | None,
    thickness_m: float | None,
    width_m: float | None,
    rho: float | None,
    mean_turn_length_m: float | None,
) -> dict[str, Any]:
    currents = current_info.get("layer_currents")
    signs_norm: list[int] | None = None
    abs_currents: list[float] | None = None
    if currents:
        first_sign = 1 if currents[0] >= 0 else -1
        signs_norm = [int((1 if v >= 0 else -1) * first_sign) for v in currents]
        abs_currents = [abs(float(v)) for v in currents]
    return {
        "frequency_hz": frequency_hz,
        "thickness_m": thickness_m,
        "width_m": width_m,
        "mean_turn_length_m": mean_turn_length_m,
        "rho_ohm_m": rho,
        "layer_count": len(layer_parse.get("layers") or []) or layer_parse.get("layer_count"),
        "sequence": layer_parse.get("sequence"),
        "topology": layer_parse.get("topology"),
        "layer_signs_normalized": signs_norm,
        "layer_current_abs_a": abs_currents,
        "layer_model_applied": bool(copper.get("layer_resolved_used")),
        "model_method": copper.get("model_method"),
        "currents_source": current_info.get("layer_current_source"),
        "primary_current_rms_a": current_info.get("primary_current_rms_a"),
        "secondary_current_rms_a": current_info.get("secondary_current_rms_a"),
    }


def _match_femm_case(ctx: dict[str, Any], case: dict[str, Any], base: dict[str, Any]) -> tuple[bool, str | None]:
    reasons: list[str] = []
    if ctx.get("layer_count") != int(base.get("n_layers", case.get("n_layers", 0))):
        reasons.append(f"layer count {ctx.get('layer_count')} != {base.get('n_layers')}")
    if not ctx.get("layer_model_applied"):
        reasons.append("layer-resolved model not active for the current project")
    for key_ctx, key_ref, label in (("thickness_m", "thickness_m", "thickness"), ("width_m", "width_m", "width")):
        a = ctx.get(key_ctx)
        b = case.get(key_ref, base.get(key_ref))
        if a is None or b is None or not _rel_close(float(a), float(b), 1e-3):
            reasons.append(f"{label} {a!r} != {b!r}")
    a = ctx.get("frequency_hz")
    b = case.get("frequency_hz")
    if a is None or b is None or not _rel_close(float(a), float(b), 1e-6):
        reasons.append(f"frequency {a!r} != {b!r}")
    a = ctx.get("rho_ohm_m")
    b = base.get("rho_ohm_m")
    if a is None or b is None or not _rel_close(float(a), float(b), 5e-3):
        reasons.append(f"rho {a!r} != {b!r}")
    a_top = ctx.get("topology")
    b_top = case.get("topology")
    if a_top != b_top:
        reasons.append(f"topology {a_top!r} != {b_top!r}")
    ref_signs_raw = case.get("current_distribution_set_peak_a") or (base.get("sign_patterns_bottom_to_top") or {}).get(b_top)
    if not isinstance(ref_signs_raw, (list, tuple)) or not ref_signs_raw:
        reasons.append("reference sign pattern missing")
    else:
        ref_signs = [1 if float(v) >= 0 else -1 for v in ref_signs_raw]
        first_sign = ref_signs[0]
        ref_norm = [int(s * first_sign) for s in ref_signs]
        if ctx.get("layer_signs_normalized") != ref_norm:
            reasons.append(f"layer current sign pattern {ctx.get('layer_signs_normalized')} != reference {ref_norm}")
    cur = ctx.get("layer_current_abs_a") or []
    if len(cur) >= 2 and not all(_rel_close(cur[0], v, 1e-6) for v in cur[1:]):
        reasons.append("reference assumes equal |I_layer| per layer")
    if reasons:
        return False, "; ".join(reasons)
    return True, None


def _match_pm020_case(ctx: dict[str, Any], frequency_hz: float) -> tuple[bool, str | None]:
    reasons: list[str] = []
    if ctx.get("layer_count") != 1:
        reasons.append(f"layer count {ctx.get('layer_count')} != 1")
    a = ctx.get("frequency_hz")
    if a is None or not _rel_close(float(a), frequency_hz, 1e-6):
        reasons.append(f"frequency {a!r} != {frequency_hz}")
    a = ctx.get("thickness_m")
    if a is None or not _rel_close(float(a), _PM020_THICKNESS_M, 1e-3):
        reasons.append(f"thickness {a!r} != {_PM020_THICKNESS_M}")
    a = ctx.get("width_m")
    if a is None or not _rel_close(float(a), _PM020_WIDTH_M, 1e-3):
        reasons.append(f"width {a!r} != {_PM020_WIDTH_M}")
    a = ctx.get("rho_ohm_m")
    if a is None or not _rel_close(float(a), _PM020_RHO_OHM_M, 5e-3):
        reasons.append(f"rho {a!r} != {_PM020_RHO_OHM_M}")
    if reasons:
        return False, "; ".join(reasons)
    return True, None


def _load_femm_multilayer_source(
    root: Path,
    rel_path: Path,
    source_label: str,
    *,
    kind: str,
    comparisons: list[dict[str, Any]],
    skips: list[dict[str, Any]],
    warnings: list[str],
    ctx: dict[str, Any],
) -> dict[str, Any]:
    path = root / rel_path
    path_str = str(rel_path).replace("\\", "/")
    if not path.is_file():
        _make_skip(skips, kind="file_missing", source=source_label, path=path_str, reason="reference artifact file not found")
        warnings.append(f"External comparison source missing: {path_str}")
        return {"available": False, "rows_added": 0, "source": source_label, "path": path_str}
    try:
        data = _load_json_readonly(path)
        if not isinstance(data, dict):
            raise ValueError("JSON root is not an object")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        _make_skip(skips, kind="file_unreadable", source=source_label, path=path_str, reason=f"cannot parse JSON: {exc}")
        warnings.append(f"External comparison source unreadable: {path_str}: {exc}")
        return {"available": False, "rows_added": 0, "source": source_label, "path": path_str}
    sha = _safe_sha256(path)
    model = data.get("metadata", {}).get("model", {}) if isinstance(data.get("metadata"), dict) else {}
    settings = model.get("settings", {}) if isinstance(model, dict) else {}
    base = settings.get("base_v015_settings") if isinstance(settings.get("base_v015_settings"), dict) else settings
    if not isinstance(base, dict):
        base = {}
    base_info = {
        "width_mm": base.get("width_mm"),
        "thickness_mm": base.get("thickness_mm"),
        "rho_ohm_m": base.get("rho_ohm_m"),
        "mu_r": base.get("mu_r", 1.0),
        "n_layers": base.get("n_layers"),
        "current_per_layer_peak_a": base.get("current_per_layer_peak_a"),
        "sign_patterns_bottom_to_top": {},
    }
    circuits = model.get("circuits", {}) if isinstance(model, dict) else {}
    if isinstance(circuits, dict) and isinstance(circuits.get("sign_patterns_bottom_to_top"), dict):
        base_info["sign_patterns_bottom_to_top"] = circuits["sign_patterns_bottom_to_top"]
    base_info["width_m"] = float(base_info["width_mm"]) * 1e-3 if _is_number(base_info["width_mm"]) else None
    base_info["thickness_m"] = float(base_info["thickness_mm"]) * 1e-3 if _is_number(base_info["thickness_mm"]) else None
    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        _make_skip(skips, kind="no_cases", source=source_label, path=path_str, reason="no case list in reference JSON")
        return {"available": True, "rows_added": 0, "source": source_label, "path": path_str, "sha256": sha}

    selected_freqs = set(_TARGET_REFERENCE_FREQUENCIES_HZ)
    rows_added = 0
    rows_skipped = 0
    selection_note = None
    if kind == "femm_v017_400k_mesh":
        levels = settings.get("mesh_copper_levels_mm")
        finest = None
        if isinstance(levels, list) and levels and all(_is_number(x) for x in levels):
            finest = min(float(x) for x in levels)
        standard_air = settings.get("air_mesh_standard_mm", base.get("mesh_air_mm"))
        selection_note = (
            f"selected finest copper mesh ({finest} mm) and standard air mesh ({standard_air} mm) per topology"
        )
        if finest is None:
            _make_skip(skips, kind="selection_missing", source=source_label, path=path_str, reason="cannot determine finest copper mesh level")
            return {"available": True, "rows_added": 0, "source": source_label, "path": path_str, "sha256": sha}
    else:
        finest = None
        standard_air = None
        selection_note = "fine-mesh primary/secondary-frequency cases; coarse mesh-check pair excluded (see V0.1.6 summary)"

    for idx, case in enumerate(cases):
        if not isinstance(case, dict):
            _make_skip(skips, kind="unreadable_case", source=source_label, path=path_str, reason=f"case[{idx}] is not an object")
            rows_skipped += 1
            continue
        case_id = case.get("case_id", f"case[{idx}]")
        if not case.get("solved", False):
            _make_skip(
                skips, kind="unsolved_case", source=source_label, path=path_str, case_id=case_id,
                reason="case not solved in stored artifact",
            )
            rows_skipped += 1
            continue
        freq = case.get("frequency_hz")
        if not _is_number(freq) and _is_number(case.get("frequency_khz")):
            freq = float(case["frequency_khz"]) * 1e3
        if not _is_number(freq) or float(freq) <= 0:
            _make_skip(skips, kind="unreadable_case", source=source_label, path=path_str, case_id=case_id, reason="frequency_hz missing/invalid")
            rows_skipped += 1
            continue
        freq = float(freq)
        if not any(_rel_close(freq, target, 1e-9) for target in selected_freqs):
            rows_skipped += 1
            continue
        if kind == "femm_v015_multilayer_scan":
            # Keep the primary/secondary-frequency fine-mesh rows; coarse mesh-check pair is summarized by V0.1.6.
            mesh_tag = str(case.get("mesh_tag", ""))
            role = str(case.get("role", ""))
            if role == "mesh_check" or mesh_tag == "coarse":
                rows_skipped += 1
                continue
        if kind == "femm_v017_400k_mesh":
            mesh_cu = case.get("mesh_copper_mm")
            mesh_air = case.get("mesh_air_mm")
            if not _is_number(mesh_cu) or not _is_number(mesh_air) or not _rel_close(float(mesh_cu), float(finest), 1e-9) or not _rel_close(float(mesh_air), float(standard_air), 1e-9):
                rows_skipped += 1
                continue
        totals = case.get("totals")
        if not isinstance(totals, dict):
            _make_skip(skips, kind="missing_fields", source=source_label, path=path_str, case_id=case_id, reason="totals fields missing")
            rows_skipped += 1
            continue
        ext_f_r = totals.get("f_r_total")
        ext_p = totals.get("p_total_block_loss_w", totals.get("p_total_loss_w"))
        if not _is_number(ext_f_r) or float(ext_f_r) <= 0 or not _is_number(ext_p) or float(ext_p) <= 0:
            _make_skip(skips, kind="missing_fields", source=source_label, path=path_str, case_id=case_id, reason="FEMM f_r_total/p_total_block_loss_w missing or invalid")
            rows_skipped += 1
            continue
        thickness_mm = case.get("thickness_mm", base_info.get("thickness_mm"))
        thickness_m = float(thickness_mm) * 1e-3 if _is_number(thickness_mm) else base_info.get("thickness_m")
        width_m = base_info.get("width_m")
        rho = base_info.get("rho_ohm_m")
        mu_r = float(base_info.get("mu_r", 1.0)) if _is_number(base_info.get("mu_r", 1.0)) else 1.0
        n_layers_ref = int(base_info["n_layers"]) if _is_number(base_info.get("n_layers")) else len(case.get("current_distribution_set_peak_a") or [])
        current_dist = case.get("current_distribution_set_peak_a")
        if not isinstance(current_dist, (list, tuple)) or len(current_dist) < 2 or any(not _is_number(v) for v in current_dist):
            _make_skip(skips, kind="missing_fields", source=source_label, path=path_str, case_id=case_id, reason="current distribution missing/invalid")
            rows_skipped += 1
            continue
        if not all(_is_number(x) for x in (thickness_m, width_m, rho)):
            _make_skip(skips, kind="missing_fields", source=source_label, path=path_str, case_id=case_id, reason="geometry/material fields missing in reference metadata")
            rows_skipped += 1
            continue
        stored_dowell = case.get("dowell_1d")
        stored_f_r = stored_dowell.get("f_r_total") if isinstance(stored_dowell, dict) else None
        # Current RMS: use stored Dowell current if available, else base peak/sqrt(2).
        current_rms = None
        if isinstance(stored_dowell, dict) and _is_number(stored_dowell.get("current_rms_per_layer_a")):
            current_rms = float(stored_dowell["current_rms_per_layer_a"])
        elif _is_number(base_info.get("current_per_layer_peak_a")):
            current_rms = float(base_info["current_per_layer_peak_a"]) / math.sqrt(2.0)
        if current_rms is None or current_rms <= 0:
            _make_skip(skips, kind="missing_fields", source=source_label, path=path_str, case_id=case_id, reason="current_rms_per_layer_a missing/invalid")
            rows_skipped += 1
            continue
        signs = [1 if float(v) >= 0 else -1 for v in current_dist[:n_layers_ref]]
        if len(signs) != len(current_dist):
            signs = [1 if float(v) >= 0 else -1 for v in current_dist]
            n_layers_ref = len(signs)
        try:
            foil_layers = [
                FoilLayer(f"L{i+1}", float(thickness_m), float(width_m), s * current_rms)
                for i, s in enumerate(signs)
            ]
            recomputed = foil_layer_sequence_loss(foil_layers, freq, rho_ohm_m=float(rho), mu_r=mu_r)
            our_f_r = float(recomputed["f_r_total"])
            depth_m = float(case.get("depth_m", base.get("depth_m", 1.0))) if _is_number(case.get("depth_m", base.get("depth_m", 1.0))) else 1.0
            our_p = float(recomputed["total_p_ac_w_per_m"]) * depth_m
        except (ValueError, OverflowError, ZeroDivisionError) as exc:
            _make_skip(skips, kind="recompute_failed", source=source_label, path=path_str, case_id=case_id, reason=f"layer-resolved Dowell recomputation failed: {exc}")
            rows_skipped += 1
            continue
        if not (math.isfinite(our_f_r) and our_f_r > 0 and math.isfinite(our_p) and our_p > 0):
            _make_skip(skips, kind="recompute_failed", source=source_label, path=path_str, case_id=case_id, reason="recomputed Dowell values non-finite")
            rows_skipped += 1
            continue
        recompute_diff = (our_f_r - float(stored_f_r)) / float(stored_f_r) if _is_number(stored_f_r) and float(stored_f_r) > 0 else None
        if recompute_diff is not None and abs(recompute_diff) > 1e-4:
            _make_skip(
                skips, kind="reference_mismatch", source=source_label, path=path_str, case_id=case_id,
                reason=f"recomputed L1 Dowell F_R={our_f_r} differs from stored {stored_f_r} by {recompute_diff:.3e}",
            )
            rows_skipped += 1
            continue
        ext_f_r = float(ext_f_r)
        ext_p = float(ext_p)
        signed_err = (ext_f_r - our_f_r) / our_f_r
        signed_p_err = (ext_p - our_p) / our_p
        match, mismatch_reason = _match_femm_case(ctx, case, base_info)
        row = {
            "source": source_label,
            "path": path_str,
            "source_sha256": sha,
            "case_id": case_id,
            "topology": case.get("topology"),
            "frequency_hz": freq,
            "thickness_m": float(thickness_m),
            "width_m": float(width_m),
            "n_layers": n_layers_ref,
            "depth_m": depth_m,
            "rho_ohm_m": float(rho),
            "mesh": {
                "tag": case.get("mesh_tag"),
                "copper_mm": case.get("mesh_copper_mm"),
                "air_mm": case.get("mesh_air_mm"),
                "nodes": (case.get("mesh") or {}).get("nodes") if isinstance(case.get("mesh"), dict) else None,
                "elements": (case.get("mesh") or {}).get("elements") if isinstance(case.get("mesh"), dict) else None,
            },
            "external_model": "FEMM_2D_AC_MULTILAYER",
            "external_data_tier": "L2_FEMM_2D_AC_EXISTING",
            "external_status": "STORED_EXISTING_SOLVED_CASE",
            "external_source_label": None,
            "reference_data_tier": "L1_DOWELL_1D_LAYER_RESOLVED",
            "comparison_basis": "existing stored FEMM 2-D AC case vs L1 Dowell recomputed read-only; no solver invoked",
            "external_f_r": ext_f_r,
            "dowell_f_r": our_f_r,
            "stored_dowell_f_r": float(stored_f_r) if _is_number(stored_f_r) else None,
            "dowell_recompute_rel_diff": recompute_diff,
            "signed_rel_error": signed_err,
            "abs_rel_error": abs(signed_err),
            "external_below_dowell": ext_f_r < our_f_r,
            "external_p_total_w": ext_p,
            "dowell_p_total_w": our_p,
            "p_total_signed_rel_error": signed_p_err,
            "consistency": "CONSISTENT_RECOMPUTED_DOWELL" if (recompute_diff is None or abs(recompute_diff) <= 1e-4) else "INCONSISTENT",
            "project_condition_match": match,
            "project_mismatch_reason": mismatch_reason,
            "solver_invoked": False,
            "hardware": HARDWARE_STATUS,
            "note": "Read-only existing real FEMM result; not a new solve and not experimental validation.",
        }
        comparisons.append(row)
        rows_added += 1
    if rows_added == 0 and rows_skipped > 0:
        _make_skip(
            skips, kind="no_comparable_cases", source=source_label, path=path_str,
            reason="no readable matching case selected from reference artifact",
        )
    return {
        "available": True,
        "source": source_label,
        "path": path_str,
        "sha256": sha,
        "status": data.get("status"),
        "rows_added": rows_added,
        "rows_skipped": rows_skipped,
        "selection": selection_note,
    }


def _load_pm020_comparison(
    root: Path,
    comparisons: list[dict[str, Any]],
    skips: list[dict[str, Any]],
    warnings: list[str],
    ctx: dict[str, Any],
) -> dict[str, Any]:
    dir_path = root / _PM020_FOIL_REL
    json_rel = _PM020_FOIL_REL / "comparison.json"
    csv_rel = _PM020_FOIL_REL / "matrix.csv"
    json_path = root / json_rel
    csv_path = root / csv_rel
    rows: list[dict[str, Any]] = []
    source_rel = None
    sha = None
    maxwell_status = None
    scope = None
    if json_path.is_file():
        try:
            raw = _load_json_readonly(json_path)
            if isinstance(raw, dict) and isinstance(raw.get("rows"), list):
                rows = [r for r in raw["rows"] if isinstance(r, dict)]
                source_rel = str(json_rel).replace("\\", "/")
                sha = _safe_sha256(json_path)
                maxwell_status = raw.get("maxwell_status")
                scope = raw.get("scope")
            else:
                raise ValueError("comparison.json does not contain a rows list")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            _make_skip(skips, kind="file_unreadable", source="PM020_FOIL", path=str(json_rel).replace("\\", "/"), reason=f"cannot parse JSON: {exc}")
            warnings.append(f"PM020 foil comparison JSON unreadable: {exc}")
    if not rows and csv_path.is_file():
        try:
            with csv_path.open("r", encoding="utf-8", newline="") as handle:
                reader = csv.DictReader(handle)
                parsed_rows = []
                for raw_row in reader:
                    row: dict[str, Any] = {}
                    for key, val in raw_row.items():
                        if key in ("femm_source", "maxwell_source"):
                            row[key] = val
                        else:
                            try:
                                row[key] = float(val)
                            except (TypeError, ValueError):
                                row[key] = val
                    parsed_rows.append(row)
                rows = parsed_rows
                source_rel = str(csv_rel).replace("\\", "/")
                sha = _safe_sha256(csv_path)
        except OSError as exc:
            _make_skip(skips, kind="file_unreadable", source="PM020_FOIL", path=str(csv_rel).replace("\\", "/"), reason=f"cannot read CSV: {exc}")
    if not rows:
        if not json_path.is_file() and not csv_path.is_file():
            _make_skip(skips, kind="file_missing", source="PM020_FOIL", path=str(json_rel).replace("\\", "/"), reason="PM020 foil comparison.json/matrix.csv not found")
            warnings.append("External PM020 foil comparison source missing (comparison.json / matrix.csv).")
        elif source_rel is not None:
            _make_skip(skips, kind="no_cases", source="PM020_FOIL", path=source_rel, reason="no readable foil comparison rows")
        return {"available": bool(json_path.is_file() or csv_path.is_file()), "rows_added": 0, "source": "PM020_FOIL", "path": source_rel, "sha256": sha}

    # Cross-check the coupon geometry against stored dc_ohm when available.
    dc_expected = _PM020_RHO_OHM_M * _PM020_LENGTH_M / (_PM020_WIDTH_M * _PM020_THICKNESS_M)
    dc_stored = None
    if json_path.is_file():
        try:
            tmp = _load_json_readonly(json_path)
            if isinstance(tmp, dict) and _is_number(tmp.get("dc_ohm")):
                dc_stored = float(tmp["dc_ohm"])
        except (OSError, ValueError, json.JSONDecodeError):
            dc_stored = None
    geometry_check = {
        "length_m": _PM020_LENGTH_M,
        "width_m": _PM020_WIDTH_M,
        "thickness_m": _PM020_THICKNESS_M,
        "rho_ohm_m": _PM020_RHO_OHM_M,
        "dc_ohm_expected": dc_expected,
        "dc_ohm_stored": dc_stored,
        "dc_reference_consistent": dc_stored is None or _rel_close(dc_stored, dc_expected, 1e-6),
        "scope": scope or "PM020 foil comparison (scope text may be absent in CSV fallback)",
    }
    if dc_stored is not None and not geometry_check["dc_reference_consistent"]:
        warnings.append("PM020 foil dc_ohm does not match assumed 20 x 5 x 0.5 mm / 58 MS/m geometry; treat PM020 geometry match with caution.")

    rows_added = 0
    for row in rows:
        hz_raw = row.get("hz", row.get("frequency_hz"))
        if not _is_number(hz_raw):
            try:
                hz = float(hz_raw)
            except (TypeError, ValueError):
                _make_skip(skips, kind="unreadable_case", source="PM020_FOIL", path=source_rel or "PM020_FOIL", reason=f"invalid frequency hz={hz_raw!r}")
                continue
        else:
            hz = float(hz_raw)
        if not any(_rel_close(hz, target, 1e-6) for target in _TARGET_REFERENCE_FREQUENCIES_HZ):
            continue
        dowell_sym = row.get("dowell_symmetric")
        one_sided = row.get("one_sided_reference")
        if not _is_number(dowell_sym) or float(dowell_sym) <= 0:
            _make_skip(skips, kind="missing_fields", source="PM020_FOIL", path=source_rel or "PM020_FOIL", case_id=f"hz={hz:g}", reason="dowell_symmetric missing/invalid")
            continue
        dowell_sym = float(dowell_sym)
        try:
            engine_one_sided = float(dowell_foil_factor(_PM020_THICKNESS_M, hz, m_layers=1, rho_ohm_m=_PM020_RHO_OHM_M, mu_r=1.0))
        except (ValueError, OverflowError, ZeroDivisionError) as exc:
            _make_skip(skips, kind="recompute_failed", source="PM020_FOIL", path=source_rel or "PM020_FOIL", case_id=f"hz={hz:g}", reason=f"one-sided classical Dowell cross-check failed: {exc}")
            continue
        one_sided_diff = None
        if _is_number(one_sided) and float(one_sided) > 0:
            one_sided_diff = (engine_one_sided - float(one_sided)) / float(one_sided)
            if abs(one_sided_diff) > 1e-4:
                _make_skip(
                    skips, kind="reference_mismatch", source="PM020_FOIL", path=source_rel or "PM020_FOIL",
                    case_id=f"hz={hz:g}",
                    reason=f"engine one-sided Dowell F_R={engine_one_sided:.12g} != stored one_sided_reference={one_sided!r}",
                )
                continue
        match, mismatch_reason = _match_pm020_case(ctx, hz)
        for ext_key, model, tier in (("femm", "FEMM_2D_EXISTING", "L2_FEMM_2D_EXISTING"), ("maxwell", "MAXWELL_3D_EXISTING", "L3_MAXWELL_3D_EXISTING")):
            ext_val = row.get(ext_key)
            if not _is_number(ext_val) or float(ext_val) <= 0:
                _make_skip(skips, kind="missing_fields", source="PM020_FOIL", path=source_rel or "PM020_FOIL", case_id=f"hz={hz:g}", model=ext_key, reason=f"{ext_key} F_R missing/invalid")
                continue
            ext_val = float(ext_val)
            signed_err = (ext_val - dowell_sym) / dowell_sym
            source_tag = row.get(f"{ext_key}_source")
            row_out = {
                "source": "PM020_FOIL",
                "path": source_rel or str(csv_rel).replace("\\", "/"),
                "source_sha256": sha,
                "case_id": f"pm020_foil20x5x0p5_{hz:g}hz_{ext_key}",
                "topology": "single_foil_isolated",
                "frequency_hz": hz,
                "thickness_m": _PM020_THICKNESS_M,
                "width_m": _PM020_WIDTH_M,
                "length_m": _PM020_LENGTH_M,
                "n_layers": 1,
                "rho_ohm_m": _PM020_RHO_OHM_M,
                "mesh": None,
                "external_model": model,
                "external_data_tier": tier,
                "external_source_label": source_tag,
                "external_status": maxwell_status if ext_key == "maxwell" and isinstance(maxwell_status, str) else "STORED_EXISTING_RESULT",
                "reference_data_tier": "L1_DOWELL_SYMMETRIC_SINGLE_FOIL_STORED",
                "comparison_basis": "existing stored single-foil 20x5x0.5 mm comparison vs stored Dowell symmetric reference; no solver invoked",
                "external_f_r": ext_val,
                "dowell_f_r": dowell_sym,
                "dowell_reference_kind": "stored_dowell_symmetric_isolated_single_foil",
                "stored_one_sided_reference_f_r": float(one_sided) if _is_number(one_sided) else None,
                "engine_one_sided_f_r": engine_one_sided,
                "engine_one_sided_rel_diff": one_sided_diff,
                "dowell_recompute_rel_diff": one_sided_diff,
                "signed_rel_error": signed_err,
                "abs_rel_error": abs(signed_err),
                "external_below_dowell": ext_val < dowell_sym,
                "consistency": "CONSISTENT_RECOMPUTED_DOWELL_ONE_SIDED" if (one_sided_diff is None or abs(one_sided_diff) <= 1e-4) else "INCONSISTENT",
                "project_condition_match": match,
                "project_mismatch_reason": mismatch_reason,
                "solver_invoked": False,
                "hardware": HARDWARE_STATUS,
                "geometry_verification": geometry_check,
                "note": (
                    "Stored L3 Maxwell result is UNVERIFIED_LIVE in PM020 comparison.json and is not re-solved; "
                    "stored Dowell symmetric single-foil reference is an L1 analytical value."
                ) if ext_key == "maxwell" else (
                    "Read-only existing FEMM 2-D single-foil result; not a new solve and not field validation."
                ),
            }
            comparisons.append(row_out)
            rows_added += 1
    if rows_added == 0:
        _make_skip(skips, kind="no_comparable_cases", source="PM020_FOIL", path=source_rel or str(csv_rel).replace("\\", "/"), reason="no readable 100/400 kHz foil comparison rows")
    return {
        "available": True,
        "source": "PM020_FOIL",
        "path": source_rel,
        "sha256": sha,
        "rows_added": rows_added,
        "maxwell_status": maxwell_status,
        "geometry_verification": geometry_check,
        "scope": scope,
    }


def _load_known_v016(
    root: Path,
    skips: list[dict[str, Any]],
    warnings: list[str],
) -> dict[str, Any]:
    rel = _V016_REL
    path = root / rel
    path_str = str(rel).replace("\\", "/")
    fallback_text = (
        "Known prior conclusion from dowell_vs_femm_multilayer_v016: existing FEMM 2-D AC results "
        "were below Dowell 1-D closed-window F_R on the 4-layer 10 x 0.5 mm coupon by about 16-30% "
        "(signed (FEMM-Dowell)/Dowell), and both models gave interleaved < block (same direction). "
        "This is a model-form comparison, not field validation and not an explanation verified by fields."
    )
    if not path.is_file():
        _make_skip(skips, kind="file_missing", source="DOWELL_VS_FEMM_V016", path=path_str, reason="validation summary artifact not found")
        warnings.append(f"Known validation summary missing: {path_str}")
        return {
            "available": False,
            "source": "DOWELL_VS_FEMM_V016",
            "path": path_str,
            "known_conclusion": fallback_text,
            "source_missing": True,
        }
    try:
        data = _load_json_readonly(path)
        if not isinstance(data, dict):
            raise ValueError("JSON root is not an object")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        _make_skip(skips, kind="file_unreadable", source="DOWELL_VS_FEMM_V016", path=path_str, reason=f"cannot parse JSON: {exc}")
        warnings.append(f"Known validation summary unreadable: {path_str}: {exc}")
        return {
            "available": False,
            "source": "DOWELL_VS_FEMM_V016",
            "path": path_str,
            "known_conclusion": fallback_text,
            "source_missing": True,
        }
    sha = _safe_sha256(path)
    cases = data.get("cases") if isinstance(data.get("cases"), list) else []
    signed_errors = []
    below_count = 0
    same_direction_pairs = 0
    pair_count = 0
    by_pair: dict[tuple[float, str], dict[str, dict[str, Any]]] = {}
    for case in cases:
        if not isinstance(case, dict):
            continue
        comp = case.get("comparison") if isinstance(case.get("comparison"), dict) else {}
        err = comp.get("total_signed_rel_err")
        if _is_number(err):
            signed_errors.append(float(err))
        if _is_number(case.get("frequency_hz")) and isinstance(case.get("topology"), str):
            by_pair.setdefault((float(case["frequency_hz"]), str(case.get("mesh_tag"))), {})[case["topology"]] = case
        femm = case.get("femm", {}).get("f_r_total") if isinstance(case.get("femm"), dict) else None
        dow = case.get("dowell", {}).get("f_r_total") if isinstance(case.get("dowell"), dict) else None
        if _is_number(femm) and _is_number(dow) and float(femm) < float(dow):
            below_count += 1
    for pair in by_pair.values():
        if "block" in pair and "interleaved" in pair:
            b, i = pair["block"], pair["interleaved"]
            bf = b.get("femm", {}).get("f_r_total") if isinstance(b.get("femm"), dict) else None
            ifm = i.get("femm", {}).get("f_r_total") if isinstance(i.get("femm"), dict) else None
            bd = b.get("dowell", {}).get("f_r_total") if isinstance(b.get("dowell"), dict) else None
            idow = i.get("dowell", {}).get("f_r_total") if isinstance(i.get("dowell"), dict) else None
            if all(_is_number(v) for v in (bf, ifm, bd, idow)):
                pair_count += 1
                if float(bf) > float(ifm) and float(bd) > float(idow):
                    same_direction_pairs += 1
    overall = data.get("aggregates", {}).get("overall", {}) if isinstance(data.get("aggregates"), dict) else {}
    tv = overall.get("total_vs_dowell", {}) if isinstance(overall.get("total_vs_dowell"), dict) else {}
    min_err = min(signed_errors) if signed_errors else tv.get("min_signed_rel_err")
    max_err = max(signed_errors) if signed_errors else tv.get("max_signed_rel_err")
    mean_signed = (sum(signed_errors) / len(signed_errors)) if signed_errors else tv.get("mean_signed_rel_err")
    mean_abs = (sum(abs(v) for v in signed_errors) / len(signed_errors)) if signed_errors else tv.get("mean_abs_rel_err")
    text = (
        f"Existing {len(signed_errors) or tv.get('n_cases')} FEMM 2-D AC cases on the 4-layer "
        "10 x 0.5 mm coupon: FEMM total F_R is below Dowell 1-D closed-window reference in "
        f"{below_count or overall.get('femm_below_dowell_total_count', 'the recorded')} case(s); "
        f"signed error range {min_err*100:.2f}%..{max_err*100:.2f}% "
        f"(mean signed {mean_signed*100:.2f}%, mean abs {mean_abs*100:.2f}%). "
        f"Block/interleaved ordering is the same direction (interleaved < block) in "
        f"{same_direction_pairs}/{pair_count} recorded fine/coarse pair(s). "
        "This is a read-only comparison of model forms, not field validation and not an explanation proven by field sampling."
        if all(_is_number(v) for v in (min_err, max_err, mean_signed, mean_abs))
        else fallback_text
    )
    return {
        "available": True,
        "source": "DOWELL_VS_FEMM_V016",
        "path": path_str,
        "source_sha256": sha,
        "status": data.get("status"),
        "data_tier": "L1_DOWELL_vs_L2_FEMM_existing_reanalysis",
        "n_cases": len(signed_errors),
        "femm_below_dowell_count": below_count,
        "signed_rel_error_min": float(min_err) if _is_number(min_err) else None,
        "signed_rel_error_max": float(max_err) if _is_number(max_err) else None,
        "mean_signed_rel_error": float(mean_signed) if _is_number(mean_signed) else None,
        "mean_abs_rel_error": float(mean_abs) if _is_number(mean_abs) else None,
        "block_interleaved_same_direction_pairs": same_direction_pairs,
        "block_interleaved_pairs_checked": pair_count,
        "known_conclusion": text,
        "field_validated_explanation": False,
        "solver_invoked": False,
    }


def _build_comparisons(
    ctx: dict[str, Any],
    warnings: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    root = Path(REFERENCE_ROOT)
    comparisons: list[dict[str, Any]] = []
    skips: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    sources.append(
        _load_femm_multilayer_source(
            root, _FEMM_V015_REL, "FEMM_AC_MULTILAYER_V015",
            kind="femm_v015_multilayer_scan", comparisons=comparisons, skips=skips, warnings=warnings, ctx=ctx,
        )
    )
    sources.append(
        _load_femm_multilayer_source(
            root, _FEMM_V017_REL, "FEMM_AC_MULTILAYER_400K_V017",
            kind="femm_v017_400k_mesh", comparisons=comparisons, skips=skips, warnings=warnings, ctx=ctx,
        )
    )
    sources.append(_load_pm020_comparison(root, comparisons, skips, warnings, ctx))
    known_v016 = _load_known_v016(root, skips, warnings)

    # Mark source-level project mismatch skips if no extracted row from that source matches project conditions.
    by_source: dict[str, list[dict[str, Any]]] = {}
    for row in comparisons:
        by_source.setdefault(str(row["source"]), []).append(row)
    for source, rows in by_source.items():
        if rows and not any(bool(r.get("project_condition_match")) for r in rows):
            first = rows[0]
            _make_skip(
                skips,
                kind="project_mismatch",
                source=source,
                path=str(first.get("path")),
                reason=(
                    "current project conditions do not match any extracted case from this reference source "
                    "(section/frequency/layer order/current pattern); reference rows are reference-only"
                ),
            )

    comparison_table = [
        {
            "source": r.get("source"),
            "case_id": r.get("case_id"),
            "topology": r.get("topology"),
            "frequency_hz": r.get("frequency_hz"),
            "external_model": r.get("external_model"),
            "external_data_tier": r.get("external_data_tier"),
            "external_status": r.get("external_status"),
            "dowell_f_r": r.get("dowell_f_r"),
            "external_f_r": r.get("external_f_r"),
            "signed_rel_error": r.get("signed_rel_error"),
            "abs_rel_error": r.get("abs_rel_error"),
            "external_below_dowell": r.get("external_below_dowell"),
            "consistency": r.get("consistency"),
            "project_condition_match": r.get("project_condition_match"),
            "project_mismatch_reason": r.get("project_mismatch_reason"),
        }
        for r in comparisons
    ]
    matched_rows = [r for r in comparisons if r.get("project_condition_match")]
    summary = {
        "status": "COMPARED_REFERENCE_ONLY" if comparisons else "NO_COMPARABLE_REFERENCE_DATA",
        "disclaimer": _COMPARISON_DISCLAIMER,
        "solver_invoked": False,
        "hardware": HARDWARE_STATUS,
        "rows_total": len(comparisons),
        "rows_matched_to_project": len(matched_rows),
        "matched_case_ids": [r.get("case_id") for r in matched_rows],
        "sources": sources,
        "known_validation_v016": known_v016,
        "skipped_count": len(skips),
        "reference_tiers": {
            "analytical": "L1_DOWELL_1D_ANALYTICAL",
            "femm_multilayer": "L2_FEMM_2D_AC_EXISTING",
            "pm020_femm": "L2_FEMM_2D_EXISTING",
            "pm020_maxwell": "L3_MAXWELL_3D_EXISTING (UNVERIFIED_LIVE per comparison.json)",
        },
        "notes": [
            "All external values are existing read-only artifacts; this module never launches FEMM/Maxwell/AEDT.",
            "Signed error convention: (external - Dowell) / Dowell; negative means Dowell overestimates the external result.",
            "Project condition mismatches and missing/unreadable reference fields are recorded in comparison_skips and not silently dropped.",
            "Known V0.1.6 conclusion: FEMM below Dowell by about 16-30% on the 4-layer 10 x 0.5 mm coupon, block/interleaved same direction; no field-validated explanation is claimed.",
        ],
    }
    return comparisons, skips, summary, comparison_table


# ---------------------------------------------------------------------------
# Main API
# ---------------------------------------------------------------------------


def analyze_losses(project: dict[str, Any], operating: dict[str, Any] | None = None,
                   *, design: dict | None = None) -> dict[str, Any]:
    """Analyze copper/core losses, harmonics, gap sensitivity and reference comparisons.

    Parameters
    ----------
    project:
        Project mapping (e.g. ``projects/V1-STUDIO-DEMO/project.json``).  Not mutated.
    operating:
        Optional operating-point overrides (frequency, currents, temperature,
        harmonics/waveform, core B_pk, gap, ...).  Not mutated.

    Returns
    -------
    dict
        JSON-safe payload with keys ``ok, status, summary, layers, layer_table,
        harmonics, comparisons, comparison_table, comparison_skips,
        comparison_summary, core, gap, inputs, assumptions, limitations,
        warnings, provenance, hardware``.

    Raises
    ------
    ValueError
        On structurally invalid input, non-finite/negative values where positive
        or nonnegative values are required, malformed layer sequences/harmonic
        spectra/waveforms, inconsistent declared RMS (Parseval failure), or
        invalid gap-sensitivity parameters.  Missing optional inputs produce an
        UNVERIFIED/PARTIAL analysis instead of fabricated numbers.
    """
    if not isinstance(project, dict):
        raise ValueError(f"project must be a dict, got {type(project).__name__}")
    if operating is not None and not isinstance(operating, dict):
        raise ValueError(f"operating must be a dict or None, got {type(operating).__name__}")

    # Do not mutate caller input.
    from planarmag.studio.design_state import SCHEMA, resolve_design, winding_loss
    project_local = project
    if design is not None:
        from planarmag.studio.design_state import fingerprint, normalize_project
        if design['project_hash'] != fingerprint(normalize_project(project)):
            raise ValueError('Stale design passed to loss calculation')
    if design is None and project.get('design_schema') == SCHEMA:
        design = resolve_design(project)
    if design is not None:
        project_local = design['project']
        overrides = {k: operating[k] for k in ('primary_current_rms_a', 'secondary_current_rms_a')
                     if operating and k in operating}
        if overrides:
            project_local = {**project_local, 'winding': {**project_local['winding'], **overrides}}
            design = resolve_design(project_local)
            project_local = design['project']
    warnings: list[str] = []
    assumptions: list[str] = []

    wsrc = _winding_sources(project_local, operating)
    csrc = _core_sources(project_local, operating)

    frequency_hz, frequency_src = _numeric_alias(
        wsrc,
        (
            ("frequency_hz", 1.0),
            ("operating_frequency_hz", 1.0),
            ("switching_frequency_hz", 1.0),
            ("freq_hz", 1.0),
            ("fsw_hz", 1.0),
            ("frequency_khz", 1.0e3),
            ("frequency_mhz", 1.0e6),
        ),
        "frequency_hz",
        constraint="positive",
    )
    thickness_m, thickness_src = _numeric_alias(
        wsrc,
        (
            ("copper_thickness_m", 1.0),
            ("copper_foil_thickness_m", 1.0),
            ("foil_thickness_m", 1.0),
            ("copper_thickness", 1.0),
            ("foil_m", 1.0),
            ("thickness_m", 1.0),
            ("copper_thickness_mm", 1.0e-3),
            ("foil_thickness_mm", 1.0e-3),
            ("copper_thickness_um", 1.0e-6),
            ("foil_thickness_um", 1.0e-6),
            ("copper_thickness_µm", 1.0e-6),
        ),
        "copper thickness",
        constraint="positive",
    )
    width_m, width_src = _numeric_alias(
        wsrc,
        (
            ("copper_width_m", 1.0),
            ("foil_width_m", 1.0),
            ("winding_width_m", 1.0),
            ("conductor_width_m", 1.0),
            ("copper_width", 1.0),
            ("width_m", 1.0),
            ("copper_width_mm", 1.0e-3),
            ("foil_width_mm", 1.0e-3),
            ("copper_width_um", 1.0e-6),
            ("foil_width_um", 1.0e-6),
        ),
        "copper width",
        constraint="positive",
    )
    mean_turn_length_m, mlt_src = _numeric_alias(
        wsrc,
        (
            ("mean_turn_length_m", 1.0),
            ("mean_turn_length_mm", 1.0e-3),
            ("mean_turn_length_um", 1.0e-6),
            ("l_turn_m", 1.0),
            ("mtl_m", 1.0),
            ("turn_length_m", 1.0),
        ),
        "mean_turn_length_m",
        constraint="positive",
    )
    rho, copper_temp, rho_source = _resolve_copper_rho(wsrc, warnings, assumptions)
    layer_parse = _parse_layers(wsrc, warnings)
    layers = layer_parse["layers"]
    turn_info = _resolve_turns(wsrc, layers, warnings, assumptions)
    current_info = _resolve_currents(wsrc, layers, turn_info, warnings, assumptions)
    if design is None:
        copper = _compute_copper_loss(frequency_hz, thickness_m, width_m, mean_turn_length_m,
                                      rho, layers, turn_info, current_info, layer_parse,
                                      warnings, assumptions)
    else:
        copper_temp = (operating or {}).get('copper_temperature_c', project_local['winding']['copper_temperature_c'])
        copper = winding_loss(design, frequency_hz=frequency_hz, temperature_c=copper_temp)
        rho = copper['rho_ohm_m']
        rho_source = 'winding.sigma_s_m at 20 C and 0.00393/K'
        width_m = mean_turn_length_m = None
        assumptions.append('逐层中心线计算直流损耗。交流采用各层等效电流片和对称外场，端接另计。')
        if design['adjusted_width']:
            warnings.append('铜箔按窗口适配，损耗按层表中的实际宽度计算。')
    if design is not None and not any(src.get('b_pk_t') is not None for _, src in csrc):
        from planarmag.studio.design_theory import calculate_all
        flux = calculate_all(project_local, design=design)['summary'].get('b_pk_t')
        if flux is not None:
            csrc.append(('design_theory', {'b_pk_t': flux}))
    core = _core_loss(csrc, frequency_hz, warnings, assumptions)
    gap = _gap_analysis(csrc, wsrc, copper["f_r_total"], copper["p_total_w"], warnings, assumptions)
    harmonic_spec = _harmonic_spec(project_local, operating, frequency_hz, warnings, assumptions)
    if design is None:
        harmonic_result = _harmonic_losses(
            harmonic_spec, frequency_hz, thickness_m, width_m, mean_turn_length_m, rho,
            copper, layer_parse.get('layer_count'), current_info.get('layer_currents'),
            [layer['layer_id'] for layer in layers] if layers else None, warnings)
    elif project_local.get('waveform_feedback'):
        from planarmag.studio.wave_feedback import harmonic_copper
        harmonics = harmonic_copper(design, temperature_c=copper_temp)
        harmonic_result = dict(harmonics, total_copper_loss_w=harmonics['p_cu_harmonic_total_w'],
                               source='PLECS', complete=True, assumed_sinusoidal=False)
        copper['p_total_w'] = harmonics['p_cu_harmonic_total_w']
        copper['f_r_total'] = copper['p_total_w'] / copper['p_dc_total_w']
    else:
        sine = harmonic_spec.get('assumed_sinusoidal', False)
        harmonic_result = dict(source=harmonic_spec.get('source'), assumed_sinusoidal=sine,
                               complete=sine, total_copper_loss_w=copper['p_total_w'] if sine else None)
        if not sine:
            warnings.append('自定义频谱尚未绑定逐层电流，仅报告单频损耗。')
    # Attach harmonic totals to layer rows when available.
    if (
        harmonic_result.get("per_layer_applied")
        and isinstance(harmonic_result.get("per_layer_harmonic_totals_w"), list)
        and len(harmonic_result["per_layer_harmonic_totals_w"]) == len(copper["layer_rows"])
    ):
        for idx, row in enumerate(copper["layer_rows"]):
            total_h = float(harmonic_result["per_layer_harmonic_totals_w"][idx])
            row["p_harmonic_total_w"] = total_h
            if row.get("p_dc_w") is not None and float(row["p_dc_w"]) > 0:
                row["f_r_harmonic_effective"] = total_h / float(row["p_dc_w"])
                row["p_harmonic_excess_w"] = total_h - float(row["p_dc_w"])
    else:
        for row in copper["layer_rows"]:
            row.setdefault("p_harmonic_total_w", None)
            row.setdefault("f_r_harmonic_effective", None)
            row.setdefault("p_harmonic_excess_w", None)

    ctx = _project_context(
        layer_parse,
        copper,
        turn_info,
        current_info,
        frequency_hz,
        thickness_m,
        width_m,
        rho,
        mean_turn_length_m,
    )
    comparisons, comparison_skips, comparison_summary, comparison_table = _build_comparisons(ctx, warnings)

    # Overall status: copper/harmonic core scope drives it; comparisons are supplemental.
    copper_status = copper["copper_status"]
    if copper_status == "UNVERIFIED":
        status = "UNVERIFIED"
    elif copper_status == "VALID":
        if harmonic_spec.get("assumed_sinusoidal") or harmonic_result.get("complete") is False:
            status = "WARN"
        elif core.get("status") in ("UNVERIFIED", "COMPUTED_WITH_EXTRAPOLATION"):
            status = "WARN"
        elif core.get("status") == "COMPUTED_MATERIAL_RECORD":
            status = "WARN" if core.get("warnings") else "VALID"
        else:
            status = "VALID"
    else:
        status = "WARN"
    if harmonic_result.get("complete") is False and status == "VALID":
        status = "WARN"
    # Gap present without model is a scope warning; keep the primary copper status but include in warnings.
    warnings = _dedupe(warnings)
    assumptions = _dedupe(assumptions)
    limitations = list(_LIMITATIONS)

    p_cu = copper.get("p_total_w")
    core_p = core.get("p_core_w")
    total_copper_plus_core = (p_cu + core_p) if (p_cu is not None and core_p is not None) else None
    terminal = {}
    if design and design.get('layout'):
        from planarmag.studio.design_state import routed_losses
        terminal = routed_losses(design, temperature_c=copper_temp)
        assumptions.append('端接以实际支路、孔组和层中心跨距复算，单导轨分流为直流灵敏度估计。')
    summary: dict[str, Any] = {
        'terminal': terminal or None, 'p_via_w': terminal.get('p_via_w'),
        'p_term_w': terminal.get('p_term_w'), 'p_other_w': terminal.get('p_term_w'),
        'conduction_loss_w': (p_cu + terminal['p_via_w'] + terminal['p_term_w']) if terminal else None,
        "frequency_hz": frequency_hz,
        'geometry_hash': design['geometry_hash'] if design else None,
        'layout_hash': design.get('layout_hash') if design else None,
        'actual_width_m': design['width_m'] if design else None,
        "layer_count": layer_parse.get("layer_count"),
        "layer_sequence": layer_parse.get("sequence"),
        "topology": layer_parse.get("topology"),
        "copper_model_method": copper.get("model_method"),
        "layer_resolved_used": copper.get("layer_resolved_used"),
        "layer_resolved_applicable": copper.get("layer_resolved_applicable"),
        "fallback_reason": copper.get("fallback_reason"),
        "m_layers_classical_equivalent": copper.get("m_classical"),
        "thickness_m": thickness_m,
        "width_m": width_m,
        "mean_turn_length_m": mean_turn_length_m,
        "rho_ohm_m": rho,
        "conductivity_s_m": (1.0 / rho) if rho else None,
        "copper_temperature_c": copper_temp,
        "rho_source": rho_source,
        "penetration_ratio_delta": (
            thickness_m / math.sqrt(rho / (math.pi * frequency_hz * MU_0_H_PER_M * 1.0))
            if (frequency_hz and thickness_m and rho and frequency_hz > 0 and thickness_m > 0 and rho > 0)
            else None
        ),
        "skin_depth_m": (
            math.sqrt(rho / (math.pi * frequency_hz * MU_0_H_PER_M * 1.0))
            if (frequency_hz and rho and frequency_hz > 0 and rho > 0)
            else None
        ),
        "f_r_total": copper.get("f_r_total"),
        "f_r": copper.get("f_r_total"),
        "p_dc_total_w": copper.get("p_dc_total_w"),
        "p_cu_total_w": p_cu,
        "p_cu_w": p_cu,
        "p_cu_excess_w": (p_cu - copper["p_dc_total_w"]) if (p_cu is not None and copper.get("p_dc_total_w") is not None) else None,
        "p_cu_per_m_w": copper.get("p_total_w_per_m"),
        "p_dc_per_m_w": copper.get("p_dc_w_per_m"),
        "r_dc_ohm_per_m": copper.get("r_dc_ohm_per_m"),
        "r_dc_per_turn_ohm": copper.get("r_dc_per_turn_ohm"),
        "r_dc_effective_ohm": copper.get("r_dc_effective_ohm"),
        "r_ac_effective_ohm": copper.get("r_ac_effective_ohm"),
        "i_ref_a": copper.get("i_ref_a"),
        "i_ref_source": copper.get("i_ref_source"),
        "primary_current_rms_a": current_info.get("primary_current_rms_a"),
        "secondary_current_rms_a": current_info.get("secondary_current_rms_a"),
        "current_source": current_info.get("layer_current_source"),
        "harmonics_source": harmonic_result.get("source"),
        "harmonics_assumed_sinusoidal": harmonic_result.get("assumed_sinusoidal"),
        "thd_percent": harmonic_result.get("thd_percent"),
        "p_cu_harmonic_total_w": harmonic_result.get("total_copper_loss_w"),
        "p_cu_with_harmonics_w": harmonic_result.get("total_copper_loss_w"),
        "p_dc_harmonic_loss_w": harmonic_result.get("dc_loss_w"),
        "core_loss_status": core.get("status"),
        "core_loss_w": core_p,
        "core_loss_pv_w_m3": core.get("pv_w_m3"),
        "core_loss_method": core.get("method"),
        "total_copper_plus_core_w": total_copper_plus_core,
        "gap_m": gap.get("gap_m"),
        "gap_status": gap.get("status"),
        "gap_fringe_applied": gap.get("applied"),
        "f_r_gap_adjusted": gap.get("f_r_gap_adjusted"),
        "p_cu_gap_adjusted_w": gap.get("p_cu_gap_adjusted_w"),
        "comparison_rows": len(comparisons),
        "comparison_rows_matched_to_project": comparison_summary.get("rows_matched_to_project", 0),
        "overall_status_reason": (
            "layer-resolved Dowell and complete harmonics/core inputs"
            if status == "VALID"
            else (
                "missing inputs or classical fallback (UNVERIFIED)"
                if status == "UNVERIFIED"
                else "computed with assumptions/warnings (sinusoidal assumption, unverified core or truncated harmonics)"
            )
        ),
        "hardware": HARDWARE_STATUS,
    }
    summary = {
        k: (float(v) if isinstance(v, float) and math.isfinite(v) else v)
        for k, v in summary.items()
    }

    inputs_normalized = {
        "frequency_hz": frequency_hz,
        "frequency_source": frequency_src,
        "copper_thickness_m": thickness_m,
        "copper_thickness_source": thickness_src,
        "copper_width_m": width_m,
        "copper_width_source": width_src,
        "mean_turn_length_m": mean_turn_length_m,
        "mean_turn_length_source": mlt_src,
        "rho_ohm_m": rho,
        "copper_temperature_c": copper_temp,
        "rho_source": rho_source,
        "layer_sequence": layer_parse.get("sequence"),
        "layer_count": layer_parse.get("layer_count"),
        "topology_guess": layer_parse.get("topology"),
        "primary_current_rms_a": current_info.get("primary_current_rms_a"),
        "secondary_current_rms_a": current_info.get("secondary_current_rms_a"),
        "layer_currents_signed_a": current_info.get("layer_currents"),
        "layer_current_source": current_info.get("layer_current_source"),
        "turns": turn_info.get("side_summary"),
        "gap_m": gap.get("gap_m"),
        "core": {
            "material": core.get("material"),
            "b_pk_t": core.get("b_pk_t"),
            "temperature_c": core.get("temperature_c"),
            "ve_m3": core.get("ve_m3"),
            "steinmetz": None if core.get("k_si") is None else {"k": core.get("k_si"), "alpha": core.get("alpha"), "beta": core.get("beta")},
        },
        "harmonic_source": harmonic_spec.get("source"),
        "harmonics_relative": harmonic_spec.get("components"),
        "dc_current_a": harmonic_spec.get("dc_a"),
    }

    result: dict[str, Any] = {
        "ok": True,
        "status": status,
        "schema_version": SCHEMA_VERSION,
        "model_version": MODEL_VERSION,
        "summary": summary,
        "layers": copper["layer_rows"],
        "layer_table": copper["layer_rows"],
        "harmonics": harmonic_result,
        "comparisons": comparisons,
        "comparison_table": comparison_table,
        "comparison_skips": comparison_skips,
        "comparison_summary": comparison_summary,
        "core": core,
        "gap": gap,
        "inputs": inputs_normalized,
        "assumptions": assumptions,
        "limitations": limitations,
        "warnings": warnings,
        "provenance": {
            "module": "planarmag.studio.loss_analyzer",
            "schema_version": SCHEMA_VERSION,
            "model_version": MODEL_VERSION,
            "engine_modules": [
                "planarmag.solvers.dowell.engine",
                "planarmag.analytical.conductor",
                "planarmag.analytical.core_loss",
                "planarmag.analytical.core_materials (read-only material lookup only)",
            ],
            "analysis_type": "offline_deterministic_L0_L1",
            "solver_invoked": False,
            "rpc_or_network_invoked": False,
            "comparison_read_only_sources": comparison_summary.get("sources"),
            "hardware": HARDWARE_STATUS,
        },
        "hardware": HARDWARE_STATUS,
    }
    _assert_all_finite(result, "loss_analyzer.result")
    # Final strict JSON sanity (no NaN/Inf; caller can serialize directly).
    json.dumps(result, allow_nan=False)
    return result


compare_loss_models = analyze_losses
