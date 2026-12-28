#!/usr/bin/env python
"""Real FEMM 4.2 2-D planar AC *two-foil proximity* model vs Maxwell 3-D and 1-D references.

What this script does
---------------------
Runs real FEMM 4.2 time-harmonic magnetics (``newdocument(0)``, ``mi_*`` / ``mo_*``,
eddy currents enabled, via :class:`FemmSession` and its built-in cross-process lock)
on the *same cross-section* as the Maxwell 3-D two-foil benchmark
(``artifacts/maxwell_v012/maxwell_3d_two_foils.json``):

* two rectangular copper foils, each 5 mm (width, x) x 0.5 mm (thickness, y),
  separated by a 0.2 mm gap (centre-to-centre 0.7 mm), extrusion depth 20 mm
  (equal to the Maxwell foil length).  ``R_ac/R_dc`` is independent of the 2-D
  extrusion depth; a 1.0 m depth case is included only to confirm the exact linear
  2-D scaling.
* each foil is its own solid block + own series circuit with a real prescribed
  peak current, opposite signs: +1 A (out of page, foil 1 at y = -0.35 mm) and
  -1 A (into page, foil 2 at y = +0.35 mm).  FEMM accepts negative series circuit
  currents and returns complex ``[I, V, flux]`` per circuit.
* air box 30 x 20 mm (half-axes 15 x 10 mm) with homogeneous Dirichlet outer
  boundary ``A = 0``; a wider 60 x 40 mm box is run at 400 kHz as a boundary check.
* frequencies 100 kHz and 400 kHz; copper rho = 1.724e-8 ohm*m (58.0046 MS/m,
  the ``Cduct`` argument is in MS/m); DC 0 Hz anchor; coarse copper mesh
  (0.025 mm vs 0.015 mm) noise check at 400 kHz.

Physical mapping to the Maxwell model
------------------------------------
Maxwell: two 20 x 5 x 0.5 mm foils, gap 0.2 mm, ``cu_foil_1`` at z = 0 carrying
+1 A peak along +x and ``cu_foil_2`` at z = 0.7 mm carrying +1 A along -x.
FEMM cross-section plane = (Maxwell x-width, Maxwell z-thickness): foil 1 at
y = -0.35 mm (+1 A out of page = +length direction) and foil 2 at y = +0.35 mm
(-1 A).  Opposite currents produce a single-sided field per foil (field confined
mostly to the gap), so the matching 1-D reference is Dowell m = 1
(F_R = Re[z coth z]); the two-sided symmetric slab is the isolated-foil contrast.

Outputs / cleanup
-----------------
Compact JSON ``artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json``
(< 300 KB) and ``two_foil_proximity_v015.md``.  Raw ``.fem`` / ``.ans`` files are
staged under ``D:\\Temp\\19863\\opencode\\femm_ac_two_foil_tmp``, SHA-256 hashed and
size-recorded per file, then deleted.  Existing Maxwell / FEMM artifacts are read
only (SHA-256 recorded before/after).  No AEDT run, no git operations.

Honesty boundaries
------------------
This is an L2 2-D FEMM probe, not a production AC adapter, not surrogate training
data, and NOT a re-grading of any Maxwell record; hardware remains NOT_RELEASED.
"""

from __future__ import annotations

import argparse
import cmath
import importlib.metadata
import json
import math
import re
import shutil
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, write_json, write_text  # noqa: E402
from planarmag.solvers.femm.ac_probe import (  # noqa: E402
    FemmAcFoilSpec,
    _cleanup_run_dir,
    _collect_manifest,
    _md_cell,
    _safe_tag,
    ac_reference_factors,
)
from planarmag.solvers.femm.adapter import FemmSession, femm_environment  # noqa: E402

SCHEMA_VERSION = "1.0"
RECORD_ID = "femm_ac_two_foil_proximity_v015"
KIND = "femm_2d_ac_two_foil_proximity_vs_maxwell_3d_and_1d"
STATUS_VERIFIED = "VERIFIED_LIVE_AC_2D_TWO_FOIL"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_FAILED, STATUS_UNVERIFIED)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
DEFAULT_ARTIFACT_DIR = ARTIFACT_DIR
DEFAULT_OUT = ARTIFACT_DIR / "two_foil_proximity_v015.json"
DEFAULT_MD = ARTIFACT_DIR / "two_foil_proximity_v015.md"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_two_foil_tmp")

MAXWELL_TWO_FOILS_REL = Path("artifacts/maxwell_v012/maxwell_3d_two_foils.json")
EXISTING_PROBE_REL = Path("artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json")
CROSSCHECK_V014_REL = Path("artifacts/maxwell_v012/ac_crosscheck_femm2d.json")
SOURCE_ARTIFACTS = {
    "maxwell_two_foils": MAXWELL_TWO_FOILS_REL,
    "femm_ac_single_foil_probe": EXISTING_PROBE_REL,
    "femm2d_maxwell3d_crosscheck_v014": CROSSCHECK_V014_REL,
}

MAX_JSON_BYTES = 300 * 1024

# Gating tolerances
DC_ANCHOR_TOL = 1.0e-3
CURRENT_TOL = 1.0e-5
BLOCK_CURRENT_TOL = 1.0e-5
POWER_TOTAL_TOL = 1.0e-5
POWER_PER_FOIL_TOL = 5.0e-4  # per-foil FEMM block-integral vs circuit-power residual (~3e-5..2e-4 observed from mesh asymmetry); pair total is gated at 1e-5
SYMMETRY_TOL = 1.0e-3  # |R1 - R2| / mean(|R|) for the two mirror-symmetric foils
MESH_NOISE_TOL = 0.01
BOX_SENSITIVITY_TOL = 0.02
DEPTH_SCALING_TOL = 1.0e-3
MAXWELL_AGREE_TOL = 0.10


class TwoFoilFemmError(RuntimeError):
    """Real FEMM/pyfemm failure raised by one two-foil case (never swallowed silently)."""

    def __init__(self, stage: str, message: str, case_id: str | None = None) -> None:
        self.stage = stage
        self.case_id = case_id
        prefix = (
            f"FEMM two-foil case {case_id!r} failed during {stage}: "
            if case_id
            else f"FEMM two-foil model failed during {stage}: "
        )
        super().__init__(prefix + message)


@dataclass(frozen=True)
class TwoFoilSpec:
    """Geometry, material and solver settings for the 2-D opposite-current foil pair."""

    spec_id: str = "two_foil_proximity_5x0.5_gap0.2_depth20mm"
    width_m: float = 5.0e-3
    thickness_m: float = 0.5e-3
    gap_m: float = 0.2e-3
    depth_m: float = 0.02  # 20 mm = Maxwell foil length; R_ac/R_dc is depth invariant in 2-D
    box_half_x_m: float = 15.0e-3
    box_half_y_m: float = 10.0e-3
    wide_box_half_x_m: float = 30.0e-3
    wide_box_half_y_m: float = 20.0e-3
    depth_check_m: float = 1.0
    mesh_copper_m: float = 0.015e-3
    mesh_copper_coarse_m: float = 0.025e-3
    mesh_air_m: float = 0.5e-3
    rho_ohm_m: float = 1.724e-8
    mu_r: float = 1.0
    current_peak_a: float = 1.0
    ac_frequencies_hz: tuple[float, ...] = (100.0e3, 400.0e3)
    precision: float = 1e-9
    min_angle_deg: float = 30.0
    acsolver: int = 0
    foil_1_circuit: str = "foil_1"
    foil_2_circuit: str = "foil_2"

    def __post_init__(self) -> None:
        for name in (
            "width_m",
            "thickness_m",
            "gap_m",
            "depth_m",
            "box_half_x_m",
            "box_half_y_m",
            "wide_box_half_x_m",
            "wide_box_half_y_m",
            "depth_check_m",
            "mesh_copper_m",
            "mesh_copper_coarse_m",
            "mesh_air_m",
            "rho_ohm_m",
            "mu_r",
            "current_peak_a",
        ):
            v = getattr(self, name)
            if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"{name} must be positive and finite, got {v!r}")
        if not (isinstance(self.precision, (int, float)) and math.isfinite(self.precision) and 0 < self.precision < 1):
            raise ValueError(f"precision must be in (0, 1), got {self.precision!r}")
        if not (isinstance(self.min_angle_deg, (int, float)) and 10.0 <= self.min_angle_deg <= 34.0):
            raise ValueError(f"min_angle_deg must be within [10, 34] for FEMM, got {self.min_angle_deg!r}")
        if self.acsolver not in (0, 1):
            raise ValueError(f"acsolver must be 0 or 1, got {self.acsolver!r}")
        half_span_y = 0.5 * self.gap_m + self.thickness_m
        if self.box_half_x_m <= 0.5 * self.width_m + 1e-4:
            raise ValueError("air box must clear the foil width by at least 0.1 mm on each side")
        if self.box_half_y_m <= half_span_y + 1e-4:
            raise ValueError("air box must clear the outer foil faces by at least 0.1 mm")
        if self.wide_box_half_x_m < self.box_half_x_m or self.wide_box_half_y_m < self.box_half_y_m:
            raise ValueError("wide check box must not be smaller than the baseline box")
        if self.mesh_copper_m > self.thickness_m or self.mesh_copper_coarse_m > self.thickness_m:
            raise ValueError("copper mesh size must not exceed the foil thickness")
        if not (isinstance(self.ac_frequencies_hz, (tuple, list)) and len(self.ac_frequencies_hz) >= 1):
            raise ValueError("ac_frequencies_hz must contain at least one positive frequency")
        for f in self.ac_frequencies_hz:
            if not (isinstance(f, (int, float)) and math.isfinite(f) and f > 0):
                raise ValueError(f"AC frequencies must be positive and finite, got {f!r}")
        if len(set(float(f) for f in self.ac_frequencies_hz)) != len(self.ac_frequencies_hz):
            raise ValueError("ac_frequencies_hz must not contain duplicates")
        for cname in (self.foil_1_circuit, self.foil_2_circuit):
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", cname):
                raise ValueError("circuit names must be ASCII alphanumeric/._-")
        if self.foil_1_circuit == self.foil_2_circuit:
            raise ValueError("the two foils need distinct circuit names")

    @property
    def sigma_s_per_m(self) -> float:
        return 1.0 / self.rho_ohm_m

    @property
    def sigma_ms_per_m(self) -> float:
        """Conductivity in MS/m (the unit of FEMM mi_addmaterial's Cduct argument)."""
        return self.sigma_s_per_m / 1.0e6

    @property
    def r_dc_per_foil_ohm(self) -> float:
        """DC resistance of one extruded foil: rho * depth / (width * thickness)."""
        return self.rho_ohm_m * self.depth_m / (self.width_m * self.thickness_m)

    @property
    def r_dc_total_ohm(self) -> float:
        return 2.0 * self.r_dc_per_foil_ohm

    @property
    def foil_center_y_m(self) -> float:
        """|y| of each foil centre: gap/2 + thickness/2 (0.35 mm for 0.2 mm gap, 0.5 mm foil)."""
        return 0.5 * self.gap_m + 0.5 * self.thickness_m

    @property
    def center_to_center_m(self) -> float:
        return 2.0 * self.foil_center_y_m


# ---------------------------------------------------------------------------
# Pure helpers (unit-testable without FEMM)
# ---------------------------------------------------------------------------


