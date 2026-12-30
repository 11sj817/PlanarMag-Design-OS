# VALIDATION_MATRIX — 任务书交付要求 vs 实际证据（V1.0-dev Round 2）

## V1.0-dev 第二轮 · PM-V1-R2 · 2026-12-30

|项目|状态|验收边界|
|---|---|---|
|参数、布线、损耗与多目标约束|VERIFIED|4:1、8:2、SPPS、PSPS，硬约束与候选重算。旧 E0141 仅存档|
|FEMM 与复排|VERIFIED|12 种求解输入，含重复性共 15 条、30 份双网格原生解。峰值筛选 144 → 7 → 2|
|候选应用、版本、对比与导出|VERIFIED|JS 事件接实际 HTTP，保存两版，CLI 同输入复排 E0036、E0115。浏览器视觉待验|
|KiCad 研究板|VERIFIED|12 次原生回读，DRC 和未连均 0，硬件 NOT_RELEASED|
|PLECS|PARTIAL|原 9:4:4 模型热启动 40 周期可用，4:1 教学候选需独立工况|
|Maxwell B/C|BLOCKED|已生成规格，B 阶段门槛 8.69 GiB，外部 AEDT 存在。按实际预检放行|
|热与材料|UNVERIFIED|示教热阻下迭代数值收敛，3C95 外推，待校准|
|主动学习与实测|PARTIAL|局部 DC 留出复核仅限研究，本机实测 0 条|

[第二轮简报与复跑证据](docs/v1/round2.md)

---

## 历史记录 · 上一轮

**判定规则**：`VERIFIED`=本轮在交付版本/范围实际运行且符合预期；`PARTIAL`=部分交付/仅离线或仅既有数据；`UNVERIFIED`=未验证/缺证据；`BLOCKED`=外部条件阻塞；`NOT_RELEASED`=硬件/制造（始终）。软件测试通过只证明软件行为，不替代物理/实验验证。

## A. 任务书 §五 最终软件交付 20 项

| # | 交付要求 | 状态 | 实际证据/缺口 |
|---|---|---|---|
| 1 | 一键环境诊断 | **VERIFIED (软件)** | `python -m planarmag.studio.environment`；16 tests；真实扫描输出 `artifacts/v1_studio/logs/environment_scan.json` |
| 2 | 一键启动程序 | **VERIFIED (软件)** | `python scripts/run_studio.py`；HTTP `/api/health`；`tests/test_studio_service.py` |
| 3 | 中文图形化界面 | **VERIFIED (软件)** | 16 面板中文 SPA；Chrome 实测 0 console/page 错误、16 nav、3 预览、Pareto SVG、7 格式导出；`ui_screenshots/` |
| 4 | 完整参数输入系统 | **VERIFIED (软件)** | 项目 JSON 表单/保存/校验；`projects/V1-STUDIO-DEMO/project.json`；`POST /api/project` |
| 5 | 可直接运行的示例工程 | **VERIFIED (教学示例)** | 100 W 48V/12V 200 kHz 4 层 SPPS；理论/绕组/几何/过孔/端接/优化全链路跑通；磁芯几何为教学假设 |
| 6 | 自动仿真调度系统 | **VERIFIED (离线)** | SQLite WAL/跨进程锁/去重/超时/暂停恢复取消/重启恢复；18 tests×5；主控 workflow job 通过 |
| 7 | 自动绘制二维绕组图 | **VERIFIED (软件)** | `layers_top.svg`/`cross_section.svg`/`preview.png` 实际生成；几何页 3 图显示 |
| 8 | 三维变压器模型 | **PARTIAL** | 参数化 3D `model.obj` + 多视图几何（T06）；SPPS 研究几何/STEP 既有（T14 前轮）；完整 8/16 层四柱/磁集成 3-D 未建/未求解 |
| 9 | 电磁仿真结果 | **PARTIAL** | 本轮新增 FEMM DC `VERIFIED_LIVE_DC` + PLECS 20+20 `PASS_20PLUS20_HOT_START_NUMERICS_ONLY`；复用既有 Maxwell 2via/SPPS/PM020；新 Maxwell 完整 A–F 为干跑/`BLOCKED` |
| 10 | 可编辑 PCB 研究文件 | **PARTIAL** | `board.kicad_pcb` 真实可编辑 + `kicad-cli` DRC 0/0；仅简化单网络 `VIA_GROUP` 过孔阵列，不是完整 SPPS PCB/无内层走线/Gerber |
| 11 | 参数扫描工具 | **VERIFIED (软件)** | `list_femm_cases`/sweep、`optimizer` enumerate/sweep、任务队列；未在本轮执行大规模真实扫描 |
| 12 | AI 预测工具 | **PARTIAL/VERIFIED_RESEARCH** | DataLab `v001` GPR `CANDIDATE_RESEARCH_ONLY`（TEST R²=0.99856/MAPE=0.228%）；仅固定 DC coupon，其他算法 UNVERIFIED；域外回退 |
| 13 | Pareto 优化工具 | **VERIFIED (研究筛选)** | 实际 demo NSGA-II 22 Pareto（156 唯一评估），原生 SVG 图；全部候选 `HIGH_FIDELITY_REVIEW_REQUIRED`，非设计结论 |
| 14 | 仿真数据库 | **VERIFIED (软件)** | `research.sqlite` 150 runs/426 samples；历史 82 L2/来源哈希；只读导入不改原库 |
| 15 | 文献知识库 | **VERIFIED (本地只读)** | 16 数据文件/1093 记录/182 DOI/376 作者；无网络/Zotero 写；实时外部检索未执行 |
| 16 | 实验数据导入工具 | **VERIFIED (软件；真实 L4=0)** | `l4_template`/`import_l4_record`/strict 哈希/合成隔离；20 QA tests；真实测量 0 |
| 17 | 自动生成报告功能 | **VERIFIED (软件)** | MD/HTML/JSON/CSV/XLSX/DOCX/PDF 7 格式实际文件；`tests/test_studio_service.py` + Chrome 导出实测 |
| 18 | 用户使用手册 | **VERIFIED (文档)** | `docs/v1/environment_setup.md`、`studio_ui.md`、`V1_RESEARCH_REPORT.md` §7 |
| 19 | 开发者接口文档 | **VERIFIED (文档)** | `docs/v1/STUDIO_API_CONTRACT.md` + 20 个模块文档 + 模块 docstring |
| 20 | 完整验收报告 | **PARTIAL (软件/数据/记录已复核；物理/实验未全)** | `V1_RESEARCH_REPORT.md`、QA 163 项（162 PASS/0 FAIL/1 UNVERIFIED 当未跑测试）、626/626 测试；T20 独立审计复审后 **42 项：34 PASS / 0 FAIL / 8 UNVERIFIED**，F1–F4 全部 CLOSED，总体 `PARTIAL`；8 项未验证含 Maxwell 3-D A–F/AC 闭合/PLECS 冷启动/热/论文/L4/离线 push（`artifacts/v1_studio/qa/final_independent_audit.md/json`） |

