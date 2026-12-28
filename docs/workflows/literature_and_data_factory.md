# 文献学习、仿真数据工厂、拟合与主动学习工作流

## A. 文献学习（可复用）

1. **检索/编目**
   - 本地：`knowledge/zotero.py` 以 `file:...?mode=ro&immutable=1` 只读打开实际 Zotero DB（`D:\文献\ZoteroData\zotero.sqlite`，不是空的默认用户目录库），按集合与主题关键词导出 `databases/literature/catalog.jsonl`。
   - 在线：`knowledge/openalex.py` 用 OpenAlex 核对 DOI 并按关键词检索；Crossref 本轮限流（429），未作为结果。在线失败返回结构化 error，不编造条目。
   - 关键词清单见 `scripts/run_literature_learning.py` 的 `SEARCH_QUERIES`，覆盖平面变压器、PCB 绕组、端接、过孔 AC/电流拥挤、矩阵变压器、Dowell 改进、代理模型/贝叶斯/多保真度优化。
2. **知识蒸馏**
   - 每篇精读产出 `ExtractedKnowledge`（对象、结构、几何/材料、频率/激励、公式、仿真/实验/边界、原始结果、图表说明、适用范围、局限性、可复现度、证据类型、页码/章节）。
   - 精读后提炼 `EngineeringKnowledgeEntry`，必须含假设/局限/来源/验证状态；未读全文只保留 `CATALOGED`，不生成规则。
   - 当前 10 条精读、14 条知识条目；其余编目 104 条未自动升级。
3. **复现与验证**
   - 独立复现：`knowledge/reproduction.py` 的 Xie 2026 三层阻抗矩阵案例，直接保存论文公开 Zcoil/B1/B2/Is 与本地结果对比；状态 `REPRODUCED`。
   - 论文图表数据若数字化必须标注 `ESTIMATED_DIGITIZATION` 并记录误差；本轮复现全部取自论文正文/公式/表格数值，不做图像估读。
   - 单篇结论不自动成为通用设计规则；规则升级需多来源/基准验证与版本记录。

## B. 仿真数据工厂（L0–L4）

- `experiments/store.py`：SQLite（`runs`, `samples`, `models`, `active_rounds`）；每条样本保存 tier、solver、target、features、params、几何族 group、split、artifact 路径。
- `experiments/factory.py`：
  - `run_dowell_dataset()`：24 个 L1 层序/频率/铜厚组合；
  - `run_initial_femm_dataset()`：20 个真实 FEMM DC coupon（12 FIT / 4 VAL / 4 TEST，TEST 为未见几何族 `r3_staggered`）；
  - `run_active_round()`：主动学习选择 → 真实 FEMM 求解 → 入库；
  - `run_verification_batch()`：模型冻结后运行 VERIFY（5 点）/ VERIFY2（5 个物理唯一的新参数点，未触碰）coupon，不参与拟合/选择；`run_femm_job` 默认拒绝跨 split 物理重复（`allow_duplicate=False`）；
  - `run_domain_expansion_round()`：有意域扩展（10 个训练族边界点 px=1.4/py=1.0，排除 r3_staggered；不冒充 LCB 主动学习）；
  - `layout_optimization.run_n20_layout_scan()`：12 个 N=20 真实 FEMM DC 2D 布局扫描，样本写 `split=LAYOUT_SCAN`，不进入模型数据。
- 失败 run 也写入数据库（`status=FAILED`）并保留错误；失败样本不进入训练。
- 数据层级严格区分：当前 L2 是 FEMM 电流场 **DC 2D**；L3 Maxwell、L4 实测为空。

## C. 物理驱动修正拟合

