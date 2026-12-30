# V1 独立 QA、L4 实验模板与校验矩阵（`qa.py`）

> 模块：`src/planarmag/studio/qa.py`（T20 独立验收、实验与质量控制）  
> 测试：`tests/test_studio_qa.py`（离线 unittest）  
> 交付产物：`artifacts/v1_studio/qa/`（QA 输出/模板/检查表/测试日志）  
> 硬件状态：**NOT_RELEASED**（研究用途；不构成制造、上电、绝缘、热或安全放行）  
> 基线：`main@7ae4939`；不调用求解器 / RPC / 网络，不修改既有数据库/模型/数据，不改写其他任务目录。

## 1. 定位与边界

`qa.py` 提供 Studio V1 的**独立 QA 与实验数据入口**，不复用生产函数证明自身：

- **独立手算**全部在 `qa.py` 内实现（纯数学公式），再把已存在 Studio 模块的输出与独立值比较；不调用被测模块计算“期望值”。
- **只读**：模块文件/文档/测试用 AST 与文本检查；SQLite 数据库一律 `file:...?mode=ro&immutable=1` + `PRAGMA query_only=ON`，不建表、不写入、不 checkpoint。L4 导入与校准就绪检查**永不写主 DB**。
- **三态诚实**：总体 `status ∈ {VERIFIED, FAILED, UNVERIFIED}`；任一检查 `FAIL` → 总体 `FAILED`；仅当全部已执行检查均 `PASS`（含实测回归子集）才可为 `VERIFIED`；缺失模块、未运行回归、缺失/不完整交付物、未决数据检查一律 `UNVERIFIED`，**不因其他代理未完成或缺失模块而误报 VERIFIED**。
- 软件 QA 只证明所测版本/所测行为的软件一致性，**不代表全项目通过、不代表物理正确性、不代表硬件放行**。

## 2. 稳定 API

```python
from planarmag.studio.qa import (
    run_qa_checks, l4_template, import_l4_record,
    calibration_readiness, build_validation_matrix, write_qa_report,
)
```

### 2.1 `run_qa_checks(project=None, modules=None, *, run_tests=False, test_modules=None, test_timeout_s=240.0, root=None) -> dict`

- `project`：`dict | None`；`None` 时读取 `projects/V1-STUDIO-DEMO/project.json`（不存在则用内置同值 fallback）。
- `modules`：模块标识列表（任务号 `"07"`、`"T07"`、键 `"via"`、`"via_designer"`、`"via_designer.py"` 等；`None` = 全部 20 项）。未知标识记入 `unknown_modules` 并产生 `UNVERIFIED` 检查，不崩溃。
- `run_tests`：默认 `False`（不跑全仓）。为 `True` 时用 `sys.executable -B -m unittest <test_modules> -v` 子进程运行指定离线测试子集（`test_modules` 未给时按所选模块的测试文件推导；为空则 `UNVERIFIED`）。
- 返回顶层键（均为严格 JSON 可序列化，`json.dumps(..., allow_nan=False)` 通过）：
  `{schema_version, kind, tool, generated_at, root, project_id, project_source, scope, status, hardware_status, selected_modules, unknown_modules, missing_modules, modules, summary, checks, tests, l4, regression_summary, limitations, not_verified, statement}`。
- `checks[]`：`{id, category, name, status: PASS|FAIL|WARN|UNVERIFIED, detail, ...证据字段}`。
- 检查类别：
  1. `module_inventory` / `module_static`：文件/文档/测试存在性、AST 语法、稳定 API 符号、禁止直接网络客户端/求解器库 import（静态扫描）、`NOT_RELEASED` 标签；缺失仅 `UNVERIFIED`（列出缺失），存在但 API 缺失/语法错误/禁止 import 为 `FAIL`。
  2. `independent_calc`：独立手算 vs 模块输出（见 §3）。
  3. `l4_intake`：模板与合成隔离自检。
  4. `data_authenticity` / `data_leakage`：L4 计数、未验证数据不进训练、V1 DataLab 泄漏/重复设计/重复网格、标签与单位、JSON 非有限值/状态字段、PM020 关键数值/状态与 README/实验简报一致性（只读）。
  5. `stability`：回归测试子集（`run_tests=False` 时 `UNVERIFIED` 并说明；存在旧日志只作信息，不冒充本轮实测证据）。
