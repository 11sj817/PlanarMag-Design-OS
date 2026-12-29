# Maxwell 3D Winding / Core / Thermal Staged Plan - V0.1.8 (dry-run only)

- **Status:** `UNVERIFIED_DRY_RUN_NOT_EXECUTED` (plan only; no solver executed)
- **Schema:** `maxwell_winding_core_plan_v018_artifact_v1` / plan `maxwell_winding_core_plan_v018_v1`
- **Campaign:** `V0.1.8`
- **Generated (UTC):** `2026-12-29T06:16:57.712037+00:00`
- **Hardware release status:** `NOT_RELEASED`
- **New live solver runs:** `0` - every `executed` flag is `False`

> **No new solver result.** This document is a pre-registered, unexecuted plan. No AEDT session was started, no model was built and no Maxwell solve was run. Nothing here is usable for design release, fabrication, insulation or energization decisions.

## 1. Existing evidence quoted read-only

| Evidence file (relative) | Exists | Size (bytes) | SHA-256 |
|---|---|---|---|
| `artifacts/maxwell_via3d/via3d_live_summary.json` | True | 38353 | `2d3e225cab5c6a17745b1f77f196001bba8cc324dc314cfb7b5ffee2d352c496` |
| `artifacts/maxwell_via3d_validation/via3d_validation_summary.json` | True | 130496 | `ff850b7ad02e4730b177e1b6010755b30dbee7ed0b271e36702dde2c8e148fdd` |
| `artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json` | True | 118229 | `6cf97c4273858767e0d31fcd18d329f9b0f2ed3ec236ef0040a1672b7a7791f2` |
| `artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json` | True | 137955 | `6b68d517e7d6220101e9b4daa3fab5001c3624721f59ef9064db4cb5f949324d` |
| `artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json` | True | 131688 | `39e673d267fa06ffa7fa1473ed92e2dd74a8d5aaf4e768cf021f4b7118d1669c` |
| `artifacts/maxwell_via_anchor_plan_v016.json` | True | 108907 | `425297ef5930d4c9d48b2784de4c2a62adc2b2be5b093e559bde1af2b28529e4` |
| `artifacts/maxwell_planar3d_plan.json` | True | 75413 | `f11f7c30ba8807f8049e03e29902a8c45d7b8f31c0e0e4677a6ca491a39fb719` |

Key quoted values (read-only, not re-judged here):

- V0.1.4 100 kHz coarse 2via: `UNVERIFIED_LIVE`, R_ac = 2.416328138 mOhm, 179101 elements.
- V0.1.6 complete 2via campaign: `VERIFIED_LIVE_BENCHMARK`, cases 400k_coarse=SOLVED R_ac=2.561313438 mOhm (179100 elements), 100k_fine=SOLVED R_ac=2.415683894 mOhm (303938 elements), 400k_fine=SOLVED R_ac=2.561306864 mOhm (303941 elements), 100k_coarse_repro=SKIPPED_BUDGET R_ac=None mOhm (None elements).
- V0.1.7 low-frequency anchor: `UNVERIFIED_LIVE` (quasi-DC EddyCurrent, `is_certified_rdc=False`), 100 Hz R_ac = 2.386988992 mOhm.
- V0.1.6 anchor plan and planar3d study plan remain dry-run-only (all `executed=False`).

## 2. Staged route overview

| Stage | Scope | Planned solver | Required / optional cases | Campaign budget (s, estimate) |
|---|---|---|---|---|
| A | 2via coupon with capture pads and antipad reference plane | EddyCurrent | 2 / 1 | 1500 |
| B | 4-layer / multi-turn planar winding with series/parallel ports and return definition | EddyCurrent | 3 / 3 | 3900 |
| C | Planar core material/geometry and eddy-current applicability | EddyCurrent, Magnetic Transient (conditional escalation, not planned) | 1 / 1 | 4200 |
| D | Thermal coupling requirements only (no thermal FEA) | none (requirements only) | 0 / 0 | not budgeted |

## 3. Stage details

### Stage A - 2via coupon with capture pads and antipad reference plane

- Prerequisite: none - extends the V0.1.6/V0.1.7 validated 2via coupon baseline (quoted read-only)
- Status: `UNVERIFIED_DRY_RUN_NOT_EXECUTED`; gates `NOT_EVALUATED_PLAN_ONLY`

**Geometry / parameter draft**

- Baseline coupon strips 12.0 x 3.0 x 0.035 mm; via d_fin 0.3 mm, plating 0.025 mm, barrel 1.6 mm, pitch 1.0 mm.
- Capture pads: diameter 0.8 mm, thickness 0.035 mm, placement `outer_face_land`, annular ring width 0.225 mm, count 4.
- Floating antipad plane `antipad_reference_plane`: [1.0, 11.0] x [-2.75, 2.75] mm in x/y, z range [0.7825, 0.8175] mm, thickness 0.035 mm, antipad diameter 0.7 mm, radial clearance 0.175 mm, terminated=False.
- Draft geometry operations: 23 (all unexecuted); spec checks OK: True.

