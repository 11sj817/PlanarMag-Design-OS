# Maxwell 3D 2via coupon terminal current / complex power / loss balance audit (V0.1.8)

- Overall status: **`INSUFFICIENT_TERMINAL_EVIDENCE`** / verdict `UNVERIFIED`
- Terminal balance verified: `false` · Hardware: `NOT_RELEASED`
- Generated (UTC): `2026-12-29T06:16:57.555401+00:00` · schema `maxwell_terminal_balance_v018` · read-only `true`
- Scope: Maxwell 3D 2via double-layer copper coupon terminal current / complex power / loss balance evidence audit (existing V0.1.4, V0.1.5, V0.1.6 partial + complete and V0.1.7 low-frequency summaries read-only). Simplified coupon only - NOT a transformer, NOT hardware release.
- Reason: INSUFFICIENT_TERMINAL_EVIDENCE: 9 of 9 solved 2via-coupon cases retain no per-terminal complex current, terminal voltage or terminal complex power data; only SolidLoss->R_ac arithmetic and excitation metadata (peak-phasor convention, terminal_props) exist, so KCL / complex power / loss balance cannot be verified from existing summaries. No DC Conduction case exists.

## Inputs (read-only, SHA-256 verified unchanged)

| Source | Version | Role | Relpath | Status | Cases | Solved | Size (B) | SHA-256 (16) | Unchanged |
|---|---|---|---|---|---|---|---|---|---|
| `v014_100k_live` | V0.1.4 | primary | `artifacts/maxwell_via3d/via3d_live_summary.json` | `UNVERIFIED_LIVE` | 1 | 1 | 38353 | `2d3e225cab5c6a17` | `true` |
| `v015_validation` | V0.1.5 | primary | `artifacts/maxwell_via3d_validation/via3d_validation_summary.json` | `FAILED` | 4 | 1 | 130496 | `ff850b7ad02e4730` | `true` |
| `v016_partial_attempt` | V0.1.6-partial | historical_partial_attempt | `artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json` | `UNVERIFIED_LIVE` | 4 | 2 | 118229 | `6cf97c4273858767` | `true` |
| `v016_complete` | V0.1.6 | primary | `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json` | `VERIFIED_LIVE_BENCHMARK` | 4 | 3 | 137955 | `6b68d517e7d62201` | `true` |
| `v017_lowfreq` | V0.1.7 | primary | `artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json` | `UNVERIFIED_LIVE` | 2 | 2 | 131688 | `39e673d267fa06ff` | `true` |

## Summary

- Summaries scanned: 5/5 found, 5 parsed; all inputs unchanged: `true`
- Case records: 15 total = 9 solved + 4 failed + 2 skipped/not-run; primary sources (V0.1.4/V0.1.5/V0.1.6-complete/V0.1.7): 11 cases / 7 solved
- Distinct solved physical points: 6 (duplicate solved case records: 3)
- Solved cases with terminal currents: 0 · terminal voltages/drop: 0 · terminal complex power: 0 · power phase: 0 · Poynting power: 0 · canonical terminal_evidence block: 0
- Terminal balance verdicts on solved cases: PASS 0 · FAIL 0 · INSUFFICIENT_TERMINAL_EVIDENCE 9
- Peak-phasor arithmetic `R_ac = 2*SolidLoss/I^2`, implied factor k=2 and loss provenance consistent on all solved cases: `true` · DC Conduction cases: 0 · multi-conductor port cases: 0

## Per-case terminal evidence, recomputation and verdict

