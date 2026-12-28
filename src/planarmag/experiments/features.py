"""Physics-informed feature engineering for FEMM DC via-array coupons."""

from __future__ import annotations

import math
from typing import Any

from planarmag.analytical.conductor import copper_resistivity, via_barrel_area, via_dc_resistance
from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.core.io import canonical_json, sha256_text

TARGET_NAME = "geometry_factor_total"
TARGET_UNIT = "1"
TARGET_DESCRIPTION = (
    "K_geom,dc = R_total,eff(FEMM + analytical barrel) / R_total,ideal(areas), where "
    "R_ideal = rho*L_inlet/(W*t) + R_via_single/N.  Dimensionless DC geometry/current-sharing correction."
)

FEATURE_NAMES = [
    "inv_sqrt_n",
    "log_n",
    "staggered",
    "n_rows",
    "d_over_px",
    "d_over_py",
    "px_over_py",
    "inlet_over_width",
]

# Raw geometry / material inputs that the 8-D feature vector collapses or drops
# (e.g. plating_um, barrel_length_mm, copper_thickness_um, temp_c).  They are
# normalized separately so the applicability domain covers the full physical
# design, not only the derived 8-D feature box.  ``n_vias`` (rows*cols), the
# 8-D features and ``family`` are derived values and are intentionally excluded.
RAW_DOMAIN_PARAMS = [
    "n_rows",
    "n_cols",
    "pitch_x_mm",
    "pitch_y_mm",
    "finished_diameter_mm",
    "plating_um",
    "barrel_length_mm",
    "inlet_length_mm",
    "pad_width_mm",
    "edge_margin_mm",
    "copper_thickness_um",
    "temp_c",
]
RAW_DOMAIN_INT_PARAMS = ("n_rows", "n_cols")
# Same ambient default as design_to_params / ideal_total_dc_resistance_ohm.
RAW_PARAM_DEFAULTS: dict[str, float] = {"temp_c": 20.0}
RAW_PARAM_ABS_TOL = 1e-9


def normalize_raw_param_value(name: str, value: Any) -> float:
    """Canonical finite numeric value for one raw design parameter.

    Rows/cols must be integral.  Engineering-unit floats are rounded to 12
    significant digits so float formatting noise (e.g. 0.30000000000000004)
    maps to the same canonical value; -0.0 is normalized to 0.0.
    """
    if isinstance(value, bool) or value is None:
        raise ValueError(f"raw parameter {name!r} must be a finite number, got {value!r}")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"raw parameter {name!r} must be numeric, got {value!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"raw parameter {name!r} must be finite, got {value!r}")
    if name in RAW_DOMAIN_INT_PARAMS:
        rounded = round(number)
        if abs(number - rounded) > RAW_PARAM_ABS_TOL:
            raise ValueError(f"raw parameter {name!r} must be an integer, got {value!r}")
        return float(int(rounded))
    canonical = float(f"{number:.12g}")
    return 0.0 if canonical == 0.0 else canonical


def raw_param_value(params: dict[str, Any], name: str) -> float:
    """Return one normalized raw parameter, applying documented defaults."""
    if name in params and params[name] is not None:
        return normalize_raw_param_value(name, params[name])
    if name in RAW_PARAM_DEFAULTS:
        return normalize_raw_param_value(name, RAW_PARAM_DEFAULTS[name])
    raise KeyError(f"missing raw parameter {name!r}")


def raw_param_vector(params: dict[str, Any], names: list[str] | None = None) -> list[float]:
    """Normalized numeric raw-parameter vector in ``RAW_DOMAIN_PARAMS`` order."""
    selected = list(RAW_DOMAIN_PARAMS if names is None else names)
    return [raw_param_value(params, name) for name in selected]


