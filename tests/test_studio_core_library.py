"""Tests for the Studio V1 core/material library and selection screening.

All tests are offline: no solver, network, RPC or hardware access is used.
The real v013 Steinmetz dataset is only read; temporary files live in the
system temp directory and never in the repository.  Teaching-example core
values are software fixtures explicitly flagged TEACHING_EXAMPLE_ASSUMPTION,
not manufacturer geometry.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import math
import socket
import tempfile
import unittest
from pathlib import Path

from planarmag.analytical.core_materials import (
    ALLOWED_VERIFICATION_STATUSES,
    load_steinmetz_records,
    steinmetz_loss_density,
)
from planarmag.studio import core_library as cl

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "src" / "planarmag" / "studio" / "core_library.py"
DATASET_PATH = ROOT / "datasets" / "core_loss" / "steinmetz_parameters_v013.jsonl"
DATASET_SHA256 = "42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553"
EXPECTED_MATERIALS = {
    "3C90",
    "3C94",
    "3C95",
    "3C96",
    "3C98",
    "3F3",
    "3F4",
    "3F36",
    "N87",
    "PC95",
}
EXPECTED_TEACHING_IDS = {
    "teach_e_small_3c90",
    "teach_e_medium_3c94",
    "teach_e_large_3c95",
    "teach_etd_low_3c96",
    "teach_etd_medium_3c98",
    "teach_etd_large_3c96",
    "teach_eq_low_pc95",
    "teach_eq_medium_3c96",
    "teach_ui_slim_3f3",
    "teach_ui_wide_3f36",
    "teach_eq_hf_3f4",
    "teach_ui_micro_n87",
}
REQUIRED_CORE_KEYS = {
    "core_id",
    "name",
    "shape",
    "material",
    "ae_m2",
    "aw_m2",
    "ve_m3",
    "le_m",
    "area_product_m4",
    "source",
    "data_status",
    "verification_status",
    "assumptions",
    "warnings",
}
FORBIDDEN_IMPORT_ROOTS = {
    "requests",
    "urllib",
    "http",
    "socket",
    "pyfemm",
    "win32com",
    "subprocess",
    "ctypes",
    "anthropic",
    "openai",
}


def base_requirements(**overrides: object) -> dict[str, object]:
    req: dict[str, object] = {
        "output_power_w": 300.0,
        "frequency_hz": 100000.0,
        "input_voltage_v": 400.0,
        "output_voltage_v": 12.0,
        "bmax_t": 0.15,
        "current_density_a_mm2": 4.0,
        "fill_factor": 0.3,
        "efficiency": 1.0,
        "ambient_c": 25.0,
        "max_temp_c": 100.0,
    }
    req.update(overrides)
    return req


def custom_pc95_geometry(**overrides: object) -> dict[str, object]:
    kwargs: dict[str, object] = {
        "core_id": "user_pc95_like",
        "name": "User imported PC95-like core",
        "shape": "EQ",
        "material": "PC95",
        "ae_m2": 70.0e-6,
        "aw_m2": 140.0e-6,
        "ve_m3": 70.0e-6 * 52.0e-3,
        "le_m": 52.0e-3,
        "source": "User-declared datasheet reference: Example Ferrite EQ70 rev A p.2 (to be verified)",
        "width_m": 0.026,
        "depth_m": 0.020,
        "height_m": 0.010,
    }
    kwargs.update(overrides)
    return cl.make_core_record(**kwargs)  # type: ignore[arg-type]


class JsonAssertions(unittest.TestCase):
    def assert_json_roundtrip(self, obj: object) -> str:
        text = json.dumps(obj, ensure_ascii=False, allow_nan=False)
        self.assertEqual(json.loads(text), obj)
        return text


class MaterialLibraryTests(JsonAssertions):
    def test_v013_materials_load_without_crash_and_are_vendor_labelled(self) -> None:
        sha_before = hashlib.sha256(DATASET_PATH.read_bytes()).hexdigest()
        self.assertEqual(sha_before, DATASET_SHA256)
        materials = cl.list_materials()
        self.assertGreaterEqual(len(materials), 10)
        self.assertEqual(len(materials), 10)
        self.assertEqual({m["material"] for m in materials}, EXPECTED_MATERIALS)
        self.assertEqual(sum(m["record_count"] for m in materials), 41)
        for material in materials:
            self.assertEqual(material["data_status"], cl.MATERIAL_DATA_STATUS)
            self.assertEqual(material["data_status"], "VENDOR_PUBLISHED_FIT_REFERENCE")
            self.assertIn(material["verification_status"], ALLOWED_VERIFICATION_STATUSES)
            self.assertEqual(material["verification_statuses"], [material["verification_status"]])
            self.assertEqual(material["hardware"], "NOT_RELEASED")
            self.assertTrue(material["sources"])
            self.assertEqual(len(material["sources"]), material["record_count"])
            for source in material["sources"]:
                self.assertTrue(source["source_url"].startswith("https://"))
                self.assertIn(source["verification_status"], ALLOWED_VERIFICATION_STATUSES)
            self.assertTrue(material["warnings"])
            self.assertFalse(material["warnings"][0].startswith("TEACHING"))
            self.assertEqual(len(material["records"]), material["record_count"])
            self.assertEqual(len(material["steinmetz_parameters"]), material["record_count"])
            # Vendor data must never be labelled as a teaching example.
            self.assertNotEqual(material["data_status"], cl.TEACHING_DATA_STATUS)
            self.assertTrue(material["limits"])
        sha_after = hashlib.sha256(DATASET_PATH.read_bytes()).hexdigest()
        self.assertEqual(sha_before, sha_after)

    def test_no_default_material_and_unknown_materials_are_unverified(self) -> None:
        for bad in ("", "   ", None):
            with self.assertRaises(ValueError):
                cl.get_material(bad)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            cl.list_materials(temperature_c="100")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            cl.list_materials(temperature_c=True)  # type: ignore[arg-type]

        missing = cl.get_material("3C97")
        self.assertFalse(missing["found"])
        self.assertEqual(missing["status"], "UNVERIFIED")
        self.assertEqual(missing["error"], "unknown_material")
        self.assertEqual(set(missing["available_materials"]), EXPECTED_MATERIALS)
        self.assertTrue(missing["warnings"])
        self.assertEqual(missing["hardware"], "NOT_RELEASED")
        self.assertEqual(cl.list_materials(material="no-such-material"), [])
        self.assertEqual(cl.list_materials(material="pc95")[0]["material"], "PC95")

        no_temp = cl.get_material("PC95")
        self.assertTrue(no_temp["found"])
        self.assertEqual(no_temp["status"], "TEMPERATURE_NOT_SPECIFIED")
        self.assertIsNone(no_temp["temperature_applicability"]["temperature_covered"])
        self.assertIsNone(no_temp["temperature_applicability"]["queried_temperature_c"])
        for record in no_temp["records"]:
            self.assertIsNone(record["k_si_at_queried_temperature"])

    def test_temperature_applicability_discrete_and_polynomial(self) -> None:
        pc95_100 = cl.get_material("PC95", 100)
        self.assertEqual(pc95_100["status"], "APPLICABLE_AT_TEMPERATURE")
        self.assertEqual(pc95_100["temperature_model"], "discrete_exact")
        self.assertTrue(pc95_100["temperature_applicability"]["temperature_covered"])
        self.assertEqual(
            pc95_100["temperature_applicability"]["matching_record_ids"],
            ["tdk_pc95_100c"],
        )
        self.assertEqual(
            pc95_100["temperature_applicability"]["discrete_temperatures_c"],
            [25.0, 60.0, 80.0, 100.0, 120.0, 140.0],
        )
        pc95_100c = next(r for r in pc95_100["records"] if r["record_id"] == "tdk_pc95_100c")
        self.assertEqual(pc95_100c["alpha"], 1.903)
        self.assertEqual(pc95_100c["beta"], 2.664)
        self.assertAlmostEqual(
            pc95_100c["k_si_at_queried_temperature"], 0.005247559005733246, places=15
        )
        self.assertEqual(
            pc95_100c["k_source_at_queried_temperature"],
            "dataset_stored_k_si_at_discrete_temperature",
        )
        self.assertAlmostEqual(pc95_100c["stored_k_si"], 0.005247559005733246, places=15)

        pc95_90 = cl.get_material("PC95", 90)
        self.assertEqual(pc95_90["status"], "UNVERIFIED_TEMPERATURE_NOT_COVERED")
        self.assertFalse(pc95_90["temperature_applicability"]["temperature_covered"])
        self.assertIn("unverified_reason", pc95_90["temperature_applicability"])
        self.assertTrue(any("not covered" in w for w in pc95_90["warnings"]))
        self.assertTrue(
            all(r["k_si_at_queried_temperature"] is None for r in pc95_90["records"])
        )

        c96_80 = cl.get_material("3c96", 80)
        self.assertEqual(c96_80["material"], "3C96")
        self.assertEqual(c96_80["temperature_model"], "vendor_temperature_polynomial")
        self.assertEqual(c96_80["record_count"], 3)
        self.assertTrue(c96_80["temperature_applicability"]["temperature_covered"])
        self.assertEqual(
            c96_80["temperature_applicability"]["polynomial_bounds_c"][0]["bound_source"],
            "implementation_default_not_vendor_declared",
        )
        raw = {r["record_id"]: r for r in load_steinmetz_records()}
        for entry in c96_80["records"]:
            source = raw[entry["record_id"]]
            tf = source["temperature_factor"]
            factor = tf["ct2"] * 80.0 * 80.0 - tf["ct1"] * 80.0 + tf["ct0"]
            expected_k = source["k_value_as_reported"] * factor
            self.assertAlmostEqual(entry["k_si_at_queried_temperature"], expected_k, places=12)
            self.assertEqual(
                entry["k_source_at_queried_temperature"],
                "vendor_temperature_polynomial_at_queried_temperature",
            )
            self.assertIn("not vendor-declared", entry["temperature_summary"])

        c96_250 = cl.get_material("3C96", 250)
        self.assertEqual(c96_250["status"], "UNVERIFIED_TEMPERATURE_NOT_COVERED")
        self.assertTrue(
            any("implementation" in w for w in c96_250["warnings"]),
            "out-of-bound polynomial temperature must mention the implementation bound",
        )

        filtered = cl.list_materials(temperature_c=100, material="3C96")
        self.assertEqual([m["material"] for m in filtered], ["3C96"])
        self.assertEqual(filtered[0]["temperature_applicability"]["matching_record_ids"],
                         ["ferroxcube_3c96_row20", "ferroxcube_3c96_row21", "ferroxcube_3c96_row22"])
        self.assert_json_roundtrip(filtered)
        self.assert_json_roundtrip(cl.get_material("PC95", 100))
        self.assert_json_roundtrip(cl.get_material("NOPE"))


class MaterialLossTests(JsonAssertions):
    def test_pc95_in_domain_matches_existing_core_materials(self) -> None:
        volume = 3.64e-6
        result = cl.material_loss("PC95", 100000.0, 0.1, 100.0, volume)
        self.assertEqual(result["status"], "EVALUATED")
        self.assertFalse(result["extrapolation"])
        self.assertEqual(result["coverage"], "within_declared_domain")
        self.assertEqual(result["record_id"], "tdk_pc95_100c")
        self.assertEqual(result["verification_status"], "PRIMARY_DATASHEET_READ")
        self.assertEqual(result["data_status"], cl.MATERIAL_DATA_STATUS)
        self.assertEqual(result["b_basis"], "peak_tesla_sinusoidal_classical_steinmetz")
        self.assertAlmostEqual(result["pv_w_m3"], 37235.51206544377, places=6)
        self.assertAlmostEqual(result["k_si"], 0.005247559005733246, places=15)
        self.assertEqual(result["alpha"], 1.903)
        self.assertEqual(result["beta"], 2.664)
        self.assertAlmostEqual(result["core_loss_w"], result["pv_w_m3"] * volume, places=15)
        reference = steinmetz_loss_density("PC95", 100000.0, 0.1, 100.0)
        self.assertEqual(result["pv_w_m3"], reference["pv_w_m3"])
        self.assertEqual(result["k_si"], reference["k_si"])
        self.assertAlmostEqual(result["core_loss_w"], reference["pv_w_m3"] * volume, places=15)
        self.assertEqual(result["provenance"]["record_id"], "tdk_pc95_100c")
        self.assertTrue(result["warnings"])
        self.assertEqual(result["unverified_reasons"], [])
        self.assertEqual(result["hardware"], "NOT_RELEASED")
        self.assert_json_roundtrip(result)

        # Inclusive printed boundaries of PC95: 100-300 kHz, 50-200 mT, discrete 25..140 C.
        boundary_low = cl.material_loss("PC95", 100000.0, 0.05, 25.0)
        self.assertEqual(boundary_low["status"], "EVALUATED")
        boundary_high = cl.material_loss("PC95", 300000.0, 0.2, 140.0)
        self.assertEqual(boundary_high["status"], "EVALUATED")

    def test_n87_reference_point_and_3f4_polynomial(self) -> None:
        n87 = cl.material_loss("N87", 100000.0, 0.1, 100.0, 1.0e-6)
        self.assertEqual(n87["status"], "EVALUATED")
        self.assertEqual(n87["record_id"], "tdk_n87_mdt_ftemp_f100k_b100m_t100c")
        self.assertAlmostEqual(n87["pv_w_m3"], 50700.0, places=6)
        self.assertAlmostEqual(n87["core_loss_w"], 0.0507, places=12)
        self.assertEqual(n87["verification_status"], "PRIMARY_MANUFACTURER_TOOL_READ")
        # N87 local coefficients only cover exact reference points.
        for f, b, t in ((100000.0, 0.1, 95.0), (100000.0, 0.12, 100.0), (120000.0, 0.1, 100.0)):
            off = cl.material_loss("N87", f, b, t)
            self.assertEqual(off["status"], "UNVERIFIED", (f, b, t))
            self.assertIsNone(off["pv_w_m3"])
            self.assertTrue(off["unverified_reasons"])
            self.assert_json_roundtrip(off)
        n87_25k = cl.material_loss("N87", 25000.0, 0.1, 100.0)
        self.assertEqual(n87_25k["status"], "EVALUATED")

        f3f4 = cl.material_loss("3F4", 1000000.0, 0.04, 80.0, 1.0e-6)
        self.assertEqual(f3f4["status"], "EVALUATED")
        self.assertEqual(f3f4["record_id"], "ferroxcube_3f4_row29")
        self.assertEqual(f3f4["k_source"], "vendor_temperature_polynomial")
        self.assertAlmostEqual(f3f4["pv_w_m3"], 92981.9714680584, places=5)
        stored_100c = next(
            r["k_value_SI_per_m3_Hz_T"]
            for r in load_steinmetz_records()
            if r["record_id"] == "ferroxcube_3f4_row29"
        )
        self.assertNotAlmostEqual(f3f4["k_si"], stored_100c, places=3)
        f3f4_over_b = cl.material_loss("3F4", 1000000.0, 0.06, 80.0)
        self.assertEqual(f3f4_over_b["status"], "UNVERIFIED")
        self.assertIsNone(f3f4_over_b["pv_w_m3"])
        self.assertTrue(any("b_max_t" in r for r in f3f4_over_b["unverified_reasons"]))
        self.assert_json_roundtrip(f3f4)
        self.assert_json_roundtrip(f3f4_over_b)

    def test_ferroxcube_missing_bmax_is_unverified_not_extrapolated(self) -> None:
        strict = cl.material_loss("3C96", 100000.0, 0.1, 100.0)
        self.assertEqual(strict["status"], "UNVERIFIED")
        self.assertIsNone(strict["pv_w_m3"])
        self.assertIsNone(strict["core_loss_w"])
        self.assertFalse(strict["extrapolation"])
        self.assertTrue(strict["unverified_reasons"])
        self.assertTrue(
            any("b_max_t is not declared" in reason for reason in strict["unverified_reasons"])
        )
        self.assertTrue(any("UNVERIFIED" in w for w in strict["warnings"]))
        diag = strict["domain_diagnostics"]
        self.assertEqual(diag["matched_count"], 0)
        self.assertEqual(len(diag["exclusions"]), 3)
        self.assertTrue(all(e["record_id"].startswith("ferroxcube_3c96_") for e in diag["exclusions"]))
        self.assert_json_roundtrip(strict)

        # Explicit record_id without allow_extrapolation is still rejected.
        explicit_strict = cl.material_loss(
            "3C96", 100000.0, 0.1, 100.0, record_id="ferroxcube_3c96_row21"
        )
        self.assertEqual(explicit_strict["status"], "UNVERIFIED")
        self.assertIsNone(explicit_strict["pv_w_m3"])
        self.assertTrue(explicit_strict["unverified_reasons"])

        # Only explicit allow_extrapolation produces a number, and it stays UNVERIFIED.
        extrapolated = cl.material_loss(
            "3C96",
            100000.0,
            0.1,
            100.0,
            volume_m3=1.0e-6,
            record_id="ferroxcube_3c96_row21",
            allow_extrapolation=True,
        )
        reference = steinmetz_loss_density(
            "3C96",
            100000.0,
            0.1,
            100.0,
            record_id="ferroxcube_3c96_row21",
            allow_extrapolation=True,
        )
        self.assertEqual(extrapolated["status"], "UNVERIFIED")
        self.assertTrue(extrapolated["extrapolation"])
        self.assertEqual(extrapolated["coverage"], "explicit_extrapolation")
        self.assertEqual(extrapolated["record_id"], "ferroxcube_3c96_row21")
        self.assertAlmostEqual(extrapolated["pv_w_m3"], reference["pv_w_m3"], places=9)
        self.assertAlmostEqual(extrapolated["core_loss_w"], reference["pv_w_m3"] * 1.0e-6, places=12)
        self.assertTrue(extrapolated["unverified_reasons"])
        self.assertTrue(any("allow_extrapolation=True" in w for w in extrapolated["warnings"]))
        self.assert_json_roundtrip(extrapolated)

    def test_material_loss_missing_and_invalid_inputs(self) -> None:
        for material in (None, "", "   "):
            result = cl.material_loss(material, 100000.0, 0.1, 100.0)
            self.assertEqual(result["status"], "UNVERIFIED")
            self.assertIsNone(result["pv_w_m3"])
            self.assertIn("no default material", " ".join(result["unverified_reasons"]))
        unknown = cl.material_loss("3C97", 100000.0, 0.1, 100.0)
        self.assertEqual(unknown["status"], "UNVERIFIED")
        self.assertEqual(set(unknown["available_materials"]), EXPECTED_MATERIALS)
        missing_temp = cl.material_loss("PC95", 100000.0, 0.1, None)
        self.assertEqual(missing_temp["status"], "UNVERIFIED")
        self.assertIn("temperature_c", " ".join(missing_temp["unverified_reasons"]))
        missing_freq = cl.material_loss("PC95", None, 0.1, 100.0)
        self.assertEqual(missing_freq["status"], "UNVERIFIED")

        off_grid = cl.material_loss("PC95", 100000.0, 0.1, 90.0)
        self.assertEqual(off_grid["status"], "UNVERIFIED")
        self.assertTrue(any("discrete" in r or "not covered" in r for r in off_grid["unverified_reasons"]))
        over_freq = cl.material_loss("PC95", 400000.0, 0.1, 100.0)
        self.assertEqual(over_freq["status"], "UNVERIFIED")
        low_b = cl.material_loss("PC95", 100000.0, 0.04, 100.0)
        self.assertEqual(low_b["status"], "UNVERIFIED")
        zero_b = cl.material_loss("PC95", 100000.0, 0.0, 100.0)
        self.assertEqual(zero_b["status"], "UNVERIFIED")

        no_volume = cl.material_loss("PC95", 100000.0, 0.1, 100.0)
        self.assertEqual(no_volume["status"], "EVALUATED")
        self.assertIsNone(no_volume["core_loss_w"])
        self.assertTrue(any("volume_m3" in w for w in no_volume["warnings"]))

        with self.assertRaises(ValueError):
            cl.material_loss("PC95", -1.0, 0.1, 100.0)
        with self.assertRaises(ValueError):
            cl.material_loss("PC95", 100000.0, -0.1, 100.0)
        with self.assertRaises(ValueError):
            cl.material_loss("PC95", 100000.0, 0.1, float("nan"))
        with self.assertRaises(ValueError):
            cl.material_loss("PC95", 100000.0, 0.1, 100.0, volume_m3=-1.0)
        with self.assertRaises(ValueError):
            cl.material_loss("PC95", 100000.0, 0.1, 100.0, volume_m3="1e-6")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            cl.material_loss("PC95", 100000.0, 0.1, 100.0, allow_extrapolation="yes")  # type: ignore[arg-type]
        self.assert_json_roundtrip(unknown)
        self.assert_json_roundtrip(over_freq)


class CoreLibraryTests(JsonAssertions):
    def test_teaching_examples_are_flagged_and_not_vendor_geometry(self) -> None:
        cores = cl.load_cores()
        self.assertEqual(len(cores), 12)
        self.assertEqual({c["core_id"] for c in cores}, EXPECTED_TEACHING_IDS)
        self.assertEqual({c["shape"] for c in cores}, {"E", "ETD", "EQ", "UI"})
        self.assertEqual({c["material"] for c in cores}, EXPECTED_MATERIALS)
        for core in cores:
            self.assertTrue(REQUIRED_CORE_KEYS.issubset(core.keys()), core["core_id"])
            self.assertEqual(core["data_status"], cl.TEACHING_DATA_STATUS)
            self.assertEqual(core["data_status"], "TEACHING_EXAMPLE_ASSUMPTION")
            self.assertEqual(core["verification_status"], cl.TEACHING_VERIFICATION_STATUS)
            self.assertEqual(core["verification_status"], "UNVERIFIED_EXAMPLE")
            self.assertNotEqual(core["data_status"], cl.MATERIAL_DATA_STATUS)
            self.assertNotEqual(core["data_status"], cl.USER_DATA_STATUS)
            self.assertEqual(core["material_data_status"], cl.MATERIAL_DATA_STATUS)
            self.assertIn("TEACHING_EXAMPLE_ASSUMPTION", core["source"])
            self.assertIn("NOT a manufacturer", core["source"])
            self.assertTrue(core["assumptions"])
            self.assertTrue(core["warnings"])
            self.assertTrue(any("UNVERIFIED_EXAMPLE" in w for w in core["warnings"]))
            self.assertTrue(any("not for hardware design" in w.lower() for w in core["warnings"]))
            self.assertTrue(any("no manufacturer core geometry" in w.lower() for w in core["warnings"]))
            self.assertEqual(core["units"], cl.SI_UNITS)
            for key in ("ae_m2", "aw_m2", "ve_m3", "le_m", "area_product_m4", "height_m",
                        "footprint_m2", "footprint_max_dim_m", "surface_area_m2"):
                self.assertTrue(math.isfinite(core[key]) and core[key] > 0, (core["core_id"], key))
            self.assertTrue(
                math.isclose(core["area_product_m4"], core["ae_m2"] * core["aw_m2"], rel_tol=1e-12)
            )
            self.assertTrue(math.isclose(core["ve_m3"], core["ae_m2"] * core["le_m"], rel_tol=1e-12))
            self.assertTrue(
                math.isclose(core["footprint_m2"], core["width_m"] * core["depth_m"], rel_tol=1e-12)
            )
            self.assertEqual(core["footprint_max_dim_m"], max(core["width_m"], core["depth_m"]))
        self.assert_json_roundtrip(cores)

    def test_list_and_get_core_filters_return_copies(self) -> None:
        etd = cl.list_cores(shape="etd")
        self.assertEqual(len(etd), 3)
        self.assertTrue(all(c["shape"] == "ETD" for c in etd))
        pc95 = cl.list_cores(material="pc95")
        self.assertEqual([c["core_id"] for c in pc95], ["teach_eq_low_pc95"])
        slim = cl.list_cores(query="SLIM")
        self.assertEqual([c["core_id"] for c in slim], ["teach_ui_slim_3f3"])
        self.assertEqual(cl.list_cores(query="no such thing"), [])
        self.assertEqual(len(cl.list_cores(query="teaching example")), 12)
        with self.assertRaises(ValueError):
            cl.list_cores(query=123)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            cl.list_cores(shape=None, material=5)  # type: ignore[arg-type]

        core = cl.get_core("teach_eq_low_pc95")
        self.assertIsNotNone(core)
        assert core is not None
        self.assertEqual(core["material"], "PC95")
        self.assertIsNone(cl.get_core("does_not_exist"))
        with self.assertRaises(ValueError):
            cl.get_core("")
        core["material"] = "MUTATED"
        core["warnings"].append("MUTATED")
        refreshed = cl.get_core("teach_eq_low_pc95")
        assert refreshed is not None
        self.assertEqual(refreshed["material"], "PC95")
        self.assertNotIn("MUTATED", refreshed["warnings"])
        first = cl.list_cores()
        first[0]["ae_m2"] = -1.0
        self.assertGreater(cl.list_cores()[0]["ae_m2"], 0.0)

    def test_custom_real_geometry_import_and_derived_fields(self) -> None:
        record = custom_pc95_geometry()
        self.assertEqual(record["data_status"], "USER_IMPORTED_GEOMETRY")
        self.assertEqual(record["verification_status"], "UNVERIFIED_USER_IMPORTED")
        self.assertNotEqual(record["data_status"], cl.TEACHING_DATA_STATUS)
        self.assertNotEqual(record["data_status"], cl.MATERIAL_DATA_STATUS)
        self.assertAlmostEqual(record["area_product_m4"], 70.0e-6 * 140.0e-6, places=20)
        self.assertAlmostEqual(record["footprint_m2"], 0.026 * 0.020, places=15)
        self.assertEqual(record["footprint_max_dim_m"], 0.026)
        self.assertAlmostEqual(record["surface_area_m2"], 0.00196, places=12)
        self.assertEqual(record["units"], cl.SI_UNITS)
        self.assertTrue(any("User-supplied geometry" in a for a in record["assumptions"]))
        self.assertTrue(any("User-imported geometry" in w for w in record["warnings"]))
        self.assertIn("datasheet reference", record["source"])
        self.assert_json_roundtrip(record)

        # Explicit matching SI units are accepted; unit strings must be exact.
        with_units = cl.make_core_record(
            "u2", "User core 2", "E", "3C96", 80.0e-6, 60.0e-6, 80.0e-6 * 55.0e-3, 55.0e-3,
            "User datasheet U2", units=dict(cl.SI_UNITS),
        )
        self.assertEqual(with_units["core_id"], "u2")
        self.assertIsNone(with_units["surface_area_m2"])
        self.assertIsNone(with_units["height_m"])

        # Footprint from area only: max dimension is flagged as sqrt approximation.
        area_only = cl.make_core_record(
            "u3", "User core 3", "ETD", "3C96", 80.0e-6, 60.0e-6, 80.0e-6 * 55.0e-3, 55.0e-3,
            "User datasheet U3", footprint_m2=4.0e-4,
        )
        self.assertAlmostEqual(area_only["footprint_max_dim_m"], math.sqrt(4.0e-4), places=12)
        self.assertTrue(any("sqrt(footprint_m2)" in a for a in area_only["assumptions"]))

        # Non-dataset material is allowed but explicitly warned.
        other = cl.make_core_record(
            "u4", "User core 4", "E", "N49", 80.0e-6, 60.0e-6, 80.0e-6 * 55.0e-3, 55.0e-3,
            "User datasheet U4",
        )
        self.assertEqual(other["material"], "N49")
        self.assertTrue(any("not in the v013 Steinmetz dataset" in w for w in other["warnings"]))

        with self.assertRaises(ValueError):
            cl.make_core_record(
                "u5", "User core 5", "E", "3C96", 80.0e-6, 60.0e-6, 80.0e-6 * 55.0e-3, 55.0e-3,
                "   ",
            )

    def test_custom_import_rejects_illegal_units_and_negative_or_invalid_values(self) -> None:
        base = dict(
            core_id="bad", name="Bad", shape="E", material="3C96",
            ae_m2=80.0e-6, aw_m2=60.0e-6, ve_m3=80.0e-6 * 55.0e-3, le_m=55.0e-3,
            source="User datasheet",
        )
        bad_units = [
            {"ae_m2": "mm^2", "aw_m2": "mm^2", "ve_m3": "mm^3", "le_m": "mm"},
            {"ae_m2": "m2", "aw_m2": "m^2", "ve_m3": "m^3", "le_m": "m"},
            {"ae_m2": "m^2"},
            "SI",
        ]
        for units in bad_units:
            with self.assertRaises(ValueError, msg=repr(units)):
                cl.make_core_record(**base, units=units)  # type: ignore[arg-type]

        bad_values = [
            {"ae_m2": -80.0e-6},
            {"ae_m2": 0.0},
            {"aw_m2": -1.0e-6},
            {"ve_m3": -1.0e-9},
            {"le_m": 0.0},
            {"ae_m2": float("nan")},
            {"aw_m2": float("inf")},
            {"ae_m2": "80e-6"},
            {"ae_m2": True},
            {"height_m": -0.01},
            {"width_m": 0.0},
            {"surface_area_m2": -1.0},
            {"footprint_m2": float("nan")},
        ]
        for override in bad_values:
            with self.assertRaises(ValueError, msg=repr(override)):
                cl.make_core_record(**{**base, **override})  # type: ignore[arg-type]

        for field in ("core_id", "name", "shape", "material", "source"):
            with self.assertRaises(ValueError, msg=field):
                cl.make_core_record(**{**base, field: "  "})  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            cl.make_core_record(**base, assumptions="not a list")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            cl.make_core_record(**base, warnings=[1])  # type: ignore[list-item]
        with self.assertRaises(ValueError):
            cl.make_core_record(**base, notes=123)  # type: ignore[arg-type]

    def test_load_cores_files_roundtrip_and_rejections(self) -> None:
        custom = custom_pc95_geometry()
        teaching = cl.load_cores()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            obj_file = tmp_path / "cores.json"
            obj_file.write_text(
                json.dumps({"schema": "test", "cores": teaching + [custom]}), encoding="utf-8"
            )
            loaded = cl.load_cores(obj_file)
            self.assertEqual(len(loaded), 13)
            self.assertEqual(loaded[-1]["core_id"], "user_pc95_like")
            self.assertEqual(loaded[0]["data_status"], cl.TEACHING_DATA_STATUS)
            self.assertEqual(loaded[-1]["data_status"], cl.USER_DATA_STATUS)

            list_file = tmp_path / "cores_list.json"
            list_file.write_text(json.dumps(teaching[:2]), encoding="utf-8")
            self.assertEqual(len(cl.load_cores(list_file)), 2)

            jsonl_file = tmp_path / "cores.jsonl"
            jsonl_file.write_text(
                "\n".join(json.dumps(r) for r in teaching[:3]) + "\n", encoding="utf-8"
            )
            self.assertEqual(len(cl.load_cores(jsonl_file)), 3)

            with self.assertRaises(FileNotFoundError):
                cl.load_cores(tmp_path / "missing.json")

            # Records claiming vendor/manufacturer geometry are refused.
            for status, verification in (
                ("MANUFACTURER_DATASHEET_GEOMETRY", "PRIMARY_DATASHEET_READ"),
                ("VENDOR_CATALOG_GEOMETRY", "VENDOR_VERIFIED"),
                (cl.TEACHING_DATA_STATUS, "VENDOR_VERIFIED"),
                (cl.USER_DATA_STATUS, cl.TEACHING_VERIFICATION_STATUS),
                ("SOMETHING_ELSE", "UNVERIFIED_EXAMPLE"),
            ):
                bad = copy.deepcopy(custom)
                bad["data_status"] = status
                bad["verification_status"] = verification
                bad_file = tmp_path / "bad_status.json"
                bad_file.write_text(json.dumps([bad]), encoding="utf-8")
                with self.assertRaises(ValueError, msg=f"{status}/{verification}"):
                    cl.load_cores(bad_file)

            mutations = [
                ("units", {"ae_m2": "mm^2", "aw_m2": "m^2", "ve_m3": "m^3", "le_m": "m"}),
                ("area_product_m4", 1.0),
                ("ae_m2", -1.0),
                ("source", "   "),
                ("assumptions", ["ok", 3]),
            ]
            for field, value in mutations:
                bad = copy.deepcopy(custom)
                bad[field] = value
                bad_file = tmp_path / "bad_field.json"
                bad_file.write_text(json.dumps([bad]), encoding="utf-8")
                with self.assertRaises(ValueError, msg=field):
                    cl.load_cores(bad_file)

            no_units = copy.deepcopy(custom)
            no_units.pop("units")
            bad_file = tmp_path / "no_units.json"
            bad_file.write_text(json.dumps([no_units]), encoding="utf-8")
            with self.assertRaises(ValueError):
                cl.load_cores(bad_file)

            dup_file = tmp_path / "dup.json"
            dup_file.write_text(json.dumps([custom, custom]), encoding="utf-8")
            with self.assertRaises(ValueError):
                cl.load_cores(dup_file)

            nan_file = tmp_path / "nan.json"
            nan_file.write_text('[{"ae_m2": NaN}]', encoding="utf-8")
            with self.assertRaises(ValueError):
                cl.load_cores(nan_file)

            shape_file = tmp_path / "not_a_list.json"
            shape_file.write_text('{"cores": {"a": 1}}', encoding="utf-8")
            with self.assertRaises(ValueError):
                cl.load_cores(shape_file)

            empty_file = tmp_path / "empty.json"
            empty_file.write_text("", encoding="utf-8")
            with self.assertRaises(ValueError):
                cl.load_cores(empty_file)

    def test_save_example_library_guard_and_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "example_library.json"
            written = cl.save_example_library(target)
            self.assertEqual(Path(written), target.resolve())
            payload = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(payload["data_status"], cl.TEACHING_DATA_STATUS)
            self.assertEqual(payload["verification_status"], cl.TEACHING_VERIFICATION_STATUS)
            self.assertEqual(payload["hardware"], "NOT_RELEASED")
            self.assertEqual(cl.load_cores(target), cl.load_cores())
            self.assert_json_roundtrip(payload)

            with self.assertRaises(ValueError):
                cl.save_example_library(Path(tmp) / "example_library.txt")

        refused = [
            ROOT / "datasets" / "core_loss" / "should_not_exist.json",
            ROOT / "databases" / "cores" / "should_not_exist.json",
            ROOT / "src" / "planarmag" / "studio" / "should_not_exist.json",
            ROOT / "tests" / "should_not_exist.json",
            ROOT / "docs" / "v1" / "should_not_exist.json",
        ]
        for path in refused:
            with self.assertRaises(ValueError, msg=str(path)):
                cl.save_example_library(path)
            self.assertFalse(path.exists())


class SelectionTests(JsonAssertions):
    def test_pc95_selection_full_analytic_verification(self) -> None:
        result = cl.select_cores(base_requirements(), materials=["PC95"])
        self.assertEqual(result["status"], "FEASIBLE_SCREENING_ONLY")
        self.assertTrue(result["feasible"])
        self.assertEqual(result["hardware"], "NOT_RELEASED")
        self.assertEqual(result["candidate_count"], 1)
        self.assertEqual(result["feasible_count"], 1)
        self.assertEqual(result["rejected_count"], 0)
        self.assertEqual(result["material_filter"]["matched_core_count"], 1)
        self.assertEqual(result["material_filter"]["unknown_names"], [])
        self.assertEqual(result["requirements"]["defaults_applied"], {})
        best = result["best"]
        self.assertIsNotNone(best)
        assert best is not None
        self.assertEqual(result["ranked"], [best])
        self.assertEqual(best["core_id"], "teach_eq_low_pc95")
        self.assertTrue(best["feasible"])
        self.assertTrue(best["feasible_checks_complete"])
        self.assertEqual(best["status"], "FEASIBLE_ALL_CHECKS_EVALUATED")
        self.assertEqual(best["rank"], 1)
        self.assertEqual(best["data_status"], cl.TEACHING_DATA_STATUS)
        self.assertEqual(best["unverified_checks"], [])
        self.assertEqual(best["rejection_reasons"], [])
        for name in ("flux_density", "window_fill", "area_product", "temperature_rise"):
            self.assertEqual(best["checks"][name]["status"], "PASS", name)
        for name in ("min_ae", "max_volume", "height", "footprint_max_dim",
                     "footprint_area", "core_loss_limit"):
            self.assertEqual(best["checks"][name]["status"], "NOT_APPLICABLE", name)

        metrics = best["metrics"]
        ae = 70.0e-6
        aw = 140.0e-6
        ve = ae * 52.0e-3
        self.assertEqual(metrics["primary_turns"], 96)
        self.assertEqual(metrics["secondary_turns"], 3)
        b_peak = 400.0 / (4.0 * 1.0e5 * 96 * ae)
        self.assertAlmostEqual(metrics["b_peak_t"], b_peak, places=12)
        self.assertLessEqual(metrics["b_peak_t"], 0.15)
        a_cu = (96 * (300.0 / 400.0) + 3 * (300.0 / 12.0)) / 4.0e6
        self.assertAlmostEqual(metrics["required_copper_area_m2"], a_cu, places=15)
        self.assertAlmostEqual(metrics["required_copper_area_m2"], 36.75e-6, places=15)
        self.assertAlmostEqual(metrics["window_utilization"], 0.2625, places=12)
        self.assertAlmostEqual(metrics["window_fill_ratio"], 0.875, places=12)
        ap_req = 300.0 * 2.0 / (4.0 * 1.0e5 * 0.15 * 4.0e6 * 0.3)
        self.assertAlmostEqual(metrics["area_product_required_m4"], ap_req, places=20)
        self.assertAlmostEqual(metrics["area_product_ratio"], ap_req / (ae * aw), places=12)
        self.assertAlmostEqual(metrics["area_product_power_limit_w"], 352.8, places=9)

        reference = steinmetz_loss_density("PC95", 100000.0, b_peak, 100.0)
        self.assertEqual(best["material_loss"]["status"], "EVALUATED")
        self.assertEqual(best["material_loss"]["record_id"], "tdk_pc95_100c")
        self.assertEqual(best["material_loss"]["temperature_c"], 100.0)
        self.assertAlmostEqual(best["material_loss"]["pv_w_m3"], reference["pv_w_m3"], places=9)
        expected_loss = reference["pv_w_m3"] * ve
        self.assertAlmostEqual(metrics["core_loss_w"], expected_loss, places=12)
        self.assertAlmostEqual(best["material_loss"]["core_loss_w"], expected_loss, places=12)
        self.assertEqual(metrics["core_loss_temperature_source"], "max_temp_c_assumed_operating_temperature")

        surface = 2.0 * (0.026 * 0.020 + 0.026 * 0.010 + 0.020 * 0.010)
        self.assertAlmostEqual(best["geometry"]["surface_area_m2"], surface, places=12)
        r_th = 1.0 / (cl.DEFAULT_H_W_M2K * surface)
        rise = expected_loss * r_th
        thermal = best["thermal"]
        self.assertEqual(thermal["status"], "ESTIMATED_CORE_LOSS_ONLY")
        self.assertEqual(thermal["thermal_resistance_source"], "lumped_surface_convection_assumption")
        self.assertAlmostEqual(thermal["thermal_resistance_k_per_w"], r_th, places=9)
        self.assertAlmostEqual(thermal["temperature_rise_k"], rise, places=12)
        self.assertAlmostEqual(thermal["estimated_temperature_c"], 25.0 + rise, places=12)
        self.assertFalse(thermal["includes_copper_loss"])
        self.assertTrue(any("h_w_m2k not supplied" in a for a in thermal["assumptions"]))

        # Score is the documented weighted composite, reproducible from the breakdown.
        breakdown = best["score_breakdown"]
        self.assertEqual(breakdown["weights"], cl.SELECTION_WEIGHTS)
        self.assertAlmostEqual(sum(breakdown["weights"].values()), 1.0, places=12)
        self.assertEqual(breakdown["compactness"]["value"], 1.0)
        self.assertAlmostEqual(
            breakdown["flux_margin"]["value"], (0.15 - b_peak) / 0.15, places=12
        )
        self.assertAlmostEqual(
            breakdown["window_quality"]["value"], 1.0 - abs(0.875 - 0.7) / 0.7, places=12
        )
        expected_ap_quality = 1.0 - abs(ap_req / (ae * aw) - 0.7) / 0.7
        self.assertAlmostEqual(breakdown["area_product_quality"]["value"], expected_ap_quality, places=12)
        thermal_quality = (100.0 - (25.0 + rise)) / (100.0 - 25.0)
        self.assertAlmostEqual(breakdown["thermal_quality"]["value"], thermal_quality, places=12)
        expected_score = round(
            100.0
            * (
                0.30 * 1.0
                + 0.20 * ((0.15 - b_peak) / 0.15)
                + 0.20 * (1.0 - abs(0.875 - 0.7) / 0.7)
                + 0.15 * expected_ap_quality
                + 0.15 * thermal_quality
            ),
            6,
        )
        self.assertEqual(best["score"], expected_score)
        self.assertTrue(0.0 < best["score"] <= 100.0)
        self.assert_json_roundtrip(result)

    def test_power_sizing_ranking_and_rejection(self) -> None:
        low = cl.select_cores(base_requirements(output_power_w=20.0))
        self.assertTrue(low["feasible"])
        self.assertEqual(low["feasible_count"], 12)
        self.assertEqual(low["rejected_count"], 0)
        self.assertEqual(low["status"], "FEASIBLE_WITH_UNVERIFIED_CHECKS")
        low_ids = {c["core_id"] for c in low["ranked"]}
        self.assertIn("teach_e_small_3c90", low_ids)

        mid = cl.select_cores(base_requirements(output_power_w=150.0))
        self.assertTrue(mid["feasible"])
        self.assertEqual(mid["feasible_count"], 9)
        self.assertEqual(mid["rejected_count"], 3)
        rejected = {c["core_id"]: c for c in mid["candidates"] if not c["feasible"]}
        self.assertEqual(
            set(rejected),
            {"teach_e_small_3c90", "teach_eq_hf_3f4", "teach_ui_micro_n87"},
        )
        for core_id, candidate in rejected.items():
            self.assertEqual(candidate["status"], "REJECTED")
            self.assertFalse(candidate["feasible"])
            self.assertFalse(candidate["feasible_checks_complete"])
            self.assertIsNone(candidate["score"])
            self.assertIsNone(candidate["rank"])
            self.assertEqual(candidate["checks"]["window_fill"]["status"], "FAIL")
            self.assertEqual(candidate["checks"]["area_product"]["status"], "FAIL")
            joined = " ".join(candidate["rejection_reasons"])
            self.assertIn("window_fill", joined)
            self.assertIn("area_product", joined)
            self.assertLess(candidate["metrics"]["area_product_power_limit_w"], 150.0)

        ranked = mid["ranked"]
        self.assertEqual([c["rank"] for c in ranked], list(range(1, len(ranked) + 1)))
        scores = [c["score"] for c in ranked]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertTrue(all(c["feasible"] for c in ranked))
        self.assertEqual(mid["best"]["core_id"], ranked[0]["core_id"])
        self.assertEqual(ranked[0]["core_id"], "teach_eq_low_pc95")
        self.assertEqual(ranked[0]["status"], "FEASIBLE_ALL_CHECKS_EVALUATED")
        self.assertEqual(ranked[0]["unverified_checks"], [])
        self.assertEqual(mid["feasible_all_checks_evaluated_count"], 1)
        self.assertEqual(mid["candidates"][: len(ranked)], ranked)
        self.assertEqual(
            {c["core_id"] for c in mid["candidates"][len(ranked):]}, set(rejected)
        )

        etd_large = next(c for c in ranked if c["core_id"] == "teach_etd_large_3c96")
        self.assertTrue(etd_large["feasible"])
        self.assertFalse(etd_large["feasible_checks_complete"])
        self.assertEqual(etd_large["status"], "FEASIBLE_WITH_UNVERIFIED_CHECKS")
        self.assertIn("material_loss", etd_large["unverified_checks"])
        self.assertIn("temperature_rise", etd_large["unverified_checks"])
        self.assertEqual(etd_large["material_loss"]["status"], "UNVERIFIED")
        self.assertIsNone(etd_large["metrics"]["core_loss_w"])
        self.assertEqual(etd_large["checks"]["temperature_rise"]["status"], "UNVERIFIED")
        self.assertIsNone(etd_large["thermal"]["estimated_temperature_c"])
        self.assertEqual(
            etd_large["score_breakdown"]["thermal_quality"]["basis"],
            "not_available_unverified_or_not_applicable_zero_points",
        )
        self.assertEqual(etd_large["score_breakdown"]["thermal_quality"]["value"], 0.0)

        too_big = cl.select_cores(base_requirements(output_power_w=3000.0))
        self.assertFalse(too_big["feasible"])
        self.assertEqual(too_big["status"], "NO_FEASIBLE_CORE")
        self.assertEqual(too_big["feasible_count"], 0)
        self.assertEqual(too_big["rejected_count"], 12)
        self.assertIsNone(too_big["best"])
        self.assertEqual(too_big["ranked"], [])
        self.assertEqual(len(too_big["top_rejection_reasons"]), 12)
        self.assertTrue(any("area_product" in r for r in too_big["top_rejection_reasons"]))
        self.assert_json_roundtrip(mid)
        self.assert_json_roundtrip(too_big)

    def test_bmax_primary_turns_and_min_ae(self) -> None:
        tight = cl.select_cores(
            base_requirements(output_power_w=10.0, primary_turns=40), materials=["3C96"]
        )
        by_id = {c["core_id"]: c for c in tight["candidates"]}
        self.assertEqual(set(by_id), {"teach_etd_low_3c96", "teach_eq_medium_3c96", "teach_etd_large_3c96"})
        self.assertTrue(by_id["teach_etd_large_3c96"]["feasible"])
        self.assertEqual(by_id["teach_etd_large_3c96"]["checks"]["flux_density"]["status"], "PASS")
        self.assertEqual(by_id["teach_etd_large_3c96"]["metrics"]["primary_turns"], 40)
        for core_id, expected_min_turns in (
            ("teach_etd_low_3c96", 71),
            ("teach_eq_medium_3c96", 52),
        ):
            candidate = by_id[core_id]
            self.assertFalse(candidate["feasible"])
            self.assertEqual(candidate["checks"]["flux_density"]["status"], "FAIL")
            self.assertEqual(
                candidate["checks"]["flux_density"]["minimum_primary_turns"], expected_min_turns
            )
            self.assertGreater(candidate["metrics"]["b_peak_t"], 0.15)
            self.assertTrue(any(r.startswith("flux_density:") for r in candidate["rejection_reasons"]))
        self.assertTrue(tight["feasible"])
        self.assertEqual(tight["feasible_count"], 1)

        # Derived turns always satisfy bmax; a tighter bmax raises Np and required window area.
        loose = cl.select_cores(
            base_requirements(output_power_w=10.0, bmax_t=0.2), materials=["3C96"]
        )
        strict = cl.select_cores(
            base_requirements(output_power_w=10.0, bmax_t=0.08), materials=["3C96"]
        )
        loose_etd = next(c for c in loose["candidates"] if c["core_id"] == "teach_etd_low_3c96")
        strict_etd = next(c for c in strict["candidates"] if c["core_id"] == "teach_etd_low_3c96")
        self.assertGreater(
            strict_etd["metrics"]["primary_turns"], loose_etd["metrics"]["primary_turns"]
        )
        self.assertLessEqual(strict_etd["metrics"]["b_peak_t"], 0.08 + 1e-12)
        self.assertLessEqual(loose_etd["metrics"]["b_peak_t"], 0.2 + 1e-12)
        self.assertLess(strict_etd["metrics"]["b_peak_t"], loose_etd["metrics"]["b_peak_t"] + 1e-12)

        min_ae = cl.select_cores(
            base_requirements(output_power_w=10.0, min_ae_m2=200.0e-6), materials=["3C96"]
        )
        min_ae_by_id = {c["core_id"]: c for c in min_ae["candidates"]}
        self.assertTrue(min_ae_by_id["teach_etd_large_3c96"]["feasible"])
        self.assertEqual(min_ae_by_id["teach_etd_large_3c96"]["checks"]["min_ae"]["status"], "PASS")
        for core_id in ("teach_etd_low_3c96", "teach_eq_medium_3c96"):
            candidate = min_ae_by_id[core_id]
            self.assertFalse(candidate["feasible"])
            self.assertEqual(candidate["checks"]["min_ae"]["status"], "FAIL")
            self.assertTrue(any(r.startswith("min_ae:") for r in candidate["rejection_reasons"]))

    def test_height_footprint_and_volume_constraints(self) -> None:
        low_power = dict(output_power_w=10.0)
        height = cl.select_cores(
            base_requirements(max_height_m=0.0095, **low_power)
        )
        feasible_ids = {c["core_id"] for c in height["ranked"]}
        self.assertEqual(feasible_ids, {"teach_ui_slim_3f3", "teach_ui_micro_n87", "teach_eq_hf_3f4"})
        for core_id in feasible_ids:
            self.assertEqual(
                next(c for c in height["ranked"] if c["core_id"] == core_id)["checks"]["height"]["status"],
                "PASS",
            )
        by_id = {c["core_id"]: c for c in height["candidates"]}
        for core_id in ("teach_ui_wide_3f36", "teach_eq_low_pc95", "teach_eq_medium_3c96", "teach_etd_low_3c96"):
            self.assertFalse(by_id[core_id]["feasible"])
            self.assertEqual(by_id[core_id]["checks"]["height"]["status"], "FAIL")
            self.assertTrue(any(r.startswith("height:") for r in by_id[core_id]["rejection_reasons"]))

        footprint = cl.select_cores(
            base_requirements(max_footprint_m=0.030, **low_power)
        )
        fp_by_id = {c["core_id"]: c for c in footprint["candidates"]}
        self.assertTrue(fp_by_id["teach_ui_micro_n87"]["feasible"])
        self.assertEqual(fp_by_id["teach_ui_micro_n87"]["checks"]["footprint_max_dim"]["status"], "PASS")
        for core_id in ("teach_ui_wide_3f36", "teach_ui_slim_3f3", "teach_eq_medium_3c96", "teach_etd_large_3c96"):
            self.assertFalse(fp_by_id[core_id]["feasible"])
            self.assertEqual(fp_by_id[core_id]["checks"]["footprint_max_dim"]["status"], "FAIL")
            self.assertTrue(
                any(r.startswith("footprint_max_dim:") for r in fp_by_id[core_id]["rejection_reasons"])
            )
        self.assertEqual(fp_by_id["teach_e_small_3c90"]["checks"]["footprint_max_dim"]["status"], "PASS")

        footprint_area = cl.select_cores(
            base_requirements(max_footprint_area_m2=4.0e-4, **low_power)
        )
        fa_by_id = {c["core_id"]: c for c in footprint_area["candidates"]}
        self.assertTrue(fa_by_id["teach_ui_micro_n87"]["feasible"])
        self.assertEqual(fa_by_id["teach_ui_micro_n87"]["checks"]["footprint_area"]["status"], "PASS")
        self.assertFalse(fa_by_id["teach_etd_low_3c96"]["feasible"])
        self.assertEqual(fa_by_id["teach_etd_low_3c96"]["checks"]["footprint_area"]["status"], "FAIL")

        volume = cl.select_cores(base_requirements(max_volume_m3=7.0e-6, **low_power))
        volume_feasible = {c["core_id"] for c in volume["ranked"]}
        self.assertEqual(len(volume_feasible), 7)
        self.assertIn("teach_ui_slim_3f3", volume_feasible)
        self.assertNotIn("teach_ui_wide_3f36", volume_feasible)
        vol_by_id = {c["core_id"]: c for c in volume["candidates"]}
        self.assertFalse(vol_by_id["teach_e_large_3c95"]["feasible"])
        self.assertEqual(vol_by_id["teach_e_large_3c95"]["checks"]["max_volume"]["status"], "FAIL")
        self.assertTrue(
            any(r.startswith("max_volume:") for r in vol_by_id["teach_e_large_3c95"]["rejection_reasons"])
        )

    def test_temperature_checks_and_thermal_unverified(self) -> None:
        # Verified loss but estimated temperature exceeds max_temp_c -> rejected.
        hot = cl.select_cores(
            base_requirements(output_power_w=300.0, ambient_c=90.0, max_temp_c=100.0),
            materials=["PC95"],
        )
        self.assertFalse(hot["feasible"])
        self.assertEqual(hot["status"], "NO_FEASIBLE_CORE")
        candidate = hot["candidates"][0]
        self.assertFalse(candidate["feasible"])
        self.assertEqual(candidate["material_loss"]["status"], "EVALUATED")
        self.assertGreater(candidate["metrics"]["estimated_temperature_c"], 100.0)
        self.assertEqual(candidate["checks"]["temperature_rise"]["status"], "FAIL")
        self.assertTrue(any(r.startswith("temperature_rise:") for r in candidate["rejection_reasons"]))
        self.assertTrue(any("temperature_rise" in r for r in hot["top_rejection_reasons"]))

        # PC95 at 95 C is off the discrete temperature grid -> loss/thermal UNVERIFIED.
        off_grid = cl.select_cores(
            base_requirements(output_power_w=300.0, max_temp_c=95.0), materials=["PC95"]
        )
        self.assertTrue(off_grid["feasible"])
        self.assertEqual(off_grid["status"], "FEASIBLE_WITH_UNVERIFIED_CHECKS")
        cand = off_grid["candidates"][0]
        self.assertTrue(cand["feasible"])
        self.assertFalse(cand["feasible_checks_complete"])
        self.assertEqual(cand["status"], "FEASIBLE_WITH_UNVERIFIED_CHECKS")
        self.assertEqual(cand["material_loss"]["status"], "UNVERIFIED")
        self.assertEqual(cand["material_loss"]["temperature_c"], 95.0)
        self.assertEqual(cand["checks"]["temperature_rise"]["status"], "UNVERIFIED")
        self.assertIn("material_loss", cand["unverified_checks"])
        self.assertIn("temperature_rise", cand["unverified_checks"])

        # Explicit operating temperature decouples loss evaluation from max_temp_c.
        op = cl.select_cores(
            base_requirements(
                output_power_w=300.0,
                ambient_c=25.0,
                max_temp_c=100.0,
                operating_temp_c=100.0,
            ),
            materials=["PC95"],
        )
        op_cand = op["candidates"][0]
        self.assertEqual(op["status"], "FEASIBLE_SCREENING_ONLY")
        self.assertEqual(op_cand["metrics"]["core_loss_temperature_source"], "user_supplied_operating_temp_c")
        self.assertEqual(op_cand["material_loss"]["status"], "EVALUATED")

        # User-supplied R_th overrides the assumed h surface model.
        rth = cl.select_cores(
            base_requirements(
                output_power_w=300.0,
                thermal_resistance_k_per_w=500.0,
                h_w_m2k=5.0,
            ),
            materials=["PC95"],
        )
        rth_cand = rth["candidates"][0]
        self.assertFalse(rth_cand["feasible"])
        self.assertEqual(rth_cand["checks"]["temperature_rise"]["status"], "FAIL")
        self.assertEqual(
            rth_cand["thermal"]["thermal_resistance_source"],
            "user_supplied_thermal_resistance_k_per_w",
        )
        self.assertAlmostEqual(
            rth_cand["metrics"]["temperature_rise_k"],
            rth_cand["metrics"]["core_loss_w"] * 500.0,
            places=12,
        )

        # User-supplied h over the core surface area.
        h_override = cl.select_cores(
            base_requirements(output_power_w=300.0, h_w_m2k=20.0), materials=["PC95"]
        )
        h_cand = h_override["candidates"][0]
        surface = h_cand["geometry"]["surface_area_m2"]
        self.assertAlmostEqual(
            h_cand["thermal"]["thermal_resistance_k_per_w"], 1.0 / (20.0 * surface), places=10
        )
        self.assertTrue(any("user-supplied h_w_m2k=20" in a for a in h_cand["thermal"]["assumptions"]))

        # Ferroxcube candidates: strict material loss is UNVERIFIED -> thermal UNVERIFIED.
        ferro = cl.select_cores(
            base_requirements(output_power_w=10.0), materials=["3C96"]
        )
        self.assertEqual(ferro["status"], "FEASIBLE_WITH_UNVERIFIED_CHECKS")
        for cand in ferro["ranked"]:
            self.assertTrue(cand["feasible"])
            self.assertFalse(cand["feasible_checks_complete"])
            self.assertEqual(cand["checks"]["temperature_rise"]["status"], "UNVERIFIED")
            # window/area-product/electrical checks still passed
            self.assertEqual(cand["checks"]["flux_density"]["status"], "PASS")
            self.assertEqual(cand["checks"]["window_fill"]["status"], "PASS")
            self.assertEqual(cand["checks"]["area_product"]["status"], "PASS")
        self.assertTrue(any("UNVERIFIED checks" in w for w in ferro["warnings"]))

    def test_custom_cores_in_selection_and_missing_geometry_data(self) -> None:
        custom = custom_pc95_geometry()
        bundled = cl.select_cores(base_requirements(), materials=["PC95"])
        selected = cl.select_cores(base_requirements(), cores=[custom])
        self.assertEqual(selected["status"], "FEASIBLE_SCREENING_ONLY")
        self.assertEqual(selected["candidate_count"], 1)
        cand = selected["best"]
        base_best = bundled["best"]
        self.assertEqual(cand["core_id"], "user_pc95_like")
        self.assertEqual(cand["data_status"], cl.USER_DATA_STATUS)
        self.assertEqual(cand["verification_status"], cl.USER_VERIFICATION_STATUS)
        self.assertEqual(cand["feasible"], base_best["feasible"])
        self.assertEqual(cand["metrics"]["primary_turns"], base_best["metrics"]["primary_turns"])
        self.assertAlmostEqual(cand["metrics"]["core_loss_w"], base_best["metrics"]["core_loss_w"], places=15)
        self.assertAlmostEqual(
            cand["metrics"]["estimated_temperature_c"],
            base_best["metrics"]["estimated_temperature_c"],
            places=12,
        )

        # Same geometry without height/footprint/surface data: explicit envelope constraint rejects.
        bare = cl.make_core_record(
            "bare_pc95",
            "Bare PC95 core",
            "EQ",
            "PC95",
            70.0e-6,
            140.0e-6,
            70.0e-6 * 52.0e-3,
            52.0e-3,
            "User datasheet bare record",
        )
        bare_result = cl.select_cores(
            base_requirements(output_power_w=300.0, max_height_m=0.05), cores=[bare]
        )
        self.assertFalse(bare_result["feasible"])
        bare_cand = bare_result["candidates"][0]
        self.assertFalse(bare_cand["feasible"])
        self.assertEqual(bare_cand["checks"]["height"]["status"], "UNVERIFIED")
        self.assertTrue(any(r.startswith("height:") for r in bare_cand["rejection_reasons"]))

        # Without envelope constraints: geometry/electrical pass, thermal UNVERIFIED (no surface area).
        bare_thermal = cl.select_cores(
            base_requirements(output_power_w=300.0), cores=[bare]
        )
        bt_cand = bare_thermal["candidates"][0]
        self.assertTrue(bt_cand["feasible"])
        self.assertEqual(bt_cand["thermal"]["status"], "UNVERIFIED_NO_THERMAL_PATH")
        self.assertEqual(bt_cand["checks"]["temperature_rise"]["status"], "UNVERIFIED")
        self.assertIn("temperature_rise", bt_cand["unverified_checks"])
        self.assertEqual(bt_cand["material_loss"]["status"], "EVALUATED")

        # User R_th lets thermal screening proceed even without surface_area_m2.
        bare_rth = cl.select_cores(
            base_requirements(output_power_w=300.0, thermal_resistance_k_per_w=50.0),
            cores=[bare],
        )
        rth_cand = bare_rth["candidates"][0]
        self.assertEqual(rth_cand["thermal"]["status"], "ESTIMATED_CORE_LOSS_ONLY")
        self.assertEqual(bare_rth["status"], "FEASIBLE_SCREENING_ONLY")

        # Unknown material: geometry screen passes, material loss stays UNVERIFIED.
        unknown_mat = cl.make_core_record(
            "unknown_mat_core",
            "Unknown material core",
            "E",
            "MYSTERY_FERRITE",
            80.0e-6,
            60.0e-6,
            80.0e-6 * 55.0e-3,
            55.0e-3,
            "User datasheet with non-v013 material",
        )
        unknown_result = cl.select_cores(
            base_requirements(output_power_w=10.0), cores=[unknown_mat]
        )
        u_cand = unknown_result["candidates"][0]
        self.assertTrue(u_cand["feasible"])
        self.assertEqual(u_cand["material_loss"]["status"], "UNVERIFIED")
        self.assertEqual(set(u_cand["material_loss"]["available_materials"]), EXPECTED_MATERIALS)
        self.assertTrue(any("material" in r for r in u_cand["material_loss"]["unverified_reasons"]))
        self.assertIn("material_loss", u_cand["unverified_checks"])

        # Passing bundled teaching records through `cores=` is accepted; duplicates are rejected.
        teaching = cl.load_cores()[:2]
        through = cl.select_cores(base_requirements(output_power_w=5.0), cores=teaching)
        self.assertEqual(through["candidate_count"], 2)
        with self.assertRaises(ValueError):
            cl.select_cores(base_requirements(), cores=teaching + [teaching[0]])
        with self.assertRaises(ValueError):
            cl.select_cores(base_requirements(), cores=["not a record"])  # type: ignore[list-item]

    def test_material_filter_and_defaults_are_explicit(self) -> None:
        only_pc95 = cl.select_cores(base_requirements(output_power_w=50.0), materials=["pc95", "PC95"])
        self.assertEqual(only_pc95["candidate_count"], 1)
        self.assertEqual(only_pc95["candidates"][0]["material"], "PC95")
        self.assertEqual(only_pc95["material_filter"]["requested"], ["pc95", "PC95"])

        unknown = cl.select_cores(base_requirements(), materials=["3C97", "NOT_A_MATERIAL"])
        self.assertFalse(unknown["feasible"])
        self.assertEqual(unknown["status"], "NO_FEASIBLE_CORE")
        self.assertEqual(unknown["candidate_count"], 0)
        self.assertEqual(unknown["material_filter"]["unknown_names"], ["3C97", "NOT_A_MATERIAL"])
        self.assertEqual(unknown["material_filter"]["matched_core_count"], 0)
        self.assertTrue(unknown["top_rejection_reasons"])
        self.assertTrue(any("not in the v013 Steinmetz dataset" in w for w in unknown["warnings"]))
        self.assert_json_roundtrip(unknown)

        empty = cl.select_cores(base_requirements(), materials=[])
        self.assertFalse(empty["feasible"])
        self.assertEqual(empty["status"], "NO_FEASIBLE_CORE")
        self.assertEqual(empty["candidate_count"], 0)
        self.assertEqual(empty["material_filter"]["unknown_names"], [])

        mixed_unknown = cl.select_cores(base_requirements(output_power_w=10.0), materials=["3C96", "NOPE"])
        self.assertTrue(mixed_unknown["feasible"])
        self.assertEqual(mixed_unknown["material_filter"]["unknown_names"], ["NOPE"])
        self.assertEqual({c["material"] for c in mixed_unknown["candidates"]}, {"3C96"})

        for bad_materials in ("PC95", [1], [""], 123):
            with self.assertRaises(ValueError):
                cl.select_cores(base_requirements(), materials=bad_materials)  # type: ignore[arg-type]

        # Minimal requirements: no temperature, J, fill factor or efficiency supplied.
        minimal = dict(
            output_power_w=20.0,
            frequency_hz=100000.0,
            input_voltage_v=400.0,
            output_voltage_v=12.0,
            bmax_t=0.15,
            unknown_extra_key="ignored",
        )
        result = cl.select_cores(minimal, materials=["PC95"])
        self.assertTrue(result["feasible"])
        self.assertEqual(result["status"], "FEASIBLE_WITH_UNVERIFIED_CHECKS")
        req = result["requirements"]
        self.assertEqual(req["defaults_applied"],
                         {"current_density_a_mm2": 4.0, "fill_factor": 0.3, "efficiency": 1.0})
        self.assertEqual(req["current_density_a_mm2"], 4.0)
        self.assertEqual(req["fill_factor"], 0.3)
        self.assertEqual(req["efficiency"], 1.0)
        self.assertIsNone(req["ambient_c"])
        self.assertIsNone(req["max_temp_c"])
        self.assertIsNone(req["primary_turns"])
        assumptions = " ".join(result["assumptions"])
        self.assertIn("NOT a standard", assumptions)
        self.assertIn("current_density_a_mm2 not given", assumptions)
        self.assertIn("fill_factor not given", assumptions)
        self.assertIn("ideal efficiency 1.0 assumed", assumptions)
        self.assertIn("UNVERIFIED assumption", assumptions)
        self.assertTrue(any("ambient_c" in u for u in result["unverified"]))
        self.assertTrue(any("max_temp_c" in u for u in result["unverified"]))
        self.assertTrue(any("unknown requirement key" in w and "unknown_extra_key" in w for w in result["warnings"]))
        self.assertTrue(any("Copper/winding loss" in u or "Winding/copper loss" in u for u in result["unverified"]))
        cand = result["candidates"][0]
        self.assertTrue(cand["feasible"])
        self.assertFalse(cand["feasible_checks_complete"])
        self.assertEqual(cand["checks"]["temperature_rise"]["status"], "NOT_APPLICABLE")
        self.assertEqual(cand["thermal"]["status"], "NOT_APPLICABLE_NO_AMBIENT")
        self.assertEqual(cand["material_loss"]["status"], "UNVERIFIED")
        self.assertIn("material_loss", cand["unverified_checks"])
        self.assertEqual(cand["material_loss"]["temperature_c"], None)
        self.assertIsNone(cand["metrics"]["core_loss_w"])
        self.assert_json_roundtrip(result)

        # max_temp_c without ambient_c: temperature-rise check remains UNVERIFIED.
        no_ambient = cl.select_cores(
            dict(minimal, max_temp_c=100.0), materials=["PC95"]
        )
        na_cand = no_ambient["candidates"][0]
        self.assertTrue(na_cand["feasible"])
        self.assertEqual(na_cand["checks"]["temperature_rise"]["status"], "NOT_APPLICABLE")
        self.assertIn("temperature_rise", na_cand["unverified_checks"])
        self.assertEqual(na_cand["material_loss"]["status"], "EVALUATED")

        # Core loss limit: verified pass/fail and unverified handling.
        max_loss_fail = cl.select_cores(
            base_requirements(output_power_w=300.0, max_core_loss_w=0.01), materials=["PC95"]
        )
        self.assertFalse(max_loss_fail["feasible"])
        cand = max_loss_fail["candidates"][0]
        self.assertEqual(cand["checks"]["core_loss_limit"]["status"], "FAIL")
        self.assertTrue(any(r.startswith("core_loss_limit:") for r in cand["rejection_reasons"]))

        max_loss_pass = cl.select_cores(
            base_requirements(output_power_w=300.0, max_core_loss_w=1.0), materials=["PC95"]
        )
        self.assertTrue(max_loss_pass["feasible"])
        self.assertEqual(max_loss_pass["candidates"][0]["checks"]["core_loss_limit"]["status"], "PASS")

        max_loss_unverified = cl.select_cores(
            base_requirements(output_power_w=10.0, max_core_loss_w=0.01), materials=["3C96"]
        )
        self.assertTrue(max_loss_unverified["feasible"])
        for cand in max_loss_unverified["ranked"]:
            self.assertEqual(cand["checks"]["core_loss_limit"]["status"], "UNVERIFIED")
            self.assertIn("core_loss_limit", cand["unverified_checks"])

    def test_invalid_requirements_raise_value_error(self) -> None:
        with self.assertRaises(ValueError):
            cl.select_cores("not a dict")  # type: ignore[arg-type]
        for key in ("output_power_w", "frequency_hz", "input_voltage_v", "output_voltage_v", "bmax_t"):
            req = base_requirements()
            req.pop(key)
            with self.assertRaises(ValueError, msg=key):
                cl.select_cores(req)
            with self.assertRaises(ValueError, msg=f"{key}=None"):
                cl.select_cores({**base_requirements(), key: None})
        bad_overrides = [
            {"output_power_w": 0.0},
            {"output_power_w": -5.0},
            {"output_power_w": True},
            {"frequency_hz": -1.0},
            {"frequency_hz": float("nan")},
            {"input_voltage_v": 0.0},
            {"output_voltage_v": "12"},
            {"bmax_t": 0.0},
            {"bmax_t": 1.5},
            {"primary_turns": 0},
            {"primary_turns": 4.5},
            {"primary_turns": True},
            {"current_density_a_mm2": 0.0},
            {"fill_factor": 0.0},
            {"fill_factor": 1.2},
            {"efficiency": 0.0},
            {"efficiency": 1.1},
            {"ambient_c": -300.0},
            {"ambient_c": "25"},
            {"max_temp_c": 20.0},  # below ambient 25 C
            {"max_height_m": -0.01},
            {"max_footprint_m": 0.0},
            {"max_footprint_area_m2": float("inf")},
            {"min_ae_m2": -1.0e-6},
            {"max_volume_m3": 0.0},
            {"max_core_loss_w": -1.0},
            {"h_w_m2k": 0.0},
            {"thermal_resistance_k_per_w": -1.0},
            {"operating_temp_c": float("nan")},
        ]
        for override in bad_overrides:
            with self.assertRaises(ValueError, msg=repr(override)):
                cl.select_cores({**base_requirements(), **override})


class IsolationTests(unittest.TestCase):
    def test_module_imports_only_stdlib_and_existing_analytical_helpers(self) -> None:
        source = MODULE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported.add(node.module)
        self.assertTrue(imported)
        roots = {name.split(".")[0] for name in imported}
        self.assertFalse(roots & FORBIDDEN_IMPORT_ROOTS, roots & FORBIDDEN_IMPORT_ROOTS)
        allowed_stdlib = {"__future__", "copy", "json", "math", "os", "tempfile", "pathlib", "typing"}
        allowed_planarmag = {
            "planarmag.analytical.core_loss",
            "planarmag.analytical.core_materials",
        }
        for name in imported:
            if name == "planarmag" or name.startswith("planarmag."):
                self.assertIn(name, allowed_planarmag, name)
            else:
                self.assertIn(name, allowed_stdlib, name)
        lowered = source.lower()
        for token in ("urllib", "http://", "https://", "socket", "pyfemm",
                      "win32com", "subprocess", "aedt", "plecs", "jsonrpc"):
            self.assertNotIn(token, lowered, token)

    def test_library_works_with_socket_disabled(self) -> None:
        original_socket = socket.socket
        original_create = socket.create_connection

        def _blocked(*args: object, **kwargs: object) -> None:
            raise AssertionError("network access attempted by core_library")

        try:
            socket.socket = _blocked  # type: ignore[assignment]
            socket.create_connection = _blocked  # type: ignore[assignment]
            self.assertEqual(len(cl.list_materials(100)), 10)
            self.assertEqual(cl.get_material("PC95", 100)["status"], "APPLICABLE_AT_TEMPERATURE")
            self.assertEqual(
                cl.material_loss("PC95", 100000.0, 0.1, 100.0, volume_m3=1.0e-6)["status"],
                "EVALUATED",
            )
            self.assertEqual(cl.material_loss("3C96", 100000.0, 0.1, 100.0)["status"], "UNVERIFIED")
            self.assertGreater(len(cl.list_cores()), 0)
            result = cl.select_cores(base_requirements())
            self.assertGreater(result["candidate_count"], 0)
            self.assertEqual(result["hardware"], "NOT_RELEASED")
        finally:
            socket.socket = original_socket
            socket.create_connection = original_create


if __name__ == "__main__":
    unittest.main()
