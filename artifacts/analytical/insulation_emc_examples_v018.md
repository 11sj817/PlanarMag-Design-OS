# Insulation-field, clearance/creepage margin & EMC proxy examples (V0.1.8, L0 research prototype)

> **Status:** L0 research prototype only (`L0_RESEARCH_PROTOTYPE_ONLY`) with `ILLUSTRATIVE_SYNTHETIC_PARAMETERS_ONLY` inputs. Explicit caller-supplied inputs and textbook arithmetic only. **NOT** insulation coordination, partial-discharge, dielectric-withstand, EMC or safety sign-off, **NOT** a compliance or design-release conclusion, **NOT** measured or solver-validated data; hardware remains **NOT_RELEASED**.

- **Module:** `src/planarmag/analytical/insulation_emc.py` (`planarmag.analytical.insulation_emc`, V0.1.8)
- **Companion JSON:** `artifacts/analytical/insulation_emc_examples_v018.json`
- **Companion Markdown:** `artifacts/analytical/insulation_emc_examples_v018.md`
- **Generated on:** 2026-12-29
- **Parameter class:** `ILLUSTRATIVE_SYNTHETIC_PARAMETERS_ONLY`

## 1. Scope and parameter class

This artifact exercises six deterministic L0 SI-unit functions that take **only explicit caller inputs**: no standard limit values, no clearance/creepage tables, no material relative permittivities and no conductor-geometry defaults are built into the module. Every computed example below uses round synthetic numbers for arithmetic checking only; none is a real design, material datasheet value, standard limit or measurement.

Computed illustrative examples: **7**; rejected invalid / out-of-bound / missing-argument examples: **11**; built-in material or standard/safety-limit defaults: **0**; compliance or design-release conclusions: **0**; external datasets or L4 measurements used: **0**.

## 2. Formulas, sources and assumptions

