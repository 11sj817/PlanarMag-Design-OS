# Thermal-resistance examples (V0.1.6, L0)

> **Status:** Research-only L0 thermal-resistance illustrations from curated literature records and explicit synthetic parameters. Not a thermal design release, not experimentally validated, no L4 calibration; hardware remains NOT_RELEASED.

- **Module:** `src/planarmag/analytical/thermal.py` (`planarmag.analytical.thermal`, V0.1.6)
- **Companion JSON:** `artifacts/analytical/thermal_examples_v016.json`
- **Generated on:** 2026-12-28 (UTC date); all numbers below are recomputed by `tests/test_thermal.py` from the curated datasets and the module.

## 1. Scope and datasets

These examples exercise deterministic L0 1-D steady-state thermal-resistance functions in SI units. The module contains **no built-in material thermal conductivity defaults** and no manufacturing/safety rules; every `k_w_m_k` is passed by the caller from a traceable source. This is not a thermal design release and not an L4 calibration.

| dataset | path | SHA-256 | size (bytes) | records |
|---|---|---|---:|---:|
| v014 | `datasets/literature/curated_benchmark_points_v014.jsonl` | `ce8eda8aad57619e24f4236c0fe2f73ea6345cef464fdbc0f19bb72927ab38e5` | 25267 | 10 |
| v015 | `datasets/literature/curated_benchmark_points_v015.jsonl` | `03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c` | 37308 | 10 |

Thermal-topic curated records reviewed (from both files): **6** — recomputable with the L0 1-D module: **2**; not recomputable from recorded fields: **4**. Illustrative synthetic examples: **3** (explicitly not real material/benchmark data). L4 measurements calibrated: **0**.

## 2. Formulas and SI units

| quantity | formula | SI unit |
|---|---|---|
| plane wall 1-D | `R_th = L / (k * A)` | K/W |
| rectangular pillar (axial) | `R_th = L / (k * w * t)` | K/W |
| cylindrical radial shell | `R_th = ln(r2 / r1) / (2 * pi * k * L)` | K/W |
| via barrel (axial, annular cross-section) | `A = pi * b * (d + b)`; `R_th = L / (k * A)` | K/W |
| series | `R_eq = sum_i R_i` | K/W |
| parallel | `R_eq = 1 / sum_i (1 / R_i)` | K/W |
| conductance | `G = 1 / R_th` | W/K |
| temperature rise | `delta_T = P * R_th` | K (difference) |
| inverse resistance from rise | `R_th = delta_T / P` | K/W |
| inverse power from rise | `P = delta_T / R_th` | W |
| inverse conductivity | `k = L / (R_th * A)` | W/(m*K) |
| inverse area | `A = L / (k * R_th)` | m^2 |
| nodal network | `sum_j (T_i - T_j) / R_ij = P_i` (unknown nodes); fixed `T` on boundary nodes | K, W |

Unit conventions: `_m` metres, `_m2` square metres, `_w_m_k` W/(m*K), `_k_per_w` K/W, `_w_per_k` W/K, `_w` watts, `_k` kelvin (temperature or difference). Conversions used: 1 cm = 1e-2 m; 1 mm = 1e-3 m; 1 um = 1e-6 m; 1 mil = 2.54e-5 m; 1 cm^2 = 1e-4 m^2; 1 mm^2 = 1e-6 m^2; 1 W/(cm*K) = 100 W/(m*K).

## 3. Dataset inventory of thermal-topic curated records

