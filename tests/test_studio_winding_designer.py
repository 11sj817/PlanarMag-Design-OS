"""Tests for V1 studio winding topology/stack-up designer (offline, no solver)."""

from __future__ import annotations

import inspect
import json
import unittest

from planarmag.solvers.dowell.engine import (
    FoilLayer,
    dowell_foil_factor,
    foil_layer_sequence_loss,
)
from planarmag.studio import winding_designer as wd
from planarmag.studio.winding_designer import (
    design_winding,
    validate_winding_design,
    winding_to_table,
)

CHECK_NAMES = [
    "layer_sequence_valid",
    "winding_sides_valid",
    "turns_valid",
    "fractional_turns_policy",
    "turns_consistency",
    "open_circuit",
    "cross_winding_short",
    "shorted_turn_loop",
    "parallel_balance",
    "dot_polarity",
    "center_tap_validity",
    "rectifier_validity",
    "mmf_window_balance",
    "legacy_connection_graph",
    "dowell_1d_screening",
]

PHYSICAL = {
    "copper_thickness_m": 0.0002,
    "copper_width_m": 0.01,
    "frequency_hz": 100000.0,
    "primary_current_rms_a": 10.0,
    "secondary_current_rms_a": 20.0,
}


def checks_by_name(design: dict) -> dict[str, dict]:
    return {c["name"]: c for c in design["checks"]}


def check(design: dict, name: str) -> dict:
    for c in design["checks"]:
        if c["name"] == name:
            return c
    raise AssertionError(f"check {name!r} not found: {[c['name'] for c in design['checks']]}")


def status_of(design: dict, name: str) -> str:
    return check(design, name)["status"]


def codes_of(design: dict, name: str) -> set[str]:
    return set(check(design, name).get("codes") or [])


def assert_json_roundtrip(test: unittest.TestCase, design: dict) -> dict:
    text = json.dumps(design, allow_nan=False)
    loaded = json.loads(text)
    test.assertEqual(loaded["kind"], "winding_design")
    return loaded


class TestSppsSemanticsAndBasics(unittest.TestCase):
    def test_spps_default_sequence_only_teaching_assumption(self):
        d = design_winding({}, {"layer_sequence": "SPPS"})
        self.assertTrue(d["ok"])
        self.assertEqual(d["hardware_status"], "NOT_RELEASED")
        self.assertEqual(d["source"]["semantics"], "spps_order_only_teaching_default")
        self.assertIn("LAYER_SEQUENCE_ORDER_ONLY", d["assumption_codes"])
        self.assertTrue(any("order only" in a.lower() and "teaching default" in a.lower() for a in d["assumptions"]))
        # the string alone never claims to determine wiring
        self.assertEqual([c["name"] for c in d["checks"]], CHECK_NAMES)
        names = [ly["name"] for ly in d["layers"]]
        self.assertEqual(names, ["S1", "P1", "P2", "S2"])
        self.assertEqual([ly["side"] for ly in d["layers"]], ["S", "P", "P", "S"])
        self.assertEqual([ly["order"] for ly in d["layers"]], [1, 2, 3, 4])
        self.assertEqual([ly["z_role"] for ly in d["layers"]], ["top", "inner", "inner", "bottom"])
        for ly in d["layers"]:
            self.assertEqual(ly["turns"], 1.0)
            self.assertFalse(ly["fractional"])
            self.assertEqual(ly["current_direction"], 1)
            self.assertEqual(ly["polarity"], 1)
            self.assertEqual(ly["dot"], "start")
            self.assertEqual(ly["dot_net"], ly["start_net"])
            self.assertIsInstance(ly["interlayer_connection"], dict)
        by_name = {ly["name"]: ly for ly in d["layers"]}
        # primary series (P1 -> P2), secondary parallel (S1 || S2)
        self.assertEqual((by_name["P1"]["start_net"], by_name["P1"]["end_net"]), ("P_A", "P_J1"))
        self.assertEqual((by_name["P2"]["start_net"], by_name["P2"]["end_net"]), ("P_J1", "P_B"))
        self.assertEqual((by_name["S1"]["start_net"], by_name["S1"]["end_net"]), ("S_A", "S_B"))
        self.assertEqual((by_name["S2"]["start_net"], by_name["S2"]["end_net"]), ("S_A", "S_B"))
        self.assertEqual(by_name["P1"]["current_share"], 1.0)
        self.assertEqual(by_name["P1"]["voltage_share"], 0.5)
        self.assertEqual(by_name["S1"]["current_share"], 0.5)
        self.assertEqual(by_name["S1"]["voltage_share"], 1.0)
        self.assertEqual(by_name["S1"]["share_status"], "EQUAL_SHARING")

        conns = d["connections"]
        series = [c for c in conns if c["kind"] == "series_link"]
        self.assertEqual(len(series), 1)
        self.assertEqual(series[0]["layers"], ["P1", "P2"])
        self.assertEqual(series[0]["type"], "buried")
        self.assertEqual(series[0]["net_from"], "P_J1")
        self.assertEqual(series[0]["net_to"], "P_J1")
        self.assertEqual(series[0]["pad_from"], "P1.end")
        self.assertEqual(series[0]["pad_to"], "P2.start")
        taps = [c for c in conns if c["kind"] == "parallel_tap"]
        self.assertEqual(len(taps), 2)
        for t in taps:
            self.assertEqual(t["type"], "through")
            self.assertEqual(t["layers"], ["S1", "S2"])
            self.assertIn(t["net_from"], ("S_A", "S_B"))
            self.assertEqual(t["net_from"], t["net_to"])
        # interlayer annotation reflects the P1->P2 buried via
        self.assertEqual(by_name["P1"]["interlayer_connection"]["end"]["type"], "buried")
        self.assertEqual(by_name["P1"]["interlayer_connection"]["end"]["kind"], "series_link")
        self.assertEqual(by_name["S1"]["interlayer_connection"]["start"]["type"], "through")

        mmf = d["mmf"]
        self.assertEqual(mmf["basis"], "normalized_unit_primary_current")
        self.assertEqual([round(x, 9) for x in mmf["cumulative_sequence"]], [-1.0, 0.0, 1.0, 0.0])
        self.assertTrue(mmf["closes"])
        self.assertAlmostEqual(mmf["max_mmf_turns"], 1.0)
        self.assertEqual([z["order"] for z in mmf["zero_mmf_zones"]], [2, 4])
        self.assertEqual([round(r["mmf_at_turns"], 9) for r in mmf["layers"]], [-1.0, 1.0, 1.0, -1.0])

        eq = d["equivalent"]
        self.assertEqual(eq["primary_connection"], "series")
        self.assertEqual(eq["secondary_connection"], "parallel")
        self.assertEqual(eq["primary_turns"], 2.0)
        self.assertEqual(eq["secondary_turns"], 1.0)
        self.assertEqual(eq["turns_ratio"], 2.0)
        self.assertEqual(eq["rectifier"], "none")

        cbn = checks_by_name(d)
        self.assertEqual(cbn["legacy_connection_graph"]["status"], "PASS")
        self.assertIn("check_winding_graph", cbn["legacy_connection_graph"]["detail"])
        self.assertEqual(cbn["dowell_1d_screening"]["status"], "WARN")
        self.assertIn("UNVERIFIED", cbn["dowell_1d_screening"]["detail"])
        self.assertEqual(d["dowell"]["status"], "UNVERIFIED")
        self.assertFalse(d["provenance"]["solver_invoked"])
        for c in d["checks"]:
            self.assertIn(c["status"], ("PASS", "WARN", "FAIL"))
            self.assertIsInstance(c["detail"], str)
        self.assertFalse(any(c["status"] == "FAIL" for c in d["checks"]))

        loaded = assert_json_roundtrip(self, d)
        v = validate_winding_design(loaded)
        self.assertTrue(v["ok"])
        self.assertEqual(v["status"], d["status"])
        self.assertEqual([c["name"] for c in v["checks"]], [c["name"] for c in d["checks"]])

    def test_spps_string_does_not_fix_wiring_explicit_options(self):
        base = design_winding({}, {"layer_sequence": "SPPS"})
        alt = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "parallel"}, "S": {"connection": "series"}},
        })
        self.assertNotEqual(base["status"], "FAIL")
        self.assertNotEqual(alt["status"], "FAIL")
        self.assertEqual(alt["source"]["semantics"], "explicit_layers_and_or_wiring")
        self.assertNotIn("LAYER_SEQUENCE_ORDER_ONLY", alt["assumption_codes"])
        self.assertEqual(alt["equivalent"]["primary_connection"], "parallel")
        self.assertEqual(alt["equivalent"]["secondary_connection"], "series")
        self.assertEqual(alt["equivalent"]["primary_turns"], 1.0)
        self.assertEqual(alt["equivalent"]["secondary_turns"], 2.0)
        self.assertEqual(alt["equivalent"]["turns_ratio"], 0.5)
        alt_layers = {ly["name"]: ly for ly in alt["layers"]}
        self.assertEqual((alt_layers["P1"]["start_net"], alt_layers["P1"]["end_net"]), ("P_A", "P_B"))
        self.assertEqual((alt_layers["P2"]["start_net"], alt_layers["P2"]["end_net"]), ("P_A", "P_B"))
        self.assertEqual((alt_layers["S1"]["start_net"], alt_layers["S1"]["end_net"]), ("S_A", "S_J1"))
        self.assertEqual((alt_layers["S2"]["start_net"], alt_layers["S2"]["end_net"]), ("S_J1", "S_B"))
        self.assertEqual(alt_layers["P1"]["current_share"], 0.5)
        self.assertEqual(alt_layers["P1"]["voltage_share"], 1.0)
        self.assertEqual(alt_layers["S1"]["current_share"], 1.0)
        self.assertEqual(alt_layers["S1"]["voltage_share"], 0.5)
        # same SPPS order but different via/connection structure chosen by options
        alt_kinds = {(c["kind"], tuple(c["layers"])) for c in alt["connections"]}
        self.assertIn(("series_link", ("S1", "S2")), alt_kinds)
        self.assertIn(("parallel_tap", ("P1", "P2")), alt_kinds)
        base_kinds = {(c["kind"], tuple(c["layers"])) for c in base["connections"]}
        self.assertIn(("series_link", ("P1", "P2")), base_kinds)

        explicit_series_parallel = design_winding({}, {
            "layer_sequence": "SPPS",
            "primary_connection": "series",
            "secondary_connection": "parallel",
        })
        self.assertEqual(explicit_series_parallel["source"]["semantics"], "explicit_layers_and_or_wiring")
        self.assertNotIn("LAYER_SEQUENCE_ORDER_ONLY", explicit_series_parallel["assumption_codes"])
        # explicit wiring removes the default connection assumptions as well
        self.assertNotIn("DEFAULT_P_CONNECTION", explicit_series_parallel["assumption_codes"])
        self.assertNotIn("DEFAULT_S_CONNECTION", explicit_series_parallel["assumption_codes"])

    def test_explicit_connection_type_and_nets_reflected_in_output(self):
        # Same SPPS stack; explicit layer nets + explicit via type "through" for P1->P2.
        d = design_winding({}, {
            "layers": [
                {"name": "S1", "side": "S", "start_net": "S_A", "end_net": "S_B"},
                {"name": "P1", "side": "P", "start_net": "P_A", "end_net": "P_M"},
                {"name": "P2", "side": "P", "start_net": "P_M", "end_net": "P_B"},
                {"name": "S2", "side": "S", "start_net": "S_A", "end_net": "S_B"},
            ],
            "windings": {"P": {"connection": "custom"}, "S": {"connection": "parallel"}},
            "connections": [{"from": "P1.end", "to": "P2.start", "type": "through"}],
        })
        self.assertTrue(d["ok"], [c for c in d["checks"] if c["status"] == "FAIL"])
        series = [c for c in d["connections"] if c["kind"] == "series_link" and c["layers"] == ["P1", "P2"]]
        self.assertEqual(len(series), 1)
        self.assertEqual(series[0]["type"], "through")
        self.assertEqual(series[0]["explicit_type"], "through")
        self.assertEqual(series[0]["net_from"], "P_M")
        self.assertEqual(series[0]["net_to"], "P_M")
        by_name = {ly["name"]: ly for ly in d["layers"]}
        self.assertEqual((by_name["P1"]["start_net"], by_name["P1"]["end_net"]), ("P_A", "P_M"))
        self.assertEqual((by_name["P2"]["start_net"], by_name["P2"]["end_net"]), ("P_M", "P_B"))
        self.assertEqual(d["equivalent"]["turns_ratio"], 2.0)
        self.assertFalse(d["legacy_applicable"])
        self.assertNotIn("legacy_connection_graph", checks_by_name(d))


