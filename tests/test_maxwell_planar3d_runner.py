"""Offline tests for the Maxwell 3D planar multi-layer winding coupon runner (dry-run).

No Ansys Electronics Desktop session is started, no ``ansys.aedt.core`` or ``pyaedt``
module is imported, and no solver result is produced.  The tests cover configuration
validation, geometry/spacing, the PyAEDT 1.9 geometry plan (all ``executed=False`` and
no solve call), the dry-run result, the ``execute=True`` scaffold and consistency of
the 4P4S block / interleaved layer orders with ``planarmag.winding.synthesis``.
"""

from __future__ import annotations

import builtins
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from planarmag.analytical.conductor import skin_depth
from planarmag.solvers.maxwell import planar3d_runner as runner
from planarmag.solvers.maxwell.planar3d_runner import (
    ARTIFACT_SIZE_LIMIT_BYTES,
    PLAN_FILENAME,
    STATUS_DRY_RUN,
    STATUS_DRY_RUN_PLAN,
    STATUS_EXECUTE_SCAFFOLD,
    PlanarWinding3DConfig,
    build_4p4s_study_configs,
    build_planar3d_study_artifact,
    make_4p4s_config,
    run_planar3d_simulation,
)

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "src" / "planarmag" / "solvers" / "maxwell" / "planar3d_runner.py"
ARTIFACT_PATH = ROOT / "artifacts" / "maxwell_planar3d_plan.json"
NAN = float("nan")
INF = float("inf")


