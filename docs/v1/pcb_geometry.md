# Studio V1 PCB 绕组几何自动生成与导出（`pcb_geometry.py`）

状态：研究/教学用途（离线、无求解器/RPC/网络） · 硬件始终 **NOT_RELEASED** · **非制造图**（不是 Gerber/DRC/绝缘/热/机械放行依据）。
实现：`src/planarmag/studio/pcb_geometry.py`；测试：`tests/test_studio_pcb_geometry.py`；示例输出：`artifacts/v1_studio/designs/T06-demo/`。

## 1. 稳定 API 与返回结构

```python
from planarmag.studio.pcb_geometry import generate_geometry, build_geometry

result = generate_geometry(project: dict, out_dir: str | Path | None = None, options: dict | None = None) -> dict
```

- `build_geometry` 是 `generate_geometry` 的别名（同一函数对象）。
- `out_dir=None`：不在磁盘写文件，返回内存 `geometry`、内联 SVG 字符串（`previews.inline`）与检查结果；`files == {}`。
- `out_dir` 给定：导出 `geometry.json`、`layers_top.svg`、`cross_section.svg`、`preview.png`（matplotlib 可用时）、`model.obj`、`checks.csv`，并在 `files` 中返回绝对路径、相对名、字节数与 SHA-256。
- 任何非法输入或几何不可行都返回结构化 **`FAIL`**（不抛异常给调用方）；几何检查不通过时 `ok=False, status="FAIL"`，输入错误时 `geometry=None`，过孔/间距等后置检查失败时保留 `geometry` 供诊断。
- 不调用 FEMM / Maxwell / PLECS / KiCad / 网络 / 子进程；`provenance.solver_invoked=false`。

返回体（snake_case，纯 JSON 可序列化，`json.dumps(..., allow_nan=False)` 可用）：

| 字段 | 说明 |
|---|---|
| `ok` | `status != "FAIL"` |
| `status` | `PASS`（无 WARN/FAIL）/ `WARN`（有默认假设或约束告警）/ `FAIL` |
| `hardware` / `hardware_status` | 恒为 `"NOT_RELEASED"`（`geometry.hardware` 同） |
| `geometry` | 几何对象（见 §4），含规范 JSON 的 `hash`（SHA-256） |
| `geometry_hash` | 与 `geometry.hash` 相同 |
| `files` | 导出文件句柄：`out_dir`、`geometry_json`、`layers_top_svg`、`cross_section_svg`、`preview_png`（可为 `None`）、`model_obj`、`checks_csv`、`relative`、`sha256`、`bytes`、`paths_abs`、`paths_rel_cwd` |
| `previews` | `layers_top_svg`/`cross_section_svg`（`out_dir=None` 时为内联字符串，否则为绝对路径）、`preview_png`（路径或 `None`）、`inline.{layers_top_svg,cross_section_svg}`（始终为 SVG 字符串） |
| `checks` | 检查列表：`{id, name, status: PASS|WARN|FAIL, codes, detail, ...}` |
| `check_counts` | `{pass, warn, fail, total}` |
| `warnings` | 告警文本（WARN/FAIL 检查摘要、构建告警、`ASSUMPTION:` 前缀的默认假设） |
| `assumptions` | 实际使用的缺省/教学假设列表（显式记录） |
| `options_resolved` | `shape/lead_style/layers/sequence/post_count/spacing/track_width_m` 等解析结果 |
| `provenance` | 来源、版本、`solver_invoked=false`、`validation_status="UNVALIDATED"` |

`FAIL` 返回体：`{ok:false, status:"FAIL", hardware:"NOT_RELEASED", geometry:null, files:{}, previews:{}, checks:[FAIL...], check_counts, warnings, assumptions, provenance}`。

## 2. 输入 schema

所有长度为 SI（m），角度 rad。`project` 为 Studio 项目字典；`options` 可覆盖同名/列出的几何选项（`options.geometry` 字典或 `options` 顶层键，例如 `shape`、`lead_style`、`post_count`、`corner_radius_m`、`clamp_track_width`）。`project["geometry"]`/`project["pcb_geometry"]`/`options["geometry"]` 可提供显式尺寸覆盖。核心输入来自 `projects/V1-STUDIO-DEMO/project.json`（演示工程），缺省值都会写入 `assumptions` 与 `warnings`。