| Case (source:case_id) | f (kHz) | Mesh (mm) | Solve | R_ac rep. (mΩ) | R_ac recomp. (mΩ) | rel diff | k = R·I²/P | Peak conv. | Terminals? | TB status |
|---|---|---|---|---|---|---|---|---|---|---|
| `v014_100k_live:100k_live` | 100 | 0.2 | `SOLVED` | 2.41633 | 2.41633 | 0 | 2 | `CONSISTENT` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v015_validation:400k_coarse` | 400 | 0.2 | `FAILED` | n/a | n/a | n/a | n/a | `n/a` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v015_validation:100k_fine` | 100 | 0.15 | `FAILED` | n/a | n/a | n/a | n/a | `n/a` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v015_validation:400k_fine` | 400 | 0.15 | `FAILED` | n/a | n/a | n/a | n/a | `n/a` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v015_validation:100k_coarse_repro` | 100 | 0.2 | `SOLVED` | 2.41633 | 2.41633 | 0 | 2 | `CONSISTENT` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v016_partial_attempt:400k_coarse` | 400 | 0.2 | `SOLVED` | 2.56131 | 2.56131 | 0 | 2 | `CONSISTENT` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v016_partial_attempt:100k_fine` | 100 | 0.15 | `SOLVED` | 2.41568 | 2.41568 | 0 | 2 | `CONSISTENT` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v016_partial_attempt:400k_fine` | 400 | 0.15 | `FAILED` | n/a | n/a | n/a | n/a | `n/a` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v016_partial_attempt:100k_coarse_repro` | 100 | 0.2 | `SKIPPED_BUDGET` | n/a | n/a | n/a | n/a | `n/a` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v016_complete:400k_coarse` | 400 | 0.2 | `SOLVED` | 2.56131 | 2.56131 | 0 | 2 | `CONSISTENT` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v016_complete:100k_fine` | 100 | 0.15 | `SOLVED` | 2.41568 | 2.41568 | 0 | 2 | `CONSISTENT` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v016_complete:400k_fine` | 400 | 0.15 | `SOLVED` | 2.56131 | 2.56131 | 0 | 2 | `CONSISTENT` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v016_complete:100k_coarse_repro` | 100 | 0.2 | `SKIPPED_BUDGET` | n/a | n/a | n/a | n/a | `n/a` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v017_lowfreq:100hz_coarse` | 0.1 | 0.2 | `SOLVED` | 2.38699 | 2.38699 | 0 | 2 | `CONSISTENT` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |
| `v017_lowfreq:1khz_coarse_optional` | 1 | 0.2 | `SOLVED` | 2.38699 | 2.38699 | 0 | 2 | `CONSISTENT` | no | `INSUFFICIENT_TERMINAL_EVIDENCE` |

### Per-case details

#### `v014_100k_live:100k_live` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Recomputed: SolidLoss=0.00120816 W, I=1 A, R_ac_reported=0.00241633 Ω, R_ac_recomputed=0.00241633 Ω (rel diff 0), implied k=2, peak convention `CONSISTENT`
- Loss provenance: result=0.00120816 W, raw_points=0.00120816 W, postprocess=0.00120816 W, PyAEDT crosscheck raw=0.00120816 W, max rel diff 0 -> `PASS`
- Terminal evidence available: terminal currents `false`, terminal voltages/drop `false`, terminal complex power `false`, power phase `false`, multi-conductor ports `false`, Poynting power `false`; excitation assignment metadata only (not a measurement): `true`
- Calculator: checks PASS (6): `input_schema_and_units`, `convention_declared`, `values_finite_positive`, `r_loss_recompute`, `loss_vs_reported_resistance`, `peak_rms_convention_consistency`; required NOT_EVALUABLE (4): `kcl_terminal_current_sum`, `terminal_current_magnitude_vs_reference`, `terminal_complex_power_real_vs_solid_loss`, `resistance_from_voltage_vs_loss`
- Calculator recomputed: {"r_loss_from_solid_loss_ohm": 0.002416328138, "implied_factor_k_from_reported_r": 2.0}
- Declared not performed in the summary: terminal current balance / power balance extraction
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v015_validation:400k_coarse` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Not solved (`FAILED`): "runner FAILED at stage 'analyze': RuntimeError: m3d.analyze returned falsy (False)"; no field solution exists, so no terminal quantities can be extracted.
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v015_validation:100k_fine` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Not solved (`FAILED`): "runner FAILED at stage 'analyze': RuntimeError: m3d.analyze returned falsy (False)"; no field solution exists, so no terminal quantities can be extracted.
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v015_validation:400k_fine` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Not solved (`FAILED`): "runner FAILED at stage 'analyze': RuntimeError: m3d.analyze returned falsy (False)"; no field solution exists, so no terminal quantities can be extracted.
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v015_validation:100k_coarse_repro` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Recomputed: SolidLoss=0.00120816 W, I=1 A, R_ac_reported=0.00241633 Ω, R_ac_recomputed=0.00241633 Ω (rel diff 0), implied k=2, peak convention `CONSISTENT`
- Loss provenance: result=0.00120816 W, raw_points=0.00120816 W, postprocess=0.00120816 W, PyAEDT crosscheck raw=0.00120816 W, max rel diff 0 -> `PASS`
- Terminal evidence available: terminal currents `false`, terminal voltages/drop `false`, terminal complex power `false`, power phase `false`, multi-conductor ports `false`, Poynting power `false`; excitation assignment metadata only (not a measurement): `true`
- Calculator: checks PASS (6): `input_schema_and_units`, `convention_declared`, `values_finite_positive`, `r_loss_recompute`, `loss_vs_reported_resistance`, `peak_rms_convention_consistency`; required NOT_EVALUABLE (4): `kcl_terminal_current_sum`, `terminal_current_magnitude_vs_reference`, `terminal_complex_power_real_vs_solid_loss`, `resistance_from_voltage_vs_loss`
- Calculator recomputed: {"r_loss_from_solid_loss_ohm": 0.002416328138, "implied_factor_k_from_reported_r": 2.0}
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v016_partial_attempt:400k_coarse` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Recomputed: SolidLoss=0.00128066 W, I=1 A, R_ac_reported=0.00256131 Ω, R_ac_recomputed=0.00256131 Ω (rel diff 0), implied k=2, peak convention `CONSISTENT`
- Loss provenance: result=0.00128066 W, raw_points=0.00128066 W, postprocess=0.00128066 W, PyAEDT crosscheck raw=0.00128066 W, max rel diff 0 -> `PASS`
- Terminal evidence available: terminal currents `false`, terminal voltages/drop `false`, terminal complex power `false`, power phase `false`, multi-conductor ports `false`, Poynting power `false`; excitation assignment metadata only (not a measurement): `true`
- Calculator: checks PASS (6): `input_schema_and_units`, `convention_declared`, `values_finite_positive`, `r_loss_recompute`, `loss_vs_reported_resistance`, `peak_rms_convention_consistency`; required NOT_EVALUABLE (4): `kcl_terminal_current_sum`, `terminal_current_magnitude_vs_reference`, `terminal_complex_power_real_vs_solid_loss`, `resistance_from_voltage_vs_loss`
- Calculator recomputed: {"r_loss_from_solid_loss_ohm": 0.002561313438, "implied_factor_k_from_reported_r": 2.0}
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v016_partial_attempt:100k_fine` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Recomputed: SolidLoss=0.00120784 W, I=1 A, R_ac_reported=0.00241568 Ω, R_ac_recomputed=0.00241568 Ω (rel diff 0), implied k=2, peak convention `CONSISTENT`
- Loss provenance: result=0.00120784 W, raw_points=0.00120784 W, postprocess=0.00120784 W, PyAEDT crosscheck raw=0.00120784 W, max rel diff 0 -> `PASS`
- Terminal evidence available: terminal currents `false`, terminal voltages/drop `false`, terminal complex power `false`, power phase `false`, multi-conductor ports `false`, Poynting power `false`; excitation assignment metadata only (not a measurement): `true`
- Calculator: checks PASS (6): `input_schema_and_units`, `convention_declared`, `values_finite_positive`, `r_loss_recompute`, `loss_vs_reported_resistance`, `peak_rms_convention_consistency`; required NOT_EVALUABLE (4): `kcl_terminal_current_sum`, `terminal_current_magnitude_vs_reference`, `terminal_complex_power_real_vs_solid_loss`, `resistance_from_voltage_vs_loss`
- Calculator recomputed: {"r_loss_from_solid_loss_ohm": 0.002415683894, "implied_factor_k_from_reported_r": 2.0}
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v016_partial_attempt:400k_fine` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Not solved (`FAILED`): "runner FAILED at stage 'construct': Exception: Failed to start new AEDT gRPC session on port 0 on machine 127.0.0.1."; no field solution exists, so no terminal quantities can be extracted.
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v016_partial_attempt:100k_coarse_repro` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Not solved (`SKIPPED_BUDGET`): 'skipped: remaining budget 126.4 s - reserve 15 s = 111.4 s < gate 300 s'; no field solution exists, so no terminal quantities can be extracted.
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v016_complete:400k_coarse` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Recomputed: SolidLoss=0.00128066 W, I=1 A, R_ac_reported=0.00256131 Ω, R_ac_recomputed=0.00256131 Ω (rel diff 0), implied k=2, peak convention `CONSISTENT`
- Loss provenance: result=0.00128066 W, raw_points=0.00128066 W, postprocess=0.00128066 W, PyAEDT crosscheck raw=0.00128066 W, max rel diff 0 -> `PASS`
- Terminal evidence available: terminal currents `false`, terminal voltages/drop `false`, terminal complex power `false`, power phase `false`, multi-conductor ports `false`, Poynting power `false`; excitation assignment metadata only (not a measurement): `true`
- Calculator: checks PASS (6): `input_schema_and_units`, `convention_declared`, `values_finite_positive`, `r_loss_recompute`, `loss_vs_reported_resistance`, `peak_rms_convention_consistency`; required NOT_EVALUABLE (4): `kcl_terminal_current_sum`, `terminal_current_magnitude_vs_reference`, `terminal_complex_power_real_vs_solid_loss`, `resistance_from_voltage_vs_loss`
- Calculator recomputed: {"r_loss_from_solid_loss_ohm": 0.002561313438, "implied_factor_k_from_reported_r": 2.0}
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v016_complete:100k_fine` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Recomputed: SolidLoss=0.00120784 W, I=1 A, R_ac_reported=0.00241568 Ω, R_ac_recomputed=0.00241568 Ω (rel diff 0), implied k=2, peak convention `CONSISTENT`
- Loss provenance: result=0.00120784 W, raw_points=0.00120784 W, postprocess=0.00120784 W, PyAEDT crosscheck raw=0.00120784 W, max rel diff 0 -> `PASS`
- Terminal evidence available: terminal currents `false`, terminal voltages/drop `false`, terminal complex power `false`, power phase `false`, multi-conductor ports `false`, Poynting power `false`; excitation assignment metadata only (not a measurement): `true`
- Calculator: checks PASS (6): `input_schema_and_units`, `convention_declared`, `values_finite_positive`, `r_loss_recompute`, `loss_vs_reported_resistance`, `peak_rms_convention_consistency`; required NOT_EVALUABLE (4): `kcl_terminal_current_sum`, `terminal_current_magnitude_vs_reference`, `terminal_complex_power_real_vs_solid_loss`, `resistance_from_voltage_vs_loss`
- Calculator recomputed: {"r_loss_from_solid_loss_ohm": 0.002415683894, "implied_factor_k_from_reported_r": 2.0}
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v016_complete:400k_fine` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Recomputed: SolidLoss=0.00128065 W, I=1 A, R_ac_reported=0.00256131 Ω, R_ac_recomputed=0.00256131 Ω (rel diff 0), implied k=2, peak convention `CONSISTENT`
- Loss provenance: result=0.00128065 W, raw_points=0.00128065 W, postprocess=0.00128065 W, PyAEDT crosscheck raw=0.00128065 W, max rel diff 0 -> `PASS`
- Terminal evidence available: terminal currents `false`, terminal voltages/drop `false`, terminal complex power `false`, power phase `false`, multi-conductor ports `false`, Poynting power `false`; excitation assignment metadata only (not a measurement): `true`
- Calculator: checks PASS (6): `input_schema_and_units`, `convention_declared`, `values_finite_positive`, `r_loss_recompute`, `loss_vs_reported_resistance`, `peak_rms_convention_consistency`; required NOT_EVALUABLE (4): `kcl_terminal_current_sum`, `terminal_current_magnitude_vs_reference`, `terminal_complex_power_real_vs_solid_loss`, `resistance_from_voltage_vs_loss`
- Calculator recomputed: {"r_loss_from_solid_loss_ohm": 0.002561306864, "implied_factor_k_from_reported_r": 2.0}
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v016_complete:100k_coarse_repro` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Not solved (`SKIPPED_BUDGET`): 'skipped: remaining budget 303.8 s - reserve 15 s = 288.8 s < gate 300 s'; no field solution exists, so no terminal quantities can be extracted.
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v017_lowfreq:100hz_coarse` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Recomputed: SolidLoss=0.00119349 W, I=1 A, R_ac_reported=0.00238699 Ω, R_ac_recomputed=0.00238699 Ω (rel diff 0), implied k=2, peak convention `CONSISTENT`
- Loss provenance: result=0.00119349 W, raw_points=0.00119349 W, postprocess=0.00119349 W, PyAEDT crosscheck raw=0.00119349 W, max rel diff 0 -> `PASS`
- Terminal evidence available: terminal currents `false`, terminal voltages/drop `false`, terminal complex power `false`, power phase `false`, multi-conductor ports `false`, Poynting power `false`; excitation assignment metadata only (not a measurement): `true`
- Calculator: checks PASS (6): `input_schema_and_units`, `convention_declared`, `values_finite_positive`, `r_loss_recompute`, `loss_vs_reported_resistance`, `peak_rms_convention_consistency`; required NOT_EVALUABLE (4): `kcl_terminal_current_sum`, `terminal_current_magnitude_vs_reference`, `terminal_complex_power_real_vs_solid_loss`, `resistance_from_voltage_vs_loss`
- Calculator recomputed: {"r_loss_from_solid_loss_ohm": 0.002386988992, "implied_factor_k_from_reported_r": 2.0}
- Declared not performed in the summary: terminal current balance (KCL), via current split and terminal voltage/power balance extraction; RMS-vs-peak excitation confirmation by an independent DC Conduction power comparison
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

