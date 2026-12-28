#!/usr/bin/env python
"""Extract short, page-anchored numeric snippets from OpenAlex OA PDFs (V0.1.5).

What this script does
---------------------
1. Queries the OpenAlex Works API for the configured V0.1.5 benchmark-mining
   themes (planar-transformer winding loss / AC resistance / matrix planar LLC /
   PCB via current crowding & thermal / ferrite core loss / Dowell foil loss /
   planar eddy-current FEA / LLC prototypes / gapped-foil fringing) with
   ``filter=is_oa:true``.
2. Keeps only works for which OpenAlex reports ``is_oa=true`` and an OA
   ``pdf_url`` (from ``best_oa_location``, an OA ``locations`` entry, or an OA
   ``primary_location``).  DOIs already curated in V0.1.4 or already
   extracted/attempted in V0.1.3 are excluded by default so this run adds new
   literature instead of repeating prior extracts (the exclusion list and
   reasons are written to the manifest).
3. Downloads at most ``max_download_attempts`` PDFs to an external temporary
   working directory (default ``D:\\Temp\\19863\\opencode\\oa_pdfs_v015``; the
   manifest records it only as the portable placeholder
   ``<TEMP>/oa_pdfs_v015``), records URL / DOI / OpenAlex ID / license / byte
   size / SHA-256, extracts text with PyMuPDF, and keeps at most
   ``max_snippets`` (default 8) short (<=300 characters) snippets per paper
   together with a 1-based PDF page number and a keyword category.  At most
   ``max_papers`` (default 6) papers are parsed.
4. Deletes every downloaded file (successful PDFs and failed downloads) and
   records the deleted files' size / hash / deletion verification in the
   manifest using placeholder paths (never host-specific absolute paths).
5. Writes ``oa_benchmark_extracts_v015.jsonl`` (one short snippet per line)
   and ``oa_benchmark_manifest_v015.json``.

Boundaries
----------
* No full paper text is written to the repository or to the outputs; only
  metadata, short snippets (<=300 chars) and file hashes/sizes are persisted.
* Snippets are raw extracted text marked ``UNVERIFIED_SNIPPET_NOT_CURATED``.
  The JSONL is snippet data, NOT a manually curated benchmark set, NOT
  interpreted results and NOT author conclusions.
* Network calls are isolated in ``search_openalex_oa`` and ``fetch_pdf``;
  ``run_extraction`` accepts injected callables so offline tests never touch
  the network.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import fitz  # PyMuPDF
import requests

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT_DIR = ROOT / "datasets" / "literature"
DEFAULT_WORK_DIR = Path(r"D:\Temp\19863\opencode\oa_pdfs_v015")
EXTRACTS_NAME = "oa_benchmark_extracts_v015.jsonl"
MANIFEST_NAME = "oa_benchmark_manifest_v015.json"
SCHEMA_VERSION = "0.1.5"
INTERPRETATION_STATUS = "UNVERIFIED_SNIPPET_NOT_CURATED"
SOURCE_TYPE = "openalex_oa_pdf_snippet"
DOC_REF = "docs/research/oa_benchmarks_v015.md"

OPENALEX_BASE = "https://api.openalex.org"
OPENALEX_HEADERS = {"User-Agent": "PM-DOS/0.1 (mailto:research@example.org)"}
PDF_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; PM-DOS/0.1; mailto:research@example.org)",
    "Accept": "application/pdf,*/*;q=0.8",
}

# V0.1.5 targeted benchmark-mining themes (9 queries, 8 theme groups).
DEFAULT_QUERY_SPECS: list[dict[str, str]] = [
    {"query": "planar transformer winding loss measurement", "theme": "planar_winding_loss_measurement"},
    {"query": "planar transformer AC resistance", "theme": "planar_ac_resistance"},
    {"query": "matrix planar transformer LLC measurement", "theme": "matrix_planar_llc"},
    {"query": "PCB via current crowding thermal", "theme": "pcb_via_current_crowding_thermal"},
    {"query": "core loss ferrite planar transformer", "theme": "core_loss_ferrite_planar"},
    {"query": "Dowell foil winding loss measurement", "theme": "dowell_foil_winding_loss"},
    {"query": "planar transformer eddy current loss finite element", "theme": "planar_eddy_current_fea"},
    {"query": "planar transformer LLC resonant converter prototype", "theme": "planar_llc_resonant_prototype"},
    {"query": "gapped foil winding fringing field inductor loss", "theme": "dowell_foil_winding_loss"},
]

DEFAULT_ROWS_PER_QUERY = 10
DEFAULT_MAX_PAPERS = 6
DEFAULT_MIN_PAPERS = 3
DEFAULT_MAX_SNIPPETS = 8
DEFAULT_MAX_DOWNLOAD_ATTEMPTS = 18
DEFAULT_MIN_CANDIDATE_SCORE = 6.0
DEFAULT_MAX_PAGES = 60
SNIPPET_CHAR_LIMIT = 300
MAX_PDF_BYTES = 80 * 1024 * 1024
PDF_TIMEOUT = (15, 45)

# Keyword categories.  Order is the priority used to choose the single
# ``keyword`` label of a snippet and to diversify the selected snippets.
# More specific categories are listed before the broad winding_loss rule so a
# "core loss" or "Dowell" sentence is not mislabelled as generic winding loss.
KEYWORD_REGEXES: list[tuple[str, re.Pattern[str]]] = [
    (
        "ac_resistance",
        re.compile(
            r"\b(?:ac|dc|effective|winding|internal|series|equivalent|parasitic|total)?\s*resistance\b"
            r"|\bresistivit(?:y|ies)\b|\b(?:m|µ|μ|u|k)?(?:ohms?|Ω)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "core_loss",
        re.compile(
            r"\bcore[\s-]+loss(?:es)?\b|\bsteinmetz\b"
            r"|\b(?:mw|w|kw)\s*/\s*(?:cm\s*3|cm³|m\s*3|m³|dm\s*3|dm³|kg|l)\b",
            re.IGNORECASE,
        ),
    ),
    ("dowell", re.compile(r"\bdowell\b|\bferreira\b", re.IGNORECASE)),
    (
        "winding_loss",
        re.compile(
            r"\b(?:winding|copper|ac|eddy|proximity|core|total|power)\s+loss(?:es)?\b"
            r"|\bloss(?:es)?\b|\befficienc(?:y|ies)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "current_crowding",
        re.compile(
            r"\bcurrent\s+(?:crowding|density|distribution|sharing|concentration|imbalance)\b"
            r"|\bcrowding\b",
            re.IGNORECASE,
        ),
    ),
    ("via", re.compile(r"\bvias?\b|\bplated[-\s]+through[-\s]+holes?\b|\bthrough[-\s]+holes?\b", re.IGNORECASE)),
    (
        "thermal",
        re.compile(
            r"\bthermal\s+(?:resistance|resistances|model|models|management|impedance|conductivity|analysis"
            r"|simulation|network|path|paths|performance|design|vias?)\b"
            r"|\btemperature\s+rise\b|\bforced\s+cooling\b|\bheat\s+sink\b"
            r"|\b(?:k/w|w/mk|w/\(m[·.\s]?k\))\b|\d\s*(?:°c|℃)",
            re.IGNORECASE,
        ),
    ),
    (
        "eddy_proximity",
        re.compile(
            r"\b(?:eddy|proximity|skin)\s+(?:currents?|effects?|loss(?:es)?)\b|\beddy\b|\bproximity\s+effect\b",
            re.IGNORECASE,
        ),
    ),
    (
        "llc_resonant",
        re.compile(
            r"\bllc\b|\bresonant\s+(?:converter|converters|tank|network|frequency|inductor|current)\b",
            re.IGNORECASE,
        ),
    ),
    ("leakage_inductance", re.compile(r"\bleakage\s+inductance\b|\bleakage\s+inductor\b", re.IGNORECASE)),
    ("frequency", re.compile(r"\b(?:hz|khz|mhz|ghz)\b|\bfrequenc(?:y|ies)\b", re.IGNORECASE)),
    ("table", re.compile(r"\btable\s*(?:[0-9]+|[ivxlcdm]+)\b|\btable\b", re.IGNORECASE)),
    (
        "simulation",
        re.compile(
            r"\b(?:finite[-\s]+element|fea|fem|maxwell|ansys|comsol|jmag|simulat(?:ed|ion|ions)?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "experiment",
        re.compile(r"\b(?:measured|measurements?|experimental|prototype|fabricated|tested)\b", re.IGNORECASE),
    ),
    (
        "geometry",
        re.compile(
            r"\b(?:foil|layers?|turns?|windings?|thickness|width|spacing|diameter|gap|mm|µm|μm|um|mil)\b",
            re.IGNORECASE,
        ),
    ),
]
KEYWORD_PRIORITY: list[str] = [cat for cat, _ in KEYWORD_REGEXES]
STRONG_KEYWORDS: set[str] = set(KEYWORD_PRIORITY) - {"geometry"}
UNIT_NUMBER_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|mΩ|Ω|mohms?|milliohms?|ohms?|khz|mhz|ghz|hz|kw|mw|w|mm|cm|µm|μm|um|mil"
    r"|°c|℃|k/w|w/mk|w/\(m[·.\s]?k\)|a/mm2|a/mm²|µh|μh|uh|nh|pf|nf)\b",
    re.IGNORECASE,
)
DIGIT_RE = re.compile(r"\d")
REF_HEADING_RE = re.compile(
    r"^(?:\d+\.?\s*)?(?:references|bibliography|reference\s+list)$",
    re.IGNORECASE,
)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])")
# Protect labels such as "Table 2." / "Fig. 3." style prefixes from being split
# into a digit-less fragment and a number-less remainder.
PROTECTED_LABEL_RE = re.compile(
    r"(\b(?:Tables?|Tab\.|Figures?|Figs?\.|Eqs?\.|Equations?|Sections?|Sec\.|Refs?\.|No\.)\s+"
    r"(?:\(?\d+(?:\.\d+)?\)?[A-Za-z]?|[IVXLC]+))\.(?=\s)",
    re.IGNORECASE,
)


def split_sentences(text: str) -> list[str]:
    """Split a normalized block into sentences while keeping 'Table 2.' labels."""
    protected = PROTECTED_LABEL_RE.sub("\\1\u2024", text)
    parts = SENTENCE_SPLIT_RE.split(protected)
    return [p.replace("\u2024", ".").strip() for p in parts if p.strip()]


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def atomic_write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return path


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> Path:
    lines = [json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for r in records]
    return atomic_write_text(path, "\n".join(lines) + ("\n" if lines else ""))


def write_json(path: Path, obj: Any) -> Path:
    return atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n")


def normalize_doi(value: Any) -> str | None:
    if not value or not isinstance(value, str):
        return None
    doi = value.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "http://dx.doi.org/", "doi:"):
        if doi.lower().startswith(prefix):
            doi = doi[len(prefix) :]
    return doi.strip() or None


def invert_abstract(inv: dict[str, list[int]] | None) -> str:
    if not inv:
        return ""
    positions: list[tuple[int, str]] = []
    for word, idxs in inv.items():
        for i in idxs or []:
            positions.append((int(i), word))
    positions.sort()
    return " ".join(w for _, w in positions)


def detect_arxiv_id(doi: str | None, urls: list[str]) -> str | None:
    if doi:
        m = re.match(r"^10\.48550/arxiv\.(.+)$", doi, re.IGNORECASE)
        if m:
            return m.group(1).strip("/")
    for url in urls:
        if not url:
            continue
        m = re.search(r"arxiv\.org/(?:abs|pdf)/([^?#]+)", url, re.IGNORECASE)
        if m:
            val = m.group(1).strip("/")
            if val.lower().endswith(".pdf"):
                val = val[:-4]
            return val.strip("/") or None
    return None


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text.replace("\u00ad", "").replace("\u00a0", " "))
    return re.sub(r"\s+", " ", text).strip()


def truncate_snippet(text: str, limit: int = SNIPPET_CHAR_LIMIT) -> str:
    """Return ``text`` cut to at most ``limit`` characters (ellipsis included)."""
    if len(text) <= limit:
        return text
    cut = text[: max(1, limit - 3)].rstrip()
    if " " in cut:
        word_cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-")
        if len(word_cut) >= max(20, limit // 3):
            cut = word_cut
    return cut + "..."


def _segment_windows(text: str, limit: int) -> list[str]:
    """Split a long text segment into at most 4 non-overlapping short windows."""
    if len(text) <= limit:
        return [text]
    windows: list[str] = []
    remaining = text
    while len(remaining) > limit and len(windows) < 4:
        cut = remaining[: max(1, limit - 3)].rstrip()
        if " " in cut:
            word_cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-")
            if len(word_cut) >= max(20, limit // 3):
                cut = word_cut
        windows.append(cut + "...")
        remaining = remaining[len(cut) :].lstrip()
    if remaining and len(windows) < 4:
        windows.append(truncate_snippet(remaining, limit))
    return windows


# ---------------------------------------------------------------------------
# OpenAlex search and candidate metadata
# ---------------------------------------------------------------------------

SCORE_RULES: list[tuple[re.Pattern[str], float, str]] = [
    (re.compile(r"\bplanar[\s-]+(?:transformers?|magnetics?|windings?|inductors?|coils?|cores?)\b", re.I), 6.0, "planar"),
    (re.compile(r"\b(?:winding|copper)\s+loss(?:es)?\b", re.I), 5.0, "winding_loss"),
    (re.compile(r"\bac\s+resistance\b", re.I), 5.0, "ac_resistance"),
    (re.compile(r"\bcore[\s-]+loss(?:es)?\b|\bsteinmetz\b", re.I), 5.0, "core_loss"),
    (re.compile(r"\bdowell\b|\bferreira\b", re.I), 4.0, "dowell"),
    (re.compile(r"\bleakage\s+inductance\b", re.I), 3.0, "leakage"),
    (re.compile(r"\b(?:eddy|proximity)\s+(?:currents?|effects?|loss(?:es)?)\b", re.I), 4.0, "eddy_proximity"),
    (re.compile(r"\bcurrent\s+(?:crowding|sharing|distribution)\b", re.I), 4.0, "current_distribution"),
    (re.compile(r"\bvias?\b|\bplated[-\s]+through[-\s]+holes?\b|\bthrough[-\s]+holes?\b", re.I), 4.0, "via"),
    (
        re.compile(
            r"\bthermal\s+(?:model|models|resistance|management|analysis|simulation|design)\b"
            r"|\btemperature\s+rise\b|\bforced\s+cooling\b|\bthermal\s+performance\b",
            re.I,
        ),
        3.0,
        "thermal",
    ),
    (re.compile(r"\bllc\b|\bresonant\s+converters?\b", re.I), 2.0, "llc_resonant"),
    (re.compile(r"\b(?:pcb|printed\s+circuit\s+board)\b", re.I), 2.0, "pcb"),
    (re.compile(r"\binterleav(?:ed|ing)\b|\bparallel[-\s]+connected\b|\bparallel\s+conductors?\b", re.I), 3.0, "parallel_or_interleaved"),
    (re.compile(r"\b(?:finite[-\s]+element|fea|fem|maxwell|ansys|comsol|3d|3-d|three[-\s]+dimensional)\b", re.I), 2.0, "simulation"),
    (re.compile(r"\b(?:prototype|measured|measurement|experimental|verification)\b", re.I), 2.0, "experiment"),
    (re.compile(r"\b(?:reducing|reduction\s+of|lower(?:ing)?)\s+loss(?:es)?\b", re.I), 2.0, "loss_reduction"),
    (re.compile(r"\bloss(?:es)?\b", re.I), 1.0, "loss"),
]
NEGATIVE_SCORE_RULES: list[tuple[re.Pattern[str], float, str]] = [
    (re.compile(r"\b(?:motors?|stators?|rotors?|generators?)\b", re.I), -3.0, "motor_penalty"),
    (
        re.compile(
            r"\b(?:livers?|cancers?|cells?|proteins?|genes?|disease|exposure|toxicity|patients?|metabol\w*"
            r"|transcriptom\w*|bioaccumulation|food\s+web)\b",
            re.I,
        ),
        -12.0,
        "biology_penalty",
    ),
    (re.compile(r"\bwireless\s+power\s+transfer\b|\bwpt\b", re.I), -4.0, "wpt_penalty"),
    (re.compile(r"\bloudspeakers?\b|\bvoice\s+coils?\b", re.I), -8.0, "loudspeaker_penalty"),
    (re.compile(r"\bsuperconduct\w*\b", re.I), -8.0, "superconducting_penalty"),
    (re.compile(r"\bantennas?\b|\bmimo\b|\bradar\b", re.I), -6.0, "rf_penalty"),
    (re.compile(r"\belectroplating\b|\belectrodeposition\b|\bacoustic\s+streaming\b", re.I), -6.0, "electrochemistry_penalty"),
    (re.compile(r"\bllms?\b|\bbenchmarks?\b|\bsurveys?\b", re.I), -4.0, "offtopic_penalty"),
    (re.compile(r"\brogowski\s+coils?\b", re.I), -3.0, "rogowski_penalty"),
    (re.compile(r"\belectromigration\b|\bsolder\s+joints?\b", re.I), -6.0, "electromigration_penalty"),
    (re.compile(r"\bphotoreactors?\b|\blight\s+emitters?\b|\binternally\s+illuminated\b|\billumination\b", re.I), -10.0, "photoreactor_penalty"),
    (
        re.compile(
            r"\bnon[-\s]?destructive\b|\bdefect\s+detection\b|\bcrack\s+detection\b|\bcorrosion\b"
            r"|\beddy\s+current\s+(?:testing|measurement)\b",
            re.I,
        ),
        -10.0,
        "ndt_penalty",
    ),
    (re.compile(r"\bhonors\s+thesis\b", re.I), -3.0, "thesis_penalty"),
]


def score_candidate_text(title: str, abstract: str, *, license_name: str | None, work_type: str | None) -> tuple[float, list[str]]:
    text = f"{title or ''} {abstract or ''}".lower()
    score = 0.0
    reasons: list[str] = []
    for rx, weight, label in SCORE_RULES:
        if rx.search(text):
            score += weight
            reasons.append(f"+{weight:g}:{label}")
    for rx, weight, label in NEGATIVE_SCORE_RULES:
        if rx.search(text):
            score += weight
            reasons.append(f"{weight:g}:{label}")
    if license_name:
        score += 1.0
        reasons.append("+1:license_present")
        if license_name.lower().startswith("cc-by"):
            score += 1.0
            reasons.append("+1:cc_by")
    if work_type in {"article", "conference-paper"}:
        score += 1.0
        reasons.append("+1:article_or_conference")
    return round(score, 2), reasons


def _select_oa_pdf_location(work: dict[str, Any]) -> dict[str, Any] | None:
    """Return an OA location carrying a pdf_url, or None.

    Strict: the work must be flagged ``open_access.is_oa=true`` and the chosen
    location itself must be an OA location with a non-empty ``pdf_url``.
    """
    oa = work.get("open_access") or {}
    if not oa.get("is_oa"):
        return None
    candidates: list[dict[str, Any]] = []
    best = work.get("best_oa_location") or {}
    if best.get("pdf_url"):
        candidates.append(best)
    for loc in work.get("locations") or []:
        if isinstance(loc, dict) and loc.get("is_oa") and loc.get("pdf_url"):
            candidates.append(loc)
    primary = work.get("primary_location") or {}
    if primary.get("is_oa") and primary.get("pdf_url"):
        candidates.append(primary)
    for loc in candidates:
        if str(loc.get("pdf_url") or "").strip():
            return loc
    return None


def parse_openalex_work(
    work: dict[str, Any],
    *,
    query: str,
    theme: str,
    query_rank: int,
) -> dict[str, Any] | None:
    """Convert an OpenAlex work into a candidate, or None if not OA-with-PDF."""
    loc = _select_oa_pdf_location(work)
    if loc is None:
        return None
    oa = work.get("open_access") or {}
    title = str(work.get("display_name") or work.get("title") or "").strip()
    if not title:
        return None
    authors: list[str] = []
    for authorship in work.get("authorships") or []:
        name = ((authorship or {}).get("author") or {}).get("display_name")
        if name:
            authors.append(str(name))
    abstract = invert_abstract(work.get("abstract_inverted_index"))
    doi = normalize_doi(work.get("doi"))
    pdf_url = str(loc.get("pdf_url")).strip()
    oa_url = str(oa.get("oa_url") or loc.get("landing_page_url") or pdf_url).strip()
    landing_page_url = str(loc.get("landing_page_url") or "").strip() or None
    license_name = loc.get("license") or (work.get("best_oa_location") or {}).get("license")
    if not license_name:
        primary = work.get("primary_location") or {}
        if primary.get("is_oa"):
            license_name = primary.get("license")
    license_name = str(license_name) if license_name else None
    urls = [pdf_url, oa_url]
    for item in work.get("locations") or []:
        if isinstance(item, dict):
            urls.extend([str(item.get("landing_page_url") or ""), str(item.get("pdf_url") or "")])
    arxiv_id = detect_arxiv_id(doi, urls)
    score, reasons = score_candidate_text(
        title, abstract, license_name=license_name, work_type=work.get("type")
    )
    openalex_url = work.get("id")
    candidate_id = str(openalex_url).rstrip("/").rsplit("/", 1)[-1] if openalex_url else None
    if not candidate_id:
        candidate_id = "doi_" + (doi or sha256_bytes(title.encode("utf-8"))[:12]).replace("/", "_")
    source = ((work.get("primary_location") or {}).get("source") or {})
    return {
        "candidate_id": candidate_id,
        "openalex_id": candidate_id,
        "openalex_url": f"https://openalex.org/{candidate_id}" if not str(candidate_id).startswith("http") else candidate_id,
        "title": title,
        "authors": authors[:6],
        "year": work.get("publication_year"),
        "doi": doi,
        "arxiv_id": arxiv_id,
        "oa_url": oa_url,
        "landing_page_url": landing_page_url,
        "pdf_url": pdf_url,
        "license": license_name,
        "type": work.get("type"),
        "venue": source.get("display_name"),
        "is_oa": True,
        "query": query,
        "theme": theme,
        "query_rank": query_rank,
        "matched_queries": [query],
        "score": score,
        "score_reasons": reasons,
    }


def _retry_delay(resp: Any, attempt: int) -> float:
    """Delay before retrying; honours numeric Retry-After, else exponential backoff."""
    try:
        header = resp.headers.get("Retry-After") if resp is not None else None
        if header is not None:
            return max(1.0, min(30.0, float(header)))
    except (TypeError, ValueError):
        pass
    return (2.0, 5.0, 10.0)[min(attempt, 2)]


def search_openalex_oa(
    *,
    query: str,
    theme: str,
    rows: int = DEFAULT_ROWS_PER_QUERY,
    timeout: float = 30.0,
    attempts: int = 4,
) -> dict[str, Any]:
    """Live OpenAlex query restricted to OA works. Returns structured errors.

    Transient HTTP 429/5xx responses (OpenAlex applies shared-IP rate limits)
    are retried with exponential backoff, honouring a numeric ``Retry-After``
    header when present.  A query that still fails is recorded as ``FAILED``.
    """
    params = {
        "search": query,
        "per-page": int(rows),
        "filter": "is_oa:true",
        "sort": "relevance_score:desc",
    }
    last_error: str | None = None
    for attempt in range(max(1, attempts)):
        resp_obj: Any = None
        try:
            r = requests.get(f"{OPENALEX_BASE}/works", params=params, headers=OPENALEX_HEADERS, timeout=timeout)
            resp_obj = r
            r.raise_for_status()
            data = r.json()
            raw_results = data.get("results") or []
            parsed: list[dict[str, Any]] = []
            skipped_not_oa_or_no_pdf = 0
            for idx, work in enumerate(raw_results):
                cand = parse_openalex_work(work, query=query, theme=theme, query_rank=idx + 1)
                if cand is None:
                    skipped_not_oa_or_no_pdf += 1
                    continue
                parsed.append(cand)
            return {
                "query": query,
                "theme": theme,
                "status": "OK",
                "http_status": r.status_code,
                "count": (data.get("meta") or {}).get("count"),
                "returned": len(raw_results),
                "oa_with_pdf": len(parsed),
                "skipped_not_oa_or_no_pdf": skipped_not_oa_or_no_pdf,
                "results": parsed,
                "error": None,
                "retrieved_at": utc_now(),
            }
        except Exception as exc:  # network / JSON / HTTP errors are recorded, not hidden
            last_error = repr(exc)
            if attempt + 1 < attempts:
                time.sleep(_retry_delay(resp_obj, attempt))
    return {
        "query": query,
        "theme": theme,
        "status": "FAILED",
        "http_status": None,
        "count": None,
        "returned": 0,
        "oa_with_pdf": 0,
        "skipped_not_oa_or_no_pdf": 0,
        "results": [],
        "error": last_error,
        "retrieved_at": utc_now(),
    }


# ---------------------------------------------------------------------------
# Prior-version exclusions (avoid re-extracting curated / previously attempted DOIs)
# ---------------------------------------------------------------------------


def load_prior_exclusions(literature_dir: Path | None = None) -> dict[str, str]:
    """Return ``{normalized_doi_lower: reason}`` for DOIs already handled in v013/v014.

    * DOIs curated in ``curated_benchmark_points_v014.jsonl`` are excluded.
    * DOIs already extracted in ``oa_case_extracts_v013.jsonl`` are excluded.
    * DOIs whose candidate disposition in ``oa_case_manifest_v013.json`` starts
      with ``attempted_`` (download/parse failure in v013) are excluded so the
      same broken URL is not retried silently in v015.

    Missing files are ignored; the manifest records the final exclusion map.
    """
    lit = Path(literature_dir) if literature_dir else DEFAULT_OUT_DIR
    out: dict[str, str] = {}
    curated = lit / "curated_benchmark_points_v014.jsonl"
    if curated.exists():
        for line in curated.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                doi = normalize_doi(json.loads(line).get("doi"))
            except json.JSONDecodeError:
                continue
            if doi:
                out[doi.lower()] = "already_curated_in_curated_benchmark_points_v014"
    extracts = lit / "oa_case_extracts_v013.jsonl"
    if extracts.exists():
        for line in extracts.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                doi = normalize_doi(json.loads(line).get("doi"))
            except json.JSONDecodeError:
                continue
            if doi:
                out.setdefault(doi.lower(), "already_extracted_in_oa_case_extracts_v013")
    manifest = lit / "oa_case_manifest_v013.json"
    if manifest.exists():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
        for cand in data.get("candidates") or []:
            if not isinstance(cand, dict):
                continue
            disp = str(cand.get("disposition") or "")
            doi = normalize_doi(cand.get("doi"))
            if doi and disp.startswith("attempted_"):
                out.setdefault(doi.lower(), f"previously_attempted_in_oa_case_manifest_v013:{disp}")
    return out


# ---------------------------------------------------------------------------
# PDF download / hash / parse / snippet extraction
# ---------------------------------------------------------------------------


def fetch_pdf(url: str, dest: Path, *, timeout: tuple[float, float] = PDF_TIMEOUT, max_bytes: int = MAX_PDF_BYTES) -> dict[str, Any]:
    """Stream ``url`` to ``dest`` and report status, byte size, hash and magic.

    A file is created even when the response is an HTML error page, so the
    caller can hash it and clean it up uniformly. ``ok_pdf`` is True only for
    HTTP 200 responses whose body starts with a PDF magic header within the
    size limit.
    """
    info: dict[str, Any] = {
        "ok_pdf": False,
        "file_written": False,
        "http_status": None,
        "content_type": None,
        "final_url": url,
        "bytes": 0,
        "sha256": None,
        "error": None,
        "magic_hex": None,
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with requests.get(
            url,
            headers=PDF_HEADERS,
            timeout=timeout,
            stream=True,
            allow_redirects=True,
        ) as resp:
            info["http_status"] = resp.status_code
            info["content_type"] = resp.headers.get("Content-Type")
            info["final_url"] = resp.url
            if resp.status_code != 200:
                info["error"] = f"HTTP {resp.status_code}"
                # Drain a bounded amount so the failure body can be hashed/cleaned.
                with open(dest, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if not chunk:
                            break
                        f.write(chunk)
                        if f.tell() > 1024 * 1024:
                            break
                info["file_written"] = True
                return info
            too_large = False
            with open(dest, "wb") as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    f.write(chunk)
                    if f.tell() > max_bytes:
                        too_large = True
                        info["error"] = f"file exceeds max_bytes={max_bytes}"
                        break
            info["file_written"] = dest.exists()
        if too_large:
            return info
        if not dest.exists():
            info["error"] = "response body was empty"
            return info
        with open(dest, "rb") as f:
            head = f.read(1024)
        info["magic_hex"] = head[:8].hex()
        if not head.lstrip().startswith(b"%PDF-"):
            info["error"] = "response body does not start with %PDF-"
            return info
        info["ok_pdf"] = True
        return info
    except Exception as exc:
        info["error"] = repr(exc)
        if dest.exists():
            info["file_written"] = True
        return info
    finally:
        if dest.exists():
            try:
                info["bytes"] = dest.stat().st_size
                info["sha256"] = sha256_file(dest)
                info["file_written"] = True
            except OSError:
                pass


def _snippet_score(snippet: str, matched_categories: list[str]) -> float:
    score = 3.0 * len(matched_categories)
    numbers = re.findall(r"\d+(?:\.\d+)?", snippet)
    score += 0.5 * min(len(numbers), 8)
    if UNIT_NUMBER_RE.search(snippet):
        score += 3.0
    if re.search(r"(?:=|\u2248|\u00b1|\bvs\.?\b)", snippet):
        score += 1.0
    if len(snippet) < 45:
        score -= 2.0
    if re.match(r"^(?:figure|fig\.?)\s*\d+", snippet, re.IGNORECASE):
        score -= 1.0
    return round(score, 3)


def _page_blocks(page: Any) -> tuple[list[str], bool]:
    """Return normalized text blocks on a page and whether references start here."""
    try:
        raw_blocks = page.get_text("blocks")
    except Exception:
        return [], False

    def _sort_key(b: Any) -> tuple[Any, ...]:
        block_no = b[6] if len(b) > 6 and isinstance(b[6], (int, float)) else 0
        return (block_no, float(b[1]) if len(b) > 1 else 0.0, float(b[0]) if len(b) > 0 else 0.0)

    blocks: list[str] = []
    for b in sorted(raw_blocks, key=_sort_key):
        if len(b) >= 7 and b[6] != 0:
            continue  # image block
        raw = str(b[4]) if len(b) > 4 else ""
        raw = raw.replace("\u00ad", "")
        raw = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", raw)
        hit_references = False
        for line in raw.splitlines():
            if REF_HEADING_RE.match(line.strip()):
                hit_references = True
                break
        if hit_references:
            return blocks, True
        text = normalize_text(raw)
        if text:
            blocks.append(text)
    return blocks, False


def extract_snippets_from_pdf(
    pdf_path: Path | str,
    *,
    max_snippets: int = DEFAULT_MAX_SNIPPETS,
    max_pages: int = DEFAULT_MAX_PAGES,
    char_limit: int = SNIPPET_CHAR_LIMIT,
) -> dict[str, Any]:
    """Extract at most ``max_snippets`` short numeric/keyword snippets.

    Each snippet carries a 1-based ``page`` and a ``keyword`` category.  The
    function returns only the selected short snippets (never the full text)
    plus scan diagnostics (``pages_with_text``, ``stopped_at_references``).
    """
    pdf_path = Path(pdf_path)
    doc = fitz.open(str(pdf_path))
    try:
        if getattr(doc, "needs_pass", False):
            raise ValueError("encrypted PDF requires a password")
        page_count = int(doc.page_count)
        page_limit = min(page_count, max_pages)
        pages_scanned = 0
        pages_with_text = 0
        candidates: list[dict[str, Any]] = []
        seen: set[str] = set()
        order_idx = 0
        stopped_at_references = False
        for page_index in range(page_limit):
            page = doc.load_page(page_index)
            pages_scanned = page_index + 1
            blocks, hit_refs = _page_blocks(page)
            if blocks:
                pages_with_text += 1
            for block in blocks:
                for segment in split_sentences(block):
                    for window in _segment_windows(segment, char_limit):
                        snippet = window.strip()
                        order_idx += 1
                        if len(snippet) < 20 or not DIGIT_RE.search(snippet):
                            continue
                        matched = [cat for cat, rx in KEYWORD_REGEXES if rx.search(snippet)]
                        if not matched or not (set(matched) & STRONG_KEYWORDS):
                            continue
                        norm = re.sub(r"\s+", " ", snippet).strip().lower()
                        if norm in seen:
                            continue
                        seen.add(norm)
                        keyword = next(cat for cat in KEYWORD_PRIORITY if cat in matched)
                        candidates.append(
                            {
                                "page": page_index + 1,
                                "keyword": keyword,
                                "snippet": snippet,
                                "matched": matched,
                                "order_idx": order_idx,
                                "score": _snippet_score(snippet, matched),
                            }
                        )
            if hit_refs:
                stopped_at_references = True
                break
    finally:
        doc.close()

    selected: list[dict[str, Any]] = []
    used_norms: set[str] = set()

    def _pick(cand: dict[str, Any]) -> None:
        norm = re.sub(r"\s+", " ", cand["snippet"]).strip().lower()
        if norm in used_norms:
            return
        used_norms.add(norm)
        selected.append(cand)

    # Pass 1: one best candidate per keyword category (coverage / diversity).
    for category in KEYWORD_PRIORITY:
        if len(selected) >= max_snippets:
            break
        pool = [c for c in candidates if category in c["matched"]]
        if not pool:
            continue
        pool.sort(key=lambda c: (-c["score"], c["page"], c["order_idx"]))
        for cand in pool:
            norm = re.sub(r"\s+", " ", cand["snippet"]).strip().lower()
            if norm not in used_norms:
                _pick(cand)
                break
    # Pass 2: fill remaining slots by score.
    if len(selected) < max_snippets:
        for cand in sorted(candidates, key=lambda c: (-c["score"], c["page"], c["order_idx"])):
            if len(selected) >= max_snippets:
                break
            _pick(cand)

    selected.sort(key=lambda c: (c["page"], c["order_idx"]))
    snippets = [
        {
            "page": int(c["page"]),
            "keyword": c["keyword"],
            "snippet": truncate_snippet(c["snippet"], char_limit),
        }
        for c in selected[:max_snippets]
    ]
    return {
        "page_count": page_count,
        "pages_scanned": pages_scanned,
        "pages_with_text": pages_with_text,
        "stopped_at_references": stopped_at_references,
        "snippets": snippets,
    }


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


def portable_work_dir_label(work_dir: Path) -> str:
    """Return a host-independent label for the temporary working directory.

    Manifests must never persist machine-specific absolute paths.  A directory
    inside the repository is stored as a POSIX relative path; any external
    directory (the normal case: a system temp folder) is stored as
    ``<TEMP>/<directory name>``.  The hash/byte/deletion fields remain the
    authoritative audit trail.
    """
    try:
        rel = work_dir.resolve().relative_to(ROOT.resolve())
        label = rel.as_posix()
        return label if label and label != "." else "."
    except Exception:
        name = work_dir.name or "work"
        return f"<TEMP>/{name}"


def _delete_and_record(
    dest: Path,
    *,
    attempt_index: int,
    candidate_id: str,
    portable_dir_label: str,
) -> dict[str, Any]:
    """Delete a downloaded file and return its cleanup record (never hides failure)."""
    existed = dest.exists()
    size = dest.stat().st_size if existed else 0
    digest = sha256_file(dest) if existed else None
    deleted = False
    error = None
    if existed:
        try:
            dest.unlink()
            deleted = not dest.exists()
            if not deleted:
                error = "file still exists after unlink"
        except Exception as exc:
            error = repr(exc)
    verified_absent = not dest.exists()
    return {
        "attempt_index": attempt_index,
        "candidate_id": candidate_id,
        "filename": dest.name,
        "path": f"{portable_dir_label.rstrip('/')}/{dest.name}",
        "bytes": size,
        "sha256": digest,
        "existed_before_delete": existed,
        "deleted": bool(deleted),
        "verified_absent": verified_absent,
        "deleted_at": utc_now(),
        "error": error,
    }


def _dedupe_key(cand: dict[str, Any]) -> str:
    if cand.get("doi"):
        return "doi:" + str(cand["doi"]).lower()
    return "title:" + re.sub(r"\W+", " ", str(cand.get("title") or "").lower()).strip()


def _portable_output_label(path: Path) -> str:
    """Repo-relative POSIX path when under the repo, else just the file name."""
    try:
        rel = path.resolve().relative_to(ROOT.resolve())
        return rel.as_posix()
    except Exception:
        return path.name


def _count_keywords(snippets: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for s in snippets:
        key = str(s["keyword"])
        counts[key] = counts.get(key, 0) + 1
    return counts


def run_extraction(
    *,
    out_dir: Path,
    work_dir: Path,
    query_specs: list[dict[str, str]] | None = None,
    rows_per_query: int = DEFAULT_ROWS_PER_QUERY,
    max_papers: int = DEFAULT_MAX_PAPERS,
    min_papers: int = DEFAULT_MIN_PAPERS,
    max_snippets: int = DEFAULT_MAX_SNIPPETS,
    max_download_attempts: int = DEFAULT_MAX_DOWNLOAD_ATTEMPTS,
    min_candidate_score: float = DEFAULT_MIN_CANDIDATE_SCORE,
    exclude_dois: dict[str, str] | None = None,
    search_fn: Callable[..., dict[str, Any]] = search_openalex_oa,
    download_fn: Callable[..., dict[str, Any]] = fetch_pdf,
    retrieved_at: str | None = None,
    pause_between_queries_s: float = 0.0,
) -> dict[str, Any]:
    """Run search -> filter -> download -> parse -> snippets -> delete -> write.

    ``search_fn``, ``download_fn`` and ``exclude_dois`` are injectable for
    offline tests.  Returns the manifest dict (also written to ``out_dir``).
    """
    specs = [dict(s) for s in (query_specs or DEFAULT_QUERY_SPECS)]
    out_dir = Path(out_dir)
    work_dir = Path(work_dir)
    work_dir_label = portable_work_dir_label(work_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    run_retrieved_at = retrieved_at or utc_now()
    exclusions: dict[str, str] = {str(k).lower(): str(v) for k, v in (exclude_dois or {}).items()}

    # 1. Queries and candidate pool ------------------------------------------------
    query_log: list[dict[str, Any]] = []
    candidates_by_key: dict[str, dict[str, Any]] = {}
    theme_order: list[str] = []
    for spec in specs:
        query = str(spec["query"])
        theme = str(spec.get("theme") or query)
        if theme not in theme_order:
            theme_order.append(theme)
        try:
            res = search_fn(query=query, theme=theme, rows=rows_per_query)
        except Exception as exc:
            res = {"status": "FAILED", "error": repr(exc), "results": []}
        results = res.get("results") or []
        query_log.append(
            {
                "query": query,
                "theme": theme,
                "status": res.get("status", "FAILED"),
                "http_status": res.get("http_status"),
                "count": res.get("count"),
                "returned": res.get("returned", len(results)),
                "oa_with_pdf": res.get("oa_with_pdf", len(results)),
                "skipped_not_oa_or_no_pdf": res.get("skipped_not_oa_or_no_pdf"),
                "error": res.get("error"),
                "retrieved_at": res.get("retrieved_at"),
            }
        )
        for cand in results:
            if not isinstance(cand, dict):
                continue
            if not (cand.get("is_oa") and cand.get("pdf_url") and cand.get("candidate_id") and cand.get("title")):
                continue
            key = _dedupe_key(cand)
            if key in candidates_by_key:
                existing = candidates_by_key[key]
                if query not in existing["matched_queries"]:
                    existing["matched_queries"].append(query)
                continue
            cand = dict(cand)
            cand["matched_queries"] = list(cand.get("matched_queries") or [query])
            cand["disposition"] = "not_attempted"
            candidates_by_key[key] = cand
        if pause_between_queries_s > 0:
            time.sleep(pause_between_queries_s)

    candidates: list[dict[str, Any]] = list(candidates_by_key.values())
    excluded_candidates: list[dict[str, Any]] = []
    for cand in candidates:
        cand.setdefault("arxiv_id", None)
        cand.setdefault("license", None)
        cand.setdefault("doi", None)
        cand.setdefault("year", None)
        cand.setdefault("authors", [])
        cand["authors"] = list(cand["authors"] or [])[:6]
        doi_key = str(cand["doi"] or "").lower()
        if doi_key and doi_key in exclusions:
            cand["disposition"] = "excluded_prior_version"
            cand["excluded_reason"] = exclusions[doi_key]
            excluded_candidates.append(
                {
                    "candidate_id": cand.get("candidate_id"),
                    "title": cand.get("title"),
                    "doi": cand.get("doi"),
                    "reason": exclusions[doi_key],
                }
            )

    # 2. Round-robin attempt queue over themes (diverse topic coverage) ------------
    pools: dict[str, list[dict[str, Any]]] = {theme: [] for theme in theme_order}
    for cand in candidates:
        if cand.get("disposition") == "excluded_prior_version":
            continue
        theme = str(cand.get("theme") or (theme_order[0] if theme_order else "default"))
        pools.setdefault(theme, []).append(cand)
    for theme in pools:
        pools[theme].sort(
            key=lambda c: (
                -float(c.get("score") or 0.0),
                -(int(c.get("year") or 0)),
                str(c.get("candidate_id")),
            )
        )
    queue: list[dict[str, Any]] = []
    queued_keys: set[str] = set()
    idx_by_theme = {theme: 0 for theme in pools}
    while True:
        progressed = False
        for theme in pools:
            pool = pools[theme]
            while idx_by_theme[theme] < len(pool):
                cand = pool[idx_by_theme[theme]]
                idx_by_theme[theme] += 1
                key = _dedupe_key(cand)
                if key in queued_keys:
                    continue
                if float(cand.get("score") or 0.0) < min_candidate_score:
                    cand["disposition"] = "below_score_threshold"
                    continue
                queued_keys.add(key)
                queue.append(cand)
                progressed = True
                break
        if not progressed:
            break

    # 3. Download / parse / cleanup loop -------------------------------------------
    attempts: list[dict[str, Any]] = []
    papers: list[dict[str, Any]] = []
    cleanup_files: list[dict[str, Any]] = []
    stale_cleanup: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    attempted_contents: set[str] = set()
    for cand in queue:
        if len(papers) >= max_papers:
            break
        if len(attempts) >= max_download_attempts:
            break
        key = _dedupe_key(cand)
        if key in attempted_contents:
            cand["disposition"] = "skipped_duplicate"
            continue
        attempted_contents.add(key)
        attempt_index = len(attempts) + 1
        candidate_id = str(cand["candidate_id"])
        dest = work_dir / f"{candidate_id}.pdf"
        # Never leave a stale file from an earlier run mixed into this attempt:
        # remove it and record the removal separately.
        if dest.exists():
            stale = _delete_and_record(
                dest,
                attempt_index=attempt_index,
                candidate_id=candidate_id,
                portable_dir_label=work_dir_label,
            )
            stale["removed_before_attempt"] = True
            stale_cleanup.append(stale)

        download_info = download_fn(url=str(cand["pdf_url"]), dest=dest, timeout=PDF_TIMEOUT, max_bytes=MAX_PDF_BYTES)
        if not isinstance(download_info, dict):
            download_info = {"ok_pdf": False, "error": "download_fn returned non-dict"}
        attempt: dict[str, Any] = {
            "attempt_index": attempt_index,
            "candidate_id": candidate_id,
            "title": cand.get("title"),
            "doi": cand.get("doi"),
            "theme": cand.get("theme"),
            "pdf_url": cand.get("pdf_url"),
            "http_status": download_info.get("http_status"),
            "content_type": download_info.get("content_type"),
            "final_url": download_info.get("final_url"),
            "downloaded_bytes": download_info.get("bytes"),
            "downloaded_sha256": download_info.get("sha256"),
            "pdf_downloaded": bool(download_info.get("ok_pdf")),
            "pdf_sha256": None,
            "pdf_bytes": None,
            "stage": None,
            "snippet_count": 0,
            "error": None,
        }
        snippets_payload: dict[str, Any] | None = None
        file_ok = dest.exists()
        if not download_info.get("ok_pdf"):
            attempt["stage"] = "download_failed"
            attempt["error"] = download_info.get("error") or "download failed"
            if file_ok:
                attempt["downloaded_bytes"] = dest.stat().st_size
                attempt["downloaded_sha256"] = sha256_file(dest)
            cand["disposition"] = "attempted_download_failed"
        elif not file_ok:
            attempt["stage"] = "download_failed"
            attempt["error"] = "download reported ok_pdf=True but file is missing"
            cand["disposition"] = "attempted_download_failed"
        else:
            pdf_bytes = dest.stat().st_size
            pdf_sha = sha256_file(dest)
            attempt["pdf_bytes"] = pdf_bytes
            attempt["pdf_sha256"] = pdf_sha
            try:
                snippets_payload = extract_snippets_from_pdf(
                    dest, max_snippets=max_snippets, max_pages=DEFAULT_MAX_PAGES, char_limit=SNIPPET_CHAR_LIMIT
                )
            except Exception as exc:
                attempt["stage"] = "parse_failed"
                attempt["error"] = repr(exc)
                cand["disposition"] = "attempted_parse_failed"
            else:
                attempt["pages_with_text"] = snippets_payload.get("pages_with_text")
                if not snippets_payload.get("snippets"):
                    attempt["stage"] = "parse_failed"
                    if int(snippets_payload.get("pages_with_text") or 0) == 0:
                        attempt["error"] = "no extractable text layer (pages_with_text=0)"
                        cand["disposition"] = "attempted_no_text_layer"
                    else:
                        attempt["error"] = "no numeric/keyword snippets matched"
                        cand["disposition"] = "attempted_no_snippets"
                else:
                    attempt["stage"] = "parsed"
                    attempt["snippet_count"] = len(snippets_payload["snippets"])

        # Always delete the downloaded file and record the cleanup outcome.
        cleanup = _delete_and_record(
            dest,
            attempt_index=attempt_index,
            candidate_id=candidate_id,
            portable_dir_label=work_dir_label,
        )
        cleanup_files.append(cleanup)
        attempt["cleanup_deleted"] = bool(cleanup["deleted"])
        attempt["cleanup_bytes"] = cleanup["bytes"]
        attempt["cleanup_sha256"] = cleanup["sha256"]

        if attempt["stage"] == "parsed":
            if not cleanup["deleted"] or not cleanup["verified_absent"]:
                attempt["stage"] = "delete_failed"
                attempt["error"] = cleanup.get("error") or "downloaded PDF could not be deleted"
                cand["disposition"] = "attempted_delete_failed"
                snippets_payload = None
            else:
                cand["disposition"] = "selected"
                cand["selected"] = True
                paper = {
                    "candidate_id": candidate_id,
                    "openalex_id": candidate_id,
                    "title": cand.get("title"),
                    "authors": list(cand.get("authors") or [])[:6],
                    "year": cand.get("year"),
                    "doi": cand.get("doi"),
                    "arxiv_id": cand.get("arxiv_id"),
                    "oa_url": cand.get("oa_url"),
                    "landing_page_url": cand.get("landing_page_url"),
                    "pdf_url": cand.get("pdf_url"),
                    "license": cand.get("license"),
                    "type": cand.get("type"),
                    "venue": cand.get("venue"),
                    "theme": cand.get("theme"),
                    "query": cand.get("query"),
                    "pdf_sha256": attempt["pdf_sha256"],
                    "pdf_bytes": attempt["pdf_bytes"],
                    "pdf_deleted": True,
                    "page_count": snippets_payload["page_count"],
                    "pages_scanned": snippets_payload["pages_scanned"],
                    "pages_with_text": snippets_payload["pages_with_text"],
                    "stopped_at_references": snippets_payload["stopped_at_references"],
                    "snippet_count": len(snippets_payload["snippets"]),
                    "keyword_counts": _count_keywords(snippets_payload["snippets"]),
                    "retrieved_at": run_retrieved_at,
                    "usage": "uncurated raw snippet source metadata; not a validated benchmark",
                }
                papers.append(paper)
                for seq, s in enumerate(snippets_payload["snippets"], start=1):
                    quote = truncate_snippet(s["snippet"], SNIPPET_CHAR_LIMIT)
                    records.append(
                        {
                            "record_id": f"oa-v015-{candidate_id}-{seq:02d}",
                            "source_type": SOURCE_TYPE,
                            "status": "UNVERIFIED",
                            "title": cand.get("title"),
                            "authors": list(cand.get("authors") or [])[:6],
                            "year": cand.get("year"),
                            "doi": cand.get("doi"),
                            "openalex_id": candidate_id,
                            "openalex_url": f"https://openalex.org/{candidate_id}",
                            "oa_url": cand.get("oa_url"),
                            "pdf_url": cand.get("pdf_url"),
                            "license": cand.get("license"),
                            "page": int(s["page"]),
                            "keyword": s["keyword"],
                            "quote": quote,
                            "quote_char_count": len(quote),
                            "pdf_sha256": attempt["pdf_sha256"],
                            "pdf_bytes": attempt["pdf_bytes"],
                            "pdf_deleted": True,
                            "retrieved_at": run_retrieved_at,
                            "interpretation_status": INTERPRETATION_STATUS,
                            "usage": (
                                "uncurated raw snippet for manual benchmark curation only; not a validated "
                                "benchmark; verify units, operating conditions and page context before use"
                            ),
                            "doc_ref": DOC_REF,
                        }
                    )
        attempts.append(attempt)

    # Explain why the attempt loop stopped (priority: paper cap, budget, queue end).
    if len(papers) >= max_papers:
        stop_reason = "max_papers_reached"
    elif len(attempts) >= max_download_attempts:
        stop_reason = "attempt_budget_exhausted"
    else:
        stop_reason = "queue_exhausted"

    # 4. Manifest and outputs ------------------------------------------------------
    failures = [a for a in attempts if a["stage"] != "parsed"]
    remaining_files = sorted(p.name for p in work_dir.iterdir() if p.is_file()) if work_dir.exists() else []
    all_cleanup = cleanup_files + stale_cleanup
    cleanup_ok = all(f["deleted"] and f["verified_absent"] for f in all_cleanup) if all_cleanup else True
    if len(papers) == 0:
        status = "NO_DATA"
    elif len(papers) < min_papers:
        status = "INSUFFICIENT_PAPERS"
    else:
        status = "OK"

    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "generated_at": utc_now(),
        "retrieved_at": run_retrieved_at,
        "source_api": "OpenAlex",
        "source_type": SOURCE_TYPE,
        "interpretation_status": INTERPRETATION_STATUS,
        "purpose": (
            "V0.1.5 OA snippet data for later manual benchmark curation; "
            "NOT a curated benchmark dataset and NOT design-rule evidence"
        ),
        "doc_ref": DOC_REF,
        "parameters": {
            "rows_per_query": rows_per_query,
            "max_papers": max_papers,
            "min_papers": min_papers,
            "max_snippets_per_paper": max_snippets,
            "snippet_char_limit": SNIPPET_CHAR_LIMIT,
            "max_pages_scanned": DEFAULT_MAX_PAGES,
            "max_download_attempts": max_download_attempts,
            "min_candidate_score": min_candidate_score,
            "require_is_oa": True,
            "require_pdf_url": True,
            "openalex_retry_attempts": 4,
            "exclude_prior_version_dois": sorted(exclusions),
            "max_pdf_bytes": MAX_PDF_BYTES,
        },
        "queries": query_log,
        "excluded_known_candidates": excluded_candidates,
        "candidates": candidates,
        "attempt_queue_order": [c["candidate_id"] for c in queue],
        "stop_reason": stop_reason,
        "downloads": {
            "attempted": len(attempts),
            "pdf_downloaded_ok": sum(1 for a in attempts if a["pdf_downloaded"]),
            "failed": sum(1 for a in attempts if a["stage"] == "download_failed"),
            "details": attempts,
        },
        "parse": {
            "succeeded": len(papers),
            "failed": sum(1 for a in attempts if a["stage"] == "parse_failed"),
            "no_text_layer": sum(1 for a in attempts if a["stage"] == "parse_failed" and "no extractable text layer" in str(a["error"])),
            "no_matching_snippets": sum(1 for a in attempts if a["stage"] == "parse_failed" and "no numeric/keyword snippets" in str(a["error"])),
            "delete_failed": sum(1 for a in attempts if a["stage"] == "delete_failed"),
        },
        "counts": {
            "queries_total": len(query_log),
            "queries_ok": sum(1 for q in query_log if q["status"] == "OK"),
            "candidates_total": len(candidates),
            "candidates_excluded_prior_version": len(excluded_candidates),
            "download_attempts": len(attempts),
            "papers_selected": len(papers),
            "snippets_total": len(records),
            "failures_total": len(failures),
        },
        "papers": papers,
        "failures": [
            {
                "attempt_index": a["attempt_index"],
                "candidate_id": a["candidate_id"],
                "title": a["title"],
                "doi": a["doi"],
                "pdf_url": a["pdf_url"],
                "stage": a["stage"],
                "http_status": a["http_status"],
                "error": a["error"],
            }
            for a in failures
        ],
        "cleanup": {
            "work_dir": work_dir_label,
            "path_convention": (
                "<TEMP>/<work_dir name> for external temp dirs; repo-relative POSIX path if inside the repo; "
                "never a host-specific absolute path"
            ),
            "files": cleanup_files,
            "stale_files_removed_before_attempt": stale_cleanup,
            "deleted_file_count": sum(1 for f in all_cleanup if f["deleted"]),
            "total_bytes_deleted": sum(int(f["bytes"] or 0) for f in all_cleanup),
            "total_pdf_bytes_successfully_parsed": sum(int(p["pdf_bytes"] or 0) for p in papers),
            "all_files_verified_absent": bool(cleanup_ok),
            "remaining_files_in_work_dir": remaining_files,
            "verified_absent_after_run": bool(cleanup_ok and not remaining_files),
        },
        "outputs": {
            "extracts": _portable_output_label(out_dir / EXTRACTS_NAME),
            "manifest": _portable_output_label(out_dir / MANIFEST_NAME),
        },
        "notes": [
            "JSONL lines are raw PyMuPDF text extracts (quote <=300 chars) marked UNVERIFIED_SNIPPET_NOT_CURATED; they are snippet data, not curated benchmark points.",
            "No full paper text or PDF is stored in the repository; every downloaded file is hashed and deleted after snippet extraction.",
            "cleanup.work_dir and cleanup.files[].path use placeholder <TEMP>/... or repo-relative paths, never host-specific absolute paths; hashes/bytes/deleted flags are authoritative.",
            "Snippet selection and possible downstream uses are not author conclusions; operating conditions must be verified against the original paper before any benchmark curation.",
            "PDF page numbers are 1-based physical PDF page indices, not printed journal page numbers.",
            "DOIs curated in curated_benchmark_points_v014.jsonl and DOIs extracted/attempted in V0.1.3 files are excluded from the download queue (see parameters.exclude_prior_version_dois / excluded_known_candidates).",
        ],
    }

    write_jsonl(out_dir / EXTRACTS_NAME, records)
    write_json(out_dir / MANIFEST_NAME, manifest)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
    parser.add_argument("--rows-per-query", type=int, default=DEFAULT_ROWS_PER_QUERY)
    parser.add_argument("--max-papers", type=int, default=DEFAULT_MAX_PAPERS)
    parser.add_argument("--min-papers", type=int, default=DEFAULT_MIN_PAPERS)
    parser.add_argument("--max-snippets", type=int, default=DEFAULT_MAX_SNIPPETS)
    parser.add_argument("--max-download-attempts", type=int, default=DEFAULT_MAX_DOWNLOAD_ATTEMPTS)
    parser.add_argument("--min-candidate-score", type=float, default=DEFAULT_MIN_CANDIDATE_SCORE)
    parser.add_argument(
        "--ignore-prior-exclusions",
        action="store_true",
        help="do not exclude DOIs already curated in v014 or extracted/attempted in v013",
    )
    parser.add_argument("--pause-between-queries", type=float, default=0.5)
    args = parser.parse_args(argv)

    exclusions = {} if args.ignore_prior_exclusions else load_prior_exclusions(DEFAULT_OUT_DIR)
    manifest = run_extraction(
        out_dir=args.out_dir,
        work_dir=args.work_dir,
        rows_per_query=args.rows_per_query,
        max_papers=args.max_papers,
        min_papers=args.min_papers,
        max_snippets=args.max_snippets,
        max_download_attempts=args.max_download_attempts,
        min_candidate_score=args.min_candidate_score,
        exclude_dois=exclusions,
        pause_between_queries_s=args.pause_between_queries,
    )
    print(
        json.dumps(
            {
                "status": manifest["status"],
                "counts": manifest["counts"],
                "stop_reason": manifest["stop_reason"],
                "cleanup": {
                    "deleted_file_count": manifest["cleanup"]["deleted_file_count"],
                    "total_bytes_deleted": manifest["cleanup"]["total_bytes_deleted"],
                    "all_files_verified_absent": manifest["cleanup"]["all_files_verified_absent"],
                    "verified_absent_after_run": manifest["cleanup"]["verified_absent_after_run"],
                },
                "papers": [
                    {
                        "candidate_id": p["candidate_id"],
                        "title": p["title"],
                        "year": p["year"],
                        "doi": p["doi"],
                        "license": p["license"],
                        "snippet_count": p["snippet_count"],
                        "pdf_bytes": p["pdf_bytes"],
                    }
                    for p in manifest["papers"]
                ],
                "failures": [
                    {
                        "candidate_id": f["candidate_id"],
                        "stage": f["stage"],
                        "http_status": f["http_status"],
                        "error": f["error"],
                    }
                    for f in manifest["failures"]
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if manifest["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
