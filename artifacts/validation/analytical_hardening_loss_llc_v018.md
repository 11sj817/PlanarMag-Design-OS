# V0.1.8 解析模块边界加固验证（loss_budget / llc）

- 对象：`src/planarmag/analytical/loss_budget.py`、`src/planarmag/analytical/llc.py`、`tests/test_analytical_hardening_v018.py`
- 日期：2026-12-29；Python 3.13.13（Windows，`python -B`，`PYTHONDONTWRITEBYTECODE=1`）
- 证据层级：**L0/L1 解析计算的软件边界测试，非实测、非求解器/PLECS/FEM 证据、非硬件验证**；`status=RESEARCH_ONLY_NOT_RELEASED`，`hardware_status=NOT_RELEASED`
- 范围：`docs/reviews/analytical_modules_audit_v017.md` 中 loss_budget/llc 的 P2/P3 边界项；未改主 DB/v003/旧 artifacts，未运行求解器，未执行 git commit/push。

## 修复项

### LB-H1（P2-1 extreme via/bar currents (conductor.py:128, loss_budget.py:784) + foil path）
- 修复：Pre-check squared foil currents; wrap via/bar geometry, resistance, loss and foil engine calls so OverflowError/ZeroDivisionError/FloatingPointError become ValueError; validate every row/derived/aggregate/summary numeric field as finite (and positive where physically required). Huge Python ints also convert to ValueError.
- 加固后行为：Extreme currents (1e200/1e308), extreme geometry/counts and huge ints are rejected with ValueError; no OverflowError or non-finite result escapes.
- 测试：`test_extreme_via_and_bar_currents_raise_value_error`, `test_extreme_foil_currents_and_huge_integers_raise_value_error`, `test_extreme_geometry_and_counts_raise_value_error`

### LB-H2（P2-1 sharing_factor=1e308 produced inf peak current density）
- 修复：Validate via area, single resistance, loss, per-via loss, current, mean density and sharing-adjusted peak density as positive finite before returning; final recursive finite check covers the full result and as_dict().
- 加固后行为：sharing_factor values that overflow a derived field (e.g. 1e308, 1e305 for the reference geometry) raise ValueError. Large but representable values (e.g. 1e200) still compute finite results with the existing >1.0 warning.
- 测试：`test_extreme_sharing_factor_rejected_not_nonfinite`, `test_as_dict_rejects_nonfinite_internal_numbers`

### LB-H3（P3-2 foil closure absolute tolerance floor 1e-6 A/m）
- 修复：Closure tolerance is now relative only: 1e-9 * sum(|I_layer|/width_m); the same helper supplies the provenance tolerance. Zero/non-finite/underflowed sheet currents are rejected.
- 加固后行为：Single foils with 1e-9/1e-6/1e-5 A at 1 m width are rejected with ValueError; an exactly balanced tiny pair remains valid and reports a relative-only tolerance (2e-18 A/m for +/-1e-9 A).
- 测试：`test_foil_closure_has_no_absolute_tiny_current_floor`, `test_normal_domain_values_and_metadata_unchanged`

### LB-H4（P3-2 sharing_factor=1.0 default warning/assumption）
- 修复：Preserved default 1.0 semantics and warning behavior so existing tests and stored artifacts stay compatible; clarified the ideal-equal-sharing assumption in the ViaGroupSpec docstring (runtime limitations/provenance text already state it and were not altered).
- 加固后行为：Default sharing_factor=1.0 still emits no sharing_factor warning; >1.0 still warns; limitations and provenance note remain explicit. This remains a documented assumption, not a layout-derived quantity.
- 测试：`test_default_sharing_factor_warning_semantics_preserved`

### LB-H5（P3-2 output_voltage_v * output_current_a semantics）
- 修复：Documented in compute_loss_budget that V*I is RMS multiplied directly as unity-power-factor equivalent real power (DC/unity-PF); non-resistive AC loads should pass output_power_w. No formula or mode-key change.
- 加固后行为：voltage_times_current mode and output_mode/inputs.output unchanged; ordinary examples numerically identical.
- 测试：`test_normal_domain_values_and_metadata_unchanged`

### LB-H6（P2-1 as_dict all-numbers-finite claim）
- 修复：Added recursive finite-number validation to LossBudgetResult.as_dict() and after compute_loss_budget() assembly.
- 加固后行为：Normal and boundary-accepted outputs serialize with json.dumps(allow_nan=False); internally tampered/constructed non-finite payloads raise ValueError from as_dict().
- 测试：`test_as_dict_rejects_nonfinite_internal_numbers`, `test_extreme_sharing_factor_rejected_not_nonfinite`

### LLC-H1（P3-1 llc_fha_tank_parameters ZeroDivisionError / fp=0 / k=inf / zr=inf）
- 修复：Wrap tank normalization arithmetic and require fr_hz, fp_hz, k_ratio and zr_ohm to be positive finite (not just finite); huge int inputs convert OverflowError to ValueError. as_dict validates finiteness.
- 加固后行为：Underflowing lr*cr, overflowing (lr+lm)*cr, k->inf and zr->inf cases raise ValueError; normal fr/fp/k/Zr values are unchanged.
- 测试：`test_tank_parameters_reject_extremes_with_value_error`, `test_tank_parameters_normal_and_as_dict_guard`

