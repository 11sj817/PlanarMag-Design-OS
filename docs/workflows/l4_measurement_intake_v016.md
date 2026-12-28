# L4 测量数据导入/校验/对比准备规范（V0.1.6）

> **状态：IMPLEMENTATION_PREPARED / NO_L4_DATA / NOT_RELEASED。**
> 本文档规定 V0.1.6 新增的 L4 低能量测量**导入闸门**（`src/planarmag/experiments/l4_measurements.py`）：严格记录 schema、SI 单位与换算、`k=1` 标准不确定度、原始文件相对路径 + SHA-256 校验、`UNVERIFIED_L4_IMPORT` 状态固定，以及与给定参考模型值的**仅观察**对比。它是 `docs/workflows/l4_validation_plan_v015.md`（§4.1、§4.2、§4.3、§5.2 第 3 项）的技术准备落地，**不表示任何 L4 实验已执行**：截至本规范编写时仓库中真实 L4 实测数据仍为 **0 条**，示例 artifact 明确标注 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`，不是实测数据。所有硬件、样件、模型均保持 `NOT_RELEASED` / 未验证状态；本模块不修改、不覆盖 `MeasurementResult` 或任何 L0–L3 数据/模型。

---

## 1. 目标与边界

1. **不造假地接入未来 L4 数据**：只接受带有完整溯源信息（样件/几何/材料、测量条件、温度、人员、仪器与校准状态、原始文件哈希、测量时间、不确定度预算）的记录；缺项、非 SI 单位、NaN/Inf、负电阻、绝对主机路径、占位/伪造哈希一律拒绝。
2. **不破坏统一协议**：核心 `MeasurementResult`（`src/planarmag/core/models.py`）保持原样；本模块提供扩展记录 `L4MeasurementRecord`，并通过 `to_measurement_result()` 单向转换为 `MeasurementResult`（把 L4 扩展字段放入 `conditions` 字典，原始文件转为 `ArtifactRef(kind, path, sha256, description)`）。
3. **验证状态不可自动提升**：导入记录的 `verification_status` 只能为 `UNVERIFIED_L4_IMPORT`（缺省自动补全）；导入入口拒绝任何 `VERIFIED` / `VALIDATED_INTERNAL` / `VALIDATED_EXTERNAL` / `REVIEWED` 等自声明。独立复核流程不在本模块内，复核前数据包保持未验证。
4. **仅观察对比**：`compare_l4_to_reference()` 只计算有符号相对误差、绝对误差、归一化残差和不确定度带覆盖状态；报告固定声明 `observation_only=True`、`calibration_performed=False`、`model_updated=False`、`hardware_status="NOT_RELEASED"`。不自动校准、不调参、不写回模型、不放行硬件。
5. **只读、不写主数据**：本模块不写数据库、不写 `datasets/`、不改任何既有 artifact；示例文件仅位于 `artifacts/workflows/l4_measurement_intake_example_v016.json`。

---

## 2. 与 v015 计划的衔接与差异

| v015 计划条目 | V0.1.6 实现 |
|---|---|
| §4.1 原始数据不可变与哈希：每次测量一个只读原始包，导入时计算 SHA-256，路径相对化，不写绝对主机路径 | `raw_files[]` 必填、`path` 必须为归档根下的相对路径（禁止盘符、UNC、`file://`、前导 `/`/`\`/`~`、`..`、`<PLACEHOLDER>`）；`sha256` 必须为 64 位小写十六进制且拒绝单字符重复占位；给定 `archive_root` 且文件存在时实算 SHA-256 并比对，不符即拒绝；`size_bytes` 若提供且文件存在也必须一致 |
| §4.2 导入 `MeasurementResult`：字段映射约定 | 扩展记录承载 `target_quantity`、`value_si`、`unit`、`uncertainty`、`temperature_k`、`conditions`、`instrument`、`operator`、`measured_at`、`tier`、`coupon`、`raw_files`；`to_measurement_result()` 生成标准 `MeasurementResult`，`Provenance.source_kind=MEASUREMENT`、`validation_status=UNVALIDATED` |
| §4.2 `uncertainties` 为 k=1 标准不确定度（SI）；覆盖因子写入元数据 | `uncertainty.standard_k1_si` 必填、有限、`≥ 0` 且严格小于 `|value_si|`（相对标准不确定度不得 ≥ 100%）；`coverage_factor`（1–10）、`method`、`budget_id` 必填；`expanded_si` 若给出必须等于 `coverage_factor × standard_k1_si` |
| §4.3 对比统计口径（有符号相对偏差、不确定度带、不调参掩盖） | `compare_l4_to_reference()` 输出 `signed_relative_error`/`signed_relative_error_pct`、`abs_error_si`、`normalized_residual_sigma`、`within_coverage_band`、`coverage_status`；可选 `observation_tolerance_fraction` 仅给出观察标签，并按 v015 J10 前置门槛（`k·u1 ≤ tolerance/3`）在不确定度过大时标 `UNVERIFIED_UNCERTAINTY_EXCEEDS_TOLERANCE_GATE`，从不输出 PASS/FAIL 放行 |
| §5.2 第 3 项：实现并测试导入与校验工具（JSON/schema、SI 与 k=1 规则、SHA-256 强制核对、坏哈希/缺字段/单位错误/越界状态单测） | 已实现并提供 `tests/test_l4_measurements.py`（合成夹具 + 临时目录，不依赖主数据库）；重复导入幂等落库、`GeometrySpec`/`OperatingPoint` 自动关联、独立复核状态流转仍为后续待办（见 §11） |

