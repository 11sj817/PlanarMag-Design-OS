"""Offline tests for scripts/extract_oa_benchmarks_v018.py (V0.1.8 OA snippets).

All synthetic PDFs are generated with PyMuPDF in temporary directories; network
search/download are replaced by injected callables (or mocked ``requests.get``
for retry tests).  No test here touches the real network or writes the real
project outputs (except the read-only schema check of already-persisted V0.1.8
outputs when present).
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
from datetime import datetime
from pathlib import Path
from unittest import mock

import fitz

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "extract_oa_benchmarks_v018.py"
_SPEC = importlib.util.spec_from_file_location("pmdos_extract_oa_benchmarks_v018", SCRIPT)
mod = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = mod
_SPEC.loader.exec_module(mod)

# Exact JSONL schema of a V0.1.8 snippet record (v015 23 fields + F-01 fields).
EXPECTED_FIELDS = {
    "record_id",
    "source_type",
    "status",
    "title",
    "authors",
    "year",
    "doi",
    "arxiv_id",
    "openalex_id",
    "openalex_url",
    "oa_url",
    "pdf_url",
    "venue",
    "license",
    "license_note",
    "publication_type",
    "is_preprint",
    "warnings",
    "caution",
    "page",
    "keyword",
    "quote",
    "quote_char_count",
    "pdf_sha256",
    "pdf_bytes",
    "pdf_deleted",
    "retrieved_at",
    "interpretation_status",
    "usage",
    "doc_ref",
}
# Fields required by the V0.1.8 task statement (must be present in every record).
REQUIRED_TASK_FIELDS = {
    "title",
    "doi",
    "openalex_id",
    "oa_url",
    "license",
    "page",
    "quote",
    "pdf_sha256",
    "retrieved_at",
    "interpretation_status",
}
REQUIRED_F01_FIELDS = {
    "license",
    "license_note",
    "caution",
    "warnings",
    "publication_type",
    "is_preprint",
}
FIXED_RETRIEVED_AT = "2026-12-29T00:00:00+00:00"
ABS_DRIVE_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]")


def make_pdf_bytes(pages: list[list[str]]) -> bytes:
    """Create a real in-memory PDF with PyMuPDF from per-page text blocks."""
    doc = fitz.open()
    try:
        for blocks in pages:
            page = doc.new_page(width=595, height=842)
            y = 40.0
            for text in blocks:
                rect = fitz.Rect(40, y, 555, y + 72)
                rc = page.insert_textbox(rect, text, fontsize=8, fontname="helv")
                if rc < 0:
                    raise AssertionError(f"test text did not fit in textbox: {text[:40]!r}")
                y += 78.0
        return doc.tobytes()
    finally:
        doc.close()


def rich_paper_pdf(seed: str) -> bytes:
    """Synthetic paper with numeric loss/resistance/core-loss/Dowell/thermal sentences."""
    return make_pdf_bytes(
        [
            [
                f"Synthetic Planar Transformer Study {seed}",
                "The measured AC resistance was 12.5 mOhm at 100 kHz in the prototype.",
                "Winding loss decreased to 0.42 W at 500 kHz for the interleaved PCB winding.",
                "The core loss density of the ferrite was 45 mW/cm3 at 100 kHz and 0.2 T.",
                "A Dowell model was compared with the measured prototype at 100 kHz.",
                "The case temperature rise was 18.8 °C at 180 W under forced cooling.",
                "Current density in the via reached 4.5 A/mm2 and the via resistance was 0.8 mOhm.",
                "The LLC resonant converter prototype was tested at 180 W and 250 kHz.",
                "The eddy current loss in the foil reached 3.1 W at 2 MHz.",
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
    year: int = 2025,
    n_authors: int = 8,
    work_type: str = "article",
    venue: str = "Journal of Synthetic Tests",
    arxiv_id: str | None = None,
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
            "source": {"display_name": venue},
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

    def search_fn(*, query: str, theme: str, rows: int = 10):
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
            "attempts": 1,
            "retry_events": [],
            "results": results,
            "error": None,
            "retrieved_at": FIXED_RETRIEVED_AT,
        }

    search_fn.calls = calls  # type: ignore[attr-defined]
    return search_fn


def make_fake_download(payloads: dict[str, bytes], failures: dict[str, dict] | None = None):
    failures = failures or {}

    def download_fn(url: str, dest: Path, **kwargs):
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
                "attempts": 1,
                "retry_events": [],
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
            "attempts": 1,
            "retry_events": [],
        }

    return download_fn


class FakeStreamResponse:
    """Minimal stand-in for a requests streaming response."""

    def __init__(self, status_code: int, body: bytes = b"", headers: dict | None = None, url: str = "https://example.test/final.pdf"):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}
        self.url = url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_content(self, chunk_size: int = 65536):
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i : i + chunk_size]

    def json(self):
        return json.loads(self._body.decode("utf-8"))

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code} error")


class TestOpenAlexCandidateParsing(unittest.TestCase):
    def test_requires_is_oa_true_and_pdf_url(self):
        work = make_openalex_work("W101", title="Planar transformer winding loss", pdf_url="https://example.test/a.pdf")
        cand = mod.parse_openalex_work(work, query="q", theme="t", query_rank=1)
        self.assertIsNotNone(cand)
        assert cand is not None
        self.assertEqual(cand["candidate_id"], "W101")
        self.assertEqual(cand["openalex_id"], "W101")
        self.assertEqual(cand["openalex_url"], "https://openalex.org/W101")
        self.assertEqual(cand["doi"], None)
        self.assertEqual(cand["license"], "cc-by")
        self.assertEqual(cand["publication_type"], "article")
        self.assertFalse(cand["is_preprint"])
        self.assertEqual(cand["warnings"], [])
        self.assertIn("attribution required", cand["license_note"])
        self.assertIn("UNVERIFIED raw snippet", cand["caution"])
        self.assertEqual(cand["oa_url"], "https://example.test/a.pdf")
        self.assertEqual(cand["landing_page_url"], "https://example.test/landing")
        self.assertEqual(repr(cand["authors"]), repr([f"Author {i}" for i in range(6)]))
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

        # An OA location list entry is accepted when best/primary carry no PDF.
        loc_only = copy.deepcopy(non_oa_loc)
        loc_only["locations"] = [
            {"is_oa": True, "pdf_url": "https://example.test/oa-loc.pdf", "license": "cc-by-nc-nd"},
        ]
        cand_loc = mod.parse_openalex_work(loc_only, query="q", theme="t", query_rank=1)
        assert cand_loc is not None
        self.assertEqual(cand_loc["pdf_url"], "https://example.test/oa-loc.pdf")
        self.assertEqual(cand_loc["license"], "cc-by-nc-nd")
        self.assertIn("license_restricted_cc_by_nc_nd", cand_loc["warnings"])
        self.assertIn("non-commercial, no-derivatives", cand_loc["license_note"])
        self.assertIn("do not redistribute", cand_loc["caution"])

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
        # arXiv DOI/URL implies preprint even when OpenAlex type says "article".
        self.assertTrue(cand["is_preprint"])
        self.assertIn("preprint_not_peer_reviewed", cand["warnings"])
        self.assertIn("Preprint", cand["caution"])

    def test_scoring_penalises_irrelevant_hits_and_rewards_theme_terms(self):
        score_good, reasons_good = mod.score_candidate_text(
            "Planar transformer AC resistance and Dowell winding loss measurement",
            "Measured prototype with core loss and thermal via data.",
            license_name="cc-by",
            work_type="article",
        )
        score_bad, reasons_bad = mod.score_candidate_text(
            "Eddy Current Measurement for Planar Structures",
            "Non-destructive testing and corrosion crack detection review.",
            license_name="cc-by",
            work_type="review",
        )
        self.assertGreater(score_good, score_bad)
        self.assertTrue(any("dowell" in r for r in reasons_good))
        self.assertTrue(any("core_loss" in r for r in reasons_good))
        self.assertTrue(any("ndt_penalty" in r for r in reasons_bad))

        score_ins, reasons_ins = mod.score_candidate_text(
            "Planar transformer insulation and partial discharge measurement",
            "High-voltage isolation and EMC common-mode noise analysis of a matrix planar transformer.",
            license_name="cc-by",
            work_type="article",
        )
        self.assertTrue(any("insulation_pd" in r for r in reasons_ins))
        self.assertTrue(any("emc" in r for r in reasons_ins))
        self.assertTrue(any("matrix" in r for r in reasons_ins))
        self.assertGreater(score_ins, score_bad)

        score_micro, reasons_micro = mod.score_candidate_text(
            "Closed-Loop Microreactor on PCB for Ultra-Fast DNA Amplification",
            "Thermal validation of a microfluidic lab-on-a-chip device.",
            license_name="cc-by",
            work_type="article",
        )
        self.assertTrue(any("biomedical_microreactor_penalty" in r for r in reasons_micro))
        self.assertTrue(any("no_magnetics_context_penalty" in r for r in reasons_micro))
        self.assertLess(score_micro, 6.0)

        score_pd, reasons_pd = mod.score_candidate_text(
            "Research on Transformer Partial Discharge UHF Pattern Recognition Based on CNN-LSTM",
            "Deep learning pattern recognition for insulation diagnostics.",
            license_name="cc-by",
            work_type="article",
        )
        self.assertTrue(any("pd_diagnostics_ml_penalty" in r for r in reasons_pd))
        self.assertLess(score_pd, 6.0)

        score_planar, reasons_planar = mod.score_candidate_text(
            "Thermal Resistance Modeling for Planar Magnetics",
            "Thermal model and temperature rise measurement of planar transformers.",
            license_name="cc-by",
            work_type="article",
        )
        self.assertFalse(any("no_magnetics_context_penalty" in r for r in reasons_planar))
        self.assertGreaterEqual(score_planar, 6.0)

    def test_retry_delay_honours_retry_after_or_backs_off(self):
        class FakeResp:
            def __init__(self, headers):
                self.headers = headers

        self.assertEqual(mod._retry_delay(FakeResp({"Retry-After": "3"}), 0), 3.0)
        self.assertEqual(mod._retry_delay(FakeResp({"Retry-After": "120"}), 0), 30.0)  # clamped
        self.assertEqual(mod._retry_delay(FakeResp({}), 0), 2.0)
        self.assertEqual(mod._retry_delay(FakeResp({}), 1), 5.0)
        self.assertEqual(mod._retry_delay(FakeResp({}), 2), 10.0)
        self.assertEqual(mod._retry_delay(None, 0), 2.0)


class TestLicenseCautionMetadata(unittest.TestCase):
    """F-01: per-row license_note / caution / warnings / preprint fields."""

    def test_cc_by_article_has_no_warning_flags(self):
        meta = mod.build_license_metadata(
            license_name="cc-by", publication_type="article", venue="Energies", arxiv_id=None
        )
        self.assertEqual(meta["license"], "cc-by")
        self.assertEqual(meta["warnings"], [])
        self.assertFalse(meta["is_preprint"])
        self.assertEqual(meta["publication_type"], "article")
        self.assertIn("attribution required", meta["license_note"])
        self.assertIn("not a curated benchmark", meta["caution"])
        self.assertIn("verify units", meta["caution"])

    def test_missing_license_is_metadata_only(self):
        meta = mod.build_license_metadata(
            license_name=None, publication_type="article", venue="Some Journal", arxiv_id=None
        )
        self.assertIsNone(meta["license"])
        self.assertIn("license_missing_openalex_metadata_only", meta["warnings"])
        self.assertIn("metadata-only", meta["license_note"])
        self.assertIn("No license reported by OpenAlex (null)", meta["caution"])
        self.assertIn("do not redistribute", meta["caution"])

    def test_nc_nd_and_other_oa_restrictions(self):
        meta = mod.build_license_metadata(
            license_name="cc-by-nc-nd", publication_type="article", venue="Journal", arxiv_id=None
        )
        self.assertIn("license_restricted_cc_by_nc_nd", meta["warnings"])
        self.assertIn("non-commercial, no-derivatives", meta["license_note"])
        self.assertIn("do not redistribute", meta["license_note"])
        self.assertIn("non-commercial, no-derivatives", meta["caution"])

        other = mod.build_license_metadata(
            license_name="other-oa", publication_type="article", venue="Repository", arxiv_id=None
        )
        self.assertIn("license_other_oa_terms_unverified", other["warnings"])
        self.assertIn("metadata-only", other["license_note"])
        self.assertIn("unverified terms", other["caution"])

        custom = mod.build_license_metadata(
            license_name="cc-by-sa", publication_type="article", venue="Journal", arxiv_id=None
        )
        self.assertIn("license_restricted_cc_by_sa", custom["warnings"])
        self.assertIn("share-alike", custom["license_note"])

    def test_preprint_detection_by_type_venue_and_arxiv(self):
        by_type = mod.build_license_metadata(
            license_name="cc-by", publication_type="preprint", venue="TechRxiv", arxiv_id=None
        )
        self.assertTrue(by_type["is_preprint"])
        self.assertEqual(by_type["warnings"], ["preprint_not_peer_reviewed"])
        self.assertIn("Preprint", by_type["caution"])

        by_venue = mod.build_license_metadata(
            license_name="cc-by", publication_type="article", venue="arXiv (Cornell University)", arxiv_id=None
        )
        self.assertTrue(by_venue["is_preprint"])
        self.assertIn("preprint_not_peer_reviewed", by_venue["warnings"])

        by_url = mod.is_preprint_work(
            publication_type="article",
            venue=None,
            arxiv_id=None,
            urls=["https://www.techrxiv.org/doi/pdf/10.36227/techrxiv.123"],
        )
        self.assertTrue(by_url)

        normal = mod.build_license_metadata(
            license_name="cc-by", publication_type="article", venue="IEEE Transactions on Power Electronics", arxiv_id=None
        )
        self.assertFalse(normal["is_preprint"])
        self.assertEqual(normal["warnings"], [])


class TestRetryAndHttpFailures(unittest.TestCase):
    """Offline mocked HTTP tests for OpenAlex 429 retry and PDF 429/403/404 handling."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pmdos_oa_v018_http_")
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)

    def test_search_retries_429_and_records_retry_events(self):
        work = make_openalex_work("W901", title="Planar transformer loss measurement", pdf_url="https://example.test/a.pdf")
        body_ok = json.dumps({"meta": {"count": 1}, "results": [work]}).encode("utf-8")
        responses = [
            FakeStreamResponse(429, b"rate limited", {"Retry-After": "1"}),
            FakeStreamResponse(429, b"rate limited", {"Retry-After": "2"}),
            FakeStreamResponse(200, body_ok, {"Content-Type": "application/json"}),
        ]
        with mock.patch.object(mod.requests, "get", side_effect=responses) as mget, mock.patch.object(
            mod.time, "sleep"
        ) as msleep:
            res = mod.search_openalex_oa(query="planar transformer loss measurement", theme="t", rows=5, attempts=4)
        self.assertEqual(mget.call_count, 3)
        self.assertEqual([c.args[0] for c in msleep.call_args_list], [1.0, 2.0])
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["http_status"], 200)
        self.assertEqual(res["attempts"], 3)
        self.assertEqual(res["returned"], 1)
        self.assertEqual(res["oa_with_pdf"], 1)
        self.assertEqual(len(res["retry_events"]), 2)
        self.assertEqual([e["http_status"] for e in res["retry_events"]], [429, 429])
        self.assertEqual([e["delay_s"] for e in res["retry_events"]], [1.0, 2.0])
        self.assertEqual(res["results"][0]["candidate_id"], "W901")
        self.assertEqual(res["results"][0]["license"], "cc-by")
        self.assertIn("license_note", res["results"][0])

    def test_search_all_429_fails_with_status_and_history(self):
        responses = [FakeStreamResponse(429, b"rate limited", {"Retry-After": "120"}) for _ in range(2)]
        with mock.patch.object(mod.requests, "get", side_effect=responses), mock.patch.object(
            mod.time, "sleep"
        ) as msleep:
            res = mod.search_openalex_oa(query="q", theme="t", rows=5, attempts=2)
        self.assertEqual(res["status"], "FAILED")
        self.assertEqual(res["http_status"], 429)
        self.assertEqual(res["attempts"], 2)
        self.assertEqual(len(res["retry_events"]), 1)
        self.assertEqual(res["retry_events"][0]["http_status"], 429)
        self.assertEqual(res["retry_events"][0]["delay_s"], 30.0)  # clamped Retry-After
        self.assertIn("429", res["error"])
        self.assertEqual(res["results"], [])
        self.assertEqual(msleep.call_count, 1)

    def test_fetch_pdf_retries_429_then_succeeds(self):
        pdf = rich_paper_pdf("RETRY")
        dest = self.tmp_path / "W910.pdf"
        responses = [
            FakeStreamResponse(429, b"<html>slow down</html>", {"Content-Type": "text/html", "Retry-After": "1"}),
            FakeStreamResponse(200, pdf, {"Content-Type": "application/pdf"}),
        ]
        with mock.patch.object(mod.requests, "get", side_effect=responses) as mget, mock.patch.object(
            mod.time, "sleep"
        ) as msleep:
            info = mod.fetch_pdf("https://example.test/retry.pdf", dest)
        self.assertEqual(mget.call_count, 2)
        self.assertEqual(msleep.call_args_list, [mock.call(1.0)])
        self.assertTrue(info["ok_pdf"])
        self.assertEqual(info["http_status"], 200)
        self.assertEqual(info["attempts"], 2)
        self.assertEqual(len(info["retry_events"]), 1)
        self.assertEqual(info["retry_events"][0]["http_status"], 429)
        self.assertEqual(info["bytes"], len(pdf))
        self.assertEqual(info["sha256"], hashlib.sha256(pdf).hexdigest())
        self.assertEqual(dest.read_bytes(), pdf)

    def test_fetch_pdf_does_not_retry_403_or_404(self):
        for status in (403, 404):
            dest = self.tmp_path / f"W9{status}.pdf"
            body = b"<html>blocked</html>"
            with mock.patch.object(
                mod.requests, "get", side_effect=[FakeStreamResponse(status, body, {"Content-Type": "text/html"})]
            ) as mget, mock.patch.object(mod.time, "sleep") as msleep:
                info = mod.fetch_pdf("https://example.test/x.pdf", dest)
            self.assertEqual(mget.call_count, 1)
            self.assertEqual(msleep.call_count, 0)
            self.assertFalse(info["ok_pdf"])
            self.assertEqual(info["http_status"], status)
            self.assertEqual(info["attempts"], 1)
            self.assertEqual(info["retry_events"], [])
            self.assertIn(f"HTTP {status}", info["error"])
            self.assertTrue(dest.exists())
            self.assertEqual(info["bytes"], len(body))
            self.assertEqual(info["sha256"], hashlib.sha256(body).hexdigest())

    def test_fetch_pdf_exhausted_429_reports_last_status_and_body_hash(self):
        dest = self.tmp_path / "W920.pdf"
        bodies = [b"first 429 body", b"second 429 body"]
        responses = [
            FakeStreamResponse(429, b, {"Retry-After": "1"}) for b in bodies
        ]
        with mock.patch.object(mod.requests, "get", side_effect=responses), mock.patch.object(
            mod.time, "sleep"
        ) as msleep:
            info = mod.fetch_pdf("https://example.test/limited.pdf", dest, attempts=2)
        self.assertFalse(info["ok_pdf"])
        self.assertEqual(info["http_status"], 429)
        self.assertEqual(info["attempts"], 2)
        self.assertEqual(len(info["retry_events"]), 1)
        self.assertEqual(msleep.call_count, 1)
        self.assertEqual(info["bytes"], len(bodies[1]))
        self.assertEqual(info["sha256"], hashlib.sha256(bodies[1]).hexdigest())
        self.assertEqual(dest.read_bytes(), bodies[1])
        self.assertIn("429", info["error"])

    def test_fetch_pdf_200_html_not_retried(self):
        dest = self.tmp_path / "W930.pdf"
        body = b"<html>landing page</html>"
        with mock.patch.object(
            mod.requests, "get", side_effect=[FakeStreamResponse(200, body, {"Content-Type": "text/html"})]
        ) as mget, mock.patch.object(mod.time, "sleep") as msleep:
            info = mod.fetch_pdf("https://example.test/html.pdf", dest)
        self.assertEqual(mget.call_count, 1)
        self.assertEqual(msleep.call_count, 0)
        self.assertFalse(info["ok_pdf"])
        self.assertIn("%PDF-", info["error"])
        self.assertEqual(info["attempts"], 1)