#### `v017_lowfreq:1khz_coarse_optional` — `INSUFFICIENT_TERMINAL_EVIDENCE` / `UNVERIFIED`

- Recomputed: SolidLoss=0.0011935 W, I=1 A, R_ac_reported=0.00238699 Ω, R_ac_recomputed=0.00238699 Ω (rel diff 0), implied k=2, peak convention `CONSISTENT`
- Loss provenance: result=0.0011935 W, raw_points=0.0011935 W, postprocess=0.0011935 W, PyAEDT crosscheck raw=0.0011935 W, max rel diff 0 -> `PASS`
- Terminal evidence available: terminal currents `false`, terminal voltages/drop `false`, terminal complex power `false`, power phase `false`, multi-conductor ports `false`, Poynting power `false`; excitation assignment metadata only (not a measurement): `true`
- Calculator: checks PASS (6): `input_schema_and_units`, `convention_declared`, `values_finite_positive`, `r_loss_recompute`, `loss_vs_reported_resistance`, `peak_rms_convention_consistency`; required NOT_EVALUABLE (4): `kcl_terminal_current_sum`, `terminal_current_magnitude_vs_reference`, `terminal_complex_power_real_vs_solid_loss`, `resistance_from_voltage_vs_loss`
- Calculator recomputed: {"r_loss_from_solid_loss_ohm": 0.002386992622, "implied_factor_k_from_reported_r": 2.0}
- Declared not performed in the summary: terminal current balance (KCL), via current split and terminal voltage/power balance extraction; RMS-vs-peak excitation confirmation by an independent DC Conduction power comparison
- Gaps: `terminal_evidence_block`, `terminal_currents`, `terminal_voltages`, `terminal_complex_power`, `power_phase_deg`, `kcl_relative_imbalance`, `via_current_split`, `multi_conductor_ports`, `poynting_flux_power`, `dc_conduction_anchor`

