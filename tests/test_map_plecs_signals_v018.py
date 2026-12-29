"""Offline/read-only tests for scripts/map_plecs_signals_v018.py.

No test imports a network/process/PLECS library, opens a socket, starts or
inspects PLECS, modifies the source model or writes old artifacts.  Synthetic
.plecs fragments are inline test fixtures only and are not simulation evidence.
All temporary files are created under D:\\Temp\\19863\\opencode\\v018_plmap_tmp
when that drive exists (cleaned by TemporaryDirectory) and otherwise in the
standard temp directory.
"""

from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "map_plecs_signals_v018.py"
LIVE_DIR = ROOT / "artifacts" / "plecs_live"
RESEARCH_DIR = ROOT / "docs" / "research"
TEMP_BASE = Path(r"D:\Temp\19863\opencode\v018_plmap_tmp")
SOURCE_SHA256 = "8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7"
CSV_SHA256 = "6e2b061a9659ae978d2c00907a3ceb0b5a859b98b2dc5ab0a94cd91addcf9246"
SUMMARY_SHA256 = "d464564125f10d92df869420f61471b96de5888700e4c1441f416794cc969167"
RUN_SHA256 = "5781b253059459743684ec1f6535b5930b9f3310c3a96999ca3170a51a09abc2"
STRUCTURE_SHA256 = "19dae52500ddd0ceee3417030e7114410bb4f9acf85fe836480efa7e290e3b16"

_spec = importlib.util.spec_from_file_location("map_plecs_signals_v018_under_test", SCRIPT)
assert _spec is not None and _spec.loader is not None
mapper = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = mapper
_spec.loader.exec_module(mapper)


def _temp_dir(prefix: str = "pmdos_map_v018_"):
    if TEMP_BASE.drive and Path(TEMP_BASE.drive + "\\").exists():
        TEMP_BASE.mkdir(parents=True, exist_ok=True)
        return tempfile.TemporaryDirectory(prefix=prefix, dir=TEMP_BASE)
    return tempfile.TemporaryDirectory(prefix=prefix)


SYNTH_INIT = (
    '  InitializationCommands "% synthetic init (fixture only)\\n"\n'
    '"A = 2.0;\\n"\n'
    '"B = A*3;\\n"\n'
    '"C = B + 1 + 2*2;\\n"\n'
)


def _synthetic_model_text(*, reverse_output_components: bool = True, o1_source: str = "P1",
                          omit_o1_connection: bool = False, ctrl_widths: str = "[1 3]",
                          ctrl_outputfcn: str | None = None) -> str:
    if ctrl_outputfcn is None:
        ctrl_outputfcn = (
            'OutputSignal(0,0)=alpha;\\n"\n'
            '"OutputSignal(1,0)=beta;\\n"\n'
            '"OutputSignal(1,1)=alpha+beta;\\n"\n'
            '"OutputSignal(1,2)=2*alpha;\\n"'
        )
    if o1_source == "P1":
        o1_block = (
            '    Component {\n'
            '      Type PlecsProbe\n'
            '      Name "P1"\n'
            '      Probe {\n'
            '        Component "R1"\n'
            '        Path ""\n'
            '        Signals {"Resistor voltage"}\n'
            '      }\n'
            '      Probe {\n'
            '        Component "R1"\n'
            '        Path ""\n'
            '        Signals {"Resistor current"}\n'
            '      }\n'
            '    }\n'
        )
        o1_conn = "" if omit_o1_connection else (
            '    Connection {\n'
            '      Type Signal\n'
            '      SrcComponent "P1"\n'
            '      SrcTerminal 1\n'
            '      DstComponent "O1"\n'
            '      DstTerminal 1\n'
            '    }\n'
        )
        # When the probe component is omitted (unsupported source case), replace only the text.
    else:
        o1_block = (
            '    Component {\n'
            '      Type Resistor\n'
            '      Name "Rbad"\n'
            '    }\n'
        )
        o1_conn = (
            '    Connection {\n'
            '      Type Signal\n'
            '      SrcComponent "Rbad"\n'
            '      SrcTerminal 1\n'
            '      DstComponent "O1"\n'
            '      DstTerminal 1\n'
            '    }\n'
        )
    p1_block = "" if o1_source != "P1" else (
        '    Component {\n'
        '      Type Resistor\n'
        '      Name "R1"\n'
        '    }\n'
    )
    o2_block = (
        '    Component {\n'
        '      Type Output\n'
        '      Name "O2"\n'
        '      Parameter {\n'
        '        Variable "Index"\n'
        '        Value "2"\n'
        '        Show on\n'
        '      }\n'
        '      Parameter {\n'
        '        Variable "Width"\n'
        '        Value "-1"\n'
        '        Show off\n'
        '      }\n'
        '    }\n'
    )
    o1_block_out = (
        '    Component {\n'
        '      Type Output\n'
        '      Name "O1"\n'
        '      Parameter {\n'
        '        Variable "Index"\n'
        '        Value "1"\n'
        '        Show on\n'
        '      }\n'
        '      Parameter {\n'
        '        Variable "Width"\n'
        '        Value "-1"\n'
        '        Show off\n'
        '      }\n'
        '    }\n'
    )
    outputs = o2_block + o1_block_out if reverse_output_components else o1_block_out + o2_block
    body = (
        o1_block
        + p1_block
        + outputs
        + '    Component {\n'
        '      Type CScript\n'
        '      Name "Ctrl"\n'
        '      Parameter {\n'
        '        Variable "NumInputs"\n'
        '        Value "1"\n'
        '        Show off\n'
        '      }\n'
        '      Parameter {\n'
        '        Variable "NumOutputs"\n'
        f'        Value "{ctrl_widths}"\n'
        '        Show off\n'
        '      }\n'
        '      Parameter {\n'
        '        Variable "Ts"\n'
        '        Value "T_tick"\n'
        '        Show off\n'
        '      }\n'
        '      Parameter {\n'
        '        Variable "Parameters"\n'
        '        Value "alpha beta"\n'
        '        Show off\n'
        '      }\n'
        '      Parameter {\n'
        '        Variable "OutputFcn"\n'
        f'        Value "{ctrl_outputfcn}\n'
        '        Show off\n'
        '      }\n'
        '    }\n'
        '    Component {\n'
        '      Type Goto\n'
        '      Name "g0"\n'
        '    }\n'
        '    Component {\n'
        '      Type Goto\n'
        '      Name "g1"\n'
        '    }\n'
        + o1_conn
        + '    Connection {\n'
        '      Type Signal\n'
        '      SrcComponent "Ctrl"\n'
        '      SrcTerminal 2\n'
        '      DstComponent "g0"\n'
        '      DstTerminal 1\n'
        '    }\n'
        '    Connection {\n'
        '      Type Signal\n'
        '      SrcComponent "Ctrl"\n'
        '      SrcTerminal 3\n'
        '      DstComponent "g1"\n'
        '      DstTerminal 1\n'
        '    }\n'
        '    Connection {\n'
        '      Type Signal\n'
        '      SrcComponent "Ctrl"\n'
        '      SrcTerminal 3\n'
        '      DstComponent "O2"\n'
        '      DstTerminal 1\n'
        '    }\n'
    )
    return (
        'Plecs {\r\n'
        '  Name "MAPSYNTH"\r\n'
        '  Version "4.7"\r\n'
        '  CircuitModel "ContStateSpace"\r\n'
        '  StartTime "0.0"\r\n'
        '  TimeSpan "0.475"\r\n'
        '  Solver "radau"\r\n'
        '  MaxStep "2.0e-7"\r\n'
        + SYNTH_INIT
        + '  Terminal {\n'
        '    Type Output\n'
        '    Index "1"\n'
        '  }\n'
        '  Terminal {\n'
        '    Type Output\n'
        '    Index "2"\n'
        '  }\n'
        '  Schematic {\r\n'
        + body
        + '  }\r\n'
        '}\r\n'
    )


