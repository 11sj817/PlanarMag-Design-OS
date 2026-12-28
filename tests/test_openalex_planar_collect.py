"""Offline tests for scripts/collect_openalex_planar_data.py.

All fetches are mocked; no real network access is performed.  Outputs are
written to temporary directories only, never to the delivered dataset paths.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

_SPEC = importlib.util.spec_from_file_location(
    "pmdos_collect_openalex_planar", ROOT / "scripts" / "collect_openalex_planar_data.py"
)
collector = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(collector)

EXPECTED_FIELDS = [
    "query",
    "openalex_id",
    "doi",
    "title",
    "year",
    "venue",
    "authors",
    "cited_by_count",
    "is_oa",
    "oa_url",
    "landing_page_url",
    "type",
    "source_api",
    "retrieved_at",
]


def _work(
    openalex_id: str | None,
    *,
    doi: str | None = None,
    title: str | None = "A planar transformer paper",
    year: int | None = 2021,
    venue: str | None = "IEEE Transactions on Power Electronics",
    authors: list[str] | None = None,
    cited_by_count: int | None = 12,
    is_oa: bool | None = True,
    oa_url: str | None = "https://example.org/oa.pdf",
    landing_page_url: str | None = "https://example.org/landing",
    work_type: str | None = "article",
    extra: dict | None = None,
) -> dict:
    """Build a minimal raw OpenAlex-like work dict."""
    if authors is None:
        authors = ["Alice Author", "Bob Author"]
    work: dict = {}
    if openalex_id is not None:
        work["id"] = openalex_id
    if doi is not None:
        work["doi"] = doi
    if title is not None:
        work["display_name"] = title
    if year is not None:
        work["publication_year"] = year
    work["primary_location"] = {
        "landing_page_url": landing_page_url,
        "source": {"display_name": venue} if venue is not None else None,
    }
    work["authorships"] = [{"author": {"display_name": name}} for name in authors]
    if cited_by_count is not None:
        work["cited_by_count"] = cited_by_count
    if work_type is not None:
        work["type"] = work_type
    if is_oa is not None or oa_url is not None:
        work["open_access"] = {"is_oa": is_oa, "oa_url": oa_url}
    if extra:
        work.update(extra)
    return work


def _fake_fetch(mapping: dict[str, object]):
    """Return a fetcher that looks up query -> list of raw works or exception."""

    def fetch(query: str, *, rows: int, timeout: float, attempts: int):
        value = mapping.get(query, [])
        if isinstance(value, BaseException):
            raise value
        return value

    return fetch


class TestParseWork(unittest.TestCase):
    def test_field_projection_truncation_and_doi_normalization(self):
        authors = [f"Author {i}" for i in range(9)]
        raw = _work(
            "https://openalex.org/W123",
            doi="https://doi.org/10.1109/TPEL.2021.123456",
            title="Planar transformer winding loss",
            year=2021,
            venue="IEEE TPEL",
            authors=authors,
            cited_by_count=42,
            is_oa=True,
            oa_url="https://example.org/paper.pdf",
            landing_page_url="https://doi.org/10.1109/TPEL.2021.123456",
            work_type="article",
            extra={"abstract_inverted_index": {"secret": [0]}, "unused_field": "drop me"},
        )
        record = collector.parse_work(raw, query="planar transformer winding loss", retrieved_at="2026-12-28T00:00:00+00:00")

        self.assertEqual(list(record.keys()), EXPECTED_FIELDS)
        self.assertEqual(list(record.keys()), list(collector.RECORD_FIELDS))
        self.assertEqual(record["query"], "planar transformer winding loss")
        self.assertEqual(record["openalex_id"], "https://openalex.org/W123")
        self.assertEqual(record["doi"], "10.1109/tpel.2021.123456")
        self.assertEqual(record["title"], "Planar transformer winding loss")
        self.assertEqual(record["year"], 2021)
        self.assertEqual(record["venue"], "IEEE TPEL")
        self.assertEqual(record["authors"], authors[:6])
        self.assertLessEqual(len(record["authors"]), 6)
        self.assertEqual(record["cited_by_count"], 42)
        self.assertIs(record["is_oa"], True)
        self.assertEqual(record["oa_url"], "https://example.org/paper.pdf")
        self.assertEqual(record["landing_page_url"], "https://doi.org/10.1109/TPEL.2021.123456")
        self.assertEqual(record["type"], "article")
        self.assertEqual(record["source_api"], "OpenAlex")
        self.assertEqual(record["retrieved_at"], "2026-12-28T00:00:00+00:00")
        self.assertNotIn("abstract", record)

    def test_missing_metadata_becomes_null_and_short_author_lists_kept(self):
        sparse = {"id": "https://openalex.org/W9", "authorships": [{"author": {"display_name": "Solo Author"}}]}
        record = collector.parse_work(sparse, query="q", retrieved_at="2026-12-28T00:00:00+00:00")
        self.assertEqual(record["authors"], ["Solo Author"])
        for field in (
            "doi",
            "title",
            "year",
            "venue",
            "cited_by_count",
            "is_oa",
            "oa_url",
            "landing_page_url",
            "type",
        ):
            self.assertIsNone(record[field], msg=f"{field} should be null when metadata is missing")
        self.assertEqual(record["source_api"], "OpenAlex")

        empty = {}
        record = collector.parse_work(empty, query="q", retrieved_at="2026-12-28T00:00:00+00:00")
        self.assertEqual(record["authors"], None)
        self.assertIsNone(record["openalex_id"])
        self.assertIsNone(record["is_oa"])

    def test_boolean_and_non_int_metadata_are_not_coerced(self):
        raw = _work("W1", year=True, cited_by_count="many", is_oa=False, oa_url=None)  # type: ignore[arg-type]
        record = collector.parse_work(raw, query="q", retrieved_at="t")
        self.assertIsNone(record["year"])
        self.assertIsNone(record["cited_by_count"])
        self.assertIs(record["is_oa"], False)
        self.assertIsNone(record["oa_url"])

    def test_fallback_locations_and_non_dict_rejected(self):
        raw = {
            "id": "W2",
            "primary_location": None,
            "best_oa_location": {
                "landing_page_url": "https://repo.example.org/item/2",
                "source": {"display_name": "Repository"},
            },
            "open_access": {"is_oa": True, "oa_url": "https://repo.example.org/item/2.pdf"},
        }
        record = collector.parse_work(raw, query="q", retrieved_at="t")
        self.assertEqual(record["venue"], "Repository")
        self.assertEqual(record["landing_page_url"], "https://repo.example.org/item/2")
        with self.assertRaises(TypeError):
            collector.parse_work(["not", "a", "dict"], query="q", retrieved_at="t")  # type: ignore[arg-type]


class TestCollectAndDedupe(unittest.TestCase):
    def test_dedupe_by_doi_and_openalex_id_preserves_discovery_queries(self):
        abc = "10.1000/abc"
        q1 = [
            _work("https://openalex.org/W1", doi="https://doi.org/10.1000/ABC", title="First title"),
            _work("https://openalex.org/W2", doi=None, title="No DOI paper"),
        ]
        q2 = [
            # Same DOI, different case/prefix and title formatting -> duplicate.
            _work("https://openalex.org/W1-dup", doi="10.1000/abc ", title="First title (duplicate)"),
            # Same DOI repeated inside the same query -> duplicate, no fake extra query.
            _work("https://openalex.org/W1-dup2", doi="https://dx.doi.org/10.1000/abc"),
            # No DOI but same OpenAlex ID -> duplicate by fallback key.
            _work("https://openalex.org/W2", doi=None, title="No DOI paper"),
            _work("https://openalex.org/W3", doi="10.1000/def", title="Third paper"),
        ]
        sleep_calls: list[float] = []
        collected = collector.collect_records(
            ["q1", "q2"],
            rows=8,
            timeout=5.0,
            attempts=2,
            pause_s=0.5,
            fetcher=_fake_fetch({"q1": q1, "q2": q2}),
            sleep_fn=sleep_calls.append,
        )
        records = collected["records"]
        self.assertEqual(len(records), 3)
        self.assertEqual([r["openalex_id"] for r in records], ["https://openalex.org/W1", "https://openalex.org/W2", "https://openalex.org/W3"])
        # Record keeps the first discovery query.
        self.assertEqual(records[0]["query"], "q1")
        self.assertEqual(records[0]["doi"], abc)
        self.assertEqual(records[2]["query"], "q2")
        # Sleep happens only between queries (1 gap), never after the last query.
        self.assertEqual(sleep_calls, [0.5])

        per_query = {item["query"]: item for item in collected["per_query"]}
        self.assertEqual(per_query["q1"]["status"], "OK")
        self.assertEqual((per_query["q1"]["returned"], per_query["q1"]["new_unique"], per_query["q1"]["duplicates"]), (2, 2, 0))
        self.assertEqual(per_query["q2"]["status"], "OK")
        self.assertEqual((per_query["q2"]["returned"], per_query["q2"]["new_unique"], per_query["q2"]["duplicates"]), (4, 1, 3))
        self.assertEqual(collected["errors"], [])

        dups = {item["dedupe_key"]: item for item in collected["duplicates_merged"]}
        self.assertEqual(set(dups), {"doi:10.1000/abc", "openalex:https://openalex.org/W2"})
        self.assertEqual(dups["doi:10.1000/abc"]["kept_query"], "q1")
        self.assertEqual(dups["doi:10.1000/abc"]["also_seen_in_queries"], ["q2"])
        self.assertEqual(dups["openalex:https://openalex.org/W2"]["also_seen_in_queries"], ["q2"])

        summary = collector.build_summary(collected, rows=8, timeout=5.0, attempts=2, generated_at="2026-12-28T00:00:00+00:00")
        self.assertEqual(summary["schema_version"], collector.SCHEMA_VERSION)
        self.assertEqual(summary["queries_planned"], 2)
        self.assertEqual(summary["queries_succeeded"], 2)
        self.assertEqual(summary["queries_failed"], 0)
        self.assertEqual(summary["total_unique_records"], 3)
        self.assertEqual(summary["records_with_doi"], 2)
        self.assertEqual(summary["records_missing_doi"], 1)
        self.assertEqual(summary["records_with_oa_url"], 3)
        self.assertEqual(summary["records_with_is_oa_true"], 3)
        self.assertEqual(summary["records_discovered_in_multiple_queries"], 2)

    def test_failed_query_is_recorded_and_does_not_abort_remaining_queries(self):
        mapping = {
            "q1": [_work("https://openalex.org/W1", doi="10.1000/one")],
            "q2": TimeoutError("connection timed out after 3 attempts"),
            "q3": [_work("https://openalex.org/W3", doi="10.1000/three")],
        }
        collected = collector.collect_records(
            ["q1", "q2", "q3"],
            rows=8,
            timeout=1.0,
            attempts=3,
            pause_s=0.0,
            fetcher=_fake_fetch(mapping),
            sleep_fn=lambda _s: None,
        )
        statuses = [item["status"] for item in collected["per_query"]]
        self.assertEqual(statuses, ["OK", "FAILED", "OK"])
        self.assertEqual(collected["per_query"][1]["error"], "TimeoutError: connection timed out after 3 attempts")
        self.assertEqual(collected["per_query"][1]["returned"], 0)
        self.assertEqual(collected["per_query"][1]["new_unique"], 0)
        self.assertEqual(collected["errors"], [{"query": "q2", "error": "TimeoutError: connection timed out after 3 attempts"}])
        self.assertEqual(len(collected["records"]), 2)
        summary = collector.build_summary(collected, rows=8, timeout=1.0, attempts=3, generated_at="t")
        self.assertEqual(summary["queries_succeeded"], 2)
        self.assertEqual(summary["queries_failed"], 1)
        self.assertEqual(summary["total_unique_records"], 2)
        self.assertEqual(len(summary["errors"]), 1)

    def test_non_list_fetcher_result_and_malformed_items_are_handled(self):
        def fetch(query: str, *, rows: int, timeout: float, attempts: int):
            if query == "bad-shape":
                return {"results": []}  # type: ignore[return-value]
            if query == "mixed":
                return ["not-a-dict", _work("https://openalex.org/W5", doi="10.1000/five")]
            raise ValueError("unexpected")

        collected = collector.collect_records(
            ["bad-shape", "mixed", "raises"],
            rows=8,
            timeout=1.0,
            attempts=1,
            pause_s=0.0,
            fetcher=fetch,
            sleep_fn=lambda _s: None,
        )
        self.assertEqual([item["status"] for item in collected["per_query"]], ["FAILED", "OK", "FAILED"])
        mixed = collected["per_query"][1]
        self.assertEqual(mixed["skipped_malformed"], 1)
        self.assertEqual(mixed["returned"], 2)
        self.assertEqual(mixed["new_unique"], 1)
        self.assertIn("ValueError: fetcher returned dict", collected["per_query"][0]["error"])
        self.assertIn("ValueError: unexpected", collected["per_query"][2]["error"])
        self.assertEqual(len(collected["records"]), 1)


class TestOutputs(unittest.TestCase):
    def _mapping(self):
        return {
            "planar transformer winding loss": [
                _work(
                    "https://openalex.org/W10",
                    doi="https://doi.org/10.1109/TPEL.2020.000001",
                    title="Planar winding loss study",
                    year=2020,
                    authors=[f"A{i}" for i in range(8)],
                    cited_by_count=100,
                    is_oa=True,
                    oa_url="https://oa.example.org/w10.pdf",
                ),
                _work("https://openalex.org/W11", doi=None, title="No DOI record", is_oa=False, oa_url=None),
            ],
            "PCB via current crowding": [
                _work(
                    "https://openalex.org/W10",
                    doi="10.1109/tpel.2020.000001",
                    title="Planar winding loss study",
                ),
                _work(
                    "https://openalex.org/W12",
                    doi="10.1109/TPEL.2019.000002",
                    title="Via current crowding",
                    year=2019,
                    venue=None,
                    is_oa=False,
                    oa_url=None,
                    landing_page_url=None,
                ),
            ],
        }

    def test_run_collection_writes_schema_valid_outputs_to_temp_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            records_path = tmpdir / "records_v013.jsonl"
            summary_path = tmpdir / "summary_v013.json"
            result = collector.run_collection(
                queries=["planar transformer winding loss", "PCB via current crowding"],
                rows=8,
                timeout=2.0,
                attempts=2,
                pause_s=0.0,
                records_path=records_path,
                summary_path=summary_path,
                fetcher=_fake_fetch(self._mapping()),
                sleep_fn=lambda _s: None,
            )
            self.assertTrue(records_path.exists())
            self.assertTrue(summary_path.exists())

            records_bytes = records_path.stat().st_size
            summary_bytes = summary_path.stat().st_size
            self.assertLess(records_bytes + summary_bytes, 1_000_000)
            self.assertEqual(result["sizes"]["records_bytes"], records_bytes)
            self.assertEqual(result["sizes"]["summary_bytes"], summary_bytes)
            self.assertEqual(result["sizes"]["total_bytes"], records_bytes + summary_bytes)

            lines = [ln for ln in records_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), 3)
            records = [json.loads(ln) for ln in lines]
            for record in records:
                self.assertEqual(list(record.keys()), sorted(EXPECTED_FIELDS))
                self.assertEqual(record["source_api"], "OpenAlex")
                self.assertTrue(record["authors"] is None or len(record["authors"]) <= 6)
                if record["authors"] is not None:
                    self.assertLessEqual(len(record["authors"]), 6)
                # retrieved_at is a parseable UTC ISO timestamp
                parsed = datetime.fromisoformat(record["retrieved_at"])
                self.assertIsNotNone(parsed.tzinfo)
                self.assertIn("query", record)
            by_id = {r["openalex_id"]: r for r in records}
            self.assertEqual(len(by_id["https://openalex.org/W10"]["authors"]), 6)
            self.assertEqual(by_id["https://openalex.org/W10"]["query"], "planar transformer winding loss")
            self.assertIsNone(by_id["https://openalex.org/W11"]["doi"])
            self.assertIs(by_id["https://openalex.org/W11"]["is_oa"], False)
            self.assertIsNone(by_id["https://openalex.org/W12"]["venue"])
            self.assertIsNone(by_id["https://openalex.org/W12"]["oa_url"])

            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["schema_version"], collector.SCHEMA_VERSION)
            self.assertEqual(summary["source_api"], "OpenAlex")
            self.assertEqual(summary["queries_planned"], 2)
            self.assertEqual(summary["queries_succeeded"], 2)
            self.assertEqual(summary["queries_failed"], 0)
            self.assertEqual(summary["rows_requested_per_query"], 8)
            self.assertEqual(summary["timeout_s"], 2.0)
            self.assertEqual(summary["max_attempts"], 2)
            self.assertEqual(summary["total_unique_records"], 3)
            self.assertEqual(summary["records_with_doi"], 2)
            self.assertEqual(summary["records_with_oa_url"], 1)
            self.assertEqual(summary["records_with_is_oa_true"], 1)
            self.assertEqual(summary["records_with_landing_page_url"], 2)
            self.assertEqual(summary["records_discovered_in_multiple_queries"], 1)
            self.assertEqual(summary["duplicates_merged"][0]["also_seen_in_queries"], ["PCB via current crowding"])
            self.assertEqual(summary["errors"], [])
            self.assertEqual(len(summary["queries"]), 2)
            for item in summary["queries"]:
                for key in ("query", "status", "returned", "new_unique", "duplicates", "error"):
                    self.assertIn(key, item)
            self.assertEqual(summary["output_bytes"]["limit_bytes"], collector.MAX_OUTPUT_BYTES)
            self.assertIs(summary["output_bytes"]["within_limit"], True)
            self.assertEqual(summary["output_bytes"]["records_jsonl"], records_bytes)
            self.assertEqual({k: summary["output_files"][k] for k in ("records_jsonl", "summary_json")}, {"records_jsonl": str(records_path.resolve()), "summary_json": str(summary_path.resolve())})

    def test_all_queries_failing_still_writes_empty_dataset_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            records_path = tmpdir / "records.jsonl"
            summary_path = tmpdir / "summary.json"
            result = collector.run_collection(
                queries=["a", "b"],
                rows=8,
                timeout=1.0,
                attempts=1,
                pause_s=0.0,
                records_path=records_path,
                summary_path=summary_path,
                fetcher=_fake_fetch({"a": ConnectionError("dns failure"), "b": TimeoutError("timed out")}),
                sleep_fn=lambda _s: None,
            )
            self.assertEqual(records_path.read_text(encoding="utf-8"), "")
            self.assertEqual(records_path.stat().st_size, 0)
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["queries_succeeded"], 0)
            self.assertEqual(summary["queries_failed"], 2)
            self.assertEqual(summary["total_unique_records"], 0)
            self.assertEqual(summary["records_with_doi"], 0)
            self.assertEqual(summary["records_with_oa_url"], 0)
            self.assertEqual(len(summary["errors"]), 2)
            self.assertEqual({e["query"] for e in summary["errors"]}, {"a", "b"})
            self.assertTrue(all(item["status"] == "FAILED" for item in summary["queries"]))
            self.assertTrue(result["summary"]["output_bytes"]["within_limit"])

    def test_size_limit_guard_raises_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            records_path = tmpdir / "records.jsonl"
            summary_path = tmpdir / "summary.json"
            with self.assertRaises(RuntimeError) as ctx:
                collector.run_collection(
                    queries=["q"],
                    rows=8,
                    timeout=1.0,
                    attempts=1,
                    pause_s=0.0,
                    records_path=records_path,
                    summary_path=summary_path,
                    fetcher=_fake_fetch({"q": [_work("W1", doi="10.1/x")]}),
                    sleep_fn=lambda _s: None,
                    limit_bytes=200,
                )
            self.assertIn("limit", str(ctx.exception))
            self.assertFalse(records_path.exists())
            self.assertFalse(summary_path.exists())


class _FakeResponse:
    def __init__(self, payload, *, status_error: Exception | None = None):
        self._payload = payload
        self._status_error = status_error

    def raise_for_status(self):
        if self._status_error is not None:
            raise self._status_error

    def json(self):
        return self._payload


class TestFetchAndCLI(unittest.TestCase):
    def test_fetch_builds_bounded_params_and_validates_payload(self):
        calls = []

        def getter(url, *, timeout, params, attempts):
            calls.append({"url": url, "timeout": timeout, "params": params, "attempts": attempts})
            return _FakeResponse({"results": [{"id": "W1"}]})

        works = collector.fetch_openalex_works("planar transformer", rows=9, timeout=7.5, attempts=2, get_fn=getter)
        self.assertEqual(works, [{"id": "W1"}])
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertTrue(call["url"].endswith("/works"))
        self.assertEqual(call["timeout"], 7.5)
        self.assertEqual(call["attempts"], 2)
        self.assertEqual(call["params"]["search"], "planar transformer")
        self.assertEqual(call["params"]["per-page"], 9)
        self.assertEqual(call["params"]["sort"], "relevance_score:desc")
        selected = set(call["params"]["select"].split(","))
        self.assertTrue({"id", "doi", "display_name", "open_access", "primary_location", "authorships"} <= selected)

        with self.assertRaises(ValueError):
            collector.fetch_openalex_works("q", get_fn=lambda *a, **k: _FakeResponse({"meta": {}}))
        with self.assertRaises(RuntimeError):
            collector.fetch_openalex_works("q", get_fn=lambda *a, **k: _FakeResponse({}, status_error=RuntimeError("HTTP 503")))

    def test_default_queries_and_cli_main_with_mock(self):
        self.assertGreaterEqual(len(collector.DEFAULT_QUERIES), 10)
        self.assertLessEqual(len(collector.DEFAULT_QUERIES), 15)
        self.assertEqual(len(set(collector.DEFAULT_QUERIES)), len(collector.DEFAULT_QUERIES))
        self.assertEqual(collector.DEFAULT_RECORDS_NAME, "openalex_planar_records_v013.jsonl")
        self.assertEqual(collector.DEFAULT_SUMMARY_NAME, "openalex_planar_summary_v013.json")

        mapping = {q: [_work(f"W{i}", doi=f"10.5555/{i}")] for i, q in enumerate(collector.DEFAULT_QUERIES)}
        mapping[collector.DEFAULT_QUERIES[1]] = RuntimeError("HTTP 500")
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = collector.main(
                    [
                        "--out-dir",
                        str(tmpdir),
                        "--rows",
                        "10",
                        "--timeout",
                        "1.5",
                        "--attempts",
                        "2",
                        "--pause",
                        "0",
                    ],
                    fetcher=_fake_fetch(mapping),
                    sleep_fn=lambda _s: None,
                )
            self.assertEqual(rc, 0)
            records_path = tmpdir / collector.DEFAULT_RECORDS_NAME
            summary_path = tmpdir / collector.DEFAULT_SUMMARY_NAME
            self.assertTrue(records_path.exists() and summary_path.exists())
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["queries_planned"], len(collector.DEFAULT_QUERIES))
            self.assertEqual(summary["queries_succeeded"], len(collector.DEFAULT_QUERIES) - 1)
            self.assertEqual(summary["queries_failed"], 1)
            self.assertEqual(summary["total_unique_records"], len(collector.DEFAULT_QUERIES) - 1)
            self.assertEqual(summary["rows_requested_per_query"], 10)
            self.assertEqual(summary["timeout_s"], 1.5)
            self.assertEqual(summary["max_attempts"], 2)
            self.assertEqual(summary["errors"][0]["query"], collector.DEFAULT_QUERIES[1])
            lines = [ln for ln in records_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), len(collector.DEFAULT_QUERIES) - 1)
            for ln in lines:
                self.assertEqual(list(json.loads(ln).keys()), sorted(EXPECTED_FIELDS))
            self.assertIn("queries_ok=", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
