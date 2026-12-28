"""KiCad 10 headless board builder for a research-only via-array coupon.

Executed with KiCad's bundled Python (which provides the ``pcbnew`` module).
Never run with system Python.  The produced board is a geometry research artifact,
not a fabrication release.

Connectivity model
------------------
* Every via is placed on the single coupon net (``VIA_GROUP``).
* Vias in the same row are chained with F.Cu tracks and vias in the same column
  are chained with B.Cu tracks, so every via is connected on both copper layers.
  Irregular layouts fall back to nearest-neighbour links per layer so that no
  via is left connected on only one layer.
* The optional inlet is a wide F.Cu feed from a single-pad SMD terminal through
  a narrow neck track to a real via; no track endpoint is left dangling.
* All copper (via pads, tracks, inlet terminal) keeps at least the KiCad default
  copper-to-edge clearance (0.5 mm) plus a small safety margin to Edge.Cuts.
* The silkscreen research label is wrapped, sized above KiCad's default minima
  (>= 0.8 mm height, >= 0.08 mm thickness) and placed in a dedicated band added
  to the board outline, clear of copper and board edges.
"""

from __future__ import annotations

import json
import math
import os
import sys

EDGE_CLEARANCE_MM = 0.5  # KiCad default copper-to-edge clearance
COPPER_MARGIN_MM = 0.1  # extra safety margin beyond the default rule value
SILK_MARGIN_MM = 0.4  # minimum silk text distance to the board outline
TEXT_HEIGHT_MM = 1.0  # KiCad default minimum silk text height is 0.8 mm
TEXT_THICKNESS_MM = 0.15  # KiCad default minimum silk text thickness is 0.08 mm
TRACK_WIDTH_MM = 0.30
INLET_PAD_OVERHANG_MM = 0.4  # terminal pad extends past the wide feed on all sides
INLET_WIDE_LENGTH_MM = 1.2
INLET_GAP_MM = 0.1  # clearance between the wide feed end cap and the first via pad
MAX_LABEL_LINE_CHARS = 24
DEFAULT_LABEL = "PM-DOS RESEARCH COUPON\nNOT FOR FABRICATION"


def _wrap_label(label: str, max_chars: int = MAX_LABEL_LINE_CHARS) -> str:
    """Keep explicit line breaks and word-wrap overly long single lines."""
    out: list[str] = []
    for raw in str(label).splitlines() or [""]:
        if len(raw) <= max_chars:
            out.append(raw)
            continue
        words = raw.split()
        if not words:
            out.append("")
            continue
        cur = words[0]
        for word in words[1:]:
            if len(cur) + 1 + len(word) <= max_chars:
                cur = cur + " " + word
            else:
                out.append(cur)
                cur = word
        out.append(cur)
    return "\n".join(out)


def _nearest_other(vias: list[dict], i: int) -> int | None:
    best: tuple[float, int] | None = None
    xi, yi = float(vias[i]["x_mm"]), float(vias[i]["y_mm"])
    for j in range(len(vias)):
        if j == i:
            continue
        d2 = (float(vias[j]["x_mm"]) - xi) ** 2 + (float(vias[j]["y_mm"]) - yi) ** 2
        cand = (d2, j)
        if best is None or cand < best:
            best = cand
    return None if best is None else best[1]


def _components(n: int, edges: list[tuple[int, int]]) -> list[int]:
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    return [find(i) for i in range(n)]


def _chain_edges(vias: list[dict], key: str, other_key: str) -> list[tuple[int, int]]:
    """Chain vias that share the same coordinate along ``key`` (sorted by other_key)."""
    groups: dict[float, list[int]] = {}
    for i, v in enumerate(vias):
        groups.setdefault(round(float(v[key]), 4), []).append(i)
    edges: list[tuple[int, int]] = []
    for idxs in groups.values():
        ordered = sorted(
            idxs,
            key=lambda i: (float(vias[i][other_key]), float(vias[i][key]), i),
        )
        for a, b in zip(ordered, ordered[1:]):
            dx = float(vias[a]["x_mm"]) - float(vias[b]["x_mm"])
            dy = float(vias[a]["y_mm"]) - float(vias[b]["y_mm"])
            if math.hypot(dx, dy) > 1e-9:
                edges.append((a, b))
    return edges


