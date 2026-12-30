"""Acceptance tests for PM-DOS Studio V1 literature hub (T15).

All tests are local, read-only and offline: they read the repository's
pre-exported literature/knowledge files and prior PM020 T18/T19 artifacts,
never call the network (socket is blocked in dedicated tests), and never
modify data files (hash before/after checks).  Hardware remains NOT_RELEASED.
"""

from __future__ import annotations

import ast
import copy
import csv
import hashlib
import json
import shutil
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from planarmag.studio import literature_hub as lh

ROOT = Path(lh.__file__).resolve().parents[3]
CATALOG_PATH = ROOT / "databases/literature/catalog.jsonl"
ENG_KNOWLEDGE_PATH = ROOT / "databases/knowledge/engineering_knowledge.jsonl"
EXTRACTIONS_PATH = ROOT / "databases/knowledge/literature_extractions.jsonl"
LIT_DIR = ROOT / "datasets/literature"
ZOTERO_SNIPPETS_PATH = LIT_DIR / "zotero_numeric_extracts_v013.jsonl"
OPENALEX_PATH = LIT_DIR / "openalex_planar_records_v013.jsonl"
EXTERNAL_DIR = ROOT / "datasets/external"
PLANAR3D_PATH = EXTERNAL_DIR / "planar3d_benchmarks_v015.json"
MKF_PATH = EXTERNAL_DIR / "mkf_winding_loss_reference_v013.json"
T18_DIR = ROOT / "artifacts/runs/PM020-OC20-20261229/tasks/T18"
T19_DIR = ROOT / "artifacts/runs/PM020-OC20-20261229/tasks/T19"
T18_CSV = T18_DIR / "shindo2025_via_resistance_4x2.csv"
T19_RESULT = T19_DIR / "result.json"
T19_FACTS = T19_DIR / "paper_facts.csv"
MATRIX6K_DIR = ROOT / "artifacts/experiments/PM020-20261229-01a2c024/matrix6k"
DIFFERENCE_CSV = MATRIX6K_DIR / "difference.csv"

MODULE_PATH = Path(lh.__file__)


def read_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if text:
                rows.append(json.loads(text))
    return rows


