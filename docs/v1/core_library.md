# Studio V1 磁芯材料库与磁芯选型（`core_library.py`）

状态：研究用途（L0 离线筛选） · 硬件始终 **NOT_RELEASED** · 不调用求解器 / 网络 / RPC / EDA。
实现：`src/planarmag/studio/core_library.py`；测试：`tests/test_studio_core_library.py`。

## 1. 数据来源与可信度分级

本模块把三类数据严格分开，任何输出都带 `data_status` / `verification_status`：

| 类别 | `data_status` | `verification_status` | 来源与位置 |
|---|---|---|---|
| 厂商发布的材料拟合参数 | `VENDOR_PUBLISHED_FIT_REFERENCE` | 继承 v013 的 `PRIMARY_DATASHEET_READ` / `PRIMARY_MANUFACTURER_FILE_READ` / `PRIMARY_MANUFACTURER_TOOL_READ` | `datasets/core_loss/steinmetz_parameters_v013.jsonl`（41 条 / 10 材料），经 `planarmag.analytical.core_materials` 只读复用 |
| 教学示例磁芯几何 | `TEACHING_EXAMPLE_ASSUMPTION` | `UNVERIFIED_EXAMPLE` | `core_library.py` 内 12 条参数化示例（E / ETD / EQ / UI），**非厂商目录或规格书数值** |
| 用户导入真实几何 | `USER_IMPORTED_GEOMETRY` | `UNVERIFIED_USER_IMPORTED` | 调用方通过 `make_core_record(...)` 提供，必须带正数 SI `Ae/Aw/Ve/le` 与 `source` |

### 1.1 材料数据（v013）

- **仓库内没有任何磁芯几何数据**：`databases/cores/README.md` 明确为空种子，`datasets/` 下也没有 `Ae/Aw/Ve/le` 表。因此本模块不捆绑任何厂商磁芯尺寸；默认磁芯库全部是教学示例。
- 材料共 10 种：
  - Ferroxcube 工作簿（`PRIMARY_MANUFACTURER_FILE_READ`，21 条）：3C90、3C94（3 段）、3C95（3 段）、3C96（3 段）、3C98（3 段）、3F3（3 段）、3F4（2 段）、3F36（3 段）。采用 `temperature_factor` 温度多项式，数据集**未声明**温度有效范围，模块沿用 `core_materials` 的实现边界 **[-40, 200] °C**（非厂商声明）。
  - TDK PC95（`PRIMARY_DATASHEET_READ`，6 条）：离散温度 25/60/80/100/120/140 °C，计算范围 100–300 kHz、50–200 mT（闭区间），不做温度插值。
  - TDK MDT N87（`PRIMARY_MANUFACTURER_TOOL_READ`，14 条）：**局部参考点系数**（参考点见下），未发布频率/磁密有效范围，`k` 由工具公式推导。
- 继承的已知警告（来自 `core_materials`，未删改）：3C90 工作簿系数与 2008 规格书明显不一致；PC95 拟合在同文档 100 kHz/200 mT 处偏差最高约 −16%；Ferroxcube 系数基于未应力 toroid、未计涡流、>1000 mW/cm³ 不可靠、3F3 为 Obsolete、3F36 一段 β<α 不能转 iGSE、3C94/3F4 有 1 Hz 单点延伸段、3C98 在 100 kHz/300 kHz 有频段重叠等。
- 这些是**厂商报告/拟合的正弦典型参数**，不是原始实测数据，也不是保证上限或设计放行数据。

### 1.2 教学示例几何（12 条）

全部由 `_TEACHING_SPECS` 生成，`source` 明示 `TEACHING_EXAMPLE_ASSUMPTION ... NOT a manufacturer datasheet, catalogue or measured core (non-vendor ...)`。
示例尺寸为整数/半整数毫米级示意值，满足 `Ve = Ae·le`、`area_product = Ae·Aw`、`footprint = w·d`，表面积取包围盒 `2(wd+wh+dh)`。材料配对只是教学指派，不代表任何厂商“磁芯+材料”产品。

