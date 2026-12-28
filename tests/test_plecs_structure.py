"""Offline tests for the read-only native PLECS structure extractor.

No PLECS process, XML-RPC call, simulation or network access is used.  Synthetic
models live in temporary directories; the real sibling ``LLC16K.plecs`` is only
read and its SHA-256 is checked before/after.  Tests that need the real model
skip cleanly when the sibling research folder is not present.
"""

from __future__ import annotations

import collections
import contextlib
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

SCRIPT = ROOT / "scripts" / "extract_plecs_model_structure.py"
_SPEC = importlib.util.spec_from_file_location("extract_plecs_model_structure_under_test", SCRIPT)
extract = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = extract
assert _SPEC.loader is not None
_SPEC.loader.exec_module(extract)

REAL_MODEL = extract.default_model_path()
REAL_ARTIFACT = ROOT / "artifacts" / "plecs_llc16k_structure.json"
EXPECTED_REAL_SHA256 = "8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7"

TOP_LEVEL_KEYS = {
    "schema_version",
    "generated_at",
    "generator",
    "status",
    "read_only",
    "executed",
    "simulation_executed",
    "model_modified",
    "errors",
    "warnings",
    "unparsed_lines",
    "source",
    "format",
    "parser",
    "header",
    "initialization",
    "terminals",
    "schematic",
    "model_summary",
    "sibling_files",
    "extraction",
    "parse_diagnostics",
}

_UPDATE_BODY_LINES = ["double x0 = 0;"] + [f"x{i} = x{i - 1} + {i} * 2;" for i in range(1, 24)]
_UPDATE_BODY_DECODED = "\n".join(_UPDATE_BODY_LINES)
assert len(_UPDATE_BODY_DECODED) > 300


def _synthetic_model_text() -> str:
    update_first = _UPDATE_BODY_LINES[0]
    update_rest = _UPDATE_BODY_LINES[1:]
    update_literal = f'        Value         "{update_first}\\n"\n' + "".join(
        f'"{line}\\n"\n' for line in update_rest[:-1]
    ) + f'"{update_rest[-1]}"\n'
    return (
        "Plecs {\n"
        '  Name          "SYN_LLC"\n'
        '  Version       "4.7"\n'
        '  CircuitModel  "ContStateSpace"\n'
        '  StartTime     "0.0"\n'
        '  TimeSpan      "0.002"\n'
        '  Timeout       ""\n'
        '  Solver        "radau"\n'
        '  MaxStep       "1e-6"\n'
        '  InitStep      "1"\n'
        '  FixedStep     "1e-3"\n'
        '  InitializationCommands "% synth header comment\\n"\n'
        '"% second comment\\n"\n'
        '"V_DC = 48;\\n"\n'
        '"R_pri = 0.0151;\\n"\n'
        '"L_ext = 2e-06;\\n"\n'
        '"L_p = 1.0e-06;\\n"\n'
        '"k_bad = 1/0;\\n"\n'
        '"a = 2; b = a*3;\\n"\n'
        '  InitialState  "1"\n'
        "  Terminal {\n"
        "    Type          Output\n"
        '    Index         "1"\n'
        "  }\n"
        "  Schematic {\n"
        "    Location      [10, 10; 500, 400]\n"
        "    ZoomFactor    1\n"
        "    Component {\n"
        "      Type          Transformer\n"
        '      Name          "T1"\n'
        "      Show          on\n"
        "      Position      [100, 100]\n"
        "      Direction     right\n"
        "      Flipped       off\n"
        "      LabelPosition south\n"
        "      Parameter {\n"
        '        Variable      "Windings"\n'
        '        Value         "[1 2]"\n'
        "        Show          off\n"
        "      }\n"
        "      Parameter {\n"
        '        Variable      "n"\n'
        '        Value         "[1 1/2]"\n'
        "        Show          off\n"
        "      }\n"
        "      Parameter {\n"
        '        Variable      "Polarity"\n'
        '        Value         "+"\n'
        "        Show          off\n"
        "      }\n"
        "      Parameter {\n"
        '        Variable      "Lm"\n'
        '        Value         "inf"\n'
        "        Show          off\n"
        "      }\n"
        "    }\n"
        "    Component {\n"
        "      Type          Inductor\n"
        '      Name          "Lr"\n'
        "      Show          on\n"
        "      Position      [150, 100]\n"
        "      Direction     right\n"
        "      Flipped       off\n"
        "      Parameter {\n"
        '        Variable      "L"\n'
        '        Value         "L_ext+L_p"\n'
        "        Show          off\n"
        "      }\n"
        "    }\n"
        "    Component {\n"
        "      Type          Resistor\n"
        '      Name          "Load"\n'
        "      Show          on\n"
        "      Position      [200, 100]\n"
        "      Direction     right\n"
        "      Flipped       off\n"
        "      Parameter {\n"
        '        Variable      "R"\n'
        '        Value         "V_DC/V_DC*10"\n'
        "        Show          off\n"
        "      }\n"
        "    }\n"
        "    Component {\n"
        "      Type          CScript\n"
        '      Name          "Ctrl"\n'
        "      Show          on\n"
        "      Position      [250, 100]\n"
        "      Direction     right\n"
        "      Flipped       off\n"
        "      Parameter {\n"
        '        Variable      "NumInputs"\n'
        '        Value         "2"\n'
        "        Show          off\n"
        "      }\n"
        "      Parameter {\n"
        '        Variable      "NumOutputs"\n'
        '        Value         "[1 2]"\n'
        "        Show          off\n"
        "      }\n"
        "      Parameter {\n"
        '        Variable      "Ts"\n'
        '        Value         "5e-8"\n'
        "        Show          off\n"
        "      }\n"
        "      Parameter {\n"
        '        Variable      "Parameters"\n'
        '        Value         "V_DC R_pri"\n'
        "        Show          off\n"
        "      }\n"
        "      Parameter {\n"
        '        Variable      "UpdateFcn"\n'
        f"{update_literal}"
        "        Show          off\n"
        "      }\n"
        "    }\n"
        "    Component {\n"
        "      Type          Scope\n"
        '      Name          "Scope"\n'
        "      Show          on\n"
        "      Position      [300, 100]\n"
        "      Direction     right\n"
        "      Flipped       off\n"
        '      State         "AAAA/wAAAAD9"\n'
        '      SavedViews    "AAAAAgAAAAA="\n'
        '      HeaderState   "AAAA/wAAAAAAAAAB"\n'
        '      PlotPalettes  "AAAAAQAAAAE="\n'
        '      Axes          "1"\n'
        '      TimeRange     "0"\n'
        "      Axis {\n"
        '        Name          "iLr"\n'
        '        Signals       {"iLr"}\n'
        "      }\n"
        "    }\n"
        "    Component {\n"
        "      Type          PlecsProbe\n"
        '      Name          "Feedback"\n'
        "      Show          on\n"
        "      Position      [320, 100]\n"
        "      Direction     right\n"
        "      Flipped       off\n"
        "      Probe {\n"
        '        Component     "Lr"\n'
        '        Path          ""\n'
        '        Signals       {"Inductor current"}\n'
        "      }\n"
        "    }\n"
        "    Component {\n"
        "      Type          Mosfet\n"
        '      Name          "SR_A"\n'
        "      Show          on\n"
        "      Position      [400, 100]\n"
        "      Direction     right\n"
        "      Flipped       off\n"
        "    }\n"
        "    Connection {\n"
        "      Type          Wire\n"
        '      SrcComponent  "Lr"\n'
        "      SrcTerminal   2\n"
        "      Points        [10, 10; 20, 10]\n"
        "      Branch {\n"
        '        DstComponent  "Load"\n'
        "        DstTerminal   1\n"
        "      }\n"
        "      Branch {\n"
        "        Points        [30, 10]\n"
        "        Branch {\n"
        '          DstComponent  "SR_A"\n'
        "          DstTerminal   1\n"
        "        }\n"
        "      }\n"
        "    }\n"
        "    Connection {\n"
        "      Type          Signal\n"
        '      SrcComponent  "Ctrl"\n'
        "      SrcTerminal   1\n"
        '      DstComponent  "SR_A"\n'
        "      DstTerminal   3\n"
        "    }\n"
        "  }\n"
        "}\n"
    )


