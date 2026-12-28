"""Coupled via-barrel-resistance DC solver on top of the FEMM 2-D current-flow coupon.

Motivation
----------
``adapter.solve_via_coupon`` treats every via-hole wall as an ideal fixed 0 V
electrode and adds the barrel resistance afterwards using the sharing factor of
that unphysical current distribution.  In reality the voltage drop across each
barrel, ``v_k = R_b * I_k``, feeds back on the current distribution: vias that
carry more current sit at a higher electrode potential and therefore receive
less sheet current.

Method (prototype, multi-port conductance extraction)
-----------------------------------------------------
The copper sheet is a linear multi-terminal resistor.  Define N+1 ports:
port 0 = inlet edge, ports 1..N = via-hole electrodes, and extract the
conductance matrix G (S) from N+1 FEMM current-flow solves.  In solve p, port p
is held at 1 V while every other port is held at 0 V; the currents injected
into the sheet from all ports form column p of G (``J = G v``).

Each via electrode k is then connected to the common 0 V return through its own
constant barrel resistance ``R_b,k = rho(T) * L_barrel / (pi * t * (d + t))``:
``v_k = R_b,k * I_k`` where ``I_k`` is the current leaving the sheet into via k
(``I_k = -J_k``).  Substituting into the port equations gives the N x N linear
system

    (I_N + G_vv diag(R_b)) I = -G_vi V_in

and the inlet balance ``I_total = G_ii V_in + G_iv diag(R_b) I``.  One linear
solve yields all via currents, electrode potentials, the sheet loss
``P_sheet = V_in I_total - sum_k R_b,k I_k^2`` and the barrel loss
``P_barrel = sum_k R_b,k I_k^2``.  The result is exact within the extracted
linear sheet model and needs no fixed-point iteration.

Cost and scope
--------------
* Extraction cost: N+1 FEMM solves (10 solves for a 3x3 coupon).  The document
  is built once and only conductor voltages are modified between solves so
  FEMM can reuse the same mesh (node/element counts are recorded per solve).
* Still DC (0 Hz), 2-D planar, single copper layer, isothermal.  No skin /
  proximity / eddy-current AC loss, no 3-D barrel geometry, no antipad
  capacitance, no temperature rise.  Barrel resistance is a lumped series
  resistor per via; the via hole in the 2-D sheet is still an insulating circle
  with an equipotential wall.
* Opt-in prototype: adapter.py / factory.py default behaviour is untouched.
* Real FEMM calls go through ``adapter.FemmSession``, which now owns the shared
  cross-process lock file ``D:\\Temp\\19863\\opencode\\femm.lock`` (acquired on
  ``__enter__`` with O_CREAT|O_EXCL, 300 s retry, released on ``__exit__``).
  Callers must therefore NOT acquire that lock file themselves before opening
  a session; this module relies on the session's built-in re-entrant lock.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import tempfile
import time
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from planarmag.analytical.conductor import via_dc_resistance
from planarmag.solvers.femm.adapter import (
    FEMM_LOCK_PATH,
    FemmSession,
    FemmViaCoupon,
    _ascii_staging_dir,
    _safe_name,
    solve_via_coupon,
)

INLET_PORT_NAME = "IN"
KCL_TOL_REL = 1e-6
ENERGY_TOL_REL = 1e-6
BARREL_LAW_TOL_REL = 1e-9


# ---------------------------------------------------------------------------
# Pure linear multi-port network (no FEMM dependency; unit-testable)
# ---------------------------------------------------------------------------


def _as_conductance_matrix(
    conductance_s: Sequence[Sequence[float]],
    *,
    symmetrize: bool,
) -> tuple[np.ndarray, dict[str, float]]:
    """Validate the (N+1)x(N+1) port conductance matrix and compute diagnostics."""
    g_raw = np.asarray(conductance_s, dtype=float)
    if g_raw.ndim != 2 or g_raw.shape[0] != g_raw.shape[1]:
        raise ValueError(f"conductance_s must be a square (N+1)x(N+1) matrix, got shape {g_raw.shape}")
    if g_raw.shape[0] < 2:
        raise ValueError("conductance_s must contain at least 2 ports (inlet + one via)")
    if not np.all(np.isfinite(g_raw)):
        raise ValueError("conductance_s contains non-finite entries")
    scale = float(np.max(np.abs(g_raw)))
    if not scale > 0.0:
        raise ValueError("conductance_s must not be identically zero")
    reciprocity_rel = float(np.max(np.abs(g_raw - g_raw.T)) / scale)
    g = 0.5 * (g_raw + g_raw.T) if symmetrize else g_raw.copy()
    info = {
        "reciprocity_before_symmetrization_rel": reciprocity_rel,
        "row_sum_residual_rel": float(np.max(np.abs(g.sum(axis=1))) / scale),
        "conductance_scale_s": scale,
    }
    return g, info


def _validate_barrel_r(barrel_r_ohm: float | Sequence[float], n_vias: int) -> np.ndarray:
    r_arr = np.asarray(barrel_r_ohm, dtype=float)
    if r_arr.ndim == 0:
        r_arr = np.full(n_vias, float(r_arr), dtype=float)
    if r_arr.shape != (n_vias,):
        raise ValueError(f"barrel_r_ohm must be a scalar or a length-{n_vias} sequence, got shape {r_arr.shape}")
    if not np.all(np.isfinite(r_arr)) or np.any(r_arr <= 0.0):
        raise ValueError("barrel_r_ohm entries must be positive finite numbers")
    return r_arr


def _validate_total_current(total_current_a: float) -> float:
    i_total = float(total_current_a)
    if not (math.isfinite(i_total) and i_total > 0.0):
        raise ValueError(f"total_current_a must be positive finite, got {total_current_a!r}")
    return i_total


def solve_coupled_network(
    conductance_s: Sequence[Sequence[float]],
    barrel_r_ohm: float | Sequence[float],
    total_current_a: float = 1.0,
    *,
    symmetrize: bool = True,
) -> dict[str, Any]:
    """Solve the sheet multi-port network with a series barrel resistor per via.

    Port convention: port 0 is the inlet, ports 1..N are the via-hole
    electrodes (hole order = row-major ``FemmViaCoupon.positions_m()``).
    ``conductance_s`` maps port voltages ``v`` to currents ``J = G v`` injected
    from each port into the sheet (S).  Via k connects through ``R_b,k`` to the
    common 0 V return: ``v_k = R_b,k * I_k`` with ``I_k = -J_k`` the current
    leaving the sheet into the barrel.

    Returns solved potentials, via currents, losses, metrics and KCL / energy /
    non-negativity checks.  Raises ``ValueError`` for invalid or non-passive
    input (e.g. non-positive equivalent conductance or singular network).
    """
    i_total = _validate_total_current(total_current_a)
    g, g_info = _as_conductance_matrix(conductance_s, symmetrize=symmetrize)
    n = g.shape[0] - 1
    r_arr = _validate_barrel_r(barrel_r_ohm, n)

    g_ii = float(g[0, 0])
    g_iv = g[0, 1:].copy()
    g_vi = g[1:, 0].copy()
    g_vv = g[1:, 1:].copy()

    # v = diag(R_b) I  =>  (I + G_vv diag(R_b)) I = -G_vi V_in ; note the
    # right-multiplication by diag(R_b) (columns scaled by R_b,k).
    b_mat = np.eye(n) + g_vv * r_arr[None, :]
    try:
        w = np.linalg.solve(b_mat, -g_vi)
    except np.linalg.LinAlgError as exc:
        raise ValueError(f"coupled network matrix is singular: {exc}") from exc

    g_eq = g_ii + float(g_iv @ (r_arr * w))
    if not (math.isfinite(g_eq) and g_eq > 0.0):
        raise ValueError(f"equivalent conductance is not positive ({g_eq!r} S); conductance matrix is not passive")

    v_in = i_total / g_eq
    i_via = w * v_in
    v_via = r_arr * i_via

    j_in = g_ii * v_in + float(g_iv @ v_via)
    j_via = g_vi * v_in + g_vv @ v_via
    j_all = np.concatenate(([j_in], j_via))

    p_in_supplied = v_in * i_total
    p_sheet_port = v_in * j_in + float(v_via @ j_via)
    p_sheet_quad = v_in * v_in * g_ii + 2.0 * v_in * float(g_iv @ v_via) + float(v_via @ (g_vv @ v_via))
    p_barrel = float(np.sum(r_arr * i_via * i_via))
    p_total = p_sheet_port + p_barrel

    sum_i = float(np.sum(i_via))
    mean_i = sum_i / n
    std_i = float(math.sqrt(float(np.mean((i_via - mean_i) ** 2))))
    sharing = n * float(np.sum(i_via * i_via)) / (sum_i * sum_i) if sum_i != 0.0 else float("inf")
    r_sheet_eff = p_sheet_port / (i_total * i_total)
    r_barrel_eff = p_barrel / (i_total * i_total)
    r_total_eff = p_total / (i_total * i_total)
    r_eq = v_in / i_total

    inlet_kcl_abs = abs(j_in - i_total)
    via_kcl_abs = np.abs(j_via + i_via)
    sum_kcl_abs = abs(sum_i - i_total)
    barrel_law_abs = np.abs(v_via - r_arr * i_via)
    inlet_kcl_rel = inlet_kcl_abs / i_total
    via_kcl_rel = float(np.max(via_kcl_abs)) / i_total
    sum_current_rel = sum_kcl_abs / i_total
    kcl_rel = max(inlet_kcl_rel, via_kcl_rel, sum_current_rel)
    barrel_law_rel = float(np.max(barrel_law_abs)) / (i_total * float(np.max(r_arr)))
    energy_rel = abs(p_in_supplied - p_total) / abs(p_in_supplied)
    sheet_identity_rel = abs(p_sheet_port - p_sheet_quad) / max(abs(p_sheet_port), 1e-300)
    net_port_rel = abs(float(np.sum(j_all))) / i_total

    lin_rhs = g_vi * v_in
    lin_res = float(np.max(np.abs(b_mat @ i_via + lin_rhs))) / max(float(np.max(np.abs(lin_rhs))), 1e-300)
    cond_b = float(np.linalg.cond(b_mat))

    neg_tol_i = 1e-9 * max(i_total, 1e-300)
    neg_tol_v = neg_tol_i * float(np.max(r_arr))
    neg_tol_p = 1e-12 * max(abs(p_in_supplied), 1e-300)
    non_negativity_ok = bool(
        np.all(i_via >= -neg_tol_i)
        and np.all(v_via >= -neg_tol_v)
        and p_sheet_port >= -neg_tol_p
        and p_barrel >= -neg_tol_p
    )
    kcl_ok = bool(kcl_rel < KCL_TOL_REL)
    energy_ok = bool(energy_rel < ENERGY_TOL_REL)
    power_identity_ok = bool(sheet_identity_rel < ENERGY_TOL_REL)
    barrel_law_ok = bool(barrel_law_rel < BARREL_LAW_TOL_REL)
    passed = bool(kcl_ok and energy_ok and power_identity_ok and barrel_law_ok and non_negativity_ok)

    return {
        "method": "multi-port conductance matrix + series barrel resistance (direct linear solve)",
        "status": "PASSED" if passed else "FAILED",
        "converged": passed,
        "n_vias": n,
        "total_current_a": i_total,
        "i_in_a": float(j_in),
        "v_in_v": float(v_in),
        "g_eq_s": float(g_eq),
        "r_eq_ohm": float(r_eq),
        "barrel_r_ohm": [float(x) for x in r_arr],
        "via_electrode_potentials_v": [float(x) for x in v_via],
        "via_currents_a": [float(x) for x in i_via],
        "via_current_mean_a": mean_i,
        "via_current_min_a": float(np.min(i_via)),
        "via_current_max_a": float(np.max(i_via)),
        "via_current_std_a": std_i,
        "via_current_max_over_mean": float(np.max(i_via)) / mean_i if mean_i != 0.0 else float("inf"),
        "via_current_min_over_mean": float(np.min(i_via)) / mean_i if mean_i != 0.0 else float("inf"),
        "sum_via_current_a": sum_i,
        "sharing_factor": float(sharing),
        "p_sheet_w": float(p_sheet_port),
        "p_barrel_w": p_barrel,
        "p_total_w": float(p_total),
        "p_in_w": float(p_in_supplied),
        "r_sheet_eff_ohm": float(r_sheet_eff),
        "r_barrel_eff_ohm": float(r_barrel_eff),
        "r_total_eff_ohm": float(r_total_eff),
        "port_currents_injected_a": [float(x) for x in j_all],
        "checks": {
            "reciprocity_before_symmetrization_rel": g_info["reciprocity_before_symmetrization_rel"],
            "row_sum_residual_rel": g_info["row_sum_residual_rel"],
            "symmetrized": bool(symmetrize),
            "inlet_kcl_residual_rel": float(inlet_kcl_rel),
            "via_kcl_residual_rel": float(via_kcl_rel),
            "sum_current_residual_rel": float(sum_current_rel),
            "kcl_residual_rel": float(kcl_rel),
            "barrel_law_residual_rel": float(barrel_law_rel),
            "energy_balance_residual_rel": float(energy_rel),
            "sheet_power_identity_residual_rel": float(sheet_identity_rel),
            "net_port_current_rel": float(net_port_rel),
            "linear_solve_residual_rel": float(lin_res),
            "condition_number_B": cond_b,
            "kcl_ok": kcl_ok,
            "energy_ok": energy_ok,
            "power_identity_ok": power_identity_ok,
            "barrel_law_ok": barrel_law_ok,
            "non_negativity_ok": non_negativity_ok,
            "kcl_tolerance_rel": KCL_TOL_REL,
            "energy_tolerance_rel": ENERGY_TOL_REL,
            "non_negativity_tolerance_i_a": float(neg_tol_i),
            "non_negativity_tolerance_p_w": float(neg_tol_p),
        },
    }


def solve_fixed_zero_volt_network(
    conductance_s: Sequence[Sequence[float]],
    total_current_a: float = 1.0,
    *,
    symmetrize: bool = True,
) -> dict[str, Any]:
    """Old fixed-0 V model evaluated on the same extracted conductance matrix.

    All via electrodes are grounded (``v_k = 0``) and the inlet carries
    ``I_total``: ``V_in = I_total / G_ii`` and ``I_k = -G_vi,k * V_in``.  Used
    to cross-check the FEMM extraction against the existing adapter result.
    """
    i_total = _validate_total_current(total_current_a)
    g, g_info = _as_conductance_matrix(conductance_s, symmetrize=symmetrize)
    n = g.shape[0] - 1
    g_ii = float(g[0, 0])
    if not (g_ii > 0.0 and math.isfinite(g_ii)):
        raise ValueError(f"G[0,0] must be positive finite, got {g_ii!r}")
    v_in = i_total / g_ii
    g_vi = g[1:, 0].copy()
    g_iv = g[0, 1:].copy()
    i_via = -g_vi * v_in
    j_via = g_vi * v_in
    j_in = g_ii * v_in
    p_sheet = v_in * i_total

    sum_i = float(np.sum(i_via))
    mean_i = sum_i / n
    std_i = float(math.sqrt(float(np.mean((i_via - mean_i) ** 2))))
    sharing = n * float(np.sum(i_via * i_via)) / (sum_i * sum_i) if sum_i != 0.0 else float("inf")
    inlet_kcl_rel = abs(j_in - i_total) / i_total
    via_kcl_rel = float(np.max(np.abs(j_via + i_via))) / i_total
    sum_current_rel = abs(sum_i - i_total) / i_total
    kcl_rel = max(inlet_kcl_rel, via_kcl_rel, sum_current_rel)
    neg_tol_i = 1e-9 * max(i_total, 1e-300)
    non_negativity_ok = bool(np.all(i_via >= -neg_tol_i) and p_sheet >= 0.0)
    kcl_ok = bool(kcl_rel < KCL_TOL_REL)
    passed = bool(kcl_ok and non_negativity_ok)

    return {
        "method": "fixed 0 V via electrodes from the same multi-port conductance matrix",
        "status": "PASSED" if passed else "FAILED",
        "converged": passed,
        "n_vias": n,
        "total_current_a": i_total,
        "i_in_a": float(j_in),
        "v_in_v": float(v_in),
        "g_eq_s": g_ii,
        "r_eq_ohm": float(v_in / i_total),
        "barrel_r_ohm": [0.0] * n,
        "via_electrode_potentials_v": [0.0] * n,
        "via_currents_a": [float(x) for x in i_via],
        "via_current_mean_a": mean_i,
        "via_current_min_a": float(np.min(i_via)),
        "via_current_max_a": float(np.max(i_via)),
        "via_current_std_a": std_i,
        "via_current_max_over_mean": float(np.max(i_via)) / mean_i if mean_i != 0.0 else float("inf"),
        "via_current_min_over_mean": float(np.min(i_via)) / mean_i if mean_i != 0.0 else float("inf"),
        "sum_via_current_a": sum_i,
        "sharing_factor": float(sharing),
        "p_sheet_w": float(p_sheet),
        "p_barrel_w": 0.0,
        "p_total_w": float(p_sheet),
        "p_in_w": float(v_in * j_in),
        "r_sheet_eff_ohm": float(p_sheet / (i_total * i_total)),
        "r_barrel_eff_ohm": 0.0,
        "r_total_eff_ohm": float(p_sheet / (i_total * i_total)),
        "port_currents_injected_a": [float(x) for x in np.concatenate(([j_in], j_via))],
        "checks": {
            "reciprocity_before_symmetrization_rel": g_info["reciprocity_before_symmetrization_rel"],
            "row_sum_residual_rel": g_info["row_sum_residual_rel"],
            "symmetrized": bool(symmetrize),
            "inlet_kcl_residual_rel": float(inlet_kcl_rel),
            "via_kcl_residual_rel": float(via_kcl_rel),
            "sum_current_residual_rel": float(sum_current_rel),
            "kcl_residual_rel": float(kcl_rel),
            "kcl_ok": kcl_ok,
            "non_negativity_ok": non_negativity_ok,
            "net_port_current_rel": abs(float(j_in + np.sum(j_via))) / i_total,
            "note": "vias held at 0 V; no barrel voltage feedback",
        },
    }


def coupon_resistance_metrics(
    coupon: FemmViaCoupon,
    via_currents_a: Sequence[float],
    p_sheet_w: float,
    *,
    p_barrel_w: float | None = None,
) -> dict[str, float]:
    """Shared K_geom / sharing / loss metrics for old and coupled solutions.

    When ``p_barrel_w`` is omitted the barrel loss is ``R_b * sum(I_k^2)``
    (the old fixed-0 V post-processing).  ``geometry_factor_total`` is
    ``(P_sheet + P_barrel) / I_total^2 / R_total_ideal``.
    """
    ana = coupon.analytical()
    i_total = float(coupon.total_current_a)
    currents = [float(i) for i in via_currents_a]
    n = len(currents)
    if n != int(ana["n_vias"]):
        raise ValueError(f"expected {int(ana['n_vias'])} via currents, got {n}")
    r_b = float(ana["single_via_r_dc_ohm"])
    area = float(ana["via_barrel_area_m2"])
    sum_via = float(sum(currents))
    sum_i2 = float(sum(i * i for i in currents))
    mean_via = sum_via / n
    std_via = math.sqrt(float(sum((i - mean_via) ** 2 for i in currents) / n))
    sharing = n * sum_i2 / (sum_via * sum_via) if sum_via != 0.0 else float("inf")
    p_sheet = float(p_sheet_w)
    p_barrel = r_b * sum_i2 if p_barrel_w is None else float(p_barrel_w)
    p_total = p_sheet + p_barrel
    r_sheet_eff = p_sheet / (i_total * i_total)
    r_barrel_eff = p_barrel / (i_total * i_total)
    r_total_eff = r_sheet_eff + r_barrel_eff
    r_sheet_ideal = float(ana["r_sheet_ideal_ohm"])
    r_barrel_ideal = float(ana["r_barrel_ideal_equal_share_ohm"])
    r_total_ideal = float(ana["r_total_ideal_equal_share_ohm"])
    return {
        "n_vias": float(n),
        "i_total_a": i_total,
        "sum_via_current_a": sum_via,
        "via_current_mean_a": mean_via,
        "via_current_min_a": min(currents),
        "via_current_max_a": max(currents),
        "via_current_std_a": std_via,
        "via_current_max_over_mean": max(currents) / mean_via if mean_via else float("inf"),
        "via_current_min_over_mean": min(currents) / mean_via if mean_via else float("inf"),
        "sharing_factor": float(sharing),
        "p_sheet_w": p_sheet,
        "p_barrel_w": p_barrel,
        "p_total_w": p_total,
        "r_sheet_eff_ohm": r_sheet_eff,
        "r_sheet_ideal_ohm": r_sheet_ideal,
        "geometry_factor_sheet": r_sheet_eff / r_sheet_ideal,
        "r_barrel_eff_ohm": r_barrel_eff,
        "r_barrel_ideal_ohm": r_barrel_ideal,
        "r_total_eff_ohm": r_total_eff,
        "r_total_ideal_ohm": r_total_ideal,
        "geometry_factor_total": r_total_eff / r_total_ideal,
        "single_via_r_dc_ohm": r_b,
        "via_barrel_area_m2": area,
        "via_current_density_max_a_per_m2": max(currents) / area,
        "via_current_density_mean_a_per_m2": mean_via / area,
    }


# ---------------------------------------------------------------------------
# FEMM modelling helpers (copied/adapted from adapter.solve_via_coupon)
# ---------------------------------------------------------------------------


def _port_names(n_vias: int) -> list[str]:
    return [INLET_PORT_NAME] + [f"V{k + 1}" for k in range(n_vias)]


def _build_coupon_document(
    femm: Any,
    coupon: FemmViaCoupon,
    *,
    fec_path: Path,
    inlet_current_a: float | None,
    port_voltages_v: Sequence[float],
) -> dict[str, Any]:
    """Create the FEMM current-flow document for a coupon.

    ``port_voltages_v`` has length N+1 with index 0 = inlet and index k+1 =
    via k.  If ``inlet_current_a`` is None, every port (including the inlet) is
    created as a prescribed-voltage conductor; otherwise the inlet is a
    prescribed-total-current conductor and the via voltages are used.
    """
    layout = coupon.layout_mm()
    holes = [(h["row"], h["col"], h["x_mm"], h["y_mm"]) for h in layout["holes"]]
    n = len(holes)
    if len(port_voltages_v) != n + 1:
        raise ValueError(f"port_voltages_v must have length {n + 1}, got {len(port_voltages_v)}")
    lx_mm, wy_mm = layout["length_x_mm"], layout["width_y_mm"]
    depth_mm = coupon.copper_thickness_m * 1e3
    r_mm = coupon.finished_diameter_m * 0.5e3
    sigma = 1.0 / coupon.effective_resistivity()

    femm.newdocument(3)  # 3 = current-flow problem
    femm.ci_probdef("millimeters", "planar", 0.0, coupon.precision, depth_mm, coupon.min_angle_deg)

    corners = [(0.0, 0.0), (lx_mm, 0.0), (lx_mm, wy_mm), (0.0, wy_mm)]
    for x, y in corners:
        femm.ci_addnode(x, y)
    for i in range(4):
        x1, y1 = corners[i]
        x2, y2 = corners[(i + 1) % 4]
        femm.ci_addsegment(x1, y1, x2, y2)

    for _, _, cx, cy in holes:
        femm.ci_addnode(cx - r_mm, cy)
        femm.ci_addnode(cx + r_mm, cy)
        femm.ci_addarc(cx - r_mm, cy, cx + r_mm, cy, 180.0, coupon.arc_max_deg)
        femm.ci_addarc(cx + r_mm, cy, cx - r_mm, cy, 180.0, coupon.arc_max_deg)

    label_x = 0.5 * coupon.inlet_length_m * 1e3
    label_y = 0.5 * wy_mm
    femm.ci_addblocklabel(label_x, label_y)
    femm.ci_addmaterial("CopperPM", sigma, sigma, 1.0, 1.0, 0.0, 0.0)
    femm.ci_selectlabel(label_x, label_y)
    femm.ci_setblockprop("CopperPM", 0, coupon.mesh_size_m * 1e3, 0)
    femm.ci_clearselected()

    femm.ci_addmaterial("InsulatorPM", 1e-6, 1e-6, 1.0, 1.0, 0.0, 0.0)
    for _, _, cx, cy in holes:
        femm.ci_addblocklabel(cx, cy)
        femm.ci_selectlabel(cx, cy)
        femm.ci_setblockprop("InsulatorPM", 0, coupon.mesh_size_m * 1e3, 0)
        femm.ci_clearselected()

    if inlet_current_a is None:
        femm.ci_addconductorprop(INLET_PORT_NAME, float(port_voltages_v[0]), 0.0, 1)
    else:
        femm.ci_addconductorprop(INLET_PORT_NAME, 0.0, float(inlet_current_a), 0)
    for k in range(n):
        femm.ci_addconductorprop(f"V{k + 1}", float(port_voltages_v[k + 1]), 0.0, 1)

    femm.ci_selectsegment(0.0, wy_mm * 0.5)
    femm.ci_setsegmentprop("<None>", coupon.mesh_size_m * 1e3, 0, 0, 0, INLET_PORT_NAME)
    femm.ci_clearselected()

    for k, (_, _, cx, cy) in enumerate(holes):
        for sel_y in (cy + r_mm * 0.999, cy - r_mm * 0.999):
            femm.ci_selectarcsegment(cx, sel_y)
            femm.ci_setarcsegmentprop(coupon.arc_max_deg, "<None>", 0, 0, f"V{k + 1}")
            femm.ci_clearselected()

    femm.ci_saveas(str(fec_path))
    return {
        "holes": holes,
        "layout": layout,
        "port_names": _port_names(n),
        "label_point_mm": (label_x, label_y),
        "sigma_s_per_m": sigma,
        "depth_mm": depth_mm,
    }


def _read_coupon_solution(femm: Any, meta: dict[str, Any]) -> dict[str, Any]:
    """Read conductor voltages/currents, sheet power and mesh metadata."""
    problem_info = femm.co_getprobleminfo()
    try:
        n_nodes = int(femm.co_numnodes())
        n_elements = int(femm.co_numelements())
    except Exception:
        n_nodes = None
        n_elements = None
    label_x, label_y = meta["label_point_mm"]
    femm.co_selectblock(label_x, label_y)
    p_sheet = float(femm.co_blockintegral(0))
    voltages: list[float] = []
    currents: list[float] = []
    for pname in meta["port_names"]:
        v_p, i_p = femm.co_getconductorproperties(pname)
        voltages.append(float(v_p))
        currents.append(float(i_p))
    return {
        "problem_info": [float(x) for x in problem_info],
        "n_nodes": n_nodes,
        "n_elements": n_elements,
        "p_sheet_w": p_sheet,
        "conductor_voltages_v": voltages,
        "port_currents_injected_a": currents,
    }


def _copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    shutil.copy2(src, dst)


def extract_port_conductance_matrix(
    coupon: FemmViaCoupon,
    *,
    session: FemmSession | None = None,
    artifact_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Extract the (N+1)x(N+1) sheet conductance matrix with N+1 FEMM solves.

    Port order is ``["IN", "V1", ..., "VN"]``.  For port p the document is
    excited with ``v_p = 1 V`` and all other ports at 0 V; measured port
    currents (current injected from each conductor into the sheet) form column
    p of ``G_raw``.  The document is built once and only conductor voltages are
    modified between solves (``ci_modifyconductorprop``), so FEMM reuses the
    same mesh.  ``G = 0.5 * (G_raw + G_raw.T)`` is returned as
    ``conductance_s``; ``raw_conductance_s`` and reciprocity diagnostics are
    kept for audit.

    When ``session`` is None a new :class:`FemmSession` is opened, which
    acquires the shared FEMM lock and releases it on exit.
    """
    n_vias = coupon.n_rows * coupon.n_cols
    port_names = _port_names(n_vias)
    n_ports = n_vias + 1
    name = _safe_name(coupon.coupon_id)
    out_dir = Path(artifact_dir) if artifact_dir is not None else None
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
    work = _ascii_staging_dir()
    fec_path = work / f"{name}.fec"
    anc_path = work / f"{name}.anc"

    own_session = session is None
    sess = session or FemmSession()
    if own_session:
        sess.__enter__()
    femm = sess.femm
    t0 = time.perf_counter()
    failed = True
    solves: list[dict[str, Any]] = []
    g_raw = np.zeros((n_ports, n_ports), dtype=float)
    mesh_counts: list[tuple[int | None, int | None]] = []
    artifacts: dict[str, Any] = {}
    try:
        meta = _build_coupon_document(
            femm,
            coupon,
            fec_path=fec_path,
            inlet_current_a=None,
            port_voltages_v=[0.0] * n_ports,
        )

        for p in range(n_ports):
            t_solve = time.perf_counter()
            excitation = [0.0] * n_ports
            excitation[p] = 1.0
            for q, pname in enumerate(port_names):
                # propnum 3 = conductor type (1 = prescribed voltage), 1 = Vc
                femm.ci_modifyconductorprop(pname, 3, 1)
                femm.ci_modifyconductorprop(pname, 1, excitation[q])
            femm.ci_analyze(1)
            femm.ci_loadsolution()
            try:
                read = _read_coupon_solution(femm, meta)
            finally:
                try:
                    femm.co_close()
                except Exception:
                    pass
            dt = time.perf_counter() - t_solve
            currents = read["port_currents_injected_a"]
            voltages = read["conductor_voltages_v"]
            g_raw[:, p] = currents
            mesh_counts.append((read["n_nodes"], read["n_elements"]))
            max_abs_current = max(abs(x) for x in currents)
            solves.append(
                {
                    "port_index": p,
                    "port_name": port_names[p],
                    "driven_voltage_v": 1.0,
                    "conductor_voltages_v": voltages,
                    "max_voltage_prescription_deviation_v": max(
                        abs(voltages[q] - excitation[q]) for q in range(n_ports)
                    ),
                    "port_currents_injected_a": currents,
                    "problem_info": read["problem_info"],
                    "p_sheet_w": read["p_sheet_w"],
                    "driven_port_power_w": currents[p],
                    "block_vs_driven_power_rel": abs(read["p_sheet_w"] - currents[p])
                    / max(abs(currents[p]), 1e-300),
                    "net_injected_current_a": float(sum(currents)),
                    "net_injected_rel": abs(sum(currents)) / max(max_abs_current, 1e-300),
                    "mesh_nodes": read["n_nodes"],
                    "mesh_elements": read["n_elements"],
                    "elapsed_s": dt,
                }
            )
        elapsed = time.perf_counter() - t0
        try:
            femm.ci_close()
        except Exception:
            pass
        failed = False

        g = 0.5 * (g_raw + g_raw.T)
        scale = float(np.max(np.abs(g_raw)))
        max_diag = float(np.max(np.abs(np.diag(g))))
        eig_full = np.linalg.eigvalsh(g)
        eig_vv = np.linalg.eigvalsh(g[1:, 1:])
        min_eig_full = float(eig_full[0])
        min_eig_vv = float(eig_vv[0])
        checks = {
            "reciprocity_rel": float(np.max(np.abs(g_raw - g_raw.T)) / scale),
            "row_sum_raw_rel": float(np.max(np.abs(g_raw.sum(axis=1))) / scale),
            "row_sum_sym_rel": float(np.max(np.abs(g.sum(axis=1))) / scale),
            "min_eigenvalue_full_s": min_eig_full,
            "max_diagonal_s": max_diag,
            "min_eigenvalue_full_rel": min_eig_full / max_diag,
            "passivity_ok": bool(min_eig_full >= -1e-9 * max_diag),
            "min_eigenvalue_vv_s": min_eig_vv,
            "vv_positive_definite_ok": bool(min_eig_vv > 0.0),
            "max_voltage_prescription_deviation_v": max(
                s["max_voltage_prescription_deviation_v"] for s in solves
            ),
            "max_block_vs_driven_power_rel": max(s["block_vs_driven_power_rel"] for s in solves),
            "max_net_injected_rel": max(s["net_injected_rel"] for s in solves),
            "same_mesh_counts_all_ports": len(set(mesh_counts)) == 1,
        }
        if out_dir is not None:
            final_fec = out_dir / f"{name}_extract.fec"
            final_anc = out_dir / f"{name}_extract.anc"
            if fec_path.exists():
                _copy_file(fec_path, final_fec)
                artifacts["femm_input"] = str(final_fec)
            if anc_path.exists():
                _copy_file(anc_path, final_anc)
                artifacts["femm_solution"] = str(final_anc)
            if artifacts:
                from planarmag.core.io import sha256_file

                for key in list(artifacts):
                    artifacts[key + "_sha256"] = sha256_file(artifacts[key])
                artifacts["fec_note"] = "geometry/conductor template saved before the excitation loop"
                artifacts["anc_excitation"] = {"port_index": n_ports - 1, "port_name": port_names[-1], "voltage_v": 1.0}
    finally:
        if failed:
            try:
                femm.ci_close()
            except Exception:
                pass
        if own_session:
            sess.__exit__(None, None, None)
        shutil.rmtree(work, ignore_errors=True)

    return {
        "method": "N+1 voltage-excitation FEMM solves, port 0 = inlet, ports 1..N = vias",
        "port_names": port_names,
        "n_ports": n_ports,
        "n_vias": n_vias,
        "n_solves": n_ports,
        "conductance_s": [[float(x) for x in row] for row in g],
        "raw_conductance_s": [[float(x) for x in row] for row in g_raw],
        "checks": checks,
        "solves": solves,
        "elapsed_s": elapsed,
        "per_solve_elapsed_s": [s["elapsed_s"] for s in solves],
        "mesh": {
            "reported_nodes": mesh_counts[0][0],
            "reported_elements": mesh_counts[0][1],
            "same_counts_all_ports": checks["same_mesh_counts_all_ports"],
            "per_port_nodes": [m[0] for m in mesh_counts],
            "per_port_elements": [m[1] for m in mesh_counts],
            "note": "counts read from co_numnodes/co_numelements after each excitation; target is mesh reuse across all ports",
        },
        "problem_info": solves[0]["problem_info"] if solves else None,
        "settings": {
            "frequency_hz": 0.0,
            "plane": "2D planar",
            "depth_mm": coupon.copper_thickness_m * 1e3,
            "mesh_size_mm": coupon.mesh_size_m * 1e3,
            "arc_max_deg": coupon.arc_max_deg,
            "conductivity_s_per_m": 1.0 / coupon.effective_resistivity(),
            "rho_effective_ohm_m": coupon.effective_resistivity(),
            "temp_c": coupon.temp_c,
            "conductor_type": "all ports prescribed voltage (type 1)",
            "excitation": "v_p = 1 V on driven port p, 0 V on all other ports",
            "port_current_sign": "current injected from conductor into the sheet (S)",
        },
        "artifacts": artifacts,
    }


