# Transient first-order lumped thermal & via-array examples (V0.1.7, L0)

> **Status:** Research-only L0 first-order lumped transient thermal and steady-state via-array combination illustrations from explicit synthetic parameters and read-only curated literature resistances. Not a thermal design release, not experimentally validated, not FEA, no L4 calibration; hardware remains NOT_RELEASED.

- **Module:** `src/planarmag/analytical/thermal_dynamic.py` (`planarmag.analytical.thermal_dynamic`, V0.1.7), layered on the V0.1.6 steady-state module `planarmag.analytical.thermal`.
- **Companion JSON:** `artifacts/analytical/thermal_dynamic_examples_v017.json`
- **Generated on:** 2026-12-29 (UTC date); every number below is recomputed by `tests/test_thermal_dynamic_v017.py` from the curated datasets and the module.

## 1. Scope and datasets

These examples exercise deterministic L0 SI-unit functions for a single-node first-order lumped thermal model and for steady-state via-array / multi-path resistance combinations. The module contains **no built-in material, geometry, heat-capacity or via-count defaults**; every `r_th_k_per_w`, `c_th_j_per_k` and `single_via_r_th` is supplied by the caller. Transient results are analytical arithmetic only: **not measured data, not FEA, not an L4 calibration and not suitable for thermal sign-off, safety or design release**.

| dataset | path | SHA-256 | size (bytes) | records |
|---|---|---|---:|---:|
| v014 | `datasets/literature/curated_benchmark_points_v014.jsonl` | `ce8eda8aad57619e24f4236c0fe2f73ea6345cef464fdbc0f19bb72927ab38e5` | 25267 | 10 |
| v015 | `datasets/literature/curated_benchmark_points_v015.jsonl` | `03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c` | 37308 | 10 |

The two curated datasets are read only. Curated steady-state combination examples: **2**; illustrative synthetic examples: **4**; heat capacities fabricated for curated records: **0**; L4 measurements calibrated: **0**.

## 2. Formulas and SI units

| quantity | formula | SI unit |
|---|---|---|
| first-order lumped ODE | `C_th * dT/dt = P(t) - (T - T_amb) / R_th`; `delta_T(t) = T(t) - T_amb` | K, W, J/K, K/W |
| thermal time constant | `tau = R_th * C_th` | s |
| steady-state rise | `delta_T_inf = P * R_th` | K |
| step response (rise) | `delta_T(t) = P * R_th * (1 - exp(-t / tau)) = P * R_th * (-expm1(-t / tau))` | K |
| step response (absolute) | `T(t) = T_amb + delta_T(t)` | K |
| time to rise fraction `f` | `t(f) = -tau * ln(1 - f)`, `0 < f < 1` | s |
| half-life | `t_half = tau * ln(2)` (time to 50 % of final rise) | s |
| time to target rise | `t = -tau * ln(1 - target_rise_k / (P * R_th))`, `0 < target_rise_k < P * R_th` | s |
| pulse energy | `E_pulse = P * t_on` | J |
| single pulse response | `t <= t_on`: `P*R_th*(1-exp(-t/tau))`; `t > t_on`: `P*R_th*(1-exp(-t_on/tau))*exp(-(t-t_on)/tau)` | K |
| piecewise-constant recursion | `delta_T_k = delta_T_{k-1} + (P_k*R_th - delta_T_{k-1}) * (1 - exp(-dt_k/tau))` | K |
| via array (+ extra parallel paths) | `1/R_eq = n_vias/R_single + sum_i (1/R_extra_i)` | K/W |
| series of parallel groups | `R_total = sum_g (1 / sum_{i in g} (1/R_{g,i}))` | K/W |
| parallel / series | `R_eq = 1/sum_i(1/R_i)`; `R_eq = sum_i R_i` | K/W |

