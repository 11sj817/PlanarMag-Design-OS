# PlanarMag Design OS (PM-DOS) — V0.1.2

**Status: executable V0.1 research platform + V0.1.2 optimization increment — NOT_RELEASED for any physical hardware, PCB fabrication, or 800 V/high-power test.**

Repository: `https://github.com/11sj817/PlanarMag-Design-OS` (private repository; offline CI via GitHub Actions runs only the non-solver test subset).

PM-DOS is a traceable, modular automation platform for high-frequency planar transformers. V0.1 built the stable interfaces, deterministic physics, real external solver calls and honest evidence; **V0.1.2** integrates 20 parallel subagent tasks plus a read-only GitHub source survey. It is **not** a finished fully automatic transformer designer.

## What actually runs in V0.1.2

| Loop | What runs | Evidence |
|---|---|---|
| BENCHMARK-001 L0 | via barrel DC R, minimum vias, inverse diameter, 10-point scan, 4 copper-exit shapes, 81 candidates / 73 feasible / 8 rejects / 3-objective Pareto (10 points); nonuniform loss-budget assessment | `artifacts/benchmark-001/`, `n20_loss_budget_assessment.json`, `n20_coupled_loss_summary.json` |
| Dowell L1 | classical foil `F_R`, harmonic loss, layer-order-resolved 1-D solver (scaled basis, high-Delta stable, consistent rho), 24-run scan | `tests/test_dowell.py`, DB L1 runs |
| Real FEMM L2 | 58 real FEMM 4.2 DC current-flow solves: 46 model coupons (20 initial + 6 active + 5 VERIFY + 10 domain expansion + 5 unique VERIFY2) + 12 N=20 layout-scan coupons; node/element counts, ρ(T), rho(T)-coupled temp; refined 4-level mesh/arc study | `artifacts/data_factory/`; `databases/simulation_factory.sqlite` |
| **Coupled barrel prototype** | multi-port conductance extraction (N+1 FEMM solves) + series barrel R_b: verified on 3×3 and 2 representative N=20 layouts vs fixed-0 V model | `src/planarmag/solvers/femm/coupled.py`; `artifacts/data_factory/femm_coupled_probe/` |
| Literature | read-only Zotero catalog (104 records, 99 with PDFs), 10 curated extractions, 14 traceable knowledge entries, 9 DOI checks, keyword searches | `databases/literature`, `databases/knowledge`, `artifacts/literature/` |
| Reproduction | Xie et al. 2026 three-layer impedance-matrix case reproduced (loss error < 0.03%); source inconsistency recorded | `artifacts/literature/reproduction_xie2026.md` |
| Data factory + fitting | physics baseline `R_dc_ideal * K_geom`; grouped FIT/VAL/TEST; active learning (6 real FEMM points); v002 rejected by domain gate; 10-point deliberate domain expansion; v003 GPR passes TEST + unique VERIFY2 with feature+raw-parameter domain coverage; v001/v002 remain `CANDIDATE`, v003 `RELEASED_RESEARCH` | `artifacts/models/via-coupon-kgeom-dc/`, `artifacts/data_factory/data_factory_summary.json` |
| V0.1.2 physics/geometry | Steinmetz/iGSE core-loss tools (no material library); winding layer-sequence→ConnectionGraph synthesis; rectangular/45° chamfer spiral geometry; stronger active-learning held-out exclusion | `src/planarmag/analytical/core_loss.py`, `winding/synthesis.py`, `geometry/spiral.py`; tests |
| KiCad 10.0.3 | headless `pcbnew` research coupon create/save/reload + `kicad-cli` DRC: **0 violations / 0 unconnected (`drc_clean=True`)**; still `NOT FOR FABRICATION` | `artifacts/capability/kicad_via_coupon.kicad_pcb`, `..._drc.json` |
| CI / independent audit | offline GitHub Actions subset (15 modules, 202 tests); `scripts/audit_delivery.py` read-only recomputation of DB, duplicates, FEMM hashes/KCL, model gates, manifest, DRC | `.github/workflows/ci.yml`; `scripts/run_ci_checks.py`; `artifacts/validation/independent_audit.json` |
| GitHub research | 3 read-only source surveys (40+ repository entries, overlaps across surveys) with license and commit pins | `docs/research/` |

