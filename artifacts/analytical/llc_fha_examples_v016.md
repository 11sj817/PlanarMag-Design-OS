# LLC FHA analytical examples (V0.1.6, L0 ideal)

> **Status:** Illustrative L0 ideal First Harmonic Approximation (FHA) examples computed with planarmag.analytical.llc.llc_fha_point (V0.1.6). This is an ideal analytical model, NOT a PLECS waveform reproduction, NOT a simulation/experiment result and NOT a design release; hardware remains NOT_RELEASED. Values mapped from artifacts/plecs_llc16k_structure.json come from static text parsing (simulation_executed=false).

- Module: `planarmag.analytical.llc` (`llc_fha_point`, `llc_fha_sweep`, `llc_fha_gain_complex`, `llc_fha_tank_parameters`, `llc_fha_ac_load_resistance_ohm`, `llc_fha_input_fundamental_peak_v`), dataclass `LlcFhaResult` with `as_dict()`.
- Model level: **L0 ideal FHA analytical**; SI inputs/outputs; no PLECS RPC or simulation was invoked.

## Formulas

| Quantity | Formula |
|---|---|
| `fr_hz` | `1 / (2*pi*sqrt(Lr*Cr))` |
| `fp_hz` | `1 / (2*pi*sqrt((Lr+Lm)*Cr)) = fr / sqrt(1+k) (no-load parallel pole)` |
| `k_ratio` | `Lm / Lr` |
| `zr_ohm` | `sqrt(Lr / Cr)` |
| `r_ac_ohm` | `(8 / pi^2) * n^2 * R_load; n = Np/Ns (full-bridge rectifier) or Np/Ns_half (center-tapped rectifier)` |
| `q_factor` | `Zr / R_ac` |
| `fn` | `fsw / fr` |
| `input_fundamental_peak_v` | `full_bridge: 4*Vin/pi; half_bridge: 2*Vin/pi` |
| `z_series_ohm` | `j*(omega*Lr - 1/(omega*Cr)), omega = 2*pi*fsw` |
| `z_m_ohm` | `j*omega*Lm` |
| `z_p_ohm` | `Z_m || R_ac = (Z_m*R_ac)/(Z_m+R_ac)` |
| `z_in_ohm` | `Z_series + Z_p` |
| `gain_complex` | `H(j*omega) = Z_p / (Z_series + Z_p) = V_parallel1 / V_in1` |
| `normalized_dc_gain` | `n*Vo/Vin = k_inv*|H|, k_inv = 1 (full bridge) or 1/2 (half bridge)` |
| `output_voltage_v` | `Vo = k_inv * |H| * Vin / n` |
| `resonant_current_rms_a` | `|V_in1_pk / Z_in| / sqrt(2)` |
| `magnetizing_current_rms_a` | `|V_parallel1_pk / (j*omega*Lm)| / sqrt(2)` |
| `ac_load_branch_current_rms_a` | `|V_parallel1_pk / R_ac| / sqrt(2) (primary-referred rectifier/load branch)` |
| `secondary_current_rms_a` | `n * ac_load_branch_current_rms_a` |
| `secondary_winding_current_rms_a` | `full_bridge rectifier: secondary_current_rms_a; center_tapped: secondary_current_rms_a / sqrt(2)` |
| `output_current_a` | `Vo / R_load` |
| `output_power_w` | `Vo^2 / R_load (= 0.5*|I_ac_pk|^2*R_ac by FHA energy balance)` |
| `operating_region` | `inductive if Im(Z_in) > 1e-9*|Z_in|; capacitive if Im(Z_in) < -1e-9*|Z_in|; else resistive` |
| `zvs_phase_criterion_satisfied` | `operating_region == 'inductive' (necessary phase criterion only; NOT complete ZVS verification)` |

## Units

`lr_h` [H], `lm_h` [H], `cr_f` [F], `turns_ratio` [dimensionless (Np/Ns)], `vin_v` [V], `r_load_ohm` [ohm], `fsw_hz` [Hz], `fr_hz` [Hz], `fp_hz` [Hz], `fn` [dimensionless], `k_ratio` [dimensionless], `zr_ohm` [ohm], `r_ac_ohm` [ohm], `q_factor` [dimensionless], `omega_rad_s` [rad/s], `gain_magnitude` [dimensionless (V/V)], `gain_phase_rad` [rad], `gain_phase_deg` [deg], `gain_db` [dB (20*log10(|H|))], `normalized_dc_gain` [dimensionless (n*Vo/Vin)], `dc_voltage_gain` [dimensionless (Vo/Vin)], `output_voltage_v` [V], `input_fundamental_voltage_peak_v` [V peak], `input_fundamental_voltage_rms_v` [V RMS], `tank_voltage_peak_v` [V peak (fundamental across Lm || R_ac, primary side)], `input_impedance_*_ohm` [ohm], `input_impedance_phase_rad` [rad], `input_impedance_phase_deg` [deg], `resonant_current_rms_a` [A RMS (Lr/Cr/primary)], `magnetizing_current_rms_a` [A RMS], `ac_load_branch_current_rms_a` [A RMS (primary-referred)], `secondary_current_rms_a` [A RMS], `secondary_winding_current_rms_a` [A RMS], `output_current_a` [A DC], `output_power_w` [W], `ac_load_power_w` [W]

## Structure parameter relation (LLC16K static text, not simulation)

- Source: `artifacts/plecs_llc16k_structure.json` (schema `plecs_llc16k_structure_v013`), read_only=True, executed=False, simulation_executed=False, model_modified=False.

