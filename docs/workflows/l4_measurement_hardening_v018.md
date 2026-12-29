# L4 测量导入加固：严格/预检模式与合成记录边界（V0.1.8）

> **状态：IMPLEMENTATION_HARDENED_V018 / NO_L4_DATA / NOT_RELEASED。**
> 本文档记录对 `src/planarmag/experiments/l4_measurements.py` 的 V0.1.8 加固：把审计 `docs/reviews/analytical_modules_audit_v017.md` 的 **P2-3**（默认预检模式对缺失/未验证 raw 文件仍 `ok=True`、合成记录可转成核心 `MeasurementResult`）与 **P3-5**（reference 巨型整数溢出、映射 key 与内层 ID 不一致、reference 主机路径未清洗、记录序列不查重 ID、`convert_to_si` 对正量返回 0、单位白名单缺口）落到实现与测试。真实 L4 实验数据仍为 **0 条**，未新增任何实验数据；所有硬件/样件/模型保持 `NOT_RELEASED`。本模块只做只读校验与观察性对比，不写数据库。

---

## 1. 策略总览

### 1.1 预检（preflight）不等于正式接收

| 模式 | 触发方式 | 行为 | `ok` | `formal_acceptance` |
|---|---|---|---|---|
| 预检 preflight（默认） | `strict=False`（省略参数） | 只做 schema/语义校验；有 `archive_root` 时存在文件仍算哈希（不一致仍硬错误），缺失文件仅警告；无 `archive_root` 只警告未验证 | 兼容旧语义：可 `True` | **恒为 `False`** |
| 严格 strict | `strict=True` + 显式 `archive_root` | 必须提供 `archive_root`；每个 raw 文件必须在归档根内存在且为普通文件、SHA-256（及声明时的 `size_bytes`）一致；拒绝合成记录；缺失/篡改/大小不符/非普通文件/路径逃逸均为硬错误 | 仅无错误时 `True` | 仅 strict + archive_root + 无错误 + 非合成 + 每个 raw 检查均 `HASH_VERIFIED` 时为 `True` |

**策略要点：**

1. 默认 `strict=False` 的输出**明确带 `mode="preflight"`、`strict=False`、`preflight=True`**，`IntakeResult.summary()` 与 `RecordValidation.as_dict()` 同步输出；即使 raw 文件存在且哈希一致，只要没有 `strict=True`，`formal_acceptance` 仍为 `False`。默认模式不能静默被判为正式接收。
2. 任何“接收 / 落库 / 可用于校准”的下游路径必须：`strict=True`、显式 `archive_root`、`formal_acceptance is True`（或使用 `result.formally_accepted_records`，或调用 `require_formal_acceptance(result)` 失败即抛 `ValueError`）。预检结果的 `IntakeResult.records` 仅为旧接口兼容而保留，**不可**作为正式接收数据。
3. 路径安全仍由 schema 与运行期共同保证：`raw_files[].path` 只能是归档根下相对 POSIX 路径（拒绝绝对路径、盘符、UNC、URI、`..`/`.`/空段、`~`、占位符等），运行期解析后 `is_relative_to(archive_root)` 防逃逸；strict 模式下所有 raw 文件必须通过该路径与存在性/哈希校验。
4. `formal_acceptance` 只是**原始文件归档闸门**，不是实验有效性认证：记录 `verification_status` 仍固定为 `UNVERIFIED_L4_IMPORT`，独立复核仍是外部流程；硬件保持 `NOT_RELEASED`。

### 1.2 合成记录边界（`SYNTHETIC_*` tag）

- `L4MeasurementRecord.synthetic_tags()` 扫描 `data_class == "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT"` 以及任意字符串字段中形如 `SYNTHETIC_*` 的大写标签（如 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`、`SYNTHETIC_ONLY`），返回排序标签元组。普通小写描述词（例如旧测试夹具里的 “synthetic test copper”）不会误判，避免破坏既有合法测量夹具。
- `to_measurement_result(allow_synthetic_demo=False)`：
  - **非合成 measured 记录**：行为保持兼容，返回核心 `MeasurementResult`，`provenance.source_kind=MEASUREMENT`、`validation_status=UNVALIDATED`；新增 `conditions.formal_acceptance=False`、`conditions.l4_intake.formal_acceptance=False` 等说明“直接记录转换不等于严格归档验证”。
  - **合成/含 `SYNTHETIC_*` 标签记录（默认）**：不再生成核心 `MeasurementResult`，而是返回 `SyntheticRecordQuarantine`（无 values/uncertainties/units 的隔离标记；`is_measurement_result=False`、`not_measurement_evidence=True`，provenance 为 `PENDING_VALIDATION` + 清晰 `NOT_A_MEASUREMENT_RESULT` 备注）。这保持旧测试对 `.provenance.validation_status` 的兼容，但不会产出核心测量对象。
  - **`allow_synthetic_demo=True`（必须显式 JSON 布尔）**：允许演示性转换，返回 `MeasurementResult` 但保持明显标记：`provenance.source_kind=PENDING_VALIDATION`（不是 `MEASUREMENT`）、`validation_status=UNVALIDATED`、provenance note 以 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT; SYNTHETIC_DEMO_NOT_MEASUREMENT_EVIDENCE` 开头；`conditions.synthetic_demo=True`、`not_measurement_evidence=True`、`synthetic_tags_detected` 列出标签、`formal_acceptance=False`、`l4_intake.synthetic_demo_allowed=True`。