| case_id | dataset | quantity | source value | source kind | recomputability | linked example |
|---|---|---|---|---|---|---|
| `fineline2021_single_via_thermal_resistance_193k_per_w` | curated_benchmark_points_v014.jsonl | single_thermal_via_thermal_resistance | 193 K/W | ENGINEERING_TECHNICAL_GUIDE_CALCULATION | recomputable_with_l0_1d_module | `fineline2021_via_sleeve_193k_per_w` |
| `ti2013_an2020_single_via_thermal_resistance_261k_per_w` | curated_benchmark_points_v015.jsonl | single_via_thermal_resistance_12mil_0p5oz | 261 K/W | ENGINEERING_TECHNICAL_GUIDE_CALCULATION | recomputable_with_l0_1d_module | `ti2013_single_via_261k_per_w` |
| `shen2020_optimal_via_diameter_unfilled_0p25mm` | curated_benchmark_points_v014.jsonl | optimal_via_diameter_for_minimum_via_array_thermal_resistance | 0.25 mm | PAPER_ANALYTICAL_MODEL | not_recomputable_with_l0_1d_module | — |
| `gorecki2026_thermal_model_deviation_dc_1p5k` | curated_benchmark_points_v015.jsonl | max_component_temperature_deviation_model_vs_measurement_DC | 1.5 K | PAPER_EXPERIMENT | not_recomputable_with_l0_1d_module | — |
| `ferroxcube2001_forward_pcb_temp_rise_500khz_32k` | curated_benchmark_points_v015.jsonl | PCB_temperature_rise_measured_AC_500khz | 32 K | ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT | not_recomputable_with_l0_1d_module | — |
| `pi2025_der1054q_secondary_winding_temp_800v_112c` | curated_benchmark_points_v015.jsonl | secondary_winding_temperature_measured_800VDC_60C_ambient | 112 degC | MANUFACTURER_DESIGN_REPORT_MEASUREMENT | not_recomputable_with_l0_1d_module | — |

All six records carry status `CURATED_NOT_REPRODUCED` and verification status `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET` in the source datasets; this artifact does not change dataset rows or statuses.

### 3.1 Reasons for non-recomputable records (no numbers fabricated)

- **`shen2020_optimal_via_diameter_unfilled_0p25mm`** (PAPER_ANALYTICAL_MODEL, curated_benchmark_points_v014.jsonl p.6): Record gives the reported optimum (~0.25 mm), filler conductivities and via spacing, but not the paper's Eq. (5)-(7), the normalized thermal-resistance definition, array size/diameter sweep range, copper thickness, pad/dielectric stack or boundary conditions; the optimum (and 44%/23% penalties) cannot be recomputed from recorded fields alone.
- **`gorecki2026_thermal_model_deviation_dc_1p5k`** (PAPER_EXPERIMENT, curated_benchmark_points_v015.jsonl p.8): Record gives fitted compact-model thermal resistances (Table 4) and a 1.5 K DC consistency deviation. Those resistances were fitted from measured component temperatures on the same transformer family and the full 1-D stack geometry/materials/boundary conditions are not recorded, so a blind 1-D conduction recomputation is not justified.
- **`ferroxcube2001_forward_pcb_temp_rise_500khz_32k`** (ENGINEERING_TECHNICAL_GUIDE_MEASUREMENT, curated_benchmark_points_v015.jsonl p.12): Record gives thermocouple temperature rises (32 K PCB AC at 500 kHz; 20 K DC both currents; 12.5/7.5 K single currents) and RMS currents, but not dissipated power/loss split, winding lengths/resistance, thermocouple positions or airflow/boundary conditions; 1-D conduction alone cannot recompute the observed rises.
- **`pi2025_der1054q_secondary_winding_temp_800v_112c`** (MANUFACTURER_DESIGN_REPORT_MEASUREMENT, curated_benchmark_points_v015.jsonl p.45): Record gives measured secondary winding temperature 112 degC at 60 degC ambient (52 K rise) and converter conditions, but no loss breakdown, thermal resistance, boundary conditions or full thermal stack; the rise includes system heating and cannot be recomputed from a 1-D conduction formula.

## 4. Curated recomputation 1 — Fineline single thermal via (193 K/W)

- **Case:** `fineline2021_single_via_thermal_resistance_193k_per_w`; source: Temperature Management for Printed Circuit Boards (2021), p.5, Zotero `U98NDAGF` / attachment `NT95C2VX`; DOI: none; URL: `<ZOTERO_DATA>/storage/NT95C2VX/Schweitzer_2021_Fineline_Temperature-Management-PCB.pdf`.
- **Source kind / verification:** `ENGINEERING_TECHNICAL_GUIDE_CALCULATION` / `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`; curated status `CURATED_NOT_REPRODUCED`; source value **193 K/W** (193.0 K/W).
- **Source quote:** "We note: With a PCB thickness of 1.6mm, with a via diameter of 250µm and a copper thickness of 25µm in the sleeve, a single thermal via has a thermal resistance of 193 K/W."
- **Purpose:** Recompute the Fineline worked 1-D single thermal via example from the curated record fields (d=250 um, b=25 um, l=1.6 mm, k_Cu=384 W/mK) with the L0 annular barrel function, and compare against the source's rounded 193 K/W value, its printed area A=0.021588 mm^2, and its air-column parallel path.

