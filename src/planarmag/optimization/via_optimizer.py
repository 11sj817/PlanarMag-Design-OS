"""Deterministic multi-objective via-array screening for BENCHMARK-001 (L0).

All results are analytical DC + geometry-rule calculations.  They are fast
screening candidates, not high-frequency/3-D verified designs.
"""

from __future__ import annotations

import math
from typing import Any

from planarmag.analytical.conductor import (
    copper_resistivity,
    parallel_via_loss,
    required_via_diameter,
    via_barrel_area,
    via_dc_resistance,
    via_point,
)
from planarmag.core.models import EvidenceTier, OptimizationCandidate, OptimizationResult, Provenance, SourceKind, ValidationStatus
from planarmag.geometry.via_array import ViaArraySpec, array_bounding_box, check_via_layout, generate_via_array

TEACHING_GEOMETRY_RULES = {
    "pad_annular_ring_m": 0.15e-3,  # pad diameter = finished hole + 2*0.15 mm
    "antipad_clearance_radial_m": 0.25e-3,  # antipad diameter = finished hole + 2*0.25 mm; teaching only
    "min_hole_to_hole_m": 0.25e-3,
    "min_pad_to_pad_m": 0.20e-3,
    "min_antipad_web_m": 0.20e-3,
    "pitch_candidates_m": [0.8e-3, 1.0e-3, 1.2e-3, 1.4e-3, 1.6e-3],
    "max_vias": 48,
    "note": "Synthetic teaching rules for optimization workflow only; NOT manufacturer DFM limits and NOT voltage-clearance qualified.",
}


def _best_layout_for_n(n_vias: int, d_m: float, rules: dict[str, Any]) -> dict[str, Any] | None:
    pad_d = d_m + 2 * rules["pad_annular_ring_m"]
    antipad_d = d_m + 2 * rules["antipad_clearance_radial_m"]
    best = None
    for rows in range(1, 9):
        for cols in range(1, 9):
            if rows * cols != n_vias:
                continue
            for pitch in rules["pitch_candidates_m"]:
                spec = ViaArraySpec(
                    array_id="ARR",
                    n_rows=rows,
                    n_cols=cols,
                    pitch_x_m=pitch,
                    pitch_y_m=pitch,
                    finished_diameter_m=d_m,
                    plating_thickness_m=25e-6,
                    barrel_length_m=1.6e-3,
                    pattern="rect",
                    pad_diameter_m=pad_d,
                    antipad_diameter_m=antipad_d,
                )
                vias = generate_via_array(spec)
                violations = check_via_layout(
                    vias,
                    min_hole_to_hole_m=rules["min_hole_to_hole_m"],
                    min_pad_to_pad_m=rules["min_pad_to_pad_m"],
                    min_antipad_web_m=rules["min_antipad_web_m"],
                )
                if violations:
                    continue
                bb = array_bounding_box(vias, include_diameter="antipad")
                area = (bb["x_max_m"] - bb["x_min_m"]) * (bb["y_max_m"] - bb["y_min_m"])
                # tie-breakers: smaller footprint, then lower aspect ratio, then smaller pitch
                aspect = max(rows, cols) / min(rows, cols)
                score = (area, aspect, pitch, rows)
                if best is None or score < best["_score"]:
                    best = {
                        "_score": score,
                        "rows": rows,
                        "cols": cols,
                        "pitch_mm": pitch * 1e3,
                        "footprint_area_m2": area,
                        "bbox": bb,
                        "pad_diameter_m": pad_d,
                        "antipad_diameter_m": antipad_d,
                        "drc_violations": 0,
                        "spec": spec,
                    }
    if best:
        best.pop("_score", None)
        best.pop("spec", None)
        best.pop("bbox", None)
    return best


