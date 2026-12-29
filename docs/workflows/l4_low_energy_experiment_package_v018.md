# 低能量 L4 实验就绪包（V0.1.8）——样件、测试矩阵、原始记录与 strict 导入操作手册

> **状态：READINESS_PACKAGE / TEMPLATE_NOT_MEASUREMENT / NOT_EXECUTED / NOT_RELEASED。**
> 本文档与配套模板（`artifacts/workflows/l4_package_template_v018.json`、`artifacts/workflows/l4_package_template_v018.csv`）是**可直接交给实验者执行前的准备包**，不是测试报告，不是实测数据，也不构成加电、采购、制板、焊接、外协测试或硬件放行授权。**任何加电前必须取得用户/项目负责人书面授权、独立工程评审与实验室 EHS 批准（见 §2、§10）；在此之前 `energization_authorized=false`。**
> 截至本包编写时，仓库与主数据库中的**真实 L4 实测数据仍为 0 条**；所有样件、夹具、设计与制造状态均为 **NOT_RELEASED**。本轮未进行任何加电、实验、仪器读数、制板或求解器调用，未修改主数据库、v003、旧 artifacts 或任何 L0–L3 证据。模板中的数值仅为**建议安全上限/计划测试点/计划重复次数**，不包含任何伪造测量数值。

---

## 1. 目标、交付物与硬边界

### 1.1 交付物

| 文件 | 作用 |
|---|---|
| `docs/workflows/l4_low_energy_experiment_package_v018.md`（本文档） | 样件/夹具/仪器、测试矩阵、分步操作、停止条件、原始数据字段与哈希、接受/拒绝标准、strict 导入流程、审批清单 |
| `artifacts/workflows/l4_package_template_v018.json` | 空白/占位实验包模板：状态 `TEMPLATE_NOT_MEASUREMENT`，含审批表、建议安全包络、样件登记、15 行测试矩阵、仪器清单、原始包字段、仅占位的 `l4_record_template` 与 strict 导入约定 |
| `artifacts/workflows/l4_package_template_v018.csv` | 可选槽位跟踪表：每行对应一个计划槽位，结果列全空，`slot_status=TEMPLATE_NOT_MEASUREMENT` |
| `scripts/validate_l4_package_v018.py` | 纯离线、只读校验器：模板/CSV 结构校验，以及实测记录的 strict 模式只读预检（`--records` + `--archive-root`） |
| `tests/test_l4_package_template_v018.py` | 只读/离线单测：模板无伪造测量数值/状态标签/字段齐全/无绝对主机路径/与 `l4_measurements` strict 字段兼容的合成空模板检查（仅临时目录内存夹具，不写项目数据或数据库） |

### 1.2 与既有文档的关系

- `docs/workflows/l4_validation_plan_v015.md`：定义 L4 目的、样件建议、测量方法、不确定度、判据 J1–J10 与审批项。本包把其中“可执行部分”落成操作步骤和记录模板。
- `docs/workflows/l4_measurement_intake_v016.md`：定义 `src/planarmag/experiments/l4_measurements.py` 的记录 schema、SI 单位、`k=1` 不确定度、相对路径 + SHA-256 与仅观察对比。本包只调用其入口，不修改该模块与旧规范。
- `docs/reviews/analytical_modules_audit_v017.md`（L4 P2-3 / P3-5）：指出默认预检模式不构成正式接收、合成记录可能被转成核心对象、参考值边缘行为与单位白名单偏严。本包据此强制使用 **strict 模式**（`strict=True` + 显式 `archive_root` + `require_raw_files_present=True` + 检查 `formal_acceptance`），且不把模板/合成示例当作实测记录。
- `docs/workflows/l4_measurement_hardening_v018.md`：V0.1.8 `l4_measurements` 加固规范（preflight 与 strict 的区分、`formal_acceptance`/`acceptance_status`、`require_formal_acceptance`、合成记录隔离与单位白名单扩展）。本包的 strict 导入步骤与该规范一致，但本包不修改该模块。

### 1.3 硬边界与非目标

1. **不授权、不执行**：本包不发起采购、打样、制板、焊接、加电或外协测试；这些均需单独审批。
2. **仅低电压、低能量台架**：不覆盖工频/直流耐压（hipot）、局部放电、绝缘电阻、安规爬电/电气间隙、800 V 母线、16.5 kW 级、大电流/额定满载长时温升、EMC、热失控、浪涌、长期可靠性或量产一致性。
3. **不伪造、不改写**：禁止编造测量值、仪器输出、校准记录、原始文件或哈希；原始文件只读，修正/换算另存派生文件并记录规则与操作者；不得覆盖或美化既有 L0–L3 证据、模型 v001–v003 与历史 artifacts。
4. **不放行**：即使未来 L4 数据全部通过观察性对比，也只表示在声明样件/条件/不确定度下与参考模型一致，**不改变**硬件 `NOT_RELEASED`、制造未放行与模型发布状态。
5. **模板/示例不是数据**：`TEMPLATE_NOT_MEASUREMENT`、`SYNTHETIC_EXAMPLE`、`SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` 标记的材料一律不得写入 `databases/`、`datasets/`、训练/校准集或作为 L4 证据。

---

## 2. 审批门与安全边界（加电前闸门）

### 2.1 必须完成的批准（对应模板 `approval_checklist`，全部初始 `PENDING`）

| `approval_id` | 需取得的批准 | 批准角色 | 证据（归档引用） | 初始状态 |
|---|---|---|---|---|
| `user_or_project_lead_written_authorization` | 用户/项目负责人书面授权 L4 低能量阶段、样件范围、预算上限与时间窗口；确认本包是计划而非放行 | 用户 / 项目负责人 | 签署授权引用与日期 | `PENDING` |
| `independent_engineering_review` | 独立工程评审样件/测试板/变压器/夹具设计、叠层、材料、公差、端子定义与随行记录 | 独立合格工程师（非测试执行者） | 评审记录引用与日期 | `PENDING` |
| `test_plan_and_criteria_freeze` | 冻结测试矩阵、数据约简规则、J1–J10 判据、不确定度门槛、校准/留出划分与停止条件（**看到结果前**） | 工程评审组 | 冻结计划版本与批准引用 | `PENDING` |
| `lab_ehs_approval` | 实验室/EHS 批准低能量包络（电压/电流/功率/储能）、限流/熔断/急停、加热设备、消防防烫、PPE、操作者资质、禁止无人值守与异常停止流程 | 实验室安全 / EHS 负责人 | EHS 批准引用与日期 | `PENDING` |
| `data_management_approval` | 批准只读原始归档位置、访问权限、SHA-256 清单流程、不可变/派生规则与独立复核人 | 数据负责人 / 项目负责人 | 归档策略引用与责任人 | `PENDING` |
| `procurement_or_fab_approval_if_needed` | 任何采购、打样、制板、焊接、外协测试须另行批准；本包不授权任何一项 | 用户 / 项目负责人 | 采购/制板批准引用或 `NOT_APPLICABLE` | `PENDING` |
| `model_or_code_change_approval_if_needed` | 任何 L4 导入、对比、校准或模型变更按仓库评审/测试/版本规则执行；冻结模型、历史 artifacts 与 v003 只读 | 仓库维护者 / 复核人 | 变更评审引用或 `NOT_APPLICABLE` | `PENDING` |