Unit conventions: `_j_per_k` J/K, `_k_per_w` K/W, `_w` W, `_j` J, `_s` s, `_k` K (temperature or difference; 1 K = 1 degC difference). The piecewise recursion uses `1 - exp(-x) = -expm1(-x)`; it is exact for constant power on each segment and unconditionally stable for any `dt_k > 0` (no CFL-like step limit; `dt_k/tau -> infinity` gives the segment steady state).

## 3. Curated steady-state combination sanity (read-only, no fabricated heat capacity)

Both curated records below are vendor 1-D worked calculations with status `CURATED_NOT_REPRODUCED`; neither records a thermal capacitance, power history or ambient condition. Only the recorded single-via resistance is combined in ideal equal parallel sharing (`R_single / N`) via `via_array_thermal_resistance`; **no heat capacity is fabricated for these curated records and no transient is computed for them**.

### 3.1 Fineline 193 K/W (v014) — 16 and 40 identical vias in parallel

- **Case:** `fineline2021_single_via_thermal_resistance_193k_per_w`; source: Temperature Management for Printed Circuit Boards (2021), p.5, Zotero `U98NDAGF` / attachment `NT95C2VX`; DOI: none; URL: `<ZOTERO_DATA>/storage/NT95C2VX/Schweitzer_2021_Fineline_Temperature-Management-PCB.pdf`.
- **Source kind / verification / status:** `ENGINEERING_TECHNICAL_GUIDE_CALCULATION` / `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET` / `CURATED_NOT_REPRODUCED`; recorded single-via value **193 K/W** (`value_si` = 193.0 K/W).
- **Source quote:** "We note: With a PCB thickness of 1.6mm, with a via diameter of 250µm and a copper thickness of 25µm in the sleeve, a single thermal via has a thermal resistance of 193 K/W."
- **Inputs (SI):** `single_via_thermal_resistance_k_per_w = 193.0` (rounded recorded value used directly), `parallel_extra_paths_k_per_w = null`, `thermal_capacitance_j_per_k = null` (not recorded).

| quantity | value | unit |
|---|---:|---|
| 16-via array, `via_array_thermal_resistance(16, 193.0)` | 12.0625 | K/W |
| 40-via array, `via_array_thermal_resistance(40, 193.0)` | 4.8250 | K/W |
| 16-via array conductance | 0.082901554 | W/K |
| 40-via array conductance | 0.207253886 | W/K |
| transient computed | false (no recorded `C_th`) | — |

**Assessment:** ideal equal parallel scaling of the recorded 193 K/W gives 12.0625 K/W (16 vias) and 4.825 K/W (40 vias); v014 lists no array measurement and no heat capacity, so this is only a harmonic-sum sanity check.

**Warnings / scope limits:**
- Curated record status remains CURATED_NOT_REPRODUCED; this artifact is a read-only steady-state parallel-combination sanity check and does not modify v014 or its status.
- The 193 K/W input is the rounded source-recorded single-via value (value_si = 193.0 K/W); the V0.1.6 exact-geometry recomputation (192.915 K/W) is not re-run here and no array measurement exists in the record, so only ideal equal-parallel scaling is shown.
- The v014 record contains no thermal capacitance (C_th), power, ambient temperature or time-series data. No heat capacity is fabricated for this curated record; only steady-state resistance combination is computed and no transient response is reported.
- Ideal equal parallel sharing (R_single / N) assumes identical vias at the same isothermal end temperatures, with no via-to-via thermal coupling, mutual heating, pad/plane spreading, air/FR4 path, contact resistance, convection or radiation; the source is a vendor 1-D worked calculation, not measured and not FEA, and this is not a board-level thermal validation, design rule or thermal sign-off.

### 3.2 TI AN-2020 261 K/W (v015) — 16 and 40 identical vias in parallel

