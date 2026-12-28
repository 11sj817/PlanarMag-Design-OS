"""Tests for scripts/summarize_new_data.py.

All tests are offline: synthetic JSON/JSONL/Markdown trees are created in
temporary directories and the script is invoked as a subprocess.  They verify
status classification (VERIFIED / UNVERIFIED / NOT_FOUND), counts, JSON schema,
exit codes, tolerance of missing/partial/malformed inputs, and that only the two
documented output files are written.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "summarize_new_data.py"
OUT_JSON = "artifacts/validation/new_data_summary.json"
OUT_MD = "artifacts/validation/new_data_summary.md"


def _write(root: Path, rel: str, content) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, (dict, list)):
        text = json.dumps(content, ensure_ascii=False, indent=1)
    elif isinstance(content, bytes):
        path.write_bytes(content)
        return path
    else:
        text = str(content)
    path.write_text(text, encoding="utf-8")
    return path


def _run(root: Path, *extra: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--root", str(root), *extra],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def _load(root: Path) -> dict:
    return json.loads((root / OUT_JSON).read_text(encoding="utf-8"))


def _items_by_path(summary: dict) -> dict[str, dict]:
    return {it["path"]: it for it in summary["items"]}


class SummarizeNewDataTests(unittest.TestCase):
    def assert_summary_schema(self, summary: dict) -> None:
        for key in (
            "generated_at",
            "items",
            "counts",
            "unverified",
            "missing",
            "verified_metric_list",
        ):
            self.assertIn(key, summary)
        self.assertIsInstance(summary["generated_at"], str)
        parsed = datetime.fromisoformat(summary["generated_at"])
        self.assertIsNotNone(parsed.tzinfo)
        self.assertIsInstance(summary["items"], list)
        self.assertGreater(len(summary["items"]), 0)
        for it in summary["items"]:
            for key in ("path", "exists", "kind", "status", "metrics", "notes"):
                self.assertIn(key, it, f"missing key {key} in {it}")
            self.assertIsInstance(it["path"], str)
            self.assertTrue(it["path"])
            self.assertIsInstance(it["exists"], bool)
            self.assertIsInstance(it["kind"], str)
            self.assertIn(it["status"], {"VERIFIED", "UNVERIFIED", "NOT_FOUND"})
            self.assertIsInstance(it["metrics"], dict)
            self.assertIsInstance(it["notes"], list)
            self.assertTrue(all(isinstance(n, str) for n in it["notes"]))
            self.assertIn(it.get("availability"), {"AVAILABLE", "NOT_AVAILABLE"})
            self.assertEqual(it["availability"], "AVAILABLE" if it["exists"] else "NOT_AVAILABLE")
            json.dumps(it, ensure_ascii=False)  # JSON-serialisable
        counts = summary["counts"]
        statuses = [it["status"] for it in summary["items"]]
        n_v = statuses.count("VERIFIED")
        n_u = statuses.count("UNVERIFIED")
        n_n = statuses.count("NOT_FOUND")
        self.assertEqual(counts["total_items"], len(summary["items"]))
        self.assertEqual(counts["verified"], n_v)
        self.assertEqual(counts["unverified"], n_u)
        self.assertEqual(counts["not_found"], n_n)
        self.assertEqual(
            counts["by_status"],
            {"VERIFIED": n_v, "UNVERIFIED": n_u, "NOT_FOUND": n_n},
        )
        self.assertEqual(sum(counts["by_status"].values()), counts["total_items"])
        self.assertEqual(sum(counts["by_kind"].values()), counts["total_items"])
        self.assertEqual(counts["present_items"], sum(1 for it in summary["items"] if it["exists"]))
        self.assertEqual(len(summary["unverified"]), n_u)
        self.assertEqual(len(summary["missing"]), n_n)
        self.assertEqual(
            len(summary.get("unverified_or_missing", [])),
            n_u + n_n,
        )
        self.assertIsInstance(summary["verified_metric_list"], list)
        for entry in summary["verified_metric_list"]:
            for key in ("path", "kind", "metric", "value", "evidence"):
                self.assertIn(key, entry)
        cs = summary.get("cleanup_summary")
        self.assertIsInstance(cs, dict)
        self.assertEqual(cs["items_with_cleanup_record"], len(cs["items"]))
        self.assertEqual(cs["total_files"], sum(r["files"] for r in cs["items"]))
        self.assertEqual(cs["total_bytes"], sum(r["bytes"] for r in cs["items"]))
        self.assertEqual(
            cs["prior_attempts_bytes"], sum(r.get("prior_attempts_bytes", 0) for r in cs["items"])
        )
        self.assertIsInstance(cs["notes"], list)
        for row in cs["items"]:
            for key in ("path", "kind", "status", "files", "bytes", "ok"):
                self.assertIn(key, row)

    # ------------------------------------------------------------------
    def test_missing_inputs_all_not_found_schema_and_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pmdos_summary_missing_") as td:
            root = Path(td)
            proc = _run(root)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue((root / OUT_JSON).is_file())
            self.assertTrue((root / OUT_MD).is_file())
            # Only the two documented output files may be created.
            created = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
            self.assertEqual(created, [OUT_JSON, OUT_MD])
            summary = _load(root)
            self.assert_summary_schema(summary)
            self.assertEqual(summary["counts"]["by_status"]["VERIFIED"], 0)
            self.assertEqual(summary["counts"]["by_status"]["UNVERIFIED"], 0)
            self.assertEqual(summary["counts"]["by_status"]["NOT_FOUND"], len(summary["items"]))
            self.assertEqual(summary["counts"]["present_items"], 0)
            self.assertEqual(summary["unverified"], [])
            self.assertEqual(summary["missing"].__len__(), len(summary["items"]))
            self.assertEqual(summary["verified_metric_list"], [])
            for it in summary["items"]:
                self.assertEqual(it["status"], "NOT_FOUND")
                self.assertFalse(it["exists"])
                self.assertTrue(it["notes"])
            md = (root / OUT_MD).read_text(encoding="utf-8")
            self.assertIn("NOT_FOUND", md)
            self.assertNotIn("| VERIFIED |", md)
            self.assertIn("无（当前没有满足验证规则的新产出）", md)
            # No leftover atomic-write temp files.
            self.assertEqual(list(root.rglob("*.tmp")), [])

    # ------------------------------------------------------------------
    def test_synthetic_mixed_artifacts_classification(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pmdos_summary_mixed_") as td:
            root = Path(td)
            # --- Maxwell: real solved case, unsolved probe, validation summary
            _write(
                root,
                "artifacts/maxwell_v012/real_case.json",
                {
                    "status": "VERIFIED",
                    "model": "via3d-coupon-r3c3",
                    "frequency_hz": 100000.0,
                    "solved": True,
                    "live_solve_executed": True,
                    "verified_live": True,
                    "r_ac_ohm": 0.0123,
                    "r_dc_ohm": 0.0045,
                    "cleanup": {
                        "closed_cleanly": True,
                        "close_error": None,
                        "aedt_pids_after": [],
                    },
                    "analytical": {"dowell_r_ac_ohm": 0.0130, "deviation_pct": 5.38},
                    "geometry": {"n_rows": 3, "n_cols": 3},
                },
            )
            _write(
                root,
                "artifacts/maxwell_v012/probe_no_solve.json",
                {
                    "status": "UNVERIFIED_LIVE_SESSION_ONLY",
                    "model": "maxwell-probe",
                    "live_solve_executed": False,
                    "verified_live": False,
                    "r_ac_ohm": None,
                    "cleanup": {"closed_cleanly": True},
                },
            )
            _write(
                root,
                "artifacts/validation/maxwell_validation_summary.json",
                {
                    "status": "VERIFIED",
                    "model": "via3d-validation",
                    "solved": True,
                    "live_solve_executed": True,
                    "verified_live": True,
                    "cleanup": {"closed_cleanly": True, "close_error": None},
                    "cases": [
                        {
                            "model": "case-100k",
                            "frequency_hz": 100000.0,
                            "r_ac_ohm": 0.0123,
                            "r_dc_ohm": 0.0045,
                            "solved": True,
                            "verified_live": True,
                            "status": "VERIFIED",
                            "cleanup": {"closed_cleanly": True},
                            "analytical": {"dowell_r_ac_ohm": 0.0130, "relative_error": 0.054},
                        },
                        {
                            "model": "case-200k",
                            "frequency_hz": 200000.0,
                            "r_ac_ohm": 0.0180,
                            "r_dc_ohm": 0.0046,
                            "solved": True,
                            "verified_live": True,
                            "status": "VERIFIED",
                            "cleanup": {"closed_cleanly": True},
                        },
                    ],
                },
            )
            # --- FEMM coupled full-layout summary and mesh sensitivity
            _write(
                root,
                "artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json",
                {
                    "status": "VERIFIED",
                    "verified": True,
                    "complete": True,
                    "summary": {"n_layouts_total": 2, "complete": True},
                    "checks": {"all_layouts_verified": True, "all_12_layouts_attempted": True},
                    "layouts": [
                        {
                            "coupon_id": "layout-a",
                            "status": "VERIFIED",
                            "verified": True,
                            "comparison": {
                                "old_fixed0v": {"sharing_factor": 3.30, "geometry_factor_total": 1.46},
                                "coupled": {
                                    "sharing_factor": 1.21,
                                    "geometry_factor_total": 1.14,
                                    "r_total_eff_ohm": 0.00032,
                                },
                            },
                            "fixed_zero_volt_reference": {"sharing_factor": 3.30},
                        },
                        {
                            "coupon_id": "layout-b",
                            "status": "VERIFIED",
                            "verified": True,
                            "coupled": {
                                "sharing_factor": 1.35,
                                "geometry_factor_total": 1.21,
                                "r_total_eff_ohm": 0.00034,
                            },
                        },
                    ],
                },
            )
            _write(
                root,
                "artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json",
                {
                    "status": "VERIFIED",
                    "verified": True,
                    "complete": True,
                    "mesh_converged": True,
                    "mesh_refinement_effective": True,
                    "tolerance": 0.02,
                    "pass_metrics_within_tolerance": {"sharing_factor": True},
                    "secondary_metrics_within_tolerance": {"R_total_eff_ohm": True},
                    "relative_change_fine_vs_coarse": {
                        "sharing_factor": {
                            "coarse": 1.2,
                            "fine": 1.2001,
                            "abs_relative_change": 8.333e-5,
                            "relative_change": 8.333e-5,
                        },
                        "K_geom_total": {
                            "coarse": 1.14,
                            "fine": 1.1401,
                            "abs_relative_change": 8.772e-5,
                            "relative_change": 8.772e-5,
                        },
                    },
                    "levels": [
                        {
                            "tag": "coarse",
                            "status": "VERIFIED",
                            "verified": True,
                            "mesh_size_mm": 0.15,
                            "arc_max_deg": 12.0,
                            "K_geom_total": 1.14,
                            "sharing_factor": 1.2,
                            "R_total_eff_ohm": 0.00032,
                        },
                        {
                            "tag": "fine",
                            "status": "VERIFIED",
                            "verified": True,
                            "mesh_size_mm": 0.10,
                            "arc_max_deg": 6.0,
                            "K_geom_total": 1.1401,
                            "sharing_factor": 1.2001,
                            "R_total_eff_ohm": 0.0003201,
                        },
                    ],
                    "cleanup": {"removed": True, "tmp_dir_removed": True, "errors": []},
                },
            )
            # --- FEMM AC probes
            _write(
                root,
                "artifacts/data_factory/femm_ac_probe/ok_ac.json",
                {
                    "status": "VERIFIED",
                    "verified": True,
                    "model": "ac-coupon",
                    "frequency_hz": 100000.0,
                    "r_ac_ohm": 0.020,
                    "r_dc_ohm": 0.0045,
                    "physics": "AC eddy-current harmonic 2-D",
                    "analytical": {"dowell_r_ac_ohm": 0.021, "deviation_pct": 4.76},
                },
            )
            _write(
                root,
                "artifacts/data_factory/femm_ac_probe/bad_ac.json",
                {
                    "status": "UNVERIFIED",
                    "verified": False,
                    "frequency_hz": 100000.0,
                    "r_ac_ohm": None,
                    "notes": "solver not executed",
                },
            )
            # --- PLECS
            _write(
                root,
                "artifacts/plecs_live/run_ok.json",
                {
                    "status": "VERIFIED",
                    "live_simulation_executed": True,
                    "verified_live": True,
                    "model": "LLC16K",
                    "version": "4.7.5",
                    "stop_time_s": 0.01,
                    "waveforms": [{"name": "v_out"}, {"name": "i_out"}],
                    "metrics": {"efficiency": 0.95, "p_out_w": 16000.0},
                },
            )
            _write(
                root,
                "artifacts/plecs_live/run_failed.json",
                {
                    "status": "FAILED",
                    "live_simulation_executed": False,
                    "verified_live": False,
                    "error": "timeout",
                },
            )
            _write(
                root,
                "artifacts/plecs_llc16k_structure.json",
                {
                    "model": "LLC16K",
                    "title": "LLC16K structure",
                    "blocks": ["a", "b"],
                    "components": ["c1"],
                    "live_simulation_executed": False,
                },
            )
            # --- datasets
            _write(
                root,
                "datasets/good/samples.jsonl",
                "\n".join(
                    [
                        json.dumps({"id": 1, "value": 10, "provenance": {"tier": "L2", "solver": "femm"}}),
                        json.dumps({"id": 2, "value": 12, "source": "femm_run", "source_tier": "L2"}),
                    ]
                )
                + "\n",
            )
            _write(
                root,
                "datasets/mixed/partial.jsonl",
                "\n".join(
                    [
                        json.dumps({"id": 1, "value": 5}),
                        "",
                        json.dumps({"id": 2, "value": 6, "source": "manual"}),
                        '{"id": 3,',
                        "{}",
                    ]
                )
                + "\n",
            )
            _write(
                root,
                "datasets/good/records.json",
                [
                    {"id": "r1", "source": "sim", "provenance": {"tier": "L2"}},
                    {"id": "r2", "source": "sim", "provenance": {"tier": "L2"}},
                ],
            )
            _write(
                root,
                "datasets/obj/wrapped.json",
                {
                    "schema_version": "x",
                    "records": [
                        {"id": 1, "source": "sim"},
                        {"id": 2, "source": "sim"},
                    ],
                },
            )
            _write(root, "datasets/obj/empty.json", {"records": []})
            _write(root, "datasets/README.md", "# Synthetic datasets\nSummary line here.\n")
            _write(
                root,
                "datasets/manifest.json",
                {"schema_version": "m1", "datasets": ["good", "mixed"], "status": "DRAFT"},
            )
            # --- docs / other presence-only artifacts
            _write(root, "docs/research/v013_notes.md", "# V013 Research Notes\nBody text.\n")
            _write(root, "artifacts/pelec_notes.md", "# Pelec Extra Notes\nDetails.\n")

            proc = _run(root)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = _load(root)
            self.assert_summary_schema(summary)
            items = _items_by_path(summary)
            # The old synthetic fixture is unchanged; the only NOT_FOUND items
            # are the newly scanned optional V0.1.4/V0.1.5/V0.1.6 artifacts.
            expected_optional_missing = {
                "artifacts/maxwell_via3d/via3d_live_summary.json",
                "artifacts/maxwell_via3d_validation/*.json",
                "artifacts/maxwell_via3d_validation_v016/*.json",
                "artifacts/maxwell_via3d_validation_v016_complete/*.json",
                "artifacts/data_factory/femm_ac_probe/*_v016.json",
                "artifacts/validation/maxwell_via_validation_summary.json",
                "artifacts/validation/maxwell_via_validation_v016_summary.json",
                "artifacts/validation/ac_model_comparison_v015.json",
                "artifacts/validation/dowell_vs_femm_ac_scan_v015.json",
                "artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json",
                "artifacts/analytical/core_loss_examples_v015.json",
            }
            self.assertEqual({x["path"] for x in summary["missing"]}, expected_optional_missing)
            self.assertEqual(summary["counts"]["not_found"], len(expected_optional_missing))
            for x in summary["missing"]:
                self.assertIn("NOT_AVAILABLE", x["reason"])
                self.assertEqual(items[x["path"]]["availability"], "NOT_AVAILABLE")
            self.assertEqual(list(root.rglob("*.tmp")), [])

            # Maxwell
            mw = items["artifacts/maxwell_v012/real_case.json"]
            self.assertEqual(mw["status"], "VERIFIED")
            self.assertAlmostEqual(mw["metrics"]["r_ac_ohm"], 0.0123)
            self.assertAlmostEqual(mw["metrics"]["r_dc_ohm"], 0.0045)
            self.assertAlmostEqual(mw["metrics"]["r_ac_over_r_dc"], 0.0123 / 0.0045)
            self.assertEqual(mw["metrics"]["frequencies_hz"], [100000.0])
            self.assertEqual(mw["metrics"]["model"], "via3d-coupon-r3c3")
            self.assertIs(mw["metrics"]["solved"], True)
            self.assertIs(mw["metrics"]["cleanup_ok"], True)
            self.assertIn("deviation_pct", mw["metrics"]["analytical"])

            probe = items["artifacts/maxwell_v012/probe_no_solve.json"]
            self.assertEqual(probe["status"], "UNVERIFIED")
            self.assertIs(probe["metrics"]["solved"], False)
            self.assertTrue(any("UNVERIFIED" in n or "未验证" in n for n in probe["notes"]))

            msum = items["artifacts/validation/maxwell_validation_summary.json"]
            self.assertEqual(msum["status"], "VERIFIED")
            self.assertEqual(msum["metrics"]["cases_total"], 2)
            self.assertEqual(msum["metrics"]["cases_verified"], 2)
            self.assertEqual(
                [c["frequencies_hz"] for c in msum["metrics"]["cases"]],
                [[100000.0], [200000.0]],
            )

            # FEMM coupled full + mesh
            full = items["artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json"]
            self.assertEqual(full["status"], "VERIFIED")
            self.assertEqual(full["metrics"]["n_layouts"], 2)
            self.assertEqual(full["metrics"]["rows_verified"], 2)
            self.assertAlmostEqual(full["metrics"]["sharing_factor_range"][0], 1.21)
            self.assertAlmostEqual(full["metrics"]["sharing_factor_range"][1], 1.35)
            self.assertAlmostEqual(full["metrics"]["geometry_factor_total_range"][0], 1.14)
            self.assertAlmostEqual(full["metrics"]["geometry_factor_total_range"][1], 1.21)

            mesh = items["artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json"]
            self.assertEqual(mesh["status"], "VERIFIED")
            self.assertEqual(mesh["metrics"]["n_levels"], 2)
            self.assertAlmostEqual(mesh["metrics"]["max_relative_change"], 8.772e-5, places=8)
            self.assertAlmostEqual(mesh["metrics"]["tolerance"], 0.02)
            self.assertIs(mesh["metrics"]["mesh_converged"], True)
            self.assertIs(mesh["metrics"]["mesh_refinement_effective"], True)
            self.assertEqual(mesh["metrics"]["geometry_factor_total_range"], [1.14, 1.1401])

            # FEMM AC
            ac = items["artifacts/data_factory/femm_ac_probe/ok_ac.json"]
            self.assertEqual(ac["status"], "VERIFIED")
            self.assertAlmostEqual(ac["metrics"]["r_ac_ohm"], 0.020)
            self.assertAlmostEqual(ac["metrics"]["r_ac_over_r_dc"], 0.020 / 0.0045)
            self.assertEqual(
                items["artifacts/data_factory/femm_ac_probe/bad_ac.json"]["status"], "UNVERIFIED"
            )

            # PLECS
            pl_ok = items["artifacts/plecs_live/run_ok.json"]
            self.assertEqual(pl_ok["status"], "VERIFIED")
            self.assertIs(pl_ok["metrics"]["simulated"], True)
            self.assertEqual(pl_ok["metrics"]["model"], "LLC16K")
            self.assertAlmostEqual(pl_ok["metrics"]["stop_time_s"], 0.01)
            self.assertEqual(pl_ok["metrics"]["counts"]["waveforms"], 2)
            self.assertEqual(items["artifacts/plecs_live/run_failed.json"]["status"], "UNVERIFIED")
            struct = items["artifacts/plecs_llc16k_structure.json"]
            self.assertEqual(struct["status"], "UNVERIFIED")
            self.assertEqual(struct["metrics"]["model"], "LLC16K")
            self.assertEqual(struct["metrics"]["counts"]["blocks"], 2)

            # datasets
            good = items["datasets/good/samples.jsonl"]
            self.assertEqual(good["status"], "VERIFIED")
            self.assertEqual(good["metrics"]["record_count"], 2)
            self.assertEqual(good["metrics"]["nonempty_records"], 2)
            self.assertEqual(good["metrics"]["provenance_records"], 2)
            self.assertAlmostEqual(good["metrics"]["provenance_ratio"], 1.0)
            self.assertIn("provenance", good["metrics"]["provenance_fields_found"])

            mixed = items["datasets/mixed/partial.jsonl"]
            self.assertEqual(mixed["status"], "UNVERIFIED")
            self.assertEqual(mixed["metrics"]["lines_total"], 5)
            self.assertEqual(mixed["metrics"]["blank_lines"], 1)
            self.assertEqual(mixed["metrics"]["record_count"], 3)
            self.assertEqual(mixed["metrics"]["invalid_lines"], 1)
            self.assertEqual(mixed["metrics"]["invalid_line_numbers"], [4])
            self.assertEqual(mixed["metrics"]["nonempty_records"], 2)
            self.assertEqual(mixed["metrics"]["empty_records"], 1)
            self.assertEqual(mixed["metrics"]["provenance_records"], 1)
            self.assertEqual(mixed["metrics"]["missing_provenance_records"], 2)

            recs = items["datasets/good/records.json"]
            self.assertEqual(recs["status"], "VERIFIED")
            self.assertEqual(recs["metrics"]["record_count"], 2)
            self.assertEqual(recs["metrics"]["provenance_records"], 2)
            wrapped = items["datasets/obj/wrapped.json"]
            self.assertEqual(wrapped["status"], "VERIFIED")
            self.assertEqual(wrapped["metrics"]["structure"], "object:records")
            self.assertEqual(wrapped["metrics"]["record_count"], 2)
            empty = items["datasets/obj/empty.json"]
            self.assertEqual(empty["status"], "UNVERIFIED")
            self.assertEqual(empty["metrics"]["record_count"], 0)

            readme = items["datasets/README.md"]
            self.assertEqual(readme["status"], "UNVERIFIED")
            self.assertEqual(readme["metrics"]["title"], "Synthetic datasets")
            manifest = items["datasets/manifest.json"]
            self.assertEqual(manifest["status"], "UNVERIFIED")
            self.assertEqual(manifest["kind"], "dataset_manifest")
            self.assertEqual(manifest["metrics"]["list_counts"], {"datasets": 2})

            doc = items["docs/research/v013_notes.md"]
            self.assertEqual(doc["status"], "UNVERIFIED")
            self.assertEqual(doc["metrics"]["title"], "V013 Research Notes")
            misc = items["artifacts/pelec_notes.md"]
            self.assertEqual(misc["status"], "UNVERIFIED")
            self.assertEqual(misc["metrics"]["title"], "Pelec Extra Notes")

            # counts / verified metric list integrity
            verified_paths = {it["path"] for it in summary["items"] if it["status"] == "VERIFIED"}
            for entry in summary["verified_metric_list"]:
                self.assertIn(entry["path"], verified_paths)
                self.assertNotIn("probe_no_solve", entry["path"])
                self.assertNotIn("run_failed", entry["path"])
            metric_names = {(e["path"], e["metric"]): e["value"] for e in summary["verified_metric_list"]}
            self.assertAlmostEqual(metric_names[("artifacts/maxwell_v012/real_case.json", "r_ac_ohm")], 0.0123)
            self.assertAlmostEqual(metric_names[("artifacts/maxwell_v012/real_case.json", "r_dc_ohm")], 0.0045)
            self.assertEqual(metric_names[("datasets/good/samples.jsonl", "record_count")], 2)
            self.assertIn(
                ("artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json", "sharing_factor_range"),
                metric_names,
            )

            # Markdown must clearly separate VERIFIED from UNVERIFIED / NOT_FOUND
            md = (root / OUT_MD).read_text(encoding="utf-8")
            self.assertIn("| `artifacts/maxwell_v012/real_case.json` | VERIFIED |", md)
            self.assertIn("| `artifacts/maxwell_v012/probe_no_solve.json` | UNVERIFIED |", md)
            self.assertIn("| `artifacts/plecs_live/run_failed.json` | UNVERIFIED |", md)
            self.assertIn("| `artifacts/plecs_llc16k_structure.json` | UNVERIFIED |", md)
            self.assertIn("| `artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json` | VERIFIED |", md)
            self.assertIn("| `artifacts/data_factory/femm_ac_probe/ok_ac.json` | VERIFIED |", md)
            self.assertIn("`artifacts/plecs_live/run_failed.json` —", md)
            self.assertIn("## 6. 未验证 / 缺失清单", md)
            self.assertIn("NOT_RELEASED", md)

    # ------------------------------------------------------------------
    def test_partial_malformed_and_failed_cases_do_not_crash(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pmdos_summary_partial_") as td:
            root = Path(td)
            # Truncated Maxwell result (e.g. another process is still writing)
            _write(
                root,
                "artifacts/maxwell_v012/truncated.json",
                '{"status": "VERIFIED", "solved": true, "r_ac_ohm": 0.01',
            )
            # Validation summary where one case is unsolved despite VERIFIED wrapper
            _write(
                root,
                "artifacts/validation/maxwell_validation_summary.json",
                {
                    "status": "VERIFIED",
                    "model": "via3d-validation",
                    "solved": True,
                    "live_solve_executed": True,
                    "verified_live": True,
                    "cleanup": {"closed_cleanly": True},
                    "cases": [
                        {
                            "model": "case-ok",
                            "frequency_hz": 100000.0,
                            "r_ac_ohm": 0.0123,
                            "r_dc_ohm": 0.0045,
                            "solved": True,
                            "verified_live": True,
                            "status": "VERIFIED",
                            "cleanup": {"closed_cleanly": True},
                        },
                        {
                            "model": "case-failed",
                            "frequency_hz": 200000.0,
                            "r_ac_ohm": 0.0180,
                            "r_dc_ohm": 0.0045,
                            "solved": False,
                            "verified_live": False,
                            "status": "FAILED",
                        },
                    ],
                },
            )
            # Partial coupled full summary + one extra per-layout file
            _write(
                root,
                "artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json",
                {
                    "status": "PARTIAL",
                    "verified": False,
                    "complete": False,
                    "summary": {"complete": False},
                    "checks": {"all_layouts_verified": False},
                    "layouts": [
                        {
                            "coupon_id": "layout-a",
                            "status": "VERIFIED",
                            "verified": True,
                            "coupled": {
                                "sharing_factor": 1.2,
                                "geometry_factor_total": 1.15,
                                "r_total_eff_ohm": 0.00032,
                            },
                        }
                    ],
                },
            )
            _write(
                root,
                "artifacts/data_factory/femm_coupled_probe/n20_full/extra_layout.json",
                {
                    "coupon_id": "layout-extra",
                    "status": "VERIFIED",
                    "verified": True,
                    "coupled": {
                        "sharing_factor": 1.3,
                        "geometry_factor_total": 1.2,
                        "r_total_eff_ohm": 0.00033,
                    },
                },
            )
            # Mesh sensitivity that failed refinement / tolerance
            _write(
                root,
                "artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json",
                {
                    "status": "PASSED",
                    "verified": True,
                    "mesh_converged": True,
                    "mesh_refinement_effective": False,
                    "tolerance": 0.02,
                    "relative_change_two_finest": {"r_total_eff_ohm": 0.05},
                    "levels": [
                        {"tag": "coarse", "status": "PASSED"},
                        {"tag": "fine", "status": "PASSED"},
                    ],
                },
            )
            # AC probe claiming VERIFIED but with DC-only physics and 0 Hz
            _write(
                root,
                "artifacts/data_factory/femm_ac_probe/dc_only.json",
                {
                    "status": "VERIFIED",
                    "verified": True,
                    "physics": "DC conduction (f=0 Hz) 2-D planar",
                    "frequency_hz": 0.0,
                    "r_ac_ohm": 0.02,
                },
            )
            # PLECS empty file + structure claiming live execution (still structure only)
            _write(root, "artifacts/plecs_live/empty.json", b"")
            _write(
                root,
                "artifacts/plecs_llc16k_structure.json",
                {
                    "model": "LLC16K",
                    "live_simulation_executed": True,
                    "verified": True,
                    "blocks": [],
                },
            )
            # Datasets: empty / blank / malformed JSON / no provenance
            _write(root, "datasets/empty.jsonl", b"")
            _write(root, "datasets/blank_only.jsonl", "\n\n  \n")
            _write(root, "datasets/bad.json", "{not json")
            _write(root, "datasets/good/no_prov.json", [{"a": 1}, {"a": 2}])
            _write(root, "datasets/README.md", b"")
            # docs/research/*v013*.md and artifacts/pelec* deliberately absent

            proc = _run(root)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = _load(root)
            self.assert_summary_schema(summary)
            items = _items_by_path(summary)

            trunc = items["artifacts/maxwell_v012/truncated.json"]
            self.assertEqual(trunc["status"], "UNVERIFIED")
            self.assertTrue(trunc["exists"])
            self.assertTrue(any("JSON 解析失败" in n for n in trunc["notes"]))
            self.assertFalse(any(e["path"] == trunc["path"] for e in summary["verified_metric_list"]))

            msum = items["artifacts/validation/maxwell_validation_summary.json"]
            self.assertEqual(msum["status"], "UNVERIFIED")
            self.assertEqual(msum["metrics"]["cases_total"], 2)
            self.assertEqual(msum["metrics"]["cases_verified"], 1)
            self.assertTrue(any("cases 未全部验证" in n or "未验证" in n for n in msum["notes"]))

            full = items["artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json"]
            self.assertEqual(full["status"], "UNVERIFIED")
            self.assertEqual(full["metrics"]["n_layouts"], 1)
            self.assertEqual(full["metrics"]["rows_verified"], 1)
            self.assertTrue(any("PARTIAL" in n or "未验证" in n for n in full["notes"]))
            extra = items["artifacts/data_factory/femm_coupled_probe/n20_full/extra_layout.json"]
            self.assertEqual(extra["kind"], "femm_n20_full_layout")
            self.assertEqual(extra["status"], "VERIFIED")
            self.assertAlmostEqual(extra["metrics"]["sharing_factor"], 1.3)

            mesh = items["artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json"]
            self.assertEqual(mesh["status"], "UNVERIFIED")
            self.assertIs(mesh["metrics"]["mesh_refinement_effective"], False)
            self.assertAlmostEqual(mesh["metrics"]["max_relative_change"], 0.05)
            self.assertTrue(any("mesh_refinement_effective" in n or "相对变化" in n for n in mesh["notes"]))

            ac = items["artifacts/data_factory/femm_ac_probe/dc_only.json"]
            self.assertEqual(ac["status"], "UNVERIFIED")
            self.assertTrue(any("DC" in n for n in ac["notes"]))

            empty_plecs = items["artifacts/plecs_live/empty.json"]
            self.assertEqual(empty_plecs["status"], "UNVERIFIED")
            self.assertTrue(any("空文件" in n for n in empty_plecs["notes"]))
            struct = items["artifacts/plecs_llc16k_structure.json"]
            self.assertEqual(struct["status"], "UNVERIFIED")
            self.assertTrue(any("非实时仿真" in n or "结构" in n for n in struct["notes"]))

            e_jsonl = items["datasets/empty.jsonl"]
            self.assertEqual(e_jsonl["status"], "UNVERIFIED")
            self.assertEqual(e_jsonl["metrics"]["record_count"], 0)
            blank = items["datasets/blank_only.jsonl"]
            self.assertEqual(blank["status"], "UNVERIFIED")
            self.assertEqual(blank["metrics"]["blank_lines"], 3)
            self.assertEqual(blank["metrics"]["record_count"], 0)
            bad = items["datasets/bad.json"]
            self.assertEqual(bad["status"], "UNVERIFIED")
            self.assertTrue(any("JSON 解析失败" in n for n in bad["notes"]))
            no_prov = items["datasets/good/no_prov.json"]
            self.assertEqual(no_prov["status"], "UNVERIFIED")
            self.assertEqual(no_prov["metrics"]["record_count"], 2)
            self.assertEqual(no_prov["metrics"]["nonempty_records"], 2)
            self.assertEqual(no_prov["metrics"]["provenance_records"], 0)
            readme = items["datasets/README.md"]
            self.assertEqual(readme["status"], "UNVERIFIED")
            self.assertTrue(any("空文件" in n or "读取" in n for n in readme["notes"]))

            missing_paths = {x["path"] for x in summary["missing"]}
            self.assertIn("docs/research/*v013*.md", missing_paths)
            self.assertIn("artifacts/pelec*", missing_paths)
            self.assertIn("datasets/**/manifest*", missing_paths)
            for entry in summary["verified_metric_list"]:
                self.assertNotIn("truncated", entry["path"])
                self.assertNotIn("dc_only", entry["path"])
                self.assertNotIn("n20_coupled_full_summary", entry["path"])

    # ------------------------------------------------------------------
    def test_maxwell_frequency_rows_and_ac_probe_cases(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pmdos_summary_rows_") as td:
            root = Path(td)
            # Maxwell single solve with per-frequency rows, post-check FAILED
            _write(
                root,
                "artifacts/maxwell_v012/solve_postcheck_failed.json",
                {
                    "schema_version": "maxwell_live_benchmark_v012",
                    "benchmark_id": "model_A_single_copper_block",
                    "source_tier": "L3_MAXWELL_3D_LIVE",
                    "status": "UNVERIFIED_LIVE",
                    "verified_live": False,
                    "solve": {"attempted": True, "analyze_returned": True, "is_solved": True, "error": None},
                    "failed_postchecks": ["highest_frequency_within_20pct_of_analytic"],
                    "postchecks": {
                        "solve_completed": {"passed": True},
                        "highest_frequency_within_20pct_of_analytic": {"passed": False, "error_pct": 41.7},
                    },
                    "r_dc_uniform_single_conductor_ohm": 0.00013793103448275863,
                    "results": [
                        {
                            "frequency_hz": 1000.0,
                            "r_ac_total_ohm": 0.0001380665977,
                            "r_dc_uniform_total_ohm": 0.00013793103448275863,
                            "r_ac_over_r_dc_total": 1.000982833325,
                            "error_vs_matching_analytic_pct": 0.0964,
                        },
                        {
                            "frequency_hz": 100000.0,
                            "r_ac_total_ohm": 0.0002335608398,
                            "r_dc_uniform_total_ohm": 0.00013793103448275863,
                            "r_ac_over_r_dc_total": 1.69331608855,
                            "error_vs_matching_analytic_pct": 44.8589,
                        },
                        {
                            "frequency_hz": 400000.0,
                            "r_ac_total_ohm": 0.0004602984254,
                            "r_dc_uniform_total_ohm": 0.00013793103448275863,
                            "r_ac_over_r_dc_total": 3.33716358415,
                            "error_vs_matching_analytic_pct": 41.6916,
                        },
                    ],
                    "raw_cleanup": {
                        "removed": True,
                        "deleted_file_count": 37,
                        "error": None,
                        "status": "deleted_after_hash_manifest",
                    },
                    "limitations": ["Research benchmark coupon only; NOT_RELEASED."],
                },
            )
            _write(
                root,
                "artifacts/maxwell_v012/solve_verified.json",
                {
                    "benchmark_id": "model_A_single_copper_block",
                    "status": "VERIFIED_LIVE",
                    "verified_live": True,
                    "solve": {"is_solved": True},
                    "r_dc_uniform_single_conductor_ohm": 0.00013793103448275863,
                    "results": [
                        {
                            "frequency_hz": 100000.0,
                            "r_ac_total_ohm": 0.0002,
                            "r_dc_uniform_total_ohm": 0.00013793103448275863,
                            "r_ac_over_r_dc_total": 1.45,
                            "error_vs_matching_analytic_pct": 1.2,
                        }
                    ],
                    "raw_cleanup": {"removed": True, "error": None},
                },
            )
            # AC probe with impedance.re_ohm cases + gating checks
            base_ac = {
                "status": "VERIFIED_LIVE_AC",
                "probe_id": "femm_ac_magnetics_probe",
                "solver": {"name": "FEMM 4.2 time-harmonic", "pyfemm_version": "0.1.4"},
                "model": {"spec": {"spec_id": "foil_probe"}},
                "cases": [
                    {"case_id": "dc_0hz", "frequency_hz": 0.0, "impedance": {"re_ohm": 0.003448}},
                    {"case_id": "ac_100khz", "frequency_hz": 100000.0, "impedance": {"re_ohm": 0.00662}},
                    {"case_id": "ac_400khz", "frequency_hz": 400000.0, "impedance": {"re_ohm": 0.01278}},
                    {"case_id": "ac_400khz_coarse", "frequency_hz": 400000.0, "impedance": {"re_ohm": 0.01283}},
                ],
                "validation_checks": [
                    {"name": "dc_ok", "gating": True, "passed": True},
                    {"name": "ac_ok", "gating": True, "passed": True},
                ],
                "raw_artifacts": {"all_deleted": True, "temp_dir_exists_after_cleanup": False},
            }
            _write(root, "artifacts/data_factory/femm_ac_probe/cases_ok.json", base_ac)
            failing = json.loads(json.dumps(base_ac))
            failing["validation_checks"] = [
                {"name": "ac_gate_fail", "gating": True, "passed": False},
                {"name": "info_only", "gating": False, "passed": False},
            ]
            _write(root, "artifacts/data_factory/femm_ac_probe/cases_gate_failed.json", failing)

            proc = _run(root)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = _load(root)
            self.assert_summary_schema(summary)
            items = _items_by_path(summary)

            failed = items["artifacts/maxwell_v012/solve_postcheck_failed.json"]
            self.assertEqual(failed["status"], "UNVERIFIED")
            self.assertIs(failed["metrics"]["solved"], True)
            self.assertEqual(failed["metrics"]["frequencies_hz"], [1000.0, 100000.0, 400000.0])
            self.assertAlmostEqual(failed["metrics"]["r_ac_ohm"], 0.0001380665977)
            self.assertAlmostEqual(failed["metrics"]["r_dc_ohm"], 0.00013793103448275863)
            self.assertAlmostEqual(failed["metrics"]["r_ac_over_r_dc"], 1.000982833325)
            self.assertEqual(len(failed["metrics"]["r_ac_by_frequency"]), 3)
            self.assertIs(failed["metrics"]["cleanup_ok"], True)
            self.assertNotIn("cases_total", failed["metrics"])
            self.assertTrue(any("failed_postchecks" in n for n in failed["notes"]))
            self.assertTrue(any("highest_frequency_within_20pct_of_analytic" in n for n in failed["notes"]))

            ok_mw = items["artifacts/maxwell_v012/solve_verified.json"]
            self.assertEqual(ok_mw["status"], "VERIFIED")
            self.assertIs(ok_mw["metrics"]["solved"], True)
            self.assertIs(ok_mw["metrics"]["cleanup_ok"], True)
            self.assertAlmostEqual(ok_mw["metrics"]["r_ac_ohm"], 0.0002)

            ac_ok = items["artifacts/data_factory/femm_ac_probe/cases_ok.json"]
            self.assertEqual(ac_ok["status"], "VERIFIED")
            m = ac_ok["metrics"]
            self.assertAlmostEqual(m["r_ac_ohm"], 0.00662)
            self.assertAlmostEqual(m["r_dc_ohm"], 0.003448)
            self.assertEqual(m["r_dc_source"], "case_0hz")
            self.assertAlmostEqual(m["r_ac_over_r_dc"], 0.00662 / 0.003448)
            self.assertEqual(m["ac_frequencies_hz"], [100000.0, 400000.0])
            self.assertEqual([r["frequency_hz"] for r in m["r_ac_by_frequency"]], [100000.0, 400000.0])
            self.assertAlmostEqual(m["r_ac_by_frequency"][1]["r_ohm"], 0.01278)
            self.assertEqual(m["validation_checks_total"], 2)
            self.assertIsNone(m["validation_checks_failed"])
            self.assertIs(m["cleanup_ok"], True)
            self.assertEqual(m["model"], "femm_ac_magnetics_probe")

            ac_bad = items["artifacts/data_factory/femm_ac_probe/cases_gate_failed.json"]
            self.assertEqual(ac_bad["status"], "UNVERIFIED")
            self.assertEqual(ac_bad["metrics"]["validation_checks_failed"], ["ac_gate_fail"])
            self.assertEqual(ac_bad["metrics"]["validation_checks_failed_nongating"], ["info_only"])
            self.assertTrue(any("门控校验未通过" in n for n in ac_bad["notes"]))

    # ------------------------------------------------------------------
    @staticmethod
    def _v015_present_fixture() -> dict[str, dict]:
        """Synthetic V0.1.4/V0.1.5 artifacts shaped like the real compact records."""
        via_live = {
            "schema_version": "maxwell_via3d_live_v1",
            "run_id": "run_v014_test",
            "status": "UNVERIFIED_LIVE",
            "verified_live": False,
            "is_solver_result": False,
            "has_live_loss_result": True,
            "source_tier": "L3_MAXWELL_3D_LIVE",
            "hardware_release_status": "NOT_RELEASED",
            "generated_at_utc": "2026-12-28T05:18:43+00:00",
            "elapsed_s": 181.18,
            "model": {"config": {"project_name": "pmdos_via3d_coupon", "design_name": "via3d_coupon_EC"}},
            "solve": {
                "attempted": True,
                "analyze_called": True,
                "analyze_returned": True,
                "is_solved": True,
                "solve_completed": True,
                "solve_s": 131.82,
            },
            "mesh_and_convergence": {
                "statistics": {"total_mesh_elements": 179101, "objects": {"top_copper": {"num_tets": 31085}}},
                "adaptive_passes": [{"pass": 1}, {"pass": 2}],
                "mesh_convergence_study_performed": False,
                "adaptive_converged_warning_present": False,
            },
            "results": [
                {
                    "frequency_hz": 100000.0,
                    "raw_solid_loss_w": 0.001208164069,
                    "amplitude_a": 1.0,
                    "amplitude_convention": "peak_phasor_AEDT_assign_current_numeric",
                    "r_ac_equivalent_ohm": 0.002416328138,
                    "r_dc_naive_segments_ohm": 0.002510810265,
                    "r_ac_over_r_dc_naive": 0.9623698658,
                }
            ],
            "r_dc_naive_reference": {"r_dc_naive_total_ohm": 0.002510810265},
            "postchecks": {
                "solve_completed": {"passed": True, "required": True},
                "r_ac_sanity_vs_naive_dc": {"passed": True, "required": False},
            },
            "failed_postchecks": [],
            "postchecks_not_performed": [
                "multi-level mesh convergence (>=2 refinement levels)",
                "terminal current balance / power balance extraction",
                "via-model low-frequency or DC point to re-confirm peak-vs-RMS amplitude convention",
            ],
            "harness": {"process_cleanup_ok": True, "leftover_pids": {}},
            "raw_cleanup": {
                "removed": True,
                "deleted_file_count": 40,
                "total_bytes_deleted": 268257419,
                "status": "deleted_after_hash_manifest",
                "error": None,
            },
            "limitations": ["Simplified coupon only; NOT_RELEASED."],
        }
        failed_case = {
            "case_status": "FAILED",
            "solved": False,
            "explicit_solver_error": True,
            "failure_reason": "runner FAILED at stage 'analyze': RuntimeError: m3d.analyze returned falsy (False)",
            "failed_postchecks": ["solve_completed"],
            "results": [],
        }
        via_validation = {
            "schema_version": "maxwell_via3d_validation_v1",
            "run_id": "v015_test",
            "status": "FAILED",
            "verified_live": False,
            "verified_live_benchmark": False,
            "is_solver_result": True,
            "campaign_complete": True,
            "hardware_release_status": "NOT_RELEASED",
            "source_tier": "L3_MAXWELL_3D_LIVE",
            "solver": "Ansys Maxwell 3D EddyCurrent (PyAEDT) live validation campaign",
            "generated_at_utc": "2026-12-28T12:43:43+00:00",
            "elapsed_s": 838.6,
            "campaign": {
                "executed_case_count": 4,
                "solved_case_count": 1,
                "failed_case_count": 3,
                "skipped_case_count": 0,
                "required_case_ids": ["400k_coarse", "100k_fine", "400k_fine"],
                "optional_case_ids": ["100k_coarse_repro"],
                "coarse_mesh_mm": 0.2,
                "fine_mesh_mm": 0.15,
            },
            "cases": [
                {
                    "case_id": "400k_coarse",
                    "frequency_khz": 400.0,
                    "frequency_hz": 400000.0,
                    "mesh_level": "coarse",
                    "required": True,
                    "elapsed_s": 268.18,
                    "solve": {
                        "aedt_messages_tail": [
                            "Project: x [info] Verify conduction path",
                            "Project: x [error]  Process '3dedy' terminated abnormally.  It may have run out of memory",
                        ]
                    },
                    **failed_case,
                },
                {
                    "case_id": "100k_fine",
                    "frequency_khz": 100.0,
                    "frequency_hz": 100000.0,
                    "mesh_level": "fine",
                    "required": True,
                    "solve": {"aedt_messages_tail": ["Project: x [error]  Process '3dedy' terminated abnormally."]},
                    **failed_case,
                },
                {
                    "case_id": "400k_fine",
                    "frequency_khz": 400.0,
                    "frequency_hz": 400000.0,
                    "mesh_level": "fine",
                    "required": True,
                    "solve": {"aedt_messages_tail": ["Project: x [error]  Memory allocation error."]},
                    **failed_case,
                },
                {
                    "case_id": "100k_coarse_repro",
                    "frequency_khz": 100.0,
                    "frequency_hz": 100000.0,
                    "mesh_level": "coarse",
                    "required": False,
                    "case_status": "SOLVED",
                    "solved": True,
                    "explicit_solver_error": False,
                    "failure_reason": None,
                    "failed_postchecks": [],
                    "elapsed_s": 180.42,
                    "solve": {"aedt_messages_tail": ["[info] Normal completion of simulation"]},
                    "results": [
                        {
                            "frequency_hz": 100000.0,
                            "raw_solid_loss_w": 0.001208164069,
                            "r_ac_equivalent_ohm": 0.002416328138,
                        }
                    ],
                },
            ],
            "reproducibility": {
                "case_id": "100k_coarse_repro",
                "performed": True,
                "required": True,
                "passed": True,
                "tolerance_relative": 0.01,
                "case_status": "SOLVED",
                "reference_r_ac_mohm": 2.416328138,
                "repro_r_ac_mohm": 2.416328138,
                "relative_difference": 0.0,
                "same_geometry_signature": True,
                "same_mesh_settings": True,
                "mesh_stats_identical": True,
            },
            "mesh_convergence": {
                "criterion": "abs(R_ac_fine - R_ac_coarse)/R_ac_coarse <= 0.05",
                "tolerance_relative": 0.05,
                "all_passed": False,
                "per_frequency": {
                    "100k": {"passed": False, "abs_relative_change": None, "problems": ["coarse or fine solve invalid/missing"]},
                    "400k": {"passed": False, "abs_relative_change": None, "problems": ["coarse or fine solve invalid/missing"]},
                },
            },
            "frequency_trend": {"criterion": "R_ac(400k) > R_ac(100k)", "direction": "not_confirmed_increasing", "passed": False},
            "comparison_to_v014": {
                "reference_r_ac_mohm": 2.416328138,
                "reference_frequency_hz": 100000.0,
                "cases": [
                    {
                        "case_id": "100k_coarse_repro",
                        "frequency_hz": 100000.0,
                        "mesh_max_length_mm": 0.2,
                        "r_ac_mohm": 2.416328138,
                        "relative_difference_vs_v014": 0.0,
                        "same_mesh_as_v014": True,
                    }
                ],
            },
            "process_cleanup": {"cleanup_ok": True, "temp_cleanup_ok": True, "leftover_pids": {}},
            "raw_cleanup_total": {
                "executed_cases_with_cleanup": 4,
                "deleted_file_count": 89,
                "total_bytes_deleted": 268629673,
                "all_removed": True,
            },
            "limitations": ["Simplified coupon only; NOT_RELEASED."],
        }
        via_validation_v016 = {
            "schema_version": "maxwell_via3d_validation_v1",
            "status": "UNVERIFIED_LIVE",
            "verified_live": False,
            "campaign_complete": False,
            "campaign": {
                "executed_case_count": 2,
                "solved_case_count": 2,
                "failed_case_count": 0,
                "skipped_case_count": 2,
            },
            "cases": [
                {
                    "case_id": "400k_coarse",
                    "frequency_hz": 400000.0,
                    "mesh_level": "coarse",
                    "required": True,
                    "case_status": "SOLVED",
                    "solved": True,
                    "results": [{"r_ac_equivalent_ohm": 0.0023, "raw_solid_loss_w": 0.0011}],
                    "solve": {"aedt_messages_tail": []},
                },
                {
                    "case_id": "400k_fine",
                    "frequency_hz": 400000.0,
                    "mesh_level": "fine",
                    "required": True,
                    "case_status": "NOT_RUN",
                    "solved": False,
                    "results": [],
                    "solve": {"aedt_messages_tail": []},
                },
            ],
            "mesh_convergence": {"all_passed": False, "per_frequency": {}},
            "frequency_trend": {"direction": "not_confirmed_increasing", "passed": False},
            "raw_cleanup_total": {"deleted_file_count": 41, "total_bytes_deleted": 1000, "all_removed": True},
            "process_cleanup": {"cleanup_ok": True, "leftover_pids": {}},
        }
        via_validator = {
            "schema_version": "maxwell_via_validation_summary_v1",
            "generated_at_utc": "2026-12-28T12:50:37+00:00",
            "validator": "scripts/validate_maxwell_via_results.py",
            "hardware_release_status": "NOT_RELEASED",
            "overall_status": "FAILED",
            "counts": {"verified": 0, "unverified_live": 1, "failed": 1, "auxiliary": 0, "total": 2},
            "files": [
                {
                    "file": "via3d_live_summary.json",
                    "kind": "via_summary",
                    "status": "UNVERIFIED_LIVE",
                    "declared_status": "UNVERIFIED_LIVE",
                    "points": [
                        {
                            "frequency_hz": 100000.0,
                            "r_ac_ohm": 0.002416328138,
                            "raw_solid_loss_w": 0.001208164069,
                            "mesh_elements": 179101,
                        }
                    ],
                    "coverage": {"frequencies": {"status": "UNVERIFIED", "reason": "missing required frequency point(s) [400000.0] Hz"}},
                    "checks": [{"name": "c1", "passed": True}],
                    "missing_evidence": ["frequency_coverage: missing"],
                    "errors": [],
                    "problems": ["frequency_coverage UNVERIFIED"],
                    "status_reason": "coverage incomplete",
                },
                {
                    "file": "via3d_validation_summary.json",
                    "kind": "via_summary",
                    "status": "FAILED",
                    "declared_status": "FAILED",
                    "points": [{"frequency_hz": 100000.0, "r_ac_ohm": 0.002416328138}],
                    "coverage": {"frequencies": {"status": "UNVERIFIED"}},
                    "checks": [{"name": "c1", "passed": True}],
                    "missing_evidence": [],
                    "errors": ["campaign_cases_status: one or more cases FAILED"],
                    "problems": ["campaign_cases_status FAIL"],
                    "status_reason": "failed",
                },
            ],
            "problems": ["p1", "p2", "p3", "p4", "p5", "p6"],
            "thresholds": {"required_frequencies_hz": [100000.0, 400000.0]},
        }
        ac_comparison = {
            "schema_version": "1.0",
            "status": "VERIFIED",
            "record_type": "auxiliary_cross_model_comparison",
            "hardware_release_status": "NOT_RELEASED",
            "generated_at_utc": "2026-12-28T12:50:39+00:00",
            "checks": [
                {"name": "matched_comparisons_available", "gating": True, "passed": True},
                {"name": "info_only", "gating": False, "passed": True},
            ],
            "matched_summary": {
                "count": 4,
                "max_relative_difference": {"abs_value": 0.0410521353},
                "mean_absolute_relative_difference": {"value": 0.0248762877},
            },
            "matched_comparisons": [
                {
                    "pair_family": "single_foil_vs_maxwell_single_block",
                    "frequency_hz": 100000.0,
                    "frequency_label": "100 kHz",
                    "femm": {
                        "source": "ac_crosscheck_femm2d",
                        "case_id": "w5_d20_ac_100khz_fine",
                        "r_ac_over_r_dc": 1.7628303297,
                        "r_ac_ohm": 0.000243149,
                    },
                    "maxwell": {
                        "source": "maxwell_block_3d",
                        "case_id": "maxwell_block_f100khz",
                        "record_status": "UNVERIFIED_LIVE",
                        "r_ac_over_r_dc": 1.6933160886,
                        "r_ac_ohm": 0.0002335608,
                    },
                    "femm_vs_maxwell": {"r_ac_over_r_dc_rel_diff": 0.0410521353},
                },
                {
                    "pair_family": "two_foil",
                    "frequency_hz": 400000.0,
                    "frequency_label": "400 kHz",
                    "femm": {"source": "two_foil_proximity_v015", "case_id": "ac_400khz_fine", "r_ac_over_r_dc": 4.015811},
                    "maxwell": {"source": "maxwell_two_foils_3d", "case_id": "maxwell_two_foils_f400khz", "record_status": "VERIFIED_LIVE", "r_ac_over_r_dc": 4.182913},
                    "femm_vs_maxwell": {"r_ac_over_r_dc_rel_diff": -0.039948666},
                },
            ],
            "unmatched_summary": {
                "count": 50,
                "comparable_false_count": 50,
                "excluded_from_matched_statistics": True,
                "by_reason_code": {"width_mismatch": 32},
            },
            "one_d_applicability": {
                "foil_scan_18": {
                    "n_points": 18,
                    "vs_two_sided_symmetric": {
                        "overall": {"min": 0.1717, "max": 0.9158, "mean_abs": 0.5721, "max_abs": 0.9158}
                    },
                    "vs_one_sided_dowell_m1": {
                        "overall": {"min": -0.2983, "max": 0.5836, "mean_abs": 0.2349, "max_abs": 0.5836}
                    },
                    "bracket": {"between_count": 10, "outside_count": 8, "total": 18},
                }
            },
            "limitations": ["Simulation/analytical comparison only; no experimental validation; NOT_RELEASED."],
        }
        dowell = {
            "schema_version": "1.0",
            "comparison_id": "dowell_vs_femm_ac_scan_v015",
            "status": "COMPLETED",
            "hardware_status": "NOT_RELEASED",
            "generated_utc": "2026-12-28T12:37:18+00:00",
            "provenance": {
                "source_scan_json": "artifacts/data_factory/femm_ac_probe/foil_scan_v014.json",
                "source_scan_id": "femm_ac_foil_scan_v014",
                "source_scan_status": "VERIFIED_LIVE_AC",
                "source_cases_used": 18,
                "analysis_type": "offline_deterministic_reanalysis",
                "solver_invocation": "none (FEMM/AEDT were not called; source scan read-only)",
            },
            "source_validation": {
                "cases_in_source": 18,
                "cases_validated": 18,
                "all_solved": True,
                "all_checks_passed": True,
                "max_kcl_current_residual_rel": 0.0,
                "max_kcl_block_current_residual_rel": 4.4e-11,
                "max_power_identity_rel": 4.6e-9,
            },
            "aggregates": {
                "overall": {
                    "n": 18,
                    "between_1d_refs_count": 10,
                    "above_both_count": 8,
                    "below_both_count": 0,
                    "on_boundary_count": 0,
                    "f_r_femm_2d_range": {"min": 1.172, "max": 4.138},
                    "vs_symmetric_1d": {
                        "mean_signed_rel_err": 0.5721,
                        "mean_abs_rel_err": 0.5721,
                        "max_abs_rel_err": 0.9158,
                        "min_signed_rel_err": 0.1717,
                        "max_signed_rel_err": 0.9158,
                    },
                    "vs_dowell_m1": {
                        "mean_signed_rel_err": 0.03698,
                        "mean_abs_rel_err": 0.2349,
                        "min_signed_rel_err": -0.2983,
                        "max_signed_rel_err": 0.5836,
                    },
                }
            },
            "trends": {
                "width_at_fixed_thickness_frequency": {
                    "pairs_checked": 12,
                    "pairs_increasing_f_r_femm_2d": 12,
                    "pairs_increasing_vs_symmetric_1d": 12,
                    "pairs_increasing_vs_dowell_m1": 12,
                },
                "thickness_at_fixed_width_frequency": {
                    "pairs_checked": 12,
                    "pairs_increasing_vs_symmetric_1d": 9,
                    "pairs_decreasing_vs_dowell_m1": 12,
                },
                "frequency_at_fixed_width_thickness": {
                    "pairs_checked": 9,
                    "pairs_increasing_vs_symmetric_1d": 6,
                    "pairs_increasing_vs_dowell_m1": 3,
                },
            },
            "cases": [{} for _ in range(18)],
            "limitations": ["Fixed-grid 18-point empirical observation only; not a design rule."],
        }
        ood = {
            "check_id": "ood_family_check_v015",
            "created_at_utc": "2026-12-28T12:24:32+00:00",
            "status": "VERIFIED_OOD_REJECTED",
            "hardware_status": "NOT_RELEASED",
            "ood_design": {"family": "r4_staggered", "coupon_id": "ood-r4c2-staggered-p1.0"},
            "femm_target": {
                "status": "VERIFIED_LIVE_DC",
                "solver_status": "PASSED",
                "converged": True,
                "tier": "L2_FEMM_2D",
                "elapsed_s": 2.22,
                "metrics": {
                    "geometry_factor_total": 1.3292600517,
                    "geometry_factor_sheet": 1.04527,
                    "sharing_factor": 2.10594,
                    "r_total_eff_ohm": 0.000670624,
                    "kcl_via_residual_rel": 4.33e-15,
                    "i_in_residual_rel": 0.0,
                },
                "mesh": {"reported_nodes": 4534, "reported_elements": 8836},
                "kcl": {"current_residual_pass": True, "kcl_residual_pass": True},
                "raw_cleanup": {"total_files": 3, "total_bytes": 457145, "deleted": True},
                "limitations": ["Coupon only."],
            },
            "v003_evaluation": {
                "model_id": "via-coupon-kgeom-dc",
                "version": "v003",
                "loaded_read_only": True,
                "refit": False,
                "model_files_unchanged_after_evaluation": True,
                "feature_domain": {
                    "in_domain": False,
                    "outside_z": 1.46212,
                    "outside_z_limit": 1.0,
                    "outside_features": ["n_rows"],
                    "n_training_samples_used": 32,
                },
                "raw_param_domain": {"in_domain": False, "outside": ["n_rows"], "n_outside": 1},
                "decision": "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION",
                "fallback_to_real_simulation": True,
                "domain_gate_failure": False,
                "domain_gate_effective": True,
                "hard_prediction_observation_only": {
                    "k_geom_pred": 1.430196,
                    "k_geom_std": 0.1066,
                    "would_be_used": False,
                    "usable_for_design": False,
                    "rel_error_pct": 7.59339,
                    "in_domain": False,
                },
            },
            "raw_cleanup": {"total_files": 3, "total_bytes": 457145, "deleted": True, "files": [{}, {}, {}]},
            "limitations": ["Research-only gate check; NOT_RELEASED."],
        }
        core_loss = {
            "schema_version": "1.0",
            "generated_by": "scripts/run_core_loss_examples.py",
            "dataset": {
                "path": "datasets/core_loss/steinmetz_parameters_v013.jsonl",
                "record_count": 41,
                "materials": ["PC95", "N87"],
                "sha256": "abc",
            },
            "summary": {
                "total": 6,
                "computed": 5,
                "computed_in_domain": 3,
                "computed_extrapolation": 2,
                "rejected": 1,
                "all_outcomes_match_expectations": True,
            },
            "examples": [
                {
                    "example_id": "e1",
                    "category": "c",
                    "status": "computed_in_domain",
                    "material": "PC95",
                    "record_id": "r1",
                    "f_hz": 100000.0,
                    "b_pk_t": 0.1,
                    "temp_c": 100.0,
                    "pv_w_m3": 37235.5,
                    "extrapolation": False,
                    "allow_extrapolation": False,
                },
                {
                    "example_id": "e2",
                    "status": "rejected",
                    "material": "PC95",
                    "f_hz": 100000.0,
                    "b_pk_t": 0.1,
                    "temp_c": 90.0,
                    "pv_w_m3": None,
                },
            ],
            "limitations": ["Research-only L0 illustrations; not validated design inputs; NOT_RELEASED."],
        }
        foil_scan = {
            "schema_version": "1.0",
            "scan_id": "femm_ac_foil_scan_v014",
            "status": "VERIFIED_LIVE_AC",
            "metadata": {"timestamps_utc": {"started": "2026-12-28T05:27:30+00:00", "finished": "2026-12-28T05:28:06+00:00", "elapsed_s": 35.81}},
            "cases": [
                {
                    "case_id": "w5mm_t0p1mm_f100khz",
                    "frequency_hz": 100000.0,
                    "frequency_khz": 100.0,
                    "width_mm": 5.0,
                    "thickness_mm": 0.1,
                    "r_dc_ohm": 0.03448,
                    "r_ac_ohm": 0.040411858,
                    "r_ac_over_r_dc": 1.17204,
                    "checks": {"passed": True},
                },
                {
                    "case_id": "w20mm_t0p5mm_f400khz",
                    "frequency_hz": 400000.0,
                    "frequency_khz": 400.0,
                    "width_mm": 20.0,
                    "thickness_mm": 0.5,
                    "r_dc_ohm": 0.003448,
                    "r_ac_ohm": 0.0142676,
                    "r_ac_over_r_dc": 4.13795,
                    "checks": {"passed": True},
                },
            ],
            "summary": {
                "cases_recorded": 18,
                "cases_solved": 18,
                "cases_passed_checks": 18,
                "r_ac_over_r_dc": {
                    "overall": {"min": 1.1720376576, "max": 4.1379489226},
                    "by_frequency_khz": {
                        "100": {"min": 1.1720376576, "max": 2.1149116823},
                        "400": {"min": 1.4591738532, "max": 4.1379489226},
                    },
                },
                "trends": {
                    "width_ordering": {
                        "pairs_checked": 12,
                        "pairs_ordered": 0,
                        "all_ok": False,
                        "pre_registered_hypothesis": "narrower foil -> larger or equal edge crowding",
                    },
                    "frequency_monotonic": {"pairs_checked": 9, "pairs_satisfied": 9, "all_ok": True},
                },
                "baseline_v013_overlap": {"max_abs_rel_diff": 0.0041001878},
                "mesh": {"cases": 18, "nodes_min": 7376, "nodes_max": 38317},
                "limitations": ["Single fixed copper mesh; width trends include fixed-box geometry."],
            },
            "raw_cleanup": {
                "file_count": 36,
                "total_bytes": 49219197,
                "all_deleted": True,
                "completed": True,
                "status": "deleted_after_hash_manifest",
            },
            "errors": [],
            "limitations": ["Single fixed copper mesh."],
        }
        airbox = {
            "schema_version": "1.0",
            "study_id": "femm_ac_airbox_sensitivity_v015",
            "status": "VERIFIED_LIVE_AC",
            "metadata": {
                "timestamps_utc": {"started": "2026-12-28T12:30:19+00:00", "finished": "2026-12-28T12:31:50+00:00", "elapsed_s": 91.39},
                "solver": {"name": "FEMM 4.2 22Oct2023", "pyfemm_version": "0.1.4", "tier_tag": "L2_FEMM_2D_AC_AIRBOX_SENSITIVITY"},
            },
            "cases": [
                {"case_id": "w5mm_t0p5mm_f400khz", "frequency_hz": 400000.0},
                {"case_id": "w20mm_t0p5mm_f400khz", "frequency_hz": 400000.0},
                {"case_id": "w5mm_t0p5mm_f100khz", "frequency_hz": 100000.0},
                {"case_id": "w20mm_t0p5mm_f100khz", "frequency_hz": 100000.0},
            ],
            "summary": {
                "cases_planned": 4,
                "solves_planned": 12,
                "solves_recorded": 12,
                "solves_solved": 12,
                "solves_passed_checks": 12,
                "box_chain": [{"box_id": "box30x20"}, {"box_id": "box60x40"}, {"box_id": "box80x50"}],
                "box_sensitivity": {
                    "expanded_vs_standard": {
                        "max_abs_rel_change_r_ac": 0.0077138999,
                        "max_abs_rel_change_r_ac_case": "w5mm_t0p5mm_f400khz",
                        "any_abs_gt_minor": False,
                        "any_abs_gt_material": False,
                    },
                    "extra_large_vs_standard": {
                        "max_abs_rel_change_r_ac": 0.0085921458,
                        "any_abs_gt_minor": False,
                        "any_abs_gt_material": False,
                    },
                    "extra_large_vs_expanded": {"max_abs_rel_change_r_ac": 0.006599502},
                },
                "width_trend": {
                    "width_trend_robust_to_airbox": True,
                    "v014": {"pairs_checked": 2, "pairs_wider_higher": 2, "all_pairs_wider_higher": True},
                },
                "standard_vs_v014": {"max_abs_rel_diff_r_ac": 0.0},
                "checks": {
                    "max_kcl_current_residual_rel": 0.0,
                    "max_kcl_block_current_residual_rel": 6.3e-11,
                    "max_power_identity_rel": 3.7e-9,
                    "all_solved_runs_passed": True,
                },
                "mesh": {"solves": 12, "nodes_min": 12911, "nodes_max": 52711},
                "limitations": ["Only 4 representative cases; open air box; NOT_RELEASED."],
            },
            "raw_cleanup": {
                "file_count": 24,
                "total_bytes": 58469068,
                "all_deleted": True,
                "completed": True,
                "status": "deleted_after_hash_manifest",
            },
            "errors": [],
        }
        mesh_conv = {
            "schema_version": "1.0",
            "study_id": "femm_ac_mesh_convergence_v015",
            "status": "VERIFIED_LIVE_AC",
            "metadata": {"timestamps_utc": {"started": "2026-12-28T12:26:20+00:00", "finished": "2026-12-28T12:28:32+00:00"}},
            "cases": [
                {"case_id": "w10mm_t0p5mm_f400khz", "frequency_hz": 400000.0},
                {"case_id": "w5mm_t0p5mm_f400khz", "frequency_hz": 400000.0},
            ],
            "summary": {
                "cases": 2,
                "cases_converged": 2,
                "cases_mesh_refinement_effective": 2,
                "all_cases_converged": True,
                "all_cases_mesh_refinement_effective": True,
                "convergence_threshold_rel": 0.01,
                "max_finest_two_abs_rel_change": 0.0026008843,
                "by_case": {
                    "w10mm_t0p5mm_f400khz": {
                        "levels_planned": 4,
                        "levels_recorded": 4,
                        "levels_solved": 4,
                        "levels_valid": 4,
                        "mesh_copper_levels_mm": [0.03, 0.02, 0.012, 0.008],
                        "nodes": [12097, 21336, 48266, 98060],
                        "elements": [23947, 42424, 96281, 195873],
                        "r_ac_ohm": [0.012855, 0.012832, 0.012786, 0.012752],
                        "finest_two_from_mesh_mm": 0.012,
                        "finest_two_to_mesh_mm": 0.008,
                        "finest_two_abs_rel_change": 0.0026008843,
                        "converged": True,
                        "mesh_refinement_effective": True,
                    },
                    "w5mm_t0p5mm_f400khz": {
                        "levels_planned": 4,
                        "levels_recorded": 4,
                        "levels_solved": 4,
                        "levels_valid": 4,
                        "finest_two_abs_rel_change": 0.0014985044,
                        "converged": True,
                        "mesh_refinement_effective": True,
                    },
                },
                "checks": {
                    "max_kcl_current_residual_rel": 0.0,
                    "max_kcl_block_current_residual_rel": 1.2e-10,
                    "max_power_identity_rel": 2.0e-9,
                    "all_solved_levels_passed": True,
                },
                "limitations": ["Copper mesh only, 2 cases; NOT_RELEASED."],
            },
            "raw_cleanup": {
                "file_count": 16,
                "total_bytes": 42096862,
                "all_deleted": True,
                "completed": True,
                "status": "deleted_after_hash_manifest",
            },
            "errors": [],
        }
        multilayer = {
            "schema_version": "1.0",
            "scan_id": "femm_ac_multilayer_scan_v015",
            "status": "VERIFIED_LIVE_AC",
            "metadata": {"timestamps_utc": {"started": "2026-12-28T12:35:31+00:00", "finished": "2026-12-28T12:37:06+00:00"}},
            "cases": [
                {"case_id": "b100", "frequency_hz": 100000.0},
                {"case_id": "i100", "frequency_hz": 100000.0},
                {"case_id": "b400", "frequency_hz": 400000.0},
            ],
            "summary": {
                "cases_recorded": 6,
                "cases_solved": 6,
                "cases_passed_checks": 6,
                "comparison": {
                    "by_frequency_khz": {
                        "100": {
                            "femm": {
                                "block": {"f_r_total": 4.9783524406, "r_ac_total_ohm": 0.068661, "p_total_w": 0.008582},
                                "interleaved": {"f_r_total": 1.8811764063, "r_ac_total_ohm": 0.025945, "p_total_w": 0.003243},
                                "interleaved_reduction_pct": 62.212872,
                            },
                            "dowell": {
                                "block": {"f_r_total": 7.1008298318},
                                "interleaved": {"f_r_total": 2.355338942},
                                "interleaved_reduction_pct": 66.830089,
                            },
                        },
                        "400": {
                            "femm": {
                                "block": {"f_r_total": 11.187665268, "r_ac_total_ohm": 0.1543, "p_total_w": 0.019288},
                                "interleaved": {"f_r_total": 4.0162515298, "r_ac_total_ohm": 0.0554, "p_total_w": 0.00666},
                                "interleaved_reduction_pct": 64.101075,
                            },
                            "dowell": {
                                "block": {"f_r_total": 14.501471182},
                                "interleaved": {"f_r_total": 4.78456539},
                                "interleaved_reduction_pct": 67.006345,
                            },
                        },
                    },
                    "topology_trend": {"femm_interleaved_lower_all": True},
                },
                "mesh_check": {
                    "frequency_khz": 100.0,
                    "tolerance": 0.03,
                    "all_within_limit": True,
                    "pairs": [
                        {
                            "max_abs_rel_diff_per_layer_r_ac": 0.0024210619,
                            "rel_diff_r_ac_total_coarse_vs_fine": 0.002215294,
                        }
                    ],
                },
                "checks": {
                    "max_current_residual_rel": 0.0,
                    "max_power_identity_total_rel": 2.4e-10,
                    "all_solved_cases_passed": True,
                    "all_per_layer_loss_positive": True,
                },
                "limitations": ["Open coreless 4-layer 2-D probe; NOT_RELEASED."],
            },
            "raw_cleanup": {
                "file_count": 12,
                "total_bytes": 56406826,
                "all_deleted": True,
                "completed": True,
                "manifest_complete": True,
                "status": "deleted_after_hash_manifest",
                "prior_failed_attempts": [
                    {
                        "attempt": "second full run; MemoryError during manifest collection after solves",
                        "file_count": 12,
                        "total_bytes": 56406826,
                        "all_deleted": True,
                    }
                ],
            },
            "errors": [],
        }
        two_foil = {
            "schema_version": "1.0",
            "record_id": "femm_ac_two_foil_proximity_v015",
            "kind": "femm_2d_ac_two_foil_proximity_vs_maxwell_3d_and_1d",
            "hardware_release_status": "NOT_RELEASED",
            "status": "VERIFIED_LIVE_AC_2D_TWO_FOIL",
            "timestamps_utc": {"started": "2026-12-28T12:12:00+00:00", "finished": "2026-12-28T12:20:00+00:00", "elapsed_s": 480.0},
            "solver": {"name": "FEMM 4.2 22Oct2023", "pyfemm_version": "0.1.4", "tier_tag": "L2_FEMM_2D_AC_TWO_FOIL"},
            "cases": [{} for _ in range(6)],
            "maxwell_3d_comparison": {
                "rows": [
                    {
                        "frequency_hz": 100000.0,
                        "femm_case_id": "ac_100khz_fine",
                        "femm_2d_per_foil": {
                            "r_ac_over_r_dc": 1.9250285744,
                            "r_ac_mean_ohm": 0.00026549994,
                            "r_dc_analytic_ohm": 0.00013792,
                        },
                        "maxwell_3d_per_foil": {
                            "r_ac_ohm": 0.00026163952,
                            "r_dc_ohm": 0.00013793103,
                            "r_ac_over_r_dc": 1.8968865207,
                            "source_status": "VERIFIED_LIVE",
                        },
                        "femm_vs_maxwell_3d": {"r_ac_over_r_dc_rel_diff": 0.0148359184, "within_10pct": True},
                    },
                    {
                        "frequency_hz": 400000.0,
                        "femm_case_id": "ac_400khz_fine",
                        "femm_2d_per_foil": {
                            "r_ac_over_r_dc": 4.0158114889,
                            "r_ac_mean_ohm": 0.00055346,
                            "r_dc_analytic_ohm": 0.00013792,
                        },
                        "maxwell_3d_per_foil": {
                            "r_ac_ohm": 0.00057695356,
                            "r_dc_ohm": 0.00013793103,
                            "r_ac_over_r_dc": 4.1829132948,
                            "source_status": "VERIFIED_LIVE",
                        },
                        "femm_vs_maxwell_3d": {"r_ac_over_r_dc_rel_diff": -0.0399486659, "within_10pct": True},
                    },
                ],
                "summary": {
                    "max_abs_rel_diff_femm_vs_maxwell_r_ac_over_r_dc": 0.0399486659,
                    "within_10pct_both_frequencies": True,
                    "max_abs_rel_diff_femm_vs_dowell_m1": 0.18269573,
                },
            },
            "validation_checks": [
                {"name": "dc_0hz_fine_kcl_circuit_current", "gating": True, "passed": True, "value": 0.0},
                {"name": "ac_100khz_fine_power_identity_total", "gating": True, "passed": True, "value": 7.8e-11},
            ],
            "raw_cleanup": {
                "file_count": 12,
                "total_bytes": 28181610,
                "all_deleted": True,
                "status": "deleted_after_hash_manifest",
            },
            "errors": [],
            "limitations": ["2-D planar two-foil only; no 3-D terminations; NOT_RELEASED."],
        }
        plecs_attempt = {
            "schema_version": "plecs_live_attempt_summary_v015",
            "generated_at": "2026-12-28T12:34:48+00:00",
            "capability": "M09_PLECS",
            "generator": "scripts/run_plecs_live_probe.py + scripts/run_plecs_llc_sim.py",
            "scope_note": "Real localhost XML-RPC attempts; no waveforms returned; source model untouched.",
            "transport_probe": {
                "port_listening": True,
                "port_state": "LISTENING",
                "method": "plecs.get",
                "connected": True,
                "response_received": True,
                "http_status": 200,
                "fault_code": -32500,
                "fault_string": "Invalid component path",
                "live_simulation_executed": False,
            },
            "runs": [
                {
                    "file": "llc_sim_run_v015.json",
                    "run_id": "r1",
                    "generated_at": "2026-12-28T12:31:18+00:00",
                    "status": "FAILED",
                    "block_code": "FAILED_RPC_SIMULATE",
                    "error": "plecs.simulate failed: XML-RPC fault -34000: Simulation exceeded maximum runtime of 75 seconds.",
                    "live_simulation_executed": False,
                    "simulation_result_received": False,
                    "solver_timeout_s": 75.0,
                    "sim_rpc_timeout_s": 95.0,
                    "source_unchanged": True,
                    "cleanup": {
                        "deleted": True,
                        "deleted_total_bytes": 100912,
                        "deleted_files": [{"size_bytes": 100912}],
                        "error": None,
                    },
                },
                {
                    "file": "llc_sim_run_partial_v015.json",
                    "run_id": "r2",
                    "generated_at": "2026-12-28T12:33:29+00:00",
                    "status": "FAILED",
                    "block_code": "FAILED_RPC_SIMULATE",
                    "error": "plecs.simulate failed: XML-RPC fault -34000: Simulation exceeded maximum runtime of 45 seconds.",
                    "live_simulation_executed": False,
                    "simulation_result_received": False,
                    "solver_timeout_s": 45.0,
                    "sim_rpc_timeout_s": 65.0,
                    "source_unchanged": True,
                    "simulation_window": {
                        "start_time_s": 0.0,
                        "time_span_s": 0.005,
                        "stop_time_s": 0.005,
                        "covers_full_model_header_window": False,
                    },
                    "cleanup": {
                        "deleted": True,
                        "deleted_total_bytes": 100912,
                        "deleted_files": [{"size_bytes": 100912}],
                        "error": None,
                    },
                },
            ],
            "overall": {
                "live_simulation_executed": False,
                "simulation_result_received": False,
                "simulation_status": "FAILED",
                "physical_verification": "UNVERIFIED",
                "hardware_release": "NOT_RELEASED",
                "real_errors": [
                    "plecs.simulate fault -34000: Simulation exceeded maximum runtime of 75 seconds (full 0.475 s header window).",
                    "plecs.simulate fault -34000: Simulation exceeded maximum runtime of 45 seconds (5 ms partial window).",
                ],
                "full_window_s": 0.475,
                "partial_window_tried_s": 0.005,
                "total_plecs_wall_wait_s": 123.488,
                "model_source_sha256": "abc",
                "model_source_sha256_now": "abc",
                "temp_leftover_dirs": [],
            },
        }
        return {
            "artifacts/maxwell_via3d/via3d_live_summary.json": via_live,
            "artifacts/maxwell_via3d_validation/via3d_validation_summary.json": via_validation,
            "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json": via_validation_v016,
            "artifacts/validation/maxwell_via_validation_summary.json": via_validator,
            "artifacts/validation/ac_model_comparison_v015.json": ac_comparison,
            "artifacts/validation/dowell_vs_femm_ac_scan_v015.json": dowell,
            "artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json": ood,
            "artifacts/analytical/core_loss_examples_v015.json": core_loss,
            "artifacts/data_factory/femm_ac_probe/foil_scan_v014.json": foil_scan,
            "artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json": airbox,
            "artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json": mesh_conv,
            "artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json": multilayer,
            "artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json": two_foil,
            "artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json": plecs_attempt,
        }

    # ------------------------------------------------------------------
    def test_v015_artifacts_present_classification_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pmdos_summary_v015_present_") as td:
            root = Path(td)
            for rel, payload in self._v015_present_fixture().items():
                _write(root, rel, payload)
            # Underlying PLECS run files: their cleanup bytes are aggregated by
            # the attempt summary and must not be counted twice.
            _write(
                root,
                "artifacts/plecs_live/llc_sim_run_v015.json",
                {
                    "status": "FAILED",
                    "live_simulation_executed": False,
                    "error": "timeout",
                    "cleanup": {"deleted": True, "deleted_total_bytes": 100912, "deleted_files": [{}]},
                },
            )
            _write(
                root,
                "artifacts/plecs_live/llc_sim_run_partial_v015.json",
                {
                    "status": "FAILED",
                    "live_simulation_executed": False,
                    "error": "timeout",
                    "cleanup": {"deleted": True, "deleted_total_bytes": 100912, "deleted_files": [{}]},
                },
            )
            proc = _run(root)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = _load(root)
            self.assert_summary_schema(summary)
            items = _items_by_path(summary)
            self.assertEqual(list(root.rglob("*.tmp")), [])

            # --- Maxwell 3D 2via V0.1.4 single solve: stays UNVERIFIED
            live = items["artifacts/maxwell_via3d/via3d_live_summary.json"]
            self.assertEqual(live["kind"], "maxwell_via3d_live")
            self.assertEqual(live["status"], "UNVERIFIED")
            lm = live["metrics"]
            self.assertIs(lm["solved"], True)
            self.assertIs(lm["verified_live"], False)
            self.assertAlmostEqual(lm["r_ac_ohm"], 0.002416328138)
            self.assertAlmostEqual(lm["raw_solid_loss_w"], 0.001208164069)
            self.assertAlmostEqual(lm["r_ac_over_r_dc_naive"], 0.9623698658, places=6)
            self.assertEqual(lm["frequencies_hz"], [100000.0])
            self.assertEqual(lm["mesh"]["total_mesh_elements"], 179101)
            self.assertEqual(lm["mesh"]["top_copper_tets"], 31085)
            self.assertEqual(lm["mesh"]["adaptive_passes"], 2)
            self.assertIs(lm["mesh"]["mesh_convergence_study_performed"], False)
            self.assertEqual(lm["failed_postchecks"], [])
            self.assertEqual(len(lm["postchecks_not_performed"]), 3)
            self.assertEqual(lm["cleanup_record"]["files"], 40)
            self.assertEqual(lm["cleanup_record"]["bytes"], 268257419)
            self.assertIs(lm["cleanup_record"]["ok"], True)
            self.assertEqual(lm["timestamps"]["generated_at_utc"], "2026-12-28T05:18:43+00:00")
            self.assertTrue(any("未完成后验" in n for n in live["notes"]))
            self.assertTrue(any("UNVERIFIED_LIVE" in n for n in live["notes"]))

            # --- Maxwell 3D 2via V0.1.5 validation campaign: FAILED, never upgraded
            val = items["artifacts/maxwell_via3d_validation/via3d_validation_summary.json"]
            self.assertEqual(val["kind"], "maxwell_via3d_validation")
            self.assertEqual(val["status"], "UNVERIFIED")
            vm = val["metrics"]
            self.assertEqual(vm["record_status"], "FAILED")
            self.assertIs(vm["campaign_complete"], True)
            self.assertEqual(vm["cases_executed"], 4)
            self.assertEqual(vm["cases_solved"], 1)
            self.assertEqual(vm["cases_failed"], 3)
            self.assertEqual(len(vm["failure_reasons"]), 3)
            joined = " ".join(vm["failure_reasons"])
            self.assertIn("3dedy", joined)
            self.assertIn("Memory allocation error", joined)
            self.assertIs(vm["reproducibility"]["passed"], True)
            self.assertAlmostEqual(vm["reproducibility"]["repro_r_ac_mohm"], 2.416328138)
            self.assertEqual(vm["reproducibility"]["relative_difference"], 0.0)
            self.assertIs(vm["mesh_convergence"]["all_passed"], False)
            self.assertIs(vm["frequency_trend"]["passed"], False)
            self.assertEqual(vm["cleanup_record"]["files"], 89)
            self.assertEqual(vm["cleanup_record"]["bytes"], 268629673)
            self.assertTrue(any("FAILED" in n for n in val["notes"]))
            self.assertTrue(any("不得声称收敛" in n for n in val["notes"]))

            # --- V0.1.6 validation summary: skipped cases are not counted as failures
            val16 = items["artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json"]
            self.assertEqual(val16["status"], "UNVERIFIED")
            self.assertEqual(val16["metrics"]["cases_not_run"], 1)
            self.assertEqual(val16["metrics"]["cases_failed"], 0)
            self.assertIsNone(val16["metrics"]["failure_reasons"])
            self.assertTrue(any("未运行/跳过" in n for n in val16["notes"]))
            self.assertEqual(val16["metrics"]["cleanup_record"]["bytes"], 1000)

            # --- Independent via validator summary: overall FAILED
            vs = items["artifacts/validation/maxwell_via_validation_summary.json"]
            self.assertEqual(vs["kind"], "maxwell_via_validation_summary")
            self.assertEqual(vs["status"], "UNVERIFIED")
            vsm = vs["metrics"]
            self.assertEqual(vsm["overall_status"], "FAILED")
            self.assertEqual(vsm["counts"], {"verified": 0, "unverified_live": 1, "failed": 1, "auxiliary": 0, "total": 2})
            self.assertEqual(vsm["problems_count"], 6)
            self.assertEqual([f["status"] for f in vsm["files"]], ["UNVERIFIED_LIVE", "FAILED"])
            self.assertEqual(vsm["files"][1]["errors"], ["campaign_cases_status: one or more cases FAILED"])
            self.assertTrue(any("FAILED" in n for n in vs["notes"]))

            # --- Cross-model comparison: auxiliary record whose own evidence says VERIFIED
            ac = items["artifacts/validation/ac_model_comparison_v015.json"]
            self.assertEqual(ac["kind"], "ac_model_comparison")
            self.assertEqual(ac["status"], "VERIFIED")
            acm = ac["metrics"]
            self.assertEqual(acm["matched_count"], 4)
            self.assertAlmostEqual(acm["max_relative_difference"], 0.0410521353)
            self.assertAlmostEqual(acm["mean_absolute_relative_difference"], 0.0248762877)
            self.assertEqual(acm["checks_total"], 2)
            self.assertEqual(acm["checks_gating_total"], 1)
            self.assertIsNone(acm["checks_failed"])
            self.assertEqual(acm["unmatched"]["count"], 50)
            self.assertEqual(acm["one_d_applicability"]["bracket"]["between_count"], 10)
            self.assertAlmostEqual(acm["matched_comparisons"][0]["rel_diff_pct"], 4.1052, places=3)
            self.assertTrue(any("非新求解" in n for n in ac["notes"]))

            # --- Dowell offline comparison: completed but kept UNVERIFIED
            dw = items["artifacts/validation/dowell_vs_femm_ac_scan_v015.json"]
            self.assertEqual(dw["kind"], "dowell_femm_comparison")
            self.assertEqual(dw["status"], "UNVERIFIED")
            dwm = dw["metrics"]
            self.assertEqual(dwm["status_texts"], ["COMPLETED"])
            self.assertEqual(dwm["cases_total"], 18)
            self.assertAlmostEqual(dwm["overall"]["vs_symmetric_1d"]["mean_signed_rel_err"], 0.5721)
            self.assertAlmostEqual(dwm["overall"]["vs_dowell_m1"]["mean_signed_rel_err"], 0.03698)
            self.assertEqual(dwm["overall"]["between_1d_refs_count"], 10)
            self.assertEqual(dwm["overall"]["above_both_count"], 8)
            self.assertEqual(dwm["trends"]["width"]["pairs_increasing_f_r_femm_2d"], 12)
            self.assertTrue(any("离线" in n for n in dw["notes"]))

            # --- OOD family gate check: VERIFIED_OOD_REJECTED with real FEMM target
            ood = items["artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json"]
            self.assertEqual(ood["kind"], "ood_family_check")
            self.assertEqual(ood["status"], "VERIFIED")
            om = ood["metrics"]
            self.assertIs(om["fallback_to_real_simulation"], True)
            self.assertEqual(om["decision"], "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION")
            self.assertIs(om["feature_domain"]["in_domain"], False)
            self.assertAlmostEqual(om["feature_domain"]["outside_z"], 1.46212)
            self.assertIs(om["raw_param_domain"]["in_domain"], False)
            self.assertAlmostEqual(om["k_geom_target_femm"], 1.3292600517)
            self.assertAlmostEqual(om["hard_prediction_rel_error_pct"], 7.59339)
            self.assertIs(om["would_be_used"], False)
            self.assertEqual(om["cleanup_record"]["files"], 3)
            self.assertEqual(om["cleanup_record"]["bytes"], 457145)
            self.assertTrue(any("仅观察" in n for n in ood["notes"]))

            # --- Core loss examples: L0 illustration only, always UNVERIFIED
            cl = items["artifacts/analytical/core_loss_examples_v015.json"]
            self.assertEqual(cl["kind"], "core_loss_examples")
            self.assertEqual(cl["status"], "UNVERIFIED")
            self.assertEqual(cl["metrics"]["summary"]["total"], 6)
            self.assertEqual(cl["metrics"]["summary"]["computed_in_domain"], 3)
            self.assertEqual(cl["metrics"]["dataset"]["record_count"], 41)
            self.assertTrue(any("非验证" in n for n in cl["notes"]))

            # --- FEMM AC V0.1.4/V0.1.5 studies
            fs = items["artifacts/data_factory/femm_ac_probe/foil_scan_v014.json"]
            self.assertEqual(fs["status"], "VERIFIED")
            self.assertEqual(fs["metrics"]["subkind"], "foil_scan_v014")
            self.assertEqual(fs["metrics"]["key_results"]["width_trend"]["pairs_checked"], 12)
            self.assertEqual(fs["metrics"]["key_results"]["width_trend"]["wider_higher_pairs"], 12)
            self.assertEqual(fs["metrics"]["key_results"]["width_trend"]["narrower_higher_pairs"], 0)
            self.assertEqual(
                fs["metrics"]["key_results"]["r_ac_over_r_dc_range_by_frequency_khz"]["400"],
                [1.4591738532, 4.1379489226],
            )
            self.assertAlmostEqual(fs["metrics"]["r_ac_ohm"], 0.040411858)
            self.assertEqual(fs["metrics"]["cleanup_record"]["bytes"], 49219197)

            ab = items["artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json"]
            self.assertEqual(ab["status"], "VERIFIED")
            self.assertEqual(ab["metrics"]["subkind"], "airbox_sensitivity_v015")
            abk = ab["metrics"]["key_results"]
            self.assertEqual(abk["solves_solved"], 12)
            self.assertAlmostEqual(abk["expanded_60x40_max_abs_rel_change_r_ac"], 0.0077138999)
            self.assertAlmostEqual(abk["extra_large_80x50_max_abs_rel_change_r_ac"], 0.0085921458)
            self.assertIs(abk["width_trend_robust_to_airbox"], True)
            self.assertEqual(ab["metrics"]["cleanup_record"]["bytes"], 58469068)

            mc = items["artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json"]
            self.assertEqual(mc["status"], "VERIFIED")
            self.assertEqual(mc["metrics"]["subkind"], "mesh_convergence_v015")
            mck = mc["metrics"]["key_results"]
            self.assertEqual(mck["cases_converged"], 2)
            self.assertAlmostEqual(mck["max_finest_two_abs_rel_change"], 0.0026008843)
            self.assertEqual(len(mck["by_case"]), 2)
            self.assertEqual(mc["metrics"]["cleanup_record"]["bytes"], 42096862)

            ml = items["artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json"]
            self.assertEqual(ml["status"], "VERIFIED")
            self.assertEqual(ml["metrics"]["subkind"], "multilayer_scan_v015")
            mlk = ml["metrics"]["key_results"]
            self.assertAlmostEqual(mlk["f_r_by_frequency_khz"]["100"]["femm_block_f_r"], 4.9783524406)
            self.assertAlmostEqual(mlk["f_r_by_frequency_khz"]["100"]["femm_interleaved_f_r"], 1.8811764063)
            self.assertAlmostEqual(mlk["f_r_by_frequency_khz"]["400"]["femm_block_f_r"], 11.187665268)
            self.assertEqual(mlk["mesh_check"]["all_within_limit"], True)
            self.assertEqual(ml["metrics"]["cleanup_record"]["bytes"], 56406826)
            self.assertEqual(ml["metrics"]["cleanup_record"]["prior_attempts_bytes"], 56406826)
            self.assertAlmostEqual(ml["metrics"]["cleanup_record"]["prior_attempts_bytes"], 56406826)
            self.assertTrue(any("MemoryError" in n for n in ml["notes"]))

            tf = items["artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json"]
            self.assertEqual(tf["status"], "VERIFIED")
            self.assertEqual(tf["metrics"]["subkind"], "two_foil_proximity_v015")
            tfk = tf["metrics"]["key_results"]
            self.assertEqual(len(tfk["maxwell_comparison"]), 2)
            self.assertAlmostEqual(tfk["maxwell_comparison"][0]["rel_diff_pct"], 1.4836, places=3)
            self.assertAlmostEqual(tfk["maxwell_comparison"][1]["rel_diff_pct"], -3.9949, places=3)
            self.assertIs(tfk["within_10pct_both_frequencies"], True)
            self.assertEqual(tf["metrics"]["validation_checks_total"], 2)
            self.assertEqual(tf["metrics"]["cleanup_record"]["bytes"], 28181610)

            # --- PLECS live attempt summary: UNVERIFIED/FAILED, cleanup aggregated once
            pl = items["artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json"]
            self.assertEqual(pl["kind"], "plecs_live_attempt_summary")
            self.assertEqual(pl["status"], "UNVERIFIED")
            plm = pl["metrics"]
            self.assertIs(plm["live_simulation_executed"], False)
            self.assertIs(plm["simulation_result_received"], False)
            self.assertEqual(plm["simulation_status"], "FAILED")
            self.assertEqual(plm["physical_verification"], "UNVERIFIED")
            self.assertEqual(plm["hardware_release"], "NOT_RELEASED")
            self.assertEqual(len(plm["failure_reasons"]), 2)
            self.assertIn("75 seconds", plm["failure_reasons"][0])
            self.assertIn("45 seconds", plm["failure_reasons"][1])
            self.assertEqual(plm["solver_timeouts_s"], [75.0, 45.0])
            self.assertEqual(plm["runs_count"], 2)
            self.assertEqual(plm["transport_probe"]["http_status"], 200)
            self.assertEqual(plm["cleanup_record"]["files"], 2)
            self.assertEqual(plm["cleanup_record"]["bytes"], 201824)
            self.assertIs(plm["cleanup_record"]["ok"], True)
            self.assertIs(plm["model_source_unchanged"], True)
            self.assertTrue(any("-34000" in n or "XML-RPC" in n for n in pl["notes"]))

            # cleanup_summary: every item counted once, PLECS run duplicates excluded
            cs = summary["cleanup_summary"]
            expected_cleanup = {
                "artifacts/maxwell_via3d/via3d_live_summary.json": 268257419,
                "artifacts/maxwell_via3d_validation/via3d_validation_summary.json": 268629673,
                "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json": 1000,
                "artifacts/data_factory/femm_ac_probe/foil_scan_v014.json": 49219197,
                "artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json": 58469068,
                "artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json": 42096862,
                "artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json": 56406826,
                "artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json": 28181610,
                "artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json": 457145,
                "artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json": 201824,
            }
            rows_by_path = {r["path"]: r for r in cs["items"]}
            self.assertEqual(set(rows_by_path), set(expected_cleanup))
            for path, nbytes in expected_cleanup.items():
                self.assertEqual(rows_by_path[path]["bytes"], nbytes, path)
            self.assertEqual(cs["total_bytes"], sum(expected_cleanup.values()))
            self.assertEqual(cs["total_files"], 40 + 89 + 41 + 36 + 24 + 16 + 12 + 12 + 3 + 2)
            self.assertEqual(cs["prior_attempts_bytes"], 56406826)
            self.assertEqual(cs["prior_attempts_files"], 12)
            self.assertEqual(
                cs["excluded_aggregate_source_paths"],
                [
                    "artifacts/plecs_live/llc_sim_run_partial_v015.json",
                    "artifacts/plecs_live/llc_sim_run_v015.json",
                ],
            )
            self.assertIs(cs["all_records_ok"], True)

            # Verified metric list only contains VERIFIED artifacts
            verified_paths = {it["path"] for it in summary["items"] if it["status"] == "VERIFIED"}
            for entry in summary["verified_metric_list"]:
                self.assertIn(entry["path"], verified_paths)
            vm_names = {(e["path"], e["metric"]): e["value"] for e in summary["verified_metric_list"]}
            self.assertAlmostEqual(
                vm_names[("artifacts/validation/ac_model_comparison_v015.json", "max_relative_difference")],
                0.0410521353,
            )
            self.assertAlmostEqual(
                vm_names[("artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json", "k_geom_target_femm")],
                1.3292600517,
            )
            self.assertIn(
                ("artifacts/data_factory/femm_ac_probe/foil_scan_v014.json", "width_trend"),
                vm_names,
            )
            for p in (
                "artifacts/maxwell_via3d/via3d_live_summary.json",
                "artifacts/maxwell_via3d_validation/via3d_validation_summary.json",
                "artifacts/validation/maxwell_via_validation_summary.json",
                "artifacts/validation/dowell_vs_femm_ac_scan_v015.json",
                "artifacts/analytical/core_loss_examples_v015.json",
                "artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json",
            ):
                self.assertFalse(any(e["path"] == p for e in summary["verified_metric_list"]), p)

            # Markdown contains new sections/rows and does not hide failures
            md = (root / OUT_MD).read_text(encoding="utf-8")
            for heading in ("## 1b.", "### 3b.", "## 4.", "## 5b.", "## 6. 未验证 / 缺失清单", "## 8. 清理汇总"):
                self.assertIn(heading, md)
            self.assertIn("| `artifacts/maxwell_via3d/via3d_live_summary.json` | UNVERIFIED |", md)
            self.assertIn("| `artifacts/maxwell_via3d_validation/via3d_validation_summary.json` | UNVERIFIED |", md)
            self.assertIn("| `artifacts/validation/maxwell_via_validation_summary.json` | UNVERIFIED |", md)
            self.assertIn("| `artifacts/validation/ac_model_comparison_v015.json` | VERIFIED |", md)
            self.assertIn("| `artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json` | UNVERIFIED |", md)
            self.assertIn("3dedy", md)
            self.assertIn("Memory allocation error", md)
            self.assertIn("NOT_RELEASED", md)

    # ------------------------------------------------------------------
    def test_v015_optional_missing_marked_not_available(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pmdos_summary_v015_missing_") as td:
            root = Path(td)
            # Empty dirs still yield NOT_FOUND placeholders, never exceptions.
            (root / "artifacts" / "maxwell_via3d_validation").mkdir(parents=True)
            (root / "artifacts" / "data_factory" / "femm_ac_probe").mkdir(parents=True)
            proc = _run(root)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = _load(root)
            self.assert_summary_schema(summary)
            items = _items_by_path(summary)
            expected_missing = {
                "artifacts/maxwell_via3d/via3d_live_summary.json",
                "artifacts/maxwell_via3d_validation/*.json",
                "artifacts/maxwell_via3d_validation_v016/*.json",
                "artifacts/maxwell_via3d_validation_v016_complete/*.json",
                "artifacts/data_factory/femm_ac_probe/*_v016.json",
                "artifacts/validation/maxwell_via_validation_summary.json",
                "artifacts/validation/maxwell_via_validation_v016_summary.json",
                "artifacts/validation/ac_model_comparison_v015.json",
                "artifacts/validation/dowell_vs_femm_ac_scan_v015.json",
                "artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json",
                "artifacts/analytical/core_loss_examples_v015.json",
            }
            for path in expected_missing:
                self.assertIn(path, items, path)
                it = items[path]
                self.assertEqual(it["status"], "NOT_FOUND", path)
                self.assertFalse(it["exists"], path)
                self.assertEqual(it["availability"], "NOT_AVAILABLE", path)
                self.assertTrue(any("NOT_AVAILABLE" in n for n in it["notes"]), path)
            self.assertEqual(summary["verified_metric_list"], [])
            self.assertEqual(summary["cleanup_summary"]["items_with_cleanup_record"], 0)
            self.assertEqual(summary["cleanup_summary"]["total_bytes"], 0)
            self.assertEqual(summary["cleanup_summary"]["total_files"], 0)
            md = (root / OUT_MD).read_text(encoding="utf-8")
            self.assertNotIn("| VERIFIED |", md)
            self.assertIn("NOT_AVAILABLE", md)
            self.assertIn("NOT_FOUND", md)
            self.assertEqual(list(root.rglob("*.tmp")), [])

    # ------------------------------------------------------------------
    def test_v015_corrupt_failed_and_unverified_claims_not_upgraded(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pmdos_summary_v015_corrupt_") as td:
            root = Path(td)
            _write(
                root,
                "artifacts/maxwell_via3d/via3d_live_summary.json",
                '{"status": "UNVERIFIED_LIVE", "r_ac_ohm": 0.0024',
            )
            _write(
                root,
                "artifacts/maxwell_via3d_validation/via3d_validation_summary.json",
                {
                    "status": "VERIFIED_LIVE",
                    "verified_live": True,
                    "verified_live_benchmark": True,
                    "campaign_complete": True,
                    "campaign": {"executed_case_count": 1, "solved_case_count": 0, "failed_case_count": 1},
                    "cases": [
                        {
                            "case_id": "bad_case",
                            "frequency_hz": 100000.0,
                            "case_status": "FAILED",
                            "solved": False,
                            "failure_reason": "boom",
                            "results": [],
                        }
                    ],
                    "mesh_convergence": {"all_passed": False, "per_frequency": {}},
                    "frequency_trend": {"passed": False, "direction": "none"},
                    "raw_cleanup_total": {"deleted_file_count": 1, "total_bytes_deleted": 10, "all_removed": True},
                    "process_cleanup": {"cleanup_ok": True, "leftover_pids": {}},
                },
            )
            _write(
                root,
                "artifacts/validation/maxwell_via_validation_summary.json",
                {
                    "overall_status": "VERIFIED",
                    "counts": {"verified": 1, "unverified_live": 0, "failed": 1, "auxiliary": 0, "total": 2},
                    "files": [],
                    "problems": ["still failed"],
                },
            )
            _write(
                root,
                "artifacts/validation/ac_model_comparison_v015.json",
                {
                    "status": "VERIFIED",
                    "checks": [{"name": "gating_check", "gating": True, "passed": False}],
                    "matched_summary": {"count": 0},
                    "matched_comparisons": [],
                    "unmatched_summary": {"count": 1, "comparable_false_count": 1},
                },
            )
            _write(
                root,
                "artifacts/validation/dowell_vs_femm_ac_scan_v015.json",
                b"",
            )
            _write(
                root,
                "artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json",
                {
                    "status": "VERIFIED_OOD_REJECTED",
                    "ood_design": {"family": "r4_staggered"},
                    "femm_target": {
                        "status": "VERIFIED_LIVE_DC",
                        "converged": False,
                        "metrics": {"geometry_factor_total": 1.33},
                        "kcl": {"kcl_residual_pass": False, "current_residual_pass": False},
                    },
                    "v003_evaluation": {
                        "decision": "IN_DOMAIN_PREDICT",
                        "fallback_to_real_simulation": False,
                        "domain_gate_effective": False,
                        "feature_domain": {"in_domain": True, "outside_z": 0.1},
                        "raw_param_domain": {"in_domain": True, "outside": []},
                        "domain_gate_failure": True,
                        "hard_prediction_observation_only": {"k_geom_pred": 1.43, "would_be_used": True},
                    },
                },
            )
            _write(
                root,
                "artifacts/analytical/core_loss_examples_v015.json",
                {
                    "generated_by": "scripts/run_core_loss_examples.py",
                    "dataset": {"path": "datasets/core_loss/steinmetz_parameters_v013.jsonl", "record_count": 41},
                    "summary": {"total": 6, "all_outcomes_match_expectations": True},
                    "examples": [],
                },
            )
            _write(
                root,
                "artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json",
                {
                    "study_id": "femm_ac_airbox_sensitivity_v015",
                    "status": "VERIFIED_LIVE_AC",
                    "cases": [{"frequency_hz": 100000.0}],
                    "summary": {
                        "solves_planned": 12,
                        "solves_recorded": 11,
                        "solves_solved": 11,
                        "solves_passed_checks": 11,
                        "box_sensitivity": {"expanded_vs_standard": {"any_abs_gt_material": True}},
                        "width_trend": {"width_trend_robust_to_airbox": False},
                        "checks": {"all_solved_runs_passed": False},
                    },
                    "raw_cleanup": {"file_count": 12, "total_bytes": 10, "all_deleted": False},
                    "errors": [{"message": "one solve missing"}],
                },
            )
            _write(
                root,
                "artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json",
                {
                    "study_id": "femm_ac_mesh_convergence_v015",
                    "status": "VERIFIED_LIVE_AC",
                    "summary": {
                        "cases": 2,
                        "cases_converged": 1,
                        "all_cases_converged": False,
                        "all_cases_mesh_refinement_effective": False,
                        "convergence_threshold_rel": 0.01,
                        "max_finest_two_abs_rel_change": 0.05,
                        "by_case": {"c1": {"levels_planned": 4, "levels_valid": 2}},
                        "checks": {"all_solved_levels_passed": False},
                    },
                    "raw_cleanup": {"file_count": 8, "total_bytes": 100, "all_deleted": True},
                },
            )
            _write(
                root,
                "artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json",
                {
                    "scan_id": "femm_ac_multilayer_scan_v015",
                    "status": "VERIFIED_LIVE_AC",
                    "summary": {
                        "cases_recorded": 6,
                        "cases_solved": 5,
                        "cases_passed_checks": 5,
                        "mesh_check": {"all_within_limit": False},
                        "checks": {"all_solved_cases_passed": False},
                    },
                    "raw_cleanup": {"file_count": 10, "total_bytes": 10, "all_deleted": True},
                    "errors": ["one case failed"],
                },
            )
            _write(
                root,
                "artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json",
                {
                    "record_id": "femm_ac_two_foil_proximity_v015",
                    "status": "VERIFIED_LIVE_AC_2D_TWO_FOIL",
                    "cases": [{} for _ in range(6)],
                    "maxwell_3d_comparison": {"rows": [], "summary": {"within_10pct_both_frequencies": False}},
                    "validation_checks": [{"name": "bad_gate", "gating": True, "passed": False}],
                    "raw_cleanup": {"file_count": 12, "total_bytes": 10, "all_deleted": True},
                },
            )
            _write(
                root,
                "artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json",
                {
                    "probe_id": "femm_ac_1mhz_probe_v016",
                    "status": "VERIFIED_LIVE_AC_1MHZ",
                    "summary": {
                        "runs_planned": 12,
                        "runs_recorded": 0,
                        "runs_solved": 0,
                        "runs_passed_checks": 0,
                        "checks": {"all_solved_cases_passed": False},
                    },
                    "cases": [],
                    "errors": [{"stage": "session", "message": "FemmSession failure: TimeoutError: timed out waiting for FEMM lock"}],
                    "raw_cleanup": {"file_count": 0, "total_bytes": 0, "all_deleted": True, "completed": True},
                },
            )
            _write(
                root,
                "artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json",
                {
                    "schema_version": "plecs_live_attempt_summary_v015",
                    "overall": {
                        "live_simulation_executed": True,
                        "simulation_result_received": True,
                        "simulation_status": "SUCCEEDED",
                        "physical_verification": "UNVERIFIED",
                        "hardware_release": "NOT_RELEASED",
                        "real_errors": [],
                    },
                    "runs": [],
                },
            )
            proc = _run(root)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = _load(root)
            self.assert_summary_schema(summary)
            items = _items_by_path(summary)
            self.assertEqual(list(root.rglob("*.tmp")), [])

            trunc = items["artifacts/maxwell_via3d/via3d_live_summary.json"]
            self.assertEqual(trunc["status"], "UNVERIFIED")
            self.assertTrue(any("JSON 解析失败" in n for n in trunc["notes"]))

            expectations = {
                "artifacts/maxwell_via3d_validation/via3d_validation_summary.json": "boom",
                "artifacts/validation/maxwell_via_validation_summary.json": "problems",
                "artifacts/validation/ac_model_comparison_v015.json": "门控校验失败",
                "artifacts/validation/dowell_vs_femm_ac_scan_v015.json": "空文件",
                "artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json": "OOD",
                "artifacts/analytical/core_loss_examples_v015.json": "L0",
                "artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json": "求解/校验数量不完整",
                "artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json": "all_cases_converged",
                "artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json": "求解/校验数量不完整",
                "artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json": "门控校验未通过",
                "artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json": "errors",
                "artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json": "UNVERIFIED",
            }
            for path, expected_token in expectations.items():
                it = items[path]
                self.assertEqual(it["status"], "UNVERIFIED", path)
                joined_notes = " ".join(it["notes"])
                self.assertIn(expected_token, joined_notes, f"{path}: {joined_notes[:200]}")
                self.assertFalse(
                    any(e["path"] == path for e in summary["verified_metric_list"]), path
                )
            # Details preserved
            vsm = items["artifacts/validation/maxwell_via_validation_summary.json"]["metrics"]
            self.assertEqual(vsm["problems_count"], 1)
            acm = items["artifacts/validation/ac_model_comparison_v015.json"]["metrics"]
            self.assertEqual(acm["checks_gating_failed"], ["gating_check"])
            ab = items["artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json"]
            self.assertIs(ab["metrics"]["cleanup_ok"], False)
            self.assertIs(summary["cleanup_summary"]["all_records_ok"], False)
            pl = items["artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json"]["metrics"]
            self.assertEqual(pl["simulation_status"], "SUCCEEDED")
            self.assertEqual(pl["physical_verification"], "UNVERIFIED")
            # No VERIFIED rows at all in this corrupt/claims fixture
            self.assertEqual(summary["counts"]["verified"], 0)
            md = (root / OUT_MD).read_text(encoding="utf-8")
            self.assertIn("NOT_FOUND", md)
            self.assertIn("UNVERIFIED", md)
            for locked in (
                "artifacts/maxwell_via3d/via3d_live_summary.json",
                "artifacts/maxwell_via3d_validation/via3d_validation_summary.json",
                "artifacts/validation/maxwell_via_validation_summary.json",
                "artifacts/validation/ac_model_comparison_v015.json",
                "artifacts/validation/dowell_vs_femm_ac_scan_v015.json",
                "artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json",
                "artifacts/analytical/core_loss_examples_v015.json",
                "artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json",
                "artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json",
                "artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json",
                "artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json",
                "artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json",
                "artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json",
            ):
                self.assertNotIn(f"| `{locked}` | VERIFIED |", md, locked)
            self.assertIn("无（当前没有满足验证规则的新产出）", md)

    # ------------------------------------------------------------------
    def test_real_summary_consistency_read_only(self) -> None:
        """Committed real summary must match a fresh read-only regeneration.

        The script is run with --json-out/--md-out pointing to a temp directory
        and the real project root resolved from this test file (no absolute
        host path is embedded).  All scanned inputs and committed outputs are
        hash-checked before/after to prove the regeneration was read-only.
        """
        import hashlib

        committed_json_path = ROOT / OUT_JSON
        committed_md_path = ROOT / OUT_MD
        self.assertTrue(committed_json_path.is_file(), f"missing {OUT_JSON}")
        self.assertTrue(committed_md_path.is_file(), f"missing {OUT_MD}")
        committed = json.loads(committed_json_path.read_text(encoding="utf-8"))
        committed_md = committed_md_path.read_text(encoding="utf-8")
        self.assert_summary_schema(committed)
        self.assertEqual(committed.get("schema_version"), "new_data_summary_v1")
        self.assertIn("## 1b.", committed_md)
        self.assertIn("### 3b.", committed_md)
        self.assertIn("## 5b.", committed_md)
        self.assertIn("## 8. 清理汇总", committed_md)
        for it in committed["items"]:
            self.assertNotIn("\\", it["path"])
            self.assertFalse(it["path"].startswith("/"))
            self.assertNotIn(":", it["path"])

        def _sha256(path: Path) -> str:
            h = hashlib.sha256()
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            return h.hexdigest()

        watched: dict[Path, str] = {
            committed_json_path: _sha256(committed_json_path),
            committed_md_path: _sha256(committed_md_path),
        }
        for it in committed["items"]:
            if not it["exists"]:
                continue
            p = ROOT / it["path"]
            if p.is_file():
                watched[p] = _sha256(p)

        with tempfile.TemporaryDirectory(prefix="pmdos_summary_real_ro_") as td:
            tmp_json = Path(td) / "fresh.json"
            tmp_md = Path(td) / "fresh.md"
            proc = _run(ROOT, "--json-out", str(tmp_json), "--md-out", str(tmp_md))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            fresh = json.loads(tmp_json.read_text(encoding="utf-8"))
            fresh_md = tmp_md.read_text(encoding="utf-8")
        # Read-only check: every watched input and committed output is unchanged.
        for p, digest in watched.items():
            self.assertTrue(p.is_file(), str(p))
            self.assertEqual(_sha256(p), digest, f"read-only input changed: {p}")
        # Fresh summary must be identical to the committed one except generated_at.
        self.assert_summary_schema(fresh)
        self.assertEqual(fresh["schema_version"], committed["schema_version"])
        self.assertRegex(committed["generated_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")
        fresh_cmp = json.loads(json.dumps(fresh))
        fresh_cmp["generated_at"] = committed["generated_at"]
        self.assertEqual(fresh_cmp, committed)
        self.assertEqual(
            fresh_md.replace(fresh["generated_at"], committed["generated_at"]), committed_md
        )
        # Coverage sanity for the V0.1.4/V0.1.5 evidence debt flagged by the audit.
        items = _items_by_path(committed)
        for required in (
            "artifacts/maxwell_via3d/via3d_live_summary.json",
            "artifacts/maxwell_via3d_validation/via3d_validation_summary.json",
            "artifacts/validation/maxwell_via_validation_summary.json",
            "artifacts/validation/ac_model_comparison_v015.json",
            "artifacts/validation/dowell_vs_femm_ac_scan_v015.json",
            "artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json",
            "artifacts/analytical/core_loss_examples_v015.json",
            "artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json",
            "artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json",
            "artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json",
            "artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json",
            "artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json",
        ):
            self.assertIn(required, items)
            self.assertTrue(items[required]["exists"], required)
        # Status locks: failed/unverified sources must never be recorded VERIFIED.
        self.assertEqual(items["artifacts/maxwell_via3d/via3d_live_summary.json"]["status"], "UNVERIFIED")
        self.assertEqual(
            items["artifacts/maxwell_via3d_validation/via3d_validation_summary.json"]["status"],
            "UNVERIFIED",
        )
        self.assertEqual(
            items["artifacts/validation/maxwell_via_validation_summary.json"]["status"], "UNVERIFIED"
        )
        self.assertEqual(
            items["artifacts/validation/dowell_vs_femm_ac_scan_v015.json"]["status"], "UNVERIFIED"
        )
        self.assertEqual(
            items["artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json"]["status"],
            "UNVERIFIED",
        )
        self.assertEqual(
            items["artifacts/analytical/core_loss_examples_v015.json"]["status"], "UNVERIFIED"
        )
        self.assertGreater(committed["cleanup_summary"]["total_bytes"], 0)

    # ------------------------------------------------------------------
    def test_custom_output_paths_write_only_specified_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pmdos_summary_paths_") as td:
            root = Path(td)
            custom_json = root / "custom" / "out.json"
            custom_md = root / "custom" / "out.md"
            proc = _run(root, "--json-out", str(custom_json), "--md-out", str(custom_md))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(custom_json.is_file())
            self.assertTrue(custom_md.is_file())
            self.assertFalse((root / "artifacts").exists())
            created = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
            self.assertEqual(created, ["custom/out.json", "custom/out.md"])
            data = json.loads(custom_json.read_text(encoding="utf-8"))
            self.assert_summary_schema(data)

            # Non-existent root: non-zero exit, nothing written.
            missing_root = root / "does_not_exist"
            proc2 = _run(missing_root)
            self.assertNotEqual(proc2.returncode, 0)
            self.assertFalse(missing_root.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
