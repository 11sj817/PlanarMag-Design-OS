"""Persistent, thread-safe task engine for PM-DOS Studio V1.

Stdlib + sqlite3 only.  The engine stores its state in
``<workspace>/tasks.sqlite3`` (WAL mode), per-job work directories under
``<workspace>/jobs/<job_id>/`` and cross-process resource locks under
``<workspace>/locks/``.  It never launches a solver, RPC client or network
call by itself: handlers are registered by the caller (the Studio web server
or a test).  Hardware status is always NOT_RELEASED; a SUCCEEDED job only
records what its synthetic/registered handler returned.

Public API (stable names expected by the Studio web server):
    TaskEngine(workspace_dir, max_workers=1, resource_check=None)
    register_handler, submit, start, shutdown, list_jobs, get_job, get_logs,
    pause, resume, cancel, retry, wait, acquire_lock, release_lock,
    cleanup_workdir, diagnose_failure

CLI:
    python -m planarmag.studio.tasks --workspace <dir> list|show|logs|pause|
        resume|cancel|retry|diagnose ...
"""
from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import math
import os
import queue
import re
import shutil
import sqlite3
import stat
import sys
import threading
import time
import traceback
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

__all__ = [
    "TaskEngine",
    "JobContext",
    "TaskCancelled",
    "TaskTimeout",
    "TaskSuspended",
    "STATUSES",
    "ACTIVE_STATUSES",
    "TERMINAL_STATUSES",
    "HARDWARE",
    "main",
]

