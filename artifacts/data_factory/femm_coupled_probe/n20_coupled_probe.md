# FEMM coupled via-barrel-resistance probe — BENCHMARK-001 N=20 (best vs worst fixed-0 V layout)

- Status: **VERIFIED** (tier `L2_FEMM_2D`; DC 2-D research model only; NOT_RELEASED)
- Generated (UTC): 2026-12-28T01:57:06.849681+00:00
- Total wall time: 52.33 s
- Method: extract the 21x21 sheet conductance matrix per layout with N+1 = 21 FEMM voltage-excitation solves (port 0 = inlet, ports 1..20 = via electrodes; same mesh reused), connect each via through constant R_b = 1.080647 mOhm to the 0 V return and solve (I_N + G_vv diag(R_b)) I = -G_vi V_in exactly; 1 extra direct FEMM verification solve per layout with via electrodes held at the coupled potentials. The existing layout_n20 fixed-0 V artifacts are loaded read-only as the old-model reference.

## Summary

| layout | metric | old fixed-0 V | coupled barrel-R | change |
|---|---|---:|---:|---:|
| layout20-r5c4-rect-p1.0 | sharing factor (-) | 3.3052 | 1.2145 | -63.25% |
| layout20-r5c4-rect-p1.0 | K_geom,total (-) | 1.4628 | 1.1468 | -21.60% |
| layout20-r5c4-rect-p1.0 | K_geom,sheet (-) | 1.0249 | 1.1307 | +10.32% |
| layout20-r5c4-rect-p1.0 | R_total_eff (mOhm) | 0.41160 | 0.32268 | -21.60% |
| layout20-r5c4-rect-p1.0 | R_sheet_eff (mOhm) | 0.23300 | 0.25706 | +10.32% |
| layout20-r5c4-rect-p1.0 | R_barrel_eff (mOhm) | 0.17859 | 0.06562 | -63.25% |
| layout20-r5c4-rect-p1.0 | P_sheet (mW) | 0.2330 | 0.2571 | +10.32% |
| layout20-r5c4-rect-p1.0 | P_barrel (mW) | 0.1786 | 0.0656 | -63.25% |
| layout20-r5c4-rect-p1.0 | P_total (mW) | 0.4116 | 0.3227 | -21.60% |
| layout20-r5c4-rect-p1.0 | I_max/I_mean (-) | 4.201 | 1.798 | -57.20% |
| layout20-r5c4-rect-p1.0 | I_min/I_mean (-) | 0.0023 | 0.5006 | +21701.40% |
| layout20-r4c5-staggered-p1.4 | sharing factor (-) | 4.5268 | 1.5036 | -66.78% |
| layout20-r4c5-staggered-p1.4 | K_geom,total (-) | 1.7727 | 1.3287 | -25.05% |
| layout20-r4c5-staggered-p1.4 | K_geom,sheet (-) | 1.1181 | 1.2871 | +15.11% |
| layout20-r4c5-staggered-p1.4 | R_total_eff (mOhm) | 0.49879 | 0.37385 | -25.05% |
| layout20-r4c5-staggered-p1.4 | R_sheet_eff (mOhm) | 0.25419 | 0.29261 | +15.11% |
| layout20-r4c5-staggered-p1.4 | R_barrel_eff (mOhm) | 0.24459 | 0.08124 | -66.78% |
| layout20-r4c5-staggered-p1.4 | P_sheet (mW) | 0.2542 | 0.2926 | +15.11% |
| layout20-r4c5-staggered-p1.4 | P_barrel (mW) | 0.2446 | 0.0812 | -66.78% |
| layout20-r4c5-staggered-p1.4 | P_total (mW) | 0.4988 | 0.3739 | -25.05% |
| layout20-r4c5-staggered-p1.4 | I_max/I_mean (-) | 6.065 | 2.527 | -58.33% |
| layout20-r4c5-staggered-p1.4 | I_min/I_mean (-) | 0.0004 | 0.3155 | +72145.03% |

## Findings

