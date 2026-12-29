# LLC FHA -> planar transformer loss -> lumped thermal illustrative examples (V0.1.7)

> **Status (RESEARCH_ONLY_NOT_RELEASED / hardware NOT_RELEASED):** Research-only illustrative V0.1.7 L0/L1 pipeline: ideal LLC FHA operating point (planarmag.analytical.llc) -> planar-transformer loss budget (loss_budget: Dowell-type 1-D copper foil, classical sinusoidal Steinmetz core loss from the v013 dataset, lumped DC via/copper-bar I^2R) -> steady-state 1-D lumped thermal network (thermal). It is an ideal analytical + assumption example, NOT a PLECS waveform reproduction, NOT a converged simulation or experimental validation and NOT a design release; hardware remains NOT_RELEASED. LLC16K values come only from static text parsing of artifacts/plecs_llc16k_structure.json (simulation_executed=false).

## PLECS relationship (no waveform validation)

- This pipeline invokes no PLECS/FEMM/Maxwell solver and consumes no PLECS waveform: `plecs_invoked_by_this_pipeline=false`, `simulation_used_for_this_artifact=false`.
- Only PLECS-adjacent input: `artifacts/plecs_llc16k_structure.json` (static text parse, `read_only=true`, `executed=false`, `simulation_executed=false`, `model_modified=false`).
- V0.1.6 bounded live attempt `artifacts/plecs_live/llc_sim_run_long_v016.json`: `status=FAILED`, `live_simulation_executed=false`, `simulation_result_received=false`, `wall_elapsed_s=602.175`, fault `plecs.simulate failed: XML-RPC fault -34000: Simulation error: Simulation exceeded maximum runtime of 600 seconds.`, waveforms available: `false`.
- This V0.1.7 pipeline never invokes PLECS and consumes no PLECS waveform. Its only PLECS-adjacent input is the static text parse in artifacts/plecs_llc16k_structure.json (read_only=true, executed=false, simulation_executed=false). The V0.1.6 bounded live attempt on the unchanged LLC16K model requested the full 0.475 s model window with SolverOpts.Timeout=600 s and FAILED with XML-RPC fault -34000 'Simulation exceeded maximum runtime of 600 seconds' (wall_elapsed_s=602.175) and returned no waveforms. Therefore this artifact provides no comparison against, reproduction of, or validation of PLECS results; FHA loss/thermal numbers are independent ideal analytical arithmetic, not a PLECS surrogate. Any separate PLECS probe/waveform work is out of scope and is not consumed here.

## Dataset and scope

- Core-loss dataset (read-only): `datasets/core_loss/steinmetz_parameters_v013.jsonl` (SHA-256 `42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553`, 125341 bytes, 41 records); used record(s): `tdk_pc95_100c`.
- PC95 row: `tdk_pc95_100c` (TDK Corporation), discrete temp_c=100 C, declared frequency [100000, 300000] Hz, declared flux-density range [0.05, 0.2] T, verification_status `PRIMARY_DATASHEET_READ`.
- Structure source: `artifacts/plecs_llc16k_structure.json` (SHA-256 `19dae52500ddd0ceee3417030e7114410bb4f9acf85fe836480efa7e290e3b16`, schema `plecs_llc16k_structure_v013`); read_only/executed/simulation_executed/model_modified = true/false/false/false.
- Tool versions: `system_budget` 0.1.7 (schema 1.0), `loss_budget` 0.1.6; model level `L0_IDEAL_FHA_PLUS_L0_L1_LOSS_BUDGET_PLUS_L0_1D_THERMAL_ILLUSTRATIVE`; status `RESEARCH_ONLY_NOT_RELEASED`; hardware `NOT_RELEASED`.
- Summary: total=5, computed_in_domain=1, computed_extrapolation=1, rejected=3 ({'core_domain': 2, 'fha_operating_region': 1}), all outcomes match expectations: true.

### LLC16K static parameters used as illustrative FHA inputs

| Parameter | Value (SI) | Source in structure JSON |
|---|---|---|
| `Lr` | 3.443879521e-06 H | Lr component `L = L_ext + Lp3 + L_stray` = 3.33729223e-06 + 1.065872909e-07 + 0 H |
| `Lm` | 1.223875143e-05 H | Lm component `L = Lmag3` (T1 `Lm=inf`) |
| `Cr` | 3.3e-07 F | Cr component `C = C_r` |
| `n` | 2.247225853 | `na3 = 1 / T1.n[1]`; T1.n = [1.0, 0.44499310060260033, 0.44625133514899695]; nb3 = 2.240889654 (~0.28% different); n_eq = 2.194926955 is comparison-only |
| `Vin` | 48 V | `V_DC` bus parameter |
| `R_load` | 1.425 ohm | `R_o` / Load resistor (Step_R/R_extra transient branch excluded) |
| `fsw` | 125000 Hz | `fSeed` nominal; `f_min`=114678.9 Hz, `f_max`=155000 Hz; 400 kHz scenarios are deliberate domain tests |

All structure values come from static text parsing (`simulation_executed=false`); no PLECS RPC, load or simulation was run for this artifact.

## Shared illustrative setup (explicit assumptions, not a design)

