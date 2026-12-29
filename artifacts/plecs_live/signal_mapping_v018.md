# LLC16K PLECS 53-column signal mapping (V0.1.8, read-only)

- Schema: `plecs_signal_mapping_v018`; generated: 2026-12-29T05:25:22+00:00; status: `MAPPED_ALL_COLUMNS_READ_ONLY_OFFLINE`
- Hardware: `NOT_RELEASED`; V0.1.7 waveform status: `UNVERIFIED_LIVE_PARTIAL_WAVEFORM` / `PARTIAL_WINDOW_SIMULATION_UNVERIFIED`
- No RPC/PLECS call, no model modification, no registry/preferences change; old artifacts untouched.

## Summary

- Columns mapped: **53 / 53**; unknown: **0**
- Value-corroborated (structure + exact value): **7** columns: signal_17, signal_19, signal_34, signal_38, signal_40, signal_43, signal_45
- Structural-only, zero-consistent: **46** columns
- Confidence counts: `CONFIRMED_STRUCTURAL_AND_VALUE`=7, `STRUCTURAL_ORDER_ZERO_CONSISTENT`=46

## Sources

- `model`: `C:\Users\19863\Desktop\AHB\100W半桥同步整流LLC\V1.6_样机验证\R1.6K_四层同板评审\04_PLECS\LLC16K.plecs`; sha256 `8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7`; size 100882 B
- `structure_json`: `C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\plecs_llc16k_structure.json`; sha256 `19dae52500ddd0ceee3417030e7114410bb4f9acf85fe836480efa7e290e3b16`; size 157822 B
- `waveform_csv_v017`: `C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\plecs_live\llc16k_waveforms_local_v017.csv`; sha256 `6e2b061a9659ae978d2c00907a3ceb0b5a859b98b2dc5ab0a94cd91addcf9246`; size 139849 B
- `summary_v017`: `C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\plecs_live\llc_sim_local_summary_v017.json`; sha256 `d464564125f10d92df869420f61471b96de5888700e4c1441f416794cc969167`; size 33813 B; status `UNVERIFIED_LIVE_PARTIAL_WAVEFORM`
- `run_v017`: `C:\Users\19863\Desktop\AHB\平面变压器自动化设计仿真平台\PlanarMag-Design-OS\artifacts\plecs_live\llc_sim_run_local_v017.json`; sha256 `5781b253059459743684ec1f6535b5930b9f3310c3a96999ca3170a51a09abc2`; size 84837 B; status `UNVERIFIED`

## Output interface (Output Index order 1 → 3)

| Output Index | Output component | Source | Source port/terminal | Width | Columns |
|---:|---|---|---|---:|---|
| 1 | Out | Measurements (PlecsProbe) | 1 | 12 | 1–12 |
| 2 | Logic | Startup_SR (CScript) | 7 | 34 | 13–46 |
| 3 | Thermal | ThermalInputs (PlecsProbe) | 1 | 7 | 47–53 |

Sum of Output widths = 53; V0.1.7 CSV signal columns = 53; match = True.

## 53-column mapping table