def scan_via_candidates(
    *,
    current_rms_a: float = 66.64,
    loss_budget_w: float = 0.25,
    frequencies_hz: tuple[float, ...] = (400e3,),
    diameters_m: tuple[float, ...] = (0.20e-3, 0.25e-3, 0.30e-3, 0.40e-3, 0.50e-3),
    platings_m: tuple[float, ...] = (18e-6, 25e-6),
    barrel_length_m: float = 1.60e-3,
    rho_ohm_m: float | None = None,
    rules: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    rules = rules or TEACHING_GEOMETRY_RULES
    rho = rho_ohm_m if rho_ohm_m is not None else copper_resistivity(20.0)
    rows: list[dict[str, Any]] = []
    for d in diameters_m:
        for t in platings_m:
            r_single = via_dc_resistance(d, t, barrel_length_m, rho)
            area = via_barrel_area(d, t)
            n_min = math.ceil(r_single * current_rms_a**2 / loss_budget_w - 1e-12)
            max_n = min(int(rules["max_vias"]), n_min + 16)
            # Include two deliberately under-budget candidates (N < N_min) so the
            # constraint filter is exercised rather than all enumerated candidates
            # being feasible by construction.
            start_n = max(1, n_min - 2)
            for n in range(start_n, max_n + 1):
                layout = _best_layout_for_n(n, d, rules)
                if layout is None:
                    continue
                p = via_point(d, t, barrel_length_m, current_rms_a, loss_budget_w, rho, n_vias_override=n)
                rows.append(
                    {
                        "candidate_id": f"d{round(d*1e6)}um-t{round(t*1e6)}um-N{n}-r{layout['rows']}c{layout['cols']}",
                        "finished_diameter_m": d,
                        "finished_diameter_mm": d * 1e3,
                        "plating_thickness_m": t,
                        "plating_um": t * 1e6,
                        "n_vias": n,
                        "n_min_loss": n_min,
                        "rows": layout["rows"],
                        "cols": layout["cols"],
                        "pitch_mm": layout["pitch_mm"],
                        "pad_diameter_mm": layout["pad_diameter_m"] * 1e3,
                        "antipad_diameter_mm": layout["antipad_diameter_m"] * 1e3,
                        "footprint_area_m2": layout["footprint_area_m2"],
                        "footprint_area_mm2": layout["footprint_area_m2"] * 1e6,
                        "single_via_resistance_ohm": r_single,
                        "single_via_resistance_mohm": r_single * 1e3,
                        "barrel_area_m2": area,
                        "barrel_area_mm2": area * 1e6,
                        "total_loss_w": p.total_loss_w,
                        "loss_margin_w": loss_budget_w - p.total_loss_w,
                        "loss_budget_utilization": p.total_loss_w / loss_budget_w,
                        "current_per_via_a": p.average_current_per_via_a,
                        "current_density_mean_a_per_mm2": p.average_current_density_a_per_m2 * 1e-6,
                        "copper_volume_m3": p.copper_volume_m3,
                        "copper_volume_mm3": p.copper_volume_m3 * 1e9,
                        "loss_ok": p.total_loss_w <= loss_budget_w + 1e-12,
                        "drc_geometry_ok": True,
                    }
                )
    return rows


def pareto_indices(rows: list[dict[str, Any]], objective_keys: list[str], feasible_key: str | None = "feasible") -> list[int]:
    """Return indices of non-dominated feasible rows (all objectives minimized)."""
    idx = [i for i, r in enumerate(rows) if feasible_key is None or r.get(feasible_key, True)]
    front: list[int] = []
    for i in idx:
        ri = rows[i]
        dominated = False
        for j in idx:
            if i == j:
                continue
            rj = rows[j]
            le_all = all(rj[k] <= ri[k] + 1e-15 for k in objective_keys)
            lt_any = any(rj[k] < ri[k] - 1e-15 for k in objective_keys)
            if le_all and lt_any:
                dominated = True
                break
        if not dominated:
            front.append(i)
    return front


def optimize_via_array(
    *,
    current_rms_a: float = 66.64,
    loss_budget_w: float = 0.25,
    barrel_length_m: float = 1.60e-3,
    selected_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Run scan + Pareto analysis and return a serializable OptimizationResult + tables."""
    rows = scan_via_candidates(current_rms_a=current_rms_a, loss_budget_w=loss_budget_w, barrel_length_m=barrel_length_m)
    feasible: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["feasible"] = bool(r["loss_ok"] and r["drc_geometry_ok"])
        feasible.append(item)
    # Three minimized objectives are kept: loss, footprint, via count.  Copper
    # volume is still reported as a metric but not double-counted in the Pareto
    # objective set (it is strongly correlated with N and via geometry).
    objectives = ["total_loss_w", "footprint_area_m2", "n_vias"]
    front_idx = pareto_indices(feasible, objectives)
    front_ids = {feasible[i]["candidate_id"] for i in front_idx}

    # Normalize objectives among feasible candidates and score with transparent teaching weights.
    feas_rows = [r for r in feasible if r["feasible"]]
    mins = {k: min(r[k] for r in feas_rows) for k in objectives}
    maxs = {k: max(r[k] for r in feas_rows) for k in objectives}
    weights = {"total_loss_w": 0.45, "footprint_area_m2": 0.35, "n_vias": 0.20}

    def score(r: dict[str, Any]) -> float:
        s = 0.0
        for k in objectives:
            denom = maxs[k] - mins[k]
            z = (r[k] - mins[k]) / denom if denom > 0 else 0.0
            s += weights[k] * z
        return s

    for r in feasible:
        r["weighted_score"] = score(r) if r["feasible"] else float("inf")
        r["is_pareto"] = r["candidate_id"] in front_ids

    ranked = sorted([r for r in feasible if r["feasible"]], key=lambda r: (r["weighted_score"], r["total_loss_w"], r["candidate_id"]))
    recommended = ranked[0]
    prov = Provenance(
        source_kind=SourceKind.THEORY,
        source_ref="PM-DOS L0 analytical via model + BENCHMARK-001 teaching geometry rules",
        version="0.1.0",
        validation_status=ValidationStatus.PROVISIONAL,
        note="DC analytical screening only. High-frequency AC loss, 3-D current crowding, thermal, insulation and manufacturing release are NOT verified.",
    )
    selected_candidates = []
    for r in ranked[:5]:
        selected_candidates.append(
            OptimizationCandidate(
                candidate_id=r["candidate_id"],
                design_vector={
                    "finished_diameter_mm": r["finished_diameter_mm"],
                    "plating_um": r["plating_um"],
                    "n_vias": r["n_vias"],
                    "rows": r["rows"],
                    "cols": r["cols"],
                    "pitch_mm": r["pitch_mm"],
                },
                objectives={
                    "total_loss_w": r["total_loss_w"],
                    "footprint_area_mm2": r["footprint_area_mm2"],
                    "n_vias": float(r["n_vias"]),
                    "copper_volume_mm3": r["copper_volume_mm3"],
                },
                constraints_satisfied=True,
                evidence_tier=EvidenceTier.L0_THEORY,
                metrics=r,
            )
        )
    opt = OptimizationResult(
        optimization_id="OPT-BENCHMARK-001-VIA-DC",
        project_id="BENCHMARK-001",
        objective_names=["total_loss_w", "footprint_area_m2", "n_vias"],
        candidate_count=len(feasible),
        feasible_count=len(feas_rows),
        selected=selected_candidates,
        candidates=[],
        method="deterministic enumeration + constraint filter + Pareto dominance + weighted normalized score",
        evidence_tier=EvidenceTier.L0_THEORY,
        provenance=prov,
    )
    opt_dict = opt.model_dump(mode="json")
    opt_dict["objective_sense"] = {k: "minimize" for k in objectives}
    opt_dict["weights_teaching"] = weights
    opt_dict["recommended_candidate_id"] = recommended["candidate_id"]
    opt_dict["pareto_front_candidate_ids"] = sorted(front_ids)
    opt_dict["pareto_front_count"] = len(front_ids)
    return {"optimization_result": opt_dict, "candidates": feasible, "objective_keys": objectives, "weights": weights}