def solve_femm_with_via_potentials(
    coupon: FemmViaCoupon,
    via_potentials_v: Sequence[float],
    out_dir: str | Path,
    *,
    session: FemmSession | None = None,
    write_artifacts: bool = True,
) -> dict[str, Any]:
    """Direct FEMM check solve with inlet current and prescribed via potentials.

    This is the non-approximated FEMM counterpart of the coupled network
    solution: the inlet is a prescribed total-current electrode and every via
    electrode is held at the coupled solution's potential ``v_k``.  FEMM then
    returns the resulting via currents and sheet loss, which must agree with
    the extracted multi-port network prediction.

    When ``session`` is None a new :class:`FemmSession` is opened, which
    acquires the shared FEMM lock and releases it on exit.
    """
    pot = [float(v) for v in via_potentials_v]
    n_vias = coupon.n_rows * coupon.n_cols
    if len(pot) != n_vias:
        raise ValueError(f"via_potentials_v must have length {n_vias}, got {len(pot)}")
    if not all(math.isfinite(v) for v in pot):
        raise ValueError("via_potentials_v contains non-finite entries")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    name = _safe_name(coupon.coupon_id)
    final_fec = out / f"{name}.fec"
    final_anc = out / f"{name}.anc"
    if write_artifacts:
        for p in (final_fec, final_anc):
            if p.exists():
                p.unlink()
    work = _ascii_staging_dir()
    fec_path = work / f"{name}.fec"
    anc_path = work / f"{name}.anc"

    own_session = session is None
    sess = session or FemmSession()
    if own_session:
        sess.__enter__()
    femm = sess.femm
    t0 = time.perf_counter()
    failed = True
    try:
        meta = _build_coupon_document(
            femm,
            coupon,
            fec_path=fec_path,
            inlet_current_a=coupon.total_current_a,
            port_voltages_v=[0.0] + pot,
        )
        femm.ci_analyze(1)
        femm.ci_loadsolution()
        try:
            read = _read_coupon_solution(femm, meta)
        finally:
            try:
                femm.co_close()
            except Exception:
                pass
        elapsed = time.perf_counter() - t0
        try:
            femm.ci_close()
        except Exception:
            pass
        failed = False
        if write_artifacts:
            if fec_path.exists():
                _copy_file(fec_path, final_fec)
            if anc_path.exists():
                _copy_file(anc_path, final_anc)
    finally:
        if failed:
            try:
                femm.ci_close()
            except Exception:
                pass
        if own_session:
            sess.__exit__(None, None, None)
        shutil.rmtree(work, ignore_errors=True)

    holes = meta["holes"]
    voltages = read["conductor_voltages_v"]
    currents_inj = read["port_currents_injected_a"]
    v_in = float(voltages[0])
    i_in_raw = float(currents_inj[0])
    via_currents = [-float(i) for i in currents_inj[1:]]
    p_sheet = float(read["p_sheet_w"])
    i_total = float(coupon.total_current_a)
    sum_via = float(sum(via_currents))
    current_residual = abs(i_in_raw - i_total) / abs(i_total)
    kcl_residual = abs(i_in_raw - sum_via) / abs(i_total)
    converged = bool(
        current_residual < 1e-5
        and kcl_residual < 1e-5
        and p_sheet >= 0.0
        and read["n_nodes"] is not None
    )
    n = len(via_currents)
    artifacts: dict[str, Any] = {
        "femm_input": str(final_fec) if write_artifacts and final_fec.exists() else None,
        "femm_solution": str(final_anc) if write_artifacts and final_anc.exists() else None,
    }
    if write_artifacts:
        from planarmag.core.io import sha256_file, write_json

        for key in ("femm_input", "femm_solution"):
            if artifacts.get(key) and Path(artifacts[key]).exists():
                artifacts[key + "_sha256"] = sha256_file(artifacts[key])

    result: dict[str, Any] = {
        "status": "PASSED" if converged else "FAILED",
        "converged": converged,
        "solver": "FEMM current-flow (csolv) 2-D planar (direct prescribed-via-potential check)",
        "solver_version": "FEMM 4.2 22Oct2023 / pyfemm 0.1.4",
        "physics": "DC conduction (f=0 Hz); 2-D sheet with via electrodes held at prescribed potentials v_k",
        "tier": "L2_FEMM_2D",
        "coupon": asdict(coupon),
        "geometry": meta["layout"],
        "settings": {
            "frequency_hz": 0.0,
            "depth_mm": coupon.copper_thickness_m * 1e3,
            "precision": coupon.precision,
            "min_angle_deg": coupon.min_angle_deg,
            "mesh_size_mm": coupon.mesh_size_m * 1e3,
            "arc_max_deg": coupon.arc_max_deg,
            "conductivity_s_per_m": meta["sigma_s_per_m"],
            "rho_effective_ohm_m": coupon.effective_resistivity(),
            "temp_c": coupon.temp_c,
            "inlet_conductor": "IN prescribed total current",
            "via_conductor": "V1..VN prescribed voltage v_k from coupled network solution",
            "outer_other_edges": "natural zero-normal-current",
            "block_integral_type": 0,
            "plane": "2D planar",
        },
        "prescribed_via_potentials_v": pot,
        "problem_info": read["problem_info"],
        "mesh": {
            "reported_nodes": read["n_nodes"],
            "reported_elements": read["n_elements"],
            "mesh_size_m": coupon.mesh_size_m,
            "mesh_size_mm": coupon.mesh_size_m * 1e3,
            "arc_max_deg": coupon.arc_max_deg,
        },
        "metrics": {
            "p_sheet_w": p_sheet,
            "i_total_a": i_total,
            "i_in_a": i_in_raw,
            "i_in_residual_rel": float(current_residual),
            "kcl_via_residual_rel": float(kcl_residual),
            "sum_via_current_a": sum_via,
            "via_current_mean_a": sum_via / n,
            "via_current_min_a": min(via_currents),
            "via_current_max_a": max(via_currents),
            "v_in_v": v_in,
            "elapsed_s": elapsed,
        },
        "via_currents_a": via_currents,
        "via_electrode_voltages_v": [float(v) for v in voltages[1:]],
        "holes": holes,
        "artifacts": artifacts,
        "limitations": [
            "DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss.",
            "2-D planar sheet: no 3-D via barrel geometry or pad/antipad capacitance.",
            "Barrel resistance is a lumped external resistor; this direct check only verifies the sheet solution for prescribed electrode potentials.",
            "Geometry not manufacturing-released; NOT_RELEASED.",
        ],
    }
    if write_artifacts:
        from planarmag.core.io import write_json

        write_json(out / f"{name}.json", result)
    return result


