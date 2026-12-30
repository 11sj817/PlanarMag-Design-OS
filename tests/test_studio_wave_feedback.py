"""R2 waveform import, stale evidence, and bounded thermal feedback regressions."""
from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.studio import plecs_cosim as pc
from planarmag.studio import wave_feedback as wf
from planarmag.studio.thermal_coupled import analyze_thermal


@unittest.skipUnless((wf.PM020 / "wave.npz").is_file(), "PM020 waveform unavailable")
class WaveformTests(unittest.TestCase):
    def test_pm020_16_cycles_and_branch_phase(self):
        source = wf.r16k_project()
        result = wf.apply_waveform(source, wf.PM020)
        self.assertTrue(result["ok"], result["reasons"])
        self.assertNotIn("waveform_feedback", source)
        window = result["window"]
        self.assertEqual(window["cycles"], 16)
        self.assertNotEqual(window["steady_20plus20"], "PASS")
        self.assertAlmostEqual(window["winding_resistors_w"], 0.7226471625857592)
        self.assertAlmostEqual(window["unallocated_w"], 1.2158344072792648)
        p = result["project"]
        self.assertAlmostEqual(p["frequency_hz"], 123915.73729863699)
        self.assertEqual(p["frequency_hz"], p["switching_frequency_hz"])
        currents = p["winding"]["layer_currents_a"]
        self.assertEqual(currents["P1"], currents["P2"])
        self.assertAlmostEqual(currents["P1"], 5.2530854009)
        self.assertNotEqual(currents["S1"], currents["S2"])
        na, nb = window["effective_ratios"]
        for order in range(31):
            h = {key: complex(*spec["complex_rms_a"][order]) for key, spec in window["currents"].items()}
            self.assertLess(abs(h["Ir_A"] - h["Im_A"] - h["Ia_A"] / na + h["Ib_A"] / nb), 1e-10)
        for key, spectrum in window["resistor_spectrum"].items():
            self.assertEqual(len(spectrum["loss_by_order_w"]), 32)
            self.assertAlmostEqual(sum(spectrum["loss_by_order_w"]) + spectrum["residual_w"], window["losses_w"][key])
        json.dumps(result, allow_nan=False)

    @unittest.skipUnless((wf.DEFAULT_RUN / "wave.npz").is_file(), "Studio 20+20 waveform unavailable")
    def test_40_cycles_vs_independent_native_time_integral(self):
        result = wf.apply_waveform(wf.r16k_project())
        self.assertTrue(result["ok"], result["reasons"])
        window = result["window"]
        self.assertEqual(window["cycles"], 40)
        self.assertEqual(window["steady_20plus20"], "PASS")
        self.assertLess(window["max_20plus20_change_pct"], 1)
        with np.load(wf.DEFAULT_RUN / "wave.npz", allow_pickle=False) as data:
            t, values = data["t"], data["values"]
        edges = np.nonzero(np.diff((values[:, 12] > 0.5).astype(int)) == 1)[0][-41:] + 1
        interval = slice(edges[0], edges[-1] + 1)
        t, v = t[interval], values[interval]
        native = 0.0125 * v[:, 0] ** 2 + 0.00371405 * (v[:, 6] ** 2 + v[:, 7] ** 2)
        power = float(np.sum((native[:-1] + native[1:]) * np.diff(t) / 2) / (t[-1] - t[0]))
        self.assertLess(abs(window["winding_resistors_w"] / power - 1), 0.001)
        self.assertLess(abs(window["unallocated_fraction"]), 0.03)

    def test_reject_cross_topology_power_and_turns(self):
        demo = json.loads((ROOT / "projects/V1-STUDIO-DEMO/project.json").read_text("utf8"))
        for change in ({"topology": "ISOP"}, {"output_power_w": 6000}, {"output_power_w": 16500},
                       {"winding": {"primary_turns": 8}}, demo):
            project = wf.r16k_project()
            project.update(change)
            rejected = wf.apply_waveform(project, wf.PM020)
            self.assertEqual(rejected["status"], "BLOCKED")
            self.assertTrue(rejected["reasons"])
            self.assertIsNone(rejected["project"])

    def test_original_t1_turns_with_branch_specific_current(self):
        model = pc._default_model_path()
        if not model or not (model.parents[1] / "02_Maxwell/R16_T1_L1_Maxwell_2026R1.zip").exists():
            self.skipTest("R1.6K Maxwell source unavailable")
        project = wf.apply_waveform(wf.r16k_project(), wf.PM020)["project"]
        report = wf.r16k_square_reference(project, sigma_s_m=58e6, temperature_c=20)
        self.assertTrue(report["ok"], report.get("reason"))
        self.assertEqual(len(report["turns"]), 17)
        groups = report["branches"]
        self.assertAlmostEqual(groups["primary"]["rdc_ohm"], 0.62312 / (58e6 * .00142**2))
        self.assertAlmostEqual(groups["secondary_a"]["rdc_ohm"], .27072 / (58e6 * .00162**2))
        self.assertEqual(groups["secondary_a"]["rdc_ohm"], groups["secondary_b"]["rdc_ohm"])
        self.assertNotEqual(groups["secondary_a"]["p_rms_dc_w"], groups["secondary_b"]["p_rms_dc_w"])
        for branch in groups.values():
            self.assertAlmostEqual(sum(branch["loss_by_order_w"]) + branch["residual_w"], branch["p_rms_dc_w"])
        heated = wf.r16k_square_reference(project, sigma_s_m=58e6, temperature_c=80)
        self.assertAlmostEqual(heated["p_rms_dc_w"] / report["p_rms_dc_w"], 1 + .00393 * 60)
        json.dumps(report, allow_nan=False)

    def test_stale_t1_turns_blocked(self):
        project = wf.apply_waveform(wf.r16k_project(), wf.PM020)["project"]
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "stale.zip"
            with ZipFile(archive, "w") as src:
                src.writestr(wf.TURNS_MEMBER, "[]")
            rejection = wf.r16k_square_reference(project, sigma_s_m=58e6, temperature_c=20, archive=archive)
            self.assertEqual(rejection["status"], "BLOCKED")
            self.assertIn("hash mismatch", rejection["reason"])

    def test_reject_raw_cleanup_and_corruption(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copyfile(wf.PM020 / "rpc.json", out / "rpc.json")
            self.assertFalse(wf.apply_waveform(wf.r16k_project(), out)["ok"])
            (out / "wave.npz").write_bytes(b"invalid")
            self.assertIn("hash mismatch", wf.apply_waveform(wf.r16k_project(), out)["reasons"][0])

    @unittest.skipUnless((wf.DEFAULT_RUN / "wave.npz").is_file(), "Studio 20+20 waveform unavailable")
    def test_reject_changed_native_model_in_saved_run(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            for name in ("wave.npz", "rpc.json"):
                shutil.copyfile(wf.DEFAULT_RUN / name, out / name)
            result = json.loads((wf.DEFAULT_RUN / "result.json").read_text("utf8"))
            model_copy = result["temp_copy"]
            name = model_copy["temp_model_name"] + ".plecs"
            model_copy["saved_input"] = name
            (out / name).write_bytes(b"unexpected model")
            (out / "result.json").write_text(json.dumps(result), encoding="utf8")
            failed = wf.apply_waveform(wf.r16k_project(), out)
            self.assertEqual(failed["status"], "BLOCKED")
            self.assertIn("Solver input hash mismatch", failed["reasons"][0])

    def test_harmonic_loss_with_explicit_test_foils(self):
        # Assumed foil dimensions exercise the integration path only.
        p = wf.apply_waveform(wf.r16k_project(), wf.PM020)["project"]
        w = p["winding"]
        w.update(sigma_s_m=58e6, copper_temperature_c=20)
        layers = [{"name": n, "side": n[0], "turns": turns, "current_rms_a": w["layer_currents_a"][n],
                   "direction": w["current_direction"][n], "length_m": turns * .055,
                   "thickness_m": .00007, "width_m": .0015 if n[0] == "P" else .0018}
                  for n, turns in w["turns_per_layer"].items()]
        design = {"project": p, "layers": layers}
        loss = wf.harmonic_copper(design)
        self.assertGreater(loss["p_cu_harmonic_total_w"], loss["p_cu_dc_w"])
        self.assertGreater(loss["p_tail_floor_w"], 0)
        self.assertGreater(wf.harmonic_copper(design, 90)["p_cu_dc_w"], loss["p_cu_dc_w"])
        self.assertEqual(len(loss["components"]), 31)
        self.assertTrue(loss["per_layer_applied"])
        self.assertEqual(loss["per_layer_harmonic_totals_w"], [row["p_harmonic_total_w"] for row in loss["layers"]])
        self.assertAlmostEqual(sum(loss["per_layer_harmonic_totals_w"]), loss["total_copper_loss_w"])
        self.assertAlmostEqual(loss["dc_loss_w"], sum(row["p_dc_w"] for row in loss["layers"]))
        self.assertAlmostEqual(loss["thd_by_channel_percent"]["Ia_A"],
                               100 * p["waveform_feedback"]["window"]["currents"]["Ia_A"]["thd_2_31"])
        total = sum(row["loss_w"] for row in loss["components"]) + loss["p_tail_floor_w"]
        total += sum(row["p_dc_w"] for row in loss["layers"])
        self.assertAlmostEqual(total, loss["p_cu_harmonic_total_w"])
        for field in ("frequency_hz", "output_power_w"):
            changed = copy.deepcopy(design)
            changed["project"][field] *= 2
            with self.assertRaises(ValueError):
                wf.harmonic_copper(changed)
        layers[1]["direction"] *= -1
        with self.assertRaises(ValueError):
            wf.harmonic_copper(design)
        layers[1]["direction"] *= -1
        p["waveform_feedback"]["window"]["currents"]["Ir_A"]["dc_a"] = 1
        with self.assertRaises(ValueError):
            wf.harmonic_copper(design)

    def _offline_plan(self, tmp):
        model = wf.PM020 / "PM020_7512b704db10.plecs"
        seed = tmp / "seed.json"
        sha = hashlib.sha256(model.read_bytes()).hexdigest()
        params = json.loads((wf.PM020 / "rpc.json").read_text("utf8"))["params"]
        seed.write_text(json.dumps({"model": sha, "jobs": [["eqA48_5", 1.2, params]]}), encoding="utf8")
        return pc.plan_steady_window_run(model_path=model, seed_path=seed, expected_model_sha256=sha,
                                         expected_seed_sha256=hashlib.sha256(seed.read_bytes()).hexdigest())

    def test_real_route_rejects_low_memory_and_protects_prior_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            plan = self._offline_plan(tmp)
            blocked = {"status": "BLOCKED", "ok": False, "generated_at": "fixture",
                       "checks": [{"required": True, "name": "memory_available", "status": "FAIL", "detail": "low"}]}
            out = tmp / "run"
            with patch.object(pc, "preflight_plecs", return_value=blocked), patch.object(pc, "_default_rpc_call") as rpc:
                result = pc.run_hot_start_window(plan, out, allow_live=True)
                self.assertEqual(result["failure_code"], "BLOCKED_PREFLIGHT")
                self.assertEqual(result["preflight"]["checks"][0]["name"], "memory_available")
                original = {p.name: p.read_bytes() for p in out.iterdir()}
                self.assertEqual(pc.run_hot_start_window(plan, out, allow_live=True)["failure_code"], "BLOCKED_OUT_DIR_NOT_FRESH")
                self.assertEqual(original, {p.name: p.read_bytes() for p in out.iterdir()})
                rpc.assert_not_called()

    def test_uncertain_load_preserves_exact_model_and_blocks_racing_run(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            plan = self._offline_plan(tmp)
            with self.assertRaises(ValueError):
                pc.run_hot_start_window(plan, tmp / "invalid", run_id=r"..\overlap")
            ready = {"status": "READY", "ok": True, "generated_at": "fixture", "checks": []}
            with patch.object(pc, "PROJECT_ROOT", tmp), patch.object(pc, "preflight_plecs", return_value=ready), \
                 patch.object(pc, "_default_rpc_call", side_effect=TimeoutError()) as load, \
                 patch.object(pc, "_default_sim_rpc_call") as simulate:
                first = pc.run_hot_start_window(plan, tmp / "first", allow_live=True, temp_root=tmp)
                self.assertEqual(first["failure_code"], "FAILED_RPC_LOAD_TIMEOUT")
                marker = Path(first["pending_marker"])
                evidence = marker.read_bytes()
                self.assertTrue(pc._inspect_campaign_locks(tmp)["unresolved_pending"])
                self.assertFalse(first["cleanup"]["removed"])
                model_copy = Path(first["temp_copy"]["target_copy"])
                retained = tmp / "first" / first["temp_copy"]["saved_input"]
                self.assertEqual(model_copy.read_bytes(), retained.read_bytes())
                self.assertEqual(hashlib.sha256(retained.read_bytes()).hexdigest(), first["temp_copy"]["copy_sha256"])
                second = pc.run_hot_start_window(plan, tmp / "second", allow_live=True, temp_root=tmp)
                self.assertEqual(second["failure_code"], "BLOCKED_PENDING_RPC")
                self.assertEqual(marker.read_bytes(), evidence)
                self.assertTrue(model_copy.exists())
                load.assert_called_once()
                simulate.assert_not_called()


class RpcFailureTests(unittest.TestCase):
    def test_transport_exception_never_resubmits_simulation(self):
        with patch.object(pc.importlib.util, "spec_from_file_location"), \
             patch.object(pc.importlib.util, "module_from_spec") as module, \
             patch.object(pc.plecs_adapter, "call_plecs_rpc") as fallback:
            dispatch = module.return_value._local_bounded_rpc_call
            dispatch.side_effect = TimeoutError("reply lost")
            with self.assertRaises(TimeoutError):
                pc._default_sim_rpc_call("plecs.simulate", ["temporary_fixture"])
            dispatch.assert_called_once()
            fallback.assert_not_called()

    def test_cleanup_retains_new_files_and_changed_model(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve()
            model = path / "fixture.plecs"
            model.write_bytes(b"owned")
            info = {"target_copy": str(model), "temp_model_name": "fixture",
                    "copy_sha256": hashlib.sha256(model.read_bytes()).hexdigest()}
            model.write_bytes(b"edited")
            self.assertFalse(pc._temp_cleanup(path, info)["removed"])
            self.assertEqual(model.read_bytes(), b"edited")
            model.write_bytes(b"owned")
            unrelated = path / "unrelated.txt"
            unrelated.write_text("retain", encoding="utf8")
            self.assertFalse(pc._temp_cleanup(path, info)["removed"])
            self.assertEqual(unrelated.read_text("utf8"), "retain")
            self.assertEqual(model.read_bytes(), b"owned")


class ThermalFeedbackTests(unittest.TestCase):
    def setUp(self):
        # Illustrative closed-form fixture, not measured material properties.
        self.project = {
            "design_schema": "PM-V1-R2", "ambient_c": 20,
            "winding": {"sigma_s_m": 58e6}, "core": {"temperature_c": 20},
            "thermal": {"rth_core_ambient_k_per_w": 5, "rth_winding_ambient_k_per_w": 10,
                        "rth_via_ambient_k_per_w": 15,
                        "core_loss_temperature_model": {"type": "linear", "t_ref_c": 20, "slope_per_k": .01,
                                                         "temperature_range_c": [10, 100], "source": "test only"}},
        }
        self.loss = {"p_cu_w": 2, "p_core_w": 3, "p_via_w": .5, "copper_temperature_c": 20}

    def test_closed_form_fixed_point_and_domain_failure(self):
        def recalc(project, op):
            return {"ok": True, "p_cu_w": 2 * (1 + .00393 * (op["copper_temperature_c"] - 20))}

        with patch("planarmag.studio.loss_analyzer.analyze_losses", side_effect=recalc):
            thermal = analyze_thermal(self.project, loss_result=self.loss)
            result = thermal["result"]
            self.assertTrue(result["converged"])
            self.assertEqual(result["coupling_method"], "reanalyze_losses")
            self.assertAlmostEqual(result["p_core_w"], 3 / (1 - 3 * 5 * .01), delta=1e-4)
            self.assertAlmostEqual(result["p_cu_w"], 2 / (1 - 2 * 10 * .00393), delta=1e-4)
            self.assertAlmostEqual(result["p_via_w"], .5 / (1 - .5 * 15 * .00393), delta=1e-4)
            self.assertLess(abs(result["energy_residual_w"]), 1e-8)
            self.project["thermal"]["core_loss_temperature_model"]["temperature_range_c"] = [10, 30]
            failure = wf.electrothermal(self.project, self.loss)
            self.assertFalse(failure["ok"])
            self.assertIn("outside temperature_range_c", str(failure["iterations"]))

    def test_missing_thermal_inputs_and_geometry_failure(self):
        self.assertIsNone(wf.electrothermal({"ambient_c": 20}, self.loss)["result"])
        with patch("planarmag.studio.loss_analyzer.analyze_losses", side_effect=ValueError("bad geometry")), \
             patch("planarmag.studio.design_theory.calculate_all") as fallback:
            result = analyze_thermal(self.project)
            fallback.assert_not_called()
            self.assertEqual(result["status"], "UNVERIFIED")
            self.assertIsNone(result["result"])

    def test_geometry_and_material_temperature_reanalysis(self):
        from planarmag.studio.design_state import resolve_design
        from planarmag.studio.loss_analyzer import analyze_losses

        project = json.loads((ROOT / "projects/V1-STUDIO-DEMO/project.json").read_text("utf8"))
        project["vias"].update(primary_count=6, count=24)
        project["core"].update(record_id="ferroxcube_3c95_row18", b_pk_t=0.10, allow_extrapolation=True)
        project["thermal"].update(rth_core_ambient_k_per_w=5, rth_winding_ambient_k_per_w=10,
                                  rth_via_ambient_k_per_w=15, explicit_thermal_inputs=True)
        p = resolve_design(project)["project"]
        loss = analyze_losses(p)
        thermal = analyze_thermal(p, loss_result=loss)
        self.assertEqual(thermal["status"], "UNVERIFIED")
        self.assertIn("extrapolated", str(thermal["missing"]))
        result = thermal["result"]
        self.assertTrue(result["converged"])
        self.assertNotEqual(result["efficiency_hint"]["status"], "VALID")
        self.assertEqual(result["core_loss_temperature_model"]["source"], "ferroxcube_3c95_row18")
        # Independent formula from the project's 3C95 row 18, using the final node temperature.
        temperature = result["node_temperatures_c"]["core"]
        factor = 6.05769230769231e-5 * temperature**2 - 0.0126 * temperature + 1.65423076923077
        density = 0.00747061809845703 * 200000**1.955 * 0.1**3.07 * factor
        self.assertAlmostEqual(result["p_core_w"], density * p["core"]["ve_m3"], delta=1e-5)
        copper = analyze_losses(p, {"copper_temperature_c": result["node_temperatures_c"]["winding"]})
        self.assertAlmostEqual(result["p_cu_w"], copper["summary"]["p_cu_w"], delta=1e-5)
        automatic = analyze_thermal(p)
        self.assertAlmostEqual(result["p_core_w"], automatic["result"]["p_core_w"])
        stale = copy.deepcopy(p)
        stale["core"]["b_pk_t"] = .12
        with self.assertRaisesRegex(ValueError, "Stale core loss"):
            analyze_thermal(stale, loss_result=loss)
        stale = copy.deepcopy(p)
        stale["winding"]["primary_current_rms_a"] *= 1.1
        rejected = analyze_thermal(stale, loss_result=loss)
        self.assertFalse(rejected["ok"])
        self.assertIn("Stale geometry loss", str(rejected["iterations"]))

    def test_feedback_honors_explicit_core_node(self):
        self.project["thermal"]["loss_nodes"] = {"p_core_w": "via"}
        self.project["thermal"]["rth_via_ambient_k_per_w"] = 5
        self.loss["p_via_w"] = 0
        with patch("planarmag.studio.loss_analyzer.analyze_losses", return_value={"ok": True, "p_cu_w": 2}):
            result = analyze_thermal(self.project, loss_result=self.loss)["result"]
        self.assertAlmostEqual(result["p_core_w"], 3 / (1 - 3 * 5 * .01), delta=1e-4)


if __name__ == "__main__":
    unittest.main()
