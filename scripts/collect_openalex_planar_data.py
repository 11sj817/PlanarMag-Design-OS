#!/usr/bin/env python
"""Collect compact OpenAlex metadata for planar magnetics / via / thermal topics.

Discovery/index layer only: metadata and open-access links are stored; full-text
PDFs are never downloaded or saved.  Each query is independent: a failed query is
recorded in the summary (with its real error) and never aborts the remaining
queries or the whole script.

Uses the project OpenAlex settings (OPENALEX_BASE, DEFAULT_HEADERS) and the
bounded-retry helper `_get_with_retries` from `planarmag.knowledge.openalex`.
The high-level `search_openalex` helper does not expose open-access URLs, so
this collector requests the same `/works` endpoint with an explicit `select`
projection that includes `open_access` and `primary_location`.

Outputs (defaults, relative to the project root):
  datasets/literature/openalex_planar_records_v013.jsonl
  datasets/literature/openalex_planar_summary_v013.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import canonical_json, write_json, write_text  # noqa: E402
from planarmag.knowledge.openalex import OPENALEX_BASE, _get_with_retries  # noqa: E402

SCHEMA_VERSION = "openalex-planar-v013/1"
SOURCE_API = "OpenAlex"
MAX_AUTHORS = 6
MAX_OUTPUT_BYTES = 1_000_000  # combined JSONL + summary must stay strictly below 1 MB
DEFAULT_ROWS = 8
DEFAULT_TIMEOUT_S = 20.0
DEFAULT_ATTEMPTS = 3
DEFAULT_PAUSE_S = 0.25
DEFAULT_OUT_DIR = ROOT / "datasets" / "literature"
DEFAULT_RECORDS_NAME = "openalex_planar_records_v013.jsonl"
DEFAULT_SUMMARY_NAME = "openalex_planar_summary_v013.json"

# 14 explicit queries spanning winding loss, AC resistance measurement, PCB via
# current crowding/thermal, matrix LLC transformers, terminations, leakage,
# core loss, surrogate optimization and reviews.
DEFAULT_QUERIES: list[str] = [
    "planar transformer winding loss",
    "planar transformer AC resistance measurement",
    "PCB via current crowding",
    "matrix planar transformer LLC",
    "planar transformer thermal measurement",
    "Dowell proximity effect foil",
    "planar transformer leakage inductance",
    "core loss Steinmetz ferrite",
    "planar magnetics optimization surrogate",
    "planar transformer termination",
    "planar transformer via current sharing",
    "PCB planar inductor copper loss measurement",
    "planar transformer review",
    "planar magnetic component thermal analysis",
]

# Only these fields are persisted per record (missing metadata -> null).
RECORD_FIELDS: tuple[str, ...] = (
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
)

# Fields requested from the OpenAlex `/works` endpoint.  Kept small on purpose.
SELECT_FIELDS: tuple[str, ...] = (
    "id",
    "doi",
    "display_name",
    "publication_year",
    "primary_location",
    "best_oa_location",
    "authorships",
    "cited_by_count",
    "type",
    "open_access",
)

_OA_STATUS_NOTE = (
    "is_oa/oa_url come from OpenAlex open_access; landing_page_url uses "
    "primary_location.landing_page_url (fallback best_oa_location); venue uses "
    "primary_location.source.display_name (fallback best_oa_location)."
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_doi(doi: Any) -> str | None:
    """Return a bare DOI (no resolver URL/prefix, lowercase) or None."""
    if not isinstance(doi, str):
        return None
    value = doi.strip()
    if not value:
        return None
    low = value.lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "http://dx.doi.org/", "doi:"):
        if low.startswith(prefix):
            value = value[len(prefix) :].strip()
            break
    return value.lower() or None


def _dict_or_empty(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _str_or_none(value: Any) -> str | None:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return None


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _bool_or_none(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    return None


def parse_work(work: dict[str, Any], *, query: str, retrieved_at: str, max_authors: int = MAX_AUTHORS) -> dict[str, Any]:
    """Project one raw OpenAlex work onto the compact record schema.

    Missing/invalid metadata is stored as None; no values are invented.  The
    author list is truncated to the first `max_authors` display names.
    """
    if not isinstance(work, dict):
        raise TypeError(f"work must be a dict, got {type(work).__name__}")

    primary = _dict_or_empty(work.get("primary_location"))
    best_oa = _dict_or_empty(work.get("best_oa_location"))
    primary_source = _dict_or_empty(primary.get("source"))
    best_source = _dict_or_empty(best_oa.get("source"))
    open_access = _dict_or_empty(work.get("open_access"))

    authors: list[str] = []
    authorships = work.get("authorships")
    if isinstance(authorships, list):
        for authorship in authorships:
            if not isinstance(authorship, dict):
                continue
            name = _str_or_none(_dict_or_empty(authorship.get("author")).get("display_name"))
            if name:
                authors.append(name)
            if len(authors) >= max(0, int(max_authors)):
                break

    record: dict[str, Any] = {
        "query": str(query),
        "openalex_id": _str_or_none(work.get("id")),
        "doi": normalize_doi(work.get("doi")),
        "title": _str_or_none(work.get("display_name")) or _str_or_none(work.get("title")),
        "year": _int_or_none(work.get("publication_year")),
        "venue": _str_or_none(primary_source.get("display_name")) or _str_or_none(best_source.get("display_name")),
        "authors": authors if authors else None,
        "cited_by_count": _int_or_none(work.get("cited_by_count")),
        "is_oa": _bool_or_none(open_access.get("is_oa")),
        "oa_url": _str_or_none(open_access.get("oa_url")),
        "landing_page_url": _str_or_none(primary.get("landing_page_url")) or _str_or_none(best_oa.get("landing_page_url")),
        "type": _str_or_none(work.get("type")),
        "source_api": SOURCE_API,
        "retrieved_at": str(retrieved_at),
    }
    # Defensive: guarantee the exact field set and order.
    return {field: record.get(field) for field in RECORD_FIELDS}


def fetch_openalex_works(
    query: str,
    *,
    rows: int = DEFAULT_ROWS,
    timeout: float = DEFAULT_TIMEOUT_S,
    attempts: int = DEFAULT_ATTEMPTS,
    get_fn: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """Fetch raw OpenAlex work dicts for one query with bounded retries.

    `_get_with_retries` retries timeouts/connection errors and HTTP 429/5xx up
    to `attempts` total attempts, and returns 4xx responses immediately.  Any
    failure raises; the caller records it as a failed query.
    """
    getter = get_fn or _get_with_retries
    params: dict[str, Any] = {
        "search": query,
        "per-page": int(rows),
        "sort": "relevance_score:desc",
        "select": ",".join(SELECT_FIELDS),
    }
    response = getter(f"{OPENALEX_BASE}/works", timeout=timeout, params=params, attempts=attempts)
    response.raise_for_status()
    payload = response.json()
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise ValueError("OpenAlex response is missing a 'results' list")
    return results


def _dedupe_key(record: dict[str, Any], *, anonymous_index: int = 0) -> str:
    """Dedupe by normalized DOI; fall back to OpenAlex ID or title+year."""
    doi = record.get("doi")
    if isinstance(doi, str) and doi:
        return f"doi:{doi.lower()}"
    openalex_id = record.get("openalex_id")
    if isinstance(openalex_id, str) and openalex_id:
        return f"openalex:{openalex_id}"
    title = record.get("title")
    if isinstance(title, str) and title.strip():
        return f"title:{title.strip().lower()}|{record.get('year')}"
    return f"anonymous:{anonymous_index}"


def collect_records(
    queries: list[str] | None = None,
    *,
    rows: int = DEFAULT_ROWS,
    timeout: float = DEFAULT_TIMEOUT_S,
    attempts: int = DEFAULT_ATTEMPTS,
    pause_s: float = DEFAULT_PAUSE_S,
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Run all queries independently, normalize, dedupe and build summary parts.

    Returns a dict with `records`, `per_query`, `duplicates_merged`, `errors`,
    `queries`, and the run parameters.  Never raises for a single query failure.
    """
    query_list = list(DEFAULT_QUERIES if queries is None else queries)
    fetch = fetcher or fetch_openalex_works

    records: list[dict[str, Any]] = []
    seen: dict[str, dict[str, str]] = {}  # dedupe key -> {"kept_query", "also_seen_in": [..]}
    per_query: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for index, raw_query in enumerate(query_list):
        query = str(raw_query)
        retrieved_at = _utc_now()
        try:
            raw_works = fetch(query, rows=rows, timeout=timeout, attempts=attempts)
            if not isinstance(raw_works, list):
                raise ValueError(f"fetcher returned {type(raw_works).__name__}, expected list")
        except Exception as exc:  # noqa: BLE001 - any per-query failure is recorded, not raised
            error = f"{type(exc).__name__}: {exc}"
            per_query.append(
                {
                    "query": query,
                    "status": "FAILED",
                    "returned": 0,
                    "new_unique": 0,
                    "duplicates": 0,
                    "skipped_malformed": 0,
                    "error": error,
                }
            )
            errors.append({"query": query, "error": error})
        else:
            new_unique = 0
            duplicates = 0
            skipped_malformed = 0
            for work_index, work in enumerate(raw_works):
                if not isinstance(work, dict):
                    skipped_malformed += 1
                    continue
                try:
                    record = parse_work(work, query=query, retrieved_at=retrieved_at)
                except Exception:  # noqa: BLE001 - malformed single item is skipped, not fatal
                    skipped_malformed += 1
                    continue
                key = _dedupe_key(record, anonymous_index=len(records))
                if key in seen:
                    duplicates += 1
                    if query != seen[key]["kept_query"] and query not in seen[key]["also_seen_in"]:
                        # Preserve every *other* discovery query; duplicates
                        # inside the same query need no extra trace.
                        seen[key]["also_seen_in"].append(query)
                else:
                    seen[key] = {"kept_query": query, "also_seen_in": [], "openalex_id": record.get("openalex_id") or "", "doi": record.get("doi") or "", "title": record.get("title") or ""}
                    records.append(record)
                    new_unique += 1
            per_query.append(
                {
                    "query": query,
                    "status": "OK",
                    "returned": len(raw_works),
                    "new_unique": new_unique,
                    "duplicates": duplicates,
                    "skipped_malformed": skipped_malformed,
                    "error": None,
                }
            )
        if pause_s > 0 and index + 1 < len(query_list):
            sleep_fn(pause_s)

    duplicates_merged: list[dict[str, Any]] = []
    for key, meta in seen.items():
        if meta["also_seen_in"]:
            duplicates_merged.append(
                {
                    "dedupe_key": key,
                    "doi": meta["doi"] or None,
                    "openalex_id": meta["openalex_id"] or None,
                    "title": meta["title"] or None,
                    "kept_query": meta["kept_query"],
                    "also_seen_in_queries": list(meta["also_seen_in"]),
                }
            )

    return {
        "queries": query_list,
        "records": records,
        "per_query": per_query,
        "duplicates_merged": duplicates_merged,
        "errors": errors,
    }