> 7 项全部签署并归档、且测试计划冻结后，方可进入 §5 的分步操作；未全部完成前不得加电、不得导入任何“实测”记录。

### 2.2 建议安全包络（**待 EHS 批准，非批准值**；对应模板 `safety_envelope_proposed`）

| 项目 | 建议上限/要求 | 说明 |
|---|---|---|
| 直流开路电压 | ≤ 30 V DC | 任何情况下不得超过 60 V DC 无纹波安全低电压限值，以实验室/EHS 规定为准 |
| 交流 RMS 开路电压 | ≤ 25 V AC RMS | 仅限 SELV/限能交流源 |
| 连续功率 | ≤ 5 W | 超过须重新安全审查 |
| 峰值功率/时长 | ≤ 10 W，持续时间受限（建议 ≤ 10 s） | 由 EHS 在批准时冻结 |
| 表面停止温度 | 70 °C（建议） | 与温升停止阈值取更严者；以 EHS 批准值为准 |
| 温升停止阈值 | 40 K（建议） | 达到即停止加热并冷却 |
| `R(T)` 测量自发热 | ΔT < 0.5 K | 热态/冷态电阻测试时忽略自发热 |
| 保护 | 可调限流 + 快速过流跳闸；熔断器或电子断路器；急停/主断电；绝缘垫与护罩 | 每次测试前检查急停与保护设定 |
| 值守 | 禁止无人值守；操作者经电气安全培训 | 按实验室 SOP 记录开/关机检查 |
| 环境 | 台面温度 15–30 °C、湿度受控并记录；测试区无易燃物 | 记录环境日志 |
| 加热设备（可选） | 恒温箱/加热台须有独立超温切断与防烫标识，经 EHS 批准后使用 | 仅 `TM-C-DC-HOT` 及温升项 |
| 明确不在范围 | 高压耐压、局部放电、绝缘电阻（高压） | 需有资质安规实验室另行执行 |

**禁止**：带电插拔、湿手操作、擅自更改限流/限压设定、未获批样件加电、未做外观/短路检查前加电、无人值守、在密闭/易燃环境加热、超包络运行。任何超限或新增设备/样件须重新安全审查。

---

## 3. 样件、夹具与仪器

### 3.1 样件类别与登记（对应模板 `sample_registration_template`）

所有样件唯一 `sample_id`；登记字段：`sample_id`、`coupon_class`、`geometry_basis`（`as_built` 优先；`nominal` 仅作标注）、`geometry_id`/`geometry_version`、`material_id`/`material_version`/`material_name`（牌号、状态、批次/供应方）、标称几何、**实测几何**（宽度至少 3 点、厚度至少 5 点千分尺记录、长度/间隙/孔径/孔铜/板厚/线宽按类别记录）、表面处理/粗糙度、量具型号/序列号/校准到期、登记 UTC 时间、外观检查、端子通断/无短路检查。**不得用标称尺寸替代实测值**；模型对比必须同时报告“标称几何预测”与“as-built 几何重算预测”。

| 类别 | 建议样件（待工程审查冻结，不触发制造） | 关键实测/公差（目标，待评审） | 对照模型 |
|---|---|---|---|
| A 单箔 Kelvin | 5/10/20×0.5 mm（L≈100 mm + 60 mm 对照），无镀层 C11000/TU1 级铜箔 | 宽度 ±0.1 mm；厚度 ±5%；长度 ±0.2 mm；取样点位置 ±0.2 mm；表面状态记录 | L0 `R_dc`；M1/M2 FEMM 2-D AC；M6 同截面参考 |
| B 叠层 | B2：2×20×5×0.5 mm、0.2 mm 间隙、反向电流；B4：4×100×10×0.35/0.5 mm、串联同向（主）或交错（可选） | 间隙 ±0.02 mm；B2 平行度 ≤0.05 mm；B4 对齐 ≤0.5 mm；非导电夹具；回流导体 ≥50 mm 或建模复现 | B2：M5 Maxwell 3-D、M3、M6；B4：仅 M3/L1 趋势（**无已验证 4 层 3-D 模型**） |
| C via 板 | 2 层或 4 层 FR4 类试验板，板厚 1.60±0.10 mm，35 µm 铜；目标成品孔径 0.30 mm、孔铜 25 µm；2via、2×2、3×3、单孔 Kelvin、菊花链 | 板厚 ±0.10 mm；孔径 ±0.05 mm；孔位 ±0.05 mm；孔铜 ±20%；用**板外陪片**切片/经批准 NDT 测孔径与孔铜，绝不在测试前破坏唯一被测样件 | DC：L0 + M8 FEMM 2-D DC（固定 0 V 上界与耦合 `Rb` 分开）；100 kHz AC：M7 Maxwell 3-D 2via（`UNVERIFIED_LIVE`） |
| D 平面变压器 | 小型低压样件（SELV ≤30 V 级、约 5–10 W 级），磁芯材料/叠层/匝数由工程评审冻结并逐件记录 | 线宽 ±0.1 mm 或 ±10%；铜厚 ±10%；气隙垫片 ±0.02 mm；逐件 `R_dc` | 仅 L0 基线与 M3 趋势；**无已验证变压器 AC 损耗/漏损/热模型** |

### 3.2 夹具要求

- **四线 DC 夹具**：force 与 sense 物理分离；sense 细引线焊/点焊在 force 内侧 ≥20 mm 处并固定，沿低磁通路径贴附/双绞；同一金属、低热电势焊料；夹持压力/接触可重复；记录取点位置、引线走向与环路。
- **4TP AC 夹具**：四端子对同轴/屏蔽低阻夹具，最小化电流—电压环路面积；每频点、每夹具配置做 OPEN/SHORT（必要时 LOAD）补偿并记录残差；用 1–10 mΩ 级经标定低阻参考件做系统核对并记录偏差（不得事后“修正”原始数据）。注意夹具残感：10 nH 在 100 kHz 为 6.3 mΩ、1 MHz 为 63 mΩ，极易淹没 mΩ 级信号。
- **叠层夹具**：尼龙/PEEK 等非导电定位与压紧；层间垫片实测；记录错位/翘曲与回流路径。
- **via 冷/热夹具**：陪片测孔径/孔铜；热态用恒温箱/加热台，热电偶贴在阵列旁；记录露点/湿度与板面温度。
- **变压器夹具**：每绕组首尾独立四线焊盘；漏感测试副边用**低阻短接排**直接跨接端子（不用长鳄鱼夹线），记录短接排编号与残余；“零电感”基线先测。
- **热测试夹具**：≥2 个测温点（热源近旁 + 参考/环境）；热像仪记录发射率、距离、环境反射温度；必要时对铜表面做经批准的哑光处理并记录其散热影响。

### 3.3 仪器与校准清单（对应模板 `instrument_fixture_checklist`，全部初始 `PENDING`）