| core_id | 形状 | 配对材料 | Ae (mm²) | Aw (mm²) | le (mm) | 外形 W×D×H (mm) |
|---|---|---|---:|---:|---:|---|
| `teach_e_small_3c90` | E | 3C90 | 40 | 25 | 40 | 13×13×11 |
| `teach_e_medium_3c94` | E | 3C94 | 80 | 60 | 55 | 18×15×14 |
| `teach_e_large_3c95` | E | 3C95 | 180 | 140 | 80 | 30×22×22 |
| `teach_etd_low_3c96` | ETD | 3C96 | 95 | 90 | 60 | 25×25×12.5 |
| `teach_etd_medium_3c98` | ETD | 3C98 | 150 | 130 | 75 | 30×30×18 |
| `teach_etd_large_3c96` | ETD | 3C96 | 250 | 260 | 90 | 40×40×26 |
| `teach_eq_low_pc95` | EQ | PC95 | 70 | 140 | 52 | 26×20×10 |
| `teach_eq_medium_3c96` | EQ | 3C96 | 130 | 260 | 70 | 32×25×14 |
| `teach_ui_slim_3f3` | UI | 3F3 | 55 | 200 | 45 | 38×16×8 |
| `teach_ui_wide_3f36` | UI | 3F36 | 120 | 420 | 62 | 50×22×12 |
| `teach_eq_hf_3f4` | EQ | 3F4 | 45 | 70 | 40 | 22×18×9 |
| `teach_ui_micro_n87` | UI | N87 | 25 | 120 | 32 | 30×13×6 |

## 2. API

所有函数只依赖标准库与 `planarmag.analytical.core_materials` / `core_loss`，返回纯 JSON 可序列化对象（`json.dumps(..., allow_nan=False)` 可用）。

### 2.1 材料

- `list_materials(temperature_c=None, material=None) -> list[dict]`
  - 按材料汇总：`material/manufacturer/data_status/verification_status/record_count/record_ids/temperature_model/temperature_applicability/frequency_bands_hz/b_bounds_t/records/steinmetz_parameters/warnings/sources/limits`。
  - `temperature_c` 给出时：温度多项式行在边界内按 `k_SI(T)=Cm·(ct2·T²−ct1·T+ct0)` 求值；离散温度行仅精确命中（≤1e-9）时给出 `k_si_at_queried_temperature`；否则为 `None` 并给出 `unverified_reason` 警告。**无默认温度**。
  - `material` 过滤不区分大小写；无匹配返回 `[]`。
- `get_material(name, temperature_c=None) -> dict`
  - 已知材料返回汇总并附 `found=True`、`status`：`APPLICABLE_AT_TEMPERATURE` / `UNVERIFIED_TEMPERATURE_NOT_COVERED` / `TEMPERATURE_NOT_SPECIFIED`。
  - 未知材料不抛异常，返回 `found=False, status="UNVERIFIED", error="unknown_material"` 和可用材料列表。空/非字符串 `name` 抛 `ValueError`。**无默认材料**。
- `material_loss(material, frequency_hz, b_t, temperature_c, volume_m3=None, *, record_id=None, allow_extrapolation=False) -> dict`
  - `b_t` 是正弦**峰值**磁密（T），语义与 `core_materials.steinmetz_loss_density(b_pk_t=...)` 一致；公式 `P_v = k_SI·f^α·B_pk^β`，`volume_m3` 给出时再经 `core_loss.core_loss_w` 计算 `core_loss_w = P_v·Ve`。
  - 返回 `status`（`EVALUATED` / `UNVERIFIED`）、`pv_w_m3`、`core_loss_w`、`k_si/alpha/beta`、`record_id`、`coverage`、`extrapolation`、`unverified_reasons`、`warnings`、`domain_diagnostics`、`provenance`、`limits` 等。
  - **缺材料/缺条件/未知材料/越界/记录未声明对应边界 → `status="UNVERIFIED"`，数值为 `None`，绝不默认或外推**。非法数值（负值、NaN、非数字）抛 `ValueError`。
  - 仅当调用方显式传 `allow_extrapolation=True`（必要时同时给 `record_id`）才可能得到数值；此时仍为 `status="UNVERIFIED"`、`extrapolation=True`，并列出外推原因。
  - 在 v013 上**严格模式可得到 `EVALUATED` 的情形**：
    - PC95：100 kHz ≤ f ≤ 300 kHz，0.05 T ≤ B ≤ 0.2 T，T ∈ {25, 60, 80, 100, 120, 140} °C；
    - 3F4：500 kHz ≤ f < 3 MHz（3 MHz 单点行另计），B ≤ 0.05 T，T 在实现边界 [-40, 200] °C 内；
    - N87：仅精确参考点（100 kHz/100 mT 下 T=40…120 °C 每 10 °C；100 °C/100 mT 下 f=25/50/100/200/300/500 kHz）；
    - 3C90、3C94、3C95、3C96、3C98、3F3、3F36：v013 未声明 `b_max_t`，严格模式**恒为 `UNVERIFIED`**（`b_max_t is not declared`）；这是有意的诚实缺口，不是 bug；
    - 同材料多条记录同时覆盖（如 3C98 在 300 kHz 重叠）→ `UNVERIFIED`（ambiguous），要求显式 `record_id`。

