# PM-DOS Studio V1 图形界面与 KiCad 自动研究板导出（T19）

> 前端：`src/planarmag/studio/static/{index.html,app.js,style.css}`  
> KiCad 导出：`src/planarmag/studio/kicad_export.py`  
> 测试：`tests/test_studio_frontend_assets.py`、`tests/test_studio_kicad_export.py`  
> 契约：`docs/v1/STUDIO_API_CONTRACT.md`  
> 硬件状态：**NOT_RELEASED**（研究用途；不构成制造、上电、绝缘或热签核）

## 1. 启动方式

前端由主控后端（`src/planarmag/studio/server.py`）作为本地静态文件提供，**无外部 CDN/字体/网络请求**。

```powershell
# 推荐（主控提供的启动器，默认 http://127.0.0.1:8765/ 并打开浏览器）
python scripts/run_studio.py
python scripts/run_studio.py --port 8765 --no-browser

# 等价模块入口
$env:PYTHONPATH = "src"
python -m planarmag.studio.server --port 8765
```

- `GET /`、`GET /index.html` → `static/index.html`；`/app.js`、`/style.css`、`/static/<file>` → 同目录静态资源（相对引用 `style.css`、`app.js`，在 `/` 或 `/static/index.html` 下均可加载）。
- 需要支持 `fetch`、`AbortController`、`Blob`/`URL.createObjectURL`、内联 SVG 的现代浏览器（Chrome/Edge/Firefox）。
- 服务默认仅监听 `127.0.0.1`，无认证机制；不要暴露到公网接口。

## 2. 界面结构与通用行为

