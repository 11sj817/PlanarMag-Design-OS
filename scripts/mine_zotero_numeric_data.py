#!/usr/bin/env python
"""Mine traceable numeric snippets from local Zotero PDF attachments (v0.1.3).

Compliance / scope
------------------
* The Zotero database is opened strictly read-only via a SQLite URI with
  ``mode=ro&immutable=1`` plus ``PRAGMA query_only=ON``.  No Zotero item,
  attachment, database or setting is modified.
* Only the user's local PDF files are opened for reading.  No full text is
  exported: each record keeps at most ``max_snippets_per_pdf`` keyword-anchored
  short snippets (<= 300 characters), page numbers, a 16-hex SHA-256 prefix and
  bibliographic metadata.  PDFs are referenced by file name/hash, not copied.
* Every emitted snippet is raw text extracted from the PDF (whitespace
  normalised, possibly truncated with an ellipsis).  It is intentionally marked
  ``UNVERIFIED_SNIPPET_NOT_CURATED``: no unit conversion, interpretation,
  correction or numeric claim is generated here.

Outputs (defaults, relative to the project root):
  datasets/literature/zotero_numeric_extracts_v013.jsonl
  datasets/literature/zotero_numeric_manifest_v013.json

The default Zotero location can be overridden with CLI arguments
(``--zotero-dir`` / ``--db`` / ``--storage-dir``) or environment variables
(``PLANARMAG_ZOTERO_DIR``, ``PLANARMAG_ZOTERO_DB``, ``PLANARMAG_ZOTERO_STORAGE``).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, sha256_text, write_json, write_text  # noqa: E402

SCHEMA_VERSION = "v013"
SOURCE_TYPE = "ZOTERO_PDF_SNIPPET"
INTERPRETATION_STATUS = "UNVERIFIED_SNIPPET_NOT_CURATED"
DEFAULT_ZOTERO_DIR = r"D:\文献\ZoteroData"
DEFAULT_OUT_JSONL = ROOT / "datasets" / "literature" / "zotero_numeric_extracts_v013.jsonl"
DEFAULT_OUT_MANIFEST = ROOT / "datasets" / "literature" / "zotero_numeric_manifest_v013.json"
MAX_SNIPPETS_PER_PDF_LIMIT = 5
MAX_SNIPPET_CHARS_LIMIT = 300
MAX_OUTPUT_BYTES = 1_000_000

# Ordered keyword table: (canonical label, regex).  Patterns are case-insensitive
# (compiled with re.IGNORECASE); Chinese labels are plain substring matches.
KEYWORD_SPECS: list[tuple[str, str]] = [
    ("Dowell", r"\bDowell(?:'s)?\b"),
    ("planar transformer", r"\bplanar[\s\-]+transformers?\b"),
    ("winding loss", r"\bwinding\s+loss(?:es)?\b"),
    ("AC resistance", r"\bAC[\s\-]+(?:winding[\s\-]+)?resistances?\b"),
    ("via", r"\bvias?\b"),
    ("Steinmetz", r"\bSteinmetz\b"),
    ("core loss", r"\bcore[\s\-]+loss(?:es)?\b"),
    ("leakage inductance", r"\bleakage\s+inductances?\b"),
    ("matrix transformer", r"\bmatrix[\s\-]+transformers?\b"),
    ("proximity effect", r"\bproximity\s+effects?\b"),
    ("skin effect", r"\bskin\s+effects?\b"),
    ("current sharing", r"\bcurrent[\s\-]+sharing\b"),
    ("eddy current", r"\beddy[\s\-]+currents?\b"),
    # 'interleaved' alone is mostly interleaved converters; require a winding/PCB context.
    (
        "interleaved winding",
        r"\binterleav(?:ed|ing)\b(?=[^.]{0,48}?\b(?:winding|windings|layer|layers|coil|coils|PCB|primary|secondary)\b)",
    ),
    ("平面变压器", r"平面变压器"),
    ("绕组损耗", r"绕组损耗"),
    ("漏感", r"漏感"),
    ("磁芯损耗", r"磁芯损耗|铁损"),
    ("过孔", r"过孔"),
]
DEFAULT_KEYWORDS: list[str] = [k for k, _ in KEYWORD_SPECS]

_DIGIT_RE = re.compile(r"\d")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
# A digit group immediately followed by an engineering unit (used only for ranking).
_UNIT_NUMBER_RE = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:%|mΩ|Ω|m[Oo]hms?|[Oo]hms?|mW|kW|MW|W|mA|A|mV|kV|V|MHz|kHz|Hz|µH|μH|uH|mH|nH|H|mm|cm|µm|μm|um|nm|°C|turns?|匝|层)(?![A-Za-z])"
)
# Markers that a line is a bibliography/reference entry rather than a result line.
_REFERENCE_HINT_RE = re.compile(
    r"^(?:\[\d+\]\s*|\(\d+\)\s*)|(?:\bIEEE Trans\.|\bIEEE J\.|\bProc\.|\bvol\.\s*\d|\bpp\.\s*\d|\bet al\.|\[CrossRef\]|doi\.org/|https?://)",
    re.IGNORECASE,
)
_VIA_CONTEXT_RE = re.compile(
    r"diameter|plated|barrel|\bhole\b|\bthermal\b|\barrays?\b|spacing|pitch|resistance|\bcurrents?\b|\bpads?\b|annular|filling|filled|copper|\bmm\b|\bmil\b|µm|μm|mΩ|过孔|孔径|孔铜",
    re.IGNORECASE,
)
_DOWELL_CONTEXT_RE = re.compile(
    r"model|equation|factor|method|approx|loss|resistance|error|formula|valid|expression|prediction",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Path / read-only database helpers
# ---------------------------------------------------------------------------


def resolve_zotero_paths(
    zotero_dir: str | Path | None = None,
    db_path: str | Path | None = None,
    storage_dir: str | Path | None = None,
) -> tuple[Path, Path]:
    """Resolve (zotero.sqlite, storage) with precedence: explicit argument > env > default."""
    explicit_dir = Path(zotero_dir) if zotero_dir is not None else None
    env_dir_raw = os.environ.get("PLANARMAG_ZOTERO_DIR")
    env_dir = Path(env_dir_raw) if env_dir_raw else None
    env_db_raw = os.environ.get("PLANARMAG_ZOTERO_DB")
    env_storage_raw = os.environ.get("PLANARMAG_ZOTERO_STORAGE")

    if db_path is not None:
        resolved_db = Path(db_path)
    elif explicit_dir is not None:
        resolved_db = explicit_dir / "zotero.sqlite"
    elif env_db_raw:
        resolved_db = Path(env_db_raw)
    else:
        resolved_db = (env_dir or Path(DEFAULT_ZOTERO_DIR)) / "zotero.sqlite"

    if storage_dir is not None:
        resolved_storage = Path(storage_dir)
    elif explicit_dir is not None:
        resolved_storage = explicit_dir / "storage"
    elif env_storage_raw:
        resolved_storage = Path(env_storage_raw)
    elif db_path is not None or env_db_raw:
        resolved_storage = resolved_db.parent / "storage"
    elif env_dir is not None:
        resolved_storage = env_dir / "storage"
    else:
        resolved_storage = Path(DEFAULT_ZOTERO_DIR) / "storage"
    return resolved_db, resolved_storage


def build_readonly_uri(db_path: str | Path) -> str:
    """Build the SQLite URI used for every Zotero connection (read-only)."""
    return Path(db_path).resolve().as_uri() + "?mode=ro&immutable=1"


def connect_zotero_readonly(db_path: str | Path) -> sqlite3.Connection:
    """Open the Zotero SQLite database strictly read-only (never writes)."""
    db = Path(db_path)
    if not db.exists():
        raise FileNotFoundError(f"Zotero database not found: {db}")
    con = sqlite3.connect(build_readonly_uri(db), uri=True)
    con.row_factory = sqlite3.Row
    # Belt-and-braces guard on top of mode=ro&immutable=1.
    con.execute("PRAGMA query_only = ON")
    return con


def _table_exists(con: sqlite3.Connection, name: str) -> bool:
    row = con.execute(
        "select 1 from sqlite_master where type='table' and name=?", (name,)
    ).fetchone()
    return row is not None


# ---------------------------------------------------------------------------
# Zotero metadata (read-only SELECTs)
# ---------------------------------------------------------------------------


@dataclass
class PdfAttachment:
    attachment_item_id: int
    attachment_key: str
    zotero_key: str
    parent_item_id: int | None
    title: str
    doi: str | None
    year: int | None
    date: str | None
    raw_path: str
    filename: str | None
    resolved_path: Path | None
    exists: bool


def parse_year(date_value: Any) -> int | None:
    """Extract the first 4-digit year (19xx/20xx) from a Zotero date string."""
    if not date_value:
        return None
    m = re.search(r"(?:19|20)\d{2}", str(date_value))
    return int(m.group(0)) if m else None


def _item_fields(con: sqlite3.Connection, item_id: int) -> dict[str, str]:
    if not (_table_exists(con, "itemData") and _table_exists(con, "fields") and _table_exists(con, "itemDataValues")):
        return {}
    q = """
    select f.fieldName, v.value
    from itemData d
    join fields f on f.fieldID = d.fieldID
    join itemDataValues v on v.valueID = d.valueID
    where d.itemID = ?
    """
    return {r["fieldName"]: r["value"] for r in con.execute(q, (item_id,))}


def _item_key(con: sqlite3.Connection, item_id: int) -> str | None:
    row = con.execute("select key from items where itemID = ?", (item_id,)).fetchone()
    return row["key"] if row else None


def _is_deleted(con: sqlite3.Connection, item_id: int) -> bool:
    if not _table_exists(con, "deletedItems"):
        return False
    return con.execute("select 1 from deletedItems where itemID = ?", (item_id,)).fetchone() is not None


def _is_pdf_attachment(content_type: str | None, path: str | None) -> bool:
    ctype = (content_type or "").lower()
    raw = (path or "").lower()
    return "pdf" in ctype or raw.endswith(".pdf")


def _resolve_attachment_path(raw_path: str, attachment_key: str, storage_dir: Path) -> tuple[Path | None, str | None]:
    if not raw_path:
        return None, None
    if raw_path.startswith("storage:"):
        filename = raw_path.split("storage:", 1)[1]
        return storage_dir / attachment_key / filename, filename
    if raw_path.startswith("attachments:"):
        # Linked attachment relative to a Zotero base directory that is not recorded here.
        rel = raw_path.split("attachments:", 1)[1].replace("\\", "/")
        p = Path(rel)
        return p, p.name
    p = Path(raw_path)
    return p, p.name or raw_path


def load_pdf_attachments(con: sqlite3.Connection, storage_dir: str | Path) -> tuple[list[PdfAttachment], dict[str, int]]:
    """Read attachment rows and parent metadata (SELECT only)."""
    storage = Path(storage_dir)
    counters = {"rows": 0, "trashed_skipped": 0, "non_pdf_skipped": 0}
    if not _table_exists(con, "itemAttachments"):
        return [], counters
    q = """
    select ia.itemID as attachment_item_id, ia.parentItemID, ia.path, ia.contentType,
           i.key as attachment_key
    from itemAttachments ia
    join items i on i.itemID = ia.itemID
    order by ia.itemID
    """
    out: list[PdfAttachment] = []
    for r in con.execute(q):
        counters["rows"] += 1
        att_id = int(r["attachment_item_id"])
        parent_id = int(r["parentItemID"]) if r["parentItemID"] is not None else None
        raw = r["path"] or ""
        if _is_deleted(con, att_id) or (parent_id is not None and _is_deleted(con, parent_id)):
            counters["trashed_skipped"] += 1
            continue
        if not _is_pdf_attachment(r["contentType"], raw):
            counters["non_pdf_skipped"] += 1
            continue
        att_key = r["attachment_key"]
        meta_id = parent_id if parent_id is not None else att_id
        fields = _item_fields(con, meta_id)
        if not fields and parent_id is not None:
            fields = _item_fields(con, att_id)
        title = (fields.get("title") or "").strip() or (fields.get("shortTitle") or "").strip()
        if not title:
            key_for_fallback = _item_key(con, meta_id) or att_key
            title = f"(untitled item {key_for_fallback})"
        doi_raw = (fields.get("DOI") or "").strip()
        doi = doi_raw or None
        date_raw = fields.get("date")
        meta_key = _item_key(con, meta_id) or att_key
        resolved, filename = _resolve_attachment_path(raw, att_key, storage)
        exists = bool(resolved is not None and resolved.is_file() and resolved.stat().st_size > 0)
        out.append(
            PdfAttachment(
                attachment_item_id=att_id,
                attachment_key=att_key,
                zotero_key=meta_key,
                parent_item_id=parent_id,
                title=title,
                doi=doi,
                year=parse_year(date_raw),
                date=str(date_raw) if date_raw is not None else None,
                raw_path=raw,
                filename=filename,
                resolved_path=resolved,
                exists=exists,
            )
        )
    return out, counters


# ---------------------------------------------------------------------------
# Pure snippet extraction helpers
# ---------------------------------------------------------------------------


def compile_keyword_specs(keywords: Sequence[str] | None = None) -> list[tuple[str, re.Pattern[str]]]:
    """Compile the requested subset (default: all) of keyword patterns."""
    if keywords is None:
        labels = list(DEFAULT_KEYWORDS)
    else:
        labels = list(keywords)
        if not labels:
            raise ValueError("keywords must not be empty")
        unknown = [k for k in labels if k not in dict(KEYWORD_SPECS)]
        if unknown:
            raise ValueError(f"unknown keyword(s): {unknown}")
    raw = dict(KEYWORD_SPECS)
    return [(label, re.compile(raw[label], re.IGNORECASE)) for label in labels]


def normalize_whitespace(text: str) -> str:
    """Collapse PDF whitespace to single spaces; drop control/format/private-use glyphs."""
    if not text:
        return ""
    cleaned = "".join(
        ch
        for ch in text
        if ch in "\n\r\t" or unicodedata.category(ch) not in ("Cc", "Cf", "Co", "Cs")
    )
    return re.sub(r"\s+", " ", cleaned).strip()


def has_numeric_token(text: str) -> bool:
    """True if the text contains at least one ASCII digit."""
    return bool(_DIGIT_RE.search(text or ""))


def find_keyword_matches(text: str, specs: Sequence[tuple[str, re.Pattern[str]]]) -> list[tuple[str, int, int]]:
    """Return (keyword, start, end) for every keyword match, ordered by position."""
    matches: list[tuple[str, int, int]] = []
    for label, pattern in specs:
        for m in pattern.finditer(text):
            if m.end() > m.start():
                matches.append((label, m.start(), m.end()))
    matches.sort(key=lambda t: (t[1], -t[2], t[0]))
    return matches


def score_snippet(snippet: str, keyword: str | None = None) -> int:
    """Heuristic usefulness score (ranking only; no semantic interpretation)."""
    units = len(_UNIT_NUMBER_RE.findall(snippet))
    numbers = len(_NUMBER_RE.findall(snippet))
    score = 3 * units + numbers
    if 40 <= len(snippet) <= 300:
        score += 1
    low = snippet.lower()
    if "=" in snippet:
        score += 2
    if "table" in low:
        score += 1
    if "%" in snippet:
        score += 1
    if len(snippet) < 20:
        score -= 2
    if _REFERENCE_HINT_RE.search(snippet):
        score -= 4
    if keyword == "via":
        if _VIA_CONTEXT_RE.search(snippet):
            score += 3
        else:
            score -= 1
    elif keyword == "Dowell" and _DOWELL_CONTEXT_RE.search(snippet):
        score += 2
    return score


def trim_snippet(text: str, start: int, end: int, max_chars: int = MAX_SNIPPET_CHARS_LIMIT) -> str | None:
    """Cut a <=max_chars window around the keyword span [start, end).

    The returned snippet is a contiguous substring of the whitespace-normalised
    input, optionally prefixed/suffixed with '…' when truncated.  Returns None if
    the keyword span cannot fit.
    """
    if max_chars < 16:
        raise ValueError("max_chars must be >= 16")
    if not (0 <= start < end <= len(text)):
        raise ValueError("invalid keyword span")
    if len(text) <= max_chars:
        return text.strip()
    window = max_chars - 2  # room for up to two ellipses
    match_len = end - start
    if match_len > window:
        return None
    center = (start + end) // 2
    a = max(0, min(center - window // 2, len(text) - window))
    b = min(len(text), a + window)
    a = max(0, b - window)
    # Snap to word boundaries without cutting into the keyword span.
    if a > 0:
        for p in range(a, min(b, a + 24)):
            if text[p] == " " and p + 1 <= start:
                a = p + 1
                break
    if b < len(text):
        for p in range(min(len(text) - 1, b - 1), max(a, b - 24) - 1, -1):
            if text[p] == " " and p >= end:
                b = p
                break
    if not (a <= start and end <= b):
        # Word-boundary snapping moved past the keyword: fall back to a plain window.
        w = max_chars - 2
        a = max(0, min(start, len(text) - w))
        b = min(len(text), a + w)
        a = max(0, b - w)
        if not (a <= start and end <= b):
            a = max(0, start - 2)
            b = min(len(text), max(end + (w - match_len), a + w))
            a = max(0, b - w)
    prefix = "…" if a > 0 else ""
    suffix = "…" if b < len(text) else ""
    out = f"{prefix}{text[a:b].strip()}{suffix}"
    if len(out) > max_chars:  # defensive; the arithmetic above should already prevent this
        out = out[:max_chars]
    return out


def _make_candidate(
    unit: str,
    page: int,
    order: int,
    specs: Sequence[tuple[str, re.Pattern[str]]],
    max_chars: int,
) -> dict[str, Any] | None:
    if not has_numeric_token(unit):
        return None
    matches = find_keyword_matches(unit, specs)
    if not matches:
        return None
    # Primary keyword = earliest match; prefer earlier table entry on position ties.
    label, start, end = min(matches, key=lambda t: (t[1], -t[2], DEFAULT_KEYWORDS.index(t[0]) if t[0] in DEFAULT_KEYWORDS else 999))
    snippet = trim_snippet(unit, start, end, max_chars)
    if not snippet or not has_numeric_token(snippet):
        return None
    if not find_keyword_matches(snippet, specs):
        return None
    return {
        "page": int(page),
        "order": int(order),
        "keyword": label,
        "snippet": snippet,
        "score": score_snippet(snippet, label),
    }


def extract_page_candidates(
    page_number: int,
    page_text: str,
    keyword_specs: Sequence[tuple[str, re.Pattern[str]]] | None = None,
    *,
    max_chars: int = MAX_SNIPPET_CHARS_LIMIT,
) -> list[dict[str, Any]]:
    """Extract numeric + keyword candidates from one page's text.

    A candidate is a single normalised line containing a keyword and a digit, or
    an adjacent two-line pair (no blank line between) where the keyword and the
    digit are split across the two lines (e.g. a heading plus its numeric row).
    Lines without any digit are filtered out.  Duplicate removal happens later
    across the whole PDF.
    """
    if keyword_specs is None:
        keyword_specs = compile_keyword_specs()
    if max_chars > MAX_SNIPPET_CHARS_LIMIT:
        raise ValueError(f"max_chars must be <= {MAX_SNIPPET_CHARS_LIMIT}")
    if not page_text:
        return []
    raw_lines = page_text.splitlines()
    nonempty: list[tuple[int, str]] = []
    for idx, line in enumerate(raw_lines):
        norm = normalize_whitespace(line)
        if norm:
            nonempty.append((idx, norm))

    candidates: list[dict[str, Any]] = []
    order = 0
    # 1) Single lines.
    single_ok: dict[int, bool] = {}
    for pos, (idx, line) in enumerate(nonempty):
        single = _make_candidate(line, page_number, order, keyword_specs, max_chars)
        single_ok[idx] = single is not None
        if single is not None:
            candidates.append(single)
            order += 1
    # 2) Adjacent line pairs where keyword / digit are split across the two lines.
    for pos in range(len(nonempty) - 1):
        idx_a, line_a = nonempty[pos]
        idx_b, line_b = nonempty[pos + 1]
        if idx_b != idx_a + 1:
            continue  # blank line separates the two blocks
        if single_ok.get(idx_a) or single_ok.get(idx_b):
            continue
        a_has_kw = bool(find_keyword_matches(line_a, keyword_specs))
        b_has_kw = bool(find_keyword_matches(line_b, keyword_specs))
        a_has_num = has_numeric_token(line_a)
        b_has_num = has_numeric_token(line_b)
        combined_ok = (a_has_kw or b_has_kw) and (a_has_num or b_has_num)
        if not combined_ok:
            continue
        pair = f"{line_a} {line_b}".strip()
        cand = _make_candidate(pair, page_number, order, keyword_specs, max_chars)
        if cand is not None:
            candidates.append(cand)
            order += 1
    return candidates


def _dedupe_key(snippet: str) -> str:
    return normalize_whitespace(snippet).lower().strip(" .,;:")


def deduplicate_candidates(candidates: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop exact duplicates and snippets contained in an already-kept snippet."""
    order_indexed = list(enumerate(candidates))
    # Keep higher-score / longer snippets first so containment removes the weaker copy.
    ordered = sorted(
        order_indexed,
        key=lambda t: (-int(t[1].get("score", 0)), -len(t[1]["snippet"]), t[0]),
    )
    kept: list[tuple[int, dict[str, Any]]] = []
    kept_keys: list[str] = []
    for idx, cand in ordered:
        key = _dedupe_key(cand["snippet"])
        if not key:
            continue
        if any(key == k or key in k or k in key for k in kept_keys):
            continue
        kept.append((idx, cand))
        kept_keys.append(key)
    kept.sort(key=lambda t: t[0])
    return [c for _, c in kept]