- 总体 `summary`：`{total, by_status, by_category, failed_ids, warn_ids, unverified_ids, passed_ids}`。

### 2.2 `l4_template() -> dict`

返回空白低能量 L4 实验数据模板（**不含任何真实测量数值**）：

- `template_status="TEMPLATE_NOT_MEASUREMENT"`、`contains_real_measurements=False`、`approval_state="PENDING"`、`safety_state="NOT_RELEASED"`、`hardware_status="NOT_RELEASED"`、`energization_authorized=False`。
- `required_approvals`：7 项审批全部 `PENDING`（用户/项目负责人书面授权、独立工程评审、测试计划与判据冻结、实验室 EHS、数据管理、采购/制板（如需）、模型/代码变更（如需））。
- `supported_measurement_types`：`dc_4wire, ac_impedance, short_circuit_lcr, open_circuit_lcr, temperature_rise, thermal_resistance`。
- `supported_quantity_rules`：7 个目标量（`r_dc, r_ac, leakage_inductance, magnetizing_inductance, temperature_rise, thermal_resistance, r_ac_over_r_dc`）的 SI 单位、可转换报告单位与因子、允许的测量类型、频率规则、符号规则；与既有 `planarmag.experiments.l4_measurements.QUANTITY_SPECS` 逐项对齐（测试断言）。
- `measurement_sections`（8 节，全部 `TEMPLATE_NOT_MEASUREMENT` / `PENDING`，数值槽位为 `None` 或 `<PLACEHOLDER>` 字符串）：
  1. `dc_resistance`（DC R，4 线，正反向）
  2. `ac_resistance`（AC R，4 端阻抗）
  3. `lcr_short_leakage`（LCR 短路漏感）
  4. `lcr_open_magnetizing`（LCR 开路励磁电感 Lm）
  5. `lcr_table`（LCR 表/扫频导出：表模板，**每行标量须各自作为一条 L4MeasurementRecord 导入**并引用原始导出文件 SHA-256）
  6. `oscilloscope_waveform`（示波器原始波形 + 派生量：附录/派生件，当前核心 intake schema 不把波形/效率作为 `L4MeasurementRecord` 目标量）
  7. `temperature`（温升 K / 热阻 K/W）
  8. `efficiency`（效率：由校准后的输入/输出功率派生，保留原始文件 SHA-256 与不确定度）
- 强制要求（模板与导入共用）：
  - **字段**：`schema_version, record_type, data_class, measurement_id, sample_id, coupon, target_quantity, value_si, unit, uncertainty, temperature_k, conditions, measured_at, operator, instrument, tier="L4_EXPERIMENT", raw_files(≥1), verification_status="UNVERIFIED_L4_IMPORT"`；`conditions` 含 `measurement_type, frequency_hz, excitation, calibration(AC/LCR 建议显式), sop_id, fixture` 等。
  - **SI/数值**：`value_si` 有限 JSON 数（拒绝 NaN/Infinity/bool/字符串）；`unit` 必须为目标量 SI 单位；正值量 `>0`，温升 `>=0`；DC 频率必须 `0.0`，AC 必须 `>0`；工程单位只能出现在 `reported_value/reported_unit` 且必须带 `unit_conversion`（因子+来源），`value_si = reported_value × factor`（1e-9 相对一致）。
  - **不确定度 k=1**：`uncertainty.standard_k1_si`（k=1 标准不确定度，SI 单位）必填有限非负；`coverage_factor ∈ [1,10]`；若给 `expanded_si` 必须等于 `coverage_factor × standard_k1_si`（1e-6 相对）；`method`、`budget_id` 非空；非零值要求 `standard_k1_si < |value_si|`。**QA strict 模式额外要求 `standard_k1_si > 0`**。
  - **来源**：`provenance.source_ref`（严格模式必需；预检缺失仅警告）；`verification_status` 只能为 `UNVERIFIED_L4_IMPORT`，不允许自声明 `VERIFIED/REVIEWED/VALIDATED` 等保留状态。
  - **原始文件 SHA-256**：`raw_files` 至少 1 条；`path` 为归档相对路径（拒绝绝对路径/盘符/UNC/file URI/`..`）；`sha256` 为 64 位小写十六进制且拒绝单字符占位；`size_bytes` 若声明须匹配实际大小。