def _component(result: dict, name: str) -> dict:
    for comp in result["schematic"]["components"]:
        if comp["name"] == name:
            return comp
    raise AssertionError(f"component {name!r} not found")


def _param(component: dict, name: str) -> dict:
    for param in component["parameters"]:
        if param["name"] == name:
            return param
    raise AssertionError(f"parameter {name!r} not found in {component['name']!r}")


class TestPlecsTreeParser(unittest.TestCase):
    def test_parses_blocks_quoted_continuations_and_diagnostics(self):
        text = (
            "Plecs {\n"
            '  Name "X"\n'
            '  Long "line1\\n"\n'
            '"line2\\n"\n'
            '"line3"\n'
            "  Inner {\n"
            '    Signals {"Resistor voltage"}\n'
            "  }\n"
            "}\n"
        )
        root, diag = extract.parse_plecs_tree(text)
        self.assertIsNotNone(root)
        self.assertTrue(root.closed)
        self.assertTrue(diag["complete"])
        self.assertEqual(diag["errors"], [])
        self.assertEqual(diag["unparsed_lines"], [])
        self.assertEqual(root.leaf_value("Long"), "line1\nline2\nline3")
        long_leaf = root.leaf("Long")
        self.assertEqual((long_leaf.line, long_leaf.end_line), (3, 5))
        inner = root.blocks("Inner")[0]
        self.assertEqual(inner.leaf_value("Signals"), '{"Resistor voltage"}')

    def test_non_plecs_root_and_empty_text(self):
        root, diag = extract.parse_plecs_tree("hello world\n")
        self.assertIsNone(root)
        self.assertIn("root_block_not_found", diag["errors"])
        root, diag = extract.parse_plecs_tree("\n\n")
        self.assertIsNone(root)
        self.assertIn("empty_text", diag["errors"])

    def test_unterminated_and_garbage_lines_are_reported_not_hidden(self):
        text = (
            "Plecs {\n"
            '  Name "ODD"\n'
            "  !!! garbage line\n"
            '  Version "4.7"\n'
            "  Schematic {\n"
            "    Component {\n"
            '      Type Resistor\n'
            '      Name "R1"\n'
        )
        root, diag = extract.parse_plecs_tree(text)
        self.assertIsNotNone(root)
        self.assertFalse(root.closed)
        self.assertTrue(any(e.startswith("unterminated_block") for e in diag["errors"]))
        self.assertEqual(len(diag["unparsed_lines"]), 1)
        self.assertEqual(diag["unparsed_lines"][0]["line"], 3)
        self.assertEqual(root.leaf_value("Name"), "ODD")


