#!/usr/bin/env python
"""Mesh sensitivity of the N=20 coupled via-barrel-resistance FEMM model.

Runs the BENCHMARK-001 best fixed-0 V layout ``layout20-r5c4-rect-p1.0``
(5x4 rect, 1.0 mm pitch, pad_width 6.5 mm, d=0.30 mm, 25 um plating,
1.6 mm barrel, 35 um Cu, 20 degC, 1 A total) through the coupled multi-port
conductance-matrix + series barrel-resistance model at two discretisations:

* coarse: mesh_size_m = 0.15 mm, arc_max_deg = 12 deg (matches n20_coupled_probe.json)
* fine:   mesh_size_m = 0.10 mm, arc_max_deg = 6 deg

Per level the script calls ``coupled.py`` directly (no solver code is
re-implemented here):

* ``extract_port_conductance_matrix`` - N+1 = 21 FEMM voltage-excitation solves
  (port 0 = inlet, ports 1..20 = via electrodes) reusing one shared mesh;
* ``solve_coupled_network`` + ``coupon_resistance_metrics`` - exact linear
  network solve with R_b per via and K_geom / sharing metrics;
* ``solve_femm_with_via_potentials`` - 1 extra direct FEMM recheck solve with
  the inlet at 1 A and each via electrode held at the coupled potential.

All FEMM calls run inside ONE ``adapter.FemmSession`` (built-in cross-process
lock ``D:\\Temp\\19863\\opencode\\femm.lock``; the lock is never acquired
manually here).

Raw ``.fec/.anc/.json`` outputs are written under
``D:\\Temp\\19863\\opencode\\femm_coupled_mesh_tmp\\run_<UTC>_p<pid>\\``,
hashed (SHA-256) and size-recorded after each level, and deleted before the
script exits; the compact summary JSON keeps the cleanup manifest.  The output
JSON is checkpointed after each level (status ``PARTIAL``) so a timeout/kill
keeps the completed coarse level; a failure of the fine level is recorded in
the ``levels`` entry and forces ``coupled_mesh_sensitive_pass`` to false.  The
existing ``n20_coupled_probe.json`` is only read (SHA-256 before and after) and
never modified.

Criterion (``coupled_mesh_sensitive_pass``): both levels VERIFIED (extraction
quality, network KCL / energy / power-identity / barrel-law / non-negativity
checks and the direct FEMM recheck all pass), refinement is effective (FEMM
nodes and elements strictly increase, fine/coarse growth >= 1.25, at least one
of mesh size / arc angle decreases), and
``|fine - coarse| / |coarse| <= 2 %`` for each pass metric
(``sharing_factor``, ``K_geom_total``, ``K_geom_sheet``, ``R_total_eff_ohm``,
``I_max_over_I_mean``).  Secondary metrics (``I_min_over_I_mean``,
``R_sheet_eff_ohm``, ``R_barrel_eff_ohm``, ``p_sheet_w``, ``p_barrel_w``,
``p_total_w``) are recorded and checked against the same 2 % tolerance
separately.

Scope: DC 0 Hz, 2-D planar, single copper layer, isothermal, lumped constant
per-via barrel resistor; L2_FEMM_2D research evidence only; NOT_RELEASED; no
AC / 3-D / thermal claim.  Coupled-model K_geom/S must not be mixed with the
fixed-0 V surrogate target.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
import time
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, write_json  # noqa: E402
from planarmag.solvers.femm.adapter import (  # noqa: E402
    FEMM_LOCK_PATH,
    FemmSession,
    FemmViaCoupon,
    femm_environment,
)
from planarmag.solvers.femm.coupled import (  # noqa: E402
    build_n20_probe_coupon,
    coupon_resistance_metrics,
    extract_port_conductance_matrix,
    solve_coupled_network,
    solve_femm_with_via_potentials,
)

SCHEMA = "femm_n20_coupled_mesh_sensitivity_v1"
COUPON_ID = "layout20-r5c4-rect-p1.0"
PROBE_DIR = ROOT / "artifacts" / "data_factory" / "femm_coupled_probe"
DEFAULT_OUT = PROBE_DIR / "n20_mesh_sensitivity.json"
SOURCE_PROBE = PROBE_DIR / "n20_coupled_probe.json"
DEFAULT_TMP_DIR = Path(r"D:\Temp\19863\opencode\femm_coupled_mesh_tmp")
# (mesh_size_m, arc_max_deg) coarse -> fine
DEFAULT_LEVELS: tuple[tuple[float, float], ...] = ((0.15e-3, 12.0), (0.10e-3, 6.0))
DEFAULT_TOLERANCE = 0.02
DIRECT_TOL_REL = 1e-2  # same threshold as run_n20_layout_probe
MIN_REFINEMENT_GROWTH = 1.25
EXPECTED_ARTIFACT_FILES_PER_LEVEL = 5  # extraction .fec/.anc + direct .fec/.anc/.json
CONSISTENCY_TOL_REL = 1e-3

PASS_METRICS: tuple[str, ...] = (
    "sharing_factor",
    "K_geom_total",
    "K_geom_sheet",
    "R_total_eff_ohm",
    "I_max_over_I_mean",
)
SECONDARY_METRICS: tuple[str, ...] = (
    "I_min_over_I_mean",
    "R_sheet_eff_ohm",
    "R_barrel_eff_ohm",
    "p_sheet_w",
    "p_barrel_w",
    "p_total_w",
)
# coarse-level key -> n20_coupled_probe.json comparison.coupled key
_PROBE_KEY_MAP = {
    "sharing_factor": "sharing_factor",
    "K_geom_total": "geometry_factor_total",
    "K_geom_sheet": "geometry_factor_sheet",
    "R_total_eff_ohm": "r_total_eff_ohm",
    "I_max_over_I_mean": "via_current_max_over_mean",
}
_LABELS = ("coarse", "fine")

CRITERION_TEXT = (
    "Both requested levels VERIFIED (extraction quality, coupled-network KCL/energy/power-identity/"
    "barrel-law/non-negativity checks, direct FEMM recheck status PASSED with agreement < 1e-2); "
    "refinement effective (FEMM nodes and elements strictly increase, fine/coarse growth >= 1.25, "
    "and at least one of mesh_size_m / arc_max_deg decreases); and |fine - coarse| / |coarse| <= 2 % "
    "for every pass metric (sharing_factor, K_geom_total, K_geom_sheet, R_total_eff_ohm, "
    "I_max_over_I_mean). Secondary metrics are checked separately against the same 2 % tolerance."
)


# ---------------------------------------------------------------------------
# Pure helpers (unit-testable without FEMM)
# ---------------------------------------------------------------------------


def level_tag(mesh_size_m: float, arc_max_deg: float) -> str:
    """Deterministic level tag, e.g. (0.15e-3, 12.0) -> ``mesh150um-arc12deg``."""
    mesh_um = int(round(float(mesh_size_m) * 1e6))
    arc = f"{float(arc_max_deg):.4f}".rstrip("0").rstrip(".").replace(".", "p") or "0"
    return f"mesh{mesh_um}um-arc{arc}deg"


def normalise_levels(
    levels: Sequence[tuple[float, float]],
) -> list[tuple[str, float, float]]:
    """Validate the coarse->fine two-level schedule: [(label, mesh_m, arc_deg), ...]."""
    if len(levels) != 2:
        raise ValueError(f"exactly two mesh levels (coarse, fine) are required, got {len(levels)}")
    out: list[tuple[str, float, float]] = []
    tags: set[str] = set()
    for label, (mesh_size_m, arc_max_deg) in zip(_LABELS, levels):
        m = float(mesh_size_m)
        a = float(arc_max_deg)
        if not (math.isfinite(m) and m > 0.0):
            raise ValueError(f"invalid mesh size {mesh_size_m!r}")
        if not (math.isfinite(a) and 0.0 < a <= 180.0):
            raise ValueError(f"invalid arc_max_deg {arc_max_deg!r}")
        tag = level_tag(m, a)
        if tag in tags:
            raise ValueError(f"duplicate mesh level tag {tag!r}")
        tags.add(tag)
        out.append((label, m, a))
    c_m, c_a = out[0][1], out[0][2]
    f_m, f_a = out[1][1], out[1][2]
    if f_m > c_m or f_a > c_a or (f_m == c_m and f_a == c_a):
        raise ValueError(
            "second level must refine at least one control (mesh_size_m or arc_max_deg) "
            f"without coarsening the other; got coarse=({c_m}, {c_a}) fine=({f_m}, {f_a})"
        )
    return out


def compute_relative_changes(
    coarse: Mapping[str, Any],
    fine: Mapping[str, Any],
    keys: Sequence[str],
) -> dict[str, dict[str, float]]:
    """Signed relative changes ``(fine - coarse) / coarse`` for the requested metric keys."""
    out: dict[str, dict[str, float]] = {}
    for key in keys:
        a = float(coarse[key])
        b = float(fine[key])
        if not (math.isfinite(a) and math.isfinite(b)):
            raise ValueError(f"non-finite metric {key!r}: coarse={a!r} fine={b!r}")
        abs_change = b - a
        rel = abs_change / a if a != 0.0 else (0.0 if abs_change == 0.0 else float("inf"))
        out[key] = {
            "coarse": a,
            "fine": b,
            "abs_change": abs_change,
            "relative_change": rel,
            "abs_relative_change": abs(rel),
        }
    return out


def evaluate_mesh_sensitivity(
    levels: Sequence[Mapping[str, Any]],
    *,
    tolerance: float = DEFAULT_TOLERANCE,
    pass_metrics: Sequence[str] = PASS_METRICS,
    secondary_metrics: Sequence[str] = SECONDARY_METRICS,
    min_refinement_growth: float = MIN_REFINEMENT_GROWTH,
) -> dict[str, Any]:
    """Pure mesh-sensitivity evaluation for two levels (coarse = levels[0], fine = levels[1]).

    Handles failed/missing levels without raising: ``coupled_mesh_sensitive_pass``
    is then false and ``mesh_refinement.effective`` is false.
    """
    tol = float(tolerance)
    if not (math.isfinite(tol) and tol > 0.0):
        raise ValueError(f"invalid tolerance {tolerance!r}")
    growth_req = float(min_refinement_growth)
    pass_list = list(pass_metrics)
    sec_list = [k for k in secondary_metrics if k not in pass_list]
    n_levels = len(levels)
    all_verified = bool(
        n_levels == 2
        and all(lv.get("status") == "VERIFIED" and lv.get("verified") is True for lv in levels)
    )

    refinement: dict[str, Any] = {
        "nodes_coarse_to_fine": [lv.get("mesh_nodes") for lv in levels],
        "elements_coarse_to_fine": [lv.get("mesh_elements") for lv in levels],
        "mesh_sizes_m_coarse_to_fine": [lv.get("mesh_size_m") for lv in levels],
        "arc_max_degs_coarse_to_fine": [lv.get("arc_max_deg") for lv in levels],
        "nodes_strictly_increasing": False,
        "elements_strictly_increasing": False,
        "node_growth_fine_over_coarse": None,
        "element_growth_fine_over_coarse": None,
        "mesh_size_decreased": False,
        "arc_max_deg_decreased": False,
        "controls_changed": False,
        "min_growth_required": growth_req,
        "effective": False,
    }
    rel: dict[str, dict[str, Any]] = {}
    pass_ok: dict[str, bool] = {}
    sec_ok: dict[str, bool] = {}

    if all_verified:
        coarse, fine = levels[0], levels[1]
        nodes = [coarse["mesh_nodes"], fine["mesh_nodes"]]
        elems = [coarse["mesh_elements"], fine["mesh_elements"]]
        meshes = [float(coarse["mesh_size_m"]), float(fine["mesh_size_m"])]
        arcs = [float(coarse["arc_max_deg"]), float(fine["arc_max_deg"])]
        counts_are_int = all(isinstance(v, int) and not isinstance(v, bool) for v in nodes + elems)
        nodes_inc = bool(counts_are_int and nodes[0] > 0 and nodes[1] > nodes[0])
        elems_inc = bool(counts_are_int and elems[0] > 0 and elems[1] > elems[0])
        node_growth = nodes[1] / nodes[0] if nodes_inc else None
        elem_growth = elems[1] / elems[0] if elems_inc else None
        mesh_dec = bool(meshes[1] < meshes[0])
        arc_dec = bool(arcs[1] < arcs[0])
        controls_changed = bool(mesh_dec or arc_dec)
        effective = bool(
            nodes_inc
            and elems_inc
            and controls_changed
            and node_growth is not None
            and elem_growth is not None
            and node_growth >= growth_req
            and elem_growth >= growth_req
        )
        refinement.update(
            {
                "nodes_strictly_increasing": nodes_inc,
                "elements_strictly_increasing": elems_inc,
                "node_growth_fine_over_coarse": float(node_growth) if node_growth is not None else None,
                "element_growth_fine_over_coarse": float(elem_growth) if elem_growth is not None else None,
                "mesh_size_decreased": mesh_dec,
                "arc_max_deg_decreased": arc_dec,
                "controls_changed": controls_changed,
                "effective": effective,
            }
        )
        rel = compute_relative_changes(coarse, fine, pass_list + sec_list)
        for key in pass_list:
            ok = bool(rel[key]["abs_relative_change"] <= tol)
            rel[key]["within_tolerance"] = ok
            pass_ok[key] = ok
        for key in sec_list:
            ok = bool(rel[key]["abs_relative_change"] <= tol)
            rel[key]["within_tolerance"] = ok
            sec_ok[key] = ok

    refinement_ok = bool(refinement["effective"])
    pass_flag = bool(
        all_verified
        and refinement_ok
        and len(pass_ok) == len(pass_list)
        and all(pass_ok.values())
    )
    all_recorded_ok = bool(
        pass_flag and len(sec_ok) == len(sec_list) and all(sec_ok.values())
    )
    return {
        "tolerance": tol,
        "pass_metrics": pass_list,
        "secondary_metrics": sec_list,
        "all_levels_verified": all_verified,
        "refinement": refinement,
        "relative_change": rel,
        "pass_metrics_within_tolerance": pass_ok,
        "secondary_metrics_within_tolerance": sec_ok,
        "all_recorded_metrics_within_tolerance": all_recorded_ok,
        "coupled_mesh_sensitive_pass": pass_flag,
    }


# ---------------------------------------------------------------------------
# Raw artifact hashing / cleanup
# ---------------------------------------------------------------------------


def collect_artifact_manifest(
    level_raw_dir: Path,
    tmp_root: Path,
    *,
    level_label: str,
) -> list[dict[str, Any]]:
    """SHA-256 + size manifest for every file written under one level's raw dir."""
    entries: list[dict[str, Any]] = []
    if not level_raw_dir.exists():
        return entries
    for p in sorted(level_raw_dir.rglob("*")):
        if not p.is_file():
            continue
        try:
            rel = p.relative_to(tmp_root).as_posix()
        except ValueError:
            rel = p.name
        entries.append(
            {
                "level": level_label,
                "category": p.parent.name,
                "relative_path": rel,
                "bytes": int(p.stat().st_size),
                "sha256": sha256_file(p),
            }
        )
    return entries


