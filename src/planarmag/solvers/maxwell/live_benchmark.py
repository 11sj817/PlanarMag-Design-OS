"""Live Ansys Maxwell 3D AC Magnetic (EddyCurrent) benchmark for PM-DOS M08.

This module is the reproducible live-solve counterpart to the interface-only
``adapter.py`` probe.  Importing this module never starts AEDT: the PyAEDT import and
``Maxwell3d`` session are created lazily inside :func:`run_live_model`, which is only
called from :func:`main` / explicit opt-in calls.

Physics benchmark models (SI units internally; geometry/config in mm only at the AEDT
boundary with explicit ``_mm`` names):

* Model A – one isolated solid copper block ``20 mm x 5 mm x 0.5 mm`` (length along X =
  current direction, width Y, thickness Z), sigma = 58 MS/m, 1 A terminal current.
  Two opposite end faces are flush with the air region boundary and carry ``Current``
  excitations (``Point out of terminal`` False on the inlet, True on the outlet).  This
  is an isolated foil with approximately symmetric fields on both wide faces, so the
  matching 1-D reference is ``F_R = Re[(z/2) coth(z/2)]`` with ``z = (1+j) t/delta``
  (high-frequency limit ``t/(2 delta)``).  The Dowell single-sided-field reference
  ``Re[z coth(z)]`` (high-frequency limit ``t/delta``) is also recorded for contrast and
  is NOT the primary reference for this isolated full-width conductor.
* Model B – two identical parallel copper foils separated by an insulation gap
  (default 0.2 mm), carrying opposite currents (1 A each) so the field is ~zero outside
  the pair and ~K = I/w inside the gap.  Each foil then sees a single-sided field and
  the matching reference is the ``m = 1`` Dowell layer ``Re[z coth(z)]``.

Raw loss extraction: the solver writes time-average ``SolidLoss`` in the ``*.sd`` result
files as ``SL(<watts>)``; those raw values are parsed and recorded.  PyAEDT
``get_solution_data`` values are also recorded for cross-check, but AEDT returns them in
the report's default display unit (mW for SolidLoss on this build) so they are never
mixed with the raw SI watts without an explicit unit ratio check.

Amplitude convention: Maxwell AC Magnetic phasor excitations are peak amplitudes and
reported losses are time-averaged, so ``R_ac = 2 * P / I_peak^2``.  The convention is
verified against the low-frequency R_dc point in the post-checks (an RMS convention
would double the extracted R_ac and fail the low-frequency check).

Status vocabulary: ``VERIFIED_LIVE`` only when a real solve completed (``analyze``
returned True, ``setup.is_solved`` True), the solver reported normal completion with
adaptive convergence, mesh statistics and raw losses were captured for every requested
frequency, and all recorded post-checks pass.  Otherwise ``UNVERIFIED_LIVE`` (solved
but a post-check failed / missing evidence), ``FAILED`` (launch/build/solve raised or
returned failure) or ``BLOCKED`` (PyAEDT not importable).  Hardware stays
``NOT_RELEASED`` regardless of status.
"""

from __future__ import annotations

import argparse
import cmath
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

SCHEMA_VERSION = "maxwell_live_benchmark_v012"
CAPABILITY = "M08_Maxwell3D"
SOURCE_TIER = "L3_MAXWELL_3D_LIVE"
HARDWARE_RELEASE_STATUS = "NOT_RELEASED"
STATUS_VERIFIED_LIVE = "VERIFIED_LIVE"
STATUS_UNVERIFIED_LIVE = "UNVERIFIED_LIVE"
STATUS_FAILED = "FAILED"
STATUS_BLOCKED = "BLOCKED"
VALID_STATUSES = (STATUS_VERIFIED_LIVE, STATUS_UNVERIFIED_LIVE, STATUS_FAILED, STATUS_BLOCKED)

MU0 = 4.0e-7 * math.pi
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode")
DEFAULT_ARTIFACT_REL = Path("artifacts") / "maxwell_v012"
REPO_ROOT = Path(__file__).resolve().parents[4]

MODEL_A_ID = "model_A_single_copper_block"
MODEL_B_ID = "model_B_two_parallel_foils"


