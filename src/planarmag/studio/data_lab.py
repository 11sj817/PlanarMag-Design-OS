"""V1 Research Data Lab: unified research database + leakage-safe ML model lab.

Scope and hard boundaries
-------------------------
* This module ONLY writes inside the workspace passed to ``DataLab(workspace)``
  (``research.sqlite`` and ``models/<version>/``).  Source databases under
  ``databases/`` and experiment artifacts are opened read-only
  (``file:...?mode=ro``) and never modified.
* No solver, no RPC, no network access is performed here.  Training only reads
  rows already present in the V1 research database.
* Models trained here are **DC L2 via-coupon K_geom research surrogates only**
  (``target_name='geometry_factor_total'``).  They must never be used for AC
  loss, eddy-current, thermal, coupled-barrel or manufacturing decisions.
  Status is at most ``CANDIDATE_RESEARCH_ONLY``; nothing is ever released and
  hardware remains ``NOT_RELEASED``.

Protocol summary
----------------
1. ``import_existing_sources()`` read-only imports the L0-L4 factory DB rows
   (runs / samples / models) plus PM020 factory runs/samples/acceptance
   summaries.  Idempotent via deterministic ``<source_id>:<origin_id>`` keys.
2. ``build_via_dataset()`` filters verified ``L2_FEMM_2D`` /
   ``FEMM_CURRENT_FLOW`` / ``geometry_factor_total`` samples, drops
   ``LAYOUT_SCAN``, deduplicates physical designs by canonical raw-parameter
   hash, guards geometry-family group leakage and maps the legacy split labels
   (FIT / VAL / TEST / VERIFY+VERIFY2 -> HOLDOUT).
3. ``train_model()`` fits a candidate on FIT, selects on VAL, refits on FIT+VAL,
   evaluates untouched TEST and HOLDOUT, checks the existing feature+raw+joint
   applicability domain from ``planarmag.experiments.domain``, compares with
   the physics baseline (K=1) and the frozen v003 artifact when readable.
4. ``predict()`` re-runs the same domain gate at query time.  Any out-of-domain
   query returns ``OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION`` with
   ``use_model=False``.  Non-DC scope requests are rejected.

All public methods return strict JSON-serialisable dictionaries (NaN/inf ->
``None``) so the Studio GUI/server can forward them unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import joblib
import numpy as np

from planarmag.experiments.domain import (
    DOMAIN_FALLBACK_DECISION,
    DOMAIN_IN_DECISION,
    build_joint_feature_support,
    build_raw_param_domain,
    evaluate_domain,
)
from planarmag.experiments.features import (
    FEATURE_NAMES,
    RAW_DOMAIN_PARAMS,
    RAW_PARAM_ABS_TOL,
    TARGET_NAME,
    TARGET_UNIT,
    feature_vector,
    ideal_total_dc_resistance_ohm,
    params_to_features,
    physical_design_hash,
    physical_design_key,
)
from planarmag.experiments.fitting import acceptance_gate
from planarmag.experiments.models import regression_metrics

SCHEMA_VERSION = 1
MODULE_PATH = Path(__file__).resolve()

MODEL_ID = "via-coupon-kgeom-dc"
LAB_MODEL_ID = "via-coupon-kgeom-dc-datalab"
TARGET_DESCRIPTION = (
    "K_geom,dc = R_total,eff(FEMM + analytical barrel) / R_total,ideal(areas); "
    "dimensionless DC geometry/current-sharing correction."
)
PHYSICS_EQUATION = "R_dc_eff_pred = R_dc_ideal(params) * K_pred(features); R_dc_ideal = rho*L_inlet/(W*t) + R_via_single/N"

MODEL_SCOPE = "DC_L2_COUPON_KGEOM_ONLY"
MODEL_SCOPE_DETAIL = (
    "Fixed-0V 2-D planar DC (0 Hz) FEMM current-flow via-coupon geometry factor K_geom,dc "
    "with analytical barrel resistance. Isothermal at the coupon temperature."
)
SCOPE_FORBIDDEN = [
    "AC_LOSS",
    "EDDY_CURRENT",
    "THERMAL",
    "COUPLED_BARREL",
    "MANUFACTURING",
    "PRODUCTION_RELEASE",
    "3D_FIELD",
]
HARDWARE_STATUS = "NOT_RELEASED"
SCOPE_NOTE = (
    "Research surrogate for the fixed DC L2 via-coupon K_geom target only. "
    "NOT valid for AC/eddy-current loss, thermal, coupled-barrel, 3-D field or manufacturing decisions. "
    "Never a design release; hardware NOT_RELEASED."
)

ALLOWED_ALGORITHMS = ("gpr", "rf", "gbdt", "xgboost", "lightgbm", "ridge")
OPTIONAL_ALGORITHMS = ("xgboost", "lightgbm")
ALLOWED_STATUSES = ("CANDIDATE_RESEARCH_ONLY", "UNVERIFIED")

# Dataset sufficiency thresholds (deliberately conservative; real DB has 28/4/4/10)
MIN_FIT_SAMPLES = 6
MIN_VAL_SAMPLES = 2
MIN_TEST_SAMPLES = 1
MIN_TRAIN_GROUPS = 2
FEATURE_CONSISTENCY_TOL = 1e-6

_SPLIT_MAP = {
    "FIT": "FIT",
    "VAL": "VAL",
    "TEST": "TEST",
    "VERIFY": "HOLDOUT",
    "VERIFY2": "HOLDOUT",
}
_SPLIT_PRIORITY = {"FIT": 0, "VAL": 1, "TEST": 2, "HOLDOUT": 3}
_VERSION_RE = re.compile(r"^v(\d+)$")
_VERSION_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

# Relative paths (to the project root) of read-only legacy sources.
LEGACY_SOURCE_SPECS = [
    ("simulation_factory", "sqlite_factory", "databases/simulation_factory.sqlite"),
    (
        "pm020_factory",
        "sqlite_factory_pm020",
        "artifacts/experiments/PM020-20261229-01a2c024/report/factory.sqlite",
    ),
]
LEGACY_MODEL_DIR = "artifacts/models/via-coupon-kgeom-dc/v003"

# Non-DC scope guard tokens
_FREQUENCY_KEYS = (
    "frequency_hz",
    "frequency_khz",
    "freq_hz",
    "freq_khz",
    "f_sw_hz",
    "f_sw_khz",
    "hz",
)
_SCOPE_KEYS = (
    "application",
    "analysis",
    "analysis_type",
    "mode",
    "physics",
    "scope",
    "study",
    "target_application",
)
_ALLOWED_SCOPE_TOKENS = {
    "dc",
    "dc_coupon",
    "dc_l2",
    "dc_l2_coupon",
    "coupon_dc",
    "kgeom",
    "kgeom_dc",
    "k_geom",
    "k_geom_dc",
    "geometry_factor_total",
    "dc_resistance",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
  source_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  path TEXT NOT NULL,
  sha256 TEXT,
  size_bytes INTEGER,
  status TEXT,
  metadata_json TEXT,
  first_imported_at TEXT NOT NULL,
  last_imported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
  run_uid TEXT PRIMARY KEY,
  origin_run_id TEXT NOT NULL,
  source_id TEXT NOT NULL REFERENCES sources(source_id),
  project_id TEXT,
  tier TEXT NOT NULL,
  solver TEXT,
  solver_version TEXT,
  physics TEXT,
  status TEXT,
  state TEXT,
  converged INTEGER NOT NULL DEFAULT 0,
  geometry_version TEXT,
  material_version TEXT,
  operating_point_version TEXT,
  geometry_hash TEXT,
  settings_json TEXT,
  mesh_json TEXT,
  source TEXT,
  artifact_dir TEXT,
  acceptance_state TEXT,
  acceptance_json TEXT,
  created_at TEXT,
  imported_at TEXT NOT NULL,
  metadata_json TEXT,
  UNIQUE(source_id, origin_run_id)
);
CREATE TABLE IF NOT EXISTS samples (
  sample_uid TEXT PRIMARY KEY,
  origin_sample_id TEXT NOT NULL,
  run_uid TEXT NOT NULL REFERENCES runs(run_uid),
  source_id TEXT NOT NULL REFERENCES sources(source_id),
  tier TEXT NOT NULL,
  solver TEXT,
  target_name TEXT NOT NULL,
  target_value REAL NOT NULL,
  target_unit TEXT,
  features_json TEXT NOT NULL DEFAULT '{}',
  params_json TEXT NOT NULL DEFAULT '{}',
  group_id TEXT,
  geometry_family TEXT,
  split TEXT NOT NULL DEFAULT 'UNASSIGNED',
  source TEXT,
  state TEXT,
  verified INTEGER NOT NULL DEFAULT 0,
  verified_reason TEXT,
  created_at TEXT,
  imported_at TEXT NOT NULL,
  metadata_json TEXT,
  UNIQUE(source_id, origin_sample_id)
);
CREATE INDEX IF NOT EXISTS idx_lab_samples_tier ON samples(tier);
CREATE INDEX IF NOT EXISTS idx_lab_samples_target ON samples(target_name);
CREATE INDEX IF NOT EXISTS idx_lab_samples_group ON samples(group_id);
CREATE INDEX IF NOT EXISTS idx_lab_samples_run ON samples(run_uid);
CREATE INDEX IF NOT EXISTS idx_lab_samples_verified ON samples(verified);
CREATE TABLE IF NOT EXISTS datasets (
  dataset_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  tier TEXT,
  target_name TEXT,
  status TEXT NOT NULL,
  data_hash TEXT,
  n_samples INTEGER,
  n_usable INTEGER,
  n_excluded INTEGER,
  feature_names_json TEXT,
  split_summary_json TEXT,
  groups_json TEXT,
  sample_ids_json TEXT,
  details_json TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS models (
  model_uid TEXT PRIMARY KEY,
  model_id TEXT NOT NULL,
  version TEXT NOT NULL,
  name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'data_lab',
  algorithm TEXT,
  target_name TEXT,
  status TEXT NOT NULL,
  scope TEXT,
  artifact_path TEXT,
  metadata_json TEXT,
  metrics_json TEXT,
  domain_json TEXT,
  data_hash TEXT,
  source_hash TEXT,
  code_sha256 TEXT,
  dataset_id TEXT,
  created_at TEXT NOT NULL,
  notes TEXT,
  UNIQUE(model_id, version)
);
CREATE TABLE IF NOT EXISTS model_metrics (
  model_uid TEXT NOT NULL REFERENCES models(model_uid),
  split TEXT NOT NULL,
  n INTEGER,
  r2 REAL,
  mape_pct REAL,
  max_abs_rel_error_pct REAL,
  rmse REAL,
  mae REAL,
  domain_coverage REAL,
  metrics_json TEXT,
  PRIMARY KEY (model_uid, split)
);
CREATE TABLE IF NOT EXISTS predictions (
  prediction_id INTEGER PRIMARY KEY AUTOINCREMENT,
  model_uid TEXT,
  version TEXT,
  requested_at TEXT NOT NULL,
  in_domain INTEGER NOT NULL DEFAULT 0,
  use_model INTEGER NOT NULL DEFAULT 0,
  decision TEXT,
  predicted_k REAL,
  predicted_std REAL,
  input_json TEXT,
  output_json TEXT,
  reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_lab_predictions_model ON predictions(model_uid);
"""


