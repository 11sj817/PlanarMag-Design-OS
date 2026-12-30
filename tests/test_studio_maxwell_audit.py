"""Offline tests for Studio V1 Maxwell validation / evidence audit.

All tests are offline: no AEDT/Maxwell solver, no PyAEDT import, no RPC/network
call is made.  ``run_dc_case`` is exercised only in dry-run or with mocked
preflight/adapter hooks.  Existing evidence files are read-only and their
SHA-256 hashes are checked unchanged.  Hardware remains NOT_RELEASED.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.studio import maxwell_audit as ma  # noqa: E402

MODULE_PATH = ROOT / "src" / "planarmag" / "studio" / "maxwell_audit.py"
TERMINALS_CSV = ROOT / "artifacts" / "experiments" / "PM020-20261229-01a2c024" / "report" / "terminals.csv"
EVIDENCE_FILES = (
    TERMINALS_CSV,
    ROOT / "artifacts" / "experiments" / "PM020-20261229-01a2c024" / "report" / "summary.json",
    ROOT / "artifacts" / "maxwell_via3d_validation_v016_complete" / "via3d_validation_summary.json",
    ROOT / "artifacts" / "maxwell_via3d_lowfreq_v017" / "via3d_lowfreq_summary.json",
    ROOT / "artifacts" / "maxwell_via3d_dc_v018" / "via3d_dc_summary.json",
    ROOT / "artifacts" / "validation" / "maxwell_terminal_balance_v018.json",
)


def _mem_info(free_gib: float | None, total_gib: float = 16.0) -> dict:
    if free_gib is None:
        return {"free_bytes": None, "total_bytes": None, "source": None, "error": "mock memory probe failed"}
    return {
        "free_bytes": int(round(free_gib * ma.GIB)),
        "total_bytes": int(round(total_gib * ma.GIB)),
        "source": "mock",
        "error": None,
    }


def _processes(**active) -> dict:
    base = {name: [] for name in ma.PROCESS_NAMES}
    for key, value in active.items():
        base[key] = list(value)
    return base


def _fake_preflight(*, ok: bool = True, free_gib: float | None = 6.5, reasons: list[str] | None = None, processes: dict | None = None) -> dict:
    procs = processes if processes is not None else _processes()
    return {
        "schema_version": "studio_maxwell_preflight_v1",
        "kind": "maxwell_preflight",
        "ok": bool(ok),
        "status": "OK" if ok else "BLOCKED",
        "reasons": list(reasons or ([] if ok else ["mock blocked"])),
        "warnings": [],
        "free_gib": free_gib,
        "gate_gib": 5.0,
        "memory": {"free_gib": free_gib, "gate_gib": 5.0, "gate_floor_gib": 5.0},
        "processes": procs,
        "existing_processes": {k: v for k, v in procs.items() if v},
        "versions": {"pyaedt": "1.9.0"},
        "checks": {},
        "hardware": "NOT_RELEASED",
        "launch_attempted": False,
    }


class PreflightTests(unittest.TestCase):
    def _run_preflight_with(self, *, free_gib=6.5, procs=None, pyaedt_ok=True, ansys_ok=True, raw_memory=None, require_gib=5.0):
        memory = raw_memory if raw_memory is not None else _mem_info(free_gib)
        proc_scan = (procs if procs is not None else _processes(), {"available": True, "method": "mock", "error": None})
        pyaedt = {
            "pyaedt_version": "1.9.0" if pyaedt_ok else "1.8.0",
            "ansys_aedt_core_version": None,
            "pyaedt_ok": bool(pyaedt_ok),
            "error": None if pyaedt_ok else "not 1.9",
        }
        ansys = {
            "found": bool(ansys_ok),
            "paths": ["<MOCK>/ansysedt.exe"] if ansys_ok else [],
            "path": "<MOCK>/ansysedt.exe" if ansys_ok else None,
            "file_version": "2026.1.0.1" if ansys_ok else None,
            "product_version": "2026.1.0.0" if ansys_ok else None,
            "version_2026_1": bool(ansys_ok),
            "error": None,
        }
        disk = {"status": "UNVERIFIED", "free_gib": 100.0, "temp_root_exists": True}
        with mock.patch.object(ma, "_query_memory", return_value=memory), \
             mock.patch.object(ma, "_scan_processes", return_value=proc_scan), \
             mock.patch.object(ma, "_pyaedt_info", return_value=pyaedt), \
             mock.patch.object(ma, "_detect_ansysedt", return_value=ansys), \
             mock.patch.object(ma, "_disk_info", return_value=disk), \
             mock.patch.object(ma.subprocess, "run", side_effect=AssertionError("preflight must not launch subprocess when probes mocked")):
            return ma.preflight_maxwell(require_gib=require_gib)

    def test_preflight_ok_mocked_contract(self):
        res = self._run_preflight_with(free_gib=6.5, procs=_processes())
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["reasons"], [])
        self.assertAlmostEqual(res["free_gib"], 6.5, places=3)
        self.assertEqual(set(res["processes"].keys()), set(ma.PROCESS_NAMES))
        self.assertEqual(res["versions"]["pyaedt"], "1.9.0")
        self.assertTrue(res["versions"]["ansysedt_path"].endswith("ansysedt.exe"))
        self.assertEqual(res["disk"]["status"], "UNVERIFIED")
        self.assertEqual(res["license"]["status"], "UNVERIFIED")
        self.assertEqual(res["gate_gib"], 5.0)
        self.assertFalse(res["launch_attempted"])
        self.assertEqual(res["hardware"], "NOT_RELEASED")

    def test_preflight_blocked_low_memory(self):
        res = self._run_preflight_with(free_gib=4.2)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "BLOCKED")
        self.assertTrue(any("memory" in r and "4.2" in r for r in res["reasons"]))
        self.assertAlmostEqual(res["free_gib"], 4.2, places=3)

    def test_preflight_blocked_existing_process(self):
        res = self._run_preflight_with(free_gib=8.0, procs=_processes(**{"ansysedt.exe": [20600]}))
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "BLOCKED")
        self.assertEqual(res["processes"]["ansysedt.exe"], [20600])
        self.assertTrue(any("pre-existing" in r and "20600" in r for r in res["reasons"]))

    def test_preflight_cannot_lower_5gib_floor(self):
        res = self._run_preflight_with(free_gib=4.5, require_gib=1.0)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "BLOCKED")
        self.assertEqual(res["gate_gib"], 5.0)
        self.assertTrue(any("below the 5.0 GiB floor" in w for w in res["warnings"]))
        res_ok = self._run_preflight_with(free_gib=5.5, require_gib=1.0)
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["gate_gib"], 5.0)

    def test_preflight_blocked_missing_pyaedt_or_ansysedt(self):
        res_py = self._run_preflight_with(free_gib=8.0, pyaedt_ok=False)
        self.assertEqual(res_py["status"], "BLOCKED")
        self.assertTrue(any("PyAEDT" in r for r in res_py["reasons"]))
        res_aedt = self._run_preflight_with(free_gib=8.0, ansys_ok=False)
        self.assertEqual(res_aedt["status"], "BLOCKED")
        self.assertTrue(any("ansysedt.exe" in r for r in res_aedt["reasons"]))

    def test_preflight_unknown_memory_is_blocked(self):
        res = self._run_preflight_with(raw_memory=_mem_info(None))
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "BLOCKED")
        self.assertIsNone(res["free_gib"])
        self.assertTrue(any("UNVERIFIED" in r for r in res["reasons"]))

    def test_real_preflight_is_read_only(self):
        real_run = subprocess.run

        def guarded(cmd, *args, **kwargs):
            tokens = [str(x).lower() for x in (cmd if isinstance(cmd, (list, tuple)) else [cmd])]
            if any("ansysedt" in tok and "tasklist" not in " ".join(tokens) for tok in tokens):
                raise AssertionError("read-only preflight must never launch ansysedt.exe")
            return real_run(cmd, *args, **kwargs)

        with mock.patch.object(ma.subprocess, "run", side_effect=guarded):
            res = ma.preflight_maxwell()
        for key in ("ok", "status", "reasons", "free_gib", "processes", "versions"):
            self.assertIn(key, res)
        self.assertIn(res["status"], ("OK", "BLOCKED"))
        self.assertIsInstance(res["reasons"], list)
        self.assertFalse(res["launch_attempted"])
        self.assertEqual(res["hardware"], "NOT_RELEASED")
        self.assertEqual(set(res["processes"].keys()), set(ma.PROCESS_NAMES))
        if any(res["processes"].values()) or (res["free_gib"] is not None and res["free_gib"] < 5.0):
            self.assertEqual(res["status"], "BLOCKED")
        json.dumps(res, allow_nan=False)


class TerminalAuditSyntheticTests(unittest.TestCase):
    def _one(self, record: dict) -> dict:
        out = ma.audit_terminal_records([record])
        self.assertEqual(out["records_total"], 1)
        json.dumps(out, allow_nan=False)
        return out

    def test_positive_independent_dc_v_i_p_closure(self):
        out = self._one({"case_id": "dc_ok", "hz": 0, "voltage_v": 0.01, "current_a": 2.0, "loss_w": 0.02})
        self.assertEqual(out["status"], ma.STATUS_VERIFIED)
        rec = out["results"][0]
        self.assertEqual(rec["audit_status"], ma.STATUS_VERIFIED)
        self.assertEqual(rec["independent_power_closure"], "VERIFIED")
        self.assertEqual(rec["reasons"], [])
        checks = rec["checks"]
        self.assertAlmostEqual(checks["resistance_vs_loss_r_v_ohm"], 0.005)
        self.assertAlmostEqual(checks["resistance_vs_loss_r_p_ohm"], 0.005)
        self.assertLess(checks["resistance_rel_diff"], 1e-12)
        self.assertLess(checks["power_rel_diff"], 1e-12)

    def test_positive_dc_with_balanced_two_terminal_currents(self):
        out = self._one({
            "hz": 0,
            "voltage_v": 0.0025,
            "current_a": 1.0,
            "i_bottom_a": -1.0,
            "loss_w": 0.0025,
            "drive_rms_a": 1.0,
        })
        rec = out["results"][0]
        self.assertEqual(rec["audit_status"], ma.STATUS_VERIFIED)
        self.assertAlmostEqual(rec["checks"]["kcl_fraction"], 0.0, places=12)
        self.assertTrue(rec["checks"]["kcl_passed"])

    def test_missing_terminal_voltage_is_insufficient(self):
        out = self._one({"hz": 0, "current_a": 2.0, "loss_w": 0.02})
        self.assertEqual(out["status"], ma.STATUS_INSUFFICIENT)
        rec = out["results"][0]
        self.assertEqual(rec["audit_status"], ma.STATUS_INSUFFICIENT)
        self.assertIn("terminal_voltage_v", rec["reasons"][0])
        self.assertEqual(rec["independent_power_closure"], "UNVERIFIED")

    def test_missing_terminal_current_is_insufficient(self):
        out = self._one({"hz": 0, "voltage_v": 0.01, "loss_w": 0.02})
        rec = out["results"][0]
        self.assertEqual(rec["audit_status"], ma.STATUS_INSUFFICIENT)
        self.assertIn("terminal_current_a", rec["reasons"][0])

    def test_only_solid_loss_never_derives_voltage_or_current(self):
        for record in (
            {"hz": 0, "loss_w": 0.001263},
            {"r_ac_mohm": 2.416, "raw_solid_loss_w": 0.001208, "frequency_hz": 100000.0},
            {"loss_w": 0.0012, "power_fraction": 1e-5},
        ):
            with self.subTest(record=record):
                out = self._one(record)
                rec = out["results"][0]
                self.assertEqual(rec["audit_status"], ma.STATUS_INSUFFICIENT)
                self.assertNotEqual(rec["audit_status"], ma.STATUS_VERIFIED)

    def test_zero_denominator_and_zero_power_fail(self):
        rec = self._one({"hz": 0, "voltage_v": 0.01, "current_a": 0.0, "loss_w": 0.02})["results"][0]
        self.assertEqual(rec["audit_status"], ma.STATUS_FAILED)
        self.assertTrue(any("ZERO_DENOMINATOR" in r for r in rec["reasons"]))
        rec2 = self._one({"hz": 0, "voltage_v": 0.0, "current_a": 1.0, "loss_w": 0.0})["results"][0]
        self.assertEqual(rec2["audit_status"], ma.STATUS_FAILED)
        self.assertTrue(any("ZERO_OR_NONPOSITIVE_POWER" in r for r in rec2["reasons"]))
        rec3 = self._one({"hz": 0, "voltage_v": 0.01, "current_a": 1.0, "loss_w": -0.01})["results"][0]
        self.assertEqual(rec3["audit_status"], ma.STATUS_FAILED)

    def test_nan_and_inf_values_fail(self):
        for bad in (float("nan"), float("inf"), "nan", "Infinity"):
            with self.subTest(bad=bad):
                rec = self._one({"hz": 0, "voltage_v": bad, "current_a": 1.0, "loss_w": 0.01})["results"][0]
                self.assertEqual(rec["audit_status"], ma.STATUS_FAILED)
                self.assertTrue(any("NONFINITE_VALUE" in r for r in rec["reasons"]))

    def test_peak_rms_mixing_fails(self):
        rec_peak = self._one({
            "hz": 100000, "voltage_v": 0.01, "current_a": 1.0, "loss_w": 0.01,
            "convention": "peak", "voltage_source": "field", "loss_source": "solid",
        })["results"][0]
        self.assertEqual(rec_peak["audit_status"], ma.STATUS_FAILED)
        self.assertTrue(any("PEAK_RMS_CONVENTION_MIXED" in r for r in rec_peak["reasons"]))
        rec_ratio = self._one({
            "hz": 100000, "voltage_v": 0.01, "current_a": 1.41421356, "drive_rms_a": 1.0,
            "loss_w": 0.01, "phasor": "RMS exp(+jwt)", "voltage_source": "field", "loss_source": "solid",
        })["results"][0]
        self.assertEqual(rec_ratio["audit_status"], ma.STATUS_FAILED)
        self.assertTrue(any("sqrt(2)" in r or "PEAK_RMS_CONVENTION_MIXED" in r for r in rec_ratio["reasons"]))
        rec_both = self._one({
            "hz": 100000, "voltage_v": 0.01, "current_a": 1.0, "current_peak_a": 1.0,
            "current_rms_a": 1.0, "loss_w": 0.01, "phasor": "RMS",
            "voltage_source": "field", "loss_source": "solid",
        })["results"][0]
        self.assertEqual(rec_both["audit_status"], ma.STATUS_FAILED)
        self.assertTrue(any("current_peak_a" in r for r in rec_both["reasons"]))
        rec_dc_rms = self._one({
            "hz": 0, "voltage_v": 0.01, "current_a": 1.0, "loss_w": 0.01, "phasor": "RMS exp(+jwt)",
        })["results"][0]
        self.assertEqual(rec_dc_rms["audit_status"], ma.STATUS_FAILED)
        self.assertTrue(rec_dc_rms["checks"]["peak_rms_mixed"])

    def test_ac_same_source_z_and_loss_is_unverified(self):
        amp = 1.0 / math.sqrt(2.0)
        z = complex(0.0025, 0.0016)
        v = z * amp
        record = {
            "hz": 100000,
            "Z_ohm_re": z.real,
            "Z_ohm_im": z.imag,
            "loop_voltage_v_re": v.real,
            "loop_voltage_v_im": v.imag,
            "i_top_a_re": amp,
            "i_top_a_im": 0.0,
            "i_bottom_a_re": -amp,
            "i_bottom_a_im": 0.0,
            "loss_w": 0.0025 * amp * amp,
            "complex_power_va_re": 0.0025 * amp * amp,
            "complex_power_va_im": 0.0016 * amp * amp,
            "drive_rms_a": amp,
            "phasor": "RMS exp(+jwt), terminal cuts positive +x, via positive down",
        }
        out = self._one(record)
        self.assertEqual(out["status"], ma.STATUS_SOLVED_UNVERIFIED)
        rec = out["results"][0]
        self.assertEqual(rec["audit_status"], ma.STATUS_SOLVED_UNVERIFIED)
        self.assertIn("INDEPENDENT_POWER_CLOSURE_UNVERIFIED", rec["reasons"])
        self.assertEqual(rec["independent_power_closure"], "UNVERIFIED")
        self.assertTrue(rec["checks"]["z_voltage_derivation_detected"])
        self.assertEqual(out["ac_independent_power_closure"], "UNVERIFIED")

    def test_ac_explicit_independent_sources_can_pass(self):
        record = {
            "case_id": "ac_independent_ok",
            "hz": 100000,
            "voltage_v": complex(0.01, 0.002),
            "current_a": 1.0,
            "loss_w": 0.01,
            "convention": "rms",
            "voltage_source": "field_integral_independent",
            "current_source": "surface_quadrature_independent",
            "loss_source": "ohmic_volume_integral",
        }
        out = self._one(record)
        rec = out["results"][0]
        self.assertEqual(rec["audit_status"], ma.STATUS_VERIFIED)
        self.assertEqual(rec["independent_power_closure"], "VERIFIED")
        self.assertEqual(out["ac_independent_power_closure"], "VERIFIED")

    def test_ac_explicit_derived_voltage_source_is_unverified(self):
        record = {
            "hz": 100000,
            "voltage_v": complex(0.01, 0.0),
            "current_a": 1.0,
            "loss_w": 0.01,
            "convention": "rms",
            "voltage_source": "Z*I (impedance matrix)",
            "current_source": "terminal_cut",
            "loss_source": "solid_loss",
        }
        rec = self._one(record)["results"][0]
        self.assertEqual(rec["audit_status"], ma.STATUS_SOLVED_UNVERIFIED)
        self.assertIn("INDEPENDENT_POWER_CLOSURE_UNVERIFIED", rec["reasons"])

    def test_ac_closure_mismatch_fails(self):
        record = {
            "hz": 100000,
            "voltage_v": 0.01,
            "current_a": 1.0,
            "loss_w": 0.02,
            "convention": "rms",
            "voltage_source": "field_integral_independent",
            "current_source": "surface_quadrature",
            "loss_source": "ohmic_volume_integral",
        }
        rec = self._one(record)["results"][0]
        self.assertEqual(rec["audit_status"], ma.STATUS_FAILED)
        self.assertTrue(any("POWER_CLOSURE_MISMATCH" in r for r in rec["reasons"]))

    def test_dc_derived_voltage_source_is_unverified(self):
        for source in ("P/I", "derived from loss", "same_source"):
            with self.subTest(source=source):
                rec = self._one({
                    "hz": 0, "voltage_v": 0.01, "current_a": 1.0, "loss_w": 0.01,
                    "voltage_source": source, "loss_source": "ohmic_volume",
                })["results"][0]
                self.assertEqual(rec["audit_status"], ma.STATUS_SOLVED_UNVERIFIED)
                self.assertIn("INDEPENDENT_POWER_CLOSURE_UNVERIFIED", rec["reasons"])

    def test_kcl_imbalance_and_closure_mismatch_fail(self):
        rec = self._one({
            "hz": 0, "voltage_v": 0.01, "current_a": 1.0, "i_bottom_a": -0.5, "loss_w": 0.01,
        })["results"][0]
        self.assertEqual(rec["audit_status"], ma.STATUS_FAILED)
        self.assertTrue(any("KCL_IMBALANCE" in r for r in rec["reasons"]))
        rec2 = self._one({"hz": 0, "voltage_v": 0.01, "current_a": 1.0, "loss_w": 0.02})["results"][0]
        self.assertEqual(rec2["audit_status"], ma.STATUS_FAILED)
        self.assertTrue(any("POWER_CLOSURE_MISMATCH" in r for r in rec2["reasons"]))
        self.assertTrue(any("RESISTANCE_CLOSURE_MISMATCH" in r for r in rec2["reasons"]))


class TerminalAuditRealCsvTests(unittest.TestCase):
    def test_real_terminals_csv_audit_summary(self):
        before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in EVIDENCE_FILES}
        out = ma.audit_terminal_records()
        self.assertTrue(out["available"])
        self.assertEqual(out["records_total"], 48)
        self.assertEqual(out["solver_reported_verified"], 48)
        self.assertEqual(out["audit_verified_count"], 12)
        self.assertEqual(out["solved_unverified_count"], 36)
        self.assertEqual(out["dc_rows"], 12)
        self.assertEqual(out["dc_coarse_rows"], 8)
        self.assertEqual(out["dc_fine_rows"], 4)
        self.assertEqual(out["ac_rows"], 36)
        self.assertAlmostEqual(out["kcl_max_fraction"], 0.00046278347285521573, places=14)
        self.assertAlmostEqual(out["kcl_max_percent"], 0.046278347285521576, places=9)
        self.assertAlmostEqual(out["power_deviation_max_fraction"], 0.0006126602411862979, places=14)
        self.assertAlmostEqual(out["power_deviation_max_percent"], 0.061266024118629796, places=9)
        self.assertEqual(out["ac_independent_power_closure"], "UNVERIFIED")
        self.assertEqual(out["fine_duplicates"], 0)
        self.assertEqual(out["fine_unique_case_ids"], 16)
        self.assertEqual(out["fine_check"], "PASS_NO_DUPLICATES")
        self.assertEqual(out["verification_denominator"], "RMS")
        summary = out["summary"]
        self.assertEqual(summary["records"], 48)
        self.assertEqual(summary["dc_rows"], 12)
        self.assertEqual(summary["audit_verified_count"], 12)
        self.assertEqual(summary["solved_unverified_count"], 36)
        self.assertEqual(summary["counts"][ma.STATUS_VERIFIED], 12)
        self.assertEqual(summary["counts"][ma.STATUS_SOLVED_UNVERIFIED], 36)
        self.assertFalse(summary["complete_verified"])
        dc_results = [r for r in out["results"] if r["mode"] == "dc"]
        ac_results = [r for r in out["results"] if r["mode"] == "ac"]
        self.assertEqual(len(dc_results), 12)
        self.assertEqual(len(ac_results), 36)
        self.assertTrue(all(r["audit_status"] == ma.STATUS_VERIFIED for r in dc_results))
        self.assertTrue(all(r["audit_status"] == ma.STATUS_SOLVED_UNVERIFIED for r in ac_results))
        self.assertTrue(all("INDEPENDENT_POWER_CLOSURE_UNVERIFIED" in r["reasons"] for r in ac_results))
        json.dumps(out, allow_nan=False)
        after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in EVIDENCE_FILES}
        self.assertEqual(before, after)

    def test_missing_source_returns_usable_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does_not_exist.csv"
            out = ma.audit_terminal_records(source_path=missing)
        self.assertFalse(out["available"])
        self.assertEqual(out["status"], "SOURCE_UNAVAILABLE")
        self.assertEqual(out["records_total"], 0)
        self.assertEqual(out["summary"]["records"], 0)
        self.assertEqual(out["summary"]["ac_independent_power_closure"], "UNVERIFIED")
        self.assertTrue(out["warnings"])
        json.dumps(out, allow_nan=False)

    def test_csv_text_input(self):
        text = "case_id,hz,voltage_v,current_a,loss_w,state\nrow1,0,0.0025,1.0,0.0025,VERIFIED\n"
        out = ma.audit_terminal_records(text)
        self.assertEqual(out["records_total"], 1)
        self.assertEqual(out["audit_verified_count"], 1)
        self.assertEqual(out["results"][0]["audit_status"], ma.STATUS_VERIFIED)

    def test_directory_path_is_graceful(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = ma.audit_terminal_records(source_path=tmp)
        self.assertFalse(out["available"])
        self.assertEqual(out["status"], "SOURCE_UNAVAILABLE")
        json.dumps(out, allow_nan=False)


class CatalogAndCompareTests(unittest.TestCase):
    def test_catalog_real_summary(self):
        before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in EVIDENCE_FILES}
        cat = ma.catalog_maxwell_evidence()
        self.assertEqual(cat["hardware"], "NOT_RELEASED")
        self.assertTrue(cat["read_only"])
        self.assertEqual(cat["missing"], [])
        self.assertEqual(cat["status"], "OK")
        cats = cat["categories"]
        for name in (
            "pm020_terminal", "pm020_spps", "pm020_plecs_excluded",
            "v016_2via_benchmark", "v017_lowfreq_quasi_dc",
            "v018_dc_conduction_blocked", "old_9_missing_terminal",
        ):
            self.assertIn(name, cats)
        for name, entry in cats.items():
            for key in ("status", "values", "units", "path", "boundary", "warnings"):
                self.assertIn(key, entry, f"{name} missing {key}")

        term = cats["pm020_terminal"]
        self.assertTrue(term["available"])
        self.assertEqual(term["status"], "VERIFIED")
        self.assertEqual(term["values"]["records"], 48)
        self.assertEqual(term["values"]["solver_reported_verified"], 48)
        self.assertEqual(term["values"]["dc_rows"], 12)
        self.assertEqual(term["values"]["dc_coarse_rows"], 8)
        self.assertEqual(term["values"]["dc_fine_rows"], 4)
        self.assertEqual(term["values"]["ac_rows"], 36)
        self.assertEqual(term["values"]["terminal_audit"]["audit_verified_count"], 12)
        self.assertEqual(term["values"]["ac_independent_power_closure"], "UNVERIFIED")
        self.assertAlmostEqual(term["values"]["kcl_max_percent"], 0.0462783472855, places=8)
        self.assertAlmostEqual(term["values"]["power_deviation_max_percent"], 0.0612660241186, places=8)

        spps = cats["pm020_spps"]
        self.assertTrue(spps["available"])
        self.assertEqual(spps["status"], "VERIFIED")
        self.assertEqual(spps["values"]["runs"], 2)
        self.assertIn("coarse", spps["values"])
        self.assertIn("fine", spps["values"])
        self.assertTrue(spps["values"]["plecs_excluded_from_maxwell_count"])
        self.assertEqual(cats["pm020_plecs_excluded"]["status"], "EXCLUDED_FROM_MAXWELL_COUNT")
        self.assertTrue(cats["pm020_plecs_excluded"]["values"]["excluded"])

        v016 = cats["v016_2via_benchmark"]
        self.assertEqual(v016["status"], "VERIFIED_LIVE_BENCHMARK")
        self.assertAlmostEqual(v016["values"]["r_ac_100k_fine_mohm"], 2.415683894, places=9)
        self.assertAlmostEqual(v016["values"]["r_ac_100k_coarse_mohm"], 2.416328138, places=9)
        self.assertAlmostEqual(v016["values"]["r_ac_400k_coarse_mohm"], 2.561313438, places=9)
        self.assertAlmostEqual(v016["values"]["r_ac_400k_fine_mohm"], 2.561306864, places=9)
        self.assertAlmostEqual(v016["values"]["mesh_change_100k_pct"], -0.026662107263846203, places=9)
        self.assertAlmostEqual(v016["values"]["frequency_change_100k_to_400k_fine_pct"], 6.0282295362275695, places=9)

        v017 = cats["v017_lowfreq_quasi_dc"]
        self.assertEqual(v017["status"], "UNVERIFIED_LIVE")
        self.assertAlmostEqual(v017["values"]["r_ac_100hz_mohm"], 2.386988992, places=9)
        self.assertAlmostEqual(v017["values"]["r_ac_1khz_mohm"], 2.386992622, places=9)
        self.assertFalse(v017["values"]["is_certified_rdc"])
        self.assertFalse(v017["values"]["is_dc_conduction_result"])

        v018 = cats["v018_dc_conduction_blocked"]
        self.assertEqual(v018["status"], "BLOCKED")
        self.assertIsNone(v018["values"]["r_dc_mohm"])
        self.assertFalse(v018["values"]["real_dc_conduction_solved"])
        self.assertEqual(v018["values"]["case_status"], "BLOCKED_PREFLIGHT")
        self.assertAlmostEqual(v018["values"]["memory_available_gb"], 4.177, places=3)
        self.assertEqual(v018["values"]["memory_gate_gb"], 5.0)

        old9 = cats["old_9_missing_terminal"]
        self.assertEqual(old9["status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
        self.assertEqual(old9["values"]["cases_solved"], 9)
        self.assertEqual(old9["values"]["solved_with_terminal_currents"], 0)
        self.assertEqual(old9["values"]["solved_with_terminal_voltages"], 0)
        self.assertEqual(old9["values"]["solved_with_terminal_complex_power"], 0)
        self.assertEqual(len(old9["values"]["solved_cases_missing_terminal_evidence"]), 9)
        self.assertEqual(len(old9["values"]["legacy_sources"]), 5)

        self.assertEqual(cat["summary"]["maxwell_terminal_rows"], 48)
        self.assertEqual(cat["summary"]["maxwell_dc_rows"], 12)
        self.assertEqual(cat["summary"]["plecs_counted_as_maxwell"], False)
        json.dumps(cat, allow_nan=False)
        after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in EVIDENCE_FILES}
        self.assertEqual(before, after)

    def test_catalog_missing_root_keeps_compact_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            cat = ma.catalog_maxwell_evidence(root=tmp)
        self.assertEqual(cat["status"], "PARTIAL_MISSING_SOURCES")
        self.assertTrue(cat["missing"])
        cats = cat["categories"]
        for name in ("pm020_terminal", "pm020_spps", "v016_2via_benchmark", "v017_lowfreq_quasi_dc", "v018_dc_conduction_blocked", "old_9_missing_terminal"):
            entry = cats[name]
            self.assertFalse(entry["available"], name)
            self.assertEqual(entry["status"], "MISSING", name)
            self.assertTrue(entry["from_compact_summary"], name)
            self.assertIn("status", entry["compact_summary"], name)
            self.assertIsInstance(entry["values"], dict, name)
            self.assertTrue(entry["warnings"], name)
        self.assertEqual(cats["v016_2via_benchmark"]["last_known_status"], "VERIFIED_LIVE_BENCHMARK")
        self.assertAlmostEqual(cats["v016_2via_benchmark"]["values"]["r_ac_100k_fine_mohm"], 2.415683894)
        self.assertEqual(cats["v017_lowfreq_quasi_dc"]["last_known_status"], "UNVERIFIED_LIVE")
        self.assertEqual(cats["v018_dc_conduction_blocked"]["last_known_status"], "BLOCKED")
        self.assertIsNone(cats["v018_dc_conduction_blocked"]["values"]["r_dc_mohm"])
        self.assertEqual(cats["old_9_missing_terminal"]["values"]["cases_solved"], 9)
        self.assertEqual(cats["pm020_terminal"]["values"]["records"], 48)
        self.assertTrue(any("compact" in w for w in cat["warnings"]))
        json.dumps(cat, allow_nan=False)

    def test_compare_ac_dc_anchors_real(self):
        cmp = ma.compare_ac_dc_anchors()
        self.assertEqual(cmp["hardware"], "NOT_RELEASED")
        self.assertEqual(cmp["status"], "OK")
        self.assertTrue(all(cmp["available"].values()))
        anchors = cmp["anchors"]
        self.assertAlmostEqual(anchors["quasi_dc_100hz_mohm"], 2.386988992)
        self.assertAlmostEqual(anchors["quasi_dc_1khz_mohm"], 2.386992622)
        self.assertAlmostEqual(anchors["v016_100k_fine_mohm"], 2.415683894)
        self.assertAlmostEqual(anchors["v016_400k_fine_mohm"], 2.561306864)
        self.assertAlmostEqual(anchors["pm020_dc_fine_mohm"]["bare_axial"], 2.4946581350353647)
        self.assertIsNone(anchors["v018_dc_conduction_r_dc_mohm"])

        ft = cmp["frequency_trend"]
        self.assertAlmostEqual(ft["quasi_dc_1khz_vs_100hz"]["relative_change_pct"], 0.000152074434, places=9)
        self.assertAlmostEqual(ft["v016_100k_to_400k_coarse"]["relative_change_pct"], 6.000232241636039, places=9)
        self.assertAlmostEqual(ft["v016_100k_to_400k_fine"]["relative_change_pct"], 6.0282295362275695, places=9)
        self.assertAlmostEqual(ft["pm020_fine_100k_to_400k_by_variant_layout"]["bare_axial"], 4.797264359237663, places=8)

        md = cmp["mesh_differences"]
        self.assertAlmostEqual(md["v016_100k_fine_vs_coarse_pct"], -0.026662107263846203, places=9)
        self.assertAlmostEqual(md["v016_400k_fine_vs_coarse_pct"], -0.000256665189906853, places=10)
        self.assertAlmostEqual(md["pm020_mesh_fraction_max"], 0.0015032264037391219, places=12)
        self.assertEqual(md["pm020_coarse_repeat_fraction_max"], 0.0)

        qv = cmp["quasi_dc_vs_v016_100k"]["100hz_vs_100k_fine"]
        self.assertAlmostEqual(qv["relative_difference_pct"], -1.187858315041601, places=9)
        qm = cmp["quasi_dc_vs_pm020_dc"]["quasi_dc_100hz_vs_pm020_dc_fine_relative_pct"]
        self.assertAlmostEqual(qm["bare_axial"], -4.315987891216134, places=8)
        self.assertAlmostEqual(qm["landed_axial"], -2.433456569965864, places=8)

        dc = cmp["dc_conduction_status"]
        self.assertEqual(dc["v018_dc_conduction_status"], "BLOCKED")
        self.assertIsNone(dc["v018_r_dc_mohm"])
        self.assertEqual(dc["pm020_real_dc_conduction_rows"], 12)
        old9 = cmp["old_9_missing_terminal"]
        self.assertEqual(old9["status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
        self.assertEqual(old9["cases_solved"], 9)
        self.assertEqual(len(old9["solved_cases_missing_terminal_evidence"]), 9)
        self.assertTrue(cmp["warnings"])
        json.dumps(cmp, allow_nan=False)

    def test_compare_missing_root_is_graceful(self):
        with tempfile.TemporaryDirectory() as tmp:
            cmp = ma.compare_ac_dc_anchors(root=tmp)
        self.assertEqual(cmp["status"], "PARTIAL_MISSING_SOURCES")
        self.assertFalse(any(cmp["available"].values()))
        self.assertAlmostEqual(cmp["anchors"]["quasi_dc_100hz_mohm"], 2.386988992)
        self.assertAlmostEqual(cmp["anchors"]["v016_100k_fine_mohm"], 2.415683894)
        self.assertEqual(cmp["dc_conduction_status"]["v018_dc_conduction_status"], "BLOCKED")
        self.assertEqual(cmp["old_9_missing_terminal"]["cases_solved"], 9)
        self.assertTrue(cmp["warnings"])
        json.dumps(cmp, allow_nan=False)


class PlanAndRunTests(unittest.TestCase):
    def test_plan_defaults_hash_and_json(self):
        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True, free_gib=6.5)) as pf:
            plan1 = ma.plan_dc_case({})
            plan2 = ma.plan_dc_case({})
        self.assertTrue(plan1["ok"])
        self.assertEqual(plan1["status"], "PLANNED_READY")
        self.assertTrue(plan1["preflight_ok"])
        self.assertTrue(plan1["executable_now"])
        self.assertFalse(plan1["executed"])
        self.assertFalse(plan1["launch_attempted"])
        self.assertFalse(plan1["solve_executed"])
        self.assertFalse(plan1["verified_live"])
        self.assertEqual(plan1["hardware"], "NOT_RELEASED")
        self.assertRegex(plan1["input_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(plan1["input_sha256"], plan2["input_sha256"])
        pf.assert_called_with(require_gib=5.0)
        spec = plan1["spec"]
        self.assertEqual(spec["solver"]["solution_type"], "DC Conduction")
        self.assertEqual(spec["geometry"]["via_layout"], "2via")
        self.assertAlmostEqual(spec["geometry"]["top_copper_length_m"], 0.012)
        self.assertAlmostEqual(spec["material"]["conductivity_s_per_m"], 58.0e6)
        self.assertAlmostEqual(spec["excitation"]["current_a"], 1.0)
        self.assertEqual(spec["terminals"]["in"]["name"], "I_in")
        self.assertEqual(spec["terminals"]["out"]["name"], "Sink_out")
        self.assertEqual(spec["budget"]["min_free_gib"], 5.0)
        self.assertEqual(spec["setup"]["maximum_passes"], 12)
        self.assertEqual(spec["mesh"]["max_length_mm"], 0.2)
        self.assertEqual(spec["mesh"]["max_elements"], 150000)
        self.assertTrue(spec["outputs"]["confirm_independent_v_i_p"])
        for name in (
            "terminal_voltage_v", "terminal_current_in_a", "terminal_current_out_a",
            "ohmic_loss_w", "r_v_from_voltage_ohm", "r_p_from_loss_ohm", "kcl_fraction", "power_fraction",
        ):
            self.assertIn(name, spec["outputs"]["required_outputs"])
        self.assertTrue(plan1["adapter"]["compatible"])
        self.assertEqual(plan1["adapter"]["differences"], [])
        json.dumps(plan1, allow_nan=False)

    def test_plan_aliases_campaign_geometry_and_budget_clamp(self):
        case = {
            "case_id": "campaign_style",
            "geometry": {
                "length_m": 0.012, "width_m": 0.003, "foil_m": 0.000035,
                "drill_m": 0.0003, "plating_m": 0.000025, "height_m": 0.0016,
            },
            "material": {"sigma_s_m": 58000000, "temperature_c": 20},
            "current_a": 1.0,
            "budget": {"min_free_gib": 3.0, "total_budget_s": 700, "case_timebox_s": 600},
        }
        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)) as pf:
            plan = ma.plan_dc_case(case)
        self.assertTrue(plan["adapter"]["compatible"])
        self.assertEqual(plan["spec"]["budget"]["min_free_gib"], 5.0)
        self.assertEqual(plan["spec"]["budget"]["min_free_gib_requested"], 3.0)
        self.assertTrue(any("not lowered" in w or "below the 5.0 GiB floor" in w for w in plan["warnings"]))
        pf.assert_called_with(require_gib=5.0)

    def test_plan_preflight_blocked_status(self):
        blocked = _fake_preflight(ok=False, free_gib=4.2, reasons=["available physical memory 4.2 GiB < gate 5 GiB"], processes=_processes(**{"ansysedt.exe": [20600]}))
        with mock.patch.object(ma, "preflight_maxwell", return_value=blocked):
            plan = ma.plan_dc_case({})
        self.assertEqual(plan["status"], "PLANNED_BLOCKED_PREFLIGHT")
        self.assertFalse(plan["executable_now"])
        self.assertFalse(plan["preflight_ok"])
        self.assertEqual(plan["preflight"]["status"], "BLOCKED")
        self.assertFalse(plan["executed"])

    def test_plan_adapter_incompatible_flag(self):
        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)):
            plan = ma.plan_dc_case({"geometry": {"length_m": 0.015}})
        self.assertTrue(plan["ok"])
        self.assertFalse(plan["adapter"]["compatible"])
        self.assertEqual(plan["status"], "PLANNED_ADAPTER_INCOMPATIBLE")
        self.assertTrue(any("top_copper_length_m" in d or "bottom_copper_length_m" in d for d in plan["adapter"]["differences"]))
        self.assertFalse(plan["executable_now"])

    def test_plan_validation_rejects_invalid_inputs(self):
        bad_cases = [
            {"geometry": {"length_m": -1.0}},
            {"geometry": {"length_m": float("nan")}},
            {"geometry": {"length_m": True}},
            {"geometry": {"via_layout": "3x3"}},
            {"geometry": {"unknown": 1}},
            {"geometry": {"via_centers_m": [[0.006, 0.0]]}},
            {"geometry": {"via_centers_m": [[0.02, 0.0], [0.01, 0.0]]}},
            {"material": {"conductivity_s_per_m": 0}},
            {"material": {"conductivity_s_per_m": float("inf")}},
            {"material": {"name": "copper"}},
            {"material": {"unknown": 1}},
            {"excitation": {"type": "eddy_current"}},
            {"excitation": {"current_a": 0}},
            {"excitation": {"frequency_hz": 100}},
            {"current_a": -1},
            {"frequency_hz": 100},
            {"budget": {"total_budget_s": 800}},
            {"budget": {"case_timebox_s": 800}},
            {"budget": {"min_free_gib": 0}},
            {"budget": {"cleanup_reserve_s": 600}},
            {"budget": {"unknown": 1}},
            {"setup": {"minimum_passes": 13}},
            {"setup": {"percent_error": 0}},
            {"setup": {"percent_error": 51}},
            {"setup": {"percent_refinement": 101}},
            {"setup": {"cores": 0}},
            {"setup": {"cores": 1.5}},
            {"mesh": {"max_length_mm": 0}},
            {"mesh": {"max_elements": 0}},
            {"mesh": {"max_elements": 1.5}},
            {"mesh": {"unknown": 1}},
            {"terminals": {"in": {"boundary": "Voltage"}}},
            {"terminals": {"out": {"name": "I_in"}}},
            {"terminals": {"out": {"boundary": "Voltage"}}},
            {"terminals": {"extra": {"name": "x"}}},
            {"outputs": {"confirm_independent_v_i_p": False}},
            {"outputs": {"required_outputs": ["terminal_voltage_v"]}},
            {"case_id": "bad id!"},
            {"solver": {"solution_type": "EddyCurrent"}},
            {"solver": {"non_graphical": False}},
            {"solver": {"aedt_version": "bad"}},
        ]
        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)) as pf:
            for case in bad_cases:
                with self.subTest(case=case):
                    with self.assertRaises(ValueError):
                        ma.plan_dc_case(case)
        self.assertEqual(pf.call_count, 0)

    def test_run_dry_run_does_not_launch_or_write(self):
        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)) as pf, \
             mock.patch.object(ma, "_invoke_adapter", side_effect=AssertionError("dry-run must not invoke adapter")), \
             mock.patch.object(ma.subprocess, "run", side_effect=AssertionError("dry-run must not run subprocess")):
            plan = ma.plan_dc_case({})
            with tempfile.TemporaryDirectory() as tmp:
                out_dir = Path(tmp) / "run_out"
                res = ma.run_dc_case(plan, out_dir, allow_live=False)
                self.assertFalse(out_dir.exists())
        self.assertEqual(res["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
        self.assertTrue(res["ok"])
        self.assertFalse(res["executed"])
        self.assertFalse(res["launch_attempted"])
        self.assertFalse(res["solver_invoked"])
        self.assertFalse(res["verified_live"])
        self.assertTrue(res["executable_now"])
        self.assertEqual(res["input_sha256"], plan["input_sha256"])
        self.assertEqual(res["hardware"], "NOT_RELEASED")
        flags = res["planned_command"]
        self.assertIn("--execute", flags)
        idx = flags.index("--memory-gate-gb")
        self.assertGreaterEqual(float(flags[idx + 1]), 5.0)
        json.dumps(res, allow_nan=False)

    def test_run_live_preflight_blocked_never_invokes_adapter(self):
        blocked = _fake_preflight(
            ok=False, free_gib=4.1,
            reasons=["available physical memory 4.1 GiB < gate 5 GiB", "pre-existing AEDT-related process(es) found: ansysedt.exe=[20600]"],
            processes=_processes(**{"ansysedt.exe": [20600]}),
        )
        with mock.patch.object(ma, "preflight_maxwell", return_value=blocked), \
             mock.patch.object(ma, "_invoke_adapter", side_effect=AssertionError("blocked preflight must not invoke adapter")):
            with tempfile.TemporaryDirectory() as tmp:
                out_dir = Path(tmp) / "blocked_out"
                res = ma.run_dc_case({}, out_dir, allow_live=True)
                self.assertFalse(out_dir.exists())
        self.assertEqual(res["status"], "BLOCKED")
        self.assertFalse(res["ok"])
        self.assertFalse(res["executed"])
        self.assertFalse(res["launch_attempted"])
        self.assertFalse(res["solver_invoked"])
        self.assertEqual(len(res["reasons"]), 2)
        self.assertAlmostEqual(res["preflight"]["free_gib"], 4.1)
        self.assertEqual(res["preflight"]["processes"]["ansysedt.exe"], [20600])
        self.assertEqual(res["memory"]["free_gib_before"], 4.1)
        json.dumps(res, allow_nan=False)

    def test_run_live_mocked_success(self):
        captured: list[list[str]] = []

        def fake_invoke(cmd, timeout_s):
            captured.append(list(cmd))
            out_dir = Path(cmd[cmd.index("--outdir") + 1])
            (out_dir / "via3d_dc_summary.json").write_text(
                json.dumps({
                    "status": "VERIFIED_LIVE_DC",
                    "run_id": "dc_2via_coupon_1a_coarse",
                    "status_reason": "mock solved",
                    "dc_anchor": {"r_dc_mohm": 2.45, "raw_ohmic_loss_w": 0.00245, "terminal_voltage_v": 0.00245},
                    "cases": [{"case_status": "SOLVED", "solved": True}],
                }),
                encoding="utf-8",
            )
            return {"returncode": 0, "stdout": "mock ok", "stderr": "", "timed_out": False, "error": None, "elapsed_s": 1.25}

        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True, free_gib=6.5)), \
             mock.patch.object(ma, "_invoke_adapter", side_effect=fake_invoke), \
             mock.patch.object(ma, "_query_memory", return_value=_mem_info(6.1)), \
             mock.patch.object(ma, "_scan_processes", return_value=(_processes(), {"available": True, "method": "mock", "error": None})):
            with tempfile.TemporaryDirectory() as tmp:
                out_dir = Path(tmp) / "live_success"
                plan = ma.plan_dc_case({})
                res = ma.run_dc_case(plan, out_dir, allow_live=True)
                self.assertTrue(out_dir.is_dir())
                self.assertTrue((out_dir / "via3d_dc_summary.json").is_file())
                self.assertTrue((out_dir / "studio_dc_case_receipt.json").is_file())
                receipt = json.loads((out_dir / "studio_dc_case_receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(res["status"], "VERIFIED_LIVE_DC")
        self.assertTrue(res["ok"])
        self.assertTrue(res["executed"])
        self.assertTrue(res["launch_attempted"])
        self.assertTrue(res["solver_invoked"])
        self.assertTrue(res["verified_live"])
        self.assertEqual(res["returncode"], 0)
        self.assertFalse(res["timed_out"])
        self.assertAlmostEqual(res["elapsed_s"], 1.25)
        self.assertEqual(res["receipt_file"], "studio_dc_case_receipt.json")
        self.assertEqual(res["adapter_summary"]["r_dc_mohm"], 2.45)
        self.assertAlmostEqual(res["memory"]["free_gib_before"], 6.5)
        self.assertAlmostEqual(res["memory"]["free_gib_after"], 6.1)
        self.assertEqual(receipt["status"], "VERIFIED_LIVE_DC")
        self.assertEqual(len(captured), 1)
        cmd = captured[0]
        self.assertIn("--execute", cmd)
        self.assertIn("run_maxwell_via_dc_v018.py", " ".join(cmd))
        self.assertGreaterEqual(float(cmd[cmd.index("--memory-gate-gb") + 1]), 5.0)
        self.assertEqual(res["timeout_s"], 760.0)
        json.dumps(res, allow_nan=False)

    def test_run_live_failure_preserves_partial_outputs(self):
        def fake_invoke(cmd, timeout_s):
            out_dir = Path(cmd[cmd.index("--outdir") + 1])
            (out_dir / "run.log").write_text("partial solver failure log", encoding="utf-8")
            return {"returncode": 1, "stdout": "", "stderr": "adapter failed: mock", "timed_out": False, "error": None, "elapsed_s": 2.0}

        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)), \
             mock.patch.object(ma, "_invoke_adapter", side_effect=fake_invoke), \
             mock.patch.object(ma, "_query_memory", return_value=_mem_info(5.8)), \
             mock.patch.object(ma, "_scan_processes", return_value=(_processes(), {"available": True, "method": "mock", "error": None})):
            with tempfile.TemporaryDirectory() as tmp:
                out_dir = Path(tmp) / "live_fail"
                res = ma.run_dc_case({}, out_dir, allow_live=True)
                self.assertTrue((out_dir / "run.log").is_file())
                self.assertEqual((out_dir / "run.log").read_text(encoding="utf-8"), "partial solver failure log")
                self.assertTrue((out_dir / "studio_dc_case_receipt.json").is_file())
        self.assertEqual(res["status"], "FAILED")
        self.assertFalse(res["ok"])
        self.assertTrue(res["executed"])
        self.assertTrue(res["launch_attempted"])
        self.assertFalse(res["verified_live"])
        self.assertEqual(res["returncode"], 1)
        self.assertIn("mock", res["stderr_tail"])
        self.assertTrue(res["reasons"])
        self.assertTrue(res["artifacts_preserved"])
        json.dumps(res, allow_nan=False)

    def test_run_live_timeout_recorded(self):
        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)), \
             mock.patch.object(ma.subprocess, "run", side_effect=subprocess.TimeoutExpired(cmd=["adapter"], timeout=760.0, output=b"partial")), \
             mock.patch.object(ma, "_query_memory", return_value=_mem_info(5.9)), \
             mock.patch.object(ma, "_scan_processes", return_value=(_processes(), {"available": True, "method": "mock", "error": None})):
            with tempfile.TemporaryDirectory() as tmp:
                out_dir = Path(tmp) / "live_timeout"
                res = ma.run_dc_case({}, out_dir, allow_live=True)
                self.assertTrue(out_dir.is_dir())
                self.assertTrue((out_dir / "studio_dc_case_receipt.json").is_file())
        self.assertEqual(res["status"], "TIMEOUT")
        self.assertFalse(res["ok"])
        self.assertTrue(res["executed"])
        self.assertTrue(res["timed_out"])
        self.assertIsNone(res["returncode"])
        self.assertIn("TimeoutExpired", res["reasons"][0])
        self.assertIn("760.0", res["reasons"][0])
        self.assertEqual(res["timeout_s"], 760.0)
        self.assertAlmostEqual(res["memory"]["free_gib_after"], 5.9)
        json.dumps(res, allow_nan=False)

    def test_run_live_refuses_existing_out_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "existing"
            out_dir.mkdir()
            sentinel = out_dir / "sentinel.txt"
            sentinel.write_text("keep me", encoding="utf-8")
            with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)), \
                 mock.patch.object(ma, "_invoke_adapter", side_effect=AssertionError("existing out_dir must block adapter")):
                res = ma.run_dc_case({}, out_dir, allow_live=True)
            self.assertEqual(res["status"], "BLOCKED")
            self.assertTrue(any("will not be overwritten" in r for r in res["reasons"]))
            self.assertFalse(res["executed"])
            self.assertFalse(res["launch_attempted"])
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep me")
            self.assertEqual(sorted(p.name for p in out_dir.iterdir()), ["sentinel.txt"])

    def test_run_live_incompatible_spec_is_blocked(self):
        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)), \
             mock.patch.object(ma, "_invoke_adapter", side_effect=AssertionError("incompatible spec must block adapter")):
            plan = ma.plan_dc_case({"geometry": {"length_m": 0.015}})
            with tempfile.TemporaryDirectory() as tmp:
                out_dir = Path(tmp) / "incompatible"
                res = ma.run_dc_case(plan, out_dir, allow_live=True)
                self.assertFalse(out_dir.exists())
        self.assertEqual(res["status"], "BLOCKED")
        self.assertFalse(res["adapter"]["compatible"])
        self.assertTrue(any("adapter_incompatible" in r for r in res["reasons"]))

    def test_run_live_missing_summary_is_failed(self):
        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)), \
             mock.patch.object(ma, "_invoke_adapter", return_value={"returncode": 0, "stdout": "no artifact", "stderr": "", "timed_out": False, "error": None, "elapsed_s": 0.5}), \
             mock.patch.object(ma, "_query_memory", return_value=_mem_info(6.0)), \
             mock.patch.object(ma, "_scan_processes", return_value=(_processes(), {"available": True, "method": "mock", "error": None})):
            with tempfile.TemporaryDirectory() as tmp:
                out_dir = Path(tmp) / "missing_summary"
                res = ma.run_dc_case({}, out_dir, allow_live=True)
                self.assertTrue((out_dir / "studio_dc_case_receipt.json").is_file())
        self.assertEqual(res["status"], "FAILED")
        self.assertFalse(res["verified_live"])
        self.assertTrue(any("via3d_dc_summary.json" in r for r in res["reasons"]))

    def test_run_live_rejects_tampered_plan_hash(self):
        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)):
            plan = ma.plan_dc_case({})
        tampered = json.loads(json.dumps(plan))
        tampered["spec"]["excitation"]["current_a"] = 2.0
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                ma.run_dc_case(tampered, Path(tmp) / "tampered", allow_live=False)

    def test_run_accepts_raw_case_or_plan_spec(self):
        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)), \
             mock.patch.object(ma, "_invoke_adapter", side_effect=AssertionError("dry-run must not invoke adapter")), \
             mock.patch.object(ma.subprocess, "run", side_effect=AssertionError("dry-run must not run subprocess")):
            plan = ma.plan_dc_case({})
            with tempfile.TemporaryDirectory() as tmp:
                res_raw = ma.run_dc_case({}, Path(tmp) / "raw_out", allow_live=False)
                res_spec = ma.run_dc_case(plan["spec"], Path(tmp) / "spec_out", allow_live=False)
        self.assertEqual(res_raw["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
        self.assertEqual(res_spec["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
        self.assertTrue(res_spec["adapter"]["compatible"])


class SafetyAndSerializationTests(unittest.TestCase):
    def test_no_forbidden_solver_or_network_imports(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden = {"ansys", "pyaedt", "aedt", "socket", "requests", "urllib", "http", "xmlrpc", "win32com", "plecs", "femm"}
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0].lower())
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0].lower())
        self.assertFalse(forbidden & imported, f"forbidden imports: {forbidden & imported}")
        self.assertNotIn("Popen", source)

    def test_offline_paths_no_socket_or_subprocess(self):
        with mock.patch.object(ma.subprocess, "run", side_effect=AssertionError("no subprocess.run expected")), \
             mock.patch.object(ma, "_invoke_adapter", side_effect=AssertionError("no adapter invocation expected")), \
             mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)):
            cat = ma.catalog_maxwell_evidence()
            cmp = ma.compare_ac_dc_anchors()
            aud = ma.audit_terminal_records()
            plan = ma.plan_dc_case({})
            with tempfile.TemporaryDirectory() as tmp:
                run = ma.run_dc_case(plan, Path(tmp) / "dry", allow_live=False)
            self.assertEqual(cat["status"], "OK")
            self.assertEqual(cmp["status"], "OK")
            self.assertEqual(aud["records_total"], 48)
            self.assertEqual(run["status"], "UNVERIFIED_DRY_RUN_NOT_EXECUTED")
        json.dumps({"cat": cat, "cmp": cmp, "aud": aud, "plan": plan, "run": run}, allow_nan=False)

    def test_all_public_results_serializable_without_nan(self):
        with mock.patch.object(ma, "preflight_maxwell", return_value=_fake_preflight(ok=True)):
            plan = ma.plan_dc_case({})
        outputs = {
            "catalog": ma.catalog_maxwell_evidence(),
            "audit": ma.audit_terminal_records(),
            "audit_bad": ma.audit_terminal_records([{"hz": 0, "voltage_v": float("nan")}]),
            "compare": ma.compare_ac_dc_anchors(),
            "plan": plan,
        }
        text = json.dumps(outputs, allow_nan=False)
        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)
        self.assertGreater(len(text), 1000)


if __name__ == "__main__":
    unittest.main()