| FHA input | Value | Source in static structure JSON |
|---|---|---|
| `lr_h` | 3.44388e-06 H | Lr component `L = L_ext + Lp3 + L_stray` = 3.33729e-06 + 1.06587e-07 + 0 H |
| `lm_h` | 1.22388e-05 H | Lm component `L = Lmag3` (T1 `Lm = inf`) |
| `cr_f` | 3.3e-07 F | Cr component `C = C_r` |
| `turns_ratio` | 2.24723 | `1 / T1.n[1] = na3`; T1.n = [1.0, 0.44499310060260033, 0.44625133514899695]; nb3 = 2.24089 (~0.28% different); n_eq = 2.19493 is comparison-only |
| `vin_v` | 48 V | `V_DC` |
| `r_load_ohm` | 1.425 ohm | `R_o` (Load); Step_R/R_extra = 1.5999 ohm is a transient branch, excluded |
| `fsw_hz` | 125000 (`fSeed`), f_min, f_max, fr, or FHA-only V_set root | static parameters, illustrative points |
| `bridge_topology` | `half_bridge` | assumption from model name/comment `48 V HB-LLC` |
| `rectifier_topology` | `center_tapped` | assumption from two secondary windings with SR_A/SR_B; SR modeled as ideal rectifier |

Excluded from the ideal FHA mapping: R_pri/QH/QL conduction, R_wp/R_ws winding resistance (0.0125 / 0.00371405 ohm); SR_A/SR_B and Qfast Ron (Rweak = 0.012 ohm), body-diode forward drops; dead time t_dead = 1.5e-7 s, Coss, snubbers (Rsn1/Csn1, Rsn2/Csn2), C_eq and Qsec; L_sc (3.745e-7 H) and L_sense (0 H); L_stray = 0 in the model; core loss, saturation, thermal, controller/soft-start/load-step transients and mode switching.

Caveats: Static text extraction only: source_artifact has simulation_executed=false; no PLECS RPC, load or simulation was performed for this artifact. Variable meanings (V_DC, R_o, C_r, Lmag3, na3) follow the model comments/variable names and were not waveform-verified. Half-bridge and center-tapped rectifier mapping is a modeling assumption for illustration; T1 n_evaluated is arithmetic on the file text, not a verified PLECS port result.

## Parameter sets (illustrative)

| parameter_set | provenance | Lr [H] | Lm [H] | Cr [F] | n | Vin [V] | R_load [ohm] | bridge | rectifier | fr [Hz] | fp [Hz] | k | Zr [ohm] | R_ac [ohm] | Q |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `illustrative_synthetic_full_bridge` | `illustrative_synthetic_not_from_llc16k` | 0.0001 | 0.0005 | 1e-07 | 4 | 400 | 12.5 | full_bridge | full_bridge | 50329.2 | 20546.8 | 5 | 31.6228 | 162.114 | 0.195065 |
| `illustrative_llc16k_static_structure_half_bridge_center_tapped` | `illustrative_from_llc16k_static_text_structure_not_simulation` | 3.44388e-06 | 1.22388e-05 | 3.3e-07 | 2.24723 | 48 | 1.425 | half_bridge | center_tapped | 149293 | 69960.6 | 3.55377 | 3.23048 | 5.83309 | 0.55382 |

## Examples