def cleanup_raw_artifacts(
    tmp_root: Path,
    run_dir: Path,
    artifact_files: Sequence[Mapping[str, Any]],
    levels: Sequence[Mapping[str, Any]],
    *,
    preexisting_entries: Sequence[str] = (),
) -> dict[str, Any]:
    """Delete this run's raw dir (and the empty tmp root), then build the cleanup manifest."""
    errors: list[str] = []
    if run_dir.exists():
        try:
            shutil.rmtree(run_dir)
        except Exception as exc:  # pragma: no cover - filesystem failure path
            errors.append(f"rmtree {run_dir}: {exc!r}")
    leftovers: list[str] = []
    if tmp_root.exists():
        leftovers = sorted(p.relative_to(tmp_root).as_posix() for p in tmp_root.rglob("*"))
    tmp_root_removed = False
    if tmp_root.exists() and not any(tmp_root.iterdir()):
        try:
            tmp_root.rmdir()
            tmp_root_removed = True
        except Exception as exc:  # pragma: no cover - filesystem failure path
            errors.append(f"rmdir {tmp_root}: {exc!r}")

    files = [dict(e) for e in artifact_files]
    verified_levels = sum(1 for lv in levels if lv.get("verified") is True)
    expected_min = EXPECTED_ARTIFACT_FILES_PER_LEVEL * verified_levels
    file_count = len(files)
    total_bytes = sum(int(e.get("bytes", 0)) for e in files)
    hashes_valid = all(
        isinstance(e.get("sha256"), str)
        and len(e["sha256"]) == 64
        and all(c in "0123456789abcdef" for c in e["sha256"])
        and int(e.get("bytes", 0)) > 0
        for e in files
    )
    completeness_ok = bool(file_count >= expected_min)
    completed = bool(
        not errors
        and not leftovers
        and not run_dir.exists()
        and hashes_valid
        and completeness_ok
    )
    return {
        "tmp_dir": str(tmp_root),
        "run_dir": str(run_dir),
        "preexisting_tmp_dir_entries": list(preexisting_entries),
        "files": files,
        "file_count": file_count,
        "total_bytes": total_bytes,
        "verified_levels": verified_levels,
        "expected_min_files_for_verified_levels": expected_min,
        "artifact_completeness_ok": completeness_ok,
        "all_hashes_valid": hashes_valid,
        "removed": bool(not run_dir.exists()),
        "tmp_dir_removed": tmp_root_removed,
        "leftover_paths": leftovers,
        "errors": errors,
        "completed": completed,
        "note": (
            "Raw FEMM .fec/.anc/.json artifacts were hashed (SHA-256) and size-recorded, then deleted; "
            "only hashes/sizes are kept in this JSON."
        ),
    }


