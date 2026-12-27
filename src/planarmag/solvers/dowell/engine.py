"""Dowell 1-D foil winding-loss engine.

Two linked implementations are provided:

1. ``dowell_foil_factor`` -- the classical closed-form Dowell (1966) AC-resistance
   factor for a block of ``m`` identical foil layers.
2. ``foil_layer_sequence_loss`` -- a 1-D foil layer solver that applies the same
   complex diffusion equation layer by layer, driven by the tangential magnetic
   field at each layer boundary.  It accepts arbitrary layer order and signed
   ampere-turns per layer, and reproduces the closed-form result for the classical
   block geometry (covered by unit tests).

Both are strictly 1-D foil models.  They assume infinite width, uniform properties,
sinusoidal steady state and magnetic field tangential to the foil.  They do NOT
model ends, vias, output terminations, gaps/fringing fields, 3-D current crowding,
core loss, or nonlinear/temperature-coupled effects.  In particular, Dowell must
not be used to claim a complete 3-D transformer termination loss.
"""

from __future__ import annotations

import cmath
import math
from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

from planarmag.analytical.conductor import copper_resistivity, skin_depth
from planarmag.core.constants import COPPER_RHO_20_OHM_M, MU_0_H_PER_M

_MODEL_NOTES = (
    "Dowell 1-D foil approximation (Dowell 1966, Proc. IEE 113(8):1387-1394): "
    "infinite-width foil, sinusoidal steady state, tangential field, uniform material; "
    "excludes ends, vias/terminations, fringing, 3-D effects and core loss."
)


def _require_positive(name: str, value: float) -> None:
    if not (value > 0 and math.isfinite(value)):
        raise ValueError(f"{name} must be positive, got {value!r}")


def penetration_ratio(thickness_m: float, frequency_hz: float, rho_ohm_m: float, mu_r: float = 1.0) -> float:
    """Dowell penetration ratio Delta = h / delta."""
    _require_positive("thickness_m", thickness_m)
    _require_positive("frequency_hz", frequency_hz)
    _require_positive("rho_ohm_m", rho_ohm_m)
    _require_positive("mu_r", mu_r)
    return thickness_m / skin_depth(frequency_hz, rho_ohm_m, mu_r)


def dowell_foil_factor(
    thickness_m: float,
    frequency_hz: float,
    m_layers: int = 1,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
    mu_r: float = 1.0,
) -> float:
    """Classical Dowell AC/DC resistance factor F_R for ``m_layers`` foil layers.

    With Delta = h / delta::

        F_R = Delta * [ (sinh(2D)+sin(2D)) / (cosh(2D)-cos(2D))
                        + (2/3)*(m^2-1) * (sinh(D)-sin(D)) / (cosh(D)+cos(D)) ]

    For m=1 this reduces to Delta*(sinh(2D)+sin(2D))/(cosh(2D)-cos(2D)).
    """
    if not isinstance(m_layers, int) or m_layers < 1:
        raise ValueError("m_layers must be an integer >= 1")
    d = penetration_ratio(thickness_m, frequency_hz, rho_ohm_m, mu_r)
    if d < 1e-4:
        return 1.0
    # Large-argument overflow guard: use tanh-based asymptotic forms if needed.
    if d > 350.0:
       # For large d, ratios -> 1 and second term -> (2/3)(m^2-1), first -> d.
        return d + (2.0 / 3.0) * (m_layers**2 - 1)
    t1 = (math.sinh(2 * d) + math.sin(2 * d)) / (math.cosh(2 * d) - math.cos(2 * d))
    t2 = (math.sinh(d) - math.sin(d)) / (math.cosh(d) + math.cos(d))
    fr = d * (t1 + (2.0 / 3.0) * (m_layers**2 - 1) * t2)
    return max(1.0, fr)


def dowell_winding_loss(
    i_rms_a: float,
    r_dc_ohm: float,
    frequency_hz: float,
    thickness_m: float,
    m_layers: int = 1,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
    mu_r: float = 1.0,
) -> dict[str, float]:
    """Return R_dc, F_R, R_ac and copper loss for one sinusoidal frequency."""
    _require_positive("r_dc_ohm", r_dc_ohm)
    fr = dowell_foil_factor(thickness_m, frequency_hz, m_layers, rho_ohm_m, mu_r)
    p = i_rms_a**2 * r_dc_ohm * fr
    return {"r_dc_ohm": r_dc_ohm, "f_r": fr, "r_ac_ohm": r_dc_ohm * fr, "p_ac_w": p}


