#!/usr/bin/env python
"""Run the explicit offline test subset used by GitHub Actions CI.

Every listed module is executed in its own subprocess and judged ONLY by that
subprocess's return code (plus the unittest "Ran N tests" line, so an empty or
missing module can never be reported as passing).  Modules that are not listed
are never counted as passed.

Included (offline, base dependencies only, portable paths):
  * tests.test_analytical           pure-Python L0 analytics
  * tests.test_dowell               numpy-only Dowell 1-D foil solver
  * tests.test_geometry             pure-Python via-array / copper-exit geometry
  * tests.test_winding_graph        pydantic winding connectivity checker
  * tests.test_protocol_models      pydantic + jsonschema + tracked schemas/
  * tests.test_benchmark_artifacts  read-only check of tracked artifacts/ (pandas)
  * tests.test_femm_studies         read-only check of persisted FEMM JSON
                                    artifacts; it NEVER imports or calls FEMM
  * tests.test_winding_synthesis    pure pydantic/math winding synthesis + Dowell foil
  * tests.test_archive              stdlib temp-dir tests of factory state archive
  * tests.test_core_loss            pure-Python L0 Steinmetz / iGSE core loss
  * tests.test_geometry_spiral      pure-Python rectangular/chamfered spiral geometry
  * tests.test_plecs_adapter_unit   offline PLECS probe/adaptor tests (mock sockets/registry;
                                    host-specific RPC tests skip cleanly off Windows)
  * tests.test_maxwell_adapter_unit offline PyAEDT adaptor/API contract tests (fake modules;
                                    the host-specific API check skips when PyAEDT is absent)
  * tests.test_report_builder       dynamic report/validation status logic on synthetic fixtures
  * tests.test_audit_delivery       independent read-only audit script on synthetic/temporary data
  * tests.test_eddy_analytical      analytical slab eddy-current reference (pure Python)
  * tests.test_maxwell_models3d     Maxwell 3D config/plan helpers (no AEDT import)
  * tests.test_maxwell_live_benchmark  Maxwell benchmark geometry/config/evidence helpers (offline)
  * tests.test_maxwell_via3d_runner Maxwell 3D via dry-run/API-plan offline tests
  * tests.test_validate_maxwell_results  read-only Maxwell result validator on temp fixtures
  * tests.test_femm_ac_probe        FEMM 2-D AC probe offline tests (live test opt-in)
  * tests.test_coupled_n20_full     compact FEMM coupled 12-layout summary checks
  * tests.test_coupled_mesh_sensitivity  compact FEMM coupled mesh-sensitivity checks
  * tests.test_compact_solver_artifacts  artifact retention/cleanup utility on temp dirs
  * tests.test_validate_datasets    dataset provenance validator on temp fixtures
  * tests.test_plecs_live_probe     PLECS RPC gate/probe offline tests (mock sockets)
  * tests.test_plecs_structure      PLECS LLC16K structure parser (synthetic; skip real model off-host)
  * tests.test_zotero_numeric_mining  Zotero snippet miner (synthetic; skip real DB off-host)
  * tests.test_openalex_planar_collect  OpenAlex collector with mocked responses
  * tests.test_oa_case_extraction   OA PDF snippet extractor (synthetic PDFs; no network)
  * tests.test_external_datasets    external MIT/Apache data manifest/hash checks
  * tests.test_core_loss_dataset    core-loss Steinmetz dataset schema/units checks
  * tests.test_summarize_new_data   new-data summary script on synthetic fixtures
  * V0.1.3–V0.1.5 offline additions (see OFFLINE_TESTS below): Maxwell/FEMM compact
    summary checks and offline runners, AC cross-comparisons, core-material registry/
    examples, curated/external datasets, PLECS mock scripts and OA synthetic extractors.
    Live solver tests remain opt-in and skip cleanly; no network/AEDT/FEMM/PLECS is used.

Deliberately NOT run here (need local tools/data, optional ML stack or have
Windows-only persisted paths):
  * tests.test_femm_integration     real FEMM/pyfemm COM solve (Windows)
  * tests.test_kicad_integration    KiCad bundled Python + pcbnew
  * tests.test_literature           hard-coded local Zotero sqlite path / literature DB
  * tests.test_data_factory         optional [ml] extra (scikit-learn + joblib)
                                    unpickling saved GPR models over a SQLite copy
  * tests.test_domain_raw           optional [ml] extra; trains/unpickles models
  * tests.test_factory_dedup        imports experiments.factory -> joblib ML stack;
                                    asserts against the local SQLite snapshot
  * tests.test_femm_mesh_refined    persisted artifact_dir uses Windows backslashes;
                                    also contains an opt-in live FEMM test
  * tests.test_femm_coupled         includes a live FEMM coupled-network integration test
                                    and probe artifact (in flux, not CI-stable yet)
  * tests.test_active_learning_policy  optional [ml] extra (scikit-learn + joblib)
  * tests.test_sharing_budget      tracked n20_layout_scan.csv stores Windows absolute
                                    artifact_dir paths, so it cannot resolve on Linux
  * tests.test_ood_family_check    imports planarmag.experiments.models -> optional [ml]
                                    extra (joblib + scikit-learn) to load the frozen GPR
  * tests.test_independent_family_check_v016  same optional [ml] dependency for frozen v003
                                    GPR loading; its real FEMM check supports --execute opt-in

Local full verification remains `python -m unittest discover -s tests -v`
(see scripts/run_all_checks.py); this script is only the CI-safe subset.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (module name under tests/, one-line description)
OFFLINE_TESTS: list[tuple[str, str]] = [
    ("test_analytical", "L0 via/transformer analytics (pure Python)"),
    ("test_dowell", "Dowell 1-D foil solver (numpy)"),
    ("test_geometry", "via array and copper-exit geometry (pure Python)"),
    ("test_winding_graph", "winding connectivity graph checker (pydantic)"),
    ("test_protocol_models", "protocol models, JSON schemas, hashing"),
    ("test_benchmark_artifacts", "read-only checks of tracked benchmark artifacts"),
    ("test_femm_studies", "read-only checks of persisted FEMM study JSON (no solver)"),
    ("test_winding_synthesis", "winding layer-sequence / connection-graph synthesis"),
    ("test_archive", "factory state archive on temporary directories (stdlib)"),
    ("test_core_loss", "L0 Steinmetz / iGSE core-loss functions (pure Python)"),
    ("test_geometry_spiral", "rectangular/chamfered planar spiral geometry (pure Python)"),
    ("test_plecs_adapter_unit", "offline PLECS adaptor probe/contract tests (no live RPC)"),
    ("test_maxwell_adapter_unit", "offline PyAEDT adaptor/API contract tests (no live solve)"),
    ("test_report_builder", "dynamic report/validation status logic (synthetic fixtures)"),
    ("test_audit_delivery", "independent read-only delivery audit (temp/synthetic data)"),
    ("test_eddy_analytical", "analytical slab eddy-current reference (pure Python)"),
    ("test_maxwell_models3d", "Maxwell 3D config/plan helpers (no AEDT import)"),
    ("test_maxwell_live_benchmark", "Maxwell 3D benchmark geometry/evidence helpers (offline)"),
    ("test_maxwell_via3d_runner", "Maxwell 3D via dry-run/API-plan offline tests"),
    ("test_validate_maxwell_results", "read-only Maxwell result validator (temp fixtures)"),
    ("test_femm_ac_probe", "FEMM 2-D AC probe offline tests (live opt-in)"),
    ("test_coupled_n20_full", "compact FEMM coupled 12-layout summary checks"),
    ("test_coupled_mesh_sensitivity", "compact FEMM coupled mesh-sensitivity checks"),
    ("test_compact_solver_artifacts", "artifact retention/cleanup utility (temp dirs)"),
    ("test_validate_datasets", "dataset provenance validator (temp fixtures)"),
    ("test_plecs_live_probe", "PLECS RPC gate/probe offline tests (mock sockets)"),
    ("test_plecs_structure", "PLECS LLC16K structure parser (synthetic; skip off-host)"),
    ("test_zotero_numeric_mining", "Zotero snippet miner (synthetic; skip real DB off-host)"),
    ("test_openalex_planar_collect", "OpenAlex collector with mocked responses"),
    ("test_oa_case_extraction", "OA PDF snippet extractor (synthetic PDFs; no network)"),
    ("test_external_datasets", "external MIT/Apache data manifest/hash checks"),
    ("test_core_loss_dataset", "core-loss Steinmetz dataset schema/units checks"),
    ("test_summarize_new_data", "new-data summary script (synthetic fixtures)"),
    ("test_ac_crosscheck", "Maxwell 3D vs FEMM 2-D AC cross-check summary (read-only)"),
    ("test_maxwell_via_live_script", "Maxwell 3D via live-run summary/script offline tests"),
    ("test_femm_ac_foil_scan", "FEMM AC foil scan summary offline checks"),
    ("test_core_materials", "core-loss Steinmetz material registry (temp/synthetic)"),
    ("test_curated_benchmark_points", "curated literature benchmark points schema/provenance"),
    # --- V0.1.5 offline additions (pure stdlib/base deps, no solver/network) ---
    ("test_compare_ac_models", "FEMM/Maxwell/Dowell AC comparison summary (read-only/offline)"),
    ("test_compare_dowell_femm_scan", "Dowell/1-D vs FEMM AC 18-case scan analysis (offline)"),
    ("test_core_loss_examples", "core-loss dataset examples and rejection/extrapolation checks"),
    ("test_curated_benchmark_points_v015", "V0.1.5 curated literature benchmark points schema/provenance"),
    ("test_external_planar3d_data", "V0.1.5 permissive GitHub planar3d benchmark manifest/hash checks"),
    ("test_femm_ac_airbox_sensitivity", "FEMM AC air-box sensitivity compact summary (live opt-in)"),
    ("test_femm_ac_mesh_convergence", "FEMM AC mesh convergence compact summary (live opt-in)"),
    ("test_femm_ac_multilayer", "FEMM AC multilayer block/interleaved summary (live opt-in)"),
    ("test_femm_ac_two_foil", "FEMM AC two-foil proximity summary (live opt-in)"),
    ("test_maxwell_planar3d_runner", "Maxwell 3D planar-winding dry-run/plan helpers (no AEDT)"),
    ("test_maxwell_via_validation", "Maxwell 3D via result validator (synthetic/temp fixtures)"),
    ("test_maxwell_via_validation_script", "Maxwell 3D via validation campaign runner offline tests"),
    ("test_oa_benchmark_extraction_v015", "V0.1.5 OA PDF snippet extraction (synthetic PDFs, no network)"),
    ("test_plecs_llc_sim_script", "PLECS LLC bounded-simulation script offline/mock tests"),
    # --- V0.1.6 offline additions (pure stdlib/base deps, no solver/network) ---
    ("test_analyze_external_benchmarks_v016", "V0.1.6 external benchmark usability analysis (offline)"),
    ("test_compare_multilayer_dowell_v016", "V0.1.6 Dowell vs FEMM multilayer comparison (read-only)"),
    ("test_curated_benchmark_points_v016", "V0.1.6 curated literature benchmark points schema/provenance"),
    ("test_femm_ac_1mhz_probe_v016", "FEMM AC 1 MHz single-foil probe summary (live opt-in)"),
    ("test_femm_ac_multilayer_mesh_v016", "FEMM AC multilayer mesh convergence summary (live opt-in)"),
    ("test_femm_ac_two_foil_convergence_v016", "FEMM AC two-foil convergence summary (live opt-in)"),
    ("test_femm_ac_temperature_v016", "FEMM AC temperature/frequency sweep summary (live opt-in)"),
    ("test_l4_measurements", "V0.1.6 L4 measurement intake/validation (synthetic examples only)"),
    ("test_llc_analytical", "V0.1.6 ideal LLC FHA analytical module (offline)"),
    ("test_loss_budget", "V0.1.6 L0/L1 loss budget aggregation (offline)"),
    ("test_maxwell_via_anchor_plan", "V0.1.6 Maxwell via DC/low-frequency anchor dry-run plan"),
    ("test_plecs_llc_long_v016", "V0.1.6 PLECS long-timeout attempt offline/read-only tests"),
    ("test_plecs_waveform_analysis", "V0.1.6 PLECS waveform analysis module (synthetic only)"),
    ("test_reproduce_curated_benchmarks_v016", "V0.1.6 curated benchmark L0 reproduction records"),
    ("test_thermal", "V0.1.6 L0 thermal resistance / 1-D network module (offline)"),
    # --- V0.1.7 offline additions (pure stdlib/base deps, no solver/network) ---
    ("test_analyze_fbw_trends_v017", "V0.1.7 FBW external SolidLoss trend analysis (read-only)"),
    ("test_assess_n20_coupled_temperature_v017", "V0.1.7 N=20 coupled isothermal temperature scaling (offline)"),
    ("test_audit_maxwell_via_v016", "V0.1.7 independent read-only audit of V0.1.6 Maxwell 2via benchmark"),
    ("test_curated_benchmark_points_v017", "V0.1.7 curated literature benchmark points schema/provenance"),
    ("test_femm_ac_1mhz_mesh_v017", "V0.1.7 FEMM AC 1 MHz 3-level mesh convergence summary (live opt-in)"),
    ("test_femm_ac_freq_sweep_100c_v017", "V0.1.7 FEMM AC 100 C wide frequency sweep summary (live opt-in)"),
    ("test_femm_ac_multilayer_gap_v017", "V0.1.7 FEMM AC multilayer inter-layer gap sweep summary (live opt-in)"),
    ("test_femm_ac_multilayer_mesh_400k_v017", "V0.1.7 FEMM AC multilayer 400 kHz mesh convergence summary (live opt-in)"),
    ("test_llc_fha_budget_v017", "V0.1.7 LLC FHA + loss budget + thermal illustrative example (offline)"),
    ("test_maxwell_via_lowfreq_v017", "V0.1.7 Maxwell 2via 100 Hz/1 kHz low-frequency anchor record tests"),
    ("test_oa_benchmark_extraction_v017", "V0.1.7 OA PDF snippet extraction with license/caution fields (synthetic)"),
    ("test_plecs_llc_local_v017", "V0.1.7 PLECS bounded TimeSpan partial-window record tests (offline)"),
    ("test_reproduce_curated_benchmarks_v017", "V0.1.7 v016 curated benchmark L0 reproduction records"),
    ("test_thermal_dynamic_v017", "V0.1.7 L0 transient thermal / via-array module (offline)"),
    # --- V0.1.8 offline additions (pure stdlib/base deps, no solver/network) ---
    ("test_analytical_hardening_v018", "V0.1.8 loss_budget/llc finite boundary hardening (offline)"),
    ("test_audit_test_isolation_v018", "V0.1.8 test isolation/portability audit scanner (offline/read-only)"),
    ("test_build_ac_coupled_dataset_v018", "V0.1.8 AC/coupled research dataset builder (offline/read-only)"),
    ("test_check_maxwell_terminal_balance_v018", "V0.1.8 Maxwell terminal balance checker / evidence gap audit (offline)"),
    ("test_curated_benchmark_points_v018", "V0.1.8 curated thermal/insulation/EMC benchmark points"),
    ("test_insulation_emc_v018", "V0.1.8 L0 insulation/EMC research prototype (offline)"),
    ("test_l4_hardening_v018", "V0.1.8 L4 strict/preflight and synthetic-record hardening (offline)"),
    ("test_l4_package_template_v018", "V0.1.8 L4 low-energy experiment package template (offline)"),
    ("test_map_plecs_signals_v018", "V0.1.8 PLECS read-only 53-column signal mapping (offline)"),
    ("test_maxwell_via_dc_v018", "V0.1.8 Maxwell DC Conduction blocked/memory-gate record tests (offline)"),
    ("test_maxwell_winding_core_plan_v018", "V0.1.8 Maxwell winding/core/thermal dry-run plan (offline)"),
    ("test_oa_benchmark_extraction_v018", "V0.1.8 OA PDF snippets thermal/insulation/EMC (synthetic)"),
    ("test_plecs_runtime_strategy_v018", "V0.1.8 PLECS runtime strategy offline analysis (offline)"),
    ("test_plecs_waveform_hardening_v018", "V0.1.8 waveform CSV path/finite/duplicate-key hardening (offline)"),
    ("test_thermal_hardening_v018", "V0.1.8 thermal/thermal_dynamic boundary hardening (offline)"),
    ("test_experiment020", "V0.2 experiment inputs, hashes, resume, physical checks and L4 pairing (offline)"),
]

# Listed only for transparency in the summary; these are NEVER executed here.
EXCLUDED_TESTS: dict[str, str] = {
    "test_femm_integration": "needs FEMM/pyfemm COM on Windows",
    "test_kicad_integration": "needs KiCad bundled Python + pcbnew",
    "test_literature": "uses local Zotero database path / private literature data",
    "test_data_factory": "needs optional [ml] extra (scikit-learn/joblib) and saved GPR model pickles",
    "test_domain_raw": "needs optional [ml] extra (scikit-learn/joblib) and model training/unpickling",
    "test_factory_dedup": "imports experiments.factory (joblib ML stack) and asserts against local SQLite",
    "test_femm_mesh_refined": "persisted artifact_dir uses Windows backslashes; also has opt-in live FEMM test",
    "test_femm_coupled": "includes live FEMM integration + Windows-path probe artifacts; not CI-stable",
    "test_active_learning_policy": "needs optional [ml] extra (scikit-learn/joblib) to fit/save models",
    "test_sharing_budget": "tracked n20_layout_scan.csv stores Windows absolute artifact_dir paths",
    "test_ood_family_check": "imports planarmag.experiments.models -> optional [ml] extra (joblib/scikit-learn)",
    "test_independent_family_check_v016": "imports planarmag.experiments.models -> optional [ml] extra (joblib/scikit-learn)",
    "test_domain_joint_support_v017": "imports planarmag.experiments.models -> optional [ml] extra (joblib/scikit-learn)",
    "test_additional_heldout_check_v017": "imports planarmag.experiments.models -> optional [ml] extra (joblib/scikit-learn)",
    "test_domain_joint_support_v018": "imports planarmag.experiments.models -> optional [ml] extra (joblib/scikit-learn)",
    "test_multifamily_femm_check_v018": "imports planarmag.experiments.models -> optional [ml] extra (joblib/scikit-learn)",
    "test_v004_candidate_v018": "imports planarmag.experiments.models -> optional [ml] extra (joblib/scikit-learn)",
    "test_coupled_layout_candidate_v018": "script imports planarmag.experiments.models -> optional [ml] extra (joblib/scikit-learn)",
}

_RAN_RE = re.compile(r"^Ran (\d+) tests? in [\d.]+s$", re.MULTILINE)
_SKIPPED_RE = re.compile(r"^OK \(skipped=(\d+)\)", re.MULTILINE)


def _env() -> dict[str, str]:
    env = os.environ.copy()
    paths = [str(ROOT / "src"), str(ROOT)]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["MPLBACKEND"] = "Agg"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run_module(name: str) -> dict[str, object]:
    test_file = ROOT / "tests" / f"{name}.py"
    cmd = [sys.executable, "-B", "-m", "unittest", "-v", f"tests.{name}"]
    t0 = time.perf_counter()
    if not test_file.exists():
        return {
            "name": name,
            "cmd": cmd,
            "rc": None,
            "ran": None,
            "skipped": None,
            "elapsed": 0.0,
            "output": f"test file not found: {test_file}",
            "status": "FAIL",
            "note": "missing test module",
        }
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    elapsed = time.perf_counter() - t0
    output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    m = _RAN_RE.search(output)
    ran = int(m.group(1)) if m else None
    ms = _SKIPPED_RE.search(output)
    skipped = int(ms.group(1)) if ms else 0

    if proc.returncode != 0:
        status, note = "FAIL", f"subprocess rc={proc.returncode}"
    elif ran is None:
        status, note = "FAIL", "no unittest summary line; treated as not passed"
    elif ran == 0:
        status, note = "FAIL", "0 tests executed; not counted as pass"
    elif skipped:
        status, note = "PASS", f"{skipped} test(s) skipped at runtime"
    else:
        status, note = "PASS", ""
    return {
        "name": name,
        "cmd": cmd,
        "rc": proc.returncode,
        "ran": ran,
        "skipped": skipped,
        "elapsed": elapsed,
        "output": output,
        "status": status,
        "note": note,
    }


def main() -> int:
    t_start = time.perf_counter()
    print("PlanarMag Design OS - offline CI checks")
    print(f"Python {sys.version.split()[0]} on {sys.platform}; root={ROOT}")
    print("External solvers (FEMM/Maxwell/KiCad/PLECS/Zotero/OpenAlex) are NOT exercised here.\n")

    results: list[dict[str, object]] = []
    for name, desc in OFFLINE_TESTS:
        print(f"===== tests.{name}: {desc} =====")
        res = _run_module(name)
        results.append(res)
        out = str(res["output"]).strip()
        if out:
            print(out)
        print(
            f"[{res['status']}] tests.{name} rc={res['rc']} ran={res['ran']} "
            f"elapsed={res['elapsed']:.2f}s"
            + (f" ({res['note']})" if res["note"] else "")
        )
        print()

    listed = {name for name, _ in OFFLINE_TESTS}
    present = sorted(p.stem for p in (ROOT / "tests").glob("test_*.py"))
    unclassified = [n for n in present if n not in listed and n not in EXCLUDED_TESTS]

    print("===== EXCLUDED (not run by this CI subset; never counted as passed) =====")
    for name, reason in EXCLUDED_TESTS.items():
        marker = "present" if name in present else "not found"
        print(f"  NOT RUN  tests.{name} [{marker}] - {reason}")
    if unclassified:
        print("===== UNCLASSIFIED test files found (NOT RUN; register explicitly if offline-safe) =====")
        for name in unclassified:
            print(f"  NOT RUN  tests.{name} - not in offline CI list")
    print()

    print("===== SUMMARY =====")
    print(f"{'STATUS':<6} {'MODULE':<30} {'RC':>3} {'RAN':>4} {'ELAPSED':>8}  NOTE")
    total_ran = 0
    all_ok = True
    for res in results:
        status = str(res["status"])
        if status != "PASS":
            all_ok = False
        if isinstance(res["ran"], int):
            total_ran += res["ran"]
        rc = "-" if res["rc"] is None else str(res["rc"])
        ran = "-" if res["ran"] is None else str(res["ran"])
        print(
            f"{status:<6} tests.{res['name']:<23} {rc:>3} {ran:>4} "
            f"{res['elapsed']:>7.2f}s  {res['note']}"
        )
    passed_modules = sum(1 for r in results if r["status"] == "PASS")
    total_elapsed = time.perf_counter() - t_start
    print(
        f"\nModules passed: {passed_modules}/{len(results)}; tests executed: {total_ran}; "
        f"total elapsed: {total_elapsed:.2f}s"
    )
    print("CI_OFFLINE_OK" if all_ok else "CI_OFFLINE_FAILED")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
