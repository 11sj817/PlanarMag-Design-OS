"""Deterministic L0 magnetic-core loss tools (SI units, synthetic-parameter safe).

No material constants are hard-coded in this module.  Coefficient values must be
supplied by the caller from a cited measurement/fit; the functions here are
numerical/analytical tools only.

Classical Steinmetz equation
----------------------------
``P_v = k * f_hz**alpha * b_pk_t**beta`` [W/m^3]

* ``f_hz`` is frequency in Hz.
* ``b_pk_t`` is flux-density amplitude in T (for a symmetric waveform,
  ``b_pk_t = DeltaB / 2``).
* ``k`` is expressed for f in Hz, B in T and P_v in W/m^3; its unit is
  ``W/m^3 / (Hz**alpha * T**beta)``.  Coefficients tabulated for kHz/mT or
  for a different loss unit are NOT directly usable.

Improved Generalized Steinmetz Equation (iGSE)
----------------------------------------------
``p_v(t) = k_i * |dB/dt|**alpha * (DeltaB)**(beta - alpha)``
``P_v = (1 / T) * integral_over_one_period(p_v(t) dt)``

* ``DeltaB = B_max - B_min`` over the full closed period (peak-to-peak swing).
  It is computed from the complete closed waveform, so shifting a waveform by a
  DC flux bias (e.g. a unipolar 0 -> Bpk -> 0 triangle) does not change the
  swing or the computed iGSE loss.
* ``k_i`` is defined so that a pure sinusoidal flux
  ``B(t) = (DeltaB/2) * sin(2*pi*f*t)`` reproduces the classical Steinmetz loss
  ``k * f**alpha * (DeltaB/2)**beta`` exactly:

      k_i = k / [(2*pi)**(alpha - 1) * 2**(beta - alpha) * I_alpha]
      I_alpha = integral_0**(2*pi) |cos(theta)|**alpha dtheta
              = 2 * sqrt(pi) * Gamma((alpha + 1)/2) / Gamma((alpha + 2)/2)

  For piecewise-linear ``B(t)`` the segment integral is exact: ``dB/dt`` is
  constant on each interval, so the average loss is the duration-weighted sum
  of ``k_i * |slope|**alpha * DeltaB**(beta - alpha)``.
* Requires ``beta >= alpha`` so that ``DeltaB**(beta - alpha)`` is unit-consistent
  (non-negative power of a dimensional quantity; ``beta == alpha`` is allowed).
* iGSE is an empirical waveform model.  It does not model DC-bias-dependent
  permeability/hysteresis, temperature, relaxing/repeating minor loops beyond
  the single full-cycle ``DeltaB``, or material saturation.
"""

from __future__ import annotations

from collections.abc import Sequence

import math

__all__ = [
    "volumetric_loss_steinmetz",
    "core_loss_w",
    "steinmetz_k_to_igse_ki",
    "igse_volumetric_loss",
    "igse_core_loss_w",
    "fit_steinmetz",
]


def _require_finite(name: str, value: float) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value)):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    return float(value)


def _require_positive(name: str, value: float) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not (value > 0.0 and math.isfinite(float(value)))
    ):
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")
    return float(value)


def _require_nonnegative_finite(name: str, value: float) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not (value >= 0.0 and math.isfinite(float(value)))
    ):
        raise ValueError(f"{name} must be a finite number >= 0, got {value!r}")
    return float(value)


# ---------------------------------------------------------------------------
# Classical Steinmetz
# ---------------------------------------------------------------------------