# ---------------------------------------------------------------------------
# Probe runner: old fixed-0 V vs coupled network vs direct FEMM check
# ---------------------------------------------------------------------------


def _default_probe_coupon() -> FemmViaCoupon:
    """3x3 teaching coupon matching tests/test_femm_integration.py geometry."""
    return FemmViaCoupon(
        "3x3-r3c3-rect-p1.2x1.0",
        3,
        3,
        1.2e-3,
        1.0e-3,
        0.30e-3,
        25e-6,
        1.6e-3,
        mesh_size_m=0.15e-3,
    )


def _rel_diff(a: float, b: float) -> float:
    denom = max(abs(b), 1e-300)
    return abs(a - b) / denom


def _compare_models(old_m: dict[str, Any], coupled_m: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "sharing_factor",
        "geometry_factor_sheet",
        "geometry_factor_total",
        "r_sheet_eff_ohm",
        "r_barrel_eff_ohm",
        "r_total_eff_ohm",
        "p_sheet_w",
        "p_barrel_w",
        "p_total_w",
        "via_current_max_over_mean",
        "via_current_min_over_mean",
        "via_current_density_max_a_per_m2",
    ]
    delta = {}
    for key in keys:
        a = float(old_m[key])
        b = float(coupled_m[key])
        delta[key] = {
            "old": a,
            "coupled": b,
            "delta": b - a,
            "relative_change": (b - a) / a if a != 0.0 else float("inf"),
        }
    return delta


