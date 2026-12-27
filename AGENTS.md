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
- FEMM current-flow coupon assumptions: 2-D planar, 0 Hz, inlet prescribed total current, via hole walls as individual fixed-0 V electrodes, barrel R added analytically. FEMM material conductivity must be supplied in S/m (58e6 for copper), not 58.
- The 66.64 A benchmark value is a via-group RMS teaching assumption, never DC output current and never a manufacturer parameter.
- Literature evidence must distinguish manufacturer-confirmed, paper experiment, paper simulation, theory, engineering assumption, digitized/estimated data and pending validation. A paper's specific result is not a universal design rule.
- Zotero must be opened read-only (`mode=ro&immutable=1`). Full texts are referenced by path/hash, not copied.

## 4. Solver and model lifecycle rules

- Any external solver call must save: solver + version, geometry/material/operating-point version/hash, settings, mesh/mesh settings, convergence/status, raw outputs, timestamps. Failed calls are recorded as failed runs, not silently dropped.
- Only call a solver “verified” when a real run completes and post-checks (e.g. KCL/current balance) pass. FEMM/pyfemm currently requires ASCII staging paths; keep the existing staging + copy design.
- Model statuses: `CANDIDATE` -> `RELEASED_RESEARCH` only when the research gate passes BOTH the held-out TEST family and the untouched verification split (default `VERIFY2`), with **100% applicability-domain coverage** on both splits. Never promote to manufacturing release from this repo. Keep prior versions; use `rollback_model` + tests.
- Deliberate domain expansion (see `domain_expansion_designs()` in `experiments/factory.py`) is allowed only on training-family boundaries and must never include TEST-family / held-out-family points. `LAYOUT_SCAN` samples are for engineering studies only and must never enter model training/evaluation splits.
- `applicability_domain` uses a magnitude-based scale floor for features that were constant in training; never fall back to `std=1.0` for zero-variance features (that caused false in-domain extrapolation).
- No data leakage: group split by geometry family; TEST/VERIFY families never enter training/candidate pool. Frozen model evaluation must not refit.
- Out-of-domain queries must return fallback-to-real-simulation. Do not use the surrogate for AC loss, thermal or manufacturing decisions.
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
python scripts/export_schemas.py
python -m unittest discover -s tests -v
python scripts/build_report.py
python scripts/run_all_checks.py
```

Keep `artifacts/test_log.txt`, `artifacts/validation/V0_1_validation.*` and `artifacts/DELIVERY_MANIFEST.json` regenerated after material changes. If adding a dependency, update `pyproject.toml` and report the actual installed version.
