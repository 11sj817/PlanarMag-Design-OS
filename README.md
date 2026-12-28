# PlanarMag Design OS (PM-DOS) — V0.1.5

**Status: executable research platform with real Maxwell 3D / FEMM AC / literature-data increments — NOT_RELEASED for any physical hardware, PCB fabrication, or 800 V/high-power test.**

Repository: `https://github.com/11sj817/PlanarMag-Design-OS` (private; GitHub Actions CI runs the offline test subset).

PM-DOS is a traceable, modular automation platform for high-frequency planar transformers. V0.1 built the stable interfaces and real-solver data factory; V0.1.2 integrated 20 subagent audits/fixes; V0.1.3 added real Maxwell 3D eddy-current solves, a real FEMM 2-D AC magnetics probe, full 12-layout coupled FEMM results with mesh sensitivity, PLECS static model extraction, multi-source literature/external datasets, and mandatory temporary-solver-file cleanup. **V0.1.4** added a Maxwell-3D/FEMM cross-check, a real 100 kHz Maxwell 3D 2-via copper coupon solve, an 18-case FEMM AC foil scan, a core-loss material registry, and 10 page-verified literature benchmark points. **V0.1.5** adds a real (but `FAILED` on 3 of 4 cases) Maxwell 3D 2via multi-frequency/multi-mesh validation campaign, FEMM 2-D AC two-foil / 4-layer / 4-level-mesh / air-box studies, an unseen-family OOD gate check, cross-solver AC and Dowell-vs-FEMM comparisons, core-material boundary fixes and examples, 10 more page-verified literature benchmarks, 6 OA-paper snippet sets, 4 permissively licensed GitHub reference sources, a real PLECS RPC transport/load/close probe (bounded simulations timed out server-side; no waveforms), and an L4 low-energy validation plan. It is **not** a finished automatic transformer designer.

## What actually runs (cumulative through V0.1.5)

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
| **V0.1.4 core/literature** | `analytical/core_materials.py` loads 41 vendor Steinmetz rows with explicit conditions/warnings; 10 page-verified literature benchmark points (`curated_benchmark_points_v014.jsonl`) | `src/planarmag/analytical/core_materials.py`; `datasets/literature/curated_benchmark_points_v014.jsonl` |
| **V0.1.5 Maxwell 3D via validation (new)** | real AEDT campaign on the 2via coupon: 3 required cases (400 kHz coarse, 100 kHz fine, 400 kHz fine) **FAILED** in `analyze` (`3dedy` abnormal termination ×2; `Memory allocation error` ×1); optional 100 kHz coarse reproduction SOLVED and exactly matched V0.1.4 (R_ac=2.416328138 mΩ, relative difference 0); overall `FAILED`, no mesh/frequency convergence claim | `artifacts/maxwell_via3d_validation/via3d_validation_summary.json`; `artifacts/validation/maxwell_via_validation_summary.json`; `scripts/run_maxwell_via_validation.py` |
| **V0.1.5 FEMM AC studies (new)** | two-foil proximity `VERIFIED_LIVE_AC_2D_TWO_FOIL` (100/400 kHz per-foil R_ac/R_dc 1.9250/4.0158 vs Maxwell 1.8969/4.1829, +1.48%/−3.99%); 4-layer 100 kHz block F_R 4.978 vs interleaved 1.881 (−62.2%); single-foil 4-level copper mesh finest-two changes 0.260%/0.150%; air-box change ≤0.859% (width trend robust) | `artifacts/data_factory/femm_ac_probe/{two_foil_proximity,multilayer_scan,mesh_convergence,airbox_sensitivity}_v015.json` |
| **V0.1.5 comparison/OOD (new)** | matched FEMM-vs-Maxwell AC points max |rel| 4.105%, mean 2.488% (4 points; 50 non-comparable excluded); Dowell m=1 vs 18-case scan mean abs 23.49% (range −29.83%…+58.36%), symmetric 1-D +17.17%…+91.58%; r4_staggered OOD check correctly fell back to real FEMM (K_geom=1.32926) | `artifacts/validation/ac_model_comparison_v015.json`; `dowell_vs_femm_ac_scan_v015.json`; `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` |
| **V0.1.5 data/literature (new)** | 10 more page-verified benchmarks (20 total / 16 sources); 6 OA papers / 48 unverified snippets; 4 permissive GitHub sources / 114 unverified external references; 6 core-loss examples; dataset validator 25 files / 902 records / 0 failures / 84 warnings | `datasets/literature/curated_benchmark_points_v015.jsonl`; `datasets/external/planar3d_benchmarks_v015.json`; `artifacts/validation/datasets_validation_v013.json` |
| **V0.1.5 PLECS + plan/audit (new)** | RPC transport reachable; `plecs.load`/`plecs.close` succeeded on a renamed temp copy; two bounded `plecs.simulate` attempts timed out server-side (75 s / 45 s) → no waveforms (`UNVERIFIED`, no physical validation); L4 plan and independent audits are documentation only | `artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json`; `docs/workflows/l4_validation_plan_v015.md`; `docs/reviews/` |
| Verification/CI/cleanup | 1090 unittest tests (9 skipped by design/optional ML); offline CI subset 52 modules / 998 tests; dynamic V01/KI report; full deliverable manifest SHA-256; independent audit; artifact retention utility; V0.1.5 added ~521 MB hash-manifested cleanup | `artifacts/validation/`; `.github/workflows/ci.yml`; `scripts/compact_solver_artifacts.py` |