**Not run / not verified in V0.1.2:** Maxwell 3-D live model build or solve (PyAEDT 1.9.0 + non-GUI AEDT 2026 R1 session open/close probe only), PLECS live simulation (RPC registry enabled at port 1080 but not listening; no call attempted), FEMM AC eddy-current loss, 3-D/thermal/insulation/partial-discharge tests, measurement calibration (L4 empty), any manufacturing release.

Read the actual run report: **`artifacts/V0_1_RUN_REPORT.md`**.
Read the acceptance record: **`artifacts/validation/V0_1_validation.md`**.
Read the independent audit: **`artifacts/validation/independent_audit.json`**.
Fast module status: **`docs/architecture/status_matrix.md`**.

## Quick start (Windows PowerShell)

Prerequisites used here: Python 3.13, installed packages in the current environment (`numpy`, `scipy`, `pandas`, `matplotlib`, `pydantic`, `jsonschema`, `scikit-learn`, `joblib`, `PyMuPDF`, `pyfemm`). FEMM is optional at import/test time; FEMM integration tests skip if unavailable.

```powershell
cd "C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS"
python -m pip install -e . --no-deps

# fast deterministic L0 benchmark
python scripts/run_v01_benchmark.py

# literature catalog + knowledge + reproduction (network optional for OpenAlex)
python scripts/run_literature_learning.py

# capability checks: MATLAB CLI, FEMM live probe, KiCad headless build/DRC, interface probes
python scripts/run_capability_checks.py

# real FEMM data factory + train v001 + active learning + v002 + domain expansion + v003 + VERIFY2
# --fresh now archives the previous DB/models/data_factory state into artifacts/archive/<UTC>_fresh/ FIRST
python scripts/run_simulation_factory.py --fresh --budget 6

# loss-budget/coupled post-processing, schemas, full tests, report + manifest, independent audit
python scripts/run_v01_benchmark.py
python scripts/assess_n20_loss_budget.py
python scripts/assess_n20_coupled_loss.py
python scripts/export_schemas.py
python -m unittest discover -s tests -v
python scripts/build_report.py
python scripts/audit_delivery.py
python scripts/run_ci_checks.py   # offline subset, same as GitHub Actions
```

`python scripts/run_all_checks.py` runs the complete sequence and saves `artifacts/test_log.txt`, validation record and delivery manifest. Historical V0.1.1 evidence was archived to `artifacts/archive/20261228T021802Z_fresh/` before the V0.1.2 rebuild.

### CLI examples

```powershell
planarmag info
planarmag via-point --diameter-mm 0.30 --plating-um 25 --length-mm 1.6 --current-a 66.64 --loss-budget-w 0.25
planarmag via-inverse --current-a 66.64 --n-vias 20 --plating-um 25 --length-mm 1.6 --loss-budget-w 0.25
planarmag db-search --target geometry_factor_total --tier L2_FEMM_2D --param "n_rows=3" --param "pitch_x_mm=1.3:1.5"
planarmag models --model-id via-coupon-kgeom-dc
```

## Repository map