class PlanarAssertMixin:
    def assertAllExecutedFalse(self, value, path="$"):  # noqa: N802 - unittest style
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "executed":
                    self.assertIs(item, False, f"{path}.{key} must be False")
                self.assertAllExecutedFalse(item, f"{path}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                self.assertAllExecutedFalse(item, f"{path}[{index}]")

    def assertJsonRoundTrip(self, value, msg=""):  # noqa: N802 - unittest style
        text = json.dumps(value, allow_nan=False)
        self.assertEqual(json.loads(text), value, msg)
        return text


# ---------------------------------------------------------------------------
# 1. Configuration defaults / derived quantities
# ---------------------------------------------------------------------------
class TestPlanarWinding3DConfigDefaults(PlanarAssertMixin, unittest.TestCase):
    def test_default_config_is_valid_and_derived_values_are_consistent(self):
        cfg = PlanarWinding3DConfig()
        self.assertEqual(cfg.n_layers, 8)
        self.assertEqual(cfg.layer_sequence, "PPPPSSSS")
        self.assertEqual(cfg.layer_ids, ("P1", "P2", "P3", "P4", "S1", "S2", "S3", "S4"))
        self.assertEqual(cfg.layer_local_indices, (1, 2, 3, 4, 1, 2, 3, 4))
        self.assertEqual(cfg.n_primary_layers, 4)
        self.assertEqual(cfg.n_secondary_layers, 4)
        self.assertEqual(cfg.winding_connections, ("series", "series"))
        self.assertEqual(cfg.turns_per_layer, (1, 1))
        self.assertEqual(cfg.primary_total_turns, 4)
        self.assertEqual(cfg.secondary_total_turns, 4)
        self.assertEqual(cfg.primary_current_rms_a, 10.0)
        self.assertEqual(cfg.secondary_current_rms_a, -10.0)
        self.assertEqual(cfg.secondary_current_source, "derived_from_ampere_turn_balance")
        self.assertAlmostEqual(cfg.ampere_turn_balance_a_turns, 0.0, places=12)
        self.assertEqual(cfg.layer_current_signs, (1, 1, 1, 1, -1, -1, -1, -1))
        self.assertEqual(cfg.layer_current_magnitudes_a, (10.0,) * 8)
        self.assertEqual(cfg.layer_signed_currents_a, (10.0,) * 4 + (-10.0,) * 4)
        self.assertAlmostEqual(cfg.net_layer_current_a, 0.0, places=12)
        self.assertTrue(cfg.magnetic_window_closed_1d)
        self.assertEqual(cfg.excitation_mode, "series_current")
        self.assertEqual(cfg.reversed_layers, ())

        self.assertEqual(cfg.geometry_mode, "solid_plate")
        self.assertAlmostEqual(cfg.copper_thickness_m, 70.0e-6, places=15)
        self.assertAlmostEqual(cfg.dielectric_thickness_m, 100.0e-6, places=15)
        self.assertAlmostEqual(cfg.layer_pitch_m, 170.0e-6, places=15)
        # 8 * 70 um + 7 * 100 um = 1260 um
        self.assertAlmostEqual(cfg.stack_height_m, 1.26e-3, places=15)
        self.assertAlmostEqual(cfg.stack_height_mm, 1.26, places=12)
        self.assertAlmostEqual(cfg.effective_copper_width_m, 10.0e-3, places=15)
        self.assertEqual(cfg.frequencies_hz, (100.0e3, 200.0e3, 300.0e3, 400.0e3))
        self.assertEqual(cfg.frequencies_khz, [100.0, 200.0, 300.0, 400.0])
        self.assertEqual(cfg.frequency_step_hz, 100.0e3)
        self.assertAlmostEqual(cfg.rho_ohm_m, 1.0 / 58.0e6, places=18)
        self.assertEqual(cfg.live_region_pad_mm(), [0.0, 0.0, 10.0, 10.0, 10.0, 10.0])

    def test_to_dict_is_json_serializable_and_keeps_si_fields(self):
        cfg = PlanarWinding3DConfig(n_layers=4, layer_sequence="PSPS")
        data = cfg.to_dict()
        self.assertEqual(data["n_layers"], 4)
        self.assertEqual(data["layer_sequence"], "PSPS")
        self.assertEqual(data["winding_connections"], ["series", "series"])
        self.assertEqual(data["turns_per_layer"], [1, 1])
        self.assertEqual(data["frequencies_hz"], [100.0e3, 200.0e3, 300.0e3, 400.0e3])
        self.assertEqual(data["secondary_current_rms_a"], -10.0)
        self.assertIsNone(data["strip_width_m"])
        self.assertIsNone(data["strip_gap_m"])
        self.assertJsonRoundTrip(data)
        # Unknown keyword is rejected by the dataclass.
        with self.assertRaises(TypeError):
            PlanarWinding3DConfig(not_a_field=1)  # type: ignore[call-arg]

    def test_two_and_four_layer_supported_configs(self):
        for n_layers, sequence in (
            (2, "PS"),
            (2, "SP"),
            (4, "PPSS"),
            (4, "PSPS"),
            (4, "PSSP"),
            (4, "PPPS"),
            (8, "PSPSPSPS"),
            (8, "PPPSSSSP"),
        ):
            with self.subTest(n_layers=n_layers, sequence=sequence):
                cfg = PlanarWinding3DConfig(n_layers=n_layers, layer_sequence=sequence)
                self.assertEqual(cfg.n_layers, n_layers)
                self.assertEqual(len(cfg.layer_ids), n_layers)
                self.assertEqual(cfg.n_primary_layers, sequence.count("P"))
                self.assertEqual(cfg.n_secondary_layers, sequence.count("S"))
                self.assertAlmostEqual(cfg.net_layer_current_a, 0.0, places=12)
                self.assertTrue(cfg.magnetic_window_closed_1d)
                self.assertTrue(cfg.non_overlap_check()["ok"])
        self.assertEqual(
            PlanarWinding3DConfig(n_layers=2, layer_sequence="SP").layer_ids,
            ("S1", "P1"),
        )


# ---------------------------------------------------------------------------
# 2. Validation: layer count / order / connections / turns / currents
# ---------------------------------------------------------------------------
class TestLayerSequenceAndCurrentValidation(unittest.TestCase):
    def test_invalid_layer_counts_rejected(self):
        for bad in (0, -1, 1, 3, 5, 6, 7, 9, 10, 16, 2.0, 8.0, True, False, "8", None):
            with self.subTest(n_layers=bad):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(n_layers=bad)  # type: ignore[arg-type]

    def test_invalid_layer_sequences_rejected(self):
        bad_cases = [
            {"n_layers": 8, "layer_sequence": ""},
            {"n_layers": 8, "layer_sequence": "PPPPSSS"},  # 7 symbols for 8 layers
            {"n_layers": 8, "layer_sequence": "PPPPSSSSS"},
            {"n_layers": 4, "layer_sequence": "PPPPSSSS"},  # mismatch
            {"n_layers": 8, "layer_sequence": "PPPPPPPP"},  # no S
            {"n_layers": 8, "layer_sequence": "SSSSSSSS"},  # no P
            {"n_layers": 8, "layer_sequence": "PPPPSSSX"},  # unknown symbol
            {"n_layers": 8, "layer_sequence": "ppppssss"},  # lowercase
            {"n_layers": 8, "layer_sequence": "P P P P S S S S"},
            {"n_layers": 4, "layer_sequence": ["P", "P", "S", "S"]},
            {"n_layers": 4, "layer_sequence": None},
            {"n_layers": 2, "layer_sequence": "PSX"},
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(**kwargs)

    def test_winding_connections_and_parallel_current_split(self):
        both = PlanarWinding3DConfig(
            n_layers=4, layer_sequence="PSPS", winding_connections=("parallel", "parallel")
        )
        self.assertEqual(both.primary_total_turns, 1)
        self.assertEqual(both.secondary_total_turns, 1)
        self.assertEqual(both.secondary_current_rms_a, -10.0)
        # Two P layers share 10 A -> 5 A each; two S layers share -10 A -> -5 A each.
        self.assertEqual(both.layer_current_magnitudes_a, (5.0, 5.0, 5.0, 5.0))
        self.assertEqual(both.layer_signed_currents_a, (5.0, -5.0, 5.0, -5.0))
        self.assertAlmostEqual(both.net_layer_current_a, 0.0, places=12)
        self.assertTrue(both.magnetic_window_closed_1d)

        p_parallel_s_series = PlanarWinding3DConfig(
            n_layers=4, layer_sequence="PPSS", winding_connections=("parallel", "series")
        )
        # N_p = 1, N_s = 2 -> I_s = -1*10/2 = -5 A; P layers split 10/2 = 5 A.
        self.assertEqual(p_parallel_s_series.secondary_current_rms_a, -5.0)
        self.assertEqual(p_parallel_s_series.layer_signed_currents_a, (5.0, 5.0, -5.0, -5.0))
        self.assertAlmostEqual(p_parallel_s_series.net_layer_current_a, 0.0, places=12)

        p_series_s_parallel = PlanarWinding3DConfig(
            n_layers=4, layer_sequence="PPSS", winding_connections=("series", "parallel")
        )
        # N_p = 2, N_s = 1 -> I_s = -2*10/1 = -20 A; S layers split -20/2 = -10 A.
        self.assertEqual(p_series_s_parallel.secondary_current_rms_a, -20.0)
        self.assertEqual(p_series_s_parallel.layer_signed_currents_a, (10.0, 10.0, -10.0, -10.0))
        self.assertAlmostEqual(p_series_s_parallel.net_layer_current_a, 0.0, places=12)

        for bad in (("series",), ("series", "both"), ("SERIES", "series"), "series", None, (1, 1), {"P": "series"}):
            with self.subTest(winding_connections=bad):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(winding_connections=bad)  # type: ignore[arg-type]

    def test_turns_per_layer_must_be_one_for_simplified_coupon(self):
        for bad in ((2, 1), (1, 2), (0, 1), (1, -1), (True, 1), (1.0, 1), (1,), (1, 1, 1), "11", None):
            with self.subTest(turns_per_layer=bad):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(turns_per_layer=bad)  # type: ignore[arg-type]
        with self.assertRaises(ValueError) as ctx:
            PlanarWinding3DConfig(turns_per_layer=(2, 1))
        self.assertIn("multi-turn", str(ctx.exception).lower())

    def test_explicit_and_derived_secondary_current_ampere_turn_balance(self):
        default = PlanarWinding3DConfig(primary_current_rms_a=10.0)
        self.assertEqual(default.secondary_current_rms_a, -10.0)

        explicit = PlanarWinding3DConfig(primary_current_rms_a=10.0, secondary_current_rms_a=-10.0)
        self.assertEqual(explicit.secondary_current_rms_a, -10.0)
        self.assertEqual(explicit.secondary_current_source, "explicit_checked_against_ampere_turn_balance")

        # Same ratio within 1e-6 relative tolerance is accepted.
        near = PlanarWinding3DConfig(primary_current_rms_a=10.0, secondary_current_rms_a=-10.0 * (1.0 + 1.0e-9))
        self.assertAlmostEqual(near.ampere_turn_balance_a_turns, 0.0, places=6)

        for bad_secondary in (-9.0, -10.1, 10.0, 0.0, NAN, INF, -INF, True, "-10"):
            with self.subTest(secondary=bad_secondary):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(primary_current_rms_a=10.0, secondary_current_rms_a=bad_secondary)  # type: ignore[arg-type]
        with self.assertRaises(ValueError) as ctx:
            PlanarWinding3DConfig(primary_current_rms_a=10.0, secondary_current_rms_a=-9.0)
        self.assertIn("ampere-turn", str(ctx.exception))

        # Negative primary current reverses every sign; derived secondary follows.
        reversed_primary = PlanarWinding3DConfig(primary_current_rms_a=-10.0)
        self.assertEqual(reversed_primary.secondary_current_rms_a, 10.0)
        self.assertEqual(reversed_primary.layer_current_signs, (-1, -1, -1, -1, 1, 1, 1, 1))
        self.assertAlmostEqual(reversed_primary.net_layer_current_a, 0.0, places=12)

        # Parallel windings change the total-turn ratio used for ampere-turn balance.
        mixed = PlanarWinding3DConfig(
            n_layers=4, layer_sequence="PPSS", winding_connections=("parallel", "series"),
            primary_current_rms_a=10.0, secondary_current_rms_a=-5.0,
        )
        self.assertEqual(mixed.secondary_current_source, "explicit_checked_against_ampere_turn_balance")

    def test_invalid_primary_currents_rejected(self):
        for bad in (0, 0.0, NAN, INF, -INF, True, "10", None):
            with self.subTest(primary=bad):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(primary_current_rms_a=bad)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. Validation: geometry / thickness / overlap / strip array / excitation mode
# ---------------------------------------------------------------------------
class TestGeometryValidation(unittest.TestCase):
    def test_invalid_copper_and_dielectric_thickness_rejected(self):
        for field in ("copper_thickness_m", "dielectric_thickness_m"):
            for bad in (0.0, -1.0e-6, NAN, INF, -INF, True, "70um", None):
                with self.subTest(field=field, value=bad):
                    with self.assertRaises(ValueError):
                        PlanarWinding3DConfig(**{field: bad})

    def test_outer_and_inner_dimension_validation(self):
        for field in ("outer_length_m", "outer_width_m"):
            for bad in (0.0, -1.0e-3, NAN, INF, True, "10mm", None):
                with self.subTest(field=field, value=bad):
                    with self.assertRaises(ValueError):
                        PlanarWinding3DConfig(**{field: bad})
        for field in ("inner_length_m", "inner_width_m"):
            for bad in (-1.0e-3, NAN, INF, True, "1mm", None):
                with self.subTest(field=field, value=bad):
                    with self.assertRaises(ValueError):
                        PlanarWinding3DConfig(**{field: bad})

        # Inner window: both zero is allowed (unset), partial zero or >= outer is rejected.
        no_window = PlanarWinding3DConfig(inner_length_m=0.0, inner_width_m=0.0)
        self.assertEqual(no_window.inner_length_m, 0.0)
        self.assertEqual(no_window.inner_width_m, 0.0)
        bad_cases = [
            {"inner_length_m": 10.0e-3, "inner_width_m": 0.0},
            {"inner_length_m": 0.0, "inner_width_m": 2.0e-3},
            {"inner_length_m": 20.0e-3, "inner_width_m": 2.0e-3},  # equals outer length
            {"inner_length_m": 25.0e-3, "inner_width_m": 2.0e-3},
            {"inner_length_m": 10.0e-3, "inner_width_m": 10.0e-3},  # equals outer width
            {"inner_length_m": 10.0e-3, "inner_width_m": 12.0e-3},
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(**kwargs)

    def test_layer_z_ranges_are_strictly_separated_by_dielectric(self):
        for n_layers, sequence in ((2, "PS"), (4, "PSPS"), (8, "PPPPSSSS")):
            with self.subTest(n_layers=n_layers):
                cfg = PlanarWinding3DConfig(
                    n_layers=n_layers, layer_sequence=sequence,
                    copper_thickness_m=70.0e-6, dielectric_thickness_m=100.0e-6,
                )
                records = cfg.layer_records()
                self.assertEqual(len(records), n_layers)
                pitch = 170.0e-6
                for index, record in enumerate(records):
                    self.assertAlmostEqual(record["z_bottom_m"], index * pitch, places=15)
                    self.assertAlmostEqual(record["z_top_m"], index * pitch + 70.0e-6, places=15)
                    if index < n_layers - 1:
                        # Gap between adjacent copper faces is exactly the dielectric thickness > 0.
                        self.assertAlmostEqual(record["gap_to_next_m"], 100.0e-6, places=15)
                        self.assertAlmostEqual(records[index + 1]["z_bottom_m"] - record["z_top_m"], 100.0e-6, places=15)
                        self.assertGreater(records[index + 1]["z_bottom_m"], record["z_top_m"])
                    else:
                        self.assertIsNone(record["gap_to_next_m"])
                check = cfg.non_overlap_check()
                self.assertTrue(check["ok"])
                self.assertEqual(check["checked_pairs"], n_layers * (n_layers - 1) // 2)
                self.assertEqual(check["object_count"], n_layers)
                self.assertEqual(check["violations"], [])
                self.assertAlmostEqual(check["min_layer_copper_gap_m"], 100.0e-6, places=15)
        # A single layer is not a supported planar coupon size, so copper layers never touch.
        with self.assertRaises(ValueError):
            PlanarWinding3DConfig(n_layers=2, layer_sequence="PS", dielectric_thickness_m=0.0)

    def test_geometry_modes_and_strip_array_validation(self):
        for bad in ("spiral", "", None, 1, "SOLID_PLATE"):
            with self.subTest(geometry_mode=bad):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(geometry_mode=bad)  # type: ignore[arg-type]

        # solid_plate forbids strip parameters.
        for kwargs in (
            {"strips_per_layer": 2},
            {"strip_width_m": 3.0e-3},
            {"strip_gap_m": 1.0e-3},
            {"strips_per_layer": 0},
            {"strips_per_layer": True},
            {"strips_per_layer": 1.0},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(**kwargs)

        # strip_array requires strip_width_m and strip_gap_m.
        for kwargs in (
            {"geometry_mode": "strip_array"},
            {"geometry_mode": "strip_array", "strip_width_m": 3.0e-3},
            {"geometry_mode": "strip_array", "strip_gap_m": 1.0e-3},
            {"geometry_mode": "strip_array", "strip_width_m": 0.0, "strip_gap_m": 1.0e-3},
            {"geometry_mode": "strip_array", "strip_width_m": -1.0e-3, "strip_gap_m": 1.0e-3},
            {"geometry_mode": "strip_array", "strip_width_m": NAN, "strip_gap_m": 1.0e-3},
            {"geometry_mode": "strip_array", "strip_width_m": 3.0e-3, "strip_gap_m": -1.0e-3},
            {"geometry_mode": "strip_array", "strip_width_m": 3.0e-3, "strip_gap_m": NAN},
            {"geometry_mode": "strip_array", "strip_width_m": True, "strip_gap_m": 1.0e-3},
            # Multiple strips with zero gap would touch.
            {"geometry_mode": "strip_array", "strips_per_layer": 2, "strip_width_m": 3.0e-3, "strip_gap_m": 0.0},
            # 2*4.5 + 1*1.05 = 10.05 mm > outer 10 mm
            {"geometry_mode": "strip_array", "strips_per_layer": 2, "strip_width_m": 4.5e-3, "strip_gap_m": 1.05e-3},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(**kwargs)

        # Valid strip array: 2 strips * 3 mm + 1 mm gap = 7 mm inside 10 mm outer width.
        strip_cfg = PlanarWinding3DConfig(
            n_layers=2, layer_sequence="PS", geometry_mode="strip_array",
            strips_per_layer=2, strip_width_m=3.0e-3, strip_gap_m=1.0e-3,
        )
        self.assertEqual(strip_cfg.strips_per_layer, 2)
        self.assertAlmostEqual(strip_cfg.effective_copper_width_m, 7.0e-3, places=15)

        # Single strip with zero gap is allowed, as long as it fits the outer width.
        single = PlanarWinding3DConfig(
            n_layers=2, layer_sequence="PS", geometry_mode="strip_array",
            strips_per_layer=1, strip_width_m=5.0e-3, strip_gap_m=0.0,
        )
        self.assertEqual(single.strips_per_layer, 1)
        self.assertAlmostEqual(single.effective_copper_width_m, 5.0e-3, places=15)

        # Exact fit at the outer width boundary is allowed (4.5*2 + 1.0 = 10.0 mm).
        exact = PlanarWinding3DConfig(
            n_layers=2, layer_sequence="PS", geometry_mode="strip_array",
            strips_per_layer=2, strip_width_m=4.5e-3, strip_gap_m=1.0e-3,
        )
        self.assertAlmostEqual(exact.effective_copper_width_m, 10.0e-3, places=15)

    def test_strip_array_box_geometry_and_current_sharing(self):
        cfg = PlanarWinding3DConfig(
            n_layers=2, layer_sequence="PS", geometry_mode="strip_array",
            strips_per_layer=2, strip_width_m=3.0e-3, strip_gap_m=1.0e-3,
            primary_current_rms_a=10.0, secondary_current_rms_a=-10.0,
        )
        boxes = cfg.layer_boxes()
        self.assertEqual(len(boxes), 4)
        # Total strip width 7 mm centred in 10 mm -> first strip starts at y = 1.5 mm.
        first, second, third, fourth = boxes
        self.assertEqual([b["object_name"] for b in boxes], [
            "layer_01_P1_s01", "layer_01_P1_s02", "layer_02_S1_s01", "layer_02_S1_s02",
        ])
        self.assertAlmostEqual(first["origin_m"][1], 1.5e-3, places=12)
        self.assertAlmostEqual(second["origin_m"][1], 5.5e-3, places=12)
        self.assertAlmostEqual(third["origin_m"][1], 1.5e-3, places=12)
        self.assertAlmostEqual(fourth["origin_m"][1], 5.5e-3, places=12)
        for box in boxes:
            self.assertAlmostEqual(box["sizes_m"][0], 20.0e-3, places=15)
            self.assertAlmostEqual(box["sizes_m"][1], 3.0e-3, places=15)
            self.assertAlmostEqual(box["sizes_m"][2], 70.0e-6, places=15)
        # Each strip carries half of its layer current.
        self.assertAlmostEqual(first["current_rms_signed_a"], 5.0, places=12)
        self.assertAlmostEqual(second["current_rms_signed_a"], 5.0, places=12)
        self.assertAlmostEqual(third["current_rms_signed_a"], -5.0, places=12)
        self.assertAlmostEqual(fourth["current_rms_signed_a"], -5.0, places=12)
        check = cfg.non_overlap_check()
        self.assertTrue(check["ok"])
        self.assertEqual(check["object_count"], 4)
        self.assertEqual(check["checked_pairs"], 6)
        self.assertAlmostEqual(check["min_strip_gap_m"], 1.0e-3, places=15)
        self.assertEqual(check["violations"], [])

    def test_solid_plate_box_geometry(self):
        cfg = PlanarWinding3DConfig(n_layers=4, layer_sequence="PSSP")
        boxes = cfg.layer_boxes()
        self.assertEqual(len(boxes), 4)
        self.assertEqual(
            [b["object_name"] for b in boxes],
            ["layer_01_P1", "layer_02_S1", "layer_03_S2", "layer_04_P2"],
        )
        self.assertEqual([b["layer_id"] for b in boxes], ["P1", "S1", "S2", "P2"])
        for index, box in enumerate(boxes):
            self.assertEqual(box["origin_mm"], [0.0, 0.0, float(f"{index * 0.17:.12g}")])
            self.assertEqual(box["sizes_mm"], [20.0, 10.0, 0.07])
            self.assertEqual(box["sizes_m"], [20.0e-3, 10.0e-3, 70.0e-6])
            self.assertEqual(box["material"], "copper_planar3d")
        self.assertEqual([b["current_sign"] for b in boxes], [1, -1, -1, 1])
        self.assertEqual([b["current_rms_signed_a"] for b in boxes], [10.0, -10.0, -10.0, 10.0])
        self.assertTrue(cfg.non_overlap_check()["ok"])


class TestExcitationModeValidation(unittest.TestCase):
    def test_series_current_rejects_reversed_layers_and_reverse_mode_requires_them(self):
        for bad in ("alternating", "", None, 1):
            with self.subTest(excitation_mode=bad):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(excitation_mode=bad)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            PlanarWinding3DConfig(reversed_layers=(1,))
        with self.assertRaises(ValueError):
            PlanarWinding3DConfig(excitation_mode="reverse_layers")
        with self.assertRaises(ValueError):
            PlanarWinding3DConfig(excitation_mode="reverse_layers", reversed_layers=())

    def test_reversed_layers_validation(self):
        for bad in (
            (0,), (9,), (-1,), (1, 1), (True,), (1.5,), (1, 2, 2), "1", None,
        ):
            with self.subTest(reversed_layers=bad):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(excitation_mode="reverse_layers", reversed_layers=bad)  # type: ignore[arg-type]

    def test_reverse_layers_flips_signs_and_records_open_window(self):
        cfg = PlanarWinding3DConfig(excitation_mode="reverse_layers", reversed_layers=(8,))
        self.assertEqual(cfg.reversed_layers, (8,))
        self.assertEqual(cfg.layer_current_signs, (1, 1, 1, 1, -1, -1, -1, 1))
        self.assertEqual(cfg.layer_current_magnitudes_a, (10.0,) * 8)
        self.assertAlmostEqual(cfg.net_layer_current_a, 20.0, places=12)
        self.assertFalse(cfg.magnetic_window_closed_1d)
        # Terminal winding currents still satisfy ampere-turn balance; only layer signs flip.
        self.assertAlmostEqual(cfg.ampere_turn_balance_a_turns, 0.0, places=12)
        # Reversed indices are normalized to ascending order.
        two = PlanarWinding3DConfig(excitation_mode="reverse_layers", reversed_layers=(8, 2))
        self.assertEqual(two.reversed_layers, (2, 8))
        self.assertEqual(two.layer_current_signs, (1, -1, 1, 1, -1, -1, -1, 1))

        inter = PlanarWinding3DConfig(
            layer_sequence="PSPSPSPS", excitation_mode="reverse_layers", reversed_layers=(2,)
        )
        self.assertEqual(inter.layer_current_signs, (1, 1, 1, -1, 1, -1, 1, -1))
        self.assertAlmostEqual(inter.net_layer_current_a, 20.0, places=12)
        self.assertFalse(inter.magnetic_window_closed_1d)


# ---------------------------------------------------------------------------
# 4. Validation: frequencies / mesh / region / setup / identifiers
# ---------------------------------------------------------------------------
class TestFrequenciesAndSolverSettingsValidation(unittest.TestCase):
    def test_invalid_frequency_lists_rejected(self):
        bad_freqs = [
            (), [], (0.0,), (-100.0e3,), (NAN,), (INF,), (True,), "100kHz", None,
            (300.0e3, 200.0e3),  # decreasing
            (100.0e3, 100.0e3),  # duplicate
            (100.0e3, 200.0e3, 400.0e3),  # non-uniform
            (100.0e3, 200.0e3, 300.0e3, 400.0e3 + 1.0),  # tiny but non-uniform beyond 1e-9
            (100.0e3, NAN), (100.0e3, 200.0e3, INF), (100.0e3, "200e3"),
        ]
        for freqs in bad_freqs:
            with self.subTest(freqs=freqs):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(frequencies_hz=freqs)  # type: ignore[arg-type]

    def test_valid_frequency_lists(self):
        single = PlanarWinding3DConfig(frequencies_hz=(250.0e3,))
        self.assertEqual(single.frequencies_hz, (250.0e3,))
        self.assertIsNone(single.frequency_step_hz)
        uniform = PlanarWinding3DConfig(frequencies_hz=[100.0e3, 250.0e3, 400.0e3])
        self.assertEqual(uniform.frequencies_hz, (100.0e3, 250.0e3, 400.0e3))
        self.assertEqual(uniform.frequency_step_hz, 150.0e3)

    def test_mesh_region_setup_validation(self):
        bad_cases = [
            {"maximum_passes": 0}, {"maximum_passes": 3.5}, {"maximum_passes": True},
            {"minimum_passes": 0}, {"minimum_passes": 13, "maximum_passes": 12},
            {"percent_error": 0.0}, {"percent_error": -1.0}, {"percent_error": 51.0}, {"percent_error": NAN},
            {"region_padding_percent": 0.0}, {"region_padding_percent": -10.0},
            {"region_padding_percent": 1001.0}, {"region_padding_percent": NAN},
            {"mesh_max_length_m": 0.0}, {"mesh_max_length_m": -1.0e-6}, {"mesh_max_length_m": NAN},
            {"mesh_max_elements": 0}, {"mesh_max_elements": 10.5}, {"mesh_max_elements": True},
            {"cores": 0}, {"cores": True}, {"cores": -1},
            {"mesh_max_length_m": INF}, {"region_padding_percent": True},
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(**kwargs)
        valid = PlanarWinding3DConfig(
            maximum_passes=20, minimum_passes=2, percent_error=0.5, region_padding_percent=150.0,
            mesh_max_length_m=25.0e-6, mesh_max_elements=250000, cores=8,
        )
        self.assertEqual(valid.mesh_max_length_m, 25.0e-6)
        self.assertEqual(valid.mesh_max_elements, 250000)
        self.assertEqual(valid.cores, 8)

    def test_identifier_solver_and_material_validation(self):
        bad_cases = [
            {"solution_type": "Transient"}, {"solution_type": 1},
            {"non_graphical": False}, {"non_graphical": 1},
            {"aedt_version": "2026"}, {"aedt_version": "2026.1.0"}, {"aedt_version": 2026.1},
            {"project_name": ""}, {"project_name": "   "}, {"project_name": "bad name!"},
            {"design_name": ""}, {"design_name": "bad/name"},
            {"setup_name": ""}, {"setup_name": "bad setup"},
            {"copper_material_name": ""}, {"copper_material_name": "copper"},
            {"copper_material_name": "Copper"}, {"copper_material_name": "vacuum"},
            {"copper_material_name": "Region"}, {"copper_material_name": "air"},
            {"copper_conductivity_s_per_m": 0.0}, {"copper_conductivity_s_per_m": -58.0e6},
            {"copper_conductivity_s_per_m": NAN}, {"copper_conductivity_s_per_m": True},
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    PlanarWinding3DConfig(**kwargs)
        valid = PlanarWinding3DConfig(
            project_name="pmdos-planar_3d.v1", design_name="planar3d_EC", setup_name="Setup_EC-planar",
            aedt_version="2026.1", copper_material_name="cu_planar_3d",
        )
        self.assertEqual(valid.aedt_version, "2026.1")
        self.assertEqual(valid.copper_material_name, "cu_planar_3d")


# ---------------------------------------------------------------------------
# 5. Geometry / API plan
# ---------------------------------------------------------------------------
class TestGeometryPlan(PlanarAssertMixin, unittest.TestCase):
    def test_default_plan_structure_flags_and_mm_create_box(self):
        cfg = PlanarWinding3DConfig()
        plan = cfg.to_geometry_plan()
        self.assertEqual(plan["schema_version"], runner.PLAN_SCHEMA_VERSION)
        self.assertEqual(plan["status"], "PLAN_ONLY_NOT_EXECUTED")
        self.assertEqual(plan["plan_type"], "planar3d_geometry_and_setup_plan")
        self.assertIn("COUPON", plan["model_scope"])
        self.assertIn("NOT_A_TRANSFORMER", plan["model_scope"])
        self.assertIn("NO_CORE", plan["model_scope"])
        self.assertIn("NO_MANUFACTURING", plan["model_scope"])
        self.assertEqual(plan["hardware_release_status"], "NOT_RELEASED")
        self.assertIs(plan["executed"], False)
        self.assertIs(plan["solve_included_in_plan"], False)
        self.assertIs(plan["solve_executed"], False)
        self.assertIs(plan["is_solver_result"], False)
        self.assertIn("mm", plan["units"]["geometry_plan"])
        self.assertIn("SI", plan["units"]["config"])

        self.assertAllExecutedFalse(plan)
        text = self.assertJsonRoundTrip(plan)
        self.assertNotIn("analyze", text.lower())
        self.assertNotIn("m3d.analyze", text)

        ops = plan["operations"]
        self.assertEqual([op["order"] for op in ops], list(range(1, len(ops) + 1)))
        targets = [op["target"] for op in ops]
        for target in targets:
            self.assertNotIn("analyze", target.lower())
            self.assertNotIn("solve", target.lower())
        expected_targets = (
            ["ansys.aedt.core.Maxwell3d", "m3d.modeler.model_units"]
            + ["m3d.materials.add_material", "material.conductivity", "material.update"]
            + ["m3d.modeler.create_box"] * 8
            + ["m3d.modeler.create_region", "m3d.eddy_effects_on"]
            + ["m3d.assign_current"] * 16
            + [
                "m3d.create_setup", "setup.props", "setup.update",
                "setup.add_eddy_current_sweep", "m3d.save_project", "m3d.release_desktop",
            ]
        )
        self.assertEqual(targets, expected_targets)
        counts = plan["operation_counts"]
        self.assertEqual(counts["m3d.modeler.create_box"], 8)
        self.assertEqual(counts["m3d.assign_current"], 16)
        self.assertEqual(sum(counts.values()), len(ops))

        boxes = cfg.layer_boxes()
        box_ops = [op for op in ops if op["target"] == "m3d.modeler.create_box"]
        for index, (op, box) in enumerate(zip(box_ops, boxes)):
            self.assertEqual(op["length_unit"], "mm")
            self.assertEqual(op["object_name"], box["object_name"])
            self.assertEqual(op["kwargs"]["name"], box["object_name"])
            self.assertEqual(op["kwargs"]["material"], cfg.copper_material_name)
            self.assertEqual(op["kwargs"]["origin"], box["origin_mm"])
            self.assertEqual(op["kwargs"]["sizes"], box["sizes_mm"])
            self.assertAlmostEqual(op["kwargs"]["origin"][2], index * 0.17, places=12)
            self.assertEqual(op["kwargs"]["sizes"], [20.0, 10.0, 0.07])
        self.assertEqual(box_ops[0]["kwargs"]["origin"], [0.0, 0.0, 0.0])
        self.assertAlmostEqual(box_ops[7]["kwargs"]["origin"][2], 7 * 0.17, places=12)

    def test_plan_material_region_boundary_and_setup(self):
        cfg = PlanarWinding3DConfig(aedt_version="2026.1", cores=6)
        plan = cfg.to_geometry_plan()
        ops = plan["operations"]
        self.assertEqual(ops[0]["kwargs"]["project"], "pmdos_planar3d_coupon")
        self.assertEqual(ops[0]["kwargs"]["design"], "planar3d_coupon_EC")
        self.assertEqual(ops[0]["kwargs"]["solution_type"], "EddyCurrent")
        self.assertEqual(ops[0]["kwargs"]["version"], "2026.1")
        for flag in ("non_graphical", "new_desktop", "close_on_exit"):
            self.assertIs(ops[0]["kwargs"][flag], True)
        self.assertEqual(ops[1]["target"], "m3d.modeler.model_units")
        self.assertEqual(ops[1]["value"], "mm")
        self.assertEqual(ops[2]["kwargs"], {"name": "copper_planar3d"})
        self.assertEqual(ops[3]["value"], 58.0e6)
        self.assertEqual(ops[3]["unit"], "S/m")

        material = plan["material_plan"]
        self.assertEqual(material["copper"]["name"], "copper_planar3d")
        self.assertEqual(material["copper"]["conductivity_s_per_m"], 58.0e6)
        self.assertAlmostEqual(material["copper"]["rho_ohm_m"], 1.0 / 58.0e6, places=18)
        self.assertEqual(material["air_region"]["name"], "Region")
        self.assertEqual(material["air_region"]["live_padding_mm"], [0.0, 0.0, 10.0, 10.0, 10.0, 10.0])

        region_op = next(op for op in ops if op["target"] == "m3d.modeler.create_region")
        self.assertEqual(
            region_op["kwargs"],
            {"pad_value": 100.0, "pad_type": "Percentage Offset", "name": "Region"},
        )
        self.assertEqual(
            region_op["live_kwargs"],
            {"pad_value": [0.0, 0.0, 10.0, 10.0, 10.0, 10.0], "pad_type": "Absolute Offset", "name": "Region"},
        )
        boundary = plan["boundary_plan"]
        self.assertEqual(boundary["region"]["kwargs"], region_op["kwargs"])
        self.assertEqual(boundary["region"]["live_kwargs"], region_op["live_kwargs"])
        object_names = [box["object_name"] for box in cfg.layer_boxes()]
        self.assertEqual(boundary["eddy_effects"]["kwargs"]["assignment"], object_names)
        self.assertIs(boundary["eddy_effects"]["kwargs"]["enable_eddy_effects"], True)
        self.assertIs(boundary["eddy_effects"]["kwargs"]["enable_displacement_current"], False)

        eddy_op = next(op for op in ops if op["target"] == "m3d.eddy_effects_on")
        self.assertEqual(eddy_op["kwargs"], boundary["eddy_effects"]["kwargs"])

        mesh_setup = plan["mesh_and_setup_plan"]
        self.assertEqual(mesh_setup["model_units"], "mm")
        self.assertIsNone(mesh_setup["length_mesh_op"])
        self.assertNotIn("m3d.mesh.assign_length_mesh", [op["target"] for op in ops])
        self.assertEqual(
            mesh_setup["setup"]["kwargs"],
            {"name": "Setup_EC_planar3d", "setup_type": "EddyCurrent"},
        )
        self.assertEqual(
            mesh_setup["setup"]["props_after_create"],
            {"Frequency": "100kHz", "MaximumPasses": 12, "MinimumPasses": 1, "PercentError": 1.0},
        )
        self.assertEqual(mesh_setup["frequency_points_hz"], [100.0e3, 200.0e3, 300.0e3, 400.0e3])
        self.assertEqual(mesh_setup["cores"], 6)
        self.assertIs(mesh_setup["solve_included_in_plan"], False)

        sweep = mesh_setup["sweep"]
        self.assertEqual(sweep["target"], "setup.add_eddy_current_sweep")
        self.assertEqual(
            sweep["kwargs"],
            {
                "sweep_type": "LinearStep",
                "start_frequency": 100.0e3,
                "stop_frequency": 400.0e3,
                "step_size": 100.0e3,
                "units": "Hz",
                "clear": True,
                "save_all_fields": False,
            },
        )
        self.assertEqual(sweep["expected_points_hz"], [100.0e3, 200.0e3, 300.0e3, 400.0e3])
        sweep_op = next(op for op in ops if op["target"] == "setup.add_eddy_current_sweep")
        self.assertEqual(sweep_op["kwargs"], sweep["kwargs"])

        save_op = next(op for op in ops if op["target"] == "m3d.save_project")
        self.assertEqual(
            save_op["kwargs"], {"file_name": "<workdir>/pmdos_planar3d_coupon.aedt", "overwrite": True}
        )
        release_op = ops[-1]
        self.assertEqual(release_op["target"], "m3d.release_desktop")
        self.assertIs(release_op["always_in_finally"], True)
        self.assertEqual(release_op["kwargs"], {"close_projects": True, "close_desktop": True})

    def test_plan_excitation_terminals_and_reverse_layers(self):
        cfg = PlanarWinding3DConfig()
        plan = cfg.to_geometry_plan()
        exc = plan["excitation_plan"]
        self.assertEqual(exc["type"], "conduction_current_terminal_faces")
        self.assertEqual(exc["mode"], "series_current")
        self.assertEqual(exc["object_count"], 8)
        self.assertEqual(exc["terminal_count"], 16)
        self.assertEqual(exc["terminals_per_object"], 2)
        terminals = exc["terminals"]
        self.assertEqual(len(terminals), 16)
        for terminal in terminals:
            self.assertIs(terminal["face_id_resolved"], False)
            self.assertEqual(terminal["expected_area_m2"], 10.0e-3 * 70.0e-6)
            self.assertAlmostEqual(terminal["amplitude_a"], 10.0, places=12)
        self.assertEqual([t["name"] for t in terminals[:4]], [
            "I_layer_01_P1_in", "I_layer_01_P1_out", "I_layer_02_P2_in", "I_layer_02_P2_out",
        ])
        # Layer 1 (P1, sign +1): inlet x_min, outlet x_max.
        t_in, t_out = terminals[0], terminals[1]
        self.assertEqual(t_in["role"], "current_in")
        self.assertEqual(t_in["plane"], "x_min")
        self.assertIs(t_in["swap_direction"], False)
        self.assertEqual(t_in["expected_face_center_mm"], [0.0, 5.0, 0.035])
        self.assertEqual(t_out["role"], "current_out")
        self.assertEqual(t_out["plane"], "x_max")
        self.assertIs(t_out["swap_direction"], True)
        self.assertEqual(t_out["expected_face_center_mm"], [20.0, 5.0, 0.035])
        # Layer 5 (S1, sign -1): inlet x_max, outlet x_min.
        s_in, s_out = terminals[8], terminals[9]
        self.assertEqual(s_in["object_name"], "layer_05_S1")
        self.assertEqual(s_in["plane"], "x_max")
        self.assertIs(s_in["swap_direction"], False)
        self.assertEqual(s_out["plane"], "x_min")
        self.assertIs(s_out["swap_direction"], True)
        self.assertAlmostEqual(s_in["expected_face_center_mm"][2], 4 * 0.17 + 0.035, places=12)

        assign_ops = [op for op in plan["operations"] if op["target"] == "m3d.assign_current"]
        self.assertEqual(len(assign_ops), 16)
        self.assertEqual([op["terminal"] for op in assign_ops], [t["name"] for t in terminals])
        for op, terminal in zip(assign_ops, terminals):
            self.assertEqual(op["role"], terminal["role"])
            self.assertEqual(op["kwargs"]["name"], terminal["name"])
            self.assertEqual(op["kwargs"]["amplitude"], terminal["amplitude_a"])
            self.assertEqual(op["kwargs"]["swap_direction"], terminal["swap_direction"])
            self.assertIs(op["kwargs"]["solid"], True)
            self.assertEqual(op["kwargs"]["phase"], "0deg")
            self.assertIn("runtime-resolved", op["kwargs"]["face_id"])
            self.assertNotIn("face_selector", op)

        # Reverse layer 8 (S4): sign flips from -1 to +1 and terminal planes swap.
        rev = PlanarWinding3DConfig(excitation_mode="reverse_layers", reversed_layers=(8,))
        rev_plan = rev.to_geometry_plan()
        self.assertEqual(rev_plan["winding_layout"]["layer_current_signs"], [1, 1, 1, 1, -1, -1, -1, 1])
        self.assertFalse(rev_plan["winding_layout"]["magnetic_window_closed_1d"])
        self.assertAlmostEqual(rev_plan["winding_layout"]["net_layer_current_a"], 20.0, places=12)
        last_in, last_out = rev_plan["excitation_plan"]["terminals"][-2:]
        self.assertEqual(last_in["object_name"], "layer_08_S4")
        self.assertEqual(last_in["plane"], "x_min")
        self.assertIs(last_in["swap_direction"], False)
        self.assertEqual(last_out["plane"], "x_max")
        self.assertIs(last_out["swap_direction"], True)
        self.assertTrue(any("Reversed layer" in item for item in rev_plan["limitations"]))
        self.assertTrue(all(op["executed"] is False for op in rev_plan["operations"]))

    def test_plan_report_quantities_and_derived_references(self):
        cfg = PlanarWinding3DConfig()
        plan = cfg.to_geometry_plan()
        report = plan["report_quantity_plan"]
        self.assertEqual(report["category_candidates"], ["AC Magnetic", "EddyCurrent"])
        primary = {item["name"]: item for item in report["primary_candidates"]}
        self.assertEqual(primary["solid_loss_total_w"]["expression_candidates"], ["SolidLoss"])
        self.assertEqual(primary["solid_loss_total_w"]["unit"], "W")
        self.assertEqual(primary["ohmic_loss_w"]["expression_candidates"], ["Ohmic_Loss"])
        self.assertIs(report["derived_after_manual_review"][0]["computed_by_runner"], False)
        self.assertEqual(report["derived_after_manual_review"][0]["formula"], "P_total_w / I_ref_rms_a**2")
        self.assertIs(report["enumerate_call"]["executed"], False)
        self.assertIs(report["extraction_call"]["executed"], False)

        derived = plan["derived_references"]
        rho = 1.0 / 58.0e6
        for index, freq in enumerate(cfg.frequencies_hz):
            self.assertAlmostEqual(derived["skin_depths_m"][index], skin_depth(freq, rho), places=15)
            self.assertAlmostEqual(
                derived["thickness_over_skin_depth"][index],
                70.0e-6 / skin_depth(freq, rho),
                places=12,
            )
        # Skin depth decreases with frequency.
        self.assertGreater(derived["skin_depths_m"][0], derived["skin_depths_m"][-1])

        # L0 DC reference: R_plate = rho * L / (w * t) = 0.02 / (58e6 * 0.01 * 70e-6)
        expected_r = 0.02 / (58.0e6 * 0.01 * 70.0e-6)
        expected_layer_loss = 10.0**2 * expected_r
        dc = derived["dc_reference"]
        self.assertAlmostEqual(dc["single_box_dc_resistance_ohm"], expected_r, places=15)
        self.assertAlmostEqual(dc["layer_equivalent_dc_resistance_ohm"], expected_r, places=15)
        self.assertEqual(len(dc["layers"]), 8)
        for layer in dc["layers"]:
            self.assertAlmostEqual(layer["layer_equivalent_dc_resistance_ohm"], expected_r, places=15)
            self.assertAlmostEqual(layer["layer_dc_reference_loss_w"], expected_layer_loss, places=12)
        self.assertAlmostEqual(dc["total_dc_reference_loss_w"], 8 * expected_layer_loss, places=12)
        self.assertIn("NOT an AC/eddy-current loss result", dc["note"])

    def test_winding_layout_and_geometry_sections(self):
        cfg = PlanarWinding3DConfig(layer_sequence="PSPSPSPS")
        plan = cfg.to_geometry_plan()
        layout = plan["winding_layout"]
        self.assertEqual(layout["layer_sequence"], "PSPSPSPS")
        self.assertEqual(layout["stack_order"], "bottom_to_top_z_ascending")
        self.assertEqual(layout["n_layers"], 8)
        self.assertEqual(layout["layer_ids"], ["P1", "S1", "P2", "S2", "P3", "S3", "P4", "S4"])
        self.assertEqual(layout["n_primary_layers"], 4)
        self.assertEqual(layout["n_secondary_layers"], 4)
        self.assertEqual(layout["winding_connections"], {"P": "series", "S": "series"})
        self.assertEqual(layout["turns_per_layer"], {"P": 1, "S": 1})
        self.assertEqual(layout["total_turns"], {"P": 4, "S": 4})
        self.assertEqual(layout["winding_currents_rms_a"], {"P": 10.0, "S": -10.0})
        self.assertEqual(layout["secondary_current_source"], "derived_from_ampere_turn_balance")
        self.assertEqual(layout["layer_current_signs"], [1, -1, 1, -1, 1, -1, 1, -1])
        self.assertEqual(layout["layer_signed_currents_a"], [10.0, -10.0] * 4)
        self.assertAlmostEqual(layout["net_layer_current_a"], 0.0, places=12)
        self.assertIs(layout["magnetic_window_closed_1d"], True)

        geometry = plan["geometry"]
        self.assertEqual(geometry["geometry_mode"], "solid_plate")
        self.assertEqual(geometry["outer_length_mm"], 20.0)
        self.assertEqual(geometry["outer_width_mm"], 10.0)
        self.assertEqual(geometry["inner_length_mm"], 10.0)
        self.assertEqual(geometry["inner_width_mm"], 2.0)
        self.assertIs(geometry["inner_window_modeled_as_cutout"], False)
        self.assertAlmostEqual(geometry["copper_thickness_mm"], 0.07, places=12)
        self.assertAlmostEqual(geometry["dielectric_thickness_mm"], 0.1, places=12)
        self.assertAlmostEqual(geometry["stack_height_mm"], 1.26, places=12)
        self.assertEqual(geometry["copper_box_count"], 8)
        self.assertIsNone(geometry["strip_width_mm"])
        self.assertIn("inner window is NOT cut out", geometry["note"])

        layers = plan["layers"]
        self.assertEqual(len(layers), 8)
        self.assertEqual([layer["layer_id"] for layer in layers],
                         ["P1", "S1", "P2", "S2", "P3", "S3", "P4", "S4"])
        for index, layer in enumerate(layers):
            self.assertEqual(layer["layer_index"], index + 1)
            self.assertEqual(layer["order_index"], index)
            self.assertEqual(layer["winding_local_index"], index // 2 + 1)
            self.assertAlmostEqual(layer["z_bottom_mm"], index * 0.17, places=12)
            self.assertAlmostEqual(layer["z_top_mm"], index * 0.17 + 0.07, places=12)
            self.assertEqual(layer["box_count"], 1)
            self.assertEqual(layer["box_names"], [f"layer_{index + 1:02d}_{layer['layer_id']}"])
            self.assertEqual(layer["box_width_mm"], 10.0)
            self.assertEqual(layer["box_length_mm"], 20.0)
            self.assertIsNone(layer["strip_centers_y_mm"])
            expected_density = 10.0 / (10.0 * 0.07)  # 10 A over 0.7 mm^2 = 14.2857 A/mm^2
            self.assertAlmostEqual(layer["average_current_density_a_per_mm2"], expected_density, places=9)
        self.assertEqual(layers[0]["current_sign"], 1)
        self.assertEqual(layers[1]["current_sign"], -1)
        self.assertAlmostEqual(layers[0]["gap_to_next_mm"], 0.1, places=12)
        self.assertIsNone(layers[-1]["gap_to_next_mm"])
        non_overlap = plan["non_overlap_check"]
        self.assertIs(non_overlap["ok"], True)
        self.assertEqual(non_overlap["checked_pairs"], 28)
        self.assertEqual(non_overlap["violations"], [])
        self.assertEqual(len(non_overlap["layer_z_intervals"]), 8)


class TestPlanVariants(PlanarAssertMixin, unittest.TestCase):
    def test_mesh_options_add_length_mesh_and_single_frequency_has_no_sweep(self):
        cfg = PlanarWinding3DConfig(
            n_layers=2, layer_sequence="PS", frequencies_hz=(400.0e3,),
            mesh_max_length_m=25.0e-6, mesh_max_elements=150000,
        )
        plan = cfg.to_geometry_plan()
        self.assertAllExecutedFalse(plan)
        mesh_ops = [op for op in plan["operations"] if op["target"] == "m3d.mesh.assign_length_mesh"]
        self.assertEqual(len(mesh_ops), 1)
        kwargs = mesh_ops[0]["kwargs"]
        self.assertEqual(kwargs["assignment"], ["layer_01_P1", "layer_02_S1"])
        self.assertIs(kwargs["inside_selection"], True)
        self.assertEqual(kwargs["maximum_length"], "0.025mm")
        self.assertEqual(kwargs["maximum_elements"], 150000)
        self.assertEqual(kwargs["name"], "Length_PlanarCopper")
        mesh_setup = plan["mesh_and_setup_plan"]
        self.assertEqual(mesh_setup["length_mesh_op"]["kwargs"], kwargs)
        self.assertEqual(mesh_setup["mesh_max_length_mm"], 0.025)
        self.assertIsNone(mesh_setup["sweep"])
        self.assertNotIn("setup.add_eddy_current_sweep", [op["target"] for op in plan["operations"]])
        self.assertEqual(mesh_setup["setup"]["props_after_create"]["Frequency"], "400kHz")
        self.assertEqual(mesh_setup["frequency_points_hz"], [400.0e3])

        # Without mesh settings no mesh op is created.
        no_mesh = PlanarWinding3DConfig(n_layers=2, layer_sequence="PS", frequencies_hz=(100.0e3,)).to_geometry_plan()
        self.assertNotIn("m3d.mesh.assign_length_mesh", [op["target"] for op in no_mesh["operations"]])
        self.assertIsNone(no_mesh["mesh_and_setup_plan"]["length_mesh_op"])

    def test_strip_array_plan_expands_boxes_and_terminals(self):
        cfg = PlanarWinding3DConfig(
            n_layers=2, layer_sequence="PS", geometry_mode="strip_array",
            strips_per_layer=2, strip_width_m=3.0e-3, strip_gap_m=1.0e-3,
            frequencies_hz=(100.0e3,),
        )
        plan = cfg.to_geometry_plan()
        self.assertAllExecutedFalse(plan)
        self.assertEqual(plan["winding_layout"]["layer_current_signs"], [1, -1])
        geometry = plan["geometry"]
        self.assertEqual(geometry["strips_per_layer"], 2)
        self.assertEqual(geometry["copper_box_count"], 4)
        self.assertAlmostEqual(geometry["strip_width_mm"], 3.0, places=12)
        self.assertAlmostEqual(geometry["strip_gap_mm"], 1.0, places=12)
        self.assertAlmostEqual(geometry["equivalent_copper_width_mm"], 7.0, places=12)
        self.assertIn("NOT a spiral", geometry["note"])

        boxes = cfg.layer_boxes()
        box_ops = [op for op in plan["operations"] if op["target"] == "m3d.modeler.create_box"]
        self.assertEqual(len(box_ops), 4)
        self.assertEqual([op["object_name"] for op in box_ops], [b["object_name"] for b in boxes])
        self.assertEqual(
            [op["object_name"] for op in box_ops],
            ["layer_01_P1_s01", "layer_01_P1_s02", "layer_02_S1_s01", "layer_02_S1_s02"],
        )
        self.assertEqual(box_ops[0]["kwargs"]["origin"], [0.0, 1.5, 0.0])
        self.assertEqual(box_ops[1]["kwargs"]["origin"], [0.0, 5.5, 0.0])
        self.assertEqual(box_ops[0]["kwargs"]["sizes"], [20.0, 3.0, 0.07])
        self.assertEqual(plan["operation_counts"]["m3d.assign_current"], 8)

        terminals = plan["excitation_plan"]["terminals"]
        self.assertEqual(len(terminals), 8)
        for terminal in terminals:
            # Each strip carries half of the 10 A layer current.
            self.assertAlmostEqual(terminal["amplitude_a"], 5.0, places=12)
            self.assertEqual(terminal["expected_area_m2"], 3.0e-3 * 70.0e-6)
        # Strip 1/2 face centres in y: 3.0 mm and 7.0 mm.
        self.assertEqual(terminals[0]["expected_face_center_mm"], [0.0, 3.0, 0.035])
        self.assertEqual(terminals[1]["expected_face_center_mm"], [20.0, 3.0, 0.035])
        self.assertEqual(terminals[2]["expected_face_center_mm"], [0.0, 7.0, 0.035])
        self.assertAlmostEqual(terminals[4]["amplitude_a"], 5.0, places=12)
        # Layer 2 strips carry the negative (secondary) current: inlet at x_max.
        self.assertEqual(terminals[4]["plane"], "x_max")
        self.assertEqual(terminals[4]["expected_face_center_mm"], [20.0, 3.0, 0.205])

        layers = plan["layers"]
        self.assertEqual(layers[0]["box_count"], 2)
        self.assertEqual(layers[0]["strip_centers_y_mm"], [3.0, 7.0])
        self.assertAlmostEqual(layers[0]["box_width_mm"], 3.0, places=12)
        # Average current density over the copper cross-section: 10 A / (7 mm * 0.07 mm).
        self.assertAlmostEqual(layers[0]["average_current_density_a_per_mm2"], 10.0 / (7.0 * 0.07), places=9)
        non_overlap = plan["non_overlap_check"]
        self.assertIs(non_overlap["ok"], True)
        self.assertEqual(non_overlap["object_count"], 4)
        self.assertEqual(non_overlap["checked_pairs"], 6)
        self.assertAlmostEqual(non_overlap["min_strip_gap_m"], 1.0e-3, places=15)

        # DC reference: each strip R = rho*L/(w_s*t), two strips in parallel -> half that.
        expected_strip_r = (1.0 / 58.0e6) * 20.0e-3 / (3.0e-3 * 70.0e-6)
        dc = plan["derived_references"]["dc_reference"]
        self.assertAlmostEqual(dc["single_box_dc_resistance_ohm"], expected_strip_r, places=15)
        self.assertAlmostEqual(dc["layer_equivalent_dc_resistance_ohm"], expected_strip_r / 2.0, places=15)
        self.assertAlmostEqual(dc["total_dc_reference_loss_w"], 2 * 100.0 * expected_strip_r / 2.0, places=12)

    def test_parallel_connections_plan_amplitudes(self):
        cfg = PlanarWinding3DConfig(
            n_layers=4, layer_sequence="PSPS", winding_connections=("parallel", "parallel")
        )
        plan = cfg.to_geometry_plan()
        layout = plan["winding_layout"]
        self.assertEqual(layout["winding_connections"], {"P": "parallel", "S": "parallel"})
        self.assertEqual(layout["total_turns"], {"P": 1, "S": 1})
        self.assertEqual(layout["winding_currents_rms_a"], {"P": 10.0, "S": -10.0})
        # Two parallel P layers share 10 A -> 5 A each; two parallel S layers share -10 A.
        self.assertEqual(layout["layer_signed_currents_a"], [5.0, -5.0, 5.0, -5.0])
        self.assertAlmostEqual(layout["ampere_turn_balance_a_turns"], 0.0, places=12)
        self.assertIs(layout["magnetic_window_closed_1d"], True)
        for terminal in plan["excitation_plan"]["terminals"]:
            self.assertAlmostEqual(terminal["amplitude_a"], 5.0, places=12)
        self.assertAllExecutedFalse(plan)

    def test_two_layer_plan_has_four_current_terminals(self):
        cfg = PlanarWinding3DConfig(
            n_layers=2, layer_sequence="PS", frequencies_hz=(100.0e3,),
            dielectric_thickness_m=200.0e-6,
        )
        plan = cfg.to_geometry_plan()
        self.assertEqual(plan["operation_counts"]["m3d.modeler.create_box"], 2)
        self.assertEqual(plan["operation_counts"]["m3d.assign_current"], 4)
        self.assertAlmostEqual(plan["geometry"]["stack_height_mm"], 0.34, places=12)  # 2*0.07 + 0.2
        self.assertAlmostEqual(plan["layers"][1]["z_bottom_mm"], 0.27, places=12)
        self.assertEqual(len(plan["excitation_plan"]["terminals"]), 4)
        self.assertEqual(plan["non_overlap_check"]["checked_pairs"], 1)
        # Larger span padding: outer_length 20 mm -> 10 mm, unchanged.
        self.assertEqual(plan["boundary_plan"]["region"]["live_kwargs"]["pad_value"], [0.0, 0.0, 10.0, 10.0, 10.0, 10.0])

    def test_region_padding_scales_with_config(self):
        cfg = PlanarWinding3DConfig(region_padding_percent=50.0)
        self.assertEqual(cfg.live_region_pad_mm(), [0.0, 0.0, 5.0, 5.0, 5.0, 5.0])
        plan = cfg.to_geometry_plan()
        region_op = next(op for op in plan["operations"] if op["target"] == "m3d.modeler.create_region")
        self.assertEqual(region_op["kwargs"]["pad_value"], 50.0)
        self.assertEqual(region_op["live_kwargs"]["pad_value"], [0.0, 0.0, 5.0, 5.0, 5.0, 5.0])


# ---------------------------------------------------------------------------
# 6. Dry run / execute scaffold
# ---------------------------------------------------------------------------
class TestDryRunAndScaffold(unittest.TestCase):
    def test_dry_run_writes_plan_without_importing_ansys(self):
        cfg = PlanarWinding3DConfig()
        real_import = builtins.__import__
        seen_imports = []

        def guarded_import(name, *args, **kwargs):
            if name == "ansys" or name.startswith("ansys.") or name == "pyaedt" or name.startswith("pyaedt."):
                seen_imports.append(name)
                raise AssertionError(f"dry run must not import {name}")
            return real_import(name, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / PLAN_FILENAME
            with mock.patch.object(builtins, "__import__", side_effect=guarded_import):
                result = run_planar3d_simulation(cfg, tmp)  # execute defaults to False
            self.assertEqual(seen_imports, [])
            self.assertTrue(plan_path.is_file())
            self.assertLess(plan_path.stat().st_size, 100 * 1024)
            on_disk = json.loads(plan_path.read_text(encoding="utf-8"))
            self.assertEqual(result["status"], STATUS_DRY_RUN)
            self.assertEqual(result["plan_status"], STATUS_DRY_RUN_PLAN)
            self.assertEqual(result["plan"]["status"], STATUS_DRY_RUN_PLAN)
            self.assertEqual(on_disk["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
            self.assertEqual(result["plan_file"], str(plan_path))
            self.assertTrue(result["plan_written"])
            self.assertEqual(on_disk["config"], cfg.to_dict())
            self.assertEqual(on_disk["geometry_plan"], cfg.to_geometry_plan())
            for key in ("executed", "solve_executed", "verified_live", "is_solver_result"):
                self.assertIs(on_disk[key], False, key)
                self.assertIs(result[key], False, "result." + key)
            self.assertFalse(result["workdir_created"])
            self.assertFalse(result["solve_completed"])
            self.assertEqual(result["solve_calls"], 0)
            self.assertEqual(on_disk["hardware_release_status"], "NOT_RELEASED")
            self.assertEqual(on_disk["schema_version"], runner.PLAN_SCHEMA_VERSION)
            self.assertNotIn("analyze", json.dumps(on_disk).lower())
            json.dumps(on_disk, allow_nan=False)

    def test_dry_run_does_not_create_missing_workdir_or_touch_fake_ansys(self):
        cfg = PlanarWinding3DConfig()
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does_not_exist" / "nested"
            result = run_planar3d_simulation(cfg, missing, execute=False)
            self.assertFalse(missing.exists())
            self.assertFalse((Path(tmp) / "does_not_exist").exists())
        self.assertEqual(result["status"], STATUS_DRY_RUN)
        self.assertFalse(result["plan_written"])
        self.assertIsNone(result["plan_file"])
        self.assertIn("does not exist", result["plan_write_note"])
        self.assertEqual(result["plan"]["status"], STATUS_DRY_RUN_PLAN)
        self.assertEqual(result["plan"]["geometry_plan"], cfg.to_geometry_plan())
        self.assertFalse(result["workdir_created"])

        # A fake ansys.aedt.core present in sys.modules is never touched by the dry run.
        calls = []
        fake_core = mock.MagicMock()

        def record_use(*args, **kwargs):
            calls.append((args, kwargs))
            return mock.MagicMock()

        fake_core.Maxwell3d.side_effect = record_use
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                sys.modules,
                {
                    "ansys": mock.MagicMock(),
                    "ansys.aedt": mock.MagicMock(),
                    "ansys.aedt.core": fake_core,
                    "pyaedt": mock.MagicMock(),
                },
            ):
                result = run_planar3d_simulation(cfg, tmp)
        self.assertEqual(calls, [])
        self.assertEqual(fake_core.mock_calls, [])
        self.assertEqual(result["status"], STATUS_DRY_RUN)

    def test_dry_run_rejects_file_as_workdir_and_bad_arguments(self):
        cfg = PlanarWinding3DConfig()
        with tempfile.TemporaryDirectory() as tmp:
            file_path = Path(tmp) / "a_file.txt"
            file_path.write_text("x", encoding="utf-8")
            with self.assertRaises(ValueError):
                run_planar3d_simulation(cfg, file_path, execute=False)
            with self.assertRaises(TypeError):
                run_planar3d_simulation({"frequencies_hz": [1.0]}, tmp)  # type: ignore[arg-type]
            with self.assertRaises(TypeError):
                run_planar3d_simulation(None, tmp)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                run_planar3d_simulation(cfg, tmp, execute="yes")  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                run_planar3d_simulation(cfg, tmp, execute=1)  # type: ignore[arg-type]

    def test_execute_true_is_an_unexecuted_scaffold(self):
        cfg = PlanarWinding3DConfig()
        real_import = builtins.__import__
        seen_imports = []

        def guarded_import(name, *args, **kwargs):
            if name == "ansys" or name.startswith("ansys.") or name == "pyaedt" or name.startswith("pyaedt."):
                seen_imports.append(name)
                raise AssertionError(f"execute scaffold must not import {name}")
            return real_import(name, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            missing = tmp_path / "missing" / "nested"
            with mock.patch.object(builtins, "__import__", side_effect=guarded_import):
                result = run_planar3d_simulation(cfg, missing, execute=True)
            self.assertEqual(seen_imports, [])
            self.assertFalse(missing.exists())
            self.assertFalse((tmp_path / "missing").exists())

            existing = tmp_path / "existing"
            existing.mkdir()
            with mock.patch.object(builtins, "__import__", side_effect=guarded_import):
                result_existing = run_planar3d_simulation(cfg, existing, execute=True)
            self.assertEqual(list(existing.iterdir()), [])
            self.assertEqual(seen_imports, [])

        for res in (result, result_existing):
            self.assertEqual(res["status"], STATUS_EXECUTE_SCAFFOLD)
            self.assertIs(res["execute_requested"], True)
            self.assertIs(res["executed"], False)
            self.assertIs(res["session_opened"], False)
            self.assertIs(res["model_built"], False)
            self.assertIs(res["solve_executed"], False)
            self.assertIs(res["solve_calls"], 0)
            self.assertIs(res["verified_live"], False)
            self.assertIs(res["is_solver_result"], False)
            self.assertIs(res["plan_written"], False)
            self.assertIs(res["workdir_created"], False)
            self.assertIsNone(res["error"])
            self.assertEqual(res["status"], "UNVERIFIED_NOT_EXECUTED")
            self.assertNotIn("LIVE", res["status"])
            self.assertFalse(res["status"].startswith("VERIFIED"))
            self.assertTrue(res["scaffold_steps_not_executed"])
            self.assertEqual(res["plan"]["status"], STATUS_DRY_RUN_PLAN)
            self.assertIn("scaffold", res["note"].lower())
            self.assertIs(res["plan"]["executed"], False)
            json.dumps(res, allow_nan=False)

    def test_module_source_contains_no_ansys_import_or_solve_call(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        lowered = source.lower()
        self.assertNotIn("import ansys", lowered)
        self.assertNotIn("import pyaedt", lowered)
        self.assertNotIn("from ansys", lowered)
        self.assertNotIn("from pyaedt", lowered)
        self.assertNotIn(".analyze(", source)
        self.assertNotIn("m3d.analyze", source)

    def test_dry_run_and_plan_generation_work_with_ansys_imports_blocked(self):
        code = textwrap.dedent(
            f"""
            import importlib.abc
            import json
            import sys
            import tempfile
            from pathlib import Path

            sys.path.insert(0, {str(ROOT / "src")!r})

            class BlockAnsys(importlib.abc.MetaPathFinder):
                def find_spec(self, fullname, path=None, target=None):
                    if fullname.split(".")[0] in ("ansys", "pyaedt"):
                        raise ImportError("blocked for test: " + fullname)
                    return None

            sys.meta_path.insert(0, BlockAnsys())

            from planarmag.solvers.maxwell import planar3d_runner as runner

            cfg = runner.PlanarWinding3DConfig(n_layers=4, layer_sequence="PSPS")
            plan = cfg.to_geometry_plan()
            json.dumps(plan, allow_nan=False)
            assert plan["executed"] is False
            assert all(op["executed"] is False for op in plan["operations"])

            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                missing = tmp_path / "not_created" / "nested"
                res_missing = runner.run_planar3d_simulation(cfg, missing, execute=False)
                assert res_missing["status"] == "UNVERIFIED_DRY_RUN"
                assert res_missing["plan_written"] is False
                assert not missing.exists() and not missing.parent.exists()

                existing = tmp_path / "existing"
                existing.mkdir()
                res_existing = runner.run_planar3d_simulation(cfg, existing)
                assert res_existing["status"] == "UNVERIFIED_DRY_RUN"
                assert res_existing["plan_written"] is True
                assert (existing / runner.PLAN_FILENAME).is_file()

                res_exec = runner.run_planar3d_simulation(cfg, missing, execute=True)
                assert res_exec["status"] == runner.STATUS_EXECUTE_SCAFFOLD
                assert res_exec["executed"] is False
                assert not missing.exists()

            leaked = sorted(m for m in sys.modules if m.split(".")[0] in ("ansys", "pyaedt"))
            assert not leaked, leaked
            print("PLANAR3D_DRY_RUN_NO_ANSYS_OK")
            """
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("PLANAR3D_DRY_RUN_NO_ANSYS_OK", proc.stdout)


# ---------------------------------------------------------------------------
# 7. Consistency with winding synthesis 4P4S block / interleaved
# ---------------------------------------------------------------------------
class TestWindingSynthesisConsistency(unittest.TestCase):
    @staticmethod
    def _p_cfg(layers: int = 4, connection: str = "series"):
        from planarmag.winding import WindingLayerConfig

        return WindingLayerConfig(
            symbol="P", winding_id="W_P", name="Primary", side="primary",
            layer_count=layers, turns_per_layer=1, connection=connection,
        )

    @staticmethod
    def _s_cfg(layers: int = 4, connection: str = "series"):
        from planarmag.winding import WindingLayerConfig

        return WindingLayerConfig(
            symbol="S", winding_id="W_S", name="Secondary", side="secondary",
            layer_count=layers, turns_per_layer=1, connection=connection,
        )

    def test_4p4s_block_and_interleaved_match_synthesis_and_to_foil_layers(self):
        from planarmag.winding import synthesize_winding, to_foil_layers

        for template, expected_sequence, expected_signs in (
            ("block", "PPPPSSSS", [1, 1, 1, 1, -1, -1, -1, -1]),
            ("interleaved", "PSPSPSPS", [1, -1, 1, -1, 1, -1, 1, -1]),
        ):
            with self.subTest(template=template):
                res = synthesize_winding([self._p_cfg(4), self._s_cfg(4)], template=template)
                foils = to_foil_layers(
                    res.graph,
                    thickness_m=70.0e-6,
                    width_m=10.0e-3,
                    reference_winding_id="W_P",
                    reference_current_rms_a=10.0,
                )
                cfg = PlanarWinding3DConfig(
                    n_layers=8,
                    layer_sequence=res.sequence,
                    turns_per_layer=(1, 1),
                    winding_connections=("series", "series"),
                    primary_current_rms_a=10.0,
                    copper_thickness_m=70.0e-6,
                    dielectric_thickness_m=100.0e-6,
                    outer_width_m=10.0e-3,
                )
                # Sequence, layer ids, stack order and per-layer signed currents all agree.
                self.assertEqual(res.sequence, expected_sequence)
                self.assertEqual(cfg.layer_sequence, res.sequence)
                self.assertEqual(tuple(cfg.layer_ids), res.layer_ids)
                self.assertEqual([layer.layer_id for layer in res.layers], [f.layer_id for f in foils])
                self.assertEqual([f.layer_id for f in foils], list(cfg.layer_ids))
                self.assertEqual([f.current_rms_a for f in foils], list(cfg.layer_signed_currents_a))
                self.assertEqual(list(cfg.layer_current_signs), expected_signs)
                self.assertEqual(cfg.winding_connections, ("series", "series"))
                self.assertEqual(cfg.secondary_current_rms_a, -10.0)
                self.assertAlmostEqual(cfg.net_layer_current_a, 0.0, places=12)
                self.assertTrue(cfg.magnetic_window_closed_1d)
                for synth_layer, foil, plan_layer in zip(res.layers, foils, cfg.to_geometry_plan()["layers"]):
                    self.assertEqual(plan_layer["order_index"], synth_layer.order_index)
                    self.assertEqual(plan_layer["layer_id"], synth_layer.layer_id)
                    self.assertEqual(plan_layer["winding_local_index"], synth_layer.local_index)
                    self.assertEqual(
                        plan_layer["winding_symbol"],
                        "P" if synth_layer.winding_id == "W_P" else "S",
                    )
                    expected_layer_current = 10.0 if synth_layer.symbol == "P" else -10.0
                    self.assertEqual(plan_layer["layer_current_rms_signed_a"], foil.current_rms_a)
                    self.assertEqual(plan_layer["layer_current_rms_signed_a"], expected_layer_current)
                    self.assertEqual(plan_layer["box_names"], [f"layer_{synth_layer.order_index + 1:02d}_{synth_layer.layer_id}"])
                # Ampere-turn balance is the same closed-window condition as Thevenin/Dowell 1-D stacks.
                self.assertAlmostEqual(sum(f.current_rms_a for f in foils), 0.0, places=12)
                self.assertEqual(cfg.n_primary_layers, 4)
                self.assertEqual(cfg.n_secondary_layers, 4)
                self.assertEqual(cfg.primary_total_turns, 4)
                self.assertEqual(cfg.secondary_total_turns, 4)

    def test_study_configs_use_synthesis_layer_sequences(self):
        configs = build_4p4s_study_configs()
        self.assertEqual(set(configs), {"block_4P4S", "interleaved_4P4S"})
        block = configs["block_4P4S"]
        inter = configs["interleaved_4P4S"]
        self.assertEqual(block.layer_sequence, "PPPPSSSS")
        self.assertEqual(inter.layer_sequence, "PSPSPSPS")
        self.assertEqual(block.layer_ids, ("P1", "P2", "P3", "P4", "S1", "S2", "S3", "S4"))
        self.assertEqual(inter.layer_ids, ("P1", "S1", "P2", "S2", "P3", "S3", "P4", "S4"))
        self.assertEqual(block.layer_current_signs, (1, 1, 1, 1, -1, -1, -1, -1))
        self.assertEqual(inter.layer_current_signs, (1, -1, 1, -1, 1, -1, 1, -1))
        self.assertEqual(block.layer_signed_currents_a, (10.0,) * 4 + (-10.0,) * 4)
        self.assertEqual(inter.layer_signed_currents_a, (10.0, -10.0) * 4)
        self.assertNotEqual(block.layer_sequence, inter.layer_sequence)
        # Same geometry / material / operating point; only layer order differs.
        for attr in (
            "n_layers", "copper_thickness_m", "dielectric_thickness_m", "outer_length_m",
            "outer_width_m", "inner_length_m", "inner_width_m", "frequencies_hz",
            "primary_current_rms_a", "secondary_current_rms_a", "mesh_max_length_m",
        ):
            self.assertEqual(getattr(block, attr), getattr(inter, attr), attr)
        self.assertEqual(block.stack_height_mm, inter.stack_height_mm)
        self.assertEqual(make_4p4s_config("block").to_dict(), block.to_dict())
        with self.assertRaises(ValueError):
            make_4p4s_config("not-a-template")

    def test_two_layer_and_parallel_cases_match_synthesis_to_foil_layers(self):
        from planarmag.winding import synthesize_winding, to_foil_layers

        # 2-layer PS series block.
        res2 = synthesize_winding([self._p_cfg(1), self._s_cfg(1)], template="block")
        foils2 = to_foil_layers(
            res2.graph, thickness_m=70.0e-6, width_m=10.0e-3,
            reference_winding_id="W_P", reference_current_rms_a=10.0,
        )
        cfg2 = PlanarWinding3DConfig(
            n_layers=2, layer_sequence=res2.sequence, primary_current_rms_a=10.0,
            frequencies_hz=(100.0e3,),
        )
        self.assertEqual(res2.sequence, "PS")
        self.assertEqual([f.layer_id for f in foils2], list(cfg2.layer_ids))
        self.assertEqual([f.current_rms_a for f in foils2], list(cfg2.layer_signed_currents_a))

        # Parallel / mixed connections on 2P2S.
        for connections, reference_current in (
            (("parallel", "parallel"), 10.0),
            (("parallel", "series"), 10.0),
            (("series", "parallel"), 10.0),
        ):
            with self.subTest(connections=connections):
                res = synthesize_winding(
                    [self._p_cfg(2, connections[0]), self._s_cfg(2, connections[1])], template="block"
                )
                foils = to_foil_layers(
                    res.graph, thickness_m=70.0e-6, width_m=10.0e-3,
                    reference_winding_id="W_P", reference_current_rms_a=reference_current,
                )
                cfg = PlanarWinding3DConfig(
                    n_layers=4, layer_sequence=res.sequence, winding_connections=connections,
                    primary_current_rms_a=reference_current,
                )
                self.assertEqual(res.sequence, "PPSS")
                self.assertEqual([f.layer_id for f in foils], list(cfg.layer_ids))
                self.assertEqual([f.current_rms_a for f in foils], list(cfg.layer_signed_currents_a))
                self.assertAlmostEqual(cfg.net_layer_current_a, 0.0, places=12)
                self.assertTrue(cfg.magnetic_window_closed_1d)

        # Custom "PSSP" order matches synthesis custom sequence too.
        res_custom = synthesize_winding([self._p_cfg(2), self._s_cfg(2)], template="custom", sequence="PSSP")
        foils_custom = to_foil_layers(
            res_custom.graph, thickness_m=70.0e-6, width_m=10.0e-3,
            reference_winding_id="W_P", reference_current_rms_a=10.0,
        )
        cfg_custom = PlanarWinding3DConfig(
            n_layers=4, layer_sequence=res_custom.sequence, primary_current_rms_a=10.0
        )
        self.assertEqual(list(cfg_custom.layer_ids), ["P1", "S1", "S2", "P2"])
        self.assertEqual([f.current_rms_a for f in foils_custom], list(cfg_custom.layer_signed_currents_a))


# ---------------------------------------------------------------------------
# 8. Artifact
# ---------------------------------------------------------------------------
class TestPlanar3DArtifact(PlanarAssertMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = ARTIFACT_PATH.read_text(encoding="utf-8")
        cls.artifact = json.loads(cls.text)

    def test_artifact_file_exists_compact_and_under_100kb(self):
        self.assertTrue(ARTIFACT_PATH.is_file())
        self.assertLess(ARTIFACT_PATH.stat().st_size, ARTIFACT_SIZE_LIMIT_BYTES)
        self.assertLess(ARTIFACT_PATH.stat().st_size, 100 * 1024)
        self.assertEqual(self.artifact["schema_version"], runner.ARTIFACT_SCHEMA_VERSION)
        self.assertEqual(self.artifact["status"], STATUS_DRY_RUN_PLAN)
        self.assertIs(self.artifact["executed"], False)
        self.assertIs(self.artifact["solve_executed"], False)
        self.assertIs(self.artifact["verified_live"], False)
        self.assertIs(self.artifact["is_solver_result"], False)
        self.assertEqual(self.artifact["hardware_release_status"], "NOT_RELEASED")
        self.assertIn("COUPON", self.artifact["model_scope"])
        self.assertIn("NOT_A_TRANSFORMER", self.artifact["model_scope"])
        self.assertIn("NO_CORE", self.artifact["model_scope"])
        self.assertIn("NO_MANUFACTURING", self.artifact["model_scope"])
        json.dumps(self.artifact, allow_nan=False)

    def test_artifact_contains_both_4p4s_layer_orders_and_flags(self):
        self.assertAllExecutedFalse(self.artifact)
        lowered = self.text.lower()
        self.assertNotIn("analyze", lowered)
        configs = self.artifact["configs"]
        self.assertEqual(set(configs), {"block_4P4S", "interleaved_4P4S"})
        block, inter = configs["block_4P4S"], configs["interleaved_4P4S"]
        self.assertEqual(block["template"], "block")
        self.assertEqual(block["layer_sequence"], "PPPPSSSS")
        self.assertEqual(block["winding_layer_ids"], ["P1", "P2", "P3", "P4", "S1", "S2", "S3", "S4"])
        self.assertEqual(block["layer_signed_currents_a"], [10.0] * 4 + [-10.0] * 4)
        self.assertEqual(inter["template"], "interleaved")
        self.assertEqual(inter["layer_sequence"], "PSPSPSPS")
        self.assertEqual(inter["winding_layer_ids"], ["P1", "S1", "P2", "S2", "P3", "S3", "P4", "S4"])
        self.assertEqual(inter["layer_signed_currents_a"], [10.0, -10.0] * 4)
        for entry in (block, inter):
            plan = entry["geometry_plan"]
            self.assertIs(plan["executed"], False)
            self.assertIs(plan["solve_included_in_plan"], False)
            self.assertEqual(entry["config"]["n_layers"], 8)
            self.assertEqual(plan["operation_counts"]["m3d.modeler.create_box"], 8)
            self.assertEqual(plan["operation_counts"]["m3d.assign_current"], 16)
            self.assertTrue(plan["non_overlap_check"]["ok"])
            self.assertEqual(len(plan["layers"]), 8)
            self.assertIn("COUPON", plan["model_scope"])
            self.assertNotIn("m3d.analyze", json.dumps(plan))

    def test_artifact_layer_geometry_spacing_and_signs(self):
        table = self.artifact["comparison"]["layer_table"]
        self.assertEqual(len(table), 8)
        for index, row in enumerate(table):
            self.assertEqual(row["order_index"], index)
            self.assertEqual(row["layer_index"], index + 1)
            self.assertAlmostEqual(row["z_bottom_mm"], index * 0.17, places=9)
            self.assertAlmostEqual(row["z_top_mm"], index * 0.17 + 0.07, places=9)
            if index < 7:
                self.assertAlmostEqual(row["gap_to_next_mm"], 0.1, places=9)
            else:
                self.assertIsNone(row["gap_to_next_mm"])
            self.assertEqual(row["block_box_names"], [f"layer_{index + 1:02d}_{row['block_layer_id']}"])
            self.assertEqual(
                row["interleaved_box_names"], [f"layer_{index + 1:02d}_{row['interleaved_layer_id']}"]
            )
        self.assertEqual(
            [row["block_layer_id"] for row in table],
            ["P1", "P2", "P3", "P4", "S1", "S2", "S3", "S4"],
        )
        self.assertEqual(
            [row["interleaved_layer_id"] for row in table],
            ["P1", "S1", "P2", "S2", "P3", "S3", "P4", "S4"],
        )
        self.assertEqual(
            [row["block_current_sign"] for row in table], [1, 1, 1, 1, -1, -1, -1, -1]
        )
        self.assertEqual(
            [row["interleaved_current_sign"] for row in table], [1, -1, 1, -1, 1, -1, 1, -1]
        )
        comparison = self.artifact["comparison"]
        self.assertEqual(comparison["block_current_signs"], [1, 1, 1, 1, -1, -1, -1, -1])
        self.assertEqual(comparison["interleaved_current_signs"], [1, -1, 1, -1, 1, -1, 1, -1])
        self.assertIs(comparison["same_stack_height_mm"], True)
        self.assertIs(comparison["same_copper_volume_mm3"], True)
        self.assertIs(comparison["same_dc_reference_loss_w"], True)
        self.assertAlmostEqual(comparison["block_dc_reference_loss_w"], comparison["interleaved_dc_reference_loss_w"], places=12)

        shared = self.artifact["study_definition"]["shared_parameters"]
        self.assertEqual(shared["n_layers"], 8)
        self.assertEqual(shared["winding_layers"], {"P": 4, "S": 4})
        self.assertEqual(shared["winding_connections"], {"P": "series", "S": "series"})
        self.assertEqual(shared["turns_per_layer"], {"P": 1, "S": 1})
        self.assertEqual(shared["total_turns"], {"P": 4, "S": 4})
        self.assertAlmostEqual(shared["copper_thickness_um"], 70.0, places=9)
        self.assertAlmostEqual(shared["dielectric_thickness_um"], 100.0, places=9)
        self.assertAlmostEqual(shared["stack_height_mm"], 1.26, places=9)
        self.assertEqual(shared["outer_length_mm"], 20.0)
        self.assertEqual(shared["outer_width_mm"], 10.0)
        self.assertEqual(shared["frequencies_khz"], [100.0, 200.0, 300.0, 400.0])
        self.assertAlmostEqual(shared["mesh_max_length_um"], 25.0, places=9)
        self.assertEqual(shared["live_region_pad_mm"], [0.0, 0.0, 10.0, 10.0, 10.0, 10.0])

    def test_artifact_study_scope_and_analysis_approach(self):
        study = self.artifact["study_definition"]
        scope_text = (study["coupon_scope"] + " " + " ".join(self.artifact["limitations"])).lower()
        self.assertIn("simplified", scope_text)
        self.assertIn("not a complete planar transformer", scope_text)
        self.assertIn("not a magnetic core", scope_text)
        self.assertIn("not a manufacturing", scope_text)
        self.assertIn("no solver result", scope_text)
        approach = study["analysis_approach"]
        self.assertGreaterEqual(len(approach), 4)
        for phase in approach:
            self.assertIs(phase["executed"], False)
            self.assertTrue(phase["detail"])
        self.assertIn("hypothesis", study["comparison_hypothesis_not_result"].lower())
        self.assertTrue(self.artifact["next_steps"])
        self.assertIn("no solver result", " ".join(self.artifact["limitations"]).lower())

    def test_artifact_matches_current_dry_run_generation(self):
        fresh = build_planar3d_study_artifact()
        self.assertIn("generated_at_utc", fresh)
        fresh_without_ts = {k: v for k, v in fresh.items() if k != "generated_at_utc"}
        stored_without_ts = {k: v for k, v in self.artifact.items() if k != "generated_at_utc"}
        self.assertEqual(fresh_without_ts, stored_without_ts)
        configs = build_4p4s_study_configs()
        for study_id in ("block_4P4S", "interleaved_4P4S"):
            entry = self.artifact["configs"][study_id]
            cfg = configs[study_id]
            self.assertEqual(entry["config"], cfg.to_dict())
            self.assertEqual(entry["geometry_plan"], cfg.to_geometry_plan())


if __name__ == "__main__":
    unittest.main()