- `validate_l4_record()` 默认拒绝带合成标签的记录；`data_class=MEASURED_L4` 但任意字段含 `SYNTHETIC_*` 标签的记录即使 `allow_synthetic_example=True` 也判为不一致硬错误。`strict=True` 永拒绝合成记录（并与 `allow_synthetic_example=True` 冲突为批次错误）。`parse_l4_text`/`load_l4_records` 实测导入入口继续拒绝任何含标记的文件。
- `compare_l4_to_reference()` 默认拒绝任何带合成标签的记录；`allow_synthetic_example=True` 时仅输出演示行并标记 `not_measurement_evidence=True`、`evidence_status=SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`、`coverage_status/tolerance_status=SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`（无容差参数时 `tolerance_status` 按原观察语义），行内新增 `synthetic_tags`。报告顶层新增来源模式字段且固定 `formal_acceptance_required_for_calibration=True`，仍然 `observation_only=True`、`calibration_performed=False`、`model_updated=False`、`hardware_status=NOT_RELEASED`。

---

## 2. 新增/变更字段

### 2.1 `RecordValidation`（`validate_l4_record` 返回）

| 字段/属性 | 说明 |
|---|---|
| `strict: bool` | 本次调用是否严格模式；默认 `False` |
| `archive_root_provided: bool` | 是否显式传入 `archive_root`（不输出绝对根路径） |
| `mode` | `"strict"` 或 `"preflight"` |
| `preflight` | `not strict` |
| `synthetic_tags` | 记录中检出的 `SYNTHETIC_*` 标签元组（schema 无效时为空） |
| `formal_acceptance` | 仅当 `strict and archive_root_provided and ok and record非合成 and raw_file_checks非空且全部 HASH_VERIFIED` 为 `True` |
| `acceptance_status` | `STRICT_INTAKE_ACCEPTED_RAW_HASH_VERIFIED` / `PREFLIGHT_ONLY_NOT_FORMAL_ACCEPTANCE` / `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT` / `REJECTED` |
| `formal_acceptance_blockers` | 阻止正式接收的原因列表（如 `strict_mode_disabled_preflight_only`、`archive_root_not_provided`、`record_errors_present`、`synthetic_record_not_measurement`、`raw_file_not_hash_verified:<path>:<STATUS>`） |
| `as_dict()` | 保留旧键，新增 `mode`、`strict`、`preflight`、`archive_root_provided`、`formal_acceptance`、`acceptance_status`、`formal_acceptance_blockers`、`synthetic_tags` |

### 2.2 `IntakeResult`（`parse_l4_text` / `load_l4_records` / `validate_l4_example_artifact` 返回）

| 字段/属性 | 说明 |
|---|---|
| `strict: bool` / `archive_root_provided: bool` | 本次解析/加载模式与是否提供归档根 |
| `mode` / `preflight` | `"strict"`/`"preflight"` 与布尔标记 |
| `contains_synthetic_records` | 任一记录含合成标签 |
| `formal_acceptance` | 整批严格归档接收通过：`strict`、有 `archive_root`、`ok`、至少一条记录、每条记录 `formal_acceptance` 为真；合成/预检批次恒为 `False` |
| `formally_accepted_records` | 仅 `formal_acceptance=True` 时返回记录列表，否则为空（用于落库/校准的安全入口） |
| `acceptance_status` | 同上状态枚举（合成示例批为 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`） |
| `formal_acceptance_blockers` | 批次/记录级阻塞原因列表 |
| `summary()` | 保留旧键，新增 `mode`、`strict`、`preflight`、`archive_root_provided`、`formal_acceptance`、`acceptance_status`、`formal_acceptance_blockers`、`contains_synthetic_records`，JSON 可序列化 |

### 2.3 函数签名新增（向后兼容的默认值）

- `validate_l4_record(..., strict: bool = False)`
- `parse_l4_text(..., strict: bool = False)`
- `load_l4_records(..., strict: bool = False)`
- 新增 `require_formal_acceptance(result: IntakeResult | RecordValidation) -> None`：非正式接收即抛 `ValueError`，供未来落库/校准入口作为硬闸门。
- `L4MeasurementRecord.to_measurement_result(*, allow_synthetic_demo: bool = False)` 与 `SyntheticRecordQuarantine`（`__all__` 导出）。
- 新增常量：`INTAKE_MODE_PREFLIGHT`、`INTAKE_MODE_STRICT`、`ACCEPTANCE_STRICT_FORMAL`、`ACCEPTANCE_PREFLIGHT_ONLY`、`ACCEPTANCE_SYNTHETIC_DEMO`、`ACCEPTANCE_REJECTED`。

### 2.4 正确使用示例

```python
from planarmag.experiments.l4_measurements import (
    load_l4_records,
    require_formal_acceptance,
)