| # | example_id | status | parameter_set | fsw_hz | fn | Q | gain_magnitude | gain_phase_deg | normalized_dc_gain | output_voltage_v | operating_region | ZVS phase criterion | resonant_current_rms_a | magnetizing_current_rms_a | secondary_winding_current_rms_a | output_power_w |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `illus_fb_resonance_gain_unity` | computed | `illustrative_synthetic_full_bridge` | 50329.2 | 1 | 0.195065 | 1 | -5.14959e-15 | 1 | 100 | inductive | True | 3.18158 | 2.27764 | 8.88577 | 800 |
| 2 | `illus_fb_below_resonance_inductive_boost` | computed | `illustrative_synthetic_full_bridge` | 40263.4 | 0.8 | 0.195065 | 1.12129 | 5.64854 | 1.12129 | 112.129 | inductive | True | 4.04916 | 3.19237 | 9.96352 | 1005.83 |
| 3 | `illus_fb_above_resonance_inductive_buck` | computed | `illustrative_synthetic_full_bridge` | 65428 | 1.3 | 0.195065 | 0.920301 | -5.46761 | 0.920301 | 92.0301 | inductive | True | 2.60372 | 1.6124 | 8.17758 | 677.564 |
| 4 | `illus_fb_low_frequency_capacitive` | computed | `illustrative_synthetic_full_bridge` | 15098.8 | 0.3 | 0.195065 | 0.846654 | 149.936 | 0.846654 | 84.6654 | capacitive | False | 6.69742 | 6.42791 | 7.52317 | 573.458 |
| 5 | `illus_fb_heavy_load_Q1_capacitive_at_0p8fr` | computed | `illustrative_synthetic_full_bridge` | 40263.4 | 0.8 | 1 | 1.00496 | 26.8869 | 1.00496 | 100.496 | capacitive | False | 11.7969 | 2.86117 | 45.7787 | 4141.97 |
| 6 | `structure_llc16k_illustrative_fseed_125khz` | computed | `illustrative_llc16k_static_structure_half_bridge_center_tapped` | 125000 | 0.83728 | 0.55382 | 1.10872 | 12.6648 | 0.554358 | 11.8409 | inductive | True | 4.80409 | 2.4923 | 6.52619 | 98.391 |
| 7 | `structure_llc16k_illustrative_at_fr` | computed | `illustrative_llc16k_static_structure_half_bridge_center_tapped` | 149293 | 1 | 0.55382 | 1 | 8.72417e-15 | 0.5 | 10.6798 | inductive | True | 4.15504 | 1.88213 | 5.88626 | 80.0413 |
| 8 | `structure_llc16k_illustrative_fmin_114679` | computed | `illustrative_llc16k_static_structure_half_bridge_center_tapped` | 114679 | 0.768147 | 0.55382 | 1.16676 | 20.173 | 0.58338 | 12.4608 | inductive | True | 5.18199 | 2.85883 | 6.86786 | 108.963 |
| 9 | `structure_llc16k_illustrative_fmax_155000` | computed | `illustrative_llc16k_static_structure_half_bridge_center_tapped` | 155000 | 1.03823 | 0.55382 | 0.979253 | -2.33261 | 0.489627 | 10.4583 | inductive | True | 4.03855 | 1.77522 | 5.76414 | 76.7546 |
| 10 | `structure_llc16k_illustrative_light_load_4x` | computed | `illustrative_llc16k_static_structure_half_bridge_center_tapped` | 125000 | 0.83728 | 0.138455 | 1.13458 | 3.21542 | 0.567288 | 12.1171 | inductive | True | 2.75838 | 2.55043 | 1.6696 | 25.7585 |
| 11 | `structure_llc16k_illustrative_heavy_load_half_capacitive` | computed | `illustrative_llc16k_static_structure_half_bridge_center_tapped` | 125000 | 0.83728 | 1.10764 | 1.0365 | 24.2005 | 0.518248 | 11.0696 | capacitive | False | 8.02471 | 2.32995 | 12.2022 | 171.981 |
| 12 | `structure_llc16k_illustrative_fsw_for_vset_fha_only` | computed | `illustrative_llc16k_static_structure_half_bridge_center_tapped` | 120381 | 0.80634 | 0.55382 | 1.13384 | 15.8083 | 0.566918 | 12.1092 | inductive | True | 4.96437 | 2.64656 | 6.67406 | 102.9 |
| 13 | `rejected_negative_lr_input` | rejected | `illustrative_llc16k_static_structure_half_bridge_center_tapped` | 125000 | — | — | — | — | — | — | — | — | — | — | — | — |

Table rounding: 6 significant digits; the JSON artifact stores full double precision. All columns are SI.

### Example notes, checks and warnings

#### 1. `illus_fb_resonance_gain_unity` (computed)

- Purpose: At fsw = fr the series reactance cancels: H = 1 with zero phase, normalized DC gain k_inv = 1 (full bridge), Vo = Vin/n = 100 V; input impedance stays inductive because of Lm || R_ac.
- Inputs: Lr=0.0001 H, Lm=0.0005 H, Cr=1e-07 F, n=4, Vin=400 V, R_load=12.5 ohm, fsw=50329.2 Hz, full_bridge/full_bridge.
- Outputs: |H|=1 (-1.92865e-15 dB), phase H=-5.14959e-15 deg, n*Vo/Vin=1, Vo=100 V, Z_in=79.0323+81.0317j ohm (phase 45.7157 deg, inductive), Ir_rms=3.18158 A, Im_rms=2.27764 A, Iac_rms=2.22144 A, Isec_rms=8.88577 A, Iwinding_rms=8.88577 A, Iout=8 A, Pout=800 W, Pac=800 W.
- Checks: all boolean checks passed = True; power_balance_relative_error=1.42109e-16; current_quadrature_identity_relative_error=3.50974e-16.
- Warnings:
  - Illustrative synthetic parameters only (not LLC16K, not a real converter design, not simulation or experiment data).
  - Ideal L0 FHA ignores harmonics, dead time, parasitic capacitance, SR/diode drops, losses, saturation and mode switching; not a design release.

#### 2. `illus_fb_below_resonance_inductive_boost` (computed)

- Purpose: At fsw = 0.8*fr (Q = 0.195) the FHA gain is above unity (boost region) and the input impedance is still inductive (ZVS phase criterion satisfied).
- Inputs: Lr=0.0001 H, Lm=0.0005 H, Cr=1e-07 F, n=4, Vin=400 V, R_load=12.5 ohm, fsw=40263.4 Hz, full_bridge/full_bridge.
- Outputs: |H|=1.12129 (0.994355 dB), phase H=5.64854 deg, n*Vo/Vin=1.12129, Vo=112.129 V, Z_in=61.3474+64.3939j ohm (phase 46.3879 deg, inductive), Ir_rms=4.04916 A, Im_rms=3.19237 A, Iac_rms=2.49088 A, Isec_rms=9.96352 A, Iwinding_rms=9.96352 A, Iout=8.97032 A, Pout=1005.83 W, Pac=1005.83 W.
- Checks: all boolean checks passed = True; power_balance_relative_error=1.13028e-16; current_quadrature_identity_relative_error=2.16686e-16.
- Warnings:
  - Illustrative synthetic parameters only (not LLC16K, not a real converter design, not simulation or experiment data).
  - Ideal L0 FHA ignores harmonics, dead time, parasitic capacitance, SR/diode drops, losses, saturation and mode switching; not a design release.

#### 3. `illus_fb_above_resonance_inductive_buck` (computed)

