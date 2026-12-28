"""KiCad headless integration tests (pcbnew build, save, reload, DRC, read-only artifacts)."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from planarmag.eda.kicad_adapter import export_via_array_board, find_kicad_tools, run_drc
from planarmag.geometry.via_array import ViaArraySpec, generate_via_array

ROOT = Path(__file__).resolve().parents[1]
CAPABILITY_DIR = ROOT / "artifacts" / "capability"
COUPON_PCB = CAPABILITY_DIR / "kicad_via_coupon.kicad_pcb"
COUPON_DRC = CAPABILITY_DIR / "kicad_via_coupon_drc.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestKiCadIntegration(unittest.TestCase):
    def test_headless_board_create_reload(self):
        tools = find_kicad_tools()
        if not tools.get("kicad_python"):
            self.skipTest("KiCad bundled python not found")
        vias = generate_via_array(ViaArraySpec("IT", 2, 3, 1.2e-3, 1.2e-3, 0.30e-3, 25e-6, 1.6e-3, pad_diameter_m=0.60e-3))
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_test_") as tmp:
            out = Path(tmp) / "it.kicad_pcb"
            info = export_via_array_board(vias, out, inlet_width_mm=2.0)
            self.assertTrue(info["saved"])
            self.assertEqual(info["reloaded_via_count"], 6)
            # 4 F.Cu row segments + 3 B.Cu column segments + 2 inlet feed segments
            self.assertEqual(info["reloaded_track_count"], 9)
            self.assertEqual(info["reloaded_pad_count"], 1)
            self.assertEqual(info["reloaded_silk_text_count"], 1)
            self.assertEqual(info["net_count"], 2)
            self.assertTrue(out.exists() and out.stat().st_size > 500)
            self.assertTrue(info.get("research_only"))
            self.assertIn("NOT FOR FABRICATION", info["annotation"])
            if not tools.get("kicad_cli"):
                self.skipTest("kicad-cli not found; generated-board DRC not checked")
            drc_report = Path(tmp) / "it_drc.json"
            drc = run_drc(out, drc_report)
            self.assertTrue(drc["report_exists"])
            self.assertEqual(drc["violation_count"], 0)
            self.assertEqual(drc["unconnected_count"], 0)
            self.assertTrue(drc["drc_clean"])
            raw = json.loads(drc_report.read_text(encoding="utf-8"))
            self.assertEqual(raw["violations"], [])
            self.assertEqual(raw["unconnected_items"], [])

    def test_research_coupon_artifacts_drc_clean(self):
        """Read-only check of the committed research coupon PCB and its DRC report."""
        self.assertTrue(COUPON_PCB.exists(), f"missing artifact: {COUPON_PCB}")
        self.assertTrue(COUPON_DRC.exists(), f"missing artifact: {COUPON_DRC}")
        pcb_hash_before = _sha256(COUPON_PCB)
        drc_hash_before = _sha256(COUPON_DRC)

        report = json.loads(COUPON_DRC.read_text(encoding="utf-8"))
        self.assertEqual(report.get("source"), COUPON_PCB.name)
        self.assertTrue(str(report.get("kicad_version", "")).startswith("10."))
        self.assertEqual(report.get("violations"), [])
        self.assertEqual(report.get("unconnected_items"), [])
        self.assertEqual(len(report.get("violations", [])), 0)
        self.assertEqual(len(report.get("unconnected_items", [])), 0)

        board_text = COUPON_PCB.read_text(encoding="utf-8")
        self.assertIn("NOT FOR FABRICATION", board_text)
        self.assertIn('(net "VIA_GROUP")', board_text)

        tools = find_kicad_tools()
        if not tools.get("kicad_cli"):
            self.skipTest("kicad-cli not found; stored DRC artifact assertions only")
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_artifact_drc_") as tmp:
            live_report = Path(tmp) / "live_drc.json"
            drc = run_drc(COUPON_PCB, live_report)
            self.assertTrue(drc["report_exists"])
            self.assertEqual(drc["violation_count"], 0)
            self.assertEqual(drc["unconnected_count"], 0)
            self.assertTrue(drc["drc_clean"])
            live = json.loads(live_report.read_text(encoding="utf-8"))
            self.assertEqual(live["violations"], [])
            self.assertEqual(live["unconnected_items"], [])

        self.assertEqual(_sha256(COUPON_PCB), pcb_hash_before, "DRC check must not modify the PCB artifact")
        self.assertEqual(_sha256(COUPON_DRC), drc_hash_before, "DRC check must not modify the stored DRC report")


if __name__ == "__main__":
    unittest.main()