# ---------------------------------------------------------------------------
# Pure physics / analytical helpers (no AEDT, unit-tested offline)
# ---------------------------------------------------------------------------
def _finite_positive(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a real number, got {value!r}")
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be finite and > 0, got {value!r}")
    return number


def dc_resistance_ohm(length_m: float, width_m: float, thickness_m: float, sigma_s_per_m: float) -> float:
    """Uniform-current DC resistance ``L / (sigma * w * t)`` in ohm."""
    length_m = _finite_positive("length_m", length_m)
    width_m = _finite_positive("width_m", width_m)
    thickness_m = _finite_positive("thickness_m", thickness_m)
    sigma_s_per_m = _finite_positive("sigma_s_per_m", sigma_s_per_m)
    return length_m / (sigma_s_per_m * width_m * thickness_m)


def skin_depth_m(freq_hz: float, sigma_s_per_m: float, mu_r: float = 1.0) -> float:
    """Electromagnetic skin depth ``sqrt(2 / (omega * mu * sigma))`` in metres."""
    freq_hz = _finite_positive("freq_hz", freq_hz)
    sigma_s_per_m = _finite_positive("sigma_s_per_m", sigma_s_per_m)
    mu_r = _finite_positive("mu_r", mu_r)
    return math.sqrt(2.0 / (2.0 * math.pi * freq_hz * MU0 * mu_r * sigma_s_per_m))


def slab_field_factor(
    freq_hz: float,
    thickness_m: float,
    sigma_s_per_m: float,
    *,
    condition: str = "isolated_two_sided",
    mu_r: float = 1.0,
) -> float:
    """1-D AC/DC resistance ratio ``R_ac / R_dc`` of a current-carrying slab.

    ``condition="isolated_two_sided"``
        Isolated foil with antisymmetric fields ``H = -K/2`` / ``+K/2`` on the two wide
        faces (typical full Maxwell 3D single-conductor coupon):
        ``F_R = Re[(z/2) * coth(z/2)]``, high-frequency limit ``t / (2 delta)``.
    ``condition="single_sided_dowell_m1"``
        Dowell ``m = 1`` layer with ``H = 0`` on one face and ``H = K`` on the other
        (one foil of a tightly coupled opposite-current pair):
        ``F_R = Re[z * coth(z)]``, high-frequency limit ``t / delta``.
    """
    freq_hz = _finite_positive("freq_hz", freq_hz)
    thickness_m = _finite_positive("thickness_m", thickness_m)
    sigma_s_per_m = _finite_positive("sigma_s_per_m", sigma_s_per_m)
    mu_r = _finite_positive("mu_r", mu_r)
    delta = skin_depth_m(freq_hz, sigma_s_per_m, mu_r)
    z = (1.0 + 1.0j) * thickness_m / delta
    if condition == "isolated_two_sided":
        value = (z / 2.0) / cmath.tanh(z / 2.0)
    elif condition == "single_sided_dowell_m1":
        value = z / cmath.tanh(z)
    else:
        raise ValueError(f"unknown slab field condition: {condition!r}")
    return float(value.real)


def loss_to_resistance_ohm(power_w: float, current_a: float, *, convention: str = "peak") -> float:
    """Convert a total time-average conductor loss to an AC resistance.

    ``convention="peak"``: Maxwell AC Magnetic phasor excitation amplitude is a peak
    value, so ``P = 0.5 * R * I_peak^2`` and ``R = 2 P / I^2``.
    ``convention="rms"``: ``P = R * I_rms^2`` and ``R = P / I^2``.
    """
    power_w = _finite_positive("power_w", power_w)
    current_a = _finite_positive("current_a", current_a)
    if convention == "peak":
        return 2.0 * power_w / (current_a * current_a)
    if convention == "rms":
        return power_w / (current_a * current_a)
    raise ValueError(f"unknown amplitude convention: {convention!r}")


def relative_error_pct(value: float, reference: float) -> float:
    """Signed relative error in percent: ``(value - reference) / reference * 100``."""
    reference = _finite_positive("reference", reference)
    if not math.isfinite(float(value)):
        raise ValueError(f"value must be finite, got {value!r}")
    return (float(value) - reference) / reference * 100.0


def analytic_point(
    freq_hz: float,
    *,
    length_m: float,
    width_m: float,
    thickness_m: float,
    sigma_s_per_m: float,
    condition: str,
    current_a: float = 1.0,
) -> dict[str, Any]:
    """Analytic 1-D reference for one frequency and one conductor."""
    r_dc = dc_resistance_ohm(length_m, width_m, thickness_m, sigma_s_per_m)
    delta = skin_depth_m(freq_hz, sigma_s_per_m)
    factor = slab_field_factor(freq_hz, thickness_m, sigma_s_per_m, condition=condition)
    r_ac = r_dc * factor
    return {
        "frequency_hz": float(freq_hz),
        "condition": condition,
        "skin_depth_m": delta,
        "thickness_over_skin_depth": thickness_m / delta,
        "field_factor_r_ac_over_r_dc": factor,
        "r_dc_ohm": r_dc,
        "r_ac_ohm": r_ac,
        "predicted_loss_w_peak_1a": 0.5 * current_a * current_a * r_ac,
    }


# ---------------------------------------------------------------------------
# Model / setup specification (serializable, validated, no AEDT import)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ConductorSpec:
    """One rectangular solid conductor box in mm with a terminal current in A."""

    name: str
    origin_mm: tuple[float, float, float]
    size_mm: tuple[float, float, float]
    current_a: float = 1.0
    current_direction: str = "+x"  # "+x" or "-x"
    material: str = "copper_58e6"

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("conductor name must be non-empty")
        if self.name == "Region":
            raise ValueError("conductor name must not collide with the region name 'Region'")
        if len(self.origin_mm) != 3 or len(self.size_mm) != 3:
            raise ValueError("origin_mm and size_mm must each have 3 components")
        for i, v in enumerate(self.origin_mm):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
                raise ValueError(f"origin_mm[{i}] must be a finite number, got {v!r}")
        for i, v in enumerate(self.size_mm):
            _finite_positive(f"size_mm[{i}]", v)
        _finite_positive("current_a", self.current_a)
        if self.current_direction not in ("+x", "-x"):
            raise ValueError(f"current_direction must be '+x' or '-x', got {self.current_direction!r}")
        if not isinstance(self.material, str) or not self.material.strip():
            raise ValueError("material must be a non-empty string")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["origin_mm"] = list(self.origin_mm)
        data["size_mm"] = list(self.size_mm)
        return data


@dataclass(frozen=True)
class ModelSpec:
    """Complete geometric/material/excitation definition of one benchmark coupon."""

    benchmark_id: str
    description: str
    conductors: tuple[ConductorSpec, ...]
    sigma_s_per_m: float = 58.0e6
    material_name: str = "copper_58e6"
    region_pad_y_mm: float = 6.0
    region_pad_z_mm: float = 6.0
    region_name: str = "Region"
    matching_reference: str = "isolated_two_sided"
    trailing_reference: str = "single_sided_dowell_m1"

    def __post_init__(self) -> None:
        if not isinstance(self.benchmark_id, str) or not self.benchmark_id.strip():
            raise ValueError("benchmark_id must be non-empty")
        if not self.conductors:
            raise ValueError("at least one conductor is required")
        names = [c.name for c in self.conductors]
        if len(set(names)) != len(names):
            raise ValueError(f"duplicate conductor names: {names}")
        _finite_positive("sigma_s_per_m", self.sigma_s_per_m)
        _finite_positive("region_pad_y_mm", self.region_pad_y_mm)
        _finite_positive("region_pad_z_mm", self.region_pad_z_mm)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["conductors"] = [c.to_dict() for c in self.conductors]
        return data


@dataclass(frozen=True)
class SetupSpec:
    """Maxwell 3D AC Magnetic (EddyCurrent) setup, sweep and mesh settings."""

    setup_name: str = "Setup_EC"
    frequencies_hz: tuple[float, ...] = (1.0e3, 1.0e4, 1.0e5, 4.0e5)
    adaptive_frequency_hz: float = 4.0e5
    maximum_passes: int = 12
    minimum_passes: int = 1
    percent_error: float = 1.0
    percent_refinement: float = 25.0
    use_skin_depth_mesh: bool = True
    skin_depth_mm: float = 0.105
    triangulation_max_length_mm: float = 1.0
    skin_layers: int = 2
    use_high_order_shape_func: bool = False
    cores: int = 4
    aedt_version: str = "2026.1"
    solution_type: str = "EddyCurrent"
    design_name: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.setup_name, str) or not self.setup_name.strip():
            raise ValueError("setup_name must be non-empty")
        if not self.frequencies_hz:
            raise ValueError("frequencies_hz must not be empty")
        freqs = [_finite_positive(f"frequencies_hz[{i}]", f) for i, f in enumerate(self.frequencies_hz)]
        if len(set(freqs)) != len(freqs):
            raise ValueError(f"frequencies_hz contains duplicates: {freqs}")
        object.__setattr__(self, "frequencies_hz", tuple(sorted(freqs)))
        adaptive = _finite_positive("adaptive_frequency_hz", self.adaptive_frequency_hz)
        if not any(math.isclose(adaptive, f, rel_tol=1e-9) for f in freqs):
            raise ValueError("adaptive_frequency_hz must be one of frequencies_hz")
        object.__setattr__(self, "adaptive_frequency_hz", adaptive)
        if isinstance(self.maximum_passes, bool) or not isinstance(self.maximum_passes, int) or self.maximum_passes < 1:
            raise ValueError("maximum_passes must be an int >= 1")
        if isinstance(self.minimum_passes, bool) or not isinstance(self.minimum_passes, int) or not 1 <= self.minimum_passes <= self.maximum_passes:
            raise ValueError("minimum_passes must be an int in [1, maximum_passes]")
        pct_err = _finite_positive("percent_error", self.percent_error)
        if pct_err > 50.0:
            raise ValueError("percent_error must be in (0, 50]")
        pct_ref = _finite_positive("percent_refinement", self.percent_refinement)
        if pct_ref > 100.0:
            raise ValueError("percent_refinement must be in (0, 100]")
        if not isinstance(self.use_skin_depth_mesh, bool):
            raise ValueError("use_skin_depth_mesh must be bool")
        if self.use_skin_depth_mesh:
            _finite_positive("skin_depth_mm", self.skin_depth_mm)
            _finite_positive("triangulation_max_length_mm", self.triangulation_max_length_mm)
            if isinstance(self.skin_layers, bool) or not isinstance(self.skin_layers, int) or self.skin_layers < 1:
                raise ValueError("skin_layers must be an int >= 1")
        if isinstance(self.cores, bool) or not isinstance(self.cores, int) or self.cores < 1:
            raise ValueError("cores must be an int >= 1")
        if self.solution_type != "EddyCurrent":
            raise ValueError("solution_type must be 'EddyCurrent' (AEDT 2026 R1 reports 'AC Magnetic')")
        if not isinstance(self.aedt_version, str) or not re.match(r"^\d{4}\.\d$", self.aedt_version):
            raise ValueError(f"aedt_version must look like '2026.1', got {self.aedt_version!r}")

    def sweep_frequencies_hz(self) -> tuple[float, ...]:
        """Discrete non-adaptive sweep points (all frequencies except the adaptive one)."""
        return tuple(f for f in self.frequencies_hz if not math.isclose(f, self.adaptive_frequency_hz, rel_tol=1e-9))

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["frequencies_hz"] = list(self.frequencies_hz)
        return data


def single_block_model(
    *,
    length_mm: float = 20.0,
    width_mm: float = 5.0,
    thickness_mm: float = 0.5,
    sigma_s_per_m: float = 58.0e6,
    current_a: float = 1.0,
) -> ModelSpec:
    """Model A: one isolated solid copper block, terminals on the two X end faces."""
    conductor = ConductorSpec(
        name="cu_block",
        origin_mm=(0.0, 0.0, 0.0),
        size_mm=(float(length_mm), float(width_mm), float(thickness_mm)),
        current_a=float(current_a),
        current_direction="+x",
        material="copper_58e6",
    )
    return ModelSpec(
        benchmark_id=MODEL_A_ID,
        description=(
            "Single isolated solid copper block (length X = current direction, width Y, thickness Z); "
            "terminals on both X end faces which lie on the +/-X air-region boundary."
        ),
        conductors=(conductor,),
        sigma_s_per_m=float(sigma_s_per_m),
        matching_reference="isolated_two_sided",
        trailing_reference="single_sided_dowell_m1",
    )


def two_foil_model(
    *,
    length_mm: float = 20.0,
    width_mm: float = 5.0,
    foil_thickness_mm: float = 0.5,
    gap_mm: float = 0.2,
    sigma_s_per_m: float = 58.0e6,
    current_a: float = 1.0,
) -> ModelSpec:
    """Model B: two parallel foils separated by a vacuum gap, opposite currents (+x / -x)."""
    t = float(foil_thickness_mm)
    gap = float(gap_mm)
    _finite_positive("gap_mm", gap)
    foil_1 = ConductorSpec(
        name="cu_foil_1",
        origin_mm=(0.0, 0.0, 0.0),
        size_mm=(float(length_mm), float(width_mm), t),
        current_a=float(current_a),
        current_direction="+x",
        material="copper_58e6",
    )
    foil_2 = ConductorSpec(
        name="cu_foil_2",
        origin_mm=(0.0, 0.0, t + gap),
        size_mm=(float(length_mm), float(width_mm), t),
        current_a=float(current_a),
        current_direction="-x",
        material="copper_58e6",
    )
    return ModelSpec(
        benchmark_id=MODEL_B_ID,
        description=(
            "Two parallel solid copper foils of equal thickness carrying equal opposite currents "
            "(transformer primary/secondary approximation) separated by a vacuum insulation gap; "
            "all four terminal faces lie on the +/-X air-region boundary."
        ),
        conductors=(foil_1, foil_2),
        sigma_s_per_m=float(sigma_s_per_m),
        matching_reference="single_sided_dowell_m1",
        trailing_reference="isolated_two_sided",
    )


# ---------------------------------------------------------------------------
# Generic helpers: hashing, manifests, process snapshot, log capture
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def file_manifest(root: Path) -> list[dict[str, Any]]:
    """Recursive manifest of files below ``root`` with relative path, size and SHA-256."""
    root = Path(root)
    out: list[dict[str, Any]] = []
    if not root.exists():
        return out
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            out.append(
                {
                    "relative_path": path.relative_to(root).as_posix(),
                    "size_bytes": int(path.stat().st_size),
                    "sha256": sha256_file(path),
                }
            )
        except OSError as exc:  # pragma: no cover - filesystem race
            out.append({"relative_path": path.relative_to(root).as_posix(), "error": repr(exc)})
    return out


def ansysedt_pids() -> list[int]:
    """Best-effort list of running ``ansysedt.exe`` PIDs via tasklist (Windows)."""
    try:
        completed = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq ansysedt.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        pids: list[int] = []
        for line in completed.stdout.splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2 and parts[0].lower() == "ansysedt.exe":
                try:
                    pids.append(int(parts[1]))
                except ValueError:
                    pass
        return sorted(set(pids))
    except Exception:
        return []