**与 v015 模板的字段差异（有意收紧）**：v015 §4.2 把 `temperature_k`、`instrument`、`uncertainty` 放在 `conditions` 内；V0.1.6 扩展记录把它们**提升为顶层必填字段**（`conditions` 仅保留测量类型、频率、激励、校准、SOP、湿度、环境温度、重复次数、夹具与备注），以便逐项强校验；`to_measurement_result()` 会再写回 `MeasurementResult.conditions`，与 v015 映射约定兼容。`MeasurementResult` 模型与 JSON Schema 未改动。

---

## 3. 模块 API 一览（`src/planarmag/experiments/l4_measurements.py`）

| 名称 | 作用 |
|---|---|
| `QUANTITY_SPECS` / `QuantitySpec` | 目标量 → SI 单位、可换算工程单位及倍率、允许的测量类型、频率规则（dc/ac/any）、符号规则 |
| `convert_to_si(quantity, value, unit)` | 纯换算辅助函数；未知量/单位、NaN/Inf、布尔值、换算结果为负时抛 `ValueError`（所有支持量的 SI 值均非负） |
| `L4MeasurementRecord`（Pydantic，`extra="forbid"`） | 严格扩展记录；字段校验 + 跨字段校验；`.to_measurement_result()` 转核心协议对象 |
| `validate_l4_record(raw, *, archive_root=None, require_raw_files_present=False, allow_synthetic_example=False, index=0)` | 校验单条记录（内存 dict），返回 `RecordValidation`（`ok`/`errors`/`warnings`/`raw_file_checks`/`record`），不抛异常给调用方 |
| `parse_l4_text(text, *, fmt, ...)` | 严格解析 JSON 或 JSONL 文本（拒绝 `NaN`/`Infinity`/重复键），返回 `IntakeResult` |
| `load_l4_records(path, *, archive_root=None, require_raw_files_present=False, fmt=None)` | 只读加载实测记录文件（单条 JSON、批次 JSON、JSON 数组或 JSONL）；**拒绝任何带合成示例标记的文件** |
| `validate_l4_example_artifact(path, *, archive_root=None)` | 校验明确标注的合成示例 artifact（要求 `artifact_type`、`artifact_status`、`contains_real_measurements=false` 与逐条 `data_class` 标记） |
| `compare_l4_to_reference(records, references, *, observation_tolerance_fraction=None, allow_synthetic_example=False)` | 仅观察对比，返回机器可读报告 dict |
| `ModelReference` | 参考模型值（SI）：`measurement_id`、`model_value_si`、`model_id`、`model_version`、`source`、`target_quantity`、`unit`、`model_uncertainty_k1_si`、`note` |
| `IntakeResult` / `RecordValidation` / `RawFileCheck` | 结果对象；`IntakeResult.records` 仅在批次无 `batch_errors` 时返回全部通过记录，`IntakeResult.summary()` 可 JSON 序列化（不写主机绝对路径） |

常量：`DEFAULT_VERIFICATION_STATUS="UNVERIFIED_L4_IMPORT"`、`TIER_L4="L4_EXPERIMENT"`、`SYNTHETIC_EXAMPLE_MARKER="SYNTHETIC_EXAMPLE_NOT_MEASUREMENT"`、`MEASURED_DATA_CLASS="MEASURED_L4"`、`L4_RECORD_TYPE="L4_MEASUREMENT_RECORD_V016"`、`L4_BATCH_TYPE="L4_MEASUREMENT_BATCH_V016"`、`COMPARISON_REPORT_TYPE="L4_REFERENCE_COMPARISON_OBSERVATION_V016"`、`HARDWARE_STATUS="NOT_RELEASED"`。

---

## 4. 记录字段规范（`schema_version = "0.1.0"`，`record_type = "L4_MEASUREMENT_RECORD_V016"`）

模型 `extra="forbid"`：任何未列出的字段（含拼写错误、把 `temperature_k` 放进 `conditions`）都会被拒绝。所有脚本/测量单位字段均为 SI；工程单位只允许出现在 `reported_value` / `reported_unit` 并配合显式 `unit_conversion`。

### 4.1 顶层字段

