"""Simulation Data Factory: real Dowell, FEMM and active-learning jobs into SQLite."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from planarmag.analytical.conductor import skin_depth
from planarmag.core.io import sha256_obj, write_json
from planarmag.experiments.active_learning import BASE_COUPON, _coupon_from_design, select_active_batch
from planarmag.experiments.features import (
    FEATURE_NAMES,
    TARGET_NAME,
    TARGET_UNIT,
    coupon_params_dict,
    family_id,
    params_to_features,
)
from planarmag.experiments.store import SimulationStore
from planarmag.solvers.dowell.engine import FoilLayer, foil_layer_sequence_loss
from planarmag.solvers.femm.adapter import FemmSession, FemmViaCoupon, solve_via_coupon

FEMM_SOLVER_TAG = "FEMM_CURRENT_FLOW"
DOWELL_SOLVER_TAG = "DOWELL_1D_ANALYTIC"


def _ts() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _make_initial_designs() -> list[dict[str, Any]]:
    designs: list[dict[str, Any]] = []
    families = [("r1_rect", 1, "rect"), ("r2_rect", 2, "rect"), ("r2_staggered", 2, "staggered"), ("r3_rect", 3, "rect")]
    for fam, n_rows, pattern in families:
        # FIT: regular pitch grid; VAL: shifted x-pitch (held out from fitting)
        base = [
            (2, 1.2, 1.2, "FIT"),
            (3, 1.2, 1.2, "FIT"),
            (4, 1.2, 1.2, "FIT"),
            (3, 1.0, 1.2, "VAL"),
        ]
        for j, (n_cols, px, py, split) in enumerate(base, start=1):
            designs.append({"coupon_id": f"init-{fam}-{j}", "family": fam, "split": split, "n_rows": n_rows, "n_cols": n_cols, "pattern": pattern, "pitch_x_mm": px, "pitch_y_mm": py})
    # held-out TEST family: 3-row staggered, same parameter pattern but never used in training
    for j, (n_cols, px, py) in enumerate([(2, 1.2, 1.2), (3, 1.2, 1.2), (4, 1.2, 1.2), (3, 1.0, 1.2)], start=1):
        designs.append({"coupon_id": f"test-r3_staggered-{j}", "family": "r3_staggered", "split": "TEST", "n_rows": 3, "n_cols": n_cols, "pattern": "staggered", "pitch_x_mm": px, "pitch_y_mm": py})
    return designs


INITIAL_FEMM_DESIGNS = _make_initial_designs()


def design_to_params(design: dict[str, Any]) -> dict[str, Any]:
    """Convert a design dict to stored engineering-unit parameters.

    Fixed teaching defaults are used unless the design explicitly overrides the
    geometry field (e.g. wider pad for larger arrays in the N=20 layout scan).
    """
    return {
        "n_rows": int(design["n_rows"]),
        "n_cols": int(design["n_cols"]),
        "n_vias": int(design["n_rows"]) * int(design["n_cols"]),
        "pattern": design["pattern"],
        "pitch_x_mm": float(design["pitch_x_mm"]),
        "pitch_y_mm": float(design["pitch_y_mm"]),
        "finished_diameter_mm": float(design.get("finished_diameter_mm", BASE_COUPON["finished_diameter_m"] * 1e3)),
        "plating_um": float(design.get("plating_um", BASE_COUPON["plating_thickness_m"] * 1e6)),
        "barrel_length_mm": float(design.get("barrel_length_mm", BASE_COUPON["barrel_length_m"] * 1e3)),
        "inlet_length_mm": float(design.get("inlet_length_mm", BASE_COUPON["inlet_length_m"] * 1e3)),
        "pad_width_mm": float(design.get("pad_width_mm", BASE_COUPON["pad_width_m"] * 1e3)),
        "edge_margin_mm": float(design.get("edge_margin_mm", BASE_COUPON["edge_margin_m"] * 1e3)),
        "copper_thickness_um": float(design.get("copper_thickness_um", BASE_COUPON["copper_thickness_m"] * 1e6)),
        "temp_c": float(design.get("temp_c", 20.0)),
    }


_PHYSICAL_SIGNATURE_FIELDS = (
    "n_rows",
    "n_cols",
    "pattern",
    "pitch_x_mm",
    "pitch_y_mm",
    "finished_diameter_mm",
    "plating_um",
    "barrel_length_mm",
    "inlet_length_mm",
    "pad_width_mm",
    "edge_margin_mm",
    "copper_thickness_um",
    "temp_c",
)


def physical_design_signature(params: dict[str, Any]) -> tuple[Any, ...]:
    """Canonical physical fingerprint of a coupon design.

    Accepts either a design dict or a stored params dict (non-physical metadata
    such as coupon_id, family, split or n_vias is ignored).  Fixed teaching
    defaults are resolved through ``design_to_params`` so that sparse design
    dicts and full database params compare equal when they describe the same
    physical coupon.  Floats are rounded to 1e-6 engineering units so JSON
    round-trips do not create spurious mismatches.
    """
    p = design_to_params(params)
    out: list[Any] = []
    for field in _PHYSICAL_SIGNATURE_FIELDS:
        value = p[field]
        if field in ("n_rows", "n_cols"):
            out.append(int(value))
        elif field == "pattern":
            out.append(str(value))
        else:
            out.append(round(float(value), 6))
    return tuple(out)


def find_physical_duplicates(store: SimulationStore) -> list[dict[str, Any]]:
    """Return physical-design duplicate groups that occur in more than one split.

    Uses only the public read API of ``SimulationStore``; LAYOUT_SCAN samples
    (pad_width_mm=6.5) have a different signature from the base coupon
    (pad_width_mm=4.0) and are therefore not flagged as duplicates.
    """
    rows = store.get_samples(target_name=TARGET_NAME, tier="L2_FEMM_2D", solver=FEMM_SOLVER_TAG)
    grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for row in rows:
        signature = physical_design_signature(row["params"])
        grouped.setdefault(signature, []).append(row)
    duplicates: list[dict[str, Any]] = []
    for signature, entries in grouped.items():
        splits = sorted({str(e["split"]) for e in entries})
        if len(splits) > 1:
            duplicates.append(
                {
                    "signature": signature,
                    "splits": splits,
                    "samples": [
                        {
                            "sample_id": e["sample_id"],
                            "run_id": e["run_id"],
                            "split": e["split"],
                            "group_id": e.get("group_id"),
                        }
                        for e in entries
                    ],
                }
            )
    return duplicates


def design_to_coupon(design: dict[str, Any], coupon_id: str) -> FemmViaCoupon:
    return FemmViaCoupon(
        coupon_id=coupon_id,
        n_rows=int(design["n_rows"]),
        n_cols=int(design["n_cols"]),
        pitch_x_m=float(design["pitch_x_mm"]) * 1e-3,
        pitch_y_m=float(design["pitch_y_mm"]) * 1e-3,
        pattern=str(design["pattern"]),
        finished_diameter_m=float(design.get("finished_diameter_mm", BASE_COUPON["finished_diameter_m"] * 1e3)) * 1e-3,
        plating_thickness_m=float(design.get("plating_um", BASE_COUPON["plating_thickness_m"] * 1e6)) * 1e-6,
        barrel_length_m=float(design.get("barrel_length_mm", BASE_COUPON["barrel_length_m"] * 1e3)) * 1e-3,
        inlet_length_m=float(design.get("inlet_length_mm", BASE_COUPON["inlet_length_m"] * 1e3)) * 1e-3,
        pad_width_m=float(design.get("pad_width_mm", BASE_COUPON["pad_width_m"] * 1e3)) * 1e-3,
        edge_margin_m=float(design.get("edge_margin_mm", BASE_COUPON["edge_margin_m"] * 1e3)) * 1e-3,
        copper_thickness_m=float(design.get("copper_thickness_um", BASE_COUPON["copper_thickness_m"] * 1e6)) * 1e-6,
        temp_c=float(design.get("temp_c", 20.0)),
    )


def run_femm_job(
    store: SimulationStore,
    design: dict[str, Any],
    *,
    out_dir: str | Path,
    split: str,
    coupon_id: str | None = None,
    session: FemmSession | None = None,
    write_artifacts: bool = True,
    project_id: str = "BENCHMARK-001",
    allow_duplicate: bool = False,
) -> dict[str, Any]:
    coupon_id = coupon_id or str(design.get("coupon_id", "femm-coupon"))
    coupon = design_to_coupon(design, coupon_id)
    params = design_to_params(design)
    family = str(design.get("family") or family_id(params))
    params["family"] = family
    features = params_to_features(params)
    signature = physical_design_signature(params)
    if not allow_duplicate:
        conflicts = [
            row
            for row in store.get_samples(target_name=TARGET_NAME, tier="L2_FEMM_2D", solver=FEMM_SOLVER_TAG)
            if row["split"] != split and physical_design_signature(row["params"]) == signature
        ]
        if conflicts:
            conflict_text = ", ".join(f"{row['sample_id']} (split={row['split']})" for row in conflicts)
            raise ValueError(
                "duplicate physical design blocked before solver call: "
                f"coupon_id={coupon_id!r} split={split!r} matches existing design(s) in other split(s): "
                f"{conflict_text}; physical_signature={signature}. "
                "Use a new physical geometry or pass allow_duplicate=True."
            )
    run_id = f"femm-{coupon_id}"
    geometry_hash = sha256_obj(coupon.__dict__)
    target_dir = Path(out_dir) / coupon_id
    try:
        result = solve_via_coupon(coupon, target_dir, session=session, write_artifacts=write_artifacts)
    except Exception as exc:
        store.upsert_run(
            {
                "run_id": run_id,
                "project_id": project_id,
                "tier": "L2_FEMM_2D",
                "solver": FEMM_SOLVER_TAG,
                "solver_version": "FEMM 4.2 22Oct2023 / pyfemm 0.1.4",
                "physics": "DC conduction current-flow coupon",
                "status": "FAILED",
                "converged": False,
                "geometry_hash": geometry_hash,
                "settings_json": {"coupon": coupon.__dict__, "error": repr(exc)},
                "mesh_json": {"mesh_size_mm": coupon.mesh_size_m * 1e3, "arc_max_deg": coupon.arc_max_deg},
                "source": "FEMM solver call failed",
                "artifact_dir": str(target_dir),
                "created_at": _ts(),
            }
        )
        return {"run_id": run_id, "status": "FAILED", "error": repr(exc), "design": design}
    m = result["metrics"]
    run_status = "PASSED" if result["converged"] and result["status"] == "PASSED" else "FAILED"
    settings = {
        "coupon": coupon.__dict__,
        "femm_settings": result["settings"],
        "problem_info": result["problem_info"],
        "analytical": result["analytical"],
        "metrics": m,
        "limitations": result["limitations"],
        "artifacts": result["artifacts"],
        "via_currents_a": result["via_currents_a"],
        "holes": result["holes"],
    }
    store.upsert_run(
        {
            "run_id": run_id,
            "project_id": project_id,
            "tier": "L2_FEMM_2D",
            "solver": FEMM_SOLVER_TAG,
            "solver_version": result["solver_version"],
            "physics": result["physics"],
            "status": run_status,
            "converged": bool(result["converged"]),
            "geometry_version": "bench-via-coupon-0.1.0",
            "material_version": "copper-rho20-0.1.0",
            "operating_point_version": "dc-1a-20c-0.1.0",
            "geometry_hash": geometry_hash,
            "settings_json": settings,
            "mesh_json": {
                "mesh_size_mm": coupon.mesh_size_m * 1e3,
                "arc_max_deg": coupon.arc_max_deg,
                "reported_nodes": result["mesh"].get("reported_nodes"),
                "reported_elements": result["mesh"].get("reported_elements"),
                "mesh_note": result["mesh"]["note"],
            },
            "source": "FEMM 4.2 current-flow (csolv) real solve",
            "artifact_dir": str(target_dir),
            "created_at": _ts(),
        }
    )
    if run_status == "PASSED":
        store.add_samples(
            [
                {
                    "sample_id": f"sample-{coupon_id}-kg",
                    "run_id": run_id,
                    "tier": "L2_FEMM_2D",
                    "solver": FEMM_SOLVER_TAG,
                    "target_name": TARGET_NAME,
                    "target_value": float(m["geometry_factor_total"]),
                    "target_unit": TARGET_UNIT,
                    "features_json": features,
                    "params_json": params,
                    "group_id": family,
                    "split": split,
                    "source": "FEMM current-flow real solve + analytical barrel sharing",
                    "created_at": _ts(),
                }
            ]
        )
    return {
        "run_id": run_id,
        "status": run_status,
        "converged": bool(result["converged"]),
        "metrics": m,
        "params": params,
        "features": features,
        "split": split,
        "artifact_dir": str(target_dir),
        "design": design,
    }


def run_initial_femm_dataset(
    store: SimulationStore,
    out_dir: str | Path = "artifacts/data_factory/femm_initial",
    *,
    designs: list[dict[str, Any]] | None = None,
    write_artifacts: bool = True,
) -> list[dict[str, Any]]:
    designs = designs or INITIAL_FEMM_DESIGNS
    results: list[dict[str, Any]] = []
    with FemmSession() as session:
        for d in designs:
            res = run_femm_job(store, d, out_dir=out_dir, split=str(d["split"]), session=session, write_artifacts=write_artifacts)
            results.append(res)
    return results


# ---------------------------------------------------------------------------
# Dowell L1 dataset
# ---------------------------------------------------------------------------


def run_dowell_dataset(
    store: SimulationStore,
    out_dir: str | Path = "artifacts/data_factory/dowell_l1",
    *,
    frequencies_hz: tuple[float, ...] = (100e3, 200e3, 400e3, 1e6),
    thicknesses_m: tuple[float, ...] = (35e-6, 70e-6, 105e-6),
    i_rms_a: float = 10.0,
    width_m: float = 10e-3,
    project_id: str = "BENCHMARK-001",
) -> list[dict[str, Any]]:
    """Run genuine layer-resolved 1-D Dowell-type calculations into the store."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    for seq_name, signs in (("block_PPPPSSSS", [1, 1, 1, 1, -1, -1, -1, -1]), ("interleaved_PSPSPSPS", [1, -1, 1, -1, 1, -1, 1, -1])):
        for t in thicknesses_m:
            for f in frequencies_hz:
                layers = [FoilLayer(layer_id=f"L{i+1}", thickness_m=t, width_m=width_m, current_rms_a=sign * i_rms_a) for i, sign in enumerate(signs)]
                res = foil_layer_sequence_loss(layers, f)
                run_id = f"dowell-{seq_name}-t{int(round(t*1e6))}um-f{int(round(f/1e3))}kHz"
                params = {
                    "sequence": seq_name,
                    "interleaved": 1 if "interleaved" in seq_name else 0,
                    "n_layers": 8,
                    "thickness_um": t * 1e6,
                    "thickness_m": t,
                    "frequency_hz": f,
                    "frequency_khz": f * 1e-3,
                    "i_rms_a": i_rms_a,
                    "width_mm": width_m * 1e3,
                    "current_signs": signs,
                }
                features = {
                    "thickness_um": t * 1e6,
                    "frequency_khz": f * 1e-3,
                    "delta": t / skin_depth(f),
                    "interleaved": 1.0 if "interleaved" in seq_name else 0.0,
                    "n_layers": 8.0,
                    "i_rms_a": i_rms_a,
                    "width_mm": width_m * 1e3,
                }
                settings = {
                    "model": res["model"],
                    "limitations": res["limitations"],
                    "layers": res["layers"],
                    "total_p_dc_w_per_m": res["total_p_dc_w_per_m"],
                    "total_p_ac_w_per_m": res["total_p_ac_w_per_m"],
                }
                store.upsert_run(
                    {
                        "run_id": run_id,
                        "project_id": project_id,
                        "tier": "L1_DOWELL",
                        "solver": DOWELL_SOLVER_TAG,
                        "solver_version": "PM-DOS 0.1.0 classical+layer-resolved Dowell-type 1-D foil",
                        "physics": "1-D foil eddy-current diffusion (sinusoidal); arbitrary layer order",
                        "status": "PASSED",
                        "converged": True,
                        "geometry_version": "dowell-8layer-0.1.0",
                        "material_version": "copper-rho20-0.1.0",
                        "operating_point_version": f"sin-{int(f)}Hz-{i_rms_a}A",
                        "geometry_hash": sha256_obj(params),
                        "settings_json": settings,
                        "mesh_json": {"note": "closed-form / 48-point Gauss-Legendre through-thickness quadrature"},
                        "source": "PM-DOS deterministic L1 calculation (not an external solver)",
                        "artifact_dir": str(out),
                        "created_at": _ts(),
                    }
                )
                store.add_samples(
                    [
                        {
                            "sample_id": f"sample-{run_id}",
                            "run_id": run_id,
                            "tier": "L1_DOWELL",
                            "solver": DOWELL_SOLVER_TAG,
                            "target_name": "f_r_total",
                            "target_value": float(res["f_r_total"]),
                            "target_unit": "1",
                            "features_json": features,
                            "params_json": params,
                            "group_id": seq_name,
                            "split": "UNASSIGNED",
                            "source": "deterministic L1 layer-resolved Dowell-type 1-D model",
                            "created_at": _ts(),
                        }
                    ]
                )
                results.append({"run_id": run_id, "f_r_total": res["f_r_total"], "total_p_ac_w_per_m": res["total_p_ac_w_per_m"], "params": params})
    write_json(out / "dowell_dataset_summary.json", results)
    return results


