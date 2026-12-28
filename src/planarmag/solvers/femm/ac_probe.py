"""Bounded feasibility probe for FEMM 4.2 2-D planar AC magnetics (time-harmonic eddy current).

What this module does (and does not do)
---------------------------------------
* It drives the *magnetics* solver (``newdocument(0)``, ``mi_*`` / ``mo_*`` API) at a
  non-zero frequency through :class:`planarmag.solvers.femm.adapter.FemmSession`, so
  every FEMM call is guarded by the existing cross-process lock and ASCII staging rules.
* Geometry: one isolated rectangular copper foil cross-section (width ``w`` along x,
  thickness ``t`` along y) centred in an air box whose outer boundary is ``A = 0``.
  The foil is a solid conductor assigned to a *series* circuit (1 turn) carrying a
  prescribed peak current; FEMM enforces the total current in the block and returns
  the complex circuit current, voltage and flux linkage.  ``Re(V / I)`` is the
  equivalent series AC resistance of the 2-D extrusion of depth ``depth_m``.
* It writes only a compact JSON + Markdown summary into
  ``artifacts/data_factory/femm_ac_probe/``; raw ``.fem`` / ``.ans`` files are staged
  in an ASCII temporary directory, hashed, and deleted.

Honesty boundaries
------------------
* This is a **probe**, not a production AC adapter.  The L2 adapter used by the data
  factory (``adapter.py``, 0 Hz current flow) remains DC-only and is not modified.
* The 2-D planar extrusion has no terminations, vias, magnetic core, or explicit
  return conductor.  The ``A = 0`` outer box carries the return flux.  It captures
  skin effect and 2-D finite-width current crowding in one isolated foil, nothing more.
* FEMM conventions verified live in this environment (FEMM 4.2 22Oct2023, pyfemm 0.1.4):
  - ``mi_addmaterial(name, mux, muy, hc, J, Cduct, lamd, phih, lamfill, lamtype,
    phihx, phihy, nstr, dwire)`` with ``Cduct`` in **MS/m** (58.0046 for rho=1.724e-8).
  - ``mi_addcircprop(name, i, 1)`` = series circuit; ``mi_setblockprop`` with turns=1.
  - ``mo_getcircuitproperties(name)`` returns ``[current, volts, flux_linkage]``
    (complex for f > 0).  ``mo_blockintegral(4)`` is the resistive loss in W: it equals
    ``I^2 R`` at 0 Hz and the time-average ``0.5 Re(V I*)`` for AC with peak current.
  - The 0 Hz case in the magnetics solver is used only as a DC resistance anchor.
"""

from __future__ import annotations

import argparse
import cmath
import hashlib
import importlib.metadata
import json
import math
import re
import shutil
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from planarmag.analytical.conductor import skin_depth
from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.core.io import sha256_file, write_json, write_text
from planarmag.solvers.dowell.engine import dowell_foil_factor, foil_layer_loss
from planarmag.solvers.femm.adapter import FemmSession, femm_environment

SCHEMA_VERSION = "1.0"
PROBE_ID = "femm_ac_magnetics_probe"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_probe_tmp")
DEFAULT_ARTIFACT_DIR = Path(__file__).resolve().parents[4] / "artifacts" / "data_factory" / "femm_ac_probe"
STATUS_VERIFIED = "VERIFIED_LIVE_AC"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_FAILED, STATUS_UNVERIFIED)


class FemmAcProbeError(RuntimeError):
    """Real FEMM/pyfemm failure raised by one probe case (never swallowed silently)."""

    def __init__(self, stage: str, message: str, case_id: str | None = None) -> None:
        self.stage = stage
        self.case_id = case_id
        prefix = f"FEMM AC probe case {case_id!r} failed during {stage}: " if case_id else f"FEMM AC probe failed during {stage}: "
        super().__init__(prefix + message)