def _freq_tag(frequency_hz: float) -> str:
    return f"{int(round(float(frequency_hz) / 1e3))}khz"


def case_ids(spec: TwoFoilSpec) -> dict[str, str]:
    """Canonical case ids for the default two-frequency plan (100 kHz / 400 kHz)."""
    fs = sorted(float(f) for f in spec.ac_frequencies_hz)
    lo, hi = fs[0], fs[-1]
    return {
        "dc": "dc_0hz_fine",
        "ac_lo_fine": f"ac_{_freq_tag(lo)}_fine",
        "ac_hi_fine": f"ac_{_freq_tag(hi)}_fine",
        "ac_hi_coarse": f"ac_{_freq_tag(hi)}_coarse",
        "ac_hi_depth": f"ac_{_freq_tag(hi)}_depth1m_fine",
        "ac_hi_widebox": f"ac_{_freq_tag(hi)}_widebox_fine",
    }


def build_case_plan(spec: TwoFoilSpec) -> list[dict[str, Any]]:
    """Ordered live-solve plan: (case_id, frequency, mesh, depth, air box half-axes)."""
    ids = case_ids(spec)
    fs = sorted(float(f) for f in spec.ac_frequencies_hz)
    lo, hi = fs[0], fs[-1]
    rows = [
        (ids["dc"], 0.0, spec.mesh_copper_m, spec.depth_m, spec.box_half_x_m, spec.box_half_y_m),
        (ids["ac_lo_fine"], lo, spec.mesh_copper_m, spec.depth_m, spec.box_half_x_m, spec.box_half_y_m),
        (ids["ac_hi_fine"], hi, spec.mesh_copper_m, spec.depth_m, spec.box_half_x_m, spec.box_half_y_m),
        (ids["ac_hi_coarse"], hi, spec.mesh_copper_coarse_m, spec.depth_m, spec.box_half_x_m, spec.box_half_y_m),
        (ids["ac_hi_depth"], hi, spec.mesh_copper_m, spec.depth_check_m, spec.box_half_x_m, spec.box_half_y_m),
        (ids["ac_hi_widebox"], hi, spec.mesh_copper_m, spec.depth_m, spec.wide_box_half_x_m, spec.wide_box_half_y_m),
    ]
    return [
        {
            "case_id": cid,
            "frequency_hz": float(freq),
            "mesh_copper_m": float(mesh),
            "depth_m": float(depth),
            "box_half_x_m": float(bx),
            "box_half_y_m": float(by),
        }
        for cid, freq, mesh, depth, bx, by in rows
    ]


def probe_spec_for_references(spec: TwoFoilSpec) -> FemmAcFoilSpec:
    """Single-foil probe spec carrying the same width/thickness/rho/material for 1-D helpers."""
    return FemmAcFoilSpec(
        spec_id=f"{spec.spec_id}_1d_reference",
        width_m=spec.width_m,
        thickness_m=spec.thickness_m,
        depth_m=spec.depth_m,
        box_half_x_m=spec.box_half_x_m,
        box_half_y_m=spec.box_half_y_m,
        mesh_copper_m=spec.mesh_copper_m,
        mesh_copper_coarse_m=spec.mesh_copper_coarse_m,
        mesh_air_m=spec.mesh_air_m,
        rho_ohm_m=spec.rho_ohm_m,
        mu_r=spec.mu_r,
        current_peak_a=spec.current_peak_a,
        ac_frequencies_hz=spec.ac_frequencies_hz,
        precision=spec.precision,
        min_angle_deg=spec.min_angle_deg,
        acsolver=spec.acsolver,
        circuit_name="foil",
    )


def two_foil_1d_references(spec: TwoFoilSpec, frequency_hz: float) -> dict[str, Any]:
    """1-D per-foil references at ``frequency_hz`` > 0.

    * matching reference for two opposite-current foils: single-sided field per foil
      -> Dowell m=1 ``Re[z coth z]``;
    * contrast: isolated foil with equal two-sided fields -> ``Re[(z/2) coth(z/2)]``
      (also evaluated by the repo L1 layer-resolved solver as a cross-check).
    """
    ref = ac_reference_factors(probe_spec_for_references(spec), frequency_hz)
    r_dc = spec.r_dc_per_foil_ohm
    return {
        **ref,
        "matching_reference_for_opposite_current_pair": "single_sided_dowell_m1",
        "r_dc_per_foil_ohm": r_dc,
        "r_ac_dowell_m1_ohm": r_dc * ref["f_r_dowell_m1"],
        "r_ac_symmetric_slab_ohm": r_dc * ref["f_r_symmetric_slab"],
        "l1_layer_solver_vs_closed_form_rel": abs(
            ref["f_r_symmetric_slab_layer_solver"] - ref["f_r_symmetric_slab"]
        )
        / ref["f_r_symmetric_slab"],
        "note": (
            "1-D factors assume an infinite-width foil. The 2-D FEMM foils are 5 mm wide with a 0.2 mm gap, "
            "so transverse edge crowding and fringing around the gap are expected to shift R_ac/R_dc away from "
            "the 1-D references; the 1-D values are plausibility references, not gating truth."
        ),
    }


def _c_pair(value: Any) -> dict[str, float]:
    c = complex(value)
    return {"re": float(c.real), "im": float(c.imag)}


def _c_from(value: Any, what: str) -> complex:
    try:
        c = complex(value)
    except Exception as exc:  # pragma: no cover - defensive
        raise ValueError(f"cannot interpret {what}={value!r} as a number") from exc
    if not (math.isfinite(c.real) and math.isfinite(c.imag)):
        raise ValueError(f"non-finite {what}: {value!r}")
    return c


def _foils_of(case: Mapping[str, Any], spec: TwoFoilSpec) -> list[Mapping[str, Any]]:
    return [case["circuits"][spec.foil_1_circuit], case["circuits"][spec.foil_2_circuit]]


def _mean_r_ac(case: Mapping[str, Any], spec: TwoFoilSpec) -> float:
    return 0.5 * sum(float(f["impedance"]["re_ohm"]) for f in _foils_of(case, spec))


# ---------------------------------------------------------------------------
# Live FEMM solve of one two-foil case
# ---------------------------------------------------------------------------