| Col | CSV header | Output (Index) | Source | Signal / lane | Confidence | Key evidence |
|---:|---|---|---|---|---|---|
| 1 | signal_1 | Out (1) | PlecsProbe Measurements #1 | `Lr.Inductor current` | STRUCTURAL (zero-consistent) | probe line 878; conn line 3575; observed constant_zero |
| 2 | signal_2 | Out (1) | PlecsProbe Measurements #2 | `Lm.Inductor current` | STRUCTURAL (zero-consistent) | probe line 883; conn line 3575; observed constant_zero |
| 3 | signal_3 | Out (1) | PlecsProbe Measurements #3 | `Bleed.Resistor voltage` | STRUCTURAL (zero-consistent) | probe line 888; conn line 3575; observed constant_zero |
| 4 | signal_4 | Out (1) | PlecsProbe Measurements #4 | `Cr.Capacitor voltage` | STRUCTURAL (zero-consistent) | probe line 893; conn line 3575; observed constant_zero |
| 5 | signal_5 | Out (1) | PlecsProbe Measurements #5 | `QL.Device voltage` | STRUCTURAL (zero-consistent) | probe line 898; conn line 3575; observed constant_zero |
| 6 | signal_6 | Out (1) | PlecsProbe Measurements #6 | `Lm.Inductor voltage` | STRUCTURAL (zero-consistent) | probe line 903; conn line 3575; observed constant_zero |
| 7 | signal_7 | Out (1) | PlecsProbe Measurements #7 | `RwA.Resistor current` | STRUCTURAL (zero-consistent) | probe line 908; conn line 3575; observed constant_zero |
| 8 | signal_8 | Out (1) | PlecsProbe Measurements #8 | `RwB.Resistor current` | STRUCTURAL (zero-consistent) | probe line 913; conn line 3575; observed constant_zero |
| 9 | signal_9 | Out (1) | PlecsProbe Measurements #9 | `V_dc.Source current` | STRUCTURAL (zero-consistent) | probe line 918; conn line 3575; observed constant_zero |
| 10 | signal_10 | Out (1) | PlecsProbe Measurements #10 | `SR_A.MOSFET voltage` | STRUCTURAL (zero-consistent) | probe line 923; conn line 3575; observed constant_zero |
| 11 | signal_11 | Out (1) | PlecsProbe Measurements #11 | `SR_B.MOSFET voltage` | STRUCTURAL (zero-consistent) | probe line 928; conn line 3575; observed constant_zero |
| 12 | signal_12 | Out (1) | PlecsProbe Measurements #12 | `Step_R.Resistor current` | STRUCTURAL (zero-consistent) | probe line 933; conn line 3575; observed constant_zero |
| 13 | signal_13 | Logic (2) | CScript Startup_SR out[7][0] | `S(16)` — gh_high_side_gate_drive_state | STRUCTURAL (zero-consistent) | OutputFcn 7,0; term 9; observed constant_zero |
| 14 | signal_14 | Logic (2) | CScript Startup_SR out[7][1] | `S(17)` — gl_low_side_gate_drive_state | STRUCTURAL (zero-consistent) | OutputFcn 7,1; term 9; observed constant_zero |
| 15 | signal_15 | Logic (2) | CScript Startup_SR out[7][2] | `S(20)` — sr_a_drive_state | STRUCTURAL (zero-consistent) | OutputFcn 7,2; term 9; observed constant_zero |
| 16 | signal_16 | Logic (2) | CScript Startup_SR out[7][3] | `S(28)` — sr_b_drive_state | STRUCTURAL (zero-consistent) | OutputFcn 7,3; term 9; observed constant_zero |
| 17 | signal_17 | Logic (2) | CScript Startup_SR out[7][4] | `F/1e5` — switching_frequency_f_over_100khz | CONFIRMED (structure+value) | OutputFcn 7,4; term 9; observed single_step_at_index_1; exact value match |
| 18 | signal_18 | Logic (2) | CScript Startup_SR out[7][5] | `LOCK` — fault_latch_code | STRUCTURAL (zero-consistent) | OutputFcn 7,5; term 9; observed constant_zero |
| 19 | signal_19 | Logic (2) | CScript Startup_SR out[7][6] | `REF` — voltage_reference | CONFIRMED (structure+value) | OutputFcn 7,6; term 9; observed single_step_at_index_1; exact value match |
| 20 | signal_20 | Logic (2) | CScript Startup_SR out[7][7] | `HOLD` — hold_alias_of_vdet | STRUCTURAL (zero-consistent) | OutputFcn 7,7; term 9; observed constant_zero |
| 21 | signal_21 | Logic (2) | CScript Startup_SR out[7][8] | `CUT` — cut_flag | STRUCTURAL (zero-consistent) | OutputFcn 7,8; term 9; observed constant_zero |
| 22 | signal_22 | Logic (2) | CScript Startup_SR out[7][9] | `SKIP` — oc_skip_flag | STRUCTURAL (zero-consistent) | OutputFcn 7,9; term 9; observed constant_zero |
| 23 | signal_23 | Logic (2) | CScript Startup_SR out[7][10] | `S(38)` — peak_abs_resonant_current | STRUCTURAL (zero-consistent) | OutputFcn 7,10; term 9; observed constant_zero |
| 24 | signal_24 | Logic (2) | CScript Startup_SR out[7][11] | `S(39)` — time_of_peak_abs_resonant_current | STRUCTURAL (zero-consistent) | OutputFcn 7,11; term 9; observed constant_zero |
| 25 | signal_25 | Logic (2) | CScript Startup_SR out[7][12] | `S(40)` — max_output_voltage | STRUCTURAL (zero-consistent) | OutputFcn 7,12; term 9; observed constant_zero |
| 26 | signal_26 | Logic (2) | CScript Startup_SR out[7][13] | `S(41)` — time_of_max_output_voltage | STRUCTURAL (zero-consistent) | OutputFcn 7,13; term 9; observed constant_zero |
| 27 | signal_27 | Logic (2) | CScript Startup_SR out[7][14] | `S(42)` — telemetry_s42_max_neg_min_in2_in3 | STRUCTURAL (zero-consistent) | OutputFcn 7,14; term 9; observed constant_zero |
| 28 | signal_28 | Logic (2) | CScript Startup_SR out[7][15] | `S(43)` — telemetry_s43_max_in2_in3 | STRUCTURAL (zero-consistent) | OutputFcn 7,15; term 9; observed constant_zero |
| 29 | signal_29 | Logic (2) | CScript Startup_SR out[7][16] | `S(44)` — telemetry_s44_gate_overlap_tick_counter | STRUCTURAL (zero-consistent) | OutputFcn 7,16; term 9; observed constant_zero |
| 30 | signal_30 | Logic (2) | CScript Startup_SR out[7][17] | `S(45)` — min_output_voltage | STRUCTURAL (zero-consistent) | OutputFcn 7,17; term 9; observed constant_zero |
| 31 | signal_31 | Logic (2) | CScript Startup_SR out[7][18] | `S(46)` — max_vdet | STRUCTURAL (zero-consistent) | OutputFcn 7,18; term 9; observed constant_zero |
| 32 | signal_32 | Logic (2) | CScript Startup_SR out[7][19] | `S(47)` — lock_timestamp | STRUCTURAL (zero-consistent) | OutputFcn 7,19; term 9; observed constant_zero |
| 33 | signal_33 | Logic (2) | CScript Startup_SR out[7][20] | `S(48)` — overcurrent_trip_timestamp | STRUCTURAL (zero-consistent) | OutputFcn 7,20; term 9; observed constant_zero |
| 34 | signal_34 | Logic (2) | CScript Startup_SR out[7][21] | `S(73)` — min_output_voltage_after_watch_steady | CONFIRMED (structure+value) | OutputFcn 7,21; term 9; observed constant_nonzero; exact value match |
| 35 | signal_35 | Logic (2) | CScript Startup_SR out[7][22] | `S(74)` — max_output_voltage_after_watch_steady | STRUCTURAL (zero-consistent) | OutputFcn 7,22; term 9; observed constant_zero |
| 36 | signal_36 | Logic (2) | CScript Startup_SR out[7][23] | `S(75)` — max_vds_a | STRUCTURAL (zero-consistent) | OutputFcn 7,23; term 9; observed constant_zero |
| 37 | signal_37 | Logic (2) | CScript Startup_SR out[7][24] | `S(76)` — max_vds_b | STRUCTURAL (zero-consistent) | OutputFcn 7,24; term 9; observed constant_zero |
| 38 | signal_38 | Logic (2) | CScript Startup_SR out[7][25] | `S(77)` — min_load_scaled_after_watch_step | CONFIRMED (structure+value) | OutputFcn 7,25; term 9; observed constant_nonzero; exact value match |
| 39 | signal_39 | Logic (2) | CScript Startup_SR out[7][26] | `S(78)` — max_load_scaled_after_watch_step | STRUCTURAL (zero-consistent) | OutputFcn 7,26; term 9; observed constant_zero |
| 40 | signal_40 | Logic (2) | CScript Startup_SR out[7][27] | `S(79)` — copy_of_s72_period_state | CONFIRMED (structure+value) | OutputFcn 7,27; term 9; observed single_step_at_index_1; exact value match |
| 41 | signal_41 | Logic (2) | CScript Startup_SR out[7][28] | `S(80)` — copy_of_s67_sr_a_reduced_drive_latch | STRUCTURAL (zero-consistent) | OutputFcn 7,28; term 9; observed constant_zero |
| 42 | signal_42 | Logic (2) | CScript Startup_SR out[7][29] | `S(81)` — copy_of_s68_sr_b_reduced_drive_latch | STRUCTURAL (zero-consistent) | OutputFcn 7,29; term 9; observed constant_zero |
| 43 | signal_43 | Logic (2) | CScript Startup_SR out[7][30] | `S(82)` — min_vds_ab | CONFIRMED (structure+value) | OutputFcn 7,30; term 9; observed single_step_at_index_1; exact value match |
| 44 | signal_44 | Logic (2) | CScript Startup_SR out[7][31] | `S(83)` — adc_measurement_state | STRUCTURAL (zero-consistent) | OutputFcn 7,31; term 9; observed constant_zero |
| 45 | signal_45 | Logic (2) | CScript Startup_SR out[7][32] | `S(84)` — not_locked_flag | CONFIRMED (structure+value) | OutputFcn 7,32; term 9; observed single_step_at_index_1; exact value match |
| 46 | signal_46 | Logic (2) | CScript Startup_SR out[7][33] | `S(85)` — copy_of_s50_vdet | STRUCTURAL (zero-consistent) | OutputFcn 7,33; term 9; observed constant_zero |
| 47 | signal_47 | Thermal (3) | PlecsProbe ThermalInputs #1 | `R_in.Resistor current` | STRUCTURAL (zero-consistent) | probe line 2454; conn line 3059; observed constant_zero |
| 48 | signal_48 | Thermal (3) | PlecsProbe ThermalInputs #2 | `Cin_bus.Capacitor voltage` | STRUCTURAL (zero-consistent) | probe line 2459; conn line 3059; observed constant_zero |
| 49 | signal_49 | Thermal (3) | PlecsProbe ThermalInputs #3 | `R_ESR.Resistor current` | STRUCTURAL (zero-consistent) | probe line 2464; conn line 3059; observed constant_zero |
| 50 | signal_50 | Thermal (3) | PlecsProbe ThermalInputs #4 | `R106_ESR.Resistor current` | STRUCTURAL (zero-consistent) | probe line 2469; conn line 3059; observed constant_zero |
| 51 | signal_51 | Thermal (3) | PlecsProbe ThermalInputs #5 | `Cdamp.Capacitor voltage` | STRUCTURAL (zero-consistent) | probe line 2474; conn line 3059; observed constant_zero |
| 52 | signal_52 | Thermal (3) | PlecsProbe ThermalInputs #6 | `Load.Resistor voltage` | STRUCTURAL (zero-consistent) | probe line 2479; conn line 3059; observed constant_zero |
| 53 | signal_53 | Thermal (3) | PlecsProbe ThermalInputs #7 | `Load.Resistor current` | STRUCTURAL (zero-consistent) | probe line 2484; conn line 3059; observed constant_zero |

