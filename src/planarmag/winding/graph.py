"""Winding connectivity / polarity / short-circuit checker.

Checks are based on the actual connection graph (layer, via, interconnect edges),
not on names such as "PSPS".  The checker covers:

* open circuits / floating layers,
* cross-winding and primary-secondary short circuits,
* closed loops with non-zero net ampere-turns (shorted turns),
* unequal parallel branches (turns/polarity mismatch),
* terminal-to-terminal turns mismatch and polarity reversal.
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


def _alternate_path_signed_turns(
    edges: list[ConnectionEdge], start: str, end: str, forbidden_edge: str
) -> int | None:
    """BFS shortest alternate path start->end without forbidden_edge; signed turn sum."""
    if start == end:
        return 0
    adj: dict[str, list[tuple[str, ConnectionEdge]]] = defaultdict(list)
    for e in edges:
        if e.edge_id == forbidden_edge or e.kind == "terminal":
            continue
        adj[e.start_node].append((e.end_node, e))
        adj[e.end_node].append((e.start_node, e))
    q: deque[tuple[str, int]] = deque([(start, 0)])
    seen = {start}
    while q:
        u, turns = q.popleft()
        for v, e in adj[u]:
            if v in seen:
                continue
            nt = turns + _traverse_delta(e, u, v)
            if v == end:
                return nt
            seen.add(v)
            q.append((v, nt))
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
        if e.kind == "layer":
            if not e.layer_id:
                findings.append(CheckFinding("MISSING_LAYER_REF", "ERROR", f"layer edge {e.edge_id} has no layer_id", edges=[e.edge_id]))
            else:
                layer_edges[e.layer_id].append(e)
            if e.turns < 0:
                findings.append(CheckFinding("INVALID_TURNS", "ERROR", f"edge {e.edge_id} has negative turns", edges=[e.edge_id]))

    layer_by_id: dict[str, tuple[WindingSpec, Any]] = {}
    for w in graph.windings:
        for layer in w.layers:
            if layer.layer_id in layer_by_id:
                findings.append(
                    CheckFinding("DUPLICATE_LAYER", "ERROR", f"duplicate layer id {layer.layer_id}", layers=[layer.layer_id])
                )
            layer_by_id[layer.layer_id] = (w, layer)
            les = layer_edges.get(layer.layer_id, [])
            if not les:
                findings.append(
                    CheckFinding(
                        "MISSING_LAYER_EDGE",
                        "ERROR",
                        f"layer {layer.layer_id} of winding {w.winding_id} has no edge in connection graph",
                        layers=[layer.layer_id],
                    )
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
                CheckFinding(
                    "UNKNOWN_LAYER",
                    "ERROR",
                    f"layer edge(s) reference layer {lid!r} not declared in any winding",
                    edges=[x.edge_id for x in les],
                    layers=[lid],
                )
            )

    # ---- Build connected components over all physical edges --------------------
    uf = _UnionFind()
    for n in node_ids:
        uf.add(n)
    for e in edges:
        if e.start_node in node_ids and e.end_node in node_ids:
            uf.add(e.start_node)
            uf.add(e.end_node)
            if e.kind != "terminal":
                uf.union(e.start_node, e.end_node)

    comp_nodes: dict[str, set[str]] = defaultdict(set)
    for n in node_ids:
        comp_nodes[uf.find(n)].add(n)
    comp_edges: dict[str, list[ConnectionEdge]] = defaultdict(list)
    for e in edges:
        if e.start_node in node_ids and e.end_node in node_ids:
            comp_edges[uf.find(e.start_node)].append(e)

    winding_by_id = {w.winding_id: w for w in graph.windings}
    layer_winding = {lid: w.winding_id for lid, (w, _) in layer_by_id.items()}

    components_report: list[dict[str, Any]] = []
    for root, elist in comp_edges.items():
        ws: set[str] = set()
        for e in elist:
            if e.kind == "layer" and e.layer_id in layer_winding:
                ws.add(layer_winding[e.layer_id])
            elif e.winding_id:
                ws.add(e.winding_id)
            if e.winding_id and e.layer_id in layer_winding and e.winding_id != layer_winding[e.layer_id]:
                # layer edge labelled with a different winding than its declaration
                ws.add(e.winding_id)
        comp_id = f"C-{root}"
        components_report.append({"component_id": comp_id, "nodes": sorted(comp_nodes[root]), "windings": sorted(ws)})
        if len(ws) > 1:
            sides = {winding_by_id[x].side for x in ws if x in winding_by_id}
            if "primary" in sides and "secondary" in sides:
                code = "PRIMARY_SECONDARY_SHORT"
                msg = f"primary and secondary windings share a conductive component: {sorted(ws)}"
            else:
                code = "CROSS_WINDING_SHORT"
                msg = f"different windings share a conductive component: {sorted(ws)}"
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
        elif len(ws) == 1:
            wid = next(iter(ws))
            w = winding_by_id.get(wid)
            if w is None:
                findings.append(CheckFinding("UNKNOWN_WINDING", "ERROR", f"edges reference unknown winding {wid!r}", edges=[e.edge_id for e in elist]))
                continue
            declared_layers = {lay.layer_id for lay in w.layers}
            present_layers = {e.layer_id for e in elist if e.kind == "layer" and e.layer_id}
            missing = sorted(declared_layers - present_layers)
            if missing:
                findings.append(
                    CheckFinding(
                        "OPEN_CIRCUIT",
                        "ERROR",
                        f"winding {wid} has layers not conductively joined to the winding component: {missing}",
                        edges=[e.edge_id for e in elist],
                        layers=missing,
                    )
                )

    # ---- Per-winding checks -----------------------------------------------------
    summary: dict[str, dict[str, Any]] = {}
    for w in graph.windings:
        w_layers = {lay.layer_id for lay in w.layers}
        w_layer_edges = [e for e in edges if e.kind == "layer" and e.layer_id in w_layers]
        w_edge_ids = {e.edge_id for e in w_layer_edges}
        # component(s) touched by this winding's declared layers
        roots = {uf.find(e.start_node) for e in w_layer_edges} | {uf.find(e.end_node) for e in w_layer_edges}
        roots.discard(None)
        primary_root = uf.find(w_layer_edges[0].start_node) if w_layer_edges else None
        if len(roots) > 1 or (primary_root is not None and any(uf.find(n) != primary_root for n in ([w.terminal_a, w.terminal_b] if w.terminal_a and w.terminal_b else []))):
            findings.append(
                CheckFinding(
                    "OPEN_CIRCUIT",
                    "ERROR",
                    f"winding {w.winding_id} is split into multiple conductive components",
                    layers=sorted(w_layers),
                )
            )
        component_edges = comp_edges.get(primary_root, []) if primary_root else []

        # terminal checks & expected turns
        terminals_ok = True
        for label, term in (("terminal_a", w.terminal_a), ("terminal_b", w.terminal_b)):
            if term is not None:
                if term not in node_ids:
                    findings.append(CheckFinding("MISSING_TERMINAL", "ERROR", f"winding {w.winding_id} {label}={term!r} not in nodes"))
                    terminals_ok = False
                elif primary_root is not None and uf.find(term) != primary_root:
                    findings.append(
                        CheckFinding(
                            "OPEN_CIRCUIT",
                            "ERROR",
                            f"winding {w.winding_id} {label}={term!r} is not connected to its layers",
                            nodes=[term],
                            layers=sorted(w_layers),
                        )
                    )
                    terminals_ok = False
        path_turns: int | None = None
        alt_paths: list[int] = []
        if w.terminal_a and w.terminal_b and terminals_ok and w.terminal_a in node_ids and w.terminal_b in node_ids:
            if uf.find(w.terminal_a) == uf.find(w.terminal_b):
                # BFS signed turns on the component's edges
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
                if path_turns is not None and (w.expected_turns is not None or w.expected_polarity != 1):
                    expected = (w.expected_turns if w.expected_turns is not None else abs(path_turns)) * w.expected_polarity
                    if abs(path_turns) != abs(expected):
                        findings.append(
                            CheckFinding(
                                "TURNS_MISMATCH",
                                "ERROR",
                                f"winding {w.winding_id}: terminal-to-terminal turns {path_turns}, expected {expected}",
                                layers=sorted(w_layers),
                                nodes=[w.terminal_a, w.terminal_b],
                            )
                        )
                    elif (path_turns > 0) != (expected > 0):
                        findings.append(
                            CheckFinding(
                                "POLARITY_REVERSED",
                                "ERROR",
                                f"winding {w.winding_id}: terminal-to-terminal signed turns {path_turns}, expected {expected} "
                                f"(winding direction / polarity reversed)",
                                layers=sorted(w_layers),
                                nodes=[w.terminal_a, w.terminal_b],
                            )
                        )
                elif path_turns is None:
                    findings.append(
                        CheckFinding(
                            "OPEN_CIRCUIT",
                            "ERROR",
                            f"winding {w.winding_id}: no conductive path between terminal_a and terminal_b",
                            layers=sorted(w_layers),
                        )
                    )

        # cycle / parallel checks: for each layer or interconnect edge, find alternate path
        checked_pairs: set[tuple[str, str]] = set()
        for e in component_edges:
            if e.kind == "terminal":
                continue
            alt = _alternate_path_signed_turns(component_edges, e.start_node, e.end_node, e.edge_id)
            if alt is None:
                continue
            own = _edge_signed_turns(e)
            if alt == own:
                continue
            # avoid duplicate findings for the same alternate loop
            key = (e.start_node, e.end_node) if e.start_node <= e.end_node else (e.end_node, e.start_node)
            # Classification: both paths contain turns and differ -> parallel mismatch; else shorted loop.
            if own != 0 and alt != 0 and (abs(alt) != abs(own)):
                code = "PARALLEL_TURNS_MISMATCH"
                msg = (
                    f"unequal parallel paths between nodes {e.start_node!r} and {e.end_node!r}: "
                    f"edge {e.edge_id} has signed turns {own}, alternate path has {alt}"
                )
            else:
                code = "SHORTED_TURN"
                msg = (
                    f"closed conductive loop with non-zero net turns near edge {e.edge_id} "
                    f"({e.start_node!r}->{e.end_node!r}): edge turns {own}, alternate path turns {alt}"
                )
            if key in checked_pairs and code == "SHORTED_TURN":
                continue
            checked_pairs.add(key)
            findings.append(
                CheckFinding(
                    code,
                    "ERROR",
                    msg,
                    edges=[e.edge_id],
                    nodes=[e.start_node, e.end_node],
                    layers=sorted(w_layers),
                )
            )

        summary[w.winding_id] = {
            "side": w.side,
            "declared_layers": sorted(w_layers),
            "layer_count": len(w_layers),
            "terminal_a": w.terminal_a,
            "terminal_b": w.terminal_b,
            "terminal_path_signed_turns": path_turns,
            "expected_turns": w.expected_turns,
            "expected_polarity": w.expected_polarity,
            "connected": primary_root is not None and all((uf.find(term) == primary_root) for term in (w.terminal_a, w.terminal_b) if term),
        }

    # de-duplicate identical findings (code, edges, nodes, layers, message)
    unique: list[CheckFinding] = []
    seen_f: set[tuple[Any, ...]] = set()
    for f in findings:
        k = (f.code, tuple(f.edges), tuple(f.nodes), tuple(f.layers), f.message)
        if k not in seen_f:
            seen_f.add(k)
            unique.append(f)

    ok = not any(f.severity == "ERROR" for f in unique)
    return WindingCheckResult(ok=ok, findings=unique, winding_summary=summary, components=components_report)