# ---------------------------------------------------------------------------
# Real FEMM level runner (reuses coupled.py functions only)
# ---------------------------------------------------------------------------


def _failed_level_entry(
    label: str,
    mesh_size_m: float,
    arc_max_deg: float,
    error: str,
    failed_checks: Sequence[str],
) -> dict[str, Any]:
    tag = level_tag(mesh_size_m, arc_max_deg)
    return {
        "label": label,
        "tag": tag,
        "level_coupon_id": f"{COUPON_ID}-{tag}",
        "status": "FAILED",
        "verified": False,
        "error": str(error),
        "failed_checks": list(failed_checks),
        "mesh_size_m": float(mesh_size_m),
        "mesh_size_mm": float(mesh_size_m) * 1e3,
        "arc_max_deg": float(arc_max_deg),
        "mesh_nodes": None,
        "mesh_elements": None,
        "raw_artifacts": [],
        "raw_artifact_bytes": 0,
    }


def _network_checks_summary(net: Mapping[str, Any]) -> dict[str, Any]:
    c = net["checks"]
    keys = (
        "kcl_residual_rel",
        "inlet_kcl_residual_rel",
        "via_kcl_residual_rel",
        "sum_current_residual_rel",
        "energy_balance_residual_rel",
        "sheet_power_identity_residual_rel",
        "barrel_law_residual_rel",
        "linear_solve_residual_rel",
        "condition_number_B",
        "reciprocity_before_symmetrization_rel",
        "row_sum_residual_rel",
        "net_port_current_rel",
        "kcl_ok",
        "energy_ok",
        "power_identity_ok",
        "barrel_law_ok",
        "non_negativity_ok",
        "kcl_tolerance_rel",
        "energy_tolerance_rel",
        "non_negativity_tolerance_i_a",
        "non_negativity_tolerance_p_w",
    )
    out: dict[str, Any] = {k: c[k] for k in keys if k in c}
    out["status"] = net["status"]
    out["converged"] = bool(net["converged"])
    return out


