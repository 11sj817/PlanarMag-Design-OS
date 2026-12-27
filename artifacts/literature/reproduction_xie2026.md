# Literature reproduction: Xie et al. 2026 three-layer impedance-matrix case

- **Record**: REPRO-XIE-2026-3LAYER (REPRODUCED)
- **Paper**: Investigation and Architectural Design of Optimal Interconnections Pertaining to Losses in Planar Transformer Windings
- **DOI**: 10.3390/electronics15102032
- **Case**: Three-layer planar foil impedance-matrix connection comparison at 1 MHz (Section 2.2)

## Comparisons

| metric | local | published | relative error / note | pass |
|---|---:|---:|---|---|
| scheme_1_coil_loss | 0.00122869 | 0.001229 | -2.518e-04 | True |
| scheme_2_coil_loss | 0.000872602 | 0.0008726 | 2.865e-06 | True |
| scheme_1_layer_current_magnitudes | 0.229398, 0.956842, 1 | 0.229368, 0.956875, 1 | 1.315e-04 | True |

## Discrepancies and error sources

- Scheme-1 local layer currents are the negative of the printed complex vector; magnitudes and loss agree within data rounding.
- Scheme-2 local layer currents are [0.5, -1.0, 0.5] A; the printed [-0.5, -0.5, 1.0] A vector would yield 1.0310 mW with the published Zcoil, not 0.8726 mW. The matrix equation with the printed B2 reproduces the printed 0.8726 mW exactly. This is recorded as a source inconsistency, not silently corrected.
- A 0.5 factor is required to reproduce the reported milliwatt losses; source-branch resistor loss is excluded from the reported coil loss.

- Zcoil entries rounded to 8 decimals in the paper (and copied here at the same precision).
- Peak-vs-RMS phasor convention (factor 1/2).
- Printed scheme-2 current triplet/ordering inconsistency in the source PDF.