**Symmetry / simplifications**

- uniform isotropic copper 58 MS/m at fixed 20 degC-like conductivity; no surface roughness, no temperature dependence
- pads modeled as simple outer-face circular lands, no teardrops/fillets/plating step profile
- antipad plane modeled as one floating uniform copper sheet with two circular clearance holes; no substrate, no dielectric loss, no solder mask
- barrels remain coaxial annular cylinders united with strips as in the validated coupon
- no core, no winding layers, no thermal model in Stage A
- Symmetry note: No symmetry boundary in the first pass: terminals cross the y=0 mirror plane and the floating plane couples both vias; a y=0 symmetry reduction is a later option only after the full model is validated.

**Budget estimates (planning estimates only, not measured)**

| Case | Req. | Freq (kHz) | h (mm) | Elements base (low-high) | Peak GB base (gate) | Case elapsed s base (high) | Timebox s |
|---|---|---|---|---|---|---|---|
| `A1_coarse_100k` | yes | 100.0 | 0.2 | 277605 (232830-358200) | 2.776 (5.0) | 309.8 (585.7) | 900 |
| `A2_fine_100k` | yes | 100.0 | 0.15 | 471319 (395299-608153) | 4.713 (6.713) | 484.2 (910.6) | 1500 |
| `A3_coarse_400k_optional` | no | 400.0 | 0.2 | 277605 (232830-358200) | 2.776 (5.0) | 309.8 (585.7) | 900 |

- Required cases base elapsed total: 794.0 s; high: 1496.3 s; stage campaign budget: 1500 s.
- Stage max memory gate: 6.713 GB (planning rule; runtime available-memory check mandatory).

**Required exports (planned, not extracted)**

- `A-EXP-01` - SolidLoss total and per-body split (top_copper incl. pads/barrels vs antipad_reference_plane) [W]: raw .sd SolidLoss SL(<W>) for total (authoritative); per-object SolidLoss via candidate report/fields-calculator integration (UNVERIFIED API); parse all entries and record provenance
- `A-EXP-02` - terminal V, I and complex power S = 0.5*V*conj(I_peak) per terminal (I_in, I_out): active P and reactive Q [V, A, W, var]: candidate fields-calculator E line integral between terminal faces + terminal current/voltage reports; sign convention verified from extracted values (UNVERIFIED)
- `A-EXP-03` - KCL checks: terminal sum, strip cut before first via, via mid-plane split sum, dead-end stub cut [A]: candidate fields-calculator surface integral of J on cut planes at z=0.035/0.8/1.565 mm and y/z cut planes; sum within 1% (candidate locations, UNVERIFIED)
- `A-EXP-04` - field/current-density sampling suggestions: |J| on via mid-plane z=0.80 mm and pad/barrel junctions, loss density along strip top surface and pad edge, |B| on x=L/2 plane [A/m^2, W/m^3, T]: cut-plane / polyline samples via fields calculator; export sampled grids with coordinates and units; hash raw exports and delete raw AEDT files after manifest
- `A-EXP-05` - convergence and mesh evidence: convergence.prop, export_mesh_stats, setup readback, geometry signature [%, count, -]: existing V0.1.4/V0.1.7 export pattern (mesh stats and convergence.prop observed); include per-object tets
- `A-EXP-06` - solver status and provenance: analyze/is_solved, messages, versions, timestamps, geometry/operating point [-]: existing managed-child harness pattern; old V0.1.4-V0.1.7 summaries remain read-only

**Pre-registered acceptance gates (all `NOT_EVALUATED_PLAN_ONLY`)**