## Gaps across solved cases

| Gap id | Present in solved cases | Missing in solved cases | Missing in all cases | Description |
|---|---|---|---|---|
| `terminal_evidence_block` | 0 | 9 | 15 | No canonical 'terminal_evidence' block in results[]/case (per-terminal currents, voltages, complex power, phase); needed for an independent balance evaluation. |
| `terminal_currents` | 0 | 9 | 15 | Per-terminal complex current phasors I_k (peak-phasor A, entering-body sign or declared outward normal) - needed for KCL |sum_k I_k| / I_ref <= 1% and per-terminal magnitude checks. |
| `terminal_voltages` | 0 | 9 | 15 | Per-terminal complex potentials V_k on a common reference, or complex voltage drop V_drop between inlet and outlet - needed for S_in = 0.5*sum_k V_k*conj(I_k) and R_from_V = Re(S_in)/(0.5*I_ref^2). |
| `terminal_complex_power` | 0 | 9 | 15 | Terminal complex power S_terminal = P + jQ (VA, peak-phasor convention S = 0.5*V_drop*conj(I_peak)) - needed to compare Re(S) with SolidLoss within 2%. |
| `power_phase_deg` | 0 | 9 | 15 | Terminal power phase angle angle(S) in degrees (or power factor) - cross-check of the derived complex power phase. |
| `kcl_relative_imbalance` | 0 | 9 | 15 | Recomputed KCL imbalance |sum_k I_k| / I_ref from per-terminal currents (a scalar reported value alone cannot be independently recomputed). |
| `via_current_split` | 0 | 9 | 15 | Optional plan diagnostics: per-via mid-plane currents I_via_0, I_via_1 and via share sum (not a gate). |
| `multi_conductor_ports` | 0 | 9 | 15 | Multi-conductor / multi-winding port data (port_id, turns N, polarity, complex port current) for the net ampere-turn check |sum N*polarity*I| / sum|N*I| <= 1%; not applicable to the 2-terminal single-loop coupon unless the model is extended to multiple windings/ports. |
| `poynting_flux_power` | 0 | 9 | 15 | Optional independent check: closed-surface time-average Poynting flux power over a vacuum box enclosing the copper body; compare with SolidLoss within 2%. |
| `dc_conduction_anchor` | 0 | 9 | 15 | No DC Conduction 1 A excitation case exists in any V0.1.4-V0.1.7 summary. Needed for a certified R_dc and the peak-phasor vs DC loss ratio P_ac(low-f, peak)/P_dc = 0.5*(I_ac/I_dc)^2. |

