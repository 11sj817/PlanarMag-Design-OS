"""Read-only, offline checks for the V0.1.5 external planar3d numeric references.

Covers ``datasets/external/planar3d_benchmarks_v015.json``, the files under
``datasets/external/planar3d/`` (wrapped upstream JSON, verbatim docs/tables,
license texts, README) and the companion research document
``docs/research/github_planar3d_data_v015.md``.

No network access and no writes to the project tree: every assertion reads local
files, recomputes SHA-256 / canonical payload hashes and re-parses the stored
upstream tables.  If the manifest honestly carries no records for a dataset, the
value-specific tests skip with an explicit UNVERIFIED message; they never
fabricate records or expected numbers to make themselves pass.

Passing these tests proves only schema / hygiene / hash / provenance /
transcription consistency of the external references - not that any PM-DOS model
reproduces them and not that any hardware is released.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "datasets" / "external"
DATA_DIR = EXT / "planar3d"
MANIFEST_PATH = EXT / "planar3d_benchmarks_v015.json"
DOC_PATH = ROOT / "docs" / "research" / "github_planar3d_data_v015.md"
VALIDATOR_PATH = ROOT / "scripts" / "validate_datasets.py"

_spec = importlib.util.spec_from_file_location("validate_datasets_for_planar3d", VALIDATOR_PATH)
assert _spec is not None and _spec.loader is not None
validator = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = validator
_spec.loader.exec_module(validator)

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
ALLOWED_LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause"}
MAX_SINGLE_DATA_BYTES = 200 * 1024
MAX_LOCAL_TOTAL_BYTES = 1024 * 1024
VSTATUS = "UNVERIFIED_EXTERNAL_REFERENCE"

REPO_PINS = {
    "johnatmorlock/kicad-pcb-magnetics": (
        "208a79489a2ba72296f2033d8a19f99e55ad7ccf", "MIT"),
    "woutershans/FBW-open": (
        "252c7c85dabcaf6904393ac2c2ddeb6680109f31", "MIT"),
    "jonahsaunders/litzgen": (
        "12712b55060f1d835db7b7953a0fc86cc16aa7dc", "MIT"),
    "ansys/ansys-pyetk": (
        "d513c9630a547163a020e1fd29aa022741de2873", "Apache-2.0"),
}
EXPECTED_CASE_COUNTS = {
    "kicad_pcb_magnetics_jlcpcb_8l_fasthenry": 16,
    "kicad_pcb_magnetics_p66_p70_mhz_validation": 35,
    "kicad_pcb_magnetics_published_benchmarks": 6,
    "fbw_open_ansys_fr_vs_freq_fbw": 24,
    "fbw_open_ansys_fr_vs_freq_int": 24,
    "litzgen_paper_coil_validation": 5,
    "ansys_pyetk_planar_configs": 4,
}
WRAPPER_LICENSE_FILES = {
    "johnatmorlock/kicad-pcb-magnetics": "planar3d/licenses/kicad-pcb-magnetics-LICENSE.md",
    "jonahsaunders/litzgen": "planar3d/licenses/litzgen-LICENSE.md",
    "ansys/ansys-pyetk": "planar3d/licenses/ansys-pyetk-LICENSE.md",
}
EXPECTED_WRAPPERS = {
    "planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_cases.json":
        "johnatmorlock/kicad-pcb-magnetics",
    "planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_results.json":
        "johnatmorlock/kicad-pcb-magnetics",
    "planar3d/sources/kicad-pcb-magnetics/p66_p70_mhz_validation_results.json":
        "johnatmorlock/kicad-pcb-magnetics",
    "planar3d/sources/litzgen/paper_coil.json": "jonahsaunders/litzgen",
    "planar3d/sources/ansys-pyetk/EP_planar_rectangular.json": "ansys/ansys-pyetk",
    "planar3d/sources/ansys-pyetk/EI_planar_rectangular.json": "ansys/ansys-pyetk",
    "planar3d/sources/ansys-pyetk/RM_planar_rectangular.json": "ansys/ansys-pyetk",
}


def _reject_constant(token: str) -> None:
    raise ValueError(f"non-finite JSON constant: {token}")


def _strict_loads(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_constant)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def _is_finite_tree(value: Any) -> bool:
    if isinstance(value, dict):
        return all(isinstance(k, str) and _is_finite_tree(v) for k, v in value.items())
    if isinstance(value, list):
        return all(_is_finite_tree(v) for v in value)
    if isinstance(value, float):
        return math.isfinite(value)
    return value is None or isinstance(value, (str, int, bool))


class _Planar3dBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not MANIFEST_PATH.is_file():
            raise AssertionError(f"manifest missing: {MANIFEST_PATH}")
        cls.raw_text = MANIFEST_PATH.read_text(encoding="utf-8")
        cls.manifest = _strict_loads(cls.raw_text)
        cls.cases = cls.manifest["cases"]
        cls.by_dataset: dict[str, list[dict[str, Any]]] = {}
        for case in cls.cases:
            cls.by_dataset.setdefault(case["dataset_id"], []).append(case)
        cls.local_files = {row["path"]: row for row in cls.manifest["local_files"]}
        cls.upstream_by_local = {row["local_path"]: row for row in cls.manifest["upstream_files"]}

    def _require_cases(self, dataset_id: str) -> list[dict[str, Any]]:
        rows = self.by_dataset.get(dataset_id, [])
        if not rows:
            self.skipTest(f"{dataset_id}: manifest carries no records (UNVERIFIED, nothing fabricated)")
        return rows

    def _case(self, case_id: str) -> dict[str, Any]:
        for case in self.cases:
            if case["case_id"] == case_id:
                return case
        raise AssertionError(f"case missing: {case_id}")

    def _wrapper_payload(self, ext_rel: str) -> dict[str, Any]:
        path = EXT / ext_rel
        wrapper = _strict_loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(wrapper.get("records", [])), 1, ext_rel)
        return wrapper


class TestPlanar3dManifestStructure(_Planar3dBase):
    def test_manifest_header_and_provenance(self):
        m = self.manifest
        self.assertEqual(m["schema_version"], "planar3d-benchmarks-v015")
        self.assertEqual(m["manifest_id"], "planar3d_benchmarks_v015")
        self.assertEqual(m["generator"], "scripts/harvest_planar3d_data_v015.py")
        self.assertEqual(m["doc_ref"], "docs/research/github_planar3d_data_v015.md")
        self.assertRegex(m["generated_at"], ISO_UTC)
        self.assertEqual(m["generated_at"], m["retrieved_at"])
        self.assertEqual(m["status"], "UNVERIFIED")
        self.assertEqual(m["data_dir"], "planar3d")
        self.assertIn("GPL", m["policy"])
        self.assertIn("MIT", m["policy"])
        self.assertIn("Apache-2.0", m["policy"])
        self.assertTrue(m["usage"].strip())
        self.assertTrue(m["license"].strip())

    def test_strict_json_and_finite_numbers(self):
        self.assertTrue(_is_finite_tree(self.manifest))
        self.assertNotIn("NaN", self.raw_text)
        self.assertNotIn("Infinity", self.raw_text)

    def test_manifest_is_single_records_wrapper_for_validator(self):
        # The only record-array key the validator will find at top level must be ``cases``.
        for key in ("records", "items", "entries", "rows", "results", "literature", "papers",
                    "documents", "samples", "data"):
            self.assertNotIn(key, self.manifest, f"unexpected validator container key {key!r}")

    def test_datasets_metadata_and_case_counts_consistent(self):
        metas = self.manifest["datasets"]
        self.assertGreaterEqual(len(metas), 1)
        seen = set()
        for meta in metas:
            did = meta["dataset_id"]
            self.assertNotIn(did, seen)
            seen.add(did)
            self.assertIn(meta["source_repo"], REPO_PINS, did)
            commit, lic = REPO_PINS[meta["source_repo"]]
            self.assertEqual(meta["commit"], commit, did)
            self.assertEqual(meta["license"], lic, did)
            self.assertEqual(meta["case_count"], len(self.by_dataset.get(did, [])), did)
            self.assertTrue(meta["evidence_type"], did)
            self.assertTrue(meta["validates"], did)
            self.assertTrue(meta["caveats"], did)
            for rel in meta["local_files"]:
                self.assertIn(rel, self.local_files, f"{did}: {rel} not in local_files")
        self.assertEqual(seen, set(EXPECTED_CASE_COUNTS), "dataset_ids differ from the frozen v015 collection")
        for did, n in EXPECTED_CASE_COUNTS.items():
            self.assertEqual(len(self.by_dataset.get(did, [])), n, did)

    def test_repository_survey_has_at_least_ten_checked_repos(self):
        repos = self.manifest["repositories_checked"]
        self.assertGreaterEqual(len(repos), 10)
        names = [r["repo"] for r in repos]
        self.assertEqual(len(names), len(set(names)))
        for r in repos:
            self.assertRegex(r["head_commit"], HEX40, r["repo"])
            self.assertTrue(r["license"], r["repo"])
            self.assertTrue(r["reuse_decision"], r["repo"])
            self.assertTrue(r["notes"], r["repo"])
        by_name = {r["repo"]: r for r in repos}
        for repo in (
            "johnatmorlock/kicad-pcb-magnetics",
            "woutershans/FBW-open",
            "jonahsaunders/litzgen",
            "ansys/ansys-pyetk",
            "impedora/validation",
            "Sunidhi-Satika/Planar_Transformer",
            "upb-lea/FEM_Magnetics_Toolbox",
            "OpenMagnetics/MKF",
        ):
            self.assertIn(repo, by_name)
        self.assertEqual(by_name["impedora/validation"]["reuse_decision"], "EXCLUDED_LICENSE")
        self.assertIn("CC-BY-4.0", by_name["impedora/validation"]["license"])
        self.assertEqual(by_name["Sunidhi-Satika/Planar_Transformer"]["reuse_decision"], "EXCLUDED_LICENSE")
        self.assertEqual(by_name["Sunidhi-Satika/Planar_Transformer"]["license"], "None (unlicensed)")
        self.assertEqual(by_name["upb-lea/FEM_Magnetics_Toolbox"]["reuse_decision"], "EXCLUDED_LICENSE")
        self.assertEqual(by_name["OpenMagnetics/MKF"]["reuse_decision"], "ALREADY_COLLECTED_V013")


class TestPlanar3dFilesAndHashes(_Planar3dBase):
    def test_directory_contains_exactly_manifest_entries(self):
        on_disk = {
            p.relative_to(EXT).as_posix()
            for p in DATA_DIR.rglob("*")
            if p.is_file()
        }
        self.assertEqual(on_disk, set(self.local_files), "files under planar3d/ differ from manifest local_files")

    def test_local_file_sizes_and_sha256_match(self):
        total = 0
        for rel, row in self.local_files.items():
            path = EXT / rel
            self.assertTrue(path.is_file(), rel)
            data = path.read_bytes()
            self.assertEqual(len(data), row["bytes"], rel)
            self.assertEqual(_sha256_bytes(data), row["sha256"], rel)
            self.assertGreater(row["bytes"], 0, rel)
            self.assertLess(row["bytes"], MAX_SINGLE_DATA_BYTES, f"{rel} must stay under 200 KB")
            total += len(data)
        self.assertEqual(total, self.manifest["local_total_bytes"])
        self.assertEqual(len(self.local_files), self.manifest["local_file_count"])
        self.assertLess(total, MAX_LOCAL_TOTAL_BYTES)
        self.assertLess(total + MANIFEST_PATH.stat().st_size, MAX_LOCAL_TOTAL_BYTES)

    def test_expected_files_present(self):
        self.assertEqual(set(self.upstream_by_local), set(EXPECTED_WRAPPERS) | {
            "planar3d/licenses/kicad-pcb-magnetics-LICENSE.md",
            "planar3d/licenses/FBW-open-LICENSE.md",
            "planar3d/licenses/litzgen-LICENSE.md",
            "planar3d/licenses/ansys-pyetk-LICENSE.md",
            "planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_README.md",
            "planar3d/sources/kicad-pcb-magnetics/p66_p70_mhz_validation_README.md",
            "planar3d/sources/FBW-open/data_README.md",
            "planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab",
            "planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab",
            "planar3d/sources/litzgen/DESIGN.md",
        })
        self.assertIn("planar3d/README.md", self.local_files)

    def test_upstream_entries_are_pinned_and_licensed(self):
        self.assertEqual(len(self.manifest["upstream_files"]), 17)
        for row in self.manifest["upstream_files"]:
            self.assertIn(row["license"], ALLOWED_LICENSES, row["local_path"])
            self.assertRegex(row["commit"], HEX40)
            self.assertEqual(row["commit"], REPO_PINS[row["source_repo"]][0])
            self.assertIn(row["commit"], row["source_url"])
            self.assertIn(row["commit"], row["upstream_url"])
            self.assertTrue(row["source_url"].startswith("https://raw.githubusercontent.com/"))
            self.assertTrue(row["upstream_url"].startswith("https://github.com/"))
            self.assertRegex(row["upstream_sha256"], HEX64)
            self.assertRegex(row["sha256"], HEX64)
            self.assertRegex(row["retrieved_at"], ISO_UTC)
            self.assertIn(row["local_path"], self.local_files)
            self.assertEqual(self.local_files[row["local_path"]]["sha256"], row["sha256"])
            self.assertEqual(self.local_files[row["local_path"]]["bytes"], row["bytes"])

    def test_verbatim_files_have_identical_local_and_upstream_hashes(self):
        verbatim = [r for r in self.manifest["upstream_files"] if r["packaging"] == "verbatim"]
        self.assertEqual(len(verbatim), 10)
        for row in verbatim:
            self.assertEqual(row["sha256"], row["upstream_sha256"], row["local_path"])
            self.assertEqual(row["bytes"], row["upstream_bytes"], row["local_path"])
        wrappers = [r for r in self.manifest["upstream_files"] if r["packaging"] != "verbatim"]
        self.assertEqual(len(wrappers), 7)
        for row in wrappers:
            self.assertEqual(row["packaging"], "pmdos-external-provenance-wrapper-v015", row["local_path"])

    def test_referenced_only_files_are_not_stored_and_not_copied_sources(self):
        refs = self.manifest["upstream_referenced_only"]
        self.assertEqual(len(refs), 4)
        for row in refs:
            self.assertIs(row["stored_locally"], False)
            self.assertIn(row["license"], ALLOWED_LICENSES)
            self.assertRegex(row["upstream_sha256"], HEX64)
            self.assertIn(row["commit"], row["source_url"])
            local_guess = DATA_DIR / "sources" / row["source_path"]
            self.assertFalse(local_guess.exists(), f"referenced-only file unexpectedly stored: {row['source_path']}")
        # no .py files are stored under planar3d/
        self.assertFalse(any(p.suffix == ".py" for p in DATA_DIR.rglob("*")))

    def test_license_texts_match_declared_license(self):
        expectations = {
            "planar3d/licenses/kicad-pcb-magnetics-LICENSE.md": ("MIT License", "Copyright (c) 2026 JohnAtMorlock"),
            "planar3d/licenses/FBW-open-LICENSE.md": ("MIT License", "Copyright (c) 2026 Hans Wouters"),
            "planar3d/licenses/litzgen-LICENSE.md": ("MIT License", "Copyright (c) 2026 Jonah Saunders"),
            "planar3d/licenses/ansys-pyetk-LICENSE.md": ("Apache License", "Version 2.0"),
        }
        for rel, needles in expectations.items():
            text = (EXT / rel).read_text(encoding="utf-8")
            for needle in needles:
                self.assertIn(needle, text, f"{rel}: missing {needle!r}")


class TestPlanar3dWrappersAndProvenance(_Planar3dBase):
    def test_wrappers_preserve_upstream_payload_and_hashes(self):
        for rel, repo in EXPECTED_WRAPPERS.items():
            with self.subTest(rel=rel):
                wrapper = self._wrapper_payload(rel)
                up = self.upstream_by_local[rel]
                self.assertEqual(wrapper["schema_version"], "pmdos-external-provenance-wrapper-v015")
                self.assertEqual(wrapper["source_repo"], repo)
                self.assertEqual(wrapper["commit"], REPO_PINS[repo][0])
                self.assertEqual(wrapper["license"], REPO_PINS[repo][1])
                self.assertEqual(wrapper["status"], "UNVERIFIED")
                self.assertEqual(wrapper["verification_status"], VSTATUS)
                self.assertRegex(wrapper["retrieved_at"], ISO_UTC)
                self.assertEqual(wrapper["upstream_bytes"], up["upstream_bytes"])
                self.assertEqual(wrapper["upstream_sha256"], up["upstream_sha256"])
                self.assertIn(wrapper["commit"], wrapper["source_url"])
                self.assertIn(wrapper["commit"], wrapper["upstream_url"])
                self.assertTrue(wrapper["usage"].strip())
                # offline proof that records[0] is the canonical upstream payload
                canonical = _canonical(wrapper["records"][0]).encode("utf-8")
                self.assertEqual(_sha256_bytes(canonical), wrapper["upstream_canonical_sha256"])
                self.assertEqual(wrapper["upstream_canonical_sha256"], up["upstream_canonical_sha256"])
                self.assertEqual(wrapper["local_path_hint"], rel)
                self.assertEqual(wrapper["license_file"], WRAPPER_LICENSE_FILES[repo])
                self.assertIn(wrapper["license_file"], self.local_files)
                self.assertTrue(_is_finite_tree(wrapper["records"][0]))

    def test_every_case_has_provenance_and_passes_validator_record(self):
        self.assertGreaterEqual(len(self.cases), 1)
        ids = [c["case_id"] for c in self.cases]
        self.assertEqual(len(ids), len(set(ids)))
        for case in self.cases:
            with self.subTest(case_id=case["case_id"]):
                repo = case["source_repo"]
                self.assertIn(repo, REPO_PINS)
                commit, lic = REPO_PINS[repo]
                self.assertEqual(case["commit"], commit)
                self.assertEqual(case["license"], lic)
                self.assertIn(case["license"], ALLOWED_LICENSES)
                self.assertTrue(case["source_url"].startswith("https://github.com/"))
                self.assertIn(commit, case["source_url"])
                self.assertIn(case["source_path"], case["source_url"])
                self.assertTrue(case["raw_url"].startswith("https://raw.githubusercontent.com/"))
                self.assertIn(commit, case["raw_url"])
                self.assertRegex(case["retrieved_at"], ISO_UTC)
                self.assertEqual(case["retrieved_at"], self.manifest["retrieved_at"])
                self.assertEqual(case["status"], "UNVERIFIED")
                self.assertEqual(case["verification_status"], VSTATUS)
                self.assertTrue(case["usage"].strip())
                self.assertTrue(case["evidence_type"].strip())
                self.assertTrue(case["record_type"].strip())
                self.assertTrue(case["source_locator"].strip())
                prov = case["provenance"]
                self.assertEqual(prov["source_url"], case["source_url"])
                self.assertEqual(prov["commit"], commit)
                self.assertEqual(prov["license"], lic)
                self.assertEqual(prov["retrieved_at"], case["retrieved_at"])
                self.assertEqual(prov["verification_status"], VSTATUS)
                self.assertNotIn("internal", case)
                self.assertNotIn("synthetic", case)

    def test_each_case_passes_validator_without_failures_or_warnings(self):
        for case in self.cases:
            with self.subTest(case_id=case["case_id"]):
                result = validator.validate_record(case)
                self.assertEqual(result["failures"], [], f"{case['case_id']}: {result['failures']}")
                self.assertEqual(result["warnings"], [], f"{case['case_id']}: {result['warnings']}")
                self.assertEqual(result["classification"]["internal"], False)

    def test_case_counts_and_evidence_distribution(self):
        self.assertEqual(len(self.cases), 114)
        p66 = self._require_cases("kicad_pcb_magnetics_p66_p70_mhz_validation")
        ev = {}
        for case in p66:
            ev[case["evidence_type"]] = ev.get(case["evidence_type"], 0) + 1
        self.assertEqual(ev, {
            "PAPER_SECONDARY_TRANSCRIPTION": 19,
            "3D_PEEC_SIMULATION_EXTERNAL": 12,
            "ANALYTICAL_1D_REFERENCE": 3,
            "EXTERNAL_REFERENCE_ROW": 1,
        })
        for did in ("kicad_pcb_magnetics_jlcpcb_8l_fasthenry", "kicad_pcb_magnetics_p66_p70_mhz_validation",
                    "kicad_pcb_magnetics_published_benchmarks"):
            for case in self._require_cases(did):
                self.assertEqual(case["source_repo"], "johnatmorlock/kicad-pcb-magnetics")
                self.assertEqual(case["license"], "MIT")
        for case in self._require_cases("kicad_pcb_magnetics_published_benchmarks"):
            cid = case["case_id"]
            if "epc" in cid:
                self.assertEqual(case["evidence_type"], "MANUFACTURER_DOCUMENT_SECONDARY")
            elif "ouyang2012" in cid:
                self.assertEqual(case["evidence_type"], "PAPER_EXPERIMENT_SECONDARY")
            else:
                self.assertEqual(case["evidence_type"], "3D_PEEC_SIMULATION_SECONDARY")
        for did in ("fbw_open_ansys_fr_vs_freq_fbw", "fbw_open_ansys_fr_vs_freq_int"):
            for case in self._require_cases(did):
                self.assertEqual(case["source_repo"], "woutershans/FBW-open")
                self.assertEqual(case["license"], "MIT")
        for case in self._require_cases("litzgen_paper_coil_validation"):
            self.assertEqual(case["license"], "MIT")
        for case in self._require_cases("ansys_pyetk_planar_configs"):
            self.assertEqual(case["license"], "Apache-2.0")

    def test_manifest_copy_in_temp_dir_validates_as_verified_with_zero_warnings(self):
        with tempfile.TemporaryDirectory(prefix="planar3d_v015_") as tmp:
            target = Path(tmp) / "datasets" / "external" / MANIFEST_PATH.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(MANIFEST_PATH, target)
            report = validator.validate_root(Path(tmp) / "datasets")
            self.assertEqual(report["status"], "VERIFIED")
            self.assertEqual(report["exit_code"], 0)
            self.assertEqual(report["failure_count"], 0, report["failures"])
            self.assertEqual(report["warning_count"], 0, report["warnings"])
            self.assertEqual(report["records"], len(self.cases))
            self.assertEqual(report["files"][0]["sha256"], _sha256_file(MANIFEST_PATH))

    def test_planar3d_dir_validates_with_only_the_two_documented_tab_warnings(self):
        report = validator.validate_root(DATA_DIR)
        self.assertEqual(report["status"], "VERIFIED")
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["failure_count"], 0, report["failures"])
        self.assertEqual(report["records"], 7, "seven wrapped JSON payloads")
        self.assertEqual(
            sorted((w["code"], w["file"]) for w in report["warnings"]),
            [
                ("unsupported_file_type", "datasets/external/planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab"),
                ("unsupported_file_type", "datasets/external/planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab"),
            ],
        )
        self.assertEqual(
            sorted(report["skipped"]["other_files"]),
            ["sources/FBW-open/ansys_fr_vs_freq_fbw.tab", "sources/FBW-open/ansys_fr_vs_freq_int.tab"],
        )


class TestPlanar3dValuesTranscription(_Planar3dBase):
    def test_kicad_jlcpcb_rows_match_wrapped_upstream(self):
        rows_manifest = self._require_cases("kicad_pcb_magnetics_jlcpcb_8l_fasthenry")
        upstream = self._wrapper_payload(
            "planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_results.json")["records"][0]
        self.assertEqual(len(rows_manifest), 16)
        self.assertEqual(len(upstream["rows"]), 16)
        by_case = {c["case_id"]: c for c in rows_manifest}
        for i, row in enumerate(upstream["rows"]):
            case = by_case["kicad_jlcpcb8l__" + row["case"]]
            self.assertEqual(case["source_locator"], f"rows[{i}]")
            for key in ("shape", "size_mm", "variant", "turns_per_layer", "total_turns", "w_mm", "s_mm",
                        "L_pred_uH", "L_fh_uH", "L_err_pct", "R_dc_pred_mohm", "R_dc_fh_mohm",
                        "via_barrel_R_mohm", "R_ac_100k_fh_mohm", "R_ac_1M_fh_mohm", "R_ac_5M_fh_mohm",
                        "FR_100k_fh", "FR_1M_fh", "FR_5M_fh", "ac_100k_status", "ac_1M_status", "ac_5M_status"):
                self.assertEqual(case[key], row.get(key), f"{case['case_id']}:{key}")
        # spot values from the upstream JSON/README (not invented)
        c = by_case["kicad_jlcpcb8l__L_rect_maxL_12.5x12.5mm_N11"]
        self.assertAlmostEqual(c["L_fh_uH"], 58.264873961568874, places=9)
        self.assertAlmostEqual(c["R_dc_fh_mohm"], 3593.99, places=6)
        self.assertAlmostEqual(c["R_ac_5M_fh_mohm"], 25587.3, places=6)
        self.assertAlmostEqual(c["via_barrel_R_mohm"], 1.2090443739536707, places=9)
        skipped = [cid for cid, c in by_case.items() if c["R_ac_1M_fh_mohm"] is None]
        self.assertEqual(sorted(skipped), [
            "kicad_jlcpcb8l__L_circle_lowDCR_100x100mm_N41",
            "kicad_jlcpcb8l__L_circle_maxL_100x100mm_N106",
            "kicad_jlcpcb8l__L_circle_maxL_50x50mm_N53",
        ])
        for cid in skipped:
            self.assertIn("AC skipped", by_case[cid]["ac_1M_status"])

    def test_kicad_mhz_rows_match_wrapped_upstream(self):
        rows_manifest = self._require_cases("kicad_pcb_magnetics_p66_p70_mhz_validation")
        upstream = self._wrapper_payload(
            "planar3d/sources/kicad-pcb-magnetics/p66_p70_mhz_validation_results.json")["records"][0]
        self.assertEqual(len(rows_manifest), 35)
        by_id = {c["case_id"]: c for c in rows_manifest}
        for i, row in enumerate(upstream["rows"]):
            case = by_id["kicad_mhz__" + row["case_id"]]
            self.assertEqual(case["source_locator"], f"rows[{i}]")
            self.assertEqual(case["source_line"], None)
            self.assertEqual(case["paper"], row["paper"])
            self.assertEqual(case["metric"], row["metric"])
            self.assertEqual(case["frequency_hz"], row["freq_hz"])
            self.assertEqual(case["reference_source"], row["ref_source"])
            self.assertEqual(case["reference_value"], row["ref_value"])
            self.assertEqual(case["fasthenry_or_fem_value"], row["fh_or_fem_value"])
            self.assertEqual(case["repo_analytic_engine_value"], row["engine_value"])
        # key secondary-reference values quoted in the manifest/documented table
        self.assertEqual(self._case("kicad_mhz__P67_Rdc")["reference_value"], 0.25)
        self.assertEqual(self._case("kicad_mhz__P67_Rac_1MHz_vs_VNA")["reference_value"], 1.1)
        self.assertEqual(self._case("kicad_mhz__P67_L_plane_default")["reference_value"], 2.3)
        self.assertEqual(self._case("kicad_mhz__P69_S1_wheeler")["reference_value"], 6.174)
        self.assertAlmostEqual(self._case("kicad_mhz__P70_Lp_1p05MHz")["reference_value"],
                               0.7213781162515109, places=12)
        self.assertAlmostEqual(self._case("kicad_mhz__P55_Dowell_FB_1MHz")["reference_value"],
                               1.006707520376692, places=12)
        # the dataset context carries the stored geometry sections (p69 etc.) unchanged
        meta_by_id = {d["dataset_id"]: d for d in self.manifest["datasets"]}
        ctx = meta_by_id["kicad_pcb_magnetics_p66_p70_mhz_validation"]["context"]
        self.assertEqual([s["sample"] for s in ctx["p69"]], ["S1", "S2", "S3", "S4", "S5"])
        self.assertEqual(ctx["p69"][0]["d1_mm"], 100.0)
        self.assertEqual(ctx["p69"][0]["d2_mm"], 150.0)
        self.assertEqual(ctx["p69"][0]["l_lab_uh"], 6.174)
        self.assertIn("discrepancy_note", self.manifest["datasets"][0]["context"])

    def test_kicad_published_reference_values(self):
        rows = self._require_cases("kicad_pcb_magnetics_published_benchmarks")
        by_id = {c["case_id"]: c for c in rows}
        epc9149 = by_id["kicad_published__epc9149"]
        self.assertEqual(epc9149["freq_hz"], 1.0e6)
        self.assertEqual(epc9149["p_out_w"], 1000.0)
        self.assertAlmostEqual(epc9149["ref_lm_h"], 2.2e-6, places=15)
        self.assertAlmostEqual(epc9149["ref_llk_h"], 6.4e-9, places=18)
        self.assertEqual(epc9149["ref_p_cu_w"], 4.7)
        self.assertEqual(epc9149["ref_p_core_w"], 1.0)
        self.assertEqual(epc9149["ref_p_total_w"], 5.7)
        self.assertEqual(epc9149["source_line"], 99)
        epc9174 = by_id["kicad_published__epc9174"]
        self.assertEqual(epc9174["p_out_w"], 1200.0)
        self.assertAlmostEqual(epc9174["ref_lm_h"], 1.8e-6, places=15)
        self.assertEqual(epc9174["ref_p_total_w"], 7.8)
        ouy = {k: by_id[f"kicad_published__ouyang2012_{k}"] for k in ("non_interleaved", "psps", "pssp")}
        self.assertEqual(ouy["non_interleaved"]["winding_sequence"], list("PPPPSSSS"))
        self.assertEqual(ouy["psps"]["winding_sequence"], list("PSPSPSPS"))
        self.assertEqual(ouy["pssp"]["winding_sequence"], list("PSSPPSSP"))
        self.assertAlmostEqual(ouy["non_interleaved"]["ref_rac_ohm"], 32.2e-3, places=12)
        self.assertAlmostEqual(ouy["psps"]["ref_rac_ohm"], 9.14e-3, places=12)
        self.assertAlmostEqual(ouy["pssp"]["ref_llk_h"], 47.4e-9, places=15)
        self.assertAlmostEqual(ouy["psps"]["ref_ciw_f"], 9.41e-9, places=15)
        for case in ouy.values():
            self.assertEqual(case["freq_hz"], 50e3)
            self.assertEqual(case["source_line"] in (153, 154, 155), True)
        sp = by_id["kicad_published__spiral2l_20mm_5mhz"]
        self.assertAlmostEqual(sp["outer_diameter_m"], 20e-3, places=12)
        self.assertAlmostEqual(sp["ref_lm_h"], 2.201e-6, places=15)
        self.assertEqual(sp["ref_rdc_ohm"], 0.264)
        self.assertEqual(sp["ref_rac_ohm"], 0.607)
        self.assertEqual(sp["source_line_range"], [203, 237])

    def test_fbw_tab_files_and_selected_points_recomputed(self):
        rows = self._require_cases("fbw_open_ansys_fr_vs_freq_fbw")
        rows += self._require_cases("fbw_open_ansys_fr_vs_freq_int")
        self.assertEqual(len(rows), 48)
        parsed: dict[str, dict[int, tuple[float, float, float]]] = {}
        for tag, rel in (("fbw", "planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab"),
                         ("int", "planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab")):
            lines = (EXT / rel).read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], '"oz []"\t"Freq [kHz]"\t"SolidLoss [W]"')
            self.assertEqual(len(lines), 859)
            table: dict[int, tuple[float, float, float]] = {}
            for ln_no, line in enumerate(lines[1:], start=2):
                oz, f, p = (float(x) for x in line.split("\t"))
                self.assertTrue(math.isfinite(oz) and math.isfinite(f) and math.isfinite(p) and p > 0)
                table[ln_no] = (oz, f, p)
            self.assertEqual(len(table), 858)
            self.assertEqual(sorted({v[0] for v in table.values()}), [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
            parsed[tag] = table
        for case in rows:
            tag = "fbw" if case["dataset_id"].endswith("_fbw") else "int"
            oz, f, p = parsed[tag][case["tab_line"]]
            self.assertEqual(case["copper_thickness_oz"], oz, case["case_id"])
            self.assertEqual(case["frequency_khz"], f, case["case_id"])
            self.assertEqual(case["solid_loss_w"], p, case["case_id"])
            self.assertEqual(case["source_line"], case["tab_line"])
            self.assertIn(case["source_path"], ("data/ansys_fr_vs_freq_fbw.tab", "data/ansys_fr_vs_freq_int.tab"))
        by_id = {c["case_id"]: c for c in rows}
        for cid, expected in {
            "fbw_open_fbw_oz1_10mhz": 6.7212318436813,
            "fbw_open_int_oz1_10mhz": 9.26493603892496,
            "fbw_open_fbw_oz2_1mhz": 3.22897472430084,
            "fbw_open_int_oz2_1mhz": 3.70998100560245,
            "fbw_open_fbw_oz3_1mhz": 2.23050920854704,
            "fbw_open_int_oz3_1mhz": 2.99168714310015,
            "fbw_open_fbw_oz1_0p2khz": 6.37035753132554,
            "fbw_open_int_oz2_0p2khz": 3.49155693187164,
            "fbw_open_fbw_oz2_100khz": 3.19625061596511,
            "fbw_open_int_oz3_100khz": 2.33787158277328,
        }.items():
            self.assertEqual(by_id[cid]["solid_loss_w"], expected, cid)
        labels = {}
        for c in rows:
            label = c["case_id"].rsplit("_", 1)[-1]
            labels[label] = labels.get(label, 0) + 1
        self.assertEqual(labels, {"0p2khz": 12, "100khz": 12, "1mhz": 12, "10mhz": 12})
        for ds in self.manifest["datasets"]:
            if ds["dataset_id"] in ("fbw_open_ansys_fr_vs_freq_fbw", "fbw_open_ansys_fr_vs_freq_int"):
                self.assertEqual(ds["context"]["numeric_rows"], 858)
                self.assertEqual(ds["context"]["points_per_oz"], 143)

    def test_litzgen_values_and_line_anchors_match_design_doc(self):
        rows = self._require_cases("litzgen_paper_coil_validation")
        by_id = {c["case_id"]: c for c in rows}
        lines = (EXT / "planar3d/sources/litzgen/DESIGN.md").read_text(encoding="utf-8").splitlines()
        for case in rows:
            self.assertEqual(case["source_line"] >= 1, True)
            self.assertIn(case["source_row_text"], lines[case["source_line"] - 1], case["case_id"])
        ind = by_id["litzgen_paper_coil_6p78mhz_inductance"]
        self.assertEqual((ind["paper_calculated_uh"], ind["paper_hfss_uh"], ind["paper_measured_uh"],
                          ind["litzgen_predicted_uh"]), (3.25, 3.33, 3.44, 3.475))
        esr = by_id["litzgen_paper_coil_6p78mhz_esr"]
        self.assertEqual((esr["paper_hfss_mohm"], esr["paper_measured_mohm"], esr["litzgen_predicted_mohm"]),
                         (383.0, 425.0, 345.0))
        q = by_id["litzgen_paper_coil_6p78mhz_q"]
        self.assertEqual((q["paper_hfss_q"], q["paper_measured_q"], q["litzgen_predicted_q"]),
                         (369.0, 344.5, 429.0))
        band = by_id["litzgen_paper_coil_esr_frequency_band"]
        self.assertEqual((band["paper_measured_esr_start_mohm"], band["paper_measured_esr_end_mohm"],
                          band["paper_measured_change_pct"]), (347.0, 552.0, 59.0))
        self.assertEqual((band["litzgen_predicted_esr_start_mohm"], band["litzgen_predicted_esr_end_mohm"],
                          band["litzgen_predicted_change_pct"]), (335.0, 356.0, 6.0))
        via = by_id["litzgen_via_barrel_resistance_model"]
        self.assertEqual(via["resistance_per_via_mohm"], 0.83)
        pc = self._wrapper_payload("planar3d/sources/litzgen/paper_coil.json")["records"][0]
        self.assertEqual(pc["d_out"], 160.0)
        self.assertEqual(pc["d_in"], 69.0)
        self.assertEqual(pc["n_turns"], 5.0)
        self.assertEqual(pc["n_cols"], 4)
        self.assertEqual(pc["strand_width"], 0.8)
        self.assertEqual(pc["stackup"]["n_layers"], 4)
        self.assertEqual(pc["stackup"]["copper_thickness"], 0.07)
        self.assertEqual(pc["stackup"]["dielectric"], [0.4, 0.5, 0.4])
        self.assertEqual(pc["via"]["drill"], 0.2)
        self.assertEqual(pc["via"]["plating"], 0.02)

    def test_pyetk_configs_and_expected_volume(self):
        rows = self._require_cases("ansys_pyetk_planar_configs")
        by_id = {c["case_id"]: c for c in rows}
        expected = {
            "pyetk_ep_planar_rectangular_config": ("EP_planar_rectangular.json", "EP20", 8, 38),
            "pyetk_ei_planar_rectangular_config": ("EI_planar_rectangular.json", "E14/3.5/5R", 8, 38),
            "pyetk_rm_planar_rectangular_config": ("RM_planar_rectangular.json", "RM12/I", 15, 15),
        }
        for cid, (fname, model, n_layers, n_turns) in expected.items():
            case = by_id[cid]
            wrapper = self._wrapper_payload(f"planar3d/sources/ansys-pyetk/{fname}")["records"][0]
            self.assertEqual(case["core"]["model"], model)
            self.assertEqual(case["num_layers"], n_layers)
            self.assertEqual(len(case["layer_summary"]), n_layers)
            self.assertEqual(sum(x["turns"] for x in case["layer_summary"]), n_turns)
            self.assertEqual([x["turns"] for x in case["layer_summary"]],
                             [x["turns"]["quantity"] for x in wrapper["winding"]["layers"].values()])
            self.assertEqual(case["copper_conductivity_s_per_m"], wrapper["materials"]["Copper"]["conductivity"])
            self.assertEqual(case["analysis_setup"], wrapper["settings"]["analysis_setup"])
            self.assertTrue(case["local_wrapped_file"].endswith(fname))
        ep = by_id["pyetk_ep_planar_rectangular_config"]
        self.assertEqual(ep["analysis_setup"]["adaptive_frequency"], 500000.0)
        self.assertEqual(ep["analysis_setup"]["frequency_sweep"]["start_frequency"], 1000.0)
        self.assertEqual(ep["analysis_setup"]["frequency_sweep"]["stop_frequency"], 1000000.0)
        self.assertEqual(ep["copper_conductivity_s_per_m"], 58000000.0)
        rm = by_id["pyetk_rm_planar_rectangular_config"]
        self.assertEqual(rm["analysis_setup"]["frequency_sweep"]["start_frequency"], 50000.0)
        self.assertEqual(rm["analysis_setup"]["frequency_sweep"]["stop_frequency"], 500000.0)
        self.assertEqual(rm["layer_summary"][0]["width_mm"], 4.0)
        self.assertEqual(rm["layer_summary"][0]["height_mm"], 0.7)
        vol = by_id["pyetk_ei_planar_winding_volume_expected"]
        self.assertEqual(vol["expected_winding_volume"], 28.413999191615822)
        self.assertEqual(vol["source_line"], 37)
        self.assertEqual(vol["related_config"], "EI_planar_rectangular.json")
        self.assertIn("28.413999191615822", vol["source_row_text"])


class TestPlanar3dPolicyAndDocs(_Planar3dBase):
    def test_not_collected_reasons_and_licenses_are_explicit(self):
        gaps = {g["topic"]: g for g in self.manifest["gaps_and_not_collected"]}
        text = json.dumps(self.manifest["gaps_and_not_collected"], ensure_ascii=False)
        self.assertIn("CC-BY-4.0", text)
        self.assertIn("impedora/validation", text)
        self.assertIn("Sunidhi-Satika/Planar_Transformer", text)
        self.assertTrue(any("via" in k.lower() for k in gaps))
        self.assertIn("not copied", text)
        # No file under planar3d belongs to an excluded repository.
        blob = " ".join(self.local_files.keys())
        for excluded in ("impedora", "Sunidhi", "FEM_Magnetics_Toolbox"):
            self.assertNotIn(excluded, blob)

    def test_no_gpl_or_unlicensed_markers_in_manifest_cases(self):
        repos = {c["source_repo"] for c in self.cases}
        self.assertEqual(repos, set(REPO_PINS))
        for c in self.cases:
            self.assertIn(c["license"], ALLOWED_LICENSES)

    def test_planar3d_readme_documents_warnings_and_limits(self):
        readme = (EXT / "planar3d/README.md").read_text(encoding="utf-8")
        self.assertEqual(self.local_files["planar3d/README.md"]["sha256"], _sha256_file(EXT / "planar3d/README.md"))
        for needle in (
            "unsupported_file_type",
            "UNVERIFIED_EXTERNAL_REFERENCE",
            "ansys_fr_vs_freq_fbw.tab",
            "ansys_fr_vs_freq_int.tab",
            "208a79489a2ba72296f2033d8a19f99e55ad7ccf",
            "252c7c85dabcaf6904393ac2c2ddeb6680109f31",
            "12712b55060f1d835db7b7953a0fc86cc16aa7dc",
            "d513c9630a547163a020e1fd29aa022741de2873",
            "NOT_RELEASED",
            "harvest_planar3d_data_v015.py",
        ):
            self.assertIn(needle, readme)
        self.assertNotIn("已运行 FastHenry", readme)

    def test_research_document_cross_references(self):
        self.assertTrue(DOC_PATH.is_file(), f"documentation missing: {DOC_PATH}")
        doc = DOC_PATH.read_text(encoding="utf-8")
        for needle in (
            "UNVERIFIED_EXTERNAL_REFERENCE",
            "impedora/validation",
            "CC-BY-4.0",
            "Sunidhi-Satika/Planar_Transformer",
            "upb-lea/FEM_Magnetics_Toolbox",
            "OpenMagnetics/MKF",
            "NOT_RELEASED",
            "planar3d_benchmarks_v015.json",
            "datasets/external/planar3d/",
            "validate_datasets.py",
        ):
            self.assertIn(needle, doc)
        for repo, (commit, _lic) in REPO_PINS.items():
            self.assertIn(repo, doc)
            self.assertIn(commit, doc)
        for did in EXPECTED_CASE_COUNTS:
            self.assertIn(did, doc)
        # At least 10 repositories must be tabulated/checked in the research doc.
        for repo in (
            "Charlies993/PyECSim", "WurthElektronik/Ansyas", "thalesmaoa/magfem",
            "UIMicro/schematic-lens-pcb", "gerhardmalberg/pcb-thermal-lab",
            "jonahsaunders/planar-studio", "jcarno/PowerMagProject",
            "magnetic-trowel/HaslamPCB", "junyunPE/knowledge-aware-ANN-for-planar-magnetic-loss-modeling",
            "wondersure/Magnetic-Field-Simulation-Planar-Coil", "XiangZhangPE/APM_reference_plot",
        ):
            self.assertIn(repo, doc)

    def test_manifest_has_no_absolute_host_paths(self):
        # Same shape as scripts/validate_datasets.py: drive letters must not follow an alphanumeric
        # character (so "https://..." is not a drive path); UNC needs \\server\share.
        for pattern in (
            r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]",
            r"(?<![\\A-Za-z0-9])\\\\[A-Za-z0-9._$-]+\\",
            r"(?<![A-Za-z0-9_./-])/(?:home|Users|root)/[A-Za-z0-9._-]+",
            r"(?i)\bfile:/{2,3}",
        ):
            self.assertIsNone(re.search(pattern, self.raw_text), f"absolute-path-like text matched {pattern!r}")


if __name__ == "__main__":
    unittest.main()
