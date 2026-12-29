# V0.1.8 thermal / thermal_dynamic 边界加固验证

- 生成日期：2026-12-29
- 版本：V0.1.8（软件边界加固，L0 解析模块）
- 状态：**VERIFIED_SOFTWARE_BOUNDARY_HARDENING**（仅软件边界测试；**NOT_RELEASED**：不是热设计放行、非 FEA/实验/L4 校准）
- 硬件状态：**NOT_RELEASED**
- 测试结果：55（`tests.test_thermal`）+ 39（`tests.test_thermal_dynamic_v017`）+ 16（`tests.test_thermal_hardening_v018`）= **110 项全部通过**（0 failures / 0 errors / 0 skips）。

## 1. 修改文件与绑定哈希

| 文件 | 字节数 | 行数 | SHA-256 |
|---|---:|---:|---|
| `src/planarmag/analytical/thermal.py` | 37174 | 830 | `accc75b7fa1f964b9ccf2a957a83f8dae1a5486b05fb3cd4fb20e62a77820b53` |
| `src/planarmag/analytical/thermal_dynamic.py` | 35985 | 839 | `8c504c5a0d56276699eb5e7d6507abf5b2b353f743e8c05550ecef04f5678a89` |
| `tests/test_thermal_hardening_v018.py` | 28987 | 506 | `4cd6823e203caf6c38443f415b121f49b4bb71c1811fc58f066493e1a671fce6` |

只读参考（未改写）：

| 文件 | 字节数 | SHA-256 |
|---|---:|---|
| `artifacts/analytical/thermal_examples_v016.json` | 33309 | `7281cfb117f844d0d9d2c8e28af0941ea73e2ae5af32abb4470d51463045dfcd` |
| `artifacts/analytical/thermal_examples_v016.md` | 23351 | `b88ad321b051f6047347b55425a88fa2aa3886c968cf75f46e506fc8625b45b4` |
| `artifacts/analytical/thermal_dynamic_examples_v017.json` | 35109 | `09c71768f232b81acde4e184872cc4372247d218e9cce8532b49c147e401aa32` |
| `artifacts/analytical/thermal_dynamic_examples_v017.md` | 25336 | `dee06a432fd8ed8ce9028c0b5224ddeb7b20c14cdd720440ba006e438e4098d9` |
| `tests/test_thermal.py` | 64292 | `f1afd064816640567e5f2b54f3f82ec4d2a547cf44c86d3b9f3b1d9ee38fc849` |
| `tests/test_thermal_dynamic_v017.py` | 85441 | `7e2ad23a352dd8af183624104f3d4e368b54eefb3aab39b7664e186430feb921` |

## 2. 修复项 / 边界行为

### TH-01 — `src/planarmag/analytical/thermal.py`：Fixed-temperature absolute Kelvin boundary validation

- 旧行为：solve_thermal_network_1d validated fixed temperatures only as finite; 0 K and negative absolute temperatures (e.g. -10 K) were accepted.
- 加固后：Fixed boundary temperatures must be finite and strictly > 0 K via _require_absolute_temperature_k; 0, negative, NaN, Inf, bool, str and None raise ValueError (including all-fixed networks).
- 覆盖测试：`TestThermalHardening.test_fixed_absolute_temperature_must_be_positive_kelvin`

### TH-02 — `src/planarmag/analytical/thermal.py`：Solved unknown-node absolute temperature check

- 旧行为：Unknown-node solutions (e.g. fixed 300 K with -1e6 W injection -> -999700 K) and non-positive all-fixed temperatures were returned as node_temperatures_k.
- 加固后：After solving, every node temperature is checked for finiteness and strict > 0 K before branch heat flows or residuals are evaluated; non-positive/non-finite results raise ValueError.
- 覆盖测试：`TestThermalHardening.test_solved_unknown_temperature_must_stay_positive_kelvin`

### TH-03 — `src/planarmag/analytical/thermal.py`：Network non-finite / overflow paths unified to ValueError