- **Case:** `ti2013_an2020_single_via_thermal_resistance_261k_per_w`; source: AN-2020 Thermal Design By Insight, Not Hindsight (SNVA419C) (2013), p.4, Zotero `HKFCH93L` / attachment `MQ92ENHA`; DOI: none; URL: `<ZOTERO_DATA>/storage/MQ92ENHA/TI_AN-2020_SNVA419C_Thermal-Design.pdf`.
- **Source kind / verification / status:** `ENGINEERING_TECHNICAL_GUIDE_CALCULATION` / `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET` / `CURATED_NOT_REPRODUCED`; recorded single-via value **261 K/W** (`value_si` = 261.0 K/W).
- **Source quote:** "θVIA 261 °C / W Thermal Via length = 0.165 cm (65 resistance of mils), 0.5 ounce copper typical 12 mil plating thickness = 0.00175 via. cm, drill hole radius = 6 mil (0.01524 cm), thermal conductivity of copper (λCu) = 4 W / (cm °C)"
- **Inputs (SI):** `single_via_thermal_resistance_k_per_w = 261.0` (rounded recorded value used directly), `parallel_extra_paths_k_per_w = null`, `thermal_capacitance_j_per_k = null` (not recorded).

| quantity | value | unit |
|---|---:|---|
| 16-via array, `via_array_thermal_resistance(16, 261.0)` | 16.3125 | K/W |
| 40-via array, `via_array_thermal_resistance(40, 261.0)` | 6.5250 | K/W |
| 16-via array conductance | 0.061302682 | W/K |
| 40-via array conductance | 0.153256705 | W/K |
| recorded `4x4_12mil_0p5oz` (16 vias) | 16.3 | K/W |
| difference of computed 16-via value vs recorded 16.3 K/W | 0.0767 % | % |
| recorded `40x_12mil_0p5oz` (40 vias) | 6.525 | K/W |
| difference of computed 40-via value vs recorded 6.525 K/W | 0.0000 % | % |
| transient computed | false (no recorded `C_th`) | — |

**Assessment:** 261/16 = 16.3125 K/W (+0.0767 % vs the recorded 16.3 K/W) and 261/40 = 6.525 K/W (0.0 % vs the recorded 6.525 K/W). These are harmonic-sum sanity checks against rounded recorded array values; no transient is reported because no heat capacity is recorded.

**Warnings / scope limits:**
- Curated record status remains CURATED_NOT_REPRODUCED; this artifact is a read-only steady-state parallel-combination sanity check and does not modify v015 or its status.
- The 261 K/W input is the rounded source-recorded single-via value (value_si = 261.0 K/W); the V0.1.6 exact-geometry recomputation (261.156 K/W) is not re-run here. Comparisons use only the 4x4 (16-via) and 40-via 12 mil 0.5 oz array examples recorded in the same curated row; other array rows lack explicit geometry and are not combined.
- Recorded array values 16.3 K/W and 6.525 K/W are rounded presentations; recomputed 16.3125 K/W (+0.0767%) and 6.525 K/W (0.0%) are reported without tuning to match.
- The v015 record contains no thermal capacitance (C_th), power, ambient temperature or time-series data. No heat capacity is fabricated for this curated record; only steady-state resistance combination is computed and no transient response is reported.
- Ideal equal parallel sharing (R_single / N) assumes identical vias at the same isothermal end temperatures, with no via-to-via thermal coupling, mutual heating, pad/plane spreading, air/FR4 path, contact resistance, convection or radiation; the source is a vendor 1-D worked calculation, not measured and not FEA, and this is not a board-level thermal validation, design rule or thermal sign-off.

## 4. Illustrative synthetic examples (explicitly not real material/benchmark data)

> Every parameter in this section is either a synthetic round number or (in §4.4 only) a recorded resistance paired with an explicitly synthetic heat capacity. None of the transient numbers are material properties, benchmark reproductions, component thermal parameters or validation evidence.

### 4.1 First-order step response and characteristic times (`illustrative_first_order_step_and_characteristic_times`)