# ---------------------------------------------------------------------------
# Untouched verification batch (run after model freeze, no refit)
# ---------------------------------------------------------------------------


def verification_designs() -> list[dict[str, Any]]:
    """New geometries in the held-out r3_staggered family, never used for fitting/selection."""
    specs = [
        (2, 1.4, 1.2),
        (3, 1.4, 1.2),
        (4, 1.4, 1.2),
        (4, 1.0, 1.0),
        (2, 1.2, 1.0),
    ]
    out = []
    for j, (n_cols, px, py) in enumerate(specs, start=1):
        out.append(
            {
                "coupon_id": f"verify-r3_staggered-{j}",
                "family": "r3_staggered",
                "split": "VERIFY",
                "n_rows": 3,
                "n_cols": n_cols,
                "pattern": "staggered",
                "pitch_x_mm": px,
                "pitch_y_mm": py,
            }
        )
    return out


def _family_designs(prefix: str, split: str, family: str, specs: list[tuple[int, int, str, float, float]]) -> list[dict[str, Any]]:
    out = []
    for j, (n_rows, n_cols, pattern, px, py) in enumerate(specs, start=1):
        out.append(
            {
                "coupon_id": f"{prefix}-{family}-{j}",
                "family": family,
                "split": split,
                "n_rows": n_rows,
                "n_cols": n_cols,
                "pattern": pattern,
                "pitch_x_mm": px,
                "pitch_y_mm": py,
            }
        )
    return out


