# CHANGELOG — PlanarMag Design OS

## V1.0-dev 第二轮 · 2026-12-30

本轮已贯通参数、逐层布线、孔组硬约束、双网格 FEMM、仿真复排、版本与研究板导出。峰值初筛保留 E0036 与 E0115。旧版 E0141 仅供历史复核。整体 PARTIAL，硬件 NOT_RELEASED。

下一步在外部 AEDT 工作结束、可用内存满足候选实际门槛后开展三维复核。当前 B 预检要求 8.69 GiB，5 GiB 仅为最低保护值。需补 4:1 激励、热阻及材料域证据，实测 0 条。

[第二轮简报与复跑证据](docs/v1/round2.md)

---

## 历史记录 · 上一轮

## V1.0-dev Round 1（2026-12-30，Studio 应用层与科研工作台）
- 新增 `src/planarmag/studio/`（`1.0.0.dev0`）：`service.py`、`server.py`、`report_exporter.py`、中文 SPA `static/*`、环境/任务/理论/磁芯/绕组/PCB 几何/过孔/端接/损耗/FEMM/Maxwell 审计与完整建模规格/PLECS 联合仿真/热/文献/基准/DataLab/优化/KiCad/QA 模块（20 个子代理交付 + 主控集成）。
- 新增本地 Web 工作台 16 面板（项目/参数、磁芯、绕组、几何、过孔、端接、理论/损耗/热、FEMM、Maxwell、PLECS、优化、数据库/ML、文献/基准、L4、报告/导出、任务日志）；`python scripts/run_studio.py` 启动。
- 新增持久化任务引擎（SQLite WAL、跨进程锁、输入哈希去重缓存、超时/失败诊断、暂停/恢复/取消/重试、重启恢复、独立 workdir）；求解器 kind 自动排队锁。
- 新增报告导出 7 格式（MD/HTML/JSON/CSV/XLSX/DOCX/PDF）与 KiCad 研究板导出（真实 `board.kicad_pcb` + `kicad-cli` DRC 0/0 + 5 SVG；仅简化 via 研究板、`not_for_fabrication=true`）。
- **主控真实求解 2 次**：① FEMM 2-D DC 6 孔阵列 `VERIFIED_LIVE_DC`（R_total=0.555134 mΩ、4247 nodes/8270 elements、临时 429,228 B 哈希清理）；② PLECS 热启动 20+20 周期窗口 `PASS_20PLUS20_HOT_START_NUMERICS_ONLY`（20001×53、49 完整周期、半窗漂移 0.0499%、123.9157 kHz、Pin 103.9574 W、Pout 99.9949 W；原模型不变、原始 wave 3,127,270 B 哈希清理）。
- DataLab 实际导入 150 runs/426 samples；GPR `v001` `CANDIDATE_RESEARCH_ONLY`（TEST R²=0.99856/MAPE=0.228%）；demo NSGA-II 22 Pareto（最优 E0141 总损耗 0.7468 W，磁芯损耗外推/UNVERIFIED）。
- 测试：22 个 Studio 测试模块 626/626 通过（逐模块隔离，修复后复跑 92.16 s）；主控 Chrome UI 回归 16 面板/0 console/page 错误/1 原生 Pareto SVG；QA 163 项 162 PASS/0 FAIL/1 UNVERIFIED（未跑回归测试时）；T20 最终独立审计复审后 **42 项：34 PASS / 0 FAIL / 8 UNVERIFIED**，首轮 F1–F4 全部关闭，总体 `PARTIAL`（`artifacts/v1_studio/qa/final_independent_audit.md/json`）。
- 交付根状态文件：`PROJECT_STATUS.md`、`MASTER_PLAN.md`、`TASK_BOARD.md`、`AGENT_ASSIGNMENTS.md`、`VALIDATION_MATRIX.md`、`KNOWN_ISSUES.md`、`NEXT_ACTIONS.md`、`CHANGELOG.md`。
- 保留并发外部 PM020 工作区与未提交改动；未 commit/push；硬件 `NOT_RELEASED`。

## 历史（摘要）
- **V0.2.0（并发外部工作区，未提交）**：PM020 双过孔 DC/100/400 kHz、4 层 SPPS、100 W LLC 热启动 16 周期、band400、L4 模板/6 kW 对照等（35 配置/51 运行；独立审计 38 PASS/0 FAIL/3 UNVERIFIED）。
- **V0.1.8（`7ae4939`）**：通用联合门禁、隔离 v004 候选、多族 FEMM、Maxwell DC BLOCKED/端子审计、PLECS 映射/策略、P2/P3 加固、L4 模板/绝缘 EMC/AC-耦合数据、50 curated。
- **V0.1.7 / V0.1.6 / V0.1.5 / V0.1.4 / ...**：真实 Maxwell 2via、FEMM AC 研究、PLECS 局部窗口/超时、Dowell/L0 模块、文献/数据与独立审计；详见 `README.md` 与 `docs/roadmap/roadmap.md`。
