# V1 绕组拓扑与层叠设计引擎（winding_designer）

模块：`src/planarmag/studio/winding_designer.py`  
测试：`tests/test_studio_winding_designer.py`  
状态：研究/设计辅助（L0 拓扑 + 可选 L1 Dowell 解析），**离线确定性、不调用任何真实求解器、硬件 `NOT_RELEASED`**。

## 1. 定位与边界

- 只做拓扑/层序/接线/MMF/检查与可选 Dowell 1-D 解析筛选；不做铜厚/线宽优化、绝缘、热、漏感、端接或制造签发。
- 不导入 FEMM / Maxwell / PLECS 适配器，不发 RPC/网络请求，不写文件，不调用子进程。
- 与现有模块的关系：
  - 只读复用 `planarmag.winding.graph.check_winding_graph`（通过适配器生成 `ConnectionGraph`）；
  - 可选调用 `planarmag.solvers.dowell.engine` 的 `dowell_foil_factor` / `foil_layer_sequence_loss`（纯解析函数）；
  - 不复用/不修改 `experiments/winding_spec.py` 等 PM020 并发工作区文件。

## 2. API

```python
from planarmag.studio.winding_designer import (
    design_winding,
    validate_winding_design,
    winding_to_table,
)

design = design_winding(project: dict, options: dict | None = None) -> dict
validation = validate_winding_design(design: dict) -> dict
table = winding_to_table(design: dict) -> dict
```

- `design_winding` 对非法输入返回带 `status="FAIL"` / 具体 `checks` 的结果，不抛异常（极端防御分支除外）。
- 返回值为纯 JSON 可序列化结构（允许 `json.dumps(design, allow_nan=False)`；零电流层的 Dowell 单层 `f_r` 为 `null`）。
- 顶层状态：
  - `ok`: 无 `FAIL` 检查时为 `True`；
  - `status`: `"PASS"` / `"PASS_WITH_WARNINGS"` / `"FAIL"`；
  - `hardware_status` / `hardware`: 恒为 `"NOT_RELEASED"`；
  - `provenance.solver_invoked = False`，`provenance.validation_status = "UNVALIDATED"`。

## 3. 输入

### 3.1 配置查找顺序

绕组配置依次在 `options`、`options["winding"]`/`["winding_design"]`/`["design"]`、`project["winding"]`/`["winding_design"]`、`project["design"]`、`project` 根字典中查找；高优先级先命中。`options` 覆盖项目同名配置。

物理参数来源顺序：组配置（`group_cfg` 及其 `physical`/`coil`/`constraints`）→ `options`（根及 `winding*`/`physical`/`coil`/`constraints`）→ `project`（`winding*`、`design`、`physical`、`coil`、`stackup`、`geometry`、`operating_point`、`operating`、`requirements`、`constraints`、`inputs`、`parameters`、根字典）。

数值可为裸数字（SI），也可为 `{"value": ..., "unit": ...}`（兼容 `Param` 形状）。长度支持 `m/mm/um/µm/cm/mil`，频率 `Hz/kHz/MHz/GHz`，电流 `A/mA/kA`；键名后缀 `_mm`/`_khz` 等在不带单位字典时按后缀换算。

### 3.2 层序字符串（`layer_sequence` / `sequence` / `layer_order` / `spps` / 字符串型 `layers`）

- 紧凑符号串：`SPPS`、`PSSP`、`PSPS`、`SPS`、`PSP`、`PPPSSS`（block）、`PSSPSP`（partial）、`PSPSPSPS`（interleaved）等，任意长度 ≥2；支持 4/6/8/10/12/14/16 及扩展层数（>16 仅记录扩展假设，不拒绝；>32 无硬限制）。
- 默认符号：`P` → 原边 `primary`，`S` → 副边 `secondary`，`A` → 辅助 `auxiliary`。任意非法字符（如 `X`、小写、数字）→ `layer_sequence_valid` FAIL（`INVALID_LAYER_TOKEN`）。
- 分隔符形式（`,`、空格、`;`、`|`、`/`）：`"P1,S1,P2,S2"`，或自定义绕组符号（需在 `windings` 中声明 `symbol`/`id`）：`"PRI,SEC,PRI,SEC"`，紧凑写法 `"PRISECPRISEC"` 同样支持（按声明符号最长匹配）。
- 长度 <2 → `layer_sequence_valid` FAIL（`LAYER_COUNT_TOO_SMALL` / `NO_LAYERS`）；无原边或无副边 → `winding_sides_valid` FAIL（`MISSING_PRIMARY` / `MISSING_SECONDARY`）。
- **SPPS 等字符串只描述层序**，不决定串联/并联、过孔、抽头、同名端或整流拓扑。