def _render_probe_markdown(res: dict[str, Any]) -> str:
    c = res["coupon"]
    ex = res["extraction"]
    old_m = res["comparison"]["old_fixed0v"]
    new_m = res["comparison"]["coupled"]
    delta = res["comparison"]["delta"]
    lines: list[str] = []
    lines.append("# FEMM coupled via-barrel-resistance probe (3x3 coupon)")
    lines.append("")
    lines.append(f"- Status: **{res['status']}** (tier `{res['tier']}`; scope: DC 2-D prototype, NOT_RELEASED)")
    lines.append(f"- Generated (UTC): {res['timestamp_utc']}")
    lines.append(f"- Coupon: `{c['coupon_id']}` — {c['n_rows']}x{c['n_cols']} {c['pattern']}, "
                 f"pitch_x={c['pitch_x_m']*1e3:.2f} mm, pitch_y={c['pitch_y_m']*1e3:.2f} mm, "
                 f"d_finished={c['finished_diameter_m']*1e3:.2f} mm, plating={c['plating_thickness_m']*1e6:.1f} um, "
                 f"barrel_length={c['barrel_length_m']*1e3:.2f} mm, t_cu={c['copper_thickness_m']*1e6:.1f} um, "
                 f"T={c['temp_c']:.1f} degC, I_total={c['total_current_a']:.3f} A")
    lines.append(f"- Barrel resistance per via: R_b = {res['barrel_resistance']['single_via_r_dc_ohm']*1e3:.6f} mOhm "
                 f"(rho_eff = {res['barrel_resistance']['rho_effective_ohm_m']:.6e} Ohm*m)")
    lines.append("")
    lines.append("## Method and cost")
    lines.append("")
    lines.append("1. Extract the (N+1)x(N+1) sheet conductance matrix G (port 0 = inlet, ports 1..N = via electrodes) "
                 "from N+1 FEMM current-flow solves: port p driven at 1 V, all other ports at 0 V; "
                 "the measured injected port currents form column p of G.")
    lines.append("2. Connect each via electrode k through its own constant barrel resistance R_b to the common 0 V return "
                 "(v_k = R_b * I_k) and solve the coupled linear system "
                 "(I_N + G_vv diag(R_b)) I = -G_vi V_in, I_total = G_ii V_in + G_iv diag(R_b) I exactly (no iteration).")
    lines.append(f"3. Extraction cost: **{ex['n_solves']} FEMM solves** for {ex['n_vias']} vias "
                 f"(total extraction {ex['elapsed_s']:.2f} s, per-solve {min(ex['per_solve_elapsed_s']):.2f}–{max(ex['per_solve_elapsed_s']):.2f} s, "
                 f"mesh counts identical across ports: {ex['mesh']['same_counts_all_ports']}, nodes={ex['mesh']['reported_nodes']}, elements={ex['mesh']['reported_elements']}).")
    old_time = res["timings_s"].get("old_adapter_s", 0.0)
    lines.append(f"4. Verification solves: 1 old-adapter fixed-0 V solve ({old_time:.2f} s) "
                 f"and 1 direct FEMM solve holding via electrodes at the coupled potentials "
                 f"({res['timings_s']['direct_femm_s']:.2f} s).")
    lines.append("5. Scope: still DC (0 Hz), 2-D planar sheet, isothermal, lumped constant barrel resistor per via; "
                 "no AC skin/proximity/eddy loss, no 3-D barrel geometry, no thermal feedback.")
    lines.append("")
    lines.append("## Conductance matrix quality (extraction)")
    lines.append("")
    ec = ex["checks"]
    lines.append("| check | value |")
    lines.append("|---|---:|")
    lines.append(f"| reciprocity max abs asymmetry / scale (raw G vs G^T) | {ec['reciprocity_rel']:.3e} |")
    lines.append(f"| row-sum residual / scale (raw / symmetrized G) | {ec['row_sum_raw_rel']:.3e} / {ec['row_sum_sym_rel']:.3e} |")
    lines.append(f"| min eigenvalue of symmetrized G | {ec['min_eigenvalue_full_s']:.6e} S (rel {ec['min_eigenvalue_full_rel']:.3e}) |")
    lines.append(f"| min eigenvalue of G_vv (via submatrix) | {ec['min_eigenvalue_vv_s']:.6e} S |")
    lines.append(f"| max block-integral power vs driven-port power | {ec['max_block_vs_driven_power_rel']:.3e} |")
    lines.append(f"| max voltage prescription deviation | {ec['max_voltage_prescription_deviation_v']:.3e} V |")
    lines.append("")
    lines.append("## Old fixed-0 V vs coupled barrel-resistance model")
    lines.append("")
    lines.append("| metric | old fixed-0 V (adapter) | fixed-0 V from G | coupled network | direct FEMM check | coupled vs old |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    fixed_g = res["fixed_zero_volt_from_G"]["coupon_metrics"]
    direct = res["direct_femm_verification"]["femm"]
    direct_row = {
        "sharing_factor": "—",
        "geometry_factor_sheet": "—",
        "geometry_factor_total": "—",
        "r_sheet_eff_ohm": direct["metrics"]["p_sheet_w"] / (c["total_current_a"] ** 2),
        "r_barrel_eff_ohm": "—",
        "r_total_eff_ohm": "—",
        "p_sheet_w": direct["metrics"]["p_sheet_w"],
        "p_barrel_w": "—",
        "p_total_w": "—",
        "via_current_max_over_mean": "—",
        "via_current_min_over_mean": "—",
        "via_current_density_max_a_per_m2": "—",
    }

    lines.append(f"| sharing factor N*sum(I_k^2)/I_total^2 (-) | {old_m['sharing_factor']:.4f} | {fixed_g['sharing_factor']:.4f} | {new_m['sharing_factor']:.4f} | — | {delta['sharing_factor']['relative_change']*100:+.2f}% |")
    lines.append(f"| K_geom,total = R_total_eff/R_total_ideal (-) | {old_m['geometry_factor_total']:.4f} | {fixed_g['geometry_factor_total']:.4f} | {new_m['geometry_factor_total']:.4f} | — | {delta['geometry_factor_total']['relative_change']*100:+.2f}% |")
    lines.append(f"| K_geom,sheet = R_sheet_eff/R_sheet_ideal (-) | {old_m['geometry_factor_sheet']:.4f} | {fixed_g['geometry_factor_sheet']:.4f} | {new_m['geometry_factor_sheet']:.4f} | — | {delta['geometry_factor_sheet']['relative_change']*100:+.2f}% |")
    lines.append(f"| R_sheet_eff (mOhm) | {old_m['r_sheet_eff_ohm']*1e3:.5f} | {fixed_g['r_sheet_eff_ohm']*1e3:.5f} | {new_m['r_sheet_eff_ohm']*1e3:.5f} | {direct_row['r_sheet_eff_ohm']*1e3:.5f} | {delta['r_sheet_eff_ohm']['relative_change']*100:+.2f}% |")
    lines.append(f"| R_barrel_eff (mOhm) | {old_m['r_barrel_eff_ohm']*1e3:.5f} | {fixed_g['r_barrel_eff_ohm']*1e3:.5f} | {new_m['r_barrel_eff_ohm']*1e3:.5f} | — | {delta['r_barrel_eff_ohm']['relative_change']*100:+.2f}% |")
    lines.append(f"| R_total_eff (mOhm) | {old_m['r_total_eff_ohm']*1e3:.5f} | {fixed_g['r_total_eff_ohm']*1e3:.5f} | {new_m['r_total_eff_ohm']*1e3:.5f} | — | {delta['r_total_eff_ohm']['relative_change']*100:+.2f}% |")
    lines.append(f"| P_sheet (mW) | {old_m['p_sheet_w']*1e3:.4f} | {fixed_g['p_sheet_w']*1e3:.4f} | {new_m['p_sheet_w']*1e3:.4f} | {direct['metrics']['p_sheet_w']*1e3:.4f} | {delta['p_sheet_w']['relative_change']*100:+.2f}% |")
    lines.append(f"| P_barrel = R_b*sum(I_k^2) (mW) | {old_m['p_barrel_w']*1e3:.4f} | {fixed_g['p_barrel_w']*1e3:.4f} | {new_m['p_barrel_w']*1e3:.4f} | — | {delta['p_barrel_w']['relative_change']*100:+.2f}% |")
    lines.append(f"| P_total (mW) | {old_m['p_total_w']*1e3:.4f} | {fixed_g['p_total_w']*1e3:.4f} | {new_m['p_total_w']*1e3:.4f} | — | {delta['p_total_w']['relative_change']*100:+.2f}% |")
    lines.append(f"| I_max / I_mean (-) | {old_m['via_current_max_over_mean']:.3f} | {fixed_g['via_current_max_over_mean']:.3f} | {new_m['via_current_max_over_mean']:.3f} | — | {delta['via_current_max_over_mean']['relative_change']*100:+.2f}% |")
    lines.append(f"| I_min / I_mean (-) | {old_m['via_current_min_over_mean']:.4f} | {fixed_g['via_current_min_over_mean']:.4f} | {new_m['via_current_min_over_mean']:.4f} | — | {delta['via_current_min_over_mean']['relative_change']*100:+.2f}% |")
    lines.append(f"| via inlet potential V_in (mV) | {res['comparison']['old_fixed0v']['v_in_v']*1e3:.4f} | {res['fixed_zero_volt_from_G']['network']['v_in_v']*1e3:.4f} | {res['coupled_model']['network']['v_in_v']*1e3:.4f} | {direct['metrics']['v_in_v']*1e3:.4f} | — |")
    lines.append("")
    lines.append("Note: the old adapter does not report P_barrel or V_in directly; they are derived from its reported via currents and R_b "
                 "(P_barrel = R_b*sum(I_k^2), V_in = R_sheet_eff*I_total; the direct check reports V_in explicitly). "
                 "R_total_eff = (P_sheet + P_barrel)/I_total^2.")
    lines.append("")
    lines.append("## Per-via currents and electrode potentials")
    lines.append("")
    lines.append("| k | row | col | x (mm) | y (mm) | I_old (A) | I_coupled (A) | v_electrode (mV) | I_direct FEMM (A) |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for item in res["comparison"]["per_via"]:
        lines.append(
            f"| {item['hole_index']} | {item['row']} | {item['col']} | {item['x_mm']:.2f} | {item['y_mm']:.2f} | "
            f"{item['i_old_a']:.6f} | {item['i_coupled_a']:.6f} | {item['v_electrode_coupled_v']*1e3:.4f} | {item['i_direct_a']:.6f} |"
        )
    lines.append("")
    lines.append("## KCL, energy conservation and non-negativity checks")
    lines.append("")
    lines.append("| check | value | criterion | pass |")
    lines.append("|---|---:|---:|:---:|")
    nc = res["coupled_model"]["network"]["checks"]
    lines.append(f"| network KCL residual (inlet/via/sum, rel to I_total) | {nc['kcl_residual_rel']:.3e} | < {nc['kcl_tolerance_rel']:.0e} | {'YES' if nc['kcl_ok'] else 'NO'} |")
    lines.append(f"| energy balance |V_in*I_total - (P_sheet+P_barrel)| / V_in*I_total | {nc['energy_balance_residual_rel']:.3e} | < {nc['energy_tolerance_rel']:.0e} | {'YES' if nc['energy_ok'] else 'NO'} |")
    lines.append(f"| sheet loss identity (port power vs v^T G v) | {nc['sheet_power_identity_residual_rel']:.3e} | < {nc['energy_tolerance_rel']:.0e} | {'YES' if nc['power_identity_ok'] else 'NO'} |")
    lines.append(f"| barrel law max|v_k - R_b I_k| / (R_b I_total) | {nc['barrel_law_residual_rel']:.3e} | < {BARREL_LAW_TOL_REL:.0e} | {'YES' if nc['barrel_law_ok'] else 'NO'} |")
    min_i_value = float(res["coupled_model"]["network"]["via_current_min_a"])
    min_v_value = float(min(res["coupled_model"]["network"]["via_electrode_potentials_v"]))
    lines.append(f"| non-negativity (all I_k, v_k, losses >= 0 within tol) | min(I_k)={min_i_value:.3e} A, min(v_k)={min_v_value:.3e} V | tolerance | {'YES' if nc['non_negativity_ok'] else 'NO'} |")
    da = res["direct_femm_verification"]["agreement"]
    dc = res["direct_femm_verification"]["checks"]
    lines.append(f"| direct FEMM check: max |I_direct - I_coupled| / I_total | {da['max_via_current_diff_rel_i_total']:.3e} | < {dc['tolerance_rel']:.0e} | {'YES' if dc['via_currents_agree_ok'] else 'NO'} |")
    lines.append(f"| direct FEMM check: |P_sheet_direct - P_sheet_network| / P_sheet_network | {da['p_sheet_rel_diff']:.3e} | < {dc['tolerance_rel']:.0e} | {'YES' if dc['p_sheet_agree_ok'] else 'NO'} |")
    lines.append(f"| direct FEMM check: |V_in_direct - V_in_network| / V_in_network | {da['v_in_rel_diff']:.3e} | < {dc['tolerance_rel']:.0e} | {'YES' if dc['v_in_agree_ok'] else 'NO'} |")
    lines.append(f"| direct FEMM KCL residual / I_total | {direct['metrics']['kcl_via_residual_rel']:.3e} | < 1e-5 | {'YES' if direct['status'] == 'PASSED' else 'NO'} |")
    lines.append("")
    lines.append("## Findings")
    lines.append("")
    lines.append(res["findings_markdown"])
    lines.append("")
    lines.append("## Checks summary")
    lines.append("")
    for key, val in res["checks"].items():
        lines.append(f"- `{key}`: {val}")
    lines.append("")
    lines.append("## Limitations and integration notes")
    lines.append("")
    for item in res["limitations"]:
        lines.append(f"- {item}")
    for item in res["integration_notes"]:
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


def run_coupled_probe(
    coupon: FemmViaCoupon | None = None,
    out_dir: str | Path = "artifacts/data_factory/femm_coupled_probe",
    *,
    write_artifacts: bool = True,
    run_old_adapter: bool = True,
) -> dict[str, Any]:
    """Run the full old-vs-coupled-vs-direct probe on one coupon.

    Opens one :class:`FemmSession` (which owns the shared FEMM lock for the whole
    measurement sequence).  Writes ``<coupon>_coupled_probe.json`` and ``.md``
    into ``out_dir`` plus raw FEMM artifacts in subdirectories.
    """
    from planarmag.core.io import write_json, write_text

    coupon = coupon or _default_probe_coupon()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ana = coupon.analytical()
    r_b = float(ana["single_via_r_dc_ohm"])
    r_b_alt = via_dc_resistance(
        coupon.finished_diameter_m,
        coupon.plating_thickness_m,
        coupon.barrel_length_m,
        coupon.effective_resistivity(),
    )
    r_b_consistent = abs(r_b - r_b_alt) <= 1e-12 * max(r_b, 1e-30)

    timings: dict[str, float] = {}
    # FemmSession.__enter__ acquires the shared FEMM lock (300 s retry) and
    # releases it on exit; all solves below reuse this one session.
    with FemmSession() as session:
        t0 = time.perf_counter()
        extraction = extract_port_conductance_matrix(
            coupon,
            session=session,
            artifact_dir=(out / "extraction") if write_artifacts else None,
        )
        timings["extraction_s"] = time.perf_counter() - t0

        coupled_net = solve_coupled_network(extraction["conductance_s"], r_b, coupon.total_current_a)
        fixed_net = solve_fixed_zero_volt_network(extraction["conductance_s"], coupon.total_current_a)

        old_fe: dict[str, Any] | None = None
        if run_old_adapter:
            t0 = time.perf_counter()
            old_fe = solve_via_coupon(coupon, out / "old_fixed0v", session=session, write_artifacts=write_artifacts)
            timings["old_adapter_s"] = time.perf_counter() - t0

        direct_coupon = replace(coupon, coupon_id=f"{coupon.coupon_id}-coupled-direct")
        t0 = time.perf_counter()
        direct_fe = solve_femm_with_via_potentials(
            direct_coupon,
            coupled_net["via_electrode_potentials_v"],
            out / "coupled_direct",
            session=session,
            write_artifacts=write_artifacts,
        )
        timings["direct_femm_s"] = time.perf_counter() - t0

    coupled_m = coupon_resistance_metrics(
        coupon,
        coupled_net["via_currents_a"],
        coupled_net["p_sheet_w"],
        p_barrel_w=coupled_net["p_barrel_w"],
    )
    fixed_m = coupon_resistance_metrics(
        coupon,
        fixed_net["via_currents_a"],
        fixed_net["p_sheet_w"],
    )
    if old_fe is not None:
        old_m = coupon_resistance_metrics(
            coupon,
            old_fe["via_currents_a"],
            old_fe["metrics"]["p_sheet_w"],
        )
        # consistency of our metric wrapper with the adapter's own reported metrics
        adapter_m = old_fe["metrics"]
        metric_consistency = {
            key: {
                "wrapper": float(old_m[key]),
                "adapter": float(adapter_m[key]),
                "rel_diff": _rel_diff(float(old_m[key]), float(adapter_m[key])),
            }
            for key in (
                "sharing_factor",
                "geometry_factor_sheet",
                "geometry_factor_total",
                "r_sheet_eff_ohm",
                "r_barrel_eff_ohm",
                "r_total_eff_ohm",
                "p_sheet_w",
            )
        }
        old_v_in = float(old_fe["metrics"]["r_sheet_eff_ohm"]) * float(coupon.total_current_a)
        old_m = {
            **old_m,
            "source": "adapter.solve_via_coupon (real FEMM fixed-0 V) plus derived P_barrel/V_in from reported via currents",
            "v_in_v": old_v_in,
            "status": old_fe["status"],
            "elapsed_s": old_fe["metrics"]["elapsed_s"],
            "via_currents_a": [float(x) for x in old_fe["via_currents_a"]],
            "sharing_factor_adapter": float(adapter_m["sharing_factor"]),
            "geometry_factor_total_adapter": float(adapter_m["geometry_factor_total"]),
            "geometry_factor_sheet_adapter": float(adapter_m["geometry_factor_sheet"]),
        }
        old_vs_g = {
            "max_abs_via_current_diff_a": max(
                abs(a - b) for a, b in zip(old_fe["via_currents_a"], fixed_net["via_currents_a"])
            ),
            "max_via_current_diff_rel_i_total": max(
                abs(a - b) for a, b in zip(old_fe["via_currents_a"], fixed_net["via_currents_a"])
            )
            / float(coupon.total_current_a),
            "sharing_factor_abs_diff": abs(float(old_m["sharing_factor"]) - float(fixed_m["sharing_factor"])),
            "geometry_factor_total_abs_diff": abs(float(old_m["geometry_factor_total"]) - float(fixed_m["geometry_factor_total"])),
            "p_sheet_rel_diff": _rel_diff(float(old_m["p_sheet_w"]), float(fixed_m["p_sheet_w"])),
        }
    else:
        old_m = dict(fixed_m)
        old_m["source"] = "fixed-0 V evaluated on extracted G (adapter solve skipped)"
        old_m["v_in_v"] = float(fixed_net["v_in_v"])
        old_m["via_currents_a"] = [float(x) for x in fixed_net["via_currents_a"]]
        metric_consistency = {}
        old_vs_g = {"skipped": True}

    # direct FEMM check agreement
    i_direct = [float(x) for x in direct_fe["via_currents_a"]]
    i_coupled = [float(x) for x in coupled_net["via_currents_a"]]
    i_total = float(coupon.total_current_a)
    max_abs_diff = max(abs(a - b) for a, b in zip(i_direct, i_coupled))
    l2_c = math.sqrt(sum(b * b for b in i_coupled))
    l2_diff = math.sqrt(sum((a - b) ** 2 for a, b in zip(i_direct, i_coupled)))
    agreement = {
        "max_abs_via_current_diff_a": float(max_abs_diff),
        "max_via_current_diff_rel_i_total": float(max_abs_diff / i_total),
        "via_current_l2_diff_rel": float(l2_diff / l2_c) if l2_c else float("inf"),
        "p_sheet_direct_w": float(direct_fe["metrics"]["p_sheet_w"]),
        "p_sheet_network_w": float(coupled_net["p_sheet_w"]),
        "p_sheet_rel_diff": _rel_diff(float(direct_fe["metrics"]["p_sheet_w"]), float(coupled_net["p_sheet_w"])),
        "v_in_direct_v": float(direct_fe["metrics"]["v_in_v"]),
        "v_in_network_v": float(coupled_net["v_in_v"]),
        "v_in_rel_diff": _rel_diff(float(direct_fe["metrics"]["v_in_v"]), float(coupled_net["v_in_v"])),
    }
    direct_tol = 1e-2
    direct_checks = {
        "tolerance_rel": direct_tol,
        "via_currents_agree_ok": bool(agreement["max_via_current_diff_rel_i_total"] < direct_tol),
        "p_sheet_agree_ok": bool(agreement["p_sheet_rel_diff"] < direct_tol),
        "v_in_agree_ok": bool(agreement["v_in_rel_diff"] < direct_tol),
        "femm_kcl_ok": bool(direct_fe["status"] == "PASSED"),
    }

    ec = extraction["checks"]
    checks: dict[str, bool] = {
        "barrel_r_consistent_with_analytical": bool(r_b_consistent),
        "extraction_reciprocity_ok": bool(ec["reciprocity_rel"] < 1e-2),
        "extraction_row_sum_ok": bool(ec["row_sum_sym_rel"] < 1e-4),
        "extraction_passivity_ok": bool(ec["passivity_ok"] and ec["vv_positive_definite_ok"]),
        "extraction_block_power_ok": bool(ec["max_block_vs_driven_power_rel"] < 1e-2),
        "extraction_mesh_consistent": bool(ec["same_mesh_counts_all_ports"]),
        "coupled_kcl_ok": bool(coupled_net["checks"]["kcl_ok"]),
        "coupled_energy_ok": bool(coupled_net["checks"]["energy_ok"]),
        "coupled_power_identity_ok": bool(coupled_net["checks"]["power_identity_ok"]),
        "coupled_barrel_law_ok": bool(coupled_net["checks"]["barrel_law_ok"]),
        "coupled_non_negativity_ok": bool(coupled_net["checks"]["non_negativity_ok"]),
        "direct_femm_status_ok": bool(direct_fe["status"] == "PASSED"),
        "direct_via_currents_agree_ok": bool(direct_checks["via_currents_agree_ok"]),
        "direct_sheet_loss_agree_ok": bool(direct_checks["p_sheet_agree_ok"]),
        "direct_vin_agree_ok": bool(direct_checks["v_in_agree_ok"]),
    }
    if old_fe is not None:
        checks["old_adapter_status_ok"] = bool(old_fe["status"] == "PASSED")
        checks["old_from_G_matches_adapter_ok"] = bool(
            old_vs_g["max_via_current_diff_rel_i_total"] < 1e-2
            and old_vs_g["p_sheet_rel_diff"] < 1e-2
            and old_vs_g["sharing_factor_abs_diff"] < 1e-3
        )
        checks["old_metric_wrapper_matches_adapter_ok"] = bool(
            all(v["rel_diff"] < 1e-9 for v in metric_consistency.values())
        )
    verified = all(checks.values())

    per_via = []
    for k, (row_i, col_i, x_mm, y_mm) in enumerate(
        [(h["row"], h["col"], h["x_mm"], h["y_mm"]) for h in coupon.layout_mm()["holes"]]
    ):
        per_via.append(
            {
                "hole_index": k,
                "row": row_i,
                "col": col_i,
                "x_mm": x_mm,
                "y_mm": y_mm,
                "i_old_a": float(old_fe["via_currents_a"][k]) if old_fe is not None else float(fixed_net["via_currents_a"][k]),
                "i_coupled_a": float(i_coupled[k]),
                "v_electrode_coupled_v": float(coupled_net["via_electrode_potentials_v"][k]),
                "i_fixed0v_from_G_a": float(fixed_net["via_currents_a"][k]),
                "i_direct_a": float(i_direct[k]),
                "v_prescribed_direct_v": float(direct_fe["prescribed_via_potentials_v"][k]),
            }
        )

    # dynamic findings text
    new_m = coupled_m
    delta = _compare_models(old_m, coupled_m)
    d_sharing = delta["sharing_factor"]["relative_change"] * 100.0
    d_kg = delta["geometry_factor_total"]["relative_change"] * 100.0
    d_ps = delta["p_sheet_w"]["relative_change"] * 100.0
    d_pb = delta["p_barrel_w"]["relative_change"] * 100.0
    c_label = "lower" if d_kg < 0 else "higher"
    findings = (
        f"- Coupling the barrel resistance changes the via current sharing from sharing_factor = {old_m['sharing_factor']:.4f} "
        f"(old fixed-0 V) to {new_m['sharing_factor']:.4f} ({d_sharing:+.2f}%). The old fixed-0 V model lets current crowd into the "
        f"vias closest to the inlet; the barrel voltage drop v_k = R_b I_k raises the potential of heavily loaded vias and pushes "
        f"current toward the far vias (see per-via table).\n"
        f"- K_geom,total = R_total_eff / R_total_ideal changes from {old_m['geometry_factor_total']:.4f} (old) to "
        f"{new_m['geometry_factor_total']:.4f} (coupled, {d_kg:+.2f}%); i.e. the coupled result is {abs(d_kg):.2f}% {c_label}. "
        f"The old fixed-0 V model does NOT minimize total dissipation (sheet + barrel): it minimizes sheet dissipation only, "
        f"so its total effective resistance is an upper bound relative to the consistent coupled solution (Thomson principle).\n"
        f"- P_sheet changes from {old_m['p_sheet_w']*1e3:.4f} mW to {new_m['p_sheet_w']*1e3:.4f} mW ({d_ps:+.2f}%) and "
        f"P_barrel from {old_m['p_barrel_w']*1e3:.4f} mW to {new_m['p_barrel_w']*1e3:.4f} mW ({d_pb:+.2f}%); "
        f"total loss changes from {old_m['p_total_w']*1e3:.4f} mW to {new_m['p_total_w']*1e3:.4f} mW "
        f"({delta['p_total_w']['relative_change']*100:+.2f}%).\n"
        f"- Direct FEMM verification with the coupled electrode potentials reproduces the network via currents to "
        f"{agreement['max_via_current_diff_rel_i_total']:.3e} * I_total, sheet loss to {agreement['p_sheet_rel_diff']:.3e} "
        f"and inlet potential to {agreement['v_in_rel_diff']:.3e}."
    )
    integration_notes = [
        "Keep adapter.solve_via_coupon as the default; add an opt-in flag (e.g. via_coupling='fixed0v' | 'barrel_network') once accepted.",
        "Cache/reuse the extracted conductance matrix per coupon geometry + mesh: N+1 solves per layout is the dominant cost; "
        "a layout scan with 12 candidates would need 12*(N+1) solves (260 solves for N=20) unless a shared-mesh/multi-excitation path is added.",
        "If promoted, export the coupled entry point from solvers/femm/__init__.py and record the G matrix, R_b(T), mesh and checks in the run artifact/schema (schema_version bump).",
        "For N=20, the same method costs 21 FEMM solves; verify runtime under the shared lock before enabling in factory scans.",
    ]
    limitations = [
        "DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss.",
        "2-D planar sheet only: no 3-D barrel geometry, pad/antipad capacitance, dielectric loss or magnetic/core effects.",
        "Barrel resistance is a lumped constant R_b(T) per via (finished hole diameter, plating thickness, barrel length, rho(T)); no current crowding inside the barrel, no thermal feedback or temperature rise.",
        "The 2-D sheet still models each via hole as an insulating circle with an equipotential wall boundary; the port conductance matrix is exact for the FEMM discretisation/mesh used, not for continuum physics beyond it.",
        "Prototype evidence on one 3x3 teaching coupon; mesh-size convergence of K_geom,total for the coupled model was not re-run here (old adapter mesh study does not transfer automatically).",
        "Geometry is a teaching coupon; NOT_RELEASED, not fabrication-ready, not insulation/thermal qualified.",
    ]

    result: dict[str, Any] = {
        "schema": "femm_coupled_probe_v1",
        "status": "VERIFIED" if verified else "FAILED",
        "verified": bool(verified),
        "tier": "L2_FEMM_2D",
        "scope": "Prototype coupled via-barrel-resistance DC 2-D FEMM current-flow network; teaching coupon; NOT_RELEASED",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "coupon": asdict(coupon),
        "geometry": coupon.layout_mm(),
        "barrel_resistance": {
            "formula": "R_b = rho(T) * L_barrel / (pi * t * (d_finished + t))",
            "rho_effective_ohm_m": coupon.effective_resistivity(),
            "temp_c": coupon.temp_c,
            "single_via_r_dc_ohm": r_b,
            "via_barrel_area_m2": float(ana["via_barrel_area_m2"]),
            "consistent_with_analytical": bool(r_b_consistent),
        },
        "method": {
            "name": "multi-port sheet conductance extraction + series barrel-resistance coupling",
            "port_order": extraction["port_names"],
            "extraction_solves": extraction["n_solves"],
            "extraction_cost": f"N+1 = {extraction['n_solves']} FEMM current-flow solves per coupon/mesh",
            "linear_system": "(I_N + G_vv diag(R_b)) I = -G_vi V_in ; I_total = G_ii V_in + G_iv diag(R_b) I",
            "sign_convention": "G maps port voltages to currents injected into the sheet; I_k = -J_via,k is current leaving the sheet into barrel k; v_k = R_b I_k; common return at 0 V",
            "applies_to": "DC (0 Hz), 2-D planar copper sheet, isothermal, lumped constant barrel resistance per via",
            "femm_lock_path": str(FEMM_LOCK_PATH),
            "femm_lock_owner": "adapter.FemmSession.__enter__/__exit__ (built-in cross-process lock; not acquired manually here)",
        },
        "port_order": extraction["port_names"],
        "extraction": extraction,
        "coupled_model": {
            "network": coupled_net,
            "coupon_metrics": coupled_m,
            "via_currents_a": coupled_net["via_currents_a"],
            "via_electrode_potentials_v": coupled_net["via_electrode_potentials_v"],
        },
        "fixed_zero_volt_from_G": {
            "network": fixed_net,
            "coupon_metrics": fixed_m,
        },
        "old_adapter_result": old_fe,
        "old_adapter_view": old_m,
        "old_adapter_metric_consistency": metric_consistency,
        "old_adapter_vs_fixed_from_G": old_vs_g,
        "direct_femm_verification": {
            "femm": direct_fe,
            "agreement": agreement,
            "checks": direct_checks,
        },
        "comparison": {
            "old_fixed0v": old_m,
            "fixed0v_from_G": fixed_m,
            "coupled": coupled_m,
            "delta": delta,
            "per_via": per_via,
            "delta_definition": "coupled - old fixed-0 V (adapter result when available); relative_change = delta / old",
        },
        "timings_s": timings,
        "checks": checks,
        "findings_markdown": findings,
        "limitations": limitations,
        "integration_notes": integration_notes,
        "artifacts": {
            "probe_json": None,
            "probe_markdown": None,
            "extraction": extraction["artifacts"],
            "old_adapter": old_fe["artifacts"] if old_fe is not None else None,
            "direct_femm": direct_fe["artifacts"],
        },
    }

    stem = f"{_safe_name(coupon.coupon_id)}_coupled_probe"
    md_path = out / f"{stem}.md"
    json_path = out / f"{stem}.json"
    result["artifacts"]["probe_markdown"] = str(md_path)
    result["artifacts"]["probe_json"] = str(json_path)
    write_text(md_path, _render_probe_markdown(result))
    write_json(json_path, result)
    return result


# ---------------------------------------------------------------------------
# BENCHMARK-001 N=20 coupled probe: best and worst fixed-0 V layouts
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[4]
N20_LAYOUT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "label": "best_fixed0v",
        "coupon_id": "layout20-r5c4-rect-p1.0",
        "n_rows": 5,
        "n_cols": 4,
        "pattern": "rect",
        "pitch_x_mm": 1.0,
        "pitch_y_mm": 1.0,
        "pad_width_mm": 6.5,
    },
    {
        "label": "worst_fixed0v",
        "coupon_id": "layout20-r4c5-staggered-p1.4",
        "n_rows": 4,
        "n_cols": 5,
        "pattern": "staggered",
        "pitch_x_mm": 1.4,
        "pitch_y_mm": 1.4,
        "pad_width_mm": 6.5,
    },
)
N20_COMMON_PARAMETERS: dict[str, float] = {
    "finished_diameter_mm": 0.30,
    "plating_um": 25.0,
    "barrel_length_mm": 1.6,
    "inlet_length_mm": 3.0,
    "edge_margin_mm": 1.2,
    "copper_thickness_um": 35.0,
    "temp_c": 20.0,
    "total_current_a": 1.0,
    "mesh_size_mm": 0.15,
    "arc_max_deg": 12.0,
    "precision": 1e-9,
    "min_angle_deg": 25.0,
}
_COUPON_MATCH_FIELDS = (
    "n_rows",
    "n_cols",
    "pitch_x_m",
    "pitch_y_m",
    "finished_diameter_m",
    "plating_thickness_m",
    "barrel_length_m",
    "inlet_length_m",
    "pad_width_m",
    "edge_margin_m",
    "copper_thickness_m",
    "pattern",
    "total_current_a",
    "temp_c",
    "mesh_size_m",
    "arc_max_deg",
    "precision",
    "min_angle_deg",
)