### LLC-H2（P3-1 gain_complex (-0+0j), omega*cr ZeroDivisionError, non-finite tank/point fields）
- 修复：Validate omega, omega*Lr, omega*Lm and omega*Cr as positive finite; check Z_p and Z_in finiteness/non-zero before division; catch complex arithmetic OverflowError/ZeroDivisionError; public gain_complex rejects zero/non-finite |H|; point checks positive q/fn/omega/rms fundamental and catches ac_load_power_w **2 overflow; final recursive finite check covers point result and as_dict().
- 加固后行为：Tiny fsw gains, omega*cr underflow, huge fsw, extreme tank values and huge ints raise ValueError instead of 0j/ZeroDivisionError/non-finite fields; normal-domain values and as_dict() are bit-identical to before.
- 测试：`test_gain_complex_rejects_zero_gain_and_nonfinite_impedance`, `test_point_rejects_underflow_overflow_without_zero_division`, `test_normal_domain_result_and_as_dict_finiteness`

## Before / After（实测探针）

| case | 输入 | before | after |
|---|---|---|---|
| LB-BA1 | `compute_via_group_loss(total_current_rms_a=1e200)` | OverflowError: (34, 'Result too large') | ValueError: via_group 'vg': via loss arithmetic failed for extreme inputs: (34, 'Result too large') |
| LB-BA2 | `compute_copper_bar_loss(current_per_bar_rms_a=1e200)` | OverflowError: (34, 'Result too large') | ValueError: copper_bar 'bar': bar loss/current-density arithmetic failed for extreme inputs: (34, 'Result too large') |
| LB-BA3 | `compute_foil_layer_loss(balanced +/-1e200 A)` | OverflowError: (34, 'Result too large') | ValueError: foil_layers[0].current_rms_a=1e+200 squared magnitude is not a positive finite float (overflow or underflow) |
| LB-BA4 | `compute_via_group_loss(I=20 A, sharing_factor=1e308)` | returned: loss_w=7.102014531205475e+306, sharing_adjusted_peak_current_density_a_per_m2=inf, average_current_density_a_per_m2=97941503.44116637 | ValueError: via_group 'vg': derived field sharing_adjusted_peak_current_density_a_per_m2 is non-finite or non-positive: inf |
| LB-BA5 | `compute_loss_budget(single foil width=1 m, I=1e-9 A)` | returned: copper_foil_layer_count=1 | ValueError: foil layer currents do not close the 1-D magnetic window: sum(I_layer / width_m) = 1e-09 A/m exceeds tolerance 1e-18 A/m; signed layer currents must satisfy sum(I_layer/width_m)=0 (e.g. forward and return layers) |
| LLC-BA1 | `llc_fha_tank_parameters(1e-200, 1e-200, 1e-200)` | ZeroDivisionError: float division by zero | ValueError: LLC tank normalization is not representable for the supplied lr_h/lm_h/cr_f (overflow/underflow): float division by zero |
| LLC-BA2 | `llc_fha_tank_parameters(1e308, 1e308, 1e-308)` | returned: fr_hz=0.15915494309189537, fp_hz=0.0, k_ratio=1.0, zr_ohm=inf | ValueError: fp_hz must be positive finite (overflow/underflow or invalid operating point), got 0.0 |
| LLC-BA3 | `llc_fha_tank_parameters(1e-308, 1e308, 1.0)` | returned: fr_hz=1.5915494309189536e+153, fp_hz=1.5915494309189536e-155, k_ratio=inf, zr_ohm=1e-154 | ValueError: k_ratio must be positive finite (overflow/underflow or invalid operating point), got inf |
| LLC-BA4 | `llc_fha_gain_complex(SYN, fsw=1e-300)` | returned: (-0+0j) | ValueError: gain_magnitude underflowed to zero or is non-finite; operating point is not representable |
| LLC-BA5 | `llc_fha_point(lr=100uH, lm=500uH, cr=1e-300 F, fsw=1e-300 Hz, n=4, 400V, 12.5ohm)` | ZeroDivisionError: float division by zero | ValueError: fn underflowed to zero; operating point is not representable: 0.0 |
| LLC-BA6 | `llc_fha_point(lr=1e150, lm=1e150, cr=1e-150, fsw=1e-300 Hz, n=4, 400V, 12.5ohm)` | ZeroDivisionError: float division by zero | ValueError: omega*Cr is non-finite or underflowed to zero for this operating point: 0.0 |

## 正常域兼容性

- loss_budget 参考算例：before total_loss_w=4.834770163019836 / after=4.834770163019836；efficiency before=0.9763967310863676 / after=0.9763967310863676；`as_dict` 完全相等=True，warnings 完全相等=True。
- llc FHA 参考算例（谐振点）：before/after `as_dict` 完全相等=True；fr=50329.212104487044 Hz，|H|=0.9999999999999998，Vo=99.99999999999997 V，P_out=799.9999999999995 W。
- LLC16K 静态结构示例（非 PLECS 结果）：before/after `as_dict` 完全相等=True；Vo=11.840908344427007 V，Ir_rms=4.804089481299055 A，P_out=98.3909546814885 W。
- API 签名/默认值/返回键/单位标签均未变；正常域 output/warnings 未变；旧 examples 未重生成（测试只读重算）。