| 字段 | 必填 | 规则 |
|---|---|---|
| `schema_version` | 否（默认 `"0.1.0"`） | 必须为 `"0.1.0"` |
| `record_type` | 否（默认） | 必须为 `"L4_MEASUREMENT_RECORD_V016"` |
| `data_class` | 否（默认 `"MEASURED_L4"`） | `"MEASURED_L4"` 或 `"SYNTHETIC_EXAMPLE_NOT_MEASUREMENT"`；实测导入入口拒绝后者 |
| `measurement_id` | **是** | 3–80 字符，`[A-Za-z0-9][A-Za-z0-9._-]*`；批次内唯一（重复即批次错误） |
| `sample_id` | **是** | 同上格式；必须等于 `coupon.sample_id` |
| `coupon` | **是** | 见 §4.3 |
| `target_quantity` | **是** | `r_dc` / `r_ac` / `leakage_inductance` / `temperature_rise` / `magnetizing_inductance` / `thermal_resistance` / `r_ac_over_r_dc` |
| `value_si` | **是** | 有限 JSON 数值（拒绝布尔、字符串、NaN/Inf）；电阻/电感/热阻严格 `> 0`，`temperature_rise ≥ 0`，`r_ac_over_r_dc > 0`（禁止负电阻/零电阻） |
| `unit` | **是** | 必须等于该 `target_quantity` 的 SI 单位（见 §5） |
| `reported_value` / `reported_unit` | 否，但必须成对出现 | 仪器原始读数与单位；`reported_unit` 必须在 §5 允许列表中；必须与 `value_si` 在 1e-9 相对容差内一致（`value_si = reported_value × factor`） |
| `unit_conversion` | 非 SI `reported_unit` 时**必填** | `{from_unit, to_unit, factor, provenance}`；`from_unit == reported_unit`、`to_unit == unit`、`factor` 必须等于 §5 表中倍率、`provenance` 非空且 ≥3 字符 |
| `uncertainty` | **是** | 见 §4.4 |
| `temperature_k` | **是** | 样件温度（K），有限，范围 `173.15–473.15 K`（约 −100…200 °C，低能量台架合理窗口） |
| `conditions` | **是** | 见 §4.5 |
| `measured_at` | **是** | ISO-8601 且必须带时区（`Z` 或 `±HH:MM`），年份 2000–2100，无首尾空白 |
| `operator` | **是** | 非空字符串（可用匿名代号） |
| `instrument` | **是** | 见 §4.6 |
| `tier` | **是** | 必须为 `"L4_EXPERIMENT"`；缺失或其他层级一律拒绝 |
| `raw_files` | **是** | 非空数组，见 §4.7；同一记录内路径不得重复 |
| `verification_status` | 否（默认 `UNVERIFIED_L4_IMPORT`） | 仅允许 `"UNVERIFIED_L4_IMPORT"`；其他任何值（含 `VERIFIED`、`VALIDATED_*`、`REVIEWED`、`UNVALIDATED`、`REJECTED`）拒绝 |
| `provenance` | 否 | `{source_ref（必填非空）, version?, note?}`；省略时 `to_measurement_result()` 使用 `l4-intake:<measurement_id>` 与版本 `l4-intake-v016` |
| `notes` | 否 | 最多 4000 字符；不得含绝对主机路径/`file://` |

**全局字符串扫描**：任意字符串字段（含 `notes`、`operator`、`provenance.source_ref`、`unit_conversion.provenance`、`conditions.notes` 等）出现 Windows 盘符路径（`C:\` / `C:/`）、UNC（`\\server\share`）、`file://` URI、常见 POSIX 主机前缀（`/home/`、`/Users/`、`/mnt/`、`/tmp/`、`/var/`、`/etc/`、`/opt/`、`/root/`、`/srv/`、`/data/` 等）或控制字符，整条记录拒绝。

### 4.2 `target_quantity` 与允许的测量类型/频率

| `target_quantity` | SI `unit` | 允许的 `conditions.measurement_type` | 频率规则 | 符号 |
|---|---|---|---|---|
| `r_dc` | `ohm` | `dc_4wire` | `frequency_hz == 0.0` | 严格 `> 0` |
| `r_ac` | `ohm` | `ac_impedance` | `frequency_hz > 0` | 严格 `> 0` |
| `r_ac_over_r_dc` | `1` | `ac_impedance` | `> 0` | 严格 `> 0` |
| `leakage_inductance` | `H` | `short_circuit_lcr` | `> 0` | 严格 `> 0` |
| `magnetizing_inductance` | `H` | `open_circuit_lcr` | `> 0` | 严格 `> 0` |
| `temperature_rise` | `K` | `temperature_rise` | `≥ 0`（DC 加热写 `0.0`，AC 加热写频率） | `≥ 0` |
| `thermal_resistance` | `K/W` | `thermal_resistance` | `≥ 0` | 严格 `> 0` |

### 4.3 `coupon`（与样件的绑定，必填）

| 字段 | 必填 | 规则 |
|---|---|---|
| `sample_id` | 是 | 必须等于顶层 `sample_id` |
| `coupon_class` | 是 | `A_single_foil` / `B_stack` / `C_via` / `D_transformer` |
| `geometry_id` | 是 | 非空，指向该样件 as-built（或明确标称）的 `GeometrySpec` ID |
| `geometry_basis` | 是 | `as_built` 或 `nominal`；`nominal` 会产生警告（v015 要求模型对比优先 as-built 几何） |
| `material_id` | 是 | 非空，材料规格/批次引用 |
| `material_name` | 是 | 非空，材料牌号/状态说明 |
| `geometry_version` / `material_version` | 否 | 非空字符串（若给出） |

### 4.4 `uncertainty`（必填；标准不确定度 `k=1`，单位与 `value_si` 相同）

| 字段 | 必填 | 规则 |
|---|---|---|
| `standard_k1_si` | 是 | 有限、`≥ 0`；若 `value_si != 0`，必须**严格小于** `|value_si|`（相对标准不确定度 ≥ 100% 视为不合理而拒绝）。填 `0` 可通过但记录警告 `no uncertainty budget recorded`，对比时覆盖状态为 `UNVERIFIED_ZERO_UNCERTAINTY`（v015：缺预算不得把 0 当“已评估”） |
| `coverage_factor` | 是 | 有限，`1.0–10.0`（例如 2.0） |
| `expanded_si` | 否 | 若给出：有限、`≥ 0`、`≥ standard_k1_si`，且必须在 1e-6 相对容差内等于 `coverage_factor × standard_k1_si`；`standard_k1_si=0` 时必须为 0 |
| `method` | 是 | 非空，例如 `"GUM Type A+B"` |
| `budget_id` | 是 | 非空，不确定度预算表 ID |

### 4.5 `conditions`（必填，`extra="forbid"`）

