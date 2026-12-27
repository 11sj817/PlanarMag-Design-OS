"""Dowell 1-D foil winding-loss engine.

Two linked implementations are provided:

1. ``dowell_foil_factor`` -- the classical closed-form Dowell (1966) AC-resistance
   factor for a block of ``m`` identical foil layers.
2. ``foil_layer_sequence_loss`` -- a 1-D foil layer solver that applies the same
   complex diffusion equation layer by layer, driven by the tangential magnetic
   field at each layer boundary.  It accepts arbitrary layer order and signed
   ampere-turns per layer, and reproduces the closed-form result for the classical
   block geometry (covered by unit tests, including high penetration ratios).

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

from planarmag.analytical.conductor import skin_depth
from planarmag.core.constants import COPPER_RHO_20_OHM_M, MU_0_H_PER_M

_MODEL_NOTES = (
    "Dowell 1-D foil approximation (Dowell 1966, Proc. IEE 113(8):1387-1394): "
    "infinite-width foil, sinusoidal steady state, tangential field, uniform material; "
    "excludes ends, vias/terminations, fringing, 3-D effects and core loss."
)

_GL_NODES, _GL_WEIGHTS = np.polynomial.legendre.leggauss(48)


def _require_positive(name: str, value: float) -> None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not (value > 0.0 and math.isfinite(float(value))):
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")


def _require_int_ge(name: str, value: int, minimum: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")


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
    _require_int_ge("m_layers", m_layers, 1)
    d = penetration_ratio(thickness_m, frequency_hz, rho_ohm_m, mu_r)
    if d < 1e-4:
        return 1.0
    # For large Delta both hyperbolic ratios tend to 1; using the limit avoids
    # overflow and keeps the factor continuous with the finite-Delta branch.
    if d > 20.0:
        return d * (1.0 + (2.0 / 3.0) * (m_layers**2 - 1))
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
    if not isinstance(i_rms_a, (int, float)) or not math.isfinite(float(i_rms_a)):
        raise ValueError(f"i_rms_a must be finite, got {i_rms_a!r}")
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
    _require_positive("r_dc_ohm", r_dc_ohm)
    _require_positive("fundamental_hz", fundamental_hz)
    rows = []
    total = 0.0
    for h, i_rms in harmonics:
        _require_int_ge("harmonic order h", h, 1)
        if not isinstance(i_rms, (int, float)) or not math.isfinite(float(i_rms)):
            raise ValueError(f"harmonic current must be finite, got {i_rms!r}")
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
    _require_positive("r_dc_ohm", r_dc_ohm)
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


def _phase_ratios(g: complex, y: float) -> tuple[complex, complex]:
    """Stable sinh(g*y)/sinh(g) and cosh(g*y)/sinh(g), y in [0, 1].

    For |g| >= 0.5 and Re(g) >= 0 (the principal square root always has Re>=0),
    factor out exp(g): no overflow even for penetration ratios > 300.
    """
    if abs(g) < 0.5 or g.real < 0.0:
        sg = cmath.sinh(g)
        return cmath.sinh(g * y) / sg, cmath.cosh(g * y) / sg
    em2g = cmath.exp(-2.0 * g)
    em2gy = cmath.exp(-2.0 * g * y)
    base = cmath.exp(g * (y - 1.0))
    denom = 1.0 - em2g
    return base * (1.0 - em2gy) / denom, base * (1.0 + em2gy) / denom


def _integration_interval_nodes(a: float) -> list[tuple[np.ndarray, np.ndarray]]:
    """Gauss-Legendre nodes/weights over xi in [0, 1], clustered near skin layers."""
    if a <= 32.0:
        nodes = 0.5 * (np.asarray(_GL_NODES) + 1.0)
        weights = 0.5 * np.asarray(_GL_WEIGHTS)
        return [(nodes, weights)]
    w = min(0.5, 16.0 / a)
    nodes_u = 0.5 * (np.asarray(_GL_NODES) + 1.0)
    weights_u = 0.5 * np.asarray(_GL_WEIGHTS)
    segments = [(0.0, w), (w, 1.0 - w), (1.0 - w, 1.0)] if w < 0.5 else [(0.0, w), (w, 1.0)]
    out = []
    for lo, hi in segments:
        if hi <= lo:
            continue
        out.append((lo + (hi - lo) * nodes_u, (hi - lo) * weights_u))
    return out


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
    tangential field direction; the result is W/m of conductor length.

    The boundary-value solution uses exponentially scaled basis functions and
    boundary-layer-clustered Gauss-Legendre quadrature so that thick-foil / high-
    frequency (large penetration ratio) cases remain finite and accurate.
    """
    _require_positive("thickness_m", thickness_m)
    _require_positive("width_m", width_m)
    _require_positive("frequency_hz", frequency_hz)
    _require_positive("rho_ohm_m", rho_ohm_m)
    _require_positive("mu_r", mu_r)
    hb, ht = complex(h_bottom_rms), complex(h_top_rms)
    if not (math.isfinite(hb.real) and math.isfinite(hb.imag) and math.isfinite(ht.real) and math.isfinite(ht.imag)):
        raise ValueError("boundary H fields must be finite complex numbers")
    sigma = 1.0 / rho_ohm_m
    omega = 2.0 * math.pi * frequency_hz
    gamma = cmath.sqrt(1j * omega * MU_0_H_PER_M * mu_r * sigma)
    g = gamma * thickness_m  # = (1+j) * h/delta
    a = g.real
    total = 0.0
    for xi, w in _integration_interval_nodes(a):
        left = [_phase_ratios(g, float(1.0 - x)) for x in xi]
        right = [_phase_ratios(g, float(x)) for x in xi]
        c_left = np.asarray([v[1] for v in left])
        c_right = np.asarray([v[1] for v in right])
        # J(xi) = gamma * [-Hb * cosh(g(1-xi))/sinh(g) + Ht * cosh(g*xi)/sinh(g)]
        j = gamma * (-hb * c_left + ht * c_right)
        total += float(np.sum(w * np.abs(j) ** 2))
    # integral was over xi; dx = h * dxi; loss per unit length = width/sigma * h * integral
    return width_m / sigma * thickness_m * total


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
    _require_positive("frequency_hz", frequency_hz)
    _require_positive("rho_ohm_m", rho_ohm_m)
    _require_positive("mu_r", mu_r)
    if not layers:
        raise ValueError("layers must be non-empty")
    for lay in layers:
        _require_positive("layer thickness_m", lay.thickness_m)
        _require_positive("layer width_m", lay.width_m)
        if not isinstance(lay.current_rms_a, (int, float)) or not math.isfinite(float(lay.current_rms_a)):
            raise ValueError(f"layer {lay.layer_id} current_rms_a must be finite")
    k_values = [lay.current_rms_a / lay.width_m for lay in layers]
    net_k = sum(k_values)
    scale = max(1.0, sum(abs(k) for k in k_values))
    if abs(net_k) > max(closed_window_tol_a_per_m, 1e-9 * scale):
        raise ValueError(
            "layer sheet currents do not close the magnetic window "
            f"(sum I/w = {net_k:.6g} A/m); adjust signs or add the return winding layer"
        )
    if sum(lay.current_rms_a**2 for lay in layers) <= 0.0:
        raise ValueError("at least one layer must carry non-zero current")
    h = 0.0 + 0.0j
    rows = []
    total = 0.0
    total_dc = 0.0
    for lay, k in zip(layers, k_values):
        h_next = h + k
        p_per_m = foil_layer_loss(
            lay.thickness_m, lay.width_m, frequency_hz, h, h_next, rho_ohm_m=rho_ohm_m, mu_r=mu_r
        )
        p_dc_per_m = lay.current_rms_a**2 * rho_ohm_m / (lay.width_m * lay.thickness_m)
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
        total_dc += p_dc_per_m
        h = h_next
    return {
        "frequency_hz": frequency_hz,
        "rho_ohm_m": rho_ohm_m,
        "total_p_dc_w_per_m": total_dc,
        "total_p_ac_w_per_m": total,
        "f_r_total": total / total_dc if total_dc > 0 else float("nan"),
        "layers": rows,
        "model": "1-D foil boundary-field diffusion (Dowell-type), layer-resolved, scaled basis",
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
    _require_int_ge("m_layers", m_layers, 1)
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
