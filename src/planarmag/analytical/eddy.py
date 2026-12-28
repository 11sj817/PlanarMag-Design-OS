"""Exact 1-D slab eddy-current reference (L0, SI units).

Independent analytical benchmark for Maxwell 3-D single-foil / copper-slab eddy
current simulations.  The slab is infinite in the length (current) and width
directions and finite in thickness ``h``; properties ``rho`` and ``mu_r`` are
uniform, linear, isotropic and frequency independent; fields are sinusoidal
steady state with time convention ``exp(+j*omega*t)``.

Boundary condition / definition
-------------------------------
The closed-form result below assumes a *one-sided* tangential magnetic field:
``H = 0`` at the back face (z = 0, magnetic-wall / symmetry-plane condition)
and ``H = K`` at the front face (z = h), where ``K = I / width`` is the total
sheet current along the length.  This is the classical Dowell (1966)
single-layer foil convention.  With

    delta = sqrt(rho / (pi * f * mu0 * mu_r))     [m]
    Delta = h / delta
    gamma = sqrt(j * omega * mu0 * mu_r / rho) = (1 + j) / delta
    z = gamma * h = (1 + j) * Delta

the complex internal impedance per square is::

    Z_square = (rho / h) * z * coth(z)            [ohm per square]

and the AC/DC resistance factor is::

    F_R = R_ac / R_dc = Re[z * coth(z)]
        = Delta * (sinh(2*Delta) + sin(2*Delta))
                  / (cosh(2*Delta) - cos(2*Delta))

Limits: DC (Delta -> 0) ``F_R -> 1``; high frequency (Delta -> infinity)
``F_R -> Delta`` and ``Z_square -> (1 + j) * rho / delta`` (surface impedance;
the imaginary part equals the real part and internal inductance vanishes).

An isolated slab with *symmetric* fields on both faces (``H = +-K/2``) would
instead have ``Z_square = (rho/h) * (z/2) * coth(z/2)`` and a high-frequency
limit ``F_R -> Delta/2``.  That is a different boundary condition and is NOT
what this module returns.  Length ends, vias/terminations, fringing fields,
3-D current crowding, core loss and temperature-dependent material properties
are outside this strictly 1-D model.
"""

from __future__ import annotations

import cmath
import math

from planarmag.analytical.conductor import skin_depth
from planarmag.core.constants import COPPER_RHO_20_OHM_M

__all__ = [
    "slab_ac_resistance_factor",
    "slab_dc_resistance_ohm",
    "slab_impedance_per_square",
]


def _require_positive(name: str, value: float) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not (math.isfinite(float(value)) and float(value) > 0.0)
    ):
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")


def _penetration_ratio(
    thickness_m: float,
    frequency_hz: float,
    rho_ohm_m: float,
    mu_r: float,
) -> float:
    _require_positive("thickness_m", thickness_m)
    _require_positive("frequency_hz", frequency_hz)
    _require_positive("rho_ohm_m", rho_ohm_m)
    _require_positive("mu_r", mu_r)
    return thickness_m / skin_depth(frequency_hz, rho_ohm_m, mu_r)


def _z_coth_z(delta: float) -> complex:
    """Stable evaluation of ``z * coth(z)`` for ``z = (1 + j) * delta``.

    * ``delta < 0.1``: Bernoulli series ``1 + z^2/3 - z^4/45 + 2*z^6/945
      - z^8/4725 + 2*z^10/93555`` avoids cancellation in cosh/sinh for thin
      slabs while retaining the small internal-inductance term.
    * ``delta >= 20``: exponentially scaled form ``z * (1 + 2*exp(-2z) /
      (1 - exp(-2z)))`` avoids overflow in sinh/cosh for thick slabs.
    * otherwise: direct ``z * cosh(z) / sinh(z)``.
    """
    if delta < 0.1:
        z2 = complex(0.0, 2.0 * delta * delta)  # ((1 + j) * delta)^2 = 2j * delta^2
        z4 = z2 * z2
        z6 = z4 * z2
        z8 = z4 * z4
        z10 = z8 * z2
        return (
            1.0
            + z2 / 3.0
            - z4 / 45.0
            + 2.0 * z6 / 945.0
            - z8 / 4725.0
            + 2.0 * z10 / 93555.0
        )
    z = complex(delta, delta)
    if delta >= 20.0:
        em2z = cmath.exp(-2.0 * z)
        return z * (1.0 + 2.0 * em2z / (1.0 - em2z))
    return z * cmath.cosh(z) / cmath.sinh(z)


def slab_ac_resistance_factor(
    thickness_m: float,
    frequency_hz: float,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
    mu_r: float = 1.0,
) -> float:
    """Return ``R_ac / R_dc = Re[z * coth(z)]`` for a 1-D slab (dimensionless).

    Uses the one-sided-field definition of the module docstring; for all
    ``Delta = thickness_m / skin_depth`` this equals the classical Dowell
    ``m = 1`` foil factor.  ``thickness_m``, ``frequency_hz``, ``rho_ohm_m``
    and ``mu_r`` must be finite and strictly positive.
    """
    delta = _penetration_ratio(thickness_m, frequency_hz, rho_ohm_m, mu_r)
    return float(_z_coth_z(delta).real)


def slab_impedance_per_square(
    thickness_m: float,
    frequency_hz: float,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
    mu_r: float = 1.0,
) -> complex:
    """Complex internal impedance per square ``(rho/h) * z * coth(z)`` in ohm.

    One square is a patch of unit length (current direction) and unit width.
    The real part is the AC resistance per square ``(rho/h) * F_R``; the
    imaginary part is the positive internal inductive reactance per square
    under the ``exp(+j*omega*t)`` convention.  A finite slab of length ``L``
    and width ``W`` has ``Z = Z_square * L / W`` (ohms).
    """
    delta = _penetration_ratio(thickness_m, frequency_hz, rho_ohm_m, mu_r)
    r_dc_per_square = rho_ohm_m / thickness_m
    return complex(r_dc_per_square * _z_coth_z(delta))


def slab_dc_resistance_ohm(
    length_m: float,
    width_m: float,
    thickness_m: float,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
) -> float:
    """DC resistance ``rho * L / (W * h)`` of the slab (ohms).

    All geometry and resistivity arguments must be finite and strictly
    positive.  Current flows along ``length_m``; ``width_m`` and
    ``thickness_m`` form the cross-section.
    """
    _require_positive("length_m", length_m)
    _require_positive("width_m", width_m)
    _require_positive("thickness_m", thickness_m)
    _require_positive("rho_ohm_m", rho_ohm_m)
    return rho_ohm_m * length_m / (width_m * thickness_m)
