# FEMM coupled via-barrel-resistance probe (3x3 coupon)

- Status: **VERIFIED** (tier `L2_FEMM_2D`; scope: DC 2-D prototype, NOT_RELEASED)
- Generated (UTC): 2026-12-28T01:51:52.393425+00:00
- Coupon: `3x3-r3c3-rect-p1.2x1.0` — 3x3 rect, pitch_x=1.20 mm, pitch_y=1.00 mm, d_finished=0.30 mm, plating=25.0 um, barrel_length=1.60 mm, t_cu=35.0 um, T=20.0 degC, I_total=1.000 A
- Barrel resistance per via: R_b = 1.080647 mOhm (rho_eff = 1.724000e-08 Ohm*m)

## Method and cost

1. Extract the (N+1)x(N+1) sheet conductance matrix G (port 0 = inlet, ports 1..N = via electrodes) from N+1 FEMM current-flow solves: port p driven at 1 V, all other ports at 0 V; the measured injected port currents form column p of G.
2. Connect each via electrode k through its own constant barrel resistance R_b to the common 0 V return (v_k = R_b * I_k) and solve the coupled linear system (I_N + G_vv diag(R_b)) I = -G_vi V_in, I_total = G_ii V_in + G_iv diag(R_b) I exactly (no iteration).
3. Extraction cost: **10 FEMM solves** for 9 vias (total extraction 10.93 s, per-solve 0.85–1.25 s, mesh counts identical across ports: True, nodes=4448, elements=8674).
4. Verification solves: 1 old-adapter fixed-0 V solve (1.48 s) and 1 direct FEMM solve holding via electrodes at the coupled potentials (1.33 s).
5. Scope: still DC (0 Hz), 2-D planar sheet, isothermal, lumped constant barrel resistor per via; no AC skin/proximity/eddy loss, no 3-D barrel geometry, no thermal feedback.

## Conductance matrix quality (extraction)

| check | value |
|---|---:|
| reciprocity max abs asymmetry / scale (raw G vs G^T) | 3.239e-16 |
| row-sum residual / scale (raw / symmetrized G) | 1.501e-14 / 1.526e-14 |
| min eigenvalue of symmetrized G | -2.490811e-11 S (rel -3.942e-15) |
| min eigenvalue of G_vv (via submatrix) | 2.459215e+02 S |
| max block-integral power vs driven-port power | 1.509e-14 |
| max voltage prescription deviation | 1.110e-15 V |

## Old fixed-0 V vs coupled barrel-resistance model

| metric | old fixed-0 V (adapter) | fixed-0 V from G | coupled network | direct FEMM check | coupled vs old |
|---|---:|---:|---:|---:|---:|
| sharing factor N*sum(I_k^2)/I_total^2 (-) | 2.5258 | 2.5258 | 1.1106 | — | -56.03% |
| K_geom,total = R_total_eff/R_total_ideal (-) | 1.3907 | 1.3907 | 1.1143 | — | -19.88% |
| K_geom,sheet = R_sheet_eff/R_sheet_ideal (-) | 1.0217 | 1.0217 | 1.1154 | — | +9.17% |
| R_sheet_eff (mOhm) | 0.37745 | 0.37745 | 0.41207 | 0.41207 | +9.17% |
| R_barrel_eff (mOhm) | 0.30327 | 0.30327 | 0.13335 | — | -56.03% |
| R_total_eff (mOhm) | 0.68073 | 0.68073 | 0.54543 | — | -19.88% |
| P_sheet (mW) | 0.3775 | 0.3775 | 0.4121 | 0.4121 | +9.17% |
| P_barrel = R_b*sum(I_k^2) (mW) | 0.3033 | 0.3033 | 0.1334 | — | -56.03% |
| P_total (mW) | 0.6807 | 0.6807 | 0.5454 | — | -19.88% |
| I_max / I_mean (-) | 2.907 | 2.907 | 1.463 | — | -49.68% |
| I_min / I_mean (-) | 0.0141 | 0.0141 | 0.6441 | — | +4462.82% |
| via inlet potential V_in (mV) | 0.3775 | 0.3775 | 0.5454 | 0.5454 | — |

Note: the old adapter does not report P_barrel or V_in directly; they are derived from its reported via currents and R_b (P_barrel = R_b*sum(I_k^2), V_in = R_sheet_eff*I_total; the direct check reports V_in explicitly). R_total_eff = (P_sheet + P_barrel)/I_total^2.

## Per-via currents and electrode potentials

| k | row | col | x (mm) | y (mm) | I_old (A) | I_coupled (A) | v_electrode (mV) | I_direct FEMM (A) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 0 | 0 | 3.00 | 1.00 | 0.322984 | 0.162530 | 0.1756 | 0.162530 |
| 1 | 0 | 1 | 4.20 | 1.00 | 0.032631 | 0.100255 | 0.1083 | 0.100255 |
| 2 | 0 | 2 | 5.40 | 1.00 | 0.005272 | 0.073885 | 0.0798 | 0.073885 |
| 3 | 1 | 0 | 3.00 | 2.00 | 0.263957 | 0.158304 | 0.1711 | 0.158304 |
| 4 | 1 | 1 | 4.20 | 2.00 | 0.012726 | 0.096787 | 0.1046 | 0.096787 |
| 5 | 1 | 2 | 5.40 | 2.00 | 0.001569 | 0.071571 | 0.0773 | 0.071571 |
| 6 | 2 | 0 | 3.00 | 3.00 | 0.322955 | 0.162532 | 0.1756 | 0.162532 |
| 7 | 2 | 1 | 4.20 | 3.00 | 0.032634 | 0.100252 | 0.1083 | 0.100252 |
| 8 | 2 | 2 | 5.40 | 3.00 | 0.005272 | 0.073884 | 0.0798 | 0.073884 |