- 模板中的建议安全包络不写具体数值（`<SET_AND_APPROVE_WITH_EHS_BEFORE_ANY_ENERGIZATION>`），引用 `docs/workflows/l4_low_energy_experiment_package_v018.md`；**任何加电/制板/采购前须取得用户书面授权、独立工程评审与 EHS 批准**。

### 2.3 `import_l4_record(record, raw_files_dir=None, strict=False, demo_synthetic=False) -> dict`

只读校验单条 L4 记录（复用 `planarmag.experiments.l4_measurements.validate_l4_record`，不修改该模块），并增加独立 SI/不确定度/来源/哈希格式交叉检查：

| 输入情形 | `ok` | `status` | 说明 |
|---|---|---|---|
| 合法测量记录，`strict=False`（预检） | `True` | `UNVERIFIED_L4_IMPORT` | `formal_acceptance=False`；`acceptance_status="PREFLIGHT_ONLY_NOT_FORMAL_ACCEPTANCE"`；缺归档根/文件缺失仅警告 |
| 合法测量记录，`strict=True` 且 `raw_files_dir` 存在、全部原始文件在根内且 SHA-256/大小匹配、来源与 k=1>0 | `True` | `UNVERIFIED_L4_IMPORT` | `formal_acceptance=True`；`acceptance_status="STRICT_INTAKE_ACCEPTED_RAW_HASH_VERIFIED"`（仅软件原始文件门禁；记录仍是 UNVERIFIED，硬件 NOT_RELEASED） |
| 严格模式缺归档根/文件缺失/哈希或大小不符/路径逃逸/缺 `provenance.source_ref`/`standard_k1_si<=0` | `False` | `REJECTED` | `errors[]` 列明原因 |
| 合法合成记录（含 `SYNTHETIC_*` 标签或 `data_class=SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`），`demo_synthetic=False` | `False` | `SYNTHETIC_QUARANTINED` | `quarantined=True`、`imported=False`，绝不作为实测数据 |
| 合法合成记录，显式 `demo_synthetic=True`、`strict=False` | `True` | `SYNTHETIC_DEMO_ONLY` | 仅演示材料：`quarantined=True`、`formal_acceptance=False`、`verification_status=UNVERIFIED_L4_IMPORT`、`db_written=False` |
| 合成记录 + `strict=True`（无论 `demo_synthetic`） | `False` | `SYNTHETIC_QUARANTINED` | 严格实测入口永不接受合成/带合成标签记录 |
| 非法记录（非 dict、非 SI 单位、负/零非法值、NaN/Inf、bool、单位换算不一致、缺失/不一致不确定度、缺原始文件、占位哈希、自声明 VERIFIED、测量类型/目标量/频率不匹配、绝对路径/`..` 等） | `False` | `REJECTED` | `errors[]` 列明原因 |