- 顶栏标题 **“PlanarMag Design OS · V1 科研工作台”**；常驻 **“研究用途 · 硬件 NOT_RELEASED”** 标识（顶栏、侧栏底部、页脚）；后端在线状态显示 `/api/health` 返回的版本与 `NOT_RELEASED`。
- 左侧导航含 16 个真实面板（顺序）：项目/参数、磁芯库、绕组设计、PCB 几何与层叠、过孔设计、端接设计、理论/损耗/热、FEMM、Maxwell、PLECS、优化、数据库/ML、文献/基准、L4 实验、报告/导出、任务日志。窄屏（≤ 920 px）自动折叠为顶部横向滚动导航与单列布局；≤ 560 px 表单单列。
- **加载/超时/错误**：所有请求通过统一 `api()` 层，`AbortController` 超时（普通 20–90 s，报告/KiCad/优化 180–300 s），统一显示 spinner；网络失败显示“无法连接后端”；HTTP 404/501/503 显示 **“后端未实现/不可用”**；HTTP 400 显示后端校验/错误详情；结构化返回 `ok:false` / `status=NOT_IMPLEMENTED|BLOCKED|FAILED|UNVERIFIED` 按原值着色展示（`badge`：ok/warn/bad/neutral），不隐藏、不升级。
- **不伪造结果**：界面只渲染后端返回的 JSON。若 `/api/project` 与 `/api/bootstrap` 都不可用，仅载入本地示例模板供编辑并在顶部横幅明示“未从后端加载”；不会产生假设计结果、假已有证据、假文件路径或假 DRC。
- **XSS 安全**：所有动态文本用 `textContent`/`createTextNode`/DOM 属性构造，不使用 `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`document.write`/`eval`/`new Function`；内联 SVG 与 PNG 预览经 `Blob` + `URL.createObjectURL` 以 `<img>` 显示（SVG 脚本不执行）；原始 JSON 显示在可折叠 `<details><pre>` 中并限长截断。
- **表单单位**：项目对象内部保持 SI 字段（`*_m` 等）；表单显示工程单位并自动换算：铜厚/镀层 µm、箔宽/孔径/孔壁长/间距/MLT mm、Ae/Aw mm²、Ve mm³、le/gap mm、频率 Hz。字段修改后写入当前项目草稿，保存或运行设计时整体发送给后端（保留演示项目中的未展示字段）。
- 无 handler 的按钮不会触发未捕获异常；所有 `async` 点击处理器均有 `try/catch/finally`，`finally` 恢复按钮状态。

## 3. 面板与 API 依赖

| 面板 | 调用的 API | 展示内容与说明 |
|---|---|---|
| 项目/参数 | `GET /api/health`、`GET /api/project`（失败回退 `GET /api/bootstrap`）、`POST /api/project`、`POST /api/design/all`、`GET /api/environment`、`GET /api/bootstrap` | 48 个表单控件（Vin/Vout/Pout/f/η/温度；磁芯 ID/材料/形状/Ae/le/Ve/Aw/gap/μr/Bmax；层序/层数/匝数/铜厚/箔宽/MLT/电流/并联数；过孔数量/孔径/镀层/孔壁长/间距/排列/跨层；Rth 与约束）；保存显示 `saved_to` 与校验；一键设计显示各阶段状态；环境检查与 bootstrap 概况可折叠展开原始 JSON。 |
| 磁芯库 | `GET /api/cores?q=&material=` | 搜索/材料过滤；材料下拉由返回的 `materials` 填充；表格显示 `cores`（最多 30 行）+ 材料列表 + 原始 JSON。 |
| 绕组设计 | `POST /api/design/winding` | 摘要卡片、层表（序/层/侧/绕组/匝数/起止网络/电流方向/占比/铜厚/铜宽/电流 RMS）、连接表、Dowell 摘要、检查项表（PASS/WARN/FAIL）、warnings/assumptions、原始 JSON。 |
| PCB 几何与层叠 | `POST /api/design/geometry`、`GET /api/geometry/preview.svg`、`GET /api/geometry/preview.png` | 几何结果状态与 `check_counts`；层表（序/层/绕组层/侧/网络/匝数/铜厚 mm/线宽 mm/间距 mm/多边形数/方向/同名端）、过孔几何表、后端文件清单、检查项、warnings/assumptions；预览区用 `previews.inline.{layers_top_svg,cross_section_svg}` 渲染内联 SVG，并自动追加服务端 `preview.png`；“刷新服务端预览”读取 `.svg`/`.png`（PNG 404 时仅显示 SVG 回退并提示）；`geometry=null` 时显示失败说明而非占位图。 |
| 过孔设计 | `POST /api/design/vias` | `selected` 关键指标卡片；候选表（候选 ID/来源/数量/排列/位置/R_group/loss_dc/J_peak/可行/加权分/Pareto，最多 20 行）；检查项、warnings、limitations、原始 JSON（完整 71 候选在 JSON 中）。 |
| 端接设计 | `POST /api/design/terminations` | `selected` 方案卡片/理由/未验证项；候选方案表（id/名称/对象/是否匹配/电流/电阻/损耗/状态/评分）；对照折叠表、检查项、warnings、assumptions、原始 JSON。 |
| 理论/损耗/热 | `POST /api/design/theory`、`POST /api/design/losses`、`POST /api/design/thermal` | 理论：摘要卡片 + 记录表（id/分组/名称/符号/数值/单位/状态/公式/说明，最多 80 行，含 VALID/WARN/UNVERIFIED 统计）；损耗：summary 卡片、逐层损耗表、`core` 磁芯损耗状态与缺失原因、`gap` 气隙限制、`comparison_table` 只读对照、warnings/limitations；热：`result`/`hotspot` 卡片、未求解原因、`nodes` 表、迭代表、检查项、缺失输入与限制。三者可分别或依次运行。 |
| FEMM | `GET /api/existing`、`POST /api/jobs`（`kind=femm_sweep`） | 已有证据区显示 `/api/existing` 中 `femm` 与 `femm_preflight`（只读；`SOLVED_UNVERIFIED`/`BLOCKED`/`UNVERIFIED`/`NOT_RELEASED` 原样显示）并附完整响应 JSON；提交按钮发送 `{kind:"femm_sweep", params:{project, allow_live}}`，`allow_live` 默认关闭。 |
| Maxwell | `GET /api/existing`、`POST /api/jobs`（`kind=maxwell_case`） | 已有证据区显示 `maxwell`、`maxwell_design`、`maxwell_preflight`；阶段选择 A–F（默认 A）+ `allow_live` 复选框（默认关闭）；提交 `{kind:"maxwell_case", params:{project, stage, allow_live}}`；A 阶段返回干跑 case spec，D–F 或资源不足时按后端 `BLOCKED/DESIGN_ONLY` 原样显示。 |
| PLECS | `GET /api/existing`、`POST /api/jobs`（`kind=plecs_window`） | 已有证据区显示 `plecs` 与 `plecs_preflight`；提交 `{kind:"plecs_window", params:{project, allow_live}}`，默认仅计划；不触碰/不结束用户 PLECS 进程（后端治理）。 |
| 优化 | `POST /api/optimize`（若返回 job 则轮询 `GET /api/jobs/{id}`） | 算法（nsga2/sweep/enumerate/bayes/surrogate）、评估器（**默认 `fast_l0`**，可选 `auto`/`studio`）、population/generations/seed；结果用原生 SVG 绘制 Pareto 散点图（坐标轴/网格/刻度/轴标题/图例；X/Y 目标下拉切换；Pareto/被支配/不可行三色；点击散点或表格行显示候选详情与原始 JSON），候选表最多 20 行；页面固定显示高精度复核提示。`NO_FEASIBLE_CANDIDATE` / `NOT_IMPLEMENTED` 等失败状态给出明确说明。 |
| 数据库/ML | `GET /api/datasets`、`GET /api/models`、`POST /api/models/train` | 数据集/模型摘要通用树（标量卡片 + 数组表格折叠 + 原始 JSON）；训练控件（算法输入+datalist，默认 `gpr`；可选数据集；`quick` 默认勾选）→ 后端返回 job 时轮询至终态后显示结果并刷新模型列表；`NOT_IMPLEMENTED`/错误原样显示。 |
| 文献/基准 | `GET /api/literature?q=`、`GET /api/benchmarks` | 文献库统计卡片、证据层级折叠表、`known_gaps` 列表、检索结果表（标题/作者/年份/来源/证据层级/状态/DOI 或 ID，最多 20 行）；基准 `pack` / `comparison_matrix` 通用树（最多 2 层，表格限 8 行）；原始 JSON 可展开。 |
| L4 实验 | `GET /api/l4/template`、`POST /api/l4/import` | 模板摘要通用树；记录 JSON 文本域（客户端先 `JSON.parse`，语法错误不发送请求）+ 提交校验/导入结果；固定安全提示“合成/演示记录永远不成为真实 L4；真实 L4=0；不执行测量/上电”。当前 `qa` 模块未交付时后端返回 `NOT_IMPLEMENTED` → 显示“后端未实现/不可用”。 |
| 报告/导出 | `POST /api/export/report`、`POST /api/export/kicad` | 报告：状态、`out_dir`、后端返回的 `files` 表（仅列实际返回项）、可选下载链接（仅当返回 `downloads` 字段且为本地相对路径）、warnings、原始 JSON。KiCad：状态、`PARTIAL` 覆盖说明、`run_dir`、`kicad_pcb`、DRC 计数/是否干净/版本、违规/未连接样例表、`coverage` 已覆盖/未覆盖清单、全部后端返回文件路径表、检查项、warnings、原始 JSON；`BLOCKED` 时明示“未伪造任何板文件/DRC/预览”。不生成 Gerber/钻孔发布包，不声称未返回文件已生成。 |
| 任务日志 | `GET /api/jobs`、`GET /api/jobs/{id}`、`GET /api/jobs/{id}/logs?after=`、`POST /api/jobs/{id}/pause|resume|cancel` | 任务表（ID/类型/状态/尝试/创建/更新，点击选中，首屏自动选最新）；详情卡片、阻塞原因、错误、自动诊断、checkpoint、receipts、result 折叠树；进度条（有 `progress`/`checkpoint.progress` 用百分比，否则 RUNNING 显示不确定动画并注明后端未返回百分比）；按钮根据状态启用/禁用；日志按 `after` 游标增量轮询并追加（每 2.5 s 轮询详情+日志，每 4 tick 刷新列表，离开面板即停止）；控制结果在行内提示，失败不静默。 |

## 4. API 契约依赖（前端实际引用）

`/api/health`、`/api/bootstrap`、`/api/environment`、`/api/project`（GET/POST）、`/api/cores`、`/api/literature`、`/api/benchmarks`、`/api/existing`、`/api/datasets`、`/api/models`、`/api/models/train`、`/api/geometry/preview.svg`、`/api/geometry/preview.png`、`/api/design/{theory,winding,geometry,vias,terminations,losses,thermal,all}`、`/api/jobs`（POST/GET）、`/api/jobs/{id}`、`/api/jobs/{id}/logs?after=`、`/api/jobs/{id}/{pause,resume,cancel}`、`/api/optimize`、`/api/export/report`、`/api/export/kicad`、`/api/l4/template`、`/api/l4/import`。后端未实现/不可用（404/501/503 或 `status=NOT_IMPLEMENTED`）一律如实展示。

## 5. KiCad 自动研究板导出（`kicad_export.py`）

### 5.1 API

```python
from planarmag.studio.kicad_export import export_kicad_research_board, export_research_board, parse_drc_report