## KCL, energy conservation and non-negativity checks

| check | value | criterion | pass |
|---|---:|---:|:---:|
| network KCL residual (inlet/via/sum, rel to I_total) | 2.420e-14 | < 1e-06 | YES |
| energy balance |V_in*I_total - (P_sheet+P_barrel)| / V_in*I_total | 1.988e-16 | < 1e-06 | YES |
| sheet loss identity (port power vs v^T G v) | 2.631e-16 | < 1e-06 | YES |
| barrel law max|v_k - R_b I_k| / (R_b I_total) | 0.000e+00 | < 1e-09 | YES |
| non-negativity (all I_k, v_k, losses >= 0 within tol) | min(I_k)=7.157e-02 A, min(v_k)=7.734e-05 V | tolerance | YES |
| direct FEMM check: max |I_direct - I_coupled| / I_total | 1.965e-14 | < 1e-02 | YES |
| direct FEMM check: |P_sheet_direct - P_sheet_network| / P_sheet_network | 7.367e-15 | < 1e-02 | YES |
| direct FEMM check: |V_in_direct - V_in_network| / V_in_network | 3.180e-15 | < 1e-02 | YES |
| direct FEMM KCL residual / I_total | 1.865e-14 | < 1e-5 | YES |

## Findings

- Coupling the barrel resistance changes the via current sharing from sharing_factor = 2.5258 (old fixed-0 V) to 1.1106 (-56.03%). The old fixed-0 V model lets current crowd into the vias closest to the inlet; the barrel voltage drop v_k = R_b I_k raises the potential of heavily loaded vias and pushes current toward the far vias (see per-via table).
- K_geom,total = R_total_eff / R_total_ideal changes from 1.3907 (old) to 1.1143 (coupled, -19.88%); i.e. the coupled result is 19.88% lower. The old fixed-0 V model does NOT minimize total dissipation (sheet + barrel): it minimizes sheet dissipation only, so its total effective resistance is an upper bound relative to the consistent coupled solution (Thomson principle).
- P_sheet changes from 0.3775 mW to 0.4121 mW (+9.17%) and P_barrel from 0.3033 mW to 0.1334 mW (-56.03%); total loss changes from 0.6807 mW to 0.5454 mW (-19.88%).
- Direct FEMM verification with the coupled electrode potentials reproduces the network via currents to 1.965e-14 * I_total, sheet loss to 7.367e-15 and inlet potential to 3.180e-15.

## Checks summary

- `barrel_r_consistent_with_analytical`: True
- `extraction_reciprocity_ok`: True
- `extraction_row_sum_ok`: True
- `extraction_passivity_ok`: True
- `extraction_block_power_ok`: True
- `extraction_mesh_consistent`: True
- `coupled_kcl_ok`: True
- `coupled_energy_ok`: True
- `coupled_power_identity_ok`: True
- `coupled_barrel_law_ok`: True
- `coupled_non_negativity_ok`: True
- `direct_femm_status_ok`: True
- `direct_via_currents_agree_ok`: True
- `direct_sheet_loss_agree_ok`: True
- `direct_vin_agree_ok`: True
- `old_adapter_status_ok`: True
- `old_from_G_matches_adapter_ok`: True
- `old_metric_wrapper_matches_adapter_ok`: True

## Limitations and integration notes

- DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss.
- 2-D planar sheet only: no 3-D barrel geometry, pad/antipad capacitance, dielectric loss or magnetic/core effects.
- Barrel resistance is a lumped constant R_b(T) per via (finished hole diameter, plating thickness, barrel length, rho(T)); no current crowding inside the barrel, no thermal feedback or temperature rise.
- The 2-D sheet still models each via hole as an insulating circle with an equipotential wall boundary; the port conductance matrix is exact for the FEMM discretisation/mesh used, not for continuum physics beyond it.
- Prototype evidence on one 3x3 teaching coupon; mesh-size convergence of K_geom,total for the coupled model was not re-run here (old adapter mesh study does not transfer automatically).
- Geometry is a teaching coupon; NOT_RELEASED, not fabrication-ready, not insulation/thermal qualified.
- Keep adapter.solve_via_coupon as the default; add an opt-in flag (e.g. via_coupling='fixed0v' | 'barrel_network') once accepted.
- Cache/reuse the extracted conductance matrix per coupon geometry + mesh: N+1 solves per layout is the dominant cost; a layout scan with 12 candidates would need 12*(N+1) solves (260 solves for N=20) unless a shared-mesh/multi-excitation path is added.
- If promoted, export the coupled entry point from solvers/femm/__init__.py and record the G matrix, R_b(T), mesh and checks in the run artifact/schema (schema_version bump).
- For N=20, the same method costs 21 FEMM solves; verify runtime under the shared lock before enabling in factory scans.