## Cross-source consistency

- Duplicate solved point (100 kHz, 0.2 mm mesh, R_ac=0.00241633 Ω, SolidLoss=0.00120816 W): `v014_100k_live:100k_live`, `v015_validation:100k_coarse_repro`
- Duplicate solved point (100 kHz, 0.15 mm mesh, R_ac=0.00241568 Ω, SolidLoss=0.00120784 W): `v016_partial_attempt:100k_fine`, `v016_complete:100k_fine`
- Duplicate solved point (400 kHz, 0.2 mm mesh, R_ac=0.00256131 Ω, SolidLoss=0.00128066 W): `v016_partial_attempt:400k_coarse`, `v016_complete:400k_coarse`
- Distinct solved physical points: 6 from 9 solved case records.
- V0.1.5 optional 100k_coarse_repro reproduces the V0.1.4 100 kHz value exactly; it is duplicate evidence, not an independent point.
- The two solved V0.1.6 first-attempt cases are identical to the V0.1.6 complete campaign cases (same frequency/mesh/R_ac/SolidLoss); they are flagged as duplicates and not counted twice.
- All solved points are EddyCurrent; no DC Conduction case exists in any summary.

## Canonical terminal_evidence example (arithmetic, not a solver result)

- `evaluate_terminal_balance(canonical_terminal_evidence_schema)` -> `PASS` / `TERMINAL_BALANCE_PASS` (16 checks, failed: []).

## Recommended export fields and postprocessing for a future Maxwell run

- Where to record: Add one 'terminal_evidence' object per solved case (sibling of results[] or inside results[0]) matching canonical_terminal_evidence_schema; keep existing excitation / solid-loss / R_ac fields unchanged.

