"""Offline tests for planarmag.studio.tasks.

Only synthetic in-process handlers, SQLite databases in temporary directories and
short-lived helper subprocesses (process-kill recovery / cross-process lock
probes) are used.  No real solver, RPC port, network or external AEDT process
is touched or launched.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = str(ROOT / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)
sys.dont_write_bytecode = True

from planarmag.studio import tasks  # noqa: E402
from planarmag.studio.tasks import TaskEngine  # noqa: E402

ENV = {
    **os.environ,
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONPATH": SRC + os.pathsep + os.environ.get("PYTHONPATH", ""),
}

CHILD_SCRIPT = r'''
import json, os, sys, time
from pathlib import Path

ws, info_path, src = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, src)
from planarmag.studio.tasks import TaskEngine

eng = TaskEngine(ws, max_workers=2)

def long_handler(job, ctx):
    ctx.log("INFO", "long handler running")
    while True:
        time.sleep(0.05)

def pausable_handler(job, ctx):
    ctx.checkpoint({"phase": "paused", "value": 7})
    ctx.log("INFO", "pausable handler waiting for pause")
    while True:
        ctx.wait_if_paused()
        time.sleep(0.02)

def quick_handler(job, ctx):
    return {"tag": job["params"]["tag"]}

eng.register_handler("long", long_handler)
eng.register_handler("pausable", pausable_handler)
eng.register_handler("quick", quick_handler)
eng.start()
a = eng.submit("long", {"n": 1}, key="crash-long")
b = eng.submit("pausable", {"n": 1}, key="crash-pausable")
deadline = time.time() + 15
while time.time() < deadline:
    ja = eng.get_job(a["id"])
    jb = eng.get_job(b["id"])
    if ja["status"] == "RUNNING" and jb["checkpoint"] == {"phase": "paused", "value": 7}:
        break
    time.sleep(0.02)
else:
    raise SystemExit("child setup timeout")
eng.pause(b["id"])
while time.time() < deadline and eng.get_job(b["id"])["status"] != "PAUSED":
    time.sleep(0.02)
if eng.get_job(b["id"])["status"] != "PAUSED":
    raise SystemExit("child pause timeout")
c = eng.submit("quick", {"tag": "after-restart"}, key="crash-quick")
info = {
    "a": a["id"], "b": b["id"], "c": c["id"], "child_pid": os.getpid(),
    "a_status": eng.get_job(a["id"])["status"], "b_status": eng.get_job(b["id"])["status"],
    "c_status": eng.get_job(c["id"])["status"],
}
tmp_path = info_path + ".tmp"
Path(tmp_path).write_text(json.dumps(info), encoding="utf-8")
os.replace(tmp_path, info_path)
time.sleep(120)
'''


class StudioTaskTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="pmdos_tasks_")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.ws = self.tmp / "ws"

    def engine(self, ws: Path | None = None, **kwargs) -> TaskEngine:
        eng = TaskEngine(ws or self.ws, **kwargs)
        self.addCleanup(self._shutdown_quiet, eng)
        return eng

    @staticmethod
    def _shutdown_quiet(eng: TaskEngine) -> None:
        try:
            eng.shutdown(wait=True)
        except Exception:
            pass

    def wait_until(self, predicate, timeout: float = 6.0, interval: float = 0.01, message: str = "condition"):
        deadline = time.monotonic() + timeout
        last_exc = None
        while time.monotonic() < deadline:
            try:
                value = predicate()
                if value:
                    return value
            except Exception as exc:  # pragma: no cover - diagnostic aid
                last_exc = exc
            time.sleep(interval)
        self.fail(f"timed out waiting for {message}" + (f" (last error: {last_exc!r})" if last_exc else ""))


class SubmitAndCacheTests(StudioTaskTestCase):
    def test_submit_cache_hit_force_and_custom_key(self):
        calls = []
        guard = threading.Lock()

        def echo(job, ctx):
            with guard:
                calls.append(job["params"])
            ctx.log("INFO", "echo running")
            self.assertTrue(ctx.workdir.is_dir())
            return {"echo": job["params"], "attempt": ctx.attempt, "round": ctx.round}

        eng = self.engine()
        eng.register_handler("echo", echo)
        params = {"b": 2, "a": [1, 2]}
        first = eng.submit("echo", params)
        self.assertFalse(first["cache_hit"])
        self.assertFalse(first["reused"])
        done = eng.wait(first["id"], timeout=5)
        self.assertEqual(done["status"], "SUCCEEDED")
        self.assertEqual(done["result"], {"echo": params, "attempt": 1, "round": 1})
        self.assertEqual(done["attempts"], 1)
        self.assertEqual(done["round"], 1)
        self.assertEqual(len(done["receipts"]), 1)
        self.assertEqual(done["receipts"][0]["status"], "SUCCEEDED")
        self.assertEqual(len(calls), 1)
        expected = hashlib.sha256(
            json.dumps({"kind": "echo", "params": params}, sort_keys=True, separators=(",", ":"),
                       ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        self.assertEqual(done["dedupe_key"], expected)

        # Cache hit with reordered keys: the handler is not invoked again.
        cached = eng.submit("echo", {"a": [1, 2], "b": 2})
        self.assertTrue(cached["cache_hit"])
        self.assertEqual(cached["id"], first["id"])
        self.assertEqual(cached["status"], "SUCCEEDED")
        self.assertEqual(len(calls), 1)

        # Same params but different kind is not a cache hit.
        eng.register_handler("echo2", echo)
        other_kind = eng.submit("echo2", params)
        self.assertNotEqual(other_kind["id"], first["id"])
        self.assertFalse(other_kind["cache_hit"])
        self.assertEqual(eng.wait(other_kind["id"], timeout=5)["status"], "SUCCEEDED")
        self.assertEqual(len(calls), 2)

        # force=True creates a fresh job with the same params.
        forced = eng.submit("echo", params, force=True)
        self.assertFalse(forced["cache_hit"])
        self.assertNotEqual(forced["id"], first["id"])
        self.assertTrue(forced["forced"])
        self.assertEqual(forced["params"], params)
        self.assertEqual(forced["dedupe_key"], expected)
        self.assertEqual(eng.wait(forced["id"], timeout=5)["status"], "SUCCEEDED")
        self.assertEqual(len(calls), 3)

        # A later non-forced submit hits the latest SUCCEEDED job (the forced one).
        post_force = eng.submit("echo", params)
        self.assertTrue(post_force["cache_hit"])
        self.assertEqual(post_force["id"], forced["id"])
        self.assertEqual(len(calls), 3)

        # Custom key dedupe ignores differing params.
        k1 = eng.submit("echo", {"v": 1}, key="custom-key")
        self.assertEqual(eng.wait(k1["id"], timeout=5)["status"], "SUCCEEDED")
        k2 = eng.submit("echo", {"v": 2}, key="custom-key")
        self.assertTrue(k2["cache_hit"])
        self.assertEqual(k2["id"], k1["id"])
        self.assertEqual(k2["params"], {"v": 1})
        self.assertEqual(k2["key"], "custom-key")
        self.assertEqual(len(calls), 4)
        k3 = eng.submit("echo", {"v": 1}, key="another-key")
        self.assertFalse(k3["cache_hit"])
        self.assertNotEqual(k3["id"], k1["id"])
        self.assertEqual(eng.wait(k3["id"], timeout=5)["status"], "SUCCEEDED")
        self.assertEqual(len(calls), 5)

    def test_concurrent_same_key_runs_handler_once(self):
        counter = {"n": 0}
        guard = threading.Lock()

        def slow(job, ctx):
            with guard:
                counter["n"] += 1
            time.sleep(0.08)
            return {"v": job["params"]["v"]}

        e1 = self.engine(max_workers=2)
        e2 = self.engine(max_workers=2)
        for eng in (e1, e2):
            eng.register_handler("slow", slow)
            eng.start()

        def wave(n_threads: int):
            barrier = threading.Barrier(n_threads)
            results = []
            errors = []

            def call(i):
                try:
                    barrier.wait(timeout=5)
                    eng = e1 if i % 2 == 0 else e2
                    results.append(eng.submit("slow", {"v": 7}))
                except Exception as exc:  # pragma: no cover - failure capture
                    errors.append(exc)

            threads = [threading.Thread(target=call, args=(i,)) for i in range(n_threads)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
            return results, errors

        results, errors = wave(8)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 8)
        ids = {r["id"] for r in results}
        self.assertEqual(len(ids), 1)
        jid = ids.pop()
        done = e1.wait(jid, timeout=5)
        self.assertEqual(done["status"], "SUCCEEDED")
        self.assertEqual(done["result"], {"v": 7})
        self.assertEqual(counter["n"], 1)
        self.assertEqual(done["attempts"], 1)
        self.assertEqual(len(done["receipts"]), 1)

        cached, errors2 = wave(8)
        self.assertEqual(errors2, [])
        self.assertEqual({r["id"] for r in cached}, {jid})
        self.assertTrue(all(r["cache_hit"] for r in cached))
        self.assertEqual(counter["n"], 1)

    def test_validation_state_errors_and_held_jobs(self):
        with self.assertRaises(ValueError):
            TaskEngine(self.ws, max_workers=0)
        eng = self.engine()
        calls = []

        def quick(job, ctx):
            calls.append(job["params"])
            return {"ok": True}

        eng.register_handler("quick", quick)
        with self.assertRaises(ValueError):
            eng.submit("quick", {"x": float("nan")})
        with self.assertRaises(ValueError):
            eng.submit("quick", {"x": 1}, timeout_s=0)
        with self.assertRaises(ValueError):
            eng.submit("quick", {"x": 1}, max_attempts=0)
        with self.assertRaises(TypeError):
            eng.submit("quick", [1, 2])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            eng.submit("quick", {"resource_lock": 123})
        with self.assertRaises(ValueError):
            eng.submit("quick", {"resource_lock": ["ok", ""]})
        with self.assertRaises(ValueError):
            eng.submit("", {"x": 1})
        self.assertIsNone(eng.get_job("missing"))
        self.assertEqual(eng.get_logs("missing"), [])
        with self.assertRaises(KeyError):
            eng.wait("missing", timeout=0.1)
        with self.assertRaises(KeyError):
            eng.pause("missing")
        with self.assertRaises(KeyError):
            eng.resume("missing")
        with self.assertRaises(KeyError):
            eng.cancel("missing")
        with self.assertRaises(KeyError):
            eng.retry("missing")

        # auto_start=False holds the job as PENDING until resume clears the hold.
        eng.start()
        held = eng.submit("quick", {"x": "held"}, auto_start=False)
        self.assertEqual(held["status"], "PENDING")
        self.assertTrue(held["held"])
        time.sleep(0.15)
        self.assertEqual(eng.get_job(held["id"])["status"], "PENDING")
        self.assertEqual(calls, [])
        paused = eng.pause(held["id"])
        self.assertEqual(paused["status"], "PAUSED")
        resumed = eng.resume(held["id"])
        self.assertEqual(resumed["status"], "PENDING")
        self.assertFalse(resumed["held"])
        done = eng.wait(held["id"], timeout=5)
        self.assertEqual(done["status"], "SUCCEEDED")
        self.assertEqual(done["result"], {"ok": True})
        self.assertEqual(len(calls), 1)

        # Invalid transitions on terminal jobs.
        with self.assertRaises(ValueError):
            eng.pause(held["id"])
        with self.assertRaises(ValueError):
            eng.resume(held["id"])
        with self.assertRaises(ValueError):
            eng.retry(held["id"])

        # Unknown kind stays PENDING and runs once its handler is registered.
        late = eng.submit("late_kind", {"a": 1})
        time.sleep(0.12)
        self.assertEqual(eng.get_job(late["id"])["status"], "PENDING")
        self.assertEqual(eng.get_job(late["id"])["attempts"], 0)
        self.assertTrue(any("no handler registered" in l["message"] for l in eng.get_logs(late["id"])))
        eng.register_handler("late_kind", lambda job, ctx: {"late": True})
        late_done = eng.wait(late["id"], timeout=5)
        self.assertEqual(late_done["status"], "SUCCEEDED")
        self.assertEqual(late_done["result"], {"late": True})

        # auto_start=True lazily starts a fresh engine.
        fresh = self.engine(ws=self.tmp / "ws_fresh")
        fresh.register_handler("quick", lambda job, ctx: {"fresh": True})
        jf = fresh.submit("quick", {"f": 1})
        self.assertEqual(fresh.wait(jf["id"], timeout=5)["status"], "SUCCEEDED")

    def test_public_methods_accept_spec_keyword_names(self):
        eng = self.engine()
        flag = {"fail": True}

        def kw(job, ctx):
            if flag["fail"]:
                flag["fail"] = False
                raise RuntimeError("temporary failure")
            return {"kw": True}

        eng.register_handler("kw", kw)
        j = eng.submit("kw", {"a": 1}, key="kw-1")
        d = eng.wait(id=j["id"], timeout=5)
        self.assertEqual(d["status"], "FAILED")
        self.assertEqual(eng.get_job(id=j["id"])["status"], "FAILED")
        self.assertTrue(eng.get_logs(id=j["id"], after=0, limit=2))
        r = eng.retry(id=j["id"])
        self.assertEqual(r["status"], "PENDING")
        d2 = eng.wait(id=j["id"], timeout=5)
        self.assertEqual(d2["status"], "SUCCEEDED")
        # pause/resume keywords on a held job: resume() returns the post-commit
        # PENDING snapshot deterministically; the scheduler starts it afterwards.
        paused_job = eng.submit("kw", {"a": 2}, auto_start=False)
        self.assertEqual(paused_job["status"], "PENDING")
        self.assertEqual(eng.pause(id=paused_job["id"])["status"], "PAUSED")
        resumed = eng.resume(id=paused_job["id"])
        self.assertEqual(resumed["status"], "PENDING")
        self.assertFalse(resumed["held"])
        paused_done = eng.wait(id=paused_job["id"], timeout=5)
        self.assertEqual(paused_done["status"], "SUCCEEDED")
        self.assertEqual(paused_done["result"], {"kw": True})

        # cancel keyword on a still-held PENDING job is synchronous and deterministic:
        # the scheduler never picks a held job, so CANCELLED cannot race with dispatch.
        held = eng.submit("kw", {"a": 3}, auto_start=False)
        self.assertEqual(held["status"], "PENDING")
        self.assertTrue(held["held"])
        cancelled = eng.cancel(id=held["id"])
        self.assertEqual(cancelled["status"], "CANCELLED")
        self.assertEqual(cancelled["error"], "cancelled")
        self.assertEqual(cancelled["receipts"], [])
        time.sleep(0.08)
        self.assertEqual(eng.get_job(id=held["id"])["status"], "CANCELLED")
        # retry keyword re-queues CANCELLED as round 2 and returns the PENDING snapshot.
        retried = eng.retry(id=held["id"])
        self.assertEqual(retried["status"], "PENDING")
        self.assertEqual(retried["round"], 2)
        self.assertEqual(retried["attempts"], 0)
        done = eng.wait(id=held["id"], timeout=5)
        self.assertEqual(done["status"], "SUCCEEDED")
        self.assertEqual(done["result"], {"kw": True})
        self.assertEqual([r["status"] for r in done["receipts"]], ["SUCCEEDED"])


class FailureHandlingTests(StudioTaskTestCase):
    def test_failure_receipt_logs_diagnosis_retry_and_persistence(self):
        state = {"calls": 0}

        def flaky(job, ctx):
            state["calls"] += 1
            ctx.log("INFO", f"flaky call {state['calls']}")
            if state["calls"] == 1:
                raise RuntimeError("license checkout failed: no license available for solver")
            return {"ok": True, "calls": state["calls"]}

        eng = self.engine()
        eng.register_handler("flaky", flaky)
        j = eng.submit("flaky", {"case": 1}, timeout_s=5, max_attempts=1)
        done = eng.wait(j["id"], timeout=5)
        self.assertEqual(done["status"], "FAILED")
        self.assertIn("RuntimeError", done["error"])
        self.assertIn("license", done["error"])
        self.assertIsNone(done["result"])
        self.assertTrue(done["finished_at"])
        diag = done["diagnosis"]
        self.assertEqual(diag["code"], "license")
        self.assertIn("许可证", diag["category"])
        self.assertTrue(diag["advice"] and "许可证" in diag["advice"])
        self.assertTrue(diag["suggestions"])
        receipts = done["receipts"]
        self.assertEqual(len(receipts), 1)
        receipt = receipts[0]
        self.assertEqual(receipt["status"], "FAILED")
        self.assertEqual(receipt["round"], 1)
        self.assertEqual(receipt["attempt"], 1)
        self.assertIn("RuntimeError", receipt["error"])
        self.assertIn("Traceback", receipt["traceback"])
        self.assertIn("RuntimeError", receipt["traceback"])
        self.assertIsNotNone(receipt["finished_at"])
        self.assertGreaterEqual(receipt["elapsed_s"], 0.0)
        logs = eng.get_logs(j["id"])
        self.assertTrue(any(l["level"] == "ERROR" and "license" in l["message"] for l in logs))
        self.assertTrue(any("traceback summary" in l["message"].lower() and "RuntimeError" in l["message"] for l in logs))
        self.assertTrue(any(l["message"] == "flaky call 1" for l in logs))

        # Persistence across engine shutdown / fresh instance.
        eng.shutdown(wait=True)
        probe = self.engine()
        stored = probe.get_job(j["id"])
        self.assertEqual(stored["status"], "FAILED")
        self.assertEqual(stored["diagnosis"]["code"], "license")
        self.assertEqual(len(stored["receipts"]), 1)
        self.assertEqual(stored["error"], done["error"])
        self.assertEqual(probe.get_logs(j["id"]), logs)
        rediag = probe.diagnose_failure(stored)
        self.assertEqual(rediag["code"], "license")
        self.assertEqual(stored["diagnosis"], rediag)

        # retry() is only allowed for FAILED/CANCELLED and creates a new round.
        retried = eng.retry(j["id"])
        self.assertEqual(retried["status"], "PENDING")
        self.assertEqual(retried["round"], 2)
        self.assertEqual(retried["attempts"], 0)
        self.assertIsNone(retried["error"])
        self.assertIsNone(retried["diagnosis"])
        eng.start()
        done2 = eng.wait(j["id"], timeout=5)
        self.assertEqual(done2["status"], "SUCCEEDED")
        self.assertEqual(done2["result"], {"ok": True, "calls": 2})
        self.assertEqual(done2["round"], 2)
        self.assertEqual(done2["attempts"], 1)
        self.assertIsNone(done2["error"])
        self.assertIsNone(done2["diagnosis"])
        self.assertEqual([r["status"] for r in done2["receipts"]], ["FAILED", "SUCCEEDED"])
        self.assertEqual([r["round"] for r in done2["receipts"]], [1, 2])
        self.assertEqual([r["attempt"] for r in done2["receipts"]], [1, 1])
        logs2 = eng.get_logs(j["id"])
        self.assertGreater(len(logs2), len(logs))
        self.assertEqual(logs2[: len(logs)], logs)
        with self.assertRaises(ValueError):
            eng.retry(j["id"])

    def test_automatic_retry_exhaustion_and_diagnosis_keywords(self):
        state = {"n": 0}

        def bad(job, ctx):
            state["n"] += 1
            raise ValueError(f"Out of memory while allocating mesh buffer (call {state['n']})")

        eng = self.engine()
        eng.register_handler("bad", bad)
        j = eng.submit("bad", {"m": 1}, max_attempts=2)
        done = eng.wait(j["id"], timeout=5)
        self.assertEqual(done["status"], "FAILED")
        self.assertEqual(done["attempts"], 2)
        self.assertEqual(done["round"], 1)
        self.assertEqual([r["status"] for r in done["receipts"]], ["FAILED", "FAILED"])
        self.assertEqual([r["attempt"] for r in done["receipts"]], [1, 2])
        self.assertEqual(done["diagnosis"]["code"], "memory")
        self.assertIn("内存", done["diagnosis"]["category"])
        msgs = [l["message"] for l in eng.get_logs(j["id"])]
        self.assertTrue(any("retrying" in m for m in msgs))
        self.assertTrue(any("exhausted" in m for m in msgs))

        state2 = {"n": 0}

        def flaky(job, ctx):
            state2["n"] += 1
            if state2["n"] == 1:
                raise ConnectionError("connection refused by solver RPC port 1080")
            return {"ok": True, "attempt": ctx.attempt}

        eng.register_handler("flaky", flaky)
        j2 = eng.submit("flaky", {"f": 1}, max_attempts=2)
        d2 = eng.wait(j2["id"], timeout=5)
        self.assertEqual(d2["status"], "SUCCEEDED")
        self.assertEqual(d2["attempts"], 2)
        self.assertEqual(d2["result"], {"ok": True, "attempt": 2})
        self.assertEqual([r["status"] for r in d2["receipts"]], ["FAILED", "SUCCEEDED"])
        self.assertIsNone(d2["error"])
        self.assertIsNone(d2["diagnosis"])
        self.assertIn("ConnectionError", d2["receipts"][0]["error"])
        self.assertIn("Traceback", d2["receipts"][0]["traceback"])

        # Logs-only diagnosis: generic exception text, but the log line names the cause.
        def loggy(job, ctx):
            ctx.log("ERROR", "socket connect failed: connection refused on RPC port 1080")
            raise RuntimeError("boom")

        eng.register_handler("loggy", loggy)
        j3 = eng.submit("loggy", {"l": 1})
        d3 = eng.wait(j3["id"], timeout=5)
        self.assertEqual(d3["status"], "FAILED")
        self.assertEqual(d3["diagnosis"]["code"], "connection")

        cases = [
            ({"error": "timeout after 5s"}, "timeout", "超时"),
            ({"error": "MemoryError: std::bad_alloc"}, "memory", "内存"),
            ({"error": "License checkout failed"}, "license", "许可证"),
            ({"error": "could not acquire lock solver:aedt"}, "lock", "锁"),
            ({"error": "process killed by SIGKILL"}, "killed", "终止"),
            ({"error": "Connection refused on RPC port 1080"}, "connection", "连接"),
        ]
        for job, code, word in cases:
            diag = eng.diagnose_failure(job)
            self.assertEqual(diag["code"], code, job)
            self.assertIn(word, diag["category"])
            self.assertTrue(diag["advice"] and diag["suggestions"])
            self.assertEqual(job["diagnosis"], diag)
        unknown = {"error": "something odd happened"}
        diag = eng.diagnose_failure(unknown)
        self.assertEqual(diag["code"], "unknown")
        self.assertIn("未知", diag["category"])

    def test_timeout_fails_without_waiting_for_uncooperative_handler(self):
        eng = self.engine()

        def sleeper(job, ctx):
            ctx.log("INFO", "sleeper started")
            time.sleep(0.35)
            return {"late": True}

        eng.register_handler("sleeper", sleeper)
        t0 = time.monotonic()
        j = eng.submit("sleeper", {"x": 1}, timeout_s=0.06)
        done = eng.wait(j["id"], timeout=5)
        elapsed = time.monotonic() - t0
        self.assertEqual(done["status"], "FAILED")
        self.assertIn("timeout", done["error"].lower())
        self.assertLess(elapsed, 0.30, "timeout must be enforced by the scheduler watchdog")
        self.assertEqual(done["diagnosis"]["code"], "timeout")
        self.assertIn("超时", done["diagnosis"]["category"])
        self.assertEqual(len(done["receipts"]), 1)
        self.assertEqual(done["receipts"][0]["status"], "TIMEOUT")
        self.assertIn("timeout", done["receipts"][0]["error"].lower())

        def cooperative(job, ctx):
            for i in range(200):
                ctx.checkpoint({"i": i})
                time.sleep(0.01)
            return {"i": "done"}

        eng.register_handler("cooperative", cooperative)
        j2 = eng.submit("cooperative", {"y": 1}, timeout_s=0.07, max_attempts=1)
        d2 = eng.wait(j2["id"], timeout=5)
        self.assertEqual(d2["status"], "FAILED")
        self.assertEqual(d2["receipts"][0]["status"], "TIMEOUT")
        self.assertEqual(d2["diagnosis"]["code"], "timeout")
        self.assertIsNotNone(d2["checkpoint"])
        self.assertLess(d2["checkpoint"]["i"], 40)

        # Once the timed-out zombie handler returns, the worker slot is usable again.
        eng.register_handler("quick", lambda job, ctx: {"quick": True})
        d3 = eng.wait(eng.submit("quick", {"z": 1})["id"], timeout=5)
        self.assertEqual(d3["status"], "SUCCEEDED")
        self.assertTrue(d3["result"]["quick"])

    def test_timeout_auto_retry_until_max_attempts(self):
        eng = self.engine(max_workers=2)

        def slow(job, ctx):
            time.sleep(0.25)
            return {"never": True}

        eng.register_handler("slow", slow)
        j = eng.submit("slow", {"a": 1}, timeout_s=0.05, max_attempts=2)
        done = eng.wait(j["id"], timeout=5)
        self.assertEqual(done["status"], "FAILED")
        self.assertEqual(done["attempts"], 2)
        self.assertEqual([r["status"] for r in done["receipts"]], ["TIMEOUT", "TIMEOUT"])
        self.assertEqual([r["attempt"] for r in done["receipts"]], [1, 2])
        self.assertIn("timeout", done["error"].lower())
        self.assertEqual(done["diagnosis"]["code"], "timeout")


class ControlTests(StudioTaskTestCase):
    def test_cancel_running_pending_held_and_retry_cancelled(self):
        eng = self.engine(max_workers=1)
        release = threading.Event()
        started1 = threading.Event()
        blocker_calls = []

        def blocker(job, ctx):
            blocker_calls.append(job["params"]["k"])
            if job["params"]["k"] == 1:
                started1.set()
                while not release.is_set():
                    if ctx.should_cancel():
                        return {"aborted": True}
                    time.sleep(0.01)
                return {"released": True}
            return {"k": job["params"]["k"]}

        eng.register_handler("blocker", blocker)
        j1 = eng.submit("blocker", {"k": 1})
        self.assertTrue(started1.wait(5))
        self.wait_until(lambda: eng.get_job(j1["id"])["status"] == "RUNNING", message="j1 RUNNING")

        # PENDING cancel: j2 never starts.
        j2 = eng.submit("blocker", {"k": 2})
        time.sleep(0.05)
        pending = eng.get_job(j2["id"])
        self.assertEqual(pending["status"], "PENDING")
        self.assertEqual(pending["attempts"], 0)
        cj2 = eng.cancel(j2["id"])
        self.assertEqual(cj2["status"], "CANCELLED")
        self.assertIn("cancel", cj2["error"])
        self.assertTrue(cj2["cancel_requested"])
        self.assertTrue(cj2["finished_at"])
        self.assertEqual(cj2["attempts"], 0)
        self.assertEqual(cj2["receipts"], [])

        # Held PENDING cancel (auto_start=False) never runs either.
        j3 = eng.submit("blocker", {"k": 3}, auto_start=False)
        self.assertEqual(j3["status"], "PENDING")
        self.assertTrue(j3["held"])
        cj3 = eng.cancel(j3["id"])
        self.assertEqual(cj3["status"], "CANCELLED")
        self.assertEqual(cj3["receipts"], [])

        release.set()
        d1 = eng.wait(j1["id"], timeout=5)
        self.assertEqual(d1["status"], "SUCCEEDED")
        self.assertEqual(d1["result"], {"released": True})
        time.sleep(0.08)
        self.assertEqual(eng.get_job(j2["id"])["status"], "CANCELLED")
        self.assertEqual(eng.get_job(j3["id"])["status"], "CANCELLED")
        self.assertEqual(blocker_calls, [1])

        # RUNNING cooperative cancel + retry of a CANCELLED job.
        counter_calls = {"n": 0}

        def counter(job, ctx):
            counter_calls["n"] += 1
            if counter_calls["n"] > 1:
                return {"fast": True, "attempt": ctx.attempt}
            for i in range(400):
                if ctx.should_cancel():
                    ctx.log("INFO", f"cancelled at step {i}")
                    return {"stopped_at": i}
                ctx.checkpoint({"i": i})
                if i % 5 == 0:
                    ctx.log("INFO", f"count {i}")
                time.sleep(0.01)
            return {"stopped_at": None}

        eng.register_handler("counter", counter)
        j4 = eng.submit("counter", {"q": 1})
        self.wait_until(
            lambda: eng.get_job(j4["id"])["status"] == "RUNNING"
            and (eng.get_job(j4["id"])["checkpoint"] or {}).get("i", -1) >= 3,
            message="counter checkpoint >= 3",
        )
        cp_before = eng.get_job(j4["id"])["checkpoint"]["i"]
        c4 = eng.cancel(j4["id"])
        self.assertTrue(c4["cancel_requested"] or c4["status"] == "CANCELLED")
        d4 = eng.wait(j4["id"], timeout=5)
        self.assertEqual(d4["status"], "CANCELLED")
        self.assertIsNone(d4["result"])
        self.assertEqual(d4["error"], "cancelled")
        self.assertTrue(d4["cancel_requested"])
        self.assertEqual(d4["receipts"][-1]["status"], "CANCELLED")
        self.assertGreaterEqual(d4["checkpoint"]["i"], cp_before)
        self.assertLess(d4["checkpoint"]["i"], 400)
        self.assertEqual(counter_calls["n"], 1)
        logs4 = [l["message"] for l in eng.get_logs(j4["id"])]
        self.assertTrue(any("cancel" in m.lower() for m in logs4))
        saved_checkpoint = d4["checkpoint"]

        retried = eng.retry(j4["id"])
        self.assertEqual(retried["status"], "PENDING")
        self.assertEqual(retried["round"], 2)
        self.assertEqual(retried["checkpoint"], saved_checkpoint)
        d4b = eng.wait(j4["id"], timeout=5)
        self.assertEqual(d4b["status"], "SUCCEEDED")
        self.assertEqual(d4b["result"], {"fast": True, "attempt": 1})
        self.assertEqual(d4b["round"], 2)
        self.assertEqual(d4b["receipts"][-1]["status"], "SUCCEEDED")
        self.assertEqual([r["status"] for r in d4b["receipts"]], ["CANCELLED", "SUCCEEDED"])
        self.assertEqual(counter_calls["n"], 2)

        # cancel on a terminal job is an idempotent no-op
        again = eng.cancel(j4["id"])
        self.assertEqual(again["status"], "SUCCEEDED")

    def test_pause_resume_running_and_pending(self):
        eng = self.engine(max_workers=1)
        block = threading.Event()
        block_started = threading.Event()

        def gate(job, ctx):
            block_started.set()
            while not block.is_set():
                time.sleep(0.01)
            return {"gate": True}

        def stepper(job, ctx):
            total = job["params"]["steps"]
            start_at = (job.get("checkpoint") or {}).get("i", 0)
            for i in range(start_at + 1, total + 1):
                ctx.checkpoint({"i": i})
                ctx.log("INFO", f"step {i}")
                ctx.wait_if_paused()
                time.sleep(0.015)
            return {"done": total, "last": (ctx.get_checkpoint() or {}).get("i")}

        eng.register_handler("gate", gate)
        eng.register_handler("stepper", stepper)

        # Pause a PENDING job: it never runs while paused and runs after resume.
        jg = eng.submit("gate", {"g": 1})
        self.assertTrue(block_started.wait(5))
        js = eng.submit("stepper", {"steps": 8})
        time.sleep(0.05)
        self.assertEqual(eng.get_job(js["id"])["status"], "PENDING")
        p_pending = eng.pause(js["id"])
        self.assertEqual(p_pending["status"], "PAUSED")
        self.assertTrue(p_pending["pause_requested"])
        block.set()
        self.assertEqual(eng.wait(jg["id"], timeout=5)["status"], "SUCCEEDED")
        time.sleep(0.15)
        st = eng.get_job(js["id"])
        self.assertEqual(st["status"], "PAUSED")
        self.assertEqual(st["attempts"], 0)
        self.assertEqual(st["receipts"], [])
        r_pending = eng.resume(js["id"])
        self.assertEqual(r_pending["status"], "PENDING")
        ds = eng.wait(js["id"], timeout=5)
        self.assertEqual(ds["status"], "SUCCEEDED")
        self.assertEqual(ds["result"], {"done": 8, "last": 8})
        self.assertEqual(ds["attempts"], 1)
        self.assertEqual(ds["round"], 1)
        self.assertEqual([r["status"] for r in ds["receipts"]], ["SUCCEEDED"])

        # Pause a RUNNING job at its cooperative checkpoint and resume in-place.
        js2 = eng.submit("stepper", {"steps": 40})
        self.wait_until(
            lambda: (eng.get_job(js2["id"])["checkpoint"] or {}).get("i", 0) >= 3,
            message="stepper checkpoint >= 3",
        )
        p_run = eng.pause(js2["id"])
        self.assertIn(p_run["status"], ("RUNNING", "PAUSED"))
        self.wait_until(lambda: eng.get_job(js2["id"])["status"] == "PAUSED", message="stepper PAUSED")
        paused_job = eng.get_job(js2["id"])
        cp1 = paused_job["checkpoint"]["i"]
        self.assertEqual(paused_job["attempts"], 1)
        self.assertTrue(paused_job["pause_requested"])
        time.sleep(0.16)
        still = eng.get_job(js2["id"])
        self.assertEqual(still["status"], "PAUSED")
        self.assertEqual(still["checkpoint"]["i"], cp1, "handler must not advance while paused")
        r_run = eng.resume(js2["id"])
        self.assertEqual(r_run["status"], "RUNNING")
        d2 = eng.wait(js2["id"], timeout=8)
        self.assertEqual(d2["status"], "SUCCEEDED")
        self.assertEqual(d2["result"], {"done": 40, "last": 40})
        self.assertEqual(d2["attempts"], 1)
        self.assertEqual(d2["round"], 1)
        self.assertEqual(d2["checkpoint"], {"i": 40})
        self.assertEqual(len(d2["receipts"]), 1)
        self.assertEqual(d2["receipts"][0]["status"], "SUCCEEDED")
        self.assertFalse(d2["pause_requested"])
        msgs = [l["message"] for l in eng.get_logs(js2["id"])]
        self.assertTrue(any("paused at checkpoint" in m for m in msgs))
        self.assertTrue(any("resumed from pause" in m for m in msgs))

        # Cancelling a PAUSED job finalizes it as CANCELLED without resuming.
        js3 = eng.submit("stepper", {"steps": 60})
        self.wait_until(
            lambda: (eng.get_job(js3["id"])["checkpoint"] or {}).get("i", 0) >= 2,
            message="stepper3 checkpoint >= 2",
        )
        eng.pause(js3["id"])
        self.wait_until(lambda: eng.get_job(js3["id"])["status"] == "PAUSED", message="stepper3 PAUSED")
        c_paused = eng.cancel(js3["id"])
        self.assertTrue(c_paused["cancel_requested"] or c_paused["status"] == "CANCELLED")
        d3 = eng.wait(js3["id"], timeout=5)
        self.assertEqual(d3["status"], "CANCELLED")
        self.assertEqual(d3["error"], "cancelled")
        self.assertEqual(d3["receipts"][-1]["status"], "CANCELLED")
        self.assertEqual(eng.get_job(js3["id"])["status"], "CANCELLED")

        with self.assertRaises(ValueError):
            eng.pause(js2["id"])
        with self.assertRaises(ValueError):
            eng.resume(js2["id"])

    def test_graceful_shutdown_suspends_paused_job_and_resume_from_checkpoint(self):
        total = 15
        eng = self.engine(max_workers=1)

        def steps(job, ctx):
            start = (job.get("checkpoint") or {}).get("i", 0)
            for i in range(start + 1, total + 1):
                ctx.checkpoint({"i": i})
                ctx.wait_if_paused()
                time.sleep(0.01)
            return {"last": (ctx.get_checkpoint() or {}).get("i")}

        eng.register_handler("steps", steps)
        j = eng.submit("steps", {"s": 1}, timeout_s=15)
        self.wait_until(lambda: (eng.get_job(j["id"])["checkpoint"] or {}).get("i", 0) >= 2, message="checkpoint >= 2")
        eng.pause(j["id"])
        self.wait_until(lambda: eng.get_job(j["id"])["status"] == "PAUSED", message="PAUSED")
        cp = eng.get_job(j["id"])["checkpoint"]["i"]
        eng.shutdown(wait=True)  # must not hang; paused attempt is suspended, job stays PAUSED

        probe = self.engine()
        stored = probe.get_job(j["id"])
        self.assertEqual(stored["status"], "PAUSED")
        self.assertEqual(stored["checkpoint"], {"i": cp})
        self.assertEqual(stored["attempts"], 0)
        self.assertEqual([r["status"] for r in stored["receipts"]], ["PAUSED"])
        self.assertIsNone(stored["error"])

        eng2 = self.engine(max_workers=1)
        seen = {}

        def steps2(job, ctx):
            seen["job_checkpoint"] = job.get("checkpoint")
            seen["ctx_checkpoint"] = ctx.get_checkpoint()
            start = (job.get("checkpoint") or {}).get("i", 0)
            for i in range(start + 1, total + 1):
                ctx.checkpoint({"i": i})
                ctx.wait_if_paused()
                time.sleep(0.01)
            return {"last": (ctx.get_checkpoint() or {}).get("i"), "resumed_from": start}

        eng2.register_handler("steps", steps2)
        eng2.start()
        time.sleep(0.1)
        self.assertEqual(eng2.get_job(j["id"])["status"], "PAUSED")
        self.assertEqual(seen, {})
        resumed = eng2.resume(j["id"])
        self.assertEqual(resumed["status"], "PENDING")
        done = eng2.wait(j["id"], timeout=6)
        self.assertEqual(done["status"], "SUCCEEDED")
        self.assertEqual(done["result"], {"last": total, "resumed_from": cp})
        self.assertEqual(seen["job_checkpoint"], {"i": cp})
        self.assertEqual(seen["ctx_checkpoint"], {"i": cp})
        self.assertEqual(done["attempts"], 1)
        self.assertEqual(done["round"], 1)
        self.assertEqual([r["status"] for r in done["receipts"]], ["PAUSED", "SUCCEEDED"])


class LockTests(StudioTaskTestCase):
    def test_resource_lock_serializes_jobs_and_releases(self):
        eng = self.engine(max_workers=4)
        guard = threading.Lock()
        timeline = []
        gates = {}

        def locked(job, ctx):
            ident = job["params"]["id"]
            with guard:
                timeline.append(("start", ident))
            ctx.log("INFO", f"start {ident}")
            gate = gates.get(job["params"].get("gate"))
            if gate is not None:
                gate.wait(5)
            time.sleep(0.03)
            with guard:
                timeline.append(("end", ident))
            return {"id": ident}

        eng.register_handler("locked", locked)
        jobs = [eng.submit("locked", {"id": f"a{i}", "resource_lock": "solver:aedt"}) for i in range(3)]
        for job in jobs:
            self.assertEqual(eng.wait(job["id"], timeout=8)["status"], "SUCCEEDED")
        aedt_names = {f"a{i}" for i in range(3)}
        max_concurrent = 0
        open_now = set()
        for kind, ident in timeline:
            if ident not in aedt_names:
                continue
            if kind == "start":
                open_now.add(ident)
                max_concurrent = max(max_concurrent, len(open_now))
            else:
                open_now.discard(ident)
        self.assertEqual(max_concurrent, 1)
        self.assertEqual(open_now, set())

        # A held solver:aedt job blocks a second solver:aedt job but not other locks.
        gates["hold"] = threading.Event()
        hold = eng.submit("locked", {"id": "hold", "gate": "hold", "resource_lock": "solver:aedt"}, timeout_s=5)
        self.wait_until(lambda: ("start", "hold") in timeline, message="hold job started")
        femm = eng.submit("locked", {"id": "femm", "resource_lock": ["solver:femm"]}, timeout_s=5)
        plain = eng.submit("locked", {"id": "plain"}, timeout_s=5)
        self.assertEqual(eng.wait(femm["id"], timeout=5)["status"], "SUCCEEDED")
        self.assertEqual(eng.wait(plain["id"], timeout=5)["status"], "SUCCEEDED")
        self.assertNotIn(("end", "hold"), timeline)

        waiting = eng.submit("locked", {"id": "waiting", "resource_lock": "solver:aedt"}, timeout_s=5)
        self.wait_until(
            lambda: eng.get_job(waiting["id"])["waiting_for"] == ["solver:aedt"], message="waiting_for set"
        )
        self.assertEqual(eng.get_job(waiting["id"])["status"], "PENDING")
        time.sleep(0.15)
        self.assertNotIn(("start", "waiting"), timeline)
        self.assertEqual(eng.get_job(waiting["id"])["status"], "PENDING")
        gates["hold"].set()
        self.assertEqual(eng.wait(hold["id"], timeout=5)["status"], "SUCCEEDED")
        dw = eng.wait(waiting["id"], timeout=5)
        self.assertEqual(dw["status"], "SUCCEEDED")
        self.assertEqual(dw["waiting_for"], [])
        self.assertLess(timeline.index(("end", "hold")), timeline.index(("start", "waiting")))

        # The lock is released in finally even when the handler raises.
        def fail_locked(job, ctx):
            raise RuntimeError("handler failed while holding lock")

        eng.register_handler("fail_locked", fail_locked)
        jf = eng.submit("fail_locked", {"resource_lock": "solver:aedt"}, timeout_s=5)
        self.assertEqual(eng.wait(jf["id"], timeout=5)["status"], "FAILED")
        after = eng.submit("locked", {"id": "after_fail", "resource_lock": "solver:aedt"}, timeout_s=5)
        self.assertEqual(eng.wait(after["id"], timeout=5)["status"], "SUCCEEDED")

    def test_manual_lock_cross_thread_cross_engine_cross_process(self):
        eng = self.engine(max_workers=2)
        name = "solver:manual"
        self.assertTrue(eng.acquire_lock(name, timeout=0))
        self.assertFalse(eng.acquire_lock(name, timeout=0))  # non-reentrant

        result = {}

        def try_acquire(timeout):
            result["ok"] = eng.acquire_lock(name, timeout=timeout)

        t0 = time.monotonic()
        th = threading.Thread(target=try_acquire, args=(0.12,))
        th.start()
        th.join(2)
        waited = time.monotonic() - t0
        self.assertFalse(result["ok"])
        self.assertGreaterEqual(waited, 0.09)

        other_engine = self.engine()
        self.assertFalse(other_engine.acquire_lock(name, timeout=0))
        waiter = {}
        th2 = threading.Thread(target=lambda: waiter.setdefault("ok", other_engine.acquire_lock(name, timeout=3.0)))
        th2.start()
        time.sleep(0.1)
        self.assertTrue(eng.release_lock(name))
        th2.join(3)
        self.assertTrue(waiter.get("ok"))
        self.assertFalse(eng.acquire_lock(name, timeout=0))
        self.assertTrue(other_engine.release_lock(name))
        self.assertFalse(other_engine.release_lock(name))

        # A job declaring the same lock waits for the manual holder and then runs.
        eng.register_handler("quick", lambda job, ctx: {"ok": True})
        self.assertTrue(eng.acquire_lock(name, timeout=0))
        j = eng.submit("quick", {"resource_lock": name, "n": 1}, timeout_s=5)
        self.wait_until(lambda: eng.get_job(j["id"])["waiting_for"] == [name], message="job waits for manual lock")
        time.sleep(0.1)
        self.assertEqual(eng.get_job(j["id"])["status"], "PENDING")
        self.assertEqual(eng.get_job(j["id"])["attempts"], 0)
        self.assertTrue(eng.release_lock(name))
        self.assertEqual(eng.wait(j["id"], timeout=5)["status"], "SUCCEEDED")

        # Cross-process probe: a separate Python process cannot acquire the held lock.
        probe = (
            "import json, sys\n"
            "sys.path.insert(0, sys.argv[2])\n"
            "from planarmag.studio.tasks import TaskEngine\n"
            "eng = TaskEngine(sys.argv[1])\n"
            "got = eng.acquire_lock(sys.argv[3], timeout=0)\n"
            "if got:\n"
            "    eng.release_lock(sys.argv[3])\n"
            "eng.shutdown(wait=True)\n"
            "print(json.dumps({'acquired': got}))\n"
        )

        def run_probe() -> bool:
            proc = subprocess.run(
                [sys.executable, "-B", "-c", probe, str(self.ws), SRC, name],
                capture_output=True, text=True, timeout=30, env=ENV,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout.strip().splitlines()[-1])["acquired"]

        self.assertTrue(eng.acquire_lock(name, timeout=0))
        self.assertFalse(run_probe())
        self.assertTrue(eng.release_lock(name))
        self.assertTrue(run_probe())
        self.assertFalse(eng.release_lock(name))


class ResourceCheckTests(StudioTaskTestCase):
    def test_resource_check_blocks_without_running_handler_then_recovers(self):
        state = {"ok": False, "free_gib": 1.25, "checks": 0}

        def check():
            state["checks"] += 1
            if state["ok"]:
                return {"ok": True, "free_gib": 7.5}
            return {"ok": False, "free_gib": state["free_gib"], "reasons": ["free memory 1.25 GiB < 4.0 GiB"]}

        calls = {"n": 0}

        def work(job, ctx):
            calls["n"] += 1
            return {"ran": True}

        eng = self.engine(resource_check=check, max_workers=2)
        eng.register_handler("work", work)
        j = eng.submit("work", {"a": 1}, timeout_s=5)
        self.wait_until(lambda: eng.get_job(j["id"])["status"] == "BLOCKED", message="resource BLOCKED")
        st = eng.get_job(j["id"])
        self.assertEqual(st["blocked_kind"], "resource")
        self.assertIn("free memory 1.25 GiB", st["blocked_reason"])
        self.assertEqual(st["resource_status"]["ok"], False)
        self.assertEqual(st["resource_status"]["free_gib"], 1.25)
        self.assertEqual(st["attempts"], 0)
        self.assertEqual(st["receipts"], [])
        self.assertEqual(calls["n"], 0)
        self.assertTrue(any("BLOCKED by resource_check" in l["message"] for l in eng.get_logs(j["id"])))
        checks_before = state["checks"]
        time.sleep(0.15)
        self.assertEqual(calls["n"], 0)
        self.assertEqual(eng.get_job(j["id"])["status"], "BLOCKED")
        self.assertGreater(state["checks"], checks_before)

        # Explicit resume while still failing re-queues then blocks again, handler never runs.
        r = eng.resume(j["id"])
        self.assertIn(r["status"], ("PENDING", "BLOCKED"))
        self.wait_until(
            lambda: eng.get_job(j["id"])["status"] == "BLOCKED"
            and eng.get_job(j["id"])["blocked_kind"] == "resource",
            message="re-blocked after resume",
        )
        self.assertEqual(calls["n"], 0)
        self.assertEqual(eng.get_job(j["id"])["attempts"], 0)

        # Resource becomes available: scheduler re-queues automatically and runs handler once.
        state["ok"] = True
        done = eng.wait(j["id"], timeout=5)
        self.assertEqual(done["status"], "SUCCEEDED")
        self.assertEqual(done["result"], {"ran": True})
        self.assertEqual(calls["n"], 1)
        self.assertEqual(done["attempts"], 1)
        self.assertEqual(len(done["receipts"]), 1)
        self.assertIsNone(done["blocked_kind"])
        self.assertIsNone(done["blocked_reason"])
        logs = [l["message"] for l in eng.get_logs(j["id"])]
        self.assertTrue(any("resource_check passed" in m for m in logs))

        # 1-argument callback receives the job dict; callback exception -> BLOCKED.
        seen = []

        def check_job(job):
            seen.append(job["kind"])
            if job["kind"] == "badcheck":
                raise RuntimeError("probe crashed")
            return {"ok": True, "free_gib": 8.0}

        bad_calls = {"n": 0}

        def never(job, ctx):
            bad_calls["n"] += 1
            return {"never": True}

        eng2 = self.engine(ws=self.tmp / "ws_rc2", resource_check=check_job, max_workers=2)
        eng2.register_handler("ok", lambda job, ctx: {"fine": True})
        eng2.register_handler("badcheck", never)
        ok_job = eng2.wait(eng2.submit("ok", {"a": 1})["id"], timeout=5)
        self.assertEqual(ok_job["status"], "SUCCEEDED")
        self.assertIn("ok", seen)
        bad = eng2.submit("badcheck", {"a": 1}, timeout_s=5)
        self.wait_until(lambda: eng2.get_job(bad["id"])["status"] == "BLOCKED", message="callback exception BLOCKED")
        bj = eng2.get_job(bad["id"])
        self.assertEqual(bj["blocked_kind"], "resource")
        self.assertIn("resource_check", bj["blocked_reason"])
        self.assertIn("probe crashed", bj["blocked_reason"])
        self.assertEqual(bj["attempts"], 0)
        self.assertEqual(bj["receipts"], [])
        self.assertEqual(bad_calls["n"], 0)
        self.assertIn("badcheck", seen)


class PersistenceAndRestartTests(StudioTaskTestCase):
    def test_restart_recovery_after_process_kill(self):
        child_script = self.tmp / "child_engine.py"
        info_path = self.tmp / "child_info.json"
        stdout_path = self.tmp / "child.out"
        stderr_path = self.tmp / "child.err"
        child_script.write_text(CHILD_SCRIPT, encoding="utf-8")
        with open(stdout_path, "w", encoding="utf-8") as out_f, open(stderr_path, "w", encoding="utf-8") as err_f:
            proc = subprocess.Popen(
                [sys.executable, "-B", str(child_script), str(self.ws), str(info_path), SRC],
                stdout=out_f, stderr=err_f, env=ENV,
            )
        try:
            deadline = time.monotonic() + 15
            info = None
            while time.monotonic() < deadline:
                if info_path.is_file():
                    try:
                        info = json.loads(info_path.read_text(encoding="utf-8"))
                        break
                    except ValueError:
                        pass
                if proc.poll() is not None:
                    break
                time.sleep(0.02)
            if info is None:
                err = stderr_path.read_text(encoding="utf-8", errors="replace") if stderr_path.exists() else ""
                self.fail(f"child engine did not reach ready state (rc={proc.poll()}): {err[-1500:]}")
            # Inspect state before the kill with a probe engine (not started -> no recovery).
            probe = self.engine()
            ja = probe.get_job(info["a"])
            jb = probe.get_job(info["b"])
            jc = probe.get_job(info["c"])
            self.assertEqual(ja["status"], "RUNNING")
            self.assertEqual(jb["status"], "PAUSED")
            self.assertEqual(jc["status"], "PENDING")
            self.assertEqual(ja["runner_pid"], info["child_pid"])
            self.assertEqual(jb["checkpoint"], {"phase": "paused", "value": 7})
            probe.shutdown(wait=True)
            proc.kill()
            proc.wait(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)

        # Restart: new engine recovers RUNNING, keeps PAUSED, runs PENDING.
        eng = self.engine(max_workers=2)
        seen = {"long": 0, "pausable": 0}

        def long2(job, ctx):
            seen["long"] += 1
            return {"resumed_long": True, "saw_checkpoint": job.get("checkpoint")}

        def pausable2(job, ctx):
            seen["pausable"] += 1
            return {
                "from_job": job.get("checkpoint"),
                "from_ctx": ctx.get_checkpoint(),
                "workdir": ctx.workdir.is_dir(),
            }

        def quick2(job, ctx):
            return {"tag": job["params"]["tag"]}

        eng.register_handler("long", long2)
        eng.register_handler("pausable", pausable2)
        eng.register_handler("quick", quick2)
        eng.start()
        a, b, c = info["a"], info["b"], info["c"]

        # a: RUNNING before kill -> BLOCKED/interrupted (resumable, attempt refunded).
        ra = eng.get_job(a)
        self.assertEqual(ra["status"], "BLOCKED")
        self.assertEqual(ra["blocked_kind"], "interrupted")
        self.assertTrue(ra["interrupted"])
        self.assertEqual(ra["attempts"], 0)
        self.assertIn("interrupted", ra["blocked_reason"].lower())
        self.assertIn("killed", ra["error"].lower())
        self.assertEqual(ra["diagnosis"]["code"], "killed")
        self.assertEqual([r["status"] for r in ra["receipts"]], ["INTERRUPTED"])
        self.assertIsNone(ra["result"])

        # b: PAUSED before kill -> stays PAUSED, checkpoint kept, never auto-runs.
        rb = eng.get_job(b)
        self.assertEqual(rb["status"], "PAUSED")
        self.assertEqual(rb["checkpoint"], {"phase": "paused", "value": 7})
        self.assertEqual(rb["attempts"], 0)
        self.assertEqual([r["status"] for r in rb["receipts"]], ["PAUSED"])

        # c: PENDING before kill -> runs and succeeds after restart.
        dc = eng.wait(c, timeout=5)
        self.assertEqual(dc["status"], "SUCCEEDED")
        self.assertEqual(dc["result"], {"tag": "after-restart"})
        self.assertEqual(dc["attempts"], 1)
        self.assertEqual(seen["pausable"], 0)
        self.assertEqual(eng.get_job(b)["status"], "PAUSED")

        # resume(b): re-queued, handler reads persisted checkpoint and runs in the same workdir.
        res_b = eng.resume(b)
        self.assertEqual(res_b["status"], "PENDING")
        self.assertFalse(res_b["held"])
        self.assertEqual(res_b["checkpoint"], {"phase": "paused", "value": 7})
        db = eng.wait(b, timeout=5)
        self.assertEqual(db["status"], "SUCCEEDED")
        self.assertEqual(db["result"], {
            "from_job": {"phase": "paused", "value": 7},
            "from_ctx": {"phase": "paused", "value": 7},
            "workdir": True,
        })
        self.assertEqual(db["attempts"], 1)
        self.assertEqual(db["round"], 1)
        self.assertEqual([r["status"] for r in db["receipts"]], ["PAUSED", "SUCCEEDED"])
        self.assertEqual(seen["pausable"], 1)

        # resume(a): interrupted job re-queued and succeeds; history preserved.
        res_a = eng.resume(a)
        self.assertEqual(res_a["status"], "PENDING")
        self.assertFalse(res_a["interrupted"])
        self.assertIsNone(res_a["blocked_kind"])
        self.assertIsNone(res_a["error"])
        self.assertIsNone(res_a["diagnosis"])
        da = eng.wait(a, timeout=5)
        self.assertEqual(da["status"], "SUCCEEDED")
        self.assertEqual(da["result"], {"resumed_long": True, "saw_checkpoint": None})
        self.assertEqual(da["attempts"], 1)
        self.assertEqual(da["round"], 1)
        self.assertEqual([r["status"] for r in da["receipts"]], ["INTERRUPTED", "SUCCEEDED"])
        self.assertEqual(seen["long"], 1)
        msgs = [l["message"].lower() for l in eng.get_logs(a)]
        self.assertTrue(any("interrupted" in m for m in msgs))

    def test_logs_cursor_pagination_and_persistence(self):
        eng = self.engine()

        def chatty(job, ctx):
            for i in range(7):
                ctx.log("INFO", f"step {i}")
            ctx.log("WARNING", "done chatty")
            return {"steps": 7}

        eng.register_handler("chatty", chatty)
        j = eng.submit("chatty", {"n": 1})
        done = eng.wait(j["id"], timeout=5)
        self.assertEqual(done["status"], "SUCCEEDED")
        all_logs = eng.get_logs(j["id"], after=0)
        self.assertGreaterEqual(len(all_logs), 10)
        ids = [line["id"] for line in all_logs]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(len(ids), len(set(ids)))
        steps = [line["message"] for line in all_logs if line["message"].startswith("step ")]
        self.assertEqual(steps, [f"step {i}" for i in range(7)])

        page1 = eng.get_logs(j["id"], after=0, limit=3)
        cursor1 = page1[-1]["id"]
        page2 = eng.get_logs(j["id"], after=cursor1, limit=4)
        cursor2 = page2[-1]["id"]
        page3 = eng.get_logs(j["id"], after=cursor2, limit=100)
        self.assertEqual(len(page1), 3)
        self.assertEqual(len(page2), 4)
        self.assertEqual([line["id"] for line in page1 + page2 + page3], ids)
        self.assertTrue(all(line["id"] > cursor1 for line in page2))
        self.assertTrue(all(line["id"] > cursor2 for line in page3))
        self.assertEqual(eng.get_logs(j["id"], after=ids[-1]), [])
        self.assertEqual(eng.get_logs(j["id"], after=0, limit=0), [])
        page = eng.get_logs_page(j["id"], after=0, limit=5)
        self.assertEqual(page["next"], page["lines"][-1]["id"])
        empty = eng.get_logs_page(j["id"], after=ids[-1], limit=5)
        self.assertEqual(empty["lines"], [])
        self.assertEqual(empty["next"], ids[-1])

        # Logs from another job never leak into this job's page, and survive restart.
        def other_handler(job, ctx):
            ctx.log("INFO", "other job line")
            return {"o": 1}

        eng.register_handler("other", other_handler)
        other = eng.wait(eng.submit("other", {"o": 1})["id"], timeout=5)
        self.assertEqual(other["status"], "SUCCEEDED")
        self.assertTrue(all(line["job_id"] == j["id"] for line in eng.get_logs(j["id"], after=0)))
        self.assertTrue(any(line["message"] == "other job line" for line in eng.get_logs(other["id"], after=0)))
        self.assertFalse(any("other job line" in line["message"] for line in eng.get_logs(j["id"], after=0)))
        snapshot = eng.get_logs(j["id"], after=0)
        eng.shutdown(wait=True)
        probe = self.engine()
        self.assertEqual(probe.get_logs(j["id"], after=0), snapshot)
        self.assertEqual(probe.get_logs(j["id"], after=cursor1, limit=100), page2 + page3)


class WorkdirAndCliTests(StudioTaskTestCase):
    def test_workdir_isolation_and_cleanup_boundaries(self):
        eng = self.engine(max_workers=2)

        def writer(job, ctx):
            target = ctx.workdir / "out.txt"
            target.write_text(f"job={job['id']} n={job['params']['n']}", encoding="utf-8")
            ctx.checkpoint({"file": "out.txt"})
            return {"workdir": str(ctx.workdir), "file": str(target)}

        eng.register_handler("writer", writer)
        ja = eng.submit("writer", {"n": 1})
        da = eng.wait(ja["id"], timeout=5)
        jb = eng.submit("writer", {"n": 2})
        db = eng.wait(jb["id"], timeout=5)
        self.assertEqual(da["status"], "SUCCEEDED")
        self.assertEqual(db["status"], "SUCCEEDED")
        wd_a = Path(da["workdir"])
        wd_b = Path(db["workdir"])
        self.assertEqual(wd_a, (self.ws / "jobs" / ja["id"]).resolve())
        self.assertEqual(da["result"]["workdir"], str(wd_a))
        self.assertNotEqual(wd_a, wd_b)
        self.assertTrue((wd_a / "out.txt").is_file())
        self.assertTrue((wd_b / "out.txt").is_file())

        sentinel_root = self.ws / "sentinel_root.txt"
        sentinel_root.write_text("keep", encoding="utf-8")
        sentinel_outside = self.tmp / "outside_sentinel.txt"
        sentinel_outside.write_text("keep-outside", encoding="utf-8")

        self.assertTrue(eng.cleanup_workdir(ja["id"]))
        self.assertFalse(wd_a.exists())
        self.assertTrue(wd_b.is_dir())
        self.assertTrue((wd_b / "out.txt").is_file())
        self.assertTrue(sentinel_root.is_file())
        self.assertTrue(sentinel_outside.is_file())
        self.assertTrue((self.ws / "tasks.sqlite3").exists())
        self.assertEqual(eng.get_job(ja["id"])["status"], "SUCCEEDED")
        self.assertFalse(eng.cleanup_workdir(ja["id"]))
        self.assertFalse(eng.cleanup_workdir(jb["id"], keep=True))
        self.assertTrue(wd_b.is_dir())

        for bad in ("../outside_sentinel.txt", "..", ".", "a/b", "a\\b", "", "x" * 200):
            with self.assertRaises(ValueError):
                eng.cleanup_workdir(bad)
        with self.assertRaises(KeyError):
            eng.cleanup_workdir("0" * 32)
        self.assertTrue(sentinel_outside.is_file())
        self.assertTrue(sentinel_root.is_file())

        # Held PENDING job with no workdir yet -> False; RUNNING job is refused.
        held = eng.submit("writer", {"n": 3}, auto_start=False)
        self.assertFalse(eng.cleanup_workdir(held["id"]))
        self.assertEqual(eng.get_job(held["id"])["status"], "PENDING")
        eng.cancel(held["id"])

        gate = threading.Event()
        started = threading.Event()

        def gated(job, ctx):
            (ctx.workdir / "running.txt").write_text("x", encoding="utf-8")
            started.set()
            gate.wait(5)
            return {"ok": True}

        eng.register_handler("gated", gated)
        jg = eng.submit("gated", {"g": 1})
        self.assertTrue(started.wait(5))
        with self.assertRaises(RuntimeError):
            eng.cleanup_workdir(jg["id"])
        gate.set()
        self.assertEqual(eng.wait(jg["id"], timeout=5)["status"], "SUCCEEDED")
        self.assertTrue(eng.cleanup_workdir(jg["id"]))
        self.assertFalse((self.ws / "jobs" / jg["id"]).exists())
        self.assertTrue(sentinel_outside.is_file())

    def test_cli_list_show_control_and_module_entrypoint(self):
        eng = self.engine()

        def cli_fail(job, ctx):
            ctx.log("WARNING", "cli handler about to fail")
            raise ConnectionError("connection refused by RPC port 1080")

        eng.register_handler("cli_fail", cli_fail)
        eng.register_handler("cli_ok", lambda job, ctx: {"ok": True, "n": job["params"]["n"]})
        jf = eng.wait(eng.submit("cli_fail", {"a": 1})["id"], timeout=5)
        self.assertEqual(jf["status"], "FAILED")
        held = eng.submit("cli_ok", {"n": 2}, auto_start=False)
        self.assertTrue(held["held"])
        eng.shutdown(wait=True)

        def cli(*argv):
            out = StringIO()
            with redirect_stdout(out):
                rc = tasks.main(["--workspace", str(self.ws), *argv])
            return rc, out.getvalue()

        rc, text = cli("list", "--limit", "10")
        self.assertEqual(rc, 0)
        listed = json.loads(text)
        self.assertEqual({j["id"] for j in listed}, {jf["id"], held["id"]})
        self.assertTrue(all("receipts" not in j for j in listed))

        rc, text = cli("show", jf["id"], "--logs", "5")
        self.assertEqual(rc, 0)
        shown = json.loads(text)
        self.assertEqual(shown["job"]["id"], jf["id"])
        self.assertEqual(shown["job"]["diagnosis"]["code"], "connection")
        self.assertTrue(any("cli handler about to fail" in l["message"] for l in shown["logs"]))
        self.assertTrue(any(r["status"] == "FAILED" for r in shown["job"]["receipts"]))

        rc, text = cli("logs", jf["id"], "--after", "0", "--limit", "2")
        self.assertEqual(rc, 0)
        page = json.loads(text)
        self.assertEqual(len(page["lines"]), 2)
        self.assertEqual(page["next"], page["lines"][-1]["id"])

        rc, text = cli("pause", held["id"])
        self.assertEqual(json.loads(text)["status"], "PAUSED")
        rc, text = cli("resume", held["id"])
        resumed = json.loads(text)
        self.assertEqual(resumed["status"], "PENDING")
        self.assertFalse(resumed["held"])
        rc, text = cli("retry", jf["id"])
        retried = json.loads(text)
        self.assertEqual(retried["status"], "PENDING")
        self.assertEqual(retried["round"], 2)

        # CLI commands never start workers: both jobs stay PENDING in the DB.
        probe = self.engine()
        self.assertEqual(probe.get_job(held["id"])["status"], "PENDING")
        self.assertEqual(probe.get_job(jf["id"])["status"], "PENDING")

        err = StringIO()
        with redirect_stderr(err):
            rc = tasks.main(["--workspace", str(self.ws), "show", "missing"])
        self.assertEqual(rc, 1)
        self.assertIn("unknown job id", err.getvalue())

        proc = subprocess.run(
            [sys.executable, "-B", "-m", "planarmag.studio.tasks", "--workspace", str(self.ws), "list", "--limit", "5"],
            capture_output=True, text=True, timeout=30, env=ENV,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual({j["id"] for j in json.loads(proc.stdout)}, {jf["id"], held["id"]})

        # A new engine with registered handlers picks up the PENDING retried/held jobs.
        eng2 = self.engine()
        eng2.register_handler("cli_fail", lambda job, ctx: {"recovered": True})
        eng2.register_handler("cli_ok", lambda job, ctx: {"ok": True, "n": job["params"]["n"]})
        eng2.start()
        d1 = eng2.wait(jf["id"], timeout=5)
        d2 = eng2.wait(held["id"], timeout=5)
        self.assertEqual(d1["status"], "SUCCEEDED")
        self.assertEqual(d1["result"], {"recovered": True})
        self.assertEqual([r["status"] for r in d1["receipts"]], ["FAILED", "SUCCEEDED"])
        self.assertEqual(d2["status"], "SUCCEEDED")
        self.assertEqual(d2["result"], {"ok": True, "n": 2})


if __name__ == "__main__":
    unittest.main(verbosity=2)