def select_snippets(candidates: Sequence[dict[str, Any]], max_snippets: int = MAX_SNIPPETS_PER_PDF_LIMIT) -> list[dict[str, Any]]:
    """Deduplicate and pick at most ``max_snippets`` keyword-diverse snippets per PDF."""
    if max_snippets < 0:
        raise ValueError("max_snippets must be >= 0")
    if max_snippets == 0:
        return []
    unique = deduplicate_candidates(candidates)
    ranked = sorted(
        enumerate(unique),
        key=lambda t: (-int(t[1].get("score", 0)), int(t[1].get("page", 0)), int(t[1].get("order", 0))),
    )
    chosen: list[dict[str, Any]] = []
    chosen_idx: set[int] = set()
    per_keyword: Counter[str] = Counter()
    for cap in (1, 2):
        if len(chosen) >= max_snippets:
            break
        for idx, cand in ranked:
            if len(chosen) >= max_snippets:
                break
            if idx in chosen_idx:
                continue
            kw = cand["keyword"]
            if per_keyword[kw] < cap:
                chosen.append(cand)
                chosen_idx.add(idx)
                per_keyword[kw] += 1
    if len(chosen) < max_snippets:
        for idx, cand in ranked:
            if len(chosen) >= max_snippets:
                break
            if idx in chosen_idx:
                continue
            chosen.append(cand)
            chosen_idx.add(idx)
            per_keyword[cand["keyword"]] += 1
    chosen.sort(key=lambda c: (int(c["page"]), int(c["order"])))
    return chosen


