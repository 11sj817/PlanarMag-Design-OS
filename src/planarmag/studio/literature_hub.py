"""Studio V1 literature / knowledge hub — offline, read-only facade (T15).

This module is a deterministic, **local-only** entry point for the Studio
literature page and later research tasks.  It reads the repository's existing
pre-exported literature/knowledge data and prior PM020 read-only verification
artifacts; it never writes to them, never copies full texts and never contacts
any external service.

Data sources (all read-only)
----------------------------
1. ``databases/literature/catalog.jsonl`` — Zotero catalog export (metadata +
   attachment references; full texts are referenced, not stored here).
2. ``datasets/literature/curated_benchmark_points_v*.jsonl`` — page-verified
   curated benchmark points (``CURATED_NOT_REPRODUCED``).
3. ``datasets/literature/oa_benchmark_extracts_v*.jsonl`` and
   ``oa_case_extracts_v013.jsonl`` — unverified open-access snippets.
4. ``datasets/literature/zotero_numeric_extracts_v013.jsonl`` and
   ``openalex_planar_records_v013.jsonl`` — unverified snippets / metadata only.
5. ``databases/knowledge/engineering_knowledge.jsonl`` and
   ``databases/knowledge/literature_extractions.jsonl`` — distilled local
   knowledge / paper extractions.
6. ``datasets/external/planar3d_benchmarks_v015.json`` and
   ``mkf_winding_loss_reference_v013.json`` — external reference benchmarks
   (``UNVERIFIED_EXTERNAL_REFERENCE``; never curated benchmarks).
7. ``artifacts/runs/PM020-OC20-20261229/tasks/T18`` and ``T19`` plus
   ``artifacts/experiments/PM020-20261229-01a2c024/matrix6k`` — prior
   read-only benchmark verification artifacts (used when present, graceful
   missing fallback otherwise).

Provenance is never blurred: every search hit carries its source kind, source
path, evidence type, verification status and a source-tier rank.  Curated
points are not reproduced results, snippets are not curated data, external
references are not design inputs, and the 6 kW paper benchmark reproduction is
``UNVERIFIED``.  Hardware remains ``NOT_RELEASED``.

No network calls, solver calls, RPC, Zotero database access or shell commands
are used.  Exports are restricted to the caller-provided path under
``artifacts/v1_studio`` or a temporary directory and contain metadata only.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[3]

SCHEMA_VERSION = "literature_hub.v1"
BENCHMARK_PACK_SCHEMA = "benchmark_pack.v1"
HARDWARE_STATUS = "NOT_RELEASED"

# ---------------------------------------------------------------------------
# Read-only data locations (relative to the project root)
# ---------------------------------------------------------------------------

CATALOG_REL = "databases/literature/catalog.jsonl"
ENG_KNOWLEDGE_REL = "databases/knowledge/engineering_knowledge.jsonl"
LIT_EXTRACTIONS_REL = "databases/knowledge/literature_extractions.jsonl"
LITERATURE_DIR_REL = "datasets/literature"
ZOTERO_SNIPPETS_REL = "datasets/literature/zotero_numeric_extracts_v013.jsonl"
OPENALEX_RECORDS_REL = "datasets/literature/openalex_planar_records_v013.jsonl"
EXTERNAL_PLANAR3D_REL = "datasets/external/planar3d_benchmarks_v015.json"
EXTERNAL_MKF_REL = "datasets/external/mkf_winding_loss_reference_v013.json"
T18_DIR_REL = "artifacts/runs/PM020-OC20-20261229/tasks/T18"
T19_DIR_REL = "artifacts/runs/PM020-OC20-20261229/tasks/T19"
MATRIX6K_DIR_REL = "artifacts/experiments/PM020-20261229-01a2c024/matrix6k"

SHINDO_DOI = "10.1109/intelec63987.2025.11214764"
SHINDO_ZOTERO_KEY = "ZEWY43E9"
PRAKASH_DOI = "10.1109/APEC51134.2026.11517167"
PRAKASH_ZOTERO_KEY = "YY66EZPY"

DEFAULT_SEARCH_LIMIT = 20
MAX_SEARCH_LIMIT = 200

# ---------------------------------------------------------------------------
# Source tiers and evidence hierarchy definitions
# ---------------------------------------------------------------------------

SOURCE_TIERS = {
    "benchmark_artifact": 0,
    "curated_benchmark": 1,
    "literature_extraction": 2,
    "catalog": 3,
    "engineering_knowledge": 4,
    "oa_benchmark_snippet": 5,
    "oa_case_snippet": 5,
    "external_benchmark": 6,
    "openalex_metadata": 7,
    "zotero_snippet": 8,
}

SOURCE_TIER_LABELS = {
    0: "PM-DOS offline verified benchmark artifact (facts verified; reproduction status explicit)",
    1: "curated page-verified benchmark point (CURATED_NOT_REPRODUCED)",
    2: "distilled literature extraction (local knowledge JSONL)",
    3: "local catalog entry (Zotero export; fulltext availability flagged)",
    4: "engineering knowledge entry (theory / assumption / paper note)",
    5: "unverified open-access snippet (not curated data)",
    6: "unverified external reference benchmark",
    7: "OpenAlex metadata only (unverified)",
    8: "unverified Zotero PDF numeric snippet",
}

SOURCE_KIND_ALIASES = {
    "catalog": "catalog",
    "curated": "curated_benchmark",
    "curated_benchmark": "curated_benchmark",
    "curated_benchmarks": "curated_benchmark",
    "benchmark_point": "curated_benchmark",
    "oa": "oa_benchmark_snippet",
    "oa_snippet": "oa_benchmark_snippet",
    "oa_benchmark_snippet": "oa_benchmark_snippet",
    "oa_case_snippet": "oa_case_snippet",
    "zotero": "zotero_snippet",
    "zotero_snippet": "zotero_snippet",
    "zotero_numeric_snippet": "zotero_snippet",
    "openalex": "openalex_metadata",
    "openalex_metadata": "openalex_metadata",
    "knowledge": "engineering_knowledge",
    "engineering_knowledge": "engineering_knowledge",
    "literature_extraction": "literature_extraction",
    "extraction": "literature_extraction",
    "external": "external_benchmark",
    "external_benchmark": "external_benchmark",
    "external_references": "external_benchmark",
    "benchmark_artifact": "benchmark_artifact",
    "benchmark": "benchmark_artifact",
    "benchmarks": "benchmark_artifact",
}

EVIDENCE_LEVEL_LABELS_ZH = {
    "abstract": "摘要/仅元数据",
    "fulltext_verified": "全文核实（页级/全文核对产物）",
    "paper_simulation": "论文仿真",
    "paper_experiment": "论文实测",
    "self_inferred": "自行推断/本地推导",
    "catalog_fulltext_available": "目录登记全文可得（已编目有附件，未页级核实）",
    "unverified_snippets": "未核实短摘录",
    "external_references": "外部参考数据（未验证）",
}

EVIDENCE_LEVEL_DEFINITIONS = {
    "abstract": (
        "Catalog records without locally attached fulltext (fulltext_available=false), "
        "OpenAlex metadata-only records, and literature extractions whose status is ABSTRACT_ONLY."
    ),
    "fulltext_verified": (
        "Page-level / fulltext-checked artifacts: curated benchmark rows whose evidence type is "
        "not PAPER_SIMULATION / PAPER_EXPERIMENT, non-paper fulltext extractions, and T18/T19 "
        "offline verified benchmark artifacts."
    ),
    "paper_simulation": (
        "Records whose evidence type is PAPER_SIMULATION: curated points + literature "
        "extractions + engineering knowledge entries citing paper simulation results."
    ),
    "paper_experiment": (
        "Records whose evidence type is PAPER_EXPERIMENT: curated points + literature "
        "extractions + engineering knowledge entries citing paper experiments."
    ),
    "self_inferred": (
        "Local theory / engineering assumptions / local simulation notes in engineering_knowledge "
        "(THEORY, ENGINEERING_ASSUMPTION, SIMULATION). T18 d=1.0 mm derived additional-resistance "
        "values are separately flagged inside the Shindo benchmark (not separate records)."
    ),
    "catalog_fulltext_available": (
        "Catalog records with fulltext_available=true (an attachment is listed in the export); "
        "this does not mean the content was page-verified or that the fulltext is stored in the repo."
    ),
    "unverified_snippets": (
        "Open-access and Zotero numeric snippets (UNVERIFIED_SNIPPET_NOT_CURATED); never "
        "curated benchmarks or design inputs."
    ),
    "external_references": (
        "External reference benchmarks (UNVERIFIED_EXTERNAL_REFERENCE / UNVERIFIED); not "
        "PM-DOS solver results and not for training or design use without review."
    ),
}

PRIORITY_AUTHORS = (
    "Ziwei Ouyang",
    "Qiang Li",
    "Fred C. Lee",
    "David J. Perreault",
    "Kazuhiro Umetani",
    "Pranav Raj Prakash",
    "Haruki Shindo",
    "Charles R. Sullivan",
)

# ---------------------------------------------------------------------------
# Small pure helpers (never raise on malformed data)
# ---------------------------------------------------------------------------

_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_DOI_PREFIX_RE = re.compile(r"^\s*(?:doi\s*:\s*)", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")
_VERSION_RE = re.compile(r"_v(\d+)\.jsonl$", re.IGNORECASE)
_IS1_RE = re.compile(r"([\d.]+)\s*[µu]H\s*/\s*([\d.]+)\s*nH", re.IGNORECASE)

_ZOTERO_PLACEHOLDER_DIR = "<ZOTERO_DATA>"


def _sha256_file(path: Path) -> str | None:
    try:
        h = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _file_meta(root: Path, rel: str, records: int | None = None) -> dict[str, Any]:
    path = root / rel
    meta: dict[str, Any] = {"path": rel, "exists": path.is_file()}
    if meta["exists"]:
        try:
            meta["bytes"] = path.stat().st_size
        except OSError:
            meta["bytes"] = None
        meta["sha256"] = _sha256_file(path)
    if records is not None:
        meta["records"] = records
    return meta


def _read_jsonl(path: Path) -> tuple[list[dict[str, Any]], list[str], bool]:
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    if not path.is_file():
        return rows, ["missing_file"], False
    try:
        with path.open("r", encoding="utf-8") as handle:
            for lineno, line in enumerate(handle, 1):
                text = line.strip()
                if not text:
                    continue
                try:
                    obj = json.loads(text)
                except json.JSONDecodeError as exc:
                    errors.append(f"line {lineno}: {exc.msg}")
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
                else:
                    errors.append(f"line {lineno}: expected JSON object")
    except OSError as exc:
        errors.append(f"read error: {exc}")
        return rows, errors, False
    return rows, errors, True


def _read_json(path: Path) -> tuple[Any, list[str], bool]:
    if not path.is_file():
        return None, ["missing_file"], False
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle), [], True
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, [f"read error: {type(exc).__name__}"], False


def _read_csv(path: Path) -> tuple[list[dict[str, str]], list[str], bool]:
    rows: list[dict[str, str]] = []
    if not path.is_file():
        return rows, ["missing_file"], False
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                if row:
                    rows.append({str(k): ("" if v is None else str(v)) for k, v in row.items() if k is not None})
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        return rows, [f"csv read error: {type(exc).__name__}"], False
    return rows, [], True


def _clean_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return _WS_RE.sub(" ", value).strip()
    return _WS_RE.sub(" ", str(value)).strip()


def _clean_text(value: Any) -> str | None:
    text = _clean_str(value)
    return text if text else None


def _norm_text(value: Any) -> str:
    return _clean_str(value).casefold()


def _norm_doi(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text:
        return ""
    text = _DOI_PREFIX_RE.sub("", text).strip()
    low = text.casefold()
    idx = low.find("doi.org/")
    if idx >= 0:
        text = text[idx + len("doi.org/") :]
    return text.strip().strip(".,;").casefold()


def _year_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1000 <= value <= 2999 else None
    if isinstance(value, float):
        return int(value) if value.is_integer() and 1000 <= value <= 2999 else None
    if isinstance(value, str):
        match = re.search(r"(?:19|20)\d{2}", value)
        if match:
            return int(match.group(0))
    return None


def _parse_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
        return result if math.isfinite(result) else None
    if isinstance(value, str):
        text = value.strip().replace("≈", "").replace("~", "").replace("～", "")
        if not text:
            return None
        match = _NUM_RE.search(text)
        if not match:
            return None
        try:
            result = float(match.group(0))
        except ValueError:
            return None
        return result if math.isfinite(result) else None
    return None


def _as_str_list(value: Any, *, authors: bool = False) -> list[str]:
    items: list[str] = []
    if isinstance(value, (list, tuple)):
        raw_items = value
    elif isinstance(value, str):
        raw_items = [value]
    else:
        raw_items = []
    for item in raw_items:
        text = _clean_str(item)
        if authors and ";" in text and "," not in text:
            parts = [part.strip() for part in text.split(";") if part.strip()]
            items.extend(parts)
        elif text:
            items.append(text)
    return items


def _dedupe_strings(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        key = item.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _truncate(text: str | None, limit: int = 300) -> str | None:
    if not text:
        return None
    text = _clean_str(text)
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def _json_safe(value: Any) -> Any:
    """Return a deep copy containing only JSON-safe primitives."""
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(v) for v in value]
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def _redact_zotero_path(path_value: Any, attachment_key: Any) -> str | None:
    """Convert a catalog attachment path to a host-path-free placeholder."""
    text = _clean_str(path_value)
    if not text:
        return None
    name = text.replace("\\", "/").rsplit("/", 1)[-1]
    key = _clean_str(attachment_key) or "<unknown>"
    return f"{_ZOTERO_PLACEHOLDER_DIR}/storage/{key}/{name}"


def _version_from_name(name: str) -> tuple[int, str | None]:
    match = _VERSION_RE.search(name)
    if not match:
        return 0, None
    number = int(match.group(1))
    return number, f"v{number:03d}"


# ---------------------------------------------------------------------------
# LiteratureHub
# ---------------------------------------------------------------------------


class LiteratureHub:
    """Read-only local literature/knowledge facade.

    ``root`` defaults to the repository root.  Passing another directory is
    useful for isolated tests; missing files degrade to empty sections with
    warnings instead of raising.
    """

    def __init__(self, root: str | os.PathLike[str] | None = None) -> None:
        self.root = Path(root).resolve() if root is not None else PROJECT_ROOT
        self._cache: dict[str, Any] | None = None
        self._cache_signature: tuple[Any, ...] | None = None

    # -- cache / watchers -------------------------------------------------

    def clear_cache(self) -> None:
        self._cache = None
        self._cache_signature = None

    def _literature_dir(self) -> Path:
        return self.root / LITERATURE_DIR_REL

    def _glob_literature(self, pattern: str) -> list[Path]:
        directory = self._literature_dir()
        if not directory.is_dir():
            return []
        try:
            return sorted(p for p in directory.glob(pattern) if p.is_file())
        except OSError:
            return []

    def _watched_paths(self) -> list[str]:
        rels: set[str] = {
            CATALOG_REL,
            ENG_KNOWLEDGE_REL,
            LIT_EXTRACTIONS_REL,
            ZOTERO_SNIPPETS_REL,
            OPENALEX_RECORDS_REL,
            EXTERNAL_PLANAR3D_REL,
            EXTERNAL_MKF_REL,
            f"{MATRIX6K_DIR_REL}/difference.csv",
            f"{MATRIX6K_DIR_REL}/recalculation.json",
        }
        for dir_rel in (T18_DIR_REL, T19_DIR_REL):
            directory = self.root / dir_rel
            if directory.is_dir():
                try:
                    for path in sorted(directory.iterdir()):
                        if path.is_file():
                            rels.add(path.relative_to(self.root).as_posix())
                except OSError:
                    pass
        for pattern in (
            "curated_benchmark_points_v*.jsonl",
            "oa_benchmark_extracts_v*.jsonl",
            "oa_case_extracts_v*.jsonl",
        ):
            for path in self._glob_literature(pattern):
                rels.add(path.relative_to(self.root).as_posix())
        return sorted(rels)

    def _signature(self) -> tuple[Any, ...]:
        items: list[tuple[str, bool, int, int]] = []
        for rel in self._watched_paths():
            path = self.root / rel
            try:
                stat = path.stat()
                items.append((rel, True, stat.st_mtime_ns, stat.st_size))
            except OSError:
                items.append((rel, False, 0, 0))
        return tuple(items)

    def _ensure_loaded(self) -> dict[str, Any]:
        signature = self._signature()
        if self._cache is None or signature != self._cache_signature:
            self._cache = self._load()
            self._cache_signature = signature
        return self._cache

    # -- loading ----------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        root = self.root
        warnings: list[str] = []
        data_files: list[dict[str, Any]] = []

        # 1. catalog ------------------------------------------------------
        catalog_rows, catalog_errors, catalog_ok = _read_jsonl(root / CATALOG_REL)
        catalog_meta = _file_meta(root, CATALOG_REL, len(catalog_rows))
        data_files.append(catalog_meta)
        for error in catalog_errors:
            if error != "missing_file":
                warnings.append(f"catalog:{error}")

        # 2. curated benchmark points (all versions, dedupe by case_id) ---
        curated_files: list[dict[str, Any]] = []
        curated_candidates: dict[str, tuple[int, int, str, dict[str, Any]]] = {}
        order = 0
        for path in self._glob_literature("curated_benchmark_points_v*.jsonl"):
            rel = path.relative_to(root).as_posix()
            rows, errors, _ = _read_jsonl(path)
            version_num, version_label = _version_from_name(path.name)
            meta = _file_meta(root, rel, len(rows))
            meta["version"] = version_label
            curated_files.append(meta)
            data_files.append(meta)
            for error in errors:
                if error != "missing_file":
                    warnings.append(f"{rel}:{error}")
            for row in rows:
                order += 1
                case_id = _clean_str(row.get("case_id")) or f"{path.stem}-{order}"
                previous = curated_candidates.get(case_id)
                if previous is None or (version_num, order) >= (previous[0], previous[1]):
                    curated_candidates[case_id] = (version_num, order, rel, row)
        curated_records: list[dict[str, Any]] = []
        for case_id, (version_num, _order, rel, row) in curated_candidates.items():
            curated_records.append(
                {
                    "case_id": case_id,
                    "row": row,
                    "source_path": rel,
                    "version": version_num,
                }
            )
        curated_records.sort(key=lambda item: (item["version"], item["case_id"]))

        # 3. OA snippets ---------------------------------------------------
        oa_files: list[dict[str, Any]] = []
        oa_records: list[dict[str, Any]] = []
        oa_seen_ids: dict[str, int] = {}
        for pattern in ("oa_benchmark_extracts_v*.jsonl", "oa_case_extracts_v*.jsonl"):
            for path in self._glob_literature(pattern):
                rel = path.relative_to(root).as_posix()
                rows, errors, _ = _read_jsonl(path)
                kind = "oa_case_snippet" if path.name.startswith("oa_case_extracts") else "oa_benchmark_snippet"
                meta = _file_meta(root, rel, len(rows))
                meta["kind"] = kind
                oa_files.append(meta)
                data_files.append(meta)
                for error in errors:
                    if error != "missing_file":
                        warnings.append(f"{rel}:{error}")
                for idx, row in enumerate(rows, 1):
                    raw_id = _clean_str(row.get("record_id"))
                    if not raw_id:
                        if kind == "oa_case_snippet":
                            raw_id = f"oa-v013-{idx:03d}"
                        else:
                            raw_id = f"{path.stem}-{idx:03d}"
                    record_id = raw_id
                    if record_id in oa_seen_ids:
                        record_id = f"{raw_id}#{idx}"
                    oa_seen_ids[record_id] = 1
                    oa_records.append(
                        {
                            "record_id": record_id,
                            "row": row,
                            "source_path": rel,
                            "source_kind": kind,
                        }
                    )

        # 4. Zotero numeric snippets / OpenAlex metadata -------------------
        zotero_rows, zotero_errors, _ = _read_jsonl(root / ZOTERO_SNIPPETS_REL)
        zotero_meta = _file_meta(root, ZOTERO_SNIPPETS_REL, len(zotero_rows))
        data_files.append(zotero_meta)
        for error in zotero_errors:
            if error != "missing_file":
                warnings.append(f"zotero_snippets:{error}")

        openalex_rows, openalex_errors, _ = _read_jsonl(root / OPENALEX_RECORDS_REL)
        openalex_meta = _file_meta(root, OPENALEX_RECORDS_REL, len(openalex_rows))
        data_files.append(openalex_meta)
        for error in openalex_errors:
            if error != "missing_file":
                warnings.append(f"openalex_records:{error}")

        # 5. knowledge JSONL ----------------------------------------------
        eng_rows, eng_errors, _ = _read_jsonl(root / ENG_KNOWLEDGE_REL)
        eng_meta = _file_meta(root, ENG_KNOWLEDGE_REL, len(eng_rows))
        data_files.append(eng_meta)
        for error in eng_errors:
            if error != "missing_file":
                warnings.append(f"engineering_knowledge:{error}")

        ext_rows, ext_errors, _ = _read_jsonl(root / LIT_EXTRACTIONS_REL)
        ext_meta = _file_meta(root, LIT_EXTRACTIONS_REL, len(ext_rows))
        data_files.append(ext_meta)
        for error in ext_errors:
            if error != "missing_file":
                warnings.append(f"literature_extractions:{error}")

        # 6. external benchmarks ------------------------------------------
        planar3d_json, planar3d_errors, _ = _read_json(root / EXTERNAL_PLANAR3D_REL)
        planar3d_cases: list[dict[str, Any]] = []
        if isinstance(planar3d_json, dict) and isinstance(planar3d_json.get("cases"), list):
            planar3d_cases = [c for c in planar3d_json["cases"] if isinstance(c, dict)]
        planar3d_meta = _file_meta(root, EXTERNAL_PLANAR3D_REL, len(planar3d_cases))
        data_files.append(planar3d_meta)
        for error in planar3d_errors:
            if error != "missing_file":
                warnings.append(f"planar3d_benchmarks:{error}")

        mkf_json, mkf_errors, _ = _read_json(root / EXTERNAL_MKF_REL)
        mkf_cases: list[dict[str, Any]] = []
        if isinstance(mkf_json, dict) and isinstance(mkf_json.get("cases"), list):
            mkf_cases = [c for c in mkf_json["cases"] if isinstance(c, dict)]
        mkf_meta = _file_meta(root, EXTERNAL_MKF_REL, len(mkf_cases))
        data_files.append(mkf_meta)
        for error in mkf_errors:
            if error != "missing_file":
                warnings.append(f"mkf_reference:{error}")

        loaded: dict[str, Any] = {
            "catalog_rows": catalog_rows,
            "catalog_meta": catalog_meta,
            "curated_files": curated_files,
            "curated_records": curated_records,
            "oa_files": oa_files,
            "oa_records": oa_records,
            "zotero_rows": zotero_rows,
            "zotero_meta": zotero_meta,
            "openalex_rows": openalex_rows,
            "openalex_meta": openalex_meta,
            "eng_rows": eng_rows,
            "eng_meta": eng_meta,
            "ext_rows": ext_rows,
            "ext_meta": ext_meta,
            "planar3d_json": planar3d_json,
            "planar3d_cases": planar3d_cases,
            "planar3d_meta": planar3d_meta,
            "mkf_json": mkf_json,
            "mkf_cases": mkf_cases,
            "mkf_meta": mkf_meta,
            "data_files": data_files,
            "warnings": warnings,
        }

        # 7. PM020 artifacts -------------------------------------------------
        loaded["t18"] = self._load_t18()
        loaded["t19"] = self._load_t19()
        loaded["matrix6k"] = self._load_matrix6k()

        # Lookup maps --------------------------------------------------------
        cat_by_id: dict[str, dict[str, Any]] = {}
        cat_by_zk: dict[str, dict[str, Any]] = {}
        cat_by_doi: dict[str, dict[str, Any]] = {}
        cat_by_title: dict[str, dict[str, Any]] = {}
        for row in catalog_rows:
            rid = _clean_str(row.get("record_id")).casefold()
            if rid:
                cat_by_id[rid] = row
            zk = _clean_str(row.get("zotero_key")).upper()
            if zk:
                cat_by_zk[zk] = row
            doi = _norm_doi(row.get("doi"))
            if doi:
                cat_by_doi[doi] = row
            title_key = _norm_text(row.get("title"))
            if title_key:
                cat_by_title[title_key] = row
        loaded["cat_by_id"] = cat_by_id
        loaded["cat_by_zk"] = cat_by_zk
        loaded["cat_by_doi"] = cat_by_doi
        loaded["cat_by_title"] = cat_by_title

        loaded["shindo_paper"] = self._shindo_paper_meta(loaded)
        loaded["prakash_paper"] = self._prakash_paper_meta(loaded)

        loaded["docs"] = self._build_docs(loaded)
        loaded["doc_by_id"] = {doc["record_id"]: doc for doc in loaded["docs"]}
        loaded["works"], loaded["authors_index"] = self._build_authors(loaded)
        return loaded

    def _load_t18(self) -> dict[str, Any]:
        root = self.root
        files: list[dict[str, Any]] = []
        for name in ("report.md", "result.json", "shindo2025_via_resistance_4x2.csv"):
            rel = f"{T18_DIR_REL}/{name}"
            files.append(_file_meta(root, rel))
        result, result_errors, result_ok = _read_json(root / T18_DIR_REL / "result.json")
        csv_rows, csv_errors, csv_ok = _read_csv(root / T18_DIR_REL / "shindo2025_via_resistance_4x2.csv")
        rows_source = None
        rows_raw: list[dict[str, Any]] = []
        if csv_ok and csv_rows:
            rows_raw = csv_rows
            rows_source = "csv"
        elif isinstance(result, dict) and isinstance(result.get("resistance_table_4x2_rows"), list):
            rows_raw = [r for r in result["resistance_table_4x2_rows"] if isinstance(r, dict)]
            rows_source = "result_json"
        return {
            "dir": T18_DIR_REL,
            "files": files,
            "result": result if isinstance(result, dict) else None,
            "result_ok": result_ok,
            "result_errors": result_errors,
            "csv_rows": csv_rows,
            "csv_ok": csv_ok,
            "csv_errors": csv_errors,
            "rows_raw": rows_raw,
            "rows_source": rows_source,
            "available": bool(rows_raw or (isinstance(result, dict) and result)),
        }

    def _load_t19(self) -> dict[str, Any]:
        root = self.root
        files: list[dict[str, Any]] = []
        for name in ("report.md", "result.json", "paper_facts.csv"):
            rel = f"{T19_DIR_REL}/{name}"
            files.append(_file_meta(root, rel))
        result, result_errors, result_ok = _read_json(root / T19_DIR_REL / "result.json")
        csv_rows, csv_errors, csv_ok = _read_csv(root / T19_DIR_REL / "paper_facts.csv")
        return {
            "dir": T19_DIR_REL,
            "files": files,
            "result": result if isinstance(result, dict) else None,
            "result_ok": result_ok,
            "result_errors": result_errors,
            "csv_rows": csv_rows,
            "csv_ok": csv_ok,
            "csv_errors": csv_errors,
            "available": bool(isinstance(result, dict) or csv_rows),
        }

    def _load_matrix6k(self) -> dict[str, Any]:
        root = self.root
        files = [
            _file_meta(root, f"{MATRIX6K_DIR_REL}/difference.csv"),
            _file_meta(root, f"{MATRIX6K_DIR_REL}/recalculation.json"),
        ]
        diff_rows, diff_errors, diff_ok = _read_csv(root / MATRIX6K_DIR_REL / "difference.csv")
        recalc, recalc_errors, recalc_ok = _read_json(root / MATRIX6K_DIR_REL / "recalculation.json")
        return {
            "dir": MATRIX6K_DIR_REL,
            "files": files,
            "difference_rows": diff_rows,
            "difference_ok": diff_ok,
            "difference_errors": diff_errors,
            "recalculation": recalc if isinstance(recalc, dict) else None,
            "recalculation_ok": recalc_ok,
            "recalculation_errors": recalc_errors,
        }

    # -- paper metadata helpers -------------------------------------------

    def _shindo_paper_meta(self, loaded: dict[str, Any]) -> dict[str, Any]:
        t18_result = loaded["t18"].get("result") or {}
        meta = t18_result.get("paper_metadata") if isinstance(t18_result, dict) else None
        paper: dict[str, Any] = {}
        if isinstance(meta, dict):
            paper = {
                "title": _clean_text(meta.get("title")),
                "authors": _as_str_list(meta.get("authors"), authors=True),
                "venue": _clean_text(meta.get("venue")),
                "year": _year_int(meta.get("year")),
                "doi": _clean_text(meta.get("doi")),
            }
        cat = loaded["cat_by_doi"].get(_norm_doi(SHINDO_DOI)) or loaded["cat_by_zk"].get(SHINDO_ZOTERO_KEY)
        if cat is not None:
            paper.setdefault("title", _clean_text(cat.get("title")))
            if not paper.get("title"):
                paper["title"] = _clean_text(cat.get("title"))
            if not paper.get("authors"):
                paper["authors"] = _as_str_list(cat.get("authors"), authors=True)
            if not paper.get("venue"):
                paper["venue"] = _clean_text(cat.get("venue"))
            if paper.get("year") is None:
                paper["year"] = _year_int(cat.get("year"))
            if not paper.get("doi"):
                paper["doi"] = _clean_text(cat.get("doi"))
            paper["catalog_record_id"] = _clean_text(cat.get("record_id"))
            paper["zotero_key"] = _clean_text(cat.get("zotero_key"))
        if not paper.get("zotero_key"):
            paper["zotero_key"] = SHINDO_ZOTERO_KEY
        if not paper.get("doi"):
            paper["doi"] = SHINDO_DOI
        paper.setdefault("authors", [])
        paper.setdefault("catalog_record_id", None)
        return paper

    def _prakash_paper_meta(self, loaded: dict[str, Any]) -> dict[str, Any]:
        t19_result = loaded["t19"].get("result") or {}
        meta = t19_result.get("paper") if isinstance(t19_result, dict) else None
        paper: dict[str, Any] = {}
        if isinstance(meta, dict):
            paper = {
                "title": _clean_text(meta.get("title")),
                "authors": _as_str_list(meta.get("authors"), authors=True),
                "venue": _clean_text(meta.get("venue")),
                "year": _year_int(meta.get("year")),
                "doi": _clean_text(meta.get("doi")),
                "zotero_key": _clean_text(meta.get("zotero_key")),
                "attachment_key": _clean_text(meta.get("attachment_key")),
                "pdf_pages": meta.get("pdf_pages"),
                "proceedings_pages": _clean_text(meta.get("proceedings_pages")),
                "pdf_path_template": _clean_text(meta.get("pdf_path_template")),
                "pdf_size_bytes": meta.get("pdf_size_bytes"),
                "pdf_sha256": _clean_text(meta.get("pdf_sha256")),
            }
        cat = loaded["cat_by_doi"].get(_norm_doi(PRAKASH_DOI)) or loaded["cat_by_zk"].get(PRAKASH_ZOTERO_KEY)
        if cat is not None:
            if not paper.get("title"):
                paper["title"] = _clean_text(cat.get("title"))
            if not paper.get("authors"):
                paper["authors"] = _as_str_list(cat.get("authors"), authors=True)
            if not paper.get("venue"):
                paper["venue"] = _clean_text(cat.get("venue"))
            if paper.get("year") is None:
                paper["year"] = _year_int(cat.get("year"))
            if not paper.get("doi"):
                paper["doi"] = _clean_text(cat.get("doi"))
            paper.setdefault("zotero_key", _clean_text(cat.get("zotero_key")))
            paper["catalog_record_id"] = _clean_text(cat.get("record_id"))
        if not paper.get("zotero_key"):
            paper["zotero_key"] = PRAKASH_ZOTERO_KEY
        if not paper.get("doi"):
            paper["doi"] = PRAKASH_DOI
        paper.setdefault("authors", [])
        paper.setdefault("catalog_record_id", None)
        return paper

    # -- unified search documents ----------------------------------------

    def _build_docs(self, loaded: dict[str, Any]) -> list[dict[str, Any]]:
        docs: list[dict[str, Any]] = []

        # catalog -----------------------------------------------------------
        for row in loaded["catalog_rows"]:
            record_id = _clean_str(row.get("record_id")) or f"catalog-{len(docs) + 1}"
            fulltext = bool(row.get("fulltext_available"))
            attachments = row.get("attachments") if isinstance(row.get("attachments"), list) else []
            first_key = None
            for att in attachments:
                if isinstance(att, dict) and att.get("attachment_key"):
                    first_key = _clean_str(att.get("attachment_key"))
                    break
            authors = _as_str_list(row.get("authors"), authors=True)
            doc = {
                "record_id": record_id,
                "source_kind": "catalog",
                "source_path": CATALOG_REL,
                "title": _clean_str(row.get("title")) or record_id,
                "authors": authors,
                "year": _year_int(row.get("year")),
                "venue": _clean_text(row.get("venue")),
                "doi": _clean_text(row.get("doi")),
                "abstract": _clean_text(row.get("abstract")),
                "topics": _as_str_list(row.get("research_topics")),
                "keywords": _as_str_list(row.get("tags")) + _as_str_list(row.get("collections")),
                "snippet": None,
                "evidence_type": _clean_str(row.get("evidence_status")) or "CATALOGED",
                "verification_status": _clean_str(row.get("evidence_status")) or "CATALOGED",
                "status": "CATALOGED_FULLTEXT_AVAILABLE" if fulltext else "CATALOGED_NO_FULLTEXT_ATTACHED",
                "fulltext_available": fulltext,
                "zotero_key": _clean_text(row.get("zotero_key")),
                "url": _clean_text(row.get("url")),
                "attachment_key": first_key,
                "_raw": row,
            }
            doc["source_tier"] = SOURCE_TIERS["catalog"]
            doc["source_tier_label"] = SOURCE_TIER_LABELS[SOURCE_TIERS["catalog"]]
            doc["evidence_level"] = "catalog_fulltext_available" if fulltext else "abstract"
            docs.append(doc)

        # curated benchmark points -----------------------------------------
        for item in loaded["curated_records"]:
            row = item["row"]
            case_id = item["case_id"]
            zk = _clean_str(row.get("zotero_key")).upper()
            doi = _norm_doi(row.get("doi"))
            cat = loaded["cat_by_zk"].get(zk) if zk else None
            if cat is None and doi:
                cat = loaded["cat_by_doi"].get(doi)
            if cat is None:
                cat = loaded["cat_by_title"].get(_norm_text(row.get("title")))
            authors = _as_str_list(cat.get("authors"), authors=True) if cat else []
            topic = _clean_str(row.get("topic")) or "unclassified"
            evidence_type = _clean_str(row.get("source_kind")) or "UNKNOWN"
            doc = {
                "record_id": case_id,
                "source_kind": "curated_benchmark",
                "source_path": item["source_path"],
                "title": _clean_str(row.get("title")) or case_id,
                "authors": authors,
                "year": _year_int(row.get("year")),
                "venue": _clean_text(cat.get("venue")) if cat else None,
                "doi": _clean_text(row.get("doi")),
                "abstract": None,
                "topics": [topic],
                "keywords": [
                    _clean_str(row.get("quantity")),
                    _clean_str(row.get("unit")),
                    evidence_type,
                ],
                "snippet": _truncate(_clean_str(row.get("quote")), 300),
                "evidence_type": evidence_type,
                "verification_status": _clean_str(row.get("verification_status")) or "CURATED_FROM_SOURCE_PAGE_AND_SNIPPET",
                "status": _clean_str(row.get("status")) or "CURATED_NOT_REPRODUCED",
                "fulltext_available": False,
                "zotero_key": _clean_text(row.get("zotero_key")),
                "url": _clean_text(row.get("source_url")),
                "attachment_key": _clean_text(row.get("attachment_key")),
                "_raw": row,
                "_catalog": cat,
            }
            doc["source_tier"] = SOURCE_TIERS["curated_benchmark"]
            doc["source_tier_label"] = SOURCE_TIER_LABELS[SOURCE_TIERS["curated_benchmark"]]
            if evidence_type.upper() == "PAPER_SIMULATION":
                doc["evidence_level"] = "paper_simulation"
            elif evidence_type.upper() == "PAPER_EXPERIMENT":
                doc["evidence_level"] = "paper_experiment"
            else:
                doc["evidence_level"] = "fulltext_verified"
            docs.append(doc)

        # OA snippets --------------------------------------------------------
        for item in loaded["oa_records"]:
            row = item["row"]
            kind = item["source_kind"]
            evidence_type = "UNVERIFIED_SNIPPET_NOT_CURATED"
            keyword = _clean_str(row.get("keyword"))
            snippet_raw = row.get("quote") if row.get("quote") is not None else row.get("snippet")
            doc = {
                "record_id": item["record_id"],
                "source_kind": kind,
                "source_path": item["source_path"],
                "title": _clean_str(row.get("title")) or item["record_id"],
                "authors": _as_str_list(row.get("authors"), authors=True),
                "year": _year_int(row.get("year")),
                "venue": _clean_text(row.get("venue")),
                "doi": _clean_text(row.get("doi")),
                "abstract": None,
                "topics": [keyword] if keyword else [],
                "keywords": [k for k in (keyword, _clean_str(row.get("license")), kind) if k],
                "snippet": _truncate(_clean_str(snippet_raw), 300),
                "evidence_type": evidence_type,
                "verification_status": _clean_str(row.get("interpretation_status")) or evidence_type,
                "status": _clean_str(row.get("status")) or evidence_type,
                "fulltext_available": False,
                "zotero_key": None,
                "url": _clean_text(row.get("oa_url")) or _clean_text(row.get("openalex_url")),
                "attachment_key": None,
                "_raw": row,
            }
            doc["source_tier"] = SOURCE_TIERS[kind]
            doc["source_tier_label"] = SOURCE_TIER_LABELS[SOURCE_TIERS[kind]]
            doc["evidence_level"] = "unverified_snippets"
            docs.append(doc)

        # Zotero numeric snippets -------------------------------------------
        for idx, row in enumerate(loaded["zotero_rows"], 1):
            key = _clean_str(row.get("zotero_key"))
            record_id = f"zotsnip-{key or 'na'}-{idx:04d}"
            keyword = _clean_str(row.get("keyword"))
            doc = {
                "record_id": record_id,
                "source_kind": "zotero_snippet",
                "source_path": ZOTERO_SNIPPETS_REL,
                "title": _clean_str(row.get("title")) or record_id,
                "authors": [],
                "year": _year_int(row.get("year")),
                "venue": None,
                "doi": _clean_text(row.get("doi")),
                "abstract": None,
                "topics": [keyword] if keyword else [],
                "keywords": [k for k in (keyword, _clean_str(row.get("source_type")), "zotero_snippet") if k],
                "snippet": _truncate(_clean_str(row.get("snippet")), 300),
                "evidence_type": "ZOTERO_PDF_SNIPPET_UNVERIFIED",
                "verification_status": _clean_str(row.get("interpretation_status")) or "UNVERIFIED_SNIPPET_NOT_CURATED",
                "status": "UNVERIFIED_SNIPPET_NOT_CURATED",
                "fulltext_available": False,
                "zotero_key": _clean_text(row.get("zotero_key")),
                "url": None,
                "attachment_key": _clean_text(row.get("attachment_key")),
                "_raw": row,
            }
            doc["source_tier"] = SOURCE_TIERS["zotero_snippet"]
            doc["source_tier_label"] = SOURCE_TIER_LABELS[SOURCE_TIERS["zotero_snippet"]]
            doc["evidence_level"] = "unverified_snippets"
            docs.append(doc)

        # OpenAlex metadata records -----------------------------------------
        for idx, row in enumerate(loaded["openalex_rows"], 1):
            openalex_url = _clean_str(row.get("openalex_id"))
            tail = openalex_url.rsplit("/", 1)[-1] if openalex_url else ""
            record_id = f"openalex-{tail}" if tail else f"openalex-{idx:04d}"
            query = _clean_str(row.get("query"))
            doc = {
                "record_id": record_id,
                "source_kind": "openalex_metadata",
                "source_path": OPENALEX_RECORDS_REL,
                "title": _clean_str(row.get("title")) or record_id,
                "authors": _as_str_list(row.get("authors"), authors=True),
                "year": _year_int(row.get("year")),
                "venue": _clean_text(row.get("venue")),
                "doi": _clean_text(row.get("doi")),
                "abstract": None,
                "topics": [query] if query else [],
                "keywords": [k for k in (_clean_str(row.get("type")), query, "openalex_metadata") if k],
                "snippet": None,
                "evidence_type": "OPENALEX_METADATA_ONLY",
                "verification_status": "UNVERIFIED_METADATA_ONLY_V013",
                "status": "METADATA_ONLY_NOT_CURATED",
                "fulltext_available": False,
                "zotero_key": None,
                "url": _clean_text(row.get("landing_page_url")) or _clean_text(row.get("openalex_id")),
                "attachment_key": None,
                "_raw": row,
            }
            doc["source_tier"] = SOURCE_TIERS["openalex_metadata"]
            doc["source_tier_label"] = SOURCE_TIER_LABELS[SOURCE_TIERS["openalex_metadata"]]
            doc["evidence_level"] = "abstract"
            docs.append(doc)

        # Engineering knowledge ----------------------------------------------
        for idx, row in enumerate(loaded["eng_rows"], 1):
            record_id = _clean_str(row.get("entry_id")) or f"eng-{idx:04d}"
            evidence_type = _clean_str(row.get("evidence_type")) or "UNKNOWN"
            category = _clean_str(row.get("category"))
            doc = {
                "record_id": record_id,
                "source_kind": "engineering_knowledge",
                "source_path": ENG_KNOWLEDGE_REL,
                "title": _clean_str(row.get("title")) or record_id,
                "authors": [],
                "year": None,
                "venue": "PM-DOS engineering knowledge",
                "doi": _clean_text(row.get("source_doi")),
                "abstract": None,
                "topics": [category] if category else [],
                "keywords": [
                    k
                    for k in (
                        category,
                        evidence_type,
                        _clean_str(row.get("validation_status")),
                        *_as_str_list(row.get("related_modules")),
                    )
                    if k
                ],
                "snippet": _truncate(_clean_str(row.get("statement")), 300),
                "evidence_type": evidence_type,
                "verification_status": _clean_str(row.get("validation_status")) or "UNKNOWN",
                "status": _clean_str(row.get("validation_status")) or "UNKNOWN",
                "fulltext_available": False,
                "zotero_key": None,
                "url": None,
                "attachment_key": None,
                "_raw": row,
            }
            doc["source_tier"] = SOURCE_TIERS["engineering_knowledge"]
            doc["source_tier_label"] = SOURCE_TIER_LABELS[SOURCE_TIERS["engineering_knowledge"]]
            et_upper = evidence_type.upper()
            if et_upper == "PAPER_SIMULATION":
                doc["evidence_level"] = "paper_simulation"
            elif et_upper == "PAPER_EXPERIMENT":
                doc["evidence_level"] = "paper_experiment"
            elif et_upper in ("THEORY", "ENGINEERING_ASSUMPTION", "SIMULATION", "PENDING_VALIDATION"):
                doc["evidence_level"] = "self_inferred"
            else:
                doc["evidence_level"] = "fulltext_verified"
            docs.append(doc)

        # Literature extractions ---------------------------------------------
        for idx, row in enumerate(loaded["ext_rows"], 1):
            record_id = _clean_str(row.get("record_id")) or f"extraction-{idx:04d}"
            evidence_type = _clean_str(row.get("evidence_type")) or "UNKNOWN"
            status = _clean_str(row.get("status")) or "UNKNOWN"
            research_object = _clean_str(row.get("research_object"))
            doc = {
                "record_id": record_id,
                "source_kind": "literature_extraction",
                "source_path": LIT_EXTRACTIONS_REL,
                "title": _clean_str(row.get("title")) or record_id,
                "authors": [],
                "year": None,
                "venue": _clean_text(row.get("source_locator")),
                "doi": _clean_text(row.get("doi")),
                "abstract": None,
                "topics": [_truncate(research_object, 80)] if research_object else [],
                "keywords": [k for k in (evidence_type, status, _clean_str(row.get("reproducibility"))) if k],
                "snippet": _truncate(research_object or _clean_str(row.get("applicable_range")), 300),
                "evidence_type": evidence_type,
                "verification_status": status,
                "status": status,
                "fulltext_available": status.upper() in ("FULLTEXT_READ", "REPRODUCED"),
                "zotero_key": None,
                "url": None,
                "attachment_key": None,
                "_raw": row,
            }
            doc["source_tier"] = SOURCE_TIERS["literature_extraction"]
            doc["source_tier_label"] = SOURCE_TIER_LABELS[SOURCE_TIERS["literature_extraction"]]
            et_upper = evidence_type.upper()
            if status.upper() == "ABSTRACT_ONLY":
                doc["evidence_level"] = "abstract"
            elif et_upper == "PAPER_SIMULATION":
                doc["evidence_level"] = "paper_simulation"
            elif et_upper == "PAPER_EXPERIMENT":
                doc["evidence_level"] = "paper_experiment"
            else:
                doc["evidence_level"] = "fulltext_verified"
            docs.append(doc)

        # External planar3d reference cases ----------------------------------
        for case in loaded["planar3d_cases"]:
            case_id = _clean_str(case.get("case_id")) or f"planar3d-{len(docs) + 1}"
            record_id = f"ext:planar3d:{case_id}"
            dataset_id = _clean_str(case.get("dataset_id"))
            record_type = _clean_str(case.get("record_type"))
            evidence_type = _clean_str(case.get("evidence_type")) or "UNVERIFIED_EXTERNAL_REFERENCE"
            verification = _clean_str(case.get("verification_status")) or _clean_str(case.get("status")) or "UNVERIFIED_EXTERNAL_REFERENCE"
            notes = _clean_str(case.get("notes"))
            usage = _clean_str(case.get("usage"))
            doc = {
                "record_id": record_id,
                "source_kind": "external_benchmark",
                "source_path": EXTERNAL_PLANAR3D_REL,
                "title": case_id,
                "authors": [],
                "year": None,
                "venue": _clean_text(case.get("source_repo")),
                "doi": None,
                "abstract": _truncate(" | ".join(x for x in (dataset_id, record_type, notes, usage) if x), 400),
                "topics": [t for t in (dataset_id, record_type, "planar3d_external") if t],
                "keywords": [
                    k
                    for k in (
                        case_id,
                        _clean_str(case.get("source_repo")),
                        record_type,
                        _clean_str(case.get("license")),
                        "external_reference",
                    )
                    if k
                ],
                "snippet": _truncate(notes or usage, 300),
                "evidence_type": evidence_type,
                "verification_status": verification,
                "status": _clean_str(case.get("status")) or "UNVERIFIED",
                "fulltext_available": False,
                "zotero_key": None,
                "url": _clean_text(case.get("source_url")),
                "attachment_key": None,
                "_raw": case,
            }
            doc["source_tier"] = SOURCE_TIERS["external_benchmark"]
            doc["source_tier_label"] = SOURCE_TIER_LABELS[SOURCE_TIERS["external_benchmark"]]
            doc["evidence_level"] = "external_references"
            docs.append(doc)

        # External MKF reference cases ---------------------------------------
        mkf_json = loaded.get("mkf_json") if isinstance(loaded.get("mkf_json"), dict) else {}
        for case in loaded["mkf_cases"]:
            case_id = _clean_str(case.get("case_id")) or f"mkf-{len(docs) + 1}"
            record_id = f"ext:mkf:{case_id}"
            wire_type = _clean_str(case.get("wire_type"))
            test_case = _clean_str(case.get("test_case"))
            geometry_summary = ""
            if isinstance(case.get("geometry"), dict):
                geometry_summary = _clean_str(case["geometry"].get("summary"))
            if not geometry_summary:
                geometry_summary = _clean_str(case.get("geometry_summary"))
            doc = {
                "record_id": record_id,
                "source_kind": "external_benchmark",
                "source_path": EXTERNAL_MKF_REL,
                "title": test_case or case_id,
                "authors": [],
                "year": None,
                "venue": "OpenMagnetics/MKF",
                "doi": None,
                "abstract": _truncate(geometry_summary, 400),
                "topics": [t for t in ("mkf_winding_loss_reference_v013", wire_type, "external_reference") if t],
                "keywords": [k for k in (case_id, test_case, wire_type, "mkf", "external_reference") if k],
                "snippet": _truncate(geometry_summary, 300),
                "evidence_type": "EXTERNAL_REFERENCE_2D_FEM_UNVERIFIED",
                "verification_status": "UNVERIFIED_EXTERNAL_REFERENCE",
                "status": _clean_str(mkf_json.get("status")) or "UNVERIFIED",
                "fulltext_available": False,
                "zotero_key": None,
                "url": None,
                "attachment_key": None,
                "_raw": case,
            }
            doc["source_tier"] = SOURCE_TIERS["external_benchmark"]
            doc["source_tier_label"] = SOURCE_TIER_LABELS[SOURCE_TIERS["external_benchmark"]]
            doc["evidence_level"] = "external_references"
            docs.append(doc)

        # PM020 verified benchmark artifacts (only when artifacts exist) ------
        if loaded["t18"]["available"]:
            paper = loaded["shindo_paper"]
            docs.append(
                {
                    "record_id": "benchmark:shindo2025_via_placement_4x2",
                    "source_kind": "benchmark_artifact",
                    "source_path": f"{T18_DIR_REL}/result.json",
                    "title": paper.get("title") or "Shindo et al. INTELEC 2025 via placement benchmark artifact",
                    "authors": list(paper.get("authors") or []),
                    "year": paper.get("year"),
                    "venue": paper.get("venue"),
                    "doi": paper.get("doi"),
                    "abstract": None,
                    "topics": ["via_array", "benchmark_shindo2025", "termination"],
                    "keywords": ["shindo2025", "4x2", "via_placement", "benchmark", "UNVERIFIED_REPRODUCTION"],
                    "snippet": "Offline verified facts/digitized 4x2 via placement resistance benchmark; PM-DOS reproduction UNVERIFIED.",
                    "evidence_type": "PAPER_EXPERIMENT_DIGITIZED_BENCHMARK_FACTS",
                    "verification_status": "T18_FACTS_VERIFIED_REPRODUCTION_UNVERIFIED",
                    "status": "BENCHMARK_FACTS_ONLY_REPRODUCTION_UNVERIFIED",
                    "fulltext_available": False,
                    "zotero_key": paper.get("zotero_key"),
                    "url": None,
                    "attachment_key": None,
                    "evidence_level": "fulltext_verified",
                    "source_tier": SOURCE_TIERS["benchmark_artifact"],
                    "source_tier_label": SOURCE_TIER_LABELS[SOURCE_TIERS["benchmark_artifact"]],
                    "_raw": {"benchmark": "shindo2025"},
                }
            )
        if loaded["t19"]["available"] or loaded["matrix6k"]["difference_ok"]:
            paper = loaded["prakash_paper"]
            docs.append(
                {
                    "record_id": "benchmark:prakash2026_6kw_800v50v",
                    "source_kind": "benchmark_artifact",
                    "source_path": f"{T19_DIR_REL}/result.json" if loaded["t19"]["available"] else f"{MATRIX6K_DIR_REL}/difference.csv",
                    "title": paper.get("title") or "Prakash & Li APEC 2026 6 kW 800 V/50 V benchmark artifact",
                    "authors": list(paper.get("authors") or []),
                    "year": paper.get("year"),
                    "venue": paper.get("venue"),
                    "doi": paper.get("doi"),
                    "abstract": None,
                    "topics": ["llc", "matrix_transformer", "aidc", "benchmark_prakash2026_6kw"],
                    "keywords": [
                        "prakash2026",
                        "6kw",
                        "800v",
                        "50v",
                        "benchmark",
                        "UNVERIFIED_REPRODUCTION",
                    ],
                    "snippet": "Offline verified 6 kW 800 V/50 V paper facts with dual-scope inductance/loss qualifiers; reproduction UNVERIFIED.",
                    "evidence_type": "PAPER_FACTS_AND_SIMULATION_BENCHMARK",
                    "verification_status": "T19_FACTS_VERIFIED_REPRODUCTION_UNVERIFIED"
                    if loaded["t19"]["available"]
                    else "PARTIAL_ARTIFACT_FACTS_REPRODUCTION_UNVERIFIED",
                    "status": "BENCHMARK_FACTS_ONLY_REPRODUCTION_UNVERIFIED",
                    "fulltext_available": False,
                    "zotero_key": paper.get("zotero_key"),
                    "url": None,
                    "attachment_key": paper.get("attachment_key"),
                    "evidence_level": "fulltext_verified",
                    "source_tier": SOURCE_TIERS["benchmark_artifact"],
                    "source_tier_label": SOURCE_TIER_LABELS[SOURCE_TIERS["benchmark_artifact"]],
                    "_raw": {"benchmark": "prakash2026_6kw"},
                }
            )
        return docs

    # -- author aggregation ------------------------------------------------

    def _build_authors(
        self, loaded: dict[str, Any]
    ) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        works: dict[str, dict[str, Any]] = {}

        def work_key_for(doi: Any, title: Any, fallback: str) -> str:
            norm_doi = _norm_doi(doi)
            if norm_doi:
                return f"doi:{norm_doi}"
            norm_title = _norm_text(title)
            if norm_title:
                return f"title:{norm_title}"
            return fallback

        def ensure_work(key: str, title: str | None, doi: str | None, year: int | None, venue: str | None) -> dict[str, Any]:
            work = works.get(key)
            if work is None:
                work = {
                    "work_key": key,
                    "title": title,
                    "doi": doi,
                    "year": year,
                    "venue": venue,
                    "authors": [],
                    "catalog_record_id": None,
                    "record_ids": [],
                    "curated_points": [],
                    "benchmark_refs": [],
                    "topics": {},
                    "sources": {},
                    "fulltext_available": False,
                }
                works[key] = work
            else:
                if not work.get("title") and title:
                    work["title"] = title
                if not work.get("doi") and doi:
                    work["doi"] = doi
                if work.get("year") is None and year is not None:
                    work["year"] = year
                if not work.get("venue") and venue:
                    work["venue"] = venue
            return work

        def bump(counter: dict[str, int], key: str | None) -> None:
            if key:
                counter[key] = counter.get(key, 0) + 1

        # catalog works
        for row in loaded["catalog_rows"]:
            rid = _clean_str(row.get("record_id"))
            wk = work_key_for(row.get("doi"), row.get("title"), f"catalog:{rid}")
            work = ensure_work(
                wk,
                _clean_str(row.get("title")) or None,
                _clean_text(row.get("doi")),
                _year_int(row.get("year")),
                _clean_text(row.get("venue")),
            )
            if not work["catalog_record_id"] and rid:
                work["catalog_record_id"] = rid
                work["fulltext_available"] = bool(row.get("fulltext_available"))
            if not work["authors"]:
                work["authors"] = _as_str_list(row.get("authors"), authors=True)
            if rid and rid not in work["record_ids"]:
                work["record_ids"].append(rid)
            bump(work["sources"], "catalog")
            for topic in _as_str_list(row.get("research_topics")):
                bump(work["topics"], topic)

        # curated points attached to works (authors joined from catalog only)
        for item in loaded["curated_records"]:
            row = item["row"]
            zk = _clean_str(row.get("zotero_key")).upper()
            cat = loaded["cat_by_zk"].get(zk) if zk else None
            if cat is None:
                doi = _norm_doi(row.get("doi"))
                if doi:
                    cat = loaded["cat_by_doi"].get(doi)
            if cat is None:
                cat = loaded["cat_by_title"].get(_norm_text(row.get("title")))
            if cat is not None:
                wk = work_key_for(cat.get("doi"), cat.get("title"), f"catalog:{_clean_str(cat.get('record_id'))}")
                work = ensure_work(
                    wk,
                    _clean_str(cat.get("title")) or None,
                    _clean_text(cat.get("doi")),
                    _year_int(cat.get("year")),
                    _clean_text(cat.get("venue")),
                )
                work["authors"] = work["authors"] or _as_str_list(cat.get("authors"), authors=True)
            else:
                wk = work_key_for(row.get("doi"), row.get("title"), f"curated:{item['case_id']}")
                work = ensure_work(
                    wk,
                    _clean_str(row.get("title")) or None,
                    _clean_text(row.get("doi")),
                    _year_int(row.get("year")),
                    None,
                )
            work["curated_points"].append(item["case_id"])
            bump(work["sources"], "curated_benchmark")
            bump(work["topics"], _clean_str(row.get("topic")) or None)
            if item["case_id"] not in work["record_ids"]:
                work["record_ids"].append(item["case_id"])

        # benchmark artifacts (dedupe with catalog works by DOI/title)
        if loaded["t18"]["available"]:
            paper = loaded["shindo_paper"]
            wk = work_key_for(paper.get("doi"), paper.get("title"), "benchmark:shindo2025")
            work = ensure_work(wk, paper.get("title"), paper.get("doi"), paper.get("year"), paper.get("venue"))
            if not work["authors"]:
                work["authors"] = list(paper.get("authors") or [])
            work["benchmark_refs"].append("shindo2025_via_placement_4x2")
            bump(work["sources"], "benchmark_artifact")
            for topic in ("via_array", "benchmark_shindo2025"):
                bump(work["topics"], topic)
        if loaded["t19"]["available"] or loaded["matrix6k"]["difference_ok"]:
            paper = loaded["prakash_paper"]
            wk = work_key_for(paper.get("doi"), paper.get("title"), "benchmark:prakash2026")
            work = ensure_work(wk, paper.get("title"), paper.get("doi"), paper.get("year"), paper.get("venue"))
            if not work["authors"]:
                work["authors"] = list(paper.get("authors") or [])
            work["benchmark_refs"].append("prakash2026_6kw_800v50v")
            bump(work["sources"], "benchmark_artifact")
            for topic in ("llc", "matrix_transformer", "aidc", "benchmark_prakash2026_6kw"):
                bump(work["topics"], topic)

        # author index
        authors_index: dict[str, dict[str, Any]] = {}
        for work in works.values():
            for name in work["authors"]:
                key = name.casefold()
                entry = authors_index.get(key)
                if entry is None:
                    entry = {
                        "name": name,
                        "paper_count": 0,
                        "curated_benchmark_points": 0,
                        "topics": {},
                        "sources": {},
                        "papers": [],
                    }
                    authors_index[key] = entry
                entry["paper_count"] += 1
                entry["curated_benchmark_points"] += len(work["curated_points"])
                for topic, count in work["topics"].items():
                    entry["topics"][topic] = entry["topics"].get(topic, 0) + count
                for source, count in work["sources"].items():
                    entry["sources"][source] = entry["sources"].get(source, 0) + count
                entry["papers"].append(
                    {
                        "work_key": work["work_key"],
                        "record_id": work["catalog_record_id"] or (work["record_ids"][0] if work["record_ids"] else work["work_key"]),
                        "title": work["title"],
                        "doi": work["doi"],
                        "year": work["year"],
                        "venue": work["venue"],
                        "fulltext_available": work["fulltext_available"],
                        "curated_benchmark_points": list(work["curated_points"]),
                        "benchmark_refs": list(work["benchmark_refs"]),
                        "sources": sorted(work["sources"].keys()),
                        "topics": dict(sorted(work["topics"].items(), key=lambda kv: (-kv[1], kv[0]))),
                    }
                )
        return works, authors_index

    # -- shared lookups ---------------------------------------------------

    def _curated_match(self, loaded: dict[str, Any], row: dict[str, Any]) -> dict[str, Any] | None:
        zk = _clean_str(row.get("zotero_key")).upper()
        cat = loaded["cat_by_zk"].get(zk) if zk else None
        if cat is None:
            doi = _norm_doi(row.get("doi"))
            if doi:
                cat = loaded["cat_by_doi"].get(doi)
        if cat is None:
            cat = loaded["cat_by_title"].get(_norm_text(row.get("title")))
        return cat

    def _find_catalog(self, loaded: dict[str, Any], query: str) -> tuple[dict[str, Any] | None, str | None]:
        ql = query.casefold()
        for row in loaded["catalog_rows"]:
            rid = _clean_str(row.get("record_id")).casefold()
            zk = _clean_str(row.get("zotero_key")).casefold()
            if rid and ql == rid:
                return row, "record_id"
            if zk and (ql == zk or ql == f"zot-{zk}"):
                return row, "zotero_key"
        doi = _norm_doi(query)
        if doi:
            cat = loaded["cat_by_doi"].get(doi)
            if cat is not None:
                return cat, "doi"
        return None, None

    def _curated_summary(self, item: dict[str, Any]) -> dict[str, Any]:
        row = item["row"]
        return {
            "case_id": item["case_id"],
            "record_id": item["case_id"],
            "title": _clean_str(row.get("title")),
            "topic": _clean_str(row.get("topic")),
            "quantity": _clean_str(row.get("quantity")),
            "value": row.get("value"),
            "unit": _clean_text(row.get("unit")),
            "evidence_type": _clean_str(row.get("source_kind")),
            "verification_status": _clean_str(row.get("verification_status")),
            "status": _clean_str(row.get("status")) or "CURATED_NOT_REPRODUCED",
            "year": _year_int(row.get("year")),
            "doi": _clean_text(row.get("doi")),
            "zotero_key": _clean_text(row.get("zotero_key")),
            "page": row.get("page"),
            "source_path": item["source_path"],
            "reproduction_status": "CURATED_NOT_REPRODUCED",
        }

    # ------------------------------------------------------------------
    # Public API: library_stats
    # ------------------------------------------------------------------

    def library_stats(self) -> dict[str, Any]:
        loaded = self._ensure_loaded()
        docs: list[dict[str, Any]] = loaded["docs"]
        warnings = list(loaded["warnings"])

        # catalog ---------------------------------------------------------
        catalog_rows = loaded["catalog_rows"]
        catalog_fulltext = sum(1 for row in catalog_rows if row.get("fulltext_available"))
        catalog_attachments = sum(
            len(row.get("attachments") or []) for row in catalog_rows if isinstance(row.get("attachments"), list)
        )
        catalog_topics: dict[str, int] = {}
        catalog_status: dict[str, int] = {}
        for row in catalog_rows:
            for topic in _as_str_list(row.get("research_topics")):
                catalog_topics[topic] = catalog_topics.get(topic, 0) + 1
            status = _clean_str(row.get("evidence_status")) or "UNKNOWN"
            catalog_status[status] = catalog_status.get(status, 0) + 1
        catalog_section = {
            "path": CATALOG_REL,
            "exists": loaded["catalog_meta"]["exists"],
            "records": len(catalog_rows),
            "unique_record_ids": len(
                {_clean_str(row.get("record_id")) for row in catalog_rows if _clean_str(row.get("record_id"))}
            ),
            "fulltext_available": catalog_fulltext,
            "metadata_or_abstract_only": len(catalog_rows) - catalog_fulltext,
            "with_attachments": sum(1 for row in catalog_rows if row.get("attachments")),
            "attachments_total": catalog_attachments,
            "with_doi": sum(1 for row in catalog_rows if _norm_doi(row.get("doi"))),
            "with_abstract": sum(1 for row in catalog_rows if _clean_text(row.get("abstract"))),
            "by_evidence_status": dict(sorted(catalog_status.items())),
            "by_topic": dict(sorted(catalog_topics.items(), key=lambda kv: (-kv[1], kv[0]))),
            "created_at_values": sorted(
                {_clean_str(row.get("created_at")) for row in catalog_rows if _clean_str(row.get("created_at"))}
            ),
        }

        # curated ---------------------------------------------------------
        curated_rows = [item["row"] for item in loaded["curated_records"]]
        curated_evidence: dict[str, int] = {}
        curated_topic: dict[str, int] = {}
        curated_status: dict[str, int] = {}
        curated_year: dict[str, int] = {}
        for row in curated_rows:
            et = _clean_str(row.get("source_kind")) or "UNKNOWN"
            curated_evidence[et] = curated_evidence.get(et, 0) + 1
            topic = _clean_str(row.get("topic")) or "unclassified"
            curated_topic[topic] = curated_topic.get(topic, 0) + 1
            status = _clean_str(row.get("status")) or "UNKNOWN"
            curated_status[status] = curated_status.get(status, 0) + 1
            year = _year_int(row.get("year"))
            if year is not None:
                curated_year[str(year)] = curated_year.get(str(year), 0) + 1
        curated_section = {
            "files": curated_files_copy(loaded["curated_files"]),
            "files_found": len([f for f in loaded["curated_files"] if f.get("exists")]),
            "patterns_checked": ["datasets/literature/curated_benchmark_points_v*.jsonl"],
            "records": len(curated_rows),
            "unique_case_ids": len({item["case_id"] for item in loaded["curated_records"]}),
            "unique_dois": len({_norm_doi(row.get("doi")) for row in curated_rows if _norm_doi(row.get("doi"))}),
            "unique_zotero_keys": len(
                {_clean_str(row.get("zotero_key")).upper() for row in curated_rows if row.get("zotero_key")}
            ),
            "by_evidence_type": dict(sorted(curated_evidence.items())),
            "by_topic": dict(sorted(curated_topic.items(), key=lambda kv: (-kv[1], kv[0]))),
            "by_year": dict(sorted(curated_year.items())),
            "by_status": dict(sorted(curated_status.items())),
            "reproduction_status_note": "All curated points are page-verified but CURATED_NOT_REPRODUCED; not design rules.",
        }

        # OA snippets -----------------------------------------------------
        oa_records = loaded["oa_records"]
        oa_by_file: dict[str, int] = {}
        oa_status: dict[str, int] = {}
        oa_titles: set[str] = set()
        oa_dois: set[str] = set()
        for item in oa_records:
            row = item["row"]
            oa_by_file[item["source_path"]] = oa_by_file.get(item["source_path"], 0) + 1
            st = _clean_str(row.get("interpretation_status")) or _clean_str(row.get("status")) or "UNKNOWN"
            oa_status[st] = oa_status.get(st, 0) + 1
            title = _norm_text(row.get("title"))
            if title:
                oa_titles.add(title)
            doi = _norm_doi(row.get("doi"))
            if doi:
                oa_dois.add(doi)
        oa_section = {
            "files": [dict(f) for f in loaded["oa_files"]],
            "files_found": len([f for f in loaded["oa_files"] if f.get("exists")]),
            "patterns_checked": [
                "datasets/literature/oa_benchmark_extracts_v*.jsonl",
                "datasets/literature/oa_case_extracts_v013.jsonl",
            ],
            "records": len(oa_records),
            "unique_record_ids": len({item["record_id"] for item in oa_records}),
            "unique_papers_by_title": len(oa_titles),
            "unique_dois": len(oa_dois),
            "by_file": dict(sorted(oa_by_file.items())),
            "by_interpretation_status": dict(sorted(oa_status.items())),
            "note": "Open-access snippets are UNVERIFIED raw snippets, not curated data.",
        }

        # external --------------------------------------------------------
        planar3d_cases = loaded["planar3d_cases"]
        mkf_cases = loaded["mkf_cases"]
        ext_evidence: dict[str, int] = {}
        ext_status: dict[str, int] = {}
        ext_sources: set[str] = set()
        ext_datasets: set[str] = set()
        for case in planar3d_cases:
            et = _clean_str(case.get("evidence_type")) or "UNKNOWN"
            ext_evidence[et] = ext_evidence.get(et, 0) + 1
            st = _clean_str(case.get("status")) or _clean_str(case.get("verification_status")) or "UNKNOWN"
            ext_status[st] = ext_status.get(st, 0) + 1
            repo = _clean_str(case.get("source_repo"))
            if repo:
                ext_sources.add(repo)
            ds = _clean_str(case.get("dataset_id"))
            if ds:
                ext_datasets.add(ds)
        for case in mkf_cases:
            ext_evidence["EXTERNAL_REFERENCE_2D_FEM_UNVERIFIED"] = (
                ext_evidence.get("EXTERNAL_REFERENCE_2D_FEM_UNVERIFIED", 0) + 1
            )
            st = _clean_str((loaded.get("mkf_json") or {}).get("status")) or "UNKNOWN"
            ext_status[st] = ext_status.get(st, 0) + 1
            ext_sources.add("OpenMagnetics/MKF")
            ext_datasets.add("mkf_winding_loss_reference_v013")
        ext_files = [loaded["planar3d_meta"], loaded["mkf_meta"]]
        external_section = {
            "files": [dict(f) for f in ext_files],
            "files_found": len([f for f in ext_files if f.get("exists")]),
            "records": len(planar3d_cases) + len(mkf_cases),
            "planar3d_cases": len(planar3d_cases),
            "mkf_cases": len(mkf_cases),
            "unique_case_ids": len(
                {
                    *("planar3d:" + _clean_str(c.get("case_id")) for c in planar3d_cases),
                    *("mkf:" + _clean_str(c.get("case_id")) for c in mkf_cases),
                }
            ),
            "sources": sorted(ext_sources),
            "source_count": len(ext_sources),
            "datasets": sorted(ext_datasets),
            "by_evidence_type": dict(sorted(ext_evidence.items())),
            "by_status": dict(sorted(ext_status.items())),
            "note": "External reference benchmarks are UNVERIFIED_EXTERNAL_REFERENCE and not for training/design use.",
        }

        # knowledge JSONL -------------------------------------------------
        eng_rows = loaded["eng_rows"]
        ext_rows = loaded["ext_rows"]
        eng_by_type: dict[str, int] = {}
        eng_by_category: dict[str, int] = {}
        for row in eng_rows:
            et = _clean_str(row.get("evidence_type")) or "UNKNOWN"
            eng_by_type[et] = eng_by_type.get(et, 0) + 1
            cat = _clean_str(row.get("category")) or "unclassified"
            eng_by_category[cat] = eng_by_category.get(cat, 0) + 1
        ext_by_type: dict[str, int] = {}
        ext_by_status: dict[str, int] = {}
        ext_by_repro: dict[str, int] = {}
        for row in ext_rows:
            et = _clean_str(row.get("evidence_type")) or "UNKNOWN"
            ext_by_type[et] = ext_by_type.get(et, 0) + 1
            st = _clean_str(row.get("status")) or "UNKNOWN"
            ext_by_status[st] = ext_by_status.get(st, 0) + 1
            repro = _clean_str(row.get("reproducibility")) or "UNKNOWN"
            ext_by_repro[repro] = ext_by_repro.get(repro, 0) + 1
        knowledge_section = {
            "files": [dict(loaded["eng_meta"]), dict(loaded["ext_meta"])],
            "files_found": len([f for f in (loaded["eng_meta"], loaded["ext_meta"]) if f.get("exists")]),
            "records": len(eng_rows) + len(ext_rows),
            "engineering_knowledge": {
                "path": ENG_KNOWLEDGE_REL,
                "records": len(eng_rows),
                "by_evidence_type": dict(sorted(eng_by_type.items())),
                "by_category": dict(sorted(eng_by_category.items())),
            },
            "literature_extractions": {
                "path": LIT_EXTRACTIONS_REL,
                "records": len(ext_rows),
                "by_evidence_type": dict(sorted(ext_by_type.items())),
                "by_status": dict(sorted(ext_by_status.items())),
                "by_reproducibility": dict(sorted(ext_by_repro.items())),
            },
        }

        # other literature ------------------------------------------------
        zotero_rows = loaded["zotero_rows"]
        zotero_by_keyword: dict[str, int] = {}
        for row in zotero_rows:
            kw = _clean_str(row.get("keyword")) or "unclassified"
            zotero_by_keyword[kw] = zotero_by_keyword.get(kw, 0) + 1
        openalex_rows = loaded["openalex_rows"]
        openalex_by_type: dict[str, int] = {}
        openalex_years: dict[str, int] = {}
        for row in openalex_rows:
            typ = _clean_str(row.get("type")) or "UNKNOWN"
            openalex_by_type[typ] = openalex_by_type.get(typ, 0) + 1
            year = _year_int(row.get("year"))
            if year is not None:
                openalex_years[str(year)] = openalex_years.get(str(year), 0) + 1
        other_section = {
            "zotero_numeric_snippets": {
                "path": ZOTERO_SNIPPETS_REL,
                "exists": loaded["zotero_meta"]["exists"],
                "records": len(zotero_rows),
                "unique_zotero_keys": len(
                    {_clean_str(row.get("zotero_key")) for row in zotero_rows if row.get("zotero_key")}
                ),
                "unique_titles": len({_norm_text(row.get("title")) for row in zotero_rows if row.get("title")}),
                "by_keyword": dict(sorted(zotero_by_keyword.items(), key=lambda kv: (-kv[1], kv[0]))),
            },
            "openalex_planar_records": {
                "path": OPENALEX_RECORDS_REL,
                "exists": loaded["openalex_meta"]["exists"],
                "records": len(openalex_rows),
                "unique_dois": len({_norm_doi(row.get("doi")) for row in openalex_rows if _norm_doi(row.get("doi"))}),
                "by_type": dict(sorted(openalex_by_type.items())),
                "by_year": dict(sorted(openalex_years.items())),
            },
        }

        # benchmark artifacts ---------------------------------------------
        def artifact_flags(bundle: dict[str, Any], extra_names: tuple[str, ...] = ()) -> dict[str, Any]:
            files = list(bundle.get("files") or [])
            by_name = {f["path"].rsplit("/", 1)[-1]: f.get("exists") for f in files}
            return {
                "dir": bundle.get("dir"),
                "report_exists": by_name.get("report.md", False),
                "result_exists": by_name.get("result.json", False),
                "csv_exists": by_name.get("shindo2025_via_resistance_4x2.csv", False)
                if "shindo2025_via_resistance_4x2.csv" in by_name
                else by_name.get("paper_facts.csv", False),
                "files": [dict(f) for f in files],
            }

        t18_stats = artifact_flags(loaded["t18"])
        t18_stats["available"] = bool(loaded["t18"]["available"])
        t18_stats["rows_loaded"] = len(loaded["t18"]["rows_raw"])
        t19_stats = artifact_flags(loaded["t19"])
        t19_stats["available"] = bool(loaded["t19"]["available"])
        t19_stats["facts_loaded"] = len(
            (loaded["t19"].get("result") or {}).get("paper_facts") or loaded["t19"].get("csv_rows") or []
        )
        matrix6k_stats = {
            "dir": MATRIX6K_DIR_REL,
            "files": [dict(f) for f in loaded["matrix6k"]["files"]],
            "difference_csv_exists": bool(loaded["matrix6k"]["difference_ok"]),
            "difference_rows": len(loaded["matrix6k"]["difference_rows"]),
            "recalculation_json_exists": bool(loaded["matrix6k"]["recalculation_ok"]),
        }

        # sources summary -------------------------------------------------
        files_found = [f["path"] for f in loaded["data_files"] if f.get("exists")]
        files_missing = [f["path"] for f in loaded["data_files"] if not f.get("exists")]
        if files_missing:
            warnings.append(f"missing_data_files:{len(files_missing)}")
        missing_artifacts = [
            name
            for name, ok in (
                ("t18", bool(loaded["t18"]["available"])),
                ("t19", bool(loaded["t19"]["available"])),
                ("matrix6k", bool(loaded["matrix6k"]["difference_ok"] or loaded["matrix6k"]["recalculation_ok"])),
            )
            if not ok
        ]
        if missing_artifacts:
            warnings.append("missing_benchmark_artifacts:" + ",".join(missing_artifacts))
        by_source_kind: dict[str, int] = {}
        for doc in docs:
            kind = doc["source_kind"]
            by_source_kind[kind] = by_source_kind.get(kind, 0) + 1
        unique_dois: set[str] = set()
        for doc in docs:
            doi = _norm_doi(doc.get("doi"))
            if doi:
                unique_dois.add(doi)
        sources_section = {
            "files_checked": len(loaded["data_files"]),
            "files_found": len(files_found),
            "files_missing": files_missing,
            "data_files": [dict(f) for f in loaded["data_files"]],
            "records_by_source_kind": dict(sorted(by_source_kind.items())),
            "source_kind_count": len(by_source_kind),
            "unique_dois_union": len(unique_dois),
            "unique_works_estimate": len(loaded["works"]),
            "source_layers": [
                "Zotero catalog export (read-only JSONL)",
                "curated benchmark points v014-v018",
                "OA benchmark/case snippets v013-v018",
                "Zotero numeric snippets v013",
                "OpenAlex planar metadata v013",
                "engineering knowledge JSONL",
                "literature extractions JSONL",
                "external planar3d/MKF reference benchmarks",
                "PM020 T18/T19/matrix6k read-only artifacts",
            ],
            "artifact_dirs": {
                "t18": bool(loaded["t18"]["available"]),
                "t19": bool(loaded["t19"]["available"]),
                "matrix6k": bool(loaded["matrix6k"]["difference_ok"] or loaded["matrix6k"]["recalculation_ok"]),
            },
        }

        # evidence hierarchy ----------------------------------------------
        level_counts: dict[str, int] = {key: 0 for key in EVIDENCE_LEVEL_DEFINITIONS}
        level_components: dict[str, dict[str, int]] = {key: {} for key in EVIDENCE_LEVEL_DEFINITIONS}
        for doc in docs:
            level = doc.get("evidence_level") or "abstract"
            if level not in level_counts:
                level = "abstract"
            level_counts[level] += 1
            component = self._evidence_component(doc)
            bucket = level_components[level]
            bucket[component] = bucket.get(component, 0) + 1
        evidence_hierarchy = {
            key: {
                "count": level_counts[key],
                "label_zh": EVIDENCE_LEVEL_LABELS_ZH[key],
                "definition": EVIDENCE_LEVEL_DEFINITIONS[key],
                "components": dict(sorted(level_components[key].items())),
            }
            for key in EVIDENCE_LEVEL_DEFINITIONS
        }

        total_records = len(docs)
        hierarchy_sum = sum(level_counts.values())

        # authors / coverage ------------------------------------------------
        coverage = {name: self._author_coverage(loaded, name) for name in PRIORITY_AUTHORS}

        # known gaps --------------------------------------------------------
        known_gaps = self._known_gaps(loaded)

        result = {
            "ok": True,
            "schema_version": SCHEMA_VERSION,
            "hardware_status": HARDWARE_STATUS,
            "network_used": False,
            "read_only": True,
            "local_only": True,
            "catalog": catalog_section,
            "curated_benchmarks": curated_section,
            "oa_snippets": oa_section,
            "external": external_section,
            "knowledge": knowledge_section,
            "other_literature": other_section,
            "benchmark_artifacts": {
                "t18_shindo2025": t18_stats,
                "t19_prakash2026_6kw": t19_stats,
                "matrix6k_fallback": matrix6k_stats,
            },
            "sources": sources_section,
            "total_local_records": total_records,
            "evidence_hierarchy": evidence_hierarchy,
            "evidence_hierarchy_total": hierarchy_sum,
            "priority_author_coverage": coverage,
            "known_gaps": known_gaps,
            "warnings": warnings,
        }
        return _json_safe(result)

    def _evidence_component(self, doc: dict[str, Any]) -> str:
        kind = doc["source_kind"]
        if kind == "catalog":
            return "catalog_fulltext" if doc.get("fulltext_available") else "catalog_no_fulltext"
        if kind == "curated_benchmark":
            return f"curated:{doc.get('evidence_type')}"
        if kind == "literature_extraction":
            if str(doc.get("status") or "").upper() == "ABSTRACT_ONLY":
                return "literature_extraction:ABSTRACT_ONLY"
            return f"literature_extraction:{doc.get('evidence_type')}"
        if kind == "engineering_knowledge":
            return f"engineering_knowledge:{doc.get('evidence_type')}"
        if kind == "benchmark_artifact":
            raw = doc.get("_raw") if isinstance(doc.get("_raw"), dict) else {}
            return f"benchmark_artifact:{raw.get('benchmark', 'unknown')}"
        return kind

    def _author_coverage(self, loaded: dict[str, Any], name: str) -> dict[str, Any]:
        entry = loaded["authors_index"].get(" ".join(name.split()).casefold())
        count = int(entry["paper_count"]) if entry else 0
        curated = int(entry["curated_benchmark_points"]) if entry else 0
        if count > 0:
            note = (
                "Aggregated from local catalog/curated/benchmark records only; "
                "not a complete publication list."
            )
        else:
            note = (
                f"count=0: no local catalog/curated/benchmark records for '{name}'; "
                "local-only coverage, no network lookup performed; this is not evidence of absence."
            )
        return {
            "paper_count": count,
            "curated_benchmark_points": curated,
            "local_records": count > 0,
            "coverage_note": note,
        }

    def _known_gaps(self, loaded: dict[str, Any]) -> list[dict[str, Any]]:
        gaps: list[dict[str, Any]] = []

        # Shindo catalog staleness (only assert when T18 artifact or catalog agrees)
        shindo_cat = loaded["cat_by_zk"].get(SHINDO_ZOTERO_KEY)
        t18_result = loaded["t18"].get("result") or {}
        availability = t18_result.get("availability") if isinstance(t18_result, dict) else None
        catalog_stale_finding = None
        if isinstance(availability, dict):
            staleness = availability.get("catalog_staleness")
            if isinstance(staleness, dict):
                catalog_stale_finding = _clean_text(staleness.get("finding"))
        if catalog_stale_finding:
            gaps.append(
                {
                    "gap_id": "CATALOG_STALE_SHINDO2025",
                    "status": "OPEN_READ_ONLY_CATALOG_NOT_MODIFIED",
                    "topic": "Zotero catalog entry for Shindo et al. INTELEC 2025 is stale",
                    "detail": catalog_stale_finding,
                    "sources": [CATALOG_REL, f"{T18_DIR_REL}/result.json", f"{T18_DIR_REL}/report.md"],
                    "catalog_record_id": _clean_text((shindo_cat or {}).get("record_id")),
                }
            )
        elif shindo_cat is not None and not shindo_cat.get("fulltext_available"):
            gaps.append(
                {
                    "gap_id": "CATALOG_STALE_SHINDO2025",
                    "status": "UNVERIFIED_NO_T18_ARTIFACT",
                    "topic": "Shindo catalog entry lists no fulltext attachment",
                    "detail": (
                        "Catalog record zot-ZEWY43E9 has fulltext_available=false and attachments=[]; "
                        "T18 availability artifact is absent, so the attachment ownership claim cannot be re-checked here."
                    ),
                    "sources": [CATALOG_REL],
                    "catalog_record_id": _clean_text(shindo_cat.get("record_id")),
                }
            )

        gaps.append(
            {
                "gap_id": "SHINDO_D1_0_ADDITIONAL_DERIVED_ESTIMATE",
                "status": "DERIVED_ESTIMATE_FLAGGED",
                "topic": "Shindo 4x2 benchmark d=1.0 mm additional resistance",
                "detail": (
                    "For d=1.0 mm (Prototypes 5-8) the paper reports no Figure-15-style additional "
                    "resistance; derived values are total minus ideal reference 502 mOhm and assume "
                    "the same reference holds at d=1.0 mm (not stated by the authors)."
                    if loaded["t18"]["available"]
                    else "T18 artifact missing; d=1.0 mm derived-additional status is pending verification."
                ),
                "sources": [f"{T18_DIR_REL}/shindo2025_via_resistance_4x2.csv"]
                if loaded["t18"]["available"]
                else [f"{T18_DIR_REL}"],
            }
        )

        t19_result = loaded["t19"].get("result") or {}
        reproduction = (
            _clean_text(t19_result.get("benchmark_reproduction_status")) if isinstance(t19_result, dict) else None
        )
        gaps.append(
            {
                "gap_id": "PRAKASH_6KW_REPRODUCTION_UNVERIFIED",
                "status": reproduction or "UNVERIFIED",
                "topic": "Prakash & Li APEC 2026 6 kW 800 V/50 V benchmark reproduction",
                "detail": (
                    "Paper facts (Table II, Fig. 12, 12.2 W secondary winding simulation, ~18 W SR "
                    "termination simulation, measured efficiency) are verified as paper facts, but "
                    "independent PM-DOS reproduction of 12.2 W / ~18 W / layer currents remains UNVERIFIED."
                    if loaded["t19"]["available"]
                    else "T19 artifact missing; reproduction status remains UNVERIFIED (no reproduction available)."
                ),
                "sources": [f"{T19_DIR_REL}/result.json", f"{T19_DIR_REL}/paper_facts.csv"]
                if loaded["t19"]["available"]
                else [T19_DIR_REL],
            }
        )

        gaps.append(
            {
                "gap_id": "PRAKASH_LR_SOURCE_CONFLICT_70_VS_85NH",
                "status": "UNRESOLVED_IN_PAPER_BOTH_RETAINED",
                "topic": "Lr per transformer: Table II 70 nH vs body text 85 nH",
                "detail": (
                    "Both values are retained with source labels; Ln = Lm/Lr approximately 186 stated "
                    "in the paper is arithmetically consistent with 70 nH (13 uH / 70 nH = 185.71) and "
                    "not with 85 nH (152.94). The conflict is not resolved here."
                ),
                "sources": [f"{T19_DIR_REL}/result.json"] if loaded["t19"]["available"] else [T19_DIR_REL],
            }
        )
        gaps.append(
            {
                "gap_id": "PRAKASH_LM_DUAL_SCOPE",
                "status": "DUAL_SCOPE_DO_NOT_MIX",
                "topic": "Lm 25 uH design choice vs 13 uH measured per transformer",
                "detail": (
                    "25 uH (p.5 Section IV) is a design-stage loss trade-off choice; 13 uH (p.7 Section VI) "
                    "is reported measured per transformer. They are different scopes and must not be "
                    "mixed, averaged, or treated as an error target."
                ),
                "sources": [f"{T19_DIR_REL}/result.json"] if loaded["t19"]["available"] else [T19_DIR_REL],
            }
        )

        curated_rows = [item["row"] for item in loaded["curated_records"]]
        curated_not_reproduced = sum(
            1 for row in curated_rows if (_clean_str(row.get("status")) or "").upper() == "CURATED_NOT_REPRODUCED"
        )
        if curated_rows:
            gaps.append(
                {
                    "gap_id": "CURATED_POINTS_NOT_REPRODUCED",
                    "status": "CURATED_NOT_REPRODUCED",
                    "topic": "Curated benchmark points are page-verified, not reproduced by PM-DOS",
                    "detail": (
                        f"{curated_not_reproduced}/{len(curated_rows)} curated benchmark points carry "
                        "status CURATED_NOT_REPRODUCED; they are not universal design rules or model validation."
                    ),
                    "sources": [f["path"] for f in loaded["curated_files"] if f.get("exists")],
                }
            )

        gaps.append(
            {
                "gap_id": "NO_LIVE_NETWORK_RETRIEVAL",
                "status": "NOT_IMPLEMENTED_REQUIRES_AUTHORIZATION",
                "topic": "Live external literature retrieval and fulltext download are not implemented",
                "detail": (
                    "This hub reads only pre-exported local files. Live OpenAlex/Crossref queries, "
                    "CNKI/IEEE Xplore fulltext download, and Zotero database writes are intentionally "
                    "not implemented and would require explicit authorization."
                ),
                "sources": [],
            }
        )
        gaps.append(
            {
                "gap_id": "NO_LIVE_ZOTERO_DATABASE_ACCESS",
                "status": "READ_ONLY_PREEXPORTED_DATA_ONLY",
                "topic": "No live Zotero database or attachment access",
                "detail": (
                    "The hub does not open the Zotero database; it reads catalog.jsonl and prior "
                    "read-only T18/T19 artifacts only. Attachment paths are returned as host-free placeholders."
                ),
                "sources": [CATALOG_REL],
            }
        )
        gaps.append(
            {
                "gap_id": "LOCAL_AUTHOR_COVERAGE_LIMITS",
                "status": "LOCAL_ONLY",
                "topic": "Author coverage limited to the local catalog/curated/benchmark records",
                "detail": (
                    "Authors absent from the local records (for example Fred C. Lee) return count=0 "
                    "with a coverage note; no publications are fabricated and no online author query is made."
                ),
                "sources": [CATALOG_REL],
            }
        )
        return gaps

    # ------------------------------------------------------------------
    # Public API: search_literature
    # ------------------------------------------------------------------

    def search_literature(self, query: str, filters: dict[str, Any] | None = None) -> dict[str, Any]:
        loaded = self._ensure_loaded()
        warnings: list[str] = []

        if isinstance(query, str):
            query_text = query.strip()
        else:
            query_text = ""
            warnings.append("invalid_query_type:expected_string")

        norm_filters, filter_warnings, active, fatal = _normalize_filters(filters)
        warnings.extend(filter_warnings)
        base_response: dict[str, Any] = {
            "ok": True,
            "query": query_text,
            "filters": norm_filters,
            "results": [],
            "count": 0,
            "total_matches": 0,
            "truncated": False,
            "network_used": False,
            "local_only": True,
            "hardware_status": HARDWARE_STATUS,
            "sort": "relevance_then_source_tier",
            "source_tiers": {str(k): v for k, v in SOURCE_TIER_LABELS.items()},
        }
        if fatal:
            base_response["warnings"] = warnings + [fatal]
            return _json_safe(base_response)
        if not query_text and not active:
            base_response["warnings"] = warnings + ["empty_query"]
            return _json_safe(base_response)

        # query parsing
        doi_query = _norm_doi(query_text) if query_text else ""
        search_text = doi_query if doi_query else query_text.casefold()
        tokens = [tok for tok in re.split(r"\s+", search_text.strip()) if tok]
        full_query = search_text.strip()

        matched: list[tuple[float, dict[str, Any], list[str], str]] = []
        for doc in loaded["docs"]:
            if not _doc_matches_filters(doc, norm_filters):
                continue
            if not query_text:
                score, fields, mode = 0.0, [], "filter_only"
            else:
                score, fields, mode = _score_doc(doc, full_query, tokens, doi_query)
                if score <= 0:
                    continue
            matched.append((score, doc, fields, mode))

        matched.sort(
            key=lambda item: (
                -item[0],
                item[1]["source_tier"],
                item[1]["source_kind"],
                item[1]["record_id"],
            )
        )
        limit = int(norm_filters.get("limit") or DEFAULT_SEARCH_LIMIT)
        total_matches = len(matched)
        selected = matched[:limit]
        results = [
            _search_result_item(doc, score, fields, mode)
            for score, doc, fields, mode in selected
        ]
        if total_matches == 0:
            warnings.append("no_matches_for_query_and_filters")
        base_response.update(
            {
                "results": results,
                "count": len(results),
                "total_matches": total_matches,
                "truncated": total_matches > len(results),
                "warnings": warnings,
            }
        )
        return _json_safe(base_response)

    # ------------------------------------------------------------------
    # Public API: authors
    # ------------------------------------------------------------------

    def list_authors(self, top: int = 20) -> dict[str, Any]:
        loaded = self._ensure_loaded()
        warnings: list[str] = []
        if isinstance(top, bool) or not isinstance(top, int):
            warnings.append("invalid_top:default_20")
            applied_top = 20
        elif top <= 0:
            warnings.append("invalid_top:clamped_to_1")
            applied_top = 1
        elif top > MAX_SEARCH_LIMIT:
            warnings.append(f"top_clamped_to_{MAX_SEARCH_LIMIT}")
            applied_top = MAX_SEARCH_LIMIT
        else:
            applied_top = top

        entries = sorted(
            loaded["authors_index"].values(),
            key=lambda e: (-e["paper_count"], -e["curated_benchmark_points"], e["name"].casefold()),
        )
        authors = []
        for entry in entries[:applied_top]:
            authors.append(
                {
                    "name": entry["name"],
                    "paper_count": entry["paper_count"],
                    "curated_benchmark_points": entry["curated_benchmark_points"],
                    "topics": dict(sorted(entry["topics"].items(), key=lambda kv: (-kv[1], kv[0]))),
                    "sources": dict(sorted(entry["sources"].items())),
                    "record_ids": [p["record_id"] for p in entry["papers"]],
                }
            )
        coverage = {name: self._author_coverage(loaded, name) for name in PRIORITY_AUTHORS}
        return _json_safe(
            {
                "ok": True,
                "top": applied_top,
                "author_count": len(entries),
                "authors": authors,
                "priority_author_coverage": coverage,
                "coverage_note": (
                    "Paper counts aggregate unique works from local catalog / curated-enriched / "
                    "benchmark artifact records only (deduplicated by DOI or title). Local-only "
                    "coverage; count=0 means no local record, not absence of publications."
                ),
                "network_used": False,
                "local_only": True,
                "hardware_status": HARDWARE_STATUS,
                "warnings": warnings,
            }
        )

    def author_profile(self, name: str) -> dict[str, Any]:
        loaded = self._ensure_loaded()
        warnings: list[str] = []
        if not isinstance(name, str) or not name.strip():
            warnings.append("invalid_author_name")
            return _json_safe(
                {
                    "ok": True,
                    "found": False,
                    "query": name if isinstance(name, str) else None,
                    "match_type": "none",
                    "matched_names": [],
                    "count": 0,
                    "paper_count": 0,
                    "curated_benchmark_points": 0,
                    "papers": [],
                    "curated_points": [],
                    "topics": {},
                    "sources": {},
                    "coverage_note": "Author name must be a non-empty string; no local lookup performed.",
                    "network_used": False,
                    "local_only": True,
                    "hardware_status": HARDWARE_STATUS,
                    "warnings": warnings,
                }
            )
        query = " ".join(name.split())
        key = query.casefold()
        index = loaded["authors_index"]
        matched_keys: list[str] = []
        match_type = "exact"
        if key in index:
            matched_keys = [key]
        else:
            tokens = [tok for tok in key.split() if tok]
            candidates = [
                akey
                for akey in index
                if tokens and all(tok in akey for tok in tokens)
            ]
            if candidates:
                matched_keys = sorted(candidates)
                match_type = "partial"
            else:
                match_type = "none"

        if not matched_keys:
            note = (
                f"count=0: no local catalog/curated/benchmark records for '{query}'. "
                "Local-only coverage; no network lookup performed; this is not evidence of absence."
            )
            return _json_safe(
                {
                    "ok": True,
                    "found": False,
                    "query": query,
                    "match_type": "none",
                    "matched_names": [],
                    "count": 0,
                    "paper_count": 0,
                    "curated_benchmark_points": 0,
                    "papers": [],
                    "curated_points": [],
                    "topics": {},
                    "sources": {},
                    "coverage_note": note,
                    "network_used": False,
                    "local_only": True,
                    "hardware_status": HARDWARE_STATUS,
                    "warnings": warnings + ["author_not_in_local_records"],
                }
            )

        papers_by_key: dict[str, dict[str, Any]] = {}
        topics: dict[str, int] = {}
        sources: dict[str, int] = {}
        display_names: list[str] = []
        curated_ids: list[str] = []
        for akey in matched_keys:
            entry = index[akey]
            display_names.append(entry["name"])
            for topic, count in entry["topics"].items():
                topics[topic] = topics.get(topic, 0) + count
            for source, count in entry["sources"].items():
                sources[source] = sources.get(source, 0) + count
            for paper in entry["papers"]:
                wk = paper["work_key"]
                if wk not in papers_by_key:
                    papers_by_key[wk] = {
                        "record_id": paper["record_id"],
                        "title": paper["title"],
                        "doi": paper["doi"],
                        "year": paper["year"],
                        "venue": paper["venue"],
                        "fulltext_available": paper["fulltext_available"],
                        "curated_benchmark_points": list(paper["curated_benchmark_points"]),
                        "benchmark_refs": list(paper["benchmark_refs"]),
                        "sources": list(paper["sources"]),
                        "topics": dict(sorted(paper["topics"].items(), key=lambda kv: (-kv[1], kv[0]))),
                    }
                for cid in paper["curated_benchmark_points"]:
                    if cid not in curated_ids:
                        curated_ids.append(cid)

        curated_points = []
        for item in loaded["curated_records"]:
            if item["case_id"] in curated_ids:
                curated_points.append(self._curated_summary(item))

        papers = sorted(
            papers_by_key.values(),
            key=lambda p: (-(p["year"] or 0), p["title"] or "", p["record_id"] or ""),
        )
        paper_count = len(papers)
        matched_names = _dedupe_strings(display_names)
        if match_type == "exact":
            note = (
                f"{paper_count} local paper(s) and {len(curated_points)} curated benchmark point(s) "
                "for this author, aggregated from local catalog/curated/benchmark records only; "
                "not a complete publication list."
            )
        else:
            note = (
                f"Partial name match across {len(matched_names)} local author name(s); "
                f"{paper_count} unique local paper(s). Local-only coverage; not a complete publication list."
            )
        return _json_safe(
            {
                "ok": True,
                "found": paper_count > 0,
                "query": query,
                "match_type": match_type,
                "matched_names": matched_names,
                "count": paper_count,
                "paper_count": paper_count,
                "curated_benchmark_points": len(curated_points),
                "papers": papers,
                "curated_points": curated_points,
                "topics": dict(sorted(topics.items(), key=lambda kv: (-kv[1], kv[0]))),
                "sources": dict(sorted(sources.items())),
                "coverage_note": note,
                "network_used": False,
                "local_only": True,
                "hardware_status": HARDWARE_STATUS,
                "warnings": warnings,
            }
        )

    # ------------------------------------------------------------------
    # Public API: get_paper
    # ------------------------------------------------------------------

    def get_paper(self, record_id_or_doi: str) -> dict[str, Any]:
        loaded = self._ensure_loaded()
        raw_query = record_id_or_doi if isinstance(record_id_or_doi, str) else ""
        query = raw_query.strip()
        base = {
            "ok": True,
            "query": raw_query,
            "network_used": False,
            "local_only": True,
            "hardware_status": HARDWARE_STATUS,
        }
        if not query:
            return _json_safe(
                {
                    **base,
                    "found": False,
                    "status": "NOT_FOUND",
                    "warnings": ["invalid_identifier"],
                }
            )

        cat, match_by = self._find_catalog(loaded, query)
        if cat is not None:
            return _json_safe(self._catalog_paper_payload(loaded, cat, query, match_by or "record_id"))

        # curated benchmark point (case id or DOI)
        ql = query.casefold()
        for item in loaded["curated_records"]:
            row = item["row"]
            if ql == item["case_id"].casefold():
                return _json_safe(self._curated_payload(loaded, item, query, "curated_case_id"))
        doi = _norm_doi(query)
        if doi:
            for item in loaded["curated_records"]:
                if _norm_doi(item["row"].get("doi")) == doi:
                    return _json_safe(self._curated_payload(loaded, item, query, "doi"))

        # literature extraction (record id or DOI)
        for idx, row in enumerate(loaded["ext_rows"], 1):
            rid = _clean_str(row.get("record_id")) or f"extraction-{idx:04d}"
            if ql == rid.casefold() or (doi and _norm_doi(row.get("doi")) == doi):
                return _json_safe(self._extraction_payload(loaded, row, rid, query, "record_id" if ql == rid.casefold() else "doi"))

        # engineering knowledge (entry id or source DOI)
        for idx, row in enumerate(loaded["eng_rows"], 1):
            rid = _clean_str(row.get("entry_id")) or f"eng-{idx:04d}"
            if ql == rid.casefold() or (doi and _norm_doi(row.get("source_doi")) == doi):
                return _json_safe(
                    self._knowledge_payload(row, rid, query, "entry_id" if ql == rid.casefold() else "doi")
                )

        # OA snippets (record id or DOI)
        for item in loaded["oa_records"]:
            row = item["row"]
            if ql == item["record_id"].casefold() or (doi and _norm_doi(row.get("doi")) == doi):
                return _json_safe(
                    self._snippet_payload(
                        row,
                        record_id=item["record_id"],
                        source_kind=item["source_kind"],
                        source_path=item["source_path"],
                        query=query,
                        match_by="record_id" if ql == item["record_id"].casefold() else "doi",
                        snippet=_clean_str(row.get("quote") if row.get("quote") is not None else row.get("snippet")),
                    )
                )

        # OpenAlex metadata (record id, OpenAlex id or DOI)
        for idx, row in enumerate(loaded["openalex_rows"], 1):
            openalex_url = _clean_str(row.get("openalex_id"))
            tail = openalex_url.rsplit("/", 1)[-1] if openalex_url else ""
            rid = f"openalex-{tail}" if tail else f"openalex-{idx:04d}"
            if (
                ql == rid.casefold()
                or (tail and ql == tail.casefold())
                or (openalex_url and ql == openalex_url.casefold())
                or (doi and _norm_doi(row.get("doi")) == doi)
            ):
                matched_by = "doi" if doi and _norm_doi(row.get("doi")) == doi else "openalex_id"
                return _json_safe(self._openalex_payload(row, rid, query, matched_by))

        # external benchmarks (case id / full record id)
        for case in loaded["planar3d_cases"]:
            case_id = _clean_str(case.get("case_id"))
            rid = f"ext:planar3d:{case_id}"
            if case_id and ql in (case_id.casefold(), rid.casefold()):
                return _json_safe(self._external_payload(case, rid, "planar3d", query))
        for case in loaded["mkf_cases"]:
            case_id = _clean_str(case.get("case_id"))
            rid = f"ext:mkf:{case_id}"
            if case_id and ql in (case_id.casefold(), rid.casefold()):
                return _json_safe(self._external_payload(case, rid, "mkf", query))

        # benchmark-only paper DOI fallback (only when the relevant local artifact exists)
        shindo_fallback = doi == _norm_doi(SHINDO_DOI) and loaded["t18"]["available"]
        prakash_fallback = doi == _norm_doi(PRAKASH_DOI) and (
            loaded["t19"]["available"] or loaded["matrix6k"]["difference_ok"]
        )
        if shindo_fallback or prakash_fallback:
            paper = loaded["shindo_paper"] if shindo_fallback else loaded["prakash_paper"]
            section = "shindo2025" if shindo_fallback else "prakash2026_6kw"
            return _json_safe(
                {
                    **base,
                    "found": True,
                    "status": "FOUND",
                    "record_type": "benchmark_paper",
                    "match_by": "doi",
                    "record_id": paper.get("catalog_record_id") or f"benchmark:{section}",
                    "title": paper.get("title"),
                    "authors": paper.get("authors") or [],
                    "year": paper.get("year"),
                    "venue": paper.get("venue"),
                    "doi": paper.get("doi"),
                    "zotero_key": paper.get("zotero_key"),
                    "source": {"kind": "benchmark_artifact", "path": T18_DIR_REL if section == "shindo2025" else T19_DIR_REL},
                    "attachments": [],
                    "related_benchmarks": [],
                    "related_records": [],
                    "benchmark_pack_sections": [section],
                    "reproduction_status": "UNVERIFIED",
                    "limitations": ["Catalog record not present in local index; benchmark artifact metadata used."],
                    "warnings": ["catalog_record_missing"],
                }
            )

        return _json_safe(
            {
                **base,
                "found": False,
                "status": "NOT_FOUND",
                "warnings": ["record_not_found_in_local_index"],
            }
        )

    def _related_curated_for(self, loaded: dict[str, Any], cat: dict[str, Any]) -> list[dict[str, Any]]:
        zk = _clean_str(cat.get("zotero_key")).upper()
        doi = _norm_doi(cat.get("doi"))
        title_key = _norm_text(cat.get("title"))
        items: list[dict[str, Any]] = []
        for item in loaded["curated_records"]:
            row = item["row"]
            row_zk = _clean_str(row.get("zotero_key")).upper()
            row_doi = _norm_doi(row.get("doi"))
            if (zk and row_zk == zk) or (doi and row_doi == doi):
                items.append(item)
            elif title_key and _norm_text(row.get("title")) == title_key:
                items.append(item)
            else:
                matched_cat = loaded["cat_by_zk"].get(row_zk) if row_zk else None
                if matched_cat is not None and _clean_str(matched_cat.get("record_id")) == _clean_str(cat.get("record_id")):
                    items.append(item)
        return items

    def _related_records_for_catalog(self, loaded: dict[str, Any], cat: dict[str, Any]) -> list[dict[str, Any]]:
        zk = _clean_str(cat.get("zotero_key")).upper()
        doi = _norm_doi(cat.get("doi"))
        title_key = _norm_text(cat.get("title"))
        cur_dois = {doi} if doi else set()
        cur_titles = {title_key} if title_key else set()
        related_curated = self._related_curated_for(loaded, cat)
        for item in related_curated:
            row_doi = _norm_doi(item["row"].get("doi"))
            if row_doi:
                cur_dois.add(row_doi)
            row_title = _norm_text(item["row"].get("title"))
            if row_title:
                cur_titles.add(row_title)
        related: list[dict[str, Any]] = []
        for idx, row in enumerate(loaded["ext_rows"], 1):
            rid = _clean_str(row.get("record_id")) or f"extraction-{idx:04d}"
            row_doi = _norm_doi(row.get("doi"))
            row_title = _norm_text(row.get("title"))
            if (row_doi and row_doi in cur_dois) or (row_title and row_title in cur_titles):
                related.append(
                    {
                        "source_kind": "literature_extraction",
                        "record_id": rid,
                        "title": _clean_str(row.get("title")),
                        "evidence_type": _clean_str(row.get("evidence_type")),
                        "status": _clean_str(row.get("status")),
                        "relationship": "same_doi_or_title",
                    }
                )
        for idx, row in enumerate(loaded["eng_rows"], 1):
            rid = _clean_str(row.get("entry_id")) or f"eng-{idx:04d}"
            row_doi = _norm_doi(row.get("source_doi"))
            if doi and row_doi == doi:
                related.append(
                    {
                        "source_kind": "engineering_knowledge",
                        "record_id": rid,
                        "title": _clean_str(row.get("title")),
                        "evidence_type": _clean_str(row.get("evidence_type")),
                        "status": _clean_str(row.get("validation_status")),
                        "relationship": "same_doi",
                    }
                )
        if doi:
            for item in loaded["oa_records"]:
                row = item["row"]
                if _norm_doi(row.get("doi")) == doi:
                    related.append(
                        {
                            "source_kind": item["source_kind"],
                            "record_id": item["record_id"],
                            "title": _clean_str(row.get("title")),
                            "evidence_type": "UNVERIFIED_SNIPPET_NOT_CURATED",
                            "status": _clean_str(row.get("interpretation_status")) or "UNVERIFIED_SNIPPET_NOT_CURATED",
                            "relationship": "same_doi",
                        }
                    )
            for idx, row in enumerate(loaded["openalex_rows"], 1):
                if _norm_doi(row.get("doi")) == doi:
                    openalex_url = _clean_str(row.get("openalex_id"))
                    tail = openalex_url.rsplit("/", 1)[-1] if openalex_url else ""
                    rid = f"openalex-{tail}" if tail else f"openalex-{idx:04d}"
                    related.append(
                        {
                            "source_kind": "openalex_metadata",
                            "record_id": rid,
                            "title": _clean_str(row.get("title")),
                            "evidence_type": "OPENALEX_METADATA_ONLY",
                            "status": "METADATA_ONLY_NOT_CURATED",
                            "relationship": "same_doi",
                        }
                    )
        return related

    def _catalog_paper_payload(
        self, loaded: dict[str, Any], cat: dict[str, Any], query: str, match_by: str
    ) -> dict[str, Any]:
        zk = _clean_str(cat.get("zotero_key")).upper()
        doi_norm = _norm_doi(cat.get("doi"))
        is_shindo = zk == SHINDO_ZOTERO_KEY or doi_norm == _norm_doi(SHINDO_DOI)
        is_prakash = zk == PRAKASH_ZOTERO_KEY or doi_norm == _norm_doi(PRAKASH_DOI)

        limitations: list[str] = []
        attachments: list[dict[str, Any]] = []
        catalog_stale: dict[str, Any] | None = None
        verified_sources: list[str] = []

        raw_attachments = cat.get("attachments") if isinstance(cat.get("attachments"), list) else []
        for att in raw_attachments:
            if not isinstance(att, dict):
                continue
            key = _clean_str(att.get("attachment_key"))
            entry = {
                "attachment_key": key or None,
                "content_type": _clean_text(att.get("content_type")),
                "exists_in_catalog": bool(att.get("exists")),
                "size_bytes": att.get("size_bytes"),
                "sha256": att.get("sha256"),
                "verified_sha256": None,
                "verified_size_bytes": None,
                "verified_page_count": None,
                "verified_by": None,
                "read_only_path": _redact_zotero_path(att.get("path"), key),
                "path_policy": "Host path redacted to <ZOTERO_DATA> placeholder; read-only reference, fulltext not copied.",
                "copied_to_repo": False,
            }

            # T19 verified attachment facts
            t19_result = loaded["t19"].get("result") or {}
            t19_paper = t19_result.get("paper") if isinstance(t19_result, dict) else None
            if isinstance(t19_paper, dict):
                t19_key = _clean_str(t19_paper.get("attachment_key"))
                if is_prakash and (not key or key == t19_key):
                    entry["verified_sha256"] = _clean_text(t19_paper.get("pdf_sha256"))
                    entry["verified_size_bytes"] = t19_paper.get("pdf_size_bytes")
                    entry["verified_page_count"] = t19_paper.get("pdf_pages")
                    entry["verified_by"] = f"{T19_DIR_REL}/result.json paper (read-only recheck)"
                    if not entry["read_only_path"]:
                        entry["read_only_path"] = _clean_text(t19_paper.get("pdf_path_template"))
                    verified_sources.append(f"{T19_DIR_REL}/result.json")
            attachments.append(entry)

        # T18 stale catalog + attachment verification for Shindo
        t18_result = loaded["t18"].get("result") or {}
        if is_shindo and isinstance(t18_result, dict):
            availability = t18_result.get("availability")
            if isinstance(availability, dict):
                staleness = availability.get("catalog_staleness")
                if isinstance(staleness, dict):
                    catalog_stale = {
                        "is_stale": True,
                        "finding": _clean_text(staleness.get("finding")),
                        "catalog_created_at": _clean_text(staleness.get("catalog_created_at")),
                        "zotero_item_date_modified": _clean_text(staleness.get("zotero_item_date_modified")),
                        "catalog_fulltext_available": bool(cat.get("fulltext_available")),
                        "catalog_attachments_count": len(raw_attachments),
                        "catalog_modified": False,
                    }
                original_pdf = availability.get("original_pdf")
                att_row = (availability.get("zotero_readonly_check") or {}).get("attachment_row") or {}
                if isinstance(original_pdf, dict):
                    att_key = _clean_str(att_row.get("key")) or "N8SJGXY8"
                    already = any(a.get("attachment_key") == att_key for a in attachments)
                    verified_entry = {
                        "attachment_key": att_key,
                        "content_type": _clean_text(att_row.get("contentType")) or "application/pdf",
                        "exists_in_catalog": already,
                        "size_bytes": None if already else original_pdf.get("bytes"),
                        "sha256": None,
                        "verified_sha256": _clean_text(original_pdf.get("sha256")),
                        "verified_size_bytes": original_pdf.get("bytes"),
                        "verified_page_count": original_pdf.get("page_count"),
                        "verified_by": f"{T18_DIR_REL}/result.json availability.original_pdf (read-only check)",
                        "read_only_path": _clean_text(original_pdf.get("path_placeholder")),
                        "path_policy": "Zotero placeholder only; read-only reference, fulltext not copied.",
                        "copied_to_repo": False,
                        "catalog_note": "Catalog attachments=[] is stale; attachment verified by prior read-only T18 check only.",
                    }
                    if not already:
                        attachments.append(verified_entry)
                    else:
                        for a in attachments:
                            if a.get("attachment_key") == att_key:
                                a["verified_sha256"] = verified_entry["verified_sha256"]
                                a["verified_size_bytes"] = verified_entry["verified_size_bytes"]
                                a["verified_page_count"] = verified_entry["verified_page_count"]
                                a["verified_by"] = verified_entry["verified_by"]
                                if not a.get("read_only_path"):
                                    a["read_only_path"] = verified_entry["read_only_path"]
                    verified_sources.append(f"{T18_DIR_REL}/result.json")

        related_curated = self._related_curated_for(loaded, cat)
        curated_summaries = [self._curated_summary(item) for item in related_curated]
        related_records = self._related_records_for_catalog(loaded, cat)
        related_total = len(related_records)

        benchmark_sections: list[str] = []
        if is_shindo and loaded["t18"]["available"]:
            benchmark_sections.append("shindo2025")
        if is_prakash and (loaded["t19"]["available"] or loaded["matrix6k"]["difference_ok"] or related_curated):
            benchmark_sections.append("prakash2026_6kw")

        if benchmark_sections:
            reproduction_status = "UNVERIFIED"
        elif related_curated:
            reproduction_status = "CURATED_NOT_REPRODUCED"
        else:
            reproduction_status = "NOT_REPRODUCED_LOCAL"

        if is_shindo:
            if catalog_stale and catalog_stale.get("is_stale"):
                limitations.append(
                    "Catalog entry is stale: fulltext_available=false and attachments=[] while T18 read-only check verified attachment N8SJGXY8; catalog not refreshed here."
                )
            limitations.extend(
                [
                    "T18 verified facts/digitization only; PM-DOS reproduction of the 4x2 resistance table is UNVERIFIED.",
                    "For d=1.0 mm, additional resistance is a derived estimate (total minus 502 mOhm) and is not reported by the paper.",
                ]
            )
        if is_prakash:
            limitations.extend(
                [
                    "T19 paper facts verified; independent reproduction of 12.2 W secondary winding loss and ~18 W SR termination loss is UNVERIFIED.",
                    "Lr source conflict (Table II 70 nH vs body text 85 nH) is unresolved; both values retained.",
                    "Lm 25 uH design choice and 13 uH measured per transformer are different scopes and must not be mixed.",
                ]
            )
        if related_curated:
            limitations.append(
                "Related curated benchmark points are page-verified but CURATED_NOT_REPRODUCED; not universal design rules."
            )
        if not cat.get("fulltext_available") and not (is_shindo and attachments):
            limitations.append("Catalog record has no locally attached fulltext (fulltext_available=false).")
        if any(r["source_kind"] in ("oa_benchmark_snippet", "oa_case_snippet", "openalex_metadata") for r in related_records):
            limitations.append("Related OA snippets / OpenAlex metadata are unverified and not curated data.")
        if not limitations:
            limitations.append(
                "Catalog metadata only (abstract may be absent); not independently verified; hardware NOT_RELEASED."
            )

        payload = {
            "ok": True,
            "found": True,
            "status": "FOUND",
            "query": query,
            "match_by": match_by,
            "record_type": "catalog_paper",
            "record_id": _clean_text(cat.get("record_id")),
            "zotero_key": _clean_text(cat.get("zotero_key")),
            "zotero_item_id": cat.get("zotero_item_id"),
            "title": _clean_text(cat.get("title")),
            "authors": _as_str_list(cat.get("authors"), authors=True),
            "year": _year_int(cat.get("year")),
            "venue": _clean_text(cat.get("venue")),
            "doi": _clean_text(cat.get("doi")),
            "abstract": _clean_text(cat.get("abstract")),
            "url": _clean_text(cat.get("url")),
            "item_type": _clean_text(cat.get("item_type")),
            "collections": _as_str_list(cat.get("collections")),
            "tags": _as_str_list(cat.get("tags")),
            "topics": _as_str_list(cat.get("research_topics")),
            "source": {
                "kind": "catalog",
                "path": CATALOG_REL,
                "database": _clean_text(cat.get("source_database")),
                "evidence_status": _clean_text(cat.get("evidence_status")),
                "fulltext_available": bool(cat.get("fulltext_available")),
                "created_at": _clean_text(cat.get("created_at")),
            },
            "evidence_level": "catalog_fulltext_available" if cat.get("fulltext_available") else "abstract",
            "attachments": attachments,
            "fulltext_copied": False,
            "catalog_stale": catalog_stale,
            "related_benchmarks": curated_summaries,
            "related_records": related_records[:20],
            "related_records_total": related_total,
            "related_records_truncated": related_total > 20,
            "benchmark_pack_sections": benchmark_sections,
            "reproduction_status": reproduction_status,
            "limitations": limitations,
            "network_used": False,
            "local_only": True,
            "hardware_status": HARDWARE_STATUS,
            "warnings": [] if related_total <= 20 else ["related_records_truncated_to_20"],
        }
        if verified_sources:
            payload["verified_attachment_sources"] = sorted(set(verified_sources))
        return payload

    def _curated_payload(
        self, loaded: dict[str, Any], item: dict[str, Any], query: str, match_by: str
    ) -> dict[str, Any]:
        row = item["row"]
        cat = self._curated_match(loaded, row)
        source_path = item["source_path"]
        limitations: list[str] = []
        if _clean_text(row.get("scope_limits")):
            limitations.append(_clean_str(row.get("scope_limits")))
        limitations.append(
            "Page-verified curated benchmark point (CURATED_FROM_SOURCE_PAGE_AND_SNIPPET); "
            "status CURATED_NOT_REPRODUCED; not a universal design rule and not hardware-release evidence."
        )
        related: list[dict[str, Any]] = []
        doi = _norm_doi(row.get("doi"))
        if doi:
            for idx, eng in enumerate(loaded["ext_rows"], 1):
                if _norm_doi(eng.get("doi")) == doi:
                    related.append(
                        {
                            "source_kind": "literature_extraction",
                            "record_id": _clean_str(eng.get("record_id")) or f"extraction-{idx:04d}",
                            "title": _clean_str(eng.get("title")),
                            "evidence_type": _clean_str(eng.get("evidence_type")),
                            "status": _clean_str(eng.get("status")),
                            "relationship": "same_doi",
                        }
                    )
            for idx, eng in enumerate(loaded["eng_rows"], 1):
                if _norm_doi(eng.get("source_doi")) == doi:
                    related.append(
                        {
                            "source_kind": "engineering_knowledge",
                            "record_id": _clean_str(eng.get("entry_id")) or f"eng-{idx:04d}",
                            "title": _clean_str(eng.get("title")),
                            "evidence_type": _clean_str(eng.get("evidence_type")),
                            "status": _clean_str(eng.get("validation_status")),
                            "relationship": "same_doi",
                        }
                    )
        paper = None
        if cat is not None:
            paper = {
                "record_id": _clean_text(cat.get("record_id")),
                "zotero_key": _clean_text(cat.get("zotero_key")),
                "title": _clean_text(cat.get("title")),
                "authors": _as_str_list(cat.get("authors"), authors=True),
                "year": _year_int(cat.get("year")),
                "venue": _clean_text(cat.get("venue")),
                "doi": _clean_text(cat.get("doi")),
                "fulltext_available": bool(cat.get("fulltext_available")),
                "evidence_status": _clean_text(cat.get("evidence_status")),
                "authors_source": "joined_from_local_catalog_by_zotero_key_or_doi",
            }
        return {
            "ok": True,
            "found": True,
            "status": "FOUND",
            "query": query,
            "match_by": match_by,
            "record_type": "curated_benchmark_point",
            "record_id": item["case_id"],
            "case_id": item["case_id"],
            "title": _clean_str(row.get("title")),
            "authors": _as_str_list(cat.get("authors"), authors=True) if cat else [],
            "year": _year_int(row.get("year")),
            "venue": _clean_text(cat.get("venue")) if cat else None,
            "doi": _clean_text(row.get("doi")),
            "zotero_key": _clean_text(row.get("zotero_key")),
            "attachment_key": _clean_text(row.get("attachment_key")),
            "page": row.get("page"),
            "topic": _clean_str(row.get("topic")),
            "quantity": _clean_str(row.get("quantity")),
            "value": row.get("value"),
            "unit": _clean_text(row.get("unit")),
            "unit_si": _clean_text(row.get("unit_si")),
            "value_si": row.get("value_si"),
            "quote": _clean_str(row.get("quote")),
            "conditions": row.get("conditions"),
            "scope_limits": _clean_str(row.get("scope_limits")),
            "notes": _clean_str(row.get("notes")),
            "source": {
                "kind": "curated_benchmark",
                "path": source_path,
                "evidence_type": _clean_str(row.get("source_kind")),
                "verification_status": _clean_str(row.get("verification_status")),
                "status": _clean_str(row.get("status")) or "CURATED_NOT_REPRODUCED",
                "source_url": _clean_text(row.get("source_url")),
                "license_note": _clean_text(row.get("license_note")),
                "retrieved_at": _clean_text(row.get("retrieved_at")),
            },
            "paper": paper,
            "catalog_record_id": paper["record_id"] if paper else None,
            "related_records": related[:20],
            "reproduction_status": "CURATED_NOT_REPRODUCED",
            "limitations": limitations,
            "network_used": False,
            "local_only": True,
            "hardware_status": HARDWARE_STATUS,
            "warnings": ["paper_metadata_not_found_in_local_catalog"] if cat is None else [],
        }

    def _extraction_payload(
        self, loaded: dict[str, Any], row: dict[str, Any], record_id: str, query: str, match_by: str
    ) -> dict[str, Any]:
        status = _clean_str(row.get("status"))
        return {
            "ok": True,
            "found": True,
            "status": "FOUND",
            "query": query,
            "match_by": match_by,
            "record_type": "literature_extraction",
            "record_id": record_id,
            "title": _clean_str(row.get("title")),
            "authors": [],
            "year": None,
            "venue": _clean_text(row.get("source_locator")),
            "doi": _clean_text(row.get("doi")),
            "topics": [_clean_str(row.get("research_object"))] if row.get("research_object") else [],
            "evidence_type": _clean_str(row.get("evidence_type")),
            "verification_status": status,
            "status": status,
            "research_object": _clean_str(row.get("research_object")),
            "applicable_range": _clean_text(row.get("applicable_range")),
            "original_results": row.get("original_results"),
            "limitations": _as_str_list(row.get("limitations")),
            "reproducibility": _clean_text(row.get("reproducibility")),
            "source": {
                "kind": "literature_extraction",
                "path": LIT_EXTRACTIONS_REL,
                "evidence_type": _clean_str(row.get("evidence_type")),
                "status": status,
            },
            "fulltext_available": status.upper() in ("FULLTEXT_READ", "REPRODUCED"),
            "fulltext_copied": False,
            "reproduction_status": "REPRODUCED_LOCAL" if status.upper() == "REPRODUCED" else "NOT_REPRODUCED_LOCAL",
            "network_used": False,
            "local_only": True,
            "hardware_status": HARDWARE_STATUS,
            "warnings": [],
        }

    def _knowledge_payload(self, row: dict[str, Any], entry_id: str, query: str, match_by: str) -> dict[str, Any]:
        return {
            "ok": True,
            "found": True,
            "status": "FOUND",
            "query": query,
            "match_by": match_by,
            "record_type": "engineering_knowledge",
            "record_id": entry_id,
            "title": _clean_str(row.get("title")),
            "authors": [],
            "year": None,
            "venue": "PM-DOS engineering knowledge",
            "doi": _clean_text(row.get("source_doi")),
            "topic": _clean_text(row.get("category")),
            "statement": _clean_str(row.get("statement")),
            "formula": _clean_text(row.get("formula")),
            "evidence_type": _clean_str(row.get("evidence_type")),
            "validation_status": _clean_text(row.get("validation_status")),
            "limitations": _as_str_list(row.get("limitations")),
            "source_ref": _clean_text(row.get("source_ref")),
            "source": {
                "kind": "engineering_knowledge",
                "path": ENG_KNOWLEDGE_REL,
                "evidence_type": _clean_str(row.get("evidence_type")),
                "validation_status": _clean_text(row.get("validation_status")),
            },
            "reproduction_status": "NOT_APPLICABLE_THEORY_OR_KNOWLEDGE_ENTRY",
            "network_used": False,
            "local_only": True,
            "hardware_status": HARDWARE_STATUS,
            "warnings": [],
        }

    def _snippet_payload(
        self,
        row: dict[str, Any],
        *,
        record_id: str,
        source_kind: str,
        source_path: str,
        query: str,
        match_by: str,
        snippet: str,
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "found": True,
            "status": "FOUND",
            "query": query,
            "match_by": match_by,
            "record_type": source_kind,
            "record_id": record_id,
            "title": _clean_str(row.get("title")),
            "authors": _as_str_list(row.get("authors"), authors=True),
            "year": _year_int(row.get("year")),
            "venue": _clean_text(row.get("venue")),
            "doi": _clean_text(row.get("doi")),
            "page": row.get("page"),
            "keyword": _clean_text(row.get("keyword")),
            "snippet": snippet,
            "license": _clean_text(row.get("license")),
            "source": {
                "kind": source_kind,
                "path": source_path,
                "evidence_type": "UNVERIFIED_SNIPPET_NOT_CURATED",
                "verification_status": _clean_text(row.get("interpretation_status")) or "UNVERIFIED_SNIPPET_NOT_CURATED",
                "doc_ref": _clean_text(row.get("doc_ref")),
            },
            "fulltext_available": False,
            "fulltext_copied": False,
            "reproduction_status": "NOT_CURATED_UNVERIFIED_SNIPPET",
            "limitations": ["Unverified raw snippet; not a curated benchmark and not a design input."],
            "network_used": False,
            "local_only": True,
            "hardware_status": HARDWARE_STATUS,
            "warnings": [],
        }

    def _openalex_payload(self, row: dict[str, Any], record_id: str, query: str, match_by: str) -> dict[str, Any]:
        return {
            "ok": True,
            "found": True,
            "status": "FOUND",
            "query": query,
            "match_by": match_by,
            "record_type": "openalex_metadata",
            "record_id": record_id,
            "title": _clean_str(row.get("title")),
            "authors": _as_str_list(row.get("authors"), authors=True),
            "year": _year_int(row.get("year")),
            "venue": _clean_text(row.get("venue")),
            "doi": _clean_text(row.get("doi")),
            "type": _clean_text(row.get("type")),
            "cited_by_count": row.get("cited_by_count"),
            "is_oa": row.get("is_oa"),
            "source": {
                "kind": "openalex_metadata",
                "path": OPENALEX_RECORDS_REL,
                "evidence_type": "OPENALEX_METADATA_ONLY",
                "verification_status": "UNVERIFIED_METADATA_ONLY_V013",
                "source_api": _clean_text(row.get("source_api")),
                "retrieved_at": _clean_text(row.get("retrieved_at")),
            },
            "fulltext_available": False,
            "reproduction_status": "METADATA_ONLY_NOT_CURATED",
            "limitations": ["OpenAlex metadata only (pre-exported v013); not verified against fulltext."],
            "network_used": False,
            "local_only": True,
            "hardware_status": HARDWARE_STATUS,
            "warnings": [],
        }

    def _external_payload(
        self, case: dict[str, Any], record_id: str, origin: str, query: str
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "found": True,
            "status": "FOUND",
            "query": query,
            "match_by": "case_id",
            "record_type": "external_benchmark",
            "record_id": record_id,
            "title": _clean_str(case.get("test_case") or case.get("case_id")),
            "case_id": _clean_str(case.get("case_id")),
            "origin": origin,
            "source": {
                "kind": "external_benchmark",
                "path": EXTERNAL_PLANAR3D_REL if origin == "planar3d" else EXTERNAL_MKF_REL,
                "evidence_type": _clean_text(case.get("evidence_type")) or "EXTERNAL_REFERENCE_UNVERIFIED",
                "verification_status": _clean_text(case.get("verification_status")) or "UNVERIFIED_EXTERNAL_REFERENCE",
                "source_repo": _clean_text(case.get("source_repo")) or ("OpenMagnetics/MKF" if origin == "mkf" else None),
                "license": case.get("license") if isinstance(case.get("license"), str) else None,
            },
            "fulltext_available": False,
            "reproduction_status": "UNVERIFIED_EXTERNAL_REFERENCE",
            "limitations": ["External reference data; not a PM-DOS solver result; not for training or design use without review."],
            "network_used": False,
            "local_only": True,
            "hardware_status": HARDWARE_STATUS,
            "warnings": [],
        }

    # ------------------------------------------------------------------
    # Public API: get_benchmark_pack
    # ------------------------------------------------------------------

    def get_benchmark_pack(self) -> dict[str, Any]:
        loaded = self._ensure_loaded()
        warnings: list[str] = []
        missing_sources: list[str] = []

        # --- Shindo 2025 T18 ------------------------------------------------
        t18 = loaded["t18"]
        t18_result = t18.get("result") or {}
        shindo_paper = loaded["shindo_paper"]
        shindo_rows = [_normalize_shindo_row(row) for row in t18.get("rows_raw") or []]
        if t18["rows_source"] == "csv":
            shindo_source_status = "READ_FROM_T18_ARTIFACTS"
        elif t18["rows_source"] == "result_json":
            shindo_source_status = "READ_FROM_T18_RESULT_JSON"
        else:
            shindo_source_status = "MISSING_T18_ARTIFACTS_PENDING_VERIFICATION"
            missing_sources.append(f"{T18_DIR_REL}/shindo2025_via_resistance_4x2.csv")
            warnings.append("t18_artifacts_missing:shindo_table_not_loaded")
        if not (self.root / T18_DIR_REL / "report.md").is_file():
            missing_sources.append(f"{T18_DIR_REL}/report.md")

        ideal_values = [r["ideal_reference_mohm"] for r in shindo_rows if r.get("ideal_reference_mohm") is not None]
        ideal_reference = ideal_values[0] if ideal_values else None
        d0_125 = [r for r in shindo_rows if r.get("spacing_mm") is not None and abs(r["spacing_mm"] - 0.125) < 1e-9]
        d1_0 = [r for r in shindo_rows if r.get("spacing_mm") is not None and abs(r["spacing_mm"] - 1.0) < 1e-9]
        consistency = None
        if shindo_rows:
            reported_rows = [r for r in d0_125 if r.get("additional_reported_mohm") is not None]
            matches = [
                r.get("total_minus_ideal_mohm") is not None
                and abs(float(r["total_minus_ideal_mohm"]) - float(r["additional_reported_mohm"])) <= 0.5
                for r in reported_rows
            ]
            consistency = {
                "d0_125_reported_additional_matches_total_minus_ideal": all(matches) if matches else None,
                "d0_125_checked_rows": len(reported_rows),
                "d1_0_additional_is_derived": all(r["additional_is_derived_estimate"] for r in d1_0) if d1_0 else None,
                "d1_0_rows": len(d1_0),
            }

        t18_conditions = None
        if isinstance(t18_result, dict) and isinstance(t18_result.get("conditions"), dict):
            experiment = t18_result["conditions"].get("experiment")
            if isinstance(experiment, dict):
                t18_conditions = copy.deepcopy(experiment)
        t18_limitations: list[str] = []
        if isinstance(t18_result, dict) and isinstance(t18_result.get("unresolved_or_risks"), list):
            t18_limitations = [_clean_str(x) for x in t18_result["unresolved_or_risks"] if _clean_str(x)]
        if not t18_limitations:
            t18_limitations = [
                "For d=1.0 mm additional resistance is not reported in the paper; derived values assume ideal reference R_i=502 mOhm also applies at d=1.0 mm (not stated by authors)."
                if shindo_rows
                else "T18 artifacts not found; Shindo 4x2 resistance table not loaded and no values fabricated.",
                "PM-DOS reproduction of the Shindo 4x2 resistance table is UNVERIFIED.",
            ]
        shindo_section = {
            "benchmark_id": "shindo2025_via_placement_4x2",
            "label": "Shindo et al., IEEE INTELEC 2025 — 4 via placements x 2 PCB spacings",
            "paper": shindo_paper,
            "source_status": shindo_source_status,
            "source_files": [dict(f) for f in t18["files"]],
            "experiment_conditions": t18_conditions,
            "ideal_reference_mohm": ideal_reference,
            "table_4x2": shindo_rows,
            "table_columns": [
                "placement",
                "spacing_mm",
                "prototype",
                "total_resistance_mohm",
                "total_uncertainty_mohm",
                "total_value_origin",
                "additional_resistance_mohm",
                "additional_uncertainty_mohm",
                "additional_reported_mohm",
                "additional_is_derived_estimate",
                "additional_origin",
                "ideal_reference_mohm",
                "total_minus_ideal_mohm",
                "note",
            ],
            "derived_estimate_note": (
                "d=0.125 mm additional resistance is the Figure 15 reported additional increase; "
                "d=1.0 mm additional resistance is NOT reported by the paper and is a derived estimate "
                "(total minus ideal reference 502 mOhm) assuming R_i=502 mOhm still applies (not stated by authors)."
            ),
            "internal_consistency": consistency,
            "verification_status": "T18_VERIFIED_FACTS_DIGITIZATION"
            if shindo_source_status == "READ_FROM_T18_ARTIFACTS"
            else "PARTIAL_OR_UNAVAILABLE",
            "reproduction_status": "UNVERIFIED",
            "reproduction_note": "Shindo 4x2 resistance values are verified paper/digitized facts only; no PM-DOS reproduction exists.",
            "catalog_stale": bool(
                isinstance(t18_result, dict)
                and isinstance(t18_result.get("availability"), dict)
                and isinstance(t18_result["availability"].get("catalog_staleness"), dict)
            ),
            "limitations": t18_limitations,
        }

        # --- Prakash & Li 2026 APEC 6 kW T19 / fallback ----------------------
        prakash = self._build_prakash_pack(loaded, warnings, missing_sources)

        # --- curated cross references ----------------------------------------
        curated_refs = []
        laksh = []
        for item in loaded["curated_records"]:
            row = item["row"]
            zk = _clean_str(row.get("zotero_key")).upper()
            doi = _norm_doi(row.get("doi"))
            if zk == PRAKASH_ZOTERO_KEY or doi == _norm_doi(PRAKASH_DOI):
                curated_refs.append(self._curated_summary(item))
                if _clean_text(row.get("title")):
                    laksh.append(item["case_id"])
            if zk == SHINDO_ZOTERO_KEY or doi == _norm_doi(SHINDO_DOI):
                laksh.append(item["case_id"])

        curated_12p2_w = None
        curated_12p2_case_ids: list[str] = []
        for item in loaded["curated_records"]:
            row = item["row"]
            zk = _clean_str(row.get("zotero_key")).upper()
            doi = _norm_doi(row.get("doi"))
            if zk == PRAKASH_ZOTERO_KEY or doi == _norm_doi(PRAKASH_DOI):
                value = _parse_float(row.get("value"))
                if value is not None and abs(value - 12.2) < 1e-9 and "winding_loss" in _clean_str(row.get("topic")):
                    curated_12p2_w = value
                    curated_12p2_case_ids.append(item["case_id"])
        paper_12p2 = prakash["losses_at_100c_simulation"].get("secondary_winding_loss_w")
        curated_matches = None
        if curated_12p2_w is not None and paper_12p2 is not None:
            curated_matches = abs(float(curated_12p2_w) - float(paper_12p2)) < 1e-9

        # --- top-level source files ------------------------------------------
        matrix6k_files = [dict(f) for f in loaded["matrix6k"]["files"]]
        source_files = {
            "t18": [dict(f) for f in t18["files"]],
            "t19": [dict(f) for f in loaded["t19"]["files"]],
            "matrix6k": matrix6k_files,
        }
        for f in loaded["t19"]["files"] + t18["files"] + loaded["matrix6k"]["files"]:
            if not f.get("exists"):
                rel_missing = f["path"]
                if rel_missing not in missing_sources:
                    missing_sources.append(rel_missing)

        pack = {
            "ok": True,
            "schema_version": BENCHMARK_PACK_SCHEMA,
            "hardware_status": HARDWARE_STATUS,
            "network_used": False,
            "local_only": True,
            "read_only": True,
            "sources": source_files,
            "missing_sources": sorted(set(missing_sources)),
            "shindo2025": shindo_section,
            "prakash2026_6kw": prakash,
            "curated_cross_reference": {
                "matched_curated_points_for_papers": curated_refs,
                "prakash_12p2w_case_ids": curated_12p2_case_ids,
                "prakash_curated_12p2w_value": curated_12p2_w,
                "prakash_paper_fact_12p2w_value": paper_12p2,
                "curated_12p2w_matches_paper_fact": curated_matches,
            },
            "warnings": warnings,
            "limitations": [
                "Facts verified against paper/offline artifacts are not PM-DOS reproduction results.",
                "Both benchmark reproductions remain UNVERIFIED; hardware NOT_RELEASED.",
            ],
        }
        return _json_safe(pack)

    def _build_prakash_pack(
        self, loaded: dict[str, Any], warnings: list[str], missing_sources: list[str]
    ) -> dict[str, Any]:
        t19 = loaded["t19"]
        result = t19.get("result") or {}
        facts: list[dict[str, Any]] = []
        if isinstance(result, dict) and isinstance(result.get("paper_facts"), list):
            facts = [f for f in result["paper_facts"] if isinstance(f, dict)]
        facts_source = "result_json" if facts else None
        if not facts and t19.get("csv_rows"):
            facts = [
                {
                    "fact_id": row.get("fact_id"),
                    "pdf_page": row.get("pdf_page"),
                    "figure_table": row.get("figure_table"),
                    "section": row.get("section"),
                    "topic": row.get("topic"),
                    "quantity": row.get("quantity"),
                    "value": row.get("value"),
                    "unit": row.get("unit"),
                    "quote_or_observation": row.get("quote_or_observation"),
                    "evidence_type": row.get("evidence_type"),
                    "notes": row.get("notes"),
                }
                for row in t19["csv_rows"]
            ]
            facts_source = "paper_facts_csv"

        paper = loaded["prakash_paper"]

        # fallback from matrix6k difference.csv when T19 artifacts are absent
        diff_values: dict[str, Any] = {}
        if not facts and loaded["matrix6k"].get("difference_rows"):
            diff_values = _parse_difference_csv(loaded["matrix6k"]["difference_rows"])

        if facts:
            facts_parsed = _parse_prakash_facts(facts)
            source_status = "READ_FROM_T19_ARTIFACTS" if facts_source == "result_json" else "READ_FROM_T19_PAPER_FACTS_CSV"
            facts_origin = facts_source
        elif diff_values:
            facts_parsed = diff_values
            source_status = "FALLBACK_FROM_MATRIX6K_DIFFERENCE_CSV_T19_ARTIFACTS_MISSING"
            facts_origin = "difference_csv"
            missing_sources.append(f"{T19_DIR_REL}/result.json")
            missing_sources.append(f"{T19_DIR_REL}/paper_facts.csv")
            warnings.append("t19_artifacts_missing:fallback_from_difference_csv")
        else:
            facts_parsed = _parse_prakash_fallback_curated(loaded)
            if facts_parsed.get("_has_any"):
                source_status = "FALLBACK_FROM_CURATED_BENCHMARK_ONLY_T19_AND_DIFFERENCE_MISSING"
            else:
                source_status = "MISSING_T19_ARTIFACTS_PENDING_VERIFICATION"
                warnings.append("t19_artifacts_missing:no_local_fallback_values_fabricated")
            facts_origin = "curated_or_none"
            missing_sources.extend(
                [
                    f"{T19_DIR_REL}/result.json",
                    f"{T19_DIR_REL}/paper_facts.csv",
                    f"{MATRIX6K_DIR_REL}/difference.csv",
                ]
            )

        lm_design = facts_parsed.get("lm_design_choice_uH")
        lm_measured = facts_parsed.get("lm_measured_uH")
        lr_table = facts_parsed.get("lr_table_nH")
        lr_body = facts_parsed.get("lr_body_text_nH")
        stated_ln = facts_parsed.get("stated_ln_approx")
        ln_with_70 = None
        ln_with_85 = None
        if lm_measured is not None:
            if lr_table is not None and lr_table > 0:
                ln_with_70 = round(lm_measured * 1000.0 / lr_table, 6)
            if lr_body is not None and lr_body > 0:
                ln_with_85 = round(lm_measured * 1000.0 / lr_body, 6)

        currents = facts_parsed.get("layer_currents_a") or {}
        s1, s2, s3, s4 = (currents.get("S1"), currents.get("S2"), currents.get("S3"), currents.get("S4"))
        outer_fraction = None
        if all(v is not None for v in (s1, s2, s3, s4)) and (s1 + s2 + s3 + s4) > 0:
            outer_fraction = round((s1 + s4) / (s1 + s2 + s3 + s4), 9)

        peak_eff = facts_parsed.get("peak_efficiency_pct")
        full_eff = facts_parsed.get("full_load_efficiency_pct")
        rated_power_kw = facts_parsed.get("rated_power_kw")
        full_load_loss_w = None
        if full_eff is not None and rated_power_kw is not None:
            full_load_loss_w = round(rated_power_kw * 1000.0 * (1.0 - full_eff / 100.0), 6)

        reproduction_status = "UNVERIFIED"
        if isinstance(result, dict) and isinstance(result.get("benchmark_reproduction_status"), str):
            reproduction_status = _clean_str(result["benchmark_reproduction_status"]) or "UNVERIFIED"

        missing_items = None
        missing_source = None
        if isinstance(result, dict) and isinstance(result.get("missing_information_for_reproduction"), dict):
            missing_items = copy.deepcopy(result["missing_information_for_reproduction"])
            missing_source = f"{T19_DIR_REL}/result.json"
        else:
            missing_items = copy.deepcopy(_FALLBACK_PRAKASH_MISSING_ITEMS)
            missing_source = "FALLBACK_LOCAL_KNOWN_GAPS"

        conflicts = None
        conflicts_source = None
        if isinstance(result, dict) and isinstance(result.get("source_conflicts_and_quirks"), list):
            conflicts = []
            for conflict in result["source_conflicts_and_quirks"]:
                if isinstance(conflict, dict):
                    conflicts.append(
                        {
                            "id": conflict.get("id"),
                            "type": conflict.get("type"),
                            "pages": conflict.get("pages"),
                            "issue": conflict.get("issue"),
                            "status": conflict.get("status"),
                        }
                    )
            conflicts_source = f"{T19_DIR_REL}/result.json"
        else:
            conflicts = [
                {
                    "id": "C1",
                    "type": "internal_source_conflict",
                    "issue": "Lr = 85 nH in body text vs 70 nH in Table II, both per transformer with Lm = 13 uH; unresolved, both retained.",
                    "status": "UNRESOLVED in paper",
                },
                {
                    "id": "C2",
                    "type": "stage_scope_difference",
                    "issue": "Lm = 25 uH design choice vs Lm = 13 uH measured per transformer; different scopes, do not mix or average.",
                    "status": "DUAL_SCOPE_RETAINED",
                },
            ]
            conflicts_source = "FALLBACK_LOCAL_KNOWN_GAPS"

        local_recalc = None
        if isinstance(result, dict) and isinstance(result.get("recalculated_offline"), dict):
            local_recalc = copy.deepcopy(result["recalculated_offline"])
        elif loaded["matrix6k"].get("recalculation"):
            recalc = loaded["matrix6k"]["recalculation"]
            local_recalc = {
                key: recalc.get(key)
                for key in (
                    "paper_sha256",
                    "doi",
                    "frequency_hz",
                    "lm_4M_uH",
                    "Lsc_nH",
                    "Pcu_W",
                    "ratio_85",
                    "ratio_70",
                    "source",
                    "scope",
                    "assumptions",
                )
                if key in recalc
            }

        facts_meta = facts_parsed.get("_meta") or {}
        missing_absences = facts_parsed.get("absences") or []
        if not missing_absences and not facts:
            missing_absences = [
                {"quantity": key, "value": "not reported", "evidence_type": "absence"}
                for key in (
                    "per-layer copper thickness/width/turn length",
                    "via array / SR pad / return copper dimensions",
                    "DMR59 complex permeability and loss curves",
                    "loss-simulation excitation waveform/harmonics/DC bias",
                )
            ]

        return {
            "benchmark_id": "prakash2026_apec_6kw_800v50v",
            "label": "Prakash & Li, IEEE APEC 2026 — 6 kW 800 V/50 V GaN LLC converter with planar matrix transformers",
            "paper": paper,
            "source_status": source_status,
            "source_files": [dict(f) for f in t19["files"]] + [dict(f) for f in loaded["matrix6k"]["files"]],
            "facts_origin": facts_origin,
            "specification": {
                "input_voltage_v": facts_parsed.get("input_voltage_v"),
                "output_voltage_v": facts_parsed.get("output_voltage_v"),
                "rated_power_kw": rated_power_kw,
                "operating_frequency_khz": facts_parsed.get("frequency_khz"),
                "core_material": facts_parsed.get("core_material"),
                "power_density_w_per_in3": facts_parsed.get("power_density_w_per_in3"),
                "prototype_dimensions_mm": facts_parsed.get("prototype_dimensions_mm"),
                "primary_device": facts_parsed.get("primary_device"),
                "sr_device": facts_parsed.get("sr_device"),
            },
            "dual_scope_inductances": {
                "Lm": {
                    "design_choice_uH": lm_design,
                    "design_choice_ref": facts_meta.get("lm_design", {}),
                    "measured_per_transformer_uH": lm_measured,
                    "measured_ref": facts_meta.get("lm_measured", {}),
                    "note": (
                        "25 uH (p.5 Section IV) is a design-stage trade-off choice; 13 uH (p.7 Section VI) is "
                        "reported measured per transformer. Different scopes: do not mix, average or fit."
                    ),
                },
                "Lr": {
                    "table_II_per_transformer_nH": lr_table,
                    "table_II_ref": facts_meta.get("lr_table", {}),
                    "body_text_per_transformer_nH": lr_body,
                    "body_text_ref": facts_meta.get("lr_body", {}),
                    "source_conflict": bool(lr_table is not None and lr_body is not None and abs(lr_table - lr_body) > 1e-9),
                    "stated_Ln_approx": stated_ln,
                    "arithmetic_Ln_with_13uH_and_70nH": ln_with_70,
                    "arithmetic_Ln_with_13uH_and_85nH": ln_with_85,
                    "note": (
                        "Unresolved internal conflict: Table II gives 70 nH and body text gives 85 nH per transformer "
                        "with Lm = 13 uH; both values are retained. Stated Ln ~= 186 agrees with 70 nH (185.71), "
                        "not with 85 nH (152.94)."
                    ),
                },
            },
            "losses_at_100c_simulation": {
                "secondary_winding_loss_w": facts_parsed.get("secondary_winding_loss_w"),
                "secondary_winding_scope": (
                    "Whole converter (both transformers), total simulated secondary PCB winding loss at 100 C; "
                    "excludes SR termination loss and core loss."
                ),
                "secondary_winding_ref": facts_meta.get("secondary_loss", {}),
                "sr_termination_loss_w": facts_parsed.get("sr_termination_loss_w"),
                "sr_termination_approx": bool(facts_parsed.get("sr_termination_approx")),
                "sr_termination_scope": (
                    "Whole converter, total simulated SR termination network loss at 100 C; not decomposed; "
                    "separate from 12.2 W secondary winding loss and SR device conduction loss."
                ),
                "sr_termination_ref": facts_meta.get("termination_loss", {}),
                "evidence_type": "PAPER_SIMULATION",
                "reproduction_status": "UNVERIFIED",
                "caveat": (
                    "12.2 W and ~18 W are whole-converter (both transformers) simulation totals; local "
                    "per-transformer values (including local links) are not directly comparable."
                ),
            },
            "local_offline_recalculation": local_recalc,
            "local_comparison_caveat": (
                "Local offline read-only recalculation/replay only; not a new solver run and not a "
                "reproduction of 12.2 W / ~18 W; scope, links and missing paper data prevent direct error metrics."
            ),
            "figure12_layer_currents_a": {
                "S1": s1,
                "S2": s2,
                "S3": s3,
                "S4": s4,
                "outer_layers_S1_S4_fraction": outer_fraction,
                "outer_layers_S1_S4_fraction_pct": round(outer_fraction * 100.0, 3) if outer_fraction is not None else None,
                "ref": facts_meta.get("layer_currents", {}),
                "note": (
                    "Figure 12(b) printed labels iS1=25 A, iS2=27 A, iS3=27 A, iS4=25 A; RMS/peak/average "
                    "convention, integration plane/time and T1/T2 total are not defined by the paper."
                ),
            },
            "measured_efficiency": {
                "peak_pct": peak_eff,
                "full_load_6kw_pct": full_eff,
                "full_load_loss_w_derived": full_load_loss_w,
                "ref": facts_meta.get("efficiency", {}),
            },
            "winding_and_geometry_facts": {
                "winding_stackup_top_down": facts_parsed.get("winding_stackup"),
                "air_gap_location": facts_parsed.get("air_gap_location"),
                "core_geometry_parameters": facts_parsed.get("core_geometry_parameters"),
                "loss_breakdown_note": facts_parsed.get("loss_breakdown"),
            },
            "missing_items": missing_items,
            "missing_items_source": missing_source,
            "paper_absences": missing_absences,
            "source_conflicts": conflicts,
            "source_conflicts_source": conflicts_source,
            "reproduction_status": reproduction_status,
            "reproduction_note": (
                "Paper facts, conflicts and offline replay are verified; independent reproduction of "
                "12.2 W secondary winding loss, ~18 W SR termination loss and Fig. 12 layer currents is UNVERIFIED."
            ),
            "limitations": [
                "Paper facts verified from T19 artifacts; not a PM-DOS reproduction.",
                "Per-transformer vs whole-converter loss scope differs; local values include links and fundamental-only sinusoidal excitation.",
                "Missing winding/via/pad/return-copper dimensions, DMR59 loss data and excitation/simulation details prevent direct reproduction.",
            ],
        }

    # ------------------------------------------------------------------
    # Public API: curate_query_plan
    # ------------------------------------------------------------------

    def curate_query_plan(self, topic: str) -> dict[str, Any]:
        if isinstance(topic, str):
            topic_text = " ".join(topic.split())
        else:
            topic_text = ""
        plan = _build_query_plan(topic_text)
        return _json_safe(plan)

    # ------------------------------------------------------------------
    # Public API: export_bibliography
    # ------------------------------------------------------------------

    def export_bibliography(self, results: Any, path: str | os.PathLike[str]) -> dict[str, Any]:
        target = self._resolve_export_path(path)
        suffix = target.suffix.lower()
        if suffix not in (".jsonl", ".bib", ".bibtex"):
            raise ValueError(
                "export_bibliography only supports .jsonl, .bib or .bibtex outputs"
            )
        entries = _bibliography_entries(results)
        if suffix == ".jsonl":
            content = "".join(
                json.dumps(entry, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
                for entry in entries
            )
            fmt = "jsonl"
        else:
            content = _to_bibtex(entries)
            fmt = "bibtex" if suffix == ".bib" else "bibtex"
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        try:
            display_path = target.relative_to(self.root).as_posix()
        except ValueError:
            display_path = str(target)
        return {
            "ok": True,
            "status": "EXPORTED",
            "path": display_path,
            "format": fmt,
            "entries": len(entries),
            "fulltext_copied": False,
            "abstract_or_quote_included": False,
            "network_used": False,
            "hardware_status": HARDWARE_STATUS,
        }

    def _resolve_export_path(self, path: str | os.PathLike[str]) -> Path:
        if not isinstance(path, (str, os.PathLike)):
            raise ValueError("path must be a string or path-like object")
        raw = str(path).strip()
        if not raw:
            raise ValueError("path must not be empty")
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        target = candidate.resolve()
        allowed_roots: list[Path] = [
            (self.root / "artifacts" / "v1_studio").resolve(),
            Path(tempfile.gettempdir()).resolve(),
        ]
        extra_temp = Path(r"D:\Temp\19863\opencode")
        if extra_temp.exists():
            try:
                allowed_roots.append(extra_temp.resolve())
            except OSError:
                pass
        for allowed in allowed_roots:
            try:
                target.relative_to(allowed)
            except ValueError:
                continue
            return target
        raise ValueError(
            "refusing to write bibliography outside artifacts/v1_studio or a temporary directory: "
            f"{raw}"
        )


# ---------------------------------------------------------------------------
# Filter / scoring helpers for search
# ---------------------------------------------------------------------------


def _normalize_filters(filters: Any) -> tuple[dict[str, Any], list[str], bool, str | None]:
    normalized: dict[str, Any] = {"limit": DEFAULT_SEARCH_LIMIT}
    warnings: list[str] = []
    active = False
    fatal: str | None = None
    if filters is None:
        return normalized, warnings, active, fatal
    if not isinstance(filters, dict):
        warnings.append("invalid_filters:expected_dict")
        return normalized, warnings, active, fatal

    allowed = {"author", "year_from", "year_to", "evidence_type", "has_fulltext", "source_kind", "limit"}
    for key in filters:
        if key not in allowed:
            warnings.append(f"unknown_filter:{key}")

    if "author" in filters:
        value = filters["author"]
        authors: list[str] = []
        if isinstance(value, str) and value.strip():
            authors = [value.strip()]
        elif isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, str) and item.strip():
                    authors.append(item.strip())
            if not authors:
                warnings.append("invalid_filter:author")
        elif value is not None:
            warnings.append("invalid_filter:author")
        if authors:
            normalized["author"] = authors
            active = True

    for key in ("year_from", "year_to"):
        if key not in filters:
            continue
        value = filters[key]
        year: int | None = None
        if isinstance(value, bool):
            year = None
        elif isinstance(value, int):
            year = value
        elif isinstance(value, float) and value.is_integer():
            year = int(value)
        elif isinstance(value, str) and value.strip().isdigit():
            year = int(value.strip())
        if year is None or year < 1000 or year > 2999:
            warnings.append(f"invalid_filter:{key}")
        else:
            normalized[key] = year
            active = True
    if "year_from" in normalized and "year_to" in normalized:
        if normalized["year_from"] > normalized["year_to"]:
            fatal = "invalid_year_range:year_from_gt_year_to"

    if "evidence_type" in filters:
        value = filters["evidence_type"]
        items: list[str] = []
        if isinstance(value, str) and value.strip():
            items = [value.strip().upper()]
        elif isinstance(value, (list, tuple)):
            items = [item.strip().upper() for item in value if isinstance(item, str) and item.strip()]
            if not items:
                warnings.append("invalid_filter:evidence_type")
        elif value is not None:
            warnings.append("invalid_filter:evidence_type")
        if items:
            normalized["evidence_type"] = sorted(set(items))
            active = True

    if "has_fulltext" in filters:
        value = filters["has_fulltext"]
        parsed_bool: bool | None = None
        if isinstance(value, bool):
            parsed_bool = value
        elif isinstance(value, str) and value.strip().lower() in ("true", "false"):
            parsed_bool = value.strip().lower() == "true"
        if parsed_bool is None:
            warnings.append("invalid_filter:has_fulltext")
        else:
            normalized["has_fulltext"] = parsed_bool
            active = True

    if "source_kind" in filters:
        value = filters["source_kind"]
        raw_items: list[str] = []
        if isinstance(value, str) and value.strip():
            raw_items = [value.strip()]
        elif isinstance(value, (list, tuple)):
            raw_items = [item.strip() for item in value if isinstance(item, str) and item.strip()]
            if not raw_items:
                warnings.append("invalid_filter:source_kind")
        elif value is not None:
            warnings.append("invalid_filter:source_kind")
        mapped: list[str] = []
        for raw in raw_items:
            key = raw.casefold()
            if key in SOURCE_KIND_ALIASES:
                mapped.append(SOURCE_KIND_ALIASES[key])
            else:
                warnings.append(f"unknown_source_kind:{raw}")
                mapped.append(raw)
        if mapped:
            normalized["source_kind"] = sorted(set(mapped))
            active = True

    if "limit" in filters:
        value = filters["limit"]
        if isinstance(value, bool) or not isinstance(value, int):
            warnings.append("invalid_filter:limit")
        elif value < 1:
            normalized["limit"] = 1
            warnings.append("invalid_filter:limit_clamped_to_1")
        elif value > MAX_SEARCH_LIMIT:
            normalized["limit"] = MAX_SEARCH_LIMIT
            warnings.append(f"limit_clamped_to_{MAX_SEARCH_LIMIT}")
        else:
            normalized["limit"] = value

    return normalized, warnings, active, fatal


def _doc_matches_filters(doc: dict[str, Any], filters: dict[str, Any]) -> bool:
    authors_filter = filters.get("author")
    if authors_filter:
        doc_authors = [a.casefold() for a in (doc.get("authors") or [])]
        if not any(any(needle.casefold() in name for name in doc_authors) for needle in authors_filter):
            return False
    year = doc.get("year")
    if "year_from" in filters or "year_to" in filters:
        if not isinstance(year, int):
            return False
        if "year_from" in filters and year < filters["year_from"]:
            return False
        if "year_to" in filters and year > filters["year_to"]:
            return False
    evidence_filter = filters.get("evidence_type")
    if evidence_filter:
        et = str(doc.get("evidence_type") or "").upper()
        if et not in evidence_filter:
            return False
    has_fulltext = filters.get("has_fulltext")
    if has_fulltext is not None:
        if bool(doc.get("fulltext_available")) != has_fulltext:
            return False
    source_kinds = filters.get("source_kind")
    if source_kinds and doc.get("source_kind") not in source_kinds:
        return False
    return True


def _score_doc(
    doc: dict[str, Any], full_query: str, tokens: list[str], doi_query: str
) -> tuple[float, list[str], str]:
    title = str(doc.get("title") or "").casefold()
    authors = " ; ".join(doc.get("authors") or []).casefold()
    topics = " ; ".join(doc.get("topics") or []).casefold()
    keywords = " ; ".join(doc.get("keywords") or []).casefold()
    venue = str(doc.get("venue") or "").casefold()
    abstract = str(doc.get("abstract") or "").casefold()
    snippet = str(doc.get("snippet") or "").casefold()
    doi = str(doc.get("doi") or "").casefold()
    record_id = str(doc.get("record_id") or "").casefold()
    zotero_key = str(doc.get("zotero_key") or "").casefold()
    year_text = str(doc.get("year")) if doc.get("year") is not None else ""

    score = 0.0
    fields: set[str] = set()
    matched_tokens = 0

    if full_query:
        if doi_query and doi and doi_query == doi:
            score += 30.0
            fields.add("doi")
        elif full_query in title:
            score += 12.0
            fields.add("title")
        elif full_query == record_id or (zotero_key and full_query in (zotero_key, f"zot-{zotero_key}")):
            score += 15.0
            fields.add("record_id")
        elif full_query in doi:
            score += 15.0
            fields.add("doi")

    for token in tokens:
        token_score = 0.0
        token_fields: set[str] = set()
        if token in title:
            token_score = max(token_score, 6.0)
            token_fields.add("title")
        if authors and token in authors:
            token_score = max(token_score, 6.0)
            token_fields.add("authors")
        if token in topics:
            token_score = max(token_score, 5.0)
            token_fields.add("topics")
        if token in keywords:
            token_score = max(token_score, 5.0)
            token_fields.add("keywords")
        if venue and token in venue:
            token_score = max(token_score, 3.0)
            token_fields.add("venue")
        if year_text and token == year_text:
            token_score = max(token_score, 4.0)
            token_fields.add("year")
        if doi and token in doi:
            token_score = max(token_score, 8.0)
            token_fields.add("doi")
        if record_id and token in record_id:
            token_score = max(token_score, 8.0)
            token_fields.add("record_id")
        if zotero_key and token in zotero_key:
            token_score = max(token_score, 8.0)
            token_fields.add("zotero_key")
        if abstract and token in abstract:
            token_score = max(token_score, 2.0)
            token_fields.add("abstract")
        if snippet and token in snippet:
            token_score = max(token_score, 1.5)
            token_fields.add("snippet")
        if token_score > 0:
            matched_tokens += 1
            score += token_score
            fields.update(token_fields)
    mode = "all_tokens" if tokens and matched_tokens == len(tokens) else "partial_tokens"
    return score, sorted(fields), mode


def _search_result_item(
    doc: dict[str, Any], score: float, matched_fields: list[str], match_mode: str
) -> dict[str, Any]:
    return {
        "record_id": doc["record_id"],
        "title": doc.get("title"),
        "authors": list(doc.get("authors") or []),
        "year": doc.get("year"),
        "venue": doc.get("venue"),
        "doi": doc.get("doi"),
        "source_kind": doc["source_kind"],
        "source_path": doc["source_path"],
        "source_tier": doc["source_tier"],
        "source_tier_label": doc["source_tier_label"],
        "evidence_type": doc.get("evidence_type"),
        "evidence_level": doc.get("evidence_level"),
        "verification_status": doc.get("verification_status"),
        "status": doc.get("status"),
        "fulltext_available": bool(doc.get("fulltext_available")),
        "topics": list(doc.get("topics") or []),
        "snippet": _truncate(doc.get("snippet"), 240),
        "zotero_key": doc.get("zotero_key"),
        "attachment_key": doc.get("attachment_key"),
        "url": doc.get("url"),
        "score": round(float(score), 4),
        "matched_fields": matched_fields,
        "match_mode": match_mode,
    }


def curated_files_copy(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(f) for f in files]


# ---------------------------------------------------------------------------
# Benchmark parsing helpers
# ---------------------------------------------------------------------------


def _normalize_shindo_row(row: dict[str, Any]) -> dict[str, Any]:
    spacing = _parse_float(row.get("spacing_mm"))
    total = _parse_float(row.get("total_resistance_mohm"))
    ideal = _parse_float(row.get("ideal_reference_mohm"))
    total_minus_ideal = _parse_float(row.get("total_minus_ideal_mohm"))
    reported = _parse_float(row.get("additional_resistance_reported_mohm"))
    derived_unc = _parse_float(row.get("derived_uncertainty_mohm"))
    additional_unc = _parse_float(row.get("additional_uncertainty_mohm"))
    is_derived = reported is None
    additional: float | None
    if not is_derived:
        additional = reported
    else:
        if total_minus_ideal is None and total is not None and ideal is not None:
            total_minus_ideal = round(total - ideal, 6)
        additional = total_minus_ideal
    return {
        "placement": _clean_text(row.get("placement")),
        "spacing_mm": spacing,
        "spacing_label": f"d={spacing:g} mm" if spacing is not None else None,
        "prototype": _clean_text(row.get("prototype")),
        "total_resistance_mohm": total,
        "total_uncertainty_mohm": _parse_float(row.get("total_uncertainty_mohm")),
        "total_value_origin": _clean_text(row.get("total_value_origin")),
        "additional_resistance_mohm": additional,
        "additional_uncertainty_mohm": additional_unc if not is_derived else derived_unc,
        "additional_reported_mohm": reported,
        "additional_is_derived_estimate": is_derived,
        "additional_origin": (
            "DERIVED_ESTIMATE_TOTAL_MINUS_IDEAL_502_MOHM"
            if is_derived
            else "REPORTED_FIG15_ADDITIONAL_INCREASE"
        ),
        "additional_status_raw": _clean_text(row.get("additional_status")),
        "additional_source": _clean_text(row.get("additional_source")),
        "ideal_reference_mohm": ideal,
        "total_minus_ideal_mohm": total_minus_ideal,
        "derived_uncertainty_mohm": derived_unc,
        "note": _clean_text(row.get("note")),
    }


def _find_fact(
    facts: list[dict[str, Any]],
    *,
    quantity_eq: str | None = None,
    quantity_contains: str | None = None,
) -> dict[str, Any] | None:
    for fact in facts:
        quantity = _clean_str(fact.get("quantity")).casefold()
        if quantity_eq is not None and quantity == quantity_eq.casefold():
            return fact
        if quantity_contains is not None and quantity_contains.casefold() in quantity:
            return fact
    return None


def _fact_ref(fact: dict[str, Any] | None) -> dict[str, Any]:
    if not fact:
        return {}
    return {
        "fact_id": fact.get("fact_id"),
        "pdf_page": fact.get("pdf_page"),
        "figure_table": _clean_text(fact.get("figure_table")),
        "section": _clean_text(fact.get("section")),
        "evidence_type": _clean_text(fact.get("evidence_type")),
        "unit": _clean_text(fact.get("unit")),
        "quote_or_observation": _truncate(_clean_str(fact.get("quote_or_observation") or fact.get("notes")), 260),
    }


def _parse_prakash_facts(facts: list[dict[str, Any]]) -> dict[str, Any]:
    parsed: dict[str, Any] = {}
    meta: dict[str, dict[str, Any]] = {}

    def grab(key: str, fact: dict[str, Any] | None) -> None:
        if fact is not None:
            meta[key] = _fact_ref(fact)

    fact = _find_fact(facts, quantity_eq="input voltage")
    parsed["input_voltage_v"] = _parse_float(fact.get("value")) if fact else None
    grab("input_voltage", fact)
    fact = _find_fact(facts, quantity_eq="output voltage")
    parsed["output_voltage_v"] = _parse_float(fact.get("value")) if fact else None
    grab("output_voltage", fact)
    fact = _find_fact(facts, quantity_eq="rated power")
    parsed["rated_power_kw"] = _parse_float(fact.get("value")) if fact else None
    grab("rated_power", fact)
    fact = _find_fact(facts, quantity_contains="switching frequency")
    parsed["frequency_khz"] = _parse_float(fact.get("value")) if fact else None
    grab("frequency", fact)
    fact = _find_fact(facts, quantity_eq="core material")
    parsed["core_material"] = _clean_text(fact.get("value")) if fact else None
    grab("core_material", fact)
    fact = _find_fact(facts, quantity_eq="power density")
    parsed["power_density_w_per_in3"] = _parse_float(fact.get("value")) if fact else None
    grab("power_density", fact)
    fact = _find_fact(facts, quantity_eq="prototype dimensions")
    parsed["prototype_dimensions_mm"] = _clean_text(fact.get("value")) if fact else None
    grab("prototype_dimensions", fact)
    fact = _find_fact(facts, quantity_eq="primary device")
    parsed["primary_device"] = _clean_text(fact.get("value")) if fact else None
    fact = _find_fact(facts, quantity_eq="sr device")
    parsed["sr_device"] = _clean_text(fact.get("value")) if fact else None

    fact = _find_fact(facts, quantity_eq="Lm choice")
    parsed["lm_design_choice_uH"] = _parse_float(fact.get("value")) if fact else None
    grab("lm_design", fact)
    fact = _find_fact(facts, quantity_eq="measured Lm per transformer")
    parsed["lm_measured_uH"] = _parse_float(fact.get("value")) if fact else None
    grab("lm_measured", fact)
    fact = _find_fact(facts, quantity_eq="measured Lr per transformer")
    parsed["lr_body_text_nH"] = _parse_float(fact.get("value")) if fact else None
    grab("lr_body", fact)
    fact = _find_fact(facts, quantity_eq="Lm/Lr (each transformer)")
    lr_table = None
    lm_table = None
    if fact is not None:
        match = _IS1_RE.search(_clean_str(fact.get("value")))
        if match:
            lm_table = _parse_float(match.group(1))
            lr_table = _parse_float(match.group(2))
    parsed["lr_table_nH"] = lr_table
    parsed["lm_table_uH"] = lm_table
    grab("lr_table", fact)
    fact = _find_fact(facts, quantity_contains="inductance ratio")
    parsed["stated_ln_approx"] = _parse_float(fact.get("value")) if fact else None
    grab("stated_ln", fact)
    fact = _find_fact(facts, quantity_contains="8-layer order")
    parsed["winding_stackup"] = _clean_text(fact.get("value")) if fact else None
    fact = _find_fact(facts, quantity_contains="air-gap location")
    parsed["air_gap_location"] = _clean_text(fact.get("value")) if fact else None
    fact = _find_fact(facts, quantity_contains="final core geometry")
    parsed["core_geometry_parameters"] = _clean_text(fact.get("value")) if fact else None
    fact = _find_fact(facts, quantity_contains="loss breakdown")
    parsed["loss_breakdown"] = _clean_text(fact.get("value")) if fact else None

    currents: dict[str, float | None] = {}
    for label in ("iS1", "iS2", "iS3", "iS4"):
        fact = _find_fact(facts, quantity_eq=label)
        currents[label.replace("iS", "S")] = _parse_float(fact.get("value")) if fact else None
        if label == "iS1":
            grab("layer_currents", fact)
    parsed["layer_currents_a"] = currents

    fact = _find_fact(facts, quantity_contains="secondary winding loss")
    parsed["secondary_winding_loss_w"] = _parse_float(fact.get("value")) if fact else None
    grab("secondary_loss", fact)
    fact = _find_fact(facts, quantity_contains="termination loss")
    parsed["sr_termination_loss_w"] = _parse_float(fact.get("value")) if fact else None
    parsed["sr_termination_approx"] = bool(
        fact is not None and ("~" in _clean_str(fact.get("value")) or "approx" in _clean_str(fact.get("value")).lower() or "approximately" in _clean_str(fact.get("value")).lower())
    )
    grab("termination_loss", fact)
    fact = _find_fact(facts, quantity_eq="peak efficiency")
    parsed["peak_efficiency_pct"] = _parse_float(fact.get("value")) if fact else None
    grab("efficiency", fact)
    fact = _find_fact(facts, quantity_contains="full-load efficiency")
    parsed["full_load_efficiency_pct"] = _parse_float(fact.get("value")) if fact else None
    if "efficiency" not in meta and fact is not None:
        grab("efficiency", fact)

    absences = []
    for fact in facts:
        if _clean_str(fact.get("topic")).casefold() == "absence":
            absences.append(
                {
                    "fact_id": fact.get("fact_id"),
                    "quantity": _clean_text(fact.get("quantity")),
                    "value": _clean_text(fact.get("value")),
                    "evidence_type": _clean_text(fact.get("evidence_type")),
                    "notes": _clean_text(fact.get("notes")),
                }
            )
    parsed["absences"] = absences
    parsed["_meta"] = meta
    parsed["_has_any"] = True
    return parsed


def _parse_difference_csv(rows: list[dict[str, str]]) -> dict[str, Any]:
    parsed: dict[str, Any] = {"_meta": {}, "_has_any": True, "absences": []}
    for row in rows:
        quantity = _clean_str(row.get("quantity"))
        paper = _clean_str(row.get("paper"))
        kind = _clean_str(row.get("kind"))
        q_low = quantity.casefold()
        k_low = kind.casefold()
        if q_low == "lm":
            if "design" in k_low or "trade-off" in k_low:
                parsed["lm_design_choice_uH"] = _parse_float(paper)
            elif "measurement" in k_low:
                parsed["lm_measured_uH"] = _parse_float(paper)
        elif q_low == "lr":
            if "85" in paper:
                parsed["lr_body_text_nH"] = _parse_float(paper)
            if "70" in paper:
                parsed["lr_table_nH"] = _parse_float(paper)
        elif q_low == "s1..s4":
            parts = [p for p in re.split(r"[/\s]+", paper) if p]
            values = [_parse_float(p) for p in parts[:4]]
            if len(values) == 4 and all(v is not None for v in values):
                parsed["layer_currents_a"] = dict(zip(("S1", "S2", "S3", "S4"), values))
        elif "secondary loss" in q_low:
            parsed["secondary_winding_loss_w"] = _parse_float(paper)
        elif "termination loss" in q_low:
            parsed["sr_termination_loss_w"] = _parse_float(paper)
            parsed["sr_termination_approx"] = "approx" in paper.casefold() or "~" in paper
        elif q_low == "efficiency":
            match = re.search(r"([\d.]+)\s*%\s*peak", paper, re.IGNORECASE)
            if match:
                parsed["peak_efficiency_pct"] = _parse_float(match.group(1))
            match = re.search(r"([\d.]+)\s*%\s*full load", paper, re.IGNORECASE)
            if match:
                parsed["full_load_efficiency_pct"] = _parse_float(match.group(1))
    parsed["_meta"] = {}
    parsed["absences"] = [
        {
            "quantity": "T19 artifacts missing; qualitative absences from local known gaps only",
            "value": "not reported",
            "evidence_type": "absence",
        }
    ]
    return parsed


def _parse_prakash_fallback_curated(loaded: dict[str, Any]) -> dict[str, Any]:
    parsed: dict[str, Any] = {"_meta": {}, "absences": [], "_has_any": False}
    for item in loaded["curated_records"]:
        row = item["row"]
        zk = _clean_str(row.get("zotero_key")).upper()
        doi = _norm_doi(row.get("doi"))
        if zk == PRAKASH_ZOTERO_KEY or doi == _norm_doi(PRAKASH_DOI):
            value = _parse_float(row.get("value"))
            topic = _clean_str(row.get("topic"))
            if value is not None and "winding_loss" in topic:
                parsed["secondary_winding_loss_w"] = value
                parsed["_has_any"] = True
    return parsed


_FALLBACK_PRAKASH_MISSING_ITEMS = {
    "winding_geometry": [
        "per-layer copper thickness, trace width, turn length, stack coordinates (not reported)",
    ],
    "via_sr_pad_return_copper": [
        "via array, SR pad and return copper dimensions (not reported)",
    ],
    "core_and_gap": [
        "complete core drawing and air-gap length/shape; only r=5 mm, a=13 mm, c=6.9 mm and mid-plane gap location are given",
    ],
    "materials": [
        "DMR59 complex permeability / loss curves / Bsat / Steinmetz parameters (not reported)",
    ],
    "excitation_and_simulation": [
        "loss-simulation waveform, harmonics, DC bias, solver/mesh/boundary settings (not reported)",
    ],
    "measurement": [
        "Lm/Lr measurement setup, layer-current convention and 25-to-13 uH reconciliation (not reported)",
    ],
}


# ---------------------------------------------------------------------------
# curate_query_plan domain knowledge (offline planning only)
# ---------------------------------------------------------------------------

_QUERY_PLAN_DOMAINS: list[dict[str, Any]] = [
    {
        "key": "high_frequency_planar_transformer",
        "label_zh": "高频平面变压器",
        "aliases": [
            "高频平面变压器",
            "平面变压器",
            "planar transformer",
            "high-frequency planar",
            "high frequency planar",
            "hf planar",
        ],
        "keywords": [
            "planar transformer",
            "high frequency",
            "MHz",
            "matrix transformer",
            "PCB winding",
            "planar magnetics",
            "高频平面变压器",
            "平面变压器",
        ],
        "suggested_authors": [
            "Ziwei Ouyang",
            "Pranav Raj Prakash",
            "Qiang Li",
            "Charles R. Sullivan",
            "David J. Perreault",
            "Minjie Chen",
            "Kazuhiro Umetani",
        ],
        "extraction_focus": [
            "switching frequency",
            "turns ratio",
            "winding layer stackup",
            "core material and geometry",
            "measured efficiency",
            "loss breakdown",
            "thermal boundary conditions",
        ],
        "local_filter_example": {
            "evidence_type": ["PAPER_EXPERIMENT", "PAPER_SIMULATION"],
            "source_kind": ["curated_benchmark", "catalog", "literature_extraction"],
        },
        "queries": ["planar transformer high frequency", "planar matrix transformer LLC", "高频平面变压器 损耗"],
    },
    {
        "key": "pcb_winding",
        "label_zh": "PCB绕组",
        "aliases": ["pcb绕组", "pcb winding", "pcb windings", "pcb 绕组", "绕组", "winding"],
        "keywords": [
            "PCB winding",
            "planar winding",
            "interleaved winding",
            "layer connection",
            "series parallel",
            "current sharing",
            "PCB绕组",
            "平面绕组",
        ],
        "suggested_authors": [
            "Ziwei Ouyang",
            "Charles R. Sullivan",
            "David J. Perreault",
            "Minjie Chen",
            "Pranav Raj Prakash",
            "Qiang Li",
        ],
        "extraction_focus": [
            "number of layers",
            "layer sequence / interleaving",
            "series / parallel connection",
            "copper thickness / width / turn length",
            "frequency and excitation waveform",
            "AC resistance / loss value",
        ],
        "local_filter_example": {
            "evidence_type": ["PAPER_EXPERIMENT", "PAPER_SIMULATION"],
            "source_kind": ["curated_benchmark", "catalog"],
        },
        "queries": ["PCB winding planar transformer loss", "interleaved winding current sharing", "PCB绕组 平面变压器"],
    },
    {
        "key": "magnetic_integration",
        "label_zh": "磁集成",
        "aliases": ["磁集成", "matrix transformer", "矩阵变压器", "magnetic integration", "integrated magnetics", "平面矩阵"],
        "keywords": [
            "magnetic integration",
            "matrix transformer",
            "planar matrix",
            "integrated magnetics",
            "PIM",
            "leakage inductance integration",
            "磁集成",
            "矩阵变压器",
        ],
        "suggested_authors": [
            "Ziwei Ouyang",
            "Qiang Li",
            "Pranav Raj Prakash",
            "David J. Perreault",
            "Minjie Chen",
            "Michael A. E. Andersen",
        ],
        "extraction_focus": [
            "core topology and number of legs",
            "winding arrangement per core leg",
            "magnetizing / leakage inductance",
            "termination and via arrangement",
            "power level and efficiency",
        ],
        "local_filter_example": {
            "evidence_type": ["PAPER_EXPERIMENT", "PAPER_SIMULATION"],
            "source_kind": ["curated_benchmark", "catalog", "engineering_knowledge"],
        },
        "queries": ["planar matrix transformer integration", "magnetic integration LLC", "磁集成 平面变压器"],
    },
    {
        "key": "pcb_via",
        "label_zh": "PCB过孔",
        "aliases": ["pcb过孔", "过孔", "via", "vias", "via array", "via placement", "过孔阵列"],
        "keywords": [
            "via",
            "via array",
            "via placement",
            "PCB via",
            "via resistance",
            "via current crowding",
            "via thermal",
            "过孔",
            "过孔阵列",
        ],
        "suggested_authors": [
            "Kazuhiro Umetani",
            "Haruki Shindo",
            "David J. Perreault",
            "Ziwei Ouyang",
            "Pranav Raj Prakash",
        ],
        "extraction_focus": [
            "via count / placement",
            "drill and finished diameter / plating",
            "pitch / pad / antipad",
            "PCB stackup / layer count",
            "frequency and current",
            "measured or simulated resistance / loss / temperature",
        ],
        "local_filter_example": {
            "evidence_type": [
                "PAPER_EXPERIMENT",
                "PAPER_SIMULATION",
                "ENGINEERING_TECHNICAL_GUIDE_CALCULATION",
                "PAPER_ANALYTICAL_MODEL",
            ],
            "source_kind": ["curated_benchmark", "catalog", "benchmark_artifact"],
        },
        "queries": ["via placement planar transformer", "via array resistance current crowding", "PCB过孔 电阻 温升"],
    },
    {
        "key": "termination_loss",
        "label_zh": "端接损耗",
        "aliases": ["端接损耗", "端接", "termination loss", "termination", "terminations", "synchronous rectifier termination"],
        "keywords": [
            "termination loss",
            "termination",
            "SR termination",
            "pad",
            "return copper",
            "via transition",
            "output capacitor loop",
            "端接损耗",
            "同步整流端接",
        ],
        "suggested_authors": [
            "Pranav Raj Prakash",
            "Qiang Li",
            "David J. Perreault",
            "Ziwei Ouyang",
            "Mike K. Ranjram",
        ],
        "extraction_focus": [
            "termination geometry / routing",
            "via and pad dimensions",
            "return copper path",
            "frequency, current and temperature",
            "termination loss value and scope (per transformer vs whole converter)",
            "simulation vs measurement evidence",
        ],
        "local_filter_example": {
            "evidence_type": ["PAPER_SIMULATION", "PAPER_EXPERIMENT"],
            "source_kind": ["curated_benchmark", "catalog", "benchmark_artifact"],
        },
        "queries": ["planar transformer termination loss", "SR termination via loss", "平面变压器 端接损耗"],
    },
    {
        "key": "core_loss",
        "label_zh": "磁芯损耗",
        "aliases": ["磁芯损耗", "core loss", "core losses", "ferrite loss", "steinmetz", "igse", "磁损"],
        "keywords": [
            "core loss",
            "Steinmetz",
            "iGSE",
            "ferrite",
            "Mn-Zn",
            "core material",
            "B-H loop",
            "磁芯损耗",
            "磁芯材料",
        ],
        "suggested_authors": [
            "Charles R. Sullivan",
            "Ziwei Ouyang",
            "David J. Perreault",
            "Minjie Chen",
        ],
        "extraction_focus": [
            "core material / vendor / batch",
            "frequency, flux density, temperature, DC bias",
            "waveform shape (sinusoidal vs rectangular)",
            "Steinmetz / iGSE coefficients or measured curves",
            "measurement method and uncertainty",
        ],
        "local_filter_example": {
            "evidence_type": [
                "PAPER_EXPERIMENT",
                "PAPER_SIMULATION",
                "ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT",
                "ENGINEERING_PRESENTATION",
            ],
            "source_kind": ["curated_benchmark", "catalog", "engineering_knowledge"],
        },
        "queries": ["planar transformer core loss", "ferrite Steinmetz iGSE high frequency", "磁芯损耗 平面变压器"],
    },
    {
        "key": "high_frequency_copper_loss",
        "label_zh": "高频铜损",
        "aliases": [
            "高频铜损",
            "铜损",
            "copper loss",
            "copper losses",
            "ac resistance",
            "winding loss",
            "eddy current",
            "proximity effect",
            "dowell",
        ],
        "keywords": [
            "AC resistance",
            "winding loss",
            "copper loss",
            "eddy current",
            "proximity effect",
            "skin effect",
            "Dowell",
            "F_R",
            "高频铜损",
            "交流电阻",
        ],
        "suggested_authors": [
            "Charles R. Sullivan",
            "Ziwei Ouyang",
            "David J. Perreault",
            "Minjie Chen",
            "Qiang Li",
        ],
        "extraction_focus": [
            "frequency / waveform / harmonics",
            "foil thickness / width / layers",
            "interleaving and field distribution",
            "AC resistance or F_R / R_ac/R_dc",
            "loss value and scope",
            "analytic / FEA / measurement method",
        ],
        "local_filter_example": {
            "evidence_type": ["PAPER_EXPERIMENT", "PAPER_SIMULATION", "THEORY"],
            "source_kind": ["curated_benchmark", "catalog", "engineering_knowledge", "literature_extraction"],
        },
        "queries": ["planar winding AC resistance high frequency", "Dowell foil winding loss", "高频铜损 交流电阻 平面绕组"],
    },
    {
        "key": "llc",
        "label_zh": "LLC谐振变换器",
        "aliases": ["llc", "llc converter", "llc resonant", "谐振变换器", "resonant converter"],
        "keywords": [
            "LLC",
            "resonant converter",
            "Lm",
            "Lr",
            "magnetizing inductance",
            "leakage inductance",
            "matrix transformer",
            "LLC谐振",
        ],
        "suggested_authors": [
            "Pranav Raj Prakash",
            "Qiang Li",
            "Ziwei Ouyang",
            "Qiang Li",
            "Michael A. E. Andersen",
            "Mingxiao Li",
        ],
        "extraction_focus": [
            "input / output voltage and rated power",
            "switching frequency",
            "Lm / Lr values and measurement or design scope",
            "resonant tank and rectifier topology",
            "measured efficiency and loss breakdown",
            "operating temperature",
        ],
        "local_filter_example": {
            "evidence_type": ["PAPER_EXPERIMENT", "PAPER_SIMULATION"],
            "source_kind": ["curated_benchmark", "catalog", "benchmark_artifact"],
        },
        "queries": ["LLC converter planar matrix transformer", "LLC resonant converter data center 800V", "LLC 平面变压器 谐振"],
    },
    {
        "key": "aidc",
        "label_zh": "AIDC/数据中心电源",
        "aliases": ["aidc", "ai data center", "data center", "datacenter", "数据中心", "800v", "800 v", "±400v"],
        "keywords": [
            "AIDC",
            "data center",
            "800 V",
            "±400 V",
            "HVDC",
            "GPU power delivery",
            "high power density",
            "AIDC供电",
            "数据中心",
        ],
        "suggested_authors": [
            "Pranav Raj Prakash",
            "Qiang Li",
            "Ziwei Ouyang",
            "Minjie Chen",
            "Pinhe Wang",
            "Bima Nugraha Sanusi",
        ],
        "extraction_focus": [
            "bus voltage and conversion ratio",
            "rated power and power density",
            "thermal management / cooling",
            "efficiency at peak and full load",
            "hold-up / matrix / 3D interconnect architecture",
            "prototype dimensions",
        ],
        "local_filter_example": {
            "evidence_type": ["PAPER_EXPERIMENT", "PAPER_SIMULATION"],
            "source_kind": ["curated_benchmark", "catalog", "benchmark_artifact"],
        },
        "queries": ["AIDC 800V 50V LLC converter", "data center power delivery planar transformer", "数据中心 800V 平面变压器"],
    },
    {
        "key": "ai_magnetic_optimization",
        "label_zh": "AI磁元件优化",
        "aliases": [
            "ai磁元件优化",
            "ai磁元件",
            "磁元件优化",
            "ai magnetic",
            "machine learning magnetics",
            "surrogate",
            "neural network magnetics",
            "optimization",
            "ml surrogate",
        ],
        "keywords": [
            "machine learning",
            "neural network",
            "surrogate model",
            "design optimization",
            "Bayesian optimization",
            "MagNet Challenge",
            "data-driven magnetics",
            "AI磁元件优化",
            "代理模型",
        ],
        "suggested_authors": [
            "Minjie Chen",
            "Charles R. Sullivan",
            "Ziwei Ouyang",
            "David J. Perreault",
        ],
        "extraction_focus": [
            "model type and input/output features",
            "training / validation / test split and leakage control",
            "dataset size and data source / tier (L0-L4)",
            "optimization objective and constraints",
            "accuracy metric and out-of-domain behavior",
            "reproducibility artifacts and code availability",
        ],
        "local_filter_example": {
            "evidence_type": ["PAPER_SIMULATION", "PAPER_EXPERIMENT", "REVIEW", "THEORY"],
            "source_kind": ["catalog", "literature_extraction", "engineering_knowledge"],
        },
        "queries": ["machine learning magnetics surrogate", "MagNet challenge data-driven power magnetics", "AI 磁元件 优化"],
    },
]

_EXTERNAL_DATABASES = [
    {"name": "IEEE Xplore", "access": "subscription / institutional", "status": "NOT_QUERIED"},
    {"name": "OpenAlex", "access": "public API (requires explicit authorization to call)", "status": "NOT_QUERIED"},
    {"name": "Crossref", "access": "public API (requires explicit authorization to call)", "status": "NOT_QUERIED"},
    {"name": "Semantic Scholar", "access": "public API (requires explicit authorization to call)", "status": "NOT_QUERIED"},
    {"name": "CNKI", "access": "subscription / institutional (Chinese literature)", "status": "NOT_QUERIED"},
]


def _build_query_plan(topic_text: str) -> dict[str, Any]:
    normalized = topic_text.casefold()
    matched: list[dict[str, Any]] = []
    if normalized:
        for domain in _QUERY_PLAN_DOMAINS:
            for alias in domain["aliases"]:
                alias_l = alias.casefold()
                if alias_l and (alias_l in normalized or normalized in alias_l):
                    matched.append(domain)
                    break
    primary = matched[0] if matched else None
    if primary is None:
        keywords = [topic_text] if topic_text else []
        suggested_authors = list(PRIORITY_AUTHORS[:5])
        queries = [topic_text] if topic_text else []
        extraction_focus = [
            "bibliographic metadata",
            "operating conditions",
            "geometry / material",
            "measured or simulated quantity with units",
            "evidence type and limitations",
        ]
        local_filter_example = {
            "evidence_type": ["PAPER_EXPERIMENT", "PAPER_SIMULATION"],
            "source_kind": ["catalog", "curated_benchmark", "literature_extraction"],
        }
        matched_keys = []
        label = topic_text or "generic"
    else:
        keywords = []
        suggested_authors = []
        queries = []
        extraction_focus = []
        for domain in matched:
            for kw in domain["keywords"]:
                if kw not in keywords:
                    keywords.append(kw)
            for author in domain["suggested_authors"]:
                if author not in suggested_authors:
                    suggested_authors.append(author)
            for query in domain["queries"]:
                if query not in queries:
                    queries.append(query)
            for focus in domain["extraction_focus"]:
                if focus not in extraction_focus:
                    extraction_focus.append(focus)
        local_filter_example = primary["local_filter_example"]
        matched_keys = [d["key"] for d in matched]
        label = primary["label_zh"]

    external_queries = []
    for query in queries[:6]:
        external_queries.append(
            {
                "query": query,
                "databases": ["IEEE Xplore", "OpenAlex", "Crossref", "CNKI"],
                "notes": "Plan only; not executed. Execute only after explicit authorization.",
            }
        )

    return {
        "ok": True,
        "schema_version": "query_plan.v1",
        "topic": topic_text,
        "matched_domain": primary["key"] if primary else "generic",
        "matched_domains": [d["key"] for d in matched] if matched else ["generic"],
        "label_zh": label,
        "status": "PLAN_ONLY_NOT_EXECUTED",
        "plan_only": True,
        "executed": False,
        "network_used": False,
        "external_queries_executed": 0,
        "notice": (
            "Offline retrieval plan only: no external database was queried, no network call was made, "
            "and no search results are claimed. External retrieval requires explicit authorization."
        ),
        "local_search_plan": {
            "keywords": keywords,
            "example_queries": queries[:6],
            "suggested_authors": suggested_authors,
            "local_source_kinds": [
                "catalog",
                "curated_benchmark",
                "literature_extraction",
                "engineering_knowledge",
                "benchmark_artifact",
                "oa_benchmark_snippet",
                "external_benchmark",
            ],
            "local_files": [
                CATALOG_REL,
                "datasets/literature/curated_benchmark_points_v*.jsonl",
                "datasets/literature/oa_*extracts_v*.jsonl",
                "datasets/literature/zotero_numeric_extracts_v013.jsonl",
                "datasets/literature/openalex_planar_records_v013.jsonl",
                ENG_KNOWLEDGE_REL,
                LIT_EXTRACTIONS_REL,
            ],
            "example_filters": local_filter_example,
            "how_to_run": (
                "Call search_literature(query, filters) with the keywords/example filters above; "
                "all hits are local and carry source_kind, evidence_type, verification_status and source_path."
            ),
        },
        "external_retrieval_plan": {
            "requires_authorization": True,
            "databases": [
                {**db, "planned_query": (queries[0] if queries else topic_text)} for db in _EXTERNAL_DATABASES
            ],
            "query_strings": queries[:6],
            "planned_queries": external_queries,
            "fulltext_policy": (
                "Metadata/snippets only unless license and explicit authorization permit; "
                "never copy fulltext PDFs into the repository; record DOI, page and license for every claim."
            ),
        },
        "evidence_extraction_template": {
            "fields": [
                {"field": "citation.title", "description": "Exact paper title"},
                {"field": "citation.authors", "description": "Full author list"},
                {"field": "citation.year", "description": "Publication year"},
                {"field": "citation.venue", "description": "Journal / conference / report"},
                {"field": "citation.doi", "description": "DOI (normalized, verified)"},
                {"field": "source.page_or_figure", "description": "PDF page / proceedings page / figure / table"},
                {"field": "evidence_type", "description": "PAPER_EXPERIMENT / PAPER_SIMULATION / THEORY / MANUFACTURER_CONFIRMED / ..."},
                {"field": "operating_conditions", "description": "Frequency, voltages, currents, temperature, atmosphere"},
                {"field": "geometry_material", "description": "Core, winding, PCB stackup, via / termination dimensions, material data"},
                {"field": "quantity", "description": "Measured / simulated / derived quantity name"},
                {"field": "value_unit", "description": "Value with explicit unit and scope (per transformer vs whole converter)"},
                {"field": "quote", "description": "Short source quote (<=300 chars) supporting the value"},
                {"field": "limitations", "description": "Missing details, source conflicts, comparability caveats"},
                {"field": "license", "description": "License / access terms"},
                {"field": "verification_status", "description": "VERIFIED_PAGE vs UNVERIFIED_SNIPPET, reproduction status"},
                {"field": "retrieved_at", "description": "Retrieval timestamp and database"},
            ],
            "domain_specific_focus": extraction_focus,
            "required_provenance": [
                "doi",
                "page_or_figure",
                "evidence_type",
                "short_quote",
                "license",
                "retrieved_at",
                "verification_status",
                "reproduction_status",
            ],
            "verification_checks": [
                "Cross-check units and per-transformer vs whole-converter scope.",
                "Check internal arithmetic / consistency and flag unresolved source conflicts.",
                "Record missing inputs needed for reproduction; do not fill them with assumptions.",
                "Keep curated/verified facts separate from unverified snippets and external references.",
                "Never promote a single paper's result into a universal design rule.",
            ],
        },
        "limitations": [
            "Plan only: no external database was queried and no results are claimed.",
            "Suggested authors are local/priority suggestions, not a claim of complete coverage.",
            "External databases require network access and explicit authorization; fulltext download requires license review.",
        ],
        "hardware_status": HARDWARE_STATUS,
    }


# ---------------------------------------------------------------------------
# Bibliography export helpers
# ---------------------------------------------------------------------------


def _bibliography_entries(results: Any) -> list[dict[str, Any]]:
    if isinstance(results, dict):
        raw_items = results.get("results")
        if not isinstance(raw_items, list):
            raise ValueError("results dict must contain a 'results' list")
    elif isinstance(results, (list, tuple)):
        raw_items = list(results)
    else:
        raise ValueError("results must be a search result dict or a list of result items")

    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        record_id = _clean_text(item.get("record_id")) or ""
        title = _clean_text(item.get("title")) or ""
        if not record_id and not title:
            continue
        dedupe_key = record_id or title.casefold()
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        entry = {
            "record_id": record_id or None,
            "title": title or None,
            "authors": _as_str_list(item.get("authors"), authors=True),
            "year": _year_int(item.get("year")),
            "venue": _clean_text(item.get("venue")),
            "doi": _clean_text(item.get("doi")),
            "source_kind": _clean_text(item.get("source_kind")),
            "source_path": _clean_text(item.get("source_path")),
            "evidence_type": _clean_text(item.get("evidence_type")),
            "verification_status": _clean_text(item.get("verification_status")),
            "status": _clean_text(item.get("status")),
            "url": _clean_text(item.get("url")),
            "zotero_key": _clean_text(item.get("zotero_key")),
        }
        entries.append(entry)
    return entries


def _bibtex_escape(text: str) -> str:
    return text.replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def _to_bibtex(entries: list[dict[str, Any]]) -> str:
    blocks: list[str] = []
    used_keys: dict[str, int] = {}
    for idx, entry in enumerate(entries, 1):
        authors = entry.get("authors") or []
        first_author = authors[0] if authors else "unknown"
        surname = re.sub(r"[^A-Za-z0-9]", "", first_author.split()[-1]) if first_author.split() else "unknown"
        year = entry.get("year") or "nd"
        base_key = f"{surname or 'ref'}{year}_{idx}"
        key = base_key
        count = used_keys.get(base_key, 0)
        if count:
            key = f"{base_key}_{count + 1}"
        used_keys[base_key] = count + 1
        fields = [
            ("author", " and ".join(authors)),
            ("title", entry.get("title") or ""),
            ("journal", entry.get("venue") or ""),
            ("year", str(entry.get("year") or "")),
            ("doi", entry.get("doi") or ""),
            ("note", " | ".join(
                x
                for x in (
                    entry.get("source_kind"),
                    entry.get("evidence_type"),
                    entry.get("verification_status") or entry.get("status"),
                )
                if x
            )),
        ]
        lines = [f"@misc{{{key},"]
        for name, value in fields:
            if value:
                lines.append(f"  {name} = {{{_bibtex_escape(str(value))}}},")
        lines.append("}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


# ---------------------------------------------------------------------------
# Module-level facade (stable API)
# ---------------------------------------------------------------------------

_DEFAULT_HUB: LiteratureHub | None = None
_DEFAULT_SIGNATURE: tuple[Any, ...] | None = None


def _get_default_hub() -> LiteratureHub:
    global _DEFAULT_HUB, _DEFAULT_SIGNATURE
    hub = LiteratureHub(PROJECT_ROOT)
    signature = hub._signature()
    if _DEFAULT_HUB is None or signature != _DEFAULT_SIGNATURE:
        _DEFAULT_HUB = hub
        _DEFAULT_SIGNATURE = signature
    return _DEFAULT_HUB


def library_stats() -> dict[str, Any]:
    """Return read-only local literature/knowledge counts, evidence hierarchy and known gaps."""
    return _get_default_hub().library_stats()


def search_literature(query: str, filters: dict[str, Any] | None = None) -> dict[str, Any]:
    """Search local catalog + curated/OA/knowledge records + benchmarks (no network)."""
    return _get_default_hub().search_literature(query, filters)


def list_authors(top: int = 20) -> dict[str, Any]:
    """Aggregate authors from local catalog/curated/benchmark records."""
    return _get_default_hub().list_authors(top)


def author_profile(name: str) -> dict[str, Any]:
    """Return local author profile; missing authors return count=0 with a coverage note."""
    return _get_default_hub().author_profile(name)


def get_paper(record_id_or_doi: str) -> dict[str, Any]:
    """Look up a paper/benchmark point by record_id, Zotero key or DOI (read-only)."""
    return _get_default_hub().get_paper(record_id_or_doi)


def get_benchmark_pack() -> dict[str, Any]:
    """Return Shindo 2025 4x2 and Prakash 2026 6 kW benchmark facts with explicit scope qualifiers."""
    return _get_default_hub().get_benchmark_pack()


def curate_query_plan(topic: str) -> dict[str, Any]:
    """Return an offline retrieval plan (keywords/authors/databases/extraction template); never queries."""
    return _get_default_hub().curate_query_plan(topic)


def export_bibliography(results: Any, path: str | os.PathLike[str]) -> dict[str, Any]:
    """Export compact metadata-only JSONL/BibTeX to artifacts/v1_studio or a temp directory."""
    return _get_default_hub().export_bibliography(results, path)


__all__ = [
    "HARDWARE_STATUS",
    "LiteratureHub",
    "author_profile",
    "curate_query_plan",
    "export_bibliography",
    "get_benchmark_pack",
    "get_paper",
    "library_stats",
    "list_authors",
    "search_literature",
]