result = export_kicad_research_board(project, geometry=None, out_dir=None, options=None)
```

返回字典包含契约字段 `{ok, status, kicad_pcb, drc, previews, files, checks, warnings, not_for_fabrication: True, hardware: "NOT_RELEASED"}`，以及 `partial: True`、`complete_spps_pcb: False`、`coverage`、`board_summary`、`vias_summary`、`run_id`、`run_dir`、`tools`、`stackup`、`error`、`limitations`、`generated_utc`。`export_research_board` 为同一函数别名。

- `options`：`copper_layers`（2 或 4，默认 **4**）、`inlet_width_mm`（默认 1.5，≤0/非法则省略入口焊盘并告警）、`label`（丝印文本，默认含 `NOT FOR FABRICATION` 与 `HARDWARE NOT_RELEASED`）。
- 输入校验：`project` 必须为非空 dict；`geometry` 为 dict 或 None；`options` 为 dict 或 None；否则返回 `status="INVALID_INPUT"`，不写文件。
- 状态：`BLOCKED`（缺 `kicad-cli` 或 KiCad 自带 `pcbnew` Python，未创建任何文件）、`FAILED`（构建/堆叠失败，清理本次 run 目录）、`PARTIAL`（成功生成真实板 + DRC + 预览；因仅为简化过孔研究板而**始终**是 PARTIAL，DRC 是否干净不改变这一范围限定）。

### 5.2 过孔来源优先级

1. 显式 `geometry["vias"]`（`pcb_geometry` 输出的 `geometry` 对象）；
2. 否则在内存中调用 `generate_geometry(project)` 使用其 `vias`（不写文件）；
3. 否则由 `project.vias` 参数（count/孔径/镀层/孔壁长/间距/pad）生成简化矩形网格（记录 warning 与 `via_source="project_via_params_simplified_grid"`）。

所有过孔映射为单网络 `VIA_GROUP` 的 `ViaSpec`；过小焊盘（≤1.05×孔径）自动替换为 2×孔径并写入 warning。

### 5.3 输出目录（不覆盖）

- `out_dir=None`：`artifacts/v1_studio/kicad/<project_id>/`。
- 目录不存在 → 直接使用；目录已存在 → 新建 `run_<UTC>_<6位hex>/` 子目录；已有文件永不被覆盖或删除。
- 主控 `service.export_kicad` 传入的 `out_dir`（`artifacts/v1_studio/kicad/<id>_<timestamp>`）不存在时直接使用该目录，已存在时同样落入新 `run_*` 子目录。

### 5.4 构建流程与产物

1. 调用既有 `planarmag.eda.kicad_adapter.export_via_array_board`（复用 `adapters/kicad/build_via_array_board.py`）：经 KiCad 自带 `python.exe` + `pcbnew` 生成 2 层基板（同网过孔、F.Cu 行链/B.Cu 列链走线、可选入口 SMD 焊盘+馈线+窄颈、板框、丝印 `NOT FOR FABRICATION / HARDWARE NOT_RELEASED` 标签），并读回校验。
2. `copper_layers=4`（默认）：内嵌 pcbnew 脚本把板子转为 4 层铜叠层（`F.Cu / In1.Cu / In2.Cu / B.Cu`），在保留的标签带内添加 `In1.Cu RESERVED`、`In2.Cu RESERVED` 标记（仅在尺寸可容纳时），保存并重载。**In1.Cu/In2.Cu 只是预留标记层，不做任何内层绕组布线。**
3. 真实运行 `kicad-cli pcb drc --format json --output <run>/drc.json <board.kicad_pcb>`，解析 `violations` / `unconnected_items` / 违规类型/严重级别/前 10 条样例写入 `drc`；DRC 非空时检查项为 WARN 且 warnings 明确记录“DRC not clean…”，不隐藏。
4. 真实导出 SVG 预览（`kicad-cli pcb export svg --mode-single --page-size-mode 2 --exclude-drawing-sheet`）：`board_overview.svg`（F.Cu+B.Cu+Edge.Cuts+F.SilkS）、`preview_F_Cu.svg`、`preview_B_Cu.svg`，4 层时另加 `preview_In1_Cu.svg`、`preview_In2_Cu.svg`。
5. 写入 `board_summary.txt`（板/过孔/叠层/DRC/预览/检查/覆盖与限制文字摘要）与 `result.json`（完整返回值，原子写）；KiCad 可能生成的 `board.kicad_pro/.kicad_prl` 作为 sidecar 列在 `files.sidecars`。
6. 不生成 Gerber、钻孔、贴片或任何制造发布包。

### 5.5 覆盖范围与限制（写实口径）

- **已覆盖**：真实可编辑 KiCad 10 研究板；由项目/几何过孔参数生成的贯通孔阵列（单网络 `VIA_GROUP`）；F.Cu 行链 / B.Cu 列链同网走线；入口焊盘与馈线；板框；丝印警示标签；4 层叠层与内层预留标记（或 `copper_layers=2` 的 2 层版本）；真实 DRC JSON；逐层 SVG 预览。
- **未覆盖**：完整 SPPS 绕组 PCB——多网络 P/S 走线（S1/P1/P2/S2）、多匝螺旋铜多边形、层间 P/S 互连与 via-in-pad 网络、内层铜走线、磁芯、SR 焊盘、输出电容、完整端接网络、任意阻抗/绝缘/热设计。
- **DRC ≠ 制造放行**：即使 `drc_clean=true`（0 违规/0 未连接），也仅是 KiCad 默认 EDA 规则检查结果；不构成电气、绝缘、热、机械或制造签核。`not_for_fabrication` 恒为 `true`，`hardware` 恒为 `NOT_RELEASED`。
- KiCad 不可用（找不到 `kicad-cli.exe` / 自带 `python.exe`）时返回 `BLOCKED` 且不创建输出目录或任何文件。

## 6. 测试与实测

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"; $env:PYTHONPATH = "src"
node --check src/planarmag/studio/static/app.js
python -B -m unittest tests.test_studio_frontend_assets tests.test_studio_kicad_export -v
```

