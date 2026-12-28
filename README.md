# PlanarMag Design OS (PM-DOS) — V0.1.4

**Status: executable research platform with real Maxwell 3D / FEMM AC / literature-data increments — NOT_RELEASED for any physical hardware, PCB fabrication, or 800 V/high-power test.**

Repository: `https://github.com/11sj817/PlanarMag-Design-OS` (private; GitHub Actions CI runs the offline test subset).

PM-DOS is a traceable, modular automation platform for high-frequency planar transformers. V0.1 built the stable interfaces and real-solver data factory; V0.1.2 integrated 20 subagent audits/fixes; V0.1.3 added real Maxwell 3D eddy-current solves, a real FEMM 2-D AC magnetics probe, full 12-layout coupled FEMM results with mesh sensitivity, PLECS static model extraction, multi-source literature/external datasets, and mandatory temporary-solver-file cleanup. **V0.1.4** adds a Maxwell-3D/FEMM cross-check resolving the single-block discrepancy, a real Maxwell 3D 2-via copper coupon solve, an 18-case FEMM AC foil scan, a usable core-loss material registry, and 10 page-verified literature benchmark points. It is **not** a finished automatic transformer designer.

## What actually runs (V0.1.3)

| Loop | What runs | Evidence |
|---|---|---|
| BENCHMARK-001 L0 | via barrel DC R, minimum vias, inverse diameter, 10-point scan, 4 copper-exit shapes, 81 candidates / 73 feasible / 8 rejects / 3-objective Pareto (10 points); nonuniform loss-budget assessment | `artifacts/benchmark-001/` |
| Dowell L1 | classical foil `F_R`, harmonic loss, layer-order-resolved 1-D solver (scaled basis, high-Delta stable, consistent rho), 24-run scan | `tests/test_dowell.py`, DB L1 runs |
| Real FEMM L2 (DC) | 58 real FEMM 4.2 DC solves: 46 model coupons (20 initial + 6 active + 5 VERIFY + 10 expansion + 5 unique VERIFY2) + 12 N=20 layout-scan coupons; node/element counts, rho(T), refined mesh/arc study | `artifacts/data_factory/`; `databases/simulation_factory.sqlite` |
| **Coupled barrel model** | multi-port conductance extraction (N+1=21 FEMM solves/layout) + series R_b: **all 12 N=20 layouts VERIFIED**; best-layout 2-level coupled mesh sensitivity (S/K change 0.011–0.019%) | `artifacts/data_factory/femm_coupled_probe/n20_full/`, `n20_mesh_sensitivity.json` |
| **FEMM 2-D AC magnetics (new)** | real 10×0.5 mm copper-foil 2-D AC eddy-current probe at 0/100/400 kHz with series circuit, complex V/I, power identity and two-mesh noise check: `VERIFIED_LIVE_AC` | `artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json`; `src/planarmag/solvers/femm/ac_probe.py` |
| **Maxwell 3D EddyCurrent (new)** | real AEDT 2026 R1 + PyAEDT 1.9 non-graphical solves: single copper block (1/10/100/400 kHz) and two parallel foils with opposite current (100/400 kHz); adaptive passes, SolidLoss raw values, independent validator | `artifacts/maxwell_v012/`; `artifacts/validation/maxwell_validation_summary.json`; `src/planarmag/solvers/maxwell/live_benchmark.py` |
| Literature & datasets (new) | OpenAlex 108 unique records; Zotero 114 PDFs → 496 raw snippets; 4 OA papers → 40 snippets; MKF (MIT) 86 R_ac/R_dc reference points + 4 MAS (Apache-2.0) samples; 41 vendor-verified Steinmetz parameter rows (10 materials); all provenance-checked | `datasets/`; `docs/research/*_v013.md`; `artifacts/validation/datasets_validation_v013.json` |
| PLECS | read-only structure extraction of `LLC16K.plecs` (95 components, 70 connections, Lr/Lm/Cr etc.); live RPC probe **BLOCKED** (port 1080 not listening; no config/process changed) | `artifacts/plecs_llc16k_structure.json`; `artifacts/plecs_live/probe_summary.json` |
| Data factory + fitting | physics baseline `R_dc_ideal * K_geom`; grouped FIT/VAL/TEST; active-learning 6 real FEMM points; v002 rejected by domain gate; 10-point domain expansion; v003 GPR passes TEST + unique VERIFY2 with feature+raw-parameter domain coverage; v001/v002 `CANDIDATE`, v003 `RELEASED_RESEARCH` | `artifacts/models/via-coupon-kgeom-dc/`; `artifacts/data_factory/data_factory_summary.json` |
| KiCad 10.0.3 | research coupon headless create/save/reload + DRC: **0 violations / 0 unconnected (`drc_clean=True`)**; still `NOT FOR FABRICATION` | `artifacts/capability/kicad_via_coupon.kicad_pcb`, `..._drc.json` |
| **V0.1.4 cross-check (new)** | same 5×0.5 mm cross-section: FEMM 2-D AC R_ac/R_dc=1.7628/3.3494 vs Maxwell 3-D block 1.6933/3.3372 → **+4.11% / +0.37%**, confirming +42–45% vs 1-D is finite-width edge crowding | `artifacts/maxwell_v012/ac_crosscheck_femm2d.json`; `scripts/run_ac_crosscheck.py` |
| **V0.1.4 Maxwell 3D via (new)** | real 3-D 2via double-layer copper coupon at 100 kHz: SolidLoss=1.2082e-3 W, R_ac=2.4163 mΩ, 179,101 elements, 2 adaptive passes converged, `UNVERIFIED_LIVE` (single frequency/no mesh convergence) | `artifacts/maxwell_via3d/via3d_live_summary.json`; `scripts/run_maxwell_via_live.py` |
| **V0.1.4 FEMM AC scan (new)** | 18 real 2-D foil cases (w=5/10/20 mm, t=0.1/0.35/0.5 mm, 100/400 kHz): R_ac/R_dc 1.172–2.115 @100 kHz, 1.459–4.138 @400 kHz; wider foil → larger R_ac/R_dc (opposite of naive preset; reported) | `artifacts/data_factory/femm_ac_probe/foil_scan_v014.json` |
| **V0.1.4 core/literature (new)** | `analytical/core_materials.py` loads 41 vendor Steinmetz rows with explicit conditions/warnings; 10 page-verified literature benchmark points (`curated_benchmark_points_v014.jsonl`) | `src/planarmag/analytical/core_materials.py`; `datasets/literature/curated_benchmark_points_v014.jsonl` |
| Verification/CI/cleanup | 723 unittest tests (5 skipped by design); CI subset 38 modules / 642 tests; dynamic V01/KI report; full deliverable manifest SHA-256; independent audit; artifact retention utility | `artifacts/validation/`; `.github/workflows/ci.yml`; `scripts/compact_solver_artifacts.py` |