### 3.3 显式层列表（`layers` / `layer_specs` / `explicit_layers`，列表形式）

每个元素可为字符串（层名）或字典：

| 字段 | 说明 |
|---|---|
| `name` / `id` / `layer` | 层名；缺省按 `P1/P2/S1/S2...` 生成，重名自动去重并报 `DUPLICATE_LAYER_NAME` |
| `side` / `winding_side` | `P/primary`、`S/secondary`、`A/auxiliary`（或中文 原边/副边） |
| `winding` / `winding_id` | 所属绕组 id/symbol；缺省按 side 映射 |
| `turns` | 匝数，默认 1（或绕组 `turns_per_layer`）；可 >1；非整数必须在 `fractional=True` 时才算合法假设 |
| `fractional` | 分数匝显式确认（`0.5` 且 `fractional=True` → WARN + UNVERIFIED 假设；未标 → FAIL） |
| `polarity` / `dot` | `+1`/`-1` 或 `dot: "start"/"end"`；`+1` 表示同名端在 `start_net`；两者同时给出冲突 → FAIL `POLARITY_CONFLICT` |
| `current_direction` / `direction` | `+1/-1` 或 `forward/reverse` 等；与拓扑推导方向冲突 → FAIL `CURRENT_DIRECTION_CONFLICT` |
| `start_net` / `end_net` | 显式网络名（可与端子名 `P_A`/`P_B`/`S_A`/`S_B`/`S_CT` 相同以连接端子） |
| `current_rms_a` | 该层显式电流（A，按 `start_net -> end_net` 为正）；全层提供时 MMF/Dowell 直接使用 |
| `copper_thickness_m` / `copper_thickness_mm` / `thickness_m` / `foil_m` | 层铜厚（可被全局物理参数覆盖默认） |
| `copper_width_m` / `copper_width_mm` / `width_m` | 层铜宽 |

同时给出 `layer_sequence` 与显式层列表时，会核对数量与逐层 side；不一致 → `SEQUENCE_LAYER_MISMATCH`。

### 3.4 绕组配置（`windings` / `winding_configs` / `winding_defs`）

支持列表或映射：

```python
"windings": {
    "P": {"connection": "series", "turns_per_layer": 1},
    "S": {"connection": "parallel", "turns_per_layer": 1, "expected_turns": 1},
}
# 或
"windings": [
    {"id": "P", "symbol": "P", "side": "primary", "connection": "series"},
    {"id": "S", "symbol": "S", "side": "secondary", "connection": "parallel"},
]
```

字段：`id`/`symbol`/`side`、`connection`/`wiring`/`topology`（`series|parallel|custom`）、`turns_per_layer`、`expected_turns`、`expected_polarity`/`polarity`/`dot_terminal`、`terminal_a`、`terminal_b`、`center_net`。
简写：`primary_connection` / `secondary_connection` / `primary_wiring` / `secondary_wiring` / `primary: "series"` / `secondary: "parallel"`，字典型 `connections: {"P": "series", "S": "parallel"}`，以及兼容实验配置形状的 `winding_connections: ("series", "parallel")`（依次为原边、副边）与 `project["winding"]["layers"]="SPPS"`。
全局 `expected_turns` 可为映射（按 winding id / symbol / side 名 / side code 匹配）；`expected_turns_ratio` / `turns_ratio_expected` 支持数字或 `"2:1"`。

### 3.5 显式接线（列表型 `connections` / `wiring` / `interconnects`）

每个元素支持：

| 写法 | 说明 |
|---|---|
| `{"from": "P1.end", "to": "P2.start", "type": "buried"}` | 焊盘/网络连接；`from/to` 可为 `"层名.end"/"层名.start"` 或网络名；`type` 可 `through/buried/blind/via` |
| `{"from_layer": "P1", "from_end": "end", "to_layer": "P2", "to_end": "start"}` | 同上显式字段 |
| `{"net_from": "P_A", "net_to": "P_J1"}` | 直接合并网络名 |
| `{"kind": "series", "layers": ["P1","P2","P3"], "type": "buried"}` | 依次 `P1.end -> P2.start`、`P2.end -> P3.start` |
| `{"kind": "parallel", "layers": ["S1","S2"]}` | 各层首端互联、末端互联 |
| `{"kind": "center_tap", "layers": ["S1","S2"], "net": "S_CT"}` | 把 `S1.end`、`S2.start` 与中心抽头网络相连 |
| `"P1.end -> P2.start"` | 字符串简写 |