def read_json(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def json_roundtrip(obj) -> str:
    text = json.dumps(obj, ensure_ascii=False, allow_nan=False)
    json.loads(text)
    return text


def data_snapshot() -> dict[str, object]:
    """Hash all relevant data files and list directory contents."""
    files: list[Path] = [
        CATALOG_PATH,
        ENG_KNOWLEDGE_PATH,
        EXTRACTIONS_PATH,
        ZOTERO_SNIPPETS_PATH,
        OPENALEX_PATH,
        PLANAR3D_PATH,
        MKF_PATH,
        DIFFERENCE_CSV,
        MATRIX6K_DIR / "recalculation.json",
    ]
    for pattern in (
        "curated_benchmark_points_v*.jsonl",
        "oa_benchmark_extracts_v*.jsonl",
        "oa_case_extracts_v*.jsonl",
    ):
        files.extend(sorted(LIT_DIR.glob(pattern)))
    for directory in (T18_DIR, T19_DIR):
        if directory.is_dir():
            files.extend(sorted(p for p in directory.iterdir() if p.is_file()))
    hashes = {}
    for path in sorted(set(files)):
        if path.is_file():
            hashes[path.relative_to(ROOT).as_posix()] = sha256(path)
    listings = {}
    for directory in (ROOT / "databases", LIT_DIR, EXTERNAL_DIR, T18_DIR, T19_DIR, MATRIX6K_DIR):
        if directory.is_dir():
            listings[directory.relative_to(ROOT).as_posix()] = sorted(
                p.relative_to(directory).as_posix() for p in directory.rglob("*") if p.is_file()
            )
    return {"hashes": hashes, "listings": listings}


def block_socket():
    original_socket = socket.socket
    original_create = socket.create_connection

    def _blocked(*args, **kwargs):
        raise AssertionError("network access attempted")

    socket.socket = _blocked  # type: ignore[assignment]
    socket.create_connection = _blocked  # type: ignore[assignment]
    return original_socket, original_create


def restore_socket(original_socket, original_create) -> None:
    socket.socket = original_socket  # type: ignore[assignment]
    socket.create_connection = original_create  # type: ignore[assignment]


class StatsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.stats = lh.library_stats()

    def test_counts_match_real_files_independently(self) -> None:
        stats = self.stats
        catalog_rows = read_jsonl(CATALOG_PATH)
        catalog_fulltext = sum(1 for r in catalog_rows if r.get("fulltext_available"))
        self.assertEqual(stats["catalog"]["records"], len(catalog_rows))
        self.assertEqual(stats["catalog"]["records"], 104)
        self.assertEqual(stats["catalog"]["fulltext_available"], catalog_fulltext)
        self.assertEqual(stats["catalog"]["metadata_or_abstract_only"], len(catalog_rows) - catalog_fulltext)

        curated_paths = sorted(LIT_DIR.glob("curated_benchmark_points_v*.jsonl"))
        curated_rows = []
        for path in curated_paths:
            curated_rows.extend(read_jsonl(path))
        self.assertEqual(stats["curated_benchmarks"]["files_found"], len(curated_paths))
        self.assertEqual(stats["curated_benchmarks"]["files_found"], 5)
        self.assertEqual(stats["curated_benchmarks"]["records"], len(curated_rows))
        self.assertEqual(stats["curated_benchmarks"]["records"], 50)
        self.assertEqual(
            stats["curated_benchmarks"]["unique_case_ids"],
            len({r["case_id"] for r in curated_rows}),
        )
        self.assertEqual(stats["curated_benchmarks"]["by_status"], {"CURATED_NOT_REPRODUCED": 50})

        oa_paths = sorted(LIT_DIR.glob("oa_benchmark_extracts_v*.jsonl")) + sorted(
            LIT_DIR.glob("oa_case_extracts_v*.jsonl")
        )
        oa_rows = sum(len(read_jsonl(p)) for p in oa_paths)
        self.assertEqual(stats["oa_snippets"]["files_found"], len(oa_paths))
        self.assertEqual(stats["oa_snippets"]["files_found"], 4)
        self.assertEqual(stats["oa_snippets"]["records"], oa_rows)
        self.assertEqual(stats["oa_snippets"]["records"], 184)
        self.assertEqual(stats["oa_snippets"]["unique_record_ids"], 184)

        planar3d = read_json(PLANAR3D_PATH)
        mkf = read_json(MKF_PATH)
        self.assertEqual(stats["external"]["planar3d_cases"], len(planar3d["cases"]))
        self.assertEqual(stats["external"]["mkf_cases"], len(mkf["cases"]))
        self.assertEqual(stats["external"]["records"], len(planar3d["cases"]) + len(mkf["cases"]))
        self.assertEqual(stats["external"]["records"], 125)
        self.assertEqual(stats["external"]["source_count"], len(stats["external"]["sources"]))
        self.assertEqual(stats["external"]["source_count"], 5)

        eng_rows = read_jsonl(ENG_KNOWLEDGE_PATH)
        ext_rows = read_jsonl(EXTRACTIONS_PATH)
        self.assertEqual(stats["knowledge"]["files_found"], 2)
        self.assertEqual(stats["knowledge"]["engineering_knowledge"]["records"], len(eng_rows))
        self.assertEqual(stats["knowledge"]["engineering_knowledge"]["records"], 14)
        self.assertEqual(stats["knowledge"]["literature_extractions"]["records"], len(ext_rows))
        self.assertEqual(stats["knowledge"]["literature_extractions"]["records"], 10)
        self.assertEqual(stats["knowledge"]["records"], len(eng_rows) + len(ext_rows))

        self.assertEqual(stats["other_literature"]["zotero_numeric_snippets"]["records"], len(read_jsonl(ZOTERO_SNIPPETS_PATH)))
        self.assertEqual(stats["other_literature"]["zotero_numeric_snippets"]["records"], 496)
        self.assertEqual(stats["other_literature"]["openalex_planar_records"]["records"], len(read_jsonl(OPENALEX_PATH)))
        self.assertEqual(stats["other_literature"]["openalex_planar_records"]["records"], 108)

        expected_total = len(catalog_rows) + len(curated_rows) + oa_rows + len(planar3d["cases"]) + len(mkf["cases"]) + len(eng_rows) + len(ext_rows) + 496 + 108 + 2
        self.assertEqual(stats["total_local_records"], expected_total)
        self.assertEqual(stats["total_local_records"], 1093)
        self.assertEqual(stats["sources"]["files_found"], 16)
        self.assertEqual(stats["sources"]["files_missing"], [])
        self.assertEqual(stats["sources"]["source_kind_count"], 10)
        self.assertEqual(sum(stats["sources"]["records_by_source_kind"].values()), stats["total_local_records"])

    def test_evidence_hierarchy_and_flags(self) -> None:
        stats = self.stats
        self.assertTrue(stats["ok"])
        self.assertEqual(stats["hardware_status"], "NOT_RELEASED")
        self.assertFalse(stats["network_used"])
        self.assertTrue(stats["read_only"])
        hierarchy = stats["evidence_hierarchy"]
        for key in ("abstract", "fulltext_verified", "paper_simulation", "paper_experiment", "self_inferred"):
            self.assertIn(key, hierarchy)
            self.assertGreater(hierarchy[key]["count"], 0)
            self.assertTrue(hierarchy[key]["label_zh"])
            self.assertTrue(hierarchy[key]["definition"])
            self.assertEqual(hierarchy[key]["count"], sum(hierarchy[key]["components"].values()))
        self.assertEqual(sum(v["count"] for v in hierarchy.values()), stats["total_local_records"])
        self.assertEqual(stats["evidence_hierarchy_total"], stats["total_local_records"])
        self.assertEqual(hierarchy["unverified_snippets"]["count"], 184 + 496)
        self.assertEqual(hierarchy["external_references"]["count"], 125)
        self.assertEqual(hierarchy["catalog_fulltext_available"]["count"], 99)
        self.assertEqual(hierarchy["abstract"]["count"], 5 + 108 + 1)
        json_roundtrip(stats)

    def test_priority_author_coverage_and_gaps(self) -> None:
        stats = self.stats
        coverage = stats["priority_author_coverage"]
        self.assertEqual(coverage["Ziwei Ouyang"]["paper_count"], 13)
        self.assertEqual(coverage["Qiang Li"]["paper_count"], 3)
        self.assertEqual(coverage["David J. Perreault"]["paper_count"], 3)
        self.assertEqual(coverage["Kazuhiro Umetani"]["paper_count"], 1)
        self.assertEqual(coverage["Pranav Raj Prakash"]["paper_count"], 4)
        self.assertEqual(coverage["Haruki Shindo"]["paper_count"], 1)
        self.assertEqual(coverage["Charles R. Sullivan"]["paper_count"], 4)
        self.assertEqual(coverage["Fred C. Lee"]["paper_count"], 0)
        self.assertFalse(coverage["Fred C. Lee"]["local_records"])
        self.assertIn("count=0", coverage["Fred C. Lee"]["coverage_note"])
        self.assertTrue(coverage["Ziwei Ouyang"]["local_records"])

        gaps = {g["gap_id"]: g for g in stats["known_gaps"]}
        for gap_id in (
            "CATALOG_STALE_SHINDO2025",
            "SHINDO_D1_0_ADDITIONAL_DERIVED_ESTIMATE",
            "PRAKASH_6KW_REPRODUCTION_UNVERIFIED",
            "PRAKASH_LR_SOURCE_CONFLICT_70_VS_85NH",
            "PRAKASH_LM_DUAL_SCOPE",
            "CURATED_POINTS_NOT_REPRODUCED",
            "NO_LIVE_NETWORK_RETRIEVAL",
            "NO_LIVE_ZOTERO_DATABASE_ACCESS",
        ):
            self.assertIn(gap_id, gaps)
        if (T18_DIR / "result.json").is_file():
            self.assertIn("N8SJGXY8", gaps["CATALOG_STALE_SHINDO2025"]["detail"])
            self.assertEqual(gaps["CATALOG_STALE_SHINDO2025"]["status"], "OPEN_READ_ONLY_CATALOG_NOT_MODIFIED")
        self.assertEqual(gaps["PRAKASH_6KW_REPRODUCTION_UNVERIFIED"]["status"], "UNVERIFIED")
        self.assertEqual(gaps["CURATED_POINTS_NOT_REPRODUCED"]["status"], "CURATED_NOT_REPRODUCED")
        self.assertIn("NOT_IMPLEMENTED", gaps["NO_LIVE_NETWORK_RETRIEVAL"]["status"])


class SearchTests(unittest.TestCase):
    def test_keyword_search_returns_sources_fields_and_status(self) -> None:
        result = lh.search_literature("Shindo via placement")
        self.assertTrue(result["ok"])
        self.assertFalse(result["network_used"])
        self.assertEqual(result["hardware_status"], "NOT_RELEASED")
        self.assertGreater(result["count"], 0)
        ids = [r["record_id"] for r in result["results"]]
        self.assertIn("zot-ZEWY43E9", ids)
        self.assertIn("benchmark:shindo2025_via_placement_4x2", ids)
        # ranking: score descending, then source tier
        keys = [(-r["score"], r["source_tier"], r["source_kind"], r["record_id"]) for r in result["results"]]
        self.assertEqual(keys, sorted(keys))
        for item in result["results"]:
            for field in (
                "record_id",
                "title",
                "authors",
                "year",
                "doi",
                "source_kind",
                "source_path",
                "source_tier",
                "evidence_type",
                "verification_status",
                "status",
                "matched_fields",
                "score",
            ):
                self.assertIn(field, item)
            self.assertTrue(item["matched_fields"])
            self.assertTrue(item["source_path"])
        json_roundtrip(result)

    def test_doi_search_is_case_insensitive(self) -> None:
        for query in (
            "10.1109/APEC51134.2026.11517167",
            "10.1109/apec51134.2026.11517167",
            "doi:10.1109/APEC51134.2026.11517167",
        ):
            result = lh.search_literature(query, {"limit": 30})
            ids = [r["record_id"] for r in result["results"]]
            self.assertIn("zot-YY66EZPY", ids)
            self.assertIn("prakash2026_planar_secondary_winding_loss_simulated_12p2w", ids)
            self.assertIn("benchmark:prakash2026_6kw_800v50v", ids)
            self.assertTrue(any("doi" in r["matched_fields"] for r in result["results"]))
        # curated DOI that resolves to catalog + curated + extraction/knowledge
        result = lh.search_literature("10.3390/electronics15102032")
        kinds = {r["source_kind"] for r in result["results"]}
        self.assertIn("catalog", kinds)
        self.assertIn("curated_benchmark", kinds)

    def test_author_filter_case_insensitive_and_enriched_curated(self) -> None:
        result = lh.search_literature("transformer", {"author": "ziwei ouyang", "limit": 50})
        self.assertGreater(result["count"], 0)
        for item in result["results"]:
            self.assertTrue(any("ziwei ouyang" in a.casefold() for a in item["authors"]), item["record_id"])
        kinds = {r["source_kind"] for r in result["results"]}
        self.assertIn("catalog", kinds)
        self.assertIn("curated_benchmark", kinds)

        result = lh.search_literature("via", {"author": "Kazuhiro Umetani", "limit": 20})
        ids = [r["record_id"] for r in result["results"]]
        self.assertIn("zot-ZEWY43E9", ids)
        self.assertIn("benchmark:shindo2025_via_placement_4x2", ids)

        missing = lh.search_literature("planar transformer", {"author": "Fred C. Lee"})
        self.assertEqual(missing["count"], 0)
        self.assertIn("no_matches_for_query_and_filters", missing["warnings"])

    def test_year_evidence_fulltext_source_filters_and_limit(self) -> None:
        result = lh.search_literature("planar", {"year_from": 2025, "year_to": 2026, "limit": 100})
        self.assertGreater(result["count"], 0)
        self.assertTrue(all(r["year"] in (2025, 2026) for r in result["results"]))

        result = lh.search_literature("loss", {"evidence_type": "PAPER_SIMULATION", "limit": 100})
        self.assertGreater(result["count"], 0)
        self.assertTrue(all(r["evidence_type"] == "PAPER_SIMULATION" for r in result["results"]))

        result = lh.search_literature("planar", {"has_fulltext": True, "limit": 100})
        self.assertGreater(result["count"], 0)
        self.assertTrue(all(r["fulltext_available"] is True for r in result["results"]))

        result = lh.search_literature("planar", {"has_fulltext": False, "source_kind": "curated", "limit": 100})
        self.assertGreater(result["count"], 0)
        self.assertTrue(all(r["source_kind"] == "curated_benchmark" for r in result["results"]))
        self.assertTrue(all(r["fulltext_available"] is False for r in result["results"]))

        result = lh.search_literature("transformer", {"limit": 3})
        self.assertEqual(result["count"], 3)
        self.assertGreater(result["total_matches"], 3)
        self.assertTrue(result["truncated"])

        combined = lh.search_literature(
            "loss",
            {
                "author": "Qiang Li",
                "year_from": 2025,
                "evidence_type": "PAPER_SIMULATION",
                "source_kind": ["curated_benchmark"],
                "limit": 10,
            },
        )
        self.assertEqual(combined["count"], 1)
        self.assertEqual(combined["results"][0]["record_id"], "prakash2026_planar_secondary_winding_loss_simulated_12p2w")

    def test_no_hits_and_empty_query(self) -> None:
        for query in ("zzzz-no-such-topic-qwerty", "unobtainium-quantum-flux"):
            result = lh.search_literature(query)
            self.assertEqual(result["count"], 0)
            self.assertEqual(result["results"], [])
            self.assertIn("no_matches_for_query_and_filters", result["warnings"])
            json_roundtrip(result)
        for query in ("", "   "):
            result = lh.search_literature(query)
            self.assertEqual(result["count"], 0)
            self.assertIn("empty_query", result["warnings"])

    def test_invalid_filters_and_queries_do_not_crash(self) -> None:
        result = lh.search_literature("planar", "not-a-dict")  # type: ignore[arg-type]
        self.assertTrue(result["ok"])
        self.assertGreater(result["count"], 0)
        self.assertIn("invalid_filters:expected_dict", result["warnings"])
        json_roundtrip(result)

        bad_filters = {
            "author": 123,
            "year_from": "abc",
            "year_to": None,
            "limit": -5,
            "has_fulltext": "maybe",
            "source_kind": 5,
            "evidence_type": 99,
            "bogus": True,
        }
        result = lh.search_literature("planar", bad_filters)
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 1)  # limit clamped to 1
        warnings = " ".join(result["warnings"])
        self.assertIn("unknown_filter:bogus", warnings)
        self.assertIn("invalid_filter:author", warnings)
        self.assertIn("invalid_filter:year_from", warnings)
        self.assertIn("invalid_filter:has_fulltext", warnings)
        self.assertIn("limit_clamped_to_1", warnings)
        json_roundtrip(result)

        for bad_query in (None, 123, ["planar"]):
            result = lh.search_literature(bad_query)  # type: ignore[arg-type]
            self.assertTrue(result["ok"])
            self.assertEqual(result["count"], 0)
            self.assertIn("invalid_query_type:expected_string", result["warnings"])

        reversed_range = lh.search_literature("planar", {"year_from": 2026, "year_to": 2020})
        self.assertEqual(reversed_range["count"], 0)
        self.assertIn("invalid_year_range:year_from_gt_year_to", reversed_range["warnings"])
        json_roundtrip(reversed_range)

        unknown_kind = lh.search_literature("planar", {"source_kind": "does_not_exist"})
        self.assertEqual(unknown_kind["count"], 0)
        self.assertTrue(any("unknown_source_kind" in w for w in unknown_kind["warnings"]))

        json_roundtrip(lh.search_literature("planar", {"year_from": "2025", "year_to": 2025, "limit": "x"}))
        json_roundtrip(lh.search_literature("planar", {"author": ["Ziwei Ouyang", "Qiang Li"], "limit": 5}))