- Inputs (synthetic): `P = 4 W`, `R_th = 2.5 K/W`, `C_th = 8 J/K`, `T_amb = 300 K`, query times `0, 2.5, 5, 10, 20, 40 s`, target fraction `0.5` and `0.9`, target rise `5 K`.
- `tau = R_th*C_th` = **20.0 s**; steady-state rise `P*R_th` = **10.0 K** (`T_inf` = 310.0 K).
- Half-life `tau*ln(2)` = **13.862943611 s**; `time_to_temperature_rise_fraction_s(0.5)` = 13.862943611 s; `time_to_temperature_rise_fraction_s(0.9)` = 46.051701860 s; `time_to_temperature_rise_k(5 K)` = 13.862943611 s (equals half-life since 5 K is half of 10 K).
- Rise at `t = tau`: 6.321205588 K (fraction 0.632120559 of steady state = 1 - e^-1).

| t (s) | delta_T(t) (K) | T(t) (K) |
|---:|---:|---:|
| 0 | 0.000000000 | 300.000000000 |
| 2.5 | 1.175030974 | 301.175030974 |
| 5 | 2.211992169 | 302.211992169 |
| 10 | 3.934693403 | 303.934693403 |
| 20 | 6.321205588 | 306.321205588 |
| 40 | 8.646647168 | 308.646647168 |

**Warnings:**
- ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: P=4 W, R_th=2.5 K/W, C_th=8 J/K, T_amb=300 K, times up to 40 s, target fractions 0.5/0.9 and target rise 5 K are synthetic round numbers for arithmetic checking, not measured values, material properties or any real via/board/transformer.
- Single-node first-order lumped model with constant R_th and C_th and an isothermal node: no spatial gradients, multi-node non-uniform heating, temperature-dependent properties or losses, nonlinear convection/radiation, contact resistance, spreading, thermal coupling or self-heating feedback.
- Analytical L0 arithmetic only: not measured, not FEA, not an L4 calibration and not suitable for safety, thermal sign-off or design release; hardware remains NOT_RELEASED.

### 4.2 Single rectangular pulse and three-pulse train (`illustrative_single_pulse_and_three_pulse_train`)

- Inputs (synthetic): `R_th = 2.5 K/W`, `C_th = 8 J/K`, `tau = 20 s`; single pulse `P_on = 4 W` for `t_on = 10 s` then off; train = three cycles of 10 s on (4 W) + 10 s off (0 W); single-pulse query times `0, 5, 10, 15, 30, 100 s`; train interior query `t = 55 s`.
- Single pulse: energy `E = P*t_on` = **40.0 J**; peak rise at `t_on` = **3.934693403 K** (steady rise if the pulse never ended would be 10.0 K).
- Energy partition at pulse end: stored `C_th*delta_T(t_on)` = 31.477547223 J (78.693868057 % of pulse energy); conducted through `R_th` during the pulse = 8.522452777 J; sum = 40.000000000 J.

| single-pulse t (s) | delta_T(t) (K) |
|---:|---:|
| 0 | 0.000000000 |
| 5 | 2.211992169 |
| 10 | 3.934693403 |
| 15 | 3.064342303 |
| 30 | 1.447492810 |
| 100 | 0.043710495 |

- Three-pulse train (`simulate_piecewise_constant_power`, exact exponential recursion): peak rise **5.914689059 K at t = 50 s**; final boundary rise at `t = 60 s` = 3.587440257 K (residual thermal memory, last-segment asymptote `P_last*R_th` = 0.0 K); total input energy = 120.0 J (= 3 x 40 J); query at `t = 55 s` = 4.606364471 K.

| train boundary t (s) | power in following segment (W) | delta_T(t) (K) |
|---:|---:|---:|
| 0 | 4 | 0.000000000 |
| 10 | 0 | 3.934693403 |
| 20 | 4 | 2.386512185 |
| 30 | 0 | 5.382186213 |
| 40 | 4 | 3.264460955 |
| 50 | 0 | 5.914689059 |
| 60 | — | 3.587440257 |