| 编号 | 类别 | 最低要求 | 须记录证据 |
|---|---|---|---|
| IF-01 | 四线 DC | 纳伏表/高精度 DMM（µV 级分辨、低热电势引线）+ 带限流/合规可调的电流源或源表；支持换向；force/sense 分离 | 型号、序列号、校准到期、证书/状态引用、夹具 ID、量程/分辨 |
| IF-02 | 4TP AC | LCR 表/阻抗分析仪覆盖至少 100 kHz–1 MHz，可测 mΩ 级串联 `R_s`/`X_s`，配 4TP 夹具与每频点 OPEN/SHORT（LOAD 可选）补偿 | 型号、序列号、校准到期、证书引用、夹具 ID、补偿记录、电平范围 |
| IF-03 | 校准参考件 | 经标定的低阻参考件（1–10 mΩ 级分流器/参考电阻）与已知电感参考件；同夹具核对并记录偏差 | 参考件编号、校准证书、到期、实测偏差、夹具 ID |
| IF-04 | 温度测量 | 已标定 PT100/PT1000 或热电偶采集（≥2 通道：热点 + 环境）+ 红外热像仪；记录发射率设置与热电偶—热像交叉差 | 型号、序列号、校准到期、证书引用、发射率、交叉差 |
| IF-05 | 低能量源与保护 | SELV/限能 DC/AC 源，可调限流与快速跳闸；熔断器或电子断路器；急停/主断电；绝缘垫与护罩；禁止无人值守 | 源型号/序列号、限流设定、熔断/断路器额定、急停检查记录 |
| IF-06 | 温箱/加热台（可选） | 独立超温切断与防烫保护；仅在 EHS 批准后使用；记录设定值、表面温度与湿度/露点 | 型号、序列号、校准到期、超温切断设定、EHS 批准引用 |
| IF-07 | 几何计量 | 千分尺（厚度 ≥5 点）+ 卡尺/影像仪；via 陪片切片或经批准 NDT；**不得在测试前破坏唯一电学样件** | 量具型号/序列号/校准到期、陪片引用、as-built 几何引用 |
| IF-08 | 数据采集与归档 | 只读原始归档、UTC 时间、SHA-256 工具、不可变原始文件、测试日志与校准索引；记录只用归档相对路径 | 归档根别名、哈希工具版本、只读策略引用、复核人指派 |
| IF-09 | 环境与人员 | 经培训操作者与 EHS 交底；台面环境日志（15–30 °C、湿度）；清除易燃物；每次测试前检查急停 | 培训引用、EHS 交底引用、环境日志引用、急停检查引用 |

**校准最低要求**：每台仪器记录型号、序列号、校准到期日（`cal_due_utc` **不得早于**测量 UTC 日期，否则 `l4_measurements` 直接拒绝）；校准证书/状态截图或索引存入归档 `calibration/`；4TP 每个频点与夹具配置保留 OPEN/SHORT（/LOAD）补偿记录与低阻参考件核对记录。

---

## 4. 测试矩阵、环境边界与不确定度

### 4.1 测试矩阵（与模板 `test_matrix` 的 15 行一致，全部为计划条件 `PLANNED_CONDITION`）

| 矩阵 ID | 类别 | 目标量 | 测量类型 | 频率计划 | 温度计划 | 计划重复 | 参考/对照模型 | 判据 | 优先级 |
|---|---|---|---|---|---|---|---|---|---|
| `TM-A-DC` | A | `r_dc` | `dc_4wire` | 0 Hz（DC） | 23±2 °C；可选 60 °C 仅 EHS 批准 | 5 | L0 as-built `R_dc`；L2 仅归一后参考 | J1 | core |
| `TM-A-AC-LOW` | A | `r_ac` | `ac_impedance` | 100 kHz、400 kHz | 23±2 °C | 3 | M1/M2 FEMM 2-D AC；M6 | J3、J4 | core |
| `TM-A-AC-1M` | A | `r_ac` | `ac_impedance` | 1 MHz | 23±2 °C | 3 | FOIL 1 MHz FEMM 2-D 研究 coupon | J5 | exploratory |
| `TM-A-RATIO` | A | `r_ac_over_r_dc` | `ac_impedance` | 100 kHz、400 kHz、1 MHz（派生） | 与配对 DC/AC 同温 | 3 | M1/M2 比值；M3 参考 | J3、J4、J5 | core |
| `TM-B-DC` | B | `r_dc` | `dc_4wire` | 0 Hz（DC） | 23±2 °C | 5 | L0 as-built | J2 | core |
| `TM-B-AC-2L` | B | `r_ac` | `ac_impedance` | 100 kHz、400 kHz | 23±2 °C | 3 | M5 Maxwell 3-D 双箔；M3；M6 | J6 | core |
| `TM-B-AC-4L` | B | `r_ac` | `ac_impedance` | 100 kHz、400 kHz | 23±2 °C | 3 | 仅 M3/L1 趋势（L3 4 层待补） | J6 | exploratory |
| `TM-C-DC-COLD` | C | `r_dc` | `dc_4wire` | 0 Hz（DC） | 23±2 °C（冷态） | 5 | L0 孔壁+条带；M8 FEMM 2-D DC | J2 | core |
| `TM-C-DC-HOT` | C | `r_dc` | `dc_4wire` | 0 Hz（DC） | 60 °C 标称；85/100 °C 可选仅 EHS 批准 | 3 | 同上（按报告温度） | J2 | optional |
| `TM-C-AC-100K` | C | `r_ac` | `ac_impedance` | 100 kHz | 23±2 °C | 3 | M7 2via 100 kHz（`UNVERIFIED_LIVE`） | J7 | exploratory |
| `TM-D-DC` | D | `r_dc` | `dc_4wire` | 0 Hz（DC） | 23±2 °C | 5 | L0 as-built 几何估算 | J2 | core |
| `TM-D-LM` | D | `magnetizing_inductance` | `open_circuit_lcr` | 10 kHz（1/100 kHz 趋势可选） | 23±2 °C | 3 | L0 `L_m = AL·N²`（实测 AL/气隙） | J8 说明 | core |
| `TM-D-LLEAK` | D | `leakage_inductance` | `short_circuit_lcr` | 100 kHz、400 kHz（10 kHz 可选） | 23±2 °C | 3 | 无已验证模型；仅 L4 基线 | J8（重复性 3–5%） | core |
| `TM-D-THERM` | D | `temperature_rise` | `temperature_rise` | DC 加热或获批低功率 AC 加热 | 环境 23±2 °C；停止阈值前 | 3 | 无已验证热模型；仅 L4 基线 | J9 | exploratory |
| `TM-D-RTH` | D | `thermal_resistance` | `thermal_resistance` | 同 `TM-D-THERM` 加热运行 | 同 `TM-D-THERM` | 3 | 仅 L0 热合理性 | J9 | exploratory |

**覆盖检查**：4 类样件（A/B/C/D）、7 个 `l4_measurements` 目标量（`r_dc`、`r_ac`、`r_ac_over_r_dc`、`leakage_inductance`、`magnetizing_inductance`、`temperature_rise`、`thermal_resistance`）、DC 0 Hz 与 10 kHz/100 kHz/400 kHz/1 MHz 频率点均在矩阵中；未列入矩阵的探索性频率归入单独探索记录，不事后扩展判据。

### 4.2 重复性、Gage 与环境边界