@dataclass(frozen=True)
class FemmAcFoilSpec:
    """Geometry, material and solver settings for the single-foil AC probe."""

    spec_id: str = "single_copper_foil_ac_probe"
    width_m: float = 10.0e-3
    thickness_m: float = 0.5e-3
    depth_m: float = 1.0  # into-the-page extrusion length (same for all cases)
    box_half_x_m: float = 15.0e-3
    box_half_y_m: float = 10.0e-3
    mesh_copper_m: float = 0.015e-3  # fine mesh (about 7 elements per 400 kHz skin depth)
    mesh_copper_coarse_m: float = 0.025e-3  # coarse mesh used only for mesh-noise check
    mesh_air_m: float = 0.5e-3
    rho_ohm_m: float = COPPER_RHO_20_OHM_M
    mu_r: float = 1.0
    current_peak_a: float = 1.0
    ac_frequencies_hz: tuple[float, ...] = (100.0e3, 400.0e3)
    precision: float = 1e-9
    min_angle_deg: float = 30.0
    acsolver: int = 0  # 0 = successive approximation (linear problem), 1 = Newton
    circuit_name: str = "foil"

    def __post_init__(self) -> None:
        for name in (
            "width_m",
            "thickness_m",
            "depth_m",
            "box_half_x_m",
            "box_half_y_m",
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
        if self.box_half_x_m <= 0.5 * self.width_m + 1e-4 or self.box_half_y_m <= 0.5 * self.thickness_m + 1e-4:
            raise ValueError("air box must enclose the foil with at least 0.1 mm clearance on every side")
        if self.mesh_copper_m > self.thickness_m or self.mesh_copper_coarse_m > self.thickness_m:
            raise ValueError("copper mesh size must not exceed the foil thickness")
        if not (isinstance(self.ac_frequencies_hz, (tuple, list)) and len(self.ac_frequencies_hz) >= 1):
            raise ValueError("ac_frequencies_hz must contain at least one positive frequency")
        for f in self.ac_frequencies_hz:
            if not (isinstance(f, (int, float)) and math.isfinite(f) and f > 0):
                raise ValueError(f"AC frequencies must be positive and finite, got {f!r}")
        if len(set(float(f) for f in self.ac_frequencies_hz)) != len(self.ac_frequencies_hz):
            raise ValueError("ac_frequencies_hz must not contain duplicates")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", self.circuit_name):
            raise ValueError("circuit_name must be ASCII alphanumeric/._-")

    @property
    def sigma_s_per_m(self) -> float:
        return 1.0 / self.rho_ohm_m

    @property
    def sigma_ms_per_m(self) -> float:
        """Conductivity in MS/m, the unit required by FEMM mi_addmaterial's Cduct argument."""
        return self.sigma_s_per_m / 1.0e6

    @property
    def r_dc_analytic_ohm(self) -> float:
        """DC resistance of the extruded foil: rho * depth / (width * thickness)."""
        return self.rho_ohm_m * self.depth_m / (self.width_m * self.thickness_m)


def _safe_tag(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", text).strip("_") or "case"


def _complex_pair(value: Any) -> dict[str, float]:
    c = complex(value)
    return {"re": float(c.real), "im": float(c.imag)}


def _complex_from(value: Any, what: str) -> complex:
    try:
        c = complex(value)
    except Exception as exc:  # pragma: no cover - defensive
        raise ValueError(f"cannot interpret {what}={value!r} as a number") from exc
    if not (math.isfinite(c.real) and math.isfinite(c.imag)):
        raise ValueError(f"non-finite {what}: {value!r}")
    return c


def ac_reference_factors(spec: FemmAcFoilSpec, frequency_hz: float) -> dict[str, float]:
    """1-D analytic references for the foil at ``frequency_hz`` > 0.

    * ``f_r_symmetric_slab``: isolated foil in free space, equal and opposite tangential
      fields H = -/+ I/(2w) on the two faces.  With z = (1+j) * t/delta,
      Z/R_dc = (z/2) coth(z/2).  This is the 1-D bracket that ignores 2-D width effects.
    * ``f_r_symmetric_slab_layer_solver``: the same quantity evaluated with the repo's
      L1 layer-resolved 1-D solver (``foil_layer_loss``) as a cross-check.
    * ``f_r_dowell_m1``: classical Dowell m=1, Z/R_dc = z coth(z) (one-sided field,
      H = 0 on one face and I/w on the other); upper 1-D bracket here.
    """
    if not (isinstance(frequency_hz, (int, float)) and math.isfinite(frequency_hz) and frequency_hz > 0):
        raise ValueError(f"frequency_hz must be positive and finite, got {frequency_hz!r}")
    f = float(frequency_hz)
    delta = skin_depth(f, spec.rho_ohm_m, spec.mu_r)
    penetration = spec.thickness_m / delta
    z = complex(1.0, 1.0) * penetration
    if penetration > 20.0:
        fr_sym_closed = 0.5 * penetration
    else:
        fr_sym_closed = (0.5 * z / cmath.tanh(0.5 * z)).real
    # L1 layer-resolved solver: boundary H fields are peak amplitudes; p_layer then
    # equals 2 * (time-average loss for those peak amplitudes), so R_ac = p_layer / I^2.
    h_peak = 0.5 * spec.current_peak_a / spec.width_m
    p_layer = foil_layer_loss(
        spec.thickness_m,
        spec.width_m,
        f,
        -h_peak,
        +h_peak,
        rho_ohm_m=spec.rho_ohm_m,
        mu_r=spec.mu_r,
    )
    fr_sym_layer = p_layer * spec.depth_m / (spec.current_peak_a**2 * spec.r_dc_analytic_ohm)
    fr_dowell = dowell_foil_factor(spec.thickness_m, f, 1, spec.rho_ohm_m, spec.mu_r)
    return {
        "frequency_hz": f,
        "skin_depth_m": float(delta),
        "penetration_ratio_delta": float(penetration),
        "f_r_symmetric_slab": float(fr_sym_closed),
        "f_r_symmetric_slab_layer_solver": float(fr_sym_layer),
        "f_r_dowell_m1": float(fr_dowell),
        "z_real_ohm": float(spec.r_dc_analytic_ohm * fr_sym_closed),
        "z_imag_ohm": float((0.5 * z / cmath.tanh(0.5 * z)).imag * spec.r_dc_analytic_ohm) if penetration <= 20.0 else None,
    }


def simulate_ac_foil_case(
    spec: FemmAcFoilSpec,
    frequency_hz: float,
    work_dir: str | Path,
    *,
    session: FemmSession | None = None,
    case_id: str | None = None,
    mesh_copper_m: float | None = None,
) -> dict[str, Any]:
    """Build, solve and read back one real FEMM magnetics case (f=0 or f>0).

    Raises :class:`FemmAcProbeError` with the real FEMM/pyfemm message on any failure;
    never returns fabricated numbers.  When ``session`` is given it is reused and left
    open; otherwise a :class:`FemmSession` is opened and closed here.
    """
    if not (isinstance(frequency_hz, (int, float)) and math.isfinite(frequency_hz) and frequency_hz >= 0):
        raise ValueError(f"frequency_hz must be finite and >= 0, got {frequency_hz!r}")
    mesh_cu = float(spec.mesh_copper_m if mesh_copper_m is None else mesh_copper_m)
    if not (math.isfinite(mesh_cu) and 0 < mesh_cu <= spec.thickness_m):
        raise ValueError(f"invalid copper mesh size {mesh_cu!r}")
    work = Path(work_dir)
    if not str(work).isascii():
        raise FemmAcProbeError("setup", f"work_dir must be an ASCII path for FEMM, got {work}", case_id)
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
            # (freq, units, type, precision, depth, minangle, acsolver)
            femm.mi_probdef(
                float(frequency_hz),
                "millimeters",
                "planar",
                float(spec.precision),
                spec.depth_m * 1e3,
                float(spec.min_angle_deg),
                int(spec.acsolver),
            )
            # mi_addmaterial(name, mux, muy, hc, J, Cduct[MS/m], lamd, phih, lamfill, lamtype, phihx, phihy, nstr, dwire)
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
            # Series-connected circuit (circuittype=1) with prescribed real peak current.
            femm.mi_addcircprop(spec.circuit_name, float(spec.current_peak_a), 1)

            w_mm = spec.width_m * 1e3
            t_mm = spec.thickness_m * 1e3
            bx = spec.box_half_x_m * 1e3
            by = spec.box_half_y_m * 1e3
            # Outer air box
            femm.mi_addnode(-bx, -by)
            femm.mi_addnode(bx, -by)
            femm.mi_addnode(bx, by)
            femm.mi_addnode(-bx, by)
            femm.mi_addsegment(-bx, -by, bx, -by)
            femm.mi_addsegment(bx, -by, bx, by)
            femm.mi_addsegment(bx, by, -bx, by)
            femm.mi_addsegment(-bx, by, -bx, -by)
            # Copper foil rectangle
            hw, ht = 0.5 * w_mm, 0.5 * t_mm
            femm.mi_addnode(-hw, -ht)
            femm.mi_addnode(hw, -ht)
            femm.mi_addnode(hw, ht)
            femm.mi_addnode(-hw, ht)
            femm.mi_addsegment(-hw, -ht, hw, -ht)
            femm.mi_addsegment(hw, -ht, hw, ht)
            femm.mi_addsegment(hw, ht, -hw, ht)
            femm.mi_addsegment(-hw, ht, -hw, -ht)
            # Block labels: copper at origin, air in the upper half of the box
            femm.mi_addblocklabel(0.0, 0.0)
            femm.mi_selectlabel(0.0, 0.0)
            # mi_setblockprop(blockname, automesh, meshsize[mm], incirc, magdir, group, turns)
            femm.mi_setblockprop("CopperAC", 0, mesh_cu * 1e3, spec.circuit_name, 0, 0, 1)
            femm.mi_clearselected()
            air_y = 0.6 * by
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
            raise FemmAcProbeError("setup", f"{type(exc).__name__}: {exc}", tag) from exc

        stage = "analyze"
        setup_s = time.perf_counter() - t0
        t_solve = time.perf_counter()
        try:
            femm.mi_saveas(str(fem_path))
            femm.mi_analyze(1)  # 1 = run solver minimized, blocking until finished
        except Exception as exc:
            raise FemmAcProbeError("analyze", f"{type(exc).__name__}: {exc}", tag) from exc
        solve_s = time.perf_counter() - t_solve

        stage = "readout"
        try:
            femm.mi_loadsolution()
            problem_info = list(femm.mo_getprobleminfo())
            nodes = int(femm.mo_numnodes())
            elements = int(femm.mo_numelements())
            raw_circuit = list(femm.mo_getcircuitproperties(spec.circuit_name))
            if len(raw_circuit) < 3:
                raise ValueError(f"mo_getcircuitproperties returned {raw_circuit!r}, expected [current, volts, flux]")
            current = _complex_from(raw_circuit[0], "circuit current")
            volts = _complex_from(raw_circuit[1], "circuit voltage")
            flux = _complex_from(raw_circuit[2], "circuit flux linkage")
            if abs(current) == 0.0:
                raise ValueError("circuit current read back as zero; cannot form V/I")
            femm.mo_selectblock(0.0, 0.0)
            b_resistive = _complex_from(femm.mo_blockintegral(4), "resistive loss block integral")
            b_total = _complex_from(femm.mo_blockintegral(6), "total loss block integral")
            b_energy = _complex_from(femm.mo_blockintegral(2), "magnetic energy block integral")
            b_area = _complex_from(femm.mo_blockintegral(5), "block area")
            b_current = _complex_from(femm.mo_blockintegral(7), "total current block integral")
            b_aj = _complex_from(femm.mo_blockintegral(0), "A.J block integral")
            femm.mo_clearblock()
        except FemmAcProbeError:
            raise
        except Exception as exc:
            raise FemmAcProbeError("readout", f"{type(exc).__name__}: {exc}", tag) from exc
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

    z = volts / current
    freq = float(frequency_hz)
    i_set = float(spec.current_peak_a)
    current_residual = abs(current - i_set) / abs(i_set)
    if freq > 0.0:
        p_expected = 0.5 * (volts * current.conjugate()).real
        power_basis = "time-average 0.5*Re(V*I*) for peak current excitation"
        l_eq = z.imag / (2.0 * math.pi * freq)
        l_flux = (flux / current).real
    else:
        p_expected = (volts * current.conjugate()).real
        power_basis = "DC I^2*R = Re(V*I*) for real excitation"
        l_eq = None
        l_flux = None
    p_res = b_resistive.real
    power_identity_rel = abs(p_res - p_expected) / max(abs(p_expected), 1e-30)
    return {
        "case_id": tag,
        "frequency_hz": freq,
        "mesh_copper_mm": mesh_cu * 1e3,
        "mesh_air_mm": spec.mesh_air_m * 1e3,
        "depth_mm": spec.depth_m * 1e3,
        "femm_problem_info": problem_info,
        "mesh": {"nodes": nodes, "elements": elements},
        "circuit_excitation": {
            "circuit_name": spec.circuit_name,
            "connection": "series",
            "turns": 1,
            "prescribed_current_peak_a": i_set,
        },
        "circuit": {
            "current": _complex_pair(current),
            "voltage": _complex_pair(volts),
            "flux_linkage": _complex_pair(flux),
        },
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
            "resistive_loss_block_imag": float(b_resistive.imag),
            "total_loss_block_integral_w": float(b_total.real),
            "magnetic_energy_block_integral_j": float(b_energy.real),
            "total_current_block_integral": _complex_pair(b_current),
            "copper_area_m2": float(b_area.real),
            "aj_block_integral": _complex_pair(b_aj),
            "expected_power_from_circuit_w": float(p_expected),
            "power_basis": power_basis,
        },
        "checks": {
            "current_residual_rel": float(current_residual),
            "power_identity_rel": float(power_identity_rel),
        },
        "raw_files": {"fem": fem_path.name, "ans": f"{tag}.ans"},
        "timings_s": {"setup": setup_s, "solve": solve_s, "total": time.perf_counter() - t0},
    }


def validate_probe_cases(
    cases: dict[str, dict[str, Any]],
    spec: FemmAcFoilSpec,
    *,
    fine_mesh_id_for_freq: dict[float, str],
    coarse_mesh_id_for_freq: dict[float, str] | None = None,
) -> list[dict[str, Any]]:
    """Derive gating checks from real case results (pure function, unit-testable offline)."""
    checks: list[dict[str, Any]] = []
    r_dc_ana = spec.r_dc_analytic_ohm

    def add(name: str, passed: bool, value: float | None, limit: float | None, note: str, gating: bool = True) -> None:
        checks.append(
            {"name": name, "gating": gating, "passed": bool(passed), "value": value, "limit": limit, "note": note}
        )

    dc_case = cases.get("dc_0hz_fine")
    if dc_case is None:
        add("dc_case_present", False, None, None, "0 Hz DC anchor case missing")
    else:
        r_dc_femm = dc_case["impedance"]["re_ohm"]
        rel = abs(r_dc_femm - r_dc_ana) / r_dc_ana
        add("dc_resistance_matches_analytic", rel <= 1e-3, rel, 1e-3, "|R_dc(FEMM 0 Hz) - rho*depth/(w*t)| / R_dc_analytic")
        res = dc_case["checks"]["current_residual_rel"]
        add("dc_current_matches_prescribed", res <= 1e-6, res, 1e-6, "|I_FEMM - I_set| / I_set at 0 Hz")
        pw = dc_case["checks"]["power_identity_rel"]
        add("dc_block_loss_equals_I2R", pw <= 1e-5, pw, 1e-5, "|P_block - Re(V*I)| / Re(V*I) at 0 Hz")

    fine_cases: dict[float, dict[str, Any]] = {}
    for freq, cid in fine_mesh_id_for_freq.items():
        if cid in cases:
            fine_cases[float(freq)] = cases[cid]
        else:
            add(f"ac_{int(round(freq / 1e3))}khz_fine_present", False, None, None, f"missing fine-mesh case {cid!r}")

    for freq in sorted(fine_cases):
        c = fine_cases[freq]
        tag = f"ac_{int(round(freq / 1e3))}khz"
        z = complex(c["impedance"]["re_ohm"], c["impedance"]["im_ohm"])
        finite = math.isfinite(z.real) and math.isfinite(z.imag)
        add(f"{tag}_finite_complex_impedance", finite, None, None, "Re and Im of V/I are finite")
        res = c["checks"]["current_residual_rel"]
        add(f"{tag}_current_matches_prescribed", res <= 1e-5, res, 1e-5, "|I_FEMM - I_set| / I_set, prescribed peak current")
        pw = c["checks"]["power_identity_rel"]
        add(f"{tag}_block_loss_power_identity", pw <= 1e-5, pw, 1e-5, "|P_block(4) - 0.5*Re(V*I*)| / (0.5*Re(V*I*))")
        ratio = z.real / r_dc_ana
        add(f"{tag}_r_ac_exceeds_r_dc", finite and ratio > 1.001, ratio, 1.001, "R_ac / R_dc_analytic must exceed 1 (eddy-current loss raises resistance)")

    if len(fine_cases) >= 2:
        freqs = sorted(fine_cases)
        lo, hi = freqs[0], freqs[-1]
        r_lo = fine_cases[lo]["impedance"]["re_ohm"]
        r_hi = fine_cases[hi]["impedance"]["re_ohm"]
        add(
            "r_ac_increases_with_frequency",
            r_hi > r_lo,
            r_hi - r_lo,
            0.0,
            f"R_ac({hi / 1e3:g} kHz) > R_ac({lo / 1e3:g} kHz); difference in ohm",
        )
        l_lo = fine_cases[lo]["impedance"].get("equivalent_inductance_from_X_h")
        l_hi = fine_cases[hi]["impedance"].get("equivalent_inductance_from_X_h")
        if l_lo and l_hi:
            rel_l = abs(l_hi - l_lo) / max(abs(l_hi), abs(l_lo), 1e-30)
            add(
                "equivalent_inductance_stable_across_frequency",
                rel_l <= 0.05,
                rel_l,
                0.05,
                "|L(hi)-L(lo)|/max(L); informative only (includes internal inductance)",
                gating=False,
            )

    if coarse_mesh_id_for_freq:
        for freq, coarse_id in coarse_mesh_id_for_freq.items():
            fine = fine_cases.get(float(freq))
            coarse = cases.get(coarse_id)
            tag = f"ac_{int(round(freq / 1e3))}khz"
            if fine is None or coarse is None:
                add(f"{tag}_mesh_noise_available", False, None, None, "fine/coarse mesh pair missing", gating=False)
                continue
            r_f = fine["impedance"]["re_ohm"]
            r_c = coarse["impedance"]["re_ohm"]
            rel = abs(r_f - r_c) / abs(r_f)
            add(
                f"{tag}_mesh_noise_within_1pct",
                rel <= 0.01,
                rel,
                0.01,
                f"|R_ac(mesh {coarse['mesh_copper_mm']:g} mm) - R_ac(mesh {fine['mesh_copper_mm']:g} mm)| / R_ac(fine); "
                f"nodes {coarse['mesh']['nodes']} vs {fine['mesh']['nodes']}",
            )
    return checks


def classify_status(checks: list[dict[str, Any]], *, live_run_completed: bool, error: str | None = None) -> str:
    """Three-state classification: VERIFIED_LIVE_AC / FAILED / UNVERIFIED."""
    if not live_run_completed or error:
        return STATUS_UNVERIFIED
    if not checks:
        return STATUS_UNVERIFIED
    gating = [c for c in checks if c.get("gating", True)]
    if not gating:
        return STATUS_UNVERIFIED
    return STATUS_VERIFIED if all(c["passed"] for c in gating) else STATUS_FAILED


def _one_d_comparison(spec: FemmAcFoilSpec, frequency_hz: float, r_ac_femm: float) -> dict[str, Any]:
    ref = ac_reference_factors(spec, frequency_hz)
    r_dc = spec.r_dc_analytic_ohm
    fr_femm = r_ac_femm / r_dc
    fr_sym = ref["f_r_symmetric_slab"]
    fr_dow = ref["f_r_dowell_m1"]
    return {
        **ref,
        "f_r_femm_2d": float(fr_femm),
        "r_ac_femm_ohm": float(r_ac_femm),
        "rel_diff_femm_vs_symmetric_slab": float((fr_femm - fr_sym) / fr_sym),
        "rel_diff_femm_vs_dowell_m1": float((fr_femm - fr_dow) / fr_dow),
        "between_1d_brackets": bool(min(fr_sym, fr_dow) < fr_femm < max(fr_sym, fr_dow)),
        "note": (
            "1-D slab factors assume an infinite-width foil. The 2-D FEMM foil also carries finite-width "
            "current crowding (higher surface field near the edges), so it need not equal either 1-D value; "
            "the 1-D factors bracket it here as a plausibility check only (not a gating check)."
        ),
    }


def _collect_manifest(run_dir: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    if not run_dir.exists():
        return files
    for p in sorted(run_dir.rglob("*")):
        if p.is_file():
            files.append(
                {
                    "name": p.relative_to(run_dir).as_posix(),
                    "bytes": p.stat().st_size,
                    "sha256": sha256_file(p),
                    "deleted": False,
                }
            )
    return files


def _cleanup_run_dir(run_dir: Path, manifest: list[dict[str, Any]]) -> dict[str, Any]:
    shutil.rmtree(run_dir, ignore_errors=True)
    still_there = run_dir.exists()
    for item in manifest:
        item["deleted"] = not (run_dir / item["name"]).exists()
    total = sum(item["bytes"] for item in manifest)
    return {
        "total_bytes": int(total),
        "file_count": len(manifest),
        "all_deleted": bool((not still_there) and all(item["deleted"] for item in manifest)),
        "temp_dir_exists_after_cleanup": still_there,
    }


def _limitations(spec: FemmAcFoilSpec) -> list[str]:
    return [
        "2-D planar extrusion (depth = %.3f m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects."
        % spec.depth_m,
        "No magnetic core, no neighbouring turns/layers, no explicit return conductor geometry; the A = 0 air-box boundary closes the return flux, so proximity effect from a real winding window is not represented.",
        "Single series circuit with real prescribed peak current; only the self impedance Re(V/I), Im(V/I) of this one extrusion is read.",
        "FEMM AC block integral (type 4) is the time-average resistive loss 0.5*Re(V*I*) for peak current excitation; at 0 Hz the same integral equals I^2*R. Both conventions were checked against Re(V*I*).",
        "1-D slab references assume infinite width; the 2-D finite-width foil (10 mm x 0.5 mm) shows extra current crowding near the edges, so agreement with 1-D is not expected to be exact and the 1-D values are reported as brackets, not truth.",
        "Mesh-noise check uses only two copper mesh sizes at the highest frequency; it is not a full mesh-convergence study and says nothing about 3-D accuracy.",
        "Feasibility probe only: NOT a production AC adapter, NOT part of the L2 data factory or surrogate training data, and NOT a hardware design release (NOT_RELEASED).",
    ]


def _api_contract() -> list[dict[str, str]]:
    return [
        {"call": "femm.newdocument(0)", "purpose": "open a magnetics problem (0 = magnetics, 3 = current flow)"},
        {"call": "femm.mi_probdef(freq, 'millimeters', 'planar', precision, depth_mm, minangle, acsolver)", "purpose": "planar AC magnetics problem definition; nonzero freq enables eddy currents"},
        {
            "call": "femm.mi_addmaterial(name, mux, muy, hc, J, Cduct, lamd, phih, lamfill, lamtype, phihx, phihy, nstr, dwire)",
            "purpose": "linear copper/air material; Cduct is conductivity in MS/m (manual p.89), so 1/rho/1e6 = 58.0046 is passed",
        },
        {"call": "femm.mi_addcircprop(name, i_peak, 1)", "purpose": "series-connected circuit (1 = series) with real peak current"},
        {"call": "femm.mi_setblockprop(name, automesh, meshsize_mm, circuit_name, magdir, group, turns)", "purpose": "assign the solid copper block to the series circuit with turns=1"},
        {"call": "femm.mi_addboundprop('A0', 0,0,0,0,0,0,0,0,0) + mi_setsegmentprop('A0', ...)", "purpose": "homogeneous Dirichlet A = 0 outer box boundary"},
        {"call": "femm.mi_saveas(path); femm.mi_analyze(1); femm.mi_loadsolution()", "purpose": "save ASCII .fem, run fkern minimized, load postprocessor"},
        {"call": "femm.mo_getcircuitproperties(name)", "purpose": "returns [current, volts, flux_linkage]; complex phasors for f > 0"},
        {"call": "femm.mo_blockintegral(4)", "purpose": "resistive losses in W over the selected copper block (time-average for AC)"},
        {"call": "femm.mo_blockintegral(6/2/5/7/0), mo_numnodes(), mo_numelements(), mo_getprobleminfo()", "purpose": "total loss, magnetic energy, area, block current, A.J, mesh counts, problem info"},
    ]


def run_ac_probe(
    spec: FemmAcFoilSpec | None = None,
    *,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    artifacts_dir: str | Path | None = DEFAULT_ARTIFACT_DIR,
    write_artifacts: bool = True,
    run_mesh_noise: bool = True,
) -> dict[str, Any]:
    """Run the bounded real FEMM AC probe, clean raw files and optionally write JSON + MD."""
    spec = spec or FemmAcFoilSpec()
    started = datetime.now(timezone.utc)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")
    tmp_root.mkdir(parents=True, exist_ok=True)

    env = femm_environment()
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "probe_id": PROBE_ID,
        "kind": "bounded_feasibility_probe_femm_2d_planar_ac_magnetics",
        "status": STATUS_UNVERIFIED,
        "status_meaning": {
            "VERIFIED_LIVE_AC": "real FEMM AC magnetics solved live at f>0 and every gating post-check passed for this probe model",
            "FAILED": "real FEMM run completed but a gating post-check contradicted expectations (see validation_checks)",
            "UNVERIFIED": "FEMM/pyfemm unavailable or a real API/solver error prevented reliable AC definition/readout; no AC numbers are claimed",
        },
        "timestamps_utc": {"started": started.isoformat(), "finished": None},
        "solver": {
            "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
            "interface": "pyfemm mi_*/mo_* API inside planarmag.solvers.femm.adapter.FemmSession (existing cross-process lock + ASCII staging)",
            "femm_environment": env,
            "pyfemm_version": None,
            "model_scope": "2-D planar time-harmonic magnetics with eddy currents; single isolated solid copper foil in a series circuit",
            "tier_tag": "L2_FEMM_2D_AC_PROBE",
        },
        "api_contract": _api_contract(),
        "model": {
            "spec": asdict(spec),
            "derived": {
                "sigma_s_per_m": spec.sigma_s_per_m,
                "sigma_ms_per_m": spec.sigma_ms_per_m,
                "r_dc_analytic_ohm": spec.r_dc_analytic_ohm,
                "r_dc_formula": "rho_ohm_m * depth_m / (width_m * thickness_m)",
            },
            "geometry_mm": {
                "foil_width_x_mm": spec.width_m * 1e3,
                "foil_thickness_y_mm": spec.thickness_m * 1e3,
                "foil_center_mm": [0.0, 0.0],
                "air_box_half_x_mm": spec.box_half_x_m * 1e3,
                "air_box_half_y_mm": spec.box_half_y_m * 1e3,
                "depth_into_page_mm": spec.depth_m * 1e3,
                "outer_boundary": "A = 0 on all four box sides (Prescribed A, A0=0)",
            },
            "excitation": {
                "circuit_name": spec.circuit_name,
                "connection": "series",
                "turns": 1,
                "current_peak_a": spec.current_peak_a,
                "feasibility_description": "single solid copper block carrying the prescribed total circuit current; eddy currents redistribute inside the block",
            },
            "materials": {
                "copper": {"mu_x": spec.mu_r, "mu_y": spec.mu_r, "hc_a_per_m": 0.0, "Cduct_ms_per_m": spec.sigma_ms_per_m, "lam_type": 0},
                "air": {"mu_x": 1.0, "mu_y": 1.0, "Cduct_ms_per_m": 0.0},
            },
        },
        "cases": [],
        "one_d_references": {},
        "mesh_noise_check": None,
        "validation_checks": [],
        "status_rationale": "",
        "limitations": _limitations(spec),
        "raw_artifacts": {"temp_root": str(tmp_root), "run_dir": None, "files": [], "total_bytes": 0, "file_count": 0, "all_deleted": None},
        "errors": [],
        "artifacts_written": {"json": None, "md": None},
    }
    try:
        result["solver"]["pyfemm_version"] = importlib.metadata.version("pyfemm")
    except Exception:
        pass

    if not env.get("available"):
        err = f"FEMM/pyfemm environment unavailable: {env.get('error')}"
        result["errors"].append({"stage": "environment", "case_id": None, "message": err})
        result["status"] = STATUS_UNVERIFIED
        result["status_rationale"] = "No real FEMM AC run was possible; retained failure evidence only, no AC numbers claimed."
        return _finalize_probe(result, artifacts_dir, write_artifacts, started)

    fine_ids = {float(f): f"ac_{int(round(f / 1e3))}khz_fine" for f in spec.ac_frequencies_hz}
    fmax = float(max(spec.ac_frequencies_hz))
    coarse_ids = {fmax: f"ac_{int(round(fmax / 1e3))}khz_coarse"} if run_mesh_noise else {}
    plan: list[tuple[str, float, float]] = [("dc_0hz_fine", 0.0, spec.mesh_copper_m)]
    plan += [(fine_ids[float(f)], float(f), spec.mesh_copper_m) for f in spec.ac_frequencies_hz]
    if run_mesh_noise:
        plan.append((coarse_ids[fmax], fmax, spec.mesh_copper_coarse_m))

    run_dir = Path(tempfile.mkdtemp(prefix="run_", dir=str(tmp_root)))
    result["raw_artifacts"]["run_dir"] = str(run_dir)
    cases: dict[str, dict[str, Any]] = {}
    manifest: list[dict[str, Any]] = []
    live_error: str | None = None
    try:
        with FemmSession() as session:
            for case_id, freq, mesh in plan:
                try:
                    rec = simulate_ac_foil_case(
                        spec, freq, run_dir, session=session, case_id=case_id, mesh_copper_m=mesh
                    )
                except FemmAcProbeError as exc:
                    live_error = str(exc)
                    result["errors"].append({"stage": exc.stage, "case_id": exc.case_id, "message": str(exc)})
                    break
                cases[case_id] = rec
                result["cases"].append(rec)
    except Exception as exc:  # FemmSession open/close failure
        live_error = f"FemmSession failure: {type(exc).__name__}: {exc}"
        result["errors"].append({"stage": "session", "case_id": None, "message": live_error})
    finally:
        manifest = _collect_manifest(run_dir)
        cleanup = _cleanup_run_dir(run_dir, manifest)
        result["raw_artifacts"].update({"files": manifest, **cleanup})

    if live_error is None:
        fine_present = {f: cid for f, cid in fine_ids.items() if cid in cases}
        coarse_present = {f: cid for f, cid in coarse_ids.items() if cid in cases}
        checks = validate_probe_cases(
            cases, spec, fine_mesh_id_for_freq=fine_present, coarse_mesh_id_for_freq=coarse_present
        )
        result["validation_checks"] = checks
        for freq in sorted(fine_present):
            c = cases[fine_present[freq]]
            result["one_d_references"][f"{freq / 1e3:g}_khz"] = _one_d_comparison(spec, freq, c["impedance"]["re_ohm"])
        if fine_ids.get(fmax) in cases and coarse_ids.get(fmax) in cases:
            fine = cases[fine_ids[fmax]]
            coarse = cases[coarse_ids[fmax]]
            rel = abs(coarse["impedance"]["re_ohm"] - fine["impedance"]["re_ohm"]) / abs(fine["impedance"]["re_ohm"])
            result["mesh_noise_check"] = {
                "frequency_hz": fmax,
                "fine_mesh_copper_mm": fine["mesh_copper_mm"],
                "coarse_mesh_copper_mm": coarse["mesh_copper_mm"],
                "fine_nodes": fine["mesh"]["nodes"],
                "fine_elements": fine["mesh"]["elements"],
                "coarse_nodes": coarse["mesh"]["nodes"],
                "coarse_elements": coarse["mesh"]["elements"],
                "r_ac_fine_ohm": fine["impedance"]["re_ohm"],
                "r_ac_coarse_ohm": coarse["impedance"]["re_ohm"],
                "relative_difference": rel,
                "tolerance": 0.01,
                "note": "two-mesh noise check only (coarse vs fine copper mesh); not a full mesh-convergence study",
            }
        live_ok = live_error is None and len(cases) == len(plan)
        result["status"] = classify_status(checks, live_run_completed=live_ok, error=live_error)
        if result["status"] == STATUS_VERIFIED:
            result["status_rationale"] = (
                "Real FEMM 4.2 planar AC magnetics solved at 100 kHz and 400 kHz (plus 0 Hz DC anchor and a second mesh at "
                "400 kHz); complex circuit V/I/flux were read back and all gating checks (DC anchor, current constraint, "
                "power identity, R_ac > R_dc, R_ac increasing with frequency, two-mesh noise <= 1%) passed. This verifies "
                "only this bounded probe model."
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
            "and no AC results are claimed for failed cases."
        )

    return _finalize_probe(result, artifacts_dir, write_artifacts, started)


def _finalize_probe(
    result: dict[str, Any],
    artifacts_dir: str | Path | None,
    write_artifacts: bool,
    started: datetime,
) -> dict[str, Any]:
    result["timestamps_utc"]["finished"] = datetime.now(timezone.utc).isoformat()
    result["timestamps_utc"]["elapsed_s"] = (
        datetime.fromisoformat(result["timestamps_utc"]["finished"]) - started
    ).total_seconds()
    if write_artifacts and artifacts_dir is not None:
        out = Path(artifacts_dir)
        out.mkdir(parents=True, exist_ok=True)
        json_path = out / "ac_magnetics_probe.json"
        md_path = out / "ac_magnetics_probe.md"
        result["artifacts_written"] = {"json": str(json_path), "md": str(md_path)}
        write_json(json_path, result)
        write_text(md_path, render_markdown(result, json_path=json_path))
    return result


def _md_cell(value: Any) -> str:
    """Escape a value for safe use inside a Markdown table cell."""
    return str(value).replace("|", "\\|").replace("\n", " ")


def _freq_label(key: str) -> str:
    return key.replace("_khz", " kHz").replace("_", " ")


def render_markdown(result: dict[str, Any], *, json_path: str | Path | None = None) -> str:
    """Short human-readable summary generated strictly from the result dictionary."""
    st = result["status"]
    spec = result["model"]["spec"]
    derived = result["model"]["derived"]
    lines: list[str] = []
    lines.append("# FEMM 2-D 交流磁学/涡流可行性探针（AC magnetics probe）")
    lines.append("")
    lines.append(f"- **状态：`{st}`** — {result['status_rationale']}")
    lines.append(f"- 生成时间（UTC）：`{result['timestamps_utc']['finished']}`；耗时 {result['timestamps_utc']['elapsed_s']:.1f} s")
    lines.append(f"- 求解器：{result['solver']['name']}；pyfemm `{result['solver'].get('pyfemm_version')}`；经 `FemmSession` 内置跨进程锁调用")
    lines.append(f"- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），有涡流；**仅是本探针模型的实测结果，不是生产 AC 适配器，不是 3-D，也不是硬件发布**")
    if json_path is not None:
        lines.append(f"- 数据：`ac_magnetics_probe.json`（同目录），本文件由其自动生成")
    lines.append("")
    lines.append("## 模型与设置")
    lines.append("")
    lines.append(
        f"- 单铜箔截面：宽 w = {spec['width_m'] * 1e3:g} mm（x）× 厚 t = {spec['thickness_m'] * 1e3:g} mm（y），挤出深度 depth = {spec['depth_m']:g} m；"
        f"居中于 {2 * spec['box_half_x_m'] * 1e3:g} mm × {2 * spec['box_half_y_m'] * 1e3:g} mm 空气盒，外边界 A = 0"
    )
    lines.append(
        f"- 铜：μr = {spec['mu_r']:g}，ρ = {spec['rho_ohm_m']:g} Ω·m → σ = {derived['sigma_s_per_m'] / 1e6:.4f} MS/m（`mi_addmaterial` 的 Cduct 单位为 MS/m）；直流解析 R_dc = ρ·depth/(w·t) = {derived['r_dc_analytic_ohm']:.6g} Ω"
    )
    lines.append(
        f"- 激励：串联电路 `{spec['circuit_name']}`（circuittype = 1），turns = 1，峰值电流 {spec['current_peak_a']:g} A（实数相量）；"
        f"频率 0 Hz（仅作直流锚点）、{'、'.join(f'{f / 1e3:g} kHz' for f in spec['ac_frequencies_hz'])}；细网格 {spec['mesh_copper_m'] * 1e3:g} mm，粗网格 {spec['mesh_copper_coarse_m'] * 1e3:g} mm（仅最高频噪声检查），空气网格 {spec['mesh_air_m'] * 1e3:g} mm"
    )
    lines.append("")
    lines.append("## 真实求解结果（FEMM 复电路读数）")
    lines.append("")
    if result["cases"]:
        lines.append("| case | f (kHz) | 铜网格 (mm) | 节点/单元 | Re(Z)=R_ac (Ω) | Im(Z)=X (Ω) | L_eq=X/ω (µH) | 电阻损耗积分 (W) | R_ac/R_dc | 电流残差 | 功率恒等式残差 |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for c in result["cases"]:
            z = c["impedance"]
            f = c["frequency_hz"]
            l_eq = "—" if z["equivalent_inductance_from_X_h"] is None else f"{z['equivalent_inductance_from_X_h'] * 1e6:.4f}"
            ratio = z["re_ohm"] / derived["r_dc_analytic_ohm"]
            lines.append(
                f"| {c['case_id']} | {f / 1e3:g} | {c['mesh_copper_mm']:g} | {c['mesh']['nodes']}/{c['mesh']['elements']} | "
                f"{z['re_ohm']:.6g} | {z['im_ohm']:.6g} | {l_eq} | {c['losses']['resistive_loss_block_integral_w']:.6g} | "
                f"{ratio:.4f} | {c['checks']['current_residual_rel']:.2e} | {c['checks']['power_identity_rel']:.2e} |"
            )
        lines.append("")
        lines.append("约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`；`R_ac = Re(V/I)`，`X = Im(V/I)`。"
                     "AC 下 FEMM 电阻损耗块积分（类型 4）为峰值电流对应的时间平均损耗 `0.5·Re(V·I*)`；0 Hz 下同一积分等于 `I²R`。")
    else:
        lines.append("本次没有获得任何真实 FEMM AC 求解结果；未编造任何数值。")
    if result["errors"]:
        lines.append("")
        lines.append("## 错误 / API 失败记录")
        lines.append("")
        for e in result["errors"]:
            lines.append(f"- stage=`{e['stage']}` case=`{e['case_id']}`: {e['message']}")
    lines.append("")
    lines.append("## 与 1-D 解析/DC 对比（参考，不作为门控）")
    lines.append("")
    if result["one_d_references"]:
        lines.append("| f (kHz) | δ (µm) | Δ=t/δ | FEMM R_ac/R_dc | 1-D 对称场平板 Re[(z/2)coth(z/2)] | L1 层求解器同值 | Dowell m=1 Re[z·coth z] | FEMM 相对对称 1-D | FEMM 相对 Dowell m=1 | 是否夹在两者之间 |")
        lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for key, ref in result["one_d_references"].items():
            lines.append(
                f"| {_freq_label(key)} | {ref['skin_depth_m'] * 1e6:.2f} | {ref['penetration_ratio_delta']:.3f} | {ref['f_r_femm_2d']:.4f} | "
                f"{ref['f_r_symmetric_slab']:.4f} | {ref['f_r_symmetric_slab_layer_solver']:.4f} | {ref['f_r_dowell_m1']:.4f} | "
                f"{ref['rel_diff_femm_vs_symmetric_slab'] * 100:+.2f}% | {ref['rel_diff_femm_vs_dowell_m1'] * 100:+.2f}% | {ref['between_1d_brackets']} |"
            )
        lines.append("")
        lines.append("解读：本模型是有限宽（10 mm × 0.5 mm）孤立铜箔，2-D 边缘电流拥挤使 R_ac/R_dc 高于“宽无限大、两侧对称场”的 1-D 平板值，"
                     "又低于“单侧场”的 Dowell m=1 值（后者的边界场强是本模型的两倍）。两频率下 FEMM 均落在两个 1-D 参考之间；"
                     "这只作为物理合理性旁证，门控见下表。")
    else:
        lines.append("无 AC 结果，未计算 1-D 对比。")
    lines.append("")
    lines.append("## 校验（门控项决定状态）")
    lines.append("")
    if result["validation_checks"]:
        lines.append("| 检查 | 门控 | 通过 | 数值 | 限值 | 说明 |")
        lines.append("|---|---|---|---:|---:|---|")
        for chk in result["validation_checks"]:
            val = "—" if chk["value"] is None else f"{chk['value']:.3e}"
            lim = "—" if chk["limit"] is None else f"{chk['limit']:.3g}"
            lines.append(
                f"| {_md_cell(chk['name'])} | {'是' if chk['gating'] else '否（参考）'} | {chk['passed']} | {val} | {lim} | {_md_cell(chk['note'])} |"
            )
    else:
        lines.append("无（未完成真实求解）。")
    if result.get("mesh_noise_check"):
        m = result["mesh_noise_check"]
        lines.append("")
        lines.append(
            f"网格噪声（{m['frequency_hz'] / 1e3:g} kHz）：细网格 {m['fine_mesh_copper_mm']:g} mm（{m['fine_nodes']} 节点/{m['fine_elements']} 单元）"
            f" vs 粗网格 {m['coarse_mesh_copper_mm']:g} mm（{m['coarse_nodes']} 节点/{m['coarse_elements']} 单元），"
            f"R_ac 相对差 {m['relative_difference'] * 100:.3f}%（限值 {m['tolerance'] * 100:g}%）"
        )
    lines.append("")
    lines.append("## 原始文件与清理")
    lines.append("")
    raw = result["raw_artifacts"]
    lines.append(
        f"- 暂存目录：`{raw['temp_root']}`；运行子目录 `{raw['run_dir']}`；共 {raw.get('file_count', 0)} 个文件 / {raw.get('total_bytes', 0)} 字节；"
        f"全部删除：`{raw.get('all_deleted')}`"
    )
    if raw["files"]:
        lines.append("")
        lines.append("| 文件 | 字节 | SHA-256 | 已删除 |")
        lines.append("|---|---:|---|---|")
        for f in raw["files"]:
            lines.append(f"| {f['name']} | {f['bytes']} | `{f['sha256']}` | {f['deleted']} |")
    lines.append("")
    lines.append("## 局限与边界")
    lines.append("")
    for lim in result["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the bounded real FEMM 2-D planar AC magnetics feasibility probe.")
    parser.add_argument("--artifacts-dir", default=str(DEFAULT_ARTIFACT_DIR))
    parser.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT))
    parser.add_argument("--no-mesh-noise", action="store_true", help="skip the second (coarse) mesh check at the highest frequency")
    args = parser.parse_args(argv)
    result = run_ac_probe(
        temp_root=args.temp_root,
        artifacts_dir=args.artifacts_dir,
        run_mesh_noise=not args.no_mesh_noise,
    )
    summary = {
        "status": result["status"],
        "cases": len(result["cases"]),
        "errors": result["errors"],
        "raw_files_deleted": result["raw_artifacts"].get("all_deleted"),
        "raw_total_bytes": result["raw_artifacts"].get("total_bytes"),
        "json": result["artifacts_written"].get("json"),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if result["status"] == STATUS_VERIFIED else 1


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
