#!/usr/bin/env python
"""Build the real V0.1 Simulation Data Factory loop.

Steps:
  1. deterministic Dowell L1 batch (24 runs),
  2. real FEMM current-flow initial sweep (20 coupons: 12 FIT / 4 VAL / 4 held-out-family TEST),
  3. train candidate model v001 and evaluate on independent TEST family,
  4. active-learning batch (6 new in-domain candidates) -> real FEMM -> FIT,
  5. retrain v002; run a NEW untouched VERIFY family batch (5 real FEMM coupons) and evaluate the frozen model,
  6. apply the research release gate requiring BOTH the TEST and VERIFY splits to pass.
     Passing remains a research-surrogate status, never manufacturing release.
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
from planarmag.experiments.factory import (
    run_active_round,
    run_dowell_dataset,
    run_initial_femm_dataset,
    run_verification_batch,
)
from planarmag.experiments.fitting import (
    MODEL_ID,
    evaluate_frozen_model,
    release_research_model,
    train_model_version,
)
from planarmag.experiments.store import SimulationStore


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true", help="rebuild project-owned DB and data_factory outputs")
    ap.add_argument("--budget", type=int, default=6)
    ap.add_argument("--skip-active", action="store_true")
    ap.add_argument("--skip-verify", action="store_true")
    args = ap.parse_args()

    db_path = ROOT / "databases" / "simulation_factory.sqlite"
    out_root = ROOT / "artifacts" / "data_factory"
    models_root = ROOT / "artifacts" / "models"
    if args.fresh:
        for p in [
            db_path,
            out_root / "dowell_l1",
            out_root / "femm_initial",
            out_root / "femm_active",
            out_root / "femm_verify",
            out_root / "data_factory_summary.json",
            out_root / "model_versions.json",
            models_root / MODEL_ID,
        ]:
            if p.is_file():
                p.unlink()
            elif p.is_dir():
                shutil.rmtree(p)

    store = SimulationStore(db_path)
    t0 = time.time()
    print("[1/7] Dowell L1 dataset ...")
    dowell = run_dowell_dataset(store, out_root / "dowell_l1")
    print(f"      {len(dowell)} Dowell runs")

    print("[2/7] FEMM current-flow initial sweep ...")
    initial = run_initial_femm_dataset(store, out_root / "femm_initial")
    n_ok = sum(1 for r in initial if r["status"] == "PASSED")
    print(f"      {n_ok}/{len(initial)} FEMM coupons PASSED in {time.time()-t0:.1f}s")
    if n_ok != len(initial):
        print("      WARNING: some FEMM jobs failed; inspect results before training")

    print("[3/7] Train model v001 ...")
    v1 = train_model_version(
        store,
        artifact_root=models_root,
        notes="Initial FEMM DC via-array sweep; grouped split with held-out r3_staggered TEST family.",
    )
    print(
        "      v001 selected:",
        v1["selected_model_type"],
        "val rmse",
        round(v1["validation_metrics_selection"]["rmse"], 5),
        "test R2",
        round(v1["test_metrics"]["r2"], 4),
    )

    active = None
    v2 = None
    verification = None
    rel1 = rel2 = None
    v1_verify = None
    if not args.skip_active:
        print("[4/7] Active-learning batch (real FEMM) ...")
        active = run_active_round(
            store, model_id=MODEL_ID, version=v1["version"], budget=args.budget, out_dir=out_root / "femm_active"
        )
        print(f"      round {active['round_id']} status={active['status']} selected={len(active['results'])}")
        print("[5/7] Retrain v002 ...")
        v2 = train_model_version(
            store,
            artifact_root=models_root,
            notes="After active-learning batch (real FEMM data added to FIT).",
        )
        print(
            "      v002 selected:",
            v2["selected_model_type"],
            "val rmse",
            round(v2["validation_metrics_selection"]["rmse"], 5),
            "test R2",
            round(v2["test_metrics"]["r2"], 4),
        )
    else:
        print("[4-5/7] Active-learning skipped by --skip-active")

    if not args.skip_verify:
        print("[6/7] Untouched verification batch (real FEMM) + frozen evaluation ...")
        verification = run_verification_batch(store, out_root / "femm_verify")
        print(f"      {sum(1 for r in verification if r['status']=='PASSED')}/{len(verification)} verification coupons PASSED")
        target_version = v2["version"] if v2 is not None else v1["version"]
        verify_eval = evaluate_frozen_model(store, MODEL_ID, target_version, split="VERIFY")
        print(
            "      frozen",
            target_version,
            "VERIFY R2",
            round(verify_eval["metrics"]["r2"], 4),
            "MAPE",
            round(verify_eval["metrics"]["mape_pct"], 3),
            "max rel %",
            round(verify_eval["metrics"]["max_abs_rel_error_pct"], 3),
        )
        if v2 is not None:
            v1_verify = evaluate_frozen_model(store, MODEL_ID, v1["version"], split="VERIFY")
        rel2 = release_research_model(store, MODEL_ID, target_version, reason="after active-learning retrain; TEST + untouched VERIFY gates")
        print("      final release gate:", rel2["gate"]["pass"], rel2["gate"]["splits"])
    else:
        print("[6/7] Verification batch skipped by --skip-verify")

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "db_path": str(db_path),
        "db_summary": store.summary(),
        "dowell_runs": len(dowell),
        "femm_initial": {
            "n": len(initial),
            "passed": n_ok,
            "results": [{k: r.get(k) for k in ("run_id", "status", "converged", "split", "artifact_dir")} for r in initial],
        },
        "model_v1": {k: v1[k] for k in ("model_id", "version", "selected_model_type", "selected_alpha", "artifact_dir", "train_metrics", "validation_metrics_selection", "test_metrics", "data_hash")},
        "model_v1_verify": None if v1_verify is None else v1_verify["metrics"],
        "active_round": None
        if active is None
        else {
            "round_id": active["round_id"],
            "status": active["status"],
            "pool_size": active["selection"]["pool_size"],
            "eligible_in_domain": active["selection"]["eligible_in_domain"],
            "excluded_out_of_domain": active["selection"]["excluded_out_of_domain"],
            "selected": [
                {
                    "design": r["design"],
                    "selection_reason": r["selection_reason"],
                    "predicted_k": r["predicted_k"],
                    "uncertainty_std": r["uncertainty_std"],
                    "run_id": r["run_id"],
                    "run_status": r["status"],
                    "actual_k_geom": r.get("metrics", {}).get("geometry_factor_total"),
                    "uncertainty_std_actual": r.get("metrics", {}).get("uncertainty_std_actual"),
                }
                for r in active["results"]
            ],
        },
        "model_v2": None
        if v2 is None
        else {k: v2[k] for k in ("model_id", "version", "selected_model_type", "selected_alpha", "artifact_dir", "train_metrics", "validation_metrics_selection", "test_metrics", "data_hash")},
        "verification_batch": None
        if verification is None
        else {
            "n": len(verification),
            "passed": sum(1 for r in verification if r["status"] == "PASSED"),
            "results": [{k: r.get(k) for k in ("run_id", "status", "converged", "split", "artifact_dir")} for r in verification],
        },
        "release_final": rel2,
        "models": store.list_models(model_id=MODEL_ID),
    }
    write_json(out_root / "data_factory_summary.json", summary)
    write_json(out_root / "model_versions.json", store.list_models(model_id=MODEL_ID))
    print("[7/7] Wrote", out_root / "data_factory_summary.json")
    print(json.dumps(store.summary(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