def default_n20_probe_coupons() -> list[FemmViaCoupon]:
    """The two representative BENCHMARK-001 N=20 coupons (best/worst at fixed 0 V)."""
    return [build_n20_probe_coupon(spec["coupon_id"]) for spec in N20_LAYOUT_SPECS]


def build_n20_probe_coupon(coupon_id: str) -> FemmViaCoupon:
    spec = next((s for s in N20_LAYOUT_SPECS if s["coupon_id"] == coupon_id), None)
    if spec is None:
        raise ValueError(f"unknown N=20 probe coupon_id {coupon_id!r}")
    c = N20_COMMON_PARAMETERS
    return FemmViaCoupon(
        coupon_id=coupon_id,
        n_rows=int(spec["n_rows"]),
        n_cols=int(spec["n_cols"]),
        pitch_x_m=float(spec["pitch_x_mm"]) * 1e-3,
        pitch_y_m=float(spec["pitch_y_mm"]) * 1e-3,
        finished_diameter_m=float(c["finished_diameter_mm"]) * 1e-3,
        plating_thickness_m=float(c["plating_um"]) * 1e-6,
        barrel_length_m=float(c["barrel_length_mm"]) * 1e-3,
        inlet_length_m=float(c["inlet_length_mm"]) * 1e-3,
        pad_width_m=float(spec["pad_width_mm"]) * 1e-3,
        edge_margin_m=float(c["edge_margin_mm"]) * 1e-3,
        copper_thickness_m=float(c["copper_thickness_um"]) * 1e-6,
        pattern=str(spec["pattern"]),
        total_current_a=float(c["total_current_a"]),
        temp_c=float(c["temp_c"]),
        mesh_size_m=float(c["mesh_size_mm"]) * 1e-3,
        arc_max_deg=float(c["arc_max_deg"]),
        precision=float(c["precision"]),
        min_angle_deg=float(c["min_angle_deg"]),
    )