| Gate | Criterion | Thresholds |
|---|---|---|
| `A-CONV-01` | Final adaptive pass Energy Error (%) <= 1.0 and Delta Energy (%) <= 1.0; normal completion message with no solver error; mesh statistics and setup readback saved. | `{"delta_energy_pct_max": 1.0, "energy_error_pct_max": 1.0, "planned_min_adaptive_passes": 1}` |
| `A-MESH-01` | Two-level mesh convergence of R_ac at 100 kHz between A1 (0.20 mm) and A2 (0.15 mm): abs(R_fine - R_coarse)/R_coarse <= threshold with real mesh refinement (more elements, smaller h). | `{"mesh_convergence_rel_change_max": 0.03, "planned_mesh_min_levels": 2}` |
| `A-KCL-01` | Terminal current balance: abs(I_top_in_outward + I_bottom_outward) / I_ref <= threshold and each terminal magnitude within 1% of I_ref; internal strip cut-plane current matches and dead-end stub cut <= 0.01 A. | `{"kcl_relative_imbalance_max": 0.01, "stub_cut_net_current_abs_max_a": 0.01}` |
| `A-PWR-01` | Active terminal power vs total SolidLoss: abs(P_terminal_active - SolidLoss_total)/SolidLoss_total <= 2% (target <= 1%); P_terminal_active from complex terminal power extraction. | `{"terminal_power_target_relative_diff": 0.01, "terminal_power_vs_solid_loss_relative_diff_max": 0.02}` |
| `A-PWR-02` | Resistance from terminal V/I vs from loss agree: abs(Re(V_drop/I) - 2*P_solid/I_peak^2) / (2*P_solid/I_peak^2) <= 1%; reactance X reported, not gated. | `{"r_from_voltage_vs_r_from_loss_relative_diff_max": 0.01}` |
| `A-ATTR-01` | Body-resolved loss attribution: SolidLoss(top_copper incl. pads/barrels) and SolidLoss(antipad_reference_plane) are non-negative and their sum equals total SolidLoss within 1%; delta R_ac vs V0.1.6 fine coupon is reported with sign and decomposition (no pre-assumed sign). | `{"loss_attribution_sum_relative_diff_max": 0.01}` |
| `A-EXC-01` | Excitation amplitude convention confirmed: peak-phasor R_ac = 2*P_solid/I_peak^2 is consistent with a low-frequency quasi-DC or DC-Conduction anchor within 1% (the V0.1.7 100 Hz anchor is NOT a certified R_dc and did not include terminal power balance). | `{"rms_peak_anchor_relative_diff_max": 0.01}` |
| `A-PROV-01` | Solver/version, geometry signature, material/operating point, mesh/setup settings, raw loss files/sha256, messages, timestamps and temp-cleanup manifest saved; old artifacts unchanged. | `{"required": true}` |

**API unverified items**

- Face-contact boolean union of outer-face capture pads with the strip/barrel faces (z=0 and z=barrel_length) is unverified in AEDT 2026 R1 / PyAEDT 1.9.0; union may fail or yield a non-manifold body.
- Per-object SolidLoss split between two separate conducting bodies (top_copper and antipad_reference_plane) via report or fields calculator is unverified; V0.1.7 only extracted total SolidLoss.
- Terminal-face nearest-centre resolution and face IDs after adding pads and a floating body are unverified; IDs must be resolved at runtime and area-checked (never hard-coded).
- Terminal voltage / complex power extraction (E line integral or terminal report) is unverified; V0.1.4-V0.1.7 extracted no terminal V/I or power balance.
- Region bounding box with copper outside the original barrel z-range (pads) plus a floating sheet that touches no boundary is unverified.
- Multi-body eddy_effects_on assignment including a floating conductor has not been exercised.
- The 400 kHz optional case inherits the V0.1.6 frequency-trend evidence only for the bare coupon; pads/antipad frequency response is unverified.

### Stage B - 4-layer / multi-turn planar winding with series/parallel ports and return definition

- Prerequisite: Stage A gates passed (pads/antipad loss attribution and terminal power balance understood)
- Status: `UNVERIFIED_DRY_RUN_NOT_EXECUTED`; gates `NOT_EVALUATED_PLAN_ONLY`

**Geometry / parameter draft**

- 4 copper layers, 2 turns/layer, Cu 0.07 mm, dielectric gap 0.1 mm, outer footprint [20.0, 10.0] mm, recorded inner window [10.0, 2.0] mm, stack height 0.58 mm.
- Layer orders: PPSS (block), PSPS (interleaved); effective turns {'series_series': {'P': 4, 'S': 4}, 'series_parallel': {'P': 4, 'S': 2}}.
- Currents: {'primary_current_rms_a': 10.0, 'secondary_series_current_rms_a': -10.0, 'secondary_parallel_current_rms_a': -20.0, 'parallel_branch_current_rms_a': -10.0}
- Geometry modes: `equivalent_plate` (B1 coupon) and `spiral_turns` (declaration only, no geometry generated).
- Spec-level port/KCL/boundary checks OK: True (arithmetic/geometry only; NOT solver results).

**Symmetry / simplifications**

- one equivalent solid copper plate per layer (20 x 10 mm); inner window 10 x 2 mm recorded but not cut
- turns_per_layer = 2 enters turns/ampere-turn/port definitions only; no spiral turn-around or end-winding geometry
- layers are electrically separate bodies with prescribed terminal currents; series links and parallel buses are not physically modeled in B1
- uniform copper 58 MS/m at fixed conductivity; no roughness, no temperature dependence
- no core, no substrate dielectric loss, no vias in Stage B1, no thermal model
- parallel layer current sharing is prescribed equally, not solved
- Symmetry note: full 4-layer + Region model in the first pass; no symmetry plane is applied

**Budget estimates (planning estimates only, not measured)**