class AuthorTests(unittest.TestCase):
    def test_list_authors_aggregation(self) -> None:
        listing = lh.list_authors(15)
        self.assertTrue(listing["ok"])
        self.assertEqual(listing["top"], 15)
        self.assertEqual(len(listing["authors"]), 15)
        self.assertGreater(listing["author_count"], 100)
        counts = [a["paper_count"] for a in listing["authors"]]
        self.assertEqual(counts, sorted(counts, reverse=True))
        names = [a["name"] for a in listing["authors"]]
        self.assertIn("Ziwei Ouyang", names)
        top = listing["authors"][0]
        self.assertEqual(top["name"], "Ziwei Ouyang")
        self.assertEqual(top["paper_count"], 13)
        self.assertTrue(top["topics"])
        self.assertIn("catalog", top["sources"])
        coverage = listing["priority_author_coverage"]
        self.assertEqual(coverage["Fred C. Lee"]["paper_count"], 0)
        self.assertIn("count=0", coverage["Fred C. Lee"]["coverage_note"])
        self.assertIn("local-only", listing["coverage_note"].lower())
        json_roundtrip(listing)

        for bad_top in (0, -3, "ten", None, True, 1000):
            res = lh.list_authors(bad_top)  # type: ignore[arg-type]
            self.assertTrue(res["ok"])
            self.assertGreaterEqual(len(res["authors"]), 1)
            json_roundtrip(res)

    def test_author_profile_present_partial_and_missing(self) -> None:
        profile = lh.author_profile("Ziwei Ouyang")
        self.assertTrue(profile["found"])
        self.assertEqual(profile["match_type"], "exact")
        self.assertEqual(profile["count"], 13)
        self.assertEqual(profile["paper_count"], 13)
        self.assertEqual(len(profile["papers"]), 13)
        self.assertGreaterEqual(profile["curated_benchmark_points"], 1)
        self.assertIn("planar_transformer", profile["topics"])
        self.assertIn("catalog", profile["sources"])
        json_roundtrip(profile)

        qiang = lh.author_profile("qiang li")
        self.assertTrue(qiang["found"])
        self.assertEqual(qiang["count"], 3)
        self.assertIn("prakash2026_planar_secondary_winding_loss_simulated_12p2w",
                      [c["case_id"] for c in qiang["curated_points"]])

        umetani = lh.author_profile("Kazuhiro Umetani")
        self.assertEqual(umetani["count"], 1)
        self.assertEqual(umetani["papers"][0]["record_id"], "zot-ZEWY43E9")
        self.assertIn("shindo2025_via_placement_4x2", umetani["papers"][0]["benchmark_refs"])

        partial = lh.author_profile("Ouyang")
        self.assertTrue(partial["found"])
        self.assertEqual(partial["match_type"], "partial")
        self.assertEqual(partial["count"], 13)
        self.assertEqual(partial["matched_names"], ["Ziwei Ouyang"])

    def test_missing_author_is_graceful_and_not_fabricated(self) -> None:
        for name in ("Fred C. Lee", "Ada Lovelace", "No Such Author"):
            profile = lh.author_profile(name)
            self.assertTrue(profile["ok"])
            self.assertFalse(profile["found"])
            self.assertEqual(profile["count"], 0)
            self.assertEqual(profile["paper_count"], 0)
            self.assertEqual(profile["papers"], [])
            self.assertEqual(profile["curated_points"], [])
            self.assertIn("count=0", profile["coverage_note"])
            self.assertIn("not evidence of absence", profile["coverage_note"])
            self.assertIn("author_not_in_local_records", profile["warnings"])
            json_roundtrip(profile)

        for bad in ("", "   ", None, 123, ["Ouyang"]):
            profile = lh.author_profile(bad)  # type: ignore[arg-type]
            self.assertTrue(profile["ok"])
            self.assertFalse(profile["found"])
            self.assertEqual(profile["count"], 0)
            self.assertEqual(profile["papers"], [])
            json_roundtrip(profile)


