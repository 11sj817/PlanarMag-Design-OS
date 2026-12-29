"""Offline, read-only tests for the V0.1.8 test-isolation / portability audit.

The tests exercise ``scripts/audit_test_isolation_v018.py`` on synthetic
malicious fixtures (raw test source text only; nothing in the fixtures is
imported or executed) and on the real repository in strictly read-only mode.

Covered detections:
  * repository writes / deletes / SQLite / model-evaluation writes;
  * un-opted-in real solver calls and unmocked network calls;
  * hard-coded Windows absolute paths and POSIX temp-dir pollution;
  * line-ending-sensitive raw SHA-256 comparisons, CRLF-pinned literals and
    DELIVERY_MANIFEST hashes; missing .gitattributes;
  * strict float equality / high-precision float assertions (low severity).

No solver, no network, no git command and no test execution is performed by
the audit script.  Fixtures live in the OS temporary directory and are cleaned
up automatically.  Hardware remains NOT_RELEASED.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audit_test_isolation_v018.py"
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

_spec = importlib.util.spec_from_file_location("pmdos_audit_test_isolation_v018_under_test", SCRIPT)
assert _spec is not None and _spec.loader is not None
audit = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = audit
_spec.loader.exec_module(audit)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write(root: Path, rel: str, content: str | bytes, *, newline: str = "\n") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        with open(path, "w", encoding="utf-8", newline=newline) as fh:
            fh.write(content)
    return path


def _ci_script(modules: list[str], excluded: dict[str, str] | None = None) -> str:
    off = ",\n".join(f'    ("{m}", "fixture")' for m in modules)
    exc = ",\n".join(f'    "{k}": "{v}"' for k, v in (excluded or {}).items())
    return (
        "OFFLINE_TESTS: list[tuple[str, str]] = [\n" + off + "\n]\n"
        "EXCLUDED_TESTS: dict[str, str] = {\n" + exc + "\n}\n"
    )


def _make_root(
    tmp: str,
    files: dict[str, str | bytes],
    *,
    ci_modules: list[str] | None = None,
    gitattributes: str | None = "* text=auto eol=lf\n*.sqlite binary\n*.joblib binary\n",
    manifest: dict[str, bytes] | None = None,
) -> Path:
    """Create a minimal synthetic repository root for static scanning only."""
    root = Path(tmp) / "repo"
    root.mkdir()
    for rel, content in files.items():
        _write(root, rel, content)
    if gitattributes is not None:
        _write(root, ".gitattributes", gitattributes)
    if manifest:
        entries = {
            rel: {"exists": True, "size_bytes": len(data), "sha256": _sha256(data)}
            for rel, data in manifest.items()
        }
        _write(root, "artifacts/DELIVERY_MANIFEST.json", json.dumps({"files": entries}, indent=2))
    _write(root, "scripts/run_ci_checks.py", _ci_script(ci_modules or []))
    return root


def _findings(payload: dict, *, rule: str | None = None, category: str | None = None,
              file_suffix: str | None = None, severity: str | None = None) -> list[dict]:
    out = []
    for f in payload["findings"]:
        if rule is not None and f["rule"] != rule:
            continue
        if category is not None and f["category"] != category:
            continue
        if file_suffix is not None and not f["file"].endswith(file_suffix):
            continue
        if severity is not None and f["severity"] != severity:
            continue
        out.append(f)
    return out


class TestSyntheticRepoWriteDetection(unittest.TestCase):
    def test_detects_repo_writes_sqlite_model_eval_and_deletes(self):
        bad = textwrap.dedent(
            '''
            import shutil
            import sqlite3
            import unittest
            from pathlib import Path

            ROOT = Path(__file__).resolve().parents[1]
            ARTIFACT = ROOT / "artifacts" / "validation" / "result.json"
            DB = ROOT / "databases" / "simulation_factory.sqlite"
            MODEL_DIR = ROOT / "artifacts" / "models" / "m" / "v003"

            class TestBad(unittest.TestCase):
                def test_repo_writes(self):
                    ARTIFACT.write_text("tampered")
                    with open(ROOT / "docs" / "report.md", "w", encoding="utf-8") as fh:
                        fh.write("x")
                    shutil.copy2(MODEL_DIR / "metadata.json", MODEL_DIR / "evaluation_verify2.json")
                    shutil.rmtree(ROOT / "artifacts" / "scratch")
                    con = sqlite3.connect(DB)
                    con.execute("UPDATE samples SET split = 'FIT'")
                    store = SimulationStore(DB)
                    evaluate_frozen_model(SimulationStore(DB), "m", "v003", split="VERIFY2")
                    train_model_version(store, model_id="m")
            '''
        )
        safe = textwrap.dedent(
            '''
            import shutil
            import tempfile
            import unittest
            from pathlib import Path

            ROOT = Path(__file__).resolve().parents[1]
            DB = ROOT / "databases" / "simulation_factory.sqlite"
            MODEL_DIR = ROOT / "artifacts" / "models" / "m" / "v003"

            class TestSafeCopy(unittest.TestCase):
                def test_temp_copy_is_safe(self):
                    with tempfile.TemporaryDirectory() as td:
                        tmp = Path(td)
                        db_copy = tmp / "factory.sqlite"
                        shutil.copy2(DB, db_copy)
                        model_copy = tmp / "models" / "v003"
                        shutil.copytree(MODEL_DIR, model_copy)
                        store = SimulationStore(db_copy)
                        with store.transaction() as con:
                            con.execute("UPDATE models SET artifact_dir=? WHERE version='v003'", (str(model_copy),))
                        evaluate_frozen_model(store, "m", "v003", split="VERIFY2")
                        (tmp / "out.json").write_text("{}", encoding="utf-8")
            '''
        )
        with tempfile.TemporaryDirectory(prefix="pmdos_tis_write_") as tmp:
            root = _make_root(
                tmp,
                {
                    "tests/test_bad.py": bad,
                    "tests/test_safe.py": safe,
                    "databases/simulation_factory.sqlite": b"SQLite format 3\x00",
                    "artifacts/models/m/v003/metadata.json": '{"model": "m"}\n',
                },
                ci_modules=["test_bad", "test_safe"],
            )
            payload = audit.audit_repository(root)

        self.assertEqual(payload["schema"], "test_isolation_audit_v018")
        bad_findings = [f for f in payload["findings"] if f["file"] == "tests/test_bad.py"]
        rules_high = {f["rule"] for f in bad_findings if f["severity"] == "high"}
        self.assertIn("repo_write_direct", rules_high)
        self.assertIn("repo_file_delete", rules_high)
        self.assertIn("repo_sqlite_or_store_write", rules_high)
        self.assertIn("repo_model_api_write_risk", rules_high)
        # specific repo targets must be present with correct line numbers
        ev = "\n".join(f["evidence"] for f in bad_findings if f["rule"] == "repo_write_direct")
        self.assertIn("ARTIFACT", ev)
        self.assertIn("evaluation", ev)  # copytree/copy2 target into real MODEL_DIR
        self.assertTrue(any("ARTIFACT.write_text" in f["evidence"] and f["line"] > 0 for f in bad_findings if f["rule"] == "repo_write_direct"))
        # safe temp-copy pattern must not be flagged as a high repo write
        safe_high = [f for f in payload["findings"] if f["file"] == "tests/test_safe.py" and f["severity"] in ("high", "medium") and f["category"] == "repo_write"]
        self.assertEqual(safe_high, [])
        safe_txt = json.dumps(payload["verified_mitigations"])
        self.assertIn("tests/test_safe.py", safe_txt)
        self.assertIn("temp_model_copy_frozen_eval", payload["verified_mitigations"])


class TestSyntheticSolverNetworkDetection(unittest.TestCase):
    def test_detects_solver_import_live_network_and_respects_optin_and_mocks(self):
        code = textwrap.dedent(
            '''
            import os
            import socket
            import unittest
            import pyfemm
            import requests

            def test_live_direct():
                requests.get("https://example.invalid/data")
                socket.create_connection(("127.0.0.1", 1080), timeout=1.0)
                solve_via_coupon(coupon, tempfile.mkdtemp())

            class TestLive(unittest.TestCase):
                def test_solver_api(self):
                    with FemmSession() as session:
                        extract_port_conductance_matrix(coupon, session=session)

            @unittest.skipUnless(os.environ.get("PMDOS_RUN_FEMM_TEST") == "1", "opt-in only")
            class TestOptIn(unittest.TestCase):
                def test_live_optin(self):
                    solve_via_coupon(coupon, tempfile.mkdtemp())

            class TestAvailability(unittest.TestCase):
                def test_avail_gated(self):
                    env = femm_environment()
                    if not env.get("available"):
                        self.skipTest("solver missing")
                    solve_via_coupon(coupon, tempfile.mkdtemp())

            class TestMocked(unittest.TestCase):
                def test_mocked_network_and_solver(self):
                    with mock.patch.object(requests, "get", side_effect=RuntimeError("no")):
                        requests.get("https://example.invalid/mocked")
                    fake_session = object()
                    mocked_runner = _fake_runner(fake_session)
                    mocked_runner.simulate_multilayer_case(coupon, fake_session)
            '''
        )
        with tempfile.TemporaryDirectory(prefix="pmdos_tis_solver_") as tmp:
            root = _make_root(
                tmp,
                {"tests/test_solver.py": code},
                ci_modules=["test_solver"],
            )
            payload = audit.audit_repository(root)

        fs = [f for f in payload["findings"] if f["file"] == "tests/test_solver.py"]
        rules = {f["rule"]: f for f in fs}
        self.assertIn("direct_solver_sdk_import", rules)
        self.assertIn("unmocked_network_call", rules)
        self.assertIn("live_solver_call_unoptin", rules)
        self.assertIn("live_solver_availability_gated", rules)
        # opt-in scope and mocked call lines must not produce live-solver findings
        live_lines = {f["line"] for f in fs if f["rule"] in ("live_solver_call_unoptin", "live_solver_availability_gated")}
        code_lines = code.splitlines()
        mock_line = next(i for i, ln in enumerate(code_lines, 1) if "mocked_runner.simulate_multilayer_case" in ln)
        optin_start = next(i for i, ln in enumerate(code_lines, 1) if "def test_live_optin" in ln)
        optin_line = next(i for i, ln in enumerate(code_lines, 1) if i > optin_start and "solve_via_coupon(coupon" in ln)
        mocked_net_line = next(i for i, ln in enumerate(code_lines, 1) if "https://example.invalid/mocked" in ln)
        self.assertNotIn(optin_line, live_lines)
        self.assertNotIn(mock_line, live_lines)
        self.assertNotIn(mocked_net_line, {f["line"] for f in fs if f["rule"] == "unmocked_network_call"})
        verified = json.dumps(payload["verified_mitigations"])
        self.assertIn("TestOptIn.test_live_optin", verified)
        self.assertEqual(payload["checks"]["solver_network"]["direct_sdk_import_findings"], 1)
        # network call inside mock.patch must not be flagged (only the two direct calls)
        net_lines = sorted(f["line"] for f in fs if f["rule"] == "unmocked_network_call")
        self.assertEqual(len(net_lines), 2)


class TestSyntheticPathAndLineEndingDetection(unittest.TestCase):
    def test_detects_windows_abs_path_and_posix_temp_pollution_but_respects_drive_guard(self):
        bad = textwrap.dedent(
            '''
            import tempfile
            import unittest
            from pathlib import Path

            TEMP_ROOT = Path(r"D:\\Temp\\unit\\fixed_tmp")
            COUPON = Path(r"C:\\Users\\someone\\secret\\coupon.plecs")

            class TestPollutes(unittest.TestCase):
                def test_posix_relative_tree(self):
                    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
                    with tempfile.TemporaryDirectory(dir=str(TEMP_ROOT)) as td:
                        (Path(td) / "x.txt").write_text("x", encoding="utf-8")
            '''
        )
        guarded = textwrap.dedent(
            '''
            import tempfile
            from pathlib import Path
            TEMP_BASE = Path(r"D:\\Temp\\unit\\guarded_tmp")

            def _temp_dir():
                if TEMP_BASE.drive and Path(TEMP_BASE.drive + "\\\\").exists():
                    TEMP_BASE.mkdir(parents=True, exist_ok=True)
                    return tempfile.TemporaryDirectory(dir=TEMP_BASE)
                return tempfile.TemporaryDirectory()
            '''
        )
        with tempfile.TemporaryDirectory(prefix="pmdos_tis_paths_") as tmp:
            root = _make_root(
                tmp,
                {"tests/test_bad_paths.py": bad, "tests/test_guarded_paths.py": guarded},
                ci_modules=["test_bad_paths"],
            )
            payload = audit.audit_repository(root)

        bad_fs = [f for f in payload["findings"] if f["file"] == "tests/test_bad_paths.py"]
        self.assertTrue(any(f["rule"] == "windows_abs_path_in_fs" and f["category"] == "hardcoded_paths" for f in bad_fs))
        pollute = [f for f in bad_fs if f["rule"] == "posix_windows_temp_dir_pollution"]
        self.assertTrue(pollute)
        self.assertTrue(all(f["severity"] == "high" for f in pollute))
        self.assertTrue(payload["checks"]["gitattributes"]["exists"])
        # guarded fixture: guard detected, no pollution finding
        guarded_fs = [f for f in payload["findings"] if f["file"] == "tests/test_guarded_paths.py"]
        self.assertFalse([f for f in guarded_fs if f["rule"] == "posix_windows_temp_dir_pollution"])
        self.assertIn("tests/test_guarded_paths.py", json.dumps(payload["verified_mitigations"]["portable_windows_temp_guard"]))

    def test_detects_raw_sha_crlf_manifest_missing_gitattributes_and_floats(self):
        crlf_json = b'{"value": 1}\r\n' * 4
        crlf_sha = _sha256(crlf_json)
        lf_sha = _sha256(crlf_json.replace(b"\r\n", b"\n"))
        self.assertNotEqual(crlf_sha, lf_sha)
        meta_json = json.dumps({"sha256": crlf_sha}, indent=2) + "\n"
        test_code = textwrap.dedent(
            f'''
            import hashlib
            import json
            import unittest
            from pathlib import Path

            ROOT = Path(__file__).resolve().parents[1]
            DATA = ROOT / "artifacts" / "data" / "table.json"
            META = ROOT / "artifacts" / "data" / "meta.json"
            EXPECTED_RAW_SHA = "{crlf_sha}"

            def _raw_sha(path):
                return hashlib.sha256(path.read_bytes()).hexdigest()

            def _lf_sha(path):
                raw = path.read_bytes()
                lf = raw.replace(b"\\r\\n", b"\\n").replace(b"\\r", b"\\n")
                return hashlib.sha256(lf).hexdigest()

            class TestHashesAndFloats(unittest.TestCase):
                def test_raw_compare(self):
                    recorded = json.loads(META.read_text(encoding="utf-8"))
                    self.assertEqual(recorded["sha256"], _raw_sha(DATA))

                def test_normalized_compare(self):
                    recorded = json.loads(META.read_text(encoding="utf-8"))
                    self.assertEqual(recorded["sha256"], _lf_sha(DATA))

                def test_float(self):
                    a = 1.0 / 3.0
                    b = 2.0 / 6.0
                    self.assertEqual(1.0 / 3.0, 2.0 / 6.0)
                    self.assertAlmostEqual(a, b, places=18)

                def test_expected_literal_used(self):
                    self.assertTrue(len(EXPECTED_RAW_SHA) == 64)
            '''
        )
        with tempfile.TemporaryDirectory(prefix="pmdos_tis_hash_") as tmp:
            root = _make_root(
                tmp,
                {
                    "tests/test_hash.py": test_code,
                    "artifacts/data/table.json": crlf_json,
                    "artifacts/data/meta.json": meta_json,
                },
                ci_modules=["test_hash"],
                gitattributes=None,
                manifest={"artifacts/data/table.json": crlf_json, "artifacts/data/meta.json": meta_json.encode("utf-8")},
            )
            payload = audit.audit_repository(root)

        rules = {}
        for f in payload["findings"]:
            rules.setdefault(f["rule"], []).append(f)
        self.assertIn("gitattributes_missing", rules)
        self.assertEqual(rules["gitattributes_missing"][0]["severity"], "high")
        self.assertIn("manifest_eol_dependent_hash", rules)
        self.assertEqual(payload["checks"]["delivery_manifest"]["crlf_only_hash_count"], 1)
        # raw helper + stored meta.json hash comparison on DATA -> high
        raw_sensitive = rules.get("raw_byte_hash_line_ending_sensitive", [])
        self.assertEqual(len(raw_sensitive), 1)
        self.assertEqual(raw_sensitive[0]["severity"], "high")
        # normalized helper must be recorded as a mitigation, not flagged
        self.assertIn("tests/test_hash.py", json.dumps(payload["verified_mitigations"]["lf_normalized_hash"]))
        # CRLF-only literal detected
        self.assertIn("raw_hash_literal_crlf_only", rules)
        self.assertEqual(rules["raw_hash_literal_crlf_only"][0]["severity"], "high")
        # float strictness flagged low
        self.assertIn("strict_float_equality", rules)
        self.assertTrue(all(f["severity"] == "low" for f in rules["strict_float_equality"]))
        self.assertIn("float_high_precision_assert", rules)
        self.assertTrue(all(f["severity"] == "low" for f in rules["float_high_precision_assert"]))


class TestRealRepositoryReadOnlyAudit(unittest.TestCase):
    payload: dict
    watched_before: dict[str, str]
    watched_after: dict[str, str]

    @classmethod
    def setUpClass(cls):
        watched = [
            ROOT / "databases" / "simulation_factory.sqlite",
            ROOT / "artifacts" / "models" / "via-coupon-kgeom-dc" / "v003" / "metadata.json",
            ROOT / "artifacts" / "models" / "via-coupon-kgeom-dc" / "v003" / "evaluation_verify2.json",
            ROOT / "artifacts" / "DELIVERY_MANIFEST.json",
            ROOT / "artifacts" / "test_log.txt",
            ROOT / "artifacts" / "validation" / "new_data_summary.json",
        ]
        cls.watched_before = {str(p.relative_to(ROOT)): _sha256(p.read_bytes()) for p in watched if p.is_file()}
        cls.payload = audit.audit_repository(ROOT, verify_readonly=True)
        cls.watched_after = {str(p.relative_to(ROOT)): _sha256(p.read_bytes()) for p in watched if p.is_file()}

    def test_schema_counts_and_compact_size(self):
        p = self.payload
        self.assertEqual(p["schema"], "test_isolation_audit_v018")
        self.assertEqual(p["schema_version"], "1.0")
        self.assertEqual(p["audit_revision"], "V0.1.8")
        self.assertEqual(p["hardware_release_status"], "NOT_RELEASED")
        self.assertTrue(p["read_only"])
        self.assertFalse(p["tests_executed_by_audit"])
        tests = sorted((ROOT / "tests").glob("test_*.py"))
        self.assertGreaterEqual(p["scope"]["modules_scanned"], 80)
        self.assertEqual(p["scope"]["modules_scanned"], len(tests))
        self.assertEqual(p["summary"]["scanned_files"], [f"tests/{t.name}" for t in tests])
        s = p["summary"]
        self.assertEqual(s["findings_total"], sum(s["by_severity"].values()))
        self.assertEqual(s["findings_total"], sum(s["by_category"].values()))
        self.assertEqual(s["findings_total"], sum(s["by_rule"].values()))
        self.assertEqual(s["findings_emitted"], len(p["findings"]))
        self.assertLessEqual(s["findings_emitted"], audit.MAX_FINDINGS)
        # every high/medium finding must be present in the emitted list (not truncated)
        hm_total = s["by_severity"]["high"] + s["by_severity"]["medium"]
        hm_emitted = sum(1 for f in p["findings"] if f["severity"] in ("high", "medium"))
        self.assertEqual(hm_emitted, hm_total)
        ids = [f["id"] for f in p["findings"]]
        self.assertEqual(len(ids), len(set(ids)))
        for f in p["findings"]:
            self.assertEqual(set(f.keys()), {"id", "severity", "category", "rule", "file", "line", "in_ci", "evidence", "recommendation"})
            self.assertIn(f["severity"], {"high", "medium", "low", "info"})
            self.assertIsInstance(f["line"], int)
            self.assertGreaterEqual(f["line"], 0)
            self.assertTrue(f["evidence"] and f["recommendation"])
            self.assertLessEqual(len(f["evidence"]), audit.MAX_EVIDENCE_CHARS)
            if f["file"] not in (".", ".gitattributes"):
                self.assertTrue((ROOT / f["file"]).exists(), f["file"])
        # serialized artifact must stay below 200 KB
        text = audit._serialize_payload(p)
        self.assertLess(len(text.encode("utf-8")), 200 * 1024)
        self.assertLessEqual(len(text.encode("utf-8")), audit.MAX_JSON_BYTES)

    def test_key_checks_and_verified_mitigations(self):
        p = self.payload
        checks = p["checks"]
        self.assertIn("exists", checks["gitattributes"])
        self.assertGreater(checks["line_endings"]["text_files"], 100)
        manifest = checks["delivery_manifest"]
        self.assertTrue(manifest["exists"])
        self.assertGreater(manifest["entries"], 100)
        self.assertGreater(manifest["checked_text_entries"], 100)
        self.assertEqual(manifest["raw_match"] + manifest["mismatch_or_missing"], manifest["checked_text_entries"])
        self.assertIsNotNone(checks["integrity"])
        self.assertTrue(checks["integrity"]["scan_readonly"])
        self.assertEqual(checks["integrity"]["changed_count"], 0)
        self.assertEqual(checks["integrity"]["added_count"], 0)
        self.assertEqual(checks["integrity"]["removed_count"], 0)
        self.assertEqual(checks["deliverable_side_effects"]["direct_repo_write_findings"], 0)
        self.assertEqual(checks["deliverable_side_effects"]["unsafe_script_invocation_findings"], 0)
        self.assertEqual(checks["solver_network"]["direct_sdk_import_findings"], 0)
        self.assertEqual(checks["solver_network"]["unmocked_network_findings"], 0)

        vm = p["verified_mitigations"]
        self.assertIn("tests/test_data_factory.py", json.dumps(vm["temp_model_copy_frozen_eval"]))
        self.assertIn("tests/test_domain_raw.py", json.dumps(vm["temp_model_copy_frozen_eval"]))
        self.assertIn("tests/test_domain_joint_support_v017.py", json.dumps(vm["temp_model_copy_frozen_eval"]))
        self.assertIn("tests/test_assess_n20_coupled_temperature_v017.py", json.dumps(vm["lf_normalized_hash"]))
        for name in ("test_maxwell_via_lowfreq_v017.py", "test_plecs_llc_local_v017.py", "test_plecs_llc_long_v016.py"):
            self.assertIn(name, json.dumps(vm["hash_variant_candidates"]))
        for name in ("test_domain_raw.py", "test_domain_joint_support_v017.py", "test_domain_joint_support_v018.py"):
            self.assertIn(name, json.dumps(vm["readonly_sqlite_uri"]))
        self.assertIn("tests/test_summarize_new_data.py", json.dumps(vm["temp_redirected_script_outputs"]))
        self.assertIn("test_report_builder.py", json.dumps(vm["report_builder_no_main_write"]))
        self.assertIn("test_audit_delivery.py", json.dumps(vm["readonly_real_root_audit"]))
        self.assertGreaterEqual(len(vm["optin_solver_gates"]), 8)
        # no test was executed / real files untouched by the static audit
        self.assertEqual(self.watched_before, self.watched_after)

    def test_audit_is_deterministic_and_read_only(self):
        second = audit.audit_repository(ROOT, verify_readonly=False)
        a = json.loads(json.dumps(self.payload))
        b = json.loads(json.dumps(second))
        for k in ("generated_at_utc",):
            a.pop(k, None)
            b.pop(k, None)
        a["checks"].pop("integrity", None)
        b["checks"].pop("integrity", None)
        self.assertEqual(a, b)


class TestCliAndSnapshotBehaviour(unittest.TestCase):
    def _fixture(self, tmp: str) -> Path:
        code = textwrap.dedent(
            '''
            from pathlib import Path
            ROOT = Path(__file__).resolve().parents[1]
            ARTIFACT = ROOT / "artifacts" / "validation" / "result.json"
            class TestBad:
                def test_write(self):
                    ARTIFACT.write_text("tampered")
            '''
        )
        return _make_root(
            tmp,
            {"tests/test_bad.py": code, "artifacts/validation/result.json": "{}\n"},
            ci_modules=["test_bad"],
        )

    def _run(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args],
            cwd=str(cwd or ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def test_cli_fixture_output_and_fail_on_high_and_output_guard(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_tis_cli_") as tmp:
            root = self._fixture(tmp)
            out = Path(tmp) / "out" / "audit.json"
            proc = self._run("--root", str(root), "--output", str(out), "--quiet", "--fail-on-high")
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertTrue(out.is_file())
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema"], "test_isolation_audit_v018")
            self.assertGreaterEqual(payload["summary"]["by_severity"]["high"], 1)
            self.assertTrue(any(f["rule"] == "repo_write_direct" for f in payload["findings"]))

            # output inside protected repo tree must be refused unless it is the designated audit path
            evil = root / "artifacts" / "validation" / "evil.json"
            proc_bad = self._run("--root", str(root), "--output", str(evil), "--quiet")
            self.assertEqual(proc_bad.returncode, 4)
            self.assertFalse(evil.exists())

            # designated path is allowed, exit 0 without --fail-on-high
            designated = root / "artifacts" / "validation" / "test_isolation_audit_v018.json"
            proc_ok = self._run("--root", str(root), "--output", str(designated), "--quiet")
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
            self.assertTrue(designated.is_file())

    def test_snapshot_compare_detects_external_mutation(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_tis_snap_") as tmp:
            root = self._fixture(tmp)
            snap = Path(tmp) / "snapshot.json"
            proc = self._run("--root", str(root), "--snapshot-out", str(snap), "--quiet")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            saved = json.loads(snap.read_text(encoding="utf-8"))
            self.assertEqual(saved["schema"], "test_isolation_snapshot_v018")
            self.assertGreater(saved["file_count"], 0)
            self.assertIn("tests/test_bad.py", saved["files"])
            # unchanged compare -> no drift
            out1 = Path(tmp) / "audit_same.json"
            proc_same = self._run(
                "--root", str(root), "--compare-snapshot", str(snap), "--output", str(out1),
                "--quiet", "--fail-on-drift",
            )
            self.assertEqual(proc_same.returncode, 0, proc_same.stderr)
            same = json.loads(out1.read_text(encoding="utf-8"))
            self.assertFalse(same["checks"]["integrity"]["drift"])
            # mutate a protected artifact outside the audit -> drift detected (exit 3)
            target = root / "artifacts" / "validation" / "result.json"
            target.write_text('{"tampered": true}\n', encoding="utf-8")
            out2 = Path(tmp) / "audit_drift.json"
            proc_drift = self._run(
                "--root", str(root), "--compare-snapshot", str(snap), "--output", str(out2),
                "--quiet", "--fail-on-drift",
            )
            self.assertEqual(proc_drift.returncode, 3, proc_drift.stderr)
            drift = json.loads(out2.read_text(encoding="utf-8"))
            self.assertTrue(drift["checks"]["integrity"]["drift"])
            self.assertIn("artifacts/validation/result.json", drift["checks"]["integrity"]["snapshot_compare"]["changed"])
            self.assertTrue(any(f["rule"] == "snapshot_drift" for f in drift["findings"]))

    def test_missing_tests_dir_returns_usage_error(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_tis_missing_") as tmp:
            proc = self._run("--root", tmp, "--quiet")
            self.assertEqual(proc.returncode, 5)


if __name__ == "__main__":
    unittest.main()