def simulate_two_foil_case(
    spec: TwoFoilSpec,
    frequency_hz: float,
    work_dir: str | Path,
    *,
    session: FemmSession | None = None,
    case_id: str | None = None,
    mesh_copper_m: float | None = None,
    depth_m: float | None = None,
    box_half_x_m: float | None = None,
    box_half_y_m: float | None = None,
) -> dict[str, Any]:
    """Build, solve and read back one real FEMM 2-D AC two-foil case.

    Raises :class:`TwoFoilFemmError` with the real FEMM/pyfemm message on any
    failure; never returns fabricated numbers.  When ``session`` is given it is
    reused and left open; otherwise a :class:`FemmSession` is opened and closed.
    """
    if not (isinstance(frequency_hz, (int, float)) and math.isfinite(frequency_hz) and frequency_hz >= 0):
        raise ValueError(f"frequency_hz must be finite and >= 0, got {frequency_hz!r}")
    mesh_cu = float(spec.mesh_copper_m if mesh_copper_m is None else mesh_copper_m)
    depth = float(spec.depth_m if depth_m is None else depth_m)
    bx_m = float(spec.box_half_x_m if box_half_x_m is None else box_half_x_m)
    by_m = float(spec.box_half_y_m if box_half_y_m is None else box_half_y_m)
    if not (math.isfinite(mesh_cu) and 0 < mesh_cu <= spec.thickness_m):
        raise ValueError(f"invalid copper mesh size {mesh_cu!r}")
    for nm, v in (("depth_m", depth), ("box_half_x_m", bx_m), ("box_half_y_m", by_m)):
        if not (math.isfinite(v) and v > 0):
            raise ValueError(f"invalid {nm} {v!r}")
    half_span_y = 0.5 * spec.gap_m + spec.thickness_m
    if bx_m <= 0.5 * spec.width_m + 1e-4 or by_m <= half_span_y + 1e-4:
        raise ValueError("air box must clear both foils by at least 0.1 mm on every side")
    work = Path(work_dir)
    if not str(work).isascii():
        raise TwoFoilFemmError("setup", f"work_dir must be an ASCII path for FEMM, got {work}", case_id)
    work.mkdir(parents=True, exist_ok=True)
    tag = _safe_tag(case_id or f"f{int(round(frequency_hz))}")
    fem_path = work / f"{tag}.fem"
    t0 = time.perf_counter()
    own_session = session is None
    sess = session if session is not None else FemmSession()
    if own_session:
        sess.__enter__()
    stage = "setup"
    try:
        femm = sess.femm
        try:
            femm.newdocument(0)  # 0 = magnetics
            # (freq, units, type, precision, depth_mm, minangle, acsolver)
            femm.mi_probdef(
                float(frequency_hz),
                "millimeters",
                "planar",
                float(spec.precision),
                depth * 1e3,
                float(spec.min_angle_deg),
                int(spec.acsolver),
            )
            # Cduct is in MS/m for the magnetics solver.
            femm.mi_addmaterial(
                "CopperAC",
                float(spec.mu_r),
                float(spec.mu_r),
                0.0,
                0.0,
                float(spec.sigma_ms_per_m),
                0.0,
                0.0,
                1.0,
                0,
                0.0,
                0.0,
                0,
                0.0,
            )
            femm.mi_addmaterial("AirAC", 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0, 0.0, 0.0, 0, 0.0)
            # Two separate series circuits (circuittype=1) with real prescribed peak
            # currents of opposite sign.  Negative current sets the return direction.
            femm.mi_addcircprop(spec.foil_1_circuit, float(spec.current_peak_a), 1)
            femm.mi_addcircprop(spec.foil_2_circuit, -float(spec.current_peak_a), 1)

            w_mm = spec.width_m * 1e3
            t_mm = spec.thickness_m * 1e3
            g_mm = spec.gap_m * 1e3
            bx = bx_m * 1e3
            by = by_m * 1e3
            y_in = 0.5 * g_mm
            y_out = 0.5 * g_mm + t_mm
            yc = 0.5 * g_mm + 0.5 * t_mm
            hw = 0.5 * w_mm
            # Outer air box
            femm.mi_addnode(-bx, -by)
            femm.mi_addnode(bx, -by)
            femm.mi_addnode(bx, by)
            femm.mi_addnode(-bx, by)
            femm.mi_addsegment(-bx, -by, bx, -by)
            femm.mi_addsegment(bx, -by, bx, by)
            femm.mi_addsegment(bx, by, -bx, by)
            femm.mi_addsegment(-bx, by, -bx, -by)
            # Foil rectangles: foil 1 bottom (-y_out..-y_in) and foil 2 top (y_in..y_out)
            for sign in (-1.0, 1.0):
                ya, yb = sign * y_in, sign * y_out
                femm.mi_addnode(-hw, ya)
                femm.mi_addnode(hw, ya)
                femm.mi_addnode(hw, yb)
                femm.mi_addnode(-hw, yb)
                femm.mi_addsegment(-hw, ya, hw, ya)
                femm.mi_addsegment(hw, ya, hw, yb)
                femm.mi_addsegment(hw, yb, -hw, yb)
                femm.mi_addsegment(-hw, yb, -hw, ya)
            # Block labels: foil 1, foil 2, air
            femm.mi_addblocklabel(0.0, -yc)
            femm.mi_selectlabel(0.0, -yc)
            # mi_setblockprop(blockname, automesh, meshsize[mm], incirc, magdir, group, turns)
            femm.mi_setblockprop("CopperAC", 0, mesh_cu * 1e3, spec.foil_1_circuit, 0, 1, 1)
            femm.mi_clearselected()
            femm.mi_addblocklabel(0.0, yc)
            femm.mi_selectlabel(0.0, yc)
            femm.mi_setblockprop("CopperAC", 0, mesh_cu * 1e3, spec.foil_2_circuit, 0, 2, 1)
            femm.mi_clearselected()
            air_y = 0.5 * (y_out + by)  # strictly between the top foil face and the outer boundary
            femm.mi_addblocklabel(0.0, air_y)
            femm.mi_selectlabel(0.0, air_y)
            femm.mi_setblockprop("AirAC", 0, spec.mesh_air_m * 1e3, "<None>", 0, 0, 0)
            femm.mi_clearselected()
            # Homogeneous Dirichlet outer boundary: A = 0 (Prescribed A, A0=0, BdryFormat=0)
            femm.mi_addboundprop("A0", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0)
            for sx, sy in ((0.0, -by), (bx, 0.0), (0.0, by), (-bx, 0.0)):
                femm.mi_selectsegment(sx, sy)
                femm.mi_setsegmentprop("A0", 0.0, 0, 0, 0)
                femm.mi_clearselected()
        except Exception as exc:
            raise TwoFoilFemmError("setup", f"{type(exc).__name__}: {exc}", tag) from exc

        stage = "analyze"
        setup_s = time.perf_counter() - t0
        t_solve = time.perf_counter()
        try:
            femm.mi_saveas(str(fem_path))
            femm.mi_analyze(1)  # 1 = run solver minimized, blocking until finished
        except Exception as exc:
            raise TwoFoilFemmError("analyze", f"{type(exc).__name__}: {exc}", tag) from exc
        solve_s = time.perf_counter() - t_solve

        stage = "readout"
        try:
            femm.mi_loadsolution()
            problem_info = list(femm.mo_getprobleminfo())
            nodes = int(femm.mo_numnodes())
            elements = int(femm.mo_numelements())
            foil_inputs = (
                (spec.foil_1_circuit, -yc, +float(spec.current_peak_a)),
                (spec.foil_2_circuit, +yc, -float(spec.current_peak_a)),
            )
            raw_foils: dict[str, dict[str, Any]] = {}
            for circuit_name, y_center_mm, _i_pres in foil_inputs:
                raw_circuit = list(femm.mo_getcircuitproperties(circuit_name))
                if len(raw_circuit) < 3:
                    raise ValueError(
                        f"mo_getcircuitproperties({circuit_name!r}) returned {raw_circuit!r}, expected [current, volts, flux]"
                    )
                current = _c_from(raw_circuit[0], f"{circuit_name} circuit current")
                volts = _c_from(raw_circuit[1], f"{circuit_name} circuit voltage")
                flux = _c_from(raw_circuit[2], f"{circuit_name} circuit flux linkage")
                if abs(current) == 0.0:
                    raise ValueError(f"{circuit_name} circuit current read back as zero; cannot form V/I")
                femm.mo_selectblock(0.0, y_center_mm)
                b_resistive = _c_from(femm.mo_blockintegral(4), f"{circuit_name} resistive loss block integral")
                b_total = _c_from(femm.mo_blockintegral(6), f"{circuit_name} total loss block integral")
                b_energy = _c_from(femm.mo_blockintegral(2), f"{circuit_name} magnetic energy block integral")
                b_area = _c_from(femm.mo_blockintegral(5), f"{circuit_name} block area")
                b_current = _c_from(femm.mo_blockintegral(7), f"{circuit_name} total current block integral")
                b_aj = _c_from(femm.mo_blockintegral(0), f"{circuit_name} A.J block integral")
                femm.mo_clearblock()
                raw_foils[circuit_name] = {
                    "y_center_mm": float(y_center_mm),
                    "current": current,
                    "volts": volts,
                    "flux": flux,
                    "p_resistive": b_resistive,
                    "p_total": b_total,
                    "energy": b_energy,
                    "area": b_area,
                    "block_current": b_current,
                    "aj": b_aj,
                }
        except TwoFoilFemmError:
            raise
        except Exception as exc:
            raise TwoFoilFemmError("readout", f"{type(exc).__name__}: {exc}", tag) from exc
    finally:
        try:
            f = sess.femm if (sess is not None and getattr(sess, "_femm", None) is not None) else None
            if f is not None:
                try:
                    f.mo_close()
                except Exception:
                    pass
                try:
                    f.mi_close()
                except Exception:
                    pass
        except Exception:
            pass
        if own_session:
            sess.__exit__(None, None, None)

    # ---- post-processing (pure arithmetic on the live readback) ----
    freq = float(frequency_hz)
    i_set = float(spec.current_peak_a)
    # DC resistance of the extrusion actually solved (depends on this case's depth).
    r_dc_foil = spec.rho_ohm_m * depth / (spec.width_m * spec.thickness_m)
    circuits_out: dict[str, Any] = {}
    for circuit_name, y_center_mm, i_pres in (
        (spec.foil_1_circuit, -spec.foil_center_y_m * 1e3, +i_set),
        (spec.foil_2_circuit, +spec.foil_center_y_m * 1e3, -i_set),
    ):
        r = raw_foils[circuit_name]
        current, volts, flux = r["current"], r["volts"], r["flux"]
        z = volts / current
        if freq > 0.0:
            p_expected = 0.5 * (volts * current.conjugate()).real
            power_basis = "time-average 0.5*Re(V*I*) for prescribed peak current"
            l_eq = z.imag / (2.0 * math.pi * freq)
            l_flux = (flux / current).real
        else:
            p_expected = (volts * current.conjugate()).real
            power_basis = "DC I^2*R = Re(V*I*) for real prescribed current"
            l_eq = None
            l_flux = None
        p_res = r["p_resistive"].real
        current_residual = abs(current - i_pres) / abs(i_pres)
        block_current_residual = abs(r["block_current"] - i_pres) / abs(i_pres)
        power_identity_rel = abs(p_res - p_expected) / max(abs(p_expected), 1e-30)
        circuits_out[circuit_name] = {
            "role": (
                "foil 1 (bottom, y<0; maps Maxwell cu_foil_1 at z=0, +x current -> +1 A out of page)"
                if i_pres > 0
                else "foil 2 (top, y>0; maps Maxwell cu_foil_2 at z=0.7 mm, -x current -> -1 A into page)"
            ),
            "y_center_mm": float(y_center_mm),
            "circuit_connection": "series (circuittype=1), turns=1",
            "prescribed_current_peak_a": float(i_pres),
            "current": _c_pair(current),
            "voltage": _c_pair(volts),
            "flux_linkage": _c_pair(flux),
            "impedance": {
                "re_ohm": float(z.real),
                "im_ohm": float(z.imag),
                "magnitude_ohm": float(abs(z)),
                "phase_deg": float(math.degrees(cmath.phase(z))),
                "equivalent_inductance_from_X_h": None if l_eq is None else float(l_eq),
                "equivalent_inductance_from_flux_h": None if l_flux is None else float(l_flux),
            },
            "losses": {
                "resistive_loss_block_integral_w": float(p_res),
                "resistive_loss_block_imag": float(r["p_resistive"].imag),
                "expected_power_from_circuit_w": float(p_expected),
                "power_basis": power_basis,
                "total_loss_block_integral_w": float(r["p_total"].real),
                "magnetic_energy_block_integral_j": float(r["energy"].real),
                "total_current_block_integral": _c_pair(r["block_current"]),
                "copper_area_m2": float(r["area"].real),
                "aj_block_integral": _c_pair(r["aj"]),
            },
            "r_dc_analytic_ohm": float(r_dc_foil),
            "r_ac_over_r_dc": float(z.real / r_dc_foil),
            "checks": {
                "current_residual_rel": float(current_residual),
                "block_current_residual_rel": float(block_current_residual),
                "power_identity_rel": float(power_identity_rel),
                "loss_non_negative": bool(p_res >= 0.0),
                "expected_power_non_negative": bool(p_expected >= 0.0),
                "resistance_positive": bool(z.real > 0.0),
            },
        }
    c1 = circuits_out[spec.foil_1_circuit]
    c2 = circuits_out[spec.foil_2_circuit]
    r1 = c1["impedance"]["re_ohm"]
    r2 = c2["impedance"]["re_ohm"]
    x1 = c1["impedance"]["im_ohm"]
    x2 = c2["impedance"]["im_ohm"]
    p1 = c1["losses"]["resistive_loss_block_integral_w"]
    p2 = c2["losses"]["resistive_loss_block_integral_w"]
    exp1 = c1["losses"]["expected_power_from_circuit_w"]
    exp2 = c2["losses"]["expected_power_from_circuit_w"]
    p_block_total = p1 + p2
    p_exp_total = exp1 + exp2
    r_mean = 0.5 * (r1 + r2)
    i1 = complex(c1["current"]["re"], c1["current"]["im"])
    i2 = complex(c2["current"]["re"], c2["current"]["im"])
    totals = {
        "r_dc_analytic_per_foil_ohm": float(r_dc_foil),
        "r_dc_analytic_total_two_foils_ohm": float(2.0 * r_dc_foil),
        "r_ac_mean_per_foil_ohm": float(r_mean),
        "r_ac_total_derived_series_ohm": float(r1 + r2),
        "r_ac_over_r_dc_mean_per_foil": float(r_mean / r_dc_foil),
        "r_ac_over_r_dc_total": float((r1 + r2) / (2.0 * r_dc_foil)),
        "x_mean_per_foil_ohm": float(0.5 * (x1 + x2)),
        "resistive_block_loss_total_w": float(p_block_total),
        "expected_power_from_circuits_total_w": float(p_exp_total),
        "power_identity_total_rel": float(abs(p_block_total - p_exp_total) / max(abs(p_exp_total), 1e-30)),
        "foil_resistance_asymmetry_rel": float(abs(r1 - r2) / max(0.5 * (abs(r1) + abs(r2)), 1e-30)),
        "foil_loss_asymmetry_rel": float(abs(p1 - p2) / max(0.5 * (abs(p1) + abs(p2)), 1e-30)),
        "net_circuit_current_sum": _c_pair(i1 + i2),
        "net_block_current_sum": _c_pair(
            complex(c1["losses"]["total_current_block_integral"]["re"], c1["losses"]["total_current_block_integral"]["im"])
            + complex(c2["losses"]["total_current_block_integral"]["re"], c2["losses"]["total_current_block_integral"]["im"])
        ),
        "flux_linkage_sum": _c_pair(
            complex(c1["flux_linkage"]["re"], c1["flux_linkage"]["im"])
            + complex(c2["flux_linkage"]["re"], c2["flux_linkage"]["im"])
        ),
        "note": (
            "The two foils are separate FEMM series circuits with prescribed +I/-I; the derived series R_ac "
            "(= R_foil1 + R_foil2) and total loss are post-processing sums, not a single FEMM circuit."
        ),
    }
    return {
        "case_id": tag,
        "frequency_hz": freq,
        "depth_m": float(depth),
        "depth_mm": float(depth * 1e3),
        "box_half_x_mm": float(bx_m * 1e3),
        "box_half_y_mm": float(by_m * 1e3),
        "air_box_mm": [float(2.0 * bx_m * 1e3), float(2.0 * by_m * 1e3)],
        "mesh_copper_mm": float(mesh_cu * 1e3),
        "mesh_air_mm": float(spec.mesh_air_m * 1e3),
        "rho_ohm_m": float(spec.rho_ohm_m),
        "conductivity_ms_per_m": float(spec.sigma_ms_per_m),
        "femm_problem_info": problem_info,
        "mesh": {"nodes": nodes, "elements": elements},
        "geometry_mm": {
            "foil_width_x_mm": float(spec.width_m * 1e3),
            "foil_thickness_y_mm": float(spec.thickness_m * 1e3),
            "gap_y_mm": float(spec.gap_m * 1e3),
            "center_to_center_y_mm": float(spec.center_to_center_m * 1e3),
            "foil_1_y_range_mm": [float(-0.5 * spec.gap_m * 1e3 - spec.thickness_m * 1e3), float(-0.5 * spec.gap_m * 1e3)],
            "foil_2_y_range_mm": [float(0.5 * spec.gap_m * 1e3), float(0.5 * spec.gap_m * 1e3 + spec.thickness_m * 1e3)],
            "foil_1_center_mm": [0.0, float(-spec.foil_center_y_m * 1e3)],
            "foil_2_center_mm": [0.0, float(+spec.foil_center_y_m * 1e3)],
            "depth_mm": float(depth * 1e3),
            "outer_boundary": "A = 0 on all four air-box sides (Prescribed A, A0=0)",
        },
        "circuits": circuits_out,
        "totals": totals,
        "raw_files": {"fem": fem_path.name, "ans": f"{tag}.ans"},
        "timings_s": {"setup": setup_s, "solve": solve_s, "total": time.perf_counter() - t0},
    }