# ---------------------------------------------------------------------------
# PDF analysis (read-only, PyMuPDF)
# ---------------------------------------------------------------------------


def _import_fitz():
    try:
        import fitz  # type: ignore

        return fitz
    except ImportError as exc:  # pragma: no cover - dependency is declared in pyproject
        raise RuntimeError("PyMuPDF (fitz) is required to mine Zotero PDFs") from exc


def analyze_pdf(
    pdf_path: str | Path,
    keyword_specs: Sequence[tuple[str, re.Pattern[str]]] | None = None,
    *,
    max_snippets: int = MAX_SNIPPETS_PER_PDF_LIMIT,
    max_chars: int = MAX_SNIPPET_CHARS_LIMIT,
) -> dict[str, Any]:
    """Extract keyword/number snippets from one PDF without writing anything."""
    if keyword_specs is None:
        keyword_specs = compile_keyword_specs()
    fitz = _import_fitz()
    result: dict[str, Any] = {
        "status": "OK",
        "error_type": None,
        "message": None,
        "pages": 0,
        "text_chars": 0,
        "candidates_total": 0,
        "snippets": [],
    }
    try:
        doc = fitz.open(str(pdf_path))
    except Exception as exc:  # corrupt/unsupported file
        result["status"] = "PDF_OPEN_ERROR"
        result["error_type"] = "PDF_OPEN_ERROR"
        result["message"] = f"{type(exc).__name__}: {exc}"[:300]
        return result
    try:
        if doc.needs_pass or doc.is_encrypted:
            result["status"] = "ENCRYPTED_PDF"
            result["error_type"] = "ENCRYPTED_PDF"
            result["message"] = "PDF is encrypted or requires a password; skipped without decryption"
            return result
        pages = int(doc.page_count)
        result["pages"] = pages
        candidates: list[dict[str, Any]] = []
        page_errors: list[str] = []
        chars = 0
        for pno in range(pages):
            try:
                text = doc.load_page(pno).get_text("text") or ""
            except Exception as exc:
                page_errors.append(f"page {pno + 1}: {type(exc).__name__}")
                continue
            chars += len(text)
            candidates.extend(extract_page_candidates(pno + 1, text, keyword_specs, max_chars=max_chars))
        result["text_chars"] = chars
        result["candidates_total"] = len(candidates)
        result["snippets"] = select_snippets(candidates, max_snippets=max_snippets)
        if page_errors:
            result["status"] = "PARTIAL_PAGE_ERROR"
            result["error_type"] = "PAGE_TEXT_EXTRACTION_ERROR"
            result["message"] = "; ".join(page_errors)[:300]
        return result
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _display_path(path: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(ROOT)).replace("\\", "/")
    except Exception:
        return str(path)