# 正式接收：必须 strict=True + 显式 archive_root，并检查 formal_acceptance
result = load_l4_records(
    "records/l4_records.jsonl",
    archive_root="<L4_ARCHIVE>",  # 实际传只读归档根目录；不得写进记录 JSON
    strict=True,
)
if not result.formal_acceptance:
    raise RuntimeError(result.formal_acceptance_blockers)
require_formal_acceptance(result)  # 非正式接收则抛 ValueError
records = result.formally_accepted_records  # 只有这里可用于后续落库/校准入口
```

> 默认 `load_l4_records(path, archive_root=root)` 或 `validate_l4_record(record)` 仍可用于预检，但结果带 `strict=False`/`preflight=True`/`formal_acceptance=False`，不可当作正式接收。

---

## 3. 审计项逐条落实

| 审计项 | V0.1.8 处理 |
|---|---|
| P2-3a 默认预检 `ok=True` 风险 | 显式 `strict`/`preflight`/`formal_acceptance`/`acceptance_status`/blockers 输出；strict 强制 `archive_root` + 存在性/路径/哈希/size 全通过；`records` 保持旧兼容但新增 `formally_accepted_records` 与 `require_formal_acceptance` 硬闸门 |
| P2-3b 合成记录转核心 `MeasurementResult` | 默认返回 `SyntheticRecordQuarantine`（非 `MeasurementResult`）；仅显式 `allow_synthetic_demo=True` 才返回演示 `MeasurementResult`，且 `source_kind=PENDING_VALIDATION`、note/conditions 全量明显标记；strict 与合成互斥；validate/compare 默认拒绝 |
| P3-5 巨型整数参考值 `OverflowError` | `_normalize_references` 数字分支不再裸 `float(item)`；`10**400` 映射/列表/`ModelReference` 均转 `ValueError` |
| P3-5 reference 映射 key 与内层 `measurement_id` 不一致 | 不一致即 `ValueError`（不再静默采用内层 ID）；缺失内层 ID 时仍用 key；一致时通过 |
| P3-5 reference `source`/`note` 主机路径未清洗 | reference 文本字段（`measurement_id`/`model_id`/`model_version`/`source`/`note`）统一拒绝盘符/UNC/POSIX 主机前缀/`file://`/控制字符；https URL 允许 |
| P3-5 record 序列不查重 `measurement_id` | `compare_l4_to_reference` 对传入序列/记录集合重复 ID 抛 `ValueError`（批次入口原有重复批次错误保留） |
| P3-5 `convert_to_si` 正量返回 0.0 | 按 `QuantitySpec.sign`：正量（电阻/电感/热阻/比值）换算结果必须 `> 0`，0 或下溢 0 均拒绝；`temperature_rise` 允许 0 |
| P3-5 单位白名单缺 `mK`、`degC/W`、`degF` | `temperature_rise` 增加 `mK=1e-3`、`degF=5/9`（温差，无绝对温度偏移）；`thermal_resistance` 增加 `degC/W=1.0`；非 SI 单位仍强制 `unit_conversion` provenance |
| 旧合法用法/校验逻辑兼容 | 旧 `tests.test_l4_measurements` 69 项全部通过；记录 schema 0.1.0 不变；真实样式合法记录 strict+archive_root 哈希一致时正式接收，篡改/缺失/size/目录/路径逃逸仍拒绝 |

---

## 4. 迁移说明

