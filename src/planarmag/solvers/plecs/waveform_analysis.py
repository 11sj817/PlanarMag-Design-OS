"""Offline PLECS waveform parsing, statistics, harmonics/THD and trapezoidal energy checks (V0.1.6).

Pure Python standard-library module (no RPC, no socket/HTTP, no PLECS process, no model
access, no external command).  It is prepared for a *future* PLECS LLC simulation result
that returns ``Time``/``Values`` waveforms; nothing here runs PLECS or claims that such a
result exists.

Scope
-----
* Validate time/signal arrays strictly: non-empty, at least two samples, finite values,
  strictly increasing time, matching lengths, bounded sample/signal counts.
* Time-range/dt statistics (mean/min/max/std, maximum relative dt deviation, uniformity).
* Trapezoidal time-weighted statistics: mean (DC), RMS, min/max, peak-to-peak, optionally
  over a sample-aligned steady-state window or after dropping an initial time fraction.
* Harmonic amplitudes and THD for *uniformly sampled* data only: user-supplied or
  auto-searched fundamental, Nyquist check, coherence warning, ``None`` + reason when the
  estimate would be unreliable.
* Periodic energy / average power via trapezoidal integration of ``v(t) * i(t)`` and an
  optional numerical consistency check against a reference power trace.
* Parsers for the compact CSV/JSON artifacts written by ``scripts/run_plecs_llc_sim.py``
  and raw PLECS ``{"Time": ..., "Values": ...}`` JSON (row-major, column-major or flat).

Honesty statuses
----------------
* ``SYNTHETIC_ONLY`` - :func:`analyze_waveform` works on caller-supplied in-memory arrays
  with no simulation provenance.  It is the only status returned for direct arrays.
* ``PARSED_UNVERIFIED`` - returned by the CSV/JSON parsers: the artifact was structurally
  readable, nothing more.  No convergence, accuracy, physical energy-balance or hardware
  verification is performed (hardware remains NOT_RELEASED).
"""

from __future__ import annotations

import bisect
import csv
import hashlib
import io
import json
import math
import numbers
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

MODULE_SCHEMA_VERSION = "plecs_waveform_analysis_v016"
CONTRACT_SCHEMA_VERSION = "plecs_waveform_analysis_contract_v016"
MODULE_VERSION = "0.1.6"

STATUS_SYNTHETIC_ONLY = "SYNTHETIC_ONLY"
STATUS_PARSED_UNVERIFIED = "PARSED_UNVERIFIED"

STATUS_NOTES = {
    STATUS_SYNTHETIC_ONLY: (
        "SYNTHETIC_ONLY: statistics were computed from caller-supplied in-memory arrays with no "
        "simulation provenance; this is not a PLECS simulation result."
    ),
    STATUS_PARSED_UNVERIFIED: (
        "PARSED_UNVERIFIED: data were parsed from a PLECS result artifact (CSV/JSON); parsing "
        "proves only structural readability, not solver convergence, accuracy or hardware validity."
    ),
}

DEFAULT_MAX_SAMPLES = 200_000
MAX_SAMPLES_LIMIT = 2_000_000
DEFAULT_MAX_SIGNALS = 64
MAX_SIGNALS_LIMIT = 1_024
DEFAULT_MAX_HARMONIC = 20
MAX_HARMONIC_LIMIT = 1_000
DEFAULT_UNIFORMITY_REL_TOL = 1e-3
DEFAULT_COHERENCE_TOL = 1e-2
DEFAULT_POWER_REL_TOL = 1e-6
MIN_HARMONIC_SAMPLES = 4
FUNDAMENTAL_MIN_RELATIVE_AMPLITUDE = 1e-8

EXAMPLE_LABEL = "SYNTHETIC_EXAMPLE_NOT_SIMULATION"

THD_DEFINITION = (
    "sqrt(sum_{k=2..K} A_k^2) / A_1 using peak harmonic amplitudes A_k from trapezoidal "
    "Fourier projection over the analysis window, with K = min(max_harmonic, harmonics "
    "strictly below Nyquist)"
)

LIMITATIONS = (
    "NO_CONVERGENCE_CHECK: waveform statistics do not verify PLECS solver convergence, solver "
    "tolerances, timestep adequacy or model validity.",
    "NO_ACCURACY_CHECK: statistics are not compared against theory, another solver or hardware "
    "measurements; physical verification stays UNVERIFIED and hardware remains NOT_RELEASED.",
    "NO_PHYSICAL_ENERGY_BALANCE: trapezoidal v*i integration and the optional reference-power "
    "comparison are numerical trace checks only, not a loss, efficiency or energy-balance proof.",
    "TRAPEZOIDAL_WEIGHTING: mean/RMS/power/energy use trapezoidal time weighting and linear "
    "interpolation between samples; harmonic/THD estimation requires a uniform time grid.",
    "PARSED_ARTIFACTS_UNVERIFIED: parsing a PLECS CSV/JSON artifact proves only that the file "
    "was structurally readable; it never promotes simulation results to VERIFIED.",
)

_SUMMARY_KEYS = (
    "schema_version",
    "generated_at",
    "run_id",
    "model_name",
    "source_model_sha256",
    "simulation_window",
    "verification_status",
    "verification_note",
    "result_shape",
    "per_signal_stats",
    "raw_result",
    "waveform_csv",
    "other_result_keys",
)


class WaveformValidationError(ValueError):
    """Raised when waveform input violates the strict offline-analysis contract."""


# ---------------------------------------------------------------------------
# Small validation helpers
# ---------------------------------------------------------------------------


def _is_real_number(value: Any) -> bool:
    return isinstance(value, numbers.Real) and not isinstance(value, bool)


def _require_finite_real(value: Any, name: str) -> float:
    if not _is_real_number(value):
        raise WaveformValidationError(
            f"{name} must be a finite real number (got {type(value).__name__}: {value!r})"
        )
    try:
        number = float(value)
    except OverflowError as exc:
        raise WaveformValidationError(f"{name} is out of finite float range (got {value!r})") from exc
    if not math.isfinite(number):
        raise WaveformValidationError(f"{name} must be finite (got {value!r})")
    return number


def _require_finite_derived(value: float, name: str) -> float:
    """Reject a non-finite derived statistic/field instead of emitting JSON NaN/Infinity."""
    if not math.isfinite(value):
        raise WaveformValidationError(
            f"derived value {name} is not finite ({value!r}); input magnitude or time span "
            "exceeds the safe numeric range for offline waveform analysis"
        )
    return value