### Input conversions (from curated JSONL fields to SI)

| curated field | record value | unit | SI value | SI unit |
|---|---:|---|---:|---|
| `conditions.via_diameter_um` | 250 | um | 0.00025 | m |
| `conditions.copper_plating_thickness_um` | 25 | um | 2.5e-05 | m |
| `conditions.pcb_thickness_mm` | 1.6 | mm | 0.0016 | m |
| `conditions.copper_thermal_conductivity_w_mk` | 384 | W/(m*K) | 384 | W/(m*K) |
| `conditions.effective_area_mm2` | 0.021588 | mm^2 | 2.1588e-08 | m^2 |
| `conditions.via_filling (air column R_th)` | 1244712 | K/W | 1244712 | K/W |

### Recomputed results

| quantity | value | unit |
|---|---:|---|
| barrel area `A = pi*b*(d+b)` | 2.15984495e-08 | m^2 |
| axial barrel thermal resistance (exact geometry area) | 192.915083 | K/W |
| difference vs source 193 K/W | -0.0439986862 | % |
| resistance using source printed area 0.021588 mm^2 | 193.008461 | K/W |
| difference vs source 193 K/W (printed-area path) | 0.0043841922 | % |
| geometry vs printed area difference | 0.0484041756 | % |
| copper + source air-column (1,244,712 K/W) in parallel | 192.885188 | K/W |
| parallel-path change vs copper only | -0.0298948366 | K/W |

**Assessment:** Both the geometry-area path (192.915 K/W, -0.044% vs 193 K/W) and the printed-area path (193.008 K/W, +0.004% vs 193 K/W) round to 193 K/W; the 0.048% area difference comes from the source's rounded printed area. The air-column parallel path changes the result by only -0.030 K/W. This confirms arithmetic consistency of the source's own 1-D calculation, not a hardware or thermal-design validation.

**Warnings / scope limits:**
- Curated record status remains CURATED_NOT_REPRODUCED; this artifact is a transparent L0 1-D formula check and does not modify the dataset or its status.
- k_Cu = 384 W/(m*K) is the value stated in the Fineline worked example, supplied here via the curated record; it is not a built-in default or a PM-DOS material library value.
- Source is a PCB manufacturer technical guide (worked 1-D analytical calculation, not peer-reviewed, not measured, not FEA).
- 1-D axial copper sleeve only: excludes pad/plane spreading, thermal interface materials, solder/filler, convection, radiation, contact resistance and via-to-via coupling.
- The air-column resistance 1,244,712 K/W is taken from the curated record's summary of the same source page; no air thermal conductivity or geometry was assumed here.

## 5. Curated recomputation 2 — TI AN-2020 single via (261 K/W)

- **Case:** `ti2013_an2020_single_via_thermal_resistance_261k_per_w`; source: AN-2020 Thermal Design By Insight, Not Hindsight (SNVA419C) (2013), p.4, Zotero `HKFCH93L` / attachment `MQ92ENHA`; DOI: none; URL: `<ZOTERO_DATA>/storage/MQ92ENHA/TI_AN-2020_SNVA419C_Thermal-Design.pdf`.
- **Source kind / verification:** `ENGINEERING_TECHNICAL_GUIDE_CALCULATION` / `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`; curated status `CURATED_NOT_REPRODUCED`; source value **261 K/W** (261.0 K/W).
- **Source quote:** "θVIA 261 °C / W Thermal Via length = 0.165 cm (65 resistance of mils), 0.5 ounce copper typical 12 mil plating thickness = 0.00175 via. cm, drill hole radius = 6 mil (0.01524 cm), thermal conductivity of copper (λCu) = 4 W / (cm °C)"
- **Purpose:** Recompute the TI AN-2020 Table 1 / Eq. (3) worked single-via example from cm-field conversions (drill radius 0.01524 cm = 6 mil, plating 0.00175 cm, length 0.165 cm, lambda_Cu 4 W/(cm*K)) using the SI annular barrel resistance, and check the ideal equal-sharing 16-via and 40-via array examples listed in the same curated record.

### Input conversions (from curated JSONL fields to SI)