**Not run / not verified in V0.1.3:** production-qualified Maxwell 3D transformer/via model (only block/foil benchmark coupons solved; block fails 1-D criterion, two foils pass only the 20% tolerance), PLECS live simulation, 3-D thermal/insulation/partial-discharge tests, measurement calibration (L4 empty), any manufacturing release.

Read the run report: **`artifacts/V0_1_RUN_REPORT.md`**. Acceptance record: **`artifacts/validation/V0_1_validation.md`**. Independent audit: **`artifacts/validation/independent_audit.json`**. Module status: **`docs/architecture/status_matrix.md`**. New data summary: **`artifacts/validation/new_data_summary.md`**.

## V0.1.4 new results (honest scope)

- **Maxwell 3-D ↔ FEMM 2-D AC cross-check**: identical 5×0.5 mm copper cross-section, 1 A peak, rho=1.724e-8 Ω·m:
  - 100 kHz: FEMM 2-D R_ac/R_dc=**1.7628** vs Maxwell 3-D **1.6933** (+4.11% FEMM higher);
  - 400 kHz: FEMM 2-D **3.3494** vs Maxwell 3-D **3.3372** (+0.37%);
  - both are +42–51% above the infinite-width 1-D symmetric-slab reference, so the earlier 42–45% discrepancy of the Maxwell block is explained by finite-width 3-D edge current crowding, not a Maxwell solver error. 29.8 MB temp `.fem/.ans` cleaned after hashing.