- 某绕组被判定为“显式接线”（`connection="custom"`、层提供 `start_net`/`end_net`、或显式连接条目引用其层/端子）时，**不会**再自动生成串联/并联接线；缺失的连接会按实际图检查为开路。
- 若显式接线绕组的所有层均未提供网络名，且其连接图连通且恰好有两个自由端（链式两端或双节点并联图），两端会自动绑定到 `terminal_a`/`terminal_b`，并记录假设 `EXPLICIT_TERMINALS_BOUND`。
- 显式连接共享网络名（如 `start_net="S_CT"`）会被自动识别为网络合并，并生成 `net_join` / `series_link` / `parallel_tap` / `center_tap` 记录。

### 3.6 中心抽头与整流器

- `center_tap`: `True`/`"secondary"`/`{"enabled": true, "winding": "S", "net": "S_CT"}`；`"primary"` 或指定原边 → `CENTER_TAP_INVALID`。
- 自动模式（未显式接线）：要求目标副边层数为 ≥2 的偶数；前一半为 half A（`S_A -> S_CT`），后一半为 half B（`S_CT -> S_B`），每半按声明的 `series/parallel` 连接；记录 `CENTER_TAP_AUTO_SPLIT` 假设。奇数层 → `CENTER_TAP_INVALID`。总有效副边匝数 = 2 × 每半有效匝数。
- 显式模式：使用层网络/连接构建；`center_net` 默认 `<wid>_CT`（或配置 `center_tap.net`）；两半不对称 → `CENTER_TAP_ASYMMETRIC`，CT 网络未接通 → `CENTER_TAP_MISSING`。
- `rectifier`: `full-bridge`（别名 `full_bridge`/`全桥`）、`center-tap`（`center_tap`/`中心抽头`/`ct`）、`none`/缺省。非法值 → `rectifier_validity` FAIL（`RECTIFIER_INVALID`）；`center-tap` 但无中心抽头 → `center_tap_validity` FAIL（`CENTER_TAP_MISSING`）；中心抽头 + `full-bridge` → WARN（`CENTER_TAP_UNUSED_BY_FULL_BRIDGE`，仅提示未使用抽头）。

### 3.7 多组/多变压器（`groups`）

`options["groups"]`（或 `project["groups"]`）为列表，每项可含 `id`/`group_id`、`name` 及上述任意绕组/物理选项，组配置优先于顶层选项。组 id 重复自动加后缀。每组独立构建、独立检查、独立 Dowell 与网络命名空间（输出网络名/连接 id 加 `组id:` 前缀）。

### 3.8 物理参数

- 铜厚：`copper_thickness_m` / `_mm` / `_um` / `copper_thickness` / `foil_thickness_m` / `foil_m` / `thickness_m`
- 铜宽：`copper_width_m` / `_mm` / `_um` / `copper_width` / `foil_width_m` / `winding_width_m` / `conductor_width_m` / `width_m`
- 频率：`frequency_hz` / `operating_frequency_hz` / `freq_hz` / `fsw_hz` / `frequency_khz` / `frequency_mhz` / `frequency`
- 电流：`winding_currents_a`（映射，按绕组 id/side，**有符号**：正为流入端子 A/同名端）、`primary_current_rms_a` / `i_primary_rms_a` / `primary_load_rms_a`、`secondary_current_rms_a` / `i_secondary_rms_a` / `secondary_load_rms_a`（标量副边按幅值取负号，表示反向安匝）、层 `current_rms_a`
- 电阻率：`copper_resistivity_ohm_m` / `rho_ohm_m`（缺省用引擎 `COPPER_RHO_20_OHM_M` 并记假设）

## 4. 默认“教学连接方案”与假设

若只提供层序字符串（或层列表）而未提供任何接线选项：

1. 每层 1 匝（或绕组声明的 `turns_per_layer`）；
2. 原边默认 `series`，副边默认 `parallel`，辅助默认 `series`；
3. 串联绕组按层序首尾相接（`层k.end -> 层k+1.start` 的层间过孔，`type` 由跨越层序计算：内层到内层 `buried`、触顶或触底 `through`/`blind`）；
4. 并联绕组各层首端共网、末端共网（`parallel_tap`）。