class TestArithmeticSafety(unittest.TestCase):
    def test_allowed_arithmetic(self):
        env = {"a": 2.0, "b": 3.0}
        self.assertAlmostEqual(extract.eval_simple_arithmetic("-(a+2)*b/4", env), -3.0)
        self.assertAlmostEqual(extract.eval_simple_arithmetic("a**b + 1", env), 9.0)
        self.assertAlmostEqual(extract.eval_simple_arithmetic("+b", env), 3.0)

    def test_rejects_code_like_or_unsafe_expressions(self):
        bad = [
            "__import__('os').system('echo hi')",
            "(1).__class__",
            "a.b",
            "open('x')",
            "1/0",
            "missing_name",
            "9**999",
            "[1,2]",
            "'abc'",
            "True + 1",
            "1 if a else 2",
            "",
        ]
        for expr in bad:
            with self.subTest(expr=expr):
                with self.assertRaises(ValueError):
                    extract.eval_simple_arithmetic(expr, {"a": 1})

    def test_classify_value_kinds(self):
        env = {"na3": 2.0, "Rweak": 0.012, "R_sr": 0.0022}
        self.assertEqual(extract.classify_value("inf", env)["kind"], "symbolic")
        self.assertEqual(extract.classify_value("+", env)["kind"], "text")
        self.assertEqual(extract.classify_value("GH", env)["kind"], "text")
        vec = extract.classify_value("[1 1/na3]", env)
        self.assertEqual(vec["kind"], "vector_evaluated")
        self.assertEqual(vec["resolved"], [1, 0.5])
        ron = extract.classify_value("Rweak*R_sr/(Rweak-R_sr)", env)
        self.assertEqual(ron["kind"], "arithmetic_evaluated")
        self.assertAlmostEqual(ron["resolved"], 0.0026938775510204085)
        large = extract.classify_value("x" * 400, env)
        self.assertEqual(large["kind"], "large_text_omitted")
        self.assertIsNone(large["value"])
        self.assertEqual(large["value_chars"], 400)
        unresolved = extract.classify_value("1/0", env)
        self.assertEqual(unresolved["kind"], "unresolved_expression")
        self.assertIsNone(unresolved["resolved"])
        self.assertIn("error", unresolved)


