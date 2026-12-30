"""Consolidate V1 Studio validation evidence into a compact JSON record."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "artifacts" / "v1_studio"


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main() -> int:
    tests = read(BASE / "validation/studio_tests.json")
    ui = read(BASE / "logs/ui_parent_verify.json")
    qa = read(BASE / "validation/qa_pre_final.json")
    femm = read(BASE / "femm_runs/v1_demo_dc/result.json")
    plecs = read(BASE / "plecs_runs/v1_hot_20plus20/result.json")
    opt = read(BASE / "optimization/result.json")
    kicad_dir = BASE / "kicad/V1-STUDIO-DEMO-LLC-100W"
    kicad_results = sorted(kicad_dir.glob("*/result.json")) if kicad_dir.is_dir() else []
    kicad = read(kicad_results[0]) if kicad_results else {}
    dl_stats_path = BASE / "data_lab/stats.json"
    dl_stats = read(dl_stats_path) if dl_stats_path.is_file() else {}
    audit_json = BASE / "qa/final_independent_audit.json"
    audit_md = BASE / "qa/final_independent_audit.md"
    audit = read(audit_json) if audit_json.is_file() else {}
    report = BASE / "V1_RESEARCH_REPORT.md"
    ci_log_path = BASE / "logs/legacy_offline_ci_v1.log"
    ci_text = ci_log_path.read_text(encoding="utf-8", errors="replace") if ci_log_path.is_file() else ""
    m_ci = re.search(r"Modules passed: (\d+)/(\d+); tests executed: (\d+); total elapsed: ([0-9.]+)s", ci_text)
    legacy_ci = {"status": "CI_OFFLINE_OK" if "CI_OFFLINE_OK" in ci_text else ("FAILED" if ci_text else "NOT_RUN")}
    if m_ci:
        legacy_ci.update({"modules_passed": int(m_ci.group(1)), "modules_total": int(m_ci.group(2)),
                          "tests_executed": int(m_ci.group(3)), "elapsed_s": float(m_ci.group(4)),
                          "record": "logs/legacy_offline_ci_v1.log"})
    out = {
        "schema_version": "1.0",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "hardware": "NOT_RELEASED",
        "overall_status": "PARTIAL_V1_DEV_WORKBENCH_USABLE",
        "baseline": "main@7ae4939",
        "studio_version": "1.0.0.dev0",
        "tests": {"modules_passed": tests.get("modules_passed"), "modules_discovered": tests.get("modules_discovered"),
                  "total_tests": tests.get("total_tests"), "status": tests.get("status"), "elapsed_s": tests.get("elapsed_s"),
                  "record": "validation/studio_tests.json"},
        "legacy_project_offline_ci": legacy_ci,
        "ui": {"ok": ui.get("ok"), "nav_count": ui.get("checks", {}).get("nav_count"),
               "geometry_images": ui.get("checks", {}).get("geometry_images"),
               "console_errors": len(ui.get("console_errors", [])), "page_errors": len(ui.get("page_errors", [])),
               "record": "logs/ui_parent_verify.json", "screenshots": "ui_screenshots/"},
        "qa": {"status": qa.get("status"), "summary": qa.get("summary"), "record": "validation/qa_pre_final.json"},
        "new_real_runs_by_parent": [
            {"kind": "femm_2d_dc", "status": femm.get("status"), "executed": femm.get("executed"),
             "solver_invoked": femm.get("solver_invoked"), "mesh": femm.get("mesh"),
             "metrics": {k: (femm.get("metrics") or {}).get(k) for k in ("resistance_ohm", "loss_w", "p_sheet_w", "p_barrel_w", "sharing_factor", "via_current_max_over_mean", "via_current_min_over_mean")},
             "raw_cleanup": {"file_count": (femm.get("raw_cleanup") or {}).get("file_count"), "total_bytes": (femm.get("raw_cleanup") or {}).get("total_bytes"), "all_deleted": (femm.get("raw_cleanup") or {}).get("all_deleted")},
             "record": "femm_runs/v1_demo_dc/result.json"},
            {"kind": "plecs_hot_start_20plus20", "status": plecs.get("status"), "executed": plecs.get("executed"),
             "rpc_called": plecs.get("rpc_called"), "plan_hash": plecs.get("plan_hash"),
             "acceptance_status": (plecs.get("acceptance") or {}).get("status"),
             "acceptance_scope": (plecs.get("acceptance") or {}).get("scope"),
             "assessment": {k: (plecs.get("assessment") or {}).get(k) for k in ("status", "task_20plus20_status", "available_complete_cycles", "max_half_window_drift_pct", "frequency_hz", "power")},
             "record": "plecs_runs/v1_hot_20plus20/result.json", "cleanup": "plecs_runs/v1_hot_20plus20/raw_cleanup_manifest.json"},
        ],
        "kiCad": {"status": kicad.get("status"), "not_for_fabrication": kicad.get("not_for_fabrication"),
                  "drc_returncode": (kicad.get("drc") or {}).get("returncode"), "path": kicad.get("kicad_pcb"),
                  "limitations": kicad.get("limitations") or kicad.get("warnings")},
        "optimization": {"status": opt.get("status"), "pareto": len(opt.get("pareto") or []), "evaluations": opt.get("evaluations"),
                         "selected_id": (opt.get("selected") or {}).get("id"), "high_fidelity_review_required": opt.get("high_fidelity_review_required", True)},
        "data_lab": dl_stats,
        "independent_audit_t20": {
            "overall_verdict": audit.get("overall_verdict"),
            "check_counts": audit.get("check_counts"),
            "failed_checks": audit.get("failed_checks"),
            "unverified_checks": audit.get("unverified_checks"),
            "reaudit": audit.get("reaudit"),
            "json_sha256": sha(audit_json) if audit_json.is_file() else None,
            "md_sha256": sha(audit_md) if audit_md.is_file() else None,
            "record": "qa/final_independent_audit.md",
        },
        "deliverable_sha256": {
            "V1_RESEARCH_REPORT.md": {"bytes": report.stat().st_size, "sha256": sha(report)} if report.is_file() else None,
            "PROJECT_STATUS.md": {"bytes": (ROOT / "PROJECT_STATUS.md").stat().st_size, "sha256": sha(ROOT / "PROJECT_STATUS.md")} if (ROOT / "PROJECT_STATUS.md").is_file() else None,
            "qa/final_independent_audit.json": {"bytes": audit_json.stat().st_size, "sha256": sha(audit_json)} if audit_json.is_file() else None,
            "qa/final_independent_audit.md": {"bytes": audit_md.stat().st_size, "sha256": sha(audit_md)} if audit_md.is_file() else None,
        },
        "post_t20_reaudit_main_sync": {
            "note": "T20 re-audit (42 checks, 34 PASS/0 FAIL/8 UNVERIFIED, F1-F4 CLOSED) was performed on the fixes snapshot. Afterwards the main controller synchronized root docs, agent_sessions T20 label, final_validation and test records, and fixed tests/test_studio_service.py loopback mock boundary so legacy offline CI passes 97/97. Audit JSON artifact_hashes for those post-audit-updated files are therefore historical snapshot hashes; current final hashes are in deliverable_sha256 and tests/legacy CI records below.",
            "post_audit_updated_files": ["artifacts/v1_studio/final_validation.json", "artifacts/v1_studio/V1_RESEARCH_REPORT.md", "PROJECT_STATUS.md", "VALIDATION_MATRIX.md", "TASK_BOARD.md", "artifacts/v1_studio/agent_sessions.json", "artifacts/v1_studio/validation/studio_tests.json", "tests/test_studio_service.py", "scripts/build_v1_validation.py", "scripts/run_v1_studio_tests.py"]
        },
        "unverified_or_blocked": ["AC independent power closure", "Maxwell full 4/8/16-layer 3-D A-F live runs (preflight BLOCKED: memory<5GiB + external AEDT)",
                                  "PLECS cold start / full 0.475 s / thermal steady state", "thermal demo inputs missing (Rth)", "real L4 = 0",
                                  "6 kW 12.2 W/~18 W/layer currents not reproduced", "12 kW DB055/16.5 kW incomplete", "hardware NOT_RELEASED"],
    }
    target = BASE / "final_validation.json"
    target.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"wrote": str(target), "tests": out["tests"], "ui_ok": out["ui"]["ok"], "qa": out["qa"]["summary"]["by_status"],
                      "new_runs": [r["status"] for r in out["new_real_runs_by_parent"]], "pareto": out["optimization"]["pareto"],
                      "kicad_status": out["kiCad"]["status"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
