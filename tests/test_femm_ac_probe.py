"""Offline-first tests for the bounded FEMM 2-D planar AC magnetics probe.

Default run (no FEMM needed):
  * spec validation, analytic 1-D references, failure paths with fake sessions,
    three-state classification, read-only re-derivation of the saved artifact.
Opt-in live run:
  * set PMDOS_RUN_FEMM_AC_PROBE=1 to execute the real FEMM probe in a temporary
    directory with write_artifacts=False (never touches artifacts/).
"""

from __future__ import annotations

import copy
import json
import math
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.solvers.femm.ac_probe import (
    ALLOWED_STATUSES,
    DEFAULT_ARTIFACT_DIR,
    DEFAULT_TEMP_ROOT,
    STATUS_FAILED,
    STATUS_UNVERIFIED,
    STATUS_VERIFIED,
    FemmAcFoilSpec,
    FemmAcProbeError,
    _freq_label,
    _md_cell,
    ac_reference_factors,
    classify_status,
    render_markdown,
    run_ac_probe,
    simulate_ac_foil_case,
    validate_probe_cases,
)
from planarmag.solvers.femm.adapter import femm_environment

ARTIFACT_JSON = DEFAULT_ARTIFACT_DIR / "ac_magnetics_probe.json"
ARTIFACT_MD = DEFAULT_ARTIFACT_DIR / "ac_magnetics_probe.md"
SPEC = FemmAcFoilSpec()


def _synthetic_cases(spec: FemmAcFoilSpec = SPEC) -> dict[str, dict]:
    """Numbers mirroring the saved live probe, used only to exercise pure gating logic."""
    def case(cid, freq, r, x, mesh_mm, nodes, i_res=0.0, p_res=1e-12):
        return {
            "case_id": cid,
            "frequency_hz": freq,
            "mesh_copper_mm": mesh_mm,
            "mesh": {"nodes": nodes, "elements": 2 * nodes},
            "impedance": {
                "re_ohm": r,
                "im_ohm": x,
                "equivalent_inductance_from_X_h": x / (2 * math.pi * freq) if freq > 0 else None,
            },
            "checks": {"current_residual_rel": i_res, "power_identity_rel": p_res},
        }

    return {
        "dc_0hz_fine": case("dc_0hz_fine", 0.0, 0.003448, 0.0, 0.015, 32734),
        "ac_100khz_fine": case("ac_100khz_fine", 100e3, 0.00662187, 0.197378, 0.015, 32734),
        "ac_400khz_fine": case("ac_400khz_fine", 400e3, 0.01278005, 0.780409, 0.015, 32734),
        "ac_400khz_coarse": case("ac_400khz_coarse", 400e3, 0.01283214, 0.780282, 0.025, 15781),
    }


class _FakeFemmSetupFail:
    def newdocument(self, kind):
        pass

    def mi_probdef(self, *args):
        raise RuntimeError("simulated mi_probdef failure")


class _FakeFemmAnalyzeFail:
    def newdocument(self, kind):
        pass

    def __getattr__(self, name):
        if name == "mi_analyze":
            def fail(*args):
                raise OSError("simulated solver crash")
            return fail
        if name.startswith("mi_") or name.startswith("mo_"):
            return lambda *args, **kwargs: None
        raise AttributeError(name)


class _FakeSession:
    def __init__(self, femm):
        self.femm = femm
        self._femm = femm


