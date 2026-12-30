"""Evidence-gated active learning for Studio.

The DC replay masks historical acquisition labels, queries one archived real solve
at a time, and leaves the final model frozen for family holdout evaluation. AC
winding samples have a separate readback gate and never join the DC target.

    python -m planarmag.studio.active_learning --out artifacts/v1_studio/learning
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Any
from uuid import uuid4

from planarmag.analytical.conductor import copper_resistivity
from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.core.io import sha256_file, sha256_obj, write_json
from planarmag.experiments.features import (
    FEATURE_NAMES,
    TARGET_NAME,
    coupon_params_dict,
    family_id,
    feature_vector,
    ideal_total_dc_resistance_ohm,
    params_to_features,
    physical_design_hash,
)
from planarmag.solvers.femm.adapter import FemmViaCoupon

ROOT = Path(__file__).resolve().parents[3]
HOLDOUTS = ("TEST", "VERIFY", "VERIFY2")
SCOPE = "L2_FEMM_2D_DC_FIXED_0V"
DC_TOL = 1e-6


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _positive(value: Any) -> bool:
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def _raw_files(result: dict) -> tuple[dict, list[dict]]:
    """Open fixed filenames only, bind input, both meshes and native data to one run."""
    names = {"case.json"} | {f"{level}.{suffix}" for level in ("coarse", "fine")
                              for suffix in ("json", "fem", "ans")}
    files = {row["path"]: row for row in result["raw_files"]}
    _require(len(files) == len(result["raw_files"]) and names <= files.keys(), "missing or repeated raw file")
    raw = Path(result["raw_dir"]).resolve(strict=True)
    documents, native = {}, {}
    for name in sorted(names):
        path = raw / name
        _require(path.resolve(strict=True).parent == raw and path.is_file(), "invalid raw file location")
        data = path.read_bytes()
        record = files[name]
        _require(0 < len(data) == record["bytes"] and hashlib.sha256(data).hexdigest() == record["sha256"],
                 f"raw file mismatch: {name}")
        if name.endswith(".json"):
            documents[name] = json.loads(data)
        else:
            native[name] = data
    for level in ("coarse", "fine"):
        header, marker, body = native[level + ".ans"].partition(b"[Solution]")
        _require(marker and header.rstrip() == native[level + ".fem"].rstrip(), f"unpaired model: {level}")
        lines = body.strip().splitlines()
        mesh = documents[level + ".json"]
        _require(int(lines[0]) == mesh["nodes"] and int(lines[mesh["nodes"] + 1]) == mesh["elements"]
                 and len(lines) >= mesh["nodes"] + mesh["elements"] + 2, f"native mesh mismatch: {level}")
    return documents["case.json"], [documents["coarse.json"], documents["fine.json"]]


def winding_sample(result: dict, *, geometry_hash: str, input_hash: str) -> dict:
    """Accept an AC research observation only after rechecking a caller-bound design."""
    receipt = {"ok": False, "status": "REJECTED", "sample": None, "hardware": "NOT_RELEASED",
               "may_enter_l2_dc_training": False, "use_for_design": False}
    try:
        _require(isinstance(result, dict) and result.get("status") == "VERIFIED_LIVE_AC"
                 and result.get("ok") is True and result.get("eligible_for_rerank") is True
                 and result.get("executed") is True and result.get("solver_invoked") is True
                 and result["validation"]["passed"] is True, "verified AC solve required")
        _require(result["model_scope"] == "2D_AC_EDDY_CURRENT" and result["is_ac_research_probe"] is True
                 and result["is_l2_dc_target"] is False and result["may_enter_l2_dc_training"] is False
                 and result["hardware"] == "NOT_RELEASED", "scope mismatch")
        _require(geometry_hash == result["geometry_hash"] and input_hash == result["input_hash"]
                 and len(geometry_hash) == len(input_hash) == 64, "design or input mismatch")
        case, meshes = _raw_files(result)
        from .femm_runner import case_input_hash, validate_case
        from .winding_ac import validate_readback

        validate_case(case)
        _require(case_input_hash(case) == case["input_hash"] == input_hash and case == result["case_spec"]
                 and case["ac"]["model"] == "winding_section" and case["ac"]["geometry_hash"] == geometry_hash
                 and case["frequency_hz"] == result["frequency_hz"] and case["tier"] == result["tier"],
                 "saved case differs from requested winding")
        _require(meshes == result["meshes"] and all(m["input_hash"] == input_hash for m in meshes),
                 "saved meshes differ from result")
        validation = validate_readback(case, meshes)
        _require(validation["passed"] is True and validation == result["validation"],
                 "independent mesh or physical checks failed")
        for key in ("copper_loss_w", "dc_loss_w"):
            _require(_positive(result[key]) and result[key] == meshes[-1][key], f"invalid {key}")
        sample = {
            "sample_id": f"ac-winding-{input_hash}", "tier": case["tier"], "model_scope": result["model_scope"],
            "geometry_hash": geometry_hash, "input_hash": input_hash, "frequency_hz": case["frequency_hz"],
            "target_name": "winding_copper_loss_2d", "target_unit": "W", "target_value": result["copper_loss_w"],
            "dc_loss_w": result["dc_loss_w"], "validation": validation, "solver": case["solver"],
            "run_id": result["run_id"], "case_spec": case,
            "raw_dir": str(result["raw_dir"]), "raw_files": result["raw_files"], "may_enter_l2_dc_training": False,
        }
        json.dumps(sample, allow_nan=False)
        return {**receipt, "ok": True, "status": "AC_RESEARCH_SAMPLE_ACCEPTED", "sample": sample}
    except (KeyError, ValueError, TypeError, OSError, ArithmeticError, IndexError, ImportError) as exc:
        return {**receipt, "reason": str(exc)}


def _native_label(fec: bytes, anc: bytes, coupon: FemmViaCoupon, report: dict, params: dict) -> dict:
    """Reconstruct K from native DC port VI and each barrel I²R, independent of stored K."""
    _require(fec and anc.startswith(fec), "FEMM input does not match solution header")
    header, marker, body = anc.partition(b"[Solution]")
    _require(bool(marker), "missing current-flow solution")
    settings = {k.strip(): v.strip() for part in header.splitlines() if part.startswith(b"[")
                for k, _, v in [part.partition(b"=")]}
    _require(float(settings[b"[Frequency]"]) == 0 and settings[b"[ProblemType]"] == b"planar"
             and settings[b"[LengthUnits]"] == b"millimeters"
             and math.isclose(float(settings[b"[Depth]"]), coupon.copper_thickness_m * 1e3),
             "wrong FEMM units, depth or physics")
    rows = body.strip().splitlines()
    nodes, elements = report["mesh"]["reported_nodes"], report["mesh"]["reported_elements"]
    count = coupon.n_rows * coupon.n_cols
    _require(nodes == int(rows[0]) > 0 and elements == int(rows[nodes + 1]) > 0
             and int(rows[nodes + elements + 2]) == count + 1 and len(rows) == nodes + elements + count + 4,
             "mesh or terminal count mismatch")
    ports = [tuple(map(float, row.split())) for row in rows[-count - 1:]]
    _require(all(len(row) == 4 and row[1] == row[3] == 0 for row in ports), "expected real DC terminals")
    voltage, _, current, _ = ports[0]
    currents = [-row[2] for row in ports[1:]]
    _require(current > 0 and voltage > 0 and math.isclose(current, coupon.total_current_a, rel_tol=DC_TOL)
             and all(row[0] == 0 and row[2] < 0 for row in ports[1:]), "inlet or fixed-zero return mismatch")
    _require(all(math.isclose(a, b, rel_tol=DC_TOL) for a, b in zip(currents, report["via_currents_a"], strict=True)),
             "per-via current mismatch")
    kcl = abs(math.fsum(currents) / current - 1)
    sheet_w = voltage * current
    power_rel = abs(sheet_w / report["metrics"]["p_sheet_w"] - 1)
    _require(kcl <= DC_TOL and power_rel <= DC_TOL, "current or power imbalance")
    rho = copper_resistivity(coupon.temp_c, coupon.rho_ohm_m)
    t = coupon.plating_thickness_m
    barrel_r = rho * coupon.barrel_length_m / (math.pi * t * (coupon.finished_diameter_m + t))
    barrel_w = barrel_r * math.fsum(i * i for i in currents)
    k = (sheet_w + barrel_w) / (current * current * ideal_total_dc_resistance_ohm(params))
    _require(_positive(k), "invalid native target")
    return {"kcl_rel": kcl, "power_rel": power_rel, "recomputed_k": k, "nodes": nodes, "elements": elements}


def _load_dc_sample(root: Path, row: sqlite3.Row) -> dict:
    _require(row["tier"] == row["run_tier"] == "L2_FEMM_2D"
             and row["solver"] == row["run_solver"] == "FEMM_CURRENT_FLOW"
             and row["target_unit"] == "1" and row["status"] == "PASSED" and row["converged"] == 1,
             "verified L2 FEMM current flow required")
    params = json.loads(row["params_json"])
    details = json.loads(row["settings_json"])
    coupon = FemmViaCoupon(**details["coupon"])
    native = coupon_params_dict(coupon) | {"temp_c": coupon.temp_c}
    digest = physical_design_hash(params)
    _require(sha256_obj(details["coupon"]) == row["geometry_hash"] and digest == physical_design_hash(native)
             and native["n_vias"] == params["n_vias"] and coupon.rho_ohm_m == COPPER_RHO_20_OHM_M
             and json.loads(row["features_json"]) == params_to_features(params), "geometry or feature mismatch")
    _require(row["group_id"] == family_id(params) == params["family"], "inconsistent geometry family")
    # Saved paths may point at an earlier checkout. Use only the expected archive-relative suffix.
    parent = PureWindowsPath(row["artifact_dir"])
    _require(len(parent.parts) >= 4 and parent.parts[-4:-2] == ("artifacts", "data_factory")
             and parent.name == coupon.coupon_id and row["run_id"] == f"femm-{coupon.coupon_id}",
             "unexpected artifact directory or run")
    archive = (root / "artifacts" / "data_factory").resolve(strict=True)
    folder = archive.joinpath(*parent.parts[-2:]).resolve(strict=True)
    _require(folder.is_relative_to(archive), "artifact outside data factory")
    raw, hashes = {}, {}
    for suffix in ("fec", "anc", "json"):
        path = folder / f"{coupon.coupon_id}.{suffix}"
        _require(path.resolve(strict=True).parent == folder, "artifact path mismatch")
        raw[suffix] = path.read_bytes()
        hashes[suffix] = hashlib.sha256(raw[suffix]).hexdigest()
    report = json.loads(raw["json"])
    artifacts = details["artifacts"]
    _require(report["status"] == "PASSED" and report["converged"] is True and report["tier"] == row["tier"]
             and report["solver_version"] == row["solver_version"] and report["coupon"] == details["coupon"]
             and report["settings"] == details["femm_settings"] and report["settings"]["frequency_hz"] == 0
             and report["geometry"] == coupon.layout_mm() and report["metrics"] == details["metrics"]
             and report["via_currents_a"] == details["via_currents_a"] and report["artifacts"] == artifacts,
             "solver report differs from database")
    _require(hashes["fec"] == artifacts["femm_input_sha256"] and hashes["anc"] == artifacts["femm_solution_sha256"],
             "native file hash mismatch")
    checks = _native_label(raw["fec"], raw["anc"], coupon, report, params)
    target = row["target_value"]
    _require(_positive(target) and target == report["metrics"][TARGET_NAME]
             and math.isclose(target, checks["recomputed_k"], rel_tol=DC_TOL), "target mismatch")
    return {
        "sample_id": row["sample_id"], "run_id": row["run_id"], "split": row["split"],
        "family": row["group_id"], "params": params, "physical_design_hash": digest,
        "target_value": target, "validation": checks, "artifact_dir": folder.relative_to(root).as_posix(),
        "sha256": hashes, "geometry_hash": row["geometry_hash"], "solver_version": row["solver_version"],
        "geometry_version": row["geometry_version"], "material_version": row["material_version"],
        "operating_point_version": row["operating_point_version"],
    }


def _audit(root: Path) -> dict:
    db = root / "databases" / "simulation_factory.sqlite"
    source_hash = sha256_file(db)
    accepted, rejected, excluded = [], [], []
    query = """
        SELECT s.*, r.tier AS run_tier, r.solver AS run_solver, r.solver_version, r.geometry_hash,
               r.geometry_version, r.material_version, r.operating_point_version,
               r.status, r.converged, r.settings_json, r.artifact_dir
          FROM samples AS s LEFT JOIN runs AS r ON s.run_id = r.run_id
         WHERE s.target_name = ? ORDER BY s.sample_id
    """
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as source:
        source.row_factory = sqlite3.Row
        for row in source.execute(query, (TARGET_NAME,)):
            if row["split"] == "LAYOUT_SCAN":
                excluded.append({"sample_id": row["sample_id"], "reason": "LAYOUT_SCAN"})
                continue
            try:
                accepted.append(_load_dc_sample(root, row))
            except (OSError, ValueError, TypeError, ArithmeticError, KeyError, IndexError) as exc:
                rejected.append({"sample_id": row["sample_id"], "reason": str(exc)})
    _require(sha256_file(db) == source_hash, "source database changed during audit")
    return {"database": db.relative_to(root).as_posix(), "database_sha256": source_hash,
            "relative_tolerance": DC_TOL, "accepted": accepted, "rejected": rejected, "excluded": excluded}


def _signature(params: dict) -> str:
    # A single row has neither a lateral stagger nor a physical Y pitch.
    if params["n_rows"] == 1:
        params = dict(params, pattern="rect", pitch_y_mm=0)
    return physical_design_hash(params)


def _split(rows: list[dict]) -> tuple[list, dict, dict]:
    """Pool labels stay in an oracle separate from acquisition features."""
    from planarmag.experiments.active_learning import HELDOUT_PARAM_FLAGS

    training, oracle, held = [], {}, {key: [] for key in HOLDOUTS}
    seen = set()
    for row in rows:
        params = row["params"]
        signature = _signature(params)
        _require(signature not in seen, f"duplicate physical design: {row['sample_id']}")
        seen.add(signature)
        split = row["split"]
        if split in held:
            held[split].append(row)
            continue
        _require(split in ("FIT", "VAL") and not any(params.get(k) for k in HELDOUT_PARAM_FLAGS),
                 f"unrecognized or protected split: {row['sample_id']}")
        if split == "FIT" and row["run_id"].startswith("femm-AL-"):
            oracle[row["sample_id"]] = row
        else:
            training.append(row)
    holdout_groups = {r["family"] for group in held.values() for r in group}
    train_groups = {r["family"] for r in training}
    _require(training and oracle and all(held.values()), "missing seed, active pool or evaluation split")
    _require(holdout_groups.isdisjoint(train_groups) and all(r["family"] in train_groups for r in oracle.values()),
             "held-out family leakage or detached active family")
    return training, oracle, held


def _domain(train: list[dict], designs: list[dict]) -> dict:
    from planarmag.experiments.domain import evaluate_domain

    training = [row["params"] for row in train]
    return evaluate_domain([feature_vector(p) for p in training], FEATURE_NAMES,
                           [feature_vector(p) for p in designs], train_params=training, query_params=designs)


def _acquire(model: Any, train: list[dict], pool: dict[str, dict]) -> dict:
    """Maximum uncertainty for the next solver call. Only physical inputs reach this function."""
    from planarmag.experiments.models import predict_with_std

    if not pool:
        return {"selected": None, "eligible": 0, "fallback_ids": []}
    mask = _domain(train, list(pool.values()))["in_domain"]
    eligible = [key for key, valid in zip(pool, mask, strict=True) if valid]
    fallback = [key for key, valid in zip(pool, mask, strict=True) if not valid]
    selection = None
    if eligible:
        _, sigma = predict_with_std(model, [feature_vector(pool[key]) for key in eligible])
        _require(all(math.isfinite(v) and v >= 0 for v in sigma), "non-finite model uncertainty")
        index = max(range(len(eligible)), key=lambda i: (sigma[i], eligible[i]))
        selection = {"id": eligible[index], "std_k": float(sigma[index]), "params": pool[eligible[index]]}
    return {"selected": selection, "eligible": len(eligible), "fallback_ids": fallback}


def _evaluate(model: Any, train: list[dict], rows: list[dict]) -> dict:
    from planarmag.experiments.fitting import acceptance_gate
    from planarmag.experiments.models import predict_with_std, regression_metrics

    params = [r["params"] for r in rows]
    domain = _domain(train, params)
    allowed = domain["in_domain"]
    values = [r["target_value"] for r, valid in zip(rows, allowed, strict=True) if valid]
    x = [feature_vector(p) for p, valid in zip(params, allowed, strict=True) if valid]
    predictions = []
    metrics = {}
    if x:
        mean, _ = predict_with_std(model, x)
        _require(all(_positive(float(v)) for v in mean), "invalid model prediction")
        metrics = regression_metrics(values, mean)
        predictions = [float(y) for y in mean]
    gate = acceptance_gate(metrics, len(values))
    result_rows = []
    estimates = iter(predictions)
    for i, row in enumerate(rows):
        result_rows.append({"sample_id": row["sample_id"], "actual_k": row["target_value"],
                            "prediction_k": next(estimates) if allowed[i] else None,
                            "decision": domain["decisions"][i]})
    return {"passed": gate["pass"] and all(allowed), "gate": gate,
            "metrics": {k: v if math.isfinite(v) else None for k, v in metrics.items()},
            "domain_coverage": len(values) / len(rows), "families": sorted({row["family"] for row in rows}),
            "observations": result_rows}


def _solver_pool(root: Path, audit: dict, protected: set[str]) -> dict:
    """Exclude past designs by actual layout, including separate v003/v004 studies."""
    from planarmag.experiments.active_learning import candidate_pool

    known = {_signature(r["params"]) for r in audit["accepted"]}
    folder = root / "artifacts" / "models" / "via-coupon-kgeom-dc"
    for ref in ("ood_family_check_v015.json", "independent_family_check_v016.json",
                "additional_heldout_check_v017.json", "multifamily_femm_check_v018.json",
                "v004_candidate/evaluation.json"):
        path = folder / ref
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            prior = [data["ood_design"]] if "ood_design" in data else data["designs"]
            known.update(_signature(item["params"]) for item in prior)
    return {physical_design_hash(p): p for p in candidate_pool(extra_heldout_families=protected)
            if _signature(p) not in known}


def _worker(directory: Path, deadline: float) -> None:
    """One isolated FEMM job, keeping its source, solution and single-row database together."""
    from planarmag.experiments.factory import run_femm_job
    from planarmag.experiments.store import SimulationStore
    from . import femm_runner

    selected = json.loads((directory / "request.json").read_text(encoding="utf-8"))
    digest = physical_design_hash(selected["params"])
    _require(digest == selected["id"] and directory.name == digest[:16], "invalid solve request")
    run_dir = directory / "artifacts" / "data_factory" / "active"
    run_dir.mkdir(parents=True, exist_ok=False)
    store = SimulationStore(directory / "databases" / "simulation_factory.sqlite")
    check = femm_runner.preflight_femm()
    write_json(directory / "preflight.json", femm_runner._compact_preflight(check))
    env = check["environment"]
    _require(check["ok"] and env["processes"]["available"] and not env["processes"]["femm_running"]
             and not env["lock"]["exists"], "FEMM unavailable or busy, inspect preflight.json")
    session = femm_runner._open_session_bounded(deadline, deadline - time.monotonic(), 0)
    try:
        answer = run_femm_job(store, selected["params"], out_dir=run_dir, split="FIT",
                              coupon_id=f"r2-{digest[:10]}", session=session, project_id="PM-V1-R2")
    finally:
        session.__exit__(None, None, None)
    write_json(directory / "job.json", answer)
    _require(answer["status"] == "PASSED", f"FEMM run failed: {answer.get('error')}")


def _solve_or_reuse(work: Path, selected: dict, result: dict) -> dict:
    """Claim one design atomically. Never overwrite an incomplete or failed native run."""
    cache = work.parent / "labels" / selected["id"][:16]
    live = {"directory": str(cache), "selection": selected, "status": "PENDING"}
    result["live_acquisition"] = live
    if not cache.exists():
        cache.mkdir(parents=True, exist_ok=False)
        write_json(cache / "request.json", selected)
        deadline = time.monotonic() + 90.0
        with (cache / "worker.log").open("xb") as log:
            proc = subprocess.Popen(
                [sys.executable, "-B", "-m", "planarmag.studio.active_learning", "--worker", str(cache), str(deadline)],
                cwd=ROOT / "src", stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            live.update(worker_pid=proc.pid, cache_hit=False, status="IN_FLIGHT_OR_UNKNOWN")
            result["solver_invoked"] = None
            try:
                code = proc.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired as exc:
                raise TimeoutError(f"FEMM worker {proc.pid} timed out; inspect {cache}") from exc
        live["status"] = "UNVERIFIED"
        result["solver_invoked"] = (cache / "job.json").is_file()
        _require(code == 0, f"FEMM worker exit {code}; inspect {cache / 'worker.log'}")
    else:
        live.update(cache_hit=True, status="UNVERIFIED")
    job = json.loads((cache / "job.json").read_text(encoding="utf-8"))
    evidence = _audit(cache)
    _require(len(evidence["accepted"]) == 1 and not evidence["rejected"] and not evidence["excluded"],
             "new DC sample failed evidence validation")
    row = evidence["accepted"][0]
    _require(row["physical_design_hash"] == selected["id"] and row["split"] == "FIT"
             and job["status"] == "PASSED" and job["converged"] is True and job["run_id"] == row["run_id"]
             and job["metrics"][TARGET_NAME] == row["target_value"], "solver response does not match selected design")
    live.update(status="VERIFIED_DC_LABEL", sample=row, database_sha256=evidence["database_sha256"])
    return row


def _fit(train: list[dict]):
    from planarmag.experiments.models import fit_predictor

    return fit_predictor("gpr", [feature_vector(row["params"]) for row in train],
                         [row["target_value"] for row in train], seed=20261230)


def _replay(audit: dict, work: Path, root: Path, result: dict, solve_next: bool) -> dict:
    from planarmag.experiments.models import load_predictor, save_predictor

    _require(not audit["rejected"], "DC evidence audit failed; inspect evidence.json")
    train, oracle, held = _split(audit["accepted"])
    seed_ids = [row["sample_id"] for row in train]
    pool = {key: row["params"] for key, row in oracle.items()}
    acquisitions = []
    # Fixed algorithm and seed. VAL is part of the training set throughout, never an accuracy claim.
    while True:
        model, hp = _fit(train)
        if not pool or len(acquisitions) == result["budget"]:
            break
        step = _acquire(model, train, pool)
        _require(step["selected"] is not None, "remaining replay points fall outside training domain")
        chosen = step["selected"]["id"]
        del pool[chosen]
        observed = oracle[chosen]
        acquisitions.append({**step, "observed_k": observed["target_value"], "run_id": observed["run_id"],
                             "training_count_before": len(train)})
        train.append(observed)

    protected = {r["family"] for rows in held.values() for r in rows}
    candidates = _solver_pool(root, audit, protected)
    if solve_next:
        request = _acquire(model, train, candidates)["selected"]
        _require(request is not None, "no fresh in-domain FEMM candidate")
        row = _solve_or_reuse(work, request, result)
        train.append(row)
        del candidates[request["id"]]
        model, hp = _fit(train)
    train_ids = [row["sample_id"] for row in train]
    meta = {"model_type": "gpr", "scope": SCOPE, "target_name": TARGET_NAME, "target_unit": "1",
            "status": "CANDIDATE_RESEARCH_ONLY", "feature_names": FEATURE_NAMES, "hyperparameters": hp,
            "training_sample_ids": train_ids, "training_data_hash": sha256_obj(train),
            "training_params": [row["params"] for row in train], "hardware": "NOT_RELEASED"}
    saved = save_predictor(model, meta, work / "candidate")
    frozen, stored = load_predictor(saved)
    _require(stored == meta, "saved model metadata mismatch")
    scores = {split: _evaluate(frozen, train, rows) for split, rows in held.items()}
    # The next request must be a fresh design outside all archived runs, including the unrevealed pool.
    next_call = _acquire(frozen, train, candidates)
    # Same feature vector but different thickness exercises the hidden-parameter guard.
    probe = dict(train[0]["params"], copper_thickness_um=max(r["params"]["copper_thickness_um"] for r in train) * 2)
    check = _domain(train, [probe])
    _require(check["fallback_to_real_simulation"][0], "OOD query admitted")
    return {
        "policy": "Sequential maximum GPR standard deviation, in-domain only, masked historical FIT acquisition labels",
        "seed_sample_ids": seed_ids, "available_labels": len(oracle), "acquisitions": acquisitions,
        "unrevealed_labels": sorted(pool), "training_sample_ids": train_ids,
        "training_families": sorted({r["family"] for r in train}), "heldout_families": sorted(protected),
        "model": {"status": meta["status"], "algorithm": "gpr", "seed": 20261230,
                  "training_data_hash": meta["training_data_hash"], "path": "candidate/model.joblib",
                  "sha256": sha256_file(saved / "model.joblib"), "metadata_sha256": sha256_file(saved / "metadata.json")},
        "scores": scores, "all_holdout_gates_passed": all(s["passed"] for s in scores.values()),
        "domain_probe": {"params": probe, "decision": check["decisions"][0], "use_model": False,
                         "raw_param_outside": check["raw_param_outside"][0]},
        "next_solver_request": {**next_call, "status": "PLANNED" if next_call["selected"] else "NO_IN_DOMAIN_CANDIDATES",
                                "solver": "FEMM_CURRENT_FLOW", "requires_verified_solve": True},
    }


def run_active_learning(out_dir: str | Path, *, budget: int = 3, project_root: str | Path | None = None,
                        solve_next: bool = False) -> dict:
    """Run a bounded replay in a fresh directory. A successful replay never releases the model."""
    _require(type(budget) is int and 1 <= budget <= 6, "budget must be an integer from 1 to 6")
    _require(type(solve_next) is bool, "solve_next must be a boolean")
    root = Path(project_root or ROOT).resolve()
    now = datetime.now(timezone.utc)
    start = time.monotonic()
    run_id = f"AL-{now:%Y%m%dT%H%M%SZ}-{uuid4().hex[:10]}"
    work = Path(out_dir).resolve() / run_id
    work.mkdir(parents=True, exist_ok=False)
    result = {"schema_version": "1.0", "run_id": run_id, "created_utc": now.isoformat(),
              "budget": budget, "scope": SCOPE, "solver_invoked": False,
              "mode": "REPLAY_PLUS_ONE_FEMM" if solve_next else "ARCHIVED_REAL_SOLVE_REPLAY",
              "hardware": "NOT_RELEASED", "use_for_design": False, "source_sha256": sha256_file(__file__),
              "output_dir": str(work), "result_file": str(work / "result.json")}
    try:
        audit = _audit(root)
        evidence = write_json(work / "evidence.json", audit)
        result.update(evidence_sha256=sha256_file(evidence), database_sha256=audit["database_sha256"],
                      counts={k: len(audit[k]) for k in ("accepted", "rejected", "excluded")})
        from threadpoolctl import threadpool_limits
        from sklearn import __version__ as sklearn_version

        with threadpool_limits(limits=1):
            result.update(_replay(audit, work, root, result, solve_next))
        result.update(ok=True, status="REFIT_RESEARCH_ONLY" if solve_next else "REPLAYED_RESEARCH_ONLY",
                      sklearn_version=sklearn_version)
    except (ImportError, sqlite3.Error, OSError, ValueError, RuntimeError, ArithmeticError, KeyError, TypeError) as exc:
        result.update(ok=False, status="BLOCKED", reason=f"{type(exc).__name__}: {exc}")
    result["elapsed_s"] = time.monotonic() - start
    json.dumps(result, allow_nan=False)
    write_json(result["result_file"], result)
    return result


def main() -> int:
    if len(sys.argv) == 4 and sys.argv[1] == "--worker":
        _worker(Path(sys.argv[2]), float(sys.argv[3]))
        return 0
    parser = argparse.ArgumentParser(description="Replay verified DC FEMM acquisition labels in an isolated run.")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--budget", default=3, type=int, choices=range(1, 7))
    parser.add_argument("--solve-next", action="store_true", help="Solve one new in-domain FEMM coupon or replay its verified cache")
    args = parser.parse_args()
    result = run_active_learning(args.out, budget=args.budget, solve_next=args.solve_next)
    summary = {key: result[key] for key in ("status", "result_file", "counts", "reason", "all_holdout_gates_passed")
               if key in result}
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
