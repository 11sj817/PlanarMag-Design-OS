"""SQLite-backed structured store for the Simulation Data Factory and model registry.

Structured numeric/engineering data live here; literature full text is kept in
separate files and cataloged with metadata.  SQLite is chosen because it is
available in the standard library, supports transactions and JSON queries and is
adequate for the small, high-value V0.1 datasets.  The schema is versioned via
``PRAGMA user_version`` and can later be migrated or exported to Parquet.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  tier TEXT NOT NULL,
  solver TEXT NOT NULL,
  solver_version TEXT,
  physics TEXT,
  status TEXT NOT NULL,
  converged INTEGER NOT NULL DEFAULT 0,
  geometry_version TEXT,
  material_version TEXT,
  operating_point_version TEXT,
  geometry_hash TEXT,
  settings_json TEXT,
  mesh_json TEXT,
  source TEXT,
  artifact_dir TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS samples (
  sample_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  tier TEXT NOT NULL,
  solver TEXT NOT NULL,
  target_name TEXT NOT NULL,
  target_value REAL NOT NULL,
  target_unit TEXT,
  features_json TEXT NOT NULL,
  params_json TEXT NOT NULL,
  group_id TEXT,
  split TEXT NOT NULL DEFAULT 'UNASSIGNED',
  source TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(run_id) REFERENCES runs(run_id)
);
CREATE INDEX IF NOT EXISTS idx_samples_target ON samples(target_name);
CREATE INDEX IF NOT EXISTS idx_samples_tier ON samples(tier);
CREATE INDEX IF NOT EXISTS idx_samples_run ON samples(run_id);
CREATE TABLE IF NOT EXISTS models (
  model_id TEXT NOT NULL,
  version TEXT NOT NULL,
  target_name TEXT NOT NULL,
  model_type TEXT NOT NULL,
  status TEXT NOT NULL,
  metrics_json TEXT,
  validation_json TEXT,
  data_hash TEXT,
  artifact_dir TEXT,
  notes TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(model_id, version)
);
CREATE TABLE IF NOT EXISTS active_rounds (
  round_id TEXT PRIMARY KEY,
  target_name TEXT NOT NULL,
  model_id TEXT,
  model_version TEXT,
  acquisition TEXT,
  budget INTEGER,
  selected_json TEXT,
  status TEXT,
  created_at TEXT NOT NULL
);
"""


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SimulationStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=30.0)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con

    def _init_schema(self) -> None:
        con = self._connect()
        try:
            # Avoid a no-op write transaction on an already-initialized DB.
            # Previously every read-only report/figure open rewrote
            # PRAGMA user_version and bumped the SQLite change counter, making
            # the tracked database binary differ even though no row changed.
            current_version = con.execute("PRAGMA user_version").fetchone()[0]
            tables = {
                row[0]
                for row in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            }
            if current_version == SCHEMA_VERSION and {"runs", "samples", "models", "active_rounds"} <= tables:
                return
            con.executescript(_SCHEMA)
            con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            con.commit()
        finally:
            con.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        con = self._connect()
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    # ------------------------------------------------------------------ runs
    def upsert_run(self, run: dict[str, Any]) -> None:
        cols = [
            "run_id",
            "project_id",
            "tier",
            "solver",
            "solver_version",
            "physics",
            "status",
            "converged",
            "geometry_version",
            "material_version",
            "operating_point_version",
            "geometry_hash",
            "settings_json",
            "mesh_json",
            "source",
            "artifact_dir",
            "created_at",
        ]
        vals = dict(run)
        vals.setdefault("created_at", now_utc())
        vals["converged"] = int(bool(vals.get("converged", False)))
        for k in ("settings_json", "mesh_json"):
            if not isinstance(vals.get(k), str):
                vals[k] = json.dumps(vals.get(k) or {}, ensure_ascii=False, sort_keys=True)
        vals.setdefault("geometry_version", "0.1.0")
        vals.setdefault("material_version", "0.1.0")
        vals.setdefault("operating_point_version", "0.1.0")
        placeholders = ",".join("?" for _ in cols)
        sql = f"INSERT OR REPLACE INTO runs ({','.join(cols)}) VALUES ({placeholders})"
        with self.transaction() as con:
            con.execute(sql, [vals.get(c) for c in cols])

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        con = self._connect()
        try:
            row = con.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            return self._decode_run(row) if row else None
        finally:
            con.close()

    @staticmethod
    def _decode_run(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for k in ("settings_json", "mesh_json"):
            try:
                d[k[:-5]] = json.loads(d.pop(k) or "{}")
            except Exception:
                pass
        return d

    # --------------------------------------------------------------- samples
    def add_samples(self, samples: Iterable[dict[str, Any]]) -> int:
        cols = [
            "sample_id",
            "run_id",
            "tier",
            "solver",
            "target_name",
            "target_value",
            "target_unit",
            "features_json",
            "params_json",
            "group_id",
            "split",
            "source",
            "created_at",
        ]
        rows = []
        for s in samples:
            vals = dict(s)
            vals.setdefault("created_at", now_utc())
            vals.setdefault("split", "UNASSIGNED")
            vals.setdefault("target_unit", None)
            vals["features_json"] = vals["features_json"] if isinstance(vals["features_json"], str) else json.dumps(vals["features_json"], ensure_ascii=False, sort_keys=True)
            vals["params_json"] = vals["params_json"] if isinstance(vals["params_json"], str) else json.dumps(vals["params_json"], ensure_ascii=False, sort_keys=True)
            rows.append([vals.get(c) for c in cols])
        placeholders = ",".join("?" for _ in cols)
        with self.transaction() as con:
            con.executemany(f"INSERT OR REPLACE INTO samples ({','.join(cols)}) VALUES ({placeholders})", rows)
        return len(rows)

    @staticmethod
    def _decode_sample(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["features"] = json.loads(d.pop("features_json") or "{}")
        d["params"] = json.loads(d.pop("params_json") or "{}")
        return d

    def get_samples(
        self,
        *,
        target_name: str | None = None,
        tier: str | None = None,
        solver: str | None = None,
        split: str | None = None,
        run_id: str | None = None,
        group_id: str | None = None,
        project_id: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = []
        args: list[Any] = []
        if target_name:
            clauses.append("s.target_name = ?")
            args.append(target_name)
        if tier:
            clauses.append("s.tier = ?")
            args.append(tier)
        if solver:
            clauses.append("s.solver = ?")
            args.append(solver)
        if split:
            clauses.append("s.split = ?")
            args.append(split)
        if run_id:
            clauses.append("s.run_id = ?")
            args.append(run_id)
        if group_id:
            clauses.append("s.group_id = ?")
            args.append(group_id)
        if project_id:
            clauses.append("r.project_id = ?")
            args.append(project_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        sql = (
            "SELECT s.*, r.project_id, r.status AS run_status, r.converged AS run_converged, r.artifact_dir "
            "FROM samples s JOIN runs r ON r.run_id = s.run_id" + where + " ORDER BY s.created_at, s.sample_id"
        )
        con = self._connect()
        try:
            return [self._decode_sample(r) for r in con.execute(sql, args)]
        finally:
            con.close()

    def search_samples(
        self,
        *,
        target_name: str | None = None,
        tier: str | None = None,
        solver: str | None = None,
        project_id: str | None = None,
        param_filters: dict[str, Any] | None = None,
        feature_filters: dict[str, Any] | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Structured field search.

        Filters map a field name to a scalar (equality) or ``[min, max]`` range
        (either end may be ``None``).  ``param_filters`` query the design vector,
        ``feature_filters`` query the model feature vector.
        """
        key_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
        clauses: list[str] = []
        args: list[Any] = []
        if target_name:
            clauses.append("s.target_name = ?")
            args.append(target_name)
        if tier:
            clauses.append("s.tier = ?")
            args.append(tier)
        if solver:
            clauses.append("s.solver = ?")
            args.append(solver)
        if project_id:
            clauses.append("r.project_id = ?")
            args.append(project_id)
        for column, filters in (("params_json", param_filters or {}), ("features_json", feature_filters or {})):
            for key, cond in filters.items():
                if not key_re.match(key):
                    raise ValueError(f"invalid filter field name: {key!r}")
                path = f"$.{key}"
                if isinstance(cond, (list, tuple)) and len(cond) == 2:
                    lo, hi = cond
                    if lo is not None:
                        clauses.append(f"json_extract(s.{column}, ?) >= ?")
                        args.extend([path, lo])
                    if hi is not None:
                        clauses.append(f"json_extract(s.{column}, ?) <= ?")
                        args.extend([path, hi])
                else:
                    clauses.append(f"json_extract(s.{column}, ?) = ?")
                    args.extend([path, cond])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        sql = (
            "SELECT s.*, r.project_id, r.status AS run_status, r.converged AS run_converged, r.artifact_dir "
            "FROM samples s JOIN runs r ON r.run_id = s.run_id" + where + f" ORDER BY s.created_at, s.sample_id LIMIT {int(limit)}"
        )
        con = self._connect()
        try:
            return [self._decode_sample(r) for r in con.execute(sql, args)]
        finally:
            con.close()

    def update_split(self, sample_ids: Iterable[str], split: str) -> int:
        ids = list(sample_ids)
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self.transaction() as con:
            cur = con.execute(f"UPDATE samples SET split=? WHERE sample_id IN ({placeholders})", [split, *ids])
            return cur.rowcount

    # ---------------------------------------------------------------- models
    def upsert_model(self, model: dict[str, Any]) -> None:
        cols = [
            "model_id",
            "version",
            "target_name",
            "model_type",
            "status",
            "metrics_json",
            "validation_json",
            "data_hash",
            "artifact_dir",
            "notes",
            "created_at",
            "updated_at",
        ]
        vals = dict(model)
        ts = now_utc()
        vals.setdefault("created_at", ts)
        vals["updated_at"] = ts
        for k in ("metrics_json", "validation_json"):
            if not isinstance(vals.get(k), str):
                vals[k] = json.dumps(vals.get(k) or {}, ensure_ascii=False, sort_keys=True)
        placeholders = ",".join("?" for _ in cols)
        with self.transaction() as con:
            con.execute(f"INSERT OR REPLACE INTO models ({','.join(cols)}) VALUES ({placeholders})", [vals.get(c) for c in cols])

    def get_model(self, model_id: str, version: str | None = None) -> dict[str, Any] | None:
        con = self._connect()
        try:
            if version:
                row = con.execute("SELECT * FROM models WHERE model_id=? AND version=?", (model_id, version)).fetchone()
            else:
                row = con.execute("SELECT * FROM models WHERE model_id=? ORDER BY created_at DESC, version DESC LIMIT 1", (model_id,)).fetchone()
            return self._decode_model(row) if row else None
        finally:
            con.close()

    @staticmethod
    def _decode_model(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["metrics"] = json.loads(d.pop("metrics_json") or "{}")
        d["validation"] = json.loads(d.pop("validation_json") or "{}")
        return d

    def list_models(self, model_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        clauses = []
        args: list[Any] = []
        if model_id:
            clauses.append("model_id = ?")
            args.append(model_id)
        if status:
            clauses.append("status = ?")
            args.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        con = self._connect()
        try:
            return [self._decode_model(r) for r in con.execute(f"SELECT * FROM models{where} ORDER BY created_at, version", args)]
        finally:
            con.close()

    def update_model_evaluation(self, model_id: str, version: str, *, metrics_key: str, metrics: dict[str, Any], validation_key: str | None = None, validation: dict[str, Any] | None = None) -> None:
        current = self.get_model(model_id, version)
        if not current:
            raise KeyError(f"model {model_id} {version} not found")
        all_metrics = dict(current.get("metrics") or {})
        all_metrics[metrics_key] = metrics
        all_validation = dict(current.get("validation") or {})
        if validation_key:
            all_validation[validation_key] = validation
        placeholders_ok = True
        with self.transaction() as con:
            con.execute(
                "UPDATE models SET metrics_json=?, validation_json=?, updated_at=? WHERE model_id=? AND version=?",
                (json.dumps(all_metrics, ensure_ascii=False, sort_keys=True), json.dumps(all_validation, ensure_ascii=False, sort_keys=True), now_utc(), model_id, version),
            )

    def set_model_status(self, model_id: str, version: str, status: str, note: str | None = None) -> None:
        with self.transaction() as con:
            cur = con.execute("SELECT notes FROM models WHERE model_id=? AND version=?", (model_id, version)).fetchone()
            if not cur:
                raise KeyError(f"model {model_id} version {version} not found")
            notes = cur["notes"] or ""
            if note:
                notes = (notes + "\n" if notes else "") + note
            con.execute(
                "UPDATE models SET status=?, notes=?, updated_at=? WHERE model_id=? AND version=?",
                (status, notes, now_utc(), model_id, version),
            )

    # --------------------------------------------------------- active rounds
    def add_active_round(self, record: dict[str, Any]) -> None:
        cols = ["round_id", "target_name", "model_id", "model_version", "acquisition", "budget", "selected_json", "status", "created_at"]
        vals = dict(record)
        vals.setdefault("created_at", now_utc())
        if not isinstance(vals.get("selected_json"), str):
            vals["selected_json"] = json.dumps(vals.get("selected_json") or [], ensure_ascii=False, sort_keys=True)
        placeholders = ",".join("?" for _ in cols)
        with self.transaction() as con:
            con.execute(f"INSERT OR REPLACE INTO active_rounds ({','.join(cols)}) VALUES ({placeholders})", [vals.get(c) for c in cols])

    def list_active_rounds(self) -> list[dict[str, Any]]:
        con = self._connect()
        try:
            out = []
            for r in con.execute("SELECT * FROM active_rounds ORDER BY created_at"):
                d = dict(r)
                d["selected"] = json.loads(d.pop("selected_json") or "[]")
                out.append(d)
            return out
        finally:
            con.close()

    # -------------------------------------------------------------- summaries
    def summary(self) -> dict[str, Any]:
        con = self._connect()
        try:
            return {
                "db_path": str(self.db_path),
                "runs": con.execute("SELECT COUNT(*) FROM runs").fetchone()[0],
                "samples": con.execute("SELECT COUNT(*) FROM samples").fetchone()[0],
                "models": con.execute("SELECT COUNT(*) FROM models").fetchone()[0],
                "active_rounds": con.execute("SELECT COUNT(*) FROM active_rounds").fetchone()[0],
                "by_tier": {r[0]: r[1] for r in con.execute("SELECT tier, COUNT(*) FROM samples GROUP BY tier")},
                "by_target": {r[0]: r[1] for r in con.execute("SELECT target_name, COUNT(*) FROM samples GROUP BY target_name")},
                "by_split": {r[0]: r[1] for r in con.execute("SELECT split, COUNT(*) FROM samples GROUP BY split")},
                "model_status": {r[0]: r[1] for r in con.execute("SELECT status, COUNT(*) FROM models GROUP BY status")},
            }
        finally:
            con.close()
