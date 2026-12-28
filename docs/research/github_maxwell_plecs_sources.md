# GitHub 公开资料调研：Maxwell 3D 涡流（PyAEDT 1.9）与 PLECS Standalone 自动化

- **调研日期**：2026-12-28
- **目标模块**：PM-DOS `M08_Maxwell3D`、`M09_PLECS`
- **任务边界**：只读检索 GitHub、官方文档与本地已安装包；只新增本文档；未修改任何代码/已有文件，未执行任何 Ansys/PLECS 求解，未修改本机 Ansys/PLECS 配置。
- **证据约定**：GitHub 元数据/文件内容为 2026-12-28 读取快照（API 时间戳为 UTC）；本地 API 事实来自已安装 PyAEDT 1.9.0 源码；凡未真实运行的求解或接口均标为 `UNVERIFIED`。

## 0. 结论速览

1. **`ansys/pyaedt-examples` 的 `eddy_current.py` 不是 Maxwell 3D 从零建模示例**：它是 **Maxwell 2D 涡流 reduced-matrix 示例**，下载并打开已有 `m2d_eddy_current.aedt`（设计 `EC_Planar`），做串/并联矩阵约简后读取电感；main 版本面向 **AEDT 2027.1**，不是本机 PyAEDT 1.9.0 + AEDT 2026 R1 的 3D 涡流模板。
2. **本机实测**：`pyaedt 1.9.0` 可导入，位于 `D:\DevTools\Python313\Lib\site-packages\ansys\aedt\core`，`ansys-aedt-core` 没有作为独立发行版安装。安装的 7 个 Maxwell/post 核心源文件与 `ansys/pyaedt` 标签 `v1.9.0`（commit `5b5b7f5…`）的 git blob 完全一致。**本轮没有执行 `analyze`/`solve_in_batch`/`plecs.simulate`。**
3. **PyAEDT 1.9.0 最大兼容陷阱是 `EddyCurrent` / `AC Magnetic` 双命名**：本地 1.9.0 的 `SolutionsMaxwell3D.EddyCurrent` 在无版本上下文下等于 `"AC Magnetic"`；`Maxwell.assign_matrix()` 的分派表只含 `SolutionsMaxwell3D.ACMagnetic`（`"AC Magnetic"`），没有字面键 `"EddyCurrent"`；`post.available_report_quantities()` 在 AEDT ≥ 2025.2 会把 `report_category="EddyCurrent"` 改写为 `"AC Magnetic"`。在 1.9.0 + 2026 R1 上，`m3d.solution_type` 运行期到底返回哪个字符串**未实测**，必须先用最小探针确认。
4. **3D 涡流建模细节的最佳公开参考是 `Sunidhi-Satika/Planar_Transformer` 的 `maxwell_q3d/maxwell_template.py`**：它用原生 AEDT IronPython 脚本在 Maxwell 3D `EddyCurrent` 中完成几何、3C97 材料、线圈端子/绕组、矩阵 L/R、涡流 setup、求解与损耗报告（AEDT 2024 R1）。但**该仓库没有许可证**，只能阅读，不能复制代码或把它的结果当作 PM-DOS 证据。
5. **PLECS 官方文档事实**：PLECS Standalone 内置本地 HTTP RPC 服务，自动识别 XML-RPC 或 JSON-RPC（JSON-RPC 从 PLECS 4.6 起）；**RPC 默认禁用**，必须在 Preferences 中手动启用并配置 TCP 端口；**只允许同机客户端，使用 `localhost`**；示例默认端口为 `1080`。本机 `D:\PLECS\PLECS.exe` 产品版本为 4.7.5，`PLECS_server.exe` 存在；未连接 RPC、未仿真、未改动已有 PLECS 进程。
6. **许可结论**：`ansys/pyaedt`、`ansys/pyaedt-examples` 等为 MIT；`LaplaceYoung/ansys-aedt-mcp` 为 `PolyForm-Noncommercial-1.0.0`；`Planar_Transformer` 与 `labourer-Lucas/PLECS-Testauto-Skill` **无许可证**。本调研未复制任何 GPL、无许可证或非商业仓库的代码。

## 1. 检索范围与本地核对

### 1.1 实际检索

使用只读辅助脚本 `D:\Temp\19863\opencode\gh_search2.py`、`gh_view.py`、`gh_code.py` 以及 GitHub REST API（只读 `GET`，凭据不落盘、不打印）：

- 仓库检索词：`pyaedt maxwell eddy current`、`maxwell3d eddycurrent`、`pyaedt maxwell`、`maxwell pyaedt`、`ansys maxwell python`、`planar transformer maxwell`、`PLECS automation`、`PLECS python`、`PLECS XML-RPC`、`PLECS octave`、`PLECS xmlrpc`、`plecs standalone`、`org:Plexim`。
- 代码检索：`repo:ansys/pyaedt EddyCurrent language:python`、`repo:ansys/pyaedt-examples EddyCurrent`、`repo:ansys/pyaedt-examples Maxwell3d`。
- `raw.githubusercontent.com` 对 `eddy_current.py` 返回 503 后，改用 GitHub Contents API（base64 解码）读取完整文件；元数据取 `GET /repos/{owner}/{repo}` 与默认分支 `/commits/{branch}`。
- `pushed_at` 是仓库级元数据，可能晚于默认分支 HEAD 提交时间（例如其他分支/标签推送），下表同时给出 HEAD 提交日期。

### 1.2 本机只读实测

| 检查项 | 实际观察 | 说明 |
|---|---|---|
| Python | `D:\DevTools\Python313\python.exe`，Python 3.13.13 | 仅命令行/元数据探测 |
| PyAEDT 发行版 | `importlib.metadata.version("pyaedt") == "1.9.0"`；`Requires-Python: <4,>=3.10`；`pyaedt-1.9.0.dist-info` 存在 | `ansys-aedt-core` 未作为单独发行版安装 |
| PyAEDT 导入路径 | `D:\DevTools\Python313\Lib\site-packages\ansys\aedt\core\__init__.py`；`ansys.aedt.core.__version__ == "1.9.0"` | `pyaedt` 为包名/发行版名，导入命名空间为 `ansys.aedt.core` |
| 与上游一致性 | 本地 `maxwell.py`、`generic/constants.py`、`generic/aedt_constants.py`、`visualization/post/common.py`、`modules/setup_templates.py`、`application/analysis.py`、`application/design.py` 的 git blob SHA 均与 `ansys/pyaedt@v1.9.0` 相同 | 见文末附录 A |
| AEDT | `D:\Ansys\ANSYS Inc\v261\AnsysEM\ansysedt.exe` 存在（capability report）；`v261` 对应 2026 R1 | 未调用求解器、未做许可证/求解验证 |
| PLECS | `D:\PLECS\PLECS.exe` ProductVersion `4.7.5`；`D:\PLECS\PLECS_server.exe` 存在；系统已有多个 `PLECS.exe` 进程（开始时间 2026-12-12 至 2026-12-27） | 均为用户既有进程，本轮未启动、未关闭、未探测 RPC、未改配置 |
| 求解执行 | 0 次 Maxwell 求解，0 次 PLECS 仿真 | M08/M09 仍为接口研究状态 |

**过程透明说明**：一次探索性模块导入副作用曾拉起空白 AEDT 2026 R1 GUI（PID 49788，未打开任何工程、未建模型、未求解），发现后已立即终止该进程；随后全部改为静态读取。未写入任何 Ansys/PLECS 配置或工程文件。

### 1.3 关于 “usr 路径”