class GetPaperTests(unittest.TestCase):
    def test_shindo_stale_catalog_and_verified_attachment(self) -> None:
        results = [
            lh.get_paper("10.1109/intelec63987.2025.11214764"),
            lh.get_paper("ZEWY43E9"),
            lh.get_paper("zot-ZEWY43E9"),
        ]
        expected_sha = None
        if (T18_DIR / "result.json").is_file():
            expected_sha = read_json(T18_DIR / "result.json")["availability"]["original_pdf"]["sha256"]
        for match_by, paper in zip(("doi", "zotero_key", "record_id"), results):
            self.assertTrue(paper["found"])
            self.assertEqual(paper["match_by"], match_by)
            self.assertEqual(paper["record_id"], "zot-ZEWY43E9")
            self.assertEqual(paper["record_type"], "catalog_paper")
            self.assertEqual(paper["hardware_status"], "NOT_RELEASED")
            self.assertFalse(paper["network_used"])
            self.assertFalse(paper["fulltext_copied"])
            if expected_sha is not None:
                self.assertTrue(paper["catalog_stale"]["is_stale"])
                self.assertFalse(paper["catalog_stale"]["catalog_modified"])
                att = [a for a in paper["attachments"] if a["attachment_key"] == "N8SJGXY8"]
                self.assertEqual(len(att), 1)
                self.assertEqual(att[0]["verified_sha256"], expected_sha)
                self.assertEqual(att[0]["read_only_path"], "<ZOTERO_DATA>/storage/N8SJGXY8/INTELEC2025_Shindo_Vias-Placement-Strategy.pdf")
                self.assertFalse(att[0]["copied_to_repo"])
                self.assertIn("shindo2025", paper["benchmark_pack_sections"])
            self.assertEqual(paper["reproduction_status"], "UNVERIFIED")
            text = json_roundtrip(paper)
            self.assertNotIn("D:\\\\文献", text)
            self.assertNotIn("D:\\文献", text)

    def test_prakash_attachment_curated_and_extraction_links(self) -> None:
        paper = lh.get_paper("10.1109/APEC51134.2026.11517167")
        self.assertTrue(paper["found"])
        self.assertEqual(paper["record_id"], "zot-YY66EZPY")
        self.assertEqual(paper["zotero_key"], "YY66EZPY")
        self.assertIn("prakash2026_6kw", paper["benchmark_pack_sections"])
        self.assertEqual(paper["reproduction_status"], "UNVERIFIED")
        att = [a for a in paper["attachments"] if a["attachment_key"] == "XLDNN8C7"]
        self.assertEqual(len(att), 1)
        if T19_RESULT.is_file():
            t19_paper = read_json(T19_RESULT)["paper"]
            self.assertEqual(att[0]["verified_sha256"], t19_paper["pdf_sha256"])
            self.assertEqual(att[0]["verified_size_bytes"], t19_paper["pdf_size_bytes"])
        self.assertTrue(att[0]["read_only_path"].startswith("<ZOTERO_DATA>/storage/XLDNN8C7/"))
        self.assertFalse(att[0]["copied_to_repo"])
        curated_ids = [b["case_id"] for b in paper["related_benchmarks"]]
        self.assertIn("prakash2026_planar_secondary_winding_loss_simulated_12p2w", curated_ids)
        related_ids = [r["record_id"] for r in paper["related_records"]]
        self.assertIn("local-prakash-li-800v-50v", related_ids)
        limitations = " ".join(paper["limitations"])
        self.assertIn("UNVERIFIED", limitations)
        self.assertIn("70 nH", limitations)
        json_roundtrip(paper)

    def test_curated_case_lookup_by_case_id(self) -> None:
        case_id = "prakash2026_planar_secondary_winding_loss_simulated_12p2w"
        paper = lh.get_paper(case_id)
        self.assertTrue(paper["found"])
        self.assertEqual(paper["record_type"], "curated_benchmark_point")
        self.assertEqual(paper["record_id"], case_id)
        self.assertEqual(paper["match_by"], "curated_case_id")
        self.assertEqual(paper["reproduction_status"], "CURATED_NOT_REPRODUCED")
        self.assertEqual(paper["source"]["status"], "CURATED_NOT_REPRODUCED")
        self.assertIn("curated_benchmark_points_v", paper["source"]["path"])
        self.assertEqual(paper["paper"]["record_id"], "zot-YY66EZPY")
        self.assertEqual(paper["value"], 12.2)
        self.assertEqual(paper["unit"], "W")
        self.assertTrue(paper["quote"])
        self.assertEqual(paper["topic"], "winding_loss")
        json_roundtrip(paper)

        doi_paper = lh.get_paper("10.1109/APEC51134.2026.11517167")
        self.assertIn(case_id, [b["case_id"] for b in doi_paper["related_benchmarks"]])

    def test_other_layers_and_curated_doi(self) -> None:
        paper = lh.get_paper("10.3390/electronics15102032")
        self.assertTrue(paper["found"])
        self.assertEqual(paper["record_id"], "zot-5UQXRZWP")
        curated_ids = [b["case_id"] for b in paper["related_benchmarks"]]
        self.assertIn("xie2026_planar_rac_optimized_1mhz", curated_ids)
        related = {(r["source_kind"], r["record_id"]) for r in paper["related_records"]}
        self.assertIn(("literature_extraction", "zot-5UQXRZWP"), related)
        self.assertIn(("engineering_knowledge", "K-LIT-XIE-001"), related)

        extraction = lh.get_paper("zot-u28zmyct")
        self.assertEqual(extraction["record_type"], "literature_extraction")
        self.assertEqual(extraction["record_id"], "zot-u28zmyct")

        knowledge = lh.get_paper("K-DOWELL-001")
        self.assertEqual(knowledge["record_type"], "engineering_knowledge")
        self.assertEqual(knowledge["evidence_type"], "THEORY")

        snippet = lh.get_paper("oa-v018-W7171980214-01")
        self.assertEqual(snippet["record_type"], "oa_benchmark_snippet")
        self.assertEqual(snippet["reproduction_status"], "NOT_CURATED_UNVERIFIED_SNIPPET")
        self.assertTrue(snippet["snippet"])

        openalex = lh.get_paper("W2609007429")
        self.assertEqual(openalex["record_type"], "openalex_metadata")
        self.assertEqual(openalex["record_id"], "openalex-W2609007429")

        external = lh.get_paper("mkf_planar_one_turn_fringing")
        self.assertEqual(external["record_type"], "external_benchmark")
        self.assertEqual(external["reproduction_status"], "UNVERIFIED_EXTERNAL_REFERENCE")

        for obj in (extraction, knowledge, snippet, openalex, external):
            json_roundtrip(obj)

    def test_not_found_and_invalid_inputs(self) -> None:
        for query in ("no-such-record-xyz", "10.9999/does.not.exist", "", "   ", None, 123):
            paper = lh.get_paper(query)  # type: ignore[arg-type]
            self.assertTrue(paper["ok"])
            self.assertFalse(paper["found"])
            self.assertEqual(paper["status"], "NOT_FOUND")
            self.assertTrue(paper["warnings"])
            json_roundtrip(paper)