- **`measurement_type` 列表支持**：`supported_measurement_types` 固定列出全部 6 种测量类型；每条记录自身只对应一个 `conditions.measurement_type`（或便捷顶层 `measurement_type` 字符串/单元素列表），多元素列表会被拒绝并提示支持列表；每类目标量/测量类型组合均经测试覆盖。
- 返回体包含：`status, ok, errors, warnings, quarantine_reason, quarantined, demo_accepted, imported, formal_acceptance, acceptance_status, verification_status="UNVERIFIED_L4_IMPORT", hardware_status="NOT_RELEASED", db_written=False, raw_file_checks[], si_checks{}, synthetic_tags[], record_summary, validated_record, supported_measurement_types, reused_module="planarmag.experiments.l4_measurements.validate_l4_record", l4_db_counts, real_l4_count_in_db`。
- **不写主 DB**；`real_l4_count_in_db` 只读现有 DB 汇总（当前 `databases/simulation_factory.sqlite`、V1 DataLab `research.sqlite`、PM020 `factory.sqlite` 与 `measurements.json` 的真实 L4 计数均为 **0**）。

### 2.4 `calibration_readiness(records: list) -> dict`

- 无有效真实记录（空列表/仅合成/仅非法）→ `status="NO_REAL_L4_DATA_PROCESS_ONLY"`：只报告流程/校验就绪与缺失输入。
- 有 schema 合法但未验证的非合成记录 → `status="UNVERIFIED_L4_OBSERVATION_ONLY"`：只给 `observational_summary`（按目标量 n/min/max/median，明确标注 `UNVERIFIED_L4_IMPORT_OBSERVATION_ONLY_NOT_CALIBRATION`）与 `missing_for_calibration` / `readiness_checks`。
- 恒定：`calibration_performed=False`、`calibration_claim="NONE"`、`model_released=False`、`release_authorized=False`、`can_calibrate=False`、`hardware_status="NOT_RELEASED"`；**从不校准、重训、晋升模型或放行硬件**。

### 2.5 `build_validation_matrix(module_status=None, *, root=None) -> dict`

- 输出 V1 **20 项任务**（任务号 01–20、角色名、真实交付物清单、期望 API、验收文字、硬件状态）。
- 状态**不硬编码 PASS**：
  - 未传入 `module_status`：仅做磁盘交付物/API 检查，存在也只记 `UNVERIFIED`（`disk_only_pending_verification`），缺失/不完整 `UNVERIFIED` 并标 `disk_state=MISSING|PARTIAL`。
  - 传入 `module_status`（键可为任务号 `"03"`/`"T03"`、键 `"theory"`、模块名/角色名；值可为字符串或 `{"status","notes"}`）：`PASS/VERIFIED/COMPLETED` 归一化为 `VERIFIED`、`FAIL/FAILED` 为 `FAILED`、其余为 `UNVERIFIED`。声明的 `VERIFIED` 仅当交付物完整（模块/测试/必需文档/静态前端）且 API 符号存在时保留（`passed_in_with_disk_evidence`）；否则降级 `UNVERIFIED`（`passed_in_downgraded`）并注明缺口。
  - `overall_status`：任一 `FAILED` → `FAILED`；全部 20 项 `VERIFIED` → `VERIFIED`；否则 `UNVERIFIED`。
- 未识别键记入 `ignored_module_status_keys`，不静默吞掉。矩阵是验收对照模板，不替代物理/求解器/硬件验证。

### 2.6 `write_qa_report(result, out_path, *, qa_dir=None) -> dict`

- 仅允许写到 `artifacts/v1_studio/qa/`（`qa_dir` 仅测试/内部用；默认目录固定）。相对路径相对 QA 目录解析；任何逃逸（`..`、绝对路径指向外部、目录目标）抛 `ValueError`；原子写（临时文件 + `os.replace`）；按扩展名输出 JSON 或 Markdown；返回 `{ok, path, bytes, sha256, format}`。

## 3. 独立手算项与当前对照结果

所有公式在 `qa.py` 内实现；`_selfcheck_constants()` 用字面手算常数自检（误差 ≤1e-12）。当前在演示工程 `projects/V1-STUDIO-DEMO/project.json` 上与可导入模块的对照全部 `PASS`：

