"""Tests for planarmag.studio.kicad_export (offline mocked + optional real KiCad integration)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from planarmag.studio import kicad_export
from planarmag.studio.kicad_export import (
    DEFAULT_OUT_ROOT,
    export_kicad_research_board,
    export_research_board,
    parse_drc_report,
)

ROOT = Path(__file__).resolve().parents[1]
DEMO_PROJECT = ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"

MINIMAL_PROJECT = {
    "id": "UNIT-TEST-PROJECT",
    "name": "unit test",
    "input_voltage_v": 48.0,
    "output_voltage_v": 12.0,
    "output_power_w": 100.0,
    "frequency_hz": 200000.0,
    "vias": {
        "count": 4,
        "finished_diameter_m": 0.0003,
        "plating_m": 25e-6,
        "length_m": 0.0016,
        "pitch_m": 0.001,
    },
}

GEOMETRY_FIXTURE = {
    "vias": [
        {"via_id": f"V{i}", "x_m": (i % 3) * 0.001, "y_m": (i // 3) * 0.001,
         "finished_diameter_m": 0.0003, "pad_diameter_m": 0.0006, "plating_thickness_m": 25e-6,
         "barrel_length_m": 0.00088}
        for i in range(5)
    ]
}

FAKE_TOOLS = {"kicad_cli": r"D:\fake\kicad-cli.exe", "kicad_python": r"D:\fake\python.exe"}


def _fake_builder_factory(calls: list[dict]):
    def _fake_build(vias, out_pcb, *, label, inlet_width_mm):
        calls.append({
            "vias": list(vias), "out_pcb": str(out_pcb), "label": label, "inlet_width_mm": inlet_width_mm,
        })
        out_pcb = Path(out_pcb)
        out_pcb.parent.mkdir(parents=True, exist_ok=True)
        out_pcb.write_text(
            '(kicad_pcb (version 20241229) (generator "pcbnew")\n'
            '  (net 0 "") (net 1 "VIA_GROUP")\n'
            f'  (gr_text "{label.replace(chr(10), chr(92) + "n")}")\n)\n',
            encoding="utf-8",
        )
        # pad to >200 bytes
        with out_pcb.open("a", encoding="utf-8") as fh:
            fh.write(" " * 240 + "\n")
        return {
            "pcbnew_version": "10.0.3-mock",
            "saved": True,
            "reloaded_via_count": len(list(vias)),
            "reloaded_track_count": len(list(vias)),
            "reloaded_pad_count": 1 if inlet_width_mm else 0,
            "reloaded_silk_text_count": 1,
            "net_count": 2,
            "annotation": label,
            "board_outline_bbox_mm": [-5.0, -20.0, 15.0, -5.0],
        }
    return _fake_build


def _write_fake_stackup(kicad_python, in_pcb, out_pcb, copper_layers, work_dir):
    in_text = Path(in_pcb).read_text(encoding="utf-8")
    label_lines = [line for line in in_text.splitlines() if "gr_text" in line]
    label_line = label_lines[0] if label_lines else ''
    Path(out_pcb).write_text(
        '(kicad_pcb (version 20241229) (generator "pcbnew")\n'
        '  (layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (6 "In2.Cu" signal) (31 "B.Cu" signal))\n'
        '  (net 0 "") (net 1 "VIA_GROUP")\n'
        f'  {label_line}\n'
        '  (gr_text "In1.Cu RESERVED") (gr_text "In2.Cu RESERVED")\n)\n' + " " * 240 + "\n",
        encoding="utf-8",
    )
    return {
        "copper_layers_before": 2,
        "copper_layers": copper_layers,
        "copper_layer_names": ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
        "reserved_marker_texts": ["In1.Cu RESERVED", "In2.Cu RESERVED"],
        "pcbnew_version": "10.0.3-mock",
        "saved": True,
    }


def _fake_drc_factory(violations: int = 0, unconnected: int = 0, calls: list | None = None):
    def _fake_drc(kicad_cli, board, drc_path):
        if calls is not None:
            calls.append({"kicad_cli": kicad_cli, "board": str(board), "drc_path": str(drc_path)})
        payload = {
            "date": "2026-12-30T00:00:00",
            "kicad_version": "10.0.3-mock",
            "coordinate_units": "mm",
            "source": Path(board).name,
            "violations": [
                {"type": "clearance", "severity": "error", "description": f"violation {i}"} for i in range(violations)
            ],
            "unconnected_items": [
                {"type": "unconnected_items", "severity": "error", "description": f"unconnected {i}"} for i in range(unconnected)
            ],
            "schematic_parity": [],
        }
        Path(drc_path).write_text(json.dumps(payload), encoding="utf-8")
        parsed = parse_drc_report(drc_path)
        parsed.update({"command": ["fake"], "returncode": 0, "stdout_tail": "", "stderr_tail": "", "report_exists": True, "status": "PARSED"})
        return parsed
    return _fake_drc


def _fake_svg(kicad_cli, board, out_svg, layers):
    out_svg = Path(out_svg)
    out_svg.write_text(f'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" data-layers="{layers}">' + "<g/>" * 30 + "</svg>", encoding="utf-8")
    return {"ok": True, "path": str(out_svg), "layers": layers, "returncode": 0, "bytes": out_svg.stat().st_size, "error": None}


class DrcParserTests(unittest.TestCase):
    def test_parse_drc_fixture_with_violations(self):
        fixture = {
            "date": "2026-12-30T01:02:03",
            "kicad_version": "10.0.3",
            "coordinate_units": "mm",
            "source": "board.kicad_pcb",
            "violations": [
                {"type": "clearance", "severity": "error", "description": "clearance violation"},
                {"type": "copper_edge_clearance", "severity": "error", "description": "edge violation"},
                {"type": "silk_over_copper", "severity": "warning", "description": "silk warning"},
            ],
            "unconnected_items": [
                {"type": "unconnected_items", "severity": "error", "description": "unconnected item"},
            ],
            "schematic_parity": [],
        }
        with tempfile.TemporaryDirectory(prefix="pmdos_drc_fixture_") as tmp:
            p = Path(tmp) / "drc.json"
            p.write_text(json.dumps(fixture), encoding="utf-8")
            parsed = parse_drc_report(p)
            self.assertTrue(parsed["parsed"])
            self.assertEqual(parsed["violation_count"], 3)
            self.assertEqual(parsed["unconnected_count"], 1)
            self.assertFalse(parsed["drc_clean"])
            self.assertEqual(parsed["violation_types"], {"clearance": 1, "copper_edge_clearance": 1, "silk_over_copper": 1})
            self.assertEqual(parsed["severity_counts"], {"error": 2, "warning": 1})
            self.assertEqual(len(parsed["violations_sample"]), 3)
            self.assertEqual(parsed["unconnected_sample"][0]["description"], "unconnected item")
            self.assertEqual(parsed["kicad_version"], "10.0.3")
            self.assertIn("not electrical", parsed["note"])
            # raw text path also works
            parsed_text = parse_drc_report(json.dumps(fixture))
            self.assertEqual(parsed_text["violation_count"], 3)

    def test_parse_drc_clean_fixture(self):
        parsed = parse_drc_report(json.dumps({"violations": [], "unconnected_items": [], "schematic_parity": []}))
        self.assertTrue(parsed["parsed"])
        self.assertEqual(parsed["violation_count"], 0)
        self.assertEqual(parsed["unconnected_count"], 0)
        self.assertTrue(parsed["drc_clean"])
        self.assertEqual(parsed["violation_types"], {})

    def test_parse_drc_malformed_and_non_object(self):
        for bad in ("{not json", "", "[1,2,3]"):
            parsed = parse_drc_report(bad)
            self.assertFalse(parsed["parsed"])
            self.assertIsNone(parsed["violation_count"])
            self.assertIsNone(parsed["drc_clean"])
            self.assertIn("parse_error", parsed)

    def test_parse_drc_missing_lists_treated_as_empty(self):
        parsed = parse_drc_report(json.dumps({"kicad_version": "10.0.3"}))
        self.assertTrue(parsed["parsed"])
        self.assertEqual(parsed["violation_count"], 0)
        self.assertEqual(parsed["drc_clean"], True)


class InvalidInputTests(unittest.TestCase):
    def _assert_invalid(self, result):
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "INVALID_INPUT")
        self.assertIsNone(result["kicad_pcb"])
        self.assertTrue(result["not_for_fabrication"])
        self.assertEqual(result["hardware"], "NOT_RELEASED")
        self.assertEqual(result["files"], {})
        self.assertEqual(result["checks"][0]["status"], "FAIL")

    def test_non_dict_project(self):
        self._assert_invalid(export_kicad_research_board(["not", "a", "dict"]))

    def test_empty_project(self):
        self._assert_invalid(export_kicad_research_board({}))

    def test_bad_geometry_and_options_types(self):
        self._assert_invalid(export_kicad_research_board(MINIMAL_PROJECT, geometry="bad"))
        self._assert_invalid(export_kicad_research_board(MINIMAL_PROJECT, options="bad"))

    def test_bad_copper_layers_option(self):
        for bad in (1, 3, 6, True, "4", 4.0):
            res = export_kicad_research_board(MINIMAL_PROJECT, options={"copper_layers": bad})
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "INVALID_INPUT")
            self.assertIn("copper_layers", res["error"])

    def test_alias_identity(self):
        self.assertIs(export_research_board, export_kicad_research_board)


class BlockedWithoutKiCadTests(unittest.TestCase):
    def test_missing_both_tools_returns_blocked_without_creating_files(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_blocked_") as tmp:
            out_dir = Path(tmp) / "should_not_exist"
            with mock.patch.object(kicad_export, "find_kicad_tools", return_value={"kicad_cli": None, "kicad_python": None}):
                res = export_kicad_research_board(MINIMAL_PROJECT, out_dir=out_dir)
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "BLOCKED")
            self.assertIsNone(res["kicad_pcb"])
            self.assertEqual(res["files"], {})
            self.assertTrue(res["not_for_fabrication"])
            self.assertEqual(res["hardware"], "NOT_RELEASED")
            self.assertIn("unavailable", res["error"])
            self.assertTrue(any("no board" in w for w in res["warnings"]))
            self.assertFalse(out_dir.exists(), "BLOCKED export must not create output files/dirs")
            statuses = {c["id"]: c["status"] for c in res["checks"]}
            self.assertEqual(statuses["tools_kicad_python"], "FAIL")
            self.assertEqual(statuses["tools_kicad_cli"], "FAIL")

    def test_missing_kicad_cli_only_returns_blocked(self):
        with mock.patch.object(kicad_export, "find_kicad_tools", return_value={"kicad_cli": None, "kicad_python": FAKE_TOOLS["kicad_python"]}):
            res = export_kicad_research_board(MINIMAL_PROJECT)
        self.assertEqual(res["status"], "BLOCKED")
        self.assertIsNone(res["kicad_pcb"])

    def test_missing_kicad_python_only_returns_blocked(self):
        with mock.patch.object(kicad_export, "find_kicad_tools", return_value={"kicad_cli": FAKE_TOOLS["kicad_cli"], "kicad_python": None}):
            res = export_kicad_research_board(MINIMAL_PROJECT)
        self.assertEqual(res["status"], "BLOCKED")


class MockedPipelineTests(unittest.TestCase):
    def _run(self, project=None, geometry=None, out_dir=None, options=None, violations=0, unconnected=0, builder_calls=None, stackup_calls=None, drc_calls=None, gen=None):
        builder_calls = builder_calls if builder_calls is not None else []
        stackup_calls = stackup_calls if stackup_calls is not None else []
        drc_calls = drc_calls if drc_calls is not None else []

        def _fake_stackup(py, inp, outp, layers, work):
            stackup_calls.append({"python": py, "in": str(inp), "out": str(outp), "layers": layers})
            return _write_fake_stackup(py, inp, outp, layers, work)

        patches = [
            mock.patch.object(kicad_export, "find_kicad_tools", return_value=dict(FAKE_TOOLS)),
            mock.patch.object(kicad_export, "_build_via_board", side_effect=_fake_builder_factory(builder_calls)),
            mock.patch.object(kicad_export, "_apply_stackup", side_effect=_fake_stackup),
            mock.patch.object(kicad_export, "_run_drc", side_effect=_fake_drc_factory(violations, unconnected, drc_calls)),
            mock.patch.object(kicad_export, "_export_svg", side_effect=_fake_svg),
        ]
        if gen is not None:
            patches.append(mock.patch.object(kicad_export, "generate_geometry", side_effect=gen))
        for p in patches:
            p.start()
        try:
            res = export_kicad_research_board(project if project is not None else MINIMAL_PROJECT, geometry=geometry, out_dir=out_dir, options=options)
        finally:
            for p in reversed(patches):
                p.stop()
        return res

    def test_mocked_4layer_export_contract_and_files(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_mock_") as tmp:
            out_dir = Path(tmp) / "run"
            builder_calls: list[dict] = []
            stackup_calls: list[dict] = []
            drc_calls: list[dict] = []
            res = self._run(geometry=GEOMETRY_FIXTURE, out_dir=out_dir, builder_calls=builder_calls, stackup_calls=stackup_calls, drc_calls=drc_calls)
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "PARTIAL")
            self.assertTrue(res["partial"])
            self.assertFalse(res["complete_spps_pcb"])
            self.assertTrue(res["not_for_fabrication"])
            self.assertEqual(res["hardware"], "NOT_RELEASED")
            self.assertEqual(res["run_dir"], str(out_dir))
            # vias from provided geometry
            self.assertEqual(len(builder_calls), 1)
            self.assertEqual(len(builder_calls[0]["vias"]), 5)
            self.assertEqual(res["coverage"]["via_source"], "provided_geometry")
            self.assertIn("NOT FOR FABRICATION", builder_calls[0]["label"])
            self.assertIn("HARDWARE NOT_RELEASED", builder_calls[0]["label"])
            self.assertEqual(len(stackup_calls), 1)
            self.assertEqual(stackup_calls[0]["layers"], 4)
            self.assertEqual(len(drc_calls), 1)
            self.assertEqual(drc_calls[0]["kicad_cli"], FAKE_TOOLS["kicad_cli"])
            # contract keys
            for key in ("ok", "status", "kicad_pcb", "drc", "previews", "files", "checks", "warnings", "not_for_fabrication", "hardware"):
                self.assertIn(key, res)
            self.assertTrue(Path(res["kicad_pcb"]).exists())
            self.assertEqual(res["drc"]["violation_count"], 0)
            self.assertEqual(res["drc"]["unconnected_count"], 0)
            self.assertTrue(res["drc"]["drc_clean"])
            self.assertEqual(res["coverage"]["copper_layers"], ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"])
            self.assertEqual(res["coverage"]["routed_layers"], ["F.Cu", "B.Cu"])
            self.assertEqual(res["coverage"]["reserved_layers"], ["In1.Cu", "In2.Cu"])
            self.assertEqual(sorted(res["previews"]["layers"].keys()), ["B.Cu", "F.Cu", "In1.Cu", "In2.Cu"])
            self.assertTrue(Path(res["previews"]["overview_svg"]).exists())
            self.assertTrue(Path(res["previews"]["board_summary"]).exists())
            self.assertIn("NOT FOR FABRICATION", Path(res["previews"]["board_summary"]).read_text(encoding="utf-8"))
            # files all exist and no duplicates
            self.assertEqual(len(res["files"]["all"]), len(set(res["files"]["all"])))
            for f in res["files"]["all"]:
                self.assertTrue(Path(f).exists(), f"missing file {f}")
            result_disk = json.loads(Path(res["files"]["result_json"]).read_text(encoding="utf-8"))
            self.assertEqual(result_disk["status"], "PARTIAL")
            self.assertEqual(result_disk["hardware"], "NOT_RELEASED")
            self.assertEqual(result_disk["drc"]["violation_count"], 0)
            statuses = {c["id"]: c["status"] for c in res["checks"]}
            self.assertEqual(statuses["board_built"], "PASS")
            self.assertEqual(statuses["drc_report"], "PASS")
            self.assertEqual(statuses["preview_svg"], "PASS")
            self.assertEqual(statuses["coverage_scope"], "WARN")
            board_text = Path(res["kicad_pcb"]).read_text(encoding="utf-8")
            self.assertIn("NOT FOR FABRICATION", board_text)
            self.assertIn("HARDWARE NOT_RELEASED", board_text)

    def test_no_overwrite_second_run_gets_new_subdir(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_mock2_") as tmp:
            out_dir = Path(tmp) / "existing"
            out_dir.mkdir()
            (out_dir / "sentinel.txt").write_text("keep me", encoding="utf-8")
            r1 = self._run(geometry=GEOMETRY_FIXTURE, out_dir=out_dir)
            r2 = self._run(geometry=GEOMETRY_FIXTURE, out_dir=out_dir)
            self.assertTrue(r1["ok"] and r2["ok"])
            # the base directory already existed -> both runs get fresh run_* subdirs
            self.assertTrue(r1["run_dir"].startswith(str(out_dir) + kicad_export.os.sep + "run_"))
            self.assertTrue(r2["run_dir"].startswith(str(out_dir) + kicad_export.os.sep + "run_"))
            self.assertNotEqual(r1["run_dir"], r2["run_dir"])
            self.assertEqual(Path(r1["kicad_pcb"]).read_bytes(), Path(r2["kicad_pcb"]).read_bytes())
            self.assertEqual((out_dir / "sentinel.txt").read_text(encoding="utf-8"), "keep me")
            # third call when the base does not exist is used directly, fourth nests
            new_base = Path(tmp) / "fresh_base"
            r3 = self._run(geometry=GEOMETRY_FIXTURE, out_dir=new_base)
            r4 = self._run(geometry=GEOMETRY_FIXTURE, out_dir=new_base)
            self.assertEqual(r3["run_dir"], str(new_base))
            self.assertTrue(r4["run_dir"].startswith(str(new_base) + kicad_export.os.sep + "run_"))
            self.assertTrue(Path(r3["kicad_pcb"]).exists(), "second run must not delete first run")

    def test_mocked_drc_violations_are_reported_not_hidden(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_mock3_") as tmp:
            res = self._run(geometry=GEOMETRY_FIXTURE, out_dir=Path(tmp) / "run", violations=2, unconnected=1)
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "PARTIAL")
            self.assertEqual(res["drc"]["violation_count"], 2)
            self.assertEqual(res["drc"]["unconnected_count"], 1)
            self.assertFalse(res["drc"]["drc_clean"])
            statuses = {c["id"]: c["status"] for c in res["checks"]}
            self.assertEqual(statuses["drc_report"], "WARN")
            self.assertTrue(any("DRC not clean" in w for w in res["warnings"]))
            self.assertIn("2 violation(s), 1 unconnected", Path(res["previews"]["board_summary"]).read_text(encoding="utf-8"))

    def test_two_layer_option_skips_stackup(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_mock4_") as tmp:
            stackup_calls: list = []
            res = self._run(geometry=GEOMETRY_FIXTURE, out_dir=Path(tmp) / "run", options={"copper_layers": 2}, stackup_calls=stackup_calls)
            self.assertTrue(res["ok"])
            self.assertEqual(stackup_calls, [])
            self.assertEqual(res["coverage"]["copper_layers"], ["F.Cu", "B.Cu"])
            self.assertEqual(res["coverage"]["reserved_layers"], [])
            self.assertEqual(sorted(res["previews"]["layers"].keys()), ["B.Cu", "F.Cu"])

    def test_geometry_generation_fallback_to_project_grid(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_mock5_") as tmp:
            builder_calls: list[dict] = []
            exc = RuntimeError("geometry boom")
            res = self._run(project=MINIMAL_PROJECT, out_dir=Path(tmp) / "run", builder_calls=builder_calls, gen=exc)
            self.assertTrue(res["ok"])
            self.assertEqual(res["coverage"]["via_source"], "project_via_params_simplified_grid")
            self.assertEqual(len(builder_calls[0]["vias"]), 4)
            self.assertTrue(any("geometry" in w for w in res["warnings"]))
            # generated grid centered: 4 vias -> 2x2 pitch 1.0 mm
            xs = sorted({round(v.x_m * 1e3, 6) for v in builder_calls[0]["vias"]})
            ys = sorted({round(v.y_m * 1e3, 6) for v in builder_calls[0]["vias"]})
            self.assertEqual(xs, [-0.5, 0.5])
            self.assertEqual(ys, [-0.5, 0.5])

    def test_generate_geometry_ok_result_is_used(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_mock6_") as tmp:
            builder_calls: list[dict] = []
            fake_gen = {"ok": True, "status": "WARN", "geometry": {"vias": GEOMETRY_FIXTURE["vias"][:3]}}
            res = self._run(project=MINIMAL_PROJECT, out_dir=Path(tmp) / "run", builder_calls=builder_calls, gen=lambda project: fake_gen)
            self.assertTrue(res["ok"])
            self.assertEqual(res["coverage"]["via_source"], "generated_project_geometry")
            self.assertEqual(len(builder_calls[0]["vias"]), 3)

    def test_board_build_failure_returns_failed_and_cleans_run_dir(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_mock7_") as tmp:
            out_dir = Path(tmp) / "run_fail"
            with mock.patch.object(kicad_export, "find_kicad_tools", return_value=dict(FAKE_TOOLS)), \
                 mock.patch.object(kicad_export, "_build_via_board", side_effect=RuntimeError("pcbnew crashed")):
                res = export_kicad_research_board(MINIMAL_PROJECT, geometry=GEOMETRY_FIXTURE, out_dir=out_dir)
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "FAILED")
            self.assertIn("pcbnew crashed", res["error"])
            self.assertIsNone(res["kicad_pcb"])
            self.assertFalse(out_dir.exists())

    def test_bad_pad_diameter_is_replaced_with_warning(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_mock8_") as tmp:
            builder_calls: list[dict] = []
            geom = {"vias": [{"x_m": 0.0, "y_m": 0.0, "finished_diameter_m": 0.0003, "pad_diameter_m": 0.0001}]}
            res = self._run(geometry=geom, out_dir=Path(tmp) / "run", builder_calls=builder_calls)
            self.assertTrue(res["ok"])
            via = builder_calls[0]["vias"][0]
            self.assertAlmostEqual(via.pad_diameter_m, 0.0006)
            self.assertTrue(any("pad_diameter_m" in w for w in res["warnings"]))

    def test_default_out_root_location(self):
        self.assertEqual(DEFAULT_OUT_ROOT, ROOT / "artifacts" / "v1_studio" / "kicad")
        self.assertEqual(DEFAULT_OUT_ROOT.parts[-3:], ("artifacts", "v1_studio", "kicad"))

    def test_project_geometry_in_memory_runs_without_kicad(self):
        """The real in-memory geometry generator integrates with via resolution (pipeline mocked)."""
        project = json.loads(DEMO_PROJECT.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_mock9_") as tmp:
            builder_calls: list[dict] = []
            res = self._run(project=project, out_dir=Path(tmp) / "run", builder_calls=builder_calls)
            self.assertTrue(res["ok"])
            self.assertEqual(res["coverage"]["via_source"], "generated_project_geometry")
            self.assertEqual(len(builder_calls[0]["vias"]), 6)
            self.assertEqual(res["vias_summary"]["count"], 6)


class RealKiCadIntegrationTests(unittest.TestCase):
    """Runs the real bundled pcbnew + kicad-cli DRC/SVG pipeline when available."""

    def test_real_export_demo_project_to_temp(self):
        tools = kicad_export.find_kicad_tools()
        if not tools.get("kicad_cli") or not tools.get("kicad_python"):
            self.skipTest("KiCad 10 (kicad-cli + bundled pcbnew python) not available")
        project = json.loads(DEMO_PROJECT.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="pmdos_kicad_real_") as tmp:
            res = export_kicad_research_board(project, out_dir=Path(tmp) / "run")
            self.assertTrue(res["ok"], res.get("error"))
            self.assertEqual(res["status"], "PARTIAL")
            self.assertTrue(res["not_for_fabrication"])
            self.assertEqual(res["hardware"], "NOT_RELEASED")
            self.assertFalse(res["complete_spps_pcb"])
            board = Path(res["kicad_pcb"])
            self.assertTrue(board.exists() and board.stat().st_size > 500)
            text = board.read_text(encoding="utf-8")
            self.assertIn("NOT FOR FABRICATION", text)
            self.assertIn("HARDWARE NOT_RELEASED", text)
            self.assertIn("In1.Cu", text)
            self.assertIn("In2.Cu", text)
            self.assertEqual(res["drc"]["status"], "PARSED")
            self.assertEqual(res["drc"]["violation_count"], 0)
            self.assertEqual(res["drc"]["unconnected_count"], 0)
            self.assertTrue(res["drc"]["drc_clean"])
            self.assertTrue(Path(res["files"]["drc_json"]).exists())
            raw_drc = json.loads(Path(res["files"]["drc_json"]).read_text(encoding="utf-8"))
            self.assertEqual(raw_drc["violations"], [])
            self.assertEqual(raw_drc["unconnected_items"], [])
            for name in ("F.Cu", "B.Cu", "In1.Cu", "In2.Cu"):
                self.assertIn(name, res["previews"]["layers"])
                svg = Path(res["previews"]["layers"][name])
                self.assertTrue(svg.exists() and svg.stat().st_size > 100)
                self.assertIn("<svg", svg.read_text(encoding="utf-8")[:400])
            self.assertGreater(res["board_summary"]["builder"]["reloaded_via_count"], 0)
            # second run does not overwrite
            res2 = export_kicad_research_board(project, out_dir=Path(tmp) / "run")
            self.assertTrue(res2["ok"])
            self.assertNotEqual(res2["run_dir"], res["run_dir"])
            self.assertTrue(board.exists())


if __name__ == "__main__":
    unittest.main()