| 字段 | 必填 | 规则 |
|---|---|---|
| `measurement_type` | 是 | 见 §4.2 枚举 |
| `frequency_hz` | 是 | 有限、`≥ 0`；DC 量必须写 `0.0`，AC 量必须 `> 0` |
| `excitation` | 是 | `{kind: current\|voltage, level: >0 有限数值, unit: A_dc\|A_rms\|A_peak\|V_dc\|V_rms\|V_peak, convention: dc\|rms\|peak, reversed: bool 默认 false}`；`unit` 必须等于 `kind` 前缀（`A`/`V`）与 `convention` 的组合（如 `A_rms`）；`frequency_hz == 0` 时 `convention` 必须为 `dc`，`frequency_hz > 0` 时不得为 `dc` |
| `calibration` | 否 | `{open?: bool, short?: bool, load?: bool, reference_check?: str, notes?: str}`；AC/LCR 类型缺失该块、`open/short` 非全 `true`、或 `reference_check` 不是 `pass`/`passed`/`ok` 时产生**警告**（不拒绝） |
| `sop_id` | 否 | 非空字符串（若给出） |
| `humidity_rh` | 否 | 有限，`0–100`（若给出） |
| `ambient_temperature_k` | 否 | 有限，`173.15–473.15 K`（若给出） |
| `repetitions` | 否 | 整数（非布尔），`1–1000` |
| `fixture` | 否 | 非空字符串 |
| `notes` | 否 | 最多 2000 字符 |

`dc_4wire` 测量若 `excitation.reversed` 不为 `true`，产生警告（v015 §3.2 要求正反向换向）。

### 4.6 `instrument` 与 `operator`

| 字段 | 必填 | 规则 |
|---|---|---|
| `instrument.model` | 是 | 非空字符串 |
| `instrument.serial` | 是 | 非空字符串 |
| `instrument.cal_due_utc` | 是 | `YYYY-MM-DD` 合法日期；不得早于 `measured_at` 换算到 UTC 的日期，否则拒绝（校准过期） |
| `instrument.fixture` | 否 | 非空字符串 |
| `operator`（顶层） | 是 | 非空字符串 |

### 4.7 `raw_files`（必填，至少一条）