**Warnings:**
- ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: R_th=2.5 K/W, C_th=8 J/K, P_on=4 W, t_on=10 s, 10 s off intervals (3 cycles), query times 0-100 s and 55 s are synthetic round numbers for arithmetic checking, not measured values, material properties or any real component/board/transformer.
- Single pulse and pulse train both start from zero temperature rise; the exponential tail after turn-off is the thermal memory of the single lumped capacitance (no active cooling, negative power, temperature-dependent loss, convection/radiation or multi-node spatial gradients).
- Finite-time residuals (0.0437105 K at 100 s after one pulse; 3.58744026 K at 60 s after three pulses) are analytical tails, not error bounds or measured values; the third pulse peak exceeds the first because residual heat is still present (thermal memory).
- Energy partition uses the single-node energy balance: pulse energy P*t_on = C_th*delta_T(t_on) + heat conducted through R_th during the pulse; it is not a measured calorimetric result.
- Analytical L0 arithmetic only: not measured, not FEA, not an L4 calibration and not suitable for safety, thermal sign-off or design release; hardware remains NOT_RELEASED.

### 4.3 Via array, extra parallel paths and series-parallel combination (`illustrative_via_array_parallel_paths_and_series_parallel`)

- Inputs (synthetic): `n_vias = 16`, `single_via_r_th = 12 K/W`, `parallel_extra_paths = [100, 240] K/W`, series-parallel groups `[[8, 24], [1.5]] K/W`.
- Array only: `via_array_thermal_resistance(16, 12.0)` = **0.75 K/W** (`R/N = 12/16`; conductance 1.333333333 W/K).
- Array + two parallel extra paths: **0.742115028 K/W** (`1/(16/12 + 1/100 + 1/240)`, conductance 1.347500000 W/K); change vs array only = -0.007884972 K/W (-1.0513 %).
- Series of parallel groups: `parallel([8, 24]) = 6 K/W`, `parallel([1.5]) = 1.5 K/W`, total **7.5 K/W** (`series_parallel_thermal_resistance([[8, 24], [1.5]])`).
- Consistency checks against `planarmag.analytical.thermal`: array-only equals `thermal_resistance_parallel([12.0]*16)`; array-with-extras equals `thermal_resistance_parallel([12.0]*16 + [100.0, 240.0])`; series-parallel equals `thermal_resistance_series([thermal_resistance_parallel([8.0, 24.0]), thermal_resistance_parallel([1.5])])`.

**Warnings:**
- ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: 16 identical 12 K/W branches, extra parallel paths 100 K/W and 240 K/W, and series-parallel groups [[8, 24], [1.5]] K/W are round synthetic resistances for harmonic-sum arithmetic; they are NOT copper/air/FR4 material values, NOT the Fineline/TI recorded values and NOT a real via layout.
- Ideal equal parallel branches share isothermal end temperatures; excluded are via-to-via thermal coupling, mutual heating, spreading/constriction resistance, contact/interface resistance, temperature-dependent properties and any transient term.
- Series-parallel builder is steady-state linear resistance algebra only (reusing thermal_resistance_parallel and thermal_resistance_series); no material, geometry, convection or radiation defaults are built in.

### 4.4 Recorded via resistance with explicitly synthetic heat capacity (`illustrative_recorded_via_resistance_with_synthetic_heat_capacity`)

> The records provide **only** the single-via resistances 193 K/W (v014) and 261 K/W (v015). Neither record contains a heat capacity. The `C_th = 0.05 J/K`, `P = 0.1 W`, `T_amb = 300 K` and `t = 60 s` below are synthetic numbers inserted only to demonstrate the transient API; the resulting `tau` and temperature rises are **not** properties of the Fineline or TI vias/boards.

