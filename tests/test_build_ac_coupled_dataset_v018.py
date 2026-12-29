"""Offline tests for scripts/build_ac_coupled_dataset_v018.py (V0.1.8).

Covers the independent research-only AC-coupon and coupled-N=20 dataset
builder.  Tests are read-only with respect to the repository: every write goes
to a TemporaryDirectory that is removed automatically.  No solver, network,
database, model training or legacy artifact is touched.

Run with:
    python -m unittest tests.test_build_ac_coupled_dataset_v018 -v
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib.util
import io
import json
import math
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_ac_coupled_dataset_v018.py"
ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "ac_coupled_research_v018"
MANIFEST_PATH = ARTIFACT_DIR / "manifest.json"
DOCS_PATH = ROOT / "docs" / "research" / "ac_coupled_dataset_v018.md"

_SPEC = importlib.util.spec_from_file_location("pmdos_build_ac_coupled_dataset_v018_test", SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
mod = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = mod
_SPEC.loader.exec_module(mod)

AC_BASENAME = "ac_foil_research_v018.jsonl"
COUPLED_BASENAME = "coupled_n20_layout_research_v018.jsonl"
MD_BASENAME = "ac_coupled_research_v018.md"
MANIFEST_BASENAME = "manifest.json"

EXPECTED_AC_COUNTS = {
    "foil_scan_v014": 18,
    "multilayer_scan_v015": 6,
    "two_foil_proximity_v015": 6,
    "mesh_convergence_v015": 8,
    "airbox_sensitivity_v015": 12,
    "multilayer_mesh_v016": 8,
    "two_foil_convergence_v016": 9,
    "foil_1mhz_v016": 12,
    "temperature_sweep_v016": 14,
    "multilayer_mesh_400k_v017": 8,
    "multilayer_gap_sweep_v017": 8,
    "foil_1mhz_mesh_v017": 12,
    "freq_sweep_100c_v017": 16,
}
FORBIDDEN_COUPLED_KEYS = {"r_ac_ohm", "r_ac_over_r_dc", "f_r", "x_ohm", "skin_depth_m", "loss_w", "temperature_c"}
SOURCE_RELS = [rel for _, rel in mod.AC_ARTIFACTS] + [
    mod.COUPLED_PRIMARY_REL,
    mod.COUPLED_BENCHMARK_REL,
]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    raw = path.read_bytes()
    return _sha256_bytes(raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n"))


def _copy_source_fixture(dst_root: Path) -> None:
    for rel in SOURCE_RELS:
        src = ROOT / rel
        dst = dst_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def _tree_hashes(root: Path) -> dict[str, tuple[int, str]]:
    out: dict[str, tuple[int, str]] = {}
    if not root.exists():
        return out
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        out[path.relative_to(root).as_posix()] = (path.stat().st_size, _sha256_file(path))
    return out


def _strict_loads(text: str) -> Any:
    def reject(token: str) -> None:
        raise ValueError(token)

    return json.loads(text, parse_constant=reject)


def _walk_numbers(value: Any) -> list[float]:
    found: list[float] = []
    if isinstance(value, bool):
        return found
    if isinstance(value, float):
        found.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(_walk_numbers(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_walk_numbers(item))
    return found


class BuildAcCoupledDatasetV018Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not MANIFEST_PATH.exists():
            raise AssertionError(f"committed manifest missing: {MANIFEST_PATH.relative_to(ROOT)}")
        committed_manifest = _strict_loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        cls.generated_at = committed_manifest["generated_at"]
        cls.committed_manifest = committed_manifest
        # Single in-memory rebuild from the read-only source artifacts.
        cls.result = mod.build_outputs(ROOT, cls.generated_at)
        cls.ac_records = cls.result["ac_records"]
        cls.coupled_records = cls.result["coupled_records"]
        cls.manifest = cls.result["manifest"]
        cls.texts = cls.result["texts"]
        cls.committed_ac_text = (ARTIFACT_DIR / AC_BASENAME).read_text(encoding="utf-8")
        cls.committed_coupled_text = (ARTIFACT_DIR / COUPLED_BASENAME).read_text(encoding="utf-8")
        cls.committed_md_text = (ARTIFACT_DIR / MD_BASENAME).read_text(encoding="utf-8")
        cls.committed_manifest_text = MANIFEST_PATH.read_text(encoding="utf-8")

    # ------------------------------------------------------------------
    # 1. Recomputed committed consistency
    # ------------------------------------------------------------------
    def test_committed_outputs_match_rebuild_from_artifacts_bytes(self) -> None:
        self.assertEqual(self.texts["ac_jsonl"], self.committed_ac_text)
        self.assertEqual(self.texts["coupled_jsonl"], self.committed_coupled_text)
        self.assertEqual(self.texts["markdown"], self.committed_md_text)
        self.assertEqual(self.committed_md_text, DOCS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(self.texts["manifest_json"], self.committed_manifest_text)

    # ------------------------------------------------------------------
    # 2. Counts, sources, hashes
    # ------------------------------------------------------------------
    def test_counts_sources_and_source_hashes(self) -> None:
        self.assertEqual(len(self.ac_records), 137)
        self.assertEqual(len(self.coupled_records), 12)
        self.assertEqual(len(self.result["overlap_groups"]), 21)

        ac_counts = {}
        for rec in self.ac_records:
            ac_counts[rec["source_study_family"]] = ac_counts.get(rec["source_study_family"], 0) + 1
        self.assertEqual(ac_counts, EXPECTED_AC_COUNTS)
        self.assertEqual(len(ac_counts), 13)

        manifest_sources = {s["path"]: s for s in self.manifest["sources"]}
        self.assertEqual(len(manifest_sources), 15)
        for src in manifest_sources.values():
            path = ROOT / src["path"]
            self.assertTrue(path.is_file(), src["path"])
            self.assertFalse(Path(src["path"]).is_absolute())
            self.assertNotIn("\\", src["path"])
            self.assertEqual(src["sha256"], _sha256_file(path))
            self.assertEqual(src["bytes"], len(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")))
            self.assertRegex(src["sha256"], r"^[0-9a-f]{64}$")

        expected_ac_artifacts = {rel for _, rel in mod.AC_ARTIFACTS}
        self.assertEqual(
            {s["path"] for s in manifest_sources.values() if s["role"] == "ac_case_source"},
            expected_ac_artifacts,
        )
        for rel in expected_ac_artifacts:
            self.assertEqual(
                sum(1 for r in self.ac_records if r["source_artifact"] == rel),
                EXPECTED_AC_COUNTS[Path(rel).stem],
            )
        coupled_primary = manifest_sources[mod.COUPLED_PRIMARY_REL]
        coupled_bench = manifest_sources[mod.COUPLED_BENCHMARK_REL]
        self.assertEqual(coupled_primary["records_contributed"], 12)
        self.assertEqual(coupled_bench["records_contributed"], 0)
        self.assertEqual(coupled_primary["sha256"], _sha256_file(ROOT / mod.COUPLED_PRIMARY_REL))
        self.assertEqual(coupled_bench["sha256"], _sha256_file(ROOT / mod.COUPLED_BENCHMARK_REL))

        self.assertTrue(self.manifest["coupled_crosscheck"]["all_matched"])
        self.assertEqual(self.manifest["coupled_crosscheck"]["layouts_matched"], 12)
        self.assertLessEqual(
            self.manifest["coupled_crosscheck"]["max_rel_diff"],
            self.manifest["coupled_crosscheck"]["tolerance_rel"],
        )
        self.assertEqual(_sha256_file(SCRIPT), self.manifest["builder"]["sha256"])

    # ------------------------------------------------------------------
    # 3. AC schema / units / provenance / no fabrication
    # ------------------------------------------------------------------
    def test_ac_schema_units_provenance_and_missing_nulls(self) -> None:
        expected_keys = set(mod.AC_FIELDS)
        self.assertEqual(len(self.ac_records), 137)
        self.assertEqual(len({tuple(r.keys()) for r in self.ac_records}), 1)
        artifact_status = {
            rel: _strict_loads((ROOT / rel).read_text(encoding="utf-8"))["status"]
            for rel in (rel for _, rel in mod.AC_ARTIFACTS)
        }
        seen_ids: set[str] = set()
        for rec in self.ac_records:
            self.assertEqual(set(rec.keys()), expected_keys)
            rid = rec["record_id"]
            self.assertIsInstance(rid, str)
            self.assertTrue(rid.startswith("ac_v018::"))
            self.assertNotIn(rid, seen_ids)
            seen_ids.add(rid)
            self.assertEqual(rec["schema_version"], "ac_coupled_research_v018")
            self.assertEqual(rec["evidence_tier"], "L2_AC_RESEARCH_COUPON")
            self.assertEqual(rec["usage"], "SEPARATE_AC_SURROGATE_RESEARCH_ONLY")
            self.assertIs(rec["is_training_sample"], False)
            self.assertIs(rec["mixing_prohibited"], True)
            self.assertIs(rec["internal"], True)
            self.assertEqual(rec["hardware_release_status"], "NOT_RELEASED")
            self.assertEqual(rec["artifact_status"], artifact_status[rec["source_artifact"]])
            self.assertEqual(rec["source_artifact_sha256"], _sha256_file(ROOT / rec["source_artifact"]))
            self.assertEqual(rec["source_artifact_bytes"], (ROOT / rec["source_artifact"]).stat().st_size)
            self.assertFalse(Path(rec["source_artifact"]).is_absolute())
            self.assertTrue(rec["source_locator"])
            self.assertEqual(rec["source_study_family"], Path(rec["source_artifact"]).stem)
            self.assertEqual(rec["generated_at"], self.generated_at)
            self.assertIn(rec["family"], {"single_foil", "two_foil", "multilayer"})
            self.assertIn(rec["sensitivity_axis"], {"none", "copper_mesh", "air_mesh", "air_box", "depth"})
            self.assertEqual(rec["is_nominal_case"], rec["sensitivity_axis"] == "none")
            self.assertEqual(rec["is_numerical_sensitivity_variant"], rec["sensitivity_axis"] != "none")
            self.assertIsInstance(rec["limitations"], list)
            self.assertGreater(len(rec["limitations"]), 0)
            self.assertNotIn("training", rec["usage"].lower())
            self.assertEqual(rec["status"], "VERIFIED_LIVE_AC_CASE")
            self.assertTrue(rec["checks_passed"])
            # numeric finiteness and strict JSON serializability
            for number in _walk_numbers(rec):
                self.assertTrue(math.isfinite(number), rid)
            json.dumps(rec, allow_nan=False)

            # units / conversions
            if rec["width_mm"] is not None and rec["width_m"] is not None:
                self.assertAlmostEqual(rec["width_m"], rec["width_mm"] * 1e-3, places=12)
            if rec["thickness_mm"] is not None and rec["thickness_m"] is not None:
                self.assertAlmostEqual(rec["thickness_m"], rec["thickness_mm"] * 1e-3, places=12)
            if rec["frequency_khz"] is not None and rec["frequency_hz"] is not None:
                self.assertAlmostEqual(rec["frequency_hz"], rec["frequency_khz"] * 1000.0, places=6)
            self.assertEqual(rec["f_r"], rec["r_ac_over_r_dc"])
            self.assertGreater(rec["loss_w"], 0.0)
            self.assertGreater(rec["r_ac_ohm"], 0.0)
            self.assertGreater(rec["r_dc_ohm"], 0.0)
            self.assertAlmostEqual(
                rec["r_ac_ohm"] / rec["r_dc_ohm"], rec["r_ac_over_r_dc"], places=9
            )
            self.assertIn(rec["f_r_source_field"].split(".")[-1], {"r_ac_over_r_dc", "f_r_total", "r_ac_over_r_dc_total"})
            self.assertIn(rec["loss_kind"], {"block_resistive_loss_w", "total_block_resistive_loss_w", "p_total_block_loss_w"})

            # source timestamp is recorded for every source artifact and must parse as ISO-8601
            self.assertIsInstance(rec["source_artifact_timestamp_utc"], str)
            datetime.fromisoformat(rec["source_artifact_timestamp_utc"].replace("Z", "+00:00"))

        # systematic missing source fields stay null, not guessed
        two_foil_prox = [r for r in self.ac_records if r["source_study_family"] == "two_foil_proximity_v015"]
        self.assertEqual(len(two_foil_prox), 6)
        for rec in two_foil_prox:
            self.assertIsNone(rec["temperature_c"])
            self.assertIsNone(rec["solved"])
            self.assertTrue(any("temperature_c" in note for note in rec["extraction_notes"]))
            self.assertTrue(any("solved" in note for note in rec["extraction_notes"]))
        two_foil_conv = [r for r in self.ac_records if r["source_study_family"] == "two_foil_convergence_v016"]
        self.assertEqual(len(two_foil_conv), 9)
        for rec in two_foil_conv:
            self.assertIsNone(rec["temperature_c"])
            self.assertIsNone(rec["depth_mm"])  # only depth_m is recorded in this source
            self.assertTrue(rec["solved"])
        for rec in self.ac_records:
            if rec["source_study_family"] in {"multilayer_mesh_v016", "multilayer_mesh_400k_v017", "multilayer_gap_sweep_v017", "multilayer_scan_v015"}:
                self.assertIsNone(rec["width_m"])
                self.assertIsNone(rec["thickness_m"])
        # single-foil width_m/thickness_m are actually present where the source records them
        foil = next(r for r in self.ac_records if r["record_id"].endswith("foil_scan_v014::w10mm_t0p5mm_f100khz"))
        self.assertEqual(foil["width_mm"], 10.0)
        self.assertEqual(foil["width_m"], 0.01)
        self.assertEqual(foil["thickness_m"], 0.0005)
        self.assertEqual(foil["temperature_c"], 20.0)
        self.assertEqual(foil["n_layers"], 1)

    def test_ac_known_source_values_match_artifacts(self) -> None:
        v014 = _strict_loads((ROOT / mod.AC_ARTIFACTS[0][1]).read_text(encoding="utf-8"))
        rec = next(r for r in self.ac_records if r["source_study_family"] == "foil_scan_v014")
        src = next(c for c in v014["cases"] if c["case_id"] == rec["source_case_id"])
        for out_key, src_key in (
            ("r_dc_ohm", "r_dc_ohm"),
            ("r_ac_ohm", "r_ac_ohm"),
            ("r_ac_over_r_dc", "r_ac_over_r_dc"),
            ("x_ohm", "x_ohm"),
            ("mesh_copper_mm", "mesh_copper_mm"),
        ):
            self.assertEqual(rec[out_key], src[src_key])
        self.assertEqual(rec["mesh_nodes"], src["mesh"]["nodes"])
        self.assertEqual(rec["mesh_elements"], src["mesh"]["elements"])
        self.assertEqual(rec["loss_w"], src["checks"]["block_resistive_loss_w"])

        v015 = _strict_loads((ROOT / mod.AC_ARTIFACTS[1][1]).read_text(encoding="utf-8"))
        rec_m = next(r for r in self.ac_records if r["record_id"] == "ac_v018::multilayer_scan_v015::block_t0p5mm_f100khz_fine")
        src_m = next(c for c in v015["cases"] if c["case_id"] == "block_t0p5mm_f100khz_fine")
        self.assertEqual(rec_m["r_ac_ohm"], src_m["totals"]["r_ac_total_series_equiv_ohm"])
        self.assertEqual(rec_m["r_dc_ohm"], src_m["totals"]["r_dc_total_series_equiv_ohm"])
        self.assertEqual(rec_m["f_r"], src_m["totals"]["f_r_total"])
        self.assertEqual(rec_m["loss_w"], src_m["totals"]["p_total_block_loss_w"])
        self.assertEqual(len(rec_m["per_layer"]), 4)
        self.assertEqual(rec_m["per_layer"][0]["r_ac_ohm"], src_m["layers"][0]["r_ac_from_loss_ohm"])
        self.assertEqual(rec_m["per_layer"][0]["loss_w"], src_m["layers"][0]["block_resistive_loss_w"])
        self.assertEqual(rec_m["topology"], "block")
        self.assertEqual(rec_m["current_peak_pattern_a"], [0.5, 0.5, -0.5, -0.5])

        v015_two = _strict_loads((ROOT / mod.AC_ARTIFACTS[2][1]).read_text(encoding="utf-8"))
        rec_t = next(r for r in self.ac_records if r["record_id"] == "ac_v018::two_foil_proximity_v015::ac_400khz_fine")
        src_t = next(c for c in v015_two["cases"] if c["case_id"] == "ac_400khz_fine")
        self.assertEqual(rec_t["r_ac_ohm"], src_t["totals"]["r_ac_total_derived_series_ohm"])
        self.assertEqual(rec_t["r_dc_ohm"], src_t["totals"]["r_dc_analytic_total_two_foils_ohm"])
        self.assertEqual(rec_t["loss_w"], src_t["totals"]["resistive_block_loss_total_w"])
        self.assertEqual(rec_t["per_foil"]["foil_1"]["r_ac_ohm"], src_t["circuits"]["foil_1"]["impedance"]["re_ohm"])
        self.assertEqual(rec_t["current_peak_pattern_a"], [1.0, -1.0])

        gap = next(r for r in self.ac_records if r["record_id"] == "ac_v018::multilayer_gap_sweep_v017::block_g0p1mm_t0p5mm_f100khz_cu0p02")
        self.assertEqual(gap["layer_gap_mm"], 0.1)
        self.assertEqual(gap["stack_height_mm"], 2.3)
        self.assertEqual(gap["layer_pitch_mm"], 0.6)
        self.assertEqual(gap["sensitivity_axis"], "none")
        self.assertIs(gap["is_overlap_anchor"], False)

    # ------------------------------------------------------------------
    # 4. Coupled N=20 schema / isolation / source matching
    # ------------------------------------------------------------------
    def test_coupled_dc_only_no_ac_and_source_values(self) -> None:
        primary = _strict_loads((ROOT / mod.COUPLED_PRIMARY_REL).read_text(encoding="utf-8"))
        benchmark = _strict_loads((ROOT / mod.COUPLED_BENCHMARK_REL).read_text(encoding="utf-8"))
        bench_by_id = {x["coupon_id"]: x for x in benchmark["layouts"]}
        self.assertEqual(len(self.coupled_records), 12)
        self.assertEqual(len({tuple(r.keys()) for r in self.coupled_records}), 1)
        expected_keys = set(mod.COUPLED_FIELDS)
        combos = set()
        for rec, src in zip(self.coupled_records, primary["layouts"]):
            self.assertEqual(set(rec.keys()), expected_keys)
            self.assertTrue(rec["record_id"].startswith("coupled_v018::"))
            self.assertEqual(rec["evidence_tier"], "L2_DC_COUPLED_RESEARCH")
            self.assertEqual(rec["usage"], "SEPARATE_COUPLED_N20_DC_RESEARCH_ONLY")
            self.assertIs(rec["is_training_sample"], False)
            self.assertIs(rec["mixing_prohibited"], True)
            self.assertIs(rec["layout_scan_only"], True)
            self.assertIs(rec["internal"], True)
            self.assertIs(rec["contains_ac_results"], False)
            self.assertEqual(rec["hardware_release_status"], "NOT_RELEASED")
            self.assertEqual(rec["frequency_hz"], 0.0)
            self.assertIs(rec["is_dc_0hz"], True)
            self.assertEqual(rec["status"], "VERIFIED_LIVE_DC_COUPLED_LAYOUT")
            self.assertEqual(rec["layout_status"], "VERIFIED")
            self.assertIs(rec["layout_verified"], True)
            self.assertIs(rec["checks_passed"], True)
            self.assertTrue(FORBIDDEN_COUPLED_KEYS.isdisjoint(rec.keys()))
            self.assertFalse(
                any(
                    "r_ac" in key
                    or key.startswith("f_r")
                    or key.startswith("x_ohm")
                    or "skin_depth" in key
                    for key in rec.keys()
                )
            )
            self.assertIs(rec["contains_ac_results"], False)
            self.assertEqual(rec["n_vias"], 20)
            self.assertEqual(rec["coupon_id"], src["coupon_id"])
            self.assertEqual(rec["coupon_id"], src["design"]["coupon_id"])
            combos.add((rec["n_rows"], rec["n_cols"], rec["pattern"], rec["pitch_x_mm"], rec["pitch_y_mm"]))
            # exact source mapping
            self.assertEqual(rec["sharing_factor_s_coupled"], src["coupled"]["sharing_factor"])
            self.assertEqual(rec["k_geom_sheet_coupled"], src["coupled"]["geometry_factor_sheet"])
            self.assertEqual(rec["k_geom_total_coupled"], src["coupled"]["geometry_factor_total"])
            self.assertEqual(rec["p_sheet_w_coupled_1a"], src["coupled"]["p_sheet_w"])
            self.assertEqual(rec["p_barrel_w_coupled_1a"], src["coupled"]["p_barrel_w"])
            self.assertEqual(rec["p_total_w_coupled_1a"], src["coupled"]["p_total_w"])
            fixed = src["fixed_zero_volt_reference"]["metrics"]
            self.assertEqual(rec["sharing_factor_s_fixed0v_upper_bound"], fixed["sharing_factor"])
            self.assertEqual(rec["k_geom_total_fixed0v"], fixed["geometry_factor_total"])
            self.assertEqual(rec["p_sheet_w_fixed0v_1a"], fixed["p_sheet_w"])
            self.assertEqual(rec["p_barrel_w_fixed0v_1a"], fixed["p_barrel_w"])
            self.assertEqual(rec["p_total_w_fixed0v_1a"], fixed["p_total_w"])
            self.assertEqual(rec["fixed0v_metrics"], fixed)
            self.assertEqual(rec["coupled_metrics"], src["coupled"])
            self.assertEqual(rec["mesh_nodes"], src["mesh"]["nodes"])
            self.assertEqual(rec["mesh_elements"], src["mesh"]["elements"])
            self.assertGreater(rec["p_total_w_fixed0v_1a"], rec["p_total_w_coupled_1a"])
            self.assertGreater(rec["sharing_factor_s_fixed0v_upper_bound"], rec["sharing_factor_s_coupled"])
            self.assertGreater(rec["k_geom_total_fixed0v"], rec["k_geom_total_coupled"])
            self.assertIs(rec["fixed0v_upper_bound_checks_passed"], True)
            self.assertTrue(all(rec["fixed0v_upper_bound_checks"].values()))
            self.assertIs(rec["benchmark_crosscheck_passed"], True)
            # benchmark-001 check
            b = bench_by_id[rec["coupon_id"]]
            self.assertEqual(rec["p_barrel_w_at_66p64a_20c"], b["p_barrel_w_at_20c"])
            self.assertEqual(rec["p_total_w_at_66p64a_20c"], b["p_total_w_at_20c"])
            self.assertEqual(rec["p_barrel_w_at_66p64a_60c_resistivity_scaled"], b["p_barrel_w_at_60c_resistivity_scaled"])
            self.assertEqual(rec["barrel_budget_0p25w_pass_at_20c"], b["barrel_budget_0p25w_pass_at_20c"])
            self.assertEqual(rec["barrel_budget_0p25w_pass_at_60c"], b["barrel_budget_0p25w_pass_at_60c"])
            self.assertIs(rec["barrel_budget_0p25w_pass_at_20c"], False)
            self.assertIs(rec["barrel_budget_0p25w_pass_at_60c"], False)
            self.assertEqual(rec["i_rms_teaching_assumption_a"], 66.64)
            self.assertEqual(rec["source_artifact"], mod.COUPLED_PRIMARY_REL)
            self.assertEqual(rec["crosscheck_artifact"], mod.COUPLED_BENCHMARK_REL)
            self.assertEqual(rec["source_artifact_sha256"], _sha256_file(ROOT / mod.COUPLED_PRIMARY_REL))
            self.assertEqual(rec["crosscheck_artifact_sha256"], _sha256_file(ROOT / mod.COUPLED_BENCHMARK_REL))
            self.assertEqual(len(rec["source_artifacts"]), 2)
            self.assertEqual(len(rec["limitations"]), len(primary["limitations"]))
            self.assertEqual(rec["benchmark_caveats"], benchmark["caveats"])
            for number in _walk_numbers(rec):
                self.assertTrue(math.isfinite(number))
            json.dumps(rec, allow_nan=False)
        expected_combos = {
            (rows, cols, pattern, pitch, pitch)
            for rows, cols in ((5, 4), (4, 5))
            for pattern in ("rect", "staggered")
            for pitch in (1.0, 1.2, 1.4)
        }
        self.assertEqual(combos, expected_combos)
        self.assertEqual(len(combos), 12)
        self.assertEqual(self.manifest["summary"]["coupled"]["n_vias_counts"], {"20": 12})
        self.assertTrue(self.manifest["summary"]["coupled"]["all_fixed0v_upper_bound_checks_passed"])

    # ------------------------------------------------------------------
    # 5. Overlap / dedup / sensitivity tagging
    # ------------------------------------------------------------------
    def test_overlap_grouping_sensitivity_and_canonical_consistency(self) -> None:
        by_id = {r["record_id"]: r for r in self.ac_records}
        by_physics: dict[str, list[dict[str, Any]]] = {}
        by_setup: dict[str, list[dict[str, Any]]] = {}
        for rec in self.ac_records:
            by_physics.setdefault(rec["physical_case_key"], []).append(rec)
            by_setup.setdefault(rec["solve_setup_key"], []).append(rec)
        self.assertEqual(len(by_physics), 56)
        self.assertEqual(len(by_setup), 103)
        self.assertEqual(sum(1 for r in self.ac_records if r["is_canonical_representative"]), 56)
        self.assertEqual(sum(1 for r in self.ac_records if r["is_nominal_case"]), 72)
        self.assertEqual(sum(1 for r in self.ac_records if r["is_numerical_sensitivity_variant"]), 65)

        for rec in self.ac_records:
            group = by_physics[rec["physical_case_key"]]
            setup = by_setup[rec["solve_setup_key"]]
            self.assertEqual(rec["overlap_group_size"], len(group))
            self.assertEqual(set(rec["overlap_record_ids"]), {r["record_id"] for r in group})
            self.assertEqual(rec["overlap_source_artifacts"], list(dict.fromkeys(r["source_artifact"] for r in group)))
            self.assertEqual(rec["exact_setup_repeat_count"], len(setup))
            self.assertEqual(set(rec["exact_setup_repeat_record_ids"]), {r["record_id"] for r in setup})
            self.assertEqual(rec["is_exact_setup_repeat"], len(setup) > 1)
            if len(setup) > 1:
                self.assertEqual(rec["overlap_kind"], "exact_setup_repeat")
            elif len(group) > 1:
                self.assertEqual(rec["overlap_kind"], "same_physics_numerical_variant")
            else:
                self.assertEqual(rec["overlap_kind"], "unique_physics_case")
            self.assertEqual(rec["is_canonical_representative"], rec["record_id"] == rec["canonical_record_id"])
            # every physical case canonical representative is nominal and in the same group
            canonical = by_id[rec["canonical_record_id"]]
            self.assertIn(canonical, group)
            self.assertIs(canonical["is_canonical_representative"], True)
            self.assertIs(canonical["is_nominal_case"], True)
            if rec["sensitivity_axis"] != "none":
                self.assertIs(rec["is_nominal_case"], False)
                self.assertIs(rec["is_numerical_sensitivity_variant"], True)
            self.assertIs(rec["is_training_sample"], False)

        # known high-overlap w5 x t0.5 400 kHz physical case
        key = by_id["ac_v018::foil_scan_v014::w5mm_t0p5mm_f400khz"]["physical_case_key"]
        group = by_physics[key]
        self.assertEqual(len(group), 8)
        self.assertEqual(len(by_setup[by_id["ac_v018::foil_scan_v014::w5mm_t0p5mm_f400khz"]["solve_setup_key"]]), 3)
        ids = {r["record_id"] for r in group}
        self.assertIn("ac_v018::mesh_convergence_v015::w5mm_t0p5mm_f400khz::w5mm_t0p5mm_f400khz_mc0p020mm", ids)
        self.assertIn("ac_v018::airbox_sensitivity_v015::w5mm_t0p5mm_f400khz::box30x20", ids)
        self.assertIn("ac_v018::airbox_sensitivity_v015::w5mm_t0p5mm_f400khz::box60x40", ids)
        axes_by_id = {r["record_id"]: r["sensitivity_axis"] for r in group}
        self.assertEqual(
            axes_by_id["ac_v018::mesh_convergence_v015::w5mm_t0p5mm_f400khz::w5mm_t0p5mm_f400khz_mc0p012mm"],
            "copper_mesh",
        )
        self.assertEqual(axes_by_id["ac_v018::airbox_sensitivity_v015::w5mm_t0p5mm_f400khz::box30x20"], "none")
        self.assertEqual(axes_by_id["ac_v018::airbox_sensitivity_v015::w5mm_t0p5mm_f400khz::box60x40"], "air_box")
        self.assertEqual(
            by_id["ac_v018::foil_scan_v014::w5mm_t0p5mm_f400khz"]["canonical_record_id"],
            "ac_v018::foil_scan_v014::w5mm_t0p5mm_f400khz",
        )
        # no sensitivity variant is canonical when a nominal representative exists
        self.assertTrue(all(r["is_nominal_case"] for r in by_id.values() if r["is_canonical_representative"]))

        # per-artifact sensitivity classifications
        for rec in self.ac_records:
            fam = rec["source_study_family"]
            if fam == "mesh_convergence_v015":
                self.assertEqual(rec["sensitivity_axis"], "copper_mesh")
                self.assertFalse(rec["is_nominal_case"])
            if fam == "foil_1mhz_mesh_v017":
                self.assertIn(rec["sensitivity_axis"], {"copper_mesh", "air_mesh"})
                self.assertFalse(rec["is_nominal_case"])
            if fam == "multilayer_mesh_v016" or fam == "multilayer_mesh_400k_v017":
                self.assertIn(rec["sensitivity_axis"], {"copper_mesh", "air_mesh"})
                self.assertFalse(rec["is_nominal_case"])
            if fam in {"temperature_sweep_v016", "freq_sweep_100c_v017"}:
                self.assertEqual(rec["sensitivity_axis"] == "copper_mesh", rec["study_role"] == "mesh_noise_check")
            if fam == "airbox_sensitivity_v015":
                self.assertEqual(rec["sensitivity_axis"] == "air_box", rec["study_role"] == "airbox_sensitivity")
            if fam == "multilayer_gap_sweep_v017":
                self.assertEqual(rec["sensitivity_axis"], "none")
                self.assertEqual(rec["study_role"] in {"required_gap", "optional_gap"}, True)
        self.assertEqual(
            len([r for r in self.ac_records if r["source_study_family"] == "multilayer_gap_sweep_v017"]),
            8,
        )
        optional = [r for r in self.ac_records if r["source_study_family"] == "multilayer_gap_sweep_v017" and r["study_role"] == "optional_gap"]
        self.assertEqual(len(optional), 2)
        self.assertTrue(all(r["artifact_required"] is False for r in optional))

        # overlap group entries in manifest mirror recomputed groups
        self.assertEqual(len(self.manifest["overlap_groups"]), 21)
        for entry in self.manifest["overlap_groups"]:
            self.assertGreater(entry["record_count"], 1)
            self.assertEqual(entry["record_count"], len(by_physics[entry["physical_case_key"]]))
            self.assertEqual(entry["canonical_record_id"], by_physics[entry["physical_case_key"]][0]["canonical_record_id"])
            self.assertEqual(entry["record_count"], len(entry["records"]))

    # ------------------------------------------------------------------
    # 6. Manifest, coverage, markdown, path hygiene
    # ------------------------------------------------------------------
    def test_manifest_fields_coverage_cleanup_and_markdown(self) -> None:
        manifest = self.manifest
        self.assertEqual(manifest["status"], "RESEARCH_ONLY_EXTRACTION_COMPLETE")
        self.assertEqual(manifest["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(manifest["generated_at"], self.generated_at)
        self.assertEqual(
            [f["name"] for f in manifest["fields"]["ac_foil_research_v018"]], list(mod.AC_FIELDS)
        )
        self.assertEqual(
            [f["name"] for f in manifest["fields"]["coupled_n20_layout_research_v018"]],
            list(mod.COUPLED_FIELDS),
        )
        for branch, records, fields in (
            ("ac_foil_research_v018", self.ac_records, mod.AC_FIELDS),
            ("coupled_n20_layout_research_v018", self.coupled_records, mod.COUPLED_FIELDS),
        ):
            cov = manifest["field_coverage"][branch]
            self.assertEqual(list(cov.keys()), list(fields))
            for field in fields:
                non_null = sum(1 for r in records if r.get(field) is not None)
                self.assertEqual(cov[field]["non_null"], non_null, field)
                self.assertEqual(cov[field]["null"], len(records) - non_null, field)
        self.assertEqual(manifest["summary"]["total_records"]["ac_foil_research"], 137)
        self.assertEqual(manifest["summary"]["total_records"]["coupled_n20_layout_research"], 12)
        self.assertEqual(manifest["summary"]["total_records"]["combined_files"], 149)
        self.assertEqual(manifest["summary"]["ac"]["unique_physics_case_count"], 56)
        self.assertEqual(manifest["summary"]["ac"]["unique_solve_setup_count"], 103)
        self.assertEqual(manifest["summary"]["ac"]["nominal_record_count"], 72)
        self.assertEqual(manifest["summary"]["ac"]["numerical_sensitivity_record_count"], 65)
        self.assertEqual(manifest["summary"]["ac"]["overlap_groups_with_multiple_records"], 21)
        self.assertEqual(manifest["summary"]["ac"]["exact_setup_repeat_group_count"], 30)
        self.assertEqual(manifest["summary"]["ac"]["two_foil_dc_anchor_records"], 1)
        self.assertEqual(manifest["summary"]["ac"]["missing_temperature_records"], 15)
        self.assertEqual(manifest["summary"]["ac"]["missing_solved_records"], 6)
        nm = manifest["summary"]["non_mixing_invariants"]
        self.assertEqual(nm["ac_records_with_evidence_tier_L2_AC_RESEARCH_COUPON"], 137)
        self.assertEqual(nm["ac_records_with_usage_SEPARATE_AC_SURROGATE_RESEARCH_ONLY"], 137)
        self.assertEqual(nm["coupled_records_with_evidence_tier_L2_DC_COUPLED_RESEARCH"], 12)
        self.assertEqual(nm["coupled_records_with_usage_SEPARATE_COUPLED_N20_DC_RESEARCH_ONLY"], 12)
        self.assertEqual(nm["any_training_sample_true"], 0)
        self.assertEqual(nm["any_mixing_prohibited_not_true"], 0)
        self.assertEqual(nm["any_hardware_release_status_not_NOT_RELEASED"], 0)

        # declarations and limitations present
        self.assertFalse(manifest["non_mixing_declaration"]["ac_file"]["contains_coupled_n20_rows"])
        self.assertFalse(manifest["non_mixing_declaration"]["coupled_file"]["contains_ac_results"])
        self.assertFalse(manifest["non_mixing_declaration"]["coupled_file"]["contains_ac_rows"])
        self.assertTrue(manifest["non_mixing_declaration"]["forbidden_uses"])
        self.assertGreaterEqual(len(manifest["limitations"]), 8)
        self.assertTrue(manifest["cleanup"]["cleanup_status"].startswith("NO_TEMP_FILES"))
        self.assertFalse(manifest["cleanup"]["cleanup_required"])
        self.assertEqual(manifest["cleanup"]["builder_temporary_files_created"], [])
        self.assertEqual(manifest["cleanup"]["builder_temporary_files_retained"], [])
        self.assertIs(manifest["builder"]["joblib_or_model_training"], False)
        self.assertEqual(manifest["builder"]["solver_calls"], 0)
        self.assertEqual(manifest["builder"]["network_calls"], 0)

        # output file hashes
        outputs = {f["path"]: f for f in manifest["output_files"]}
        self.assertEqual(set(outputs), {AC_BASENAME, COUPLED_BASENAME, MD_BASENAME})
        self.assertEqual(outputs[AC_BASENAME]["sha256"], _sha256_bytes(self.texts["ac_jsonl"].encode("utf-8")))
        self.assertEqual(outputs[COUPLED_BASENAME]["sha256"], _sha256_bytes(self.texts["coupled_jsonl"].encode("utf-8")))
        self.assertEqual(outputs[MD_BASENAME]["sha256"], _sha256_bytes(self.texts["markdown"].encode("utf-8")))
        self.assertEqual(outputs[AC_BASENAME]["records"], 137)
        self.assertEqual(outputs[COUPLED_BASENAME]["records"], 12)
        self.assertEqual(manifest["documentation"]["sha256"], _sha256_bytes(self.texts["markdown"].encode("utf-8")))
        self.assertEqual(manifest["documentation"]["docs_path"], "docs/research/ac_coupled_dataset_v018.md")
        self.assertEqual(
            manifest["documentation"]["artifact_copy_path"],
            "artifacts/data_factory/ac_coupled_research_v018/ac_coupled_research_v018.md",
        )

        # Markdown content anchors
        md = self.texts["markdown"]
        for needle in (
            "V0.1.8 独立 AC 研究 coupon 与耦合 N=20 研究数据集",
            "L2_AC_RESEARCH_COUPON",
            "L2_DC_COUPLED_RESEARCH",
            "NOT_RELEASED",
            "不混合声明",
            "physical_case_key",
            "layout20-r5c4-rect-p1.0",
            "layout20-r4c5-staggered-p1.4",
            "NO_TEMP_FILES_CREATED_NOTHING_TO_CLEAN",
        ):
            self.assertIn(needle, md)

    def test_strict_jsonl_and_no_absolute_host_paths(self) -> None:
        for label, text, expected in (
            ("ac", self.texts["ac_jsonl"], 137),
            ("coupled", self.texts["coupled_jsonl"], 12),
        ):
            lines = text.splitlines()
            self.assertEqual(len(lines), expected, label)
            self.assertTrue(text.endswith("\n"))
            for line in lines:
                self.assertNotIn("NaN", line)
                self.assertNotIn("Infinity", line)
                parsed = _strict_loads(line)
                self.assertIsInstance(parsed, dict)
                self.assertEqual(mod.find_absolute_host_paths(line), [], label)
        for label, text in (
            ("manifest", self.texts["manifest_json"]),
            ("markdown", self.texts["markdown"]),
            ("docs markdown", DOCS_PATH.read_text(encoding="utf-8")),
            ("artifact markdown", self.committed_md_text),
        ):
            self.assertEqual(mod.find_absolute_host_paths(text), [], label)
        # helper itself detects standard host-path forms without echoing values
        for sample in (
            r"C:\Users\example\file.json",
            r"D:\Temp\example\file.json",
            r"\\server\share\file",
            "/home/example/file",
            "/Users/example/file",
            "file:///C:/temp/file",
        ):
            self.assertTrue(mod.find_absolute_host_paths(sample), sample)

    # ------------------------------------------------------------------
    # 7. CLI temp-dir reproducibility and --check
    # ------------------------------------------------------------------
    def test_cli_reproducible_temp_dir_and_check_mode(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v018_acdata_cli_") as td:
            base = Path(td)
            out = base / "out"
            docs = base / "docs" / "ac_coupled_dataset_v018.md"
            argv = [
                "--output-dir",
                str(out),
                "--docs-path",
                str(docs),
                "--generated-at",
                self.generated_at,
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                rc = mod.main(argv)
            self.assertEqual(rc, 0)
            self.assertEqual((out / AC_BASENAME).read_text(encoding="utf-8"), self.committed_ac_text)
            self.assertEqual((out / COUPLED_BASENAME).read_text(encoding="utf-8"), self.committed_coupled_text)
            self.assertEqual((out / MD_BASENAME).read_text(encoding="utf-8"), self.committed_md_text)
            self.assertEqual((out / MANIFEST_BASENAME).read_text(encoding="utf-8"), self.committed_manifest_text)
            self.assertEqual(docs.read_text(encoding="utf-8"), self.committed_md_text)
            self.assertFalse(list(out.glob("*.tmp")))
            self.assertFalse(list(out.glob(".*")))

            before = _tree_hashes(out)
            docs_before = _sha256_file(docs)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_check = mod.main(argv + ["--check"])
            self.assertEqual(rc_check, 0)
            self.assertEqual(_tree_hashes(out), before)
            self.assertEqual(_sha256_file(docs), docs_before)
            self.assertEqual(
                {p.name for p in out.iterdir()},
                {AC_BASENAME, COUPLED_BASENAME, MD_BASENAME, MANIFEST_BASENAME},
            )
            # check mode must report drift (exit 1) and write nothing
            docs.write_text("tampered in temp fixture\n", encoding="utf-8")
            corrupted = _tree_hashes(out)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_drift = mod.main(argv + ["--check"])
            self.assertEqual(rc_drift, 1)
            self.assertEqual(_tree_hashes(out), corrupted)

    def test_cli_check_uses_existing_generated_at_without_flag(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v018_acdata_check_") as td:
            base = Path(td)
            out = base / "out"
            docs = base / "docs" / "ac_coupled_dataset_v018.md"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = mod.main(
                    [
                        "--output-dir",
                        str(out),
                        "--docs-path",
                        str(docs),
                        "--generated-at",
                        self.generated_at,
                    ]
                )
            self.assertEqual(rc, 0)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_check = mod.main(
                    ["--output-dir", str(out), "--docs-path", str(docs), "--check"]
                )
            self.assertEqual(rc_check, 0)

    # ------------------------------------------------------------------
    # 8. Missing / bad JSON / missing optional field / crosscheck failure
    # ------------------------------------------------------------------
    def test_missing_and_bad_json_fail_closed_without_outputs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v018_acdata_bad_") as td:
            base = Path(td)
            # --- missing source artifact ---
            root_missing = base / "src_missing"
            _copy_source_fixture(root_missing)
            (root_missing / mod.AC_ARTIFACTS[0][1]).unlink()
            out_missing = base / "out_missing"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = mod.main(
                    [
                        "--source-root",
                        str(root_missing),
                        "--output-dir",
                        str(out_missing),
                        "--docs-path",
                        str(base / "docs_missing.md"),
                        "--generated-at",
                        self.generated_at,
                    ]
                )
            self.assertEqual(rc, 2)
            self.assertFalse(out_missing.exists())
            self.assertIn("foil_scan_v014", err.getvalue())
            self.assertIn("missing source artifact", err.getvalue())
            with self.assertRaises(mod.DatasetBuildError):
                mod.build_outputs(root_missing, self.generated_at)

            # --- malformed JSON ---
            root_bad = base / "src_bad"
            _copy_source_fixture(root_bad)
            (root_bad / mod.AC_ARTIFACTS[5][1]).write_text('{"cases": [1, 2', encoding="utf-8")
            out_bad = base / "out_bad"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = mod.main(
                    [
                        "--source-root",
                        str(root_bad),
                        "--output-dir",
                        str(out_bad),
                        "--docs-path",
                        str(base / "docs_bad.md"),
                        "--generated-at",
                        self.generated_at,
                    ]
                )
            self.assertEqual(rc, 2)
            self.assertFalse(out_bad.exists())
            self.assertIn("malformed JSON", err.getvalue())
            self.assertIn("multilayer_mesh_v016", err.getvalue())

            # --- non-finite JSON constant ---
            root_nan = base / "src_nan"
            _copy_source_fixture(root_nan)
            (root_nan / mod.AC_ARTIFACTS[0][1]).write_text('{"status": NaN}', encoding="utf-8")
            with self.assertRaises(mod.DatasetBuildError) as ctx:
                mod.load_artifact(root_nan, "foil_scan_v014", mod.AC_ARTIFACTS[0][1])
            self.assertIn("invalid JSON value", str(ctx.exception))

            # --- wrong top-level type ---
            root_list = base / "src_list"
            _copy_source_fixture(root_list)
            (root_list / mod.AC_ARTIFACTS[0][1]).write_text("[]", encoding="utf-8")
            with self.assertRaises(mod.DatasetBuildError) as ctx:
                mod.load_artifact(root_list, "foil_scan_v014", mod.AC_ARTIFACTS[0][1])
            self.assertIn("top level", str(ctx.exception))

    def test_missing_optional_field_becomes_null_not_invented(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v018_acdata_optional_") as td:
            root = Path(td) / "src"
            _copy_source_fixture(root)
            rel = mod.AC_ARTIFACTS[0][1]
            doc = _strict_loads((root / rel).read_text(encoding="utf-8"))
            removed = doc["cases"][0].pop("r_ac_over_r_dc")
            (root / rel).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            result = mod.build_outputs(root, self.generated_at)
            first = result["ac_records"][0]
            self.assertEqual(first["source_case_id"], doc["cases"][0]["case_id"])
            self.assertNotIn("r_ac_over_r_dc", doc["cases"][0])
            self.assertIsInstance(removed, float)
            self.assertIsNone(first["r_ac_over_r_dc"])
            self.assertIsNone(first["f_r"])
            # unrelated source values are still extracted and record count is unchanged
            self.assertEqual(len(result["ac_records"]), 137)
            self.assertEqual(first["r_ac_ohm"], doc["cases"][0]["r_ac_ohm"])
            cov = result["manifest"]["field_coverage"]["ac_foil_research_v018"]["r_ac_over_r_dc"]
            self.assertEqual(cov["non_null"], 136)
            self.assertEqual(cov["null"], 1)

    def test_coupled_benchmark_mismatch_and_layout_count_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v018_acdata_crosscheck_") as td:
            base = Path(td)
            # --- crosscheck mismatch ---
            root = base / "src_mismatch"
            _copy_source_fixture(root)
            rel = mod.COUPLED_BENCHMARK_REL
            doc = _strict_loads((root / rel).read_text(encoding="utf-8"))
            doc["layouts"][0]["p_barrel_w_at_20c"] *= 1.01
            (root / rel).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(mod.DatasetBuildError) as ctx:
                mod.build_outputs(root, self.generated_at)
            self.assertIn("benchmark crosscheck mismatch", str(ctx.exception))
            out = base / "out_mismatch"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = mod.main(
                    [
                        "--source-root",
                        str(root),
                        "--output-dir",
                        str(out),
                        "--docs-path",
                        str(base / "docs_mismatch.md"),
                        "--generated-at",
                        self.generated_at,
                    ]
                )
            self.assertEqual(rc, 2)
            self.assertFalse(out.exists())

            # --- wrong layout count in primary ---
            root2 = base / "src_count"
            _copy_source_fixture(root2)
            rel_p = mod.COUPLED_PRIMARY_REL
            doc_p = _strict_loads((root2 / rel_p).read_text(encoding="utf-8"))
            doc_p["layouts"] = doc_p["layouts"][:11]
            (root2 / rel_p).write_text(json.dumps(doc_p, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(mod.DatasetBuildError) as ctx:
                mod.build_outputs(root2, self.generated_at)
            self.assertIn("12 layouts", str(ctx.exception))

    # ------------------------------------------------------------------
    # 9. Read-only boundary / target paths / static import safety
    # ------------------------------------------------------------------
    def test_readonly_no_legacy_or_dataset_writes(self) -> None:
        source_before = {rel: (ROOT / rel).stat().st_size for rel in SOURCE_RELS}
        source_hashes_before = {rel: _sha256_file(ROOT / rel) for rel in SOURCE_RELS}
        datasets_before = _tree_hashes(ROOT / "datasets")
        artifact_dir_before = _tree_hashes(ARTIFACT_DIR)
        docs_before = _sha256_file(DOCS_PATH)
        with tempfile.TemporaryDirectory(prefix="v018_acdata_readonly_") as td:
            base = Path(td)
            out = base / "out"
            docs = base / "docs" / "ac_coupled_dataset_v018.md"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = mod.main(
                    [
                        "--output-dir",
                        str(out),
                        "--docs-path",
                        str(docs),
                        "--generated-at",
                        self.generated_at,
                    ]
                )
            self.assertEqual(rc, 0)
            # writes confined to the temp output/docs paths
            self.assertTrue((out / MANIFEST_BASENAME).is_file())
            self.assertTrue(docs.is_file())
        self.assertEqual({rel: _sha256_file(ROOT / rel) for rel in SOURCE_RELS}, source_hashes_before)
        self.assertEqual({rel: (ROOT / rel).stat().st_size for rel in SOURCE_RELS}, source_before)
        self.assertEqual(_tree_hashes(ROOT / "datasets"), datasets_before)
        self.assertEqual(_tree_hashes(ARTIFACT_DIR), artifact_dir_before)
        self.assertEqual(_sha256_file(DOCS_PATH), docs_before)

    def test_default_paths_and_import_safety(self) -> None:
        self.assertEqual(
            mod.DEFAULT_OUTPUT_DIR.relative_to(ROOT).as_posix(),
            "artifacts/data_factory/ac_coupled_research_v018",
        )
        self.assertEqual(
            mod.DEFAULT_DOCS_PATH.relative_to(ROOT).as_posix(),
            "docs/research/ac_coupled_dataset_v018.md",
        )
        self.assertEqual(mod.AC_JSONL_BASENAME, AC_BASENAME)
        self.assertEqual(mod.COUPLED_JSONL_BASENAME, COUPLED_BASENAME)
        self.assertEqual(mod.MARKDOWN_BASENAME, MD_BASENAME)
        self.assertEqual(mod.MANIFEST_BASENAME, MANIFEST_BASENAME)
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        allowed = {
            "__future__",
            "argparse",
            "collections",
            "dataclasses",
            "datetime",
            "hashlib",
            "json",
            "math",
            "os",
            "pathlib",
            "re",
            "sys",
            "typing",
        }
        self.assertTrue(imported <= allowed, f"unexpected imports: {sorted(imported - allowed)}")
        forbidden = {
            "femm",
            "pyfemm",
            "requests",
            "urllib",
            "http",
            "socket",
            "sqlite3",
            "subprocess",
            "joblib",
            "sklearn",
            "numpy",
            "pandas",
            "torch",
        }
        self.assertTrue(imported.isdisjoint(forbidden))
        self.assertTrue(callable(mod.build_outputs))
        self.assertTrue(callable(mod.write_outputs))
        self.assertTrue(callable(mod.check_outputs))

    def test_extract_ac_records_deterministic_in_memory(self) -> None:
        ac2, groups2, sources2 = mod.extract_ac_records(ROOT, self.generated_at)
        self.assertEqual(ac2, self.ac_records)
        self.assertEqual(groups2, self.result["overlap_groups"])
        self.assertEqual(sources2, self.manifest["sources"][:13])
        coupled2, meta2 = mod.extract_coupled_records(ROOT, self.generated_at)
        self.assertEqual(coupled2, self.coupled_records)
        self.assertTrue(meta2["crosscheck"]["all_matched"])
        self.assertEqual(meta2["crosscheck"]["max_rel_diff"], 0.0)


if __name__ == "__main__":
    unittest.main()
