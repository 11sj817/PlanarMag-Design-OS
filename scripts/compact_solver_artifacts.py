#!/usr/bin/env python
"""Compact retention and raw-cleanup helper for solver run directories.

The tool keeps only small, human-readable result files (JSON/CSV/MD/TXT by
default) in a separate destination directory, records every non-kept raw file
(path, size, SHA-256) in ``raw_cleanup_manifest.json`` and optionally deletes
those raw files plus the directories they leave empty.

Safety rules:
  * Only files inside the explicitly supplied ``run_dir`` are ever deleted.
  * ``dest_dir`` must not be ``run_dir``, inside ``run_dir`` or an ancestor of
    ``run_dir``; symlinks/junctions inside ``run_dir`` are rejected.
  * Dry-run is the default and writes nothing at all.
  * Every raw file is hashed before anything is copied; all raw files are
    re-verified (containment + size + SHA-256) before the first unlink.
  * The manifest is written atomically before any deletion, then updated with
    the per-file ``deleted`` flags after deletion.
  * Existing destination files with different content, unreadable manifests,
    hash failures or any other exception abort before deletion.

No third-party dependencies; Python 3.10+.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Sequence

SCHEMA_VERSION = 1
MANIFEST_NAME = "raw_cleanup_manifest.json"
DEFAULT_KEEP_PATTERNS = ("*.json", "*.csv", "*.md", "*.txt")
DEFAULT_MAX_KEEP_FILE_BYTES = 2_000_000
_HASH_CHUNK_BYTES = 1024 * 1024


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: str | Path) -> str:
    """Streaming SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(_HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_link(path: Path) -> bool:
    """True for symlinks and (on Windows) directory junctions."""
    try:
        if path.is_symlink():
            return True
    except OSError:
        return True
    is_junction = getattr(path, "is_junction", None)
    if is_junction is not None:
        try:
            return bool(is_junction())
        except OSError:
            return True
    return False


def _normcase(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _same_path(a: Path, b: Path) -> bool:
    return _normcase(a) == _normcase(b)


def _is_within(child: Path, parent: Path) -> bool:
    """True only when ``child`` is strictly below ``parent``."""
    c, p = _normcase(child), _normcase(parent)
    if c == p:
        return False
    try:
        return os.path.commonpath([c, p]) == p
    except ValueError:
        return False


def _normalize_keep_patterns(keep_patterns: Sequence[str] | str) -> tuple[str, ...]:
    if isinstance(keep_patterns, str):
        raw = (keep_patterns,)
    else:
        raw = tuple(keep_patterns)
    if not raw:
        raise ValueError("keep_patterns must not be empty")
    patterns: list[str] = []
    for pat in raw:
        if not isinstance(pat, str) or not pat.strip():
            raise ValueError("keep_patterns entries must be non-empty strings")
        patterns.append(pat.strip().replace("\\", "/"))
    return tuple(patterns)


def _validate_max_keep_file_bytes(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("max_keep_file_bytes must be a non-negative integer")
    return value


def _matches_keep(rel_posix: str, patterns: Sequence[str]) -> bool:
    rel_l = rel_posix.lower()
    name_l = rel_l.rsplit("/", 1)[-1]
    for pat in patterns:
        pat_l = pat.lower()
        if fnmatch.fnmatchcase(rel_l, pat_l) or fnmatch.fnmatchcase(name_l, pat_l):
            return True
    return False


# ---------------------------------------------------------------------------
# Read-only audit
# ---------------------------------------------------------------------------
def audit_directory(path: str | Path, *, top_n: int = 20) -> dict[str, Any]:
    """Summarize a run directory without writing anything.

    Returns file count, total bytes, per-extension statistics sorted by total
    size and the largest files (``top_n``, sorted by size descending).  Raises
    on missing/non-directory paths and on symlinks/junctions.
    """
    if isinstance(top_n, bool) or not isinstance(top_n, int) or top_n < 0:
        raise ValueError("top_n must be a non-negative integer")
    root_in = Path(path).expanduser()
    if _is_link(root_in):
        raise ValueError(f"symlink/junction path is not allowed: {root_in}")
    if not root_in.exists():
        raise FileNotFoundError(f"directory does not exist: {root_in}")
    if not root_in.is_dir():
        raise ValueError(f"not a directory: {root_in}")
    root = root_in.resolve(strict=True)

    file_count = 0
    directory_count = 0
    total_bytes = 0
    by_ext: dict[str, dict[str, Any]] = {}
    files: list[dict[str, Any]] = []

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        current = Path(dirpath)
        kept_dirs: list[str] = []
        for d in dirnames:
            dp = current / d
            rel_dir = dp.relative_to(root).as_posix()
            if _is_link(dp):
                raise ValueError(f"symlink/junction directory not allowed inside {root}: {rel_dir}")
            directory_count += 1
            kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for f in filenames:
            fp = current / f
            rel = fp.relative_to(root).as_posix()
            if _is_link(fp):
                raise ValueError(f"symlink/junction file not allowed inside {root}: {rel}")
            if not fp.is_file():
                raise ValueError(f"not a regular file inside {root}: {rel}")
            st = fp.stat()
            ext = fp.suffix.lower() or "(none)"
            bucket = by_ext.setdefault(
                ext,
                {"extension": ext, "file_count": 0, "size_bytes": 0, "largest_file_bytes": 0},
            )
            bucket["file_count"] += 1
            bucket["size_bytes"] += st.st_size
            bucket["largest_file_bytes"] = max(bucket["largest_file_bytes"], st.st_size)
            files.append({"path": rel, "size_bytes": st.st_size, "extension": ext})
            file_count += 1
            total_bytes += st.st_size

    files.sort(key=lambda e: (-e["size_bytes"], e["path"]))
    return {
        "schema_version": SCHEMA_VERSION,
        "path": str(root),
        "file_count": file_count,
        "total_bytes": total_bytes,
        "directory_count": directory_count,
        "by_extension": sorted(by_ext.values(), key=lambda e: (-e["size_bytes"], e["extension"])),
        "top_files": files[:top_n] if top_n else [],
        "top_limit": top_n,
    }


# ---------------------------------------------------------------------------
# Path / tree validation
# ---------------------------------------------------------------------------
def _prepare_paths(run_dir: str | Path, dest_dir: str | Path) -> tuple[Path, Path]:
    run_in = Path(run_dir).expanduser()
    dest_in = Path(dest_dir).expanduser()

    if _is_link(run_in):
        raise ValueError(f"run_dir must not be a symlink/junction: {run_in}")
    if not run_in.exists():
        raise FileNotFoundError(f"run_dir does not exist: {run_in}")
    if not run_in.is_dir():
        raise ValueError(f"run_dir is not a directory: {run_in}")
    run_root = run_in.resolve(strict=True)

    if _is_link(dest_in):
        raise ValueError(f"dest_dir must not be a symlink/junction: {dest_in}")
    if dest_in.exists() and not dest_in.is_dir():
        raise ValueError(f"dest_dir exists and is not a directory: {dest_in}")
    dest_root = dest_in.resolve(strict=False)

    if _same_path(dest_root, run_root):
        raise ValueError("dest_dir must not be the same as run_dir")
    if _is_within(dest_root, run_root):
        raise ValueError("dest_dir must not be inside run_dir")
    if _is_within(run_root, dest_root):
        raise ValueError("dest_dir must not be an ancestor of run_dir")
    return run_root, dest_root


def _scan_run_tree(
    run_root: Path,
    patterns: Sequence[str],
    max_keep_file_bytes: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Walk ``run_root`` without following links; hash every regular file."""
    kept: list[dict[str, Any]] = []
    raw: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(run_root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        current = Path(dirpath)
        for d in dirnames:
            dp = current / d
            rel_dir = dp.relative_to(run_root).as_posix()
            if _is_link(dp):
                raise ValueError(f"symlink/junction directory not allowed in run_dir: {rel_dir}")
            resolved_dir = dp.resolve(strict=True)
            if not _is_within(resolved_dir, run_root):
                raise ValueError(f"directory escapes run_dir: {rel_dir}")
        for f in filenames:
            fp = current / f
            rel = fp.relative_to(run_root).as_posix()
            if _is_link(fp):
                raise ValueError(f"symlink/junction file not allowed in run_dir: {rel}")
            try:
                resolved = fp.resolve(strict=True)
            except FileNotFoundError as exc:
                raise FileNotFoundError(f"file disappeared during scan: {rel}") from exc
            if not _is_within(resolved, run_root):
                raise ValueError(f"path escapes run_dir: {rel}")
            if not resolved.is_file():
                raise ValueError(f"not a regular file in run_dir: {rel}")
            size = resolved.stat().st_size
            matched = _matches_keep(rel, patterns)
            if matched and size <= max_keep_file_bytes:
                kept.append({"path": rel, "size_bytes": size, "sha256": sha256_file(resolved)})
            else:
                raw.append(
                    {
                        "path": rel,
                        "size_bytes": size,
                        "sha256": sha256_file(resolved),
                        "reason": "exceeds_max_keep_file_bytes" if matched else "pattern_mismatch",
                    }
                )
    kept.sort(key=lambda e: e["path"])
    raw.sort(key=lambda e: e["path"])
    return kept, raw


def _unsafe_rel_parts(rel_posix: str) -> tuple[str, ...]:
    pp = PurePosixPath(rel_posix)
    parts = tuple(pp.parts)
    if not parts or pp.is_absolute() or any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"unsafe relative path: {rel_posix!r}")
    if any("\\" in part or ":" in part for part in parts):
        raise ValueError(f"unsafe relative path: {rel_posix!r}")
    return parts


def _dest_path(dest_root: Path, rel_posix: str) -> Path:
    parts = _unsafe_rel_parts(rel_posix)
    path = dest_root.joinpath(*parts)
    # Reject symlinked/junction components along the existing destination chain.
    cur = dest_root
    if _is_link(cur):
        raise ValueError(f"dest_dir must not be a symlink/junction: {cur}")
    for part in parts:
        cur = cur / part
        if _is_link(cur):
            raise ValueError(f"symlink/junction not allowed inside dest_dir: {rel_posix}")
    resolved = path.resolve(strict=False)
    if not _is_within(resolved, dest_root):
        raise ValueError(f"destination path escapes dest_dir: {rel_posix!r}")
    return path


def _load_existing_manifest(manifest_path: Path, run_root: Path) -> dict[str, Any] | None:
    if _is_link(manifest_path):
        raise ValueError(f"existing manifest must not be a symlink/junction: {manifest_path}")
    if not manifest_path.exists():
        return None
    if not manifest_path.is_file():
        raise ValueError(f"existing manifest is not a regular file: {manifest_path}")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"existing manifest is unreadable: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("existing manifest has unsupported schema")
    recorded_run = data.get("run_dir")
    if not isinstance(recorded_run, str) or not recorded_run:
        raise ValueError("existing manifest lacks run_dir")
    try:
        recorded_root = Path(recorded_run).resolve(strict=False)
    except OSError as exc:
        raise ValueError(f"existing manifest run_dir is invalid: {exc}") from exc
    if not _same_path(recorded_root, run_root):
        raise ValueError("dest_dir already holds a manifest for a different run_dir")
    raw_files = data.get("raw_files")
    if not isinstance(raw_files, list):
        raise ValueError("existing manifest raw_files is not a list")
    for entry in raw_files:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("path"), str)
            or isinstance(entry.get("size_bytes"), bool)
            or not isinstance(entry.get("size_bytes"), int)
            or not isinstance(entry.get("sha256"), str)
        ):
            raise ValueError("existing manifest raw_files entry is malformed")
    return data


def _inspect_destination(
    dest_root: Path,
    kept_entries: Sequence[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Read-only conflict check; returns (entries_to_copy, already_present_paths)."""
    to_copy: list[dict[str, Any]] = []
    already_present: list[str] = []
    conflicts: list[str] = []
    for entry in kept_entries:
        dst = _dest_path(dest_root, entry["path"])
        if dst.exists():
            if not dst.is_file():
                raise ValueError(f"destination exists and is not a file: {entry['path']}")
            if (
                dst.stat().st_size == entry["size_bytes"]
                and sha256_file(dst) == entry["sha256"]
            ):
                already_present.append(entry["path"])
            else:
                conflicts.append(entry["path"])
        else:
            to_copy.append(entry)
    if conflicts:
        raise FileExistsError(
            "dest_dir already contains different content for: " + ", ".join(sorted(conflicts))
        )
    return to_copy, already_present


def _ensure_dir_chain(base: Path, rel_parts: Sequence[str]) -> Path:
    """Create ``base``/``rel_parts`` one component at a time, rejecting links."""
    if not base.exists():
        base.mkdir(parents=True, exist_ok=True)
    if _is_link(base) or not base.is_dir():
        raise ValueError(f"destination base is not a real directory: {base}")
    if not _same_path(base.resolve(strict=True), base):
        raise ValueError(f"destination base resolved unexpectedly: {base}")
    cur = base
    for part in rel_parts:
        cur = cur / part
        if _is_link(cur):
            raise ValueError(f"symlink/junction not allowed inside dest_dir: {cur}")
        if cur.exists():
            if not cur.is_dir():
                raise ValueError(f"destination component is not a directory: {cur}")
        else:
            cur.mkdir()
        if _is_link(cur) or not cur.is_dir():
            raise ValueError(f"destination component is not a real directory: {cur}")
        if not _is_within(cur.resolve(strict=True), base):
            raise ValueError(f"destination directory escapes dest_dir: {cur}")
    return cur


def _atomic_copy_verified(src: Path, dst: Path, expected_sha: str, expected_size: int) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=".compact_tmp_", suffix=".part", dir=str(dst.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        shutil.copyfile(src, tmp)
        if tmp.stat().st_size != expected_size or sha256_file(tmp) != expected_sha:
            raise RuntimeError(f"copied file verification failed for {src}")
        if _is_link(dst):
            raise ValueError(f"destination path became a symlink/junction: {dst}")
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Deletion helpers
# ---------------------------------------------------------------------------
def _raw_path(run_root: Path, rel_posix: str) -> Path:
    return run_root.joinpath(*_unsafe_rel_parts(rel_posix))


def _verify_raw_for_deletion(
    run_root: Path,
    dest_root: Path,
    entry: dict[str, Any],
    *,
    rehash: bool,
) -> Path:
    """Confirm a raw file is inside run_dir and unchanged; raises on any doubt."""
    rel = entry["path"]
    parts = _unsafe_rel_parts(rel)
    candidate = run_root.joinpath(*parts)
    cur = run_root
    for idx, part in enumerate(parts):
        cur = cur / part
        if _is_link(cur):
            raise ValueError(f"refusing to delete symlink/junction path: {rel}")
        if idx < len(parts) - 1:
            if not cur.is_dir():
                raise FileNotFoundError(f"raw parent directory missing: {rel}")
    try:
        resolved = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"raw file disappeared before deletion: {rel}") from exc
    if not _is_within(resolved, run_root):
        raise ValueError(f"refusing to delete path outside run_dir: {rel}")
    if _is_within(resolved, dest_root) or _same_path(resolved, dest_root):
        raise ValueError(f"refusing to delete path inside dest_dir: {rel}")
    if not resolved.is_file():
        raise ValueError(f"raw path is not a regular file: {rel}")
    st = resolved.stat()
    if st.st_size != int(entry["size_bytes"]):
        raise RuntimeError(f"raw file size changed before deletion: {rel}")
    if rehash:
        digest = sha256_file(resolved)
        if digest != entry["sha256"]:
            raise RuntimeError(f"raw file sha256 changed before deletion: {rel}")
    return resolved


def _unlink_raw(path: Path) -> None:
    os.unlink(path)


def _prune_empty_dirs(run_root: Path, deleted_rel_paths: Iterable[str]) -> list[str]:
    """Remove directories left empty by raw deletions (never ``run_root``)."""
    candidates: set[str] = set()
    for rel in deleted_rel_paths:
        parent = PurePosixPath(rel).parent
        while parent.parts:
            candidates.add(parent.as_posix())
            parent = parent.parent
    ordered = sorted(candidates, key=lambda p: (-len(PurePosixPath(p).parts), p))
    removed: list[str] = []
    for rel_dir in ordered:
        directory = run_root.joinpath(*PurePosixPath(rel_dir).parts)
        if _is_link(directory) or not directory.is_dir():
            continue
        if not _is_within(directory.resolve(strict=True), run_root):
            raise ValueError(f"refusing to prune directory outside run_dir: {rel_dir}")
        if not any(directory.iterdir()):
            directory.rmdir()
            removed.append(rel_dir)
    return removed


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------
def _manifest_payload(
    *,
    run_root: Path,
    dest_root: Path,
    patterns: Sequence[str],
    max_keep_file_bytes: int,
    delete_raw: bool,
    kept_entries: Sequence[dict[str, Any]],
    raw_by_path: dict[str, dict[str, Any]],
    removed_dirs: Sequence[str],
    state: str,
) -> dict[str, Any]:
    raw_list = [dict(raw_by_path[k]) for k in sorted(raw_by_path)]
    kept_list = [
        {"path": e["path"], "size_bytes": int(e["size_bytes"]), "sha256": e["sha256"]}
        for e in sorted(kept_entries, key=lambda x: x["path"])
    ]
    deleted = [e for e in raw_list if e.get("deleted") is True]
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": utc_now_iso(),
        "state": state,
        "run_dir": str(run_root),
        "dest_dir": str(dest_root),
        "keep_patterns": list(patterns),
        "max_keep_file_bytes": max_keep_file_bytes,
        "delete_raw": bool(delete_raw),
        "raw_files": raw_list,
        "kept_files": kept_list,
        "removed_empty_dirs": sorted(set(removed_dirs)),
        "summary": {
            "raw_file_count": len(raw_list),
            "raw_bytes": sum(int(e["size_bytes"]) for e in raw_list),
            "deleted_file_count": len(deleted),
            "deleted_bytes": sum(int(e["size_bytes"]) for e in deleted),
            "kept_file_count": len(kept_list),
            "kept_bytes": sum(int(e["size_bytes"]) for e in kept_list),
        },
    }


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=".manifest_tmp_", suffix=".json", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Main compaction API
# ---------------------------------------------------------------------------
def compact_run_dir(
    run_dir: str | Path,
    dest_dir: str | Path,
    keep_patterns: Sequence[str] = ("*.json", "*.csv", "*.md", "*.txt"),
    max_keep_file_bytes: int = 2_000_000,
    delete_raw: bool = True,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Compact one explicit solver run directory.

    Parameters mirror the module contract; see ``docs/workflows/artifact_retention.md``.
    ``dry_run=True`` (default) performs full validation and hashing but writes
    nothing.  With ``dry_run=False`` kept files are copied (and verified) to
    ``dest_dir`` preserving relative paths, ``raw_cleanup_manifest.json`` is
    written, and -- only when ``delete_raw=True`` -- non-kept raw files and the
    directories they empty are deleted from ``run_dir``.
    """
    patterns = _normalize_keep_patterns(keep_patterns)
    max_keep = _validate_max_keep_file_bytes(max_keep_file_bytes)
    delete_raw = bool(delete_raw)
    dry_run = bool(dry_run)

    run_root, dest_root = _prepare_paths(run_dir, dest_dir)
    manifest_path = dest_root / MANIFEST_NAME

    kept_entries, raw_entries = _scan_run_tree(run_root, patterns, max_keep)
    for entry in kept_entries:
        if entry["path"] == MANIFEST_NAME:
            raise ValueError(
                f"run_dir contains a kept file named {MANIFEST_NAME!r} that would collide with the manifest"
            )

    existing_manifest = _load_existing_manifest(manifest_path, run_root)
    to_copy, already_present = _inspect_destination(dest_root, kept_entries)

    kept_bytes = sum(e["size_bytes"] for e in kept_entries)
    raw_bytes = sum(e["size_bytes"] for e in raw_entries)
    summary: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "dry_run": dry_run,
        "delete_raw": delete_raw,
        "run_dir": str(run_root),
        "dest_dir": str(dest_root),
        "manifest_path": str(manifest_path),
        "keep_patterns": list(patterns),
        "max_keep_file_bytes": max_keep,
        "kept_file_count": len(kept_entries),
        "kept_bytes": kept_bytes,
        "kept_files": [
            {"path": e["path"], "size_bytes": e["size_bytes"], "sha256": e["sha256"]}
            for e in kept_entries
        ],
        "raw_file_count": len(raw_entries),
        "raw_bytes": raw_bytes,
        "raw_files": [
            {
                "path": e["path"],
                "size_bytes": e["size_bytes"],
                "sha256": e["sha256"],
                "reason": e["reason"],
            }
            for e in raw_entries
        ],
        "copied_files": [],
        "already_present_files": sorted(already_present),
        "deleted_file_count": 0,
        "deleted_bytes": 0,
        "deleted_files": [],
        "removed_empty_dirs": [],
        "manifest_written": False,
        "manifest_preserved": False,
        "status": "dry_run",
        "errors": [],
    }

    if dry_run:
        summary["manifest_preserved"] = existing_manifest is not None
        return summary

    # ------------------------------------------------------------------
    # Pre-deletion verification: any failure here aborts BEFORE any write
    # or unlink (kept copies and manifest have not been created yet).
    # ------------------------------------------------------------------
    if delete_raw and raw_entries:
        for entry in raw_entries:
            _verify_raw_for_deletion(run_root, dest_root, entry, rehash=True)

    # Re-check source-vs-dest conflicts right before creating anything.
    to_copy, already_present = _inspect_destination(dest_root, kept_entries)

    # ------------------------------------------------------------------
    # Copy kept files (atomic + hash-verified), preserving relative paths.
    # ------------------------------------------------------------------
    _ensure_dir_chain(dest_root, [])
    copied: list[str] = []
    for entry in to_copy:
        parts = _unsafe_rel_parts(entry["path"])
        parent = _ensure_dir_chain(dest_root, parts[:-1])
        dst = parent / parts[-1]
        if _is_link(dst):
            raise ValueError(f"destination path is a symlink/junction: {entry['path']}")
        if dst.exists():
            if (
                not dst.is_file()
                or dst.stat().st_size != entry["size_bytes"]
                or sha256_file(dst) != entry["sha256"]
            ):
                raise FileExistsError(f"destination changed during compaction: {entry['path']}")
            if entry["path"] not in already_present:
                already_present.append(entry["path"])
            continue
        src = run_root.joinpath(*parts)
        _atomic_copy_verified(src, dst, entry["sha256"], entry["size_bytes"])
        copied.append(entry["path"])
    already_present = sorted(set(already_present))

    # Merge previous manifest raw history (idempotent re-runs keep old records).
    previous_raw: dict[str, dict[str, Any]] = {}
    previous_removed: list[str] = []
    if existing_manifest is not None:
        for old in existing_manifest.get("raw_files", []):
            path_key = str(old["path"])
            previous_raw[path_key] = {
                "path": path_key,
                "size_bytes": int(old["size_bytes"]),
                "sha256": str(old["sha256"]),
                "reason": str(old.get("reason", "previous")),
                "deleted": bool(old.get("deleted", False)),
            }
        old_removed = existing_manifest.get("removed_empty_dirs")
        if isinstance(old_removed, list):
            previous_removed = [str(x) for x in old_removed]

    # Fast path: already compacted, manifest exists, nothing new to copy.
    if existing_manifest is not None and not raw_entries and not copied:
        summary.update(
            {
                "already_present_files": already_present,
                "manifest_preserved": True,
                "manifest_written": False,
                "status": "already_compacted",
            }
        )
        return summary

    raw_by_path: dict[str, dict[str, Any]] = dict(previous_raw)
    for entry in raw_entries:
        raw_by_path[entry["path"]] = {
            "path": entry["path"],
            "size_bytes": entry["size_bytes"],
            "sha256": entry["sha256"],
            "reason": entry["reason"],
            "deleted": False,
        }

    def build_payload(state: str, removed_now: Sequence[str]) -> dict[str, Any]:
        all_removed = sorted(set(previous_removed) | set(removed_now))
        return _manifest_payload(
            run_root=run_root,
            dest_root=dest_root,
            patterns=patterns,
            max_keep_file_bytes=max_keep,
            delete_raw=delete_raw,
            kept_entries=kept_entries,
            raw_by_path=raw_by_path,
            removed_dirs=all_removed,
            state=state,
        )

    manifest_written = False
    removed_now: list[str] = []
    deleted_files: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    if raw_entries and delete_raw:
        # Record raw hashes before any unlink so an interrupted run stays traceable.
        _write_json_atomic(manifest_path, build_payload("deletion_pending", []))
        manifest_written = True
        for entry in raw_entries:
            rel = entry["path"]
            try:
                target = _verify_raw_for_deletion(run_root, dest_root, entry, rehash=False)
                _unlink_raw(target)
            except Exception as exc:  # stop at first failure; record what happened
                errors.append({"path": rel, "error": f"{type(exc).__name__}: {exc}"})
                break
            raw_by_path[rel]["deleted"] = True
            deleted_files.append(
                {"path": rel, "size_bytes": entry["size_bytes"], "sha256": entry["sha256"]}
            )
        try:
            removed_now = _prune_empty_dirs(run_root, [e["path"] for e in deleted_files])
        except Exception as exc:
            errors.append({"path": "<empty-dir-prune>", "error": f"{type(exc).__name__}: {exc}"})
        state = "compacted" if not errors else "partial_error"
        _write_json_atomic(manifest_path, build_payload(state, removed_now))
        if errors:
            raise RuntimeError(
                "raw cleanup incomplete: "
                + "; ".join(f"{e['path']}: {e['error']}" for e in errors)
            )
        status = "compacted"
    elif raw_entries:
        _write_json_atomic(manifest_path, build_payload("retained", []))
        manifest_written = True
        status = "recorded"
    else:
        _write_json_atomic(manifest_path, build_payload("kept_only", []))
        manifest_written = True
        status = "kept_only"

    summary.update(
        {
            "copied_files": sorted(copied),
            "already_present_files": already_present,
            "deleted_files": deleted_files,
            "deleted_file_count": len(deleted_files),
            "deleted_bytes": sum(int(e["size_bytes"]) for e in deleted_files),
            "removed_empty_dirs": removed_now,
            "manifest_written": manifest_written,
            "manifest_preserved": False,
            "status": status,
            "errors": errors,
        }
    )
    return summary


def compact_many(
    run_dirs: Sequence[str | Path],
    dest_root: str | Path,
    keep_patterns: Sequence[str] = ("*.json", "*.csv", "*.md", "*.txt"),
    max_keep_file_bytes: int = 2_000_000,
    delete_raw: bool = True,
    dry_run: bool = True,
    fail_fast: bool = False,
) -> dict[str, Any]:
    """Compact multiple explicit run dirs into ``dest_root/<run_dir_name>``.

    ``dest_root`` must be disjoint from every run dir.  Per-run errors are
    collected in ``errors`` (unless ``fail_fast=True``); failed runs never
    receive deletion side effects from other runs.
    """
    pattern_tuple = _normalize_keep_patterns(keep_patterns)
    max_keep = _validate_max_keep_file_bytes(max_keep_file_bytes)
    delete_raw = bool(delete_raw)
    dry_run = bool(dry_run)

    run_list = [Path(r).expanduser() for r in run_dirs]
    if not run_list:
        raise ValueError("run_dirs must not be empty")
    dest_in = Path(dest_root).expanduser()
    if _is_link(dest_in):
        raise ValueError(f"dest_root must not be a symlink/junction: {dest_in}")
    if dest_in.exists() and not dest_in.is_dir():
        raise ValueError(f"dest_root exists and is not a directory: {dest_in}")
    dest_base = dest_in.resolve(strict=False)

    for run in run_list:
        run_resolved = run.resolve(strict=False)
        if _same_path(dest_base, run_resolved) or _is_within(dest_base, run_resolved):
            raise ValueError(f"dest_root must not be inside run_dir: {run}")
        if _is_within(run_resolved, dest_base):
            raise ValueError(f"dest_root must not be an ancestor of run_dir: {run}")

    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    used_names: set[str] = set()
    for run in run_list:
        base_name = run.resolve(strict=False).name or "run"
        name = base_name
        suffix = 2
        while name.lower() in used_names:
            name = f"{base_name}_{suffix}"
            suffix += 1
        used_names.add(name.lower())
        dest = dest_base / name
        try:
            results.append(
                compact_run_dir(
                    run,
                    dest,
                    keep_patterns=pattern_tuple,
                    max_keep_file_bytes=max_keep,
                    delete_raw=delete_raw,
                    dry_run=dry_run,
                )
            )
        except Exception as exc:
            if fail_fast:
                raise
            errors.append(
                {
                    "run_dir": str(run),
                    "dest_dir": str(dest),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    return {
        "schema_version": SCHEMA_VERSION,
        "dry_run": dry_run,
        "delete_raw": delete_raw,
        "dest_root": str(dest_base),
        "totals": {
            "run_count": len(run_list),
            "compacted_run_count": len(results),
            "error_count": len(errors),
            "kept_bytes": sum(int(r["kept_bytes"]) for r in results),
            "raw_bytes": sum(int(r["raw_bytes"]) for r in results),
            "deleted_bytes": sum(int(r["deleted_bytes"]) for r in results),
        },
        "runs": results,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Audit or compact solver run directories: keep small JSON/CSV/MD/TXT files in a "
            "separate dest_dir, record raw files with SHA-256 in raw_cleanup_manifest.json, "
            "and optionally delete raw files only with --apply."
        )
    )
    parser.add_argument("--audit", metavar="PATH", help="read-only directory audit (writes nothing)")
    parser.add_argument("--top", type=int, default=20, help="number of top files shown by --audit (default: 20)")
    parser.add_argument("--run-dir", nargs="+", metavar="DIR", help="explicit run directory/directories to compact")
    parser.add_argument("--dest-dir", metavar="DIR", help="destination directory (or root with multiple --run-dir)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", dest="apply", action="store_false", help="preview only; writes nothing (default)")
    mode.add_argument(
        "--apply",
        dest="apply",
        action="store_true",
        help="copy kept files, write manifest and delete raw files (unless --no-delete-raw)",
    )
    parser.set_defaults(apply=False)
    parser.add_argument(
        "--keep-pattern",
        action="append",
        metavar="GLOB",
        help="repeatable keep glob (default: *.json *.csv *.md *.txt)",
    )
    parser.add_argument(
        "--max-keep-file-bytes",
        type=int,
        default=DEFAULT_MAX_KEEP_FILE_BYTES,
        help=f"maximum size of a kept file in bytes (default: {DEFAULT_MAX_KEEP_FILE_BYTES})",
    )
    parser.add_argument(
        "--no-delete-raw",
        action="store_true",
        help="with --apply: copy kept files and write manifest but keep raw files",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.audit:
        if args.run_dir or args.dest_dir:
            parser.error("--audit cannot be combined with --run-dir/--dest-dir")
        try:
            report = audit_directory(args.audit, top_n=args.top)
        except Exception as exc:
            print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False), file=sys.stderr)
            return 1
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    if not args.run_dir or not args.dest_dir:
        parser.error("--run-dir and --dest-dir are required (or use --audit PATH)")

    patterns = tuple(args.keep_pattern) if args.keep_pattern else DEFAULT_KEEP_PATTERNS
    dry_run = not args.apply
    delete_raw = not args.no_delete_raw
    try:
        if len(args.run_dir) == 1:
            result = compact_run_dir(
                args.run_dir[0],
                args.dest_dir,
                keep_patterns=patterns,
                max_keep_file_bytes=args.max_keep_file_bytes,
                delete_raw=delete_raw,
                dry_run=dry_run,
            )
            failed = False
        else:
            result = compact_many(
                args.run_dir,
                args.dest_dir,
                keep_patterns=patterns,
                max_keep_file_bytes=args.max_keep_file_bytes,
                delete_raw=delete_raw,
                dry_run=dry_run,
            )
            failed = bool(result.get("errors"))
    except Exception as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