| recorded R_th (K/W) | source case (status) | synthetic C_th (J/K) | tau = R*C_th (s) | steady rise P*R (K) | rise at t = tau (K) | half-life (s) | rise at 60 s (K) | T(60 s) (K) |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 193 | `fineline2021_single_via_thermal_resistance_193k_per_w` (CURATED_NOT_REPRODUCED) | 0.05 | 9.6500 | 19.3000 | 12.199926785 | 6.688870292 | 19.261515953 | 319.261515953 |
| 261 | `ti2013_an2020_single_via_thermal_resistance_261k_per_w` (CURATED_NOT_REPRODUCED) | 0.05 | 13.0500 | 26.1000 | 16.498346585 | 9.045570706 | 25.837043283 | 325.837043283 |

**Warnings:**
- ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: C_th=0.05 J/K, P=0.1 W, T_amb=300 K and query time 60 s (and every derived tau, half-life, rise and temperature) are synthetic illustrative numbers; they are NOT recorded, measured or material data for the Fineline/TI vias or boards.
- Only the single-via resistance values 193 K/W (v014) and 261 K/W (v015) are taken from the curated records (curated status unchanged, both vendor 1-D worked calculations); neither record contains a thermal capacitance. The C_th=0.05 J/K used here is synthetic and inserted purely to demonstrate the transient API; it must not be attributed to either source, stored as a material/component parameter or used in design decisions.
- Single-node constant-property first-order model: no spatial gradients, heat-capacity distribution, temperature-dependent properties or losses, convection/radiation, contact resistance, spreading or thermal coupling; this example is not a transient benchmark, not FEA and not an L4 calibration.
- Analytical L0 arithmetic only; not suitable for safety, thermal sign-off or design release; hardware remains NOT_RELEASED.

## 5. Warnings and limitations

- Research-only L0 analytical first-order lumped thermal building blocks, steady-state via-array/series-parallel resistance combinations and worked examples; not a thermal design release, not thermally qualified, not experimentally validated, not FEA and not an L4 calibration. All hardware and designs remain NOT_RELEASED.
- The transient model is a single-node first-order linear lumped model with constant thermal capacitance C_th and constant thermal resistance R_th (isothermal node): no spatial temperature gradients, no multi-node non-uniform heating, no heat-capacity distribution, no temperature-dependent properties or losses, no nonlinear convection or radiation, no contact/interface thermal resistance, no spreading/constriction resistance, no thermal coupling between vias/components and no self-heating feedback of the power source.
- Piecewise-constant power histories use the exact exponential recursion per segment, unconditionally stable for any positive duration and exact only when power is constant within each segment; arbitrary waveforms require a caller-defined piecewise-constant approximation and are not validated here. Negative power / active cooling, non-zero ambient drift and extrapolation beyond the defined power history are not supported (initial rise >= 0 is supported as residual thermal memory).
- No thermal capacitance, thermal resistance, material, geometry, power, ambient-temperature or time defaults are built into planarmag.analytical.thermal_dynamic; every parameter must be supplied explicitly by the caller, and synthetic illustrative values are not material, component or benchmark data.
- Curated steady-state combination sanity uses only the rounded recorded single-via resistances 193 K/W (v014 Fineline) and 261 K/W (v015 TI), status CURATED_NOT_REPRODUCED, read-only; it assumes ideal equal parallel sharing (R_single / N) at isothermal end temperatures and excludes via-to-via coupling, mutual heating, pad/plane spreading, air/FR4 or interface paths, contact resistance, convection and radiation. Comparisons are limited to the 16-via (16.3 K/W) and 40-via (6.525 K/W) TI recorded array values; they are not measured or FEA validation and do not promote or modify any dataset row.
- Neither curated record contains a thermal capacitance, power history or ambient condition: no C_th is fabricated for the curated steady-state examples and no transient is computed there. The illustrative example that pairs 193 K/W and 261 K/W with C_th = 0.05 J/K, P = 0.1 W, ambient 300 K and 60 s is explicitly synthetic; its tau and temperature-rise values are arithmetic demonstrations only and must not be attributed to the Fineline/TI sources or used for any design decision.
- Via-array and series-parallel helpers are steady-state linear resistance combinations only (thermal_resistance_parallel and thermal_resistance_series); they contain no spreading, constriction, contact, temperature-dependent, coupling or transient physics. Copper/air or copper/FR4 parallel paths must be supplied as explicit caller resistances; illustrative extra paths are not material values.
- Transient results are analytical L0 arithmetic, not measured data and not FEA; they must not be used for safety, insulation coordination, thermal sign-off, design release or L4 calibration. No L4 measurements exist in these examples.
- Illustrative examples (step response/characteristic times, single pulse and three-pulse train, via-array/parallel-path/series-parallel combination, recorded resistance with synthetic heat capacity) use explicitly synthetic round parameters and exist only to demonstrate formula behaviour; they are not material properties, benchmark reproductions, component thermal parameters or validation evidence.

