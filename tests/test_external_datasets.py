"""Read-only, offline checks for datasets/external (v013).

No network access: every assertion reads files under datasets/external only.
Covers manifest schema/fields, SHA-256/size integrity, coverage, license texts,
MKF reference-point structure/anchors and MAS example contents.
"""

from __future__ import annotations

import hashlib
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "datasets" / "external"
MANIFEST_PATH = EXT / "manifest_v013.json"
MKF_JSON = EXT / "mkf_winding_loss_reference_v013.json"

MKF_COMMIT = "77c5c1149ac61f7981189b4bdfab683e1567d0b4"
MAS_COMMIT = "943e049fd51f17c55aaf1052dff1176b2cd43d5f"
MKF_CPP_SHA = "7292201f2950e07596b04201ae297a96a94267a7562a7f1b1d2a62bbc67c0ef9"
MKF_H_SHA = "2c07b6096c5780fe394a98167428fa47f7456625cb966de45517fcae070be5e2"
ALLOWED_EXTERNAL_LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause"}
MAX_TOTAL_BYTES = 2 * 1024 * 1024
MAX_SINGLE_BYTES = 300 * 1024
MAX_MAS_BYTES = 200 * 1024
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestExternalManifest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not MANIFEST_PATH.exists():
            raise AssertionError(f"manifest missing: {MANIFEST_PATH}")
        cls.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        cls.by_path = {row["path"]: row for row in cls.manifest["files"]}

    # ---- manifest structure ---------------------------------------------------------
    def test_manifest_header(self):
        m = self.manifest
        self.assertEqual(m["schema_version"], "external-datasets-manifest-v013")
        self.assertEqual(m["manifest_id"], "manifest_v013")
        self.assertEqual(m["generator"], "scripts/harvest_github_numeric_data.py")
        self.assertRegex(m["generated_at"], ISO_UTC)
        self.assertGreaterEqual(m["file_count"], 8)
        self.assertEqual(m["file_count"], len(m["files"]))
        self.assertLess(m["total_bytes"], MAX_TOTAL_BYTES)
        self.assertIn("GPL", m["policy"])
        self.assertEqual(sum(row["size"] for row in m["files"]), m["total_bytes"])
        # Top-level provenance for datasets/SCHEMA.md (internal generated manifest, not external data).
        self.assertIs(m["internal"], True)
        self.assertEqual(m["source_type"], "internal")
        self.assertEqual(m["source_url"], "https://github.com/11sj817/PlanarMag-Design-OS")
        self.assertEqual(m["status"], "UNVERIFIED")
        self.assertRegex(m["retrieved_at"], ISO_UTC)
        self.assertEqual(m["retrieved_at"], m["generated_at"])
        self.assertTrue(m["usage"].strip())
        self.assertTrue(m["license"].strip())
        self.assertIn("upstream", m["policy"])

    def test_every_entry_has_required_provenance_fields(self):
        required = {
            "path", "role", "dataset", "source_repo", "source_path", "source_url",
            "commit", "license", "sha256", "size", "retrieved_at", "provenance",
        }
        for row in self.manifest["files"]:
            missing = required - set(row)
            self.assertFalse(missing, f"{row.get('path')}: missing {missing}")
            self.assertRegex(row["sha256"], HEX64, row["path"])
            self.assertIsInstance(row["size"], int)
            self.assertGreater(row["size"], 0)
            self.assertRegex(row["retrieved_at"], ISO_UTC)
            self.assertTrue(row["provenance"].strip())
            self.assertFalse(Path(row["path"]).is_absolute())
            self.assertNotIn("..", Path(row["path"]).parts)
            if row["role"] == "documentation":
                self.assertEqual(row["license"], "Project-Internal")
                self.assertEqual(row["commit"], "generated")
            else:
                self.assertIn(row["license"], ALLOWED_EXTERNAL_LICENSES, row["path"])
                self.assertRegex(row["commit"], HEX40, row["path"])
                self.assertTrue(
                    row["source_url"].startswith("https://raw.githubusercontent.com/"),
                    f"{row['path']}: source_url must be a pinned raw URL",
                )
                self.assertIn(row["commit"], row["source_url"], f"{row['path']}: commit not pinned in URL")
                self.assertIn(row["source_repo"], row["source_url"], row["path"])
                if row["role"] == "mas_example":
                    self.assertEqual(row["packaging"], "pmdos-external-provenance-wrapper-v013", row["path"])
                    self.assertEqual(row["wrapper_records_path"], "records[0]", row["path"])
                    self.assertTrue(row["upstream_url"].startswith("https://github.com/"), row["path"])
                    self.assertIn(row["commit"], row["upstream_url"], row["path"])
                    self.assertRegex(row["upstream_sha256"], HEX64, row["path"])
                    self.assertRegex(row["upstream_canonical_sha256"], HEX64, row["path"])
                    self.assertIsInstance(row["upstream_bytes"], int)
                    self.assertGreater(row["upstream_bytes"], 0)
                    self.assertLess(row["upstream_bytes"], 200 * 1024)

    # ---- hashes, sizes, layout ------------------------------------------------------
    def test_manifest_hashes_and_sizes_match_files(self):
        for row in self.manifest["files"]:
            path = EXT / row["path"]
            self.assertTrue(path.is_file(), f"missing file: {row['path']}")
            self.assertEqual(path.stat().st_size, row["size"], f"size mismatch: {row['path']}")
            self.assertEqual(_sha256(path), row["sha256"], f"sha256 mismatch: {row['path']}")

    @staticmethod
    def _in_v013_scope(rel_posix: str) -> bool:
        """v013 manifest owns datasets/external minus the v015 additions.

        V0.1.5 adds ``planar3d/**`` and ``planar3d_benchmarks_v015.json``; those
        are covered by ``tests/test_external_planar3d_data.py``.  Keeping the
        exact-coverage/size checks scoped to v013 lets both revisions coexist.
        """
        return rel_posix != "planar3d_benchmarks_v015.json" and not rel_posix.startswith("planar3d/")

    def test_directory_contains_exactly_the_manifest_entries(self):
        on_disk = {
            p.relative_to(EXT).as_posix()
            for p in EXT.rglob("*")
            if p.is_file()
            and p.name != "manifest_v013.json"
            and self._in_v013_scope(p.relative_to(EXT).as_posix())
        }
        self.assertEqual(on_disk, set(self.by_path), "unlisted or missing v013 files under datasets/external")

    def test_size_limits(self):
        total = 0
        for path in EXT.rglob("*"):
            rel = path.relative_to(EXT).as_posix()
            if path.is_file() and path.name != "manifest_v013.json" and self._in_v013_scope(rel):
                size = path.stat().st_size
                total += size
                self.assertLessEqual(size, MAX_SINGLE_BYTES, f"{path.name} exceeds 300 KB")
        self.assertLess(total, MAX_TOTAL_BYTES)
        self.assertLessEqual(total, self.manifest["total_bytes"])
        for row in self.manifest["files"]:
            if row["path"].startswith("mas_examples/"):
                self.assertLess(row["size"], MAX_MAS_BYTES, row["path"])

    def test_expected_sources_and_files_present(self):
        expected = {
            "README.md",
            "mkf_winding_loss_reference_v013.json",
            "mkf_sources/TestWindingLosses.h",
            "licenses/MKF-LICENSE.md",
            "licenses/MAS-LICENSE.md",
            "mas_examples/foil_0.02_0.0001.json",
            "mas_examples/planar_wire_schema.json",
            "mas_examples/copper_wire_material.json",
            "mas_examples/rectangular_0.0014_0.004.json",
        }
        self.assertTrue(expected <= set(self.by_path), expected - set(self.by_path))
        mkf_entries = [r for r in self.manifest["files"] if r["commit"] == MKF_COMMIT]
        mas_entries = [r for r in self.manifest["files"] if r["commit"] == MAS_COMMIT]
        self.assertGreaterEqual(len(mkf_entries), 3)
        self.assertEqual(len(mas_entries), 5)  # 4 examples + license
        for r in mkf_entries:
            self.assertEqual(r["license"], "MIT")
            self.assertEqual(r["source_repo"], "OpenMagnetics/MKF")
        for r in mas_entries:
            self.assertEqual(r["license"], "Apache-2.0")
            self.assertEqual(r["source_repo"], "Power-Supply-Manufacturers-Association/MAS")

    # ---- license texts ----------------------------------------------------------------
    def test_license_texts_are_real(self):
        mkf_lic = (EXT / "licenses" / "MKF-LICENSE.md").read_text(encoding="utf-8")
        self.assertIn("MIT License", mkf_lic)
        self.assertIn("Copyright (c) 2023-2026 OpenMagnetics", mkf_lic)
        self.assertIn("Permission is hereby granted, free of charge", mkf_lic)
        mas_lic = (EXT / "licenses" / "MAS-LICENSE.md").read_text(encoding="utf-8")
        self.assertIn("Apache License", mas_lic)
        self.assertIn("Version 2.0", mas_lic)
        self.assertIn("TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION", mas_lic)
        # The manifest points at these license files for the two sources.
        self.assertEqual(self.by_path["licenses/MKF-LICENSE.md"]["license"], "MIT")
        self.assertEqual(self.by_path["licenses/MAS-LICENSE.md"]["license"], "Apache-2.0")

    def test_no_gpl_or_unlicensed_markers_in_copied_external_files(self):
        for row in self.manifest["files"]:
            if row["license"] == "Project-Internal":
                continue
            self.assertNotIn("GPL", row["license"])
            self.assertNotEqual(row["license"], "NOASSERTION")

    # ---- retained MKF header ------------------------------------------------------------
    def test_retained_mkf_header_matches_pinned_hash(self):
        header = EXT / "mkf_sources" / "TestWindingLosses.h"
        self.assertEqual(header.stat().st_size, 76903)
        self.assertEqual(_sha256(header), MKF_H_SHA)
        self.assertEqual(self.by_path["mkf_sources/TestWindingLosses.h"]["sha256"], MKF_H_SHA)
        text = header.read_text(encoding="utf-8")
        for token in (
            "inline TestConfig createOneTurnFoilSinusoidalConfig()",
            "config.temperature = 20;",
            "wire.set_type(WireType::FOIL);",
            "get_ground_gap(0.001)",
            'std::string shapeName = "ETD 34/17/11";',
        ):
            self.assertIn(token, text)