def physical_design_key(params: dict[str, Any]) -> dict[str, Any]:
    """Canonical JSON-serializable physical design key.

    Built from every raw geometry/material parameter (including ``n_rows`` /
    ``n_cols`` directly and the plating/barrel/copper/temperature inputs that
    the 8-D features omit).  Derived fields such as ``n_vias``, ``family`` and
    the feature vector are ignored, so the same physical design produces the
    same key across datasets regardless of extra bookkeeping fields.
    """
    if "pattern" not in params or params["pattern"] is None:
        raise KeyError("missing raw design parameter 'pattern'")
    key: dict[str, Any] = {}
    for name in RAW_DOMAIN_PARAMS:
        value = raw_param_value(params, name)
        key[name] = int(value) if name in RAW_DOMAIN_INT_PARAMS else value
        if name == "n_cols":
            key["pattern"] = str(params["pattern"])
    return key


def physical_design_key_json(params: dict[str, Any]) -> str:
    """Canonical compact JSON string usable as a hashable dedup key."""
    return canonical_json(physical_design_key(params))


def physical_design_hash(params: dict[str, Any]) -> str:
    """SHA-256 hex digest of the canonical physical design key."""
    return sha256_text(physical_design_key_json(params))


def coupon_params_dict(coupon: Any) -> dict[str, float | int | str]:
    """Design vector stored in the database (engineering units explicitly named)."""
    return {
        "n_rows": int(coupon.n_rows),
        "n_cols": int(coupon.n_cols),
        "n_vias": int(coupon.n_rows * coupon.n_cols),
        "pattern": coupon.pattern,
        "pitch_x_mm": coupon.pitch_x_m * 1e3,
        "pitch_y_mm": coupon.pitch_y_m * 1e3,
        "finished_diameter_mm": coupon.finished_diameter_m * 1e3,
        "plating_um": coupon.plating_thickness_m * 1e6,
        "barrel_length_mm": coupon.barrel_length_m * 1e3,
        "inlet_length_mm": coupon.inlet_length_m * 1e3,
        "pad_width_mm": coupon.pad_width_m * 1e3,
        "edge_margin_mm": coupon.edge_margin_m * 1e3,
        "copper_thickness_um": coupon.copper_thickness_m * 1e6,
    }


def family_id(params: dict[str, Any]) -> str:
    return f"r{int(params['n_rows'])}_{params['pattern']}"


def params_to_features(params: dict[str, Any]) -> dict[str, float]:
    n = float(params["n_vias"])
    px = float(params["pitch_x_mm"])
    py = float(params["pitch_y_mm"])
    d = float(params["finished_diameter_mm"])
    return {
        "inv_sqrt_n": 1.0 / math.sqrt(n),
        "log_n": math.log(n),
        "staggered": 1.0 if params["pattern"] == "staggered" else 0.0,
        "n_rows": float(params["n_rows"]),
        "d_over_px": d / px,
        "d_over_py": d / py,
        "px_over_py": px / py,
        "inlet_over_width": float(params["inlet_length_mm"]) / float(params["pad_width_mm"]),
    }


def feature_vector(params: dict[str, Any], names: list[str] | None = None) -> list[float]:
    f = params_to_features(params)
    names = names or FEATURE_NAMES
    return [f[n] for n in names]


def ideal_total_dc_resistance_ohm(params: dict[str, Any], rho_20: float = COPPER_RHO_20_OHM_M) -> float:
    """Deterministic physics baseline: R_sheet_ideal + R_barrel_single / N."""
    rho = copper_resistivity(float(params.get("temp_c", 20.0)), rho_20)
    l_in = float(params["inlet_length_mm"]) * 1e-3
    w = float(params["pad_width_mm"]) * 1e-3
    t = float(params["copper_thickness_um"]) * 1e-6
    d = float(params["finished_diameter_mm"]) * 1e-3
    tp = float(params["plating_um"]) * 1e-6
    lb = float(params["barrel_length_mm"]) * 1e-3
    n = int(params["n_vias"])
    r_sheet = rho * l_in / (w * t)
    r_via = via_dc_resistance(d, tp, lb, rho)
    return r_sheet + r_via / n
