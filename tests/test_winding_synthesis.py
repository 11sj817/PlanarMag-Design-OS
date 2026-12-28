"""Tests for deterministic winding layer-sequence and connection-graph synthesis."""

from __future__ import annotations

import copy
import unittest

from planarmag.core.models import (
    ConnectionEdge,
    ConnectionGraph,
    Provenance,
    SourceKind,
    ValidationStatus,
)
from planarmag.solvers.dowell.engine import FoilLayer, foil_layer_sequence_loss
from planarmag.winding import (
    LayerSequence,
    WindingLayerConfig,
    build_connection_graph,
    build_layer_sequence,
    check_winding_graph,
    synthesize_winding,
    to_foil_layers,
)

PROV = Provenance(
    source_kind=SourceKind.THEORY,
    source_ref="unit-test",
    validation_status=ValidationStatus.VALIDATED_INTERNAL,
)

THICKNESS = 70e-6
WIDTH = 10e-3
FREQ = 400e3


def _build_cfg(
    base: dict,
    layers: int,
    turns: int,
    connection: str,
    polarity: int,
    overrides: dict,
) -> WindingLayerConfig:
    fields = dict(base)
    fields.update(
        layer_count=layers,
        turns_per_layer=turns,
        connection=connection,
        polarity=polarity,
    )
    fields.update(overrides)
    return WindingLayerConfig(**fields)


def p_cfg(
    layers: int = 4,
    turns: int = 1,
    connection: str = "series",
    polarity: int = 1,
    **overrides,
) -> WindingLayerConfig:
    base = dict(symbol="P", winding_id="W_P", name="Primary", side="primary")
    return _build_cfg(base, layers, turns, connection, polarity, overrides)


def s_cfg(
    layers: int = 4,
    turns: int = 1,
    connection: str = "series",
    polarity: int = 1,
    **overrides,
) -> WindingLayerConfig:
    base = dict(symbol="S", winding_id="W_S", name="Secondary", side="secondary")
    return _build_cfg(base, layers, turns, connection, polarity, overrides)


def a_cfg(layers: int = 1) -> WindingLayerConfig:
    base = dict(symbol="A", winding_id="W_A", name="Auxiliary", side="auxiliary")
    return _build_cfg(base, layers, 1, "series", 1, {})


def _winding(graph: ConnectionGraph, winding_id: str):
    for w in graph.windings:
        if w.winding_id == winding_id:
            return w
    raise AssertionError(f"winding {winding_id} not found")


def _edge(graph: ConnectionGraph, edge_id: str) -> ConnectionEdge:
    for e in graph.edges:
        if e.edge_id == edge_id:
            return e
    raise AssertionError(f"edge {edge_id} not found")


def _codes(res) -> set[str]:
    return {f.code for f in res.findings if f.severity == "ERROR"}


