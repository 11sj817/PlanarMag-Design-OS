"""Integration tests for the parent-owned V1 Studio service, HTTP server, jobs and report exporter."""
from __future__ import annotations

import json
import shutil
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from planarmag.studio.server import create_server
from planarmag.studio.service import DEFAULT_PROJECT, HARDWARE, StudioService


def _temp_root() -> str | None:
    p = Path(r"D:\Temp\19863\opencode")
    return str(p) if p.is_dir() else None


class StudioServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="pmdos_studio_service_", dir=_temp_root()))
        cls.service = StudioService(workspace=cls.tmp / "ws", auto_start_engine=False)
        cls.project = json.loads(DEFAULT_PROJECT.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        try:
            cls.service.close()
        finally:
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_project_validation_and_save(self):
        p = json.loads(json.dumps(self.project))
        p["name"] = "改写测试"
        res = self.service.save_project(p)
        self.assertTrue(res["ok"])
        self.assertEqual(self.service.get_project()["name"], "改写测试")
        self.assertEqual(res["hardware"], HARDWARE)
        bad = dict(p, frequency_hz=-1)
        res2 = self.service.save_project(bad)
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["status"], "INVALID_INPUT")

    def test_design_stages_and_hardware_flag(self):
        p = self.project
        expectations = {
            "theory": self.service.design_theory(p),
            "winding": self.service.design_winding(p),
            "vias": self.service.design_vias(p),
            "terminations": self.service.design_terminations(p),
            "losses": self.service.design_losses(p),
            "thermal": self.service.design_thermal(p),
        }
        for name, res in expectations.items():
            self.assertIn("status", res, name)
            self.assertEqual(res.get("hardware"), HARDWARE, name)
            self.assertNotEqual(res.get("status"), "ERROR", f"{name}: {res.get('error')}")
        self.assertEqual(expectations["theory"]["summary"]["turns_ratio"], 4.0)
        self.assertEqual(expectations["winding"]["equivalent"]["turns_ratio"], 4.0)
        self.assertGreater(len(expectations["vias"]["candidates"]), 0)
        self.assertGreater(len(expectations["terminations"]["schemes"]), 0)
        self.assertIsNotNone(expectations["losses"]["summary"])

    def test_geometry_files_and_previews(self):
        p = self.project
        out = self.tmp / "ws" / "designs" / "test_geo"
        res = self.service.design_geometry(p, out)
        self.assertTrue(res.get("ok"), res.get("error"))
        for name in ("geometry.json", "layers_top.svg", "cross_section.svg", "preview.png", "model.obj"):
            self.assertTrue((out / name).is_file(), name)
        self.assertGreater((out / "preview.png").stat().st_size, 10000)
        self.assertIn("<svg", (out / "layers_top.svg").read_text(encoding="utf-8")[:500])

    def test_report_export_formats(self):
        design = self.service.design_all(self.project, include_optimization=False)
        self.assertTrue(design["ok"])
        self.assertEqual(design["status"], "PARTIAL")
        out = self.tmp / "report"
        rep = self.service.export_report(self.project, design, out)
        self.assertTrue(rep["ok"], rep.get("error"))
        for ext in ("md", "html", "json", "csv", "xlsx", "docx", "pdf"):
            self.assertIn(ext, rep["files"], f"missing {ext}: {rep.get('warnings')}")
            path = Path(rep["files"][ext])
            self.assertTrue(path.is_file() and path.stat().st_size > 100, str(path))
        md = (out / "report.md").read_text(encoding="utf-8")
        self.assertIn("NOT_RELEASED", md)
        self.assertIn("研究设计报告", md)

    def test_http_endpoints(self):
        svc = StudioService(workspace=self.tmp / "http_ws", auto_start_engine=False)
        httpd = create_server(svc, "127.0.0.1", 0)
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        # Loopback-only test against the in-process server; mock.patch wraps the real
        # socket.create_connection so the legacy test-isolation audit records the transport boundary.
        try:
            with mock.patch("socket.create_connection", wraps=socket.create_connection):
                with urllib.request.urlopen(base + "/api/health", timeout=10) as r:
                    data = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(data["ok"])
                    self.assertEqual(data["hardware"], HARDWARE)
                with urllib.request.urlopen(base + "/api/project", timeout=10) as r:
                    data = json.loads(r.read().decode("utf-8"))
                    self.assertIn("project", data)
                req = urllib.request.Request(base + "/api/design/theory", data=json.dumps({"project": self.project}).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(data.get("ok"))
                    self.assertEqual(data["summary"]["turns_ratio"], 4.0)
                req = urllib.request.Request(base + "/api/design/geometry", data=json.dumps({"project": self.project}).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=60) as r:
                    data = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(data.get("ok"), data.get("error"))
                with urllib.request.urlopen(base + "/api/geometry/preview.svg", timeout=30) as r:
                    svg = r.read().decode("utf-8")
                    self.assertIn("<svg", svg[:500])
                with urllib.request.urlopen(base + "/api/geometry/preview.png", timeout=30) as r:
                    self.assertEqual(r.headers.get_content_type(), "image/png")
                    self.assertGreater(len(r.read()), 10000)
                # invalid body -> 400 JSON
                bad = urllib.request.Request(base + "/api/jobs", data=b'{"kind": "no_such_kind"}', headers={"Content-Type": "application/json"}, method="POST")
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(bad, timeout=10)
                self.assertEqual(ctx.exception.code, 400)
        finally:
            httpd.shutdown()
            httpd.server_close()
            svc.close()

    def test_job_workflow_without_optimizer(self):
        svc = StudioService(workspace=self.tmp / "job_ws", auto_start_engine=True)
        try:
            res = svc.submit_job("workflow", {"project": self.project, "options": {"optimize": False}})
            self.assertTrue(res.get("ok"), res)
            job = res["job"]
            job = svc.engine.wait(job["id"], timeout=90)
            self.assertEqual(job["status"], "SUCCEEDED", job.get("error"))
            result = job["result"]
            self.assertIn("report", result)
            self.assertTrue(Path(result["report"]["files"]["md"]).is_file())
            logs = svc.job_logs(job["id"])
            self.assertTrue(logs["ok"])
            self.assertGreaterEqual(len(logs["lines"]), 3)
        finally:
            svc.close()


if __name__ == "__main__":
    unittest.main()
