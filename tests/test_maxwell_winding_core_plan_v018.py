"""Offline / read-only tests for the V0.1.8 Maxwell 3D winding/core staged PLAN.

Pure offline: no AEDT session, no ``ansys`` / ``pyaedt`` import, no solver call, no
fabricated results.  Tests cover:

* artifact schema, all-``executed=False`` flags, all gates un-evaluated, stage A-D
  coverage, budget model, pre-registered gates, host-path hygiene and read-only
  evidence hashes;
* pure Stage A/B/C/D specification objects (geometry/boundary checks, port table,
  current conservation / KCL / ampere-turn balance, core clearance, thermal
  requirements with no temperature claim);
* offline safety: default CLI writes nothing, ``--write-artifacts`` to a temporary
  outdir writes only the two artifact files, no ansys/pyaedt import, existing
  artifacts and databases are untouched.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.abc
import importlib.util
import json
import math
import re
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.solvers.maxwell import winding_core_plan_v018 as spec  # noqa: E402
from planarmag.solvers.maxwell.via3d_runner import Via3DConfig  # noqa: E402

SCRIPT = ROOT / "scripts" / "plan_maxwell_winding_core_v018.py"
HELPER = ROOT / "src" / "planarmag" / "solvers" / "maxwell" / "winding_core_plan_v018.py"
ARTIFACT_JSON = ROOT / "artifacts" / spec.ARTIFACT_FILENAME
ARTIFACT_MD = ROOT / "artifacts" / spec.MARKDOWN_FILENAME

_SCRIPT_SPEC = importlib.util.spec_from_file_location("plan_maxwell_winding_core_v018_under_test", SCRIPT)
assert _SCRIPT_SPEC is not None and _SCRIPT_SPEC.loader is not None
plan_script = importlib.util.module_from_spec(_SCRIPT_SPEC)
sys.modules[_SCRIPT_SPEC.name] = plan_script
_SCRIPT_SPEC.loader.exec_module(plan_script)

HOST_PATH_RE = re.compile(r"[A-Za-z]:[\\/]|\\\\Users\\\\|/Users/|/home/|19863|AppData", re.IGNORECASE)
IMPORT_ANSYS_RE = re.compile(r"^\s*(?:import|from)\s+(?:ansys|pyaedt)\b", re.MULTILINE)

PROTECTED_ARTIFACT_RELPATHS = (
    "artifacts/maxwell_via3d/via3d_live_summary.json",
    "artifacts/maxwell_via3d_validation/via3d_validation_summary.json",
    "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json",
    "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json",
    "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json",
    "artifacts/maxwell_via_anchor_plan_v016.json",
    "artifacts/maxwell_planar3d_plan.json",
    "artifacts/DELIVERY_MANIFEST.json",
    "artifacts/V0_1_RUN_REPORT.md",
    "artifacts/test_log.txt",
)

#: Approved temporary root on this workstation; fall back to the OS temp dir on CI.
PREFERRED_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\v018_winding_plan_tmp")

NAN = float("nan")
INF = float("inf")


def _temp_base() -> Path:
    base = PREFERRED_TEMP_ROOT if PREFERRED_TEMP_ROOT.parent.exists() or PREFERRED_TEMP_ROOT.exists() else Path(tempfile.gettempdir())
    base.mkdir(parents=True, exist_ok=True)
    return base


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _snapshot_protected() -> dict:
    files = {}
    for rel in PROTECTED_ARTIFACT_RELPATHS:
        path = ROOT / rel
        if path.is_file():
            files[rel] = [path.stat().st_size, _sha256_file(path)]
    artifacts_listing = sorted(p.name for p in (ROOT / "artifacts").iterdir())
    databases = sorted(
        (str(p.relative_to(ROOT)), p.stat().st_size)
        for p in (ROOT / "databases").rglob("*")
        if p.is_file()
    ) if (ROOT / "databases").is_dir() else []
    return {"files": files, "artifacts_listing": artifacts_listing, "databases": databases}


class PlanAssertMixin:
    def assertAllExecutedFalse(self, value, path="$"):  # noqa: N802 - unittest style
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "executed":
                    self.assertIs(item, False, f"{path}.{key} must be False")
                self.assertAllExecutedFalse(item, f"{path}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                self.assertAllExecutedFalse(item, f"{path}[{index}]")

    def assertNoHostPaths(self, text, label="text"):  # noqa: N802 - unittest style
        match = HOST_PATH_RE.search(text)
        self.assertIsNone(match, f"{label} contains forbidden host-path pattern {match.group(0) if match else None!r}")

    def assertRaisesValueError(self, exc_type, fn, *args, **kwargs):  # noqa: N802
        with self.assertRaises(exc_type, msg=f"expected {exc_type.__name__} for args={args!r} kwargs={kwargs!r}"):
            fn(*args, **kwargs)


def _load_artifact() -> dict:
    return json.loads(ARTIFACT_JSON.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. Artifact schema, flags, hygiene, read-only evidence
# ---------------------------------------------------------------------------
class TestArtifactSchemaAndFlags(PlanAssertMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.artifact = _load_artifact()
        cls.json_text = ARTIFACT_JSON.read_text(encoding="utf-8")
        cls.md_text = ARTIFACT_MD.read_text(encoding="utf-8")
        cls.stages = {stage["stage_id"]: stage for stage in cls.artifact["stages"]}

    def test_artifact_files_exist_and_are_compact(self):
        self.assertTrue(ARTIFACT_JSON.is_file())
        self.assertTrue(ARTIFACT_MD.is_file())
        self.assertLessEqual(ARTIFACT_JSON.stat().st_size, spec.ARTIFACT_SIZE_LIMIT_BYTES)
        self.assertEqual(spec.ARTIFACT_SIZE_LIMIT_BYTES, 150 * 1024)
        self.assertLessEqual(ARTIFACT_JSON.stat().st_size, 150 * 1024)
        self.assertGreater(len(self.md_text), 5000)
        self.assertLess(len(self.md_text.encode("utf-8")), 150 * 1024)
        # strict JSON (no NaN/Infinity) round trip
        round_tripped = json.loads(json.dumps(self.artifact, allow_nan=False))
        self.assertEqual(round_tripped, self.artifact)

    def test_top_level_schema_and_no_result_flags(self):
        a = self.artifact
        self.assertEqual(a["schema_version"], spec.ARTIFACT_SCHEMA_VERSION)
        self.assertEqual(a["stage_plan_schema_version"], spec.PLAN_SCHEMA_VERSION)
        self.assertEqual(a["artifact_kind"], "offline_dry_run_plan_only")
        self.assertEqual(a["artifact_filename"], spec.ARTIFACT_FILENAME)
        self.assertEqual(a["markdown_filename"], spec.MARKDOWN_FILENAME)
        self.assertEqual(a["artifact_size_limit_bytes"], spec.ARTIFACT_SIZE_LIMIT_BYTES)
        self.assertEqual(a["campaign_label"], "V0.1.8")
        self.assertEqual(a["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
        self.assertIs(a["plan_only"], True)
        self.assertIs(a["executed"], False)
        self.assertIs(a["solve_included_in_plan"], False)
        self.assertIs(a["solve_executed"], False)
        self.assertIs(a["verified_live"], False)
        self.assertIs(a["is_solver_result"], False)
        self.assertIs(a["design_release_usable"], False)
        self.assertEqual(a["new_live_solver_runs"], 0)
        self.assertEqual(a["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(a["generator"], "scripts/plan_maxwell_winding_core_v018.py")
        self.assertIn("NO new Maxwell/AEDT solve", a["no_new_solver_statement"])
        self.assertTrue(a["generated_at_utc"])
        self.assertIsInstance(a["existing_evidence"], dict)
        self.assertIsInstance(a["budget_method"], dict)
        self.assertIsInstance(a["geometry_port_specs"], dict)

    def test_every_executed_flag_is_false_and_every_gate_unevaluated(self):
        a = self.artifact
        self.assertAllExecutedFalse(a)
        ok, problems = plan_script._all_executed_false(a)
        self.assertTrue(ok, problems[:5])
        self.assertGreater(plan_script._count_executed_flags(a), 50)
        self.assertEqual(a["plan_summary"]["evaluated_gates"], 0)
        self.assertEqual(a["plan_summary"]["gate_count"], 32)
        gates = [gate for stage in a["stages"] for gate in stage["acceptance_gates"]]
        self.assertEqual(len(gates), 32)
        for gate in gates:
            self.assertIs(gate["evaluated"], False, gate["gate_id"])
            self.assertIsNone(gate["passed"], gate["gate_id"])
            self.assertEqual(gate["status"], "NOT_EVALUATED_PLAN_ONLY", gate["gate_id"])

    def test_no_absolute_host_paths_in_json_or_markdown(self):
        self.assertNoHostPaths(self.json_text, "artifact JSON")
        self.assertNoHostPaths(self.md_text, "artifact Markdown")
        self.assertNotIn("C:\\\\", self.json_text)
        self.assertNotIn("D:\\\\", self.json_text)

    def test_existing_evidence_hashes_match_disk_and_paths_are_relative(self):
        evidence = self.artifact["existing_evidence"]
        files = evidence["files"]
        self.assertGreaterEqual(len(files), 7)
        for key, entry in files.items():
            relpath = entry["relpath"]
            self.assertFalse(Path(relpath).is_absolute(), key)
            self.assertNotRegex(relpath, r"^[A-Za-z]:")
            path = ROOT / relpath
            self.assertTrue(entry["exists"], key)
            self.assertTrue(path.is_file(), key)
            raw = path.read_bytes()
            lf = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            self.assertEqual(entry["size_bytes"], len(lf), key)
            self.assertEqual(entry["sha256"], hashlib.sha256(lf).hexdigest(), key)
            self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")

    def test_quoted_history_keeps_historical_statuses_and_plan_only_flags(self):
        history = self.artifact["existing_evidence"]["quoted_history"]
        self.assertEqual(history["v014_100khz_coarse"]["status"], "UNVERIFIED_LIVE")
        self.assertAlmostEqual(history["v014_100khz_coarse"]["r_ac_mohm"], 2.416328138, places=9)
        self.assertEqual(history["v016_complete"]["status"], "VERIFIED_LIVE_BENCHMARK")
        self.assertAlmostEqual(history["v016_complete"]["cases"]["100k_fine"]["r_ac_mohm"], 2.415683894, places=9)
        self.assertEqual(history["v016_complete"]["cases"]["400k_coarse"]["total_mesh_elements"], 179100)
        self.assertEqual(history["v016_complete"]["cases"]["100k_fine"]["total_mesh_elements"], 303938)
        self.assertEqual(history["v016_complete"]["cases"]["400k_fine"]["total_mesh_elements"], 303941)
        self.assertEqual(history["v017_lowfreq"]["status"], "UNVERIFIED_LIVE")
        self.assertIs(history["v017_lowfreq"]["is_certified_rdc"], False)
        self.assertIs(history["v017_lowfreq"]["verified_live"], False)
        self.assertAlmostEqual(history["v017_lowfreq"]["anchor_100hz"]["r_ac_mohm"], 2.386988992, places=9)
        self.assertIs(history["v016_anchor_plan"]["all_executed_flags_false"], True)
        self.assertEqual(history["v016_anchor_plan"]["evaluated_gates"], 0)
        self.assertIs(history["planar3d_dry_run"]["all_executed_flags_false"], True)
        self.assertIs(history["planar3d_dry_run"]["solve_executed"], False)

    def test_markdown_states_plan_only_and_lists_all_stages(self):
        md = self.md_text
        for stage_id in ("A", "B", "C", "D"):
            self.assertIn(f"### Stage {stage_id} -", md)
        self.assertIn("NOT_RELEASED", md)
        self.assertIn("UNVERIFIED_DRY_RUN_NOT_EXECUTED", md)
        self.assertIn("NOT_EVALUATED_PLAN_ONLY", md)
        self.assertIn("no maxwell solve was run", md.lower())
        self.assertIn("179100", md)
        self.assertIn("303940", md)
        self.assertIn("antipad_reference_plane", md)
        self.assertIn("Magnetic Transient", md)
        self.assertIn("thermal requirements plan only", md.lower())

    def test_validate_artifact_accepts_real_artifact_and_rejects_tampering(self):
        self.assertEqual(plan_script.validate_artifact(self.artifact), [])
        tamper_exec = copy.deepcopy(self.artifact)
        tamper_exec["stages"][0]["executed"] = True
        self.assertTrue(any("executed" in err for err in plan_script.validate_artifact(tamper_exec)))

        tamper_release = copy.deepcopy(self.artifact)
        tamper_release["hardware_release_status"] = "RELEASED"
        self.assertTrue(plan_script.validate_artifact(tamper_release))

        tamper_gate = copy.deepcopy(self.artifact)
        tamper_gate["stages"][1]["acceptance_gates"][0]["evaluated"] = True
        tamper_gate["stages"][1]["acceptance_gates"][0]["passed"] = True
        errors = plan_script.validate_artifact(tamper_gate)
        self.assertTrue(any("evaluated" in err for err in errors))
        self.assertTrue(any("passed" in err for err in errors))

        tamper_host = copy.deepcopy(self.artifact)
        tamper_host["limitations"].append(r"C:\Users\someone\secret.aedt")
        self.assertTrue(any("host path" in err for err in plan_script.validate_artifact(tamper_host)))

        tamper_stage_d = copy.deepcopy(self.artifact)
        tamper_stage_d["stages"][3]["claim_flags"]["thermal_fea_executed"] = True
        self.assertTrue(plan_script.validate_artifact(tamper_stage_d))

        tamper_stage_order = copy.deepcopy(self.artifact)
        tamper_stage_order["stages"] = list(reversed(tamper_stage_order["stages"]))
        self.assertTrue(plan_script.validate_artifact(tamper_stage_order))


# ---------------------------------------------------------------------------
# 2. Stage coverage
# ---------------------------------------------------------------------------
class TestStageCoverage(PlanAssertMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.artifact = _load_artifact()
        cls.stages = {stage["stage_id"]: stage for stage in cls.artifact["stages"]}

    def test_four_stages_in_order_with_required_sections(self):
        self.assertEqual([stage["stage_id"] for stage in self.artifact["stages"]], ["A", "B", "C", "D"])
        required_keys = (
            "stage_id",
            "title",
            "status",
            "executed",
            "geometry_parameter_draft",
            "symmetry_and_simplifications",
            "planned_cases",
            "mesh_budget",
            "memory_budget",
            "time_budget",
            "required_exports",
            "acceptance_gates",
            "api_unverified_items",
        )
        for stage_id, stage in self.stages.items():
            for key in required_keys:
                self.assertIn(key, stage, f"stage {stage_id} missing {key}")
            self.assertEqual(stage["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
            self.assertIs(stage["executed"], False)
            self.assertTrue(stage["symmetry_and_simplifications"]["items"], stage_id)
            self.assertTrue(stage["required_exports"], stage_id)
            self.assertTrue(stage["api_unverified_items"], stage_id)
            self.assertIsInstance(stage["planned_cases"], list)

    def test_stage_a_covers_pads_and_antipad(self):
        stage = self.stages["A"]
        self.assertEqual(stage["solver_solution_types"], ["EddyCurrent"])
        geometry = stage["geometry_parameter_draft"]
        summary = geometry["spec_summary_mm"]
        self.assertEqual(summary["pad_diameter_mm"], 0.8)
        self.assertEqual(summary["pad_thickness_mm"], 0.035)
        self.assertEqual(summary["pad_placement"], "outer_face_land")
        self.assertEqual(geometry["capture_pad_count"], 4)
        plane = summary["antipad_plane"]
        self.assertEqual(plane["object_name"], "antipad_reference_plane")
        self.assertIs(plane["floating_conductor"], True)
        self.assertIs(plane["terminated"], False)
        self.assertIs(plane["current_terminal_assigned"], False)
        self.assertEqual(plane["antipad_diameter_mm"], 0.7)
        self.assertEqual(plane["antipad_radial_clearance_mm"], 0.175)
        spec_a = self.artifact["geometry_port_specs"]["stage_a"]
        self.assertIs(spec_a["checks"]["ok"], True)
        self.assertIs(spec_a["excitation_balance"]["kcl_ok"], True)
        draft = spec_a["geometry_plan_draft"]
        self.assertIs(draft["executed"], False)
        names = [obj.get("name") for obj in draft["objects"]]
        for expected in ("top_copper", "via_0_pad_top", "via_0_pad_bottom", "via_1_pad_top", "via_1_pad_bottom", "antipad_reference_plane", "via_0_antipad_hole", "via_1_antipad_hole"):
            self.assertIn(expected, names)
        self.assertIn("antipad_reference_plane", draft["eddy_effects_assignment_suggestion"])

    def test_stage_b_covers_4_layers_multiturn_series_parallel_and_ports(self):
        stage = self.stages["B"]
        geometry = stage["geometry_parameter_draft"]
        self.assertEqual(geometry["n_layers"], 4)
        self.assertEqual(geometry["turns_per_layer"], 2)
        self.assertIn("PPSS (block)", geometry["layer_sequence_options"])
        self.assertIn("PSPS (interleaved)", geometry["layer_sequence_options"])
        self.assertEqual(geometry["effective_turns"]["series_series"], {"P": 4, "S": 4})
        self.assertEqual(geometry["effective_turns"]["series_parallel"], {"P": 4, "S": 2})
        self.assertIs(geometry["spec_checks_ok"], True)
        specs = self.artifact["geometry_port_specs"]["stage_b"]
        self.assertIn("B_interleaved_series_parallel", specs)
        parallel = specs["B_interleaved_series_parallel"]
        self.assertIs(parallel["executed"], False)
        ports = {port["port_id"]: port for port in parallel["ports"]}
        self.assertEqual(set(ports), {"PORT_P", "PORT_S"})
        self.assertEqual(ports["PORT_P"]["role"], "excitation_source")
        self.assertEqual(ports["PORT_S"]["role"], "return_sink")
        self.assertEqual(ports["PORT_P"]["effective_turns"], 4)
        self.assertEqual(ports["PORT_S"]["effective_turns"], 2)
        self.assertEqual(ports["PORT_S"]["connection"], "parallel")
        self.assertEqual(ports["PORT_S"]["n_branches"], 2)
        self.assertEqual(ports["PORT_S"]["net_port_current_into_winding_signed_a"], -20.0)
        branch_currents = [b["branch_current_rms_signed_a"] for b in ports["PORT_S"]["branches"]]
        self.assertEqual(branch_currents, [-10.0, -10.0])
        self.assertEqual(len(parallel["terminals"]), 8)
        self.assertIs(parallel["current_conservation"]["ok"], True)
        self.assertIs(parallel["boundary_conditions_ok"], True)
        self.assertIn("series_series", stage["excitation_return_definition"])
        self.assertIn("series_parallel", stage["excitation_return_definition"])
        self.assertEqual(
            stage["excitation_return_definition"]["series_series"]["secondary_return"]["ampere_turn_balance"],
            "Np*Ip + Ns*Is = 0",
        )
        planned_ids = [case["case_id"] for case in stage["planned_cases"]]
        self.assertIn("B_interleaved_sp_100k_coarse", planned_ids)
        sp_case = next(case for case in stage["planned_cases"] if case["case_id"] == "B_interleaved_sp_100k_coarse")
        self.assertEqual(sp_case["winding_connections"], ["series", "parallel"])
        self.assertEqual(sp_case["secondary_current_rms_a"], -20.0)

    def test_stage_c_covers_core_geometry_material_placeholder_and_solution_types(self):
        stage = self.stages["C"]
        geometry = stage["geometry_parameter_draft"]
        core = geometry["core_spec"]
        self.assertEqual(core["core_shape"], "planar_E_plus_E_symmetric_halves_draft")
        self.assertEqual(core["core_outer_x_mm"], 26.6)
        self.assertEqual(core["core_outer_y_mm"], 16.6)
        self.assertEqual(core["winding_clearance_mm"], 0.3)
        self.assertEqual(core["window_x_mm"], 20.6)
        self.assertEqual(core["window_y_mm"], 10.6)
        material = geometry["material_card"]
        self.assertEqual(material["status"], "NOT_FILLED_REQUIRES_QUALIFIED_VENDOR_DATASHEET_OR_MATERIAL_CARD")
        self.assertIs(material["validated_for_stage_c"], False)
        for key in ("material_name", "relative_permeability_initial", "saturation_flux_density_t", "electrical_conductivity_s_per_m", "core_loss_model", "core_loss_coefficients", "temperature_range_c", "provenance"):
            self.assertIsNone(material[key], key)
        self.assertIs(geometry["material_gate_satisfied"], False)
        applicability = self.artifact["geometry_port_specs"]["stage_c"]["solution_type_applicability"]
        self.assertEqual([item["solution_type"] for item in applicability], ["EddyCurrent", "Magnetic Transient"])
        for item in applicability:
            self.assertIs(item["executed"], False)
            self.assertTrue(item["applicable_when"])
            self.assertTrue(item["not_applicable_when"])
            self.assertIn("UNVERIFIED", item["api_status"])
        self.assertIn("transient", applicability[1]["budget_estimate_status"].lower())
        checks = self.artifact["geometry_port_specs"]["stage_c"]["checks"]
        self.assertIs(checks["ok_geometry_only"], True)
        self.assertIs(checks["material_gate_passed"], False)
        gate_ids = [gate["gate_id"] for gate in stage["acceptance_gates"]]
        for expected in ("C-MAT-01", "C-EDDY-01", "C-CORE-01", "C-BSAT-01", "C-ENERGY-01", "C-MESH-01", "C-KCL-01"):
            self.assertIn(expected, gate_ids)
        mat_gate = next(gate for gate in stage["acceptance_gates"] if gate["gate_id"] == "C-MAT-01")
        self.assertIs(mat_gate["precondition_satisfied"], False)

    def test_stage_d_is_thermal_requirements_only_with_no_claim(self):
        stage = self.stages["D"]
        self.assertEqual(stage["solver_solution_types"], [])
        self.assertEqual(stage["planned_cases"], [])
        self.assertIs(stage["budget_summary"]["applicable"], False)
        self.assertIs(stage["budget_summary"]["estimated"], False)
        self.assertIsNone(stage["budget_summary"]["estimated_total_solve_time_s"])
        self.assertIsNone(stage["budget_summary"]["estimated_memory_gate_gb"])
        self.assertIs(stage["mesh_budget"]["applicable"], False)
        self.assertIs(stage["memory_budget"]["applicable"], False)
        self.assertIs(stage["time_budget"]["applicable"], False)
        self.assertIs(stage["geometry_parameter_draft"]["applicable"], False)
        flags = stage["claim_flags"]
        for key in ("thermal_fea_executed", "thermal_solver_selected", "temperature_field_available", "temperature_rise_result_available", "thermally_qualified", "design_release_usable"):
            self.assertIs(flags[key], False, key)
        self.assertEqual(flags["hardware_release_status"], "NOT_RELEASED")
        self.assertGreaterEqual(len(stage["required_loss_inputs"]), 3)
        self.assertGreaterEqual(len(stage["required_boundary_inputs"]), 4)
        for item in [*stage["required_loss_inputs"], *stage["required_boundary_inputs"]]:
            self.assertIn(item["status"], ("NOT_COLLECTED", "NOT_DEFINED", "DEFINED_L0_RULE_ONLY"))
            self.assertIs(item["executed"], False)
        self.assertEqual(len(stage["coupling_scheme"]), 3)
        for step in stage["coupling_scheme"]:
            self.assertIs(step["executed"], False)
        self.assertIs(stage["requirements_check"]["ok"], True)
        self.assertGreaterEqual(stage["requirements_check"]["inputs_not_collected"], 8)
        for item in stage["api_unverified_items"]:
            self.assertNotIn("temperature rise of", item.lower())

    def test_cross_stage_sequence_and_plan_summary(self):
        sequence = self.artifact["cross_stage_sequence"]
        self.assertGreaterEqual(len(sequence), 5)
        for step in sequence:
            self.assertIs(step["executed"], False)
        names = " ".join(step["name"] for step in sequence)
        for token in ("Stage A", "Stage B", "Stage C", "Stage D"):
            self.assertIn(token, names)
        summary = self.artifact["plan_summary"]
        self.assertEqual(summary["stage_ids"], ["A", "B", "C", "D"])
        self.assertEqual(summary["stage_count"], 4)
        self.assertEqual(summary["planned_case_count"], 11)
        self.assertEqual(summary["required_case_count"], 6)
        self.assertEqual(summary["optional_case_count"], 5)
        self.assertEqual(summary["gate_count"], 32)
        self.assertEqual(summary["evaluated_gates"], 0)
        self.assertEqual(summary["new_live_solver_runs"], 0)
        self.assertIs(summary["spec_check_summary"]["stage_c_material_gate_passed"], False)


# ---------------------------------------------------------------------------
# 3. Budget model
# ---------------------------------------------------------------------------
class TestBudgetModelAndArtifactBudgets(PlanAssertMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.artifact = _load_artifact()
        cls.stages = {stage["stage_id"]: stage for stage in cls.artifact["stages"]}

    def test_budget_method_quotes_179k_304k_history_and_assumptions(self):
        method = self.artifact["budget_method"]
        self.assertIn("179100", method["element_scaling_rule"])
        self.assertIn("1.84", method["element_scaling_rule"])
        self.assertEqual(method["history"]["coarse"]["total_mesh_elements"], 179100)
        self.assertEqual(method["history"]["fine"]["total_mesh_elements"], 303940)
        self.assertEqual(method["history"]["coarse"]["adaptive_passes"], 2)
        self.assertEqual(method["history"]["fine"]["adaptive_passes"], 2)
        self.assertIn("10.0 GB", method["memory_rule"])
        self.assertIn("5.0", method["memory_rule"])
        self.assertIn("2.0 GB", method["memory_rule"])
        self.assertIn("Memory allocation error", method["known_risk"])
        self.assertEqual(spec.BUDGET_REFERENCE_COARSE["total_mesh_elements"], 179100)
        self.assertEqual(spec.BUDGET_REFERENCE_FINE["total_mesh_elements"], 303940)
        self.assertEqual(spec.ELEMENT_MESH_EXPONENT, 1.84)
        self.assertEqual(spec.MEMORY_GATE_MIN_GB, 5.0)
        self.assertEqual(spec.OBSERVED_ADAPTIVE_PASSES, 2)

    def test_estimate_reproduces_reference_points(self):
        coarse = spec.estimate_case_budget("ref_coarse", 1.0, 0.20e-3)
        self.assertEqual(coarse["elements_low"], 179100)
        self.assertEqual(coarse["elements_base"], 179100)
        self.assertEqual(coarse["elements_high"], 179100)
        self.assertAlmostEqual(coarse["memory_peak_gb_base"], 1.791, places=3)
        self.assertEqual(coarse["memory_gate_gb"], 5.0)  # matches the V0.1.6 5.0 GB gate
        self.assertLess(coarse["solve_s_base"], 180.0)
        self.assertGreater(coarse["solve_s_base"], 140.0)
        # observed coarse solve 131.8-144.8 s + overhead 40-61 s; base estimate should be a plausible envelope
        self.assertLess(coarse["case_elapsed_s_base"], coarse["case_elapsed_s_high"])
        fine = spec.estimate_case_budget("ref_fine", 1.0, 0.15e-3)
        self.assertLess(abs(fine["elements_base"] - 303940) / 303940.0, 0.001)
        self.assertAlmostEqual(fine["elements_base"], 304077, delta=50)
        self.assertGreater(fine["memory_gate_gb"], coarse["memory_gate_gb"])
        self.assertEqual(fine["memory_gate_gb"], round(304077 / 1e6 * 10.0 + 2.0, 3))
        self.assertIs(coarse["executed"], False)
        self.assertEqual(coarse["estimate_kind"], "planning_estimate_not_measured")

    def test_estimate_monotonicity_and_validation(self):
        base = spec.estimate_case_budget("c1", {"low": 1.0, "base": 1.5, "high": 2.0}, 0.20e-3)
        self.assertEqual(base["elements_low"], 179100)
        self.assertEqual(base["elements_base"], round(179100 * 1.5))
        self.assertEqual(base["elements_high"], round(179100 * 2.0))
        self.assertLessEqual(base["elements_low"], base["elements_base"])
        self.assertLessEqual(base["elements_base"], base["elements_high"])
        self.assertLessEqual(base["memory_peak_gb_low"], base["memory_peak_gb_base"])
        self.assertLessEqual(base["memory_peak_gb_base"], base["memory_peak_gb_high"])
        self.assertGreaterEqual(base["memory_gate_gb"], base["memory_peak_gb_base"] + 2.0 - 1e-9)
        self.assertGreaterEqual(base["recommended_case_timebox_s"], base["case_elapsed_s_high"])
        self.assertEqual(base["recommended_case_timebox_s"] % 300, 0)
        finer = spec.estimate_case_budget("c2", {"low": 1.0, "base": 1.5, "high": 2.0}, 0.15e-3)
        self.assertGreater(finer["elements_base"], base["elements_base"])
        self.assertGreater(finer["solve_s_base"], base["solve_s_base"])
        slower = spec.estimate_case_budget("c3", 1.5, 0.20e-3, max_passes=12)
        self.assertGreater(slower["solve_s_worst_case_max_passes_base"], slower["solve_s_base"] * 5.0)
        with self.assertRaises(ValueError):
            spec.estimate_case_budget("bad", 1.0, 0.20e-3, max_passes=0)
        with self.assertRaises(ValueError):
            spec.estimate_case_budget("bad", {"low": 2.0, "base": 1.0, "high": 3.0}, 0.20e-3)
        with self.assertRaises(ValueError):
            spec.estimate_case_budget("bad", -1.0, 0.20e-3)
        with self.assertRaises(ValueError):
            spec.estimate_case_budget("bad", 1.0, 0.0)
        with self.assertRaises(ValueError):
            spec.estimate_case_budget("bad", {"low": 1.0, "base": 1.0, "high": 1.0}, 0.20e-3, observed_passes=4, max_passes=2)

    def test_stage_budgets_are_self_consistent_and_positive(self):
        for stage_id in ("A", "B", "C"):
            stage = self.stages[stage_id]
            cases = stage["planned_cases"]
            self.assertTrue(cases, stage_id)
            for case in cases:
                for key in ("elements_low", "elements_base", "elements_high", "memory_gate_gb", "solve_s_base", "case_elapsed_s_base", "recommended_case_timebox_s"):
                    self.assertGreater(case[key], 0, f"{stage_id}/{case['case_id']}/{key}")
                self.assertLessEqual(case["elements_low"], case["elements_base"])
                self.assertLessEqual(case["elements_base"], case["elements_high"])
                self.assertLessEqual(case["case_elapsed_s_base"], case["case_elapsed_s_high"])
                self.assertLessEqual(case["case_elapsed_s_high"], case["recommended_case_timebox_s"])
                self.assertNotIn("assumptions", case)
                self.assertEqual(case["case_status"], "PLANNED_NOT_EXECUTED")
                self.assertIs(case["executed"], False)
                self.assertGreater(case["frequency_khz"], 0)
                self.assertIn(case["frequency_hz"], (100.0e3, 400.0e3))
            required = [case for case in cases if case["required"]]
            optional = [case for case in cases if not case["required"]]
            self.assertTrue(required and optional, stage_id)
            summary = stage["budget_summary"]
            self.assertIs(summary["applicable"], True)
            self.assertEqual(summary["required_case_count"], len(required))
            self.assertEqual(summary["optional_case_count"], len(optional))
            self.assertEqual(summary["required_elements_base_total"], sum(c["elements_base"] for c in required))
            self.assertAlmostEqual(summary["required_case_elapsed_s_base_total"], sum(c["case_elapsed_s_base"] for c in required), delta=0.3)
            self.assertAlmostEqual(summary["required_case_elapsed_s_high_total"], sum(c["case_elapsed_s_high"] for c in required), delta=0.3)
            self.assertEqual(summary["memory_gate_gb_max"], max(c["memory_gate_gb"] for c in required))
            self.assertEqual(stage["memory_budget"]["stage_max_memory_gate_gb"], summary["memory_gate_gb_max"])
            self.assertGreaterEqual(summary["stage_campaign_budget_s"], summary["required_case_elapsed_s_base_total"])
            for key in ("mesh_budget", "memory_budget", "time_budget"):
                block = stage[key]
                self.assertIs(block["applicable"], True)
                self.assertEqual(set(block["per_case"]), {c["case_id"] for c in cases})
            self.assertIs(stage["memory_budget"]["runtime_available_memory_gate_required"], True)
            self.assertIs(stage["memory_budget"]["peak_process_memory_historically_measured"], False)
            self.assertIn("15.788", stage["memory_budget"]["historical_host_note"])

    def test_specific_stage_budget_highlights(self):
        a = {c["case_id"]: c for c in self.stages["A"]["planned_cases"]}
        self.assertEqual(a["A1_coarse_100k"]["elements_base"], 277605)
        self.assertEqual(a["A2_fine_100k"]["elements_base"], 471319)
        self.assertEqual(self.stages["A"]["budget_summary"]["stage_campaign_budget_s"], 1500)
        b = {c["case_id"]: c for c in self.stages["B"]["planned_cases"]}
        self.assertEqual(b["B_block_ss_100k_coarse"]["elements_low"], 286560)
        self.assertEqual(b["B_block_ss_100k_coarse"]["elements_base"], 394020)
        self.assertEqual(b["B_block_ss_100k_coarse"]["elements_high"], 573120)
        self.assertEqual(b["B_interleaved_ss_100k_fine"]["elements_base"], 668968)
        self.assertEqual(self.stages["B"]["budget_summary"]["stage_campaign_budget_s"], 3900)
        c = {case["case_id"]: case for case in self.stages["C"]["planned_cases"]}
        self.assertEqual(c["C_core_eddy_100k_coarse"]["elements_base"], 716400)
        self.assertEqual(
            c["C_core_eddy_100k_fine"]["elements_base"],
            spec.estimate_case_budget("ref", 4.0, 0.15e-3)["elements_base"],
        )
        # Stage C fine planning memory gate exceeds the memory available during historical runs (> 4x 5-6 GB
        # is not claimed; > 2x 6.2 GB and leaves little of the 15.788 GB host) -> explicit deferral risk.
        self.assertGreater(c["C_core_eddy_100k_fine"]["memory_gate_gb"], 14.0)
        self.assertGreater(c["C_core_eddy_100k_fine"]["memory_gate_gb"], 2.0 * 6.2)
        self.assertEqual(self.stages["C"]["budget_summary"]["stage_campaign_budget_s"], 4200)
        self.assertIn("requires a host", self.stages["C"]["budget_summary"]["stage_campaign_budget_note"])

    def test_stage_d_has_no_fabricated_budget_numbers(self):
        stage = self.stages["D"]
        budget = stage["budget_summary"]
        self.assertIs(budget["applicable"], False)
        self.assertIs(budget["estimated"], False)
        self.assertIsNone(budget["estimated_total_solve_time_s"])
        self.assertIsNone(budget["estimated_memory_gate_gb"])
        self.assertEqual(budget["planned_cases"], [])
        for key in ("mesh_budget", "memory_budget", "time_budget"):
            self.assertEqual(stage[key]["per_case"], {})
            self.assertIs(stage[key]["applicable"], False)

    def test_artifact_budget_totals_are_consistent(self):
        summary = self.artifact["plan_summary"]
        expected_base = sum(
            self.stages[sid]["budget_summary"]["required_case_elapsed_s_base_total"] for sid in ("A", "B", "C")
        )
        expected_high = sum(
            self.stages[sid]["budget_summary"]["required_case_elapsed_s_high_total"] for sid in ("A", "B", "C")
        )
        self.assertAlmostEqual(summary["estimated_required_cases_base_elapsed_s_total"], expected_base, delta=0.2)
        self.assertAlmostEqual(summary["estimated_required_cases_high_elapsed_s_total"], expected_high, delta=0.2)
        self.assertEqual(summary["stage_campaign_budget_s"], {"A": 1500, "B": 3900, "C": 4200, "D": None})


# ---------------------------------------------------------------------------
# 4. Pre-registered acceptance gates
# ---------------------------------------------------------------------------
class TestAcceptanceGates(PlanAssertMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.artifact = _load_artifact()
        cls.stages = {stage["stage_id"]: stage for stage in cls.artifact["stages"]}
        cls.gates = {gate["gate_id"]: gate for stage in cls.artifact["stages"] for gate in stage["acceptance_gates"]}

    def test_gate_structure_unique_ids_and_all_unevaluated(self):
        all_ids = [gate["gate_id"] for stage in self.artifact["stages"] for gate in stage["acceptance_gates"]]
        self.assertEqual(len(all_ids), len(set(all_ids)))
        self.assertEqual(len(all_ids), 32)
        for gate_id, gate in self.gates.items():
            self.assertEqual(gate["stage_id"], gate_id[0])
            self.assertIs(gate["evaluated"], False, gate_id)
            self.assertIsNone(gate["passed"], gate_id)
            self.assertEqual(gate["status"], "NOT_EVALUATED_PLAN_ONLY", gate_id)
            self.assertTrue(gate["criterion"].strip(), gate_id)
            self.assertTrue(gate["evidence_required"], gate_id)
            self.assertTrue(gate["applies_to"], gate_id)
            self.assertIsInstance(gate["thresholds"], dict)
            self.assertTrue(gate["thresholds"], gate_id)
            for key, value in gate["thresholds"].items():
                if isinstance(value, bool):
                    continue
                self.assertIsInstance(value, (int, float), f"{gate_id}/{key}")
                self.assertTrue(math.isfinite(float(value)) and float(value) > 0.0, f"{gate_id}/{key}")

    def test_gate_coverage_per_stage(self):
        stage_gate_ids = {
            stage_id: [gate["gate_id"] for gate in stage["acceptance_gates"]]
            for stage_id, stage in self.stages.items()
        }
        for gate_id in ("A-CONV-01", "A-MESH-01", "A-KCL-01", "A-PWR-01", "A-PWR-02", "A-ATTR-01", "A-EXC-01", "A-PROV-01"):
            self.assertIn(gate_id, stage_gate_ids["A"])
        for gate_id in ("B-CONV-01", "B-MESH-01", "B-KCL-01", "B-PORT-01", "B-PWR-01", "B-PWR-02", "B-ATTR-01", "B-PAR-01", "B-TREND-01", "B-EXC-01", "B-PROV-01"):
            self.assertIn(gate_id, stage_gate_ids["B"])
        for gate_id in ("C-MAT-01", "C-EDDY-01", "C-CONV-01", "C-CORE-01", "C-BSAT-01", "C-ENERGY-01", "C-MESH-01", "C-KCL-01", "C-PROV-01"):
            self.assertIn(gate_id, stage_gate_ids["C"])
        for gate_id in ("D-INPUT-01", "D-COUPLE-01", "D-MARGIN-01", "D-NOCLAIM-01"):
            self.assertIn(gate_id, stage_gate_ids["D"])

    def test_preregistered_threshold_values(self):
        t = self.artifact["global_gate_thresholds"]
        self.assertEqual(t["energy_error_pct_max"], 1.0)
        self.assertEqual(t["delta_energy_pct_max"], 1.0)
        self.assertEqual(t["mesh_convergence_rel_change_max_A"], 0.03)
        self.assertEqual(t["mesh_convergence_rel_change_max_B"], 0.05)
        self.assertEqual(t["mesh_convergence_rel_change_max_C"], 0.05)
        self.assertEqual(t["kcl_relative_imbalance_max"], 0.01)
        self.assertEqual(t["terminal_power_vs_solid_loss_relative_diff_max"], 0.02)
        self.assertEqual(t["terminal_power_target_relative_diff"], 0.01)
        self.assertEqual(t["r_from_voltage_vs_r_from_loss_relative_diff_max"], 0.01)
        self.assertEqual(t["loss_attribution_sum_relative_diff_max"], 0.01)
        self.assertEqual(t["core_flux_margin_below_saturation_min"], 0.20)
        self.assertEqual(t["thermal_temperature_convergence_k"], 1.0)
        self.assertEqual(t["thermal_loss_convergence_relative"], 0.01)
        self.assertEqual(t["thermal_max_iterations"], 3)
        self.assertEqual(t["thermal_temperature_margin_k"], 10.0)
        for value in t.values():
            self.assertGreater(value, 0.0)
        self.assertEqual(self.gates["A-MESH-01"]["thresholds"]["mesh_convergence_rel_change_max"], 0.03)
        self.assertEqual(self.gates["B-MESH-01"]["thresholds"]["mesh_convergence_rel_change_max"], 0.05)
        self.assertEqual(self.gates["A-CONV-01"]["thresholds"]["energy_error_pct_max"], 1.0)
        self.assertEqual(self.gates["A-KCL-01"]["thresholds"]["kcl_relative_imbalance_max"], 0.01)
        self.assertEqual(self.gates["B-PWR-01"]["thresholds"]["terminal_power_vs_solid_loss_relative_diff_max"], 0.02)
        self.assertEqual(self.gates["C-BSAT-01"]["thresholds"]["core_flux_margin_below_saturation_min"], 0.20)
        self.assertEqual(self.gates["D-COUPLE-01"]["thresholds"]["thermal_temperature_convergence_k"], 1.0)
        self.assertEqual(self.gates["D-MARGIN-01"]["thresholds"]["thermal_temperature_margin_k"], 10.0)

    def test_stage_c_gates_are_blocked_by_material_precondition(self):
        for gate in self.stages["C"]["acceptance_gates"]:
            self.assertIs(gate.get("precondition_satisfied"), False, gate["gate_id"])
            self.assertIs(gate["evaluated"], False, gate["gate_id"])
        for gate_id in ("B-PAR-01", "B-TREND-01"):
            self.assertIn("OUT OF SCOPE" if gate_id == "B-PAR-01" else "no pre-assumed direction", self.gates[gate_id]["criterion"])


# ---------------------------------------------------------------------------
# 5. Pure specs: Stage A
# ---------------------------------------------------------------------------
class TestStageAPadAntipadSpec(PlanAssertMixin, unittest.TestCase):
    def test_default_spec_checks_pass(self):
        s = spec.TwoViaPadAntipadSpec()
        checks = s.check_geometry()
        self.assertIs(checks["ok"], True)
        self.assertTrue(all(item["passed"] for item in checks["checks"]))
        self.assertAlmostEqual(s.barrel_outer_radius_m, 0.175e-3, places=15)
        self.assertAlmostEqual(s.barrel_outer_diameter_m, 0.35e-3, places=15)
        self.assertAlmostEqual(s.pad_outer_radius_m, 0.4e-3, places=15)
        self.assertAlmostEqual(s.pad_annular_ring_width_m, 0.225e-3, places=15)
        self.assertAlmostEqual(s.antipad_clearance_m, 0.175e-3, places=15)
        self.assertAlmostEqual(s.antipad_plane_z_min_m, 0.7825e-3, places=12)
        self.assertAlmostEqual(s.antipad_plane_z_max_m, 0.8175e-3, places=12)
        self.assertGreater(checks["antipad_plane_z_clearance_bottom_mm"], 0.7)
        self.assertGreater(checks["antipad_plane_z_clearance_top_mm"], 0.7)
        summary = s.summary_mm()
        self.assertEqual(summary["pad_diameter_mm"], 0.8)
        self.assertEqual(summary["antipad_plane"]["z_range_mm"], [0.7825, 0.8175])
        self.assertEqual(summary["antipad_plane"]["x_range_mm"], [1.0, 11.0])
        self.assertEqual(summary["antipad_plane"]["y_range_mm"], [-2.75, 2.75])

    def test_excitation_balance_two_terminals_and_floating_plane(self):
        s = spec.TwoViaPadAntipadSpec()
        balance = s.check_excitation_balance()
        self.assertIs(balance["kcl_ok"], True)
        self.assertEqual(balance["terminal_count"], 2)
        self.assertEqual(balance["net_current_into_conductor_a"], 0.0)
        self.assertAlmostEqual(balance["kcl_residual_a"], 0.0, places=12)
        self.assertIs(balance["antipad_plane_has_terminal"], False)
        self.assertEqual([t["current_into_conductor_a"] for t in balance["terminals"]], [1.0, -1.0])

    def test_geometry_plan_draft_is_unexecuted_and_complete(self):
        s = spec.TwoViaPadAntipadSpec()
        draft = s.geometry_plan_draft()
        self.assertIs(draft["executed"], False)
        self.assertIs(draft["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
        self.assertAllExecutedFalse(draft)
        self.assertEqual(draft["object_count"], len(draft["objects"]))
        self.assertEqual(draft["object_count"], 23)
        op_names = [obj.get("name") for obj in draft["objects"]]
        self.assertEqual(sum(1 for name in op_names if name and name.endswith("_pad_top")), 2)
        self.assertEqual(sum(1 for name in op_names if name and name.endswith("_pad_bottom")), 2)
        self.assertEqual(sum(1 for name in op_names if name and name.endswith("_antipad_hole")), 2)
        plane_ops = [obj for obj in draft["objects"] if obj.get("name") == "antipad_reference_plane"]
        self.assertEqual(len(plane_ops), 1)
        self.assertEqual(plane_ops[0]["op"], "box")
        subtracts = [obj for obj in draft["objects"] if obj.get("op") == "subtract"]
        self.assertTrue(any("antipad_reference_plane" in obj["blank"] for obj in subtracts))
        self.assertEqual(draft["floating_conducting_bodies"], ["antipad_reference_plane"])
        self.assertEqual(draft["united_copper_body"], "top_copper")
        self.assertIn("antipad_reference_plane", draft["eddy_effects_assignment_suggestion"])
        self.assertIn("top_copper", draft["eddy_effects_assignment_suggestion"])
        self.assertEqual(len(draft["terminals"]), 2)
        for terminal in draft["terminals"]:
            self.assertIs(terminal["face_id_resolved"], False)
            self.assertIs(terminal["executed"], False)
        self.assertEqual(draft["region"]["live_pad_mm"], [0.0, 0.0, 6.0, 6.0, 6.0, 6.0])
        orders = [obj["order"] for obj in draft["objects"]]
        self.assertEqual(orders, list(range(1, len(orders) + 1)))

    def test_invalid_pad_and_antipad_specs_raise(self):
        self.assertRaisesValueError(ValueError, spec.TwoViaPadAntipadSpec, pad_diameter_m=0.34e-3)
        self.assertRaisesValueError(ValueError, spec.TwoViaPadAntipadSpec, pad_diameter_m=0.35e-3)
        self.assertRaisesValueError(ValueError, spec.TwoViaPadAntipadSpec, pad_thickness_m=0.0)
        self.assertRaisesValueError(ValueError, spec.TwoViaPadAntipadSpec, antipad_diameter_m=0.35e-3)
        self.assertRaisesValueError(ValueError, spec.TwoViaPadAntipadSpec, antipad_plane_z_center_m=0.04e-3)
        self.assertRaisesValueError(ValueError, spec.TwoViaPadAntipadSpec, antipad_plane_z_center_m=1.56e-3)
        self.assertRaisesValueError(ValueError, spec.TwoViaPadAntipadSpec, antipad_plane_length_m=12.0e-3)
        self.assertRaisesValueError(ValueError, spec.TwoViaPadAntipadSpec, antipad_plane_length_m=15.0e-3)
        self.assertRaisesValueError(ValueError, spec.TwoViaPadAntipadSpec, antipad_plane_width_m=15.0e-3)
        self.assertRaisesValueError(ValueError, spec.TwoViaPadAntipadSpec, pad_diameter_m=11.5e-3)
        three_by_three = Via3DConfig(via_layout="3x3", via_pitch_y_m=1.0e-3)
        self.assertRaisesValueError(ValueError, spec.TwoViaPadAntipadSpec, baseline=three_by_three)
        self.assertRaisesValueError(ValueError, spec.TwoViaPadAntipadSpec, baseline={"via_layout": "2via"})

    def test_fine_mesh_variant_and_custom_valid_spec(self):
        coarse = spec.default_stage_a_baseline()
        fine_base = replace(coarse, design_name="via_pad_antipad_fine_EC", mesh_max_length_m=0.15e-3, mesh_max_elements=300_000)
        fine = spec.TwoViaPadAntipadSpec(baseline=fine_base)
        self.assertIs(fine.check_geometry()["ok"], True)
        self.assertEqual(fine.baseline.mesh_max_length_m, 0.15e-3)
        custom = spec.TwoViaPadAntipadSpec(pad_diameter_m=0.9e-3, antipad_diameter_m=0.75e-3)
        self.assertIs(custom.check_geometry()["ok"], True)
        self.assertAlmostEqual(custom.pad_annular_ring_width_m, 0.275e-3, places=15)
        self.assertAlmostEqual(custom.antipad_clearance_m, 0.2e-3, places=15)


# ---------------------------------------------------------------------------
# 6. Pure specs: Stage B (current conservation / ports / boundaries)
# ---------------------------------------------------------------------------
class TestStageBWindingSpec(PlanAssertMixin, unittest.TestCase):
    def test_series_series_block_spec(self):
        b = spec.PlanarWinding4LayerSpec(layer_sequence="PPSS", turns_per_layer=2, winding_connections=("series", "series"))
        self.assertEqual(b.layer_ids, ("P1", "P2", "S1", "S2"))
        self.assertEqual(b.n_primary_layers, 2)
        self.assertEqual(b.n_secondary_layers, 2)
        self.assertEqual(b.primary_total_turns, 4)
        self.assertEqual(b.secondary_total_turns, 4)
        self.assertEqual(b.secondary_current_source, "derived_from_ampere_turn_balance")
        self.assertEqual(b.primary_current_rms_a, 10.0)
        self.assertEqual(b.secondary_current_rms_a, -10.0)
        self.assertEqual(b.layer_current_signed_a, (10.0, 10.0, -10.0, -10.0))
        self.assertEqual(b.layer_current_signs, (1, 1, -1, -1))
        self.assertAlmostEqual(b.ampere_turn_balance_a_turns, 0.0, places=12)
        self.assertAlmostEqual(b.net_layer_current_a, 0.0, places=12)
        self.assertIs(b.magnetic_window_closed_1d, True)
        self.assertAlmostEqual(b.stack_height_m, 4 * 70e-6 + 3 * 100e-6, places=15)
        self.assertAlmostEqual(b.stack_height_m, 0.58e-3, places=12)

    def test_series_parallel_interleaved_spec(self):
        b = spec.PlanarWinding4LayerSpec(layer_sequence="PSPS", turns_per_layer=2, winding_connections=("series", "parallel"))
        self.assertEqual(b.layer_ids, ("P1", "S1", "P2", "S2"))
        self.assertEqual(b.primary_total_turns, 4)
        self.assertEqual(b.secondary_total_turns, 2)
        self.assertEqual(b.secondary_current_rms_a, -20.0)
        self.assertEqual(b.layer_current_signed_a, (10.0, -10.0, 10.0, -10.0))
        self.assertAlmostEqual(b.ampere_turn_balance_a_turns, 0.0, places=12)
        self.assertAlmostEqual(b.net_layer_current_a, 0.0, places=12)
        self.assertIs(b.magnetic_window_closed_1d, True)
        ports = {p["port_id"]: p for p in b.port_table()}
        self.assertEqual(ports["PORT_P"]["connection"], "series")
        self.assertEqual(ports["PORT_P"]["n_branches"], 1)
        self.assertEqual(ports["PORT_P"]["effective_turns"], 4)
        self.assertEqual(ports["PORT_P"]["net_port_current_into_winding_signed_a"], 10.0)
        self.assertEqual(ports["PORT_P"]["phase_deg"], 0.0)
        self.assertEqual(ports["PORT_S"]["connection"], "parallel")
        self.assertEqual(ports["PORT_S"]["n_branches"], 2)
        self.assertEqual(ports["PORT_S"]["effective_turns"], 2)
        self.assertEqual(ports["PORT_S"]["net_port_current_into_winding_signed_a"], -20.0)
        self.assertEqual(ports["PORT_S"]["phase_deg"], 180.0)
        self.assertEqual([branch["branch_current_rms_signed_a"] for branch in ports["PORT_S"]["branches"]], [-10.0, -10.0])
        self.assertEqual([branch["current_share_of_winding"] for branch in ports["PORT_S"]["branches"]], [0.5, 0.5])
        self.assertEqual(ports["PORT_S"]["current_in_terminals"][0]["face"], "x_max")  # negative S current flows -x
        self.assertEqual(ports["PORT_P"]["current_in_terminals"][0]["face"], "x_min")

    def test_terminal_table_and_current_conservation(self):
        b = spec.PlanarWinding4LayerSpec(layer_sequence="PSPS", turns_per_layer=2, winding_connections=("series", "parallel"))
        terminals = b.terminal_table()
        self.assertEqual(len(terminals), 8)
        self.assertEqual(len({t["name"] for t in terminals}), 8)
        for terminal in terminals:
            self.assertIs(terminal["face_id_resolved"], False)
            self.assertIn(terminal["plane"], ("x_min", "x_max"))
            self.assertEqual(terminal["expected_area_m2"], 10.0e-3 * 70.0e-6)
        # every layer has one +I and one -I terminal summing to zero
        by_layer = {}
        for terminal in terminals:
            by_layer.setdefault(terminal["layer_index"], []).append(terminal["current_into_conductor_a"])
        self.assertEqual(len(by_layer), 4)
        for layer_index, currents in by_layer.items():
            self.assertEqual(len(currents), 2, layer_index)
            self.assertAlmostEqual(sum(currents), 0.0, places=12)
            self.assertAlmostEqual(abs(currents[0]), abs(currents[1]), places=12)
        conservation = b.check_current_conservation()
        self.assertIs(conservation["ok"], True)
        self.assertIs(conservation["layer_inlet_outlet_balance_ok"], True)
        self.assertIs(conservation["terminal_kcl_ok"], True)
        self.assertIs(conservation["ampere_turn_balance_ok"], True)
        self.assertAlmostEqual(conservation["total_current_into_all_conductors_a"], 0.0, places=12)
        self.assertAlmostEqual(conservation["ampere_turn_residual_a_turns"], 0.0, places=12)
        self.assertEqual(conservation["per_layer_current_into_conductor_a"], {"1": 0.0, "2": 0.0, "3": 0.0, "4": 0.0})
        self.assertEqual(conservation["winding_port_currents_a"], {"P": 10.0, "S": -20.0})

    def test_tampered_terminal_currents_are_rejected(self):
        b = spec.PlanarWinding4LayerSpec()
        tampered = copy.deepcopy(b.terminal_table())
        tampered[0]["current_into_conductor_a"] += 1.0
        result = b.check_current_conservation(terminal_override=tampered)
        self.assertIs(result["ok"], False)
        self.assertIs(result["layer_inlet_outlet_balance_ok"], False)
        self.assertIs(result["terminal_kcl_ok"], False)
        self.assertAlmostEqual(result["max_layer_abs_imbalance_a"], 1.0, places=9)
        # ampere-turn tamper via the pure evaluator
        at_bad = spec.evaluate_current_conservation(
            b.terminal_table(), b.layer_current_signed_a, ampere_turn_residual_a_turns=1.0, ampere_turn_scale=40.0
        )
        self.assertIs(at_bad["ok"], False)
        self.assertIs(at_bad["ampere_turn_balance_ok"], False)
        self.assertIs(at_bad["terminal_kcl_ok"], True)

    def test_boundary_conditions_and_region_geometry(self):
        b = spec.PlanarWinding4LayerSpec()
        boundary = b.check_boundary_conditions()
        self.assertIs(boundary["ok"], True)
        self.assertEqual(boundary["live_region_pad_mm"], [0.0, 0.0, 10.0, 10.0, 10.0, 10.0])
        self.assertEqual(boundary["region_bounds_mm"]["x"], [0.0, 20.0])
        self.assertEqual(boundary["region_bounds_mm"]["y"], [-15.0, 15.0])
        self.assertEqual(boundary["region_bounds_mm"]["z"], [-10.0, 10.58])
        self.assertEqual(boundary["layer_z_gaps_mm"], [0.1, 0.1, 0.1])
        self.assertIs(boundary["terminal_faces_on_region_x_planes"], True)
        self.assertIs(boundary["symmetry_used"], False)
        records = b.layer_records()
        self.assertEqual(len(records), 4)
        self.assertEqual([r["z_bottom_mm"] for r in records], [0.0, 0.17, 0.34, 0.51])
        self.assertEqual([r["z_top_mm"] for r in records], [0.07, 0.24, 0.41, 0.58])
        self.assertTrue(all(r["object_name"].startswith("layer_") for r in records))
        # tampered region-width check remains internally consistent; geometry spec record is unexecuted
        record = b.geometry_port_spec()
        self.assertIs(record["executed"], False)
        self.assertAllExecutedFalse(record)
        self.assertIs(record["current_conservation"]["ok"], True)
        self.assertIs(record["boundary_conditions"]["ok"], True)
        self.assertIs(record["derived"]["spiral_geometry_generated"], False)
        self.assertIs(record["derived"]["requires_unverified_spiral_geometry_api"], False)

    def test_explicit_secondary_current_and_invalid_configs(self):
        ok = spec.PlanarWinding4LayerSpec(layer_sequence="PSPS", winding_connections=("series", "parallel"), secondary_current_rms_a=-20.0)
        self.assertEqual(ok.secondary_current_source, "explicit_checked_against_ampere_turn_balance")
        self.assertRaisesValueError(
            ValueError,
            spec.PlanarWinding4LayerSpec,
            layer_sequence="PSPS",
            winding_connections=("series", "parallel"),
            secondary_current_rms_a=-10.0,
        )
        bad_kwargs = [
            {"layer_sequence": "PPS"},
            {"layer_sequence": "PPPP"},
            {"layer_sequence": "PSPX"},
            {"turns_per_layer": 0},
            {"turns_per_layer": 1.5},
            {"winding_connections": ("series", "star")},
            {"winding_connections": ("series",)},
            {"secondary_current_rms_a": -5.0},
            {"geometry_mode": "race_track"},
            {"inner_length_m": 10.0e-3, "inner_width_m": 0.0},
            {"inner_length_m": 25.0e-3},
            {"inner_width_m": 10.0e-3},
            {"copper_thickness_m": 0.0},
            {"dielectric_thickness_m": -1.0e-6},
            {"outer_length_m": 0.0},
            {"region_padding_percent": 0.0},
            {"region_padding_percent": 2000.0},
            {"frequencies_hz": ()},
            {"frequencies_hz": (200.0e3, 100.0e3)},
            {"frequencies_hz": (100.0e3, 100.0e3)},
            {"primary_current_rms_a": 0.0},
        ]
        for kwargs in bad_kwargs:
            with self.subTest(kwargs=kwargs):
                self.assertRaisesValueError(ValueError, spec.PlanarWinding4LayerSpec, **kwargs)

    def test_spiral_mode_is_declaration_only(self):
        spiral = spec.PlanarWinding4LayerSpec(layer_sequence="PSPS", geometry_mode="spiral_turns")
        self.assertIs(spiral.spiral_geometry_generated, False)
        record = spiral.geometry_port_spec()
        self.assertIs(record["derived"]["spiral_geometry_generated"], False)
        self.assertIs(record["derived"]["requires_unverified_spiral_geometry_api"], True)
        self.assertIs(record["boundary_conditions"]["ok"], True)
        self.assertNotIn("objects", record)
        with self.assertRaises(ValueError):
            spec.PlanarWinding4LayerSpec(geometry_mode="spiral_turns", inner_length_m=0.0, inner_width_m=0.0)


# ---------------------------------------------------------------------------
# 7. Pure specs: Stage C core geometry and Stage D thermal requirements
# ---------------------------------------------------------------------------
class TestStageCCoreSpec(PlanAssertMixin, unittest.TestCase):
    def test_default_core_geometry_checks(self):
        c = spec.PlanarCoreSpec()
        checks = c.check_geometry()
        self.assertIs(checks["ok_geometry_only"], True)
        self.assertIs(checks["material_gate_passed"], False)
        by_id = {item["check_id"]: item for item in checks["checks"]}
        self.assertIs(by_id["C-WINDOW-01"]["passed"], True)
        self.assertIs(by_id["C-CENTERLEG-01"]["passed"], True)
        self.assertIs(by_id["C-ZCLEARANCE-01"]["passed"], True)
        self.assertIs(by_id["C-MATERIAL-01"]["passed"], False)
        self.assertAlmostEqual(checks["window_to_winding_clearance_mm"]["x"], 0.3, places=9)
        self.assertAlmostEqual(checks["window_to_winding_clearance_mm"]["y"], 0.3, places=9)
        self.assertAlmostEqual(checks["center_leg_clearance_mm"]["x"], 0.3, places=9)
        self.assertAlmostEqual(checks["center_leg_clearance_mm"]["y"], 0.3, places=9)
        self.assertAlmostEqual(checks["back_plate_to_winding_z_clearance_mm"], 2.71, places=9)
        data = c.to_dict()
        self.assertEqual(data["window_x_mm"], 20.6)
        self.assertEqual(data["window_y_mm"], 10.6)
        self.assertEqual(data["back_plate_z_min_mm"], 3.0)
        self.assertEqual(data["core_outer_x_mm"], 26.6)
        self.assertEqual(data["winding_stack_height_mm"], 0.58)
        self.assertIn("NOT a vendor core datasheet", data["draft_dimension_note"])

    def test_material_card_placeholder_is_unfilled(self):
        card = spec.core_material_card_placeholder()
        self.assertEqual(card["status"], spec.CORE_MATERIAL_STATUS)
        self.assertIs(card["validated_for_stage_c"], False)
        self.assertGreaterEqual(len(card["required_fields"]), 6)
        for key in ("material_name", "relative_permeability_initial", "saturation_flux_density_t", "electrical_conductivity_s_per_m", "core_loss_model", "core_loss_coefficients", "temperature_range_c", "provenance"):
            self.assertIsNone(card[key], key)
        self.assertIn("NOT automatically validated", card["note"])

    def test_solution_type_applicability(self):
        items = spec.core_solution_type_applicability()
        self.assertEqual([item["solution_type"] for item in items], ["EddyCurrent", "Magnetic Transient"])
        ec, tr = items
        self.assertIs(ec["executed"], False)
        self.assertIs(tr["executed"], False)
        self.assertTrue(ec["applicable_when"])
        self.assertTrue(ec["not_applicable_when"])
        self.assertIn("saturation", " ".join(ec["not_applicable_when"]).lower())
        self.assertIn("UNVERIFIED", ec["api_status"])
        self.assertIn("UNVERIFIED", tr["api_status"])
        self.assertIn("NOT_BUDGETED", tr["budget_estimate_status"])
        self.assertIn("B-H", tr["formulation"] + " " + " ".join(tr["applicable_when"]))
        self.assertIn("CoreLoss", ec["core_eddy_notes"])

    def test_invalid_core_specs_raise(self):
        bad_kwargs = [
            {"core_outer_x_m": 25.0e-3},
            {"core_outer_y_m": 15.0e-3},
            {"center_leg_x_m": 9.8e-3},
            {"center_leg_y_m": 1.8e-3},
            {"back_plate_thickness_m": 6.0e-3},
            {"half_height_m": 3.2e-3},
            {"air_gap_m": -1.0e-6},
            {"winding_inner_length_m": 25.0e-3},
            {"winding_stack_height_m": 0.0},
            {"core_shape": "toroid"},
            {"material_status": "VALIDATED"},
        ]
        for kwargs in bad_kwargs:
            with self.subTest(kwargs=kwargs):
                self.assertRaisesValueError(ValueError, spec.PlanarCoreSpec, **kwargs)
        # more clearance is accepted when the window still fits
        relaxed = spec.PlanarCoreSpec(winding_clearance_m=0.25e-3)
        self.assertIs(relaxed.check_geometry()["ok_geometry_only"], True)


class TestStageDThermalRequirements(PlanAssertMixin, unittest.TestCase):
    def test_requirements_defaults_and_claim_flags(self):
        r = spec.ThermalCouplingRequirements()
        check = r.check_requirements()
        self.assertIs(check["ok"], True)
        self.assertIs(check["claim_flags"]["thermal_fea_executed"], False)
        self.assertIs(check["claim_flags"]["temperature_field_available"], False)
        self.assertIs(check["claim_flags"]["temperature_rise_result_available"], False)
        self.assertIs(check["claim_flags"]["thermally_qualified"], False)
        self.assertIs(check["claim_flags"]["design_release_usable"], False)
        self.assertEqual(check["claim_flags"]["hardware_release_status"], "NOT_RELEASED")
        self.assertIs(r.to_dict()["is_thermal_fea_model"], False)
        self.assertIs(r.to_dict()["executed"], False)
        loss_inputs = r.required_loss_inputs()
        boundary_inputs = r.required_boundary_inputs()
        self.assertGreaterEqual(len(loss_inputs), 3)
        self.assertGreaterEqual(len(boundary_inputs), 4)
        self.assertEqual(check["inputs_not_collected"], 8)
        for item in [*loss_inputs, *boundary_inputs]:
            self.assertIs(item["executed"], False)
            self.assertIn(item["status"], ("NOT_COLLECTED", "NOT_DEFINED", "DEFINED_L0_RULE_ONLY"))
        rule = next(item for item in boundary_inputs if item["input_id"] == "D-BC-05")
        self.assertEqual(rule["status"], "DEFINED_L0_RULE_ONLY")
        self.assertIn("sigma(T)", rule["detail"])
        steps = r.coupling_scheme()
        self.assertEqual([step["step"] for step in steps], [1, 2, 3])
        self.assertTrue(all(step["executed"] is False for step in steps))
        self.assertIn("weak", steps[1]["name"])

    def test_stage_d_budget_placeholder_has_no_numbers(self):
        budget = spec.stage_d_budget_placeholder()
        self.assertIs(budget["applicable"], False)
        self.assertIs(budget["estimated"], False)
        self.assertIs(budget["executed"], False)
        self.assertIsNone(budget["estimated_total_solve_time_s"])
        self.assertIsNone(budget["estimated_memory_gate_gb"])
        self.assertEqual(budget["planned_cases"], [])
        self.assertIn("No thermal FEA tool/method", budget["reason"])

    def test_invalid_thermal_requirements_raise(self):
        bad_kwargs = [
            {"mode": "monolithic_fea"},
            {"ambient_temperature_c": -300.0},
            {"max_iterations": 0},
            {"max_iterations": 1.5},
            {"temperature_convergence_k": 0.0},
            {"loss_convergence_relative": 1.0},
            {"loss_convergence_relative": 0.0},
            {"max_temperature_margin_k": -1.0},
            {"copper_temperature_coefficient_per_k": 0.0},
            {"copper_reference_temperature_c": -300.0},
        ]
        for kwargs in bad_kwargs:
            with self.subTest(kwargs=kwargs):
                self.assertRaisesValueError(ValueError, spec.ThermalCouplingRequirements, **kwargs)


# ---------------------------------------------------------------------------
# 8. Offline safety: no ansys import, no writes, CLI end-to-end
# ---------------------------------------------------------------------------
class _BlockAnsysFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):  # noqa: D401
        if fullname.split(".")[0] in ("ansys", "pyaedt"):
            raise ImportError(f"blocked import in offline test: {fullname}")
        return None


class TestOfflineSafetyAndCLI(PlanAssertMixin, unittest.TestCase):
    def test_sources_do_not_import_ansys_or_pyaedt(self):
        for path in (HELPER, SCRIPT):
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(IMPORT_ANSYS_RE.search(text), f"{path.name} contains an ansys/pyaedt import")
            self.assertNotIn("import_module(\"ansys", text)
            self.assertNotIn("__import__(\"ansys", text)
            self.assertNotIn("pyaedt.core", text.replace("ansys.aedt.core", ""))
        self.assertNotIn("subprocess", HELPER.read_text(encoding="utf-8"))

    def test_build_artifact_under_import_blocker_and_without_new_modules(self):
        before = sorted(k for k in sys.modules if k.split(".")[0] in ("ansys", "pyaedt"))
        blocker = _BlockAnsysFinder()
        sys.meta_path.insert(0, blocker)
        try:
            artifact = plan_script.build_artifact(ROOT)
        finally:
            sys.meta_path.remove(blocker)
        after = sorted(k for k in sys.modules if k.split(".")[0] in ("ansys", "pyaedt"))
        self.assertEqual(before, after)
        self.assertEqual(sorted(set(after) - set(before)), [])
        self.assertEqual(plan_script.validate_artifact(artifact), [])
        self.assertAllExecutedFalse(artifact)
        self.assertEqual(artifact["new_live_solver_runs"], 0)
        self.assertEqual(artifact["hardware_release_status"], "NOT_RELEASED")

    def test_default_cli_prints_summary_without_writing(self):
        snapshot = _snapshot_protected()
        completed = subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
        self.assertEqual(payload["campaign_label"], "V0.1.8")
        self.assertEqual(payload["stage_ids"], ["A", "B", "C", "D"])
        self.assertEqual(payload["new_live_solver_runs"], 0)
        self.assertIs(payload["executed"], False)
        self.assertIs(payload["all_executed_flags_false"], True)
        self.assertEqual(payload["evaluated_gates"], 0)
        self.assertEqual(payload["gate_count"], 32)
        self.assertEqual(payload["planned_case_count"], 11)
        self.assertEqual(payload["hardware_release_status"], "NOT_RELEASED")
        self.assertLessEqual(payload["artifact_json_utf8_bytes"], 150 * 1024)
        self.assertEqual(payload["artifact_json_utf8_bytes"], ARTIFACT_JSON.stat().st_size)
        self.assertNoHostPaths(completed.stdout, "CLI summary stdout")
        self.assertEqual(snapshot, _snapshot_protected())

    def test_cli_runs_with_import_blocker_in_subprocess(self):
        code = (
            "import sys, runpy\n"
            "class B:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name.split('.')[0] in ('ansys', 'pyaedt'):\n"
            "            raise ImportError('blocked ' + name)\n"
            "        return None\n"
            "sys.meta_path.insert(0, B())\n"
            f"sys.argv = [{str(SCRIPT)!r}]\n"
            f"runpy.run_path({str(SCRIPT)!r}, run_name='__main__')\n"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        payload = json.loads(completed.stdout)
        self.assertIs(payload["all_executed_flags_false"], True)
        self.assertEqual(payload["new_live_solver_runs"], 0)

    def test_write_artifacts_and_validate_cli_in_temp_outdir(self):
        snapshot = _snapshot_protected()
        with tempfile.TemporaryDirectory(dir=str(_temp_base()), prefix="test_v018_") as tmp_name:
            tmp = Path(tmp_name)
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--write-artifacts", "--outdir", str(tmp)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=120,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
            written = json.loads(completed.stdout)
            self.assertEqual(written["written"], [spec.ARTIFACT_FILENAME, spec.MARKDOWN_FILENAME])
            json_path = tmp / spec.ARTIFACT_FILENAME
            md_path = tmp / spec.MARKDOWN_FILENAME
            self.assertTrue(json_path.is_file())
            self.assertTrue(md_path.is_file())
            files = sorted(p.name for p in tmp.iterdir())
            self.assertEqual(files, sorted([spec.ARTIFACT_FILENAME, spec.MARKDOWN_FILENAME]))
            self.assertLessEqual(json_path.stat().st_size, 150 * 1024)
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(plan_script.validate_artifact(payload), [])
            self.assertIs(payload["executed"], False)
            self.assertNoHostPaths(json_path.read_text(encoding="utf-8"), "written JSON")
            self.assertNoHostPaths(md_path.read_text(encoding="utf-8"), "written Markdown")
            # validate CLI on good and tampered copies
            good = subprocess.run(
                [sys.executable, str(SCRIPT), "--validate-artifact", str(json_path)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
            self.assertIs(json.loads(good.stdout)["valid"], True)
            tampered = copy.deepcopy(payload)
            tampered["stages"][0]["planned_cases"][0]["executed"] = True
            bad_path = tmp / "tampered.json"
            bad_path.write_text(json.dumps(tampered), encoding="utf-8")
            bad = subprocess.run(
                [sys.executable, str(SCRIPT), "--validate-artifact", str(bad_path)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            self.assertEqual(bad.returncode, 1)
            bad_payload = json.loads(bad.stdout)
            self.assertIs(bad_payload["valid"], False)
            self.assertTrue(any("executed" in err for err in bad_payload["errors"]))
        # writes stayed inside the temp dir: no protected artifact or database changed
        self.assertEqual(snapshot, _snapshot_protected())

    def test_real_artifact_matches_fresh_in_memory_build_except_timestamp(self):
        disk = _load_artifact()
        fresh = plan_script.build_artifact(ROOT)
        # Compare all content except the volatile timestamp.
        disk_cmp = copy.deepcopy(disk)
        fresh_cmp = copy.deepcopy(fresh)
        disk_cmp.pop("generated_at_utc")
        fresh_cmp.pop("generated_at_utc")
        self.assertEqual(disk_cmp, fresh_cmp)

    def test_helper_module_public_constants(self):
        self.assertEqual(spec.ARTIFACT_FILENAME, "maxwell_winding_core_plan_v018.json")
        self.assertEqual(spec.MARKDOWN_FILENAME, "maxwell_winding_core_plan_v018.md")
        self.assertEqual(spec.ARTIFACT_SIZE_LIMIT_BYTES, 150 * 1024)
        self.assertEqual(spec.STATUS_PLAN, "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
        self.assertEqual(spec.STATUS_GATE, "NOT_EVALUATED_PLAN_ONLY")
        self.assertEqual(spec.HARDWARE_RELEASE_STATUS, "NOT_RELEASED")
        self.assertEqual(spec.STAGE_IDS, ("A", "B", "C", "D"))
        self.assertEqual(spec.PLAN_SCHEMA_VERSION, "maxwell_winding_core_plan_v018_v1")
        self.assertEqual(spec.ARTIFACT_SCHEMA_VERSION, "maxwell_winding_core_plan_v018_artifact_v1")


if __name__ == "__main__":
    unittest.main()