| Case | Req. | Freq (kHz) | h (mm) | Elements base (low-high) | Peak GB base (gate) | Case elapsed s base (high) | Timebox s |
|---|---|---|---|---|---|---|---|
| `B_block_ss_100k_coarse` | yes | 100.0 | 0.2 | 394020 (286560-573120) | 3.94 (5.94) | 414.6 (865.1) | 1500 |
| `B_interleaved_ss_100k_coarse` | yes | 100.0 | 0.2 | 394020 (286560-573120) | 3.94 (5.94) | 414.6 (865.1) | 1500 |
| `B_interleaved_sp_100k_coarse` | yes | 100.0 | 0.2 | 394020 (286560-573120) | 3.94 (5.94) | 414.6 (865.1) | 1500 |
| `B_block_ss_100k_fine` | no | 100.0 | 0.15 | 668968 (486522-973045) | 6.69 (8.69) | 662.1 (1385.0) | 2100 |
| `B_interleaved_ss_100k_fine` | no | 100.0 | 0.15 | 668968 (486522-973045) | 6.69 (8.69) | 662.1 (1385.0) | 2100 |
| `B_interleaved_ss_400k_coarse_optional` | no | 400.0 | 0.2 | 394020 (286560-573120) | 3.94 (5.94) | 414.6 (865.1) | 1500 |

- Required cases base elapsed total: 1243.8 s; high: 2595.3 s; stage campaign budget: 3900 s.
- Stage max memory gate: 5.94 GB (planning rule; runtime available-memory check mandatory).
- Unbudgeted follow-on `B2_spiral_turns_geometry`: physical multi-turn spiral layers with turn-arounds/end-windings need new geometry primitives and connection modeling that are absent from the existing API baseline; spiral_turns spec shows only the electrical port/turn definition and generates no geometry

**Required exports (planned, not extracted)**

- `B-EXP-01` - SolidLoss total + per-layer split (L1..L4) + winding-level P/S split [W]: raw .sd SolidLoss total; per-layer/per-winding split via candidate report/fields-calculator integration over each layer body (UNVERIFIED)
- `B-EXP-02` - terminal V, I and complex power per layer terminal (8 terminals) and aggregated per winding port PORT_P / PORT_S [V, A, W, var]: candidate E line integral + terminal current/voltage reports; aggregation by port_table; phase/sign conventions verified from extracted values (UNVERIFIED)
- `B-EXP-03` - KCL / port checks: global terminal sum, per-layer inlet/outlet, branch current shares, ampere-turn balance Np*Ip + Ns*Is from solved terminal currents [A, A-turns]: computed from extracted terminal currents; compare to prescribed values in port_table/terminal_table
- `B-EXP-04` - field/current-density sampling suggestions: mid-width x-line on each layer mid-plane, through-stack z-line at x=L/2 (proximity profile), J normal distribution on all x terminal faces, |B| on winding mid-plane [A/m^2, T, W/m^3]: cut-plane / polyline samples via fields calculator; export sampled grids with coordinates and units; hash raw exports and clean raw AEDT files after manifest
- `B-EXP-05` - convergence, per-object mesh statistics, setup readback, geometry signature and timestamps [%, count, -]: existing V0.1.4/V0.1.7 export pattern extended to 4 copper bodies

**Pre-registered acceptance gates (all `NOT_EVALUATED_PLAN_ONLY`)**

| Gate | Criterion | Thresholds |
|---|---|---|
| `B-CONV-01` | Final adaptive pass Energy Error (%) <= 1.0 and Delta Energy (%) <= 1.0; normal completion message with no solver error; mesh statistics and setup readback saved. | `{"delta_energy_pct_max": 1.0, "energy_error_pct_max": 1.0, "planned_min_adaptive_passes": 1}` |
| `B-MESH-01` | Two-level mesh convergence at 100 kHz for both block and interleaved 4-layer models: abs(R_fine - R_coarse)/R_coarse <= 5% at 100 kHz with real mesh refinement; coarse-only results cannot pass. | `{"mesh_convergence_rel_change_max": 0.05, "planned_mesh_min_levels": 2}` |
| `B-KCL-01` | Global terminal KCL: abs(sum of solved terminal currents into all conductors)/I_ref <= 1%; every layer inlet and outlet magnitude matches within 1% of its prescribed branch current. | `{"kcl_relative_imbalance_max": 0.01, "terminal_current_realization_relative_max": 0.01}` |
| `B-PORT-01` | Port / ampere-turn consistency from solved terminal currents: Np*Ip_solved + Ns*Is_solved = 0 within 1% relative; P port current = sum of P branches, S parallel port current = sum of S branch currents. | `{"ampere_turn_relative_imbalance_max": 0.01, "terminal_current_realization_relative_max": 0.01}` |
| `B-PWR-01` | Active power balance: abs(P_terminal_P + P_terminal_S - SolidLoss_total)/SolidLoss_total <= 2% (target <= 1%), where P_terminal_winding is the active complex power entering the modeled winding at its terminals. | `{"terminal_power_target_relative_diff": 0.01, "terminal_power_vs_solid_loss_relative_diff_max": 0.02}` |
| `B-PWR-02` | Per-winding / per-layer resistance from terminal V/I vs from loss agree within 1% on the active part; reactive part X is reported and not gated. | `{"r_from_voltage_vs_r_from_loss_relative_diff_max": 0.01}` |
| `B-ATTR-01` | Loss attribution: the sum of per-layer SolidLoss equals total SolidLoss within 1% and every per-layer loss is non-negative; winding-level P/S loss split is recorded. | `{"loss_attribution_sum_relative_diff_max": 0.01}` |
| `B-PAR-01` | Parallel-secondary case: prescribed parallel branch currents are realized within 1% (current-driven boundary condition); per-branch terminal voltage/complex power and loss split are reported. Natural/optimal current sharing is explicitly OUT OF SCOPE and must not be claimed. | `{"terminal_current_realization_relative_max": 0.01}` |
| `B-TREND-01` | Block vs interleaved comparison at 100 kHz on equal mesh: report the signed difference in R_ac and SolidLoss and its direction; no pre-assumed direction is gated, both cases must pass convergence/KCL/power gates. | `{"required_cases_matched": 2}` |
| `B-EXC-01` | Excitation amplitude convention confirmed against a low-frequency quasi-DC or DC-Conduction anchor within 1% (the V0.1.7 100 Hz anchor is quasi-DC only and is not a certified R_dc). | `{"rms_peak_anchor_relative_diff_max": 0.01}` |
| `B-PROV-01` | Solver/version, geometry signature, material/operating point, mesh/setup settings, raw loss files/sha256, messages, timestamps and temp-cleanup manifest saved; old artifacts unchanged. | `{"required": true}` |

