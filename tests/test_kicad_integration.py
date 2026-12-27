"""KiCad headless integration test (pcbnew build, save, reload)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from planarmag.eda.kicad_adapter import export_via_array_board, find_kicad_tools
from planarmag.geometry.via_array import ViaArraySpec, generate_via_array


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
            self.assertEqual(info["reloaded_track_count"], 1)
            self.assertTrue(out.exists() and out.stat().st_size > 500)
            self.assertTrue(info.get("research_only"))


if __name__ == "__main__":
    unittest.main()