# ---------------------------------------------------------------------------
# Gating checks and three-state classification (pure)
# ---------------------------------------------------------------------------


def validate_two_foil_cases(cases: Mapping[str, Mapping[str, Any]], spec: TwoFoilSpec) -> list[dict[str, Any]]:
    """Derive every gating check from the live case records (pure function)."""
    ids = case_ids(spec)
    checks: list[dict[str, Any]] = []

    def add(name: str, passed: bool, value: Any, limit: Any, note: str, gating: bool = True) -> None:
        checks.append(
            {"name": name, "gating": bool(gating), "passed": bool(passed), "value": value, "limit": limit, "note": note}
        )

    for key, cid in ids.items():
        if cid not in cases:
            add(f"{cid}_present", False, None, None, f"required live FEMM case ({key}) is missing")

    for cid in ids.values():
        c = cases.get(cid)
        if c is None:
            continue
        try:
            foils = _foils_of(c, spec)
            cur_res = max(float(f["checks"]["current_residual_rel"]) for f in foils)
            blk_res = max(float(f["checks"]["block_current_residual_rel"]) for f in foils)
            p_tot = float(c["totals"]["power_identity_total_rel"])
            p_foil = max(float(f["checks"]["power_identity_rel"]) for f in foils)
            min_block_loss = min(float(f["losses"]["resistive_loss_block_integral_w"]) for f in foils)
            min_exp_power = min(float(f["losses"]["expected_power_from_circuit_w"]) for f in foils)
            min_r = min(float(f["impedance"]["re_ohm"]) for f in foils)
            sym = float(c["totals"]["foil_resistance_asymmetry_rel"])
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
            add(f"{cid}_record_well_formed", False, None, None, f"malformed case record: {exc!r}")
            continue
        add(
            f"{cid}_kcl_circuit_current",
            cur_res <= CURRENT_TOL,
            cur_res,
            CURRENT_TOL,
            "max over both foils of |I_circuit - I_prescribed_signed| / I_peak (FEMM circuit readback)",
        )
        add(
            f"{cid}_kcl_block_current",
            blk_res <= BLOCK_CURRENT_TOL,
            blk_res,
            BLOCK_CURRENT_TOL,
            "max over both foils of |I_block_integral - I_prescribed_signed| / I_peak (current conservation in each solid foil)",
        )
        add(
            f"{cid}_power_identity_total",
            p_tot <= POWER_TOTAL_TOL,
            p_tot,
            POWER_TOTAL_TOL,
            "|sum_foils P_block(4) - sum_foils P_circuit| / |sum P_circuit|; P_circuit=0.5*Re(V I*) for f>0, Re(V I*) at 0 Hz",
        )
        add(
            f"{cid}_power_identity_per_foil",
            p_foil <= POWER_PER_FOIL_TOL,
            p_foil,
            POWER_PER_FOIL_TOL,
            "max over both foils of |P_block(4) - P_circuit| / |P_circuit|; mesh-asymmetry residual between the two mirror foils; pair-total identity is gated separately at 1e-5",
        )
        add(
            f"{cid}_losses_non_negative",
            bool(min_block_loss >= 0.0 and min_exp_power >= 0.0 and min_r > 0.0),
            min_block_loss,
            0.0,
            "both foils: R_ac > 0, resistive block loss >= 0, circuit real power >= 0 (values reported for min block loss and min R_ac separately)",
        )
        add(
            f"{cid}_foil_mirror_symmetry",
            sym <= SYMMETRY_TOL,
            sym,
            SYMMETRY_TOL,
            "|R_foil1 - R_foil2| / mean(|R|): two mirror-symmetric foils with opposite currents must have equal loss",
        )

    dc = cases.get(ids["dc"])
    ac_lo = cases.get(ids["ac_lo_fine"])
    ac_hi = cases.get(ids["ac_hi_fine"])
    coarse = cases.get(ids["ac_hi_coarse"])
    depth_case = cases.get(ids["ac_hi_depth"])
    wide = cases.get(ids["ac_hi_widebox"])
    fs = sorted(float(f) for f in spec.ac_frequencies_hz)
    f_lo, f_hi = fs[0], fs[-1]

    if dc is not None:
        try:
            rels = [
                abs(float(f["impedance"]["re_ohm"]) - spec.r_dc_per_foil_ohm) / spec.r_dc_per_foil_ohm
                for f in _foils_of(dc, spec)
            ]
            worst = max(rels)
            add(
                f"{ids['dc']}_per_foil_r_dc_matches_analytic",
                worst <= DC_ANCHOR_TOL,
                worst,
                DC_ANCHOR_TOL,
                "max over both foils |R_dc(FEMM 0 Hz) - rho*depth/(w*t)| / analytic",
            )
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
            add(f"{ids['dc']}_per_foil_r_dc_matches_analytic", False, None, DC_ANCHOR_TOL, f"malformed DC record: {exc!r}")

    if ac_lo is not None:
        ratio_lo = _mean_r_ac(ac_lo, spec) / spec.r_dc_per_foil_ohm
        add(
            f"ac_{_freq_tag(f_lo)}_exceeds_dc",
            ratio_lo > 1.001,
            ratio_lo,
            1.001,
            "mean per-foil R_ac / R_dc_analytic must exceed 1 (eddy-current loss raises resistance)",
        )
    if ac_hi is not None:
        ratio_hi = _mean_r_ac(ac_hi, spec) / spec.r_dc_per_foil_ohm
        add(
            f"ac_{_freq_tag(f_hi)}_exceeds_dc",
            ratio_hi > 1.001,
            ratio_hi,
            1.001,
            "mean per-foil R_ac / R_dc_analytic must exceed 1 (eddy-current loss raises resistance)",
        )
    if ac_lo is not None and ac_hi is not None:
        r_lo = _mean_r_ac(ac_lo, spec)
        r_hi = _mean_r_ac(ac_hi, spec)
        add(
            "r_ac_increases_with_frequency",
            r_hi > r_lo,
            r_hi - r_lo,
            0.0,
            f"mean per-foil R_ac({f_hi / 1e3:g} kHz) > R_ac({f_lo / 1e3:g} kHz); difference in ohm",
        )
    if ac_hi is not None and coarse is not None:
        r_f = _mean_r_ac(ac_hi, spec)
        r_c = _mean_r_ac(coarse, spec)
        rel = abs(r_c - r_f) / abs(r_f)
        add(
            f"ac_{_freq_tag(f_hi)}_mesh_noise_within_1pct",
            rel <= MESH_NOISE_TOL,
            rel,
            MESH_NOISE_TOL,
            f"|mean R_ac(coarse copper mesh {coarse['mesh_copper_mm']:g} mm) - mean R_ac(fine {ac_hi['mesh_copper_mm']:g} mm)| / R_ac(fine); "
            f"nodes {coarse['mesh']['nodes']} vs {ac_hi['mesh']['nodes']}",
        )
    if ac_hi is not None and depth_case is not None:
        r_hi = _mean_r_ac(ac_hi, spec)
        r_deep = _mean_r_ac(depth_case, spec)
        scale = float(depth_case["depth_m"]) / float(ac_hi["depth_m"])
        expected = r_hi * scale
        rel_scale = abs(r_deep - expected) / abs(expected)
        ratio_hi = r_hi / spec.r_dc_per_foil_ohm
        r_dc_deep = spec.rho_ohm_m * float(depth_case["depth_m"]) / (spec.width_m * spec.thickness_m)
        ratio_deep = r_deep / r_dc_deep
        rel_ratio = abs(ratio_deep - ratio_hi) / abs(ratio_hi)
        add(
            f"ac_{_freq_tag(f_hi)}_depth_scaling_linear",
            rel_scale <= DEPTH_SCALING_TOL,
            rel_scale,
            DEPTH_SCALING_TOL,
            f"|mean R_ac(depth {depth_case['depth_m']:g} m) - {scale:g} * mean R_ac(depth {ac_hi['depth_m']:g} m)| / expected",
        )
        add(
            f"ac_{_freq_tag(f_hi)}_depth_ratio_invariant",
            rel_ratio <= DEPTH_SCALING_TOL,
            rel_ratio,
            DEPTH_SCALING_TOL,
            f"|(R_ac/R_dc at depth {depth_case['depth_m']:g} m) - (R_ac/R_dc at {ac_hi['depth_m']:g} m)| / (R_ac/R_dc at {ac_hi['depth_m']:g} m); "
            "R_ac/R_dc is independent of the 2-D extrusion depth",
        )
    if ac_hi is not None and wide is not None:
        r_hi = _mean_r_ac(ac_hi, spec)
        r_wide = _mean_r_ac(wide, spec)
        rel_box = (r_wide - r_hi) / r_hi
        add(
            f"ac_{_freq_tag(f_hi)}_wide_box_within_2pct",
            abs(rel_box) <= BOX_SENSITIVITY_TOL,
            rel_box,
            BOX_SENSITIVITY_TOL,
            f"(mean R_ac({wide['air_box_mm'][0]:g} x {wide['air_box_mm'][1]:g} mm box) - mean R_ac({ac_hi['air_box_mm'][0]:g} x {ac_hi['air_box_mm'][1]:g} mm box)) / baseline; "
            "wider air box (A=0 boundary moved out) sensitivity at the highest frequency",
        )
    return checks