def _synthetic_csv_text(n_signals: int = 5, nonzero: bool = False) -> str:
    header = "time_s," + ",".join(f"signal_{i}" for i in range(1, n_signals + 1))
    rows = [header]
    for idx in range(3):
        if nonzero and idx >= 1:
            vals = ["0"] * (n_signals)  # first two stay zero; remaining are arbitrary fixture values
            if n_signals >= 5:
                vals[2:5] = ["1", "2", "3"]
        else:
            vals = ["0"] * n_signals
        rows.append(f"{idx * 2e-7:.9g}," + ",".join(vals))
    return "\n".join(rows) + "\n"


class TestOutputFcnParsing(unittest.TestCase):
    def test_loop_unrolling_matches_34_lane_layout(self):
        code = (
            "OutputSignal(7,0)=S(16);\n"
            "for(int i=0;i<11;i++) OutputSignal(7,10+i)=S(38+i);\n"
            "for(int j=0;j<13;j++)OutputSignal(7,21+j)=S(73+j);\n"
            "OutputSignal(8,0)=S(93);\n"
        )
        entries = mapper.parse_outputfcn(code)
        self.assertEqual(len(entries[7]), 25)  # 0 + 10..20 + 21..33
        self.assertEqual(entries[7][0], "S(16)")
        self.assertEqual(entries[7][10], "S(38)")
        self.assertEqual(entries[7][20], "S(48)")
        self.assertEqual(entries[7][21], "S(73)")
        self.assertEqual(entries[7][33], "S(85)")
        self.assertEqual(entries[8][0], "S(93)")

    def test_conflicting_definitions_raise(self):
        code = "OutputSignal(7,0)=S(16);\nOutputSignal(7,0)=S(17);\n"
        with self.assertRaises(mapper.MappingError):
            mapper.parse_outputfcn(code)

    def test_empty_outputfcn_raises(self):
        with self.assertRaises(mapper.MappingError):
            mapper.parse_outputfcn("   ")