记录在 `assumptions` / `assumption_codes`：

| code | 含义 |
|---|---|
| `LAYER_SEQUENCE_ORDER_ONLY` | 仅给层序且未给接线；生成教学默认接线，**不**声称由 SPPS 等字符串推导 |
| `DEFAULT_P_CONNECTION` / `DEFAULT_S_CONNECTION` / `DEFAULT_A_CONNECTION` | 对应侧连接方式取默认值 |
| `DEFAULT_TURNS` | 未给 `turns` 的层默认 1 匝/层 |
| `CENTER_TAP_AUTO_SPLIT` | 中心抽头按层序自动对半拆分 |
| `EXPLICIT_TERMINALS_BOUND` | 显式接线图无网络名时把两个自由端绑定到端子 A/B |
| `FRACTIONAL_TURNS_ASSUMPTION` | 分数匝为显式 UNVERIFIED 假设 |
| `LEGACY_GRAPH_SKIPPED` | 现有 `ConnectionGraph` 检查器不适用（中心抽头/分数匝/非整数匝/自定义显式接线） |

`source.semantics`：`spps_order_only_teaching_default`（只给层序）或 `explicit_layers_and_or_wiring`（有显式层/接线）。

## 5. 输出 Schema

### 5.1 顶层（单组）

`kind="winding_design"`、`schema_version="1.0.0"`、`model_version`、`status`、`ok`、`hardware_status="NOT_RELEASED"`、`sequence`/`layer_sequence`、`source`、`group_id`、`layers`、`connections`、`windings`、`mmf`、`equivalent`、`coil`/`summary`、`dowell`、`checks`、`warnings`、`assumptions`、`assumption_codes`、`input_issues`、`net_aliases`、`rectifier`、`ct_request`、`expected_turns_ratio`、`legacy_applicable`、`legacy_skip_reason`、`winding_meta`（供 `validate_winding_design` 重建检查的绕组元数据）、`groups`（含本组）、`provenance`。

多组时另有 `groups` 列表与聚合字段：`layers`（全局 `order` + `group_order` + `group`）、`connections`、`windings`（键 `组id:绕组id`）、`mmf.by_group`、`equivalent.groups`、`coil.groups`、`dowell.groups`、`checks`（附加 `group` 字段）。多组时 `groups[i]` 为权威设计，顶层为汇总；`validate_winding_design` 对多组逐组校验 `groups[i]`，单组校验顶层（`groups` 与顶层重复，校验以顶层为准）。

### 5.2 `layers[]`

| 字段 | 说明 |
|---|---|
| `group`, `order`（1 起）, `order_index`（0 起）, `group_order` | 层序/组内层序 |
| `name`, `side`（`P/S/A`）, `side_name`, `winding_id` | 身份 |
| `turns`, `fractional`, `fractional_requested` | 匝数与分数匝标记 |
| `start_net`, `end_net` | 层两端电气网络（已解析/合并后的规范名） |
| `current_direction`（±1）, `current_direction_input` | 拓扑推导的正向电流方向（相对 `start_net -> end_net`）与用户声明值 |
| `polarity`（±1）, `dot`（`start/end`）, `dot_net` | 同名端/极性；`+1` → 同名端在 `start_net` |
| `z_role` | `top` / `inner` / `bottom`（按层序） |
| `current_share`, `voltage_share`, `share_status` | 并联层电流份额（1/n）、电压份额；串联层电流份额 1、电压份额 `turns_i/总有效匝数`；中心抽头每半层电压份额按总有效匝数（如 2 半各 1 匝 → 0.5）。`share_status`: `EQUAL_SHARING` / `SERIES_PATH` / `SERIES_PATH_INFERRED` / `NOT_COMPUTED_CUSTOM` / `UNVERIFIED_UNBALANCED` |
| `interlayer_connection` | `{start: {...}|None, end: {...}|None, all_start: [...], all_end: [...]}`，元素含 `connection_id/type/kind/net` |
| `copper_thickness_m`, `copper_width_m`, `current_rms_a` | 物理输入（缺省 `null`） |

### 5.3 `connections[]`

