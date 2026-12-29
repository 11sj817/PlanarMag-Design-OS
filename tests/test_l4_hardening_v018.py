"""V0.1.8 hardening tests for L4 intake strict/preflight and synthetic boundaries.

All records and raw files are synthetic in-memory / temporary-directory
fixtures under ``D:\\Temp\\19863\\opencode\\v018_l4_tmp``.  The tests prove
software behaviour only: no real L4 measurement exists in this repository,
no database is touched and hardware remains NOT_RELEASED.
"""

from __future__ import annotations

import copy
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for _entry in (str(SRC), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from planarmag.core.models import MeasurementResult, SourceKind, ValidationStatus  # noqa: E402
from planarmag.experiments import l4_measurements as l4  # noqa: E402
from tests.test_l4_measurements import (  # noqa: E402
    EXAMPLE_PATH,
    MARKER,
    RAW_BYTES,
    make_record,
)

TEMP_ROOT = Path(tempfile.gettempdir()) / "pmdos_v018_l4_tmp"


def _tempdir(prefix: str) -> tempfile.TemporaryDirectory[str]:
    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix=prefix, dir=str(TEMP_ROOT))


def _write_raw(root: Path, content: bytes = RAW_BYTES) -> Path:
    target = root / "raw" / "foil_dc.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return target


