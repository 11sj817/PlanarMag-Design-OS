"""LLC resonant tank L0 First Harmonic Approximation (FHA) analytical model (SI units).

Scope and honesty rules
-----------------------
* This is a deterministic **ideal FHA** calculation: it replaces the square-wave
  bridge voltage and the rectifier input by their fundamental components only and
  assumes sinusoidal tank currents in steady state.  It is a theory-level (L0)
  screening/trend tool, **not** a PLECS waveform reproduction, not a converged
  time-domain simulation, not an efficiency/loss model and never a design release
  (hardware remains NOT_RELEASED).
* No experimental, simulation or solver result is produced or stored here.  Every
  output follows from the closed-form formulas below and caller-supplied inputs.

Topology and conventions
------------------------
Primary bridge: ``"full_bridge"`` (default) applies +/-Vin; ``"half_bridge"``
applies +/-Vin/2 (split-capacitor half bridge).  Secondary rectifier:
``"full_bridge"`` (default) or ``"center_tapped"`` (full-wave, two half windings).

Turns ratio ``turns_ratio = n = Np / Ns`` is primary-to-secondary:
  * full-bridge rectifier: ``Ns`` is the single secondary winding;
  * center-tapped rectifier: ``Ns`` is **one half winding** (so n = Np/Ns_half).

Formulas (all SI: H, F, ohm, V, A, W, Hz, rad)
---------------------------------------------
1.  Resonant frequency and tank normalization::

        fr = 1 / (2*pi*sqrt(Lr*Cr))                [Hz]
        fp = 1 / (2*pi*sqrt((Lr+Lm)*Cr)) = fr/sqrt(1+k)   [Hz, no-load parallel pole]
        k  = Lm / Lr                               [dimensionless]
        Zr = sqrt(Lr / Cr)                         [ohm]
        fn = fsw / fr                              [dimensionless]
        omega = 2*pi*fsw                           [rad/s]

2.  FHA AC equivalent load resistance (rectifier + output filter + R_load)::

        R_ac = (8 / pi^2) * n^2 * R_load           [ohm]

    Same expression for full-bridge and center-tapped rectifiers when n follows
    the half-winding convention above.  It comes from equating the fundamental
    secondary voltage (4*Vo/pi peak) with a sinusoidal current whose rectified
    average equals Vo/R_load (standard FHA, e.g. Erickson & Maksimovic,
    "Fundamentals of Power Electronics", resonant-converter chapter; TI SLUA633
    and Infineon half-bridge LLC design notes use the same R_ac = 8 n^2 R_L/pi^2).

3.  Quality factor defined here as::

        Q = Zr / R_ac                              [dimensionless]

    (a small Q means a light load / large R_ac relative to Zr; a heavy load gives
    a large Q).  The caller always supplies R_load > 0; R_ac and Q are derived,
    never guessed.

4.  Input fundamental voltage amplitude (peak of the square wave fundamental)::

        full bridge:  V_in1_pk = 4*Vin/pi
        half bridge:  V_in1_pk = 2*Vin/pi

5.  Complex impedances and FHA voltage gain::

        Z_series  = j*(omega*Lr - 1/(omega*Cr))
        Z_m       = j*omega*Lm
        Z_p       = Z_m || R_ac = (Z_m*R_ac) / (Z_m + R_ac)
        Z_in      = Z_series + Z_p
        H(jomega) = Z_p / (Z_series + Z_p)         [V_parallel1 / V_in1]

    ``|H|`` is the primary-referred fundamental gain.  At fsw = fr,
    Z_series = 0 and H = 1 with zero phase for every load.

6.  DC output voltage (ideal rectifier, FHA)::

        Vo = k_inv * |H| * Vin / n,   k_inv = 1 (full bridge), 1/2 (half bridge)
        normalized_dc_gain = n*Vo/Vin = k_inv*|H|
        dc_voltage_gain    = Vo/Vin   = k_inv*|H|/n

7.  Fundamental phasors (peak), with V_in1 = V_in1_pk (real reference)::

        V_p1_pk = H * V_in1_pk
        I_r_pk  = V_in1_pk / Z_in            (Lr, Cr and transformer primary)
        I_m_pk  = V_p1_pk / (j*omega*Lm)     (magnetizing branch)
        I_ac_pk = V_p1_pk / R_ac             (rectifier/load branch, primary-referred)
        I_r = I_m + I_ac (KCL)
        I_sec_rms = n * |I_ac_pk| / sqrt(2)  (total secondary current)
        I_winding_rms = I_sec_rms            (full-bridge rectifier)
        I_winding_rms = I_sec_rms / sqrt(2)  (center-tapped: each half winding)
        I_out = Vo / R_load,  P_out = Vo^2/R_load = 0.5*|I_ac_pk|^2*R_ac

8.  Operating region from the input impedance phase
    ``phi = atan2(Im(Z_in), Re(Z_in))``: inductive (Im > 0), capacitive
    (Im < 0) or resistive (|Im|/|Z_in| <= 1e-9, boundary/marginal).  Strictly
    inductive input impedance is the usual **necessary phase criterion** for
    zero-voltage switching (ZVS) of the primary switches; it is NOT a complete
    ZVS verification (dead time, Coss charge/discharge current, magnetizing
    current magnitude, gate timing and transient operation are not modeled).
    In the capacitive region ZVS is normally lost.

Limitations (not modeled)
-------------------------
Harmonics of the square-wave excitation and rectifier current, dead time,
switch output capacitances Coss, resonant-capacitor ESR, winding/switch/SR
conduction losses, diode forward drops, leakage/parasitic capacitances, core
saturation and nonlinear Lm, magnetic core loss, thermal coupling, light-load
burst/skip modes, frequency clamping, controller dynamics, startup/transients
and true time-domain ZVS.  FHA gain accuracy degrades away from resonance and
at light load; use PLECS/experiment for waveforms, losses and design release.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Iterable

__all__ = [
    "BRIDGE_TOPOLOGIES",
    "RECTIFIER_TOPOLOGIES",
    "RECTIFIER_AC_LOAD_FACTOR",
    "BRIDGE_FUNDAMENTAL_PEAK_FACTOR",
    "BRIDGE_DC_GAIN_FACTOR",
    "LLC_FHA_LIMITATIONS",
    "LlcTankParameters",
    "LlcFhaResult",
    "llc_fha_tank_parameters",
    "llc_fha_ac_load_resistance_ohm",
    "llc_fha_input_fundamental_peak_v",
    "llc_fha_gain_complex",
    "llc_fha_point",
    "llc_fha_point_dict",
    "llc_fha_sweep",
]

BRIDGE_TOPOLOGIES: tuple[str, ...] = ("full_bridge", "half_bridge")
RECTIFIER_TOPOLOGIES: tuple[str, ...] = ("full_bridge", "center_tapped")

#: R_ac = RECTIFIER_AC_LOAD_FACTOR * n^2 * R_load  (same for both rectifiers
#: when n = Np/Ns for full bridge and n = Np/Ns_half for center-tapped).
RECTIFIER_AC_LOAD_FACTOR: float = 8.0 / (math.pi**2)
#: Peak amplitude of the input square-wave fundamental divided by Vin.
BRIDGE_FUNDAMENTAL_PEAK_FACTOR: dict[str, float] = {
    "full_bridge": 4.0 / math.pi,
    "half_bridge": 2.0 / math.pi,
}
#: DC conversion factor k_inv in Vo = k_inv * |H| * Vin / n.
BRIDGE_DC_GAIN_FACTOR: dict[str, float] = {
    "full_bridge": 1.0,
    "half_bridge": 0.5,
}

_REGION_RELATIVE_TOL = 1e-9
_FLOAT_SLACK = 1e-12

LLC_FHA_LIMITATIONS: tuple[str, ...] = (
    "Ideal L0 First Harmonic Approximation only: square-wave voltages and rectifier "
    "currents are replaced by their fundamental components; harmonics are ignored.",
    "No dead time, switch output capacitance (Coss) or other parasitic capacitance, "
    "resonant-capacitor ESR, winding or switch/SR (synchronous rectifier) conduction "
    "loss, diode forward drop, leakage inductance or gate-drive timing is modeled; "
    "output power is the ideal R_load power only.",
    "No core saturation, nonlinear magnetizing inductance, core loss, thermal coupling, "
    "light-load burst/skip or other mode switching, frequency clamp, controller "
    "dynamics or startup/transient behavior is modeled.",
    "Primary-side ZVS is judged only by the sign of Im(Z_in) (inductive phase criterion); "
    "this is not a complete ZVS, loss or thermal verification.",
    "FHA gain deviates from time-domain LLC behavior away from resonance, at light load "
    "and in the capacitive region; it is not a PLECS waveform reproduction, not a "
    "converged simulation, not experimental validation and not a hardware design "
    "release (hardware remains NOT_RELEASED).",
)


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _positive_finite(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be a positive finite number, got {value!r}") from exc
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")
    return number


def _choice(name: str, value: Any, allowed: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"{name} must be one of {allowed}, got {value!r}")
    return value


def _ensure_finite(name: str, value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{name} is non-finite (overflow or invalid operating point)")
    return value


def _ensure_positive_finite(name: str, value: float) -> float:
    if not (math.isfinite(value) and value > 0.0):
        raise ValueError(
            f"{name} must be positive finite (overflow/underflow or invalid operating point), got {value!r}"
        )
    return value


def _assert_mapping_finite(value: Any, path: str) -> None:
    """Recursively reject non-finite floats in result mappings."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains a non-finite number: {value!r}")
        return
    if isinstance(value, int):
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _assert_mapping_finite(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_mapping_finite(item, f"{path}[{index}]")
        return


# ---------------------------------------------------------------------------
# Individual FHA relations
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LlcTankParameters:
    """Normalized LLC tank quantities (SI units, dimensionless ratios labeled)."""

    lr_h: float
    lm_h: float
    cr_f: float
    fr_hz: float
    fp_hz: float
    k_ratio: float
    zr_ohm: float

    def as_dict(self) -> dict[str, float]:
        payload = asdict(self)
        _assert_mapping_finite(payload, "LlcTankParameters")
        return payload


def llc_fha_tank_parameters(lr_h: float, lm_h: float, cr_f: float) -> LlcTankParameters:
    """Return fr, fp, k = Lm/Lr and Zr = sqrt(Lr/Cr) for positive SI inputs.

    Extreme magnitudes whose intermediate products overflow/underflow or whose
    derived fr/fp/k/Zr are not positive finite numbers are rejected with
    ``ValueError`` instead of leaking ``ZeroDivisionError``/``inf``/``0.0``.
    """
    lr = _positive_finite("lr_h", lr_h)
    lm = _positive_finite("lm_h", lm_h)
    cr = _positive_finite("cr_f", cr_f)
    try:
        fr = 1.0 / (2.0 * math.pi * math.sqrt(lr * cr))
        fp = 1.0 / (2.0 * math.pi * math.sqrt((lr + lm) * cr))
        k_ratio = lm / lr
        zr = math.sqrt(lr / cr)
    except (OverflowError, ZeroDivisionError, FloatingPointError) as exc:
        raise ValueError(
            "LLC tank normalization is not representable for the supplied lr_h/lm_h/cr_f "
            f"(overflow/underflow): {exc}"
        ) from exc
    return LlcTankParameters(
        lr_h=lr,
        lm_h=lm,
        cr_f=cr,
        fr_hz=_ensure_positive_finite("fr_hz", fr),
        fp_hz=_ensure_positive_finite("fp_hz", fp),
        k_ratio=_ensure_positive_finite("k_ratio", k_ratio),
        zr_ohm=_ensure_positive_finite("zr_ohm", zr),
    )


def llc_fha_ac_load_resistance_ohm(
    turns_ratio: float,
    r_load_ohm: float,
    rectifier_topology: str = "full_bridge",
) -> float:
    """FHA AC equivalent load R_ac = (8/pi^2) * n^2 * R_load [ohm].

    ``turns_ratio`` n = Np/Ns (full-bridge rectifier) or Np/Ns_half
    (center-tapped rectifier, each half winding).  Both rectifier topologies
    give the same 8/pi^2 factor under that turns-ratio convention.
    """
    n = _positive_finite("turns_ratio", turns_ratio)
    r_load = _positive_finite("r_load_ohm", r_load_ohm)
    _choice("rectifier_topology", rectifier_topology, RECTIFIER_TOPOLOGIES)
    try:
        r_ac = RECTIFIER_AC_LOAD_FACTOR * n * n * r_load
    except OverflowError as exc:
        raise ValueError(f"r_ac_ohm overflows float range: {exc}") from exc
    return _ensure_positive_finite("r_ac_ohm", r_ac)


def llc_fha_input_fundamental_peak_v(
    vin_v: float,
    bridge_topology: str = "full_bridge",
) -> float:
    """Peak amplitude of the bridge output square-wave fundamental.

    Full bridge: 4*Vin/pi.  Half bridge (+/-Vin/2): 2*Vin/pi.
    """
    vin = _positive_finite("vin_v", vin_v)
    topo = _choice("bridge_topology", bridge_topology, BRIDGE_TOPOLOGIES)
    return _ensure_positive_finite(
        "input_fundamental_voltage_peak_v",
        BRIDGE_FUNDAMENTAL_PEAK_FACTOR[topo] * vin,
    )


def _complex_gain(
    *,
    omega: float,
    lr: float,
    lm: float,
    cr: float,
    r_ac: float,
) -> tuple[complex, complex, complex]:
    """Return (H, Z_series + Z_p = Z_in, Z_p) using complex impedance division.

    All intermediate reactances, impedance components and the quotient are
    checked for finiteness/non-zero denominators; extreme values raise
    ``ValueError`` instead of ``ZeroDivisionError`` or non-finite results.
    """
    if not (math.isfinite(omega) and omega > 0.0):
        raise ValueError(
            f"omega_rad_s must be positive finite for tank evaluation, got {omega!r}"
        )
    try:
        omega_lr = omega * lr
        omega_lm = omega * lm
        omega_cr = omega * cr
    except OverflowError as exc:
        raise ValueError(f"tank reactance product overflows float range: {exc}") from exc
    for label, value in (
        ("omega*Lr", omega_lr),
        ("omega*Lm", omega_lm),
        ("omega*Cr", omega_cr),
    ):
        if not (math.isfinite(value) and value > 0.0):
            raise ValueError(
                f"{label} is non-finite or underflowed to zero for this operating point: {value!r}"
            )
    try:
        z_series_imag = omega_lr - 1.0 / omega_cr
    except ZeroDivisionError as exc:  # pragma: no cover - guarded by omega_cr > 0
        raise ValueError("omega*Cr underflowed to zero; Z_series is undefined") from exc
    if not math.isfinite(z_series_imag):
        raise ValueError(
            f"Z_series reactance is non-finite (omega*Lr={omega_lr!r}, omega*Cr={omega_cr!r})"
        )
    z_series = complex(0.0, z_series_imag)
    z_m = complex(0.0, omega_lm)
    try:
        z_p = (z_m * r_ac) / (z_m + r_ac)
    except (ZeroDivisionError, OverflowError) as exc:
        raise ValueError(f"parallel tank impedance Z_p is invalid: {exc}") from exc
    if not (math.isfinite(z_p.real) and math.isfinite(z_p.imag)):
        raise ValueError(f"parallel tank impedance Z_p is non-finite: {z_p!r}")
    z_in = z_series + z_p
    if not (math.isfinite(z_in.real) and math.isfinite(z_in.imag)):
        raise ValueError(f"input impedance Z_in is non-finite: {z_in!r}")
    if z_in.real == 0.0 and z_in.imag == 0.0:
        raise ValueError("input impedance Z_in is zero; operating point is not representable")
    try:
        gain = z_p / z_in
    except (ZeroDivisionError, OverflowError) as exc:
        raise ValueError(f"complex gain division failed for extreme tank values: {exc}") from exc
    if not (math.isfinite(gain.real) and math.isfinite(gain.imag)):
        raise ValueError(f"complex gain is non-finite: {gain!r}")
    return gain, z_in, z_p


def llc_fha_gain_complex(
    lr_h: float,
    lm_h: float,
    cr_f: float,
    turns_ratio: float,
    r_load_ohm: float,
    fsw_hz: float,
    *,
    rectifier_topology: str = "full_bridge",
) -> complex:
    """Complex FHA transfer function H(j*omega) = Z_p / (Z_series + Z_p)."""
    lr = _positive_finite("lr_h", lr_h)
    lm = _positive_finite("lm_h", lm_h)
    cr = _positive_finite("cr_f", cr_f)
    n = _positive_finite("turns_ratio", turns_ratio)
    r_load = _positive_finite("r_load_ohm", r_load_ohm)
    fsw = _positive_finite("fsw_hz", fsw_hz)
    r_ac = llc_fha_ac_load_resistance_ohm(n, r_load, rectifier_topology)
    omega = 2.0 * math.pi * fsw
    try:
        gain, _z_in, _z_p = _complex_gain(omega=omega, lr=lr, lm=lm, cr=cr, r_ac=r_ac)
    except OverflowError as exc:
        raise ValueError(f"omega_rad_s overflows float range: {exc}") from exc
    _ensure_finite("gain_real", gain.real)
    _ensure_finite("gain_imag", gain.imag)
    gain_mag = abs(gain)
    if not (math.isfinite(gain_mag) and gain_mag > 0.0):
        raise ValueError(
            "gain_magnitude underflowed to zero or is non-finite; operating point is not representable"
        )
    return gain


# ---------------------------------------------------------------------------
# Full operating-point result
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LlcFhaResult:
    """One ideal FHA operating point; every field name carries its SI unit."""

    # --- inputs (echoed, SI) ---
    lr_h: float
    lm_h: float
    cr_f: float
    turns_ratio: float
    vin_v: float
    r_load_ohm: float
    fsw_hz: float
    bridge_topology: str
    rectifier_topology: str
    # --- tank normalization ---
    fr_hz: float
    fp_hz: float
    fn: float
    k_ratio: float
    zr_ohm: float
    r_ac_ohm: float
    q_factor: float
    omega_rad_s: float
    # --- FHA gain / voltages ---
    input_fundamental_voltage_peak_v: float
    input_fundamental_voltage_rms_v: float
    gain_real: float
    gain_imag: float
    gain_magnitude: float
    gain_phase_rad: float
    gain_phase_deg: float
    gain_db: float
    normalized_dc_gain: float
    dc_voltage_gain: float
    output_voltage_v: float
    tank_voltage_peak_v: float
    # --- input impedance / operating region ---
    input_impedance_real_ohm: float
    input_impedance_imag_ohm: float
    input_impedance_magnitude_ohm: float
    input_impedance_phase_rad: float
    input_impedance_phase_deg: float
    operating_region: str
    zvs_phase_criterion_satisfied: bool
    # --- FHA currents (RMS unless labeled) / power ---
    resonant_current_rms_a: float
    magnetizing_current_rms_a: float
    ac_load_branch_current_rms_a: float
    secondary_current_rms_a: float
    secondary_winding_current_rms_a: float
    output_current_a: float
    output_power_w: float
    ac_load_power_w: float

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        _assert_mapping_finite(payload, "LlcFhaResult")
        return payload


def llc_fha_point(
    *,
    lr_h: float,
    lm_h: float,
    cr_f: float,
    turns_ratio: float,
    vin_v: float,
    r_load_ohm: float,
    fsw_hz: float,
    bridge_topology: str = "full_bridge",
    rectifier_topology: str = "full_bridge",
) -> LlcFhaResult:
    """Evaluate one ideal LLC FHA operating point (SI inputs and outputs).

    All of ``lr_h, lm_h, cr_f, turns_ratio, vin_v, r_load_ohm, fsw_hz`` must be
    strictly positive finite numbers (zero, negative, NaN, Inf and booleans are
    rejected with ``ValueError``).  ``turns_ratio`` n = Np/Ns (for a center-tapped
    rectifier, Ns is one half winding).  See the module docstring for formulas.
    """
    lr = _positive_finite("lr_h", lr_h)
    lm = _positive_finite("lm_h", lm_h)
    cr = _positive_finite("cr_f", cr_f)
    n = _positive_finite("turns_ratio", turns_ratio)
    vin = _positive_finite("vin_v", vin_v)
    r_load = _positive_finite("r_load_ohm", r_load_ohm)
    fsw = _positive_finite("fsw_hz", fsw_hz)
    bridge = _choice("bridge_topology", bridge_topology, BRIDGE_TOPOLOGIES)
    rectifier = _choice("rectifier_topology", rectifier_topology, RECTIFIER_TOPOLOGIES)

    tank = llc_fha_tank_parameters(lr, lm, cr)
    r_ac = llc_fha_ac_load_resistance_ohm(n, r_load, rectifier)
    q = _ensure_finite("q_factor", tank.zr_ohm / r_ac)
    if q <= 0.0:
        raise ValueError(f"q_factor underflowed to zero; operating point is not representable: {q!r}")
    fn = _ensure_finite("fn", fsw / tank.fr_hz)
    if fn <= 0.0:
        raise ValueError(f"fn underflowed to zero; operating point is not representable: {fn!r}")
    omega = _ensure_finite("omega_rad_s", 2.0 * math.pi * fsw)
    if omega <= 0.0:
        raise ValueError(f"omega_rad_s underflowed to zero; operating point is not representable: {omega!r}")

    v_in1_pk = llc_fha_input_fundamental_peak_v(vin, bridge)
    v_in1_rms = _ensure_positive_finite(
        "input_fundamental_voltage_rms_v", v_in1_pk / math.sqrt(2.0)
    )
    k_inv = BRIDGE_DC_GAIN_FACTOR[bridge]

    gain, z_in, _z_p = _complex_gain(
        omega=omega, lr=lr, lm=lm, cr=cr, r_ac=r_ac
    )
    _ensure_finite("gain_real", gain.real)
    _ensure_finite("gain_imag", gain.imag)
    gain_mag = _ensure_finite("gain_magnitude", abs(gain))
    if gain_mag <= 0.0:
        raise ValueError("gain_magnitude underflowed to zero; operating point is not representable")
    gain_phase_rad = math.atan2(gain.imag, gain.real)
    gain_db = 20.0 * math.log10(gain_mag)

    normalized_dc_gain = k_inv * gain_mag
    dc_voltage_gain = normalized_dc_gain / n
    vo = _ensure_finite("output_voltage_v", dc_voltage_gain * vin)

    # Complex peak phasors with V_in1 as real reference.
    v_in1_phasor = complex(v_in1_pk, 0.0)
    v_p1_pk = gain * v_in1_pk
    tank_voltage_peak_v = _ensure_finite("tank_voltage_peak_v", abs(v_p1_pk))
    try:
        i_in_pk = v_in1_phasor / z_in
        i_m_pk = v_p1_pk / complex(0.0, omega * lm)
        i_ac_pk = v_p1_pk / r_ac
    except (ZeroDivisionError, OverflowError) as exc:
        raise ValueError(f"tank current phasor arithmetic failed for extreme values: {exc}") from exc

    z_mag = _ensure_finite("input_impedance_magnitude_ohm", abs(z_in))
    if z_mag <= 0.0:
        raise ValueError(
            f"input_impedance_magnitude_ohm is zero or non-finite: {z_mag!r}"
        )
    z_re = _ensure_finite("input_impedance_real_ohm", z_in.real)
    z_im = _ensure_finite("input_impedance_imag_ohm", z_in.imag)
    z_phase_rad = math.atan2(z_im, z_re)
    imag_ratio = z_im / z_mag
    if imag_ratio > _REGION_RELATIVE_TOL:
        region = "inductive"
    elif imag_ratio < -_REGION_RELATIVE_TOL:
        region = "capacitive"
    else:
        region = "resistive"
    zvs_phase_ok = region == "inductive"

    inv_sqrt2 = 1.0 / math.sqrt(2.0)
    i_r_rms = _ensure_finite("resonant_current_rms_a", abs(i_in_pk) * inv_sqrt2)
    i_m_rms = _ensure_finite("magnetizing_current_rms_a", abs(i_m_pk) * inv_sqrt2)
    i_ac_rms = _ensure_finite("ac_load_branch_current_rms_a", abs(i_ac_pk) * inv_sqrt2)
    i_sec_rms = _ensure_finite("secondary_current_rms_a", n * i_ac_rms)
    if rectifier == "center_tapped":
        # Each half winding carries an alternate half-cycle; RMS = I_pk / 2.
        i_winding_rms = _ensure_finite("secondary_winding_current_rms_a", i_sec_rms * inv_sqrt2)
    else:
        i_winding_rms = i_sec_rms

    i_out = _ensure_finite("output_current_a", vo / r_load)
    p_out = _ensure_finite("output_power_w", vo * vo / r_load)
    try:
        p_ac_value = 0.5 * (abs(i_ac_pk) ** 2) * r_ac
    except OverflowError as exc:
        raise ValueError(f"ac_load_power_w overflows float range: {exc}") from exc
    p_ac = _ensure_finite("ac_load_power_w", p_ac_value)

    result = LlcFhaResult(
        lr_h=lr,
        lm_h=lm,
        cr_f=cr,
        turns_ratio=n,
        vin_v=vin,
        r_load_ohm=r_load,
        fsw_hz=fsw,
        bridge_topology=bridge,
        rectifier_topology=rectifier,
        fr_hz=tank.fr_hz,
        fp_hz=tank.fp_hz,
        fn=fn,
        k_ratio=tank.k_ratio,
        zr_ohm=tank.zr_ohm,
        r_ac_ohm=r_ac,
        q_factor=q,
        omega_rad_s=omega,
        input_fundamental_voltage_peak_v=v_in1_pk,
        input_fundamental_voltage_rms_v=v_in1_rms,
        gain_real=gain.real,
        gain_imag=gain.imag,
        gain_magnitude=gain_mag,
        gain_phase_rad=gain_phase_rad,
        gain_phase_deg=math.degrees(gain_phase_rad),
        gain_db=gain_db,
        normalized_dc_gain=normalized_dc_gain,
        dc_voltage_gain=dc_voltage_gain,
        output_voltage_v=vo,
        tank_voltage_peak_v=tank_voltage_peak_v,
        input_impedance_real_ohm=z_re,
        input_impedance_imag_ohm=z_im,
        input_impedance_magnitude_ohm=z_mag,
        input_impedance_phase_rad=z_phase_rad,
        input_impedance_phase_deg=math.degrees(z_phase_rad),
        operating_region=region,
        zvs_phase_criterion_satisfied=zvs_phase_ok,
        resonant_current_rms_a=i_r_rms,
        magnetizing_current_rms_a=i_m_rms,
        ac_load_branch_current_rms_a=i_ac_rms,
        secondary_current_rms_a=i_sec_rms,
        secondary_winding_current_rms_a=i_winding_rms,
        output_current_a=i_out,
        output_power_w=p_out,
        ac_load_power_w=p_ac,
    )
    _assert_mapping_finite(result.as_dict(), "llc_fha_result")
    return result


def llc_fha_point_dict(**kwargs: Any) -> dict[str, Any]:
    """Same as :func:`llc_fha_point` but returns a plain JSON-serializable dict."""
    return llc_fha_point(**kwargs).as_dict()


def llc_fha_sweep(
    *,
    lr_h: float,
    lm_h: float,
    cr_f: float,
    turns_ratio: float,
    vin_v: float,
    r_load_ohm: float,
    fsw_hz_values: Iterable[float],
    bridge_topology: str = "full_bridge",
    rectifier_topology: str = "full_bridge",
) -> list[LlcFhaResult]:
    """Evaluate :func:`llc_fha_point` at each switching frequency in order."""
    try:
        frequencies = list(fsw_hz_values)
    except TypeError as exc:
        raise ValueError("fsw_hz_values must be an iterable of frequencies in Hz") from exc
    if not frequencies:
        raise ValueError("fsw_hz_values must contain at least one frequency")
    return [
        llc_fha_point(
            lr_h=lr_h,
            lm_h=lm_h,
            cr_f=cr_f,
            turns_ratio=turns_ratio,
            vin_v=vin_v,
            r_load_ohm=r_load_ohm,
            fsw_hz=fsw,
            bridge_topology=bridge_topology,
            rectifier_topology=rectifier_topology,
        )
        for fsw in frequencies
    ]
