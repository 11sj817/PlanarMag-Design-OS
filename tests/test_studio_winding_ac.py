"""Offline regression checks for signed, paired, geometry-bound winding sections."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from planarmag.studio import design_state, femm_runner, winding_ac


def demo():
    return json.loads((ROOT / "projects/V1-STUDIO-DEMO/project.json").read_text("utf-8"))


class WindingSectionTests(unittest.TestCase):
    def test_candidate_preserves_actual_turns_signs_widths_and_rms(self):
        for sequence, np, ns in [("SPPS", 4, 1), ("PSPS", 8, 2)]:
            project = demo()
            project["winding"].update(layer_sequence=sequence, primary_turns=np, secondary_turns=ns)
            project["winding"].pop("layer_currents_a")
            project["winding"].pop("current_direction")
            design = design_state.resolve_design(project)
            case = femm_runner.list_femm_cases(design["project"], {"kinds": ["ac"]})[0]
            layers = case["layer_stack"]
            self.assertEqual(case["input_hash"], winding_ac.build_winding_case(design)["input_hash"])
            self.assertTrue(case["live_supported"])
            self.assertFalse(case["may_enter_l2_dc_training"])
            self.assertEqual(case["ac"]["geometry_hash"], design["geometry_hash"])
            self.assertEqual("".join(row["side"] for row in layers), sequence)
            self.assertEqual(sum(row["turns"] for row in layers), np + 2 * ns)
            self.assertGreater(len({row["width_m"] for row in layers}), 1)
            for row, pcb in zip(layers, design["geometry"]["layers"], strict=True):
                self.assertEqual(row["width_m"], pcb["track_width_m"])
                self.assertEqual(row["z_m"], pcb["z_m"])
                self.assertEqual(row["turns"], pcb["turns"])
                self.assertAlmostEqual(sum(t["length_m"] for t in row["turns_data"]), row["length_m"])
                self.assertAlmostEqual(row["current_peak_a"], math.sqrt(2) * (2.17 if row["side"] == "P" else -8.333 / 2))

    def test_dry_runs_match_hash_and_do_not_create_directories(self):
        design = design_state.resolve_design(demo())
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "dry"
            result = winding_ac.run_winding_ac(design, target)
            self.assertEqual(result["status"], "DRY_RUN")
            self.assertFalse(result["solver_invoked"])
            self.assertFalse(result["eligible_for_rerank"])
            self.assertIsNone(result["copper_loss_w"])
            self.assertFalse(target.exists())
        hot = demo()
        hot["winding"]["copper_temperature_c"] = 90.0
        hot_case = winding_ac.build_winding_case(design_state.resolve_design(hot))
        self.assertNotEqual(hot_case["input_hash"], result["input_hash"])
        self.assertAlmostEqual(hot_case["ac"]["rho_ohm_m"] * 58e6, 1 + 70 * 0.00393)

    def test_missing_currents_no_longer_turn_into_one_amp(self):
        project = demo()
        del project["winding"]["layer_currents_a"]
        with self.assertRaisesRegex(ValueError, "missing RMS current"):
            femm_runner.list_femm_cases(project, {"kinds": ["ac"], "ac_mode": "stack"})
        with self.assertRaisesRegex(ValueError, "current_rms_a"):
            femm_runner.list_femm_cases(project, {"kinds": ["ac"], "layers": [{"width_m": .002, "thickness_m": .0001}]})

    def test_stale_or_invalid_inputs_block_before_launch(self):
        design = design_state.resolve_design(demo())
        with tempfile.TemporaryDirectory() as tmp, patch.object(femm_runner, "preflight_femm") as pf:
            for key, value in [("width_m", 0.01), ("direction", 1), ("current_rms_a", None), ("length_m", 12)]:
                invalid = copy.deepcopy(design)
                invalid["layers"][0][key] = value
                result = winding_ac.run_winding_ac(invalid, tmp, execute=True)
                self.assertEqual(result["status"], "BLOCKED")
                self.assertFalse(result["eligible_for_rerank"])
                self.assertTrue(Path(result["artifact"]["json"]).is_file())
            pf.assert_not_called()
        design["geometry"]["layers"][0]["z_m"] += 0.001
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            winding_ac.build_winding_case(design)

    def test_reject_tampered_return_and_mesh_thresholds(self):
        case = winding_ac.build_winding_case(design_state.resolve_design(demo()))
        with self.assertRaisesRegex(ValueError, "both coarse and fine"):
            winding_ac.validate_readback(case, [])
        invalid = copy.deepcopy(case)
        invalid["ac"]["limits"]["mesh_loss_rel"] = 0.99
        with self.assertRaisesRegex(ValueError, "thresholds"):
            femm_runner.validate_case(invalid)
        invalid = copy.deepcopy(case)
        invalid["ac"]["layers"][0]["current_peak_a"] = 1
        with self.assertRaisesRegex(ValueError, "peak"):
            femm_runner.validate_case(invalid)
        invalid = copy.deepcopy(case)
        invalid["ac"]["layers"][0]["turns_data"][0]["radius_m"] = 1e-6
        with self.assertRaisesRegex(ValueError, "overlapping"):
            femm_runner.validate_case(invalid)


    def test_routed_trace_and_fingerprints_follow_c4(self):
        project = demo()
        project["routing"] = "winding_board"
        project["geometry"] = {"post_clearance_m": 0.00055, "edge_clearance_m": 0.00055}
        for field in ("ae_m2", "aw_m2"):
            project["core"][field] *= 0.8 ** 2
        project["winding"]["foil_thickness_m"] = 140e-6
        hashes = set()
        for count in (5, 6):
            project["vias"].update(primary_count=count, count=24)
            design = design_state.resolve_design(project)
            case = winding_ac.build_winding_case(design)
            hashes.add(case["input_hash"])
            self.assertEqual(case["ac"]["layout_hash"], design["layout_hash"])
            for layer, route in zip(case["layer_stack"], design["layout"]["layers"], strict=True):
                self.assertEqual(layer["length_m"], route["length_m"])
                self.assertAlmostEqual(sum(t["length_m"] for t in layer["turns_data"]), route["length_m"])
            design["layout"]["layers"][0]["length_m"] *= 1.05
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                winding_ac.build_winding_case(design)
        self.assertEqual(len(hashes), 2)

    def test_occupied_and_timed_out_workers_are_ineligible(self):
        design = design_state.resolve_design(demo())
        env = {"processes": {"available": True, "femm_running": True}, "femm_executable": {},
               "lock": {"exists": False}}
        preflight = {"ok": True, "diagnostics": ["occupied FEMM"], "environment": env}
        with tempfile.TemporaryDirectory() as tmp, patch.object(femm_runner, "preflight_femm", return_value=preflight), \
                patch.object(winding_ac.subprocess, "Popen") as launch:
            busy = winding_ac.run_winding_ac(design, tmp, execute=True, temp_root=tmp)
            launch.assert_not_called()
            self.assertEqual(busy["status"], "BLOCKED")
            self.assertFalse(busy["eligible_for_rerank"])
            env["processes"]["femm_running"] = False
            launch.return_value.pid = 100
            launch.return_value.wait.side_effect = winding_ac.subprocess.TimeoutExpired("offline test", 1)
            timeout = winding_ac.run_winding_ac(design, tmp, execute=True, temp_root=tmp)
            self.assertEqual(timeout["status"], "FAILED")
            self.assertEqual(timeout["worker_state"], "IN_FLIGHT_OR_UNKNOWN")
            self.assertFalse(timeout["eligible_for_rerank"])
            self.assertIsNone(timeout["copper_loss_w"])
            launch.return_value.kill.assert_not_called()


def _native_mesh(folder, case, raw):
    """Integrate linear triangles directly from .ans, independent of pyFEMM."""
    name = raw["name"]
    source = (folder / f"{name}.fem").read_text("ascii").strip()
    header, data = (folder / f"{name}.ans").read_text("ascii").split("[Solution]")
    if header.strip() != source:
        raise ValueError("FEMM solution and model headers differ")

    def field(key):
        return re.search(re.escape(key) + r"\s*=\s*(\S+)", source)[1]

    if field("[ProblemType]") != "planar" or field("[LengthUnits]") != "millimeters":
        raise ValueError("unexpected FEMM model or units")
    freq = float(field("[Frequency]"))
    depth = float(field("[Depth]")) / 1000
    sigma = float(field("<Sigma>")) * 1e6
    if not (math.isclose(freq, case["frequency_hz"]) and depth == 1 and math.isclose(sigma * case["ac"]["rho_ohm_m"], 1)):
        raise ValueError("native frequency, depth or conductivity mismatch")
    applied = [float(v) for v in re.findall(r"<TotalAmps_re>\s*=\s*(\S+)", source)]
    rows = source.split("[NumBlockLabels]")[1].splitlines()[1:]
    labels = [[float(v) for v in row.split()] for row in rows]
    if len(labels) != 1 + 2 * len(applied):
        raise ValueError("expected two copper blocks for each series circuit")
    lines = iter(data.strip().splitlines())
    n = int(next(lines))
    nodes = []
    for _ in range(n):
        x, y, real_a, imag_a, *_ = map(float, next(lines).split())
        nodes.append((x / 1000, y / 1000, complex(real_a, imag_a)))
    elements = int(next(lines))
    if n != raw["nodes"] or elements != raw["elements"]:
        raise ValueError("native mesh size mismatch")
    triangles = []
    for _ in range(elements):
        a, b, c, k, *_ = map(int, next(lines).split())
        if k:  # Label 0 is air.
            triangles.append((a, b, c, k))
    if int(next(lines)) != len(labels):
        raise ValueError("unexpected block voltage gradient count")
    gradients = []
    for i in range(len(labels)):
        kind, real, imag = map(float, next(lines).split())
        if i and kind != 0:
            raise ValueError("expected solid conductor voltage gradients")
        gradients.append(complex(real, imag))
    currents = [0j] * len(labels)
    losses = [0.0] * len(labels)
    areas = [0.0] * len(labels)
    for a, b, c, k in triangles:
        x0, y0, a0 = nodes[a]
        x1, y1, a1 = nodes[b]
        x2, y2, a2 = nodes[c]
        area = abs((x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)) / 2
        areas[k] += area
        j0, j1, j2 = [-sigma * (gradients[k] + 2j * math.pi * freq * u) for u in (a0, a1, a2)]
        currents[k] += area * (j0 + j1 + j2) / 3
        # Exact integral of |J|² over a linear triangle, with 1/2 for peak phasors.
        square = abs(j0 + j1 + j2) ** 2 + abs(j0) ** 2 + abs(j1) ** 2 + abs(j2) ** 2
        losses[k] += area * depth * square / (24 * sigma)
    k = 1
    worst_i = worst_p = worst_area = 0.0
    total_ac = total_dc = port = 0.0
    for layer in case["ac"]["layers"]:
        rms = layer["current_rms_a"] * layer["current_sign"]
        for turn in layer["turns_data"]:
            current = applied[(k - 1) // 2]
            if not math.isclose(current, rms * math.sqrt(2)):
                raise ValueError("native circuit excitation disagrees with signed RMS")
            voltage = (gradients[k + 1] - gradients[k]) * depth
            port += 0.5 * voltage.real * current
            for j in (k, k + 1):
                label = labels[j]
                if label[2] != 1 or label[4] != (k + 1) // 2 or label[7] != (1 if j == k else -1):
                    raise ValueError("unexpected material, circuit binding or winding direction")
                if not math.isclose(label[3] * 1e-3, raw["mesh_m"]):
                    raise ValueError("copper mesh size mismatch")
                block = raw["turns"][(k - 1) // 2]["blocks"][j - k]
                worst_p = max(worst_p, abs(losses[j] / block["power_w"] - 1))
                worst_i = max(worst_i, abs(currents[j] / (label[7] * current) - 1))
                worst_area = max(worst_area, abs(areas[j] / (layer["thickness_m"] * layer["width_m"]) - 1))
                total_ac += losses[j] * turn["length_m"] / (2 * depth)
                total_dc += rms ** 2 / (areas[j] * sigma) * turn["length_m"] / 2
            k += 2
    if k != len(labels):
        raise ValueError("unused native conductor blocks")
    errors = dict(current_rel=worst_i, power_rel=abs(port / sum(losses) - 1), block_power_rel=worst_p,
                  area_rel=worst_area, projected_loss_rel=abs(total_ac / raw["copper_loss_w"] - 1),
                  dc_rel=abs(total_dc / raw["dc_loss_w"] - 1))
    if not all(0 <= error <= 1e-5 for error in errors.values()):
        raise ValueError(f"independent native readback failed: {errors}")
    return dict(name=name, nodes=n, elements=elements, dc_w=total_dc, ac_w=total_ac,
                port_power_w=port, section_loss_w=sum(losses), **errors)


def replay_native(result_path):
    """Offline audit of one portable result folder, without launching a solver."""
    folder = result_path.parent / "native"
    result = json.loads(result_path.read_text("utf-8"))
    manifest = {entry["path"]: entry for entry in result["raw_files"]}
    for name in ("case.json", "coarse.fem", "coarse.ans", "coarse.json", "fine.fem", "fine.ans", "fine.json"):
        payload = (folder / name).read_bytes()
        if len(payload) != manifest[name]["bytes"] or hashlib.sha256(payload).hexdigest() != manifest[name]["sha256"]:
            raise ValueError(f"native file digest mismatch: {name}")
    case = json.loads((folder / "case.json").read_text("utf-8"))
    if case != result["case_spec"] or case["input_hash"] != result["input_hash"]:
        raise ValueError("input record differs from the executed case")
    meshes = [json.loads((folder / f"{name}.json").read_text("utf-8")) for name in ("coarse", "fine")]
    checks = winding_ac.validate_readback(case, meshes)
    if meshes != result["meshes"] or checks != result["validation"] or not checks["passed"]:
        raise ValueError("mesh data or qualification mismatch")
    if result["status"] != "VERIFIED_LIVE_AC" or not result["eligible_for_rerank"]:
        raise ValueError("result did not qualify")
    if any(result[key] != meshes[1][key] for key in ("copper_loss_w", "dc_loss_w")):
        raise ValueError("summary and fine mesh losses differ")
    return dict(status="VERIFIED_LIVE_AC", input_hash=case["input_hash"], geometry_hash=case["ac"]["geometry_hash"],
                raw_relative_dir="native", raw_files=list(manifest.values()),
                meshes=[_native_mesh(folder, case, mesh) for mesh in meshes], validation=checks,
                result_sha256=hashlib.sha256(result_path.read_bytes()).hexdigest())


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--replay":
        print(json.dumps(replay_native(Path(sys.argv[2])), indent=2, allow_nan=False))
    else:
        unittest.main()