| 独立手算项 | 独立参考值 | 对照模块/字段 | 当前结果 |
|---|---|---|---|
| 过孔单孔 DC R（0.30 mm 成品孔 / 25 µm 孔壁 / 1.6 mm 长 / 58 MS/m，20 °C） | `A=π·t·(d+t)=2.5525440310417068e-8 m²`；`R=ρL/A=1.0807338310749393 mΩ` | `via_designer` `r_dc_single_ohm`；`design_theory` `r_via_single_ohm` | PASS（相对误差 ~1e-16） |
| 6 孔并联 DC R（理想均流） | `R/6=0.18012230517915656 mΩ` | `via_designer` `r_group_barrel_only_ohm`；`design_theory` `r_via_parallel_ohm` | PASS |
| 铜电阻率/过孔 100 °C 温度修正 `ρ(T)=ρ20[1+α(T−20)]`，α=0.00393/K | 以 58 MS/m 为 ρ20：`ρ(100°C)=2.2662068965517243e-8 Ω·m`，单孔 `1.4205165475649002 mΩ`，比值 `1.3144`；以 1.724e-8 为 ρ20：`ρ(100°C)=2.2660256e-8 Ω·m`，`δ(100°C,200kHz)=1.6940941383e-4 m` | `via_designer` `rho_ohm_m`/`r_dc_single_ohm`；`design_theory` `copper_resistivity_ohm_m`/`r_via_single_ohm`/`skin_depth_m`；`loss_analyzer` `rho_ohm_m`/`p_dc_total_w` 比值 | PASS（`p_dc` 100/20 比值=1.3144；`p_cu_total_w` 随温度上升） |
| `ΔT = Rth·P` | `Rth=2 K/W, P=10 W → ΔT=20 K`；25 °C → 45 °C；演示工程 ambient 40 °C → hotspot 60 °C | `thermal_coupled`（单节点显式网络）`node_rises_k/max_rise_k/hotspot`；`design_theory` `temperature_rise_k/hotspot_c` | PASS |
| 功率/电流/匝比/伏秒/磁通密度（演示 48 V→12 V, 100 W, η=0.96, 200 kHz, Np=4, Ns=1, Ae=1.3e-4 m²） | `Pin=104.1667 W`，`Iout=8.3333 A`，`Iin=2.17014 A`，匝比 4，`V/turn=12 V`，半周期伏秒 `3e-5 V·s`，`B_pk=Vin/(4fNpAe)=0.1153846 T`，`ΔB=0.2307692 T` | `design_theory` summary 8 键 | PASS（相对误差 ≤1e-9） |
| Dowell 1-D 经典箔系数极限/单调性 | `F_R(Δ→0)=1`；随频率/铜厚/层数 m 单调增；70 µm/200 kHz/58 MS/m/m=4 → `1.0882186917043306`（ρ=1.724e-8 时 `1.0882327797589462`） | `design_theory` `rac_ratio`（classical 回退）；`loss_analyzer` `f_r_total`；`winding_designer` `dowell.classical.f_r`；`loss_analyzer` 频率 1 Hz/50k/100k/200k/400k 与铜厚 35/70/140 µm 扫描 | PASS；`F_R(f=1 Hz)=1.000000000`，频率/厚度严格单调 |
| 矩形脉冲占空比谐波（A=10, D=0.4） | `I_dc=A·D=4.0 A`，`I_rms=A√D=6.324555320336759 A`，基波 RMS `=√2·A·sin(πD)/π=4.281258496040317 A`，5 次谐波为 0 陷波 | `loss_analyzer` `harmonics.waveform.expected_time_domain_rms_a`、`dc.i_dc_a`、1 次 `i_rms_a`、5 次缺失/≈0 | PASS（相对误差 ≤1e-6，5 次=0） |
| LLC 谐振（Lr=10 µH, Lm=100 µH, Cr=100 nF） | `f_r=1/(2π√(LrCr))=159154.9431 Hz`，`f_p=1/(2π√((Lr+Lm)Cr))=47987.0209 Hz`，`k=Lm/Lr=10`，`Z_r=√(Lr/Cr)=10 Ω` | `planarmag.analytical.llc.llc_fha_tank_parameters`（现有只读依赖；当前无 Studio 模块暴露 LLC/谐振 API） | PASS |
| 无伪造寄生量 | 漏感、寄生电容无完整几何/耦合模型时必须为 `None/UNVERIFIED` | `design_theory` `leakage_inductance_h/parasitic_capacitance_f` 及记录状态 | PASS |

