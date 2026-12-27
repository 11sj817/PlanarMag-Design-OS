"""Winding connectivity graph checker tests."""

from __future__ import annotations

import unittest

from planarmag.core.models import (
    ConnectionEdge,
    ConnectionGraph,
    ConnectionNode,
    LayerSpec,
    Provenance,
    SourceKind,
    ValidationStatus,
    WindingSpec,
)
from planarmag.winding.graph import check_winding_graph

PROV = Provenance(source_kind=SourceKind.THEORY, source_ref="unit-test", validation_status=ValidationStatus.VALIDATED_INTERNAL)


def _layer(lid: str, wid: str, side: str = "primary") -> LayerSpec:
    return LayerSpec(layer_id=lid, order_index=0, winding_id=wid, side=side)


def _node(nid: str) -> ConnectionNode:
    return ConnectionNode(node_id=nid, label=nid)


def _edge(eid: str, a: str, b: str, wid: str | None = None, lid: str | None = None, turns: int = 1, polarity: int = 1, kind: str = "layer") -> ConnectionEdge:
    return ConnectionEdge(edge_id=eid, kind=kind, start_node=a, end_node=b, winding_id=wid, layer_id=lid, turns=turns, polarity=polarity)


def _series_primary(turns: int = 4, polarity: int = 1) -> tuple[WindingSpec, list[ConnectionNode], list[ConnectionEdge]]:
    layers = [_layer(f"P{i}", "W1") for i in range(1, turns + 1)]
    w = WindingSpec(winding_id="W1", name="Primary", side="primary", expected_turns=turns, expected_polarity=1, terminal_a="A", terminal_b="B", layers=layers, provenance=PROV)
    nodes = [_node("A")] + [_node(f"N{i}") for i in range(1, turns)] + [_node("B")]
    edges = []
    for i in range(turns):
        a = "A" if i == 0 else f"N{i}"
        b = "B" if i == turns - 1 else f"N{i + 1}"
        pol = polarity
        edges.append(_edge(f"E{i + 1}", a, b, "W1", f"P{i + 1}", 1, pol))
    return w, nodes, edges


def _secondary() -> tuple[WindingSpec, list[ConnectionNode], list[ConnectionEdge]]:
    w = WindingSpec(winding_id="W2", name="Secondary", side="secondary", expected_turns=1, expected_polarity=1, terminal_a="SA", terminal_b="SB", layers=[_layer("S1", "W2", "secondary")], provenance=PROV)
    return w, [_node("SA"), _node("SB")], [_edge("ES1", "SA", "SB", "W2", "S1", 1, 1)]


def _graph(windings, nodes, edges) -> ConnectionGraph:
    return ConnectionGraph(windings=windings, nodes=nodes, edges=edges, provenance=PROV)


def _codes(res) -> set[str]:
    return {f.code for f in res.findings}