1. **记录 schema 不变**：`schema_version="0.1.0"`、`record_type="L4_MEASUREMENT_RECORD_V016"` 与所有记录字段/校验规则未改；无需数据库迁移。DB 无 `measurements` 表、`samples` 中 L4=0（本轮只读复核 `L1_DOWELL=24, L2_FEMM_2D=58`，总 82）。
2. **结果对象为增量字段**：`RecordValidation.as_dict()` / `IntakeResult.summary()` 仅新增键；旧键（`ok`、`errors`、`warnings`、`records`、`raw_file_checks` 等）保留。调用方若做严格字典等值断言需按新增键更新，但不应依赖缺失字段。
3. **`ok` 语义**：旧代码中 `ok=True` 不再能被解读为“已正式接收”。迁移方式：落库/校准路径改为 `strict=True` + `archive_root` + 检查 `formal_acceptance`/调用 `require_formal_acceptance`，并读取 `formally_accepted_records`。预检调用方继续使用 `ok` 需自行承担“仅 schema/预检”语义。
4. **合成转换 API 收紧**：原先对合成记录调用 `to_measurement_result()` 得到 `MeasurementResult` 的代码，现在会得到 `SyntheticRecordQuarantine`（非 `MeasurementResult`，无测量值字段）。如需演示输出，必须显式 `allow_synthetic_demo=True` 并处理其明显标记；不得将其当作实测证据。
5. **reference 严格化**：映射 key 与内层 `measurement_id` 不一致、reference 文本包含主机路径/file URI/控制字符现在抛 `ValueError`；此前可能静默接受或原样回显到报告。合法 https URL 与普通说明文本继续接受。
6. **单位与数值边界**：`convert_to_si` 对正量零值/下溢零值现在抛 `ValueError`；报告单位新增 `mK`/`degF`/`degC/W` 属于向后兼容扩展（但 `degF` 仅用于温差，1 °F 间隔 = 5/9 K，记录仍需写 `unit_conversion` provenance）。

---

## 5. 残余限制

- **无真实 L4 数据**：本轮只读核对主库 `databases/simulation_factory.sqlite`：`samples.tier` 为 `L1_DOWELL=24`、`L2_FEMM_2D=58`，L4 为 0，无 `measurements` 表；示例 artifact 仍明确为 `SYNTHETIC_EXAMPLE_NOT_MEASUREMENT`。测试只证明软件行为，不构成实验/模型/硬件验证。
- **正式接收仅是原始文件归档闸门**：`formal_acceptance=True` 只表示 strict 模式下 `archive_root` 内 raw 文件存在且哈希/size 一致，不表示实验方法、仪器校准充分性、不确定度预算或复核结论正确；`verification_status` 仍为 `UNVERIFIED_L4_IMPORT`，独立复核与校准/模型更新仍未实现。
- **strict 未提升非 raw 警告**：缺失 `calibration` 块、`open/short` 未置真、`reference_check` 非 pass、`dc_4wire` 未标 `reversed`、`geometry_basis=nominal`、`standard_k1_si=0` 等仍是警告而非错误；下游复核/校准入口必须自行评估这些警告。
- **合成检测依赖显式标签**：只识别 `data_class` 合成标记与大写 `SYNTHETIC_*` 标签，不做语义伪造检测；不能阻止故意把伪造数据标成 `MEASURED_L4` 的人为欺骗，也没有记录签名/防篡改链。
- **无落库/校准实现**：本模块仍不写数据库、不做幂等导入、不改变模型；未来落库/校准路径必须调用 `require_formal_acceptance` 或仅消费 `formally_accepted_records`。`archive_root` 只读校验为单次读取哈希，未实现文件锁/TOCTOU 防护；归档文件在哈希后被外部替换的风险由归档只读权限策略控制。
- **真实数据接入前**：仍需独立复核流程、原始包只读权限审计、数据库导入幂等/回滚设计，以及 v015 计划的低能量安全审批；本模块与所有硬件保持 `NOT_RELEASED`。

---

## 6. 测试与验证产物

- 旧回归：`python -B -m unittest tests.test_l4_measurements -v` → **69 tests OK**（0 failures / 0 errors）。
- 新增加固测试：`python -B -m unittest tests.test_l4_hardening_v018 -v` → **21 tests OK**（0 failures / 0 errors），覆盖 strict/preflight 标记与 `formal_acceptance` 边界、strict 缺失/篡改/size/目录/无归档根/合成拒绝、合成默认隔离与显式 `allow_synthetic_demo`、污染 measured 记录标签检测、reference/单位/重复 ID/溢出/主机路径等 P3-5 项。
- 机器可读验证报告：`artifacts/validation/l4_hardening_v018.json`；摘要：`artifacts/validation/l4_hardening_v018.md`（包含被测源码/测试文件 SHA-256、测试实测结果、只读 DB 统计与残余限制）。
- 本轮未修改：主数据库、v003 模型、任何旧 artifacts/示例文件、其他模块与桌面/用户/注册表；临时工作文件仅位于 `D:\Temp\19863\opencode\v018_l4_tmp` 并在完成后清理。