**Not run / not verified in V0.1.5:** production-qualified Maxwell 3D transformer/full-winding model (only simplified block/foil/2via coupons; the V0.1.5 multi-frequency/multi-mesh 2via campaign failed on 3 required cases), PLECS waveform/steady-state simulation (bounded calls timed out server-side), FEMM 3-D/core/via/termination models, 3-D thermal/insulation/partial-discharge tests, measurement calibration (L4 empty; plan only), any manufacturing release.

Read the run report: **`artifacts/V0_1_RUN_REPORT.md`**. Acceptance record: **`artifacts/validation/V0_1_validation.md`**. Independent audit: **`artifacts/validation/independent_audit.json`**. Module status: **`docs/architecture/status_matrix.md`**. New data summary: **`artifacts/validation/new_data_summary.md`**.

## V0.1.5 new results (honest scope)

- **Maxwell 3D 2via validation campaign — `FAILED` honestly**: real AEDT 2026 R1 campaign (4 new solves attempted, ~838.6 s): `400k_coarse`, `100k_fine`, `400k_fine` all failed inside `analyze` (`Process '3dedy' terminated abnormally...` ×2; `[error] Memory allocation error` for `400k_fine`) with 0 adaptive passes / no SolidLoss. Optional `100k_coarse_repro` solved and exactly reproduced V0.1.4: SolidLoss=0.001208164069 W, R_ac=**2.416328138 mΩ**, 179,101 elements / 31,085 copper tets, relative difference **0**. No mesh/frequency convergence could be assessed; independent validator gives overall **FAILED** (V0.1.4 file `UNVERIFIED_LIVE`, V0.1.5 file `FAILED`). 89 temp files / **268.63 MB** deleted with SHA-256 manifest; no AEDT residue. Likely related to low available memory (2.7–3.9 GB) but that is an inference, not a proven OS OOM record.
- **FEMM 2-D AC two-foil proximity (`VERIFIED_LIVE_AC_2D_TWO_FOIL`)**: two 5×0.5 mm foils, 0.2 mm gap, opposite ±1 A peak. Per-foil R_ac/R_dc = **1.9250 / 4.0158** at 100/400 kHz vs Maxwell 3-D two-foil **1.8969 / 4.1829** → **+1.48% / −3.99%** (≤10%); both lie between symmetric 1-D and one-sided Dowell m=1, consistent with finite-width edge crowding. 44/44 checks pass; 12 raw files / **28.18 MB** cleaned.
- **FEMM AC single-foil mesh convergence (`VERIFIED_LIVE_AC`)**: 10×0.5 mm and 5×0.5 mm at 400 kHz, four copper mesh levels 0.030/0.020/0.012/0.008 mm; nodes/elements grow monotonically; finest-two R_ac relative changes **0.260% / 0.150%** (≤1% pre-registered); 0.020 mm level exactly matches v014. 16 raw files / **42.10 MB** cleaned. Copper mesh only; air mesh/box not in this study.
- **FEMM AC 4-layer block vs interleaved (`VERIFIED_LIVE_AC`)**: 6/6 real solves. 100 kHz F_R,total block **4.9784** vs interleaved **1.8812** (−62.2%); 400 kHz **11.1877** vs **4.0163** (−64.1%); same direction as Dowell (7.10 vs 2.36; 14.50 vs 4.78). Absolute FEMM values are below Dowell (inferred: no core / open window return-flux spreading, not field-verified). Final 12 files / **56.41 MB** plus one earlier solved-but-hash-cleanup-failed attempt 12 files / **56.41 MB** all hashed and deleted.
- **FEMM AC air-box sensitivity**: 4 cases × 3 boxes (30×20 / 60×40 / 80×50 mm), 12/12 solves pass. Max |ΔR_ac| vs standard box **0.771%** (60×40) and **0.859%** (80×50); wider-foil → higher loss trend holds in all three boxes. 24 raw files / **58.47 MB** cleaned.
- **Cross-solver AC comparison (`VERIFIED`)**: 4 geometry-matched pairs (single 5×0.5×20 mm foil; two-foil 0.2 mm gap; 100/400 kHz) FEMM vs Maxwell max |rel| **4.105%**, mean **2.488%**; **50** non-comparable pairs explicitly excluded (`comparable=False`). 18-point foil scan vs symmetric 1-D +17.17%…+91.58% (mean +57.21%) and vs Dowell m=1 −29.83%…+58.36% (mean abs 23.49%); 10/18 between the two 1-D brackets, 8/18 above both. Observations apply only to this 18-case fixed-grid scan, not universal design rules.
- **OOD gate real check (`VERIFIED_OOD_REJECTED`)**: unseen `r4_staggered` (4×2 staggered 1.0×1.0 mm) real FEMM DC gives K_geom,total=**1.329260**; v003 feature domain `in_domain=False` (`outside_z=1.462`, `n_rows` outside) and raw-parameter domain also rejects → fallback to real simulation. Observation-only hard prediction +7.593% (`would_be_used=False`); 457,145 B temp raw cleaned. One OOD family only.
- **Core materials**: audit found and fixes addressed Ferroxcube polynomial temperature-bound risk (implementation-default conservative bound `[-40, 200] °C`, explicitly not a vendor claim, overridable by a future record `temperature_range_c`), 3C98 overlap warnings, 3F36 1 Hz gap / single-point extension diagnostics, and 3F4 inferred lower B bound. Dataset unchanged (41 rows); `artifacts/analytical/core_loss_examples_v015.json` has 6 real examples (3 in-domain, 2 explicit extrapolation, 1 rejected off-grid temperature) with provenance/warnings.
- **Literature/external data**: 10 new page-verified benchmark rows (20 total / 16 sources with v014; 9/20 measurement-type, 7/20 simulation; all `CURATED_NOT_REPRODUCED`), reproducibility assessment (1 immediately L0-reproducible, 1 partial sanity, 8 not directly reproducible), 6 OA papers / 48 `UNVERIFIED_SNIPPET_NOT_CURATED` snippets (10.25 MB PDF/GitHub downloads deleted), 25 GitHub repos screened → 4 permissive sources (MIT×3, Apache-2.0) / 114 `UNVERIFIED_EXTERNAL_REFERENCE` records (673 KB); no permissively licensed via 3D FEM dataset found. Dataset validator: **25 files / 902 records / 0 failures / 84 warnings**.
- **PLECS RPC**: port 1080 was listening; `plecs.get` returned HTTP 200 application-level fault (proof server executed the request); real `plecs.load`/`plecs.close` succeeded on a uniquely renamed temporary copy (`LLC16K_PMDOS_*`), source model SHA-256 unchanged. Bounded `plecs.simulate` attempts with 75 s (0.475 s window) and 45 s (5 ms window) both received server fault `-34000: Simulation exceeded maximum runtime`; **no waveforms** (`live_simulation_executed=false`, simulation `FAILED`, physical verification `UNVERIFIED`). Temp copies 2×100,912 B cleaned; no PLECS process/registry/preferences touched. Do not retry blindly; re-evaluate solver/sampling settings in the model with user approval or run in GUI.
- **Plans/audits**: `docs/workflows/l4_validation_plan_v015.md` (low-energy L4 calibration plan; no experiment run; all coupons NOT_RELEASED), `docs/reviews/v014_progress_audit.md` (subjective maturity ~22–27%), `docs/reviews/core_materials_audit.md`, `docs/research/via_3d_result_review_v015.md` (analytical scale check only), `artifacts/maxwell_planar3d_plan.json` (dry-run 4P4S block/interleaved Maxwell plan, 75 KB, no AEDT run).
- **Cleanup total**: V0.1.5 adds ~**521 MB** raw/temp data deleted after per-file size/SHA-256 manifests (268.63 + 28.18 + 42.10 + 112.81 + 58.47 + 0.46 + 10.25 + 0.20 MB), plus 0.29 MB GitHub scratch removed at integration; compact JSON/MD only in repo.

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
  tests/                        1090 unittest tests (9 skipped locally: opt-in live FEMM)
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