def classify_status(checks: list[dict[str, Any]], *, live_run_completed: bool, error: str | None = None) -> str:
    """Three-state classification: VERIFIED_LIVE_AC_2D_TWO_FOIL / FAILED / UNVERIFIED."""
    if not live_run_completed or error:
        return STATUS_UNVERIFIED
    if not checks:
        return STATUS_UNVERIFIED
    gating = [c for c in checks if c.get("gating", True)]
    if not gating:
        return STATUS_UNVERIFIED
    return STATUS_VERIFIED if all(c["passed"] for c in gating) else STATUS_FAILED


# ---------------------------------------------------------------------------
# Read-only Maxwell extraction and comparisons (pure)
# ---------------------------------------------------------------------------


def extract_maxwell_two_foils(doc: Mapping[str, Any]) -> dict[str, Any]:
    """Read-only extraction of the Maxwell 3-D two-foil per-foil numbers."""
    by_freq: dict[float, dict[str, Any]] = {}
    for r in doc["results"]:
        f = float(r["frequency_hz"])
        by_freq[f] = {
            "r_ac_per_foil_ohm": float(r["r_ac_per_foil_ohm"]),
            "r_dc_per_foil_ohm": float(r["r_dc_uniform_per_foil_ohm"]),
            "r_ac_over_r_dc_per_foil": float(r["r_ac_over_r_dc_per_foil"]),
            "total_solid_loss_w": float(r["raw_solid_loss_w"]),
            "analytic_one_sided_factor": float(r["analytic_matching"]["field_factor_r_ac_over_r_dc"]),
            "analytic_two_sided_factor": float(r["analytic_alternative_other_field_boundary"]["field_factor_r_ac_over_r_dc"]),
            "reported_error_vs_one_sided_1d_pct": float(r["error_vs_matching_analytic_pct"]),
        }
    return {
        "benchmark_id": doc.get("benchmark_id"),
        "status": doc.get("status"),
        "r_dc_per_foil_ohm": float(doc["r_dc_uniform_single_conductor_ohm"]),
        "current_a": float(doc["current_a"]),
        "amplitude_convention": str(doc["excitation"]["amplitude_convention"]),
        "per_foil_convention": "two identical foils, equal |I|, opposite direction; per-foil R_ac/R_dc equals the total ratio (total SolidLoss split equally)",
        "conductivity_s_per_m": float(doc["model"]["material"]["conductivity_s_per_m_readback"]),
        "by_frequency": by_freq,
    }


def _build_conclusion(rows: list[dict[str, Any]], summary: Mapping[str, Any]) -> str:
    if not summary.get("both_frequencies_available"):
        return "FEMM 2-D results are incomplete (one or more frequency points missing); no comparison conclusion is claimed."
    if not summary.get("both_frequencies_have_maxwell_comparison"):
        return "FEMM 2-D solved but no Maxwell 3-D per-frequency row was available; no FEMM-vs-Maxwell conclusion is claimed."
    parts: list[str] = []
    for r in rows:
        f = float(r["frequency_hz"])
        fr = r["femm_2d_per_foil"]["r_ac_over_r_dc"]
        mw = r["maxwell_3d_per_foil"]["r_ac_over_r_dc"]
        d = r["femm_vs_maxwell_3d"]["r_ac_over_r_dc_rel_diff"]
        parts.append(f"{f / 1e3:g} kHz: FEMM {fr:.4f} vs Maxwell {mw:.4f} ({d * 100:+.2f}%)")
    max_diff = summary["max_abs_rel_diff_femm_vs_maxwell_r_ac_over_r_dc"]
    head = "FEMM 2-D two-foil per-foil R_ac/R_dc vs Maxwell 3-D: " + "; ".join(parts) + f"; max |rel diff| = {max_diff * 100:.2f}%."
    if summary.get("within_10pct_both_frequencies"):
        verdict = (
            " Both frequencies agree within the 10% comparison threshold, so the 2-D opposite-current cross-section "
            "explains the dominant proximity effect of the 3-D foil pair; the residual gap is consistent with 3-D "
            "end/terminal effects, transverse edge crowding and discretisation differences (not separated here)."
        )
    else:
        verdict = (
            " The difference exceeds the 10% comparison threshold at one or more frequencies. Candidate causes are 3-D "
            "end/terminal crowding, finite-width transverse edge effects, the air-box A=0 truncation, the copper mesh, "
            "or a genuine 2-D/3-D difference; none of them is isolated by this run, so no forced agreement is claimed."
        )
    one_d = (
        f" vs 1-D references, FEMM differs from the matching single-sided Dowell m=1 factor by "
        + ", ".join(f"{r['one_d_reference']['femm_vs_dowell_m1_rel_diff'] * 100:+.2f}%" for r in rows)
        + " and from the isolated two-sided symmetric slab by "
        + ", ".join(f"{r['one_d_reference']['femm_vs_symmetric_slab_rel_diff'] * 100:+.2f}%" for r in rows)
        + "."
    )
    return head + verdict + one_d


