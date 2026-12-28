# BENCHMARK-001 N=20 coupled via-barrel-resistance run — all 12 layouts (method + compact summary)

- Status: **VERIFIED** (`L2_FEMM_2D`; DC 0 Hz 2-D planar research model only; **NOT_RELEASED**)
- Generated (UTC): 2026-12-28T03:50:50.166631+00:00
- Layouts: 12/12 VERIFIED (attempted 12)
- Scope: BENCHMARK-001 N=20 (r5c4/r4c5 x rect/staggered x pitch 1.0/1.2/1.4 mm, pad_width 6.5 mm); DC 0 Hz, 2-D planar, isothermal, lumped via-barrel resistors; no AC skin/proximity/eddy loss, no 3-D barrel, no thermal feedback; teaching coupon, not fabrication-ready.

## Method

1. Each layout extracts the 21x21 sheet conductance matrix G with N+1 = 21 FEMM current-flow solves (port 0 = inlet, ports 1..20 = via electrodes, row-major hole order). Solve p sets port p = 1 V and all other ports = 0 V; port currents injected into the sheet form column p of G; the mesh is built once and reused across all 21 excitations.
2. Each via electrode k is connected to the common 0 V return through its lumped barrel resistor R_b = rho(T) * L_barrel / (pi * t * (d_finished + t)) at 20 degC (0.30 mm finished hole, 25 um plating, 1.60 mm barrel, rho(20 degC) = 1.724e-8 Ohm*m -> 1.080647 mOhm per via, 20 vias). The coupled network (I_N + G_vv diag(R_b)) I = -G_vi V_in with I_total = G_ii V_in + G_iv diag(R_b) I is solved exactly in one linear solve.
3. One extra direct FEMM solve per layout fixes the inlet current at 1 A and holds each via electrode at the coupled potential v_k to verify the sheet solution.
4. Fixed-0 V reference metrics are read-only from `artifacts/data_factory/femm_layout_n20/<coupon_id>/<coupon_id>.json` (existing L2 DC adapter results).
5. Reuse: 2 layouts reused from `n20_coupled_probe.json` after coupon/口径 re-validation and recomputation from stored G (layout20-r5c4-rect-p1.0, layout20-r4c5-staggered-p1.4); 10 layouts run with real FEMM in this run (layout20-r5c4-rect-p1.2, layout20-r5c4-rect-p1.4, layout20-r4c5-rect-p1.0, layout20-r5c4-staggered-p1.0, layout20-r4c5-rect-p1.2, layout20-r5c4-staggered-p1.2, layout20-r5c4-staggered-p1.4, layout20-r4c5-rect-p1.4, layout20-r4c5-staggered-p1.0, layout20-r4c5-staggered-p1.2).
6. New layouts run serially, one worker subprocess per layout with a hard timeout; each worker uses `FemmSession` (built-in cross-process lock). The compact JSON summary is checkpointed atomically after every layout; failures are recorded without discarding completed layouts.

## Raw artifacts

- Temporary root: `D:\Temp\19863\opencode\femm_n20_full`
- Recorded raw files: 84 files, 16971095 bytes; per-layout file list/size/SHA-256 is in `layouts[*].raw_artifacts`.
- Deleted after summary: True (temp root exists after delete: False). Reused best/worst raw files were copied from the pre-existing `artifacts/data_factory/femm_coupled_probe/n20_raw` (originals retained untouched); the temp copies were deleted.

## Key results (compact, from summary JSON)

- Coupled sharing factor S: 1.2145 (layout20-r5c4-rect-p1.0) .. 1.5036 (layout20-r4c5-staggered-p1.4), mean 1.3459
- Coupled K_geom,total: 1.1468 (layout20-r5c4-rect-p1.0) .. 1.3287 (layout20-r4c5-staggered-p1.4), mean 1.2273
- Coupled K_geom,sheet: 1.1307 .. 1.2871, mean 1.1991
- Barrel loss at 66.64 A RMS, 20 degC: 0.2914 W .. 0.3608 W, mean 0.3230 W
- 0.25 W barrel-budget passes at 20 degC: 0/12 layouts; fixed-S N_min range: [24, 29] (same convention as scripts/assess_n20_coupled_loss.py)
- Best/worst by coupled K_geom,total: layout20-r5c4-rect-p1.0 / layout20-r4c5-staggered-p1.4; best/worst preserved vs fixed-0 V ranking: True

## Limitations

- DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss.
- 2-D planar sheet only: no 3-D barrel geometry, pad/antipad capacitance, dielectric loss, magnetic/core effects.
- Barrel resistance is a lumped constant R_b(20 degC) per via (d_finished=0.30 mm, plating 25 um, L=1.60 mm); no barrel current crowding, no temperature rise/thermal feedback.
- The 2-D sheet still models each via hole as an insulating circle with an equipotential wall boundary; G is exact for the extracted FEMM discretisation, not for continuum physics beyond it.
- Mesh-size / arc-segment convergence of the coupled N=20 K_geom was not re-run here; the mesh matches the existing layout_n20 fixed-0 V solves (0.15 mm block mesh, 12 deg arc segments).
- Layout_scan samples are engineering studies only and must not enter model training/evaluation splits (LAYOUT_SCAN).
- The 66.64 A RMS via-group value is a teaching assumption, never DC output current and never a manufacturer parameter; N_min with fixed S is an order-of-magnitude teaching estimate, not a design rule.
- Teaching geometry; NOT_RELEASED, not fabrication-ready, not insulation or thermal qualified.