- **best_fixed0v** (`layout20-r5c4-rect-p1.0`): sharing_factor 3.3052 -> 1.2145 (-63.25%); K_geom,total 1.4628 -> 1.1468 (-21.60%); K_geom,sheet 1.0249 -> 1.1307 (+10.32%); R_total 0.41160 -> 0.32268 mOhm; P_sheet 0.2330 -> 0.2571 mW; P_barrel 0.1786 -> 0.0656 mW; I_max/I_mean 4.201 -> 1.798; I_min/I_mean 0.0023 -> 0.5006. Direct FEMM check differs by 9.42e-15*I_total in via current and 6.39e-14 in sheet loss.
- **worst_fixed0v** (`layout20-r4c5-staggered-p1.4`): sharing_factor 4.5268 -> 1.5036 (-66.78%); K_geom,total 1.7727 -> 1.3287 (-25.05%); K_geom,sheet 1.1181 -> 1.2871 (+15.11%); R_total 0.49879 -> 0.37385 mOhm; P_sheet 0.2542 -> 0.2926 mW; P_barrel 0.2446 -> 0.0812 mW; I_max/I_mean 6.065 -> 2.527; I_min/I_mean 0.0004 -> 0.3155. Direct FEMM check differs by 7.49e-15*I_total in via current and 2.19e-14 in sheet loss.
- Layout gap (worst - best) in K_geom,total: old fixed-0 V 0.3099 (1.7727 vs 1.4628) vs coupled 0.1819 (1.3287 vs 1.1468). Ranking by K_geom,total is best=`r5c4-rect-p1.0`, worst=`r4c5-staggered-p1.4` under both models: YES.
- Sharing gap (worst - best): old 1.2216 vs coupled 0.2891. With fixed 0 V, current crowds into the vias nearest the inlet and the barrel drop is ignored; coupling the constant barrel resistance v_k = R_b I_k equalizes the electrode potentials and strongly reduces the unphysical current spread, lowering total effective resistance and K_geom,total while raising sheet spreading loss and lowering barrel loss.

## best_fixed0v — `layout20-r5c4-rect-p1.0`

- Design: 5 rows (y) x 4 cols (x), rect, pitch 1.00 x 1.00 mm, pad_width 6.50 mm, d=0.30 mm, plating=25.0 um, L_barrel=1.60 mm, t_cu=35.0 um
- Extraction: 21 solves in 25.40 s (per solve 0.89–1.31 s); mesh 6209 nodes / 12185 elements, identical across all ports: True; matches layout_n20 reference mesh: True
- Conductance matrix: reciprocity 3.07e-16; row-sum residual 1.26e-14; min eigenvalue 7.987e-12 S (rel 1.20e-15); min eigenvalue G_vv 171.037 S; block-vs-port power 2.42e-14
- Coupled network: KCL residual 2.35e-14; energy balance 0.00e+00; barrel law 0.00e+00; non-negativity True; condition(B) 9.72
- Direct FEMM verification: via-current diff 9.42e-15*I_total; sheet loss diff 6.39e-14; V_in diff 1.29e-14; direct solve 2.23 s
- Reference agreement: fixed-0 V from G vs layout_n20 artifact max current diff 4.75e-15*I_total, p_sheet diff 6.47e-14
- Failed checks: none