class TestSequencesLayersAndTable(unittest.TestCase):
    def test_layer_sequences_and_via_types(self):
        for seq in ["SPPS", "PSSP", "PSPS", "SPS", "PSP", "PPPSSS", "PSSPSP", "PSPSPSPS", "PS", "SPPS" * 4, "PS" * 8, "PS" * 10]:
            with self.subTest(seq=seq):
                d = design_winding({}, {
                    "layer_sequence": seq,
                    "primary_connection": "series",
                    "secondary_connection": "parallel",
                })
                self.assertTrue(d["ok"], [c for c in d["checks"] if c["status"] == "FAIL"])
                self.assertEqual(len(d["layers"]), len(seq))
                self.assertEqual([ly["order"] for ly in d["layers"]], list(range(1, len(seq) + 1)))
                self.assertEqual(d["coil"]["layer_count"], len(seq))
                self.assertEqual(d["mmf"]["closes"], True)
                for c in d["checks"]:
                    if c["name"] == "legacy_connection_graph":
                        self.assertEqual(c["status"], "PASS")
                t = winding_to_table(d)
                self.assertEqual(t["row_count"], len(seq))
                self.assertEqual(len(t["rows"]), len(seq))
                json.dumps(d, allow_nan=False)

    def test_layer_counts_4_to_16_and_extended(self):
        for count in [4, 6, 8, 10, 12, 14, 16, 20, 24]:
            seq = "PS" * (count // 2)
            with self.subTest(count=count):
                d = design_winding({}, {"layer_sequence": seq})
                self.assertTrue(d["ok"])
                self.assertEqual(len(d["layers"]), count)
                if count > 16:
                    self.assertTrue(any("Extended layer stack" in a for a in d["assumptions"]))
                self.assertTrue(d["mmf"]["closes"])

    def test_via_type_by_stack_span(self):
        expected = {"SPPS": "buried", "PSSP": "through", "PSPS": "blind"}
        for seq, vtype in expected.items():
            with self.subTest(seq=seq):
                d = design_winding({}, {
                    "layer_sequence": seq,
                    "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
                })
                p_links = [c for c in d["connections"] if c["kind"] == "series_link"]
                self.assertEqual(len(p_links), 1)
                self.assertEqual(p_links[0]["layers"], ["P1", "P2"])
                self.assertEqual(p_links[0]["type"], vtype)

    def test_custom_named_tokens_and_declared_symbols(self):
        d = design_winding({}, {
            "layer_sequence": "P1,S1,P2,S2",
            "primary_connection": "series",
            "secondary_connection": "parallel",
        })
        self.assertTrue(d["ok"])
        self.assertEqual([ly["name"] for ly in d["layers"]], ["P1", "S1", "P2", "S2"])
        self.assertEqual([ly["side"] for ly in d["layers"]], ["P", "S", "P", "S"])
        self.assertEqual([ly["start_net"] for ly in d["layers"]][0], "P_A")

        for seq in ["PRI,SEC,PRI,SEC", "PRISECPRISEC"]:
            with self.subTest(seq=seq):
                cfg = {
                    "layer_sequence": seq,
                    "windings": {
                        "PRI": {"side": "primary", "connection": "series"},
                        "SEC": {"side": "secondary", "connection": "parallel"},
                    },
                }
                d = design_winding({}, cfg)
                self.assertTrue(d["ok"], [c for c in d["checks"] if c["status"] == "FAIL"])
                self.assertEqual([ly["name"] for ly in d["layers"]], ["PRI1", "SEC1", "PRI2", "SEC2"])
                self.assertEqual([ly["winding_id"] for ly in d["layers"]], ["PRI", "SEC", "PRI", "SEC"])
                self.assertEqual(d["equivalent"]["primary_turns"], 2.0)
                self.assertEqual(d["equivalent"]["secondary_turns"], 1.0)

    def test_connection_mode_matrix(self):
        cases = [
            ("series", "parallel", 2.0, 1.0, 2.0),
            ("series", "series", 2.0, 2.0, 1.0),
            ("parallel", "series", 1.0, 2.0, 0.5),
            ("parallel", "parallel", 1.0, 1.0, 1.0),
        ]
        for p_conn, s_conn, np_, ns_, ratio in cases:
            with self.subTest(p=p_conn, s=s_conn):
                d = design_winding({}, {
                    "layer_sequence": "SPPS",
                    "windings": {
                        "P": {"connection": p_conn},
                        "S": {"connection": s_conn},
                    },
                })
                self.assertTrue(d["ok"], [c for c in d["checks"] if c["status"] == "FAIL"])
                eq = d["equivalent"]
                self.assertEqual(eq["primary_connection"], p_conn)
                self.assertEqual(eq["secondary_connection"], s_conn)
                self.assertEqual(eq["primary_turns"], np_)
                self.assertEqual(eq["secondary_turns"], ns_)
                self.assertEqual(eq["turns_ratio"], ratio)
                self.assertTrue(d["mmf"]["closes"])
                self.assertEqual(status_of(d, "legacy_connection_graph"), "PASS")
                for ly in d["layers"]:
                    if p_conn == "parallel" and ly["side"] == "P":
                        self.assertEqual(ly["current_share"], 0.5)
                        self.assertEqual(ly["voltage_share"], 1.0)
                    if p_conn == "series" and ly["side"] == "P":
                        self.assertEqual(ly["current_share"], 1.0)
                        self.assertEqual(ly["voltage_share"], 0.5)
                    if s_conn == "parallel" and ly["side"] == "S":
                        self.assertEqual(ly["current_share"], 0.5)
                        self.assertEqual(ly["voltage_share"], 1.0)
                    if s_conn == "series" and ly["side"] == "S":
                        self.assertEqual(ly["current_share"], 1.0)
                        self.assertEqual(ly["voltage_share"], 0.5)

    def test_multi_turn_layers_and_parallel_multiturn(self):
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "turns": 2},
                {"name": "P2", "side": "P", "turns": 1},
                {"name": "S1", "side": "S", "turns": 2},
                {"name": "S2", "side": "S", "turns": 2},
            ],
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
        })
        self.assertTrue(d["ok"], [c for c in d["checks"] if c["status"] == "FAIL"])
        self.assertEqual(d["windings"]["P"]["effective_turns"], 3.0)
        self.assertEqual(d["windings"]["S"]["effective_turns"], 2.0)
        self.assertEqual(d["equivalent"]["turns_ratio"], 1.5)
        self.assertEqual(status_of(d, "legacy_connection_graph"), "PASS")
        self.assertTrue(d["mmf"]["closes"])
        # P1 contributes 2 A-turn at 1 A, P2 contributes 1; S parallel layers 2 turns each share current
        mmf_rows = {r["name"]: r for r in d["mmf"]["layers"]}
        self.assertEqual(mmf_rows["P1"]["mmf_at_turns"], 2.0)
        self.assertEqual(mmf_rows["P2"]["mmf_at_turns"], 1.0)
        self.assertAlmostEqual(mmf_rows["S1"]["mmf_at_turns"], -1.5)
        self.assertEqual(mmf_rows["S1"]["signed_turns"], 2.0)
        # multi-turn layer => layer-resolved Dowell not applicable, classical only
        d2 = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "turns": 2},
                {"name": "P2", "side": "P", "turns": 1},
                {"name": "S1", "side": "S", "turns": 2},
                {"name": "S2", "side": "S", "turns": 2},
            ],
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "physical": dict(PHYSICAL),
        })
        self.assertEqual(d2["dowell"]["status"], "COMPUTED_CLASSICAL_ONLY")
        self.assertEqual(d2["dowell"]["layer_resolved"]["status"], "NOT_APPLICABLE")
        self.assertIsNotNone(d2["dowell"]["classical"]["f_r"])
        self.assertEqual(status_of(d2, "dowell_1d_screening"), "WARN")
        self.assertIn("DOWELL_LAYER_MODEL_NOT_APPLICABLE", codes_of(d2, "dowell_1d_screening"))
        self.assertTrue(d2["ok"])