### 2.2 磁芯几何

- `make_core_record(core_id, name, shape, material, ae_m2, aw_m2, ve_m3, le_m, source, *, units=None, height_m=None, width_m=None, depth_m=None, footprint_m2=None, footprint_max_dim_m=None, surface_area_m2=None, gap_m=None, assumptions=None, warnings=None, notes=None) -> dict`
  - 必填：非空字符串 `core_id/name/shape/material/source`；正有限数 `ae_m2/aw_m2/ve_m3/le_m`（SI）。
  - `units` 若提供必须**完全等于** `{"ae_m2":"m^2","aw_m2":"m^2","ve_m3":"m^3","le_m":"m"}`；mm/cm/`m2` 等非法单位直接 `ValueError`。负数、0、NaN/Inf、布尔、字符串数字同样 `ValueError`。
  - 自动计算 `area_product_m4 = ae_m2·aw_m2`；若给 `width_m/depth_m` 则推导 `footprint_m2` 与 `footprint_max_dim_m`（只给 `footprint_m2` 时最大边按 `sqrt` 近似并写入 `assumptions`）；若给 `width/depth/height` 则表面积按包围盒估算并写入 `assumptions`。
  - 固定输出 `USER_IMPORTED_GEOMETRY` / `UNVERIFIED_USER_IMPORTED`；`material` 不在 v013 时附加警告（选型时该材料损耗保持 `UNVERIFIED`）。
- `load_cores(path=None) -> list[dict]`
  - `path=None` 返回 12 条教学示例（每次新副本）。
  - 支持 JSON 列表、`{"cores":[...]}` 或 JSONL；逐条严格校验（SI 单位、状态配对、正数、`area_product = Ae·Aw` 容差 1e-6、唯一 `core_id`、拒绝 NaN/Infinity）。
  - 只接受 `TEACHING_EXAMPLE_ASSUMPTION/UNVERIFIED_EXAMPLE` 与 `USER_IMPORTED_GEOMETRY/UNVERIFIED_USER_IMPORTED` 两种组合；任何自称厂商/供应商已核验的记录（如 `MANUFACTURER_DATASHEET_GEOMETRY`）一律 `ValueError`。
- `list_cores(query=None, material=None, shape=None) -> list[dict]`：仅筛选内置教学库；`query` 对 id/name/shape/material/source/notes 做不区分大小写子串匹配；`material`/`shape` 精确（不区分大小写）；返回副本。
- `get_core(core_id) -> dict | None`：未知返回 `None`，空/非字符串 `ValueError`。
- `save_example_library(path) -> str`：把教学库原子写入允许目录（系统临时目录、`PROJECT_ROOT/artifacts/`、`PROJECT_ROOT/projects/`、`D:\Temp\19863\opencode`，仅 `.json`）；写入 `datasets/`、`databases/`、`src/`、`tests/`、`docs/` 等受管目录一律拒绝。

### 2.3 自动选型 `select_cores(requirements, materials=None, *, cores=None) -> dict`