> 说明：Duty 谐波对照使用 `loss_analyzer` 的显式 `current_waveform` 输入（A=10、D=0.4、100 次谐波）；LLC 谐振目前对既有 `analytical.llc` 依赖做独立核对，未来若 T18/其他 Studio 模块暴露 Duty/谐振字段，可在 `qa.py` 增加对应模块对照项。

## 4. 数据真实性、来源与训练泄漏检查（只读）

`run_qa_checks` 的全局数据检查（始终运行；文件/DB 缺失时记 `UNVERIFIED`，不崩溃）：

1. **`data.l4_real_count_zero`**：只读统计既有 `databases/simulation_factory.sqlite`、`artifacts/v1_studio/data_lab/research.sqlite`、`artifacts/experiments/PM020-20261229-01a2c024/report/factory.sqlite` 中 `tier LIKE 'L4%'` 样本数，以及 PM020 `measurements.json` 的 `real_count/matched_count`；当前全部为 **0**（`real_l4_total=0`）。任一 >0 → `FAIL`。
2. **`data.training_leakage`**（V1 DataLab `research.sqlite` 存在时）：
   - 独立重建各数据集 split 的样本 → 校验样本存在、`verified=1`、tier 一致、原始 split 与归一化 split 对应（FIT→FIT, VAL→VAL, TEST→TEST, HOLDOUT→VERIFY/VERIFY2，禁止 `LAYOUT_SCAN`）。
   - **同族跨 split**：独立计算训练池（FIT∪VAL）与评估侧（TEST∪HOLDOUT）的 `group_id/geometry_family` 交集，必须为空（否则 `FAIL`）；已文档化的 FIT/VAL 共享族与 TEST/HOLDOUT 共享 `r3_staggered`（两者均为不参与拟合/选择的 held-out 独立设计）作为 `documented_*_overlap` 如实报告，并与数据集自带 leakage 摘要交叉核对。
   - **重复物理设计**：对 `params_json` 去掉 `family/sample_id/run_id/...` 标签后规范化 SHA-256；跨 split 重复 → `FAIL`，同 split 重复 → 警告并降级 `UNVERIFIED`。
   - **重复网格/目标**：`(物理设计键, target_name, target_unit, target_value)` 规范化哈希；跨 split 重复 → `FAIL`，同 split 重复 → 警告。
   - **模型检查**（`kind='data_lab'`）：`training_sample_ids ∪ val_sample_ids` 与 `test_sample_ids ∪ holdout_sample_ids` 不得相交；训练/选择/评估样本必须 `verified=1`、非 `LAYOUT_SCAN`；训练/选择族与评估族不得相交；所有样本必须属于模型引用的数据集。当前 V1 DataLab：1 数据集（46 可用：FIT 28 / VAL 4 / TEST 4 / HOLDOUT 10；排除 12 个 `LAYOUT_SCAN`）、6 个 data_lab 模型（v001 `CANDIDATE_RESEARCH_ONLY`、v002–v006 `UNVERIFIED`），全部通过；46 个 L2 样本 `params_json` 无物理重复。