class TestStrictPreflightBoundary(unittest.TestCase):
    def test_default_without_archive_root_is_explicit_preflight_not_formal(self) -> None:
        validation = l4.validate_l4_record(make_record("r_dc"))
        self.assertTrue(validation.ok, validation.errors)
        self.assertFalse(validation.strict)
        self.assertEqual(validation.mode, "preflight")
        self.assertEqual(validation.mode, l4.INTAKE_MODE_PREFLIGHT)
        self.assertTrue(validation.preflight)
        self.assertFalse(validation.archive_root_provided)
        self.assertFalse(validation.formal_acceptance)
        self.assertEqual(validation.acceptance_status, l4.ACCEPTANCE_PREFLIGHT_ONLY)
        self.assertEqual(validation.raw_file_checks[0].status, "ARCHIVE_ROOT_NOT_PROVIDED")
        blockers = validation.formal_acceptance_blockers
        self.assertIn("strict_mode_disabled_preflight_only", blockers)
        self.assertIn("archive_root_not_provided", blockers)
        self.assertIn("raw_file_not_hash_verified:raw/foil_dc.csv:ARCHIVE_ROOT_NOT_PROVIDED", blockers)
        payload = validation.as_dict()
        self.assertFalse(payload["strict"])
        self.assertTrue(payload["preflight"])
        self.assertEqual(payload["mode"], "preflight")
        self.assertFalse(payload["formal_acceptance"])
        self.assertTrue(payload["ok"])
        json.dumps(payload, allow_nan=False)
        with self.assertRaises(ValueError):
            l4.require_formal_acceptance(validation)

    def test_preflight_missing_raw_file_ok_is_explicitly_not_accepted(self) -> None:
        with _tempdir("v018_preflight_missing_") as tmp:
            root = Path(tmp)
            validation = l4.validate_l4_record(make_record("r_dc"), archive_root=root)
            self.assertTrue(validation.ok, validation.errors)
            self.assertFalse(validation.formal_acceptance)
            self.assertEqual(validation.mode, "preflight")
            self.assertEqual(validation.raw_file_checks[0].status, "FILE_ABSENT")
            self.assertTrue(any("file absent" in warning.lower() for warning in validation.warnings))
            self.assertIn(
                "raw_file_not_hash_verified:raw/foil_dc.csv:FILE_ABSENT",
                validation.formal_acceptance_blockers,
            )
            self.assertEqual(validation.acceptance_status, l4.ACCEPTANCE_PREFLIGHT_ONLY)
            with self.assertRaises(ValueError):
                l4.require_formal_acceptance(validation)

            legacy_strict_presence = l4.validate_l4_record(
                make_record("r_dc"), archive_root=root, require_raw_files_present=True
            )
            self.assertFalse(legacy_strict_presence.ok)
            self.assertFalse(legacy_strict_presence.formal_acceptance)
            self.assertEqual(legacy_strict_presence.acceptance_status, l4.ACCEPTANCE_REJECTED)
            self.assertIn("file absent", "\n".join(legacy_strict_presence.errors).lower())

    def test_preflight_with_present_hash_verified_raw_is_still_not_formal(self) -> None:
        with _tempdir("v018_preflight_present_") as tmp:
            root = Path(tmp)
            _write_raw(root)
            validation = l4.validate_l4_record(make_record("r_dc"), archive_root=root)
            self.assertTrue(validation.ok, validation.errors)
            self.assertEqual(validation.raw_file_checks[0].status, "HASH_VERIFIED")
            self.assertFalse(validation.strict)
            self.assertFalse(validation.formal_acceptance)
            self.assertEqual(validation.acceptance_status, l4.ACCEPTANCE_PREFLIGHT_ONLY)
            self.assertIn("strict_mode_disabled_preflight_only", validation.formal_acceptance_blockers)
            with self.assertRaises(ValueError):
                l4.require_formal_acceptance(validation)

    def test_default_parse_and_load_intake_are_marked_preflight(self) -> None:
        with _tempdir("v018_preflight_load_") as tmp:
            root = Path(tmp)
            _write_raw(root)
            raw = make_record("r_dc")
            path = root / "record.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            loaded = l4.load_l4_records(path, archive_root=root)
            self.assertTrue(loaded.ok, loaded.summary())
            self.assertFalse(loaded.strict)
            self.assertTrue(loaded.preflight)
            self.assertEqual(loaded.mode, "preflight")
            self.assertFalse(loaded.formal_acceptance)
            self.assertEqual(loaded.acceptance_status, l4.ACCEPTANCE_PREFLIGHT_ONLY)
            self.assertEqual(len(loaded.records), 1)  # legacy accessor preserved
            self.assertEqual(loaded.formally_accepted_records, [])
            summary = loaded.summary()
            self.assertFalse(summary["strict"])
            self.assertTrue(summary["preflight"])
            self.assertFalse(summary["formal_acceptance"])
            self.assertEqual(summary["acceptance_status"], l4.ACCEPTANCE_PREFLIGHT_ONLY)
            self.assertIn("strict_mode_disabled_preflight_only", summary["formal_acceptance_blockers"])
            json.dumps(summary, allow_nan=False)
            with self.assertRaises(ValueError):
                l4.require_formal_acceptance(loaded)

            parsed = l4.parse_l4_text(json.dumps(raw), fmt="json", archive_root=root)
            self.assertTrue(parsed.ok, parsed.summary())
            self.assertFalse(parsed.formal_acceptance)
            self.assertTrue(parsed.preflight)

    def test_strict_with_archive_root_and_hash_verified_raw_is_formal(self) -> None:
        with _tempdir("v018_strict_ok_") as tmp:
            root = Path(tmp)
            _write_raw(root)
            raw = make_record("r_dc")
            validation = l4.validate_l4_record(raw, archive_root=root, strict=True)
            self.assertTrue(validation.ok, validation.errors)
            self.assertTrue(validation.strict)
            self.assertFalse(validation.preflight)
            self.assertEqual(validation.mode, "strict")
            self.assertTrue(validation.archive_root_provided)
            self.assertTrue(validation.formal_acceptance)
            self.assertEqual(validation.acceptance_status, l4.ACCEPTANCE_STRICT_FORMAL)
            self.assertEqual(validation.formal_acceptance_blockers, [])
            self.assertEqual(validation.raw_file_checks[0].status, "HASH_VERIFIED")
            assert validation.record is not None
            # Formal intake acceptance is a raw-file gate only; evidence remains unverified.
            self.assertEqual(validation.record.verification_status, "UNVERIFIED_L4_IMPORT")
            self.assertEqual(l4.HARDWARE_STATUS, "NOT_RELEASED")
            l4.require_formal_acceptance(validation)

            path = root / "record.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            loaded = l4.load_l4_records(path, archive_root=root, strict=True)
            self.assertTrue(loaded.ok, loaded.summary())
            self.assertTrue(loaded.strict)
            self.assertFalse(loaded.preflight)
            self.assertEqual(loaded.mode, "strict")
            self.assertTrue(loaded.formal_acceptance)
            self.assertEqual(loaded.acceptance_status, l4.ACCEPTANCE_STRICT_FORMAL)
            self.assertEqual(loaded.formal_acceptance_blockers, [])
            self.assertEqual(len(loaded.formally_accepted_records), 1)
            self.assertEqual(loaded.formally_accepted_records[0].measurement_id, raw["measurement_id"])
            summary = loaded.summary()
            self.assertTrue(summary["formal_acceptance"])
            self.assertEqual(summary["acceptance_status"], l4.ACCEPTANCE_STRICT_FORMAL)
            json.dumps(summary, allow_nan=False)
            l4.require_formal_acceptance(loaded)

    def test_strict_without_archive_root_is_rejected(self) -> None:
        validation = l4.validate_l4_record(make_record("r_dc"), strict=True)
        self.assertFalse(validation.ok)
        self.assertFalse(validation.formal_acceptance)
        self.assertEqual(validation.acceptance_status, l4.ACCEPTANCE_REJECTED)
        self.assertIn("archive_root", "\n".join(validation.errors).lower())
        self.assertEqual(validation.raw_file_checks[0].status, "ARCHIVE_ROOT_NOT_PROVIDED")
        self.assertFalse(validation.archive_root_provided)
        with self.assertRaises(ValueError):
            l4.require_formal_acceptance(validation)

        parsed = l4.parse_l4_text(json.dumps(make_record("r_dc")), fmt="json", strict=True)
        self.assertFalse(parsed.ok)
        self.assertFalse(parsed.formal_acceptance)
        self.assertEqual(parsed.records, [])
        self.assertEqual(parsed.formally_accepted_records, [])
        self.assertTrue(any("strict mode requires an explicit archive_root" in e for e in parsed.batch_errors))
        self.assertEqual(parsed.acceptance_status, l4.ACCEPTANCE_REJECTED)
        with self.assertRaises(ValueError):
            l4.require_formal_acceptance(parsed)

    def test_strict_rejects_missing_tampered_size_mismatch_and_directory_entry(self) -> None:
        with _tempdir("v018_strict_bad_raw_") as tmp:
            root = Path(tmp)
            missing = l4.validate_l4_record(make_record("r_dc"), archive_root=root, strict=True)
            self.assertFalse(missing.ok)
            self.assertFalse(missing.formal_acceptance)
            self.assertEqual(missing.raw_file_checks[0].status, "FILE_ABSENT")
            self.assertIn("file absent", "\n".join(missing.errors).lower())
            self.assertIn("strict mode", "\n".join(missing.errors).lower())

            target = _write_raw(root, RAW_BYTES + b"tampered")
            tampered = l4.validate_l4_record(make_record("r_dc"), archive_root=root, strict=True)
            self.assertFalse(tampered.ok)
            self.assertFalse(tampered.formal_acceptance)
            self.assertEqual(tampered.raw_file_checks[0].status, "HASH_MISMATCH")
            self.assertIn("sha-256 mismatch", "\n".join(tampered.errors).lower())

            target.write_bytes(RAW_BYTES)
            raw_size = make_record("r_dc")
            raw_size["raw_files"][0]["size_bytes"] = len(RAW_BYTES) + 1
            size_bad = l4.validate_l4_record(raw_size, archive_root=root, strict=True)
            self.assertFalse(size_bad.ok)
            self.assertFalse(size_bad.formal_acceptance)
            self.assertIn("size_bytes mismatch", "\n".join(size_bad.errors).lower())

            target.unlink()
            target.mkdir(parents=True)
            directory_entry = l4.validate_l4_record(make_record("r_dc"), archive_root=root, strict=True)
            self.assertFalse(directory_entry.ok)
            self.assertFalse(directory_entry.formal_acceptance)
            self.assertEqual(directory_entry.raw_file_checks[0].status, "NOT_A_FILE")

    def test_strict_rejects_synthetic_records_even_with_example_flag(self) -> None:
        with _tempdir("v018_strict_synthetic_") as tmp:
            root = Path(tmp)
            _write_raw(root)
            raw = make_record("r_dc")
            raw["data_class"] = MARKER
            validation = l4.validate_l4_record(
                raw, archive_root=root, strict=True, allow_synthetic_example=True
            )
            self.assertFalse(validation.ok)
            self.assertFalse(validation.formal_acceptance)
            self.assertIn("strict intake: synthetic", "\n".join(validation.errors).lower())
            self.assertEqual(validation.acceptance_status, l4.ACCEPTANCE_REJECTED)

            parsed = l4.parse_l4_text(
                json.dumps(raw),
                fmt="json",
                archive_root=root,
                strict=True,
                allow_synthetic_example=True,
            )
            self.assertFalse(parsed.ok)
            self.assertFalse(parsed.formal_acceptance)
            self.assertEqual(parsed.records, [])
            self.assertTrue(
                any("cannot be combined with allow_synthetic_example=True" in e for e in parsed.batch_errors),
                parsed.batch_errors,
            )

    def test_example_artifact_stays_synthetic_demo_and_never_formally_accepted(self) -> None:
        result = l4.validate_l4_example_artifact(EXAMPLE_PATH)
        self.assertTrue(result.ok, result.summary())
        self.assertTrue(result.is_synthetic_example)
        self.assertTrue(result.contains_synthetic_records)
        self.assertFalse(result.strict)
        self.assertEqual(result.mode, "preflight")
        self.assertFalse(result.formal_acceptance)
        self.assertEqual(result.acceptance_status, l4.ACCEPTANCE_SYNTHETIC_DEMO)
        self.assertEqual(result.formally_accepted_records, [])
        self.assertIn("synthetic_records_present", result.formal_acceptance_blockers)
        with self.assertRaises(ValueError):
            l4.require_formal_acceptance(result)


class TestSyntheticConversionBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.example = l4.validate_l4_example_artifact(EXAMPLE_PATH)
        assert cls.example.records, cls.example.summary()
        cls.synthetic = cls.example.records[0]

    def test_synthetic_default_conversion_is_quarantined_not_core_result(self) -> None:
        result = self.synthetic.to_measurement_result()
        self.assertIsInstance(result, l4.SyntheticRecordQuarantine)
        self.assertNotIsInstance(result, MeasurementResult)
        self.assertFalse(result.is_measurement_result)
        self.assertTrue(result.not_measurement_evidence)
        self.assertEqual(result.data_class, MARKER)
        self.assertIn(MARKER, result.synthetic_tags)
        self.assertEqual(result.provenance.source_kind, SourceKind.PENDING_VALIDATION)
        self.assertEqual(result.provenance.validation_status, ValidationStatus.UNVALIDATED)
        self.assertIn(MARKER, result.provenance.note or "")
        self.assertIn("NOT_A_MEASUREMENT_RESULT", result.provenance.note or "")
        self.assertIn("allow_synthetic_demo", result.quarantine_reason)
        self.assertFalse(hasattr(result, "values"))

    def test_synthetic_explicit_demo_conversion_stays_obviously_marked(self) -> None:
        result = self.synthetic.to_measurement_result(allow_synthetic_demo=True)
        self.assertIsInstance(result, MeasurementResult)
        self.assertEqual(result.provenance.source_kind, SourceKind.PENDING_VALIDATION)
        self.assertNotEqual(result.provenance.source_kind, SourceKind.MEASUREMENT)
        self.assertEqual(result.provenance.validation_status, ValidationStatus.UNVALIDATED)
        self.assertIn(MARKER, result.provenance.note or "")
        self.assertIn("SYNTHETIC_DEMO_NOT_MEASUREMENT_EVIDENCE", result.provenance.note or "")
        self.assertIn("allow_synthetic_demo=True", result.provenance.note or "")
        self.assertEqual(result.conditions["data_class"], MARKER)
        self.assertIs(result.conditions["synthetic_demo"], True)
        self.assertIs(result.conditions["not_measurement_evidence"], True)
        self.assertIn(MARKER, result.conditions["synthetic_tags_detected"])
        self.assertIs(result.conditions["formal_acceptance"], False)
        self.assertIs(result.conditions["l4_intake"]["synthetic_demo_allowed"], True)
        self.assertEqual(result.values, {self.synthetic.target_quantity: self.synthetic.value_si})
        roundtrip = MeasurementResult.model_validate(result.model_dump(mode="json"))
        self.assertEqual(roundtrip.provenance.source_kind, SourceKind.PENDING_VALIDATION)
        self.assertEqual(roundtrip.provenance.validation_status, ValidationStatus.UNVALIDATED)

    def test_allow_synthetic_demo_must_be_json_boolean(self) -> None:
        for bad in (1, 0, "true", None, []):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.synthetic.to_measurement_result(allow_synthetic_demo=bad)  # type: ignore[arg-type]

    def test_clean_measured_conversion_unchanged_but_not_formal(self) -> None:
        record = l4.L4MeasurementRecord.model_validate(make_record("r_dc"))
        self.assertEqual(record.synthetic_tags(), ())
        result = record.to_measurement_result()
        self.assertIsInstance(result, MeasurementResult)
        self.assertEqual(result.provenance.source_kind, SourceKind.MEASUREMENT)
        self.assertEqual(result.provenance.validation_status, ValidationStatus.UNVALIDATED)
        self.assertIs(result.conditions["synthetic_demo"], False)
        self.assertIs(result.conditions["not_measurement_evidence"], False)
        self.assertEqual(result.conditions["synthetic_tags_detected"], [])
        self.assertIs(result.conditions["formal_acceptance"], False)
        self.assertIs(result.conditions["l4_intake"]["formal_acceptance"], False)
        self.assertIs(result.conditions["l4_intake"]["strict_archive_verification_proven"], False)
        self.assertIn("formal acceptance not implied", result.provenance.note or "")

    def test_contaminated_measured_record_tags_are_detected_and_blocked(self) -> None:
        raw = make_record("r_dc")
        raw["data_class"] = "MEASURED_L4"
        raw["notes"] = "contaminated with SYNTHETIC_ONLY marker text"
        record = l4.L4MeasurementRecord.model_validate(raw)
        self.assertEqual(record.synthetic_tags(), ("SYNTHETIC_ONLY",))
        rejected = l4.validate_l4_record(raw)
        self.assertFalse(rejected.ok)
        self.assertIn("synthetic", "\n".join(rejected.errors).lower())
        inconsistent = l4.validate_l4_record(raw, allow_synthetic_example=True)
        self.assertFalse(inconsistent.ok)
        self.assertIn("inconsistent synthetic demo record", "\n".join(inconsistent.errors).lower())

        quarantined = record.to_measurement_result()
        self.assertIsInstance(quarantined, l4.SyntheticRecordQuarantine)
        self.assertEqual(quarantined.synthetic_tags, ("SYNTHETIC_ONLY",))
        demo = record.to_measurement_result(allow_synthetic_demo=True)
        self.assertIsInstance(demo, MeasurementResult)
        self.assertEqual(demo.provenance.source_kind, SourceKind.PENDING_VALIDATION)
        self.assertIs(demo.conditions["synthetic_demo"], True)
        self.assertIs(demo.conditions["not_measurement_evidence"], True)
        self.assertIn("SYNTHETIC_ONLY", demo.conditions["synthetic_tags_detected"])
        self.assertIn("SYNTHETIC_ONLY", demo.provenance.note or "")

        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference([record], {record.measurement_id: 0.0007})
        report = l4.compare_l4_to_reference(
            [record],
            {record.measurement_id: 0.0007},
            observation_tolerance_fraction=0.10,
            allow_synthetic_example=True,
        )
        row = report["rows"][0]
        self.assertIs(row["not_measurement_evidence"], True)
        self.assertEqual(row["evidence_status"], MARKER)
        self.assertEqual(row["coverage_status"], MARKER)
        self.assertEqual(row["tolerance_status"], MARKER)
        self.assertIn("SYNTHETIC_ONLY", row["synthetic_tags"])
        self.assertTrue(report["contains_synthetic_examples"])

    def test_example_records_report_demo_comparison_metadata(self) -> None:
        payload = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
        report = l4.compare_l4_to_reference(
            self.example,
            payload["example_reference_values"],
            observation_tolerance_fraction=0.10,
            allow_synthetic_example=True,
        )
        self.assertEqual(report["source_intake_mode"], "preflight")
        self.assertIs(report["source_intake_strict"], False)
        self.assertIs(report["source_intake_formal_acceptance"], False)
        self.assertEqual(report["source_intake_acceptance_status"], l4.ACCEPTANCE_SYNTHETIC_DEMO)
        self.assertIs(report["formal_acceptance_required_for_calibration"], True)
        self.assertFalse(report["calibration_performed"])
        self.assertFalse(report["model_updated"])
        self.assertEqual(report["hardware_status"], "NOT_RELEASED")
        self.assertTrue(any("preflight" in item.lower() for item in report["limitations"]))