def _load_layout_n20_reference(coupon_id: str, layout_n20_root: str | Path) -> dict[str, Any] | None:
    """Read-only load of the existing fixed-0 V layout_n20 artifact for a coupon."""
    from planarmag.core.io import sha256_file

    p = Path(layout_n20_root) / coupon_id / f"{coupon_id}.json"
    if not p.exists():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    art = data.get("artifacts", {})
    hash_checks: dict[str, bool | None] = {}
    for key in ("femm_input", "femm_solution"):
        stored = art.get(key + "_sha256")
        path_str = art.get(key)
        if stored and path_str and Path(path_str).exists():
            hash_checks[key + "_sha256_matches_file"] = sha256_file(path_str) == stored
        else:
            hash_checks[key + "_sha256_matches_file"] = None
    return {
        "artifact_path": str(p),
        "artifact_sha256": sha256_file(p),
        "status": data.get("status"),
        "converged": data.get("converged"),
        "coupon": data.get("coupon"),
        "metrics": data.get("metrics"),
        "via_currents_a": data.get("via_currents_a"),
        "mesh": data.get("mesh"),
        "settings": data.get("settings"),
        "artifacts": art,
        "hash_checks": hash_checks,
        "read_only_note": "read from artifacts/data_factory/femm_layout_n20; this probe never writes there",
    }


def _coupon_matches_reference(coupon: FemmViaCoupon, ref_coupon: Any) -> bool:
    if not isinstance(ref_coupon, dict):
        return False
    mine = asdict(coupon)
    for key in _COUPON_MATCH_FIELDS:
        a = mine.get(key)
        b = ref_coupon.get(key)
        if isinstance(a, str) or isinstance(b, str):
            if a != b:
                return False
        elif isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if not math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=1e-15):
                return False
        else:
            return False
    return True


def run_n20_layout_probe(
    coupon: FemmViaCoupon,
    *,
    label: str,
    session: FemmSession,
    layout_n20_root: str | Path = REPO_ROOT / "artifacts" / "data_factory" / "femm_layout_n20",
    raw_artifact_dir: str | Path | None = None,
    write_raw_artifacts: bool = True,
) -> dict[str, Any]:
    """Run one N=20 layout: 21-solve conductance extraction + coupled solve + direct check.

    The existing fixed-0 V reference artifact is loaded read-only from
    ``layout_n20_root`` and compared against the fixed-0 V solution rebuilt from
    the extracted conductance matrix.  ``session`` must be an open FemmSession
    (it owns the shared FEMM lock).
    """
    ana = coupon.analytical()
    r_b = float(ana["single_via_r_dc_ohm"])
    r_b_alt = via_dc_resistance(
        coupon.finished_diameter_m,
        coupon.plating_thickness_m,
        coupon.barrel_length_m,
        coupon.effective_resistivity(),
    )
    r_b_consistent = abs(r_b - r_b_alt) <= 1e-12 * max(r_b, 1e-30)
    i_total = float(coupon.total_current_a)
    n_vias = coupon.n_rows * coupon.n_cols
    raw_dir = Path(raw_artifact_dir) if raw_artifact_dir is not None else None
    reference = _load_layout_n20_reference(coupon.coupon_id, layout_n20_root)

    timings: dict[str, float] = {}
    t0 = time.perf_counter()
    extraction = extract_port_conductance_matrix(
        coupon,
        session=session,
        artifact_dir=(raw_dir / "extraction") if (write_raw_artifacts and raw_dir is not None) else None,
    )
    timings["extraction_s"] = time.perf_counter() - t0

    coupled_net = solve_coupled_network(extraction["conductance_s"], r_b, i_total)
    fixed_net = solve_fixed_zero_volt_network(extraction["conductance_s"], i_total)

    direct_coupon = replace(coupon, coupon_id=f"{coupon.coupon_id}-coupled-direct")
    t0 = time.perf_counter()
    if write_raw_artifacts and raw_dir is not None:
        direct_fe = solve_femm_with_via_potentials(
            direct_coupon,
            coupled_net["via_electrode_potentials_v"],
            raw_dir / "coupled_direct",
            session=session,
            write_artifacts=True,
        )
    else:
        with tempfile.TemporaryDirectory(prefix="pmdos_n20_direct_") as td:
            direct_fe = solve_femm_with_via_potentials(
                direct_coupon,
                coupled_net["via_electrode_potentials_v"],
                td,
                session=session,
                write_artifacts=False,
            )
    timings["direct_femm_s"] = time.perf_counter() - t0

    coupled_m = coupon_resistance_metrics(
        coupon,
        coupled_net["via_currents_a"],
        coupled_net["p_sheet_w"],
        p_barrel_w=coupled_net["p_barrel_w"],
    )
    fixed_m = coupon_resistance_metrics(
        coupon,
        fixed_net["via_currents_a"],
        fixed_net["p_sheet_w"],
    )

    metric_keys = (
        "sharing_factor",
        "geometry_factor_sheet",
        "geometry_factor_total",
        "r_sheet_eff_ohm",
        "r_barrel_eff_ohm",
        "r_total_eff_ohm",
        "p_sheet_w",
        "p_barrel_w",
        "p_total_w",
        "via_current_max_over_mean",
        "via_current_min_over_mean",
    )
    reference_metric_consistency: dict[str, Any] = {}
    reference_vs_g: dict[str, Any] = {"available": False}
    if reference is not None and reference.get("status") == "PASSED" and reference.get("via_currents_a"):
        ref_ad = reference["metrics"]
        ref_m = coupon_resistance_metrics(coupon, reference["via_currents_a"], ref_ad["p_sheet_w"])
        # The old adapter JSON does not carry loss fields explicitly; derive them
        # from its reported effective resistances for the consistency table.
        ref_ad_cmp = dict(ref_ad)
        if "p_barrel_w" not in ref_ad_cmp and "r_barrel_eff_ohm" in ref_ad_cmp:
            ref_ad_cmp["p_barrel_w"] = float(ref_ad_cmp["r_barrel_eff_ohm"]) * i_total * i_total
        if "p_total_w" not in ref_ad_cmp and "r_total_eff_ohm" in ref_ad_cmp:
            ref_ad_cmp["p_total_w"] = float(ref_ad_cmp["r_total_eff_ohm"]) * i_total * i_total
        reference_metric_consistency = {
            key: {
                "wrapper": float(ref_m[key]),
                "reference": float(ref_ad_cmp[key]),
                "derived_from_reference_resistance": key in ("p_barrel_w", "p_total_w") and key not in ref_ad,
                "rel_diff": _rel_diff(float(ref_m[key]), float(ref_ad_cmp[key])),
            }
            for key in metric_keys
        }
        old_m: dict[str, Any] = {
            **ref_m,
            "source": "layout_n20 fixed-0 V reference artifact (adapter solve; read-only)",
            "v_in_v": float(ref_ad["r_sheet_eff_ohm"]) * i_total,
            "status": reference["status"],
            "elapsed_s": ref_ad.get("elapsed_s"),
            "via_currents_a": [float(x) for x in reference["via_currents_a"]],
        }
        reference_vs_g = {
            "available": True,
            "max_abs_via_current_diff_a": max(
                abs(float(a) - float(b)) for a, b in zip(reference["via_currents_a"], fixed_net["via_currents_a"])
            ),
            "max_via_current_diff_rel_i_total": max(
                abs(float(a) - float(b)) for a, b in zip(reference["via_currents_a"], fixed_net["via_currents_a"])
            )
            / i_total,
            "sharing_factor_abs_diff": abs(float(ref_m["sharing_factor"]) - float(fixed_m["sharing_factor"])),
            "geometry_factor_total_abs_diff": abs(
                float(ref_m["geometry_factor_total"]) - float(fixed_m["geometry_factor_total"])
            ),
            "p_sheet_rel_diff": _rel_diff(float(ref_m["p_sheet_w"]), float(fixed_m["p_sheet_w"])),
        }
    else:
        old_m = {
            **fixed_m,
            "source": "fixed-0 V evaluated on extracted G (layout_n20 reference missing or not PASSED)",
            "v_in_v": float(fixed_net["v_in_v"]),
            "via_currents_a": [float(x) for x in fixed_net["via_currents_a"]],
        }

    # direct FEMM check agreement
    i_direct = [float(x) for x in direct_fe["via_currents_a"]]
    i_coupled = [float(x) for x in coupled_net["via_currents_a"]]
    max_abs_diff = max(abs(a - b) for a, b in zip(i_direct, i_coupled))
    l2_c = math.sqrt(sum(b * b for b in i_coupled))
    l2_diff = math.sqrt(sum((a - b) ** 2 for a, b in zip(i_direct, i_coupled)))
    agreement = {
        "max_abs_via_current_diff_a": float(max_abs_diff),
        "max_via_current_diff_rel_i_total": float(max_abs_diff / i_total),
        "via_current_l2_diff_rel": float(l2_diff / l2_c) if l2_c else float("inf"),
        "p_sheet_direct_w": float(direct_fe["metrics"]["p_sheet_w"]),
        "p_sheet_network_w": float(coupled_net["p_sheet_w"]),
        "p_sheet_rel_diff": _rel_diff(float(direct_fe["metrics"]["p_sheet_w"]), float(coupled_net["p_sheet_w"])),
        "v_in_direct_v": float(direct_fe["metrics"]["v_in_v"]),
        "v_in_network_v": float(coupled_net["v_in_v"]),
        "v_in_rel_diff": _rel_diff(float(direct_fe["metrics"]["v_in_v"]), float(coupled_net["v_in_v"])),
    }
    direct_tol = 1e-2
    direct_checks = {
        "tolerance_rel": direct_tol,
        "via_currents_agree_ok": bool(agreement["max_via_current_diff_rel_i_total"] < direct_tol),
        "p_sheet_agree_ok": bool(agreement["p_sheet_rel_diff"] < direct_tol),
        "v_in_agree_ok": bool(agreement["v_in_rel_diff"] < direct_tol),
        "femm_kcl_ok": bool(direct_fe["status"] == "PASSED"),
    }

    ec = extraction["checks"]
    ref_mesh = (reference or {}).get("mesh") or {}
    ref_hash_checks = (reference or {}).get("hash_checks") or {}
    checks: dict[str, bool] = {
        "barrel_r_consistent_with_analytical": bool(r_b_consistent),
        "reference_available": bool(reference is not None),
        "reference_coupon_matches_design": bool(
            reference is not None and _coupon_matches_reference(coupon, reference.get("coupon"))
        ),
        "reference_status_ok": bool(reference is not None and reference.get("status") == "PASSED"),
        "reference_femm_input_hash_ok": bool(ref_hash_checks.get("femm_input_sha256_matches_file") is True),
        "reference_femm_solution_hash_ok": bool(ref_hash_checks.get("femm_solution_sha256_matches_file") is True),
        "extraction_reciprocity_ok": bool(ec["reciprocity_rel"] < 1e-2),
        "extraction_row_sum_ok": bool(ec["row_sum_sym_rel"] < 1e-4),
        "extraction_passivity_ok": bool(ec["passivity_ok"] and ec["vv_positive_definite_ok"]),
        "extraction_block_power_ok": bool(ec["max_block_vs_driven_power_rel"] < 1e-2),
        "extraction_mesh_consistent": bool(ec["same_mesh_counts_all_ports"]),
        "extraction_mesh_matches_reference": bool(
            reference is not None
            and extraction["mesh"].get("reported_nodes") == ref_mesh.get("reported_nodes")
            and extraction["mesh"].get("reported_elements") == ref_mesh.get("reported_elements")
        ),
        "coupled_kcl_ok": bool(coupled_net["checks"]["kcl_ok"]),
        "coupled_energy_ok": bool(coupled_net["checks"]["energy_ok"]),
        "coupled_power_identity_ok": bool(coupled_net["checks"]["power_identity_ok"]),
        "coupled_barrel_law_ok": bool(coupled_net["checks"]["barrel_law_ok"]),
        "coupled_non_negativity_ok": bool(coupled_net["checks"]["non_negativity_ok"]),
        "direct_femm_status_ok": bool(direct_fe["status"] == "PASSED"),
        "direct_via_currents_agree_ok": bool(direct_checks["via_currents_agree_ok"]),
        "direct_sheet_loss_agree_ok": bool(direct_checks["p_sheet_agree_ok"]),
        "direct_vin_agree_ok": bool(direct_checks["v_in_agree_ok"]),
        "reference_metric_wrapper_matches_ok": bool(
            bool(reference_metric_consistency)
            and all(v["rel_diff"] < 1e-9 for v in reference_metric_consistency.values())
        ),
        "fixed_from_G_matches_reference_ok": bool(
            reference_vs_g.get("available")
            and reference_vs_g["max_via_current_diff_rel_i_total"] < 1e-2
            and reference_vs_g["p_sheet_rel_diff"] < 1e-2
            and reference_vs_g["sharing_factor_abs_diff"] < 1e-3
        ),
        "physics_coupling_reduces_sharing_ok": bool(
            coupled_net["sharing_factor"] <= fixed_net["sharing_factor"] * (1.0 + 1e-9)
        ),
        "physics_total_resistance_bound_ok": bool(
            coupled_m["r_total_eff_ohm"] <= old_m["r_total_eff_ohm"] * (1.0 + 1e-9)
        ),
        "physics_sheet_loss_increases_ok": bool(
            coupled_net["p_sheet_w"] >= fixed_net["p_sheet_w"] * (1.0 - 1e-9)
        ),
    }
    failed = [k for k, v in checks.items() if not v]
    layout_verified = not failed

    per_via = []
    for k, (row_i, col_i, x_mm, y_mm) in enumerate(
        [(h["row"], h["col"], h["x_mm"], h["y_mm"]) for h in coupon.layout_mm()["holes"]]
    ):
        per_via.append(
            {
                "hole_index": k,
                "row": row_i,
                "col": col_i,
                "x_mm": x_mm,
                "y_mm": y_mm,
                "i_old_a": float(old_m["via_currents_a"][k]),
                "i_fixed0v_from_G_a": float(fixed_net["via_currents_a"][k]),
                "i_coupled_a": float(i_coupled[k]),
                "v_electrode_coupled_v": float(coupled_net["via_electrode_potentials_v"][k]),
                "i_direct_a": float(i_direct[k]),
                "v_prescribed_direct_v": float(direct_fe["prescribed_via_potentials_v"][k]),
            }
        )

    delta = _compare_models(old_m, coupled_m)
    return {
        "label": label,
        "coupon_id": coupon.coupon_id,
        "status": "VERIFIED" if layout_verified else "FAILED",
        "verified": layout_verified,
        "failed_checks": failed,
        "tier": "L2_FEMM_2D",
        "coupon": asdict(coupon),
        "design": {
            "coupon_id": coupon.coupon_id,
            "n_rows": coupon.n_rows,
            "n_cols": coupon.n_cols,
            "n_vias": n_vias,
            "pattern": coupon.pattern,
            "n_rows_convention": "n_rows maps to y, n_cols maps to x (same as experiments/layout_optimization.py)",
            "pitch_x_mm": coupon.pitch_x_m * 1e3,
            "pitch_y_mm": coupon.pitch_y_m * 1e3,
            "finished_diameter_mm": coupon.finished_diameter_m * 1e3,
            "plating_um": coupon.plating_thickness_m * 1e6,
            "barrel_length_mm": coupon.barrel_length_m * 1e3,
            "inlet_length_mm": coupon.inlet_length_m * 1e3,
            "pad_width_mm": coupon.pad_width_m * 1e3,
            "edge_margin_mm": coupon.edge_margin_m * 1e3,
            "copper_thickness_um": coupon.copper_thickness_m * 1e6,
            "temp_c": coupon.temp_c,
            "total_current_a": coupon.total_current_a,
            "mesh_size_mm": coupon.mesh_size_m * 1e3,
            "arc_max_deg": coupon.arc_max_deg,
        },
        "geometry": coupon.layout_mm(),
        "barrel_resistance": {
            "formula": "R_b = rho(T) * L_barrel / (pi * t * (d_finished + t))",
            "rho_effective_ohm_m": coupon.effective_resistivity(),
            "temp_c": coupon.temp_c,
            "single_via_r_dc_ohm": r_b,
            "via_barrel_area_m2": float(ana["via_barrel_area_m2"]),
            "consistent_with_analytical": bool(r_b_consistent),
        },
        "fixed_zero_volt_reference": reference,
        "fixed_zero_volt_from_G": {
            "network": fixed_net,
            "coupon_metrics": fixed_m,
        },
        "extraction": extraction,
        "coupled_model": {
            "network": coupled_net,
            "coupon_metrics": coupled_m,
            "via_currents_a": coupled_net["via_currents_a"],
            "via_electrode_potentials_v": coupled_net["via_electrode_potentials_v"],
        },
        "direct_femm_verification": {
            "femm": direct_fe,
            "agreement": agreement,
            "checks": direct_checks,
        },
        "old_fixed0v_view": old_m,
        "reference_metric_consistency": reference_metric_consistency,
        "fixed_from_G_vs_reference": reference_vs_g,
        "comparison": {
            "old_fixed0v": old_m,
            "fixed0v_from_G": fixed_m,
            "coupled": coupled_m,
            "delta": delta,
            "per_via": per_via,
            "delta_definition": "coupled - old fixed-0 V reference; relative_change = delta / old",
        },
        "timings_s": timings,
        "checks": checks,
    }


