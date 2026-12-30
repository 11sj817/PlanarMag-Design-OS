"""Run each V1 Studio test module in an isolated subprocess and write a compact record."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pattern", default="test_studio_*.py")
    parser.add_argument("--out", default=str(ROOT / "artifacts" / "v1_studio" / "validation" / "studio_tests.json"))
    parser.add_argument("--timeout", type=float, default=420.0)
    args = parser.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    logs = out.parent / "studio_test_logs"
    logs.mkdir(parents=True, exist_ok=True)
    modules = sorted((ROOT / "tests").glob(args.pattern))
    results = []
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    t0 = time.time()
    for path in modules:
        stem = path.stem
        module = f"tests.{stem}"
        start = time.time()
        try:
            proc = subprocess.run([sys.executable, "-B", "-m", "unittest", module, "-v"], cwd=str(ROOT), env=env,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=args.timeout)
            rc = proc.returncode
            text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        except subprocess.TimeoutExpired as exc:
            rc = 124
            text = f"TIMEOUT after {args.timeout}s\n{exc.stdout or ''}\n{exc.stderr or ''}"
        elapsed = round(time.time() - start, 3)
        (logs / f"{stem}.log").write_text(text, encoding="utf-8")
        m = re.search(r"Ran (\d+) tests?", text)
        count = int(m.group(1)) if m else 0
        ok = rc == 0 and bool(re.search(r"(?m)^OK(?:\s|$)", text))
        results.append({"module": module, "tests": count, "returncode": rc, "ok": ok, "elapsed_s": elapsed})
        print(("PASS " if ok else "FAIL ") + f"{module} tests={count} rc={rc} elapsed={elapsed}s", flush=True)
    total = sum(r["tests"] for r in results)
    passed = sum(1 for r in results if r["ok"])
    summary = {"generated_utc": datetime.now(timezone.utc).isoformat(), "hardware": "NOT_RELEASED",
               "pattern": args.pattern, "modules_discovered": len(modules), "modules_passed": passed,
               "total_tests": total, "elapsed_s": round(time.time() - t0, 2),
               "status": "VERIFIED_OFFLINE" if passed == len(modules) and len(modules) > 0 else "FAILED",
               "modules": results}
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SUMMARY modules={passed}/{len(modules)} tests={total} status={summary['status']} elapsed={summary['elapsed_s']}s")
    return 0 if summary["status"] == "VERIFIED_OFFLINE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
