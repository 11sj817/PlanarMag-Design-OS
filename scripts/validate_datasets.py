#!/usr/bin/env python
"""Validate new datasets under ``datasets/`` before commit or reproduction.

The checker is deliberately standalone (standard library only) so it can run
in CI, in a clean checkout and in temporary test roots before the package is
installed.  It never modifies the files it inspects: the only write is the
JSON report at ``--output`` (written atomically).

Contract (full text in datasets/SCHEMA.md):

* Files: ``*.jsonl`` (one JSON object per non-empty line) and ``*.json``
  (single record object, array of record objects, or a wrapper object with a
  record array under ``records``/``items``/``entries``/``rows``/``results``/
  ``literature``/``papers``/``documents``/``samples``/``data``).  Markdown
  documentation (README.md, SCHEMA.md, ...) and empty directories are skipped.
* Strict JSON: ``NaN``/``Infinity``/``-Infinity`` constants, non-finite
  numbers (e.g. ``1e999``) and the exact string tokens ``"NaN"``/``"inf"`` are
  failures.
* Provenance (FAIL when missing):
    - external records (default): one non-empty ``source_url`` / ``source_doi``
      / ``doi`` / ``url`` (loose URL aliases such as ``landing_page_url``,
      ``oa_url``, ``openalex_id``, ``api_endpoint``, ``repository_url`` are
      accepted) *and* one of
      ``retrieved_at`` / ``generated_at`` / ``recorded_at`` (loose aliases
      such as ``created_at``/``accessed_at`` are accepted) in ISO-8601 form.
    - local-library records (e.g. Zotero PDF snippets without DOI): a
      ``source_type`` mentioning Zotero/local-library or a local locator field
      (``zotero_key``, ``attachment_key``, ``zotero_db_sha256``, ``pdf_sha256``)
      identifies the source instead of a URL/DOI; a timestamp is still required.
    - synthetic/internal records: mark ``internal: true`` (or ``synthetic``:
      ``true``, ``is_internal``/``is_synthetic``) or set ``source_type`` to an
      internal value such as ``synthetic``/``internal``/``generated``/
      ``computed``/``local_derived``/``analytical``; a timestamp is still
      required.
    - license/usage/source description (``license``, ``usage``, ``terms``,
      ``source_type``, ``source_kind``, ``source_api``, ``compliance``, ...) is
      optional: missing => WARN.
    - provenance may live at top level, under ``provenance``/``source_info``/
      ``metadata``/``source`` objects, or be inherited from a JSON wrapper.
* Absolute local paths: Windows drive/user paths such as ``C:\\Users\\...``
  or ``D:\\Temp\\...``, UNC shares and ``file://`` URIs are a FAIL by default
  (``--abs-path-severity fail|warn|off``).  POSIX user paths such as
  ``/home/<user>`` / ``/Users/<user>`` / ``/root/<user>`` are a WARN by
  default (``--posix-path-severity fail|warn|off``) so quoted upstream
  comments do not fail the dataset unless requested.  ``--path-allow-regex``
  exempts matching values.
* Duplicate record payloads and duplicate DOIs are WARN (listed under
  ``duplicates`` and ``warnings``), never FAIL by themselves.
* PDF files and files above ``--max-file-mb`` (default 5 MiB) are FAIL;
  unsupported non-JSON data files inside datasets/ are WARN.

Exit codes: 0 = VERIFIED (no FAIL), 1 = FAILED (at least one FAIL),
2 = UNVERIFIED (no dataset files or no records).  Warnings do not cause a
non-zero exit code.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = PROJECT_ROOT / "datasets"
DEFAULT_OUTPUT = PROJECT_ROOT / "artifacts" / "validation" / "datasets_validation_v013.json"
DEFAULT_MAX_FILE_MB = 5.0

REPORT_SCHEMA_VERSION = 1
TOOL_NAME = "validate_datasets"
REPORT_TAG = "datasets_validation_v013"

ABS_PATH_SEVERITIES = ("fail", "warn", "off")
DEFAULT_ABS_PATH_SEVERITY = "fail"
DEFAULT_POSIX_PATH_SEVERITY = "warn"
POSIX_USER_PATH_RULE = "posix_user_path"
EXIT_CODES = {"VERIFIED": 0, "FAILED": 1, "UNVERIFIED": 2}

# ---------------------------------------------------------------------------
# Field vocabularies (loose, case-insensitive recognition)
# ---------------------------------------------------------------------------
SOURCE_FIELDS = ("source_url", "source_doi", "doi", "url")
# Loose URL-shaped aliases commonly produced by literature metadata exports
# (OpenAlex landing_page_url/openalex_id, generic *_url fields, API endpoints).
SOURCE_URL_ALIASES = (
    "landing_page_url",
    "oa_url",
    "html_url",
    "pdf_url",
    "fulltext_url",
    "openalex_id",
    "api_endpoint",
    "repository_url",
    "repo_url",
)
ALL_SOURCE_FIELDS = SOURCE_FIELDS + SOURCE_URL_ALIASES
DOI_URL_FIELDS = frozenset(
    ("url", "source_url", "landing_page_url", "oa_url", "html_url", "pdf_url", "fulltext_url")
)
# Local-library records (e.g. Zotero PDF snippets without a DOI) may identify
# their source through a stable local key/hash instead of a URL/DOI.
LOCAL_LOCATOR_FIELDS = (
    "zotero_key",
    "attachment_key",
    "zotero_db_sha256",
    "pdf_sha256",
    "local_locator",
    "source_locator",
)
LOCAL_MARKER_FIELDS = LOCAL_LOCATOR_FIELDS + ("zotero_db", "zotero_storage_dir")
LOCAL_SOURCE_KEYWORDS = (
    "zotero",
    "local_library",
    "local_pdf",
    "local_snippet",
    "local_attachment",
    "local_file",
    "local_locator",
)

# Canonical timestamp fields first, then accepted loose aliases.
TIMESTAMP_FIELDS = (
    "retrieved_at",
    "generated_at",
    "recorded_at",
    "created_at",
    "accessed_at",
    "collected_at",
    "retrieved_on",
    "generated_on",
    "recorded_on",
    "date_retrieved",
    "date_generated",
    "date_recorded",
)

USAGE_FIELDS = (
    "license",
    "license_note",
    "license_name",
    "license_summary",
    "license_info",
    "usage",
    "usage_note",
    "usage_terms",
    "usage_restrictions",
    "terms",
    "terms_of_use",
    "rights",
    "purpose",
    "intended_use",
    "source_type",
    "source_kind",
    "source_database",
    "source_api",
    "data_origin",
    "origin",
    "compliance",
    "copyright",
    "attribution",
)

INTERNAL_BOOL_FIELDS = ("internal", "is_internal", "synthetic", "is_synthetic")
SOURCE_TYPE_FIELDS = ("source_type", "source_kind", "data_origin", "origin")

INTERNAL_SOURCE_TYPES = frozenset(
    {
        "synthetic",
        "synthetic_data",
        "synthetic_curve",
        "internal",
        "internal_data",
        "generated",
        "generated_data",
        "self_generated",
        "selfgenerated",
        "computed",
        "calculated",
        "derived",
        "local",
        "local_derived",
        "local_generated",
        "analytical",
        "analytic",
        "theory",
        "theoretical",
        "simulation_generated",
        "in_house",
        "合成",
        "合成数据",
        "内部",
        "内部数据",
    }
)
INTERNAL_SOURCE_PREFIXES = ("synthetic", "internal", "self_generated", "selfgenerated")

# Dict keys that may wrap provenance metadata inside a record or wrapper.
PROVENANCE_NESTED_KEYS = ("provenance", "source_info", "metadata", "source")

# Wrapper object keys whose list value holds the actual records (priority order).
CONTAINER_KEYS = (
    "records",
    "items",
    "entries",
    "rows",
    "results",
    "cases",
    "literature",
    "papers",
    "documents",
    "samples",
    "data",
)
# "data" is ambiguous (a single record can carry a data array); it is treated as
# a container only when the enclosing object has none of these identity keys.
RECORD_IDENTITY_KEYS = frozenset(
    {
        "record_id",
        "sample_id",
        "entry_id",
        "measurement_id",
        "id",
        "title",
        "name",
        "parameter",
        "authors",
        "doi",
        "source_doi",
    }
)

DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
_DOI_URL_RE = re.compile(r"(?i)^https?://(?:dx\.)?doi\.org/(.+)$")
_DOI_PREFIX_RE = re.compile(r"(?i)^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)")

NON_FINITE_TOKENS = frozenset(
    {
        "nan",
        "+nan",
        "-nan",
        "inf",
        "+inf",
        "-inf",
        "infinity",
        "+infinity",
        "-infinity",
    }
)

SILENT_IGNORED_NAMES = frozenset(
    {".gitkeep", ".gitignore", ".ds_store", "thumbs.db", "desktop.ini"}
)

# ---------------------------------------------------------------------------
# Absolute-path detection rules (applied to decoded JSON string values)
# ---------------------------------------------------------------------------
# Windows drive path: C:\..., D:/..., also catches file:///C:/... via lookbehind.
_DRIVE_PATH_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/](?![\\/])[^\s\"'<>|,;]*")
# UNC path: \\server\share
_UNC_PATH_RE = re.compile(r"(?<![\\A-Za-z0-9])\\\\[A-Za-z0-9._$-]+\\[A-Za-z0-9._$-]+")
# POSIX user home paths: /home/<user>, /Users/<user>, /root/<user>
_POSIX_USER_PATH_RE = re.compile(r"(?<![A-Za-z0-9_./-])/(?:home|Users|root)/[A-Za-z0-9._-]+")
# Any file:// URI (covers file:///home/... and file://server/share)
_FILE_URI_RE = re.compile(r"(?i)\bfile:/{2,3}(?:localhost/)?[^\s\"'<>]+")

_PATH_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("drive_path", _DRIVE_PATH_RE),
    ("unc_path", _UNC_PATH_RE),
    ("posix_user_path", _POSIX_USER_PATH_RE),
    ("file_uri_path", _FILE_URI_RE),
)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _non_empty(value: Any) -> bool:
    """True when a field carries a meaningful value (not None/blank/empty)."""
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) > 0
    return True


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _printable(text: Any) -> str:
    """Return text encodable as UTF-8 (replaces unpaired surrogates)."""
    s = str(text)
    try:
        s.encode("utf-8")
        return s
    except UnicodeEncodeError:
        return s.encode("utf-8", "replace").decode("utf-8")


def _join_path(base: str, key: str) -> str:
    if not base:
        return key
    return f"{base}.{key}"


def _normalize_doi(value: str) -> str:
    s = value.strip()
    s = _DOI_PREFIX_RE.sub("", s)
    return s.strip().lower()


def _normalize_source_type(value: str) -> str:
    return re.sub(r"[\s\-]+", "_", value.strip().lower())


def _is_internal_source_type(value: str) -> bool:
    norm = _normalize_source_type(value)
    return norm in INTERNAL_SOURCE_TYPES or norm.startswith(INTERNAL_SOURCE_PREFIXES)


def _is_local_source_type(value: str) -> bool:
    norm = _normalize_source_type(value)
    return any(keyword in norm for keyword in LOCAL_SOURCE_KEYWORDS)


def _is_non_finite_token(value: str) -> bool:
    return value.strip().lower() in NON_FINITE_TOKENS


def _flag_is_true(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "1", "y"}
    return False


def _valid_timestamp(value: str) -> bool:
    s = value.strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return False
    try:
        datetime.fromisoformat(s.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return False
    return True


def _compile_allow_patterns(patterns: Sequence[str]) -> list[re.Pattern[str]]:
    return [re.compile(p) for p in patterns]


def _root_label(root: Path) -> str:
    """Path label safe to store in repo artifacts (never an absolute path)."""
    try:
        rel = root.resolve().relative_to(PROJECT_ROOT)
        label = rel.as_posix()
        return label if label else "."
    except (ValueError, OSError):
        return root.name or "<root>"


def _display_path(label: str, rel_posix: str) -> str:
    if label in ("", "."):
        return rel_posix
    return f"{label}/{rel_posix}"


# ---------------------------------------------------------------------------
# Path detection / redaction
# ---------------------------------------------------------------------------
def _overlaps(span: tuple[int, int], spans: list[tuple[int, int, str]]) -> bool:
    start, end = span
    return any(not (end <= a or start >= b) for a, b, _ in spans)


def _find_abs_paths(
    text: str, allow_patterns: Sequence[re.Pattern[str]] = ()
) -> list[dict[str, Any]]:
    """Detect absolute local paths in a decoded string, without echoing them."""
    spans: list[tuple[int, int, str]] = []
    for rule, regex in _PATH_RULES:
        for match in regex.finditer(text):
            start, end = match.span()
            if start == end or _overlaps((start, end), spans):
                continue
            matched = match.group(0)
            if allow_patterns and any(
                p.search(text) or p.search(matched) for p in allow_patterns
            ):
                continue
            spans.append((start, end, rule))
    hits: list[dict[str, Any]] = []
    for start, end, rule in sorted(spans):
        matched_low = text[start:end].lower()
        if rule == "drive_path":
            if (
                "\\users\\" in matched_low
                or "/users/" in matched_low
                or "documents and settings" in matched_low
            ):
                rule_name = "windows_user_path"
            else:
                rule_name = "windows_absolute_path"
        else:
            rule_name = rule
        hits.append({"rule": rule_name, "match_length": end - start})
    return hits


def _redact_paths(text: str) -> str:
    """Replace absolute-path-looking substrings with a marker."""
    spans: list[tuple[int, int]] = []
    for _, regex in _PATH_RULES:
        for match in regex.finditer(text):
            spans.append(match.span())
    if not spans:
        return text
    spans.sort()
    merged: list[list[int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    out: list[str] = []
    cursor = 0
    for start, end in merged:
        out.append(text[cursor:start])
        out.append("<redacted-path>")
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


# ---------------------------------------------------------------------------
# Value scanning: non-finite numbers, numeric string tokens, bad surrogates, paths
# ---------------------------------------------------------------------------
def _scan_tree(
    value: Any,
    base_path: str,
    allow_patterns: Sequence[re.Pattern[str]] = (),
    *,
    detect_paths: bool = True,
) -> dict[str, list[Any]]:
    result: dict[str, list[Any]] = {
        "non_finite": [],
        "non_finite_strings": [],
        "invalid_strings": [],
        "abs_paths": [],
    }

    def check_string(s: str, path: str, *, is_key: bool = False) -> None:
        if not is_key:
            if _is_non_finite_token(s):
                result["non_finite_strings"].append(path)
            if any("\ud800" <= ch <= "\udfff" for ch in s):
                result["invalid_strings"].append(path)
        if detect_paths:
            for hit in _find_abs_paths(s, allow_patterns):
                result["abs_paths"].append(
                    {
                        "field": path,
                        "rule": hit["rule"],
                        "match_length": hit["match_length"],
                    }
                )

    def walk(v: Any, path: str) -> None:
        if isinstance(v, dict):
            for k, item in v.items():
                ks = str(k)
                if isinstance(k, str):
                    check_string(k, _join_path(path, "<key>"), is_key=True)
                walk(item, _join_path(path, ks))
        elif isinstance(v, (list, tuple)):
            for i, item in enumerate(v):
                walk(item, f"{path}[{i}]")
        elif isinstance(v, bool):
            return
        elif isinstance(v, float):
            if not math.isfinite(v):
                result["non_finite"].append(path or "$")
        elif isinstance(v, int):
            return
        elif isinstance(v, str):
            check_string(v, path or "$")

    walk(value, base_path)
    return result


# ---------------------------------------------------------------------------
# Record-level validation
# ---------------------------------------------------------------------------
def _validation_scopes(record: dict[str, Any], context: dict[str, Any] | None) -> list[dict[str, Any]]:
    scopes: list[dict[str, Any]] = []
    for container in (record, context):
        if not isinstance(container, dict):
            continue
        scopes.append(container)
        for k, v in container.items():
            if isinstance(k, str) and k.lower() in PROVENANCE_NESTED_KEYS and isinstance(v, dict):
                scopes.append(v)
    return scopes


def _lookup(
    scopes: Sequence[dict[str, Any]],
    names: Sequence[str],
    predicate,
) -> tuple[str | None, Any]:
    """Find the first field (in name priority then scope priority) matching predicate."""
    for name in names:
        wanted = name.lower()
        for scope in scopes:
            for k, v in scope.items():
                if isinstance(k, str) and k.lower() == wanted and predicate(v):
                    return k, v
    return None, None


def _record_scopes_with_paths(record: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    scopes: list[tuple[str, dict[str, Any]]] = [("", record)]
    for k, v in record.items():
        if isinstance(k, str) and k.lower() in PROVENANCE_NESTED_KEYS and isinstance(v, dict):
            scopes.append((str(k), v))
    return scopes


def _tpl(severity: str, code: str, message: str, field: str | None = None, details: dict | None = None) -> dict[str, Any]:
    return {
        "severity": severity,
        "code": code,
        "message": message,
        "field": field,
        "details": details or {},
    }


def _path_rule_severity(rule: str, abs_severity: str, posix_severity: str) -> str:
    return posix_severity if rule == POSIX_USER_PATH_RULE else abs_severity


def validate_record(
    record: dict[str, Any],
    context: dict[str, Any] | None = None,
    *,
    abs_path_severity: str = DEFAULT_ABS_PATH_SEVERITY,
    posix_path_severity: str = DEFAULT_POSIX_PATH_SEVERITY,
    path_allow_patterns: Sequence[re.Pattern[str]] = (),
) -> dict[str, Any]:
    """Validate one record against the dataset provenance/hygiene contract.

    ``context`` carries shared provenance from an enclosing wrapper object
    (only used for lookups; it is not a record and is not DOI-deduplicated).
    Returns problem templates plus the canonical JSON (for duplicate hashing)
    and the set of normalized DOIs found in the record itself.
    """
    failures: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    dois: set[str] = set()

    def fail(code: str, message: str, field: str | None = None, details: dict | None = None) -> None:
        failures.append(_tpl("FAIL", code, message, field, details))

    def warn(code: str, message: str, field: str | None = None, details: dict | None = None) -> None:
        warnings.append(_tpl("WARN", code, message, field, details))

    if not isinstance(record, dict):
        fail("invalid_record_type", "record must be a JSON object")
        return {"failures": failures, "warnings": warnings, "dois": [], "canonical": None}

    # Value scan: non-finite numbers/tokens, invalid unicode, absolute paths.
    scan = _scan_tree(
        record,
        "",
        path_allow_patterns,
        detect_paths=abs_path_severity != "off" or posix_path_severity != "off",
    )
    for field in scan["non_finite"]:
        fail(
            "non_finite_number",
            "non-finite number (NaN/Infinity) is not allowed; found at '%s'" % field,
            field=field,
        )
    for field in scan["non_finite_strings"]:
        fail(
            "non_finite_number",
            "non-finite numeric string token (NaN/Infinity) is not allowed at '%s'" % field,
            field=field,
        )
    for field in scan["invalid_strings"]:
        fail(
            "invalid_string",
            "string contains an unpaired UTF-16 surrogate and is not valid Unicode at '%s'" % field,
            field=field,
        )
    for hit in scan["abs_paths"]:
        hit_severity = _path_rule_severity(hit["rule"], abs_path_severity, posix_path_severity)
        if hit_severity == "off":
            continue
        message = (
            "absolute local path detected at '%s' (rule=%s, %d chars); "
            "store a relative path or sha256 instead"
            % (_redact_paths(hit["field"]), hit["rule"], hit["match_length"])
        )
        details = {"rule": hit["rule"], "match_length": hit["match_length"]}
        if hit_severity == "warn":
            warn("absolute_path", message, field=hit["field"], details=details)
        else:
            fail("absolute_path", message, field=hit["field"], details=details)

    # Strict serialisability (NaN/Infinity or non-JSON values).  Non-finite
    # floats are already reported above as non_finite_number, so only report
    # not_serializable when the scan did not already explain the failure.
    canonical: str | None
    try:
        canonical = json.dumps(
            record, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
        )
    except (TypeError, ValueError):
        canonical = None
        if not scan["non_finite"] and not scan["non_finite_strings"]:
            fail(
                "not_serializable",
                "record is not strictly JSON-serialisable (NaN/Infinity, circular reference or non-JSON value)",
            )

    scopes = _validation_scopes(record, context)

    # --- source classification: external vs synthetic/internal ---------------
    internal_flag = False
    internal_marker: str | None = None
    for name in INTERNAL_BOOL_FIELDS:
        k, v = _lookup(scopes, (name,), lambda x: isinstance(x, (bool, str)) and (isinstance(x, bool) or bool(x.strip())))
        if k is not None and _flag_is_true(v):
            internal_flag = True
            internal_marker = f"{k}=true"
            break

    source_type_key: str | None = None
    source_type_value: str | None = None
    k, v = _lookup(scopes, SOURCE_TYPE_FIELDS, _is_nonempty_str)
    if k is not None:
        source_type_key, source_type_value = k, str(v).strip()
    internal_by_type = source_type_value is not None and _is_internal_source_type(source_type_value)
    is_internal = internal_flag or internal_by_type

    if internal_flag and source_type_value is not None and not internal_by_type:
        warn(
            "conflicting_source_classification",
            "internal=true conflicts with source_type '%s'; explicit internal marker is used"
            % source_type_value,
            field=source_type_key,
        )

    # Local-library records (e.g. Zotero PDF snippets): recognized by a
    # Zotero/local source_type or by local locator fields such as zotero_key,
    # attachment_key, zotero_db_sha256 or pdf_sha256.
    local_by_type = (
        source_type_value is not None and not is_internal and _is_local_source_type(source_type_value)
    )
    local_marker_key, _ = _lookup(scopes, LOCAL_MARKER_FIELDS, _is_nonempty_str)
    is_local_library = (not is_internal) and (local_by_type or local_marker_key is not None)

    # --- source locator -------------------------------------------------------
    source_key, source_value = _lookup(scopes, ALL_SOURCE_FIELDS, _is_nonempty_str)
    local_locator_key, _ = _lookup(scopes, LOCAL_LOCATOR_FIELDS, _is_nonempty_str)
    has_source_locator = source_key is not None or (
        is_local_library and local_locator_key is not None
    )
    if not has_source_locator and not is_internal:
        if is_local_library:
            fail(
                "missing_source",
                "local-library record needs a stable locator: one of source_url/source_doi/doi/url "
                "(or URL aliases) or a local key/hash (zotero_key, attachment_key, "
                "zotero_db_sha256, pdf_sha256)",
            )
        else:
            fail(
                "missing_source",
                "external record needs one of source_url/source_doi/doi/url "
                "(or URL aliases such as landing_page_url/openalex_id); "
                "mark synthetic/internal data with internal=true or an internal source_type",
            )

    # --- timestamp ------------------------------------------------------------
    ts_key, ts_value = _lookup(scopes, TIMESTAMP_FIELDS, _non_empty)
    if ts_key is None:
        fail(
            "missing_timestamp",
            "record needs an acquisition/generation timestamp: retrieved_at, generated_at "
            "or recorded_at (ISO-8601)",
        )
    elif not isinstance(ts_value, str) or not _valid_timestamp(ts_value):
        fail(
            "invalid_timestamp",
            "timestamp field '%s' is not a valid ISO-8601 date/time string" % ts_key,
            field=ts_key,
        )

    # --- usage / license description (WARN only) ------------------------------
    usage_key, _ = _lookup(scopes, USAGE_FIELDS, _non_empty)
    if usage_key is None:
        warn(
            "missing_license_usage",
            "no license/usage/source description found (license, usage, terms, source_type, ...); "
            "record the intended use and license/restriction",
        )

    # --- DOI extraction, format warning, duplicate tracking -------------------
    for prefix, scope in _record_scopes_with_paths(record):
        for k, v in scope.items():
            if not isinstance(v, str) or not v.strip():
                continue
            lk = str(k).lower()
            field = f"{prefix}.{k}" if prefix else str(k)
            if lk in ("doi", "source_doi"):
                norm = _normalize_doi(v)
                if DOI_RE.match(norm):
                    dois.add(norm)
                else:
                    warn(
                        "malformed_doi",
                        "field '%s' does not look like a DOI (expected 10.<registrant>/<suffix>)" % field,
                        field=field,
                    )
            elif lk in DOI_URL_FIELDS:
                m = _DOI_URL_RE.match(v.strip())
                if m:
                    norm = _normalize_doi(m.group(1))
                    if DOI_RE.match(norm):
                        dois.add(norm)
                    else:
                        warn(
                            "malformed_doi",
                            "field '%s' points to doi.org but the DOI suffix is malformed" % field,
                            field=field,
                        )
    return {
        "failures": failures,
        "warnings": warnings,
        "dois": sorted(dois),
        "canonical": canonical,
        "classification": {
            "internal": is_internal,
            "local_library": is_local_library,
            "marker": internal_marker or (f"source_type={source_type_value}" if internal_by_type else None),
        },
    }


# ---------------------------------------------------------------------------
# JSON parsing helpers
# ---------------------------------------------------------------------------
class _NonFiniteConstant(ValueError):
    def __init__(self, token: str) -> None:
        super().__init__(token)
        self.token = token


def _reject_constant(token: str) -> None:
    raise _NonFiniteConstant(token)


def _strict_loads(text: str) -> Any:
    """json.loads that rejects NaN/Infinity/-Infinity literals."""
    return json.loads(text, parse_constant=_reject_constant)


def _looks_like_record(doc: dict[str, Any]) -> bool:
    keys = {str(k).lower() for k in doc}
    return bool(keys & RECORD_IDENTITY_KEYS)


def _find_container_key(doc: dict[str, Any]) -> str | None:
    lower_to_actual: dict[str, str] = {}
    for k in doc:
        if isinstance(k, str):
            lower_to_actual.setdefault(k.lower(), k)
    for key in CONTAINER_KEYS:
        actual = lower_to_actual.get(key)
        if actual is None:
            continue
        value = doc[actual]
        if not isinstance(value, list):
            continue
        if not all(isinstance(x, dict) for x in value):
            continue
        if key == "data" and value and _looks_like_record(doc):
            continue
        if key == "data" and not value and _looks_like_record(doc):
            continue
        return actual
    return None


def _extract_json_records(doc: Any) -> tuple[list[tuple[str, Any]], dict[str, Any], str | None]:
    """Return ([(base_path, record_candidate)], context, structure_error)."""
    if isinstance(doc, list):
        return [(f"[{i}]", item) for i, item in enumerate(doc)], {}, None
    if isinstance(doc, dict):
        container = _find_container_key(doc)
        if container is not None:
            items = doc[container]
            context = {k: v for k, v in doc.items() if k != container}
            return [(f"{container}[{i}]", item) for i, item in enumerate(items)], context, None
        return [("", doc)], {}, None
    return [], {}, "invalid_structure"


# ---------------------------------------------------------------------------
# Report / problem helpers
# ---------------------------------------------------------------------------
def _emit_problem(
    template: dict[str, Any],
    *,
    file: str,
    line: int | None,
    record: int | None,
    base: str = "",
) -> dict[str, Any]:
    field = template.get("field")
    if field and base:
        field = f"{base}.{field}"
    if field:
        field = _printable(_redact_paths(str(field)))
    return {
        "severity": template["severity"],
        "code": template["code"],
        "message": _printable(template["message"]),
        "file": _printable(file),
        "line": line,
        "record": record,
        "field": field,
        "details": template.get("details") or {},
    }


def _problem(file: str, code: str, message: str, *, severity: str, line: int | None = None, record: int | None = None, field: str | None = None, details: dict | None = None) -> dict[str, Any]:
    return {
        "severity": severity,
        "code": code,
        "message": _printable(message),
        "file": _printable(file),
        "line": line,
        "record": record,
        "field": _printable(_redact_paths(field)) if field else None,
        "details": details or {},
    }


def _location(occ: dict[str, Any]) -> str:
    return occ["location"]


def _add_occurrence(mapping: dict[str, list[dict[str, Any]]], key: str, occ: dict[str, Any]) -> None:
    mapping.setdefault(key, []).append(occ)


# ---------------------------------------------------------------------------
# File processing
# ---------------------------------------------------------------------------
def _process_dataset_file(
    path: Path,
    rel_posix: str,
    display: str,
    fmt: str,
    policy: dict[str, Any],
    allow_patterns: Sequence[re.Pattern[str]],
    failures: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    record_hashes: dict[str, list[dict[str, Any]]],
    doi_occurrences: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "path": display,
        "format": fmt,
        "size_bytes": None,
        "sha256": None,
        "records": 0,
        "failures": 0,
        "warnings": 0,
        "status": "UNVERIFIED",
    }
    severity = policy["abs_path_severity"]
    posix_severity = policy["posix_path_severity"]
    max_bytes = policy["max_bytes"]

    try:
        size = path.stat().st_size
    except OSError as exc:
        failures.append(
            _problem(display, "file_unreadable", f"cannot stat file: {exc}", severity="FAIL")
        )
        return entry
    entry["size_bytes"] = size

    if size > max_bytes:
        failures.append(
            _problem(
                display,
                "file_too_large",
                f"file is {size} bytes, above the {max_bytes}-byte limit; large payloads and PDFs "
                "must not be stored under datasets/",
                severity="FAIL",
            )
        )
        return entry

    try:
        data = path.read_bytes()
    except OSError as exc:
        failures.append(
            _problem(display, "file_unreadable", f"cannot read file: {exc}", severity="FAIL")
        )
        return entry

    entry["sha256"] = hashlib.sha256(data).hexdigest()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        failures.append(
            _problem(
                display,
                "invalid_encoding",
                f"file is not valid UTF-8 (byte offset {exc.start})",
                severity="FAIL",
            )
        )
        return entry

    def emit_record_result(result: dict[str, Any], *, line: int | None, record_idx: int | None, base: str) -> None:
        for template in result["failures"]:
            failures.append(
                _emit_problem(template, file=display, line=line, record=record_idx, base=base)
            )
        for template in result["warnings"]:
            warnings.append(
                _emit_problem(template, file=display, line=line, record=record_idx, base=base)
            )

    def track(record: dict[str, Any], canonical: str | None, dois: Iterable[str], *, line: int | None, record_idx: int | None, base: str, location: str) -> None:
        occ = {
            "file": display,
            "line": line,
            "record": record_idx,
            "base": base,
            "location": location,
        }
        if canonical is not None:
            digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            _add_occurrence(record_hashes, digest, dict(occ))
        for doi in dois:
            _add_occurrence(doi_occurrences, doi, dict(occ))

    if fmt == "jsonl":
        entry_idx = 0
        for lineno, raw_line in enumerate(text.splitlines(), 1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            entry_idx += 1
            try:
                obj = _strict_loads(stripped)
            except _NonFiniteConstant as exc:
                failures.append(
                    _problem(
                        display,
                        "non_finite_number",
                        f"line {lineno}: JSON non-finite constant {exc.token} is not allowed",
                        severity="FAIL",
                        line=lineno,
                        record=entry_idx,
                    )
                )
                continue
            except json.JSONDecodeError as exc:
                failures.append(
                    _problem(
                        display,
                        "invalid_json",
                        f"line {lineno}: invalid JSON ({exc.msg} at column {exc.colno})",
                        severity="FAIL",
                        line=lineno,
                        record=entry_idx,
                    )
                )
                continue
            except RecursionError:
                failures.append(
                    _problem(
                        display,
                        "invalid_json",
                        f"line {lineno}: JSON nesting is too deep",
                        severity="FAIL",
                        line=lineno,
                        record=entry_idx,
                    )
                )
                continue
            if not isinstance(obj, dict):
                failures.append(
                    _problem(
                        display,
                        "invalid_record_type",
                        f"line {lineno}: each JSONL line must be a JSON object record",
                        severity="FAIL",
                        line=lineno,
                        record=entry_idx,
                    )
                )
                continue
            entry["records"] += 1
            result = validate_record(
                obj,
                None,
                abs_path_severity=severity,
                posix_path_severity=posix_severity,
                path_allow_patterns=allow_patterns,
            )
            emit_record_result(result, line=lineno, record_idx=entry_idx, base="")
            track(
                obj,
                result.get("canonical"),
                result.get("dois", []),
                line=lineno,
                record_idx=entry_idx,
                base="",
                location=f"{display}:{lineno}",
            )
        if entry["records"] == 0 and not any(
            p["file"] == display and p["severity"] == "FAIL" for p in failures
        ):
            warnings.append(
                _problem(
                    display,
                    "empty_dataset_file",
                    "JSONL file contains no record lines",
                    severity="WARN",
                )
            )
        return entry

    # ---- .json ---------------------------------------------------------------
    if not text.strip():
        warnings.append(
            _problem(display, "empty_dataset_file", "JSON file is empty", severity="WARN")
        )
        return entry

    try:
        doc = _strict_loads(text)
    except _NonFiniteConstant as exc:
        failures.append(
            _problem(
                display,
                "non_finite_number",
                f"JSON non-finite constant {exc.token} is not allowed",
                severity="FAIL",
            )
        )
        return entry
    except json.JSONDecodeError as exc:
        failures.append(
            _problem(
                display,
                "invalid_json",
                f"invalid JSON ({exc.msg} at line {exc.lineno}, column {exc.colno})",
                severity="FAIL",
            )
        )
        return entry
    except RecursionError:
        failures.append(
            _problem(display, "invalid_json", "JSON nesting is too deep", severity="FAIL")
        )
        return entry

    items, context, structure_error = _extract_json_records(doc)
    if structure_error is not None:
        failures.append(
            _problem(
                display,
                "invalid_structure",
                "top-level JSON must be an object, an array of objects, or a wrapper object "
                "with a record array",
                severity="FAIL",
            )
        )
        return entry

    # Shared wrapper metadata (excluding the record array) still has to obey
    # strict-number and path-hygiene rules.
    if context:
        ctx_scan = _scan_tree(
            context,
            "",
            allow_patterns,
            detect_paths=severity != "off" or posix_severity != "off",
        )
        for field in ctx_scan["non_finite"]:
            failures.append(
                _problem(
                    display,
                    "non_finite_number",
                    "non-finite number (NaN/Infinity) is not allowed in wrapper metadata at '%s'" % field,
                    severity="FAIL",
                    field=field,
                )
            )
        for field in ctx_scan["non_finite_strings"]:
            failures.append(
                _problem(
                    display,
                    "non_finite_number",
                    "non-finite numeric string token in wrapper metadata at '%s'" % field,
                    severity="FAIL",
                    field=field,
                )
            )
        for field in ctx_scan["invalid_strings"]:
            failures.append(
                _problem(
                    display,
                    "invalid_string",
                    "invalid Unicode surrogate in wrapper metadata at '%s'" % field,
                    severity="FAIL",
                    field=field,
                )
            )
        for hit in ctx_scan["abs_paths"]:
            hit_severity = _path_rule_severity(hit["rule"], severity, posix_severity)
            if hit_severity == "off":
                continue
            msg = (
                "absolute local path detected in wrapper metadata at '%s' (rule=%s, %d chars); "
                "store a relative path or sha256 instead"
                % (_redact_paths(hit["field"]), hit["rule"], hit["match_length"])
            )
            failures.append(
                _problem(
                    display,
                    "absolute_path",
                    msg,
                    severity="WARN" if hit_severity == "warn" else "FAIL",
                    field=hit["field"],
                    details={"rule": hit["rule"], "match_length": hit["match_length"]},
                )
            )

    for idx, (base, item) in enumerate(items, start=1):
        if not isinstance(item, dict):
            failures.append(
                _problem(
                    display,
                    "invalid_record_type",
                    f"{base or 'record'}: array/wrapper entries must be JSON object records",
                    severity="FAIL",
                    record=idx,
                    field=base or None,
                )
            )
            continue
        entry["records"] += 1
        result = validate_record(
            item,
            context or None,
            abs_path_severity=severity,
            posix_path_severity=posix_severity,
            path_allow_patterns=allow_patterns,
        )
        emit_record_result(result, line=None, record_idx=idx, base=base)
        track(
            item,
            result.get("canonical"),
            result.get("dois", []),
            line=None,
            record_idx=idx,
            base=base,
            location=f"{display}#{base or '$'}",
        )

    if entry["records"] == 0 and not any(
        p["file"] == display and p["severity"] == "FAIL" for p in failures
    ):
        warnings.append(
            _problem(
                display,
                "empty_dataset_file",
                "JSON file contains no record objects",
                severity="WARN",
            )
        )
    return entry


# ---------------------------------------------------------------------------
# Root validation entry point
# ---------------------------------------------------------------------------
def validate_root(
    root: Path | str,
    *,
    abs_path_severity: str = DEFAULT_ABS_PATH_SEVERITY,
    posix_path_severity: str = DEFAULT_POSIX_PATH_SEVERITY,
    path_allow_regex: Sequence[str] = (),
    max_file_mb: float = DEFAULT_MAX_FILE_MB,
) -> dict[str, Any]:
    """Validate all dataset files under ``root`` and return the report dict."""
    if abs_path_severity not in ABS_PATH_SEVERITIES:
        raise ValueError(f"abs_path_severity must be one of {ABS_PATH_SEVERITIES}")
    if posix_path_severity not in ABS_PATH_SEVERITIES:
        raise ValueError(f"posix_path_severity must be one of {ABS_PATH_SEVERITIES}")
    if not (isinstance(max_file_mb, (int, float)) and math.isfinite(max_file_mb) and max_file_mb > 0):
        raise ValueError("max_file_mb must be a positive finite number")
    allow_patterns = _compile_allow_patterns(list(path_allow_regex))

    root_path = Path(root)
    label = _root_label(root_path)
    max_bytes = int(max_file_mb * 1024 * 1024)
    policy = {
        "external_source_fields": list(SOURCE_FIELDS),
        "source_url_aliases": list(SOURCE_URL_ALIASES),
        "local_library_locator_fields": list(LOCAL_LOCATOR_FIELDS),
        "timestamp_fields": list(TIMESTAMP_FIELDS),
        "usage_license_fields": list(USAGE_FIELDS),
        "internal_bool_fields": list(INTERNAL_BOOL_FIELDS),
        "internal_source_types": sorted(INTERNAL_SOURCE_TYPES),
        "missing_license_usage_severity": "WARN",
        "duplicate_record_severity": "WARN",
        "duplicate_doi_severity": "WARN",
        "abs_path_severity": abs_path_severity,
        "posix_path_severity": posix_path_severity,
        "posix_path_rules": [POSIX_USER_PATH_RULE],
        "path_allow_regex": [str(p) for p in path_allow_regex],
        "max_file_mb": float(max_file_mb),
        "max_bytes": max_bytes,
        "prohibited_extensions": [".pdf"],
        "supported_extensions": [".jsonl", ".json"],
    }

    failures: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []
    skipped: dict[str, list[str]] = {
        "documentation_files": [],
        "other_files": [],
        "empty_directories": [],
    }
    record_hashes: dict[str, list[dict[str, Any]]] = {}
    doi_occurrences: dict[str, list[dict[str, Any]]] = {}

    root_exists = root_path.is_dir()
    if not root_exists:
        warnings.append(
            _problem(
                label,
                "no_dataset_files",
                f"datasets root does not exist or is not a directory: {label}",
                severity="WARN",
            )
        )
        return _finalize_report(
            label=label,
            root_exists=False,
            policy=policy,
            files=files,
            failures=failures,
            warnings=warnings,
            skipped=skipped,
            record_hashes=record_hashes,
            doi_occurrences=doi_occurrences,
            total_records=0,
        )

    all_files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root_path):
        dirnames.sort()
        filenames.sort()
        current = Path(dirpath)
        if not dirnames and not filenames and current != root_path:
            skipped["empty_directories"].append(current.relative_to(root_path).as_posix())
        for name in filenames:
            all_files.append(current / name)

    all_files.sort(key=lambda p: p.relative_to(root_path).as_posix())

    for file_path in all_files:
        rel_posix = file_path.relative_to(root_path).as_posix()
        display = _display_path(label, rel_posix)
        name_low = file_path.name.lower()
        suffix = file_path.suffix.lower()

        if name_low in SILENT_IGNORED_NAMES or file_path.name.startswith("."):
            continue

        try:
            size = file_path.stat().st_size
        except OSError as exc:
            failures.append(
                _problem(display, "file_unreadable", f"cannot stat file: {exc}", severity="FAIL")
            )
            continue

        if suffix in (".jsonl", ".json"):
            entry = _process_dataset_file(
                file_path,
                rel_posix,
                display,
                "jsonl" if suffix == ".jsonl" else "json",
                policy,
                allow_patterns,
                failures,
                warnings,
                record_hashes,
                doi_occurrences,
            )
            files.append(entry)
            continue

        if suffix == ".md":
            if size > max_bytes:
                failures.append(
                    _problem(
                        display,
                        "file_too_large",
                        f"documentation file is {size} bytes, above the {max_bytes}-byte limit",
                        severity="FAIL",
                    )
                )
            else:
                skipped["documentation_files"].append(rel_posix)
            continue

        skipped["other_files"].append(rel_posix)
        if suffix == ".pdf":
            failures.append(
                _problem(
                    display,
                    "prohibited_file_type",
                    "PDF files are not allowed under datasets/; keep full texts read-only and "
                    "reference them from docs/research/ by relative path or sha256",
                    severity="FAIL",
                )
            )
        else:
            warnings.append(
                _problem(
                    display,
                    "unsupported_file_type",
                    "file type '%s' is not validated; datasets must use .jsonl or .json "
                    "(move other material to docs/research/)" % (suffix or "<none>"),
                    severity="WARN",
                )
            )
        if size > max_bytes:
            failures.append(
                _problem(
                    display,
                    "file_too_large",
                    f"file is {size} bytes, above the {max_bytes}-byte limit",
                    severity="FAIL",
                )
            )

    # ---- global duplicate warnings ------------------------------------------
    for digest, occurrences in record_hashes.items():
        if len(occurrences) < 2:
            continue
        first = occurrences[0]
        locations = [_location(o) for o in occurrences[:20]]
        warnings.append(
            {
                "severity": "WARN",
                "code": "duplicate_record",
                "message": _printable(
                    "identical record payload occurs %d times (sha256 %s...); remove accidental "
                    "duplicates or split by condition" % (len(occurrences), digest[:12])
                ),
                "file": first["file"],
                "line": first["line"],
                "record": first["record"],
                "field": None,
                "details": {
                    "record_sha256": digest,
                    "count": len(occurrences),
                    "locations": locations,
                    "locations_truncated": len(occurrences) > len(locations),
                },
            }
        )

    for doi, occurrences in doi_occurrences.items():
        if len(occurrences) < 2:
            continue
        first = occurrences[0]
        locations = [_location(o) for o in occurrences[:20]]
        warnings.append(
            {
                "severity": "WARN",
                "code": "duplicate_doi",
                "message": _printable(
                    "DOI '%s' occurs %d times across records; keep one canonical entry or add "
                    "distinguishing metadata" % (doi, len(occurrences))
                ),
                "file": first["file"],
                "line": first["line"],
                "record": first["record"],
                "field": "doi",
                "details": {
                    "doi": doi,
                    "count": len(occurrences),
                    "locations": locations,
                    "locations_truncated": len(occurrences) > len(locations),
                },
            }
        )

    total_records = sum(int(f["records"]) for f in files)

    if not files:
        warnings.append(
            _problem(
                label,
                "no_dataset_files",
                "no .json/.jsonl dataset files found under the datasets root",
                severity="WARN",
            )
        )
    elif total_records == 0:
        warnings.append(
            _problem(
                label,
                "no_records_validated",
                "dataset files exist but no records could be validated",
                severity="WARN",
            )
        )

    return _finalize_report(
        label=label,
        root_exists=True,
        policy=policy,
        files=files,
        failures=failures,
        warnings=warnings,
        skipped=skipped,
        record_hashes=record_hashes,
        doi_occurrences=doi_occurrences,
        total_records=total_records,
    )


def _finalize_report(
    *,
    label: str,
    root_exists: bool,
    policy: dict[str, Any],
    files: list[dict[str, Any]],
    failures: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    skipped: dict[str, list[str]],
    record_hashes: dict[str, list[dict[str, Any]]],
    doi_occurrences: dict[str, list[dict[str, Any]]],
    total_records: int,
) -> dict[str, Any]:
    # Per-file counters and status are derived from the final problem lists so
    # global duplicate warnings are attributed consistently.
    for entry in files:
        entry["failures"] = sum(1 for p in failures if p["file"] == entry["path"])
        entry["warnings"] = sum(1 for p in warnings if p["file"] == entry["path"])
        if entry["failures"] > 0:
            entry["status"] = "FAILED"
        elif entry["records"] == 0:
            entry["status"] = "UNVERIFIED"
        else:
            entry["status"] = "VERIFIED"

    if failures:
        status, exit_code = "FAILED", EXIT_CODES["FAILED"]
    elif not files or total_records == 0:
        status, exit_code = "UNVERIFIED", EXIT_CODES["UNVERIFIED"]
    else:
        status, exit_code = "VERIFIED", EXIT_CODES["VERIFIED"]

    duplicates = {
        "records": [
            {
                "record_sha256": digest,
                "count": len(occ),
                "locations": [_location(o) for o in occ[:20]],
                "locations_truncated": len(occ) > 20,
            }
            for digest, occ in record_hashes.items()
            if len(occ) >= 2
        ],
        "dois": [
            {
                "doi": doi,
                "count": len(occ),
                "locations": [_location(o) for o in occ[:20]],
                "locations_truncated": len(occ) > 20,
            }
            for doi, occ in doi_occurrences.items()
            if len(occ) >= 2
        ],
    }

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "report_tag": REPORT_TAG,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": label,
        "root_exists": root_exists,
        "status": status,
        "exit_code": exit_code,
        "files": files,
        "file_count": len(files),
        "records": total_records,
        "failure_count": len(failures),
        "warning_count": len(warnings),
        "failures": failures,
        "warnings": warnings,
        "duplicates": duplicates,
        "skipped": skipped,
        "policy": policy,
    }


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------
def _printable_tree(value: Any) -> Any:
    """Recursively make every string UTF-8 encodable before writing JSON."""
    if isinstance(value, dict):
        return {_printable(k): _printable_tree(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_printable_tree(v) for v in value]
    if isinstance(value, str):
        return _printable(value)
    return value


def write_report(report: dict[str, Any], output_path: Path | str) -> Path:
    """Atomically write the report as strict UTF-8 JSON (no NaN/Infinity)."""
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(_printable_tree(report), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    tmp = output.with_name(output.name + f".tmp-{os.getpid()}")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, output)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return output


def exit_code_for(report: dict[str, Any]) -> int:
    return int(EXIT_CODES.get(str(report.get("status")), EXIT_CODES["UNVERIFIED"]))


def format_summary(report: dict[str, Any]) -> str:
    lines = [
        f"Dataset validation: {report['status']} (exit {report['exit_code']})",
        "root: %s | files: %d | records: %d | failures: %d | warnings: %d"
        % (
            report["root"],
            len(report["files"]),
            report["records"],
            report["failure_count"],
            report["warning_count"],
        ),
    ]
    for p in report["failures"][:15]:
        loc = f"{p['file']}:{p['line']}" if p.get("line") else p["file"]
        lines.append(f"  [FAIL] {loc} {p['code']}: {p['message']}")
    if len(report["failures"]) > 15:
        lines.append(f"  ... and {len(report['failures']) - 15} more failure(s)")
    for p in report["warnings"][:10]:
        loc = f"{p['file']}:{p['line']}" if p.get("line") else p["file"]
        lines.append(f"  [WARN] {loc} {p['code']}: {p['message']}")
    if len(report["warnings"]) > 10:
        lines.append(f"  ... and {len(report['warnings']) - 10} more warning(s)")
    return "\n".join(lines)


def _display_output(path: Path) -> str:
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except (ValueError, OSError):
        return str(path)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate datasets/**/*.json(l): strict JSON, provenance fields, no absolute local paths, duplicate warnings."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help="dataset root directory (default: <project>/datasets)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="JSON report output path (default: <project>/artifacts/validation/datasets_validation_v013.json)",
    )
    parser.add_argument(
        "--abs-path-severity",
        choices=ABS_PATH_SEVERITIES,
        default=DEFAULT_ABS_PATH_SEVERITY,
        help="severity for Windows drive/user paths, UNC shares and file:// URIs (default: fail)",
    )
    parser.add_argument(
        "--posix-path-severity",
        choices=ABS_PATH_SEVERITIES,
        default=DEFAULT_POSIX_PATH_SEVERITY,
        help="severity for POSIX /home|/Users|/root paths (default: warn)",
    )
    parser.add_argument(
        "--path-allow-regex",
        action="append",
        default=[],
        metavar="REGEX",
        help="regex exempting matching string values/patterns from absolute-path detection (repeatable)",
    )
    parser.add_argument(
        "--max-file-mb",
        type=float,
        default=DEFAULT_MAX_FILE_MB,
        help="maximum size per file in MiB (default: 5.0); larger files FAIL",
    )
    parser.add_argument("--quiet", action="store_true", help="do not print the summary to stdout")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not (math.isfinite(args.max_file_mb) and args.max_file_mb > 0):
        parser.error("--max-file-mb must be a positive finite number")
    try:
        _compile_allow_patterns(args.path_allow_regex)
    except re.error as exc:
        parser.error(f"invalid --path-allow-regex: {exc}")

    report = validate_root(
        args.root,
        abs_path_severity=args.abs_path_severity,
        posix_path_severity=args.posix_path_severity,
        path_allow_regex=args.path_allow_regex,
        max_file_mb=args.max_file_mb,
    )
    write_report(report, args.output)
    if not args.quiet:
        print(format_summary(report))
        print(f"Report written to: {_display_output(Path(args.output))}")
    return exit_code_for(report)


if __name__ == "__main__":
    raise SystemExit(main())