### 2.1 磁芯 `project.core` 与几何覆盖

| 输入 | 说明 / 缺省 |
|---|---|
| `core.ae_m2`, `core.aw_m2`, `core.le_m`, `core.ve_m3`, `core.gap_m` | 必须为正有限数（`gap_m` 可为 0）；缺失时使用教学缺省并记入假设（`ve_m3 = Ae·le`）。`gap_m` 为集总中心柱气隙（教学表示）。 |
| `core.data_status`, `core.source`, `core.material`, `core.core_id`, `core.shape` | 透传到 `geometry.core`；`data_status="TEACHING_EXAMPLE_ASSUMPTION"` 会使 `core_geometry_assumptions` 为 WARN。 |
| `post_width_m`/`post_w_m`, `post_height_m`/`post_h_m` | 可选，显式磁柱尺寸；`post_w*post_h` 应等于 `Ae`，不一致时 `warnings` 提示并以显式尺寸为准。 |
| `post_aspect_ratio` | `post_w/post_h`，缺省 `0.8`；由 `Ae` 参数化推导 `post_w=sqrt(Ae·r)`、`post_h=sqrt(Ae/r)`（教学 E 型磁芯假设）。 |
| `window_width_m`/`win_w_m` | 可选；缺省 `Aw/post_h`（每侧窗口面积 = Aw）。显式值与 `Aw` 不一致时给出警告。 |
| `frame_m`/`leg_m` | 外框/磁腿条带厚度，缺省 `1.0 mm`。 |
| `core_width_m`/`core_w_m`, `core_depth_m`/`core_d_m` | 可选，覆盖外廓；显式 `core_depth_m` 小于所需绕组径向空间时报 `FAIL geometry_constructible`。 |
| `post_count` 或 `posts` | 缺省 1；`post_count=2/3...` 沿 x 排列相同绕组区域（教学简化：每柱相同匝数/线宽）；`posts` 可为 `[{"x_m":...}, ...]` 显式柱心。`post_pitch_m` 缺省为本地外廓宽 + 2 mm。 |

简化 E 型磁芯顶视表示（教学模型，非厂商尺寸）：外廓矩形 `outer`、中心柱 `post/posts`、左右两个磁窗 `windows`（每个面积 = `Aw`）、左右外框条带 `legs`/`yoke`、中心柱集总气隙 `gap`。`core_h`（磁芯高度）不建模，`core_height_m=null`；`plate_thickness_schematic_m=2 mm` 仅用于 3D/剖面示意。

### 2.2 绕组 `project.winding`

| 输入 | 说明 / 缺省 |
|---|---|
| `sequence`/`layer_sequence` | `"SPPS"` 或列表（P=原边，S=副边，A=辅助）；层序自顶向下 L1..Ln。缺失时按层数推导（4→SPPS，其余 S+P…+S）并记假设。 |
| `layers`/`layer_count` | 正整数；必须与 `sequence` 长度一致，否则 `FAIL layer_stack_valid`；0/负数/非整数/布尔/字符串均 `FAIL`。 |
| 层名 | 按每侧出现次序命名：`SPPS` → `S1,P1,P2,S2`（对应物理层 `L1..L4`）。 |
| 每层匝数 | 支持 `turns_per_layer` 映射/列表、`windings.{P,S,A}.turns_per_layer`（演示工程）、`primary_turns_per_layer` 等；缺省 1 或按 `primary_turns_total` 整除拆分（记假设）；必须为正整数，否则 `FAIL turns_valid`。 |
| `foil_thickness_m`/`copper_thickness_m` | 可为标量或按层映射，缺省 `70 um`；必须 > 0，否则 `FAIL copper_thickness_positive`。 |
| `foil_width_m`/`copper_width_m`/`track_width_m` | 可为标量/按层映射，缺省 `2.0 mm`；必须 > 0，否则 `FAIL copper_width_positive`。实际线宽会被窗口/占地约束裁剪并在 `warnings` 记录（见 §3）；`clamp_track_width=false` 时放不下直接 `FAIL geometry_constructible`。 |
| `current_direction`, `dot_polarity` | 按层 ±1，透传到层字段、端口极性与 `dot_marker`（+1 实心点，-1 空心点）。 |