- **重复次数**：DC 每条件同接线重复 ≥5 次（建议 5–10 次），拆装夹具重复 ≥3 次；AC 每频点重复 ≥3 次、重新夹持 ≥2 次；漏感重新短接/夹持 ≥3 次。
- **Gage R&R 预门槛**：每测量项在正式模型对比前完成至少 3 次装夹 × 3 次读数（或等效）的重复性/再现性检查，记录重复性标准差与 `U(k=2)`；不满足 J10 时只能作为探索性 `UNVERIFIED` 数据。
- **温度**：记录样件温度（目标 ±0.5 °C，至少 ±1 °C）与环境温度/湿度；测量前静置热平衡；换向平均、零电流偏置；记录前后漂移；换算到 20 °C 仅作派生量，原始温度读数永久保留。
- **环境**：室温 15–30 °C，环境温度稳定 ±1 °C；加热/降温往返各一轮检查迟滞；稳态判据：连续 5–10 min 温度变化 <0.5 K（或 <0.1 K/min）；记录达到稳态时间与散热边界（自然对流/夹具/环境）。
- **AC 线性**：小信号下至少两档电平核对 `R_ac` 不随电平显著变化；记录 `V_ac`/`I_ac` 电平与恒流/恒压模式。
- **激励约定**：FEMM/Maxwell 用峰值相量（`R_ac = 2·P/I_peak²`），LCR 给串联等效 `R_s`（RMS 下 `P = I_rms² R_s`）；导入前必须核对 `P = I²R` 一致性并在 `conditions` 写明约定。`R_ac = R_s`。

### 4.3 计划不确定度目标（**模板假设，非实测**；执行前须由预测试/Gage 复核）

| 测量项 | 计划目标 `U(k=2)`（待验证） | 主要控制手段 |
|---|---|---|
| A 类箔 `R_dc` | ≤ 2–3% | 换向 + 零偏置、纳伏表/低热电势、≥5 点测厚、±0.5 °C |
| A/B 类 `R_ac`、`R_ac/R_dc` | 100–400 kHz ≤ 5%；1 MHz ≤ 8–10% | 4TP、每频点补偿、低阻参考件、固定取样、多次拆装 |
| C 类 via DC（冷/热） | ≤ 5–10% | 陪片孔铜、单孔+链式+阵列互证、四线、温箱稳态 |
| C 类 via `R_ac` @100 kHz | ≤ 10–15%（探索性） | 4TP、夹具最小化、OPEN/SHORT + 参考件 |
| B 类叠层 `R_ac` | 100–400 kHz ≤ 10–15% | 实测垫片、非导电定位、回流远离、3-D 复现夹具 |
| D 类 `L_leak` | ≤ 3–5% | 低阻短接排、零电感基线、≥3 次重夹、固定频率/电平 |
| D 类 `L_m` | ≤ 5–10% | 实测气隙/AL、同夹具重复、注明小信号条件 |
| 温升 / `R_th` | ±10–15% 或 ±2–3 K（取较大者，探索性） | 热电偶+热像交叉、稳态判据、多次重复、记录边界 |

**记录约定**：`L4MeasurementRecord.uncertainty.standard_k1_si` 存**标准不确定度（k=1，SI）**；`coverage_factor`（建议 2.0）、`expanded_si`（若给出必须等于 `coverage_factor × standard_k1_si`）、`method` 与 `budget_id` 必填。缺预算不得填 0 冒充已评估（填 0 会产生警告且无法进入覆盖判定）。**J10 前置门槛**：`U(k=2) = k·u1 ≤ 判据容差/3`；不满足时对比结论只能是 `UNVERIFIED`，不得判 PASS/FAIL。

---

## 5. 分步操作流程（**仅在 §2 全部批准、EHS 在场/同意后执行**）

> 以下每一步产出的原始文件立即写入只读原始归档，**不得覆盖或手改**；所有时间戳用 UTC（ISO-8601 带时区）。

### 步骤 0：班前与加电前检查（Pre-energization）

1. 核对 `approval_checklist` 7 项均已签署并在有效期内；确认测试计划/判据已冻结（审批证据归档）。
2. 检查台面环境（15–30 °C、无易燃物、通风/照明/绝缘垫/护罩）；启动环境日志（`environment/`）。
3. 检查急停/主断电、限流设定、熔断器/电子断路器；确认仪器校准在有效期内（`cal_due_utc ≥ 测试日期`）。
4. 断电状态下用 DMM 检查样件端子通断与端子间无异常低阻/短路；记录外观检查；填写测试日志并签署 `pre_energization_checklist_signed=true`。
5. 核对 `sample_id` 与随行登记；准备本次 `measurement_id`（每个“样件 × 目标量 × 条件”唯一）与原始 CSV/导出目录。

### 步骤 1：样件登记与几何实测

- 拍照并登记外观、批次/材料证明、表面处理；按 §3.1 测 as-built 几何（千分尺/卡尺/影像仪；via 用陪片切片或批准 NDT）；在 `GeometrySpec` 中建立/引用对应 `geometry_id` 与 `geometry_version`。
- 检查收货记录：`visual_inspection`、`terminal_continuity_and_no_short` 填 `PASS/FAIL/PENDING`；异常样件隔离、不测试。

### 步骤 2：DC 四线法 `R_dc`（`TM-A-DC`、`TM-B-DC`、`TM-C-DC-COLD`、`TM-D-DC`）

1. 接线：电流源接 force 端（限流设为批准值），纳伏表/高精度 DMM 接独立 sense 端；sense 双绞并贴合同电位路径，固定位置。
2. 先用小电流（如 10–100 mA）检查接触、噪声与热电势；再在批准包络内选择使 sense 电压远高于噪声/热电势且自发热可忽略的工作电流（按铜电阻率理论估算，20×0.5×100 mm 铜箔 `R_dc` 仅约 0.172 mΩ 量级，1 A 下仅百 µV，需纳伏表与换向平均；此处为 L0 量级说明，不是实测值）。
3. **换向与零偏置**：正反向电流各测一组，记录 `+I/+V`、`−I/−V` 与零电流偏置 `V0`；按预注册规则取换向平均（注意极性符号与 `V0` 扣除）。
4. 等待热平衡后读数；同接线重复 ≥5 次、拆装夹具 ≥3 次；记录样件温度、环境温度、湿度、时长。
5. 原始记录写入 `raw/<package_id>/<measurement_id>__dc_4wire.csv`，列见 §7.3；导出后不得修改。
6. 派生：`R_dc`、`rho_eff = R_dc·w·t/L`（用 as-built 尺寸）、20 °C 换算值（保留原始温度）；C 类分别报告总 coupon 与单孔/链式电阻。

### 步骤 3：AC 4TP 阻抗 `R_ac` 与 `R_ac/R_dc`（`TM-A-AC-LOW`、`TM-A-AC-1M`、`TM-A-RATIO`）

