"""Real FEMM 4.2 current-flow adapter for 2-D DC via-array / copper-exit coupons.

Physics scope (important):
  * FEMM's current-flow solver (``csolv``) solves steady-state / quasi-static
    conduction ``div(sigma grad V) = 0``.  At 0 Hz this is a DC conduction model.
  * The coupon models one copper layer (planar 2-D) with the inlet edge as a
    prescribed total current electrode and every via-hole wall as an equipotential
    (0 V) electrode.  Each via is a separate conductor so FEMM reports its current.
  * Via-barrel resistance is added analytically from the same copper resistivity.
  * This captures 2-D sheet spreading and DC current sharing among parallel vias.
    It does NOT capture skin/proximity effect, eddy currents, 3-D barrel geometry,
    antipad capacitance, temperature rise, or magnetic core effects.  Those require
    separate AC/3-D solvers (e.g. Maxwell) and must not be inferred from this model.
"""

from __future__ import annotations

import importlib.metadata
import math
import os
import re
import shutil
import tempfile
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from planarmag.analytical.conductor import (
    copper_resistivity,
    via_barrel_area,
    via_dc_resistance,
)
from planarmag.core.constants import COPPER_RHO_20_OHM_M


@dataclass(frozen=True)
class FemmViaCoupon:
    coupon_id: str
    n_rows: int
    n_cols: int
    pitch_x_m: float
    pitch_y_m: float
    finished_diameter_m: float
    plating_thickness_m: float
    barrel_length_m: float
    inlet_length_m: float = 3.0e-3
    pad_width_m: float = 4.0e-3
    edge_margin_m: float = 1.2e-3
    copper_thickness_m: float = 35e-6
    pattern: str = "rect"  # "rect" | "staggered"
    total_current_a: float = 1.0
    rho_ohm_m: float = COPPER_RHO_20_OHM_M
    temp_c: float = 20.0
    mesh_size_m: float = 0.15e-3
    arc_max_deg: float = 12.0
    precision: float = 1e-9
    min_angle_deg: float = 25.0

    def __post_init__(self) -> None:
        if self.n_rows < 1 or self.n_cols < 1:
            raise ValueError("n_rows, n_cols must be >= 1")
        for name in (
            "pitch_x_m",
            "pitch_y_m",
            "finished_diameter_m",
            "plating_thickness_m",
            "barrel_length_m",
            "inlet_length_m",
            "pad_width_m",
            "edge_margin_m",
            "copper_thickness_m",
            "rho_ohm_m",
            "total_current_a",
            "mesh_size_m",
        ):
            v = getattr(self, name)
            if not (v > 0 and math.isfinite(v)):
                raise ValueError(f"{name} must be positive, got {v!r}")
        if self.pattern not in ("rect", "staggered"):
            raise ValueError("pattern must be 'rect' or 'staggered'")
        if self.finished_diameter_m >= self.pitch_x_m or self.finished_diameter_m >= self.pitch_y_m:
            raise ValueError("finished_diameter must be smaller than both pitches")
        if self.pitch_x_m - self.finished_diameter_m < 0.20e-3 or self.pitch_y_m - self.finished_diameter_m < 0.20e-3:
            raise ValueError("hole-to-hole copper web must be >= 0.20 mm in this coupon model (teaching rule)")
        if not math.isfinite(self.temp_c):
            raise ValueError("temp_c must be finite")
        copper_resistivity(self.temp_c, self.rho_ohm_m)  # validates temperature/material range
        span_y = (self.n_rows - 1) * self.pitch_y_m
        if span_y + self.finished_diameter_m + 0.2e-3 > self.pad_width_m:
            raise ValueError("via array plus hole diameter does not fit inside pad_width_m with 0.2 mm margin")
        if self.inlet_length_m <= self.finished_diameter_m / 2 + 0.2e-3:
            raise ValueError("inlet_length_m too short for a clean inlet region")
        if self.edge_margin_m <= self.finished_diameter_m / 2 + 0.1e-3:
            raise ValueError("edge_margin_m too small for a clean right edge")

    def positions_m(self) -> list[tuple[int, int, float, float]]:
        """Return (row, col, x, y) in metres."""
        span_y = (self.n_rows - 1) * self.pitch_y_m
        origin_y = 0.5 * (self.pad_width_m - span_y)
        out = []
        for r in range(self.n_rows):
            for c in range(self.n_cols):
                x = self.inlet_length_m + c * self.pitch_x_m + (0.5 * self.pitch_x_m if self.pattern == "staggered" and r % 2 == 1 else 0.0)
                y = origin_y + r * self.pitch_y_m
                out.append((r, c, x, y))
        return out

    def layout_mm(self) -> dict[str, Any]:
        pos = self.positions_m()
        max_x = max(x for _, _, x, _ in pos)
        length_x = max_x + self.edge_margin_m
        width_y = self.pad_width_m
        holes = [{"row": r, "col": c, "x_mm": x * 1e3, "y_mm": y * 1e3} for r, c, x, y in pos]
        # deterministic current-density probe points in the inlet region and between columns
        return {
            "length_x_mm": length_x * 1e3,
            "width_y_mm": width_y * 1e3,
            "depth_mm": self.copper_thickness_m * 1e3,
            "holes": holes,
            "bbox_m": {
                "x_min_m": 0.0,
                "x_max_m": length_x,
                "y_min_m": 0.0,
                "y_max_m": width_y,
            },
        }

    def effective_resistivity(self) -> float:
        """Copper resistivity at the coupon temperature (rho_ohm_m is the 20 degC base)."""
        return copper_resistivity(self.temp_c, self.rho_ohm_m)

    def analytical(self) -> dict[str, float]:
        pos = self.positions_m()
        n = len(pos)
        rho = self.effective_resistivity()
        area = via_barrel_area(self.finished_diameter_m, self.plating_thickness_m)
        r_via = via_dc_resistance(self.finished_diameter_m, self.plating_thickness_m, self.barrel_length_m, rho)
        r_sheet_ideal = rho * self.inlet_length_m / (self.pad_width_m * self.copper_thickness_m)
        r_barrel_ideal = r_via / n
        return {
            "n_vias": float(n),
            "via_barrel_area_m2": area,
            "single_via_r_dc_ohm": r_via,
            "r_sheet_ideal_ohm": r_sheet_ideal,
            "r_barrel_ideal_equal_share_ohm": r_barrel_ideal,
            "r_total_ideal_equal_share_ohm": r_sheet_ideal + r_barrel_ideal,
        }