def _complete_layer_edges(vias: list[dict], edges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Ensure every via has at least one copper connection on this layer."""
    n = len(vias)
    if n < 2:
        return edges
    degree = [0] * n
    for a, b in edges:
        degree[a] += 1
        degree[b] += 1
    out = list(edges)
    for i in range(n):
        if degree[i] == 0:
            j = _nearest_other(vias, i)
            if j is not None:
                out.append((i, j))
                degree[i] += 1
                degree[j] += 1
    return out


def _connect_components(
    vias: list[dict],
    f_edges: list[tuple[int, int]],
    b_edges: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Add F.Cu links between disconnected copper groups (defensive fallback)."""
    out = list(f_edges)
    while True:
        comp = _components(len(vias), out + list(b_edges))
        if len(set(comp)) <= 1:
            return out
        best: tuple[float, int, int] | None = None
        for i in range(len(vias)):
            for j in range(i + 1, len(vias)):
                if comp[i] == comp[j]:
                    continue
                d2 = (
                    (float(vias[i]["x_mm"]) - float(vias[j]["x_mm"])) ** 2
                    + (float(vias[i]["y_mm"]) - float(vias[j]["y_mm"])) ** 2
                )
                cand = (d2, i, j)
                if best is None or cand < best:
                    best = cand
        if best is None:
            return out
        out.append((best[1], best[2]))


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: build_via_array_board.py <spec.json> <out.kicad_pcb>")
        return 2
    spec_path, out_path = sys.argv[1], sys.argv[2]
    with open(spec_path, "r", encoding="utf-8") as f:
        spec = json.load(f)
    import pcbnew  # type: ignore

    def vec(x_mm: float, y_mm: float):
        return pcbnew.VECTOR2I(pcbnew.FromMM(float(x_mm)), pcbnew.FromMM(float(y_mm)))

    via_specs = list(spec.get("vias") or [])
    if not via_specs:
        print("spec contains no vias")
        return 2

    def pad_diameter(v: dict) -> float:
        return float(v.get("pad_diameter_mm") or 2.0 * float(v["finished_diameter_mm"]))

    xs = [float(v["x_mm"]) for v in via_specs]
    ys = [float(v["y_mm"]) for v in via_specs]
    max_pad = max(pad_diameter(v) for v in via_specs)
    margin = float(spec.get("margin_mm", 1.2))
    cu_clear = EDGE_CLEARANCE_MM + COPPER_MARGIN_MM
    base_margin = max(margin, max_pad / 2.0 + cu_clear)
    left = min(xs) - base_margin
    right = max(xs) + base_margin
    top = min(ys) - base_margin
    bottom = max(ys) + base_margin

    # --- optional inlet geometry (computed before the outline is fixed) ---
    inlet = None
    inlet_w = spec.get("inlet_width_mm")
    if inlet_w is not None and float(inlet_w) > 0:
        w = float(inlet_w)
        mid_y = 0.5 * (min(ys) + max(ys))
        rows = sorted({round(y, 4) for y in ys})
        # round the distance so floating-point noise does not flip the tie-break
        y_inlet = min(rows, key=lambda y: (round(abs(y - mid_y), 6), y))
        row_vias = [v for v in via_specs if abs(float(v["y_mm"]) - y_inlet) < 1e-4]
        left_via = min(row_vias, key=lambda v: (float(v["x_mm"]), float(v["y_mm"])))
        x_via = float(left_via["x_mm"])
        r_via = pad_diameter(left_via) / 2.0
        pad_size = max(w + INLET_PAD_OVERHANG_MM, 0.8)
        x_wide_end = x_via - r_via - INLET_GAP_MM - w / 2.0
        x_pad = x_wide_end - max(INLET_WIDE_LENGTH_MM, 0.5 * pad_size + 0.2)
        leftmost_cu = min(x_pad - pad_size / 2.0, x_pad - w / 2.0)
        half_h = max(pad_size / 2.0, w / 2.0)
        left = min(left, leftmost_cu - cu_clear)
        top = min(top, y_inlet - half_h - cu_clear)
        bottom = max(bottom, y_inlet + half_h + cu_clear)
        inlet = {
            "width_mm": w,
            "y_mm": y_inlet,
            "x_via_mm": x_via,
            "x_wide_end_mm": x_wide_end,
            "x_pad_mm": x_pad,
            "pad_size_mm": pad_size,
        }

    board = pcbnew.BOARD()
    net = pcbnew.NETINFO_ITEM(board, spec.get("net", "VIA_GROUP"))
    board.Add(net)

    # --- research-only silkscreen label; outline is enlarged to fit it ---
    label_wrapped = _wrap_label(spec.get("label", DEFAULT_LABEL))
    txt = pcbnew.PCB_TEXT(board)
    txt.SetText(label_wrapped)
    txt.SetLayer(pcbnew.F_SilkS)
    txt.SetTextSize(vec(TEXT_HEIGHT_MM, TEXT_HEIGHT_MM))
    txt.SetTextThickness(pcbnew.FromMM(TEXT_THICKNESS_MM))
    txt.SetPosition(vec(0.0, 0.0))
    board.Add(txt)
    tbb = txt.GetBoundingBox()
    tw = pcbnew.ToMM(tbb.GetWidth())
    th = pcbnew.ToMM(tbb.GetHeight())
    needed_w = tw + 2.0 * SILK_MARGIN_MM
    if (right - left) < needed_w:
        right = left + needed_w
    base_top = top
    band_h = th + 2.0 * SILK_MARGIN_MM
    text_cx = 0.5 * (left + right)
    text_cy = base_top - 0.5 * band_h
    top = base_top - band_h
    txt.SetPosition(vec(text_cx, text_cy))
    tbb2 = txt.GetBoundingBox()
    tol = 1e-3
    if (
        pcbnew.ToMM(tbb2.GetLeft()) < left + SILK_MARGIN_MM - tol
        or pcbnew.ToMM(tbb2.GetRight()) > right - SILK_MARGIN_MM + tol
        or pcbnew.ToMM(tbb2.GetTop()) < top + SILK_MARGIN_MM - tol
        or pcbnew.ToMM(tbb2.GetBottom()) > base_top - SILK_MARGIN_MM + tol
    ):
        print("PMDOS_KICAD_ERROR=silkscreen label does not fit inside the reserved band")
        return 4

    # --- board outline ---
    corners = [(left, top), (right, top), (right, bottom), (left, bottom)]
    for i in range(len(corners)):
        x1, y1 = corners[i]
        x2, y2 = corners[(i + 1) % len(corners)]
        seg = pcbnew.PCB_SHAPE(board)
        seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
        seg.SetStart(vec(x1, y1))
        seg.SetEnd(vec(x2, y2))
        seg.SetLayer(pcbnew.Edge_Cuts)
        seg.SetWidth(pcbnew.FromMM(0.05))
        board.Add(seg)

    # --- vias ---
    for v in via_specs:
        via = pcbnew.PCB_VIA(board)
        via.SetPosition(vec(v["x_mm"], v["y_mm"]))
        via.SetDrill(pcbnew.FromMM(float(v["finished_diameter_mm"])))
        via.SetWidth(pcbnew.FromMM(pad_diameter(v)))
        via.SetNet(net)
        board.Add(via)

    # --- copper routing: F.Cu rows, B.Cu columns (plus fallbacks) ---
    f_edges = _complete_layer_edges(via_specs, _chain_edges(via_specs, "y_mm", "x_mm"))
    b_edges = _complete_layer_edges(via_specs, _chain_edges(via_specs, "x_mm", "y_mm"))
    f_edges = _connect_components(via_specs, f_edges, b_edges)

    def add_track(x1: float, y1: float, x2: float, y2: float, width_mm: float, layer: int) -> None:
        tr = pcbnew.PCB_TRACK(board)
        tr.SetStart(vec(x1, y1))
        tr.SetEnd(vec(x2, y2))
        tr.SetWidth(pcbnew.FromMM(width_mm))
        tr.SetLayer(layer)
        tr.SetNet(net)
        board.Add(tr)

    for a, b in f_edges:
        add_track(
            via_specs[a]["x_mm"], via_specs[a]["y_mm"],
            via_specs[b]["x_mm"], via_specs[b]["y_mm"],
            TRACK_WIDTH_MM, pcbnew.F_Cu,
        )
    for a, b in b_edges:
        add_track(
            via_specs[a]["x_mm"], via_specs[a]["y_mm"],
            via_specs[b]["x_mm"], via_specs[b]["y_mm"],
            TRACK_WIDTH_MM, pcbnew.B_Cu,
        )

    expected_tracks = len(f_edges) + len(b_edges)
    expected_pads = 0
    if inlet is not None:
        y_in = inlet["y_mm"]
        x_pad = inlet["x_pad_mm"]
        # narrow neck from the terminal pad centre to the via centre
        add_track(x_pad, y_in, inlet["x_via_mm"], y_in, TRACK_WIDTH_MM, pcbnew.F_Cu)
        # wide feed whose right end cap stops short of the first via pad
        add_track(x_pad, y_in, inlet["x_wide_end_mm"], y_in, inlet["width_mm"], pcbnew.F_Cu)
        expected_tracks += 2
        fp = pcbnew.FOOTPRINT(board)
        fp.SetReference("J1")
        fp.SetValue("INLET")
        fp.SetPosition(vec(x_pad, y_in))
        fp.Reference().SetVisible(False)
        fp.Value().SetVisible(False)
        pad = pcbnew.PAD(fp)
        fp.Add(pad)
        pad.SetNumber("1")
        pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        pad.SetShape(pcbnew.PAD_SHAPE_RECT)
        pad.SetSize(vec(inlet["pad_size_mm"], inlet["pad_size_mm"]))
        lset = pcbnew.LSET()
        lset.AddLayer(pcbnew.F_Cu)
        pad.SetLayerSet(lset)
        pad.SetPosition(vec(x_pad, y_in))
        pad.SetNet(net)
        board.Add(fp)
        expected_pads = 1

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    ok = pcbnew.SaveBoard(out_path, board)
    if not ok:
        print("pcbnew.SaveBoard returned False")
        return 1

    # --- read back the saved file and verify what is actually on disk ---
    reloaded = pcbnew.LoadBoard(out_path)
    vias = [t for t in reloaded.GetTracks() if t.GetClass() == "PCB_VIA"]
    tracks = [t for t in reloaded.GetTracks() if t.GetClass() == "PCB_TRACK"]
    pads = [p for fp in reloaded.GetFootprints() for p in fp.Pads()]
    silk_texts = [
        d for d in reloaded.GetDrawings()
        if isinstance(d, pcbnew.PCB_TEXT) and d.GetLayer() == pcbnew.F_SilkS
    ]
    if len(vias) != len(via_specs) or len(tracks) != expected_tracks or len(pads) != expected_pads or len(silk_texts) != 1:
        print(
            "PMDOS_KICAD_ERROR=readback mismatch "
            f"vias={len(vias)}/{len(via_specs)} tracks={len(tracks)}/{expected_tracks} "
            f"pads={len(pads)}/{expected_pads} silk_texts={len(silk_texts)}/1"
        )
        return 5

    info = {
        "pcbnew_version": pcbnew.Version(),
        "output": out_path,
        "saved": True,
        "reloaded_via_count": len(vias),
        "reloaded_track_count": len(tracks),
        "reloaded_pad_count": len(pads),
        "reloaded_silk_text_count": len(silk_texts),
        "net_count": reloaded.GetNetCount(),
        "annotation": label_wrapped,
        "net": spec.get("net", "VIA_GROUP"),
        "board_outline_bbox_mm": [round(left, 4), round(top, 4), round(right, 4), round(bottom, 4)],
        "text_height_mm": TEXT_HEIGHT_MM,
        "text_thickness_mm": TEXT_THICKNESS_MM,
        "copper_layers_connected": ["F.Cu", "B.Cu"],
        "inlet": None if inlet is None else {
            "width_mm": inlet["width_mm"],
            "pad_size_mm": inlet["pad_size_mm"],
            "connected_via_mm": [round(inlet["x_via_mm"], 4), round(inlet["y_mm"], 4)],
        },
        "research_only": True,
    }
    print("PMDOS_KICAD_RESULT=" + json.dumps(info, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