## 测试计数（本轮实际运行）

- 改动前基线（旧 3 模块）：78 tests，78 passed，0 failures/errors。
- `tests.test_loss_budget`：32/32 passed。
- `tests.test_llc_analytical`：24/24 passed。
- `tests.test_llc_fha_budget_v017`：22/22 passed。
- `tests.test_analytical_hardening_v018`：14/14 passed（14 test methods containing many subtests）。
- 旧 3 模块合计：78/78 passed（0 回归）。
- 四模块合计：92/92 passed。
- 未运行：完整仓库测试、CI 脚本、任何求解器（FEMM/Maxwell/PLECS/KiCad）、硬件/热/绝缘测试。

## 残余限制与风险

- L0/L1 analytical research calculations only: no measurement (L4), no solver/PLECS/FEM validation and no hardware release; hardware remains NOT_RELEASED.
- conductor.py and the Dowell engine were not modified (outside assigned files): direct calls to their public functions with extreme values can still raise OverflowError/ZeroDivisionError; loss_budget.py validates and converts those failures at its own boundary.
- Foil closure tolerance remains relative 1e-9 * sum(|I_layer|/width_m); a stack with relative residual <= 1e-9 is accepted by design, while zero current per layer remains rejected.
- Very large but representable sharing_factor values (e.g. 1e200 for the reference geometry) are accepted with a warning if every derived field is finite; no physical upper bound on sharing_factor is invented, and >1.0 remains a user scalar not derived from a layout solve.
- Default sharing_factor=1.0 emits no warning to preserve existing tests/artifacts; it remains an ideal equal-sharing assumption documented in limitations/provenance.
- output_voltage_v * output_current_a remains P_out = V*I (unity power factor / DC equivalent); using it for non-resistive AC loads can overestimate efficiency; pass real output_power_w instead.
- Extreme magnitudes that still produce positive finite floats (e.g. balanced 1e-9 A foils, or frequency 1e-300 Hz with allow_extrapolation=True) can compute finite arithmetic; finiteness rejection does not make such operating points physically meaningful or validated.
- Existing physical model assumptions/limitations are unchanged: Dowell 1-D foil, lumped DC I2R via/bar (no skin/proximity), classical sinusoidal Steinmetz core loss, no thermal/leakage/termination/gap-fringing terms.
- Only the four named test modules were run locally; full-suite/CI and downstream integration (e.g. system_budget/reporting) were not revalidated beyond the three legacy modules.

## 文件与受保护 artifacts

- `src/planarmag/analytical/loss_budget.py`：after sha256 `66852d749041325353a8a596417d0f28d2d007e5b0306b496384d0ecfdbf6cc1`，61201 B；before sha256 `75bfd0455cc019c920ec3c31a7ea83926fe90f6cf3b9226a7eff10942e2af00a`。
- `src/planarmag/analytical/llc.py`：after sha256 `30f45325548bf2239c5455695d1e957423ce53dde4f86b6dd30f7f8559672f26`，26494 B；before sha256 `5bb57f19dd052d5537b56dea6907537d12e80d7ffbb174c22a680435e994e28d`。
- `tests/test_analytical_hardening_v018.py`：after sha256 `2e1e0f7fe7aa1dbceae0b4e358686eaf9e5f0cd13cad2e2194c93e2e310763cb`，20916 B；before sha256 `(new file)`。
- `artifacts/analytical/loss_budget_examples_v016.json`：sha256 `bd2124280f3348659f55ce999eb6dc1af9fb0ac7356f2c6894288d0e105864de`，与 v017 审计前缀一致=True；modified_by_this_task=False。
- `artifacts/analytical/llc_fha_examples_v016.json`：sha256 `1831c0ecb65ae1520715e9427fc45af0e29504fed1554788f1315bb56aa21b8b`，与 v017 审计前缀一致=True；modified_by_this_task=False。
- `artifacts/analytical/llc_fha_budget_examples_v017.json`：sha256 `27c09e6142839d7c61818c9aea425a115e89654aca05d7cf0af023d01425c521`；modified_by_this_task=False。
- `datasets/core_loss/steinmetz_parameters_v013.jsonl`：sha256 `42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553`；modified_by_this_task=False。

## 复现

- python -B -m unittest tests.test_loss_budget tests.test_llc_analytical tests.test_llc_fha_budget_v017 tests.test_analytical_hardening_v018
- Set PYTHONDONTWRITEBYTECODE=1 to avoid bytecode writes; tests are offline and read-only.
- Before-state values were captured with read-only copies of the original two modules in a temporary directory outside the repository; the temporary directory was removed after artifact generation.

> 通过测试仅证明所测软件边界行为，不构成 L4 实测、求解器精度、热/绝缘/制造或硬件发布证据；硬件状态保持 NOT_RELEASED。