def run_mesh_level(
    base_coupon: FemmViaCoupon,
    *,
    label: str,
    mesh_size_m: float,
    arc_max_deg: float,
    session: FemmSession,
    level_raw_dir: Path,
) -> dict[str, Any]:
    """Run one mesh level: 21-solve extraction + coupled network + 1 direct FEMM recheck."""
    tag = level_tag(mesh_size_m, arc_max_deg)
    coupon = replace(
        base_coupon,
        coupon_id=f"{base_coupon.coupon_id}-{tag}",
        mesh_size_m=float(mesh_size_m),
        arc_max_deg=float(arc_max_deg),
    )
    r_b = float(coupon.analytical()["single_via_r_dc_ohm"])
    i_total = float(coupon.total_current_a)
    t_level = time.perf_counter()

    t0 = time.perf_counter()
    extraction = extract_port_conductance_matrix(
        coupon,
        session=session,
        artifact_dir=level_raw_dir / "extraction",
    )
    extraction_s = time.perf_counter() - t0

    coupled_net = solve_coupled_network(extraction["conductance_s"], r_b, i_total)
    metrics = coupon_resistance_metrics(
        coupon,
        coupled_net["via_currents_a"],
        coupled_net["p_sheet_w"],
        p_barrel_w=coupled_net["p_barrel_w"],
    )

    direct_coupon = replace(coupon, coupon_id=f"{coupon.coupon_id}-coupled-direct")
    t0 = time.perf_counter()
    direct = solve_femm_with_via_potentials(
        direct_coupon,
        coupled_net["via_electrode_potentials_v"],
        level_raw_dir / "coupled_direct",
        session=session,
        write_artifacts=True,
    )
    direct_s = time.perf_counter() - t0
    level_total_s = time.perf_counter() - t_level

    i_direct = [float(x) for x in direct["via_currents_a"]]
    i_coupled = [float(x) for x in coupled_net["via_currents_a"]]
    max_abs_diff = max(abs(a - b) for a, b in zip(i_direct, i_coupled))
    l2_c = math.sqrt(sum(b * b for b in i_coupled))
    l2_diff = math.sqrt(sum((a - b) ** 2 for a, b in zip(i_direct, i_coupled)))
    p_sheet_network = float(coupled_net["p_sheet_w"])
    p_sheet_direct = float(direct["metrics"]["p_sheet_w"])
    v_in_network = float(coupled_net["v_in_v"])
    v_in_direct = float(direct["metrics"]["v_in_v"])
    agreement = {
        "max_abs_via_current_diff_a": float(max_abs_diff),
        "max_via_current_diff_rel_i_total": float(max_abs_diff / i_total),
        "via_current_l2_diff_rel": float(l2_diff / l2_c) if l2_c else float("inf"),
        "p_sheet_direct_w": p_sheet_direct,
        "p_sheet_network_w": p_sheet_network,
        "p_sheet_rel_diff": abs(p_sheet_direct - p_sheet_network) / max(abs(p_sheet_network), 1e-300),
        "v_in_direct_v": v_in_direct,
        "v_in_network_v": v_in_network,
        "v_in_rel_diff": abs(v_in_direct - v_in_network) / max(abs(v_in_network), 1e-300),
    }
    direct_checks = {
        "tolerance_rel": DIRECT_TOL_REL,
        "via_currents_agree_ok": bool(agreement["max_via_current_diff_rel_i_total"] < DIRECT_TOL_REL),
        "p_sheet_agree_ok": bool(agreement["p_sheet_rel_diff"] < DIRECT_TOL_REL),
        "v_in_agree_ok": bool(agreement["v_in_rel_diff"] < DIRECT_TOL_REL),
        "femm_kcl_ok": bool(direct["status"] == "PASSED"),
    }

    ec = extraction["checks"]
    cn = coupled_net["checks"]
    checks: dict[str, bool] = {
        "extraction_reciprocity_ok": bool(ec["reciprocity_rel"] < 1e-2),
        "extraction_row_sum_ok": bool(ec["row_sum_sym_rel"] < 1e-4),
        "extraction_passivity_ok": bool(ec["passivity_ok"] and ec["vv_positive_definite_ok"]),
        "extraction_block_power_ok": bool(ec["max_block_vs_driven_power_rel"] < 1e-2),
        "extraction_mesh_consistent": bool(ec["same_mesh_counts_all_ports"]),
        "coupled_status_ok": bool(coupled_net["status"] == "PASSED"),
        "coupled_kcl_ok": bool(cn["kcl_ok"]),
        "coupled_energy_ok": bool(cn["energy_ok"]),
        "coupled_power_identity_ok": bool(cn["power_identity_ok"]),
        "coupled_barrel_law_ok": bool(cn["barrel_law_ok"]),
        "coupled_non_negativity_ok": bool(cn["non_negativity_ok"]),
        "direct_femm_status_ok": bool(direct["status"] == "PASSED"),
        "direct_via_currents_agree_ok": bool(direct_checks["via_currents_agree_ok"]),
        "direct_sheet_loss_agree_ok": bool(direct_checks["p_sheet_agree_ok"]),
        "direct_vin_agree_ok": bool(direct_checks["v_in_agree_ok"]),
    }
    failed = [k for k, v in checks.items() if not v]
    verified = not failed

    return {
        "label": label,
        "tag": tag,
        "level_coupon_id": coupon.coupon_id,
        "status": "VERIFIED" if verified else "FAILED",
        "verified": verified,
        "failed_checks": failed,
        "mesh_size_m": float(coupon.mesh_size_m),
        "mesh_size_mm": float(coupon.mesh_size_m * 1e3),
        "arc_max_deg": float(coupon.arc_max_deg),
        "precision": float(coupon.precision),
        "min_angle_deg": float(coupon.min_angle_deg),
        "mesh_nodes": extraction["mesh"]["reported_nodes"],
        "mesh_elements": extraction["mesh"]["reported_elements"],
        "mesh_counts_identical_all_ports": bool(ec["same_mesh_counts_all_ports"]),
        "mesh_nodes_per_port_unique": sorted(set(extraction["mesh"]["per_port_nodes"])),
        "mesh_elements_per_port_unique": sorted(set(extraction["mesh"]["per_port_elements"])),
        "single_via_r_dc_ohm": r_b,
        "sharing_factor": float(metrics["sharing_factor"]),
        "K_geom_total": float(metrics["geometry_factor_total"]),
        "K_geom_sheet": float(metrics["geometry_factor_sheet"]),
        "R_total_eff_ohm": float(metrics["r_total_eff_ohm"]),
        "R_sheet_eff_ohm": float(metrics["r_sheet_eff_ohm"]),
        "R_barrel_eff_ohm": float(metrics["r_barrel_eff_ohm"]),
        "R_sheet_ideal_ohm": float(metrics["r_sheet_ideal_ohm"]),
        "R_barrel_ideal_ohm": float(metrics["r_barrel_ideal_ohm"]),
        "R_total_ideal_ohm": float(metrics["r_total_ideal_ohm"]),
        "p_sheet_w": float(metrics["p_sheet_w"]),
        "p_barrel_w": float(metrics["p_barrel_w"]),
        "p_total_w": float(metrics["p_total_w"]),
        "I_max_over_I_mean": float(metrics["via_current_max_over_mean"]),
        "I_min_over_I_mean": float(metrics["via_current_min_over_mean"]),
        "via_current_mean_a": float(metrics["via_current_mean_a"]),
        "via_current_min_a": float(metrics["via_current_min_a"]),
        "via_current_max_a": float(metrics["via_current_max_a"]),
        "via_currents_a": i_coupled,
        "via_electrode_potentials_v": [float(x) for x in coupled_net["via_electrode_potentials_v"]],
        "v_in_v": v_in_network,
        "extraction": {
            "method": extraction["method"],
            "n_ports": extraction["n_ports"],
            "n_vias": extraction["n_vias"],
            "n_solves": extraction["n_solves"],
            "port_names": extraction["port_names"],
            "elapsed_s": extraction["elapsed_s"],
            "per_solve_elapsed_s": extraction["per_solve_elapsed_s"],
            "conductance_s": extraction["conductance_s"],
            "checks": ec,
            "mesh": extraction["mesh"],
            "problem_info": extraction["problem_info"],
            "settings": extraction["settings"],
        },
        "network_checks": _network_checks_summary(coupled_net),
        "direct_recheck": {
            "n_fe_solves": 1,
            "status": direct["status"],
            "converged": bool(direct["converged"]),
            "mesh_nodes": direct["mesh"]["reported_nodes"],
            "mesh_elements": direct["mesh"]["reported_elements"],
            "mesh_matches_extraction": bool(
                direct["mesh"]["reported_nodes"] == extraction["mesh"]["reported_nodes"]
                and direct["mesh"]["reported_elements"] == extraction["mesh"]["reported_elements"]
            ),
            "agreement": agreement,
            "checks": direct_checks,
            "direct_i_in_a": direct["metrics"]["i_in_a"],
            "direct_p_sheet_w": p_sheet_direct,
            "direct_v_in_v": v_in_direct,
            "direct_i_in_residual_rel": direct["metrics"]["i_in_residual_rel"],
            "direct_kcl_via_residual_rel": direct["metrics"]["kcl_via_residual_rel"],
            "elapsed_s": direct_s,
        },
        "timings_s": {
            "extraction_s": extraction_s,
            "direct_femm_s": direct_s,
            "total_s": level_total_s,
            "extraction_reported_s": extraction["elapsed_s"],
        },
        "checks": checks,
    }