- 本机是 Windows：PyAEDT 在 `D:\DevTools\Python313\Lib\site-packages\ansys\aedt\core`，AEDT 在 `D:\Ansys\ANSYS Inc\v261\AnsysEM`；本机没有 Linux 的 `/usr/ansys_inc/...` 安装。
- PyAEDT 官方安装文档说明：Linux 上 AEDT 默认路径通常是 `/opt/AnsysEM/v<XYZ>/AnsysEM` 或 `/usr/ansys_inc/v<XYZ>/AnsysEM`（`<XYZ>` 例如 261 表示 2026 R1）；不要把 Linux 路径写进 Windows 配置。来源：<https://aedt.docs.pyansys.com/version/stable/Getting_started/Installation.html>（2026-12-28 读取）。
- PyAEDT 的 `syslib` / `userlib` 是 AEDT 设计库路径，不是 Python 包路径；`design.userlib` 运行时来自 `odesktop.GetUserLibDirectory()`（本地 `application/design.py` 第 1209–1228 行附近）。本轮未启动桌面，未查询实际 `userlib` 值。

## 2. 仓库元数据总表

### 2.1 Maxwell / PyAEDT 相关（7 个）

| 仓库（URL） | 许可证 | 默认分支 | 最近 pushed（UTC） | 查看的 commit SHA（全） | HEAD 提交日期（UTC） |
|---|---|---|---|---|---|
| [ansys/pyaedt-examples](https://github.com/ansys/pyaedt-examples) | MIT | `main` | 2026-12-27T21:15:15Z | `0009b3e49015c85650b260193c3e1acd346ad04a` | 2026-12-25T21:51:37Z |
| [ansys/pyaedt](https://github.com/ansys/pyaedt) | MIT | `main` | 2026-12-27T21:14:45Z | `295d80d5be3d0be5dbb724b8ab1814229084dc84`；另核对标签 `v1.9.0` = `5b5b7f59d8835eec15974060f3f658f2fa0ad46b` | HEAD 2026-12-26T12:43:52Z；`v1.9.0` 2026-10-09T14:34:17Z |
| [LaplaceYoung/ansys-aedt-mcp](https://github.com/LaplaceYoung/ansys-aedt-mcp) | `NOASSERTION`（`LICENSE.md` 为 PolyForm-Noncommercial-1.0.0） | `main` | 2026-05-21T22:28:18Z | `65e70647fd98b60089e6ea452b37f7f3f2d9db27` | 2026-05-21T22:28:04Z |
| [MarkWengSTR/ansys-maxwell-EM-design-online](https://github.com/MarkWengSTR/ansys-maxwell-EM-design-online) | MIT | `master` | 2022-06-22T03:11:28Z | `f9bbc535c7637d8f34abb241acfb97d1bdbe4103` | 2021-09-02T07:51:19Z |
| [ejporter/maxpy](https://github.com/ejporter/maxpy) | MIT | `master` | 2019-09-22T21:23:13Z | `86725cfa955400511fc26f063dc296be9f190112` | 2019-09-22T21:22:25Z |
| [Sunidhi-Satika/Planar_Transformer](https://github.com/Sunidhi-Satika/Planar_Transformer) | **无**（GitHub API `null`，树中无 LICENSE/COPYING/NOTICE） | `main` | 2026-12-07T10:32:00Z | `2c30093df581b1f131aecf438c26b0724dc02987` | 2026-12-07T10:31:57Z |
| [Jairam-1/ansys-maxwell-pyaedt-mcp](https://github.com/Jairam-1/ansys-maxwell-pyaedt-mcp) | MIT | `master` | 2026-06-09T20:44:13Z | `34d9971c14e16967eed66345e69059a4a4e3b0bb` | 2026-06-09T20:41:56Z |

### 2.2 PLECS 相关（6 个）

| 仓库（URL） | 许可证 | 默认分支 | 最近 pushed（UTC） | 查看的 commit SHA（全） | HEAD 提交日期（UTC） |
|---|---|---|---|---|---|
| [tinix84/pyplecs](https://github.com/tinix84/pyplecs) | MIT | `master` | 2026-12-23T18:58:57Z | `8bad5d7f651699b1026f92d16c41786b2b8f0382` | 2026-12-23T18:58:24Z |
| [mtguerreiro/plecsutil](https://github.com/mtguerreiro/plecsutil) | BSD-3-Clause | `main` | 2025-06-29T11:45:32Z | `6a40ddd91157d2690e2292208d123f7338ae03ad` | 2025-06-29T11:37:16Z |
| [labourer-Lucas/PLECS-Testauto-Skill](https://github.com/labourer-Lucas/PLECS-Testauto-Skill) | **无**（API `null`，树中无 LICENSE） | `main` | 2026-08-31T09:46:32Z | `729ea156219f56fb3db9f60a855d6f90d21604e2` | 2026-08-31T09:46:32Z |
| [tinix84/plecs-expert-skill](https://github.com/tinix84/plecs-expert-skill) | MIT | `main` | 2026-12-26T20:03:24Z | `b01d16b36171cccd530aa975fa95e93d2cef65f0` | 2026-12-26T20:03:24Z |
| [TomBernoulli/PLECS-MCP](https://github.com/TomBernoulli/PLECS-MCP) | MIT | `main` | 2026-12-17T13:56:33Z | `7dfe7048bc83bf27aaf34063976d5a4452ea6168` | 2026-12-17T13:56:24Z |
| [plexim/matlab-jsonrpc](https://github.com/plexim/matlab-jsonrpc) | MIT | `main` | 2026-02-19T15:30:41Z | `890cb10ea4946b655d3b0fa3b04140eade4216aa` | 2026-02-19T15:30:37Z |

## 3. 仓库能力、可借鉴点与许可判断

### 3.1 Maxwell / PyAEDT

#### 3.1.1 ansys/pyaedt-examples（MIT）

- **实际读取**：`README.md`、完整 tree（521 个 blob）；通过 Contents API 读取 `examples/low_frequency/general/eddy_current.py`（4,337 字节，148 行，git blob `a33b08c5f30eeb47c9adbd62b8f224acacae1b36`）、`examples/low_frequency/magnetic/choke.py`、`examples/low_frequency/team_problem/asymmetric_conductor.py` 的关键段落及 `.github/workflows/ci.yml`。
- **核心能力**：Ansys 官方 PyAEDT 示例库。
  - [`eddy_current.py`](https://github.com/ansys/pyaedt-examples/blob/0009b3e49015c85650b260193c3e1acd346ad04a/examples/low_frequency/general/eddy_current.py)：**Maxwell 2D** 涡流/矩阵示例（详见 §4.1）。
  - [`choke.py`](https://github.com/ansys/pyaedt-examples/blob/0009b3e49015c85650b260193c3e1acd346ad04a/examples/low_frequency/magnetic/choke.py)：Maxwell 3D `solution_type="EddyCurrent"`；`assign_current` 在两个端面上加反向电流；`MatrixACMagnetic` + `assign_matrix`；`mesh.assign_skin_depth`；`create_setup` + `add_eddy_current_sweep`。**注意该示例没有调用 `analyze`**，只建到 setup/sweep。
  - [`asymmetric_conductor.py`](https://github.com/ansys/pyaedt-examples/blob/0009b3e49015c85650b260193c3e1acd346ad04a/examples/low_frequency/team_problem/asymmetric_conductor.py)：Maxwell 3D 涡流 TEAM 7 型导体板算例；用 `SolutionsMaxwell3D.ACMagnetic`、`create_setup` + `add_eddy_current_sweep`、`eddy_effects_on`、`materials.add_material`、`assign_current(solid=False)`、`analyze(cores=…)` 和 `post.create_fieldplot_surface`。这是三者中唯一既含 3D 涡流建模又执行 `analyze` 的示例。
- **可借鉴点**：矩阵约简与单位转换写法；3D 电流激励/涡流效应/集肤深度网格/setup 的 API 组合；`asymmetric_conductor.py` 中“实心导体保留涡流效应、绞合线圈关闭涡流效应”的物理区分。
- **复用判断**：仓库 MIT，可保留版权与许可声明后复用短片段；但示例面向 `AEDT_VERSION="2027.1"` 与 PyAEDT main，不可原样当作 1.9.0 验证通过的脚本。

#### 3.1.2 ansys/pyaedt（MIT）

- **实际读取**：标签 `v1.9.0` 的 `src/ansys/aedt/core/maxwell.py`、`maxwell_boundary.py`（经本地同源文件）、`generic/constants.py`、`generic/aedt_constants.py`、`modules/setup_templates.py`、`modules/solve_setup.py`、`visualization/post/common.py`、`application/design_solutions.py`、`application/analysis.py`；main 的 `maxwell.py` 分派表、标签/Release 元数据。
- **核心能力**：官方 AEDT Python 客户端。`v1.9.0` 于 2026-10-10 发布；main 最新 Release 为 `v1.12.0`（2026-12-18 发布），HEAD 提交为 2026-12-26。本地 1.9.0 已包含 `Maxwell3d`、`MatrixACMagnetic`/`SourceACMagnetic`、`assign_matrix`、`assign_current`、`assign_winding`、`eddy_effects_on`、`create_setup`、`SetupMaxwell.add_eddy_current_sweep`、`post.available_report_quantities/get_solution_data/create_report`。
- **可借鉴点**：直接以本机 1.9.0 源码为准确签名来源；`v1.9.0` 源码里的 docstring 示例存在滞后（如 `assign_matrix(assignment=[...])` 旧写法），以实际函数签名与代码为准。
- **复用判断**：MIT，可复用并保留声明；不要跨版本照搬 main 的 API 行为。

#### 3.1.3 LaplaceYoung/ansys-aedt-mcp（PolyForm-Noncommercial-1.0.0）

- **实际读取**：README（含工具表、验证段、Roadmap、License 段）、`LICENSE.md`、完整 tree（43 个 blob，含 `src/ansysmcp/*.py`、`tests/`、`docs/`）。
- **核心能力**：MCP 服务器，封装 PyAEDT 与原生 AEDT（`odesktop`/`oproject`/`odesign`/`oeditor`）调用；README 声称注册 109 个工具，覆盖会话、建模、材料、边界/激励、setup、扫参、后处理、导出；`pytest` 39 项通过，桌面/原生 smoke 在 AEDT 2024 R2 通过。Roadmap 仍列 “Expand canonical templates for … Maxwell 3D …”，说明 Maxwell 3D 涡流模板尚未作为成熟验证重点。
- **可借鉴点**：工具分层（环境发现/会话/项目/建模/求解/后处理/导出）与“无 AEDT 许可证的单元测试 + 有许可证的 smoke test”分离思路。
- **复用判断**：`LICENSE.md` 明确 SPDX `PolyForm-Noncommercial-1.0.0`，商业使用/再分发需另签协议；PM-DOS 不应复制其代码，只能作为架构阅读材料。

#### 3.1.4 MarkWengSTR/ansys-maxwell-EM-design-online（MIT）

- **实际读取**：README、完整 tree（35 个 blob）、`anmotordesign/software/project/ansys_python_interface.py`、`software/setting/analysis_setting.py`、`software/setting/model_setting.py`、`run.py` 关键行。
- **核心能力**：Flask + `win32com.client.Dispatch("Ansoft.ElectronicsDesktop")` 驱动 Maxwell 脚本，自动设计 10 极 12 槽表贴式永磁电机；`InsertDesign("Maxwell 2D", "Maxwell2DDesign1", "Transient", "")`，`InsertSetup("Transient", ...)`。技术栈为 Python 3.7.6、pywin32 227、2020 年前后的依赖。
- **可借鉴点**：按几何/材料/激励/网格/求解/报告拆分模块、HTTP 服务异步执行的工程分层。
- **复用判断**：MIT 可复用（保留声明），但对象是 **Maxwell 2D 瞬态电机**，不含涡流/3D 建模，技术栈过旧，实用复用价值低。

#### 3.1.5 ejporter/maxpy（MIT）

- **实际读取**：README、树（5 个文件：`maxpy.py`、`Example.ipynb`、`LICENSE`、`README.md`）；`maxpy.py` 关键行（427 行）。
- **核心能力**：2019 年的脚本生成器，`Maxwell(..., mode='Electrostatic')` 生成 IronPython 脚本（`import ScriptEnv`、`oEditor.CreateBox`、`oEditor.AssignMaterial`、`oModule.AssignVoltage`、`oModule.AssignMatrix`、`setup` 等），从 GDS 层叠做静电电容/耦合系数仿真。
- **可借鉴点**：仅“生成脚本再交给 AEDT 执行”的批处理思路。
- **复用判断**：MIT，可复用；但与 3D 涡流无关且已 7 年未更新，不建议作为技术基础。

#### 3.1.6 Sunidhi-Satika/Planar_Transformer（无许可证；只读参考）

- **实际读取**：README 全文（77 行）、完整 tree（122 个 blob）、`maxwell_q3d/build_maxwell.py`、`build_q3d.py`、`maxwell_template.py` 关键行。
- **核心能力**：3.3 kW LLC 平面变压器（E64/10/50、3C97、12 层 4 oz、12:12、120 kHz）的公开设计包，包含优化器、Maxwell 3D / Q3D 项目、Twin Builder 模型、Fluent 热结果与交接数据。README 第 24–26 行报告 Maxwell 3D 得到 `Lm=192.7 µH`、漏感 `4.55 µH`，Q3D 得到 `C(P,S)=86 pF`；第 42 行说明 `.aedtresults` 因过大未入库，需用 **ANSYS Electronics Desktop 2024 R1** 从已跟踪 `.aedt` 重算。仓库跟踪 [`maxwell_q3d/projects/maxwell_v2.aedt`](https://github.com/Sunidhi-Satika/Planar_Transformer/tree/2c30093df581b1f131aecf438c26b0724dc02987/maxwell_q3d) 与 `q3d_v2.aedt`。
- **3D 涡流脚本事实**（[`maxwell_q3d/maxwell_template.py`](https://github.com/Sunidhi-Satika/Planar_Transformer/blob/2c30093df581b1f131aecf438c26b0724dc02987/maxwell_q3d/maxwell_template.py)）：
  - L21：`oProject.InsertDesign("Maxwell 3D", P["name"], "EddyCurrent", "")`；
  - L27–32：`AddMaterial` 定义 `Ferroxcube_3C97` 等材料；L151 等创建 `Region`；
  - L163–174：`AssignCoilTerminal`（Positive/Negative、`Point out of terminal`）+ `AssignWindingGroup`（`Type:="Current"`、`IsSolid:=True`、Winding1/Winding2，含电流与匝数）；
  - L180–196：`MaxwellParameterSetup.AssignMatrix`，尝试多种 MatrixEntry 形式，源为 Winding1/Winding2；
  - L213–216：`InsertSetup("EddyCurrent", ...)`，含 `MaximumPasses`、`PercentError`、`SolveMatrixAtLast` 等；
  - L225：`oDesign.Analyze("Setup1")`；
  - L229–236：报告并导出 `Matrix1.L(Winding1,Winding1)`、`Matrix1.L(Winding2,Winding2)`、`Matrix1.L(Winding1,Winding2)` 及对应 `Matrix1.R(...)`；
  - L239–245：尝试 `SolidLoss`、`Ohmic_Loss`、`CoreLoss` 报告（失败被捕获记录）。
  - [`build_maxwell.py`](https://github.com/Sunidhi-Satika/Planar_Transformer/blob/2c30093df581b1f131aecf438c26b0724dc02987/maxwell_q3d/build_maxwell.py) L55 用 `ansysedt.exe -ng -batchoptions "" -RunScriptAndExit "<script>"` 无界面执行；`build_q3d.py` L22 将设计类型替换为 `Q3D Extractor`。
- **可借鉴点**：3D 涡流建模的完整步骤清单（几何→材料→端子/绕组→矩阵→setup→analyze→L/R/损耗导出）；把 `.aedt` 工程与 CSV/JSON 原始结果分离保存、不把大结果目录入库的证据组织方式；用 2D/3D/电路/热多工具交叉检查的思路。
- **复用判断**：**无许可证 = 默认保留所有权利**。不得复制代码、脚本或 `.aedt` 资产；其数值结果仅是第三方报告，不是 PM-DOS 的 L3 证据。README 引用 Zenodo DOI `10.5281/zenodo.22043332`，但本轮 Zenodo API 因 SSL 失败未取到，不能据此认定存在代码许可。

#### 3.1.7 Jairam-1/ansys-maxwell-pyaedt-mcp（MIT，第三方）

- **实际读取**：README、tree（13 个 blob）、`src/ansys_maxwell_pyaedt_mcp/tools.py` 关键段、`pyproject.toml`。
- **核心能力**：面向 Maxwell 的第三方 MCP 封装，声明依赖 `pyaedt>=1.0`；`tools.py` 中有 `set_solution_type`、`assign_coil`、`assign_winding`、`setup_eddy_current`（`create_setup` 后设 `Frequency`/`MaximumPasses`/`PercentError`）、`analyze`（`analyze_setup` 后检查 `setup.is_solved`，并警告 `analyze_setup` 可能已返回但未写出解数据）。
- **可借鉴点**：`analyze` 后检查 `setup.is_solved` 而不是只看无异常；把 mesh OOM/收敛失败作为真实失败处理。
- **复用判断**：MIT；但**不要直接复制其调用**：`assign_winding(..., current_value=current, ...)` 与本地 1.9.0 签名 `current=` 不符；用 `from pyaedt import ...` 旧命名空间；把线圈名列表传给 `assign_winding` 首参的语义也需核对；其测试未见真实 AEDT 求解证明。

### 3.2 PLECS

#### 3.2.1 tinix84/pyplecs（MIT）

- **实际读取**：README、完整 tree（205 个 blob）、`pyplecs/pyplecs.py`（557 行）关键行、`pyplecs/config.py`、`config/default.example.yml`、GitHub license API。
- **核心能力**：通过 XML-RPC 驱动 PLECS 的 Python 框架，含批处理/并行、结果缓存、REST API、Web 面板、MCP、GUI、优化等 extras；README 明确“Requires a licensed PLECS installation listening on XML-RPC port 1080”。
- **代码事实**：`pyplecs/config.py` L19 默认 `xmlrpc: {host: "localhost", port: 1080, timeout: 30}`；`pyplecs/pyplecs.py` L316 `port="1080"`、L318 `auto_launch=True`，L338–348 若 `localhost:1080` 不可达则调用 `ensure_plecs_running(...)` 尝试启动 `PLECS.exe`，L350 `xmlrpc.client.Server("http://localhost:"+port+"/RPC2")`；L396–422 `simulate_batch` 把选项列表传给 `self.server.plecs.simulate(modelName, opt_structs)`。
- **可借鉴点**：薄执行引擎、批量提交、结果缓存/清单的设计；默认 `auto_launch=True` 对 PM-DOS 是风险，若复用任何思路必须禁用自动启动并只连接用户已开启的 RPC。
- **复用判断**：MIT，可保留声明后复用；本轮不安装、不运行。

#### 3.2.2 mtguerreiro/plecsutil（BSD-3-Clause）

- **实际读取**：README、tree（54 个 blob）、`plecsutil/pi.py` 第 1–75 行、`plecsutil/__init__.py`。
- **核心能力**：轻量 Python 辅助库；README 说明未上 PyPI，需手工安装。
- **代码事实**：`plecsutil/pi.py` L4 `import xmlrpc.client`；L37 硬编码 `xmlrpc.client.Server("http://localhost:1080/RPC2")`；L38 `server.plecs.load(...)`；L40 `gen_m(...)` 在模型目录旁边写同名 `.m` 参数文件；L42–44 以 `{'OutputFormat': 'MatFile'}` 调 `simulate` 并用 `scipy.io.loadmat` 解析；L51–52 可选 `server.plecs.close(file)`。
- **可借鉴点**：最小 XML-RPC 流程与 `MatFile` 二进制结果解析；**副作用提醒**：它在模型旁写 `.m` 文件、直接 `load`/`close` 模型，PM-DOS 必须只对自有工作副本使用并避免 `close` 未保存的用户模型。
- **复用判断**：BSD-3-Clause，可复用但须保留版权声明/许可文本并避免背书条款；不直接复用硬编码路径与原地写文件行为。

#### 3.2.3 labourer-Lucas/PLECS-Testauto-Skill（无许可证；只读）

- **实际读取**：README（英文部分）、tree（10 个 blob）、`plecs-testauto/scripts/plecs_xmlrpc.py` 与 `references/rpc-api.md` 关键行。
- **核心能力**：针对 PLECS Standalone 5.0 的 Codex skill + 标准库 XML-RPC 客户端，支持参数扫描、批量/并行、Scope CSV、MatFile 解析、错误分类与离线假服务器测试；明确不覆盖 JSON-RPC/C-Script/Octave。
- **代码事实**：`plecs_xmlrpc.py` L63–65 拒绝非 `localhost` 主机，报错 “PLECS 5.0 RPC is local-only; use 'localhost' as the host.”；L189 默认 `endpoint = "http://localhost:1080"`；L195 `xmlrpc.client.ServerProxy(...)`。`rpc-api.md` L9 称 PLECS 5.0 需在 preferences 选择 **Enable server mode**，默认端口 1080，且 `close` 无条件关闭不保存。
- **可借鉴点**：本地主机强校验、XML-RPC fault/HTTP/连接失败/超时的错误分类、离线 fake server 测试。
- **复用判断**：**无 LICENSE，不得复制代码或文档文本**；同时注意其“Enable server mode”为 PLECS 5.0 第三方表述，本机 4.7.5 的偏好项名称需以本机 UI/官方 4.7 文档为准。

#### 3.2.4 tinix84/plecs-expert-skill（MIT）

- **实际读取**：README、tree（83 个 blob）、`skills/plecs-expert/references/rpc-api.md` 前 160 行。
- **核心能力**：面向多种 AI Agent 的 PLECS skill 集：入口、`.plecs` 语法、元件参数、原理图布局自动布线、C-Script、XML-RPC 参考；要求 PLECS 4.7 或更高且启用 XML-RPC。
- **代码/文档事实**：`rpc-api.md` L3 称 PLECS 在 `localhost:1080`（默认）暴露 XML-RPC，并说明 `pyplecs` 封装范围；L137 记 `OutputFormat` 为 `Plain`（默认）或 `MatFile`（PLECS 4.4 起）；L160 标注其字段笔记来自 PLECS 4.9。
- **可借鉴点**：`.plecs` 文件语法/布局参考、模型版本与字段笔记；与本机 4.7.5 较接近，但 4.9/5.0 行为仍不能直接假定。
- **复用判断**：MIT，可保留声明后复用文档/脚本思路。

#### 3.2.5 TomBernoulli/PLECS-MCP（MIT）

- **实际读取**：README、tree（67 个 blob）、`src/plecs_mcp/config.py`、`client.py`、`launcher.py` 关键行。
- **核心能力**：用 `fastmcp` 把 PLECS Standalone JSON-RPC 接口暴露为 MCP 工具（README 称 22/22 方法在 PLECS 5.0.7 验证过）；含 batch、异步任务、校验、结果落盘、写入白名单保护。
- **代码事实**：`config.py` L12 `DEFAULTS = {"host": "127.0.0.1", "port": 1080, "timeout": 30.0}`，环境变量 `PLECS_RPC_HOST/PORT/TIMEOUT`（或 `PLECS_HOST/PORT/TIMEOUT`）覆盖；`client.py` 为 JSON-RPC 2.0 over `httpx`；`launcher.py` L3–6 说明 “PLECS exposes no headless switch that enables RPC, so starting the GUI is the only portable option”，仅在 RPC 端口关闭时由 `plecs_connect` 自动启动 PLECS。README 要求 PLECS Standalone 本地运行且 **Preferences → RPC** 已启用（默认端口 1080）。
- **可借鉴点**：JSON-RPC 2.0 客户端结构、读写锁区分并发只读/串行写、写入保护（拒绝安装目录、限制可写根目录）；PM-DOS 不应采用自动启动 GUI 的行为。
- **复用判断**：MIT，可保留声明后复用客户端模式；其 5.0.7 方法覆盖不等于本机 4.7.5 全部可用。

#### 3.2.6 plexim/matlab-jsonrpc（MIT，官方 Plexim）

- **实际读取**：GitHub README、文件列表（`LICENSE`、`README.md`、`jsonrpc.m`）、仓库元数据。
- **核心能力**：Plexim 官方发布的 MATLAB/Octave JSON-RPC 2.0 客户端；`PROXY = jsonrpc('http://localhost:1080', 'Timeout', 10)` 后像调用对象方法一样调用 `proxy.plecs.*`；`jsonrpc` 使用 `WEBWRITE`，请求总是带 `id`，不支持 notification；README 版权为 2026 Plexim GmbH。
- **可借鉴点**：官方确认了“PLECS JSON-RPC 服务默认示例端口 1080、URL 为 `http://localhost:1080`”以及 JSON-RPC 2.0 协议形态。
- **复用判断**：MIT；但 PM-DOS 用 Python 标准库 XML-RPC 已足够，不必引入 MATLAB 客户端。

## 4. PyAEDT 1.9.0 + AEDT 2026 R1：Maxwell 3D 涡流 API 核对

> 以下均基于本地安装源码（与 `v1.9.0` 标签 blob 一致）的静态核对；**未执行**，运行期行为以实测探针为准。

### 4.1 `eddy_current.py` 到底做了什么（以及为什么不能直接照搬）

文件：[examples/low_frequency/general/eddy_current.py @ 0009b3e](https://github.com/ansys/pyaedt-examples/blob/0009b3e49015c85650b260193c3e1acd346ad04a/examples/low_frequency/general/eddy_current.py)（148 行）

| 行号 | 实际内容 | 对 PM-DOS 的含义 |
|---|---|---|
| L17, L44–58 | `download_file(source="maxwell_ec_reduced_matrix", name="m2d_eddy_current.aedt", ...)`；`Maxwell2d(project=project_path, version="2027.1", design="EC_Planar", non_graphical=False)` | **2D**，依赖下载的既有工程，且以 GUI 模式启动、要求 AEDT 2027.1；不是 3D 从零建模 |
| L27 | `AEDT_VERSION = "2027.1"` | 高于本机 AEDT 2026 R1（`v261`）与 PyAEDT 1.9.0 的发布组合 |
| L60–75 | 三个 `SourceACMagnetic(name=..., return_path="infinite")`；`MatrixACMagnetic(signal_sources=sources, matrix_name="Matrix1")`；`m2d.assign_matrix(matrix_args)` | 2D 线圈截面电流源 + 矩阵；`return_path` 对 3D 被忽略（`maxwell_boundary.py` L158–181 文档） |
| L83–84 | `matrix.join_series(["pri","sec"], matrix_name="ReducedMatrix1")`、`join_parallel(["sec","terz"], ...)` | 涡流 reduced matrix 的串/并联约简 |
| L91 | `m2d.analyze(setup=m2d.setup_names[0], cores=4, use_auto_settings=False)` | 直接求解已有 setup，没有创建 setup/几何/材料 |
| L98–127 | `available_report_quantities(report_category="EddyCurrent", display_type="Data Table", context={"Matrix1":"ReducedMatrix1"}, quantities_category="L")`；`create_report`、`get_solution_data`；`unit_converter(..., "Inductance", ... "uH")` | 读取约简矩阵电感并转 µH；**无损耗后处理** |
| L148 | `temp_folder.cleanup()` | 临时目录清理 |

**结论**：该文件适合借鉴“reduced matrix + `L` 报告 + 单位转换”的 2D 写法，但**不是**“新建 Maxwell3d、几何/材料/边界/激励/solve/损耗”的 3D 范例。main 上更接近 3D 涡流的是 `choke.py` 和 `asymmetric_conductor.py`，两者也都以 `AEDT_VERSION="2027.1"` 为目标。

### 4.2 1.9.0 兼容 API 清单（本地源码核对）

| 步骤 | 1.9.0 可用 API / 签名要点 | 本地源码位置与注意点 |
|---|---|---|
| 新建 3D 设计 | `Maxwell3d(project=None, design=None, solution_type=None, setup=None, version=None, non_graphical=False, new_desktop=False, close_on_exit=False, student_version=False, machine="", port=0, aedt_process_id=None, remove_lock=False)`；`solution_type="EddyCurrent"` 或 `SolutionsMaxwell3D.EddyCurrent`；默认解类型是 `Magnetostatic` | `maxwell.py` L2881–2916；`aedt_constants.py` L450–475（`solution_default="Magnetostatic"`，`EddyCurrent`/`AC Magnetic` 各自登记，默认 setup 均为 7）。构造时必须显式指定涡流解类型，并传 `version="2026.1"`、`non_graphical=True`、`new_desktop=True`（如需独立会话） |
| 几何 | `m3d.modeler.model_units = "mm"`；`create_box(origin, sizes, name=None, material=None, **kwargs)`；`create_cylinder(orientation, origin, radius, height, num_sides=0, name=None, material=None, **kwargs)`；`create_air_region(x_pos=..., x_neg=..., ...)`；`subtract(...)`、`section(...)`、`separate_bodies(...)`、`delete(...)`、`fit_all()` | `primitives_3d.py` L141、L212；`asymmetric_conductor.py` L171–180；`choke.py` L245 |
| 材料 | 内置 `"copper"`；`mat = m3d.materials.add_material("name")`，设 `mat.conductivity = ...`；`m3d.assign_material(assignment="obj", material="Copper")`；或建几何时 `material="..."` | `material_lib.py` L380 注释称 `add_material` 返回后需再更新材料；`asymmetric_conductor.py` L164–171 设置 `conductivity=3.526e7` 后建模；建议显式调用 `mat.update()` 并在保存后复核 |
| 边界 / 涡流效应 | `m3d.eddy_effects_on(assignment, enable_eddy_effects=True, enable_displacement_current=True) -> bool` | `maxwell.py` L638–739；只遍历 `get_all_conductors_names()`；对 EddyCurrent/ACMagnetic/TransientAPhi 写 `Displacement Current` 字段；无导体时报 `AEDTRuntimeError("No conductors defined in active design.")`。物理上需明确实心铜保留涡流、绞合线圈关闭涡流并关闭位移电流 |
| 电流激励 | `assign_current(assignment, amplitude=1, phase="0deg", solid=True, swap_direction=False, name=None, excitation_model="Single Potential") -> BoundaryObject`；数值 `amplitude` 自动加 `"A"`；`assignment` 为面 ID 列表时写入 `Faces`，为对象名时写入 `Objects` | `maxwell.py` L784–875；`choke.py` L169–210 用两个端面 + `swap_direction=False/True` 注入/流出；`asymmetric_conductor.py` L152–157 用 `solid=False` 表示绞合并关闭其涡流；`excitation_model` 仅对 A-Phi 求解器有效 |
| 线圈 / 绕组 | `assign_coil(assignment, conductors_number=1, polarity="Positive", name=None)`；`assign_winding(assignment=None, winding_type="Current", is_solid=True, current=1, resistance=0, inductance=0, voltage=0, parallel_branches=1, phase=0, name=None)`；`assign_winding` 会为每个 assignment 调 `assign_coil` 并 `add_winding_coils` | `maxwell.py` L1490、L1354–1448；`assignment` 是线圈端子面（不是线圈名）；`current` 用安培、`resistance` 欧姆、`inductance` H；电流源多匝场景需注意 `conductors_number`/串联分支语义与 Planar 模板中的 `AssignCoilTerminal` 对应关系 |
| 电压激励 | `assign_voltage(assignment, amplitude=1, name=None, excitation_model="Single Potential", initial_current=0, swap_direction=False, phase=0, has_initial_current=False)` | **单位陷阱**：`maxwell.py` L1183 将数值 `amplitude` 转为 `f"{amplitude}mV"`（文档也写 mV）；若用电压激励必须传带单位字符串（如 `"10V"`），否则默认按 mV |
| 矩阵 | `MatrixACMagnetic(signal_sources=[SourceACMagnetic(name=...)])`；`m3d.assign_matrix(args)`；`matrix.join_series(sources=[...], matrix_name=...)` / `join_parallel(...)` | `maxwell_boundary.py` L158、L184、L622、L651；`maxwell.py` L342–499。**1.9.0 的 `assign_matrix` 分派表仅含 Electrostatic/ACConduction/DCConduction/Magnetostatic/ACMagnetic/ACMagneticAPhi，不含 `"EddyCurrent"` 键**（L473–486）；若 `m3d.solution_type` 运行期是 `"EddyCurrent"` 将抛 `AEDTRuntimeError`；`join_series` 前置检查也依赖 `solution_type in [SolutionsMaxwell3D.EddyCurrent, ACMagnetic]`（`maxwell_boundary.py` L683） |
| Setup / 扫频 | `setup = m3d.create_setup(name="Setup_EC", setup_type="EddyCurrent")` 或省略 `setup_type`（取 `default_setup=7`）；随后 `setup.props["Frequency"]="100kHz"`、`MaximumPasses`、`PercentError`、`PercentRefinement`、`UseHighOrderShapeFunc`、`HasSweepSetup` 等；`setup.add_eddy_current_sweep(sweep_type="SinglePoints"|"LinearStep"|"LinearCount"|"LogScale", start_frequency, stop_frequency, step_size, units="Hz", clear=True, save_all_fields=True)`；最后 `setup.update()` | `maxwell.py` L2589–2643；`setup_templates.py` L314–334 默认 `Frequency="60Hz"`、`MaximumPasses=6`、`PercentError=1`、`PercentRefinement=30`；`solve_setup.py` L4281–4370。**注意**：`create_setup(**kwargs)` 对 `setup[arg_name] is None` 的键直接跳过（L2638–2640），拼错关键字不会报错；建议显式赋 `setup.props[...]` 并 `setup.update()` 后回读核对 |
| 求解 | 没有 `m3d.solve()`；用 `m3d.analyze(setup="Setup_EC", cores=4, use_auto_settings=..., blocking=True) -> bool`（会先 `save_project()` 再 `analyze_setup`）或 `m3d.analyze_setup(...)`；求解后用 `setup.is_solved`、消息窗口/日志与结果数据独立核验 | `analysis.py` L1752–1837、L1816 `self.save_project()`；`solve_setup.py` 中 `is_solved` 属性；第三方 `Jairam-1` 也警告 `analyze_setup` 可能正常返回但未写出解数据。不能把 `analyze()` 返回/无异常当求解成功 |
| 保存/释放 | `m3d.save_project(file_name=None, overwrite=True, refresh_ids=False)`；`m3d.release_desktop(close_projects=True, close_desktop=True)` | `application/design.py` L3114、L4553；失败路径也要保存日志与状态 |
| 后处理（损耗/电感） | `m3d.post.available_report_quantities(report_category=..., display_type="Data Table", quantities_category=..., context={"Matrix1": "ReducedMatrix1"})`；`m3d.post.create_report(expressions=..., context=..., plot_type="Data Table", setup_sweep_name="Setup1 : LastAdaptive", plot_name=..., report_category=...)`；`data = m3d.post.get_solution_data(expressions=..., context=..., report_category=..., setup_sweep_name=... )`；`data.get_expression_data(formula="magnitude")` | `post/common.py` L350–434、L1638、L1863；**L421–425：AEDT ≥ 2025.2 时 `available_report_quantities` 自动把 `"EddyCurrent"` 改成 `"AC Magnetic"` 并 warning**；但 `_get_report_object`（L1455 起）本身不自动改 `report_category`，所以拿到 quantities 后建报告/取数据应使用实际有效的 category（或先查 `available_report_types()`）。`eddy_current.py` 的 `quantities_category="L"` + `unit_converter` 可照思路用于电感；损耗表达式不要硬编码，先用 `available_report_quantities` 枚举（Planar 模板在 AEDT 2024 R1 用过 `SolidLoss`/`Ohmic_Loss`/`CoreLoss`，2026 R1 名称与类别未实测） |

### 4.3 关键版本/API 陷阱汇总

1. **`EddyCurrent` vs `AC Magnetic` 的版本化别名**：`generic/constants.py` L1319–1361 的 `SolutionsMaxwell3D` 把 `EddyCurrent` 与 `ACMagnetic` 都指向 `"AC Magnetic"`（在无版本上下文/2026 上下文下）；`DynamicMeta`（L816–864）在 `settings.aedt_version <= "2025.1"` 时才会映射到 `"EddyCurrent"`。同时 `aedt_constants.py` 的 `Maxwell3dConstants.solution_types` 同时存在键 `"EddyCurrent"`（native name `EddyCurrent`）和 `"AC Magnetic"`（native name `AC Magnetic`）。因此：**构造参数用字符串、运行期 `m3d.solution_type`、枚举常量、报告类别四者可能不是同一个字符串**。
2. **1.9.0 `assign_matrix` 对 `EddyCurrent` 的静态缺口**：`maxwell.py` L473–483 的分派表无 `SolutionsMaxwell3D.EddyCurrent`/`"EddyCurrent"`；这在本地 1.9.0 源码与上游 `v1.9.0` 中完全一致。main（1.12+）分派表新增的是 `ACMagneticwithDC`，仍未列出 `"EddyCurrent"` 字面键。若在 2026 R1 上 `solution_type="EddyCurrent"` 使运行期字符串为 `"EddyCurrent"`，矩阵路径会失败；反之若 AEDT 2026 R1 将原生值规范化为 `"AC Magnetic"` 则可能可用，**必须实测**。ACMagnetic 路径（`solution_type="AC Magnetic"`）在 1.9.0 的映射更自洽。
3. **报告类别重映射只在 `available_report_quantities` 中**：AEDT ≥ 2025.2 的 EddyCurrent 报告类别已不存在（源码注释 L422）；在 1.9.0 中自动改写只发生在这个方法，`create_report/get_solution_data` 要显式给对类别。
4. **矩阵/线圈包装器 API 漂移**：`Jairam-1` 的 `assign_winding(current_value=...)` 是错误关键字；`ansys/pyaedt-examples` 的 `choke.py` 在 main 上依赖 `assign_matrix` 接受 EddyCurrent 上下文——这些都不能证明在 1.9.0 可用。以本地安装函数签名为唯一签名依据。
5. **`create_setup` 静默忽略未知关键字**：未知/不匹配的 kwarg 由于 `setup[arg_name] is None` 被跳过；务必回读 `setup.props` 并保存设置快照。
6. **单位**：`assign_current` 数值自动按 A，`assign_voltage` 数值自动按 **mV**（L1183），`assign_winding` 的 `current` 按 A、`phase` 按 deg（`value_with_units`）。PM-DOS 内部 SI 单位在写入前必须显式带单位字符串或做单位转换。
7. **`eddy_effects_on` 只认导体对象**：无导体对象会抛错；要区分实心铜（`solid=True`、涡流开）与绞合线圈（`solid=False`、涡流关）；`enable_displacement_current` 在 EddyCurrent 下是否写入取决于运行期 `solution_type` 是否命中别名列表（L697–710），实测时回读边界属性。
8. **`analyze` 不是验证**：`analysis.py` 会先 `save_project()`；`is_solved` 仍须单独检查，收敛/网格/能量与量级后验由 PM-DOS 记录。

### 4.4 1.9.0 参考调用骨架（仅语法示意，UNVERIFIED，未执行）

```python
# 仅用于说明 1.9.0 签名；几何尺寸/端子面/激励必须用真实 PM-DOS 几何替换。
from ansys.aedt.core import Maxwell3d

m3d = Maxwell3d(
    project=r"...\pmdos_ec_coupon.aedt",
    design="EC_Coupon",
    solution_type="EddyCurrent",   # 若矩阵 API 报 AEDTRuntimeError，先实测 "AC Magnetic" 路径
    version="2026.1",
    non_graphical=True,
    new_desktop=True,
)
m3d.modeler.model_units = "mm"
m3d.modeler.create_box(origin=[0, 0, 0], sizes=[10, 5, 0.07],
                       name="cu_solid", material="copper")
# ... 真实几何：闭合导电路径 + 两个端子面（参考 choke.py 的 assign_current 双端面写法）...
# m3d.assign_current(assignment=[face_in, face_out], amplitude="1A",
#                    phase="0deg", solid=True, name="I_drive")
m3d.eddy_effects_on(assignment=["cu_solid"], enable_eddy_effects=True,
                    enable_displacement_current=False)
setup = m3d.create_setup(name="Setup_EC")       # 默认 setup type 7 = EddyCurrent
setup.props["Frequency"] = "100kHz"
setup.props["MaximumPasses"] = 10
setup.props["PercentError"] = 1.0
setup.update()

ok = m3d.analyze(setup="Setup_EC", cores=4)    # 没有 m3d.solve()
# 必须记录: ok、setup.is_solved、solver 日志、网格/收敛、原始输出；不能只看 ok。
# 矩阵（若已实测确认 m3d.solution_type 为 "AC Magnetic"）：
# from ansys.aedt.core.modules.boundary.maxwell_boundary import MatrixACMagnetic, SourceACMagnetic
# matrix = m3d.assign_matrix(MatrixACMagnetic(
#     signal_sources=[SourceACMagnetic(name="I_drive")], matrix_name="Matrix1"))
# 后处理先枚举类别/量再取数据：
# q = m3d.post.available_report_quantities(report_category="AC Magnetic",
#         display_type="Data Table", quantities_category="L",
#         context={"Matrix1": "Matrix1"})
# m3d.save_project(); m3d.release_desktop(close_projects=True, close_desktop=True)
```

> 该骨架未建立有效闭合激励与空气域、未运行，只证明调用的参数名称存在于 1.9.0 源码；不得作为“已可求解”的声明。

## 5. PLECS Standalone 自动化事实

### 5.1 官方文档（PLECS 5.0 手册；“Simulation Scripts” 页）

来源：<https://docs.plexim.com/plecs/5.0/scripting>（2026-12-28 读取）

- PLECS Standalone 提供两种脚本方式：内置 Octave 仿真脚本，以及外部程序通过 RPC 控制 PLECS。
- **RPC 接口**：PLECS 作为 HTTP 服务器处理 XML-RPC 或 JSON-RPC 请求，自动识别协议并用同一协议响应；“Changed in PLECS 4.6: Added support for JSON-RPC.”
- **默认禁用**（原文）：“The RPC interface in PLECS is disabled by default. It must be enabled in the PLECS preferences before a connection can be established. The TCP port to use can also be configured in the PLECS preferences.”
- **仅本机**（原文）：“RPC connections to PLECS are only allowed from clients running on the same computer as PLECS. Therefore, the connection should always be initiated using `localhost` in the server URL.”
- 示例默认 TCP 端口 `1080`：Python XML-RPC 用 `xmlrpc.client.ServerProxy("http://localhost:1080")`；MATLAB JSON-RPC 用官方 `jsonrpc('http://localhost:1080')`。
- **阻塞语义**：“Running a simulation is a blocking command. The RPC server can execute only one blocking command at a time and will answer requests to execute a second blocking command with an error message.” 并行需传选项列表（4.6 起，由 PLECS 分发到 CPU 核）。
- **命令与选项**：`plecs.load(mdlFileName)` 要求绝对路径；`plecs.close(mdlName)` **无条件关闭且不保存**（即使有未保存修改）；`plecs.simulate(mdlName, optStruct)`、`plecs.analyze(mdlName, analysisName, optStruct)`；`optStruct` 可含 `OutputFormat`（`Plain` 默认/RPC 结构；`MatFile` 二进制，4.4 起）、`ModelVars`、`SolverOpts`、`AnalysisOpts`。`SolverOpts` 含 `Solver`、`StartTime`、`TimeSpan`、`Timeout`、`MaxStep`、`InitStep`、`FixedStep`、`OutputTimes` 等。
- 官方 Demo “Buck Converter with Parameter Sweep”（<https://docs.plexim.com/plecs-demos/power-supplies/buck-converter-with-parameter-sweep>）再次说明：使用外部 Python/MATLAB 脚本走 RPC 时，需在 **PLECS Preferences + General** 启用并把端口设为 `1080`，且需先手动启动 PLECS；Python XML-RPC 客户端示例使用 `http://localhost:1080/RPC2`。

### 5.2 本机版本与证据边界

- `D:\PLECS\PLECS.exe` 的 `ProductVersion` 为 **4.7.5**；`D:\PLECS\PLECS_server.exe` 存在（文件版本资源为空）。PLECS 4.7 处于“4.6 已加入 JSON-RPC、早于 5.0”区间；4.7 是否具备 5.0 文档中的全部命令/偏好项文案未实测，不能把 5.0 文档逐条等同于本机行为。
- 本机已存在多个用户 PLECS 进程；本轮**没有**枚举/修改 PLECS 配置，**没有**尝试连接 `localhost:1080`，**没有**调用 `plecs_server`/`PLECS.exe`/`plecs.simulate`。因此“本机 RPC 是否已启用/端口是否为 1080”是 `UNKNOWN`（官方默认是禁用）。
- 开源代码事实与官方文档一致：所有检索到的 Python 实现都指向 `localhost`/`127.0.0.1` 的 `1080` 端口；`pyplecs`、`TomBernoulli/PLECS-MCP` 在端口不可达时会尝试自动启动 PLECS GUI（`pyplecs` 默认 `auto_launch=True`），这与 PM-DOS “不自动启动/不改用户进程”的边界冲突，若未来复用必须关闭自动启动。

### 5.3 对 PM-DOS M09 的先决条件

1. **RPC 启用只能由用户在 PLECS GUI 中手动完成**（官方默认禁用；不能由仓库脚本改配置，也不能假定 `PLECS_server.exe` 存在就等于 RPC 已开启）。
2. **优先使用标准库 XML-RPC**（`xmlrpc.client.ServerProxy("http://localhost:1080")`）做最小闭环；JSON-RPC 4.7.5 虽在 4.6+ 支持范围内，但现有 Python JSON-RPC 实现多按 PLECS 5.0/5.0.7 验证，先用 XML-RPC 降低版本变量。
3. **只操作 PM-DOS 自有副本**：`load` 绝对路径指向工作副本；不碰 `LLC16K.plecs` 原文件；不要对用户模型调用无条件不保存的 `close`，除非确认操作对象是自有临时副本。
4. **先探测再排队**：若 `localhost:1080` 连接失败/超时，记录 `BLOCKED/UNVERIFIED` 的真实错误，不自动启动 PLECS；成功跑通一个最小模型后，才把波形/损耗写入 run manifest（PLECS 版本、模型 SHA-256、`ModelVars`/`SolverOpts`、`OutputFormat`、日志哈希、结果哈希）。

## 6. 对 PM-DOS 的真实下一步建议（按优先级）

1. **先做“不会求解”的 1.9.0 + 2026 R1 兼容性探针（M08，独立 opt-in 脚本）**：仅在用户明确授权启动 AEDT 时，在临时目录以 `non_graphical=True`、`solution_type="EddyCurrent"` 新建空 `Maxwell3d`，把 `m3d.solution_type` 原值、`SolutionsMaxwell3D.EddyCurrent` 值、`available_report_types()`、`create_setup` 默认 `setup.props` 写入 JSON/日志；若空会话中可安全尝试 `assign_matrix`，记录是否抛 `AEDTRuntimeError`。该探针不接入默认测试/CI，结果仅用于接口兼容判定，不标为仿真结果。
2. **建立 Maxwell 3D 涡流 A/B 两级最小验证（真实、可回滚）**：
   - **A 级（接口 smoke，比合同 A 更小）**：单块实心铜导体 + 两个端子面 `assign_current` + 空气域 + `eddy_effects_on(enable_displacement_current=False)` + `create_setup("Setup_EC")`，在 100 kHz/400 kHz、两档网格下真实求解；确认 `is_solved`、日志收敛、损耗随频率/网格的合理趋势。A 失败就记录 `FAILED` 根因，不进入 B。
   - **B 级（合同 `A_ideal_winding` → `B_copper_stackup`）**：用 PM-DOS 自己几何生成器做单层平面铜箔 → 带过孔的简化叠层；在 A 通过后再引入 `assign_winding`/矩阵 L、R 与损耗提取，并与 L1 Dowell/解析估算在同几何同频率下对照；只有实际求解 + 后验检查通过才把样本标 L3，第三方 Planar_Transformer 数值仅作外部参照。
3. **为 1.9.0/2026 R1 做出接口决策并写离线回归**：若探针显示 `solution_type="EddyCurrent"` 与矩阵/损耗 API 不匹配，则矩阵工作流统一按 `"AC Magnetic"` 构造（同时在 manifest 记录原生字符串），或走单独的 PyAEDT 升级评估（属于额外变更，不在本任务内）；离线测试至少覆盖：匿名分派表缺 `"EddyCurrent"`、`create_setup` 未知 kwarg 被跳过、`assign_voltage` 数值按 mV、`analyze` 前自动 `save_project`、`is_solved` 需单独检查、`available_report_quantities` 的 `EddyCurrent→AC Magnetic` 改写。
4. **建立许可白名单与来源记录**：只允许 MIT/BSD-3 仓库的短片段进入后续候选（保留版权/许可声明）；`LaplaceYoung`（PolyForm-NC）、`Planar_Transformer`（无）、`labourer-Lucas`（无）只读不复制；若借鉴其思路，在后续文档/提交中记录完整 URL + commit SHA；不把第三方 `.aedt`/CSV/结果复制进 PM-DOS 证据目录。
5. **M09 先做“只探测不启动”的端口可达性检查**：在用户明确确认 PLECS RPC 已手动开启前，PM-DOS 不应尝试启动 `PLECS.exe`/`PLECS_server.exe`；若做 `localhost:1080` 连接探测，用 1–2 s 超时并原样记录失败（`ConnectionRefusedError`/超时），保持 `INSTALLED_UNVERIFIED_AUTOMATION`。确认用户已在 PLECS Preferences 启用后再推进。
6. **M09 首跑最小闭环（仅在先决条件满足后）**：复制一个 PM-DOS 自有小模型到工作目录 → `xmlrpc.client.ServerProxy("http://localhost:1080")` → `plecs.load(绝对路径)` → `plecs.simulate(name, {"OutputFormat":"Plain","ModelVars":{...},"SolverOpts":{...}})` → 立即落盘 run manifest（PLECS 4.7.5、模型 SHA-256、选项、原始结果/日志哈希）→ 只在自有副本上 `close`；不在用户原始 `LLC16K.plecs` 上试验。
7. **更新状态与报告的门槛**：在真实运行和证据入库前，`status_matrix.md` / `README.md` 中 M08、M09 保持 `CONTRACT_ONLY / UNVERIFIED_LIVE`；未来报告应区分“PyAEDT 包装器调用”和“原生 AEDT 脚本调用”（Planar 模板走原生 COM 脚本，不等同于 PyAEDT 1.9.0 验证）；每次探测都保留原始错误文本以便回查。

## 7. 仍未验证 / 风险

- `UNVERIFIED`：没有执行任何 Maxwell 3D 涡流求解或 PLECS 仿真；没有验证 Ansys 许可证可用性、收敛性、网格无关性、AC 损耗/电感数值精度。
- `UNKNOWN`：AEDT 2026 R1 上 `Maxwell3d(solution_type="EddyCurrent")` 的 `m3d.solution_type` 实际返回值；1.9.0 `assign_matrix` 是否因此失败；2026 R1 的损耗报告表达式/类别名称；本机 PLECS 4.7.5 的 RPC 是否启用、偏好项文案及 5.0 文档命令的逐条可用性。
- `UNVERIFIED`：`Jairam-1` 等第三方封装在真实 AEDT 上的行为；Planar_Transformer 的 Zenodo 记录许可（本轮 Zenodo API SSL 失败）；`ansys/pyaedt-examples` 示例在 1.9.0 + 2026 R1 上是否可运行。
- **物理/发布边界**：本文任何 API 或第三方结果都不构成 AC 铜损、绝缘、热或制造验证；所有硬件仍为 `NOT_RELEASED`。

## 附录 A：本地安装与 `v1.9.0` 一致性核对

本地路径前缀：`D:\DevTools\Python313\Lib\site-packages\ansys\aedt\core\`。Git blob SHA 计算方式与 GitHub Contents API 返回的 `sha` 一致：

| 本地相对路径 | 上游 `v1.9.0` blob SHA（= 本地） | 字节数 |
|---|---|---|
| `maxwell.py` | `9056c16f29f52047c101669804bc0b65d1109604` | 178,416 |
| `generic/constants.py` | `b72f9390d94fee5581e34e3d869849f1db10f12b` | 101,129 |
| `generic/aedt_constants.py` | `93ab7f934d2added80f7468faa294746ebb246e8` | 37,445 |
| `visualization/post/common.py` | `589d72fcaf4564acb42f7e6fced8646865ce8661` | 133,455 |
| `modules/setup_templates.py` | `ef1fd5825114f4b995431a6f3f97ecb151fa1b63` | 85,695 |
| `application/analysis.py` | `073d4c3d08662364170b65af800dc7fd69e0bb80` | 113,468 |
| `application/design.py` | `2e8a151707980f760bc1d78ca0b27cf3a539ce43` | 181,535 |

## 附录 B：主要引用链接

- PyAEDT 示例：<https://github.com/ansys/pyaedt-examples/blob/0009b3e49015c85650b260193c3e1acd346ad04a/examples/low_frequency/general/eddy_current.py>、`.../magnetic/choke.py`、`.../team_problem/asymmetric_conductor.py`
- PyAEDT `v1.9.0` 源码：<https://github.com/ansys/pyaedt/blob/v1.9.0/src/ansys/aedt/core/maxwell.py>、`.../modules/boundary/maxwell_boundary.py`、`.../generic/constants.py`、`.../generic/aedt_constants.py`、`.../visualization/post/common.py`
- Planar_Transformer：<https://github.com/Sunidhi-Satika/Planar_Transformer/tree/2c30093df581b1f131aecf438c26b0724dc02987/maxwell_q3d>
- PLECS 官方文档：<https://docs.plexim.com/plecs/5.0/scripting>、<https://docs.plexim.com/plecs-demos/power-supplies/buck-converter-with-parameter-sweep>、<https://github.com/plexim/matlab-jsonrpc>
- PyAEDT 安装路径说明：<https://aedt.docs.pyansys.com/version/stable/Getting_started/Installation.html>

（全部链接读取日期：2026-12-28；GitHub 仓库状态为当日 API 快照。）