## Value corroboration (V0.1.7 CSV vs model-derived expectation)

| Col | Signal | Expected start → post | CSV (9g) start / second / last | Summary (full) start / end | Match |
|---:|---|---|---|---|---|
| 17 | signal_17 `F/1e5` | 1.55 → 2.0736386837142513 | 1.55 / 2.07363868 / 2.07363868 | 1.55 / 2.0736386837142513 | YES |
| 19 | signal_19 `REF` | 0 → 12.109182537414966 | 0 / 12.1091825 / 12.1091825 | 0 / 12.109182537414966 | YES |
| 34 | signal_34 `S(73)` | 999 → 999 | 999 / 999 / 999 | 999 / 999 | YES |
| 38 | signal_38 `S(77)` | 999 → 999 | 999 / 999 / 999 | 999 / 999 | YES |
| 40 | signal_40 `S(79)` | 0 → 323 | 0 / 323 / 323 | 0 / 323 | YES |
| 43 | signal_43 `S(82)` | 999 → 0 | 999 / 0 / 0 | 999 / 0 | YES |
| 45 | signal_45 `S(84)` | 0 → 1 | 0 / 1 / 1 | 0 / 1 | YES |

## V0.1.7 CSV shape (descriptive)

- 1001 rows × 54 columns (53 signals + `time_s`); t = 0.0 … 0.0002 s; monotonic=True.
- Pattern counts: {'constant_zero': 46, 'constant_nonzero': 2, 'single_step_at_index_1': 5, 'varying': 0}
- Constant 999: signal_34=999, signal_38=999
- Single step at index 0→1: signal_17 1.55→2.07363868, signal_19 0→12.1091825, signal_40 0→323, signal_43 999→0, signal_45 0→1

## Limitations

- No new PLECS run or RPC call was performed; this mapping is derived from the read-only model text, the V0.1.3 structure JSON and the recorded V0.1.7 CSV/summary.
- 7 of 53 columns are independently corroborated by exact numeric agreement (columns 17, 19, 34, 38, 40, 43, 45); the other 46 columns are structurally mapped and all-zero in the 0-0.2 ms window, so their identity rests on the same ordering rules (Output Index concatenation, probe entry order, OutputFcn lane index) rather than on distinct values.
- The ordering convention (Output Index 1->3 concatenation; PlecsProbe output vector in Probe entry order; CScript output terminal order = OutputFcn port order) is inferred from the model file and confirmed empirically at the block offsets and 7 distinctive lanes; no PLECS documentation or named-output RPC was queried in this read-only round.
- The 0.2 ms window starts at cold start and ends long before drive enable (Pdel=3.222857 ms) and bus ramp start (Bus_Td=8.522857 ms); 46 zero columns are a consequence of that truncated window, not a statement about steady state or model behavior later in the run.
- The V0.1.7 waveforms remain UNVERIFIED for convergence, steady state, energy balance and accuracy; this mapping does not interpret any column as a physical rating or design result. Hardware remains NOT_RELEASED.