- **Maxwell 3-D 2via double-layer copper coupon** (100 kHz, real AEDT 2026 R1 AC Magnetic/EddyCurrent): upper/lower copper 12×3×0.035 mm, two vias d=0.3 mm/25 µm plating/1.6 mm barrel; `analyze_returned=True`, `is_solved=True`, 2 adaptive passes converged (final energy error 0.0298%), 179,101 elements (31,085 copper tets), SolidLoss=**0.001208164069 W**, R_ac=**2.4163 mΩ** (peak-phasor convention). `UNVERIFIED_LIVE` only: single frequency, no multi-level mesh convergence, no low-frequency/DC anchor; R_dc_naive is a rough scale reference only. 268.3 MB temp project cleaned with SHA-256 manifest, no AEDT processes left. Not a production-grade via/winding model.
- **FEMM 2-D AC foil parameter scan** (`VERIFIED_LIVE_AC`): 18/18 real solves, widths 5/10/20 mm × thickness 0.1/0.35/0.5 mm × 100/400 kHz. R_ac/R_dc at 100 kHz = **1.1720–2.1149**, at 400 kHz = **1.4592–4.1379**; all above symmetric 1-D, +17.2%…+91.6%; vs single-sided Dowell m=1 −29.8%…+58.4%. Measured trend is **wider foil → higher R_ac/R_dc** (more single-sided-Dowell-like), opposite the preset naive expectation and reported as such. 49.2 MB raw `.fem/.ans` cleaned. Isolated 2-D foil only.
- **Core-loss material registry**: `analytical/core_materials.py` loads the 41-row vendor dataset; explicit material+temperature required, no default material, out-of-range conditions rejected unless `allow_extrapolation=True` with warning; marks N87 derived-k, 3C90 source discrepancy, 3C98 overlap, temperature non-interpolation, etc.
- **Curated literature benchmark points**: 10 points re-opened and verified on original Zotero PDF pages (Xie 2026 AC resistance 80.55 mΩ @1 MHz; Li 2023 4.24 mΩ @500 kHz; PIM 55.6 mΩ; Shen 2020 optimal unfilled via diameter ~0.25 mm; 3F35 45 mW/cm³ @500 kHz/40 mT; etc.) with `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`/`CURATED_NOT_REPRODUCED` status; dataset validator now **14 files / 717 records / 0 failures / 79 warnings**.
- **Cleanup total**: V0.1.4 adds ~347 MB deleted-with-hash-manifest (29.8 MB cross-check + 268.3 MB Maxwell via + 49.2 MB FEMM AC scan) on top of V0.1.3's ~520 MB; compact artifacts only in repo.

## V0.1.3 real simulation results (honest scope)

### Maxwell 3D EddyCurrent (AEDT 2026 R1 / `ansys.aedt.core` 1.9.0, non-graphical)
- Runtime `solution_type="EddyCurrent"` reports **`AC Magnetic`**; real `analyze=True`, `is_solved=True`, no solve errors; all temporary projects/results (~465 MB) deleted after recording SHA-256/size.
- **Model A single copper block** 20×5×0.5 mm, 1 A peak, 58 MS/m, reported SolidLoss (PyAEDT display mW noted):
  - 1 kHz R_ac/R_dc = **1.0010** (+0.10% vs 1-D), 10 kHz **1.0732** (+7.12%), 100 kHz **1.6933** (+44.86%), 400 kHz **3.3372** (+41.69%) vs isolated-slab 1-D `Re[(z/2)coth(z/2)]`.
  - Status `UNVERIFIED_LIVE` (highest-frequency 20% postcheck failed). Length-doubling control changed 100 kHz ratio only −1%; attributed to 3-D finite-width (5 mm) edge current crowding (inferred, no field plot exported); ~2–3% mesh sensitivity.