SCHEMA_VERSION = "1"
HARDWARE = "NOT_RELEASED"
STATUSES = ("PENDING", "RUNNING", "PAUSED", "SUCCEEDED", "FAILED", "CANCELLED", "BLOCKED")
ACTIVE_STATUSES = ("PENDING", "RUNNING", "PAUSED", "BLOCKED")
TERMINAL_STATUSES = ("SUCCEEDED", "FAILED", "CANCELLED")
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_SCHEDULER_TICK_S = 0.03
_PAUSE_POLL_S = 0.025
_SHUTDOWN_SCHEDULER_JOIN_S = 0.5
_LOG_MESSAGE_LIMIT = 8000
_TRACEBACK_LIMIT = 4000


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def canonical_json(value: Any) -> str:
    """Canonical JSON used for dedupe hashing and persisted JSON columns."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _json_loads(raw: Any, default: Any = None) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _json_dumps(value: Any, *, sort_keys: bool = False) -> str:
    """JSON-serialise a value, degrading exotic objects to a readable string."""
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=sort_keys)
    except (TypeError, ValueError):
        try:
            return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=sort_keys, default=str)
        except (TypeError, ValueError):
            return json.dumps({"unserializable": repr(value)[:500]}, ensure_ascii=False, sort_keys=sort_keys)


def _safe_rollback(db: sqlite3.Connection) -> None:
    try:
        db.execute("ROLLBACK")
    except sqlite3.Error:
        pass


def _traceback_summary(tb: str, *, max_lines: int = 8, max_chars: int = 2400) -> str:
    lines = [line for line in (tb or "").strip().splitlines() if line.strip()]
    if not lines:
        return ""
    summary = "\n".join(lines[-max_lines:])
    if len(summary) > max_chars:
        summary = summary[-max_chars:]
    return summary


def _extract_lock_names(params: Mapping[str, Any]) -> list[str]:
    raw = params.get("resource_lock") if isinstance(params, Mapping) else None
    if raw is None:
        return []
    if isinstance(raw, str):
        names = [raw]
    elif isinstance(raw, (list, tuple)):
        names = list(raw)
    else:
        raise ValueError("params['resource_lock'] must be a string or a list of strings")
    cleaned: list[str] = []
    for name in names:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("resource_lock entries must be non-empty strings")
        if len(name) > 200 or any(ord(ch) < 32 for ch in name):
            raise ValueError(f"invalid resource_lock name: {name!r}")
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


def _pid_alive(pid: Any) -> bool:
    """Best-effort liveness probe for a process id (no signal is delivered)."""
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == 259  # STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _try_os_lock(handle: Any) -> None:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _release_os_lock(handle: Any) -> None:
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


class _LockHandle:
    __slots__ = ("name", "path", "file", "owner_thread", "job_id", "acquired_at")

    def __init__(self, name: str, path: Path, file_obj: Any, job_id: str | None, acquired_at: str):
        self.name = name
        self.path = path
        self.file = file_obj
        self.owner_thread = threading.get_ident()
        self.job_id = job_id
        self.acquired_at = acquired_at


# ---------------------------------------------------------------------------
# Cooperative control-flow signals (BaseException so broad ``except Exception``
# blocks inside handlers do not swallow cancellation/pause suspension).
# ---------------------------------------------------------------------------
class TaskCancelled(BaseException):
    """Raised inside a handler context when the job has been cancelled."""


class TaskTimeout(BaseException):
    """Raised inside a handler context when timeout_s has elapsed."""


class TaskSuspended(BaseException):
    """Internal: engine shut down while the job was paused (state stays PAUSED)."""


# ---------------------------------------------------------------------------
# Failure diagnosis (Chinese category + advice, keyword driven)
# ---------------------------------------------------------------------------
_DIAG_RULES: list[dict[str, Any]] = [
    {
        "code": "license",
        "category": "许可证/授权问题",
        "patterns": [r"\blicen[cs](?:e|es|ing|ed)?\b", r"\bflexlm\b", r"\bentitlement\b", r"not authorized",
                     r"许可证", r"授权"],
        "advice": "许可证或授权不可用：检查求解器许可证服务器、授权文件与环境变量，并确认许可证未被其他任务占用；恢复后 resume/retry，不要伪造通过。",
        "suggestions": ["确认许可证服务器/授权文件与环境变量可用", "确认许可证未被其他求解器任务占用",
                        "恢复后调用 resume/retry，保留失败 receipt，禁止伪造通过"],
    },
    {
        "code": "memory",
        "category": "内存不足",
        "patterns": [r"out of memory", r"\boom\b", r"memoryerror", r"memory allocation", r"cannot allocate",
                     r"not enough memory", r"bad_alloc", r"\bmemory\b", r"内存不足", r"内存不够"],
        "advice": "内存不足：关闭或等待占用内存的外部求解器/进程，降低网格、扫描或批处理规模后 resume/retry；不要把资源不足当作已通过。",
        "suggestions": ["释放内存或减少并发任务（如关闭其他求解器实例）", "降低网格密度、扫描点数或批处理规模",
                        "确认空闲内存满足要求后再 resume/retry"],
    },
    {
        "code": "lock",
        "category": "资源锁冲突",
        "patterns": [r"\block(?:ed|ing)?\b", r"lockfile", r"could not acquire", r"already in use", r"resource busy",
                     r"\bbusy\b", r"锁", r"占用"],
        "advice": "资源锁冲突：同一求解器/资源正被其他任务占用，等待占用任务结束或检查僵尸进程与残留锁；不要并行启动同一求解器，锁释放后任务会自动重试。",
        "suggestions": ["等待占用该资源的任务结束，不要并行启动同一求解器", "检查是否有僵尸进程或残留锁文件",
                        "锁释放后调度器会自动重试等待中的任务"],
    },
    {
        "code": "killed",
        "category": "进程被终止/中断",
        "patterns": [r"\bkilled\b", r"\bterminated\b", r"\bsigkill\b", r"\bsigterm\b", r"\baborted\b",
                     r"\binterrupted\b", r"crash(?:ed)?\b", r"exited unexpectedly", r"被终止", r"中断"],
        "advice": "进程被终止或被引擎重启中断：确认没有残留求解器进程与锁，检查是否被外部超时/内存压力终止；使用 resume(id)（中断）或 retry(id)（失败），checkpoint 与 workdir 已保留。",
        "suggestions": ["确认没有残留求解器进程或锁文件", "检查系统内存/外部超时是否导致进程被终止",
                        "中断任务用 resume(id)，失败任务用 retry(id)，从 checkpoint 继续"],
    },
    {
        "code": "connection",
        "category": "连接/RPC 失败",
        "patterns": [r"connection", r"\bconnect(?:ing|ed)?\b", r"\brpc\b", r"\bsocket\b", r"\bport\b", r"refused",
                     r"unreachable", r"reset by peer", r"\bnetwork\b", r"连接", r"无法连接"],
        "advice": "连接或 RPC 失败：确认求解器服务/端口正在监听、本机 RPC 可达，不要盲目重复启动；服务恢复后再 resume/retry。",
        "suggestions": ["确认求解器服务/端口已启动并监听（如 PLECS RPC）", "避免重复拉起求解器进程或干扰已有会话",
                        "服务恢复后再 resume/retry，并保留失败日志"],
    },
    {
        "code": "timeout",
        "category": "任务超时",
        "patterns": [r"timeout", r"timed out", r"time out", r"deadline", r"超时"],
        "advice": "任务超时：增大 timeout_s、拆分任务或减少单次工作量，并让处理器定期调用 ctx.checkpoint()/ctx.should_cancel()；确认残留求解器进程结束后再 retry。",
        "suggestions": ["增大 timeout_s 或拆分任务/减少单次工作量", "让处理器周期性调用 ctx.checkpoint()/ctx.wait_if_paused()",
                        "确认超时后没有残留进程/锁，再用 retry(id) 或 resume(id)"],
    },
]
_UNKNOWN_DIAGNOSIS = {
    "category": "未知错误",
    "code": "unknown",
    "advice": "未匹配到 timeout/memory/license/lock/killed/connection 等已知模式：请查看任务日志与 traceback，核对输入参数与处理器实现，保留失败 receipt 后再 resume/retry；不得伪造通过。",
    "suggestions": ["查看任务日志与 traceback 定位异常", "核对输入参数与处理器实现",
                    "修复后调用 retry(id) 或 resume(id)，保留失败 receipt"],
}


def _diagnose_haystack(parts: Iterable[str]) -> dict[str, Any]:
    haystack = "\n".join(str(p) for p in parts if p)
    best_rule: dict[str, Any] | None = None
    best_matched: list[str] = []
    best_score = 0
    for rule in _DIAG_RULES:
        matched: list[str] = []
        seen_lower: set[str] = set()
        for pattern in rule["patterns"]:
            for m in re.finditer(pattern, haystack, re.IGNORECASE):
                token = m.group(0)
                low = token.lower()
                if low not in seen_lower:
                    seen_lower.add(low)
                    matched.append(token)
        score = len(matched)
        if score > best_score:
            best_score = score
            best_rule = rule
            best_matched = matched
    if best_rule is None:
        diag = dict(_UNKNOWN_DIAGNOSIS)
        diag["suggestions"] = list(_UNKNOWN_DIAGNOSIS["suggestions"])
        diag["matched"] = []
        diag["evidence"] = []
        diag["hardware"] = HARDWARE
        return diag
    lowered = [tok.lower() for tok in best_matched]
    evidence: list[str] = []
    for line in haystack.splitlines():
        low = line.lower()
        if any(tok in low for tok in lowered):
            text = line.strip()
            if text:
                evidence.append(text[:240])
                if len(evidence) >= 3:
                    break
    return {
        "category": best_rule["category"],
        "code": best_rule["code"],
        "advice": best_rule["advice"],
        "suggestions": list(best_rule["suggestions"]),
        "matched": best_matched,
        "evidence": evidence,
        "hardware": HARDWARE,
    }


# ---------------------------------------------------------------------------
# Job context handed to handlers
# ---------------------------------------------------------------------------
class JobContext:
    """Execution context for one attempt of one job.

    Attributes: ``workdir`` (pathlib.Path inside workspace/jobs/<job_id>/),
    ``job_id``, ``round``, ``attempt``, ``params``, ``checkpoint_value``.
    """

    def __init__(self, engine: "TaskEngine", job: dict[str, Any], *, round_no: int, attempt: int,
                 receipt_id: int, runner_id: str, deadline_mono: float | None, timeout_s: float | None,
                 workdir: Path, lock_names: list[str]):
        self._engine = engine
        self.job_id: str = job["id"]
        self.round = round_no
        self.attempt = attempt
        self.max_attempts = int(job["max_attempts"])
        self.receipt_id = receipt_id
        self.runner_id = runner_id
        self.timeout_s = timeout_s
        self.token = f"{job['id']}|{round_no}|{attempt}"
        self.params = job.get("params") or {}
        self.workdir: Path = workdir
        self.lock_names: list[str] = list(lock_names)
        self.checkpoint_value: Any = job.get("checkpoint")
        self._deadline_mono = deadline_mono
        self._started_mono = time.monotonic()
        self._wake = threading.Event()
        self._pause_lock = threading.Lock()
        self._paused_at: float | None = None
        self._timed_out = False
        self._handler_done = False
        self._suspended = False
        self._cancel_abort = False

    # -- timeouts / cancellation -------------------------------------------
    def _timeout_error(self) -> str:
        return f"timeout after {self.timeout_s:g}s (attempt {self.attempt}/{self.max_attempts})"

    def deadline_exceeded(self) -> bool:
        return (self._deadline_mono is not None and self._paused_at is None
                and time.monotonic() >= self._deadline_mono)

    def _check_timeout(self) -> None:
        if self._timed_out:
            raise TaskTimeout(self._timeout_error())
        if self.deadline_exceeded():
            raise TaskTimeout(self._timeout_error())

    def _guard_active(self) -> None:
        if self._timed_out:
            raise TaskTimeout(self._timeout_error())
        if self._suspended:
            raise TaskSuspended("engine is shutting down while paused")
        self._check_timeout()

    def should_cancel(self) -> bool:
        if self._timed_out:
            return True
        if self._cancel_abort:
            return True
        return self._engine._flag(self.job_id, "cancel_requested")

    def should_pause(self) -> bool:
        if self._timed_out or self._cancel_abort:
            return False
        return self._engine._flag(self.job_id, "pause_requested")

    def check_timeout(self) -> None:
        """Raise TaskTimeout if timeout_s has elapsed (optional explicit check)."""
        self._check_timeout()

    def wait_if_paused(self) -> bool:
        """Cooperative pause point.

        If a pause was requested, transitions the job to PAUSED and blocks until
        resume() clears the request (then back to RUNNING in the same attempt).
        Raises TaskCancelled if cancelled and TaskSuspended if the engine shuts
        down while paused (job remains PAUSED for a later resume).
        """
        paused_once = False
        while True:
            if self._timed_out:
                raise TaskTimeout(self._timeout_error())
            if self.should_cancel():
                raise TaskCancelled("task cancelled")
            if self._paused_at is None:
                if not self._engine._flag(self.job_id, "pause_requested"):
                    return paused_once
                with self._pause_lock:
                    if self._paused_at is None:
                        if self._timed_out:
                            raise TaskTimeout(self._timeout_error())
                        if self._engine._flag(self.job_id, "cancel_requested"):
                            raise TaskCancelled("task cancelled")
                        if not self._engine._flag(self.job_id, "pause_requested"):
                            return paused_once
                        self._paused_at = time.monotonic()
                        self._engine._ctx_enter_paused(self)
                        paused_once = True
            if self._engine._stopping:
                raise TaskSuspended("engine is shutting down while paused")
            self._wake.wait(_PAUSE_POLL_S)
            self._wake.clear()
            if self._engine._stopping:
                raise TaskSuspended("engine is shutting down while paused")
            if self._timed_out:
                raise TaskTimeout(self._timeout_error())
            if self.should_cancel():
                raise TaskCancelled("task cancelled")
            if not self._engine._flag(self.job_id, "pause_requested"):
                self._leave_pause(clear_flag=False)

    def _leave_pause(self, *, clear_flag: bool) -> bool:
        """Leaves paused state (resume path).  Returns True if it was paused."""
        with self._pause_lock:
            elapsed: float | None = None
            if self._paused_at is not None:
                elapsed = max(0.0, time.monotonic() - self._paused_at)
                self._paused_at = None
                if self._deadline_mono is not None:
                    self._deadline_mono += elapsed
            was_paused = elapsed is not None
            if was_paused or clear_flag:
                self._engine._ctx_mark_resumed(self, elapsed or 0.0, clear_flag)
        return was_paused

    # -- persistence helpers ------------------------------------------------
    def log(self, level: str, msg: Any) -> None:
        """Append a log line for this job (persisted in SQLite)."""
        self._guard_active()
        self._engine._job_log(self.job_id, level, msg)

    def checkpoint(self, value: Any) -> None:
        """Persist a JSON-serialisable checkpoint for this job."""
        self._guard_active()
        try:
            payload = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise TypeError(f"checkpoint value is not JSON-serializable: {exc}") from exc
        self._engine._set_checkpoint(self, payload)
        self.checkpoint_value = json.loads(payload)

    def get_checkpoint(self) -> Any:
        """Return the latest persisted checkpoint (also available as job['checkpoint'])."""
        job = self._engine.get_job(self.job_id)
        if job is not None:
            self.checkpoint_value = job.get("checkpoint")
        return self.checkpoint_value


# ---------------------------------------------------------------------------
# Task engine
# ---------------------------------------------------------------------------
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        params TEXT NOT NULL,
        dedupe_key TEXT NOT NULL,
        custom_key TEXT,
        status TEXT NOT NULL,
        result TEXT,
        error TEXT,
        diagnosis TEXT,
        checkpoint TEXT,
        metadata TEXT,
        timeout_s REAL,
        max_attempts INTEGER NOT NULL DEFAULT 1,
        attempts INTEGER NOT NULL DEFAULT 0,
        round INTEGER NOT NULL DEFAULT 1,
        held INTEGER NOT NULL DEFAULT 0,
        forced INTEGER NOT NULL DEFAULT 0,
        pause_requested INTEGER NOT NULL DEFAULT 0,
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        interrupted INTEGER NOT NULL DEFAULT 0,
        blocked_kind TEXT,
        blocked_reason TEXT,
        waiting_for TEXT,
        resource_status TEXT,
        runner_id TEXT,
        runner_pid INTEGER,
        deadline_epoch REAL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_jobs_dedupe ON jobs(dedupe_key)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)",
    """CREATE TABLE IF NOT EXISTS job_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL,
        ts TEXT NOT NULL,
        level TEXT NOT NULL,
        message TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_job_logs_job ON job_logs(job_id, id)",
    """CREATE TABLE IF NOT EXISTS job_locks (
        name TEXT PRIMARY KEY,
        owner_id TEXT,
        pid INTEGER,
        job_id TEXT,
        acquired_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS job_attempts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL,
        round INTEGER NOT NULL,
        attempt INTEGER NOT NULL,
        status TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        elapsed_s REAL,
        error TEXT,
        traceback TEXT,
        worker_pid INTEGER,
        runner_id TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_job_attempts_job ON job_attempts(job_id, id)",
    "CREATE TABLE IF NOT EXISTS studio_meta (key TEXT PRIMARY KEY, value TEXT)",
)


class TaskEngine:
    """Persistent job queue + worker pool backed by SQLite and file locks.

    One active engine instance per workspace is the supported production
    topology (the Studio web server).  Concurrent ``submit`` calls from other
    engines/processes are still deduplicated through SQLite transactions; any
    RUNNING job whose runner differs from the starting engine is recovered as
    BLOCKED (interrupted, resumable) when an engine starts.
    """

    def __init__(self, workspace_dir: str | os.PathLike[str], max_workers: int = 1,
                 resource_check: Callable[..., Any] | None = None):
        if isinstance(max_workers, bool) or not isinstance(max_workers, int) or max_workers < 1:
            raise ValueError("max_workers must be an integer >= 1")
        if resource_check is not None and not callable(resource_check):
            raise TypeError("resource_check must be callable or None")
        self.workspace = Path(workspace_dir).expanduser().resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.jobs_dir = self.workspace / "jobs"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.locks_dir = self.workspace / "locks"
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.workspace / "tasks.sqlite3"
        self.max_workers = max_workers
        self.resource_check = resource_check
        self._rc_cache: tuple[Any, bool] | None = None

        self._owner_id = f"{os.getpid()}-{uuid.uuid4().hex[:12]}"
        self._runner_id = f"{self._owner_id}-g0"
        self._generation = 0

        self._db_lock = threading.RLock()
        self._db: sqlite3.Connection | None = None

        self._handlers_lock = threading.Lock()
        self._handlers: dict[str, Callable[[dict[str, Any], JobContext], Any]] = {}
        self._warned_missing: set[str] = set()

        self._cv = threading.Condition()
        self._started = False
        self._stopping = False
        self._inflight: dict[str, JobContext] = {}
        self._active_ctx: dict[str, JobContext] = {}
        self._active_by_job: dict[str, JobContext] = {}
        self._queue: queue.Queue[Any] | None = None
        self._scheduler_thread: threading.Thread | None = None
        self._worker_threads: list[threading.Thread] = []

        self._lifecycle_lock = threading.Lock()
        self._lock_mutex = threading.Lock()
        self._held_locks: dict[str, _LockHandle] = {}

        with self._db_lock:
            self._ensure_db_locked()

    # ------------------------------------------------------------------
    # SQLite plumbing
    # ------------------------------------------------------------------
    def _ensure_db_locked(self) -> sqlite3.Connection:
        if self._db is None:
            conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=10000")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            for stmt in _SCHEMA:
                conn.execute(stmt)
            conn.execute(
                "INSERT OR IGNORE INTO studio_meta(key, value) VALUES('schema_version', ?)", (SCHEMA_VERSION,)
            )
            self._db = conn
        return self._db

    @contextmanager
    def _write_tx(self):
        with self._db_lock:
            db = self._ensure_db_locked()
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                _safe_rollback(db)
                raise
            else:
                db.execute("COMMIT")

    def _close_db(self) -> None:
        with self._db_lock:
            if self._db is not None:
                try:
                    self._db.close()
                finally:
                    self._db = None

    def _log_locked(self, job_id: str, level: str, message: Any, ts: str | None = None) -> int:
        db = self._ensure_db_locked()
        level_u = str(level or "INFO").upper()[:16]
        msg = str(message)
        if len(msg) > _LOG_MESSAGE_LIMIT:
            msg = msg[:_LOG_MESSAGE_LIMIT] + "…[truncated]"
        cur = db.execute(
            "INSERT INTO job_logs(job_id, ts, level, message) VALUES (?,?,?,?)",
            (job_id, ts or _utcnow(), level_u, msg),
        )
        return int(cur.lastrowid)

    def _job_log(self, job_id: str, level: str, message: Any) -> int:
        with self._db_lock:
            return self._log_locked(job_id, level, message)

    def _flag(self, job_id: str, name: str) -> bool:
        if name not in ("cancel_requested", "pause_requested"):
            raise ValueError("unsupported flag")
        with self._db_lock:
            db = self._ensure_db_locked()
            row = db.execute(f"SELECT {name} FROM jobs WHERE id=?", (job_id,)).fetchone()
            return bool(row[name]) if row is not None else False

    # ------------------------------------------------------------------
    # Row decoding
    # ------------------------------------------------------------------
    def _job_workdir(self, job_id: str) -> Path:
        root = self.jobs_dir.resolve()
        target = (root / job_id).resolve()
        if target.parent != root or target.name != job_id:
            raise ValueError(f"invalid job id for workdir: {job_id!r}")
        return target

    def _receipts_locked(self, db: sqlite3.Connection, job_id: str) -> list[dict[str, Any]]:
        rows = db.execute("SELECT * FROM job_attempts WHERE job_id=? ORDER BY id ASC", (job_id,)).fetchall()
        return [
            {
                "id": r["id"],
                "job_id": r["job_id"],
                "round": r["round"],
                "attempt": r["attempt"],
                "status": r["status"],
                "started_at": r["started_at"],
                "finished_at": r["finished_at"],
                "elapsed_s": r["elapsed_s"],
                "error": r["error"],
                "traceback": r["traceback"],
                "worker_pid": r["worker_pid"],
                "runner_id": r["runner_id"],
            }
            for r in rows
        ]

    def _decode_job_row(self, row: sqlite3.Row, *, with_receipts: bool = False) -> dict[str, Any]:
        job: dict[str, Any] = {
            "id": row["id"],
            "kind": row["kind"],
            "params": _json_loads(row["params"], {}),
            "key": row["custom_key"],
            "dedupe_key": row["dedupe_key"],
            "status": row["status"],
            "result": _json_loads(row["result"], None),
            "error": row["error"],
            "diagnosis": _json_loads(row["diagnosis"], None),
            "checkpoint": _json_loads(row["checkpoint"], None),
            "metadata": _json_loads(row["metadata"], None),
            "timeout_s": row["timeout_s"],
            "max_attempts": row["max_attempts"],
            "attempts": row["attempts"],
            "round": row["round"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "runner_pid": row["runner_pid"],
            "pause_requested": bool(row["pause_requested"]),
            "cancel_requested": bool(row["cancel_requested"]),
            "held": bool(row["held"]),
            "interrupted": bool(row["interrupted"]),
            "forced": bool(row["forced"]),
            "blocked_kind": row["blocked_kind"],
            "blocked_reason": row["blocked_reason"],
            "waiting_for": _json_loads(row["waiting_for"], []) or [],
            "resource_status": _json_loads(row["resource_status"], None),
            "workdir": str(self._job_workdir(row["id"])),
            "hardware": HARDWARE,
        }
        if with_receipts:
            with self._db_lock:
                job["receipts"] = self._receipts_locked(self._ensure_db_locked(), row["id"])
        return job

    # ------------------------------------------------------------------
    # Public read API
    # ------------------------------------------------------------------
    def get_job(self, id: str) -> dict[str, Any] | None:
        job_id = id
        if not isinstance(job_id, str):
            return None
        with self._db_lock:
            db = self._ensure_db_locked()
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                return None
            return self._decode_job_row(row, with_receipts=True)

    def list_jobs(self, limit: int = 100, status: str | None = None, kind: str | None = None) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError("limit must be an integer >= 0")
        if status is not None and status not in STATUSES:
            raise ValueError(f"unknown status filter: {status!r}")
        if limit == 0:
            return []
        sql = "SELECT * FROM jobs"
        clauses: list[str] = []
        args: list[Any] = []
        if status is not None:
            clauses.append("status=?")
            args.append(status)
        if kind is not None:
            clauses.append("kind=?")
            args.append(kind)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY rowid DESC LIMIT ?"
        args.append(limit)
        with self._db_lock:
            db = self._ensure_db_locked()
            rows = db.execute(sql, args).fetchall()
            return [self._decode_job_row(r) for r in rows]

    def get_logs(self, id: str, after: int = 0, limit: int | None = None) -> list[dict[str, Any]]:
        """Return persisted log lines with id > ``after`` ordered by id (cursor pagination)."""
        job_id = id
        if isinstance(after, bool) or not isinstance(after, int):
            raise ValueError("after must be an integer log cursor")
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
                raise ValueError("limit must be an integer >= 0")
            if limit == 0:
                return []
        sql = "SELECT id, job_id, ts, level, message FROM job_logs WHERE job_id=? AND id>? ORDER BY id ASC"
        args: list[Any] = [job_id, after]
        if limit is not None:
            sql += " LIMIT ?"
            args.append(limit)
        with self._db_lock:
            rows = self._ensure_db_locked().execute(sql, args).fetchall()
            return [dict(r) for r in rows]

    def get_logs_page(self, id: str, after: int = 0, limit: int = 200) -> dict[str, Any]:
        """Web-server helper: ``{lines, next}`` where next is the last returned log id."""
        lines = self.get_logs(id, after=after, limit=limit)
        next_cursor = lines[-1]["id"] if lines else int(after)
        return {"lines": lines, "next": next_cursor}

    # ------------------------------------------------------------------
    # Handlers, lifecycle
    # ------------------------------------------------------------------
    def register_handler(self, kind: str, fn: Callable[[dict[str, Any], JobContext], Any]) -> None:
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("handler kind must be a non-empty string")
        if not callable(fn):
            raise TypeError("handler must be callable")
        with self._handlers_lock:
            self._handlers[kind] = fn
            self._warned_missing.discard(kind)
        self._wake_scheduler()

    def _wake_scheduler(self) -> None:
        with self._cv:
            self._cv.notify_all()

    def start(self) -> "TaskEngine":
        with self._lifecycle_lock:
            with self._cv:
                if self._started:
                    return self
            self._recover_stale()
            with self._cv:
                if self._started:
                    return self
                self._generation += 1
                gen = self._generation
                self._runner_id = f"{self._owner_id}-g{gen}"
                self._stopping = False
                self._queue = queue.Queue()
                self._inflight = {}
                self._active_ctx = {}
                self._active_by_job = {}
                self._started = True
                scheduler = threading.Thread(
                    target=self._scheduler_loop, args=(gen, self._runner_id),
                    name=f"TaskScheduler-{gen}", daemon=True,
                )
                workers = [
                    threading.Thread(
                        target=self._worker_loop, args=(self._queue,),
                        name=f"TaskWorker-{gen}-{idx}", daemon=True,
                    )
                    for idx in range(self.max_workers)
                ]
                self._scheduler_thread = scheduler
                self._worker_threads = workers
                scheduler.start()
                for worker in workers:
                    worker.start()
            self._wake_scheduler()
            return self

    def shutdown(self, wait: bool = True) -> "TaskEngine":
        with self._lifecycle_lock:
            with self._cv:
                self._stopping = True
                ctxs = list(self._active_ctx.values())
                scheduler = self._scheduler_thread
                workers = list(self._worker_threads)
                q = self._queue
                self._cv.notify_all()
            for ctx in ctxs:
                ctx._wake.set()
            if scheduler is not None:
                scheduler.join(timeout=None if wait else _SHUTDOWN_SCHEDULER_JOIN_S)
            if q is not None:
                for _ in workers:
                    q.put(None)
            if wait:
                for worker in workers:
                    worker.join()
                with self._cv:
                    self._started = False
                    self._scheduler_thread = None
                    self._worker_threads = []
                    self._queue = None
                    self._inflight.clear()
                    self._active_ctx.clear()
                    self._active_by_job.clear()
                with self._lock_mutex:
                    leftover = list(self._held_locks.keys())
                for name in leftover:
                    self.release_lock(name)
                self._close_db()
            else:
                with self._cv:
                    self._started = False
                    self._scheduler_thread = None
                    self._worker_threads = []
                    self._queue = None
        return self

    def __enter__(self) -> "TaskEngine":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.shutdown(wait=True)

    # ------------------------------------------------------------------
    # Restart recovery
    # ------------------------------------------------------------------
    def _recover_stale(self) -> None:
        now = _utcnow()
        with self._write_tx() as db:
            # 1) Run (suspended/terminated) stale engine locks from dead processes.
            for lock in db.execute("SELECT name, owner_id, pid FROM job_locks").fetchall():
                if lock["owner_id"] == self._owner_id:
                    continue
                if lock["pid"] is None or not _pid_alive(lock["pid"]):
                    db.execute("DELETE FROM job_locks WHERE name=? AND owner_id=?", (lock["name"], lock["owner_id"]))
            # 2) RUNNING jobs from a previous engine/process -> BLOCKED (interrupted, resumable).
            running = db.execute("SELECT * FROM jobs WHERE status='RUNNING'").fetchall()
            for row in running:
                pid = row["runner_pid"]
                alive = _pid_alive(pid)
                reason = (
                    "engine restarted while job was RUNNING (previous runner pid="
                    f"{pid} {'still alive in another process' if alive else 'not running'}; "
                    "task interrupted/killed; resumable via resume())"
                )
                new_attempts = max(0, int(row["attempts"]) - 1)
                cur = db.execute(
                    "UPDATE job_attempts SET status='INTERRUPTED', finished_at=?, error=? "
                    "WHERE job_id=? AND status='RUNNING'",
                    (now, "engine restarted before attempt completed", row["id"]),
                )
                diag = _diagnose_haystack([reason])
                cur = db.execute(
                    """UPDATE jobs SET status='BLOCKED', blocked_kind='interrupted', blocked_reason=?,
                       interrupted=1, attempts=?, runner_id=NULL, runner_pid=?, deadline_epoch=NULL,
                       error=?, diagnosis=?, finished_at=NULL, pause_requested=0, cancel_requested=0,
                       waiting_for=NULL, updated_at=? WHERE id=? AND status='RUNNING'""",
                    (reason, new_attempts, pid, reason, _json_dumps(diag, sort_keys=True), now, row["id"]),
                )
                if cur.rowcount:
                    self._log_locked(
                        row["id"], "WARNING",
                        f"recovered after engine restart: RUNNING -> BLOCKED (interrupted, resumable); "
                        f"previous runner pid={pid} ({'alive elsewhere' if alive else 'dead'}), "
                        f"interrupted attempt refunded (attempts={new_attempts}); use resume(id) to re-queue",
                        ts=now,
                    )
            # 3) PAUSED jobs stay PAUSED across restarts; clean stale runner metadata.
            paused = db.execute("SELECT * FROM jobs WHERE status='PAUSED'").fetchall()
            for row in paused:
                if row["runner_id"] is None:
                    continue
                running_receipt = db.execute(
                    "SELECT id FROM job_attempts WHERE job_id=? AND status='RUNNING' LIMIT 1", (row["id"],)
                ).fetchone()
                new_attempts = max(0, int(row["attempts"]) - 1) if running_receipt else int(row["attempts"])
                db.execute(
                    "UPDATE job_attempts SET status='PAUSED', finished_at=?, error=? "
                    "WHERE job_id=? AND status='RUNNING'",
                    (now, "engine restarted while job was paused", row["id"]),
                )
                cur = db.execute(
                    """UPDATE jobs SET attempts=?, runner_id=NULL, runner_pid=?, deadline_epoch=NULL,
                       pause_requested=0, cancel_requested=0, updated_at=? WHERE id=? AND status='PAUSED'""",
                    (new_attempts, row["runner_pid"], now, row["id"]),
                )
                if cur.rowcount:
                    self._log_locked(
                        row["id"], "INFO",
                        "engine restarted: job remains PAUSED (resume(id) re-queues it; checkpoint/workdir retained)",
                        ts=now,
                    )

    # ------------------------------------------------------------------
    # Submit / cache / dedupe
    # ------------------------------------------------------------------
    def submit(self, kind: str, params: Mapping[str, Any] | None = None, key: str | None = None,
               timeout_s: float | None = None, max_attempts: int = 1,
               metadata: Mapping[str, Any] | None = None, auto_start: bool = True,
               force: bool = False) -> dict[str, Any]:
        """Enqueue a job (or reuse a cached/active one).

        Dedupe key: SHA-256 of canonical JSON ``{"kind": kind, "params": params}``
        (or ``{"kind": kind, "key": key}`` when a custom key is given).
        SUCCEEDED + not force -> existing job returned with cache_hit=True.
        PENDING/RUNNING/PAUSED/BLOCKED + not force -> existing job reused.
        force=True skips the cache/active lookup and always inserts a new job
        (it keeps the normal dedupe_key, so later non-forced submits can hit the
        forced job's SUCCEEDED result).
        auto_start=False creates a held PENDING job that is only scheduled after
        resume(id) clears the hold; auto_start=True starts the engine lazily.
        """
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("kind must be a non-empty string")
        if params is None:
            params = {}
        if not isinstance(params, Mapping):
            raise TypeError("params must be a mapping (JSON object)")
        params_norm = dict(params)
        _extract_lock_names(params_norm)
        try:
            params_c = canonical_json(params_norm)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"params must be JSON-serializable (no NaN/Infinity): {exc}") from exc
        params_norm = json.loads(params_c)
        if key is not None:
            if not isinstance(key, str) or not key:
                raise ValueError("key must be a non-empty string or None")
        if timeout_s is not None:
            if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
                raise ValueError("timeout_s must be a positive number or None")
            timeout_s = float(timeout_s)
            if not math.isfinite(timeout_s) or timeout_s <= 0:
                raise ValueError("timeout_s must be > 0")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
            raise ValueError("max_attempts must be an integer >= 1")
        if metadata is not None:
            if not isinstance(metadata, Mapping):
                raise TypeError("metadata must be a mapping or None")
            try:
                metadata_json: str | None = canonical_json(dict(metadata))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"metadata must be JSON-serializable: {exc}") from exc
        else:
            metadata_json = None
        force = bool(force)
        payload: dict[str, Any] = {"kind": kind, "key": key} if key is not None else {"kind": kind, "params": params_norm}
        dedupe_key = canonical_sha256(payload)

        now = _utcnow()
        new_id = uuid.uuid4().hex
        cache_hit = False
        reused = False
        existing_id: str | None = None
        with self._write_tx() as db:
            if not force:
                if key is not None:
                    row = db.execute(
                        "SELECT id FROM jobs WHERE dedupe_key=? AND custom_key IS NOT NULL AND status='SUCCEEDED' "
                        "ORDER BY rowid DESC LIMIT 1", (dedupe_key,),
                    ).fetchone()
                else:
                    row = db.execute(
                        "SELECT id FROM jobs WHERE dedupe_key=? AND custom_key IS NULL AND status='SUCCEEDED' "
                        "ORDER BY rowid DESC LIMIT 1", (dedupe_key,),
                    ).fetchone()
                if row is not None:
                    cache_hit = True
                    existing_id = row["id"]
                else:
                    row = db.execute(
                        "SELECT id FROM jobs WHERE dedupe_key=? AND status IN ('PENDING','RUNNING','PAUSED','BLOCKED') "
                        "ORDER BY rowid DESC LIMIT 1", (dedupe_key,),
                    ).fetchone()
                    if row is not None:
                        reused = True
                        existing_id = row["id"]
            if existing_id is None:
                db.execute(
                    """INSERT INTO jobs (id, kind, params, dedupe_key, custom_key, status, metadata, timeout_s,
                       max_attempts, forced, held, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (new_id, kind, params_c, dedupe_key, key, "PENDING", metadata_json, timeout_s, max_attempts,
                     1 if force else 0, 0 if auto_start else 1, now, now),
                )
                self._log_locked(
                    new_id, "INFO",
                    f"submitted kind={kind} dedupe_key={dedupe_key[:16]}… max_attempts={max_attempts}"
                    + (" (forced)" if force else "") + ("" if auto_start else " (held until resume)"),
                    ts=now,
                )
                existing_id = new_id

        assert existing_id is not None
        if cache_hit:
            job = self.get_job(existing_id)
            assert job is not None
            job["cache_hit"] = True
            job["reused"] = True
            return job
        if reused:
            job = self.get_job(existing_id)
            assert job is not None
            if auto_start:
                if job["status"] == "PENDING" and job["held"]:
                    self.resume(existing_id)
                self.start()
                job = self.get_job(existing_id)
                assert job is not None
                if job["status"] == "BLOCKED" and job["blocked_kind"] == "interrupted":
                    self.resume(existing_id)
                    job = self.get_job(existing_id)
            job["cache_hit"] = False
            job["reused"] = True
            self._wake_scheduler()
            return job

        if auto_start:
            self.start()
        job = self.get_job(existing_id)
        assert job is not None
        job["cache_hit"] = False
        job["reused"] = False
        self._wake_scheduler()
        return job

    # ------------------------------------------------------------------
    # Control API
    # ------------------------------------------------------------------
    def pause(self, id: str) -> dict[str, Any]:
        job_id = id
        now = _utcnow()
        action = None
        with self._write_tx() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(f"unknown job id: {job_id}")
            status = row["status"]
            if status == "PAUSED":
                action = "noop"
            elif status == "PENDING":
                cur = db.execute(
                    "UPDATE jobs SET status='PAUSED', pause_requested=1, updated_at=? WHERE id=? AND status='PENDING'",
                    (now, job_id),
                )
                if cur.rowcount:
                    self._log_locked(job_id, "INFO", "paused while PENDING (not started yet); resumes to PENDING", ts=now)
                    action = "paused_pending"
            elif status == "RUNNING":
                if not row["pause_requested"]:
                    db.execute(
                        "UPDATE jobs SET pause_requested=1, updated_at=? WHERE id=? AND status='RUNNING'",
                        (now, job_id),
                    )
                    self._log_locked(
                        job_id, "INFO",
                        "pause requested; handler pauses at next ctx.wait_if_paused() checkpoint (cooperative)",
                        ts=now,
                    )
                action = "requested"
            else:
                raise ValueError(f"cannot pause job in status {status}")
        if action == "requested":
            ctx = self._matching_ctx(job_id)
            if ctx is not None:
                ctx._wake.set()
            self._wake_scheduler()
        return self.get_job(job_id)  # type: ignore[return-value]

    def resume(self, id: str) -> dict[str, Any]:
        job_id = id
        now = _utcnow()
        ctx = self._matching_ctx(job_id)
        if ctx is not None:
            ctx._leave_pause(clear_flag=True)
            # Snapshot RUNNING before waking the handler so the return value shows the
            # state produced by resume, not a later terminal state of a fast handler.
            job = self.get_job(job_id)
            ctx._wake.set()
            self._wake_scheduler()
            return job  # type: ignore[return-value]
        action = None
        snapshot: dict[str, Any] | None = None
        with self._write_tx() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(f"unknown job id: {job_id}")
            status = row["status"]
            if status == "PAUSED":
                db.execute(
                    """UPDATE jobs SET status='PENDING', pause_requested=0, cancel_requested=0, held=0,
                       runner_id=NULL, deadline_epoch=NULL, blocked_kind=NULL, blocked_reason=NULL,
                       waiting_for=NULL, resource_status=NULL, interrupted=0, error=NULL, diagnosis=NULL,
                       updated_at=? WHERE id=? AND status='PAUSED'""",
                    (now, job_id),
                )
                self._log_locked(
                    job_id, "INFO",
                    f"resumed from PAUSED (round {row['round']}, attempts {row['attempts']}); re-queued PENDING"
                    + ("; checkpoint retained" if row["checkpoint"] else ""),
                    ts=now,
                )
                action = "requeue"
            elif status == "BLOCKED":
                kind = row["blocked_kind"]
                db.execute(
                    """UPDATE jobs SET status='PENDING', blocked_kind=NULL, blocked_reason=NULL, waiting_for=NULL,
                       resource_status=NULL, interrupted=0, error=NULL, diagnosis=NULL, pause_requested=0,
                       cancel_requested=0, held=0, runner_id=NULL, deadline_epoch=NULL, finished_at=NULL,
                       updated_at=? WHERE id=? AND status='BLOCKED'""",
                    (now, job_id),
                )
                self._log_locked(
                    job_id, "INFO",
                    f"resumed from BLOCKED ({kind or 'unknown'}); re-queued PENDING"
                    + ("; checkpoint retained" if row["checkpoint"] else ""),
                    ts=now,
                )
                action = "requeue"
            elif status == "PENDING":
                if row["held"] or row["pause_requested"]:
                    db.execute(
                        "UPDATE jobs SET held=0, pause_requested=0, updated_at=? WHERE id=? AND status='PENDING'",
                        (now, job_id),
                    )
                    self._log_locked(job_id, "INFO", "resume cleared PENDING hold/pause flag", ts=now)
                    action = "requeue"
                else:
                    action = "noop"
            elif status == "RUNNING":
                if row["pause_requested"]:
                    db.execute(
                        "UPDATE jobs SET pause_requested=0, updated_at=? WHERE id=? AND status='RUNNING'",
                        (now, job_id),
                    )
                    self._log_locked(job_id, "INFO", "pause request cleared for RUNNING job (owned by another process)", ts=now)
                    action = "flag"
                else:
                    action = "noop"
            else:
                raise ValueError(f"cannot resume job in terminal status {status}")
            if action == "requeue":
                # Build the returned snapshot inside the write transaction (before the
                # scheduler can pick the PENDING job) so resume() deterministically
                # reports the requeued PENDING state while work starts asynchronously.
                fresh = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                snapshot = self._decode_job_row(fresh, with_receipts=True)
        if action == "requeue":
            self._wake_scheduler()
        return snapshot if snapshot is not None else self.get_job(job_id)  # type: ignore[return-value]

    def cancel(self, id: str) -> dict[str, Any]:
        job_id = id
        now = _utcnow()
        ctx = self._matching_ctx(job_id)
        if ctx is not None:
            with self._write_tx() as db:
                row = db.execute("SELECT status, cancel_requested FROM jobs WHERE id=?", (job_id,)).fetchone()
                if row is None:
                    raise KeyError(f"unknown job id: {job_id}")
                if row["status"] in ("RUNNING", "PAUSED"):
                    if not row["cancel_requested"]:
                        db.execute(
                            "UPDATE jobs SET cancel_requested=1, updated_at=? WHERE id=?", (now, job_id)
                        )
                        self._log_locked(
                            job_id, "INFO",
                            "cancel requested; waiting for handler to stop cooperatively "
                            "(ctx.should_cancel()/ctx.wait_if_paused())",
                            ts=now,
                        )
            ctx._wake.set()
            self._wake_scheduler()
            return self.get_job(job_id)  # type: ignore[return-value]

        action = None
        with self._write_tx() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(f"unknown job id: {job_id}")
            status = row["status"]
            if status in TERMINAL_STATUSES:
                action = "noop"
            elif status == "RUNNING":
                if not row["cancel_requested"]:
                    db.execute("UPDATE jobs SET cancel_requested=1, updated_at=? WHERE id=?", (now, job_id))
                    self._log_locked(
                        job_id, "WARNING",
                        "cancel requested for RUNNING job owned by another engine/process; "
                        "flag set for cooperative cancellation",
                        ts=now,
                    )
                action = "flag"
            else:  # PENDING / PAUSED (inactive) / BLOCKED
                cur = db.execute(
                    """UPDATE jobs SET status='CANCELLED', cancel_requested=1, pause_requested=0,
                       error='cancelled', diagnosis=NULL, finished_at=?, updated_at=?, runner_id=NULL,
                       deadline_epoch=NULL, waiting_for=NULL, blocked_kind=NULL, blocked_reason=NULL,
                       interrupted=0 WHERE id=? AND status IN ('PENDING','PAUSED','BLOCKED')""",
                    (now, now, job_id),
                )
                if cur.rowcount:
                    self._log_locked(job_id, "WARNING", f"cancelled while {status} (handler not running)", ts=now)
                    action = "cancelled"
        if action in ("cancelled", "flag"):
            self._wake_scheduler()
        return self.get_job(job_id)  # type: ignore[return-value]

    def retry(self, id: str) -> dict[str, Any]:
        """Re-queue a FAILED or CANCELLED job as a new round (history and checkpoint kept)."""
        job_id = id
        now = _utcnow()
        with self._write_tx() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(f"unknown job id: {job_id}")
            status = row["status"]
            if status not in ("FAILED", "CANCELLED"):
                raise ValueError(f"retry is only allowed for FAILED/CANCELLED jobs (job is {status})")
            new_round = int(row["round"]) + 1
            db.execute(
                """UPDATE jobs SET status='PENDING', round=?, attempts=0, result=NULL, error=NULL,
                   diagnosis=NULL, finished_at=NULL, started_at=NULL, runner_id=NULL, runner_pid=NULL,
                   deadline_epoch=NULL, waiting_for=NULL, blocked_kind=NULL, blocked_reason=NULL,
                   resource_status=NULL, interrupted=0, pause_requested=0, cancel_requested=0, held=0,
                   updated_at=? WHERE id=?""",
                (new_round, now, job_id),
            )
            self._log_locked(
                job_id, "INFO",
                f"retry requested (previous status {status}); queued as round {new_round} "
                "(history/checkpoint/workdir retained)",
                ts=now,
            )
            # Snapshot inside the transaction: retry() deterministically returns the
            # freshly queued PENDING state even if a live worker picks it up right after.
            fresh = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            snapshot = self._decode_job_row(fresh, with_receipts=True)
        self._wake_scheduler()
        return snapshot  # type: ignore[return-value]

    def wait(self, id: str, timeout: float | None = None) -> dict[str, Any]:
        """Block until the job reaches SUCCEEDED/FAILED/CANCELLED (tests/CLI helper)."""
        job_id = id
        if timeout is not None:
            if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout < 0:
                raise ValueError("timeout must be >= 0 or None")
            deadline = time.monotonic() + float(timeout)
        else:
            deadline = None
        while True:
            job = self.get_job(job_id)
            if job is None:
                raise KeyError(f"unknown job id: {job_id}")
            if job["status"] in TERMINAL_STATUSES:
                return job
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                raise TimeoutError(f"job {job_id} still {job['status']} after {timeout}s")
            wait_for = 0.05 if deadline is None else max(0.001, min(0.05, deadline - now))
            with self._cv:
                self._cv.wait(timeout=wait_for)

    # ------------------------------------------------------------------
    # Resource locks (cross-process OS file lock + in-process bookkeeping)
    # ------------------------------------------------------------------
    def _lock_path(self, name: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._")[:40] or "lock"
        digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
        return self.locks_dir / f"{safe}-{digest}.lock"

    def acquire_lock(self, name: str, timeout: float | None = 0, job_id: str | None = None) -> bool:
        """Acquire a named cross-process lock; returns False on timeout (0 = try once)."""
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise ValueError("lock name must be a non-empty string (<=200 chars)")
        if timeout is not None:
            if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout < 0:
                raise ValueError("timeout must be >= 0 or None")
            deadline: float | None = time.monotonic() + float(timeout)
        else:
            deadline = None
        path = self._lock_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        while True:
            with self._lock_mutex:
                if name not in self._held_locks:
                    handle = None
                    try:
                        handle = open(path, "a+b")
                        handle.seek(0, os.SEEK_END)
                        if handle.tell() == 0:
                            handle.write(b"0")
                            handle.flush()
                        _try_os_lock(handle)
                    except OSError:
                        if handle is not None:
                            try:
                                handle.close()
                            except OSError:
                                pass
                        handle = None
                    if handle is not None:
                        lock_handle = _LockHandle(name, path, handle, job_id, _utcnow())
                        try:
                            with self._db_lock:
                                db = self._ensure_db_locked()
                                db.execute(
                                    "INSERT INTO job_locks(name, owner_id, pid, job_id, acquired_at) VALUES (?,?,?,?,?) "
                                    "ON CONFLICT(name) DO UPDATE SET owner_id=excluded.owner_id, pid=excluded.pid, "
                                    "job_id=excluded.job_id, acquired_at=excluded.acquired_at",
                                    (name, self._owner_id, os.getpid(), job_id, lock_handle.acquired_at),
                                )
                        except BaseException:
                            _release_os_lock(handle)
                            try:
                                handle.close()
                            except OSError:
                                pass
                            raise
                        self._held_locks[name] = lock_handle
                        return True
            if deadline is not None and time.monotonic() >= deadline:
                return False
            time.sleep(0.01)

    def release_lock(self, name: str) -> bool:
        with self._lock_mutex:
            handle = self._held_locks.pop(name, None)
            if handle is None:
                return False
            try:
                _release_os_lock(handle.file)
            finally:
                try:
                    handle.file.close()
                except OSError:
                    pass
        try:
            with self._db_lock:
                db = self._ensure_db_locked()
                db.execute("DELETE FROM job_locks WHERE name=? AND owner_id=?", (name, self._owner_id))
        except sqlite3.Error:
            pass
        self._wake_scheduler()
        return True

    # ------------------------------------------------------------------
    # Workdir management
    # ------------------------------------------------------------------
    def cleanup_workdir(self, job_id: str, keep: bool = False) -> bool:
        """Remove ONLY ``<workspace>/jobs/<job_id>/``; returns True if removed."""
        if not isinstance(job_id, str) or not _JOB_ID_RE.match(job_id):
            raise ValueError(f"invalid job id: {job_id!r}")
        job = self.get_job(job_id)
        if job is None:
            raise KeyError(f"unknown job id: {job_id}")
        if keep:
            return False
        if job["status"] == "RUNNING":
            raise RuntimeError("cannot cleanup workdir of a RUNNING job")
        root = self.jobs_dir.resolve()
        target = (root / job_id).resolve()
        if target.parent != root or target.name != job_id:
            raise ValueError("refusing to delete outside workspace/jobs")
        if not target.exists():
            return False
        def _on_exc(func, path, exc):  # type: ignore[no-untyped-def]
            try:
                os.chmod(path, stat.S_IWRITE)
                func(path)
            except OSError:
                raise exc
        try:
            shutil.rmtree(target, onexc=_on_exc)  # type: ignore[call-arg]
        except TypeError:
            shutil.rmtree(target, onerror=_on_exc)  # type: ignore[call-arg]
        return True

    # ------------------------------------------------------------------
    # Failure diagnosis
    # ------------------------------------------------------------------
    def _diagnose_locked(self, db: sqlite3.Connection, job_id: str, *, error: str | None = None,
                         traceback_text: str | None = None) -> dict[str, Any]:
        rows = db.execute(
            "SELECT message FROM job_logs WHERE job_id=? ORDER BY id DESC LIMIT 200", (job_id,)
        ).fetchall()
        parts: list[str] = [error or "", traceback_text or ""]
        for r in reversed(rows):
            parts.append(r["message"] or "")
        recs = db.execute(
            "SELECT error, traceback FROM job_attempts WHERE job_id=? ORDER BY id DESC LIMIT 6", (job_id,)
        ).fetchall()
        for r in recs:
            parts.append(r["error"] or "")
            parts.append(r["traceback"] or "")
        return _diagnose_haystack(parts)

    def diagnose_failure(self, job: str | Mapping[str, Any]) -> dict[str, Any]:
        """Analyse error/log keywords (timeout/memory/license/lock/killed/connection).

        Accepts a job dict or job id, writes ``job['diagnosis']`` (and persists it
        for stored jobs), and returns the Chinese diagnosis dict.
        """
        if isinstance(job, str):
            stored = self.get_job(job)
            if stored is None:
                raise KeyError(f"unknown job id: {job}")
            job_dict = stored
        elif isinstance(job, Mapping):
            job_dict = dict(job)
        else:
            raise TypeError("diagnose_failure expects a job dict or job id")
        job_id = job_dict.get("id")
        parts: list[str] = [str(job_dict.get("error") or ""), str(job_dict.get("blocked_reason") or "")]
        for receipt in job_dict.get("receipts") or []:
            if isinstance(receipt, Mapping):
                parts.append(str(receipt.get("error") or ""))
                parts.append(str(receipt.get("traceback") or ""))
        logs: list[str] = []
        if isinstance(job_id, str):
            logs = [line["message"] for line in self.get_logs(job_id, after=0)]
            with self._db_lock:
                db = self._ensure_db_locked()
                recs = db.execute(
                    "SELECT error, traceback FROM job_attempts WHERE job_id=? ORDER BY id DESC LIMIT 6", (job_id,)
                ).fetchall()
            for r in recs:
                parts.append(r["error"] or "")
                parts.append(r["traceback"] or "")
        parts.extend(logs[-200:])
        diag = _diagnose_haystack(parts)
        job_dict["diagnosis"] = diag
        if isinstance(job, Mapping):
            try:
                job["diagnosis"] = diag  # mutate caller's dict when possible
            except TypeError:
                pass
        if isinstance(job_id, str):
            with self._db_lock:
                db = self._ensure_db_locked()
                db.execute(
                    "UPDATE jobs SET diagnosis=?, updated_at=? WHERE id=?",
                    (_json_dumps(diag, sort_keys=True), _utcnow(), job_id),
                )
        return diag

    # ------------------------------------------------------------------
    # Scheduler / worker internals
    # ------------------------------------------------------------------
    def _scheduler_loop(self, gen: int, runner_id: str) -> None:
        while True:
            with self._cv:
                if self._stopping or self._generation != gen:
                    return
            try:
                self._watchdog_tick(runner_id)
                self._reevaluate_blocked()
                self._dispatch_pending(runner_id)
            except Exception:
                traceback.print_exc()
            with self._cv:
                if self._stopping or self._generation != gen:
                    return
                self._cv.wait(timeout=_SCHEDULER_TICK_S)

    def _worker_loop(self, q: "queue.Queue[Any]") -> None:
        while True:
            task = q.get()
            try:
                if task is None:
                    return
                token, job_id, ctx, fn = task
                try:
                    self._worker_run(token, job_id, ctx, fn)
                except Exception:
                    traceback.print_exc()
            finally:
                q.task_done()

    def _worker_run(self, token: str, job_id: str, ctx: JobContext, fn: Callable[..., Any]) -> None:
        try:
            job = self.get_job(job_id)
            if job is None:
                return
            job.pop("receipts", None)
            # If cancel() raced with dispatch and set the flag before the handler
            # starts, finalize as CANCELLED without invoking the handler at all.
            if self._flag(job_id, "cancel_requested"):
                ctx._handler_done = True
                self._finalize_cancelled(ctx, "cancelled before handler started")
                return
            try:
                try:
                    result = fn(job, ctx)
                finally:
                    ctx._handler_done = True
                try:
                    json.dumps(result, ensure_ascii=False, allow_nan=False)
                except (TypeError, ValueError) as exc:
                    raise TypeError(f"handler result is not JSON-serializable: {exc}") from exc
                if ctx.deadline_exceeded():
                    raise TaskTimeout(ctx._timeout_error())
                self._finalize_success(ctx, result)
            except TaskSuspended:
                self._finalize_paused(ctx)
            except TaskCancelled as exc:
                self._finalize_cancelled(ctx, str(exc) or "cancelled")
            except TaskTimeout:
                self._finalize_attempt(ctx, "TIMEOUT", ctx._timeout_error(), None)
            except Exception as exc:
                if ctx._timed_out or ctx.deadline_exceeded():
                    self._finalize_attempt(ctx, "TIMEOUT", ctx._timeout_error(), None)
                else:
                    tb = traceback.format_exc()
                    self._finalize_attempt(ctx, "FAILED", f"{type(exc).__name__}: {exc}", tb)
        except Exception:
            traceback.print_exc()
        finally:
            for name in reversed(ctx.lock_names):
                try:
                    self.release_lock(name)
                except Exception:
                    traceback.print_exc()
            with self._cv:
                if self._inflight.get(token) is ctx:
                    del self._inflight[token]
                if self._active_ctx.get(token) is ctx:
                    del self._active_ctx[token]
                if self._active_by_job.get(job_id) is ctx:
                    del self._active_by_job[job_id]
                self._cv.notify_all()

    def _detach_active(self, ctx: JobContext) -> None:
        with self._cv:
            if self._active_ctx.get(ctx.token) is ctx:
                del self._active_ctx[ctx.token]
            if self._active_by_job.get(ctx.job_id) is ctx:
                del self._active_by_job[ctx.job_id]
            self._cv.notify_all()

    def _matching_ctx(self, job_id: str) -> JobContext | None:
        with self._cv:
            ctx = self._active_by_job.get(job_id)
        if ctx is None:
            return None
        with self._db_lock:
            db = self._ensure_db_locked()
            row = db.execute(
                "SELECT status, runner_id, round, attempts FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
        if row is None or row["status"] not in ("RUNNING", "PAUSED"):
            return None
        if ctx.round != row["round"] or ctx.attempt != row["attempts"] or ctx.runner_id != row["runner_id"]:
            return None
        return ctx

    def _row_matches_attempt(self, row: sqlite3.Row | None, ctx: JobContext, *, allowed=("RUNNING",)) -> bool:
        return (
            row is not None
            and row["status"] in allowed
            and row["runner_id"] == ctx.runner_id
            and row["round"] == ctx.round
            and row["attempts"] == ctx.attempt
        )

    # -- resource check -----------------------------------------------------
    def _resource_check_takes_job(self, fn: Callable[..., Any]) -> bool:
        if self._rc_cache is not None and self._rc_cache[0] is fn:
            return self._rc_cache[1]
        takes_job = False
        try:
            sig = inspect.signature(fn)
            positional = [
                p for p in sig.parameters.values()
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD,
                              inspect.Parameter.VAR_POSITIONAL)
            ]
            takes_job = len(positional) >= 1
        except (TypeError, ValueError):
            takes_job = False
        self._rc_cache = (fn, takes_job)
        return takes_job

    def _run_resource_check(self, job: dict[str, Any]) -> tuple[bool, dict[str, Any], str]:
        fn = self.resource_check
        if fn is None:
            return True, {"ok": True}, ""
        try:
            raw = fn(job) if self._resource_check_takes_job(fn) else fn()
        except Exception as exc:
            reason = f"resource_check 回调异常: {type(exc).__name__}: {exc}"
            res = {"ok": False, "reason": reason, "error": f"{type(exc).__name__}: {exc}"}
            return False, res, reason
        if isinstance(raw, bool):
            res: dict[str, Any] = {"ok": raw}
        elif isinstance(raw, Mapping):
            res = {str(k): v for k, v in raw.items()}
        else:
            res = {"ok": False, "reason": "resource_check 必须返回 dict 或 bool", "raw": repr(raw)[:200]}
        try:
            res = json.loads(json.dumps(res, ensure_ascii=False, allow_nan=False, default=str))
        except (TypeError, ValueError):
            res = {"ok": False, "reason": "resource_check 返回值无法序列化", "raw": repr(raw)[:200]}
        ok = bool(res.get("ok", False))
        reason_raw = res.get("reason") or res.get("reasons") or res.get("message")
        if isinstance(reason_raw, (list, tuple)):
            reason = "; ".join(str(x) for x in reason_raw)
        elif reason_raw:
            reason = str(reason_raw)
        else:
            reason = "" if ok else "resource_check 未满足 (ok=False)"
        return ok, res, reason

    def _mark_resource_blocked(self, job: dict[str, Any], res: dict[str, Any], reason: str) -> bool:
        now = _utcnow()
        res_json = _json_dumps(res, sort_keys=True)
        with self._write_tx() as db:
            row = db.execute("SELECT status FROM jobs WHERE id=?", (job["id"],)).fetchone()
            if row is None or row["status"] != "PENDING":
                return False
            cur = db.execute(
                """UPDATE jobs SET status='BLOCKED', blocked_kind='resource', blocked_reason=?,
                   resource_status=?, waiting_for=NULL, updated_at=? WHERE id=? AND status='PENDING'""",
                (reason, res_json, now, job["id"]),
            )
            if cur.rowcount:
                self._log_locked(job["id"], "WARNING", f"BLOCKED by resource_check: {reason}", ts=now)
        self._wake_scheduler()
        return True

    def _reevaluate_blocked(self) -> None:
        if self.resource_check is None:
            return
        with self._db_lock:
            db = self._ensure_db_locked()
            rows = db.execute(
                "SELECT id FROM jobs WHERE status='BLOCKED' AND blocked_kind='resource' ORDER BY rowid ASC LIMIT 100"
            ).fetchall()
        for r in rows:
            job = self.get_job(r["id"])
            if job is None or job["status"] != "BLOCKED" or job["blocked_kind"] != "resource":
                continue
            ok, res, reason = self._run_resource_check(job)
            res_json = _json_dumps(res, sort_keys=True)
            now = _utcnow()
            changed = False
            with self._write_tx() as db:
                row = db.execute(
                    "SELECT status, blocked_kind, blocked_reason, resource_status FROM jobs WHERE id=?",
                    (job["id"],),
                ).fetchone()
                if row is None or row["status"] != "BLOCKED" or row["blocked_kind"] != "resource":
                    continue
                if ok:
                    cur = db.execute(
                        """UPDATE jobs SET status='PENDING', blocked_kind=NULL, blocked_reason=NULL,
                           waiting_for=NULL, resource_status=?, updated_at=?
                           WHERE id=? AND status='BLOCKED' AND blocked_kind='resource'""",
                        (res_json, now, job["id"]),
                    )
                    if cur.rowcount:
                        self._log_locked(
                            job["id"], "INFO",
                            "resource_check passed; job re-queued PENDING" + (f" ({reason})" if reason else ""),
                            ts=now,
                        )
                        changed = True
                elif row["blocked_reason"] != reason or row["resource_status"] != res_json:
                    db.execute(
                        "UPDATE jobs SET blocked_reason=?, resource_status=?, updated_at=? "
                        "WHERE id=? AND status='BLOCKED'",
                        (reason, res_json, now, job["id"]),
                    )
            if changed:
                self._wake_scheduler()

    # -- dispatch -------------------------------------------------------------
    def _note_missing_handler(self, job: dict[str, Any], kind: str) -> None:
        with self._handlers_lock:
            if kind in self._warned_missing:
                return
            self._warned_missing.add(kind)
        self._job_log(
            job["id"], "WARNING",
            f"no handler registered for kind '{kind}'; job stays PENDING until register_handler('{kind}', fn) is called",
        )

    def _set_waiting(self, job_id: str, missing: list[str]) -> None:
        waiting_json = json.dumps(sorted(missing), ensure_ascii=False)
        with self._db_lock:
            db = self._ensure_db_locked()
            row = db.execute("SELECT status, waiting_for FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None or row["status"] != "PENDING":
                return
            if row["waiting_for"] == waiting_json:
                return
            now = _utcnow()
            db.execute(
                "UPDATE jobs SET waiting_for=?, updated_at=? WHERE id=? AND status='PENDING'",
                (waiting_json, now, job_id),
            )
            self._log_locked(job_id, "INFO", "waiting for resource lock(s): " + ", ".join(sorted(missing)), ts=now)

    def _dispatch_pending(self, runner_id: str) -> None:
        if runner_id != self._runner_id or self._stopping:
            return
        with self._cv:
            if len(self._inflight) >= self.max_workers:
                return
            q = self._queue
        if q is None:
            return
        with self._db_lock:
            db = self._ensure_db_locked()
            rows = db.execute(
                "SELECT id FROM jobs WHERE status='PENDING' AND held=0 ORDER BY rowid ASC LIMIT 200"
            ).fetchall()
        for r in rows:
            with self._cv:
                if self._stopping or runner_id != self._runner_id or len(self._inflight) >= self.max_workers:
                    return
            job = self.get_job(r["id"])
            if job is None or job["status"] != "PENDING" or job["held"]:
                continue
            kind = job["kind"]
            with self._handlers_lock:
                fn = self._handlers.get(kind)
            if fn is None:
                self._note_missing_handler(job, kind)
                continue
            if self.resource_check is not None:
                ok, res, reason = self._run_resource_check(job)
                if not ok:
                    self._mark_resource_blocked(job, res, reason)
                    continue
            try:
                names = sorted(set(_extract_lock_names(job["params"])))
            except ValueError:
                names = []
            acquired: list[str] = []
            missing: list[str] = []
            for name in names:
                if self.acquire_lock(name, timeout=0, job_id=job["id"]):
                    acquired.append(name)
                else:
                    missing.append(name)
            if missing:
                for name in reversed(acquired):
                    self.release_lock(name)
                self._set_waiting(job["id"], missing)
                continue
            ctx: JobContext | None = None
            try:
                ctx = self._mark_running(job["id"], runner_id, names)
            except Exception:
                for name in reversed(acquired):
                    self.release_lock(name)
                raise
            if ctx is None:
                for name in reversed(acquired):
                    self.release_lock(name)
                continue
            with self._cv:
                self._inflight[ctx.token] = ctx
                self._active_ctx[ctx.token] = ctx
                self._active_by_job[job["id"]] = ctx
                q.put((ctx.token, job["id"], ctx, fn))

    def _mark_running(self, job_id: str, runner_id: str, lock_names: list[str]) -> JobContext | None:
        workdir = self._job_workdir(job_id)
        workdir.mkdir(parents=True, exist_ok=True)
        with self._write_tx() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None or row["status"] != "PENDING" or row["held"]:
                return None
            if runner_id != self._runner_id or self._stopping:
                return None
            now = _utcnow()
            now_epoch = time.time()
            now_mono = time.monotonic()
            attempt = int(row["attempts"]) + 1
            round_no = int(row["round"])
            timeout_s = row["timeout_s"]
            deadline_epoch = (now_epoch + timeout_s) if timeout_s is not None else None
            cur = db.execute(
                """UPDATE jobs SET status='RUNNING', attempts=?, runner_id=?, runner_pid=?, started_at=?,
                   updated_at=?, error=NULL, diagnosis=NULL, finished_at=NULL, waiting_for=NULL,
                   blocked_kind=NULL, blocked_reason=NULL, resource_status=NULL, deadline_epoch=?,
                   pause_requested=0, cancel_requested=0
                   WHERE id=? AND status='PENDING' AND held=0""",
                (attempt, runner_id, os.getpid(), now, now, deadline_epoch, job_id),
            )
            if cur.rowcount != 1:
                return None
            cur = db.execute(
                "INSERT INTO job_attempts(job_id, round, attempt, status, started_at, worker_pid, runner_id) "
                "VALUES (?,?,?,?,?,?,?)",
                (job_id, round_no, attempt, "RUNNING", now, os.getpid(), runner_id),
            )
            receipt_id = int(cur.lastrowid)
            self._log_locked(
                job_id, "INFO", f"attempt {attempt}/{row['max_attempts']} started (round {round_no})", ts=now
            )
        job = self.get_job(job_id)
        if job is None:
            return None
        job.pop("receipts", None)
        deadline_mono = (now_mono + timeout_s) if timeout_s is not None else None
        return JobContext(
            self, job, round_no=round_no, attempt=attempt, receipt_id=receipt_id, runner_id=runner_id,
            deadline_mono=deadline_mono, timeout_s=timeout_s, workdir=workdir, lock_names=lock_names,
        )

    # -- watchdog -------------------------------------------------------------
    def _watchdog_tick(self, runner_id: str) -> None:
        if runner_id != self._runner_id:
            return
        now = time.time()
        with self._db_lock:
            db = self._ensure_db_locked()
            rows = db.execute(
                """SELECT id, round, attempts, timeout_s FROM jobs
                   WHERE status='RUNNING' AND runner_id=? AND timeout_s IS NOT NULL
                     AND deadline_epoch IS NOT NULL AND deadline_epoch <= ?""",
                (runner_id, now),
            ).fetchall()
        for r in rows:
            token = f"{r['id']}|{r['round']}|{r['attempts']}"
            with self._cv:
                ctx = self._active_ctx.get(token)
            if ctx is not None and (ctx._handler_done or ctx._timed_out):
                continue
            if ctx is not None:
                error = ctx._timeout_error()
                self._finalize_attempt(ctx, "TIMEOUT", error, None)
            else:
                # Defensive: row owned by this runner but context already gone.
                self._finalize_orphan_timeout(r, runner_id)

    def _finalize_orphan_timeout(self, row: sqlite3.Row, runner_id: str) -> None:
        now = _utcnow()
        elapsed = None
        error = f"timeout after {row['timeout_s']:g}s (attempt {row['attempts']})"
        with self._write_tx() as db:
            cur_row = db.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone()
            if (cur_row is None or cur_row["status"] != "RUNNING" or cur_row["runner_id"] != runner_id
                    or cur_row["round"] != row["round"] or cur_row["attempts"] != row["attempts"]):
                return
            db.execute(
                "UPDATE job_attempts SET status='TIMEOUT', finished_at=?, elapsed_s=?, error=? "
                "WHERE job_id=? AND status='RUNNING'",
                (now, elapsed, error, row["id"]),
            )
            self._log_locked(row["id"], "ERROR", f"attempt {row['attempts']}/{cur_row['max_attempts']} timed out: {error}", ts=now)
            retry_possible = row["attempts"] < cur_row["max_attempts"] and not self._stopping
            if retry_possible or row["attempts"] < cur_row["max_attempts"]:
                db.execute(
                    """UPDATE jobs SET status='PENDING', error=?, diagnosis=NULL, finished_at=NULL,
                       runner_id=NULL, deadline_epoch=NULL, waiting_for=NULL, updated_at=?
                       WHERE id=? AND status='RUNNING'""",
                    (error, now, row["id"]),
                )
                self._log_locked(
                    row["id"], "WARNING",
                    f"attempt {row['attempts']}/{cur_row['max_attempts']} timed out; "
                    + ("retrying" if retry_possible else "left PENDING for next start"),
                    ts=now,
                )
            else:
                diag = self._diagnose_locked(db, row["id"], error=error, traceback_text=None)
                db.execute(
                    """UPDATE jobs SET status='FAILED', error=?, diagnosis=?, finished_at=?, runner_id=NULL,
                       deadline_epoch=NULL, waiting_for=NULL, updated_at=? WHERE id=? AND status='RUNNING'""",
                    (error, _json_dumps(diag, sort_keys=True), now, now, row["id"]),
                )
                self._log_locked(row["id"], "ERROR", f"job FAILED after timeout ({diag['category']})", ts=now)
        self._wake_scheduler()

    # -- finalisation ---------------------------------------------------------
    def _finalize_success(self, ctx: JobContext, result: Any) -> bool:
        now = _utcnow()
        elapsed = round(max(0.0, time.monotonic() - ctx._started_mono), 4)
        payload = json.dumps(result, ensure_ascii=False, allow_nan=False)
        outcome: str | None = None
        with self._write_tx() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (ctx.job_id,)).fetchone()
            if not self._row_matches_attempt(row, ctx):
                return False
            if row["cancel_requested"]:
                db.execute(
                    "UPDATE job_attempts SET status='CANCELLED', finished_at=?, elapsed_s=?, error=? "
                    "WHERE id=? AND status='RUNNING'",
                    (now, elapsed, "cancelled after handler returned", ctx.receipt_id),
                )
                cur = db.execute(
                    """UPDATE jobs SET status='CANCELLED', result=NULL, error='cancelled', diagnosis=NULL,
                       finished_at=?, updated_at=?, runner_id=NULL, runner_pid=?, deadline_epoch=NULL,
                       waiting_for=NULL, cancel_requested=1
                       WHERE id=? AND status='RUNNING' AND runner_id=? AND round=? AND attempts=?""",
                    (now, now, os.getpid(), ctx.job_id, ctx.runner_id, ctx.round, ctx.attempt),
                )
                if cur.rowcount:
                    self._log_locked(
                        ctx.job_id, "WARNING",
                        f"cancel requested before attempt {ctx.attempt} finished; result discarded and job CANCELLED",
                        ts=now,
                    )
                    outcome = "CANCELLED"
            else:
                db.execute(
                    "UPDATE job_attempts SET status='SUCCEEDED', finished_at=?, elapsed_s=?, error=NULL "
                    "WHERE id=? AND status='RUNNING'",
                    (now, elapsed, ctx.receipt_id),
                )
                cur = db.execute(
                    """UPDATE jobs SET status='SUCCEEDED', result=?, error=NULL, diagnosis=NULL, finished_at=?,
                       updated_at=?, runner_id=NULL, runner_pid=?, deadline_epoch=NULL, waiting_for=NULL,
                       pause_requested=0, cancel_requested=0
                       WHERE id=? AND status='RUNNING' AND runner_id=? AND round=? AND attempts=?""",
                    (payload, now, now, os.getpid(), ctx.job_id, ctx.runner_id, ctx.round, ctx.attempt),
                )
                if cur.rowcount:
                    self._log_locked(
                        ctx.job_id, "INFO",
                        f"attempt {ctx.attempt}/{ctx.max_attempts} succeeded in {elapsed:.3f}s (round {ctx.round})",
                        ts=now,
                    )
                    outcome = "SUCCEEDED"
        if outcome is not None:
            self._detach_active(ctx)
            self._wake_scheduler()
        return outcome is not None

    def _finalize_attempt(self, ctx: JobContext, kind: str, error: str, tb: str | None) -> bool:
        """Finalise a failed/timed-out attempt (FAILED / TIMEOUT), maybe auto-retry."""
        if kind == "TIMEOUT":
            ctx._timed_out = True
            ctx._wake.set()
        now = _utcnow()
        elapsed = round(max(0.0, time.monotonic() - ctx._started_mono), 4)
        receipt_status = "TIMEOUT" if kind == "TIMEOUT" else "FAILED"
        label = "timed out" if kind == "TIMEOUT" else "failed"
        outcome: str | None = None
        with self._write_tx() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (ctx.job_id,)).fetchone()
            if not self._row_matches_attempt(row, ctx):
                return False
            attempt = int(row["attempts"])
            max_attempts = int(row["max_attempts"])
            tb_text = (tb or "")[: _TRACEBACK_LIMIT] or None
            db.execute(
                "UPDATE job_attempts SET status=?, finished_at=?, elapsed_s=?, error=?, traceback=? "
                "WHERE id=? AND status='RUNNING'",
                (receipt_status, now, elapsed, error, tb_text, ctx.receipt_id),
            )
            self._log_locked(ctx.job_id, "ERROR", f"attempt {attempt}/{max_attempts} {label}: {error}", ts=now)
            if tb:
                self._log_locked(
                    ctx.job_id, "ERROR", "traceback summary:\n" + _traceback_summary(tb), ts=now
                )
            if attempt < max_attempts:
                cur = db.execute(
                    """UPDATE jobs SET status='PENDING', error=?, diagnosis=NULL, finished_at=NULL,
                       runner_id=NULL, runner_pid=?, deadline_epoch=NULL, waiting_for=NULL, updated_at=?
                       WHERE id=? AND status='RUNNING' AND runner_id=? AND round=? AND attempts=?""",
                    (error, os.getpid(), now, ctx.job_id, ctx.runner_id, ctx.round, ctx.attempt),
                )
                if cur.rowcount:
                    if not self._stopping:
                        self._log_locked(
                            ctx.job_id, "WARNING",
                            f"attempt {attempt}/{max_attempts} {label}; retrying (attempt {attempt + 1}/{max_attempts})",
                            ts=now,
                        )
                    else:
                        self._log_locked(
                            ctx.job_id, "WARNING",
                            f"attempt {attempt}/{max_attempts} {label} during shutdown; left PENDING for next start",
                            ts=now,
                        )
                    outcome = "RETRY"
            else:
                diag = self._diagnose_locked(db, ctx.job_id, error=error, traceback_text=tb)
                cur = db.execute(
                    """UPDATE jobs SET status='FAILED', error=?, diagnosis=?, finished_at=?, updated_at=?,
                       runner_id=NULL, runner_pid=?, deadline_epoch=NULL, waiting_for=NULL
                       WHERE id=? AND status='RUNNING' AND runner_id=? AND round=? AND attempts=?""",
                    (error, _json_dumps(diag, sort_keys=True), now, now, os.getpid(),
                     ctx.job_id, ctx.runner_id, ctx.round, ctx.attempt),
                )
                if cur.rowcount:
                    self._log_locked(
                        ctx.job_id, "ERROR",
                        f"attempt {attempt}/{max_attempts} exhausted; job FAILED ({diag['category']})",
                        ts=now,
                    )
                    outcome = "FAILED"
        if outcome is not None:
            self._detach_active(ctx)
            self._wake_scheduler()
        return outcome is not None

    def _finalize_cancelled(self, ctx: JobContext, reason: str = "cancelled") -> bool:
        now = _utcnow()
        elapsed = round(max(0.0, time.monotonic() - ctx._started_mono), 4)
        outcome = None
        with self._write_tx() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (ctx.job_id,)).fetchone()
            if not self._row_matches_attempt(row, ctx, allowed=("RUNNING", "PAUSED")):
                return False
            db.execute(
                "UPDATE job_attempts SET status='CANCELLED', finished_at=?, elapsed_s=?, error=? "
                "WHERE id=? AND status='RUNNING'",
                (now, elapsed, "cancelled", ctx.receipt_id),
            )
            cur = db.execute(
                """UPDATE jobs SET status='CANCELLED', result=NULL, error='cancelled', diagnosis=NULL,
                   finished_at=?, updated_at=?, runner_id=NULL, runner_pid=?, deadline_epoch=NULL,
                   waiting_for=NULL, pause_requested=0, cancel_requested=1
                   WHERE id=? AND status IN ('RUNNING','PAUSED') AND runner_id=? AND round=? AND attempts=?""",
                (now, now, os.getpid(), ctx.job_id, ctx.runner_id, ctx.round, ctx.attempt),
            )
            if cur.rowcount:
                self._log_locked(
                    ctx.job_id, "WARNING",
                    f"job CANCELLED while attempt {ctx.attempt} was active ({reason}); result discarded",
                    ts=now,
                )
                outcome = "CANCELLED"
        if outcome is not None:
            self._detach_active(ctx)
            self._wake_scheduler()
        return outcome is not None

    def _finalize_paused(self, ctx: JobContext) -> bool:
        """Engine shutdown while paused: keep PAUSED, refund attempt, release worker."""
        now = _utcnow()
        outcome = None
        with self._write_tx() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (ctx.job_id,)).fetchone()
            if not self._row_matches_attempt(row, ctx, allowed=("PAUSED",)):
                return False
            new_attempts = max(0, int(row["attempts"]) - 1)
            db.execute(
                "UPDATE job_attempts SET status='PAUSED', finished_at=?, error=? "
                "WHERE id=? AND status='RUNNING'",
                (now, "suspended: engine shutdown while paused", ctx.receipt_id),
            )
            cur = db.execute(
                """UPDATE jobs SET attempts=?, pause_requested=0, cancel_requested=0, runner_id=NULL,
                   runner_pid=?, deadline_epoch=NULL, updated_at=?, error=NULL
                   WHERE id=? AND status='PAUSED' AND runner_id=? AND round=? AND attempts=?""",
                (new_attempts, os.getpid(), now, ctx.job_id, ctx.runner_id, ctx.round, ctx.attempt),
            )
            if cur.rowcount:
                self._log_locked(
                    ctx.job_id, "INFO",
                    "suspended while paused (engine shutdown); job remains PAUSED with checkpoint/workdir retained; "
                    "resume(id) re-queues it",
                    ts=now,
                )
                outcome = "PAUSED"
        if outcome is not None:
            self._detach_active(ctx)
            self._wake_scheduler()
        return outcome is not None

    # -- pause/resume DB helpers used by JobContext ---------------------------
    def _ctx_enter_paused(self, ctx: JobContext) -> None:
        now = _utcnow()
        with self._db_lock:
            db = self._ensure_db_locked()
            cur = db.execute(
                "UPDATE jobs SET status='PAUSED', updated_at=? "
                "WHERE id=? AND status='RUNNING' AND runner_id=? AND round=? AND attempts=?",
                (now, ctx.job_id, ctx.runner_id, ctx.round, ctx.attempt),
            )
            if cur.rowcount:
                self._log_locked(
                    ctx.job_id, "INFO",
                    f"paused at checkpoint (round {ctx.round}, attempt {ctx.attempt}); waiting for resume",
                    ts=now,
                )
        self._wake_scheduler()

    def _ctx_mark_resumed(self, ctx: JobContext, elapsed: float, clear_flag: bool) -> None:
        now = _utcnow()
        with self._write_tx() as db:
            row = db.execute(
                "SELECT status, runner_id, round, attempts FROM jobs WHERE id=?", (ctx.job_id,)
            ).fetchone()
            if (row is None or row["status"] not in ("RUNNING", "PAUSED") or row["runner_id"] != ctx.runner_id
                    or row["round"] != ctx.round or row["attempts"] != ctx.attempt):
                return
            was_paused = row["status"] == "PAUSED"
            if was_paused:
                db.execute(
                    """UPDATE jobs SET status='RUNNING',
                       pause_requested=CASE WHEN ? THEN 0 ELSE pause_requested END,
                       deadline_epoch=CASE WHEN deadline_epoch IS NOT NULL THEN deadline_epoch + ? ELSE NULL END,
                       updated_at=? WHERE id=? AND status='PAUSED' AND runner_id=? AND round=? AND attempts=?""",
                    (1 if clear_flag else 0, max(0.0, elapsed), now, ctx.job_id, ctx.runner_id, ctx.round, ctx.attempt),
                )
                self._log_locked(
                    ctx.job_id, "INFO",
                    f"resumed from pause (paused {max(0.0, elapsed):.3f}s; round {ctx.round}, attempt {ctx.attempt})",
                    ts=now,
                )
            elif clear_flag:
                db.execute(
                    "UPDATE jobs SET pause_requested=0, updated_at=? WHERE id=? AND runner_id=? AND round=? AND attempts=?",
                    (now, ctx.job_id, ctx.runner_id, ctx.round, ctx.attempt),
                )
        self._wake_scheduler()

    def _set_checkpoint(self, ctx: JobContext, payload: str) -> None:
        now = _utcnow()
        with self._db_lock:
            db = self._ensure_db_locked()
            cur = db.execute(
                "UPDATE jobs SET checkpoint=?, updated_at=? "
                "WHERE id=? AND status IN ('RUNNING','PAUSED') AND runner_id=? AND round=? AND attempts=?",
                (payload, now, ctx.job_id, ctx.runner_id, ctx.round, ctx.attempt),
            )
        if cur.rowcount == 0:
            raise TaskCancelled("attempt is no longer active; checkpoint rejected")
        self._wake_scheduler()