class BenchmarkPackTests(unittest.TestCase):
    def test_shindo_table_matches_t18_csv(self) -> None:
        if not T18_CSV.is_file():
            self.skipTest("T18 CSV artifact missing")
        with T18_CSV.open("r", encoding="utf-8-sig", newline="") as handle:
            csv_rows = list(csv.DictReader(handle))
        pack = lh.get_benchmark_pack()
        self.assertTrue(pack["ok"])
        self.assertEqual(pack["hardware_status"], "NOT_RELEASED")
        self.assertFalse(pack["network_used"])
        self.assertEqual(pack["missing_sources"], [])
        self.assertEqual(pack["warnings"], [])

        shindo = pack["shindo2025"]
        self.assertEqual(shindo["source_status"], "READ_FROM_T18_ARTIFACTS")
        self.assertEqual(shindo["reproduction_status"], "UNVERIFIED")
        self.assertEqual(len(shindo["table_4x2"]), len(csv_rows))
        self.assertEqual(len(shindo["table_4x2"]), 8)
        self.assertEqual(shindo["ideal_reference_mohm"], 502.0)
        self.assertTrue(shindo["catalog_stale"])
        self.assertTrue(shindo["internal_consistency"]["d0_125_reported_additional_matches_total_minus_ideal"])
        self.assertTrue(shindo["internal_consistency"]["d1_0_additional_is_derived"])
        self.assertTrue(shindo["limitations"])

        by_key = {(r["placement"], r["spacing_mm"]): r for r in shindo["table_4x2"]}
        self.assertEqual(len(by_key), 8)
        for csv_row in csv_rows:
            key = (csv_row["placement"], float(csv_row["spacing_mm"]))
            row = by_key[key]
            self.assertEqual(row["prototype"], csv_row["prototype"])
            self.assertAlmostEqual(row["total_resistance_mohm"], float(csv_row["total_resistance_mohm"]))
            self.assertAlmostEqual(row["total_uncertainty_mohm"], float(csv_row["total_uncertainty_mohm"]))
            self.assertEqual(row["total_value_origin"], csv_row["total_value_origin"])
            self.assertEqual(row["ideal_reference_mohm"], 502.0)
            self.assertAlmostEqual(row["total_minus_ideal_mohm"], float(csv_row["total_minus_ideal_mohm"]))
            if csv_row["additional_resistance_reported_mohm"].strip():
                self.assertFalse(row["additional_is_derived_estimate"])
                self.assertAlmostEqual(row["additional_resistance_mohm"], float(csv_row["additional_resistance_reported_mohm"]))
                self.assertAlmostEqual(row["additional_reported_mohm"], float(csv_row["additional_resistance_reported_mohm"]))
            else:
                self.assertTrue(row["additional_is_derived_estimate"])
                self.assertIsNone(row["additional_reported_mohm"])
                expected = float(csv_row["total_minus_ideal_mohm"])
                self.assertAlmostEqual(row["additional_resistance_mohm"], expected)
                self.assertEqual(row["additional_origin"], "DERIVED_ESTIMATE_TOTAL_MINUS_IDEAL_502_MOHM")

        samples = {
            ("Placement1", 0.125): ("Prototype1", 642.0, 140.0, False),
            ("Placement1", 1.0): ("Prototype5", 602.0, 100.0, True),
            ("Placement2", 1.0): ("Prototype6", 594.0, 92.0, True),
            ("Placement3", 0.125): ("Prototype3", 615.0, 113.0, False),
            ("Placement4", 1.0): ("Prototype8", 589.0, 87.0, True),
        }
        for key, (proto, total, additional, derived) in samples.items():
            row = by_key[key]
            self.assertEqual(row["prototype"], proto)
            self.assertEqual(row["total_resistance_mohm"], total)
            self.assertEqual(row["additional_resistance_mohm"], additional)
            self.assertEqual(row["additional_is_derived_estimate"], derived)
        json_roundtrip(pack)

    def test_prakash_pack_matches_t19_and_curated(self) -> None:
        if not T19_RESULT.is_file():
            self.skipTest("T19 result artifact missing")
        t19 = read_json(T19_RESULT)
        pack = lh.get_benchmark_pack()
        prakash = pack["prakash2026_6kw"]
        self.assertEqual(prakash["source_status"], "READ_FROM_T19_ARTIFACTS")
        self.assertEqual(prakash["paper"]["title"], t19["paper"]["title"])
        self.assertEqual(prakash["paper"]["doi"], t19["paper"]["doi"])
        self.assertEqual(prakash["paper"]["authors"], t19["paper"]["authors"])
        self.assertEqual(prakash["paper"]["attachment_key"], t19["paper"]["attachment_key"])
        self.assertEqual(prakash["paper"]["pdf_sha256"], t19["paper"]["pdf_sha256"])

        spec = prakash["specification"]
        self.assertEqual(spec["input_voltage_v"], 800.0)
        self.assertEqual(spec["output_voltage_v"], 50.0)
        self.assertEqual(spec["rated_power_kw"], 6.0)
        self.assertEqual(spec["operating_frequency_khz"], 615.0)
        self.assertEqual(spec["power_density_w_per_in3"], 2070.0)

        induct = prakash["dual_scope_inductances"]
        self.assertEqual(induct["Lm"]["design_choice_uH"], 25.0)
        self.assertEqual(induct["Lm"]["measured_per_transformer_uH"], 13.0)
        self.assertEqual(induct["Lr"]["table_II_per_transformer_nH"], 70.0)
        self.assertEqual(induct["Lr"]["body_text_per_transformer_nH"], 85.0)
        self.assertTrue(induct["Lr"]["source_conflict"])
        self.assertAlmostEqual(induct["Lr"]["arithmetic_Ln_with_13uH_and_70nH"], 185.714286, places=5)
        self.assertAlmostEqual(induct["Lr"]["arithmetic_Ln_with_13uH_and_85nH"], 152.941176, places=5)

        losses = prakash["losses_at_100c_simulation"]
        self.assertEqual(losses["secondary_winding_loss_w"], 12.2)
        self.assertEqual(losses["sr_termination_loss_w"], 18.0)
        self.assertTrue(losses["sr_termination_approx"])
        self.assertEqual(losses["reproduction_status"], "UNVERIFIED")
        self.assertEqual(prakash["reproduction_status"], t19["benchmark_reproduction_status"])
        self.assertEqual(prakash["reproduction_status"], "UNVERIFIED")

        currents = prakash["figure12_layer_currents_a"]
        self.assertEqual([currents["S1"], currents["S2"], currents["S3"], currents["S4"]], [25.0, 27.0, 27.0, 25.0])
        self.assertAlmostEqual(currents["outer_layers_S1_S4_fraction"], 50.0 / 104.0, places=6)
        self.assertAlmostEqual(currents["outer_layers_S1_S4_fraction_pct"], 48.077, places=3)

        eff = prakash["measured_efficiency"]
        self.assertEqual(eff["peak_pct"], 98.75)
        self.assertEqual(eff["full_load_6kw_pct"], 97.8)
        self.assertEqual(eff["full_load_loss_w_derived"], 132.0)

        self.assertEqual(set(prakash["missing_items"].keys()), set(t19["missing_information_for_reproduction"].keys()))
        self.assertEqual(prakash["missing_items"], t19["missing_information_for_reproduction"])
        self.assertEqual(prakash["local_offline_recalculation"], t19["recalculated_offline"])
        self.assertEqual(prakash["source_conflicts"][0]["id"], "C1")
        self.assertEqual({c["id"] for c in prakash["source_conflicts"]}, {"C1", "C2", "C3", "C4"})

        cross = pack["curated_cross_reference"]
        self.assertIn("prakash2026_planar_secondary_winding_loss_simulated_12p2w", cross["prakash_12p2w_case_ids"])
        self.assertEqual(cross["prakash_curated_12p2w_value"], 12.2)
        self.assertEqual(cross["prakash_paper_fact_12p2w_value"], 12.2)
        self.assertTrue(cross["curated_12p2w_matches_paper_fact"])
        self.assertTrue(cross["matched_curated_points_for_papers"])

        for section in pack["sources"]["t18"] + pack["sources"]["t19"]:
            self.assertTrue(section["exists"], section["path"])
            self.assertEqual(section["sha256"], sha256(ROOT / section["path"]))
        json_roundtrip(pack)

    def test_pack_missing_artifacts_does_not_fabricate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Copy only a minimal two-record catalog (Shindo + Prakash metadata), no T18/T19/difference/curated.
            rows = [r for r in read_jsonl(CATALOG_PATH) if r.get("zotero_key") in ("ZEWY43E9", "YY66EZPY")]
            self.assertEqual(len(rows), 2)
            (root / "databases/literature").mkdir(parents=True)
            with (root / "databases/literature/catalog.jsonl").open("w", encoding="utf-8") as handle:
                for row in rows:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            hub = lh.LiteratureHub(root)
            pack = hub.get_benchmark_pack()
            self.assertTrue(pack["ok"])
            shindo = pack["shindo2025"]
            self.assertEqual(shindo["source_status"], "MISSING_T18_ARTIFACTS_PENDING_VERIFICATION")
            self.assertEqual(shindo["table_4x2"], [])
            self.assertIsNone(shindo["ideal_reference_mohm"])
            self.assertEqual(shindo["reproduction_status"], "UNVERIFIED")
            self.assertEqual(shindo["paper"]["doi"], "10.1109/intelec63987.2025.11214764")
            self.assertEqual(shindo["paper"]["title"], rows[0]["title"])

            prakash = pack["prakash2026_6kw"]
            self.assertEqual(prakash["source_status"], "MISSING_T19_ARTIFACTS_PENDING_VERIFICATION")
            self.assertIsNone(prakash["dual_scope_inductances"]["Lm"]["design_choice_uH"])
            self.assertIsNone(prakash["dual_scope_inductances"]["Lm"]["measured_per_transformer_uH"])
            self.assertIsNone(prakash["dual_scope_inductances"]["Lr"]["table_II_per_transformer_nH"])
            self.assertIsNone(prakash["dual_scope_inductances"]["Lr"]["body_text_per_transformer_nH"])
            self.assertIsNone(prakash["losses_at_100c_simulation"]["secondary_winding_loss_w"])
            self.assertIsNone(prakash["losses_at_100c_simulation"]["sr_termination_loss_w"])
            self.assertEqual(
                [prakash["figure12_layer_currents_a"][k] for k in ("S1", "S2", "S3", "S4")],
                [None, None, None, None],
            )
            self.assertIsNone(prakash["measured_efficiency"]["peak_pct"])
            self.assertIsNone(prakash["measured_efficiency"]["full_load_6kw_pct"])
            self.assertEqual(prakash["reproduction_status"], "UNVERIFIED")
            self.assertEqual(prakash["paper"]["doi"], "10.1109/APEC51134.2026.11517167")
            self.assertTrue(pack["missing_sources"])
            self.assertTrue(pack["warnings"])
            json_roundtrip(pack)
            # Catalog metadata is still available, but no benchmark facts/sections are fabricated.
            catalog_only = hub.get_paper("10.1109/APEC51134.2026.11517167")
            self.assertTrue(catalog_only["found"])
            self.assertEqual(catalog_only["record_id"], "zot-YY66EZPY")
            self.assertEqual(catalog_only["benchmark_pack_sections"], [])
            self.assertEqual(catalog_only["reproduction_status"], "NOT_REPRODUCED_LOCAL")
            self.assertEqual(catalog_only["related_benchmarks"], [])
            shindo_catalog_only = hub.get_paper("10.1109/intelec63987.2025.11214764")
            self.assertTrue(shindo_catalog_only["found"])
            self.assertEqual(shindo_catalog_only["benchmark_pack_sections"], [])
            self.assertIsNone(shindo_catalog_only["catalog_stale"])
            self.assertFalse(hub.get_paper("10.9999/not.in.catalog")["found"])

    def test_pack_fallback_from_difference_csv_when_t19_missing(self) -> None:
        if not DIFFERENCE_CSV.is_file():
            self.skipTest("matrix6k difference.csv missing")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [r for r in read_jsonl(CATALOG_PATH) if r.get("zotero_key") in ("ZEWY43E9", "YY66EZPY")]
            (root / "databases/literature").mkdir(parents=True)
            with (root / "databases/literature/catalog.jsonl").open("w", encoding="utf-8") as handle:
                for row in rows:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            target = root / "artifacts/experiments/PM020-20261229-01a2c024/matrix6k/difference.csv"
            target.parent.mkdir(parents=True)
            shutil.copyfile(DIFFERENCE_CSV, target)
            hub = lh.LiteratureHub(root)
            pack = hub.get_benchmark_pack()
            prakash = pack["prakash2026_6kw"]
            self.assertEqual(prakash["source_status"], "FALLBACK_FROM_MATRIX6K_DIFFERENCE_CSV_T19_ARTIFACTS_MISSING")
            induct = prakash["dual_scope_inductances"]
            self.assertEqual(induct["Lm"]["design_choice_uH"], 25.0)
            self.assertEqual(induct["Lm"]["measured_per_transformer_uH"], 13.0)
            self.assertEqual(induct["Lr"]["table_II_per_transformer_nH"], 70.0)
            self.assertEqual(induct["Lr"]["body_text_per_transformer_nH"], 85.0)
            self.assertTrue(induct["Lr"]["source_conflict"])
            self.assertEqual(prakash["losses_at_100c_simulation"]["secondary_winding_loss_w"], 12.2)
            self.assertEqual(prakash["losses_at_100c_simulation"]["sr_termination_loss_w"], 18.0)
            currents = prakash["figure12_layer_currents_a"]
            self.assertEqual([currents["S1"], currents["S2"], currents["S3"], currents["S4"]], [25.0, 27.0, 27.0, 25.0])
            self.assertEqual(prakash["measured_efficiency"]["peak_pct"], 98.75)
            self.assertEqual(prakash["measured_efficiency"]["full_load_6kw_pct"], 97.8)
            self.assertEqual(prakash["reproduction_status"], "UNVERIFIED")
            self.assertEqual(pack["shindo2025"]["table_4x2"], [])
            json_roundtrip(pack)