| 字段 | 必填 | 规则 |
|---|---|---|
| `kind` | 是 | `instrument_csv` / `instrument_export` / `test_log` / `calibration_record` / `thermal_image` / `photo` / `other` |
| `path` | 是 | **归档根 (`archive_root`) 下的相对路径**；禁止绝对路径、盘符、UNC、`file://`、URI、`:`、前导 `/` `\` `~`、`<` `>` / `$` 占位符、`.`/`..`/空段、目录结尾；反斜杠会规范化为 `/`（如 `raw\sub\a.csv` → `raw/sub/a.csv`） |
| `sha256` | 是 | 64 位**小写**十六进制；拒绝单字符重复占位（如全 0/全 f） |
| `size_bytes` | 否 | 非负整数（非布尔）；文件存在时必须与实际字节数一致 |
| `description` | 否 | 最多 500 字符 |

**哈希校验语义**（`archive_root` 为原始包归档根目录，只读访问）：

| 情形 | `RawFileCheck.status` | 结果 |
|---|---|---|
| 未提供 `archive_root` | `ARCHIVE_ROOT_NOT_PROVIDED` | 警告：SHA-256 未验证 |
| 解析后路径逃逸出 `archive_root` | `PATH_ESCAPES_ARCHIVE_ROOT` | **错误（拒绝）** |
| 文件存在且 SHA-256 一致（`size_bytes` 若声明也一致） | `HASH_VERIFIED` | 通过 |
| 文件存在但 SHA-256 不一致 | `HASH_MISMATCH` | **错误（拒绝）**，错误信息列出声明值与实际值 |
| 文件存在但 `size_bytes` 不一致 | `HASH_MISMATCH` / `HASH_VERIFIED` + 附加错误 | **错误（拒绝）** |
| 归档内不存在该文件 | `FILE_ABSENT` | 默认警告；`require_raw_files_present=True` 时 **错误（拒绝）** |
| 目标存在但不是普通文件（目录等） | `NOT_A_FILE` | **错误（拒绝）** |

> 默认不强制文件必须已归档（便于导入前预检），但此时总结中会保留 `FILE_ABSENT` 警告；正式接收数据时应使用 `require_raw_files_present=True` 或确保归档文件就位。

### 4.8 校验结果对象

`validate_l4_record` 返回 `RecordValidation`：`index`、`input_measurement_id`、`record`（schema 解析成功即填充，即使后续哈希/合成标记检查失败）、`errors`、`warnings`、`raw_file_checks`；`ok` 仅当 `record is not None and not errors`。

`load_l4_records` / `parse_l4_text` 返回 `IntakeResult`：`source_name`（仅文件名）、`format`、`artifact_status`、`batch_errors`、`batch_warnings`、`validations`；`records` 仅当无 `batch_errors` 时返回所有 `ok` 的记录；`ok` 要求无批次错误、至少一条记录且每条均通过；`is_synthetic_example` 仅在 `artifact_status == SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` 且全部记录 `data_class` 同为该标记时为真。

---

## 5. SI 单位与显式换算表

`value_si` + `unit` 始终为 SI；`reported_value` + `reported_unit` 可选，用于保留仪器原始读数。若 `reported_unit` 不是 SI，必须提供 `unit_conversion`（含 `provenance` 文本，说明换算依据），且 `value_si` 必须与 `reported_value × factor` 一致。

| `target_quantity` | SI 单位 | 可接受的 `reported_unit` → 倍率 |
|---|---|---|
| `r_dc` / `r_ac` | `ohm` | `ohm` → 1；`mohm` → 1e-3；`uohm` → 1e-6；`kohm` → 1e3 |
| `leakage_inductance` / `magnetizing_inductance` | `H` | `H` → 1；`mH` → 1e-3；`uH` → 1e-6；`nH` → 1e-9 |
| `temperature_rise` | `K` | `K` → 1；`degC` → 1（**仅温升差值**：1 °C 温差 = 1 K 温差，无 273.15 偏移；换算 provenance 必须写明是温差） |
| `thermal_resistance` | `K/W` | `K/W` → 1；`mK/W` → 1e-3 |
| `r_ac_over_r_dc` | `1` | `1` → 1；`%` → 0.01 |

`convert_to_si(quantity, value, unit)` 实现同一张表（返回换算后的 SI 数值；不替代记录中的 provenance 要求）。

---

## 6. 校验规则汇总（硬拒绝 vs 警告）

### 6.1 硬拒绝（`errors` / `batch_errors`，任何一条即 `ok=False`）

- 缺必填字段/必填子字段为空；出现未声明字段（`extra="forbid"`）；JSON/JSONL 语法错误；JSON 文本中出现 `NaN`、`Infinity`、`-Infinity`；**重复 JSON 键**。
- `value_si`、`reported_value`、`uncertainty.*`、`temperature_k`、`frequency_hz`、`excitation.level` 等任意数值非有限、为布尔或字符串；`conditions.repetitions` 非整数。
- `target_quantity` 未知；`unit` 不等于该量的 SI 单位；`reported_unit` 不在允许列表；`reported_value`/`reported_unit` 只给其一；非 SI `reported_unit` 缺 `unit_conversion` 或 `provenance` 为空；`unit_conversion.from_unit`/`to_unit`/`factor` 不匹配；`value_si` 与换算结果不一致。
- 负电阻/零电阻（`r_dc`、`r_ac`、电感、热阻、比值）、负温升、`value_si` 为 NaN/Inf。
- 不确定度：`standard_k1_si < 0`；`standard_k1_si >= |value_si|`；`coverage_factor` 不在 `[1, 10]`；`expanded_si` 与 `coverage_factor × standard_k1_si` 不一致或小于 `standard_k1_si`；缺 `method`/`budget_id`。
- 温度 `temperature_k`（或 `ambient_temperature_k`）超出 `173.15–473.15 K`；`humidity_rh` 超出 `0–100`。
- 测量类型与 `target_quantity` 不匹配；频率与 DC/AC 规则冲突；`excitation.unit` 与 `kind`/`convention` 不一致；零频用 rms/peak 或正频用 dc。
- `coupon.sample_id != sample_id`；`coupon_class`/`geometry_basis` 非法；`geometry_id`/`material_id`/`material_name` 缺失。
- `measured_at` 非法/无时区/首尾空白/年份越界；`instrument.cal_due_utc` 非 `YYYY-MM-DD` 或早于测量日期（校准过期）。
- `tier` 不是 `L4_EXPERIMENT`。
- `verification_status` 任何不是 `UNVERIFIED_L4_IMPORT` 的值（导入不可自声明已验证/已复核）。
- `raw_files` 为空、重复路径、kind 不在白名单、`sha256` 非 64 位小写十六进制或为单字符占位、`size_bytes` 非法；`path` 绝对/占位/含 `..`/含盘符或 URI；任意字符串字段含绝对主机路径、`file://` 或控制字符。
- 文件存在但 SHA-256 或 `size_bytes` 不符；路径逃逸归档根；`require_raw_files_present=True` 时文件缺失；目标不是普通文件。
- 任一记录 `data_class=SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` 或文件任意位置含 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` 标记时走实测导入入口；批次内 `measurement_id` 重复；批次为空；未知 `batch_type`/`artifact_status`。

### 6.2 警告（`warnings`，不阻止导入但保留在结果中）

- `standard_k1_si == 0`：未记录不确定度预算，覆盖状态不可评估（对比时为 `UNVERIFIED_ZERO_UNCERTAINTY`）。
- AC/LCR 测量缺 `calibration` 块；`open`/`short` 未同时为 `true`；`reference_check` 不是 `pass`/`passed`/`ok`。
- `dc_4wire` 且 `excitation.reversed != true`。
- `coupon.geometry_basis == "nominal"`（提示优先 as-built 几何）。
- 原始文件未验证：未提供 `archive_root`（`ARCHIVE_ROOT_NOT_PROVIDED`），或归档内暂缺文件（`FILE_ABSENT`）。

---

## 7. 导入方式与示例

### 7.1 目录布局（归档根）

`archive_root` 指向只读 L4 原始包归档根；记录中的 `raw_files[].path` 相对该根解析，例如：

```text
<L4_ARCHIVE>/
  raw/
    foil_dc.csv
  records/
    l4_records.jsonl
```

命令/代码中 `archive_root` 由调用方传入，**不得**写进记录 JSON。

### 7.2 Python 导入（只读）

```python
from planarmag.experiments.l4_measurements import (
    load_l4_records,
    validate_l4_record,
    compare_l4_to_reference,
)

# 1) 严格加载实测批次（JSONL 或 JSON；合成示例文件会被拒绝）
result = load_l4_records(
    "records/l4_records.jsonl",
    archive_root="<L4_ARCHIVE>",          # 相对路径/占位符仅为本示例；实际传归档根目录
    require_raw_files_present=True,        # 正式接收建议开启
)
print(result.ok, result.error_count, result.warning_count)
for v in result.validations:
    if not v.ok:
        print(v.input_measurement_id, v.errors)