def dowell_harmonic_loss(
    r_dc_ohm: float,
    thickness_m: float,
    harmonics: Iterable[tuple[int, float]],
    fundamental_hz: float,
    m_layers: int = 1,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
    mu_r: float = 1.0,
) -> dict[str, object]:
    """Sum copper loss over RMS current harmonics.

    ``harmonics`` is an iterable of ``(h, I_rms_at_h)`` where h >= 1 is the harmonic
    order and the frequency is ``h * fundamental_hz``.
    """
    _require_positive("fundamental_hz", fundamental_hz)
    rows = []
    total = 0.0
    for h, i_rms in harmonics:
        if not isinstance(h, int) or h < 1:
            raise ValueError("harmonic order must be a positive integer")
        fr = dowell_foil_factor(thickness_m, h * fundamental_hz, m_layers, rho_ohm_m, mu_r)
        p = float(i_rms) ** 2 * r_dc_ohm * fr
        total += p
        rows.append({"h": h, "frequency_hz": h * fundamental_hz, "i_rms_a": float(i_rms), "f_r": fr, "p_ac_w": p})
    return {"total_p_ac_w": total, "harmonics": rows}


def dowell_scan(
    frequencies_hz: Sequence[float],
    thicknesses_m: Sequence[float],
    r_dc_ohm: float,
    i_rms_a: float,
    m_layers: int = 1,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
) -> list[dict[str, float]]:
    """Frequency/thickness scan returning rows suitable for CSV/JSON storage."""
    rows: list[dict[str, float]] = []
    for t in thicknesses_m:
        for f in frequencies_hz:
            r = dowell_winding_loss(i_rms_a, r_dc_ohm, f, t, m_layers, rho_ohm_m)
            rows.append({"thickness_m": t, "frequency_hz": f, "m_layers": m_layers, "i_rms_a": i_rms_a, **r})
    return rows


# ---------------------------------------------------------------------------
# Layer-resolved 1-D foil solver (same diffusion physics, arbitrary layer order)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FoilLayer:
    layer_id: str
    thickness_m: float
    width_m: float
    current_rms_a: float  # signed real RMS phasor relative to reference polarity

    @property
    def r_dc_per_length_ohm_per_m(self) -> float:
        return COPPER_RHO_20_OHM_M / (self.width_m * self.thickness_m)


_GL_NODES, _GL_WEIGHTS = np.polynomial.legendre.leggauss(48)


def foil_layer_loss(
    thickness_m: float,
    width_m: float,
    frequency_hz: float,
    h_bottom_rms: complex,
    h_top_rms: complex,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
    mu_r: float = 1.0,
) -> float:
    """1-D sinusoidal foil loss per unit length for prescribed boundary H fields.

    Solves ``H'' = gamma^2 H`` across the foil thickness with ``H(0)=h_bottom`` and
    ``H(h)=h_top`` (RMS phasors, A/m), then integrates ``|J|^2/sigma``.  The net
    sheet current is ``H_top - H_bottom = I_rms / width``.  Width is along the
    tangential field direction (into the 2-D cross-section); the result is W/m of
    conductor length (perpendicular to the modelled cross-section).
    """
    _require_positive("thickness_m", thickness_m)
    _require_positive("width_m", width_m)
    _require_positive("frequency_hz", frequency_hz)
    _require_positive("rho_ohm_m", rho_ohm_m)
    sigma = 1.0 / rho_ohm_m
    omega = 2.0 * math.pi * frequency_hz
    gamma = cmath.sqrt(1j * omega * MU_0_H_PER_M * mu_r * sigma)
    h = thickness_m
    gh = gamma * h
    # Use expm1-safe expressions; |gamma*h| is modest for engineering foils.
    sh = cmath.sinh(gh)
    ch = cmath.cosh(gh)
    b = (h_top_rms - h_bottom_rms * ch) / sh
    xs = (np.asarray(_GL_NODES) + 1.0) * h / 2.0
    ws = np.asarray(_GL_WEIGHTS) * h / 2.0
    gxs = gamma * xs
    j = gamma * (h_bottom_rms * np.sinh(gxs) + b * np.cosh(gxs))
    integral = float(np.sum(ws * np.abs(j) ** 2))
    return width_m / sigma * integral


