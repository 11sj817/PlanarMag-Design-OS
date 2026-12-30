# TASK_BOARD — PM-DOS V1.0-dev Round 2

## V1.0-dev 第二轮 · 2026-12-30

本轮已贯通参数、逐层布线、孔组硬约束、双网格 FEMM、仿真复排、版本与研究板导出。峰值初筛保留 E0036 与 E0115。旧版 E0141 仅供历史复核。整体 PARTIAL，硬件 NOT_RELEASED。

下一步在外部 AEDT 工作结束、可用内存满足候选实际门槛后开展三维复核。当前 B 预检要求 8.69 GiB，5 GiB 仅为最低保护值。需补 4:1 激励、热阻及材料域证据，实测 0 条。

[第二轮简报与复跑证据](docs/v1/round2.md)

---

## 历史记录 · 上一轮

**状态词表**：`VERIFIED`（已在本轮实际运行且通过相应范围检查）· `SOLVED_UNVERIFIED` · `PARTIAL` · `BLOCKED` · `FAILED` · `NOT_IMPLEMENTED` · `NOT_RELEASED`（硬件/制造）  
**规则**：状态仅绑定实际证据；测试数≠物理验证；任何硬件/制造结论保持 `NOT_RELEASED`。

## 已完成（本轮 Studio 研发）

| 编号 | 子代理/任务 | 负责文件 | 最终交付状态 | 证据 |
|---|---|---|---|---|
| 01 | 环境管理 | `studio/environment.py`, `tests/test_studio_environment.py`, `docs/v1/environment_setup.md` | VERIFIED (软件) | 16 tests；真实扫描 `WARNINGS`（`femm` 导入名提醒、内存低） |
| 02 | 任务调度 | `studio/tasks.py`, `tests/test_studio_tasks.py`, `docs/v1/task_engine.md` | VERIFIED (离线；1 次时序修复) | 18 tests ×5 次 + 合并 125 tests；T02 report |
| 03 | 理论 | `studio/design_theory.py`, tests, docs | VERIFIED (L0/L1 软件) | 24 tests；42 记录 demo |
| 04 | 磁芯库 | `studio/core_library.py`, tests, docs | VERIFIED (软件；几何为教学示例) | 23 tests；41 材料/12 示例 |
| 05 | 绕组 | `studio/winding_designer.py`, tests, docs | VERIFIED (软件) | 30 tests；MMF/Dowell WARN 如实 |
| 06 | PCB 几何 | `studio/pcb_geometry.py`, tests, docs | VERIFIED (软件/研究几何) | 33 tests；SVG/PNG/OBJ demo |
| 07 | 过孔 | `studio/via_designer.py`, tests, docs | VERIFIED (软件；AC/3-D 限 L0) | 21 tests；2160 候选 |
| 08 | 端接 | `studio/termination_designer.py`, tests, docs | VERIFIED (L0 离线) | 37 tests；C2 推荐/反例 |
| 09 | Dowell/损耗 | `studio/loss_analyzer.py`, tests, docs | VERIFIED (L0/L1；demo UNVERIFIED 回退) | 23 tests；历史 FEMM 对照 |
| 10 | FEMM 自动化 | `studio/femm_runner.py`, tests, docs | VERIFIED (软件；主控新增真实 DC 1 次) | 37 tests；`VERIFIED_LIVE_DC` 结果 |
| 11 | Maxwell 基础验证 | `studio/maxwell_audit.py`, tests, docs | VERIFIED (证据审计；新 Maxwell BLOCKED) | 47 tests；48 行中 12 DC 独立闭合 |
| 12 | Maxwell 完整建模 | `studio/maxwell_design.py`, tests, docs | VERIFIED (干跑规格；A–F executed=False) | 60 tests（1 次测试隔离修复） |
| 13 | PLECS 联合仿真 | `studio/plecs_cosim.py`, tests, docs | VERIFIED (软件；主控新增 20+20 live 1 次) | 37 tests；`PASS_20PLUS20_HOT_START_NUMERICS_ONLY` |
| 14 | 热/电热耦合 | `studio/thermal_coupled.py`, tests, docs | VERIFIED (软件/L0 集总；demo 缺输入 UNVERIFIED) | 26 tests |
| 15 | 文献知识库 | `studio/literature_hub.py`, tests, docs | VERIFIED (本地只读) | 32 tests；1093 记录 |
| 16 | 论文基准 | `studio/benchmarks.py`, tests, docs | VERIFIED (软件/事实核对；复现 UNVERIFIED) | 34 tests；17×5 矩阵 |
| 17 | 数据/ML | `studio/data_lab.py`, tests, docs, `artifacts/v1_studio/data_lab/` | VERIFIED (软件；v001 CANDIDATE_RESEARCH_ONLY) | 12 tests；426 samples/6 模型 |
| 18 | 多目标优化 | `studio/optimizer.py`, tests, docs, `artifacts/v1_studio/optimization/` | VERIFIED (L0 研究筛选；高精度复核必需) | 47 tests；22 Pareto |
| 19 | UI + KiCad | `studio/static/*`, `studio/kicad_export.py`, tests, docs | VERIFIED (软件；KiCad PARTIAL) | 43 tests；Chrome 16 面板 0 错误；DRC 0/0 |
| 20 | QA + L4 | `studio/qa.py`, `tests/test_studio_qa.py`, docs, `artifacts/v1_studio/qa/` | VERIFIED (QA 工具；真实 L4=0)；最终独立审计总体 `PARTIAL`（34 PASS/0 FAIL/8 UNVERIFIED；F1–F4 已关闭） | 20 tests；QA 162 PASS/0 FAIL/1 UNVERIFIED |