| function | formula | formula source (explicit) |
|---|---|---|
| `parallel_plate_uniform_field` | `E = V / d; D = eps0 * eps_r * E; C'' = eps0 * eps_r / d; safety_factor = E_allow / E; field_margin = E_allow - E` | Classical electrostatics: uniform 1-D field between infinite parallel equipotential plates (Gauss's law / parallel-plate capacitor); textbook result, no project-specific citation claimed. |
| `parallel_plate_capacitance` | `C = eps0 * eps_r * A / d; C'' = C / A = eps0 * eps_r / d` | Classical electrostatics: infinite parallel-plate capacitor (Gauss's law between equipotential plates); textbook result, no project-specific citation claimed. |
| `clearance_creepage_margin` | `margin = actual_distance - required_distance; relative_margin = (actual_distance - required_distance) / required_distance; distance_ratio = actual_distance / required_distance` | Plain arithmetic margin definition against an explicit caller-supplied required_distance_m; no standards table, formula or lookup is used or implied. |
| `parallel_wire_loop_partial_inductance` | `L_loop ~= (mu0 * l / pi) * (ln(d / a) + 1/4); L' = L_loop / l [d >> a, l >> d]` | Classical magnetostatics / two-wire transmission-line inductance per unit length L' = (mu0/pi) * (ln(d/a) + 1/4) for two round wires with center spacing d >> radius a and long line, including the uniform-current internal-inductance term 1/4; textbook approximation, no project-specific citation claimed. |
| `wide_sheet_return_loop_inductance` | `L_loop ~= mu0 * h * l / w; L' = L_loop / l = mu0 * h / w [w >> h, l >> h]` | Classical parallel-plate current-sheet (transmission-line) partial inductance L' = mu0 * h / w for two wide parallel current sheets carrying opposite uniform currents, w >> h and l >> h, no fringing; textbook magnetostatics approximation, no project-specific citation claimed. |
| `common_mode_displacement_current` | `omega = 2 * pi * f; I_cm = omega * C * V = 2 * pi * f * C * V` | Classical capacitor constitutive relation I = C * dV/dt for a sinusoidal amplitude convention (dV/dt amplitude = omega * V -> I = 2 * pi * f * C * V); textbook result, no project-specific citation claimed. |

- 1-D uniform electric field between infinite parallel equipotential plates; E = V/d is independent of relative_permittivity; no fringing, edge stress, voids or partial discharge.
- Parallel-plate capacitance C = eps0*eps_r*A/d with uniform overlap area A; no fringing, stacked/interfacial dielectrics or frequency/temperature dependence.
- Clearance/creepage margin is plain arithmetic (actual - required) against an explicit caller-supplied required distance; no standards table lookup.
- Two-wire loop inductance is the long-line approximation L ~= (mu0*l/pi)*(ln(d/a)+1/4) for d >> a and l >> d with uniform DC current (1/4 internal-inductance term included); order-of-magnitude proxy.
- Wide-sheet loop inductance is the parallel-plate current-sheet approximation L ~= mu0*h*l/w for w >> h and l >> h with uniform opposite currents and no fringing; order-of-magnitude proxy.
- Common-mode current is the ideal capacitive displacement-current magnitude I = 2*pi*f*C*V; voltage and current share the same peak/RMS amplitude convention.
- Universal constants eps0 = 8.8541878128e-12 F/m and mu0 = 4*pi*1e-7 H/m are imported from planarmag.core.constants; every other numeric input is explicitly supplied by the caller.
- All stored numbers are deterministic SI float arithmetic from the current module implementation; none are measured, solver-derived or standard-limit values.

## 3. Computed illustrative examples (`ILLUSTRATIVE_SYNTHETIC_PARAMETERS_ONLY`)

### 3.1 `illustrative_uniform_field_safety_factor`

- **Function:** `parallel_plate_uniform_field`
- **Purpose:** Arithmetic illustration of a 1-D uniform field E = V/d, displacement D = eps0*eps_r*E, per-area capacitance C'' = eps0*eps_r/d, explicit safety factor SF = E_allow/E and field margin E_allow - E with round synthetic inputs.
- **Inputs (SI):** `voltage_v=800`, `thickness_m=0.0002`, `relative_permittivity=3`, `allowable_field_v_per_m=20000000`
- **Formula:** `E = V / d; D = eps0 * eps_r * E; C'' = eps0 * eps_r / d; safety_factor = E_allow / E; field_margin = E_allow - E`

| quantity | value | unit |
|---|---:|---|
| `voltage_v` | 800 | V |
| `thickness_m` | 0.0002 | m |
| `relative_permittivity` | 3 | 1 (dimensionless) |
| `allowable_field_v_per_m` | 20000000 | V/m |
| `electric_field_v_per_m` | 4000000 | V/m |
| `electric_displacement_c_per_m2` | 0.000106250254 | C/m^2 |
| `capacitance_per_area_f_per_m2` | 1.32812817e-07 | F/m^2 |
| `field_margin_v_per_m` | 16000000 | V/m |
| `safety_factor` | 5 | 1 (dimensionless) |

- **Result tags:** `research_status=L0_RESEARCH_PROTOTYPE_ONLY`, `evidence_tier=L0`, `hardware_status=NOT_RELEASED`, `compliance_or_design_release_conclusion=null`
- **Example warnings:**
  - ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: V=800 V, d=0.2 mm, eps_r=3.0 and E_allow=20 MV/m are round synthetic numbers for arithmetic checking; they are not a real insulation geometry, not a measured/declared material permittivity, and not a standard or material dielectric-strength limit.
  - SF=5.0 and field margin +16 MV/m are arithmetic ratios only: no insulation coordination, partial-discharge, withstand, lifetime or safety conclusion is implied; hardware NOT_RELEASED.
- **Module result warnings:**
  - L0 research prototype only: explicit caller-supplied inputs and formula arithmetic; not insulation coordination, partial-discharge, EMC or safety qualification and not a design release; hardware NOT_RELEASED.
  - Ideal 1-D uniform field between infinite parallel plates (E = V / d): ignores fringing, edge stress enhancement, surface roughness, voids, partial discharge, space charge, temperature/humidity/aging and multi-layer field grading; E is independent of relative_permittivity in this model.
  - allowable_field_v_per_m is an explicit caller-supplied limit (not a built-in standard or material value); safety_factor = E_allow / E and field_margin = E_allow - E are arithmetic only and imply no pass/fail, compliance or design-release verdict; a negative margin is a research observation.

### 3.2 `illustrative_parallel_plate_capacitance`

- **Function:** `parallel_plate_capacitance`
- **Purpose:** Arithmetic illustration of parallel-plate / inter-layer capacitance C = eps0*eps_r*A/d and per-area capacitance C'' = eps0*eps_r/d with round synthetic inputs.
- **Inputs (SI):** `area_m2=0.0001`, `thickness_m=0.0002`, `relative_permittivity=3`
- **Formula:** `C = eps0 * eps_r * A / d; C'' = C / A = eps0 * eps_r / d`

| quantity | value | unit |
|---|---:|---|
| `area_m2` | 0.0001 | m^2 |
| `thickness_m` | 0.0002 | m |
| `relative_permittivity` | 3 | 1 (dimensionless) |
| `capacitance_f` | 1.32812817e-11 | F |
| `capacitance_per_area_f_per_m2` | 1.32812817e-07 | F/m^2 |

- **Result tags:** `research_status=L0_RESEARCH_PROTOTYPE_ONLY`, `evidence_tier=L0`, `hardware_status=NOT_RELEASED`, `compliance_or_design_release_conclusion=null`
- **Example warnings:**
  - ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: A=1e-4 m^2, d=0.2 mm and eps_r=3.0 are round synthetic numbers for arithmetic checking; they are not extracted geometry, not a material datasheet value and not a validated winding/stray capacitance.
  - Ideal infinite parallel-plate formula only: fringing, edge fields, stacked dielectrics and frequency/temperature dependence are excluded; not an EMC or insulation sign-off input.
- **Module result warnings:**
  - L0 research prototype only: explicit caller-supplied inputs and formula arithmetic; not insulation coordination, partial-discharge, EMC or safety qualification and not a design release; hardware NOT_RELEASED.
  - Infinite parallel-plate approximation C = eps0 * eps_r * A / d: ignores fringing/edge fields, finite plate extent, stacked/interfacial dielectrics, series/parallel layer combinations, frequency/temperature dependence of relative_permittivity and dielectric losses.
  - relative_permittivity is an explicit caller-supplied value (not a built-in material constant); area_m2 is the assumed uniform overlap area and no layout/geometry extraction is performed; the capacitance is arithmetic only and implies no pass/fail, compliance or design-release verdict.

### 3.3 `illustrative_clearance_creepage_positive_margin`

- **Function:** `clearance_creepage_margin`
- **Purpose:** Arithmetic illustration of an explicit clearance/creepage margin margin = actual - required with actual distance larger than the caller-supplied required distance.
- **Inputs (SI):** `actual_distance_m=0.002`, `required_distance_m=0.0015`
- **Formula:** `margin = actual_distance - required_distance; relative_margin = (actual_distance - required_distance) / required_distance; distance_ratio = actual_distance / required_distance`

| quantity | value | unit |
|---|---:|---|
| `actual_distance_m` | 0.002 | m |
| `required_distance_m` | 0.0015 | m |
| `margin_m` | 0.0005 | m |
| `relative_margin` | 0.333333333 | 1 (dimensionless) |
| `distance_ratio` | 1.33333333 | 1 (dimensionless) |

- **Result tags:** `research_status=L0_RESEARCH_PROTOTYPE_ONLY`, `evidence_tier=L0`, `hardware_status=NOT_RELEASED`, `compliance_or_design_release_conclusion=null`
- **Example warnings:**
  - ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: actual=2.0 mm and required=1.5 mm are round synthetic numbers; required_distance_m is a caller-supplied placeholder, not derived from any standard table.
  - margin=+0.5 mm is arithmetic only: no clearance/creepage compliance, pollution/altitude/coating rule or design-release conclusion is implied; hardware NOT_RELEASED.
- **Module result warnings:**
  - L0 research prototype only: explicit caller-supplied inputs and formula arithmetic; not insulation coordination, partial-discharge, EMC or safety qualification and not a design release; hardware NOT_RELEASED.
  - required_distance_m is an explicit caller-supplied value; no standards-based clearance/creepage table lookup, working-voltage/altitude/pollution-degree/coating/CTI correction or creepage-path extraction is performed by this module.
  - The margin is plain arithmetic (distance - required) and implies no pass/fail, compliance or design-release verdict; a zero or negative margin is returned as an arithmetic observation and requires formal engineering review rather than automatic approval or rejection.

### 3.4 `illustrative_clearance_creepage_negative_margin`

- **Function:** `clearance_creepage_margin`
- **Purpose:** Arithmetic illustration that a negative margin (actual distance below the caller-supplied required distance) is returned as a numerical deficit, not as an error and not as a compliance verdict.
- **Inputs (SI):** `actual_distance_m=0.0012`, `required_distance_m=0.0015`
- **Formula:** `margin = actual_distance - required_distance; relative_margin = (actual_distance - required_distance) / required_distance; distance_ratio = actual_distance / required_distance`

| quantity | value | unit |
|---|---:|---|
| `actual_distance_m` | 0.0012 | m |
| `required_distance_m` | 0.0015 | m |
| `margin_m` | -0.0003 | m |
| `relative_margin` | -0.2 | 1 (dimensionless) |
| `distance_ratio` | 0.8 | 1 (dimensionless) |

- **Result tags:** `research_status=L0_RESEARCH_PROTOTYPE_ONLY`, `evidence_tier=L0`, `hardware_status=NOT_RELEASED`, `compliance_or_design_release_conclusion=null`
- **Example warnings:**
  - ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: actual=1.2 mm and required=1.5 mm are round synthetic numbers; required_distance_m is a caller-supplied placeholder, not a standard-derived value.
  - margin=-0.3 mm is an arithmetic deficit only: no pass/fail or compliance conclusion is issued by the module; formal engineering review is required; hardware NOT_RELEASED.
- **Module result warnings:**
  - L0 research prototype only: explicit caller-supplied inputs and formula arithmetic; not insulation coordination, partial-discharge, EMC or safety qualification and not a design release; hardware NOT_RELEASED.
  - required_distance_m is an explicit caller-supplied value; no standards-based clearance/creepage table lookup, working-voltage/altitude/pollution-degree/coating/CTI correction or creepage-path extraction is performed by this module.
  - The margin is plain arithmetic (distance - required) and implies no pass/fail, compliance or design-release verdict; a zero or negative margin is returned as an arithmetic observation and requires formal engineering review rather than automatic approval or rejection.

### 3.5 `illustrative_parallel_wire_loop_inductance`

- **Function:** `parallel_wire_loop_partial_inductance`
- **Purpose:** Arithmetic illustration of the approximate two-wire go-return loop partial inductance L ~= (mu0*l/pi)*(ln(d/a)+1/4) and per-length inductance with synthetic geometry.
- **Inputs (SI):** `length_m=0.05`, `center_spacing_m=0.002`, `conductor_radius_m=0.00025`
- **Formula:** `L_loop ~= (mu0 * l / pi) * (ln(d / a) + 1/4); L' = L_loop / l [d >> a, l >> d]`

| quantity | value | unit |
|---|---:|---|
| `length_m` | 0.05 | m |
| `center_spacing_m` | 0.002 | m |
| `conductor_radius_m` | 0.00025 | m |
| `inductance_h` | 4.65888308e-08 | H |
| `inductance_per_length_h_per_m` | 9.31776617e-07 | H/m |

- **Result tags:** `research_status=L0_RESEARCH_PROTOTYPE_ONLY`, `evidence_tier=L0`, `hardware_status=NOT_RELEASED`, `compliance_or_design_release_conclusion=null`
- **Example warnings:**
  - ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: l=50 mm, center spacing d=2.0 mm and conductor radius a=0.25 mm are round synthetic numbers for arithmetic checking; they are not a real loop geometry and not a measured partial inductance.
  - Approximation for d >> a and l >> d with uniform DC current (1/4 internal term): excludes skin/proximity effects, ends/leads, nearby conductors and magnetic core; order-of-magnitude EMC proxy only.
- **Module result warnings:**
  - L0 research prototype only: explicit caller-supplied inputs and formula arithmetic; not insulation coordination, partial-discharge, EMC or safety qualification and not a design release; hardware NOT_RELEASED.
  - Approximate long-line two-wire go-return loop inductance L ~= (mu0*l/pi)*(ln(d/a)+1/4) for round conductors with center spacing d >> radius a and l >> d; the 1/4 term assumes uniform DC current internal inductance and is not valid for skin/proximity-dominated high-frequency current.
  - Ignores finite-length/end and lead geometry, skin/proximity effects, nearby conductors, magnetic core/permeability and partial-inductance decomposition; order-of-magnitude research proxy only, implies no pass/fail, EMC compliance or design-release verdict.

### 3.6 `illustrative_wide_sheet_return_loop_inductance`

- **Function:** `wide_sheet_return_loop_inductance`
- **Purpose:** Arithmetic illustration of the approximate wide-sheet go-return loop partial inductance L ~= mu0*h*l/w and per-length inductance with synthetic geometry.
- **Inputs (SI):** `length_m=0.05`, `sheet_spacing_m=0.0002`, `sheet_width_m=0.01`
- **Formula:** `L_loop ~= mu0 * h * l / w; L' = L_loop / l = mu0 * h / w [w >> h, l >> h]`

| quantity | value | unit |
|---|---:|---|
| `length_m` | 0.05 | m |
| `sheet_spacing_m` | 0.0002 | m |
| `sheet_width_m` | 0.01 | m |
| `inductance_h` | 1.25663706e-09 | H |
| `inductance_per_length_h_per_m` | 2.51327412e-08 | H/m |

- **Result tags:** `research_status=L0_RESEARCH_PROTOTYPE_ONLY`, `evidence_tier=L0`, `hardware_status=NOT_RELEASED`, `compliance_or_design_release_conclusion=null`
- **Example warnings:**
  - ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: l=50 mm, sheet spacing h=0.2 mm and width w=10 mm are round synthetic numbers for arithmetic checking; they are not a real winding/return geometry and not a measured partial inductance.
  - Approximation for w >> h and l >> h with uniform opposite sheet currents and no fringing: excludes skin/proximity, edge crowding, nearby conductors and magnetic core; order-of-magnitude EMC proxy only.
- **Module result warnings:**
  - L0 research prototype only: explicit caller-supplied inputs and formula arithmetic; not insulation coordination, partial-discharge, EMC or safety qualification and not a design release; hardware NOT_RELEASED.
  - Approximate wide-sheet go-return loop inductance L ~= mu0*h*l/w for two wide parallel sheets with w >> h and l >> h, uniform opposite currents and no fringing; order-of-magnitude proxy only.
  - Ignores skin/proximity effects, edge crowding, finite width/thickness, nearby conductors, magnetic core/permeability and via/lead geometry; implies no pass/fail, EMC compliance or design-release verdict.

### 3.7 `illustrative_common_mode_displacement_current`

- **Function:** `common_mode_displacement_current`
- **Purpose:** Arithmetic illustration of the ideal capacitive common-mode displacement-current magnitude I = 2*pi*f*C*V with synthetic frequency, voltage and capacitance.
- **Inputs (SI):** `frequency_hz=100000`, `voltage_v=100`, `capacitance_f=1e-11`
- **Formula:** `omega = 2 * pi * f; I_cm = omega * C * V = 2 * pi * f * C * V`

| quantity | value | unit |
|---|---:|---|
| `frequency_hz` | 100000 | Hz |
| `voltage_v` | 100 | V |
| `capacitance_f` | 1e-11 | F |
| `angular_frequency_rad_per_s` | 628318.531 | rad/s |
| `current_a` | 0.000628318531 | A |

- **Result tags:** `research_status=L0_RESEARCH_PROTOTYPE_ONLY`, `evidence_tier=L0`, `hardware_status=NOT_RELEASED`, `compliance_or_design_release_conclusion=null`
- **Example warnings:**
  - ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY: f=100 kHz, V=100 V and C=10 pF are round synthetic numbers for arithmetic checking; they are not a real parasitic capacitance, waveform or EMC measurement.
  - Ideal capacitive displacement current only: excludes winding capacitance network, dv/dt harmonics, inductance, resonance, grounding, filters and LISN/EMC limits; not an EMC compliance conclusion.
- **Module result warnings:**
  - L0 research prototype only: explicit caller-supplied inputs and formula arithmetic; not insulation coordination, partial-discharge, EMC or safety qualification and not a design release; hardware NOT_RELEASED.
  - Ideal capacitive common-mode displacement current I = 2*pi*f*C*V only: excludes winding/stray capacitance network, switch-node dv/dt harmonics, inductance, resonance, propagation, grounding, impedance termination, shielding, filters and any EMC limit; order-of-magnitude proxy only.
  - voltage_v and current_a share the same amplitude convention (peak yields peak, RMS yields RMS); the result implies no pass/fail, EMC compliance or design-release verdict.

## 4. Rejected invalid / out-of-bound / missing-argument examples

Each rejected example was actually executed against the module; the error type and message are recorded verbatim and no numeric outputs are fabricated.

| example_id | function | override / omitted arguments | error_type | error_message |
|---|---|---|---|---|
| `rejected_zero_thickness` | `parallel_plate_uniform_field` | `thickness_m` = `0.0` | `ValueError` | thickness_m must be > 0, got 0.0 |
| `rejected_nan_voltage` | `parallel_plate_uniform_field` | `voltage_v` = `float('nan')` | `ValueError` | voltage_v must be finite, got nan |
| `rejected_infinite_allowable_field` | `parallel_plate_uniform_field` | `allowable_field_v_per_m` = `float('inf')` | `ValueError` | allowable_field_v_per_m must be finite, got inf |
| `rejected_negative_voltage` | `parallel_plate_uniform_field` | `voltage_v` = `-800.0` | `ValueError` | voltage_v must be > 0, got -800.0 |
| `rejected_overflow_electric_field` | `parallel_plate_uniform_field` | `voltage_v` = `1e308`; `thickness_m` = `1e-308` | `ValueError` | electric_field_v_per_m is non-finite or non-positive for the given inputs (overflow/underflow) |
| `rejected_bool_relative_permittivity` | `parallel_plate_capacitance` | `relative_permittivity` = `True` | `ValueError` | relative_permittivity must be a finite real number, got True |
| `rejected_relative_permittivity_below_vacuum` | `parallel_plate_capacitance` | `relative_permittivity` = `0.5` | `ValueError` | relative_permittivity must be >= 1.0 (vacuum lower bound), got 0.5 |
| `rejected_negative_required_distance` | `clearance_creepage_margin` | `required_distance_m` = `-0.0015` | `ValueError` | required_distance_m must be > 0, got -0.0015 |
| `rejected_touching_wire_spacing` | `parallel_wire_loop_partial_inductance` | `center_spacing_m` = `0.0005` | `ValueError` | center_spacing_m must be > 2 * conductor_radius_m, got center_spacing_m=0.0005, conductor_radius_m=0.00025 |
| `rejected_zero_frequency_common_mode` | `common_mode_displacement_current` | `frequency_hz` = `0.0` | `ValueError` | frequency_hz must be > 0, got 0.0 |
| `rejected_missing_allowable_field` | `parallel_plate_uniform_field` | omit `allowable_field_v_per_m` | `TypeError` | parallel_plate_uniform_field() missing 1 required positional argument: 'allowable_field_v_per_m' |

## 5. What this artifact is NOT

- NOT insulation coordination, dielectric-withstand qualification, partial-discharge (PD) inception or lifetime assessment, creepage/clearance compliance, EMC qualification or safety sign-off.
- NOT a pass/fail or design-release conclusion: no function emits compliance status; `compliance_or_design_release_conclusion` is always `null`; a negative margin or safety factor below one is returned as arithmetic and requires formal engineering review.
- NOT standard-derived: no IEC/UL/IPC or other standard limit value, altitude/pollution/coating correction, clearance/creepage table or material dielectric strength is embedded or looked up; `allowable_field_v_per_m` and `required_distance_m` are explicit caller placeholders.
- NOT material data: `relative_permittivity` values (e.g. `eps_r=3.0`) are synthetic round numbers, not datasheet or measured values for any laminate, film, air, oil or encapsulant.
- NOT validated EMC/parasitic data: loop-inductance and common-mode current values are order-of-magnitude textbook proxies, not impedance-analyzer, LISN, PD-detector or solver results.
- NOT an L4 calibration or hardware release: no measurement, solver (FEMM/Maxwell/PLECS), thermal or experimental evidence is used; hardware remains `NOT_RELEASED`.

## 6. Limitations

- L0 research prototype only: explicit caller-supplied inputs and textbook arithmetic; not insulation coordination, not partial-discharge or dielectric-withstand qualification, not an EMC or safety assessment, not a design release; hardware remains NOT_RELEASED.
- No standards/regulatory limit values, material relative permittivities, dielectric strength limits, clearance/creepage tables or altitude/pollution/coating corrections are built in; every limit or required distance is an explicit caller input and no standard lookup is performed.
- Uniform-field results assume an ideal 1-D field between infinite parallel equipotential plates; fringing, edge/triple-junction stress enhancement, surface roughness, voids/delamination, partial discharge, space charge, temperature/humidity/aging and multi-layer field grading are excluded.
- Capacitance results use the infinite parallel-plate formula C = eps0*eps_r*A/d; fringing/edge fields, finite plate extent, stacked/interfacial dielectrics, series/parallel layer combinations, frequency/temperature dependence and dielectric losses are excluded.
- Loop-inductance results are low-frequency, uniform-current approximations (two round wires with d >> a and l >> d; wide parallel sheets with w >> h and l >> h); skin/proximity effects, finite width/thickness, edge crowding, nearby conductors, magnetic cores, vias/leads and partial-inductance decomposition are excluded. They are order-of-magnitude proxies only.
- Common-mode current is an ideal capacitive displacement-current magnitude only; winding/stray capacitance network, switch-node dv/dt harmonics, inductance, resonance, propagation, grounding, impedance termination, shielding, filter and LISN/EMC limit behaviour are excluded.
- Relative permittivity, allowable field, required distance and geometry must come from the caller with traceable provenance; illustrative/synthetic example values are not material data, not standard limits and must not be reused as design inputs.
- No function returns a pass/fail, compliant/non-compliant, safe-to-energize or release verdict; a negative margin or safety factor below one is an arithmetic result requiring formal engineering review, not an automated rejection or approval.
- No external dataset, L4 measurement, solver (FEMM/Maxwell/PLECS) or hardware experiment is used, calibrated or validated here; L4 verification of dielectric withstand, partial discharge, capacitance, loop inductance and common-mode current is future work.
- Values are deterministic Python float arithmetic in SI units; no uncertainty propagation, tolerance stack-up or measurement comparison is performed.

## 7. Reproduction

```powershell
python -m unittest tests.test_insulation_emc_v018 -v
```

tests/test_insulation_emc_v018.py reads this JSON and its Markdown companion read-only, recomputes every computed example through planarmag.analytical.insulation_emc, replays every rejected call and compares error type/message, and checks that main databases, v003 model artifacts and existing artifacts are unchanged.