| k | row | col | x (mm) | y (mm) | I_old (A) | I_fixed0V_from_G (A) | I_coupled (A) | v_electrode (mV) | I_direct FEMM (A) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 0 | 0 | 3.00 | 1.25 | 0.210070 | 0.210070 | 0.089906 | 0.0972 | 0.089906 |
| 1 | 0 | 1 | 4.00 | 1.25 | 0.030723 | 0.030723 | 0.055482 | 0.0600 | 0.055482 |
| 2 | 0 | 2 | 5.00 | 1.25 | 0.007705 | 0.007705 | 0.036747 | 0.0397 | 0.036747 |
| 3 | 0 | 3 | 6.00 | 1.25 | 0.002569 | 0.002569 | 0.028448 | 0.0307 | 0.028448 |
| 4 | 1 | 0 | 3.00 | 2.25 | 0.159165 | 0.159165 | 0.084725 | 0.0916 | 0.084725 |
| 5 | 1 | 1 | 4.00 | 2.25 | 0.007545 | 0.007545 | 0.050763 | 0.0549 | 0.050763 |
| 6 | 1 | 2 | 5.00 | 2.25 | 0.000665 | 0.000665 | 0.033154 | 0.0358 | 0.033154 |
| 7 | 1 | 3 | 6.00 | 2.25 | 0.000294 | 0.000294 | 0.025853 | 0.0279 | 0.025853 |
| 8 | 2 | 0 | 3.00 | 3.25 | 0.155697 | 0.155697 | 0.083335 | 0.0901 | 0.083335 |
| 9 | 2 | 1 | 4.00 | 3.25 | 0.006518 | 0.006518 | 0.049422 | 0.0534 | 0.049422 |
| 10 | 2 | 2 | 5.00 | 3.25 | 0.000323 | 0.000323 | 0.032084 | 0.0347 | 0.032084 |
| 11 | 2 | 3 | 6.00 | 3.25 | 0.000115 | 0.000115 | 0.025029 | 0.0270 | 0.025029 |
| 12 | 3 | 0 | 3.00 | 4.25 | 0.159057 | 0.159057 | 0.084708 | 0.0915 | 0.084708 |
| 13 | 3 | 1 | 4.00 | 4.25 | 0.007565 | 0.007565 | 0.050760 | 0.0549 | 0.050760 |
| 14 | 3 | 2 | 5.00 | 4.25 | 0.000666 | 0.000666 | 0.033153 | 0.0358 | 0.033153 |
| 15 | 3 | 3 | 6.00 | 4.25 | 0.000294 | 0.000294 | 0.025850 | 0.0279 | 0.025850 |
| 16 | 4 | 0 | 3.00 | 5.25 | 0.209941 | 0.209941 | 0.089900 | 0.0972 | 0.089900 |
| 17 | 4 | 1 | 4.00 | 5.25 | 0.030812 | 0.030812 | 0.055484 | 0.0600 | 0.055484 |
| 18 | 4 | 2 | 5.00 | 5.25 | 0.007707 | 0.007707 | 0.036749 | 0.0397 | 0.036749 |
| 19 | 4 | 3 | 6.00 | 5.25 | 0.002569 | 0.002569 | 0.028446 | 0.0307 | 0.028446 |

## worst_fixed0v — `layout20-r4c5-staggered-p1.4`

- Design: 4 rows (y) x 5 cols (x), staggered, pitch 1.40 x 1.40 mm, pad_width 6.50 mm, d=0.30 mm, plating=25.0 um, L_barrel=1.60 mm, t_cu=35.0 um
- Extraction: 21 solves in 21.72 s (per solve 0.86–1.23 s); mesh 6009 nodes / 11794 elements, identical across all ports: True; matches layout_n20 reference mesh: True
- Conductance matrix: reciprocity 5.37e-16; row-sum residual 1.32e-14; min eigenvalue 8.504e-12 S (rel 1.54e-15); min eigenvalue G_vv 128.917 S; block-vs-port power 1.56e-14
- Coupled network: KCL residual 7.55e-15; energy balance 0.00e+00; barrel law 0.00e+00; non-negativity True; condition(B) 7.75
- Direct FEMM verification: via-current diff 7.49e-15*I_total; sheet loss diff 2.19e-14; V_in diff 3.63e-15; direct solve 2.30 s
- Reference agreement: fixed-0 V from G vs layout_n20 artifact max current diff 1.83e-15*I_total, p_sheet diff 3.41e-15
- Failed checks: none