class TestCenterTapAndRectifier(unittest.TestCase):
    def test_center_tap_auto_split_and_equivalent(self):
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "center_tap": True,
            "rectifier": "center-tap",
        })
        self.assertTrue(d["ok"], [c for c in d["checks"] if c["status"] == "FAIL"])
        by_name = {ly["name"]: ly for ly in d["layers"]}
        self.assertEqual((by_name["S1"]["start_net"], by_name["S1"]["end_net"]), ("S_A", "S_CT"))
        self.assertEqual((by_name["S2"]["start_net"], by_name["S2"]["end_net"]), ("S_CT", "S_B"))
        self.assertEqual(by_name["S1"]["current_share"], 1.0)
        self.assertEqual(by_name["S1"]["voltage_share"], 0.5)
        self.assertEqual(by_name["S2"]["voltage_share"], 0.5)
        ct = d["equivalent"]["secondary"]["center_tap"]
        self.assertTrue(ct["enabled"])
        self.assertEqual(ct["net"], "S_CT")
        self.assertEqual(ct["half_a_layers"], ["S1"])
        self.assertEqual(ct["half_b_layers"], ["S2"])
        self.assertEqual(ct["turns_per_half"], 1.0)
        self.assertEqual(ct["total_turns"], 2.0)
        self.assertTrue(ct["auto_split"])
        self.assertEqual(d["equivalent"]["secondary_turns"], 2.0)
        self.assertEqual(d["equivalent"]["turns_ratio"], 1.0)
        self.assertEqual(d["equivalent"]["turns_ratio_half"], 2.0)
        self.assertEqual(d["equivalent"]["rectifier"], "center-tap")
        self.assertIn("center-tapped", d["equivalent"]["rectifier_note"].lower())
        ct_conns = [c for c in d["connections"] if c["kind"] == "center_tap"]
        self.assertEqual(len(ct_conns), 1)
        self.assertEqual(ct_conns[0]["net_from"], "S_CT")
        self.assertEqual(ct_conns[0]["layers"], ["S1", "S2"])
        self.assertEqual(ct_conns[0]["type"], "through")
        self.assertIn("CENTER_TAP_AUTO_SPLIT", d["assumption_codes"])
        self.assertFalse(d["legacy_applicable"])
        self.assertIn("LEGACY_GRAPH_SKIPPED", d["assumption_codes"])
        self.assertEqual(status_of(d, "center_tap_validity"), "PASS")
        self.assertEqual(status_of(d, "rectifier_validity"), "PASS")
        # MMF modes both close
        modes = d["mmf"]["modes"]
        self.assertEqual(set(modes), {"half_a", "half_b"})
        self.assertTrue(modes["half_a"]["closes"])
        self.assertTrue(modes["half_b"]["closes"])
        self.assertEqual(d["mmf"]["mode_used"], "half_a")
        self.assertEqual([round(x, 9) for x in modes["half_a"]["cumulative_sequence"]], [-2.0, -1.0, 0.0, 0.0])
        self.assertEqual([round(x, 9) for x in modes["half_b"]["cumulative_sequence"]], [0.0, -1.0, -2.0, 0.0])
        loaded = assert_json_roundtrip(self, d)
        v = validate_winding_design(loaded)
        self.assertTrue(v["ok"], [c for c in v["checks"] if c["status"] == "FAIL"])
        self.assertNotIn("legacy_connection_graph", {c["name"] for c in v["checks"]})

    def test_center_tap_series_secondary_four_layers(self):
        d = design_winding({}, {
            "layer_sequence": "PPSSSS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "series"}},
            "center_tap": True,
            "rectifier": "center-tap",
        })
        self.assertTrue(d["ok"], [c for c in d["checks"] if c["status"] == "FAIL"])
        ct = d["equivalent"]["secondary"]["center_tap"]
        self.assertEqual(ct["half_a_layers"], ["S1", "S2"])
        self.assertEqual(ct["half_b_layers"], ["S3", "S4"])
        self.assertEqual(ct["half_a_turns"], 2.0)
        self.assertEqual(ct["half_b_turns"], 2.0)
        self.assertEqual(ct["total_turns"], 4.0)
        self.assertEqual(d["equivalent"]["primary_turns"], 2.0)
        self.assertEqual(d["equivalent"]["turns_ratio"], 0.5)
        self.assertEqual(d["equivalent"]["turns_ratio_half"], 1.0)
        self.assertTrue(d["mmf"]["modes"]["half_a"]["closes"])
        self.assertTrue(d["mmf"]["modes"]["half_b"]["closes"])
        self.assertEqual(status_of(d, "turns_consistency"), "PASS")
        # half paths: S1->S2->S_CT and S_CT->S3->S4
        by_name = {ly["name"]: ly for ly in d["layers"]}
        self.assertEqual(by_name["S2"]["end_net"], "S_CT")
        self.assertEqual(by_name["S3"]["start_net"], "S_CT")

    def test_center_tap_errors(self):
        # rectifier=center-tap without center tap
        d = design_winding({}, {"layer_sequence": "SPPS", "rectifier": "center-tap"})
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "center_tap_validity"), "FAIL")
        self.assertIn("CENTER_TAP_MISSING", codes_of(d, "center_tap_validity"))

        # odd number of secondary layers cannot be split
        d = design_winding({}, {"layer_sequence": "PSP", "center_tap": True, "rectifier": "center-tap"})
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "center_tap_validity"), "FAIL")
        self.assertIn("CENTER_TAP_INVALID", codes_of(d, "center_tap_validity"))
        self.assertTrue(any("even number" in c["detail"] for c in d["checks"] if c["name"] == "center_tap_validity"))

        # center tap on primary is invalid
        d = design_winding({}, {"layer_sequence": "SPPS", "center_tap": {"enabled": True, "winding": "P"}})
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "center_tap_validity"), "FAIL")
        self.assertIn("CENTER_TAP_INVALID", codes_of(d, "center_tap_validity"))

        # asymmetric halves (1 turn vs 2 turns)
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "turns": 1},
                {"name": "P2", "side": "P", "turns": 1},
                {"name": "S1", "side": "S", "turns": 1},
                {"name": "S2", "side": "S", "turns": 2},
            ],
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "center_tap": True,
        })
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "center_tap_validity"), "FAIL")
        self.assertIn("CENTER_TAP_ASYMMETRIC", codes_of(d, "center_tap_validity"))

        # explicit CT requested but CT net not connected to either half
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "start_net": "P_A", "end_net": "P_B"},
                {"name": "S1", "side": "S", "start_net": "S_A", "end_net": "S_B"},
                {"name": "S2", "side": "S", "start_net": "S_A", "end_net": "S_B"},
            ],
            "windings": {"P": {"connection": "custom"}, "S": {"connection": "custom"}},
            "center_tap": {"enabled": True, "winding": "S"},
            "rectifier": "center-tap",
        })
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "center_tap_validity"), "FAIL")
        self.assertIn("CENTER_TAP_MISSING", codes_of(d, "center_tap_validity"))

    def test_explicit_center_tap_nets_and_rectifier_variants(self):
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "start_net": "P_A", "end_net": "P_M"},
                {"name": "P2", "side": "P", "start_net": "P_M", "end_net": "P_B"},
                {"name": "S1", "side": "S", "start_net": "S_A", "end_net": "S_CT"},
                {"name": "S2", "side": "S", "start_net": "S_CT", "end_net": "S_B"},
            ],
            "windings": {"P": {"connection": "custom"}, "S": {"connection": "custom"}},
            "center_tap": {"enabled": True, "winding": "S"},
            "rectifier": "center-tap",
        })
        self.assertTrue(d["ok"], [c for c in d["checks"] if c["status"] == "FAIL"])
        ct = d["equivalent"]["secondary"]["center_tap"]
        self.assertEqual(ct["net"], "S_CT")
        self.assertEqual(ct["half_a_layers"], ["S1"])
        self.assertEqual(ct["half_b_layers"], ["S2"])
        self.assertEqual(ct["half_a_turns"], 1.0)
        self.assertEqual(ct["half_b_turns"], 1.0)
        self.assertFalse(ct["auto_split"])
        self.assertTrue(any(c["kind"] == "center_tap" for c in d["connections"]))
        self.assertEqual(status_of(d, "center_tap_validity"), "PASS")
        self.assertTrue(validate_winding_design(assert_json_roundtrip(self, d))["ok"])

        # full-bridge without CT
        d = design_winding({}, {"layer_sequence": "SPPS", "rectifier": "full-bridge"})
        self.assertTrue(d["ok"])
        self.assertEqual(d["equivalent"]["rectifier"], "full-bridge")
        self.assertIn("Full-bridge", d["equivalent"]["rectifier_note"])
        self.assertEqual(status_of(d, "rectifier_validity"), "PASS")
        self.assertEqual(status_of(d, "center_tap_validity"), "PASS")

        # center tap present but rectifier is full-bridge -> warning only
        d = design_winding({}, {"layer_sequence": "SPPS", "center_tap": True, "rectifier": "full-bridge"})
        self.assertTrue(d["ok"])
        self.assertEqual(status_of(d, "rectifier_validity"), "WARN")
        self.assertIn("CENTER_TAP_UNUSED_BY_FULL_BRIDGE", codes_of(d, "rectifier_validity"))
        self.assertEqual(status_of(d, "center_tap_validity"), "PASS")

        # invalid rectifier value
        d = design_winding({}, {"layer_sequence": "SPPS", "rectifier": "active-clamp"})
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "rectifier_validity"), "FAIL")
        self.assertIn("RECTIFIER_INVALID", codes_of(d, "rectifier_validity"))