def foil_layer_sequence_loss(
    layers: Sequence[FoilLayer],
    frequency_hz: float,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
    mu_r: float = 1.0,
    closed_window_tol_a_per_m: float = 1e-6,
) -> dict[str, object]:
    """Layer-resolved 1-D foil loss for a specified layer order.

    The stack is traversed in order.  Starting with H=0 below the first layer, the
    tangential field is updated by ``H += I_layer / width`` across each layer.  A
    closed magnetic window requires the signed sum of sheet currents to return to
    zero (ampere-turn balance); otherwise a ValueError is raised.  Layer end/via
    losses are outside this model.
    """
    if not layers:
        raise ValueError("layers must be non-empty")
    k_values = [lay.current_rms_a / lay.width_m for lay in layers]
    net_k = sum(k_values)
    scale = max(1.0, sum(abs(k) for k in k_values))
    if abs(net_k) > max(closed_window_tol_a_per_m, 1e-9 * scale):
        raise ValueError(
            "layer sheet currents do not close the magnetic window "
            f"(sum I/w = {net_k:.6g} A/m); adjust signs or add the return winding layer"
        )
    h = 0.0 + 0.0j
    rows = []
    total = 0.0
    for lay, k in zip(layers, k_values):
        h_next = h + k
        p_per_m = foil_layer_loss(
            lay.thickness_m, lay.width_m, frequency_hz, h, h_next, rho_ohm_m=rho_ohm_m, mu_r=mu_r
        )
        p_dc_per_m = lay.current_rms_a**2 * lay.r_dc_per_length_ohm_per_m
        rows.append(
            {
                "layer_id": lay.layer_id,
                "thickness_m": lay.thickness_m,
                "width_m": lay.width_m,
                "i_rms_a": lay.current_rms_a,
                "h_bottom_a_per_m": abs(h),
                "h_top_a_per_m": abs(h_next),
                "p_dc_w_per_m": p_dc_per_m,
                "p_ac_w_per_m": p_per_m,
                "f_r": p_per_m / p_dc_per_m if p_dc_per_m > 0 else float("nan"),
            }
        )
        total += p_per_m
        h = h_next
    return {
        "frequency_hz": frequency_hz,
        "total_p_dc_w_per_m": sum(r["p_dc_w_per_m"] for r in rows),
        "total_p_ac_w_per_m": total,
        "f_r_total": total / sum(r["p_dc_w_per_m"] for r in rows),
        "layers": rows,
        "model": "1-D foil boundary-field diffusion (Dowell-type), layer-resolved",
        "limitations": _MODEL_NOTES,
    }


def classical_block_matches_layer_model(
    thickness_m: float,
    frequency_hz: float,
    width_m: float,
    current_rms_a: float,
    m_layers: int,
    rho_ohm_m: float = COPPER_RHO_20_OHM_M,
) -> dict[str, float]:
    """Cross-check classical Dowell F_R against the layer-resolved solver.

    A block of ``m`` layers carrying +I is closed by one return sheet carrying -m*I
    placed immediately after the block.  Losses are summed only over the m-layer block.
    """
    block = [FoilLayer(f"L{i+1}", thickness_m, width_m, current_rms_a) for i in range(m_layers)]
    ret = FoilLayer("RET", thickness_m, width_m, -m_layers * current_rms_a)
    res = foil_layer_sequence_loss(block + [ret], frequency_hz, rho_ohm_m=rho_ohm_m)
    p_block = sum(row["p_ac_w_per_m"] for row in res["layers"][:m_layers])
    rdc_total = m_layers * current_rms_a**2 * (rho_ohm_m / (width_m * thickness_m))
    fr_layers = p_block / rdc_total
    fr_classical = dowell_foil_factor(thickness_m, frequency_hz, m_layers, rho_ohm_m)
    return {
        "f_r_classical": fr_classical,
        "f_r_layer_model": fr_layers,
        "relative_difference": (fr_layers - fr_classical) / fr_classical,
    }