# 2) 单条内存记录校验 + 转核心 MeasurementResult
validation = validate_l4_record(record_dict, archive_root="<L4_ARCHIVE>")
if validation.ok:
    measurement: "MeasurementResult" = validation.record.to_measurement_result()

# 3) 与给定参考模型值做仅观察对比（参考值必须已是 SI）
report = compare_l4_to_reference(
    result,
    {"SYN-EX-L4-RDC-001": {"model_value_si": 0.00070, "model_id": "SYN-REF", "target_quantity": "r_dc", "unit": "ohm"}},
    observation_tolerance_fraction=0.10,   # 可选，仅用于观察标签（仍不输出 PASS/FAIL）
)
assert report["observation_only"] is True
```

### 7.3 JSONL（每行一条记录；空行忽略）

```jsonl
{"schema_version":"0.1.0","record_type":"L4_MEASUREMENT_RECORD_V016","measurement_id":"SYN-EX-L4-RDC-001", ...}
{"schema_version":"0.1.0","record_type":"L4_MEASUREMENT_RECORD_V016","measurement_id":"SYN-EX-L4-RAC-002", ...}
```

### 7.4 JSON 批次容器

```json
{
  "schema_version": "0.1.0",
  "batch_type": "L4_MEASUREMENT_BATCH_V016",
  "records": [ { "...": "L4_MEASUREMENT_RECORD_V016 ..." } ]
}
```

单条 JSON 记录对象或 JSON 数组同样可被 `load_l4_records` 读取。

### 7.5 单条记录示例（`SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`，非实测）

完整 4 条示例见 `artifacts/workflows/l4_measurement_intake_example_v016.json`（位于 `example` 包装中，每个记录 `data_class` 与顶层 `artifact_status` 均为 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`，且 `contains_real_measurements=false`）。实测记录应省略 `data_class`（默认 `MEASURED_L4`）或显式写 `MEASURED_L4`，且不能带示例标记。下面仅展示一条 r_dc 记录的结构：

```json
{
  "schema_version": "0.1.0",
  "record_type": "L4_MEASUREMENT_RECORD_V016",
  "measurement_id": "SYN-EX-L4-RDC-001",
  "sample_id": "SYN-L4-FOIL-5x0.5-001",
  "coupon": {
    "sample_id": "SYN-L4-FOIL-5x0.5-001",
    "coupon_class": "A_single_foil",
    "geometry_id": "SYN-GEOM-FOIL-5x0.5-ASBUILT-001",
    "geometry_version": "synthetic-as-built-001",
    "geometry_basis": "as_built",
    "material_id": "SYN-MAT-CU-C11000-001",
    "material_version": "synthetic-batch-001",
    "material_name": "C11000 copper foil 5x0.5x100 mm (SYNTHETIC EXAMPLE, not a real coupon)"
  },
  "target_quantity": "r_dc",
  "value_si": 0.00069,
  "unit": "ohm",
  "reported_value": 0.69,
  "reported_unit": "mohm",
  "unit_conversion": {
    "from_unit": "mohm",
    "to_unit": "ohm",
    "factor": 0.001,
    "provenance": "SI prefix definition: 1 mohm = 1e-3 ohm (synthetic example)"
  },
  "uncertainty": {
    "standard_k1_si": 8.0e-06,
    "coverage_factor": 2.0,
    "expanded_si": 1.6e-05,
    "method": "GUM Type A+B (synthetic illustrative budget, not an evaluated budget)",
    "budget_id": "SYN-UB-RDC-001"
  },
  "temperature_k": 296.15,
  "conditions": {
    "measurement_type": "dc_4wire",
    "frequency_hz": 0.0,
    "excitation": {"kind": "current", "level": 0.1, "unit": "A_dc", "convention": "dc", "reversed": true},
    "sop_id": "SYN-L4-SOP-DC-001",
    "humidity_rh": 45.0,
    "repetitions": 5,
    "fixture": "SYN-4WIRE-FIXTURE-A"
  },
  "measured_at": "2026-01-15T09:30:00Z",
  "operator": "SYN-OPERATOR-A (fictional, not a real person)",
  "instrument": {"model": "SYNTHETIC-NANOVOLTMETER-MODEL", "serial": "SYN-SN-0001", "cal_due_utc": "2027-06-30"},
  "tier": "L4_EXPERIMENT",
  "raw_files": [
    {
      "kind": "instrument_csv",
      "path": "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT/raw/foil_dc_4wire_sweep.csv",
      "sha256": "761a3d46eee326a1617275e8857cc5bc75acffa5632bb522c99d5bff94386570",
      "size_bytes": 1234,
      "description": "Placeholder SHA-256 of a synthetic label string; no such raw file exists."
    }
  ],
  "verification_status": "UNVERIFIED_L4_IMPORT",
  "provenance": {"source_ref": "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT/README", "version": "l4-intake-v016-example"}
}
```

> 上例是**合成示例**（哈希是占位标签字符串的 SHA-256，对应的文件不存在，数值/仪器/人员均为虚构），不能复制后当作实测记录使用；真实记录必须给出实际归档文件的相对路径与实算 SHA-256。

---

## 8. 与参考模型值的观察性对比

`compare_l4_to_reference(records, references, *, observation_tolerance_fraction=None, allow_synthetic_example=False)`

