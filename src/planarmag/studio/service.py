"""V1 Studio backend service: project workspace, design pipeline, jobs, reports.

The service imports existing physics/solver modules and the V1 studio modules
lazily.  Missing optional modules are reported as NOT_IMPLEMENTED/BLOCKED instead
of crashing the HTTP server.  All physical outputs remain research-only and
hardware stays NOT_RELEASED.
"""
from __future__ import annotations

import copy
import importlib
import json
import os
import math
import threading
import uuid
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HARDWARE = "NOT_RELEASED"
ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PROJECT = ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"
DEFAULT_WORKSPACE = ROOT / "artifacts" / "v1_studio"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _jsonable(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return value
    if hasattr(value, "item"):
        try:
            return _jsonable(value.item())
        except Exception:
            pass
    if hasattr(value, "__dict__") and not isinstance(value, type):
        return _jsonable(vars(value))
    return value


def _safe_error(module: str, exc: Exception) -> dict[str, Any]:
    return {
        "ok": False,
        "status": "ERROR",
        "module": module,
        "error": f"{type(exc).__name__}: {exc}",
        "traceback": traceback.format_exc(limit=4),
        "hardware": HARDWARE,
    }


def _load_module(name: str):
    return importlib.import_module(f"planarmag.studio.{name}")


def _changes(path, old, new, changes):
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(set(old) | set(new)):
            _changes(f'{path}.{key}', old.get(key), new.get(key), changes)
    elif old != new:
        changes.append(dict(path=path, before=old, after=new))


def render_layout(layout, destination):
    """Render the tracks actually exported to KiCad, at a common millimetre scale."""
    from matplotlib.figure import Figure
    from matplotlib.patches import Circle, Polygon, Rectangle
    import numpy as np

    fig = Figure(figsize=(10, 9), dpi=160, layout='constrained')
    axes = fig.subplots(2, 2).flat
    box = layout['board']['bbox_m']
    for ax, layer in zip(axes, layout['layers']):
        name = layer['name']
        def rectangle(b, color):
            ax.add_patch(Rectangle((1000*b['x_min_m'], 1000*b['y_min_m']), 1000*b['x_max_m']-1000*b['x_min_m'],
                                   1000*b['y_max_m']-1000*b['y_min_m'], fc=color, ec='#364859', lw=.65))
        rectangle(box, '#edf2f4')
        for cutout in layout['cutouts']:
            rectangle(cutout, 'white')
        for track in layout['tracks']:
            if track['layer'] != name:
                continue
            color = '#c25c23' if track['net'] == 'P' else '#117d82'
            points = np.asarray(track['path_m']) * 1e3
            r = track['width_m'] * 500
            for a, b in zip(points, points[1:]):
                dx, dy = b - a
                if dx or dy:
                    v = np.array([-dy, dx]) * r / math.hypot(dx, dy)
                    ax.add_patch(Polygon([a+v, b+v, b-v, a-v], color=color, linewidth=0))
            for center in points:
                ax.add_patch(Circle(center, r, color=color, linewidth=0))
        for via in layout['vias']:
            xy = (via['x_m']*1000, via['y_m']*1000)
            connected = name in (via['start_layer'], via['end_layer'])
            ax.add_patch(Circle(xy, 500*via['pad_m'], fc='#ebae4e' if connected else '#cad4d9', ec='#364859', lw=.45))
            ax.add_patch(Circle(xy, 500*via['drill_m'], fc='white'))
        for port in layout['ports']:
            if port['layer'] == name:
                xy = (port['x_m']*1000, port['y_m']*1000)
                ax.scatter(*xy, s=28, c='#152735', edgecolors='white', zorder=5)
                ax.annotate(port['name'], xy, xytext=(0, 10), textcoords='offset points', ha='center',
                            fontsize=8, bbox=dict(facecolor='white', alpha=.9, edgecolor='none'))
        ax.set_aspect('equal')
        ax.autoscale_view()
        ax.set_title(f"{layer['kicad_layer']}   {name}     {layer['turns']}T    {layer['width_m']*1000:.3f} mm")
        ax.tick_params(labelsize=8)
    fig.suptitle(f"{layout['sequence']}   /   {len(layout['vias'])} PTH   /   mm    ·    NOT_RELEASED", fontsize=14)
    fig.savefig(destination, format='png')


class StudioService:
    def __init__(self, root: str | os.PathLike[str] | None = None, workspace: str | os.PathLike[str] | None = None,
                 project_path: str | os.PathLike[str] | None = None, auto_start_engine: bool = True) -> None:
        self.root = Path(root).resolve() if root else ROOT
        self.workspace = Path(workspace).resolve() if workspace else (self.root / "artifacts" / "v1_studio")
        self.workspace.mkdir(parents=True, exist_ok=True)
        (self.workspace / "designs").mkdir(parents=True, exist_ok=True)
        (self.workspace / "runs").mkdir(parents=True, exist_ok=True)
        (self.workspace / "reports").mkdir(parents=True, exist_ok=True)
        self.project_path = Path(project_path).resolve() if project_path else DEFAULT_PROJECT
        self._save_lock = threading.RLock()
        self._project = self._read_initial_project()
        if not project_path and not (self.workspace / 'current_project.json').exists():
            config = self.project_path.with_name('round2.json')
            if config.is_file():
                self._project = json.loads(config.read_text('utf-8-sig'))['project']
        self._env_cache: tuple[float, dict] | None = None
        self._existing_cache: tuple[float, dict] | None = None
        self._last_geometry_files: dict[str, str] | None = None
        self._engine = None
        if auto_start_engine:
            self._init_engine()

    # ------------------------------------------------------------------ project
    def _read_initial_project(self) -> dict[str, Any]:
        saved = self.workspace / "current_project.json"
        path = saved if saved.is_file() else self.project_path
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8-sig"))
        return {
            "schema_version": "1.0.0", "id": "V1-STUDIO-DEMO", "name": "V1 示例工程",
            "hardware": HARDWARE, "topology": "LLC", "input_voltage_v": 48.0, "output_voltage_v": 12.0,
            "output_power_w": 100.0, "frequency_hz": 200000.0, "efficiency_target": 0.96,
        }

    def get_project(self) -> dict[str, Any]:
        return copy.deepcopy(self._project)

    def validate_project(self, project: dict[str, Any]) -> dict[str, Any]:
        issues = []
        if not isinstance(project, dict):
            return {"ok": False, "errors": ["project must be a JSON object"]}
        for key in ("input_voltage_v", "output_voltage_v", "output_power_w", "frequency_hz"):
            val = project.get(key)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0:
                issues.append(f"{key} must be a positive finite number")
        if not project.get("id") and not project.get("name"):
            issues.append("project id or name required")
        return {"ok": not issues, "errors": issues, "hardware": HARDWARE}

    def save_project(self, project: dict[str, Any]) -> dict[str, Any]:
        validation = self.validate_project(project)
        if not validation["ok"]:
            return {"ok": False, "status": "INVALID_INPUT", "errors": validation["errors"], "project": self.get_project()}
        from .auto_design import write_json
        from .design_state import fingerprint
        try:
            project = self._canonical(project)
            project['hardware'] = HARDWARE
            digest = fingerprint(project)
        except (TypeError, KeyError, ValueError) as error:
            return dict(ok=False, status='INVALID_INPUT', errors=[str(error)], project=self.get_project())
        saved = self.workspace / 'current_project.json'
        with self._save_lock:
            history = self.versions()['versions']
            if not history or history[0]['project_hash'] != digest:
                summary = self.design_losses(project).get('summary') or {}
                metrics = {key: summary.get(key) for key in (
                    'p_dc_total_w', 'p_cu_w', 'p_via_w', 'p_term_w', 'core_loss_w', 'conduction_loss_w')}
                version = dict(id=f'V{len(history) + 1:05}', project=project, project_hash=digest,
                               created_utc=_now(), geometry_hash=summary.get('geometry_hash'),
                               layout_hash=summary.get('layout_hash'), metrics=metrics)
                changes = []
                if history:
                    for field in ('project', 'metrics'):
                        _changes(field, history[0][field], version[field], changes)
                version['changes'] = changes
                write_json(self.workspace / 'versions' / (version['id'] + '.json'), version)
            else:
                version = history[0]
            write_json(saved, project)
            self._project = project
            self._last_geometry_files = None
            return dict(ok=True, status='SAVED', project=self.get_project(), validation=validation,
                        version_id=version['id'], saved_to=str(saved), hardware=HARDWARE)

    def versions(self):
        from .design_state import fingerprint
        records = []
        with self._save_lock:
            for path in sorted((self.workspace / 'versions').glob('V*.json'), reverse=True):
                record = json.loads(path.read_text('utf-8-sig'))
                if record['id'] != path.stem or record['project_hash'] != fingerprint(record['project']):
                    raise ValueError(f'Project version changed: {path.name}')
                records.append(record)
        return dict(ok=True, versions=records, hardware=HARDWARE)

    def _canonical(self, project):
        from .design_state import normalize_project
        project = self.get_project() if project is None else copy.deepcopy(project)
        if project.get('winding') and project.get('vias') and not project['winding'].get('center_tap'):
            return normalize_project(project)
        return project

    # ------------------------------------------------------------ lazy helpers
    def _call(self, module: str, func: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            mod = _load_module(module)
            fn = getattr(mod, func)
            out = fn(*args, **kwargs)
            if isinstance(out, dict):
                out.setdefault("hardware", HARDWARE)
                return _jsonable(out)
            return {"ok": True, "status": "OK", "result": _jsonable(out), "hardware": HARDWARE}
        except ModuleNotFoundError as exc:
            return {"ok": False, "status": "NOT_IMPLEMENTED", "module": module, "error": str(exc), "hardware": HARDWARE}
        except Exception as exc:
            return _safe_error(module, exc)

    # -------------------------------------------------------------- bootstrap
    def environment(self, refresh: bool = False) -> dict[str, Any]:
        if not refresh and self._env_cache and time.time() - self._env_cache[0] < 60:
            return copy.deepcopy(self._env_cache[1])
        out = self._call("environment", "scan_environment", root=self.root)
        if out.get("ok") is None and "status" in out:
            out["ok"] = out.get("status") not in ("ERRORS",)
        self._env_cache = (time.time(), out)
        return copy.deepcopy(out)

    def cores(self, query: str | None = None, material: str | None = None, shape: str | None = None) -> dict[str, Any]:
        try:
            mod = _load_module("core_library")
            cores = mod.list_cores(query=query, material=material, shape=shape)
            mats = mod.list_materials()
            return _jsonable({"ok": True, "status": "OK", "hardware": HARDWARE, "cores": cores,
                              "materials": mats, "count": len(cores), "material_count": len(mats)})
        except Exception as exc:
            return _safe_error("core_library", exc)

    def select_cores(self, requirements: dict[str, Any]) -> dict[str, Any]:
        return self._call("core_library", "select_cores", requirements)

    def literature(self, query: str = "", filters: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            mod = _load_module("literature_hub")
            stats = mod.library_stats()
            if query:
                res = mod.search_literature(query, filters or {})
                return _jsonable({"ok": True, "status": "OK", "stats": stats, "search": res,
                                  "hardware": HARDWARE})
            return _jsonable({"ok": True, "status": "OK", "stats": stats, "hardware": HARDWARE})
        except Exception as exc:
            return _safe_error("literature_hub", exc)

    def benchmarks(self) -> dict[str, Any]:
        try:
            mod = _load_module("benchmarks")
            if hasattr(mod, "get_benchmark_pack"):
                pack = mod.get_benchmark_pack()
            else:
                pack = _load_module("literature_hub").get_benchmark_pack()
            matrix = _load_module("benchmarks").build_comparison_matrix() if hasattr(_load_module("benchmarks"), "build_comparison_matrix") else None
            return _jsonable({"ok": True, "status": "OK", "pack": pack, "comparison_matrix": matrix, "hardware": HARDWARE})
        except Exception as exc:
            try:
                pack = _load_module("literature_hub").get_benchmark_pack()
                return _jsonable({"ok": True, "status": "OK", "pack": pack, "comparison_matrix": None,
                                  "note": f"benchmarks module unavailable: {exc}", "hardware": HARDWARE})
            except Exception as exc2:
                return _safe_error("benchmarks", exc2)

    def existing(self, refresh: bool = False) -> dict[str, Any]:
        if not refresh and self._existing_cache and time.time() - self._existing_cache[0] < 30:
            return copy.deepcopy(self._existing_cache[1])
        out: dict[str, Any] = {"ok": True, "status": "OK", "hardware": HARDWARE, "generated_utc": _now()}
        out["femm"] = self._call("femm_runner", "catalog_existing_evidence", root=self.root)
        out["maxwell"] = self._call("maxwell_audit", "catalog_maxwell_evidence", root=self.root)
        out["maxwell_design"] = self._call("maxwell_design", "import_existing_maxwell_results", root=self.root)
        try:
            pmod = _load_module("plecs_cosim")
            out["plecs"] = _jsonable(pmod.catalog_plecs_evidence())
        except Exception as exc:
            out["plecs"] = _safe_error("plecs_cosim", exc)
        # preflights are cheap-ish; maxwell preflight can call tasklist; do not cache failures
        out["femm_preflight"] = self._call("femm_runner", "preflight_femm", root=self.root)
        out["maxwell_preflight"] = self._call("maxwell_audit", "preflight_maxwell")
        try:
            out["plecs_preflight"] = _jsonable(_load_module("plecs_cosim").preflight_plecs())
        except Exception as exc:
            out["plecs_preflight"] = _safe_error("plecs_cosim", exc)
        out["v1_new_runs"] = self._v1_new_runs()
        self._existing_cache = (time.time(), out)
        return copy.deepcopy(out)

    def _v1_new_runs(self) -> dict[str, Any]:
        """Compact summaries of real solver runs executed by the parent for V1 (not subagents)."""
        runs: list[dict[str, Any]] = []
        for base, kind in ((self.workspace / "femm_runs", "femm"), (self.workspace / "plecs_runs", "plecs")):
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("result.json")):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if kind == "femm":
                    if not data.get("executed"):
                        continue
                    runs.append({
                        "kind": "femm", "status": data.get("status"), "executed": data.get("executed"),
                        "solver_invoked": data.get("solver_invoked"), "case_id": data.get("case_id"),
                        "case_type": data.get("case_type"), "model_scope": data.get("model_scope"),
                        "frequency_hz": data.get("frequency_hz"), "metrics": data.get("metrics"),
                        "mesh": data.get("mesh"), "checks": data.get("checks"), "blocked_reason": data.get("blocked_reason"),
                        "raw_cleanup": data.get("raw_cleanup"), "result_path": str(p),
                    })
                else:
                    if not data.get("executed"):
                        continue
                    acc = data.get("acceptance") or {}
                    ass = data.get("assessment") or {}
                    runs.append({
                        "kind": "plecs", "status": data.get("status"), "executed": data.get("executed"),
                        "rpc_called": data.get("rpc_called"), "plan_hash": data.get("plan_hash"),
                        "acceptance_status": acc.get("status"), "acceptance_scope": acc.get("scope"),
                        "plan_non_claims": acc.get("non_claims"), "assessment_status": ass.get("status"),
                        "task_20plus20_status": ass.get("task_20plus20_status"),
                        "available_complete_cycles": ass.get("available_complete_cycles"),
                        "cycles_used": ass.get("cycles_used"),
                        "max_half_window_drift_pct": ass.get("max_half_window_drift_pct"),
                        "frequency_hz": ass.get("frequency_hz"), "power": ass.get("power"),
                        "result_path": str(p),
                    })
        return {"ok": True, "count": len(runs), "new_real_solver_launches": len(runs),
                "note": "Parent-authorized live runs executed for V1 (FEMM 2-D DC + PLECS hot-start 20+20); not counted as subagent work.",
                "runs": runs}

    def datasets(self) -> dict[str, Any]:
        """Read-only dataset/model summary; uses V1 DataLab when available."""
        try:
            lab = self._datalab(auto_import=False)
            stats = lab.stats() if lab else None
            models = lab.list_models() if lab and hasattr(lab, "list_models") else []
            return _jsonable({"ok": True, "status": "OK", "stats": stats, "models": models, "hardware": HARDWARE})
        except Exception as exc:
            return _safe_error("data_lab", exc)

    def _datalab(self, auto_import: bool = False):
        try:
            mod = _load_module("data_lab")
            cls = getattr(mod, "DataLab")
            lab = cls(self.workspace / "data_lab")
            if auto_import and hasattr(lab, "import_existing_sources"):
                lab.import_existing_sources()
            return lab
        except Exception:
            return None

    # -------------------------------------------------------------- design APIs
    def design_theory(self, project: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._call("design_theory", "calculate_all", self._canonical(project))

    def design_winding(self, project: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._call("winding_designer", "design_winding", self._canonical(project))

    def _geometry_dir(self, project: dict[str, Any]) -> Path:
        pid = str(project.get("id") or "project").replace("/", "_").replace("\\", "_")
        from .design_state import fingerprint
        return self.workspace / 'designs' / pid / fingerprint(project)[:16] / 'geometry' 

    def design_geometry(self, project: dict[str, Any] | None = None, out_dir: str | os.PathLike[str] | None = None) -> dict[str, Any]:
        project = self._canonical(project)
        out = Path(out_dir) if out_dir else self._geometry_dir(project)
        out.mkdir(parents=True, exist_ok=True)
        res = self._call("pcb_geometry", "generate_geometry", project, out_dir=out)
        if res.get('ok') and project.get('routing') == 'winding_board':
            import base64
            from .auto_design import write_json
            from .design_state import resolve_design
            design = resolve_design(project)
            if design['geometry_hash'] != res['geometry_hash']:
                raise ValueError('Generated preview and routed project differ')
            board = out / 'winding.png'
            render_layout(design['layout'], board)
            write_json(out / 'layout.json', design['layout'])
            res.update(layout_hash=design['layout_hash'], layout=design['layout'])
            res['files'].update(layout=str(out / 'layout.json'), preview_png=str(board))
            res['previews']['preview_png'] = str(board)
            res['previews'].setdefault('inline', {})['winding_png'] = base64.b64encode(board.read_bytes()).decode('ascii')
        if res.get("ok"):
            files = res.get("files") or {}
            previews = res.get("previews") or {}
            self._last_geometry_files = {**{str(k): str(v) for k, v in files.items()}, **{str(k): str(v) for k, v in previews.items()}}
        return res

    def design_vias(self, project: dict[str, Any] | None = None, options: dict[str, Any] | None = None) -> dict[str, Any]:
        project = self._canonical(project)
        return self._call("via_designer", "design_vias", project, options)

    def design_terminations(self, project: dict[str, Any] | None = None, options: dict[str, Any] | None = None) -> dict[str, Any]:
        project = self._canonical(project)
        return self._call("termination_designer", "design_terminations", project, options)

    def design_losses(self, project: dict[str, Any] | None = None, operating: dict[str, Any] | None = None) -> dict[str, Any]:
        project = self._canonical(project)
        return self._call("loss_analyzer", "analyze_losses", project, operating)

    def design_thermal(self, project: dict[str, Any] | None = None, operating: dict[str, Any] | None = None,
                       loss_result: dict[str, Any] | None = None) -> dict[str, Any]:
        project = self._canonical(project)
        return self._call("thermal_coupled", "analyze_thermal", project, operating, loss_result)

    def design_all(self, project: dict[str, Any] | None = None, include_optimization: bool = False) -> dict[str, Any]:
        project = self._canonical(project)
        result: dict[str, Any] = {"ok": True, "status": "PARTIAL", "hardware": HARDWARE, "project_id": project.get("id"),
                                  "generated_utc": _now(), "stages": {}}
        for key, fn in (("theory", self.design_theory), ("winding", self.design_winding),
                        ("geometry", self.design_geometry), ("vias", self.design_vias),
                        ("terminations", self.design_terminations), ("losses", self.design_losses)):
            try:
                out = fn(project)
            except Exception as exc:
                out = _safe_error(key, exc)
            result[key] = out
            result["stages"][key] = out.get("status") if isinstance(out, dict) else "ERROR"
        loss_result = result.get("losses") if isinstance(result.get("losses"), dict) else None
        try:
            thermal = self.design_thermal(project, None, loss_result)
        except Exception as exc:
            thermal = _safe_error("thermal_coupled", exc)
        result["thermal"] = thermal
        result["stages"]["thermal"] = thermal.get("status") if isinstance(thermal, dict) else "ERROR"
        if include_optimization:
            try:
                result["optimization"] = self.optimize(project, {"quick": True})
            except Exception as exc:
                result["optimization"] = _safe_error("optimizer", exc)
            result["stages"]["optimization"] = result["optimization"].get("status")
        else:
            result["optimization"] = None
        # collect stage warnings/errors
        warnings: list[str] = []
        for key in ("theory", "winding", "geometry", "vias", "terminations", "losses", "thermal", "optimization"):
            item = result.get(key)
            if isinstance(item, dict):
                for w in (item.get("warnings") or [])[:8]:
                    warnings.append(f"{key}: {w}")
                if item.get("ok") is False:
                    warnings.append(f"{key}: {item.get('status')} {item.get('error', '')}")
        from .design_state import fingerprint
        result['project_hash'] = fingerprint(project)
        result["warnings"] = warnings[:80]
        # status: keep PARTIAL unless every stage explicitly VERIFIED-like (never for research outputs)
        return _jsonable(result)

    # -------------------------------------------------------------- optimization
    def optimize(self, project: dict[str, Any] | None = None, options: dict[str, Any] | None = None) -> dict[str, Any]:
        project = self._canonical(project)
        opts = dict(options or {})
        if opts.get("quick") and "project" not in opts:
            opts = {"population": 16, "generations": 5, "seed": project.get("optimization", {}).get("seed", 20261230), **opts}
        out = self._call("optimizer", "optimize_design", project, opts)
        return out

    def train_model(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        lab = self._datalab(auto_import=True)
        if lab is None:
            return {"ok": False, "status": "NOT_IMPLEMENTED", "error": "data_lab module unavailable", "hardware": HARDWARE}
        try:
            res = lab.train_model(algorithm=payload.get("algorithm", "gpr"), seed=int(payload.get("seed", 20261230)), quick=bool(payload.get("quick", True)))
            return _jsonable(res)
        except Exception as exc:
            return _safe_error("data_lab", exc)

    # ------------------------------------------------------------- report/kicad
    def export_report(self, project: dict[str, Any] | None = None, design: dict[str, Any] | None = None,
                      out_dir: str | os.PathLike[str] | None = None) -> dict[str, Any]:
        project = self._canonical(project)
        from .design_state import fingerprint
        if not design or design.get('project_hash') != fingerprint(project):
            design = self.design_all(project, include_optimization=False)
        if out_dir is None:
            out_dir = self.workspace / 'reports' / uuid.uuid4().hex
        try:
            from planarmag.studio.report_exporter import export_report as _export
            return _jsonable(_export(project, design, out_dir))
        except Exception as exc:
            return _safe_error("report_exporter", exc)

    def export_kicad(self, project: dict[str, Any] | None = None, geometry: dict[str, Any] | None = None,
                     out_dir: str | os.PathLike[str] | None = None, mode: str | None = None) -> dict[str, Any]:
        project = self._canonical(project)
        try:
            mod = _load_module("kicad_export")
            fn = getattr(mod, "export_kicad_research_board", None) or getattr(mod, "export_research_board", None)
            if fn is None:
                return {"ok": False, "status": "NOT_IMPLEMENTED", "error": "kicad export function missing", "hardware": HARDWARE}
            if out_dir is None:
                out_dir = self.workspace / "kicad" / f"{project.get('id', 'project')}_{uuid.uuid4().hex[:12]}"
            if project.get('routing') == 'winding_board':
                geometry = None  # Rebuild from this job's canonical project.
            return _jsonable(fn(project, geometry=geometry, out_dir=out_dir,
                                options={'mode': mode} if mode else None))
        except ModuleNotFoundError as exc:
            return {"ok": False, "status": "NOT_IMPLEMENTED", "error": str(exc), "hardware": HARDWARE}
        except Exception as exc:
            return _safe_error("kicad_export", exc)

    def l4_template(self) -> dict[str, Any]:
        return self._call("qa", "l4_template")

    def l4_import(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._call("qa", "import_l4_record", payload.get("record", payload), payload.get("raw_files_dir"),
                          strict=bool(payload.get("strict", False)), demo_synthetic=bool(payload.get("demo_synthetic", False)))

    def run_qa(self, modules: list[str] | None = None, run_tests: bool = False) -> dict[str, Any]:
        return self._call("qa", "run_qa_checks", self.get_project(), modules=modules, run_tests=run_tests)

    # --------------------------------------------------------------- job engine
    def _init_engine(self) -> None:
        try:
            from planarmag.studio.tasks import TaskEngine
            engine = TaskEngine(self.workspace, max_workers=1)
            engine.register_handler("auto_design", self._job_auto_design)
            engine.register_handler("workflow", self._job_workflow)
            engine.register_handler("optimize", self._job_optimize)
            engine.register_handler("report", self._job_report)
            engine.register_handler("validate", self._job_validate)
            engine.register_handler("femm_sweep", self._job_femm_sweep)
            engine.register_handler("maxwell_case", self._job_maxwell_case)
            engine.register_handler("plecs_window", self._job_plecs_window)
            engine.register_handler("maxwell_design", self._job_maxwell_design)
            engine.register_handler("model_train", self._job_model_train)
            engine.start()
            self._engine = engine
        except Exception:
            self._engine = None

    @property
    def engine(self):
        if self._engine is None:
            self._init_engine()
        return self._engine

    def _project_from_job(self, job: dict[str, Any]) -> dict[str, Any]:
        params = job.get("params") or {}
        return self._canonical(params.get("project"))

    def _job_auto_design(self, job, ctx):
        from .auto_design import run_auto_design
        params = job['params']
        study = run_auto_design(self._project_from_job(job), self.workspace / 'runs' / job['id'] / 'study',
                                params.get('options'), execute=params.get('execute') is True,
                                max_cases=params.get('max_cases', 2), timeout_s=params.get('case_timeout_s', 120),
                                context=ctx)
        ctx.log('INFO', f"{study['status']} — {study['archive']}")
        return _jsonable(study)

    def _job_workflow(self, job: dict[str, Any], ctx) -> dict[str, Any]:
        project = self._project_from_job(job)
        options = (job.get("params") or {}).get("options") or {}
        ctx.log("INFO", f"workflow start project={project.get('id')} hardware={HARDWARE}")
        stages = [("theory", lambda: self.design_theory(project)), ("winding", lambda: self.design_winding(project)),
                  ("geometry", lambda: self.design_geometry(project)), ("vias", lambda: self.design_vias(project)),
                  ("terminations", lambda: self.design_terminations(project)), ("losses", lambda: self.design_losses(project))]
        result: dict[str, Any] = {"ok": True, "status": "PARTIAL", "hardware": HARDWARE, "project_id": project.get("id"),
                                  "generated_utc": _now(), "stages": {}}
        for name, fn in stages:
            ctx.wait_if_paused()
            ctx.check_timeout()
            ctx.log("INFO", f"stage {name} ...")
            out = _jsonable(fn())
            result[name] = out
            result["stages"][name] = out.get("status", "UNKNOWN") if isinstance(out, dict) else "ERROR"
            ctx.log("INFO", f"stage {name} -> {result['stages'][name]}")
            ctx.checkpoint({"completed": list(result["stages"].keys())})
        ctx.wait_if_paused()
        loss_result = result.get("losses") if isinstance(result.get("losses"), dict) else None
        thermal = _jsonable(self.design_thermal(project, None, loss_result))
        result["thermal"] = thermal
        result["stages"]["thermal"] = thermal.get("status") if isinstance(thermal, dict) else "ERROR"
        ctx.log("INFO", f"stage thermal -> {result['stages']['thermal']}")
        if options.get("optimize", True):
            ctx.wait_if_paused()
            ctx.log("INFO", "stage optimize (quick) ...")
            opt = _jsonable(self.optimize(project, {"quick": True, **({"population": options["population"], "generations": options["generations"]} if "population" in options and "generations" in options else {})}))
            result["optimization"] = opt
            result["stages"]["optimization"] = opt.get("status") if isinstance(opt, dict) else "ERROR"
            ctx.log("INFO", f"stage optimize -> {result['stages']['optimization']}")
            ctx.checkpoint({"completed": list(result["stages"].keys()), "pareto": len(opt.get("pareto") or []) if isinstance(opt, dict) else 0})
        ctx.log("INFO", "stage report export ...")
        from .design_state import fingerprint
        result["project_hash"] = fingerprint(project)
        report = self.export_report(project, result, self.workspace / "runs" / str(job["id"]) / "report")
        result["report"] = report
        result["stages"]["report"] = report.get("status") if isinstance(report, dict) else "ERROR"
        result["warnings"] = [w for k in ("vias", "terminations", "losses", "thermal", "winding", "theory") if isinstance(result.get(k), dict) for w in (result[k].get("warnings") or [])[:6]]
        result["engine"] = {"job_id": job["id"], "kind": "workflow", "hardware": HARDWARE, "new_real_solver_launches": 0}
        ctx.log("INFO", "workflow complete: " + json.dumps(result["stages"], ensure_ascii=False))
        return _jsonable(result)

    def _job_optimize(self, job: dict[str, Any], ctx) -> dict[str, Any]:
        project = self._project_from_job(job)
        options = (job.get("params") or {}).get("options") or {}
        ctx.log("INFO", f"optimize start algorithm={options.get('algorithm', 'nsga2')}")
        ctx.wait_if_paused()
        out = _jsonable(self.optimize(project, options))
        ctx.checkpoint({"pareto": len(out.get("pareto") or []) if isinstance(out, dict) else 0})
        ctx.log("INFO", f"optimize done status={out.get('status')} pareto={len(out.get('pareto') or []) if isinstance(out, dict) else 0}")
        return out

    def _job_report(self, job: dict[str, Any], ctx) -> dict[str, Any]:
        project = self._project_from_job(job)
        design = (job.get("params") or {}).get("design")
        ctx.log("INFO", "report export ...")
        if design is None:
            design = self.design_all(project, include_optimization=bool((job.get("params") or {}).get("include_optimization", False)))
        return _jsonable(self.export_report(project, design, self.workspace / "runs" / str(job["id"]) / "report"))

    def _job_validate(self, job: dict[str, Any], ctx) -> dict[str, Any]:
        params = job.get("params") or {}
        ctx.log("INFO", "QA validation start")
        return _jsonable(self.run_qa(modules=params.get("modules"), run_tests=bool(params.get("run_tests", False))))

    def _job_femm_sweep(self, job: dict[str, Any], ctx) -> dict[str, Any]:
        from planarmag.studio import femm_runner
        project = self._project_from_job(job)
        params = job.get("params") or {}
        allow_live = bool(params.get("allow_live", False))
        ctx.log("INFO", f"FEMM sweep prepare allow_live={allow_live}")
        cases = femm_runner.list_femm_cases(project, params.get("options"))
        if isinstance(cases, dict) and "cases" in cases:
            cases = cases["cases"]
        out_dir = self.workspace / "runs" / str(job["id"]) / "femm"
        ctx.log("INFO", f"cases={len(cases)} out_dir={out_dir}")
        ctx.wait_if_paused()
        fn = getattr(femm_runner, "run_femm_sweep")
        result = fn(cases, out_dir, allow_live=allow_live)
        return _jsonable(result)

    def _job_maxwell_case(self, job: dict[str, Any], ctx) -> dict[str, Any]:
        params = job.get("params") or {}
        project = self._project_from_job(job)
        ctx.log("INFO", f"Maxwell case request (allow_live={bool(params.get('allow_live', False))})")
        stage = params.get("stage")
        if stage in ('B', 'C') and project.get('routing') == 'winding_board':
            return self._job_maxwell_design(job, ctx)
        if stage:
            from planarmag.studio import maxwell_design
            out_dir = self.workspace / "runs" / str(job["id"]) / "maxwell"
            out_dir.mkdir(parents=True, exist_ok=True)
            return _jsonable(maxwell_design.build_pyaedt_case_spec(stage, project, out_dir))
        from planarmag.studio import maxwell_audit
        spec = maxwell_audit.plan_dc_case(params.get("case") or {})
        out_dir = self.workspace / "runs" / str(job["id"]) / "maxwell_dc"
        return _jsonable(maxwell_audit.run_dc_case(spec, out_dir, allow_live=bool(params.get("allow_live", False))))

    def _job_plecs_window(self, job: dict[str, Any], ctx) -> dict[str, Any]:
        project = self._project_from_job(job)
        params = job.get("params") or {}
        from planarmag.studio import plecs_cosim
        ctx.log("INFO", f"PLECS window request (allow_live={bool(params.get('allow_live', False))})")
        spec = params.get("spec") or plecs_cosim.plan_steady_window_run(project)
        out_dir = self.workspace / "runs" / str(job["id"]) / "plecs"
        ctx.wait_if_paused()
        return _jsonable(plecs_cosim.run_hot_start_window(spec, out_dir, allow_live=bool(params.get("allow_live", False))))

    def _job_maxwell_design(self, job: dict[str, Any], ctx) -> dict[str, Any]:
        project = self._project_from_job(job)
        params = job.get("params") or {}
        from planarmag.studio import maxwell_design
        if project.get('routing') == 'winding_board' and params.get('stage') in ('B', 'C'):
            from .maxwell_winding import prepare_maxwell
            from .design_state import resolve_design
            out_dir = self.workspace / 'runs' / str(job['id']) / 'spec'
            return _jsonable(prepare_maxwell(resolve_design(project), out_dir, stage=params['stage'],
                                             execute=params.get('allow_live') is True))
        if params.get("stage"):
            out_dir = self.workspace / "runs" / str(job["id"]) / "spec"
            out_dir.mkdir(parents=True, exist_ok=True)
            return _jsonable(maxwell_design.build_pyaedt_case_spec(params["stage"], project, out_dir))
        return _jsonable(maxwell_design.maxwell_stage_specs(project))

    def _job_model_train(self, job: dict[str, Any], ctx) -> dict[str, Any]:
        params = job.get("params") or {}
        ctx.log("INFO", f"model training start algorithm={params.get('algorithm', 'gpr')}")
        out = self.train_model(params)
        ctx.log("INFO", f"model training done status={out.get('status')}")
        return _jsonable(out)

    def submit_job(self, kind: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        params = copy.deepcopy(params or {})
        allowed = {"auto_design", "workflow", "optimize", "report", "validate", "femm_sweep", "maxwell_case", "plecs_window", "maxwell_design", "model_train"}
        if kind not in allowed:
            return {"ok": False, "status": "INVALID_INPUT", "error": f"unknown job kind {kind}; allowed={sorted(allowed)}", "hardware": HARDWARE}
        if kind in ('auto_design', 'workflow', 'optimize', 'report', 'femm_sweep', 'maxwell_case', 'maxwell_design', 'plecs_window'):
            params['project'] = self._canonical(params.get('project'))
        if kind == 'auto_design':
            # A new job must validate native evidence even after an earlier success.
            params['study_id'] = uuid.uuid4().hex
        lock = {"auto_design": "solver:femm", "femm_sweep": "solver:femm", "maxwell_case": "solver:aedt", "plecs_window": "solver:plecs"}.get(kind)
        if lock and "resource_lock" not in params:
            params["resource_lock"] = lock
        try:
            engine = self.engine
            if engine is None:
                return {"ok": False, "status": "NOT_IMPLEMENTED", "error": "task engine unavailable", "hardware": HARDWARE}
            job = engine.submit(kind, params, timeout_s=params.get("timeout_s"), auto_start=True)
            return _jsonable({"ok": True, "job": job, "hardware": HARDWARE})
        except Exception as exc:
            return _safe_error("tasks", exc)

    def list_jobs(self, limit: int = 50) -> dict[str, Any]:
        try:
            engine = self.engine
            return _jsonable({"ok": True, "jobs": engine.list_jobs(limit=limit) if engine else [], "hardware": HARDWARE})
        except Exception as exc:
            return _safe_error("tasks", exc)

    def get_job(self, job_id: str) -> dict[str, Any]:
        try:
            engine = self.engine
            job = engine.get_job(job_id) if engine else None
            if job is None:
                return {"ok": False, "status": "NOT_FOUND", "error": f"job {job_id} not found", "hardware": HARDWARE}
            logs = engine.get_logs(job_id, after=0) if engine else []
            return _jsonable({"ok": True, "job": job, "logs": logs, "hardware": HARDWARE})
        except Exception as exc:
            return _safe_error("tasks", exc)

    def job_action(self, job_id: str, action: str) -> dict[str, Any]:
        try:
            engine = self.engine
            if engine is None or job_id not in [j["id"] for j in engine.list_jobs(limit=1000)]:
                return {"ok": False, "status": "NOT_FOUND", "error": f"job {job_id} not found", "hardware": HARDWARE}
            if action == "pause":
                job = engine.pause(job_id)
            elif action == "resume":
                job = engine.resume(job_id)
            elif action == "cancel":
                job = engine.cancel(job_id)
            elif action == "retry":
                job = engine.retry(job_id)
            else:
                return {"ok": False, "status": "INVALID_INPUT", "error": "unknown action", "hardware": HARDWARE}
            return _jsonable({"ok": True, "job": job, "hardware": HARDWARE})
        except Exception as exc:
            return _safe_error("tasks", exc)

    def job_logs(self, job_id: str, after: int = 0) -> dict[str, Any]:
        try:
            engine = self.engine
            if engine is None:
                return {"ok": True, "lines": [], "next": after, "hardware": HARDWARE}
            page = engine.get_logs_page(job_id, after=after)
            return _jsonable({"ok": True, **page, "hardware": HARDWARE})
        except Exception as exc:
            return _safe_error("tasks", exc)

    def bootstrap(self) -> dict[str, Any]:
        existing = self.existing()
        jobs = self.list_jobs(limit=20)
        return _jsonable({
            "ok": True, "status": "OK", "hardware": HARDWARE, "generated_utc": _now(),
            "project": self.get_project(),
            "environment": self.environment(),
            "cores": self.cores(),
            "datasets": self.datasets(),
            "literature": self.literature(),
            "benchmarks": self.benchmarks(),
            "existing": existing,
            "job_counts": {"total": len(jobs.get("jobs") or [])},
        })

    def close(self) -> None:
        if self._engine is not None:
            try:
                self._engine.shutdown(wait=False)
            except Exception:
                pass
            self._engine = None