`id`、`group`、`kind`（`series_link` / `parallel_tap` / `center_tap` / `net_join`）、`type`（`through` / `blind` / `buried` / `via`；由涉及层的最小/最大层序计算，触顶且触底 → `through`，仅触一端 → `blind`，全在内层 → `buried`；用户显式给出 `through/buried/blind` 时保留并写入 `explicit_type`）、`explicit_type`、`net_from`、`net_to`（合并后的网络名；同网络过孔两值相同）、`raw_net_from`/`raw_net_to`（显式网络名原始值）、`pad_from`、`pad_to`（`层名.end/start` 或网络名）、`layers`（涉及层名列表）、`winding_id`。

示例（4 层 SPPS 默认）：`P1->P2` 为 `series_link`、`type="buried"`、`layers=["P1","P2"]`；`S1/S2` 为两个 `parallel_tap`、`type="through"`、`layers=["S1","S2"]`。

### 5.4 `mmf`

| 字段 | 说明 |
|---|---|
| `basis` | `normalized_unit_primary_current`（默认筛选基准，原边 1 A rms，副边按安匝平衡派生）/ `explicit_winding_currents` / `derived_secondary_currents` / `explicit_layer_currents` |
| `primary_current_a`, `winding_currents_a`, `current_notes` | 采用的电流与来源说明 |
| `mode_used` | 非中心抽头为 `nominal`；中心抽头顶层镜像 `half_a` |
| `layers[]` | `order/name/side/winding_id/turns/polarity/current_direction/layer_current_a/signed_turns/mmf_at_turns/mmf_magnitude_turns/cumulative_before/cumulative_after/cumulative_magnitude_turns` |
| `cumulative_sequence` | 逐层累计 MMF（A-turn） |
| `zero_mmf_zones[]` | 累计 MMF ≈ 0 的位置：`after_layer/order/before_layer/cumulative_mmf` |
| `max_mmf_turns`, `max_mmf_after_layer`, `max_mmf_order` | 最大累计 MMF 幅值及其位置 |
| `final_cumulative_mmf`, `closes` | 末端累计与是否闭合（容差 `1e-9 * max(1, Σ|mmf_i|)`） |
| `modes`（仅中心抽头） | `half_a`（`S_A->CT` 导通，原边 +Ip）、`half_b`（`CT->S_B` 导通，原边 -Ip）两套完整结果；`nominal` 为终端电流模式 |

约定：`signed_turns = turns * polarity`；层电流 `i_se` 以 `start_net -> end_net` 为正；层 MMF = `signed_turns * i_se`。串联层电流份额 1，并联层份额 `1/n_parallel`。中心抽头模式下半匝电流由安匝平衡 `I_half = -Np_eff*Ip/N_half` 派生，使两模式均闭合。

### 5.5 `equivalent` 与 `coil`

- `equivalent`: `primary` / `secondary`（连接方式、层数、每层匝、`total_turns` 有效匝数、`layer_turns_sum`、`terminal_a/b`、`dot_terminal`、`path_signed_turns`、`connected`、`center_tap`、`series_layers`/`parallel_layers`）、`windings`（全部绕组）、`primary_connection`/`secondary_connection`、`primary_turns`/`secondary_turns`、`turns_ratio`（原边有效匝 / 副边有效总匝）、`turns_ratio_string`、`turns_ratio_half`（中心抽头时 Np / 每半匝）、`rectifier`、`rectifier_note`、`center_tap`、`dot_convention`。
  - 有效匝数：串联 = 各层之和；并联 = 单支路匝数；中心抽头 = 2 × 每半有效匝数（每半内部按其串联/并联规则）。
  - 并联不同匝数/反极性时设计为 FAIL，份额标 `UNVERIFIED_UNBALANCED`，不静默平均。
- `coil`: `layer_count`、`layers_per_winding`、`primary_turns`、`secondary_turns`、`turns_ratio`、`turns_by_winding`、`primary_connection`、`secondary_connection`、`copper_thickness_m`、`copper_width_m`（全层一致时给统一值，否则 `null` 并在 `per_layer[]` 保留每层值）、`per_layer[]`、`si_units=true`、`status`（`COMPLETE` / `PARTIAL_UNVERIFIED`）、`missing`。

### 5.6 `dowell`（可选 L1 解析）

