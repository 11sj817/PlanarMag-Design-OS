"""Deterministic L0 conductor calculations (SI units).

All functions validate inputs, use SI units and return SI units.  Engineering-unit
conversion belongs to the caller/reporting layer.  These formulas are deliberately
simple so that every number can be independently reproduced by hand.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from planarmag.core.constants import (
    COPPER_ALPHA_20_PER_K,
    COPPER_RHO_20_OHM_M,
    MU_0_H_PER_M,
    REFERENCE_TEMP_C,
)


def _require_positive(name: str, value: float) -> None:
    if not (value > 0.0 and math.isfinite(value)):
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")


def _require_nonnegative_finite(name: str, value: float) -> None:
    if not (value >= 0.0 and math.isfinite(value)):
        raise ValueError(f"{name} must be a finite number >= 0, got {value!r}")


def _require_int_ge(name: str, value: int, minimum: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")


def copper_resistivity(
    temp_c: float = REFERENCE_TEMP_C,
    rho20_ohm_m: float = COPPER_RHO_20_OHM_M,
    alpha20_per_k: float = COPPER_ALPHA_20_PER_K,
) -> float:
    """Linear temperature correction rho(T) = rho20 * (1 + alpha20 * (T - 20)).

    The fit is intended for normal engineering temperatures (roughly 0-200 degC).
    Inputs below absolute zero, non-finite values, or conditions that make the
    linear model non-positive are rejected instead of silently returning negative
    or NaN resistivity.
    """
    _require_positive("rho20_ohm_m", rho20_ohm_m)
    _require_positive("alpha20_per_k", alpha20_per_k)
    if not math.isfinite(temp_c):
        raise ValueError(f"temp_c must be finite, got {temp_c!r}")
    if temp_c <= -273.15:
        raise ValueError("temp_c must be above absolute zero")
    rho = rho20_ohm_m * (1.0 + alpha20_per_k * (temp_c - REFERENCE_TEMP_C))
    if not (rho > 0.0 and math.isfinite(rho)):
        raise ValueError(
            f"linear copper resistivity model is non-positive/non-finite at {temp_c} degC; "
            "use a physically valid material model for cryogenic temperatures"
        )
    return rho


def skin_depth(
    frequency_hz: float,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
    mu_r: float = 1.0,
) -> float:
    """Electromagnetic skin depth delta = sqrt(rho / (pi * f * mu0 * mu_r))."""
    _require_positive("frequency_hz", frequency_hz)
    _require_positive("rho_ohm_m", rho_ohm_m)
    _require_positive("mu_r", mu_r)
    return math.sqrt(rho_ohm_m / (math.pi * frequency_hz * MU_0_H_PER_M * mu_r))


# ---------------------------------------------------------------------------
# Via / plated through-hole barrel (DC, straight cylindrical barrel)
# ---------------------------------------------------------------------------


def via_barrel_area(finished_diameter_m: float, plating_thickness_m: float) -> float:
    """Cross-sectional copper area of a plated via barrel.

    A = pi * t * (d_finished + t), i.e. annular area between the finished hole
    and the outer barrel surface.  Solder mask/plugging and pad area are excluded.
    """
    _require_positive("finished_diameter_m", finished_diameter_m)
    _require_positive("plating_thickness_m", plating_thickness_m)
    return math.pi * plating_thickness_m * (finished_diameter_m + plating_thickness_m)


def via_dc_resistance(
    finished_diameter_m: float,
    plating_thickness_m: float,
    effective_length_m: float,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
) -> float:
    """Single-via DC barrel resistance R = rho * L / A."""
    _require_positive("effective_length_m", effective_length_m)
    _require_positive("rho_ohm_m", rho_ohm_m)
    area = via_barrel_area(finished_diameter_m, plating_thickness_m)
    return rho_ohm_m * effective_length_m / area


def via_current_density(current_per_via_a: float, finished_diameter_m: float, plating_thickness_m: float) -> float:
    """Average current density in one via barrel (A/m^2)."""
    if not math.isfinite(current_per_via_a):
        raise ValueError(f"current_per_via_a must be finite, got {current_per_via_a!r}")
    area = via_barrel_area(finished_diameter_m, plating_thickness_m)
    return current_per_via_a / area


def parallel_via_loss(
    total_current_rms_a: float,
    n_vias: int,
    single_via_resistance_ohm: float,
    sharing_factor: float = 1.0,
) -> float:
    """Total barrel loss of N parallel vias.

    sharing_factor = N * sum(I_k^2) / I_total^2 >= 1.  It is 1 for ideal equal
    sharing and >1 for non-uniform sharing.  Default 1.0 is an ideal assumption.
    """
    _require_int_ge("n_vias", n_vias, 1)
    _require_positive("single_via_resistance_ohm", single_via_resistance_ohm)
    _require_nonnegative_finite("total_current_rms_a", total_current_rms_a)
    if not (sharing_factor >= 1.0 and math.isfinite(sharing_factor)):
        raise ValueError("sharing_factor must be finite and >= 1.0")
    return sharing_factor * single_via_resistance_ohm * total_current_rms_a**2 / n_vias


def min_vias_for_loss(
    total_current_rms_a: float,
    single_via_resistance_ohm: float,
    loss_budget_w: float,
    sharing_factor: float = 1.0,
) -> int:
    """Smallest integer N such that barrel loss <= budget."""
    _require_positive("loss_budget_w", loss_budget_w)
    _require_positive("single_via_resistance_ohm", single_via_resistance_ohm)
    _require_nonnegative_finite("total_current_rms_a", total_current_rms_a)
    if not (sharing_factor >= 1.0 and math.isfinite(sharing_factor)):
        raise ValueError("sharing_factor must be finite and >= 1.0")
    n_cont = sharing_factor * single_via_resistance_ohm * total_current_rms_a**2 / loss_budget_w
    return max(1, math.ceil(n_cont - 1e-12))


def required_via_diameter(
    total_current_rms_a: float,
    n_vias: int,
    plating_thickness_m: float,
    effective_length_m: float,
    loss_budget_w: float,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
    sharing_factor: float = 1.0,
) -> float:
    """Invert the DC barrel-loss constraint for finished hole diameter.

    Raises ValueError if inputs are invalid or even a zero-diameter hole cannot
    meet the budget under the stated length, plating, N and sharing assumptions.
    """
    _require_int_ge("n_vias", n_vias, 1)
    _require_positive("total_current_rms_a", total_current_rms_a)
    _require_positive("loss_budget_w", loss_budget_w)
    _require_positive("plating_thickness_m", plating_thickness_m)
    _require_positive("effective_length_m", effective_length_m)
    _require_positive("rho_ohm_m", rho_ohm_m)
    if not (sharing_factor >= 1.0 and math.isfinite(sharing_factor)):
        raise ValueError("sharing_factor must be finite and >= 1.0")
    r_allow = loss_budget_w * n_vias / (sharing_factor * total_current_rms_a**2)
    diameter = rho_ohm_m * effective_length_m / (math.pi * plating_thickness_m * r_allow) - plating_thickness_m
    if diameter <= 0.0 or not math.isfinite(diameter):
        raise ValueError(
            "loss budget cannot be achieved by increasing the drilled hole alone "
            f"(required finished diameter would be {diameter:.6e} m); increase N, plating or length budget"
        )
    return diameter


def min_vias_for_current_density(
    total_current_rms_a: float,
    j_limit_a_per_m2: float,
    finished_diameter_m: float,
    plating_thickness_m: float,
    sharing_factor: float = 1.0,
) -> int:
    """Smallest N for average barrel current density <= j_limit (ideal equal sharing).

    Optional ``sharing_factor`` >= 1 lets the caller screen non-uniform sharing by
    requiring ``max(I_per_via)=sharing_factor*I_total/N`` to stay below the same
    average current-density limit.  Default 1.0 is the ideal equal-sharing case.
    """
    _require_positive("j_limit_a_per_m2", j_limit_a_per_m2)
    _require_nonnegative_finite("total_current_rms_a", total_current_rms_a)
    if not (sharing_factor >= 1.0 and math.isfinite(sharing_factor)):
        raise ValueError("sharing_factor must be finite and >= 1.0")
    area = via_barrel_area(finished_diameter_m, plating_thickness_m)
    return max(1, math.ceil(sharing_factor * total_current_rms_a / (j_limit_a_per_m2 * area) - 1e-12))


# ---------------------------------------------------------------------------
# Foil / PCB copper layer (DC)
# ---------------------------------------------------------------------------


def foil_cross_section(width_m: float, thickness_m: float) -> float:
    _require_positive("width_m", width_m)
    _require_positive("thickness_m", thickness_m)
    return width_m * thickness_m


def foil_dc_resistance(
    length_m: float,
    width_m: float,
    thickness_m: float,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
) -> float:
    _require_positive("length_m", length_m)
    _require_positive("rho_ohm_m", rho_ohm_m)
    return rho_ohm_m * length_m / foil_cross_section(width_m, thickness_m)


def foil_current_density(current_a: float, width_m: float, thickness_m: float) -> float:
    if not math.isfinite(current_a):
        raise ValueError(f"current_a must be finite, got {current_a!r}")
    return current_a / foil_cross_section(width_m, thickness_m)


def required_foil_width(
    current_a: float,
    thickness_m: float,
    j_limit_a_per_m2: float,
) -> float:
    _require_positive("j_limit_a_per_m2", j_limit_a_per_m2)
    _require_positive("thickness_m", thickness_m)
    if not math.isfinite(current_a):
        raise ValueError(f"current_a must be finite, got {current_a!r}")
    return abs(current_a) / (j_limit_a_per_m2 * thickness_m)


@dataclass(frozen=True)
class ViaPoint:
    finished_diameter_m: float
    plating_thickness_m: float
    barrel_area_m2: float
    single_via_resistance_ohm: float
    min_vias_loss: int
    loss_at_min_vias_w: float
    n_vias_used: int
    average_current_per_via_a: float
    average_current_density_a_per_m2: float
    total_loss_w: float
    loss_per_via_w: float
    copper_volume_m3: float

    def as_dict(self) -> dict[str, float | int]:
        return {
            "finished_diameter_m": self.finished_diameter_m,
            "plating_thickness_m": self.plating_thickness_m,
            "barrel_area_m2": self.barrel_area_m2,
            "single_via_resistance_ohm": self.single_via_resistance_ohm,
            "min_vias_loss": self.min_vias_loss,
            "loss_at_min_vias_w": self.loss_at_min_vias_w,
            "n_vias_used": self.n_vias_used,
            "average_current_per_via_a": self.average_current_per_via_a,
            "average_current_density_a_per_m2": self.average_current_density_a_per_m2,
            "total_loss_w": self.total_loss_w,
            "loss_per_via_w": self.loss_per_via_w,
            "copper_volume_m3": self.copper_volume_m3,
        }


def via_point(
    finished_diameter_m: float,
    plating_thickness_m: float,
    effective_length_m: float,
    total_current_rms_a: float,
    loss_budget_w: float,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
    sharing_factor: float = 1.0,
    n_vias_override: int | None = None,
) -> ViaPoint:
    """Evaluate one via geometry candidate.

    The reported average current density is the mean barrel current (I_total/N)
    divided by barrel area.  When sharing_factor > 1, loss is multiplied by the
    actual non-uniform sharing factor while the current-density field remains the
    mean value; use min_vias_for_current_density(..., sharing_factor) to constrain
    the peak via current density.
    """
    _require_nonnegative_finite("total_current_rms_a", total_current_rms_a)
    area = via_barrel_area(finished_diameter_m, plating_thickness_m)
    r_single = via_dc_resistance(finished_diameter_m, plating_thickness_m, effective_length_m, rho_ohm_m)
    n_min = min_vias_for_loss(total_current_rms_a, r_single, loss_budget_w, sharing_factor)
    n_used = n_vias_override if n_vias_override is not None else n_min
    _require_int_ge("n_vias_override", n_used, 1)
    loss_min = parallel_via_loss(total_current_rms_a, n_min, r_single, sharing_factor)
    loss_used = parallel_via_loss(total_current_rms_a, n_used, r_single, sharing_factor)
    i_via = total_current_rms_a / n_used
    return ViaPoint(
        finished_diameter_m=finished_diameter_m,
        plating_thickness_m=plating_thickness_m,
        barrel_area_m2=area,
        single_via_resistance_ohm=r_single,
        min_vias_loss=n_min,
        loss_at_min_vias_w=loss_min,
        n_vias_used=n_used,
        average_current_per_via_a=i_via,
        average_current_density_a_per_m2=i_via / area,
        total_loss_w=loss_used,
        loss_per_via_w=loss_used / n_used,
        copper_volume_m3=area * effective_length_m * n_used,
    )