| curated field | record value | unit | SI value | SI unit |
|---|---:|---|---:|---|
| `conditions.drill_hole_radius_cm` | 0.01524 | cm | 0.0001524 | m |
| `conditions.copper_plating_thickness_cm` | 0.00175 | cm | 1.75e-05 | m |
| `conditions.via_length_cm` | 0.165 | cm | 0.00165 | m |
| `conditions.copper_thermal_conductivity_w_per_cm_k` | 4 | W/(cm*K) | 400 | W/(m*K) |
| `conditions.curator_recomputed_area_cm2` | 0.000157951 | cm^2 | 1.57951e-08 | m^2 |

Derived geometry: outer barrel radius `r = 0.01524 cm = 1.524e-4 m` (6 mil); finished-hole radius `r - t = 1.349e-4 m`; finished-hole diameter `d = 2.698e-4 m`; outer diameter `3.048e-4 m`. `A = pi*(r^2 - (r-t)^2) = pi*b*(d+b)`.

### Recomputed results

| quantity | value | unit |
|---|---:|---|
| annular copper area from Table 1 geometry | 1.57951425e-08 | m^2 |
| curator recomputed area (record, converted) | 1.57951e-08 | m^2 |
| axial barrel thermal resistance | 261.156239 | K/W |
| difference vs source rounded 261 K/W | 0.0598616764 | % |
| difference vs curator recomputed 261.16 K/W | -0.00144012279 | % |
| difference vs curator rounded area | 0.000268843414 | % |
| 16 identical vias in ideal parallel (`4x4`) | 16.3222649 | K/W |
| source recorded `4x4_12mil_0p5oz` | 16.3 | K/W |
| relative difference for 16-via scaling | 0.136594699 | % |
| 40 identical vias in ideal parallel | 6.52890597 | K/W |
| source recorded `40x_12mil_0p5oz` | 6.525 | K/W |
| relative difference for 40-via scaling | 0.0598616764 | % |