- `status`: `COMPUTED`（经典 + 层解析均成功）/ `COMPUTED_CLASSICAL_ONLY`（仅经典 F_R）/ `UNVERIFIED`（缺输入）/ `FAILED`。
- `model_level="L1_ANALYTICAL"`、`model`、`solver_invoked=false`、`inputs`、`missing`、`assumptions`、`notes`。
- 必需输入：铜厚 >0、铜宽 >0、频率 >0、电流（`winding_currents_a` 或原/副边标量或全层 `current_rms_a`；只给原边标量且存在单副边时按安匝平衡派生副边并记假设；`normalized_unit_primary_current` 不算真实电流 → UNVERIFIED）。电阻率缺省用铜 20°C 默认并记假设。
- `classical`: `f_r`、`m_layers`（= 总铜层数，作为单一 block 的保守筛选）、`penetration_ratio`、`thickness_m`、`frequency_hz`、`rho_ohm_m`、`by_winding_block_f_r`、`label`；顶层便捷键 `classical_f_r`。
- `layer_resolved`: 调用 `foil_layer_sequence_loss`，按堆叠顺序与逐层电流（并联均分、串联全流、极性/方向计入；中心抽头用 `half_a` 模式），返回 `f_r_total`、`total_p_dc_w_per_m`、`total_p_ac_w_per_m`、`layers[]`（`order/name/i_rms_a/f_r/p_dc_w_per_m/p_ac_w_per_m/h_bottom_a_per_m/h_top_a_per_m`）；顶层便捷键 `layer_resolved_f_r`。
  - 含多匝/分数匝层（`turns != 1`）时不适用（`status="NOT_APPLICABLE"`），原因同现有 `to_foil_layers` 的 1-D 单匝薄片限制；此时仅经典 F_R。
  - 电流不满足 1-D 窗口闭合（`Σ I_layer/width != 0`）时层解析标 `UNVERIFIED` 并记录原因，整体退化为 `COMPUTED_CLASSICAL_ONLY`。
  - 零电流层（如中心抽头未导通半）的 `f_r` 序列化为 `null`。

## 6. 检查项（`checks[]`）

每项：`{name, status: PASS|WARN|FAIL, codes: [...], detail}`。任何 FAIL → 设计 `ok=false`、`status="FAIL"`。

| name | 失败/警告码与触发条件 |
|---|---|
| `layer_sequence_valid` | FAIL `NO_LAYERS` / `LAYER_COUNT_TOO_SMALL`(<2) / `INVALID_LAYER_TOKEN` / `DUPLICATE_LAYER_NAME` / `SEQUENCE_LAYER_MISMATCH` / `LAYER_SIDE_CONFLICT` / `INVALID_SIDE` |
| `winding_sides_valid` | FAIL `MISSING_PRIMARY` / `MISSING_SECONDARY` / `INVALID_SIDE` / `INVALID_CONNECTION` |
| `turns_valid` | FAIL `INVALID_TURNS`（≤0、非数值、NaN、bool）、`INVALID_TURNS_PER_LAYER` |
| `fractional_turns_policy` | 有分数匝且 `fractional=True` → WARN `FRACTIONAL_TURNS_ASSUMPTION`（并写 warnings/assumptions，标 UNVERIFIED）；分数匝未标 → FAIL `FRACTIONAL_TURNS_UNFLAGGED` |
| `turns_consistency` | FAIL `TURNS_MISMATCH`（层匝数与 `turns_per_layer` 不符；有效匝数与 `expected_turns` 不符；自动串联绕组有效匝数 ≠ 各层匝数和）、`TURNS_RATIO_MISMATCH`（与 `expected_turns_ratio` 不符） |
| `open_circuit` | FAIL `OPEN_CIRCUIT` / `MISSING_TERMINAL` / `FLOATING_LAYER_ENDPOINT`（无端子通路、孤立层/端点、端子悬空、中心抽头半路断开） |
| `cross_winding_short` | FAIL `PRIMARY_SECONDARY_SHORT` / `CROSS_WINDING_SHORT`（不同绕组共享网络；含别名/端子合并） |
| `shorted_turn_loop` | FAIL `SHORTED_TURN_LOOP`（闭合导电回路净匝数非零，含并联不等匝/反极性环）、`LAYER_SELF_SHORT`（同层 `start_net == end_net`）、`SHORTED_TERMINAL`（端子/中心抽头合并为同一网络） |
| `parallel_balance` | FAIL `PARALLEL_TURNS_MISMATCH` / `PARALLEL_POLARITY_MISMATCH` / `PARALLEL_CURRENT_DIRECTION_MISMATCH`（声明并联层或同网络对多支路不等匝/极性相反/方向冲突） |
| `dot_polarity` | FAIL `POLARITY_REVERSED`（整绕组与 `expected_polarity` 反号，含路径符号/中心抽头半）、`LAYER_POLARITY_MISMATCH`（部分层极性不一致）、`POLARITY_CONFLICT`（`polarity` 与 `dot` 冲突）、`INVALID_POLARITY`、`INVALID_DIRECTION`、`CURRENT_DIRECTION_CONFLICT` |
| `center_tap_validity` | FAIL `CENTER_TAP_MISSING`（`rectifier=center-tap` 但无抽头；抽头网络/半路未接通）、`CENTER_TAP_INVALID`（原边抽头、层数 <2 或奇数、无法对半、层未分配到半）、`CENTER_TAP_ASYMMETRIC`（两半有效匝数或符号不一致） |
| `rectifier_validity` | FAIL `RECTIFIER_INVALID`；WARN `CENTER_TAP_UNUSED_BY_FULL_BRIDGE`（有抽头但选全桥） |
| `mmf_window_balance` | PASS 累计 MMF 闭合；WARN `MMF_NOT_CLOSED`（显式电流不满足安匝平衡，未建模励磁电流） |
| `legacy_connection_graph` | 适配器调用 `check_winding_graph`：PASS/FAIL（FAIL 映射其 `TURNS_MISMATCH`/`POLARITY_REVERSED`/`SHORTED_TURN` 等码）；仅当整数匝 ≥1、纯串联/并联、无中心抽头、非分数匝、自动接线时出现；否则省略并记 `LEGACY_GRAPH_SKIPPED` 假设 |
| `dowell_1d_screening` | PASS `COMPUTED`；WARN `DOWELL_INPUTS_MISSING`（detail 含 `UNVERIFIED`）或 `DOWELL_LAYER_MODEL_NOT_APPLICABLE`（仅经典）；FAIL `DOWELL_CALCULATION_FAILED` |

