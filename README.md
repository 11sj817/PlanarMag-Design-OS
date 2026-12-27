# PlanarMag Design OS (PM-DOS) — V0.1.1

**Status: executable V0.1 foundation + 20-subagent audit optimization increment — NOT_RELEASED for any physical hardware, PCB fabrication, or 800 V/high-power test.**

PM-DOS is a traceable, modular automation platform for high-frequency planar transformers. V0.1 deliberately favours stable interfaces, deterministic physics, real external solver calls and honest evidence over feature count. It is **not** a finished fully automatic transformer designer.

## What actually runs in V0.1

| Loop | What runs | Evidence |
|---|---|---|
| BENCHMARK-001 L0 | via barrel DC R, minimum vias, inverse diameter, foil width, 10-point diameter/plating scan, 4 copper-exit shapes, 2-D drawings, 81-candidate screen with 8 constraint rejects + 3-objective Pareto (10 points) | `artifacts/benchmark-001/` |
| Dowell L1 | classical foil `F_R`, harmonic loss, layer-order-resolved 1-D solver (scaled basis, high-Delta stable, consistent rho), 24-run scan | `tests/test_dowell.py`, DB L1 runs |
| Real FEMM L2 | 58 real FEMM 4.2 current-flow solves: 46 model coupons (20 initial + 6 active + 5 VERIFY + 10 domain expansion + 5 untouched VERIFY2) + 12 N=20 layout-scan coupons; node/element counts, rho(T), mesh-convergence study | `artifacts/data_factory/`; `databases/simulation_factory.sqlite` |
| Literature | read-only Zotero catalog (104 records, 99 with PDFs), 10 curated extractions, 14 traceable knowledge entries, 9/9 OpenAlex DOI checks, 12 keyword searches | `databases/literature`, `databases/knowledge`, `artifacts/literature/` |
| Reproduction | Xie et al. 2026 three-layer impedance-matrix case reproduced (loss error < 0.03%); source inconsistency recorded | `artifacts/literature/reproduction_xie2026.md` |
| Data factory + fitting | physics baseline `R_dc_ideal * K_geom`; grouped train/val/test; active-learning 6 real FEMM points; v002 rejected by strict domain-coverage gate; deliberate 10-point domain expansion; v003 GPR passes TEST + untouched VERIFY2 with 100% domain coverage | `artifacts/models/via-coupon-kgeom-dc/`, `artifacts/data_factory/data_factory_summary.json` |
| FEMM layout/mesh | N=20 benchmark layout scan (real DC 2D; best 5×4 rect pitch 1.0 mm); 4-level mesh convergence (finest-pair K_geom change 0.0022%) | `artifacts/data_factory/femm_layout_n20/`, `femm_mesh_convergence/` |
| KiCad 10 | headless `pcbnew` research coupon create/save/reload + `kicad-cli` DRC (25 violations/18 unconnected; `drc_clean=False`) | `artifacts/capability/kicad_via_coupon.kicad_pcb`, `..._drc.json` |

**Not run / not verified in V0.1:** Maxwell 3-D live solve (PyAEDT interface detected, scaffold only), PLECS live simulation, FEMM AC eddy-current loss, thermal/insulation/partial-discharge tests, measurement calibration (L4 empty), manufacturing release.

Read the first actual run report: **`artifacts/V0_1_RUN_REPORT.md`**.
Read the acceptance record: **`artifacts/validation/V0_1_validation.md`**.
Fast module status: **`docs/architecture/status_matrix.md`**.

## Quick start (Windows PowerShell)

Prerequisites used here: Python 3.13, installed packages in the current environment (`numpy`, `scipy`, `pandas`, `matplotlib`, `pydantic`, `jsonschema`, `scikit-learn`, `joblib`, `PyMuPDF`, `pyfemm`, `pytest` not required). FEMM is optional at import/test time; FEMM integration tests skip if unavailable.

```powershell
cd "C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS"
python -m pip install -e . --no-deps

# fast deterministic L0 benchmark
python scripts/run_v01_benchmark.py

# literature catalog + knowledge + reproduction (network optional for OpenAlex)
python scripts/run_literature_learning.py

# capability checks: MATLAB CLI, FEMM live probe, KiCad headless build/DRC, interface probes
python scripts/run_capability_checks.py

# real FEMM data factory + train v001 + active learning batch + v002 + untouched VERIFY (~60 s)
python scripts/run_simulation_factory.py --fresh --budget 6

# JSON Schemas, tests, report and manifest
python scripts/export_schemas.py
python -m unittest discover -s tests -v
python scripts/build_report.py
```