- **Model B two parallel foils** 2×(20×5×0.5 mm), 0.2 mm vacuum gap, opposite 1 A peak, 100/400 kHz:
  - per-foil R_ac/R_dc = **1.8969** (100 kHz) / **4.1829** (400 kHz), −19.46% / −12.57% vs Dowell m=1.
  - Status `VERIFIED_LIVE` within run-time 20% postcheck; independent validator default 15% threshold would FAIL the 19.46% point — both thresholds are reported.
- Independent validator with `--slab-tolerance 0.20`: overall **FAILED** honestly (1 VERIFIED [two-foils], 3 FAILED [block + 2 controls], 3 UNVERIFIED [aux probes/cleanup]); **no threshold was relaxed to fake a pass**.

### FEMM 2-D AC magnetics probe (`VERIFIED_LIVE_AC`)
- 10×0.5 mm copper foil, 1 m extrusion depth, 1 A peak series circuit, rho=1.724e-8 Ω·m.
- 0 Hz R_dc=**3.448 mΩ** (analytic match 5.7e-15); 100 kHz R_ac=**6.6219 mΩ** (R_ac/R_dc=**1.9205**); 400 kHz R_ac=**12.7801 mΩ** (**3.7065**); 400 kHz two-mesh copper noise **0.408%**.
- 2-D finite-width edge crowding places results between symmetric 1-D slab and single-sided Dowell m=1; 2-D probe only (no vias/terminations/core/3-D). 17.3 MB `.fem/.ans` deleted after hashing.

### FEMM coupled N=20 (DC 0 Hz 2-D, all 12 layouts)
- S=**1.2145–1.5036**, K_geom,total=**1.1468–1.3287**, R_total=0.3227–0.3739 mΩ; 66.64 A RMS/20°C barrel loss **0.2914–0.3608 W** (0/12 pass 0.25 W; fixed-S implied N_min **24–29**); old fixed-0 V upper bound was 0.793–1.086 W.
- Only 2-D DC isothermal lumped R_b(T); not AC/3-D/thermal. 16.18 MB temp raw deleted; mesh sensitivity 6209→9553 nodes, changes ≤0.022%.

### Literature / external datasets
- **OpenAlex**: 14/14 queries, 108 unique records (99 DOI, 37 OA URL).
- **Zotero local**: 114 PDFs read-only, 106 with hits, 496 raw snippets with page/DOI/PDF hash (`UNVERIFIED_SNIPPET_NOT_CURATED`); no Zotero modifications.
- **OA papers**: 4 parsed, 40 snippets; all PDFs/temp files (17.25 MB) deleted after hash.
- **GitHub external (permissive licenses only)**: MKF (MIT) 11 cases / 86 R_ac/R_dc reference points + 4 MAS (Apache-2.0) provenance-wrapped examples; no GPL/unlicensed code/data copied.
- **Core-loss Steinmetz**: 41 vendor-verified rows, 10 ferrites (Ferroxcube 8, TDK PC95/N87) from primary sources; distinctions between manufacturer-reported, derived, and unverified values are recorded.
- Dataset validator: **13 files / 707 records / 0 failures / 79 warnings** (warnings mostly repeated DOIs across snippet datasets and upstream `/home/...` comments in MKF quotes).
- Details: `docs/research/*_v013.md`, `datasets/SCHEMA.md`, and the `README.md`/manifest files inside `datasets/` subfolders.

## Repository map