class TestFemmAcSpecAndAnalytics(unittest.TestCase):
    def test_default_spec_values(self):
        self.assertEqual(SPEC.width_m, 10e-3)
        self.assertEqual(SPEC.thickness_m, 0.5e-3)
        self.assertEqual(SPEC.depth_m, 1.0)
        self.assertAlmostEqual(SPEC.sigma_ms_per_m, 58.0046403712, places=8)
        self.assertAlmostEqual(SPEC.r_dc_analytic_ohm, COPPER_RHO_20_OHM_M / (10e-3 * 0.5e-3), places=15)
        self.assertAlmostEqual(SPEC.r_dc_analytic_ohm, 0.003448, places=12)

    def test_spec_validation_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            FemmAcFoilSpec(width_m=40e-3)  # foil wider than the air box
        with self.assertRaises(ValueError):
            FemmAcFoilSpec(thickness_m=-1e-3)
        with self.assertRaises(ValueError):
            FemmAcFoilSpec(mesh_copper_m=0.0)
        with self.assertRaises(ValueError):
            FemmAcFoilSpec(mesh_copper_m=2e-3)  # mesh coarser than foil thickness
        with self.assertRaises(ValueError):
            FemmAcFoilSpec(ac_frequencies_hz=(0.0, 400e3))
        with self.assertRaises(ValueError):
            FemmAcFoilSpec(ac_frequencies_hz=(400e3, 400e3))
        with self.assertRaises(ValueError):
            FemmAcFoilSpec(ac_frequencies_hz=())
        with self.assertRaises(ValueError):
            FemmAcFoilSpec(acsolver=2)
        with self.assertRaises(ValueError):
            FemmAcFoilSpec(min_angle_deg=5.0)
        with self.assertRaises(ValueError):
            FemmAcFoilSpec(circuit_name="foil circuit")
        with self.assertRaises(ValueError):
            FemmAcFoilSpec(rho_ohm_m=float("nan"))
        with self.assertRaises(ValueError):
            FemmAcFoilSpec(box_half_y_m=0.25005e-3)  # clearance below 0.1 mm

    def test_analytic_references_are_consistent(self):
        for f in (100e3, 400e3):
            ref = ac_reference_factors(SPEC, f)
            # closed-form symmetric slab and repo L1 layer solver must agree
            self.assertAlmostEqual(
                ref["f_r_symmetric_slab"] / ref["f_r_symmetric_slab_layer_solver"], 1.0, places=9
            )
            self.assertGreater(ref["f_r_symmetric_slab"], 1.0)
            self.assertGreater(ref["f_r_dowell_m1"], ref["f_r_symmetric_slab"])
            self.assertGreater(ref["skin_depth_m"], 0.0)
            self.assertGreater(ref["penetration_ratio_delta"], 1.0)
        r100 = ac_reference_factors(SPEC, 100e3)
        r400 = ac_reference_factors(SPEC, 400e3)
        self.assertAlmostEqual(r100["skin_depth_m"], 208.9723e-6, delta=0.05e-6)
        self.assertAlmostEqual(r400["skin_depth_m"], 104.4862e-6, delta=0.05e-6)
        self.assertAlmostEqual(r400["penetration_ratio_delta"], 4.785323, places=5)
        # symmetric slab: Re[(z/2)coth(z/2)]; one-sided Dowell m=1: Re[z coth z]
        self.assertAlmostEqual(r400["f_r_symmetric_slab"], 2.355339, places=5)
        self.assertAlmostEqual(r400["f_r_dowell_m1"], 4.784565, places=5)
        self.assertAlmostEqual(r100["f_r_symmetric_slab"], 1.168966, places=5)
        self.assertAlmostEqual(r100["f_r_dowell_m1"], 2.355339, places=5)
        # known repo vector: 70 um copper at 1 MHz, m=1 -> 1.10681 (via the same engine)
        spec70 = FemmAcFoilSpec(thickness_m=70e-6, ac_frequencies_hz=(1e6,), mesh_copper_m=2e-6, mesh_copper_coarse_m=4e-6)
        self.assertAlmostEqual(ac_reference_factors(spec70, 1e6)["f_r_dowell_m1"], 1.10681, places=4)

    def test_analytic_frequency_validation(self):
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                ac_reference_factors(SPEC, bad)

    def test_markdown_helpers(self):
        self.assertEqual(_md_cell("|a|b|"), "\\|a\\|b\\|")
        self.assertEqual(_freq_label("100_khz"), "100 kHz")
        self.assertEqual(_freq_label("400_khz"), "400 kHz")