def _assert_finite_tree(value: Any, path: str) -> None:
    """Defensive last line: never return a document containing NaN/Infinity floats."""
    if isinstance(value, float):
        if not math.isfinite(value):
            raise WaveformValidationError(
                f"{path} contains a non-finite number ({value!r}); refusing non-strict-JSON output"
            )
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            _assert_finite_tree(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_finite_tree(item, f"{path}[{index}]")


def _require_positive_int(value: Any, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, numbers.Integral):
        raise WaveformValidationError(f"{name} must be an integer (got {type(value).__name__}: {value!r})")
    number = int(value)
    if number < minimum or number > maximum:
        raise WaveformValidationError(f"{name} must be in {minimum}..{maximum} (got {number})")
    return number


def _coerce_series(values: Any, name: str, *, max_len: int | None = None) -> list[float]:
    """Convert a 1-D numeric sequence to a list of finite floats (strict)."""
    if values is None or isinstance(values, (str, bytes, bytearray, Mapping)):
        raise WaveformValidationError(
            f"{name} must be a 1-D numeric sequence (got {type(values).__name__})"
        )
    if hasattr(values, "tolist") and not isinstance(values, (list, tuple)):
        try:
            values = values.tolist()
        except Exception as exc:  # pragma: no cover - defensive for exotic array types
            raise WaveformValidationError(f"{name} could not be converted to a list: {exc}") from exc
    try:
        items = list(values)
    except TypeError as exc:
        raise WaveformValidationError(f"{name} must be an iterable numeric sequence") from exc
    if not items:
        raise WaveformValidationError(f"{name} is empty")
    if max_len is not None and len(items) > max_len:
        raise WaveformValidationError(
            f"{name} has {len(items)} samples, exceeding the configured limit of {max_len}"
        )
    out: list[float] = []
    for index, item in enumerate(items):
        if isinstance(item, bool) or not isinstance(item, numbers.Real):
            raise WaveformValidationError(
                f"{name}[{index}] must be a finite real number (got {type(item).__name__}: {item!r})"
            )
        try:
            number = float(item)
        except OverflowError as exc:
            raise WaveformValidationError(
                f"{name}[{index}] is out of finite float range ({item!r})"
            ) from exc
        if not math.isfinite(number):
            raise WaveformValidationError(f"{name}[{index}] is not finite ({item!r})")
        out.append(number)
    return out


def _validate_time(time: Any, max_samples: int, uniformity_rel_tol: float) -> list[float]:
    t = _coerce_series(time, "time", max_len=max_samples)
    if len(t) < 2:
        raise WaveformValidationError("time array must contain at least 2 samples")
    for index in range(1, len(t)):
        if t[index] <= t[index - 1]:
            kind = "duplicate" if t[index] == t[index - 1] else "decreasing"
            raise WaveformValidationError(
                f"time must be strictly increasing ({kind} at index {index}: {t[index - 1]!r} -> {t[index]!r})"
            )
    if not (math.isfinite(uniformity_rel_tol) and uniformity_rel_tol > 0):
        raise WaveformValidationError("uniformity_rel_tol must be finite and > 0")
    return t


def _validate_uniformity_tol(value: Any) -> float:
    return _require_finite_real(value, "uniformity_rel_tol")


def _validate_coherence_tol(value: Any) -> float:
    tolerance = _require_finite_real(value, "coherence_tol")
    if tolerance < 0:
        raise WaveformValidationError("coherence_tol must be >= 0")
    return tolerance


def _validate_optional_positive_frequency(value: Any, name: str) -> float | None:
    if value is None:
        return None
    frequency = _require_finite_real(value, name)
    if frequency <= 0.0:
        raise WaveformValidationError(f"{name} must be finite and > 0 (got {value!r})")
    return frequency


def _validate_power_rel_tol(value: Any) -> float:
    tolerance = _require_finite_real(value, "power_rel_tol")
    if tolerance <= 0.0:
        raise WaveformValidationError("power_rel_tol must be finite and > 0")
    return tolerance


# ---------------------------------------------------------------------------
# Time statistics and trapezoidal integration
# ---------------------------------------------------------------------------


def _time_stats_from_valid(t: list[float], uniformity_rel_tol: float) -> dict[str, Any]:
    n = len(t)
    try:
        diffs = [t[index + 1] - t[index] for index in range(n - 1)]
    except (OverflowError, ValueError) as exc:
        raise WaveformValidationError(f"time differences could not be computed: {exc}") from exc
    for index, diff in enumerate(diffs):
        if not math.isfinite(diff) or diff <= 0.0:
            raise WaveformValidationError(
                f"time interval {index}->{index + 1} is not a finite positive difference "
                f"({diff!r}); time span exceeds the safe numeric range"
            )
    interval_count = len(diffs)
    duration = _require_finite_derived(t[-1] - t[0], "time.duration_s")
    if not (duration > 0.0):
        raise WaveformValidationError("time duration must be > 0")
    dt_mean = _require_finite_derived(duration / float(interval_count), "time.dt_mean_s")
    if not (dt_mean > 0.0):
        raise WaveformValidationError("time dt_mean_s must be > 0")
    dt_min = min(diffs)
    dt_max = max(diffs)
    try:
        variance_sum = 0.0
        for diff in diffs:
            delta = diff - dt_mean
            term = delta * delta
            if not math.isfinite(term):
                raise WaveformValidationError(
                    "derived value time.dt_std_s is not finite; time spacing variance overflowed"
                )
            variance_sum += term
            if not math.isfinite(variance_sum):
                raise WaveformValidationError(
                    "derived value time.dt_std_s is not finite; time spacing variance overflowed"
                )
        variance = variance_sum / float(interval_count)
        dt_std = _require_finite_derived(math.sqrt(max(0.0, variance)), "time.dt_std_s")
    except OverflowError as exc:
        raise WaveformValidationError(
            f"derived value time.dt_std_s is not finite; time spacing variance overflowed: {exc}"
        ) from exc
    rel_deviation_max = _require_finite_derived(
        max(abs(diff - dt_mean) for diff in diffs) / dt_mean, "time.dt_rel_deviation_max"
    )
    is_uniform = rel_deviation_max <= uniformity_rel_tol
    mean_sample_rate_hz = _require_finite_derived(1.0 / dt_mean, "time.mean_sample_rate_hz")
    mean_nyquist_hz = _require_finite_derived(0.5 / dt_mean, "time.mean_nyquist_hz")
    return {
        "sample_count": n,
        "interval_count": interval_count,
        "t_start_s": t[0],
        "t_end_s": t[-1],
        "duration_s": t[-1] - t[0],
        "dt_mean_s": dt_mean,
        "dt_min_s": dt_min,
        "dt_max_s": dt_max,
        "dt_std_s": dt_std,
        "dt_rel_deviation_max": rel_deviation_max,
        "is_uniform": is_uniform,
        "uniformity_rel_tol": uniformity_rel_tol,
        "mean_sample_rate_hz": mean_sample_rate_hz,
        "mean_nyquist_hz": mean_nyquist_hz,
    }


def compute_time_stats(
    time: Sequence[float],
    *,
    uniformity_rel_tol: float = DEFAULT_UNIFORMITY_REL_TOL,
    max_samples: int = DEFAULT_MAX_SAMPLES,
) -> dict[str, Any]:
    """Validate a time vector and return time-range / dt statistics (no resampling)."""
    limit = _require_positive_int(max_samples, "max_samples", 2, MAX_SAMPLES_LIMIT)
    tolerance = _validate_uniformity_tol(uniformity_rel_tol)
    if not (math.isfinite(tolerance) and tolerance > 0):
        raise WaveformValidationError("uniformity_rel_tol must be finite and > 0")
    t = _validate_time(time, limit, tolerance)
    return _time_stats_from_valid(t, tolerance)


def _trapz_slice(values: Sequence[float], t: Sequence[float], start: int, end: int) -> float:
    total = 0.0
    for index in range(start, end - 1):
        dt = t[index + 1] - t[index]
        pair_sum = values[index] + values[index + 1]
        term = 0.5 * pair_sum * dt
        if not (math.isfinite(dt) and math.isfinite(pair_sum) and math.isfinite(term)):
            raise WaveformValidationError(
                f"trapezoidal integration produced a non-finite term at interval {index}; "
                "sample magnitude or time span exceeds the safe numeric range"
            )
        total += term
        if not math.isfinite(total):
            raise WaveformValidationError(
                f"trapezoidal integration accumulated a non-finite total at interval {index}"
            )
    return total


def _validate_window_args(
    steady_state_window_s: Any, drop_initial_fraction: Any
) -> tuple[tuple[float, float] | None, float]:
    fraction = _require_finite_real(drop_initial_fraction, "drop_initial_fraction")
    if fraction < 0.0 or fraction >= 1.0:
        raise WaveformValidationError("drop_initial_fraction must satisfy 0 <= value < 1")
    if steady_state_window_s is None:
        return None, fraction
    if isinstance(steady_state_window_s, (str, bytes, bytearray, Mapping)):
        raise WaveformValidationError("steady_state_window_s must be a (start_s, end_s) pair")
    try:
        pair = list(steady_state_window_s)
    except TypeError as exc:
        raise WaveformValidationError("steady_state_window_s must be a (start_s, end_s) pair") from exc
    if len(pair) != 2:
        raise WaveformValidationError("steady_state_window_s must contain exactly two values")
    start = _require_finite_real(pair[0], "steady_state_window_s[0]")
    end = _require_finite_real(pair[1], "steady_state_window_s[1]")
    if start >= end:
        raise WaveformValidationError("steady_state_window_s must satisfy start_s < end_s")
    if fraction > 0.0:
        raise WaveformValidationError(
            "specify either steady_state_window_s or drop_initial_fraction > 0, not both"
        )
    return (start, end), 0.0


def _select_window_indices(
    t: list[float], steady_state_window_s: Any, drop_initial_fraction: Any
) -> tuple[int, int, dict[str, Any]]:
    """Sample-aligned window selection (no resampling; uniform grids stay uniform)."""
    window, fraction = _validate_window_args(steady_state_window_s, drop_initial_fraction)
    n = len(t)
    total_duration = _require_finite_derived(t[-1] - t[0], "analysis_window.total_duration_s")
    if not (total_duration > 0.0):
        raise WaveformValidationError("time duration must be > 0")
    if window is None:
        if fraction == 0.0:
            start_index, end_index = 0, n
            mode = "full"
            requested: Any = None
        else:
            cutoff = _require_finite_derived(
                t[0] + fraction * total_duration, "analysis_window.cutoff_s"
            )
            start_index = bisect.bisect_left(t, cutoff)
            if n - start_index < 2:
                raise WaveformValidationError(
                    "drop_initial_fraction leaves fewer than 2 samples in the analysis window"
                )
            end_index = n
            mode = "drop_initial_fraction"
            requested = {"drop_initial_fraction": fraction, "cutoff_s": cutoff}
    else:
        window_start, window_end = window
        if window_start < t[0] or window_end > t[-1]:
            raise WaveformValidationError(
                f"steady_state_window_s [{window_start!r}, {window_end!r}] must lie inside the "
                f"data time range [{t[0]!r}, {t[-1]!r}]"
            )
        start_index = bisect.bisect_left(t, window_start)
        end_index = bisect.bisect_right(t, window_end)
        if end_index - start_index < 2:
            raise WaveformValidationError("steady_state_window_s contains fewer than 2 samples")
        mode = "steady_state_window_s"
        requested = {"start_s": window_start, "end_s": window_end}
    info = {
        "mode": mode,
        "requested": requested,
        "selection": "sample_aligned_no_resampling",
        "dropped_initial_fraction": fraction,
        "dropped_sample_count": start_index,
        "retained_sample_count": end_index - start_index,
        "t_start_s": t[start_index],
        "t_end_s": t[end_index - 1],
        "duration_s": _require_finite_derived(
            t[end_index - 1] - t[start_index], "analysis_window.duration_s"
        ),
    }
    return start_index, end_index, info


# ---------------------------------------------------------------------------
# Harmonics / THD (uniform grid only)
# ---------------------------------------------------------------------------


def _fft_magnitudes(samples: Sequence[float]) -> tuple[list[float], int]:
    """Zero-padded radix-2 FFT magnitude spectrum (pure Python; bins 0..m//2)."""
    n = len(samples)
    m = 1
    while m < n:
        m <<= 1
    re = [float(value) for value in samples] + [0.0] * (m - n)
    im = [0.0] * m
    j = 0
    for i in range(1, m):
        bit = m >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            re[i], re[j] = re[j], re[i]
    length = 2
    while length <= m:
        half = length >> 1
        angle = -2.0 * math.pi / float(length)
        w_step_r, w_step_i = math.cos(angle), math.sin(angle)
        for block in range(0, m, length):
            w_r, w_i = 1.0, 0.0
            for k in range(half):
                idx_a = block + k
                idx_b = idx_a + half
                u_r, u_i = re[idx_a], im[idx_a]
                v_r = re[idx_b] * w_r - im[idx_b] * w_i
                v_i = re[idx_b] * w_i + im[idx_b] * w_r
                re[idx_a] = u_r + v_r
                im[idx_a] = u_i + v_i
                re[idx_b] = u_r - v_r
                im[idx_b] = u_i - v_i
                w_r, w_i = w_r * w_step_r - w_i * w_step_i, w_r * w_step_i + w_i * w_step_r
        length <<= 1
    magnitudes = [math.hypot(re[k], im[k]) for k in range(m // 2 + 1)]
    if any(not math.isfinite(value) for value in magnitudes):
        raise WaveformValidationError(
            "automatic fundamental FFT magnitudes overflowed the finite float range"
        )
    return magnitudes, m


def _dft_magnitude_uniform(samples: Sequence[float], frequency_hz: float, dt: float) -> float:
    """|sum_n y[n] * exp(-j*2*pi*f*n*dt)| via a periodically renormalised recurrence."""
    omega = 2.0 * math.pi * frequency_hz * dt
    cos_step, sin_step = math.cos(omega), math.sin(omega)
    z_r, z_i = 1.0, 0.0
    acc_r, acc_i = 0.0, 0.0
    for index, value in enumerate(samples):
        acc_r += value * z_r
        acc_i -= value * z_i
        z_r, z_i = z_r * cos_step - z_i * sin_step, z_r * sin_step + z_i * cos_step
        if (index & 255) == 255:
            angle = omega * float(index + 1)
            z_r, z_i = math.cos(angle), math.sin(angle)
    return _require_finite_derived(
        math.hypot(acc_r, acc_i), "harmonics.auto_fundamental.dft_magnitude"
    )


def _maximize_dft_magnitude(
    samples: Sequence[float], f_lo: float, f_hi: float, dt: float, iterations: int = 28
) -> float:
    inv_phi = (math.sqrt(5.0) - 1.0) / 2.0
    a, b = f_lo, f_hi
    c = b - inv_phi * (b - a)
    d = a + inv_phi * (b - a)
    fc = _dft_magnitude_uniform(samples, c, dt)
    fd = _dft_magnitude_uniform(samples, d, dt)
    for _ in range(iterations):
        if fc < fd:
            a = c
            c = d
            fc = fd
            d = a + inv_phi * (b - a)
            fd = _dft_magnitude_uniform(samples, d, dt)
        else:
            b = d
            d = c
            fd = fc
            c = b - inv_phi * (b - a)
            fc = _dft_magnitude_uniform(samples, c, dt)
    return 0.5 * (a + b)


def _auto_fundamental(
    y: list[float], dt: float, nyquist_hz: float
) -> tuple[float | None, str | None, str | None]:
    """Spectral peak estimate of the fundamental: zero-padded FFT + golden-section refinement."""
    n = len(y)
    try:
        mean = _require_finite_derived(math.fsum(y) / float(n), "harmonics.auto_fundamental.mean")
        detrended = [value - mean for value in y]
        for index, value in enumerate(detrended):
            if not math.isfinite(value):
                raise WaveformValidationError(
                    f"automatic fundamental search detrending overflowed at sample {index}"
                )
        scale = max(1.0, max(abs(value) for value in y))
        square_sum = math.fsum(value * value for value in detrended)
        rms_ac = _require_finite_derived(
            math.sqrt(square_sum / float(n)), "harmonics.auto_fundamental.rms_ac"
        )
    except OverflowError as exc:
        raise WaveformValidationError(
            f"automatic fundamental search numeric overflow: {exc}"
        ) from exc
    if rms_ac <= 1e-12 * scale:
        return None, None, "no_ac_component"
    # Hann window suppresses negative-frequency image / leakage bias in the frequency estimate.
    windowed = [
        detrended[index] * 0.5 * (1.0 - math.cos(2.0 * math.pi * index / float(n - 1)))
        for index in range(n)
    ]
    magnitudes, m = _fft_magnitudes(windowed)
    k_peak = 1
    best = -1.0
    for k in range(1, m // 2 + 1):
        if magnitudes[k] > best:
            best = magnitudes[k]
            k_peak = k
    bin_hz = _require_finite_derived(
        1.0 / (float(m) * dt), "harmonics.auto_fundamental.bin_hz"
    )
    f_coarse = _require_finite_derived(
        float(k_peak) * bin_hz, "harmonics.auto_fundamental.f_coarse_hz"
    )
    half_span = _require_finite_derived(
        2.0 / (float(n) * dt), "harmonics.auto_fundamental.half_span_hz"
    )
    f_lo = max(f_coarse - half_span, 0.25 * bin_hz)
    f_hi = min(f_coarse + half_span, nyquist_hz * (1.0 - 1e-9))
    if f_hi <= f_lo:
        estimate = min(max(f_coarse, 0.25 * bin_hz), nyquist_hz * (1.0 - 1e-9))
    else:
        estimate = _maximize_dft_magnitude(windowed, f_lo, f_hi, dt)
    estimate = _require_finite_derived(estimate, "harmonics.auto_fundamental.estimate_hz")
    return estimate, "auto_fft_peak", None


def _fourier_coefficients(
    t_win: Sequence[float],
    y_ac: Sequence[float],
    dt: float,
    f0: float,
    k_max: int,
    t_ref: float,
) -> list[tuple[float, float]]:
    """Trapezoidal Fourier coefficients (a_k, b_k) for k=1..k_max of the mean-removed signal."""
    n = len(y_ac)
    duration = _require_finite_derived(t_win[-1] - t_win[0], "harmonics.duration_s")
    factor = _require_finite_derived(2.0 * (dt / duration), "harmonics.fourier_factor")
    coefficients: list[tuple[float, float]] = []
    for k in range(1, k_max + 1):
        omega = _require_finite_derived(
            2.0 * math.pi * float(k) * f0, f"harmonics[{k}].omega_rad_s"
        )
        sum_cos = 0.0
        sum_sin = 0.0
        for index in range(n):
            weight = 0.5 if (index == 0 or index == n - 1) else 1.0
            phase = omega * (t_win[index] - t_ref)
            if not math.isfinite(phase):
                raise WaveformValidationError(
                    f"harmonics[{k}] Fourier phase overflowed at sample {index}"
                )
            value = weight * y_ac[index]
            sum_cos += value * math.cos(phase)
            sum_sin += value * math.sin(phase)
        if not (math.isfinite(sum_cos) and math.isfinite(sum_sin)):
            raise WaveformValidationError(
                f"harmonics[{k}] Fourier accumulation overflowed the finite float range"
            )
        a_k = _require_finite_derived(factor * sum_cos, f"harmonics[{k}].cosine_coefficient")
        b_k = _require_finite_derived(factor * sum_sin, f"harmonics[{k}].sine_coefficient")
        coefficients.append((a_k, b_k))
    return coefficients


def _harmonics_skeleton(
    *,
    max_harmonic: int,
    coherence_tol: float,
    duration_s: float | None,
    sample_rate_hz: float | None,
    nyquist_hz: float | None,
    uniformity_rel_tol: float,
    include_fundamental_phase: bool = False,
) -> dict[str, Any]:
    out = {
        "available": False,
        "thd": None,
        "thd_percent": None,
        "thd_definition": THD_DEFINITION,
        "fundamental_hz": None,
        "fundamental_source": None,
        "fundamental_estimation": None,
        "fundamental_amplitude": None,
        "fundamental_amplitude_rms": None,
        "dc_component": None,
        "harmonics": [],
        "harmonics_requested_max_order": max_harmonic,
        "harmonics_evaluated_max_order": None,
        "thd_bandwidth_hz": None,
        "nyquist_hz": nyquist_hz,
        "sample_rate_hz": sample_rate_hz,
        "duration_s": duration_s,
        "periods_in_window": None,
        "coherent_sampling": None,
        "coherence_tolerance_cycles": coherence_tol,
        "uniformity_rel_tol": uniformity_rel_tol,
        "phase_reference": "start of analysis window",
        "phase_convention": "y_k(t) ~ A_k * cos(2*pi*k*f0*(t - t_start) - phase_rad); phase_rad = atan2(b_k, a_k)",
        "reason": None,
        "warnings": [],
    }
    if include_fundamental_phase:
        out["fundamental_phase_rad"] = None
    return out


def _compute_harmonics_core(
    t_win: list[float],
    y_win: list[float],
    *,
    fundamental_hz: float | None,
    max_harmonic: int,
    coherence_tol: float,
    uniformity_rel_tol: float,
    include_fundamental_phase: bool = False,
) -> dict[str, Any]:
    n = len(t_win)
    duration = _require_finite_derived(t_win[-1] - t_win[0], "harmonics.duration_s")
    try:
        diffs = [t_win[index + 1] - t_win[index] for index in range(n - 1)]
    except (OverflowError, ValueError) as exc:
        raise WaveformValidationError(f"harmonics time differences failed: {exc}") from exc
    for index, diff in enumerate(diffs):
        if not math.isfinite(diff) or diff <= 0.0:
            raise WaveformValidationError(
                f"harmonics time interval {index}->{index + 1} is not a finite positive "
                f"difference ({diff!r})"
            )
    dt_mean = _require_finite_derived(
        duration / float(n - 1), "harmonics.dt_mean_s"
    )
    if not (dt_mean > 0.0):
        raise WaveformValidationError("harmonics dt_mean_s must be > 0")
    max_deviation = max(abs(diff - dt_mean) for diff in diffs)
    rel_deviation = _require_finite_derived(
        max_deviation / dt_mean, "harmonics.dt_rel_deviation_max"
    )
    is_uniform = rel_deviation <= uniformity_rel_tol
    sample_rate = _require_finite_derived(1.0 / dt_mean, "harmonics.sample_rate_hz")
    nyquist = _require_finite_derived(0.5 * sample_rate, "harmonics.nyquist_hz")
    out = _harmonics_skeleton(
        max_harmonic=max_harmonic,
        coherence_tol=coherence_tol,
        duration_s=duration,
        sample_rate_hz=sample_rate,
        nyquist_hz=nyquist,
        uniformity_rel_tol=uniformity_rel_tol,
        include_fundamental_phase=include_fundamental_phase,
    )
    if fundamental_hz is not None:
        out["fundamental_hz"] = fundamental_hz
        out["fundamental_source"] = "user"
        out["fundamental_estimation"] = "caller-supplied fundamental frequency (not evaluated)"
    if n < MIN_HARMONIC_SAMPLES:
        out["reason"] = "too_few_samples"
        out["warnings"] = [
            f"harmonic/THD analysis requires at least {MIN_HARMONIC_SAMPLES} samples (got {n})"
        ]
        return out
    if not is_uniform:
        out["reason"] = "non_uniform_time_grid"
        out["warnings"] = [
            "harmonic/THD analysis requires a uniform time grid "
            f"(max relative dt deviation {rel_deviation:.3g} > tolerance {uniformity_rel_tol:.3g})"
        ]
        return out

    warnings: list[str] = []
    if fundamental_hz is None:
        estimate, source, error = _auto_fundamental(y_win, dt_mean, nyquist)
        if error is not None or estimate is None:
            out["reason"] = error or "fundamental_not_found"
            out["warnings"] = [f"automatic fundamental search failed: {out['reason']}"]
            return out
        f0 = estimate
        fundamental_source = source
        estimation = (
            "Hann-windowed, zero-padded radix-2 FFT magnitude peak (DC removed) followed by "
            "golden-section maximisation of the windowed single-frequency DFT magnitude within "
            "+/-2/(N*dt) of the peak"
        )
    else:
        f0 = fundamental_hz
        fundamental_source = "user"
        estimation = "caller-supplied fundamental frequency"
    out["fundamental_hz"] = f0
    out["fundamental_source"] = fundamental_source
    out["fundamental_estimation"] = estimation

    if not (f0 > 0.0 and f0 < nyquist):
        out["reason"] = "fundamental_not_below_nyquist"
        out["warnings"] = [
            f"fundamental_hz={f0:.6g} Hz is not below Nyquist ({nyquist:.6g} Hz; mean dt "
            f"{dt_mean:.6g} s); harmonic/THD analysis refused"
        ]
        return out

    periods = _require_finite_derived(duration * f0, "harmonics.periods_in_window")
    out["periods_in_window"] = periods
    if periods < 1.0 - 1e-9:
        out["reason"] = "fewer_than_one_period"
        out["warnings"] = [
            f"analysis window contains only {periods:.4g} fundamental periods (< 1); "
            "harmonic/THD analysis refused"
        ]
        return out

    try:
        n_cycles = round(periods)
        deviation_cycles = abs(periods - n_cycles)
    except (OverflowError, ValueError) as exc:
        raise WaveformValidationError(
            f"harmonics period count exceeds the safe numeric range: {exc}"
        ) from exc
    coherent = _require_finite_derived(
        float(deviation_cycles), "harmonics.period_deviation_cycles"
    ) <= coherence_tol
    out["coherent_sampling"] = coherent
    if not coherent:
        warnings.append(
            f"non_integer_periods: window holds {periods:.6g} fundamental periods (nearest integer "
            f"{n_cycles}); rectangular-window Fourier projection leaks between harmonics, THD is "
            "set to None (re-analyze over an integer-period window)"
        )

    dc = _require_finite_derived(
        _trapz_slice(y_win, t_win, 0, n) / duration, "harmonics.dc_component"
    )
    y_ac: list[float] = []
    for index, value in enumerate(y_win):
        ac_value = value - dc
        if not math.isfinite(ac_value):
            raise WaveformValidationError(
                f"harmonics mean removal overflowed at sample {index}"
            )
        y_ac.append(ac_value)
    ac_squares: list[float] = []
    for index, value in enumerate(y_ac):
        square = value * value
        if not math.isfinite(square):
            raise WaveformValidationError(
                f"harmonics AC sample square is not finite at sample {index}; magnitude exceeds "
                "the safe numeric range"
            )
        ac_squares.append(square)
    rms_ac = _require_finite_derived(
        math.sqrt(
            max(0.0, _trapz_slice(ac_squares, t_win, 0, n) / duration)
        ),
        "harmonics.rms_ac",
    )
    out["dc_component"] = dc

    ratio = _require_finite_derived(nyquist / f0, "harmonics.nyquist_to_fundamental_ratio")
    try:
        ratio_int = round(ratio)
        ratio_deviation = abs(ratio - ratio_int)
    except (OverflowError, ValueError) as exc:
        raise WaveformValidationError(
            f"harmonics Nyquist ratio exceeds the safe numeric range: {exc}"
        ) from exc
    if ratio_deviation <= 1e-9 * max(1.0, ratio):
        k_nyquist = ratio_int - 1
    else:
        k_nyquist = int(math.floor(ratio))
    k_eval = min(max_harmonic, k_nyquist)
    if k_eval < 1:
        out["reason"] = "fundamental_not_below_nyquist"
        out["warnings"] = warnings + [
            f"no harmonic of {f0:.6g} Hz lies strictly below Nyquist ({nyquist:.6g} Hz)"
        ]
        return out
    max_harmonic_frequency_hz = _require_finite_derived(
        float(k_eval) * f0, "harmonics.max_evaluated_frequency_hz"
    )

    coefficients = _fourier_coefficients(t_win, y_ac, dt_mean, f0, k_eval, t_win[0])
    a1, b1 = coefficients[0]
    amplitude_1 = _require_finite_derived(
        math.hypot(a1, b1), "harmonics.fundamental_amplitude"
    )
    out["fundamental_amplitude"] = amplitude_1
    out["fundamental_amplitude_rms"] = _require_finite_derived(
        amplitude_1 / math.sqrt(2.0), "harmonics.fundamental_amplitude_rms"
    )
    out["harmonics_evaluated_max_order"] = k_eval
    negligible_fundamental = (
        amplitude_1 <= FUNDAMENTAL_MIN_RELATIVE_AMPLITUDE * rms_ac or amplitude_1 <= 1e-15
    )
    if include_fundamental_phase:
        out["fundamental_phase_rad"] = (
            None if negligible_fundamental else math.atan2(b1, a1)
        )

    if negligible_fundamental:
        harmonics = []
        for k in range(2, k_eval + 1):
            a_k, b_k = coefficients[k - 1]
            amp = _require_finite_derived(
                math.hypot(a_k, b_k), f"harmonics[{k}].amplitude"
            )
            harmonics.append(
                {
                    "order": k,
                    "frequency_hz": _require_finite_derived(
                        float(k) * f0, f"harmonics[{k}].frequency_hz"
                    ),
                    "amplitude": amp,
                    "amplitude_rms": _require_finite_derived(
                        amp / math.sqrt(2.0), f"harmonics[{k}].amplitude_rms"
                    ),
                    "relative_to_fundamental": None,
                    "phase_rad": math.atan2(b_k, a_k) if amp > 0.0 else 0.0,
                }
            )
        out["available"] = True
        out["harmonics"] = harmonics
        out["reason"] = "fundamental_amplitude_near_zero"
        out["warnings"] = warnings + [
            f"fundamental amplitude ({amplitude_1:.3g}) is negligible relative to AC RMS "
            f"({rms_ac:.3g}); THD is undefined"
        ]
        return out

    harmonics = []
    harmonic_squares = 0.0
    for k in range(2, k_eval + 1):
        a_k, b_k = coefficients[k - 1]
        amp = _require_finite_derived(
            math.hypot(a_k, b_k), f"harmonics[{k}].amplitude"
        )
        square = amp * amp
        if not math.isfinite(square):
            raise WaveformValidationError(
                f"harmonics[{k}] amplitude square is not finite; THD cannot be computed safely"
            )
        harmonic_squares += square
        if not math.isfinite(harmonic_squares):
            raise WaveformValidationError(
                "harmonics THD sum of squares overflowed the finite float range"
            )
        harmonics.append(
            {
                "order": k,
                "frequency_hz": _require_finite_derived(
                    float(k) * f0, f"harmonics[{k}].frequency_hz"
                ),
                "amplitude": amp,
                "amplitude_rms": _require_finite_derived(
                    amp / math.sqrt(2.0), f"harmonics[{k}].amplitude_rms"
                ),
                "relative_to_fundamental": _require_finite_derived(
                    amp / amplitude_1, f"harmonics[{k}].relative_to_fundamental"
                ),
                "phase_rad": math.atan2(b_k, a_k) if amp > 0.0 else 0.0,
            }
        )
    out["harmonics"] = harmonics
    out["available"] = True
    if k_eval < 2:
        out["reason"] = "nyquist_below_second_harmonic"
        out["warnings"] = warnings + [
            f"only the fundamental lies below Nyquist (f0={f0:.6g} Hz, Nyquist={nyquist:.6g} Hz); "
            "THD needs at least the 2nd harmonic"
        ]
        return out
    if k_eval < max_harmonic:
        warnings.append(
            f"THD band limited by Nyquist: harmonics 2..{k_eval} evaluated (bandwidth "
            f"{max_harmonic_frequency_hz:.6g} Hz, Nyquist {nyquist:.6g} Hz, requested max_harmonic {max_harmonic})"
        )
    if max_harmonic_frequency_hz > 0.5 * nyquist:
        warnings.append(
            f"near-Nyquist harmonics: highest evaluated harmonic {max_harmonic_frequency_hz:.6g} Hz exceeds "
            f"half the Nyquist frequency ({0.5 * nyquist:.6g} Hz = fs/4, fewer than 4 samples per "
            "period); trapezoidal projection of near-Nyquist harmonics is poorly resolved"
        )
    if not coherent:
        out["reason"] = "non_integer_periods"
        out["warnings"] = warnings
        return out

    thd = _require_finite_derived(
        math.sqrt(harmonic_squares) / amplitude_1, "harmonics.thd"
    )
    out["thd"] = thd
    out["thd_percent"] = _require_finite_derived(thd * 100.0, "harmonics.thd_percent")
    out["thd_bandwidth_hz"] = max_harmonic_frequency_hz
    out["warnings"] = warnings
    return out


def compute_harmonics(
    time: Sequence[float],
    signal: Sequence[float],
    *,
    fundamental_hz: float | None = None,
    max_harmonic: int = DEFAULT_MAX_HARMONIC,
    steady_state_window_s: tuple[float, float] | None = None,
    drop_initial_fraction: float = 0.0,
    coherence_tol: float = DEFAULT_COHERENCE_TOL,
    uniformity_rel_tol: float = DEFAULT_UNIFORMITY_REL_TOL,
    max_samples: int = DEFAULT_MAX_SAMPLES,
    include_fundamental_phase: bool = False,
) -> dict[str, Any]:
    """Harmonic amplitudes and THD for a uniformly sampled signal.

    Never raises for insufficient sampling quality: returns ``available=False`` or
    ``thd=None`` together with a ``reason`` and ``warnings``.  Invalid inputs (non-finite,
    non-monotonic time, length mismatch, negative/zero ``fundamental_hz``, bad
    ``max_harmonic``) raise :class:`WaveformValidationError`.  With
    ``include_fundamental_phase=True`` the result adds ``fundamental_phase_rad`` (same
    convention as the per-harmonic ``phase_rad``; ``None`` when the fundamental is
    unavailable or negligible).  Default output keys are unchanged.
    """
    limit = _require_positive_int(max_samples, "max_samples", 2, MAX_SAMPLES_LIMIT)
    max_order = _require_positive_int(max_harmonic, "max_harmonic", 2, MAX_HARMONIC_LIMIT)
    f_user = _validate_optional_positive_frequency(fundamental_hz, "fundamental_hz")
    tol_coh = _validate_coherence_tol(coherence_tol)
    tol_uni = _validate_uniformity_tol(uniformity_rel_tol)
    if not (math.isfinite(tol_uni) and tol_uni > 0):
        raise WaveformValidationError("uniformity_rel_tol must be finite and > 0")
    if not isinstance(include_fundamental_phase, bool):
        raise WaveformValidationError(
            "include_fundamental_phase must be a bool "
            f"(got {type(include_fundamental_phase).__name__}: {include_fundamental_phase!r})"
        )
    t = _validate_time(time, limit, tol_uni)
    y = _coerce_series(signal, "signal", max_len=limit)
    if len(y) != len(t):
        raise WaveformValidationError(
            f"signal length ({len(y)}) does not match time length ({len(t)})"
        )
    start_index, end_index, _info = _select_window_indices(t, steady_state_window_s, drop_initial_fraction)
    return _compute_harmonics_core(
        t[start_index:end_index],
        y[start_index:end_index],
        fundamental_hz=f_user,
        max_harmonic=max_order,
        coherence_tol=tol_coh,
        uniformity_rel_tol=tol_uni,
        include_fundamental_phase=include_fundamental_phase,
    )


# ---------------------------------------------------------------------------
# Signal statistics and trapezoidal power/energy
# ---------------------------------------------------------------------------


def _signal_stats(t_win: list[float], y_win: list[float]) -> dict[str, Any]:
    n = len(y_win)
    duration = _require_finite_derived(t_win[-1] - t_win[0], "signal.duration_s")
    if not (duration > 0.0):
        raise WaveformValidationError("signal analysis window duration must be > 0")
    mean = _require_finite_derived(
        _trapz_slice(y_win, t_win, 0, n) / duration, "signal.mean"
    )
    squares: list[float] = []
    for index, value in enumerate(y_win):
        square = value * value
        if not math.isfinite(square):
            raise WaveformValidationError(
                f"signal sample square is not finite at window index {index} (value={value!r}); "
                "signal magnitude exceeds the safe numeric range"
            )
        squares.append(square)
    rms = _require_finite_derived(
        math.sqrt(max(0.0, _trapz_slice(squares, t_win, 0, n) / duration)),
        "signal.rms",
    )
    y_min = min(y_win)
    y_max = max(y_win)
    peak_to_peak = _require_finite_derived(y_max - y_min, "signal.peak_to_peak")
    return {
        "sample_count": n,
        "mean": mean,
        "dc_offset": mean,
        "rms": rms,
        "min": y_min,
        "max": y_max,
        "peak_to_peak": peak_to_peak,
        "first": y_win[0],
        "last": y_win[-1],
    }


def _power_energy_from_slices(
    t_win: list[float],
    v_win: list[float],
    i_win: list[float],
    *,
    voltage_name: str,
    current_name: str,
    period_hz: float | None,
    reference_power: list[float] | None,
    reference_power_label: str | None,
    rel_tol: float,
    coherence_tol: float = DEFAULT_COHERENCE_TOL,
) -> dict[str, Any]:
    n = len(t_win)
    duration = _require_finite_derived(t_win[-1] - t_win[0], "power.duration_s")
    if not (duration > 0.0):
        raise WaveformValidationError("power analysis window duration must be > 0")
    instantaneous: list[float] = []
    for index in range(n):
        product = v_win[index] * i_win[index]
        if not math.isfinite(product):
            raise WaveformValidationError(
                f"instantaneous power v*i is not finite at window index {index}; voltage/current "
                "magnitude exceeds the safe numeric range"
            )
        instantaneous.append(product)
    energy = _trapz_slice(instantaneous, t_win, 0, n)
    average_power = _require_finite_derived(
        energy / duration, "power.average_power_w"
    )

    def _rms_of(series: list[float], label: str) -> float:
        squares: list[float] = []
        for index, value in enumerate(series):
            square = value * value
            if not math.isfinite(square):
                raise WaveformValidationError(
                    f"{label} sample square is not finite at window index {index}; magnitude "
                    "exceeds the safe numeric range"
                )
            squares.append(square)
        return _require_finite_derived(
            math.sqrt(max(0.0, _trapz_slice(squares, t_win, 0, n) / duration)),
            label,
        )

    v_rms = _rms_of(v_win, "power.rms_voltage")
    i_rms = _rms_of(i_win, "power.rms_current")
    apparent = _require_finite_derived(v_rms * i_rms, "power.apparent_power_va")
    if apparent > 0.0:
        power_factor = _require_finite_derived(
            average_power / apparent, "power.power_factor"
        )
    else:
        power_factor = None
    warnings: list[str] = []
    periods = None
    energy_per_cycle = None
    if period_hz is not None:
        periods = _require_finite_derived(
            duration * period_hz, "power.periods_in_window"
        )
        energy_per_cycle = _require_finite_derived(
            average_power / period_hz, "power.energy_per_cycle_j"
        )
        try:
            nearest = round(periods)
            deviation_cycles = abs(periods - nearest)
        except (OverflowError, ValueError) as exc:
            raise WaveformValidationError(
                f"power period count exceeds the safe numeric range: {exc}"
            ) from exc
        if _require_finite_derived(
            float(deviation_cycles), "power.period_deviation_cycles"
        ) > coherence_tol:
            warnings.append(
                f"period_hz={period_hz:.6g} Hz does not give an integer number of cycles in the "
                f"window ({periods:.6g}); energy_per_cycle_j assumes steady-state periodicity"
            )
    consistency = None
    if reference_power is not None:
        reference_energy = _trapz_slice(reference_power, t_win, 0, n)
        difference = _require_finite_derived(
            energy - reference_energy, "power.consistency_check.energy_difference_j"
        )
        denominator = max(abs(energy), abs(reference_energy))
        relative_difference = (
            0.0
            if denominator == 0.0
            else _require_finite_derived(
                abs(difference) / denominator,
                "power.consistency_check.relative_difference",
            )
        )
        within_tolerance = relative_difference <= rel_tol
        consistency = {
            "check": "trapezoidal_integral_agreement_v_times_i_vs_reference_power",
            "reference_power_signal": reference_power_label or "reference_power",
            "reference_power_energy_j": reference_energy,
            "reference_average_power_w": _require_finite_derived(
                reference_energy / duration,
                "power.consistency_check.reference_average_power_w",
            ),
            "energy_difference_j": difference,
            "relative_difference": relative_difference,
            "rel_tol": rel_tol,
            "within_tolerance": within_tolerance,
            "note": (
                "numerical trace-integral consistency only; NOT a physical energy-balance, "
                "loss or efficiency verification"
            ),
        }
        if not within_tolerance:
            warnings.append(
                f"reference power integral differs from trapezoidal v*i energy by "
                f"{relative_difference:.6g} relative (tolerance {rel_tol:.6g}); numerical "
                "inconsistency, not a physical energy-balance verdict"
            )
    return {
        "voltage_signal": voltage_name,
        "current_signal": current_name,
        "sample_count": n,
        "duration_s": duration,
        "t_start_s": t_win[0],
        "t_end_s": t_win[-1],
        "energy_j": energy,
        "average_power_w": average_power,
        "rms_voltage": v_rms,
        "rms_current": i_rms,
        "apparent_power_va": apparent,
        "power_factor": power_factor,
        "instantaneous_power_min_w": min(instantaneous),
        "instantaneous_power_max_w": max(instantaneous),
        "period_hz": period_hz,
        "periods_in_window": periods,
        "energy_per_cycle_j": energy_per_cycle,
        "integration_method": "trapezoidal_time_weighted",
        "consistency_check": consistency,
        "warnings": warnings,
    }


def compute_power_energy(
    time: Sequence[float],
    voltage: Sequence[float],
    current: Sequence[float],
    *,
    voltage_name: str = "voltage",
    current_name: str = "current",
    steady_state_window_s: tuple[float, float] | None = None,
    drop_initial_fraction: float = 0.0,
    period_hz: float | None = None,
    reference_power: Sequence[float] | None = None,
    rel_tol: float = DEFAULT_POWER_REL_TOL,
    uniformity_rel_tol: float = DEFAULT_UNIFORMITY_REL_TOL,
    max_samples: int = DEFAULT_MAX_SAMPLES,
    coherence_tol: float = DEFAULT_COHERENCE_TOL,
) -> dict[str, Any]:
    """Trapezoidal ``v*i`` energy and average power (plus optional reference-power check)."""
    limit = _require_positive_int(max_samples, "max_samples", 2, MAX_SAMPLES_LIMIT)
    tol_uni = _validate_uniformity_tol(uniformity_rel_tol)
    if not (math.isfinite(tol_uni) and tol_uni > 0):
        raise WaveformValidationError("uniformity_rel_tol must be finite and > 0")
    tol_rel = _validate_power_rel_tol(rel_tol)
    tol_coh = _validate_coherence_tol(coherence_tol)
    f_period = _validate_optional_positive_frequency(period_hz, "period_hz")
    t = _validate_time(time, limit, tol_uni)
    v = _coerce_series(voltage, "voltage", max_len=limit)
    i = _coerce_series(current, "current", max_len=limit)
    if len(v) != len(t) or len(i) != len(t):
        raise WaveformValidationError(
            f"voltage/current lengths ({len(v)}/{len(i)}) must match time length ({len(t)})"
        )
    ref = None
    if reference_power is not None:
        ref = _coerce_series(reference_power, "reference_power", max_len=limit)
        if len(ref) != len(t):
            raise WaveformValidationError(
                f"reference_power length ({len(ref)}) does not match time length ({len(t)})"
            )
    start_index, end_index, window_info = _select_window_indices(t, steady_state_window_s, drop_initial_fraction)
    t_win = t[start_index:end_index]
    out = _power_energy_from_slices(
        t_win,
        v[start_index:end_index],
        i[start_index:end_index],
        voltage_name=str(voltage_name),
        current_name=str(current_name),
        period_hz=f_period,
        reference_power=ref[start_index:end_index] if ref is not None else None,
        reference_power_label="reference_power" if ref is not None else None,
        rel_tol=tol_rel,
        coherence_tol=tol_coh,
    )
    out["analysis_window"] = window_info
    _assert_finite_tree(out, "power document")
    return out


# ---------------------------------------------------------------------------
# Core analysis pipeline
# ---------------------------------------------------------------------------


def _analyze(
    time: Any,
    signal_map: Mapping[str, Any],
    *,
    status: str,
    source: dict[str, Any],
    extra_warnings: Sequence[str] = (),
    extra_checks: Sequence[str] = (),
    steady_state_window_s: Any = None,
    drop_initial_fraction: Any = 0.0,
    harmonics: bool = True,
    fundamental_hz: Any = None,
    max_harmonic: Any = DEFAULT_MAX_HARMONIC,
    coherence_tol: Any = DEFAULT_COHERENCE_TOL,
    uniformity_rel_tol: Any = DEFAULT_UNIFORMITY_REL_TOL,
    power_pair: Any = None,
    period_hz: Any = None,
    reference_power: Any = None,
    power_rel_tol: Any = DEFAULT_POWER_REL_TOL,
    max_samples: Any = DEFAULT_MAX_SAMPLES,
    max_signals: Any = DEFAULT_MAX_SIGNALS,
    include_fundamental_phase: Any = False,
) -> dict[str, Any]:
    if status not in STATUS_NOTES:
        raise WaveformValidationError(f"unknown analysis status: {status!r}")
    limit = _require_positive_int(max_samples, "max_samples", 2, MAX_SAMPLES_LIMIT)
    signal_limit = _require_positive_int(max_signals, "max_signals", 1, MAX_SIGNALS_LIMIT)
    max_order = _require_positive_int(max_harmonic, "max_harmonic", 2, MAX_HARMONIC_LIMIT)
    f_user = _validate_optional_positive_frequency(fundamental_hz, "fundamental_hz")
    tol_coh = _validate_coherence_tol(coherence_tol)
    tol_uni = _validate_uniformity_tol(uniformity_rel_tol)
    if not (math.isfinite(tol_uni) and tol_uni > 0):
        raise WaveformValidationError("uniformity_rel_tol must be finite and > 0")
    tol_power = _validate_power_rel_tol(power_rel_tol)
    f_period = _validate_optional_positive_frequency(period_hz, "period_hz")
    if not isinstance(harmonics, bool):
        raise WaveformValidationError(f"harmonics must be a bool (got {type(harmonics).__name__}: {harmonics!r})")
    if not isinstance(include_fundamental_phase, bool):
        raise WaveformValidationError(
            "include_fundamental_phase must be a bool "
            f"(got {type(include_fundamental_phase).__name__}: {include_fundamental_phase!r})"
        )
    harmonics_flag = harmonics
    phase_flag = include_fundamental_phase

    pair: tuple[str, str] | None = None
    if power_pair is not None:
        if isinstance(power_pair, (str, bytes, bytearray, Mapping)):
            raise WaveformValidationError("power_pair must be a (voltage_signal, current_signal) name pair")
        try:
            pair_items = list(power_pair)
        except TypeError as exc:
            raise WaveformValidationError("power_pair must be a (voltage_signal, current_signal) name pair") from exc
        if len(pair_items) != 2 or not all(isinstance(item, str) and item.strip() for item in pair_items):
            raise WaveformValidationError("power_pair must contain exactly two non-empty signal names")
        pair = (pair_items[0], pair_items[1])
    if f_period is not None and pair is None:
        raise WaveformValidationError("period_hz is only used together with power_pair")
    if reference_power is not None and pair is None:
        raise WaveformValidationError("reference_power is only used together with power_pair")

    t = _validate_time(time, limit, tol_uni)
    time_stats = _time_stats_from_valid(t, tol_uni)

    if not isinstance(signal_map, Mapping):
        raise WaveformValidationError("signals must be a mapping of signal name -> 1-D numeric sequence")
    if not signal_map:
        raise WaveformValidationError("signals mapping is empty")
    if len(signal_map) > signal_limit:
        raise WaveformValidationError(
            f"{len(signal_map)} signals exceed the configured limit of {signal_limit}"
        )
    signals: dict[str, list[float]] = {}
    for name, raw_values in signal_map.items():
        if not isinstance(name, str) or not name.strip():
            raise WaveformValidationError(f"signal names must be non-empty strings (got {name!r})")
        values = _coerce_series(raw_values, f"signals[{name!r}]", max_len=limit)
        if len(values) != len(t):
            raise WaveformValidationError(
                f"signal {name!r} length ({len(values)}) does not match time length ({len(t)})"
            )
        signals[name] = values

    if pair is not None:
        for member in pair:
            if member not in signals:
                raise WaveformValidationError(
                    f"power_pair references unknown signal {member!r}; available: {sorted(signals)}"
                )

    reference_values: list[float] | None = None
    reference_label: str | None = None
    if reference_power is not None:
        if isinstance(reference_power, str):
            if reference_power not in signals:
                raise WaveformValidationError(
                    f"reference_power names unknown signal {reference_power!r}; available: {sorted(signals)}"
                )
            reference_values = signals[reference_power]
            reference_label = reference_power
        else:
            reference_values = _coerce_series(reference_power, "reference_power", max_len=limit)
            if len(reference_values) != len(t):
                raise WaveformValidationError(
                    f"reference_power length ({len(reference_values)}) does not match time length ({len(t)})"
                )
            reference_label = "reference_power"

    start_index, end_index, window_info = _select_window_indices(t, steady_state_window_s, drop_initial_fraction)
    t_win = t[start_index:end_index]
    dynamic_warnings: list[str] = list(extra_warnings)
    signals_out: dict[str, Any] = {}
    for name, values in signals.items():
        y_win = values[start_index:end_index]
        entry = _signal_stats(t_win, y_win)
        harm = None
        if harmonics_flag:
            harm = _compute_harmonics_core(
                t_win,
                y_win,
                fundamental_hz=f_user,
                max_harmonic=max_order,
                coherence_tol=tol_coh,
                uniformity_rel_tol=tol_uni,
                include_fundamental_phase=phase_flag,
            )
            for warning in harm["warnings"]:
                dynamic_warnings.append(f"signal '{name}': {warning}")
            if harm["thd"] is None and harm["reason"]:
                dynamic_warnings.append(f"signal '{name}': THD not available (reason={harm['reason']})")
        entry["harmonics"] = harm
        signals_out[name] = entry

    power_out = None
    if pair is not None:
        v_name, i_name = pair
        power_out = _power_energy_from_slices(
            t_win,
            signals[v_name][start_index:end_index],
            signals[i_name][start_index:end_index],
            voltage_name=v_name,
            current_name=i_name,
            period_hz=f_period,
            reference_power=reference_values[start_index:end_index] if reference_values is not None else None,
            reference_power_label=reference_label,
            rel_tol=tol_power,
            coherence_tol=tol_coh,
        )
        if v_name == i_name:
            dynamic_warnings.append(
                f"power '{v_name}'*'{i_name}': identical voltage and current signal name; the "
                "product is a squared-trace numerical check, not a voltage-current power pairing"
            )
        for warning in power_out["warnings"]:
            dynamic_warnings.append(f"power '{v_name}'*'{i_name}': {warning}")

    status_note = STATUS_NOTES[status]
    checks = [
        "time_non_empty",
        "time_at_least_two_samples",
        "time_finite",
        "time_strictly_increasing",
        "signals_non_empty",
        "signals_finite",
        "signal_lengths_match_time",
        "sample_count_within_limit",
        "signal_count_within_limit",
        "analysis_window_valid",
    ]
    if harmonics_flag:
        checks.append("harmonics_uniform_grid_and_nyquist_checked")
    if pair is not None:
        checks.append("power_pair_energy_and_reference_check")
    checks.extend(extra_checks)

    doc = {
        "schema_version": MODULE_SCHEMA_VERSION,
        "status": status,
        "status_note": status_note,
        "analysis_kind": "offline_waveform_statistics_harmonics_and_trapezoidal_energy_check",
        "waveform_parsed": True,
        "time": time_stats,
        "analysis_window": window_info,
        "signals": signals_out,
        "power": power_out,
        "source": dict(source),
        "summary": None,
        "consistency": None,
        "validation": {
            "input_contract_passed": True,
            "checks_passed": checks,
            "max_samples": limit,
            "max_signals": signal_limit,
        },
        "limits": list(LIMITATIONS),
        "warnings": [status_note] + dynamic_warnings + list(LIMITATIONS),
    }
    _assert_finite_tree(doc, "analysis document")
    return doc


def analyze_waveform(
    time: Sequence[float],
    signals: Sequence[float] | Mapping[str, Sequence[float]] | None = None,
    *,
    signal_name: str = "signal_1",
    steady_state_window_s: tuple[float, float] | None = None,
    drop_initial_fraction: float = 0.0,
    harmonics: bool = True,
    fundamental_hz: float | None = None,
    max_harmonic: int = DEFAULT_MAX_HARMONIC,
    coherence_tol: float = DEFAULT_COHERENCE_TOL,
    uniformity_rel_tol: float = DEFAULT_UNIFORMITY_REL_TOL,
    power_pair: tuple[str, str] | None = None,
    period_hz: float | None = None,
    reference_power: Sequence[float] | str | None = None,
    power_rel_tol: float = DEFAULT_POWER_REL_TOL,
    max_samples: int = DEFAULT_MAX_SAMPLES,
    max_signals: int = DEFAULT_MAX_SIGNALS,
    include_fundamental_phase: bool = False,
) -> dict[str, Any]:
    """Analyze caller-supplied in-memory waveforms (status is always ``SYNTHETIC_ONLY``).

    ``signals`` is either one 1-D sequence (named ``signal_name``) or a mapping
    ``{name: 1-D sequence}``.  Invalid input raises :class:`WaveformValidationError`.
    ``include_fundamental_phase=True`` opts into the extra harmonics field
    ``fundamental_phase_rad``; default output keys match the V0.1.6 contract.
    """
    if signals is None:
        raise WaveformValidationError("signals must be provided (a 1-D sequence or a mapping name -> sequence)")
    if isinstance(signals, Mapping):
        signal_map: Mapping[str, Any] = signals
    else:
        if not isinstance(signal_name, str) or not signal_name.strip():
            raise WaveformValidationError("signal_name must be a non-empty string")
        signal_map = {signal_name: signals}
    return _analyze(
        time,
        signal_map,
        status=STATUS_SYNTHETIC_ONLY,
        source={"format": "in_memory_arrays", "provenance": "caller_supplied_no_simulation_provenance"},
        steady_state_window_s=steady_state_window_s,
        drop_initial_fraction=drop_initial_fraction,
        harmonics=harmonics,
        fundamental_hz=fundamental_hz,
        max_harmonic=max_harmonic,
        coherence_tol=coherence_tol,
        uniformity_rel_tol=uniformity_rel_tol,
        power_pair=power_pair,
        period_hz=period_hz,
        reference_power=reference_power,
        power_rel_tol=power_rel_tol,
        max_samples=max_samples,
        max_signals=max_signals,
        include_fundamental_phase=include_fundamental_phase,
    )


# ---------------------------------------------------------------------------
# PLECS compact CSV / raw+summary JSON parsers
# ---------------------------------------------------------------------------


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_strict_csv_number(token: str, label: str, raw_cell: str) -> float:
    """Parse a plain decimal/scientific CSV number, rejecting Python-only forms like 1_0."""
    if not token or "_" in token:
        raise WaveformValidationError(f"CSV {label} is not numeric: {raw_cell!r}")
    for character in token:
        if character not in "0123456789+-.eE":
            raise WaveformValidationError(f"CSV {label} is not numeric: {raw_cell!r}")
    try:
        value = float(token)
    except ValueError as exc:
        raise WaveformValidationError(f"CSV {label} is not numeric: {raw_cell!r}") from exc
    if not math.isfinite(value):
        raise WaveformValidationError(f"CSV {label} is not finite: {raw_cell!r}")
    return value


def parse_plecs_waveform_csv_text(
    text: str,
    *,
    source_name: str | None = None,
    steady_state_window_s: tuple[float, float] | None = None,
    drop_initial_fraction: float = 0.0,
    harmonics: bool = True,
    fundamental_hz: float | None = None,
    max_harmonic: int = DEFAULT_MAX_HARMONIC,
    coherence_tol: float = DEFAULT_COHERENCE_TOL,
    uniformity_rel_tol: float = DEFAULT_UNIFORMITY_REL_TOL,
    power_pair: tuple[str, str] | None = None,
    period_hz: float | None = None,
    reference_power: Sequence[float] | str | None = None,
    power_rel_tol: float = DEFAULT_POWER_REL_TOL,
    max_samples: int = DEFAULT_MAX_SAMPLES,
    max_signals: int = DEFAULT_MAX_SIGNALS,
    include_fundamental_phase: bool = False,
) -> dict[str, Any]:
    """Parse the compact waveform CSV written by ``scripts/run_plecs_llc_sim.py``.

    Expected header: ``time_s,signal_1,...,signal_N`` (comma separated, ``.9g`` numbers).
    Numeric cells must be plain decimal/scientific numbers (Python-only forms such as
    ``1_0`` are rejected).  Returns an analysis document with ``status="PARSED_UNVERIFIED"``.
    """
    if not isinstance(text, str):
        raise WaveformValidationError("CSV text must be a string")
    literal_limit = _require_positive_int(max_samples, "max_samples", 2, MAX_SAMPLES_LIMIT)
    signal_limit = _require_positive_int(max_signals, "max_signals", 1, MAX_SIGNALS_LIMIT)
    body = text.lstrip("\ufeff")
    lines = [line for line in body.splitlines() if line.strip() != ""]
    if not lines:
        raise WaveformValidationError("CSV text is empty")
    try:
        rows = list(csv.reader(io.StringIO("\n".join(lines))))
    except csv.Error as exc:
        raise WaveformValidationError(f"CSV parse error: {exc}") from exc
    if not rows:
        raise WaveformValidationError("CSV text is empty")
    header = [cell.lstrip("\ufeff").strip() for cell in rows[0]]
    if len(header) < 2:
        raise WaveformValidationError("CSV header must contain 'time_s' and at least one signal column")
    if header[0] != "time_s":
        raise WaveformValidationError(f"CSV first column must be 'time_s' (got {header[0]!r})")
    names = header[1:]
    if any(not name for name in names):
        raise WaveformValidationError("CSV header contains an empty signal column name")
    if len(set(names)) != len(names):
        raise WaveformValidationError("CSV header contains duplicate signal column names")
    if len(names) > signal_limit:
        raise WaveformValidationError(
            f"CSV has {len(names)} signal columns, exceeding the configured limit of {signal_limit}"
        )
    data_rows = rows[1:]
    if not data_rows:
        raise WaveformValidationError("CSV contains no data rows")
    if len(data_rows) > literal_limit:
        raise WaveformValidationError(
            f"CSV has {len(data_rows)} data rows, exceeding the configured limit of {literal_limit}"
        )
    times: list[float] = []
    columns: list[list[float]] = [[] for _ in names]
    for row_number, row in enumerate(data_rows, start=2):
        if len(row) != len(header):
            raise WaveformValidationError(
                f"CSV row {row_number} has {len(row)} columns; expected {len(header)}"
            )
        parsed: list[float] = []
        for column_index, cell in enumerate(row):
            token = cell.strip()
            value = _parse_strict_csv_number(
                token,
                f"row {row_number} column {header[column_index]!r}",
                cell,
            )
            parsed.append(value)
        times.append(parsed[0])
        for index in range(len(names)):
            columns[index].append(parsed[index + 1])

    signal_map = {name: columns[index] for index, name in enumerate(names)}
    source = {
        "format": "plecs_compact_waveform_csv",
        "parser": "planarmag.solvers.plecs.waveform_analysis",
        "source_name": source_name,
        "path": None,
        "sha256": _sha256_bytes(body.encode("utf-8")),
        "sha256_source": "input_text_utf8",
        "size_bytes": None,
        "row_count": len(data_rows),
        "column_count": len(header),
        "time_column": "time_s",
        "signal_names": list(names),
        "numeric_format_note": (
            "scripts/run_plecs_llc_sim.py writes time and signals with .9g formatting and may "
            "uniformly decimate rows (with a shorter final interval); rounding/decimation are "
            "not undone by this parser"
        ),
    }
    doc = _analyze(
        times,
        signal_map,
        status=STATUS_PARSED_UNVERIFIED,
        source=source,
        extra_warnings=(
            f"parsed PLECS compact waveform CSV ({len(data_rows)} rows, {len(names)} signal columns); "
            "writer rounding/decimation are not reversed",
        ),
        extra_checks=("csv_header_time_s", "csv_rows_rectangular_finite_numeric"),
        steady_state_window_s=steady_state_window_s,
        drop_initial_fraction=drop_initial_fraction,
        harmonics=harmonics,
        fundamental_hz=fundamental_hz,
        max_harmonic=max_harmonic,
        coherence_tol=coherence_tol,
        uniformity_rel_tol=uniformity_rel_tol,
        power_pair=power_pair,
        period_hz=period_hz,
        reference_power=reference_power,
        power_rel_tol=power_rel_tol,
        max_samples=literal_limit,
        max_signals=signal_limit,
        include_fundamental_phase=include_fundamental_phase,
    )
    if not doc["time"]["is_uniform"]:
        doc["warnings"].insert(
            1,
            "non_uniform_time_grid: parsed CSV time column is not uniformly spaced (possible writer "
            "decimation with a shorter final interval or formatting effects); harmonic/THD analysis "
            "requires a uniform grid",
        )
    return doc


def load_plecs_waveform_csv(path: str | Path, **kwargs: Any) -> dict[str, Any]:
    """Read a compact PLECS waveform CSV file from disk and analyze it (read-only)."""
    file_path = Path(path)
    if not file_path.is_file():
        raise WaveformValidationError(f"waveform CSV file not found or not a file: {file_path}")
    try:
        raw = file_path.read_bytes()
    except OSError as exc:
        raise WaveformValidationError(
            f"failed to read waveform CSV {file_path}: {type(exc).__name__}: {exc}"
        ) from exc
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise WaveformValidationError(f"waveform CSV is not valid UTF-8: {exc}") from exc
    doc = parse_plecs_waveform_csv_text(text, source_name=str(file_path), **kwargs)
    doc["source"]["path"] = str(file_path)
    doc["source"]["sha256"] = _sha256_bytes(raw)
    doc["source"]["sha256_source"] = "file_bytes"
    doc["source"]["size_bytes"] = len(raw)
    return doc


def _reject_json_constant(token: str) -> Any:
    raise WaveformValidationError(f"non-finite JSON constant {token!r} is not allowed")


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise WaveformValidationError(
                f"duplicate JSON object key {key!r} is not allowed (the later value would "
                "silently override the earlier value)"
            )
        result[key] = value
    return result


def _json_loads_strict(text: str) -> Any:
    try:
        return json.loads(
            text,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except WaveformValidationError:
        raise
    except Exception as exc:
        raise WaveformValidationError(f"invalid JSON: {type(exc).__name__}: {exc}") from exc


def _strict_json_clone(value: Any, label: str) -> Any:
    try:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False)
        return _json_loads_strict(text)
    except WaveformValidationError:
        raise
    except (TypeError, ValueError) as exc:
        raise WaveformValidationError(f"{label} is not strict JSON-serializable: {exc}") from exc


def _json_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WaveformValidationError(
            f"{label} must be a JSON number (got {type(value).__name__}: {value!r})"
        )
    try:
        number = float(value)
    except OverflowError as exc:
        raise WaveformValidationError(f"{label} is out of finite float range ({value!r})") from exc
    if not math.isfinite(number):
        raise WaveformValidationError(f"{label} is not finite ({value!r})")
    return number


def _normalize_json_waveform(
    payload: Mapping[str, Any], *, max_samples: int, max_signals: int
) -> tuple[list[float], dict[str, list[float]], str]:
    raw_time = payload.get("Time")
    raw_values = payload.get("Values")
    if not isinstance(raw_time, list):
        raise WaveformValidationError("JSON 'Time' must be an array")
    if not isinstance(raw_values, list):
        raise WaveformValidationError("JSON 'Values' must be an array")
    n_time = len(raw_time)
    if n_time > max_samples:
        raise WaveformValidationError(
            f"JSON Time has {n_time} samples, exceeding the configured limit of {max_samples}"
        )
    if n_time < 2:
        raise WaveformValidationError("JSON Time must contain at least 2 samples")
    if not raw_values:
        raise WaveformValidationError("JSON Values is empty")
    times = [_json_number(value, f"Time[{index}]") for index, value in enumerate(raw_time)]

    if all(isinstance(row, list) for row in raw_values):
        widths = {len(row) for row in raw_values}
        if len(widths) != 1:
            raise WaveformValidationError("JSON Values matrix is ragged (rows have different lengths)")
        n_rows = len(raw_values)
        n_cols = len(raw_values[0])
        if n_cols == 0:
            raise WaveformValidationError("JSON Values matrix has zero columns")
        if n_rows == n_time:
            orientation = "rows_time_by_signal"
            if n_cols > max_signals:
                raise WaveformValidationError(
                    f"JSON Values has {n_cols} signals, exceeding limit {max_signals}"
                )
            columns = [
                [_json_number(raw_values[row][col], f"Values[{row}][{col}]") for row in range(n_rows)]
                for col in range(n_cols)
            ]
        elif n_cols == n_time and n_rows != n_time:
            orientation = "columns_time_transposed"
            if n_rows > max_signals:
                raise WaveformValidationError(
                    f"JSON Values has {n_rows} signals, exceeding limit {max_signals}"
                )
            columns = [
                [_json_number(raw_values[row][col], f"Values[{row}][{col}]") for col in range(n_cols)]
                for row in range(n_rows)
            ]
        else:
            raise WaveformValidationError(
                f"JSON Values shape {n_rows}x{n_cols} is incompatible with Time length {n_time}"
            )
    elif all(not isinstance(value, (list, dict)) for value in raw_values):
        if len(raw_values) != n_time:
            raise WaveformValidationError(
                f"flat JSON Values length {len(raw_values)} does not match Time length {n_time}"
            )
        orientation = "single_signal_vector"
        columns = [[_json_number(value, f"Values[{index}]") for index, value in enumerate(raw_values)]]
    else:
        raise WaveformValidationError("JSON Values has unsupported mixed or nested shape")
    signal_map = {f"signal_{index + 1}": columns[index] for index in range(len(columns))}
    return times, signal_map, orientation


def _extract_summary_subset(obj: Mapping[str, Any]) -> dict[str, Any]:
    subset = {key: obj[key] for key in _SUMMARY_KEYS if key in obj}
    return _strict_json_clone(subset, "summary JSON subset")


def _looks_like_summary(obj: Mapping[str, Any]) -> bool:
    schema = obj.get("schema_version")
    if isinstance(schema, str) and schema.startswith("plecs_llc_sim_result_v"):
        return True
    return "result_shape" in obj and "waveform_csv" in obj


def _is_unc_or_device_path(raw_path: str) -> bool:
    stripped = raw_path.strip()
    return stripped.startswith("\\\\") or stripped.startswith("//")


def _is_within_root(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _collect_allowed_csv_roots(
    base_dir: Any, source_name: str | None
) -> tuple[list[Path], list[str]]:
    roots: list[Path] = []
    labels: list[str] = []
    if base_dir is not None:
        try:
            base_candidate = Path(base_dir)
        except (TypeError, OSError, ValueError) as exc:
            raise WaveformValidationError(f"base_dir is not a valid path: {exc}") from exc
        if _is_unc_or_device_path(str(base_candidate)):
            raise WaveformValidationError(
                "UNC/device base_dir paths are not allowed for waveform CSV resolution"
            )
        try:
            root = base_candidate.resolve(strict=False)
        except (OSError, RuntimeError, ValueError) as exc:
            raise WaveformValidationError(
                f"base_dir could not be resolved: {type(exc).__name__}: {exc}"
            ) from exc
        roots.append(root)
        labels.append("base_dir")
    if isinstance(source_name, str) and source_name.strip() and not _is_unc_or_device_path(source_name):
        try:
            source_path = Path(source_name)
        except (OSError, ValueError):
            source_path = None
        if source_path is not None:
            parent = source_path.parent
            if parent != Path(".") and str(parent) not in ("", "."):
                try:
                    root = parent.resolve(strict=False)
                except (OSError, RuntimeError, ValueError) as exc:
                    raise WaveformValidationError(
                        f"source_name parent could not be resolved: {type(exc).__name__}: {exc}"
                    ) from exc
                if all(root != existing for existing in roots):
                    roots.append(root)
                    labels.append("source_name_parent")
    return roots, labels


def _resolve_csv_path_detailed(
    raw_path: str,
    *,
    base_dir: Any,
    source_name: str | None,
    allow_external: bool = False,
    allow_legacy_absolute_no_anchor: bool = False,
) -> dict[str, Any]:
    """Resolve a summary-referenced CSV path inside base_dir/source parent only.

    Relative paths are resolved against each allowed root; absolute paths and
    symlink/junction targets are canonicalized and must stay inside an allowed root
    unless ``allow_external=True`` explicitly opts in. UNC/device paths are always
    rejected. The returned record is plain strict-JSON metadata with the resolution
    result/rejection reason and never contains a Path object.
    """
    record: dict[str, Any] = {
        "requested_path": raw_path if isinstance(raw_path, str) else None,
        "allowed_roots": [],
        "allowed_root_labels": [],
        "allow_external_waveform_csv": bool(allow_external),
        "opt_in_used": False,
        "legacy_unanchored_absolute": False,
        "resolved": False,
        "resolved_path": None,
        "status": "invalid_path",
        "reason": "",
    }
    if not isinstance(raw_path, str) or not raw_path.strip():
        record["status"] = "missing_path"
        record["reason"] = "waveform_csv.path is missing or empty"
        return record
    if "\x00" in raw_path:
        record["status"] = "invalid_path"
        record["reason"] = "waveform_csv.path contains a NUL character"
        return record
    if _is_unc_or_device_path(raw_path):
        record["status"] = "rejected_unc_or_device_path"
        record["reason"] = "UNC/device paths are rejected for summary-referenced waveform CSV files"
        return record
    try:
        roots, labels = _collect_allowed_csv_roots(base_dir, source_name)
    except WaveformValidationError as exc:
        record["status"] = "invalid_allowed_base"
        record["reason"] = str(exc)
        return record
    record["allowed_roots"] = [str(root) for root in roots]
    record["allowed_root_labels"] = labels
    try:
        candidate = Path(raw_path)
    except (OSError, ValueError) as exc:
        record["status"] = "invalid_path"
        record["reason"] = f"waveform_csv.path is not a valid path: {type(exc).__name__}: {exc}"
        return record
    raw_candidates: list[tuple[Path, str]] = []
    if candidate.is_absolute():
        raw_candidates.append((candidate, "absolute_path"))
    else:
        for root, label in zip(roots, labels):
            raw_candidates.append((root / candidate, label))
    saw_outside = False
    saw_not_found = False
    resolution_error: str | None = None
    for raw_candidate, label in raw_candidates:
        try:
            resolved_candidate = raw_candidate.resolve(strict=False)
        except (OSError, RuntimeError, ValueError) as exc:
            resolution_error = f"{type(exc).__name__}: {exc}"
            continue
        if not any(_is_within_root(resolved_candidate, root) for root in roots):
            saw_outside = True
            continue
        try:
            is_file = resolved_candidate.is_file()
        except OSError as exc:
            resolution_error = f"{type(exc).__name__}: {exc}"
            continue
        if is_file:
            record.update(
                {
                    "resolved": True,
                    "resolved_path": str(resolved_candidate),
                    "status": "resolved",
                    "reason": f"resolved to an existing file inside allowed root ({label})",
                }
            )
            return record
        saw_not_found = True
    if allow_external:
        try:
            resolved_external = candidate.resolve(strict=False)
        except (OSError, RuntimeError, ValueError) as exc:
            resolution_error = f"{type(exc).__name__}: {exc}"
            resolved_external = None
        if resolved_external is not None:
            try:
                external_is_file = resolved_external.is_file()
            except OSError as exc:
                external_is_file = False
                resolution_error = f"{type(exc).__name__}: {exc}"
            if external_is_file:
                record.update(
                    {
                        "resolved": True,
                        "resolved_path": str(resolved_external),
                        "status": "resolved_external_opt_in",
                        "opt_in_used": True,
                        "reason": (
                            "resolved outside allowed roots under explicit "
                            "allow_external_waveform_csv=True opt-in"
                        ),
                    }
                )
                return record
            saw_not_found = True
    if roots and saw_outside:
        record["status"] = "rejected_outside_allowed_base"
        record["reason"] = (
            "resolved waveform CSV path lies outside the allowed base_dir/source parent(s); "
            "relative '..', absolute, symlink/junction or drive/root escapes are blocked "
            "(pass allow_external_waveform_csv=True to explicitly opt in)"
        )
        return record
    if (
        allow_legacy_absolute_no_anchor
        and not roots
        and candidate.is_absolute()
        and base_dir is None
        and source_name is None
    ):
        # Legacy compatibility: direct parse_plecs_result_json(dict) calls without any
        # base_dir/source_name anchor historically resolved absolute paths. Keep that
        # case working but flag it explicitly; loader/text/anchored calls stay confined.
        try:
            resolved_legacy = candidate.resolve(strict=False)
            legacy_is_file = resolved_legacy.is_file()
        except (OSError, RuntimeError, ValueError) as exc:
            resolution_error = f"{type(exc).__name__}: {exc}"
            legacy_is_file = False
        if legacy_is_file:
            record.update(
                {
                    "resolved": True,
                    "resolved_path": str(resolved_legacy),
                    "status": "resolved_legacy_absolute_no_base_anchor",
                    "opt_in_used": False,
                    "legacy_unanchored_absolute": True,
                    "reason": (
                        "no base_dir/source_name anchor was provided; legacy absolute-path "
                        "resolution kept for direct API compatibility and flagged as unconfined"
                    ),
                }
            )
            return record
    if not roots:
        record["status"] = "rejected_no_allowed_base"
        record["reason"] = (
            "no allowed base_dir or source_name parent is available; relative waveform CSV paths "
            "are not resolved against the current working directory (provide base_dir or pass "
            "allow_external_waveform_csv=True explicitly)"
        )
        return record
    if saw_not_found:
        record["status"] = "not_found"
        record["reason"] = "no readable regular waveform CSV file was found inside the allowed base"
        return record
    record["status"] = "unresolvable"
    record["reason"] = resolution_error or "waveform CSV path could not be resolved inside the allowed base"
    return record


def _resolve_csv_path(
    raw_path: str,
    *,
    base_dir: Any,
    source_name: str | None,
    allow_external: bool = False,
    allow_legacy_absolute_no_anchor: bool = False,
) -> Path | None:
    """Backward-compatible Path-or-None wrapper around :func:`_resolve_csv_path_detailed`."""
    record = _resolve_csv_path_detailed(
        raw_path,
        base_dir=base_dir,
        source_name=source_name,
        allow_external=allow_external,
        allow_legacy_absolute_no_anchor=allow_legacy_absolute_no_anchor,
    )
    if record["resolved"] and record["resolved_path"]:
        return Path(record["resolved_path"])
    return None


def _summary_csv_consistency(
    summary: Mapping[str, Any], doc: Mapping[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    result_shape = summary.get("result_shape") if isinstance(summary.get("result_shape"), dict) else {}
    waveform_csv = summary.get("waveform_csv") if isinstance(summary.get("waveform_csv"), dict) else {}
    parsed_rows = doc["source"].get("row_count")
    parsed_signal_count = len(doc["signals"])
    parsed_columns = doc["source"].get("column_count")
    parsed_first = doc["time"]["t_start_s"]
    parsed_last = doc["time"]["t_end_s"]
    parsed_csv_sha = doc["source"].get("sha256")
    warnings: list[str] = []

    def _int_value(mapping: Mapping[str, Any], key: str) -> int | None:
        value = mapping.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def _float_value(mapping: Mapping[str, Any], key: str) -> float | None:
        value = mapping.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        try:
            number = float(value)
        except OverflowError:
            return None
        return number if math.isfinite(number) else None

    def _combine(checks: list[bool | None]) -> bool | None:
        available = [item for item in checks if item is not None]
        return all(available) if available else None

    def _close(a: float, b: float) -> bool:
        if not (math.isfinite(a) and math.isfinite(b)):
            return False
        difference = abs(a - b)
        if not math.isfinite(difference):
            return False
        bound = max(1e-12, 1e-6 * max(abs(a), abs(b)))
        return math.isfinite(bound) and difference <= bound

    rows_shape = _int_value(result_shape, "csv_rows")
    rows_csv_meta = _int_value(waveform_csv, "rows")
    rows_check = _combine(
        [None if rows_shape is None else rows_shape == parsed_rows,
         None if rows_csv_meta is None else rows_csv_meta == parsed_rows]
    )
    signals_shape = _int_value(result_shape, "signal_count")
    signal_check = None if signals_shape is None else signals_shape == parsed_signal_count
    columns_meta = _int_value(waveform_csv, "columns")
    column_check = None if columns_meta is None else columns_meta == parsed_columns
    first_summary = _float_value(result_shape, "time_first_s")
    first_check = None if first_summary is None else _close(first_summary, parsed_first)
    last_summary = _float_value(result_shape, "time_last_s")
    last_check = None if last_summary is None else _close(last_summary, parsed_last)
    sha_summary = waveform_csv.get("sha256") if isinstance(waveform_csv.get("sha256"), str) else None
    sha_check = None if sha_summary is None else sha_summary == parsed_csv_sha

    named_checks: dict[str, tuple[bool | None, str]] = {
        "csv_rows_match": (rows_check, f"summary csv_rows={rows_shape}/{rows_csv_meta} vs parsed CSV rows={parsed_rows}"),
        "signal_count_match": (
            signal_check,
            f"summary signal_count={signals_shape} vs parsed CSV signals={parsed_signal_count}",
        ),
        "column_count_match": (
            column_check,
            f"summary columns={columns_meta} vs parsed CSV columns={parsed_columns}",
        ),
        "time_first_match": (
            first_check,
            f"summary time_first_s={first_summary} vs parsed CSV first time={parsed_first}",
        ),
        "time_last_match": (
            last_check,
            f"summary time_last_s={last_summary} vs parsed CSV last time={parsed_last}",
        ),
        "csv_sha256_match": (
            sha_check,
            f"summary waveform_csv.sha256={sha_summary!r} vs parsed CSV sha256={parsed_csv_sha!r}",
        ),
    }
    checks: dict[str, Any] = {
        "note": "metadata cross-checks only; mismatches become warnings and never promote verification status",
        "checks": {},
    }
    available_results: list[bool] = []
    for name, (item, message) in named_checks.items():
        checks["checks"][name] = item
        if item is not None:
            available_results.append(item)
            if item is False:
                warnings.append(f"summary/CSV consistency mismatch: {name} ({message})")
    checks["checks_evaluated"] = len(available_results)
    checks["all_available_checks_match"] = all(available_results) if available_results else None
    return checks, warnings


def _parse_summary_json(
    obj: Mapping[str, Any],
    *,
    source_base: dict[str, Any],
    source_name: str | None,
    base_dir: Any,
    resolve_waveform_csv: bool,
    allow_external_waveform_csv: bool,
    allow_legacy_absolute_no_anchor: bool,
    max_samples: int,
    max_signals: int,
    analysis_options: dict[str, Any],
) -> dict[str, Any]:
    summary = _extract_summary_subset(obj)
    schema_version = obj.get("schema_version")
    verification_status = obj.get("verification_status")
    waveform_csv = obj.get("waveform_csv")
    csv_path_raw = waveform_csv.get("path") if isinstance(waveform_csv, dict) else None
    resolved: Path | None = None
    note: str

    def _base_resolution(status: str, reason: str) -> dict[str, Any]:
        return {
            "requested_path": csv_path_raw if isinstance(csv_path_raw, str) else None,
            "allowed_roots": [],
            "allowed_root_labels": [],
            "allow_external_waveform_csv": bool(allow_external_waveform_csv),
            "opt_in_used": False,
            "legacy_unanchored_absolute": False,
            "resolved": False,
            "resolved_path": None,
            "status": status,
            "reason": reason,
        }

    if not resolve_waveform_csv:
        note = "resolve_waveform_csv=False: the CSV referenced by the summary is not read"
        resolution_record = _base_resolution("not_requested", note)
    elif not isinstance(waveform_csv, dict):
        note = "summary has no waveform_csv mapping; the compact summary JSON does not embed Time/Values"
        resolution_record = _base_resolution("no_waveform_csv_mapping", note)
    elif not isinstance(csv_path_raw, str) or not csv_path_raw.strip():
        note = "summary waveform_csv.path is missing or empty"
        resolution_record = _base_resolution("missing_path", note)
    else:
        resolution_record = _resolve_csv_path_detailed(
            csv_path_raw,
            base_dir=base_dir,
            source_name=source_name,
            allow_external=allow_external_waveform_csv,
            allow_legacy_absolute_no_anchor=allow_legacy_absolute_no_anchor,
        )
        if resolution_record["resolved"] and resolution_record["resolved_path"]:
            resolved = Path(resolution_record["resolved_path"])
        note = (
            f"waveform_csv path is not readable/resolvable: {csv_path_raw!r} "
            f"[{resolution_record['status']}: {resolution_record['reason']}]"
        )

    source = dict(source_base)
    source["format"] = "plecs_compact_result_json_v015_summary_only"
    source["summary_schema_version"] = schema_version
    source["run_id"] = obj.get("run_id")
    source["model_name"] = obj.get("model_name")
    source["source_model_sha256"] = obj.get("source_model_sha256") if isinstance(obj.get("source_model_sha256"), str) else None
    source["simulation_window"] = summary.get("simulation_window")
    source["source_verification_status"] = verification_status

    if resolved is not None:
        csv_doc = load_plecs_waveform_csv(resolved, max_samples=max_samples, max_signals=max_signals, **analysis_options)
        checks, consistency_warnings = _summary_csv_consistency(summary, csv_doc)
        doc = csv_doc
        doc["source"]["format"] = "plecs_compact_result_json_with_resolved_waveform_csv"
        doc["source"]["json_path"] = source_base.get("path")
        doc["source"]["json_sha256"] = source_base.get("sha256")
        doc["source"]["json_sha256_source"] = source_base.get("sha256_source")
        doc["source"]["json_size_bytes"] = source_base.get("size_bytes")
        doc["source"]["json_source_name"] = source_name
        doc["source"]["summary_schema_version"] = schema_version
        doc["source"]["run_id"] = obj.get("run_id")
        doc["source"]["model_name"] = obj.get("model_name")
        doc["source"]["source_model_sha256"] = source["source_model_sha256"]
        doc["source"]["simulation_window"] = summary.get("simulation_window")
        doc["source"]["source_verification_status"] = verification_status
        doc["source"]["resolved_waveform_csv_path"] = str(resolved)
        doc["source"]["waveform_csv_path_resolution"] = resolution_record
        doc["source"]["waveform_csv_metadata_from_summary"] = (
            _strict_json_clone(waveform_csv, "waveform_csv metadata")
            if isinstance(waveform_csv, dict)
            else None
        )
        doc["summary"] = summary
        doc["consistency"] = checks
        doc["validation"]["checks_passed"] = list(doc["validation"]["checks_passed"]) + [
            "json_structure_recognized_as_compact_result_summary",
            "resolved_waveform_csv_loaded",
            "summary_csv_metadata_cross_checked",
        ]
        insert_warnings: list[str] = [
            f"parsed compact PLECS result summary JSON (schema {schema_version!r}, run_id={obj.get('run_id')!r}) "
            "and resolved its waveform CSV; parser status stays PARSED_UNVERIFIED"
        ]
        if resolution_record["legacy_unanchored_absolute"]:
            insert_warnings.append(
                "no base_dir/source_name anchor was provided; absolute waveform_csv.path was "
                "resolved in legacy unconfined mode (use load_plecs_result_json or pass base_dir "
                "for path confinement); parser status stays PARSED_UNVERIFIED"
            )
        if resolution_record["opt_in_used"]:
            insert_warnings.append(
                "external waveform CSV path was resolved only because "
                "allow_external_waveform_csv=True was explicitly passed; parser status stays "
                "PARSED_UNVERIFIED"
            )
        if verification_status not in (None, "UNVERIFIED"):
            insert_warnings.append(
                f"source summary reports verification_status={verification_status!r}; this parser "
                "does not validate or promote that claim (PARSED_UNVERIFIED)"
            )
        insert_warnings.extend(consistency_warnings)
        for offset, warning in enumerate(insert_warnings):
            doc["warnings"].insert(1 + offset, warning)
        _assert_finite_tree(doc, "summary+waveform document")
        return doc

    status_note = STATUS_NOTES[STATUS_PARSED_UNVERIFIED]
    warnings = [status_note, f"waveform_not_parsed: {note}"]
    if verification_status not in (None, "UNVERIFIED"):
        warnings.append(
            f"source summary reports verification_status={verification_status!r}; this parser "
            "does not validate or promote that claim (PARSED_UNVERIFIED)"
        )
    warnings.append(
        "metadata_only: summary per_signal_stats (if present) are writer-reported values and were "
        "not re-computed from waveform samples"
    )
    source["waveform_csv_path_resolution"] = resolution_record
    doc = {
        "schema_version": MODULE_SCHEMA_VERSION,
        "status": STATUS_PARSED_UNVERIFIED,
        "status_note": status_note,
        "analysis_kind": "offline_waveform_statistics_harmonics_and_trapezoidal_energy_check",
        "waveform_parsed": False,
        "time": None,
        "analysis_window": None,
        "signals": {},
        "power": None,
        "source": source,
        "summary": summary,
        "consistency": None,
        "validation": {
            "input_contract_passed": True,
            "checks_passed": [
                "json_structure_recognized_as_compact_result_summary",
                "waveform_not_parsed_metadata_only",
            ],
            "max_samples": max_samples,
            "max_signals": max_signals,
        },
        "limits": list(LIMITATIONS),
        "warnings": warnings + list(LIMITATIONS),
    }
    _assert_finite_tree(doc, "summary metadata-only document")
    return doc


def parse_plecs_result_json(
    data: Any,
    *,
    source_name: str | None = None,
    base_dir: str | Path | None = None,
    resolve_waveform_csv: bool = True,
    steady_state_window_s: tuple[float, float] | None = None,
    drop_initial_fraction: float = 0.0,
    harmonics: bool = True,
    fundamental_hz: float | None = None,
    max_harmonic: int = DEFAULT_MAX_HARMONIC,
    coherence_tol: float = DEFAULT_COHERENCE_TOL,
    uniformity_rel_tol: float = DEFAULT_UNIFORMITY_REL_TOL,
    power_pair: tuple[str, str] | None = None,
    period_hz: float | None = None,
    reference_power: Sequence[float] | str | None = None,
    power_rel_tol: float = DEFAULT_POWER_REL_TOL,
    max_samples: int = DEFAULT_MAX_SAMPLES,
    max_signals: int = DEFAULT_MAX_SIGNALS,
    include_fundamental_phase: bool = False,
    allow_external_waveform_csv: bool = False,
) -> dict[str, Any]:
    """Parse PLECS JSON: raw ``{Time, Values}``, wrapped ``{result: {Time, Values}}`` or
    the compact ``plecs_llc_sim_result_v015`` summary JSON (optionally resolving its CSV).

    Summary-referenced CSV paths are confined to ``base_dir`` (or the ``source_name``
    parent, when provided) after canonicalization; absolute/``..``/symlink/junction/UNC
    escapes become ``waveform_parsed=False`` metadata-only documents with a resolution
    record/warning. Pass ``allow_external_waveform_csv=True`` to explicitly opt in to a
    path outside those roots (UNC/device paths remain rejected).
    """
    literal_limit = _require_positive_int(max_samples, "max_samples", 2, MAX_SAMPLES_LIMIT)
    signal_limit = _require_positive_int(max_signals, "max_signals", 1, MAX_SIGNALS_LIMIT)
    if not isinstance(include_fundamental_phase, bool):
        raise WaveformValidationError(
            "include_fundamental_phase must be a bool "
            f"(got {type(include_fundamental_phase).__name__}: {include_fundamental_phase!r})"
        )
    if not isinstance(allow_external_waveform_csv, bool):
        raise WaveformValidationError(
            "allow_external_waveform_csv must be a bool "
            f"(got {type(allow_external_waveform_csv).__name__}: {allow_external_waveform_csv!r})"
        )
    input_sha: str | None = None
    if isinstance(data, dict):
        obj: Any = data
    elif isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
        input_sha = _sha256_bytes(raw)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise WaveformValidationError(f"PLECS result JSON is not valid UTF-8: {exc}") from exc
        obj = _json_loads_strict(text)
    elif isinstance(data, str):
        text = data.lstrip("\ufeff")
        input_sha = _sha256_bytes(text.encode("utf-8"))
        obj = _json_loads_strict(text)
    else:
        raise WaveformValidationError(
            f"PLECS result JSON must be a dict, JSON string or UTF-8 bytes (got {type(data).__name__})"
        )

    source_base: dict[str, Any] = {
        "parser": "planarmag.solvers.plecs.waveform_analysis",
        "source_name": source_name,
        "path": None,
        "sha256": input_sha,
        "sha256_source": "input_bytes" if isinstance(data, (bytes, bytearray)) else ("input_text_utf8" if isinstance(data, str) else "in_memory_dict"),
        "size_bytes": None,
    }
    analysis_options = {
        "steady_state_window_s": steady_state_window_s,
        "drop_initial_fraction": drop_initial_fraction,
        "harmonics": harmonics,
        "fundamental_hz": fundamental_hz,
        "max_harmonic": max_harmonic,
        "coherence_tol": coherence_tol,
        "uniformity_rel_tol": uniformity_rel_tol,
        "power_pair": power_pair,
        "period_hz": period_hz,
        "reference_power": reference_power,
        "power_rel_tol": power_rel_tol,
        "include_fundamental_phase": include_fundamental_phase,
    }

    if not isinstance(obj, dict):
        raise WaveformValidationError("PLECS result JSON root must be an object")

    wrapper_metadata: dict[str, Any] | None = None
    payload: dict[str, Any] = obj
    if (
        isinstance(obj.get("result"), dict)
        and "Time" in obj["result"]
        and "Values" in obj["result"]
        and not ("Time" in obj and "Values" in obj)
    ):
        payload = obj["result"]
        wrapper_metadata = {
            key: obj[key] for key in ("captured_at", "run_id") if key in obj
        }

    if "Time" in payload and "Values" in payload:
        times, signal_map, orientation = _normalize_json_waveform(
            payload, max_samples=literal_limit, max_signals=signal_limit
        )
        source = dict(source_base)
        source["format"] = "plecs_raw_simulate_result_json"
        source["result_keys"] = sorted(str(key) for key in payload.keys())
        source["time_count"] = len(times)
        source["signal_count"] = len(signal_map)
        source["values_orientation"] = orientation
        source["signal_names"] = list(signal_map.keys())
        extra_warnings = [
            f"parsed raw PLECS Time/Values JSON (orientation={orientation}, {len(times)} samples, "
            f"{len(signal_map)} signal(s)); signal names are synthetic defaults signal_1..signal_N"
        ]
        if wrapper_metadata is not None:
            source["format"] = "plecs_raw_simulate_result_wrapper_json"
            source["wrapper_metadata"] = _strict_json_clone(wrapper_metadata, "raw result wrapper metadata")
            extra_warnings.append(
                "raw result wrapper lacked model hash/solver-settings provenance inside this parser; "
                "provenance must be supplied by the run manifest (not verified here)"
            )
        return _analyze(
            times,
            signal_map,
            status=STATUS_PARSED_UNVERIFIED,
            source=source,
            extra_warnings=extra_warnings,
            extra_checks=("json_raw_time_values_shape", "json_raw_values_finite_numeric"),
            max_samples=literal_limit,
            max_signals=signal_limit,
            **analysis_options,
        )

    if _looks_like_summary(obj):
        return _parse_summary_json(
            obj,
            source_base=source_base,
            source_name=source_name,
            base_dir=base_dir,
            resolve_waveform_csv=resolve_waveform_csv,
            allow_external_waveform_csv=allow_external_waveform_csv,
            allow_legacy_absolute_no_anchor=isinstance(data, dict),
            max_samples=literal_limit,
            max_signals=signal_limit,
            analysis_options=analysis_options,
        )

    raise WaveformValidationError(
        "unsupported PLECS JSON structure: expected raw {Time, Values}, wrapped {result: {Time, Values}} "
        "or compact plecs_llc_sim_result_v015 summary JSON"
    )


def load_plecs_result_json(path: str | Path, **kwargs: Any) -> dict[str, Any]:
    """Read a PLECS result/raw JSON file from disk (read-only) and parse it.

    For compact summary JSON, relative ``waveform_csv.path`` values are resolved against
    ``base_dir`` (default: the JSON file's directory) when ``resolve_waveform_csv`` is true,
    and only paths resolving inside ``base_dir`` are read unless
    ``allow_external_waveform_csv=True`` is explicitly passed.
    """
    file_path = Path(path)
    if not file_path.is_file():
        raise WaveformValidationError(f"PLECS result JSON file not found or not a file: {file_path}")
    try:
        raw = file_path.read_bytes()
    except OSError as exc:
        raise WaveformValidationError(
            f"failed to read PLECS result JSON {file_path}: {type(exc).__name__}: {exc}"
        ) from exc
    base_dir = kwargs.pop("base_dir", None)
    if base_dir is None:
        base_dir = file_path.parent
    doc = parse_plecs_result_json(raw, source_name=str(file_path), base_dir=base_dir, **kwargs)
    doc["source"]["path"] = str(file_path)
    doc["source"]["sha256"] = _sha256_bytes(raw)
    doc["source"]["sha256_source"] = "file_bytes"
    doc["source"]["size_bytes"] = len(raw)
    return doc


# ---------------------------------------------------------------------------
# Contract artifact builder (deterministic example, synthetic only)
# ---------------------------------------------------------------------------


def build_contract_artifact() -> dict[str, Any]:
    """Return the V0.1.6 contract/example document (deterministic; synthetic example only)."""
    f0 = 100_000.0
    n_samples = 1001
    duration_s = 10.0 / f0
    time = [duration_s * index / float(n_samples - 1) for index in range(n_samples)]
    v_synth = [5.0 + 100.0 * math.sin(2.0 * math.pi * f0 * t) for t in time]
    i_synth = [0.5 + 10.0 * math.sin(2.0 * math.pi * f0 * t - math.pi / 6.0) for t in time]
    example_output = analyze_waveform(
        time,
        {"v_synth": v_synth, "i_synth": i_synth},
        fundamental_hz=f0,
        max_harmonic=10,
        power_pair=("v_synth", "i_synth"),
        period_hz=f0,
    )
    return {
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "contract_version": MODULE_VERSION,
        "module": "planarmag.solvers.plecs.waveform_analysis",
        "module_schema_version": MODULE_SCHEMA_VERSION,
        "simulation_evidence": False,
        "live_simulation_executed": False,
        "scope": (
            "Offline contract for parsing, statistics, harmonics/THD estimation and trapezoidal "
            "v*i energy checks of waveform arrays/artifacts prepared for future PLECS LLC results. "
            "No PLECS RPC, process launch, model access, solver call or convergence/accuracy check "
            "is part of this module or artifact."
        ),
        "non_claims": [
            "The example below is synthetic (math.sin) and labelled SYNTHETIC_EXAMPLE_NOT_SIMULATION; it is NOT a PLECS waveform and NOT an LLC simulation result.",
            "No PLECS simulation has produced a waveform for this module yet; the module is an offline analysis contract only.",
            "Passing any check here does not prove solver convergence, numerical accuracy, loss/efficiency or hardware readiness (NOT_RELEASED).",
            "Parsed PLECS artifacts are reported as PARSED_UNVERIFIED regardless of any verification_status field in the source summary JSON.",
        ],
        "statuses": {
            STATUS_SYNTHETIC_ONLY: STATUS_NOTES[STATUS_SYNTHETIC_ONLY],
            STATUS_PARSED_UNVERIFIED: STATUS_NOTES[STATUS_PARSED_UNVERIFIED],
        },
        "input_schema": {
            "time": {
                "type": "1-D numeric sequence (SI seconds), finite, strictly increasing",
                "constraints": "2 <= len(time) <= max_samples (default 200000, hard limit 2000000); empty/NaN/Inf/duplicate/decreasing time is rejected",
            },
            "signals": {
                "type": "single 1-D numeric sequence (named signal_name) or mapping {name: 1-D numeric sequence}",
                "constraints": "non-empty, finite, each length == len(time), signal count <= max_signals (default 64, hard limit 1024)",
            },
            "analysis_options": {
                "steady_state_window_s": "(start_s, end_s) inside the data time range; sample-aligned selection (samples with start_s <= t <= end_s), no resampling; mutually exclusive with drop_initial_fraction > 0",
                "drop_initial_fraction": "0 <= fraction < 1; drops samples with t < t_start + fraction*(t_end - t_start)",
                "harmonics": "bool, default true; enables per-signal harmonic/THD estimation",
                "fundamental_hz": "optional finite > 0; negative/zero rejected; if omitted, auto spectral-peak search + golden-section refinement is used",
                "max_harmonic": "integer 2..1000 (default 20); THD includes harmonics 2..min(max_harmonic, harmonics strictly below Nyquist)",
                "coherence_tol": ">= 0 cycles (default 0.01); non-integer period windows are flagged as leakage risk",
                "uniformity_rel_tol": "> 0 (default 1e-3); max |dt - dt_mean| / dt_mean allowed for uniform-grid harmonic analysis",
                "power_pair": "(voltage_signal, current_signal) names present in signals; enables trapezoidal v*i integration",
                "period_hz": "optional finite > 0, only with power_pair; energy_per_cycle_j = average_power_w / period_hz",
                "reference_power": "optional 1-D trace aligned with time, or signal name, only with power_pair; enables numerical integral consistency check",
                "power_rel_tol": "> 0 (default 1e-6); tolerance for reference-power integral agreement",
            },
        },
        "output_schema": {
            "top_level_fields": {
                "schema_version": "module schema string (plecs_waveform_analysis_v016)",
                "status": "SYNTHETIC_ONLY or PARSED_UNVERIFIED",
                "status_note": "human-readable meaning of status",
                "analysis_kind": "constant analysis identifier",
                "waveform_parsed": "true when arrays/CSV waveform samples were analyzed; false for metadata-only summary JSON",
                "time": "time grid statistics: sample_count, interval_count, t_start_s, t_end_s, duration_s, dt_mean/min/max/std_s, dt_rel_deviation_max, is_uniform, uniformity_rel_tol, mean_sample_rate_hz, mean_nyquist_hz",
                "analysis_window": "mode (full/drop_initial_fraction/steady_state_window_s), requested bounds, selection=sample_aligned_no_resampling, dropped_initial_fraction, dropped_sample_count, retained_sample_count, t_start_s, t_end_s, duration_s",
                "signals": "{name: {sample_count, mean, dc_offset, rms, min, max, peak_to_peak, first, last, harmonics}} over the analysis window",
                "power": "null or {voltage_signal, current_signal, sample_count, duration_s, energy_j, average_power_w, rms_voltage, rms_current, apparent_power_va, power_factor, instantaneous_power_min_w, instantaneous_power_max_w, period_hz, periods_in_window, energy_per_cycle_j, integration_method, consistency_check, warnings}",
                "source": "provenance block: in_memory_arrays or parser/format/path/sha256/size/row metadata and summary provenance",
                "summary": "null or selected metadata from a compact plecs_llc_sim_result_v015 JSON (writer-reported, not re-verified)",
                "consistency": "null or summary-vs-CSV metadata cross-checks (csv_rows, signal_count, column_count, time_first/last, csv_sha256); mismatches are warnings only",
                "validation": "input_contract_passed, checks_passed list, max_samples, max_signals",
                "limits": "constant list of non-claims (no convergence/accuracy/energy-balance verification)",
                "warnings": "status note + triggered warnings + limits",
            },
            "signal_stats_fields": ["sample_count", "mean", "dc_offset", "rms", "min", "max", "peak_to_peak", "first", "last", "harmonics"],
            "weighting": "trapezoidal time-weighted integration over the analysis window; rms = sqrt(trapz(y^2 dt)/duration); mean = trapz(y dt)/duration; peak_to_peak = max - min (samples)",
            "harmonics_fields": {
                "available": "bool; false when grid/sampling/fundamental constraints fail",
                "thd": "fraction or null; thd_percent = 100*thd or null; definition: " + THD_DEFINITION,
                "thd_percent": "100 * thd or null",
                "thd_definition": "text definition of the THD formula and bandwidth",
                "fundamental_hz": "user or auto-estimated fundamental or null",
                "fundamental_source": "user | auto_fft_peak | null",
                "fundamental_estimation": "method description",
                "fundamental_amplitude": "peak amplitude A_1 (same unit as signal) or null",
                "fundamental_amplitude_rms": "A_1 / sqrt(2) or null",
                "dc_component": "trapezoidal mean subtracted before Fourier projection or null",
                "harmonics": "list of {order, frequency_hz, amplitude, amplitude_rms, relative_to_fundamental, phase_rad} for orders 2..K",
                "harmonics_requested_max_order": "caller max_harmonic",
                "harmonics_evaluated_max_order": "K actually evaluated or null",
                "thd_bandwidth_hz": "K * fundamental_hz or null",
                "nyquist_hz": "sample_rate/2 from mean dt or null",
                "sample_rate_hz": "1/dt_mean or null",
                "duration_s": "analysis window duration or null",
                "periods_in_window": "duration * fundamental_hz or null",
                "coherent_sampling": "bool (integer cycles within coherence_tol) or null",
                "coherence_tolerance_cycles": "caller coherence_tol",
                "uniformity_rel_tol": "caller uniformity_rel_tol",
                "phase_reference": "start of analysis window",
                "phase_convention": "y_k(t) ~ A_k*cos(2*pi*k*f0*(t - t_start) - phase_rad)",
                "reason": "null or code: non_uniform_time_grid, too_few_samples, no_ac_component, fundamental_not_below_nyquist, fewer_than_one_period, nyquist_below_second_harmonic, fundamental_amplitude_near_zero, non_integer_periods",
                "warnings": "list of sampling/coherence/band-limit warnings",
            },
            "power_consistency_fields": {
                "check": "trapezoidal_integral_agreement_v_times_i_vs_reference_power",
                "reference_power_signal": "signal name or reference_power",
                "reference_power_energy_j": "trapz(reference_power dt) over the same window",
                "reference_average_power_w": "reference energy / duration",
                "energy_difference_j": "energy_j - reference_power_energy_j",
                "relative_difference": "|difference| / max(|energy_j|, |reference_power_energy_j|), 0.0 if both zero",
                "rel_tol": "caller tolerance",
                "within_tolerance": "bool numerical agreement only, NOT physical energy balance",
                "note": "explicit non-physical-verification note",
            },
        },
        "plecs_artifact_formats_supported": {
            "compact_waveform_csv": {
                "producer": "scripts/run_plecs_llc_sim.py compact_simulate_result (V0.1.5)",
                "header": "time_s,signal_1,...,signal_N",
                "rows": "one sample per row; time and values formatted with .9g; at most 2000 rows by uniform decimation (final interval may be shorter)",
                "parser": "parse_plecs_waveform_csv_text / load_plecs_waveform_csv -> status PARSED_UNVERIFIED; non-uniform time disables harmonics and adds a warning",
            },
            "raw_simulate_result_json": {
                "shape": "{'Time': [t...], 'Values': [[row-major]] | [[column-major when cols == len(Time) and rows != len(Time)]] | [flat single signal]}",
                "wrapper": "temporary raw file {'captured_at', 'run_id', 'result': {'Time', 'Values'}}",
                "parser": "parse_plecs_result_json / load_plecs_result_json -> status PARSED_UNVERIFIED; signals named signal_1..signal_N",
            },
            "compact_result_summary_json_v015": {
                "shape": "{'schema_version': 'plecs_llc_sim_result_v015', 'run_id', 'model_name', 'source_model_sha256', 'simulation_window', 'verification_status', 'result_shape', 'per_signal_stats', 'raw_result', 'waveform_csv', ...}; no embedded Time/Values",
                "parser": "parse_plecs_result_json resolves waveform_csv.path (or base_dir-relative path) and cross-checks csv_rows, signal_count, columns, time_first_s, time_last_s and csv sha256; if unresolved returns waveform_parsed=false metadata-only document with warning",
            },
        },
        "implemented_checks": {
            "input_validation": [
                "non-empty time and signals",
                "at least 2 samples (time) / at least 4 samples for harmonics",
                "all time and signal values finite real numbers (bool/str/nested rejected)",
                "time strictly increasing (duplicate and decreasing rejected)",
                "signal lengths equal time length",
                "sample and signal count limits enforced",
                "drop_initial_fraction in [0, 1); steady_state_window_s inside data range with start < end; not both",
                "fundamental_hz and period_hz finite and > 0 (negative/zero rejected)",
                "max_harmonic integer in 2..1000; tolerances finite with valid sign",
                "power_pair references existing signals; reference_power length matches time and requires power_pair",
            ],
            "harmonic_quality": [
                "uniform-grid check on analysis window (max relative dt deviation <= uniformity_rel_tol)",
                "fundamental strictly below Nyquist; otherwise THD None with reason fundamental_not_below_nyquist",
                "at least one full fundamental period in the window; otherwise unavailable with reason fewer_than_one_period",
                "harmonics limited to orders strictly below Nyquist and <= max_harmonic; warning when Nyquist truncates the band and when the band exceeds Nyquist/2 (fewer than 4 samples per period at the highest harmonic)",
                "non-integer period count flagged: coherent_sampling=false, harmonic amplitudes retained with leakage warning, THD set to None with reason non_integer_periods",
                "negligible fundamental amplitude -> THD None with reason fundamental_amplitude_near_zero",
            ],
            "parsing": [
                "CSV header exactly time_s + unique non-empty signal columns; rectangular finite numeric rows; UTF-8/BOM/CRLF tolerated; blank trailing lines ignored",
                "JSON strict number parsing (NaN/Infinity tokens rejected); Time length >= 2; Values row-major, transposed or flat with matching shape; ragged/mismatched rejected",
                "compact summary JSON metadata cross-checks reported as warnings, never as verification",
            ],
            "energy_and_power": [
                "trapezoidal instantaneous power v*i integration: energy_j and average_power_w",
                "apparent_power_va = rms_voltage * rms_current; power_factor = average_power_w / apparent_power_va (null if zero)",
                "optional energy_per_cycle_j = average_power_w / period_hz",
                "optional numerical agreement check against reference_power trace with rel_tol; not a physical energy-balance claim",
            ],
        },
        "rejected_inputs": [
            "empty time/signal arrays",
            "single-sample time arrays",
            "NaN, +Inf, -Inf, bool or non-numeric values",
            "duplicate or decreasing timestamps",
            "signal/time length mismatch",
            "arrays longer than max_samples or more signals than max_signals",
            "negative, zero, NaN or infinite fundamental_hz / period_hz",
            "max_harmonic outside 2..1000",
            "drop_initial_fraction outside [0, 1), inverted/out-of-range window, or both window and drop fraction > 0",
            "CSV missing time_s column, duplicate/empty headers, ragged rows, non-finite tokens, no data rows",
            "JSON with NaN/Infinity constants, ragged Values, incompatible Time/Values shapes, or unsupported structure",
        ],
        "harmonic_method": {
            "grid": "uniform time grid only (after sample-aligned window selection)",
            "user_fundamental": "given fundamental_hz > 0 and < Nyquist; projection uses trapezoidal Fourier sums over the window after subtracting the trapezoidal mean",
            "auto_fundamental": "Hann-windowed zero-padded radix-2 FFT magnitude peak on the mean-removed window, then golden-section maximisation of the Hann-windowed single-frequency DFT magnitude within +/-2/(N*dt) of the peak",
            "amplitude": "peak amplitude A_k = hypot(a_k, b_k); RMS amplitude = A_k / sqrt(2); relative_to_fundamental = A_k / A_1",
            "thd": THD_DEFINITION,
            "bandwidth_caveat": "THD is band-limited to K*max_harmonic or Nyquist, whichever is lower; compare only with the same max_harmonic and sampling rate",
        },
        "power_energy_method": {
            "instantaneous_power": "p[n] = v[n] * i[n]",
            "energy": "energy_j = sum_n 0.5*(p[n]+p[n+1])*(t[n+1]-t[n]) over the sample-aligned analysis window",
            "average_power": "energy_j / (t_end - t_start)",
            "reference_check": "same trapezoidal integral on reference_power trace; relative_difference = |E_vi - E_ref| / max(|E_vi|, |E_ref|) compared with rel_tol",
        },
        "example": {
            "label": EXAMPLE_LABEL,
            "is_real_plecs_waveform": False,
            "simulation_evidence": False,
            "not_simulation_evidence": True,
            "warning": (
                "SYNTHETIC_EXAMPLE_NOT_SIMULATION: generated with math.sin for contract demonstration "
                "only; NOT a PLECS simulation result and NOT an LLC waveform."
            ),
            "description": (
                "Pure synthetic 100 kHz sine voltage (DC 5 V + 100 V peak) and current (DC 0.5 A + "
                "10 A peak, lagging 30 deg) over 10 periods, 1001 uniform samples; expected "
                "average power = 0.5*100*10*cos(30 deg) + 5*0.5 = 435.5127 W and THD ~ 0."
            ),
            "input_spec": {
                "n_samples": n_samples,
                "duration_s": duration_s,
                "fundamental_hz": f0,
                "time_generator": "t[k] = duration_s * k / (n_samples - 1), k = 0..n_samples-1",
                "v_synth": "5 + 100*sin(2*pi*100000*t)  [V]",
                "i_synth": "0.5 + 10*sin(2*pi*100000*t - pi/6)  [A]",
                "analyze_waveform_kwargs": {
                    "fundamental_hz": f0,
                    "max_harmonic": 10,
                    "power_pair": ["v_synth", "i_synth"],
                    "period_hz": f0,
                },
                "data_source": "in_memory_synthetic_math_sin_not_pl_ecs",
            },
            "output": example_output,
        },
        "limits": list(LIMITATIONS)
        + [
            "Pure offline analysis: no PLECS RPC, no network, no process launch, no model or preference access.",
            "Harmonic/THD estimation is disabled (None + reason) on non-uniform grids, fewer than 4 samples, fewer than one fundamental period, fundamental at/above Nyquist, fewer than two harmonics below Nyquist, non-integer period windows (THD only; amplitudes retained with warning) or negligible fundamental amplitude.",
            "CSV .9g rounding and uniform decimation by the writer are not reversed; decimated CSV may have a shorter final interval and therefore become non-uniform (THD disabled).",
            "Auto fundamental search is a spectral peak heuristic; strongly multi-harmonic, sub-cycle or non-stationary records may yield an unusable estimate that is then flagged by coherence/period checks.",
            "Compact summary JSON contains no Time/Values; without a resolvable waveform_csv the parser returns waveform_parsed=false metadata only.",
        ],
    }