class TestSyntheticMapping(unittest.TestCase):
    def test_parse_initialization_values_arithmetic(self):
        text = '% comment\nA = 2.0;\nB = A*3;\nC = B + 1 + 2*2;\n'
        vals = mapper.parse_initialization_values(text)
        self.assertEqual(vals, {"A": 2.0, "B": 6.0, "C": 11.0})

    def test_initialization_rejects_unparsed_statement(self):
        with self.assertRaises(mapper.ModelParseError):
            mapper.parse_initialization_values("this is not an assignment;")

    def test_numeric_output_index_order_and_source_resolution(self):
        parsed = mapper.parse_plecs_model_text(_synthetic_model_text())
        self.assertEqual([t["index"] for t in parsed["terminals"]], ["1", "2"])
        mapping = mapper.build_signal_mapping(parsed)
        blocks = mapping["output_blocks"]
        self.assertEqual([b["index"] for b in blocks], [1, 2])
        self.assertEqual([b["output_component"] for b in blocks], ["O1", "O2"])
        self.assertEqual([b["resolved_width"] for b in blocks], [2, 3])
        self.assertEqual([b["columns"] for b in blocks], [[1, 2], [3, 5]])
        cols = mapping["columns"]
        self.assertEqual([c["column"] for c in cols], [1, 2, 3, 4, 5])
        self.assertEqual([c["signal_name"] for c in cols[:2]], ["R1.Resistor voltage", "R1.Resistor current"])
        self.assertEqual([c["expression"] for c in cols[2:]], ["beta", "alpha+beta", "2*alpha"])
        self.assertEqual([c["source_kind"] for c in cols], ["PlecsProbe", "PlecsProbe", "CScript", "CScript", "CScript"])
        self.assertEqual([c["source_port"] for c in cols[2:]], [1, 1, 1])
        self.assertEqual([c["schematic_terminal"] for c in cols[2:]], [3, 3, 3])
        self.assertFalse(any(c["annotation_matched"] for c in cols))
        self.assertEqual(parsed["header"]["Name"], "MAPSYNTH")
        self.assertEqual(parsed["header"]["MaxStep"], "2.0e-7")

    def test_build_report_synthetic_without_structure_or_summary(self):
        with _temp_dir() as td:
            base = Path(td)
            model = base / "synth.plecs"
            csv_path = base / "synth.csv"
            model.write_text(_synthetic_model_text(), encoding="utf-8")
            csv_path.write_text(_synthetic_csv_text(n_signals=5, nonzero=False), encoding="utf-8")
            doc = mapper.build_report(model_path=model, structure_path=None, csv_path=csv_path)
            self.assertEqual(doc["status"], "MAPPED_ALL_COLUMNS_READ_ONLY_OFFLINE_MODEL_AND_CSV_ONLY")
            self.assertEqual(doc["summary"]["total_columns"], 5)
            self.assertEqual(doc["summary"]["unknown_columns"], 0)
            self.assertEqual(doc["summary"]["confidence_counts"], {mapper.CONF_ZERO: 5})
            self.assertEqual(doc["model_interface"]["output_width_sum"], 5)
            self.assertTrue(doc["model_interface"]["width_sum_matches_csv"])
            self.assertFalse(doc["startup_first_tick_derivation_v018"]["available"])
            self.assertNotIn("structure_json", doc["sources"])
            self.assertNotIn("summary_v017", doc["sources"])
            md = mapper.render_artifact_markdown(doc)
            research = mapper.render_research_markdown(doc)
            self.assertIn("signal_5", md)
            table_rows = [ln for ln in md.splitlines() if re.match(r"^\| \d+ \| signal_\d+ \|", ln)]
            self.assertEqual(len(table_rows), 5)
            self.assertEqual(doc["model_header"]["Name"], "MAPSYNTH")
            self.assertIn("5", research)
            self.assertIn("R1.Resistor voltage", research)

    def test_csv_nonzero_patterns_are_classified(self):
        csv_info = mapper.analyze_waveform_csv_text(_synthetic_csv_text(n_signals=5, nonzero=True))
        self.assertEqual(csv_info["rows"], 3)
        self.assertEqual(csv_info["signal_columns"], 5)
        self.assertEqual(csv_info["patterns"]["constant_zero"], [1, 2])
        self.assertEqual(
            [x["column"] for x in csv_info["patterns"]["single_step_at_index_1"]], [3, 4, 5]
        )
        self.assertEqual([x["start"] for x in csv_info["patterns"]["single_step_at_index_1"]], [0.0, 0.0, 0.0])
        self.assertEqual([x["second"] for x in csv_info["patterns"]["single_step_at_index_1"]], [1.0, 2.0, 3.0])

    def test_csv_constant_nonzero_classified(self):
        text = "time_s,signal_1,signal_2\n0,999,0\n2e-7,999,0\n"
        csv_info = mapper.analyze_waveform_csv_text(text)
        self.assertEqual(csv_info["patterns"]["constant_nonzero"], [{"column": 1, "value": 999.0}])
        self.assertEqual(csv_info["patterns"]["constant_zero"], [2])