class TestFemmAcFailurePathsAndGating(unittest.TestCase):
    def test_setup_failure_reports_real_error(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_ac_test_") as tmp:
            with self.assertRaises(FemmAcProbeError) as ctx:
                simulate_ac_foil_case(
                    SPEC, 400e3, tmp, session=_FakeSession(_FakeFemmSetupFail()), case_id="fake_setup"
                )
            err = ctx.exception
            self.assertEqual(err.stage, "setup")
            self.assertEqual(err.case_id, "fake_setup")
            self.assertIn("simulated mi_probdef failure", str(err))
            self.assertIsInstance(err, RuntimeError)

    def test_analyze_failure_reports_real_error(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_ac_test_") as tmp:
            with self.assertRaises(FemmAcProbeError) as ctx:
                simulate_ac_foil_case(
                    SPEC, 400e3, tmp, session=_FakeSession(_FakeFemmAnalyzeFail()), case_id="fake_solve"
                )
            err = ctx.exception
            self.assertEqual(err.stage, "analyze")
            self.assertEqual(err.case_id, "fake_solve")
            self.assertIn("simulated solver crash", str(err))

    def test_non_ascii_work_dir_rejected(self):
        with self.assertRaises(FemmAcProbeError) as ctx:
            simulate_ac_foil_case(SPEC, 400e3, Path(tempfile.gettempdir()) / "femm_ac_\u6d4b\u8bd5")
        self.assertEqual(ctx.exception.stage, "setup")

    def test_invalid_frequency_and_mesh_rejected(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_ac_test_") as tmp:
            with self.assertRaises(ValueError):
                simulate_ac_foil_case(SPEC, -1.0, tmp)
            with self.assertRaises(ValueError):
                simulate_ac_foil_case(SPEC, float("nan"), tmp)
            with self.assertRaises(ValueError):
                simulate_ac_foil_case(SPEC, 400e3, tmp, mesh_copper_m=0.0)

    def test_gating_classification(self):
        cases = _synthetic_cases()
        fine = {100e3: "ac_100khz_fine", 400e3: "ac_400khz_fine"}
        coarse = {400e3: "ac_400khz_coarse"}
        checks = validate_probe_cases(cases, SPEC, fine_mesh_id_for_freq=fine, coarse_mesh_id_for_freq=coarse)
        self.assertEqual(classify_status(checks, live_run_completed=True), STATUS_VERIFIED)
        self.assertTrue(all(c["passed"] for c in checks))
        gating = [c for c in checks if c["gating"]]
        self.assertEqual(len(gating), 13)
        self.assertTrue(any(not c["gating"] and c["name"].startswith("equivalent_inductance") for c in checks))

        # broken power identity -> FAILED
        bad = copy.deepcopy(cases)
        bad["ac_400khz_fine"]["checks"]["power_identity_rel"] = 1e-2
        bad_checks = validate_probe_cases(bad, SPEC, fine_mesh_id_for_freq=fine, coarse_mesh_id_for_freq=coarse)
        self.assertEqual(classify_status(bad_checks, live_run_completed=True), STATUS_FAILED)

        # R_ac below DC -> FAILED
        bad2 = copy.deepcopy(cases)
        bad2["ac_100khz_fine"]["impedance"]["re_ohm"] = 0.002
        bad2_checks = validate_probe_cases(bad2, SPEC, fine_mesh_id_for_freq=fine, coarse_mesh_id_for_freq=coarse)
        self.assertEqual(classify_status(bad2_checks, live_run_completed=True), STATUS_FAILED)

        # R_ac not monotonic in frequency -> FAILED
        bad3 = copy.deepcopy(cases)
        bad3["ac_400khz_fine"]["impedance"]["re_ohm"] = 0.0060
        bad3_checks = validate_probe_cases(bad3, SPEC, fine_mesh_id_for_freq=fine, coarse_mesh_id_for_freq=coarse)
        self.assertEqual(classify_status(bad3_checks, live_run_completed=True), STATUS_FAILED)

        # mesh noise above 1% -> FAILED
        bad4 = copy.deepcopy(cases)
        bad4["ac_400khz_coarse"]["impedance"]["re_ohm"] = 0.0140
        bad4_checks = validate_probe_cases(bad4, SPEC, fine_mesh_id_for_freq=fine, coarse_mesh_id_for_freq=coarse)
        self.assertEqual(classify_status(bad4_checks, live_run_completed=True), STATUS_FAILED)

        # DC mismatch -> FAILED
        bad5 = copy.deepcopy(cases)
        bad5["dc_0hz_fine"]["impedance"]["re_ohm"] = 0.0030
        bad5_checks = validate_probe_cases(bad5, SPEC, fine_mesh_id_for_freq=fine, coarse_mesh_id_for_freq=coarse)
        self.assertEqual(classify_status(bad5_checks, live_run_completed=True), STATUS_FAILED)

        # missing/error cases -> UNVERIFIED, never VERIFIED/FAILED
        self.assertEqual(classify_status(checks, live_run_completed=False), STATUS_UNVERIFIED)
        self.assertEqual(classify_status(checks, live_run_completed=True, error="boom"), STATUS_UNVERIFIED)
        self.assertEqual(classify_status([], live_run_completed=True), STATUS_UNVERIFIED)

    def test_render_markdown_escapes_table_pipes(self):
        result = {
            "status": STATUS_UNVERIFIED,
            "status_rationale": "unit-test rationale",
            "timestamps_utc": {"finished": "2026-01-01T00:00:00+00:00", "elapsed_s": 0.1},
            "solver": {"name": "fake", "pyfemm_version": None},
            "model": {
                "spec": {
                    "width_m": 10e-3, "thickness_m": 0.5e-3, "depth_m": 1.0, "box_half_x_m": 15e-3,
                    "box_half_y_m": 10e-3, "rho_ohm_m": 1.724e-8, "mu_r": 1.0, "current_peak_a": 1.0,
                    "circuit_name": "foil", "ac_frequencies_hz": (100e3, 400e3), "mesh_copper_m": 0.015e-3,
                    "mesh_copper_coarse_m": 0.025e-3, "mesh_air_m": 0.5e-3,
                },
                "derived": {"sigma_s_per_m": 58.0e6, "r_dc_analytic_ohm": 0.003448},
            },
            "cases": [],
            "one_d_references": {},
            "mesh_noise_check": None,
            "validation_checks": [
                {"name": "x", "gating": True, "passed": False, "value": 1.0, "limit": 2.0, "note": "|a| / |b|"}
            ],
            "errors": [{"stage": "environment", "case_id": None, "message": "fake error"}],
            "limitations": ["limit"],
            "raw_artifacts": {"temp_root": "T", "run_dir": "R", "files": [], "file_count": 0, "total_bytes": 0, "all_deleted": True},
        }
        md = render_markdown(result)
        self.assertIn("UNIT-TEST", md.upper())
        self.assertIn("\\|a\\| / \\|b\\|", md)
        self.assertIn("fake error", md)


class TestFemmAcProbeArtifactReadOnly(unittest.TestCase):
    """Re-derive the saved live artifact from its own numbers without touching FEMM or writing."""

    def setUp(self):
        if not ARTIFACT_JSON.exists():
            self.skipTest(f"probe artifact not generated yet: {ARTIFACT_JSON}")

    def test_saved_artifact_consistency(self):
        data = json.loads(ARTIFACT_JSON.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], "1.0")
        self.assertEqual(data["probe_id"], "femm_ac_magnetics_probe")
        self.assertIn(data["status"], ALLOWED_STATUSES)
        self.assertIn(data["status"], (STATUS_VERIFIED, STATUS_FAILED, STATUS_UNVERIFIED))
        self.assertEqual(data["errors"], [])
        if data["status"] == STATUS_VERIFIED:
            self.assertGreaterEqual(len(data["cases"]), 3)
            self.assertTrue(all(c["passed"] for c in data["validation_checks"] if c["gating"]))
        checks_by_name = {c["name"]: c for c in data["validation_checks"]}
        spec = data["model"]["spec"]
        r_dc_ana = data["model"]["derived"]["r_dc_analytic_ohm"]
        self.assertAlmostEqual(r_dc_ana, spec["rho_ohm_m"] * spec["depth_m"] / (spec["width_m"] * spec["thickness_m"]), places=15)
        self.assertAlmostEqual(data["model"]["derived"]["sigma_ms_per_m"], 1.0 / spec["rho_ohm_m"] / 1e6, places=9)

        cases = {c["case_id"]: c for c in data["cases"]}
        self.assertIn("dc_0hz_fine", cases)
        self.assertIn("ac_400khz_fine", cases)
        self.assertIn("ac_100khz_fine", cases)
        for cid, c in cases.items():
            cur = complex(c["circuit"]["current"]["re"], c["circuit"]["current"]["im"])
            volts = complex(c["circuit"]["voltage"]["re"], c["circuit"]["voltage"]["im"])
            z = volts / cur
            self.assertAlmostEqual(z.real, c["impedance"]["re_ohm"], delta=1e-12 + 1e-9 * abs(z.real), msg=cid)
            self.assertAlmostEqual(z.imag, c["impedance"]["im_ohm"], delta=1e-12 + 1e-9 * abs(z.imag), msg=cid)
            self.assertAlmostEqual(abs(cur), spec["current_peak_a"], places=9, msg=cid)
            self.assertGreater(c["mesh"]["nodes"], 1000, msg=cid)
            self.assertGreater(c["mesh"]["elements"], 1000, msg=cid)
            # independent power-identity re-derivation
            if c["frequency_hz"] > 0:
                expected = 0.5 * (volts * cur.conjugate()).real
                l_eq = z.imag / (2 * math.pi * c["frequency_hz"])
                self.assertAlmostEqual(l_eq, c["impedance"]["equivalent_inductance_from_X_h"], places=12)
                ratio = z.real / r_dc_ana
                self.assertGreater(ratio, 1.001, msg=cid)
            else:
                expected = (volts * cur.conjugate()).real
                self.assertAlmostEqual(z.real, r_dc_ana, places=12)
            p_block = c["losses"]["resistive_loss_block_integral_w"]
            rel = abs(p_block - expected) / max(expected, 1e-30)
            self.assertLess(rel, 1e-5, msg=cid)
            self.assertAlmostEqual(rel, c["checks"]["power_identity_rel"], places=6, msg=cid)
            self.assertAlmostEqual(abs(cur - spec["current_peak_a"]) / spec["current_peak_a"], c["checks"]["current_residual_rel"], places=12)

        # AC numbers / mesh noise / 1-D brackets re-derived
        fine400 = cases["ac_400khz_fine"]
        coarse400 = cases["ac_400khz_coarse"]
        mesh_rel = abs(coarse400["impedance"]["re_ohm"] - fine400["impedance"]["re_ohm"]) / fine400["impedance"]["re_ohm"]
        self.assertAlmostEqual(mesh_rel, data["mesh_noise_check"]["relative_difference"], places=9)
        self.assertLess(mesh_rel, 0.01)
        self.assertIn("ac_400khz_mesh_noise_within_1pct", checks_by_name)
        self.assertTrue(checks_by_name["ac_400khz_mesh_noise_within_1pct"]["passed"])
        self.assertLess(fine400["mesh"]["nodes"], 200000)  # bounded probe size
        for key, ref in data["one_d_references"].items():
            self.assertTrue(ref["between_1d_brackets"], msg=key)
            self.assertAlmostEqual(
                ref["f_r_femm_2d"], ref["r_ac_femm_ohm"] / r_dc_ana, delta=1e-9 + 1e-7 * ref["f_r_femm_2d"]
            )
            self.assertLess(ref["f_r_symmetric_slab"], ref["f_r_femm_2d"], msg=key)
            self.assertLess(ref["f_r_femm_2d"], ref["f_r_dowell_m1"], msg=key)

        # raw .fem/.ans manifest: hashed, positive size, all deleted, no raw files kept in artifacts/
        raw = data["raw_artifacts"]
        self.assertTrue(raw["all_deleted"])
        self.assertEqual(len(raw["files"]), 8)
        self.assertEqual(raw["file_count"], 8)
        self.assertEqual(raw["total_bytes"], sum(f["bytes"] for f in raw["files"]))
        self.assertGreater(raw["total_bytes"], 1_000_000)
        for f in raw["files"]:
            self.assertTrue(f["deleted"], msg=f["name"])
            self.assertGreater(f["bytes"], 0)
            self.assertEqual(len(f["sha256"]), 64)
            int(f["sha256"], 16)  # valid hex digest
        self.assertEqual({Path(f["name"]).suffix for f in raw["files"]}, {".fem", ".ans"})
        self.assertFalse(DEFAULT_TEMP_ROOT.joinpath(Path(raw["run_dir"]).name).exists())
        leftovers = [p.name for p in DEFAULT_ARTIFACT_DIR.iterdir() if p.suffix.lower() in (".fem", ".ans")]
        self.assertEqual(leftovers, [])
        artifact_names = sorted(p.name for p in DEFAULT_ARTIFACT_DIR.iterdir())
        self.assertTrue({"ac_magnetics_probe.json", "ac_magnetics_probe.md"}.issubset(set(artifact_names)))
        # Later revisions add sibling compact summaries (foil_scan_v014, *_v015) to
        # the same directory; this probe's check is only that no raw solver output
        # or unexpected non-summary file is stored here (raw check above).
        self.assertTrue(all(name.endswith((".json", ".md")) for name in artifact_names), artifact_names)
        self.assertLess(ARTIFACT_JSON.stat().st_size, 64 * 1024)
        self.assertLess(ARTIFACT_MD.stat().st_size, 32 * 1024)

    def test_saved_markdown_matches_json(self):
        data = json.loads(ARTIFACT_JSON.read_text(encoding="utf-8"))
        md = ARTIFACT_MD.read_text(encoding="utf-8")
        self.assertIn(f"`{data['status']}`", md)
        self.assertIn("ac_magnetics_probe.json", md)
        self.assertIn("全部删除：`True`" if data["raw_artifacts"]["all_deleted"] else "全部删除：`False`", md)
        for c in data["cases"]:
            self.assertIn(c["case_id"], md)
        for f in data["raw_artifacts"]["files"]:
            self.assertIn(f["sha256"], md)
        # every table row must have a consistent, escaped cell count (no broken pipes from notes)
        for line in md.splitlines():
            if line.startswith("| ") and not line.startswith("|---") and "---" not in line.split("|")[1]:
                cells = line.replace("\\|", "\x00").split("|")
                self.assertGreaterEqual(len(cells), 4, msg=line)


@unittest.skipUnless(os.environ.get("PMDOS_RUN_FEMM_AC_PROBE") == "1", "set PMDOS_RUN_FEMM_AC_PROBE=1 to run the real FEMM AC probe")
class TestFemmAcProbeLiveOptIn(unittest.TestCase):
    def test_real_femm_ac_probe_runs_in_temp_only(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        base = DEFAULT_TEMP_ROOT
        base.mkdir(parents=True, exist_ok=True)
        run_tmp = Path(tempfile.mkdtemp(prefix="optin_", dir=str(base)))
        try:
            before = sorted(p.name for p in DEFAULT_ARTIFACT_DIR.iterdir()) if DEFAULT_ARTIFACT_DIR.exists() else []
            res = run_ac_probe(temp_root=run_tmp, artifacts_dir=None, write_artifacts=False, run_mesh_noise=True)
            self.assertEqual(res["status"], STATUS_VERIFIED, res.get("errors"))
            self.assertEqual(res["errors"], [])
            self.assertEqual(len(res["cases"]), 4)
            self.assertTrue(res["raw_artifacts"]["all_deleted"])
            self.assertEqual(res["raw_artifacts"]["file_count"], 8)
            self.assertFalse(Path(res["raw_artifacts"]["run_dir"]).exists())
            self.assertEqual(res["artifacts_written"], {"json": None, "md": None})
            ac = [c for c in res["cases"] if c["frequency_hz"] > 0]
            self.assertTrue(all(c["impedance"]["re_ohm"] > res["model"]["derived"]["r_dc_analytic_ohm"] for c in ac))
            after = sorted(p.name for p in DEFAULT_ARTIFACT_DIR.iterdir()) if DEFAULT_ARTIFACT_DIR.exists() else []
            self.assertEqual(before, after)  # live test never writes into artifacts/
        finally:
            shutil.rmtree(run_tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