class TestLayerSequence(unittest.TestCase):
    def test_block_4p4s(self):
        seq = build_layer_sequence([p_cfg(4), s_cfg(4)], template="block")
        self.assertEqual(seq.template, "block")
        self.assertEqual(seq.sequence, "PPPPSSSS")
        self.assertEqual(seq.layer_ids, ("P1", "P2", "P3", "P4", "S1", "S2", "S3", "S4"))
        self.assertEqual([l.order_index for l in seq.layers], list(range(8)))
        self.assertEqual([l.local_index for l in seq.layers], [1, 2, 3, 4, 1, 2, 3, 4])
        self.assertEqual(seq.layers[0].winding_id, "W_P")
        self.assertEqual(seq.layers[4].winding_id, "W_S")
        self.assertEqual(seq.layers[4].symbol, "S")

    def test_interleaved_4p4s(self):
        seq = build_layer_sequence([p_cfg(4), s_cfg(4)], template="interleaved")
        self.assertEqual(seq.template, "interleaved")
        self.assertEqual(seq.sequence, "PSPSPSPS")
        self.assertEqual(seq.layer_ids, ("P1", "S1", "P2", "S2", "P3", "S3", "P4", "S4"))
        self.assertEqual([l.order_index for l in seq.layers], list(range(8)))
        # P layers keep their own succession P1..P4 at global positions 0,2,4,6.
        p_layers = [l for l in seq.layers if l.winding_id == "W_P"]
        self.assertEqual([l.layer_id for l in p_layers], ["P1", "P2", "P3", "P4"])
        self.assertEqual([l.order_index for l in p_layers], [0, 2, 4, 6])

    def test_interleaved_unequal_layer_counts(self):
        self.assertEqual(build_layer_sequence([p_cfg(3), s_cfg(2)], "interleaved").sequence, "PSPSP")
        self.assertEqual(build_layer_sequence([p_cfg(4), s_cfg(2)], "interleaved").sequence, "PSPSPP")
        self.assertEqual(build_layer_sequence([p_cfg(2), s_cfg(4)], "interleaved").sequence, "PSPSSS")
        # Swapping declaration order changes which winding starts the alternation.
        self.assertEqual(build_layer_sequence([s_cfg(3), p_cfg(2)], "interleaved").sequence, "SPSPS")

    def test_custom_split_sequences(self):
        seq = build_layer_sequence([p_cfg(2), s_cfg(2)], template="custom", sequence="PSSP")
        self.assertEqual(seq.template, "custom")
        self.assertEqual(seq.sequence, "PSSP")
        self.assertEqual(seq.layer_ids, ("P1", "S1", "S2", "P2"))
        self.assertEqual([l.order_index for l in seq.layers], [0, 1, 2, 3])

        alias = build_layer_sequence([p_cfg(2), s_cfg(2)], template="split", sequence="PSSP")
        self.assertEqual(alias, seq)
        self.assertEqual(alias.template, "custom")

        # Custom strings can also spell block / interleaved orders explicitly.
        self.assertEqual(
            build_layer_sequence([p_cfg(4), s_cfg(4)], template="custom", sequence="PPPPSSSS").sequence,
            "PPPPSSSS",
        )
        self.assertEqual(
            build_layer_sequence([p_cfg(4), s_cfg(4)], template="custom", sequence="PSPSPSPS").sequence,
            "PSPSPSPS",
        )
        self.assertEqual(
            build_layer_sequence([p_cfg(1), s_cfg(1)], template="custom", sequence="SP").layer_ids,
            ("S1", "P1"),
        )

    def test_block_default_and_auxiliary_winding(self):
        seq = build_layer_sequence([p_cfg(4), s_cfg(4)])
        self.assertEqual(seq.template, "block")
        self.assertEqual(seq.sequence, "PPPPSSSS")

        configs = [p_cfg(2), s_cfg(2), a_cfg(1)]
        self.assertEqual(build_layer_sequence(configs, "block").sequence, "PPSSA")
        inter = build_layer_sequence(configs, "interleaved")
        self.assertEqual(inter.sequence, "PSAPS")
        self.assertEqual(inter.layer_ids, ("P1", "S1", "A1", "P2", "S2"))

    def test_winding_summary_fields_and_parallel_structure(self):
        configs = [p_cfg(4, turns=2, connection="parallel"), s_cfg(2, turns=2, connection="series")]
        res = synthesize_winding(configs, template="block")
        self.assertEqual(res.sequence, "PPPPSS")
        self.assertEqual(res.layer_ids, ("P1", "P2", "P3", "P4", "S1", "S2"))
        self.assertEqual(res.total_turns_by_winding, {"W_P": 2, "W_S": 4})

        p = res.summary("W_P")
        self.assertEqual(p.connection, "parallel")
        self.assertEqual(p.layer_count, 4)
        self.assertEqual(p.turns_per_layer, 2)
        self.assertEqual(p.series_layers, 1)
        self.assertEqual(p.parallel_layers, 4)
        self.assertEqual(p.total_turns, 2)
        self.assertEqual(p.layers_in_stack, ("P1", "P2", "P3", "P4"))
        self.assertEqual(p.terminal_a, "P_A")
        self.assertEqual(p.terminal_b, "P_B")

        s = res.summary("W_S")
        self.assertEqual(s.connection, "series")
        self.assertEqual(s.series_layers, 2)
        self.assertEqual(s.parallel_layers, 1)
        self.assertEqual(s.total_turns, 4)
        self.assertEqual(s.layers_in_stack, ("S1", "S2"))
        as_dict = p.as_dict()
        self.assertEqual(as_dict["parallel_layers"], 4)
        self.assertEqual(as_dict["layers_in_stack"], ["P1", "P2", "P3", "P4"])
        with self.assertRaises(KeyError):
            res.summary("W_X")

        inter = synthesize_winding([p_cfg(4), s_cfg(2)], template="interleaved")
        self.assertEqual(inter.sequence, "PSPSPP")
        self.assertEqual(inter.summary("W_P").layers_in_stack, ("P1", "P2", "P3", "P4"))
        self.assertEqual(inter.summary("W_S").layers_in_stack, ("S1", "S2"))