1. 按夹具说明连接 4TP；在每个待测频率与夹具配置下执行 OPEN/SHORT（必要时 LOAD）补偿并保存补偿状态与残差。
2. 用低阻参考件同夹具核对，记录偏差（作为系统核对与不确定度输入，不改原始值）。
3. 在批准包络内设置小信号电平，至少两档核对线性；记录 `V_ac`/`I_ac` 电平与恒流/恒压模式。
4. 在 100 kHz、400 kHz、1 MHz 逐点测量（每频点重复 ≥3 次，重新夹持 ≥2 次）：记录 `R_s`、`X_s`、`|Z|`、相位 `θ`、`L_eq = X_s/(2πf)`（仅诊断）、温度、湿度；`R_ac = R_s`，`R_ac/R_dc` 用**同温度**的配对 DC 值。
5. 原始记录写入 `raw/<package_id>/<measurement_id>__ac_4tp.csv`；1 MHz 若重复性未达标只作探索性记录，不设硬性验收。
6. 可选一次取样点位置/换侧敏感性测试并记入误差预算。

### 步骤 4：叠层 B2/B4（`TM-B-AC-2L`、`TM-B-AC-4L`、`TM-B-DC`）

- 按 §3.2 叠层夹具与非导电定位销装配；实测每层间隙与对齐；B2 采用反向电流（一进一出）；B4 主配置串联同向，可选交错配置；回流导体远离叠层（≥50 mm 或建模复现）。
- 重复步骤 2（`R_dc`）与步骤 3（`R_ac` 100 kHz/400 kHz）；B4 仅作趋势与 L1 对比，**无 4 层 3-D 模型前不得声称验证变压器模型**；B2 对比 M5 时必须同时保留 20% 与 15% 两个阈值的说明。

### 步骤 5：via 测试板冷/热态（`TM-C-DC-COLD`、`TM-C-DC-HOT`、`TM-C-AC-100K`）

1. 由陪片测得孔径与孔铜实测分布并与板厚、铜厚一并登记 as-built 几何；确认馈入/焊盘几何与模型（如 M7 同端馈入）一致或已在模型中复现。
2. **冷态**：受控室温（23±2 °C）按步骤 2 测 2via、2×2、3×3、单孔 Kelvin 与菊花链 `R_dc`；分开报告总条带+孔与单孔贡献。
3. **热态（可选）**：仅在 EHS 批准温箱/加热台后执行；设定 60 °C（85/100 °C 仅在材料/焊料/治具限制与 EHS 批准下），稳定后以**小电流**测 `R_dc(T)`，自发热 ΔT<0.5 K；热电偶贴于孔阵旁；升温/降温往返测一轮检查迟滞；记录炉温、板面实际温度、湿度/露点。外加热表面防烫、隔热、独立超温切断；禁止带电插拔。
4. **AC 100 kHz（探索性）**：按步骤 3 测 2via `R_ac`；mΩ 级信号须先证明夹具重复性；记录 `P = I_rms² R_s` 一致性；更高频率另行评估。
5. 原始记录写入 `dc_4wire` / `ac_4tp` CSV 与测试日志。

### 步骤 6：平面变压器 `R_dc`、`L_m`、`L_leak`（`TM-D-DC`、`TM-D-LM`、`TM-D-LLEAK`）

1. 逐绕组按步骤 2 测 `R_dc`（四线板边焊盘）。
2. **`L_m`（励磁电感）**：副边开路，主边低频小信号（10 kHz，0.1–1 V rms，`V_dc=0`）测串联 `L_s`/`R_s`（可加 1 kHz/100 kHz 趋势），记录频率依赖性；注明小信号线性与不发生饱和；记录气隙/AL 实测值。
3. **`L_leak`（漏感）**：副边用低阻短接排直接跨接绕组端子；先做“零电感”短路基线；主边测 100 kHz（与 400 kHz，10 kHz 可选）的 `L_s` 与 `R_s`；重新短接/夹持 ≥3 次；记录频率、AC 电平、短接排编号与残余、主边归算约定。若短路接触电阻显著影响 `R_s`，`R_s(short)` 仅作诊断，不纳入 AC 电阻验收。
4. 不把空气芯叠层 `L_eq` 当漏感；当前无已验证变压器漏感/AC 损耗模型，首轮只建立 L4 基线（重复性目标 3–5%）。
5. 原始记录写入 `lcr_short_open.csv`；同时记录开路/短路条件与补偿状态。

### 步骤 7：低功率温升 / 热阻（`TM-D-THERM`、`TM-D-RTH`，探索性）

1. 优先在 D 类（或经批准的 C 类）上开展；DC 注入仅产生铜损，或低电压限流正弦 AC（100–200 kHz 内按批准值），输入功率不得超过批准连续限值（建议 ≤5 W）。
2. 热电偶/PT100 至少 2 点（热源近旁 + 环境/参考），导热胶/耐温胶带可靠固定并做热接触检查；热像仪记录发射率、镜头/距离、反射温度；铜表面低发射率须按批准方法处理（哑光黑涂层/胶带）并记录，热像与热电偶交叉核对并记录差值。
3. 连续 5–10 min 内温度变化 <0.5 K（或 <0.1 K/min）视为稳态并记录达到稳态时间；记录功率、电流、电压（含相位如有）、环境温度/湿度；升功率/降功率各一轮检查迟滞。
4. 派生 `ΔT = T_surface − T_ambient`（K）、`R_th = ΔT/P`（K/W，注明散热边界）；同步做 `R_dc(T)` 记录（若适用）。
5. 原始记录写入 `thermal.csv` 与热像原始文件；达到任一停止条件立即断电（见 §6）。

### 步骤 8：断电、封存与哈希

1. 按实验室 SOP 断电、复位保护、确认样件冷却；记录测试结束时间、异常/停止事件与样件状态。
2. 将全部原始导出（仪器 CSV/ASCII、校准证书/状态、夹具/接线/样件照片、热像原始图与导出表、环境日志、测试日志）写入 `raw/<package_id>/` 等归档目录，**保持只读**。
3. 对每个原始文件计算小写 64 位 SHA-256 与字节数，写入包清单（相对路径 + `kind` + `size_bytes` + `sha256` + `description` + `captured_at_utc`）。
4. 完成测试日志（字段见 §7.4）并归档；**未完成哈希与日志封存的包不得进入导入**。

---

## 6. 停止条件与异常处理（对应模板 `stop_conditions`）

出现以下任一情况**立即停止并通过急停/主断电切断电源**，在测试日志记录事件、时间、读数与处置，样件隔离标识、不复用：

1. 冒烟、异味、变色、异常噪声、火花或可见电弧。
2. 电流失控、电压异常跌落、熔断器/电子断路器跳闸。
3. 实测或热像温度达到 EHS 批准的停止表面温度或温升阈值（建议 70 °C 表面或 40 K 温升，以批准计划更严者为准）。
4. 电阻变化与铜温度系数预期明显不符、读数不稳定或运行中突变。
5. 引线松动、连接器发热、绝缘/夹具损坏或急停可用性丧失。
6. 操作者或 EHS 对安全/环境/样件完整性有任何疑虑。

异常样件未经工程/EHS 复核不得重新加电；异常与停止原因不得隐藏或从数据集中静默删除（作为记录备注/新增记录保留）。

---

## 7. 原始数据保存、字段与哈希

### 7.1 归档布局与路径规则