- 前端离线检查 20 项：三文件存在/体量、中文标题与常驻 NOT_RELEASED、16 导航+16 面板+标签一致、所有必需容器/按钮被 JS 引用、API 端点覆盖、真实 `fetch`/POST 计数、加载/超时/错误与未实现状态处理、无外部 http(s) 资源、无内联脚本/事件属性、无 `innerHTML`/`eval` 等危险 API、CSS 括号平衡与响应式媒体查询、`node --check` 语法（无 Node 时静态分隔符平衡回退）。
- KiCad 离线测试 15 项 + 真实集成 1 项（共 23 项，含 7 项校验/解析）：输入校验、缺工具 `BLOCKED` 不落盘、DRC fixture 解析（有违规/干净/损坏 JSON）、mock 全流程契约/文件/不覆盖、DRC 违规不被隐藏、2 层选项、几何失败回退网格、板构建失败清理、过小焊盘替换、默认输出根目录、项目内联几何过孔解析；真实集成在本机 KiCad 10.0.3 下生成 demo 板并断言 4 层、DRC 0/0、SVG 预览与二次运行不覆盖。
- 本机 demo 实测（`artifacts/v1_studio/kicad/V1-STUDIO-DEMO-LLC-100W/run_20261229T191433Z_83811d/`）：`status=PARTIAL, ok=true`；6 过孔（0.3/0.6 mm，pitch 1.0 mm）；4 层 `F.Cu, In1.Cu, In2.Cu, B.Cu`；`drc.json` **0 violations / 0 unconnected**（KiCad 10.0.3）；4 个逐层 SVG + 总览 SVG + `board_summary.txt` + `result.json`。首次导出（summary 预览路径修复前）保存在同目录 `run_superseded_initial/`，未被删除。
- 前端真实集成（主控用 Playwright 复核；本子代理在临时工作区 `D:\Temp\19863\opencode\T19\studio_ws` 对本地 server 做过一次无头 Chrome 冒烟）：16 导航/16 面板、48 个表单控件；保存项目、磁芯库、文献检索、bootstrap/datasets/models、L4 模板与导入（后端当前返回 `NOT_IMPLEMENTED` 并如实显示）、绕组/过孔/端接/几何（内联 SVG+PNG 3 张预览均加载）/理论/损耗/热、优化（fast_l0，Pareto SVG 4 点可点击）、FEMM/Maxwell 已有证据、Maxwell 干跑任务提交与任务日志、KiCad 导出均成功渲染；**0 console 错误、0 pageerror、0 失败请求**；420 px 宽视口横向溢出 0 px。冒烟只写临时工作区，未写入仓库运行状态。