def femm_environment() -> dict[str, Any]:
    info: dict[str, Any] = {"available": False}
    try:
        import femm  # type: ignore

        info.update(
            {
                "available": True,
                "python_module": getattr(femm, "__file__", None),
                "pyfemm_version": importlib.metadata.version("pyfemm"),
            }
        )
        import win32com.client  # noqa: F401
    except Exception as exc:  # pragma: no cover - environment probe
        info["error"] = repr(exc)
    return info


class FemmSession:
    """Keep one FEMM process alive across a batch and close it deterministically."""

    def __init__(self) -> None:
        self._femm = None

    def __enter__(self) -> "FemmSession":
        import femm  # type: ignore

        femm.openfemm()
        self._femm = femm
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._femm is not None:
            try:
                self._femm.closefemm()
            except Exception:
                pass
            self._femm = None

    @property
    def femm(self):
        if self._femm is None:
            raise RuntimeError("FemmSession is not open")
        return self._femm


def _mm(v_m: float) -> float:
    return v_m * 1e3


def _ascii_staging_dir() -> Path:
    """FEMM's native file writer cannot handle non-ASCII project paths reliably.

    Stage FEC/ANC files in an ASCII directory, then copy artifacts to the project
    with Python's Unicode-safe file API.
    """
    candidates = [os.environ.get("PMDOS_FEMM_WORKDIR"), tempfile.gettempdir(), r"D:\Temp\19863\opencode"]
    for base in candidates:
        if base and str(base).isascii() and Path(base).exists():
            return Path(tempfile.mkdtemp(prefix="pmdos_femm_", dir=base))
    raise RuntimeError("no ASCII writable staging directory found for FEMM; set PMDOS_FEMM_WORKDIR")


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name) or "coupon"