```text
<L4_ARCHIVE>/
  raw/<package_id>/            # 仪器导出 CSV/ASCII、热像原始文件
  records/                     # 实测记录 JSON/JSONL（仅真实测量）
  calibration/                 # 校准证书/状态、OPEN/SHORT 补偿、参考件核对
  environment/                 # 环境日志 CSV/JSON
  thermal/                     # 热像导出表与截图
  logs/                        # 测试日志 JSON、包清单
  photos/                      # 样件/夹具/接线照片
```

- `archive_root` 由调用方在命令/代码中传入，**不得写进记录 JSON**；记录中的 `raw_files[].path` 必须是归档根下相对 POSIX 路径（禁止盘符、UNC、文件 URI、前导 `/`/`\`/`~`、`:`、`..`、`.`、空段、`<placeholder>`、`$`、目录结尾）。
- 任何字符串字段（含 `notes`）不得含绝对主机路径、文件 URI（file URI）或控制字符；仓库只保留紧凑 JSON/MD/CSV 与哈希清单（遵循 `docs/workflows/artifact_retention.md`）。

### 7.2 不可变与派生文件

- 原始文件**写一次/只读**；任何单位换算、温度换算、坏点标记、重复平均必须另存派生文件，写明规则、操作者、时间与输入文件哈希；原始数值永久保留。
- 原始包一旦封存，哈希写入记录的 `raw_files`；后续发现问题新增备注/记录指向原 `measurement_id` 与原哈希，不修改原件。

### 7.3 原始 CSV 模板列（全量定义见模板 JSON `raw_package_template.raw_csv_templates`）

| 模板 | 必需列（摘要） | 关键约定 |
|---|---|---|
| `dc_4wire` | `timestamp_utc, measurement_id, sample_id, step_index, polarity, current_set_a, current_measured_a, voltage_measured_v, zero_offset_v, sample_temperature_c, ambient_temperature_c, humidity_rh, duration_s, operator, instrument_id, fixture_id, notes` | `polarity` 取 `forward`/`reverse`/`zero_offset`；每步一行；保留原始表读数与零偏置 |
| `ac_4tp` | `timestamp_utc, measurement_id, sample_id, step_index, frequency_hz, excitation_mode, level_set, level_unit, level_measured, r_s_ohm, x_s_ohm, z_mag_ohm, phase_deg, l_eq_h, compensation_state, fixture_id, sample_temperature_c, ambient_temperature_c, humidity_rh, operator, notes` | 每频点每重复一行；记录补偿状态与电平；`r_s_ohm` 为串联等效 `R_ac` |
| `lcr_short_open` | `timestamp_utc, measurement_id, sample_id, step_index, test_type, frequency_hz, ac_level_v_rms, dc_bias_v, l_s_h, r_s_ohm, q_factor, short_bar_id, sample_temperature_c, fixture_id, operator, notes` | `test_type` 区分 `open_circuit_lcr` / `short_circuit_lcr`；记录短接排编号与基线 |
| `thermal` | `timestamp_utc, measurement_id, sample_id, step_index, elapsed_s, t_hot_c, t_ref_c, t_ambient_c, t_thermal_image_c, emissivity_setting, power_w, current_a, voltage_v, heating_mode, steady_state_flag, operator, notes` | 时间序列；`steady_state_flag` 标明稳态窗口；热像与热电偶并列 |
| `environment_log` | `timestamp_utc, room_temperature_c, relative_humidity_rh, dew_point_c, bench_id, notes` | 每个测试时段记录至少起/止两条 |

### 7.4 JSON 字段（测试日志与包封面）

- **测试日志**（`logs/<package_id>__test_log.json`）：`package_id, measurement_id, sample_id, start_utc, end_utc, operator, independent_reviewer, instrument_ids, fixture_ids, calibration_status, continuity_short_check, anomaly_events[], stop_triggered(bool), stop_reason, raw_file_list[], pre_energization_checklist_signed(bool)`。
- **包封面**（对应模板 `package_cover_template`）：`package_id, sop_id, package_version, test_date_utc, operator, independent_reviewer, lab_and_bench_id, archive_root_alias, package_manifest_ref, environment_log_ref, calibration_records_ref, test_log_ref, pre_energization_checklist_signed, notes`。
- **文件清单**：每个原始文件一条 `{relative_path, kind, size_bytes, sha256, description, captured_at_utc}`；`kind` 取值与导入一致：`instrument_csv` / `instrument_export` / `test_log` / `calibration_record` / `thermal_image` / `photo` / `other`。
- **校准记录**：仪器校准证书/状态、夹具 OPEN/SHORT/LOAD 补偿记录、低阻与电感参考件核对记录。**环境记录**：`timestamp_utc, room_temperature_c, relative_humidity_rh, dew_point_c, bench_id, notes`。

### 7.5 哈希规则

SHA-256 对**原始文件精确字节**计算，小写 64 位十六进制；拒绝全 0/全 f 等单字符重复占位。封存时计算一次并写入清单；导入时重新实算并比对，同时核对 `size_bytes`；任一不符即硬拒绝。归档根外的路径或逃逸路径直接拒绝。

### 7.6 原始数据到 `L4MeasurementRecord` 的约简规则

- **一条记录 = 一个 `sample_id` × 一个 `target_quantity` × 一个测量条件**（DC，或某一 AC 频率与温度）；`conditions.repetitions` 记录有效重复次数；该条件下的全部原始文件（含配对 DC/AC、日志、校准）放入 `raw_files`。
- `value_si` 为预注册约简规则下的结果（如换向平均后的重复均值），原始 CSV 保留每一步读数；约简脚本/规则与操作者写入派生文件；**看到数据后不得更改约简或剔除规则**（异常剔除须记录原因并保留原始行）。
- `reported_value` / `reported_unit` 可保留仪器原始读数；非 SI 时必须有匹配的 `unit_conversion`（`from_unit`、`to_unit`、`factor` 与 `l4_measurements.QUANTITY_SPECS` 表一致，`provenance` 非空）。当前白名单：`r_dc`/`r_ac`: `ohm/mohm/uohm/kohm`；电感: `H/mH/uH/nH`；`r_ac_over_r_dc`: `1/%`；`temperature_rise`: `K/mK/degC/degF`（温差语义，`degF` 因子 5/9）；`thermal_resistance`: `K/W/mK/W/degC/W`。大小写敏感（如 `OHM` 被拒）；绝对值温度 `degF` 不可用于 `temperature_rise`。
- `temperature_k` 为样件绝对温度（K，173.15–473.15 K 窗口）；`ambient_temperature_k` 为环境绝对温度（K）；`humidity_rh` 为 0–100。

---

## 8. 接受 / 拒绝标准（计划，待工程评审冻结）

### 8.1 数据/包级硬拒绝（对应模板 `acceptance_rejection_criteria.data_validity_reject_if`）

出现任一项即拒绝该记录/数据包（不得进入对比或报告为 L4 证据）：

1. `raw_files` 缺失、在 strict 模式下归档内不存在、路径逃逸、`size_bytes` 或 SHA-256 不符。
2. 仪器校准过期（`cal_due_utc` 早于 `measured_at` 的 UTC 日期）或校准状态未知。
3. AC/LCR 记录缺 OPEN+SHORT 补偿或 `reference_check` 非 `pass`（导入层为警告，但验收包层面拒绝，除非独立复核书面豁免并说明理由）。
4. `dc_4wire` 无正反向换向/零电流偏置记录（导入层警告，验收层拒绝）。
5. `value_si` 非 SI、非 SI 单位缺 `unit_conversion` provenance、`standard_k1_si ≥ |value_si|` 或缺少 `budget_id`。
6. 含 `TEMPLATE_NOT_MEASUREMENT` 或合成标记、占位符未替换、NaN/Inf、重复 JSON 键或非有限数。
7. `raw_files.path` 或自由文本含绝对主机路径、UNC、文件 URI 或占位符。
8. `verification_status` 自声明 `VERIFIED`/`VALIDATED`/`REVIEWED` 等（导入只接受 `UNVERIFIED_L4_IMPORT`）。

### 8.2 strict 导入闸门要求（软件层）

- 必须 `strict=True` + 显式 `archive_root` + `require_raw_files_present=True`；只有 `result.formal_acceptance is True`（且 `acceptance_status == "STRICT_INTAKE_ACCEPTED_RAW_HASH_VERIFIED"`）才算通过软件层原始文件闸门；每条 `raw_file_checks[*].status == "HASH_VERIFIED"`。
- 默认 `preflight` 模式（不传 `strict=True`）即使 `ok=True` 也**不是**正式接收，不得用于落库、校准或验收结论。
- 导入后仍须逐条审阅 `warnings`：`standard_k1_si == 0`、AC/LCR 校准缺失或未 `pass`、`dc_4wire` 未换向、`geometry_basis == "nominal"`、原始文件未验证——任一有效性相关警告须由复核人给出处置并记录。
- **通过 strict 软件闸门仅代表原始文件与 schema 合格**：记录仍是 `UNVERIFIED_L4_IMPORT`，不代表模型正确或硬件放行。

### 8.3 测量系统门槛与模型一致性判定（观察性，计划判据）

1. **J10 前置门槛**：`U_meas(k=2) ≤ 判据容差/3` 且 Gage 重复性达标；不满足 → 结论只能是 `UNVERIFIED`（数据保留，仅探索性）。
2. **一致性规则**：满足门槛时，若 `|model − meas| ≤ max(判据容差, U_meas)` → 记为“在建议判据内一致（观察性）”；若满足门槛但超差 → 记为 `FAILED`，如实记录，不调参掩盖、不把未解释残差吸收为“校准因子”。
3. 建议判据（`docs/workflows/l4_validation_plan_v015.md` §4.6，**计划目标，当前 L4=0 无一达成**）：J1 A 类 `R_dc` ±5%（`U(k=2)≤1.5%`）；J2 via/变压器 `R_dc` ±10%（`U≤3%`）；J3 A 类 100 kHz ±10%（`U≤3%`）；J4 A 类 400 kHz ±15%（`U≤5%`）；J5 1 MHz ±15–20%（探索性）；J6 叠层 ±15%（100–400 kHz，B4 无 L3 前仅趋势）；J7 2via 100 kHz ±15%（探索性）；J8 `L_leak` ±10–15%（当前仅基线，重复性 3–5%）；J9 温升/`R_th` ±20% 或 ±5 K（取较大者，探索性）；J10 测量系统准入。
4. **任何判定都不输出硬件放行/PASS-FAIL 发布结论**；`compare_l4_to_reference` 只给 `WITHIN_TOLERANCE_OBSERVATION` / `OUTSIDE_TOLERANCE_OBSERVATION` / `UNVERIFIED_*` 等观察标签。

---

## 9. 导入到 `l4_measurements` strict 模式的流程

> 以当前工作树的 V0.1.8 硬化入口为准：`load_l4_records(..., strict=True)`、`require_formal_acceptance()`、`IntakeResult.formal_acceptance` / `acceptance_status`（同时保留 `require_raw_files_present=True`）。**本包脚本与文档只读调用该模块，不修改、不写库。**

### 步骤 0：门禁核对

- 确认 §2 审批全部签署、测试计划冻结、数据为**真实测量**。禁止把模板 JSON、v016 合成示例、单测夹具或任何 `SYNTHETIC_*` 标记材料送入实测导入路径。
- 注意：本包模板 `artifacts/workflows/l4_package_template_v018.json` 的状态是 `TEMPLATE_NOT_MEASUREMENT`，`load_l4_records()` 会拒绝它；`l4_measurement_intake_example_v016.json` 只能由 `validate_l4_example_artifact()` 作为示例校验，实测入口同样拒绝。

### 步骤 1：封存原始包并生成清单

- 按 §7 完成归档、只读设置、SHA-256/字节数清单、校准/环境/测试日志封存。
- 每个待导入文件路径相对 `archive_root`，例如 `raw/L4-PKG-001/L4-MEAS-001__dc_4wire.csv`（此处为格式示意，非真实文件）。

### 步骤 2：逐条填写记录（JSONL 推荐）

- 复制模板 `l4_record_template` 的结构（字段集与 `L4MeasurementRecord` 一致，`extra="forbid"`），将**所有** `<...>` 占位符替换为实际值；删除任何 `TEMPLATE_NOT_MEASUREMENT` 字样。
- 固定规则：`schema_version="0.1.0"`、`record_type="L4_MEASUREMENT_RECORD_V016"`、`tier="L4_EXPERIMENT"`、`verification_status="UNVERIFIED_L4_IMPORT"`；真实数据 `data_class` 省略或 `MEASURED_L4`。
- 必填字段：`measurement_id`（批内唯一）、`sample_id`、`coupon`（`sample_id` 必须等于顶层、`coupon_class`、`geometry_id`、`geometry_basis`、`material_id`、`material_name`）、`target_quantity`、`value_si`、`unit`、`uncertainty`（`standard_k1_si`、`coverage_factor`、`expanded_si`、`method`、`budget_id`）、`temperature_k`、`conditions`（`measurement_type`、`frequency_hz`、`excitation`；`calibration` 对 AC/LCR 必须 `open=true`、`short=true`、`reference_check="pass"`；`dc_4wire` 必须 `excitation.reversed=true`）、`measured_at`（带时区 ISO-8601）、`operator`、`instrument`（`model`、`serial`、`cal_due_utc`）、`raw_files`（非空、路径唯一、相对归档根、真实 SHA-256 与大小）、`provenance`。
- `conditions.frequency_hz` 必须是 `0.0`（DC 量）或 `> 0`（AC 量）；`excitation.unit` 与 `kind`/`convention` 匹配（如 `A_dc`/`A_rms`/`A_peak`/`V_rms`…），零频用 `dc`、正频不得用 `dc`。各目标量允许的 `measurement_type`/单位/符号见模板 `record_quantity_rules`（与 `QUANTITY_SPECS` 同步校验）。

### 步骤 3：离线只读校验（先模板、再记录）

```powershell
# 1) 模板/CSV 离线校验（不涉真实数据；退出码 0 表示模板结构合格）
python scripts/validate_l4_package_v018.py --summary-only

