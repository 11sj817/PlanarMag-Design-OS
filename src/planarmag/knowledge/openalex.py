"""Optional online literature discovery / DOI check through the OpenAlex API.

Network access is optional: every call returns structured failures rather than
fabricating metadata.  OpenAlex is used as a discovery/index layer, not as a
substitute for reading full texts.  Core engineering data must still come from
structured databases and verified sources.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import requests

OPENALEX_BASE = "https://api.openalex.org"
DEFAULT_HEADERS = {"User-Agent": "PM-DOS/0.1 (mailto:research@example.org)"}


def _invert_abstract(inv: dict[str, list[int]] | None) -> str | None:
    if not inv:
        return None
    positions: list[tuple[int, str]] = []
    for word, idxs in inv.items():
        for i in idxs:
            positions.append((int(i), word))
    positions.sort()
    return " ".join(w for _, w in positions)


def _work_summary(w: dict[str, Any]) -> dict[str, Any]:
    authors = []
    for a in w.get("authorships", []) or []:
        name = (a.get("author") or {}).get("display_name")
        if name:
            authors.append(name)
    venue = None
    pl = w.get("primary_location") or {}
    src = pl.get("source") or {}
    venue = src.get("display_name")
    doi = w.get("doi")
    if doi and doi.startswith("https://doi.org/"):
        doi = doi[len("https://doi.org/") :]
    return {
        "openalex_id": w.get("id"),
        "title": w.get("display_name"),
        "authors": authors,
        "year": w.get("publication_year"),
        "publication_date": w.get("publication_date"),
        "doi": doi,
        "venue": venue,
        "type": w.get("type"),
        "cited_by_count": w.get("cited_by_count"),
        "is_retracted": w.get("is_retracted"),
        "abstract": _invert_abstract(w.get("abstract_inverted_index")),
        "source_api": "OpenAlex",
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def verify_doi_openalex(doi: str, timeout: float = 20.0) -> dict[str, Any]:
    doi = doi.strip()
    url = f"{OPENALEX_BASE}/works/https://doi.org/{doi}"
    try:
        r = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout)
        if r.status_code == 404:
            return {"doi": doi, "found": False, "status_code": 404, "source": "OpenAlex"}
        r.raise_for_status()
        w = r.json()
        s = _work_summary(w)
        return {"doi": doi, "found": True, "status_code": r.status_code, **s}
    except Exception as exc:
        return {"doi": doi, "found": False, "error": repr(exc), "source": "OpenAlex"}


def search_openalex(query: str, *, rows: int = 5, from_year: int | None = None, timeout: float = 25.0) -> dict[str, Any]:
    params: dict[str, Any] = {"search": query, "per-page": int(rows), "sort": "relevance_score:desc"}
    if from_year:
        params["filter"] = f"from_publication_date:{from_year}-01-01"
    try:
        r = requests.get(f"{OPENALEX_BASE}/works", params=params, headers=DEFAULT_HEADERS, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        results = [_work_summary(w) for w in data.get("results", [])]
        return {"query": query, "status": "OK", "count": data.get("meta", {}).get("count"), "results": results, "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    except Exception as exc:
        return {"query": query, "status": "FAILED", "error": repr(exc), "results": [], "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def batch_verify(dois: list[str], *, pause_s: float = 0.15) -> list[dict[str, Any]]:
    out = []
    for doi in dois:
        out.append(verify_doi_openalex(doi))
        time.sleep(pause_s)
    return out
