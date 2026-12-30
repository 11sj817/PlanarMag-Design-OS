"""Parent-only V1 demo: one bounded PLECS hot-start window (0.8-1.2 ms, 20+20 cycles).

Default is dry-run; --allow-live requires explicit parent authorization.
No registry/preferences changes; original model is never modified; a unique
renamed temporary copy is used and deleted afterwards.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.studio import plecs_cosim  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, help="fresh output directory (prefer temp root for live run)")
    parser.add_argument("--allow-live", action="store_true")
    args = parser.parse_args()
    pre = plecs_cosim.preflight_plecs(root=ROOT)
    print(json.dumps({"preflight_status": pre.get("status"), "ok": pre.get("ok"),
                      "diagnostics": pre if not pre.get("ok") else None}, ensure_ascii=False, default=str))
    if args.allow_live and not pre.get("ok"):
        return 2
    plan = plecs_cosim.plan_steady_window_run()
    print(json.dumps({"plan_status": plan.get("status"), "plan_hash": plan.get("plan_hash"), "window": plan.get("window")}, ensure_ascii=False))
    result = plecs_cosim.run_hot_start_window(plan, args.out, allow_live=bool(args.allow_live))
    keys = ("failure_code", "preflight", "cleanup", "status", "executed", "rpc_called", "live_simulation_executed", "plan_hash", "acceptance", "assessment", "out_dir", "error", "blocked_reason", "errors", "cleanup_manifest")
    compact = {k: result.get(k) for k in keys if k in result}
    print(json.dumps(compact, ensure_ascii=False, indent=2)[:12000])
    if str(result.get('status')).startswith('BLOCKED'):
        return 2
    if args.allow_live:
        accepted = (result.get('acceptance') or {}).get('status')
        if result.get('status') != 'WAVEFORM_RETURNED' or accepted != 'PASS_20PLUS20_HOT_START_NUMERICS_ONLY':
            return 3
    return 3 if str(result.get('status')).startswith('FAILED') else 0


if __name__ == "__main__":
    raise SystemExit(main())
