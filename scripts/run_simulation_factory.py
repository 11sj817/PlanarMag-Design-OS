#!/usr/bin/env python
"""Build the real V0.1 Simulation Data Factory loop (optimized revision).

Steps:
  1. deterministic Dowell L1 batch (24 runs),
  2. real FEMM current-flow initial sweep (20 coupons: 12 FIT / 4 VAL / 4 held-out-family TEST),
  3. train model v001 and evaluate on the held-out TEST family,
  4. active-learning round 1 (v001 -> 6 real FEMM coupons -> FIT), retrain v002,
  5. first verification batch VERIFY (5 real FEMM coupons) -> v002 fails the strict
     domain-coverage gate because 4/5 points have d/pitch beyond the v002 training range,
  6. deliberate domain-expansion batch (10 real FEMM coupons on training-family
     boundaries px=1.4 / py=1.0; no TEST-family point) -> FIT; retrain v003,
  7. untouched VERIFY2 batch (5 new r3_staggered points inside the expanded feature box)
     -> frozen evaluation of v003 and v002; release v003 only if TEST + VERIFY2
     accuracy AND 100% domain-coverage gates pass.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import write_json
from planarmag.experiments.archive import archive_factory_state
from planarmag.experiments.factory import (
    run_active_round,
    run_domain_expansion_round,
    run_dowell_dataset,
    run_initial_femm_dataset,
    run_verification_batch,
    verification2_designs,
    verification_designs,
)
from planarmag.experiments.layout_optimization import run_n20_layout_scan
from planarmag.solvers.femm.adapter import FemmViaCoupon, run_mesh_convergence
from planarmag.experiments.fitting import (
    MODEL_ID,
    evaluate_frozen_model,
    release_research_model,
    train_model_version,
)
from planarmag.experiments.store import SimulationStore


def _model_brief(m: dict | None) -> dict | None:
    if m is None:
        return None
    return {k: m[k] for k in ("model_id", "version", "selected_model_type", "selected_alpha", "artifact_dir", "train_metrics", "validation_metrics_selection", "test_metrics", "data_hash")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true", help="rebuild project-owned DB and data_factory outputs (previous state is archived by default)")
    ap.add_argument("--budget", type=int, default=6)
    ap.add_argument("--skip-active", action="store_true")
    archive_group = ap.add_mutually_exclusive_group()
    archive_group.add_argument(
        "--keep-archive",
        dest="archive",
        action="store_true",
        default=True,
        help="with --fresh, archive existing DB/model/data_factory outputs to artifacts/archive/ before rebuilding (default)",
    )
    archive_group.add_argument(
        "--no-archive",
        dest="archive",
        action="store_false",
        help="with --fresh, delete existing outputs WITHOUT archiving them (destroys previous evidence; not recommended)",
    )
    args = ap.parse_args()

    db_path = ROOT / "databases" / "simulation_factory.sqlite"
    out_root = ROOT / "artifacts" / "data_factory"
    models_root = ROOT / "artifacts" / "models"
    if args.fresh:
        fresh_paths = [
            db_path,
            out_root / "dowell_l1",
            out_root / "femm_initial",
            out_root / "femm_active",
            out_root / "femm_verify",
            out_root / "femm_domain_expansion",
            out_root / "femm_verify2",
            out_root / "femm_mesh_convergence",
            out_root / "femm_layout_n20",
            out_root / "data_factory_summary.json",
            out_root / "model_versions.json",
            models_root / MODEL_ID,
        ]
        if args.archive:
            archive_dir = archive_factory_state(ROOT, fresh_paths, reason="fresh")
            print(f"[archive] Previous factory state archived to {archive_dir}")
            print(f"[archive] Manifest: {archive_dir / 'archive_manifest.json'}")
        else:
            print("[archive] --no-archive set: previous factory state will be deleted WITHOUT archiving")
        for p in fresh_paths:
            if p.is_file():
                p.unlink()
            elif p.is_dir():
                shutil.rmtree(p)

    store = SimulationStore(db_path)
    t0 = time.time()
    print("[1/8] Dowell L1 dataset ...")
    dowell = run_dowell_dataset(store, out_root / "dowell_l1")
    print(f"      {len(dowell)} Dowell runs")

    print("[2/8] FEMM current-flow initial sweep ...")
    initial = run_initial_femm_dataset(store, out_root / "femm_initial")
    n_ok = sum(1 for r in initial if r["status"] == "PASSED")
    print(f"      {n_ok}/{len(initial)} FEMM coupons PASSED in {time.time()-t0:.1f}s")

    print("[3/8] Train model v001 ...")
    v1 = train_model_version(store, artifact_root=models_root, notes="Initial FEMM DC via-array sweep; grouped split with held-out r3_staggered TEST family.")
    print("      v001:", v1["selected_model_type"], "test R2", round(v1["test_metrics"]["r2"], 4), "MAPE", round(v1["test_metrics"]["mape_pct"], 3))

    active = None
    v2 = None
    verify_a_metrics = None
    rel_v2 = None
    if not args.skip_active:
        print("[4/8] Active-learning round 1 (real FEMM) ...")
        active = run_active_round(store, model_id=MODEL_ID, version=v1["version"], budget=args.budget, out_dir=out_root / "femm_active")
        print(f"      round {active['round_id']} status={active['status']} selected={len(active['results'])}")
        v2 = train_model_version(store, artifact_root=models_root, notes="After active-learning round 1 (real FEMM data added to FIT).")
        print("      v002:", v2["selected_model_type"], "test R2", round(v2["test_metrics"]["r2"], 4), "MAPE", round(v2["test_metrics"]["mape_pct"], 3))

        print("[5/8] VERIFY batch A + strict gate on v002 ...")
        verify_a = run_verification_batch(store, out_root / "femm_verify", designs=verification_designs())
        ev_v2_a = evaluate_frozen_model(store, MODEL_ID, v2["version"], split="VERIFY")
        verify_a_metrics = ev_v2_a["metrics"]
        rel_v2 = release_research_model(store, MODEL_ID, v2["version"], reason="v002 after active round 1", verify_split="verify")
        print(f"      VERIFY in-domain {ev_v2_a['n_in_domain']}/{ev_v2_a['n_in_domain']+ev_v2_a['n_out_of_domain']}; R2={ev_v2_a['metrics']['r2']:.4f}; gate={rel_v2['released']} reason_domain_ok={rel_v2['gate'].get('verify_domain_ok')}")
    else:
        print("[4-5/8] Active learning skipped by --skip-active")

    print("[6/8] Deliberate domain-expansion batch (real FEMM) + train v003 ...")
    expansion = run_domain_expansion_round(store, out_dir=out_root / "femm_domain_expansion")
    print(f"      expansion status={expansion['status']} solved={len(expansion['results'])}")
    v3 = train_model_version(store, artifact_root=models_root, notes="After active round 6 points + deliberate domain-expansion 10 points; GPR kernel regularized; strict domain-coverage gate.")
    print("      v003:", v3["selected_model_type"], "test R2", round(v3["test_metrics"]["r2"], 4), "MAPE", round(v3["test_metrics"]["mape_pct"], 3))

    print("[7/8] Untouched VERIFY2 batch (real FEMM) + frozen evaluations ...")
    verify2 = run_verification_batch(store, out_root / "femm_verify2", designs=verification2_designs())
    ev_v3_b = evaluate_frozen_model(store, MODEL_ID, v3["version"], split="VERIFY2")
    ev_v3_a = evaluate_frozen_model(store, MODEL_ID, v3["version"], split="VERIFY")
    ev_v2_b = evaluate_frozen_model(store, MODEL_ID, v2["version"], split="VERIFY2") if v2 is not None else None
    print(f"      v003 VERIFY2 in-domain {ev_v3_b['n_in_domain']}/{ev_v3_b['n_in_domain']+ev_v3_b['n_out_of_domain']}; R2={ev_v3_b['metrics']['r2']:.4f}; MAPE={ev_v3_b['metrics']['mape_pct']:.3f}%")
    rel_v3 = release_research_model(store, MODEL_ID, v3["version"], reason="v003 after domain expansion; strict TEST + untouched VERIFY2 accuracy & domain-coverage gates", verify_split="verify2", min_domain_coverage=1.0)
    print("      v003 final gate:", rel_v3["released"], rel_v3["gate"]["splits"], "domain_ok", rel_v3["gate"].get("verify_domain_ok"))

    print("[8/9] FEMM mesh-convergence study + N=20 layout optimization (real FEMM DC 2-D) ...")
    mesh_coupon = FemmViaCoupon("meshconv-r3c3", 3, 3, 1.2e-3, 1.2e-3, 0.30e-3, 25e-6, 1.6e-3, mesh_size_m=0.15e-3)
    mesh_conv = run_mesh_convergence(mesh_coupon, out_root / "femm_mesh_convergence", mesh_sizes_m=(0.40e-3, 0.25e-3, 0.15e-3, 0.10e-3), rel_tol=0.02)
    print(f"      mesh_converged={mesh_conv['mesh_converged']} change(K_geom)={mesh_conv['relative_change_two_finest']['geometry_factor_total']*100:.3f}%")
    layout = run_n20_layout_scan(store, out_root / "femm_layout_n20")
    print(f"      layout scan {layout['n_passed']}/{layout['n_candidates']} PASSED; best={layout['best']['coupon_id'] if layout['best'] else None} K_geom={layout['best']['geometry_factor_total']:.4f}" if layout["best"] else "      layout scan: no valid layout")

    print("[9/9] Writing summary ...")
    def _verify_summary(ev: dict | None) -> dict | None:
        if ev is None:
            return None
        return {k: ev[k] for k in ("split", "metrics", "domain_coverage", "n_in_domain", "n_out_of_domain", "all_in_domain")}

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "db_path": str(db_path),
        "db_summary": store.summary(),
        "dowell_runs": len(dowell),
        "femm_initial": {"n": len(initial), "passed": n_ok, "results": [{k: r.get(k) for k in ("run_id", "status", "converged", "split", "artifact_dir")} for r in initial]},
        "model_v1": _model_brief(v1),
        "model_v1_test_metrics": v1["test_metrics"],
        "active_round": None if active is None else {
            "round_id": active["round_id"],
            "status": active["status"],
            "pool_size": active["selection"]["pool_size"],
            "eligible_in_domain": active["selection"]["eligible_in_domain"],
            "excluded_out_of_domain": active["selection"]["excluded_out_of_domain"],
            "selected": [
                {"design": r["design"], "selection_reason": r["selection_reason"], "predicted_k": r["predicted_k"], "uncertainty_std": r["uncertainty_std"], "run_id": r["run_id"], "run_status": r["status"], "actual_k_geom": r.get("metrics", {}).get("geometry_factor_total")}
                for r in active["results"]
            ],
        },
        "model_v2": _model_brief(v2),
        "verify_a_v2": _verify_summary(evaluate_frozen_model(store, MODEL_ID, v2["version"], split="VERIFY")) if v2 is not None else None,
        "release_v2": rel_v2,
        "domain_expansion": {
            "round_id": expansion["round_id"],
            "status": expansion["status"],
            "n": len(expansion["results"]),
            "passed": sum(1 for r in expansion["results"] if r["status"] == "PASSED"),
            "points": [{"run_id": r["run_id"], "status": r["status"], "design": r["design"], "actual_k_geom": r.get("metrics", {}).get("geometry_factor_total")} for r in expansion["results"]],
        },
        "model_v3": _model_brief(v3),
        "verification_batch_2": {"n": len(verify2), "passed": sum(1 for r in verify2 if r["status"] == "PASSED"), "results": [{k: r.get(k) for k in ("run_id", "status", "converged", "split", "artifact_dir")} for r in verify2]},
        "verify2_v3": _verify_summary(ev_v3_b),
        "verify_a_v3": _verify_summary(ev_v3_a),
        "verify2_v2": _verify_summary(ev_v2_b),
        "release_final": rel_v3,
        "mesh_convergence": mesh_conv,
        "layout_scan_n20": {
            "n_candidates": layout["n_candidates"],
            "n_passed": layout["n_passed"],
            "best": layout["best"],
            "ranking": layout["ranking"],
            "scope": layout["scope"],
            "fixed": layout["fixed"],
        },
        "models": store.list_models(model_id=MODEL_ID),
    }
    write_json(out_root / "data_factory_summary.json", summary)
    write_json(out_root / "model_versions.json", store.list_models(model_id=MODEL_ID))
    print("      Wrote", out_root / "data_factory_summary.json")
    print(json.dumps(store.summary(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