```text
PlanarMag-Design-OS/
  AGENTS.md                     project rules for future agents/developers
  .github/workflows/ci.yml      GitHub Actions offline test matrix (Python 3.11 / 3.13; no solvers)
  docs/architecture/            overview + module status matrix
  docs/interfaces/              module contracts + unified data protocol
  docs/theory/formulas.md       formulas, units, assumptions and limits
  docs/workflows/               loops + artifact retention policy
  docs/research/                GitHub/literature surveys (v012, v013)
  docs/reviews/                 independent V0.1.1 evidence audit
  docs/roadmap/                 V0.2..V1.0 plan
  schemas/                      19 generated JSON Schemas
  datasets/                     provenance-checked compact literature/external/core-loss data
  src/planarmag/
    analytical/                 L0 conductor/transformer/core-loss/eddy-current reference formulas
    winding/                    connection-graph checker + layer-sequence synthesis
    geometry/                   via arrays, copper-exit polygons, spiral geometry, DRC helpers
    solvers/dowell/             classical + layer-resolved 1-D foil model
    solvers/femm/               FEMM DC current-flow + coupled barrel prototype + 2-D AC magnetics probe
    solvers/maxwell/            PyAEDT probes, models3d, live_benchmark, via3d_runner (dry-run)
    solvers/plecs/              probes, offline adapter, static structure parser
    optimization/               via scan/Pareto, nonuniform sharing loss budget
    experiments/                SQLite store, features, domain, fitting, active learning, archive
    eda/                        KiCad headless adapter (research boards, DRC clean)
    knowledge/                  Zotero read-only, OpenAlex (with retries), models, reproduction
    reporting/                  benchmark runner, figures, report support
  adapters/kicad/               bundled-python board builder (DRC-clean research coupon)
  adapters/maxwell/             UNVERIFIED scaffold
  databases/                    knowledge JSONL, literature catalog, SQLite simulation DB
  projects/BENCHMARK-001/       project spec + operating point
  artifacts/                    evidence: reports, figures, solver summaries, models, archive
  scripts/                      reproducible workflows, validators, report builder, audit, CI, cleanup
  tests/                        723 unittest tests
```

## Quick start (Windows PowerShell)

```powershell
cd "C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS"
python -m pip install -e . --no-deps

python scripts/run_v01_benchmark.py
python scripts/run_literature_learning.py
python scripts/run_capability_checks.py
python scripts/run_simulation_factory.py --fresh --budget 6   # 默认先归档旧 DB/模型/data_factory 到 artifacts/archive/
python scripts/assess_n20_loss_budget.py
python scripts/assess_n20_coupled_loss.py
python scripts/export_schemas.py
python -m unittest discover -s tests -v
python scripts/validate_datasets.py
python scripts/summarize_new_data.py
python scripts/build_report.py
python scripts/audit_delivery.py
python scripts/run_ci_checks.py   # 离线子集，与 GitHub Actions 相同
```

V0.1.3 simulation/data scripts (need local solvers/network; temp solver outputs are cleaned after hashing):
```powershell
python scripts/run_coupled_n20_full.py
python scripts/run_coupled_mesh_sensitivity.py
python -m planarmag.solvers.femm.ac_probe
python -m planarmag.solvers.maxwell.live_benchmark --help
python scripts/validate_maxwell_results.py --slab-tolerance 0.20
python scripts/compact_solver_artifacts.py --audit D:\Temp\19863\opencode\<run_dir>
```

## Key data factory result (V0.1.2 rebuild, unchanged in V0.1.3)

- v001 bootstrap ridge quadratic failed TEST (R² −0.3458, MAPE 6.27%), `CANDIDATE`.
- v002 GPR reached TEST R²=0.9983 but failed strict domain gate on VERIFY-A (0/5 in-domain), `CANDIDATE`.
- v003 GPR after 10-point domain expansion:
  - TEST (4 points): R² **0.9986**, MAPE **0.228%**, max rel error 0.366%;
  - unique VERIFY2 (5 independent `r3_staggered` points, no duplicate with VERIFY): R² **0.9892**, MAPE **0.595%**, max rel error **1.093%**, 5/5 in-domain; domain gate also rejects changes in raw geometry/material parameters (plating, barrel length, copper thickness, temperature, etc.).
  - `RELEASED_RESEARCH` for the **2-D DC fixed-0 V coupon only**; not AC/coupled/3-D/manufacturing. GPR uncertainty is not calibrated.

## Safety and scope

- All hardware and manufacturing conclusions remain **NOT_RELEASED**. DRC pass, solver convergence, Maxwell/FEMM probes, literature snippets and surrogate predictions are not hardware validation.
- Sibling projects (`100W半桥同步整流LLC`, 16.5 kW research folder, Zotero library) were only read, never modified.
- No third-party code was copied. Datasets contain only permissively licensed data or short literature snippets with provenance; see `datasets/SCHEMA.md` and `docs/research/`.
- Historical V0.1.1/V0.1.2 snapshots remain in `artifacts/archive/` (excluded from current manifest, never auto-deleted).