Simulation/data scripts (local solvers/network; temp solver outputs are written under `D:\Temp\19863\opencode\...` and cleaned after hashing; all default to dry-run/offline where applicable):
```powershell
# V0.1.3–V0.1.4
python scripts/run_coupled_n20_full.py
python scripts/run_coupled_mesh_sensitivity.py
python -m planarmag.solvers.femm.ac_probe
python scripts/run_ac_crosscheck.py
python scripts/run_femm_ac_foil_scan.py
python scripts/run_maxwell_via_live.py --help
python scripts/validate_maxwell_results.py --slab-tolerance 0.20
python scripts/compact_solver_artifacts.py --audit D:\Temp\19863\opencode\<run_dir>

# V0.1.5 (real solvers/network only when explicitly requested; compact summaries only)
python scripts/run_maxwell_via_validation.py --execute          # launches AEDT; budgeted/timeboxed; temp cleaned
python scripts/validate_maxwell_via_results.py --via-summary artifacts/maxwell_via3d/via3d_live_summary.json --via-summary artifacts/maxwell_via3d_validation/via3d_validation_summary.json --output artifacts/validation/maxwell_via_validation_summary.json
python scripts/run_femm_ac_two_foil.py
python scripts/run_femm_ac_mesh_convergence.py
python scripts/run_femm_ac_multilayer.py
python scripts/run_femm_ac_airbox_sensitivity.py
python scripts/run_ood_family_check.py
python scripts/compare_ac_models.py
python scripts/compare_dowell_femm_scan.py
python scripts/run_core_loss_examples.py
python scripts/extract_oa_benchmarks_v015.py
python scripts/harvest_planar3d_data_v015.py --check
python -m planarmag.solvers.maxwell.planar3d_runner     # dry-run only; no AEDT
python scripts/run_plecs_llc_sim.py                     # dry-run/port probe; add --allow-rpc --execute only when authorized
python scripts/validate_datasets.py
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