- Purpose: At fsw = 1.3*fr the FHA gain falls below unity (buck region), phase is negative and the input impedance is inductive.
- Inputs: Lr=0.0001 H, Lm=0.0005 H, Cr=1e-07 F, n=4, Vin=400 V, R_load=12.5 ohm, fsw=65428 Hz, full_bridge/full_bridge.
- Outputs: |H|=0.920301 (-0.721399 dB), phase H=-5.46761 deg, n*Vo/Vin=0.920301, Vo=92.0301 V, Z_in=99.9449+95.61j ohm (phase 43.7301 deg, inductive), Ir_rms=2.60372 A, Im_rms=1.6124 A, Iac_rms=2.0444 A, Isec_rms=8.17758 A, Iwinding_rms=8.17758 A, Iout=7.36241 A, Pout=677.564 W, Pac=677.564 W.
- Checks: all boolean checks passed = True; power_balance_relative_error=1.67788e-16; current_quadrature_identity_relative_error=1.31012e-16.
- Warnings:
  - Illustrative synthetic parameters only (not LLC16K, not a real converter design, not simulation or experiment data).
  - Ideal L0 FHA ignores harmonics, dead time, parasitic capacitance, SR/diode drops, losses, saturation and mode switching; not a design release.

#### 4. `illus_fb_low_frequency_capacitive` (computed)

- Purpose: At fsw = 0.3*fr (below fp = 0.408*fr) the input impedance is capacitive (Im(Z_in) < 0): the inductive ZVS phase criterion is not met and the FHA phase exceeds 90 degrees. Waveform validity in this region is poor; shown only to demonstrate the region flag.
- Inputs: Lr=0.0001 H, Lm=0.0005 H, Cr=1e-07 F, n=4, Vin=400 V, R_load=12.5 ohm, fsw=15098.8 Hz, full_bridge/full_bridge.
- Outputs: |H|=0.846654 (-1.44588 dB), phase H=149.936 deg, n*Vo/Vin=0.846654, Vo=84.6654 V, Z_in=12.7846-52.229j ohm (phase -76.2456 deg, capacitive), Ir_rms=6.69742 A, Im_rms=6.42791 A, Iac_rms=1.88079 A, Isec_rms=7.52317 A, Iwinding_rms=7.52317 A, Iout=6.77323 A, Pout=573.458 W, Pac=573.458 W.
- Checks: all boolean checks passed = True; power_balance_relative_error=0; current_quadrature_identity_relative_error=3.16815e-16.
- Warnings:
  - Illustrative synthetic parameters only (not LLC16K, not a real converter design, not simulation or experiment data).
  - Ideal L0 FHA ignores harmonics, dead time, parasitic capacitance, SR/diode drops, losses, saturation and mode switching; not a design release.
  - Capacitive-region illustration: normally avoided for ZVS; FHA is not reliable for ripple, loss or waveform claims here.

#### 5. `illus_fb_heavy_load_Q1_capacitive_at_0p8fr` (computed)

- Purpose: Same tank and fsw = 0.8*fr as illus_fb_below_resonance_inductive_boost, but R_load is reduced to 2.4383 ohm so Q = Zr/R_ac = 1.0: the FHA gain drops to 1.005 and the input impedance becomes capacitive. Demonstrates that the operating region depends on load as well as frequency.
- Inputs: Lr=0.0001 H, Lm=0.0005 H, Cr=1e-07 F, n=4, Vin=400 V, R_load=2.43831 ohm, fsw=40263.4 Hz, full_bridge/full_bridge.
- Outputs: |H|=1.00496 (0.0429627 dB), phase H=26.8869 deg, n*Vo/Vin=1.00496, Vo=100.496 V, Z_in=29.7626-6.7896j ohm (phase -12.8507 deg, capacitive), Ir_rms=11.7969 A, Im_rms=2.86117 A, Iac_rms=11.4447 A, Isec_rms=45.7787 A, Iwinding_rms=45.7787 A, Iout=41.2153 A, Pout=4141.97 W, Pac=4141.97 W.
- Checks: all boolean checks passed = True; power_balance_relative_error=0; current_quadrature_identity_relative_error=0.
- Warnings:
  - Illustrative synthetic parameters only (not LLC16K, not a real converter design, not simulation or experiment data).
  - Ideal L0 FHA ignores harmonics, dead time, parasitic capacitance, SR/diode drops, losses, saturation and mode switching; not a design release.
  - Heavy-load (Q=1) capacitive boundary illustration; Q is defined here as Zr/R_ac.

#### 6. `structure_llc16k_illustrative_fseed_125khz` (computed)