### EddyCurrent (1 A peak phasor, 100 kHz balance point and low-frequency anchor)

| Field | Unit | Meaning | In existing summaries |
|---|---|---|---|
| `solution_type` | - | 'EddyCurrent' (AEDT runtime category 'AC Magnetic') | available |
| `excitation.current_a` | A | numeric assign_current amplitude (1.0 A) | available (results[].amplitude_a) |
| `excitation.convention` | - | 'peak_phasor' (numeric assign_current is a peak phasor; SolidLoss is time-average W) | available (peak_phasor_AEDT_assign_current_numeric) |
| `solid_loss_w` | W | time-average SolidLoss from raw .sd SL(<W>) or PyAEDT SI crosscheck | available |
| `reported_resistance_ohm` | ohm | R_ac reported by runner = 2*P_solid/I_peak^2 | available (r_ac_equivalent_ohm) |
| `terminals[].name / role / conductor` | - | inlet I_in and outlet I_out, face ids, plane, normal, sign convention | assignment metadata only (terminal_props; NOT a solved measurement) |
| `terminals[].current_a` | A (complex phasor) | complex terminal current entering the conductor body; {real, imag} or {magnitude, phase_deg}; surface integral of normal J over each terminal face | MISSING |
| `terminals[].voltage_v` | V (complex phasor) | terminal potentials on a common reference, OR voltage_drop_v | MISSING |
| `voltage_drop_v` | V (complex phasor) | V_drop = V(terminals[0]) - V(terminals[1]) along an explicitly recorded conductor path from inlet to outlet (AC line integral of E is path-dependent: record path waypoints; if no reliable path, record the gap instead of fabricating a voltage) | MISSING |
| `reported_complex_power_va` | VA (complex) | terminal complex power S = P + jQ = 0.5*V_drop*conj(I_peak) | MISSING |
| `power_phase_deg` | deg | angle(S) = angle(V_drop) - angle(I_peak) | MISSING |
| `poynting_power_w` | W | optional independent closed-surface time-average Poynting flux over a vacuum box around the copper | MISSING (optional) |

Formulas (peak-phasor convention, `factor = 0.5`):

- `S_in = 0.5 * sum_k( V_k * conj(I_k) )   [peak phasor; I_k entering conductor body, or all outward-normal with S_in = -0.5*sum_k V_k*conj(I_k_out)]`
- `P_terminal = Re(S_in);  Q_terminal = Im(S_in)`
- `R_loss = 2 * P_solid / I_peak^2 ;  R_from_V = Re(S_in) / (0.5 * I_ref^2) = Re(V_drop / I_ref)`
- `X_from_V = Im(S_in) / (0.5 * I_ref^2) = Im(V_drop / I_ref)   [reported, not gated]`
- `kcl_relative_imbalance = abs(sum_k I_k) / I_ref`
- `terminal_power_relative_difference = abs(P_terminal - P_solid) / P_solid`
- `r_relative_difference = abs(R_from_V - R_loss) / R_loss`
- `power_phase_deg = degrees(atan2(Im(S_in), Re(S_in)))`
- `implied_factor_k = R_reported * I_ref^2 / P_solid   [2.0 for peak_phasor; 1.0 for rms/dc]`

