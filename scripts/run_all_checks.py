#!/usr/bin/env python
"""Run the complete V0.1 verification sequence and capture evidence."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts"


def run(label: str, cmd: list[str], *, capture_to: Path | None = None) -> int:
    print(f"\n===== {label} =====")
    print("$", " ".join(cmd))
    t0 = time.time()
    if capture_to is not None:
        capture_to.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
        capture_to.write_text(r.stdout + ("\n--- STDERR ---\n" + r.stderr if r.stderr.strip() else ""), encoding="utf-8")
        tail = "\n".join((r.stdout or "").strip().splitlines()[-12:])
        print(tail)
        if r.returncode != 0 and r.stderr.strip():
            print("STDERR:", r.stderr.strip()[-1200:])
        rc = r.returncode
    else:
        r = subprocess.run(cmd, cwd=str(ROOT))
        rc = r.returncode
    print(f"[{label}] rc={rc} elapsed={time.time()-t0:.1f}s")
    return rc


def main() -> int:
    py = sys.executable
    steps: list[tuple[str, list[str], Path | None]] = [
        ("BENCHMARK-001 L0", [py, "scripts/run_v01_benchmark.py"], None),
        ("literature learning", [py, "scripts/run_literature_learning.py"], None),
        ("capability checks", [py, "scripts/run_capability_checks.py"], None),
        ("simulation data factory + active learning (archive before rebuild)", [py, "scripts/run_simulation_factory.py", "--fresh", "--budget", "6"], None),
        ("N=20 nonuniform loss-budget assessment", [py, "scripts/assess_n20_loss_budget.py"], None),
        ("N=20 coupled-probe loss summary", [py, "scripts/assess_n20_coupled_loss.py"], None),
        ("export JSON schemas", [py, "scripts/export_schemas.py"], None),
        ("unittest suite", [py, "-m", "unittest", "discover", "-s", "tests", "-v"], ART / "test_log.txt"),
        ("build dynamic report/validation/manifest", [py, "scripts/build_report.py"], None),
        ("independent read-only delivery audit", [py, "scripts/audit_delivery.py"], None),
        ("offline CI subset (GitHub Actions equivalent)", [py, "scripts/run_ci_checks.py"], None),
    ]
    results = []
    for label, cmd, cap in steps:
        rc = run(label, cmd, capture_to=cap)
        results.append((label, rc))
        if rc != 0:
            print(f"STOP: step failed: {label}")
            break
    print("\n===== SUMMARY =====")
    all_ok = all(rc == 0 for _, rc in results) and len(results) == len(steps)
    for label, rc in results:
        print(f"{'PASS' if rc == 0 else 'FAIL'}  {label}")
    print("ALL_OK" if all_ok else "NOT_ALL_OK")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