class TestFailureHandling(unittest.TestCase):
    def _parse_ok(self):
        return mapper.parse_plecs_model_text(_synthetic_model_text())

    def test_unbalanced_braces_raise(self):
        with self.assertRaises(mapper.ModelParseError):
            mapper.parse_plecs_model_text('Plecs {\n  Name "X"\n  Schematic {\n')

    def test_unterminated_string_raises(self):
        with self.assertRaises(mapper.ModelParseError):
            mapper.parse_plecs_model_text('Plecs {\n  Name "unterminated\n}\n')

    def test_missing_output_connection_raises(self):
        parsed = mapper.parse_plecs_model_text(_synthetic_model_text(omit_o1_connection=True))
        with self.assertRaises(mapper.MappingError):
            mapper.build_signal_mapping(parsed)

    def test_unsupported_output_source_type_raises(self):
        parsed = mapper.parse_plecs_model_text(_synthetic_model_text(o1_source="Resistor"))
        with self.assertRaises(mapper.MappingError):
            mapper.build_signal_mapping(parsed)

    def test_cscript_width_mismatch_raises(self):
        parsed = mapper.parse_plecs_model_text(_synthetic_model_text(ctrl_widths="[1 4]"))
        with self.assertRaises(mapper.MappingError):
            mapper.build_signal_mapping(parsed)

    def test_cscript_terminal_count_ambiguity_raises(self):
        parsed = self._parse_ok()
        parsed["connections"] = [
            c for c in parsed["connections"] if not (c.get("src_component") == "Ctrl" and c.get("src_terminal") == 2)
        ]
        with self.assertRaises(mapper.MappingError):
            mapper.build_signal_mapping(parsed)

    def test_probe_unknown_component_raises(self):
        parsed = self._parse_ok()
        for comp in parsed["components"]:
            if comp["name"] == "P1":
                comp["probes"][0]["component"] = "MISSING_COMPONENT"
        with self.assertRaises(mapper.MappingError):
            mapper.build_signal_mapping(parsed)

    def test_output_terminal_component_mismatch_raises(self):
        parsed = self._parse_ok()
        parsed["terminals"][1]["index"] = "9"
        with self.assertRaises(mapper.MappingError):
            mapper.build_signal_mapping(parsed)

    def test_missing_model_file_raises(self):
        with _temp_dir() as td:
            with self.assertRaises(mapper.PlecsMappingError):
                mapper.build_report(model_path=Path(td) / "no_such.plecs")

    def test_csv_header_mismatch_raises(self):
        parsed = mapper.parse_plecs_model_text(_synthetic_model_text())
        mapping = mapper.build_signal_mapping(parsed)
        with self.assertRaises(mapper.MappingError):
            mapper.corroborate_and_annotate(
                mapping,
                mapper.analyze_waveform_csv_text("time_s,temp\n0,0\n"),
                None,
                {"available": False},
            )

    def test_csv_column_count_mismatch_raises(self):
        with _temp_dir() as td:
            base = Path(td)
            model = base / "synth.plecs"
            csv_path = base / "bad.csv"
            model.write_text(_synthetic_model_text(), encoding="utf-8")
            csv_path.write_text(_synthetic_csv_text(n_signals=4), encoding="utf-8")
            with self.assertRaises(mapper.MappingError):
                mapper.build_report(model_path=model, csv_path=csv_path)

    def test_csv_bad_header_raises(self):
        with self.assertRaises(mapper.MappingError):
            mapper.analyze_waveform_csv_text("t,signal_1\n0,1\n")
        with self.assertRaises(mapper.MappingError):
            mapper.analyze_waveform_csv_text("time_s,signal_1,signal_3\n0,1,2\n")

    def test_csv_ragged_row_raises(self):
        with self.assertRaises(mapper.MappingError):
            mapper.analyze_waveform_csv_text("time_s,signal_1,signal_2\n0,1,2\n2e-7,1\n")

    def test_summary_hash_mismatch_raises(self):
        with _temp_dir() as td:
            model = Path(td) / "synth.plecs"
            csv_path = Path(td) / "synth.csv"
            model.write_text(_synthetic_model_text(), encoding="utf-8")
            csv_path.write_text(_synthetic_csv_text(n_signals=5), encoding="utf-8")
            csv_info = mapper.analyze_waveform_csv(csv_path)
            summary = {
                "source_model": {"sha256": "0" * 64},
                "waveform_csv": {"sha256": "0" * 64},
                "output": {"signal_count": 5, "output_points": 3},
                "statistics": {"per_signal": [
                    {"start": 0.0, "end": 0.0, "min": 0.0, "max": 0.0} for _ in range(5)
                ]},
            }
            with self.assertRaises(mapper.MappingError):
                mapper.crosscheck_summary(summary, csv_info, model_sha256="1" * 64, csv_sha256="2" * 64)

    def test_cli_missing_model_returns_2_without_writing(self):
        with _temp_dir() as td:
            base = Path(td)
            out = base / "out.json"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = mapper.main([
                    "--model", str(base / "missing.plecs"),
                    "--structure", str(base / "no_structure.json"),
                    "--csv", str(base / "no.csv"),
                    "--summary-v017", str(base / "no_summary.json"),
                    "--run-v017", str(base / "no_run.json"),
                    "--out-json", str(out),
                    "--out-md", str(base / "out.md"),
                    "--out-research-md", str(base / "out_r.md"),
                    "--quiet",
                ])
            self.assertEqual(rc, 2)
            self.assertFalse(out.exists())
            self.assertIn("ERROR", err.getvalue())

    def test_cli_synthetic_writes_three_outputs(self):
        with _temp_dir() as td:
            base = Path(td)
            model = base / "synth.plecs"
            csv_path = base / "synth.csv"
            model.write_text(_synthetic_model_text(), encoding="utf-8")
            csv_path.write_text(_synthetic_csv_text(n_signals=5), encoding="utf-8")
            out_json = base / "out.json"
            out_md = base / "out.md"
            out_research = base / "out_research.md"
            rc = mapper.main([
                "--model", str(model),
                "--structure", str(base / "no_structure.json"),
                "--csv", str(csv_path),
                "--summary-v017", str(base / "no_summary.json"),
                "--run-v017", str(base / "no_run.json"),
                "--out-json", str(out_json),
                "--out-md", str(out_md),
                "--out-research-md", str(out_research),
                "--quiet",
            ])
            self.assertEqual(rc, 0)
            for p in (out_json, out_md, out_research):
                self.assertTrue(p.is_file(), msg=str(p))
                self.assertGreater(p.stat().st_size, 0)
            doc = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(doc["schema_version"], "plecs_signal_mapping_v018")
            self.assertEqual(len(doc["columns"]), 5)
            self.assertFalse(doc["not_executed"]["rpc_called"])
            self.assertEqual(doc["hardware_release"], "NOT_RELEASED")