3. **`data.unverified_not_in_training`**：独立确认 DB 中 22 个未验证样本（`LAYOUT_SCAN`/AC/L3 stored 等）未被任何 dataset sample_ids 或 data_lab 模型训练/选择/测试/holdout id 引用；未验证样本进入训练 → `FAIL`。
4. **`data.labels_and_units`**：样本 tier 显式、`target_unit` 非空、目标值有限；无 verified 的 `LITERATURE_*`、`L4` 或 `SYNTHETIC` 样本；data_lab 模型状态仅允许 `CANDIDATE_RESEARCH_ONLY`/`UNVERIFIED` 且 metadata 标 `hardware=NOT_RELEASED, never_released=true`、`target_unit` 非空；PM020 factory DB tier 计数与 summary 一致。
5. **`data.json_nonfinite_and_status`**：严格解析 `artifacts/v1_studio/data_lab/**/*.json`（拒绝 NaN/Infinity token）；检查 `stats/model_report/dataset_summary` 的 `hardware=NOT_RELEASED`、模型 metadata 状态/单位字段；当前 25 个 JSON 全部通过。
6. **`data.pm020_consistency`**（只读 `summary.json`、`measurements.json`、`研究简报.md`、README、band400 摘要）：
   - `hardware=NOT_RELEASED`；PM020 `L4_count=0/L4_matched=0`、`measurements.real_count=0/matched_count=0`，简报“本机实测 0 条 / 成功配对 0 条”；
   - 35/35 配置通过（summary `counts.VERIFIED=35`）、16 个候选、独立计算 12 个 J 峰值网格差 >5%；
   - 逐行解析简报细网格表 16 行 R( mΩ)/损耗(mW) 与 summary 组值一致（≤1e-6 相对）；
   - 旧边界记录 `old_boundary.state=FAILED`；
   - PM020 factory DB 各 tier 样本数与 summary `factory_sample_counts` 一致（共 344）；
   - README 400 kHz 窄环带数值与 band400 summary 一致：纵/横排细网格 `R=2.603890/2.630538 mΩ`、不均衡 `24.3167%/0.00150%`、横排总铜损高 `13.324 µW`（计算差 13.324068 µW）。

## 5. 第一版 QA 工具箱/检查表（V1）

| 编号 | 检查域 | 检查内容 | 通过判据 | 当前状态（第一阶段） |
|---|---|---|---|---|
| Q1 | 模块交付物 | 20 项任务的模块/测试/文档/前端文件存在性 | 声明交付物齐全（缺失记 `UNVERIFIED` 并列缺失） | 全部 20 项存在（`qa_and_l4.md`/`test_studio_qa.py` 本任务交付后） |
| Q2 | 静态安全 | AST 语法、稳定 API 符号、禁止直接网络客户端/求解器库 import、`NOT_RELEASED` 标签 | 无语法错误/缺 API/禁止 import | 当前通过 |
| Q3 | 独立手算 | 过孔、温升、功率/电流/B、Dowell、铜温修正、Duty、LLC 谐振 | 独立值 vs 模块输出相对误差在容差内 | 全部 PASS（见 §3） |
| Q4 | L4 模板 | 无真实测量值、8 类区段、审批 PENDING、硬件 NOT_RELEASED、单位/k=1/来源/哈希要求 | 标志/占位/要求齐全 | PASS |
| Q5 | L4 导入 | 合法→`UNVERIFIED_L4_IMPORT`；严格→哈希/大小/路径/来源/k=1 门禁；合成隔离；非法拒绝；不写 DB | 各分支状态/错误符合预期、真实 L4 计数仍 0 | PASS（20 测试覆盖） |
| Q6 | 校准就绪 | 无真实数据仅流程；未验证数据仅观察；从不校准/放行 | `calibration_performed=false, model_released=false` | PASS |
| Q7 | 数据库真实性 | 既有 DB L4=0；未验证不进训练；标签/单位/JSON 有限/状态 | 全部满足 | PASS |
| Q8 | 泄漏检查 | 训练/评估族不相交、无跨 split 物理/网格重复、模型 id 隔离、文档化重叠加注 | 无禁用泄漏 | PASS（文档化 TEST/HOLDOUT 与 FIT/VAL 族重叠已报告） |
| Q9 | PM020 一致性 | 简报/README/summary/DB 数值与状态一致 | 无矛盾 | PASS（11 子项） |
| Q10 | 回归与总体 | 指定离线测试子集实跑；三态总体；缺失模块不虚报 | 子集通过且所有检查 PASS 才 `VERIFIED` | 见 `artifacts/v1_studio/qa/qa_result_latest.json` 与 `test_log.txt` |
| Q11 | 验收矩阵 | 20 项角色/交付物/API/验收模板；传入状态需磁盘证据支持 | 不硬编码 PASS；缺失降级 | 模板就绪；MAIN 控制器最终验收待集成后跟进 |

