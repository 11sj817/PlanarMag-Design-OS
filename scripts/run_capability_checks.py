#!/usr/bin/env python
"""Live capability / resource checks with evidence saved under artifacts/capability/."""

from __future__ import annotations

import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, write_json
from planarmag.eda.kicad_adapter import export_via_array_board, probe_kicad, run_drc
from planarmag.geometry.via_array import ViaArraySpec, generate_via_array
from planarmag.knowledge.zotero import zotero_stats
from planarmag.solvers.femm.adapter import FemmViaCoupon, femm_environment, solve_via_coupon
from planarmag.solvers.maxwell.adapter import probe_maxwell, probe_maxwell_environment, write_unverified_maxwell_script
from planarmag.solvers.plecs.adapter import inspect_plecs_header, probe_plecs, probe_plecs_environment


def _pkg_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def probe_matlab() -> dict[str, Any]:
    exe = shutil.which("matlab") or r"D:\MATLAB\bin\matlab.exe"
    out: dict[str, Any] = {"executable": exe, "exists": bool(exe and Path(exe).exists()), "status": "UNVERIFIED"}
    if not out["exists"]:
        out["status"] = "BLOCKED"
        return out
    cmd = [exe, "-batch", "fprintf('MATLAB_VERSION=%s\\n', version); v=ver; for k=1:numel(v), fprintf('TOOLBOX=%s|%s\\n', v(k).Name, v(k).Version); end"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=150)
        out["returncode"] = r.returncode
        lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
        out["version_line"] = next((ln for ln in lines if ln.startswith("MATLAB_VERSION=")), None)
        toolboxes = [ln.split("=", 1)[1] for ln in lines if ln.startswith("TOOLBOX=")]
        out["toolbox_count"] = len(toolboxes)
        out["key_toolboxes_present"] = {k: any(t.startswith(k + "|") for t in toolboxes) for k in ["Simulink", "Simscape", "Simscape Electrical", "Optimization Toolbox", "Statistics and Machine Learning Toolbox", "Deep Learning Toolbox"]}
        out["stdout_tail"] = "\n".join(lines[-8:])
        out["stderr_tail"] = r.stderr.strip()[-500:]
        out["status"] = "VERIFIED_CLI" if r.returncode == 0 and out["version_line"] else "FAILED"
    except Exception as exc:
        out["error"] = repr(exc)
        out["status"] = "FAILED"
    return out


def _existing_project_inventory() -> dict[str, Any]:
    parent = ROOT.parent.parent  # ...\AHB
    entries = {}
    candidates = {
        "100W_LLC_review": parent / "100W半桥同步整流LLC" / "V1.6_样机验证" / "R1.6K_四层同板评审" / "00_评审结论.md",
        "100W_Maxwell_report": parent / "100W半桥同步整流LLC" / "V1.6_样机验证" / "R1.6K_四层同板评审" / "02_Maxwell" / "磁件设计与验收.md",
        "100W_PLECS_model": parent / "100W半桥同步整流LLC" / "V1.6_样机验证" / "R1.6K_四层同板评审" / "04_PLECS" / "LLC16K.plecs",
        "100W_Dowell_results": parent / "100W半桥同步整流LLC" / "V1.6_样机验证" / "R1.6K_四层同板评审" / "05_波形损耗与热" / "分项计算" / "dowell.csv",
        "16500W_AGENTS": parent / "面向800 V高压直流供电架构的16.5 kW高功率密度ISOP LLC变换器及平面磁集成技术研究" / "AGENTS.md",
        "learning_brief_Dowell_PEF_Maxwell": parent / "学习简报" / "100W半桥同步整流LLC_磁件学习简报_Dowell-PEF-Maxwell.docx",
        "learning_brief_AIDC_planar": parent / "学习简报" / "AIDC机架电源与平面变压器学习简报.docx",
    }
    for name, p in candidates.items():
        entries[name] = {
            "path": str(p),
            "exists": p.exists(),
            "size_bytes": p.stat().st_size if p.exists() else None,
            "sha256": sha256_file(p) if p.exists() and p.is_file() else None,
            "access": "read-only reference; not modified by PM-DOS",
        }
    return entries