**必需输入**：`output_power_w`、`frequency_hz`、`input_voltage_v`、`output_voltage_v`、`bmax_t`（>0 且 ≤1 T）。缺失/非法/`bool`/NaN 抛 `ValueError`。
**可选输入**：`primary_turns`（正整数）、`current_density_a_mm2`、`fill_factor`、`efficiency`、`ambient_c`、`max_temp_c`、`operating_temp_c`、`max_height_m`、`max_footprint_m`（最大外形平面边长）、`max_footprint_area_m2`、`min_ae_m2`、`max_volume_m3`、`max_core_loss_w`、`h_w_m2k`、`thermal_resistance_k_per_w`。未知键被忽略并写入顶层 `warnings`。
`materials`：允许的材料名列表（不区分大小写，匹配磁芯记录的 `material`）；未知名称记入 `material_filter.unknown_names` 并警告；空列表 → 无候选。`cores` 可传入自定义/用户导入记录列表（逐条校验）。

**全部未给条件都显式写成假设/UNVERIFIED**（`requirements.defaults_applied`、`assumptions`、`unverified`、候选 `assumptions/warnings/unverified_checks`）：

| 未给项 | 处理 | 标记 |
|---|---|---|
| `current_density_a_mm2` | 4.0 A/mm² | 教学筛选默认值，**不是标准或厂商限值** |
| `fill_factor` | 0.3（裸铜占 Aw 上限） | 教学筛选默认值，**不是工艺规则** |
| `efficiency` | 1.0 | 理想效率，偏乐观（低估输入电流） |
| `primary_turns` | `Np = ceil(Vin/(4 f Ae bmax))` | 对称方波假设；`Ns = max(1, round(Np·Vout/Vin))` |
| `ambient_c` / `max_temp_c` | 不检查/不估算相应项并标 UNVERIFIED | 无默认温度 |
| `h_w_m2k` / 表面冷却 | 10 W/(m²·K) × 记录表面积（或用户 R_th） | 集总自然对流/辐射示意，非实测冷却条件 |

**计算链**（全部为 L0 筛选近似）：

1. 伏秒/B/N：`B_peak = Vin / (4·f·Np·Ae)`；给定 `primary_turns` 时直接校验 `B_peak ≤ bmax_t`，否则取满足条件的最小整数 `Np`。`Ns_ratio = Np·Vout/Vin`，`Ns = max(1, round(Ns_ratio))`（取整误差写入警告）。
2. 电流/窗口：`Iin = Pout/(η·Vin)`，`Iout = Pout/Vout`，`J = current_density_a_mm2 × 1e6 A/m²`，所需裸铜面积 `A_cu = (Np·Iin + Ns·Iout)/J`；`window_utilization = A_cu/Aw`，`window_fill_ratio = A_cu/(fill_factor·Aw) ≤ 1`。
3. 面积积：`Ap_req = Pout·(1+η)/(4·f·bmax·J·η·fill_factor)`，要求 `Ae·Aw ≥ Ap_req`；对应估算功率上限 `Pmax = Ae·Aw·4·f·bmax·J·η·fill_factor/(1+η)`。
4. 几何约束：`min_ae_m2`、`max_volume_m3`、`max_height_m`、`max_footprint_m`、`max_footprint_area_m2`；记录缺少对应尺寸时该硬约束判为 `UNVERIFIED` 并拒绝（数据缺口）。
5. 磁芯损耗：在 `operating_temp_c`（未给则用 `max_temp_c`，再否则 `ambient_c`；都没有则 UNVERIFIED，**无默认温度**）调用严格 `material_loss`；`max_core_loss_w` 有值时比较，损耗 UNVERIFIED 则该项 UNVERIFIED。
6. 温升（仅磁芯损耗，**不含铜损**）：`ΔT = P_core · R_th`，`R_th` 取用户 `thermal_resistance_k_per_w`，否则 `1/(h·surface_area_m2)`。估算温度 `ambient_c + ΔT` 与 `max_temp_c` 比较。

**可行性三态**：