- `records`：`IntakeResult`（只比较通过记录；`invalid_records_excluded` 统计被排除的无效记录数，`source_intake_ok` 记录原批次状态）或 `L4MeasurementRecord` 序列。
- `references` 支持三种形式，数值必须为 **SI**（非 SI 单位、NaN/Inf、未知键、重复 `measurement_id` 均抛 `ValueError`）：
  - `{measurement_id: 0.0007}`；
  - `{measurement_id: {"model_value_si": 0.0007, "model_id": "...", "model_version": "...", "source": "...", "target_quantity": "r_dc", "unit": "ohm", "model_uncertainty_k1_si": null, "note": "..."}}`；
  - `[ModelReference(...), ...]` 或参考 dict 列表。
- 仅包含合成示例记录时默认抛 `ValueError`；`allow_synthetic_example=True` 仅用于演示，合成行的 `coverage_status`/`tolerance_status`/`evidence_status` 强制为 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`，`not_measurement_evidence=true`。

**逐行计算**（`meas = value_si`，`model = model_value_si`）：

- 有符号误差：`signed_error_si = model − meas`；`abs_error_si = |model − meas|`；
- 有符号相对误差：`signed_relative_error = (model − meas) / meas`，`signed_relative_error_pct = 100 × signed_relative_error`（`meas == 0` 时为 `null`）；
- 归一化残差：`normalized_residual_sigma = (model − meas) / standard_k1_si`（`standard_k1_si == 0` 时为 `null`）；
- 覆盖带：`coverage_band_si = coverage_factor × standard_k1_si`（如 k=2 时为扩展不确定度）；
- `within_coverage_band = |model − meas| ≤ coverage_band_si`（`standard_k1_si == 0` 时为 `null`）。

**`coverage_status`**：

| 值 | 含义 |
|---|---|
| `WITHIN_UNCERTAINTY_BAND` | 模型值落在记录声明的覆盖带内 |
| `OUTSIDE_UNCERTAINTY_BAND` | 超出覆盖带 |
| `UNVERIFIED_ZERO_UNCERTAINTY` | `standard_k1_si == 0`，不确定度未评估，不给出覆盖判断 |
| `NO_REFERENCE` | 该 `measurement_id` 没有提供参考值（列入 `missing_reference_ids`） |
| `NOT_EVALUATED_REFERENCE_MISMATCH` | 参考值声明的 `target_quantity`/`unit` 与记录不一致 |
| `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` | 合成示例行（仅演示，非证据） |

**可选 `observation_tolerance_fraction`**（如 `0.10` 表示 10%）：仅产生观察标签，按 v015 J10 前置门槛，使用记录声明的覆盖带 `coverage_factor × standard_k1_si` 与 `tolerance/3` 比较：

| `tolerance_status` | 含义 |
|---|---|
| `WITHIN_TOLERANCE_OBSERVATION` | 覆盖带 `≤ tolerance/3` 且 `|相对误差| ≤ tolerance` |
| `OUTSIDE_TOLERANCE_OBSERVATION` | 覆盖带 `≤ tolerance/3` 且 `|相对误差| > tolerance` |
| `UNVERIFIED_UNCERTAINTY_EXCEEDS_TOLERANCE_GATE` | 覆盖带 `> tolerance/3`：不满足不确定度前置门槛，不能据此判定一致性 |
| `UNVERIFIED_ZERO_UNCERTAINTY` | 不确定度为 0，无法评估门槛 |
| `NOT_EVALUATED` / `NOT_EVALUATED_REFERENCE_MISMATCH` / `NOT_EVALUATED_ZERO_MEASURED_VALUE` | 无参考值、参考值不匹配或 `meas == 0` |
| `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` | 合成示例行（仅演示） |

报告顶层固定字段：`observation_only=true`、`calibration_performed=false`、`model_updated=false`、`model_status_changed=false`、`hardware_status="NOT_RELEASED"`、`verification_status_effect="NONE_RECORDS_REMAIN_UNVERIFIED_L4_IMPORT"`；行内保留 `verification_status="UNVERIFIED_L4_IMPORT"`、`data_class`、`not_measurement_evidence`、`model_id`/`model_version`/`model_source`。**任何状态字符串都不含 PASS/FAIL**，本报告不改变模型状态、不触发校准、不写回任何对象。

---

## 9. 示例 artifact

- 路径：`artifacts/workflows/l4_measurement_intake_example_v016.json`（< 50 KB，当前约 15 KB；不写入 `databases/`、`datasets/` 或任何主数据）。
- 顶层明确标注：`artifact_type="L4_MEASUREMENT_INTAKE_EXAMPLE_V016"`、`artifact_status="SYNTHETIC_EXAMPLE_NOT_MEASUREMENT"`、`contains_real_measurements=false`、`notice` 含 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` 声明。
- 含 4 条 `data_class="SYNTHETIC_EXAMPLE_NOT_MEASUREMENT"` 的合成记录，覆盖 `r_dc`、`r_ac`、`leakage_inductance`、`temperature_rise`，演示：SI 顶层值 + 工程单位原始读数 + `unit_conversion` provenance（`mohm→ohm`、`uH→H`、`degC 温差→K`）、`k=1` 标准不确定度与 `k=2` 扩展值、DC 四线换向、AC/LCR 校准块、仪器校准有效期、相对原始路径与占位哈希。
- 含 `example_reference_values`（4 条，`model_id="SYNTHETIC_REFERENCE_NOT_A_MODEL_OUTPUT"`，仅为演示对比输出，不是 PM-DOS 模型结果）。
- **实测入口拒绝**该文件：`load_l4_records(EXAMPLE_PATH)` 返回 `ok=False`、`records=[]`，`batch_errors` 含 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` 拒绝信息；只有 `validate_l4_example_artifact(EXAMPLE_PATH)` 接受它并确认 `is_synthetic_example=True`。对其记录做对比必须显式 `allow_synthetic_example=True`，且所有行标记为 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` / `not_measurement_evidence=true`。
- 示例中的原始文件哈希是合成标签字符串的 SHA-256 占位，对应文件不存在；校验时会出现 `ARCHIVE_ROOT_NOT_PROVIDED` 警告（无归档根）。

