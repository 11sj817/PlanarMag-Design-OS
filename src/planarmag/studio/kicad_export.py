"""KiCad 10 research-board export for the V1 Studio (research-only, NOT manufacturing).

Public API
----------
Use options={'mode': 'winding'} or project.routing='winding_board' for the
four-layer winding, including series crossover, paired terminals and core slots.
The default for earlier projects remains the via-array research coupon.
``export_kicad_research_board(project, geometry=None, out_dir=None, options=None) -> dict``
    Build a real, editable KiCad 10 ``.kicad_pcb`` via-array research board with
    the bundled ``pcbnew`` Python, run ``kicad-cli pcb drc --format json``, export
    SVG layer previews, and write a text board summary.  The board is a
    *simplified via-array research board* (single net ``VIA_GROUP``, F.Cu/B.Cu
    routing, optional 4-layer stackup with inner layers reserved and NOT routed).
    It is **not** a complete SPPS winding PCB, no Gerber/drill package is produced,
    and a clean DRC never authorizes fabrication.  Hardware is ``NOT_RELEASED``.
``export_research_board``
    Alias of :func:`export_kicad_research_board`.

Outputs are written to a new run directory (an existing directory is never
overwritten).  When KiCad is unavailable the function returns ``status="BLOCKED"``
without creating files or fabricating a board.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from planarmag.core.models import ViaSpec
from planarmag.eda.kicad_adapter import export_via_array_board, find_kicad_tools
from planarmag.studio.pcb_geometry import generate_geometry

HARDWARE = "NOT_RELEASED"
ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUT_ROOT = ROOT / "artifacts" / "v1_studio" / "kicad"

_NOT_FOR_FABRICATION_NOTE = (
    "DRC is an EDA-rule check only; it is not electrical, insulation, thermal or "
    "fabrication release. Hardware remains NOT_RELEASED."
)

# Embedded pcbnew helper (executed with KiCad's bundled Python).  It converts the
# 2-layer via-array board produced by adapters/kicad/build_via_array_board.py to
# a 4-copper-layer stackup and adds clearly-labelled reserved-layer marker text
# on In1.Cu/In2.Cu.  No inner-layer winding copper is routed.  ASCII-only source.
_STACKUP_SCRIPT = r'''"""Convert a 2-layer PM-DOS via-array research board to a 4-layer stackup."""
import json
import sys

import pcbnew


def main():
    if len(sys.argv) != 4:
        print("usage: apply_stackup.py <in.kicad_pcb> <out.kicad_pcb> <copper_layers>")
        return 2
    in_pcb, out_pcb, n_layers = sys.argv[1], sys.argv[2], int(sys.argv[3])
    board = pcbnew.LoadBoard(in_pcb)
    if board is None:
        print("PMDOS_KICAD_STACKUP_ERROR=cannot load input board")
        return 3
    before = int(board.GetCopperLayerCount())
    board.SetCopperLayerCount(n_layers)
    added_texts = []
    if n_layers == 4:
        bb = board.GetBoardEdgesBoundingBox()
        x0 = pcbnew.ToMM(bb.GetLeft())
        y0 = pcbnew.ToMM(bb.GetTop())
        w = pcbnew.ToMM(bb.GetWidth())
        h = pcbnew.ToMM(bb.GetHeight())
        specs = ((pcbnew.In1_Cu, "In1.Cu RESERVED"), (pcbnew.In2_Cu, "In2.Cu RESERVED"))
        for layer, text in specs:
            t = pcbnew.PCB_TEXT(board)
            t.SetText(text)
            t.SetLayer(layer)
            t.SetTextSize(pcbnew.VECTOR2I(pcbnew.FromMM(0.5), pcbnew.FromMM(0.5)))
            t.SetTextThickness(pcbnew.FromMM(0.1))
            t.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x0 + w / 2.0), pcbnew.FromMM(y0 + 1.3)))
            tbb = t.GetBoundingBox()
            tw = pcbnew.ToMM(tbb.GetWidth())
            th = pcbnew.ToMM(tbb.GetHeight())
            # Only place marker text when it fits inside the reserved label band
            # with >= 0.7 mm edge clearance (avoids copper-to-edge DRC violations).
            if tw + 1.6 <= w and h >= 4.0 and th + 1.4 <= h:
                board.Add(t)
                added_texts.append(text)
    ok = pcbnew.SaveBoard(out_pcb, board)
    if not ok:
        print("PMDOS_KICAD_STACKUP_ERROR=SaveBoard returned False")
        return 1
    reloaded = pcbnew.LoadBoard(out_pcb)
    if reloaded is None:
        print("PMDOS_KICAD_STACKUP_ERROR=cannot reload saved board")
        return 4
    copper_names = [reloaded.GetLayerName(l) for l in reloaded.GetEnabledLayers().CuStack()]
    vias = [t for t in reloaded.GetTracks() if t.GetClass() == "PCB_VIA"]
    info = {
        "copper_layers_before": before,
        "copper_layers": int(reloaded.GetCopperLayerCount()),
        "copper_layer_names": copper_names,
        "reloaded_via_count": len(vias),
        "reserved_marker_texts": added_texts,
        "pcbnew_version": pcbnew.Version(),
        "saved": True,
    }
    print("PMDOS_KICAD_STACKUP=" + json.dumps(info, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slug(value: Any, max_len: int = 64) -> str:
    text = str(value if value not in (None, "") else "project")
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("._-")
    return (text or "project")[:max_len]


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _check(check_id: str, name: str, status: str, detail: str, **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"id": check_id, "name": name, "status": status, "detail": detail}
    item.update(extra)
    return item


def _base_result(project_id: str) -> dict[str, Any]:
    return {
        "ok": False,
        "status": "UNVERIFIED",
        "project_id": project_id,
        "kicad_pcb": None,
        "drc": None,
        "previews": {"overview_svg": None, "layers": {}, "board_summary": None},
        "files": {},
        "checks": [],
        "warnings": [],
        "not_for_fabrication": True,
        "hardware": HARDWARE,
        "partial": True,
        "complete_spps_pcb": False,
        "coverage": None,
        "board_summary": None,
        "run_id": None,
        "run_dir": None,
        "tools": {},
        "error": None,
        "limitations": [
            "Simplified via-array research board only: one net (VIA_GROUP) routed on F.Cu/B.Cu; "
            "multi-net SPPS winding routing, spiral copper polygons, inner-layer routing, core, "
            "SR pads and output capacitors are NOT represented.",
            "No Gerber/drill/fabrication package is generated.",
            "DRC clean is an EDA rule check only; not electrical, insulation, thermal or manufacturing release.",
            "Hardware is NOT_RELEASED.",
        ],
        "generated_utc": _utcnow(),
    }


def _invalid_result(message: str, project_id: str = "project") -> dict[str, Any]:
    out = _base_result(project_id)
    out["status"] = "INVALID_INPUT"
    out["error"] = message
    out["warnings"] = [message]
    out["checks"] = [_check("input_valid", "input_valid", "FAIL", message)]
    return out


# ---------------------------------------------------------------------------
# DRC report parsing
# ---------------------------------------------------------------------------


def parse_drc_report(source: str | os.PathLike[str]) -> dict[str, Any]:
    """Parse a KiCad JSON DRC report (path or raw JSON text) into compact counts.

    Never raises for malformed input; returns ``parsed=False`` with ``parse_error``.
    """
    text: str
    try:
        path = Path(source)
        if path.exists() and path.is_file():
            text = path.read_text(encoding="utf-8-sig")
        else:
            text = str(source)
    except (OSError, ValueError):
        text = str(source)
    try:
        data = json.loads(text)
    except Exception as exc:  # noqa: BLE001 - malformed fixture must degrade gracefully
        return {
            "parsed": False,
            "parse_error": f"{type(exc).__name__}: {exc}",
            "violation_count": None,
            "unconnected_count": None,
            "drc_clean": None,
            "note": _NOT_FOR_FABRICATION_NOTE,
        }
    if not isinstance(data, dict):
        return {
            "parsed": False,
            "parse_error": f"DRC report root is {type(data).__name__}, expected object",
            "violation_count": None,
            "unconnected_count": None,
            "drc_clean": None,
            "note": _NOT_FOR_FABRICATION_NOTE,
        }
    violations = data.get("violations") if isinstance(data.get("violations"), list) else []
    unconnected = data.get("unconnected_items") if isinstance(data.get("unconnected_items"), list) else []
    schematic_parity = data.get("schematic_parity") if isinstance(data.get("schematic_parity"), list) else []
    types = Counter(str(v.get("type", "unknown")) if isinstance(v, dict) else "unknown" for v in violations)
    severities = Counter(str(v.get("severity", "unknown")) if isinstance(v, dict) else "unknown" for v in violations)
    violations_sample = [
        {
            "type": v.get("type"),
            "severity": v.get("severity"),
            "description": str(v.get("description", ""))[:240],
        }
        for v in violations[:10]
        if isinstance(v, dict)
    ]
    unconnected_sample = [
        {
            "type": u.get("type"),
            "severity": u.get("severity"),
            "description": str(u.get("description", ""))[:240],
        }
        for u in unconnected[:10]
        if isinstance(u, dict)
    ]
    v_count = len(violations)
    u_count = len(unconnected)
    return {
        "parsed": True,
        "violation_count": v_count,
        "unconnected_count": u_count,
        "drc_clean": bool(v_count == 0 and u_count == 0),
        "violation_types": dict(sorted(types.items())),
        "severity_counts": dict(sorted(severities.items())),
        "violations_sample": violations_sample,
        "unconnected_sample": unconnected_sample,
        "schematic_parity_count": len(schematic_parity),
        "ignored_checks_count": len(data.get("ignored_checks") or []) if isinstance(data.get("ignored_checks"), list) else 0,
        "kicad_version": data.get("kicad_version"),
        "date": data.get("date"),
        "coordinate_units": data.get("coordinate_units"),
        "source": data.get("source"),
        "note": _NOT_FOR_FABRICATION_NOTE,
    }


# ---------------------------------------------------------------------------
# Via resolution
# ---------------------------------------------------------------------------


def _via_from_mapping(raw: Mapping[str, Any], default_length_m: float, index: int) -> tuple[ViaSpec | None, str | None]:
    def num(*pairs: tuple[str, float]) -> float | None:
        for key, scale in pairs:
            val = raw.get(key)
            if _is_number(val):
                return float(val) * scale
        return None

    x = num(("x_m", 1.0), ("x_mm", 1e-3))
    y = num(("y_m", 1.0), ("y_mm", 1e-3))
    if x is None or y is None:
        return None, f"via[{index}] skipped: missing x/y position"
    fd = num(("finished_diameter_m", 1.0), ("finished_diameter_mm", 1e-3), ("diameter_m", 1.0), ("diameter_mm", 1e-3))
    if fd is None or fd <= 0:
        return None, f"via[{index}] skipped: missing/non-positive finished_diameter_m"
    plating = num(("plating_thickness_m", 1.0), ("plating_m", 1.0), ("plating_um", 1e-6), ("plating_thickness_um", 1e-6))
    if plating is None or plating <= 0:
        plating = 25e-6
    pad = num(("pad_diameter_m", 1.0), ("pad_diameter_mm", 1e-3))
    barrel = num(("configured_barrel_length_m", 1.0), ("barrel_length_m", 1.0), ("length_m", 1.0), ("length_mm", 1e-3))
    if barrel is None or barrel <= 0:
        barrel = default_length_m
    warnings: list[str] = []
    if pad is None:
        pad = 2.0 * fd
    if pad <= fd * 1.05:
        warnings.append(
            f"via[{index}] pad_diameter_m={pad:.6g} <= 1.05*hole; replaced by 2*hole={2 * fd:.6g} m for DRC-safe pad"
        )
        pad = 2.0 * fd
    via = ViaSpec(
        net="VIA_GROUP",
        x_m=x,
        y_m=y,
        finished_diameter_m=fd,
        plating_thickness_m=plating,
        barrel_length_m=barrel,
        pad_diameter_m=pad,
        row=int(raw.get("row", 0)) if isinstance(raw.get("row"), int) and not isinstance(raw.get("row"), bool) else 0,
        col=int(raw.get("col", 0)) if isinstance(raw.get("col"), int) and not isinstance(raw.get("col"), bool) else 0,
    )
    return via, "; ".join(warnings) if warnings else None


def _vias_from_mapping_list(entries: Sequence[Any], default_length_m: float) -> tuple[list[ViaSpec], list[str]]:
    vias: list[ViaSpec] = []
    warnings: list[str] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            warnings.append(f"via[{idx}] skipped: not an object")
            continue
        via, warn = _via_from_mapping(entry, default_length_m, idx)
        if via is None:
            if warn:
                warnings.append(warn)
            continue
        if warn:
            warnings.append(warn)
        vias.append(via)
    return vias, warnings


def _project_default_via_length_m(project: Mapping[str, Any]) -> float:
    vias = project.get("vias")
    if isinstance(vias, Mapping):
        for key, scale in (("length_m", 1.0), ("via_length_m", 1.0), ("barrel_length_m", 1.0), ("length_mm", 1e-3), ("via_length_mm", 1e-3)):
            val = vias.get(key)
            if _is_number(val) and float(val) > 0:
                return float(val) * scale
    if _is_number(project.get("board_thickness_m")) and float(project["board_thickness_m"]) > 0:
        return float(project["board_thickness_m"])
    return 1.6e-3


def _fallback_grid_vias(project: Mapping[str, Any]) -> tuple[list[ViaSpec], list[str], str]:
    """Simplified rectangular via array from project.vias parameters (no geometry needed)."""
    cfg = project.get("vias") if isinstance(project.get("vias"), Mapping) else {}
    warnings: list[str] = ["geometry generation unavailable; simplified rectangular via grid built from project.vias parameters"]
    count = cfg.get("count", cfg.get("n_vias"))
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        count = 6
        warnings.append("project.vias.count missing/invalid; assumed 6 vias (teaching assumption)")
    count = min(count, 400)

    def pick_num(keys: Sequence[str], default: float, *, mm_variants: bool = True) -> float:
        for key in keys:
            val = cfg.get(key)
            if _is_number(val) and float(val) > 0:
                return float(val)
        if mm_variants:
            for key in keys:
                if key.endswith("_m"):
                    mm_key = key[:-2] + "_mm"
                    val = cfg.get(mm_key)
                    if _is_number(val) and float(val) > 0:
                        return float(val) * 1e-3
        return default

    fd = pick_num(("finished_diameter_m", "diameter_m"), 0.30e-3)
    plating = pick_num(("plating_m", "plating_thickness_m"), 25e-6)
    if "plating_m" not in cfg and "plating_thickness_m" not in cfg and _is_number(cfg.get("plating_um")):
        plating = float(cfg["plating_um"]) * 1e-6
    length = pick_num(("length_m", "barrel_length_m", "via_length_m"), 1.6e-3)
    pitch = pick_num(("pitch_m",), 1.0e-3)
    if "pitch_m" not in cfg and _is_number(cfg.get("pitch_mm")):
        pitch = float(cfg["pitch_mm"]) * 1e-3
    pad = None
    for key, scale in (("pad_diameter_m", 1.0), ("pad_diameter_mm", 1e-3)):
        if _is_number(cfg.get(key)) and float(cfg[key]) > 0:
            pad = float(cfg[key]) * scale
            break
    if pad is None:
        pad = 2.0 * fd
    if pad <= fd * 1.05:
        warnings.append("project.vias pad_diameter <= 1.05*hole; using 2*hole pad")
        pad = 2.0 * fd
    effective_pitch = max(pitch, pad + 0.25e-3)
    if effective_pitch > pitch:
        warnings.append(f"pitch {pitch * 1e3:.3f} mm too small for pad {pad * 1e3:.3f} mm; using {effective_pitch * 1e3:.3f} mm")
    n_cols = max(1, int(math.ceil(math.sqrt(count))))
    n_rows = max(1, int(math.ceil(count / n_cols)))
    vias: list[ViaSpec] = []
    for i in range(count):
        r, c = divmod(i, n_cols)
        x = (c - (n_cols - 1) / 2.0) * effective_pitch
        y = (r - (n_rows - 1) / 2.0) * effective_pitch
        vias.append(
            ViaSpec(
                net="VIA_GROUP",
                x_m=x,
                y_m=y,
                finished_diameter_m=fd,
                plating_thickness_m=plating,
                barrel_length_m=length,
                pad_diameter_m=pad,
                row=r,
                col=c,
            )
        )
    return vias, warnings, "project_via_params_simplified_grid"


# ---------------------------------------------------------------------------
# Tool wrappers (kept as module functions so offline tests can mock them)
# ---------------------------------------------------------------------------


def _build_via_board(vias: Sequence[ViaSpec], out_pcb: Path, *, label: str, inlet_width_mm: float | None) -> dict[str, Any]:
    return export_via_array_board(list(vias), out_pcb, label=label, inlet_width_mm=inlet_width_mm)


def _apply_stackup(kicad_python: str, in_pcb: Path, out_pcb: Path, copper_layers: int, work_dir: Path) -> dict[str, Any]:
    script = work_dir / "apply_stackup.py"
    script.write_text(_STACKUP_SCRIPT, encoding="ascii")
    cmd = [kicad_python, str(script), str(in_pcb), str(out_pcb), str(int(copper_layers))]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    markers = [line for line in (r.stdout or "").splitlines() if line.startswith("PMDOS_KICAD_STACKUP=")]
    info: dict[str, Any] = {
        "returncode": r.returncode,
        "stdout_tail": (r.stdout or "").strip()[-600:],
        "stderr_tail": (r.stderr or "").strip()[-600:],
    }
    if markers:
        try:
            info.update(json.loads(markers[-1].split("=", 1)[1]))
        except Exception as exc:  # noqa: BLE001
            info["marker_parse_error"] = repr(exc)
    if r.returncode != 0 or not out_pcb.exists():
        raise RuntimeError(f"KiCad stackup conversion failed (rc={r.returncode}): {(r.stdout or '')[-300:]} {(r.stderr or '')[-300:]}")
    return info


def _run_drc(kicad_cli: str, board: Path, drc_path: Path) -> dict[str, Any]:
    cmd = [kicad_cli, "pcb", "drc", "--format", "json", "--output", str(drc_path), str(board)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
        rc: int | None = r.returncode
        stdout_tail = (r.stdout or "").strip()[-800:]
        stderr_tail = (r.stderr or "").strip()[-800:]
    except Exception as exc:  # noqa: BLE001 - timeout/OSError must degrade to a structured DRC failure
        return {
            "status": "FAILED",
            "command": cmd,
            "returncode": None,
            "error": f"{type(exc).__name__}: {exc}",
            "report_exists": False,
            "parsed": False,
            "violation_count": None,
            "unconnected_count": None,
            "drc_clean": None,
            "note": _NOT_FOR_FABRICATION_NOTE,
        }
    out: dict[str, Any] = {
        "command": cmd,
        "returncode": rc,
        "stdout_tail": stdout_tail,
        "stderr_tail": stderr_tail,
        "report_exists": drc_path.exists(),
    }
    if drc_path.exists():
        parsed = parse_drc_report(drc_path)
        out.update(parsed)
        out["status"] = "PARSED" if parsed.get("parsed") else "PARSE_ERROR"
    else:
        out["status"] = "NO_REPORT"
        out["parsed"] = False
        out["violation_count"] = None
        out["unconnected_count"] = None
        out["drc_clean"] = None
        out["note"] = _NOT_FOR_FABRICATION_NOTE
    return out


def _export_svg(kicad_cli: str, board: Path, out_svg: Path, layers: str) -> dict[str, Any]:
    cmd = [
        kicad_cli, "pcb", "export", "svg",
        "--mode-single",
        "--output", str(out_svg),
        "--layers", layers,
        "--page-size-mode", "2",
        "--exclude-drawing-sheet",
        str(board),
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        rc: int | None = r.returncode
        tail = ((r.stderr or "") + " " + (r.stdout or "")).strip()[-400:]
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "path": None, "layers": layers, "returncode": None, "error": f"{type(exc).__name__}: {exc}"}
    ok = out_svg.exists() and out_svg.stat().st_size > 100
    return {
        "ok": ok,
        "path": str(out_svg) if ok else None,
        "layers": layers,
        "returncode": rc,
        "bytes": out_svg.stat().st_size if ok else 0,
        "error": None if ok else (tail or f"SVG export failed (rc={rc})"),
    }


# ---------------------------------------------------------------------------
# Output directory / summaries
# ---------------------------------------------------------------------------


def _allocate_run_dir(base: Path) -> Path:
    """Create a fresh run directory; never overwrite an existing non-empty dir."""
    base = Path(base)
    try:
        base.mkdir(parents=True, exist_ok=False)
        return base
    except FileExistsError:
        if not base.is_dir():
            raise RuntimeError(f"output path exists and is not a directory: {base}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for _ in range(32):
        cand = base / f"run_{stamp}_{uuid.uuid4().hex[:6]}"
        try:
            cand.mkdir(parents=False, exist_ok=False)
            return cand
        except FileExistsError:
            continue
    raise RuntimeError(f"could not allocate a new run directory under {base}")


def _board_label(project_id: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", str(project_id or "PROJECT")).strip("._-").upper()[:12] or "PROJECT"
    return f"PM-DOS STUDIO RESEARCH\nPROJECT {slug}\nNOT FOR FABRICATION\nHARDWARE NOT_RELEASED"


def _coverage(copper_layers: int, via_source: str) -> dict[str, Any]:
    routed = ["F.Cu", "B.Cu"]
    reserved = ["In1.Cu", "In2.Cu"] if copper_layers == 4 else []
    all_layers = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"] if copper_layers == 4 else ["F.Cu", "B.Cu"]
    covered = [
        "through-hole via array (single net VIA_GROUP) with project/geometry via coordinates and diameters",
        "same-net copper tracks chaining vias on F.Cu (row chains) and B.Cu (column chains)",
        "inlet SMD terminal pad J1 and feed/neck copper on F.Cu",
        "board outline (Edge.Cuts) and silkscreen NOT FOR FABRICATION / HARDWARE NOT_RELEASED label",
        ("4-layer copper stackup; In1.Cu/In2.Cu exist as reserved marker layers and are NOT routed" if copper_layers == 4
         else "2-layer copper stackup (F.Cu/B.Cu)"),
    ]
    not_covered = [
        "complete SPPS winding PCB: multi-net P/S routing (S1/P1/P2/S2) is not implemented",
        "multi-turn spiral copper polygons, inter-layer P/S interconnects and via-in-pad nets",
        "inner-layer copper routing (In1.Cu/In2.Cu reserved only)" if copper_layers == 4 else "inner-layer copper layers",
        "magnetic core, SR pads, output capacitors and full termination network",
        "Gerber/drill fabrication package, DFM, impedance/insulation/thermal sign-off",
    ]
    return {
        "board_kind": "simplified_via_array_research_board",
        "complete_spps_pcb": False,
        "partial": True,
        "copper_layers": all_layers,
        "copper_layer_count": copper_layers,
        "routed_layers": routed,
        "reserved_layers": reserved,
        "nets": ["VIA_GROUP"],
        "via_source": via_source,
        "covered": covered,
        "not_covered": not_covered,
        "statement": (
            "PARTIAL research board: real editable KiCad via-array coupon only; not a complete SPPS PCB; "
            "DRC is an EDA-rule check only; NOT FOR FABRICATION; hardware NOT_RELEASED."
        ),
    }


def _render_board_summary(result: Mapping[str, Any], stack_info: Mapping[str, Any] | None) -> str:
    lines: list[str] = []
    lines.append("PlanarMag Design OS V1 - KiCad research board summary")
    lines.append("=" * 62)
    lines.append("RESEARCH USE ONLY - NOT FOR FABRICATION - HARDWARE NOT_RELEASED")
    lines.append(f"generated_utc: {result.get('generated_utc')}")
    lines.append(f"project_id: {result.get('project_id')}")
    lines.append(f"status: {result.get('status')} (ok={result.get('ok')}, partial={result.get('partial')})")
    lines.append(f"run_dir: {result.get('run_dir')}")
    lines.append(f"kicad_pcb: {result.get('kicad_pcb')}")
    lines.append(f"kicad_cli: {(result.get('tools') or {}).get('kicad_cli')}")
    lines.append(f"kicad_python: {(result.get('tools') or {}).get('kicad_python')}")
    cv = result.get("coverage") or {}
    lines.append(f"copper_layers: {cv.get('copper_layers')}")
    lines.append(f"routed_layers: {cv.get('routed_layers')}  reserved_layers: {cv.get('reserved_layers')}")
    lines.append(f"nets: {cv.get('nets')}  via_source: {cv.get('via_source')}")
    bs = result.get("board_summary") or {}
    vias = bs.get("vias") or {}
    lines.append(
        "vias: count={} finished_diameter_mm={} pad_diameter_mm={} pitch_mm={} ".format(
            vias.get("count"), vias.get("finished_diameter_mm"), vias.get("pad_diameter_mm"), vias.get("pitch_mm")
        )
    )
    builder = bs.get("builder") or {}
    if builder:
        lines.append(
            "builder readback: pcbnew={} reloaded_vias={} tracks={} pads={} net_count={} outline_bbox_mm={}".format(
                builder.get("pcbnew_version"), builder.get("reloaded_via_count"), builder.get("reloaded_track_count"),
                builder.get("reloaded_pad_count"), builder.get("net_count"), builder.get("board_outline_bbox_mm"),
            )
        )
        lines.append(f"board annotation: {str(builder.get('annotation', '')).replace(chr(10), ' | ')}")
    if stack_info:
        lines.append(
            "stackup helper: copper_layers={} names={} reserved_marker_texts={}".format(
                stack_info.get("copper_layers"), stack_info.get("copper_layer_names"), stack_info.get("reserved_marker_texts")
            )
        )
    drc = result.get("drc") or {}
    lines.append(
        "DRC: status={} violations={} unconnected={} drc_clean={} kicad_version={}".format(
            drc.get("status"), drc.get("violation_count"), drc.get("unconnected_count"), drc.get("drc_clean"), drc.get("kicad_version")
        )
    )
    previews = result.get("previews") or {}
    lines.append(f"previews: overview_svg={previews.get('overview_svg')}")
    for layer, path in (previews.get("layers") or {}).items():
        lines.append(f"  preview {layer}: {path}")
    lines.append("Checks:")
    for chk in result.get("checks") or []:
        lines.append(f"  [{chk.get('status')}] {chk.get('id')}: {chk.get('detail')}")
    if result.get("warnings"):
        lines.append("Warnings:")
        for w in result.get("warnings") or []:
            lines.append(f"  - {w}")
    lines.append("Coverage (covered):")
    for item in cv.get("covered") or []:
        lines.append(f"  + {item}")
    lines.append("Not covered / limits:")
    for item in cv.get("not_covered") or []:
        lines.append(f"  - {item}")
    lines.append("")
    lines.append("DRC is an EDA-rule check only. No Gerber/drill package was generated. Hardware NOT_RELEASED.")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def export_kicad_research_board(
    project: dict,
    geometry: dict | None = None,
    out_dir: str | Path | None = None,
    options: dict | None = None,
) -> dict:
    """Export a real editable KiCad research via-array board + DRC + SVG previews.

    Parameters
    ----------
    project:
        Studio project dict.  Its vias parameters are used when ``geometry`` is
        not supplied (the geometry generator is run in-memory first; a simplified
        rectangular grid from ``project.vias`` is the fallback).
    geometry:
        Optional previously generated geometry dict (``pcb_geometry`` output
        ``geometry`` object).  Its ``vias`` list is used when present.
    out_dir:
        Output base directory.  Defaults to a new
        ``artifacts/v1_studio/kicad/<project_id>/`` directory.  Existing
        directories are never overwritten; a fresh ``run_<utc>_<hex>`` subdir is
        created instead.
    options:
        mode='winding' routes the winding on four copper layers. For the
        coupon, optional overrides include ``copper_layers`` (2 or 4, default 4),
        ``inlet_width_mm`` (default 1.5), ``label`` (board silkscreen label).

    Returns
    -------
    dict with ``{ok, status, kicad_pcb, drc, previews, files, checks, warnings,
    not_for_fabrication: True, hardware: "NOT_RELEASED", ...}``.
    """
    project_id = "project"
    if not isinstance(project, Mapping):
        return _invalid_result("project must be a dict", project_id)
    if not project:
        return _invalid_result("project is empty", project_id)
    raw_id = project.get("id") or project.get("project_id") or project.get("name") or "project"
    project_id = _slug(raw_id)
    if geometry is not None and not isinstance(geometry, Mapping):
        return _invalid_result("geometry must be a dict or None when provided", project_id)
    if options is not None and not isinstance(options, Mapping):
        return _invalid_result("options must be a dict or None when provided", project_id)

    opts = dict(options or {})
    mode = opts.get('mode', 'winding' if project.get('routing') == 'winding_board' else 'coupon')
    if mode == 'winding':
        from .design_state import resolve_design
        from .winding_board import export_winding_board

        try:
            for key in ('copper_layers', 'layer_count'):
                if key in opts and (type(opts[key]) is not int or opts[key] != 4):
                    raise ValueError('winding mode requires four copper layers')
            design = resolve_design({**project, 'routing': 'winding_board'})
            if geometry is not None and geometry != design['geometry']:
                raise ValueError('provided geometry differs from the resolved winding project')
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            return _invalid_result(str(exc), project_id)
        destination = out_dir or DEFAULT_OUT_ROOT / project_id
        return export_winding_board(design, destination, run_drc=opts.get('run_drc', True))
    if mode != 'coupon':
        return _invalid_result('options.mode must be winding or coupon', project_id)
    result = _base_result(project_id)
    warnings: list[str] = []
    checks: list[dict[str, Any]] = [
        _check("input_valid", "input_valid", "PASS", f"project '{project_id}' is a non-empty object"),
        _check("not_for_fabrication", "not_for_fabrication", "PASS", "research board only; NOT FOR FABRICATION label; no Gerber/drill package"),
        _check("hardware_not_released", "hardware_not_released", "PASS", "hardware is NOT_RELEASED; DRC never authorizes fabrication"),
    ]

    copper_layers_raw = opts.get("copper_layers", opts.get("layer_count", 4))
    if isinstance(copper_layers_raw, bool) or not isinstance(copper_layers_raw, int) or copper_layers_raw not in (2, 4):
        return _invalid_result(f"options.copper_layers must be 2 or 4, got {copper_layers_raw!r}", project_id)
    copper_layers = int(copper_layers_raw)

    # --- tools precheck (before creating any output directory) ---
    tools = find_kicad_tools()
    tools = tools if isinstance(tools, Mapping) else {}
    kicad_cli = tools.get("kicad_cli")
    kicad_python = tools.get("kicad_python")
    result["tools"] = {"kicad_cli": kicad_cli, "kicad_python": kicad_python}
    checks.append(_check("tools_kicad_python", "tools_kicad_python", "PASS" if kicad_python else "FAIL",
                         f"bundled pcbnew python: {kicad_python}" if kicad_python else "KiCad bundled python.exe (pcbnew) not found"))
    checks.append(_check("tools_kicad_cli", "tools_kicad_cli", "PASS" if kicad_cli else "FAIL",
                         f"kicad-cli: {kicad_cli}" if kicad_cli else "kicad-cli not found"))
    if not kicad_python or not kicad_cli:
        missing = [name for name, val in (("bundled pcbnew python", kicad_python), ("kicad-cli", kicad_cli)) if not val]
        result["ok"] = False
        result["status"] = "BLOCKED"
        result["error"] = "KiCad tools unavailable: " + ", ".join(missing)
        result["warnings"] = [result["error"] + "; no board/DRC/preview files were created."]
        result["checks"] = checks
        return result

    # --- resolve vias ---
    default_len = _project_default_via_length_m(project)
    via_source = "unknown"
    vias: list[ViaSpec] = []
    have_geom = False
    if isinstance(geometry, Mapping):
        geom_vias = geometry.get("vias")
        if isinstance(geom_vias, list) and geom_vias:
            vias, vw = _vias_from_mapping_list(geom_vias, default_len)
            warnings.extend(vw)
            if vias:
                via_source = "provided_geometry"
                have_geom = True
            else:
                warnings.append("provided geometry contained no usable vias; falling back to project geometry/parameters")
    if not vias:
        try:
            gen = generate_geometry(dict(project))
        except Exception as exc:  # noqa: BLE001
            gen = None
            warnings.append(f"in-memory geometry generation raised {type(exc).__name__}: {exc}")
        if isinstance(gen, Mapping) and gen.get("ok") and isinstance(gen.get("geometry"), Mapping):
            geom_vias = gen["geometry"].get("vias")
            if isinstance(geom_vias, list) and geom_vias:
                vias, vw = _vias_from_mapping_list(geom_vias, default_len)
                warnings.extend(vw)
                if vias:
                    via_source = "generated_project_geometry"
        elif isinstance(gen, Mapping):
            first_fail = ""
            for c in gen.get("checks") or []:
                if isinstance(c, Mapping) and c.get("status") == "FAIL":
                    first_fail = f"{c.get('id')}: {str(c.get('detail', ''))[:160]}"
                    break
            warnings.append(f"in-memory geometry generation did not succeed (status={gen.get('status')}); {first_fail or 'see geometry checks'}")
    if not vias:
        vias, fw, via_source = _fallback_grid_vias(project)
        warnings.extend(fw)

    result["vias_summary"] = {
        "count": len(vias),
        "finished_diameter_mm": sorted({round(v.finished_diameter_m * 1e3, 4) for v in vias}),
        "pad_diameter_mm": sorted({round((v.pad_diameter_m or 2 * v.finished_diameter_m) * 1e3, 4) for v in vias}),
        "plating_um": sorted({round(v.plating_thickness_m * 1e6, 3) for v in vias}),
        "pitch_mm": None,
        "source": via_source,
    }
    # estimate min pitch between distinct via centers
    center_dists: list[float] = []
    for i in range(len(vias)):
        for j in range(i + 1, len(vias)):
            d = math.hypot(vias[i].x_m - vias[j].x_m, vias[i].y_m - vias[j].y_m)
            if d > 1e-9:
                center_dists.append(d)
    if center_dists:
        result["vias_summary"]["pitch_mm"] = round(min(center_dists) * 1e3, 4)
    checks.append(_check("vias_resolved", "vias_resolved", "PASS",
                         f"{len(vias)} via(s) from {via_source}; single net VIA_GROUP; finished diameter {result['vias_summary']['finished_diameter_mm']} mm"))

    # --- allocate output directory (never overwrite) ---
    base_dir = Path(out_dir) if out_dir is not None else (DEFAULT_OUT_ROOT / project_id)
    try:
        run_dir = _allocate_run_dir(base_dir)
    except Exception as exc:  # noqa: BLE001
        result["ok"] = False
        result["status"] = "FAILED"
        result["error"] = f"cannot allocate output directory: {type(exc).__name__}: {exc}"
        result["warnings"] = warnings + [result["error"]]
        result["checks"] = checks + [_check("output_dir", "output_dir", "FAIL", result["error"])]
        return result
    result["run_id"] = run_dir.name
    result["run_dir"] = str(run_dir)
    board_path = run_dir / "board.kicad_pcb"
    drc_path = run_dir / "drc.json"
    summary_path = run_dir / "board_summary.txt"
    result_path = run_dir / "result.json"
    result["coverage"] = _coverage(copper_layers, via_source)

    label = str(opts.get("label") or _board_label(project_id))
    inlet_width_raw = opts.get("inlet_width_mm", 1.5)
    inlet_width_mm: float | None = None
    if _is_number(inlet_width_raw) and float(inlet_width_raw) > 0:
        inlet_width_mm = float(inlet_width_raw)
    else:
        warnings.append(f"inlet_width_mm={inlet_width_raw!r} invalid; inlet terminal omitted")

    # --- build board (2-layer base in temp, optional 4-layer stackup to run dir) ---
    builder_info: dict[str, Any] = {}
    stack_info: dict[str, Any] | None = None
    work_dir = Path(tempfile.mkdtemp(prefix="pmdos_kicad_export_"))
    try:
        base_pcb = work_dir / "board_base.kicad_pcb"
        try:
            builder_info = _build_via_board(vias, base_pcb, label=label, inlet_width_mm=inlet_width_mm) or {}
        except Exception as exc:  # noqa: BLE001
            builder_info = {}
            result["ok"] = False
            result["status"] = "FAILED"
            result["error"] = f"KiCad board build failed: {type(exc).__name__}: {exc}"
            result["warnings"] = warnings + [result["error"]]
            result["checks"] = checks + [_check("board_built", "board_built", "FAIL", result["error"][:400])]
            try:
                shutil.rmtree(run_dir, ignore_errors=True)
            except OSError:
                pass
            result["run_dir"] = None
            result["run_id"] = None
            result["coverage"] = None
            return result
        if not base_pcb.exists() or base_pcb.stat().st_size < 200:
            raise RuntimeError(f"KiCad builder did not produce a board file at {base_pcb} (info={builder_info})")
        if copper_layers == 4:
            stack_info = _apply_stackup(kicad_python, base_pcb, board_path, 4, work_dir)
        else:
            shutil.copyfile(base_pcb, board_path)
        if not board_path.exists() or board_path.stat().st_size < 200:
            raise RuntimeError("final board file missing after stackup stage")
    except Exception as exc:  # noqa: BLE001
        result["ok"] = False
        result["status"] = "FAILED"
        result["error"] = f"board stackup/save failed: {type(exc).__name__}: {exc}"
        result["warnings"] = warnings + [result["error"]]
        result["checks"] = checks + [_check("board_built", "board_built", "FAIL", result["error"][:400])]
        try:
            shutil.rmtree(run_dir, ignore_errors=True)
        except OSError:
            pass
        result["run_dir"] = None
        result["run_id"] = None
        result["coverage"] = None
        return result
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    result["kicad_pcb"] = str(board_path)
    checks.append(_check(
        "board_built", "board_built", "PASS",
        "real editable KiCad board saved/reloaded via bundled pcbnew; vias={} tracks={} pads={} net_count={}".format(
            builder_info.get("reloaded_via_count"), builder_info.get("reloaded_track_count"),
            builder_info.get("reloaded_pad_count"), builder_info.get("net_count"),
        ),
        builder=builder_info,
    ))
    if copper_layers == 4:
        checks.append(_check(
            "board_stackup", "board_stackup", "PASS",
            "4-layer stackup: {} (In1.Cu/In2.Cu reserved, not routed; markers={})".format(
                (stack_info or {}).get("copper_layer_names"), (stack_info or {}).get("reserved_marker_texts")
            ),
        ))
        result["stackup"] = stack_info
    else:
        checks.append(_check("board_stackup", "board_stackup", "PASS", "2-layer stackup F.Cu/B.Cu (via-array coupon)"))

    # --- DRC ---
    drc = _run_drc(kicad_cli, board_path, drc_path)
    result["drc"] = drc
    if drc_path.exists():
        files_drc = str(drc_path)
        if drc.get("parsed"):
            if drc.get("drc_clean"):
                checks.append(_check("drc_report", "drc_report", "PASS",
                                     f"DRC report parsed: 0 violations, 0 unconnected (kicad {drc.get('kicad_version')}); EDA rule check only"))
            else:
                checks.append(_check("drc_report", "drc_report", "WARN",
                                     f"DRC report parsed: {drc.get('violation_count')} violation(s), {drc.get('unconnected_count')} unconnected item(s); see drc.json"))
                warnings.append(f"DRC not clean: {drc.get('violation_count')} violation(s), {drc.get('unconnected_count')} unconnected item(s); DRC violations are recorded, not hidden")
        else:
            checks.append(_check("drc_report", "drc_report", "FAIL", f"DRC report parse error: {drc.get('parse_error')}"))
            warnings.append("DRC report could not be parsed")
    else:
        checks.append(_check("drc_report", "drc_report", "FAIL",
                             f"kicad-cli DRC produced no report (rc={drc.get('returncode')}): {str(drc.get('error') or drc.get('stderr_tail') or '')[:240]}"))
        warnings.append("kicad-cli DRC did not produce a report; DRC status UNVERIFIED")

    # --- SVG previews ---
    layer_plans: list[tuple[str, str, str]] = [
        ("overview", "board_overview.svg", "F.Cu,B.Cu,Edge.Cuts,F.SilkS"),
    ]
    if copper_layers == 4:
        layer_plans.append(("In1.Cu", "preview_In1_Cu.svg", "In1.Cu,Edge.Cuts"))
        layer_plans.append(("In2.Cu", "preview_In2_Cu.svg", "In2.Cu,Edge.Cuts"))
    layer_plans.extend([
        ("F.Cu", "preview_F_Cu.svg", "F.Cu,Edge.Cuts,F.SilkS"),
        ("B.Cu", "preview_B_Cu.svg", "B.Cu,Edge.Cuts,F.SilkS"),
    ])
    previews: dict[str, Any] = {"overview_svg": None, "layers": {}, "board_summary": None, "files": []}
    svg_ok = 0
    svg_errors: list[str] = []
    for name, filename, layers in layer_plans:
        pr = _export_svg(kicad_cli, board_path, run_dir / filename, layers)
        if pr.get("ok"):
            svg_ok += 1
            previews["files"].append(pr["path"])
            if name == "overview":
                previews["overview_svg"] = pr["path"]
            else:
                previews["layers"][name] = pr["path"]
        else:
            svg_errors.append(f"{name}: {pr.get('error')}")
    if svg_ok == len(layer_plans):
        checks.append(_check("preview_svg", "preview_svg", "PASS", f"{svg_ok} SVG preview(s) exported via kicad-cli pcb export svg"))
    elif svg_ok > 0:
        checks.append(_check("preview_svg", "preview_svg", "WARN", f"{svg_ok}/{len(layer_plans)} SVG previews exported; errors: {'; '.join(svg_errors)[:300]}"))
        warnings.append("some SVG previews failed: " + "; ".join(svg_errors)[:400])
    else:
        checks.append(_check("preview_svg", "preview_svg", "WARN", "no SVG previews exported: " + "; ".join(svg_errors)[:300]))
        warnings.append("no SVG previews exported: " + "; ".join(svg_errors)[:400])

    # --- finalize status/files/checks ---
    drc_report_exists = drc_path.exists() and bool(drc.get("parsed"))
    board_ok = board_path.exists()
    result["ok"] = bool(board_ok)
    result["status"] = "PARTIAL" if board_ok else "FAILED"
    checks.append(_check(
        "coverage_scope", "coverage_scope", "WARN",
        "PARTIAL: simplified single-net via-array research board only; full multi-net SPPS PCB, inner-layer routing and fabrication package are not generated",
    ))
    result["checks"] = checks
    result["warnings"] = list(dict.fromkeys(warnings))
    result["board_summary"] = {
        "project_id": project_id,
        "status": result["status"],
        "partial": True,
        "not_for_fabrication": True,
        "hardware": HARDWARE,
        "copper_layers": result["coverage"]["copper_layers"],
        "routed_layers": result["coverage"]["routed_layers"],
        "reserved_layers": result["coverage"]["reserved_layers"],
        "nets": result["coverage"]["nets"],
        "vias": result["vias_summary"],
        "builder": builder_info,
        "stackup": stack_info,
        "drc": {
            "status": drc.get("status"),
            "violation_count": drc.get("violation_count"),
            "unconnected_count": drc.get("unconnected_count"),
            "drc_clean": drc.get("drc_clean"),
            "violation_types": drc.get("violation_types"),
            "kicad_version": drc.get("kicad_version"),
        },
        "note": _NOT_FOR_FABRICATION_NOTE,
    }
    result["previews"] = previews
    try:
        summary_path.write_text(_render_board_summary(result, stack_info), encoding="utf-8")
        previews["board_summary"] = str(summary_path)
        checks.append(_check("board_summary", "board_summary", "PASS", "board_summary.txt written"))
    except OSError as exc:
        checks.append(_check("board_summary", "board_summary", "FAIL", f"failed to write board summary: {exc}"))
        warnings.append(f"failed to write board summary: {exc}")

    # sidecar files KiCad may create next to the board (e.g. *.kicad_pro / *.kicad_prl)
    _preview_names = {Path(p).name for p in (previews.get("files") or [])}
    sidecars = sorted(
        str(p) for p in run_dir.iterdir()
        if p.is_file()
        and p.name not in {"board.kicad_pcb", "drc.json", "board_summary.txt", "result.json"}
        and p.name not in _preview_names
    )
    files: dict[str, Any] = {
        "board": str(board_path) if board_ok else None,
        "drc_json": str(drc_path) if drc_path.exists() else None,
        "drc_report_parsed": drc_report_exists,
        "board_summary": previews.get("board_summary"),
        "previews": list(previews.get("files") or []),
        "overview_svg": previews.get("overview_svg"),
        "layer_svgs": dict(previews.get("layers") or {}),
        "sidecars": sidecars,
        "result_json": None,
        "run_dir": str(run_dir),
    }
    files["all"] = [p for p in [files["board"], files["drc_json"], files["board_summary"], *files["previews"], *sidecars] if p]
    result["files"] = files
    result["generated_utc"] = _utcnow()
    # write result.json atomically (include its own path in files)
    files["result_json"] = str(result_path)
    files["all"] = [p for p in [files["board"], files["drc_json"], files["board_summary"], *files["previews"], *sidecars, files["result_json"]] if p]
    try:
        tmp_path = result_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        os.replace(tmp_path, result_path)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"failed to write result.json: {type(exc).__name__}: {exc}")
        result["warnings"] = list(dict.fromkeys(warnings))
    return result


export_research_board = export_kicad_research_board

__all__ = [
    "DEFAULT_OUT_ROOT",
    "export_kicad_research_board",
    "export_research_board",
    "parse_drc_report",
]