几何选项（`geometry`/`options` 顶层）：

| 选项 | 缺省 | 说明 |
|---|---|---|
| `shape` | `"rect"` + 假设 | `rect` / `rounded_rect` / `racetrack` / `circle`（别名 square/stadium/round 等）。 |
| `spacing_m`（别名 `turn_spacing_m`/`copper_spacing_m`） | `0.25 mm` | 同层匝间距；必须 > 0（0/负 → `FAIL copper_spacing_positive`）。 |
| `dielectric_thickness_m`（别名 `layer_spacing_m`/`insulation_to_next_m`） | `0.20 mm` | 相邻铜层介质厚；必须 > 0（`FAIL dielectric_positive`）。 |
| `post_clearance_m`（`inner_clearance_m`） | `0.50 mm` | 铜内窗到中心柱间距。 |
| `edge_clearance_m`（`core_clearance_m`） | `0.40 mm` | 铜到磁芯窗口边/外框间距。 |
| `lead_protrusion_m`（`lead_space_m`） | `0.50 mm` | 出线超出最外层铜边缘的长度。 |
| `lead_style` | `"straight"` + 假设 | `straight`（矩形直出）、`taper`（梯形渐扩到 `port_width_m`，缺省 `min(2·lead_width, max(lead_width, 0.8·w))`）、`dual`（内端向下 + 外端向左侧出，双侧）、`none`（不出线，端口在端子处）。 |
| `lead_width_m`, `port_width_m` | `min(0.5 mm, 0.35·w)`；见上 | 可显式覆盖；非正 → `FAIL copper_width_positive`。 |
| `corner_radius_m` | `rounded_rect` 缺省 `min(0.4 mm, 0.5·min(a_in,b_in))` | `rounded_rect` 内窗圆角；必须 ≥ 0、≤ 内窗半宽且 ≤ `post_clearance_m`（否则角部对柱间距不足，`FAIL corner_radius_valid`）。`rect` 下忽略并告警。 |
| `straight_length_m`/`racetrack_straight_m` | `0.5·post_w` | `racetrack` 内窗直线段长度（≥0；0 退化为圆）。 |
| `board_margin_m` | `0.30 mm` | 板上/左/右/上边距（缺省假设）。 |
| `terminal_tab_m` | 自动：`block_h + 0.35 + 0.35 mm`（无过孔为 0） | 磁芯下边缘到板下边缘的端子/过孔凸台高度；显式值过小时过孔间隙检查会 `FAIL`。 |
| `min_copper_spacing_m`, `min_copper_width_m` | `0.15 mm`, `0.15 mm` | 研究规则阈值，低于阈值给 WARN（不声称制造规则）。 |
| `clamp_track_width` | `true` | 线宽超过可用径向空间时自动裁剪并告警；`false` 时 `FAIL`。 |
| `via_to_copper_clearance_m`, `via_to_core_clearance_m`, `min_board_edge_clearance_m` | `0.20 mm`, `0.20 mm`, `0.20 mm` | 过孔反焊盘到铜/磁芯/板边研究间隙。 |

### 2.3 过孔 `project.vias`（或 `options.vias`）