class TestConnectionGraph(unittest.TestCase):
    def test_single_layer_single_turn_primary_secondary(self):
        res = synthesize_winding([p_cfg(1), s_cfg(1)], template="block", provenance=PROV)
        self.assertEqual(res.sequence, "PS")
        self.assertIs(res.graph.provenance, PROV)
        self.assertTrue(all(w.provenance is PROV for w in res.graph.windings))

        check = check_winding_graph(res.graph)
        self.assertTrue(check.ok, check.findings)
        self.assertEqual(check.winding_summary["W_P"]["terminal_path_signed_turns"], 1)
        self.assertEqual(check.winding_summary["W_S"]["terminal_path_signed_turns"], 1)
        self.assertTrue(check.winding_summary["W_P"]["connected"])
        self.assertTrue(check.winding_summary["W_S"]["connected"])

        self.assertEqual({n.node_id for n in res.graph.nodes}, {"P_A", "P_B", "S_A", "S_B"})
        self.assertTrue(all(n.kind == "terminal" for n in res.graph.nodes))
        self.assertEqual(len(res.graph.edges), 2)

        ep = _edge(res.graph, "E_P1")
        self.assertEqual(
            (ep.kind, ep.start_node, ep.end_node, ep.turns, ep.polarity, ep.winding_id, ep.layer_id),
            ("layer", "P_A", "P_B", 1, 1, "W_P", "P1"),
        )
        es = _edge(res.graph, "E_S1")
        self.assertEqual(
            (es.kind, es.start_node, es.end_node, es.turns, es.polarity, es.winding_id, es.layer_id),
            ("layer", "S_A", "S_B", 1, 1, "W_S", "S1"),
        )

        wp = _winding(res.graph, "W_P")
        self.assertEqual(wp.topology, "series")
        self.assertEqual(wp.expected_turns, 1)
        self.assertEqual(wp.expected_polarity, 1)
        self.assertEqual((wp.terminal_a, wp.terminal_b), ("P_A", "P_B"))
        self.assertEqual(len(wp.layers), 1)
        lay = wp.layers[0]
        self.assertEqual((lay.layer_id, lay.order_index, lay.winding_id, lay.side), ("P1", 0, "W_P", "primary"))
        self.assertEqual((lay.net_start, lay.net_end), ("P_A", "P_B"))
        self.assertEqual(_winding(res.graph, "W_S").layers[0].order_index, 1)
        self.assertEqual(res.graph.provenance.source_kind, PROV.source_kind)

    def test_default_provenance_is_calculated(self):
        res = synthesize_winding([p_cfg(1), s_cfg(1)])
        self.assertEqual(res.graph.provenance.source_kind, SourceKind.CALCULATED)
        self.assertEqual(res.graph.provenance.source_ref, "planarmag.winding.synthesis")
        self.assertEqual(res.graph.provenance.validation_status, ValidationStatus.UNVALIDATED)

    def test_two_layer_series_with_interlayer_vias(self):
        res = synthesize_winding([p_cfg(2), s_cfg(2)], template="block")
        self.assertEqual(res.sequence, "PPSS")
        check = check_winding_graph(res.graph)
        self.assertTrue(check.ok, check.findings)
        self.assertEqual(check.winding_summary["W_P"]["terminal_path_signed_turns"], 2)
        self.assertEqual(check.winding_summary["W_S"]["terminal_path_signed_turns"], 2)

        # two windings x (2 terminals + 2 landing nodes); 4 layer edges + 2 via edges
        self.assertEqual(len(res.graph.nodes), 8)
        self.assertEqual(len(res.graph.edges), 6)
        via_edges = [e for e in res.graph.edges if e.kind == "via"]
        self.assertEqual({e.edge_id for e in via_edges}, {"V_P_1", "V_S_1"})
        for e in via_edges:
            self.assertEqual(e.turns, 0)
            self.assertEqual(e.polarity, 1)
            self.assertIsNone(e.layer_id)

        vp = _edge(res.graph, "V_P_1")
        self.assertEqual((vp.start_node, vp.end_node, vp.winding_id), ("P_J1_lo", "P_J1_hi", "W_P"))
        ep1 = _edge(res.graph, "E_P1")
        ep2 = _edge(res.graph, "E_P2")
        self.assertEqual((ep1.start_node, ep1.end_node), ("P_A", "P_J1_lo"))
        self.assertEqual((ep2.start_node, ep2.end_node), ("P_J1_hi", "P_B"))

        wp = _winding(res.graph, "W_P")
        self.assertEqual(wp.expected_turns, 2)
        self.assertEqual([l.layer_id for l in wp.layers], ["P1", "P2"])
        self.assertEqual([l.order_index for l in wp.layers], [0, 1])
        self.assertEqual([(l.net_start, l.net_end) for l in wp.layers], [("P_A", "P_J1_lo"), ("P_J1_hi", "P_B")])
        ws = _winding(res.graph, "W_S")
        self.assertEqual([l.order_index for l in ws.layers], [2, 3])

    def test_4p4s_block_and_interleaved_graphs_valid(self):
        for template, expected_p_order, expected_s_order, expected_seq in (
            ("block", [0, 1, 2, 3], [4, 5, 6, 7], "PPPPSSSS"),
            ("interleaved", [0, 2, 4, 6], [1, 3, 5, 7], "PSPSPSPS"),
        ):
            with self.subTest(template=template):
                res = synthesize_winding([p_cfg(4), s_cfg(4)], template=template)
                self.assertEqual(res.sequence, expected_seq)
                check = check_winding_graph(res.graph)
                self.assertTrue(check.ok, check.findings)
                self.assertEqual(check.winding_summary["W_P"]["terminal_path_signed_turns"], 4)
                self.assertEqual(check.winding_summary["W_S"]["terminal_path_signed_turns"], 4)
                self.assertEqual(len(check.components), 2)
                self.assertEqual(
                    [c["windings_by_declared_layers"] for c in check.components],
                    [["W_P"], ["W_S"]],
                )
                self.assertEqual(
                    {f.code for f in check.findings},
                    set(),
                    f"unexpected findings: {[f.message for f in check.findings]}",
                )

                wp = _winding(res.graph, "W_P")
                ws = _winding(res.graph, "W_S")
                self.assertEqual(sorted(l.order_index for l in wp.layers), expected_p_order)
                self.assertEqual(sorted(l.order_index for l in ws.layers), expected_s_order)
                # Winding layer lists follow stack order regardless of template.
                self.assertEqual([l.layer_id for l in wp.layers], ["P1", "P2", "P3", "P4"])
                self.assertEqual([l.order_index for l in wp.layers], expected_p_order)
                self.assertEqual([l.order_index for l in ws.layers], expected_s_order)
                self.assertEqual(wp.expected_turns, 4)
                self.assertEqual(ws.expected_turns, 4)
                self.assertEqual((wp.topology, ws.topology), ("series", "series"))
                self.assertEqual(len(res.graph.nodes), 4 + 3 * 2 * 2)
                layer_edges = [e for e in res.graph.edges if e.kind == "layer"]
                via_edges = [e for e in res.graph.edges if e.kind == "via"]
                self.assertEqual(len(layer_edges), 8)
                self.assertEqual(len(via_edges), 6)
                self.assertEqual(
                    {e.edge_id for e in via_edges},
                    {"V_P_1", "V_P_2", "V_P_3", "V_S_1", "V_S_2", "V_S_3"},
                )
                # Series chains follow stack order inside each winding.
                self.assertEqual(_edge(res.graph, "E_P1").end_node, "P_J1_lo")
                self.assertEqual(_edge(res.graph, "E_P2").start_node, "P_J1_hi")
                self.assertEqual(_edge(res.graph, "E_P4").end_node, "P_B")

    def test_polarity_and_multiturn_series_layers(self):
        res = synthesize_winding([p_cfg(2, turns=2, polarity=-1), s_cfg(1, turns=4)], template="block")
        self.assertEqual(res.sequence, "PPS")
        check = check_winding_graph(res.graph)
        self.assertTrue(check.ok, check.findings)
        self.assertEqual(check.winding_summary["W_P"]["terminal_path_signed_turns"], -4)
        self.assertEqual(check.winding_summary["W_S"]["terminal_path_signed_turns"], 4)
        self.assertEqual(res.summary("W_P").total_turns, 4)
        self.assertEqual(res.summary("W_S").total_turns, 4)
        self.assertEqual(res.summary("W_P").expected_polarity, -1)

        ep1 = _edge(res.graph, "E_P1")
        ep2 = _edge(res.graph, "E_P2")
        self.assertEqual((ep1.turns, ep1.polarity), (2, -1))
        self.assertEqual((ep2.turns, ep2.polarity), (2, -1))
        es = _edge(res.graph, "E_S1")
        self.assertEqual((es.turns, es.polarity), (4, 1))
        self.assertEqual(_winding(res.graph, "W_P").expected_polarity, -1)
        self.assertEqual(_winding(res.graph, "W_S").layers[0].order_index, 2)

    def test_parallel_winding_graph(self):
        res = synthesize_winding(
            [p_cfg(2, connection="parallel"), s_cfg(2, connection="series")], template="block"
        )
        self.assertEqual(res.sequence, "PPSS")
        check = check_winding_graph(res.graph)
        self.assertTrue(check.ok, check.findings)
        self.assertEqual(check.winding_summary["W_P"]["terminal_path_signed_turns"], 1)
        self.assertEqual(check.winding_summary["W_S"]["terminal_path_signed_turns"], 2)
        wp = _winding(res.graph, "W_P")
        self.assertEqual(wp.topology, "parallel")
        self.assertEqual(wp.expected_turns, 1)
        self.assertEqual(len(wp.layers), 2)
        self.assertEqual(res.summary("W_P").total_turns, 1)
        self.assertEqual(res.summary("W_P").parallel_layers, 2)
        self.assertEqual(res.summary("W_P").series_layers, 1)

        # Both parallel layers connect the same terminals directly; no via edges for W_P.
        ep1 = _edge(res.graph, "E_P1")
        ep2 = _edge(res.graph, "E_P2")
        self.assertEqual((ep1.start_node, ep1.end_node, ep1.turns, ep1.polarity), ("P_A", "P_B", 1, 1))
        self.assertEqual((ep2.start_node, ep2.end_node, ep2.turns, ep2.polarity), ("P_A", "P_B", 1, 1))
        self.assertNotIn("V_P_1", {e.edge_id for e in res.graph.edges})
        self.assertEqual(len(res.graph.nodes), 6)
        self.assertEqual(len(res.graph.edges), 5)

        # Fully parallel 4P/4S: 8 equal-turn parallel branches between 4 terminal nodes.
        both_parallel = synthesize_winding(
            [p_cfg(4, connection="parallel"), s_cfg(4, connection="parallel")], template="interleaved"
        )
        cp = check_winding_graph(both_parallel.graph)
        self.assertTrue(cp.ok, cp.findings)
        self.assertEqual(both_parallel.total_turns_by_winding, {"W_P": 1, "W_S": 1})
        self.assertEqual(len(both_parallel.graph.nodes), 4)
        self.assertEqual(len(both_parallel.graph.edges), 8)

    def test_deterministic_repeat(self):
        configs = [p_cfg(4), s_cfg(4)]
        first = synthesize_winding(configs, template="interleaved")
        second = synthesize_winding(configs, template="interleaved")
        self.assertEqual(first.sequence, second.sequence)
        self.assertEqual(first.layers, second.layers)
        self.assertEqual(first.windings, second.windings)
        dump_a = first.graph.model_dump(exclude={"graph_id", "created_at"})
        dump_b = second.graph.model_dump(exclude={"graph_id", "created_at"})
        self.assertEqual(dump_a, dump_b)

    def test_changing_winding_turns_is_detected_by_checker(self):
        res = synthesize_winding([p_cfg(4), s_cfg(4)], template="block")
        self.assertTrue(check_winding_graph(res.graph).ok)

        # 1) Change only the declared total turns of the primary winding.
        g1 = copy.deepcopy(res.graph)
        _winding(g1, "W_P").expected_turns = 5
        r1 = check_winding_graph(g1)
        self.assertFalse(r1.ok)
        self.assertIn("TURNS_MISMATCH", _codes(r1))
        self.assertEqual(r1.winding_summary["W_P"]["terminal_path_signed_turns"], 4)
        self.assertEqual(r1.winding_summary["W_P"]["expected_turns"], 5)

        # 2) Change a layer's turns (path becomes 5) while expected stays 4.
        g2 = copy.deepcopy(res.graph)
        _edge(g2, "E_P1").turns = 2
        r2 = check_winding_graph(g2)
        self.assertFalse(r2.ok)
        self.assertIn("TURNS_MISMATCH", _codes(r2))
        self.assertEqual(r2.winding_summary["W_P"]["terminal_path_signed_turns"], 5)

        # 3) Change only the secondary expected turns.
        g3 = copy.deepcopy(res.graph)
        _winding(g3, "W_S").expected_turns = 3
        r3 = check_winding_graph(g3)
        self.assertFalse(r3.ok)
        self.assertIn("TURNS_MISMATCH", _codes(r3))

        # 4) Flipping all primary layer polarities is a polarity error, not a silent pass.
        g4 = copy.deepcopy(res.graph)
        for e in g4.edges:
            if e.kind == "layer" and e.winding_id == "W_P":
                e.polarity = -1
        r4 = check_winding_graph(g4)
        self.assertFalse(r4.ok)
        self.assertIn("POLARITY_REVERSED", _codes(r4))
        self.assertNotIn("TURNS_MISMATCH", _codes(r4))

        # The original synthesized graph is untouched and still valid.
        self.assertTrue(check_winding_graph(res.graph).ok)

    def test_checker_catches_open_and_short_mutations(self):
        res = synthesize_winding([p_cfg(4), s_cfg(4)], template="interleaved")
        self.assertTrue(check_winding_graph(res.graph).ok)

        # Removing an inter-layer via opens the series chain.
        g_open = copy.deepcopy(res.graph)
        g_open.edges = [e for e in g_open.edges if e.edge_id != "V_P_2"]
        r_open = check_winding_graph(g_open)
        self.assertFalse(r_open.ok)
        self.assertIn("OPEN_CIRCUIT", _codes(r_open))

        # A conductive bridge between a primary node and a secondary node is a short.
        g_short = copy.deepcopy(res.graph)
        g_short.edges.append(
            ConnectionEdge(
                edge_id="X_PS_SHORT",
                kind="via",
                start_node="P_J1_hi",
                end_node="S_J1_lo",
                turns=0,
                polarity=1,
            )
        )
        r_short = check_winding_graph(g_short)
        self.assertFalse(r_short.ok)
        self.assertIn("PRIMARY_SECONDARY_SHORT", _codes(r_short))