- 特征（`experiments/features.py`）：`inv_sqrt_n, log_n, staggered, n_rows, d_over_px, d_over_py, px_over_py, inlet_over_width`。
- 物理基线：`R_ideal = rho*L_inlet/(W*t) + R_via_single/N`；学习目标 `K_geom = R_total_eff / R_total_ideal`；`R_pred = R_ideal * K_pred`。
- 尝试模型：`physics_baseline`, `ridge_linear`, `ridge_poly2`, `gpr`, `bootstrap_ridge_poly2`；按验证集 RMSE 选择模型类型/正则；最后在 FIT+VAL 上重拟合，TEST 完全不参与选择/拟合。
- 指标：MAE, RMSE, R², MAPE, max abs error, max rel error。小样本（4–5 点/族）R² 波动大，报告同时给出 MAPE/最大相对误差。
- 训练前防泄漏检查：FIT/VAL 与 TEST 的 sample ID 不重叠、group 不重叠；主动学习候选池不包含 TEST 族；已模拟设计按几何键排除。
- 域检查（V0.1.2）：`applicability_domain` 用训练特征范围；对训练中恒定的特征使用 `scale_floor = 0.05*max(|min|,|max|,1e-6)`（不能用 std=1.0，否则会放过外推）。**`experiments/domain.py` 另行联合检查 12 个原始几何/材料/温度参数（d、孔铜、孔长、入口、pad 宽、板边距、铜厚、温度、pitch、行列数）的训练 min/max（容差 1e-9）**；例如 plating 25→18 µm 即使 8 维特征不变也判域外。超域（> 阈值，主动学习 0.5，评估脚本默认 1.0）返回 `in_domain=False`，使用时必须回退真实仿真。旧模型 metadata 缺 `raw_param_domain` 时由 `training_sample_ids` 从 DB 重算。
- 门禁（V0.1.2）：`release_research_model` 要求 TEST 与未触碰 `VERIFY2` 均满足 n≥3、R²≥0.75、MAPE≤5%、最大相对误差≤10%，且两部分域内覆盖率均 100%（特征域 AND 原始参数域）；任一不满足保持 `CANDIDATE`。`verify_split` 默认 `verify2`，避免把已用于诊断的 VERIFY-A 当作最终未触碰验证。训练/评估前还会拒绝 sample/group 泄漏以及跨 split 物理重复。

## D. 主动学习与版本管理

- 策略（`experiments/active_learning.py`，V0.1.2）：预算约 1/3 最高预测不确定度 + 1/3 最低预测 K + 剩余平衡 LCB（`mean - beta*std`）；从 DB 动态排除全部 TEST/VERIFY/VERIFY2（及 held-out 标记）族；零方差特征用与域检查一致的幅值尺度下限而非 1.0；在多样性约束下优先覆盖未使用的 (family, pitch_x) 分层。OUT-OF-DOMAIN 不入候选；无候选时返回显式空批次。
- 实际首轮与域扩展：v001 在 TEST 上失败（R²=-0.3458, MAPE=6.27%）；主动学习补 6 个真实 FEMM 点后 v002 GPR 的 TEST 达 R²=0.9983，但在 VERIFY-A 上域内 0/5，被严格门禁拒绝（仍为 `CANDIDATE`）；随后 10 个域扩展真实 FEMM 点入库训练 v003。V0.1.2 修复 VERIFY2 物理重复后重训：v003 TEST（4 点）R²=0.99856, MAPE=0.228%；VERIFY2（5 个唯一 `r3_staggered` 参数点，含新点 3×4 staggered 1.2×1.0 mm）R²=0.98919, MAPE=0.595%, 最大相对误差 1.093%, 5/5 域内。VERIFY-A（信息性）R²=0.99589、域内 5/5。
- 状态机：`CANDIDATE` →（门禁 TEST+VERIFY2 精度与 100% 域覆盖通过）→ `RELEASED_RESEARCH` → 被新版本替代 → `SUPERSEDED`；`rollback_model()` 可回到旧研究版本；v001/v002 保留为 CANDIDATE 供对比。
- 门禁阈值（研究用）：至少 3 个测试点，R²≥0.75，MAPE≤5%，最大相对误差≤10%，域覆盖率 100%；仅表示“可作 DC 2D 固定 0 V 研究代理”，不表示可制造或可替代真实仿真。GPR 标准差保守，不作校准置信区间。VERIFY2 仅 5 点且与 TEST 同属 `r3_staggered`（KI-02 仍为 OPEN/MEDIUM；不构成跨族泛化证据）。代理模型 K_geom 目标来自固定 0 V 电极数据集，不能与耦合模型 K_geom 混用。
- 重建保护：`run_simulation_factory.py --fresh` 先把旧 DB、模型目录和数据工厂输出移动到 `artifacts/archive/<UTC>_fresh/` 并写 `archive_manifest.json`（逐文件 SHA-256）；V0.1.1 快照在 `artifacts/archive/20261228T021802Z_fresh/`。
- 下一轮由结果导出的动作：增加每族样本；扩展孔径/孔铜/入口/板宽等特征并在新特征上重训（当前原始参数域会拒绝这些外推）；增加新的未见几何族，使 TEST 与 VERIFY2 分属不同族；在全部 12 个 N=20 布局上运行耦合孔壁电阻模型并重训耦合目标代理；AC 损耗/端接/漏感/寄生电容转入 Maxwell 3D 真实验证流程；L4 实测校准。

## E. 复现命令

```powershell
python scripts/run_literature_learning.py
python scripts/run_simulation_factory.py --fresh --budget 6   # 默认先归档旧状态
python scripts/assess_n20_loss_budget.py
python scripts/assess_n20_coupled_loss.py
planarmag models --model-id via-coupon-kgeom-dc
planarmag db-search --target geometry_factor_total --tier L2_FEMM_2D --param "n_rows=3" --param "pitch_x_mm=1.3:1.5"
```