| 输入 | 说明 / 缺省 |
|---|---|
| `count` | 缺省 2（若未配置 vias 也会生成最小 2 过孔并记假设）；0 表示无过孔；负数/非整数 `FAIL`。 |
| `finished_diameter_m`, `plating_m`/`plating_thickness_m`, `length_m` | 缺省 `0.30 mm`, `25 um`, 板厚（`length_m` 仅记录/告警，不改变电镀几何）。 |
| `pad_diameter_m`, `antipad_diameter_m` | 缺省 `finished + 2×0.15 mm = 0.60 mm`、`pad + 2×0.10 mm = 0.80 mm`；`pad < hole` 或 `antipad < pad` → `FAIL via_config_valid`。 |
| `pitch_m` / `pitch_x_m`,`pitch_y_m`，`arrangement` | 缺省 `1.0 mm`；`rectangular` 或 `staggered`。自动排列为因子分解的行×列（自下而上放于底部端子/过孔凸台）。 |
| `layers` | 如 `"1-4"`/`"all"`/列表；越界会裁剪并告警。 |
| `positions_m` | 显式 `[[x_m, y_m], ...]`（或 `{x_m,y_m}` 列表）；优先于自动排列；与 `count` 不同时告警并以显式位置为准。非法坐标/越界/落在柱上由检查 `FAIL`。 |

## 3. 几何生成规则

1. **核心参数化**：由 `Ae` 与 `post_aspect_ratio` 得柱尺寸；由 `Aw/post_h` 得侧窗宽；`core_w = post_w + 2·win_w + 2·frame_m`。若存在 `constraints.max_footprint_m`，则在留出 `0.2 mm` 余量后约束 `core_d`，并据此裁剪可放下的最大线宽（超宽时裁剪+告警，否则 `FAIL`）。无约束时 `core_d = post_h + 2·(post_clearance + max_extent + lead_protrusion + edge_clearance)`。
2. **矩形螺旋**：调用既有 `geometry.spiral.SpiralSpec` + `generate_spiral_winding`（方形 90° 转角，每匝一个闭合多边形，匝间在底部左角共享切割缝；SpiralSpec 自身验证不自交/不重叠）。
3. **圆角矩形 / 圆形 / 跑道形**：使用通用圆角矩形原语（直线+圆弧折线，弧步长 2°）生成每匝一个 C 形环带多边形（底部左侧开口弧长 = 线宽+间距，铜内窗保持无铜）；相邻匝用短的 `winding_bridge` 多边形重叠两端实现串联，检查验证桥接点同时落在相邻环与桥内。环-环几何最小间距经验证 ≈ 设计间距 `s`（3% 容差用于弦逼近）。
4. **圆角半径约束**：`rounded_rect` 圆角半径必须 ≤ `post_clearance_m`，否则角部对柱间距会小于要求（`FAIL`）。
5. **出线**：外端始终可向下（或 `dual` 向左）引出；内端仅在 `turns==1` 时可通过开口同层向下出线，多匝层内端被外匝阻挡，端口作为同层焊盘/过孔落点（`has_same_layer_lead=false`），不伪造跨匝出线。多柱时每柱独立出线并标记 `post_index`。
6. **层叠 z**：L1 在顶层，z=0 为板中面；总厚 = Σ铜厚 + (n-1)·介质厚；每层记录 `z_m/z_top_m/z_bottom_m/thickness_m`，介质层 `D1..D_{n-1}` 连接相邻铜层（材料标为未知教学假设）。
7. **过孔/焊盘/反焊盘**：自动过孔阵列放于板底凸台（磁芯下方），复用 `geometry.via_array`（`ViaArraySpec`/`generate_via_array`/`check_via_layout`）；每过孔在每个连接层产生 pad 记录，输出 `finished/pad/antipad` 直径与 `connected_layers`（物理层名 `L1..Ln`）。
8. **多柱**：每柱生成相同绕组（各层带 `post_index`），外廓/板宽按柱心范围扩展；占地超限给 `FOOTPRINT_EXCEEDED` WARN。

所有坐标 SI 米，同时在多边形 `points_mm`、端口/过孔 `x_mm/y_mm`、各 bbox/厚度带 `*_mm` 展示字段。多边形逆时针、隐式闭合（末点不重复首点）。

## 4. `geometry` 对象结构