class TestErrorsAndChecks(unittest.TestCase):
    def test_parallel_mismatch_and_polarity_errors(self):
        # parallel turns mismatch
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "turns": 1},
                {"name": "S1", "side": "S", "turns": 1},
                {"name": "S2", "side": "S", "turns": 2},
            ],
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
        })
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "parallel_balance"), "FAIL")
        self.assertIn("PARALLEL_TURNS_MISMATCH", codes_of(d, "parallel_balance"))
        self.assertEqual(status_of(d, "shorted_turn_loop"), "FAIL")
        self.assertIn("SHORTED_TURN_LOOP", codes_of(d, "shorted_turn_loop"))

        # parallel opposite polarity
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "turns": 1},
                {"name": "S1", "side": "S", "turns": 1},
                {"name": "S2", "side": "S", "turns": 1, "polarity": -1},
            ],
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
        })
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "parallel_balance"), "FAIL")
        self.assertIn("PARALLEL_POLARITY_MISMATCH", codes_of(d, "parallel_balance"))
        self.assertEqual(status_of(d, "dot_polarity"), "FAIL")
        self.assertIn("LAYER_POLARITY_MISMATCH", codes_of(d, "dot_polarity"))
        self.assertEqual(status_of(d, "shorted_turn_loop"), "FAIL")

        # entire winding reversed against default expected polarity
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "turns": 1, "polarity": -1},
                {"name": "P2", "side": "P", "turns": 1, "polarity": -1},
                {"name": "S1", "side": "S", "turns": 1},
                {"name": "S2", "side": "S", "turns": 1},
            ],
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
        })
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "dot_polarity"), "FAIL")
        self.assertIn("POLARITY_REVERSED", codes_of(d, "dot_polarity"))
        # declaring the inverted polarity makes it consistent
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "turns": 1, "polarity": -1},
                {"name": "P2", "side": "P", "turns": 1, "polarity": -1},
                {"name": "S1", "side": "S", "turns": 1, "polarity": -1},
                {"name": "S2", "side": "S", "turns": 1, "polarity": -1},
            ],
            "windings": {
                "P": {"connection": "series", "expected_polarity": -1},
                "S": {"connection": "parallel", "expected_polarity": -1},
            },
        })
        self.assertTrue(d["ok"], [c for c in d["checks"] if c["status"] == "FAIL"])
        self.assertEqual(status_of(d, "dot_polarity"), "PASS")

        # dot / polarity conflict and current_direction conflict
        d = design_winding({}, {"layers": [
            {"name": "P1", "side": "P", "polarity": 1, "dot": "end"},
            {"name": "S1", "side": "S"},
        ]})
        self.assertFalse(d["ok"])
        self.assertIn("POLARITY_CONFLICT", codes_of(d, "dot_polarity"))
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "current_direction": -1},
                {"name": "P2", "side": "P"},
                {"name": "S1", "side": "S"},
            ],
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
        })
        self.assertFalse(d["ok"])
        self.assertIn("CURRENT_DIRECTION_CONFLICT", codes_of(d, "dot_polarity"))

    def test_open_short_and_cross_winding_errors(self):
        # open winding: P3 is disconnected from P1-P2 + terminals
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "start_net": "P_A", "end_net": "P_M"},
                {"name": "P2", "side": "P", "start_net": "P_M", "end_net": "P_N"},
                {"name": "P3", "side": "P", "start_net": "P_X", "end_net": "P_B"},
                {"name": "S1", "side": "S", "start_net": "S_A", "end_net": "S_B"},
                {"name": "S2", "side": "S", "start_net": "S_A", "end_net": "S_B"},
            ],
            "windings": {"P": {"connection": "custom"}, "S": {"connection": "parallel"}},
        })
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "open_circuit"), "FAIL")
        self.assertIn("OPEN_CIRCUIT", codes_of(d, "open_circuit"))

        # dangling terminal (P_B has no layer)
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "start_net": "P_A", "end_net": "P_M"},
                {"name": "S1", "side": "S", "start_net": "S_A", "end_net": "S_B"},
            ],
            "windings": {"P": {"connection": "custom"}, "S": {"connection": "parallel"}},
        })
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "open_circuit"), "FAIL")
        self.assertTrue({"OPEN_CIRCUIT", "MISSING_TERMINAL"} <= codes_of(d, "open_circuit"))

        # cross-winding short: P and S share net P_SHORT
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "start_net": "P_A", "end_net": "P_SHORT"},
                {"name": "S1", "side": "S", "start_net": "S_A", "end_net": "P_SHORT"},
            ],
            "windings": {"P": {"connection": "custom"}, "S": {"connection": "custom"}},
        })
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "cross_winding_short"), "FAIL")
        self.assertIn("PRIMARY_SECONDARY_SHORT", codes_of(d, "cross_winding_short"))

        # cross-layer shorted-turn loop: P1-P2 series loop shorted end-to-start
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "start_net": "P_A", "end_net": "P_M"},
                {"name": "P2", "side": "P", "start_net": "P_M", "end_net": "P_B"},
                {"name": "S1", "side": "S", "start_net": "S_A", "end_net": "S_B"},
                {"name": "S2", "side": "S", "start_net": "S_A", "end_net": "S_B"},
            ],
            "windings": {"P": {"connection": "custom"}, "S": {"connection": "parallel"}},
            "connections": [{"from": "P1.start", "to": "P2.end", "type": "buried"}],
        })
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "shorted_turn_loop"), "FAIL")
        self.assertTrue({"SHORTED_TURN_LOOP", "SHORTED_TERMINAL"} <= codes_of(d, "shorted_turn_loop"))
        self.assertTrue(any("residual" not in x for x in [check(d, "shorted_turn_loop")["detail"]]))

        # same-layer short (start_net == end_net)
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "start_net": "P_A", "end_net": "P_A"},
                {"name": "S1", "side": "S", "start_net": "S_A", "end_net": "S_B"},
            ],
            "windings": {"P": {"connection": "custom"}, "S": {"connection": "parallel"}},
        })
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "shorted_turn_loop"), "FAIL")
        self.assertIn("LAYER_SELF_SHORT", codes_of(d, "shorted_turn_loop"))
        self.assertIn("SHORTED_TURN_LOOP", codes_of(d, "shorted_turn_loop"))

    def test_turns_mismatch_and_invalid_layer_specs(self):
        # expected_turns mismatch also caught by legacy graph checker
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series", "expected_turns": 3}, "S": {"connection": "parallel"}},
        })
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "turns_consistency"), "FAIL")
        self.assertIn("TURNS_MISMATCH", codes_of(d, "turns_consistency"))
        self.assertEqual(status_of(d, "legacy_connection_graph"), "FAIL")
        self.assertIn("TURNS_MISMATCH", codes_of(d, "legacy_connection_graph"))

        # turns_per_layer mismatch with explicit layer turns
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "turns": 1},
                {"name": "P2", "side": "P", "turns": 1},
                {"name": "S1", "side": "S", "turns": 1},
            ],
            "windings": {"P": {"connection": "series", "turns_per_layer": 2}, "S": {"connection": "parallel"}},
        })
        self.assertEqual(status_of(d, "turns_consistency"), "FAIL")
        self.assertIn("TURNS_MISMATCH", codes_of(d, "turns_consistency"))

        # expected turns ratio mismatch
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "expected_turns_ratio": 3.0,
        })
        self.assertEqual(status_of(d, "turns_consistency"), "FAIL")
        self.assertIn("TURNS_RATIO_MISMATCH", codes_of(d, "turns_consistency"))

        # illegal layer sequence / counts
        d = design_winding({}, {"layer_sequence": "P"})
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "layer_sequence_valid"), "FAIL")
        self.assertIn("LAYER_COUNT_TOO_SMALL", codes_of(d, "layer_sequence_valid"))
        d = design_winding({}, {"layer_sequence": ""})
        self.assertEqual(status_of(d, "layer_sequence_valid"), "FAIL")
        self.assertIn("NO_LAYERS", codes_of(d, "layer_sequence_valid"))
        d = design_winding({}, {"layer_sequence": "PSXP"})
        self.assertFalse(d["ok"])
        self.assertIn("INVALID_LAYER_TOKEN", codes_of(d, "layer_sequence_valid"))
        d = design_winding({}, {"layer_sequence": "PPPP"})
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "winding_sides_valid"), "FAIL")
        self.assertIn("MISSING_SECONDARY", codes_of(d, "winding_sides_valid"))
        d = design_winding({}, {})
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "layer_sequence_valid"), "FAIL")

        # sequence vs explicit layers mismatch
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "layers": [
                {"name": "P1", "side": "P"}, {"name": "S1", "side": "S"},
                {"name": "P2", "side": "P"}, {"name": "S2", "side": "S"},
            ],
        })
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "layers": [
                {"name": "P1", "side": "P"}, {"name": "S1", "side": "S"},
                {"name": "P2", "side": "P"}, {"name": "S2", "side": "S"},
            ],
        })
        self.assertFalse(d["ok"])
        self.assertIn("SEQUENCE_LAYER_MISMATCH", codes_of(d, "layer_sequence_valid"))

        # duplicate layer name
        d = design_winding({}, {"layers": [
            {"name": "P1", "side": "P"}, {"name": "P1", "side": "P"}, {"name": "S1", "side": "S"},
        ]})
        self.assertFalse(d["ok"])
        self.assertIn("DUPLICATE_LAYER_NAME", codes_of(d, "layer_sequence_valid"))

        # invalid turns
        for bad in (0, -1, "abc"):
            with self.subTest(bad=bad):
                d = design_winding({}, {"layers": [
                    {"name": "P1", "side": "P", "turns": bad}, {"name": "S1", "side": "S"},
                ]})
                self.assertFalse(d["ok"])
                self.assertEqual(status_of(d, "turns_valid"), "FAIL")
                self.assertIn("INVALID_TURNS", codes_of(d, "turns_valid"))

        # invalid connection value
        d = design_winding({}, {"layer_sequence": "SPPS", "windings": {"P": {"connection": "zigzag"}}})
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "winding_sides_valid"), "FAIL")
        self.assertIn("INVALID_CONNECTION", codes_of(d, "winding_sides_valid"))

    def test_each_check_has_positive_and_negative_case(self):
        # positive: every check PASS on a fully specified SPPS design with Dowell inputs
        pos = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "physical": dict(PHYSICAL),
        })
        self.assertEqual(pos["status"], "PASS", [c for c in pos["checks"] if c["status"] != "PASS"])
        self.assertEqual(pos["ok"], True)
        self.assertEqual(set(c["name"] for c in pos["checks"]), set(CHECK_NAMES))
        for c in pos["checks"]:
            self.assertEqual(c["status"], "PASS", c)

        p_fail = {}
        p_fail["layer_sequence_valid"] = design_winding({}, {"layer_sequence": "P"})
        p_fail["winding_sides_valid"] = design_winding({}, {"layer_sequence": "PPPP"})
        p_fail["turns_valid"] = design_winding({}, {"layers": [
            {"name": "P1", "side": "P", "turns": 0}, {"name": "S1", "side": "S"}]})
        p_fail["fractional_turns_policy"] = design_winding({}, {"layers": [
            {"name": "P1", "side": "P", "turns": 0.5}, {"name": "S1", "side": "S"}]})
        p_fail["turns_consistency"] = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series", "expected_turns": 3}, "S": {"connection": "parallel"}},
        })
        p_fail["open_circuit"] = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "start_net": "P_A", "end_net": "P_M"},
                {"name": "P2", "side": "P", "start_net": "P_X", "end_net": "P_B"},
                {"name": "S1", "side": "S", "start_net": "S_A", "end_net": "S_B"},
            ],
            "windings": {"P": {"connection": "custom"}, "S": {"connection": "parallel"}},
        })
        p_fail["cross_winding_short"] = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "start_net": "P_A", "end_net": "P_SHORT"},
                {"name": "S1", "side": "S", "start_net": "S_A", "end_net": "P_SHORT"},
            ],
            "windings": {"P": {"connection": "custom"}, "S": {"connection": "custom"}},
        })
        p_fail["shorted_turn_loop"] = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "start_net": "P_A", "end_net": "P_A"},
                {"name": "S1", "side": "S", "start_net": "S_A", "end_net": "S_B"},
            ],
            "windings": {"P": {"connection": "custom"}, "S": {"connection": "parallel"}},
        })
        p_fail["parallel_balance"] = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "turns": 1},
                {"name": "S1", "side": "S", "turns": 1},
                {"name": "S2", "side": "S", "turns": 2},
            ],
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
        })
        p_fail["dot_polarity"] = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P", "polarity": -1},
                {"name": "S1", "side": "S", "turns": 1},
            ],
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
        })
        p_fail["center_tap_validity"] = design_winding({}, {"layer_sequence": "SPPS", "rectifier": "center-tap"})
        p_fail["rectifier_validity"] = design_winding({}, {"layer_sequence": "SPPS", "rectifier": "bogus"})
        p_fail["mmf_window_balance"] = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "winding_currents_a": {"P": 10.0, "S": 5.0},
        })
        p_fail["legacy_connection_graph"] = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series", "expected_turns": 3}, "S": {"connection": "parallel"}},
        })
        p_fail["dowell_1d_screening"] = design_winding({}, {"layer_sequence": "SPPS"})
        for name in CHECK_NAMES:
            with self.subTest(check=name):
                self.assertIn(name, p_fail)
                c = check(p_fail[name], name)
                self.assertIn(c["status"], ("WARN", "FAIL"))
                self.assertFalse(p_fail[name]["ok"] and name not in ("mmf_window_balance", "dowell_1d_screening"))
        # fractional flagged is an explicit WARN case (not FAIL)
        frac_ok = design_winding({}, {"layers": [
            {"name": "P1", "side": "P", "turns": 0.5, "fractional": True},
            {"name": "S1", "side": "S", "turns": 1},
        ]})
        self.assertEqual(status_of(frac_ok, "fractional_turns_policy"), "WARN")
        self.assertTrue(frac_ok["ok"])
        self.assertTrue(any("UNVERIFIED" in a for a in frac_ok["assumptions"]))