# 2) 实测记录 strict 只读预检：archive_root 指向只读归档根（由调用方传入，不写入记录）
python scripts/validate_l4_package_v018.py --records records/l4_records.jsonl --archive-root <L4_ARCHIVE> --summary-only
```

- 记录模式调用 `load_l4_records(..., archive_root=..., require_raw_files_present=True, strict=True)`，要求 `formal_acceptance=True` 且全部原始文件 `HASH_VERIFIED`；若文件含 `TEMPLATE_NOT_MEASUREMENT` 或 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` 标记直接拒绝；输出不含绝对主机路径；退出码 0 仅表示软件层 strict 闸门通过。

### 步骤 4：Python strict 加载与正式接收守卫

```python
from planarmag.experiments.l4_measurements import (
    compare_l4_to_reference,
    load_l4_records,
    require_formal_acceptance,
)

result = load_l4_records(
    "records/l4_records.jsonl",
    archive_root="<L4_ARCHIVE>",            # 实际传只读归档根目录；示例中为别名
    require_raw_files_present=True,
    strict=True,
)
require_formal_acceptance(result)            # 非 strict / 缺归档根 / 文件缺失 / 哈希不符 / 合成标记 → ValueError
assert result.formal_acceptance is True
assert result.acceptance_status == "STRICT_INTAKE_ACCEPTED_RAW_HASH_VERIFIED"
for record in result.formally_accepted_records:
    assert record.verification_status == "UNVERIFIED_L4_IMPORT"
    assert record.tier == "L4_EXPERIMENT"
```