STARTUP_BINDINGS = {
    0: "T_tick", 1: "V_DC", 2: "V_set", 4: "f_max", 15: "C_v_init", 31: "Ctl",
    40: "SS_cap", 41: "Rt_min", 42: "Rt_opt", 43: "Ctr", 44: "Opt_T", 45: "Reg_R", 46: "Reg_C",
    47: "RC_led", 49: "OC_model", 50: "F_scale", 54: "Bus_Tr", 55: "Bus_Td",
    56: "Vinitial", 58: "Bypass", 66: "Watch_steady", 67: "Watch_step", 74: "Reg_BIAS",
    78: "r26", 83: "tss", 85: "Rmx", 86: "SSslow", 87: "BMhi", 88: "BMlo", 89: "Pdel",
    99: "Shunt_R", 100: "Ref42", 101: "Shunt_Z", 111: "load_gt", 112: "vset_nom",
    113: "R_o", 115: "labHot",
}
STARTUP_INIT = {
    "T_tick": 5e-9, "V_DC": 48.0, "V_set": 12.109, "f_max": 155000.0, "C_v_init": 0.0,
    "Ctl": 0.0, "SS_cap": 4.7e-7, "Rt_min": 1800.0, "Rt_opt": 1100.0, "Ctr": 1.3, "Opt_T": 6e-6,
    "Reg_R": 3300.0, "Reg_C": 3.3e-7, "RC_led": 820.0, "OC_model": 1.0, "F_scale": 1.0,
    "Bus_Tr": 0.09984, "Bus_Td": 0.008522857142857143, "Vinitial": 0.0, "Bypass": 4700.0,
    "Watch_steady": 0.474, "Watch_step": 0.471, "Reg_BIAS": 1.12, "r26": 11300.0,
    "tss": 5e-6, "Rmx": 323.0, "SSslow": 2200.0, "BMhi": 350000.0, "BMlo": 330000.0,
    "Pdel": 0.003222857142857143, "Shunt_R": 3900.0, "Ref42": 2.5, "Shunt_Z": 0.5,
    "load_gt": 1.779359430604982e-05, "vset_nom": 2.495, "R_o": 1.425, "labHot": 0.0,
    "V_Arm": 0.18,
}


class TestStartupDerivationGuards(unittest.TestCase):
    def _names(self):
        names = [f"unused_{i}" for i in range(130)]
        for idx, name in STARTUP_BINDINGS.items():
            names[idx] = name
        return names

    def test_short_or_misbound_parameter_list_is_rejected(self):
        res = mapper.derive_llc16k_startup_expectations(STARTUP_INIT, ["T_tick", "V_DC"])
        self.assertFalse(res["available"])
        names = self._names()
        names[4] = "f_min"
        res = mapper.derive_llc16k_startup_expectations(STARTUP_INIT, names)
        self.assertFalse(res["available"])
        self.assertIn("binding_mismatches", res)

    def test_guards_reject_nonzero_ctl_and_lab_hot(self):
        names = self._names()
        res = mapper.derive_llc16k_startup_expectations(STARTUP_INIT, names)
        self.assertTrue(res["available"])
        self.assertEqual(res["expectations_by_logic_index"]["4"]["post"], 2.0736386837142513)
        for key, val in (("Ctl", 1.0), ("labHot", 1.0), ("V_DC", 53.0)):
            init = dict(STARTUP_INIT)
            init[key] = val
            res = mapper.derive_llc16k_startup_expectations(init, names)
            self.assertFalse(res["available"], msg=key)

    def test_watch_guards_reject_too_large_dt(self):
        names = self._names()
        init = dict(STARTUP_INIT)
        init["T_tick"] = 0.5  # exceeds Pdel/Bus_Td/Watch windows
        res = mapper.derive_llc16k_startup_expectations(init, names)
        self.assertFalse(res["available"])