**Assessment:** The SI conversion of TI Table 1 gives area 1.579514e-8 m^2 (curator rounded 1.57951e-8 m^2) and R_th = 261.156 K/W (+0.060% vs the rounded 261 K/W source value; -0.0014% vs the curator's 261.16 K/W). Ideal N-via parallel scaling gives 16.322 K/W for 16 vias (record 16.3) and 6.529 K/W for 40 vias (record 6.525). Only the 0.5 oz 12 mil via and these ideal array scalings are recomputed; other array examples (8 mil plated-closed, 1 oz 12 mil) lack explicit geometry in the record and are not recomputed.

**Warnings / scope limits:**
- Curated record status remains CURATED_NOT_REPRODUCED; this artifact is a transparent L0 1-D formula check and does not modify the dataset or its status.
- k_Cu = 4.0 W/(cm*K) = 400 W/(m*K) is the value stated in the TI worked example, supplied via the curated record; it is not a built-in default or a PM-DOS material library value.
- Source is a TI application report worked 1-D analytical calculation (not measured, not FEA); the curated record notes a p.7 'Rules of Thumb' drill-radius typo conflicting with Table 1; this example relies on Table 1 geometry as recorded.
- Via barrel only: ignores FR4/dielectric, pad/plane spreading, thermal interface materials, convection, radiation and via-to-via coupling; array examples assume ideal equal parallel sharing.
- Source values 261 K/W, 16.3 K/W and 6.525 K/W are rounded presentations; recomputed values and differences are reported without tuning to match.

## 6. Illustrative synthetic examples (explicitly not real material/benchmark data)

> Every parameter in this section is a synthetic round number chosen to demonstrate arithmetic. These examples are **not** material properties, benchmark reproductions, component thermal resistances or validation evidence.

### 6.1 Plane wall, temperature rise and inverses (`illustrative_plane_wall_inverse_and_rise`)

- Inputs: `L = 0.001 m`, `A = 0.0001 m^2`, `k = 10 W/(m*K)`, `P = 2 W` — synthetic illustrative values.
- `R_th = L/(k*A)` = **1 K/W**; `delta_T = P*R_th` = **2 K**; `G = 1/R_th` = **1 W/K**.
- Inverse checks: recovered `k` = 10 W/(m*K); recovered `A` = 0.0001 m^2; `R_th = delta_T/P` = 1 K/W; `P = delta_T/R_th` = 2 W.
- Warning: ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: L=1 mm, A=100 mm^2, k=10 W/(m*K), P=2 W are chosen round numbers for formula checking, not measured values or properties of FR4, copper, air, ferrite or any real material.
- Warning: Plane-wall 1-D conduction only; no spreading, contact, convection, radiation, transient or temperature-dependent effects.

### 6.2 Series, parallel and 3-node 1-D network (`illustrative_series_parallel_and_1d_network`)

- Series `[2, 3, 5] K/W` → **10 K/W**; parallel `[10, 40] K/W` → **8 K/W** (synthetic resistances).
- Network: nodes 0–2; node 0 fixed at 300 K; edges `(0,1): 2 K/W`, `(0,2): 4 K/W`, `(1,2): 1 K/W`; nodal injections `[0, 3, 1] W` (node 0 injection 0).
- Solved temperatures: `T0 = 300 K`, `T1 = 305.428571 K`, `T2 = 305.142857 K` (rises above 300 K boundary: 5.42857143 K and 5.14285714 K).
- Branch flows (positive a→b for edges in listed order): `-2.71428571, -1.28571429, 0.285714286` W; boundary heat out = 4 W = total injection 4 W; energy residual = 2.84e-14 W.
- Warning: ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: resistance values (2, 3, 5, 10, 40, 2, 4, 1 K/W), power injections (3 W, 1 W) and the fixed 300 K boundary are synthetic numbers for arithmetic checking, not a real stack, material set or measured boundary temperature.
- Warning: The parallel example [10, 40] K/W is a pure harmonic-sum illustration; it does not claim any specific copper/dielectric material pair.
- Warning: Network solver assumptions: steady-state, constant linear R [K/W], pure nodal conduction, ideal fixed-temperature boundary that absorbs 4.0 W, no convection/radiation nonlinearities, no temperature-dependent properties, no thermal capacitance.

### 6.3 Rectangular pillar and cylindrical radial shell (`illustrative_rectangular_pillar_and_radial_cylinder`)

- Rectangular pillar (synthetic): `L = 0.01 m`, `w = 0.002 m`, `t = 0.001 m`, `k = 20 W/(m*K)`, `P = 0.1 W` → `A = 2e-06 m^2`, `R_th = 250 K/W`, `delta_T = 25 K`.
- Cylindrical radial shell (synthetic): `r1 = 0.005 m`, `r2 = 0.006 m`, `L = 0.1 m`, `k = 0.3 W/(m*K)` → `r2/r1 = 1.2`, `R_th = ln(r2/r1)/(2*pi*k*L) = 0.9672459 K/W`, `G = 1.03386326 W/K`.
- Warning: ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: pillar L=10 mm, w=2 mm, t=1 mm, k=20 W/(m*K), P=0.1 W; radial shell r1=5 mm, r2=6 mm, L=0.1 m, k=0.3 W/(m*K) are synthetic round numbers, not real material properties or a real via/insulation geometry.
- Warning: The rectangular pillar is 1-D axial conduction with isothermal end faces and adiabatic sides; the cylindrical shell is 1-D radial conduction with no end effects or axial conduction and is a different geometry from axial via-barrel conduction.

## 7. Warnings and limitations

- Research-only L0 analytical thermal-resistance building blocks and worked examples; not a thermal design release, not thermally qualified, not experimentally validated and not an L4 calibration. All hardware and designs remain NOT_RELEASED.
- Steady-state 1-D conduction only. Excluded everywhere unless explicitly noted: convection, radiation, contact/interface thermal resistance, pad/copper-plane/core spreading and constriction resistance, transient heat capacity/thermal diffusion, temperature-dependent conductivity k(T) and heat-source coupling, material anisotropy (e.g. FR4 glass/epoxy, laminated copper), planar ferrite-core shape corrections, and via-to-via/component-to-component thermal coupling.
- No thermal conductivity (or filler/air/convection) defaults are built into planarmag.analytical.thermal. Every k used in the curated examples comes from the cited curated record's stated 1-D worked calculation and is not a PM-DOS material library entry or design rule; synthetic illustrative values are not material values.
- Curated literature records are CURATED_NOT_REPRODUCED research references. Recomputation here checks the source's own 1-D arithmetic against curated fields; it is not a validation of the source result, not a measurement reproduction (L4 is empty) and it does not promote or modify any dataset row.
- Fineline example: k_Cu = 384 W/(m*K) and air-column R_th = 1,244,712 K/W are taken from the curated record text; the source is a vendor technical guide worked calculation (not peer-reviewed, not measured, not FEA); excludes pads/planes, interfaces, filler, convection and radiation. Exact-area result 192.915 K/W vs source 193 K/W (-0.044%); printed-area result 193.008 K/W (+0.004%).
- TI example: k_Cu = 4.0 W/(cm*K) = 400 W/(m*K) and cm/mil geometry are taken from the curated record; the source is a vendor application-report worked calculation (not measured, not FEA); the curated record notes a p.7 drill-radius typo conflicting with Table 1, and this artifact uses Table 1 geometry. Recomputes only the 0.5 oz 12 mil single via and ideal equal-sharing 16x/40x scalings; other array examples (8 mil plated-closed, 1 oz 12 mil) lack explicit geometry and are not recomputed.
- The other four thermal-topic curated records (Shen 2020 via-array thermal optimum, Gorecki 2026 fitted compact thermal model, Ferroxcube 2001 PCB temperature rise, PI 2025 winding temperature) cannot be recomputed from recorded fields with this 1-D conduction module; they are marked not_recomputable_with_l0_1d_module and no substitute numbers are generated. Gorecki Table 4 resistances are fitted compact-model parameters, not blind 1-D predictions.
- The optional nodal solver (solve_thermal_network_1d) models only a caller-defined linear resistive network with constant R_ij and ideal fixed-temperature boundary nodes; it has no nonlinear convection/radiation links, no temperature-dependent resistance, no transient terms and rejects floating/singular networks. It is not a PCB/transformer thermal FEA replacement.
- Illustrative examples use explicitly synthetic round parameters and exist only to demonstrate formula behaviour; they must not be cited as material properties, benchmark reproductions, component thermal resistances or validation evidence.

## 8. Provenance of curated records

### fineline2021_via_sleeve_193k_per_w

- Title: Temperature Management for Printed Circuit Boards
- Source kind: `ENGINEERING_TECHNICAL_GUIDE_CALCULATION`; verification: `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`; year: 2021; page: 5; Zotero key: `U98NDAGF`; attachment key: `NT95C2VX`; DOI: none
- Source URL: `<ZOTERO_DATA>/storage/NT95C2VX/Schweitzer_2021_Fineline_Temperature-Management-PCB.pdf`
- Dataset path: `datasets/literature/curated_benchmark_points_v014.jsonl`; case_id: `fineline2021_single_via_thermal_resistance_193k_per_w`; curated status: `CURATED_NOT_REPRODUCED`
- Scope limits (verbatim from curated record): 1-D ideal copper-sleeve conduction only; excludes pad/plane spreading, thermal interface, convection and radiation; vendor technical guide (not peer-reviewed, not a measurement); use only as an analytical sanity check.

### ti2013_single_via_261k_per_w

- Title: AN-2020 Thermal Design By Insight, Not Hindsight (SNVA419C)
- Source kind: `ENGINEERING_TECHNICAL_GUIDE_CALCULATION`; verification: `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`; year: 2013; page: 4; Zotero key: `HKFCH93L`; attachment key: `MQ92ENHA`; DOI: none
- Source URL: `<ZOTERO_DATA>/storage/MQ92ENHA/TI_AN-2020_SNVA419C_Thermal-Design.pdf`
- Dataset path: `datasets/literature/curated_benchmark_points_v015.jsonl`; case_id: `ti2013_an2020_single_via_thermal_resistance_261k_per_w`; curated status: `CURATED_NOT_REPRODUCED`
- Scope limits (verbatim from curated record): Worked 1-D analytical calculation (copper barrel only), not measured and not FEA; ignores FR4, pad/plane spreading, thermal interface, convection/radiation and via-to-via coupling; array examples assume equal parallel sharing; p.7 'Rules of Thumb' has a radius value inconsistent with Table 1 (typo); use Table 1 geometry and recomputation; not a board-level thermal validation.

## 9. Reproduction

```powershell
python -m unittest tests.test_thermal -v
```

`tests/test_thermal.py` reads the curated JSONL files and this JSON artifact read-only, recomputes every stored number through `planarmag.analytical.thermal`, verifies dataset hashes and source-field conversions, and never writes the main artifacts or datasets. All hardware remains **NOT_RELEASED**.
