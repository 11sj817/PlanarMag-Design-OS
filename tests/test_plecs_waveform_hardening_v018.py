"""Offline hardening tests for planarmag.solvers.plecs.waveform_analysis (V0.1.8).

Covers the P2/P3 findings from docs/reviews/analytical_modules_audit_v017.md:
summary-referenced CSV path confinement, finite-result enforcement for extreme inputs,
duplicate JSON key rejection, strict CSV numeric tokens and the P3 phase/period items.

All temporary files live under D:\\Temp\\19863\\opencode\\v018_wave_tmp and are removed
by tearDown. No PLECS process, RPC, socket, HTTP connection, registry access or solver
is used. Every parsed/synthetic document produced here remains PARSED_UNVERIFIED or
SYNTHETIC_ONLY and is not simulation/hardware evidence (NOT_RELEASED).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.solvers.plecs import waveform_analysis as wa

TEMP_BASE = Path(tempfile.gettempdir()) / "pmdos_v018_wave_tmp"

CSV_ROWS = (
    (0.0, 1.0),
    (0.25, 2.0),
    (0.5, 3.0),
    (0.75, 2.0),
    (1.0, 1.0),
)


def _csv_text(rows=CSV_ROWS, names=("signal_1",)):
    lines = [",".join(("time_s",) + tuple(names))]
    for row in rows:
        lines.append(",".join(f"{value:.9g}" for value in row))
    return "\n".join(lines) + "\n"


def _write_csv(path: Path, rows=CSV_ROWS, names=("signal_1",)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_csv_text(rows=rows, names=names).encode("utf-8"))
    return path


def _csv_metadata(csv_path: Path, rows=CSV_ROWS, names=("signal_1",)) -> dict:
    raw = csv_path.read_bytes()
    return {
        "rows": len(rows),
        "columns": 1 + len(names),
        "signal_count": len(names),
        "first": rows[0][0],
        "last": rows[-1][0],
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw),
    }


def _summary_dict(
    target_csv: Path,
    path_value: str,
    *,
    rows=CSV_ROWS,
    names=("signal_1",),
    verification_status: str = "UNVERIFIED",
    result_shape_override: dict | None = None,
) -> dict:
    meta = _csv_metadata(target_csv, rows=rows, names=names)
    result_shape = {
        "csv_rows": meta["rows"],
        "signal_count": meta["signal_count"],
        "time_first_s": meta["first"],
        "time_last_s": meta["last"],
    }
    if result_shape_override:
        result_shape.update(result_shape_override)
    return {
        "schema_version": "plecs_llc_sim_result_v015",
        "generated_at": "2026-12-29T00:00:00+00:00",
        "run_id": "v018_hardening_fixture",
        "model_name": "SYNTHETIC_V018_HARDENING_FIXTURE",
        "source_model_sha256": "0" * 64,
        "simulation_window": {"start_s": 0.0, "end_s": 1.0},
        "verification_status": verification_status,
        "verification_note": "synthetic fixture; not simulation evidence",
        "result_shape": result_shape,
        "per_signal_stats": [],
        "raw_result": {"sha256": "0" * 64, "size_bytes": 0},
        "waveform_csv": {
            "path": path_value,
            "rows": meta["rows"],
            "columns": meta["columns"],
            "sha256": meta["sha256"],
            "size_bytes": meta["size_bytes"],
        },
        "other_result_keys": [],
    }


def _assert_all_finite_numbers(value, path="root"):
    if isinstance(value, float):
        if not math.isfinite(value):
            raise AssertionError(f"{path} contains non-finite float {value!r}")
    elif isinstance(value, dict):
        for key, item in value.items():
            _assert_all_finite_numbers(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_all_finite_numbers(item, f"{path}[{index}]")


def _uniform_time(duration_s: float, n_samples: int, start_s: float = 0.0) -> list[float]:
    return [start_s + duration_s * index / float(n_samples - 1) for index in range(n_samples)]


class _V018TempCase(unittest.TestCase):
    def setUp(self):
        TEMP_BASE.mkdir(parents=True, exist_ok=True)
        self._td = tempfile.TemporaryDirectory(prefix="wave_hard_", dir=str(TEMP_BASE))
        self.base = Path(self._td.name)
        self.work = self.base / "work"
        self.work.mkdir()
        self.outside = self.base / "outside"
        self.outside.mkdir()
        self.outside_csv = _write_csv(
            self.outside / "outside.csv",
            rows=((0.0, 9876.0), (0.25, 9875.0), (0.5, 9874.0), (0.75, 9873.0), (1.0, 9872.0)),
        )

    def tearDown(self):
        self._td.cleanup()
        try:
            TEMP_BASE.rmdir()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# P2-2: summary CSV path confinement
# ---------------------------------------------------------------------------


class TestPathConfinement(_V018TempCase):
    def _write_summary(self, directory: Path, name: str, summary: dict) -> Path:
        path = directory / name
        path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def test_load_rejects_absolute_outside_path_without_reading(self):
        summary = _summary_dict(self.outside_csv, str(self.outside_csv))
        summary_path = self._write_summary(self.work, "summary_abs_outside.json", summary)
        doc = wa.load_plecs_result_json(summary_path)
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertFalse(doc["waveform_parsed"])
        self.assertEqual(doc["signals"], {})
        self.assertIsNone(doc["time"])
        self.assertIsNone(doc["power"])
        self.assertEqual(doc["source"]["format"], "plecs_compact_result_json_v015_summary_only")
        record = doc["source"]["waveform_csv_path_resolution"]
        self.assertFalse(record["resolved"])
        self.assertIsNone(record["resolved_path"])
        self.assertEqual(record["status"], "rejected_outside_allowed_base")
        self.assertIn("outside the allowed", record["reason"])
        self.assertEqual(record["requested_path"], str(self.outside_csv))
        self.assertEqual(record["allowed_root_labels"], ["base_dir"])
        joined = " | ".join(doc["warnings"])
        self.assertIn("not readable/resolvable", joined)
        self.assertIn("rejected_outside_allowed_base", joined)
        self.assertNotIn("9876", joined)
        json.dumps(doc, ensure_ascii=False, allow_nan=False)
        _assert_all_finite_numbers(doc)

    def test_relative_dotdot_traversal_rejected_for_loader_and_base_dir(self):
        summary = _summary_dict(self.outside_csv, "../outside/outside.csv")
        summary_path = self._write_summary(self.work, "summary_dotdot.json", summary)
        loaded = wa.load_plecs_result_json(summary_path)
        self.assertFalse(loaded["waveform_parsed"])
        record = loaded["source"]["waveform_csv_path_resolution"]
        self.assertEqual(record["status"], "rejected_outside_allowed_base")
        self.assertFalse(record["resolved"])

        direct = wa.parse_plecs_result_json(summary, base_dir=self.work)
        self.assertEqual(direct["status"], "PARSED_UNVERIFIED")
        self.assertFalse(direct["waveform_parsed"])
        self.assertEqual(
            direct["source"]["waveform_csv_path_resolution"]["status"],
            "rejected_outside_allowed_base",
        )
        # Backslash form on Windows resolves the same way and is equally rejected.
        if os.sep == "\\":
            backslash = wa.parse_plecs_result_json(
                _summary_dict(self.outside_csv, r"..\outside\outside.csv"), base_dir=self.work
            )
            self.assertFalse(backslash["waveform_parsed"])
            self.assertEqual(
                backslash["source"]["waveform_csv_path_resolution"]["status"],
                "rejected_outside_allowed_base",
            )

    def test_absolute_inside_and_relative_subdir_paths_remain_allowed(self):
        inside = _write_csv(self.work / "inside.csv")
        nested = _write_csv(self.work / "sub" / "nested.csv")

        abs_summary_path = self._write_summary(
            self.work, "summary_abs_inside.json", _summary_dict(inside, str(inside))
        )
        abs_doc = wa.load_plecs_result_json(abs_summary_path)
        self.assertEqual(abs_doc["status"], "PARSED_UNVERIFIED")
        self.assertTrue(abs_doc["waveform_parsed"])
        record = abs_doc["source"]["waveform_csv_path_resolution"]
        self.assertTrue(record["resolved"])
        self.assertEqual(record["status"], "resolved")
        self.assertEqual(record["resolved_path"], str(inside.resolve()))
        self.assertEqual(abs_doc["source"]["resolved_waveform_csv_path"], str(inside.resolve()))
        self.assertTrue(abs_doc["consistency"]["all_available_checks_match"])
        self.assertFalse(record["legacy_unanchored_absolute"])
        json.dumps(abs_doc, ensure_ascii=False, allow_nan=False)

        relative_doc = wa.load_plecs_result_json(
            self._write_summary(self.work, "summary_relative.json", _summary_dict(inside, inside.name))
        )
        self.assertTrue(relative_doc["waveform_parsed"])
        self.assertEqual(
            relative_doc["source"]["waveform_csv_path_resolution"]["status"], "resolved"
        )

        nested_doc = wa.load_plecs_result_json(
            self._write_summary(
                self.work, "summary_nested.json", _summary_dict(nested, "sub/nested.csv")
            )
        )
        self.assertTrue(nested_doc["waveform_parsed"])
        self.assertEqual(
            nested_doc["source"]["resolved_waveform_csv_path"], str(nested.resolve())
        )

    def test_source_name_parent_and_explicit_base_dir_are_allowed_roots(self):
        inside = _write_csv(self.work / "inside.csv")
        summary = _summary_dict(inside, inside.name)
        from_source_parent = wa.parse_plecs_result_json(
            summary, source_name=str(self.work / "summary.json")
        )
        self.assertTrue(from_source_parent["waveform_parsed"])
        record = from_source_parent["source"]["waveform_csv_path_resolution"]
        self.assertEqual(record["status"], "resolved")
        self.assertEqual(record["allowed_root_labels"], ["source_name_parent"])

        escape = wa.parse_plecs_result_json(
            _summary_dict(self.outside_csv, "../outside/outside.csv"),
            source_name=str(self.work / "summary.json"),
        )
        self.assertFalse(escape["waveform_parsed"])
        self.assertEqual(
            escape["source"]["waveform_csv_path_resolution"]["status"],
            "rejected_outside_allowed_base",
        )

        from_base = wa.parse_plecs_result_json(summary, base_dir=self.work)
        self.assertTrue(from_base["waveform_parsed"])
        self.assertEqual(
            from_base["source"]["waveform_csv_path_resolution"]["allowed_root_labels"], ["base_dir"]
        )

    def test_absent_anchor_does_not_fall_back_to_cwd_or_unanchored_text(self):
        summary = _summary_dict(self.outside_csv, str(self.outside_csv))
        from_text = wa.parse_plecs_result_json(json.dumps(summary))
        self.assertEqual(from_text["status"], "PARSED_UNVERIFIED")
        self.assertFalse(from_text["waveform_parsed"])
        record = from_text["source"]["waveform_csv_path_resolution"]
        self.assertEqual(record["status"], "rejected_no_allowed_base")
        self.assertFalse(record["resolved"])
        self.assertEqual(record["allowed_roots"], [])
        joined = " | ".join(from_text["warnings"])
        self.assertIn("not readable/resolvable", joined)
        self.assertIn("rejected_no_allowed_base", joined)

        # Relative path without base_dir/source_name never resolves against CWD.
        inside = _write_csv(self.work / "inside.csv")
        relative = wa.parse_plecs_result_json(_summary_dict(inside, "../outside/outside.csv"))
        self.assertFalse(relative["waveform_parsed"])
        self.assertEqual(
            relative["source"]["waveform_csv_path_resolution"]["status"],
            "rejected_no_allowed_base",
        )
        # A bare source_name (no directory component) provides no allowed root either;
        # legacy unanchored absolute handling is limited to plain dict calls with no source_name.
        bare_source = wa.parse_plecs_result_json(summary, source_name="summary.json")
        self.assertFalse(bare_source["waveform_parsed"])
        self.assertEqual(
            bare_source["source"]["waveform_csv_path_resolution"]["status"],
            "rejected_no_allowed_base",
        )

    def test_legacy_in_memory_dict_absolute_path_is_flagged_not_anchored(self):
        inside = _write_csv(self.work / "inside.csv")
        summary = _summary_dict(inside, str(inside))
        doc = wa.parse_plecs_result_json(summary)  # direct in-memory dict, no base anchor
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertTrue(doc["waveform_parsed"])
        record = doc["source"]["waveform_csv_path_resolution"]
        self.assertEqual(record["status"], "resolved_legacy_absolute_no_base_anchor")
        self.assertTrue(record["legacy_unanchored_absolute"])
        self.assertTrue(record["resolved"])
        self.assertFalse(record["opt_in_used"])
        joined = " | ".join(doc["warnings"])
        self.assertIn("legacy unconfined mode", joined)
        self.assertIn("PARSED_UNVERIFIED", joined)
        self.assertNotIn("VERIFIED_LIVE", joined)
        json.dumps(doc, ensure_ascii=False, allow_nan=False)

    def test_unc_and_device_paths_rejected_even_with_opt_in(self):
        for raw_path in (r"\\server\share\wave.csv", "//server/share/wave.csv", r"\\?\C:\wave.csv"):
            with self.subTest(raw_path=raw_path):
                summary = _summary_dict(self.outside_csv, raw_path)
                direct = wa.parse_plecs_result_json(summary, base_dir=self.work)
                self.assertFalse(direct["waveform_parsed"])
                record = direct["source"]["waveform_csv_path_resolution"]
                self.assertEqual(record["status"], "rejected_unc_or_device_path")
                self.assertIsNone(record["resolved_path"])
                opt_in = wa.parse_plecs_result_json(
                    summary, base_dir=self.work, allow_external_waveform_csv=True
                )
                self.assertFalse(opt_in["waveform_parsed"])
                self.assertEqual(
                    opt_in["source"]["waveform_csv_path_resolution"]["status"],
                    "rejected_unc_or_device_path",
                )
        # UNC base_dir is refused as an allowed root.
        doc = wa.parse_plecs_result_json(
            _summary_dict(self.outside_csv, "outside.csv"), base_dir=r"\\server\share"
        )
        self.assertFalse(doc["waveform_parsed"])
        self.assertEqual(
            doc["source"]["waveform_csv_path_resolution"]["status"], "invalid_allowed_base"
        )

    def test_explicit_external_opt_in_resolves_and_keeps_parsed_unverified(self):
        summary = _summary_dict(self.outside_csv, str(self.outside_csv))
        summary_path = self._write_summary(self.work, "summary_opt_in.json", summary)
        loaded = wa.load_plecs_result_json(summary_path, allow_external_waveform_csv=True)
        self.assertEqual(loaded["status"], "PARSED_UNVERIFIED")
        self.assertTrue(loaded["waveform_parsed"])
        record = loaded["source"]["waveform_csv_path_resolution"]
        self.assertEqual(record["status"], "resolved_external_opt_in")
        self.assertTrue(record["opt_in_used"])
        self.assertTrue(record["allow_external_waveform_csv"])
        self.assertEqual(record["resolved_path"], str(self.outside_csv.resolve()))
        self.assertAlmostEqual(loaded["signals"]["signal_1"]["first"], 9876.0, places=12)
        joined = " | ".join(loaded["warnings"])
        self.assertIn("allow_external_waveform_csv=True", joined)
        self.assertIn("PARSED_UNVERIFIED", joined)
        self.assertNotIn("VERIFIED_LIVE", joined)
        json.dumps(loaded, ensure_ascii=False, allow_nan=False)

        anchored = wa.parse_plecs_result_json(
            summary, base_dir=self.work, allow_external_waveform_csv=True
        )
        self.assertTrue(anchored["waveform_parsed"])
        self.assertTrue(anchored["source"]["waveform_csv_path_resolution"]["opt_in_used"])

    def test_resolve_waveform_csv_false_records_not_requested(self):
        inside = _write_csv(self.work / "inside.csv")
        doc = wa.parse_plecs_result_json(
            _summary_dict(inside, inside.name),
            base_dir=self.work,
            resolve_waveform_csv=False,
        )
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertFalse(doc["waveform_parsed"])
        record = doc["source"]["waveform_csv_path_resolution"]
        self.assertEqual(record["status"], "not_requested")
        self.assertFalse(record["resolved"])
        self.assertIn("resolve_waveform_csv=False", " | ".join(doc["warnings"]))

    def test_symlink_escape_rejected_when_symlinks_available(self):
        link = self.work / "link.csv"
        try:
            os.symlink(self.outside_csv, link)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink creation not permitted on this host: {type(exc).__name__}: {exc}")
        self.assertTrue(link.is_file())
        self.assertEqual(link.resolve(), self.outside_csv.resolve())
        summary = _summary_dict(self.outside_csv, link.name)
        summary_path = self._write_summary(self.work, "summary_symlink.json", summary)
        doc = wa.load_plecs_result_json(summary_path)
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertFalse(doc["waveform_parsed"])
        record = doc["source"]["waveform_csv_path_resolution"]
        self.assertEqual(record["status"], "rejected_outside_allowed_base")
        self.assertFalse(record["resolved"])
        self.assertIsNone(record["resolved_path"])
        # Symlink pointing to a file inside the allowed root remains legal.
        inside = _write_csv(self.work / "inside.csv")
        inner_link = self.work / "inner_link.csv"
        try:
            os.symlink(inside, inner_link)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"second symlink creation not permitted: {exc}")
        inner = wa.load_plecs_result_json(
            self._write_summary(
                self.work, "summary_inner_link.json", _summary_dict(inside, inner_link.name)
            )
        )
        self.assertTrue(inner["waveform_parsed"])
        self.assertEqual(
            inner["source"]["waveform_csv_path_resolution"]["resolved_path"],
            str(inside.resolve()),
        )

    def test_private_resolver_records_status_and_path_wrapper(self):
        inside = _write_csv(self.work / "inside.csv")
        record = wa._resolve_csv_path_detailed(inside.name, base_dir=self.work, source_name=None)
        self.assertEqual(record["status"], "resolved")
        self.assertTrue(record["resolved"])
        self.assertEqual(record["resolved_path"], str(inside.resolve()))
        self.assertEqual(
            wa._resolve_csv_path(inside.name, base_dir=self.work, source_name=None),
            Path(record["resolved_path"]),
        )
        rejected = wa._resolve_csv_path_detailed(
            str(self.outside_csv), base_dir=self.work, source_name=None
        )
        self.assertEqual(rejected["status"], "rejected_outside_allowed_base")
        self.assertIsNone(wa._resolve_csv_path(str(self.outside_csv), base_dir=self.work, source_name=None))
        json.dumps(record, allow_nan=False)
        json.dumps(rejected, allow_nan=False)


# ---------------------------------------------------------------------------
# P2-2: non-finite / extreme numeric inputs and derived fields
# ---------------------------------------------------------------------------


class TestNonFiniteAndExtremeInputs(unittest.TestCase):
    def test_time_span_overflow_and_tiny_sample_rate_are_rejected(self):
        for stats_input in ([-1e308, 0.0, 1e308], [0.0, 1.0e-320]):
            with self.subTest(stats_input=stats_input):
                with self.assertRaises(wa.WaveformValidationError):
                    wa.compute_time_stats(stats_input)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform([-1e308, 0.0, 1e308], [0.0, 1.0, 0.0], harmonics=False)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform([0.0, 1.0e-320], [1.0, 2.0], harmonics=False)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(
                [0.0, 1.0e-320], [1.0, 2.0], harmonics=True, fundamental_hz=1.0e300
            )
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_harmonics(
                [0.0, 1.0e-320, 2.0e-320, 3.0e-320],
                [1.0, 2.0, 3.0, 2.0],
                fundamental_hz=1.0,
            )

    def test_signal_magnitude_overflow_rejected_in_stats_power_reference(self):
        cases = [
            ([0.0, 1.0], [1e308, 1e308]),
            ([0.0, 1.0], [-1e308, 1e308]),
            ([0.0, 1.0], [1e200, 1e200]),
            ([0.0, 1.0e-3], [1e308, 1e308]),
        ]
        for time, values in cases:
            with self.subTest(time=time, values=values):
                with self.assertRaises(wa.WaveformValidationError):
                    wa.analyze_waveform(time, values, harmonics=False)
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_power_energy([0.0, 1.0], [1e200, 1e200], [1e200, 1e200])
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_power_energy([0.0, 1.0], [1e308, 1e308], [1.0, 1.0])
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_power_energy(
                [0.0, 1.0], [0.0, 0.0], [0.0, 0.0], reference_power=[1e308, 1e308]
            )
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_power_energy(
                [0.0, 1e308], [1.0, 1.0], [1.0, 1.0], period_hz=1e308
            )

    def test_extreme_harmonics_rejected_without_nonfinite_fields(self):
        time = _uniform_time(1.0, 5)
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_harmonics(
                time, [1e308, -1e308, 1e308, -1e308, 1e308], fundamental_hz=1.0
            )
        above_nyquist = wa.compute_harmonics(
            time, [1.0, 2.0, 1.0, 2.0, 1.0], fundamental_hz=1e308
        )
        self.assertFalse(above_nyquist["available"])
        self.assertEqual(above_nyquist["reason"], "fundamental_not_below_nyquist")
        json.dumps(above_nyquist, allow_nan=False)
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_harmonics(
                [0.0, 0.25, 0.5, 0.75, 1.0],
                [1e308, 1e308, 1e308, 1e308, 1e308],
                fundamental_hz=1.0,
            )
        # Automatic fundamental search on moderate values still works.
        f0 = 1000.0
        t = _uniform_time(10.0 / f0, 1001)
        values = [3.0 * math.sin(2.0 * math.pi * f0 * value) for value in t]
        harm = wa.compute_harmonics(t, values)
        self.assertTrue(harm["available"])
        self.assertTrue(math.isfinite(harm["thd"]))

    def test_moderately_large_finite_values_still_produce_strict_json(self):
        doc = wa.analyze_waveform([0.0, 1.0], [1e150, 1e150], harmonics=False)
        self.assertEqual(doc["status"], "SYNTHETIC_ONLY")
        self.assertAlmostEqual(doc["signals"]["signal_1"]["mean"], 1e150, delta=1e140)
        self.assertAlmostEqual(doc["signals"]["signal_1"]["rms"], 1e150, delta=1e140)
        _assert_all_finite_numbers(doc)
        json.dumps(doc, ensure_ascii=False, allow_nan=False)
        power = wa.compute_power_energy([0.0, 1e-150], [1e150, 1e150], [1e150, 1e150])
        self.assertAlmostEqual(power["energy_j"], 1e150, delta=1e140)
        _assert_all_finite_numbers(power)
        json.dumps(power, allow_nan=False)

    def test_huge_python_integers_rejected_as_waveform_validation_error(self):
        huge = 10 ** 400
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform([0.0, 1.0], [1.0, huge], harmonics=False)
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_time_stats([0.0, huge])
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_result_json(
                '{"Time": [0, ' + str(huge) + '], "Values": [[1.0], [2.0]]}'
            )
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_result_json({"Time": [0.0, 1.0], "Values": [[1.0], [huge]]})

    def test_csv_strict_tokens_and_extreme_values(self):
        # Python float() accepts underscores; the strict CSV parser must not.
        for token in ("1_0", "1_000.5", "0x10", "1d3", "Infinity", "nan", "inf", "\u0661"):
            with self.subTest(token=token):
                text = f"time_s,a\n0,{token}\n1,2\n"
                with self.assertRaises(wa.WaveformValidationError):
                    wa.parse_plecs_waveform_csv_text(text)
        valid = "time_s,a\n0,1.0\n1,+2.5e-3\n2,.5\n"
        doc = wa.parse_plecs_waveform_csv_text(valid)
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertAlmostEqual(doc["signals"]["a"]["last"], 0.5, places=12)
        # Extreme finite tokens are parsed but derived overflow is rejected.
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_waveform_csv_text("time_s,a\n0,1\n1,1e400\n")
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_waveform_csv_text("time_s,a\n0,1e308\n1,1e308\n")
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_waveform_csv_text("time_s,a\n-1e308,1\n1e308,2\n")

    def test_json_rejects_nonfinite_and_extreme_derived_fields(self):
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_result_json('{"Time": [0, 1e400], "Values": [[1.0], [2.0]]}')
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_result_json(
                {"Time": [-1e308, 0.0, 1e308], "Values": [[1.0], [2.0], [3.0]]}
            )
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_result_json({"Time": [0.0, 1.0], "Values": [[1e308], [1e308]]})
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_result_json('{"Time": [0, 1], "Values": [[NaN], [1]]}')
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_result_json({"Time": [0.0, 1.0], "Values": [[float("nan")], [1.0]]})

    def test_summary_extreme_metadata_does_not_crash_or_emit_nonfinite(self):
        TEMP_BASE.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(prefix="wave_meta_", dir=str(TEMP_BASE)) as td:
                work = Path(td)
                csv_path = _write_csv(work / "inside.csv")
                summary = _summary_dict(
                    csv_path,
                    csv_path.name,
                    result_shape_override={"time_first_s": 10 ** 400, "time_last_s": 1e308},
                )
                doc = wa.parse_plecs_result_json(summary, base_dir=work)
                self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
                self.assertTrue(doc["waveform_parsed"])
                self.assertIsNone(doc["consistency"]["checks"]["time_first_match"])
                self.assertFalse(doc["consistency"]["checks"]["time_last_match"])
                _assert_all_finite_numbers(doc)
                # Huge finite metadata is strict-JSON; non-finite metadata is rejected.
                json_text = json.dumps(summary)
                from_text = wa.parse_plecs_result_json(json_text, base_dir=work)
                self.assertTrue(from_text["waveform_parsed"])
                bad = _summary_dict(csv_path, csv_path.name)
                bad["per_signal_stats"] = [{"mean": float("inf")}]
                with self.assertRaises(wa.WaveformValidationError):
                    wa.parse_plecs_result_json(bad, base_dir=work)
        finally:
            try:
                TEMP_BASE.rmdir()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# P3: duplicate JSON keys
# ---------------------------------------------------------------------------


class TestDuplicateJsonKeys(unittest.TestCase):
    def test_duplicate_keys_rejected_in_raw_nested_and_summary_json(self):
        raw_dup = (
            '{"Time": [0, 1, 2], "Time": [0, 1], "Values": [[1.0], [2.0]]}'
        )
        with self.assertRaises(wa.WaveformValidationError) as ctx:
            wa.parse_plecs_result_json(raw_dup)
        self.assertIn("duplicate JSON object key", str(ctx.exception))
        self.assertIn("Time", str(ctx.exception))

        nested_dup = (
            '{"captured_at": "a", "captured_at": "b", '
            '"result": {"Time": [0, 1], "Values": [[1.0], [2.0]]}}'
        )
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_result_json(nested_dup)

        values_dup = (
            '{"Time": [0, 1], "Values": [[1.0], [2.0]], "Values": [[3.0], [4.0]]}'
        )
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_result_json(values_dup)

        summary_dup = (
            '{"schema_version": "plecs_llc_sim_result_v015", '
            '"waveform_csv": {"path": "a.csv", "path": "b.csv"}}'
        )
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_result_json(summary_dup)

    def test_normal_json_without_duplicate_keys_still_parses(self):
        doc = wa.parse_plecs_result_json(
            '{"Time": [0, 1], "Values": [[1.0], [2.0]]}'
        )
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertTrue(doc["waveform_parsed"])
        json.dumps(doc, allow_nan=False)


# ---------------------------------------------------------------------------
# P3: fundamental phase, period_hz tolerance and related details
# ---------------------------------------------------------------------------


class TestAuditP3Items(unittest.TestCase):
    def test_period_hz_warning_uses_caller_coherence_tolerance(self):
        f0 = 1000.0
        time = _uniform_time(3.5 / f0, 701)
        voltage = [math.sin(2.0 * math.pi * f0 * t) for t in time]
        current = [-math.sin(2.0 * math.pi * f0 * t) for t in time]
        default_power = wa.compute_power_energy(time, voltage, current, period_hz=f0)
        self.assertTrue(
            any("does not give an integer number of cycles" in w for w in default_power["warnings"])
        )
        loose_power = wa.compute_power_energy(
            time, voltage, current, period_hz=f0, coherence_tol=0.6
        )
        self.assertFalse(
            any("does not give an integer number of cycles" in w for w in loose_power["warnings"])
        )
        strict_power = wa.compute_power_energy(
            time, voltage, current, period_hz=f0, coherence_tol=0.1
        )
        self.assertTrue(
            any("does not give an integer number of cycles" in w for w in strict_power["warnings"])
        )
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_power_energy(
                time, voltage, current, period_hz=f0, coherence_tol=-0.1
            )

        loose_doc = wa.analyze_waveform(
            time,
            {"v": voltage, "i": current},
            power_pair=("v", "i"),
            period_hz=f0,
            harmonics=False,
            coherence_tol=0.6,
        )
        self.assertFalse(
            any("does not give an integer number of cycles" in w for w in loose_doc["warnings"])
        )
        self.assertFalse(
            any(
                "does not give an integer number of cycles" in w
                for w in loose_doc["power"]["warnings"]
            )
        )
        default_doc = wa.analyze_waveform(
            time,
            {"v": voltage, "i": current},
            power_pair=("v", "i"),
            period_hz=f0,
            harmonics=False,
        )
        self.assertTrue(
            any("does not give an integer number of cycles" in w for w in default_doc["warnings"])
        )
        self.assertEqual(default_doc["status"], "SYNTHETIC_ONLY")

    def test_opt_in_fundamental_phase_and_default_schema_compatibility(self):
        f0 = 1000.0
        time = _uniform_time(5.0 / f0, 501)
        sine = [7.0 * math.sin(2.0 * math.pi * f0 * t) for t in time]
        cosine = [7.0 * math.cos(2.0 * math.pi * f0 * t) for t in time]

        default = wa.compute_harmonics(time, sine, fundamental_hz=f0, max_harmonic=5)
        self.assertNotIn("fundamental_phase_rad", default)
        opt_in = wa.compute_harmonics(
            time, sine, fundamental_hz=f0, max_harmonic=5, include_fundamental_phase=True
        )
        self.assertIn("fundamental_phase_rad", opt_in)
        self.assertAlmostEqual(opt_in["fundamental_phase_rad"], math.pi / 2.0, places=8)
        cosine_harm = wa.compute_harmonics(
            time, cosine, fundamental_hz=f0, max_harmonic=5, include_fundamental_phase=True
        )
        self.assertAlmostEqual(cosine_harm["fundamental_phase_rad"], 0.0, places=8)
        # All other fields stay numerically identical between default and opt-in.
        self.assertEqual(
            {key: value for key, value in opt_in.items() if key != "fundamental_phase_rad"},
            default,
        )

        default_doc = wa.analyze_waveform(time, {"v": sine}, fundamental_hz=f0, max_harmonic=5)
        self.assertNotIn(
            "fundamental_phase_rad", default_doc["signals"]["v"]["harmonics"]
        )
        opt_doc = wa.analyze_waveform(
            time,
            {"v": sine},
            fundamental_hz=f0,
            max_harmonic=5,
            include_fundamental_phase=True,
        )
        self.assertAlmostEqual(
            opt_doc["signals"]["v"]["harmonics"]["fundamental_phase_rad"],
            math.pi / 2.0,
            places=8,
        )
        self.assertEqual(opt_doc["status"], "SYNTHETIC_ONLY")

        # CSV and raw JSON parser paths propagate the opt-in.
        lines = ["time_s,signal_1"] + [
            f"{t:.12g},{v:.12g}" for t, v in zip(time, sine)
        ]
        csv_text = "\n".join(lines) + "\n"
        csv_default = wa.parse_plecs_waveform_csv_text(csv_text, fundamental_hz=f0, max_harmonic=3)
        self.assertNotIn(
            "fundamental_phase_rad", csv_default["signals"]["signal_1"]["harmonics"]
        )
        csv_opt = wa.parse_plecs_waveform_csv_text(
            csv_text, fundamental_hz=f0, max_harmonic=3, include_fundamental_phase=True
        )
        self.assertAlmostEqual(
            csv_opt["signals"]["signal_1"]["harmonics"]["fundamental_phase_rad"],
            math.pi / 2.0,
            delta=0.02,
        )
        json_opt = wa.parse_plecs_result_json(
            {"Time": time, "Values": [[v] for v in sine]},
            fundamental_hz=f0,
            max_harmonic=3,
            include_fundamental_phase=True,
        )
        self.assertAlmostEqual(
            json_opt["signals"]["signal_1"]["harmonics"]["fundamental_phase_rad"],
            math.pi / 2.0,
            places=8,
        )

    def test_fundamental_phase_is_none_when_unavailable_or_negligible(self):
        f0 = 1000.0
        time = _uniform_time(5.0 / f0, 501)
        constant = [5.0] * len(time)
        near_zero = wa.compute_harmonics(
            time, constant, fundamental_hz=f0, max_harmonic=4, include_fundamental_phase=True
        )
        self.assertEqual(near_zero["reason"], "fundamental_amplitude_near_zero")
        self.assertIn("fundamental_phase_rad", near_zero)
        self.assertIsNone(near_zero["fundamental_phase_rad"])

        non_uniform_time = [0.0, 1.0, 2.0, 4.0, 7.0, 11.0]
        non_uniform = wa.compute_harmonics(
            non_uniform_time,
            [math.sin(0.1 * t) for t in non_uniform_time],
            fundamental_hz=0.05,
            include_fundamental_phase=True,
        )
        self.assertEqual(non_uniform["reason"], "non_uniform_time_grid")
        self.assertIn("fundamental_phase_rad", non_uniform)
        self.assertIsNone(non_uniform["fundamental_phase_rad"])

    def test_opt_in_and_opt_in_flags_validation(self):
        time = _uniform_time(1.0, 5)
        values = [1.0, 2.0, 1.0, 2.0, 1.0]
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_harmonics(time, values, include_fundamental_phase="yes")
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, include_fundamental_phase=1)
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_result_json(
                {"Time": time, "Values": [[v] for v in values]},
                include_fundamental_phase="yes",
            )
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_result_json(
                {"Time": time, "Values": [[v] for v in values]},
                allow_external_waveform_csv="yes",
            )

    def test_identical_power_pair_names_warn_but_still_analyze(self):
        time = _uniform_time(2.0 / 1000.0, 201)
        values = [math.sin(2.0 * math.pi * 1000.0 * t) for t in time]
        doc = wa.analyze_waveform(
            time, {"v": values}, power_pair=("v", "v"), harmonics=False
        )
        self.assertEqual(doc["status"], "SYNTHETIC_ONLY")
        joined = " | ".join(doc["warnings"])
        self.assertIn("identical voltage and current signal name", joined)
        self.assertIsNotNone(doc["power"]["power_factor"])
        json.dumps(doc, allow_nan=False)

        distinct = wa.analyze_waveform(
            time, {"v": values, "i": values}, power_pair=("v", "i"), harmonics=False
        )
        self.assertNotIn(
            "identical voltage and current signal name", " | ".join(distinct["warnings"])
        )

    def test_normal_status_and_schema_stay_unchanged(self):
        f0 = 1000.0
        time = _uniform_time(10.0 / f0, 1001)
        voltage = [5.0 + 100.0 * math.sin(2.0 * math.pi * f0 * t) for t in time]
        current = [
            0.5 + 10.0 * math.sin(2.0 * math.pi * f0 * t - math.pi / 6.0) for t in time
        ]
        doc = wa.analyze_waveform(
            time,
            {"v": voltage, "i": current},
            fundamental_hz=f0,
            max_harmonic=10,
            power_pair=("v", "i"),
            period_hz=f0,
        )
        self.assertEqual(doc["status"], "SYNTHETIC_ONLY")
        self.assertEqual(
            doc["warnings"][0],
            wa.STATUS_NOTES[wa.STATUS_SYNTHETIC_ONLY],
        )
        self.assertNotIn("fundamental_phase_rad", doc["signals"]["v"]["harmonics"])
        self.assertAlmostEqual(doc["power"]["average_power_w"], 435.5127018922191, places=9)
        json.dumps(doc, ensure_ascii=False, allow_nan=False)
        _assert_all_finite_numbers(doc)


if __name__ == "__main__":
    unittest.main()
