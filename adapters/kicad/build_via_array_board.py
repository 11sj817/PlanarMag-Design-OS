"""KiCad 10 headless board builder for a research-only via-array coupon.

Executed with KiCad's bundled Python (which provides the ``pcbnew`` module).
Never run with system Python.  The produced board is a geometry research artifact,
not a fabrication release.
"""

from __future__ import annotations

import json
import os
import sys


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: build_via_array_board.py <spec.json> <out.kicad_pcb>")
        return 2
    spec_path, out_path = sys.argv[1], sys.argv[2]
    with open(spec_path, "r", encoding="utf-8") as f:
        spec = json.load(f)
    import pcbnew  # type: ignore

    board = pcbnew.BOARD()
    net = pcbnew.NETINFO_ITEM(board, spec.get("net", "VIA_GROUP"))
    board.Add(net)
    mm = pcbnew.FromMM
    # Board outline
    outline = spec["board_outline_mm"]
    for i in range(len(outline)):
        x1, y1 = outline[i]
        x2, y2 = outline[(i + 1) % len(outline)]
        seg = pcbnew.PCB_SHAPE(board)
        seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
        seg.SetStart(pcbnew.VECTOR2I(mm(x1), mm(y1)))
        seg.SetEnd(pcbnew.VECTOR2I(mm(x2), mm(y2)))
        seg.SetLayer(pcbnew.Edge_Cuts)
        seg.SetWidth(mm(0.05))
        board.Add(seg)
    # Vias
    for v in spec["vias"]:
        via = pcbnew.PCB_VIA(board)
        via.SetPosition(pcbnew.VECTOR2I(mm(v["x_mm"]), mm(v["y_mm"])))
        via.SetDrill(mm(v["finished_diameter_mm"]))
        via.SetWidth(mm(v.get("pad_diameter_mm") or 2.0 * v["finished_diameter_mm"]))
        via.SetNet(net)
        board.Add(via)
    # Simple copper marker on F.Cu from coupon inlet edge to the first via row for visual context
    if spec.get("inlet_segment"):
        seg_spec = spec["inlet_segment"]
        tr = pcbnew.PCB_TRACK(board)
        tr.SetStart(pcbnew.VECTOR2I(mm(seg_spec["x1_mm"]), mm(seg_spec["y1_mm"])))
        tr.SetEnd(pcbnew.VECTOR2I(mm(seg_spec["x2_mm"]), mm(seg_spec["y2_mm"])))
        tr.SetWidth(mm(seg_spec["width_mm"]))
        tr.SetLayer(pcbnew.F_Cu)
        tr.SetNet(net)
        board.Add(tr)
    # Text label on silk
    txt = pcbnew.PCB_TEXT(board)
    txt.SetText(spec.get("label", "PM-DOS RESEARCH COUPON - NOT FOR FABRICATION"))
    txt.SetPosition(pcbnew.VECTOR2I(mm(spec["outline_bbox_mm"][0] + 0.4), mm(spec["outline_bbox_mm"][1] + 0.4)))
    txt.SetLayer(pcbnew.F_SilkS)
    txt.SetTextSize(pcbnew.VECTOR2I(mm(0.5), mm(0.5)))
    board.Add(txt)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    ok = pcbnew.SaveBoard(out_path, board)
    if not ok:
        print("pcbnew.SaveBoard returned False")
        return 1
    reloaded = pcbnew.LoadBoard(out_path)
    vias = [t for t in reloaded.GetTracks() if t.GetClass() == "PCB_VIA"]
    tracks = [t for t in reloaded.GetTracks() if t.GetClass() == "PCB_TRACK"]
    info = {
        "pcbnew_version": pcbnew.Version(),
        "output": out_path,
        "saved": True,
        "reloaded_via_count": len(vias),
        "reloaded_track_count": len(tracks),
        "net_count": reloaded.GetNetCount(),
        "annotation": spec.get("label", "RESEARCH_ONLY"),
    }
    print("PMDOS_KICAD_RESULT=" + json.dumps(info, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
