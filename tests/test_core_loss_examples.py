"""Read-only validation of the v015 core-loss example artifacts.

Checks ``artifacts/analytical/core_loss_examples_v015.json`` / ``.md`` against
the real v013 dataset and recomputes every computed example through
``planarmag.analytical.core_materials.steinmetz_loss_density`` and
``planarmag.analytical.core_loss.volumetric_loss_steinmetz``.  Rejected
examples must raise ``ValueError`` again with the recorded message.

The tests never write the main artifacts or the dataset; the generator script
is exercised only into a temporary directory.  If the artifact is missing the
tests fail; if its ``examples`` list is empty the content tests are skipped
with an explicit UNVERIFIED message -- examples are never fabricated here.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any

from planarmag.analytical.core_loss import volumetric_loss_steinmetz
from planarmag.analytical.core_materials import (
    ALLOWED_VERIFICATION_STATUSES,
    find_steinmetz_records,
    load_steinmetz_records,
    steinmetz_loss_density,
)

ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "datasets" / "core_loss" / "steinmetz_parameters_v013.jsonl"
DATASET_SHA256 = "42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553"
DATASET_SIZE_BYTES = 125341
ARTIFACT_JSON = ROOT / "artifacts" / "analytical" / "core_loss_examples_v015.json"
ARTIFACT_MD = ROOT / "artifacts" / "analytical" / "core_loss_examples_v015.md"
SCRIPT_PATH = ROOT / "scripts" / "run_core_loss_examples.py"
MAX_JSON_BYTES = 100 * 1024

COMPUTED_STATUSES = ("computed_in_domain", "computed_extrapolation")
ALL_STATUSES = COMPUTED_STATUSES + ("rejected",)
REQUIRED_EXAMPLE_KEYS = (
    "example_id",
    "category",
    "status",
    "material",
    "record_id",
    "f_hz",
    "b_pk_t",
    "temp_c",
    "pv_w_m3",
    "k_si",
    "alpha",
    "beta",
    "k_source",
    "extrapolation",
    "warnings",
    "source_url",
    "source_title",
    "verification_status",
)
TOP_LEVEL_KEYS = (
    "schema_version",
    "artifact",
    "generated_by",
    "disclaimer",
    "dataset",
    "units",
    "summary",
    "examples",
    "limitations",
)


def _reject_constant(token: str) -> None:
    raise ValueError(f"non-finite JSON constant {token!r} is not allowed")


def _load_strict_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _rel_err(observed: float, expected: float) -> float:
    return abs(observed - expected) / max(abs(observed), abs(expected))


def _iter_numbers(value: Any):
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_numbers(item)


def _load_script_module() -> ModuleType:
    if not SCRIPT_PATH.is_file():
        raise AssertionError(f"example generator script missing: {SCRIPT_PATH}")
    spec = importlib.util.spec_from_file_location(
        "planarmag_run_core_loss_examples_tested", SCRIPT_PATH
    )
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise AssertionError(f"cannot load generator module from {SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestCoreLossExamplesArtifact(unittest.TestCase):
    payload: dict[str, Any]
    examples: list[dict[str, Any]]
    records: list[dict[str, Any]]
    by_id: dict[str, dict[str, Any]]
    script: ModuleType

    @classmethod
    def setUpClass(cls) -> None:
        if not DATASET_PATH.is_file():
            raise AssertionError(f"v013 Steinmetz dataset missing: {DATASET_PATH}")
        dataset_bytes = DATASET_PATH.read_bytes()
        if len(dataset_bytes) != DATASET_SIZE_BYTES or (
            hashlib.sha256(dataset_bytes).hexdigest() != DATASET_SHA256
        ):
            raise AssertionError(
                "v013 dataset size/SHA-256 differs from the documented values; the example "
                "artifact must be reviewed/regenerated explicitly, not patched by tests"
            )
        if not SCRIPT_PATH.is_file():
            raise AssertionError(f"example generator script missing: {SCRIPT_PATH}")
        if not ARTIFACT_JSON.is_file():
            raise AssertionError(
                f"example artifact missing: {ARTIFACT_JSON}; run "
                "scripts/run_core_loss_examples.py first (tests never fabricate examples)"
            )
        try:
            payload = _load_strict_json(ARTIFACT_JSON)
        except ValueError as exc:
            raise AssertionError(f"artifact is not strict JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise AssertionError("artifact must be a JSON object")
        examples = payload.get("examples")
        if not isinstance(examples, list):
            raise AssertionError("artifact must contain an 'examples' list")
        if not examples:
            raise unittest.SkipTest(
                "core_loss_examples_v015.json has 0 examples; no calculation examples were "
                "recorded. Status remains UNVERIFIED and examples must not be fabricated."
            )
        cls.payload = payload
        cls.examples = examples
        cls.records = load_steinmetz_records()
        cls.by_id = {record["record_id"]: record for record in cls.records}
        cls.script = _load_script_module()

    def test_top_level_structure_compact_size_and_strict_numbers(self) -> None:
        self.assertLess(ARTIFACT_JSON.stat().st_size, MAX_JSON_BYTES)
        for key in TOP_LEVEL_KEYS:
            self.assertIn(key, self.payload)
        self.assertEqual(self.payload["schema_version"], "1.0")
        self.assertEqual(self.payload["artifact"], "artifacts/analytical/core_loss_examples_v015.json")
        self.assertEqual(self.payload["generated_by"], "scripts/run_core_loss_examples.py")
        self.assertIsInstance(self.payload["disclaimer"], str)
        self.assertTrue(self.payload["disclaimer"].strip())
        self.assertIn("NOT_RELEASED", self.payload["disclaimer"])
        for number in _iter_numbers(self.payload):
            self.assertTrue(math.isfinite(number), f"non-finite number in artifact: {number!r}")

        dataset = self.payload["dataset"]
        self.assertEqual(dataset["path"], "datasets/core_loss/steinmetz_parameters_v013.jsonl")
        self.assertEqual(dataset["sha256"], DATASET_SHA256)
        self.assertEqual(dataset["size_bytes"], DATASET_SIZE_BYTES)
        self.assertEqual(dataset["record_count"], 41)
        self.assertEqual(dataset["record_count"], len(self.records))
        self.assertEqual(
            dataset["materials"],
            sorted({record["material"] for record in self.records}),
        )
        self.assertEqual(
            dataset["verification_status_counts"],
            dict(sorted(Counter(r["verification_status"] for r in self.records).items())),
        )

        units = self.payload["units"]
        for key in ("f_hz", "b_pk_t", "temp_c", "pv_w_m3", "k_si", "formula"):
            self.assertIn(key, units)
            self.assertIsInstance(units[key], str)
            self.assertTrue(units[key].strip())

        limitations = self.payload["limitations"]
        self.assertIsInstance(limitations, list)
        self.assertGreaterEqual(len(limitations), 3)
        for item in limitations:
            self.assertIsInstance(item, str)
            self.assertTrue(item.strip())
        self.assertTrue(any("NOT_RELEASED" in item for item in limitations))

        self.assertGreaterEqual(len(self.examples), 4)
        example_ids = [example.get("example_id") for example in self.examples]
        self.assertEqual(len(example_ids), len(set(example_ids)), "example_id must be unique")
        counts = Counter(example["status"] for example in self.examples)
        summary = self.payload["summary"]
        self.assertEqual(summary["total"], len(self.examples))
        self.assertEqual(summary["computed"], counts["computed_in_domain"] + counts["computed_extrapolation"])
        self.assertEqual(summary["computed_in_domain"], counts["computed_in_domain"])
        self.assertEqual(summary["computed_extrapolation"], counts["computed_extrapolation"])
        self.assertEqual(summary["rejected"], counts["rejected"])
        self.assertTrue(summary["all_outcomes_match_expectations"])

    def test_example_fields_provenance_warnings_and_null_handling(self) -> None:
        for index, example in enumerate(self.examples):
            with self.subTest(index=index, example=example.get("example_id")):
                self.assertIsInstance(example, dict)
                for key in REQUIRED_EXAMPLE_KEYS:
                    self.assertIn(key, example, f"missing required example key {key!r}")

                self.assertIsInstance(example["example_id"], str)
                self.assertTrue(example["example_id"].strip())
                self.assertIsInstance(example["category"], str)
                self.assertTrue(example["category"].strip())
                self.assertIn(example["status"], ALL_STATUSES)
                self.assertIn(example["expected_status"], ALL_STATUSES)
                self.assertEqual(
                    example["outcome_matches_expectation"],
                    example["status"] == example["expected_status"],
                )
                self.assertTrue(example["outcome_matches_expectation"])

                self.assertIsInstance(example["material"], str)
                self.assertTrue(example["material"].strip())
                self.assertTrue(_is_number(example["f_hz"]) and math.isfinite(example["f_hz"]))
                self.assertGreater(example["f_hz"], 0.0)
                self.assertTrue(_is_number(example["b_pk_t"]) and math.isfinite(example["b_pk_t"]))
                self.assertGreaterEqual(example["b_pk_t"], 0.0)
                self.assertTrue(_is_number(example["temp_c"]) and math.isfinite(example["temp_c"]))
                self.assertIsInstance(example["extrapolation"], bool)
                self.assertIsInstance(example["allow_extrapolation"], bool)

                self.assertIsInstance(example["warnings"], list)
                self.assertTrue(example["warnings"], "every example must carry at least one warning")
                for warning in example["warnings"]:
                    self.assertIsInstance(warning, str)
                    self.assertTrue(warning.strip())

                self.assertIsInstance(example["source_url"], str)
                self.assertTrue(example["source_url"].startswith("https://"))
                self.assertIsInstance(example["source_title"], str)
                self.assertTrue(example["source_title"].strip())
                self.assertIn(example["verification_status"], ALLOWED_VERIFICATION_STATUSES)
                self.assertIn("retrieved_at", example)
                self.assertTrue(str(example["retrieved_at"]).strip())

                if example["status"] in COMPUTED_STATUSES:
                    self.assertIn(example["record_id"], self.by_id)
                    record = self.by_id[example["record_id"]]
                    self.assertEqual(record["material"], example["material"])
                    self.assertEqual(example["source_url"], record["source_url"])
                    self.assertEqual(example["source_title"], record["source_title"])
                    self.assertEqual(example["verification_status"], record["verification_status"])
                    self.assertEqual(example["retrieved_at"], record["retrieved_at"])
                    self.assertIsInstance(example["source_page_or_table"], str)
                    self.assertTrue(example["source_page_or_table"].strip())
                    self.assertIsNone(example["error_type"])
                    self.assertIsNone(example["error_message"])
                    self.assertIsNone(example["candidate_record_ids"])
                    for field in ("pv_w_m3", "k_si", "alpha", "beta"):
                        self.assertTrue(
                            _is_number(example[field]) and math.isfinite(example[field]),
                            f"{field} must be a finite number for a computed example",
                        )
                        self.assertGreater(example[field], 0.0, field)
                    self.assertIsInstance(example["k_source"], str)
                    self.assertTrue(example["k_source"].strip())
                    self.assertIsInstance(example["extrapolation_reasons"], list)
                    if example["status"] == "computed_extrapolation":
                        self.assertTrue(example["extrapolation"])
                        self.assertTrue(example["allow_extrapolation"])
                        self.assertTrue(example["extrapolation_reasons"])
                        self.assertTrue(
                            any(warning.startswith("extrapolation:") for warning in example["warnings"]),
                            "explicit extrapolation must be recorded in warnings",
                        )
                    else:
                        self.assertFalse(example["extrapolation"])
                        self.assertEqual(example["extrapolation_reasons"], [])
                        self.assertFalse(
                            any(warning.startswith("extrapolation:") for warning in example["warnings"])
                        )
                else:
                    self.assertEqual(example["status"], "rejected")
                    self.assertIsNone(example["record_id"])
                    for field in ("pv_w_m3", "k_si", "alpha", "beta", "k_source"):
                        self.assertIsNone(example[field], f"{field} must be null for a rejected example")
                    self.assertFalse(example["extrapolation"])
                    self.assertFalse(example["allow_extrapolation"])
                    self.assertEqual(example["extrapolation_reasons"], [])
                    self.assertEqual(example["error_type"], "ValueError")
                    self.assertIsInstance(example["error_message"], str)
                    self.assertTrue(example["error_message"].strip())
                    self.assertTrue(
                        any(example["error_message"] in warning for warning in example["warnings"]),
                        "rejected warning must include the captured ValueError message",
                    )
                    self.assertIsNone(example["record_temp_c"])
                    self.assertIsNone(example["domain_assessment"])
                    self.assertIsInstance(example["source_note"], str)
                    self.assertTrue(example["source_note"].strip())
                    candidates = example["candidate_record_ids"]
                    self.assertIsInstance(candidates, list)
                    self.assertTrue(candidates)
                    for candidate_id in candidates:
                        self.assertIn(candidate_id, self.by_id)
                        candidate = self.by_id[candidate_id]
                        self.assertEqual(candidate["material"], example["material"])
                        self.assertEqual(candidate["source_url"], example["source_url"])
                        self.assertEqual(candidate["source_title"], example["source_title"])
                        self.assertEqual(
                            candidate["verification_status"], example["verification_status"]
                        )

    def test_required_example_coverage(self) -> None:
        examples = self.examples

        # (a) TDK PC95 at a valid tabulated temperature point.
        pc95_in_domain = [
            example
            for example in examples
            if example["material"] == "PC95"
            and example["status"] == "computed_in_domain"
            and not example["extrapolation"]
        ]
        self.assertTrue(pc95_in_domain, "need a PC95 in-domain example")
        for example in pc95_in_domain:
            record = self.by_id[example["record_id"]]
            self.assertEqual(example["verification_status"], "PRIMARY_DATASHEET_READ")
            self.assertEqual(example["k_source"], "vendor_reported_k_converted_to_SI")
            self.assertGreaterEqual(example["f_hz"], 100e3)
            self.assertLessEqual(example["f_hz"], 300e3)
            self.assertGreaterEqual(example["b_pk_t"], 0.05)
            self.assertLessEqual(example["b_pk_t"], 0.2)
            self.assertEqual(example["temp_c"], record["temp_c"])
            self.assertTrue(
                any("PC95" in warning and "reference-fit" in warning for warning in example["warnings"]),
                example["warnings"],
            )

        # (b) Ferroxcube temperature-polynomial materials with missing-range warnings.
        polynomial = [
            example for example in examples if example["k_source"] == "vendor_temperature_polynomial"
        ]
        self.assertTrue(polynomial, "need at least one Ferroxcube temperature-polynomial example")
        self.assertTrue(any(example["material"] == "3C95" for example in polynomial))
        self.assertTrue(any(example["material"] == "3F4" for example in polynomial))
        for example in polynomial:
            self.assertIn(example["status"], COMPUTED_STATUSES)
            self.assertIn(example["verification_status"], {"PRIMARY_MANUFACTURER_FILE_READ"})
            self.assertIn("ferroxcube", example["source_url"].lower())
            record = self.by_id[example["record_id"]]
            self.assertIn("temperature_factor", record)
            self.assertNotEqual(example["temp_c"], record["temp_c"])
            self.assertTrue(
                any(
                    "temperature_factor polynomial" in warning
                    and "no temperature validity range" in warning
                    for warning in example["warnings"]
                ),
                example["warnings"],
            )
            self.assertTrue(
                any("toroid" in warning and "T25/15/10" in warning for warning in example["warnings"]),
                example["warnings"],
            )
        c95 = [example for example in polynomial if example["material"] == "3C95"]
        self.assertTrue(c95, "need a 3C95 polynomial example")
        for example in c95:
            self.assertEqual(example["status"], "computed_extrapolation")
            self.assertTrue(example["extrapolation"])
            self.assertEqual(len(example["extrapolation_reasons"]), 1)
            self.assertIn("b_max_t is not declared", example["extrapolation_reasons"][0])
            self.assertTrue(
                any(warning.startswith("extrapolation:") and "b_max_t" in warning for warning in example["warnings"])
            )
        f4 = [example for example in polynomial if example["material"] == "3F4"]
        self.assertTrue(f4, "need a 3F4 polynomial example")
        for example in f4:
            self.assertEqual(example["status"], "computed_in_domain")
            self.assertFalse(example["extrapolation"])
            self.assertEqual(example["record_b_range_t"], {"min": 0.0, "max": 0.05})

        # (c) TDK N87 reference point only, k derived by the tool formula.
        n87 = [example for example in examples if example["material"] == "N87"]
        self.assertTrue(n87, "need an N87 reference-point example")
        for example in n87:
            self.assertEqual(example["status"], "computed_in_domain")
            self.assertFalse(example["extrapolation"])
            self.assertEqual(example["k_source"], "derived_from_vendor_tool_output")
            self.assertEqual(example["verification_status"], "PRIMARY_MANUFACTURER_TOOL_READ")
            record = self.by_id[example["record_id"]]
            self.assertEqual(example["f_hz"], record["reference_f_hz"])
            self.assertEqual(example["b_pk_t"], record["reference_b_t"])
            self.assertEqual(example["temp_c"], record["temp_c"])
            self.assertLessEqual(
                _rel_err(example["pv_w_m3"], record["reference_pv_kw_per_m3"] * 1000.0), 1e-9
            )
            self.assertTrue(
                any(
                    "not printed by the vendor" in warning
                    and "derived" in warning
                    and "reference point" in warning
                    for warning in example["warnings"]
                ),
                example["warnings"],
            )

        # (d) Out-of-bounds / rejection examples: both caught ValueError and explicit extrapolation.
        rejected = [example for example in examples if example["status"] == "rejected"]
        extrapolated = [
            example
            for example in examples
            if example["status"] == "computed_extrapolation" and example["extrapolation"]
        ]
        self.assertTrue(rejected, "need at least one rejected (ValueError) example")
        self.assertTrue(extrapolated, "need at least one explicit extrapolation example")
        self.assertTrue(
            any(
                example["material"] == "PC95" and example["error_type"] == "ValueError"
                for example in rejected
            )
        )
        self.assertTrue(
            any(
                example["material"] == "PC95"
                and any(warning.startswith("extrapolation:") for warning in example["warnings"])
                for example in extrapolated
            )
        )

    def test_recompute_matches_core_materials_and_core_loss(self) -> None:
        for example in self.examples:
            with self.subTest(example=example["example_id"]):
                if example["status"] in COMPUTED_STATUSES:
                    fresh = steinmetz_loss_density(
                        example["material"],
                        example["f_hz"],
                        example["b_pk_t"],
                        example["temp_c"],
                        allow_extrapolation=example["extrapolation"],
                    )
                    self.assertEqual(fresh["record_id"], example["record_id"])
                    self.assertEqual(fresh["material"], example["material"])
                    self.assertEqual(fresh["alpha"], example["alpha"])
                    self.assertEqual(fresh["beta"], example["beta"])
                    self.assertEqual(fresh["k_source"], example["k_source"])
                    self.assertEqual(fresh["extrapolation"], example["extrapolation"])
                    self.assertEqual(fresh["k_si"], example["k_si"])
                    self.assertEqual(fresh["pv_w_m3"], example["pv_w_m3"])
                    self.assertLessEqual(_rel_err(example["k_si"], fresh["k_si"]), 1e-12)
                    self.assertLessEqual(_rel_err(example["pv_w_m3"], fresh["pv_w_m3"]), 1e-12)
                    self.assertEqual(
                        example["pv_w_m3"],
                        volumetric_loss_steinmetz(
                            example["f_hz"],
                            example["b_pk_t"],
                            example["k_si"],
                            example["alpha"],
                            example["beta"],
                        ),
                    )
                    self.assertEqual(example["warnings"], fresh["warnings"])
                    self.assertEqual(example["extrapolation_reasons"], fresh["extrapolation_reasons"])
                    self.assertEqual(example["source_url"], fresh["source_url"])
                    self.assertEqual(example["source_title"], fresh["provenance"]["source_title"])
                    self.assertEqual(example["verification_status"], fresh["verification_status"])
                    self.assertEqual(example["record_temp_c"], fresh["conditions"]["record_temp_c"])
                    self.assertEqual(
                        example["domain_assessment"], fresh["conditions"]["domain_assessment"]
                    )
                else:
                    self.assertFalse(example["allow_extrapolation"])
                    with self.assertRaises(ValueError) as ctx:
                        steinmetz_loss_density(
                            example["material"],
                            example["f_hz"],
                            example["b_pk_t"],
                            example["temp_c"],
                            allow_extrapolation=example["allow_extrapolation"],
                        )
                    self.assertEqual(str(ctx.exception), example["error_message"])
                    query = find_steinmetz_records(
                        material=example["material"],
                        temperature_c=example["temp_c"],
                        frequency_hz=example["f_hz"],
                        b_pk_t=example["b_pk_t"],
                    )
                    self.assertEqual(query["matches"], [])
                    self.assertEqual(len(query["diagnostics"]["exclusions"]), 41)

    def test_markdown_artifact_matches_json_and_limitations(self) -> None:
        self.assertTrue(ARTIFACT_MD.is_file(), f"markdown artifact missing: {ARTIFACT_MD}")
        text = ARTIFACT_MD.read_text(encoding="utf-8")
        self.assertTrue(text.strip())
        self.assertLess(len(text.encode("utf-8")), MAX_JSON_BYTES)
        self.assertIn("NOT_RELEASED", text)
        for heading in ("## Examples", "## Sources", "## Warnings", "## Limitations"):
            self.assertIn(heading, text)
        for column in (
            "example_id",
            "material",
            "record_id",
            "f_hz",
            "b_pk_t",
            "temp_c",
            "pv_w_m3",
            "k_si",
            "alpha",
            "beta",
            "k_source",
            "extrapolation",
            "status",
        ):
            self.assertIn(column, text)
        for example in self.examples:
            self.assertIn(example["example_id"], text)
            self.assertIn(example["source_url"], text)
            self.assertIn(example["verification_status"], text)
            if example["record_id"] is not None:
                self.assertIn(example["record_id"], text)
        for phrase in (
            "extrapolation:",
            "not printed by the vendor",
            "no temperature validity range",
            "TDK PC95 constants are manufacturer reference-fit values",
        ):
            self.assertIn(phrase, text)
        for limitation in self.payload["limitations"]:
            self.assertIn(limitation, text)
        self.assertNotIn("C:\\Users\\", text)
        self.assertNotIn("C:/Users/", text)

    def test_generator_reproduces_artifact_in_tmp_without_touching_main_files(self) -> None:
        before_json = ARTIFACT_JSON.read_bytes()
        before_md = ARTIFACT_MD.read_bytes()
        before_dataset = DATASET_PATH.read_bytes()
        with tempfile.TemporaryDirectory(prefix="planarmag_core_loss_examples_") as tmp:
            tmpdir = Path(tmp)
            json_out = tmpdir / "core_loss_examples_v015.json"
            md_out = tmpdir / "core_loss_examples_v015.md"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--json-out",
                    str(json_out),
                    "--md-out",
                    str(md_out),
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
            self.assertEqual(
                proc.returncode,
                0,
                msg=f"generator failed\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
            )
            self.assertTrue(json_out.is_file())
            self.assertTrue(md_out.is_file())
            self.assertLess(json_out.stat().st_size, MAX_JSON_BYTES)
            fresh_payload = _load_strict_json(json_out)
            self.assertEqual(fresh_payload, self.payload)
            self.assertEqual(
                md_out.read_text(encoding="utf-8"), ARTIFACT_MD.read_text(encoding="utf-8")
            )
        self.assertEqual(ARTIFACT_JSON.read_bytes(), before_json)
        self.assertEqual(ARTIFACT_MD.read_bytes(), before_md)
        self.assertEqual(DATASET_PATH.read_bytes(), before_dataset)

    def test_generator_refuses_missing_empty_or_tampered_dataset(self) -> None:
        with tempfile.TemporaryDirectory(prefix="planarmag_core_loss_examples_bad_") as tmp:
            tmpdir = Path(tmp)
            missing = tmpdir / "missing.jsonl"
            with self.assertRaises(FileNotFoundError):
                self.script.build_payload(missing)

            empty = tmpdir / "empty.jsonl"
            empty.write_text("", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                self.script.build_payload(empty)
            self.assertIn("integrity check failed", str(ctx.exception))

            tampered = tmpdir / "tampered.jsonl"
            raw = DATASET_PATH.read_bytes()
            tampered.write_bytes(raw.replace(b"PC95", b"PC96", 1))
            with self.assertRaises(ValueError) as ctx:
                self.script.build_payload(tampered)
            self.assertIn("integrity check failed", str(ctx.exception))

            # The CLI must exit non-zero and leave no output files behind.
            json_out = tmpdir / "out.json"
            md_out = tmpdir / "out.md"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--dataset",
                    str(empty),
                    "--json-out",
                    str(json_out),
                    "--md-out",
                    str(md_out),
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("ERROR:", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)
            self.assertFalse(json_out.exists())
            self.assertFalse(md_out.exists())


if __name__ == "__main__":
    unittest.main()