| k | row | col | x (mm) | y (mm) | I_old (A) | I_fixed0V_from_G (A) | I_coupled (A) | v_electrode (mV) | I_direct FEMM (A) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 0 | 0 | 3.00 | 1.15 | 0.297396 | 0.297396 | 0.126350 | 0.1365 | 0.126350 |
| 1 | 0 | 1 | 4.40 | 1.15 | 0.038002 | 0.038002 | 0.072146 | 0.0780 | 0.072146 |
| 2 | 0 | 2 | 5.80 | 1.15 | 0.005312 | 0.005312 | 0.041743 | 0.0451 | 0.041743 |
| 3 | 0 | 3 | 7.20 | 1.15 | 0.000803 | 0.000803 | 0.025516 | 0.0276 | 0.025516 |
| 4 | 0 | 4 | 8.60 | 1.15 | 0.000139 | 0.000139 | 0.018128 | 0.0196 | 0.018128 |
| 5 | 1 | 0 | 3.70 | 2.55 | 0.117261 | 0.117261 | 0.093925 | 0.1015 | 0.093925 |
| 6 | 1 | 1 | 5.10 | 2.55 | 0.008147 | 0.008147 | 0.052684 | 0.0569 | 0.052684 |
| 7 | 1 | 2 | 6.50 | 2.55 | 0.000728 | 0.000728 | 0.030797 | 0.0333 | 0.030797 |
| 8 | 1 | 3 | 7.90 | 2.55 | 0.000081 | 0.000081 | 0.019838 | 0.0214 | 0.019838 |
| 9 | 1 | 4 | 9.30 | 2.55 | 0.000022 | 0.000022 | 0.015774 | 0.0170 | 0.015774 |
| 10 | 2 | 0 | 3.00 | 3.95 | 0.303233 | 0.303233 | 0.126029 | 0.1362 | 0.126029 |
| 11 | 2 | 1 | 4.40 | 3.95 | 0.029942 | 0.029942 | 0.070617 | 0.0763 | 0.070617 |
| 12 | 2 | 2 | 5.80 | 3.95 | 0.002712 | 0.002712 | 0.040281 | 0.0435 | 0.040281 |
| 13 | 2 | 3 | 7.20 | 3.95 | 0.000289 | 0.000289 | 0.024344 | 0.0263 | 0.024344 |
| 14 | 2 | 4 | 8.60 | 3.95 | 0.000041 | 0.000041 | 0.017082 | 0.0185 | 0.017082 |
| 15 | 3 | 0 | 3.70 | 5.35 | 0.171174 | 0.171174 | 0.099090 | 0.1071 | 0.099090 |
| 16 | 3 | 1 | 5.10 | 5.35 | 0.020982 | 0.020982 | 0.056069 | 0.0606 | 0.056069 |
| 17 | 3 | 2 | 6.50 | 5.35 | 0.003149 | 0.003149 | 0.032729 | 0.0354 | 0.032729 |
| 18 | 3 | 3 | 7.90 | 5.35 | 0.000496 | 0.000496 | 0.020814 | 0.0225 | 0.020814 |
| 19 | 3 | 4 | 9.30 | 5.35 | 0.000092 | 0.000092 | 0.016044 | 0.0173 | 0.016044 |

## Checks summary

- `all_requested_layouts_completed`: True
- `all_layouts_verified`: True
- `ranking_preserved_best_below_worst`: True

## Limitations and integration notes

- DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss.
- 2-D planar sheet only: no 3-D barrel geometry, pad/antipad capacitance, dielectric loss, magnetic/core effects.
- Barrel resistance is a lumped constant R_b(T) per via (d_finished=0.30 mm, plating 25 um, L=1.60 mm, rho(20 degC)); no barrel current crowding and no thermal feedback/temperature rise.
- The 2-D sheet still models each via hole as an insulating circle with an equipotential wall boundary; G is exact for the extracted FEMM discretisation, not for continuum physics beyond it.
- Mesh-size / arc-segment convergence of the coupled K_geom,total was not re-run for N=20 in this bounded experiment; the mesh matches the existing layout_n20 fixed-0 V solve (0.15 mm block mesh, 12 deg arc segments).
- Layout_scan samples are engineering studies only and must not enter model training/evaluation splits (LAYOUT_SCAN).
- Teaching geometry; NOT_RELEASED, not fabrication-ready, not insulation or thermal qualified.
- Keep adapter.solve_via_coupon as the default; coupled model is opt-in (via_coupling='barrel_network').
- Extraction costs N+1 = 21 FEMM solves per layout with the same mesh reused (document built once, conductor voltages switched); cache G per geometry/mesh if reused.
- Record G, R_b(T), mesh counts, checks and reference artifact hashes in the run artifact/schema when promoting beyond prototype.
- The best/worst ranking by K_geom,total is preserved here, but the fixed-0 V model materially overstates current crowding and total K_geom; do not use fixed-0 V barrel-loss corrections as final DC values without coupled verification.
