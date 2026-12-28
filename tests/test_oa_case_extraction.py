"""Offline tests for scripts/extract_oa_literature_data.py (V0.1.3 OA snippets).

All synthetic PDFs are generated with PyMuPDF in temporary directories; network
search/download are replaced by injected callables.  No test here touches the
network or writes the real project outputs (except the read-only schema check of
already-persisted V0.1.3 outputs when present).
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

import fitz

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "extract_oa_literature_data.py"
_SPEC = importlib.util.spec_from_file_location("pmdos_extract_oa_literature_data", SCRIPT)
mod = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = mod
_SPEC.loader.exec_module(mod)

EXPECTED_FIELDS = {
    "source_type",
    "title",
    "authors",
    "year",
    "doi",
    "arxiv_id",
    "oa_url",
    "license",
    "page",
    "keyword",
    "snippet",
    "pdf_sha256",
    "pdf_bytes",
    "pdf_deleted",
    "retrieved_at",
    "interpretation_status",
}
FIXED_RETRIEVED_AT = "2026-12-28T00:00:00+00:00"


def make_pdf_bytes(pages: list[list[str]]) -> bytes:
    """Create a real in-memory PDF with PyMuPDF from per-page text blocks."""
    doc = fitz.open()
    try:
        for blocks in pages:
            page = doc.new_page(width=595, height=842)
            y = 40.0
            for text in blocks:
                rect = fitz.Rect(40, y, 555, y + 150)
                rc = page.insert_textbox(rect, text, fontsize=9, fontname="helv")
                if rc < 0:
                    raise AssertionError(f"test text did not fit in textbox: {text[:40]!r}")
                y += 160.0
        return doc.tobytes()
    finally:
        doc.close()


def rich_paper_pdf(seed: str) -> bytes:
    """Synthetic paper with plenty of numeric loss/resistance/frequency sentences."""
    return make_pdf_bytes(
        [
            [
                f"Synthetic Planar Transformer Study {seed}",
                "The measured AC resistance was 12.5 mOhm at 100 kHz in the prototype.",
                "Winding loss decreased to 0.42 W at 500 kHz for the interleaved PCB winding.",
                "The eddy current loss in the foil reached 3.1 W at 2 MHz.",
                "Current density in the via reached 4.5 A/mm2 and the via resistance was 0.8 mOhm.",
                "Table 1. AC resistance and winding loss values at 100 kHz, 200 kHz and 500 kHz.",
            ],
            [
                "References",
                "[1] A. Author, Planar transformer winding loss and AC resistance, 2020, 45(3): 123-130.",
            ],
        ]
    )


def make_openalex_work(
    wid: str,
    *,
    title: str,
    pdf_url: str | None,
    is_oa: bool = True,
    license_name: str | None = "cc-by",
    doi: str | None = None,
    year: int = 2024,
    n_authors: int = 8,
    work_type: str = "article",
) -> dict:
    work = {
        "id": f"https://openalex.org/{wid}" if not wid.startswith("http") else wid,
        "display_name": title,
        "publication_year": year,
        "doi": f"https://doi.org/{doi}" if doi else None,
        "type": work_type,
        "open_access": {"is_oa": is_oa, "oa_url": pdf_url},
        "best_oa_location": {
            "is_oa": is_oa,
            "pdf_url": pdf_url,
            "license": license_name,
            "landing_page_url": "https://example.test/landing",
        },
        "primary_location": {
            "is_oa": is_oa,
            "license": license_name,
            "pdf_url": pdf_url,
            "source": {"display_name": "Journal of Synthetic Tests"},
        },
        "locations": [],
        "authorships": [{"author": {"display_name": f"Author {i}"}} for i in range(n_authors)],
        "abstract_inverted_index": {
            "winding": [0],
            "loss": [1],
            "ac": [2],
            "resistance": [3],
            "planar": [4],
            "transformer": [5],
        },
    }
    return work


def make_fake_search(works_by_query: dict[str, list[dict]]):
    calls = []

    def search_fn(*, query: str, theme: str, rows: int = 8):
        calls.append(query)
        works = works_by_query.get(query, [])
        raw = works[:rows]
        results = []
        for idx, work in enumerate(raw):
            cand = mod.parse_openalex_work(work, query=query, theme=theme, query_rank=idx + 1)
            if cand is not None:
                results.append(cand)
        return {
            "status": "OK",
            "http_status": 200,
            "count": len(works),
            "returned": len(raw),
            "oa_with_pdf": len(results),
            "skipped_not_oa_or_no_pdf": len(raw) - len(results),
            "results": results,
            "error": None,
            "retrieved_at": FIXED_RETRIEVED_AT,
        }

    search_fn.calls = calls  # type: ignore[attr-defined]
    return search_fn


def make_fake_download(payloads: dict[str, bytes], failures: dict[str, dict] | None = None):
    failures = failures or {}

    def download_fn(url: str, dest: Path, *, timeout=None, max_bytes=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        if url in failures:
            spec = failures[url]
            payload = spec.get("body", b"")
            dest.write_bytes(payload)
            return {
                "ok_pdf": False,
                "file_written": True,
                "http_status": spec.get("http_status", 403),
                "content_type": spec.get("content_type", "text/html"),
                "final_url": url,
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "error": spec.get("error", "HTTP 403"),
            }
        payload = payloads[url]
        dest.write_bytes(payload)
        ok = payload.lstrip().startswith(b"%PDF-")
        return {
            "ok_pdf": ok,
            "file_written": True,
            "http_status": 200,
            "content_type": "application/pdf" if ok else "text/html",
            "final_url": url,
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "error": None if ok else "response body does not start with %PDF-",
        }

    return download_fn


class TestOpenAlexCandidateParsing(unittest.TestCase):
    def test_requires_is_oa_true_and_pdf_url(self):
        work = make_openalex_work("W101", title="Planar transformer winding loss", pdf_url="https://example.test/a.pdf")
        cand = mod.parse_openalex_work(work, query="q", theme="t", query_rank=1)
        self.assertIsNotNone(cand)
        assert cand is not None
        self.assertEqual(cand["candidate_id"], "W101")
        self.assertEqual(cand["doi"], None)
        self.assertEqual(cand["license"], "cc-by")
        self.assertEqual(cand["oa_url"], "https://example.test/a.pdf")
        self.assertEqual(len(cand["authors"]), 6)  # capped at 6 from 8
        self.assertEqual(cand["authors"][0], "Author 0")
        self.assertGreater(cand["score"], 0.0)

        not_oa = copy.deepcopy(work)
        not_oa["open_access"]["is_oa"] = False
        self.assertIsNone(mod.parse_openalex_work(not_oa, query="q", theme="t", query_rank=1))

        no_pdf = copy.deepcopy(work)
        no_pdf["best_oa_location"]["pdf_url"] = None
        no_pdf["primary_location"]["pdf_url"] = None
        self.assertIsNone(mod.parse_openalex_work(no_pdf, query="q", theme="t", query_rank=1))

        # pdf_url present only on a non-OA location must not be used when all OA locations lack a PDF.
        non_oa_loc = copy.deepcopy(work)
        non_oa_loc["best_oa_location"]["pdf_url"] = None
        non_oa_loc["primary_location"]["pdf_url"] = None
        non_oa_loc["locations"] = [
            {"is_oa": False, "pdf_url": "https://example.test/closed-only.pdf", "license": None},
        ]
        self.assertIsNone(mod.parse_openalex_work(non_oa_loc, query="q", theme="t", query_rank=1))

    def test_doi_normalization_and_arxiv_id_detection(self):
        work = make_openalex_work(
            "W202",
            title="Planar magnetic AC resistance and eddy current loss",
            pdf_url="https://arxiv.org/pdf/2101.00001.pdf",
            doi="10.48550/arXiv.2101.00001",
            license_name="cc-by",
        )
        cand = mod.parse_openalex_work(work, query="q", theme="t", query_rank=2)
        assert cand is not None
        self.assertEqual(cand["doi"], "10.48550/arXiv.2101.00001")
        self.assertEqual(cand["arxiv_id"], "2101.00001")
        self.assertEqual(cand["query_rank"], 2)


class TestSnippetExtraction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pmdos_oa_test_")
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)

    def test_truncate_and_windows_never_exceed_limit(self):
        long_text = "AC resistance " + " ".join(f"{i}.5 mOhm at {i} kHz" for i in range(60))
        self.assertGreater(len(long_text), 300)
        clipped = mod.truncate_snippet(long_text, 300)
        self.assertLessEqual(len(clipped), 300)
        self.assertTrue(clipped.endswith("..."))
        self.assertTrue(long_text.startswith(clipped[:-3]))
        self.assertEqual(mod.truncate_snippet("short text", 300), "short text")
        windows = mod._segment_windows(long_text, 300)
        self.assertGreater(len(windows), 1)
        self.assertTrue(all(len(w) <= 300 for w in windows))
        self.assertTrue(all(w.endswith("...") or len(w) <= 300 for w in windows))

    def test_synthetic_pdf_page_numbers_limits_and_references_stop(self):
        long_sentence = (
            "AC resistance increased from 10.0 mOhm at 50 kHz to 25.0 mOhm at 150 kHz, "
            "40.0 mOhm at 250 kHz, 60.0 mOhm at 350 kHz, 80.0 mOhm at 450 kHz, "
            "100.0 mOhm at 550 kHz, 120.0 mOhm at 650 kHz, and 140.0 mOhm at 750 kHz "
            "in the same planar winding sample with the interleaved PCB winding and copper foil "
            "and the winding loss reached 2.5 W at 300 kHz and 3.8 W at 500 kHz."
        )
        self.assertGreater(len(long_sentence), 300)
        pdf_bytes = make_pdf_bytes(
            [
                [
                    "Synthetic Planar Transformer Study",
                    "The measured AC resistance was 12.5 mOhm at 100 kHz in the prototype.",
                    "Winding loss decreased to 0.42 W at 500 kHz for the interleaved PCB winding.",
                    "The eddy current loss in the foil reached 3.1 W at 2 MHz.",
                ],
                [
                    "Table 2. Loss and resistance values for the planar transformer.",
                    "AC resistance 12.5 mOhm 18.4 mOhm 31.2 mOhm 55.9 mOhm",
                    long_sentence,
                ],
                ["This page discusses only background theory without numeric values or measurement keywords."],
                [
                    "References",
                    "[1] A. Author, Planar transformer winding loss and AC resistance at 100 kHz, 2020, 45(3): 123-130.",
                ],
                ["Additional AC resistance 99.9 mOhm at 1 MHz after references."],
            ]
        )
        pdf_path = self.tmp_path / "synthetic.pdf"
        pdf_path.write_bytes(pdf_bytes)

        res = mod.extract_snippets_from_pdf(pdf_path, max_snippets=10, char_limit=300)
        snippets = res["snippets"]
        self.assertGreaterEqual(len(snippets), 6)
        self.assertLessEqual(len(snippets), 10)
        self.assertEqual(res["page_count"], 5)
        self.assertTrue(res["stopped_at_references"])
        self.assertEqual(res["pages_scanned"], 4)  # pages 1-3 content + page 4 references heading
        self.assertEqual([s["page"] for s in snippets], sorted(s["page"] for s in snippets))
        for s in snippets:
            self.assertEqual(set(s.keys()), {"page", "keyword", "snippet"})
            self.assertIsInstance(s["page"], int)
            self.assertGreaterEqual(s["page"], 1)
            self.assertIn(s["keyword"], mod.KEYWORD_PRIORITY)
            self.assertLessEqual(len(s["snippet"]), 300)
            self.assertGreater(len(s["snippet"]), 0)
        self.assertTrue(all(s["page"] in (1, 2) for s in snippets))
        self.assertFalse(any("99.9" in s["snippet"] for s in snippets))
        self.assertFalse(any("[1] A. Author" in s["snippet"] for s in snippets))
        self.assertFalse(any("References" in s["snippet"] for s in snippets))
        texts = [s["snippet"] for s in snippets]
        self.assertEqual(len(texts), len(set(texts)))
        self.assertTrue(any("12.5 mOhm" in t and "100 kHz" in t for t in texts))
        self.assertTrue(any(t.endswith("...") for t in texts))  # long sentence/window truncated
        # `keyword` must be a sensible primary label.
        p1 = [s for s in snippets if "12.5 mOhm" in s["snippet"] and s["page"] == 1]
        self.assertEqual(len(p1), 1)
        self.assertEqual(p1[0]["keyword"], "ac_resistance")

        capped = mod.extract_snippets_from_pdf(pdf_path, max_snippets=3, char_limit=300)
        self.assertEqual(len(capped["snippets"]), 3)
        for s in capped["snippets"]:
            self.assertLessEqual(len(s["snippet"]), 300)

    def test_max_pages_limit(self):
        pdf_path = self.tmp_path / "two_pages.pdf"
        pdf_path.write_bytes(
            make_pdf_bytes(
                [
                    ["The measured AC resistance was 12.5 mOhm at 100 kHz in the prototype."],
                    ["Winding loss was 0.42 W at 500 kHz on page two."],
                ]
            )
        )
        res = mod.extract_snippets_from_pdf(pdf_path, max_snippets=10, max_pages=1)
        self.assertEqual(res["pages_scanned"], 1)
        self.assertTrue(res["snippets"])
        self.assertTrue(all(s["page"] == 1 for s in res["snippets"]))


class TestRunExtractionOffline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pmdos_oa_run_")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.out_dir = self.base / "out"
        self.work_dir = self.base / "work"

    def test_portable_work_dir_label_never_returns_absolute_path(self):
        outside = Path(tempfile.gettempdir()) / "oa_pdfs_v013"
        label = mod.portable_work_dir_label(outside)
        self.assertEqual(label, "<TEMP>/oa_pdfs_v013")
        self.assertFalse(re.match(r"^[A-Za-z]:[\\/]", label))
        inside = mod.portable_work_dir_label(ROOT / "datasets" / "literature" / "_tmp_label_test")
        self.assertEqual(inside, "datasets/literature/_tmp_label_test")
        self.assertNotIn("\\", inside)

    def test_end_to_end_schema_deletion_and_manifest(self):
        pdf_a = rich_paper_pdf("A")
        pdf_b = rich_paper_pdf("B")
        payloads = {
            "https://example.test/a.pdf": pdf_a,
            "https://arxiv.org/pdf/2101.00001.pdf": pdf_b,
        }
        works_by_query = {
            "query one": [
                make_openalex_work("W301", title="Planar transformer winding loss and AC resistance", pdf_url="https://example.test/a.pdf", doi="10.1000/a", year=2024),
                make_openalex_work("W302", title="Not open access", pdf_url="https://example.test/closed.pdf", is_oa=False, doi="10.1000/closed"),
            ],
            "query two": [
                make_openalex_work(
                    "W303",
                    title="Planar magnetics eddy current loss with finite element",
                    pdf_url="https://arxiv.org/pdf/2101.00001.pdf",
                    license_name="other-oa",
                    doi="10.48550/arXiv.2101.00001",
                    year=2023,
                ),
                make_openalex_work("W304", title="OA without PDF URL", pdf_url=None, is_oa=True),
            ],
        }
        search_fn = make_fake_search(works_by_query)
        download_fn = make_fake_download(payloads)
        manifest = mod.run_extraction(
            out_dir=self.out_dir,
            work_dir=self.work_dir,
            query_specs=[
                {"query": "query one", "theme": "planar_transformer_winding_loss"},
                {"query": "query two", "theme": "maxwell_eddy_current_transformer"},
            ],
            rows_per_query=8,
            max_papers=2,
            min_papers=2,
            max_snippets=4,
            max_download_attempts=6,
            min_candidate_score=0.0,
            search_fn=search_fn,
            download_fn=download_fn,
            retrieved_at=FIXED_RETRIEVED_AT,
        )
        self.assertEqual(search_fn.calls, ["query one", "query two"])
        self.assertEqual(manifest["status"], "OK")
        self.assertEqual(manifest["counts"]["papers_selected"], 2)
        self.assertEqual(manifest["counts"]["download_attempts"], 2)
        self.assertEqual(manifest["counts"]["failures_total"], 0)
        self.assertEqual(manifest["counts"]["snippets_total"], 8)
        self.assertEqual(manifest["stop_reason"], "max_papers_reached")
        # Non-OA and no-pdf entries are not candidates.
        cand_ids = {c["candidate_id"] for c in manifest["candidates"]}
        self.assertEqual(cand_ids, {"W301", "W303"})
        self.assertEqual(len(manifest["papers"]), 2)

        # Every downloaded file is deleted, verified absent, and recorded with size/hash.
        cleanup = manifest["cleanup"]
        expected_work_label = f"<TEMP>/{self.work_dir.name}"
        self.assertEqual(cleanup["work_dir"], expected_work_label)
        self.assertIn("path_convention", cleanup)
        self.assertFalse(re.match(r"^[A-Za-z]:[\\/]", cleanup["work_dir"]))
        self.assertNotIn("\\", cleanup["work_dir"])
        self.assertTrue(cleanup["all_files_verified_absent"])
        self.assertEqual(cleanup["deleted_file_count"], 2)
        self.assertEqual(cleanup["remaining_files_in_work_dir"], [])
        self.assertEqual(list(self.work_dir.iterdir()), [])
        expected_total = len(pdf_a) + len(pdf_b)
        self.assertEqual(cleanup["total_bytes_deleted"], expected_total)
        self.assertEqual(cleanup["total_pdf_bytes_successfully_parsed"], expected_total)
        cleanup_by_name = {f["filename"]: f for f in cleanup["files"]}
        for filename, payload in (("W301.pdf", pdf_a), ("W303.pdf", pdf_b)):
            rec = cleanup_by_name[filename]
            self.assertEqual(rec["sha256"], hashlib.sha256(payload).hexdigest())
            self.assertEqual(rec["bytes"], len(payload))
            self.assertTrue(rec["deleted"])
            self.assertTrue(rec["verified_absent"])
            # Manifest keeps a portable placeholder path, never the host temp path.
            self.assertEqual(rec["path"], f"{expected_work_label}/{filename}")
            self.assertFalse(re.match(r"^[A-Za-z]:[\\/]", rec["path"]))
            self.assertNotIn("\\", rec["path"])
            self.assertFalse((self.work_dir / filename).exists())
        # External-out-dir runs record bare output file names, never absolute paths.
        self.assertEqual(manifest["outputs"], {"extracts": mod.EXTRACTS_NAME, "manifest": mod.MANIFEST_NAME})
        # The serialized manifest must not leak absolute drive paths anywhere.
        manifest_text = (self.out_dir / mod.MANIFEST_NAME).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]", manifest_text))

        # JSONL output and schema.
        extracts_path = self.out_dir / mod.EXTRACTS_NAME
        manifest_path = self.out_dir / mod.MANIFEST_NAME
        self.assertTrue(extracts_path.exists())
        self.assertTrue(manifest_path.exists())
        self.assertEqual(json.loads(manifest_path.read_text(encoding="utf-8")), manifest)
        records = [json.loads(line) for line in extracts_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(records), 8)
        by_sha: dict[str, list[dict]] = {}
        for rec in records:
            self.assertEqual(set(rec.keys()), EXPECTED_FIELDS)
            self.assertEqual(rec["source_type"], "openalex_oa_pdf")
            self.assertEqual(rec["interpretation_status"], "UNVERIFIED_SNIPPET_NOT_CURATED")
            self.assertEqual(rec["retrieved_at"], FIXED_RETRIEVED_AT)
            self.assertTrue(rec["pdf_deleted"])
            self.assertLessEqual(len(rec["authors"]), 6)
            self.assertLessEqual(len(rec["snippet"]), 300)
            self.assertIsInstance(rec["page"], int)
            self.assertGreaterEqual(rec["page"], 1)
            self.assertIn(rec["keyword"], mod.KEYWORD_PRIORITY)
            by_sha.setdefault(rec["pdf_sha256"], []).append(rec)
        self.assertEqual(set(by_sha), {hashlib.sha256(pdf_a).hexdigest(), hashlib.sha256(pdf_b).hexdigest()})
        for sha, group in by_sha.items():
            self.assertEqual(len(group), 4)  # max_snippets=4 enforced per paper
            self.assertEqual(len({g["title"] for g in group}), 1)
            self.assertTrue(all(g["pdf_bytes"] == len(payloads["https://example.test/a.pdf" if sha == hashlib.sha256(pdf_a).hexdigest() else "https://arxiv.org/pdf/2101.00001.pdf"]) for g in group))
        arxiv_records = [r for r in records if r["title"].startswith("Planar magnetics")]
        self.assertTrue(all(r["arxiv_id"] == "2101.00001" for r in arxiv_records))
        self.assertTrue(all(r["license"] == "other-oa" for r in arxiv_records))
        self.assertTrue(all(r["doi"] == "10.48550/arXiv.2101.00001" for r in arxiv_records))
        # authors capped to 6 in JSONL
        self.assertTrue(all(len(r["authors"]) == 6 for r in records))
        # all snippets are short and numeric
        self.assertTrue(all(any(ch.isdigit() for ch in r["snippet"]) for r in records))

    def test_failure_handling_download_and_invalid_pdf_are_recorded_and_cleaned(self):
        good_pdf = rich_paper_pdf("GOOD")
        bad_payload = b"<html><body>Forbidden</body></html>"
        not_pdf = b"<html><body>landing page, not a PDF</body></html>"
        payloads = {"https://example.test/good.pdf": good_pdf}
        failures = {
            "https://example.test/403.pdf": {
                "body": bad_payload,
                "http_status": 403,
                "content_type": "text/html",
                "error": "HTTP 403",
            },
            "https://example.test/html200.pdf": {
                "body": not_pdf,
                "http_status": 200,
                "content_type": "text/html",
                "error": "response body does not start with %PDF-",
            },
        }
        works = [
            make_openalex_work("W401", title="Planar transformer winding loss blocked pdf", pdf_url="https://example.test/403.pdf"),
            make_openalex_work("W402", title="Planar transformer winding loss html pdf", pdf_url="https://example.test/html200.pdf"),
            make_openalex_work("W403", title="Planar transformer winding loss good pdf", pdf_url="https://example.test/good.pdf"),
        ]
        manifest = mod.run_extraction(
            out_dir=self.out_dir,
            work_dir=self.work_dir,
            query_specs=[{"query": "q", "theme": "t"}],
            max_papers=2,
            min_papers=1,
            max_snippets=3,
            max_download_attempts=5,
            min_candidate_score=0.0,
            search_fn=make_fake_search({"q": works}),
            download_fn=make_fake_download(payloads, failures),
            retrieved_at=FIXED_RETRIEVED_AT,
        )
        self.assertEqual(manifest["status"], "OK")
        self.assertEqual(manifest["counts"]["download_attempts"], 3)
        self.assertEqual(manifest["counts"]["papers_selected"], 1)
        self.assertEqual(manifest["downloads"]["failed"], 2)
        self.assertEqual(manifest["parse"]["succeeded"], 1)
        self.assertEqual(manifest["counts"]["failures_total"], 2)
        failed = {f["candidate_id"]: f for f in manifest["failures"]}
        self.assertEqual(set(failed), {"W401", "W402"})
        self.assertEqual(failed["W401"]["stage"], "download_failed")
        self.assertEqual(failed["W401"]["http_status"], 403)
        self.assertIn("403", failed["W401"]["error"])
        self.assertIn("%PDF-", failed["W402"]["error"])
        # All three files (2 failures + 1 parsed) were deleted and hashed.
        cleanup = manifest["cleanup"]
        self.assertTrue(cleanup["all_files_verified_absent"])
        self.assertEqual(cleanup["deleted_file_count"], 3)
        self.assertEqual(cleanup["work_dir"], f"<TEMP>/{self.work_dir.name}")
        self.assertTrue(
            all(f["path"].startswith(f"<TEMP>/{self.work_dir.name}/") and not Path(f["path"]).is_absolute() for f in cleanup["files"])
        )
        self.assertEqual(list(self.work_dir.iterdir()), [])
        self.assertEqual(cleanup["total_bytes_deleted"], len(good_pdf) + len(bad_payload) + len(not_pdf))
        self.assertEqual(cleanup["total_pdf_bytes_successfully_parsed"], len(good_pdf))
        records = [json.loads(l) for l in (self.out_dir / mod.EXTRACTS_NAME).read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(records), 3)
        self.assertTrue(all(r["pdf_sha256"] == hashlib.sha256(good_pdf).hexdigest() for r in records))
        self.assertTrue(all(r["title"].endswith("good pdf") for r in records))

    def test_all_downloads_fail_gives_no_data_and_empty_jsonl(self):
        payload = b"<html>Forbidden</html>"
        works = [make_openalex_work("W501", title="Planar transformer winding loss blocked", pdf_url="https://example.test/403.pdf")]
        manifest = mod.run_extraction(
            out_dir=self.out_dir,
            work_dir=self.work_dir,
            query_specs=[{"query": "q", "theme": "t"}],
            max_papers=1,
            min_papers=1,
            max_download_attempts=2,
            min_candidate_score=0.0,
            search_fn=make_fake_search({"q": works}),
            download_fn=make_fake_download({}, {"https://example.test/403.pdf": {"body": payload, "http_status": 403, "error": "HTTP 403"}}),
            retrieved_at=FIXED_RETRIEVED_AT,
        )
        self.assertEqual(manifest["status"], "NO_DATA")
        self.assertEqual(manifest["counts"]["papers_selected"], 0)
        self.assertEqual(manifest["counts"]["snippets_total"], 0)
        self.assertEqual(manifest["counts"]["failures_total"], 1)
        self.assertEqual(manifest["stop_reason"], "queue_exhausted")
        self.assertEqual(manifest["parse"]["failed"], 0)
        self.assertEqual(manifest["downloads"]["failed"], 1)
        self.assertEqual((self.out_dir / mod.EXTRACTS_NAME).read_text(encoding="utf-8"), "")
        self.assertEqual(manifest["cleanup"]["total_bytes_deleted"], len(payload))
        self.assertTrue(manifest["cleanup"]["all_files_verified_absent"])
        self.assertEqual(list(self.work_dir.iterdir()), [])

    def test_search_failures_are_recorded_not_fabricated(self):
        def failing_search(*, query: str, theme: str, rows: int = 8):
            raise RuntimeError("simulated network outage")

        manifest = mod.run_extraction(
            out_dir=self.out_dir,
            work_dir=self.work_dir,
            query_specs=[{"query": "q1", "theme": "t1"}, {"query": "q2", "theme": "t1"}],
            max_papers=2,
            min_papers=1,
            search_fn=failing_search,
            retrieved_at=FIXED_RETRIEVED_AT,
        )
        self.assertEqual(manifest["status"], "NO_DATA")
        self.assertEqual(manifest["queries"][0]["status"], "FAILED")
        self.assertIn("simulated network outage", manifest["queries"][0]["error"])
        self.assertEqual(manifest["queries"][1]["status"], "FAILED")
        self.assertEqual(manifest["counts"]["queries_ok"], 0)
        self.assertEqual(manifest["counts"]["candidates_total"], 0)
        self.assertEqual(manifest["counts"]["download_attempts"], 0)
        self.assertEqual(manifest["cleanup"]["files"], [])
        self.assertTrue(manifest["cleanup"]["all_files_verified_absent"])
        self.assertEqual((self.out_dir / mod.EXTRACTS_NAME).read_text(encoding="utf-8"), "")

    def test_candidate_dedup_across_queries_and_budget_cap(self):
        pdf_a = rich_paper_pdf("D")
        work = make_openalex_work("W601", title="Planar transformer winding loss", pdf_url="https://example.test/a.pdf", doi="10.1000/dup")
        manifest = mod.run_extraction(
            out_dir=self.out_dir,
            work_dir=self.work_dir,
            query_specs=[{"query": "q1", "theme": "t1"}, {"query": "q2", "theme": "t2"}],
            max_papers=1,
            min_papers=1,
            max_snippets=2,
            max_download_attempts=1,
            min_candidate_score=0.0,
            search_fn=make_fake_search({"q1": [work], "q2": [copy.deepcopy(work)]}),
            download_fn=make_fake_download({"https://example.test/a.pdf": pdf_a}),
            retrieved_at=FIXED_RETRIEVED_AT,
        )
        self.assertEqual(manifest["counts"]["candidates_total"], 1)
        self.assertEqual(manifest["candidates"][0]["matched_queries"], ["q1", "q2"])
        self.assertEqual(manifest["counts"]["download_attempts"], 1)
        self.assertEqual(manifest["counts"]["papers_selected"], 1)


class TestPersistedV013Outputs(unittest.TestCase):
    """Read-only schema check of the real V0.1.3 outputs when they exist."""

    def test_persisted_outputs_schema_if_present(self):
        extracts = ROOT / "datasets" / "literature" / "oa_case_extracts_v013.jsonl"
        manifest_path = ROOT / "datasets" / "literature" / "oa_case_manifest_v013.json"
        if not (extracts.exists() and manifest_path.exists()):
            self.skipTest("persisted V0.1.3 OA extracts not generated yet")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        records = [json.loads(line) for line in extracts.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(manifest["schema_version"], "0.1.3")
        self.assertEqual(manifest["counts"]["snippets_total"], len(records))
        self.assertGreaterEqual(manifest["counts"]["papers_selected"], 2)
        self.assertLessEqual(manifest["counts"]["papers_selected"], 4)
        cleanup = manifest["cleanup"]
        self.assertTrue(cleanup["all_files_verified_absent"])
        self.assertEqual(cleanup["work_dir"], "<TEMP>/oa_pdfs_v013")
        self.assertFalse(re.match(r"^[A-Za-z]:[\\/]", cleanup["work_dir"]))
        self.assertNotIn("\\", cleanup["work_dir"])
        self.assertTrue(cleanup.get("path_convention"))
        self.assertEqual(
            cleanup["total_bytes_deleted"],
            sum(int(f["bytes"]) for f in cleanup["files"]),
        )
        # No host-specific absolute drive paths may be persisted anywhere in the manifest.
        self.assertIsNone(
            re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]", manifest_path.read_text(encoding="utf-8"))
        )
        self.assertIsNone(
            re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]", extracts.read_text(encoding="utf-8"))
        )
        per_pdf: dict[str, list[dict]] = {}
        for rec in records:
            self.assertEqual(set(rec.keys()), EXPECTED_FIELDS)
            self.assertEqual(rec["source_type"], "openalex_oa_pdf")
            self.assertEqual(rec["interpretation_status"], "UNVERIFIED_SNIPPET_NOT_CURATED")
            self.assertTrue(rec["pdf_deleted"])
            self.assertLessEqual(len(rec["snippet"]), 300)
            self.assertGreaterEqual(rec["page"], 1)
            self.assertLessEqual(len(rec["authors"]), 6)
            self.assertIn(rec["keyword"], mod.KEYWORD_PRIORITY)
            self.assertRegex(rec["pdf_sha256"], r"^[0-9a-f]{64}$")
            self.assertGreater(rec["pdf_bytes"], 0)
            per_pdf.setdefault(rec["pdf_sha256"], []).append(rec)
        papers = {p["pdf_sha256"]: p for p in manifest["papers"]}
        self.assertEqual(set(per_pdf), set(papers))
        self.assertEqual(len(papers), manifest["counts"]["papers_selected"])
        for sha, group in per_pdf.items():
            self.assertLessEqual(len(group), 10)
            self.assertEqual(len(group), papers[sha]["snippet_count"])
            self.assertTrue(papers[sha]["pdf_deleted"])
            self.assertGreater(papers[sha]["pdf_bytes"], 0)
        cleanup_shas = {f["sha256"] for f in cleanup["files"]}
        self.assertTrue(set(papers).issubset(cleanup_shas))
        for f in cleanup["files"]:
            self.assertTrue(f["deleted"])
            self.assertTrue(f["verified_absent"])
            self.assertEqual(f["path"], f"{cleanup['work_dir']}/{f['filename']}")
            self.assertFalse(re.match(r"^[A-Za-z]:[\\/]", f["path"]))
            self.assertNotIn("\\", f["path"])
            self.assertNotIn("..", Path(f["path"]).parts)
            self.assertRegex(f["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreater(f["bytes"], 0)


if __name__ == "__main__":
    unittest.main()