- V0.1.4-V0.1.7 raw .aedt/.aedtresults files were deleted after SHA-256 manifests; compact summaries alone cannot supply field integrals, so a new solve with field data retained until postprocessing is required (reuse artifacts/maxwell_via_anchor_plan_v016.json, all executed=false).
- Terminal currents: surface integral of normal J over each terminal face; record face ids, plane, normal and sign. Terminal faces border the Region at x=0; resolve face ids at runtime (V0.1.4 observed 10 and 38, reference only).
- Fields-calculator and report expression names are candidates: enumerate them at runtime with m3d.post.available_report_quantities before extracting; do not assume syntax.
- Record complex values as {real, imag} or {magnitude, phase_deg} in SI units; never store mW/mA/mV/mOhm values in *_w/*_a/*_v/*_ohm fields.

### DC Conduction (1 A DC, separate solution type — absent from all existing summaries)

| Field | Unit | Meaning | In existing summaries |
|---|---|---|---|
| `solution_type` | - | 'DC Conduction' | MISSING (no DC case) |
| `excitation.current_a` | A | 1.0 A DC excitation amplitude | MISSING |
| `excitation.convention` | - | 'dc' | MISSING |
| `solid_loss_w` | W | DC ohmic loss (OhmicLoss / DC ohmic SolidLoss; exact report quantity name to be enumerated at runtime) | MISSING |
| `terminals[].current_a` | A (real) | terminal DC currents entering body; sum must vanish | MISSING |
| `terminals[].voltage_v` | V (real) | DC terminal potentials on a common reference, or voltage_drop_v = V_in - V_out | MISSING |
| `reported_resistance_ohm` | ohm | R_dc reported by runner = P_dc/I_dc^2 (equals (V_in - V_out)/I_dc) | MISSING |
| `dc_reference` | - | carry {solid_loss_w, current_a} into the low-frequency EddyCurrent case for the 0.5 loss-ratio check | MISSING |

Formulas (DC: real quantities, no factor 2, no 0.5 factor):

- `P_dc = DC ohmic loss (W);  R_dc_from_loss = P_dc / I_dc^2   [NO factor 2]`
- `R_dc_from_voltage = (V_in - V_out) / I_dc = Re(sum_k V_k conj(I_k)) / I_dc^2`
- `kcl_relative_imbalance = abs(sum_k I_k) / I_dc`
- `dc_resistance_consistency = abs(R_dc_from_loss - R_dc_from_voltage) / R_dc <= 1%`
- `P_ac(low-f, peak phasor) / P_dc = 0.5 * (I_ac / I_dc)^2   -> 0.5 at equal numeric amplitude (PHYS-02)`
- `R_dc anchor consistency: abs(R_ac(low f) - R_dc) / R_dc <= 1% (LF-01)`

- DC Conduction setup/report quantity names (e.g. OhmicLoss, SolidLoss) are unverified candidates; enumerate at runtime before a live attempt.
- Keep the DC case on the same geometry signature as the EddyCurrent coupon so R_dc and R_ac(low f) are comparable.

### Series / parallel ports and multi-conductor ampere-turn

- **series**: For conductors in series record every terminal pair; each terminal pair of a series path must carry the same complex current (|I_a| = |I_b| = I_ref within 1%, opposite entering signs), terminal voltage drops add: V_drop_total = sum_segments V_drop_k, S_total = sum_segments S_k, and per-conductor net current sum_k I_k = 0.
  - fields: `terminals[].current_a (every terminal)`, `terminals[].voltage_v or per-segment voltage_drop_v`, `ports[] with turns/polarity when a segment is a winding`
- **parallel**: For parallel branches record every branch terminal and the common return: sum_k I_branch_k = I_total complex within 1% (all branches enter at the split node), branch voltage drops are equal within 1%, I_total = excitation.current_a, and S_in = 0.5*I_total*conj(V_drop) is compared with SolidLoss as usual.
  - fields: `terminals[].current_a for each branch and return`, `terminals[].voltage_v at split/return nodes or voltage_drop_v`, `excitation.current_a = total port current`
  - note: The checker skips the per-terminal |I_k| = I_ref gate when >2 terminals or ports[] are present, and applies KCL sum(I_k)=0 plus the power/voltage-drop checks.
- **multi_conductor_net_ampturn**: For multi-winding / multi-port models export ports[] with port_id, turns N, polarity (+1/-1), complex port current entering the dotted terminal; gate |sum_p N_p*polarity_p*I_p| / sum_p |N_p*I_p| <= 1%.
  - fields: `ports[].port_id`, `ports[].turns`, `ports[].polarity`, `ports[].current_a`
  - applicability: Not applicable to the existing 2-terminal single-loop coupon; required only when the model has multiple conductors/windings where net MMF balance is expected.

### Peak / RMS / DC convention rules

- Declaration: excitation.convention = 'peak_phasor' for EddyCurrent runs; 'dc' for DC Conduction; 'rms' only if currents are truly RMS-scaled.
- Peak phasor: S = 0.5 * V_drop * conj(I_peak); P_solid (time-average) = 0.5 * R_ac * I_peak^2; R_ac = 2*P_solid/I_peak^2; R_from_V = Re(V_drop/I_peak).
- RMS phasor (only if declared rms): S = V_drop * conj(I_rms); R = P_solid/I_rms^2; implied factor k = R*I^2/P_solid = 1.0.
- DC Conduction: real quantities only; P_dc = V_drop*I_dc; R_dc = P_dc/I_dc^2; implied k = 1.0; no factor 2 and no 0.5 factor.
- Low-frequency check: at the same numeric amplitude, time-average P_solid(low-f EddyCurrent, peak phasor) must equal 0.5 * P_dc; if P_ac ~ P_dc, the amplitude was RMS-scaled or the DC factor 2 was misapplied.
- Wrong-DC check: reporting R_dc = 2*P_dc/I_dc^2 (implied k=2 instead of 1) or P_ac(low f, peak) ~ P_dc both indicate factor-2 / RMS-vs-peak mixing; the checker rejects both.
- The config field name current_rms_a is a legacy misnomer; the numeric assign_current amplitude is applied as a peak phasor and SolidLoss is time-averaged (inherited from the validated block benchmark; independent DC Conduction confirmation still missing).
- Never mix 0.5*V*I* with RMS-scaled currents or V*I* with peak currents; the checker flags reported R/S that imply k != expected within 1%.

### Canonical `terminal_evidence` block (JSON schema example)

```json
{
  "solution_type": "EddyCurrent",
  "frequency_hz": 100000.0,
  "excitation": {
    "current_a": 1.0,
    "convention": "peak_phasor"
  },
  "solid_loss_w": 0.0012,
  "reported_resistance_ohm": 0.0024,
  "terminals": [
    {
      "name": "I_in",
      "conductor": "top_copper",
      "role": "in",
      "current_a": {
        "real": 1.0,
        "imag": 0.0
      },
      "voltage_v": {
        "real": 0.0026,
        "imag": 0.0004
      }
    },
    {
      "name": "I_out",
      "conductor": "top_copper",
      "role": "out",
      "current_a": {
        "real": -1.0,
        "imag": 0.0
      },
      "voltage_v": {
        "real": 0.0002,
        "imag": 0.0001
      }
    }
  ],
  "reported_complex_power_va": {
    "real": 0.0012,
    "imag": 0.00015
  },
  "power_phase_deg": 7.125016,
  "ports": [],
  "dc_reference": null,
  "units": {
    "current": "A",
    "voltage": "V",
    "power": "W",
    "resistance": "ohm"
  }
}
```

_Illustrative balanced 100 kHz, 1 A peak-phasor example (Arithmetic example only, NOT a solver result): SolidLoss=0.0012 W, V_drop=0.0024+j0.0003 V, R_ac=0.0024 ohm, S=0.0012+j0.00015 VA. evaluate_terminal_balance() returns PASS on this object._

## Recommendations

- Treat terminal current / complex-power / loss balance as UNVERIFIED (INSUFFICIENT_TERMINAL_EVIDENCE) for every V0.1.4-V0.1.7 solved case: no summary retains per-terminal complex currents, terminal voltages, or terminal complex power; only excitation metadata (terminal_props, peak-phasor convention) and SolidLoss->R_ac arithmetic exist.
- Before any new live AEDT run, budget one 100 kHz EddyCurrent solve plus one 1 A DC Conduction solve on the same coupon geometry, keeping field results until postprocessing (reuse artifacts/maxwell_via_anchor_plan_v016.json, all executed=false); enumerate report quantities/fields-calculator syntax at runtime.
- Record a canonical 'terminal_evidence' block per solved case (per-terminal complex currents, terminal voltages or voltage_drop_v with a recorded path, reported S, power_phase_deg, turns/polarity for any multi-conductor ports, dc_reference for the low-frequency ratio) so this checker can return PASS/FAIL instead of INSUFFICIENT_TERMINAL_EVIDENCE.
- Keep SI units in *_a/*_v/*_w/*_ohm fields and label the convention explicitly ('peak_phasor' | 'rms' | 'dc'); never mix 0.5*V*I* with RMS currents or apply the peak factor 2 to DC (P_dc = I^2*R, R_dc = P_dc/I^2).
- For series/parallel/multi-winding extensions export every terminal and port (series carries the same complex current, parallel branch currents sum to the total with equal branch voltage drops, multi-winding net ampere-turn sum N*polarity*I = 0).
- Do not promote the V0.1.6 VERIFIED_LIVE_BENCHMARK status or the V0.1.7 UNVERIFIED_LIVE low-frequency anchor to terminal-balance / power-balance verified: those scopes cover R_ac and mesh convergence of the simplified 2via coupon only. Hardware remains NOT_RELEASED.
- Re-run `python scripts/check_maxwell_terminal_balance_v018.py` (read-only) after new summaries are added; it re-derives balances purely from the retained summary fields and never launches AEDT.

## Residual limitations

- Read-only scan of compact summaries only; raw .aedt/.aedtresults field data for V0.1.4-V0.1.7 were deleted after SHA-256 manifests, so no field-level re-extraction was possible. The tool never imported ansys/pyaedt or launched AEDT.
- No DC Conduction summary exists in V0.1.4-V0.1.7: DC 1 A balance checks are implemented in the calculator and verified only on synthetic fixtures, not on solver output.
- The calculator verifies arithmetic / convention consistency of supplied terminal evidence; it cannot detect physically consistent but solver-fabricated data, discretization error of V, or path-dependent voltage ambiguity in EddyCurrent beyond requiring the path to be recorded.
- The first V0.1.6 partial attempt (artifacts/maxwell_via3d_validation_v016/) is included as historical evidence only; its two solved cases duplicate the V0.1.6 complete campaign with identical values and are not independent evidence.
- Terminal assignment metadata (terminal_props: 1.0 A, phase 0 deg, faces 10/38, point-out flags) is excitation setup, not a solved terminal measurement, and is never counted as terminal evidence.
- Passing the synthetic fixture suite proves only the tested calculator behavior on synthetic data; it is not hardware release, transformer-level validation, thermal qualification or proof of solver accuracy.
- Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim is made.

_Hardware remains NOT_RELEASED. This record-level audit did not launch AEDT or import ansys/pyaedt; passing synthetic fixtures proves only the tested calculator behavior._