class TestFoilLayers(unittest.TestCase):
    def _foil_kwargs(self, **overrides):
        kwargs = dict(thickness_m=THICKNESS, width_m=WIDTH, reference_winding_id="W_P", reference_current_rms_a=10.0)
        kwargs.update(overrides)
        return kwargs

    def test_4p4s_block_vs_interleaved_foil_layers(self):
        block = synthesize_winding([p_cfg(4), s_cfg(4)], template="block")
        inter = synthesize_winding([p_cfg(4), s_cfg(4)], template="interleaved")

        foils_block = to_foil_layers(block.graph, **self._foil_kwargs())
        foils_inter = to_foil_layers(inter.graph, **self._foil_kwargs())

        self.assertEqual(len(foils_block), 8)
        self.assertEqual(len(foils_inter), 8)
        self.assertTrue(all(isinstance(f, FoilLayer) for f in foils_block + foils_inter))
        self.assertEqual([f.layer_id for f in foils_block], ["P1", "P2", "P3", "P4", "S1", "S2", "S3", "S4"])
        self.assertEqual(
            [f.layer_id for f in foils_inter],
            ["P1", "S1", "P2", "S2", "P3", "S3", "P4", "S4"],
        )
        self.assertEqual([f.current_rms_a for f in foils_block], [10.0] * 4 + [-10.0] * 4)
        self.assertEqual([f.current_rms_a for f in foils_inter], [10.0, -10.0] * 4)
        for f in foils_block + foils_inter:
            self.assertEqual(f.thickness_m, THICKNESS)
            self.assertEqual(f.width_m, WIDTH)
        self.assertAlmostEqual(sum(f.current_rms_a for f in foils_block), 0.0)
        self.assertAlmostEqual(sum(f.current_rms_a for f in foils_inter), 0.0)

        # Explicit winding currents give the identical list.
        explicit = to_foil_layers(
            block.graph,
            thickness_m=THICKNESS,
            width_m=WIDTH,
            winding_currents_a={"W_P": 10.0, "W_S": -10.0},
        )
        self.assertEqual(explicit, foils_block)

        # Referencing the secondary reverses all current signs but stays closed.
        from_secondary = to_foil_layers(
            inter.graph,
            thickness_m=THICKNESS,
            width_m=WIDTH,
            reference_winding_id="W_S",
            reference_current_rms_a=10.0,
        )
        self.assertEqual([f.current_rms_a for f in from_secondary], [-10.0, 10.0] * 4)

        # Downstream Dowell layer-sequence solver accepts both lists unchanged.
        loss_block = foil_layer_sequence_loss(foils_block, FREQ)
        loss_inter = foil_layer_sequence_loss(foils_inter, FREQ)
        self.assertEqual(len(loss_block["layers"]), 8)
        self.assertEqual(len(loss_inter["layers"]), 8)
        self.assertAlmostEqual(loss_block["total_p_dc_w_per_m"], loss_inter["total_p_dc_w_per_m"])
        self.assertLess(loss_inter["f_r_total"], loss_block["f_r_total"])
        self.assertGreater(loss_block["f_r_total"], 1.0)

    def test_turns_ratio_sets_equal_ampere_turns(self):
        # 2 primary turns vs 1 secondary turn -> secondary current doubles.
        for p_layers, s_layers, expected_s in ((2, 1, -20.0), (1, 2, -5.0)):
            with self.subTest(p_layers=p_layers, s_layers=s_layers):
                res = synthesize_winding([p_cfg(p_layers), s_cfg(s_layers)], template="block")
                self.assertTrue(check_winding_graph(res.graph).ok)
                foils = to_foil_layers(res.graph, **self._foil_kwargs())
                self.assertEqual(len(foils), p_layers + s_layers)
                p_currents = [f.current_rms_a for f in foils if f.layer_id.startswith("P")]
                s_currents = [f.current_rms_a for f in foils if f.layer_id.startswith("S")]
                self.assertEqual(p_currents, [10.0] * p_layers)
                self.assertEqual(s_currents, [expected_s] * s_layers)
                self.assertAlmostEqual(sum(f.current_rms_a for f in foils), 0.0)

                explicit = to_foil_layers(
                    res.graph,
                    thickness_m=THICKNESS,
                    width_m=WIDTH,
                    winding_currents_a={"W_P": 10.0, "W_S": expected_s},
                )
                self.assertEqual(explicit, foils)
                loss = foil_layer_sequence_loss(foils, FREQ)
                self.assertEqual(len(loss["layers"]), p_layers + s_layers)
                self.assertGreater(loss["total_p_ac_w_per_m"], 0.0)

        # Reverse reference: secondary -20 A fixes primary at +10 A (Np=2, Ns=1).
        res = synthesize_winding([p_cfg(2), s_cfg(1)], template="block")
        from_s = to_foil_layers(
            res.graph,
            thickness_m=THICKNESS,
            width_m=WIDTH,
            reference_winding_id="W_S",
            reference_current_rms_a=-20.0,
        )
        self.assertEqual([f.current_rms_a for f in from_s], [10.0, 10.0, -20.0])

    def test_parallel_layers_share_current_equally(self):
        # 2 series primary layers (2 turns) vs 2 parallel secondary layers (1 turn).
        res = synthesize_winding(
            [p_cfg(2), s_cfg(2, connection="parallel")], template="custom", sequence="PSPS"
        )
        self.assertTrue(check_winding_graph(res.graph).ok)
        self.assertEqual(res.total_turns_by_winding, {"W_P": 2, "W_S": 1})
        self.assertEqual(res.summary("W_S").parallel_layers, 2)
        self.assertEqual(res.summary("W_S").series_layers, 1)

        foils = to_foil_layers(res.graph, **self._foil_kwargs())
        self.assertEqual([f.layer_id for f in foils], ["P1", "S1", "P2", "S2"])
        # Secondary total current = -20 A split equally across its 2 parallel layers.
        self.assertEqual([f.current_rms_a for f in foils], [10.0, -10.0, 10.0, -10.0])
        explicit = to_foil_layers(
            res.graph,
            thickness_m=THICKNESS,
            width_m=WIDTH,
            winding_currents_a={"W_P": 10.0, "W_S": -20.0},
        )
        self.assertEqual(explicit, foils)
        loss = foil_layer_sequence_loss(foils, FREQ)
        self.assertEqual(len(loss["layers"]), 4)
        self.assertGreater(loss["total_p_ac_w_per_m"], 0.0)

    def test_multiturn_layer_rejected_not_approximated(self):
        # 2 primary layers x 2 turns = 4 turns; 4 secondary layers x 1 turn = 4 turns.
        res = synthesize_winding([p_cfg(2, turns=2), s_cfg(4)], template="block")
        self.assertTrue(check_winding_graph(res.graph).ok)
        with self.assertRaisesRegex(ValueError, "one turn per layer"):
            to_foil_layers(res.graph, **self._foil_kwargs())

    def test_invalid_foil_inputs(self):
        res = synthesize_winding([p_cfg(4), s_cfg(4)], template="block")
        graph = res.graph

        for bad in (0.0, -1e-4, float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                to_foil_layers(graph, **self._foil_kwargs(thickness_m=bad))
            with self.assertRaises(ValueError):
                to_foil_layers(graph, **self._foil_kwargs(width_m=bad))

        # Not closed: 4*10 - 4*9 = 4 A of net sheet current.
        with self.assertRaisesRegex(ValueError, "magnetic window"):
            to_foil_layers(
                graph, thickness_m=THICKNESS, width_m=WIDTH, winding_currents_a={"W_P": 10.0, "W_S": -9.0}
            )
        with self.assertRaisesRegex(ValueError, "missing="):
            to_foil_layers(graph, thickness_m=THICKNESS, width_m=WIDTH, winding_currents_a={"W_P": 10.0})
        with self.assertRaisesRegex(ValueError, "unknown="):
            to_foil_layers(
                graph,
                thickness_m=THICKNESS,
                width_m=WIDTH,
                winding_currents_a={"W_P": 10.0, "W_S": -10.0, "W_X": 0.0},
            )
        with self.assertRaisesRegex(ValueError, "not both"):
            to_foil_layers(
                graph,
                thickness_m=THICKNESS,
                width_m=WIDTH,
                winding_currents_a={"W_P": 10.0, "W_S": -10.0},
                reference_winding_id="W_P",
                reference_current_rms_a=10.0,
            )
        with self.assertRaises(ValueError):
            to_foil_layers(graph, thickness_m=THICKNESS, width_m=WIDTH)
        with self.assertRaisesRegex(ValueError, "non-zero"):
            to_foil_layers(graph, **self._foil_kwargs(reference_current_rms_a=0.0))
        with self.assertRaisesRegex(ValueError, "non-zero"):
            to_foil_layers(
                graph, thickness_m=THICKNESS, width_m=WIDTH, winding_currents_a={"W_P": 0.0, "W_S": 0.0}
            )
        with self.assertRaisesRegex(ValueError, "unknown reference_winding_id"):
            to_foil_layers(graph, **self._foil_kwargs(reference_winding_id="W_Q"))
        with self.assertRaisesRegex(ValueError, "non-zero|finite"):
            to_foil_layers(graph, **self._foil_kwargs(reference_current_rms_a=float("nan")))
        with self.assertRaisesRegex(ValueError, "finite"):
            to_foil_layers(
                graph, thickness_m=THICKNESS, width_m=WIDTH, winding_currents_a={"W_P": float("inf"), "W_S": -10.0}
            )

        # Single winding cannot close a 1-D window nor use two-winding equal ampere-turns.
        single = synthesize_winding([p_cfg(1)], template="block")
        self.assertTrue(check_winding_graph(single.graph).ok)
        with self.assertRaisesRegex(ValueError, "exactly two windings"):
            to_foil_layers(
                single.graph,
                thickness_m=THICKNESS,
                width_m=WIDTH,
                reference_winding_id="W_P",
                reference_current_rms_a=10.0,
            )
        with self.assertRaisesRegex(ValueError, "magnetic window"):
            to_foil_layers(
                single.graph, thickness_m=THICKNESS, width_m=WIDTH, winding_currents_a={"W_P": 10.0}
            )

        # A graph that fails the checker is rejected before any FoilLayer is built.
        broken = copy.deepcopy(graph)
        _winding(broken, "W_P").expected_turns = 5
        with self.assertRaisesRegex(ValueError, "failed winding checks"):
            to_foil_layers(broken, **self._foil_kwargs())

        # Duplicate stack positions are rejected.
        dup = copy.deepcopy(graph)
        _winding(dup, "W_S").layers[0].order_index = 0
        with self.assertRaisesRegex(ValueError, "unique"):
            to_foil_layers(dup, **self._foil_kwargs())

        # A graph whose declared series topology disagrees with its layer count is rejected.
        mismatch = copy.deepcopy(graph)
        _winding(mismatch, "W_P").topology = "parallel"
        with self.assertRaisesRegex(ValueError, "parallel"):
            to_foil_layers(mismatch, **self._foil_kwargs())


class TestInvalidInputs(unittest.TestCase):
    def test_invalid_config_fields(self):
        bad_kwargs = [
            dict(symbol="p"),
            dict(symbol="PS"),
            dict(symbol="1"),
            dict(symbol=""),
            dict(layer_count=0),
            dict(layer_count=-1),
            dict(layer_count=True),
            dict(layer_count=1.5),
            dict(layer_count="4"),
            dict(turns_per_layer=0),
            dict(turns_per_layer=True),
            dict(turns_per_layer=1.0),
            dict(side="tertiary"),
            dict(side=""),
            dict(connection="series-parallel"),
            dict(connection=""),
            dict(polarity=0),
            dict(polarity=2),
            dict(polarity=True),
            dict(winding_id=""),
            dict(winding_id="  "),
            dict(name=""),
            dict(terminal_a="X", terminal_b="X"),
            dict(terminal_a=""),
            dict(terminal_a=None, terminal_b="P_A"),
        ]
        for overrides in bad_kwargs:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    p_cfg(**overrides)

    def test_duplicate_configs_and_terminal_collisions(self):
        with self.assertRaisesRegex(ValueError, "duplicate winding symbol"):
            build_layer_sequence([p_cfg(2), p_cfg(2, winding_id="W_P2")])
        with self.assertRaisesRegex(ValueError, "duplicate winding_id"):
            build_layer_sequence(
                [p_cfg(2), WindingLayerConfig(symbol="S", winding_id="W_P", name="S", side="secondary", layer_count=2)]
            )
        with self.assertRaises(ValueError):
            build_layer_sequence([])
        with self.assertRaises(ValueError):
            build_layer_sequence("PS")
        with self.assertRaises(ValueError):
            build_layer_sequence([object()])  # type: ignore[list-item]

        # Explicit terminal colliding with another winding's default terminal.
        with self.assertRaisesRegex(ValueError, "collides"):
            build_layer_sequence([p_cfg(2, terminal_b="S_B"), s_cfg(2)])
        with self.assertRaisesRegex(ValueError, "collides"):
            build_layer_sequence([p_cfg(2), s_cfg(2, terminal_a="P_A")])

        # Explicit terminal colliding with an internal series landing node.
        with self.assertRaisesRegex(ValueError, "collision"):
            synthesize_winding([p_cfg(2), s_cfg(1, terminal_a="P_J1_lo")])
        with self.assertRaisesRegex(ValueError, "collision"):
            synthesize_winding([p_cfg(2), s_cfg(1, terminal_a="P_J1_hi")])

    def test_invalid_template_and_sequence(self):
        configs = [p_cfg(4), s_cfg(4)]
        with self.assertRaisesRegex(ValueError, "unknown layer-sequence template"):
            build_layer_sequence(configs, template="spiral")
        with self.assertRaises(ValueError):
            build_layer_sequence(configs, template=123)  # type: ignore[arg-type]

        with self.assertRaisesRegex(ValueError, "requires an explicit sequence"):
            build_layer_sequence(configs, template="custom")
        with self.assertRaisesRegex(ValueError, "requires an explicit sequence"):
            build_layer_sequence(configs, template="split")
        with self.assertRaisesRegex(ValueError, "unknown symbol"):
            build_layer_sequence(configs, template="custom", sequence="PPPPSSSX")
        with self.assertRaisesRegex(ValueError, "has 3 layer"):
            build_layer_sequence(configs, template="custom", sequence="PPPPSSS")
        with self.assertRaisesRegex(ValueError, "has 0 layer"):
            build_layer_sequence(configs, template="custom", sequence="PPPP")
        with self.assertRaisesRegex(ValueError, "has 3 layer"):
            build_layer_sequence([p_cfg(2), s_cfg(2)], template="custom", sequence="PPPSSS")
        with self.assertRaises(ValueError):
            build_layer_sequence(configs, template="custom", sequence="")
        with self.assertRaises(ValueError):
            build_layer_sequence(configs, template="custom", sequence=123)  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "sequence must be None"):
            build_layer_sequence(configs, template="block", sequence="PPPPSSSS")
        with self.assertRaisesRegex(ValueError, "sequence must be None"):
            build_layer_sequence(configs, template="interleaved", sequence="PSPSPSPS")

    def test_graph_build_rejects_mismatched_sequence(self):
        seq = build_layer_sequence([p_cfg(4), s_cfg(4)], template="block")
        with self.assertRaisesRegex(ValueError, "does not match"):
            build_connection_graph([p_cfg(4, turns=2), s_cfg(4)], seq)
        with self.assertRaises(ValueError):
            build_connection_graph([p_cfg(3), s_cfg(4)], seq)
        with self.assertRaisesRegex(ValueError, "does not match"):
            build_connection_graph([p_cfg(4, connection="parallel"), s_cfg(4)], seq)
        with self.assertRaisesRegex(ValueError, "LayerSequence"):
            build_connection_graph([p_cfg(4), s_cfg(4)], "PPPPSSSS")  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "LayerSequence"):
            build_connection_graph([p_cfg(4), s_cfg(4)], seq.layers)  # type: ignore[arg-type]

        # A hand-assembled LayerSequence with a bad template label is rejected.
        bad_template = LayerSequence(template="manual", sequence=seq.sequence, layers=seq.layers)
        with self.assertRaisesRegex(ValueError, "template"):
            build_connection_graph([p_cfg(4), s_cfg(4)], bad_template)
        with self.assertRaises(ValueError):
            build_connection_graph([p_cfg(4), s_cfg(4)], seq, provenance="not-provenance")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