# --------------------------------------------------------------------------- utils
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_json(obj: Any) -> str:
    return json.dumps(_json_safe(obj), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_obj(obj: Any) -> str:
    return _sha256_text(_canonical_json(obj))


def _json_safe(obj: Any) -> Any:
    """Recursively convert numpy / non-finite values to strict-JSON-safe data."""
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, (np.integer, int)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        value = float(obj)
        return value if math.isfinite(value) else None
    if isinstance(obj, np.ndarray):
        return [_json_safe(v) for v in obj.tolist()]
    if isinstance(obj, Path):
        return str(obj)
    return obj


def _strict_dumps(obj: Any, *, indent: int | None = 2) -> str:
    return json.dumps(_json_safe(obj), ensure_ascii=False, sort_keys=True, allow_nan=False, indent=indent)


def _loads(text: Any, default: Any) -> Any:
    if isinstance(text, (dict, list)):
        return text
    if not text:
        return default
    try:
        return json.loads(text)
    except Exception:
        return default


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(_json_safe(payload), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)


def _discover_project_root(start: Path) -> Path:
    for candidate in [start, *start.parents]:
        if (candidate / "databases" / "simulation_factory.sqlite").exists() or (candidate / "src" / "planarmag").is_dir():
            return candidate
    return start


def _default_workspace() -> Path:
    root = _discover_project_root(MODULE_PATH.parent)
    return root / "artifacts" / "v1_studio" / "data_lab"


def _module_sha256() -> str:
    try:
        return _sha256_file(MODULE_PATH)
    except Exception:
        return ""


# --------------------------------------------------------------------------- DataLab
class DataLab:
    """Unified V1 research database + leakage-safe ML model laboratory."""

    def __init__(self, workspace_dir: str | Path, *, project_root: str | Path | None = None):
        self.workspace = Path(workspace_dir).resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.db_path = self.workspace / "research.sqlite"
        self.models_dir = self.workspace / "models"
        self.project_root = (
            Path(project_root).resolve() if project_root is not None else _discover_project_root(self.workspace)
        )
        self._init_schema()

    # ------------------------------------------------------------------ storage
    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=30.0)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con

    def _init_schema(self) -> None:
        con = sqlite3.connect(str(self.db_path), timeout=30.0)
        try:
            con.execute("PRAGMA journal_mode = WAL")
            current_version = con.execute("PRAGMA user_version").fetchone()[0]
            tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            required = {"sources", "runs", "samples", "datasets", "models", "model_metrics", "predictions"}
            if current_version == SCHEMA_VERSION and required <= tables:
                con.execute("PRAGMA foreign_keys = ON")
                return
            con.executescript(_SCHEMA)
            con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            con.commit()
        finally:
            con.close()

    def _relpath(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.project_root).as_posix()
        except Exception:
            return str(path)

    def _decode_source(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["metadata"] = _loads(d.pop("metadata_json", None), {})
        return _json_safe(d)

    # ------------------------------------------------------------------ import
    def _is_verified_run(self, run: dict[str, Any], acceptance: dict[str, Any] | None) -> tuple[bool, str, str]:
        """Return (verified, state, reason) following the repository evidence rules."""
        raw_status = str(run.get("status") or "").upper()
        converged = bool(run.get("converged"))
        tier = str(run.get("tier") or "")
        if acceptance is not None:
            state = str(acceptance.get("state") or "UNKNOWN").upper()
            failed = acceptance.get("failed") or []
            ok = state == "VERIFIED" and not failed
            return ok, state, ("acceptance_VERIFIED" if ok else f"acceptance_NOT_VERIFIED:{state}")
        if tier.startswith("LITERATURE") or "LITERATURE" in str(run.get("solver") or "").upper():
            return False, raw_status or "UNKNOWN", "literature_evidence_not_verified_solver_run"
        if raw_status in ("PASSED", "VERIFIED") and converged:
            return True, raw_status, f"run_status_{raw_status}_and_converged"
        if raw_status == "SOLVED":
            return False, raw_status, "run_status_SOLVED_without_acceptance_verification"
        return False, raw_status or "UNKNOWN", f"run_not_verified:{raw_status or 'UNKNOWN'}"

    def _acceptance_summary(self, evidence: dict[str, Any]) -> dict[str, Any]:
        return {
            "state": evidence.get("state"),
            "failed": evidence.get("failed", []),
            "case": evidence.get("case"),
            "receipt_sha256": evidence.get("receipt_sha256"),
            "schema_version": evidence.get("schema_version"),
            "hardware": evidence.get("hardware"),
            "n_checks": len(evidence.get("checks") or {}) if isinstance(evidence.get("checks"), dict) else 0,
            "R_ohm": evidence.get("R_ohm"),
            "loss_w": evidence.get("loss_w"),
            "L_H": evidence.get("L_H"),
            "unbalance": evidence.get("unbalance"),
            "tetrahedra": evidence.get("tetrahedra"),
            "temperature_c": evidence.get("temperature_c"),
        }

    def _import_sqlite_source(self, source_id: str, kind: str, path: Path) -> dict[str, Any]:
        now = _utc_now()
        if not path.exists():
            return {
                "source_id": source_id,
                "kind": kind,
                "path": self._relpath(path),
                "exists": False,
                "status": "MISSING",
                "sha256": None,
                "change": "missing",
                "imported_runs": 0,
                "imported_samples": 0,
                "imported_models": 0,
                "skipped_runs": 0,
                "skipped_samples": 0,
                "skipped_models": 0,
                "tiers": {},
                "states": {},
                "acceptance_records": 0,
            }
        sha = _sha256_file(path)
        size = path.stat().st_size
        uri = path.resolve().as_uri() + "?mode=ro"
        src = sqlite3.connect(uri, uri=True)
        src.row_factory = sqlite3.Row
        try:
            tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            run_rows = [dict(r) for r in src.execute("SELECT * FROM runs")] if "runs" in tables else []
            sample_rows = [dict(r) for r in src.execute("SELECT * FROM samples")] if "samples" in tables else []
            model_rows = [dict(r) for r in src.execute("SELECT * FROM models")] if "models" in tables else []
            acceptance_map: dict[str, dict[str, Any]] = {}
            if "acceptance" in tables:
                for r in src.execute("SELECT run_id, evidence FROM acceptance"):
                    ev = _loads(r["evidence"], {})
                    if isinstance(ev, dict):
                        acceptance_map[r["run_id"]] = ev
        finally:
            src.close()

        imported_runs = imported_samples = imported_models = 0
        skipped_runs = skipped_samples = skipped_models = 0
        tiers: dict[str, dict[str, int]] = {}
        states: dict[str, int] = {"runs": {}, "samples": {}}  # type: ignore[dict-item]

        con = self._connect()
        try:
            existing_source = con.execute("SELECT sha256 FROM sources WHERE source_id=?", (source_id,)).fetchone()
            prev_sha = existing_source["sha256"] if existing_source else None
            if prev_sha is None:
                change = "new"
            elif prev_sha == sha:
                change = "unchanged"
            else:
                change = "changed"

            existing_run_uids = {r[0] for r in con.execute("SELECT run_uid FROM runs WHERE source_id=?", (source_id,))}
            existing_sample_uids = {
                r[0] for r in con.execute("SELECT sample_uid FROM samples WHERE source_id=?", (source_id,))
            }
            existing_model_uids = {r[0] for r in con.execute("SELECT model_uid FROM models WHERE kind='legacy_imported'")}

            run_lookup: dict[str, dict[str, Any]] = {}
            with con:
                # source record first (FK target)
                meta_placeholder = {
                    "tables": sorted(tables),
                    "counts_in_source": {
                        "runs": len(run_rows),
                        "samples": len(sample_rows),
                        "models": len(model_rows),
                        "acceptance": len(acceptance_map),
                    },
                    "previous_sha256": prev_sha if change == "changed" else None,
                }
                con.execute(
                    "INSERT INTO sources (source_id, kind, path, sha256, size_bytes, status, metadata_json, first_imported_at, last_imported_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?)"
                    " ON CONFLICT(source_id) DO UPDATE SET kind=excluded.kind, path=excluded.path, sha256=excluded.sha256,"
                    " size_bytes=excluded.size_bytes, status=excluded.status, metadata_json=excluded.metadata_json,"
                    " last_imported_at=excluded.last_imported_at",
                    (source_id, kind, self._relpath(path), sha, size, "OK", json.dumps(meta_placeholder, ensure_ascii=False, sort_keys=True), now, now),
                )

                # runs
                for run in run_rows:
                    origin_id = str(run.get("run_id"))
                    uid = f"{source_id}:{origin_id}"
                    acc = acceptance_map.get(origin_id)
                    verified, state, reason = self._is_verified_run(run, acc)
                    acc_state = str(acc.get("state")).upper() if acc and acc.get("state") is not None else None
                    run_lookup[origin_id] = {"verified": verified, "state": state, "reason": reason, "acceptance": acc}
                    states["runs"][state] = states["runs"].get(state, 0) + 1  # type: ignore[index]
                    if uid in existing_run_uids:
                        skipped_runs += 1
                        continue
                    con.execute(
                        "INSERT INTO runs (run_uid, origin_run_id, source_id, project_id, tier, solver, solver_version, physics,"
                        " status, state, converged, geometry_version, material_version, operating_point_version, geometry_hash,"
                        " settings_json, mesh_json, source, artifact_dir, acceptance_state, acceptance_json, created_at, imported_at, metadata_json)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            uid,
                            origin_id,
                            source_id,
                            run.get("project_id"),
                            run.get("tier") or "UNKNOWN",
                            run.get("solver"),
                            run.get("solver_version"),
                            run.get("physics"),
                            run.get("status"),
                            state,
                            int(bool(run.get("converged"))),
                            run.get("geometry_version"),
                            run.get("material_version"),
                            run.get("operating_point_version"),
                            run.get("geometry_hash"),
                            run.get("settings_json"),
                            run.get("mesh_json"),
                            run.get("source"),
                            run.get("artifact_dir"),
                            acc_state,
                            json.dumps(self._acceptance_summary(acc), ensure_ascii=False, sort_keys=True) if acc else None,
                            run.get("created_at"),
                            now,
                            json.dumps(
                                {
                                    "verified": verified,
                                    "verified_reason": reason,
                                    "acceptance_present": acc is not None,
                                },
                                ensure_ascii=False,
                                sort_keys=True,
                            ),
                        ),
                    )
                    imported_runs += 1

                # samples
                for sample in sample_rows:
                    origin_id = str(sample.get("sample_id"))
                    origin_run = str(sample.get("run_id"))
                    uid = f"{source_id}:{origin_id}"
                    tier = str(sample.get("tier") or "UNKNOWN")
                    rinfo = run_lookup.get(origin_run, {"verified": False, "state": "UNKNOWN", "reason": "missing_run"})
                    state = rinfo["state"]
                    verified = bool(rinfo["verified"])
                    reason = rinfo["reason"]
                    try:
                        value = float(sample.get("target_value"))
                    except (TypeError, ValueError):
                        value = float("nan")
                    if not math.isfinite(value):
                        verified = False
                        reason = "non_finite_target_value"
                    params = _loads(sample.get("params_json"), {})
                    features = _loads(sample.get("features_json"), {})
                    family = None
                    if isinstance(params, dict):
                        family = params.get("family")
                        if not family and params.get("pattern") is not None and params.get("n_rows") is not None:
                            try:
                                family = f"r{int(params['n_rows'])}_{params['pattern']}"
                            except Exception:
                                family = None
                    geometry_family = family or sample.get("group_id") or tier
                    t = tiers.setdefault(tier, {"samples": 0, "verified": 0})
                    t["samples"] += 1
                    t["verified"] += int(verified)
                    states["samples"][state] = states["samples"].get(state, 0) + 1  # type: ignore[index]
                    if uid in existing_sample_uids:
                        skipped_samples += 1
                        continue
                    if origin_run not in run_lookup:
                        skipped_samples += 1
                        continue
                    con.execute(
                        "INSERT INTO samples (sample_uid, origin_sample_id, run_uid, source_id, tier, solver, target_name, target_value,"
                        " target_unit, features_json, params_json, group_id, geometry_family, split, source, state, verified,"
                        " verified_reason, created_at, imported_at, metadata_json)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            uid,
                            origin_id,
                            f"{source_id}:{origin_run}",
                            source_id,
                            tier,
                            sample.get("solver"),
                            sample.get("target_name") or "UNKNOWN",
                            value if math.isfinite(value) else 0.0,
                            sample.get("target_unit"),
                            json.dumps(features if isinstance(features, (dict, list)) else {}, ensure_ascii=False, sort_keys=True),
                            json.dumps(params if isinstance(params, (dict, list)) else {}, ensure_ascii=False, sort_keys=True),
                            sample.get("group_id"),
                            geometry_family,
                            sample.get("split") or "UNASSIGNED",
                            sample.get("source"),
                            state,
                            int(verified),
                            reason,
                            sample.get("created_at"),
                            now,
                            json.dumps(
                                {"target_finite": math.isfinite(value), "run_tier": None},
                                ensure_ascii=False,
                                sort_keys=True,
                            ),
                        ),
                    )
                    imported_samples += 1

                # legacy model registry rows (read-only historical metadata)
                for model in model_rows:
                    model_id = str(model.get("model_id"))
                    version = str(model.get("version"))
                    model_uid = f"legacy:{model_id}:{version}"
                    if model_uid in existing_model_uids:
                        skipped_models += 1
                        continue
                    metrics = _loads(model.get("metrics_json"), {})
                    validation = _loads(model.get("validation_json"), {})
                    metadata_payload = {
                        "legacy": True,
                        "source_id": source_id,
                        "model_id": model_id,
                        "version": version,
                        "model_type": model.get("model_type"),
                        "target_name": model.get("target_name"),
                        "status_raw": model.get("status"),
                        "artifact_dir": model.get("artifact_dir"),
                        "data_hash": model.get("data_hash"),
                        "notes": model.get("notes"),
                        "created_at": model.get("created_at"),
                        "updated_at": model.get("updated_at"),
                        "recorded_validation_keys": sorted(validation.keys()) if isinstance(validation, dict) else [],
                        "legacy_status_note": (
                            "Historical V0 registry row imported read-only. Status is historical and does not "
                            "represent a V1 Data Lab model; not trainable/predictable through DataLab.predict."
                        ),
                    }
                    con.execute(
                        "INSERT INTO models (model_uid, model_id, version, name, kind, algorithm, target_name, status, scope,"
                        " artifact_path, metadata_json, metrics_json, domain_json, data_hash, source_hash, code_sha256,"
                        " dataset_id, created_at, notes)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            model_uid,
                            model_id,
                            version,
                            f"legacy-{model_id}-{version}",
                            "legacy_imported",
                            model.get("model_type"),
                            model.get("target_name"),
                            model.get("status") or "UNKNOWN",
                            "LEGACY_V0_IMPORT_READ_ONLY",
                            model.get("artifact_dir"),
                            json.dumps(metadata_payload, ensure_ascii=False, sort_keys=True),
                            json.dumps(metrics if isinstance(metrics, (dict, list)) else {}, ensure_ascii=False, sort_keys=True),
                            json.dumps(
                                {
                                    "note": "domain metadata lives in the legacy artifact; see artifacts/models/via-coupon-kgeom-dc/<version>/metadata.json",
                                    "validation_keys": sorted(validation.keys()) if isinstance(validation, dict) else [],
                                },
                                ensure_ascii=False,
                                sort_keys=True,
                            ),
                            model.get("data_hash"),
                            None,
                            None,
                            None,
                            model.get("created_at") or now,
                            model.get("notes"),
                        ),
                    )
                    imported_models += 1

                meta_final = dict(meta_placeholder)
                meta_final.update(
                    {
                        "change": change,
                        "imported": {
                            "runs": imported_runs,
                            "samples": imported_samples,
                            "models": imported_models,
                        },
                        "skipped_existing": {
                            "runs": skipped_runs,
                            "samples": skipped_samples,
                            "models": skipped_models,
                        },
                        "tiers": tiers,
                        "states": states,
                    }
                )
                con.execute(
                    "UPDATE sources SET metadata_json=?, last_imported_at=? WHERE source_id=?",
                    (json.dumps(meta_final, ensure_ascii=False, sort_keys=True), now, source_id),
                )
        finally:
            con.close()

        return _json_safe(
            {
                "source_id": source_id,
                "kind": kind,
                "path": self._relpath(path),
                "exists": True,
                "status": "IMPORTED" if (imported_runs or imported_samples or imported_models) else ("UNCHANGED" if change == "unchanged" else "NO_NEW_ROWS"),
                "sha256": sha,
                "size_bytes": size,
                "change": change,
                "imported_runs": imported_runs,
                "imported_samples": imported_samples,
                "imported_models": imported_models,
                "skipped_runs": skipped_runs,
                "skipped_samples": skipped_samples,
                "skipped_models": skipped_models,
                "tiers": tiers,
                "states": states,
                "acceptance_records": len(acceptance_map),
            }
        )

    def import_existing_sources(self) -> dict[str, Any]:
        """Read-only, idempotent import of legacy factory DBs into the V1 DB."""
        now = _utc_now()
        results = [self._import_sqlite_source(sid, kind, self.project_root / rel) for sid, kind, rel in LEGACY_SOURCE_SPECS]
        source_hashes = {r["source_id"]: r.get("sha256") for r in results if r.get("exists")}
        totals = self._db_summary()
        imported = {
            "runs": sum(r["imported_runs"] for r in results),
            "samples": sum(r["imported_samples"] for r in results),
            "models": sum(r["imported_models"] for r in results),
        }
        skipped = {
            "runs": sum(r["skipped_runs"] for r in results),
            "samples": sum(r["skipped_samples"] for r in results),
            "models": sum(r["skipped_models"] for r in results),
        }
        sample_hash = self._samples_content_hash()
        out = {
            "status": "OK",
            "db_path": str(self.db_path),
            "project_root": str(self.project_root),
            "imported_at": now,
            "sources": results,
            "source_hashes": source_hashes,
            "imported": imported,
            "skipped": skipped,
            "skipped_existing": skipped,
            "totals": totals["totals"],
            "by_tier": totals["by_tier"],
            "verified_by_tier": totals["verified_by_tier"],
            "by_source": totals["by_source"],
            "by_state": totals["by_state"],
            "verified": totals["verified"],
            "unverified": totals["unverified"],
            "data_hash": sample_hash,
            "hash_algorithm": "sha256",
            "note": "Read-only import; source databases are never modified. Unverified/failed samples are stored with verified=0 and are never used for training.",
        }
        return _json_safe(out)

    # ------------------------------------------------------------------ queries
    def _db_summary(self) -> dict[str, Any]:
        con = self._connect()
        try:
            runs_n = con.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
            samples_n = con.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
            verified_n = con.execute("SELECT COUNT(*) FROM samples WHERE verified=1").fetchone()[0]
            by_tier: dict[str, dict[str, int]] = {}
            for tier, verified, n in con.execute("SELECT tier, verified, COUNT(*) FROM samples GROUP BY tier, verified"):
                entry = by_tier.setdefault(tier, {"samples": 0, "verified": 0})
                entry["samples"] += int(n)
                if int(verified):
                    entry["verified"] += int(n)
            by_source: dict[str, dict[str, Any]] = {}
            for src, tier, verified, state, n in con.execute(
                "SELECT source_id, tier, verified, state, COUNT(*) FROM samples GROUP BY source_id, tier, verified, state"
            ):
                entry = by_source.setdefault(src, {"samples": 0, "verified": 0, "states": {}, "tiers": {}})
                entry["samples"] += int(n)
                entry["verified"] += int(n) if int(verified) else 0
                entry["states"][state] = entry["states"].get(state, 0) + int(n)
                t = entry["tiers"].setdefault(tier, {"samples": 0, "verified": 0})
                t["samples"] += int(n)
                t["verified"] += int(n) if int(verified) else 0
            by_state: dict[str, int] = {}
            for state, n in con.execute("SELECT state, COUNT(*) FROM samples GROUP BY state"):
                by_state[state] = int(n)
            run_states: dict[str, int] = {}
            for state, n in con.execute("SELECT state, COUNT(*) FROM runs GROUP BY state"):
                run_states[state] = int(n)
            datasets = [
                {
                    "dataset_id": r["dataset_id"],
                    "name": r["name"],
                    "tier": r["tier"],
                    "target_name": r["target_name"],
                    "status": r["status"],
                    "data_hash": r["data_hash"],
                    "n_usable": r["n_usable"],
                    "n_excluded": r["n_excluded"],
                    "created_at": r["created_at"],
                }
                for r in con.execute("SELECT * FROM datasets ORDER BY created_at, dataset_id")
            ]
            model_rows = [dict(r) for r in con.execute("SELECT kind, status, algorithm FROM models")]
            data_lab_models = [m for m in model_rows if m["kind"] == "data_lab"]
            legacy_models = [m for m in model_rows if m["kind"] != "data_lab"]
            model_status: dict[str, int] = {}
            for m in data_lab_models:
                model_status[m["status"]] = model_status.get(m["status"], 0) + 1
            predictions_n = con.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
            sources = [self._decode_source(r) for r in con.execute("SELECT * FROM sources ORDER BY source_id")]
            return {
                "totals": {
                    "runs": int(runs_n),
                    "samples": int(samples_n),
                    "verified_samples": int(verified_n),
                    "unverified_samples": int(samples_n - verified_n),
                    "datasets": len(datasets),
                    "models_total": len(model_rows),
                    "data_lab_models": len(data_lab_models),
                    "legacy_models": len(legacy_models),
                },
                "runs": int(runs_n),
                "samples": int(samples_n),
                "verified": int(verified_n),
                "unverified": int(samples_n - verified_n),
                "by_tier": by_tier,
                "verified_by_tier": {t: v["verified"] for t, v in by_tier.items()},
                "by_source": by_source,
                "by_state": by_state,
                "run_states": run_states,
                "by_state_samples": by_state,
                "datasets": datasets,
                "dataset_list": datasets,
                "model_status": model_status,
                "models": {
                    "total": len(model_rows),
                    "data_lab": len(data_lab_models),
                    "legacy": len(legacy_models),
                    "by_status": model_status,
                },
                "predictions_logged": int(predictions_n),
                "sources": sources,
            }
        finally:
            con.close()

    def _samples_content_hash(self) -> str:
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT sample_uid, source_id, tier, solver, target_name, target_value, target_unit, features_json,"
                " params_json, group_id, geometry_family, split, state, verified FROM samples ORDER BY sample_uid"
            ).fetchall()
        finally:
            con.close()
        payload = [
            {
                "uid": r["sample_uid"],
                "tier": r["tier"],
                "solver": r["solver"],
                "target": r["target_name"],
                "value": round(float(r["target_value"]), 12),
                "unit": r["target_unit"],
                "features": _loads(r["features_json"], {}),
                "params": _loads(r["params_json"], {}),
                "group": r["group_id"],
                "family": r["geometry_family"],
                "split": r["split"],
                "state": r["state"],
                "verified": bool(r["verified"]),
            }
            for r in rows
        ]
        return _sha256_obj(payload)

    def stats(self) -> dict[str, Any]:
        """Database overview for GUI / CLI (counts, tiers, models, hashes)."""
        summary = self._db_summary()
        con = self._connect()
        try:
            journal = con.execute("PRAGMA journal_mode").fetchone()[0]
            user_version = con.execute("PRAGMA user_version").fetchone()[0]
            tables = sorted(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'"))
        finally:
            con.close()
        out = {
            "status": "OK",
            "workspace": str(self.workspace),
            "db_path": str(self.db_path),
            "project_root": str(self.project_root),
            "schema_version": int(user_version),
            "journal_mode": journal,
            "tables": tables,
            "runs": summary["runs"],
            "samples": summary["samples"],
            "verified_samples": summary["verified"],
            "unverified_samples": summary["unverified"],
            "by_tier": summary["by_tier"],
            "verified_by_tier": summary["verified_by_tier"],
            "by_source": summary["by_source"],
            "by_state": summary["by_state"],
            "run_states": summary["run_states"],
            "datasets": len(summary["datasets"]),
            "dataset_list": summary["datasets"],
            "models": summary["models"],
            "model_status": summary["model_status"],
            "predictions_logged": summary["predictions_logged"],
            "sources": summary["sources"],
            "source_hashes": {s["source_id"]: s.get("sha256") for s in summary["sources"]},
            "data_hash": self._samples_content_hash(),
            "hardware": HARDWARE_STATUS,
        }
        return _json_safe(out)

    def list_runs(
        self,
        filters: dict[str, Any] | None = None,
        *,
        limit: int | None = None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        """List imported runs. ``filters`` keys: tier, source_id, status, state, solver, project_id."""
        merged: dict[str, Any] = {}
        if filters:
            merged.update(filters)
        merged.update({k: v for k, v in kwargs.items() if v is not None})
        allowed = {"tier", "source_id", "status", "state", "solver", "project_id", "acceptance_state", "origin_run_id"}
        clauses: list[str] = []
        args: list[Any] = []
        for key, value in merged.items():
            if key not in allowed:
                raise ValueError(f"unsupported run filter: {key!r}")
            if value is None:
                continue
            if isinstance(value, (list, tuple, set)):
                values = list(value)
                clauses.append(f"{key} IN ({','.join('?' for _ in values)})")
                args.extend(values)
            else:
                clauses.append(f"{key} = ?")
                args.append(value)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        sql = f"SELECT * FROM runs{where} ORDER BY source_id, origin_run_id"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        con = self._connect()
        try:
            rows = con.execute(sql, args).fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            d = dict(r)
            out.append(
                _json_safe(
                    {
                        "run_uid": d["run_uid"],
                        "run_id": d["origin_run_id"],
                        "origin_run_id": d["origin_run_id"],
                        "source_id": d["source_id"],
                        "project_id": d["project_id"],
                        "tier": d["tier"],
                        "solver": d["solver"],
                        "solver_version": d["solver_version"],
                        "physics": d["physics"],
                        "status": d["status"],
                        "state": d["state"],
                        "converged": bool(d["converged"]),
                        "acceptance_state": d["acceptance_state"],
                        "acceptance": _loads(d["acceptance_json"], None),
                        "geometry_version": d["geometry_version"],
                        "material_version": d["material_version"],
                        "operating_point_version": d["operating_point_version"],
                        "geometry_hash": d["geometry_hash"],
                        "source": d["source"],
                        "artifact_dir": d["artifact_dir"],
                        "created_at": d["created_at"],
                        "imported_at": d["imported_at"],
                        "metadata": _loads(d["metadata_json"], {}),
                    }
                )
            )
        return out

    def list_samples(
        self,
        tier: str | None = None,
        verified_only: bool = True,
        *,
        source_id: str | None = None,
        target_name: str | None = None,
        split: str | None = None,
        group_id: str | None = None,
        solver: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """List imported samples (default: verified only) with decoded features/params."""
        clauses: list[str] = []
        args: list[Any] = []
        if tier is not None:
            clauses.append("tier = ?")
            args.append(tier)
        if verified_only:
            clauses.append("verified = 1")
        if source_id is not None:
            clauses.append("source_id = ?")
            args.append(source_id)
        if target_name is not None:
            clauses.append("target_name = ?")
            args.append(target_name)
        if split is not None:
            clauses.append("split = ?")
            args.append(split)
        if group_id is not None:
            clauses.append("group_id = ?")
            args.append(group_id)
        if solver is not None:
            clauses.append("solver = ?")
            args.append(solver)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        sql = f"SELECT * FROM samples{where} ORDER BY source_id, origin_sample_id"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        con = self._connect()
        try:
            rows = con.execute(sql, args).fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            d = dict(r)
            out.append(
                _json_safe(
                    {
                        "sample_uid": d["sample_uid"],
                        "sample_id": d["origin_sample_id"],
                        "origin_sample_id": d["origin_sample_id"],
                        "run_uid": d["run_uid"],
                        "run_id": d["run_uid"].split(":", 1)[1] if ":" in d["run_uid"] else d["run_uid"],
                        "source_id": d["source_id"],
                        "tier": d["tier"],
                        "solver": d["solver"],
                        "target_name": d["target_name"],
                        "target_value": float(d["target_value"]),
                        "target_unit": d["target_unit"],
                        "features": _loads(d["features_json"], {}),
                        "params": _loads(d["params_json"], {}),
                        "group_id": d["group_id"],
                        "geometry_family": d["geometry_family"],
                        "split": d["split"],
                        "source": d["source"],
                        "state": d["state"],
                        "verified": bool(d["verified"]),
                        "verified_reason": d["verified_reason"],
                        "created_at": d["created_at"],
                    }
                )
            )
        return out

    # ------------------------------------------------------------------ dataset build
    def build_via_dataset(self, *, persist: bool = True) -> dict[str, Any]:
        """Build the leakage-guarded L2 DC K_geom dataset from verified imported samples."""
        all_l2 = self.list_samples(tier="L2_FEMM_2D", verified_only=False, target_name=TARGET_NAME)
        excluded_details: list[dict[str, Any]] = []
        excluded_counts: dict[str, int] = {}
        candidates: list[dict[str, Any]] = []

        def _exclude(sample: dict[str, Any], reason: str, extra: dict[str, Any] | None = None) -> None:
            excluded_counts[reason] = excluded_counts.get(reason, 0) + 1
            item = {"sample_id": sample.get("sample_id"), "split": sample.get("split"), "group_id": sample.get("group_id"), "reason": reason}
            if extra:
                item.update(extra)
            excluded_details.append(item)

        for sample in all_l2:
            if not sample["verified"]:
                _exclude(sample, "unverified_run")
                continue
            if (sample.get("solver") or "") != "FEMM_CURRENT_FLOW":
                _exclude(sample, "solver_not_femm_dc_current_flow")
                continue
            if (sample.get("target_unit") not in (None, "", "1")) or sample["target_name"] != TARGET_NAME:
                _exclude(sample, "unexpected_target_contract")
                continue
            original_split = sample.get("split") or "UNASSIGNED"
            if original_split == "LAYOUT_SCAN":
                _exclude(sample, "layout_scan_excluded")
                continue
            split = _SPLIT_MAP.get(original_split)
            if split is None:
                _exclude(sample, f"unsupported_split:{original_split}")
                continue
            params = sample.get("params") if isinstance(sample.get("params"), dict) else {}
            stored_features = sample.get("features") if isinstance(sample.get("features"), dict) else {}
            try:
                key = physical_design_key(params)
                pd_hash = physical_design_hash(params)
            except (KeyError, TypeError, ValueError) as exc:
                _exclude(sample, "missing_raw_params", {"detail": str(exc)})
                continue
            computed_features: dict[str, float] | None = None
            try:
                computed_features = params_to_features(params)
            except Exception:
                computed_features = None
            features: dict[str, float] | None = None
            if all(k in stored_features for k in FEATURE_NAMES):
                try:
                    stored_vec = {k: float(stored_features[k]) for k in FEATURE_NAMES}
                    if all(math.isfinite(v) for v in stored_vec.values()):
                        if computed_features is not None:
                            mismatch = [
                                k
                                for k in FEATURE_NAMES
                                if abs(stored_vec[k] - computed_features[k]) > FEATURE_CONSISTENCY_TOL * max(1.0, abs(computed_features[k]))
                            ]
                            if mismatch:
                                _exclude(sample, "feature_param_inconsistent", {"detail": f"mismatch:{mismatch}"})
                                continue
                        features = stored_vec
                except (TypeError, ValueError):
                    features = None
            if features is None and computed_features is not None:
                if all(math.isfinite(float(computed_features[k])) for k in FEATURE_NAMES):
                    features = {k: float(computed_features[k]) for k in FEATURE_NAMES}
            if features is None:
                _exclude(sample, "missing_or_invalid_features")
                continue
            try:
                target = float(sample["target_value"])
            except (TypeError, ValueError):
                _exclude(sample, "non_finite_target")
                continue
            if not math.isfinite(target) or target <= 0:
                _exclude(sample, "non_finite_or_nonpositive_target")
                continue
            group = sample.get("group_id") or sample.get("geometry_family") or f"r{int(key['n_rows'])}_{key['pattern']}"
            candidates.append(
                {
                    "sample_id": sample["sample_id"],
                    "sample_uid": sample["sample_uid"],
                    "origin_sample_id": sample["origin_sample_id"],
                    "origin_run_id": sample["run_id"],
                    "source_id": sample["source_id"],
                    "tier": sample["tier"],
                    "solver": sample["solver"],
                    "target_name": sample["target_name"],
                    "target_unit": sample["target_unit"],
                    "target_value": target,
                    "split": split,
                    "original_split": original_split,
                    "group_id": group,
                    "geometry_family": sample.get("geometry_family") or group,
                    "features": features,
                    "params": params,
                    "physical_design_key": key,
                    "physical_design_hash": pd_hash,
                    "verified": True,
                    "state": sample.get("state"),
                }
            )

        # 1) Deduplicate repeated physical designs (repeated mesh/design rows are not independent samples).
        candidates.sort(key=lambda c: (_SPLIT_PRIORITY.get(c["split"], 9), c["sample_id"]))
        seen_designs: dict[str, dict[str, Any]] = {}
        deduped: list[dict[str, Any]] = []
        duplicates_removed = 0
        for cand in candidates:
            pd_hash = cand["physical_design_hash"]
            if pd_hash in seen_designs:
                duplicates_removed += 1
                duplicate_of = seen_designs[pd_hash]
                excluded_counts["duplicate_physical_design"] = excluded_counts.get("duplicate_physical_design", 0) + 1
                excluded_details.append(
                    {
                        "sample_id": cand["sample_id"],
                        "split": cand["original_split"],
                        "group_id": cand["group_id"],
                        "reason": "duplicate_physical_design",
                        "duplicate_of": duplicate_of["sample_id"],
                    }
                )
                continue
            seen_designs[pd_hash] = cand
            deduped.append(cand)

        # 2) Group leakage guard: a geometry family present in FIT/VAL must never appear in TEST/HOLDOUT.
        train_groups = sorted({c["group_id"] for c in deduped if c["split"] in ("FIT", "VAL")})
        train_group_set = set(train_groups)
        sample_groups_before = sorted({c["group_id"] for c in deduped})
        leakage_removed = 0
        kept: list[dict[str, Any]] = []
        for cand in deduped:
            if cand["split"] in ("TEST", "HOLDOUT") and cand["group_id"] in train_group_set:
                leakage_removed += 1
                excluded_counts["group_leakage_with_train"] = excluded_counts.get("group_leakage_with_train", 0) + 1
                excluded_details.append(
                    {
                        "sample_id": cand["sample_id"],
                        "split": cand["original_split"],
                        "group_id": cand["group_id"],
                        "reason": "group_leakage_with_train",
                    }
                )
                continue
            kept.append(cand)

        samples_sorted = sorted(kept, key=lambda c: c["sample_id"])
        split_samples: dict[str, list[dict[str, Any]]] = {k: [] for k in ("FIT", "VAL", "TEST", "HOLDOUT")}
        for cand in samples_sorted:
            split_samples[cand["split"]].append(cand)
        groups_by_split = {k: sorted({c["group_id"] for c in v}) for k, v in split_samples.items()}
        test_groups = sorted(set(groups_by_split["TEST"]) | set(groups_by_split["HOLDOUT"]))
        test_holdout_overlap = sorted(set(groups_by_split["TEST"]) & set(groups_by_split["HOLDOUT"]))

        reasons: list[str] = []
        if len(split_samples["FIT"]) < MIN_FIT_SAMPLES:
            reasons.append(f"insufficient_FIT_samples:{len(split_samples['FIT'])}<{MIN_FIT_SAMPLES}")
        if len(split_samples["VAL"]) < MIN_VAL_SAMPLES:
            reasons.append(f"insufficient_VAL_samples:{len(split_samples['VAL'])}<{MIN_VAL_SAMPLES}")
        if len(split_samples["TEST"]) < MIN_TEST_SAMPLES:
            reasons.append(f"insufficient_TEST_samples:{len(split_samples['TEST'])}<{MIN_TEST_SAMPLES}")
        if len(train_groups) < MIN_TRAIN_GROUPS:
            reasons.append(f"insufficient_training_groups:{len(train_groups)}<{MIN_TRAIN_GROUPS}")

        base = {
            "name": "via_coupon_kgeom_dc",
            "tier": "L2_FEMM_2D",
            "target_name": TARGET_NAME,
            "target_unit": TARGET_UNIT,
            "target_description": TARGET_DESCRIPTION,
            "feature_names": list(FEATURE_NAMES),
            "raw_domain_params": list(RAW_DOMAIN_PARAMS),
            "n_source_candidates": len(all_l2),
            "n_usable": len(samples_sorted),
            "n_excluded": len(excluded_details),
            "excluded": dict(sorted(excluded_counts.items())),
            "excluded_details": excluded_details,
            "leakage": {
                "duplicate_designs_removed": duplicates_removed,
                "group_leakage_removed": leakage_removed,
                "train_groups": train_groups,
                "test_groups": groups_by_split["TEST"],
                "holdout_groups": groups_by_split["HOLDOUT"],
                "train_eval_group_overlap": [],
                "test_holdout_group_overlap": test_holdout_overlap,
                "test_holdout_overlap_note": (
                    "TEST and HOLDOUT share a held-out family but are both untouched evaluation sets; "
                    "neither is ever used for fitting or model selection."
                    if test_holdout_overlap
                    else "TEST and HOLDOUT families are disjoint."
                ),
            },
            "synthetic": False,
            "hardware": HARDWARE_STATUS,
        }
        if not all_l2:
            reasons.insert(
                0,
                "no L2_FEMM_2D geometry_factor_total samples imported; run import_existing_sources() on a source with verified FEMM DC data",
            )
        if reasons:
            return _json_safe(
                {
                    **base,
                    "status": "INSUFFICIENT_DATA",
                    "dataset_id": None,
                    "data_hash": None,
                    "reasons": reasons,
                    "split_counts": {k: len(v) for k, v in split_samples.items()},
                    "groups_by_split": groups_by_split,
                    "samples": [],
                }
            )

        data_hash = _sha256_obj(
            {
                "target_name": TARGET_NAME,
                "tier": "L2_FEMM_2D",
                "solver": "FEMM_CURRENT_FLOW",
                "feature_names": list(FEATURE_NAMES),
                "raw_domain_params": list(RAW_DOMAIN_PARAMS),
                "samples": [
                    {
                        "sample_id": c["sample_id"],
                        "source_id": c["source_id"],
                        "tier": c["tier"],
                        "group_id": c["group_id"],
                        "split": c["split"],
                        "original_split": c["original_split"],
                        "target_value": round(c["target_value"], 12),
                        "features": {k: round(float(c["features"][k]), 12) for k in FEATURE_NAMES},
                        "physical_design_key": c["physical_design_key"],
                        "physical_design_hash": c["physical_design_hash"],
                    }
                    for c in samples_sorted
                ],
            }
        )
        dataset_id = f"via_coupon_kgeom_dc_{data_hash[:12]}"
        splits_summary = {
            k: {
                "n": len(v),
                "groups": groups_by_split[k],
                "sample_ids": [c["sample_id"] for c in v],
                "original_splits": sorted({c["original_split"] for c in v}),
            }
            for k, v in split_samples.items()
        }
        details = {
            "excluded": dict(sorted(excluded_counts.items())),
            "excluded_details": excluded_details,
            "leakage": base["leakage"],
            "splits": {k: {"n": len(v), "groups": groups_by_split[k], "original_splits": splits_summary[k]["original_splits"]} for k, v in split_samples.items()},
            "target_unit": TARGET_UNIT,
            "protocol": "Candidate fit on FIT, select on VAL, refit on FIT+VAL; TEST and HOLDOUT untouched.",
            "synthetic": False,
        }
        if persist:
            con = self._connect()
            try:
                with con:
                    con.execute(
                        "INSERT OR IGNORE INTO datasets (dataset_id, name, tier, target_name, status, data_hash, n_samples, n_usable,"
                        " n_excluded, feature_names_json, split_summary_json, groups_json, sample_ids_json, details_json, created_at)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            dataset_id,
                            base["name"],
                            base["tier"],
                            TARGET_NAME,
                            "READY",
                            data_hash,
                            len(all_l2),
                            len(samples_sorted),
                            len(excluded_details),
                            json.dumps(list(FEATURE_NAMES), ensure_ascii=False),
                            json.dumps(splits_summary, ensure_ascii=False, sort_keys=True),
                            json.dumps({"train": train_groups, "test": test_groups, "by_split": groups_by_split}, ensure_ascii=False, sort_keys=True),
                            json.dumps([c["sample_id"] for c in samples_sorted], ensure_ascii=False),
                            json.dumps(details, ensure_ascii=False, sort_keys=True),
                            _utc_now(),
                        ),
                    )
            finally:
                con.close()
        return _json_safe(
            {
                **base,
                "status": "READY",
                "dataset_id": dataset_id,
                "data_hash": data_hash,
                "split_counts": {k: len(v) for k, v in split_samples.items()},
                "splits": splits_summary,
                "groups_by_split": groups_by_split,
                "train_groups": train_groups,
                "test_groups": groups_by_split["TEST"],
                "holdout_groups": groups_by_split["HOLDOUT"],
                "samples": samples_sorted,
                "reasons": [],
            }
        )

    # ------------------------------------------------------------------ model fitting helpers
    def _candidate_specs(self, algorithm: str, quick: bool) -> list[dict[str, Any]]:
        if algorithm == "gpr":
            return [{"n_restarts_optimizer": 0 if quick else 2}]
        if algorithm == "ridge":
            return [{"alpha": a} for a in (0.01, 0.1, 1.0, 10.0, 100.0)]
        if algorithm == "rf":
            specs = [{"n_estimators": 40 if quick else 200, "max_depth": None}]
            if not quick:
                specs.append({"n_estimators": 200, "max_depth": 4})
            return specs
        if algorithm == "gbdt":
            return [{"n_estimators": 60 if quick else 150, "learning_rate": 0.05, "max_depth": 2}]
        if algorithm == "xgboost":
            return [{"n_estimators": 60 if quick else 200, "learning_rate": 0.05, "max_depth": 2, "subsample": 0.9}]
        if algorithm == "lightgbm":
            return [{"n_estimators": 60 if quick else 200, "learning_rate": 0.05, "num_leaves": 7, "min_child_samples": 3}]
        raise ValueError(f"unknown algorithm {algorithm!r}")

    def _fit_candidate(self, algorithm: str, hyper: dict[str, Any], X: np.ndarray, y: np.ndarray, seed: int) -> Any:
        from sklearn.pipeline import Pipeline
        from sklearn.preprocessing import StandardScaler

        n_features = X.shape[1]
        if algorithm == "gpr":
            from sklearn.gaussian_process import GaussianProcessRegressor
            from sklearn.gaussian_process.kernels import ConstantKernel, RBF, WhiteKernel

            kernel = ConstantKernel(1.0, (1e-2, 1e2)) * RBF(
                length_scale=np.full(n_features, 2.0), length_scale_bounds=(0.3, 10.0)
            ) + WhiteKernel(noise_level=2e-3, noise_level_bounds=(1e-5, 1e-1))
            estimator: Any = GaussianProcessRegressor(
                kernel=kernel,
                normalize_y=True,
                alpha=1e-8,
                n_restarts_optimizer=int(hyper.get("n_restarts_optimizer", 0)),
                random_state=seed,
            )
        elif algorithm == "ridge":
            from sklearn.linear_model import Ridge

            estimator = Ridge(alpha=float(hyper.get("alpha", 1.0)))
        elif algorithm == "rf":
            from sklearn.ensemble import RandomForestRegressor

            estimator = RandomForestRegressor(
                n_estimators=int(hyper.get("n_estimators", 40)),
                max_depth=hyper.get("max_depth"),
                min_samples_leaf=1,
                random_state=seed,
                n_jobs=1,
            )
        elif algorithm == "gbdt":
            from sklearn.ensemble import GradientBoostingRegressor

            estimator = GradientBoostingRegressor(
                n_estimators=int(hyper.get("n_estimators", 60)),
                learning_rate=float(hyper.get("learning_rate", 0.05)),
                max_depth=int(hyper.get("max_depth", 2)),
                random_state=seed,
            )
        elif algorithm == "xgboost":
            from xgboost import XGBRegressor

            estimator = XGBRegressor(
                n_estimators=int(hyper.get("n_estimators", 60)),
                learning_rate=float(hyper.get("learning_rate", 0.05)),
                max_depth=int(hyper.get("max_depth", 2)),
                subsample=float(hyper.get("subsample", 0.9)),
                colsample_bytree=1.0,
                reg_lambda=1.0,
                random_state=seed,
                n_jobs=1,
                verbosity=0,
                objective="reg:squarederror",
            )
        elif algorithm == "lightgbm":
            from lightgbm import LGBMRegressor

            estimator = LGBMRegressor(
                n_estimators=int(hyper.get("n_estimators", 60)),
                learning_rate=float(hyper.get("learning_rate", 0.05)),
                num_leaves=int(hyper.get("num_leaves", 7)),
                min_child_samples=int(hyper.get("min_child_samples", 3)),
                subsample=1.0,
                colsample_bytree=1.0,
                reg_lambda=1.0,
                random_state=seed,
                n_jobs=1,
                verbosity=-1,
                deterministic=True,
                force_row_wise=True,
            )
        else:
            raise ValueError(f"unknown algorithm {algorithm!r}")
        pipeline = Pipeline([("scaler", StandardScaler()), ("model", estimator)])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            pipeline.fit(X, y)
        return pipeline

    @staticmethod
    def _predict_with_estimator(
        pipeline: Any, X: np.ndarray, algorithm: str, residual_std: float | None = None
    ) -> tuple[np.ndarray, np.ndarray, str]:
        """Predict with a fitted Pipeline(scaler, model). Returns (mean, std, std_type)."""
        X = np.asarray(X, dtype=float)
        if X.ndim == 1:
            X = X.reshape(1, -1)
        scaler = pipeline.named_steps["scaler"]
        model = pipeline.named_steps["model"]
        Xs = scaler.transform(X)
        if algorithm == "gpr":
            mean, std = model.predict(Xs, return_std=True)
            return np.asarray(mean, dtype=float).ravel(), np.asarray(std, dtype=float).ravel(), "gpr_native_posterior"
        if algorithm == "rf":
            preds = np.vstack([np.asarray(tree.predict(Xs), dtype=float).ravel() for tree in model.estimators_])
            mean = preds.mean(axis=0)
            std = preds.std(axis=0, ddof=0)
            return mean, std, "rf_tree_ensemble_std"
        mean = np.asarray(model.predict(Xs), dtype=float).ravel()
        std_value = float(residual_std) if residual_std is not None and math.isfinite(float(residual_std)) else 0.0
        std = np.full(len(mean), max(std_value, 0.0), dtype=float)
        return mean, std, "residual_std_heuristic"

    def _predict_legacy_pipeline(self, estimator: Any, X: np.ndarray, algorithm: str) -> tuple[np.ndarray, np.ndarray]:
        """Predict with a legacy Pipeline saved by experiments.fitting (GPR with native std)."""
        X = np.asarray(X, dtype=float)
        if X.ndim == 1:
            X = X.reshape(1, -1)
        steps = getattr(estimator, "steps", None)
        if steps:
            scaler = steps[0][1]
            model = steps[-1][1]
            Xs = scaler.transform(X)
        else:
            model = estimator
            Xs = X
        if algorithm == "gpr" and hasattr(model, "predict"):
            try:
                mean, std = model.predict(Xs, return_std=True)
                return np.asarray(mean, dtype=float).ravel(), np.asarray(std, dtype=float).ravel()
            except TypeError:
                pass
        mean = np.asarray(model.predict(Xs), dtype=float).ravel()
        return mean, np.zeros_like(mean)

    @staticmethod
    def _compact_domain(dom: dict[str, Any], index: int = 0) -> dict[str, Any]:
        return _json_safe(
            {
                "in_domain": bool(dom["in_domain"][index]),
                "feature_in_domain": bool(dom["feature_in_domain"][index]),
                "raw_param_in_domain": bool(dom["raw_param_in_domain"][index]),
                "joint_feature_in_domain": bool(dom["joint_feature_in_domain"][index]),
                "outside_z": float(dom["outside_z"][index]),
                "outside_features": list(dom["outside_features"][index]),
                "raw_param_outside": list(dom["raw_param_outside"][index]),
                "raw_param_details": (dom.get("raw_param_details") or [{}] * len(dom["in_domain"]))[index],
                "joint_feature_outside": list(dom["joint_feature_outside"][index]),
                "joint_feature_details": (dom.get("joint_feature_details") or [{}] * len(dom["in_domain"]))[index],
                "decision": dom["decisions"][index],
                "fallback_to_real_simulation": bool(dom["fallback_to_real_simulation"][index]),
            }
        )

    @staticmethod
    def _per_family(rows: list[dict[str, Any]], y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, Any]:
        out: dict[str, Any] = {}
        groups: dict[str, list[int]] = {}
        for i, row in enumerate(rows):
            groups.setdefault(str(row.get("group_id")), []).append(i)
        for g, idx in sorted(groups.items()):
            out[g] = _json_safe(regression_metrics(y_true[idx], y_pred[idx]))
        return out

    def _legacy_v003_reference(self, split_rows: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        """Read-only comparison with the frozen v003 artifact when readable."""
        root = self.project_root / LEGACY_MODEL_DIR
        meta_path = root / "metadata.json"
        out: dict[str, Any] = {
            "available": False,
            "model_id": "via-coupon-kgeom-dc",
            "version": "v003",
            "artifact_dir_rel": LEGACY_MODEL_DIR,
            "note": "Read-only evaluation of the frozen v003 artifact on the same TEST/HOLDOUT samples; never refit.",
        }
        if not meta_path.exists():
            out["reason"] = "v003 metadata.json not found (read-only comparison skipped)"
            return _json_safe(out)
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            out.update(
                {
                    "available": True,
                    "model_type": meta.get("model_type"),
                    "recorded_status": "RELEASED_RESEARCH",
                    "status_scope": meta.get("status_scope"),
                    "data_hash": meta.get("data_hash"),
                    "test_groups": meta.get("test_groups"),
                    "training_groups": meta.get("training_groups"),
                    "kernel": (meta.get("hyperparameters") or {}).get("kernel"),
                    "recorded_metrics": {
                        "train": meta.get("train_metrics"),
                        "validation_holdout": meta.get("validation_metrics_holdout"),
                        "test": meta.get("test_metrics_independent"),
                    },
                }
            )
        except Exception as exc:
            out["reason"] = f"v003 metadata unreadable: {exc!r}"
            return _json_safe(out)
        model_path = root / "model.joblib"
        if not model_path.exists():
            out["evaluation_error"] = "v003 model.joblib not found; recorded metrics only"
            return _json_safe(out)
        try:
            legacy_model = joblib.load(model_path)
            feature_names = list(meta.get("feature_names") or FEATURE_NAMES)
            # Training rows for v003 domain: resolved read-only from the V1 DB by origin sample id.
            training_ids = set(meta.get("training_sample_ids") or [])
            old_samples = self.list_samples(tier="L2_FEMM_2D", verified_only=True)
            train_rows = [s for s in old_samples if s["sample_id"] in training_ids]
            for split_name in ("TEST", "HOLDOUT"):
                rows = split_rows.get(split_name) or []
                if not rows:
                    continue
                X = np.array([feature_vector(r["params"], feature_names) for r in rows], dtype=float)
                y = np.array([float(r["target_value"]) for r in rows], dtype=float)
                mean, std = self._predict_legacy_pipeline(legacy_model, X, str(meta.get("model_type") or "gpr"))
                out[f"{split_name.lower()}_metrics_same_samples"] = _json_safe(regression_metrics(y, mean))
                out[f"{split_name.lower()}_predictions"] = _json_safe(
                    [
                        {
                            "sample_id": r["sample_id"],
                            "group_id": r["group_id"],
                            "actual": float(yt),
                            "predicted": float(yp),
                            "std": float(sp),
                            "rel_error_pct": float(abs(yp - yt) / abs(yt) * 100.0) if yt else None,
                        }
                        for r, yt, yp, sp in zip(rows, y, mean, std)
                    ]
                )
                if train_rows and len(train_rows) == len(training_ids):
                    X_train = np.array([feature_vector(s["params"], feature_names) for s in train_rows], dtype=float)
                    train_params = [s["params"] for s in train_rows]
                    q_params = [r["params"] for r in rows]
                    dom = evaluate_domain(
                        X_train,
                        feature_names,
                        X,
                        train_params=train_params,
                        query_params=q_params,
                        meta=meta,
                    )
                    coverage = float(np.mean(dom["in_domain"])) if dom["in_domain"] else 0.0
                    out[f"{split_name.lower()}_domain_coverage"] = coverage
                    out[f"{split_name.lower()}_out_of_domain"] = [rows[i]["sample_id"] for i, ok in enumerate(dom["in_domain"]) if not ok]
                else:
                    out[f"{split_name.lower()}_domain_coverage"] = None
                    out[f"{split_name.lower()}_domain_note"] = "v003 training rows unavailable in V1 DB; domain coverage not re-evaluated"
        except Exception as exc:
            out["evaluation_error"] = repr(exc)
        return _json_safe(out)

    def _legacy_model_reference_from_db(self) -> list[dict[str, Any]]:
        out = []
        for m in self.list_models(kind="legacy_imported"):
            out.append(
                {
                    "model_uid": m["model_uid"],
                    "model_id": m["model_id"],
                    "version": m["version"],
                    "model_type": m.get("algorithm"),
                    "recorded_status": m.get("status"),
                    "status_note": "Historical V0 registry status imported read-only; not a V1 Data Lab status.",
                    "created_at": m.get("created_at"),
                    "artifact_path": m.get("artifact_path"),
                }
            )
        return _json_safe(out)

    # ------------------------------------------------------------------ training
    def _next_version(self, con: sqlite3.Connection) -> str:
        versions = [r[0] for r in con.execute("SELECT version FROM models WHERE kind='data_lab'")]
        nums = []
        for v in versions:
            m = _VERSION_RE.match(str(v))
            if m:
                nums.append(int(m.group(1)))
        return f"v{(max(nums) + 1) if nums else 1:03d}"

    def train_model(
        self,
        algorithm: str = "gpr",
        seed: int = 42,
        version: str | None = None,
        quick: bool = False,
        *,
        notes: str = "",
    ) -> dict[str, Any]:
        """Train one DC K_geom surrogate version, save artifacts, register DB rows.

        Returns structured status dictionaries (never raises for invalid algorithm,
        missing optional dependency, insufficient data, or version collision):
        ``INVALID_ALGORITHM`` / ``ALGORITHM_UNAVAILABLE`` / ``INSUFFICIENT_DATA`` /
        ``VERSION_EXISTS`` / ``TRAINING_FAILED`` / ``OK``.
        """
        algo = str(algorithm).lower().strip()
        if algo not in ALLOWED_ALGORITHMS:
            return _json_safe(
                {
                    "status": "INVALID_ALGORITHM",
                    "algorithm": algorithm,
                    "allowed": list(ALLOWED_ALGORITHMS),
                    "reason": f"unsupported algorithm {algorithm!r}; allowed: {list(ALLOWED_ALGORITHMS)}",
                    "version": None,
                    "hardware": HARDWARE_STATUS,
                }
            )
        if algo == "xgboost":
            try:
                import xgboost  # noqa: F401
            except Exception as exc:
                return _json_safe(
                    {
                        "status": "ALGORITHM_UNAVAILABLE",
                        "algorithm": algo,
                        "reason": f"optional dependency xgboost unavailable: {exc!r}",
                        "version": None,
                        "hardware": HARDWARE_STATUS,
                    }
                )
        if algo == "lightgbm":
            try:
                import lightgbm  # noqa: F401
            except Exception as exc:
                return _json_safe(
                    {
                        "status": "ALGORITHM_UNAVAILABLE",
                        "algorithm": algo,
                        "reason": f"optional dependency lightgbm unavailable: {exc!r}",
                        "version": None,
                        "hardware": HARDWARE_STATUS,
                    }
                )

        ds = self.build_via_dataset()
        if ds["status"] != "READY":
            return _json_safe(
                {
                    "status": "INSUFFICIENT_DATA",
                    "algorithm": algo,
                    "version": None,
                    "dataset_status": ds["status"],
                    "reasons": ds.get("reasons", []),
                    "split_counts": ds.get("split_counts"),
                    "hardware": HARDWARE_STATUS,
                }
            )

        con = self._connect()
        try:
            if version is None:
                ver = self._next_version(con)
            else:
                ver = str(version)
                if not _VERSION_NAME_RE.match(ver):
                    return _json_safe(
                        {
                            "status": "INVALID_VERSION",
                            "algorithm": algo,
                            "version": ver,
                            "reason": "version must match ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$",
                            "hardware": HARDWARE_STATUS,
                        }
                    )
                exists = con.execute("SELECT 1 FROM models WHERE kind='data_lab' AND version=?", (ver,)).fetchone()
                if exists is not None:
                    return _json_safe(
                        {
                            "status": "VERSION_EXISTS",
                            "algorithm": algo,
                            "version": ver,
                            "reason": f"refusing to overwrite existing Data Lab model version {ver}; previous artifacts preserved",
                            "hardware": HARDWARE_STATUS,
                        }
                    )
        finally:
            con.close()
        artifact_dir = self.models_dir / ver
        if artifact_dir.exists():
            return _json_safe(
                {
                    "status": "VERSION_EXISTS",
                    "algorithm": algo,
                    "version": ver,
                    "reason": f"artifact directory already exists: {artifact_dir.name}; refusing to overwrite",
                    "hardware": HARDWARE_STATUS,
                }
            )

        by_split: dict[str, list[dict[str, Any]]] = {k: [] for k in ("FIT", "VAL", "TEST", "HOLDOUT")}
        for s in ds["samples"]:
            by_split[s["split"]].append(s)
        for k in by_split:
            by_split[k].sort(key=lambda s: s["sample_id"])

        def _arrays(rows: list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray, list[str]]:
            X = np.array([[float(r["features"][f]) for f in FEATURE_NAMES] for r in rows], dtype=float)
            y = np.array([float(r["target_value"]) for r in rows], dtype=float)
            return X, y, [r["sample_id"] for r in rows]

        X_fit, y_fit, ids_fit = _arrays(by_split["FIT"])
        X_val, y_val, ids_val = _arrays(by_split["VAL"])
        X_test, y_test, ids_test = _arrays(by_split["TEST"])
        X_hold, y_hold, ids_hold = _arrays(by_split["HOLDOUT"])

        # Runtime leakage assertions (build_via_dataset already guarded; double-check here).
        if (set(ids_fit) & set(ids_val)) or (set(ids_fit + ids_val) & set(ids_test)) or (set(ids_fit + ids_val) & set(ids_hold)) or (set(ids_test) & set(ids_hold)):
            return _json_safe({"status": "LEAKAGE_DETECTED", "reason": "sample id overlap across splits", "hardware": HARDWARE_STATUS})
        train_groups = {r["group_id"] for r in by_split["FIT"] + by_split["VAL"]}
        if train_groups & {r["group_id"] for r in by_split["TEST"] + by_split["HOLDOUT"]}:
            return _json_safe({"status": "LEAKAGE_DETECTED", "reason": "group overlap between train and evaluation splits", "hardware": HARDWARE_STATUS})

        specs = self._candidate_specs(algo, quick)
        candidates: list[dict[str, Any]] = []
        fitted_candidates: list[tuple[int, dict[str, Any], Any, dict[str, Any]]] = []
        for idx, hyper in enumerate(specs):
            try:
                est = self._fit_candidate(algo, hyper, X_fit, y_fit, seed)
                mean_val, std_val, std_type = self._predict_with_estimator(est, X_val, algo, None)
                val_metrics = regression_metrics(y_val, mean_val)
                entry = {
                    "index": idx,
                    "hyperparameters": hyper,
                    "val_metrics": _json_safe(val_metrics),
                    "status": "FIT_OK",
                }
                candidates.append(entry)
                if math.isfinite(float(val_metrics["rmse"])):
                    fitted_candidates.append((idx, hyper, est, val_metrics))
            except Exception as exc:
                candidates.append({"index": idx, "hyperparameters": hyper, "status": "FIT_FAILED", "error": repr(exc)})
        if not fitted_candidates:
            return _json_safe(
                {
                    "status": "TRAINING_FAILED",
                    "algorithm": algo,
                    "version": ver,
                    "reason": "all candidate configurations failed to fit",
                    "candidates": candidates,
                    "hardware": HARDWARE_STATUS,
                }
            )
        fitted_candidates.sort(key=lambda t: (float(t[3]["rmse"]), t[0]))
        best_idx, best_hyper, _best_fit_est, best_val_metrics = fitted_candidates[0]

        X_train = np.vstack([X_fit, X_val])
        y_train = np.concatenate([y_fit, y_val])
        ids_train = ids_fit + ids_val
        train_rows = by_split["FIT"] + by_split["VAL"]
        train_rows_sorted = sorted(train_rows, key=lambda s: s["sample_id"])
        try:
            final_est = self._fit_candidate(algo, best_hyper, X_train, y_train, seed)
        except Exception as exc:
            return _json_safe(
                {
                    "status": "TRAINING_FAILED",
                    "algorithm": algo,
                    "version": ver,
                    "reason": f"refit on FIT+VAL failed: {exc!r}",
                    "candidates": candidates,
                    "hardware": HARDWARE_STATUS,
                }
            )

        # Residual-std heuristic uncertainty for algorithms without native posterior/tree spread.
        train_pred_tmp, _, _ = self._predict_with_estimator(final_est, X_train, algo, None)
        residual_rmse = float(np.sqrt(np.mean((y_train - train_pred_tmp) ** 2)))
        residual_std = max(residual_rmse, 1e-9)
        meta_residual = residual_std if algo not in ("gpr", "rf") else None

        std_type_used = ""

        def _pred(rows_X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            nonlocal std_type_used
            mean, std, stype = self._predict_with_estimator(final_est, rows_X, algo, meta_residual)
            std_type_used = stype
            return mean, std

        train_mean, train_std = _pred(X_train)
        fit_mean, fit_std = _pred(X_fit)
        val_mean, val_std = _pred(X_val)
        test_mean, test_std = _pred(X_test)
        hold_mean, hold_std = _pred(X_hold) if len(y_hold) else (np.array([]), np.array([]))

        m_fit = regression_metrics(y_fit, fit_mean)
        m_val = regression_metrics(y_val, val_mean)
        m_train = regression_metrics(y_train, train_mean)
        m_test = regression_metrics(y_test, test_mean)
        m_hold = regression_metrics(y_hold, hold_mean) if len(y_hold) else None

        # Physics baseline (K = 1 -> R_dc_ideal * 1)
        b_fit = regression_metrics(y_fit, np.ones_like(y_fit))
        b_val = regression_metrics(y_val, np.ones_like(y_val))
        b_train = regression_metrics(y_train, np.ones_like(y_train))
        b_test = regression_metrics(y_test, np.ones_like(y_test))
        b_hold = regression_metrics(y_hold, np.ones_like(y_hold)) if len(y_hold) else None

        # Applicability domain from training rows (FIT+VAL) only.
        train_params = [r["params"] for r in train_rows_sorted]
        raw_domain = build_raw_param_domain(train_params)
        joint_support = build_joint_feature_support(train_params, train_features=X_train, feature_names=FEATURE_NAMES)
        outside_z_limit = 1.0
        dom_val = evaluate_domain(
            X_train, FEATURE_NAMES, X_val, train_params=train_params, query_params=[r["params"] for r in by_split["VAL"]],
            raw_param_domain=raw_domain, joint_feature_support=joint_support, outside_z_limit=outside_z_limit, raw_param_abs_tol=RAW_PARAM_ABS_TOL,
        )
        dom_test = evaluate_domain(
            X_train, FEATURE_NAMES, X_test, train_params=train_params, query_params=[r["params"] for r in by_split["TEST"]],
            raw_param_domain=raw_domain, joint_feature_support=joint_support, outside_z_limit=outside_z_limit, raw_param_abs_tol=RAW_PARAM_ABS_TOL,
        )
        if len(y_hold):
            dom_hold = evaluate_domain(
                X_train, FEATURE_NAMES, X_hold, train_params=train_params, query_params=[r["params"] for r in by_split["HOLDOUT"]],
                raw_param_domain=raw_domain, joint_feature_support=joint_support, outside_z_limit=outside_z_limit, raw_param_abs_tol=RAW_PARAM_ABS_TOL,
            )
        else:
            dom_hold = None

        def _coverage(dom: dict[str, Any] | None) -> float | None:
            if not dom or not dom["in_domain"]:
                return None
            return float(np.mean(dom["in_domain"]))

        cov_val = _coverage(dom_val)
        cov_test = _coverage(dom_test)
        cov_hold = _coverage(dom_hold)

        def _in_domain_metrics(y_true: np.ndarray, y_pred: np.ndarray, dom: dict[str, Any] | None) -> dict[str, Any] | None:
            if dom is None:
                return None
            mask = np.array(dom["in_domain"], dtype=bool)
            if not mask.any():
                return _json_safe({"n": 0, "note": "no in-domain samples in split"})
            return _json_safe(regression_metrics(y_true[mask], y_pred[mask]))

        # Gate: same accuracy thresholds as repository acceptance_gate + full domain coverage on TEST/HOLDOUT.
        test_gate = acceptance_gate(m_test, len(y_test))
        hold_gate = acceptance_gate(m_hold, len(y_hold)) if m_hold is not None else None
        test_domain_ok = cov_test is not None and cov_test >= 1.0 - 1e-12
        hold_domain_ok = (cov_hold is not None and cov_hold >= 1.0 - 1e-12) if m_hold is not None else True
        hold_accuracy_ok = bool(hold_gate["pass"]) if hold_gate is not None else True
        gate_passed = bool(test_gate["pass"] and test_domain_ok and hold_accuracy_ok and hold_domain_ok)
        status = "CANDIDATE_RESEARCH_ONLY" if gate_passed else "UNVERIFIED"
        if gate_passed:
            status_reason = "TEST accuracy+domain gate and HOLDOUT accuracy+domain gate passed; research-only candidate, never released."
        else:
            failed = []
            if not test_gate["pass"]:
                failed.append(f"test_accuracy:{test_gate['checks']}")
            if not test_domain_ok:
                failed.append(f"test_domain_coverage:{cov_test}")
            if not hold_accuracy_ok:
                failed.append(f"holdout_accuracy:{hold_gate['checks'] if hold_gate else None}")
            if not hold_domain_ok:
                failed.append(f"holdout_domain_coverage:{cov_hold}")
            status_reason = "UNVERIFIED: " + "; ".join(failed)

        # Per-family metrics (model + physics baseline)
        per_family_test = {
            "model": self._per_family(by_split["TEST"], y_test, test_mean),
            "physics_baseline": self._per_family(by_split["TEST"], y_test, np.ones_like(y_test)),
        }
        per_family_holdout = (
            {
                "model": self._per_family(by_split["HOLDOUT"], y_hold, hold_mean),
                "physics_baseline": self._per_family(by_split["HOLDOUT"], y_hold, np.ones_like(y_hold)),
            }
            if len(y_hold)
            else {"model": {}, "physics_baseline": {}}
        )

        created_at = _utc_now()
        code_sha = _module_sha256()
        model_uid = f"data_lab:{ver}"
        name = f"kgeom-dc-{algo}-{ver}"
        version_info = {
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "sklearn": __import__("sklearn").__version__,
            "joblib": joblib.__version__,
            "xgboost": None,
            "lightgbm": None,
        }
        try:
            import xgboost

            version_info["xgboost"] = xgboost.__version__
        except Exception:
            pass
        try:
            import lightgbm

            version_info["lightgbm"] = lightgbm.__version__
        except Exception:
            pass

        legacy_ref = self._legacy_v003_reference(by_split)
        scale_effective = dom_test.get("feature_scale_effective")
        if not isinstance(scale_effective, dict) or not scale_effective:
            _eff = np.where(
                X_train.std(axis=0) < 1e-12,
                0.05 * np.maximum(np.maximum(np.abs(X_train.min(axis=0)), np.abs(X_train.max(axis=0))), 1e-6),
                X_train.std(axis=0),
            )
            scale_effective = dict(zip(FEATURE_NAMES, _eff.tolist()))
        applicability_meta = {
            "feature_min": dict(zip(FEATURE_NAMES, X_train.min(axis=0).tolist())),
            "feature_max": dict(zip(FEATURE_NAMES, X_train.max(axis=0).tolist())),
            "feature_mean": dict(zip(FEATURE_NAMES, X_train.mean(axis=0).tolist())),
            "feature_std": dict(zip(FEATURE_NAMES, X_train.std(axis=0).tolist())),
            "feature_scale_effective": {k: float(v) for k, v in scale_effective.items()},
            "outside_z_limit": outside_z_limit,
            "raw_param_domain": raw_domain,
            "raw_param_abs_tol": RAW_PARAM_ABS_TOL,
        }

        def _split_prediction_rows(rows: list[dict[str, Any]], mean: np.ndarray, std: np.ndarray, dom: dict[str, Any] | None) -> list[dict[str, Any]]:
            out_rows = []
            for i, r in enumerate(rows):
                yt = float(r["target_value"])
                yp = float(mean[i])
                entry = {
                    "sample_id": r["sample_id"],
                    "run_id": r["origin_run_id"],
                    "group_id": r["group_id"],
                    "actual": yt,
                    "predicted": yp,
                    "std": float(std[i]),
                    "abs_error": abs(yp - yt),
                    "rel_error_pct": (abs(yp - yt) / abs(yt) * 100.0) if yt else None,
                    "in_domain": bool(dom["in_domain"][i]) if dom is not None else None,
                }
                if dom is not None:
                    entry["domain"] = self._compact_domain(dom, i)
                out_rows.append(entry)
            return _json_safe(out_rows)

        metrics_summary = {
            "fit": _json_safe(m_fit),
            "val": _json_safe(m_val),
            "train": _json_safe(m_train),
            "test": _json_safe(m_test),
            "holdout": _json_safe(m_hold),
            "physics_baseline": {
                "fit": _json_safe(b_fit),
                "val": _json_safe(b_val),
                "train": _json_safe(b_train),
                "test": _json_safe(b_test),
                "holdout": _json_safe(b_hold),
            },
            "domain_coverage": {"val": cov_val, "test": cov_test, "holdout": cov_hold},
            "gate": {
                "passed": gate_passed,
                "test": test_gate,
                "holdout": hold_gate,
                "test_domain_ok": test_domain_ok,
                "holdout_domain_ok": hold_domain_ok,
                "min_domain_coverage": 1.0,
            },
            "status": status,
        }
        metadata = {
            "model_uid": model_uid,
            "model_id": LAB_MODEL_ID,
            "version": ver,
            "name": name,
            "kind": "data_lab",
            "algorithm": algo,
            "model_type": algo,
            "target_name": TARGET_NAME,
            "target_unit": TARGET_UNIT,
            "target_description": TARGET_DESCRIPTION,
            "physics_equation": PHYSICS_EQUATION,
            "feature_names": list(FEATURE_NAMES),
            "raw_domain_params": list(RAW_DOMAIN_PARAMS),
            "hyperparameters": best_hyper,
            "selected_candidate_index": best_idx,
            "candidate_comparison": candidates,
            "seed": int(seed),
            "quick": bool(quick),
            "std_type": std_type_used,
            "residual_std": residual_std if meta_residual is not None else None,
            "training_sample_ids": sorted(ids_train),
            "fit_sample_ids": sorted(ids_fit),
            "val_sample_ids": sorted(ids_val),
            "test_sample_ids": sorted(ids_test),
            "holdout_sample_ids": sorted(ids_hold),
            "training_groups": sorted(train_groups),
            "test_groups": sorted({r["group_id"] for r in by_split["TEST"]}),
            "holdout_groups": sorted({r["group_id"] for r in by_split["HOLDOUT"]}),
            "training_params": train_params,
            "training_features": X_train.tolist(),
            "applicability_domain": applicability_meta,
            "raw_param_domain": raw_domain,
            "raw_param_abs_tol": RAW_PARAM_ABS_TOL,
            "joint_feature_support": joint_support,
            "joint_feature_rule": dom_test.get("joint_feature_rule"),
            "joint_feature_constraints": dom_test.get("joint_feature_constraints"),
            "dataset_id": ds["dataset_id"],
            "data_hash": ds["data_hash"],
            "metrics": metrics_summary,
            "code_sha256": code_sha,
            "source_hash": code_sha,
            "module_path": "src/planarmag/studio/data_lab.py",
            "versions": version_info,
            "created_at": created_at,
            "status": status,
            "gate_passed": gate_passed,
            "status_reason": status_reason,
            "scope": MODEL_SCOPE,
            "scope_detail": MODEL_SCOPE_DETAIL,
            "scope_forbidden": list(SCOPE_FORBIDDEN),
            "scope_note": SCOPE_NOTE,
            "hardware": HARDWARE_STATUS,
            "not_for_production": True,
            "never_released": True,
            "notes": notes,
        }
        evaluation = {
            "model_uid": model_uid,
            "model_id": LAB_MODEL_ID,
            "name": name,
            "version": ver,
            "algorithm": algo,
            "quick": bool(quick),
            "seed": int(seed),
            "status": status,
            "status_reason": status_reason,
            "hyperparameters": best_hyper,
            "dataset_id": ds["dataset_id"],
            "data_hash": ds["data_hash"],
            "code_sha256": code_sha,
            "metrics": metrics_summary,
            "per_family": {"test": per_family_test, "holdout": per_family_holdout},
            "domain": {
                "test_coverage": cov_test,
                "holdout_coverage": cov_hold,
                "val_coverage": cov_val,
                "test_in_domain_only_metrics": _in_domain_metrics(y_test, test_mean, dom_test),
                "holdout_in_domain_only_metrics": _in_domain_metrics(y_hold, hold_mean, dom_hold),
                "test_applicability": dom_test,
                "holdout_applicability": dom_hold,
            },
            "test_predictions": _split_prediction_rows(by_split["TEST"], test_mean, test_std, dom_test),
            "holdout_predictions": _split_prediction_rows(by_split["HOLDOUT"], hold_mean, hold_std, dom_hold),
            "val_predictions": _split_prediction_rows(by_split["VAL"], val_mean, val_std, dom_val),
            "physics_baseline_equation": "K=1 -> R_dc_eff = R_dc_ideal(params)",
            "legacy_v003_reference": legacy_ref,
            "scope": MODEL_SCOPE,
            "scope_note": SCOPE_NOTE,
            "hardware": HARDWARE_STATUS,
            "created_at": created_at,
        }

        # Claim the version directory atomically (mkdir fails if another process created it).
        try:
            artifact_dir.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return _json_safe(
                {
                    "status": "VERSION_EXISTS",
                    "algorithm": algo,
                    "version": ver,
                    "reason": "artifact directory appeared concurrently; refusing to overwrite",
                    "hardware": HARDWARE_STATUS,
                }
            )
        try:
            bundle = {"model": final_est, "algorithm": algo, "feature_names": list(FEATURE_NAMES), "version": ver, "name": name}
            joblib.dump(bundle, artifact_dir / "model.joblib")
            _write_json_atomic(artifact_dir / "metadata.json", metadata)
            _write_json_atomic(artifact_dir / "evaluation.json", evaluation)
            manifest = {
                "files": {
                    "model.joblib": _sha256_file(artifact_dir / "model.joblib"),
                    "metadata.json": _sha256_file(artifact_dir / "metadata.json"),
                    "evaluation.json": _sha256_file(artifact_dir / "evaluation.json"),
                },
                "created_at": created_at,
                "version": ver,
                "algorithm": algo,
                "data_hash": ds["data_hash"],
                "code_sha256": code_sha,
                "status": status,
                "hardware": HARDWARE_STATUS,
            }
            _write_json_atomic(artifact_dir / "artifact_manifest.json", manifest)

            metrics_payload = {
                "test": _json_safe(m_test),
                "holdout": _json_safe(m_hold),
                "val": _json_safe(m_val),
                "train": _json_safe(m_train),
                "physics_baseline": metrics_summary["physics_baseline"],
                "domain_coverage": metrics_summary["domain_coverage"],
                "gate": metrics_summary["gate"],
                "per_family": {"test": per_family_test, "holdout": per_family_holdout},
                "legacy_v003_same_samples": {
                    "test": legacy_ref.get("test_metrics_same_samples"),
                    "holdout": legacy_ref.get("holdout_metrics_same_samples"),
                    "test_domain_coverage": legacy_ref.get("test_domain_coverage"),
                    "holdout_domain_coverage": legacy_ref.get("holdout_domain_coverage"),
                },
            }
            domain_payload = {
                "applicability_domain": applicability_meta,
                "raw_param_domain": raw_domain,
                "raw_param_abs_tol": RAW_PARAM_ABS_TOL,
                "joint_feature_support": joint_support,
                "joint_feature_rule": metadata["joint_feature_rule"],
                "joint_feature_constraints": metadata["joint_feature_constraints"],
                "domain_coverage": metrics_summary["domain_coverage"],
            }
            split_metric_rows = [
                ("fit", m_fit, None, {"physics_baseline": _json_safe(b_fit)}),
                ("val", m_val, cov_val, {"physics_baseline": _json_safe(b_val)}),
                ("train", m_train, None, {"physics_baseline": _json_safe(b_train)}),
                ("test", m_test, cov_test, {"physics_baseline": _json_safe(b_test), "per_family": per_family_test, "in_domain_only": evaluation["domain"]["test_in_domain_only_metrics"]}),
            ]
            if m_hold is not None:
                split_metric_rows.append(
                    ("holdout", m_hold, cov_hold, {"physics_baseline": _json_safe(b_hold), "per_family": per_family_holdout, "in_domain_only": evaluation["domain"]["holdout_in_domain_only_metrics"]})
                )
            con = self._connect()
            try:
                with con:
                    con.execute(
                        "INSERT INTO models (model_uid, model_id, version, name, kind, algorithm, target_name, status, scope,"
                        " artifact_path, metadata_json, metrics_json, domain_json, data_hash, source_hash, code_sha256, dataset_id,"
                        " created_at, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            model_uid,
                            LAB_MODEL_ID,
                            ver,
                            name,
                            "data_lab",
                            algo,
                            TARGET_NAME,
                            status,
                            MODEL_SCOPE,
                            f"models/{ver}",
                            json.dumps(_json_safe(metadata), ensure_ascii=False, sort_keys=True),
                            json.dumps(_json_safe(metrics_payload), ensure_ascii=False, sort_keys=True),
                            json.dumps(_json_safe(domain_payload), ensure_ascii=False, sort_keys=True),
                            ds["data_hash"],
                            code_sha,
                            code_sha,
                            ds["dataset_id"],
                            created_at,
                            notes,
                        ),
                    )
                    for split_name, m, cov, extra in split_metric_rows:
                        con.execute(
                            "INSERT INTO model_metrics (model_uid, split, n, r2, mape_pct, max_abs_rel_error_pct, rmse, mae, domain_coverage, metrics_json)"
                            " VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (
                                model_uid,
                                split_name,
                                int(m["n"]),
                                float(m["r2"]) if math.isfinite(float(m["r2"])) else None,
                                float(m["mape_pct"]) if math.isfinite(float(m["mape_pct"])) else None,
                                float(m["max_abs_rel_error_pct"]) if math.isfinite(float(m["max_abs_rel_error_pct"])) else None,
                                float(m["rmse"]) if math.isfinite(float(m["rmse"])) else None,
                                float(m["mae"]) if math.isfinite(float(m["mae"])) else None,
                                float(cov) if cov is not None else None,
                                json.dumps(_json_safe({"metrics": m, **extra}), ensure_ascii=False, sort_keys=True),
                            ),
                        )
            finally:
                con.close()
        except Exception as exc:
            # Roll back artifacts created for this brand-new version; prior versions are untouched.
            import shutil

            shutil.rmtree(artifact_dir, ignore_errors=True)
            return _json_safe(
                {
                    "status": "TRAINING_FAILED",
                    "algorithm": algo,
                    "version": ver,
                    "reason": f"artifact/DB persistence failed and partial version directory was removed: {exc!r}",
                    "hardware": HARDWARE_STATUS,
                }
            )

        return _json_safe(
            {
                "status": "OK",
                "model_status": status,
                "status_reason": status_reason,
                "model_uid": model_uid,
                "model_id": LAB_MODEL_ID,
                "name": name,
                "version": ver,
                "algorithm": algo,
                "quick": bool(quick),
                "seed": int(seed),
                "artifact_dir": str(artifact_dir),
                "artifact_dir_relative": f"models/{ver}",
                "model_path": str(artifact_dir / "model.joblib"),
                "metadata_path": str(artifact_dir / "metadata.json"),
                "evaluation_path": str(artifact_dir / "evaluation.json"),
                "manifest_path": str(artifact_dir / "artifact_manifest.json"),
                "dataset_id": ds["dataset_id"],
                "data_hash": ds["data_hash"],
                "code_sha256": code_sha,
                "hyperparameters": best_hyper,
                "std_type": std_type_used,
                "residual_std": residual_std if meta_residual is not None else None,
                "n_samples": {
                    "fit": len(ids_fit),
                    "val": len(ids_val),
                    "train": len(ids_train),
                    "test": len(ids_test),
                    "holdout": len(ids_hold),
                },
                "split_metrics": {
                    "fit": _json_safe(m_fit),
                    "val": _json_safe(m_val),
                    "train": _json_safe(m_train),
                    "test": _json_safe(m_test),
                    "holdout": _json_safe(m_hold),
                },
                "test_metrics": _json_safe(m_test),
                "holdout_metrics": _json_safe(m_hold),
                "physics_baseline": metrics_summary["physics_baseline"],
                "per_family": {"test": per_family_test, "holdout": per_family_holdout},
                "domain": {
                    "test_coverage": cov_test,
                    "holdout_coverage": cov_hold,
                    "val_coverage": cov_val,
                    "test_in_domain_only_metrics": evaluation["domain"]["test_in_domain_only_metrics"],
                    "holdout_in_domain_only_metrics": evaluation["domain"]["holdout_in_domain_only_metrics"],
                },
                "gate": metrics_summary["gate"],
                "candidates": candidates,
                "legacy_v003": legacy_ref,
                "scope": MODEL_SCOPE,
                "scope_detail": MODEL_SCOPE_DETAIL,
                "scope_forbidden": list(SCOPE_FORBIDDEN),
                "scope_note": SCOPE_NOTE,
                "created_at": created_at,
                "hardware": HARDWARE_STATUS,
            }
        )

    # ------------------------------------------------------------------ registry queries
    def _decode_model_row(self, row: sqlite3.Row, *, include_metrics_rows: bool = True) -> dict[str, Any]:
        d = dict(row)
        out = {
            "model_uid": d["model_uid"],
            "model_id": d["model_id"],
            "version": d["version"],
            "name": d["name"],
            "kind": d["kind"],
            "algorithm": d["algorithm"],
            "target_name": d["target_name"],
            "status": d["status"],
            "scope": d["scope"],
            "artifact_path": d["artifact_path"],
            "data_hash": d["data_hash"],
            "source_hash": d["source_hash"],
            "code_sha256": d["code_sha256"],
            "dataset_id": d["dataset_id"],
            "created_at": d["created_at"],
            "notes": d["notes"],
            "metadata": _loads(d["metadata_json"], {}),
            "metrics": _loads(d["metrics_json"], {}),
            "domain": _loads(d["domain_json"], {}),
        }
        artifact_dir = self._artifact_dir_for(out)
        out["artifact_dir_resolved"] = str(artifact_dir) if artifact_dir else None
        out["artifact_exists"] = bool(artifact_dir and (artifact_dir / "model.joblib").exists())
        if include_metrics_rows:
            con = self._connect()
            try:
                rows = con.execute("SELECT * FROM model_metrics WHERE model_uid=? ORDER BY split", (d["model_uid"],)).fetchall()
            finally:
                con.close()
            out["metrics_by_split"] = {
                r["split"]: _json_safe(
                    {
                        "n": r["n"],
                        "r2": r["r2"],
                        "mape_pct": r["mape_pct"],
                        "max_abs_rel_error_pct": r["max_abs_rel_error_pct"],
                        "rmse": r["rmse"],
                        "mae": r["mae"],
                        "domain_coverage": r["domain_coverage"],
                        "details": _loads(r["metrics_json"], {}),
                    }
                )
                for r in rows
            }
        return _json_safe(out)

    def _artifact_dir_for(self, row: dict[str, Any]) -> Path | None:
        if row.get("kind") != "data_lab":
            return None
        rel = row.get("artifact_path") or f"models/{row.get('version')}"
        p = Path(rel)
        if not p.is_absolute():
            p = self.workspace / p
        return p

    def get_model(self, version_or_name: str, *, include_metrics_rows: bool = True) -> dict[str, Any] | None:
        """Resolve a model by exact uid, Data Lab version, name, algorithm, or legacy id."""
        key = str(version_or_name)
        con = self._connect()
        try:
            row = con.execute("SELECT * FROM models WHERE model_uid=?", (key,)).fetchone()
            if row is None:
                row = con.execute(
                    "SELECT * FROM models WHERE kind='data_lab' AND version=? ORDER BY created_at DESC LIMIT 1", (key,)
                ).fetchone()
            if row is None:
                row = con.execute(
                    "SELECT * FROM models WHERE kind='data_lab' AND name=? ORDER BY created_at DESC, version DESC LIMIT 1", (key,)
                ).fetchone()
            if row is None:
                row = con.execute(
                    "SELECT * FROM models WHERE kind='data_lab' AND lower(algorithm)=lower(?) ORDER BY created_at DESC, version DESC LIMIT 1",
                    (key,),
                ).fetchone()
            if row is None:
                row = con.execute(
                    "SELECT * FROM models WHERE kind='legacy_imported' AND (model_id=? OR version=?) ORDER BY created_at DESC, version DESC LIMIT 1",
                    (key, key),
                ).fetchone()
        finally:
            con.close()
        if row is None:
            return None
        return self._decode_model_row(row, include_metrics_rows=include_metrics_rows)

    def list_models(self, kind: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        """List registered models (Data Lab and imported legacy rows) without payload blobs."""
        clauses: list[str] = []
        args: list[Any] = []
        if kind is not None:
            clauses.append("kind = ?")
            args.append(kind)
        if status is not None:
            clauses.append("status = ?")
            args.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        con = self._connect()
        try:
            rows = con.execute(f"SELECT * FROM models{where} ORDER BY kind, created_at, version", args).fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            d = dict(r)
            metrics = _loads(d["metrics_json"], {})
            domain = _loads(d["domain_json"], {})
            summary = {
                "model_uid": d["model_uid"],
                "model_id": d["model_id"],
                "version": d["version"],
                "name": d["name"],
                "kind": d["kind"],
                "algorithm": d["algorithm"],
                "target_name": d["target_name"],
                "status": d["status"],
                "scope": d["scope"],
                "artifact_path": d["artifact_path"],
                "data_hash": d["data_hash"],
                "code_sha256": d["code_sha256"],
                "dataset_id": d["dataset_id"],
                "created_at": d["created_at"],
                "notes": d["notes"],
                "legacy": d["kind"] != "data_lab",
                "metrics_summary": {
                    "test": metrics.get("test"),
                    "holdout": metrics.get("holdout"),
                    "val": metrics.get("val"),
                    "domain_coverage": metrics.get("domain_coverage"),
                    "gate_passed": (metrics.get("gate") or {}).get("passed") if isinstance(metrics.get("gate"), dict) else None,
                }
                if d["kind"] == "data_lab"
                else {"recorded": metrics},
                "domain_coverage": metrics.get("domain_coverage") if d["kind"] == "data_lab" else domain,
            }
            out.append(_json_safe(summary))
        return out

    # ------------------------------------------------------------------ compare / report
    def compare_models(self) -> dict[str, Any]:
        """Compare all Data Lab versions by metrics, domain coverage, status and trained date."""
        models = [m for m in self.list_models(kind="data_lab")]
        legacy = self._legacy_model_reference_from_db()
        rows = []
        for m in models:
            test = (m["metrics_summary"].get("test") or {}) if isinstance(m["metrics_summary"], dict) else {}
            hold = (m["metrics_summary"].get("holdout") or {}) if isinstance(m["metrics_summary"], dict) else {}
            cov = m["metrics_summary"].get("domain_coverage") or {}
            rows.append(
                {
                    "model_uid": m["model_uid"],
                    "version": m["version"],
                    "name": m["name"],
                    "algorithm": m["algorithm"],
                    "status": m["status"],
                    "created_at": m["created_at"],
                    "dataset_id": m["dataset_id"],
                    "data_hash": m["data_hash"],
                    "artifact_path": m["artifact_path"],
                    "scope": m["scope"],
                    "test": test,
                    "holdout": hold,
                    "domain_coverage": cov,
                    "gate_passed": (m["metrics_summary"].get("gate_passed") if isinstance(m["metrics_summary"], dict) else None),
                }
            )

        def _rank(metric_split: str, metric_key: str) -> list[dict[str, Any]]:
            ranked = []
            for r in rows:
                val = (r.get(metric_split) or {}).get(metric_key)
                if isinstance(val, (int, float)) and math.isfinite(float(val)):
                    ranked.append((float(val), r["version"], r["algorithm"]))
            ranked.sort()
            return [{"version": v, "algorithm": a, metric_key: val} for val, v, a in ranked]

        best = None
        eligible = [r for r in rows if r["status"] == "CANDIDATE_RESEARCH_ONLY"]
        pool = eligible or rows
        if pool:
            def _key(r: dict[str, Any]) -> tuple[float, str]:
                v = (r.get("test") or {}).get("rmse")
                return (float(v) if isinstance(v, (int, float)) else float("inf"), r["version"])

            best_row = sorted(pool, key=_key)[0]
            best = {
                "version": best_row["version"],
                "name": best_row["name"],
                "algorithm": best_row["algorithm"],
                "status": best_row["status"],
                "test_rmse": (best_row.get("test") or {}).get("rmse"),
                "test_r2": (best_row.get("test") or {}).get("r2"),
                "note": "Ranked among CANDIDATE_RESEARCH_ONLY models if any; research-only, never released.",
            }
        return _json_safe(
            {
                "status": "OK",
                "generated_at": _utc_now(),
                "count": len(rows),
                "models": rows,
                "best_model": best,
                "ranking_test_rmse": _rank("test", "rmse"),
                "ranking_test_mape": _rank("test", "mape_pct"),
                "ranking_holdout_mape": _rank("holdout", "mape_pct"),
                "legacy_reference": legacy,
                "legacy_note": "Legacy V0 registry rows are historical metadata only; not trained or predicted by Data Lab.",
                "scope_note": SCOPE_NOTE,
                "hardware": HARDWARE_STATUS,
            }
        )

    def model_report(self, *, write: bool = False) -> dict[str, Any]:
        """Structured model-lab report (optionally written to workspace/model_report.json)."""
        compare = self.compare_models()
        stats = self.stats()
        rows = compare["models"]
        by_algorithm: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            by_algorithm.setdefault(str(r["algorithm"]), []).append(
                {
                    "version": r["version"],
                    "status": r["status"],
                    "test_r2": (r["test"] or {}).get("r2"),
                    "test_mape_pct": (r["test"] or {}).get("mape_pct"),
                    "test_max_abs_rel_error_pct": (r["test"] or {}).get("max_abs_rel_error_pct"),
                    "holdout_mape_pct": (r["holdout"] or {}).get("mape_pct"),
                    "domain_coverage": r["domain_coverage"],
                    "created_at": r["created_at"],
                }
            )
        status_counts: dict[str, int] = {}
        for r in rows:
            status_counts[r["status"]] = status_counts.get(r["status"], 0) + 1
        report = {
            "status": "OK",
            "generated_at": _utc_now(),
            "workspace": str(self.workspace),
            "db_path": str(self.db_path),
            "schema_version": SCHEMA_VERSION,
            "data_summary": {
                "runs": stats["runs"],
                "samples": stats["samples"],
                "verified_samples": stats["verified_samples"],
                "unverified_samples": stats["unverified_samples"],
                "by_tier": stats["by_tier"],
                "datasets": stats["datasets"],
                "predictions_logged": stats["predictions_logged"],
            },
            "model_count": len(rows),
            "status_counts": status_counts,
            "algorithms": by_algorithm,
            "best_model": compare["best_model"],
            "models": rows,
            "legacy_reference": compare["legacy_reference"],
            "limitations": [
                "Training data is limited to the verified L2 FEMM DC via-coupon K_geom samples in the imported factory database; no real L4 experiments exist.",
                "Models are research-only DC K_geom surrogates (fixed-0V 2-D current-flow + analytical barrel).",
                "NOT valid for AC/eddy-current loss, thermal, coupled-barrel, 3-D field or manufacturing decisions.",
                "Status is at most CANDIDATE_RESEARCH_ONLY; hardware NOT_RELEASED.",
            ],
            "scope": MODEL_SCOPE,
            "scope_note": SCOPE_NOTE,
            "hardware": HARDWARE_STATUS,
        }
        report = _json_safe(report)
        if write:
            _write_json_atomic(self.workspace / "model_report.json", report)
            report["written_to"] = str(self.workspace / "model_report.json")
        return report

    # ------------------------------------------------------------------ prediction
    def _log_prediction(
        self,
        con: sqlite3.Connection,
        model_uid: str | None,
        version: str | None,
        in_domain: bool,
        use_model: bool,
        decision: str,
        predicted_k: float | None,
        predicted_std: float | None,
        input_payload: dict[str, Any],
        output_payload: dict[str, Any],
        reason: str | None,
    ) -> tuple[int, dict[str, Any]]:
        now = _utc_now()
        out = _json_safe(dict(output_payload))
        with con:
            cur = con.execute(
                "INSERT INTO predictions (model_uid, version, requested_at, in_domain, use_model, decision, predicted_k, predicted_std, input_json, output_json, reason)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    model_uid,
                    version,
                    now,
                    int(in_domain),
                    int(use_model),
                    decision,
                    predicted_k,
                    predicted_std,
                    json.dumps(_json_safe(input_payload), ensure_ascii=False, sort_keys=True),
                    json.dumps(out, ensure_ascii=False, sort_keys=True),
                    reason,
                ),
            )
            pid = int(cur.lastrowid)
            out["prediction_id"] = pid
            out["logged"] = True
            out["logged_at"] = now
            con.execute(
                "UPDATE predictions SET output_json=? WHERE prediction_id=?",
                (json.dumps(out, ensure_ascii=False, sort_keys=True), pid),
            )
        return pid, out

    def _scope_violations(self, raw: dict[str, Any] | None, feat: Any, extra: dict[str, Any]) -> list[str]:
        violations: list[str] = []
        sources: list[dict[str, Any]] = [extra]
        if isinstance(raw, dict):
            sources.append(raw)
        if isinstance(feat, dict):
            sources.append(feat)
        for src in sources:
            for k, v in src.items():
                key = str(k).lower()
                if key in _FREQUENCY_KEYS and isinstance(v, (int, float)) and not isinstance(v, bool) and v and v > 0:
                    violations.append(f"non_dc_frequency:{k}={v}")
                if key in _SCOPE_KEYS and isinstance(v, str) and v.strip():
                    token = v.strip().lower().replace(" ", "_").replace("-", "_")
                    if token not in _ALLOWED_SCOPE_TOKENS:
                        violations.append(f"unsupported_scope:{k}={v}")
        return violations

    def _features_from_raw(self, raw: dict[str, Any]) -> dict[str, float] | None:
        params = dict(raw)
        if "n_vias" not in params and params.get("n_rows") is not None and params.get("n_cols") is not None:
            try:
                params["n_vias"] = int(params["n_rows"]) * int(params["n_cols"])
            except (TypeError, ValueError):
                return None
        try:
            f = params_to_features(params)
            if all(k in f and math.isfinite(float(f[k])) for k in FEATURE_NAMES):
                return {k: float(f[k]) for k in FEATURE_NAMES}
        except Exception:
            return None
        return None

    def _build_query_inputs(
        self, features: Any, raw_params: Any, extra: dict[str, Any]
    ) -> tuple[np.ndarray | None, dict[str, Any] | None, dict[str, Any] | None, list[str]]:
        """Return (Xq, raw_dict, feature_dict, missing_reasons)."""
        reasons: list[str] = []
        raw: dict[str, Any] | None = None
        feat_dict: dict[str, Any] | None = None
        feat_seq: list[Any] | None = None

        if isinstance(raw_params, dict):
            raw = dict(raw_params)
        elif raw_params is not None:
            reasons.append("raw_params_not_a_mapping")

        if isinstance(features, dict):
            fdict = dict(features)
            looks_like_design = ("pattern" in fdict) or ("pitch_x_mm" in fdict) or ("n_cols" in fdict)
            has_all_features = all(k in fdict for k in FEATURE_NAMES)
            if raw is None and looks_like_design:
                raw = dict(fdict)
            if has_all_features:
                feat_dict = fdict
            elif looks_like_design and raw is not None:
                # features computed from raw below
                pass
            elif not has_all_features and looks_like_design:
                raw = dict(fdict) if raw is None else raw
            else:
                feat_dict = fdict  # partial feature dict -> reported missing below
        elif isinstance(features, (list, tuple, np.ndarray)):
            feat_seq = list(np.asarray(features, dtype=object).ravel()) if isinstance(features, np.ndarray) else list(features)
        elif features is not None:
            reasons.append("features_not_a_mapping_or_sequence")

        # Raw params may also carry the canonical 8 features; if features absent, compute from raw.
        if feat_dict is None and feat_seq is None and raw is not None:
            computed = self._features_from_raw(raw)
            if computed is not None:
                feat_dict = computed
            else:
                reasons.append("missing_or_uncomputable_features_from_raw_params")

        if feat_dict is not None:
            missing = [k for k in FEATURE_NAMES if k not in feat_dict]
            if missing and raw is not None:
                computed = self._features_from_raw(raw)
                if computed is not None:
                    feat_dict = computed
                    missing = []
            if missing:
                reasons.append(f"missing_feature_keys:{missing}")
                return None, raw, feat_dict, reasons
            try:
                vec = [float(feat_dict[k]) for k in FEATURE_NAMES]
            except (TypeError, ValueError):
                reasons.append("non_numeric_feature_values")
                return None, raw, feat_dict, reasons
            if not all(math.isfinite(v) for v in vec):
                reasons.append("non_finite_feature_values")
                return None, raw, feat_dict, reasons
            return np.array([vec], dtype=float), raw, feat_dict, reasons

        if feat_seq is not None:
            if len(feat_seq) != len(FEATURE_NAMES):
                reasons.append(f"feature_sequence_length:{len(feat_seq)}!={len(FEATURE_NAMES)}")
                return None, raw, None, reasons
            try:
                vec = [float(v) for v in feat_seq]
            except (TypeError, ValueError):
                reasons.append("non_numeric_feature_values")
                return None, raw, None, reasons
            if not all(math.isfinite(v) for v in vec):
                reasons.append("non_finite_feature_values")
                return None, raw, None, reasons
            return np.array([vec], dtype=float), raw, None, reasons

        if not reasons:
            reasons.append("missing_features")
        return None, raw, feat_dict, reasons

    def predict(
        self,
        version_or_name: str,
        features: Any = None,
        raw_params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Domain-gated prediction for a Data Lab DC K_geom surrogate.

        Out-of-domain queries (feature box, raw-parameter box or joint-feature
        support from ``planarmag.experiments.domain``), missing/invalid inputs,
        and non-DC scope requests always return
        ``decision='OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION'`` with ``use_model=False``.
        """
        extra = {k: v for k, v in kwargs.items() if v is not None}
        con = self._connect()
        try:
            model = self.get_model(str(version_or_name), include_metrics_rows=False)
            if model is None:
                payload = {
                    "status": "MODEL_NOT_FOUND",
                    "decision": "MODEL_NOT_FOUND",
                    "use_model": False,
                    "in_domain": False,
                    "requested": str(version_or_name),
                    "reason": f"model {version_or_name!r} not found in Data Lab registry",
                    "fallback": "REAL_SIMULATION_REQUIRED",
                    "scope": MODEL_SCOPE,
                    "scope_note": SCOPE_NOTE,
                    "hardware": HARDWARE_STATUS,
                }
                _, out = self._log_prediction(
                    con, None, None, False, False, "MODEL_NOT_FOUND", None, None,
                    {"features": features, "raw_params": raw_params, **extra}, payload, payload["reason"],
                )
                return _json_safe(out)
            if model["kind"] != "data_lab":
                payload = {
                    "status": "MODEL_NOT_PREDICTABLE_LEGACY_IMPORT",
                    "decision": "MODEL_NOT_PREDICTABLE_LEGACY_IMPORT",
                    "use_model": False,
                    "in_domain": False,
                    "requested": str(version_or_name),
                    "model_uid": model["model_uid"],
                    "reason": (
                        "Imported legacy V0 registry rows are historical metadata only; "
                        "Data Lab predict() only serves V1 data_lab model artifacts."
                    ),
                    "fallback": "REAL_SIMULATION_REQUIRED",
                    "scope": MODEL_SCOPE,
                    "scope_note": SCOPE_NOTE,
                    "hardware": HARDWARE_STATUS,
                }
                _, out = self._log_prediction(
                    con, model["model_uid"], model["version"], False, False, "MODEL_NOT_PREDICTABLE_LEGACY_IMPORT", None, None,
                    {"features": features, "raw_params": raw_params, **extra}, payload, payload["reason"],
                )
                return _json_safe(out)

            meta = model["metadata"]
            artifact_dir = Path(model["artifact_dir_resolved"] or (self.workspace / "models" / model["version"]))
            base_trace = {
                "model_uid": model["model_uid"],
                "version": model["version"],
                "name": model["name"],
                "algorithm": model["algorithm"],
                "model_status": model["status"],
                "scope": MODEL_SCOPE,
                "scope_detail": MODEL_SCOPE_DETAIL,
                "scope_forbidden": list(SCOPE_FORBIDDEN),
                "scope_note": SCOPE_NOTE,
                "status_note": "Research surrogate only; never released; hardware NOT_RELEASED.",
                "artifact_path": model["artifact_path"],
                "data_hash": model["data_hash"],
                "code_sha256": model["code_sha256"],
                "model_created_at": model["created_at"],
                "hardware": HARDWARE_STATUS,
            }
            # Scope guard (only DC coupon queries are accepted)
            violations = self._scope_violations(raw_params if isinstance(raw_params, dict) else None, features, extra)
            if violations:
                payload = {
                    "status": DOMAIN_FALLBACK_DECISION,
                    "decision": DOMAIN_FALLBACK_DECISION,
                    "in_domain": False,
                    "use_model": False,
                    "scope_violation": True,
                    "fallback_reason": "OUT_OF_SCOPE_NON_DC_COUPON_APPLICATION",
                    "reasons": violations + ["model_scope_is_dc_l2_coupon_only"],
                    "reason": "Request is outside the DC L2 coupon scope of this surrogate; use real AC/thermal/coupled solvers instead.",
                    "prediction": None,
                    "std": None,
                    "uncertainty": {"available": False, "std": None, "reason": "out_of_scope_non_dc_coupon"},
                    "fallback": "REAL_SIMULATION_REQUIRED",
                    **base_trace,
                }
                _, out = self._log_prediction(
                    con, model["model_uid"], model["version"], False, False, DOMAIN_FALLBACK_DECISION, None, None,
                    {"features": features, "raw_params": raw_params, **extra}, payload, payload["reason"],
                )
                return _json_safe(out)

            Xq, raw, feat_dict, input_reasons = self._build_query_inputs(features, raw_params, extra)
            if Xq is None:
                payload = {
                    "status": DOMAIN_FALLBACK_DECISION,
                    "decision": DOMAIN_FALLBACK_DECISION,
                    "in_domain": False,
                    "use_model": False,
                    "fallback_reason": "MISSING_OR_INVALID_FEATURES",
                    "reasons": input_reasons,
                    "reason": "Cannot evaluate the applicability domain without a valid 8-D feature vector; fallback to real simulation.",
                    "prediction": None,
                    "std": None,
                    "uncertainty": {"available": False, "std": None, "reason": "missing_or_invalid_features"},
                    "domain": None,
                    "fallback": "REAL_SIMULATION_REQUIRED",
                    **base_trace,
                }
                _, out = self._log_prediction(
                    con, model["model_uid"], model["version"], False, False, DOMAIN_FALLBACK_DECISION, None, None,
                    {"features": features, "raw_params": raw_params, **extra}, payload, payload["reason"],
                )
                return _json_safe(out)

            if not artifact_dir.exists() or not (artifact_dir / "model.joblib").exists():
                payload = {
                    "status": "MODEL_ARTIFACT_MISSING",
                    "decision": "MODEL_ARTIFACT_MISSING",
                    "in_domain": False,
                    "use_model": False,
                    "reason": f"model artifact not found: {artifact_dir / 'model.joblib'}",
                    "prediction": None,
                    "std": None,
                    "uncertainty": {"available": False, "std": None, "reason": "artifact_missing"},
                    "fallback": "REAL_SIMULATION_REQUIRED",
                    **base_trace,
                }
                _, out = self._log_prediction(
                    con, model["model_uid"], model["version"], False, False, "MODEL_ARTIFACT_MISSING", None, None,
                    {"features": features, "raw_params": raw_params, **extra}, payload, payload["reason"],
                )
                return _json_safe(out)

            # Applicability domain: reuse the repository domain module (feature box + raw params + joint support).
            X_train = np.asarray(meta.get("training_features") or [], dtype=float)
            train_params = meta.get("training_params") or []
            raw_domain = meta.get("raw_param_domain") or {}
            support = meta.get("joint_feature_support")
            outside_z_limit = float((meta.get("applicability_domain") or {}).get("outside_z_limit", 1.0))
            raw_domain_input: dict[str, Any] = raw if isinstance(raw, dict) else {}
            try:
                dom = evaluate_domain(
                    X_train,
                    FEATURE_NAMES,
                    Xq,
                    query_params=[raw_domain_input],
                    train_params=train_params,
                    raw_param_domain=raw_domain,
                    outside_z_limit=outside_z_limit,
                    raw_param_abs_tol=RAW_PARAM_ABS_TOL,
                    joint_feature_support=support,
                )
            except Exception as exc:
                payload = {
                    "status": DOMAIN_FALLBACK_DECISION,
                    "decision": DOMAIN_FALLBACK_DECISION,
                    "in_domain": False,
                    "use_model": False,
                    "fallback_reason": "DOMAIN_CHECK_FAILED",
                    "reasons": [repr(exc)],
                    "reason": "Applicability-domain evaluation failed; conservative fallback to real simulation.",
                    "prediction": None,
                    "std": None,
                    "uncertainty": {"available": False, "std": None, "reason": "domain_check_failed"},
                    "domain": None,
                    "fallback": "REAL_SIMULATION_REQUIRED",
                    **base_trace,
                }
                _, out = self._log_prediction(
                    con, model["model_uid"], model["version"], False, False, DOMAIN_FALLBACK_DECISION, None, None,
                    {"features": features, "raw_params": raw_params, **extra}, payload, payload["reason"],
                )
                return _json_safe(out)

            compact = self._compact_domain(dom, 0)
            if not compact["in_domain"]:
                reasons: list[str] = []
                if compact["outside_features"]:
                    reasons.append(f"feature_out_of_domain:{compact['outside_features']}")
                if compact["raw_param_outside"]:
                    reasons.append(f"raw_param_out_of_domain:{compact['raw_param_outside']}")
                if compact["joint_feature_outside"]:
                    reasons.append(f"joint_feature_out_of_domain:{compact['joint_feature_outside']}")
                if not reasons:
                    reasons.append("domain_rejected")
                payload = {
                    "status": DOMAIN_FALLBACK_DECISION,
                    "decision": DOMAIN_FALLBACK_DECISION,
                    "in_domain": False,
                    "use_model": False,
                    "fallback_reason": "OUT_OF_APPLICABILITY_DOMAIN",
                    "reasons": reasons,
                    "reason": "Query is outside the model applicability domain (feature/raw-parameter/joint support); fallback to real simulation.",
                    "prediction": None,
                    "std": None,
                    "uncertainty": {"available": False, "std": None, "reason": "out_of_domain_fallback_to_real_simulation"},
                    "domain": compact,
                    "domain_gate": "planarmag.experiments.domain.evaluate_domain (feature + raw params + joint support)",
                    "fallback": "REAL_SIMULATION_REQUIRED",
                    **base_trace,
                }
                _, out = self._log_prediction(
                    con, model["model_uid"], model["version"], False, False, DOMAIN_FALLBACK_DECISION, None, None,
                    {"features": features, "raw_params": raw_params, **extra}, payload, "; ".join(reasons),
                )
                return _json_safe(out)

            # In domain -> load artifact and predict.
            try:
                bundle = joblib.load(artifact_dir / "model.joblib")
                estimator = bundle["model"] if isinstance(bundle, dict) else bundle
                mean, std, std_type = self._predict_with_estimator(
                    estimator, Xq, str(model["algorithm"]), meta.get("residual_std")
                )
                k_pred = float(mean[0])
                k_std = float(std[0])
            except Exception as exc:
                payload = {
                    "status": "PREDICTION_FAILED",
                    "decision": DOMAIN_FALLBACK_DECISION,
                    "in_domain": True,
                    "use_model": False,
                    "reason": f"model artifact failed to predict: {exc!r}",
                    "prediction": None,
                    "std": None,
                    "uncertainty": {"available": False, "std": None, "reason": "artifact_prediction_failed"},
                    "domain": compact,
                    "fallback": "REAL_SIMULATION_REQUIRED",
                    **base_trace,
                }
                _, out = self._log_prediction(
                    con, model["model_uid"], model["version"], True, False, "PREDICTION_FAILED", None, None,
                    {"features": features, "raw_params": raw_params, **extra}, payload, payload["reason"],
                )
                return _json_safe(out)

            uncertainty_note = {
                "gpr_native_posterior": "Gaussian process posterior std (normalized-y target K_geom).",
                "rf_tree_ensemble_std": "Std across random-forest tree predictions; not a calibrated confidence interval.",
                "residual_std_heuristic": "Constant in-sample training residual RMSE; heuristic only, not calibrated.",
            }.get(std_type, std_type)
            physical: dict[str, Any] | None = None
            if isinstance(raw, dict):
                try:
                    r_ideal = float(ideal_total_dc_resistance_ohm(raw))
                    physical = {
                        "R_dc_ideal_ohm": r_ideal,
                        "R_dc_eff_pred_ohm": r_ideal * k_pred,
                        "equation": PHYSICS_EQUATION,
                        "note": "Analytical R_dc_ideal from raw params; K_pred from DC via-coupon surrogate. Research only.",
                    }
                except Exception:
                    physical = None
            payload = {
                "status": "OK",
                "decision": DOMAIN_IN_DECISION,
                "in_domain": True,
                "use_model": True,
                "prediction": k_pred,
                "predicted_K": k_pred,
                "predicted_k": k_pred,
                "unit": "1",
                "std": k_std,
                "uncertainty": {"available": True, "std": k_std, "type": std_type, "note": uncertainty_note},
                "physical_baseline": physical,
                "domain": compact,
                "domain_gate": "planarmag.experiments.domain.evaluate_domain (feature + raw params + joint support)",
                "fallback": None,
                "features_used": {k: float(Xq[0][i]) for i, k in enumerate(FEATURE_NAMES)},
                "raw_params_used": raw if isinstance(raw, dict) else None,
                "reason": "In domain; DC via-coupon K_geom research prediction.",
                **base_trace,
            }
            _, out = self._log_prediction(
                con, model["model_uid"], model["version"], True, True, DOMAIN_IN_DECISION, k_pred, k_std,
                {"features": features, "raw_params": raw_params, **extra}, payload, payload["reason"],
            )
            return _json_safe(out)
        finally:
            con.close()


# --------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m planarmag.studio.data_lab", description="PM-DOS V1 Data Lab (research only; hardware NOT_RELEASED)")
    parser.add_argument("--workspace", default=None, help="Data Lab workspace dir (default: <project>/artifacts/v1_studio/data_lab)")
    parser.add_argument("--project-root", default=None, help="Project root for read-only legacy sources")
    parser.add_argument("--import", dest="do_import", action="store_true", help="Read-only import of legacy factory DBs (idempotent)")
    parser.add_argument("--build-dataset", action="store_true", help="Build/verify the L2 DC K_geom dataset")
    parser.add_argument("--train", choices=list(ALLOWED_ALGORITHMS), default=None, help="Train one algorithm on the dataset")
    parser.add_argument("--quick", action="store_true", help="Use reduced search/model size for fast training")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--version", default=None)
    parser.add_argument("--stats", action="store_true", help="Print DB statistics")
    parser.add_argument("--compare", action="store_true", help="Compare trained model versions")
    parser.add_argument("--report", action="store_true", help="Print (and write) the model-lab report")
    parser.add_argument("--list-models", action="store_true")
    parser.add_argument("--predict", default=None, metavar="VERSION_OR_NAME")
    parser.add_argument("--features-json", default=None, help="JSON feature dict/value list for --predict")
    parser.add_argument("--params-json", default=None, help="JSON raw-params dict for --predict")
    args = parser.parse_args(argv)

    workspace = args.workspace or str(_default_workspace())
    lab = DataLab(workspace, project_root=args.project_root)
    outputs: list[Any] = []
    if args.do_import:
        outputs.append(lab.import_existing_sources())
    if args.build_dataset:
        ds = lab.build_via_dataset()
        ds_public = {k: v for k, v in ds.items() if k != "samples"}
        ds_public["samples"] = [
            {k: s[k] for k in ("sample_id", "split", "original_split", "group_id", "target_value", "features")}
            for s in ds.get("samples", [])
        ]
        outputs.append(ds_public)
    if args.train:
        outputs.append(lab.train_model(args.train, seed=args.seed, version=args.version, quick=args.quick))
    if args.predict:
        feat = json.loads(args.features_json) if args.features_json else None
        params = json.loads(args.params_json) if args.params_json else None
        outputs.append(lab.predict(args.predict, feat, params))
    if args.list_models:
        outputs.append({"models": lab.list_models()})
    if args.compare:
        outputs.append(lab.compare_models())
    if args.report:
        outputs.append(lab.model_report(write=True))
    if args.stats or not outputs:
        outputs.append(lab.stats())
    print(_strict_dumps(outputs[0] if len(outputs) == 1 else outputs, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