class TestFractionalCenterTapDetails(unittest.TestCase):
    def test_fractional_turns_flagged_and_unflagged(self):
        layers = [
            {"name": "P1", "side": "P", "turns": 0.5, "fractional": True},
            {"name": "S1", "side": "S", "turns": 1},
        ]
        d = design_winding({}, {"layers": layers})
        self.assertTrue(d["ok"])
        self.assertEqual(status_of(d, "fractional_turns_policy"), "WARN")
        self.assertIn("FRACTIONAL_TURNS_ASSUMPTION", codes_of(d, "fractional_turns_policy"))
        self.assertIn("FRACTIONAL_TURNS_ASSUMPTION", d["assumption_codes"])
        self.assertTrue(d["layers"][0]["fractional"])
        self.assertTrue(d["layers"][0]["fractional_requested"])
        self.assertFalse(d["legacy_applicable"])
        self.assertIn("LEGACY_GRAPH_SKIPPED", d["assumption_codes"])
        self.assertTrue(any("UNVERIFIED" in w for w in d["warnings"]))
        self.assertTrue(any("Fractional turns" in a and "UNVERIFIED" in a for a in d["assumptions"]))
        loaded = assert_json_roundtrip(self, d)
        v = validate_winding_design(loaded)
        self.assertTrue(v["ok"])
        self.assertEqual(status_of(v, "fractional_turns_policy"), "WARN")

        layers_bad = [{"name": "P1", "side": "P", "turns": 0.5}, {"name": "S1", "side": "S", "turns": 1}]
        d = design_winding({}, {"layers": layers_bad})
        self.assertFalse(d["ok"])
        self.assertEqual(status_of(d, "fractional_turns_policy"), "FAIL")
        self.assertIn("FRACTIONAL_TURNS_UNFLAGGED", codes_of(d, "fractional_turns_policy"))
        self.assertTrue(any("0.5" in c["detail"] for c in d["checks"] if c["name"] == "fractional_turns_policy"))


