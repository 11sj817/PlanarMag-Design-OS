"""Offline read-only tests for the V0.1.7 audit of the V0.1.6 Maxwell 3D 2via benchmark.

The tests are pure record-level checks: they never launch AEDT, never touch the
real artifacts, and every tampering scenario is applied to copies inside a
temporary directory.  They verify that:

* the real V0.1.6 complete / partial summaries, V0.1.4 reference, validator
  output and V0.1.5 FAILED history re-derive consistently and produce
  ``VERIFIED_SCOPE_OK`` with all checks PASS;
* key numbers (R_ac = 2*SolidLoss/I_peak^2, mesh relative change, frequency
  trend, energy posterior, element/tets growth, cleanup reconciliation) are
  independently recomputed and match the saved audit artifact;
* the audit is read-only for its inputs;
* synthetic tampering (wrong R_ac, non-growing mesh, hidden/removed failed
  required case, deleted/overwritten/tampered partial evidence, cleanup byte
  mismatch, mismatched validator, missing V0.1.5 history, overclaims, stripped
  limitations, mislabeled optional skip, >1% energy posterior, analyze=false)
  is detected as FAILED/CONCERN.

Passing these tests proves only the tested audit/record behavior, not hardware
release, transformer-level validation, DC anchor or terminal power balance.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "audit_maxwell_via_v016.py"
AUDIT_JSON = ROOT / "artifacts" / "validation" / "maxwell_via_v016_audit.json"
AUDIT_MD = ROOT / "artifacts" / "validation" / "maxwell_via_v016_audit.md"
MAX_JSON_BYTES = 150 * 1024

COMPLETE_REL = "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json"
PARTIAL_REL = "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json"
V014_REL = "artifacts/maxwell_via3d/via3d_live_summary.json"
V015_REL = "artifacts/maxwell_via3d_validation/via3d_validation_summary.json"
VALIDATOR_V016_REL = "artifacts/validation/maxwell_via_validation_v016_summary.json"
VALIDATOR_V015_REL = "artifacts/validation/maxwell_via_validation_summary.json"
ANCHOR_PLAN_REL = "artifacts/maxwell_via_anchor_plan_v016.json"
INPUT_RELS = (COMPLETE_REL, PARTIAL_REL, V014_REL, V015_REL, VALIDATOR_V016_REL, VALIDATOR_V015_REL, ANCHOR_PLAN_REL)

_spec = importlib.util.spec_from_file_location("audit_maxwell_via_v016_under_test", SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
audit = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = audit
_spec.loader.exec_module(audit)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _copy_inputs(dst: Path) -> Path:
    for rel in INPUT_RELS:
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, target)
    return dst


def _mutate(root: Path, rel: str, fn) -> None:
    path = root / rel
    data = _load(path)
    fn(data)
    _write(path, data)


def _mutate_complete(root: Path, fn) -> None:
    """Tamper the complete summary and keep the validator input sha/bytes in sync.

    Keeping the validator envelope hash in sync isolates the tamper under test
    from the separate "validator input != complete summary" integrity check.
    """
    _mutate(root, COMPLETE_REL, fn)
    complete_path = root / COMPLETE_REL
    new_sha, new_size = _sha256(complete_path), complete_path.stat().st_size

    def sync_validator(v: dict[str, Any]) -> None:
        v["inputs"][0]["sha256"] = new_sha
        v["inputs"][0]["bytes"] = new_size
        v["files"][0]["sha256"] = new_sha
        v["files"][0]["bytes"] = new_size

    _mutate(root, VALIDATOR_V016_REL, sync_validator)


def _case(data: dict[str, Any], cid: str) -> dict[str, Any]:
    return next(c for c in data["cases"] if c.get("case_id") == cid)


def _check(report: dict[str, Any], cid: str) -> dict[str, Any]:
    matches = [c for c in report["checks"] if c["id"] == cid]
    if len(matches) != 1:
        raise AssertionError(f"expected exactly one check {cid!r}, found {len(matches)}")
    return matches[0]


def _failed_ids(report: dict[str, Any]) -> list[str]:
    return [c["id"] for c in report["checks"] if c["status"] == "FAIL"]


class TestRealArtifactAudit(unittest.TestCase):
    report: dict[str, Any]
    saved: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        for path in [ROOT / rel for rel in INPUT_RELS] + [SCRIPT_PATH, AUDIT_JSON, AUDIT_MD]:
            if not path.is_file():
                raise AssertionError(f"required file missing: {path}")
        cls.report = audit.run_audit(ROOT)
        cls.saved = _load(AUDIT_JSON)

    def test_verdict_and_saved_artifact_consistency(self) -> None:
        report = self.report
        self.assertEqual(report["verdict"], "VERIFIED_SCOPE_OK")
        self.assertEqual(report["schema"], "maxwell_via_v016_audit_v1")
        self.assertEqual(report["audit_revision"], "V0.1.7")
        self.assertTrue(report["read_only"])
        self.assertEqual(report["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(report["verdict_basis"]["failed_count"], 0)
        self.assertEqual(report["verdict_basis"]["concern_count"], 0)
        self.assertGreaterEqual(report["verdict_basis"]["passed_count"], 45)
        self.assertEqual(report["differences"], [])
        for c in report["checks"]:
            self.assertEqual(c["status"], "PASS", msg=f"{c['id']}: {c['detail']}")

        # saved compact artifact exists, is <150 KB, and matches fresh recomputation
        self.assertLessEqual(AUDIT_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertEqual(self.saved["verdict"], "VERIFIED_SCOPE_OK")
        self.assertEqual(self.saved["recomputed"], report["recomputed"])
        self.assertEqual([(c["id"], c["status"]) for c in self.saved["checks"]], [(c["id"], c["status"]) for c in report["checks"]])
        md_text = AUDIT_MD.read_text(encoding="utf-8")
        self.assertIn("VERIFIED_SCOPE_OK", md_text)
        self.assertIn("Residual limitations", md_text)
        self.assertIn("NOT_RELEASED", md_text)

    def test_recomputed_r_ac_and_energy(self) -> None:
        cases = self.report["recomputed"]["cases"]
        expected = {
            "400k_coarse": (0.001280656719, 2.561313438, 179100, 32172, 0.045006, 0.10474),
            "100k_fine": (0.001207841947, 2.415683894, 303938, 52799, 0.018533, 0.094785),
            "400k_fine": (0.001280653432, 2.561306864, 303941, 53110, 0.025114, 0.09704),
        }
        for cid, (loss, r_mohm, elements, tets, ee, de) in expected.items():
            c = cases[cid]
            self.assertAlmostEqual(c["raw_solid_loss_w"], loss, places=12)
            self.assertAlmostEqual(c["amplitude_a"], 1.0, places=12)
            self.assertAlmostEqual(c["r_ac_recomputed_ohm"], 2.0 * loss, places=12)
            self.assertAlmostEqual(c["r_ac_recomputed_mohm"], r_mohm, places=9)
            self.assertEqual(c["r_ac_reported_mohm"], r_mohm)
            self.assertEqual(c["r_ac_rel_diff"], 0.0)
            self.assertEqual(c["total_mesh_elements"], elements)
            self.assertEqual(c["top_copper_tets"], tets)
            self.assertEqual(c["adaptive_passes_recorded"], 2)
            self.assertLess(c["pass_tets"][0], c["pass_tets"][1])
            self.assertEqual(c["final_pass_tetrahedra"], elements)
            self.assertAlmostEqual(c["energy_error_pct"], ee, places=9)
            self.assertAlmostEqual(c["delta_energy_pct"], de, places=9)
            self.assertLessEqual(c["energy_error_pct"], 1.0)
            self.assertLessEqual(c["delta_energy_pct"], 1.0)
        es = self.report["recomputed"]["energy_summary"]
        self.assertTrue(es["all_required_le_1pct"])
        self.assertAlmostEqual(es["max_energy_error_pct"], 0.045006, places=9)
        self.assertAlmostEqual(es["max_delta_energy_pct"], 0.10474, places=9)
        for cid in expected:
            self.assertEqual(_check(self.report, f"case_{cid}_r_ac_recompute")["status"], "PASS")

    def test_recomputed_mesh_convergence_and_frequency_trend(self) -> None:
        mc = self.report["recomputed"]["mesh_convergence"]
        self.assertTrue(mc["all_passed"])
        p100 = mc["per_frequency"]["100k"]
        p400 = mc["per_frequency"]["400k"]
        self.assertEqual(p100["coarse"]["total_mesh_elements"], 179101)
        self.assertEqual(p100["fine"]["total_mesh_elements"], 303938)
        self.assertEqual(p100["coarse"]["top_copper_tets"], 31085)
        self.assertEqual(p100["fine"]["top_copper_tets"], 52799)
        self.assertAlmostEqual(p100["signed_relative_change_pct"], -0.026662107263846203, places=12)
        self.assertAlmostEqual(p100["abs_relative_change"], 0.000266621072638462, places=12)
        self.assertEqual(p400["coarse"]["total_mesh_elements"], 179100)
        self.assertEqual(p400["fine"]["total_mesh_elements"], 303941)
        self.assertEqual(p400["coarse"]["top_copper_tets"], 32172)
        self.assertEqual(p400["fine"]["top_copper_tets"], 53110)
        self.assertAlmostEqual(p400["signed_relative_change_pct"], -0.000256665189906853, places=12)
        self.assertAlmostEqual(p400["abs_relative_change"], 2.5666518990685297e-06, places=15)
        for block in (p100, p400):
            self.assertTrue(block["mesh_element_increase"])
            self.assertTrue(block["top_copper_tets_increase"])
            self.assertTrue(block["mesh_max_length_decreased"])
            self.assertTrue(block["passed"])
            self.assertLess(block["abs_relative_change"], 0.05)
        self.assertAlmostEqual(p100["element_growth_pct"], 69.70201171406079, places=8)
        self.assertAlmostEqual(p100["top_copper_tets_growth_pct"], 69.85362715135918, places=8)
        self.assertAlmostEqual(p400["element_growth_pct"], 69.70463428252373, places=8)
        self.assertAlmostEqual(p400["top_copper_tets_growth_pct"], 65.08143727464876, places=8)

        ft = self.report["recomputed"]["frequency_trend"]
        self.assertTrue(ft["passed"])
        self.assertAlmostEqual(ft["coarse"]["ratio_400k_over_100k"], 1.0600023224163604, places=12)
        self.assertAlmostEqual(ft["fine"]["ratio_400k_over_100k"], 1.0602822953622757, places=12)
        self.assertAlmostEqual(ft["coarse"]["relative_change_pct"], 6.000232241636039, places=10)
        self.assertAlmostEqual(ft["fine"]["relative_change_pct"], 6.0282295362275695, places=10)
        self.assertGreater(ft["coarse"]["ratio_400k_over_100k"], 1.0)
        self.assertGreater(ft["fine"]["ratio_400k_over_100k"], 1.0)

    def test_cleanup_reconciliation_and_partial_provenance(self) -> None:
        cleanup = self.report["recomputed"]["cleanup"]
        self.assertEqual(cleanup["partial_first_attempt"]["deleted_file_count"], 88)
        self.assertEqual(cleanup["partial_first_attempt"]["total_bytes_deleted"], 723384279)
        self.assertEqual(cleanup["reused_400k_coarse_100k_fine"], {"deleted_file_count": 82, "total_bytes_deleted": 723354477})
        self.assertEqual(cleanup["new_400k_fine_resume"], {"deleted_file_count": 41, "total_bytes_deleted": 454767850})
        self.assertEqual(cleanup["failed_first_attempt_construct"], {"deleted_file_count": 6, "total_bytes_deleted": 29802})
        self.assertEqual(cleanup["campaign_raw_cleanup_total"], {"deleted_file_count": 123, "total_bytes_deleted": 1178122327})
        self.assertEqual(cleanup["reused_plus_new"], {"deleted_file_count": 123, "total_bytes_deleted": 1178122327})
        self.assertEqual(cleanup["actual_first_plus_resume_deletions"], {"deleted_file_count": 129, "total_bytes_deleted": 1178152129})
        self.assertEqual(cleanup["campaign_vs_actual_delta"]["total_bytes_deleted"], 29802)
        self.assertTrue(cleanup["campaign_vs_actual_delta"]["explained_by_failed_construct"])

        partial = self.report["recomputed"]["partial_summary"]
        self.assertEqual(partial["sha256"], "6cf97c4273858767e0d31fcd18d329f9b0f2ed3ec236ef0040a1672b7a7791f2")
        self.assertEqual(partial["run_id"], "v016_20261228_mem2")
        self.assertEqual(partial["status"], "UNVERIFIED_LIVE")
        self.assertTrue(partial["resume_source_sha256_matches"])
        first = self.report["recomputed"]["first_attempt_failure"]
        self.assertEqual(first["case_status"], "FAILED")
        self.assertEqual(first["failure_stage"], "construct")
        self.assertFalse(first["analyze_called"])
        self.assertEqual(first["results_count"], 0)
        self.assertEqual(first["cleanup_files"], 6)
        self.assertEqual(first["cleanup_bytes"], 29802)
        reuse = self.report["recomputed"]["reuse"]
        self.assertEqual(reuse["reused_deep_equal"], {"400k_coarse": True, "100k_fine": True})
        self.assertEqual(_check(self.report, "partial_evidence_preserved")["status"], "PASS")
        self.assertEqual(_check(self.report, "first_attempt_construct_failure_preserved")["status"], "PASS")
        self.assertEqual(_check(self.report, "cleanup_reconciliation")["status"], "PASS")

    def test_reference_validator_history_and_scope(self) -> None:
        ref = self.report["recomputed"]["reference_v014"]
        self.assertEqual(ref["sha256"], "2d3e225cab5c6a17745b1f77f196001bba8cc324dc314cfb7b5ffee2d352c496")
        self.assertEqual(ref["schema_version"], "maxwell_via3d_live_v1")
        self.assertEqual(ref["status"], "UNVERIFIED_LIVE")
        self.assertEqual(ref["total_mesh_elements"], 179101)
        self.assertEqual(ref["top_copper_tets"], 31085)
        self.assertAlmostEqual(ref["r_ac_recomputed_ohm"], 0.002416328138, places=12)
        self.assertEqual(ref["geometry_signature_sha256"], "e7d8dd920e0fb08422e9a0c5963a8a962bf12c56ff317a6657c5b49da3d90815")
        self.assertTrue(ref["reference_sha256_matches"])

        val = self.report["recomputed"]["validator_v016"]
        self.assertEqual(val["overall_status"], "VERIFIED")
        self.assertEqual(val["file_status"], "VERIFIED")
        self.assertEqual(len(val["points"]), 3)
        self.assertTrue(val["input_sha256_matches"])
        self.assertEqual([p["frequency_hz"] for p in val["points"]], [400000.0, 100000.0, 400000.0])
        self.assertTrue(all(p["core_checks_passed"] for p in val["points"]))
        self.assertEqual(_check(self.report, "validator_crosscheck_v016")["status"], "PASS")

        h15 = self.report["recomputed"]["history_v015"]
        self.assertEqual(h15["status"], "FAILED")
        self.assertEqual(h15["failed_required_cases"], ["400k_coarse", "100k_fine", "400k_fine"])
        self.assertEqual(h15["optional_repro"]["case_status"], "SOLVED")
        self.assertTrue(h15["optional_repro"]["matches_v014_exactly"])
        self.assertEqual(_check(self.report, "history_v015_failed_preserved")["status"], "PASS")

        scope = self.report["recomputed"]["scope"]
        self.assertEqual(scope["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(scope["missing_limitation_groups"], [])
        self.assertIn("NOT_A_TRANSFORMER", scope["model_scope"])
        anchor = self.report["recomputed"]["anchor_plan"]
        self.assertEqual(anchor["executed_true_entries"], 0)
        self.assertGreater(anchor["executed_entries"], 0)
        self.assertEqual(_check(self.report, "scope_and_limitations")["status"], "PASS")
        self.assertEqual(_check(self.report, "anchor_plan_dry_run_only")["status"], "PASS")
        self.assertEqual(self.report["recomputed"]["optional_case"]["optional_case_status"], "SKIPPED_BUDGET")
        self.assertEqual(_check(self.report, "optional_skip_allowed")["status"], "PASS")

    def test_audit_is_read_only_for_real_inputs(self) -> None:
        before = {rel: (_sha256(ROOT / rel), (ROOT / rel).stat().st_mtime_ns) for rel in INPUT_RELS}
        report = audit.run_audit(ROOT)
        after = {rel: (_sha256(ROOT / rel), (ROOT / rel).stat().st_mtime_ns) for rel in INPUT_RELS}
        self.assertEqual(before, after)
        self.assertEqual(report["verdict"], "VERIFIED_SCOPE_OK")
        self.assertNotIn(AUDIT_JSON.relative_to(ROOT).as_posix(), INPUT_RELS)


class TestTamperedSummaryAudit(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="pmdos_audit_v016_")
        self.root = _copy_inputs(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self) -> dict[str, Any]:
        return audit.run_audit(self.root)

    def test_baseline_copy_is_verified_scope_ok(self) -> None:
        self.assertEqual(self._run()["verdict"], "VERIFIED_SCOPE_OK")

    def test_wrong_r_ac_is_failed(self) -> None:
        def tamper(d: dict[str, Any]) -> None:
            r0 = _case(d, "400k_coarse")["results"][0]
            r0["r_ac_equivalent_ohm"] += 0.0001
            r0["r_ac_mohm"] = r0["r_ac_equivalent_ohm"] * 1e3

        _mutate_complete(self.root, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        self.assertEqual(_check(report, "case_400k_coarse_r_ac_recompute")["status"], "FAIL")
        self.assertIn("r_ac_equivalent_ohm", _check(report, "case_400k_coarse_r_ac_recompute")["detail"])
        self.assertTrue(any(d.get("quantity") == "r_ac_equivalent_ohm" for d in report["differences"]))

    def test_non_growing_mesh_is_failed(self) -> None:
        def tamper(d: dict[str, Any]) -> None:
            case = _case(d, "400k_fine")
            mc = case["mesh_and_convergence"]
            total, top_tets, region_tets, pass1 = 170000, 30000, 140000, 120000
            stats = mc["statistics"]
            stats["total_mesh_elements"] = total
            stats["objects"]["top_copper"]["num_tets"] = top_tets
            stats["objects"]["Region"]["num_tets"] = region_tets
            text = mc["statistics_raw_text"]
            text = re.sub(r"Total number of mesh elements: \d+", f"Total number of mesh elements: {total}", text)
            text = re.sub(r"top_copper\s*\|\s*\d+", f"top_copper |        {top_tets}", text)
            text = re.sub(r"Region\s*\|\s*\d+", f"Region |       {region_tets}", text)
            mc["statistics_raw_text"] = text
            mc["adaptive_passes"][0]["tetrahedra"] = pass1
            mc["adaptive_passes"][1]["tetrahedra"] = total
            conv = mc["convergence"]
            conv["passes"][0]["tetrahedra"] = pass1
            conv["passes"][1]["tetrahedra"] = total
            conv["last_pass"]["tetrahedra"] = total
            ct = mc["convergence_text_tail"]
            ct = ct.replace("   1|      232884|", f"   1|      {pass1}|")
            ct = ct.replace("   2|      303941|", f"   2|      {total}|")
            mc["convergence_text_tail"] = ct
            case["postchecks"]["mesh_statistics_captured"]["total_mesh_elements"] = total
            case["postchecks"]["mesh_statistics_captured"]["top_copper_tets"] = top_tets

        _mutate_complete(self.root, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        mesh_check = _check(report, "mesh_convergence_100k_400k")
        self.assertEqual(mesh_check["status"], "FAIL")
        self.assertIn("did not grow", mesh_check["detail"])

    def test_hidden_failed_required_case_is_failed(self) -> None:
        def tamper(d: dict[str, Any]) -> None:
            case = _case(d, "400k_fine")
            case["case_status"] = "FAILED"
            case["solved"] = False
            case["postchecks_passed"] = False
            case["failed_postchecks"] = ["solve_completed"]

        _mutate_complete(self.root, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        self.assertEqual(_check(report, "required_optional_cases")["status"], "FAIL")
        self.assertIn("400k_fine", _check(report, "required_optional_cases")["detail"])
        self.assertEqual(_check(report, "case_400k_fine_status")["status"], "FAIL")

    def test_removed_required_case_is_failed(self) -> None:
        def tamper(d: dict[str, Any]) -> None:
            d["cases"] = [c for c in d["cases"] if c.get("case_id") != "400k_fine"]

        _mutate_complete(self.root, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        check = _check(report, "required_optional_cases")
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("missing", check["detail"])
        self.assertIn("400k_fine", check["detail"])

    def test_deleted_partial_evidence_is_failed(self) -> None:
        (self.root / PARTIAL_REL).unlink()
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        self.assertEqual(_check(report, "input_partial_summary")["status"], "FAIL")
        self.assertEqual(_check(report, "partial_evidence_preserved")["status"], "FAIL")
        self.assertEqual(_check(report, "cleanup_reconciliation")["status"], "FAIL")

    def test_overwritten_partial_evidence_is_failed(self) -> None:
        shutil.copy2(self.root / COMPLETE_REL, self.root / PARTIAL_REL)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        check = _check(report, "partial_evidence_preserved")
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("resume_source_sha256", check["detail"])

    def test_hidden_first_attempt_construct_failure_is_failed(self) -> None:
        def tamper_partial(p: dict[str, Any]) -> None:
            case = _case(p, "400k_fine")
            case["case_status"] = "SOLVED"
            case["solved"] = True
            case["failure_reason"] = None
            case["postchecks_passed"] = True
            case["failed_postchecks"] = []
            case["solve"]["runner_error"] = None
            case["solve"]["runner_error_stage"] = None
            case["solve"]["analyze_called"] = True

        _mutate(self.root, PARTIAL_REL, tamper_partial)
        new_partial_sha = _sha256(self.root / PARTIAL_REL)

        def tamper_complete(d: dict[str, Any]) -> None:
            d["campaign"]["resume"]["resume_source_sha256"] = new_partial_sha

        _mutate_complete(self.root, tamper_complete)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        self.assertTrue(report["recomputed"]["partial_summary"]["resume_source_sha256_matches"])
        self.assertEqual(_check(report, "first_attempt_construct_failure_preserved")["status"], "FAIL")

    def test_cleanup_byte_mismatch_is_failed(self) -> None:
        def tamper(d: dict[str, Any]) -> None:
            d["raw_cleanup_total"]["total_bytes_deleted"] += 123

        _mutate_complete(self.root, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        check = _check(report, "cleanup_reconciliation")
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("total_bytes_deleted", check["detail"])

    def test_case_cleanup_manifest_byte_mismatch_is_failed(self) -> None:
        def tamper(d: dict[str, Any]) -> None:
            _case(d, "400k_coarse")["raw_cleanup"]["total_bytes_deleted"] += 1000

        _mutate_complete(self.root, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        check = _check(report, "case_400k_coarse_cleanup_manifest")
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("sum(size_bytes)", check["detail"])
        self.assertEqual(_check(report, "cleanup_reconciliation")["status"], "FAIL")

    def test_validator_mismatch_or_missing_is_failed(self) -> None:
        def tamper(v: dict[str, Any]) -> None:
            v["files"][0]["points"][1]["r_ac_ohm"] += 0.00007

        _mutate(self.root, VALIDATOR_V016_REL, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        check = _check(report, "validator_crosscheck_v016")
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("validator.point[1].r_ac_ohm", check["detail"])

        (self.root / VALIDATOR_V016_REL).unlink()
        report2 = self._run()
        self.assertEqual(report2["verdict"], "FAILED")
        self.assertEqual(_check(report2, "input_validator_v016")["status"], "FAIL")

    def test_reference_hash_mismatch_is_failed(self) -> None:
        def tamper(d: dict[str, Any]) -> None:
            d["reference_v014"]["source_sha256"] = "0" * 64

        _mutate_complete(self.root, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        check = _check(report, "reference_v014_hash_and_fields")
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("source_sha256", check["detail"])

    def test_v015_history_missing_or_altered_is_failed(self) -> None:
        def tamper(h: dict[str, Any]) -> None:
            h["status"] = "VERIFIED_LIVE_BENCHMARK"
            h["verified_live"] = True
            h["verified_live_benchmark"] = True

        _mutate(self.root, V015_REL, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        self.assertEqual(_check(report, "history_v015_failed_preserved")["status"], "FAIL")

        (self.root / V015_REL).unlink()
        report2 = self._run()
        self.assertEqual(report2["verdict"], "FAILED")
        self.assertEqual(_check(report2, "input_history_v015")["status"], "FAIL")

    def test_missing_limitations_is_concern(self) -> None:
        def tamper(d: dict[str, Any]) -> None:
            d["limitations"] = []

        _mutate_complete(self.root, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "CONCERN")
        self.assertEqual(_check(report, "scope_and_limitations")["status"], "CONCERN")
        self.assertIn("limitations missing caveat groups", _check(report, "scope_and_limitations")["detail"])

    def test_overclaim_and_release_wording_is_failed(self) -> None:
        def tamper(d: dict[str, Any]) -> None:
            d["hardware_release_status"] = "RELEASED"
            d["geometry"]["model_scope"] = "FULL_TRANSFORMER_VALIDATED"

        _mutate_complete(self.root, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        self.assertEqual(_check(report, "complete_identity_and_claims")["status"], "FAIL")
        self.assertEqual(_check(report, "scope_and_limitations")["status"], "FAIL")
        self.assertIn("overclaim token", _check(report, "scope_and_limitations")["detail"])

    def test_misrepresented_optional_skip_is_failed(self) -> None:
        def tamper(d: dict[str, Any]) -> None:
            opt = _case(d, "100k_coarse_repro")
            opt["required"] = True
            opt["solved"] = True
            opt["case_status"] = "SOLVED"

        _mutate_complete(self.root, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        check = _check(report, "optional_skip_allowed")
        self.assertEqual(check["status"], "FAIL")
        self.assertEqual(_check(report, "required_optional_cases")["status"], "FAIL")

    def test_energy_posterior_above_1pct_is_failed(self) -> None:
        def tamper(d: dict[str, Any]) -> None:
            case = _case(d, "400k_fine")
            mc = case["mesh_and_convergence"]
            conv = mc["convergence"]
            for row in conv["passes"]:
                row["energy_error_pct"] = 1.5
                row["delta_energy_pct"] = 1.5
            conv["last_pass"]["energy_error_pct"] = 1.5
            conv["last_pass"]["delta_energy_pct"] = 1.5
            conv["current"] = [1.5, 1.5]
            ct = mc["convergence_text_tail"]
            ct = re.sub(r"Current\s*:\s*\([^)]*\)", "Current   : (1.5, 1.5)", ct)
            ct = re.sub(
                r"2\|\s*303941\|\s*[0-9.eE+-]+\|\s*[0-9.eE+-]+\|\s*[0-9.eE+-]+",
                "2|      303941|      6.4388e-10|              1.5|               1.5",
                ct,
            )
            mc["convergence_text_tail"] = ct
            ep = case["postchecks"]["energy_posterior"]
            ep["energy_error_pct"] = 1.5
            ep["delta_energy_pct"] = 1.5
            ep["detail"]["energy_error_pct"] = 1.5
            ep["detail"]["delta_energy_pct"] = 1.5
            ep["detail"]["last_pass"]["energy_error_pct"] = 1.5
            ep["detail"]["last_pass"]["delta_energy_pct"] = 1.5

        _mutate_complete(self.root, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        check = _check(report, "case_400k_fine_mesh_and_energy")
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("Energy Error (%)", check["detail"])
        self.assertEqual(_check(report, "criteria_evaluations_match")["status"], "FAIL")

    def test_analyze_false_trace_is_failed(self) -> None:
        def tamper(d: dict[str, Any]) -> None:
            _case(d, "400k_coarse")["solve"]["analyze_returned"] = False

        _mutate_complete(self.root, tamper)
        report = self._run()
        self.assertEqual(report["verdict"], "FAILED")
        self.assertEqual(_check(report, "case_400k_coarse_solve_evidence")["status"], "FAIL")
        self.assertEqual(_check(report, "no_unresolved_error_traces")["status"], "FAIL")

    def test_cli_exit_codes_and_temp_outputs(self) -> None:
        out_json = Path(self._tmp.name) / "cli_out" / "audit.json"
        out_md = Path(self._tmp.name) / "cli_out" / "audit.md"
        before = {rel: _sha256(self.root / rel) for rel in INPUT_RELS}
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = audit.main(["--root", str(self.root), "--output", str(out_json), "--md", str(out_md)])
        self.assertEqual(rc, 0)
        self.assertTrue(out_json.is_file() and out_md.is_file())
        self.assertLessEqual(out_json.stat().st_size, MAX_JSON_BYTES)
        self.assertEqual(_load(out_json)["verdict"], "VERIFIED_SCOPE_OK")
        after = {rel: _sha256(self.root / rel) for rel in INPUT_RELS}
        self.assertEqual(before, after)

        _mutate_complete(self.root, lambda d: d["raw_cleanup_total"].update({"total_bytes_deleted": 1}))
        with contextlib.redirect_stdout(io.StringIO()):
            rc2 = audit.main(["--root", str(self.root), "--output", str(out_json), "--md", str(out_md), "--quiet"])
        self.assertEqual(rc2, 1)
        self.assertEqual(_load(out_json)["verdict"], "FAILED")


if __name__ == "__main__":
    unittest.main()
