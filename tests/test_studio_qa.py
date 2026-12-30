"""Offline tests for Studio V1 independent QA / L4 template & intake / validation matrix (T20).

All tests are offline: no solver (FEMM/Maxwell/PLECS/AEDT/KiCad), no RPC, no
network and no modification of existing databases/models/artifacts.  Temporary
fixtures live under D:\\Temp\\19863\\opencode (or the system temp dir when that
path is unavailable) and never inside the repository.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import math
import sqlite3
import tempfile
import unittest
from pathlib import Path

from planarmag.experiments import l4_measurements as l4m
from planarmag.studio import qa

ROOT = Path(__file__).resolve().parents[1]
QA_MODULE = ROOT / "src" / "planarmag" / "studio" / "qa.py"
DEMO_PROJECT = ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"
TEMP_BASE = Path(r"D:\Temp\19863\opencode")
RAW_BYTES = b"QA_TEST_RAW_FILE_BYTES_NOT_MEASUREMENT\n"


def _temp_dir() -> tempfile.TemporaryDirectory:
    base = TEMP_BASE if TEMP_BASE.exists() else None
    return tempfile.TemporaryDirectory(prefix="t20_qa_", dir=str(base) if base else None)


def _sha(data: bytes = RAW_BYTES) -> str:
    return hashlib.sha256(data).hexdigest()


_TYPE_DEFAULTS = {
    "dc_4wire": {
        "target_quantity": "r_dc", "unit": "ohm", "value_si": 0.00069,
        "reported_value": 0.69, "reported_unit": "mohm", "factor": 0.001,
        "frequency_hz": 0.0, "measurement_type": "dc_4wire",
        "excitation": {"kind": "current", "level": 0.1, "unit": "A_dc", "convention": "dc", "reversed": True},
        "uncertainty_k1": 8.0e-06, "calibration": None,
    },
    "ac_impedance": {
        "target_quantity": "r_ac", "unit": "ohm", "value_si": 0.0012,
        "reported_value": 1.2, "reported_unit": "mohm", "factor": 0.001,
        "frequency_hz": 100000.0, "measurement_type": "ac_impedance",
        "excitation": {"kind": "current", "level": 0.01, "unit": "A_rms", "convention": "rms", "reversed": False},
        "uncertainty_k1": 1.0e-05, "calibration": {"open": True, "short": True, "load": False, "reference_check": "pass"},
    },
    "ac_impedance_ratio": {
        "target_quantity": "r_ac_over_r_dc", "unit": "1", "value_si": 1.3,
        "reported_value": 130.0, "reported_unit": "%", "factor": 0.01,
        "frequency_hz": 100000.0, "measurement_type": "ac_impedance",
        "excitation": {"kind": "current", "level": 0.01, "unit": "A_rms", "convention": "rms", "reversed": False},
        "uncertainty_k1": 0.05, "calibration": {"open": True, "short": True, "load": False, "reference_check": "pass"},
    },
    "short_circuit_lcr": {
        "target_quantity": "leakage_inductance", "unit": "H", "value_si": 1.5e-06,
        "reported_value": 1.5, "reported_unit": "uH", "factor": 1e-06,
        "frequency_hz": 100000.0, "measurement_type": "short_circuit_lcr",
        "excitation": {"kind": "voltage", "level": 0.5, "unit": "V_rms", "convention": "rms", "reversed": False},
        "uncertainty_k1": 3.0e-08, "calibration": {"open": True, "short": True, "load": False, "reference_check": "pass"},
    },
    "open_circuit_lcr": {
        "target_quantity": "magnetizing_inductance", "unit": "H", "value_si": 100e-06,
        "reported_value": 100.0, "reported_unit": "uH", "factor": 1e-06,
        "frequency_hz": 100000.0, "measurement_type": "open_circuit_lcr",
        "excitation": {"kind": "voltage", "level": 0.5, "unit": "V_rms", "convention": "rms", "reversed": False},
        "uncertainty_k1": 1.0e-06, "calibration": {"open": True, "short": True, "load": False, "reference_check": "pass"},
    },
    "temperature_rise": {
        "target_quantity": "temperature_rise", "unit": "K", "value_si": 12.5,
        "reported_value": 12.5, "reported_unit": "degC", "factor": 1.0,
        "frequency_hz": 0.0, "measurement_type": "temperature_rise",
        "excitation": {"kind": "current", "level": 1.0, "unit": "A_dc", "convention": "dc", "reversed": False},
        "uncertainty_k1": 0.8, "calibration": None,
    },
    "thermal_resistance": {
        "target_quantity": "thermal_resistance", "unit": "K/W", "value_si": 2.5,
        "reported_value": 2.5, "reported_unit": "degC/W", "factor": 1.0,
        "frequency_hz": 0.0, "measurement_type": "thermal_resistance",
        "excitation": {"kind": "current", "level": 1.0, "unit": "A_dc", "convention": "dc", "reversed": False},
        "uncertainty_k1": 0.1, "calibration": None,
    },
}


def make_record(kind: str = "dc_4wire", *, synthetic: bool = False, raw_path: str = "raw/qa_test_dc.csv",
                raw_sha: str | None = None, raw_size: int | None = None, measurement_id: str | None = None) -> dict:
    d = _TYPE_DEFAULTS[kind]
    mid = measurement_id or ("QA-TEST-" + kind.upper())
    sid = "QA-TEST-SAMPLE-001"
    conditions = {
        "measurement_type": d["measurement_type"],
        "frequency_hz": d["frequency_hz"],
        "excitation": dict(d["excitation"]),
        "sop_id": "QA-SOP-TEST",
        "humidity_rh": 45.0,
        "repetitions": 3,
        "fixture": "QA-FIXTURE-TEST",
        "notes": "QA test fixture only; not measurement data.",
    }
    if d["calibration"] is not None:
        conditions["calibration"] = dict(d["calibration"])
    if d["target_quantity"] in {"temperature_rise", "thermal_resistance"}:
        conditions["ambient_temperature_k"] = 296.15
    rec = {
        "schema_version": "0.1.0",
        "record_type": "L4_MEASUREMENT_RECORD_V016",
        "data_class": "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT" if synthetic else "MEASURED_L4",
        "measurement_id": mid,
        "sample_id": sid,
        "coupon": {
            "sample_id": sid,
            "coupon_class": "A_single_foil",
            "geometry_id": "QA-GEOM-TEST-001",
            "geometry_version": "qa-v1",
            "geometry_basis": "as_built",
            "material_id": "QA-MAT-TEST-001",
            "material_version": "qa-b1",
            "material_name": "QA test fixture (not a real coupon)",
        },
        "target_quantity": d["target_quantity"],
        "value_si": d["value_si"],
        "unit": d["unit"],
        "reported_value": d["reported_value"],
        "reported_unit": d["reported_unit"],
        "unit_conversion": {
            "from_unit": d["reported_unit"],
            "to_unit": d["unit"],
            "factor": d["factor"],
            "provenance": f"SI conversion definition for QA test fixture ({d['reported_unit']} -> {d['unit']})",
        },
        "uncertainty": {
            "standard_k1_si": d["uncertainty_k1"],
            "coverage_factor": 2.0,
            "expanded_si": 2.0 * d["uncertainty_k1"],
            "method": "QA test fixture uncertainty budget (illustrative only)",
            "budget_id": "QA-UB-TEST",
        },
        "temperature_k": 296.15,
        "conditions": conditions,
        "measured_at": "2026-01-15T09:30:00Z",
        "operator": "QA-TEST-OPERATOR",
        "instrument": {"model": "QA-MODEL", "serial": "QA-SN-0001", "cal_due_utc": "2027-06-30", "fixture": "QA-FIXTURE-TEST"},
        "tier": "L4_EXPERIMENT",
        "raw_files": [
            {
                "kind": "instrument_csv",
                "path": raw_path,
                "sha256": raw_sha if raw_sha is not None else _sha(),
                "size_bytes": len(RAW_BYTES) if raw_size is None else raw_size,
                "description": "QA test fixture raw file",
            }
        ],
        "verification_status": "UNVERIFIED_L4_IMPORT",
        "provenance": {
            "source_ref": "QA-TEST/README",
            "version": "qa-test-v1",
            "note": "QA test fixture only; never store as L4 evidence.",
        },
        "notes": "QA test fixture only; never store as L4 evidence.",
    }
    if synthetic:
        rec["raw_files"][0]["path"] = "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT/raw/qa_test_dc.csv"
        rec["notes"] = "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT"
        rec["provenance"]["source_ref"] = "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT/README"
        rec["notes"] = "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT"
    return rec


def _check_map(result: dict) -> dict[str, dict]:
    return {c["id"]: c for c in result["checks"]}


class StudioQATest(unittest.TestCase):
    maxDiff = None

    # -- fast smoke used by the optional live regression-runner test ---------

    def test_00_fast_smoke_for_regression_runner(self) -> None:
        self.assertAlmostEqual(qa.independent_via_barrel()["r_dc_single_ohm"], 1.0807338310749393e-3, places=15)
        self.assertEqual(qa.HARDWARE_STATUS, "NOT_RELEASED")

    # -- independent hand calculations --------------------------------------

    def test_independent_formulas_match_hand_values(self) -> None:
        via20 = qa.independent_via_barrel()
        self.assertAlmostEqual(via20["barrel_area_m2"], 2.5525440310417068e-08, places=20)
        self.assertAlmostEqual(via20["r_dc_single_ohm"], 1.0807338310749393e-03, places=15)
        self.assertAlmostEqual(via20["r_parallel_ohm"], 1.8012230517915656e-04, places=15)
        via100 = qa.independent_via_barrel(temp_c=100.0)
        self.assertAlmostEqual(via100["rho_ohm_m"], 2.2662068965517243e-08, places=18)
        self.assertAlmostEqual(via100["r_dc_single_ohm"], 1.4205165475649002e-03, places=15)
        self.assertAlmostEqual(via100["r_dc_single_ohm"] / via20["r_dc_single_ohm"], 1.3144, places=12)
        self.assertAlmostEqual(qa.independent_via_rho(20.0), 1.0 / 58.0e6, places=20)
        self.assertAlmostEqual(qa.independent_copper_rho(100.0), 2.2660256e-08, places=18)
        self.assertAlmostEqual(qa.independent_copper_rho(20.0), 1.724e-08, places=18)

        dt = qa.independent_delta_t(2.0, 10.0, 25.0)
        self.assertEqual(dt["temperature_rise_k"], 20.0)
        self.assertEqual(dt["hotspot_c"], 45.0)

        fr_m4 = qa.independent_dowell_fr(70e-6, 200000.0, 1.0 / 58.0e6, 4)
        self.assertAlmostEqual(fr_m4, 1.0882186917043306, places=12)
        self.assertAlmostEqual(
            qa.independent_dowell_fr(70e-6, 200000.0, 1.724e-8, 4), 1.0882327797589462, places=12
        )
        self.assertLess(abs(qa.independent_dowell_fr(70e-6, 1.0, 1.0 / 58.0e6, 4) - 1.0), 1e-9)
        f_vals = [qa.independent_dowell_fr(70e-6, f, 1.0 / 58.0e6, 4) for f in (50e3, 100e3, 200e3, 400e3)]
        t_vals = [qa.independent_dowell_fr(t, 200e3, 1.0 / 58.0e6, 4) for t in (35e-6, 70e-6, 140e-6)]
        m_vals = [qa.independent_dowell_fr(70e-6, 200e3, 1.0 / 58.0e6, m) for m in (1, 2, 4)]
        self.assertTrue(all(b > a for a, b in zip(f_vals, f_vals[1:])))
        self.assertTrue(all(b > a for a, b in zip(t_vals, t_vals[1:])))
        self.assertTrue(all(b > a for a, b in zip(m_vals, m_vals[1:])))

        pulse = qa.independent_rect_pulse(10.0, 0.4)
        self.assertAlmostEqual(pulse["dc_a"], 4.0, places=12)
        self.assertAlmostEqual(pulse["rms_a"], 6.324555320336759, places=12)
        self.assertAlmostEqual(pulse["fundamental_rms_a"], 4.281258496040317, places=12)
        self.assertLess(abs(pulse["harmonic_rms"](5)), 1e-12)

        tank = qa.independent_llc_tank(10e-6, 100e-6, 100e-9)
        self.assertAlmostEqual(tank["fr_hz"], 159154.94309189534, places=6)
        self.assertAlmostEqual(tank["fp_hz"], 47987.02088783482, places=6)
        self.assertEqual(tank["k_ratio"], 10.0)
        self.assertEqual(tank["zr_ohm"], 10.0)

        project = json.loads(DEMO_PROJECT.read_text(encoding="utf-8")) if DEMO_PROJECT.exists() else qa._builtin_demo_project()
        pc = qa.independent_power_current_b(project)
        if not pc.get("missing"):
            self.assertAlmostEqual(pc["input_power_w"], 100.0 / 0.96, places=9)
            self.assertAlmostEqual(pc["output_current_a"], 100.0 / 12.0, places=9)
            self.assertAlmostEqual(pc["input_current_a"], (100.0 / 0.96) / 48.0, places=9)
            self.assertEqual(pc["turns_ratio"], 4.0)
            self.assertEqual(pc["volts_per_turn_v_per_turn"], 12.0)
            self.assertAlmostEqual(pc["volt_seconds_per_turn_vs"], 3e-5, places=12)
            self.assertAlmostEqual(pc["b_pk_t"], 0.1153846153846154, places=12)
            self.assertAlmostEqual(pc["delta_b_t"], 0.2307692307692308, places=12)

    # -- QA structure, three-state, missing modules, dynamic hand calc ------

    def test_run_qa_checks_structure_and_three_state(self) -> None:
        result = qa.run_qa_checks(modules=["qa", "via", "theory", "winding", "loss", "thermal"])
        self.assertIn(result["status"], qa.OVERALL_STATUSES)
        self.assertEqual(result["hardware_status"], "NOT_RELEASED")
        self.assertEqual(result["kind"], qa.KIND)
        self.assertNotEqual(result["status"], "VERIFIED")  # run_tests=False -> regression UNVERIFIED
        self.assertTrue(result["checks"])
        ids = [c["id"] for c in result["checks"]]
        self.assertEqual(len(ids), len(set(ids)), "check ids must be unique")
        for c in result["checks"]:
            self.assertIn(c["status"], qa.ISSUE_STATUSES)
            self.assertTrue(c["id"] and c["name"] and c["category"])
            self.assertIsInstance(c["detail"], str)
        counts = result["summary"]["by_status"]
        self.assertEqual(sum(counts.values()), result["summary"]["total"])
        self.assertEqual(result["summary"]["total"], len(result["checks"]))
        self.assertFalse(result["tests"]["run"])
        self.assertEqual(result["tests"]["source"], "not_run")
        cm = _check_map(result)
        # Self-checks must pass (independent formulas + template/quarantine).
        self.assertEqual(cm["qa.selfcheck.independent_formulas"]["status"], "PASS")
        self.assertEqual(cm["qa.selfcheck.l4_template_and_quarantine"]["status"], "PASS")
        # Independent hand-calc checks against existing modules must pass.
        for cid in (
            "calc.via_single_parallel.via_designer",
            "calc.via_single_parallel.design_theory",
            "calc.copper_temp.design_theory",
            "calc.power_current_b.design_theory",
            "calc.delta_t.design_theory",
            "calc.delta_t.thermal_coupled",
            "calc.dowell_classical.design_theory",
            "calc.dowell_classical.loss_analyzer",
            "calc.dowell_classical.winding_designer",
            "calc.dowell_monotonicity.loss_analyzer",
            "calc.copper_temp.loss_analyzer",
            "calc.duty_harmonics.loss_analyzer",
            "calc.no_fabricated_parasitics.design_theory",
            "calc.resonance.llc_analytical",
        ):
            self.assertIn(cid, cm)
            self.assertEqual(cm[cid]["status"], "PASS", f"{cid}: {cm[cid]['detail']}")
        # JSON strict serialization (no NaN/Infinity).
        text = json.dumps(result, ensure_ascii=False, allow_nan=False)
        self.assertIn('"hardware_status": "NOT_RELEASED"', text)

    def test_missing_modules_are_graceful_not_verified(self) -> None:
        # Unknown module identifier on the real root: listed, UNVERIFIED, no crash.
        unknown = qa.run_qa_checks(modules=["definitely_not_a_module_xyz"], run_tests=False)
        self.assertEqual(unknown["status"], "UNVERIFIED")
        self.assertIn("definitely_not_a_module_xyz", unknown["unknown_modules"])
        self.assertNotEqual(unknown["status"], "VERIFIED")

        # Empty temp root: every module missing -> no crash, status UNVERIFIED, missing list populated.
        with _temp_dir() as td:
            tmp = Path(td)
            res = qa.run_qa_checks(modules=None, root=tmp, run_tests=False)
            self.assertEqual(res["status"], "UNVERIFIED")
            self.assertEqual(len(res["missing_modules"]), 20)
            self.assertEqual(res["modules"]["theory"]["present"], False)
            cm = _check_map(res)
            self.assertEqual(cm["module.theory.files"]["status"], "UNVERIFIED")
            self.assertEqual(cm["calc.via_single_parallel.via_designer"]["status"], "UNVERIFIED")
            self.assertEqual(cm["stability.regression_tests"]["status"], "UNVERIFIED")
            self.assertIn(cm["data.l4_real_count_zero"]["status"], {"UNVERIFIED", "FAIL"})
            # The QA's own template self-check still runs without production modules.
            self.assertEqual(cm["qa.selfcheck.l4_template_and_quarantine"]["status"], "PASS")
            json.dumps(res, allow_nan=False)

    def test_custom_incomplete_project_is_unverified_not_crash(self) -> None:
        res = qa.run_qa_checks(project={"id": "QA-CUSTOM-INCOMPLETE"}, modules=["theory"], run_tests=False)
        self.assertIn(res["status"], qa.OVERALL_STATUSES)
        self.assertEqual(res["project_source"], "provided")
        cm = _check_map(res)
        self.assertEqual(cm["calc.power_current_b.design_theory"]["status"], "UNVERIFIED")
        self.assertEqual(cm["calc.delta_t.design_theory"]["status"], "UNVERIFIED")
        self.assertEqual(cm["calc.dowell_classical.design_theory"]["status"], "UNVERIFIED")
        self.assertFalse(res["tests"]["run"])
        json.dumps(res, allow_nan=False)

    # -- L4 template ---------------------------------------------------------

    def test_l4_template_has_no_real_measurements(self) -> None:
        tpl = qa.l4_template()
        self.assertIs(tpl["contains_real_measurements"], False)
        self.assertEqual(tpl["template_status"], "TEMPLATE_NOT_MEASUREMENT")
        self.assertEqual(tpl["hardware_status"], "NOT_RELEASED")
        self.assertEqual(tpl["safety_state"], "NOT_RELEASED")
        self.assertEqual(tpl["approval_state"], "PENDING")
        self.assertIs(tpl["energization_authorized"], False)
        self.assertGreaterEqual(len(tpl["required_approvals"]), 7)
        self.assertTrue(all(a["state"] == "PENDING" for a in tpl["required_approvals"]))
        self.assertEqual(set(tpl["supported_measurement_types"]), set(qa.L4_MEASUREMENT_TYPES))
        for t in ("dc_4wire", "ac_impedance", "short_circuit_lcr", "open_circuit_lcr", "temperature_rise", "thermal_resistance"):
            self.assertIn(t, tpl["supported_measurement_types"])
        sections = {s["section_id"]: s for s in tpl["measurement_sections"]}
        for sid in ("dc_resistance", "ac_resistance", "lcr_short_leakage", "lcr_open_magnetizing",
                    "lcr_table", "oscilloscope_waveform", "temperature", "efficiency"):
            self.assertIn(sid, sections)
            self.assertEqual(sections[sid]["status"], "TEMPLATE_NOT_MEASUREMENT")
            self.assertEqual(sections[sid]["approval_state"], "PENDING")
        # No numeric measurement values anywhere in the measurement field templates.
        def assert_no_numbers(value, path):
            if isinstance(value, bool) or value is None or isinstance(value, str):
                return
            if isinstance(value, (int, float)):
                self.fail(f"template measurement field contains numeric value at {path}: {value!r}")
            if isinstance(value, dict):
                for k, v in value.items():
                    assert_no_numbers(v, f"{path}.{k}")
            elif isinstance(value, list):
                for i, v in enumerate(value):
                    assert_no_numbers(v, f"{path}[{i}]")
        for sid, sec in sections.items():
            assert_no_numbers(sec.get("fields", {}), f"sections[{sid}].fields")
        # Key value slots must be empty placeholders / None.
        rdc = sections["dc_resistance"]["fields"]
        self.assertIsNone(rdc["value_si"])
        self.assertIsNone(rdc["reported_value"])
        self.assertEqual(rdc["unit"], "ohm")
        self.assertIsNone(rdc["uncertainty"]["standard_k1_si"])
        self.assertIsNone(rdc["temperature_k"])
        self.assertIsNone(rdc["conditions"]["frequency_hz"])
        # Requirements: SI, k=1 uncertainty, provenance source, raw SHA-256, strict mode.
        self.assertIn("k=1", tpl["uncertainty_requirements"]["standard_k1_si"])
        self.assertEqual(tpl["raw_file_requirements"]["min_raw_files"], 1)
        self.assertIn("64 lowercase hex", tpl["raw_file_requirements"]["sha256"])
        self.assertIn("source_ref", tpl["provenance_requirements"])
        self.assertIs(tpl["import_policy"]["writes_to_main_db"], False)
        self.assertIs(tpl["calibration_policy"]["calibration_performed_on_import"], False)
        self.assertEqual(tpl["calibration_policy"]["model_release_allowed"], False)
        # JSON strict serialization.
        json.dumps(tpl, ensure_ascii=False, allow_nan=False)

    def test_l4_template_matches_existing_intake_specs(self) -> None:
        import typing
        self.assertEqual(set(qa.L4_QUANTITY_RULES), set(l4m.QUANTITY_SPECS))
        for qty, rule in qa.L4_QUANTITY_RULES.items():
            spec = l4m.QUANTITY_SPECS[qty]
            self.assertEqual(rule["si_unit"], spec.si_unit)
            self.assertEqual(rule["measurement_types"], sorted(spec.measurement_types))
            self.assertEqual(rule["frequency_rule"], spec.frequency_rule)
            self.assertEqual(rule["sign"], spec.sign)
            self.assertEqual(set(rule["reported_units"]), set(spec.units))
            for unit, factor in rule["reported_units"].items():
                self.assertAlmostEqual(factor, spec.units[unit], places=15)
        self.assertEqual(set(qa.L4_MEASUREMENT_TYPES), set(typing.get_args(l4m.MeasurementType)))

    # -- L4 import / strict / quarantine / invalid records -------------------

    def test_l4_import_preflight_measured_no_db_write(self) -> None:
        rec = make_record()
        original = copy.deepcopy(rec)
        res = qa.import_l4_record(rec)
        self.assertEqual(rec, original, "import_l4_record must not mutate caller record")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "UNVERIFIED_L4_IMPORT")
        self.assertEqual(res["verification_status"], "UNVERIFIED_L4_IMPORT")
        self.assertFalse(res["formal_acceptance"])
        self.assertEqual(res["acceptance_status"], "PREFLIGHT_ONLY_NOT_FORMAL_ACCEPTANCE")
        self.assertFalse(res["db_written"])
        self.assertEqual(res["real_l4_count_in_db"], 0)
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["record_summary"]["target_quantity"], "r_dc")
        self.assertEqual(res["record_summary"]["value_si"], 0.00069)
        self.assertEqual(res["validated_record"]["unit"], "ohm")
        self.assertFalse(res["quarantined"])
        self.assertIn("dc_4wire", res["supported_measurement_types"])
        json.dumps(res, ensure_ascii=False, allow_nan=False)

    def test_l4_import_synthetic_quarantine_and_demo(self) -> None:
        syn = make_record("dc_4wire", synthetic=True)
        q = qa.import_l4_record(syn)
        self.assertFalse(q["ok"])
        self.assertEqual(q["status"], "SYNTHETIC_QUARANTINED")
        self.assertTrue(q["quarantined"])
        self.assertFalse(q["imported"])
        self.assertFalse(q["formal_acceptance"])
        self.assertEqual(q["verification_status"], "UNVERIFIED_L4_IMPORT")
        self.assertEqual(q["real_l4_count_in_db"], 0)

        demo = qa.import_l4_record(syn, demo_synthetic=True)
        self.assertTrue(demo["ok"])
        self.assertEqual(demo["status"], "SYNTHETIC_DEMO_ONLY")
        self.assertTrue(demo["demo_accepted"])
        self.assertTrue(demo["quarantined"])
        self.assertFalse(demo["formal_acceptance"])
        self.assertEqual(demo["verification_status"], "UNVERIFIED_L4_IMPORT")
        self.assertEqual(demo["acceptance_status"], "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT")

        strict_syn = qa.import_l4_record(syn, strict=True, demo_synthetic=True)
        self.assertFalse(strict_syn["ok"])
        self.assertEqual(strict_syn["status"], "SYNTHETIC_QUARANTINED")
        self.assertFalse(strict_syn["formal_acceptance"])

        # Synthetic tag hidden in notes on a MEASURED_L4 record is still quarantined.
        hidden = make_record()
        hidden["notes"] = "SYNTHETIC_ONLY demo tag inside measured data_class"
        hidden["provenance"]["note"] = "SYNTHETIC_DEMO_TAG"
        hq = qa.import_l4_record(hidden)
        self.assertEqual(hq["status"], "SYNTHETIC_QUARANTINED")
        self.assertFalse(hq["ok"])
        self.assertTrue(hq["synthetic_tags"])
        self.assertTrue(hq["errors"], "inconsistent data_class/tag should be reported")

    def test_l4_import_strict_hash_verification_and_paths(self) -> None:
        with _temp_dir() as td:
            raw_root = Path(td)
            raw_file = raw_root / "raw" / "qa_test_dc.csv"
            raw_file.parent.mkdir(parents=True, exist_ok=True)
            raw_file.write_bytes(RAW_BYTES)
            rec = make_record("dc_4wire")
            # Preflight with hash-present archive root still not formal acceptance.
            pf = qa.import_l4_record(rec, raw_files_dir=raw_root, strict=False)
            self.assertTrue(pf["ok"])
            self.assertEqual(pf["status"], "UNVERIFIED_L4_IMPORT")
            self.assertFalse(pf["formal_acceptance"])
            self.assertEqual(pf["acceptance_status"], "PREFLIGHT_ONLY_NOT_FORMAL_ACCEPTANCE")
            self.assertTrue(all(c["status"] == "HASH_VERIFIED" for c in pf["raw_file_checks"]))

            strict_ok = qa.import_l4_record(rec, raw_files_dir=raw_root, strict=True)
            self.assertTrue(strict_ok["ok"], strict_ok["errors"])
            self.assertEqual(strict_ok["status"], "UNVERIFIED_L4_IMPORT")
            self.assertTrue(strict_ok["formal_acceptance"])
            self.assertEqual(strict_ok["acceptance_status"], "STRICT_INTAKE_ACCEPTED_RAW_HASH_VERIFIED")
            self.assertEqual(strict_ok["verification_status"], "UNVERIFIED_L4_IMPORT")
            self.assertEqual(strict_ok["real_l4_count_in_db"], 0)
            self.assertFalse(strict_ok["db_written"])
            self.assertEqual(strict_ok["raw_file_checks"][0]["status"], "HASH_VERIFIED")

            # Strict requires raw_files_dir.
            no_root = qa.import_l4_record(rec, raw_files_dir=None, strict=True)
            self.assertFalse(no_root["ok"])
            self.assertEqual(no_root["status"], "REJECTED")
            self.assertTrue(no_root["errors"])

            # Tampered file / wrong size -> hash or size mismatch rejection.
            raw_file.write_bytes(RAW_BYTES + b"tampered")
            tampered = qa.import_l4_record(rec, raw_files_dir=raw_root, strict=True)
            self.assertFalse(tampered["ok"])
            self.assertEqual(tampered["status"], "REJECTED")
            self.assertTrue(any("mismatch" in e.lower() or "sha" in e.lower() for e in tampered["errors"]))
            raw_file.write_bytes(RAW_BYTES)
            bad_size = make_record("dc_4wire", raw_size=len(RAW_BYTES) + 1)
            size_res = qa.import_l4_record(bad_size, raw_files_dir=raw_root, strict=True)
            self.assertFalse(size_res["ok"])
            self.assertEqual(size_res["status"], "REJECTED")

            # Missing file under root -> strict rejection, preflight warning only.
            missing_rec = make_record("dc_4wire", raw_path="raw/does_not_exist.csv")
            missing_strict = qa.import_l4_record(missing_rec, raw_files_dir=raw_root, strict=True)
            self.assertFalse(missing_strict["ok"])
            self.assertEqual(missing_strict["status"], "REJECTED")
            missing_pf = qa.import_l4_record(missing_rec, raw_files_dir=raw_root, strict=False)
            self.assertTrue(missing_pf["ok"])
            self.assertFalse(missing_pf["formal_acceptance"])
            self.assertTrue(missing_pf["warnings"])

            # Strict QA gates: provenance source and non-zero k=1 uncertainty required.
            no_prov = make_record("dc_4wire")
            no_prov.pop("provenance")
            np_res = qa.import_l4_record(no_prov, raw_files_dir=raw_root, strict=True)
            self.assertFalse(np_res["ok"])
            self.assertTrue(any("source_ref" in e or "provenance" in e for e in np_res["errors"]))
            zero_u = make_record("dc_4wire")
            zero_u["uncertainty"]["standard_k1_si"] = 0.0
            zero_u["uncertainty"]["expanded_si"] = 0.0
            zu_strict = qa.import_l4_record(zero_u, raw_files_dir=raw_root, strict=True)
            self.assertFalse(zu_strict["ok"])
            self.assertTrue(any("standard_k1_si" in e for e in zu_strict["errors"]))
            zu_pf = qa.import_l4_record(zero_u, raw_files_dir=None, strict=False)
            self.assertTrue(zu_pf["ok"])
            self.assertTrue(any("standard_k1_si" in w for w in zu_pf["warnings"]))

    def test_l4_import_rejects_invalid_records(self) -> None:
        def reject(rec, **kwargs):
            res = qa.import_l4_record(rec, **kwargs)
            self.assertFalse(res["ok"], f"expected reject, got ok: {res}")
            self.assertEqual(res["status"], "REJECTED")
            self.assertTrue(res["errors"])
            return res

        reject(None)  # type: ignore[arg-type]
        reject(["not", "a", "dict"])  # type: ignore[arg-type]

        bad_unit = make_record()
        bad_unit["unit"] = "mohm"  # SI unit required
        reject(bad_unit)

        neg = make_record()
        neg["value_si"] = -0.001
        neg.pop("reported_value"); neg.pop("reported_unit"); neg.pop("unit_conversion")
        reject(neg)

        nan = make_record()
        nan["value_si"] = float("nan")
        reject(nan)

        inf = make_record()
        inf["value_si"] = float("inf")
        reject(inf)

        bool_value = make_record()
        bool_value["value_si"] = True
        reject(bool_value)

        inconsistent_conv = make_record()
        inconsistent_conv["value_si"] = 0.0007  # reported 0.69 mohm -> 0.00069 ohm
        reject(inconsistent_conv)

        bad_unc = make_record()
        bad_unc["uncertainty"]["expanded_si"] = 1.0  # != 2 * 8e-6
        reject(bad_unc)

        missing_unc = make_record()
        missing_unc.pop("uncertainty")
        reject(missing_unc)

        missing_raw = make_record()
        missing_raw["raw_files"] = []
        reject(missing_raw)

        placeholder_sha = make_record(raw_sha="0" * 64)
        reject(placeholder_sha)

        bad_status = make_record()
        bad_status["verification_status"] = "VERIFIED"
        reject(bad_status)

        wrong_type = make_record()
        wrong_type["conditions"]["measurement_type"] = "ac_impedance"
        wrong_type["conditions"]["frequency_hz"] = 100000.0
        reject(wrong_type)

        wrong_freq = make_record()
        wrong_freq["conditions"]["frequency_hz"] = 100000.0
        reject(wrong_freq)

        abs_path = make_record(raw_path="C:/Users/qa/raw.csv")
        reject(abs_path)

        traversal = make_record(raw_path="../outside.csv")
        reject(traversal)

        # Top-level measurement_type convenience + single-item list accepted.
        conv = make_record()
        mt = conv["conditions"].pop("measurement_type")
        conv["measurement_type"] = mt
        ok_conv = qa.import_l4_record(conv)
        self.assertTrue(ok_conv["ok"], ok_conv["errors"])
        conv_list = make_record()
        mt = conv_list["conditions"].pop("measurement_type")
        conv_list["measurement_type"] = [mt]
        ok_list = qa.import_l4_record(conv_list)
        self.assertTrue(ok_list["ok"], ok_list["errors"])
        conv_multi = make_record()
        mt = conv_multi["conditions"].pop("measurement_type")
        conv_multi["measurement_type"] = ["dc_4wire", "ac_impedance"]
        mult = reject(conv_multi)
        self.assertTrue(any("supported types" in e for e in mult["errors"]))

    def test_l4_import_supports_all_measurement_types(self) -> None:
        kinds = ["dc_4wire", "ac_impedance", "ac_impedance_ratio", "short_circuit_lcr",
                 "open_circuit_lcr", "temperature_rise", "thermal_resistance"]
        seen_types = set()
        for kind in kinds:
            rec = make_record(kind, measurement_id=f"QA-TEST-{kind.upper()}")
            res = qa.import_l4_record(rec)
            self.assertTrue(res["ok"], f"{kind}: {res['errors']}")
            self.assertEqual(res["status"], "UNVERIFIED_L4_IMPORT")
            self.assertEqual(res["errors"], [])
            seen_types.add(rec["conditions"]["measurement_type"])
        self.assertEqual(seen_types, set(qa.L4_MEASUREMENT_TYPES))

    # -- calibration readiness ----------------------------------------------

    def test_calibration_readiness_process_only(self) -> None:
        empty = qa.calibration_readiness([])
        self.assertEqual(empty["status"], "NO_REAL_L4_DATA_PROCESS_ONLY")
        self.assertFalse(empty["calibration_performed"])
        self.assertEqual(empty["calibration_claim"], "NONE")
        self.assertFalse(empty["model_released"])
        self.assertFalse(empty["can_calibrate"])
        self.assertEqual(empty["hardware_status"], "NOT_RELEASED")
        self.assertEqual(empty["real_l4_count_in_db"], 0)
        self.assertTrue(empty["missing_for_calibration"])
        self.assertEqual(empty["observational_summary"], [])
        json.dumps(empty, allow_nan=False)

        syn_only = qa.calibration_readiness([make_record(synthetic=True)])
        self.assertEqual(syn_only["status"], "NO_REAL_L4_DATA_PROCESS_ONLY")
        self.assertEqual(syn_only["synthetic_quarantined_count"], 1)
        self.assertEqual(syn_only["valid_unverified_count"], 0)
        self.assertEqual(syn_only["observational_summary"], [])
        self.assertFalse(syn_only["calibration_performed"])

        rec1 = make_record("dc_4wire", measurement_id="QA-OBS-1")
        rec2 = make_record("ac_impedance", measurement_id="QA-OBS-2")
        obs = qa.calibration_readiness([rec1, rec2, make_record(synthetic=True, measurement_id="QA-SYN-1"), {"bad": "record"}])
        self.assertEqual(obs["status"], "UNVERIFIED_L4_OBSERVATION_ONLY")
        self.assertFalse(obs["calibration_performed"])
        self.assertEqual(obs["calibration_claim"], "NONE")
        self.assertFalse(obs["model_released"])
        self.assertFalse(obs["can_calibrate"])
        self.assertEqual(obs["valid_unverified_count"], 2)
        self.assertEqual(obs["synthetic_quarantined_count"], 1)
        self.assertEqual(obs["rejected_count"], 1)
        self.assertEqual(len(obs["observational_summary"]), 2)
        by_qty = {item["target_quantity"]: item for item in obs["observational_summary"]}
        self.assertEqual(by_qty["r_dc"]["n"], 1)
        self.assertAlmostEqual(by_qty["r_dc"]["median_si"], 0.00069)
        self.assertEqual(by_qty["r_ac"]["unit"], "ohm")
        self.assertIn("NOT_CALIBRATION", by_qty["r_dc"]["label"])
        self.assertTrue(obs["missing_for_calibration"])
        self.assertTrue(any("never calibrates" in n for n in obs["notes"]))
        self.assertTrue(all(o["verification_status"] == "UNVERIFIED_L4_IMPORT" for o in obs["observations"]))
        with self.assertRaises(ValueError):
            qa.calibration_readiness({"not": "a list"})  # type: ignore[arg-type]

    # -- validation matrix ---------------------------------------------------

    def test_validation_matrix_does_not_hardcode_pass(self) -> None:
        vm = qa.build_validation_matrix()
        self.assertEqual(vm["task_count"], 20)
        self.assertEqual([t["task_id"] for t in vm["tasks"]], [f"{i:02d}" for i in range(1, 21)])
        self.assertEqual(vm["hardware_status"], "NOT_RELEASED")
        self.assertEqual(vm["status_counts"]["VERIFIED"], 0)
        self.assertEqual(vm["overall_status"], "UNVERIFIED")
        for t in vm["tasks"]:
            self.assertEqual(t["status"], "UNVERIFIED")
            self.assertNotEqual(t["status"], "VERIFIED")
            self.assertIn(t["disk_state"], {"PRESENT", "PARTIAL", "MISSING"})
            self.assertTrue(t["acceptance"])
        roles = {t["task_id"]: t["role"] for t in vm["tasks"]}
        self.assertEqual(roles["07"], "过孔设计与优化")
        self.assertEqual(roles["20"], "独立验收、实验与质量控制")
        json.dumps(vm, ensure_ascii=False, allow_nan=False)

        passed = qa.build_validation_matrix({
            "03": "VERIFIED",
            "T07": {"status": "PASS", "notes": "unit evidence"},
            "18": "FAILED",
            "not_a_task": "VERIFIED",
        })
        by_key = {t["key"]: t for t in passed["tasks"]}
        self.assertEqual(by_key["theory"]["status"], "VERIFIED")
        self.assertEqual(by_key["theory"]["status_source"], "passed_in_with_disk_evidence")
        self.assertEqual(by_key["via"]["status"], "VERIFIED")
        self.assertEqual(by_key["via"]["declared_status"], "PASS")
        self.assertEqual(by_key["optimization"]["status"], "FAILED")
        self.assertEqual(passed["overall_status"], "FAILED")
        self.assertIn("not_a_task", passed["ignored_module_status_keys"])
        self.assertEqual(passed["status_counts"]["VERIFIED"], 2)
        self.assertEqual(passed["status_counts"]["FAILED"], 1)

        # Passed-in VERIFIED cannot override missing deliverables on an empty root.
        with _temp_dir() as td:
            empty = qa.build_validation_matrix({"03": "VERIFIED", "07": "VERIFIED"}, root=Path(td))
            self.assertEqual(empty["status_counts"]["VERIFIED"], 0)
            self.assertEqual(empty["overall_status"], "UNVERIFIED")
            by_key2 = {t["key"]: t for t in empty["tasks"]}
            self.assertEqual(by_key2["theory"]["status"], "UNVERIFIED")
            self.assertEqual(by_key2["theory"]["status_source"], "passed_in_downgraded")
            self.assertEqual(by_key2["theory"]["disk_state"], "MISSING")
            self.assertTrue(by_key2["theory"]["missing_required"])
            # PASS/COMPLETED normalize to VERIFIED only when deliverables exist.
            norm = qa.build_validation_matrix({"03": {"status": "completed", "notes": "ok"}}, root=Path(td))
            self.assertEqual({t["key"]: t for t in norm["tasks"]}["theory"]["status"], "UNVERIFIED")

    # -- data authenticity / leakage (temp synthetic DBs) --------------------

    def _make_main_db(self, path: Path, *, with_l4: bool = False) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.unlink()
        con = sqlite3.connect(str(path))
        try:
            con.execute("CREATE TABLE samples (sample_id TEXT, tier TEXT, target_value REAL, target_unit TEXT)")
            con.execute("INSERT INTO samples VALUES ('s1','L1_DOWELL',1.01,'1')")
            con.execute("INSERT INTO samples VALUES ('s2','L2_FEMM_2D',1.2,'1')")
            if with_l4:
                con.execute("INSERT INTO samples VALUES ('s3','L4_EXPERIMENT',0.69,'ohm')")
            con.commit()
        finally:
            con.close()

    def test_run_qa_checks_l4_db_count_readonly(self) -> None:
        with _temp_dir() as td:
            tmp = Path(td)
            db = tmp / "databases" / "simulation_factory.sqlite"
            self._make_main_db(db)
            before = qa._sha256_file(db)
            res = qa.run_qa_checks(modules=["qa"], root=tmp, run_tests=False)
            cm = _check_map(res)
            self.assertEqual(cm["data.l4_real_count_zero"]["status"], "PASS", cm["data.l4_real_count_zero"]["detail"])
            self.assertEqual(res["l4"]["real_l4_total"], 0)
            self.assertEqual(qa._sha256_file(db), before)
            # No unexpected files created next to the DB.
            self.assertEqual(sorted(p.name for p in db.parent.iterdir()), ["simulation_factory.sqlite"])

            self._make_main_db(db, with_l4=True)
            before2 = qa._sha256_file(db)
            res2 = qa.run_qa_checks(modules=["qa"], root=tmp, run_tests=False)
            cm2 = _check_map(res2)
            self.assertEqual(cm2["data.l4_real_count_zero"]["status"], "FAIL")
            self.assertEqual(res2["l4"]["real_l4_total"], 1)
            self.assertEqual(qa._sha256_file(db), before2)

    def _make_datalab_db(self, root: Path, *, leak_family: bool = False, dup_design: bool = False,
                         unverified_train: bool = False) -> None:
        dl = root / "artifacts" / "v1_studio" / "data_lab"
        dl.mkdir(parents=True, exist_ok=True)
        db = dl / "research.sqlite"
        con = sqlite3.connect(str(db))
        try:
            con.executescript(
                """
                CREATE TABLE samples (
                  sample_uid TEXT PRIMARY KEY, origin_sample_id TEXT, tier TEXT, target_name TEXT,
                  target_value REAL, target_unit TEXT, params_json TEXT, group_id TEXT, geometry_family TEXT,
                  split TEXT, verified INTEGER, state TEXT, solver TEXT, source TEXT, metadata_json TEXT
                );
                CREATE TABLE datasets (
                  dataset_id TEXT PRIMARY KEY, name TEXT, tier TEXT, target_name TEXT, status TEXT, data_hash TEXT,
                  n_samples INTEGER, n_usable INTEGER, n_excluded INTEGER, feature_names_json TEXT,
                  split_summary_json TEXT, groups_json TEXT, sample_ids_json TEXT, details_json TEXT, created_at TEXT
                );
                CREATE TABLE models (
                  model_uid TEXT PRIMARY KEY, model_id TEXT, version TEXT, name TEXT, kind TEXT, algorithm TEXT,
                  target_name TEXT, status TEXT, scope TEXT, artifact_path TEXT, metadata_json TEXT, metrics_json TEXT,
                  domain_json TEXT, data_hash TEXT, source_hash TEXT, code_sha256 TEXT, dataset_id TEXT,
                  created_at TEXT, notes TEXT
                );
                """
            )
            rows = [
                ("id_fit1", "FIT", "r1_rect", {"pattern": "rect", "n_cols": 2, "n_rows": 1, "pitch_x_mm": 1.0}, 1),
                ("id_val1", "VAL", "r2_rect", {"pattern": "rect", "n_cols": 2, "n_rows": 2, "pitch_x_mm": 1.0}, 1),
                ("id_test1", "TEST", "r3_staggered", {"pattern": "staggered", "n_cols": 2, "n_rows": 3, "pitch_x_mm": 1.0}, 1),
                ("id_hold1", "VERIFY", "r3_staggered", {"pattern": "staggered", "n_cols": 3, "n_rows": 3, "pitch_x_mm": 1.0}, 1),
            ]
            if leak_family:
                rows.append(("id_test2", "TEST", "r1_rect", {"pattern": "rect", "n_cols": 4, "n_rows": 1, "pitch_x_mm": 1.2}, 1))
            if dup_design:
                rows.append(("id_test3", "TEST", "r3_staggered", {"pattern": "rect", "n_cols": 2, "n_rows": 1, "pitch_x_mm": 1.0}, 1))
            if unverified_train:
                rows[0] = ("id_fit1", "FIT", "r1_rect", {"pattern": "rect", "n_cols": 2, "n_rows": 1, "pitch_x_mm": 1.0}, 0)
            for i, (sid, split, fam, params, verified) in enumerate(rows):
                con.execute(
                    "INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        f"local:{sid}", sid, "L2_FEMM_2D", "geometry_factor_total", 1.2 + i * 0.01, "1",
                        json.dumps(params), fam, fam, split, verified, "PASSED", "FEMM_CURRENT_FLOW", "test", "{}",
                    ),
                )
            split_summary = {
                "FIT": {"sample_ids": ["id_fit1"], "groups": ["r1_rect"]},
                "VAL": {"sample_ids": ["id_val1"], "groups": ["r2_rect"]},
                "TEST": {"sample_ids": ["id_test1"] + (["id_test2"] if leak_family else []) + (["id_test3"] if dup_design else [])},
                "HOLDOUT": {"sample_ids": ["id_hold1"], "groups": ["r3_staggered"]},
            }
            details = {"leakage": {"train_eval_group_overlap": [], "test_holdout_group_overlap": ["r3_staggered"], "duplicate_designs_removed": 0}}
            all_ids = [sid for block in split_summary.values() for sid in block["sample_ids"]]
            con.execute(
                "INSERT INTO datasets VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "ds_test", "test_ds", "L2_FEMM_2D", "geometry_factor_total", "READY", "hash", len(all_ids), len(all_ids), 0,
                    "[]", json.dumps(split_summary), json.dumps({"train": ["r1_rect", "r2_rect"], "test": ["r3_staggered"]}),
                    json.dumps(all_ids), json.dumps(details), "2026-12-30T00:00:00Z",
                ),
            )
            meta = {
                "training_sample_ids": ["id_fit1"],
                "val_sample_ids": ["id_val1"],
                "test_sample_ids": ["id_test1"] + (["id_test2"] if leak_family else []) + (["id_test3"] if dup_design else []),
                "holdout_sample_ids": ["id_hold1"],
                "dataset_id": "ds_test",
                "target_unit": "1",
                "hardware": "NOT_RELEASED",
                "never_released": True,
            }
            con.execute(
                "INSERT INTO models VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "data_lab:v001", "via-coupon-kgeom-dc-datalab", "v001", "test", "data_lab", "gpr",
                    "geometry_factor_total", "UNVERIFIED", "DC_L2_COUPON_KGEOM_ONLY", None, json.dumps(meta), "{}", "{}",
                    "hash", "srchash", "codehash", "ds_test", "2026-12-30T00:00:00Z", "test",
                ),
            )
            con.commit()
        finally:
            con.close()

    def test_run_qa_checks_detects_leakage_and_unverified_training(self) -> None:
        with _temp_dir() as td:
            tmp = Path(td)
            self._make_datalab_db(tmp)
            db = tmp / "artifacts" / "v1_studio" / "data_lab" / "research.sqlite"
            before = qa._sha256_file(db)
            res = qa.run_qa_checks(modules=["qa"], root=tmp, run_tests=False)
            cm = _check_map(res)
            self.assertEqual(cm["data.training_leakage"]["status"], "PASS", cm["data.training_leakage"]["detail"])
            self.assertEqual(cm["data.unverified_not_in_training"]["status"], "PASS")
            self.assertEqual(qa._sha256_file(db), before)

        with _temp_dir() as td:
            tmp = Path(td)
            self._make_datalab_db(tmp, leak_family=True)
            res = qa.run_qa_checks(modules=["qa"], root=tmp, run_tests=False)
            cm = _check_map(res)
            self.assertEqual(cm["data.training_leakage"]["status"], "FAIL")
            self.assertIn("same family", cm["data.training_leakage"]["detail"])

        with _temp_dir() as td:
            tmp = Path(td)
            self._make_datalab_db(tmp, dup_design=True)
            res = qa.run_qa_checks(modules=["qa"], root=tmp, run_tests=False)
            cm = _check_map(res)
            self.assertEqual(cm["data.training_leakage"]["status"], "FAIL")
            self.assertIn("duplicate physical design", cm["data.training_leakage"]["detail"])

        with _temp_dir() as td:
            tmp = Path(td)
            self._make_datalab_db(tmp, unverified_train=True)
            res = qa.run_qa_checks(modules=["qa"], root=tmp, run_tests=False)
            cm = _check_map(res)
            self.assertEqual(cm["data.unverified_not_in_training"]["status"], "FAIL")
            self.assertEqual(cm["data.training_leakage"]["status"], "FAIL")

    # -- real repository data checks (read-only) -----------------------------

    def test_real_repository_data_checks_pass_read_only(self) -> None:
        res = qa.run_qa_checks(modules=["qa"], run_tests=False)
        cm = _check_map(res)
        for cid in ("data.l4_real_count_zero", "data.training_leakage",
                    "data.unverified_not_in_training", "data.pm020_consistency"):
            self.assertEqual(cm[cid]["status"], "PASS", f"{cid}: {cm[cid]['detail']}")
        self.assertEqual(res["l4"]["real_l4_total"], 0)
        self.assertEqual(res["hardware_status"], "NOT_RELEASED")
        # All data-lab model records keep research-only statuses; no L4 samples exist.
        self.assertEqual(cm["data.labels_and_units"]["status"], "PASS")
        json.dumps(res, ensure_ascii=False, allow_nan=False)

    # -- optional live test subset ------------------------------------------

    def test_run_qa_checks_live_test_subset(self) -> None:
        res = qa.run_qa_checks(
            modules=["qa"],
            run_tests=True,
            test_modules=["tests.test_studio_qa.StudioQATest.test_00_fast_smoke_for_regression_runner"],
            test_timeout_s=120.0,
        )
        cm = _check_map(res)
        self.assertTrue(res["tests"]["run"])
        self.assertEqual(res["tests"]["source"], "live_run")
        self.assertEqual(res["tests"]["returncode"], 0)
        self.assertEqual(res["tests"]["tests_ran"], 1)
        self.assertEqual(cm["stability.regression_tests"]["status"], "PASS", cm["stability.regression_tests"]["detail"])
        # Other unexecuted/incomplete checks still prevent an overall VERIFIED.
        self.assertIn(res["status"], qa.OVERALL_STATUSES)

        none_selected = qa.run_qa_checks(modules=["qa"], run_tests=True, test_modules=[], test_timeout_s=30.0)
        cm2 = _check_map(none_selected)
        self.assertFalse(none_selected["tests"]["run"])
        self.assertEqual(cm2["stability.regression_tests"]["status"], "UNVERIFIED")
        self.assertNotEqual(none_selected["status"], "VERIFIED")

    # -- report writer confinement ------------------------------------------

    def test_write_qa_report_confined_to_qa_dir(self) -> None:
        result = {"status": "UNVERIFIED", "hardware_status": "NOT_RELEASED", "summary": {"total": 0}, "checks": []}
        with _temp_dir() as td:
            qa_dir = Path(td) / "qa"
            out_json = qa.write_qa_report(result, "qa_result.json", qa_dir=qa_dir)
            self.assertTrue(out_json["ok"])
            p = Path(out_json["path"])
            self.assertTrue(p.exists())
            self.assertTrue(p.resolve().is_relative_to(qa_dir.resolve()))
            self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["status"], "UNVERIFIED")
            self.assertEqual(out_json["sha256"], hashlib.sha256(p.read_bytes()).hexdigest())
            out_md = qa.write_qa_report(result, "sub/report.md", qa_dir=qa_dir)
            self.assertTrue(Path(out_md["path"]).exists())
            self.assertIn("NOT_RELEASED", Path(out_md["path"]).read_text(encoding="utf-8"))
            self.assertEqual(out_md["format"], "markdown")
            # Escapes are rejected and write nothing outside qa_dir.
            with self.assertRaises(ValueError):
                qa.write_qa_report(result, "../escape.json", qa_dir=qa_dir)
            with self.assertRaises(ValueError):
                qa.write_qa_report(result, Path(td) / "escape2.json", qa_dir=qa_dir)
            self.assertFalse((Path(td) / "escape2.json").exists())
            self.assertFalse((Path(td) / "escape.json").exists())
        # Default QA directory also rejects an escape path without writing.
        with self.assertRaises(ValueError):
            qa.write_qa_report(result, "../../outside_qa_report.json")
        with self.assertRaises(ValueError):
            qa.write_qa_report(result, Path(r"D:/Temp/19863/opencode/outside_qa_report.json"))

    # -- static constraints: no network/solver imports, no DB writes ---------

    def test_qa_module_has_no_network_solver_or_db_write_code(self) -> None:
        source = QA_MODULE.read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden = {"requests", "urllib", "http", "httpx", "aiohttp", "socket", "pyfemm", "win32com",
                     "pyaedt", "ansys", "plecs", "websocket", "websockets"}
        all_imports: set[str] = set()
        top_level_imports: set[str] = set()
        sql_like: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    all_imports.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    all_imports.add(node.module.split(".")[0])
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                s = node.value.strip()
                if s.upper().startswith(("INSERT ", "UPDATE ", "DELETE ", "DROP ", "ALTER ", "CREATE ", "REPLACE ")):
                    sql_like.append(s[:60])
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top_level_imports.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                top_level_imports.add(node.module.split(".")[0])
        self.assertFalse(all_imports & forbidden, f"forbidden imports found: {all_imports & forbidden}")
        self.assertNotIn("subprocess", top_level_imports, "subprocess must only be imported lazily for the optional test runner")
        self.assertEqual(sql_like, [], f"SQL write statements found in QA module: {sql_like}")
        self.assertIn("mode=ro&immutable=1", source)
        self.assertIn("PRAGMA query_only = ON", source)
        self.assertIn("os.replace", source)  # atomic report write
        self.assertIn("write_qa_report may only write inside artifacts/v1_studio/qa/", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