def _validate_limits(max_pdfs: int | None, max_snippets_per_pdf: int, snippet_max_chars: int) -> None:
    if max_pdfs is not None and (not isinstance(max_pdfs, int) or max_pdfs < 1):
        raise ValueError("max_pdfs must be None (all) or a positive integer")
    if not isinstance(max_snippets_per_pdf, int) or not (1 <= max_snippets_per_pdf <= MAX_SNIPPETS_PER_PDF_LIMIT):
        raise ValueError(f"max_snippets_per_pdf must be in 1..{MAX_SNIPPETS_PER_PDF_LIMIT}")
    if not isinstance(snippet_max_chars, int) or not (40 <= snippet_max_chars <= MAX_SNIPPET_CHARS_LIMIT):
        raise ValueError(f"snippet_max_chars must be in 40..{MAX_SNIPPET_CHARS_LIMIT}")


def _error_entry(att: PdfAttachment, error_type: str, message: str) -> dict[str, Any]:
    return {
        "zotero_key": att.zotero_key,
        "attachment_key": att.attachment_key,
        "title": att.title,
        "doi": att.doi,
        "year": att.year,
        "pdf_filename": att.filename,
        "error_type": error_type,
        "message": message[:300],
    }


def _portable_storage_location(att: PdfAttachment) -> str | None:
    """Placeholder-based attachment location so manifests never carry absolute local paths."""
    if att.resolved_path is None:
        return None
    name = att.filename or att.resolved_path.name
    if att.raw_path.startswith("storage:"):
        return f"<ZOTERO_DATA>/storage/{att.attachment_key}/{name}"
    return f"<EXTERNAL_PATH>/{name}" if name else "<EXTERNAL_PATH>"