| 字段 | 内容 |
|---|---|
| `schema_version`, `kind="pcb_winding_geometry"`, `model_version`, `hardware`, `project_id`, `project_name` | 元数据；`hardware="NOT_RELEASED"`。 |
| `units`, `coordinate_system` | `length="m"`, `display="mm"`；x 右、y 上（出线朝 -y）、z 向上、原点为磁芯/柱中心。 |
| `shape`, `lead_style` | 解析后的形状与出线样式。 |
| `layer_stack` / `stackup` | `layer_count`, `sequence`, `winding_layers`, `layers_top_to_bottom`, `copper_layers`（name/winding_layer/side/z_m/z_top_m/z_bottom_m/thickness_m + mm 字段）, `dielectric_layers`, 总厚度, 板顶/底 z。 |
| `layers[]` | 每层 `name` (L1..), `order`, `winding_layer` (S1/P1..), `side`, `side_code`, `net`, `z_m`, `z_top_m`, `z_bottom_m`, `thickness_m`, `copper_thickness_m`, `track_width_m`, `spacing_m`, `turns`, `shape`, `lead_style`, `lead_width_m`, `port_width_m`, `current_direction`, `dot_polarity`, `dot_marker`, `polygons[]`, `ports[]`, `terminals[]`, `spiral`, `leads[]`, `polygon_count`, `bbox_m`, `units`。 |
| `polygons[]` | `polygon_id`, `kind`（`winding_turn` / `winding_ring` / `winding_bridge` / `lead`）, `role`（`winding`/`lead`）, `net`, `post_index`, `points_m`, `points_mm`, `area_m2`；环带另含 `ring_start_m/ring_end_m`，桥接含 `connects_turns/centerline_start_m/centerline_end_m`，出线含 `terminal`。 |
| `ports[]`（层内与顶层汇总） | `port_id`, `layer`, `side`, `post_index`, `terminal` (`inner`/`outer`), `x_m/y_m(x_mm/y_mm)`, `polarity`, `dot`, `current_direction`, `lead_style`, `has_lead`, `has_same_layer_lead`, `terminal_m`。 |
| `terminals[]`, `leads[]` | 端子中心线坐标与出线记录（`terminal_m`, `port_m`, `width_m`, `port_width_m`, `protrusion_m`）。 |
| `vias[]` | `via_id`, `net`, `x_m/y_m`, `finished_diameter_m`, `pad_diameter_m`, `antipad_diameter_m`, `plating_thickness_m`, `barrel_length_m`, `configured_barrel_length_m`, `z_top_m/z_bottom_m`, `connected_layers`, `row/col`, `placement`（`auto_terminal_tab`/`explicit_positions`）。 |
| `pads[]` | `pad_id`, `via_id`, `layer` (L1..), `winding_layer`, `x_m/y_m`, `diameter_m`, `antipad_diameter_m`, `z_m`, `thickness_m`, `net`, `kind="via_pad"`。 |
| `core` | `shape/core_id/material/data_status/source`, `ae_m2/aw_m2/le_m/ve_m3/gap_m`, `gap{...}`, `outer`, `post`, `posts[]`, `yoke`, `legs[]`, `windows[]`, `frame_thickness_m`, `winding_region_local`, `plate_thickness_schematic_m`, `core_height_m=null`。 |
| `board` | `outline_m/outline_mm`（矩形含底部端子/过孔凸台）, `bbox_m`, `width_m/depth_m`, `margin_m`, `terminal_tab_m`, `area_m2`。 |
| `overall_bbox_m` / `overall_bbox_mm` | `x_min/x_max/y_min/y_max/z_min/z_max/width/depth/height`（m 与 mm 两套，`*_mm` 后缀）。 |
| `assumptions`, `warnings` | 构建阶段假设与告警（与顶层合并去重前）。 |
| `hash`, `hash_algorithm="sha256"`, `hash_scope` | 对去除 `hash/hash_algorithm/hash_scope` 后的 `geometry` 做规范 JSON（`sort_keys=True, separators=(",",":"), ensure_ascii=False, allow_nan=False`）的 SHA-256；同输入逐字节确定。 |

## 5. 检查项（`checks`）

所有检查级别为 `PASS` / `WARN` / `FAIL`；有 FAIL 时 `ok=false, status="FAIL"`，有 WARN 时 `status="WARN"` 但 `ok=true`。

