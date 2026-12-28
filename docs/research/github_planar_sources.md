# GitHub 平面变压器 / 平面磁件开源资料调研（只读）

- **调研日期**：2026-12-28（UTC 查询；`pushed_at` 为 GitHub API 返回值）。
- **方法**：仅通过 GitHub REST API 只读访问仓库元数据（`/repos`、`/commits`）、`git/trees?recursive=1`、`contents`/raw 文件内容；**未克隆、未安装、未运行**任何被调研仓库的代码或测试；**未复制任何代码/数据**进入本仓库。表格中的 SHA 为本次实际读取文件内容或读取提交列表时对应的 commit。
- **证据边界**：下文的“能力/结果”均来自所列 commit 的 README、文档或源码文本；作者自述的精度、DRC、验证结果**未经本会话复现**。许可证以仓库 `LICENSE*` 文件与 API `license` 字段为准；标注“仅 API”者未逐字读许可证文件。
- **关联路线**：`docs/roadmap/roadmap.md` V0.2（绕组几何生成）、V0.6（KiCad 自动工程生成）、V0.7（多目标优化与实验反馈）；`AGENTS.md` §2（统一协议优先、几何/求解器解耦）、§3（SI 内部单位、L0–L4 溯源）。

## 1. 核心候选仓库一览（已实际检索并核对）

