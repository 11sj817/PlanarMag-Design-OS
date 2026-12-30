# PROJECT_STATUS — PlanarMag Design OS

## V1.0-dev 第二轮 · 2026-12-30

本轮已贯通参数、逐层布线、孔组硬约束、双网格 FEMM、仿真复排、版本与研究板导出。峰值初筛保留 E0036 与 E0115。旧版 E0141 仅供历史复核。整体 PARTIAL，硬件 NOT_RELEASED。

下一步在外部 AEDT 工作结束、可用内存满足候选实际门槛后开展三维复核。当前 B 预检要求 8.69 GiB，5 GiB 仅为最低保护值。需补 4:1 激励、热阻及材料域证据，实测 0 条。

[第二轮简报与复跑证据](docs/v1/round2.md)

---

## 历史记录 · 上一轮

**快照时间**：2026-12-30（V1.0-dev Studio 第一轮）
**仓库基线**：`main@7ae4939`（V0.1.8 已交付提交）；并发外部 PM020 V0.2.0 未提交工作区保留未动
**Studio 应用版本**：`1.0.0.dev0`（`src/planarmag/studio/`；项目共享 `pyproject.toml`/`README.md` 版本号仍为并发工作区的 0.2.0，未修改）
**硬件状态**：`NOT_RELEASED`（研究用途；制造、绝缘、热、安规、加电均未放行）

## 当前可运行能力（已验证范围）

- **中文 Web 工作台**：`python scripts/run_studio.py` → `http://127.0.0.1:8765/`，16 个真实功能面板；Chrome 实测 0 console/page 错误（`artifacts/v1_studio/logs/ui_parent_verify.json`、`ui_screenshots/`）。
- **Studio 测试**：22 个模块、**626/626 通过**（逐模块隔离；`artifacts/v1_studio/validation/studio_tests.json`）；旧全仓离线 CI **97/97 模块、2,279 tests 通过**（`artifacts/v1_studio/logs/legacy_offline_ci_v1.log`，修复 Studio HTTP 测试网络 mock 边界后）。
- **设计主链路**：项目参数 → 理论（公式/单位/来源/UNVERIFIED）→ 绕组拓扑/MMF/检查 → 参数化 PCB 几何（JSON/SVG/PNG/OBJ）→ 过孔设计/Pareto → 端接方案 → Dowell/损耗 → 集总热/电热迭代 → NSGA-II/枚举/贝叶斯优化 → 报告（MD/HTML/JSON/CSV/XLSX/DOCX/PDF）。
- **任务调度**：SQLite 持久化队列、跨进程锁、输入哈希去重缓存、超时/失败诊断、暂停/恢复/取消/重试、重启恢复、独立 workdir。
- **真实仿真证据**：
  - 本轮新增（主控执行，2 次）：FEMM 2-D DC `VERIFIED_LIVE_DC`（6 孔阵列 R_total=0.555134 mΩ，4247 节点/8270 单元，临时 429,228 B 哈希清理）；PLECS 热启动 20+20 周期窗口 `PASS_20PLUS20_HOT_START_NUMERICS_ONLY`（20001×53、49 完整周期、半窗漂移 0.0499%、123.9157 kHz、Pin 103.9574 W、Pout 99.9949 W；原模型不变、原始 wave 3,127,270 B 哈希删除）。
  - 复用既有：PM020 主实验 35 配置/51 运行 + band 4/6 运行；FEMM 58 L2 DC、12 coupled、137 AC 研究 records；Maxwell 2via 基准/PM020 双过孔与 SPPS；PLECS 16 周期原热启动窗。
- **数据/ML**：V1 `research.sqlite` 导入 150 runs/426 samples；GPR `v001`（DC 固定 0V coupon `K_geom`）`CANDIDATE_RESEARCH_ONLY`，TEST R²=0.99856、MAPE=0.228%，仅限固定 DC 域。
- **优化**：demo NSGA-II 实际 156 次唯一评估、22 Pareto 解；最优 `E0141` 总损耗 0.7468 W（磁芯 0.5444 W 为外推/UNVERIFIED）；全部标 `HIGH_FIDELITY_REVIEW_REQUIRED`。
- **KiCad**：真实研究板 `board.kicad_pcb` + `kicad-cli pcb drc` violations=0/unconnected=0；仅简化单网络 `VIA_GROUP` 过孔阵列（`PARTIAL`、`not_for_fabrication=true`）。
- **QA / L4**：`run_qa_checks` 163 项 → 162 PASS/0 FAIL/1 UNVERIFIED（未跑回归测试项时）；L4 空白模板/合成隔离/严格哈希，真实 L4=0。
- **T20 最终独立审计（复审后）**：总体 `PARTIAL`；42 项 **34 PASS / 0 FAIL / 8 UNVERIFIED**；F1–F4 记录/字段/文档项全部关闭；8 项未验证均为物理/外部或只读约束项（详见 `artifacts/v1_studio/qa/final_independent_audit.md/json`）。

## 未验证 / 阻塞（摘要）

- Maxwell 完整 4/8/16 层四柱/磁集成 3-D 未实跑：预检 `BLOCKED`（可用内存 <5 GiB，另有外部 AEDT PID 20600）；A–F 仅干跑规格/缺输入。
- 独立 AC 端子功率闭合未证（V=Z·I 与 SolidLoss 同源；仅 DC 独立闭合）。
- PLECS 冷启动/全 0.475 s/长期热稳态/容差收敛未证；热启动 20+20 仅数值判据。
- 热模型缺显式 Rth 时 demo 为 `UNVERIFIED`；无 3-D 热/热点/热反馈；磁芯几何为教学示例。
- 论文 6 kW 12.2 W/约 18 W 与层电流未复现；12 kW DB055 资料不足、16.5 kW 接口 `BLOCKED`；Shindo 基准仅数字化自洽。
- 无 L4 实物测量、绝缘/局放/EMC/机械/制造验证；所有硬件 `NOT_RELEASED`。
- 并发外部 PM020 工作区仍有未提交文件与归档/清单不一致风险，未纳入本轮提交。

## 启动与验证入口

- 主报告：`artifacts/v1_studio/V1_RESEARCH_REPORT.md`
- 启动：`python scripts/run_studio.py`（或 `--no-browser`）
- 环境诊断：`python -m planarmag.studio.environment`
- Studio 测试：`python scripts/run_v1_studio_tests.py`
- QA 最终独立复核：`artifacts/v1_studio/qa/final_independent_audit.md`（T20 最终审计）
- 本轮未执行 git commit/push；不自动推送远程。