# ---------------------------------------------------------------------------
# Cross-check against the read-only existing n20 probe
# ---------------------------------------------------------------------------


def compare_with_existing_probe(
    source_probe_path: str | Path,
    levels: Sequence[Mapping[str, Any]],
    *,
    tolerance_rel: float = CONSISTENCY_TOL_REL,
) -> dict[str, Any]:
    """Informational cross-check: coarse level vs existing n20_coupled_probe best layout."""
    p = Path(source_probe_path)
    out: dict[str, Any] = {
        "available": False,
        "path": str(p),
        "tolerance_rel": float(tolerance_rel),
        "consistent_within_tolerance": False,
        "note": (
            "coarse level (0.15 mm / 12 deg) cross-checked against the read-only "
            "n20_coupled_probe.json best_fixed0v coupled metrics; not part of coupled_mesh_sensitive_pass "
            "but included in checks"
        ),
    }
    if not p.exists():
        out["note"] = "source probe missing; cross-check skipped"
        return out
    try:
        probe = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        out["error"] = repr(exc)
        return out
    best = None
    for lay in probe.get("layouts", []):
        if lay.get("coupon_id") == COUPON_ID or lay.get("label") == "best_fixed0v":
            best = lay
            break
    if best is None or "comparison" not in best or "coupled" not in best["comparison"]:
        out["note"] = "best_fixed0v layout/comparison not found in source probe; cross-check skipped"
        return out
    coarse = levels[0] if levels else None
    if not coarse or coarse.get("verified") is not True:
        out["note"] = "coarse level not verified; cross-check skipped"
        return out

    src = best["comparison"]["coupled"]
    metrics: dict[str, Any] = {}
    max_rel = 0.0
    for my_key, probe_key in _PROBE_KEY_MAP.items():
        a = float(coarse[my_key])
        b = float(src[probe_key])
        rel = abs(a - b) / max(abs(b), 1e-300)
        max_rel = max(max_rel, rel)
        metrics[my_key] = {
            "existing_probe_key": probe_key,
            "existing_probe": b,
            "coarse_level": a,
            "abs_diff": a - b,
            "relative_diff": rel,
        }
    src_mesh = best.get("extraction", {}).get("mesh", {})
    src_settings = best.get("extraction", {}).get("settings", {})
    out.update(
        {
            "available": True,
            "source_probe_schema": probe.get("schema"),
            "source_probe_status": probe.get("status"),
            "source_probe_label": best.get("label"),
            "source_probe_coupon_id": best.get("coupon_id"),
            "source_probe_mesh_size_mm": src_settings.get("mesh_size_mm"),
            "source_probe_arc_max_deg": src_settings.get("arc_max_deg"),
            "source_probe_mesh_nodes": src_mesh.get("reported_nodes"),
            "source_probe_mesh_elements": src_mesh.get("reported_elements"),
            "metrics": metrics,
            "max_relative_diff": max_rel,
            "consistent_within_tolerance": bool(max_rel <= float(tolerance_rel)),
        }
    )
    return out


# ---------------------------------------------------------------------------
# Main runner with checkpointing, cleanup and final evaluation
# ---------------------------------------------------------------------------