def _portable_raw_path(att: PdfAttachment) -> str:
    if att.raw_path.startswith("storage:"):
        return att.raw_path
    if att.raw_path.startswith("attachments:"):
        return "attachments:" + (att.filename or "")
    return "<EXTERNAL_PATH>/" + (att.filename or "") if att.filename else "<EXTERNAL_PATH>"


def _missing_entry(att: PdfAttachment) -> dict[str, Any]:
    return {
        "zotero_key": att.zotero_key,
        "attachment_key": att.attachment_key,
        "title": att.title,
        "doi": att.doi,
        "year": att.year,
        "pdf_filename": att.filename,
        "raw_path": _portable_raw_path(att),
        "resolved_path": _portable_storage_location(att),
        "reason": "FILE_NOT_FOUND_OR_EMPTY",
    }


def mine_zotero_numeric_data(
    db_path: str | Path | None = None,
    storage_dir: str | Path | None = None,
    out_jsonl: str | Path | None = None,
    out_manifest: str | Path | None = None,
    *,
    zotero_dir: str | Path | None = None,
    max_pdfs: int | None = None,
    max_snippets_per_pdf: int = MAX_SNIPPETS_PER_PDF_LIMIT,
    snippet_max_chars: int = MAX_SNIPPET_CHARS_LIMIT,
    keywords: Sequence[str] | None = None,
    retrieved_at: str | None = None,
    write_outputs: bool = True,
) -> dict[str, Any]:
    """Read-only Zotero PDF scan -> numeric extract JSONL + manifest."""
    _validate_limits(max_pdfs, max_snippets_per_pdf, snippet_max_chars)
    resolved_db, resolved_storage = resolve_zotero_paths(zotero_dir, db_path, storage_dir)
    out_jsonl = Path(out_jsonl) if out_jsonl is not None else DEFAULT_OUT_JSONL
    out_manifest = Path(out_manifest) if out_manifest is not None else DEFAULT_OUT_MANIFEST
    specs = compile_keyword_specs(keywords)
    keyword_labels = [k for k, _ in specs]
    stamp = retrieved_at or utc_now_iso()
    fitz = _import_fitz()
    pymupdf_version = getattr(fitz, "VersionBind", None) or getattr(fitz, "pymupdf_version", None)

    db_sha256 = sha256_file(resolved_db) if resolved_db.exists() else None
    con = connect_zotero_readonly(resolved_db)
    try:
        attachments, row_counters = load_pdf_attachments(con, resolved_storage)
    finally:
        con.close()

    located = [a for a in attachments if a.exists]
    missing_atts = [a for a in attachments if not a.exists]
    selected_attachments = located[:max_pdfs] if max_pdfs is not None else located
    not_scanned = located[len(selected_attachments):]

    records: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    scanned_pdfs: list[dict[str, Any]] = []
    by_keyword: Counter[str] = Counter()
    pdfs_scanned = 0
    pdfs_with_hits = 0
    pdfs_without_hits = 0
    pages_scanned = 0
    text_chars_scanned = 0

    for att in selected_attachments:
        assert att.resolved_path is not None
        try:
            full_sha = sha256_file(att.resolved_path)
        except Exception as exc:
            errors.append(_error_entry(att, "PDF_READ_ERROR", f"{type(exc).__name__}: {exc}"))
            continue
        sha_prefix = full_sha[:16]
        analysis = analyze_pdf(
            att.resolved_path,
            specs,
            max_snippets=max_snippets_per_pdf,
            max_chars=snippet_max_chars,
        )
        status = analysis["status"]
        if analysis["error_type"] is not None:
            errors.append(_error_entry(att, analysis["error_type"], analysis["message"] or ""))
        if status in ("PDF_OPEN_ERROR", "ENCRYPTED_PDF"):
            scanned_pdfs.append(
                {
                    "zotero_key": att.zotero_key,
                    "attachment_key": att.attachment_key,
                    "title": att.title,
                    "doi": att.doi,
                    "year": att.year,
                    "pdf_filename": att.filename,
                    "pdf_sha256": sha_prefix,
                    "status": status,
                    "pages": 0,
                    "text_chars": 0,
                    "snippets": 0,
                    "error_type": analysis["error_type"],
                }
            )
            continue

        pdfs_scanned += 1
        pages = int(analysis["pages"])
        pages_scanned += pages
        text_chars_scanned += int(analysis["text_chars"])
        snippets = analysis["snippets"]
        if snippets:
            pdfs_with_hits += 1
        else:
            pdfs_without_hits += 1
        for cand in snippets:
            kw = cand["keyword"]
            by_keyword[kw] += 1
            records.append(
                {
                    "source_type": SOURCE_TYPE,
                    "zotero_key": att.zotero_key,
                    "title": att.title,
                    "doi": att.doi,
                    "year": att.year,
                    "page": int(cand["page"]),
                    "keyword": kw,
                    "snippet": cand["snippet"],
                    "pdf_sha256": sha_prefix,
                    "retrieved_at": stamp,
                    "interpretation_status": INTERPRETATION_STATUS,
                    "attachment_key": att.attachment_key,
                    "pdf_filename": att.filename,
                }
            )
        scanned_pdfs.append(
            {
                "zotero_key": att.zotero_key,
                "attachment_key": att.attachment_key,
                "title": att.title,
                "doi": att.doi,
                "year": att.year,
                "pdf_filename": att.filename,
                "pdf_sha256": sha_prefix,
                "status": status,
                "pages": pages,
                "text_chars": int(analysis["text_chars"]),
                "snippets": len(snippets),
                "error_type": analysis["error_type"],
            }
        )

    # Records were appended in per-PDF (page, discovery-order) order; the stable
    # sort keeps that order inside each page.
    records.sort(key=lambda r: (r["zotero_key"], r["attachment_key"], r["page"]))
    jsonl_payload = "\n".join(json.dumps(r, ensure_ascii=True, sort_keys=True) for r in records)
    if records:
        jsonl_payload += "\n"
    jsonl_bytes = len(jsonl_payload.encode("utf-8"))
    if jsonl_bytes >= MAX_OUTPUT_BYTES:
        raise RuntimeError(
            f"JSONL output would be {jsonl_bytes} bytes, exceeding the {MAX_OUTPUT_BYTES}-byte limit; "
            "reduce --max-pdfs / --max-snippets-per-pdf / --snippet-max-chars"
        )

    non_scanned_entries = [
        {
            "zotero_key": a.zotero_key,
            "attachment_key": a.attachment_key,
            "title": a.title,
            "doi": a.doi,
            "year": a.year,
            "pdf_filename": a.filename,
            "reason": "NOT_SCANNED_DUE_TO_MAX_PDFS_LIMIT",
        }
        for a in not_scanned
    ]
    # The dataset is portable: never write the workstation's absolute Zotero paths.
    # Auditability is preserved through placeholders + zotero_db_sha256 + counts.
    source_db_placeholder = f"<ZOTERO_DATA>/{resolved_db.name}"
    source_storage_placeholder = f"<ZOTERO_DATA>/{resolved_storage.name}"
    open_or_encrypted_failures = sum(
        1 for p in scanned_pdfs if p["status"] in ("PDF_OPEN_ERROR", "ENCRYPTED_PDF")
    )
    pdfs_with_errors = sum(
        1
        for p in scanned_pdfs
        if p["status"] in ("PDF_OPEN_ERROR", "ENCRYPTED_PDF", "PARTIAL_PAGE_ERROR")
    )
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "artifact": "zotero_numeric_manifest_v013",
        "generated_at": stamp,
        "retrieved_at": stamp,
        "tool": {
            "script": "scripts/mine_zotero_numeric_data.py",
            "pymupdf_version": pymupdf_version,
            "python": sys.version.split()[0],
        },
        "source": {
            "zotero_db": source_db_placeholder,
            "zotero_storage_dir": source_storage_placeholder,
            "path_placeholders": {
                "<ZOTERO_DATA>": "local Zotero data directory configured at scan time (absolute path intentionally omitted)",
                "<EXTERNAL_PATH>": "non-storage attachment location outside <ZOTERO_DATA> (absolute path omitted)",
            },
            "sqlite_uri_scheme": "file:<encoded-abs-path>?mode=ro&immutable=1",
            "sqlite_readonly_flags": ["mode=ro", "immutable=1", "PRAGMA query_only=ON"],
            "zotero_db_sha256": db_sha256,
            "zotero_db_modified": False,
        },
        "limits": {
            "max_pdfs": max_pdfs if max_pdfs is not None else "ALL_LOCATED_PDFS",
            "max_snippets_per_pdf": max_snippets_per_pdf,
            "snippet_max_chars": snippet_max_chars,
            "max_output_bytes": MAX_OUTPUT_BYTES,
        },
        "keywords": keyword_labels,
        "counts": {
            "attachments_total_in_db": row_counters["rows"],
            "attachments_trashed_skipped": row_counters["trashed_skipped"],
            "attachments_non_pdf_skipped": row_counters["non_pdf_skipped"],
            "pdf_attachments_in_db": len(attachments),
            "pdfs_located": len(located),
            "pdfs_missing": len(missing_atts),
            "pdfs_attempted": len(selected_attachments),
            "pdfs_scanned": pdfs_scanned,
            "pdfs_open_or_encrypted_failures": open_or_encrypted_failures,
            "pdfs_with_errors": pdfs_with_errors,
            "pdfs_with_hits": pdfs_with_hits,
            "pdfs_without_hits": pdfs_without_hits,
            "pdfs_not_scanned_due_to_limit": len(not_scanned),
            "pages_scanned": pages_scanned,
            "text_chars_scanned": text_chars_scanned,
            "snippets_total": len(records),
            "errors_total": len(errors),
            "missing_pdfs_total": len(missing_atts),
        },
        "by_keyword": {k: by_keyword.get(k, 0) for k in keyword_labels},
        "missing_pdfs": [_missing_entry(a) for a in missing_atts],
        "errors": errors,
        "not_scanned_due_to_limit": non_scanned_entries,
        "scanned_pdfs": scanned_pdfs,
        "interpretation_status": INTERPRETATION_STATUS,
        "pdf_sha256_note": "pdf_sha256 stores the first 16 hex characters of the file SHA-256 (document identity only)",
        "compliance": {
            "zotero_read_only": True,
            "zotero_uri_mode": "mode=ro&immutable=1",
            "full_text_copied": False,
            "full_text_exported": False,
            "max_snippet_chars_per_record": snippet_max_chars,
            "snippets_are_verbatim_pdf_text_whitespace_normalised": True,
            "curated_or_interpreted": False,
        },
        "outputs": {
            "jsonl_path": _display_path(out_jsonl),
            "jsonl_bytes": jsonl_bytes,
            "jsonl_sha256": sha256_text(jsonl_payload),
            "manifest_path": _display_path(out_manifest),
            "snippets_total": len(records),
        },
        "notes": [
            "Snippets are uncurated, keyword-anchored raw text from local library PDFs; they are not validated literature findings.",
            "A snippet containing a number does not establish its unit, context, experimental condition or applicability.",
            "Every extract must be human-checked against the PDF (page number, table/figure context) before being used for validation.",
            "PDFs are referenced by file name and 16-hex SHA-256 prefix; no PDF or full text is copied into the project.",
        ],
    }

    if write_outputs:
        out_jsonl.parent.mkdir(parents=True, exist_ok=True)
        out_manifest.parent.mkdir(parents=True, exist_ok=True)
        write_text(out_jsonl, jsonl_payload)
        write_json(out_manifest, manifest)
    return manifest


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Read-only Zotero PDF numeric snippet miner (v0.1.3)")
    p.add_argument("--zotero-dir", default=None, help="Zotero data directory (contains zotero.sqlite and storage/)")
    p.add_argument("--db", default=None, help="Path to zotero.sqlite (overrides --zotero-dir database)")
    p.add_argument("--storage-dir", default=None, help="Zotero storage directory (default: <zotero-dir>/storage)")
    p.add_argument("--out-jsonl", default=str(DEFAULT_OUT_JSONL), help="Output JSONL path")
    p.add_argument("--out-manifest", default=str(DEFAULT_OUT_MANIFEST), help="Output manifest JSON path")
    p.add_argument("--max-pdfs", type=int, default=None, help="Scan at most N located PDFs (default: all)")
    p.add_argument("--max-snippets-per-pdf", type=int, default=MAX_SNIPPETS_PER_PDF_LIMIT, help="1..5, default 5")
    p.add_argument("--snippet-max-chars", type=int, default=MAX_SNIPPET_CHARS_LIMIT, help="40..300, default 300")
    p.add_argument("--keywords", nargs="*", default=None, help="Optional keyword subset (canonical labels)")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        manifest = mine_zotero_numeric_data(
            db_path=args.db,
            storage_dir=args.storage_dir,
            out_jsonl=args.out_jsonl,
            out_manifest=args.out_manifest,
            zotero_dir=args.zotero_dir,
            max_pdfs=args.max_pdfs,
            max_snippets_per_pdf=args.max_snippets_per_pdf,
            snippet_max_chars=args.snippet_max_chars,
            keywords=args.keywords,
        )
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    c = manifest["counts"]
    print(
        "Zotero numeric mining complete: "
        f"located={c['pdfs_located']} attempted={c['pdfs_attempted']} scanned={c['pdfs_scanned']} "
        f"missing={c['pdfs_missing']} errors={c['errors_total']} snippets={c['snippets_total']} "
        f"jsonl_bytes={manifest['outputs']['jsonl_bytes']}"
    )
    print(f"JSONL: {args.out_jsonl}")
    print(f"Manifest: {args.out_manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
