"""Offline tests for the V0.1.8 PLECS runtime strategy estimator (planning only).

No test opens a socket, starts/inspects PLECS processes, touches PLECS
configuration or calls a real XML-RPC server.  All assertions are read-only
artifact/schema/arithmetic checks or pure in-memory validator tests.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import importlib.util
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "plecs_runtime_strategy_v018.py"
JSON_PATH = ROOT / "artifacts" / "plecs_live" / "runtime_strategy_v018.json"
MD_PATH = ROOT / "artifacts" / "plecs_live" / "runtime_strategy_v018.md"
DOC_PATH = ROOT / "docs" / "research" / "plecs_strategy_v018.md"
TEMP_PARENT = Path(tempfile.gettempdir()) / "pmdos_v018_plstrat_tmp"
SOURCE_MODEL = Path(
    r"C:\Users\19863\Desktop\AHB\100W半桥同步整流LLC\V1.6_样机验证\R1.6K_四层同板评审\04_PLECS\LLC16K.plecs"
)
SOURCE_SHA256 = "8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7"
FORBIDDEN_IMPORTS = {
    "socket", "xmlrpc", "http", "urllib", "requests", "subprocess", "ctypes",
    "winreg", "multiprocessing", "asyncio", "ftplib", "telnetlib", "smtplib",
}

_spec = importlib.util.spec_from_file_location("plecs_runtime_strategy_v018_under_test", SCRIPT)
assert _spec is not None and _spec.loader is not None
strategy = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = strategy
_spec.loader.exec_module(strategy)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _load() -> dict:
    with JSON_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _norm_generated(obj: dict) -> dict:
    out = copy.deepcopy(obj)
    out.pop("generated_at", None)
    return out


def _walk_values(obj):
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _walk_values(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_values(v)
    else:
        yield obj


class PlecsRuntimeStrategyV018Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.artifact = _load()
        cls.exps = {e["id"]: e for e in cls.artifact["experiments"]}
        cls.windows = {w["id"]: w for w in cls.artifact["deterministic_scaling"]["windows"]}

    # -- static/offline script checks -------------------------------------

    def test_script_has_no_network_process_or_registry_imports(self) -> None:
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertEqual(imported & FORBIDDEN_IMPORTS, set(), msg=f"forbidden imports: {imported & FORBIDDEN_IMPORTS}")
        self.assertTrue(imported <= {"argparse", "hashlib", "json", "math", "sys", "datetime", "pathlib", "typing", "__future__"}, msg=str(imported))
        source = SCRIPT.read_text(encoding="utf-8")
        for token in ("socket.", "xmlrpc.client", "subprocess.", "winreg.", "os.system", "Popen("):
            self.assertNotIn(token, source)

    def test_artifact_files_exist_and_json_under_size_limit(self) -> None:
        self.assertTrue(JSON_PATH.is_file())
        self.assertTrue(MD_PATH.is_file())
        self.assertTrue(DOC_PATH.is_file())
        size = JSON_PATH.stat().st_size
        self.assertLess(size, 150_000, msg=f"runtime_strategy_v018.json is {size} bytes")
        self.assertGreater(size, 20_000)
        self.assertFalse(JSON_PATH.with_suffix(JSON_PATH.suffix + ".tmp").exists())
        self.assertFalse(MD_PATH.with_suffix(MD_PATH.suffix + ".tmp").exists())
        self.assertFalse(DOC_PATH.with_suffix(DOC_PATH.suffix + ".tmp").exists())

    def test_artifact_top_level_status_flags(self) -> None:
        a = self.artifact
        self.assertEqual(a["schema_version"], "plecs_runtime_strategy_v018")
        self.assertEqual(a["artifact_version"], "v018")
        self.assertEqual(a["status"], "UNVERIFIED_PLANNING_ONLY")
        self.assertIs(a["planning_only"], True)
        self.assertIs(a["live_simulation_executed"], False)
        self.assertIs(a["rpc_called"], False)
        self.assertIs(a["plecs_interacted"], False)
        self.assertIs(a["model_modified"], False)
        self.assertIs(a["source_model_read_only"], True)
        self.assertEqual(a["physical_verification"], "UNVERIFIED")
        self.assertEqual(a["hardware_release"], "NOT_RELEASED")
        self.assertTrue(any("planning only" in s.lower() for s in a["non_claims"]))
        self.assertTrue(any("NOT_RELEASED" in s for s in a["non_claims"]))
        self.assertTrue(any("pre-drive" in s.lower() for s in a["non_claims"]))
        exact_statuses = {v for v in _walk_values(a) if isinstance(v, str) and v in {"VERIFIED", "VERIFIED_LIVE", "RELEASED"}}
        self.assertEqual(exact_statuses, set())

    def test_no_host_user_paths_in_artifacts(self) -> None:
        for path in (JSON_PATH, MD_PATH, DOC_PATH):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("C:\\Users\\19863", text, msg=str(path))
            self.assertNotIn("C:/Users/19863", text, msg=str(path))
            self.assertNotIn("/Users/19863", text, msg=str(path))

    # -- evidence & provenance --------------------------------------------

    def test_evidence_inputs_match_disk_and_source_hash(self) -> None:
        recs = self.artifact["evidence_inputs"]
        self.assertGreaterEqual(len(recs), 8)
        for rec in recs:
            path = ROOT / rec["path"]
            self.assertTrue(path.is_file(), msg=rec["path"])
            self.assertEqual(path.stat().st_size, rec["size_bytes"], msg=rec["path"])
            self.assertEqual(_sha256(path), rec["sha256"], msg=rec["path"])
        by_path = {r["path"]: r for r in recs}
        self.assertEqual(by_path["scripts/run_plecs_llc_sim.py"]["sha256"], "ddd25b398a2b8efe01b4f71335279c53217aabf829434bcef1923e28fded4e6f")
        self.assertEqual(by_path["artifacts/plecs_live/llc_sim_run_local_v017.json"]["sha256"], "5781b253059459743684ec1f6535b5930b9f3310c3a96999ca3170a51a09abc2")
        self.assertEqual(by_path["artifacts/plecs_live/llc_sim_local_summary_v017.json"]["sha256"], "d464564125f10d92df869420f61471b96de5888700e4c1441f416794cc969167")
        self.assertEqual(by_path["artifacts/plecs_live/llc16k_waveforms_local_v017.csv"]["sha256"], "6e2b061a9659ae978d2c00907a3ceb0b5a859b98b2dc5ab0a94cd91addcf9246")
        src = self.artifact["source_facts"]["source_model"]
        self.assertEqual(src["sha256"], SOURCE_SHA256)
        self.assertEqual(src["size_bytes"], 100_882)
        self.assertIs(src["modified_by_v018"], False)

    def test_source_model_unchanged_if_present(self) -> None:
        if not SOURCE_MODEL.is_file():
            self.skipTest("external source model not present on this machine")
        self.assertEqual(SOURCE_MODEL.stat().st_size, 100_882)
        self.assertEqual(_sha256(SOURCE_MODEL), SOURCE_SHA256)

    def test_observed_runs_match_recorded_artifacts(self) -> None:
        runs = {r["id"]: r for r in self.artifact["observed_runs"]}
        self.assertIs(runs["v015_full_75s"]["timespan_field_sent"], False)
        self.assertEqual(runs["v015_full_75s"]["fault_code"], -34000)
        self.assertIs(runs["v015_partial_45s"]["timespan_field_sent"], False)
        self.assertEqual(runs["v015_partial_45s"]["solver_timeout_s"], 45.0)
        self.assertIs(runs["v016_long_600s"]["timespan_field_sent"], False)
        self.assertEqual(runs["v016_long_600s"]["simulate_elapsed_s"], 601.128)
        self.assertIs(runs["v016_long_600s"]["waveforms_received"], False)
        r17 = runs["v017_local_0p2ms"]
        self.assertIs(r17["timespan_field_sent"], True)
        self.assertEqual(r17["solver_opts_timespan_s"], 0.0002)
        self.assertEqual(r17["simulate_elapsed_s"], 15.895)
        self.assertEqual(r17["wall_elapsed_s"], 17.043)
        self.assertEqual(r17["load_elapsed_s"], 0.45)
        self.assertEqual(r17["close_elapsed_s"], 0.492)
        self.assertEqual(r17["output_points"], 1001)
        self.assertEqual(r17["signal_count"], 53)
        self.assertEqual(r17["status"], "UNVERIFIED_LIVE_PARTIAL_WAVEFORM")
        self.assertEqual(r17["partial_window"], True)
        self.assertEqual(r17["hardware_release"], "NOT_RELEASED")
        self.assertTrue(all(v is False for v in r17["validation_flags"].values()))

    # -- deterministic scaling / cost model -------------------------------

    def test_deterministic_window_counts_and_phases(self) -> None:
        expected = {
            "W_0p1ms": (0.0001, 20_000, 500),
            "W_0p2ms": (0.0002, 40_000, 1_000),
            "W_0p5ms": (0.0005, 100_000, 2_500),
            "W_1ms": (0.001, 200_000, 5_000),
            "W_2ms": (0.002, 400_000, 10_000),
            "REF_full_0p475s": (0.475, 95_000_000, 2_375_000),
        }
        for wid, (T, ticks, steps) in expected.items():
            w = self.windows[wid]
            self.assertAlmostEqual(w["window_s"], T)
            self.assertEqual(w["ticks_T_over_Ts"], ticks, msg=wid)
            self.assertEqual(w["maxstep_step_floor_T_over_MaxStep"], steps, msg=wid)
            self.assertAlmostEqual(w["cycles_at_fmin"], T * 114678.89908256881, places=1)
            self.assertAlmostEqual(w["cycles_at_125k"], T * 125000.0, places=1)
            self.assertAlmostEqual(w["cycles_at_fmax"], T * 155000.0, places=1)
        self.assertEqual(self.artifact["deterministic_scaling"]["ratio_MaxStep_over_Ts"], 40.0)
        for wid in ("W_0p1ms", "W_0p2ms", "W_0p5ms", "W_1ms", "W_2ms"):
            w = self.windows[wid]
            self.assertEqual(w["phase_class"], "PRE_DRIVE_BUS_ZERO")
            self.assertIs(w["drive_enabled_any"], False)
            self.assertIs(w["bus_ramp_started"], False)
            self.assertIs(w["covers_watch_steady"], False)
            self.assertIs(w["covers_full_header_window"], False)
            self.assertEqual(w["drive_enabled_duration_s"], 0.0)
        self.assertEqual(self.windows["REF_5ms"]["phase_class"], "DRIVE_STARTED_BUS_ZERO")
        self.assertIs(self.windows["REF_5ms"]["bus_ramp_started"], False)
        self.assertAlmostEqual(self.windows["REF_5ms"]["drive_enabled_duration_s"], 0.005 - 0.003222857142857143, places=9)
        self.assertAlmostEqual(self.windows["REF_bus_ramp_end"]["window_s"], 0.10836285714285714, places=12)
        self.assertEqual(self.windows["REF_bus_ramp_end"]["phase_class"], "POST_RAMP_PRE_WATCH")
        self.assertTrue(self.windows["REF_full_0p475s"]["covers_full_header_window"])

    def test_timing_parameters_and_snubbers(self) -> None:
        tp = self.artifact["source_facts"]["timing_parameters"]
        self.assertEqual(tp["T_tick_s"], 5e-9)
        self.assertAlmostEqual(tp["Pdel_s"], 0.003222857142857143, places=15)
        self.assertAlmostEqual(tp["earliest_drive_bound_s"], 0.003222857142857143 + 1.5e-7, places=15)
        self.assertAlmostEqual(tp["Bus_Td_s"], 0.008522857142857143, places=15)
        self.assertEqual(tp["Bus_Tr_s"], 0.09984)
        self.assertAlmostEqual(tp["bus_ramp_end_s"], 0.10836285714285714, places=12)
        self.assertEqual(tp["Watch_step_s"], 0.471)
        self.assertEqual(tp["Watch_steady_s"], 0.474)
        self.assertEqual(tp["V_set_V"], 12.109182537414966)
        self.assertEqual(tp["f_min_Hz"], 114678.89908256881)
        self.assertEqual(tp["f_max_Hz"], 155000.0)
        sn = self.artifact["source_facts"]["snubbers"]
        self.assertAlmostEqual(sn["tau1_s"], 1.8 * 3.3e-10, places=18)
        self.assertAlmostEqual(sn["tau2_s"], 0.5 * 1.64e-9, places=18)
        self.assertAlmostEqual(sn["corner_freq1_Hz"], 1 / (2 * math.pi * 5.94e-10), places=3)
        self.assertAlmostEqual(sn["corner_freq2_Hz"], 1 / (2 * math.pi * 8.2e-10), places=3)
        hf = self.artifact["source_facts"]["header"]
        self.assertEqual(hf["Solver"], "radau")
        self.assertEqual(hf["MaxStep_s"], 2e-7)
        self.assertEqual(hf["ZCStepSize_s"], 1e-10)
        self.assertEqual(hf["RelTol"], 1e-6)
        self.assertEqual(hf["AbsTol_raw"], "-1")
        self.assertEqual(hf["TimeSpan_s"], 0.475)
        cs = self.artifact["source_facts"]["cscript"]
        self.assertEqual(cs["num_disc_states"], 125)
        self.assertEqual(cs["num_outputs_width_sum"], 48)
        self.assertEqual(cs["ts_resolved_s"], 5e-9)
        self.assertEqual(cs["parameter_count"], 130)

    def test_cost_model_recompute_thresholds_and_F_identity(self) -> None:
        cost = self.artifact["cost_model"]
        sim0, t0, full = 15.895, 0.0002, 0.475
        self.assertEqual(cost["v017_ticks_in_window"], 40_000)
        self.assertEqual(cost["v017_maxstep_step_floor_in_window"], 1_000)
        self.assertAlmostEqual(cost["v017_tick_throughput_tick_per_s"], 40000 / sim0, places=2)
        self.assertAlmostEqual(cost["implied_tick_cost_full_window_upper_us"], sim0 / 40000 * 1e6, places=2)
        self.assertAlmostEqual(cost["non_simulate_wall_overhead_s"], 17.043 - 15.895, places=6)
        for F in (0.0, 2.0, 5.0, 10.0, 15.0):
            row = cost["F_scenarios"][f"F={F:g}s"]
            slope = (sim0 - F) / t0
            self.assertAlmostEqual(row["slope_s_per_simulated_s"], slope, places=1)
            for T in (0.0001, 0.0002, 0.0005, 0.001, 0.002, 0.475):
                self.assertAlmostEqual(row["simulate_s"][f"{T:g}s"], F + slope * T, places=3)
            # F estimator identity: t(0.1ms) = F + (sim0-F)/2 -> F = 2*t(0.1ms) - sim0
            t01 = row["simulate_s"]["0.0001s"]
            self.assertAlmostEqual(2 * t01 - sim0, F, places=9)
            self.assertAlmostEqual(row["simulate_s"]["0.0005s"], 2.5 * sim0 - 1.5 * F, places=3)
        self.assertEqual(cost["full_window_estimate_s_range"], [2140.625, 37750.625])
        self.assertEqual(cost["full_window_estimate_h_range"], [0.595, 10.486])
        threshold = ((sim0 / t0) * full - 600.0) / ((full / t0) - 1.0)
        self.assertAlmostEqual(cost["full_window_le_600s_requires_F_ge_s"], threshold, places=3)
        self.assertAlmostEqual(cost["full_window_le_600s_requires_F_ge_s"], 15.649, places=3)
        self.assertAlmostEqual(cost["full_window_le_600s_requires_F_ge_fraction_of_simulate"], threshold / sim0, places=4)
        self.assertGreater(cost["full_window_le_600s_requires_F_ge_fraction_of_simulate"], 0.98)
        self.assertAlmostEqual(cost["v016_600s_failure_bound"]["required_avg_tick_cost_us"], 600.0 / 95e6 * 1e6, places=3)
        self.assertAlmostEqual(cost["v016_600s_failure_bound"]["required_avg_tick_throughput_tick_per_s"], 95e6 / 600.0, places=1)
        est = cost["fixed_overhead_estimator_from_0p1ms"]
        self.assertEqual(est["predicted_simulate_0p1ms_s_range"], [7.9475, 15.4475])
        self.assertEqual(est["predicted_0p5ms_s_range"], [17.2375, 39.7375])

    def test_parameter_sensitivity_quantities(self) -> None:
        items = {i["id"]: i for i in self.artifact["parameter_sensitivity"]}
        self.assertEqual(set(items), {
            "PARAM_01_CSCRIPT_TS", "PARAM_02_MAXSTEP", "PARAM_03_SOLVER_RELTOL_ZC",
            "PARAM_04_SNUBBERS", "PARAM_05_CIRCUIT_EVENT_SCALE",
        })
        ts = items["PARAM_01_CSCRIPT_TS"]
        self.assertEqual(ts["deterministic_counts"]["ticks_per_ms"], 200_000)
        self.assertEqual(ts["deterministic_counts"]["ticks_full_0p475s"], 95_000_000)
        self.assertEqual(ts["deterministic_counts"]["ratio_MaxStep_over_Ts"], 40.0)
        ab1 = {a["id"]: a for a in ts["ablations"]}
        self.assertEqual(ab1["A2a_TICK_50NS"]["ticks_at_0p2ms"], 4_000)
        self.assertEqual(ab1["A2a_TICK_50NS"]["predicted_simulate_0p2ms_s_if_tick_bound"], [1.5895, 15.0895])
        self.assertEqual(ab1["A2a_TICK_50NS"]["unchanged_simulate_0p2ms_if_not_tick_bound_s"], 15.895)
        self.assertEqual(ab1["A2b_TICK_500NS"]["ticks_at_0p2ms"], 400)
        self.assertEqual(ab1["A2b_TICK_500NS"]["predicted_simulate_0p2ms_s_if_tick_bound"], [0.159, 15.009])
        self.assertIn("SR_off", ab1["A2a_TICK_50NS"]["semantic_caveat"])
        ms = items["PARAM_02_MAXSTEP"]
        self.assertEqual(ms["deterministic_counts"]["step_floor_full_0p475s"], 2_375_000)
        ab2 = {a["id"]: a for a in ms["ablations"]}
        self.assertEqual(ab2["A3a_MAXSTEP_2US"]["maxstep_step_floor_at_0p2ms"], 100)
        self.assertEqual(ab2["A3a_MAXSTEP_2US"]["predicted_simulate_0p2ms_s_if_step_bound"], [1.5895, 15.0895])
        self.assertEqual(ab2["A3b_MAXSTEP_20US"]["maxstep_step_floor_at_0p2ms"], 10)
        self.assertEqual(ab2["A3b_MAXSTEP_20US"]["predicted_simulate_0p2ms_s_if_step_bound"], [0.159, 15.009])
        solver = items["PARAM_03_SOLVER_RELTOL_ZC"]
        self.assertIsNone(solver["quantified_facts"]["a_priori_time_factor"])
        self.assertEqual(solver["quantified_facts"]["ZCStepSize_ablation"]["status"], "DEFERRED")
        self.assertEqual(solver["baseline"]["ZCStepSize_over_MaxStep"], 0.0005)
        self.assertEqual(solver["baseline"]["RelTol"], 1e-6)
        self.assertIn("No alternative solver name", solver["solver_alternative_note"])
        sn = items["PARAM_04_SNUBBERS"]
        self.assertAlmostEqual(sn["baseline"]["tau1_s"], 5.94e-10, places=15)
        self.assertAlmostEqual(sn["baseline"]["tau2_s"], 8.2e-10, places=15)
        self.assertAlmostEqual(sn["baseline"]["MaxStep_over_tau"][0], 2e-7 / 5.94e-10, places=0)
        self.assertEqual(sn["ablations"][0]["status"], "DEFERRED")
        ev = items["PARAM_05_CIRCUIT_EVENT_SCALE"]["quantified_facts"]
        self.assertEqual(ev["watch_0p471_to_0p475_cycles_fmin_fmax"], [458.7, 620.0])
        self.assertEqual(ev["watch_0p474_to_0p475_cycles_fmin_fmax"], [114.7, 155.0])
        self.assertEqual(ev["full_window_cycles_fmin_fmax"], [54472.0, 73625.0])

    def test_output_sampling_alias_findings(self) -> None:
        cases = self.artifact["output_sampling"]["cases"]
        by = {(c["samples"], c["window_label"]): c for c in cases}
        c = by[(1001, "0.475s")]
        self.assertAlmostEqual(c["dt_s"], 0.000475, places=12)
        self.assertLess(c["samples_per_cycle_at_125k"], 0.02)
        self.assertLess(c["samples_per_cycle_at_fmax"], 0.015)
        c5 = by[(5000, "0.475s")]
        self.assertAlmostEqual(c5["dt_s"], 0.475 / 4999, places=15)
        self.assertLess(c5["samples_per_cycle_at_fmax"], 0.08)
        best = by[(5000, "0.1ms")]
        self.assertAlmostEqual(best["dt_s"], 0.0001 / 4999, places=12)
        self.assertGreater(best["samples_per_cycle_at_fmin"], 300)
        self.assertGreater(best["samples_per_cycle_at_fmax"], 100)
        self.assertEqual(self.artifact["output_sampling"]["script_limits"]["max_output_samples"], 5000)
        self.assertEqual(self.artifact["output_sampling"]["script_limits"]["default_output_samples"], 1001)
        self.assertIn("cannot be resolved", self.artifact["output_sampling"]["alias_findings"]["full_window_1001_samples"])

    def test_signal_observations_v017(self) -> None:
        sig = self.artifact["signal_observations_v017"]
        self.assertEqual(sig["signals_total"], 53)
        self.assertEqual(sig["samples"], 1001)
        self.assertIs(sig["named_signals"], False)
        self.assertEqual(sig["constant_zero_count"], 46)
        self.assertEqual(len(sig["constant_zero_signals"]), 46)
        self.assertEqual(sig["constant_nonzero"], [{"signal": "signal_34", "value": 999.0}, {"signal": "signal_38", "value": 999.0}])
        self.assertEqual(sig["stepped_signals_count"], 5)
        stepped = {s["signal"]: s for s in sig["stepped_signals"]}
        self.assertEqual(stepped["signal_17"]["start"], 1.55)
        self.assertEqual(stepped["signal_17"]["end"], 2.0736386837142513)
        self.assertEqual(stepped["signal_19"]["start"], 0.0)
        self.assertEqual(stepped["signal_19"]["end"], 12.109182537414966)
        self.assertEqual(stepped["signal_40"]["end"], 323.0)
        self.assertEqual(stepped["signal_43"]["start"], 999.0)
        self.assertEqual(stepped["signal_43"]["end"], 0.0)
        self.assertEqual(stepped["signal_45"]["end"], 1.0)
        self.assertIs(sig["periodic_switching_ripple_observed"], False)
        self.assertEqual(sig["mapping_status"], "UNVERIFIED")
        self.assertEqual(sig["startup_transient_complete"], "UNVERIFIED")
        self.assertEqual(sig["time_monotonic_non_decreasing"], True)
        self.assertEqual(sig["time_finite_count"], 1001)
        self.assertAlmostEqual(sig["time_step_min_s"], 2e-7, places=18)
        # mapping leads must be clearly marked unconfirmed, never a mapping
        joined = " ".join(sig["unconfirmed_mapping_leads"]).lower()
        self.assertIn("not a signal mapping", joined)
        self.assertIn("hypothesis only", joined)

    # -- strategies / budget / gates --------------------------------------

    def test_strategies_items_priorities_and_contents(self) -> None:
        strategies = {s["id"]: s for s in self.artifact["strategies"]}
        self.assertEqual(set(strategies), {"S1_BOUNDED_TIMESPAN", "S4_GUI_MANUAL_TIMING", "S2_ABLATION_TEMP_COPY", "S3_REDUCED_ORDER_BLOCK"})
        items = {s["maps_to_task_item"] for s in strategies.values()}
        self.assertEqual(items, {"a", "b", "c", "d"})
        self.assertEqual(sorted(s["priority"] for s in strategies.values()), [1, 2, 3, 4])
        self.assertEqual(strategies["S1_BOUNDED_TIMESPAN"]["priority"], 1)
        self.assertEqual(strategies["S1_BOUNDED_TIMESPAN"]["experiments"], ["E1_span_0p1ms", "E2_span_0p5ms", "E3_span_1ms", "E4_span_2ms"])
        self.assertEqual(strategies["S1_BOUNDED_TIMESPAN"]["budget_summary"]["tier_A"]["experiments"], ["E1_span_0p1ms", "E2_span_0p5ms"])
        self.assertIs(strategies["S1_BOUNDED_TIMESPAN"]["budget_summary"]["tier_B"]["optional"], True)
        s2 = strategies["S2_ABLATION_TEMP_COPY"]
        self.assertEqual(s2["experiments"], ["A0_repeat_baseline", "A1_stub_cbody", "A2a_tick_50ns", "A2b_tick_500ns", "A3a_maxstep_2us", "A3b_maxstep_20us", "A3c_reltol_1e4"])
        self.assertEqual(len(s2["decision_heuristics"]), 6)
        self.assertEqual({d["id"] for d in s2["deferred_variants"]}, {"A4_ZCSTEP_1E8", "A5_SNUBBER_SCALE_OR_REMOVE", "A6_LABHOT_PREDEFINED_IC"})
        self.assertTrue(all(d["status"] != "PLANNED" for d in s2["deferred_variants"]))
        s3 = strategies["S3_REDUCED_ORDER_BLOCK"]
        self.assertEqual([w["id"] for w in s3["work_packages"]], ["B1_CONTROLLER_C_HARNESS", "B2_OFFLINE_STIFFNESS_EIGEN", "B3_FHA_AVERAGED_MODEL", "B4_BLOCK_POWER_STAGE"])
        for wp in s3["work_packages"]:
            self.assertTrue(wp["external_inputs_required"], msg=wp["id"])
            self.assertNotIn("LLC16K_SIMULATION_VERIFIED", wp["label"])
        s4 = strategies["S4_GUI_MANUAL_TIMING"]
        self.assertEqual(s4["budget"]["rpc_calls"], 0)
        self.assertEqual(s4["budget"]["agent_gui_or_process_actions"], 0)
        self.assertLessEqual(s4["budget"]["max_user_gui_wall_s_per_run"], 120)
        self.assertIn("no rpc", " ".join(s4["safety_constraints"]).lower())
        for s in strategies.values():
            self.assertIs(s["requires_user_approval"], True)
            self.assertTrue(s["can_prove"] and s["cannot_prove"])
        order = [x["id"] for x in self.artifact["strategy_execution_order"]]
        self.assertEqual(order[0], "S0_OFFLINE_V018")
        self.assertEqual(order[1], "S1_BOUNDED_TIMESPAN")
        self.assertIn("S4_GUI_MANUAL_TIMING", order)

    def test_experiment_budgets_are_bounded_and_consistent(self) -> None:
        self.assertEqual(len(self.exps), 11)
        self.assertEqual(len(self.artifact["budget_table"]["rows"]), 11)
        for eid, e in self.exps.items():
            self.assertEqual(e["status"], "PLANNED_NOT_EXECUTED")
            self.assertIs(e["requires_user_approval"], True)
            self.assertEqual(e["source_model_sha256"], SOURCE_SHA256)
            self.assertEqual(e["max_retries"], 0)
            self.assertEqual(e["max_simulate_calls"], 1)
            self.assertLessEqual(e["max_rpc_calls"], 3)
            self.assertEqual(e["expected_status_on_success"], "UNVERIFIED_LIVE_PARTIAL_WAVEFORM")
            self.assertEqual(e["hardware_release"], "NOT_RELEASED")
            self.assertIs(e["sends_timespan_field"], True)
            self.assertLessEqual(e["predicted_simulate_s_range"][0], e["predicted_simulate_s_range"][1])
            self.assertGreaterEqual(e["timeout_margin_vs_worst_predicted"], 1.5, msg=eid)
            self.assertGreaterEqual(e["socket_minus_plecs_s"], 15.0, msg=eid)
            self.assertGreaterEqual(e["sim_rpc_timeout_s"], e["plecs_timeout_s"] + 15.0, msg=eid)
            self.assertGreaterEqual(e["wrapper_wall_cap_s"], e["sim_rpc_timeout_s"] + 15.0, msg=eid)
            self.assertEqual(e["extended_timeout_flag_required"], e["sim_rpc_timeout_s"] > 120.0, msg=eid)
            self.assertLessEqual(e["extended_timeout_flag_required"] and e["sim_rpc_timeout_s"] <= 620.0, True)
            self.assertTrue(e["stop_rules"])
            self.assertEqual(e["output_samples"], 1001)
            self.assertAlmostEqual(e["output_dt_s"], e["window_s"] / 1000.0, places=15)
            self.assertIn("artifacts/plecs_live/llc_sim_run_partial_v018_", e["planned_outputs"]["run_json"])
        # S1 specific budgets
        s1 = {eid: self.exps[eid] for eid in ("E1_span_0p1ms", "E2_span_0p5ms", "E3_span_1ms", "E4_span_2ms")}
        self.assertEqual([(s1[k]["window_s"], s1[k]["plecs_timeout_s"], s1[k]["sim_rpc_timeout_s"], s1[k]["extended_timeout_flag_required"], s1[k]["wrapper_wall_cap_s"]) for k in s1], [
            (0.0001, 45.0, 70.0, False, 120.0),
            (0.0005, 75.0, 100.0, False, 150.0),
            (0.001, 120.0, 150.0, True, 210.0),
            (0.002, 240.0, 270.0, True, 360.0),
        ])
        self.assertEqual(s1["E1_span_0p1ms"]["predicted_simulate_s_range"], [7.9475, 15.4475])
        self.assertEqual(s1["E2_span_0p5ms"]["predicted_simulate_s_range"], [17.2375, 39.7375])
        self.assertEqual(s1["E3_span_1ms"]["predicted_simulate_s_range"], [19.475, 79.475])
        self.assertEqual(s1["E4_span_2ms"]["predicted_simulate_s_range"], [23.95, 158.95])
        self.assertIs(s1["E4_span_2ms"]["optional"], True)
        self.assertIs(s1["E1_span_0p1ms"]["optional"], False)
        for k in ("E1_span_0p1ms", "E2_span_0p5ms"):
            cmd = s1[k]["command_template"]
            self.assertIn(f"--time-span {s1[k]['window_s']:g}", cmd)
            self.assertIn("--allow-rpc --execute", cmd)
            self.assertNotIn("--allow-extended-sim-timeout", cmd)
        for k in ("E3_span_1ms", "E4_span_2ms"):
            self.assertIn("--allow-extended-sim-timeout", s1[k]["command_template"])
        # S2 specific budgets
        s2 = {eid: self.exps[eid] for eid in s2_ids()}
        for eid, e in s2.items():
            self.assertEqual(e["window_s"], 0.0002)
            self.assertEqual(e["research_only_label"], "EXPLORATORY_ONLY_NOT_MODEL_VALIDATION")
            self.assertEqual(e["variant"]["label"], "EXPLORATORY_ONLY_NOT_MODEL_VALIDATION")
            self.assertIs(e["variant"]["research_only"], True)
        self.assertEqual((s2["A2a_tick_50ns"]["plecs_timeout_s"], s2["A2a_tick_50ns"]["sim_rpc_timeout_s"], s2["A2a_tick_50ns"]["wrapper_wall_cap_s"]), (30.0, 50.0, 90.0))
        self.assertEqual((s2["A0_repeat_baseline"]["plecs_timeout_s"], s2["A0_repeat_baseline"]["sim_rpc_timeout_s"], s2["A0_repeat_baseline"]["wrapper_wall_cap_s"]), (45.0, 70.0, 120.0))
        self.assertIs(s2["A0_repeat_baseline"]["optional"], False)
        self.assertIs(s2["A2b_tick_500ns"]["optional"], True)
        totals = self.artifact["budget_table"]["totals"]
        self.assertEqual(totals["S1_tier_A_E1_E2"]["sum_plecs_timeout_caps_s"], 120.0)
        self.assertEqual(totals["S1_tier_A_E1_E2"]["sum_wrapper_wall_caps_s"], 270.0)
        self.assertEqual(totals["S1_tier_A_E1_E2"]["max_rpc_calls"], 6)
        self.assertEqual(totals["S2_core_A0_A1_A2a_A3a"]["runs"], 4)
        self.assertEqual(totals["S2_core_A0_A1_A2a_A3a"]["sum_plecs_timeout_caps_s"], 165.0)
        self.assertEqual(totals["S4_GUI_manual"]["rpc_calls"], 0)

    def test_gates_present_and_current_statuses(self) -> None:
        gates = {g["id"]: g for g in self.artifact["preconditions"]["gates"]}
        self.assertEqual(set(gates), {
            "G0_AUTHORIZATION_PROVENANCE", "G1_SIGNAL_MAPPING", "G2_STARTUP_TRANSIENT_COMPLETION",
            "G3_TIMESTEP_AND_SAMPLING_CONVERGENCE", "G4_NUMERICAL_HEALTH", "G5_ENERGY_POWER_BALANCE",
            "G6_REPEATABILITY", "G7_PHYSICAL_AND_MODEL_AUTHOR_REVIEW", "G8_FULL_WINDOW_ENTRY",
        })
        for gid in ("G1_SIGNAL_MAPPING", "G2_STARTUP_TRANSIENT_COMPLETION", "G3_TIMESTEP_AND_SAMPLING_CONVERGENCE", "G4_NUMERICAL_HEALTH", "G5_ENERGY_POWER_BALANCE", "G6_REPEATABILITY", "G7_PHYSICAL_AND_MODEL_AUTHOR_REVIEW"):
            self.assertEqual(gates[gid]["current_status"], "UNVERIFIED", msg=gid)
        self.assertIn("SATISFIED_FOR_V018_OFFLINE_ONLY", gates["G0_AUTHORIZATION_PROVENANCE"]["current_status"])
        self.assertIn("BLOCKED", gates["G8_FULL_WINDOW_ENTRY"]["current_status"])
        self.assertIn("cannot satisfy G2", " ".join(gates["G2_STARTUP_TRANSIENT_COMPLETION"]["current_evidence"]))
        self.assertIn("aliases switching", " ".join(gates["G3_TIMESTEP_AND_SAMPLING_CONVERGENCE"]["current_evidence"]))
        self.assertIn("energy_balance_checked=false", " ".join(gates["G5_ENERGY_POWER_BALANCE"]["current_evidence"]))
        self.assertIn("single 0.2 ms run", " ".join(gates["G6_REPEATABILITY"]["current_evidence"]))
        self.assertIn("15.649", " ".join(gates["G8_FULL_WINDOW_ENTRY"]["current_evidence"]))
        verdict = self.artifact["preconditions"]["full_window_verdict"]
        self.assertTrue(verdict.startswith("NOT_READY"))
        summary = self.artifact["preconditions"]["conditional_gate_summary"]
        self.assertEqual(summary["required_before_any_physical_interpretation"], ["G0", "G1"])
        self.assertEqual(summary["required_before_full_window_attempt"], ["G0", "G8"])
        self.assertIn("G5", summary["required_before_convergence_claim"])
        self.assertIn("G2", summary["required_before_steady_state_claim"])

    def test_approval_block_and_limitations(self) -> None:
        appr = self.artifact["live_approval"]
        self.assertEqual([c["id"] for c in appr["per_experiment_checklist"]], [f"A{i}" for i in range(1, 10)])
        self.assertTrue(all(text for text in appr["batch_approval_policy"].values()))
        self.assertTrue(any("hardware" in p.lower() for p in appr["prohibitions"]))
        lims = " ".join(self.artifact["limitations"]).lower()
        for needle in ("not_released", "unverified", "fixed overhead", "switching-active", "unmapped", "5000"):
            self.assertIn(needle, lims, msg=needle)
        self.assertGreaterEqual(len(self.artifact["limitations"]), 8)

    # -- offline validator + dummy preflight ------------------------------

    def test_validate_run_plan_accepts_planned_and_fails_closed(self) -> None:
        dp = {r["experiment_id"]: r for r in self.artifact["offline_dummy_preflight"]["records"]}
        for eid in ("E1_span_0p1ms", "E2_span_0p5ms", "E3_span_1ms", "E4_span_2ms", "A0_repeat_baseline"):
            ok, v = strategy.validate_run_plan(self.exps[eid])
            self.assertTrue(ok, msg=f"{eid}: {v}")
            self.assertEqual(v, [])
            self.assertTrue(dp[eid]["validator_ok_for_post_approval_execution"])
        for eid in ("A1_stub_cbody", "A2a_tick_50ns", "A2b_tick_500ns", "A3a_maxstep_2us", "A3b_maxstep_20us", "A3c_reltol_1e4"):
            ok, v = strategy.validate_run_plan(self.exps[eid])
            self.assertFalse(ok, msg=eid)
            self.assertEqual(set(v), {"REJECTED_MISSING_VARIANT_SHA256", "REJECTED_MISSING_UNIFIED_DIFF", "REJECTED_MISSING_SEMANTIC_CHANGE_STATEMENT"})
        # once provenance is filled, a mutation ablation passes
        fixed = copy.deepcopy(self.exps["A2a_tick_50ns"])
        fixed["variant"]["variant_sha256"] = "a" * 64
        fixed["variant"]["unified_diff"] = "--- a/LLC16K.plecs\n+++ b/LLC16K_PMDOS.plecs\n@@ -63 +63 @@\n-T_tick = 5e-09;\n+T_tick = 5e-08;\n"
        fixed["variant"]["semantic_change_statement"] = "T_tick enlarged 10x; controller/SR timing semantics changed; research only."
        ok, v = strategy.validate_run_plan(fixed)
        self.assertTrue(ok, msg=str(v))

    def test_validate_run_plan_rejection_codes(self) -> None:
        base = self.exps["E1_span_0p1ms"]

        def check(mutator, code):
            plan = copy.deepcopy(base)
            mutator(plan)
            ok, v = strategy.validate_run_plan(plan)
            self.assertFalse(ok, msg=code)
            self.assertIn(code, v)

        check(lambda p: p.__setitem__("sends_timespan_field", False), "REJECTED_MISSING_TIMESPAN_FIELD")
        check(lambda p: p.__setitem__("window_s", 0.475), "REJECTED_FULL_WINDOW_NOT_AUTHORIZED_V018")
        check(lambda p: p.__setitem__("plecs_timeout_s", 10.0), "REJECTED_INSUFFICIENT_PLECS_TIMEOUT_MARGIN")
        check(lambda p: p.__setitem__("sim_rpc_timeout_s", p["plecs_timeout_s"] + 10.0), "REJECTED_SOCKET_MARGIN_TOO_SMALL")
        check(lambda p: p.__setitem__("sim_rpc_timeout_s", 150.0) or p.__setitem__("extended_timeout_flag_required", False), "REJECTED_EXTENDED_FLAG_REQUIRED")
        check(lambda p: p.__setitem__("wrapper_wall_cap_s", p["sim_rpc_timeout_s"] + 10.0), "REJECTED_WRAPPER_CAP_TOO_SMALL")
        check(lambda p: p.__setitem__("temp_root", "C:/Users/someone/Desktop"), "REJECTED_TEMP_ROOT_OUTSIDE_APPROVED_LOCATION")
        check(lambda p: p.__setitem__("max_retries", 1), "REJECTED_RETRY_OR_MULTI_SIMULATE_NOT_ALLOWED")
        check(lambda p: p.__setitem__("source_model_sha256", "0" * 64), "REJECTED_SOURCE_SHA_MISMATCH")
        check(lambda p: p.__setitem__("expected_status_on_success", "VERIFIED_LIVE"), "REJECTED_WRONG_EXPECTED_STATUS")
        check(lambda p: p.__setitem__("hardware_release", "RELEASED"), "REJECTED_WRONG_HARDWARE_RELEASE")
        check(lambda p: p.__setitem__("requires_user_approval", False), "REJECTED_MISSING_USER_APPROVAL_FLAG")
        check(lambda p: p.__setitem__("kind", "offline"), "REJECTED_NOT_LIVE_RPC_PLAN")
        # ablation-specific rejections
        ab = copy.deepcopy(self.exps["A1_stub_cbody"])
        ab["window_s"] = 0.001
        ab["output_dt_s"] = 0.001 / 1000
        ab["variant"]["variant_sha256"] = "b" * 64
        ab["variant"]["unified_diff"] = "--- a\n+++ b\n@@ -1 +1 @@\n-x\n+y\n"
        ab["variant"]["semantic_change_statement"] = "stub body; semantics changed"
        ab["plecs_timeout_s"] = 120.0
        ab["sim_rpc_timeout_s"] = 150.0
        ab["extended_timeout_flag_required"] = True
        ab["wrapper_wall_cap_s"] = 210.0
        ok, v = strategy.validate_run_plan(ab)
        self.assertFalse(ok)
        self.assertIn("REJECTED_ABLATION_WINDOW_MUST_BE_0P2MS", v)

    def test_dummy_preflight_has_no_rpc_and_expected_counts(self) -> None:
        dp = self.artifact["offline_dummy_preflight"]
        self.assertIs(dp["rpc_called"], False)
        self.assertIs(dp["plecs_interacted"], False)
        self.assertEqual(dp["planned_count"], 11)
        self.assertEqual(dp["planned_passed_validation"], 5)
        self.assertEqual(dp["planned_failed_validation"], 6)
        self.assertEqual(len(dp["records"]), 11)
        failed_ids = {r["experiment_id"] for r in dp["records"] if not r["validator_ok_for_post_approval_execution"]}
        self.assertEqual(failed_ids, {"A1_stub_cbody", "A2a_tick_50ns", "A2b_tick_500ns", "A3a_maxstep_2us", "A3b_maxstep_20us", "A3c_reltol_1e4"})
        for rec in dp["records"]:
            self.assertEqual(rec["dummy_status"], "DUMMY_OFFLINE_NOT_EXECUTED")
            self.assertIs(rec["rpc_attempted"], False)
            self.assertIs(rec["simulate_called"], False)
            self.assertIs(rec["live_simulation_executed"], False)
            self.assertIn("NOT a simulation result", rec["note"])
            so = rec["solver_opts_preview"]["SolverOpts"]
            self.assertEqual(so["OutputTimesOption"], "specified")
            self.assertEqual(so["TimeSpan"], self.exps[rec["experiment_id"]]["window_s"])
            self.assertEqual(so["Timeout"], self.exps[rec["experiment_id"]]["plecs_timeout_s"])
            self.assertEqual(rec["solver_opts_preview"]["OutputFormat"], "Plain")

    # -- markdown consistency / reproducibility ---------------------------

    def test_markdown_artifacts_consistent(self) -> None:
        md = MD_PATH.read_text(encoding="utf-8")
        doc = DOC_PATH.read_text(encoding="utf-8")
        for text, name in ((md, "artifact md"), (doc, "research doc")):
            for needle in ("15.895", "0.0002", "95,000,000", "2,375,000", "UNVERIFIED", "NOT_RELEASED", "G1_SIGNAL_MAPPING", "G8_FULL_WINDOW_ENTRY", "S1_BOUNDED_TIMESPAN", "EXPLORATORY_ONLY_NOT_MODEL_VALIDATION", "15.649", "NOT_READY"):
                self.assertIn(needle, text, msg=f"{name} missing {needle}")
        self.assertIn("0.1 ms", md)
        self.assertIn("7.9475", md)
        self.assertIn("15.4475", md)
        self.assertIn("2,140.6–37,750.6", doc)
        self.assertIn("2140.625–37750.625", doc)
        self.assertIn("12 个 Measurements 探针 + Startup_SR 34 宽输出端口 + 7 个 ThermalInputs 探针 = 53", doc)
        self.assertIn("UNVERIFIED_PLANNING_ONLY", md)
        self.assertIn("只读/离线", doc)
        self.assertNotIn("2.7e5-3.0e5", doc)

    def test_canonical_artifact_matches_script_output(self) -> None:
        regenerated = strategy.build_artifact(ROOT)
        self.assertEqual(_norm_generated(regenerated), _norm_generated(self.artifact))
        self.assertEqual(strategy.render_artifact_md(regenerated).splitlines()[3:], MD_PATH.read_text(encoding="utf-8").splitlines()[3:])
        self.assertEqual(strategy.render_research_doc(regenerated).splitlines()[3:], DOC_PATH.read_text(encoding="utf-8").splitlines()[3:])

    def test_cli_writes_outputs_into_temp_and_cleans_up(self) -> None:
        TEMP_PARENT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="cli_", dir=str(TEMP_PARENT)) as td:
            tmp = Path(td)
            out_json = tmp / "runtime_strategy_v018.json"
            out_md = tmp / "runtime_strategy_v018.md"
            out_doc = tmp / "plecs_strategy_v018.md"
            rc = strategy.main(["--output-json", str(out_json), "--output-md", str(out_md), "--docs-md", str(out_doc), "--quiet"], root=ROOT)
            self.assertEqual(rc, 0)
            self.assertLess(out_json.stat().st_size, 150_000)
            written = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(_norm_generated(written), _norm_generated(self.artifact))
            self.assertEqual(out_md.read_text(encoding="utf-8").splitlines()[3:], MD_PATH.read_text(encoding="utf-8").splitlines()[3:])
            self.assertEqual(out_doc.read_text(encoding="utf-8").splitlines()[3:], DOC_PATH.read_text(encoding="utf-8").splitlines()[3:])
            self.assertEqual(sorted(p.name for p in tmp.iterdir()), ["plecs_strategy_v018.md", "runtime_strategy_v018.json", "runtime_strategy_v018.md"])
        self.assertFalse(Path(td).exists())

    def test_evidence_inputs_unchanged_after_generation(self) -> None:
        # Running the generator/test suite must never modify the read-only inputs.
        for rec in self.artifact["evidence_inputs"]:
            path = ROOT / rec["path"]
            self.assertEqual(_sha256(path), rec["sha256"], msg=rec["path"])
            self.assertEqual(path.stat().st_size, rec["size_bytes"], msg=rec["path"])


def s2_ids() -> tuple[str, ...]:
    return ("A0_repeat_baseline", "A1_stub_cbody", "A2a_tick_50ns", "A2b_tick_500ns", "A3a_maxstep_2us", "A3b_maxstep_20us", "A3c_reltol_1e4")


if __name__ == "__main__":
    unittest.main()