def _jsonable(obj: Any) -> Any:
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_jsonable(v) for v in obj]
    if hasattr(obj, "tolist"):
        try:
            return _jsonable(obj.tolist())
        except Exception:
            pass
    if hasattr(obj, "item"):
        try:
            return _jsonable(obj.item())
        except Exception:
            pass
    return str(obj)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _freq_to_aedt_string(freq_hz: float) -> str:
    for scale, unit in ((1e9, "GHz"), (1e6, "MHz"), (1e3, "kHz"), (1.0, "Hz")):
        if freq_hz >= scale:
            return f"{freq_hz / scale:.12g}{unit}"
    return f"{freq_hz:.12g}Hz"


class _Log:
    def __init__(self, echo: bool = True):
        self.lines: list[str] = []
        self.echo = echo
        self.t0 = time.monotonic()

    def __call__(self, message: str) -> None:
        line = f"[{time.monotonic() - self.t0:7.2f}s] {message}"
        self.lines.append(line)
        if self.echo:
            print(line, flush=True)

    def tail(self, n: int = 60, max_chars: int = 12000) -> list[str]:
        out = self.lines[-n:]
        while out and sum(len(x) for x in out) > max_chars:
            out = out[1:]
        return out


# ---------------------------------------------------------------------------
# Raw result / profile parsers
# ---------------------------------------------------------------------------
_SD_LOSS_RE = re.compile(
    r"^\s*(?P<freq>[0-9eE.+\-]+)\s+(?P<body>.*?SL\((?P<sl>[^)]*)\).*)$"
)


def parse_sd_solid_loss(text: str) -> list[dict[str, Any]]:
    """Parse ``SolidLoss`` (``SL(...)``, watts) entries from an AEDT ``*.sd`` result file."""
    entries: list[dict[str, Any]] = []
    for line in text.splitlines():
        match = _SD_LOSS_RE.match(line)
        if not match:
            continue
        try:
            freq = float(match.group("freq"))
            sl = float(match.group("sl"))
        except ValueError:
            continue
        body = match.group("body")

        def _opt(tag: str) -> float | None:
            m = re.search(rf"{tag}\(([^)]*)\)", body)
            if not m:
                return None
            try:
                return float(m.group(1))
            except ValueError:
                return None

        entries.append(
            {
                "frequency_hz": freq,
                "solid_loss_w": sl,
                "dielectric_loss_w": _opt("DL"),
                "core_loss_w": _opt("CL"),
            }
        )
    return entries


def parse_mesh_stats(text: str) -> dict[str, Any]:
    """Parse the text exported by ``Maxwell3d.export_mesh_stats``."""
    out: dict[str, Any] = {"total_mesh_elements": None, "objects": {}}
    m = re.search(r"Total number of mesh elements:\s*(\d+)", text)
    if m:
        out["total_mesh_elements"] = int(m.group(1))
    for line in text.splitlines():
        if "|" not in line:
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 3 or not parts[0] or parts[0].startswith("Total"):
            continue
        try:
            num_tets = int(parts[1])
        except ValueError:
            continue
        row: dict[str, Any] = {"num_tets": num_tets}
        numeric_cols = ("min_edge_length", "max_edge_length", "rms_edge_length", "min_tet_vol", "max_tet_vol", "mean_tet_vol")
        for name, raw in zip(numeric_cols, parts[2:]):
            try:
                row[name] = float(raw)
            except ValueError:
                pass
        out["objects"][parts[0]] = row
    return out


def parse_adaptive_passes(profile_text: str) -> list[dict[str, Any]]:
    """Extract adaptive pass -> tetrahedra count from an AEDT solver ``*.profile`` text."""
    passes: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in profile_text.splitlines():
        m = re.search(r"Name='Pass (\d+)'", line)
        if m:
            current = {"pass": int(m.group(1)), "tetrahedra": None}
            passes.append(current)
            continue
        if current is not None and current["tetrahedra"] is None and "Tetrahedra" in line:
            # AEDT 2026 R1 writes escaped quotes:  'I(1, 2, \'Tetrahedra\', 21795, false)'
            # Older/plain exports may write:       'I(1, 2, 'Tetrahedra', 65, false)'
            m2 = re.search(r"Tetrahedra[\\']*,\s*(\d+)", line)
            if m2:
                current["tetrahedra"] = int(m2.group(1))
    return passes


def collect_sd_losses(results_root: Path) -> dict[str, Any]:
    """Scan a results tree for ``*.sd`` files containing SolidLoss entries (SI watts)."""
    files: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    results_root = Path(results_root)
    if not results_root.exists():
        return {"results_root_exists": False, "files": files, "entries": entries}
    for path in sorted(results_root.rglob("*.sd")):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        parsed = parse_sd_solid_loss(text)
        if not parsed:
            continue
        rel = path.relative_to(results_root).as_posix()
        files.append(
            {
                "relative_path": rel,
                "size_bytes": int(path.stat().st_size),
                "sha256": sha256_file(path),
                "entries": parsed,
            }
        )
        for e in parsed:
            entries.append({**e, "source_file": rel})
    return {"results_root_exists": True, "files": files, "entries": entries}