**API unverified items**

- Multi-layer multi-terminal assign_current (8 terminals on 4 separate layer bodies) with per-face amplitudes/phases is unverified; V0.1.4-V0.1.7 had at most 2 terminals on one united body.
- AEDT acceptance of 8 current terminals with net-zero total current and no external circuit is unverified; current direction/sign must be confirmed from extracted terminal currents.
- Per-layer / per-winding SolidLoss and per-terminal complex power extraction are unverified.
- Multi-point LinearStep sweep on a 4-layer multi-terminal model was not exercised (V0.1.4/V0.1.7 ran single-frequency setups).
- Physical multi-turn spiral geometry (spiral turns, turn-to-turn transitions, end-windings/vias) is NOT generated by this spec; relevant PyAEDT geometry/boolean APIs are unverified (B2 placeholder only).
- Natural current sharing among parallel layers requires an external circuit or circuit-coupled field model; equal sharing here is prescribed, not solved.
- No external circuit / lumped RL / mutual coupling / co-simulation API is planned or verified.

### Stage C - Planar core material/geometry and eddy-current applicability

- Prerequisite: Stage B gates passed and qualified core material card validated
- Status: `UNVERIFIED_DRY_RUN_NOT_EXECUTED`; gates `NOT_EVALUATED_PLAN_ONLY`

**Geometry / parameter draft**

- Core draft: planar_E_plus_E_symmetric_halves_draft, outer 26.6 x 16.6 mm, side wall 3.0 mm, center leg 9.4 x 1.4 mm, winding clearance 0.3 mm, back plate 3.0 mm, half height 6.0 mm, air gap 0.0 mm.
- Window 20.6 x 10.6 mm; back plate z_min 3.0 mm from core midplane.
- Core material card: `NOT_FILLED_REQUIRES_QUALIFIED_VENDOR_DATASHEET_OR_MATERIAL_CARD` (no numeric material values supplied; material gate passed: False).
- Solution-type applicability:
  - **EddyCurrent** - primary candidate for frequency-domain core loss / inductance study once a material card is validated. API status: Core material setup and nonzero CoreLoss were NOT exercised in V0.1.4-V0.1.7: CoreLoss was enumerated as an available AC Magnetic quantity and returned 0.0 with no core present. Core material property calls and loss-model setup remain UNVERIFIED.
  - **Magnetic Transient** - conditional escalation only if Stage C/operating point shows saturation, DC bias or non-sinusoidal excitation. API status: PyAEDT/AEDT transient solution type, setup properties, nonlinear material setup and loss report names are entirely UNVERIFIED in this repository; no transient solve is planned in V0.1.18.

**Symmetry / simplifications**

- symmetric planar E+E core halves with back plate, outer side walls and center leg; air_gap default 0 mm (parameter for later variants)
- linear core material assumed for EddyCurrent; nonlinear B-H/hysteresis requires Magnetic Transient (not planned)
- no fringing shields, no thermal interface, no encapsulation, no manufacturing tolerances or DRC
- winding remains the Stage B1 equivalent-plate 4-layer model (no spiral turn-arounds) with prescribed currents
- Symmetry note: No symmetry boundary in the first pass; a half-model (symmetry plane) is a possible later memory reduction only after the full model is validated and terminal/return geometry permits it.

**Budget estimates (planning estimates only, not measured)**

