"""Winding connectivity / polarity / short-circuit checker.

Checks are based on the actual connection graph (layer, via, interconnect edges),
not on names such as "PSPS".  The checker covers:

* open circuits / floating or empty windings / missing terminals,
* cross-winding and primary-secondary short circuits (declared layer ownership),
* closed loops with non-zero net ampere-turns (shorted turns),
* balanced or unbalanced parallel branches (turns/polarity mismatch),
* terminal-to-terminal turns mismatch and polarity reversal,
* interconnects mislabelled with another winding id (label conflict, not a short by itself),
* invalid edge fields (layer turns <= 0, non-layer turns != 0, polarity not +/-1).
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

from planarmag.core.models import ConnectionEdge, ConnectionGraph, WindingSpec


@dataclass
class CheckFinding:
    code: str
    severity: str  # ERROR | WARNING
    message: str
    edges: list[str] = field(default_factory=list)
    nodes: list[str] = field(default_factory=list)
    layers: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "edges": self.edges,
            "nodes": self.nodes,
            "layers": self.layers,
        }


@dataclass
class WindingCheckResult:
    ok: bool
    findings: list[CheckFinding]
    winding_summary: dict[str, dict[str, Any]] = field(default_factory=dict)
    components: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "findings": [f.as_dict() for f in self.findings],
            "winding_summary": self.winding_summary,
            "components": self.components,
        }


class _UnionFind:
    def __init__(self) -> None:
        self.p: dict[str, str] = {}

    def add(self, x: str) -> None:
        self.p.setdefault(x, x)

    def find(self, x: str) -> str:
        self.add(x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def _edge_signed_turns(edge: ConnectionEdge) -> int:
    if edge.kind == "layer":
        return int(edge.turns) * int(edge.polarity)
    return 0


def _traverse_delta(edge: ConnectionEdge, u: str, v: str) -> int:
    val = _edge_signed_turns(edge)
    if edge.start_node == u and edge.end_node == v:
        return val
    if edge.start_node == v and edge.end_node == u:
        return -val
    raise ValueError(f"edge {edge.edge_id} is not incident to {u}-{v}")


def _alternate_path(
    edges: list[ConnectionEdge], start: str, end: str, forbidden_edge: str
) -> tuple[int, list[str], list[str]] | None:
    """BFS shortest alternate path start->end without forbidden_edge.

    Returns (signed turns, edge_ids, node_ids) or None if no alternate path exists.
    """
    if start == end:
        return 0, [], [start]
    adj: dict[str, list[tuple[str, ConnectionEdge]]] = defaultdict(list)
    for e in edges:
        if e.edge_id == forbidden_edge or e.kind == "terminal":
            continue
        adj[e.start_node].append((e.end_node, e))
        adj[e.end_node].append((e.start_node, e))
    q: deque[tuple[str, int, list[str], list[str]]] = deque([(start, 0, [], [start])])
    seen = {start}
    while q:
        u, turns, eids, nids = q.popleft()
        for v, e in adj[u]:
            if v in seen:
                continue
            nt = turns + _traverse_delta(e, u, v)
            if v == end:
                return nt, eids + [e.edge_id], nids + [v]
            seen.add(v)
            q.append((v, nt, eids + [e.edge_id], nids + [v]))
    return None


def check_winding_graph(graph: ConnectionGraph) -> WindingCheckResult:
    findings: list[CheckFinding] = []
    node_ids = {n.node_id for n in graph.nodes}
    edges = list(graph.edges)
    layer_edges: dict[str, list[ConnectionEdge]] = defaultdict(list)

    # ---- Structural validation -------------------------------------------------
    seen_edge_ids: set[str] = set()
    for e in edges:
        if e.edge_id in seen_edge_ids:
            findings.append(CheckFinding("DUPLICATE_EDGE", "ERROR", f"duplicate edge id {e.edge_id}", edges=[e.edge_id]))
        seen_edge_ids.add(e.edge_id)
        if e.start_node not in node_ids or e.end_node not in node_ids:
            findings.append(
                CheckFinding(
                    "UNKNOWN_NODE",
                    "ERROR",
                    f"edge {e.edge_id} references unknown node(s) {e.start_node!r}, {e.end_node!r}",
                    edges=[e.edge_id],
                    nodes=[e.start_node, e.end_node],
                )
            )
        if e.polarity not in (-1, 1):
            findings.append(CheckFinding("INVALID_POLARITY", "ERROR", f"edge {e.edge_id} polarity must be +1 or -1, got {e.polarity}", edges=[e.edge_id]))
        if e.kind == "layer":
            if not e.layer_id:
                findings.append(CheckFinding("MISSING_LAYER_REF", "ERROR", f"layer edge {e.edge_id} has no layer_id", edges=[e.edge_id]))
            else:
                layer_edges[e.layer_id].append(e)
            if e.turns < 1:
                findings.append(CheckFinding("INVALID_TURNS", "ERROR", f"layer edge {e.edge_id} must have turns >= 1, got {e.turns}", edges=[e.edge_id]))
        elif e.turns != 0:
            findings.append(CheckFinding("INVALID_TURNS", "ERROR", f"non-layer edge {e.edge_id} ({e.kind}) must have turns=0, got {e.turns}", edges=[e.edge_id]))

    layer_by_id: dict[str, tuple[WindingSpec, Any]] = {}
    for w in graph.windings:
        for layer in w.layers:
            if layer.polarity not in (-1, 1):
                findings.append(CheckFinding("INVALID_POLARITY", "ERROR", f"layer {layer.layer_id} polarity must be +1 or -1, got {layer.polarity}", layers=[layer.layer_id]))
            if layer.layer_id in layer_by_id:
                findings.append(CheckFinding("DUPLICATE_LAYER", "ERROR", f"duplicate layer id {layer.layer_id}", layers=[layer.layer_id]))
            layer_by_id[layer.layer_id] = (w, layer)
            les = layer_edges.get(layer.layer_id, [])
            if not les:
                findings.append(
                    CheckFinding("MISSING_LAYER_EDGE", "ERROR", f"layer {layer.layer_id} of winding {w.winding_id} has no edge in connection graph", layers=[layer.layer_id])
                )
            if len(les) > 1:
                findings.append(
                    CheckFinding(
                        "MULTIPLE_LAYER_EDGES",
                        "ERROR",
                        f"layer {layer.layer_id} is represented by more than one graph edge",
                        edges=[x.edge_id for x in les],
                        layers=[layer.layer_id],
                    )
                )
    for lid, les in layer_edges.items():
        if lid not in layer_by_id:
            findings.append(
                CheckFinding("UNKNOWN_LAYER", "ERROR", f"layer edge(s) reference layer {lid!r} not declared in any winding", edges=[x.edge_id for x in les], layers=[lid])
            )
        for e in les:
            if e.layer_id in layer_by_id and e.winding_id is not None:
                declared_w = layer_by_id[e.layer_id][0].winding_id
                if e.winding_id != declared_w:
                    findings.append(
                        CheckFinding(
                            "WINDING_LABEL_MISMATCH",
                            "ERROR",
                            f"layer edge {e.edge_id} is labelled winding {e.winding_id!r} but layer {e.layer_id} belongs to {declared_w!r}",
                            edges=[e.edge_id],
                            layers=[e.layer_id],
                        )
                    )

    # ---- Build connected components over physical edges ------------------------
    uf = _UnionFind()
    for n in node_ids:
        uf.add(n)
    for e in edges:
        if e.start_node in node_ids and e.end_node in node_ids and e.kind != "terminal":
            uf.add(e.start_node)
            uf.add(e.end_node)
            uf.union(e.start_node, e.end_node)

    comp_nodes: dict[str, set[str]] = defaultdict(set)
    for n in node_ids:
        comp_nodes[uf.find(n)].add(n)
    comp_edges: dict[str, list[ConnectionEdge]] = defaultdict(list)
    for e in edges:
        if e.start_node in node_ids and e.end_node in node_ids and e.kind != "terminal":
            comp_edges[uf.find(e.start_node)].append(e)

    winding_by_id = {w.winding_id: w for w in graph.windings}
    layer_winding = {lid: w.winding_id for lid, (w, _) in layer_by_id.items()}

    components_report: list[dict[str, Any]] = []
    for root, elist in comp_edges.items():
        ws_layers: set[str] = set()
        ws_labels: set[str] = set()
        for e in elist:
            if e.winding_id:
                ws_labels.add(e.winding_id)
            if e.kind == "layer" and e.layer_id in layer_winding:
                ws_layers.add(layer_winding[e.layer_id])
        comp_id = f"C-{root}"
        components_report.append({"component_id": comp_id, "nodes": sorted(comp_nodes[root]), "windings_by_declared_layers": sorted(ws_layers), "edge_winding_labels": sorted(ws_labels)})
        if len(ws_layers) > 1:
            sides = {winding_by_id[x].side for x in ws_layers if x in winding_by_id}
            if "primary" in sides and "secondary" in sides:
                code = "PRIMARY_SECONDARY_SHORT"
                msg = f"primary and secondary windings share a conductive component: {sorted(ws_layers)}"
            else:
                code = "CROSS_WINDING_SHORT"
                msg = f"different windings share a conductive component: {sorted(ws_layers)}"
            findings.append(
                CheckFinding(
                    code,
                    "ERROR",
                    msg,
                    edges=[e.edge_id for e in elist],
                    nodes=sorted(comp_nodes[root]),
                    layers=sorted({e.layer_id for e in elist if e.layer_id}),
                )
            )
        elif len(ws_layers) == 1:
            wid = next(iter(ws_layers))
            w = winding_by_id.get(wid)
            if w is None:
                findings.append(CheckFinding("UNKNOWN_WINDING", "ERROR", f"edges reference unknown winding {wid!r}", edges=[e.edge_id for e in elist]))
                continue
            declared_layers = {lay.layer_id for lay in w.layers}
            present_layers = {e.layer_id for e in elist if e.kind == "layer" and e.layer_id}
            missing = sorted(declared_layers - present_layers)
            if missing:
                findings.append(
                    CheckFinding("OPEN_CIRCUIT", "ERROR", f"winding {wid} has layers not conductively joined to the winding component: {missing}", edges=[e.edge_id for e in elist], layers=missing)
                )
            for e in elist:
                if e.kind != "layer" and e.winding_id and e.winding_id != wid:
                    findings.append(
                        CheckFinding(
                            "WINDING_LABEL_MISMATCH",
                            "WARNING",
                            f"{e.kind} edge {e.edge_id} is labelled {e.winding_id!r} but conductively belongs to component of {wid!r}; electrical ownership follows declared layers",
                            edges=[e.edge_id],
                            nodes=[e.start_node, e.end_node],
                        )
                    )
        elif not ws_layers and any(e.kind in ("via", "interconnect") for e in elist):
            findings.append(
                CheckFinding(
                    "DANGLING_INTERCONNECT",
                    "WARNING",
                    "via/interconnect component has no declared winding layer attached",
                    edges=[e.edge_id for e in elist],
                    nodes=sorted(comp_nodes[root]),
                )
            )

    # ---- Per-winding checks -----------------------------------------------------
    summary: dict[str, dict[str, Any]] = {}
    seen_cycles: set[frozenset[str]] = set()
    edge_by_id = {e.edge_id: e for e in edges}
    for w in graph.windings:
        if not w.layers:
            findings.append(CheckFinding("EMPTY_WINDING", "ERROR", f"winding {w.winding_id} declares no layers", nodes=[x for x in (w.terminal_a, w.terminal_b) if x]))
            summary[w.winding_id] = {
                "side": w.side,
                "declared_layers": [],
                "layer_count": 0,
                "terminal_a": w.terminal_a,
                "terminal_b": w.terminal_b,
                "terminal_path_signed_turns": None,
                "expected_turns": w.expected_turns,
                "expected_polarity": w.expected_polarity,
                "connected": False,
            }
            continue
        w_layers = {lay.layer_id for lay in w.layers}
        w_layer_edges = [e for e in edges if e.kind == "layer" and e.layer_id in w_layers]
        roots = {uf.find(e.start_node) for e in w_layer_edges} | {uf.find(e.end_node) for e in w_layer_edges}
        roots.discard(None)
        primary_root = uf.find(w_layer_edges[0].start_node) if w_layer_edges else None
        if len(roots) > 1:
            findings.append(CheckFinding("OPEN_CIRCUIT", "ERROR", f"winding {w.winding_id} is split into multiple conductive components", layers=sorted(w_layers)))
        component_edges = comp_edges.get(primary_root, []) if primary_root else []
        deg: dict[str, int] = defaultdict(int)
        for e in component_edges:
            if e.kind == "terminal":
                continue
            deg[e.start_node] += 1
            deg[e.end_node] += 1

        # terminal validation is mandatory
        terminals_ok = True
        for label, term in (("terminal_a", w.terminal_a), ("terminal_b", w.terminal_b)):
            if term is None:
                findings.append(CheckFinding("MISSING_TERMINAL", "ERROR", f"winding {w.winding_id} has no {label} declared"))
                terminals_ok = False
            elif term not in node_ids:
                findings.append(CheckFinding("MISSING_TERMINAL", "ERROR", f"winding {w.winding_id} {label}={term!r} not in nodes", nodes=[term]))
                terminals_ok = False
            elif primary_root is not None and uf.find(term) != primary_root:
                findings.append(
                    CheckFinding("OPEN_CIRCUIT", "ERROR", f"winding {w.winding_id} {label}={term!r} is not connected to its layers", nodes=[term], layers=sorted(w_layers))
                )
                terminals_ok = False
        if w.terminal_a is not None and w.terminal_a == w.terminal_b:
            findings.append(CheckFinding("MISSING_TERMINAL", "ERROR", f"winding {w.winding_id} terminal_a and terminal_b are the same node", nodes=[w.terminal_a]))
            terminals_ok = False

        path_turns: int | None = None
        if terminals_ok and w.terminal_a in node_ids and w.terminal_b in node_ids:
            # shortest path BFS from terminal_a to terminal_b
            adj: dict[str, list[tuple[str, ConnectionEdge]]] = defaultdict(list)
            for e in component_edges:
                if e.kind == "terminal":
                    continue
                adj[e.start_node].append((e.end_node, e))
                adj[e.end_node].append((e.start_node, e))
            q: deque[tuple[str, int]] = deque([(w.terminal_a, 0)])
            seen = {w.terminal_a}
            while q:
                u, turns = q.popleft()
                if u == w.terminal_b:
                    path_turns = turns
                    break
                for v, e in adj[u]:
                    if v in seen:
                        continue
                    seen.add(v)
                    q.append((v, turns + _traverse_delta(e, u, v)))
            if path_turns is None:
                findings.append(CheckFinding("OPEN_CIRCUIT", "ERROR", f"winding {w.winding_id}: no conductive path between terminal_a and terminal_b", layers=sorted(w_layers)))
            else:
                if w.expected_turns is not None and abs(path_turns) != abs(w.expected_turns):
                    findings.append(
                        CheckFinding("TURNS_MISMATCH", "ERROR", f"winding {w.winding_id}: terminal-to-terminal turns {path_turns}, expected {w.expected_turns}", layers=sorted(w_layers), nodes=[w.terminal_a, w.terminal_b])
                    )
                expected_sign = 1 if w.expected_polarity >= 0 else -1
                if path_turns != 0 and (path_turns > 0) != (expected_sign > 0):
                    findings.append(
                        CheckFinding(
                            "POLARITY_REVERSED",
                            "ERROR",
                            f"winding {w.winding_id}: terminal-to-terminal signed turns {path_turns}, expected polarity {expected_sign} (winding direction / polarity reversed)",
                            layers=sorted(w_layers),
                            nodes=[w.terminal_a, w.terminal_b],
                        )
                    )

        # cycle / parallel checks
        for e in component_edges:
            if e.kind == "terminal":
                continue
            alt = _alternate_path(component_edges, e.start_node, e.end_node, e.edge_id)
            if alt is None:
                continue
            alt_turns, alt_edges, alt_nodes = alt
            own = _edge_signed_turns(e)
            if alt_turns == own:
                continue  # balanced parallel path or zero-net loop
            cycle_key = frozenset({e.edge_id, *alt_edges})
            if cycle_key in seen_cycles:
                continue
            seen_cycles.add(cycle_key)
            cycle_nodes = set(alt_nodes) | {e.start_node, e.end_node}
            is_junction_split = deg[e.start_node] > 2 or deg[e.end_node] > 2
            is_two_node_parallel = len(cycle_nodes) == 2
            contains_interconnect = any(edge_by_id[x].kind != "layer" for x in cycle_key if x in edge_by_id)
            if contains_interconnect:
                # A zero-turn via/interconnect closing a non-zero-turn loop is a
                # shorted turn/bypass by construction; do not mislabel it as a
                # polarity/turn mismatch of an intentional parallel branch.
                code = "SHORTED_TURN"
                msg = f"closed conductive loop with non-zero net turns including an interconnect near edge {e.edge_id}: edge turns {own}, alternate path turns {alt_turns}"
            elif own != 0 and alt_turns != 0 and own == -alt_turns:
                code = "PARALLEL_POLARITY_MISMATCH"
                msg = f"parallel paths between {e.start_node!r} and {e.end_node!r} have opposite polarity (signed turns {own} vs {alt_turns})"
            elif own != 0 and alt_turns != 0 and abs(own) != abs(alt_turns) and (is_junction_split or is_two_node_parallel):
                # Unequal parallel branches only when there are split/join junctions
                # (or two-node parallel edges).  A simple 3+ node ring is a shorted turn.
                code = "PARALLEL_TURNS_MISMATCH"
                msg = f"unequal parallel paths between {e.start_node!r} and {e.end_node!r}: signed turns {own} vs {alt_turns}"
            else:
                code = "SHORTED_TURN"
                msg = f"closed conductive loop with non-zero net turns near edge {e.edge_id} ({e.start_node!r}->{e.end_node!r}): edge turns {own}, alternate path turns {alt_turns}"
            findings.append(CheckFinding(code, "ERROR", msg, edges=sorted(cycle_key), nodes=sorted(cycle_nodes), layers=sorted(w_layers)))

        summary[w.winding_id] = {
            "side": w.side,
            "declared_layers": sorted(w_layers),
            "layer_count": len(w_layers),
            "terminal_a": w.terminal_a,
            "terminal_b": w.terminal_b,
            "terminal_path_signed_turns": path_turns,
            "expected_turns": w.expected_turns,
            "expected_polarity": w.expected_polarity,
            "connected": bool(primary_root is not None and terminals_ok and len(roots) == 1),
        }

    # de-duplicate identical findings
    unique: list[CheckFinding] = []
    seen_f: set[tuple[Any, ...]] = set()
    for f in findings:
        k = (f.code, f.severity, tuple(f.edges), tuple(f.nodes), tuple(f.layers), f.message)
        if k not in seen_f:
            seen_f.add(k)
            unique.append(f)
    ok = not any(f.severity == "ERROR" for f in unique)
    return WindingCheckResult(ok=ok, findings=unique, winding_summary=summary, components=components_report)
