"""Offline, read-only tests for scripts/check_maxwell_terminal_balance_v018.py (V0.1.8).

The tests never launch AEDT, never import ansys / pyaedt, never modify the real
artifacts and keep every temporary copy under
``D:\\Temp\\19863\\opencode\\v018_terminal_tmp`` when that location exists
(otherwise a standard TemporaryDirectory) and always clean it up.

Coverage
--------
* synthetic fixture suite of the terminal balance calculator: truly balanced AC
  (peak phasor) and DC Conduction (1 A) cases, current imbalance, power
  imbalance, missing fields, non-finite values, wrong units (mW / mA / mOhm as
  ohm / top-level unit block), RMS-vs-peak convention mismatch, reported power
  with RMS factor, multi-winding net ampere-turn balance/imbalance, parallel
  branches, peak-phasor vs DC loss ratio (0.5), Poynting flux corroboration,
  phase / sign / complex-representation tampering, voltage_drop_v mag/phase
  form, flat scalar reported fields and threshold overrides;
* real artifact consistency: the saved
  ``artifacts/validation/maxwell_terminal_balance_v018.json`` matches a fresh
  read-only re-run, is < 150 KB, its Markdown exists, the five existing
  Maxwell summaries keep their pre-V0.1.8 SHA-256, and every solved case is
  judged ``INSUFFICIENT_TERMINAL_EVIDENCE`` / ``UNVERIFIED`` with the expected
  independently recomputed SolidLoss -> R_ac = 2*P/I^2 / k=2 arithmetic;
* read-only scanner tampering on temporary copies: injected flat terminal sum
  fails the case, injected canonical balanced ``terminal_evidence`` passes that
  case (but not the overall verdict), wrong-unit block fails, mOhm-as-ohm
  R_ac fails, non-finite SolidLoss fails, corrupt/missing input is recorded,
  narrative / terminal_props metadata is never counted as terminal evidence,
  and CLI subprocess writes valid compact outputs.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "check_maxwell_terminal_balance_v018.py"
OUT_JSON = ROOT / "artifacts" / "validation" / "maxwell_terminal_balance_v018.json"
OUT_MD = ROOT / "artifacts" / "validation" / "maxwell_terminal_balance_v018.md"
MAX_JSON_BYTES = 150 * 1024

V014_REL = "artifacts/maxwell_via3d/via3d_live_summary.json"
V015_REL = "artifacts/maxwell_via3d_validation/via3d_validation_summary.json"
V016P_REL = "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json"
V016C_REL = "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json"
V017_REL = "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json"
INPUT_RELS = (V014_REL, V015_REL, V016P_REL, V016C_REL, V017_REL)

#: SHA-256 of the read-only historical summaries before V0.1.8 (must never change).
EXPECTED_READONLY_SHA256 = {
    V014_REL: "2d3e225cab5c6a17745b1f77f196001bba8cc324dc314cfb7b5ffee2d352c496",
    V015_REL: "ff850b7ad02e4730b177e1b6010755b30dbee7ed0b271e36702dde2c8e148fdd",
    V016P_REL: "6cf97c4273858767e0d31fcd18d329f9b0f2ed3ec236ef0040a1672b7a7791f2",
    V016C_REL: "6b68d517e7d6220101e9b4daa3fab5001c3624721f59ef9064db4cb5f949324d",
    V017_REL: "39e673d267fa06ffa7fa1473ed92e2dd74a8d5aaf4e768cf021f4b7118d1669c",
}

#: Only use the approved temp location when available; always cleaned up.
_TEMP_BASE = Path(tempfile.gettempdir()) / "pmdos_v018_terminal_tmp"

_spec = importlib.util.spec_from_file_location("check_maxwell_terminal_balance_v018_under_test", SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
tb = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = tb
_spec.loader.exec_module(tb)


def _sha256(path: Path) -> str:
    raw = path.read_bytes()
    return hashlib.sha256(raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _make_tempdir() -> tempfile.TemporaryDirectory[str]:
    if _TEMP_BASE.parent.exists():
        _TEMP_BASE.mkdir(parents=True, exist_ok=True)
        return tempfile.TemporaryDirectory(prefix="test_v018_", dir=str(_TEMP_BASE))
    return tempfile.TemporaryDirectory(prefix="pmdos_v018_")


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


def _case(report: dict[str, Any], uid: str) -> dict[str, Any]:
    matches = [c for c in report["cases"] if c["case_uid"] == uid]
    if len(matches) != 1:
        raise AssertionError(f"expected exactly one case {uid!r}, found {len(matches)}")
    return matches[0]


def _check(result: dict[str, Any], cid: str) -> dict[str, Any]:
    matches = [c for c in result["checks"] if c["id"] == cid]
    if len(matches) != 1:
        raise AssertionError(f"expected exactly one check {cid!r}, found {len(matches)}")
    return matches[0]


def _case_with(report: dict[str, Any], case_id: str) -> dict[str, Any]:
    matches = [c for c in report["cases"] if c["case_id"] == case_id]
    if len(matches) != 1:
        raise AssertionError(f"expected exactly one case_id {case_id!r}, found {len(matches)}")
    return matches[0]


def _flat_check_issues(term: dict[str, Any]) -> list[str]:
    codes: list[str] = []
    for ch in term["checks"]:
        if ch["id"] == "input_schema_and_units":
            for issue in (ch.get("observed") or {}).get("issues", []):
                codes.append(issue["code"])
    return codes


# ---------------------------------------------------------------------------
# Synthetic calculator fixtures
# ---------------------------------------------------------------------------


class TestSyntheticCalculatorFixtures(unittest.TestCase):
    def test_self_test_fixture_suite_all_match(self) -> None:
        st = tb.run_self_test()
        self.assertTrue(st["all_ok"], msg=json.dumps(st, indent=1)[:2000])
        fixtures = tb.build_synthetic_fixtures()
        self.assertEqual(st["total"], len(fixtures))
        self.assertEqual(st["passed"], len(fixtures))
        self.assertEqual(st["failed"], 0)
        self.assertGreaterEqual(st["total"], 25)
        names = {fx["name"] for fx in fixtures}
        for required in (
            "ac_balanced_peak_phasor",
            "ac_current_imbalance",
            "ac_power_imbalance",
            "ac_missing_terminals",
            "ac_missing_solid_loss",
            "ac_missing_voltages",
            "ac_non_finite_current",
            "ac_non_finite_solid_loss",
            "ac_wrong_unit_mw",
            "ac_wrong_unit_ma",
            "ac_resistance_mohm_entered_as_ohm",
            "ac_rms_convention_factor_mismatch",
            "ac_reported_power_rms_factor",
            "dc_balanced_1a",
            "dc_peak_factor2_mismatch",
            "dc_imaginary_component",
            "multi_winding_ampturn_balanced",
            "multi_winding_ampturn_imbalance",
            "parallel_branches_balanced",
            "ac_lowfreq_peak_phasor_vs_dc_ratio",
            "ac_lowfreq_equals_dc_loss",
        ):
            self.assertIn(required, names)

    def test_balanced_ac_recomputed_values_and_checks(self) -> None:
        res = tb.evaluate_terminal_balance(tb._balanced_ac_evidence())
        self.assertEqual(res["status"], "PASS")
        self.assertEqual(res["verdict"], "TERMINAL_BALANCE_PASS")
        self.assertEqual(res["failed_checks"], [])
        self.assertEqual(res["not_evaluable_required_checks"], [])
        self.assertEqual(res["missing_fields"], [])
        rc = res["recomputed"]
        self.assertAlmostEqual(rc["r_loss_from_solid_loss_ohm"], 0.0024, places=12)
        self.assertAlmostEqual(rc["p_terminal_w"], 0.0012, places=12)
        self.assertAlmostEqual(rc["q_terminal_var"], 0.00015, places=12)
        self.assertAlmostEqual(rc["r_from_voltage_ohm"], 0.0024, places=12)
        self.assertAlmostEqual(rc["x_from_voltage_ohm"], 0.0003, places=12)
        self.assertAlmostEqual(rc["implied_factor_k_from_reported_r"], 2.0, places=9)
        self.assertAlmostEqual(rc["kcl_relative_imbalance"], 0.0, places=12)
        self.assertAlmostEqual(rc["r_reported_vs_loss_relative_diff"], 0.0, places=12)
        self.assertAlmostEqual(rc["power_phase_calculated_deg"], math.degrees(math.atan2(0.00015, 0.0012)), places=6)
        for cid in (
            "input_schema_and_units",
            "convention_declared",
            "values_finite_positive",
            "r_loss_recompute",
            "loss_vs_reported_resistance",
            "peak_rms_convention_consistency",
            "kcl_terminal_current_sum",
            "terminal_current_magnitude_vs_reference",
            "terminal_complex_power_real_vs_solid_loss",
            "reported_complex_power_consistency",
            "resistance_from_voltage_vs_loss",
            "terminal_power_phase_consistency",
        ):
            self.assertEqual(_check(res, cid)["status"], "PASS", msg=cid)
        self.assertEqual(_check(res, "net_ampturn_zero")["status"], "NOT_APPLICABLE")
        self.assertEqual(_check(res, "dc_imaginary_component_zero")["status"], "NOT_APPLICABLE")
        self.assertEqual(_check(res, "peak_phasor_vs_dc_loss_ratio")["status"], "NOT_APPLICABLE")

    def test_current_imbalance_fails_kcl(self) -> None:
        ev = tb._balanced_ac_evidence()
        ev["terminals"][1]["current_a"] = {"real": -0.98, "imag": 0.0}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(res["verdict"], "FAILED")
        kcl = _check(res, "kcl_terminal_current_sum")
        self.assertEqual(kcl["status"], "FAIL")
        self.assertAlmostEqual(kcl["observed"]["kcl_relative_imbalance"], 0.02, places=9)
        self.assertEqual(_check(res, "terminal_current_magnitude_vs_reference")["status"], "FAIL")
        self.assertIn("terminal_complex_power_real_vs_solid_loss", [c["id"] for c in res["checks"] if c["status"] == "PASS"])

    def test_power_imbalance_fails_power_and_resistance(self) -> None:
        ev = tb._balanced_ac_evidence()
        ev["terminals"][0]["voltage_v"] = {"real": 0.0031, "imag": 0.0004}
        ev["terminals"][1]["voltage_v"] = {"real": 0.0002, "imag": 0.0001}
        ev.pop("reported_complex_power_va")
        ev.pop("power_phase_deg")
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        pwr = _check(res, "terminal_complex_power_real_vs_solid_loss")
        self.assertEqual(pwr["status"], "FAIL")
        self.assertAlmostEqual(pwr["observed"]["re_terminal_power_w"], 0.00145, places=12)
        self.assertAlmostEqual(pwr["observed"]["relative_difference"], 0.00145 / 0.0012 - 1.0, places=9)
        rv = _check(res, "resistance_from_voltage_vs_loss")
        self.assertEqual(rv["status"], "FAIL")
        self.assertAlmostEqual(rv["observed"]["r_from_voltage_ohm"], 0.0029, places=12)
        self.assertEqual(_check(res, "kcl_terminal_current_sum")["status"], "PASS")

    def test_missing_fields_are_insufficient_not_filled(self) -> None:
        ev = tb._balanced_ac_evidence()
        ev.pop("terminals")
        ev.pop("reported_complex_power_va")
        ev.pop("power_phase_deg")
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
        self.assertEqual(res["verdict"], "UNVERIFIED")
        self.assertEqual(res["failed_checks"], [])
        self.assertIn("terminals[] (per-terminal complex currents)", res["missing_fields"])
        self.assertEqual(
            res["not_evaluable_required_checks"],
            [
                "kcl_terminal_current_sum",
                "terminal_current_magnitude_vs_reference",
                "terminal_complex_power_real_vs_solid_loss",
                "resistance_from_voltage_vs_loss",
            ],
        )
        self.assertEqual(_check(res, "loss_vs_reported_resistance")["status"], "PASS")
        self.assertEqual(_check(res, "peak_rms_convention_consistency")["status"], "PASS")
        self.assertEqual(_check(res, "kcl_terminal_current_sum")["status"], "NOT_EVALUABLE")
        self.assertEqual(res["recomputed"]["r_loss_from_solid_loss_ohm"], 0.0024)

        ev = tb._balanced_ac_evidence()
        ev.pop("solid_loss_w")
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
        self.assertIn("solid_loss_w", res["missing_fields"])

        ev = tb._balanced_ac_evidence()
        for t in ev["terminals"]:
            t.pop("voltage_v")
        ev.pop("reported_complex_power_va")
        ev.pop("power_phase_deg")
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
        self.assertIn("terminals[].voltage_v or voltage_drop_v", res["missing_fields"])
        self.assertEqual(_check(res, "kcl_terminal_current_sum")["status"], "PASS")

    def test_empty_or_invalid_evidence(self) -> None:
        res = tb.evaluate_terminal_balance({})
        self.assertEqual(res["status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
        self.assertEqual(res["verdict"], "UNVERIFIED")
        for field in ("solution_type", "excitation.current_a", "excitation.convention", "solid_loss_w"):
            self.assertIn(field, res["missing_fields"])
        res = tb.evaluate_terminal_balance("not-an-object")
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(_flat_check_issues(res), ["invalid_evidence"])

    def test_non_finite_values_fail(self) -> None:
        ev = tb._balanced_ac_evidence()
        ev["terminals"][0]["current_a"] = {"real": float("nan"), "imag": 0.0}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(_check(res, "input_schema_and_units")["status"], "FAIL")
        self.assertEqual(_flat_check_issues(res), ["non_finite_value"])
        self.assertIn("terminals[I_in].current_a", _check(res, "input_schema_and_units")["observed"]["issues"][0]["field"])

        ev = tb._balanced_ac_evidence()
        ev["solid_loss_w"] = float("inf")
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertIn("non_finite_value", _flat_check_issues(res))

        ev = tb._balanced_ac_evidence()
        ev["solid_loss_w"] = 0.0
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertIn("non_positive_value", _flat_check_issues(res))

        ev = tb._balanced_ac_evidence()
        ev["terminals"][0]["voltage_v"] = {"real": "0.0026", "imag": 0.0}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertIn("non_finite_or_invalid_value", _flat_check_issues(res))

    def test_wrong_units_and_scale_errors(self) -> None:
        ev = tb._balanced_ac_evidence()
        ev["solid_loss_w"] = {"value": 1.2, "unit": "mW"}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(_flat_check_issues(res), ["wrong_unit"])
        self.assertIn("mW", _check(res, "input_schema_and_units")["observed"]["issues"][0]["detail"])

        ev = tb._balanced_ac_evidence()
        ev["terminals"][0]["current_a"] = {"magnitude": 1000.0, "phase_deg": 0.0, "unit": "mA"}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(_flat_check_issues(res), ["wrong_unit"])

        ev = tb._balanced_ac_evidence()
        ev["units"] = {"power": "mW", "current": "A", "voltage": "V", "resistance": "ohm"}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(_flat_check_issues(res), ["wrong_unit"])

        # mOhm value (2.4) entered in the ohm field without a unit label
        ev = tb._balanced_ac_evidence()
        ev["reported_resistance_ohm"] = 2.4
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(set(res["failed_checks"]), {"loss_vs_reported_resistance", "peak_rms_convention_consistency"})
        self.assertAlmostEqual(res["recomputed"]["implied_factor_k_from_reported_r"], 2000.0, places=6)
        self.assertAlmostEqual(res["recomputed"]["r_reported_vs_loss_relative_diff"], 0.999, places=4)

    def test_rms_peak_convention_mismatches(self) -> None:
        ev = tb._balanced_ac_evidence()
        ev["excitation"]["convention"] = "rms"
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        chk = _check(res, "peak_rms_convention_consistency")
        self.assertEqual(chk["status"], "FAIL")
        self.assertEqual(chk["observed"]["expected_factor_k"], 1.0)
        self.assertAlmostEqual(chk["observed"]["implied_factor_k"], 2.0, places=9)

        ev = tb._balanced_ac_evidence()
        ev["reported_complex_power_va"] = {"real": 0.0024, "imag": 0.0003}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(set(res["failed_checks"]), {"reported_complex_power_consistency"})

        ev = tb._balanced_ac_evidence()
        ev["excitation"]["convention"] = "peak_phasor"
        ev["solution_type"] = "DC Conduction"
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(_check(res, "convention_declared")["status"], "FAIL")

    def test_dc_balanced_1a_and_tampering(self) -> None:
        res = tb.evaluate_terminal_balance(tb._balanced_dc_evidence())
        self.assertEqual(res["status"], "PASS")
        self.assertEqual(res["verdict"], "TERMINAL_BALANCE_PASS")
        self.assertAlmostEqual(res["recomputed"]["r_loss_from_solid_loss_ohm"], 0.0024, places=12)
        self.assertAlmostEqual(res["recomputed"]["p_terminal_w"], 0.0024, places=12)
        self.assertAlmostEqual(res["recomputed"]["implied_factor_k_from_reported_r"], 1.0, places=9)
        self.assertEqual(_check(res, "dc_imaginary_component_zero")["status"], "PASS")

        ev = tb._balanced_dc_evidence()
        ev["reported_resistance_ohm"] = 0.0048
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(set(res["failed_checks"]), {"loss_vs_reported_resistance", "peak_rms_convention_consistency"})
        self.assertAlmostEqual(res["recomputed"]["implied_factor_k_from_reported_r"], 2.0, places=9)

        ev = tb._balanced_dc_evidence()
        ev["terminals"][0]["voltage_v"] = {"real": 0.0025, "imag": 0.0001}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertIn("dc_imaginary_component_zero", res["failed_checks"])

    def test_multi_winding_ampere_turn_and_parallel_branches(self) -> None:
        res = tb.evaluate_terminal_balance(tb._multi_winding_evidence())
        self.assertEqual(res["status"], "PASS")
        self.assertEqual(_check(res, "net_ampturn_zero")["status"], "PASS")
        self.assertLessEqual(abs(res["recomputed"]["net_ampturn_a_turns"]["real"]), 1e-12)
        self.assertEqual(_check(res, "terminal_current_magnitude_vs_reference")["status"], "NOT_APPLICABLE")
        self.assertAlmostEqual(res["recomputed"]["p_terminal_w"], 0.012, places=12)
        self.assertAlmostEqual(res["recomputed"]["r_loss_from_solid_loss_ohm"], 0.024, places=12)

        ev = tb._multi_winding_evidence()
        ev["ports"][1]["current_a"] = {"real": -0.48, "imag": 0.0}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(res["failed_checks"], ["net_ampturn_zero"])
        self.assertAlmostEqual(res["recomputed"]["net_ampturn_relative_imbalance"], 0.4 / 19.6, places=9)

        res = tb.evaluate_terminal_balance(tb._parallel_branch_evidence())
        self.assertEqual(res["status"], "PASS")
        self.assertEqual(_check(res, "kcl_terminal_current_sum")["status"], "PASS")
        self.assertEqual(_check(res, "terminal_current_magnitude_vs_reference")["status"], "NOT_APPLICABLE")
        self.assertAlmostEqual(res["recomputed"]["kcl_relative_imbalance"], 0.0, places=12)
        self.assertAlmostEqual(res["recomputed"]["r_loss_from_solid_loss_ohm"], 0.0012, places=12)

        # parallel branch sum broken
        ev = tb._parallel_branch_evidence()
        ev["terminals"][0]["current_a"] = {"real": 1.1, "imag": 0.0}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertIn("kcl_terminal_current_sum", res["failed_checks"])

    def test_peak_phasor_vs_dc_loss_ratio(self) -> None:
        ev = tb._balanced_ac_evidence()
        ev["dc_reference"] = {"solid_loss_w": 0.0024, "current_a": 1.0}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "PASS")
        chk = _check(res, "peak_phasor_vs_dc_loss_ratio")
        self.assertEqual(chk["status"], "PASS")
        self.assertAlmostEqual(res["recomputed"]["ac_over_dc_loss_ratio"], 0.5, places=12)
        self.assertAlmostEqual(res["recomputed"]["expected_ac_over_dc_loss_ratio"], 0.5, places=12)

        ev = tb._balanced_ac_evidence()
        ev["solid_loss_w"] = 0.0024
        ev["reported_resistance_ohm"] = 0.0048
        ev["terminals"][0]["voltage_v"] = {"real": 0.0050, "imag": 0.0005}
        ev["terminals"][1]["voltage_v"] = {"real": 0.0002, "imag": 0.0002}
        ev.pop("reported_complex_power_va")
        ev.pop("power_phase_deg")
        ev["dc_reference"] = {"solid_loss_w": 0.0024, "current_a": 1.0}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(res["failed_checks"], ["peak_phasor_vs_dc_loss_ratio"])
        self.assertAlmostEqual(res["recomputed"]["ac_over_dc_loss_ratio"], 1.0, places=12)

        # unequal currents: expected ratio scales with (I_ac/I_dc)^2; P_dc=0.6 mW at 0.5 A is R_dc=2.4 mOhm
        ev = tb._balanced_ac_evidence()
        ev["dc_reference"] = {"solid_loss_w": 0.0006, "current_a": 0.5}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "PASS")
        self.assertAlmostEqual(res["recomputed"]["ac_over_dc_loss_ratio"], 2.0, places=12)
        self.assertAlmostEqual(res["recomputed"]["expected_ac_over_dc_loss_ratio"], 2.0, places=12)

    def test_poynting_flux_optional_check(self) -> None:
        ev = tb._balanced_ac_evidence()
        self.assertEqual(_check(tb.evaluate_terminal_balance(ev), "poynting_flux_vs_solid_loss")["status"], "NOT_EVALUABLE")
        ev["poynting_power_w"] = 0.00121
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "PASS")
        self.assertEqual(_check(res, "poynting_flux_vs_solid_loss")["status"], "PASS")
        ev["poynting_power_w"] = 0.0016
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(res["failed_checks"], ["poynting_flux_vs_solid_loss"])

    def test_phase_sign_and_complex_representation(self) -> None:
        ev = tb._balanced_ac_evidence()
        ev["power_phase_deg"] = 45.0
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(res["failed_checks"], ["terminal_power_phase_consistency"])

        ev = tb._balanced_ac_evidence()
        ev["terminals"][0]["voltage_v"] = {"real": 0.0002, "imag": 0.0001}
        ev["terminals"][1]["voltage_v"] = {"real": 0.0026, "imag": 0.0004}
        ev.pop("reported_complex_power_va")
        ev.pop("power_phase_deg")
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(
            set(res["failed_checks"]),
            {"terminal_complex_power_real_vs_solid_loss", "resistance_from_voltage_vs_loss"},
        )
        self.assertLess(res["recomputed"]["r_from_voltage_ohm"], 0.0)

        ev = tb._balanced_ac_evidence()
        ev["terminals"][0]["current_a"] = {"real": 1.0, "imag": 0.0, "magnitude": 0.8, "phase_deg": 0.0}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(_flat_check_issues(res), ["inconsistent_complex_representation"])

        # voltage_drop_v as magnitude/phase with 2-terminal magnitude/phase currents
        ev = {
            "solution_type": "EddyCurrent",
            "frequency_hz": 100000.0,
            "excitation": {"current_a": 1.0, "convention": "peak_phasor"},
            "solid_loss_w": 0.0012,
            "reported_resistance_ohm": 0.0024,
            "voltage_drop_v": {"magnitude": 0.002418677613, "phase_deg": math.degrees(math.atan2(0.0003, 0.0024))},
            "terminals": [
                {"name": "I_in", "current_a": {"magnitude": 1.0, "phase_deg": 0.0}},
                {"name": "I_out", "current_a": {"magnitude": 1.0, "phase_deg": 180.0}},
            ],
        }
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "PASS")
        self.assertAlmostEqual(res["recomputed"]["p_terminal_w"], 0.0012, places=9)
        self.assertAlmostEqual(res["recomputed"]["r_from_voltage_ohm"], 0.0024, places=9)
        self.assertAlmostEqual(res["recomputed"]["x_from_voltage_ohm"], 0.0003, places=9)

    def test_flat_scalar_reported_fields_are_supporting_not_replacement(self) -> None:
        ev = tb._balanced_ac_evidence()
        ev.pop("terminals")
        ev.pop("reported_complex_power_va")
        ev.pop("power_phase_deg")
        ev["reported_kcl_relative_imbalance"] = 0.005
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
        self.assertEqual(_check(res, "kcl_relative_imbalance_reported")["status"], "PASS")
        self.assertEqual(_check(res, "kcl_terminal_current_sum")["status"], "NOT_EVALUABLE")

        ev["reported_kcl_relative_imbalance"] = 0.02
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(res["failed_checks"], ["kcl_relative_imbalance_reported"])

        ev = tb._balanced_ac_evidence()
        ev.pop("terminals")
        ev.pop("reported_complex_power_va")
        ev.pop("power_phase_deg")
        ev["reported_terminal_current_sum_a"] = 0.5
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertIn("terminal_current_sum_reported", res["failed_checks"])

        ev = tb._balanced_ac_evidence()
        ev.pop("terminals")
        ev.pop("reported_complex_power_va")
        ev.pop("power_phase_deg")
        ev["reported_terminal_active_power_w"] = 0.0015
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        self.assertIn("terminal_active_power_reported_vs_solid_loss", res["failed_checks"])

    def test_threshold_override(self) -> None:
        ev = tb._balanced_ac_evidence()
        ev["terminals"][1]["current_a"] = {"real": -0.98, "imag": 0.0}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "FAIL")
        relaxed = tb.evaluate_terminal_balance(
            ev, thresholds={"kcl_relative_imbalance_max": 0.05, "terminal_current_magnitude_relative_tol": 0.05}
        )
        self.assertEqual(relaxed["status"], "PASS")
        self.assertEqual(relaxed["thresholds"]["kcl_relative_imbalance_max"], 0.05)


# ---------------------------------------------------------------------------
# Real artifact (read-only) tests
# ---------------------------------------------------------------------------


class TestRealArtifactReadOnly(unittest.TestCase):
    report: dict[str, Any]
    saved: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        for path in [ROOT / rel for rel in INPUT_RELS] + [SCRIPT_PATH, OUT_JSON, OUT_MD]:
            if not path.is_file():
                raise AssertionError(f"required file missing: {path}")
        cls.hashes_before = {rel: _sha256(ROOT / rel) for rel in INPUT_RELS}
        cls.artifact_hash_before = _sha256(OUT_JSON)
        cls.report = tb.run_balance_audit(ROOT)
        cls.saved = _load(OUT_JSON)
        cls.hashes_after = {rel: _sha256(ROOT / rel) for rel in INPUT_RELS}

    def test_inputs_unchanged_and_hashes_match(self) -> None:
        self.assertEqual(self.hashes_before, EXPECTED_READONLY_SHA256)
        self.assertEqual(self.hashes_after, EXPECTED_READONLY_SHA256)
        for inp in self.report["inputs"]:
            self.assertTrue(inp["exists"], msg=inp["relpath"])
            self.assertIsNone(inp["parse_error"])
            self.assertEqual(inp["sha256"], EXPECTED_READONLY_SHA256[inp["relpath"]])
            self.assertEqual(inp["sha256_after"], inp["sha256"])
            self.assertIs(inp["read_only_unchanged"], True)
        self.assertIs(self.report["summary"]["inputs_read_only_unchanged"], True)
        self.assertEqual(self.report["input_errors"], [])

    def test_overall_verdict_is_insufficient_terminal_evidence(self) -> None:
        r = self.report
        self.assertEqual(r["schema"], "maxwell_terminal_balance_v018")
        self.assertEqual(r["revision"], "V0.1.8")
        self.assertEqual(r["overall_status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
        self.assertEqual(r["overall_verdict"], "UNVERIFIED")
        self.assertIs(r["terminal_balance_verified"], False)
        self.assertEqual(r["hardware_release_status"], "NOT_RELEASED")
        self.assertIs(r["read_only"], True)
        self.assertIn("INSUFFICIENT_TERMINAL_EVIDENCE", r["overall_reason"])
        self.assertIn("No DC Conduction case exists", r["overall_reason"])

    def test_saved_artifact_matches_fresh_run_and_size(self) -> None:
        self.assertLess(OUT_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertLessEqual(len(json.dumps(_load(OUT_JSON), ensure_ascii=False).encode("utf-8")), MAX_JSON_BYTES)
        self.assertTrue(OUT_MD.is_file())
        md_text = OUT_MD.read_text(encoding="utf-8")
        for marker in (
            "INSUFFICIENT_TERMINAL_EVIDENCE",
            "UNVERIFIED",
            "terminals[].current_a",
            "DC Conduction",
            "peak_phasor",
            "series",
            "parallel",
            "NOT_RELEASED",
        ):
            self.assertIn(marker, md_text)
        # fresh report equals saved artifact except the generation timestamp
        fresh = copy.deepcopy(self.report)
        saved = copy.deepcopy(self.saved)
        self.assertRegex(saved.pop("generated_at_utc"), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
        fresh.pop("generated_at_utc")
        self.assertEqual(saved, fresh)
        # rendering the saved report reproduces the saved Markdown byte-for-byte
        self.assertEqual(tb.render_markdown(self.saved), md_text)

    def test_summary_counts_and_case_inventory(self) -> None:
        s = self.report["summary"]
        self.assertEqual(s["sources_total"], 5)
        self.assertEqual(s["sources_found"], 5)
        self.assertEqual(s["sources_parsed"], 5)
        self.assertEqual(s["cases_total"], 15)
        self.assertEqual(s["cases_solved"], 9)
        self.assertEqual(s["cases_failed"], 4)
        self.assertEqual(s["cases_skipped_or_not_run"], 2)
        self.assertEqual(s["primary_sources_cases_total"], 11)
        self.assertEqual(s["primary_sources_cases_solved"], 7)
        self.assertEqual(s["distinct_solved_physical_points"], 6)
        self.assertEqual(s["duplicate_solved_case_records"], 3)
        for key in (
            "solved_cases_with_terminal_currents",
            "solved_cases_with_terminal_voltages_or_drop",
            "solved_cases_with_terminal_complex_power",
            "solved_cases_with_power_phase_deg",
            "solved_cases_with_poynting_flux_power",
            "solved_cases_with_canonical_terminal_block",
            "solved_cases_with_flat_terminal_fields",
            "dc_conduction_cases",
            "multi_conductor_port_cases",
        ):
            self.assertEqual(s[key], 0, msg=key)
        self.assertEqual(s["solved_terminal_balance_pass"], [])
        self.assertEqual(s["solved_terminal_balance_fail"], [])
        self.assertEqual(len(s["solved_terminal_balance_insufficient"]), 9)
        self.assertIs(s["all_solved_peak_phasor_arithmetic_consistent"], True)

    def test_expected_solved_values_recomputed(self) -> None:
        expected = {
            "v014_100k_live:100k_live": (100000.0, 0.001208164069, 0.002416328138),
            "v015_validation:100k_coarse_repro": (100000.0, 0.001208164069, 0.002416328138),
            "v016_partial_attempt:400k_coarse": (400000.0, 0.001280656719, 0.002561313438),
            "v016_partial_attempt:100k_fine": (100000.0, 0.001207841947, 0.002415683894),
            "v016_complete:400k_coarse": (400000.0, 0.001280656719, 0.002561313438),
            "v016_complete:100k_fine": (100000.0, 0.001207841947, 0.002415683894),
            "v016_complete:400k_fine": (400000.0, 0.001280653432, 0.002561306864),
            "v017_lowfreq:100hz_coarse": (100.0, 0.001193494496, 0.002386988992),
            "v017_lowfreq:1khz_coarse_optional": (1000.0, 0.001193496311, 0.002386992622),
        }
        solved = [c for c in self.report["cases"] if c["solved"]]
        self.assertEqual({c["case_uid"] for c in solved}, set(expected))
        for c in solved:
            freq, loss, r_ac = expected[c["case_uid"]]
            rc = c["recomputed"]
            self.assertAlmostEqual(c["frequency_hz"], freq, places=6, msg=c["case_uid"])
            self.assertAlmostEqual(rc["raw_solid_loss_w"], loss, places=15, msg=c["case_uid"])
            self.assertAlmostEqual(rc["r_ac_reported_ohm"], r_ac, places=15, msg=c["case_uid"])
            self.assertAlmostEqual(rc["r_ac_recomputed_ohm"], 2.0 * loss, places=15, msg=c["case_uid"])
            self.assertLessEqual(rc["r_ac_relative_diff"], 1e-9, msg=c["case_uid"])
            self.assertAlmostEqual(rc["implied_peak_factor_k"], 2.0, places=9, msg=c["case_uid"])
            self.assertEqual(rc["peak_phasor_consistency"], "CONSISTENT", msg=c["case_uid"])
            self.assertIs(rc["result_frequency_matches_case"], True, msg=c["case_uid"])
            lc = rc["loss_source_consistency"]
            self.assertEqual(lc["status"], "PASS", msg=c["case_uid"])
            self.assertLessEqual(lc["max_relative_diff"], 1e-9, msg=c["case_uid"])
            for key in ("raw_points_solid_loss_w", "postprocess_solid_loss_w", "pyaedt_crosscheck_raw_w"):
                self.assertAlmostEqual(lc[key], loss, places=15, msg=f"{c['case_uid']} {key}")
            self.assertIs(rc["solve_flags"]["is_solved"], True)
            self.assertEqual(c["solution_type"], "EddyCurrent")

    def test_every_solved_case_is_insufficient_with_explicit_gaps(self) -> None:
        gap_ids = set(tb.GAP_CATALOG)
        for c in self.report["cases"]:
            if not c["solved"]:
                continue
            tb_res = c["terminal_balance"]
            self.assertEqual(tb_res["status"], "INSUFFICIENT_TERMINAL_EVIDENCE", msg=c["case_uid"])
            self.assertEqual(tb_res["verdict"], "UNVERIFIED", msg=c["case_uid"])
            self.assertEqual(tb_res["failed_checks"], [], msg=c["case_uid"])
            self.assertEqual(tb_res["issues"], [], msg=c["case_uid"])
            self.assertEqual(tb_res["solution_mode"], "EddyCurrent")
            self.assertEqual(tb_res["declared_convention_normalized"], "peak_phasor")
            self.assertEqual(tb_res["checks_total"], 16)
            self.assertEqual(
                tb_res["not_evaluable_required_checks"],
                [
                    "kcl_terminal_current_sum",
                    "terminal_current_magnitude_vs_reference",
                    "terminal_complex_power_real_vs_solid_loss",
                    "resistance_from_voltage_vs_loss",
                ],
                msg=c["case_uid"],
            )
            self.assertIn("terminals[] (per-terminal complex currents)", tb_res["missing_fields"])
            self.assertIn("terminals[].voltage_v or voltage_drop_v", tb_res["missing_fields"])
            inv = c["evidence_inventory"]
            for key in (
                "excitation_current_a",
                "excitation_convention",
                "solid_loss_w",
                "reported_r_ac_or_r_dc_ohm",
                "peak_factor2_loss_formula_text",
                "terminal_assignment_metadata_only",
            ):
                self.assertIs(inv[key], True, msg=f"{c['case_uid']} {key}")
            for key in (
                "terminal_evidence_block",
                "terminal_currents",
                "terminal_voltages_or_drop",
                "terminal_complex_power",
                "power_phase_deg",
                "multi_conductor_port_data",
                "poynting_flux_power",
                "dc_conduction_case",
            ):
                self.assertIs(inv[key], False, msg=f"{c['case_uid']} {key}")
            self.assertEqual(inv["flat_scalar_terminal_fields"], [])
            self.assertEqual(c["detected_terminal_fields"], [], msg=c["case_uid"])
            self.assertEqual(set(c["gaps"]), gap_ids, msg=c["case_uid"])
            # no fabricated terminal recomputation: calculator recomputed only R_loss / k from available fields
            self.assertEqual(
                set(tb_res["recomputed"]),
                {"r_loss_from_solid_loss_ohm", "implied_factor_k_from_reported_r", "r_reported_vs_loss_relative_diff"},
                msg=c["case_uid"],
            )
            self.assertAlmostEqual(tb_res["recomputed"]["r_loss_from_solid_loss_ohm"], c["recomputed"]["r_ac_recomputed_ohm"], places=15)

    def test_failed_and_skipped_cases_recorded(self) -> None:
        rep = self.report
        for uid, status in (
            ("v015_validation:400k_coarse", "FAILED"),
            ("v015_validation:100k_fine", "FAILED"),
            ("v015_validation:400k_fine", "FAILED"),
            ("v016_partial_attempt:400k_fine", "FAILED"),
            ("v016_partial_attempt:100k_coarse_repro", "SKIPPED_BUDGET"),
            ("v016_complete:100k_coarse_repro", "SKIPPED_BUDGET"),
        ):
            c = _case(rep, uid)
            self.assertIs(c["solved"], False, msg=uid)
            self.assertEqual(c["solve_status"], status, msg=uid)
            self.assertEqual(c["terminal_balance"]["status"], "INSUFFICIENT_TERMINAL_EVIDENCE", msg=uid)
            self.assertEqual(c["terminal_balance"]["verdict"], "UNVERIFIED", msg=uid)
            self.assertEqual(c["terminal_balance"]["checks_total"], 0, msg=uid)
            self.assertEqual(c["terminal_balance"]["not_evaluable_required_checks"], ["case_not_solved"], msg=uid)
            self.assertTrue(c["recomputed"]["not_solved_reason"], msg=uid)
            self.assertEqual(c["recomputed"]["solve_status"], status, msg=uid)
        self.assertIn("analyze", _case(rep, "v015_validation:400k_coarse")["recomputed"]["not_solved_reason"])
        self.assertIn("construct", _case(rep, "v016_partial_attempt:400k_fine")["recomputed"]["not_solved_reason"])
        # v0.1.7 root-level postchecks_not_performed applies to its low-frequency cases
        for uid in ("v017_lowfreq:100hz_coarse", "v017_lowfreq:1khz_coarse_optional"):
            c = _case(rep, uid)
            self.assertTrue(any("terminal" in x.lower() and "balance" in x.lower() for x in c["not_performed_declared"]), msg=uid)
        v014 = _case(rep, "v014_100k_live:100k_live")
        self.assertTrue(any("terminal current balance" in x.lower() for x in v014["not_performed_declared"]))

    def test_cross_source_duplicates_are_flagged(self) -> None:
        cs = self.report["cross_source_consistency"]
        self.assertEqual(cs["distinct_solved_physical_points"], 6)
        self.assertEqual(cs["solved_case_records"], 9)
        dups = {frozenset(d["cases"]): d for d in cs["duplicate_solved_points"]}
        self.assertEqual(len(dups), 3)
        self.assertIn(frozenset({"v014_100k_live:100k_live", "v015_validation:100k_coarse_repro"}), dups)
        self.assertIn(frozenset({"v016_partial_attempt:400k_coarse", "v016_complete:400k_coarse"}), dups)
        self.assertIn(frozenset({"v016_partial_attempt:100k_fine", "v016_complete:100k_fine"}), dups)
        for d in dups.values():
            self.assertIs(d["values_identical"], True)
        self.assertIn("no dc conduction case exists", " ".join(cs["notes"]).lower())

    def test_gap_summary_all_missing_in_solved_cases(self) -> None:
        gaps = self.report["gap_summary"]
        self.assertEqual(set(gaps), set(tb.GAP_CATALOG))
        for gid, g in gaps.items():
            self.assertEqual(g["present_in_solved_cases"], 0, msg=gid)
            self.assertEqual(g["missing_in_solved_cases"], 9, msg=gid)
            self.assertEqual(g["missing_in_all_cases"], 15, msg=gid)
            self.assertTrue(g["description"])

    def test_recommended_exports_cover_required_scenarios(self) -> None:
        rx = self.report["recommended_exports"]
        for key in ("eddy_current", "dc_conduction", "series_parallel_ports", "peak_phasor_convention", "canonical_terminal_evidence_schema"):
            self.assertIn(key, rx)
        ac_fields = {f["field"] for f in rx["eddy_current"]["fields"]}
        for field in (
            "solution_type",
            "excitation.current_a",
            "excitation.convention",
            "solid_loss_w",
            "reported_resistance_ohm",
            "terminals[].current_a",
            "terminals[].voltage_v",
            "voltage_drop_v",
            "reported_complex_power_va",
            "power_phase_deg",
        ):
            self.assertIn(field, ac_fields)
        ac_text = json.dumps(rx["eddy_current"], ensure_ascii=False)
        for token in ("0.5", "conj(I_k)", "R_ac", "2 * P_solid", "path-dependent", "peak_phasor"):
            self.assertIn(token, ac_text)
        dc = rx["dc_conduction"]
        dc_text = json.dumps(dc, ensure_ascii=False)
        for token in ("DC Conduction", "1 A", "no factor 2", "NO factor 2", "0.5", "dc_reference", "OhmicLoss"):
            self.assertIn(token, dc_text)
        self.assertEqual(set(rx["series_parallel_ports"]), {"series", "parallel", "multi_conductor_net_ampturn"})
        for section in ("series", "parallel", "multi_conductor_net_ampturn"):
            self.assertTrue(rx["series_parallel_ports"][section]["rule"])
        pc_text = json.dumps(rx["peak_phasor_convention"], ensure_ascii=False)
        for token in ("peak_phasor", "rms", "dc", "0.5 * V_drop * conj(I_peak)", "2*P_solid/I_peak^2", "2*P_dc"):
            self.assertIn(token, pc_text)
        # canonical example is arithmetic only, accepted by the calculator as PASS
        example = rx["canonical_terminal_evidence_schema"]
        self.assertIn("NOT a solver result", example["description"])
        self.assertEqual(self.report["canonical_example_verdict"]["status"], "PASS")
        ev = {k: v for k, v in example.items() if k != "description"}
        res = tb.evaluate_terminal_balance(ev)
        self.assertEqual(res["status"], "PASS")
        self.assertEqual(res["failed_checks"], [])

    def test_script_has_no_ansys_or_aedt_import(self) -> None:
        text = SCRIPT_PATH.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"^\s*(import|from)\s+(ansys|pyaedt)\b", text, re.M))
        self.assertIsNone(re.search(r"^\s*(import|from)\s+win32com\b", text, re.M))
        # script never calls subprocess / AEDT launchers
        for token in ("ansysedt", "MAXWELLCOMENGINE", "subprocess.Popen", "os.startfile"):
            self.assertNotIn(token, text)

    def test_cli_self_test_returns_zero(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--self-test", "--quiet"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)


# ---------------------------------------------------------------------------
# Scanner tamper fixtures on temporary copies
# ---------------------------------------------------------------------------


class TestScannerTamperFixtures(unittest.TestCase):
    def test_clean_copy_reproduces_real_report_and_stays_unchanged(self) -> None:
        with _make_tempdir() as tmp_name:
            tmp = Path(tmp_name)
            _copy_inputs(tmp)
            before = {rel: _sha256(tmp / rel) for rel in INPUT_RELS}
            rep = tb.run_balance_audit(tmp)
            after = {rel: _sha256(tmp / rel) for rel in INPUT_RELS}
            self.assertEqual(before, after)
            self.assertEqual(rep["overall_status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
            self.assertEqual(rep["overall_verdict"], "UNVERIFIED")
            self.assertEqual(rep["cases"], tb.run_balance_audit(ROOT)["cases"])

    def test_injected_flat_terminal_sum_fails_case(self) -> None:
        with _make_tempdir() as tmp_name:
            tmp = Path(tmp_name)
            _copy_inputs(tmp)

            def tamper(doc: dict[str, Any]) -> None:
                doc["results"][0]["terminal_current_sum_a"] = 0.5

            _mutate(tmp, V014_REL, tamper)
            rep = tb.run_balance_audit(tmp)
            c = _case(rep, "v014_100k_live:100k_live")
            self.assertEqual(c["terminal_balance"]["status"], "FAIL")
            self.assertEqual(c["terminal_balance"]["verdict"], "FAILED")
            self.assertIn("terminal_current_sum_reported", c["terminal_balance"]["failed_checks"])
            self.assertTrue(any(f["key"] == "terminal_current_sum_a" for f in c["detected_terminal_fields"]))
            self.assertEqual(c["evidence_inventory"]["flat_scalar_terminal_fields"], ["terminal_current_sum_a"])
            self.assertEqual(rep["overall_verdict"], "FAILED")
            self.assertEqual(rep["overall_status"], "FAIL")

    def test_injected_canonical_balanced_block_passes_one_case_only(self) -> None:
        p = 0.001280653432
        r = 2.0 * p
        v_drop_imag = 0.0002
        block = {
            "solution_type": "EddyCurrent",
            "excitation": {"current_a": 1.0, "convention": "peak_phasor"},
            "solid_loss_w": p,
            "reported_resistance_ohm": r,
            "terminals": [
                {"name": "I_in", "current_a": {"real": 1.0, "imag": 0.0}, "voltage_v": {"real": r, "imag": v_drop_imag}},
                {"name": "I_out", "current_a": {"real": -1.0, "imag": 0.0}, "voltage_v": {"real": 0.0, "imag": 0.0}},
            ],
            "reported_complex_power_va": {"real": 0.5 * r, "imag": 0.5 * v_drop_imag},
            "power_phase_deg": math.degrees(math.atan2(0.5 * v_drop_imag, 0.5 * r)),
        }
        with _make_tempdir() as tmp_name:
            tmp = Path(tmp_name)
            _copy_inputs(tmp)

            def tamper(doc: dict[str, Any]) -> None:
                case = next(c for c in doc["cases"] if c["case_id"] == "400k_fine")
                case["terminal_evidence"] = copy.deepcopy(block)

            _mutate(tmp, V016C_REL, tamper)
            rep = tb.run_balance_audit(tmp)
            c = _case(rep, "v016_complete:400k_fine")
            self.assertEqual(c["terminal_balance"]["status"], "PASS", msg=json.dumps(c["terminal_balance"], indent=1)[:2500])
            self.assertEqual(c["terminal_balance"]["verdict"], "TERMINAL_BALANCE_PASS")
            self.assertEqual(c["terminal_balance"]["failed_checks"], [])
            self.assertEqual(c["terminal_balance"]["not_evaluable_required_checks"], [])
            self.assertAlmostEqual(c["terminal_balance"]["recomputed"]["p_terminal_w"], p, places=12)
            self.assertAlmostEqual(c["terminal_balance"]["recomputed"]["r_from_voltage_ohm"], r, places=12)
            self.assertAlmostEqual(c["terminal_balance"]["recomputed"]["kcl_relative_imbalance"], 0.0, places=12)
            self.assertIs(c["evidence_inventory"]["terminal_currents"], True)
            self.assertIs(c["evidence_inventory"]["terminal_voltages_or_drop"], True)
            self.assertIs(c["evidence_inventory"]["terminal_complex_power"], True)
            self.assertIs(c["evidence_inventory"]["terminal_evidence_block"], True)
            for gap in ("terminal_currents", "terminal_voltages", "terminal_complex_power", "power_phase_deg", "terminal_evidence_block"):
                self.assertNotIn(gap, c["gaps"])
            # other solved cases remain insufficient, overall verdict unchanged
            self.assertEqual(rep["summary"]["solved_terminal_balance_pass"], ["v016_complete:400k_fine"])
            self.assertEqual(len(rep["summary"]["solved_terminal_balance_insufficient"]), 8)
            self.assertEqual(rep["overall_status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
            self.assertEqual(rep["overall_verdict"], "UNVERIFIED")
            self.assertIs(rep["terminal_balance_verified"], False)
            # JSON-serialisable compact report
            json.dumps(rep, ensure_ascii=False, allow_nan=False)

    def test_injected_canonical_block_wrong_unit_fails(self) -> None:
        block = copy.deepcopy(tb._balanced_ac_evidence())
        block["terminals"][0]["voltage_v"] = {"real": 0.0026, "imag": 0.0004}
        block["solid_loss_w"] = {"value": 1.2, "unit": "mW"}
        with _make_tempdir() as tmp_name:
            tmp = Path(tmp_name)
            _copy_inputs(tmp)

            def tamper(doc: dict[str, Any]) -> None:
                next(c for c in doc["cases"] if c["case_id"] == "400k_fine")["terminal_evidence"] = copy.deepcopy(block)

            _mutate(tmp, V016C_REL, tamper)
            rep = tb.run_balance_audit(tmp)
            c = _case(rep, "v016_complete:400k_fine")
            self.assertEqual(c["terminal_balance"]["status"], "FAIL")
            self.assertEqual(c["terminal_balance"]["failed_checks"], ["input_schema_and_units"])
            schema_chk = next(x for x in c["terminal_balance"]["checks"] if x["id"] == "input_schema_and_units")
            codes = [i["code"] for i in schema_chk["observed"]["issues"]]
            self.assertEqual(codes, ["wrong_unit"])
            self.assertEqual(rep["overall_verdict"], "FAILED")

    def test_tampered_r_ac_mohm_entered_as_ohm_fails_case(self) -> None:
        with _make_tempdir() as tmp_name:
            tmp = Path(tmp_name)
            _copy_inputs(tmp)

            def tamper(doc: dict[str, Any]) -> None:
                case = next(c for c in doc["cases"] if c["case_id"] == "100k_fine")
                case["results"][0]["r_ac_equivalent_ohm"] = 2.415683894  # mOhm value typed into ohm field
                case["results"][0]["r_ac_mohm"] = 2415.683894

            _mutate(tmp, V016C_REL, tamper)
            rep = tb.run_balance_audit(tmp)
            c = _case(rep, "v016_complete:100k_fine")
            self.assertEqual(c["terminal_balance"]["status"], "FAIL")
            self.assertIn("loss_vs_reported_resistance", c["terminal_balance"]["failed_checks"])
            self.assertIn("peak_rms_convention_consistency", c["terminal_balance"]["failed_checks"])
            self.assertEqual(c["recomputed"]["peak_phasor_consistency"], "CHECK_FAILED")
            self.assertGreater(c["recomputed"]["r_ac_relative_diff"], 0.99)
            self.assertGreater(c["recomputed"]["implied_peak_factor_k"], 1000.0)
            self.assertEqual(rep["overall_status"], "FAIL")
            self.assertEqual(rep["overall_verdict"], "FAILED")

    def test_tampered_non_finite_solid_loss_fails_and_cli_still_writes_valid_json(self) -> None:
        with _make_tempdir() as tmp_name:
            tmp = Path(tmp_name)
            _copy_inputs(tmp)

            def tamper(doc: dict[str, Any]) -> None:
                case = next(c for c in doc["cases"] if c["case_id"] == "100hz_coarse")
                case["results"][0]["raw_solid_loss_w"] = float("nan")

            _mutate(tmp, V017_REL, tamper)
            rep = tb.run_balance_audit(tmp)
            c = _case(rep, "v017_lowfreq:100hz_coarse")
            self.assertEqual(c["terminal_balance"]["status"], "FAIL")
            self.assertEqual(c["terminal_balance"]["failed_checks"], ["input_schema_and_units"])
            self.assertIn("non_finite", json.dumps(c["terminal_balance"], ensure_ascii=False).lower())
            self.assertEqual(rep["overall_verdict"], "FAILED")

            out_json = tmp / "out" / "tb.json"
            out_md = tmp / "out" / "tb.md"
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--root", str(tmp), "--output", str(out_json), "--md", str(out_md), "--quiet"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 1, msg=proc.stderr)
            self.assertTrue(out_json.is_file() and out_md.is_file())
            loaded = _load(out_json)
            self.assertEqual(loaded["overall_status"], "FAIL")
            self.assertIn("FAILED", out_md.read_text(encoding="utf-8"))

    def test_narrative_and_assignment_metadata_not_counted_as_terminal_evidence(self) -> None:
        with _make_tempdir() as tmp_name:
            tmp = Path(tmp_name)
            _copy_inputs(tmp)

            def tamper(doc: dict[str, Any]) -> None:
                doc["limitations"].append("terminal_complex_power_va P_terminal_w = 0.0012 would be nice to have")
                doc["postchecks_not_performed"].append("terminal_currents, terminal_voltages, kcl_relative_imbalance")
                doc["report_quantity_candidates"] = [{"outputs": ["P_terminal_w", "V_drop_complex_v", "terminal_current_sum_a"]}]
                # terminal_props is excitation assignment, never a solved measurement
                assert doc["model"]["terminal_props"]["I_in"]["Current"] == "1.0A"

            _mutate(tmp, V014_REL, tamper)
            rep = tb.run_balance_audit(tmp)
            c = _case(rep, "v014_100k_live:100k_live")
            self.assertEqual(c["terminal_balance"]["status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
            self.assertEqual(c["detected_terminal_fields"], [])
            self.assertIs(c["evidence_inventory"]["terminal_assignment_metadata_only"], True)
            self.assertIs(c["evidence_inventory"]["terminal_currents"], False)
            self.assertEqual(c["evidence_inventory"]["flat_scalar_terminal_fields"], [])

    def test_corrupt_and_missing_inputs_are_recorded_not_hidden(self) -> None:
        with _make_tempdir() as tmp_name:
            tmp = Path(tmp_name)
            _copy_inputs(tmp)
            (tmp / V015_REL).write_text("{not valid json", encoding="utf-8")
            (tmp / V017_REL).unlink()
            rep = tb.run_balance_audit(tmp)
            by_id = {i["source_id"]: i for i in rep["inputs"]}
            self.assertTrue(by_id["v015_validation"]["exists"])
            self.assertIsNotNone(by_id["v015_validation"]["parse_error"])
            self.assertIs(by_id["v015_validation"]["read_only_unchanged"], True)
            self.assertFalse(by_id["v017_lowfreq"]["exists"])
            self.assertIsNone(by_id["v017_lowfreq"]["sha256"])
            self.assertEqual(len(rep["input_errors"]), 2)
            # remaining 3 parsed summaries still scanned: v014 1 + v016p 4 + v016c 4 = 9 cases, 6 solved
            self.assertEqual(rep["summary"]["cases_total"], 9)
            self.assertEqual(rep["summary"]["cases_solved"], 6)
            self.assertEqual(rep["overall_status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--root", str(tmp), "--output", str(tmp / "out" / "tb.json"), "--md", str(tmp / "out" / "tb.md"), "--quiet"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 2, msg=proc.stderr)

    def test_cli_on_clean_temp_root_writes_compact_outputs(self) -> None:
        with _make_tempdir() as tmp_name:
            tmp = Path(tmp_name)
            _copy_inputs(tmp)
            out_json = tmp / "out" / "tb.json"
            out_md = tmp / "out" / "tb.md"
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--root", str(tmp), "--output", str(out_json), "--md", str(out_md), "--quiet"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertEqual(proc.stdout.strip(), "")
            self.assertTrue(out_json.is_file() and out_md.is_file())
            self.assertLess(out_json.stat().st_size, MAX_JSON_BYTES)
            loaded = _load(out_json)
            self.assertEqual(loaded["overall_status"], "INSUFFICIENT_TERMINAL_EVIDENCE")
            self.assertEqual(loaded["overall_verdict"], "UNVERIFIED")
            self.assertIs(loaded["summary"]["inputs_read_only_unchanged"], True)
            self.assertEqual(loaded["summary"]["cases_total"], 15)
            md_text = out_md.read_text(encoding="utf-8")
            self.assertIn("# Maxwell 3D 2via coupon terminal current / complex power / loss balance audit (V0.1.8)", md_text)
            self.assertIn("INSUFFICIENT_TERMINAL_EVIDENCE", md_text)


if __name__ == "__main__":
    unittest.main()