def volumetric_loss_steinmetz(
    f_hz: float,
    b_pk_t: float,
    k: float,
    alpha: float,
    beta: float,
) -> float:
    """Classical Steinmetz loss density P_v = k * f^alpha * B_pk^beta [W/m^3].

    ``k`` is the coefficient for frequency in Hz, flux density in T and loss
    density in W/m^3.  ``f_hz``, ``k``, ``alpha`` and ``beta`` must be positive
    finite numbers; ``b_pk_t`` must be finite and >= 0.  ``b_pk_t == 0`` returns
    exactly 0.0.  All parameters are caller-supplied; no material values are
    assumed here.
    """
    f = _require_positive("f_hz", f_hz)
    b = _require_nonnegative_finite("b_pk_t", b_pk_t)
    kk = _require_positive("k", k)
    a = _require_positive("alpha", alpha)
    be = _require_positive("beta", beta)
    if b == 0.0:
        return 0.0
    try:
        pv = kk * (f**a) * (b**be)
    except OverflowError as exc:  # pragma: no cover - defensive
        raise ValueError("Steinmetz loss density overflows float range") from exc
    if not math.isfinite(pv):
        raise ValueError("Steinmetz loss density is non-finite (overflow)")
    return pv


def core_loss_w(
    f_hz: float,
    b_pk_t: float,
    k: float,
    alpha: float,
    beta: float,
    v_e_m3: float,
) -> float:
    """Core loss P = P_v * V_e [W] using the classical Steinmetz density.

    ``v_e_m3`` is the effective magnetic core volume in m^3 (strictly positive
    finite).  ``b_pk_t == 0`` returns 0.0 after all arguments are validated.
    """
    ve = _require_positive("v_e_m3", v_e_m3)
    pv = volumetric_loss_steinmetz(f_hz, b_pk_t, k, alpha, beta)
    if pv == 0.0:
        return 0.0
    loss = pv * ve
    if not math.isfinite(loss):
        raise ValueError("core loss is non-finite (overflow)")
    return loss


# ---------------------------------------------------------------------------
# iGSE: improved Generalized Steinmetz Equation
# ---------------------------------------------------------------------------


def _sinusoidal_flux_power_integral(alpha: float) -> float:
    """I_alpha = integral_0^(2*pi) |cos(theta)|^alpha dtheta (closed form)."""
    try:
        log_i = (
            math.log(2.0)
            + 0.5 * math.log(math.pi)
            + math.lgamma(0.5 * (alpha + 1.0))
            - math.lgamma(0.5 * (alpha + 2.0))
        )
        i_alpha = math.exp(log_i)
    except OverflowError as exc:  # pragma: no cover - defensive
        raise ValueError("sinusoidal iGSE normalization overflows float range") from exc
    if not (i_alpha > 0.0 and math.isfinite(i_alpha)):
        raise ValueError("sinusoidal iGSE normalization is non-finite for alpha")
    return i_alpha


def steinmetz_k_to_igse_ki(k: float, alpha: float, beta: float) -> float:
    """Convert classical Steinmetz ``k`` to the iGSE coefficient ``k_i``.

    Definition (sinusoid-consistent, DeltaB = peak-to-peak = 2*B_pk):

        k_i = k * (2*pi)^(1 - alpha) * 2^(alpha - beta) / I_alpha
        I_alpha = 2*sqrt(pi)*Gamma((alpha+1)/2)/Gamma((alpha+2)/2)

    With this convention, evaluating the iGSE on a pure sinusoid
    ``B(t) = B_pk * sin(2*pi*f*t)`` (using DeltaB = 2*B_pk) reproduces the
    classical Steinmetz loss ``k * f^alpha * B_pk^beta`` exactly.  ``k`` is
    for f in Hz, B in T and P_v in W/m^3.  Requires positive finite ``k``,
    ``alpha``, ``beta`` with ``beta >= alpha``.
    """
    kk = _require_positive("k", k)
    a = _require_positive("alpha", alpha)
    be = _require_positive("beta", beta)
    if be < a:
        raise ValueError(f"beta must be >= alpha for iGSE, got alpha={a!r}, beta={be!r}")
    i_alpha = _sinusoidal_flux_power_integral(a)
    try:
        ki = kk * ((2.0 * math.pi) ** (1.0 - a)) * (2.0 ** (a - be)) / i_alpha
    except OverflowError as exc:  # pragma: no cover - defensive
        raise ValueError("iGSE k_i conversion overflows float range") from exc
    if not (ki > 0.0 and math.isfinite(ki)):
        raise ValueError("iGSE k_i is non-finite for the given parameters (overflow/underflow)")
    return ki


