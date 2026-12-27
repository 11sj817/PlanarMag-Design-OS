"""Unit helpers. Internal calculations use SI; reports may use engineering units."""

from __future__ import annotations


def mm(value_mm: float) -> float:
    return value_mm * 1e-3


def um(value_um: float) -> float:
    return value_um * 1e-6


def mm2(value_mm2: float) -> float:
    return value_mm2 * 1e-6


def m_to_mm(value_m: float) -> float:
    return value_m * 1e3


def m_to_um(value_m: float) -> float:
    return value_m * 1e6


def m2_to_mm2(value_m2: float) -> float:
    return value_m2 * 1e6


def m2_to_um2(value_m2: float) -> float:
    return value_m2 * 1e12


def ohm_to_mohm(value_ohm: float) -> float:
    return value_ohm * 1e3


def h_to_nh(value_h: float) -> float:
    return value_h * 1e9


def hz_to_khz(value_hz: float) -> float:
    return value_hz * 1e-3


def c_to_k(value_c: float) -> float:
    return value_c + 273.15
