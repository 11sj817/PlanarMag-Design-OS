"""PM-DOS Studio V1 local HTTP server (stdlib only).

Run:
    python -m planarmag.studio.server --port 8765
or:
    python scripts/run_studio.py
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from planarmag.studio.service import HARDWARE, ROOT, StudioService

STATIC_DIR = Path(__file__).resolve().parent / "static"


class StudioHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, handler_class, service: StudioService):
        self.service = service
        super().__init__(server_address, handler_class)


class StudioHandler(BaseHTTPRequestHandler):
    server_version = "PMDOSStudio/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def service(self) -> StudioService:
        return self.server.service  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        # quiet default request logging; keep warnings/errors
        if args and str(args[1]).startswith(("4", "5")):
            sys.stderr.write("[studio] " + (fmt % args) + "\n")

    # ------------------------------------------------------------- send helpers
    def _send_bytes(self, data: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, obj: Any, status: int = 200) -> None:
        data = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self._send_bytes(data, "application/json; charset=utf-8", status)

    def _error(self, status: int, message: str, extra: dict | None = None) -> None:
        out = {"ok": False, "status": "ERROR", "error": message, "hardware": HARDWARE}
        if extra:
            out.update(extra)
        self._send_json(out, status)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > 20 * 1024 * 1024:
            raise ValueError("request body too large")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except Exception as exc:
            raise ValueError(f"invalid JSON body: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _body_project(self, body: dict[str, Any]) -> dict[str, Any] | None:
        p = body.get("project")
        if isinstance(p, dict):
            return p
        if isinstance(body.get("id"), str) and any(k in body for k in ("input_voltage_v", "output_power_w", "frequency_hz")):
            return body
        return None

    # ------------------------------------------------------------------ GET
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query)
        try:
            if path == "/" or path == "/index.html":
                return self._serve_static("index.html")
            if path in ("/app.js", "/style.css"):
                return self._serve_static(path.lstrip("/"))
            if path.startswith("/static/"):
                rel = path[len("/static/"):]
                if "/" in rel or "\\" in rel or ".." in rel:
                    return self._error(400, "invalid static path")
                return self._serve_static(rel)
            if path == "/api/health":
                return self._send_json({"ok": True, "version": "1.0.0.dev0", "hardware": HARDWARE, "time": time.time()})
            if path == "/api/bootstrap":
                return self._send_json(self.service.bootstrap())
            if path == "/api/environment":
                return self._send_json(self.service.environment(refresh=qs.get("refresh", ["0"])[0] in ("1", "true")))
            if path == "/api/project":
                return self._send_json({"ok": True, "project": self.service.get_project(), "hardware": HARDWARE})
            if path == '/api/peak-screen':
                source = ROOT / 'projects/V1-STUDIO-DEMO/peak_screen.json'
                preset = json.loads(source.read_text(encoding='utf-8-sig'))
                limit = preset['project']['constraints']['via_peak_j_proxy_limit_a_mm2']
                return self._send_json(dict(ok=True, options=preset['options'],
                                            max_cases=preset['max_cases'], peak_limit=limit))
            if path == '/api/versions':
                return self._send_json(self.service.versions())
            if path == "/api/cores":
                q = qs.get("q", [None])[0] or qs.get("query", [None])[0]
                return self._send_json(self.service.cores(query=q, material=qs.get("material", [None])[0], shape=qs.get("shape", [None])[0]))
            if path == "/api/literature":
                return self._send_json(self.service.literature(qs.get("q", [""])[0], {k: v[0] for k, v in qs.items() if k != "q"}))
            if path == "/api/benchmarks":
                return self._send_json(self.service.benchmarks())
            if path == "/api/existing":
                return self._send_json(self.service.existing(refresh=qs.get("refresh", ["0"])[0] in ("1", "true")))
            if path == "/api/datasets":
                return self._send_json(self.service.datasets())
            if path == "/api/models":
                ds = self.service.datasets()
                return self._send_json({"ok": ds.get("ok", True), "models": ds.get("models", []), "stats": ds.get("stats"),
                                        "hardware": HARDWARE, "status": ds.get("status", "OK")})
            if path in ("/api/geometry/preview.svg", "/api/geometry/preview.png", "/api/geometry/preview"):
                return self._serve_geometry_preview(path, qs)
            if path == "/api/jobs":
                return self._send_json(self.service.list_jobs(limit=int(qs.get("limit", ["50"])[0])))
            if path.startswith("/api/jobs/") and path.endswith("/logs"):
                job_id = path[len("/api/jobs/"):-len("/logs")].strip("/")
                return self._send_json(self.service.job_logs(job_id, after=int(qs.get("after", ["0"])[0])))
            if path.startswith("/api/jobs/"):
                job_id = path[len("/api/jobs/"):].strip("/")
                if "/" not in job_id:
                    return self._send_json(self.service.get_job(job_id), 200 if job_id else 404)
            if path == "/api/l4/template":
                return self._send_json(self.service.l4_template())
            if path == "/api/qa":
                return self._send_json(self.service.run_qa(modules=qs.get("module") or None, run_tests=False))
            if path == "/api/version":
                return self._send_json({"ok": True, "studio": "1.0.0.dev0", "hardware": HARDWARE})
            return self._error(404, f"not found: {path}")
        except ValueError as exc:
            return self._error(400, str(exc))
        except Exception as exc:
            return self._error(500, f"{type(exc).__name__}: {exc}")

    def _serve_static(self, rel: str) -> None:
        target = (STATIC_DIR / rel).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            return self._error(400, "invalid static path")
        if not target.is_file():
            if rel == "index.html":
                return self._send_bytes(
                    "<!doctype html><meta charset='utf-8'><h1>PM-DOS Studio</h1><p>前端资源 static/index.html 尚未安装或未由 T19 生成。</p>".encode("utf-8"),
                    "text/html; charset=utf-8", 200)
            return self._error(404, f"static asset missing: {rel}")
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        elif target.suffix == ".svg":
            ctype = "image/svg+xml"
        elif target.suffix == ".png":
            ctype = "image/png"
        self._send_bytes(target.read_bytes(), ctype)

    def _serve_geometry_preview(self, path: str, qs: dict[str, list[str]]) -> None:
        # Generate latest geometry if previews were not yet produced in this process.
        files = self.service._last_geometry_files
        gdir = None
        try:
            project = self.service.get_project()
            pid = str(project.get("id") or "project").replace("/", "_").replace("\\", "_")
            gdir = self.service._geometry_dir(self.service._canonical(project))
        except Exception:
            gdir = None
        if not files and gdir is not None and (not gdir.is_dir() or not any(gdir.iterdir())):
            self.service.design_geometry(self.service.get_project(), gdir)
            files = self.service._last_geometry_files
        if path.endswith(".png"):
            candidate = None
            if files:
                for key in ("preview_png", "preview.png", "png", "preview"):
                    if files.get(key) and Path(files[key]).is_file():
                        candidate = Path(files[key])
                        break
            if candidate is None and gdir is not None:
                for name in ("preview.png", "layers_top.png"):
                    if (gdir / name).is_file():
                        candidate = gdir / name
                        break
            if candidate is None:
                return self._error(404, "geometry preview PNG not available; request preview.svg")
            return self._send_bytes(candidate.read_bytes(), "image/png")
        # svg (default top view, optional section)
        kind = qs.get("kind", ["top"])[0]
        names = ["cross_section.svg", "section.svg", "cross_section"] if kind in ("section", "cross") else ["layers_top.svg", "top.svg", "top_view.svg", "layers_top"]
        candidate = None
        if files:
            for name in names:
                if files.get(name) and Path(files[name]).is_file():
                    candidate = Path(files[name])
                    break
        if candidate is None and gdir is not None:
            for name in names:
                if (gdir / name).is_file():
                    candidate = gdir / name
                    break
        if candidate is None and files:
            for v in files.values():
                p = Path(v)
                if p.suffix == ".svg" and p.is_file():
                    candidate = p
                    break
        if candidate is None:
            return self._error(404, "geometry preview SVG not available")
        self._send_bytes(candidate.read_bytes(), "image/svg+xml")

    # ------------------------------------------------------------------ POST
    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            body = self._read_json()
        except ValueError as exc:
            return self._error(400, str(exc))
        try:
            if path == "/api/project":
                project = self._body_project(body)
                if project is None:
                    return self._error(400, "project object required")
                res = self.service.save_project(project)
                return self._send_json(res, 200 if res.get("ok") else 400)
            if path.startswith("/api/design/"):
                name = path[len("/api/design/"):].strip("/")
                project = self._body_project(body)
                if name == "theory":
                    return self._send_json(self.service.design_theory(project))
                if name == "winding":
                    return self._send_json(self.service.design_winding(project))
                if name == "geometry":
                    return self._send_json(self.service.design_geometry(project))
                if name == "vias":
                    return self._send_json(self.service.design_vias(project, body.get("options")))
                if name == "terminations":
                    return self._send_json(self.service.design_terminations(project, body.get("options")))
                if name == "losses":
                    return self._send_json(self.service.design_losses(project, body.get("operating")))
                if name == "thermal":
                    return self._send_json(self.service.design_thermal(project, body.get("operating"), body.get("loss_result")))
                if name == "all":
                    return self._send_json(self.service.design_all(project, include_optimization=bool(body.get("include_optimization", False))))
                return self._error(404, f"unknown design endpoint: {name}")
            if path == "/api/cores/select":
                return self._send_json(self.service.select_cores(body.get("requirements", body)))
            if path == "/api/jobs":
                kind = body.get("kind")
                if not isinstance(kind, str):
                    return self._error(400, "job kind required")
                params = body.get("params") if isinstance(body.get("params"), dict) else {k: v for k, v in body.items() if k not in ("kind", "params")}
                res = self.service.submit_job(kind, params)
                return self._send_json(res, 200 if res.get("ok") else 400)
            if path.startswith("/api/jobs/") and path.count("/") == 4:
                parts = path.strip("/").split("/")
                # api jobs <id> <action>
                job_id, action = parts[2], parts[3]
                if action in ("pause", "resume", "cancel", "retry"):
                    res = self.service.job_action(job_id, action)
                    return self._send_json(res, 200 if res.get("ok") else (404 if res.get("status") == "NOT_FOUND" else 400))
                return self._error(404, f"unknown job action: {action}")
            if path == '/api/auto-design':
                params = dict(project=self._body_project(body), options=body.get('options') or {},
                              execute=body.get('execute') is True, max_cases=body.get('max_cases', 2),
                              case_timeout_s=body.get('timeout_s', 120))
                result = self.service.submit_job('auto_design', params)
                return self._send_json(result, 202 if result['ok'] else 400)
            if path == "/api/optimize":
                if body.get("mode") == "job":
                    return self._send_json(self.service.submit_job("optimize", {"project": self._body_project(body), "options": body.get("options") or {}}))
                return self._send_json(self.service.optimize(self._body_project(body), body.get("options")))
            if path == "/api/models/train":
                res = self.service.submit_job("model_train", body)
                return self._send_json(res, 200 if res.get("ok") else 400)
            if path == "/api/export/report":
                project = self._body_project(body)
                design = body.get("design") if isinstance(body.get("design"), dict) else None
                return self._send_json(self.service.export_report(project, design, body.get("out_dir")))
            if path == "/api/export/kicad":
                project = self._body_project(body)
                geometry = body.get("geometry") if isinstance(body.get("geometry"), dict) else None
                return self._send_json(self.service.export_kicad(project, geometry, body.get("out_dir"), body.get("mode")))
            if path == "/api/l4/import":
                return self._send_json(self.service.l4_import(body))
            if path == "/api/l4/template":
                return self._send_json(self.service.l4_template())
            if path == "/api/qa":
                return self._send_json(self.service.run_qa(modules=body.get("modules"), run_tests=bool(body.get("run_tests", False))))
            return self._error(404, f"not found: {path}")
        except ValueError as exc:
            return self._error(400, str(exc))
        except Exception as exc:
            return self._error(500, f"{type(exc).__name__}: {exc}")


def create_server(service: StudioService | None = None, host: str = "127.0.0.1", port: int = 8765) -> StudioHTTPServer:
    service = service or StudioService()
    return StudioHTTPServer((host, int(port)), StudioHandler, service)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run PM-DOS Studio V1 local server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--project", default=None)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    service = StudioService(workspace=args.workspace, project_path=args.project)
    httpd = create_server(service, args.host, args.port)
    host, port = httpd.server_address[:2]
    url = f"http://{host}:{port}/"
    print(f"PM-DOS Studio V1 running at {url}  (hardware={HARDWARE})", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    if not args.no_browser:
        threading.Thread(target=lambda: (time.sleep(0.8), webbrowser.open(url)), daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("Stopping...", flush=True)
    finally:
        httpd.server_close()
        service.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
