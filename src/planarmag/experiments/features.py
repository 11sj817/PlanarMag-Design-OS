"""Physics-informed feature engineering for FEMM DC via-array coupons."""

from __future__ import annotations

import math
from typing import Any

from planarmag.analytical.conductor import copper_resistivity, via_barrel_area, via_dc_resistance
from planarmag.core.constants import COPPER_RHO_20_OHM_M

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