```text
PlanarMag-Design-OS/
  AGENTS.md                     project rules for future agents/developers
  .github/workflows/ci.yml      GitHub Actions offline test matrix (Python 3.11 / 3.13; no solvers)
  docs/architecture/            overview + module status matrix
  docs/interfaces/              module contracts + unified data protocol
  docs/theory/formulas.md       formulas, units, assumptions and limits
  docs/workflows/               V0.1 loop + literature/data-factory workflow
  docs/research/                GitHub open-source surveys (planar, Maxwell/PLECS, FEMM/Dowell/loss)
  docs/reviews/                 independent V0.1.1 evidence audit
  docs/roadmap/                 V0.2..V1.0 plan
  schemas/                      19 generated JSON Schemas
  src/planarmag/
    core/                       Pydantic v2 protocol, IO, units, constants
    requirements/               BENCHMARK-001 teaching spec
    analytical/                 deterministic L0 conductor/transformer/core-loss formulas
    winding/                    connection-graph checker + layer-sequence synthesis
    geometry/                   via arrays, copper-exit polygons, rectangular spiral, DRC helper, 2-D plots
    solvers/dowell/             classical + layer-resolved 1-D foil model
    solvers/femm/               real FEMM 4.2 current-flow adapter (DC 2-D) + coupled barrel prototype
    solvers/maxwell|plecs/      environment/API probes, offline-tested adapters (live solve NOT executed)
    optimization/               via scan/Pareto, nonuniform sharing loss budget
    experiments/                SQLite store, features, domain, fitting, active learning, archive
    eda/                        KiCad headless adapter (research-only boards, DRC clean)
    knowledge/                  Zotero read-only, OpenAlex, models, reproduction
    reporting/                  benchmark runner, figures, report support
    orchestration/, validation/ contracts/placeholders for later versions
  adapters/kicad/               bundled-python board builder (DRC-clean research coupon)
  adapters/maxwell/             UNVERIFIED scaffold (not executed)
  databases/                    knowledge JSONL, literature catalog, SQLite simulation DB
  projects/BENCHMARK-001/       project spec + operating point (JSON)
  artifacts/                    generated evidence: reports, figures, CSVs, solver files, models, archive
  scripts/                      reproducible workflows, dynamic report builder, audit and CI helpers
  tests/                        283 unittest tests (formula -> schema -> solver -> data leakage -> rollback)
```

## BENCHMARK-001 core results (teaching assumptions)

Inputs: 400 kHz context, via-group RMS 66.64 A, `L_eff = 1.60 mm`, DC barrel-loss budget 0.25 W, copper ρ20 = 1.724e-8 Ω·m. Not manufacturer parameters.

- 0.30 mm finished hole + 25 µm plating: area **0.0255254 mm²**, single-via DC resistance **1.08065 mΩ**.
- Ideal equal sharing: minimum **20 vias**, loss 0.23995 W. Required diameter for N=20 under the budget: **0.28694 mm** (0.25 mm fails, 0.30 mm passes).
- L0 **81 candidates / 73 feasible / 10 Pareto points**; 3 minimized objectives (loss, footprint, via count; weights 45/35/20). L0 recommended candidate is preference-dependent; it is not an AC/3-D-qualified design.
- N=20 real FEMM DC 2D layout scan (12 coupons, fixed 6.5 mm pad width, old fixed-0 V electrode model): best 5×4 rect pitch 1.0 mm, K_geom=1.4628, S=3.305 vs worst 4×5 staggered pitch 1.4 mm, K_geom=1.7727, S=4.527.
- **Nonuniform barrel-loss budget (66.64 A RMS, 20°C)**:
  - fixed-0 V upper-bound approximation (all 12 layouts): S=3.305–4.527 → **0.793–1.086 W**, 0/12 satisfy 0.25 W; fixed-S implied N_min 64–87.
  - coupled barrel-resistance prototype (2 representative layouts only, N+1=21 FEMM solves each): S=1.2145–1.5036, K_geom=1.1468–1.3287 → **0.291–0.361 W**, 0/2 satisfy 0.25 W; fixed-S implied N_min 24–29 (20°C), 27–34 (60°C).
  - The fixed-0 V model overestimates total K_geom by ~20–25% (3×3 coupon: 1.3907 → 1.1143, −19.9%). Both remain **DC 0 Hz, 2-D, isothermal** and NOT_RELEASED; no AC/3-D/thermal claim.