class TestSyntheticExtraction(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="pmdos_plecs_struct_")
        self.tmp = Path(self._tmp.name)
        self.model_dir = self.tmp / "model dir"
        self.model_dir.mkdir()
        self.model = self.model_dir / "Synthetic.plecs"
        self.model.write_text(_synthetic_model_text(), encoding="utf-8", newline="\n")
        self.raw_before = self.model.read_bytes()
        self.sha_before = hashlib.sha256(self.raw_before).hexdigest()
        (self.model_dir / "engine.json").write_text(
            json.dumps({"plecs": self.sha_before, "added": {"a": 1, "b": 2}, "basecheck": "exact"}),
            encoding="utf-8",
        )
        (self.model_dir / "notes.csv").write_text("a,b\n1,2\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_extract_schema_values_and_read_only(self):
        st_before = self.model.stat()
        result = extract.extract_plecs_structure(self.model, scan_siblings=True)

        # Input untouched: same bytes, hash, size and mtime.
        self.assertEqual(self.model.read_bytes(), self.raw_before)
        self.assertEqual(hashlib.sha256(self.model.read_bytes()).hexdigest(), self.sha_before)
        self.assertEqual(self.model.stat().st_size, len(self.raw_before))
        self.assertEqual(self.model.stat().st_mtime_ns, st_before.st_mtime_ns)

        self.assertEqual(set(result.keys()), TOP_LEVEL_KEYS)
        self.assertEqual(result["schema_version"], "plecs_llc16k_structure_v013")
        self.assertEqual(result["status"], "PARSED")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["warnings"], [])
        self.assertTrue(result["read_only"])
        self.assertFalse(result["executed"])
        self.assertFalse(result["simulation_executed"])
        self.assertFalse(result["model_modified"])
        self.assertEqual(result["source"]["sha256"], self.sha_before)
        self.assertEqual(result["source"]["sha256_before"], self.sha_before)
        self.assertEqual(result["source"]["sha256_after"], self.sha_before)
        self.assertTrue(result["source"]["unchanged"])

        # Format and header.
        self.assertEqual(result["format"]["detected"], "native_plecs_text")
        self.assertEqual(result["format"]["encoding"], "utf-8")
        self.assertEqual(result["format"]["line_endings"], "LF")
        header = result["header"]
        self.assertTrue(header["parsed"])
        self.assertEqual(header["fields"]["Name"], "SYN_LLC")
        self.assertEqual(header["fields"]["Version"], "4.7")
        self.assertEqual(header["fields"]["Solver"], "radau")
        self.assertEqual(header["fields"]["TimeSpan"], "0.002")
        self.assertEqual(header["fields"]["MaxStep"], "1e-6")
        self.assertIn("InitializationCommands", header["elided_fields"])
        self.assertEqual(header["elided_fields"]["InitializationCommands"]["decoded_chars"], len(
            "% synth header comment\n% second comment\nV_DC = 48;\nR_pri = 0.0151;\n"
            "L_ext = 2e-06;\nL_p = 1.0e-06;\nk_bad = 1/0;\na = 2; b = a*3;\n"
        ))
        self.assertTrue(any(m["key"] == "InitializationCommands" for m in header["adapter_value_mismatches"]))

        # InitializationCommands: eval, unresolved, multi-statement line, line mapping.
        init = result["initialization"]
        self.assertTrue(init["present"])
        self.assertEqual(init["assignment_count"], 7)
        self.assertEqual(init["numeric_literal_count"], 5)
        self.assertEqual(init["arithmetic_evaluated_count"], 1)
        self.assertEqual(init["unresolved_count"], 1)
        self.assertEqual(init["comment_count"], 2)
        self.assertEqual(init["unparsed_statements"], [])
        self.assertEqual(init["duplicate_names"], [])
        self.assertEqual(init["resolved_values"]["V_DC"], 48)
        self.assertEqual(init["resolved_values"]["b"], 6.0)
        self.assertEqual([u["name"] for u in init["unresolved"]], ["k_bad"])
        raw_lines = self.model.read_text(encoding="utf-8").splitlines()
        expected_line = next(i + 1 for i, ln in enumerate(raw_lines) if '"V_DC = 48;' in ln)
        vdc = next(p for p in init["parameters"] if p["name"] == "V_DC")
        self.assertEqual(vdc["file_line"], expected_line)
        self.assertEqual(vdc["expr"], "48")

        # Terminals and components.
        self.assertEqual(len(result["terminals"]), 1)
        self.assertEqual(result["terminals"][0]["type"], "Output")
        comps = result["schematic"]["components"]
        names = [c["name"] for c in comps]
        self.assertEqual(names, ["T1", "Lr", "Load", "Ctrl", "Scope", "Feedback", "SR_A"])
        self.assertEqual(result["model_summary"]["component_count"], 7)
        self.assertEqual(result["model_summary"]["parameter_count"], 11)

        t1 = _component(result, "T1")
        self.assertEqual(t1["position"], [100.0, 100.0])
        self.assertTrue(t1["show"])
        self.assertFalse(t1["flipped"])
        self.assertEqual(_param(t1, "n")["resolved"], [1, 0.5])
        self.assertEqual(_param(t1, "Windings")["resolved"], [1, 2])
        self.assertEqual(_param(t1, "Polarity")["kind"], "text")
        self.assertEqual(_param(t1, "Lm")["kind"], "symbolic")
        self.assertIn("Type          Transformer", t1["raw_head"])
        self.assertIn('Name          "T1"', t1["raw_head"])
        self.assertEqual(_param(t1, "n")["raw_value_line"], 'Value         "[1 1/2]"')
        expected_n_line = next(
            i + 1
            for i, ln in enumerate(self.model.read_text(encoding="utf-8").splitlines())
            if 'Value         "[1 1/2]"' in ln
        )
        self.assertEqual(_param(t1, "n")["line"], expected_n_line)
        expected_vdc_line = next(
            i + 1
            for i, ln in enumerate(self.model.read_text(encoding="utf-8").splitlines())
            if '"V_DC = 48;' in ln
        )
        self.assertEqual(vdc["file_line"], expected_vdc_line)
        tr = result["model_summary"]["transformers"][0]
        self.assertEqual(tr["name"], "T1")
        self.assertEqual(tr["n_evaluated"], [1, 0.5])

        lr = _component(result, "Lr")
        lr_l = _param(lr, "L")
        self.assertEqual(lr_l["kind"], "arithmetic_evaluated")
        self.assertAlmostEqual(lr_l["resolved"], 3e-06)
        self.assertEqual(lr_l["value"], "L_ext+L_p")
        load_r = _param(_component(result, "Load"), "R")
        self.assertAlmostEqual(load_r["resolved"], 10.0)

        # CScript summary and elided large C body.
        ctrl = _component(result, "Ctrl")
        script = ctrl["script"]
        self.assertEqual(script["num_inputs"], 2)
        self.assertEqual(script["num_outputs"], [1, 2])
        self.assertEqual(script["num_outputs_width_sum"], 3)
        self.assertEqual(script["ts_resolved"], 5e-08)
        self.assertEqual(script["parameter_names"], ["V_DC", "R_pri"])
        self.assertIn("UpdateFcn", script["large_text_fields"])
        self.assertEqual(script["large_text_fields"]["UpdateFcn"]["chars"], len(_UPDATE_BODY_DECODED))
        self.assertEqual(
            script["large_text_fields"]["UpdateFcn"]["sha256"],
            hashlib.sha256(_UPDATE_BODY_DECODED.encode("utf-8")).hexdigest(),
        )
        update = _param(ctrl, "UpdateFcn")
        self.assertEqual(update["kind"], "large_text_omitted")
        self.assertIsNone(update["value"])
        self.assertNotIn(_UPDATE_BODY_LINES[-3], json.dumps(result, ensure_ascii=False))

        # Scope blobs elided, axis kept; probe extracted.
        scope = _component(result, "Scope")["scope"]
        self.assertEqual(set(scope["encoded_state_fields"]), {"State", "SavedViews", "HeaderState", "PlotPalettes"})
        self.assertEqual(scope["encoded_state_fields"]["State"]["chars"], len("AAAA/wAAAAD9"))
        self.assertEqual(scope["axes"][0]["name"], "iLr")
        self.assertNotIn("AAAA/wAAAAD9", json.dumps(result, ensure_ascii=False))
        probe = _component(result, "Feedback")["probes"][0]
        self.assertEqual(probe["component"], "Lr")
        self.assertEqual(probe["signals"], ["Inductor current"])

        # Connections and branch flattening.
        summary = result["schematic"]["connection_summary"]
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["by_type"], {"Signal": 1, "Wire": 1})
        self.assertEqual(summary["with_branches"], 1)
        self.assertEqual(summary["directed_edges"], 3)
        self.assertEqual(summary["edges_by_type"], {"Signal": 1, "Wire": 2})
        self.assertEqual(summary["unresolved_component_refs"], [])
        self.assertEqual(summary["duplicate_component_names"], [])
        wire = result["schematic"]["connections"][0]
        self.assertEqual(wire["src"], ["Lr", 2])
        self.assertEqual(wire["dsts"], [["Load", 1], ["SR_A", 1]])
        self.assertEqual(wire["branch_nodes"], 3)
        self.assertEqual(wire["branch_depth"], 2)

        # Sibling metadata and hash cross-reference.
        sib = result["sibling_files"]
        self.assertTrue(sib["scanned"])
        self.assertEqual(sib["file_count"], 3)
        names = {f["name"] for f in sib["files"]}
        self.assertEqual(names, {"Synthetic.plecs", "engine.json", "notes.csv"})
        eng = sib["recognized_references"]["engine.json"]
        self.assertTrue(eng["matches_model_sha256"])
        self.assertEqual(eng["added_parameter_count"], 2)
        self.assertEqual(eng["basecheck"], "exact")

        # Must be JSON-serializable and under the 200 kB compactness limit.
        payload = extract.serialize_artifact(result)
        self.assertLess(len(payload.encode("utf-8")), extract.MAX_JSON_BYTES)
        json.loads(payload)

    def test_no_siblings_scan_option(self):
        result = extract.extract_plecs_structure(self.model, scan_siblings=False)
        self.assertFalse(result["sibling_files"]["scanned"])
        self.assertEqual(result["status"], "PARSED")