- Purpose: Static-structure-derived half-bridge/center-tapped inputs at the model f_seed = 125 kHz, R_load = R_o = 1.425 ohm (Q = 0.5538): ideal FHA gives |H| = 1.1087, Vo = 11.8409 V (normalized n*Vo/Vin = 0.5544), inductive. The model V_set parameter is 12.1092 V, so ideal FHA does not match V_set at f_seed; this is expected because losses, SR drops, dead time and harmonics are omitted and is not a validation finding.
- Inputs: Lr=3.44388e-06 H, Lm=1.22388e-05 H, Cr=3.3e-07 F, n=2.24723, Vin=48 V, R_load=1.425 ohm, fsw=125000 Hz, half_bridge/center_tapped.
- Outputs: |H|=1.10872 (0.89641 dB), phase H=12.6648 deg, n*Vo/Vin=0.554358, Vo=11.8409 V, Z_in=4.26317+1.43356j ohm (phase 18.5861 deg, inductive), Ir_rms=4.80409 A, Im_rms=2.4923 A, Iac_rms=4.10703 A, Isec_rms=9.22943 A, Iwinding_rms=6.52619 A, Iout=8.30941 A, Pout=98.391 W, Pac=98.391 W.
- Checks: all boolean checks passed = True; power_balance_relative_error=2.88865e-16; current_quadrature_identity_relative_error=1.53935e-16.
- Warnings:
  - Illustrative inputs mapped read-only from static text of LLC16K.plecs via artifacts/plecs_llc16k_structure.json (schema plecs_llc16k_structure_v013, read_only=true, simulation_executed=false, executed=false); these are NOT PLECS simulation results and no PLECS RPC/simulation was run.
  - Topology mapping is an assumption: half_bridge input (+/-Vin/2) and ideal center_tapped rectifier with n = Np/Ns_half = na3 = 2.2472258528; T1 n=[1, 0.4449931006, 0.4462513351] (nb3 differs by ~0.28%) and n_eq=2.194927 is a comparison-only value per the model comment.
  - Ideal FHA ignores R_pri/QH/QL, R_wp/R_ws winding resistance, SR Rweak/Ron and diode drops, dead time t_dead, snubbers, Coss, L_sc, core loss/saturation, controller and mode switching; R_load=R_o=1.425 ohm is the steady load (Step_R/R_extra transient branch excluded).
  - Screening illustration only: do not treat as expected PLECS waveforms, efficiency, V_set regulation or hardware release (NOT_RELEASED).
  - Ideal FHA Vo at f_seed = 11.8409 V vs model V_set = 12.1092 V; difference -0.2683 V is an idealization gap, not a PLECS comparison.

#### 7. `structure_llc16k_illustrative_at_fr` (computed)

- Purpose: At fsw = fr = 149.2929 kHz: |H| = 1 exactly, phase 0, normalized DC gain = k_inv = 0.5 (half bridge), Vo = Vin/(2n) = 10.6798 V. Input impedance is inductive because of Lm || R_ac.
- Inputs: Lr=3.44388e-06 H, Lm=1.22388e-05 H, Cr=3.3e-07 F, n=2.24723, Vin=48 V, R_load=1.425 ohm, fsw=149293 Hz, half_bridge/center_tapped.
- Outputs: |H|=1 (0 dB), phase H=8.72417e-15 deg, n*Vo/Vin=0.5, Vo=10.6798 V, Z_in=4.63621+2.35562j ohm (phase 26.9348 deg, inductive), Ir_rms=4.15504 A, Im_rms=1.88213 A, Iac_rms=3.70431 A, Isec_rms=8.32443 A, Iwinding_rms=5.88626 A, Iout=7.49462 A, Pout=80.0413 W, Pac=80.0413 W.
- Checks: all boolean checks passed = True; power_balance_relative_error=3.55088e-16; current_quadrature_identity_relative_error=0.
- Warnings:
  - Illustrative inputs mapped read-only from static text of LLC16K.plecs via artifacts/plecs_llc16k_structure.json (schema plecs_llc16k_structure_v013, read_only=true, simulation_executed=false, executed=false); these are NOT PLECS simulation results and no PLECS RPC/simulation was run.
  - Topology mapping is an assumption: half_bridge input (+/-Vin/2) and ideal center_tapped rectifier with n = Np/Ns_half = na3 = 2.2472258528; T1 n=[1, 0.4449931006, 0.4462513351] (nb3 differs by ~0.28%) and n_eq=2.194927 is a comparison-only value per the model comment.
  - Ideal FHA ignores R_pri/QH/QL, R_wp/R_ws winding resistance, SR Rweak/Ron and diode drops, dead time t_dead, snubbers, Coss, L_sc, core loss/saturation, controller and mode switching; R_load=R_o=1.425 ohm is the steady load (Step_R/R_extra transient branch excluded).
  - Screening illustration only: do not treat as expected PLECS waveforms, efficiency, V_set regulation or hardware release (NOT_RELEASED).

#### 8. `structure_llc16k_illustrative_fmin_114679` (computed)

- Purpose: At the model f_min = 114.6789 kHz (fn = 0.7681): ideal FHA gives |H| = 1.1668, Vo = 12.4608 V, inductive. f_min is a static parameter of the model; its control meaning was not waveform-verified.
- Inputs: Lr=3.44388e-06 H, Lm=1.22388e-05 H, Cr=3.3e-07 F, n=2.24723, Vin=48 V, R_load=1.425 ohm, fsw=114679 Hz, half_bridge/center_tapped.
- Outputs: |H|=1.16676 (1.33964 dB), phase H=20.173 deg, n*Vo/Vin=0.58338, Vo=12.4608 V, Z_in=4.05775+0.959939j ohm (phase 13.3097 deg, inductive), Ir_rms=5.18199 A, Im_rms=2.85883 A, Iac_rms=4.32205 A, Isec_rms=9.71262 A, Iwinding_rms=6.86786 A, Iout=8.74443 A, Pout=108.963 W, Pac=108.963 W.
- Checks: all boolean checks passed = True; power_balance_relative_error=1.30419e-16; current_quadrature_identity_relative_error=2.64605e-16.
- Warnings:
  - Illustrative inputs mapped read-only from static text of LLC16K.plecs via artifacts/plecs_llc16k_structure.json (schema plecs_llc16k_structure_v013, read_only=true, simulation_executed=false, executed=false); these are NOT PLECS simulation results and no PLECS RPC/simulation was run.
  - Topology mapping is an assumption: half_bridge input (+/-Vin/2) and ideal center_tapped rectifier with n = Np/Ns_half = na3 = 2.2472258528; T1 n=[1, 0.4449931006, 0.4462513351] (nb3 differs by ~0.28%) and n_eq=2.194927 is a comparison-only value per the model comment.
  - Ideal FHA ignores R_pri/QH/QL, R_wp/R_ws winding resistance, SR Rweak/Ron and diode drops, dead time t_dead, snubbers, Coss, L_sc, core loss/saturation, controller and mode switching; R_load=R_o=1.425 ohm is the steady load (Step_R/R_extra transient branch excluded).
  - Screening illustration only: do not treat as expected PLECS waveforms, efficiency, V_set regulation or hardware release (NOT_RELEASED).