class TestPriorExclusions(unittest.TestCase):
    def test_load_prior_exclusions_from_temp_literature_dir(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_oa_excl_") as tmp:
            lit = Path(tmp)
            (lit / "curated_benchmark_points_v014.jsonl").write_text(
                json.dumps({"doi": "10.1000/curated14"}) + "\n", encoding="utf-8"
            )
            (lit / "curated_benchmark_points_v015.jsonl").write_text(
                json.dumps({"doi": "10.1000/curated15"}) + "\n", encoding="utf-8"
            )
            (lit / "curated_benchmark_points_v016.jsonl").write_text(
                json.dumps({"doi": "10.1000/curated16"}) + "\n", encoding="utf-8"
            )
            (lit / "curated_benchmark_points_v017.jsonl").write_text(
                json.dumps({"doi": "10.1000/curated17"}) + "\n", encoding="utf-8"
            )
            (lit / "oa_case_extracts_v013.jsonl").write_text(
                json.dumps({"doi": "https://doi.org/10.1000/extracted"}) + "\n", encoding="utf-8"
            )
            (lit / "oa_case_manifest_v013.json").write_text(
                json.dumps(
                    {
                        "candidates": [
                            {"candidate_id": "W1", "doi": "10.1000/attempted", "disposition": "attempted_download_failed"},
                            {"candidate_id": "W2", "doi": "10.1000/selected", "disposition": "selected"},
                            {"candidate_id": "W3", "doi": "10.1000/extracted", "disposition": "attempted_no_snippets"},
                            {"candidate_id": "W4", "doi": None, "disposition": "attempted_download_failed"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (lit / "oa_benchmark_extracts_v015.jsonl").write_text(
                json.dumps({"doi": "https://doi.org/10.1000/extracted15", "openalex_id": "W10"})
                + "\n"
                + json.dumps({"doi": None, "openalex_id": "W11"})
                + "\n",
                encoding="utf-8",
            )
            (lit / "oa_benchmark_manifest_v015.json").write_text(
                json.dumps(
                    {
                        "papers": [{"candidate_id": "W12", "doi": "10.1000/paper15"}],
                        "failures": [
                            {"candidate_id": "W13", "doi": "10.1000/failed15", "stage": "download_failed"},
                            {"candidate_id": "W14", "doi": None, "stage": "download_failed"},
                        ],
                        "candidates": [
                            {"candidate_id": "W15", "doi": "10.1000/notattempted15", "disposition": "not_attempted"},
                            {"candidate_id": "W16", "doi": "10.1000/queued15", "disposition": "not_attempted"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            (lit / "oa_benchmark_extracts_v017.jsonl").write_text(
                json.dumps({"doi": "https://doi.org/10.1000/extracted17", "openalex_id": "W20"})
                + "\n"
                + json.dumps({"doi": None, "openalex_id": "W21"})
                + "\n",
                encoding="utf-8",
            )
            (lit / "oa_benchmark_manifest_v017.json").write_text(
                json.dumps(
                    {
                        "papers": [{"candidate_id": "W22", "doi": "10.1000/paper17"}],
                        "failures": [
                            {"candidate_id": "W23", "doi": "10.1000/failed17", "stage": "parse_failed"},
                            {"candidate_id": "W24", "doi": None, "stage": "download_failed"},
                        ],
                        "candidates": [
                            {"candidate_id": "W25", "doi": "10.1000/notattempted17", "disposition": "not_attempted"},
                            {"candidate_id": "W26", "doi": "10.1000/selected17", "disposition": "selected"},
                            {"candidate_id": "W27", "doi": "10.1000/attempted17", "disposition": "attempted_no_snippets"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            excl = mod.load_prior_exclusions(lit)
        dois, wids = excl["dois"], excl["openalex_ids"]
        self.assertEqual(dois["10.1000/curated14"], "already_curated_in_curated_benchmark_points_v014")
        self.assertEqual(dois["10.1000/curated15"], "already_curated_in_curated_benchmark_points_v015")
        self.assertEqual(dois["10.1000/curated16"], "already_curated_in_curated_benchmark_points_v016")
        self.assertEqual(dois["10.1000/curated17"], "already_curated_in_curated_benchmark_points_v017")
        self.assertEqual(dois["10.1000/extracted"], "already_extracted_in_oa_case_extracts_v013")
        self.assertTrue(dois["10.1000/attempted"].startswith("previously_attempted_in_oa_case_manifest_v013:"))
        self.assertNotIn("10.1000/selected", dois)
        self.assertEqual(dois["10.1000/extracted15"], "already_extracted_in_oa_benchmark_extracts_v015")
        self.assertEqual(wids["W11"], "already_extracted_in_oa_benchmark_extracts_v015")
        self.assertEqual(dois["10.1000/paper15"], "already_extracted_in_oa_benchmark_manifest_v015")
        self.assertTrue(dois["10.1000/failed15"].startswith("previously_attempted_in_oa_benchmark_manifest_v015:"))
        self.assertIn("W14", wids)
        self.assertNotIn("10.1000/notattempted15", dois)
        self.assertNotIn("W15", wids)
        self.assertNotIn("W16", wids)
        self.assertNotIn("W2", wids)
        self.assertEqual(dois["10.1000/extracted17"], "already_extracted_in_oa_benchmark_extracts_v017")
        self.assertEqual(wids["W21"], "already_extracted_in_oa_benchmark_extracts_v017")
        self.assertEqual(dois["10.1000/paper17"], "already_extracted_in_oa_benchmark_manifest_v017")
        self.assertEqual(wids["W22"], "already_extracted_in_oa_benchmark_manifest_v017")
        self.assertTrue(dois["10.1000/failed17"].startswith("previously_attempted_in_oa_benchmark_manifest_v017:"))
        self.assertIn("W24", wids)
        self.assertTrue(dois["10.1000/selected17"].startswith("previously_handled_in_oa_benchmark_manifest_v017:"))
        self.assertTrue(dois["10.1000/attempted17"].startswith("previously_handled_in_oa_benchmark_manifest_v017:"))
        self.assertNotIn("10.1000/notattempted17", dois)
        self.assertNotIn("W25", wids)
        self.assertNotIn("W2", wids)

    def test_load_prior_exclusions_missing_dir_is_empty(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_oa_excl_empty_") as tmp:
            self.assertEqual(mod.load_prior_exclusions(Path(tmp)), {"dois": {}, "openalex_ids": {}})


class TestSnippetExtraction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pmdos_oa_v018_test_")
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

    def test_default_limits_match_v018_task(self):
        self.assertEqual(mod.DEFAULT_MAX_SNIPPETS, 8)
        self.assertEqual(mod.DEFAULT_MAX_PAPERS, 6)
        self.assertEqual(mod.SCHEMA_VERSION, "0.1.8")
        self.assertEqual(mod.INTERPRETATION_STATUS, "UNVERIFIED_SNIPPET_NOT_CURATED")
        self.assertEqual(mod.EXTRACTS_NAME, "oa_benchmark_extracts_v018.jsonl")
        self.assertEqual(mod.MANIFEST_NAME, "oa_benchmark_manifest_v018.json")
        self.assertGreaterEqual(len(mod.DEFAULT_QUERY_SPECS), 6)
        self.assertLessEqual(len(mod.DEFAULT_QUERY_SPECS), 10)
        themes = {spec["theme"] for spec in mod.DEFAULT_QUERY_SPECS}
        self.assertEqual(
            themes,
            {
                "planar_thermal_loss_measurement",
                "pcb_winding_ac_resistance",
                "insulation_partial_discharge",
                "emc_parasitics",
                "via_thermal_current",
                "matrix_planar_transformer",
            },
        )
        self.assertEqual(mod.DEFAULT_WORK_DIR.name, "v018_oa_tmp")
        self.assertEqual(mod.DOC_REF, "docs/research/oa_benchmarks_v018.md")
        self.assertIn("insulation", mod.KEYWORD_PRIORITY)
        self.assertIn("emc_parasitics", mod.KEYWORD_PRIORITY)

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
                    "The core loss density of the ferrite was 45 mW/cm3 at 100 kHz.",
                    "A Dowell model was compared with the measured prototype at 100 kHz.",
                    "The case temperature rise was 18.8 °C at 180 W under forced cooling.",
                    "The LLC resonant converter prototype was tested at 180 W and 250 kHz.",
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

        res = mod.extract_snippets_from_pdf(pdf_path, max_snippets=8, char_limit=300)
        snippets = res["snippets"]
        self.assertLessEqual(len(snippets), 8)
        self.assertGreaterEqual(len(snippets), 6)
        self.assertEqual(res["page_count"], 5)
        self.assertEqual(res["pages_with_text"], 3)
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
        self.assertTrue(any(t.endswith("...") for t in texts))
        by_text = {s["snippet"]: s["keyword"] for s in snippets}
        self.assertTrue(any("45 mW/cm3" in t and kw == "core_loss" for t, kw in by_text.items()))
        self.assertTrue(any("Dowell model" in t and kw == "dowell" for t, kw in by_text.items()))
        self.assertTrue(any("temperature rise" in t and kw == "thermal" for t, kw in by_text.items()))
        p1 = [s for s in snippets if "12.5 mOhm" in s["snippet"] and s["page"] == 1]
        self.assertEqual(len(p1), 1)
        self.assertEqual(p1[0]["keyword"], "ac_resistance")

        # Default call cap is 8 snippets; a smaller explicit cap is honoured too.
        default_capped = mod.extract_snippets_from_pdf(pdf_path, char_limit=300)
        self.assertLessEqual(len(default_capped["snippets"]), 8)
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
        res = mod.extract_snippets_from_pdf(pdf_path, max_snippets=8, max_pages=1)
        self.assertEqual(res["pages_scanned"], 1)
        self.assertEqual(res["pages_with_text"], 1)
        self.assertTrue(res["snippets"])
        self.assertTrue(all(s["page"] == 1 for s in res["snippets"]))

    def test_insulation_emc_keywords_and_via_preposition_not_mislabeled(self):
        pdf_bytes = make_pdf_bytes(
            [
                [
                    "Insulation, EMC and via test page.",
                    "The partial discharge inception voltage of the insulation was 3.2 kV at 50 Hz.",
                    "The planar transformer achieved 12 dB common-mode noise reduction with an electrostatic shield.",
                    "The parasitic capacitance between primary and secondary windings was 45 pF at 100 kHz.",
                    "The converter suppressed oscillations via the proposed control method, reaching 3.31% error at 180 W.",
                    "Two thermal vias reduced the case temperature rise to 18.8 °C at 180 W.",
                ]
            ]
        )
        pdf_path = self.tmp_path / "insulation_emc.pdf"
        pdf_path.write_bytes(pdf_bytes)
        res = mod.extract_snippets_from_pdf(pdf_path, max_snippets=8, char_limit=300)
        snippets = res["snippets"]
        by_kw: dict[str, list[str]] = {}
        for s in snippets:
            self.assertLessEqual(len(s["snippet"]), 300)
            by_kw.setdefault(s["keyword"], []).append(s["snippet"])
        self.assertTrue(any("3.2 kV" in t for t in by_kw.get("insulation", [])))
        self.assertTrue(any("12 dB" in t for t in by_kw.get("emc_parasitics", [])))
        self.assertTrue(any("45 pF" in t for t in by_kw.get("emc_parasitics", [])))
        self.assertTrue(any("thermal vias" in t for t in by_kw.get("via", [])))
        # "via the proposed control method" is an English preposition, not a PCB via.
        self.assertFalse(any("3.31%" in s["snippet"] for s in snippets))

    def test_blank_pdf_reports_no_text_layer(self):
        pdf_path = self.tmp_path / "blank.pdf"
        pdf_path.write_bytes(make_pdf_bytes([[]]))
        res = mod.extract_snippets_from_pdf(pdf_path, max_snippets=8)
        self.assertEqual(res["pages_scanned"], 1)
        self.assertEqual(res["pages_with_text"], 0)
        self.assertEqual(res["snippets"], [])


class TestRunExtractionOffline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pmdos_oa_v018_run_")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.out_dir = self.base / "out"
        self.work_dir = self.base / "work"

    def _read_records(self) -> list[dict]:
        path = self.out_dir / mod.EXTRACTS_NAME
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_portable_work_dir_label_never_returns_absolute_path(self):
        outside = Path(tempfile.gettempdir()) / "v018_oa_tmp"
        label = mod.portable_work_dir_label(outside)
        self.assertEqual(label, "<TEMP>/v018_oa_tmp")
        self.assertFalse(ABS_DRIVE_RE.search(label))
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
                make_openalex_work("W301", title="Planar transformer winding loss and AC resistance", pdf_url="https://example.test/a.pdf", doi="10.1000/a", year=2025),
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
                    work_type="preprint",
                    venue="TechRxiv",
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
                {"query": "query one", "theme": "planar_loss_measurement"},
                {"query": "query two", "theme": "pcb_winding_ac_resistance"},
            ],
            rows_per_query=10,
            max_papers=2,
            min_papers=2,
            max_snippets=4,
            max_download_attempts=6,
            min_candidate_score=0.0,
            exclude_dois={},
            exclude_openalex_ids={},
            search_fn=search_fn,
            download_fn=download_fn,
            retrieved_at=FIXED_RETRIEVED_AT,
        )
        self.assertEqual(search_fn.calls, ["query one", "query two"])
        self.assertEqual(manifest["schema_version"], "0.1.8")
        self.assertEqual(manifest["status"], "OK")
        self.assertEqual(manifest["interpretation_status"], "UNVERIFIED_SNIPPET_NOT_CURATED")
        self.assertEqual(manifest["counts"]["queries_total"], 2)
        self.assertEqual(manifest["counts"]["queries_ok"], 2)
        self.assertEqual(manifest["counts"]["papers_selected"], 2)
        self.assertEqual(manifest["counts"]["download_attempts"], 2)
        self.assertEqual(manifest["counts"]["failures_total"], 0)
        self.assertEqual(manifest["counts"]["snippets_total"], 8)
        self.assertEqual(manifest["counts"]["warnings_total"], 8)  # 4 snippets x 2 flags for W303
        self.assertEqual(manifest["counts"]["snippets_with_caution_flags"], 4)
        self.assertEqual(manifest["stop_reason"], "max_papers_reached")
        self.assertEqual(manifest["parse"]["succeeded"], 2)
        self.assertEqual(manifest["downloads"]["attempted"], 2)
        self.assertEqual(manifest["downloads"]["pdf_downloaded_ok"], 2)
        self.assertEqual(manifest["downloads"]["http_status_counts"], {"200": 2})
        # Non-OA and no-pdf entries are not candidates.
        cand_ids = {c["candidate_id"] for c in manifest["candidates"]}
        self.assertEqual(cand_ids, {"W301", "W303"})
        self.assertEqual(len(manifest["papers"]), 2)
        self.assertEqual(manifest["parameters"]["max_snippets_per_paper"], 4)
        self.assertEqual(manifest["parameters"]["exclude_prior_version_dois"], [])
        self.assertEqual(manifest["parameters"]["exclude_prior_version_openalex_ids"], [])

        # Every downloaded file is deleted, verified absent, and recorded with size/hash.
        cleanup = manifest["cleanup"]
        expected_work_label = f"<TEMP>/{self.work_dir.name}"
        self.assertEqual(cleanup["work_dir"], expected_work_label)
        self.assertIn("path_convention", cleanup)
        self.assertFalse(ABS_DRIVE_RE.search(cleanup["work_dir"]))
        self.assertNotIn("\\", cleanup["work_dir"])
        self.assertTrue(cleanup["all_files_verified_absent"])
        self.assertTrue(cleanup["verified_absent_after_run"])
        self.assertEqual(cleanup["deleted_file_count"], 2)
        self.assertEqual(cleanup["remaining_files_in_work_dir"], [])
        self.assertEqual(cleanup["stale_files_removed_before_attempt"], [])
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
            self.assertEqual(rec["path"], f"{expected_work_label}/{filename}")
            self.assertFalse(ABS_DRIVE_RE.search(rec["path"]))
            self.assertNotIn("\\", rec["path"])
            self.assertFalse((self.work_dir / filename).exists())
        self.assertEqual(manifest["outputs"], {"extracts": mod.EXTRACTS_NAME, "manifest": mod.MANIFEST_NAME})
        manifest_text = (self.out_dir / mod.MANIFEST_NAME).read_text(encoding="utf-8")
        self.assertIsNone(ABS_DRIVE_RE.search(manifest_text))

        # JSONL output and snippet schema.
        extracts_path = self.out_dir / mod.EXTRACTS_NAME
        manifest_path = self.out_dir / mod.MANIFEST_NAME
        self.assertTrue(extracts_path.exists())
        self.assertTrue(manifest_path.exists())
        self.assertEqual(json.loads(manifest_path.read_text(encoding="utf-8")), manifest)
        extracts_text = extracts_path.read_text(encoding="utf-8")
        self.assertIsNone(ABS_DRIVE_RE.search(extracts_text))
        records = self._read_records()
        self.assertEqual(len(records), 8)
        record_ids = {r["record_id"] for r in records}
        self.assertEqual(len(record_ids), 8)
        by_sha: dict[str, list[dict]] = {}
        for rec in records:
            self.assertEqual(set(rec.keys()), EXPECTED_FIELDS)
            self.assertTrue(REQUIRED_TASK_FIELDS.issubset(rec.keys()))
            self.assertTrue(REQUIRED_F01_FIELDS.issubset(rec.keys()))
            self.assertEqual(rec["source_type"], "openalex_oa_pdf_snippet")
            self.assertEqual(rec["status"], "UNVERIFIED")
            self.assertEqual(rec["interpretation_status"], "UNVERIFIED_SNIPPET_NOT_CURATED")
            self.assertEqual(rec["retrieved_at"], FIXED_RETRIEVED_AT)
            self.assertEqual(rec["doc_ref"], "docs/research/oa_benchmarks_v018.md")
            self.assertTrue(rec["pdf_deleted"])
            self.assertLessEqual(len(rec["authors"]), 6)
            quote = rec["quote"]
            self.assertLessEqual(len(quote), 300)
            self.assertGreater(len(quote), 0)
            self.assertEqual(rec["quote_char_count"], len(quote))
            self.assertRegex(rec["pdf_sha256"], r"^[0-9a-f]{64}$")
            self.assertRegex(rec["openalex_id"], r"^W\d+$")
            self.assertEqual(rec["openalex_url"], f"https://openalex.org/{rec['openalex_id']}")
            self.assertTrue(rec["oa_url"].startswith("https://"))
            self.assertIsInstance(rec["page"], int)
            self.assertGreaterEqual(rec["page"], 1)
            self.assertIn(rec["keyword"], mod.KEYWORD_PRIORITY)
            self.assertIn("not a validated benchmark", rec["usage"])
            self.assertIsInstance(rec["license_note"], str)
            self.assertGreater(len(rec["license_note"]), 20)
            self.assertIsInstance(rec["caution"], str)
            self.assertIn("not a curated benchmark", rec["caution"])
            self.assertIsInstance(rec["warnings"], list)
            self.assertIsInstance(rec["is_preprint"], bool)
            by_sha.setdefault(rec["pdf_sha256"], []).append(rec)
        self.assertEqual(set(by_sha), {hashlib.sha256(pdf_a).hexdigest(), hashlib.sha256(pdf_b).hexdigest()})
        for sha, group in by_sha.items():
            self.assertEqual(len(group), 4)  # max_snippets=4 enforced per paper
            self.assertEqual(len({g["title"] for g in group}), 1)
            self.assertEqual(len({g["openalex_id"] for g in group}), 1)
        cc_records = [r for r in records if r["openalex_id"] == "W301"]
        self.assertEqual(len(cc_records), 4)
        for r in cc_records:
            self.assertEqual(r["license"], "cc-by")
            self.assertEqual(r["publication_type"], "article")
            self.assertFalse(r["is_preprint"])
            self.assertEqual(r["warnings"], [])
            self.assertIn("attribution required", r["license_note"])
            self.assertEqual(r["venue"], "Journal of Synthetic Tests")
        arxiv_records = [r for r in records if r["openalex_id"] == "W303"]
        self.assertEqual(len(arxiv_records), 4)
        self.assertTrue(all(r["license"] == "other-oa" for r in arxiv_records))
        self.assertTrue(all(r["doi"] == "10.48550/arXiv.2101.00001" for r in arxiv_records))
        self.assertTrue(all(r["arxiv_id"] == "2101.00001" for r in arxiv_records))
        self.assertTrue(all(r["venue"] == "TechRxiv" for r in arxiv_records))
        for r in arxiv_records:
            self.assertTrue(r["is_preprint"])
            self.assertEqual(r["publication_type"], "preprint")
            self.assertEqual(r["warnings"], ["license_other_oa_terms_unverified", "preprint_not_peer_reviewed"])
            self.assertIn("other-oa", r["license_note"])
            self.assertIn("Preprint", r["caution"])
            self.assertIn("unverified terms", r["caution"])
        self.assertTrue(all(len(r["authors"]) == 6 for r in records))
        # Every paper item in the manifest is a 1:1 match with a cleanup file hash.
        papers_by_sha = {p["pdf_sha256"]: p for p in manifest["papers"]}
        self.assertEqual(set(papers_by_sha), set(by_sha))
        self.assertEqual(set(papers_by_sha), {f["sha256"] for f in cleanup["files"] if f["bytes"] > 0} - {None})
        for sha, paper in papers_by_sha.items():
            self.assertEqual(paper["snippet_count"], 4)
            self.assertEqual(paper["snippet_count"], len(by_sha[sha]))
            self.assertTrue(paper["pdf_deleted"])
            self.assertEqual(paper["pages_with_text"], 1)
            self.assertIn("license_note", paper)
            self.assertIn("caution", paper)
            self.assertIn("warnings", paper)
            self.assertIn("publication_type", paper)
            self.assertIn("is_preprint", paper)
        self.assertFalse(papers_by_sha[hashlib.sha256(pdf_a).hexdigest()]["is_preprint"])
        self.assertTrue(papers_by_sha[hashlib.sha256(pdf_b).hexdigest()]["is_preprint"])
        self.assertEqual(papers_by_sha[hashlib.sha256(pdf_b).hexdigest()]["warnings"], ["license_other_oa_terms_unverified", "preprint_not_peer_reviewed"])

    def test_missing_and_restricted_license_are_recorded_per_row(self):
        pdf_none = rich_paper_pdf("NONE")
        pdf_nc = rich_paper_pdf("NC")
        works = [
            make_openalex_work(
                "W305",
                title="Planar transformer core loss measurement no license",
                pdf_url="https://example.test/none.pdf",
                license_name=None,
                doi=None,
            ),
            make_openalex_work(
                "W306",
                title="Planar transformer AC resistance restricted license",
                pdf_url="https://example.test/nc.pdf",
                license_name="cc-by-nc-nd",
                doi="10.1000/nc",
            ),
        ]
        manifest = mod.run_extraction(
            out_dir=self.out_dir,
            work_dir=self.work_dir,
            query_specs=[{"query": "q", "theme": "t"}],
            max_papers=2,
            min_papers=2,
            max_snippets=2,
            max_download_attempts=4,
            min_candidate_score=0.0,
            exclude_dois={},
            exclude_openalex_ids={},
            search_fn=make_fake_search({"q": works}),
            download_fn=make_fake_download({"https://example.test/none.pdf": pdf_none, "https://example.test/nc.pdf": pdf_nc}),
            retrieved_at=FIXED_RETRIEVED_AT,
        )
        self.assertEqual(manifest["status"], "OK")
        records = self._read_records()
        self.assertEqual(len(records), 4)
        none_recs = [r for r in records if r["openalex_id"] == "W305"]
        nc_recs = [r for r in records if r["openalex_id"] == "W306"]
        self.assertEqual(len(none_recs), 2)
        self.assertEqual(len(nc_recs), 2)
        for r in none_recs:
            self.assertIsNone(r["license"])
            self.assertEqual(r["warnings"], ["license_missing_openalex_metadata_only"])
            self.assertIn("metadata-only", r["license_note"])
            self.assertIn("No license reported by OpenAlex (null)", r["caution"])
        for r in nc_recs:
            self.assertEqual(r["license"], "cc-by-nc-nd")
            self.assertEqual(r["warnings"], ["license_restricted_cc_by_nc_nd"])
            self.assertIn("non-commercial, no-derivatives", r["license_note"])
            self.assertIn("License cc-by-nc-nd restricts reuse", r["caution"])
            self.assertEqual(r["publication_type"], "article")
            self.assertFalse(r["is_preprint"])
        self.assertIsNone(none_recs[0]["doi"])
        self.assertEqual(manifest["counts"]["warnings_total"], 4)
        self.assertEqual(manifest["counts"]["snippets_with_caution_flags"], 4)

    def test_default_max_eight_snippets_per_paper(self):
        payload = rich_paper_pdf("EIGHT")
        works = [
            make_openalex_work(
                "W350",
                title="Planar transformer winding loss AC resistance core loss Dowell",
                pdf_url="https://example.test/eight.pdf",
                doi="10.1000/eight",
            )
        ]
        manifest = mod.run_extraction(
            out_dir=self.out_dir,
            work_dir=self.work_dir,
            query_specs=[{"query": "q", "theme": "t"}],
            max_papers=1,
            min_papers=1,
            max_download_attempts=2,
            min_candidate_score=0.0,
            exclude_dois={},
            search_fn=make_fake_search({"q": works}),
            download_fn=make_fake_download({"https://example.test/eight.pdf": payload}),
            retrieved_at=FIXED_RETRIEVED_AT,
        )
        records = self._read_records()
        self.assertEqual(len(records), 8)  # default max_snippets == 8
        self.assertEqual(manifest["counts"]["snippets_total"], 8)
        self.assertEqual(manifest["papers"][0]["snippet_count"], 8)
        self.assertTrue(all(len(r["quote"]) <= 300 for r in records))
        self.assertEqual([r["record_id"] for r in records], [f"oa-v018-W350-{i:02d}" for i in range(1, 9)])

    def test_prior_version_exclusion_skips_download_and_is_recorded(self):
        pdf_ok = rich_paper_pdf("KEEP")
        payloads = {"https://example.test/keep.pdf": pdf_ok}
        works = [
            make_openalex_work("W360", title="Planar transformer winding loss already curated", pdf_url="https://example.test/old.pdf", doi="10.1000/old.1"),
            make_openalex_work("W361", title="Planar transformer AC resistance new paper", pdf_url="https://example.test/keep.pdf", doi="10.1000/new.1"),
            make_openalex_work("W362", title="Planar transformer no doi already extracted", pdf_url="https://example.test/nodoi.pdf", doi=None),
        ]
        seen_urls: list[str] = []

        def tracking_download(url: str, dest: Path, **kwargs):
            seen_urls.append(url)
            return make_fake_download(payloads)(url, dest, **kwargs)

        manifest = mod.run_extraction(
            out_dir=self.out_dir,
            work_dir=self.work_dir,
            query_specs=[{"query": "q", "theme": "t"}],
            max_papers=2,
            min_papers=1,
            max_snippets=2,
            max_download_attempts=4,
            min_candidate_score=0.0,
            exclude_dois={"10.1000/old.1": "already_curated_in_curated_benchmark_points_v014"},
            exclude_openalex_ids={"W362": "already_extracted_in_oa_benchmark_extracts_v015"},
            search_fn=make_fake_search({"q": works}),
            download_fn=tracking_download,
            retrieved_at=FIXED_RETRIEVED_AT,
        )
        self.assertEqual(seen_urls, ["https://example.test/keep.pdf"])
        self.assertEqual(manifest["counts"]["candidates_total"], 3)
        self.assertEqual(manifest["counts"]["candidates_excluded_prior_version"], 2)
        self.assertEqual(manifest["counts"]["papers_selected"], 1)
        self.assertEqual(manifest["attempt_queue_order"], ["W361"])
        by_id = {c["candidate_id"]: c for c in manifest["candidates"]}
        self.assertEqual(by_id["W360"]["disposition"], "excluded_prior_version")
        self.assertEqual(by_id["W360"]["excluded_reason"], "already_curated_in_curated_benchmark_points_v014")
        self.assertEqual(by_id["W362"]["disposition"], "excluded_prior_version")
        self.assertEqual(by_id["W362"]["excluded_reason"], "already_extracted_in_oa_benchmark_extracts_v015")
        self.assertEqual(by_id["W361"]["disposition"], "selected")
        self.assertEqual(len(manifest["excluded_known_candidates"]), 2)
        self.assertEqual(manifest["parameters"]["exclude_prior_version_dois"], ["10.1000/old.1"])
        self.assertEqual(manifest["parameters"]["exclude_prior_version_openalex_ids"], ["W362"])
        self.assertEqual(manifest["cleanup"]["deleted_file_count"], 1)
        self.assertEqual(list(self.work_dir.iterdir()), [])
        records = self._read_records()
        self.assertEqual(len(records), 2)
        self.assertTrue(all(r["openalex_id"] == "W361" for r in records))

    def test_failure_handling_download_invalid_pdf_no_text_and_no_snippets_recorded_and_cleaned(self):
        good_pdf = rich_paper_pdf("GOOD")
        bad_payload = b"<html><body>Forbidden</body></html>"
        rate_payload = b"<html><body>Too Many Requests</body></html>"
        not_pdf = b"<html><body>landing page, not a PDF</body></html>"
        corrupt_pdf = b"%PDF-1.7\nthis is not a structurally valid pdf\n"
        blank_pdf = make_pdf_bytes([[""]])  # valid PDF with no text layer
        plain_pdf = make_pdf_bytes([["Qualitative discussion only, with no numbers and no technical keywords here."]])
        payloads = {
            "https://example.test/good.pdf": good_pdf,
            "https://example.test/corrupt.pdf": corrupt_pdf,
            "https://example.test/blank.pdf": blank_pdf,
            "https://example.test/plain.pdf": plain_pdf,
        }
        failures = {
            "https://example.test/403.pdf": {
                "body": bad_payload,
                "http_status": 403,
                "content_type": "text/html",
                "error": "HTTP 403",
            },
            "https://example.test/429.pdf": {
                "body": rate_payload,
                "http_status": 429,
                "content_type": "text/html",
                "error": "HTTP 429",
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
            make_openalex_work("W403", title="Planar transformer winding loss corrupt pdf", pdf_url="https://example.test/corrupt.pdf"),
            make_openalex_work("W404", title="Planar transformer winding loss blank pdf", pdf_url="https://example.test/blank.pdf"),
            make_openalex_work("W405", title="Planar transformer winding loss plain pdf", pdf_url="https://example.test/plain.pdf"),
            make_openalex_work("W407", title="Planar transformer winding loss rate limited pdf", pdf_url="https://example.test/429.pdf"),
            make_openalex_work("W406", title="Planar transformer winding loss good pdf", pdf_url="https://example.test/good.pdf"),
        ]
        manifest = mod.run_extraction(
            out_dir=self.out_dir,
            work_dir=self.work_dir,
            query_specs=[{"query": "q", "theme": "t"}],
            max_papers=2,
            min_papers=1,
            max_snippets=3,
            max_download_attempts=10,
            min_candidate_score=0.0,
            exclude_dois={},
            search_fn=make_fake_search({"q": works}),
            download_fn=make_fake_download(payloads, failures),
            retrieved_at=FIXED_RETRIEVED_AT,
        )
        self.assertEqual(manifest["status"], "OK")
        self.assertEqual(manifest["counts"]["download_attempts"], 7)
        self.assertEqual(manifest["counts"]["papers_selected"], 1)
        self.assertEqual(manifest["downloads"]["failed"], 3)  # 403 + 429 + HTML-200
        self.assertEqual(manifest["parse"]["succeeded"], 1)
        self.assertEqual(manifest["parse"]["failed"], 3)
        self.assertEqual(manifest["parse"]["no_text_layer"], 1)
        self.assertEqual(manifest["parse"]["no_matching_snippets"], 1)
        self.assertEqual(manifest["parse"]["delete_failed"], 0)
        self.assertEqual(manifest["counts"]["failures_total"], 6)
        self.assertEqual(manifest["downloads"]["http_status_counts"], {"403": 1, "200": 5, "429": 1})
        failed = {f["candidate_id"]: f for f in manifest["failures"]}
        self.assertEqual(set(failed), {"W401", "W402", "W403", "W404", "W405", "W407"})
        self.assertEqual(failed["W401"]["stage"], "download_failed")
        self.assertEqual(failed["W401"]["http_status"], 403)
        self.assertIn("403", failed["W401"]["error"])
        self.assertEqual(failed["W407"]["stage"], "download_failed")
        self.assertEqual(failed["W407"]["http_status"], 429)
        self.assertIn("429", failed["W407"]["error"])
        self.assertEqual(failed["W402"]["stage"], "download_failed")
        self.assertIn("%PDF-", failed["W402"]["error"])
        self.assertEqual(failed["W403"]["stage"], "parse_failed")
        self.assertEqual(failed["W404"]["stage"], "parse_failed")
        self.assertIn("no extractable text layer", failed["W404"]["error"])
        self.assertEqual(failed["W405"]["stage"], "parse_failed")
        self.assertIn("no numeric/keyword snippets", failed["W405"]["error"])
        for f in manifest["failures"]:
            self.assertIn("license", f)
            self.assertIn("publication_type", f)
            self.assertIn("is_preprint", f)
        # All seven files (6 failures + 1 parsed) were deleted and hashed.
        cleanup = manifest["cleanup"]
        self.assertTrue(cleanup["all_files_verified_absent"])
        self.assertTrue(cleanup["verified_absent_after_run"])
        self.assertEqual(cleanup["deleted_file_count"], 7)
        self.assertEqual(cleanup["work_dir"], f"<TEMP>/{self.work_dir.name}")
        self.assertTrue(
            all(f["path"].startswith(f"<TEMP>/{self.work_dir.name}/") and not Path(f["path"]).is_absolute() for f in cleanup["files"])
        )
        self.assertEqual(list(self.work_dir.iterdir()), [])
        self.assertEqual(
            cleanup["total_bytes_deleted"],
            len(good_pdf)
            + len(bad_payload)
            + len(rate_payload)
            + len(not_pdf)
            + len(corrupt_pdf)
            + len(blank_pdf)
            + len(plain_pdf),
        )
        self.assertEqual(cleanup["total_pdf_bytes_successfully_parsed"], len(good_pdf))
        records = self._read_records()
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
            exclude_dois={},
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
        self.assertEqual(manifest["papers"], [])
        self.assertEqual((self.out_dir / mod.EXTRACTS_NAME).read_text(encoding="utf-8"), "")
        self.assertEqual(manifest["cleanup"]["total_bytes_deleted"], len(payload))
        self.assertTrue(manifest["cleanup"]["all_files_verified_absent"])
        self.assertEqual(list(self.work_dir.iterdir()), [])

    def test_search_failures_are_recorded_not_fabricated(self):
        def failing_search(*, query: str, theme: str, rows: int = 10):
            raise RuntimeError("simulated network outage")

        manifest = mod.run_extraction(
            out_dir=self.out_dir,
            work_dir=self.work_dir,
            query_specs=[{"query": "q1", "theme": "t1"}, {"query": "q2", "theme": "t1"}],
            max_papers=2,
            min_papers=1,
            exclude_dois={},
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
            exclude_dois={},
            search_fn=make_fake_search({"q1": [work], "q2": [copy.deepcopy(work)]}),
            download_fn=make_fake_download({"https://example.test/a.pdf": pdf_a}),
            retrieved_at=FIXED_RETRIEVED_AT,
        )
        self.assertEqual(manifest["counts"]["candidates_total"], 1)
        self.assertEqual(manifest["candidates"][0]["matched_queries"], ["q1", "q2"])
        self.assertEqual(manifest["counts"]["download_attempts"], 1)
        self.assertEqual(manifest["counts"]["papers_selected"], 1)

    def test_delete_failure_blocks_selection_and_is_visible(self):
        pdf = rich_paper_pdf("KEEP")
        works = [make_openalex_work("W701", title="Planar transformer winding loss cleanup fails", pdf_url="https://example.test/keep.pdf")]

        def failing_delete(dest: Path, **kwargs):
            # Simulate a failed unlink: hash/size are recorded but the file stays on disk.
            existed = dest.exists()
            return {
                "attempt_index": kwargs["attempt_index"],
                "candidate_id": kwargs["candidate_id"],
                "filename": dest.name,
                "path": f"{kwargs['portable_dir_label']}/{dest.name}",
                "bytes": dest.stat().st_size if existed else 0,
                "sha256": mod.sha256_file(dest) if existed else None,
                "existed_before_delete": existed,
                "deleted": False,
                "verified_absent": False,
                "deleted_at": FIXED_RETRIEVED_AT,
                "error": "simulated unlink failure",
            }

        with mock.patch.object(mod, "_delete_and_record", side_effect=failing_delete):
            manifest = mod.run_extraction(
                out_dir=self.out_dir,
                work_dir=self.work_dir,
                query_specs=[{"query": "q", "theme": "t"}],
                max_papers=1,
                min_papers=1,
                max_snippets=2,
                max_download_attempts=1,
                min_candidate_score=0.0,
                exclude_dois={},
                search_fn=make_fake_search({"q": works}),
                download_fn=make_fake_download({"https://example.test/keep.pdf": pdf}),
                retrieved_at=FIXED_RETRIEVED_AT,
            )
        self.assertEqual(manifest["status"], "NO_DATA")
        self.assertEqual(manifest["counts"]["papers_selected"], 0)
        self.assertEqual(manifest["counts"]["snippets_total"], 0)
        self.assertEqual(manifest["parse"]["delete_failed"], 1)
        self.assertEqual(manifest["downloads"]["details"][0]["stage"], "delete_failed")
        self.assertEqual(manifest["candidates"][0]["disposition"], "attempted_delete_failed")
        self.assertFalse(manifest["cleanup"]["all_files_verified_absent"])
        self.assertFalse(manifest["cleanup"]["verified_absent_after_run"])
        self.assertEqual(manifest["cleanup"]["remaining_files_in_work_dir"], ["W701.pdf"])
        self.assertEqual(manifest["cleanup"]["deleted_file_count"], 0)
        self.assertEqual((self.out_dir / mod.EXTRACTS_NAME).read_text(encoding="utf-8"), "")
        self.assertTrue((self.work_dir / "W701.pdf").exists())  # temp dir is cleaned by TemporaryDirectory


class TestPersistedV018Outputs(unittest.TestCase):
    """Read-only schema check of the real V0.1.8 outputs when they exist."""

    def test_persisted_outputs_schema_if_present(self):
        extracts = ROOT / "datasets" / "literature" / "oa_benchmark_extracts_v018.jsonl"
        manifest_path = ROOT / "datasets" / "literature" / "oa_benchmark_manifest_v018.json"
        if not (extracts.exists() and manifest_path.exists()):
            self.skipTest("persisted V0.1.8 OA benchmark extracts not generated yet")
        manifest_raw = manifest_path.read_text(encoding="utf-8")
        extracts_raw = extracts.read_text(encoding="utf-8")
        manifest = json.loads(manifest_raw)
        records = [json.loads(line) for line in extracts_raw.splitlines() if line.strip()]
        self.assertEqual(manifest["schema_version"], "0.1.8")
        self.assertEqual(manifest["interpretation_status"], "UNVERIFIED_SNIPPET_NOT_CURATED")
        self.assertEqual(manifest["source_type"], "openalex_oa_pdf_snippet")
        self.assertEqual(manifest["doc_ref"], "docs/research/oa_benchmarks_v018.md")
        self.assertEqual(manifest["interpretation_status"], mod.INTERPRETATION_STATUS)
        self.assertEqual(manifest["counts"]["snippets_total"], len(records))
        self.assertGreaterEqual(len(records), 1)
        self.assertEqual(manifest["downloads"]["attempted"], len(manifest["downloads"]["details"]))
        self.assertEqual(manifest["downloads"]["attempted"], manifest["counts"]["download_attempts"])
        self.assertEqual(
            manifest["downloads"]["failed"] + manifest["parse"]["failed"] + manifest["parse"]["delete_failed"] + manifest["parse"]["succeeded"],
            manifest["downloads"]["attempted"],
        )
        self.assertEqual(manifest["counts"]["failures_total"], len(manifest["failures"]))
        self.assertEqual(manifest["counts"]["papers_selected"], len(manifest["papers"]))
        self.assertGreaterEqual(manifest["counts"]["queries_ok"], 6)
        self.assertEqual(manifest["counts"]["queries_total"], len(manifest["queries"]))
        self.assertLessEqual(manifest["counts"]["papers_selected"], manifest["parameters"]["max_papers"])
        self.assertLessEqual(manifest["parameters"]["max_snippets_per_paper"], 8)
        self.assertEqual(manifest["outputs"]["extracts"], "datasets/literature/oa_benchmark_extracts_v018.jsonl")
        self.assertEqual(manifest["outputs"]["manifest"], "datasets/literature/oa_benchmark_manifest_v018.json")

        cleanup = manifest["cleanup"]
        self.assertTrue(cleanup["all_files_verified_absent"])
        self.assertTrue(cleanup["verified_absent_after_run"])
        self.assertEqual(cleanup["remaining_files_in_work_dir"], [])
        self.assertEqual(cleanup["work_dir"], "<TEMP>/v018_oa_tmp")
        self.assertFalse(ABS_DRIVE_RE.search(cleanup["work_dir"]))
        self.assertNotIn("\\", cleanup["work_dir"])
        self.assertTrue(cleanup.get("path_convention"))
        self.assertEqual(cleanup["total_bytes_deleted"], sum(int(f["bytes"]) for f in cleanup["files"]))
        self.assertEqual(cleanup["deleted_file_count"], len(cleanup["files"]))
        # No host-specific absolute drive paths may be persisted anywhere in the outputs.
        self.assertIsNone(ABS_DRIVE_RE.search(manifest_raw))
        self.assertIsNone(ABS_DRIVE_RE.search(extracts_raw))

        per_pdf: dict[str, list[dict]] = {}
        record_ids = set()
        for rec in records:
            self.assertEqual(set(rec.keys()), EXPECTED_FIELDS)
            self.assertTrue(REQUIRED_TASK_FIELDS.issubset(rec.keys()))
            self.assertTrue(REQUIRED_F01_FIELDS.issubset(rec.keys()))
            self.assertNotIn(rec["record_id"], record_ids)
            record_ids.add(rec["record_id"])
            self.assertEqual(rec["source_type"], "openalex_oa_pdf_snippet")
            self.assertEqual(rec["status"], "UNVERIFIED")
            self.assertEqual(rec["interpretation_status"], "UNVERIFIED_SNIPPET_NOT_CURATED")
            self.assertTrue(rec["pdf_deleted"])
            self.assertFalse(re.search(r"[A-Za-z]:[\\/]", rec["quote"]))
            self.assertLessEqual(len(rec["quote"]), 300)
            self.assertGreater(len(rec["quote"]), 0)
            self.assertEqual(rec["quote_char_count"], len(rec["quote"]))
            self.assertGreaterEqual(rec["page"], 1)
            self.assertIsInstance(rec["page"], int)
            self.assertLessEqual(len(rec["authors"]), 6)
            self.assertIn(rec["keyword"], mod.KEYWORD_PRIORITY)
            self.assertRegex(rec["pdf_sha256"], r"^[0-9a-f]{64}$")
            self.assertGreater(rec["pdf_bytes"], 0)
            self.assertTrue(rec["oa_url"].startswith("http"))
            self.assertIsInstance(rec["license_note"], str)
            self.assertGreater(len(rec["license_note"]), 20)
            self.assertIsInstance(rec["caution"], str)
            self.assertGreater(len(rec["caution"]), 20)
            self.assertIn("not a curated benchmark", rec["caution"])
            self.assertIsInstance(rec["warnings"], list)
            self.assertTrue(all(isinstance(w, str) for w in rec["warnings"]))
            self.assertIn("publication_type", rec)
            self.assertIsInstance(rec["is_preprint"], bool)
            if rec["is_preprint"]:
                self.assertIn("preprint_not_peer_reviewed", rec["warnings"])
            if rec["license"] is None:
                self.assertIn("license_missing_openalex_metadata_only", rec["warnings"])
            dt = datetime.fromisoformat(rec["retrieved_at"])
            self.assertIsNotNone(dt.tzinfo)
            per_pdf.setdefault(rec["pdf_sha256"], []).append(rec)
        papers = {p["pdf_sha256"]: p for p in manifest["papers"]}
        self.assertEqual(set(per_pdf), set(papers))
        self.assertEqual(len(papers), manifest["counts"]["papers_selected"])
        for sha, group in per_pdf.items():
            self.assertLessEqual(len(group), 8)
            self.assertEqual(len(group), papers[sha]["snippet_count"])
            self.assertEqual(len({(g["title"], g["doi"], g["openalex_id"]) for g in group}), 1)
            self.assertTrue(papers[sha]["pdf_deleted"])
            self.assertGreater(papers[sha]["pdf_bytes"], 0)
            self.assertEqual(papers[sha]["pdf_bytes"], group[0]["pdf_bytes"])
            for field in ("license", "license_note", "caution", "warnings", "publication_type", "is_preprint", "venue"):
                self.assertIn(field, papers[sha])
                self.assertEqual(papers[sha][field], group[0][field])
        cleanup_shas = {f["sha256"] for f in cleanup["files"]}
        self.assertTrue(set(papers).issubset(cleanup_shas))
        cleanup_by_sha = {f["sha256"]: f for f in cleanup["files"]}
        for sha, paper in papers.items():
            self.assertEqual(cleanup_by_sha[sha]["bytes"], paper["pdf_bytes"])
        for f in cleanup["files"]:
            self.assertTrue(f["deleted"])
            self.assertTrue(f["verified_absent"])
            self.assertEqual(f["path"], f"{cleanup['work_dir']}/{f['filename']}")
            self.assertFalse(ABS_DRIVE_RE.search(f["path"]))
            self.assertNotIn("\\", f["path"])
            self.assertNotIn("..", Path(f["path"]).parts)
            self.assertRegex(f["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreater(f["bytes"], 0)
        for failure in manifest["failures"]:
            self.assertNotEqual(failure["stage"], "parsed")
        # Snippet data only: no PDF files under datasets/.
        self.assertEqual(list((ROOT / "datasets").rglob("*.pdf")), [])


if __name__ == "__main__":
    unittest.main()
