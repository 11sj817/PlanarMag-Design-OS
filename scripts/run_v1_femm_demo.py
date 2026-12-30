"""Parent-only V1 demo: run one real FEMM 2-D DC current-flow case (opt-in live).

Usage:
    python scripts/run_v1_femm_demo.py --allow-live
Without --allow-live it only prints a dry-run plan.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.studio import femm_runner  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default=str(ROOT / "projects" / "V1-STUDIO-DEMO" / "project.json"))
    parser.add_argument("--out", default=str(ROOT / "artifacts" / "v1_studio" / "femm_runs" / "v1_demo_dc"))
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--timeout", type=float, default=180.0)
    args = parser.parse_args()
    project = json.loads(Path(args.project).read_text(encoding="utf-8"))
    cases = femm_runner.list_femm_cases(project)
    target = next(c for c in cases if c.get("case_type") == "dc_current_flow")
    pre = femm_runner.preflight_femm(root=ROOT)
    print(json.dumps({"preflight_status": pre.get("status"), "ok": pre.get("ok"), "live_ready": pre.get("live_ready")}, ensure_ascii=False))
    result = femm_runner.run_femm_case(target, out_dir=args.out, allow_live=bool(args.allow_live), timeout_s=args.timeout, root=ROOT)
    compact = {k: result.get(k) for k in ("run_id", "case_id", "case_type", "model_scope", "status", "executed", "solver_invoked", "frequency_hz", "metrics", "mesh", "checks", "blocked_reason", "errors", "raw_cleanup", "output_dir")}
    print(json.dumps(compact, ensure_ascii=False, indent=2))
    return 0 if result.get("status") in ("DRY_RUN", "VERIFIED_LIVE_DC", "VERIFIED_LIVE_AC", "SOLVED_UNVERIFIED") else 3


if __name__ == "__main__":
    raise SystemExit(main())