class TestP3Hardening(unittest.TestCase):
    def _record(self, **overrides: Any) -> l4.L4MeasurementRecord:
        return l4.L4MeasurementRecord.model_validate(make_record("r_dc", **overrides))

    def test_reference_huge_integer_raises_value_error_not_overflow(self) -> None:
        record = self._record()
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference([record], {record.measurement_id: 10**400})
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference(
                [record],
                [l4.ModelReference(measurement_id=record.measurement_id, model_value_si=10**400)],
            )
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference(
                [record],
                {record.measurement_id: {"model_value_si": 10**400}},
            )

    def test_reference_mapping_key_must_match_inner_measurement_id(self) -> None:
        record = self._record()
        with self.assertRaises(ValueError) as ctx:
            l4.compare_l4_to_reference(
                [record],
                {"WRONG-KEY": {"measurement_id": record.measurement_id, "model_value_si": 0.0007}},
            )
        self.assertIn("does not match", str(ctx.exception).lower())
        with self.assertRaises(ValueError):
            l4.compare_l4_to_reference(
                [record],
                {record.measurement_id: l4.ModelReference(measurement_id="OTHER-ID", model_value_si=0.0007)},
            )
        # Matching inner id or omitted inner id still works.
        by_key = l4.compare_l4_to_reference(
            [record],
            {record.measurement_id: {"measurement_id": record.measurement_id, "model_value_si": 0.0007}},
        )
        self.assertEqual(len(by_key["rows"]), 1)
        by_default = l4.compare_l4_to_reference(
            [record],
            {record.measurement_id: {"model_value_si": 0.0007}},
        )
        self.assertEqual(by_default["rows"][0]["model_value_si"], 0.0007)

    def test_reference_text_host_paths_are_rejected_urls_allowed(self) -> None:
        record = self._record()
        bad_refs = [
            {"model_value_si": 0.0007, "source": r"C:\Users\alice\model.json"},
            {"model_value_si": 0.0007, "source": "/home/alice/model.json"},
            {"model_value_si": 0.0007, "note": r"copied to \\labnas\share\model.json"},
            {"model_value_si": 0.0007, "model_id": "file:///C:/labs/model.json"},
            {"model_value_si": 0.0007, "model_version": "bad\x01version"},
            {"model_value_si": 0.0007, "note": "see /mnt/data/model.json"},
        ]
        for ref in bad_refs:
            with self.subTest(ref=ref):
                with self.assertRaises(ValueError):
                    l4.compare_l4_to_reference([record], {record.measurement_id: ref})
        good = l4.compare_l4_to_reference(
            [record],
            {
                record.measurement_id: {
                    "model_value_si": 0.0007,
                    "model_id": "SYN-REF-MODEL",
                    "source": "https://example.org/public/model-v1",
                    "note": "public model card; no host path",
                }
            },
        )
        row = good["rows"][0]
        self.assertEqual(row["model_source"], "https://example.org/public/model-v1")
        self.assertEqual(row["model_note"], "public model card; no host path")

    def test_duplicate_measurement_id_in_record_sequence_rejected(self) -> None:
        first = self._record()
        duplicate = self._record()
        with self.assertRaises(ValueError) as ctx:
            l4.compare_l4_to_reference([first, duplicate], {first.measurement_id: 0.0007})
        self.assertIn("duplicate measurement_id", str(ctx.exception).lower())
        second = self._record(
            measurement_id="SYN-TEST-R-DC-002",
            sample_id="SYN-SAMPLE-R-DC-002",
        )
        report = l4.compare_l4_to_reference(
            [first, second],
            {first.measurement_id: 0.0007, second.measurement_id: 0.00069},
        )
        self.assertEqual(report["summary"]["rows_total"], 2)

    def test_convert_to_si_rejects_zero_for_positive_quantities(self) -> None:
        positive_cases = [
            ("r_dc", "ohm"),
            ("r_ac", "ohm"),
            ("leakage_inductance", "H"),
            ("magnetizing_inductance", "H"),
            ("thermal_resistance", "K/W"),
            ("r_ac_over_r_dc", "1"),
        ]
        for quantity, unit in positive_cases:
            with self.subTest(quantity=quantity):
                with self.assertRaises(ValueError):
                    l4.convert_to_si(quantity, 0.0, unit)
        with self.assertRaises(ValueError):
            l4.convert_to_si("r_dc", 5e-324, "uohm")  # underflows to 0.0
        self.assertEqual(l4.convert_to_si("temperature_rise", 0.0, "K"), 0.0)
        self.assertEqual(l4.convert_to_si("temperature_rise", 0.0, "degC"), 0.0)

    def test_added_report_units_mK_degF_degC_per_W(self) -> None:
        self.assertTrue(math.isclose(l4.convert_to_si("temperature_rise", 1500.0, "mK"), 1.5))
        self.assertTrue(math.isclose(l4.convert_to_si("temperature_rise", 1.8, "degF"), 1.0))
        self.assertTrue(math.isclose(l4.convert_to_si("thermal_resistance", 261.0, "degC/W"), 261.0))

        raw_k = make_record("temperature_rise")
        raw_k["value_si"] = 12.5
        raw_k["reported_value"] = 22.5
        raw_k["reported_unit"] = "degF"
        raw_k["unit_conversion"] = {
            "from_unit": "degF",
            "to_unit": "K",
            "factor": 5.0 / 9.0,
            "provenance": "temperature difference: 1 degF interval = 5/9 K",
        }
        ok_f = l4.validate_l4_record(raw_k)
        self.assertTrue(ok_f.ok, ok_f.errors)

        raw_thermal = copy.deepcopy(raw_k)
        raw_thermal.update(
            target_quantity="thermal_resistance",
            value_si=261.0,
            unit="K/W",
            reported_value=261.0,
            reported_unit="degC/W",
            unit_conversion={
                "from_unit": "degC/W",
                "to_unit": "K/W",
                "factor": 1.0,
                "provenance": "temperature difference per watt: degC/W = K/W",
            },
            uncertainty={
                "standard_k1_si": 10.0,
                "coverage_factor": 2.0,
                "expanded_si": 20.0,
                "method": "GUM Type A+B",
                "budget_id": "SYN-UB-THERM-001",
            },
        )
        raw_thermal["conditions"]["measurement_type"] = "thermal_resistance"
        ok_thermal = l4.validate_l4_record(raw_thermal)
        self.assertTrue(ok_thermal.ok, ok_thermal.errors)


if __name__ == "__main__":
    unittest.main()