# ---------------------------------------------------------------------------
# Live AEDT run (lazy PyAEDT import; never executed on import or in unit tests)
# ---------------------------------------------------------------------------
def run_live_model(
    model: ModelSpec,
    setup_spec: SetupSpec,
    project_path: str | Path,
    *,
    aedt_module: Any | None = None,
    echo: bool = True,
    wait_after_release_s: float = 15.0,
) -> dict[str, Any]:
    """Build and solve one benchmark model in a non-graphical AEDT session.

    Always releases the desktop in ``finally``.  Returns a raw live record; it never
    raises for solver/launch failures but records the real error and status instead.
    """
    log = _Log(echo=echo)
    t0 = time.monotonic()
    project_path = Path(project_path)
    project_path.parent.mkdir(parents=True, exist_ok=True)
    design_name = setup_spec.design_name or ("EC_Block" if model.benchmark_id == MODEL_A_ID else "EC_TwoFoil")

    record: dict[str, Any] = {
        "benchmark_id": model.benchmark_id,
        "project_file": str(project_path),
        "aedt_version_requested": setup_spec.aedt_version,
        "solution_type_requested": setup_spec.solution_type,
        "design_name": design_name,
        "started_at_utc": _utc_now(),
        "pids_before": ansysedt_pids(),
        "launch": {},
        "material": {},
        "geometry": {},
        "boundaries": [],
        "eddy_effects": {},
        "mesh_operations": {},
        "setup": {},
        "solve": {"attempted": False},
        "aedt_messages": [],
        "mesh": {"statistics": None, "statistics_text": None, "adaptive_passes": []},
        "report_quantities": {},
        "pyaedt_solution_data": [],
        "sd_files": [],
        "release": {},
        "pids_after": [],
        "status": STATUS_FAILED,
        "error": None,
        "live_log_tail": [],
    }
    m3d: Any = None
    owned_pid: int | None = None
    launch_ok = False
    try:
        if aedt_module is None:
            import ansys.aedt.core as aedt_module  # type: ignore
        record["pyaedt_version"] = str(getattr(aedt_module, "__version__", None))
        log(f"launching Maxwell3d project={project_path} design={design_name} solution_type={setup_spec.solution_type}")
        m3d = aedt_module.Maxwell3d(
            project=str(project_path),
            design=design_name,
            solution_type=setup_spec.solution_type,
            version=setup_spec.aedt_version,
            non_graphical=True,
            new_desktop=True,
            close_on_exit=True,
        )
        launch_ok = True
        desktop = getattr(m3d, "desktop_class", None)
        try:
            owned_pid = int(getattr(desktop, "aedt_process_id", None))
        except (TypeError, ValueError):
            owned_pid = None
        record["launch"] = {
            "ok": True,
            "solution_type_runtime": str(getattr(m3d, "solution_type", None)),
            "design_type": str(getattr(m3d, "design_type", None)),
            "project_name": str(getattr(m3d, "project_name", None)),
            "design_name": str(getattr(m3d, "design_name", None)),
            "aedt_version_id": str(getattr(desktop, "aedt_version_id", None)),
            "aedt_process_id": owned_pid,
            "pids_after_launch": ansysedt_pids(),
            "elapsed_s": round(time.monotonic() - t0, 2),
        }
        log(f"launched: runtime solution_type={record['launch']['solution_type_runtime']} pid={owned_pid}")

        # --- material -------------------------------------------------------
        m3d.modeler.model_units = "mm"
        mat = m3d.materials.add_material(model.material_name)
        mat.conductivity = float(model.sigma_s_per_m)
        try:
            mat.update()
        except Exception as exc:  # recorded, not fatal
            record["material"]["update_error"] = repr(exc)
        cond = getattr(mat, "conductivity", None)
        cond_value = getattr(cond, "value", cond)
        try:
            cond_value = float(cond_value)
        except (TypeError, ValueError):
            cond_value = str(cond_value)
        record["material"] = {
            "name": model.material_name,
            "conductivity_s_per_m_set": float(model.sigma_s_per_m),
            "conductivity_s_per_m_readback": cond_value,
            **{k: v for k, v in record["material"].items() if k == "update_error"},
        }

        # --- geometry -------------------------------------------------------
        boxes: dict[str, Any] = {}
        for c in model.conductors:
            box = m3d.modeler.create_box(
                origin=list(c.origin_mm), sizes=list(c.size_mm), name=c.name, material=model.material_name
            )
            if not box:
                raise RuntimeError(f"modeler.create_box returned a falsy result for {c.name}")
            boxes[c.name] = box
        region = m3d.modeler.create_region(
            pad_value=[0.0, 0.0, model.region_pad_y_mm, model.region_pad_y_mm, model.region_pad_z_mm, model.region_pad_z_mm],
            pad_type="Absolute Offset",
            name=model.region_name,
        )
        if not region:
            raise RuntimeError("modeler.create_region returned a falsy result")
        try:
            region_bbox = _jsonable(region.bounding_box)
        except Exception:
            region_bbox = None
        record["geometry"] = {
            "model_units": "mm",
            "conductors": [c.to_dict() for c in model.conductors],
            "air_region": {
                "name": model.region_name,
                "pad_mm_plus_minus_x": 0.0,
                "pad_mm_y": model.region_pad_y_mm,
                "pad_mm_z": model.region_pad_z_mm,
                "pad_type": "Absolute Offset",
                "bounding_box_mm": region_bbox,
                "note": "Zero padding along +/-X makes both X end faces border the problem-region edge (required for external Current terminals).",
            },
            "object_names": _jsonable(list(getattr(m3d.modeler, "object_names", []) or [])),
        }
        log(f"geometry created: {record['geometry']['object_names']}")

        # --- current terminals ---------------------------------------------
        boundaries: list[dict[str, Any]] = []
        for c in model.conductors:
            x_min = float(c.origin_mm[0])
            x_max = x_min + float(c.size_mm[0])
            faces = m3d.modeler.get_object_faces(c.name)
            centroids: dict[int, list[float]] = {}
            for fid in faces:
                centre = m3d.modeler.get_face_center(fid)
                centroids[int(fid)] = [round(float(v), 6) for v in centre]
            f_xmin = [f for f, ctr in centroids.items() if abs(ctr[0] - x_min) < 1e-6]
            f_xmax = [f for f, ctr in centroids.items() if abs(ctr[0] - x_max) < 1e-6]
            if len(f_xmin) != 1 or len(f_xmax) != 1:
                raise RuntimeError(
                    f"terminal face selection ambiguous for {c.name}: xmin={f_xmin} xmax={f_xmax} centroids={centroids}"
                )
            if c.current_direction == "+x":
                inlet_face, outlet_face = f_xmin[0], f_xmax[0]
            else:
                inlet_face, outlet_face = f_xmax[0], f_xmin[0]
            amp = f"{float(c.current_a):.12g}A"
            b_in = m3d.assign_current(
                assignment=[inlet_face], amplitude=amp, phase="0deg", solid=True,
                swap_direction=False, name=f"{c.name}_I_in",
            )
            b_out = m3d.assign_current(
                assignment=[outlet_face], amplitude=amp, phase="0deg", solid=True,
                swap_direction=True, name=f"{c.name}_I_out",
            )
            boundaries.append(
                {
                    "conductor": c.name,
                    "face_centroids_mm": {str(k): v for k, v in centroids.items()},
                    "inlet_face": {"id": int(inlet_face), "swap_direction": False, "boundary": str(b_in.name), "props": _jsonable(b_in.props)},
                    "outlet_face": {"id": int(outlet_face), "swap_direction": True, "boundary": str(b_out.name), "props": _jsonable(b_out.props)},
                    "current_direction": c.current_direction,
                }
            )
        record["boundaries"] = boundaries
        log(f"current terminals assigned on {len(model.conductors)} conductor(s)")

        # --- eddy effects ---------------------------------------------------
        names = [c.name for c in model.conductors]
        eddy_ok = m3d.eddy_effects_on(assignment=names, enable_eddy_effects=True, enable_displacement_current=False)
        record["eddy_effects"] = {
            "assignment": names,
            "enable_eddy_effects": True,
            "enable_displacement_current": False,
            "returned": _jsonable(eddy_ok),
        }

        # --- mesh operation (optional skin-depth mesh) ----------------------
        if setup_spec.use_skin_depth_mesh:
            skin = m3d.mesh.assign_skin_depth(
                assignment=names,
                skin_depth=f"{setup_spec.skin_depth_mm}mm",
                triangulation_max_length=f"{setup_spec.triangulation_max_length_mm}mm",
                layers_number=str(setup_spec.skin_layers),
                name="skin_depth_mesh",
            )
            record["mesh_operations"] = {
                "skin_depth_mesh": {
                    "requested": {
                        "skin_depth_mm": setup_spec.skin_depth_mm,
                        "triangulation_max_length_mm": setup_spec.triangulation_max_length_mm,
                        "layers_number": setup_spec.skin_layers,
                        "assignment": names,
                    },
                    "returned": _jsonable(getattr(skin, "name", skin)),
                    "meshoperation_names": _jsonable(list(getattr(m3d.mesh, "meshoperation_names", []) or [])),
                }
            }
        else:
            record["mesh_operations"] = {"skin_depth_mesh": None}

        # --- setup + discrete frequency sweep ------------------------------
        setup = m3d.create_setup(name=setup_spec.setup_name, setup_type="EddyCurrent")
        if not setup:
            raise RuntimeError("create_setup returned a falsy setup")
        sweep_freqs = setup_spec.sweep_frequencies_hz()
        has_sweep = len(sweep_freqs) > 0
        setup.props["HasSweepSetup"] = bool(has_sweep)
        setup.props["Frequency"] = _freq_to_aedt_string(setup_spec.adaptive_frequency_hz)
        setup.props["MaximumPasses"] = int(setup_spec.maximum_passes)
        setup.props["MinimumPasses"] = int(setup_spec.minimum_passes)
        setup.props["PercentError"] = float(setup_spec.percent_error)
        setup.props["PercentRefinement"] = float(setup_spec.percent_refinement)
        setup.props["UseHighOrderShapeFunc"] = bool(setup_spec.use_high_order_shape_func)
        setup.update()
        sweep_records: list[dict[str, Any]] = []
        for f in sweep_freqs:
            sweep = setup.add_eddy_current_sweep(
                sweep_type="SinglePoints",
                start_frequency=float(f),
                stop_frequency=float(f),
                step_size=1,
                units="Hz",
                clear=False,
                save_all_fields=False,
            )
            if sweep is False:
                raise RuntimeError(f"add_eddy_current_sweep returned False for {f} Hz")
            sweep_records.append({"frequency_hz": float(f), "returned": _jsonable(getattr(sweep, "name", sweep))})
        if has_sweep:
            setup.update()
        try:
            sweeps_dump = [
                {"name": str(getattr(s, "name", s)), "props": _jsonable(getattr(s, "props", None))} for s in (setup.sweeps or [])
            ]
        except Exception as exc:
            sweeps_dump = [{"dump_error": repr(exc)}]
        record["setup"] = {
            "name": setup_spec.setup_name,
            "props": _jsonable(setup.props),
            "sweep_subranges_added": sweep_records,
            "sweeps_readback": sweeps_dump,
            "requested": setup_spec.to_dict(),
            "sweep_frequencies_hz": list(sweep_freqs),
        }
        log(
            f"setup '{setup_spec.setup_name}' freq={setup.props['Frequency']} max_passes={setup.props['MaximumPasses']} "
            f"sweep_points={sweep_freqs}"
        )

        saved = m3d.save_project()
        record["setup"]["project_saved_before_solve"] = bool(saved)

        # --- solve ----------------------------------------------------------
        record["solve"]["attempted"] = True
        t_solve = time.monotonic()
        analyze_ret = m3d.analyze(setup=setup_spec.setup_name, cores=int(setup_spec.cores), use_auto_settings=False, blocking=True)
        solve_s = round(time.monotonic() - t_solve, 2)
        try:
            is_solved = bool(setup.is_solved)
        except Exception:
            is_solved = False
        record["solve"].update(
            {
                "analyze_returned": bool(analyze_ret) if analyze_ret is not None else None,
                "is_solved": is_solved,
                "solve_s": solve_s,
                "cores": int(setup_spec.cores),
            }
        )
        log(f"analyze returned={analyze_ret!r} is_solved={is_solved} solve_s={solve_s}")

        messages: list[str] = []
        try:
            messages = [str(x) for x in m3d.odesktop.GetMessages(m3d.project_name, m3d.design_name, 0)]
        except Exception as exc:
            record["solve"]["messages_error"] = repr(exc)
        record["aedt_messages"] = messages
        for msg in messages[-12:]:
            log("AEDT: " + msg.replace("\n", " ")[:300])

        results_root = project_path.with_suffix(".aedtresults")
        if is_solved:
            # mesh statistics
            try:
                ms_path = project_path.parent / f"{project_path.stem}_meshstats.ms"
                exported = m3d.export_mesh_stats(setup=setup_spec.setup_name, variations="", output_file=str(ms_path))
                ms_text = Path(exported).read_text(encoding="utf-8", errors="replace") if Path(exported).exists() else ""
                record["mesh"]["statistics"] = parse_mesh_stats(ms_text)
                record["mesh"]["statistics_text"] = ms_text
            except Exception as exc:
                record["mesh"]["statistics_error"] = repr(exc)

            # report quantities
            for cat in ("AC Magnetic", "EddyCurrent"):
                try:
                    record["report_quantities"][cat] = _jsonable(
                        m3d.post.available_report_quantities(report_category=cat, display_type="Data Table")
                    )
                except Exception as exc:
                    record["report_quantities"][cat] = {"error": repr(exc)}

            # PyAEDT solution data (display-unit scaled; cross-checked against .sd)
            sweep_names: list[str] = []
            try:
                sweep_names = _jsonable(list(m3d.setup_sweeps_names or []))
            except Exception as exc:
                record["solve"]["setup_sweeps_names_error"] = repr(exc)
            record["solve"]["setup_sweeps_names"] = sweep_names
            candidate_sweeps = [f"{setup_spec.setup_name} : LastAdaptive"]
            if sweep_names and any("Sweep" in str(s) for s in sweep_names):
                candidate_sweeps.append(f"{setup_spec.setup_name} : Sweep")
            for sweep_name in candidate_sweeps:
                for expr in ("SolidLoss", "CoreLoss"):
                    entry: dict[str, Any] = {"setup_sweep_name": sweep_name, "expression": expr, "report_category": "AC Magnetic"}
                    try:
                        data = m3d.post.get_solution_data(
                            expressions=expr, setup_sweep_name=sweep_name, report_category="AC Magnetic", context=""
                        )
                        if not data:
                            entry["available"] = False
                            record["pyaedt_solution_data"].append(entry)
                            continue
                        raw = data.get_expression_data(formula="real")
                        entry.update(
                            {
                                "available": True,
                                "primary_sweep_values": _jsonable(list(data.primary_sweep_values)),
                                "values": _jsonable(raw),
                            }
                        )
                    except Exception as exc:
                        entry["available"] = False
                        entry["error"] = repr(exc)[:300]
                    record["pyaedt_solution_data"].append(entry)

            try:
                m3d.save_project()
                record["solve"]["project_saved_after_solve"] = True
            except Exception as exc:
                record["solve"]["project_saved_after_solve"] = False
                record["solve"]["project_saved_after_solve_error"] = repr(exc)

        # collect raw .sd results and profile/convergence even on partial runs
        try:
            sd = collect_sd_losses(results_root)
            record["sd_files"] = sd["files"]
            record["sd_entries"] = sd["entries"]
            record["results_root"] = str(results_root)
            record["results_root_exists"] = sd["results_root_exists"]
        except Exception as exc:
            record["sd_collect_error"] = repr(exc)
        try:
            profiles = sorted(results_root.rglob("*.profile"))
            record["mesh"]["profile_files"] = [p.relative_to(results_root).as_posix() for p in profiles]
            if profiles:
                prof_text = profiles[0].read_text(encoding="utf-8", errors="replace")
                record["mesh"]["adaptive_passes"] = parse_adaptive_passes(prof_text)
                record["mesh"]["profile_converged_footnote"] = "Adaptive Passes converged" in prof_text
                record["mesh"]["profile_file"] = profiles[0].relative_to(results_root).as_posix()
                record["mesh"]["profile_size_bytes"] = int(profiles[0].stat().st_size)
            else:
                record["mesh"]["profile_converged_footnote"] = None
        except Exception as exc:
            record["mesh"]["profile_error"] = repr(exc)

        record["status"] = STATUS_VERIFIED_LIVE if (is_solved and record["solve"].get("analyze_returned")) else STATUS_FAILED
    except Exception as exc:
        record["error"] = repr(exc)
        record["error_traceback_tail"] = traceback.format_exc()[-2500:]
        record["status"] = STATUS_FAILED
        log(f"EXCEPTION: {exc!r}")
    finally:
        if m3d is not None:
            try:
                rel = m3d.release_desktop(close_projects=True, close_desktop=True)
                record["release"] = {"returned": _jsonable(rel), "error": None}
            except Exception as exc:
                record["release"] = {"returned": None, "error": repr(exc)}
        else:
            record["release"] = {"returned": None, "error": "no_desktop_created"}
        # Wait for our own process to disappear; never kill pre-existing/unrelated PIDs.
        deadline = time.monotonic() + max(0.0, float(wait_after_release_s))
        while owned_pid is not None and owned_pid in ansysedt_pids() and time.monotonic() < deadline:
            time.sleep(0.5)
        pids_after = ansysedt_pids()
        record["pids_after"] = pids_after
        record["release"]["owned_pid"] = owned_pid
        record["release"]["owned_pid_gone"] = (owned_pid not in pids_after) if owned_pid is not None else None
        if not launch_ok:
            record["status"] = STATUS_FAILED if record["error"] else STATUS_BLOCKED
        record["finished_at_utc"] = _utc_now()
        record["wall_s"] = round(time.monotonic() - t0, 2)
        record["live_log_tail"] = log.tail()
    return record