- 旧行为：Only final solution and branch flows were checked; matrix/rhs overflow, non-finite pivots/updates, fsum overflow in total injection/boundary heat and nodal accumulation could leak or produce unclear failures.
- 加固后：Matrix/rhs finiteness is checked before elimination and solve; elimination checks pivots, factors, updates and back-substitution; math.fsum overflow is caught and converted to ValueError; conductive outflow, total injection, boundary heat out, global/nodal residuals are checked finite. Only ValueError is raised for invalid/overflow networks.
- 覆盖测试：`TestThermalHardening.test_singular_floating_and_nonfinite_network_paths_raise_value_error`

### TH-04 — `src/planarmag/analytical/thermal.py`：Deterministic row-equilibration fallback for stiff connected networks

- 旧行为：A connected network with conductances spanning >~1e13 (e.g. 1e-6 and 1e6 K/W series) tripped the unscaled 1e-13*scale pivot threshold and was rejected as singular/too ill-conditioned.
- 加固后：The original unscaled partial-pivoted path is attempted first and kept numerically identical for normal networks (including exact reference energy_residual_w artifact equality). If the pivot threshold is hit, one deterministic diagonal row-equilibrated retry is attempted; if the retry is still singular/ill-conditioned, non-finite or fails the existing 1e-7*flow_scale energy-balance residual, ValueError is raised. Moderate 1e12 resistance ratio test passes with balanced flows; extreme 1e24 contrast is still rejected by the residual check rather than returning unbalanced temperatures.
- 覆盖测试：`TestThermalHardening.test_stiff_connected_network_runs_equilibrated_fallback_with_balance`, `TestThermalHardening.test_original_formula_values_and_reference_network_unchanged`

### TH-05 — `src/planarmag/analytical/thermal.py`：Sequence / node-index / huge-integer input contract

- 旧行为：thermal_resistance_series/parallel and network power_w/edges accepted mappings by iterating keys; node indices rejected NumPy integers; huge Python ints could raise OverflowError from float conversion.
- 加固后：Mappings are rejected wherever numeric sequences are required; node indices and n_nodes accept Integral values (e.g. numpy.int64) while still rejecting bool/float/str; huge integers overflowing float conversion raise ValueError via _require_finite. Normal formula functions and all 5 conductivity defaults-free signatures remain unchanged.
- 覆盖测试：`TestThermalHardening.test_mapping_inputs_are_rejected_where_sequences_are_required`, `TestThermalHardening.test_integral_node_indices_accept_numpy_integers_when_available`

### TD-01 — `src/planarmag/analytical/thermal_dynamic.py`：Overflow / underflow unification for R_th, C_th, power and time constants

- 旧行为：Steady rise P*R_th could silently underflow to 0.0 for positive P and R_th; huge Python integers could raise OverflowError from float conversion; segment steady rise validation accepted 0.0 for positive power.
- 加固后：_require_finite converts float-conversion OverflowError to ValueError; thermal_time_constant_s already rejects tau overflow/underflow; steady_state_temperature_rise_k and _validated_segment_steady_rise_k reject overflow and positive-power underflow to zero (zero power legitimately returns 0.0); step response rejects t/tau underflow to zero and non-finite/underflowed positive rise while t/tau overflow saturates to finite P*R_th.
- 覆盖测试：`TestThermalDynamicHardening.test_extreme_time_constant_and_steady_boundaries`, `TestThermalDynamicHardening.test_step_response_extremes_and_absolute_temperature_boundaries`

### TD-02 — `src/planarmag/analytical/thermal_dynamic.py`：Characteristic-time, pulse-energy and pulse-response boundary hardening