| Case | Req. | Freq (kHz) | h (mm) | Elements base (low-high) | Peak GB base (gate) | Case elapsed s base (high) | Timebox s |
|---|---|---|---|---|---|---|---|
| `C_core_eddy_100k_coarse` | yes | 100.0 | 0.2 | 716400 (447750-1074600) | 7.164 (9.164) | 704.8 (1517.0) | 2400 |
| `C_core_eddy_100k_fine` | no | 100.0 | 0.15 | 1216306 (760191-1824459) | 12.163 (14.163) | 1154.7 (2491.8) | 3900 |

- Required cases base elapsed total: 704.8 s; high: 1517.0 s; stage campaign budget: 4200 s.
- Stage max memory gate: 9.164 GB (planning rule; runtime available-memory check mandatory).
- Unbudgeted follow-on `C_core_transient_placeholder`: Magnetic Transient needs a validated nonlinear B-H/hysteresis material card, waveform/time-step/stop-time definition and its own budget; not estimated or scheduled in V0.1.18

**Required exports (planned, not extracted)**

- `C-EXP-01` - CoreLoss total + per core half and SolidLoss per conducting body (winding layers; core if conductive) [W]: raw .sd CoreLoss/SolidLoss entries if present + candidate per-object report/fields-calculator integration; CoreLoss was enumerated in V0.1.7 but never produced a nonzero value (UNVERIFIED for core)
- `C-EXP-02` - terminal V, I and complex power for winding ports (PORT_P, PORT_S), active/reactive power per port; candidate winding inductance/mutual inductance from reactive power or flux linkage (NOT verified) [V, A, W, var, H]: candidate E line integral/terminal reports and flux-linkage integration; treat any inductance estimate as UNVERIFIED until checked against L0/measurement
- `C-EXP-03` - KCL / ampere-turn checks from solved winding terminal currents [A, A-turns]: computed from extracted terminal currents; inherited from Stage B port/terminal table
- `C-EXP-04` - field sampling suggestions: |B| max/mean/quantiles in center leg, outer legs and back plates; B vector along center-leg centreline; H in air gap if air_gap > 0; core loss density; |J| in winding layers [T, A/m, W/m^3, A/m^2]: cut-plane/volume sampling via fields calculator; export coordinate grids with units; hash raw exports and clean raw AEDT files after manifest
- `C-EXP-05` - mesh/convergence/provenance for winding + core + Region; energy balance P_terminal vs SolidLoss + CoreLoss [%, count, W]: convergence.prop, export_mesh_stats per object, setup readback, timestamps

**Pre-registered acceptance gates (all `NOT_EVALUATED_PLAN_ONLY`)**

| Gate | Criterion | Thresholds |
|---|---|---|
| `C-MAT-01` | Qualified core material card present and validated: material name/revision, mu_i (or full B-H), B_sat and its temperature dependence, electrical conductivity, core loss model + coefficients with validity range, temperature range and provenance all populated from a qualified source; currently an unfilled placeholder. | `{"material_card_fields_required": 6}` |
| `C-EDDY-01` | Solution-type applicability decision recorded before any live core run: EddyCurrent selected only when linear sinusoidal steady state without DC-bias saturation applies; otherwise escalate to Magnetic Transient with a separate material/waveform/budget plan. CoreLoss vs SolidLoss treatment and core conductivity treatment documented. | `{"applicable_solution_types_considered": 2}` |
| `C-CONV-01` | Final adaptive pass Energy Error (%) <= 1.0 and Delta Energy (%) <= 1.0; normal completion message with no solver error; mesh statistics and setup readback saved. | `{"delta_energy_pct_max": 1.0, "energy_error_pct_max": 1.0, "planned_min_adaptive_passes": 1}` |
| `C-CORE-01` | CoreLoss is integrated over the core bodies with the validated loss model: CoreLoss > 0 and finite; SolidLoss and CoreLoss are attributed separately per body (core halves vs winding layers); no synthetic/placeholder coefficients allowed. | `{"core_loss_must_be_positive_and_finite": true}` |
| `C-BSAT-01` | Sampled maximum flux density in the core stays below saturation with margin: B_max <= (1 - margin) * B_sat(T) with margin >= 20% using the qualified B_sat; B is sampled in center leg, outer legs and back plates (quantile/max). | `{"core_flux_margin_below_saturation_min": 0.2}` |
| `C-ENERGY-01` | Energy/power balance: abs(P_terminal_active - (SolidLoss_conductors + CoreLoss_core)) / P_terminal_active <= 2%. | `{"core_energy_balance_relative_diff_max": 0.02}` |
| `C-MESH-01` | Two-level mesh convergence including core and winding: abs(R_ac_fine - R_ac_coarse)/R_ac_coarse <= 5% and abs(CoreLoss_fine - CoreLoss_coarse)/CoreLoss_coarse <= 5%; fine mesh requires sufficient host memory. | `{"mesh_convergence_rel_change_max": 0.05}` |
| `C-KCL-01` | Winding terminal KCL and ampere-turn balance inherited from Stage B: abs(sum terminal currents)/I_ref <= 1% and Np*Ip + Ns*Is <= 1% relative from solved terminal currents; the core has no terminals. | `{"ampere_turn_relative_imbalance_max": 0.01, "kcl_relative_imbalance_max": 0.01}` |
| `C-PROV-01` | Solver/version, geometry signature, material/operating point, mesh/setup settings, raw loss files/sha256, messages, timestamps and temp-cleanup manifest saved; old artifacts unchanged. | `{"required": true}` |