def domain_expansion_designs() -> list[dict[str, Any]]:
    """Deliberate FEMM batch to fill training-family feature ranges px=1.4 / py=1.0.

    This is NOT active-learning exploitation: after v002 failed the domain-coverage
    gate on px=1.4 VERIFY points, this batch adds real FEMM data at the *training*
    family boundaries only (no r3_staggered / TEST-family points) so a later model
    can be evaluated on in-domain points.  These samples become FIT after solving.
    """
    specs: list[tuple[int, int, str, float, float]] = [
        # px=1.4, py=1.2 -> d_over_px=0.214, px_over_py=1.167
        (1, 3, "rect", 1.4, 1.2),
        (2, 2, "rect", 1.4, 1.2),
        (2, 3, "rect", 1.4, 1.2),
        (2, 2, "staggered", 1.4, 1.2),
        (2, 3, "staggered", 1.4, 1.2),
        (3, 2, "rect", 1.4, 1.2),
        (3, 3, "rect", 1.4, 1.2),
        # px=1.2, py=1.0 -> d_over_py=0.30, px_over_py=1.2
        (2, 3, "rect", 1.2, 1.0),
        (2, 3, "staggered", 1.2, 1.0),
        (3, 3, "rect", 1.2, 1.0),
    ]
    return [
        {
            "coupon_id": f"expand-{i:02d}",
            "family": f"r{n_rows}_{pattern}",
            "split": "FIT",
            "n_rows": n_rows,
            "n_cols": n_cols,
            "pattern": pattern,
            "pitch_x_mm": px,
            "pitch_y_mm": py,
        }
        for i, (n_rows, n_cols, pattern, px, py) in enumerate(specs, start=1)
    ]