def _all_levels_direct_ok(levels: Sequence[Mapping[str, Any]]) -> bool:
    if len(levels) != 2:
        return False
    for lv in levels:
        if lv.get("verified") is not True:
            return False
        dr = lv.get("direct_recheck") or {}
        if dr.get("status") != "PASSED":
            return False
        checks = dr.get("checks") or {}
        if not checks or not all(checks.values()):
            return False
    return True


def _all_levels_network_ok(levels: Sequence[Mapping[str, Any]]) -> bool:
    if len(levels) != 2:
        return False
    keys = ("kcl_ok", "energy_ok", "power_identity_ok", "barrel_law_ok", "non_negativity_ok")
    for lv in levels:
        if lv.get("verified") is not True:
            return False
        nc = lv.get("network_checks") or {}
        if not all(bool(nc.get(k)) for k in keys):
            return False
    return True


def run_mesh_sensitivity(
    out_path: str | Path = DEFAULT_OUT,
    *,
    tmp_dir: str | Path = DEFAULT_TMP_DIR,
    levels: Sequence[tuple[float, float]] = DEFAULT_LEVELS,
    tolerance: float = DEFAULT_TOLERANCE,
    global_timeout_s: float | None = 420.0,
    source_probe_path: str | Path = SOURCE_PROBE,
) -> dict[str, Any]:
    """Run the N=20 coupled mesh-sensitivity study (2 levels x 22 FEMM solves) and write JSON.

    Checkpoints ``out_path`` after each completed level.  Raw artifacts are
    hashed and removed before returning.  Never raises for solver failures:
    they are recorded in ``levels`` with status ``FAILED`` and the exit status
    of the summary reflects VERIFIED / REVIEW_REQUIRED / PARTIAL / FAILED.
    """
    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_root = Path(tmp_dir)
    source_probe = Path(source_probe_path)
    level_specs = normalise_levels(levels)
    tol = float(tolerance)
    if not (math.isfinite(tol) and tol > 0.0):
        raise ValueError(f"invalid tolerance {tolerance!r}")

    base_coupon = build_n20_probe_coupon(COUPON_ID)
    design = {
        "coupon_id": base_coupon.coupon_id,
        "n_rows": base_coupon.n_rows,
        "n_cols": base_coupon.n_cols,
        "n_vias": base_coupon.n_rows * base_coupon.n_cols,
        "pattern": base_coupon.pattern,
        "n_rows_convention": "n_rows maps to y, n_cols maps to x (same as experiments/layout_optimization.py)",
        "pitch_x_mm": base_coupon.pitch_x_m * 1e3,
        "pitch_y_mm": base_coupon.pitch_y_m * 1e3,
        "finished_diameter_mm": base_coupon.finished_diameter_m * 1e3,
        "plating_um": base_coupon.plating_thickness_m * 1e6,
        "barrel_length_mm": base_coupon.barrel_length_m * 1e3,
        "inlet_length_mm": base_coupon.inlet_length_m * 1e3,
        "pad_width_mm": base_coupon.pad_width_m * 1e3,
        "edge_margin_mm": base_coupon.edge_margin_m * 1e3,
        "copper_thickness_um": base_coupon.copper_thickness_m * 1e6,
        "temp_c": base_coupon.temp_c,
        "total_current_a": base_coupon.total_current_a,
        "base_mesh_size_mm": base_coupon.mesh_size_m * 1e3,
        "base_arc_max_deg": base_coupon.arc_max_deg,
        "benchmark": "BENCHMARK-001",
    }
    ana = base_coupon.analytical()
    source_before = sha256_file(source_probe) if source_probe.exists() else None
    env = femm_environment()
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    preexisting = sorted(p.name for p in tmp_root.iterdir()) if tmp_root.exists() else []
    tmp_root.mkdir(parents=True, exist_ok=True)
    run_dir = tmp_root / f"run_{stamp}_p{os.getpid()}"
    run_dir.mkdir(parents=True, exist_ok=False)
    t_start = time.perf_counter()

    result: dict[str, Any] = {
        "schema": SCHEMA,
        "status": "PARTIAL",
        "run_state": "RUNNING",
        "verified": False,
        "complete": False,
        "tier": "L2_FEMM_2D",
        "scope": (
            "BENCHMARK-001 N=20 coupled via-barrel-resistance mesh sensitivity for the best fixed-0 V layout "
            "layout20-r5c4-rect-p1.0; two FEMM discretisations (coarse 0.15 mm/12 deg, fine 0.10 mm/6 deg); "
            "DC 0 Hz 2-D planar FEMM current-flow; teaching coupon; NOT_RELEASED; no AC/3D/thermal claim"
        ),
        "timestamp_utc": now.isoformat(),
        "coupon_id": base_coupon.coupon_id,
        "design": design,
        "base_coupon": asdict(base_coupon),
        "barrel_resistance": {
            "formula": "R_b = rho(T) * L_barrel / (pi * t * (d_finished + t))",
            "rho_effective_ohm_m": base_coupon.effective_resistivity(),
            "temp_c": base_coupon.temp_c,
            "single_via_r_dc_ohm": float(ana["single_via_r_dc_ohm"]),
            "via_barrel_area_m2": float(ana["via_barrel_area_m2"]),
        },
        "requested_levels": [
            {
                "label": lbl,
                "tag": level_tag(m, a),
                "mesh_size_m": m,
                "mesh_size_mm": m * 1e3,
                "arc_max_deg": a,
            }
            for lbl, m, a in level_specs
        ],
        "femm_environment": env,
        "method": {
            "name": "multi-port sheet conductance extraction + series barrel-resistance coupling, two mesh levels",
            "extraction_solves_per_level": "N+1 = 21 (port 0 = inlet, ports 1..20 = via electrodes; same mesh reused across ports)",
            "direct_recheck_solves_per_level": 1,
            "total_solves_planned": 2 * 22,
            "linear_system": "(I_N + G_vv diag(R_b)) I = -G_vi V_in ; I_total = G_ii V_in + G_iv diag(R_b) I",
            "sign_convention": "G maps port voltages to currents injected into the sheet; I_k = J_via,k leaving the sheet into barrel k; v_k = R_b I_k; common return 0 V",
            "reused_external_api": {
                "build_n20_probe_coupon": "planarmag.solvers.femm.coupled",
                "extract_port_conductance_matrix": "planarmag.solvers.femm.coupled",
                "solve_coupled_network": "planarmag.solvers.femm.coupled",
                "coupon_resistance_metrics": "planarmag.solvers.femm.coupled",
                "solve_femm_with_via_potentials": "planarmag.solvers.femm.coupled",
                "FemmSession": "planarmag.solvers.femm.adapter",
            },
            "coupled_py_modified": False,
            "direct_recheck_agreement_tolerance_rel": DIRECT_TOL_REL,
            "femm_lock_path": str(FEMM_LOCK_PATH),
            "femm_lock_owner": "adapter.FemmSession.__enter__/__exit__ (built-in cross-process lock; one session for both levels; not acquired manually)",
            "level_coupon_id_rule": "base coupon replaced with coupon_id=<coupon_id>-<tag>, mesh_size_m, arc_max_deg; geometry/material unchanged",
        },
        "source_probe": {
            "path": str(source_probe),
            "read_only": True,
            "sha256_before": source_before,
        },
        "levels": [],
        "cleanup": {
            "state": "pending",
            "tmp_dir": str(tmp_root),
            "run_dir": str(run_dir),
        },
    }
    write_json(out_file, result)

    if not env.get("available"):
        err = f"FEMM/pyfemm unavailable: {env.get('error', 'unknown')}"
        for label, m, a in level_specs:
            entry = _failed_level_entry(label, m, a, err, ["femm_unavailable"])
            entry["raw_artifacts"] = collect_artifact_manifest(
                run_dir / f"{label}-{level_tag(m, a)}", tmp_root, level_label=label
            )
            entry["raw_artifact_bytes"] = sum(e["bytes"] for e in entry["raw_artifacts"])
            result["levels"].append(entry)
            write_json(out_file, result)
    else:
        try:
            with FemmSession() as session:  # owns the shared FEMM lock for both levels
                for label, m, a in level_specs:
                    elapsed = time.perf_counter() - t_start
                    if global_timeout_s is not None and elapsed > float(global_timeout_s):
                        entry = _failed_level_entry(
                            label,
                            m,
                            a,
                            (
                                "global_timeout_exceeded_before_level: "
                                f"elapsed_s={elapsed:.3f} > global_timeout_s={float(global_timeout_s):.3f}"
                            ),
                            ["global_timeout"],
                        )
                        result["levels"].append(entry)
                        write_json(out_file, result)
                        continue
                    level_dir = run_dir / f"{label}-{level_tag(m, a)}"
                    try:
                        lv = run_mesh_level(
                            base_coupon,
                            label=label,
                            mesh_size_m=m,
                            arc_max_deg=a,
                            session=session,
                            level_raw_dir=level_dir,
                        )
                    except Exception as exc:  # record failed level, keep earlier levels
                        lv = _failed_level_entry(label, m, a, repr(exc), ["exception"])
                    lv["raw_artifacts"] = collect_artifact_manifest(level_dir, tmp_root, level_label=label)
                    lv["raw_artifact_bytes"] = sum(e["bytes"] for e in lv["raw_artifacts"])
                    result["levels"].append(lv)
                    write_json(out_file, result)  # checkpoint after each level
        except Exception as exc:
            # FemmSession enter/exit failure (e.g. lock timeout): record remaining levels as failed.
            result["femm_session_error"] = repr(exc)
            for label, m, a in level_specs[len(result["levels"]):]:
                entry = _failed_level_entry(label, m, a, f"femm_session_error: {exc!r}", ["femm_session_error"])
                entry["raw_artifacts"] = collect_artifact_manifest(
                    run_dir / f"{label}-{level_tag(m, a)}", tmp_root, level_label=label
                )
                entry["raw_artifact_bytes"] = sum(e["bytes"] for e in entry["raw_artifacts"])
                result["levels"].append(entry)
                write_json(out_file, result)

    # ---- raw artifact cleanup (always attempted, including partial failures) ----
    artifact_files: list[dict[str, Any]] = []
    for lv in result["levels"]:
        artifact_files.extend(lv.get("raw_artifacts") or [])
    artifact_files.sort(key=lambda e: e["relative_path"])
    cleanup = cleanup_raw_artifacts(
        tmp_root,
        run_dir,
        artifact_files,
        result["levels"],
        preexisting_entries=preexisting,
    )
    result["cleanup"] = cleanup

    # ---- final evaluation ----
    eval_res = evaluate_mesh_sensitivity(
        result["levels"],
        tolerance=tol,
        pass_metrics=PASS_METRICS,
        secondary_metrics=SECONDARY_METRICS,
        min_refinement_growth=MIN_REFINEMENT_GROWTH,
    )
    result["mesh_refinement"] = eval_res["refinement"]
    result["relative_change_fine_vs_coarse"] = eval_res["relative_change"]
    result["tolerance"] = eval_res["tolerance"]
    result["pass_metrics"] = eval_res["pass_metrics"]
    result["secondary_metrics"] = eval_res["secondary_metrics"]
    result["relative_change_definition"] = "(fine - coarse) / coarse; abs_relative_change = |relative_change|"
    result["pass_metrics_within_tolerance"] = eval_res["pass_metrics_within_tolerance"]
    result["secondary_metrics_within_tolerance"] = eval_res["secondary_metrics_within_tolerance"]
    result["all_recorded_metrics_within_tolerance"] = eval_res["all_recorded_metrics_within_tolerance"]
    result["coupled_mesh_sensitive_pass"] = eval_res["coupled_mesh_sensitive_pass"]
    result["criterion"] = CRITERION_TEXT

    source_after = sha256_file(source_probe) if source_probe.exists() else None
    result["source_probe"]["sha256_after"] = source_after
    result["source_probe"]["unchanged"] = bool(
        source_before is not None and source_after is not None and source_before == source_after
    )

    consistency = compare_with_existing_probe(source_probe, result["levels"])
    result["consistency_with_existing_probe"] = consistency

    levels_verified = sum(1 for lv in result["levels"] if lv.get("verified") is True)
    complete = bool(len(result["levels"]) == len(level_specs) and levels_verified == len(level_specs))
    result["levels_requested"] = len(level_specs)
    result["levels_verified"] = levels_verified
    result["complete"] = complete

    checks: dict[str, bool] = {
        "all_requested_levels_verified": bool(eval_res["all_levels_verified"]),
        "mesh_refinement_effective": bool(eval_res["refinement"]["effective"]),
        "pass_metrics_within_tolerance": bool(
            bool(eval_res["pass_metrics_within_tolerance"])
            and all(eval_res["pass_metrics_within_tolerance"].values())
        ),
        "all_recorded_metrics_within_tolerance": bool(eval_res["all_recorded_metrics_within_tolerance"]),
        "direct_femm_recheck_passed_all_levels": _all_levels_direct_ok(result["levels"]),
        "network_postchecks_passed_all_levels": _all_levels_network_ok(result["levels"]),
        "raw_artifacts_hashed_and_cleaned": bool(cleanup["completed"]),
        "source_probe_unchanged": bool(result["source_probe"]["unchanged"]),
        "coarse_matches_existing_probe": bool(consistency.get("consistent_within_tolerance")),
    }
    result["checks"] = checks

    if complete and eval_res["coupled_mesh_sensitive_pass"] and all(checks.values()):
        result["status"] = "VERIFIED"
        result["verified"] = True
        result["run_state"] = "COMPLETED"
    elif complete:
        result["status"] = "REVIEW_REQUIRED"
        result["verified"] = False
        result["run_state"] = "COMPLETED_REVIEW_REQUIRED"
    elif levels_verified > 0:
        result["status"] = "PARTIAL"
        result["verified"] = False
        result["run_state"] = "PARTIAL_LEVEL_FAILURE"
    else:
        result["status"] = "FAILED"
        result["verified"] = False
        result["run_state"] = "FAILED"

    result["limitations"] = [
        "DC conduction only (0 Hz), 2-D planar, single copper layer, isothermal; no skin/proximity/eddy-current AC copper loss.",
        "2-D planar sheet only: no 3-D barrel geometry, pad/antipad capacitance, dielectric loss or magnetic/core effects.",
        "Barrel resistance is a lumped constant R_b(T) per via (d_finished=0.30 mm, plating=25 um, barrel_length=1.6 mm, rho(20 degC)); no barrel current crowding and no thermal feedback.",
        "Each via hole in the 2-D sheet is still an insulating circle with an equipotential wall boundary; G is exact for the FEMM discretisation used, not for continuum physics beyond it.",
        "Two mesh levels on one layout only (layout20-r5c4-rect-p1.0, the best fixed-0 V layout of BENCHMARK-001); mesh sensitivity of other layouts, larger N, or AC/3-D physics is not established.",
        "<=2 % agreement between the two levels is a two-level discretisation-sensitivity check for the listed metrics, not a Richardson-extrapolation error bound or a proof of continuum convergence.",
        "Raw .fec/.anc/.json outputs were hashed and then deleted as requested; only hashes/sizes are retained in cleanup.files, so raw FEMM files cannot be re-inspected from this artifact later (re-run the script to regenerate).",
        "If the process is hard-killed mid-level, the checkpoint JSON keeps earlier completed levels but its cleanup block may remain pending and the temp directory may need manual removal; a fine-level failure is recorded in levels[] with status FAILED and forces coupled_mesh_sensitive_pass=false.",
        "Teaching geometry; NOT_RELEASED, not fabrication-ready, not insulation or thermal qualified. Coupled-model K_geom/S must not be mixed with the fixed-0 V surrogate target.",
    ]
    result["timings_s"] = {"total_s": time.perf_counter() - t_start}
    result["timestamp_completed_utc"] = datetime.now(timezone.utc).isoformat()
    write_json(out_file, result)
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Mesh sensitivity of the N=20 coupled via-barrel-resistance FEMM model (DC 2-D prototype)"
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="summary JSON output path")
    parser.add_argument("--tmp-dir", default=str(DEFAULT_TMP_DIR), help="temporary raw-artifact directory (hashed then removed)")
    parser.add_argument("--mesh-mm", default="0.15,0.10", help="comma-separated coarse,fine copper block mesh sizes in mm")
    parser.add_argument("--arc-deg", default="12,6", help="comma-separated coarse,fine via-arc maximum segment angles in degrees")
    parser.add_argument("--tol", type=float, default=DEFAULT_TOLERANCE, help="max |relative change| for coupled_mesh_sensitive_pass")
    parser.add_argument(
        "--global-timeout-s",
        type=float,
        default=420.0,
        help="before starting a level, fail remaining levels if total elapsed exceeds this (<=0 disables)",
    )
    args = parser.parse_args(argv)
    try:
        meshes_mm = [float(x.strip()) for x in args.mesh_mm.split(",") if x.strip()]
        arcs_deg = [float(x.strip()) for x in args.arc_deg.split(",") if x.strip()]
        if len(meshes_mm) != len(arcs_deg):
            raise ValueError("--mesh-mm and --arc-deg must have the same number of entries")
        levels = [(m * 1e-3, a) for m, a in zip(meshes_mm, arcs_deg)]
        timeout = None if (args.global_timeout_s is None or args.global_timeout_s <= 0) else float(args.global_timeout_s)
        res = run_mesh_sensitivity(
            args.out,
            tmp_dir=args.tmp_dir,
            levels=levels,
            tolerance=args.tol,
            global_timeout_s=timeout,
        )
    except Exception as exc:
        print(f"mesh sensitivity run failed before completion: {exc!r}", file=sys.stderr)
        return 1

    print(
        f"status={res['status']} verified={res['verified']} complete={res['complete']} "
        f"coupled_mesh_sensitive_pass={res['coupled_mesh_sensitive_pass']}"
    )
    for lv in res["levels"]:
        if lv.get("verified") is True:
            dr = lv["direct_recheck"]
            print(
                f"[{lv['label']}] mesh={lv['mesh_size_mm']} mm arc={lv['arc_max_deg']} deg "
                f"nodes={lv['mesh_nodes']} elements={lv['mesh_elements']} "
                f"S={lv['sharing_factor']:.6f} K_geom_total={lv['K_geom_total']:.6f} "
                f"K_geom_sheet={lv['K_geom_sheet']:.6f} R_total={lv['R_total_eff_ohm']*1e3:.6f} mOhm "
                f"I_max/I_mean={lv['I_max_over_I_mean']:.4f} direct={dr['status']} "
                f"t={lv['timings_s']['total_s']:.2f}s"
            )
        else:
            print(f"[{lv.get('label')}] FAILED: {lv.get('error')}")
    for key, item in res.get("relative_change_fine_vs_coarse", {}).items():
        print(f"  rel {key}: {item['relative_change']*100:+.4f}% within_tol={item['within_tolerance']}")
    cl = res["cleanup"]
    print(
        f"cleanup: files={cl['file_count']} total_bytes={cl['total_bytes']} completed={cl['completed']} "
        f"tmp_dir_removed={cl.get('tmp_dir_removed')} leftovers={len(cl.get('leftover_paths', []))}"
    )
    print(f"wrote {args.out}")
    if res["verified"]:
        return 0
    return 2 if res["status"] == "PARTIAL" else 1


if __name__ == "__main__":
    raise SystemExit(main())