class TestMkfReferenceDataset(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = json.loads(MKF_JSON.read_text(encoding="utf-8"))
        cls.cases = {c["case_id"]: c for c in cls.data["cases"]}
        cls.points = [p for c in cls.data["cases"] for p in c["points"]]

    def test_dataset_header_and_source_pin(self):
        d = self.data
        self.assertEqual(d["schema_version"], "external-mkf-winding-loss-reference-v013")
        self.assertEqual(d["dataset_id"], "mkf_winding_loss_reference_v013")
        self.assertEqual(d["license"]["spdx"], "MIT")
        self.assertEqual(d["license"]["license_file"], "licenses/MKF-LICENSE.md")
        self.assertIn("Copyright (c) 2023-2026 OpenMagnetics", d["license"]["copyright"])
        # Top-level provenance (datasets/SCHEMA.md): source_url, timestamp, usage, status.
        self.assertEqual(
            d["source_url"],
            f"https://raw.githubusercontent.com/OpenMagnetics/MKF/{MKF_COMMIT}/tests/TestWindingLosses.cpp",
        )
        self.assertEqual(d["retrieved_at"], d["generated_at"])
        self.assertRegex(d["retrieved_at"], ISO_UTC)
        self.assertEqual(d["status"], "UNVERIFIED")
        self.assertEqual(d["source_type"], "external_reference_pinned_test_source")
        self.assertTrue(d["usage"].strip())
        self.assertEqual(d["doc_ref"], "docs/research/github_femm_loss_sources.md")
        src = d["source"]
        self.assertEqual(src["repository"], "OpenMagnetics/MKF")
        self.assertEqual(src["commit"], MKF_COMMIT)
        files = {f["path"]: f for f in src["files"]}
        self.assertEqual(files["tests/TestWindingLosses.cpp"]["sha256"], MKF_CPP_SHA)
        self.assertEqual(files["tests/TestWindingLosses.cpp"]["size"], 445329)
        self.assertIsNone(files["tests/TestWindingLosses.cpp"]["retained_copy"])
        self.assertIn(MKF_COMMIT, files["tests/TestWindingLosses.cpp"]["source_url"])
        self.assertEqual(files["tests/TestWindingLosses.h"]["sha256"], MKF_H_SHA)
        self.assertEqual(files["tests/TestWindingLosses.h"]["retained_copy"], "mkf_sources/TestWindingLosses.h")
        self.assertGreaterEqual(len(src["fixtures_parsed_not_retained"]), 5)
        for f in src["fixtures_parsed_not_retained"]:
            self.assertIsNone(f["retained_copy"])
            self.assertEqual(len(f["sha256"]), 64)
            self.assertFalse((EXT / f["path"]).exists())
        self.assertGreaterEqual(len(d["usage_limits"]), 5)
        self.assertTrue(d["not_collected"])

    def test_cases_and_point_counts(self):
        d = self.data
        self.assertEqual(len(d["cases"]), 11)
        self.assertEqual(sum(c["n_points"] for c in d["cases"]), 86)
        for c in d["cases"]:
            self.assertEqual(c["n_points"], len(c["points"]), c["case_id"])
            self.assertIn(c["wire_type"], {"planar", "foil"})
            self.assertTrue(c["points"], c["case_id"])
            self.assertTrue(c["provenance"]["source_comments"].strip(), c["case_id"])
            self.assertEqual(c["provenance"]["commit"], MKF_COMMIT)
            self.assertEqual(c["provenance"]["license"], "MIT")
            for p in c["points"]:
                self.assertEqual(p["case_id"], c["case_id"])
                self.assertEqual(p["test_case"], c["test_case"])
            freqs = [p["frequency_hz"] for p in c["points"]]
            self.assertTrue(all(f > 0 for f in freqs), c["case_id"])
        planar = [c for c in d["cases"] if c["wire_type"] == "planar"]
        foil = [c for c in d["cases"] if c["wire_type"] == "foil"]
        self.assertEqual(len(planar), 5)
        self.assertEqual(len(foil), 6)

    def test_every_point_is_self_describing(self):
        required = {
            "case_id", "test_case", "wire_type", "quantity", "frequency_hz", "r_ac_over_r_dc",
            "geometry", "conditions", "source_file", "source_line", "source_commit", "license",
            "source_kind", "comment_lines", "note",
        }
        for p in self.points:
            self.assertTrue(required <= set(p), f"missing keys in {p.get('case_id')}: {required - set(p)}")
            self.assertIn(p["wire_type"], {"planar", "foil"})
            self.assertIsInstance(p["geometry"], str)
            self.assertGreater(len(p["geometry"]), 20)
            self.assertIsInstance(p["conditions"], str)
            self.assertGreater(len(p["conditions"]), 20)
            self.assertEqual(p["source_file"], "tests/TestWindingLosses.cpp")
            self.assertIsInstance(p["source_line"], int)
            self.assertGreaterEqual(p["source_line"], 1)
            self.assertEqual(p["source_commit"], MKF_COMMIT)
            self.assertEqual(p["license"], "MIT")
            self.assertGreaterEqual(p["r_ac_over_r_dc"], 1.0, f"{p['case_id']} @ {p['frequency_hz']} Hz")
            self.assertIsInstance(p["comment_lines"], list)
            self.assertTrue(p["comment_lines"], p["case_id"])
            for lo, hi in p["comment_lines"]:
                self.assertLessEqual(lo, hi)
            if p["source_kind"] == "test_comment_pin":
                self.assertTrue(
                    any(lo <= p["source_line"] <= hi for lo, hi in p["comment_lines"]),
                    "comment-only pin must point inside its comment block",
                )
            else:
                self.assertTrue(
                    all(hi < p["source_line"] for _, hi in p["comment_lines"]),
                    "comment must precede the pinned line",
                )
            self.assertTrue(p["note"].strip())
            self.assertIn(p["source_kind"], {
                "pinned_test_table", "test_literal_table", "test_check_pin",
                "test_comment_pin", "test_info_pin_corroborated_by_check",
            })

    def test_multi_point_tables_have_unique_frequencies_per_case(self):
        for cid in (
            "mkf_planar_one_turn_fringing",
            "mkf_planar_sixteen_turns_no_fringing",
            "mkf_planar_sixteen_turns_fringing_close",
            "mkf_planar_sixteen_turns_fringing_far",
            "mkf_foil_one_turn_gapped_fringing",
        ):
            freqs = [p["frequency_hz"] for p in self.cases[cid]["points"]]
            self.assertEqual(len(freqs), len(set(freqs)), cid)
            self.assertEqual(freqs, sorted(freqs), f"{cid} frequencies should be in source order")

    def test_planar_one_turn_source_table_anchors(self):
        c = self.cases["mkf_planar_one_turn_fringing"]
        self.assertEqual(c["wire_type"], "planar")
        self.assertEqual(c["conditions"]["temperature_c"], 22.0)
        self.assertEqual(c["conditions"]["include_fringing"], True)
        self.assertEqual(c["tolerance"]["relative"], 0.3)
        self.assertEqual(c["provenance"]["comment_lines"], [[1276, 1295]])
        pairs = {p["frequency_hz"]: p["r_ac_over_r_dc"] for p in c["points"]}
        self.assertEqual(len(pairs), 20)
        self.assertEqual(pairs[10000], 3.0706)
        self.assertEqual(pairs[100000], 6.7460)
        self.assertEqual(pairs[500000], 13.6169)
        self.assertEqual(pairs[1000000], 19.6974)
        self.assertEqual(pairs[1500000], 24.4477)
        self.assertEqual(min(p["source_line"] for p in c["points"]), 1298)
        self.assertEqual(max(p["source_line"] for p in c["points"]), 1301)
        geom = c["points"][0]["geometry"]
        self.assertIn("E 64/10/50", geom)
        self.assertIn("0.20879 mm", geom)
        self.assertIn("20 mm", geom)
        self.assertIn("186.088 mm", geom)
        self.assertIn("25 C", c["points"][0]["conditions"])  # fixture ambient vs 22 C test argument noted

    def test_planar_sixteen_turns_tables(self):
        exp = {
            "mkf_planar_sixteen_turns_no_fringing": (22.0, 0.35, {20000: 6.688, 100000: 16.075, 500000: 37.335, 2000000: 77.345}),
            "mkf_planar_sixteen_turns_fringing_close": (100.0, 0.30, {20000: 42.203, 100000: 100.547, 500000: 226.289, 2000000: 453.949}),
            "mkf_planar_sixteen_turns_fringing_far": (100.0, 0.30, {20000: 27.480, 100000: 63.194, 500000: 139.698, 2000000: 279.362}),
        }
        for cid, (temp, tol, table) in exp.items():
            c = self.cases[cid]
            self.assertEqual(c["conditions"]["temperature_c"], temp)
            self.assertEqual(c["tolerance"]["relative"], tol)
            got = {p["frequency_hz"]: p["r_ac_over_r_dc"] for p in c["points"]}
            self.assertEqual(got, {float(k): v for k, v in table.items()}, cid)
            self.assertIn("16 turn records", c["points"][0]["geometry"])
            self.assertIn("E 64/10/50", c["points"][0]["geometry"])
        self.assertNotIn("subtractive", self.cases["mkf_planar_sixteen_turns_no_fringing"]["points"][0]["geometry"])
        self.assertIn("subtractive 3000 um", self.cases["mkf_planar_sixteen_turns_fringing_close"]["points"][0]["geometry"])

    def test_planar_wang_stacked_pin(self):
        c = self.cases["mkf_planar_wang_stacked_16_traces_100khz"]
        self.assertEqual(len(c["points"]), 1)
        p = c["points"][0]
        self.assertEqual(p["frequency_hz"], 100000.0)
        self.assertEqual(p["r_ac_over_r_dc"], 100.1)
        self.assertEqual(c["conditions"]["temperature_c"], 25.0)
        self.assertEqual(c["tolerance"]["bounds_multiplier"], {"lower": 0.8, "upper": 1.25})
        self.assertIn("16 stacked parallel planar traces", p["geometry"])
        self.assertEqual(p["source_line"], 3858)
        self.assertEqual(p["source_kind"], "test_info_pin_corroborated_by_check")

    def test_foil_one_turn_table(self):
        c = self.cases["mkf_foil_one_turn_gapped_fringing"]
        self.assertEqual(c["wire_type"], "foil")
        self.assertEqual(c["n_points"], 4)
        self.assertEqual(c["conditions"]["temperature_c"], 20.0)
        self.assertEqual(c["tolerance"]["relative"], 0.3)
        got = {p["frequency_hz"]: p["r_ac_over_r_dc"] for p in c["points"]}
        self.assertEqual(got, {50000.0: 11.363, 100000.0: 14.884, 200000.0: 17.576, 500000.0: 20.786})
        geom = c["points"][0]["geometry"]
        self.assertIn("ETD 34/17/11", geom)
        self.assertIn("3C97", geom)
        self.assertIn("conductingWidth 0.1 mm", geom)
        self.assertIn("conductingHeight 20 mm", geom)
        self.assertEqual(c["geometry"]["config_lines"], [710, 760])
        self.assertEqual(c["geometry"]["config_source_sha256"], MKF_H_SHA)
        for p in c["points"]:
            self.assertEqual(p["source_line"], 703)
            self.assertEqual(p["source_kind"], "pinned_test_table")

    def test_foil_ih_transformer_winding_and_per_turn(self):
        c = self.cases["mkf_foil_ih_transformer_40khz"]
        self.assertEqual(c["n_points"], 5)
        self.assertEqual(c["conditions"]["frequency_hz"], 40000.0)
        self.assertEqual(c["conditions"]["temperature_c"], 25.0)
        self.assertEqual(c["fixture"]["path"], "tests/testData/bug_foil_proximity_ih_transformer.json")
        self.assertEqual(c["fixture"]["sha256"], "d8931c27f3a4ee9ad47210b5fd40730ebf3ab5a82bd75aebc2a20d8e6af96db6")
        winding = [p for p in c["points"] if p["quantity"] == "winding"]
        per_turn = sorted((p for p in c["points"] if p["quantity"] == "per_turn"), key=lambda p: p["turn_index"])
        self.assertEqual(len(winding), 1)
        self.assertEqual(winding[0]["r_ac_over_r_dc"], 1.881)
        self.assertEqual(winding[0]["source_line"], 828)
        self.assertEqual(winding[0]["source_kind"], "test_check_pin")
        self.assertEqual([p["r_ac_over_r_dc"] for p in per_turn], [2.47, 1.29, 1.29, 2.47])
        self.assertEqual([p["turn_index"] for p in per_turn], [0, 1, 2, 3])
        for p in per_turn:
            self.assertEqual(p["source_line"], 784)
            self.assertEqual(p["source_kind"], "test_comment_pin")
        self.assertIn("E 55/28/21", winding[0]["geometry"])
        self.assertIn("DMR95", winding[0]["geometry"])
        self.assertIn("wire type foil", winding[0]["geometry"])
        # The fixture's litz secondary is described in geometry metadata but only foil-primary points exist.
        self.assertIn("winding Secondary", winding[0]["geometry"])
        self.assertIn("wire type litz", winding[0]["geometry"])
        self.assertTrue(all(p["wire_type"] == "foil" for p in c["points"]))
        self.assertTrue(all(p["quantity"] in {"winding", "per_turn"} for p in c["points"]))
        self.assertTrue(any("litz" in n["what"].lower() for n in self.data["not_collected"]))

    def test_e42_foil_stack_winding_and_innermost(self):
        c = self.cases["mkf_foil_e42_stack_vs_omfem"]
        self.assertEqual(c["n_points"], 12)
        winding = {(p["gapped"], p["frequency_hz"]): p["r_ac_over_r_dc"] for p in c["points"] if p["quantity"] == "winding"}
        inner = {(p["gapped"], p["frequency_hz"]): p["r_ac_over_r_dc"] for p in c["points"] if p["quantity"] == "per_foil_innermost"}
        self.assertEqual(winding, {
            (True, 50000.0): 79.991, (True, 200000.0): 193.431, (True, 500000.0): 358.112,
            (False, 50000.0): 6.058, (False, 200000.0): 19.916, (False, 500000.0): 48.505,
        })
        self.assertEqual(inner, {
            (True, 50000.0): 497.457, (True, 200000.0): 1371.298, (True, 500000.0): 2448.584,
            (False, 50000.0): 22.512, (False, 200000.0): 93.534, (False, 500000.0): 225.825,
        })
        self.assertEqual(c["tolerance"]["relative"], 0.25)
        self.assertEqual(sorted({p["source_line"] for p in c["points"]}), [4852, 4853])
        self.assertIn("E 42/21/20", c["points"][0]["geometry"])
        self.assertIn("8 foil turns x 1 parallel", c["points"][0]["geometry"])

    def test_e42_foil_second_foil(self):
        c = self.cases["mkf_foil_e42_second_foil_vs_omfem"]
        got = {(p["gapped"], p["frequency_hz"]): p["r_ac_over_r_dc"] for p in c["points"]}
        self.assertEqual(got, {
            (True, 50000.0): 104.77, (True, 200000.0): 105.25, (True, 500000.0): 171.64,
            (False, 50000.0): 5.29, (False, 200000.0): 7.68, (False, 500000.0): 11.54,
        })
        self.assertTrue(all(p["foil_index_from_column"] == 1 for p in c["points"]))
        self.assertEqual(sorted({p["source_line"] for p in c["points"]}), [4873, 4874])

    def test_e42_foil_ungapped_every_foil(self):
        c = self.cases["mkf_foil_e42_ungapped_every_foil_vs_omfem"]
        self.assertEqual(c["n_points"], 24)
        by_freq = {}
        for p in c["points"]:
            by_freq.setdefault(p["frequency_hz"], {})[p["foil_index_from_column"]] = p["r_ac_over_r_dc"]
        self.assertEqual(by_freq[50000.0], {0: 22.512, 1: 5.292, 2: 2.921, 3: 2.586, 4: 2.721, 5: 3.146, 6: 3.935, 7: 5.351})
        self.assertEqual(by_freq[200000.0], {0: 93.529, 1: 7.686, 2: 4.205, 3: 4.215, 4: 5.548, 5: 8.234, 6: 12.986, 7: 22.943})
        self.assertEqual(by_freq[500000.0], {0: 225.809, 1: 11.532, 2: 5.948, 3: 6.273, 4: 11.535, 5: 21.739, 6: 37.327, 7: 67.558})
        self.assertTrue(all(p["gapped"] is False for p in c["points"]))
        self.assertEqual(sorted({p["source_line"] for p in c["points"]}), [4893, 4894, 4895])
        self.assertEqual(c["tolerance"]["relative"], 0.3)

    def test_e42_ref2_comment_pin_is_flagged_as_comment_only(self):
        c = self.cases["mkf_foil_e42_stack_200khz_ref2_comment"]
        self.assertEqual(c["n_points"], 2)
        got = {p["quantity"]: p["r_ac_over_r_dc"] for p in c["points"]}
        self.assertEqual(got, {"per_foil_gap_side": 1970.5, "per_foil_outermost": 1.28})
        for p in c["points"]:
            self.assertEqual(p["frequency_hz"], 200000.0)
            self.assertEqual(p["source_kind"], "test_comment_pin")
            self.assertEqual(p["source_line"], 4802)
            self.assertIn("supersedes", p["note"])
            self.assertIn("do not mix", p["note"])


class TestMasExamples(unittest.TestCase):
    WRAPPER_SCHEMA = "pmdos-external-provenance-wrapper-v013"
    # SHA-256 of the raw upstream downloads (verifiable by re-fetching the pinned raw URL).
    UPSTREAM_SHA256 = {
        "mas_examples/foil_0.02_0.0001.json": ("dd17ae49e4ce536154caa97772be5714e3a00b4c69aa7354d01dd00f80e4a18e", 451, "samples/magnetic/wire/foil/foil_0.02_0.0001.json"),
        "mas_examples/planar_wire_schema.json": ("c94189d554e66c5bd2aad78c5ec9a5660d643599dce33673e858c5ce04611974", 1574, "schemas/magnetic/wire/planar.json"),
        "mas_examples/copper_wire_material.json": ("724cb0e5b2d4f74597562c8ebb719e3742038c7025427c4b8f6c7c0963a0481d", 780, "samples/magnetic/wire/material/copper.json"),
        "mas_examples/rectangular_0.0014_0.004.json": ("8067222599936ee3d7655c3c361263943e1f7c749bb44953098b0074112f4b94", 619, "samples/magnetic/wire/rectangular/rectangular_0.0014_0.004.json"),
    }

    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        cls.by_path = {row["path"]: row for row in cls.manifest["files"]}

    def _wrapper(self, rel: str) -> dict:
        return json.loads((EXT / rel).read_text(encoding="utf-8"))

    def _mas_entry(self, rel: str) -> dict:
        """Validate the provenance wrapper and return the unchanged upstream object (records[0])."""
        row = self.by_path[rel]
        wrapper = self._wrapper(rel)
        upstream_sha, upstream_bytes, source_path = self.UPSTREAM_SHA256[rel]
        self.assertEqual(row["license"], "Apache-2.0")
        self.assertEqual(row["commit"], MAS_COMMIT)
        self.assertEqual(row["source_repo"], "Power-Supply-Manufacturers-Association/MAS")
        self.assertEqual(row["source_path"], source_path)
        raw_url = f"https://raw.githubusercontent.com/Power-Supply-Manufacturers-Association/MAS/{MAS_COMMIT}/{source_path}"
        blob_url = f"https://github.com/Power-Supply-Manufacturers-Association/MAS/blob/{MAS_COMMIT}/{source_path}"
        # Manifest row: wrapper hash/size plus upstream provenance fields.
        self.assertEqual(row["packaging"], self.WRAPPER_SCHEMA)
        self.assertEqual(row["source_url"], raw_url)
        self.assertEqual(row["upstream_url"], blob_url)
        self.assertEqual(row["upstream_sha256"], upstream_sha)
        self.assertEqual(row["upstream_bytes"], upstream_bytes)
        self.assertEqual(row["wrapper_records_path"], "records[0]")
        self.assertEqual(row["sha256"], _sha256(EXT / rel))
        # Wrapper top-level provenance (what datasets/SCHEMA.md requires on the record).
        self.assertEqual(wrapper["schema_version"], self.WRAPPER_SCHEMA)
        self.assertEqual(wrapper["source_repo"], "Power-Supply-Manufacturers-Association/MAS")
        self.assertEqual(wrapper["source_url"], raw_url)
        self.assertEqual(wrapper["upstream_url"], blob_url)
        self.assertEqual(wrapper["source_path"], source_path)
        self.assertEqual(wrapper["commit"], MAS_COMMIT)
        self.assertEqual(wrapper["license"], "Apache-2.0")
        self.assertEqual(wrapper["license_file"], "licenses/MAS-LICENSE.md")
        self.assertEqual(wrapper["source_type"], "external_reference_sample")
        self.assertRegex(wrapper["retrieved_at"], ISO_UTC)
        self.assertEqual(wrapper["status"], "UNVERIFIED")
        self.assertTrue(wrapper["usage"].strip())
        self.assertIn("provenance wrapper", wrapper["wrapper_note"].lower())
        self.assertEqual(wrapper["upstream_sha256"], upstream_sha)
        self.assertEqual(wrapper["upstream_bytes"], upstream_bytes)
        self.assertEqual(wrapper["upstream_sha256"], row["upstream_sha256"])
        self.assertEqual(wrapper["upstream_bytes"], row["upstream_bytes"])
        # The upstream JSON object is preserved unchanged as the single element of records.
        self.assertIsInstance(wrapper["records"], list)
        self.assertEqual(len(wrapper["records"]), 1)
        upstream = wrapper["records"][0]
        self.assertIsInstance(upstream, dict)
        canonical = json.dumps(upstream, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.assertEqual(hashlib.sha256(canonical).hexdigest(), wrapper["upstream_canonical_sha256"])
        self.assertEqual(wrapper["upstream_canonical_sha256"], row["upstream_canonical_sha256"])
        # No outputs snapshot sneaked in; only provenance keys live outside records.
        self.assertEqual(
            set(wrapper) - {"records"},
            {
                "schema_version", "wrapper_note", "source_repo", "source_url", "upstream_url", "source_path",
                "commit", "license", "license_file", "usage", "source_type", "retrieved_at",
                "upstream_bytes", "upstream_sha256", "upstream_canonical_sha256", "status",
            },
        )
        return upstream

    def test_all_four_mas_wrappers_validate_and_preserve_payload(self):
        for rel in self.UPSTREAM_SHA256:
            with self.subTest(rel=rel):
                upstream = self._mas_entry(rel)
                self.assertNotIn("outputs", upstream)

    def test_foil_wire_sample(self):
        j = self._mas_entry("mas_examples/foil_0.02_0.0001.json")
        self.assertEqual(j["type"], "foil")
        self.assertEqual(j["material"], "copper")
        self.assertEqual(j["conductingHeight"]["nominal"], 0.02)
        self.assertEqual(j["conductingWidth"]["nominal"], 0.0001)
        self.assertEqual(j["outerHeight"]["nominal"], 0.02)
        self.assertEqual(j["outerWidth"]["nominal"], 0.0001)
        self.assertEqual(j["coating"]["type"], "bare")

    def test_planar_wire_schema(self):
        j = self._mas_entry("mas_examples/planar_wire_schema.json")
        text = json.dumps(j)
        self.assertIn("planar", text)
        self.assertIn("conductingHeight", json.dumps(j.get("required", [])))
        self.assertIn("conductingWidth", text)
        # It is a schema (has properties), not an instance sample.
        self.assertIn("properties", j)
        self.assertNotIn("type", j.get("properties", {}))

    def test_copper_material_sample(self):
        j = self._mas_entry("mas_examples/copper_wire_material.json")
        self.assertEqual(j["name"], "copper")
        self.assertEqual(j["resistivity"]["referenceValue"], 1.678e-08)
        self.assertEqual(j["resistivity"]["referenceTemperature"], 20.0)
        self.assertEqual(j["resistivity"]["temperatureCoefficient"], 0.004041)
        self.assertEqual(j["permeability"], 0.999994)
        # Documented mismatch with PM-DOS built-in constants (must not be silently replaced).
        self.assertNotEqual(j["resistivity"]["referenceValue"], 1.724e-8)

    def test_rectangular_wire_sample(self):
        j = self._mas_entry("mas_examples/rectangular_0.0014_0.004.json")
        self.assertEqual(j["type"], "rectangular")
        self.assertEqual(j["conductingHeight"]["nominal"], 0.004)
        self.assertEqual(j["conductingWidth"]["nominal"], 0.0014)

    def test_readme_documents_sources_limits_and_omissions(self):
        readme = (EXT / "README.md").read_text(encoding="utf-8")
        self.assertEqual(self.by_path["README.md"]["sha256"], _sha256(EXT / "README.md"))
        for needle in (
            MKF_COMMIT,
            MAS_COMMIT,
            "GPL",
            "FBW-open",
            "09_planar_xfmr_er2510_3c94.json",
            "snapshot",
            "ABT #2384",
            "1.678e-8",
            "1.724e-8",
            "manifest_v013.json",
            "harvest_github_numeric_data.py",
            "provenance 包装",
            "records[0]",
            "upstream_canonical_sha256",
            "validate_datasets.py",
            "unsupported_file_type",
            "posix_user_path",
        ):
            self.assertIn(needle, readme, f"README missing {needle!r}")
        self.assertIn("不是 PM-DOS 的求解结果", readme)
        # No accidental claim of solver execution.
        self.assertNotIn("已运行 OMFEM", readme)


if __name__ == "__main__":
    unittest.main()