| # | 仓库 | 许可证 | 默认分支 | 最近 pushed | 本次查看 commit | 直接复用判断 |
|---|---|---|---|---|---|---|
| 1 | [dzimmanck/python-planar-magnetics](https://github.com/dzimmanck/python-planar-magnetics) | Apache-2.0（已读 LICENSE；setup.py 标注 Apache） | main | 2025-05-05T16:14:55Z | `1626c2940d6432e4818d3516cea5c1e323ef0b11` | 可后续引入（保留 LICENSE/NOTICE、注明修改）；代码为 v0.1.6 Alpha，最后推送 2025-05 |
| 2 | [upb-lea/kicad_planar_winding_generator](https://github.com/upb-lea/kicad_planar_winding_generator) | MIT（已读 LICENSE，© 2025 Paderborn University - LEA） | main | 2026-07-22T00:55:12Z | `527b2a225ed1987dcb38fd09c97043b79a764d82` | 可后续引入（MIT 归属）；KiCad 7/8/9 pcbnew 插件 |
| 3 | [jonahsaunders/planar-studio](https://github.com/jonahsaunders/planar-studio) | MIT（已读 LICENSE，© 2026 Jonah Saunders） | main | 2026-12-25T02:18:29Z | `e3ac18772a52aea8a5be1343e3c0fca703572d37` | 可作设计参考；少量 JS 模型（如孔隙率修正 Dowell）若引入须 MIT 归属并核对 vendored 库许可证 |
| 4 | [Power-Supply-Manufacturers-Association/MAS](https://github.com/Power-Supply-Manufacturers-Association/MAS) | Apache-2.0（已读 LICENSE.md；schema 含 SPDX Apache-2.0） | main | 2026-12-26T23:59:22Z | `943e049fd51f17c55aaf1052dff1176b2cd43d5f` | 适合作为外部交换/校验 schema 与数据源；保留归属，导入 `data/*.ndjson` 前另核对数据来源 |
| 5 | [OpenMagnetics/MKF](https://github.com/OpenMagnetics/MKF) | MIT（已读 LICENSE.md，© 2023-2026 OpenMagnetics） | main | 2026-12-27T23:12:36Z | `77c5c1149ac61f7981189b4bdfab683e1567d0b4` | 架构/模型目录参考为主；C++ 引擎不建议直接搬入 Python 平台，PyMKF 对照未评估 |
| 6 | [Sunidhi-Satika/Planar_Transformer](https://github.com/Sunidhi-Satika/Planar_Transformer) | **无许可证**（API `license=null`，根目录仅 README/THERMAL_REPORT/.gitignore） | main | 2026-12-07T10:32:00Z | `2c30093df581b1f131aecf438c26b0724dc02987` | **禁止复用代码/数据**，仅记录链接与方法学思路 |

## 2. 扩展检索到的相关仓库（同样已读取 README/文件）

| # | 仓库 | 许可证 | 默认分支 | 最近 pushed | 本次查看 commit | 定位与复用判断 |
|---|---|---|---|---|---|---|
| 7 | [AskStr/kicad_CoilForge_plugin](https://github.com/AskStr/kicad_CoilForge_plugin) | **GPL-3.0**（已读 LICENSE；API 显示 NOASSERTION/Other） | main | 2026-09-06T14:32:54Z | `1df40922a4755c7a0565218ee24ac42a641351c4` | KiCad 6–10.99 线圈/平面电机绕组生成器（legacy pcbnew + IPC 双入口）；GPL，不复制代码，仅记录链接与思路 |
| 8 | [erichVK5/PlanarTransformerWindingGenerator](https://github.com/erichVK5/PlanarTransformerWindingGenerator) | **GPL-2.0**（API） | master | 2015-07-06T15:35:44Z | `c8ec6d93f161423f4ff6e1642e1140e7d7caedca` | 2015 年 Java CLI，输出 gEDA 或 KiCad legacy 模块；GPL + 老旧格式，仅历史参考，不复制 |
| 9 | [otvam/magnetic_components_toolbox_matlab](https://github.com/otvam/magnetic_components_toolbox_matlab) | BSD-2-Clause（已读 LICENSE.md，© 2021 Thomas Guillod） | master | 2025-06-20T02:48:48Z | `999d125e6bddd835c3e405ace3bce089dd8e3cb6` | MATLAB 磁件建模/优化工具箱（非平面专用，U/C/E 磁芯、圆形/利兹线）；README 自标 unmaintained；BSD-2 兼容，仅为方法参考 |
| 10 | [jonahsaunders/planar-coil-studio](https://github.com/jonahsaunders/planar-coil-studio) | MIT（API 仅元数据） | main | 2026-09-06T21:42:39Z | `5e400d5dd00a2b2e6b38a30d958806b8ef263121` | 单文件 HTML 的 PCB 线圈设计器（7 种绕组族、Neumann/GMD 电感、导出 KiCad/SVG/DXF/JSON）；MIT，可参考/归属复用 |
| 11 | [JohnAtMorlock/kicad-pcb-magnetics](https://github.com/JohnAtMorlock/kicad-pcb-magnetics) | MIT（API 仅元数据） | main | 2026-12-25T13:08:33Z | `208a79489a2ba72296f2033d8a19f99e55ad7ccf` | KiCad 10 插件：平面电感/变压器设计、Pareto 扫描、导出 footprint/board/SPICE/求解器 deck；仅读 README，新建 Alpha 仓库，未验证 |
| 12 | [kform-danish-office/Kicad-Planar-Magnetics-generator](https://github.com/kform-danish-office/Kicad-Planar-Magnetics-generator) | MIT（API 仅元数据） | main | 2026-06-18T20:31:11Z | `0c5006c416f223328f9c4fefe7b430c93512e7a4` | Python `planarmag`：不依赖 pcbnew 直接写 `.kicad_pcb` s-expr，含 Ferroxcube/IEC-62317 平面 E 磁芯与线绕转平面功能；仅读 README，README 自述经 KiCad 10 `kicad-cli` 校验（未复现） |

## 3. 重点仓库细读

### 3.1 dzimmanck/python-planar-magnetics（Apache-2.0，commit `1626c294`）

- **代码结构**（40 个文件）：`planar_magnetics/geometry.py`、`kicad.py`、`materials.py`、`creepage.py`、`smoothing.py`、`utils.py`、`cores/cores.py`、`windings/{windings.py,spirals.py,single.py}`、`inductors/cffc.py`、`transformers/transformers.py`；测试 `tests/test_{geometry,kicad,spirals}.py`（未运行）。`setup.py`：version 0.1.6，`install_requires=["ezdxf>=0.17.2"]`，Python ≥3.8。
- **几何层**（`geometry.py`）：`Point`、`Arc`、`Polygon` 数据类。`Arc` 由 center/radius/start_angle/end_angle 派生 start/mid/end 与 DXF 用 `bulge`，提供 `interpolate(max_angle=π/36)` 折线化、`to_poly_path()` 真弧路径；`Polygon.__str__()` 直接输出 KiCad s-expr `(fp_poly(pts…)(layer …)(width …)(fill solid)(tstamp …))`，并支持 mirror/rotate 与基于 ezdxf 的 DXF 导出（`windings.py::Winding.to_dxf`）。
- **KiCad 导出**（`kicad.py`）：`Pad`(TH/SMD)、`Via`、`Reference`、`Value`、`Footprint` 各自 `__str__` 拼 s-expr；`Footprint` 默认 `(version 20211014) (generator python_planar_magnetics)`，导出对象是 **footprint（`.kicad_mod`）而非整板 `.kicad_pcb`**。`inductors/cffc.py` 注释明确：footprint 内不允许 via，因此把过孔条转换成通孔焊盘（`Via.to_pad()`）。
- **螺旋绕组**（`windings/spirals.py`）：`Spiral(inner_radius, outer_radius, num_turns, spacing, layer="F.Cu", radius=0, at, rotation)`。各匝半径按几何级数分配 `r_i = (r_in^(N-i) · r_out^i)^(1/N)`（注释引用 Knabben 等 ETH 论文 Electronics 10, 02158 式 10，意在用变线宽降低总电阻）；由多段 `Arc` 拼成单匝多边形，`radius>0` 时调用 `smooth_polygon` 倒角；断言最小线宽 `> 2×圆角半径`。
- **单匝/过孔条/完整 CFFC 电感**（`windings/single.py`、`inductors/cffc.py`）：`TopTurn/BottomTurn/InnerTurn` 用圆弧+缺口构造单层单匝，`ViaStrip` 沿内圆弧排布过孔；`Cffc(inner_radius, outer_radius, number_turns, voltage, classification=B4)` 由 `creepage.calculate_creepage()` 查表（`CREEPAGE_TABLE` + >500 V 的每伏外推表）确定间隙，`number_layers = number_turns + 1`，顶层 `F.Cu`、底层 `B.Cu`、内层 `In{n}.Cu`，`to_kicad_footprint()` 输出 `.kicad_mod`（含 Core 切割轮廓 `Core.create_pcb_cutouts()`）；可选 FreeCAD 导出 STEP（需本机 FreeCAD，未测试）。
- **变压器**（`transformers/transformers.py`）：`Transformer(inner_radius, outer_radius, stackup=[(layer, turns, spacing),…], core_to_edge, trace_to_edge, core_to_pcb, board_thickness, opening_width, gap)` 为每层生成一个 `Spiral` 并生成圆中柱 Core 与 footprint。README 自述目前仅支持把 CFFC 电感生成为完整器件，更复杂的高匝数电感/变压器支持属后续计划；未看到层间过孔连接、绕组连通性/极性校验或网络表。
- **DCR 估算**（`windings/windings.py`、`utils.py`、`materials.py`）：
  - `Winding.estimate_dcr(thickness, temperature=25, material=COPPER)`：`rho = material.get_resistivity(T)`，其中 `Conductor.get_resistivity = resistivity·(1 + α·(T−25))`；对每匝累加 `dcr_of_annulus(thickness, r0, r1, rho)`。
  - `utils.dcr_of_annulus = 2e3·π·ρ / (t·ln(r_o/r_i))`、`dcr_of_sheet = 1e3·L·ρ/(w·t)`、`weight_to_thickness = 35e-3·oz`。**单位约定混用**：数值上半径/厚度按 mm、结果按 Ω，但 docstring 把 `weight_to_thickness` 写成 meters；`spirals.py` 的 `__main__` 示例又用 `110e-3` 这种 m 量级坐标。引入前必须统一到 SI 并重推系数。
  - `cffc.Winding.estimate_dcr(thicknesses)` 只对 `self.turns` 逐匝调用 `estimate_dcr` 并把 `rho` 直接作为 `temperature` 参数传入；**docstring 写“加上匝间过孔电阻”，本次读到的代码未见过孔项**。
  - 常量 `COPPER = Conductor(1.68e-8, 0.0038)`（参考 25 °C），与 PM-DOS 现用的 `ρ20 = 1.724e-8` 不同，不可静默替换。`materials.N96` 的损耗表是占位值（1…6），`Ferrite.get_loss_density` 抛 `NotImplementedError`。
- **结论**：最贴合 PM-DOS 的**几何原语 + KiCad s-expr + 逐匝 DCR** 参考实现；许可证兼容，但停留在 Alpha，缺完整变压器互连/DRC/单位规范，只适合“借鉴结构或小范围引入并重写单位层”。

### 3.2 upb-lea/kicad_planar_winding_generator（MIT，commit `527b2a22`）

- **插件结构与能力**：`planar_winding_plugin/` 内 `winding_gui.py`（wx 对话框）、`winding_action_plugin.py`、`winding_drawing.py`、`winding_functions.py`、`rectangular_windings.py`（尖角）、`rounded_windings.py`（圆角）；另有独立的 `via_plugin/place_vias.py`（水平/垂直过孔阵列放置）。README 声明支持 KiCad 7/8/9。
- **绕组几何参数**（`winding_gui.py::ParamsDialog.get()` 返回的 dict，界面单位 mm，插件内再转 KiCad nm 整数）：
  `cx_mm, cy_mm`（绕组/磁芯柱中心）、`sx, sy`（矩形磁芯窗口内宽/内高）、`r`（圆角半径，尖角时置 0）、`cin`（Turn-Core，首匝到磁芯柱间隙）、`w`（线宽）、`sp`（Turn-Turn 匝间距）、`n`（匝数）、`corner_type`（`Rounded Corner`/`Right Angled`）、`start`（0=Left-Top，1=Left-Center，2=Left-Bottom）、`layer_name`（GUI 选项硬编码 `F.Cu, B.Cu, In1.Cu…In4.Cu`）、`mirror_x, mirror_y`。界面默认值：clearance 0.30、线宽 0.25、匝间距 0.25、turns 6、磁芯窗口 20.0×16.0、半径 0.5。
- **绘制方式**：圆角绕组用 `PCB_TRACK` + 90° 圆弧（`rounded_windings.py`，`create_left_{center,top,bottom}_rounded`）；尖角绕组用填充多边形（`rectangular_windings.py`，`create_left_*_sharp`）。`winding_functions.py` 提供 `arc_points_from_center`（start/mid/end 三点弧，注意 KiCad 板坐标 0°=+X、90°=+Y 向下）、`transform_point`（绕中心镜像）、`layer_id`。
- **几何校验**：`validate_rounded_corner_core_clearance(r_corner, clearance)` 用 `√2·r ≤ r + clearance` 判断内圆角是否侵入矩形磁芯角，超限时给出 `r_max = clearance/(√2−1)` 及提示。
- **结论**：参数集可直接作为 PM-DOS 矩形/跑道型绕组的字段清单与圆角约束式（MIT，可归属复用）；注意它是 pcbnew 进程内插件（依赖 `pcbnew`/`wx`），与 PM-DOS 现有 headless 适配器路径不同，且 GUI 层枚举只到 `In4.Cu`，不适合直接照搬到多层自动生成。

### 3.3 jonahsaunders/planar-studio（MIT，commit `e3ac1877`）

- **形态**：KiCad 9.0.1+ 扩展（PCM 安装包，README 标注 v2.0.2 preview），JS 前端 + Python 后端：`web/js/engine/*`（如 `coil.js`、`coilgeom.js`、`transformer.js`、`transformer-physics.js`、`winding-design.js`、`winding-stack.js`、`exporters.js`、`gerber.js`、`boardcheck.js`、`studies.js`）、`web/js/ws/transformer.js`、`planar_studio/{app.py,server.py,kicad_link.py,drc.py,solvers.py,store.py,patch_solver.py}`、`types/*.ts`、`tests/`（含 `test_drc.py`、`test_kicad_link.py`、`test_transformer_stack.py` 等，未运行）。仓库共 6207 个 blob，多为示例与截图。
- **模型边界声明**（`docs/engineering-models.md`、`web/js/engine/transformer-physics.js` 文件头）：自述为一阶平面电流片估算，SI 内部单位，适用域为谐振以下薄同心绕组叠层，**不是场求解器**；电感为三维细丝路径的部分电感求和（Neumann+GMD 核、Grover 自感项，用 Mohan 公式交叉校验）；交流电阻为 Dowell 加孔隙率修正 `η = w/(w+s)`（JS 注释为径向铜填充修正）；漏感为场能积分 `μ0·l/b·∫H(z)H(z)ᵀdz`；层间电容为平板电容加 1/3 能量因子；匝间电容按共面微带/边缘估算。
- **工作流与证据语义**（`docs/transformer-design.md`）：名义工况与“Experiment override”分离；Verify 报告状态为 **Pass / Fail / Unknown / Outdated**，公差/包络/物理板叠层变化会使受影响报告失效（Outdated），缺数据保持 Unknown 而非 Pass；最多 16 个命名工况、搜索/验证最多选 8 个；包络检查最多 81 点（明确“网格采样不是连续最坏情况证明”）；制造公差研究对铜厚、层间距、AL 采样并固定随机种子，标注为“条件模型良率，非实测制造良率”；原型测量支持开/短路 CSV 与单端口 Touchstone，最多 24 条测试/12 个拟合并保留基线。
- **PCB 集成经验**（`docs/common-pcb-issues.md`）：明确“干净的 KiCad DRC 不能证明同网/网桥绕组具备预期匝数”；记录的实际失效包括：宽引出线绕过匝、标称 0.20 mm 间距在矩形螺旋转角实际约 0.191 mm、0.90 mm 过孔盘在 0.90 mm 间距上相切、0.15 mm 环宽低于工艺余量、镀通孔出现在非预期层等；要求对实际铜箔轮廓、层特定端子接触、非局部线段最小距离做独立检查。
- **结论**：与 PM-DOS“DRC 不等于放行、证据分级、研究版与制造发布分离”高度同构，可作 V0.6/V0.7 设计参考。注意 `web/js/vendor/clipper.js` 自带第三方许可证（`LICENSE-clipper.txt`），若引入任何 JS 片段需单独核对。

### 3.4 Power-Supply-Manufacturers-Association/MAS（Apache-2.0，commit `943e049f`）

- **文档与 Schema**：`docs/schema.md`、`docs/inputs.md`、`docs/magnetic/{coil,core,wire}.md`、`docs/units.md`（规范性：JSON 裸数字 + 固定单位，长度 m、频率 Hz、温度 °C/W/m³、磁密 T、损耗密度 W/m³ 等，不做 `{value,unit}` 包装）；JSON Schema Draft 2020-12，位于 `schemas/`。
- **顶层结构**（`docs/schema.md`）：
  - 根：`inputs`（`designRequirements` + `operatingPoints[]`，后者必含 `conditions.ambientTemperature` 与每个绕组一项的 `excitationsPerWinding`）、`magnetic`（`core`/`coil`/`bobbin`）、`outputs[]`。
  - `inputs/designRequirements.json`：`magnetizingInductance`、`turnsRatios`、`topology` 必填；可选工作温度、绝缘（IEC 60664-1 过压类别/污染等级/CTI/绝缘类型枚举）、最大尺寸、端子类型、市场等；`inputs/topologies/*.json` 含 `llcResonant`、`asymmetricHalfBridge`、`dualActiveBridge` 等 25 个拓扑文件。
  - `outputs.json` 属性：`coreLosses`、`windingLosses`、`windingWindowCurrentField`、`windingWindowCurrentDensityField`、`windingWindowMagneticStrengthField`、`inductance`、`impedance`、`temperature`、`strayCapacitance`、`insulation`、`insulationCoordination`（引用 PEAS schema）。`windingLosses` 记录 `methodUsed`、`currentPerWinding`、`currentDividerPerTurn`、`temperature`、损耗值、`resistanceMatrix` 等模型输入与结果。
- **线圈四级描述**（`docs/magnetic/coil.md`、`schemas/magnetic/coil.json`）：
  - `functionalDescription[]`：每绕组 `name, numberTurns, numberParallels, isolationSide, wire`（可内联或按名引用）、`connections[]`（pin、direction、`end`=start/finish/tap、parallel 索引、可带 `footprint/diameter/mounting/padWidth/padDepth/landPattern` 及 `leadConductor`/`sleeve`）、`woundWith`、`windingWindow`。
  - `sectionsDescription[]`、`layersDescription[]`（type：conduction/insulation/shielding；orientation；dimensions/coordinates；partialWindings；insulationMaterial）。
  - `turnsDescription[]`：逐物理匝 `winding, parallel, layer, section, coordinates, dimensions, orientation`（如 clockwise）、`length`、`crossSectionalShape`（面向前沿 2D/3D 模型）。
  - `groupsDescription[]`：本文档重点——**`type="printed"` 的 group 可带 `pcb` 对象**（MAS-RFC 0012，2026-09-03 接受并实现）：`vias{diameter, drillDiameter, type: through|blind|buried}`、`designRules{trackToTrack, coreToTrack, viaToVia, viaToTrack, 可选 copperToEdge, holeToHole, holeToCopper}`、`outline{width, depth, cornerRadius, coreCutoutClearance}`、`outerDielectric{topThickness, bottomThickness, material}`；`pcb` 对非 printed group 禁止。RFC 说明其动机正是补足 PCB CAD 所需的铜皮之外制造信息，而逐匝走线路径（跑道/圆角）与过孔带位置由消费方推导，不存储。
- **线材 planar / foil**（`schemas/magnetic/wire/{planar,foil}.json`、`docs/magnetic/wire.md`）：
  - `wire/planar.json`：`type="planar"`，字段 `conductingWidth, conductingHeight, outerWidth, outerHeight`（均为 `dimensionWithTolerance`），**`required` 仅 `conductingHeight`**。
  - `wire/foil.json`：`type="foil"`，同名字段，**`required` 仅 `conductingWidth`**。文档称 foil 通常一维很薄（典型 <0.1 mm）且多无涂层；`rectangular` 明确可表示平面磁性件的 PCB 走线；`planar` 为 solid planar magnet wire。（`docs/schema.md` 的层级图只列了 round/litz/rectangular/foil，未更新列出 `planar`，以 schema 文件为准。）
- **平面示例**（`examples/09_planar_xfmr_er2510_3c94.json`，用 JSON 解析读取结构，未做 schema 校验）：`inputs.designRequirements.topology=dualActiveBridgeConverter`、`turnsRatios=[{nominal:3.75}]`、1 个工况 2 个绕组激励；`coil` 含 2 个 functional 绕组（Primary 15 匝、`wire.type="planar"`、`conductingWidth=1.0 mm`、`conductingHeight=0.31318 mm`、`standard="IPC-6012"`、`standardName="9 oz."`；Secondary 多并联）、11 个 section、11 个 layer、27 个 turn、1 个 `type="printed"` 的 group 且带 `pcb`（`coreToTrack=0.3 mm`、`trackToTrack=0.09 mm`、`viaToTrack=viaToVia=0.3 mm`、`outline 45×30 mm`、通孔 `Ø0.4 mm / drill 0.3 mm`）。`outputs` 含 1 项。
- **数据文件**：`data/*.ndjson` 含 `core_materials`（约 12.4 MB）、`cores`（约 8.2 MB）、`cores_stock`、`core_shapes`、`bobbins`、`wires`、`insulation_materials`、`wire_materials`，附 `MANIFEST.sha256`。
- **结论**：Apache-2.0 兼容，是 PM-DOS 目前最完整的平面磁件外部数据契约来源；建议以适配器方式对接而非替换内部 Pydantic 协议。`data/*.ndjson` 体量大且可能含厂商数据，批量导入前需核对来源与再分发条件。

### 3.5 OpenMagnetics/MKF（MIT，commit `77c5c114`）

- **定位**：README 称其为“OpenMagnetics 的仿真引擎，PyMKF 与 MKFNet 的核心”；`docs/index.md`：C++ 核心，Python（PyMKF）与 .NET（MKFNet）绑定；模块含 `src/physical_models/`、`src/constructive_models/`（Core/Coil/Wire/Bobbin/Insulation/Magnetic 等）、`src/advisers/`（CoreAdviser/CoilAdviser/WireAdviser/MagneticAdviser/Manufacturability/MagneticFilter* 等）、`docs/models/*.md`、`docs/algorithms/*.md`、`docs/thermal/`、`docs/cost/`。
- **模型列表**（`docs/models/index.md` 汇总表）：

| 现象 | 可选模型（文档所列） | 默认/备注 |
|---|---|---|
| 磁芯损耗 | Steinmetz, iGSE, MSE, NSE, Roshen, Albach, Barg, Proprietary | 默认 iGSE |
| 磁阻/气隙 | Zhang, Muehlethaler, Partridge, Stenglein, Balakrishnan, Classic | 默认 Zhang |
| 热 | Kazimierczuk, Maniktala, TDK, Dixon, Amidon | 默认 Maniktala |
| 集肤效应 | Dowell, Wojda, Albach, Payne, Kutkut, Ferreira | 随线材类型选择 |
| 邻近效应 | Rossmanith, Wang, Ferreira, Lammeraner, Albach, Dowell | 随线材类型选择 |
| 磁场 | Binns-Lawrenson, Lammeraner, Dowell, Wang, Albach | 默认 Binns-Lawrenson |
| 边缘场（fringing） | Roshen, Albach | 默认 Roshen |
| 寄生电容 | Koch, Albach, Duerdoth, Massarini | 默认 Albach |
| 电感/漏感 | 基于磁阻模型 / 自研场积分模型 | README |

- **README 按线材的默认模型**：集肤 `Rectangular/Planar → KUTKUT`、`Foil → KUTKUT`；邻近 `Rectangular/Planar → ALBACH`、`Foil → FERREIRA`；磁芯损耗优先序 `iGSE → Proprietary → LOSS_FACTOR → STEINMETZ → ROSHEN`；磁场 `BINNS_LAWRENSON`（另有 opt-in `IMAGED_MMF_SHEETS`）。`docs/models/winding-losses.md` 还列出 Kutkut 1996（“AC resistance of planar power inductors”）。**注意口径不一致**：同文档末尾“按线材选型”表却写 `Planar PCB → Dowell/Dowell`、`Foil → Dowell/Dowell`；引用时须绑定具体文件与版本，不能把某一处“默认模型”当结论。
- **文档中的验证数值**（仅转述，未复核）：`core-losses.md` 给出 Steinmetz 平均偏差 39.4%、iGSE 35.8%、Barg 37.4%；`reluctance.md` 对 Zhang 同时出现“~3.6% mean deviation”和“Validation Error 11.6%”两处不一致表述，引用前须谨慎。
- **与本平台相关的工程机制**：
  - `src/physical_models/WindingLosses.h`：`WindingLossesModels` 可选择场/边缘场/集肤/邻近模型，或指定 `modelSet`；`calculate_magnetic_field()` 与 `calculate_losses()` 分离，含并联支路电流分配；提供 `calculate_resistance_matrix()`、`calculate_effective_resistance_of_windings()`。
  - `src/physical_models/WindingLossesModelSets.h`：命名模型集记录 `scope`（如 `SINGLE_RECTANGULAR_WINDOW`、`ROUND_POST_SINGLE_WINDOW`、`TOROID`、`MULTI_WINDOW`、`NO_WINDOW_FRAME`）、`validation` 文本、`forDesign` 标志；不适用时**显式拒绝（抛异常），不静默适配**。
  - 存在 `WindingLossesPeec2D.cpp`（2D PEEC 绕组损耗模型）与 `WindingOhmicLosses/SkinEffectLosses/ProximityEffectLosses` 等独立实现。
  - `src/constructive_models/Coil.h` 注释出现 `wind_planar`、`_planarLeftJustifyTurns`（由 `pcb.designRules` 驱动的真实平面绕组排布，ABT #978）；MAS-RFC 0012 亦描述 MKF `Coil::wind_planar` 为 printed group 产出 `(r,z)` 逐匝中心、`dimensions=[trackWidth, copperThickness]`、每铜层一绕组、绝缘层携带层间介质厚度（该描述来自 MAS RFC 文本，本次未逐行追踪 MKF 实现）。
- **结论**：MIT，但为大型 C++ 工程，不建议直接嵌入 Python 平台；最值得借鉴的是“多模型 + 模型集作用域 + 拒绝不适配 + 文献/验证随模型登记”的注册表形态。PyMKF 仅记为后续可选外部对照，本次未安装未运行。

### 3.6 Sunidhi-Satika/Planar_Transformer（无许可证，commit `2c30093d`）

- **内容**（README 与目录树）：3.3 kW 平面 LLC 变压器+集成谐振电感（E64/10/50、3C97、12 层 4 oz、P6|S6 分组、12:12 匝、120 kHz、250–450 V，v2）；`optimizer/`（`spec.py` 把全部假设集中并逐项标 `[VERIFY]`；`physics.py` 含 `rho_cu(T)=1.72e-8·(1+0.00393·(T−20))`、`skin_depth`、按单层两面 MMF `(F1,F2)` 的 Ferreira 1D 因子 `layer_FR`、`dowell_block`、内部磁通因子等；`engine.py`/`pareto.py`/`sensitivity.py`/`calibration.json` 做向量化扫描与对 FEM 的修正系数）；`maxwell_q3d/`（AEDT 2024 R1 建模/求解脚本与 `.aedt` 工程）；`converter/`（LLC 时域/Twin Builder）；`thermal_handoff/`、`thermal_work/`（Fluent 脚本与汇总）、`THERMAL_REPORT.md`。
- README/optimizer README 的作者自述：漏感/电容/AC 系数相对 2D 求解器的偏差约 10%/2%/25%，并明确端部漏感系数、气隙边缘系数、分流磁导与交错修正尚未由 Maxwell 3D/Q3D 确认；热部分为粗网格、部分损耗为占位、**尚无实测**。以上均为作者声明，未经本会话复核。
- **结论**：**仅作阅读参考**（假设显式化 `[VERIFY]`、对 FEM 的校准因子分层记录、优化器/求解器/热交接分离的组织方式）。无许可证即默认保留全部权利，**不复制任何代码、参数表或输出数据**。

### 3.7 其他仓库要点（简述）

- **AskStr/kicad_CoilForge_plugin（GPL-3.0）**：`coilforge/` 下 `geometry.py`（约 83 KB，`iter_spiral_segments`、圆角多边形、扇形电机尺寸）、`electrical.py`（约 32 KB：Mohan 电流片平面螺旋电感估算、电机 EMF/电感）、`presets.py`、`legacy_plugin.py`、`ipc_backend.py`、`ipc_ui.py`，有 `tests/test_geometry.py`、`test_electrical.py` 等；支持圆形单/多层螺旋、椭圆、跑道、梯形、扇区及电机阵列，电阻/电感/载流目标模式，仅通孔过孔。**GPL-3.0：只记录链接与思路，不复制代码。**
- **erichVK5/PlanarTransformerWindingGenerator（GPL-2.0）**：Java CLI，参数含匝数、磁芯宽高、可用绕组空间、线距（µm），`-k` 导出 KiCad legacy 模块（默认 gEDA `.fp`）；自述估算分布电容/电感/SRF（按 35 µm 铜、FR4）与 35/70 µm 铜厚 DCR，并明确非圆/非方形及双层耦合时不准。2015 年后未更新，**仅历史参考**。
- **otvam/magnetic_components_toolbox_matlab（BSD-2-Clause）**：对象化 MATLAB 工具箱，README 自标 unmaintained；覆盖 U/C/E 磁芯电感与两绕组壳式变压器、iGSE（由损耗图局部拟合参数）、含 3D 气隙的线性磁阻求解、镜像法电感矩阵与场评估、实心线与利兹线的集肤/邻近损耗、绕组端部模型、并行暴力优化；**无 PCB 平面绕组层叠建模**。仅借鉴 iGSE/磁阻/优化流程，非平面几何来源。
- **jonahsaunders/planar-coil-studio（MIT）**：单 HTML 文件离线工具；7 种绕组族算法（阿基米德圆、多边形角步进、跑道偏移、对数螺旋、定子扇区、Gielis 超公式、自定义轮廓斜接偏移）；1–16 铜层串/并联、镜像叠层与过渡过孔；电感为包含过孔桶的整条 3D 细丝链 Neumann 双重积分+GMD 核、Grover 自感项与分段校正，`verify.js` 给出与解析/参考解的偏差表（如单圆环 0.05%）；导出 `.kicad_mod`、`.kicad_pcb`、SVG、DXF R12、JSON 与规格表。可作螺旋几何与电感交叉校验参考。
- **JohnAtMorlock/kicad-pcb-magnetics（MIT，alpha）**：仅读 README；KiCad 10 插件，从目标电感/最大 DCR 反向搜索最小占板（读当前板层数、铜重、最小线宽/间距），输出面积–DCR Pareto；变压器设计器支持 E/ER 磁芯交错绕组，报告 Lm/Llk/DCR/ACR/铜损/磁芯损/寄生电容/SRF/温升，并导出 KiCad footprint/board、SPICE 及外部场求解器输入。仓库创建于 2026-12-20，成熟度低，未复现。
- **kform-danish-office/Kicad-Planar-Magnetics-generator（MIT）**：仅读 README；`planarmag` 直接用 s-expr 写 KiCad 9/10 `.kicad_pcb`（生成时无需 pcbnew）；圆形/八边形/方形/跑道螺旋、多磁芯柱与对应板切割、线绕转平面候选排序、Ferroxcube/IEC-62317 平面 E 磁芯与铁氧体材料表（µi、Bsat）、含气隙励磁电感/反映交错度的漏感/饱和检查、层数与多板堆叠规划、拓扑匝比与 RMS 电流、一阶 Mohan 电感与 DCR 估算。与 V0.6“无界面生成整板”高度相关，但为新仓库，若考虑复用须先独立运行验证并保留 MIT 归属。

## 4. 对 PM-DOS 的具体建议

1. **螺旋/跑道绕组数据模型：借鉴参数集 + 派生几何，统一 SI。** 以“中心线层（磁芯柱/窗口宽高或内/外半径、匝数、线宽、匝间距、匝-芯间距、转角类型与半径、起始位、镜像、层名与铜厚）”为输入，派生 solver-neutral 的弧/线段多边形（参考 dzimmanck `Arc/Polygon` 与 `Spiral` 的变半径分配、upb-lea 的 12 项参数集及 `r ≤ clearance/(√2−1)` 圆角校验）。这两仓库为 Apache-2.0/MIT，可后续以归属方式引入公式/结构，但必须把 dzimmanck 的 mm 约定、`ρ=1.68e-8/α=0.0038@25°C` 与 docstring 单位错误挡在适配层之外，不复制常量。
2. **KiCad 导出分层，并把“DRC≠拓扑正确”的教训纳入几何后检查。** 生成路径继续由 `GeometrySpec → geometry/ → eda/ 或 solvers/ 适配器`：s-expr 直写（dzimmanck 的 `fp_poly` 弧段、kform 的无 pcbnew 整板写入思路）与 pcbnew/kicad-cli 验证解耦；footprint 内不能放 via（dzimmanck 用通孔焊盘替代），若输出 `.kicad_pcb` 应写入真实 via/网络。借鉴 planar-studio `common-pcb-issues.md`，在 DRC 之外增加：实际铜箔轮廓最小非局部间距（转角处小于标称）、过孔盘相切、环宽余量、镀通孔误落非预期层、宽引出线是否绕过绕组匝的连通性检查。JS 代码若直接引入须保留 MIT 归属并避开自带许可证的 vendored `clipper.js`。
3. **DCR/交流损耗估算补齐“逐匝路径 + 层间互连”项并显式标注模型层级。** 在现有 L0 过孔桶/铜箔公式基础上，增加按层铜厚与温度系数的逐匝环形/跑道长度积分（借鉴 dzimmanck `dcr_of_annulus`/逐匝求和结构，但**补上其代码缺失的过孔过渡项**，并把 oz→m 换算与 ρ(T) 做成带出处的输入 `Param`）；L1 侧把 Ferreira/Dowell 的逐层 MMF 两端值 `(F1,F2)` 解法列为扩展方向（以公开文献与 MKF 文档为线索；Sunidhi-Satika 的无许可证代码只读思路不复制）。任何解析结果仍标为 L0/L1，不得替代 L2/L3。
4. **以 MAS 作为外部交换与校验 schema（Apache-2.0 适配，不替换内部协议）。** 新增 `knowledge/` 或适配器层的 MAS 导入/导出：映射 `inputs.{designRequirements,operatingPoints}`、`magnetic.coil` 四级描述（functional/sections/layers/turns）、`groupsDescription[].type="printed"` + `pcb.{vias,designRules,outline,outerDielectric}`、`wire/planar`（`conductingHeight` 必填）与 `wire/foil`（`conductingWidth` 必填）及 `outputs`（`windingLosses.methodUsed/currentDividerPerTurn/resistanceMatrix` 等）。PM-DOS 的 `GeometrySpec` 清除/间距字段可直接对照 MAS `pcb.designRules` 的 7 项命名。MAS `data/*.ndjson` 可作为材料/磁芯数据库候选，但导入前须逐项核对单位（m/Hz/°C/W/m³）、`MANIFEST.sha256` 及厂商数据再分发条件，并保留 Apache-2.0 归属与 NOTICE。
5. **模型/材料注册表采用 MKF 式“现象 × 模型 × 作用域 × 验证状态 × 显式拒绝”。** 为 PM-DOS 解析模型条目记录：适用绕组/窗口类型（如单矩形窗口、圆中柱窗口）、线材类型、验证来源与版本、是否可用于设计；不适用时抛错或回退真实仿真，不静默适配（与 `applicability_domain`、out-of-domain fallback 规则一致）。引用 MKF 的默认模型时须绑定文件与 commit，注意其 README 与 `docs/models/winding-losses.md` 对 Planar 默认模型口径不一致，不能把任何一处默认值当作“已验证结论”。MKF 为 C++/MIT，不建议搬代码；PyMKF 仅留作未验证的外部对照选项。
6. **证据状态机与实验反馈接口参考 planar-studio。** 将研究/验证结果做成带失效依赖的状态（Pass / Fail / Unknown / Outdated），把公差扫描明确标注为“条件模型良率”，把测量导入（开/短路 CSV、Touchstone、夹具/温度记录、拟合留基线）挂到 `MeasurementResult`/L4 流程而非覆盖 L0–L3；同时保持其“first-order 估算、非场求解器”的边界声明写法，避免把一阶模型输出写成设计放行依据。

## 5. 许可证兼容矩阵（结论）

| 类别 | 仓库 | 后续动作 |
|---|---|---|
| 宽松许可，可归属复用（Apache-2.0） | dzimmanck/python-planar-magnetics、MAS | 保留 LICENSE/NOTICE，修改文件需注明；MAS 数据另行核对来源 |
| 宽松许可，可归属复用（MIT） | upb-lea、planar-studio、MKF、planar-coil-studio、kicad-pcb-magnetics、kform… | 保留版权与许可声明；planar-studio 注意 vendored 第三方文件 |
| 宽松许可，可归属复用（BSD-2） | otvam/magnetic_components_toolbox_matlab | 保留版权声明与免责声明；仅方法参考 |
| 强著佐权（不复制） | AskStr/kicad_CoilForge_plugin（GPL-3.0）、erichVK5（GPL-2.0） | 只记录链接与思路，不引入任何代码片段 |
| 无许可证（不复制） | Sunidhi-Satika/Planar_Transformer | 只读参考方法学，代码/数据一律不得复制或改写进本仓库 |

## 6. 未验证与限制

- 本次**只读**，未克隆、未 `pip install`、未运行任何候选仓库的测试/插件/DRC，也未对 MAS 示例执行 JSON Schema 校验；所有精度、DRC、无连通错误等说法均来自仓库 README/文档的转述。
- 读取深度不同：仓库 1–6 及 CoilForge 读取了 README + 多个源码/文档文件；仓库 8、9、10、11、12 主要读取 README（otvam 另读 LICENSE），其中 11、12 的许可证仅来自 API 元数据。
- GitHub 的 stars/`pushed_at`/默认分支为 2026-12-28 查询快照，之后可能变化；本文引用的所有行号/字段名对应表中 commit，若上游更新需重新核对。
- MKF、MAS、planar-studio 文档中存在少量自相矛盾或滞后表述（已在 3.3/3.4/3.5 标注），引用时应以具体 schema/源码文件为准并记录版本。

## 7. 检索记录（GitHub Search API，2026-12-28）

查询词：`planar transformer`、`planar magnetics`、`planar winding kicad`、`planar inductor design`、`magnetic components design`、`OpenMagnetics`、`MAS magnetic components`、`planar transformer LLC`、`PCB planar transformer`、`planar transformer design tool`、`planar magnetics KiCad`。候选仓库对照均经 `/repos/{owner}/{repo}` 与 `/repos/{owner}/{repo}/commits?per_page=1` 核对默认分支、许可证、pushed 时间与 HEAD SHA。