class QueryPlanTests(unittest.TestCase):
    DOMAINS = {
        "高频平面变压器": "high_frequency_planar_transformer",
        "PCB绕组": "pcb_winding",
        "磁集成": "magnetic_integration",
        "PCB过孔": "pcb_via",
        "端接损耗": "termination_loss",
        "磁芯损耗": "core_loss",
        "高频铜损": "high_frequency_copper_loss",
        "LLC": "llc",
        "AIDC": "aidc",
        "AI磁元件优化": "ai_magnetic_optimization",
    }

    def test_priority_domains_plan_only(self) -> None:
        neutral = lh.curate_query_plan("高频平面变压器")
        for topic, expected_key in self.DOMAINS.items():
            plan = lh.curate_query_plan(topic)
            self.assertTrue(plan["ok"])
            self.assertEqual(plan["matched_domain"], expected_key, topic)
            self.assertEqual(plan["status"], "PLAN_ONLY_NOT_EXECUTED")
            self.assertTrue(plan["plan_only"])
            self.assertFalse(plan["executed"])
            self.assertFalse(plan["network_used"])
            self.assertEqual(plan["external_queries_executed"], 0)
            self.assertEqual(plan["hardware_status"], "NOT_RELEASED")
            self.assertIn("no external database was queried", plan["notice"].lower())
            local = plan["local_search_plan"]
            self.assertTrue(local["keywords"])
            self.assertTrue(local["suggested_authors"])
            self.assertTrue(local["example_queries"])
            self.assertTrue(local["example_filters"])
            ext = plan["external_retrieval_plan"]
            self.assertTrue(ext["requires_authorization"])
            db_names = [d["name"] for d in ext["databases"]]
            for name in ("IEEE Xplore", "OpenAlex", "Crossref", "Semantic Scholar", "CNKI"):
                self.assertIn(name, db_names)
            self.assertTrue(all(d["status"] == "NOT_QUERIED" for d in ext["databases"]))
            self.assertTrue(ext["query_strings"])
            template = plan["evidence_extraction_template"]
            self.assertGreaterEqual(len(template["fields"]), 10)
            self.assertTrue(template["domain_specific_focus"])
            self.assertTrue(template["required_provenance"])
            self.assertTrue(template["verification_checks"])
            json_roundtrip(plan)
            self.assertEqual(plan["local_search_plan"], lh.curate_query_plan(topic)["local_search_plan"])
        self.assertNotEqual(neutral["matched_domain"], "generic")

    def test_plan_is_offline_and_does_not_claim_results(self) -> None:
        original_socket, original_create = block_socket()
        try:
            with mock.patch.object(lh.LiteratureHub, "search_literature", side_effect=AssertionError("must not search")):
                plan = lh.curate_query_plan("PCB过孔")
        finally:
            restore_socket(original_socket, original_create)
        self.assertTrue(plan["plan_only"])
        self.assertFalse(plan["network_used"])
        self.assertNotIn("results", plan)
        text = json.dumps(plan, ensure_ascii=False)
        self.assertNotIn("retrieved_count", text)
        json_roundtrip(plan)

    def test_generic_and_invalid_topics(self) -> None:
        generic = lh.curate_query_plan("some completely new topic xyz")
        self.assertEqual(generic["matched_domain"], "generic")
        self.assertEqual(generic["status"], "PLAN_ONLY_NOT_EXECUTED")
        self.assertEqual(generic["external_queries_executed"], 0)
        self.assertTrue(generic["local_search_plan"]["keywords"])
        self.assertTrue(generic["external_retrieval_plan"]["databases"])
        json_roundtrip(generic)
        for bad in ("", "   ", None, 123):
            plan = lh.curate_query_plan(bad)  # type: ignore[arg-type]
            self.assertTrue(plan["ok"])
            self.assertEqual(plan["status"], "PLAN_ONLY_NOT_EXECUTED")
            self.assertFalse(plan["network_used"])
            json_roundtrip(plan)


