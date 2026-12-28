# AGENTS.md — PlanarMag Design OS (PM-DOS)

Project-specific rules for future developers and AI agents. Read `README.md` and `artifacts/V0_1_RUN_REPORT.md` first.

## 1. Scope and non-negotiable boundaries

- Work inside `PlanarMag-Design-OS/` only. Treat sibling `AHB` projects, `D:\文献\ZoteroData`, installed EDA tools and their configs as **read-only** unless the user explicitly authorizes a change.
- Never overwrite `100W半桥同步整流LLC`, the 16.5 kW research folder, existing KiCad/EasyEDA/Altium projects, PLECS models or Zotero items. Copy into this project if reuse is needed.
- Hardware is **NOT_RELEASED**. No stage output may be described as fabrication-ready, insulation-qualified, thermally qualified or safe to energize. 800 V+ PCB work requires formal engineering review and low-energy test plan.
- Do not fabricate solver results, convergence, model accuracy, literature findings or acceptance records. If a solver cannot run, record `UNVERIFIED`/`BLOCKED` with the real error. Unimplemented capability = interface contract only.

## 2. Architecture that must remain stable

1. **Unified protocol first.** Modules exchange typed protocol objects (`src/planarmag/core/models.py`) or versioned JSON/DB rows, not ad-hoc text files. SI units internally; `Param` requires unit + provenance. Keep `schema_version`; add fields compatibly or bump the schema and provide migration.
2. **Physics / geometry / solver adapters are decoupled.** `analytical/` and `winding/` are deterministic and dependency-light. `geometry/` builds solver-neutral primitives. Each `solvers/<name>/` adapter owns solver-specific file formats and limitations.
3. **Do not break working modules when adding features.** Extend via new fields/adapters/versioned tables. Remove or rename existing protocol fields only with a migration note and updated schemas/tests.
4. **14 module responsibilities** are listed in `docs/architecture/status_matrix.md` and contracts in `docs/interfaces/module_contracts.md`. New capabilities (literature, data factory, active learning, model registry) live under `knowledge/`, `experiments/`, `reporting/` and attach to the existing protocol, not a parallel stack.

## 3. Evidence, units and data rules

- SI units in calculation and storage. Engineering units (mm, µm, mΩ, kHz, µH) are presentation only; label them explicitly (`_mm`, `_um`, `..._mohm`).
- Every parameter/result must be traceable to `geometry_version`, `material_version`, `operating_point_version`, solver settings/mesh/convergence and source (L0–L4). Never mix tiers in one training set without an explicit tier feature and recorded rationale.
- **L0** theory/analytical; **L1** Dowell 1-D; **L2** FEMM 2-D; **L3** Maxwell 3-D; **L4** experiment. Current FEMM adapter is **L2 DC current-flow only** — never label it AC/eddy-current or 3-D.
- FEMM current-flow coupon assumptions: 2-D planar, 0 Hz, inlet prescribed total current, via hole walls as individual fixed-0 V electrodes, barrel R added analytically (the default adapter/L2 dataset and v003 surrogate target). This fixed-0 V model is a conservative upper bound for total loss/current crowding. The opt-in `solvers/femm/coupled.py` prototype extracts the multi-port sheet conductance matrix and couples each barrel resistor R_b(T) to the common return; its K_geom/S must never be mixed with the fixed-0 V surrogate target. FEMM material conductivity must be supplied in S/m (58e6 for copper), not 58. FEMM calls go through `FemmSession` which takes a cross-process file lock (`D:\Temp\19863\opencode\femm.lock`) and requires ASCII staging paths.
- The 66.64 A benchmark value is a via-group RMS teaching assumption, never DC output current and never a manufacturer parameter.
- Literature evidence must distinguish manufacturer-confirmed, paper experiment, paper simulation, theory, engineering assumption, digitized/estimated data and pending validation. A paper's specific result is not a universal design rule.
- Zotero must be opened read-only (`mode=ro&immutable=1`). Full texts are referenced by path/hash, not copied.

## 4. Solver and model lifecycle rules