- 旧行为：Some extremes could leak non-finite values or silently return 0.0: pulse energy overflow/underflow, pulse t_on/tau underflow, and exponential tail underflow at finite time returning exactly 0.0 (contradicting the documented nonzero thermal-memory tail). Ambient > 0 K was already enforced.
- 加固后：time_to_temperature_rise_fraction_s / time_to_temperature_rise_k continue to require finite positive times (overflow/underflow -> ValueError); pulse_energy_j rejects non-finite or positive-energy underflow to zero; pulse_temperature_rise_k rejects t/tau or t_on/tau underflow, non-finite/underflowing pulse-end rise, and decay underflow to exactly 0.0 at finite time (ValueError); ambient_temperature_k must be finite > 0 K and ambient+rise must stay finite positive; zero time/power still return exactly 0.0; normal values match V0.1.7 tests.
- 覆盖测试：`TestThermalDynamicHardening.test_characteristic_time_underflow_and_overflow_paths`, `TestThermalDynamicHardening.test_pulse_energy_and_pulse_response_boundaries`

### TD-03 — `src/planarmag/analytical/thermal_dynamic.py`：Piecewise-constant power recursion overflow / underflow / numerical stability

- 旧行为：Cumulative time overflow was rejected, but dt/tau underflow to zero silently left the rise unchanged, positive-power segment rise/energy underflow could silently become 0.0, cumulative timestamps could fail to advance (e.g. 1e20 s + 1e-20 s), and piecewise_power_temperature_rise_k validated only segments traversed before t_s (late overflowing P*R was ignored at t=0).
- 加固后：simulate_piecewise_constant_power now rejects dt/tau underflow to zero, non-finite/underflowing positive-power rise, non-finite or positive-power underflowing P*duration, cumulative time overflow, and timestamps that do not strictly advance; long dt/tau overflow saturates to finite steady state. piecewise_power_temperature_rise_k prevalidates all segments' P*R_th up front (even for t_s=0), rejects zero step/tau and positive-power rise underflow, and keeps boundary continuity/values identical for normal inputs. 10000-segment V0.1.7 precision regression passes.
- 覆盖测试：`TestThermalDynamicHardening.test_simulate_piecewise_overflow_underflow_and_stability`, `TestThermalDynamicHardening.test_piecewise_query_upfront_validation_and_underflow`

### TD-04 — `src/planarmag/analytical/thermal_dynamic.py`：Segment sequence length cap and streaming shape validation

- 旧行为：PowerSegment sequences were fully materialized with list(segments); no upper bound existed for huge iterables; mappings fell through item-type errors.
- 加固后：_parse_power_segments streams iterables, rejects str/bytes/Mappings and non-iterables, requires at least one item, and enforces a documented maximum of 100000 segments (ValueError before materializing the output arrays; old 10000-segment tests remain accepted). Generators remain accepted; mappings are rejected.
- 覆盖测试：`TestThermalDynamicHardening.test_simulate_piecewise_overflow_underflow_and_stability`, `TestThermalDynamicHardening.test_piecewise_query_upfront_validation_and_underflow`

### TD-05 — `src/planarmag/analytical/thermal_dynamic.py`：Via-array huge-count handling without branch-list materialization

- 旧行为：via_array_thermal_resistance built [single] * n_vias unconditionally, so huge n_vias (e.g. 1e12 / 1e30 / 10**400) could raise MemoryError or OverflowError instead of returning a finite value or ValueError; extras mappings were accepted by key iteration.
- 加固后：Counts <= 100000 keep the original thermal_resistance_parallel([single]*n + extras) path for exact compatibility. Above 100000 identical branches are combined analytically as n*(1/single) plus validated extra-path conductances with fsum and finite/positive checks; 1e6, 1e12 and 1e100 return finite analytic values within 1e-12 relative tolerance, while 10**400 overflow and extras mappings/empty/zero/non-finite/overflowing conductance raise ValueError. Extras validation applies for huge counts too.
- 覆盖测试：`TestThermalDynamicHardening.test_via_array_large_count_and_extra_path_sequences`

### TD-06 — `src/planarmag/analytical/thermal_dynamic.py`：Series-parallel mapping rejection and overflow/underflow paths