- 该调用只读（不写数据库、不写 `datasets/`、不改模型/artifacts）；`formally_accepted_records` 仅在 strict 正式接收通过时返回记录。真实落库/校准是**另行设计并审批**的流程，本模块不提供自动落库。
- 若批次被拒：按 `errors` 修复原始包/记录（如补哈希、纠正单位/条件），保留原失败记录与修订记录，不手改原始文件；失败批次不得“降级”为 preflight 继续使用。

### 步骤 5：仅观察对比（不校准、不放行）

```python
report = compare_l4_to_reference(
    result,
    references_si,                          # SI 参考值；由同几何/同温度/同频率的参考模型重算得到
    observation_tolerance_fraction=0.10,    # 可选；仅用于观察标签并执行 J10 门槛
)
assert report["observation_only"] is True
assert report["calibration_performed"] is False
assert report["model_updated"] is False
assert report["model_status_changed"] is False
assert report["hardware_status"] == "NOT_RELEASED"
assert report["verification_status_effect"] == "NONE_RECORDS_REMAIN_UNVERIFIED_L4_IMPORT"
```

- 报告固定声明观察性；超容差时如实给出 `OUTSIDE_TOLERANCE_OBSERVATION`，不输出 PASS/FAIL 放行；不自动调参、不写回模型、不改变任何记录状态。
- 参考值必须为 SI；模型对比要求同几何（优先 as-built）、同温度、同频率、同激励约定（峰值/RMS）。2-D FEMM 只能与 `R_ac/R_dc` 或 `ρ_eff`/单位长度量对比，不能把 2-D 数学深度电阻直接当有限长实物绝对电阻。

### 步骤 6：独立复核与状态

- 独立复核人（未参与测量与仿真）核对原始哈希、as-built 几何输入、单位/激励约定、温度记录、不确定度预算、校准记录、约简规则与代码版本，形成签署的复核记录。
- 导入记录**保持 `UNVERIFIED_L4_IMPORT`**；状态提升属于模块之外的独立复核流程（本包不实现、不声称已完成）。无论结论如何，所有样件与设计保持 `NOT_RELEASED`。

---

## 10. 审批清单签署表（打印/归档用；全部签署前禁止加电）

| 批准项 | 角色 | 证据引用 | 日期 | 签署 | 状态 |
|---|---|---|---|---|---|
| 用户/项目负责人书面授权 | 用户 / 项目负责人 | | | | `PENDING` |
| 独立工程评审（样件/夹具/叠层/端子） | 独立工程师 | | | | `PENDING` |
| 测试矩阵/约简规则/判据冻结 | 工程评审组 | | | | `PENDING` |
| 实验室/EHS 审批（低能量包络、限流/急停、加热、PPE、值守） | EHS 负责人 | | | | `PENDING` |
| 数据管理批准（只读归档、哈希、复核人） | 数据负责人 | | | | `PENDING` |
| 采购/制板/外协（如适用） | 用户 / 项目负责人 | | | | `PENDING` |
| 模型/代码变更（如适用） | 仓库维护者 | | | | `PENDING` |

---

## 11. 当前限制与真实 L4 状态

- **真实 L4 = 0**：主数据库只读核查（`mode=ro`）显示 `samples` 共 82 条：`L1_DOWELL 24`、`L2_FEMM_2D 58`，**L3=0、L4=0**；无 measurements 表。`artifacts/workflows/l4_measurement_intake_example_v016.json` 为合成示例（4 条显式 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`），不是实测数据。
- **未执行**：本轮未加电、未接仪器、未制板、未进行任何真实实验；所有“结果”仅为计划/占位/离线软件校验。
- **软件校验的边界**：模板校验与单测只证明模板字段、状态标签、无伪造数值、无绝对主机路径以及“用模板字段结构填充的合成临时夹具可通过 strict 校验”；不证明任何硬件安全、模型准确或实验可行。测试夹具只在临时目录内存中构造、用后清理，不写入 `databases/`、`datasets/` 或项目原始归档。
- **已知限制**：L4 导入/对比模块不自动落库、不执行校准、不提升验证状态；`to_measurement_result()` 不证明 strict 归档校验；独立复核、模型版本化与回滚不在本包范围。模板中的安全上限、公差、判据与不确定度目标均为待评审冻结的建议值。
- **硬件/制造状态**：`NOT_RELEASED`；本文档不构成任何可制造、绝缘合格、热合格或可安全加电的声明。

---

## 12. 相关文件与离线验证

- `docs/workflows/l4_validation_plan_v015.md` — L4 实验验证与校准计划（PLAN_ONLY）。
- `docs/workflows/l4_measurement_intake_v016.md` — L4 测量导入/校验/对比规范（V0.1.6）。
- `docs/workflows/l4_measurement_hardening_v018.md` — L4 导入加固（V0.1.8）：strict/预检模式、正式接收守卫与合成记录边界。
- `docs/reviews/analytical_modules_audit_v017.md` — L4 模块审计（P2-3/P3-5）。
- `src/planarmag/experiments/l4_measurements.py` — `L4MeasurementRecord`、strict 导入、`compare_l4_to_reference`（本包未修改）。
- `artifacts/workflows/l4_package_template_v018.json` / `.csv` — 本包空白模板。
- `scripts/validate_l4_package_v018.py` — 本包离线只读校验器。
- `tests/test_l4_package_template_v018.py` — 本包离线只读测试。

```powershell
# 模板 + CSV 离线校验
python scripts/validate_l4_package_v018.py --summary-only

# 本包单元测试（只读/离线，使用临时目录合成夹具，自动清理）
python -B -m unittest tests.test_l4_package_template_v018 -v
```

> 再次声明：本包是**未执行**的就绪包；任何加电或实测须先取得用户/工程/EHS 批准；硬件与制造保持 `NOT_RELEASED`；真实 L4 仍为 0 条。