#### 9. `structure_llc16k_illustrative_fmax_155000` (computed)

- Purpose: At the model f_max = 155 kHz (fn = 1.0382, above resonance): ideal FHA gives |H| = 0.9793, Vo = 10.4583 V, inductive.
- Inputs: Lr=3.44388e-06 H, Lm=1.22388e-05 H, Cr=3.3e-07 F, n=2.24723, Vin=48 V, R_load=1.425 ohm, fsw=155000 Hz, half_bridge/center_tapped.
- Outputs: |H|=0.979253 (-0.1821 dB), phase H=-2.33261 deg, n*Vo/Vin=0.489627, Vo=10.4583 V, Z_in=4.70601+2.54549j ohm (phase 28.409 deg, inductive), Ir_rms=4.03855 A, Im_rms=1.77522 A, Iac_rms=3.62746 A, Isec_rms=8.15173 A, Iwinding_rms=5.76414 A, Iout=7.33913 A, Pout=76.7546 W, Pac=76.7546 W.
- Checks: all boolean checks passed = True; power_balance_relative_error=3.70293e-16; current_quadrature_identity_relative_error=0.
- Warnings:
  - Illustrative inputs mapped read-only from static text of LLC16K.plecs via artifacts/plecs_llc16k_structure.json (schema plecs_llc16k_structure_v013, read_only=true, simulation_executed=false, executed=false); these are NOT PLECS simulation results and no PLECS RPC/simulation was run.
  - Topology mapping is an assumption: half_bridge input (+/-Vin/2) and ideal center_tapped rectifier with n = Np/Ns_half = na3 = 2.2472258528; T1 n=[1, 0.4449931006, 0.4462513351] (nb3 differs by ~0.28%) and n_eq=2.194927 is a comparison-only value per the model comment.
  - Ideal FHA ignores R_pri/QH/QL, R_wp/R_ws winding resistance, SR Rweak/Ron and diode drops, dead time t_dead, snubbers, Coss, L_sc, core loss/saturation, controller and mode switching; R_load=R_o=1.425 ohm is the steady load (Step_R/R_extra transient branch excluded).
  - Screening illustration only: do not treat as expected PLECS waveforms, efficiency, V_set regulation or hardware release (NOT_RELEASED).

#### 10. `structure_llc16k_illustrative_light_load_4x` (computed)

- Purpose: At f_seed = 125 kHz with R_load = 4*R_o = 5.7 ohm (Q drops from 0.5538 to 0.1385): ideal FHA gain rises to 1.1346 (Vo = 12.1171 V) and the input stays inductive. Illustrates FHA load sensitivity only.
- Inputs: Lr=3.44388e-06 H, Lm=1.22388e-05 H, Cr=3.3e-07 F, n=2.24723, Vin=48 V, R_load=5.7 ohm, fsw=125000 Hz, half_bridge/center_tapped.
- Outputs: |H|=1.13458 (1.09667 dB), phase H=3.21542 deg, n*Vo/Vin=0.567288, Vo=12.1171 V, Z_in=3.38542+7.06411j ohm (phase 64.3943 deg, inductive), Ir_rms=2.75838 A, Im_rms=2.55043 A, Iac_rms=1.05071 A, Isec_rms=2.36117 A, Iwinding_rms=1.6696 A, Iout=2.1258 A, Pout=25.7585 W, Pac=25.7585 W.
- Checks: all boolean checks passed = True; power_balance_relative_error=1.37924e-16; current_quadrature_identity_relative_error=3.50198e-16.
- Warnings:
  - Illustrative inputs mapped read-only from static text of LLC16K.plecs via artifacts/plecs_llc16k_structure.json (schema plecs_llc16k_structure_v013, read_only=true, simulation_executed=false, executed=false); these are NOT PLECS simulation results and no PLECS RPC/simulation was run.
  - Topology mapping is an assumption: half_bridge input (+/-Vin/2) and ideal center_tapped rectifier with n = Np/Ns_half = na3 = 2.2472258528; T1 n=[1, 0.4449931006, 0.4462513351] (nb3 differs by ~0.28%) and n_eq=2.194927 is a comparison-only value per the model comment.
  - Ideal FHA ignores R_pri/QH/QL, R_wp/R_ws winding resistance, SR Rweak/Ron and diode drops, dead time t_dead, snubbers, Coss, L_sc, core loss/saturation, controller and mode switching; R_load=R_o=1.425 ohm is the steady load (Step_R/R_extra transient branch excluded).
  - Screening illustration only: do not treat as expected PLECS waveforms, efficiency, V_set regulation or hardware release (NOT_RELEASED).