def _validate_closed_waveform(
    b_t: Sequence[float],
    t_s: Sequence[float],
) -> tuple[list[float], list[float]]:
    """Validate a periodic piecewise-linear B(t) sampled as (B, t) points.

    Requirements: equal length >= 3, finite numeric samples, strictly increasing
    time, and periodic closure ``b[-1] == b[0]`` within a relative tolerance of
    1e-9 of the larger of peak |B| and the flux swing.
    """
    try:
        b_raw = list(b_t)
        t_raw = list(t_s)
    except TypeError as exc:
        raise ValueError("b_t and t_s must be sequences of finite numbers") from exc
    if len(b_raw) != len(t_raw):
        raise ValueError(f"b_t and t_s must have equal length, got {len(b_raw)} and {len(t_raw)}")
    if len(b_raw) < 3:
        raise ValueError(
            "a closed periodic waveform requires at least 3 sample points (>= 2 segments), "
            f"got {len(b_raw)}"
        )
    b = [_require_finite(f"b_t[{i}]", v) for i, v in enumerate(b_raw)]
    t = [_require_finite(f"t_s[{i}]", v) for i, v in enumerate(t_raw)]
    for i in range(1, len(t)):
        if not (t[i] > t[i - 1]):
            raise ValueError(
                f"t_s must be strictly increasing, got t_s[{i - 1}]={t[i - 1]!r}, t_s[{i}]={t[i]!r}"
            )
    max_abs_b = max(abs(v) for v in b)
    delta_b = max(b) - min(b)
    closure_tol = 1e-9 * max(max_abs_b, delta_b)
    closure_error = abs(b[-1] - b[0])
    if closure_error > closure_tol:
        raise ValueError(
            "flux waveform is not periodic: b_t[-1] - b_t[0] = "
            f"{b[-1] - b[0]!r} T exceeds closure tolerance {closure_tol!r} T"
        )
    return b, t


def igse_volumetric_loss(
    b_t: Sequence[float],
    t_s: Sequence[float],
    k_i: float,
    alpha: float,
    beta: float,
) -> float:
    """Full-cycle iGSE loss density [W/m^3] for a periodic piecewise-linear B(t).

    Samples ``(b_t[i], t_s[i])`` define a closed periodic waveform: ``b_t[-1]``
    must equal ``b_t[0]`` (periodic closure is validated), ``t_s`` must be
    strictly increasing, and the period is ``T = t_s[-1] - t_s[0]``.  Linear
    interpolation between samples is assumed, so ``dB/dt`` is piecewise
    constant.  The full-cycle flux swing is ``DeltaB = max(b_t) - min(b_t)``
    (peak-to-peak over the whole closed period), and

        p_v(t) = k_i * |dB/dt|^alpha * DeltaB^(beta - alpha)
        P_v = (1/T) * sum_i p_v_i * dt_i

    A closed waveform with zero flux swing (constant B) returns 0.0.  DC offset
    of the waveform does not affect the result beyond DeltaB.  ``k_i`` is the
    iGSE coefficient (see :func:`steinmetz_k_to_igse_ki`); ``beta >= alpha``
    is required.
    """
    ki = _require_positive("k_i", k_i)
    a = _require_positive("alpha", alpha)
    be = _require_positive("beta", beta)
    if be < a:
        raise ValueError(f"beta must be >= alpha for iGSE, got alpha={a!r}, beta={be!r}")
    b, t = _validate_closed_waveform(b_t, t_s)
    delta_b = max(b) - min(b)
    if delta_b == 0.0:
        return 0.0
    period = t[-1] - t[0]
    try:
        swing_factor = delta_b ** (be - a)
    except OverflowError as exc:  # pragma: no cover - defensive
        raise ValueError("iGSE flux-swing factor overflows float range") from exc
    if not math.isfinite(swing_factor):
        raise ValueError("iGSE flux-swing factor is non-finite (overflow)")
    total = 0.0
    for i in range(len(b) - 1):
        dt = t[i + 1] - t[i]
        slope = (b[i + 1] - b[i]) / dt
        if slope == 0.0:
            continue
        try:
            term = ki * (abs(slope) ** a) * swing_factor * dt
        except OverflowError as exc:  # pragma: no cover - defensive
            raise ValueError("iGSE segment contribution overflows float range") from exc
        if not math.isfinite(term):
            raise ValueError("iGSE segment contribution is non-finite (overflow)")
        total += term
    pv = total / period
    if not math.isfinite(pv):
        raise ValueError("iGSE loss density is non-finite (overflow)")
    return pv