- Any external solver call must save: solver + version, geometry/material/operating-point version/hash, settings, mesh/mesh settings, convergence/status, raw outputs, timestamps. Failed calls are recorded as failed runs, not silently dropped.
- Only call a solver “verified” when a real run completes and post-checks (e.g. KCL/current balance) pass. FEMM/pyfemm currently requires ASCII staging paths; keep the existing staging + copy design.
- Model statuses: `CANDIDATE` -> `RELEASED_RESEARCH` only when the research gate passes BOTH the held-out TEST family and the untouched verification split (default `VERIFY2`), with **100% applicability-domain coverage** on both splits. Never promote to manufacturing release from this repo. Keep prior versions; use `rollback_model` + tests.
- Deliberate domain expansion (see `domain_expansion_designs()` in `experiments/factory.py`) is allowed only on training-family boundaries and must never include TEST-family / held-out-family points. `LAYOUT_SCAN` samples are for engineering studies only and must never enter model training/evaluation splits.
- `applicability_domain` uses a magnitude-based scale floor for features that were constant in training; never fall back to `std=1.0` for zero-variance features (that caused false in-domain extrapolation). Since V0.1.2 the domain check ALSO covers raw geometry/material parameters (`experiments/domain.py`): changing plating, barrel length, copper thickness, finished diameter, inlet, pad width, edge margin or temperature outside training values is out-of-domain and must fall back to real simulation. Old model metadata without `raw_param_domain` is recomputed from `training_sample_ids`.
- Duplicate physical designs across splits are forbidden: `run_femm_job` rejects a repeated physical signature in another split unless `allow_duplicate=True` is explicitly justified; `run_mesh_convergence` and reporting check duplicates as well.
- `scripts/run_simulation_factory.py --fresh` must archive the previous DB/model/data_factory state to `artifacts/archive/<UTC>_fresh/` with an `archive_manifest.json` before rebuilding; do not use `--no-archive` for routine work.
- V0.1.2 report/validation statuses are dynamic (`scripts/build_report.py`): never hard-code VERIFIED; known issues (KI-01..13) must remain visible. Manifest covers the complete deliverable tree (excluding `artifacts/archive/**`, manifest itself, and post-manifest audit files). `scripts/audit_delivery.py` is an independent read-only audit and must stay separate from production generation.
- No data leakage: group split by geometry family; TEST/VERIFY families never enter training/candidate pool. Frozen model evaluation must not refit. VERIFY2 and newly created verification points must be unique physical designs.
- Out-of-domain queries must return fallback-to-real-simulation. Do not use the surrogate for AC loss, thermal, coupled-barrel or manufacturing decisions. Core-loss functions have no built-in material parameters; do not present synthetic parameters as material data. The V0.1.3 `datasets/core_loss/steinmetz_parameters_v013.jsonl` rows are vendor-source extracts with stated caveats (e.g., 3C90 workbook differs from datasheet; N87 local fit) and are NOT automatically validated design inputs.
- **V0.1.3 real-data and temporary-file policy**: solver projects/results (`.aedt`, `.aedtresults`, `.fec/.anc`, `.fem/.ans`, PDFs) are written under `D:\Temp\19863\opencode\<run>_tmp/` or a dedicated temp dir, never directly added to the repo. Before deletion, record each file's relative path, size and SHA-256 in a compact cleanup manifest (JSON) and keep only compact JSON/MD/CSV summaries plus solver settings, convergence/post-checks and provenance in `artifacts/`. Existing tracked V0.1/V0.1.2 evidence is not retroactively deleted. `scripts/compact_solver_artifacts.py` implements this policy (default dry-run; `--apply` required).
  - Maxwell 3D real solves exist for single copper block and two parallel foils (`artifacts/maxwell_v012/`); distinguish `is_solved=true` from benchmark validation. Block is `UNVERIFIED_LIVE` (finite-width 3-D edge effect exceeds 1-D slab 20% postcheck); two-foils passes the 20% postcheck but fails the validator's default 15% tolerance. Never label them all "verified"; record exact statuses and tolerance used. Maxwell temp files ~465 MB were deleted with manifests (`session_cleanup_manifest.json`, per-JSON `raw_cleanup`).
  - FEMM 2-D AC magnetics probe (`solvers/femm/ac_probe.py`) is `VERIFIED_LIVE_AC` for one 10×0.5 mm foil at 0/100/400 kHz only; not a production AC adapter, no vias/core/3-D. FEMM AC magnetics uses `newdocument(0)`, material conductivity `Cduct` in MS/m, and `mo_blockintegral(4)` is time-average loss with peak-current convention.
  - FEMM coupled barrel model now covers all 12 N=20 layouts (`artifacts/data_factory/femm_coupled_probe/n20_full/`), with `n20_mesh_sensitivity.json` for the best layout; it remains 0 Hz 2-D isothermal lumped-Rb and must not be mixed with the fixed-0 V surrogate target.
  - PLECS live simulation remains BLOCKED/UNVERIFIED (port 1080 not listening; do not modify registry/preferences or kill user PLECS processes). `artifacts/plecs_llc16k_structure.json` is read-only static extraction, not a simulation result.
  - **V0.1.4 additions**: `artifacts/maxwell_v012/ac_crosscheck_femm2d.json` shows the Maxwell 3-D single block (5×0.5 mm section) agrees with FEMM 2-D AC on the same section to +4.11%/+0.37% at 100/400 kHz; the +42–45% vs 1-D slab is therefore finite-width edge crowding, not a Maxwell solver error. `artifacts/maxwell_via3d/via3d_live_summary.json` is a real 100 kHz 2via double-layer copper coupon solve (`is_solved=True`, R_ac=2.4163 mΩ, 179,101 elements, 2 adaptive passes) but only `UNVERIFIED_LIVE`: single frequency, no multi-level mesh convergence, no DC anchor, naive R_dc is not validated. `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` has 18 real 2-D single-foil AC cases; wider foil gives higher R_ac/R_dc (opposite of naive preset) — report observed direction, do not reverse. All raw `.aedt/.fem/.ans` temp files for these runs were SHA-256-listed then deleted (V0.1.4 ≈347 MB); compact JSON/MD only.
  - `analytical/core_materials.py` loads the 41-row Steinmetz dataset only with explicit material+temperature, no default; out-of-range is rejected unless `allow_extrapolation=True` (with warnings); N87 derived k / 3C90 discrepancy / 3C98 overlap are explicit warnings. Curated literature points (`datasets/literature/curated_benchmark_points_v014.jsonl`, 10 rows) are page-verified but `CURATED_NOT_REPRODUCED`, not design rules.