class TestScriptStaticSafety(unittest.TestCase):
    def test_no_network_process_registry_or_plecs_imports(self):
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        allowed = {
            "__future__", "argparse", "ast", "csv", "hashlib", "io", "json", "math", "os", "re", "sys",
            "tempfile", "datetime", "pathlib", "typing",
        }
        self.assertTrue(imported <= allowed, msg=f"unexpected imports: {sorted(imported - allowed)}")
        forbidden = {"socket", "xmlrpc", "http", "urllib", "requests", "subprocess", "winreg", "ctypes", "multiprocessing"}
        self.assertFalse(imported & forbidden)
        source = SCRIPT.read_text(encoding="utf-8")
        for token in ("subprocess.", "os.system(", "os.startfile(", "winreg.", "xmlrpc.client"):
            self.assertNotIn(token, source)

    def test_script_has_no_planarmag_adapter_import(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("from planarmag", source)
        self.assertNotIn("import planarmag", source)


class TestRealV018ArtifactsReadOnly(unittest.TestCase):
    """Read-only checks of the real model and the V0.1.7/V0.1.8 artifacts."""

    @classmethod
    def setUpClass(cls):
        cls.model_path = mapper.default_model_path()
        cls.csv_path = LIVE_DIR / "llc16k_waveforms_local_v017.csv"
        cls.summary_path = LIVE_DIR / "llc_sim_local_summary_v017.json"
        cls.run_path = LIVE_DIR / "llc_sim_run_local_v017.json"
        cls.struct_path = ROOT / "artifacts" / "plecs_llc16k_structure.json"
        if not (cls.model_path.is_file() and cls.csv_path.is_file() and cls.summary_path.is_file()
                and cls.run_path.is_file() and cls.struct_path.is_file()):
            raise unittest.SkipTest("real model or recorded V0.1.7/V0.1.3 artifacts not present on this host")
        cls.model_sha_before = mapper._sha256_file(cls.model_path)
        cls.doc = mapper.build_report(
            model_path=cls.model_path,
            structure_path=cls.struct_path,
            csv_path=cls.csv_path,
            summary_path=cls.summary_path,
            run_path=cls.run_path,
        )

    def test_model_and_inputs_unchanged_hashes(self):
        self.assertEqual(self.model_sha_before, SOURCE_SHA256)
        self.assertEqual(mapper._sha256_file(self.model_path), SOURCE_SHA256)
        self.assertEqual(mapper._sha256_file(self.csv_path), CSV_SHA256)
        self.assertEqual(mapper._sha256_file(self.summary_path), SUMMARY_SHA256)
        self.assertEqual(mapper._sha256_file(self.run_path), RUN_SHA256)
        self.assertEqual(mapper._sha256_file(self.struct_path), STRUCTURE_SHA256)

    def test_summary_counts_and_status(self):
        doc = self.doc
        self.assertEqual(doc["schema_version"], "plecs_signal_mapping_v018")
        self.assertEqual(doc["status"], "MAPPED_ALL_COLUMNS_READ_ONLY_OFFLINE")
        self.assertEqual(doc["hardware_release"], "NOT_RELEASED")
        s = doc["summary"]
        self.assertEqual(s["total_columns"], 53)
        self.assertEqual(s["mapped_columns"], 53)
        self.assertEqual(s["unknown_columns"], 0)
        self.assertEqual(s["value_corroborated_columns_count"], 7)
        self.assertEqual(s["structural_only_zero_columns_count"], 46)
        self.assertEqual(s["value_corroborated_column_numbers"], [17, 19, 34, 38, 40, 43, 45])
        self.assertEqual(s["confidence_counts"], {mapper.CONF_VALUE: 7, mapper.CONF_ZERO: 46})
        self.assertFalse(doc["not_executed"]["rpc_called"])
        self.assertFalse(doc["not_executed"]["plecs_started_or_modified"])
        self.assertFalse(doc["not_executed"]["model_modified"])

    def test_output_interface_and_53_columns(self):
        doc = self.doc
        blocks = doc["model_interface"]["output_components_in_index_order"]
        self.assertEqual([(b["index"], b["output_component"], b["source_component"], b["resolved_width"], b["columns"]) for b in blocks],
                         [(1, "Out", "Measurements", 12, [1, 12]),
                          (2, "Logic", "Startup_SR", 34, [13, 46]),
                          (3, "Thermal", "ThermalInputs", 7, [47, 53])])
        self.assertEqual(doc["model_interface"]["output_width_sum"], 53)
        self.assertEqual(doc["model_interface"]["csv_signal_columns_v017"], 53)
        self.assertTrue(doc["model_interface"]["width_sum_matches_csv"])
        self.assertEqual(blocks[1]["resolved_port"], 7)
        self.assertEqual(blocks[1]["schematic_source_terminals_sorted"], list(range(2, 17)))
        self.assertEqual(len(doc["model_interface"]["cscript_output_terminal_map"]), 15)
        tmap = {e["terminal"]: e for e in doc["model_interface"]["cscript_output_terminal_map"]}
        self.assertEqual(tmap[9]["port_index"], 7)
        self.assertEqual(tmap[9]["width"], 34)
        self.assertEqual(tmap[9]["feeds_model_output_component"], "Logic")
        self.assertEqual(tmap[2]["lane_expressions"], ["S(16)"])
        self.assertEqual(tmap[16]["lane_expressions"], ["S(96)"])
        self.assertEqual([len(doc["columns"]), len(doc["mapped_signal_names"])], [53, 53])
        self.assertEqual([c["column"] for c in doc["columns"]], list(range(1, 54)))
        self.assertEqual([c["csv_header"] for c in doc["columns"]], [f"signal_{i}" for i in range(1, 54)])

    def test_named_columns_and_confidence(self):
        cols = {c["column"]: c for c in self.doc["columns"]}
        self.assertEqual(cols[1]["signal_name"], "Lr.Inductor current")
        self.assertEqual(cols[1]["source_component"], "Measurements")
        self.assertEqual(cols[2]["signal_name"], "Lm.Inductor current")
        self.assertEqual(cols[12]["signal_name"], "Step_R.Resistor current")
        self.assertEqual(cols[13]["expression"], "S(16)")
        self.assertEqual(cols[13]["label"], "gh_high_side_gate_drive_state")
        self.assertEqual(cols[16]["expression"], "S(28)")
        self.assertEqual(cols[17]["expression"], "F/1e5")
        self.assertEqual(cols[17]["confidence"], mapper.CONF_VALUE)
        self.assertEqual(cols[19]["expression"], "REF")
        self.assertEqual(cols[19]["confidence"], mapper.CONF_VALUE)
        self.assertEqual(cols[22]["expression"], "SKIP")
        self.assertEqual(cols[23]["expression"], "S(38)")
        self.assertEqual(cols[33]["expression"], "S(48)")
        self.assertEqual(cols[34]["expression"], "S(73)")
        self.assertEqual(cols[34]["confidence"], mapper.CONF_VALUE)
        self.assertEqual(cols[38]["expression"], "S(77)")
        self.assertEqual(cols[40]["expression"], "S(79)")
        self.assertEqual(cols[43]["expression"], "S(82)")
        self.assertEqual(cols[45]["expression"], "S(84)")
        self.assertEqual(cols[46]["expression"], "S(85)")
        self.assertEqual(cols[47]["signal_name"], "R_in.Resistor current")
        self.assertEqual(cols[52]["signal_name"], "Load.Resistor voltage")
        self.assertEqual(cols[53]["signal_name"], "Load.Resistor current")
        for c in self.doc["columns"]:
            if c["column"] in (17, 19, 34, 38, 40, 43, 45):
                self.assertEqual(c["confidence"], mapper.CONF_VALUE)
            else:
                self.assertEqual(c["confidence"], mapper.CONF_ZERO)
                self.assertEqual(c["observed_v017"]["pattern"], "constant_zero")
            if c["source_kind"] == "CScript":
                self.assertTrue(c["annotation_matched"], msg=c["column"])
                self.assertTrue(c["c_evidence"])
            else:
                self.assertFalse(c["annotation_matched"])
            self.assertTrue(c["evidence"])
            self.assertIn("source_lines", c)

    def test_value_corroboration_exact(self):
        corr = {r["column"]: r for r in self.doc["value_corroboration"]}
        self.assertEqual(list(corr), [17, 19, 34, 38, 40, 43, 45])
        self.assertTrue(all(r["matched"] and r["match_csv_9g"] and r["match_summary_full_precision"] for r in corr.values()))
        self.assertEqual(corr[17]["expected_start"], 1.55)
        self.assertEqual(corr[17]["expected_post"], 2.0736386837142513)
        self.assertEqual(corr[17]["observed_summary_end"], 2.0736386837142513)
        self.assertEqual(corr[19]["expected_post"], 12.109182537414966)
        self.assertEqual(corr[19]["observed_summary_end"], 12.109182537414966)
        self.assertEqual((corr[34]["expected_start"], corr[34]["expected_post"]), (999.0, 999.0))
        self.assertEqual((corr[38]["expected_start"], corr[38]["expected_post"]), (999.0, 999.0))
        self.assertEqual((corr[40]["expected_start"], corr[40]["expected_post"]), (0.0, 323.0))
        self.assertEqual((corr[43]["expected_start"], corr[43]["expected_post"]), (999.0, 0.0))
        self.assertEqual((corr[45]["expected_start"], corr[45]["expected_post"]), (0.0, 1.0))
        startup = self.doc["startup_first_tick_derivation_v018"]
        self.assertTrue(startup["available"])
        self.assertEqual(startup["intermediate"]["F_post_hz"], 207363.86837142514)
        self.assertEqual(startup["expectations_by_logic_index"]["4"]["post"], 2.0736386837142513)
        self.assertIsInstance(corr[17]["derivation"], str)
        self.assertIn("2.0736386837142513", corr[17]["derivation"])

    def test_v017_waveform_patterns_and_integrity_crosschecks(self):
        wa = self.doc["waveform_v017_analysis"]
        self.assertEqual((wa["rows"], wa["columns"], wa["signal_columns"]), (1001, 54, 53))
        self.assertEqual(wa["pattern_counts"], {"constant_zero": 46, "constant_nonzero": 2, "single_step_at_index_1": 5, "varying": 0})
        self.assertEqual(wa["patterns"]["constant_nonzero"], [{"column": 34, "value": 999.0}, {"column": 38, "value": 999.0}])
        steps = {x["column"]: (x["start"], x["second"], x["last"]) for x in wa["patterns"]["single_step_at_index_1"]}
        self.assertEqual(steps, {
            17: (1.55, 2.07363868, 2.07363868),
            19: (0.0, 12.1091825, 12.1091825),
            40: (0.0, 323.0, 323.0),
            43: (999.0, 0.0, 0.0),
            45: (0.0, 1.0, 1.0),
        })
        sources = self.doc["sources"]
        self.assertTrue(sources["model"]["matches_v017_recorded_source_sha256"])
        self.assertTrue(sources["waveform_csv_v017"]["matches_v017_recorded_sha256"])
        self.assertTrue(sources["summary_v017"]["ok"])
        self.assertTrue(sources["run_v017"]["ok"])
        self.assertEqual(sources["summary_v017"]["per_signal_start_end_min_max_checked"], 212)
        self.assertEqual(sources["run_v017"]["run_id"], "20261229T021928Z_3032a0")
        self.assertEqual(sources["structure_json"]["ok"], True)
        self.assertEqual(sources["structure_json"]["component_count"], 95)
        self.assertEqual(sources["structure_json"]["connection_count"], 70)
        self.assertEqual(sources["structure_json"]["probe_entries_checked"], 33)
        self.assertTrue(all(v["ok"] for v in sources["structure_json"]["cscript_large_text_fields"].values()))
        self.assertEqual(sources["structure_json"]["initialization_values_checked"], 167)

    def test_recorded_v018_artifacts_exist_compact_and_consistent(self):
        json_path = LIVE_DIR / "signal_mapping_v018.json"
        md_path = LIVE_DIR / "signal_mapping_v018.md"
        research_path = RESEARCH_DIR / "plecs_signal_mapping_v018.md"
        for p in (json_path, md_path, research_path):
            self.assertTrue(p.is_file(), msg=str(p))
            self.assertGreater(p.stat().st_size, 0)
        self.assertLess(json_path.stat().st_size, 150_000)
        disk = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(disk["schema_version"], "plecs_signal_mapping_v018")
        self.assertEqual(disk["summary"]["mapped_columns"], 53)
        self.assertEqual(disk["summary"]["unknown_columns"], 0)
        self.assertEqual(disk["summary"]["confidence_counts"], {mapper.CONF_VALUE: 7, mapper.CONF_ZERO: 46})
        self.assertEqual([c["signal_name"] for c in disk["columns"]], [c["signal_name"] for c in self.doc["columns"]])
        self.assertEqual([c["expression"] for c in disk["columns"]], [c["expression"] for c in self.doc["columns"]])
        self.assertEqual([c["confidence"] for c in disk["columns"]], [c["confidence"] for c in self.doc["columns"]])
        self.assertEqual(disk["value_corroboration"], self.doc["value_corroboration"])
        md_text = md_path.read_text(encoding="utf-8")
        research_text = research_path.read_text(encoding="utf-8")
        self.assertIn("signal_53", md_text)
        self.assertIn("2.0736386837142513", md_text)
        self.assertIn("2.0736386837142513", research_text)
        self.assertIn("12.109182537414966", research_text)
        mapping_section = md_text.split("## 53-column mapping table", 1)[1].split("\n## ", 1)[0]
        table_rows = [ln for ln in mapping_section.splitlines() if re.match(r"^\| \d+ \| signal_\d+ \|", ln)]
        self.assertEqual(len(table_rows), 53)
        self.assertIn("NOT_RELEASED", research_text)
        self.assertIn("未调用 RPC", research_text)
        # Ensure the written artifact does not claim execution.
        self.assertFalse(disk["not_executed"]["rpc_called"])
        self.assertFalse(disk["not_executed"]["model_modified"])

    def test_v017_and_old_artifacts_unchanged_hashes(self):
        expected = {
            "llc_sim_run_local_v017.json": RUN_SHA256,
            "llc_sim_local_summary_v017.json": SUMMARY_SHA256,
            "llc16k_waveforms_local_v017.csv": CSV_SHA256,
            "llc_sim_run_v015.json": "bada58e50fac90968303f1912597a28d8b03e620347bdb6f53a21e45499d3eb3",
            "llc_sim_run_partial_v015.json": "4cfba38b2836cc15bf1aff72dd121a9055b296e0dbcead25bc849061c78ea9a7",
            "llc_sim_plan_v015.json": "e0c7ba7b314a3083a952054570d4f9869eb48368173deb72ce4f074c4347cc89",
            "llc_sim_run_long_v016.json": "de2b661d6b07383eb3895e1ae2f9d42bc9bf9241811a59ccf40b8be18d0de800",
        }
        for name, sha in expected.items():
            path = LIVE_DIR / name
            if not path.is_file():
                self.skipTest(f"artifact not present: {name}")
            raw = path.read_bytes()
            lf = raw.replace(b"\r\n", b"\n")
            variants = {__import__("hashlib").sha256(b).hexdigest() for b in (raw, lf, lf.replace(b"\n", b"\r\n"))}
            self.assertIn(sha, variants, msg=name)


if __name__ == "__main__":
    unittest.main()