`python scripts/run_all_checks.py` runs the full sequence, saves `artifacts/test_log.txt`, validation record and delivery manifest. All scripts are safe to rerun; `--fresh` only removes PM-DOS-owned generated DB/artifacts under this project, never sibling projects.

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
  docs/architecture/            overview + module status matrix
  docs/interfaces/              module contracts + unified data protocol
  docs/theory/formulas.md       formulas, units, assumptions and limits
  docs/workflows/               V0.1 loop + literature/data-factory workflow
  docs/roadmap/                 V0.2..V1.0 plan
  schemas/                      19 generated JSON Schemas
  src/planarmag/
    core/                       Pydantic v2 protocol, IO, units, constants
    requirements/               BENCHMARK-001 teaching spec
    analytical/                 deterministic L0 conductor/transformer formulas
    winding/                    connection-graph checker (open/short/polarity/parallel)
    geometry/                   via arrays, copper-exit polygons, DRC helper, 2-D plots
    solvers/dowell/             classical + layer-resolved 1-D foil model
    solvers/femm/               real FEMM 4.2 current-flow adapter (DC 2-D)
    solvers/maxwell|plecs/      interface probes and contract only (not live)
    optimization/               via scan, Pareto, weighted L0 selection
    experiments/                SQLite store, features, models, training, active learning
    eda/                        KiCad headless adapter (research-only boards)
    knowledge/                  Zotero read-only, OpenAlex, models, reproduction
    reporting/                  benchmark runner, figures, report support
    orchestration/, validation/ contracts/placeholders for later versions
  adapters/kicad/               bundled-python board builder
  adapters/maxwell/             UNVERIFIED scaffold (not executed)
  databases/                    knowledge JSONL, literature catalog, SQLite simulation DB
  projects/BENCHMARK-001/       project spec + operating point (JSON)
  artifacts/                    generated evidence: reports, figures, CSVs, solver files, models
  tests/                        82 unittest tests (formula -> schema -> solver -> data leakage -> rollback)
```

## BENCHMARK-001 core results (teaching assumptions)

Inputs: 400 kHz context, via-group RMS 66.64 A, `L_eff = 1.60 mm`, DC barrel-loss budget 0.25 W, copper ρ20 = 1.724e-8 Ω·m. Not manufacturer parameters.

- 0.30 mm finished hole + 25 µm plating: area **0.0255254 mm²**, single-via DC resistance **1.08065 mΩ**.
- Ideal equal sharing: minimum **20 vias**, loss 0.23995 W. Required diameter for N=20 under the budget: **0.28694 mm** (0.25 mm fails, 0.30 mm passes).
- L0 10-case table + 73-candidate Pareto screen: `artifacts/benchmark-001/`.
- L0 **81 candidates / 73 feasible / 10 Pareto points**; 3 minimized objectives (loss, footprint, via count; weights 45/35/20). L0 recommended candidate is preference-dependent; see report warning. It is not an AC/3-D-qualified design.
- N=20 real FEMM DC 2D layout scan (12 coupons, fixed 6.5 mm pad width): best 5×4 rect pitch 1.0 mm, K_geom=1.4628 vs worst 1.7727 — DC 2D only.

## Data factory result (honest summary)

- v001 (bootstrap ridge quadratic) failed the original held-out-family TEST gate: R² −0.3458, MAPE 6.27%. It remained `CANDIDATE`.
- Active-learning round 1 ran 6 new real FEMM DC coupons (TEST family excluded); v002 GPR reached TEST R²=0.9983, but **failed the new strict domain-coverage gate on VERIFY-A (0/5 in-domain)** and remains `CANDIDATE`.
- A deliberate domain-expansion batch added 10 real FEMM coupons on training-family boundaries (px=1.4 / py=1.0, no TEST-family points). v003 GPR then passed:
  - original TEST (4 points): R² **0.9986**, MAPE **0.228%**, max rel error 0.366%;
  - untouched VERIFY2 (5 new points, solved after freeze): R² **0.9941**, MAPE **0.449%**, max rel error 0.696%, **5/5 in-domain**.
- Status: `RELEASED_RESEARCH` for the **2-D DC via-array coupon only**. Not AC loss; not manufacturing release. Out-of-domain queries return fallback-to-simulation. GPR uncertainty is conservative and not a calibrated confidence interval.
- FEMM mesh convergence: 4 mesh levels; finest-pair K_geom relative change **0.0022%** (`mesh_converged=True`).

## Safety and scope

- Any 800 V+ or high-power hardware remains **NOT_RELEASED** until formal engineering review, insulation/creepage/clearance, partial discharge, thermal, fault, protection and low-energy test validation.
- A DRC pass, simulation convergence, literature reproduction or surrogate prediction is **not** hardware validation.
- Sibling projects (`100W半桥同步整流LLC`, 16.5 kW research folder, Zotero library) were read only and never modified.

## License / third-party notice

This is an internal research platform. Literature PDFs remain under their original licenses in the user's Zotero storage and are only referenced by path/hash; no copyrighted full text is copied into this repository.
