# Data Files

Input data for the FBW-MT reproducibility scripts.

## Naming Convention

Files are prefixed by their origin:

| Prefix | Source |
|--------|--------|
| `ansys_` | ANSYS Maxwell / Simplorer FEA simulations |
| `exp_` | Experimental measurements (oscilloscope, LRC analyzer, power analyzer, thermal) |
| `opt_` | Design optimizer sweep results |
| `lit_` | Literature review database |
| `mat_` | Material parameters |

## ANSYS Maxwell FEA Simulations (`ansys_`)

| File | Description | Used by |
|------|-------------|---------|
| `ansys_fr_vs_freq_fbw.tab` | FBW winding AC loss vs frequency + copper thickness | fig09 |
| `ansys_fr_vs_freq_int.tab` | INT winding AC loss vs frequency + copper thickness | fig09 |
| `ansys_gap_sweep_fbw_800kHz.tab` | FBW fringing loss vs air gap @ 800 kHz | fig13 |
| `ansys_gap_sweep_int_800kHz.tab` | INT fringing loss vs air gap @ 800 kHz | fig13 |
| `ansys_core_loss_xczc_total.tab` | Total core loss vs (xc, zc) geometry sweep | fig37 |
| `ansys_core_loss_xczc_leg.tab` | Core-leg loss vs (xc, zc) geometry sweep | fig37 |
| `ansys_interl_nonint.csv` | J(distance): non-interleaved winding | fig_interleaving_currents |
| `ansys_interl_fullint.csv` | J(distance): fully interleaved winding | fig_interleaving_currents |
| `ansys_interl_fti.csv` | J(distance): field-balanced (FTI) winding | fig_interleaving_currents |
| `ansys_interl_fti2s.csv` | J(distance): FTI two-sided winding | -- |
| `ansys_gap_sweep_fbw.tab` | FBW fringing loss vs air gap (multi-freq) | -- |
| `ansys_gap_sweep_int.tab` | INT fringing loss vs air gap (multi-freq) | -- |
| `ansys_freq_sweep_fbw.tab` | FBW winding loss frequency sweep | -- |
| `ansys_freq_sweep_int.tab` | INT winding loss frequency sweep | -- |
| `ansys_calibration_run_a.tab` | Core loss calibration data | -- |

## Experimental Measurements (`exp_`)

| File | Description | Used by |
|------|-------------|---------|
| `exp_lrc_dut1_int.csv` | LRC impedance: DUT1, interleaved | fig11 |
| `exp_lrc_dut1_fbw.csv` | LRC impedance: DUT1, field-balanced | fig11 |
| `exp_lrc_dut2_int.csv` | LRC impedance: DUT2, interleaved | fig11 |
| `exp_lrc_dut2_fbw.csv` | LRC impedance: DUT2, field-balanced | fig11 |
| `exp_lrc_dut3_int.csv` | LRC impedance: DUT3, interleaved | -- |
| `exp_lrc_dut3_fbw.csv` | LRC impedance: DUT3, field-balanced | -- |
| `exp_scope_llc_800kHz.csv` | Oscilloscope: LLC converter @ 800 kHz | fig26 |
| `exp_scope_llc_1MHz.csv` | Oscilloscope: LLC converter @ 1 MHz | fig26 |
| `exp_scope_llcv2_vmin.csv` | Oscilloscope: Design 2 @ Vmin (720 V) | fig31 |
| `exp_scope_llcv2_vnom.csv` | Oscilloscope: Design 2 @ Vnom (800 V) | fig31 |
| `exp_scope_llcv2_vmax.csv` | Oscilloscope: Design 2 @ Vmax (920 V) | fig31 |
| `exp_thermal_llc.csv` | Thermal transient measurements | fig28 |
| `exp_efficiency_llcv2_load.csv` | Design 2 efficiency: load sweep | fig32 |
| `exp_efficiency_llcv2_freq.csv` | Design 2 efficiency: frequency sweep | fig32 |
| `exp_efficiency_llc.csv` | Design 1 efficiency data | -- |
| `exp_all_v3.csv` | Extended experimental dataset | -- |

## Design Optimizer Results (`opt_`)

| File | Description | Used by |
|------|-------------|---------|
| `opt_sweep_results_fbw.tab` | 25K-row FBW Pareto sweep subset | fig18, fig21 |
| `opt_sweep_results_int.tab` | 25K-row INT Pareto sweep subset | fig21 |

## Material Parameters (`mat_`)

| File | Description | Used by |
|------|-------------|---------|
| `mat_steinmetz_dmr59.csv` | Steinmetz parameters vs temperature (DMR59) | fig17, fig37, design.py |
| `mat_core_loss_lookup.csv` | Core loss lookup table (all materials, T74) | fig41 |

## Literature Review (`lit_`)

| File | Description | Used by |
|------|-------------|---------|
| `lit_soa_database.csv` | 143-entry state-of-the-art database with DOIs | fig34 |