class TestMMFCurrentsAndDowell(unittest.TestCase):
    def test_mmf_explicit_currents_and_unbalanced_warning(self):
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "physical": {
                "primary_current_rms_a": 10.0,
                "secondary_current_rms_a": 20.0,
            },
        })
        mmf = d["mmf"]
        self.assertEqual(mmf["basis"], "explicit_winding_currents")
        self.assertEqual(mmf["primary_current_a"], 10.0)
        self.assertEqual(mmf["winding_currents_a"], {"P": 10.0, "S": -20.0})
        self.assertEqual([round(x, 9) for x in mmf["cumulative_sequence"]], [-10.0, 0.0, 10.0, 0.0])
        self.assertAlmostEqual(mmf["max_mmf_turns"], 10.0)
        self.assertTrue(mmf["closes"])
        self.assertEqual(status_of(d, "mmf_window_balance"), "PASS")

        # unbalanced explicit winding currents -> MMF not closed, WARN
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "winding_currents_a": {"P": 10.0, "S": 5.0},
        })
        self.assertTrue(d["ok"])  # warning, not FAIL
        self.assertFalse(d["mmf"]["closes"])
        self.assertEqual(status_of(d, "mmf_window_balance"), "WARN")
        self.assertIn("MMF_NOT_CLOSED", codes_of(d, "mmf_window_balance"))
        self.assertTrue(any("MMF_NOT_CLOSED" in w for w in d["warnings"]))
        # cumulative: S1 +2.5, P1 +10, P2 +10, S2 +2.5 => ends at 25
        self.assertAlmostEqual(d["mmf"]["final_cumulative_mmf"], 25.0)

        # explicit per-layer currents used directly
        d = design_winding({}, {
            "layers": [
                {"name": "S1", "side": "S", "current_rms_a": -1.0},
                {"name": "P1", "side": "P", "current_rms_a": 1.0},
                {"name": "P2", "side": "P", "current_rms_a": 1.0},
                {"name": "S2", "side": "S", "current_rms_a": -1.0},
            ],
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
        })
        self.assertEqual(d["mmf"]["basis"], "explicit_layer_currents")
        self.assertEqual([round(x, 9) for x in d["mmf"]["cumulative_sequence"]], [-1.0, 0.0, 1.0, 0.0])
        self.assertTrue(d["mmf"]["closes"])
        self.assertEqual(status_of(d, "mmf_window_balance"), "PASS")

    def test_dowell_optional_computed_matches_engine(self):
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "physical": dict(PHYSICAL),
        })
        self.assertEqual(d["status"], "PASS")
        dw = d["dowell"]
        self.assertEqual(dw["status"], "COMPUTED")
        self.assertEqual(dw["model_level"], "L1_ANALYTICAL")
        self.assertFalse(dw["solver_invoked"])
        self.assertEqual(dw["missing"], [])
        self.assertEqual(dw["inputs"]["copper_thickness_m"], 0.0002)
        self.assertEqual(dw["inputs"]["frequency_hz"], 100000.0)
        self.assertEqual(dw["inputs"]["winding_currents_a"], {"P": 10.0, "S": -20.0})
        # cross-check against the existing Dowell engine directly
        expected_fr = dowell_foil_factor(0.0002, 100000.0, m_layers=4)
        self.assertAlmostEqual(dw["classical"]["f_r"], expected_fr, places=12)
        self.assertEqual(dw["classical"]["m_layers"], 4)
        self.assertGreater(dw["classical"]["f_r"], 1.0)
        # layer-resolved: stack order S1 -10 A, P1 +10 A, P2 +10 A, S2 -10 A
        foils = [
            FoilLayer("S1", 0.0002, 0.01, -10.0),
            FoilLayer("P1", 0.0002, 0.01, 10.0),
            FoilLayer("P2", 0.0002, 0.01, 10.0),
            FoilLayer("S2", 0.0002, 0.01, -10.0),
        ]
        expected_layer = foil_layer_sequence_loss(foils, 100000.0)
        lr = dw["layer_resolved"]
        self.assertEqual(lr["status"], "COMPUTED")
        self.assertEqual(lr["mode"], "nominal")
        self.assertAlmostEqual(lr["f_r_total"], expected_layer["f_r_total"], places=12)
        self.assertEqual(len(lr["layers"]), 4)
        self.assertEqual([r["order"] for r in lr["layers"]], [1, 2, 3, 4])
        self.assertEqual([r["name"] for r in lr["layers"]], ["S1", "P1", "P2", "S2"])
        for row, exp_row in zip(lr["layers"], expected_layer["layers"]):
            self.assertAlmostEqual(row["f_r"], exp_row["f_r"], places=12)
            self.assertAlmostEqual(row["p_ac_w_per_m"], exp_row["p_ac_w_per_m"], places=12)
        self.assertEqual(status_of(d, "dowell_1d_screening"), "PASS")
        assert_json_roundtrip(self, d)

    def test_dowell_missing_inputs_unverified_and_classical_only(self):
        # missing everything
        d = design_winding({}, {"layer_sequence": "SPPS"})
        self.assertEqual(d["dowell"]["status"], "UNVERIFIED")
        self.assertEqual(status_of(d, "dowell_1d_screening"), "WARN")
        self.assertIn("DOWELL_INPUTS_MISSING", codes_of(d, "dowell_1d_screening"))
        self.assertIn("UNVERIFIED", check(d, "dowell_1d_screening")["detail"])
        self.assertIsNone(d["dowell"]["classical"])
        self.assertIn("copper_thickness_m", d["dowell"]["missing"])
        self.assertIn("frequency_hz", d["dowell"]["missing"])
        self.assertTrue(any("currents" in m for m in d["dowell"]["missing"]))

        # missing only width
        partial = {k: v for k, v in PHYSICAL.items() if k != "copper_width_m"}
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "physical": partial,
        })
        self.assertEqual(d["dowell"]["status"], "UNVERIFIED")
        self.assertIn("copper_width_m", d["dowell"]["missing"])
        self.assertEqual(status_of(d, "dowell_1d_screening"), "WARN")

        # missing currents only
        no_curr = {k: v for k, v in PHYSICAL.items() if "current" not in k}
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "physical": no_curr,
        })
        self.assertEqual(d["dowell"]["status"], "UNVERIFIED")
        self.assertTrue(any("currents" in m for m in d["dowell"]["missing"]))

        # unbalanced explicit currents: classical computed, layer-resolved closed-window check rejects
        bad = dict(PHYSICAL)
        bad["winding_currents_a"] = {"P": 10.0, "S": 20.0}
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "physical": bad,
        })
        self.assertEqual(d["dowell"]["status"], "COMPUTED_CLASSICAL_ONLY")
        self.assertIsNotNone(d["dowell"]["classical"]["f_r"])
        self.assertEqual(d["dowell"]["layer_resolved"]["status"], "UNVERIFIED")
        self.assertEqual(status_of(d, "dowell_1d_screening"), "WARN")
        self.assertIn("DOWELL_LAYER_MODEL_NOT_APPLICABLE", codes_of(d, "dowell_1d_screening"))
        self.assertEqual(status_of(d, "mmf_window_balance"), "WARN")
        self.assertTrue(d["ok"])

    def test_primary_current_only_derives_secondary_and_ct_dowell(self):
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "physical": {
                "copper_thickness_m": 0.0002,
                "copper_width_m": 0.01,
                "frequency_hz": 100000.0,
                "primary_current_rms_a": 10.0,
            },
        })
        self.assertEqual(d["dowell"]["status"], "COMPUTED")
        self.assertEqual(d["dowell"]["inputs"]["current_basis"], "derived_secondary_currents")
        self.assertEqual(d["dowell"]["inputs"]["winding_currents_a"], {"P": 10.0, "S": -20.0})
        self.assertTrue(any("ampere-turn" in n.lower() for n in d["dowell"]["notes"]))

        # centre-tap layer-resolved Dowell uses half_a conduction mode and closes
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "center_tap": True,
            "rectifier": "center-tap",
            "physical": dict(PHYSICAL),
        })
        self.assertEqual(d["dowell"]["status"], "COMPUTED")
        lr = d["dowell"]["layer_resolved"]
        self.assertEqual(lr["status"], "COMPUTED")
        self.assertEqual(lr["mode"], "half_a")
        self.assertEqual(lr["layers"][0]["name"], "S1")
        self.assertAlmostEqual(lr["layers"][0]["i_rms_a"], -20.0)
        self.assertAlmostEqual(lr["layers"][3]["i_rms_a"], 0.0)
        self.assertIsNone(lr["layers"][3]["f_r"])  # zero-current layer: undefined, serialized as null
        self.assertEqual(status_of(d, "dowell_1d_screening"), "PASS")

    def test_project_pm020_winding_spec_style_input(self):
        project = {
            "winding": {
                "layers": "SPPS",
                "turns_per_layer": 1,
                "winding_connections": ["series", "parallel"],
                "foil_m": 0.0002,
                "frequency_hz": 100000.0,
                "primary_load_rms_a": 10.0,
                "secondary_load_rms_a": 20.0,
            },
        }
        d = design_winding(project)
        self.assertEqual([ly["name"] for ly in d["layers"]], ["S1", "P1", "P2", "S2"])
        self.assertEqual(d["equivalent"]["primary_connection"], "series")
        self.assertEqual(d["equivalent"]["secondary_connection"], "parallel")
        self.assertEqual(d["equivalent"]["turns_ratio"], 2.0)
        self.assertEqual(d["dowell"]["status"], "UNVERIFIED")
        self.assertIn("copper_width_m", d["dowell"]["missing"])
        self.assertEqual(d["mmf"]["winding_currents_a"], {"P": 10.0, "S": -20.0})
        self.assertTrue(d["ok"])

    def test_project_nested_config_param_units_and_option_precedence(self):
        project = {
            "winding": {"layer_sequence": "PSSP"},
            "requirements": {
                "copper_thickness_mm": {"value": 0.2, "unit": "mm"},
                "copper_width_mm": {"value": 10.0, "unit": "mm"},
                "frequency_khz": {"value": 100.0, "unit": "kHz"},
                "primary_current_rms_a": {"value": 5.0, "unit": "A"},
                "secondary_current_rms_a": {"value": 10.0, "unit": "A"},
            },
        }
        d = design_winding(project)
        self.assertEqual([ly["name"] for ly in d["layers"]], ["P1", "S1", "S2", "P2"])
        self.assertEqual(d["dowell"]["status"], "COMPUTED")
        self.assertAlmostEqual(d["dowell"]["inputs"]["copper_thickness_m"], 0.0002)
        self.assertAlmostEqual(d["dowell"]["inputs"]["copper_width_m"], 0.010)
        self.assertAlmostEqual(d["dowell"]["inputs"]["frequency_hz"], 100000.0)
        self.assertEqual(d["mmf"]["winding_currents_a"], {"P": 5.0, "S": -10.0})
        # options override project winding sequence
        d2 = design_winding(project, {"layer_sequence": "SPPS"})
        self.assertEqual([ly["name"] for ly in d2["layers"]], ["S1", "P1", "P2", "S2"])