# ---------------------------------------------------------------------------
# CLI (read/control only: never starts a worker pool or any solver)
# ---------------------------------------------------------------------------
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m planarmag.studio.tasks",
        description="PM-DOS Studio persistent task engine CLI (SQLite only; no solver/RPC is launched; "
                    "hardware NOT_RELEASED).",
    )
    parser.add_argument("--workspace", required=True, help="Studio workspace directory containing tasks.sqlite3")
    sub = parser.add_subparsers(dest="command", required=True)
    p_list = sub.add_parser("list", help="list jobs (newest first)")
    p_list.add_argument("--limit", type=int, default=50)
    p_list.add_argument("--status", choices=list(STATUSES))
    p_list.add_argument("--kind")
    p_show = sub.add_parser("show", help="show one job with receipt history and logs")
    p_show.add_argument("id")
    p_show.add_argument("--logs", type=int, default=50, help="tail N log lines (0 = none)")
    p_logs = sub.add_parser("logs", help="paginated logs for one job")
    p_logs.add_argument("id")
    p_logs.add_argument("--after", type=int, default=0)
    p_logs.add_argument("--limit", type=int, default=200)
    for name, help_text in (
        ("pause", "request pause (PENDING -> PAUSED; RUNNING pauses at next cooperative checkpoint)"),
        ("resume", "resume a PAUSED/BLOCKED job or release a held PENDING job"),
        ("cancel", "cancel a job (cooperative for RUNNING)"),
        ("retry", "re-queue a FAILED/CANCELLED job as a new round"),
        ("diagnose", "run keyword-based failure diagnosis and persist job['diagnosis']"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("id")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    engine: TaskEngine | None = None
    try:
        engine = TaskEngine(args.workspace)
        command = args.command
        if command == "list":
            out: Any = engine.list_jobs(limit=args.limit, status=args.status, kind=args.kind)
        elif command == "show":
            job = engine.get_job(args.id)
            if job is None:
                raise KeyError(f"unknown job id: {args.id}")
            tail: list[dict[str, Any]] = []
            if args.logs and args.logs > 0:
                tail = engine.get_logs(args.id, after=0)[-args.logs:]
            out = {"job": job, "logs": tail}
        elif command == "logs":
            out = engine.get_logs_page(args.id, after=args.after, limit=args.limit)
        elif command == "pause":
            out = engine.pause(args.id)
        elif command == "resume":
            out = engine.resume(args.id)
        elif command == "cancel":
            out = engine.cancel(args.id)
        elif command == "retry":
            out = engine.retry(args.id)
        elif command == "diagnose":
            out = engine.diagnose_failure(args.id)
        else:  # pragma: no cover - argparse enforces choices
            raise ValueError(f"unknown command: {command}")
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    except (KeyError, ValueError, TypeError, RuntimeError, TimeoutError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            try:
                engine.shutdown(wait=True)
            except Exception:
                pass


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