- `feasible=False`（`status="REJECTED"`）：任一硬检查失败（Bmax、窗口、面积积、Ae/体积/高度/尺寸、温度、磁芯损耗上限），`rejection_reasons` 列出 `检查名: 说明`；评分为 `null`。
- `feasible=True, feasible_checks_complete=False`（`status="FEASIBLE_WITH_UNVERIFIED_CHECKS"`）：没有已知违反，但至少一项必需检查因材料域/几何数据缺失而为 `UNVERIFIED`（如大多数 Ferroxcube 材料的严格损耗/温升）。`unverified_checks` 列出 `material_loss` / `temperature_rise` / `core_loss_limit` 等；**不得当作已验证**。
- `feasible=True, feasible_checks_complete=True`（`status="FEASIBLE_ALL_CHECKS_EVALUATED"`）：所有适用检查均已计算并通过；仍只是软件筛选，不等于设计验证。

顶层 `status`：`FEASIBLE_SCREENING_ONLY`（全部可行候选检查均已求值）、`FEASIBLE_WITH_UNVERIFIED_CHECKS`、`NO_FEASIBLE_CORE`（`feasible=False`，`top_rejection_reasons` 给出原因）。

**评分**（仅可行候选，0–100，`score_breakdown` 完全透明）：

```
score = 100 × (0.30·compactness + 0.20·flux_margin + 0.20·window_quality
             + 0.15·area_product_quality + 0.15·thermal_quality)
compactness          = min(Ve | 可行候选) / Ve
flux_margin          = (bmax_t − B_peak) / bmax_t
window_quality       = clamp(1 − |window_fill_ratio − 0.7| / 0.7, 0, 1)
area_product_quality = clamp(1 − |area_product_ratio − 0.7| / 0.7, 0, 1)
thermal_quality      = clamp((max_temp_c − T_est)/(max_temp_c − ambient_c), 0, 1)
                       （温升未求值/未给出时记 0，并在 breakdown.basis 说明）
```

排序：`score` 降序，平局按 `Ve` 升序、`core_id` 升序。`ranked` 仅可行候选（含 `rank`），`best` 为 `ranked[0]`（可能带 UNVERIFIED 检查，使用前须看 `status`/`unverified_checks`）；`candidates` 为可行（按排名）+ 拒绝（按 id）。

## 3. 局限与未决

- **无厂商磁芯几何**：默认库没有真实磁芯尺寸，不得用于制造/选型签核；需要真实数据时由调用方导入并自行核实。
- **材料覆盖缺口**：v013 中 7 种 Ferroxcube 材料未声明 `b_max_t`，严格选型下其损耗与温升恒为 UNVERIFIED；PC95/N87 受离散温度/局部参考点限制。未加入任何第三方拟合或外推默认值。
- **物理范围**：只做经典正弦 Steinmetz；无直流偏磁、非正弦/谐波、气隙与边缘场、磁导率/饱和/B-H、AL、绝缘/EMI；不含铜损、邻近效应、端接或热网络。
- **热模型是示意**：单一集总热阻、仅磁芯损耗、等温表面假设；`h=10 W/(m²·K)` 及包围盒表面积均为教学假设，不构成热设计结论。
- **波形/拓扑假设**：方波、双绕组、输入电压直接加在初级；半桥/谐振/抽头等拓扑需调用方自行折算输入条件。
- **不做任何过孔/电流密度标准**：`current_density_a_mm2` 与 `fill_factor` 只是输入或带标记的筛选默认值；本模块不涉及过孔标准或每孔电流经验。
- 测试只证明所列软件行为（读取、状态区分、拒绝、公式、JSON、离线隔离）；所有硬件结论保持 **NOT_RELEASED**。

## 4. 测试

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
python -m unittest tests.test_studio_core_library -v
```

覆盖：41 条/10 材料只读加载与 SHA-256 不变、无默认材料/温度、离散与多项式温度适用性、PC95/N87/3F4 成功路径与 Ferroxcube 缺失 `b_max_t` 的 UNVERIFIED、显式外推标记、教学示例状态与内部一致性、自定义几何导入及非法单位/负值/NaN 拒绝、文件加载拒绝供应商状态/重复 ID/坏 JSON、保存路径守卫、Bmax/N/窗口/面积积/高度/尺寸/体积/温度/损耗上限筛选、三态可行性、评分可复算、JSON 往返、禁用 `socket` 时仍可运行且无求解器/网络导入。
