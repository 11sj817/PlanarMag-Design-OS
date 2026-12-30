"""Command-line interface for PM-DOS V0.1."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from planarmag import __version__


def _cmd_info(_args: argparse.Namespace) -> int:
    from planarmag.core.models import CORE_PROTOCOL_OBJECTS

    print(json.dumps({"name": "PlanarMag Design OS (PM-DOS)", "version": __version__, "protocol_objects": [c.__name__ for c in CORE_PROTOCOL_OBJECTS]}, ensure_ascii=False, indent=2))
    return 0


def _cmd_via_point(args: argparse.Namespace) -> int:
    from planarmag.analytical.conductor import via_point

    p = via_point(args.diameter_mm * 1e-3, args.plating_um * 1e-6, args.length_mm * 1e-3, args.current_a, args.loss_budget_w)
    print(json.dumps(p.as_dict(), ensure_ascii=False, indent=2))
    return 0


def _cmd_via_inverse(args: argparse.Namespace) -> int:
    from planarmag.analytical.conductor import required_via_diameter, required_foil_width

    d = required_via_diameter(args.current_a, args.n_vias, args.plating_um * 1e-6, args.length_mm * 1e-3, args.loss_budget_w)
    out = {"required_finished_diameter_mm": d * 1e3}
    if args.j_limit_a_per_mm2 and args.foil_thickness_um:
        out["required_foil_width_mm"] = required_foil_width(args.current_a, args.foil_thickness_um * 1e-6, args.j_limit_a_per_mm2 * 1e6) * 1e3
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _cmd_benchmark(args: argparse.Namespace) -> int:
    from planarmag.reporting.benchmark import run_benchmark_001

    root = Path(args.root).resolve()
    s = run_benchmark_001(root)
    print(json.dumps({"all_reference_pass": s["checks"]["all_reference_pass"], "reference": {k: s["reference"][k] for k in ("barrel_area_mm2", "single_via_resistance_mohm", "min_vias_loss", "required_diameter_for_n20_mm")}, "optimization": {k: s["optimization"][k] for k in ("candidate_count", "feasible_count", "pareto_front_count", "recommended_candidate_id")}}, ensure_ascii=False, indent=2))
    return 0 if s["checks"]["all_reference_pass"] else 1


def _parse_filter(text: str) -> tuple[str, object]:
    key, sep, val = text.partition("=")
    if not sep:
        raise argparse.ArgumentTypeError("filter must be key=value or key=min:max")
    if ":" in val:
        lo, hi = val.split(":", 1)
        return key, [float(lo) if lo else None, float(hi) if hi else None]
    try:
        return key, float(val)
    except ValueError:
        return key, val


def _cmd_db_search(args: argparse.Namespace) -> int:
    from planarmag.experiments.store import SimulationStore

    store = SimulationStore(args.db)
    params = dict(_parse_filter(x) for x in (args.param or []))
    features = dict(_parse_filter(x) for x in (args.feature or []))
    rows = store.search_samples(target_name=args.target, tier=args.tier, solver=args.solver, project_id=args.project, param_filters=params, feature_filters=features, limit=args.limit)
    out = [
        {
            "sample_id": r["sample_id"],
            "run_id": r["run_id"],
            "tier": r["tier"],
            "solver": r["solver"],
            "target_name": r["target_name"],
            "target_value": r["target_value"],
            "split": r["split"],
            "group_id": r["group_id"],
            "params": r["params"],
        }
        for r in rows
    ]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _cmd_models(args: argparse.Namespace) -> int:
    from planarmag.experiments.store import SimulationStore

    store = SimulationStore(args.db)
    print(json.dumps(store.list_models(model_id=args.model_id), ensure_ascii=False, indent=2, default=str))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="planarmag", description="PlanarMag Design OS (PM-DOS) CLI")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    from planarmag.experiments.campaign import add_options

    add_options(sub.add_parser("experiment", help="run or replay a traceable PM-DOS experiment"))
    s = sub.add_parser("info", help="show version and protocol object list")
    s.set_defaults(func=_cmd_info)

    s = sub.add_parser("via-point", help="deterministic L0 via barrel point calculation (SI input units via CLI units)")
    s.add_argument("--diameter-mm", type=float, required=True)
    s.add_argument("--plating-um", type=float, required=True)
    s.add_argument("--length-mm", type=float, default=1.6)
    s.add_argument("--current-a", type=float, default=66.64)
    s.add_argument("--loss-budget-w", type=float, default=0.25)
    s.set_defaults(func=_cmd_via_point)

    s = sub.add_parser("via-inverse", help="invert barrel loss budget for required finished diameter (and optional foil width)")
    s.add_argument("--current-a", type=float, default=66.64)
    s.add_argument("--n-vias", type=int, default=20)
    s.add_argument("--plating-um", type=float, default=25)
    s.add_argument("--length-mm", type=float, default=1.6)
    s.add_argument("--loss-budget-w", type=float, default=0.25)
    s.add_argument("--j-limit-a-per-mm2", type=float, default=None)
    s.add_argument("--foil-thickness-um", type=float, default=None)
    s.set_defaults(func=_cmd_via_inverse)

    s = sub.add_parser("benchmark", help="run BENCHMARK-001 L0 calculations, geometry, plots and L0 Pareto screening")
    s.add_argument("--root", default=".")
    s.set_defaults(func=_cmd_benchmark)

    s = sub.add_parser("db-search", help="search structured simulation samples")
    s.add_argument("--db", default="databases/simulation_factory.sqlite")
    s.add_argument("--target", default=None)
    s.add_argument("--tier", default=None)
    s.add_argument("--solver", default=None)
    s.add_argument("--project", default=None)
    s.add_argument("--param", action="append", help="key=value or key=min:max")
    s.add_argument("--feature", action="append", help="key=value or key=min:max")
    s.add_argument("--limit", type=int, default=200)
    s.set_defaults(func=_cmd_db_search)

    s = sub.add_parser("models", help="list model versions and statuses")
    s.add_argument("--db", default="databases/simulation_factory.sqlite")
    s.add_argument("--model-id", default=None)
    s.set_defaults(func=_cmd_models)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