def _n20_findings(layouts: list[dict[str, Any]]) -> str:
    ok = [lay for lay in layouts if lay.get("comparison")]
    if not ok:
        return "No completed layout results."
    parts: list[str] = []
    for lay in ok:
        old_m = lay["comparison"]["old_fixed0v"]
        new_m = lay["comparison"]["coupled"]
        d = lay["comparison"]["delta"]
        ag = lay["direct_femm_verification"]["agreement"]
        parts.append(
            f"- **{lay['label']}** (`{lay['coupon_id']}`): sharing_factor {old_m['sharing_factor']:.4f} -> "
            f"{new_m['sharing_factor']:.4f} ({d['sharing_factor']['relative_change']*100:+.2f}%); "
            f"K_geom,total {old_m['geometry_factor_total']:.4f} -> {new_m['geometry_factor_total']:.4f} "
            f"({d['geometry_factor_total']['relative_change']*100:+.2f}%); "
            f"K_geom,sheet {old_m['geometry_factor_sheet']:.4f} -> {new_m['geometry_factor_sheet']:.4f} "
            f"({d['geometry_factor_sheet']['relative_change']*100:+.2f}%); "
            f"R_total {old_m['r_total_eff_ohm']*1e3:.5f} -> {new_m['r_total_eff_ohm']*1e3:.5f} mOhm; "
            f"P_sheet {old_m['p_sheet_w']*1e3:.4f} -> {new_m['p_sheet_w']*1e3:.4f} mW; "
            f"P_barrel {old_m['p_barrel_w']*1e3:.4f} -> {new_m['p_barrel_w']*1e3:.4f} mW; "
            f"I_max/I_mean {old_m['via_current_max_over_mean']:.3f} -> {new_m['via_current_max_over_mean']:.3f}; "
            f"I_min/I_mean {old_m['via_current_min_over_mean']:.4f} -> {new_m['via_current_min_over_mean']:.4f}. "
            f"Direct FEMM check differs by {ag['max_via_current_diff_rel_i_total']:.2e}*I_total in via current "
            f"and {ag['p_sheet_rel_diff']:.2e} in sheet loss."
        )
    by_label = {lay["label"]: lay["comparison"] for lay in ok}
    if "best_fixed0v" in by_label and "worst_fixed0v" in by_label:
        ob = by_label["best_fixed0v"]["old_fixed0v"]
        ow = by_label["worst_fixed0v"]["old_fixed0v"]
        nb = by_label["best_fixed0v"]["coupled"]
        nw = by_label["worst_fixed0v"]["coupled"]
        old_gap = ow["geometry_factor_total"] - ob["geometry_factor_total"]
        new_gap = nw["geometry_factor_total"] - nb["geometry_factor_total"]
        parts.append(
            f"- Layout gap (worst - best) in K_geom,total: old fixed-0 V {old_gap:.4f} "
            f"({ow['geometry_factor_total']:.4f} vs {ob['geometry_factor_total']:.4f}) vs coupled {new_gap:.4f} "
            f"({nw['geometry_factor_total']:.4f} vs {nb['geometry_factor_total']:.4f}). "
            f"Ranking by K_geom,total is best=`r5c4-rect-p1.0`, worst=`r4c5-staggered-p1.4` under both models: "
            f"{'YES' if (nb['geometry_factor_total'] < nw['geometry_factor_total']) else 'NO'}."
        )
        old_share_gap = ow["sharing_factor"] - ob["sharing_factor"]
        new_share_gap = nw["sharing_factor"] - nb["sharing_factor"]
        parts.append(
            f"- Sharing gap (worst - best): old {old_share_gap:.4f} vs coupled {new_share_gap:.4f}. "
            "With fixed 0 V, current crowds into the vias nearest the inlet and the barrel drop is ignored; "
            "coupling the constant barrel resistance v_k = R_b I_k equalizes the electrode potentials and strongly "
            "reduces the unphysical current spread, lowering total effective resistance and K_geom,total while "
            "raising sheet spreading loss and lowering barrel loss."
        )
    return "\n".join(parts)