def build_summary(
    collected: dict[str, Any],
    *,
    rows: int,
    timeout: float,
    attempts: int,
    generated_at: str | None = None,
    records_path: str | Path | None = None,
    summary_path: str | Path | None = None,
) -> dict[str, Any]:
    """Build the summary JSON object from `collect_records` output."""
    records: list[dict[str, Any]] = collected["records"]
    per_query: list[dict[str, Any]] = collected["per_query"]
    queries: list[str] = collected["queries"]

    def count(predicate: Callable[[dict[str, Any]], bool]) -> int:
        return sum(1 for record in records if predicate(record))

    succeeded = sum(1 for item in per_query if item["status"] == "OK")
    failed = sum(1 for item in per_query if item["status"] != "OK")

    summary: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "dataset_id": "openalex_planar_v013",
        "source_api": SOURCE_API,
        "api_endpoint": f"{OPENALEX_BASE}/works",
        "generated_at": generated_at or _utc_now(),
        "rows_requested_per_query": int(rows),
        "timeout_s": float(timeout),
        "max_attempts": int(attempts),
        "queries_planned": len(queries),
        "queries_succeeded": succeeded,
        "queries_failed": failed,
        "queries": per_query,
        "total_unique_records": len(records),
        "records_with_doi": count(lambda r: bool(r.get("doi"))),
        "records_missing_doi": count(lambda r: not r.get("doi")),
        "records_with_oa_url": count(lambda r: bool(r.get("oa_url"))),
        "records_with_is_oa_true": count(lambda r: r.get("is_oa") is True),
        "records_with_landing_page_url": count(lambda r: bool(r.get("landing_page_url"))),
        "records_missing_title": count(lambda r: not r.get("title")),
        "records_missing_year": count(lambda r: r.get("year") is None),
        "records_discovered_in_multiple_queries": len(collected["duplicates_merged"]),
        "duplicates_merged": collected["duplicates_merged"],
        "errors": collected["errors"],
        "output_files": {
            "records_jsonl": str(records_path) if records_path is not None else None,
            "summary_json": str(summary_path) if summary_path is not None else None,
        },
        "notes": [
            "OpenAlex discovery/index metadata only; no full-text PDFs were downloaded or stored.",
            "Record fields limited to: " + ", ".join(RECORD_FIELDS) + ".",
            "Missing metadata is stored as null; authors are truncated to the first 6 names.",
            "Duplicates are deduplicated by normalized DOI (fallback: OpenAlex ID, then title+year); the record keeps the first discovery query and all duplicate discovery queries are listed in duplicates_merged.",
            _OA_STATUS_NOTE,
        ],
    }
    return summary