# ---------------------------------------------------------------------------
# Derived compact record, post-checks and artifact writing
# ---------------------------------------------------------------------------
def _requested_frequency_matches(found: float, requested: Iterable[float], rel_tol: float = 1e-6) -> bool:
    return any(math.isclose(float(found), float(r), rel_tol=rel_tol, abs_tol=1e-9) for r in requested)


def extract_raw_loss_points(sd_entries: list[dict[str, Any]], requested_freqs: Iterable[float]) -> tuple[list[dict[str, Any]], list[str]]:
    """Deduplicate raw ``.sd`` SolidLoss points and keep only requested frequencies.

    Returns ``(points, notes)`` where each point has ``frequency_hz``, ``solid_loss_w``,
    ``sources`` (list of relative ``.sd`` paths) and ``consistent`` (all duplicates agree).
    """
    grouped: dict[float, list[dict[str, Any]]] = {}
    notes: list[str] = []
    for e in sd_entries:
        freq = float(e["frequency_hz"])
        if not _requested_frequency_matches(freq, requested_freqs):
            notes.append(f"ignored .sd SolidLoss entry at unrequested frequency {freq} Hz")
            continue
        key = None
        for existing in grouped:
            if math.isclose(existing, freq, rel_tol=1e-6, abs_tol=1e-9):
                key = existing
                break
        grouped.setdefault(key if key is not None else freq, []).append(e)
    points: list[dict[str, Any]] = []
    for freq in sorted(grouped):
        items = grouped[freq]
        values = [float(i["solid_loss_w"]) for i in items]
        consistent = (max(values) - min(values)) <= 1e-9 * max(1.0, max(abs(v) for v in values))
        if not consistent:
            notes.append(f"inconsistent duplicate SolidLoss values at {freq} Hz: {values}")
        points.append(
            {
                "frequency_hz": freq,
                "solid_loss_w": values[0],
                "duplicate_count": len(values),
                "consistent": consistent,
                "sources": sorted({str(i.get("source_file")) for i in items}),
            }
        )
    return points, notes