def igse_core_loss_w(
    b_t: Sequence[float],
    t_s: Sequence[float],
    k: float,
    alpha: float,
    beta: float,
    v_e_m3: float,
) -> float:
    """iGSE core loss [W] = igse_volumetric_loss * V_e.

    ``k`` is the classical Steinmetz coefficient for f in Hz, B in T and P_v in
    W/m^3; it is converted to ``k_i`` with :func:`steinmetz_k_to_igse_ki`.
    """
    ve = _require_positive("v_e_m3", v_e_m3)
    ki = steinmetz_k_to_igse_ki(k, alpha, beta)
    pv = igse_volumetric_loss(b_t, t_s, ki, alpha, beta)
    if pv == 0.0:
        return 0.0
    loss = pv * ve
    if not math.isfinite(loss):
        raise ValueError("iGSE core loss is non-finite (overflow)")
    return loss


# ---------------------------------------------------------------------------
# Steinmetz parameter fitting (numerical tool; needs real material data)
# ---------------------------------------------------------------------------


def _positive_log_sequence(name: str, values: Sequence[float]) -> list[float]:
    try:
        raw = list(values)
    except TypeError as exc:
        raise ValueError(f"{name} must be a sequence of positive finite numbers") from exc
    result: list[float] = []
    for i, value in enumerate(raw):
        result.append(_require_positive(f"{name}[{i}]", value))
    return result