---

## 10. 禁止事项

1. **禁止伪造/篡改 L4 数据**：不得编造测量值、仪器输出、校准记录、人员、原始文件或哈希；不得用合成示例（含本仓 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` artifact）冒充实测数据，不得将其放入 `databases/`、`datasets/`、训练/校准集或报告 L4 证据。
2. **禁止手工改写原始包**：原始文件只读；单位/温度换算与坏点剔除必须另存派生文件并记录规则与操作者；发现数据问题新增备注/记录，不覆盖原件。
3. **禁止在记录中写入绝对主机路径**（`C:\...`、`/home/...`、UNC、`file://`）；原始文件使用归档根下的相对路径；仓库只保留紧凑 JSON/MD/CSV 与哈希清单（遵循 `docs/workflows/artifact_retention.md`）。
4. **禁止绕过导入闸门**：不得直接把 `verification_status` 写成 `VERIFIED`/`VALIDATED_*`，不得跳过 `raw_files`/SHA-256/`tier=L4_EXPERIMENT`/`k=1` 不确定度校验，不得把工程单位数值直接冒充 `value_si`。
5. **禁止把观察性对比当作校准或放行**：`compare_l4_to_reference` 的输出不是验收结论、不是模型验证通过、不是硬件放行；不得据此自动调参、写回模型、改 `models`/`databases` 或宣称 `RELEASED_RESEARCH`/可制造/可加电。所有物理硬件保持 `NOT_RELEASED`。
6. **禁止把本模块当作完整 L4 闭环**：模型校准/留出验证、模型版本更新与回滚、独立复核状态流转、原始包只读权限审计、数据库落库与幂等去重均未实现，须另行设计并保持协议兼容。
7. **禁止混层**：`tier` 必须为 `L4_EXPERIMENT`；不得把 L4 记录改标签为 L0–L3 或反之；不得把 2-D FEMM、Dowell、Maxwell 结果写成 L4。
8. **禁止在未获工程/安全批准前开展任何制板、采购、加电或实验**（见 v015 §5）。

---

## 11. 测试、验证与限制

- 测试：`python -m unittest tests.test_l4_measurements -v`（`tests/test_l4_measurements.py`）。全部使用内存合成 dict 与临时目录原始文件夹具；**不依赖主数据库、不写项目数据目录、不访问网络/求解器**。覆盖：必填字段/子字段缺失、`tier` 非 L4、非 SI/非法单位与显式换算 provenance、NaN/Inf（内存与 JSON 文本）、负/零电阻与负温升、不确定度大小/扩展一致/覆盖因子/零不确定度警告、温度/湿度/条件频率/激励约定、校准过期与格式、`coupon` 绑定、`measured_at` 时区、`verification_status` 自声明拒绝、SHA-256 格式/占位/篡改/缺失/大小不符、绝对路径与占位路径/自由文本主机路径、JSON/JSONL 批处理与重复 ID、示例 artifact 校验与其被实测入口拒绝、对比计算（有符号相对误差、带内/带外、零不确定度、无参考、参考不匹配、容差门槛）与固定观察标志。
- 局限（当前版本有意如此）：
  - 仅做导入校验与观察对比，**不写入任何数据库**，不做导入幂等落库、撤销/替换记录、`GeometrySpec`/`OperatingPoint` 引用存在性检查（当前仅做 ID 字符串与 `coupon.sample_id == sample_id` 一致性检查）。
  - 默认不要求原始文件必须存在于 `archive_root`（缺失仅警告）；正式数据接收应显式 `require_raw_files_present=True`。
  - 对比使用记录自身声明的 `coverage_factor × standard_k1_si` 作为覆盖带，未并入模型自身数值不确定度（可通过 `ModelReference.model_uncertainty_k1_si` 记录但不参与覆盖计算），也未实现 v015 §4.4 的完整误差归因、Markdown 报告、多样件/多频率统计与独立复核签署。
  - 示例 artifact 中的哈希为合成占位（无对应文件）；任何真实 L4 数据到来前，本模块仅通过合成测试证明软件行为，仓库真实 L4 数据仍为 0 条。
  - 可选的 `observation_tolerance_fraction` 仅用于观察标签，不构成验收判据冻结，也不替代 v015 §4.6 的工程审查。

---

## 12. 相关文件

- `src/planarmag/experiments/l4_measurements.py` — V0.1.6 L4 记录模型、校验、加载与观察性对比实现。
- `tests/test_l4_measurements.py` — 合成/临时夹具单测（不依赖主数据库）。
- `artifacts/workflows/l4_measurement_intake_example_v016.json` — 明确标注 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` 的示例 artifact。
- `docs/workflows/l4_validation_plan_v015.md` — L4 低能量实验验证与校准计划（PLAN_ONLY）。
- `src/planarmag/core/models.py` — `MeasurementResult`、`ArtifactRef`、`Provenance`、`EvidenceTier`（未修改）。
- `docs/interfaces/data_protocol.md`、`docs/workflows/artifact_retention.md`、`AGENTS.md`。