- **Dataset provenance**: every external/literature dataset under `datasets/` must pass `python scripts/validate_datasets.py` (status VERIFIED, no failures; warnings reviewed). No full PDFs/full text in the repo; no absolute host paths in manifests (use `<ZOTERO_DATA>/...`, `<TEMP>/...`); every record has source/URL/DOI or local hash, timestamp, and verification status. GPL/unlicensed repositories are read-only references, never copied. Core loss / snippet datasets stay `UNVERIFIED` as design inputs until manually curated.
- Do not promote a rule from one paper. Use `INDUSTRY_PRESENTATION` / `REVIEW` where appropriate; do not label a presentation as `MANUFACTURER_CONFIRMED`.

## 5. Safety and release language

- Use `VERIFIED`, `FAILED`, `UNVERIFIED` (and `PARTIAL`/`BLOCKED` only where explicitly defined) accurately. Passing tests prove only the tested software behavior.
- `RELEASED_RESEARCH` is a surrogate research status, not a design release. All physical designs remain `NOT_RELEASED`.
- KiCad DRC on research coupons is recorded including violations; it never authorizes Gerber release. Separate design generation from manufacturing release.

## 6. Standard commands

```powershell
python scripts/run_v01_benchmark.py
python scripts/run_literature_learning.py
python scripts/run_capability_checks.py
python scripts/run_simulation_factory.py --fresh --budget 6
python scripts/assess_n20_loss_budget.py
python scripts/assess_n20_coupled_loss.py
python scripts/export_schemas.py
python -m unittest discover -s tests -v
python scripts/validate_datasets.py
python scripts/validate_maxwell_results.py --slab-tolerance 0.20
python scripts/summarize_new_data.py
python scripts/build_report.py
python scripts/audit_delivery.py
python scripts/run_ci_checks.py
python scripts/run_all_checks.py
```

V0.1.3 simulation/data commands (local solvers/network; temp raw files cleaned with hash manifests):
`python scripts/run_coupled_n20_full.py`, `python scripts/run_coupled_mesh_sensitivity.py`, `python -m planarmag.solvers.femm.ac_probe`, `python -m planarmag.solvers.maxwell.live_benchmark --help`, `python scripts/compact_solver_artifacts.py --audit <dir>`.

GitHub: `https://github.com/11sj817/PlanarMag-Design-OS` (private). Offline CI now runs 38 modules / 642 tests (including synthetic/temp-fixture tests for new data tools; real solver tests are opt-in). Full local suite: 723 tests (5 skipped by design). Real FEMM/KiCad/Maxwell/PLECS runs stay on the local workstation. Do not copy GPL/unlicensed/third-party code; record licenses/commit pins in `docs/research/` when referencing public repositories.

Keep `artifacts/test_log.txt`, `artifacts/validation/V0_1_validation.*` and `artifacts/DELIVERY_MANIFEST.json` regenerated after material changes. If adding a dependency, update `pyproject.toml` and report the actual installed version.