## B. 任务书 §六 质量门槛（研究初筛，不是行业标准）

| 检查 | 门槛 | 本轮结果 | 判定 |
|---|---|---|---|
| 独立计算/公式/单位 | 与手算一致，无伪造 | QA 独立手算 15 项 PASS；services/tests 单位 SI | **VERIFIED_SOFTWARE** |
| 电流守恒（端接，既有 PM020） | ≤1%（任务建议）/≤2%（config） | 48 行 max 0.046278% | VERIFIED（既有数据复核） |
| 有功平衡（DC，既有） | ≤3% | DC V/I 与 P/I² max 3.162e-12 | **VERIFIED_DC** |
| 有功独立闭合（AC，既有） | ≤3% 独立 | V=Z·I 与 SolidLoss 同源；独立闭合 | **UNVERIFIED** |
| 网格加密 Rac（既有） | ≤3% | R max 0.1503% | VERIFIED；Jmax 12/16 未收敛 |
| PLECS 相邻窗口 RMS | ≤1% | 本轮 20+20 热启动 PASS，半窗 max 0.0499% | **VERIFIED_20+20_HOT_START_NUMERICS_ONLY**；冷启动/热稳态 UNVERIFIED |
| 三维 Maxwell 完整变压器 | 真实求解+独立端子+网格/重复 | 新运行 BLOCKED；A–F 干跑 | **UNVERIFIED/BLOCKED** |
| 热/绝缘/EMC | 显式输入或实验 | 仅 L0 集总/原型；无实验 | **UNVERIFIED**（硬件 NOT_RELEASED） |
| 训练数据泄漏/域门禁 | 无跨 split 同族/重复网格 | DataLab 检查组 PASS；域外回退测试 | **VERIFIED_SOFTWARE**（模型仅研究候选） |
| 真实 L4 实验 | 有审批/原始哈希/实测 | 真实 L4=0，模板/校验就绪 | **NOT_EXECUTED / L4=0** |

## C. 本轮最终独立复核
- Studio 测试：`artifacts/v1_studio/validation/studio_tests.json`（22/22 模块、626 tests、`VERIFIED_OFFLINE`）。
- 主控 UI：`artifacts/v1_studio/logs/ui_parent_verify.json`（`ok=true`）。
- QA 预检：`artifacts/v1_studio/validation/qa_pre_final.json`（163 项：162 PASS/0 FAIL/1 UNVERIFIED）。
- T20 最终独立审计（复审后）：`artifacts/v1_studio/qa/final_independent_audit.md/json` — 总体 `PARTIAL`；42 项 34 PASS / 0 FAIL / 8 UNVERIFIED；F1–F4 已关闭。
- 硬件/制造：**NOT_RELEASED**。