| id | FAIL 条件（部分） | WARN 条件 |
|---|---|---|
| `layer_stack_valid`, `turns_valid`, `input_valid` | 层数非正整数/序列非法或长度不符、匝数非正整数、磁芯参数非法（NaN/负等） | — |
| `copper_thickness_positive`, `copper_width_positive`, `copper_spacing_positive`, `dielectric_positive`, `corner_radius_valid`, `edge_clearance_valid`, `lead_valid` | 铜厚 ≤0、线宽/出线宽 ≤0、间距 ≤0、介质 ≤0、半径为负/超内窗/超柱间距、间隙为负 | — |
| `shape_valid`, `lead_style_valid`, `core_input_valid`, `board_input_valid`, `via_config_valid` | 未知形状/出线样式、磁芯/板参数非法、过孔参数非法（pad<hole 等） | — |
| `polygon_self_intersection` | 任一铜多边形顶点 <3、非有限、面积 ≤0 或自交 | — |
| `winding_continuity` | 圆角/跑道/圆形多匝环缺少桥或桥接点不在相邻环/桥内（开路） | — |
| `copper_width_min` | 观测线宽 ≤0 | 最小线宽/出线宽 < 研究阈值（缺省 0.15 mm） |
| `copper_spacing` | 几何匝间距比设计间距小 > max(3 um, 3% s) | 设计间距 < 研究阈值（缺省 0.15 mm） |
| `copper_to_core_clearance` | 铜到中心柱 < `post_clearance` 或铜越出磁芯窗口/外框（超出容差） | — |
| `interlayer_clearance` | 相邻层 z 重叠或介质未填满/厚度 ≤0 | — |
| `ports_valid`, `ports_connected`, `lead_clearance` | 端口数/坐标/板内越界异常、端口未落在铜上、出线与异柱铜或其他出线重叠/过近 | — |
| `via_config_valid`, `via_array_spacing`, `via_board_bounds`, `via_to_copper_clearance`, `via_to_core_clearance` | 过孔参数矛盾；孔/焊盘/反焊盘间距不足；过孔或反焊盘越出板/板边间隙不足；反焊盘到任意层铜 <0.2 mm；过孔落在柱/框上或间隙 <0.2 mm | — |
| `footprint_constraint`, `height_constraint` | — | 板外廓最大边 > `constraints.max_footprint_m`；PCB 叠层厚 > `constraints.max_height_m`（只算 stack，不含磁芯半高） |
| `geometry_constructible` | 螺旋不可行（窗口/占地不足、裁剪关闭仍放不下、匝数过多重叠、自交） | — |
| `core_geometry_assumptions` | — | 使用了缺省值/教学假设或 `core.data_status="TEACHING_EXAMPLE_ASSUMPTION"` |
| `hardware_not_released`, `input_valid`, `export_files` | 导出 I/O 失败（`export_files` FAIL） | — |

## 6. 导出文件

| 文件 | 内容 |
|---|---|
| `geometry.json` | `geometry` 完整对象（含 `hash`、`layers`、`stackup`、`core`、`vias`、`pads`、`ports`、`bbox`、`units`），`allow_nan=False`，确定性缩进 JSON。文件 SHA-256 记录在 `files.sha256["geometry.json"]`；`geometry.hash` 是几何规范哈希（非文件哈希）。 |
| `layers_top.svg` | 每层独立俯视子图（原边橙/副边蓝/辅助绿、层名/匝数/线宽/铜厚/z、端口、同名端实心/空心点、磁芯外廓/柱/窗/腿、过孔反焊盘/焊盘/孔、比例尺）+ 全部铜层叠色总览（含板宽/板深/磁芯宽标注、柱尺寸、气隙、图例、哈希）；图内英文标签，含 "HARDWARE NOT_RELEASED / NOT A FABRICATION DRAWING"。 |
| `cross_section.svg` | 示意剖面（非按比例）：板介质/各铜层（按侧着色）、磁芯上下板与中心柱、中心柱气隙、投影过孔孔/焊盘、层叠表与核心/过孔信息、尺寸线；图内英文标签与安全声明。 |
| `preview.png` | matplotlib Agg 渲染（14.6×8.2 in @150 dpi = 2190×1230 px ≥1600 px）：左侧俯视叠层+图例，右侧剖面示意（铜层/介质/磁柱/气隙/过孔投影）。matplotlib 不可用时不写该文件、`files.preview_png=null`、给出 WARNING 文本，其余导出仍完成。 |
| `model.obj` | 简化 3D（单位 mm，注释说明）：每层铜多边形挤出（耳切三角化 + 侧壁）、带磁柱开孔的介质板、磁芯上下板/上下柱、过孔铜柱与各层焊盘盘片；`o` 对象名与 `# material:` 注释（copper/ferrite/dielectric）、`# geometry hash`、`# hardware: NOT_RELEASED`。通用 OBJ 查看器可打开，仅用于可视化。 |
| `checks.csv` | 列 `id,name,status,codes,detail`，包含全部检查（含 `export_files`）。 |

