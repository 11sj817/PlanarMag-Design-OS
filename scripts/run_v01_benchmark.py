#!/usr/bin/env python
"""Run BENCHMARK-001 L0 benchmark (deterministic; regenerates its own artifacts)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.reporting.benchmark import run_benchmark_001


def main() -> int:
    s = run_benchmark_001(ROOT)
    print(json.dumps({"all_reference_pass": s["checks"]["all_reference_pass"], "reference": {k: s["reference"][k] for k in ("barrel_area_mm2", "single_via_resistance_mohm", "min_vias_loss", "required_diameter_for_n20_mm")}, "optimization": {k: s["optimization"][k] for k in ("candidate_count", "feasible_count", "pareto_front_count", "recommended_candidate_id")}}, ensure_ascii=False, indent=2))
    return 0 if s["checks"]["all_reference_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