class TestGroupsValidateTableAndSafety(unittest.TestCase):
    def test_multi_group_design(self):
        d = design_winding({}, {
            "groups": [
                {"id": "T1", "layer_sequence": "SPPS"},
                {"id": "T2", "layer_sequence": "PSSP", "primary_connection": "series", "secondary_connection": "series"},
            ],
        })
        self.assertTrue(d["ok"], [c for c in d["checks"] if c["status"] == "FAIL"])
        self.assertEqual(len(d["groups"]), 2)
        self.assertEqual(d["source"]["group_ids"], ["T1", "T2"])
        self.assertEqual(len(d["layers"]), 8)
        self.assertEqual([ly["order"] for ly in d["layers"]], list(range(1, 9)))
        self.assertEqual([ly["group"] for ly in d["layers"]], ["T1"] * 4 + ["T2"] * 4)
        t1_nets = {ly["start_net"] for ly in d["layers"][:4]} | {ly["end_net"] for ly in d["layers"][:4]}
        t2_nets = {ly["start_net"] for ly in d["layers"][4:]} | {ly["end_net"] for ly in d["layers"][4:]}
        self.assertTrue(all(n.startswith("T1:") for n in t1_nets))
        self.assertTrue(all(n.startswith("T2:") for n in t2_nets))
        self.assertFalse(t1_nets & t2_nets)
        self.assertIn("T1:P", d["windings"])
        self.assertIn("T2:S", d["windings"])
        self.assertEqual(set(d["equivalent"]["groups"]), {"T1", "T2"})
        self.assertEqual(d["equivalent"]["groups"]["T1"]["turns_ratio"], 2.0)
        self.assertEqual(d["equivalent"]["groups"]["T2"]["turns_ratio"], 1.0)
        self.assertEqual(set(d["mmf"]["by_group"]), {"T1", "T2"})
        self.assertEqual(d["coil"]["group_count"], 2)
        self.assertEqual(d["coil"]["layer_count"], 8)
        self.assertEqual(len(d["checks"]), 30)  # 15 checks per group
        for g in d["groups"]:
            self.assertEqual([c["name"] for c in g["checks"]], CHECK_NAMES)
            self.assertEqual(g["status"], "PASS_WITH_WARNINGS")
        loaded = assert_json_roundtrip(self, d)
        v = validate_winding_design(loaded)
        self.assertTrue(v["ok"], [c for c in v["checks"] if c["status"] == "FAIL"])
        self.assertEqual(v["group_count"], 2)
        # tamper second group (flip secondary layer polarity)
        t = json.loads(json.dumps(d))
        t["groups"][1]["layers"][1]["polarity"] = -1
        v = validate_winding_design(t)
        self.assertFalse(v["ok"])
        self.assertTrue(any(c["name"] == "dot_polarity" and c["status"] == "FAIL" for c in v["checks"]))
        table = winding_to_table(loaded)
        self.assertEqual(table["row_count"], 8)

    def test_multi_group_per_group_physical_and_dowell(self):
        d = design_winding({}, {
            "groups": [
                {
                    "id": "T1", "layer_sequence": "SPPS",
                    "primary_connection": "series", "secondary_connection": "parallel",
                    "physical": dict(PHYSICAL),
                },
                {"id": "T2", "layer_sequence": "PSSP"},
            ],
        })
        self.assertTrue(d["ok"])
        self.assertEqual(d["groups"][0]["dowell"]["status"], "COMPUTED")
        self.assertEqual(d["groups"][0]["status"], "PASS")
        self.assertEqual(d["groups"][1]["dowell"]["status"], "UNVERIFIED")
        self.assertEqual(d["groups"][1]["status"], "PASS_WITH_WARNINGS")
        self.assertEqual(d["dowell"]["status"], "UNVERIFIED")
        self.assertFalse(d["dowell"]["solver_invoked"])
        self.assertTrue(validate_winding_design(assert_json_roundtrip(self, d))["ok"])

    def test_validate_roundtrip_and_tamper_detection(self):
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series", "expected_turns": 2}, "S": {"connection": "parallel"}},
        })
        loaded = assert_json_roundtrip(self, d)
        v = validate_winding_design(loaded)
        self.assertTrue(v["ok"])
        self.assertEqual(v["kind"], "winding_design_validation")
        self.assertEqual(v["hardware_status"], "NOT_RELEASED")
        self.assertEqual([c["name"] for c in v["checks"]], CHECK_NAMES)

        # tamper parallel turns
        t = json.loads(json.dumps(d))
        t["layers"][3]["turns"] = 2
        v = validate_winding_design(t)
        self.assertFalse(v["ok"])
        self.assertEqual(status_of(v, "parallel_balance"), "FAIL")
        self.assertIn("PARALLEL_TURNS_MISMATCH", codes_of(v, "parallel_balance"))
        self.assertEqual(status_of(v, "legacy_connection_graph"), "FAIL")

        # tamper polarity
        t = json.loads(json.dumps(d))
        t["layers"][2]["polarity"] = -1
        v = validate_winding_design(t)
        self.assertFalse(v["ok"])
        self.assertEqual(status_of(v, "dot_polarity"), "FAIL")

        # tamper net assignment -> cross-winding short
        t = json.loads(json.dumps(d))
        t["layers"][0]["start_net"] = "P_A"
        v = validate_winding_design(t)
        self.assertFalse(v["ok"])
        self.assertEqual(status_of(v, "cross_winding_short"), "FAIL")
        self.assertIn("PRIMARY_SECONDARY_SHORT", codes_of(v, "cross_winding_short"))

        # tamper expected turns metadata
        t = json.loads(json.dumps(d))
        t["windings"]["P"]["expected_turns"] = 3
        v = validate_winding_design(t)
        self.assertFalse(v["ok"])
        self.assertEqual(status_of(v, "turns_consistency"), "FAIL")
        self.assertIn("TURNS_MISMATCH", codes_of(v, "turns_consistency"))

        # invalid input type
        v = validate_winding_design("not-a-design")
        self.assertFalse(v["ok"])
        self.assertEqual(v["status"], "FAIL")

    def test_winding_to_table_schema(self):
        d = design_winding({}, {"layer_sequence": "PPSS"})
        table = winding_to_table(d)
        for col in ("group", "order", "name", "side", "winding_id", "turns", "start_net", "end_net",
                    "current_direction", "polarity", "dot", "dot_net", "z_role", "current_share",
                    "voltage_share", "share_status", "interlayer_start_type", "interlayer_end_type"):
            self.assertIn(col, table["columns"])
        self.assertEqual(table["row_count"], 4)
        rows = {r["name"]: r for r in table["rows"]}
        self.assertEqual([rows[n]["order"] for n in ("P1", "P2", "S1", "S2")], [1, 2, 3, 4])
        self.assertEqual(rows["P1"]["side"], "P")
        self.assertEqual(rows["S1"]["side"], "S")
        self.assertEqual(rows["P2"]["turns"], 1.0)
        self.assertEqual(rows["P1"]["start_net"], "P_A")
        self.assertEqual(rows["P1"]["end_net"], "P_J1")
        self.assertEqual(rows["P1"]["z_role"], "top")
        self.assertEqual(rows["S2"]["z_role"], "bottom")
        self.assertEqual(rows["P1"]["dot"], "start")
        json.dumps(table, allow_nan=False)
        self.assertEqual(winding_to_table("bad"), {"columns": [], "rows": [], "row_count": 0})

    def test_explicit_connection_graph_chain_parallel_binds_terminals(self):
        d = design_winding({}, {
            "layers": [
                {"name": "P1", "side": "P"}, {"name": "P2", "side": "P"},
                {"name": "P3", "side": "P"}, {"name": "S1", "side": "S"}, {"name": "S2", "side": "S"},
            ],
            "windings": {"P": {"connection": "custom"}, "S": {"connection": "custom"}},
            "connections": [
                {"kind": "series", "layers": ["P1", "P2", "P3"], "type": "buried"},
                {"kind": "parallel", "layers": ["S1", "S2"]},
            ],
        })
        self.assertTrue(d["ok"], [c for c in d["checks"] if c["status"] == "FAIL"])
        self.assertIn("EXPLICIT_TERMINALS_BOUND", d["assumption_codes"])
        self.assertEqual(d["windings"]["P"]["effective_turns"], 3.0)
        self.assertEqual(d["windings"]["S"]["effective_turns"], 1.0)
        self.assertEqual(d["equivalent"]["turns_ratio"], 3.0)
        by_name = {ly["name"]: ly for ly in d["layers"]}
        self.assertEqual((by_name["P1"]["start_net"], by_name["P1"]["end_net"]), ("P_A", "P1.end"))
        self.assertEqual((by_name["P3"]["start_net"], by_name["P3"]["end_net"]), ("P2.end", "P_B"))
        self.assertEqual((by_name["S1"]["start_net"], by_name["S1"]["end_net"]), ("S_A", "S_B"))
        series = [c for c in d["connections"] if c["kind"] == "series_link"]
        self.assertEqual(len(series), 2)
        self.assertTrue(all(c["type"] == "buried" and c["explicit_type"] == "buried" for c in series))
        self.assertTrue(d["mmf"]["closes"])
        self.assertEqual([round(x, 9) for x in d["mmf"]["cumulative_sequence"]], [1.0, 2.0, 3.0, 1.5, 0.0])
        self.assertFalse(d["legacy_applicable"])
        self.assertTrue(validate_winding_design(assert_json_roundtrip(self, d))["ok"])

    def test_no_solver_imports_or_calls(self):
        import ast
        tree = ast.parse(inspect.getsource(wd))
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.append(node.module or "")
        joined = " ".join(imported)
        for forbidden in (
            "planarmag.solvers.femm", "planarmag.solvers.maxwell", "planarmag.solvers.plecs",
            "subprocess", "requests", "urllib", "socket", "http.client",
        ):
            self.assertNotIn(forbidden, joined)
        self.assertIn("planarmag.solvers.dowell.engine", imported)
        self.assertIn("planarmag.winding.graph", imported)
        for name in ("system", "popen", "urlopen", "socket", "connect"):
            self.assertFalse(hasattr(wd, name))
        d = design_winding({}, {
            "layer_sequence": "SPPS",
            "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
            "physical": dict(PHYSICAL),
        })
        self.assertFalse(d["provenance"]["solver_invoked"])
        self.assertFalse(d["dowell"]["solver_invoked"])
        self.assertEqual(d["dowell"]["model_level"], "L1_ANALYTICAL")
        self.assertEqual(d["hardware_status"], "NOT_RELEASED")
        self.assertIn("NOT_RELEASED", json.dumps(d["provenance"]))


if __name__ == "__main__":
    unittest.main()