`files` 中的 SHA-256 与字节数按最终写入内容计算；同输入同输入选项导出到不同目录时所有文件内容（包括 `checks.csv`）逐字节相同（`out_dir` 仅出现在 `files`/`export_files.out_dir`，不进入图内文字或 CSV detail）。

## 7. 限制与未声明范围（重要）

- **研究/教学几何，非制造图**：不输出 Gerber/ODB++/KiCad 封装，不做蚀刻补偿、阻抗、载流温升、电压爬电/电气间隙、绝缘耐压、钻孔纵横比、板厂工艺 DFM/DRC 认证；所有硬件状态为 `NOT_RELEASED`。
- **磁芯几何是简化教学模型**：仅由 `Ae/Aw/le/gap` 参数化生成顶视矩形/中心柱/侧窗/外框条带，不是任何厂商 E 型磁芯尺寸；顶视“窗口/腿/轭”为示意而非精确磁路截面；磁芯高度、夹持、I 片、研磨气隙机械公差均未建模。
- **电连接是几何示意**：多匝矩形层匝间共享 SpiralSpec 切割缝；圆角/跑道/圆形层用环+重叠桥接实现同网连续；多匝层内端不画同层跨匝出线（作为焊盘/过孔落点）；过孔阵列默认放在板底凸台，未声明其与特定端子/层的电气网络（`net="VIA_ARRAY"`）；默认假设（介质材料、板边距、过孔焊盘/反焊盘、出线尺寸、间距规则阈值）均为研究缺省，不能当作工艺规范。
- **圆角/圆弧为折线逼近**：弧步长 2°，几何间距/间隙按弦逼近验证（容差 3% 间距或 3 um）；极细线宽/极小半径可能因折线逼近产生细节偏差或不可行。
- **阵列与多柱限制**：多柱时每柱绕组参数完全相同、沿 x 等距/显式排列，不建模柱间磁耦合或交错绕组；过孔自动排列为简单矩形/交错阵列，未自动避让异形板。
- **OBJ/预览仅可视化**：材质仅注释（未导出 .mtl），剖面 z 轴示意放大，过孔在剖面中为投影显示；PNG 依赖本机 matplotlib（缺失时跳过并告警）。
- **确定性边界**：哈希基于几何字典规范 JSON，不包含检查/文件路径/时间；相同 Python 浮点运算与输入下确定；若调用方修改 `project/options` 或默认常量，哈希随之改变。

## 8. 示例

```python
import json
from planarmag.studio.pcb_geometry import generate_geometry

project = json.load(open("projects/V1-STUDIO-DEMO/project.json", encoding="utf-8"))
res = generate_geometry(project, out_dir="artifacts/v1_studio/designs/T06-demo")
assert res["hardware"] == "NOT_RELEASED"
print(res["ok"], res["status"], res["check_counts"], res["geometry_hash"])

# 圆形 2 匝 + 双侧出线 + 双磁柱示例
res2 = generate_geometry(project, options={"shape": "circle", "lead_style": "dual", "post_count": 2})
```

离线测试：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
python -m unittest tests.test_studio_pcb_geometry -v
```
