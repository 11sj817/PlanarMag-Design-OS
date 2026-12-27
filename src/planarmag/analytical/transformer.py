"""Deterministic transformer L0 relations (SI units)."""

from __future__ import annotations

import math


def _positive(name: str, value: float) -> None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not (value > 0.0 and math.isfinite(float(value))):
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")


def _nonnegative(name: str, value: float) -> None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not (value >= 0.0 and math.isfinite(float(value))):
        raise ValueError(f"{name} must be a finite number >= 0, got {value!r}")


def _positive_int(name: str, value: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{name} must be a positive integer, got {value!r}")


def turns_ratio(n_primary: int, n_secondary: int) -> float:
    _positive_int("n_primary", n_primary)
    _positive_int("n_secondary", n_secondary)
    return n_primary / n_secondary


def flux_density_sine_rms(v_rms_v: float, frequency_hz: float, turns: int, ae_m2: float) -> float:
    """Peak flux density for sinusoidal voltage: Bpk = Vrms / (4.44288 f N Ae).

    The factor 4.44 printed in many textbooks is a rounded version of sqrt(2)*pi
    = 4.442882938...; using the exact factor here keeps deterministic results
    consistent with Faraday's law.
    """
    _nonnegative("v_rms_v", v_rms_v)
    _positive("frequency_hz", frequency_hz)
    _positive_int("turns", turns)
    _positive("ae_m2", ae_m2)
    return v_rms_v / (math.sqrt(2.0) * math.pi * frequency_hz * turns * ae_m2)


def flux_density_square_rms(v_rms_v: float, frequency_hz: float, turns: int, ae_m2: float) -> float:
    """Peak flux density for symmetric square voltage: Bpk = Vrms / (4 f N Ae)."""
    _nonnegative("v_rms_v", v_rms_v)
    _positive("frequency_hz", frequency_hz)
    _positive_int("turns", turns)
    _positive("ae_m2", ae_m2)
    return v_rms_v / (4.0 * frequency_hz * turns * ae_m2)


def magnetizing_inductance(inductance_factor_h_per_turn2: float, turns: int) -> float:
    """L = AL * N^2 for a gapped core in its linear region."""
    _positive("inductance_factor_h_per_turn2", inductance_factor_h_per_turn2)
    _positive_int("turns", turns)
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
    This is a curve-fit estimate and must be validated against manufacturer data;
    only positive, finite coefficients/inputs are accepted.
    """
    _positive("volume_m3", volume_m3)
    _positive("k", k)
    _positive("frequency_hz", frequency_hz)
    _positive("b_peak_t", b_peak_t)
    _positive("alpha", alpha)
    _positive("beta", beta)
    return k * (frequency_hz**alpha) * (b_peak_t**beta) * volume_m3


def llc_resonant_frequency_hz(lr_h: float, cr_f: float) -> float:
    _positive("lr_h", lr_h)
    _positive("cr_f", cr_f)
    return 1.0 / (2.0 * math.pi * math.sqrt(lr_h * cr_f))