**API unverified items**

- Core material setup API (mu_r, conductivity, core loss model and coefficients) and any nonzero CoreLoss setup are unverified; CoreLoss expression was enumerated in V0.1.7 and returned 0.0 with no core present.
- Object-resolved CoreLoss and core loss density export APIs are unverified.
- Magnetic Transient solution type, setup properties, nonlinear B-H material setup, time-stepping controls and transient loss report names are entirely unverified; no transient attempt is planned in V0.1.18.
- Core geometry construction (two symmetric E halves with winding clearance) via PyAEDT box/subtract/unite is unverified.
- Core material card is unfilled: no Stage C live run can start until a qualified vendor datasheet/material card is supplied.
- Air-gap fringing loss, lamination/ferrite eddy homogenisation and temperature-dependent material updates within one solve are outside this plan.

### Stage D - Thermal coupling requirements only (no thermal FEA)

- Prerequisite: Stage B/C loss maps (or explicitly labelled analytical loss estimates) + thermal tool/boundary selection
- Status: `UNVERIFIED_DRY_RUN_NOT_EXECUTED`; gates `NOT_EVALUATED_PLAN_ONLY`

**Geometry / parameter draft**

- Stage D defines NO geometry and NO mesh; it is a thermal coupling requirements plan only.
- Coupling mode: `sequential_one_way_with_optional_weak_two_way_iteration`; ambient 25.0 degC; convergence |dT| <= 1.0 K and |dLoss|/Loss <= 0.01 within max 3 iterations; required margin 10.0 K.
- Claim flags: {'thermal_fea_executed': False, 'thermal_solver_selected': False, 'temperature_field_available': False, 'temperature_rise_result_available': False, 'thermally_qualified': False, 'design_release_usable': False, 'hardware_release_status': 'NOT_RELEASED', 'note': 'Stage D is a requirements/coupling plan only: no thermal solver was run and no temperature value, thermal resistance result or qualification claim is produced.'}

**Symmetry / simplifications**

- not applicable to a Maxwell mesh; thermal model symmetry/tool choices are deferred until a thermal solver is selected
- no lumped thermal network result is claimed; L0 via-array/spreading formulas are inputs only, never FEA results

**Budget estimates (planning estimates only, not measured)**

- Not budgeted: Stage D is a thermal coupling requirements plan only. No thermal FEA tool/method has been selected, no thermal mesh is defined and no temperature-dependent material card exists; therefore no mesh, memory or time number is estimated and no thermal solve is scheduled.

**Required exports (planned, not extracted)**

- `D-LOSS-01` - per-body time-average SolidLoss map [-]: see required_loss_inputs / required_boundary_inputs for detail and status
- `D-LOSS-02` - core loss density distribution [-]: see required_loss_inputs / required_boundary_inputs for detail and status
- `D-LOSS-03` - operating current / phase / harmonic definition [-]: see required_loss_inputs / required_boundary_inputs for detail and status
- `D-LOSS-04` - surface loss flux map for coupling [-]: see required_loss_inputs / required_boundary_inputs for detail and status
- `D-BC-01` - ambient temperature and cooling concept [-]: see required_loss_inputs / required_boundary_inputs for detail and status
- `D-BC-02` - convection/radiation coefficients with provenance and uncertainty [-]: see required_loss_inputs / required_boundary_inputs for detail and status
- `D-BC-03` - PCB/insulation/core conduction stack [-]: see required_loss_inputs / required_boundary_inputs for detail and status
- `D-BC-04` - via-array / spreading thermal resistance model [-]: see required_loss_inputs / required_boundary_inputs for detail and status
- `D-BC-05` - loss-temperature coupling rule [-]: see required_loss_inputs / required_boundary_inputs for detail and status

**Pre-registered acceptance gates (all `NOT_EVALUATED_PLAN_ONLY`)**

| Gate | Criterion | Thresholds |
|---|---|---|
| `D-INPUT-01` | All required loss inputs (D-LOSS-01..03) and boundary inputs (D-BC-01..04) are collected with provenance and uncertainty before any thermal solve starts; currently 0 collected (8 inputs not collected; D-BC-05 coupling rule is defined at L0 only). | `{"required_boundary_inputs_min": 4, "required_loss_inputs_min": 3}` |
| `D-COUPLE-01` | If weak two-way electro-thermal iteration is used: converge within max 3 iterations with abs(dT) <= 1 K and abs(dLoss)/Loss <= 1% between the last two iterations; record iteration history. One-way results must be labelled as fixed-temperature with no feedback claim. | `{"thermal_loss_convergence_relative": 0.01, "thermal_max_iterations": 3.0, "thermal_temperature_convergence_k": 1.0}` |
| `D-MARGIN-01` | Peak temperature stays at least 10 K below the qualified insulation/ambient limit (limit source explicitly recorded, not a repository default); hotspot locations review complete. | `{"thermal_temperature_margin_k": 10.0}` |
| `D-NOCLAIM-01` | No thermal FEA, temperature-rise, thermal-qualification or design-release claim may be made until a real thermal solver run with saved settings, mesh, convergence and independent check exists; all claim flags must stay False before that. | `{"claim_flags_must_be_false": true}` |