class ExportTests(unittest.TestCase):
    def test_export_jsonl_and_bibtex_to_temp(self) -> None:
        search = lh.search_literature("planar transformer loss", {"limit": 6})
        self.assertGreater(search["count"], 0)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            jsonl_target = tmp_path / "biblio.jsonl"
            res = lh.export_bibliography(search, jsonl_target)
            self.assertTrue(res["ok"])
            self.assertEqual(res["format"], "jsonl")
            self.assertEqual(res["entries"], search["count"])
            self.assertFalse(res["fulltext_copied"])
            self.assertEqual(res["hardware_status"], "NOT_RELEASED")
            json_roundtrip(res)
            lines = [json.loads(line) for line in jsonl_target.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(lines), search["count"])
            for entry in lines:
                self.assertIn("record_id", entry)
                self.assertIn("title", entry)
                for forbidden in ("abstract", "quote", "snippet", "conditions", "raw"):
                    self.assertNotIn(forbidden, entry)
            self.assertIn("transformer", jsonl_target.read_text(encoding="utf-8").lower())

            bib_target = tmp_path / "biblio.bib"
            bib_res = lh.export_bibliography(search["results"], bib_target)
            self.assertEqual(bib_res["format"], "bibtex")
            self.assertEqual(bib_res["entries"], search["count"])
            bib_text = bib_target.read_text(encoding="utf-8")
            self.assertEqual(bib_text.count("@misc{"), search["count"])
            self.assertIn("doi = {", bib_text.lower())
            json_roundtrip(bib_res)

            # input search result must not be mutated
            self.assertEqual(search, lh.search_literature("planar transformer loss", {"limit": 6}))

    def test_export_empty_results(self) -> None:
        empty = lh.search_literature("zzzz-no-such-topic")
        with tempfile.TemporaryDirectory() as tmp:
            jsonl_target = Path(tmp) / "empty.jsonl"
            res = lh.export_bibliography(empty, jsonl_target)
            self.assertEqual(res["entries"], 0)
            self.assertTrue(jsonl_target.is_file())
            self.assertEqual(jsonl_target.read_text(encoding="utf-8"), "")
            bib_target = Path(tmp) / "empty.bib"
            res = lh.export_bibliography(empty, bib_target)
            self.assertEqual(res["entries"], 0)
            self.assertTrue(bib_target.is_file())

    def test_export_refuses_unauthorized_paths(self) -> None:
        search = lh.search_literature("planar", {"limit": 2})
        with tempfile.TemporaryDirectory() as tmp:
            # Unsupported suffix inside an allowed temp dir
            with self.assertRaises(ValueError):
                lh.export_bibliography(search, Path(tmp) / "biblio.txt")
            with self.assertRaises(ValueError):
                lh.export_bibliography({"not": "results"}, Path(tmp) / "bad.jsonl")
            with self.assertRaises(ValueError):
                lh.export_bibliography(123, Path(tmp) / "bad.jsonl")
        # Repository paths outside artifacts/v1_studio must be refused
        for target in (
            ROOT / "databases/literature/catalog.jsonl",
            ROOT / "README.md",
            ROOT / "tmp_literature_export.jsonl",
            ROOT / "artifacts" / "tmp_export.jsonl",
        ):
            with self.assertRaises(ValueError):
                lh.export_bibliography(search, target)
        self.assertFalse((ROOT / "tmp_literature_export.jsonl").exists())
        self.assertFalse((ROOT / "artifacts" / "tmp_export.jsonl").exists())


