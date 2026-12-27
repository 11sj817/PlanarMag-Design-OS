# BENCHMARK-001 summary

**Teaching assumptions only; NOT manufacturer parameters; NOT_RELEASED.**

## L0 reference (0.30 mm finished hole, 25 µm plating, 1.60 mm effective length)

- Barrel area: 0.02552544 mm²
- Single-via DC resistance (ρ20 = 1.724e-8 Ω·m): 1.080647 mΩ
- Minimum vias for 66.64 A via-group RMS and 0.25 W budget (ideal equal sharing): **20** (loss 0.239952 W)
- Diameter required for N=20: **0.286937 mm** (0.25 mm fails, 0.30 mm passes)

## Outputs

- `../projects/BENCHMARK-001/`: protocol JSON and README.
- `../artifacts/benchmark-001/`: 10-point diameter/plating table, foil-width table, 4 copper-exit variants, 73-candidate L0 scan, 70-point Pareto front, figures.
- `../databases/simulation_factory.sqlite`: 31 real FEMM 2-D DC current-flow coupons (20 initial, 6 active-learning, 5 untouched verification) linked to `BENCHMARK-001`.
- Full report: `../artifacts/V0_1_RUN_REPORT.md`.

## Not verified by this benchmark

High-frequency AC copper loss, 3-D end/via current crowding, thermal rise, insulation/partial discharge, core saturation, manufacturing DRC release or hardware safety. Maxwell 3-D and PLECS were not executed in V0.1.