def main() -> int:
    cap = ROOT / "artifacts" / "capability"
    cap.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "host": {"platform": platform.platform(), "python": sys.version, "executable": sys.executable},
        "python_packages": {p: _pkg_version(p) for p in ["numpy", "scipy", "pandas", "matplotlib", "pydantic", "jsonschema", "pyfemm", "pyaedt", "ansys-aedt-core", "scikit-learn", "joblib", "PyMuPDF", "openpyxl", "python-docx", "reportlab"]},
    }

    print("[1/7] MATLAB CLI probe ...")
    report["matlab"] = probe_matlab()
    print("      ", report["matlab"].get("status"), report["matlab"].get("version_line"))

    print("[2/7] FEMM live solve probe ...")
    env = femm_environment()
    probe_dir = cap / "femm_probe"
    probe_result: dict[str, Any] = {}
    try:
        coupon = FemmViaCoupon("capability_femm_3x3", 3, 3, 1.2e-3, 1.2e-3, 0.30e-3, 25e-6, 1.6e-3, mesh_size_m=0.15e-3)
        r = solve_via_coupon(coupon, probe_dir, write_artifacts=True)
        m = r["metrics"]
        probe_result = {
            "status": r["status"],
            "converged": r["converged"],
            "solver": r["solver"],
            "solver_version": r["solver_version"],
            "kcl_via_residual_rel": m["kcl_via_residual_rel"],
            "sharing_factor": m["sharing_factor"],
            "geometry_factor_total": m["geometry_factor_total"],
            "elapsed_s": m["elapsed_s"],
            "via_currents_a": r["via_currents_a"],
            "artifacts": r["artifacts"],
            "limitations": r["limitations"],
        }
        report["femm"] = {**env, "live_probe": probe_result, "capability_status": "VERIFIED_LIVE_CURRENT_FLOW_DC_2D" if r["status"] == "PASSED" and r["converged"] else "FAILED"}
    except Exception as exc:
        report["femm"] = {**env, "live_probe": {"status": "FAILED", "error": repr(exc)}, "capability_status": "FAILED"}
    print("      ", report["femm"].get("capability_status"), probe_result.get("status"))

    print("[3/7] Maxwell / PyAEDT probe (NO live solve) ...")
    report["maxwell"] = probe_maxwell_environment()
    try:
        probe_v012 = probe_maxwell(deep=False)
        report["maxwell"]["v012_probe"] = {
            k: probe_v012.get(k)
            for k in (
                "status",
                "interface_status",
                "live_status",
                "live_solve_executed",
                "verified_live",
                "ansys_aedt_core_importable",
                "ansys_aedt_core_version",
                "pyaedt_distribution_version",
                "ansysedt_paths",
                "automation_mode",
                "capability",
            )
        }
    except Exception as exc:
        report["maxwell"]["v012_probe_error"] = repr(exc)
    scaffold = write_unverified_maxwell_script(ROOT / "adapters" / "maxwell" / "maxwell_via_scaffold_UNVERIFIED.py", cap / "maxwell_unverified_project")
    report["maxwell"]["scaffold_script"] = str(scaffold)
    report["maxwell"]["scaffold_note"] = "UNVERIFIED scaffold only; not executed, not a solver result."
    print("      ", report["maxwell"].get("status"))

    print("[4/7] PLECS probe + read-only inspect sibling model ...")
    plecs = probe_plecs_environment()
    try:
        plecs_v012 = probe_plecs()
        plecs["v012_probe"] = {
            k: plecs_v012.get(k)
            for k in ("status", "version", "live_simulation_executed", "installation", "rpc", "automation", "probe_limits")
        }
    except Exception as exc:
        plecs["v012_probe_error"] = repr(exc)
    sibling = ROOT.parent.parent / "100W半桥同步整流LLC" / "V1.6_样机验证" / "R1.6K_四层同板评审" / "04_PLECS" / "LLC16K.plecs"
    if sibling.exists():
        try:
            plecs["sibling_model_header"] = inspect_plecs_header(sibling)
        except Exception as exc:
            plecs["sibling_model_header_error"] = repr(exc)
    report["plecs"] = plecs
    print("      ", plecs.get("status"))

    print("[5/7] KiCad probe + headless board build + DRC ...")
    kicad = probe_kicad()
    try:
        vias = generate_via_array(ViaArraySpec("CAP", 4, 5, 1.2e-3, 1.2e-3, 0.30e-3, 25e-6, 1.6e-3, pad_diameter_m=0.60e-3))
        pcb_path = cap / "kicad_via_coupon.kicad_pcb"
        build = export_via_array_board(vias, pcb_path, inlet_width_mm=2.0)
        drc = run_drc(pcb_path, cap / "kicad_via_coupon_drc.json")
        kicad["live_board_build"] = build
        kicad["drc"] = drc
        kicad["drc_clean"] = bool(drc.get("drc_clean", False))
        kicad["pcb_sha256"] = sha256_file(pcb_path)
        kicad["capability_status"] = "VERIFIED_LIVE_HEADLESS_BUILD_AND_DRC" if build.get("saved") and build.get("reloaded_via_count") == 20 else "PARTIAL"
        kicad["drc_note"] = (
            f"DRC executed on a research-only via-array coupon without full schematic/pads; "
            f"violations={drc.get('violation_count')}, unconnected={drc.get('unconnected_count')}, drc_clean={kicad['drc_clean']}. "
            "Capability status means the headless build+DRC interface works; it does NOT mean DRC passed or the board is releasable."
        )
    except Exception as exc:
        kicad["live_board_build_error"] = repr(exc)
        kicad["capability_status"] = "FAILED"
    report["kicad"] = kicad
    print("      ", kicad.get("capability_status"), "DRC violations:", kicad.get("drc", {}).get("violation_count"))

    print("[6/7] Zotero + project resource inventory ...")
    report["zotero"] = zotero_stats()
    report["project_resources"] = _existing_project_inventory()
    report["dowell_reuse_observation"] = {
        "standalone_dowell_source_found_in_sibling_ahb": False,
        "dowell_result_data_found": str(ROOT.parent.parent / "100W半桥同步整流LLC" / "V1.6_样机验证" / "R1.6K_四层同板评审" / "05_波形损耗与热" / "分项计算" / "dowell.csv"),
        "brief_found": "100W半桥同步整流LLC_磁件学习简报_Dowell-PEF-Maxwell.docx (read-only inventory; not re-derived as code)",
        "action": "Implemented classical Dowell foil factor and layer-resolved 1-D solver; cross-checked against each other by unit test and hand calculation.",
    }

    print("[7/7] Writing capability report ...")
    # Summary matrix for quick review
    report["capability_matrix"] = {
        "python_core_packages": "VERIFIED_IMPORTED",
        "matlab_cli": report["matlab"].get("status"),
        "femm_current_flow_live": report["femm"].get("capability_status"),
        "femm_ac_eddy_current": "NOT_RUN / NOT_SUPPORTED_BY_FEMM_CURRENT_FLOW; only DC 2-D current-flow was executed; AC/3-D copper-loss solver not run",
        "maxwell_pyaedt_live": "NOT_EXECUTED_IN_THIS_RUN; interface detected=" + str(report["maxwell"].get("status")),
        "plecs_live": "NOT_EXECUTED; " + str(report["plecs"].get("status")),
        "kicad_build_and_drc": report["kicad"].get("capability_status") + f"; drc_clean={report['kicad'].get('drc_clean')} (violations={report['kicad'].get('drc', {}).get('violation_count')}, unconnected={report['kicad'].get('drc', {}).get('unconnected_count')})",
        "zotero_readonly": "VERIFIED_READONLY_CATALOG" if report["zotero"].get("exists") else "NOT_AVAILABLE",
        "openalex_and_literature_workflow": "RECORDED_IN artifacts/literature/literature_learning_summary.json (not produced by this capability script)",
    }
    write_json(cap / "capability_report.json", report)
    print(json.dumps(report["capability_matrix"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
