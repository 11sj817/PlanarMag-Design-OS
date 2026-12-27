"""Deterministic transformer L0 relations (SI units)."""

from __future__ import annotations

import math


def turns_ratio(n_primary: int, n_secondary: int) -> float:
    if n_primary < 1 or n_secondary < 1:
        raise ValueError("turns must be positive integers")
    return n_primary / n_secondary


def flux_density_sine_rms(v_rms_v: float, frequency_hz: float, turns: int, ae_m2: float) -> float:
    """Peak flux density for sinusoidal voltage: Bpk = Vrms / (4.44 f N Ae)."""
    if frequency_hz <= 0 or turns < 1 or ae_m2 <= 0:
        raise ValueError("frequency_hz, ae_m2 must be > 0 and turns >= 1")
    return v_rms_v / (4.44 * frequency_hz * turns * ae_m2)


def flux_density_square_rms(v_rms_v: float, frequency_hz: float, turns: int, ae_m2: float) -> float:
    """Peak flux density for symmetric square voltage: Bpk = Vrms / (4 f N Ae)."""
    if frequency_hz <= 0 or turns < 1 or ae_m2 <= 0:
        raise ValueError("frequency_hz, ae_m2 must be > 0 and turns >= 1")
    return v_rms_v / (4.0 * frequency_hz * turns * ae_m2)


def magnetizing_inductance(inductance_factor_h_per_turn2: float, turns: int) -> float:
    """L = AL * N^2 for a gapped core in its linear region."""
    if inductance_factor_h_per_turn2 <= 0 or turns < 1:
        raise ValueError("inductance factor and turns must be positive")
    return inductance_factor_h_per_turn2 * turns**2


def core_loss_steinmetz(
    volume_m3: float,
    k: float,
    frequency_hz: float,
    b_peak_t: float,
    alpha: float,
    beta: float,
) -> float:
    """Volumetric Steinmetz estimate P = k * f^alpha * Bpk^beta * Ve.

    ``k`` must be consistent with f in Hz, B in T and volumetric loss in W/m^3.
    This is a curve-fit estimate and must be validated against manufacturer data.
    """
    if volume_m3 <= 0 or k <= 0 or frequency_hz <= 0 or b_peak_t <= 0:
        raise ValueError("volume, k, frequency and Bpk must be positive")
    return k * (frequency_hz**alpha) * (b_peak_t**beta) * volume_m3


def llc_resonant_frequency_hz(lr_h: float, cr_f: float) -> float:
    if lr_h <= 0 or cr_f <= 0:
        raise ValueError("Lr and Cr must be positive")
    return 1.0 / (2.0 * math.pi * math.sqrt(lr_h * cr_f))