## 6. Provenance of curated records used in section 3

### fineline2021_recorded_193k_per_w_array_16_and_40_steady_state

- Title: Temperature Management for Printed Circuit Boards
- Source kind: `ENGINEERING_TECHNICAL_GUIDE_CALCULATION`; verification: `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`; year: 2021; page: 5; Zotero key: `U98NDAGF`; attachment key: `NT95C2VX`; DOI: none
- Source URL: `<ZOTERO_DATA>/storage/NT95C2VX/Schweitzer_2021_Fineline_Temperature-Management-PCB.pdf`
- Dataset path: `datasets/literature/curated_benchmark_points_v014.jsonl`; case_id: `fineline2021_single_via_thermal_resistance_193k_per_w`; curated status: `CURATED_NOT_REPRODUCED`
- Scope limits (verbatim from curated record): 1-D ideal copper-sleeve conduction only; excludes pad/plane spreading, thermal interface, convection and radiation; vendor technical guide (not peer-reviewed, not a measurement); use only as an analytical sanity check.

### ti2013_recorded_261k_per_w_array_16_and_40_steady_state

- Title: AN-2020 Thermal Design By Insight, Not Hindsight (SNVA419C)
- Source kind: `ENGINEERING_TECHNICAL_GUIDE_CALCULATION`; verification: `CURATED_FROM_SOURCE_PAGE_AND_SNIPPET`; year: 2013; page: 4; Zotero key: `HKFCH93L`; attachment key: `MQ92ENHA`; DOI: none
- Source URL: `<ZOTERO_DATA>/storage/MQ92ENHA/TI_AN-2020_SNVA419C_Thermal-Design.pdf`
- Dataset path: `datasets/literature/curated_benchmark_points_v015.jsonl`; case_id: `ti2013_an2020_single_via_thermal_resistance_261k_per_w`; curated status: `CURATED_NOT_REPRODUCED`
- Scope limits (verbatim from curated record): Worked 1-D analytical calculation (copper barrel only), not measured and not FEA; ignores FR4, pad/plane spreading, thermal interface, convection/radiation and via-to-via coupling; array examples assume equal parallel sharing; p.7 'Rules of Thumb' has a radius value inconsistent with Table 1 (typo); use Table 1 geometry and recomputation; not a board-level thermal validation.

## 7. Reproduction

```powershell
python -m unittest tests.test_thermal_dynamic_v017 -v
python -m unittest tests.test_thermal -v
```

`tests/test_thermal_dynamic_v017.py` reads the curated JSONL files and this JSON/MD artifact read-only, recomputes every stored number through `planarmag.analytical.thermal_dynamic` (and `planarmag.analytical.thermal` for consistency), verifies dataset hashes and provenance fields, checks there are no absolute host paths, and never writes the main artifacts or datasets. All hardware remains **NOT_RELEASED**.
