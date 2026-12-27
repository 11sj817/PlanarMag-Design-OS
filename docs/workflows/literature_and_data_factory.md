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
  - `run_verification_batch()`：模型冻结后运行 5 个未触碰 `r3_staggered` VERIFY coupon，不参与拟合/选择。
- 失败 run 也写入数据库（`status=FAILED`）并保留错误；失败样本不进入训练。
- 数据层级严格区分：当前 L2 是 FEMM 电流场 **DC 2D**；L3 Maxwell、L4 实测为空。

## C. 物理驱动修正拟合

- 特征（`experiments/features.py`）：`inv_sqrt_n, log_n, staggered, n_rows, d_over_px, d_over_py, px_over_py, inlet_over_width`。
- 物理基线：`R_ideal = rho*L_inlet/(W*t) + R_via_single/N`；学习目标 `K_geom = R_total_eff / R_total_ideal`；`R_pred = R_ideal * K_pred`。
- 尝试模型：`physics_baseline`, `ridge_linear`, `ridge_poly2`, `gpr`, `bootstrap_ridge_poly2`；按验证集 RMSE 选择模型类型/正则；最后在 FIT+VAL 上重拟合，TEST 完全不参与选择/拟合。
- 指标：MAE, RMSE, R², MAPE, max abs error, max rel error。小样本（4–5 点/族）R² 波动大，报告同时给出 MAPE/最大相对误差。
- 训练前防泄漏检查：FIT/VAL 与 TEST 的 sample ID 不重叠、group 不重叠；主动学习候选池不包含 TEST 族；已模拟设计按几何键排除。
- 域检查：`applicability_domain` 用训练特征范围；超域（>1 个训练标准差，主动学习用 0.5）返回 `in_domain=False`，使用时必须回退真实仿真。

## D. 主动学习与版本管理

- 策略（`experiments/active_learning.py`）：预算约 1/3 最高预测不确定度 + 1/3 最低预测 K + 剩余平衡 LCB（`mean - beta*std`），标准化特征空间多样性约束，OUT-OF-DOMAIN 不入候选；首轮每原因尽量跨几何族。
- 实际首轮：v001 在 TEST 上失败（R²=-0.346, MAPE=6.27%）；选择 6 个真实 FEMM 点（均 PASS），入库为 FIT；v002 选 GPR，通过原 TEST（R²=0.99795, MAPE=0.288%）和未触碰 VERIFY（R²=0.99753, MAPE=0.335%）。
- 状态机：`CANDIDATE` →（门禁 TEST+VERIFY 通过）→ `RELEASED_RESEARCH` → 被新版本替代 → `SUPERSEDED`；`rollback_model()` 可回到旧研究版本；v001 保留为 CANDIDATE 供对比。
- 门禁阈值（研究用）：至少 3 个测试点，R²≥0.75，MAPE≤5%，最大相对误差≤10%；仅表示“可作 DC 2D 研究代理”，不表示可制造或可替代真实仿真。
- 下一轮由结果导出的动作：增加每族样本；加入孔径、孔铜、入口长度、PCB 宽度维度；主动学习批次按设计变量分层；AC 损耗/端接/漏感/寄生电容转入 Maxwell 3D 真实验证流程。

## E. 复现命令

```powershell
python scripts/run_literature_learning.py
python scripts/run_simulation_factory.py --fresh --budget 6
planarmag models --model-id via-coupon-kgeom-dc
planarmag db-search --target geometry_factor_total --tier L2_FEMM_2D --param "n_rows=3" --param "pitch_x_mm=1.3:1.5"
```