## Data factory result (honest summary)

- v001 (bootstrap ridge quadratic) failed the held-out-family TEST gate: R² −0.3458, MAPE 6.27%; remains `CANDIDATE`.
- Active-learning round 1 ran 6 new real FEMM DC coupons (held-out families excluded); v002 GPR reached TEST R²=0.9983, but **failed the strict domain-coverage gate on VERIFY-A (0/5 in-domain)** and remains `CANDIDATE`.
- A deliberate domain-expansion batch added 10 real FEMM coupons on training-family boundaries (px=1.4 / py=1.0, no TEST-family points). v003 GPR then passed:
  - TEST (4 points): R² **0.9986**, MAPE **0.228%**, max rel error 0.366%;
  - unique VERIFY2 (5 new `r3_staggered` parameter points, no duplicate with VERIFY; new point 2 = 3×4 staggered 1.2×1.0 mm): R² **0.9892**, MAPE **0.595%**, max rel error **1.093%**, 5/5 in-domain;
  - domain gate now also checks **raw geometry/material parameters**: changing plating (e.g. 25→18 µm), barrel length (1.6→2.4 mm), copper thickness (35→70 µm), temp (20→60°C), etc. outside training values is rejected as out-of-domain.
- Status: `RELEASED_RESEARCH` for the **2-D DC via-array fixed-0 V coupon only**. Not AC loss; not manufacturing release. Out-of-domain queries must fall back to real simulation. GPR uncertainty is conservative and not a calibrated confidence interval.
- FEMM mesh/arc refinement: 4 levels (block 0.40/0.25/0.15/0.10 mm; arc 12/6/3/1.5°) gave 4449/5603/7756/12335 nodes and 8678/10992/15291/24450 elements; finest-pair K_geom relative change 0.0000327 (3.27e-5), `mesh_refinement_effective=True`.
- Known open issues (explicit, not hidden): VERIFY2 has only 5 points and shares the `r3_staggered` family with TEST; v002 remains rejected by domain gate; surrogate only covers fixed training geometry/material values.

## V0.1.2 audit fixes (from the independent review)

- VERIFY2 duplicate design removed; physical-design duplicate guard added to FEMM ingestion; DB cross-split duplicate groups = 0.
- Raw geometry/material parameter domain enforced in fitting and frozen evaluation (old v001–v003 metadata also recomputed from training samples when missing).
- FEMM mesh/arc refinement now produces monotonically growing meshes; added cross-process FEMM file lock.
- Coupled barrel-resistor model added as an opt-in prototype (does not silently replace the fixed-0 V dataset/surrogate target).
- KiCad research coupon DRC clean; study remains NOT FOR FABRICATION.
- `--fresh` archives previous DB/models/data_factory with SHA-256 manifest before rebuild.
- Dynamic report/validation: all V01 checks and known issues are computed from files/DB/predictions; manifest covers all 437 deliverable files (including FEMM raw `.fec/.anc`); `scripts/audit_delivery.py` independently verifies it.

## Safety and scope

- Any 800 V+ or high-power hardware remains **NOT_RELEASED** until formal engineering review, insulation/creepage/clearance, partial discharge, thermal, fault, protection and low-energy test validation.
- A DRC pass, simulation convergence, literature reproduction, coupled-model result or surrogate prediction is **not** hardware validation.
- Sibling projects (`100W半桥同步整流LLC`, 16.5 kW research folder, Zotero library) were read only and never modified.
- No license file has been selected for this repository; third-party code/data are not copied. GitHub research docs record licenses and commit pins; GPL/unlicensed repositories were used only as read-only references.

## Third-party notice

This is an internal research platform. Literature PDFs remain under their original licenses in the user's Zotero storage and are only referenced by path/hash; no copyrighted full text is copied into this repository. `docs/research/` records public GitHub repositories consulted read-only; no third-party code was copied into this repository.
