"""Archive Simulation Data Factory state before a destructive ``--fresh`` rebuild.

``archive_factory_state`` moves the listed project-owned files/directories into
``artifacts/archive/<UTC timestamp>_<reason>/`` (project-relative layout is
preserved) and writes ``archive_manifest.json`` with the archive time, reason,
original/archive paths, sizes, file counts and SHA-256 hashes of every archived
file.  Missing paths are skipped and recorded as ``skipped_missing``.  When the
archive directory already exists (for example two rebuilds in the same UTC
second), a numeric suffix ``_2``, ``_3`` ... is appended so prior archives are
never overwritten.
"""

from __future__ import annotations

import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from planarmag.core.io import sha256_file, write_json

ARCHIVE_DIR_REL = Path("artifacts") / "archive"
MANIFEST_FILENAME = "archive_manifest.json"
MANIFEST_SCHEMA_VERSION = 1

_UNSAFE_SLUG_CHARS = re.compile(r"[^A-Za-z0-9_-]+")
_MAX_SLUG_LENGTH = 64


def _reason_slug(reason: str) -> str:
    """Turn an arbitrary reason string into a safe single path component."""
    slug = _UNSAFE_SLUG_CHARS.sub("_", reason.strip()).strip("_-")
    if not slug:
        slug = "archive"
    return slug[:_MAX_SLUG_LENGTH].strip("_-") or "archive"


def _claim_archive_dir(archive_root: Path, base_name: str) -> Path:
    """Create and return a fresh archive directory, adding a suffix on conflict."""
    archive_root.mkdir(parents=True, exist_ok=True)
    suffix = 1
    while True:
        name = base_name if suffix == 1 else f"{base_name}_{suffix}"
        candidate = archive_root / name
        try:
            candidate.mkdir(parents=False, exist_ok=False)
        except FileExistsError:
            suffix += 1
            continue
        return candidate


def _normalize_paths(
    root: Path,
    archive_rel: Path,
    paths: Iterable[str | os.PathLike[str]],
) -> list[tuple[Path, str]]:
    """Resolve all paths against ``root`` and validate them before anything moves."""
    normalized: list[tuple[Path, str]] = []
    for raw in paths:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = root / candidate
        resolved = candidate.resolve()
        try:
            rel = resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"refusing to archive path outside project_root: {raw}") from exc
        if rel == Path("."):
            raise ValueError(f"refusing to archive project_root itself: {raw}")
        if rel == archive_rel or archive_rel in rel.parents:
            raise ValueError(f"refusing to archive the archive directory itself: {raw}")
        normalized.append((resolved, rel.as_posix()))
    return normalized


def _describe_directory(directory: Path) -> tuple[list[dict[str, Any]], int]:
    files: list[dict[str, Any]] = []
    total_bytes = 0
    for file_path in sorted(p for p in directory.rglob("*") if p.is_file()):
        size = file_path.stat().st_size
        files.append(
            {
                "path": file_path.relative_to(directory).as_posix(),
                "size_bytes": size,
                "sha256": sha256_file(file_path),
            }
        )
        total_bytes += size
    return files, total_bytes


def _archive_entry(root: Path, archived_dir: Path, resolved: Path, rel_posix: str) -> dict[str, Any]:
    archive_path = archived_dir / rel_posix
    is_dir = resolved.is_dir()
    entry: dict[str, Any] = {
        "original_path": rel_posix,
        "archive_path": archive_path.relative_to(root).as_posix(),
        "kind": "directory" if is_dir else "file",
        "status": "archived",
    }
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(resolved), str(archive_path))
    if is_dir:
        files, total_bytes = _describe_directory(archive_path)
        entry["file_count"] = len(files)
        entry["total_bytes"] = total_bytes
        entry["files"] = files
    else:
        size = archive_path.stat().st_size
        entry["file_count"] = 1
        entry["total_bytes"] = size
        entry["size_bytes"] = size
        entry["sha256"] = sha256_file(archive_path)
    return entry


def _summarize(entries: list[dict[str, Any]]) -> dict[str, Any]:
    status_counts: dict[str, int] = {}
    for entry in entries:
        status = str(entry.get("status"))
        status_counts[status] = status_counts.get(status, 0) + 1
    archived = [e for e in entries if e.get("status") == "archived"]
    return {
        "n_requested": len(entries),
        "n_archived": len(archived),
        "n_skipped_missing": status_counts.get("skipped_missing", 0),
        "n_skipped_duplicate": status_counts.get("skipped_duplicate", 0),
        "n_errors": status_counts.get("error", 0),
        "files_hashed": sum(int(e.get("file_count", 0)) for e in archived),
        "total_bytes_archived": sum(int(e.get("total_bytes", 0)) for e in archived),
        "status_counts": status_counts,
    }


def archive_factory_state(
    project_root: str | os.PathLike[str],
    paths: Iterable[str | os.PathLike[str]],
    reason: str,
) -> Path:
    """Move existing factory state into a timestamped archive and return its directory.

    Parameters
    ----------
    project_root:
        Project root containing ``artifacts/``.  Relative entries in ``paths``
        are resolved against this directory.
    paths:
        Files or directories to archive.  Paths outside ``project_root``, the
        project root itself and the archive tree itself are rejected before
        anything is moved.  Non-existent paths are skipped and recorded in the
        manifest.
    reason:
        Non-empty human-readable reason stored in the archive directory name
        (sanitized slug) and in the manifest.
    """
    root = Path(project_root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"project_root is not a directory: {root}")
    reason_text = str(reason).strip()
    if not reason_text:
        raise ValueError("reason must be a non-empty string")
    slug = _reason_slug(reason_text)

    targets = _normalize_paths(root, ARCHIVE_DIR_REL, paths)
    archive_root = root / ARCHIVE_DIR_REL
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    archived_dir = _claim_archive_dir(archive_root, f"{stamp}_{slug}")
    manifest_path = archived_dir / MANIFEST_FILENAME
    manifest: dict[str, Any] = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "created_at_utc": now.isoformat(timespec="seconds"),
        "reason": reason_text,
        "reason_slug": slug,
        "project_root": str(root),
        "archive_dir": str(archived_dir),
        "archive_dir_relative": archived_dir.relative_to(root).as_posix(),
        "entries": [],
        "summary": {},
    }

    def _flush() -> None:
        manifest["summary"] = _summarize(manifest["entries"])
        write_json(manifest_path, manifest)

    seen: set[str] = set()
    try:
        for resolved, rel_posix in targets:
            if rel_posix in seen:
                manifest["entries"].append(
                    {
                        "original_path": rel_posix,
                        "archive_path": None,
                        "kind": None,
                        "status": "skipped_duplicate",
                    }
                )
                _flush()
                continue
            seen.add(rel_posix)
            if not resolved.exists():
                manifest["entries"].append(
                    {
                        "original_path": rel_posix,
                        "archive_path": None,
                        "kind": None,
                        "status": "skipped_missing",
                    }
                )
                _flush()
                continue
            try:
                entry = _archive_entry(root, archived_dir, resolved, rel_posix)
            except Exception as exc:
                manifest["entries"].append(
                    {
                        "original_path": rel_posix,
                        "archive_path": None,
                        "kind": "directory" if resolved.is_dir() else "file",
                        "status": "error",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
                raise
            manifest["entries"].append(entry)
            _flush()
    finally:
        _flush()
    return archived_dir
