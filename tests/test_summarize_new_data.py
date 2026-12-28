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
            self.assertEqual(summary["counts"]["not_found"], 0)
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