def compare_two_foil(
    cases: Mapping[str, Mapping[str, Any]],
    spec: TwoFoilSpec,
    maxwell: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Per-frequency FEMM 2-D vs Maxwell 3-D and 1-D comparison (pure)."""
    rows: list[dict[str, Any]] = []
    mw_by_freq = (maxwell or {}).get("by_frequency", {}) if maxwell else {}
    for f in sorted(float(x) for x in spec.ac_frequencies_hz):
        cid = f"ac_{_freq_tag(f)}_fine"
        c = cases.get(cid)
        mw = mw_by_freq.get(f)
        ref = two_foil_1d_references(spec, f)
        row: dict[str, Any] = {"frequency_hz": f, "femm_case_id": cid, "available": c is not None}
        if c is None:
            row["reason"] = "FEMM case missing"
            rows.append(row)
            continue
        r1 = float(c["circuits"][spec.foil_1_circuit]["impedance"]["re_ohm"])
        r2 = float(c["circuits"][spec.foil_2_circuit]["impedance"]["re_ohm"])
        r_mean = 0.5 * (r1 + r2)
        fr = r_mean / spec.r_dc_per_foil_ohm
        one_d = {
            "matching_reference": "single_sided_dowell_m1",
            "contrast_reference": "isolated_two_sided_symmetric_slab",
            "skin_depth_m": ref["skin_depth_m"],
            "penetration_ratio_t_over_delta": ref["penetration_ratio_delta"],
            "f_r_dowell_m1": ref["f_r_dowell_m1"],
            "f_r_symmetric_two_sided_slab": ref["f_r_symmetric_slab"],
            "f_r_symmetric_slab_layer_solver": ref["f_r_symmetric_slab_layer_solver"],
            "f_r_symmetric_slab_layer_solver_rel_diff": ref["l1_layer_solver_vs_closed_form_rel"],
            "dowell_m1_r_ac_ohm": ref["r_ac_dowell_m1_ohm"],
            "two_sided_slab_r_ac_ohm": ref["r_ac_symmetric_slab_ohm"],
            "femm_vs_dowell_m1_rel_diff": float((fr - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"]),
            "femm_vs_symmetric_slab_rel_diff": float((fr - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"]),
            "femm_between_1d_brackets": bool(min(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"]) < fr < max(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])),
        }
        row["femm_2d_per_foil"] = {
            "r_ac_foil_1_ohm": r1,
            "r_ac_foil_2_ohm": r2,
            "r_ac_mean_ohm": float(r_mean),
            "r_dc_analytic_ohm": float(spec.r_dc_per_foil_ohm),
            "r_ac_over_r_dc": float(fr),
            "r_ac_total_derived_series_ohm": float(c["totals"]["r_ac_total_derived_series_ohm"]),
            "total_block_loss_both_foils_w": float(c["totals"]["resistive_block_loss_total_w"]),
            "mesh": dict(c["mesh"]),
            "mesh_copper_mm": float(c["mesh_copper_mm"]),
        }
        if mw is not None:
            fr_mw = float(mw["r_ac_over_r_dc_per_foil"])
            rel_ratio = (fr - fr_mw) / fr_mw
            rel_rac = (r_mean - float(mw["r_ac_per_foil_ohm"])) / float(mw["r_ac_per_foil_ohm"])
            row["maxwell_3d_per_foil"] = {
                "r_ac_ohm": float(mw["r_ac_per_foil_ohm"]),
                "r_dc_ohm": float(mw["r_dc_per_foil_ohm"]),
                "r_ac_over_r_dc": fr_mw,
                "total_solid_loss_w": float(mw["total_solid_loss_w"]),
                "source_benchmark_id": (maxwell or {}).get("benchmark_id"),
                "source_status": (maxwell or {}).get("status"),
            }
            row["femm_vs_maxwell_3d"] = {
                "r_ac_over_r_dc_rel_diff": float(rel_ratio),
                "r_ac_ohm_rel_diff": float(rel_rac),
                "r_dc_ohm_rel_diff": float((spec.r_dc_per_foil_ohm - float(mw["r_dc_per_foil_ohm"])) / float(mw["r_dc_per_foil_ohm"])),
                "within_10pct": bool(abs(rel_ratio) <= MAXWELL_AGREE_TOL),
                "tolerance": MAXWELL_AGREE_TOL,
            }
            one_d["maxwell_vs_dowell_m1_rel_diff"] = float((fr_mw - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"])
            one_d["maxwell_vs_symmetric_slab_rel_diff"] = float((fr_mw - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"])
            row["interpretation"] = (
                f"{f / 1e3:g} kHz per-foil R_ac/R_dc: FEMM 2-D {fr:.4f}, Maxwell 3-D {fr_mw:.4f} "
                f"({rel_ratio * 100:+.2f}% FEMM vs Maxwell); Dowell m=1 {ref['f_r_dowell_m1']:.4f} "
                f"(FEMM {one_d['femm_vs_dowell_m1_rel_diff'] * 100:+.2f}%), two-sided slab {ref['f_r_symmetric_slab']:.4f} "
                f"(FEMM {one_d['femm_vs_symmetric_slab_rel_diff'] * 100:+.2f}%)."
            )
        else:
            row["interpretation"] = (
                f"{f / 1e3:g} kHz per-foil R_ac/R_dc: FEMM 2-D {fr:.4f}; Dowell m=1 {ref['f_r_dowell_m1']:.4f} "
                f"({one_d['femm_vs_dowell_m1_rel_diff'] * 100:+.2f}%), two-sided slab {ref['f_r_symmetric_slab']:.4f} "
                f"({one_d['femm_vs_symmetric_slab_rel_diff'] * 100:+.2f}%); Maxwell 3-D row unavailable."
            )
        row["one_d_reference"] = one_d
        rows.append(row)

    avail = [r for r in rows if r.get("available")]
    mw_rows = [r for r in rows if "femm_vs_maxwell_3d" in r]
    summary: dict[str, Any] = {
        "frequencies_hz": [r["frequency_hz"] for r in rows],
        "both_frequencies_available": bool(rows and len(avail) == len(rows)),
        "both_frequencies_have_maxwell_comparison": bool(rows and len(mw_rows) == len(rows)),
        "tolerance_10pct": MAXWELL_AGREE_TOL,
        "max_abs_rel_diff_femm_vs_maxwell_r_ac_over_r_dc": (
            max(abs(r["femm_vs_maxwell_3d"]["r_ac_over_r_dc_rel_diff"]) for r in mw_rows) if mw_rows else None
        ),
        "within_10pct_both_frequencies": bool(rows and len(mw_rows) == len(rows) and all(r["femm_vs_maxwell_3d"]["within_10pct"] for r in mw_rows)),
        "max_abs_rel_diff_femm_vs_dowell_m1": max((abs(r["one_d_reference"]["femm_vs_dowell_m1_rel_diff"]) for r in avail), default=None),
        "max_abs_rel_diff_femm_vs_symmetric_slab": max((abs(r["one_d_reference"]["femm_vs_symmetric_slab_rel_diff"]) for r in avail), default=None),
        "max_abs_rel_diff_maxwell_vs_dowell_m1": max((abs(r["one_d_reference"]["maxwell_vs_dowell_m1_rel_diff"]) for r in mw_rows), default=None),
    }
    summary["conclusion"] = _build_conclusion(rows, summary)
    return {"rows": rows, "summary": summary}


# ---------------------------------------------------------------------------
# Read-only source hashing
# ---------------------------------------------------------------------------


def source_snapshot() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, rel in SOURCE_ARTIFACTS.items():
        p = ROOT / rel
        exists = p.exists()
        out[key] = {
            "path": rel.as_posix(),
            "exists": exists,
            "sha256_before": sha256_file(p) if exists else None,
            "sha256_after": None,
            "unchanged": None,
        }
    return out


def _complete_source_snapshot(snap: dict[str, Any]) -> None:
    for key, rel in SOURCE_ARTIFACTS.items():
        meta = snap.get(key)
        if not isinstance(meta, dict):
            continue
        p = ROOT / rel
        meta["sha256_after"] = sha256_file(p) if p.exists() else None
        meta["unchanged"] = bool(meta["exists"] and meta["sha256_before"] is not None and meta["sha256_before"] == meta["sha256_after"])


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def _limitations(spec: TwoFoilSpec) -> list[str]:
    return [
        "2-D planar extrusion of two isolated rectangular foils (depth %.3f m); no 3-D end faces, current terminals, leads, vias or finite-length effects. "
        "The Maxwell 3-D benchmark has 1 A peak current terminals on both 20 mm end faces." % spec.depth_m,
        "No magnetic core; the proximity field comes only from the opposite-current foil pair. The A = 0 air-box boundary closes the small external dipole field.",
        "The two foils are separate FEMM series circuits with real prescribed peak currents +1 A / -1 A; the derived series R_ac (= R_foil1 + R_foil2) and total loss are post-processing sums. Mutual flux linkage is included in each circuit voltage.",
        "Copper resistivity: FEMM uses rho = %.4g ohm*m (%.4f MS/m) as specified for this probe; the Maxwell source record used sigma = 58 MS/m (rho = 1.7241379e-8 ohm*m). "
        "The 0.008%% conductivity difference slightly shifts R_ac in ohm; R_ac/R_dc is unaffected." % (spec.rho_ohm_m, spec.sigma_ms_per_m),
        "Mesh-noise check is a two-mesh indicator only (copper 0.025 mm vs 0.015 mm at 400 kHz, air mesh fixed at 0.5 mm); it is not a full convergence or Richardson-extrapolation study.",
        "Air-box check is a single wider box (%.0f x %.0f mm vs %.0f x %.0f mm, same A = 0 boundary and meshes) at the highest frequency only."
        % (2 * spec.wide_box_half_x_m * 1e3, 2 * spec.wide_box_half_y_m * 1e3, 2 * spec.box_half_x_m * 1e3, 2 * spec.box_half_y_m * 1e3),
        "Depth check (20 mm vs 1.0 m) only confirms the exact linear scaling of the 2-D planar formulation; it does not validate 3-D physics.",
        "Per-foil FEMM block-integral (type 4) versus 0.5*Re(V I*) shows an antisymmetric residual of ~3e-5 (baseline fine meshes) up to ~2e-4 (wider-box mesh) between the two mirror foils, consistent with the mesh-induced top/bottom asymmetry; the pair total identity is < 1e-9 and is gated at 1e-5, while the per-foil identity is gated at 5e-4.",
        "1-D references assume an infinite-width foil; the 5 mm wide 2-D foils carry finite-width edge crowding and gap fringing, so deviation from Dowell m=1 is expected and the 1-D values are plausibility references, not gating truth.",
        "This is an L2 FEMM 2-D probe only: not a production AC adapter, not surrogate training data, not a re-grading of the Maxwell record, and hardware remains NOT_RELEASED.",
        "Raw .fem/.ans files are SHA-256 hashed, size-recorded and deleted; only hashes/sizes remain, so raw files cannot be re-inspected from the JSON (re-run the script to regenerate).",
    ]


def _api_contract() -> list[dict[str, str]]:
    return [
        {"call": "femm.newdocument(0)", "purpose": "open a magnetics problem"},
        {"call": "femm.mi_probdef(freq, 'millimeters', 'planar', precision, depth_mm, minangle, acsolver)", "purpose": "planar time-harmonic AC magnetics; nonzero freq enables eddy currents; depth is the out-of-page extrusion"},
        {"call": "femm.mi_addmaterial(..., Cduct, ...)", "purpose": "linear copper with conductivity in MS/m (1/rho/1e6); air with Cduct=0"},
        {"call": "femm.mi_addcircprop('foil_1', +1.0, 1); femm.mi_addcircprop('foil_2', -1.0, 1)", "purpose": "two separate series circuits (circuittype=1) with opposite real prescribed peak currents"},
        {"call": "femm.mi_setblockprop('CopperAC', 0, mesh_mm, circuit, 0, group, 1)", "purpose": "one solid copper block per foil, each on its own circuit, turns=1"},
        {"call": "femm.mi_addboundprop('A0', 0,...) + mi_setsegmentprop('A0', ...)", "purpose": "homogeneous Dirichlet A = 0 on all four outer box sides"},
        {"call": "femm.mi_saveas(path); femm.mi_analyze(1); femm.mi_loadsolution()", "purpose": "save ASCII .fem, run fkern minimized, load postprocessor"},
        {"call": "femm.mo_getcircuitproperties(circuit)", "purpose": "returns [current, volts, flux_linkage]; complex phasors for f > 0, negative current for foil 2"},
        {"call": "femm.mo_selectblock(0, +/-yc); femm.mo_blockintegral(4/6/2/5/7/0); femm.mo_clearblock()", "purpose": "per-foil resistive loss (type 4, time-average for AC), total loss, energy, area, block current, A.J"},
        {"call": "femm.mo_numnodes(); femm.mo_numelements(); femm.mo_getprobleminfo()", "purpose": "mesh size and FEMM problem info readback"},
    ]


def run_two_foil_probe(
    spec: TwoFoilSpec | None = None,
    *,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    artifacts_dir: str | Path = DEFAULT_ARTIFACT_DIR,
    write_artifacts: bool = True,
) -> dict[str, Any]:
    """Run the real FEMM 2-D AC two-foil proximity probe, clean raw files, write JSON + MD."""
    spec = spec or TwoFoilSpec()
    started = datetime.now(timezone.utc)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")
    tmp_root.mkdir(parents=True, exist_ok=True)

    env = femm_environment()
    plan = build_case_plan(spec)
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "record_id": RECORD_ID,
        "kind": KIND,
        "tier_tags": ["L2_FEMM_2D_AC_TWO_FOIL_PROXIMITY", "L1_DOWELL_M1_REFERENCE", "L3_MAXWELL_3D_READ_ONLY_COMPARISON"],
        "hardware_release_status": "NOT_RELEASED",
        "status": STATUS_UNVERIFIED,
        "status_meaning": {
            STATUS_VERIFIED: "real FEMM AC magnetics solved live for the two-foil model and every gating post-check passed for this bounded 2-D probe",
            STATUS_FAILED: "real FEMM run completed but a gating post-check contradicted expectations (see validation_checks)",
            STATUS_UNVERIFIED: "FEMM/pyfemm unavailable or a real API/solver error prevented reliable AC readout; no FEMM numbers are claimed",
        },
        "timestamps_utc": {"started": started.isoformat(), "finished": None},
        "solver": {
            "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
            "interface": "pyfemm mi_*/mo_* API inside planarmag.solvers.femm.adapter.FemmSession (built-in cross-process lock + ASCII staging); all cases reuse one session",
            "femm_environment": env,
            "pyfemm_version": None,
            "model_scope": "2-D planar time-harmonic magnetics with eddy currents; two solid copper foils on separate series circuits with opposite prescribed peak currents",
            "tier_tag": "L2_FEMM_2D_AC_TWO_FOIL_PROXIMITY",
        },
        "api_contract": _api_contract(),
        "source_artifacts_read_only": {},
        "model": {
            "spec": asdict(spec),
            "derived": {
                "sigma_s_per_m": spec.sigma_s_per_m,
                "sigma_ms_per_m": spec.sigma_ms_per_m,
                "r_dc_per_foil_ohm": spec.r_dc_per_foil_ohm,
                "r_dc_total_two_foils_ohm": spec.r_dc_total_ohm,
                "r_dc_formula": "rho_ohm_m * depth_m / (width_m * thickness_m) per foil",
                "foil_center_y_mm": spec.foil_center_y_m * 1e3,
                "center_to_center_mm": spec.center_to_center_m * 1e3,
            },
            "geometry_mm": {
                "foil_width_x_mm": spec.width_m * 1e3,
                "foil_thickness_y_mm": spec.thickness_m * 1e3,
                "gap_y_mm": spec.gap_m * 1e3,
                "center_to_center_y_mm": spec.center_to_center_m * 1e3,
                "foil_1_bottom_x_range_mm": [-0.5 * spec.width_m * 1e3, 0.5 * spec.width_m * 1e3],
                "foil_1_bottom_y_range_mm": [-(0.5 * spec.gap_m + spec.thickness_m) * 1e3, -0.5 * spec.gap_m * 1e3],
                "foil_2_top_x_range_mm": [-0.5 * spec.width_m * 1e3, 0.5 * spec.width_m * 1e3],
                "foil_2_top_y_range_mm": [0.5 * spec.gap_m * 1e3, (0.5 * spec.gap_m + spec.thickness_m) * 1e3],
                "baseline_air_box_mm": [2 * spec.box_half_x_m * 1e3, 2 * spec.box_half_y_m * 1e3],
                "wide_check_air_box_mm": [2 * spec.wide_box_half_x_m * 1e3, 2 * spec.wide_box_half_y_m * 1e3],
                "depth_into_page_mm": spec.depth_m * 1e3,
                "depth_check_into_page_mm": spec.depth_check_m * 1e3,
                "outer_boundary": "A = 0 on all four air-box sides (Prescribed A, A0=0)",
            },
            "maxwell_geometry_mapping": {
                "maxwell_source": MAXWELL_TWO_FOILS_REL.as_posix(),
                "mapping": "FEMM cross-section plane = (Maxwell width x, Maxwell stack z): 2-D y = Maxwell z - 0.35 mm; out-of-page direction = Maxwell foil length +x.",
                "foil_1_bottom": "Maxwell cu_foil_1 at z=0 mm (size 20 x 5 x 0.5 mm, +1 A peak along +x) -> +1 A out of page at y=-0.35 mm.",
                "foil_2_top": "Maxwell cu_foil_2 at z=0.7 mm (size 20 x 5 x 0.5 mm, +1 A peak along -x) -> -1 A into page at y=+0.35 mm.",
                "note": "Equal |current| and mirror-symmetric geometry make the per-foil losses equal; global sign reversal of both currents would leave losses unchanged.",
            },
            "excitation": {
                "circuits": [
                    {"circuit": spec.foil_1_circuit, "foil": "foil_1_bottom", "connection": "series (circuittype=1)", "turns": 1, "prescribed_current_peak_a": +spec.current_peak_a},
                    {"circuit": spec.foil_2_circuit, "foil": "foil_2_top", "connection": "series (circuittype=1)", "turns": 1, "prescribed_current_peak_a": -spec.current_peak_a},
                ],
                "amplitude_convention": "peak",
                "loss_convention": "FEMM mo_blockintegral(4) is time-average resistive loss 0.5*Re(V I*) for peak current at f>0 and I^2*R at 0 Hz; R_ac = Re(V/I) per foil",
            },
            "materials": {
                "copper": {"mu_x": spec.mu_r, "mu_y": spec.mu_r, "hc_a_per_m": 0.0, "Cduct_ms_per_m": spec.sigma_ms_per_m, "lam_type": 0},
                "air": {"mu_x": 1.0, "mu_y": 1.0, "Cduct_ms_per_m": 0.0},
            },
        },
        "case_plan": plan,
        "cases": [],
        "one_d_references": {},
        "maxwell_3d_comparison": {"maxwell_source": None, "rows": [], "summary": {}},
        "validation_checks": [],
        "status_rationale": "",
        "limitations": _limitations(spec),
        "raw_cleanup": {"temp_root": str(tmp_root), "run_dir": None, "files": [], "file_count": 0, "total_bytes": 0, "all_deleted": None},
        "errors": [],
        "artifacts_written": {"json": None, "md": None},
    }
    try:
        result["solver"]["pyfemm_version"] = importlib.metadata.version("pyfemm")
    except Exception:
        pass

    result["source_artifacts_read_only"] = source_snapshot()
    maxwell_doc: Mapping[str, Any] | None = None
    maxwell_path = ROOT / MAXWELL_TWO_FOILS_REL
    if maxwell_path.exists():
        try:
            maxwell_doc = json.loads(maxwell_path.read_text(encoding="utf-8"))
        except Exception as exc:
            result["errors"].append({"stage": "read_maxwell_source", "case_id": None, "message": f"{type(exc).__name__}: {exc}"})
            maxwell_doc = None
    maxwell_extract = extract_maxwell_two_foils(maxwell_doc) if maxwell_doc is not None else None
    result["maxwell_3d_comparison"]["maxwell_source"] = {
        "path": MAXWELL_TWO_FOILS_REL.as_posix(),
        "available": maxwell_extract is not None,
        "sha256": result["source_artifacts_read_only"]["maxwell_two_foils"]["sha256_before"],
        "extract": maxwell_extract,
        "note": "read-only extraction; the Maxwell record and its UNVERIFIED_LIVE/validator grades are not modified or re-graded here",
    }

    if not env.get("available"):
        err = f"FEMM/pyfemm environment unavailable: {env.get('error')}"
        result["errors"].append({"stage": "environment", "case_id": None, "message": err})
        result["status"] = STATUS_UNVERIFIED
        result["status_rationale"] = "No real FEMM run was possible; retained failure evidence only, no AC numbers claimed."
        return _finalize_two_foil(result, artifacts_dir, write_artifacts, started)

    result["one_d_references"] = {
        f"{float(f) / 1e3:g}_khz": two_foil_1d_references(spec, float(f)) for f in spec.ac_frequencies_hz
    }

    run_dir = Path(tempfile.mkdtemp(prefix="run_", dir=str(tmp_root)))
    result["raw_cleanup"]["run_dir"] = str(run_dir)
    cases: dict[str, dict[str, Any]] = {}
    manifest: list[dict[str, Any]] = []
    cleanup: dict[str, Any] = {}
    live_error: str | None = None
    live_started = time.perf_counter()
    try:
        with FemmSession() as session:
            for item in plan:
                cid = item["case_id"]
                try:
                    rec = simulate_two_foil_case(
                        spec,
                        float(item["frequency_hz"]),
                        run_dir,
                        session=session,
                        case_id=cid,
                        mesh_copper_m=float(item["mesh_copper_m"]),
                        depth_m=float(item["depth_m"]),
                        box_half_x_m=float(item["box_half_x_m"]),
                        box_half_y_m=float(item["box_half_y_m"]),
                    )
                except TwoFoilFemmError as exc:
                    live_error = str(exc)
                    result["errors"].append({"stage": exc.stage, "case_id": exc.case_id, "message": str(exc)})
                    break
                cases[cid] = rec
                result["cases"].append(rec)
    except Exception as exc:  # FemmSession open/close failure
        live_error = f"FemmSession failure: {type(exc).__name__}: {exc}"
        result["errors"].append({"stage": "session", "case_id": None, "message": live_error})
    finally:
        solve_wall_s = time.perf_counter() - live_started
        manifest = _collect_manifest(run_dir)
        cleanup = _cleanup_run_dir(run_dir, manifest)
        files_rel = [
            {
                "relative_path": f["name"],
                "bytes": int(f["bytes"]),
                "sha256": f["sha256"],
                "deleted": bool(f["deleted"]),
            }
            for f in manifest
        ]
        tmp_root_removed = False
        try:
            if tmp_root.exists() and not any(tmp_root.iterdir()):
                tmp_root.rmdir()
                tmp_root_removed = True
        except OSError:
            tmp_root_removed = False
        result["raw_cleanup"] = {
            "temp_root": str(tmp_root),
            "run_dir": str(run_dir),
            "files": files_rel,
            "file_count": int(cleanup["file_count"]),
            "total_bytes": int(cleanup["total_bytes"]),
            "all_deleted": bool(cleanup["all_deleted"]),
            "run_dir_exists_after_cleanup": bool(cleanup["temp_dir_exists_after_cleanup"]),
            "tmp_root_removed": bool(tmp_root_removed),
            "tmp_root_exists_after_cleanup": bool(tmp_root.exists()),
            "status": "deleted_after_hash_manifest" if cleanup["all_deleted"] else "cleanup_incomplete",
        }
        result["timings_s"] = {"live_solve_wall_including_lock_s": solve_wall_s}

    if live_error is None:
        checks = validate_two_foil_cases(cases, spec)
        result["validation_checks"] = checks
        comparison = compare_two_foil(cases, spec, maxwell_extract)
        result["maxwell_3d_comparison"]["rows"] = comparison["rows"]
        result["maxwell_3d_comparison"]["summary"] = comparison["summary"]
        live_ok = len(cases) == len(plan)
        result["status"] = classify_status(checks, live_run_completed=live_ok, error=live_error)
        if result["status"] == STATUS_VERIFIED:
            ids = case_ids(spec)
            result["status_rationale"] = (
                "Real FEMM 4.2 2-D planar AC magnetics solved live for the opposite-current two-foil model: 0 Hz anchor, "
                + ", ".join(f"{float(f) / 1e3:g} kHz fine" for f in sorted(spec.ac_frequencies_hz))
                + f", 400 kHz coarse mesh, depth 1.0 m scaling and wider-box checks; all gating checks passed (DC anchor, per-foil "
                "KCL/block current, total and per-foil power identity, non-negative losses, mirror symmetry, R_ac > R_dc, "
                "R_ac increasing with frequency, mesh noise <= 1%, depth invariance, wide-box <= 2%). This verifies only this "
                "bounded 2-D probe model; it says nothing by itself about 3-D accuracy or hardware release."
            )
        elif result["status"] == STATUS_FAILED:
            failed = [c["name"] for c in checks if c.get("gating", True) and not c["passed"]]
            result["status_rationale"] = "FEMM solved but gating post-checks failed: " + ", ".join(failed)
        else:
            result["status_rationale"] = "Real FEMM run incomplete; see errors."
    else:
        result["status"] = STATUS_UNVERIFIED
        result["status_rationale"] = (
            "A real FEMM/pyfemm error prevented a reliable AC definition/readout; the real error is recorded in errors "
            "and no complete FEMM result is claimed for the failed case."
        )

    return _finalize_two_foil(result, artifacts_dir, write_artifacts, started)


def _finalize_two_foil(
    result: dict[str, Any],
    artifacts_dir: str | Path | None,
    write_artifacts: bool,
    started: datetime,
) -> dict[str, Any]:
    _complete_source_snapshot(result.get("source_artifacts_read_only") or {})
    result["timestamps_utc"]["finished"] = datetime.now(timezone.utc).isoformat()
    result["timestamps_utc"]["elapsed_s"] = (
        datetime.fromisoformat(result["timestamps_utc"]["finished"]) - started
    ).total_seconds()
    if write_artifacts and artifacts_dir is not None:
        out = Path(artifacts_dir)
        out.mkdir(parents=True, exist_ok=True)
        json_path = out / "two_foil_proximity_v015.json"
        md_path = out / "two_foil_proximity_v015.md"
        result["artifacts_written"] = {"json": str(json_path), "md": str(md_path)}
        write_json(json_path, result)
        write_text(md_path, render_markdown(result, json_path=json_path))
    return result


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def _fmt_ohm_mohm(v: float) -> str:
    return f"{v * 1e3:.6f}"


def render_markdown(result: dict[str, Any], *, json_path: str | Path | None = None) -> str:
    """Short human-readable summary generated strictly from the result dictionary."""
    st = result["status"]
    spec = result["model"]["spec"]
    derived = result["model"]["derived"]
    lines: list[str] = []
    lines.append("# FEMM 2-D 交流双铜箔邻近效应 vs Maxwell 3-D 双箔 / 1-D 参考（V0.1.5）")
    lines.append("")
    lines.append(f"- **状态：`{st}`** — {result['status_rationale']}")
    lines.append(f"- 生成时间（UTC）：`{result['timestamps_utc']['finished']}`；耗时 {result['timestamps_utc']['elapsed_s']:.1f} s")
    lines.append(
        f"- 求解器：{result['solver']['name']}；pyfemm `{result['solver'].get('pyfemm_version')}`；经 `FemmSession` 内置跨进程锁调用（未手动加锁）"
    )
    lines.append(
        "- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），有涡流；两片实心铜箔、各自串联电路、反向峰值电流 ±1 A；"
        "**仅是本探针模型的实测结果，不是生产 AC 适配器，不是 3-D，也不是硬件发布（NOT_RELEASED）**"
    )
    if json_path is not None:
        lines.append(f"- 数据：`{Path(json_path).name}`（同目录），本文件由其自动生成")
    lines.append("")
    lines.append("## 模型与设置")
    lines.append("")
    lines.append(
        f"- 几何（对应 Maxwell `maxwell_3d_two_foils.json` 截面）：两片铜箔每片 {spec['width_m'] * 1e3:g} mm（x，宽）× {spec['thickness_m'] * 1e3:g} mm（y，厚），"
        f"y 向间隙 {spec['gap_m'] * 1e3:g} mm（中心距 {derived['center_to_center_mm']:g} mm）；挤出深度 {spec['depth_m'] * 1e3:g} mm（= Maxwell 箔长 20 mm；R_ac/R_dc 与 2-D 深度无关），"
        f"深度检查 {spec['depth_check_m']:g} m"
    )
    lines.append(
        f"- 空气盒：基准 {2 * spec['box_half_x_m'] * 1e3:g} mm × {2 * spec['box_half_y_m'] * 1e3:g} mm（half-axes {spec['box_half_x_m'] * 1e3:g} × {spec['box_half_y_m'] * 1e3:g} mm）；"
        f"更宽检查盒 {2 * spec['wide_box_half_x_m'] * 1e3:g} mm × {2 * spec['wide_box_half_y_m'] * 1e3:g} mm；外边界均为 A = 0（Prescribed A, A0 = 0）"
    )
    lines.append(
        f"- 铜：μr = {spec['mu_r']:g}，ρ = {spec['rho_ohm_m']:g} Ω·m → σ = {derived['sigma_s_per_m'] / 1e6:.4f} MS/m（`mi_addmaterial` 的 Cduct 单位为 MS/m）；"
        f"每片 R_dc = ρ·depth/(w·t) = {derived['r_dc_per_foil_ohm']:.6g} Ω，两片合计 {derived['r_dc_total_two_foils_ohm']:.6g} Ω"
    )
    lines.append(
        f"- 电路/激励：两片各自独立串联电路（circuittype = 1，turns = 1）：`{spec['foil_1_circuit']}`（foil 1 下片，y = −{derived['foil_center_y_mm']:g} mm，+{spec['current_peak_a']:g} A 峰值，出纸面）与 "
        f"`{spec['foil_2_circuit']}`（foil 2 上片，y = +{derived['foil_center_y_mm']:g} mm，−{spec['current_peak_a']:g} A 峰值，入纸面）；"
        f"频率 0 Hz（仅直流锚点）、{'、'.join(f'{float(f) / 1e3:g} kHz' for f in spec['ac_frequencies_hz'])}"
    )
    lines.append(
        f"- 网格：铜细网格 {spec['mesh_copper_m'] * 1e3:g} mm、粗网格 {spec['mesh_copper_coarse_m'] * 1e3:g} mm（仅最高频噪声检查），空气 {spec['mesh_air_m'] * 1e3:g} mm；"
        "坐标映射：FEMM 截面 =（Maxwell 宽 x，Maxwell 叠层 z），出纸面 = Maxwell 箔长 +x"
    )
    lines.append("")
    lines.append("## 真实求解结果（FEMM 复电路读数，每片）")
    lines.append("")
    if result["cases"]:
        lines.append(
            "| case | f (kHz) | depth (m) | box (mm) | 铜网格 (mm) | 节点/单元 | 箔 | I 设定 (A) | R_ac (mΩ) | X (mΩ) | R_ac/R_dc | P_block(4) (W) | P_circuit (W) | 电流残差 | 功率残差 |"
        )
        lines.append("|---|---:|---:|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|")
        for c in result["cases"]:
            tag = f"{c['frequency_hz'] / 1e3:g}"
            box = f"{c['air_box_mm'][0]:g}×{c['air_box_mm'][1]:g}"
            for cname in (spec["foil_1_circuit"], spec["foil_2_circuit"]):
                f = c["circuits"][cname]
                lines.append(
                    f"| {c['case_id']} | {tag} | {c['depth_m']:g} | {box} | {c['mesh_copper_mm']:g} | {c['mesh']['nodes']}/{c['mesh']['elements']} | "
                    f"{cname} | {f['prescribed_current_peak_a']:g} | {_fmt_ohm_mohm(f['impedance']['re_ohm'])} | {_fmt_ohm_mohm(f['impedance']['im_ohm'])} | "
                    f"{f['r_ac_over_r_dc']:.4f} | {f['losses']['resistive_loss_block_integral_w']:.6g} | "
                    f"{f['losses']['expected_power_from_circuit_w']:.6g} | {f['checks']['current_residual_rel']:.2e} | {f['checks']['power_identity_rel']:.2e} |"
                )
        lines.append("")
        lines.append(
            "约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`（f > 0 为复数相量）。每片 `R_ac = Re(V/I)`，`X = Im(V/I)`。"
            "AC 下每片电阻损耗块积分（类型 4）为峰值电流对应的时间平均损耗 `0.5·Re(V·I*)`；0 Hz 下为 `Re(V·I*) = I²R`。"
            "两片为独立电路，串联总 R_ac = 两片 R_ac 之和为后处理求和。"
        )
    else:
        lines.append("本次没有获得任何真实 FEMM 求解结果；未编造任何数值。")
    if result["errors"]:
        lines.append("")
        lines.append("## 错误 / API 失败记录")
        lines.append("")
        for e in result["errors"]:
            lines.append(f"- stage=`{e['stage']}` case=`{e['case_id']}`: {e['message']}")
    lines.append("")
    lines.append("## 与 Maxwell 3-D 双箔 / 1-D 参考对比（每片 R_ac/R_dc）")
    lines.append("")
    comp = result.get("maxwell_3d_comparison") or {}
    rows = comp.get("rows") or []
    if rows:
        lines.append(
            "| f (kHz) | FEMM 2-D 每片 R_ac/R_dc | Maxwell 3-D 每片 R_ac/R_dc | FEMM vs Maxwell | ≤10% | Dowell m=1 | FEMM vs Dowell | Maxwell vs Dowell | 两面对称 1-D 平板 | FEMM vs 两面对称 | 夹在 1-D 之间 |"
        )
        lines.append("|---:|---:|---:|---:|:---:|---:|---:|---:|---:|---:|:---:|")
        for r in rows:
            if not r.get("available"):
                lines.append(f"| {r['frequency_hz'] / 1e3:g} | — | — | — | — | — | — | — | — | — | — |")
                continue
            ff = r["femm_2d_per_foil"]
            od = r["one_d_reference"]
            mw = r.get("maxwell_3d_per_foil")
            fx = r.get("femm_vs_maxwell_3d")
            if mw and fx:
                lines.append(
                    f"| {r['frequency_hz'] / 1e3:g} | {ff['r_ac_over_r_dc']:.4f} | {mw['r_ac_over_r_dc']:.4f} | "
                    f"{fx['r_ac_over_r_dc_rel_diff'] * 100:+.2f}% | {'是' if fx['within_10pct'] else '否'} | "
                    f"{od['f_r_dowell_m1']:.4f} | {od['femm_vs_dowell_m1_rel_diff'] * 100:+.2f}% | "
                    f"{od['maxwell_vs_dowell_m1_rel_diff'] * 100:+.2f}% | {od['f_r_symmetric_two_sided_slab']:.4f} | "
                    f"{od['femm_vs_symmetric_slab_rel_diff'] * 100:+.2f}% | {'是' if od['femm_between_1d_brackets'] else '否'} |"
                )
            else:
                lines.append(
                    f"| {r['frequency_hz'] / 1e3:g} | {ff['r_ac_over_r_dc']:.4f} | — | — | — | "
                    f"{od['f_r_dowell_m1']:.4f} | {od['femm_vs_dowell_m1_rel_diff'] * 100:+.2f}% | — | "
                    f"{od['f_r_symmetric_two_sided_slab']:.4f} | {od['femm_vs_symmetric_slab_rel_diff'] * 100:+.2f}% | "
                    f"{'是' if od['femm_between_1d_brackets'] else '否'} |"
                )
        lines.append("")
        for r in rows:
            if r.get("interpretation"):
                lines.append(f"- `{r['interpretation']}`")
        s = comp.get("summary") or {}
        if s.get("conclusion"):
            lines.append("")
            lines.append(f"**结论（自动生成，仅限本模型）：** {s['conclusion']}")
        lines.append("")
        lines.append(
            "说明：Maxwell 3-D 数字只读取自 `artifacts/maxwell_v012/maxwell_3d_two_foils.json`（每片 R_ac/R_dc 由总 SolidLoss 等分假设得到）；"
            "其电导率 58 MS/m 与 FEMM 的 1/1.724e-8 = 58.0046 MS/m 差 0.008%。Dowell m=1 是反向电流双箔（每片单侧场）的匹配 1-D 参考，"
            "两面对称平板是孤立箔对照；1-D 均假设无限宽，有限宽 5 mm 箔存在边缘拥挤，偏离 1-D 属预期。"
        )
    else:
        lines.append("无可用对比结果。")
    lines.append("")
    lines.append("## 校验（门控项决定状态）")
    lines.append("")
    if result["validation_checks"]:
        lines.append("| 检查 | 门控 | 通过 | 数值 | 限值 | 说明 |")
        lines.append("|---|---|---|---:|---:|---|")
        for chk in result["validation_checks"]:
            v = chk["value"]
            val = "—" if v is None else (f"{v:.3e}" if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v))
            lim = "—" if chk["limit"] is None else f"{chk['limit']:.3g}"
            lines.append(
                f"| {_md_cell(chk['name'])} | {'是' if chk['gating'] else '否（参考）'} | {chk['passed']} | {val} | {lim} | {_md_cell(chk['note'])} |"
            )
    else:
        lines.append("无（未完成真实求解）。")
    lines.append("")
    raw = result.get("raw_cleanup") or {}
    lines.append("## 原始文件与清理")
    lines.append("")
    lines.append(
        f"- 暂存目录：`{raw.get('temp_root')}`；运行子目录 `{raw.get('run_dir')}`；共 {raw.get('file_count', 0)} 个文件 / {raw.get('total_bytes', 0)} 字节；"
        f"全部删除：`{raw.get('all_deleted')}`；暂存根目录已移除：`{raw.get('tmp_root_removed')}`"
    )
    if raw.get("files"):
        lines.append("")
        lines.append("| 文件 | 字节 | SHA-256 | 已删除 |")
        lines.append("|---|---:|---|---|")
        for f in raw["files"]:
            lines.append(f"| {f['relative_path']} | {f['bytes']} | `{f['sha256']}` | {f['deleted']} |")
    lines.append("")
    lines.append("## 只读源产物哈希（运行前后）")
    lines.append("")
    for key, meta in (result.get("source_artifacts_read_only") or {}).items():
        if isinstance(meta, dict):
            lines.append(
                f"- `{key}` (`{meta.get('path')}`): unchanged=`{meta.get('unchanged')}`，sha256=`{meta.get('sha256_before')}`"
            )
    lines.append("")
    lines.append("## 局限与边界")
    lines.append("")
    for lim in result["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the real FEMM 2-D AC two-foil proximity probe vs Maxwell 3-D / 1-D.")
    parser.add_argument("--artifacts-dir", default=str(ARTIFACT_DIR))
    parser.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT))
    args = parser.parse_args(argv)
    result = run_two_foil_probe(temp_root=args.temp_root, artifacts_dir=args.artifacts_dir)
    summary = {
        "status": result["status"],
        "cases": len(result["cases"]),
        "errors": result["errors"],
        "raw_files_deleted": result["raw_cleanup"].get("all_deleted"),
        "raw_file_count": result["raw_cleanup"].get("file_count"),
        "raw_total_bytes": result["raw_cleanup"].get("total_bytes"),
        "comparison_summary": (result.get("maxwell_3d_comparison") or {}).get("summary"),
        "json": result["artifacts_written"].get("json"),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if result["status"] == STATUS_VERIFIED else 1


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