def _render_n20_markdown(res: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# FEMM coupled via-barrel-resistance probe — BENCHMARK-001 N=20 (best vs worst fixed-0 V layout)")
    lines.append("")
    lines.append(f"- Status: **{res['status']}** (tier `{res['tier']}`; DC 2-D research model only; NOT_RELEASED)")
    lines.append(f"- Generated (UTC): {res['timestamp_utc']}")
    lines.append(f"- Total wall time: {res['timings_s']['total_s']:.2f} s")
    lines.append(
        "- Method: extract the 21x21 sheet conductance matrix per layout with N+1 = 21 FEMM voltage-excitation solves "
        "(port 0 = inlet, ports 1..20 = via electrodes; same mesh reused), connect each via through constant "
        "R_b = 1.080647 mOhm to the 0 V return and solve (I_N + G_vv diag(R_b)) I = -G_vi V_in exactly; "
        "1 extra direct FEMM verification solve per layout with via electrodes held at the coupled potentials. "
        "The existing layout_n20 fixed-0 V artifacts are loaded read-only as the old-model reference."
    )
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    ok = [lay for lay in res["layouts"] if lay.get("comparison")]
    if len(ok) >= 1:
        lines.append("| layout | metric | old fixed-0 V | coupled barrel-R | change |")
        lines.append("|---|---|---:|---:|---:|")
        for lay in ok:
            o = lay["comparison"]["old_fixed0v"]
            n = lay["comparison"]["coupled"]
            d = lay["comparison"]["delta"]
            cid = lay["coupon_id"]
            lines.append(f"| {cid} | sharing factor (-) | {o['sharing_factor']:.4f} | {n['sharing_factor']:.4f} | {d['sharing_factor']['relative_change']*100:+.2f}% |")
            lines.append(f"| {cid} | K_geom,total (-) | {o['geometry_factor_total']:.4f} | {n['geometry_factor_total']:.4f} | {d['geometry_factor_total']['relative_change']*100:+.2f}% |")
            lines.append(f"| {cid} | K_geom,sheet (-) | {o['geometry_factor_sheet']:.4f} | {n['geometry_factor_sheet']:.4f} | {d['geometry_factor_sheet']['relative_change']*100:+.2f}% |")
            lines.append(f"| {cid} | R_total_eff (mOhm) | {o['r_total_eff_ohm']*1e3:.5f} | {n['r_total_eff_ohm']*1e3:.5f} | {d['r_total_eff_ohm']['relative_change']*100:+.2f}% |")
            lines.append(f"| {cid} | R_sheet_eff (mOhm) | {o['r_sheet_eff_ohm']*1e3:.5f} | {n['r_sheet_eff_ohm']*1e3:.5f} | {d['r_sheet_eff_ohm']['relative_change']*100:+.2f}% |")
            lines.append(f"| {cid} | R_barrel_eff (mOhm) | {o['r_barrel_eff_ohm']*1e3:.5f} | {n['r_barrel_eff_ohm']*1e3:.5f} | {d['r_barrel_eff_ohm']['relative_change']*100:+.2f}% |")
            lines.append(f"| {cid} | P_sheet (mW) | {o['p_sheet_w']*1e3:.4f} | {n['p_sheet_w']*1e3:.4f} | {d['p_sheet_w']['relative_change']*100:+.2f}% |")
            lines.append(f"| {cid} | P_barrel (mW) | {o['p_barrel_w']*1e3:.4f} | {n['p_barrel_w']*1e3:.4f} | {d['p_barrel_w']['relative_change']*100:+.2f}% |")
            lines.append(f"| {cid} | P_total (mW) | {o['p_total_w']*1e3:.4f} | {n['p_total_w']*1e3:.4f} | {d['p_total_w']['relative_change']*100:+.2f}% |")
            lines.append(f"| {cid} | I_max/I_mean (-) | {o['via_current_max_over_mean']:.3f} | {n['via_current_max_over_mean']:.3f} | {d['via_current_max_over_mean']['relative_change']*100:+.2f}% |")
            lines.append(f"| {cid} | I_min/I_mean (-) | {o['via_current_min_over_mean']:.4f} | {n['via_current_min_over_mean']:.4f} | {d['via_current_min_over_mean']['relative_change']*100:+.2f}% |")
    lines.append("")
    lines.append("## Findings")
    lines.append("")
    lines.append(res["findings_markdown"])
    lines.append("")
    for lay in res["layouts"]:
        lines.append(f"## {lay['label']} — `{lay['coupon_id']}`")
        lines.append("")
        if lay.get("status") != "VERIFIED":
            lines.append(f"- Status: **{lay.get('status')}**; error: {lay.get('error', 'n/a')}; failed checks: {lay.get('failed_checks')}")
            lines.append("")
            continue
        ex = lay["extraction"]
        ec = ex["checks"]
        cm = lay["coupled_model"]["network"]["checks"]
        ag = lay["direct_femm_verification"]["agreement"]
        tm = lay["timings_s"]
        lines.append(f"- Design: {lay['design']['n_rows']} rows (y) x {lay['design']['n_cols']} cols (x), {lay['design']['pattern']}, "
                     f"pitch {lay['design']['pitch_x_mm']:.2f} x {lay['design']['pitch_y_mm']:.2f} mm, pad_width {lay['design']['pad_width_mm']:.2f} mm, "
                     f"d={lay['design']['finished_diameter_mm']:.2f} mm, plating={lay['design']['plating_um']:.1f} um, "
                     f"L_barrel={lay['design']['barrel_length_mm']:.2f} mm, t_cu={lay['design']['copper_thickness_um']:.1f} um")
        lines.append(f"- Extraction: {ex['n_solves']} solves in {tm['extraction_s']:.2f} s "
                     f"(per solve {min(ex['per_solve_elapsed_s']):.2f}–{max(ex['per_solve_elapsed_s']):.2f} s); mesh "
                     f"{ex['mesh']['reported_nodes']} nodes / {ex['mesh']['reported_elements']} elements, identical across all ports: "
                     f"{ex['mesh']['same_counts_all_ports']}; matches layout_n20 reference mesh: {lay['checks']['extraction_mesh_matches_reference']}")
        lines.append(f"- Conductance matrix: reciprocity {ec['reciprocity_rel']:.2e}; row-sum residual {ec['row_sum_sym_rel']:.2e}; "
                     f"min eigenvalue {ec['min_eigenvalue_full_s']:.3e} S (rel {ec['min_eigenvalue_full_rel']:.2e}); "
                     f"min eigenvalue G_vv {ec['min_eigenvalue_vv_s']:.3f} S; block-vs-port power {ec['max_block_vs_driven_power_rel']:.2e}")
        lines.append(f"- Coupled network: KCL residual {cm['kcl_residual_rel']:.2e}; energy balance {cm['energy_balance_residual_rel']:.2e}; "
                     f"barrel law {cm['barrel_law_residual_rel']:.2e}; non-negativity {cm['non_negativity_ok']}; "
                     f"condition(B) {cm['condition_number_B']:.2f}")
        lines.append(f"- Direct FEMM verification: via-current diff {ag['max_via_current_diff_rel_i_total']:.2e}*I_total; "
                     f"sheet loss diff {ag['p_sheet_rel_diff']:.2e}; V_in diff {ag['v_in_rel_diff']:.2e}; "
                     f"direct solve {tm['direct_femm_s']:.2f} s")
        lines.append(f"- Reference agreement: fixed-0 V from G vs layout_n20 artifact max current diff "
                     f"{lay['fixed_from_G_vs_reference'].get('max_via_current_diff_rel_i_total', float('nan')):.2e}*I_total, "
                     f"p_sheet diff {lay['fixed_from_G_vs_reference'].get('p_sheet_rel_diff', float('nan')):.2e}")
        lines.append(f"- Failed checks: {lay['failed_checks'] if lay['failed_checks'] else 'none'}")
        lines.append("")
        lines.append("| k | row | col | x (mm) | y (mm) | I_old (A) | I_fixed0V_from_G (A) | I_coupled (A) | v_electrode (mV) | I_direct FEMM (A) |")
        lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for item in lay["comparison"]["per_via"]:
            lines.append(
                f"| {item['hole_index']} | {item['row']} | {item['col']} | {item['x_mm']:.2f} | {item['y_mm']:.2f} | "
                f"{item['i_old_a']:.6f} | {item['i_fixed0v_from_G_a']:.6f} | {item['i_coupled_a']:.6f} | "
                f"{item['v_electrode_coupled_v']*1e3:.4f} | {item['i_direct_a']:.6f} |"
            )
        lines.append("")
    lines.append("## Checks summary")
    lines.append("")
    for key, val in res["checks"].items():
        lines.append(f"- `{key}`: {val}")
    lines.append("")
    lines.append("## Limitations and integration notes")
    lines.append("")
    for item in res["limitations"]:
        lines.append(f"- {item}")
    for item in res["integration_notes"]:
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


def run_n20_coupled_probe(
    out_path: str | Path = REPO_ROOT / "artifacts" / "data_factory" / "femm_coupled_probe" / "n20_coupled_probe.json",
    *,
    coupon_ids: Sequence[str] | None = None,
    layout_n20_root: str | Path = REPO_ROOT / "artifacts" / "data_factory" / "femm_layout_n20",
    raw_root: str | Path | None = None,
    write_raw_artifacts: bool = True,
    write_markdown: bool = True,
) -> dict[str, Any]:
    """Run the bounded two-layout N=20 coupled probe with checkpointing.

    Writes ``out_path`` after each completed layout (status ``PARTIAL`` until the
    final summary is attached) so a timeout/kill still leaves completed results.
    """
    from planarmag.core.io import write_json, write_text

    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    raw_base = Path(raw_root) if raw_root is not None else out_file.parent / "n20_raw"
    requested = list(coupon_ids) if coupon_ids is not None else [s["coupon_id"] for s in N20_LAYOUT_SPECS]
    spec_by_id = {s["coupon_id"]: s for s in N20_LAYOUT_SPECS}
    for cid in requested:
        if cid not in spec_by_id:
            raise ValueError(f"unknown N=20 probe coupon_id {cid!r}; expected one of {list(spec_by_id)}")

    t_start = time.perf_counter()
    result: dict[str, Any] = {
        "schema": "femm_n20_coupled_probe_v1",
        "status": "PARTIAL",
        "verified": False,
        "complete": False,
        "tier": "L2_FEMM_2D",
        "scope": (
            "BENCHMARK-001 N=20 coupled via-barrel-resistance prototype on two representative layouts "
            "(best and worst fixed-0 V); DC 0 Hz 2-D planar FEMM current-flow; teaching coupon; NOT_RELEASED; "
            "no AC/3D/thermal claim"
        ),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "method": {
            "name": "multi-port sheet conductance extraction + series barrel-resistance coupling",
            "extraction_solves_per_layout": "N+1 = 21 (port 0 = inlet, ports 1..20 = via electrodes)",
            "linear_system": "(I_N + G_vv diag(R_b)) I = -G_vi V_in ; I_total = G_ii V_in + G_iv diag(R_b) I",
            "sign_convention": "G maps port voltages to currents injected into the sheet; I_k = -J_via,k leaves the sheet into barrel k; v_k = R_b I_k; common return 0 V",
            "direct_check": "one extra FEMM solve per layout with inlet prescribed 1 A and each via electrode held at the coupled potential v_k",
            "fixed0v_reference": "existing artifacts/data_factory/femm_layout_n20/<coupon_id>/<coupon_id>.json loaded read-only",
            "femm_lock_path": str(FEMM_LOCK_PATH),
            "femm_lock_owner": "adapter.FemmSession.__enter__/__exit__ (built-in cross-process lock; one session for both layouts)",
        },
        "common_parameters": {
            **N20_COMMON_PARAMETERS,
            "n_vias": 20,
            "benchmark": "BENCHMARK-001",
            "layout_scan_convention": "n_rows maps to y, n_cols maps to x; pitch_x/pitch_y in mm",
        },
        "port_order": _port_names(20),
        "layouts": [],
        "comparison_summary": {},
        "timings_s": {},
        "checks": {},
        "findings_markdown": "",
        "limitations": [
            "DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss.",
            "2-D planar sheet only: no 3-D barrel geometry, pad/antipad capacitance, dielectric loss, magnetic/core effects.",
            "Barrel resistance is a lumped constant R_b(T) per via (d_finished=0.30 mm, plating 25 um, L=1.60 mm, rho(20 degC)); no barrel current crowding and no thermal feedback/temperature rise.",
            "The 2-D sheet still models each via hole as an insulating circle with an equipotential wall boundary; G is exact for the extracted FEMM discretisation, not for continuum physics beyond it.",
            "Mesh-size / arc-segment convergence of the coupled K_geom,total was not re-run for N=20 in this bounded experiment; the mesh matches the existing layout_n20 fixed-0 V solve (0.15 mm block mesh, 12 deg arc segments).",
            "Layout_scan samples are engineering studies only and must not enter model training/evaluation splits (LAYOUT_SCAN).",
            "Teaching geometry; NOT_RELEASED, not fabrication-ready, not insulation or thermal qualified.",
        ],
        "integration_notes": [
            "Keep adapter.solve_via_coupon as the default; coupled model is opt-in (via_coupling='barrel_network').",
            "Extraction costs N+1 = 21 FEMM solves per layout with the same mesh reused (document built once, conductor voltages switched); cache G per geometry/mesh if reused.",
            "Record G, R_b(T), mesh counts, checks and reference artifact hashes in the run artifact/schema when promoting beyond prototype.",
            "The best/worst ranking by K_geom,total is preserved here, but the fixed-0 V model materially overstates current crowding and total K_geom; do not use fixed-0 V barrel-loss corrections as final DC values without coupled verification.",
        ],
        "artifacts": {
            "probe_json": str(out_file),
            "probe_markdown": str(out_file.with_suffix(".md")) if write_markdown else None,
            "raw_root": str(raw_base) if write_raw_artifacts else None,
        },
    }
    write_json(out_file, result)

    expected_total = len(requested)
    with FemmSession() as session:
        for cid in requested:
            spec = spec_by_id[cid]
            coupon = build_n20_probe_coupon(cid)
            try:
                layout_res = run_n20_layout_probe(
                    coupon,
                    label=spec["label"],
                    session=session,
                    layout_n20_root=layout_n20_root,
                    raw_artifact_dir=(raw_base / cid) if write_raw_artifacts else None,
                    write_raw_artifacts=write_raw_artifacts,
                )
            except Exception as exc:  # record failed layout and keep completed data
                layout_res = {
                    "label": spec["label"],
                    "coupon_id": cid,
                    "status": "FAILED",
                    "verified": False,
                    "error": repr(exc),
                    "failed_checks": ["exception"],
                }
            result["layouts"].append(layout_res)
            result["timings_s"]["total_s"] = time.perf_counter() - t_start
            result["status"] = "PARTIAL"
            write_json(out_file, result)  # checkpoint after each layout

    # aggregate
    completed = [lay for lay in result["layouts"] if lay.get("comparison")]
    summary: dict[str, Any] = {}
    for lay in completed:
        o = lay["comparison"]["old_fixed0v"]
        n = lay["comparison"]["coupled"]
        summary[lay["label"]] = {
            "coupon_id": lay["coupon_id"],
            "status": lay["status"],
            "old_fixed0v": {k: o[k] for k in (
                "sharing_factor", "geometry_factor_total", "geometry_factor_sheet", "r_sheet_eff_ohm",
                "r_barrel_eff_ohm", "r_total_eff_ohm", "p_sheet_w", "p_barrel_w", "p_total_w",
                "via_current_max_over_mean", "via_current_min_over_mean", "via_current_max_a",
                "via_current_min_a", "v_in_v", "via_currents_a",
            )},
            "coupled": {k: n[k] for k in (
                "sharing_factor", "geometry_factor_total", "geometry_factor_sheet", "r_sheet_eff_ohm",
                "r_barrel_eff_ohm", "r_total_eff_ohm", "p_sheet_w", "p_barrel_w", "p_total_w",
                "via_current_max_over_mean", "via_current_min_over_mean", "via_current_max_a",
                "via_current_min_a",
            )},
            "delta": lay["comparison"]["delta"],
            "coupled_v_in_v": lay["coupled_model"]["network"]["v_in_v"],
            "coupled_via_currents_a": lay["coupled_model"]["via_currents_a"],
            "coupled_via_electrode_potentials_v": lay["coupled_model"]["via_electrode_potentials_v"],
            "direct_femm_agreement": lay["direct_femm_verification"]["agreement"],
        }
    result["comparison_summary"] = summary
    if len(summary) == 2:
        labels = list(summary)
        result["comparison_summary"]["ranking"] = {
            "by_old_fixed0v_K_geom_total": sorted(labels, key=lambda l: summary[l]["old_fixed0v"]["geometry_factor_total"]),
            "by_coupled_K_geom_total": sorted(labels, key=lambda l: summary[l]["coupled"]["geometry_factor_total"]),
            "by_old_fixed0v_sharing_factor": sorted(labels, key=lambda l: summary[l]["old_fixed0v"]["sharing_factor"]),
            "by_coupled_sharing_factor": sorted(labels, key=lambda l: summary[l]["coupled"]["sharing_factor"]),
        }
    result["findings_markdown"] = _n20_findings(result["layouts"])
    result["timings_s"]["total_s"] = time.perf_counter() - t_start

    checks: dict[str, bool] = {
        "all_requested_layouts_completed": bool(len(result["layouts"]) == expected_total),
        "all_layouts_verified": bool(
            len(result["layouts"]) == expected_total
            and all(lay.get("status") == "VERIFIED" for lay in result["layouts"])
        ),
    }
    if completed:
        checks["ranking_preserved_best_below_worst"] = bool(
            len(summary) != 2
            or (
                summary["best_fixed0v"]["coupled"]["geometry_factor_total"]
                < summary["worst_fixed0v"]["coupled"]["geometry_factor_total"]
                and summary["best_fixed0v"]["old_fixed0v"]["geometry_factor_total"]
                < summary["worst_fixed0v"]["old_fixed0v"]["geometry_factor_total"]
            )
        )
    result["checks"] = checks
    if checks["all_layouts_verified"] and all(checks.values()):
        result["status"] = "VERIFIED"
        result["verified"] = True
    elif any(lay.get("status") == "VERIFIED" for lay in result["layouts"]):
        result["status"] = "PARTIAL"
        result["verified"] = False
    else:
        result["status"] = "FAILED"
        result["verified"] = False
    result["complete"] = bool(len(result["layouts"]) == expected_total)

    write_json(out_file, result)
    if write_markdown:
        md_path = out_file.with_suffix(".md")
        write_text(md_path, _render_n20_markdown(result))
        result["artifacts"]["probe_markdown"] = str(md_path)
        result["artifacts"]["probe_markdown_written"] = True
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Coupled via-barrel-resistance FEMM probe (DC 2-D prototype)")
    parser.add_argument("--n20", action="store_true", help="run the BENCHMARK-001 N=20 two-layout probe instead of the 3x3 probe")
    parser.add_argument(
        "--out",
        default=None,
        help="output artifact path: directory for 3x3 probe (default artifacts/data_factory/femm_coupled_probe); JSON file for --n20",
    )
    parser.add_argument("--no-artifacts", action="store_true", help="skip raw FEMM file copies")
    args = parser.parse_args(argv)
    if args.n20:
        out_file = Path(args.out) if args.out else REPO_ROOT / "artifacts" / "data_factory" / "femm_coupled_probe" / "n20_coupled_probe.json"
        res = run_n20_coupled_probe(out_file, write_raw_artifacts=not args.no_artifacts)
        print(f"status={res['status']} verified={res['verified']} complete={res['complete']} total_s={res['timings_s']['total_s']:.2f}")
        print(f"probe_json={res['artifacts']['probe_json']}")
        print(f"probe_markdown={res['artifacts']['probe_markdown']}")
        for lay in res["layouts"]:
            if lay.get("comparison"):
                o = lay["comparison"]["old_fixed0v"]
                c = lay["comparison"]["coupled"]
                print(
                    "{} ({}) old: sharing={:.4f} K_geom={:.4f} R_total={:.6f} mOhm | coupled: sharing={:.4f} K_geom={:.4f} R_total={:.6f} mOhm | failed={}".format(
                        lay["label"],
                        lay["coupon_id"],
                        o["sharing_factor"],
                        o["geometry_factor_total"],
                        o["r_total_eff_ohm"] * 1e3,
                        c["sharing_factor"],
                        c["geometry_factor_total"],
                        c["r_total_eff_ohm"] * 1e3,
                        lay.get("failed_checks") or "none",
                    )
                )
            else:
                print("{} ({}) FAILED: {}".format(lay.get("label"), lay.get("coupon_id"), lay.get("error")))
        print("aggregate checks:", res["checks"])
        return 0 if res["verified"] else (2 if res["status"] == "PARTIAL" else 1)

    out_dir = args.out if args.out else "artifacts/data_factory/femm_coupled_probe"
    res = run_coupled_probe(
        _default_probe_coupon(),
        out_dir,
        write_artifacts=not args.no_artifacts,
    )
    print(f"status={res['status']} verified={res['verified']}")
    print(f"probe_json={res['artifacts']['probe_json']}")
    print(f"probe_markdown={res['artifacts']['probe_markdown']}")
    om = res["comparison"]["old_fixed0v"]
    cm = res["comparison"]["coupled"]
    print(
        "old fixed-0V: sharing={:.4f} K_geom={:.4f} R_total={:.6f} mOhm".format(
            om["sharing_factor"], om["geometry_factor_total"], om["r_total_eff_ohm"] * 1e3
        )
    )
    print(
        "coupled     : sharing={:.4f} K_geom={:.4f} R_total={:.6f} mOhm".format(
            cm["sharing_factor"], cm["geometry_factor_total"], cm["r_total_eff_ohm"] * 1e3
        )
    )
    print("failed checks:", [k for k, v in res["checks"].items() if not v])
    return 0 if res["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