> 每条检查在测试中都有正例（上述全 PASS 的 SPPS + 物理参数设计）与反例（WARN/FAIL）。

## 7. `validate_winding_design` 与 `winding_to_table`

- `validate_winding_design(design)`：
  - 从序列化层与 `winding_meta`/`windings` 重建拓扑，重新执行全部结构/连通/极性/并联/中心抽头/MMF 检查；可发现篡改匝数、极性、网络、期望匝数等。
  - 单组以顶层字段为准；多组逐组校验 `groups[i]` 并返回合并 `checks`（含 `group` 字段）与 `group_count`。
  - `dowell_1d_screening` 继承 `design`/组内 `dowell` 结果，不重新提取物理参数；修改物理输入后需重新 `design_winding`。
  - 非映射输入返回 `ok=false, status="FAIL"`。
- `winding_to_table(design)`：返回 `{columns, rows, row_count}`；`columns` 含 `group/order/name/side/winding_id/turns/fractional/start_net/end_net/current_direction/polarity/dot/dot_net/z_role/current_share/voltage_share/share_status/interlayer_start_type/interlayer_end_type`。

## 8. 示例

### 8.1 4 层 SPPS 仅给层序（教学默认，带明确假设）

```python
d = design_winding({}, {"layer_sequence": "SPPS"})
assert [l["name"] for l in d["layers"]] == ["S1", "P1", "P2", "S2"]
assert "LAYER_SEQUENCE_ORDER_ONLY" in d["assumption_codes"]
# P1: P_A -> P_J1, P2: P_J1 -> P_B, S1/S2: S_A -> S_B
# P1->P2 via: kind=series_link, type=buried (inner-inner)
# S1/S2 taps: kind=parallel_tap, type=through; normalized MMF cumulative [-1, 0, 1, 0]
```

### 8.2 显式接线 + 副边中心抽头 + 全/中心抽头整流

```python
d = design_winding({}, {
    "layer_sequence": "SPPS",
    "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
    "center_tap": True,
    "rectifier": "center-tap",
})
# S1: S_A -> S_CT (half A), S2: S_CT -> S_B (half B)
# equivalent.secondary.center_tap: turns_per_half=1, total_turns=2
# equivalent.turns_ratio=1.0, turns_ratio_half=2.0
# mmf.modes: half_a closes, half_b closes
```

### 8.3 显式层与显式接线（体现 SPPS 不决定接线）