def solve_via_coupon(
    coupon: FemmViaCoupon,
    out_dir: str | Path,
    *,
    session: FemmSession | None = None,
    write_artifacts: bool = True,
) -> dict[str, Any]:
    """Build, solve and post-process one FEMM current-flow coupon.

    Returns a plain JSON-serializable dictionary with metrics, settings, geometry,
    per-via currents and artifact paths.  Raises RuntimeError with the real solver
    message on failure; it never fabricates a converged result.
    """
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

    layout = coupon.layout_mm()
    holes = [(h["row"], h["col"], h["x_mm"], h["y_mm"]) for h in layout["holes"]]
    Lx_mm, Wy_mm = layout["length_x_mm"], layout["width_y_mm"]
    depth_mm = coupon.copper_thickness_m * 1e3
    r_mm = coupon.finished_diameter_m * 0.5e3
    rho_eff = coupon.effective_resistivity()
    sigma = 1.0 / rho_eff

    own_session = session is None
    sess = session or FemmSession()
    if own_session:
        sess.__enter__()
    femm = sess.femm
    t0 = time.perf_counter()
    solved = False
    n_nodes = None
    n_elements = None
    try:
        femm.newdocument(3)  # 3 = current-flow problem
        femm.ci_probdef("millimeters", "planar", 0.0, coupon.precision, depth_mm, coupon.min_angle_deg)

        # Outer copper rectangle
        corners = [(0.0, 0.0), (Lx_mm, 0.0), (Lx_mm, Wy_mm), (0.0, Wy_mm)]
        for x, y in corners:
            femm.ci_addnode(x, y)
        for i in range(4):
            x1, y1 = corners[i]
            x2, y2 = corners[(i + 1) % 4]
            femm.ci_addsegment(x1, y1, x2, y2)

        # Via holes as circular electrode boundaries (two 180-deg arcs per hole)
        for _, _, cx, cy in holes:
            femm.ci_addnode(cx - r_mm, cy)
            femm.ci_addnode(cx + r_mm, cy)
            femm.ci_addarc(cx - r_mm, cy, cx + r_mm, cy, 180.0, coupon.arc_max_deg)
            femm.ci_addarc(cx + r_mm, cy, cx - r_mm, cy, 180.0, coupon.arc_max_deg)

        # Copper block label in a guaranteed copper-only inlet location
        label_x = 0.5 * coupon.inlet_length_m * 1e3
        label_y = 0.5 * Wy_mm
        femm.ci_addblocklabel(label_x, label_y)
        femm.ci_addmaterial("CopperPM", sigma, sigma, 1.0, 1.0, 0.0, 0.0)
        femm.ci_selectlabel(label_x, label_y)
        femm.ci_setblockprop("CopperPM", 0, coupon.mesh_size_m * 1e3, 0)
        femm.ci_clearselected()

        # Insulating fill inside each hole (needed by FEMM's region labelling)
        femm.ci_addmaterial("InsulatorPM", 1e-6, 1e-6, 1.0, 1.0, 0.0, 0.0)
        for _, _, cx, cy in holes:
            femm.ci_addblocklabel(cx, cy)
            femm.ci_selectlabel(cx, cy)
            femm.ci_setblockprop("InsulatorPM", 0, coupon.mesh_size_m * 1e3, 0)
            femm.ci_clearselected()

        # Conductor properties: inlet prescribed total current, each via fixed 0 V
        femm.ci_addconductorprop("IN", 0.0, coupon.total_current_a, 0)
        for k in range(len(holes)):
            femm.ci_addconductorprop(f"V{k + 1}", 0.0, 0.0, 1)

        # Inlet = left outer edge
        femm.ci_selectsegment(0.0, Wy_mm * 0.5)
        femm.ci_setsegmentprop("<None>", coupon.mesh_size_m * 1e3, 0, 0, 0, "IN")
        femm.ci_clearselected()

        # Via hole arcs -> conductor Vk; select top/bottom arc midpoints separately
        for k, (_, _, cx, cy) in enumerate(holes):
            for sel_y in (cy + r_mm * 0.999, cy - r_mm * 0.999):
                femm.ci_selectarcsegment(cx, sel_y)
                femm.ci_setarcsegmentprop(coupon.arc_max_deg, "<None>", 0, 0, f"V{k + 1}")
                femm.ci_clearselected()

        femm.ci_saveas(str(fec_path))
        femm.ci_analyze(1)
        solved = True
        femm.ci_loadsolution()
        problem_info = femm.co_getprobleminfo()
        try:
            n_nodes = int(femm.co_numnodes())
            n_elements = int(femm.co_numelements())
        except Exception:
            n_nodes = None
            n_elements = None
        femm.co_selectblock(label_x, label_y)
        p_sheet = float(femm.co_blockintegral(0))
        v_in, i_in_raw = femm.co_getconductorproperties("IN")
        via_currents = []
        for k in range(len(holes)):
            v_k, i_k = femm.co_getconductorproperties(f"V{k + 1}")
            via_currents.append(-float(i_k))  # current entering the via electrode

        elapsed = time.perf_counter() - t0
        try:
            femm.co_close()
        except Exception:
            pass
        try:
            femm.ci_close()
        except Exception:
            pass
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise
    finally:
        if own_session:
            sess.__exit__(None, None, None)

    if not solved:
        shutil.rmtree(work, ignore_errors=True)
        raise RuntimeError("FEMM current-flow solve did not complete")
    if write_artifacts:
        if fec_path.exists():
            shutil.copy2(fec_path, final_fec)
        if anc_path.exists():
            shutil.copy2(anc_path, final_anc)

    ana = coupon.analytical()
    i_in = float(i_in_raw)
    i_total = coupon.total_current_a
    n = len(holes)
    sum_via = float(sum(via_currents))
    current_residual = abs(i_in - i_total) / abs(i_total)
    kcl_residual = abs(i_in - sum_via) / abs(i_total)
    sum_i2 = float(sum(i * i for i in via_currents))
    sharing_factor = n * sum_i2 / (sum_via * sum_via) if sum_via else float("inf")
    mean_via = sum_via / n
    r_sheet_eff = p_sheet / (i_in * i_in)
    r_barrel_actual = ana["single_via_r_dc_ohm"] * sum_i2
    r_total_eff_ideal_areas = (p_sheet + r_barrel_actual) / (i_in * i_in)
    # Effective total resistance of the barrel only, referred to total current
    r_barrel_eff = ana["single_via_r_dc_ohm"] * sharing_factor / n
    r_total_eff = r_sheet_eff + r_barrel_eff
    r_total_ideal = ana["r_total_ideal_equal_share_ohm"]
    converged = (current_residual < 1e-5) and (kcl_residual < 1e-5) and (p_sheet >= 0) and (n_nodes is not None)
    # NOTE: 'converged' here means the linear solve completed with balanced currents
    # and retrievable mesh metadata; numerical mesh convergence is checked separately
    # by run_mesh_convergence().
    max_j = None  # point level sampling intentionally left to dedicated field post-processing
    metrics: dict[str, float] = {
        "p_sheet_w": p_sheet,
        "i_total_a": i_total,
        "i_in_a": i_in,
        "i_in_residual_rel": current_residual,
        "kcl_via_residual_rel": kcl_residual,
        "sum_via_current_a": sum_via,
        "via_current_mean_a": mean_via,
        "via_current_min_a": min(via_currents),
        "via_current_max_a": max(via_currents),
        "via_current_std_a": (sum((x - mean_via) ** 2 for x in via_currents) / n) ** 0.5,
        "via_current_max_over_mean": max(via_currents) / mean_via if mean_via else float("inf"),
        "via_current_min_over_mean": min(via_currents) / mean_via if mean_via else float("inf"),
        "sharing_factor": sharing_factor,
        "r_sheet_eff_ohm": r_sheet_eff,
        "r_sheet_ideal_ohm": ana["r_sheet_ideal_ohm"],
        "geometry_factor_sheet": r_sheet_eff / ana["r_sheet_ideal_ohm"],
        "r_barrel_eff_ohm": r_barrel_eff,
        "r_barrel_ideal_ohm": ana["r_barrel_ideal_equal_share_ohm"],
        "r_total_eff_ohm": r_total_eff,
        "r_total_ideal_ohm": r_total_ideal,
        "geometry_factor_total": r_total_eff / r_total_ideal,
        "single_via_r_dc_ohm": ana["single_via_r_dc_ohm"],
        "via_barrel_area_m2": ana["via_barrel_area_m2"],
        "via_current_density_max_a_per_m2": max(via_currents) / ana["via_barrel_area_m2"],
        "via_current_density_mean_a_per_m2": mean_via / ana["via_barrel_area_m2"],
        "elapsed_s": elapsed,
    }
    if max_j is not None:
        metrics["max_j_a_per_m2"] = max_j

    result: dict[str, Any] = {
        "status": "PASSED" if converged else "FAILED",
        "converged": converged,
        "solver": "FEMM current-flow (csolv) 2-D planar",
        "solver_version": "FEMM 4.2 22Oct2023 / pyfemm 0.1.4",
        "physics": "DC conduction (f=0 Hz); 2-D sheet spreading + DC via current sharing; barrel R added analytically",
        "tier": "L2_FEMM_2D",
        "coupon": asdict(coupon),
        "geometry": layout,
        "settings": {
            "frequency_hz": 0.0,
            "depth_mm": depth_mm,
            "precision": coupon.precision,
            "min_angle_deg": coupon.min_angle_deg,
            "mesh_size_mm": coupon.mesh_size_m * 1e3,
            "arc_max_deg": coupon.arc_max_deg,
            "conductivity_s_per_m": sigma,
            "rho_effective_ohm_m": rho_eff,
            "temp_c": coupon.temp_c,
            "inlet_conductor": "IN prescribed total current",
            "via_conductor": "V1..VN fixed 0 V grouped per hole",
            "outer_other_edges": "natural zero-normal-current",
            "block_integral_type": 0,
            "plane": "2D planar",
        },
        "problem_info": list(problem_info),
        "mesh": {
            "reported_nodes": n_nodes,
            "reported_elements": n_elements,
            "mesh_size_m": coupon.mesh_size_m,
            "mesh_size_mm": coupon.mesh_size_m * 1e3,
            "arc_max_deg": coupon.arc_max_deg,
            "note": "node/element counts read from FEMM co_numnodes/co_numelements; mesh-size convergence checked by run_mesh_convergence()",
        },
        "analytical": ana,
        "metrics": metrics,
        "via_currents_a": via_currents,
        "holes": holes,
        "artifacts": {
            "femm_input": str(final_fec) if write_artifacts and final_fec.exists() else None,
            "femm_solution": str(final_anc) if write_artifacts and final_anc.exists() else None,
        },
        "limitations": [
            "DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss.",
            "2-D planar sheet: no 3-D via barrel geometry, pad/antipad capacitance or temperature rise.",
            "Ideal fixed 0 V via electrodes; external interconnect impedance is not included.",
            "Geometry not manufacturing-released; FEMM/DRC passing does not imply insulation or thermal qualification.",
        ],
    }
    if write_artifacts:
        from planarmag.core.io import sha256_file, write_json

        art = result["artifacts"]
        for key in ("femm_input", "femm_solution"):
            if art.get(key) and Path(art[key]).exists():
                art[key + "_sha256"] = sha256_file(art[key])
        write_json(out / f"{name}.json", result)
    shutil.rmtree(work, ignore_errors=True)
    return result