class MissingDataAndIsolationTests(unittest.TestCase):
    def test_empty_root_is_graceful(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hub = lh.LiteratureHub(tmp)
            stats = hub.library_stats()
            self.assertTrue(stats["ok"])
            self.assertEqual(stats["total_local_records"], 0)
            self.assertEqual(stats["sources"]["files_found"], 0)
            self.assertTrue(stats["sources"]["files_missing"])
            self.assertTrue(stats["warnings"])
            self.assertEqual(stats["evidence_hierarchy_total"], 0)
            json_roundtrip(stats)

            search = hub.search_literature("planar transformer")
            self.assertEqual(search["count"], 0)
            self.assertIn("no_matches_for_query_and_filters", search["warnings"])
            json_roundtrip(search)

            listing = hub.list_authors(5)
            self.assertEqual(listing["author_count"], 0)
            self.assertEqual(listing["priority_author_coverage"]["Ziwei Ouyang"]["paper_count"], 0)
            profile = hub.author_profile("Ziwei Ouyang")
            self.assertFalse(profile["found"])
            self.assertEqual(profile["count"], 0)
            json_roundtrip(profile)

            paper = hub.get_paper("10.1109/APEC51134.2026.11517167")
            self.assertFalse(paper["found"])
            self.assertEqual(paper["status"], "NOT_FOUND")

            pack = hub.get_benchmark_pack()
            self.assertEqual(pack["shindo2025"]["source_status"], "MISSING_T18_ARTIFACTS_PENDING_VERIFICATION")
            self.assertEqual(pack["shindo2025"]["table_4x2"], [])
            self.assertEqual(pack["prakash2026_6kw"]["reproduction_status"], "UNVERIFIED")
            self.assertTrue(pack["missing_sources"])
            json_roundtrip(pack)

            plan = hub.curate_query_plan("LLC")
            self.assertEqual(plan["matched_domain"], "llc")
            self.assertEqual(plan["external_queries_executed"], 0)
            json_roundtrip(plan)

            with tempfile.TemporaryDirectory() as tmp2:
                export = hub.export_bibliography(search, Path(tmp2) / "out.jsonl")
                self.assertEqual(export["entries"], 0)

    def test_module_has_no_forbidden_imports_or_tokens(self) -> None:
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
        allowed_stdlib = {
            "__future__",
            "copy",
            "csv",
            "hashlib",
            "json",
            "math",
            "os",
            "re",
            "tempfile",
            "pathlib",
            "typing",
        }
        self.assertTrue(roots <= allowed_stdlib, roots - allowed_stdlib)
        lowered = source.lower()
        for token in (
            "urllib",
            "http://",
            "https://",
            "socket",
            "requests",
            "httpx",
            "aiohttp",
            "subprocess",
            "sqlite3",
            "pyfemm",
            "win32com",
            "jsonrpc",
            "aedt",
            "plecs",
        ):
            self.assertNotIn(token, lowered, token)

    def test_apis_work_with_network_disabled(self) -> None:
        original_socket, original_create = block_socket()
        try:
            stats = lh.library_stats()
            self.assertGreater(stats["total_local_records"], 1000)
            search = lh.search_literature("planar transformer")
            self.assertGreater(search["count"], 0)
            authors = lh.list_authors(5)
            self.assertTrue(authors["authors"])
            profile = lh.author_profile("Ziwei Ouyang")
            self.assertEqual(profile["count"], 13)
            paper = lh.get_paper("10.1109/APEC51134.2026.11517167")
            self.assertTrue(paper["found"])
            pack = lh.get_benchmark_pack()
            self.assertEqual(pack["shindo2025"]["reproduction_status"], "UNVERIFIED")
            plan = lh.curate_query_plan("AIDC")
            self.assertFalse(plan["network_used"])
            with tempfile.TemporaryDirectory() as tmp:
                export = lh.export_bibliography(search, Path(tmp) / "biblio.jsonl")
                self.assertTrue(export["ok"])
        finally:
            restore_socket(original_socket, original_create)

    def test_real_data_files_unchanged_by_all_apis(self) -> None:
        before = data_snapshot()
        self.assertTrue(before["hashes"])
        stats = lh.library_stats()
        self.assertTrue(stats["ok"])
        lh.search_literature("planar transformer loss", {"limit": 20})
        lh.search_literature("10.1109/APEC51134.2026.11517167")
        lh.list_authors(10)
        lh.author_profile("Ziwei Ouyang")
        lh.author_profile("Fred C. Lee")
        lh.get_paper("10.1099/nonexistent")
        lh.get_paper("zot-YY66EZPY")
        lh.get_paper("zot-ZEWY43E9")
        lh.get_paper("prakash2026_planar_secondary_winding_loss_simulated_12p2w")
        lh.get_benchmark_pack()
        lh.curate_query_plan("PCB过孔")
        with tempfile.TemporaryDirectory() as tmp:
            search = lh.search_literature("planar", {"limit": 3})
            lh.export_bibliography(search, Path(tmp) / "a.jsonl")
            lh.export_bibliography(search, Path(tmp) / "a.bib")
            self.assertTrue((Path(tmp) / "a.jsonl").is_file())
        after = data_snapshot()
        self.assertEqual(before["hashes"], after["hashes"])
        self.assertEqual(before["listings"], after["listings"])
        self.assertNotIn("tmp_literature_export.jsonl", [p.name for p in ROOT.iterdir()])

    def test_filters_and_results_not_mutated(self) -> None:
        filters = {"author": "Ziwei Ouyang", "year_from": 2020, "limit": 5}
        filters_before = copy.deepcopy(filters)
        result = lh.search_literature("transformer", filters)
        self.assertEqual(filters, filters_before)
        self.assertGreater(result["count"], 0)
        result_before = copy.deepcopy(result)
        with tempfile.TemporaryDirectory() as tmp:
            lh.export_bibliography(result, Path(tmp) / "out.jsonl")
        self.assertEqual(result, result_before)
        # mutating a returned payload must not affect a fresh call
        stats_a = lh.library_stats()
        stats_a["total_local_records"] = -1
        stats_a["catalog"]["records"] = -1
        stats_b = lh.library_stats()
        self.assertEqual(stats_b["total_local_records"], 1093)
        self.assertEqual(stats_b["catalog"]["records"], 104)


if __name__ == "__main__":
    unittest.main()