- 旧行为：series_parallel_thermal_resistance accepted outer/group mappings by iterating keys; extreme values could rely on downstream failures without a unified result check.
- 加固后：Outer sequence and each parallel group reject Mapping/str/bytes; empty groups, overflow and underflow/parallel conductance overflow raise ValueError; generators and normal values remain supported; final result must be finite positive.
- 覆盖测试：`TestThermalDynamicHardening.test_series_parallel_mapping_and_overflow_paths`

### TD-07 — `tests/test_thermal_hardening_v018.py`：Cross-API extreme-grid invariant test

- 旧行为：No systematic invariant test existed that every public thermal_dynamic API either returns finite values or raises ValueError on extreme finite grids.
- 加固后：New test sweeps extreme R_th/C_th/time/power/large integer/via-count combinations across all 13 public thermal_dynamic functions and asserts only finite results (positive where required) or ValueError, with no leaked non-ValueError exceptions and no inf/nan fields.
- 覆盖测试：`TestThermalDynamicHardening.test_all_public_apis_finite_or_value_error_on_extreme_grids`

### 边界行为速查

**thermal 网络**

- `fixed_temperature_k`：finite real, strictly > 0 K (0, negative, NaN, Inf, bool rejected with ValueError)
- `solved_node_temperature_k`：finite and strictly > 0 K; otherwise ValueError
- `singular_or_floating_without_boundary`：ValueError
- `non_finite_matrix_rhs_branch_flow_outflow_residual`：ValueError (no inf/nan returned)
- `stiff_connected_network`：unscaled path first; one row-equilibration fallback; still must pass energy-balance residual check or ValueError
- `huge_int_overflow_float`：ValueError
- `node_index_types`：Integral (incl. numpy integers) accepted; bool/float/str rejected

**thermal_dynamic**

- `absolute_ambient_temperature_k`：finite strictly > 0 K; ambient+rise must remain finite positive else ValueError
- `negative_initial_rise_k`：ValueError (>= 0 required)
- `overflow_or_positive_underflow`：ValueError (time constants, steady/step/pulse rises, pulse energy, segment energy, positive-power recursion rise, pulse tail)
- `limits_kept_finite`：long t/tau or duration/tau saturation returns finite steady state; zero time/power returns 0.0; long zero-power cooling may approach 0.0
- `segment_cap`：100000 segments maximum; 100001 -> ValueError before materialization
- `via_array_large_n`：>100000 identical branches analytic without list; finite result or ValueError on float overflow
- `mapping_inputs`：ValueError for segments, via extra paths and series/parallel groups
- `public_api_contract`：all public APIs return finite values or raise ValueError on extreme grids; no inf/nan

## 3. 实际测试结果

环境：Python 3.13.13，Windows（win32），`PYTHONDONTWRITEBYTECODE=1`，`python -B`。

| 命令 | 运行数 | 结果 | 输出 SHA-256（前 16 位） |
|---|---:|---|---|
| `python -B -m unittest tests.test_thermal -v` | 55 | OK（returncode=0） | `1f04f2392498482a` |
| `python -B -m unittest tests.test_thermal_dynamic_v017 -v` | 39 | OK（returncode=0） | `d19b925df3bb0ed1` |
| `python -B -m unittest tests.test_thermal_hardening_v018 -v` | 16 | OK（returncode=0） | `bf08e28d318c4039` |
| `python -B -m unittest tests.test_thermal tests.test_thermal_dynamic_v017 tests.test_thermal_hardening_v018 -v` | 110 | OK（returncode=0） | `484d2396d9693956` |

新增测试（`tests/test_thermal_hardening_v018.py`）：