def _display_path(path: str | Path) -> str:
    p = Path(path)
    try:
        return str(p.resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


def write_outputs(
    records: list[dict[str, Any]],
    summary: dict[str, Any],
    *,
    records_path: str | Path,
    summary_path: str | Path,
    limit_bytes: int = MAX_OUTPUT_BYTES,
) -> dict[str, Any]:
    """Write JSONL + summary atomically after checking the <1 MB size guard."""
    records_path = Path(records_path)
    summary_path = Path(summary_path)
    jsonl_text = "\n".join(canonical_json(record) for record in records) + ("\n" if records else "")
    records_bytes = len(jsonl_text.encode("utf-8"))

    summary = dict(summary)
    summary["output_files"] = {
        "records_jsonl": _display_path(records_path),
        "summary_json": _display_path(summary_path),
    }
    summary["output_bytes"] = {
        "records_jsonl": records_bytes,
        "limit_bytes": int(limit_bytes),
        "within_limit": True,
    }
    summary_text = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    summary_bytes = len(summary_text.encode("utf-8"))
    total_bytes = records_bytes + summary_bytes
    if total_bytes >= limit_bytes:
        raise RuntimeError(f"output would be {total_bytes} bytes, which violates the < {limit_bytes} byte limit")

    write_text(records_path, jsonl_text)
    write_json(summary_path, summary)
    # Verify actual on-disk sizes (encoding is UTF-8, newline="\n").
    actual_records = records_path.stat().st_size
    actual_summary = summary_path.stat().st_size
    actual_total = actual_records + actual_summary
    if actual_total >= limit_bytes:
        raise RuntimeError(f"written outputs total {actual_total} bytes, exceeding the < {limit_bytes} byte limit")
    return {
        "records_bytes": actual_records,
        "summary_bytes": actual_summary,
        "total_bytes": actual_total,
        "summary": summary,
    }


def run_collection(
    *,
    queries: list[str] | None = None,
    rows: int = DEFAULT_ROWS,
    timeout: float = DEFAULT_TIMEOUT_S,
    attempts: int = DEFAULT_ATTEMPTS,
    pause_s: float = DEFAULT_PAUSE_S,
    records_path: str | Path | None = None,
    summary_path: str | Path | None = None,
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    limit_bytes: int = MAX_OUTPUT_BYTES,
) -> dict[str, Any]:
    """Collect, summarize and write both output files; returns summary + sizes."""
    records_path = Path(records_path) if records_path is not None else DEFAULT_OUT_DIR / DEFAULT_RECORDS_NAME
    summary_path = Path(summary_path) if summary_path is not None else DEFAULT_OUT_DIR / DEFAULT_SUMMARY_NAME
    collected = collect_records(
        queries,
        rows=rows,
        timeout=timeout,
        attempts=attempts,
        pause_s=pause_s,
        fetcher=fetcher,
        sleep_fn=sleep_fn,
    )
    summary = build_summary(
        collected,
        rows=rows,
        timeout=timeout,
        attempts=attempts,
        records_path=records_path,
        summary_path=summary_path,
    )
    written = write_outputs(
        collected["records"],
        summary,
        records_path=records_path,
        summary_path=summary_path,
        limit_bytes=limit_bytes,
    )
    sizes = {key: written[key] for key in ("records_bytes", "summary_bytes", "total_bytes")}
    return {"summary": written["summary"], "sizes": sizes, "records": collected["records"]}


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Collect compact OpenAlex metadata for planar magnetics topics (v013).")
    parser.add_argument("--rows", type=int, default=DEFAULT_ROWS, choices=(8, 9, 10), help="results requested per query (8-10, default 8)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="per-request timeout in seconds")
    parser.add_argument("--attempts", type=int, default=DEFAULT_ATTEMPTS, help="max attempts per request (bounded retry)")
    parser.add_argument("--pause", type=float, default=DEFAULT_PAUSE_S, help="pause between queries in seconds")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="output directory")
    parser.add_argument("--records-name", default=DEFAULT_RECORDS_NAME, help="JSONL records filename")
    parser.add_argument("--summary-name", default=DEFAULT_SUMMARY_NAME, help="summary JSON filename")
    return parser


def main(
    argv: list[str] | None = None,
    *,
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> int:
    args = _build_arg_parser().parse_args(argv)
    records_path = args.out_dir / args.records_name
    summary_path = args.out_dir / args.summary_name
    result = run_collection(
        rows=args.rows,
        timeout=args.timeout,
        attempts=args.attempts,
        pause_s=args.pause,
        records_path=records_path,
        summary_path=summary_path,
        fetcher=fetcher,
        sleep_fn=sleep_fn,
    )
    summary = result["summary"]
    for item in summary["queries"]:
        detail = f"returned={item['returned']} new={item['new_unique']} dup={item['duplicates']}"
        if item["error"]:
            detail += f" error={item['error']}"
        print(f"[{item['status']}] {item['query']} ({detail})")
    print(
        "Summary: "
        f"queries_ok={summary['queries_succeeded']}/{summary['queries_planned']} "
        f"unique={summary['total_unique_records']} "
        f"doi={summary['records_with_doi']} "
        f"oa_url={summary['records_with_oa_url']} "
        f"is_oa_true={summary['records_with_is_oa_true']} "
        f"failed={summary['queries_failed']}"
    )
    print(f"Wrote {records_path} ({result['sizes']['records_bytes']} bytes)")
    print(f"Wrote {summary_path} ({result['sizes']['summary_bytes']} bytes); total={result['sizes']['total_bytes']} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