- All winding, via, copper-bar, core-volume and thermal numbers are illustrative assumptions for arithmetic transparency; they are NOT extracted from a PCB layout, core datasheet, thermal measurement or the LLC16K PLECS model.
- Foil stack: 4 layers in balanced interleaved order P1,S1,S2,P2 with widths 8 mm, thickness 70 um, length 75 mm per layer, carrying +I_r_rms, -I_r_rms, -I_r_rms, +I_r_rms (1-D window closure). This is a primary-referred balanced Dowell stack, not a winding-accurate representation of the 9:4:4 center-tapped secondary.
- Via groups: 8 vias per side, finished hole 0.3 mm, plating 25 um, barrel length 1.6 mm, sharing_factor=1.0 (ideal equal sharing, lumped DC I^2R). Primary group carries I_r_rms; secondary group carries the FHA secondary half-winding RMS current.
- Copper-bar groups: 2 parallel bars per side, 10 mm x 0.5 mm x 30 mm, lumped DC I^2R; each bar carries half of I_r_rms (primary) or half of the secondary half-winding RMS current (secondary).
- Core: PC95, B_pk = 0.1 T peak sinusoidal, V_core = 4e-05 m^3 (40 cm^3), fixed loss temperature 100 C (matches the discrete tdk_pc95_100c row). B_pk and V_core are explicit assumptions, not derived from geometry; no core shape factor is applied.
- Thermal network: ambient 85 C; winding->ambient plane wall L=1.6 mm, A=150 mm^2, k=0.30 W/(m*K) in parallel with 8 identical thermal vias (d=0.3 mm, 25 um plating, L=1.6 mm, k=384 W/(m*K)); winding->core plane wall L=0.6 mm, A=200 mm^2, k=0.30 W/(m*K); core->ambient plane wall L=1.0 mm, A=200 mm^2, k=0.60 W/(m*K). The non-copper conductivities and the 85 C ambient are illustrative only.

## Formulas

| Quantity | Formula |
|---|---|
| `fha_fr_hz` | 1 / (2*pi*sqrt(Lr*Cr)) |
| `fha_fp_hz` | 1 / (2*pi*sqrt((Lr+Lm)*Cr)) |
| `fha_r_ac_ohm` | (8 / pi^2) * n^2 * R_load |
| `fha_gain` | H(j*omega) = Z_p / (Z_series + Z_p); Z_p = j*omega*Lm \|\| R_ac |
| `fha_output_voltage_v` | Vo = k_inv * \|H\| * Vin / n; k_inv = 1 (full bridge) or 1/2 (half bridge) |
| `fha_currents` | I_rms = \|I_pk\|/sqrt(2); I_sec_rms = n*\|I_ac_pk\|/sqrt(2); I_winding_rms = I_sec_rms/sqrt(2) (center-tapped) |
| `fha_output_power_w` | P_out = Vo^2 / R_load |
| `mapping_foil` | I_layer_rms = current_sign * fha[current_rms_from] / current_divisor; sum(I_layer/width_m) = 0 |
| `mapping_via_bar` | I_via_total or I_bar = fha[current_rms_from] / current_divisor |
| `budget_core_w` | P_core = P_v * V_core; P_v = k_SI * frequency_hz^alpha * b_pk_t^beta (core_materials Steinmetz) |
| `budget_foil_w` | P_layer = p_total_w_per_m(frequency_hz, rho(T), layer currents) * length_m (loss_budget / Dowell 1-D) |
| `budget_via_w` | A = pi*t*(d+t); R_single = rho(T)*L/A; P_via = sharing_factor * R_single * I_total^2 / N |
| `budget_bar_w` | R_bar = rho(T)*L/(w*t); P_bar = n_bars * I_bar^2 * R_bar |
| `budget_total_w` | P_total = P_foil + P_core + P_via + P_bar |
| `budget_efficiency` | eta = P_out / (P_out + P_total) (post-hoc, ideal FHA P_out) |
| `thermal_plane_wall` | R_th = length_m / (k_w_m_k * area_m2) |
| `thermal_via` | A = pi*t*(d+t); R_via = length_m / (k_w_m_k * A); R_array = 1 / sum(1/R_via) |
| `thermal_parallel` | R_eq = 1 / sum(1/R_i) |
| `thermal_series` | R_eq = sum(R_i) |
| `thermal_network` | For unknown nodes: sum_j (T_i - T_j)/R_ij = P_i; ambient node fixed at T_ambient; branch flow i->j = (T_i - T_j)/R_ij |
| `thermal_lumped_check` | DeltaT_lumped = P_total * (R_wa \|\| (R_wc + R_ca)) |

## Scenario overview

| # | scenario_id | status | fsw (kHz) | T (C) | B_pk (T) | core record | abs(H) | Vo (V) | I_r_rms (A) | I_winding_rms (A) | P_out (W) | total loss (W) | efficiency (%) | dT_winding (K) | T_winding (C) | warnings |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `llc16k_125khz_pc95_100c_100mt_illustrative` | `computed_in_domain` | 125 | 100 | 0.1 | tdk_pc95_100c | 1.10872 | 11.8409 | 4.80409 | 6.52619 | 98.391 | 2.57396 | 97.4506 | 10.1136 | 95.1136 | 8 |
| 2 | `llc16k_400khz_pc95_100c_out_of_core_frequency_rejected` | `rejected` | 400 | 100 | 0.1 | — | 0.56129 | 5.99448 | 2.11625 | 3.3039 | 25.2167 | — | — | — | — | 1 |
| 3 | `llc16k_125khz_pc95_90c_temperature_missing_rejected` | `rejected` | 125 | 90 | 0.1 | — | 1.10872 | 11.8409 | 4.80409 | 6.52619 | 98.391 | — | — | — | — | 1 |
| 4 | `llc16k_125khz_heavy_load_0p5ohm_capacitive_rejected` | `rejected` | 125 | 100 | 0.1 | — | 0.956938 | 10.2199 | 10.3292 | 16.0534 | 208.894 | — | — | — | — | 1 |
| 5 | `llc16k_400khz_pc95_100c_extrapolated_warning` | `computed_extrapolation` | 400 | 100 | 0.1 | tdk_pc95_100c | 0.56129 | 5.99448 | 2.11625 | 3.3039 | 25.2167 | 20.891 | 54.6908 | 72.3572 | 157.357 | 11 |