- `test_all_public_apis_finite_or_value_error_on_extreme_grids`
- `test_characteristic_time_underflow_and_overflow_paths`
- `test_extreme_time_constant_and_steady_boundaries`
- `test_piecewise_query_upfront_validation_and_underflow`
- `test_pulse_energy_and_pulse_response_boundaries`
- `test_series_parallel_mapping_and_overflow_paths`
- `test_simulate_piecewise_overflow_underflow_and_stability`
- `test_step_response_extremes_and_absolute_temperature_boundaries`
- `test_via_array_large_count_and_extra_path_sequences`
- `test_fixed_absolute_temperature_must_be_positive_kelvin`
- `test_integral_node_indices_accept_numpy_integers_when_available`
- `test_mapping_inputs_are_rejected_where_sequences_are_required`
- `test_original_formula_values_and_reference_network_unchanged`
- `test_singular_floating_and_nonfinite_network_paths_raise_value_error`
- `test_solved_unknown_temperature_must_stay_positive_kelvin`
- `test_stiff_connected_network_runs_equilibrated_fallback_with_balance`

## 4. 限制与未验证范围

- Scope is software boundary hardening of L0 analytical modules only: not a thermal design release, not FEA, not PLECS/experiment/L4 calibration, and not a substitute for hardware thermal review. All physical hardware/designs remain NOT_RELEASED.
- No material, geometry, thermal-capacitance or thermal-resistance defaults were added; conductivity/resistance parameters remain caller-supplied and required. Normal-domain formulas and values are unchanged.
- The nodal-network solver still requires absolute temperatures > 0 K and realistic input scaling: the energy-balance residual threshold 1e-7*flow_scale is unchanged, so an extreme ~1e24 conductance contrast (e.g. 1e-12 K/W + 1e12 K/W in series at ~300 K) is rejected with ValueError rather than returning temperatures whose branch-flow difference cannot be represented accurately in double precision.
- The row-equilibration retry is a single deterministic fallback for stiff connected networks; it is not a general arbitrary-precision solver and does not replace post-solve energy-balance / finite checks.
- Underflow policy rejects mathematically positive quantities that round to 0.0 below double range (e.g. steady/step/pulse rises, pulse/segment energies, time constants, characteristic times, dt/tau steps, and finite-time pulse tails) with ValueError. Zero power, zero elapsed time, zero initial rise, and the limiting long zero-power cooling endpoint may still return exactly 0.0.
- Piecewise power histories are capped at 100000 PowerSegment entries and via arrays above 100000 identical branches use an analytic harmonic sum. The cap/threshold is an implementation guard, not a physical limit. For >100000 via branches the analytic form can differ from a materialized fsum list only by rounding order (validated against the analytic formula to 1e-12 relative tolerance); counts <=100000 keep the original path.
- No full repository test suite, CI script, solver, database or model operation was run in this sub-task; only tests.test_thermal, tests.test_thermal_dynamic_v017 and tests.test_thermal_hardening_v018 were executed. Old tests and existing V0.1.6/V0.1.7 example artifacts were read-only reference and were not rewritten.
- No git commit/push, main DB, v003 model, registry, desktop/user files or user processes were touched. Temporary probe/build outputs were kept outside the repo under <TEMP>/v018_thermal_tmp and removed after artifact generation.

## 5. 未改动边界

- No material/geometry defaults introduced
- Normal-domain formulas and closed-form values unchanged (verified by old tests and new spot checks)
- Main SQLite DB not opened/modified; v003 model untouched
- Old testing artifacts and V0.1.6/V0.1.7 example JSON/MD files not modified
- No git commit or push performed
- No desktop/user files, registry, or user processes touched
- No solver/experimental/FEA/PLECS runs performed; L4 remains 0; hardware NOT_RELEASED

## 6. 复现命令

```powershell
python -B -m unittest tests.test_thermal -v
```
```powershell
python -B -m unittest tests.test_thermal_dynamic_v017 -v
```
```powershell
python -B -m unittest tests.test_thermal_hardening_v018 -v
```
```powershell
python -B -m unittest tests.test_thermal tests.test_thermal_dynamic_v017 tests.test_thermal_hardening_v018 -v
```

