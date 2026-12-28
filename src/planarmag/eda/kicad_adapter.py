"""KiCad 10 automation adapter (pcbnew + kicad-cli) for research-only boards."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from planarmag.core.models import ViaSpec


def _candidate_kicad_dirs() -> list[Path]:
    return [Path(r"D:\kicad\KiCad\bin"), Path(r"C:\Program Files\KiCad\10.0\bin"), Path(r"C:\Program Files\KiCad\9.0\bin")]


def find_kicad_tools() -> dict[str, str | None]:
    cli = py = None
    for d in _candidate_kicad_dirs():
        c, p = d / "kicad-cli.exe", d / "python.exe"
        if c.exists():
            cli = str(c)
        if p.exists():
            py = str(p)
    return {"kicad_cli": cli, "kicad_python": py}


def probe_kicad() -> dict[str, Any]:
    tools = find_kicad_tools()
    out: dict[str, Any] = {"capability": "M11_EDA_KiCad", "tools": tools, "status": "UNVERIFIED"}
    if tools["kicad_cli"]:
        r = subprocess.run([tools["kicad_cli"], "version"], capture_output=True, text=True, timeout=30)
        out["kicad_cli_version_output"] = r.stdout.strip()
        out["kicad_cli_returncode"] = r.returncode
    if tools["kicad_python"]:
        code = "import pcbnew; print(pcbnew.Version())"
        r = subprocess.run([tools["kicad_python"], "-c", code], capture_output=True, text=True, timeout=60)
        out["pcbnew_import_returncode"] = r.returncode
        out["pcbnew_version_output"] = r.stdout.strip()
        out["pcbnew_import_error"] = r.stderr.strip()[-500:]
    out["pcbnew_headless_create_verify"] = (
        "see tests/test_kicad_integration.py and capability_report.json kicad.live_board_build" if out.get("pcbnew_import_returncode") == 0 else "unverified"
    )
    if out.get("kicad_cli_returncode") == 0 and out.get("pcbnew_import_returncode") == 0:
        out["status"] = "VERIFIED_INTERFACE"
        out["summary"] = "kicad-cli and bundled pcbnew Python are callable; research board generation is supported."
    elif out.get("kicad_cli_returncode") == 0 or out.get("pcbnew_import_returncode") == 0:
        out["status"] = "PARTIAL"
    return out


DEFAULT_RESEARCH_LABEL = "PM-DOS BENCHMARK-001\nRESEARCH COUPON\nNOT FOR FABRICATION"


def export_via_array_board(
    vias: list[ViaSpec],
    out_pcb: str | Path,
    *,
    label: str = DEFAULT_RESEARCH_LABEL,
    margin_mm: float = 1.2,
    inlet_width_mm: float | None = None,
) -> dict[str, Any]:
    """Create and reload a research-only KiCad board containing the via array.

    All vias share one net and are routed on both F.Cu (row chains) and B.Cu
    (column chains); the optional inlet feeds from a single-pad terminal through
    a wide segment and a narrow neck to a real via.  The builder sizes the board
    outline and silkscreen label band so copper keeps KiCad's default board-edge
    clearance and the label meets KiCad's default silkscreen text constraints.
    DRC is run separately by the caller (if desired); a clean DRC is an EDA-rule
    check only and never converts this file into a released design.
    """
    tools = find_kicad_tools()
    if not tools["kicad_python"]:
        raise RuntimeError("KiCad bundled python.exe not found")
    builder = Path(__file__).resolve().parents[3] / "adapters" / "kicad" / "build_via_array_board.py"
    if not builder.exists():
        raise RuntimeError(f"KiCad builder script not found: {builder}")
    if not vias:
        raise ValueError("vias must be non-empty")
    if inlet_width_mm is not None and float(inlet_width_mm) <= 0:
        raise ValueError("inlet_width_mm must be positive when provided")
    spec = {
        "net": "VIA_GROUP",
        "label": label,
        "margin_mm": float(margin_mm),
        "inlet_width_mm": None if inlet_width_mm is None else float(inlet_width_mm),
        "vias": [
            {
                "x_mm": v.x_m * 1e3,
                "y_mm": v.y_m * 1e3,
                "finished_diameter_mm": v.finished_diameter_m * 1e3,
                "pad_diameter_mm": (v.pad_diameter_m or 2 * v.finished_diameter_m) * 1e3,
            }
            for v in vias
        ],
    }
    out_pcb = Path(out_pcb)
    out_pcb.parent.mkdir(parents=True, exist_ok=True)
    # Stage spec in an ASCII temp directory so KiCad's subprocess receives a simple path.
    fd, spec_path = tempfile.mkstemp(prefix="pmdos_kicad_", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
    try:
        r = subprocess.run([tools["kicad_python"], str(builder), spec_path, str(out_pcb)], capture_output=True, text=True, timeout=120)
    finally:
        try:
            os.remove(spec_path)
        except OSError:
            pass
    if r.returncode != 0:
        raise RuntimeError(f"KiCad board build failed (rc={r.returncode}): {r.stdout}\n{r.stderr}")
    marker = [line for line in r.stdout.splitlines() if line.startswith("PMDOS_KICAD_RESULT=")]
    info = json.loads(marker[-1].split("=", 1)[1]) if marker else {"output": str(out_pcb), "saved": out_pcb.exists()}
    info["returncode"] = r.returncode
    info["stderr_tail"] = r.stderr.strip()[-500:]
    info["research_only"] = True
    return info


def run_drc(pcb_path: str | Path, report_path: str | Path) -> dict[str, Any]:
    """Run kicad-cli PCB DRC and return process status + report path (if produced)."""
    tools = find_kicad_tools()
    cli = tools.get("kicad_cli")
    if not cli:
        return {"status": "BLOCKED", "reason": "kicad-cli not found"}
    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [cli, "pcb", "drc", "--format", "json", "-o", str(report_path), str(pcb_path)],
        capture_output=True,
        text=True,
        timeout=180,
    )
    out: dict[str, Any] = {
        "command": [cli, "pcb", "drc", "--format", "json", "-o", str(report_path), str(pcb_path)],
        "returncode": r.returncode,
        "stdout_tail": r.stdout.strip()[-1000:],
        "stderr_tail": r.stderr.strip()[-1000:],
        "report_exists": report_path.exists(),
    }
    if report_path.exists():
        try:
            data = json.loads(report_path.read_text(encoding="utf-8"))
            violations = len(data.get("violations", []))
            unconnected = len(data.get("unconnected_items", []))
            other = len(data.get("schematic_parity", []))
            out["violation_count"] = violations
            out["unconnected_count"] = unconnected
            out["drc_clean"] = bool(violations == 0 and unconnected == 0)
            out["other_report_items_count"] = other
            out["report_summary"] = {k: data.get(k) for k in ("date", "kicad_version", "coordinate_units")}
        except Exception as exc:
            out["report_parse_error"] = repr(exc)
    out["note"] = "DRC result is an EDA-rule check only; not electrical, insulation, thermal or fabrication release. Only drc_clean=True with zero violations/unconnected would be a clean DRC, and even that is not manufacturing release."
    return out