#### 11. `structure_llc16k_illustrative_heavy_load_half_capacitive` (computed)

- Purpose: At f_seed = 125 kHz with R_load = 0.5*R_o = 0.7125 ohm (Q doubles to 1.1076): ideal FHA gain falls to 1.0365 (Vo = 11.0696 V) and the input impedance becomes capacitive (ZVS phase criterion not met). Illustrates load-dependent region behavior only.
- Inputs: Lr=3.44388e-06 H, Lm=1.22388e-05 H, Cr=3.3e-07 F, n=2.24723, Vin=48 V, R_load=0.7125 ohm, fsw=125000 Hz, half_bridge/center_tapped.
- Outputs: |H|=1.0365 (0.311361 dB), phase H=24.2005 deg, n*Vo/Vin=0.518248, Vo=11.0696 V, Z_in=2.67067-0.343154j ohm (phase -7.32179 deg, capacitive), Ir_rms=8.02471 A, Im_rms=2.32995 A, Iac_rms=7.67902 A, Isec_rms=17.2565 A, Iwinding_rms=12.2022 A, Iout=15.5363 A, Pout=171.981 W, Pac=171.981 W.
- Checks: all boolean checks passed = True; power_balance_relative_error=1.65261e-16; current_quadrature_identity_relative_error=4.41358e-16.
- Warnings:
  - Illustrative inputs mapped read-only from static text of LLC16K.plecs via artifacts/plecs_llc16k_structure.json (schema plecs_llc16k_structure_v013, read_only=true, simulation_executed=false, executed=false); these are NOT PLECS simulation results and no PLECS RPC/simulation was run.
  - Topology mapping is an assumption: half_bridge input (+/-Vin/2) and ideal center_tapped rectifier with n = Np/Ns_half = na3 = 2.2472258528; T1 n=[1, 0.4449931006, 0.4462513351] (nb3 differs by ~0.28%) and n_eq=2.194927 is a comparison-only value per the model comment.
  - Ideal FHA ignores R_pri/QH/QL, R_wp/R_ws winding resistance, SR Rweak/Ron and diode drops, dead time t_dead, snubbers, Coss, L_sc, core loss/saturation, controller and mode switching; R_load=R_o=1.425 ohm is the steady load (Step_R/R_extra transient branch excluded).
  - Screening illustration only: do not treat as expected PLECS waveforms, efficiency, V_set regulation or hardware release (NOT_RELEASED).
  - Capacitive-region load illustration; not a statement about the real LLC16K prototype at heavy load.

#### 12. `structure_llc16k_illustrative_fsw_for_vset_fha_only` (computed)

- Purpose: FHA-only numerical inversion on the below-resonance inductive branch for the model V_set parameter (12.109183 V): fsw = 120380.8724 Hz (fn = 0.80634), |H| = 1.13384, inductive. This is an ideal-model arithmetic root, not a controller frequency command, not a PLECS run and not evidence that the real prototype regulates at this frequency.
- Inputs: Lr=3.44388e-06 H, Lm=1.22388e-05 H, Cr=3.3e-07 F, n=2.24723, Vin=48 V, R_load=1.425 ohm, fsw=120381 Hz, half_bridge/center_tapped.
- Outputs: |H|=1.13384 (1.09101 dB), phase H=15.8083 deg, n*Vo/Vin=0.566918, Vo=12.1092 V, Z_in=4.17528+1.22945j ohm (phase 16.4076 deg, inductive), Ir_rms=4.96437 A, Im_rms=2.64656 A, Iac_rms=4.20009 A, Isec_rms=9.43854 A, Iwinding_rms=6.67406 A, Iout=8.49767 A, Pout=102.9 W, Pac=102.9 W.
- Checks: all boolean checks passed = True; power_balance_relative_error=1.38104e-16; current_quadrature_identity_relative_error=7.20777e-16.
- Warnings:
  - Illustrative inputs mapped read-only from static text of LLC16K.plecs via artifacts/plecs_llc16k_structure.json (schema plecs_llc16k_structure_v013, read_only=true, simulation_executed=false, executed=false); these are NOT PLECS simulation results and no PLECS RPC/simulation was run.
  - Topology mapping is an assumption: half_bridge input (+/-Vin/2) and ideal center_tapped rectifier with n = Np/Ns_half = na3 = 2.2472258528; T1 n=[1, 0.4449931006, 0.4462513351] (nb3 differs by ~0.28%) and n_eq=2.194927 is a comparison-only value per the model comment.
  - Ideal FHA ignores R_pri/QH/QL, R_wp/R_ws winding resistance, SR Rweak/Ron and diode drops, dead time t_dead, snubbers, Coss, L_sc, core loss/saturation, controller and mode switching; R_load=R_o=1.425 ohm is the steady load (Step_R/R_extra transient branch excluded).
  - Screening illustration only: do not treat as expected PLECS waveforms, efficiency, V_set regulation or hardware release (NOT_RELEASED).
  - FHA-only root of Vo(fsw) = V_set on the below-resonance branch; controller dynamics, mode transitions, losses and measurements are not modeled.

#### 13. `rejected_negative_lr_input` (rejected)

- Purpose: Strict validation: negative Lr is rejected with ValueError before any gain is computed; no numeric outputs are recorded.
- Rejected with `ValueError`: `lr_h must be a positive finite number, got -1e-06`; outputs = null.
- Warnings:
  - Deliberate invalid-input example: negative lr_h = -1e-6 H; captured ValueError is recorded verbatim and no results are fabricated.