## 6. 测试与产物

- 测试命令（离线，`PYTHONDONTWRITEBYTECODE=1`）：

  ```powershell
  $env:PYTHONDONTWRITEBYTECODE="1"; python -B -m unittest tests.test_studio_qa -v
  ```

- 覆盖点（20 个 unittest）：独立公式手算正确性；QA 检查结构/三态/JSON 严格序列化；缺失模块与空根目录 graceful 且不虚报；非完整工程不崩溃；L4 模板无真实数值且与既有 `l4_measurements` 规格一致；合成隔离/demo 白名单/严格模式哈希与大小/路径逃逸/来源/k=1/非法记录拒绝/全部 6 种测量类型；`calibration_readiness` 流程与观察模式；validation matrix 不硬编码 PASS 且缺失降级；临时 DB 只读不变与 L4>0 检出；泄漏/同族/重复设计/未验证训练检出；真实仓库数据只读检查；回归子集实跑；`write_qa_report` 路径逃逸拒绝；QA 模块静态无网络/求解器/DB 写语句。
- 实际运行日志与输出保存在 `artifacts/v1_studio/qa/`：
  `test_log.txt`、`qa_checklist_v1.md`、`qa_result_latest.json`、`l4_template_v1.json`、`validation_matrix_v1.json`（详见 T20 报告与产物清单）。
- 当前真实库事实：真实 L4 计数保持 **0**；L4 模板/导入不写主 DB；硬件 **NOT_RELEASED**。

## 7. 未实现 / 未验证（明确边界）

- **真实 L4 实验**：未执行任何低能量上电、LCR/示波器/温升/效率测量；7 项审批 `PENDING`；`real l4=0`；`calibration_readiness` 仅流程/校验，不校准、不重训、不晋升模型。
- **3-D 验证**：本模块不做 3-D 场/热求解与验证；既有 Maxwell 3-D 仅作为只读历史证据（简化 2via coupon 等，状态/局限以原记录为准；完整变压器/绕组/磁芯/热 3-D 仍为 dry-run/未验证）；PLECS 仅既有部分窗口证据（`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`）；FEMM 仅既有 2-D/AC 研究 coupon，不是生产 AC/3-D 适配器。
- **求解器与物理验证**：QA 不调用/不复算 FEMM/Maxwell/PLECS/AEDT，不重新判定其收敛/精度；独立手算只覆盖 L0 解析量，不验证 3-D 场、CFD 热、绝缘、EMC、寿命或硬件安全。
- **全项目最终验收**：本子代理第一阶段只做 QA 工具与初查；全仓测试/最终集成验收由主控在其他并行任务完成后统一执行（本模块不声称全项目通过）。
- **效率/示波器波形**：在模板中作为附录/派生件列出，当前核心 `l4_measurements` schema 不接受它们为 `L4MeasurementRecord.target_quantity`；原始文件哈希与不确定度要求已在模板中声明，待后续 schema 扩展（需独立评审）。
- **LLC 谐振**：当前只对既有 `analytical.llc` 依赖做独立公式核对；Studio 内尚无 LLC 增益/谐振设计模块暴露该字段。