def _crosscheck_pyaedt_units(
    pyaedt_entries: list[dict[str, Any]], raw_points: list[dict[str, Any]]
) -> dict[str, Any]:
    """Infer the display-unit scale between PyAEDT report values and raw SI watts."""
    usable = [
        e
        for e in pyaedt_entries
        if e.get("available") and e.get("expression") == "SolidLoss" and isinstance(e.get("values"), list) and len(e["values"]) >= 2
    ]
    if not usable or not raw_points:
        return {"available": False}
    # Prefer the sweep table when it has one value per requested point, otherwise LastAdaptive.
    chosen = None
    for e in usable:
        if "Sweep" in str(e.get("setup_sweep_name", "")) and len(e["values"][1]) == len(raw_points):
            chosen = e
            break
    if chosen is None:
        for e in usable:
            if len(e["values"][1]) == len(raw_points):
                chosen = e
                break
    if chosen is None:
        chosen = usable[0]
    try:
        pv = sorted(float(v) for v in chosen["values"][1])
    except (TypeError, ValueError):
        return {"available": False}
    raw_sorted = sorted(float(p["solid_loss_w"]) for p in raw_points)
    if len(pv) != len(raw_sorted) or any(v == 0.0 for v in pv):
        return {"available": False, "reason": "count mismatch or zero PyAEDT value", "pyaedt_count": len(pv), "raw_count": len(raw_sorted)}
    ratios = [r / v for r, v in zip(raw_sorted, pv)]
    ratio_med = sorted(ratios)[len(ratios) // 2]
    rel_spread = (max(ratios) - min(ratios)) / abs(ratio_med) if ratio_med else float("inf")
    return {
        "available": True,
        "setup_sweep_name": chosen["setup_sweep_name"],
        "pyaedt_values_sorted": pv,
        "raw_watts_sorted": raw_sorted,
        "raw_over_pyaedt_ratio": ratios,
        "inferred_display_unit_scale_to_watt": ratio_med,
        "inferred_pyaedt_display_unit": {1.0: "W", 1e-3: "mW", 1e-6: "uW"}.get(round(ratio_med, 12), f"{ratio_med} W"),
        "max_relative_spread": rel_spread,
        "consistent": rel_spread <= 0.01,
    }


def build_compact_record(
    model: ModelSpec,
    setup_spec: SetupSpec,
    live: dict[str, Any],
    *,
    amplitude_convention: str = "peak",
) -> dict[str, Any]:
    """Combine the live record with raw losses, analytic references and post-checks.

    Does not touch the filesystem.  ``status`` is recomputed from recorded evidence;
    ``VERIFIED_LIVE`` requires every post-check to pass.
    """
    messages = [str(m) for m in live.get("aedt_messages", [])]
    joined = "\n".join(messages)
    solve = live.get("solve", {}) or {}
    launch = live.get("launch", {}) or {}
    is_solved = bool(solve.get("is_solved"))
    solve_completed = bool(is_solved and solve.get("analyze_returned") and live.get("status") != STATUS_FAILED)
    error_messages = [m for m in messages if "[error]" in m.lower()]
    normal_completion = "Normal completion of simulation" in joined
    adaptive_warning = "Adaptive Passes did not converge" in joined

    raw_entries = live.get("sd_entries", []) or []
    # AEDT also writes indexed loss tables (leading column 1..N = solution/pass index, not a
    # frequency) next to the frequency-resolved *.sd files.  Keep them verbatim but apart.
    indexed_entries: list[dict[str, Any]] = []
    freq_entries: list[dict[str, Any]] = []
    for e in raw_entries:
        lead = float(e.get("frequency_hz", -1.0))
        is_index = lead.is_integer() and 1.0 <= lead <= 50.0 and not _requested_frequency_matches(lead, setup_spec.frequencies_hz)
        (indexed_entries if is_index else freq_entries).append(e)
    indexed_entries.sort(key=lambda e: (str(e.get("source_file", "")), float(e["frequency_hz"])))
    raw_points, raw_notes = extract_raw_loss_points(freq_entries, setup_spec.frequencies_hz)
    raw_freqs = [p["frequency_hz"] for p in raw_points]

    conductors = model.conductors
    r_dc_single = dc_resistance_ohm(
        conductors[0].size_mm[0] * 1e-3, conductors[0].size_mm[1] * 1e-3, conductors[0].size_mm[2] * 1e-3, model.sigma_s_per_m
    )
    current_a = float(conductors[0].current_a)
    all_equal_currents = all(math.isclose(float(c.current_a), current_a, rel_tol=1e-12) for c in conductors)

    results: list[dict[str, Any]] = []
    for p in raw_points:
        f = float(p["frequency_hz"])
        r_ac = loss_to_resistance_ohm(p["solid_loss_w"], current_a, convention=amplitude_convention)
        r_dc_total = r_dc_single * len(conductors)
        entry: dict[str, Any] = {
            "frequency_hz": f,
            "raw_solid_loss_w": p["solid_loss_w"],
            "sources": p["sources"],
            "duplicate_count": p["duplicate_count"],
            "raw_consistent": p["consistent"],
            "r_dc_uniform_total_ohm": r_dc_total,
            "r_ac_total_ohm": r_ac,
            "r_ac_over_r_dc_total": r_ac / r_dc_total,
            "amplitude_convention": amplitude_convention,
        }
        if len(conductors) == 1:
            ref = analytic_point(
                f,
                length_m=conductors[0].size_mm[0] * 1e-3,
                width_m=conductors[0].size_mm[1] * 1e-3,
                thickness_m=conductors[0].size_mm[2] * 1e-3,
                sigma_s_per_m=model.sigma_s_per_m,
                condition=model.matching_reference,
                current_a=current_a,
            )
            alt = analytic_point(
                f,
                length_m=conductors[0].size_mm[0] * 1e-3,
                width_m=conductors[0].size_mm[1] * 1e-3,
                thickness_m=conductors[0].size_mm[2] * 1e-3,
                sigma_s_per_m=model.sigma_s_per_m,
                condition=model.trailing_reference,
                current_a=current_a,
            )
            entry["analytic_matching"] = ref
            entry["analytic_alternative_other_field_boundary"] = alt
            entry["error_vs_matching_analytic_pct"] = relative_error_pct(entry["r_ac_over_r_dc_total"], ref["field_factor_r_ac_over_r_dc"])
            entry["error_vs_alternative_analytic_pct"] = relative_error_pct(
                entry["r_ac_over_r_dc_total"], alt["field_factor_r_ac_over_r_dc"]
            )
        else:
            # Two (or more) equal foils with equal and opposite currents: each foil has the
            # same loss; total loss = N * single-foil loss -> single-foil R_ac = P_total / (N * 0.5 * I^2).
            n = len(conductors)
            r_ac_single = r_ac / n
            ref = analytic_point(
                f,
                length_m=conductors[0].size_mm[0] * 1e-3,
                width_m=conductors[0].size_mm[1] * 1e-3,
                thickness_m=conductors[0].size_mm[2] * 1e-3,
                sigma_s_per_m=model.sigma_s_per_m,
                condition=model.matching_reference,
                current_a=current_a,
            )
            alt = analytic_point(
                f,
                length_m=conductors[0].size_mm[0] * 1e-3,
                width_m=conductors[0].size_mm[1] * 1e-3,
                thickness_m=conductors[0].size_mm[2] * 1e-3,
                sigma_s_per_m=model.sigma_s_per_m,
                condition=model.trailing_reference,
                current_a=current_a,
            )
            entry["r_dc_uniform_per_foil_ohm"] = r_dc_single
            entry["r_ac_per_foil_ohm"] = r_ac_single
            entry["r_ac_over_r_dc_per_foil"] = r_ac_single / r_dc_single
            entry["analytic_matching"] = ref
            entry["analytic_alternative_other_field_boundary"] = alt
            entry["error_vs_matching_analytic_pct"] = relative_error_pct(r_ac_single / r_dc_single, ref["field_factor_r_ac_over_r_dc"])
            entry["error_vs_alternative_analytic_pct"] = relative_error_pct(r_ac_single / r_dc_single, alt["field_factor_r_ac_over_r_dc"])
            entry["assumption"] = "Foils identical with equal |current| and equal loss; only the summed SolidLoss is reported."
        results.append(entry)

    # Mesh statistics / convergence
    mesh_stats = ((live.get("mesh") or {}).get("statistics") or {}) if isinstance(live.get("mesh"), dict) else {}
    copper_tets = {
        name: row.get("num_tets")
        for name, row in (mesh_stats.get("objects") or {}).items()
        if name in {c.name for c in conductors}
    }
    mesh_ok = bool(mesh_stats.get("total_mesh_elements")) and bool(copper_tets) and all(bool(v) for v in copper_tets.values())

    # PyAEDT unit cross-check
    unit_crosscheck = _crosscheck_pyaedt_units(live.get("pyaedt_solution_data", []) or [], raw_points)

    # --- post-checks --------------------------------------------------------
    checks: dict[str, dict[str, Any]] = {}

    def add_check(name: str, passed: bool, detail: str, **extra: Any) -> None:
        checks[name] = {"passed": bool(passed), "detail": detail, **extra}

    add_check(
        "solve_completed",
        solve_completed,
        "analyze() returned True and setup.is_solved is True",
        analyze_returned=solve.get("analyze_returned"),
        is_solved=is_solved,
    )
    add_check(
        "normal_completion_message",
        bool(normal_completion and not error_messages),
        "AEDT message log contains 'Normal completion of simulation' and no '[error]' entries after solve",
        normal_completion_found=normal_completion,
        error_message_count=len(error_messages),
    )
    profile_footnote = (live.get("mesh") or {}).get("profile_converged_footnote")
    add_check(
        "adaptive_mesh_converged",
        bool(is_solved and not adaptive_warning and profile_footnote is not False),
        "No 'Adaptive Passes did not converge based on specified criteria' warning in AEDT messages and solver profile does not contradict convergence",
        non_convergence_warning_present=bool(adaptive_warning),
        profile_converged_footnote=profile_footnote,
        adaptive_passes_recorded=len((live.get("mesh") or {}).get("adaptive_passes", []) or []),
    )
    add_check(
        "mesh_statistics_captured",
        bool(is_solved and mesh_ok),
        "export_mesh_stats exported total element count and conductor tetrahedra counts",
        total_mesh_elements=mesh_stats.get("total_mesh_elements"),
        conductor_tets=copper_tets,
    )
    expected_count = len(set(setup_spec.frequencies_hz))
    add_check(
        "raw_loss_points_complete",
        bool(
            raw_points
            and len(raw_points) == expected_count
            and all(_requested_frequency_matches(f, setup_spec.frequencies_hz) for f in raw_freqs)
            and all(p["solid_loss_w"] > 0 and p["consistent"] for p in raw_points)
        ),
        "Raw solver *.sd SolidLoss (W) parsed for every requested frequency with consistent duplicates",
        requested_frequencies_hz=list(setup_spec.frequencies_hz),
        raw_frequencies_hz=raw_freqs,
        notes=raw_notes,
    )
    add_check(
        "pyaedt_sd_unit_crosscheck",
        bool(unit_crosscheck.get("available") and unit_crosscheck.get("consistent")),
        "PyAEDT get_solution_data SolidLoss values agree with raw .sd watts by one constant unit factor",
        **{k: v for k, v in unit_crosscheck.items() if k not in ("raw_watts_sorted", "pyaedt_values_sorted")},
    )
    freqs = [r["frequency_hz"] for r in results]
    if len(results) >= 2:
        monotonic = all(
            results[i + 1]["r_ac_total_ohm"] >= results[i]["r_ac_total_ohm"] * (1.0 - 1e-9) for i in range(len(results) - 1)
        )
        add_check(
            "r_ac_non_decreasing_with_frequency",
            bool(monotonic),
            "Extracted R_ac is non-decreasing over the solved frequency points",
            r_ac_total_ohm=[r["r_ac_total_ohm"] for r in results],
            applicable=True,
        )
    else:
        add_check(
            "r_ac_non_decreasing_with_frequency",
            True,
            "Not applicable: fewer than two solved frequency points in this run (trend check skipped).",
            applicable=False,
        )
    if results and results[0]["frequency_hz"] <= 1.0e4:
        low = results[0]
        ref_factor = low["analytic_matching"]["field_factor_r_ac_over_r_dc"]
        err = relative_error_pct(low["r_ac_over_r_dc_total"], ref_factor)
        add_check(
            "low_frequency_dc_scale_consistency",
            abs(err) <= 10.0,
            "Lowest frequency (<= 10 kHz) R_ac/R_dc within 10% of the 1-D reference (validates peak-amplitude convention and R_dc scale)",
            frequency_hz=low["frequency_hz"],
            fem_ratio=low["r_ac_over_r_dc_total"],
            analytic_ratio=ref_factor,
            error_pct=err,
            tolerance_pct=10.0,
            applicable=True,
        )
    else:
        add_check(
            "low_frequency_dc_scale_consistency",
            True,
            "Not applicable: no solved frequency <= 10 kHz in this run, so the DC-scale point is not available (reported as skipped, not as passed evidence).",
            applicable=False,
        )
    high_freq_ok = False
    if results:
        high = results[-1]
        err = high["error_vs_matching_analytic_pct"]
        high_freq_ok = abs(err) <= 20.0
        add_check(
            "highest_frequency_within_20pct_of_analytic",
            high_freq_ok,
            "Highest solved frequency R_ac/R_dc within 20% of the matching 1-D reference (finite-width/end/fringing effects expected small)",
            frequency_hz=high["frequency_hz"],
            fem_ratio=high["r_ac_over_r_dc_total"] if len(conductors) == 1 else high["r_ac_over_r_dc_per_foil"],
            analytic_ratio=high["analytic_matching"]["field_factor_r_ac_over_r_dc"],
            error_pct=err,
            tolerance_pct=20.0,
        )
    else:
        add_check("highest_frequency_within_20pct_of_analytic", False, "no raw loss points")

    required_for_verified = (
        "solve_completed",
        "normal_completion_message",
        "adaptive_mesh_converged",
        "mesh_statistics_captured",
        "raw_loss_points_complete",
        "pyaedt_sd_unit_crosscheck",
        "r_ac_non_decreasing_with_frequency",
        "low_frequency_dc_scale_consistency",
        "highest_frequency_within_20pct_of_analytic",
    )
    failed_checks = [n for n in required_for_verified if not checks.get(n, {}).get("passed")]
    if solve_completed and not failed_checks:
        status = STATUS_VERIFIED_LIVE
    elif solve_completed or live.get("solve", {}).get("attempted"):
        status = STATUS_UNVERIFIED_LIVE if solve_completed else STATUS_FAILED
    else:
        status = live.get("status") if live.get("status") in (STATUS_FAILED, STATUS_BLOCKED) else STATUS_FAILED
    if live.get("error") and not solve_completed:
        status = STATUS_FAILED

    setup_props = ((live.get("setup") or {}).get("props") or {}) if isinstance(live.get("setup"), dict) else {}
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "benchmark_id": model.benchmark_id,
        "capability": CAPABILITY,
        "source_tier": SOURCE_TIER,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "status": status,
        "verified_live": status == STATUS_VERIFIED_LIVE,
        "status_reason": (
            "Real Maxwell 3D AC Magnetic (EddyCurrent) solve completed and all recorded post-checks passed."
            if status == STATUS_VERIFIED_LIVE
            else ("Solve completed but post-checks failed: " + ", ".join(failed_checks))
            if solve_completed
            else f"No completed solve: {live.get('error') or 'see solve section'}"
        ),
        "failed_postchecks": failed_checks,
        "postchecks": checks,
        "description": model.description,
        "model": {
            **model.to_dict(),
            "geometry_conductors": [
                {
                    "name": c.name,
                    "origin_mm": list(c.origin_mm),
                    "size_mm": list(c.size_mm),
                    "current_a_peak": c.current_a,
                    "current_direction": c.current_direction,
                    "material": c.material,
                }
                for c in model.conductors
            ],
            "material": live.get("material", {}),
            "air_region": (live.get("geometry") or {}).get("air_region"),
            "object_names": (live.get("geometry") or {}).get("object_names"),
        },
        "excitation": {
            "type": "Current terminals on both X end faces of each conductor (IsSolid=True, phase 0deg)",
            "amplitude_a": current_a,
            "amplitude_convention": amplitude_convention,
            "loss_convention": f"R_ac = {'2*P/I^2 (peak phasor)' if amplitude_convention == 'peak' else 'P/I^2 (rms)'}",
            "terminals": live.get("boundaries", []),
            "eddy_effects": live.get("eddy_effects", {}),
            "field_boundary_interpretation": (
                "Isolated full-width conductor in free space with symmetric antisymmetric fields on its two wide faces; "
                "primary analytic reference F_R = Re[(z/2)coth(z/2)] (high-frequency limit t/(2*delta)). "
                "Dowell single-sided-field F_R = Re[z*coth(z)] (limit t/delta) is recorded only as the alternative/contrast."
                if model.benchmark_id == MODEL_A_ID
                else "Two closely coupled opposite-current foils: field ~0 outside the pair and ~I/w inside the gap, so each foil "
                "sees a single-sided field; primary analytic reference is Dowell m=1 F_R = Re[z*coth(z)] (limit t/delta) per foil. "
                "The isolated-foil F_R = Re[(z/2)coth(z/2)] is recorded as contrast."
            ),
        },
        "solver": {
            "engine": "Ansys Maxwell 3D AC Magnetic (created with solution_type='EddyCurrent')",
            "ansysedt_version_requested": setup_spec.aedt_version,
            "aedt_version_id_runtime": launch.get("aedt_version_id"),
            "solution_type_runtime": launch.get("solution_type_runtime"),
            "design_type": launch.get("design_type"),
            "pyaedt_version": live.get("pyaedt_version"),
            "project_name": launch.get("project_name"),
            "design_name": launch.get("design_name"),
            "aedt_process_id": launch.get("aedt_process_id"),
            "non_graphical": True,
            "new_desktop_session": True,
            "cores": solve.get("cores"),
        },
        "setup": {
            "name": setup_spec.setup_name,
            "setup_type_requested": "EddyCurrent",
            "requested": setup_spec.to_dict(),
            "props_readback": setup_props,
            "sweep_subranges_added": (live.get("setup") or {}).get("sweep_subranges_added"),
            "sweeps_readback": (live.get("setup") or {}).get("sweeps_readback"),
            "mesh_operations": live.get("mesh_operations", {}),
            "adaptive_frequency_hz": setup_props.get("Frequency", _freq_to_aedt_string(setup_spec.adaptive_frequency_hz)),
        },
        "solve": {
            "attempted": solve.get("attempted", False),
            "analyze_returned": solve.get("analyze_returned"),
            "is_solved": is_solved,
            "solve_s": solve.get("solve_s"),
            "setup_sweeps_names": solve.get("setup_sweeps_names"),
            "started_at_utc": live.get("started_at_utc"),
            "finished_at_utc": live.get("finished_at_utc"),
            "wall_s_including_launch_and_release": live.get("wall_s"),
            "aedt_message_count": len(messages),
            "aedt_messages": messages,
            "log_tail": live.get("live_log_tail", []),
            "error": live.get("error"),
        },
        "mesh_and_convergence": {
            "statistics": mesh_stats,
            "statistics_raw_text": (live.get("mesh") or {}).get("statistics_text"),
            "adaptive_passes": (live.get("mesh") or {}).get("adaptive_passes", []),
            "profile_file": (live.get("mesh") or {}).get("profile_file"),
            "profile_files": (live.get("mesh") or {}).get("profile_files", []),
            "profile_converged_footnote": profile_footnote,
            "adaptive_converged_warning_present": bool(adaptive_warning),
            "export_error": (live.get("mesh") or {}).get("statistics_error"),
        },
        "report_quantities_available": live.get("report_quantities", {}),
        "raw_extraction": {
            "authoritative_source": "solver raw *.sd file SolidLoss term SL(<watts>), SI time-average watts",
            "sd_files": live.get("sd_files", []),
            "raw_points": raw_points,
            "notes": raw_notes,
            "indexed_loss_table_entries": indexed_entries,
            "indexed_loss_table_note": (
                "Lines from *.sd files whose leading column is a small integer (1..N) rather than a requested frequency; "
                "recorded verbatim for traceability (AEDT solution/pass-indexed loss table) and excluded from R_ac extraction."
            ),
            "pyaedt_solution_data_raw": live.get("pyaedt_solution_data", []),
            "pyaedt_vs_raw_unit_crosscheck": unit_crosscheck,
        },
        "r_dc_uniform_single_conductor_ohm": r_dc_single,
        "current_a": current_a,
        "results": results,
        "raw_cleanup": {},
        "limitations": [
            "Research benchmark coupon only; NOT a PCB winding, via barrel, thermal, insulation or manufacturing model.",
            "Hardware remains NOT_RELEASED; no design release, fabrication or energization is implied.",
            "1-D slab references neglect finite-width edge effects, terminal/contact crowding at the ends and the finite air region.",
            "AEDT 2026 R1 reports the runtime solution type as 'AC Magnetic' even when created with solution_type='EddyCurrent' (same solver as Maxwell EddyCurrent).",
            "Only the total SolidLoss is available in the raw .sd output; per-object split for Model B assumes two identical foils with equal |current|.",
        ],
    }
    return record