## 7. 已知限制 / 未实现

1. `/api/l4/template`、`/api/l4/import` 依赖 `planarmag.studio.qa` 模块；本次实测时该模块尚不存在，后端返回 `NOT_IMPLEMENTED`，前端如实显示“后端未实现/不可用”，不伪造模板/校验结果。模块交付后无需改前端即可展示。
2. 优化面板默认 `evaluator=fast_l0`（秒级、L0 快速评估器）；演示项目在 `auto/studio` 评估器下可能因 3C95 磁芯损耗超出材料记录域等原因返回 `NO_FEASIBLE_CANDIDATE`（`ok=false`、0 候选），前端会显示原因与 warnings。`studio` 评估器候选更多但耗时更长。
3. 合同未定义报告/KiCad 文件的下载端点：前端仅显示后端返回的本地路径；只有当后端返回 `downloads`（相对 URL）时才渲染下载链接，绝不拼造链接或声称未返回文件已生成。
4. 前端不直接启动任何求解器/AEDT/FEMM/PLECS；三者均通过 `POST /api/jobs` 交由后端任务引擎与治理（`allow_live` 默认关闭）。
5. 任务进度条在 `job.progress`/`checkpoint.progress` 存在时显示百分比，否则运行中显示不确定动画并注明“后端未返回百分比进度”；不估算假进度。
6. KiCad 导出为简化单网络过孔阵列研究板（PARTIAL）；内层为预留标记而非绕组铜；不生成制造发布包；DRC 干净仅是 EDA 规则检查。
7. 前端测试为离线静态/语法检查 + 本子代理临时工作区冒烟，不替代主控的正式 Playwright 集成验收；真实浏览器兼容性以 Chromium/Chrome 为准。