class TestWindingGraph(unittest.TestCase):
    def test_valid_series_and_secondary(self):
        w1, n1, e1 = _series_primary(4)
        w2, n2, e2 = _secondary()
        res = check_winding_graph(_graph([w1, w2], n1 + n2, e1 + e2))
        self.assertTrue(res.ok, res.findings)
        self.assertEqual(res.winding_summary["W1"]["terminal_path_signed_turns"], 4)

    def test_polarity_reversed(self):
        w1, n1, e1 = _series_primary(4, polarity=-1)
        res = check_winding_graph(_graph([w1], n1, e1))
        self.assertFalse(res.ok)
        self.assertIn("POLARITY_REVERSED", _codes(res))
        self.assertEqual(res.winding_summary["W1"]["terminal_path_signed_turns"], -4)

    def test_turns_mismatch(self):
        w1, n1, e1 = _series_primary(4)
        w1.expected_turns = 5
        res = check_winding_graph(_graph([w1], n1, e1))
        self.assertIn("TURNS_MISMATCH", _codes(res))

    def test_open_circuit_missing_edge(self):
        w1, n1, e1 = _series_primary(4)
        res = check_winding_graph(_graph([w1], n1, e1[:-1]))
        self.assertFalse(res.ok)
        self.assertTrue({"OPEN_CIRCUIT", "MISSING_LAYER_EDGE"} & _codes(res))

    def test_split_open_circuit(self):
        w = WindingSpec(winding_id="W1", name="P", side="primary", expected_turns=2, terminal_a="A", terminal_b="B", layers=[_layer("P1", "W1"), _layer("P2", "W1")], provenance=PROV)
        nodes = [_node(x) for x in ["A", "B", "C", "D"]]
        edges = [_edge("E1", "A", "B", "W1", "P1"), _edge("E2", "C", "D", "W1", "P2")]
        res = check_winding_graph(_graph([w], nodes, edges))
        self.assertIn("OPEN_CIRCUIT", _codes(res))

    def test_shorted_turn_via_bypass(self):
        w1, n1, e1 = _series_primary(4)
        # interconnect bypassing two turns between N1 and N3 (zero turns)
        e_short = _edge("VSHORT", "N1", "N3", "W1", None, 0, 1, kind="interconnect")
        res = check_winding_graph(_graph([w1], n1, e1 + [e_short]))
        self.assertFalse(res.ok)
        self.assertIn("SHORTED_TURN", _codes(res))

    def test_parallel_equal_branches_valid(self):
        layers = [_layer("P1", "W1"), _layer("P2", "W1")]
        w = WindingSpec(winding_id="W1", name="P", side="primary", expected_turns=1, terminal_a="A", terminal_b="B", layers=layers, provenance=PROV)
        nodes = [_node("A"), _node("B")]
        edges = [_edge("E1", "A", "B", "W1", "P1", 1, 1), _edge("E2", "A", "B", "W1", "P2", 1, 1)]
        res = check_winding_graph(_graph([w], nodes, edges))
        self.assertTrue(res.ok, res.findings)

    def test_parallel_turns_mismatch(self):
        layers = [_layer("P1", "W1"), _layer("P2", "W1")]
        w = WindingSpec(winding_id="W1", name="P", side="primary", expected_turns=2, terminal_a="A", terminal_b="B", layers=layers, provenance=PROV)
        nodes = [_node("A"), _node("B")]
        edges = [_edge("E1", "A", "B", "W1", "P1", 2, 1), _edge("E2", "A", "B", "W1", "P2", 1, 1)]
        res = check_winding_graph(_graph([w], nodes, edges))
        self.assertFalse(res.ok)
        self.assertIn("PARALLEL_TURNS_MISMATCH", _codes(res))

    def test_primary_secondary_short(self):
        w1, n1, e1 = _series_primary(4)
        w2, n2, e2 = _secondary()
        short = _edge("X12", "N1", "SB", None, None, 0, 1, kind="via")
        res = check_winding_graph(_graph([w1, w2], n1 + n2, e1 + e2 + [short]))
        self.assertFalse(res.ok)
        self.assertIn("PRIMARY_SECONDARY_SHORT", _codes(res))

    def test_same_side_cross_winding_short(self):
        w1, n1, e1 = _series_primary(2)
        w2, n2, e2 = _secondary()
        w2.side = "primary"
        short = _edge("X", "N1", "SB", None, None, 0, 1, kind="via")
        res = check_winding_graph(_graph([w1, w2], n1 + n2, e1 + e2 + [short]))
        self.assertIn("CROSS_WINDING_SHORT", _codes(res))


    def test_empty_winding_rejected(self):
        w = WindingSpec(winding_id="W1", name="P", side="primary", expected_turns=4, terminal_a="A", terminal_b="B", layers=[], provenance=PROV)
        res = check_winding_graph(_graph([w], [_node("A"), _node("B")], []))
        self.assertFalse(res.ok)
        self.assertIn("EMPTY_WINDING", _codes(res))
        self.assertFalse(res.winding_summary["W1"]["connected"])

    def test_missing_terminals_rejected(self):
        w = WindingSpec(winding_id="W1", name="P", side="primary", expected_turns=2, layers=[_layer("P1", "W1"), _layer("P2", "W1")], provenance=PROV)
        nodes = [_node(x) for x in ["A", "B", "C"]]
        edges = [_edge("E1", "A", "B", "W1", "P1", 1, 1), _edge("E2", "B", "C", "W1", "P2", 1, 1)]
        res = check_winding_graph(_graph([w], nodes, edges))
        self.assertFalse(res.ok)
        self.assertIn("MISSING_TERMINAL", _codes(res))

    def test_default_expected_polarity_reversal_detected(self):
        w = WindingSpec(winding_id="W1", name="P", side="primary", expected_turns=None, expected_polarity=1, terminal_a="A", terminal_b="C", layers=[_layer("P1", "W1"), _layer("P2", "W1")], provenance=PROV)
        nodes = [_node(x) for x in ["A", "B", "C"]]
        edges = [_edge("E1", "A", "B", "W1", "P1", 1, -1), _edge("E2", "B", "C", "W1", "P2", 1, -1)]
        res = check_winding_graph(_graph([w], nodes, edges))
        self.assertFalse(res.ok)
        self.assertIn("POLARITY_REVERSED", _codes(res))

    def test_antiparallel_branch_reports_polarity_mismatch(self):
        w = WindingSpec(winding_id="W1", name="P", side="primary", expected_turns=1, terminal_a="A", terminal_b="B", layers=[_layer("P1", "W1"), _layer("P2", "W1")], provenance=PROV)
        nodes = [_node("A"), _node("B")]
        edges = [_edge("E1", "A", "B", "W1", "P1", 1, 1), _edge("E2", "A", "B", "W1", "P2", 1, -1)]
        res = check_winding_graph(_graph([w], nodes, edges))
        self.assertFalse(res.ok)
        self.assertIn("PARALLEL_POLARITY_MISMATCH", _codes(res))

    def test_three_layer_closed_ring_is_shorted_turn(self):
        layers = [_layer("P1", "W1"), _layer("P2", "W1"), _layer("P3", "W1")]
        w = WindingSpec(winding_id="W1", name="P", side="primary", expected_turns=1, terminal_a="A", terminal_b="B", layers=layers, provenance=PROV)
        nodes = [_node(x) for x in ["A", "B", "C"]]
        edges = [_edge("E1", "A", "B", "W1", "P1", 1, 1), _edge("E2", "B", "C", "W1", "P2", 1, 1), _edge("E3", "C", "A", "W1", "P3", 1, 1)]
        res = check_winding_graph(_graph([w], nodes, edges))
        self.assertFalse(res.ok)
        self.assertIn("SHORTED_TURN", _codes(res))
        self.assertNotIn("PARALLEL_TURNS_MISMATCH", _codes(res))

    def test_mislabelled_via_is_not_a_primary_secondary_short(self):
        w1 = WindingSpec(winding_id="W1", name="P", side="primary", expected_turns=2, terminal_a="A", terminal_b="B", layers=[_layer("P1", "W1"), _layer("P2", "W1")], provenance=PROV)
        w2 = WindingSpec(winding_id="W2", name="S", side="secondary", expected_turns=1, terminal_a="SA", terminal_b="SB", layers=[_layer("S1", "W2", "secondary")], provenance=PROV)
        nodes = [_node(x) for x in ["A", "X", "Y", "B", "SA", "SB"]]
        edges = [
            _edge("E1", "A", "X", "W1", "P1", 1, 1),
            _edge("VIA", "X", "Y", "W2", None, 0, 1, kind="via"),  # mislabelled via on primary path
            _edge("E2", "Y", "B", "W1", "P2", 1, 1),
            _edge("ES", "SA", "SB", "W2", "S1", 1, 1),
        ]
        res = check_winding_graph(_graph([w1, w2], nodes, edges))
        self.assertTrue(res.ok, res.findings)
        self.assertNotIn("PRIMARY_SECONDARY_SHORT", _codes(res))
        self.assertIn("WINDING_LABEL_MISMATCH", _codes(res))
        self.assertEqual(res.winding_summary["W1"]["terminal_path_signed_turns"], 2)

    def test_invalid_turns_and_polarity_fields(self):
        w = WindingSpec(winding_id="W1", name="P", side="primary", expected_turns=2, terminal_a="A", terminal_b="B", layers=[_layer("P1", "W1")], provenance=PROV)
        nodes = [_node(x) for x in ["A", "X", "B"]]
        edges = [
            _edge("E1", "A", "X", "W1", "P1", 1, 0),  # invalid polarity
            _edge("V1", "X", "B", "W1", None, 7, 1, kind="via"),  # non-layer edge with turns != 0
        ]
        res = check_winding_graph(_graph([w], nodes, edges))
        self.assertFalse(res.ok)
        self.assertIn("INVALID_POLARITY", _codes(res))
        self.assertIn("INVALID_TURNS", _codes(res))


if __name__ == "__main__":
    unittest.main()