def fit_steinmetz(
    f_hz: Sequence[float],
    b_pk_t: Sequence[float],
    pv_w_m3: Sequence[float],
) -> dict[str, object]:
    """Least-squares fit of k, alpha, beta in log space.

    Fits ``ln(P_v) = ln(k) + alpha*ln(f_hz) + beta*ln(b_pk_t)`` by ordinary
    least squares on centered log features (pure standard library, deterministic).
    Inputs must be equal-length sequences of at least 3 strictly positive finite
    samples; frequency and flux-density samples must span two independent
    directions in log space (otherwise alpha and beta are not separately
    identifiable and ValueError is raised).  Zero flux-density samples cannot
    be fitted in log space.

    Returns a dict with:
      ``k``, ``alpha``, ``beta`` -- fitted Steinmetz parameters for f in Hz,
          B_pk in T and P_v in W/m^3;
      ``r_squared`` -- coefficient of determination in log space;
      ``n_samples`` -- number of data points;
      ``residuals_log`` -- per-sample ``ln(P_v_obs) - ln(P_v_pred)``;
      ``relative_residuals`` -- per-sample ``(P_v_obs - P_v_pred)/P_v_obs``;
      ``rmse_log`` -- root-mean-square of ``residuals_log``;
      ``max_abs_relative_error`` -- max ``|relative_residuals|``;
      ``units`` -- convention string;
      ``note`` -- engineering-use caveat.

    This is a numerical fitting utility, not a material model.  Engineering use
    requires real measured material data covering the intended frequency, flux
    density, temperature, DC bias and waveform.
    """
    f_list = _positive_log_sequence("f_hz", f_hz)
    b_list = _positive_log_sequence("b_pk_t", b_pk_t)
    pv_list = _positive_log_sequence("pv_w_m3", pv_w_m3)
    if not (len(f_list) == len(b_list) == len(pv_list)):
        raise ValueError(
            "f_hz, b_pk_t and pv_w_m3 must have equal length, got "
            f"{len(f_list)}, {len(b_list)}, {len(pv_list)}"
        )
    n = len(f_list)
    if n < 3:
        raise ValueError(f"fit_steinmetz requires at least 3 samples, got {n}")

    x = [math.log(v) for v in f_list]
    z = [math.log(v) for v in b_list]
    y = [math.log(v) for v in pv_list]
    x_mean = sum(x) / n
    z_mean = sum(z) / n
    y_mean = sum(y) / n
    xc = [v - x_mean for v in x]
    zc = [v - z_mean for v in z]
    yc = [v - y_mean for v in y]

    sxx = sum(v * v for v in xc)
    szz = sum(v * v for v in zc)
    sxz = sum(a * b for a, b in zip(xc, zc))
    sxy = sum(a * b for a, b in zip(xc, yc))
    szy = sum(a * b for a, b in zip(zc, yc))
    if sxx <= 0.0 or szz <= 0.0:
        raise ValueError("f_hz and b_pk_t must each vary across samples to fit alpha and beta")
    det = sxx * szz - sxz * sxz
    if det <= 1e-12 * sxx * szz:
        raise ValueError(
            "samples are collinear in log(f_hz)-log(b_pk_t) space; "
            "alpha and beta are not separately identifiable"
        )
    alpha = (sxy * szz - szy * sxz) / det
    beta = (szy * sxx - sxy * sxz) / det
    intercept = y_mean - alpha * x_mean - beta * z_mean
    try:
        k = math.exp(intercept)
    except OverflowError as exc:
        raise ValueError("fitted k overflows float range") from exc
    if not (k > 0.0 and math.isfinite(k)):
        raise ValueError("fitted k is non-finite (overflow/underflow)")
    if not (math.isfinite(alpha) and math.isfinite(beta)):
        raise ValueError("fitted exponents are non-finite")

    pred_log = [intercept + alpha * xi + beta * zi for xi, zi in zip(x, z)]
    residuals_log = [yi - pi for yi, pi in zip(y, pred_log)]
    ss_res = sum(r * r for r in residuals_log)
    ss_tot = sum(v * v for v in yc)
    if ss_tot == 0.0:
        # Constant ln(P_v): the least-squares intercept fits it exactly (alpha=beta=0).
        r_squared = 1.0 if ss_res <= 1e-24 else 0.0
    else:
        r_squared = 1.0 - ss_res / ss_tot
        if r_squared > 1.0:  # floating-point rounding only
            r_squared = 1.0

    relative_residuals: list[float] = []
    for pv_obs, lp in zip(pv_list, pred_log):
        pv_pred = math.exp(lp)
        relative_residuals.append((pv_obs - pv_pred) / pv_obs)
    max_abs_relative_error = max(abs(v) for v in relative_residuals)
    if not (math.isfinite(max_abs_relative_error) and math.isfinite(r_squared)):
        raise ValueError("fit residuals are non-finite")

    return {
        "k": k,
        "alpha": alpha,
        "beta": beta,
        "r_squared": r_squared,
        "n_samples": n,
        "residuals_log": residuals_log,
        "relative_residuals": relative_residuals,
        "rmse_log": math.sqrt(ss_res / n),
        "max_abs_relative_error": max_abs_relative_error,
        "units": "P_v[W/m^3] = k * (f_hz[Hz])^alpha * (b_pk_t[T])^beta",
        "note": (
            "Numerical log-space least-squares fit only; engineering use requires real "
            "measured material data covering the intended frequency, flux density, "
            "temperature, DC bias and waveform."
        ),
    }