class TestFailureModes(unittest.TestCase):
    def test_missing_file(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_missing_") as tmp:
            missing = Path(tmp) / "does_not_exist.plecs"
            result = extract.extract_plecs_structure(missing)
            self.assertEqual(set(result.keys()), TOP_LEVEL_KEYS)
            self.assertEqual(result["status"], "MODEL_NOT_FOUND")
            self.assertIn("file_not_found", result["errors"])
            self.assertFalse(result["source"]["exists"])
            self.assertIsNone(result["source"]["sha256"])
            self.assertEqual(result["schematic"]["components"], [])
            # A directory is not a model file.
            result_dir = extract.extract_plecs_structure(Path(tmp))
            self.assertEqual(result_dir["status"], "MODEL_NOT_FOUND")
            self.assertIn("not_a_file", result_dir["errors"])

    def test_binary_non_utf8_and_non_plecs_text(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_bad_") as tmp:
            binary = Path(tmp) / "binary.plecs"
            binary.write_bytes(b"Plecs {\x00\x01\x02\x03}")
            rb = extract.extract_plecs_structure(binary)
            self.assertEqual(rb["status"], "UNSUPPORTED_FORMAT")
            self.assertIn("binary_content_detected", rb["errors"])
            self.assertEqual(rb["format"]["detected"], "binary_or_non_utf8")
            self.assertFalse(rb["header"]["parsed"])

            non_utf8 = Path(tmp) / "latin.plecs"
            non_utf8.write_bytes(b"Plecs {\xff\xfe\xfd}")
            rn = extract.extract_plecs_structure(non_utf8)
            self.assertEqual(rn["status"], "UNSUPPORTED_FORMAT")
            self.assertTrue(any(e.startswith("not_utf8_text") for e in rn["errors"]))

            other = Path(tmp) / "other.plecs"
            other.write_text("hello world\nnot a plecs model\n", encoding="utf-8")
            ro = extract.extract_plecs_structure(other)
            self.assertEqual(ro["status"], "UNSUPPORTED_FORMAT")
            self.assertIn("root_block_not_found", ro["errors"])
            self.assertEqual(ro["format"]["detected"], "unrecognized_text_format")

            empty = Path(tmp) / "empty.plecs"
            empty.write_bytes(b"")
            re_ = extract.extract_plecs_structure(empty)
            self.assertEqual(re_["status"], "UNSUPPORTED_FORMAT")
            self.assertIn("empty_text", re_["errors"])

    def test_truncated_model_is_partial_and_reports_unterminated_blocks(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_cut_") as tmp:
            cut = Path(tmp) / "cut.plecs"
            cut.write_text(
                "Plecs {\n"
                '  Name "BROKEN"\n'
                '  InitializationCommands "A = 1;\\n"\n'
                '"B = A*2;\\n"\n'
                "  Schematic {\n"
                "    Component {\n"
                "      Type Resistor\n"
                '      Name "R1"\n'
                "      Parameter {\n"
                '        Variable "R"\n'
                '        Value "A*10"\n'
                "      }\n"
                "    !!! not a statement\n",
                encoding="utf-8",
            )
            before = cut.read_bytes()
            result = extract.extract_plecs_structure(cut)
            self.assertEqual(cut.read_bytes(), before)
            self.assertEqual(result["status"], "PARTIAL")
            self.assertTrue(any(e.startswith("unterminated_block") for e in result["errors"]))
            self.assertEqual(len(result["unparsed_lines"]), 1)
            self.assertEqual(result["unparsed_lines"][0]["line"], 13)
            self.assertEqual(result["header"]["fields"]["Name"], "BROKEN")
            self.assertEqual(result["initialization"]["assignment_count"], 2)
            self.assertEqual(result["initialization"]["resolved_values"]["B"], 2.0)
            self.assertEqual(result["model_summary"]["component_count"], 1)
            self.assertEqual(_param(_component(result, "R1"), "R")["resolved"], 10.0)
            self.assertTrue(result["source"]["unchanged"])

    def test_stray_continuation_and_trailing_content(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_stray_") as tmp:
            path = Path(tmp) / "odd.plecs"
            path.write_text(
                "Plecs {\n"
                '"stray string"\n'
                '  Name "ODD"\n'
                "}\n"
                "trailing junk\n",
                encoding="utf-8",
            )
            result = extract.extract_plecs_structure(path)
            self.assertEqual(result["status"], "PARTIAL")
            self.assertEqual(result["unparsed_lines"][0]["reason"], "stray_string_continuation")
            self.assertTrue(any(w.startswith("trailing_content_after_root") for w in result["warnings"]))
            self.assertEqual(result["parse_diagnostics"]["trailing_lines"], 1)
            self.assertTrue(result["source"]["unchanged"])


class TestOutputPathSafetyAndCli(unittest.TestCase):
    def test_refuses_output_inside_model_directory(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_out_") as tmp:
            model_dir = Path(tmp) / "shared"
            model_dir.mkdir()
            model = model_dir / "M.plecs"
            model.write_text("Plecs {\n}\n", encoding="utf-8")
            for bad in (model, model_dir / "extracted.json", model_dir / "sub" / "out.json"):
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError):
                        extract.ensure_safe_output_path(bad, model)
            ok = extract.ensure_safe_output_path(Path(tmp) / "artifacts" / "out.json", model)
            self.assertEqual(ok, (Path(tmp) / "artifacts" / "out.json").resolve())

    def test_cli_success_missing_and_refusal(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_plecs_cli_") as tmp:
            tmp_path = Path(tmp)
            model_dir = tmp_path / "shared"
            model_dir.mkdir()
            model = model_dir / "M.plecs"
            model.write_text(_synthetic_model_text(), encoding="utf-8", newline="\n")
            before = model.read_bytes()

            out = tmp_path / "artifacts" / "structure.json"
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                rc = extract.main(["--model", str(model), "--out", str(out), "--no-siblings"])
            self.assertEqual(rc, 0, stderr.getvalue())
            self.assertTrue(out.is_file())
            self.assertLess(out.stat().st_size, extract.MAX_JSON_BYTES)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "PARSED")
            self.assertEqual(payload["source"]["sha256"], hashlib.sha256(before).hexdigest())
            self.assertEqual(model.read_bytes(), before)
            self.assertIn("status: PARSED", stdout.getvalue())

            # Missing model: record written, non-zero exit, no crash.
            missing_out = tmp_path / "artifacts" / "missing.json"
            missing_model = tmp_path / "absent_dir" / "nope.plecs"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_missing = extract.main(
                    ["--model", str(missing_model), "--out", str(missing_out), "--quiet"]
                )
            self.assertEqual(rc_missing, 2)
            self.assertEqual(json.loads(missing_out.read_text(encoding="utf-8"))["status"], "MODEL_NOT_FOUND")

            # Output inside the read-only model directory is refused before any write.
            refused = model_dir / "structure.json"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_refused = extract.main(["--model", str(model), "--out", str(refused), "--quiet"])
            self.assertEqual(rc_refused, 4)
            self.assertFalse(refused.exists())
            self.assertEqual(model.read_bytes(), before)


@unittest.skipUnless(REAL_MODEL.is_file(), "real sibling LLC16K.plecs not present")
class TestRealModelReadOnly(unittest.TestCase):
    def test_real_model_extraction_matches_expected_structure(self):
        before = REAL_MODEL.read_bytes()
        sha_before = hashlib.sha256(before).hexdigest()
        mtime_before = REAL_MODEL.stat().st_mtime_ns

        result = extract.extract_plecs_structure(REAL_MODEL, scan_siblings=True)

        # Read-only evidence: identical bytes/hash/size/mtime before and after.
        after = REAL_MODEL.read_bytes()
        self.assertEqual(hashlib.sha256(after).hexdigest(), sha_before)
        self.assertEqual(after, before)
        self.assertEqual(REAL_MODEL.stat().st_mtime_ns, mtime_before)
        self.assertEqual(sha_before, EXPECTED_REAL_SHA256)
        self.assertEqual(len(before), 100882)
        self.assertEqual(result["source"]["sha256"], EXPECTED_REAL_SHA256)
        self.assertEqual(result["source"]["sha256_after"], EXPECTED_REAL_SHA256)
        self.assertTrue(result["source"]["unchanged"])
        self.assertFalse(result["executed"])
        self.assertFalse(result["simulation_executed"])
        self.assertFalse(result["model_modified"])

        self.assertEqual(set(result.keys()), TOP_LEVEL_KEYS)
        self.assertEqual(result["status"], "PARSED")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["unparsed_lines"], [])
        self.assertEqual(result["format"]["detected"], "native_plecs_text")
        self.assertEqual(result["format"]["line_endings"], "CRLF")
        self.assertEqual(result["format"]["total_lines"], 3738)

        header = result["header"]
        fields = header["fields"]
        self.assertEqual(fields["Name"], "LLC16K")
        self.assertEqual(fields["Version"], "4.7")
        self.assertEqual(fields["CircuitModel"], "ContStateSpace")
        self.assertEqual(fields["StartTime"], "0.0")
        self.assertEqual(fields["TimeSpan"], "0.475")
        self.assertEqual(fields["Solver"], "radau")
        self.assertEqual(fields["MaxStep"], "2.0e-7")
        self.assertEqual(fields["InitStep"], "1")
        self.assertEqual(fields["FixedStep"], "1e-3")
        self.assertEqual(fields["RelTol"], "1e-6")
        self.assertEqual(header["missing_legacy_keys"], [])
        self.assertEqual(header["elided_fields"]["InitializationCommands"]["decoded_chars"], 4685)
        self.assertEqual(header["elided_fields"]["InitializationCommands"]["start_line"], 26)
        self.assertEqual(header["elided_fields"]["InitializationCommands"]["end_line"], 198)
        self.assertEqual(
            [m["key"] for m in header["adapter_value_mismatches"]], ["InitializationCommands"]
        )

        summary = result["model_summary"]
        self.assertEqual(summary["component_count"], 95)
        self.assertEqual(
            summary["component_type_counts"],
            {
                "Ammeter": 1,
                "CScript": 1,
                "Capacitor": 11,
                "Diode": 2,
                "From": 16,
                "Goto": 14,
                "Inductor": 4,
                "Mosfet": 8,
                "MosfetWithDiode": 2,
                "Output": 3,
                "PlecsProbe": 9,
                "Resistor": 16,
                "Scope": 4,
                "Transformer": 1,
                "Voltmeter": 1,
                "VoltageSource": 2,
            },
        )
        self.assertEqual(sum(summary["component_type_counts"].values()), 95)
        self.assertEqual(summary["parameter_count"], 201)
        self.assertEqual(summary["probe_count"], 33)
        self.assertEqual(summary["scope_count"], 4)
        self.assertEqual(summary["cscript_count"], 1)
        self.assertEqual(summary["terminal_count"], 3)
        self.assertEqual(summary["initialization_assignment_count"], 167)
        self.assertEqual(len(result["schematic"]["components"]), 95)
        self.assertEqual(len(result["schematic"]["connections"]), 70)

        conn_summary = result["schematic"]["connection_summary"]
        self.assertEqual(conn_summary["total"], 70)
        self.assertEqual(conn_summary["by_type"], {"Signal": 42, "Wire": 28})
        self.assertEqual(conn_summary["with_branches"], 9)
        self.assertEqual(conn_summary["directed_edges"], 114)
        self.assertEqual(conn_summary["edges_by_type"], {"Signal": 42, "Wire": 72})
        self.assertEqual(conn_summary["unresolved_component_refs"], [])
        self.assertEqual(conn_summary["duplicate_component_names"], [])
        self.assertEqual(
            sum(len(c["dsts"]) for c in result["schematic"]["connections"]), 114
        )

        init = result["initialization"]
        self.assertEqual(init["assignment_count"], 167)
        self.assertEqual(init["unique_names"], 167)
        self.assertEqual(init["numeric_literal_count"], 163)
        self.assertEqual(init["arithmetic_evaluated_count"], 4)
        self.assertEqual(init["unresolved_count"], 0)
        self.assertEqual(init["unparsed_statements"], [])
        self.assertEqual(init["duplicate_names"], [])
        self.assertEqual(init["comment_count"], 18)
        rv = init["resolved_values"]
        self.assertEqual(rv["V_DC"], 48)
        self.assertEqual(rv["R_o"], 1.425)
        self.assertEqual(rv["L_m"], 1.1970800954476011e-05)
        self.assertEqual(rv["C_r"], 3.3e-07)
        self.assertAlmostEqual(rv["RC_OUT"], 10e-6 / (1 / 82500 + 1 / 10000))
        self.assertAlmostEqual(rv["Bus_Tr"], 20800 * 48 * 100e-9)
        self.assertAlmostEqual(rv["Pdel"], 0.003222857142857143)
        self.assertAlmostEqual(rv["Rsn2"], 0.5)
        self.assertAlmostEqual(rv["Csn2"], 1.64e-09)

        t1 = _component(result, "T1")
        self.assertEqual(t1["type"], "Transformer")
        n_param = _param(t1, "n")
        self.assertEqual(n_param["value"], "[1 1/na3 1/nb3]")
        self.assertEqual(n_param["kind"], "vector_evaluated")
        self.assertEqual(n_param["line"], 378)
        self.assertEqual(len(n_param["resolved"]), 3)
        self.assertEqual(n_param["resolved"][0], 1)
        self.assertAlmostEqual(n_param["resolved"][1], 1 / rv["na3"])
        self.assertAlmostEqual(n_param["resolved"][2], 1 / rv["nb3"])
        self.assertEqual(_param(t1, "Lm")["kind"], "symbolic")
        self.assertEqual(_param(t1, "Polarity")["value"], "+")
        tr = summary["transformers"][0]
        self.assertEqual(tr["name"], "T1")
        self.assertEqual(tr["n_expr"], "[1 1/na3 1/nb3]")
        self.assertAlmostEqual(tr["n_evaluated"][1], 0.44499310060260033)

        qh = _component(result, "QH")
        self.assertEqual(qh["type"], "MosfetWithDiode")
        ron_qh = _param(qh, "Ron")
        self.assertEqual(ron_qh["value"], "R_pri*include_R")
        self.assertAlmostEqual(ron_qh["resolved"], 0.0151)
        self.assertEqual(ron_qh["line"], 249)
        self.assertIn('Value         "R_pri*include_R"', ron_qh["raw_value_line"])

        lr_l = _param(_component(result, "Lr"), "L")
        self.assertEqual(lr_l["value"], "L_ext+Lp3+L_stray")
        self.assertAlmostEqual(lr_l["resolved"], rv["L_ext"] + rv["Lp3"] + rv["L_stray"])
        qfast = _param(_component(result, "Qfast_A"), "Ron")
        self.assertAlmostEqual(qfast["resolved"], rv["Rweak"] * rv["R_sr"] / (rv["Rweak"] - rv["R_sr"]))
        self.assertAlmostEqual(_param(_component(result, "R_path"), "R")["resolved"], 0.015)
        self.assertAlmostEqual(_param(_component(result, "R_in"), "R")["resolved"], 0.076)
        self.assertEqual(_param(_component(result, "Co"), "C")["resolved"], 0.00066)

        script = _component(result, "Startup_SR")["script"]
        self.assertEqual(script["num_inputs"], 8)
        self.assertEqual(script["num_disc_states"], 125)
        self.assertEqual(script["ts_resolved"], 5e-09)
        self.assertEqual(script["num_outputs_width_sum"], 48)
        self.assertIn("UpdateFcn", script["large_text_fields"])
        self.assertGreater(script["large_text_fields"]["UpdateFcn"]["chars"], 5000)
        serialized = json.dumps(result, ensure_ascii=False)
        # Only the first 120 chars (preview) are kept; body markers deeper in the C code must be absent.
        self.assertNotIn("if(!LOCK && OFFTIME>5e-6)LOCK=2;", serialized)
        self.assertNotIn("/* U30 divider, dV/dt, disconnection, Q6 hysteresis. */", serialized)
        update_param = _param(_component(result, "Startup_SR"), "UpdateFcn")
        self.assertEqual(update_param["kind"], "large_text_omitted")
        self.assertIsNone(update_param["value"])
        self.assertEqual(len(update_param["value_preview"]), 120)

        scope = _component(result, "Tank")["scope"]
        self.assertEqual([a["name"] for a in scope["axes"]], ["iLr", "iLm", "Vcr"])
        self.assertEqual(scope["fourier_blocks"], 1)
        self.assertNotIn("AAAA/wAAAAD9", json.dumps(result, ensure_ascii=False))

        # Sibling hashes/cross-references if present.
        sib = result["sibling_files"]
        self.assertTrue(sib["scanned"])
        files = {f["name"]: f for f in sib["files"]}
        self.assertIn("LLC16K.plecs", files)
        self.assertEqual(files["LLC16K.plecs"]["sha256"], EXPECTED_REAL_SHA256)
        self.assertTrue(files["LLC16K.plecs"]["is_this_model"])
        if "engine.json" in sib["recognized_references"]:
            self.assertTrue(sib["recognized_references"]["engine.json"]["matches_model_sha256"])
        if "三绕组映射.json" in sib["recognized_references"]:
            self.assertTrue(sib["recognized_references"]["三绕组映射.json"]["matches_model_sha256"])

        payload = extract.serialize_artifact(result)
        self.assertLess(len(payload.encode("utf-8")), extract.MAX_JSON_BYTES)
        self.assertLess(len(payload.encode("utf-8")), 200_000)


@unittest.skipUnless(REAL_MODEL.is_file() and REAL_ARTIFACT.is_file(), "real model or artifact not present")
class TestCommittedArtifactConsistency(unittest.TestCase):
    def test_artifact_is_compact_and_consistent_with_script(self):
        raw_artifact = REAL_ARTIFACT.read_bytes()
        self.assertLess(len(raw_artifact), 200_000)
        self.assertGreater(len(raw_artifact), 10_000)
        data = json.loads(raw_artifact.decode("utf-8"))

        self.assertEqual(data["schema_version"], extract.SCHEMA_VERSION)
        self.assertEqual(data["status"], "PARSED")
        self.assertTrue(data["read_only"])
        self.assertFalse(data["executed"])
        self.assertFalse(data["simulation_executed"])
        self.assertFalse(data["model_modified"])
        current_sha = hashlib.sha256(REAL_MODEL.read_bytes()).hexdigest()
        self.assertEqual(data["source"]["sha256"], current_sha)
        self.assertEqual(data["source"]["sha256"], EXPECTED_REAL_SHA256)
        self.assertEqual(data["source"]["sha256_before"], current_sha)
        self.assertEqual(data["source"]["sha256_after"], current_sha)
        self.assertTrue(data["source"]["unchanged"])

        summary = data["model_summary"]
        comps = data["schematic"]["components"]
        conns = data["schematic"]["connections"]
        self.assertEqual(summary["component_count"], 95)
        self.assertEqual(len(comps), 95)
        self.assertEqual(sum(summary["component_type_counts"].values()), 95)
        self.assertEqual(summary["component_type_counts"], dict(sorted(
            collections.Counter(c["type"] for c in comps).items()
        )))
        self.assertEqual(summary["parameter_count"], sum(len(c["parameters"]) for c in comps))
        self.assertEqual(len(conns), 70)
        self.assertEqual(
            data["schematic"]["connection_summary"]["directed_edges"],
            sum(len(c["dsts"]) for c in conns),
        )
        for comp in comps:
            self.assertLessEqual(comp["line"], comp["end_line"])
            for param in comp["parameters"]:
                if param["kind"] == "large_text_omitted":
                    self.assertIsNone(param["value"])
                    self.assertGreater(param["value_chars"], extract.LARGE_TEXT_THRESHOLD)
        for name in ("QH", "Lr", "T1", "Startup_SR", "Scope"):
            _component(data, name)
        self.assertAlmostEqual(_component(data, "Lr")["parameters"][0]["resolved"], 3.443879520879055e-06)
        self.assertEqual(data["header"]["fields"]["Name"], "LLC16K")
        self.assertEqual(data["header"]["fields"]["Solver"], "radau")


if __name__ == "__main__":
    unittest.main()