def safe_cleanup_workdir(workdir: str | Path, *, allowed_root: str | Path = DEFAULT_TEMP_ROOT) -> dict[str, Any]:
    """Delete a benchmark temp directory after recording size + SHA-256 of every file.

    Refuses to delete anything that is not a ``maxwell_live_*`` direct child of
    ``allowed_root`` (default ``D:\\Temp\\19863\\opencode``).  Returns a manifest.
    """
    workdir = Path(workdir)
    allowed_root = Path(allowed_root)
    resolved = workdir.resolve()
    allowed_resolved = allowed_root.resolve()
    if resolved.parent != allowed_resolved or not resolved.name.startswith("maxwell_live_"):
        raise ValueError(
            f"refusing to delete {resolved}: only direct children named 'maxwell_live_*' of {allowed_resolved} may be removed"
        )
    manifest: dict[str, Any] = {
        "workdir": str(resolved),
        "allowed_root": str(allowed_resolved),
        "existed_before_cleanup": resolved.exists(),
        "removed": False,
        "deleted_file_count": 0,
        "total_bytes_deleted": 0,
        "deleted_files": [],
        "deleted_dirs": [],
        "error": None,
    }
    if not resolved.exists():
        manifest["removed"] = True
        manifest["note"] = "workdir did not exist before cleanup; nothing to delete"
        return manifest
    files = file_manifest(resolved)
    manifest["deleted_files"] = files
    manifest["deleted_file_count"] = len(files)
    manifest["total_bytes_deleted"] = int(sum(int(f.get("size_bytes", 0)) for f in files))
    manifest["deleted_dirs"] = sorted(
        p.relative_to(resolved).as_posix() for p in resolved.rglob("*") if p.is_dir()
    )
    try:
        shutil.rmtree(resolved)
    except Exception as exc:  # pragma: no cover - filesystem dependent
        manifest["error"] = repr(exc)
    manifest["removed"] = not resolved.exists()
    return manifest