Table rounding only; the JSON artifact stores full double precision. Rejected scenarios intentionally have no loss/efficiency/temperature numbers.

## Scenario details

### 1. `llc16k_125khz_pc95_100c_100mt_illustrative` — `computed_in_domain`

- **Purpose:** LLC16K static-structure-derived half-bridge/center-tapped LLC inputs at the model fSeed=125 kHz, R_load=R_o=1.425 ohm, Vin=48 V, PC95 at the discrete tdk_pc95_100c row (100 C), B_pk=0.1 T, V_core=4e-05 m^3, with illustrative 4-layer foil stack, via groups, copper bars and 85 C-ambient thermal network. 125 kHz is inside the PC95 declared frequency range [100000, 300000] Hz and 0.1 T is inside the declared flux-density range [0.05, 0.2] T, so the core record is used in-domain without extrapolation.
- **Expected:** `computed_in_domain`; outcome matches expectation: `true`.
- **LLC inputs:** Lr=3.443879521e-06 H, Lm=1.223875143e-05 H, Cr=3.3e-07 F, n=2.247225853, Vin=48 V, R_load=1.425 ohm, fsw=125000 Hz, bridge=`half_bridge`, rectifier=`center_tapped`.
- **Core inputs:** material=PC95, B_pk=0.1 T, V_core=4e-05 m^3, temperature_c=100 C, record_id=None, manufacturer=None, allow_extrapolation=false.
- **FHA intermediates:** fr=149292.9 Hz, fn=0.83728, k=3.55377, Zr=3.23048 ohm, R_ac=5.83309 ohm, Q=0.55382, abs(H)=1.1087165, phase=12.6648 deg, Vo=11.840908 V, I_out=8.3094094 A, P_out=98.390955 W, I_r_rms=4.8040895 A, I_m_rms=2.4922974 A, I_ac_rms=4.1070341 A, I_sec_rms=9.2294333 A, I_winding_rms=6.5261949 A, operating_region=`inductive`, ZVS phase criterion=true.
- **Core-domain diagnostics:** matched_count=1, matched_record_ids=['tdk_pc95_100c'], excluded_count=40, overlap=false, frequency_gap=false; material-specific exclusions=[{'record_id': 'tdk_pc95_25c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=25 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_60c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=60 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_80c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=80 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_120c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=120 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_140c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=140 and no temperature interpolation rule is declared"]}].
- **Budget outcome:** `RESEARCH_ONLY_NOT_RELEASED`, extrapolation=false, core record `tdk_pc95_100c`, P_v=56934.706 W/m^3, P_core=2.2773883 W, rho(100 C)=2.2660256e-08 ohm*m, foil DC=0.28016909 W, foil F_R_total=1.0010117.

| Component | Loss (W) | Share of total | Source tier |
|---|---|---|---|
| Copper foil stack (1-D Dowell-type) | 0.28045254 | 0.108957 | L1 |
| Core (classical sinusoidal Steinmetz) | 2.2773883 | 0.884778 | L0 |
| Via barrels (lumped DC) | 0.01165982 | 0.00452991 | L0 |
| Copper bars (lumped DC) | 0.0044643307 | 0.00173442 | L0 |
| **Total loss** | **2.5739649** | **1** | L0+L1 research budget (not design release) |

- P_out=98.390955 W (ideal FHA), P_in=P_out+loss=100.96492 W, efficiency=0.97450634 (97.450634 %), loss_fraction_of_input=0.025493656.

| Foil layer | I_rms (A) | Width (m) | Thickness (m) | Length (m) | H_bottom (A/m) | H_top (A/m) | p_dc_w (W) | p_total_w (W) | f_r |
|---|---|---|---|---|---|---|---|---|---|
| P1 | 4.804089 | 0.008 | 7e-05 | 0.075 | 0 | 600.5112 | 0.070042272 | 0.070113135 | 1.001012 |
| S1 | -4.804089 | 0.008 | 7e-05 | 0.075 | 600.5112 | 0 | 0.070042272 | 0.070113135 | 1.001012 |
| S2 | -4.804089 | 0.008 | 7e-05 | 0.075 | 0 | 600.5112 | 0.070042272 | 0.070113135 | 1.001012 |
| P2 | 4.804089 | 0.008 | 7e-05 | 0.075 | 600.5112 | 0 | 0.070042272 | 0.070113135 | 1.001012 |

| Element | Geometry / current | Loss (W) |
|---|---|---|
| via `primary_via_group` | N=8, d=0.0003 m, plating=2.5e-05 m, L=0.0016 m, I_total=4.804089 A RMS, sharing_factor=1 | 0.0040977338 |
| via `secondary_via_group` | N=8, d=0.0003 m, plating=2.5e-05 m, L=0.0016 m, I_total=6.526195 A RMS, sharing_factor=1 | 0.0075620865 |
| bar `primary_terminal_bars` | N=2, 0.01 x 0.0005 x 0.03 m, I_bar=2.402045 A RMS | 0.0015689469 |
| bar `secondary_terminal_bars` | N=2, 0.01 x 0.0005 x 0.03 m, I_bar=3.263097 A RMS | 0.0028953838 |

**Thermal network (steady-state 1-D conduction; explicit illustrative R_th):**

| Thermal resistance | Value (K/W) |
|---|---|
| Winding -> ambient plane wall | 35.555556 |
| Single via barrel (axial) | 163.23584 |
| 8-via array (parallel) | 20.40448 |
| Winding -> ambient parallel (wall OR vias) | 12.964477 |
| Winding -> core plane wall | 10 |
| Core -> ambient plane wall | 8.3333333 |
| Passive winding->ambient equivalent R_wa OR (R_wc+R_ca) | 7.5942081 |

- Heat injection: winding node=0.29657669 W, core node=2.2773883 W, total=2.5739649 W.
- Solved node temperatures: winding=95.113611 C, core=99.948861 C, ambient=85 C; rises: winding=10.113611 K, core=14.948861 K.
- Branch heat flows (winding->core, winding->ambient, core->ambient): ['-0.48352499', '0.78010168', '1.7938633'] W; boundary heat out=2.5739649 W; energy residual=1.443e-14 W; equivalent R_th(winding rise / total loss)=3.9291952 K/W.
- Lumped single-node check: R_th=7.5942081 K/W, P_total=2.5739649 W, DeltaT=19.547225 K (all loss at winding node).
- Fixed-temperature comparison: losses evaluated at 100 C; estimated winding 95.113611 C (delta -4.8863893 K), core 99.948861 C (delta -0.051139445 K); one-way check, no iteration.
- Result checks: `{'foil_window_closed': True, 'foil_window_net_a_per_m': 0.0, 'budget_total_loss_equals_component_sum': True, 'budget_output_power_equals_fha_output_power': True, 'budget_efficiency_definition_consistent': True, 'thermal_boundary_heat_equals_total_loss': True, 'thermal_energy_residual_within_tolerance': True}`
- **Source refs:** `artifacts/plecs_llc16k_structure.json`, `datasets/core_loss/steinmetz_parameters_v013.jsonl`, `docs/research/core_loss_materials_v013.md`, `src/planarmag/analytical/llc.py`, `src/planarmag/analytical/loss_budget.py`, `src/planarmag/analytical/thermal.py`, `src/planarmag/analytical/core_materials.py`, `artifacts/analytical/llc_fha_examples_v016.json`, `artifacts/analytical/loss_budget_examples_v016.json`

**Warnings:**

- TDK PC95 constants are manufacturer reference-fit values: the formula deviates from the same document's p.4 overview table at 100 kHz / 200 mT (up to about -16%, e.g. 236 vs 280 kW/m^3 at 100 C) and applies to the T20X5X10 test core; reference estimate only.
- scope: L0/L1 research-only loss budget (NOT_RELEASED); excludes thermal effects, leakage inductance, terminations/contacts, gap fringing, non-sinusoidal waveforms, AC core effects beyond classical sinusoidal Steinmetz, and 3-D proximity/crowding beyond the 1-D Dowell foil model; not a design release.
- waveform mismatch: FHA currents are sinusoidal fundamental RMS phasors (I_r_rms=4.804089481 A, I_m_rms=2.492297416 A, I_ac_rms=4.107034129 A, I_secondary_winding_rms=6.526194854 A); actual LLC tank/rectifier currents are non-sinusoidal and center-tapped secondary half-windings conduct on alternate half-cycles; Dowell 1-D and Steinmetz sinusoidal loss terms are approximations, not waveform-validated.
- Dowell foil stack currents are window-closing primary-referred signed RMS currents (+/-I_r_rms=4.804089481 A); the center-tapped secondary half-winding FHA RMS current (6.526194854 A) differs from I_r_rms, so secondary copper loss is not represented at its own FHA current in this illustrative balanced stack.
- post-hoc efficiency: eta = P_out/(P_out + P_loss) uses the ideal lossless FHA output power P_out=98.39095468 W; losses are not fed back into the tank operating point, FHA gain or output voltage.
- core flux density B_pk=0.1 T and core volume V_core=4e-05 m^3 are explicit illustrative inputs (not derived from geometry); core loss uses record 'tdk_pc95_100c' (PC95), a small-test-core reference fit without planar-core shape factor.
- one-way thermal check: losses are evaluated at fixed uniform temperature_c=100.0 C; the steady-state network at ambient 85.0 C estimates winding 95.11361066032441 C and core 99.9488605545746 C; no electrothermal iteration is performed and thermal k values/areas are illustrative.
- temperature consistency: fixed loss temperature 100.0 C vs estimated winding 95.11361066032441 C (delta -4.886389339675588 K) and core 99.9488605545746 C (delta -0.05113944542540594 K); copper rho(T) and core loss would change with the actual temperature and PC95 discrete temperatures are not interpolated.

### 2. `llc16k_400khz_pc95_100c_out_of_core_frequency_rejected` — `rejected`

- **Purpose:** Same LLC16K tank/load and illustrative winding/thermal setup but fsw=400 kHz. The ideal FHA point is computable (inductive), but 400 kHz lies outside the PC95 declared frequency range [100000, 300000] Hz; allow_extrapolation=False, so compute_loss_budget / core_materials raises ValueError. The pipeline records the refusal, the core-domain diagnostics and produces no loss or thermal result.
- **Expected:** `rejected`; outcome matches expectation: `true`.
- **LLC inputs:** Lr=3.443879521e-06 H, Lm=1.223875143e-05 H, Cr=3.3e-07 F, n=2.247225853, Vin=48 V, R_load=1.425 ohm, fsw=400000 Hz, bridge=`half_bridge`, rectifier=`center_tapped`.
- **Core inputs:** material=PC95, B_pk=0.1 T, V_core=4e-05 m^3, temperature_c=100 C, record_id=None, manufacturer=None, allow_extrapolation=false.
- **FHA intermediates:** fr=149292.9 Hz, fn=2.6793, k=3.55377, Zr=3.23048 ohm, R_ac=5.83309 ohm, Q=0.55382, abs(H)=0.56128954, phase=-45.7948 deg, Vo=5.9944793 V, I_out=4.2066522 A, P_out=25.216689 W, I_r_rms=2.1162485 A, I_m_rms=0.39429052 A, I_ac_rms=2.0791928 A, I_sec_rms=4.6724158 A, I_winding_rms=3.3038969 A, operating_region=`inductive`, ZVS phase criterion=true.
- **Core-domain diagnostics:** matched_count=0, matched_record_ids=[], excluded_count=41, overlap=false, frequency_gap=false; material-specific exclusions=[{'record_id': 'tdk_pc95_25c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=25 and no temperature interpolation rule is declared", 'frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz']}, {'record_id': 'tdk_pc95_60c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=60 and no temperature interpolation rule is declared", 'frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz']}, {'record_id': 'tdk_pc95_80c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=80 and no temperature interpolation rule is declared", 'frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz']}, {'record_id': 'tdk_pc95_100c', 'reasons': ['frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz']}, {'record_id': 'tdk_pc95_120c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=120 and no temperature interpolation rule is declared", 'frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz']}, {'record_id': 'tdk_pc95_140c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=140 and no temperature interpolation rule is declared", 'frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz']}].
- **Rejection:** stage=`core_domain`, error_type=`ValueError`.
- **Error message:** `no record for material 'PC95' covers the requested conditions (frequency_hz=400000 Hz, b_pk_t=0.1 T, temperature_c=100 C) within its declared/reference domain; missing bounds are not treated as coverage (allow_extrapolation=False).   - tdk_pc95_100c: frequency_hz: frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz Pass allow_extrapolation=True (and record_id=<id> if more than one record remains) to override explicitly.`
- **Source refs:** `artifacts/plecs_llc16k_structure.json`, `datasets/core_loss/steinmetz_parameters_v013.jsonl`, `docs/research/core_loss_materials_v013.md`, `src/planarmag/analytical/llc.py`, `src/planarmag/analytical/loss_budget.py`, `src/planarmag/analytical/thermal.py`, `src/planarmag/analytical/core_materials.py`, `artifacts/analytical/loss_budget_examples_v016.json`

**Warnings:**

- rejected at core_domain: no record for material 'PC95' covers the requested conditions (frequency_hz=400000 Hz, b_pk_t=0.1 T, temperature_c=100 C) within its declared/reference domain; missing bounds are not treated as coverage (allow_extrapolation=False).
    - tdk_pc95_100c: frequency_hz: frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz
  Pass allow_extrapolation=True (and record_id=<id> if more than one record remains) to override explicitly.

### 3. `llc16k_125khz_pc95_90c_temperature_missing_rejected` — `rejected`

- **Purpose:** Same as the nominal 125 kHz scenario but with temperature_c=90 C. PC95 has only discrete stored temperatures 25/60/80/100/120/140 C and no interpolation rule is declared, so the core loss stage refuses the evaluation; no loss or thermal result is produced.
- **Expected:** `rejected`; outcome matches expectation: `true`.
- **LLC inputs:** Lr=3.443879521e-06 H, Lm=1.223875143e-05 H, Cr=3.3e-07 F, n=2.247225853, Vin=48 V, R_load=1.425 ohm, fsw=125000 Hz, bridge=`half_bridge`, rectifier=`center_tapped`.
- **Core inputs:** material=PC95, B_pk=0.1 T, V_core=4e-05 m^3, temperature_c=90 C, record_id=None, manufacturer=None, allow_extrapolation=false.
- **FHA intermediates:** fr=149292.9 Hz, fn=0.83728, k=3.55377, Zr=3.23048 ohm, R_ac=5.83309 ohm, Q=0.55382, abs(H)=1.1087165, phase=12.6648 deg, Vo=11.840908 V, I_out=8.3094094 A, P_out=98.390955 W, I_r_rms=4.8040895 A, I_m_rms=2.4922974 A, I_ac_rms=4.1070341 A, I_sec_rms=9.2294333 A, I_winding_rms=6.5261949 A, operating_region=`inductive`, ZVS phase criterion=true.
- **Core-domain diagnostics:** matched_count=0, matched_record_ids=[], excluded_count=41, overlap=false, frequency_gap=false; material-specific exclusions=[{'record_id': 'tdk_pc95_25c', 'reasons': ["temperature_c=90 does not match the record's discrete temp_c=25 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_60c', 'reasons': ["temperature_c=90 does not match the record's discrete temp_c=60 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_80c', 'reasons': ["temperature_c=90 does not match the record's discrete temp_c=80 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_100c', 'reasons': ["temperature_c=90 does not match the record's discrete temp_c=100 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_120c', 'reasons': ["temperature_c=90 does not match the record's discrete temp_c=120 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_140c', 'reasons': ["temperature_c=90 does not match the record's discrete temp_c=140 and no temperature interpolation rule is declared"]}].
- **Rejection:** stage=`core_domain`, error_type=`ValueError`.
- **Error message:** `no record for material 'PC95' at temperature_c=90 C: stored discrete temperatures are [25, 60, 80, 100, 120, 140] C and no temperature interpolation rule is declared. Pass record_id=<id> with allow_extrapolation=True to use one record outside its stored temperature explicitly.`
- **Source refs:** `artifacts/plecs_llc16k_structure.json`, `datasets/core_loss/steinmetz_parameters_v013.jsonl`, `docs/research/core_loss_materials_v013.md`, `src/planarmag/analytical/llc.py`, `src/planarmag/analytical/loss_budget.py`, `src/planarmag/analytical/thermal.py`, `src/planarmag/analytical/core_materials.py`, `artifacts/analytical/loss_budget_examples_v016.json`

**Warnings:**

- rejected at core_domain: no record for material 'PC95' at temperature_c=90 C: stored discrete temperatures are [25, 60, 80, 100, 120, 140] C and no temperature interpolation rule is declared. Pass record_id=<id> with allow_extrapolation=True to use one record outside its stored temperature explicitly.

### 4. `llc16k_125khz_heavy_load_0p5ohm_capacitive_rejected` — `rejected`

- **Purpose:** Same LLC16K tank, PC95 100 C / 0.1 T core and winding setup at fsw=125 kHz (inside the PC95 frequency domain) but R_load=0.5 ohm. The FHA input impedance is capacitive, so the inductive ZVS phase criterion fails; with require_inductive=True the pipeline refuses the loss/thermal mapping even though the core conditions are in-domain.
- **Expected:** `rejected`; outcome matches expectation: `true`.
- **LLC inputs:** Lr=3.443879521e-06 H, Lm=1.223875143e-05 H, Cr=3.3e-07 F, n=2.247225853, Vin=48 V, R_load=0.5 ohm, fsw=125000 Hz, bridge=`half_bridge`, rectifier=`center_tapped`.
- **Core inputs:** material=PC95, B_pk=0.1 T, V_core=4e-05 m^3, temperature_c=100 C, record_id=None, manufacturer=None, allow_extrapolation=false.
- **FHA intermediates:** fr=149292.9 Hz, fn=0.83728, k=3.55377, Zr=3.23048 ohm, R_ac=2.0467 ohm, Q=1.57839, abs(H)=0.956938, phase=32.637 deg, Vo=10.219939 V, I_out=20.439879 A, P_out=208.89432 W, I_r_rms=10.329151 A, I_m_rms=2.1511127 A, I_ac_rms=10.102677 A, I_sec_rms=22.702997 A, I_winding_rms=16.053443 A, operating_region=`capacitive`, ZVS phase criterion=false.
- **Core-domain diagnostics:** matched_count=1, matched_record_ids=['tdk_pc95_100c'], excluded_count=40, overlap=false, frequency_gap=false; material-specific exclusions=[{'record_id': 'tdk_pc95_25c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=25 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_60c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=60 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_80c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=80 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_120c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=120 and no temperature interpolation rule is declared"]}, {'record_id': 'tdk_pc95_140c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=140 and no temperature interpolation rule is declared"]}].
- **Rejection:** stage=`fha_operating_region`, error_type=`FHA_OPERATING_REGION_REJECTION`.
- **Error message:** `FHA operating_region='capacitive' at fsw_hz=125000.0 (input impedance phase -20.616786038301562 deg): the inductive ZVS phase criterion is not satisfied; refusing loss/thermal estimate (require_inductive=True).`
- **Source refs:** `artifacts/plecs_llc16k_structure.json`, `datasets/core_loss/steinmetz_parameters_v013.jsonl`, `docs/research/core_loss_materials_v013.md`, `src/planarmag/analytical/llc.py`, `src/planarmag/analytical/loss_budget.py`, `src/planarmag/analytical/thermal.py`, `src/planarmag/analytical/core_materials.py`, `artifacts/analytical/llc_fha_examples_v016.json`

**Warnings:**

- rejected at fha_operating_region: FHA operating_region='capacitive' at fsw_hz=125000.0 (input impedance phase -20.616786038301562 deg): the inductive ZVS phase criterion is not satisfied; refusing loss/thermal estimate (require_inductive=True).

### 5. `llc16k_400khz_pc95_100c_extrapolated_warning` — `computed_extrapolation`

- **Purpose:** Same as the 400 kHz rejected scenario but with allow_extrapolation=True explicitly set. core_materials/loss_budget select tdk_pc95_100c (the unique 100 C row) and flag the out-of-range frequency extrapolation; the budget and thermal network are computed as flagged reference arithmetic.
- **Expected:** `computed_extrapolation`; outcome matches expectation: `true`.
- **LLC inputs:** Lr=3.443879521e-06 H, Lm=1.223875143e-05 H, Cr=3.3e-07 F, n=2.247225853, Vin=48 V, R_load=1.425 ohm, fsw=400000 Hz, bridge=`half_bridge`, rectifier=`center_tapped`.
- **Core inputs:** material=PC95, B_pk=0.1 T, V_core=4e-05 m^3, temperature_c=100 C, record_id=None, manufacturer=None, allow_extrapolation=true.
- **FHA intermediates:** fr=149292.9 Hz, fn=2.6793, k=3.55377, Zr=3.23048 ohm, R_ac=5.83309 ohm, Q=0.55382, abs(H)=0.56128954, phase=-45.7948 deg, Vo=5.9944793 V, I_out=4.2066522 A, P_out=25.216689 W, I_r_rms=2.1162485 A, I_m_rms=0.39429052 A, I_ac_rms=2.0791928 A, I_sec_rms=4.6724158 A, I_winding_rms=3.3038969 A, operating_region=`inductive`, ZVS phase criterion=true.
- **Core-domain diagnostics:** matched_count=0, matched_record_ids=[], excluded_count=41, overlap=false, frequency_gap=false; material-specific exclusions=[{'record_id': 'tdk_pc95_25c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=25 and no temperature interpolation rule is declared", 'frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz']}, {'record_id': 'tdk_pc95_60c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=60 and no temperature interpolation rule is declared", 'frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz']}, {'record_id': 'tdk_pc95_80c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=80 and no temperature interpolation rule is declared", 'frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz']}, {'record_id': 'tdk_pc95_100c', 'reasons': ['frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz']}, {'record_id': 'tdk_pc95_120c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=120 and no temperature interpolation rule is declared", 'frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz']}, {'record_id': 'tdk_pc95_140c', 'reasons': ["temperature_c=100 does not match the record's discrete temp_c=140 and no temperature interpolation rule is declared", 'frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz']}].
- **Budget outcome:** `RESEARCH_ONLY_NOT_RELEASED`, extrapolation=true, core record `tdk_pc95_100c`, P_v=520807.82 W/m^3, P_core=20.832313 W, rho(100 C)=2.2660256e-08 ohm*m, foil DC=0.054366498 W, foil F_R_total=1.0103187.

| Component | Loss (W) | Share of total | Source tier |
|---|---|---|---|
| Copper foil stack (1-D Dowell-type) | 0.05492749 | 0.00262924 | L1 |
| Core (classical sinusoidal Steinmetz) | 20.832313 | 0.99719 | L0 |
| Via barrels (lumped DC) | 0.0027332533 | 0.000130834 | L0 |
| Copper bars (lumped DC) | 0.0010465124 | 5.00939e-05 | L0 |
| **Total loss** | **20.89102** | **1** | L0+L1 research budget (not design release) |

- P_out=25.216689 W (ideal FHA), P_in=P_out+loss=46.107709 W, efficiency=0.54690831 (54.690831 %), loss_fraction_of_input=0.45309169.

| Foil layer | I_rms (A) | Width (m) | Thickness (m) | Length (m) | H_bottom (A/m) | H_top (A/m) | p_dc_w (W) | p_total_w (W) | f_r |
|---|---|---|---|---|---|---|---|---|---|
| P1 | 2.116248 | 0.008 | 7e-05 | 0.075 | 0 | 264.5311 | 0.013591625 | 0.013731872 | 1.010319 |
| S1 | -2.116248 | 0.008 | 7e-05 | 0.075 | 264.5311 | 0 | 0.013591625 | 0.013731872 | 1.010319 |
| S2 | -2.116248 | 0.008 | 7e-05 | 0.075 | 0 | 264.5311 | 0.013591625 | 0.013731872 | 1.010319 |
| P2 | 2.116248 | 0.008 | 7e-05 | 0.075 | 264.5311 | 0 | 0.013591625 | 0.013731872 | 1.010319 |

| Element | Geometry / current | Loss (W) |
|---|---|---|
| via `primary_via_group` | N=8, d=0.0003 m, plating=2.5e-05 m, L=0.0016 m, I_total=2.116248 A RMS, sharing_factor=1 | 0.00079516066 |
| via `secondary_via_group` | N=8, d=0.0003 m, plating=2.5e-05 m, L=0.0016 m, I_total=3.303897 A RMS, sharing_factor=1 | 0.0019380926 |
| bar `primary_terminal_bars` | N=2, 0.01 x 0.0005 x 0.03 m, I_bar=1.058124 A RMS | 0.00030445239 |
| bar `secondary_terminal_bars` | N=2, 0.01 x 0.0005 x 0.03 m, I_bar=1.651948 A RMS | 0.00074206002 |

**Thermal network (steady-state 1-D conduction; explicit illustrative R_th):**

| Thermal resistance | Value (K/W) |
|---|---|
| Winding -> ambient plane wall | 35.555556 |
| Single via barrel (axial) | 163.23584 |
| 8-via array (parallel) | 20.40448 |
| Winding -> ambient parallel (wall OR vias) | 12.964477 |
| Winding -> core plane wall | 10 |
| Core -> ambient plane wall | 8.3333333 |
| Passive winding->ambient equivalent R_wa OR (R_wc+R_ca) | 7.5942081 |

- Heat injection: winding node=0.058707256 W, core node=20.832313 W, total=20.89102 W.
- Solved node temperatures: winding=157.35716 C, core=212.58195 C, ambient=85 C; rises: winding=72.357161 K, core=127.58195 K.
- Branch heat flows (winding->core, winding->ambient, core->ambient): ['-5.5224788', '5.5811861', '15.309834'] W; boundary heat out=20.89102 W; energy residual=1.282e-14 W; equivalent R_th(winding rise / total loss)=3.4635533 K/W.
- Lumped single-node check: R_th=7.5942081 K/W, P_total=20.89102 W, DeltaT=158.65075 K (all loss at winding node).
- Fixed-temperature comparison: losses evaluated at 100 C; estimated winding 157.35716 C (delta 57.357161 K), core 212.58195 C (delta 112.58195 K); one-way check, no iteration.
- Result checks: `{'foil_window_closed': True, 'foil_window_net_a_per_m': 0.0, 'budget_total_loss_equals_component_sum': True, 'budget_output_power_equals_fha_output_power': True, 'budget_efficiency_definition_consistent': True, 'thermal_boundary_heat_equals_total_loss': True, 'thermal_energy_residual_within_tolerance': True}`
- **Source refs:** `artifacts/plecs_llc16k_structure.json`, `datasets/core_loss/steinmetz_parameters_v013.jsonl`, `docs/research/core_loss_materials_v013.md`, `src/planarmag/analytical/llc.py`, `src/planarmag/analytical/loss_budget.py`, `src/planarmag/analytical/thermal.py`, `src/planarmag/analytical/core_materials.py`, `artifacts/analytical/loss_budget_examples_v016.json`

**Warnings:**

- extrapolation: frequency_hz: frequency_hz=400000 is outside declared frequency range [100000, 300000] Hz
- TDK PC95 constants are manufacturer reference-fit values: the formula deviates from the same document's p.4 overview table at 100 kHz / 200 mT (up to about -16%, e.g. 236 vs 280 kW/m^3 at 100 C) and applies to the T20X5X10 test core; reference estimate only.
- scope: L0/L1 research-only loss budget (NOT_RELEASED); excludes thermal effects, leakage inductance, terminations/contacts, gap fringing, non-sinusoidal waveforms, AC core effects beyond classical sinusoidal Steinmetz, and 3-D proximity/crowding beyond the 1-D Dowell foil model; not a design release.
- waveform mismatch: FHA currents are sinusoidal fundamental RMS phasors (I_r_rms=2.116248483 A, I_m_rms=0.3942905206 A, I_ac_rms=2.079192783 A, I_secondary_winding_rms=3.303896879 A); actual LLC tank/rectifier currents are non-sinusoidal and center-tapped secondary half-windings conduct on alternate half-cycles; Dowell 1-D and Steinmetz sinusoidal loss terms are approximations, not waveform-validated.
- Dowell foil stack currents are window-closing primary-referred signed RMS currents (+/-I_r_rms=2.116248483 A); the center-tapped secondary half-winding FHA RMS current (3.303896879 A) differs from I_r_rms, so secondary copper loss is not represented at its own FHA current in this illustrative balanced stack.
- post-hoc efficiency: eta = P_out/(P_out + P_loss) uses the ideal lossless FHA output power P_out=25.21668938 W; losses are not fed back into the tank operating point, FHA gain or output voltage.
- core flux density B_pk=0.1 T and core volume V_core=4e-05 m^3 are explicit illustrative inputs (not derived from geometry); core loss uses record 'tdk_pc95_100c' (PC95), a small-test-core reference fit without planar-core shape factor.
- one-way thermal check: losses are evaluated at fixed uniform temperature_c=100.0 C; the steady-state network at ambient 85.0 C estimates winding 157.35716090367606 C and core 212.58194897117914 C; no electrothermal iteration is performed and thermal k values/areas are illustrative.
- temperature consistency: fixed loss temperature 100.0 C vs estimated winding 157.35716090367606 C (delta 57.35716090367606 K) and core 212.58194897117914 C (delta 112.58194897117914 K); copper rho(T) and core loss would change with the actual temperature and PC95 discrete temperatures are not interpolated.
- extrapolation: budget was computed with allow_extrapolation=True outside the declared core dataset domain; values are flagged extrapolated reference arithmetic, not valid design estimates.
- thermal estimate range [157.35716090367606, 212.58194897117914] C lies outside the copper implementation temperature bound [-40, 200] C used by rho(T); result is outside the intended temperature range.

## Sources

- `artifacts/plecs_llc16k_structure.json` — static read-only LLC16K parameter source (not a simulation result)
- `datasets/core_loss/steinmetz_parameters_v013.jsonl` — v013 vendor Steinmetz dataset (41 rows, read-only)
- `docs/research/core_loss_materials_v013.md` — dataset provenance and caveats report
- `artifacts/plecs_live/llc_sim_run_long_v016.json` — failed V0.1.6 600 s PLECS attempt (no waveforms), cited read-only
- `src/planarmag/analytical/llc.py` — L0 ideal LLC FHA model (unchanged, read-only call)
- `src/planarmag/analytical/loss_budget.py` — L0/L1 loss-budget aggregator (unchanged, read-only call)
- `src/planarmag/analytical/thermal.py` — L0 1-D thermal resistance tools (unchanged, read-only call)
- `src/planarmag/analytical/core_materials.py` — explicit Steinmetz dataset access (unchanged, read-only call)
- `src/planarmag/analytical/system_budget.py` — V0.1.7 coupling module (new)
- `scripts/run_llc_fha_budget_v017.py` — V0.1.7 example generator (new)

- Core record provenance: `tdk_pc95_100c` / `PRIMARY_DATASHEET_READ` / <https://product.tdk.com/system/files/dam/doc/product/ferrite/ferrite/ferrite-core/catalog/ferrite_material_characteristics_en.pdf>

## Limitations

- Research-only illustrative L0/L1 coupling (V0.1.7); not a PLECS waveform reproduction, not a converged time-domain simulation, not experimental validation and not a design release (hardware remains NOT_RELEASED).
- FHA currents are single-frequency sinusoidal RMS phasors: actual LLC tank and rectifier currents contain harmonics, dead time and commutation intervals, and a center-tapped secondary half winding conducts only on alternate half-cycles; the sinusoid-based Dowell 1-D stack and classical Steinmetz core loss are therefore waveform-mismatched approximations, not waveform-validated results.
- The illustrative 4-layer foil stack uses window-closing primary-referred signed currents (+I_r,-I_r,-I_r,+I_r); it does not separately represent the center-tapped secondary half-winding FHA RMS current, multi-turn layer geometry, the physical Np:Ns turns, leakage inductance or a winding layout.
- Core loss uses vendor reference-fit coefficients reported for small test cores (e.g. PC95 T20X5X10) without a planar-core shape factor; B_pk and V_core are caller assumptions. Extrapolated core points are flagged reference arithmetic only.
- Vias and copper bars are lumped DC I^2R elements with sharing_factor=1.0; skin and proximity effects, pad/land/contact/solder resistance and 3-D current crowding are excluded and their geometry/lengths are illustrative.
- Efficiency is post-hoc arithmetic eta = P_out/(P_out + P_loss) using the ideal lossless FHA output power; losses are not fed back into the tank voltage, FHA gain or operating point, and no temperature iteration is performed.
- Thermal model is steady-state 1-D conduction only with explicit illustrative k values and areas; it excludes spreading/constriction, contact/interface layers, convection, radiation, temperature-dependent k, anisotropy and transient heat capacity; it is not a thermal qualification.
- Loss is evaluated at one fixed uniform temperature_c (chosen to match a discrete core dataset row); thermal node temperatures are one-way estimates compared with that fixed temperature as a consistency warning only.
- Out-of-domain core conditions, missing discrete temperatures, capacitive FHA operating regions and malformed inputs are rejected explicitly; no loss or temperature result is produced for rejected scenarios.

## Reproduction

- `python scripts/run_llc_fha_budget_v017.py`
- `python -m unittest tests.test_llc_fha_budget_v017 -v`
- Inputs read only: `artifacts/plecs_llc16k_structure.json`, `datasets/core_loss/steinmetz_parameters_v013.jsonl`, `artifacts/plecs_live/llc_sim_run_long_v016.json`; no external solver invoked.