def verification2_designs() -> list[dict[str, Any]]:
    """Second untouched verification set, solved only after the final model is frozen.

    Same held-out family r3_staggered as TEST/VERIFY, but new parameter combinations
    inside the post-expansion training feature box.
    """
    specs = [
        (3, 2, "staggered", 1.0, 1.0),
        # (3, 2, staggered, 1.2, 1.0) was a physical duplicate of VERIFY #5; use a
        # distinct 4-column point at the same pitch pair instead.
        (3, 4, "staggered", 1.2, 1.0),
        (3, 3, "staggered", 1.0, 1.0),
        (3, 3, "staggered", 1.2, 1.0),
        (3, 4, "staggered", 1.0, 1.2),
    ]
    return [
        {
            "coupon_id": f"verify2-r3_staggered-{j}",
            "family": "r3_staggered",
            "split": "VERIFY2",
            "n_rows": nr,
            "n_cols": nc,
            "pattern": pattern,
            "pitch_x_mm": px,
            "pitch_y_mm": py,
        }
        for j, (nr, nc, pattern, px, py) in enumerate(specs, start=1)
    ]


def run_verification_batch(
    store: SimulationStore,
    out_dir: str | Path = "artifacts/data_factory/femm_verify",
    *,
    write_artifacts: bool = True,
    designs: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    results = []
    designs = designs or verification_designs()
    with FemmSession() as session:
        for d in designs:
            res = run_femm_job(store, d, out_dir=out_dir, split=str(d.get("split", "VERIFY")), session=session, write_artifacts=write_artifacts)
            results.append(res)
    return results


def run_domain_expansion_round(
    store: SimulationStore,
    *,
    out_dir: str | Path = "artifacts/data_factory/femm_domain_expansion",
    round_id: str | None = None,
    actor_model: tuple[str, str] = ("via-coupon-kgeom-dc", "v002"),
) -> dict[str, Any]:
    """Solve deliberate boundary-fill coupons with real FEMM and add them to FIT."""
    round_id = round_id or f"DOMAIN-EXP-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    designs = domain_expansion_designs()
    store.add_active_round(
        {
            "round_id": round_id,
            "target_name": TARGET_NAME,
            "model_id": actor_model[0],
            "model_version": actor_model[1],
            "acquisition": "deliberate domain expansion (training-family boundaries px=1.4 / py=1.0; no r3_staggered; not LCB active learning)",
            "budget": len(designs),
            "selected_json": designs,
            "status": "RUNNING",
            "created_at": _ts(),
        }
    )
    results = []
    with FemmSession() as session:
        for d in designs:
            results.append(run_femm_job(store, d, out_dir=out, split="FIT", session=session, write_artifacts=True))
    status = "COMPLETED" if all(r["status"] == "PASSED" for r in results) else "COMPLETED_WITH_FAILURES"
    selected_with_results = []
    for d, r in zip(designs, results):
        item = dict(d)
        item["run_id"] = r["run_id"]
        item["run_status"] = r["status"]
        item["actual_k_geom"] = r.get("metrics", {}).get("geometry_factor_total")
        selected_with_results.append(item)
    store.add_active_round(
        {
            "round_id": round_id,
            "target_name": TARGET_NAME,
            "model_id": actor_model[0],
            "model_version": actor_model[1],
            "acquisition": "deliberate domain expansion (training-family boundaries px=1.4 / py=1.0; no r3_staggered; not LCB active learning)",
            "budget": len(designs),
            "selected_json": selected_with_results,
            "status": status,
            "created_at": _ts(),
        }
    )
    write_json(out / f"{round_id}_results.json", {"round_id": round_id, "status": status, "designs": designs, "results": results})
    return {"round_id": round_id, "status": status, "results": results}


# ---------------------------------------------------------------------------
# Active-learning round: select -> real FEMM -> store
# ---------------------------------------------------------------------------


def run_active_round(
    store: SimulationStore,
    *,
    model_id: str,
    version: str,
    budget: int = 6,
    out_dir: str | Path = "artifacts/data_factory/femm_active",
    round_id: str | None = None,
    beta: float = 1.0,
) -> dict[str, Any]:
    selection = select_active_batch(store, model_id, version, budget=budget, beta=beta)
    round_id = round_id or f"AL-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / f"{round_id}_selection.json", selection)
    store.add_active_round(
        {
            "round_id": round_id,
            "target_name": selection["target_name"],
            "model_id": model_id,
            "model_version": version,
            "acquisition": selection["policy"],
            "budget": budget,
            "selected_json": selection["selected"],
            "status": "RUNNING",
            "created_at": _ts(),
        }
    )
    results: list[dict[str, Any]] = []
    with FemmSession() as session:
        for i, s in enumerate(selection["selected"], start=1):
            design = dict(s["design"])
            design["coupon_id"] = f"{round_id}-{i:02d}"
            res = run_femm_job(store, design, out_dir=out, split="FIT", session=session, write_artifacts=True)
            res["selection_reason"] = s["selection_reason"]
            res["predicted_k"] = s["predicted_k"]
            res["uncertainty_std"] = s["uncertainty_std"]
            results.append(res)
    status = "COMPLETED" if all(r["status"] == "PASSED" for r in results) else "COMPLETED_WITH_FAILURES"
    # update round record
    selected_with_results = []
    for s, r in zip(selection["selected"], results):
        item = {k: v for k, v in s.items() if k != "design"}
        item["design"] = s["design"]
        item["run_id"] = r["run_id"]
        item["run_status"] = r["status"]
        selected_with_results.append(item)
    store.add_active_round(
        {
            "round_id": round_id,
            "target_name": selection["target_name"],
            "model_id": model_id,
            "model_version": version,
            "acquisition": selection["policy"],
            "budget": budget,
            "selected_json": selected_with_results,
            "status": status,
            "created_at": _ts(),
        }
    )
    write_json(out / f"{round_id}_results.json", {"round_id": round_id, "status": status, "selection": selection, "results": results})
    return {"round_id": round_id, "status": status, "selection": selection, "results": results}