**API unverified items**

- Thermal solver/tool selection (Icepak, Mechanical or external thermal tool) is not made; PyAEDT thermal coupling APIs are unverified.
- Loss-density map export from Maxwell to a thermal mesh (volume/surface loss mapping and interpolation-error control) is unverified.
- Automated weak electro-thermal iteration (update sigma(T), re-run field model, remap losses) is unverified and not implemented.
- Thermal boundary conditions (convection/radiation coefficients, TIM/dielectric thermal conductivities, via-array/spreading thermal resistance) are not defined.
- No thermal FEA run exists; no temperature value, temperature rise, thermal resistance or qualification claim is produced by Stage D.

## 4. Budget methodology (planning estimates)

- **element_scaling_rule:** elements(level) = 179100 * geometry_factor(level) * (0.20e-3 / mesh_max_length_m) ** 1.84
- **element_scaling_basis:** two historical 2via coupon points: 0.20 mm -> 179100 total elements; 0.15 mm -> 303940 total elements (ratio 1.697). Exponent 1.84 reproduces the observed refinement ratio. Geometry factors for pads/antipad, 4-layer winding and core are engineering planning multipliers, not measured values.
- **memory_rule:** peak_gb(level) = elements(level) / 1e6 * 10.0 GB (planning assumption; process peak memory was never recorded in V0.1.4-V0.1.7); memory_gate_gb = max(5.0, base_peak_gb + 2.0 GB headroom)
- **time_rule:** solve_s(level) = elements(level) * 2 adaptive passes * rate(level) + overhead(level); rates low/base/high = 0.32/0.45/0.65 ms per element-pass; overhead low/base/high = 40/60/120 s per case. Observed history: 131.8-144.8 s solve at ~179k elements, 227.6-370.4 s solve at ~304k elements, total case 182.5-411.6 s.
- **worst_case_passes:** adaptive pass count is capped at 12; observed runs converged in 2 passes. Worst-case time assumes all 12 passes and scales linearly; it is reported for budgeting, not expected.
- **known_risk:** V0.1.5 recorded one 'Memory allocation error' on 400k_fine (0.15 mm, 303941 elements) on the same 15.788 GB host, so element-count estimates alone do not guarantee memory availability; a runtime available-memory gate is mandatory before any future live attempt.

- Totals: required cases base = 2742.6 s, high = 5608.6 s (coarse/fine second-wave cases excluded where optional).

## 5. Plan summary and release status

- Stages: A, B, C, D; planned cases: 11 (6 required, 5 optional); gates: 32 with 0 evaluated.
- Spec-level checks (not solver results): {"note": "spec-level arithmetic/geometry checks only; NOT solver validation and NOT a release gate result", "stage_a_excitation_kcl_ok": true, "stage_a_spec_geometry_ok": true, "stage_b_spec_checks_ok": true, "stage_c_geometry_ok": true, "stage_c_material_gate_passed": false, "stage_d_requirements_ok": true}

**Limitations**

- PLAN ONLY: zero new solver runs in V0.1.18; every case/operation/gate is unexecuted and evaluated=False; no design release.
- Budgets are planning estimates scaled from 2via coupon history (179100/303940 elements, 2 passes); geometry multipliers are engineering assumptions, not measurements, and process peak memory was never recorded.
- Stage A/B/C/D specs are simplified research models/specs, not a complete planar transformer or manufacturing layout; no insulation, creepage/clearance, DRC or fabrication qualification.
- Stage B uses equivalent solid plates in B1; physical multi-turn spirals/turn-arounds and parallel-bus connections are not generated; parallel current sharing is prescribed, not solved.
- Stage C core material card is unfilled (no numeric material data) and CoreLoss/Magnetic Transient APIs are unverified; no core loss or saturation result exists.
- Stage D is a thermal requirements plan only: no thermal solver run, no temperature field, no temperature rise, no thermal qualification.
- Existing V0.1.4/V0.1.6/V0.1.7 evidence is quoted read-only; V0.1.4 and V0.1.7 remain UNVERIFIED_LIVE (V0.1.7 is quasi-DC EddyCurrent, not a certified R_dc), V0.1.6 remains a simplified 2via coupon benchmark.
- Hardware remains NOT_RELEASED; nothing here authorizes energization, fabrication or design release.