def write_json_atomic(path: str | Path, payload: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    os.replace(tmp, path)


REQUIRED_RESULT_KEYS = (
    "schema_version",
    "benchmark_id",
    "capability",
    "source_tier",
    "hardware_release_status",
    "status",
    "verified_live",
    "postchecks",
    "model",
    "solver",
    "setup",
    "solve",
    "mesh_and_convergence",
    "raw_extraction",
    "results",
    "raw_cleanup",
)


def validate_result_record(record: dict[str, Any]) -> list[str]:
    """Return a list of schema violations for a compact benchmark record (empty = valid)."""
    problems: list[str] = []
    if not isinstance(record, dict):
        return ["record must be a dict"]
    for key in REQUIRED_RESULT_KEYS:
        if key not in record:
            problems.append(f"missing required key: {key}")
    if record.get("schema_version") != SCHEMA_VERSION:
        problems.append(f"schema_version must be {SCHEMA_VERSION!r}")
    if record.get("capability") != CAPABILITY:
        problems.append(f"capability must be {CAPABILITY!r}")
    if record.get("source_tier") != SOURCE_TIER:
        problems.append(f"source_tier must be {SOURCE_TIER!r}")
    if record.get("hardware_release_status") != HARDWARE_RELEASE_STATUS:
        problems.append(f"hardware_release_status must be {HARDWARE_RELEASE_STATUS!r}")
    status = record.get("status")
    if status not in VALID_STATUSES:
        problems.append(f"status must be one of {VALID_STATUSES}, got {status!r}")
    if record.get("verified_live") is not (status == STATUS_VERIFIED_LIVE):
        problems.append("verified_live must be True iff status == VERIFIED_LIVE")
    postchecks = record.get("postchecks")
    if not isinstance(postchecks, dict) or not postchecks:
        problems.append("postchecks must be a non-empty dict")
    elif status == STATUS_VERIFIED_LIVE:
        failing = [k for k, v in postchecks.items() if not (isinstance(v, dict) and v.get("passed") is True)]
        if failing:
            problems.append(f"VERIFIED_LIVE with failing/unknown postchecks: {failing}")
    results = record.get("results")
    if not isinstance(results, list):
        problems.append("results must be a list")
    else:
        for i, r in enumerate(results):
            if not isinstance(r, dict):
                problems.append(f"results[{i}] must be a dict")
                continue
            for k in ("frequency_hz", "raw_solid_loss_w", "r_ac_total_ohm", "r_dc_uniform_total_ohm", "r_ac_over_r_dc_total"):
                if k not in r:
                    problems.append(f"results[{i}] missing {k}")
            if isinstance(r.get("r_ac_total_ohm"), (int, float)) and isinstance(r.get("raw_solid_loss_w"), (int, float)):
                # With peak convention R = 2P/I^2; only check positivity/consistency here.
                if r["raw_solid_loss_w"] <= 0 or r["r_ac_total_ohm"] <= 0:
                    problems.append(f"results[{i}] must have positive loss and R_ac")
    solve = record.get("solve")
    if isinstance(solve, dict) and status == STATUS_VERIFIED_LIVE:
        if not (solve.get("analyze_returned") is True and solve.get("is_solved") is True):
            problems.append("VERIFIED_LIVE requires solve.analyze_returned is True and solve.is_solved is True")
    return problems


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _parse_freqs(text: str) -> tuple[float, ...]:
    values = []
    for part in str(text).replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        values.append(float(part))
    if not values:
        raise argparse.ArgumentTypeError("at least one frequency is required")
    return tuple(values)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m planarmag.solvers.maxwell.live_benchmark",
        description="Live Ansys Maxwell 3D AC Magnetic (EddyCurrent) benchmark for a copper block or two parallel foils.",
    )
    parser.add_argument("--model", choices=("A", "B"), required=True, help="A = single copper block, B = two parallel foils with opposite currents")
    parser.add_argument("--workdir", default=None, help="Temporary AEDT working directory (default: D:\\Temp\\19863\\opencode\\maxwell_live_<UTC timestamp>)")
    parser.add_argument("--out-dir", default=None, help="Directory for the compact JSON record (default: <repo>/artifacts/maxwell_v012)")
    parser.add_argument("--out-prefix", default=None, help="Output JSON filename stem (default: maxwell_3d_block_eddy or maxwell_3d_two_foils)")
    parser.add_argument("--freqs", type=_parse_freqs, default=(1.0e3, 1.0e4, 1.0e5, 4.0e5), help="Comma-separated Hz list")
    parser.add_argument("--adaptive-freq", type=float, default=4.0e5, help="Setup/adaptive mesh frequency in Hz (must be in --freqs)")
    parser.add_argument("--max-passes", type=int, default=12)
    parser.add_argument("--min-passes", type=int, default=1)
    parser.add_argument("--percent-error", type=float, default=1.0)
    parser.add_argument("--percent-refinement", type=float, default=25.0)
    parser.add_argument("--skin-depth-mm", type=float, default=0.105)
    parser.add_argument("--tri-max-mm", type=float, default=1.0)
    parser.add_argument("--skin-layers", type=int, default=2)
    parser.add_argument("--no-skin-mesh", action="store_true", help="Disable the conductor skin-depth mesh operation")
    parser.add_argument("--high-order", action="store_true", help="Enable quadratic (high-order) shape functions")
    parser.add_argument("--cores", type=int, default=4)
    parser.add_argument("--aedt-version", default="2026.1")
    parser.add_argument("--cleanup", action="store_true", help="Delete the temporary working directory after recording hashes/sizes")
    parser.add_argument("--no-echo", action="store_true", help="Silence live progress lines")
    # model parameters
    parser.add_argument("--length-mm", type=float, default=20.0)
    parser.add_argument("--width-mm", type=float, default=5.0)
    parser.add_argument("--thickness-mm", type=float, default=0.5)
    parser.add_argument("--gap-mm", type=float, default=0.2, help="Model B insulation gap between foils")
    parser.add_argument("--current-a", type=float, default=1.0)
    parser.add_argument("--sigma", type=float, default=58.0e6, help="Copper conductivity in S/m")
    parser.add_argument("--region-pad-y-mm", type=float, default=6.0)
    parser.add_argument("--region-pad-z-mm", type=float, default=6.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    workdir = Path(args.workdir) if args.workdir else DEFAULT_TEMP_ROOT / f"maxwell_live_{stamp}"
    workdir = workdir.resolve()
    out_dir = Path(args.out_dir) if args.out_dir else REPO_ROOT / DEFAULT_ARTIFACT_REL
    out_prefix = args.out_prefix or ("maxwell_3d_block_eddy" if args.model == "A" else "maxwell_3d_two_foils")

    if args.model == "A":
        model = single_block_model(
            length_mm=args.length_mm, width_mm=args.width_mm, thickness_mm=args.thickness_mm,
            sigma_s_per_m=args.sigma, current_a=args.current_a,
        )
    else:
        model = two_foil_model(
            length_mm=args.length_mm, width_mm=args.width_mm, foil_thickness_mm=args.thickness_mm,
            gap_mm=args.gap_mm, sigma_s_per_m=args.sigma, current_a=args.current_a,
        )
    model = ModelSpec(
        benchmark_id=model.benchmark_id, description=model.description, conductors=model.conductors,
        sigma_s_per_m=model.sigma_s_per_m, material_name=model.material_name,
        region_pad_y_mm=args.region_pad_y_mm, region_pad_z_mm=args.region_pad_z_mm,
        matching_reference=model.matching_reference, trailing_reference=model.trailing_reference,
    )
    setup_spec = SetupSpec(
        frequencies_hz=tuple(args.freqs),
        adaptive_frequency_hz=args.adaptive_freq,
        maximum_passes=args.max_passes,
        minimum_passes=args.min_passes,
        percent_error=args.percent_error,
        percent_refinement=args.percent_refinement,
        use_skin_depth_mesh=not args.no_skin_mesh,
        skin_depth_mm=args.skin_depth_mm,
        triangulation_max_length_mm=args.tri_max_mm,
        skin_layers=args.skin_layers,
        use_high_order_shape_func=bool(args.high_order),
        cores=args.cores,
        aedt_version=args.aedt_version,
    )
    project_path = workdir / f"{out_prefix}.aedt"
    if project_path.exists():
        raise SystemExit(f"refusing to overwrite existing project {project_path}; choose a fresh --workdir")
    workdir.mkdir(parents=True, exist_ok=True)

    live = run_live_model(model, setup_spec, project_path, echo=not args.no_echo)
    record = build_compact_record(model, setup_spec, live)
    record["raw_cleanup"] = {
        "workdir": str(workdir),
        "status": "pending",
        "note": "Temporary AEDT project/mesh/result files are not kept in the repository.",
    }
    if args.cleanup:
        try:
            cleanup = safe_cleanup_workdir(workdir)
        except Exception as exc:
            cleanup = {"workdir": str(workdir), "removed": False, "error": repr(exc)}
        # keep cleanup's own error if any
        record["raw_cleanup"] = {
            **cleanup,
            "status": "deleted_after_hash_manifest" if cleanup.get("removed") else "cleanup_failed",
        }
    json_path = out_dir / f"{out_prefix}.json"
    problems = validate_result_record(record)
    record["schema_validation"] = {"valid": not problems, "problems": problems}
    write_json_atomic(json_path, record)

    print(
        json.dumps(
            {
                "status": record["status"],
                "verified_live": record["verified_live"],
                "failed_postchecks": record["failed_postchecks"],
                "frequencies_hz": [r["frequency_hz"] for r in record["results"]],
                "raw_solid_loss_w": [r["raw_solid_loss_w"] for r in record["results"]],
                "r_ac_total_ohm": [r["r_ac_total_ohm"] for r in record["results"]],
                "r_dc_uniform_total_ohm": record["r_dc_uniform_single_conductor_ohm"] * len(model.conductors),
                "json_path": str(json_path),
                "cleanup_removed": record["raw_cleanup"].get("removed"),
                "cleanup_total_bytes": record["raw_cleanup"].get("total_bytes_deleted"),
            },
            indent=2,
        ),
        flush=True,
    )
    return 0 if (record["solve"].get("is_solved") and not problems) else 2


if __name__ == "__main__":  # pragma: no cover - CLI entry
    sys.exit(main())