```python
d = design_winding({}, {
    "layers": [
        {"name": "S1", "side": "S", "start_net": "S_A", "end_net": "S_B"},
        {"name": "P1", "side": "P", "start_net": "P_A", "end_net": "P_M"},
        {"name": "P2", "side": "P", "start_net": "P_M", "end_net": "P_B"},
        {"name": "S2", "side": "S", "start_net": "S_A", "end_net": "S_B"},
    ],
    "windings": {"P": {"connection": "custom"}, "S": {"connection": "parallel"}},
    "connections": [{"from": "P1.end", "to": "P2.start", "type": "through"}],
})
# 同一 SPPS 层序，通过 options 显式指定 P1->P2 过孔为 through（而非默认 buried）
```

或仅给连接列表（无网络名时两个自由端自动绑定端子）：

```python
d = design_winding({}, {
    "layers": [
        {"name": "P1", "side": "P"}, {"name": "P2", "side": "P"}, {"name": "P3", "side": "P"},
        {"name": "S1", "side": "S"}, {"name": "S2", "side": "S"},
    ],
    "windings": {"P": {"connection": "custom"}, "S": {"connection": "custom"}},
    "connections": [
        {"kind": "series", "layers": ["P1", "P2", "P3"], "type": "buried"},
        {"kind": "parallel", "layers": ["S1", "S2"]},
    ],
})
```

### 8.4 分数匝（显式假设）与 Dowell 可选计算

```python
d = design_winding({}, {"layers": [
    {"name": "P1", "side": "P", "turns": 0.5, "fractional": True},
    {"name": "S1", "side": "S", "turns": 1},
]})
# fractional_turns_policy WARN, assumption FRACTIONAL_TURNS_ASSUMPTION, ok=True

d = design_winding({}, {
    "layer_sequence": "SPPS",
    "windings": {"P": {"connection": "series"}, "S": {"connection": "parallel"}},
    "physical": {
        "copper_thickness_m": 0.0002, "copper_width_m": 0.01,
        "frequency_hz": 100000, "primary_current_rms_a": 10, "secondary_current_rms_a": 20,
    },
})
# dowell.status == "COMPUTED" (L1_ANALYTICAL), status == "PASS"
# 缺任一必需输入 -> dowell.status == "UNVERIFIED", dowell_1d_screening WARN
```

### 8.5 项目 requirements 单位字典

```python
project = {
    "winding": {"layer_sequence": "PSSP"},
    "requirements": {
        "copper_thickness_mm": {"value": 0.2, "unit": "mm"},
        "copper_width_mm": {"value": 10.0, "unit": "mm"},
        "frequency_khz": {"value": 100.0, "unit": "kHz"},
        "primary_current_rms_a": {"value": 5.0, "unit": "A"},
        "secondary_current_rms_a": {"value": 10.0, "unit": "A"},
    },
}
d = design_winding(project)
```

### 8.6 多组与校验

```python
d = design_winding({}, {"groups": [
    {"id": "T1", "layer_sequence": "SPPS"},
    {"id": "T2", "layer_sequence": "PSSP", "secondary_connection": "series"},
]})
v = validate_winding_design(d)
assert v["ok"] and v["group_count"] == 2
```

## 9. 局限与未验证项

- 仅拓扑/解析筛选；`NOT_RELEASED`，不得据此声称可制造、可绝缘或可上电。
- 不建模磁芯、气隙、端接/过孔电阻、漏感、寄生电容、邻近 3-D 电流拥挤、热；MMF 忽略励磁电流（显式电流不平衡时仅 WARN）。
- 分数匝无几何实现（需显式 `fractional=True` 并标 UNVERIFIED）。
- 中心抽头自动模式仅支持偶数副边层的对称拆分并假设两半交替导通；不对称/显式畸变会 FAIL。半匝电流在 `half_a`/`half_b` 模式下分别计算，不模拟重叠导通或死区。
- `check_winding_graph` 适配器仅覆盖整数匝、纯串/并联、无抽头、自动接线的常规设计；其余由内部图检查负责，并以 `LEGACY_GRAPH_SKIPPED` 明示。
- Dowell 结果为 L1 1-D 无限宽/正弦稳态/切向场近似，不含端部/过孔/边缘效应；`classical` 以总层数作为单 block 的保守筛选，不代表实际交错结构的精确铜损；多匝/分数匝层不做层解析；电流不闭合窗口时只保留经典 F_R 并标 UNVERIFIED/古典-only。
- `validate_winding_design` 不重新提取物理参数/Dowell 输入，Dowell 检查继承设计中的 `dowell` 结果；单组校验以顶层字段为准。
- 显式接线若中间网络未接任何端子/层会按实际图报开路；图检查基于网络合并模型，未建模过孔载流/几何间距。