## Sweep: gain / region trend (illustrative synthetic full-bridge)

- `sweep_full_bridge_illustrative_gain_trend`: Illustrative synthetic full-bridge set (R_load = 12.5 ohm, Q = 0.1951), not LLC16K and not simulation data.
- Discrete sweep maximum |H|=2.46483 at fn=0.450 (fsw=22648.15 Hz), between fp/fr=0.40825 and 1; the discrete grid is coarse so this is not an exact peak location.

| fsw_hz | fn | gain_magnitude | gain_phase_deg | output_voltage_v | input_impedance_phase_deg | operating_region | resonant_current_rms_a | secondary_winding_current_rms_a | output_power_w |
|---|---|---|---|---|---|---|---|---|---|
| 15098.8 | 0.3 | 0.846654 | 149.936 | 84.6654 | -76.2456 | capacitive | 6.69742 | 7.52317 | 573.458 |
| 17615.2 | 0.35 | 1.53147 | 131.498 | 153.147 | -60.3463 | capacitive | 10.5308 | 13.6083 | 1876.33 |
| 20131.7 | 0.4 | 2.4232 | 96.9591 | 242.32 | -28.2713 | capacitive | 14.8108 | 21.532 | 4697.53 |
| 22648.1 | 0.45 | 2.46483 | 58.4397 | 246.483 | 7.86383 | inductive | 13.6243 | 21.9019 | 4860.31 |
| 25164.6 | 0.5 | 2.01778 | 36.1853 | 201.778 | 27.818 | inductive | 10.2263 | 17.9295 | 3257.15 |
| 30197.5 | 0.6 | 1.47667 | 17.8935 | 147.667 | 41.7705 | inductive | 6.4948 | 13.1213 | 1744.43 |
| 35230.4 | 0.7 | 1.24302 | 10.1751 | 124.302 | 45.5024 | inductive | 4.89724 | 11.0452 | 1236.09 |
| 40263.4 | 0.8 | 1.12129 | 5.64854 | 112.129 | 46.3879 | inductive | 4.04916 | 9.96352 | 1005.83 |
| 45296.3 | 0.9 | 1.04824 | 2.47407 | 104.824 | 46.2495 | inductive | 3.52985 | 9.31446 | 879.054 |
| 50329.2 | 1 | 1 | -5.14959e-15 | 100 | 45.7157 | inductive | 3.18158 | 8.88577 | 800 |
| 55362.1 | 1.1 | 0.965828 | -2.06121 | 96.5828 | 45.0482 | inductive | 2.93302 | 8.58212 | 746.26 |
| 60395.1 | 1.2 | 0.940275 | -3.85617 | 94.0275 | 44.3673 | inductive | 2.74736 | 8.35506 | 707.293 |
| 65428 | 1.3 | 0.920301 | -5.46761 | 92.0301 | 43.7301 | inductive | 2.60372 | 8.17758 | 677.564 |
| 75493.8 | 1.5 | 0.89052 | -8.32326 | 89.052 | 42.6771 | inductive | 2.39622 | 7.91296 | 634.421 |
| 100658 | 2 | 0.842716 | -14.275 | 84.2716 | 41.4169 | inductive | 2.10371 | 7.48818 | 568.136 |

Sweep checks: `peak_gain_found`=True, `peak_between_fp_and_fr`=True, `peak_above_unity`=True, `gain_at_fr_is_one`=True, `gain_falls_above_fr_in_sweep`=True, `all_points_finite`=True.

## Summary

- Examples: total=13, computed=12, rejected=1; all_boolean_checks_passed=True; all_outputs_finite=True.
- Sweeps: count=1, points=15, checks_passed=True.
- Structure-derived examples are simulation results: False.
- All computed examples recompute from their recorded inputs via planarmag.analytical.llc.llc_fha_point.
- Structure-derived examples are illustrative mappings of static model text, not PLECS outputs; PLECS live simulation remains UNVERIFIED/FAILED per AGENTS.md.

## Limitations

- Ideal L0 First Harmonic Approximation only: square-wave voltages and rectifier currents are replaced by their fundamental components; harmonics are ignored.
- No dead time, switch output capacitance (Coss) or other parasitic capacitance, resonant-capacitor ESR, winding or switch/SR (synchronous rectifier) conduction loss, diode forward drop, leakage inductance or gate-drive timing is modeled; output power is the ideal R_load power only.
- No core saturation, nonlinear magnetizing inductance, core loss, thermal coupling, light-load burst/skip or other mode switching, frequency clamp, controller dynamics or startup/transient behavior is modeled.
- Primary-side ZVS is judged only by the sign of Im(Z_in) (inductive phase criterion); this is not a complete ZVS, loss or thermal verification.
- FHA gain deviates from time-domain LLC behavior away from resonance, at light load and in the capacitive region; it is not a PLECS waveform reproduction, not a converged simulation, not experimental validation and not a hardware design release (hardware remains NOT_RELEASED).
- LLC16K-derived examples use values parsed read-only from static .plecs text (artifacts/plecs_llc16k_structure.json, simulation_executed=false); no PLECS RPC or simulation was run for this artifact and these numbers must not be presented as LLC16K simulation results, waveform predictions or design sign-off.
- The rejected example is a deliberate input-validation demonstration and carries no numeric outputs.

## Reproduction

```powershell
python -m unittest tests.test_llc_analytical -v
```