## 主控集成任务（已完成）

- [x] Studio 服务/HTTP server/API 契约（`service.py`, `server.py`, `docs/v1/STUDIO_API_CONTRACT.md`）
- [x] 报告导出器（MD/HTML/JSON/CSV/XLSX/DOCX/PDF）
- [x] 启动器 `scripts/run_studio.py`、测试器 `scripts/run_v1_studio_tests.py`、UI 回归 `scripts/verify_studio_ui_v1.py`
- [x] 主控真实 FEMM DC（`scripts/run_v1_femm_demo.py --allow-live`）+ 清理清单
- [x] 主控真实 PLECS 20+20 热启动（`scripts/run_v1_plecs_window.py --allow-live`）+ 紧凑归档/原始清理清单
- [x] 22 个 Studio 测试模块 626/626 通过；Chrome UI 回归 0 错误；QA 162 PASS/0 FAIL/1 UNVERIFIED
- [x] 根状态文档、V1 研发报告、`artifacts/v1_studio/V1_RESEARCH_REPORT.md`

## 未完成 / 外部依赖（进入 Phase 2+）

| 项目 | 状态 | 阻塞/下一步 |
|---|---|---|
| Maxwell 完整 A–F 真实求解 | BLOCKED/未执行 | 内存 <5 GiB + 外部 AEDT PID 20600；等释放后主控按 `maxwell_audit.preflight_maxwell` 排队 |
| AC 独立功率闭合 | UNVERIFIED | 需独立端电压/独立供电功率提取（不得从 SolidLoss 反推） |
| PLECS 冷启动/全 0.475 s | UNVERIFIED | 需授权更长/分段状态连续策略；不得多段从零拼接 |
| 3-D 热/热点/热反馈 | PARTIAL/L0 | demo 缺 Rth；需真实热边界/实验校准 |
| 论文 6 kW/Shindo/12 kW/16.5 kW 复现 | UNVERIFIED/BLOCKED | 缺端接/SR 回流/材料曲线/原厂资料；需补齐口径 |
| 真实 L4 实验 | NOT_EXECUTED (L4=0) | 需低能量实验审批/样机/测量；禁止加电放行 |
| 完整 SPPS KiCad PCB | PARTIAL | 当前仅简化 via 研究板（DRC 0/0 不等于完整/制造放行） |
| 外部并发 PM020 归档/清单对账 | 外部状态 IN_FLIGHT_OR_UNKNOWN | 由外部工作区所有者处理，主控未改 |