def run_mesh_convergence(
    coupon: FemmViaCoupon,
    out_dir: str | Path,
    *,
    mesh_sizes_m: tuple[float, ...] = (0.30e-3, 0.20e-3, 0.14e-3),
    rel_tol: float = 0.02,
    write_artifacts: bool = True,
) -> dict[str, Any]:
    """Solve one coupon at several mesh sizes and quantify mesh sensitivity.

    Returns relative differences of sheet-loss/geometry metrics against the finest
    level.  ``mesh_converged`` requires all solves PASSED and the absolute change of
    ``geometry_factor_total`` between the two finest levels <= ``rel_tol``.  This is
    the actual mesh-convergence evidence; the per-solve KCL residual alone only
    proves current conservation.
    """
    if len(mesh_sizes_m) < 2:
        raise ValueError("at least two mesh levels are required")
    for m in mesh_sizes_m:
        if not (isinstance(m, (int, float)) and m > 0 and math.isfinite(m)):
            raise ValueError(f"invalid mesh size {m!r}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    levels: list[dict[str, Any]] = []
    with FemmSession() as session:
        for m in sorted(mesh_sizes_m, reverse=True):  # coarse -> fine
            tag = f"mesh{int(round(m * 1e6))}um"
            c = replace(coupon, coupon_id=f"{coupon.coupon_id}-{tag}", mesh_size_m=float(m))
            res = solve_via_coupon(c, out / tag, session=session, write_artifacts=write_artifacts)
            levels.append(
                {
                    "mesh_size_m": float(m),
                    "mesh_size_mm": float(m) * 1e3,
                    "tag": tag,
                    "status": res["status"],
                    "converged": res["converged"],
                    "mesh_nodes": res["mesh"].get("reported_nodes"),
                    "mesh_elements": res["mesh"].get("reported_elements"),
                    "kcl_via_residual_rel": res["metrics"]["kcl_via_residual_rel"],
                    "p_sheet_w": res["metrics"]["p_sheet_w"],
                    "r_sheet_eff_ohm": res["metrics"]["r_sheet_eff_ohm"],
                    "geometry_factor_sheet": res["metrics"]["geometry_factor_sheet"],
                    "sharing_factor": res["metrics"]["sharing_factor"],
                    "geometry_factor_total": res["metrics"]["geometry_factor_total"],
                    "elapsed_s": res["metrics"]["elapsed_s"],
                    "artifact_dir": str(out / tag),
                }
            )
    finest = levels[-1]
    prev = levels[-2]
    rel = {}
    for key in ("p_sheet_w", "r_sheet_eff_ohm", "geometry_factor_sheet", "sharing_factor", "geometry_factor_total"):
        a, b = prev[key], finest[key]
        rel[key] = abs(b - a) / abs(b) if b != 0 else float("inf")
    all_passed = all(lv["status"] == "PASSED" and lv["converged"] for lv in levels)
    key_change = rel["geometry_factor_total"]
    mesh_converged = bool(all_passed and key_change <= rel_tol)
    summary = {
        "coupon_id": coupon.coupon_id,
        "status": "PASSED" if mesh_converged else "REVIEW_REQUIRED",
        "mesh_converged": mesh_converged,
        "relative_change_two_finest": rel,
        "tolerance": rel_tol,
        "criterion": "all levels PASSED and |K_geom(finest)-K_geom(second_finest)|/K_geom(finest) <= rel_tol",
        "levels": levels,
        "physics_scope": "FEMM 2-D DC current-flow only; mesh convergence does not validate AC/3-D physics",
    }
    if write_artifacts:
        from planarmag.core.io import write_json

        write_json(out / "mesh_convergence_summary.json", summary)
    return summary
