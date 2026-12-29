# V0.1.7 域门禁加固：拒绝未联合支持的退化交错组合 `staggered=1, n_rows<=1`（KI-14 门禁修补）

- 检查 ID：`domain_gate_hardening_v017`；状态：**VERIFIED_OFFLINE_GATE_HARDENING**（`P1_P2_OOD_REJECTED_P3_UNCHANGED_TEST_VERIFY2_COVERAGE_1_0`）；硬件状态：`NOT_RELEASED`
- 生成时间（UTC）：2026-12-29T02:20:50+00:00
- 范围：离线只读重放加固后的适用域门禁；不重训、不 refit、不写主 DB、不改 v003 `model.joblib`/`metadata.json`/`evaluation*.json`、不改历史 v016 artifact。
- 重要边界：**本修补不提升模型物理精度**。冻结 v003 的数值预测完全未变；仅当查询落到未联合支持的退化交错组合时拒绝代理预测并强制回退真实仿真。

## 1. 规则与接口变化

- 新规则：查询满足 `pattern='staggered'`（或 8-D 特征 `staggered >= 0.5`）且 `n_rows <= 1`，并且训练/验证行中**从未共同出现** `(staggered=1, n_rows<=1)` 时：
  - `joint_feature_in_domain = False`，原因码 `degenerate_staggered_joint_feature`（无训练支持数据时另记 `joint_feature_support_unavailable`）；
  - 组合域 `in_domain = feature_in_domain AND raw_param_in_domain AND joint_feature_in_domain = False`；
  - `decision = "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION"`，`fallback_to_real_simulation = True`，上层 `would_be_used = False`。
- 物理理由：`n_rows=1` 时只有 row 0，`FemmViaCoupon.positions_m` 只对奇数行施加交错位移，因此 `pattern='staggered'` 位移恒 0，孔位与同 `(n_cols, pitch_x)` 的 `rect` 完全相同；但原始设计键与特征 `staggered`（1 vs 0）仍不同，边际特征盒/原始参数盒会把模型从未见过的联合组合 `(staggered=1, n_rows=1)` 误判为域内（v003 训练/验证包含 `r1_rect`、`r2_staggered`、`r3_rect` 等，从未包含 `r1_staggered`；TEST/VERIFY/VERIFY2 为 `n_rows=3` 的 `r3_staggered`）。
- 实现位置：`src/planarmag/experiments/domain.py`
  - 新增 `build_joint_feature_support`、`normalize_joint_feature_support`、`resolve_joint_feature_support`、`check_joint_feature_support`；
  - `combine_domains(feature_domain, raw_check, joint_check=None)` 与 `evaluate_domain(...)` 接入联合支持检查（`evaluate_domain` 新增可选 `joint_feature_support` / `meta` 参数）。
- 结果新增字段（不删除任何旧键）：`joint_feature_in_domain`、`joint_feature_outside`、`joint_feature_details`、`joint_feature_warnings`、`joint_feature_support`、`joint_feature_rule`、`decisions`、`fallback_to_real_simulation`、`any_fallback_to_real_simulation`、`warnings`。
- 向后兼容：旧 metadata（如 v003 无 `joint_feature_support` 字段）由 `resolve_joint_feature_support` 自动从训练 `params`（并以训练 8-D 特征矩阵为后备）推断；`check_raw_param_domain` 保持纯原始参数盒检查，原有特征/原始参数域行为不变。非退化查询（`r1_rect`、`r2_*`、`r3_rect`、`r3_staggered`）仍按原特征+原始参数域判定。
- v003 训练支持摘要（只读从 DB 训练行推断）：32/32 行可解析；观测组合含 `rect n_rows=1 (7)`、`rect n_rows=2 (8)`、`rect n_rows=3 (8)`、`staggered n_rows=2 (9)`；`degenerate_staggered_joint_supported = False`。旧 metadata 无新字段：`True`。

## 2. 真实 FEMM 证据只读引用（来自 `independent_family_check_v016.json`）

- 来源：`artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json`（SHA-256 `38de48e311ce572f9074b2657f2c919bd3bf936cea0168d60874ab08914db886`），历史状态 `FAILED` / `IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE`；3 个真实 L2 FEMM 2-D DC 求解均 `VERIFIED_LIVE_DC`、KCL 通过；容限 2.0%（预注册）；误差为只读引用，未重算、未改变。

| 点 | 角色 / 族 | 真实 FEMM K_geom | 冻结 v003 K_pred ± std | 相对误差（观测，不变） | v016 判定 |
|---|---|---|---|---|---|
| P1 | unseen family / `r1_staggered` (1×2 staggered, pitch 1.4×1.2 mm) | 1.209821310 | 1.263540220 ± 0.041471781 | **4.4402%**（signed +0.053718909） | `IN_DOMAIN_LARGE_DEVIATION` |
| P2 | unseen family / `r1_staggered` (1×4 staggered, pitch 1.3×1.1 mm) | 1.570259569 | 1.644482710 ± 0.043735688 | **4.7268%**（signed +0.074223141） | `IN_DOMAIN_LARGE_DEVIATION` |
| P3 | within-family control / `r2_rect` (2×4 rect, pitch 1.4×1.2 mm) | 1.566583983 | 1.566131243 ± 0.001803714 | **0.0289%**（signed -0.000452740） | `IN_DOMAIN_PASS` |

## 3. 加固前后对照（离线内存重放；模型数值预测不变）

| 点 | 阶段 | feature_in_domain | raw_param_in_domain | joint_feature_in_domain / 原因 | in_domain | decision | would_be_used | 点级判定 |
|---|---|---|---|---|---|---|---|---|
| P1 | 加固前 | True | True | （无联合检查） | True | `IN_DOMAIN` | True | `IN_DOMAIN_LARGE_DEVIATION` |
| P1 | 加固后 | True | True | **False** / `degenerate_staggered_joint_feature` | **False** | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | **False** | **`OOD_REJECTED`** |
| P2 | 加固前 | True | True | （无联合检查） | True | `IN_DOMAIN` | True | `IN_DOMAIN_LARGE_DEVIATION` |
| P2 | 加固后 | True | True | **False** / `degenerate_staggered_joint_feature` | **False** | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | **False** | **`OOD_REJECTED`** |
| P3 | 加固前 | True | True | （无联合检查） | True | `IN_DOMAIN` | True | `IN_DOMAIN_PASS` |
| P3 | 加固后 | True | True | True / `[]` | True | `IN_DOMAIN` | True | `IN_DOMAIN_PASS` |

- 数值不变证明：三点 `k_geom_pred` 增量均为 `0.0`、`k_geom_std` 增量均为 `0.0`（`hard_prediction_numeric_unchanged=True`）；P3 仍域内、预测不变（`1.566131243471`）。
- P1/P2 理由与警告写入结果字段：`joint_feature_details.degenerate_staggered_joint_feature` 与 `warnings = ["query[0]: joint_feature_outside=['degenerate_staggered_joint_feature'] -> out of domain, fallback_to_real_simulation=True (unsupported degenerate staggered joint feature)"]`（完整内容见 JSON）。

## 4. v003 TEST / VERIFY2 域覆盖（保持 1.0）

| split | 样本数 | 族 | 既有 evaluation 域覆盖 | 加固后重算域覆盖 | 域内列表一致 | 既有 evaluation 文件 SHA-256（前后不变） |
|---|---|---|---|---|---|---|
| TEST | 4 | `['r3_staggered']` | **1.0** | **1.0** | True | `f62f53384b6e67d2e7a29a2eb808583a38e8e5491b7d6e45e3f02e019b31e999` |
| VERIFY2 | 5 | `['r3_staggered']` | **1.0** | **1.0** | True | `7abd555e87cae727294ea175085c935520bba3e53682995be1b446bc23590e2e` |

- 既有评估数值未被修改：`evaluation.json` / `evaluation_verify.json` / `evaluation_verify2.json` 只读且 SHA-256 前后不变；TEST 指标（只读引用）`n=4, mape_pct=0.22763257186782243, max_abs_rel_error_pct=0.3660407325072742`；VERIFY2 指标（只读引用）`n=5, mape_pct=0.5953622904900072, max_abs_rel_error_pct=1.0930642881429384`。
- TEST 4 个点与 VERIFY2 5 个点均为 `r3_staggered`（`n_rows=3`），不触发退化规则；特征域、原始参数域与联合支持域均为 True。

## 5. 完整性（v003 文件 / 主 DB / 历史 v016 artifact 均未改动）

| 对象 | SHA-256（前后一致） | 说明 |
|---|---|---|
| `artifacts/models/via-coupon-kgeom-dc/v003/model.joblib` | `ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593` | unchanged=True, matches_v016=True |
| `artifacts/models/via-coupon-kgeom-dc/v003/metadata.json` | `97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d` | unchanged=True, matches_v016=True |
| `artifacts/models/via-coupon-kgeom-dc/v003/evaluation.json` | `f62f53384b6e67d2e7a29a2eb808583a38e8e5491b7d6e45e3f02e019b31e999` | unchanged=True |
| `artifacts/models/via-coupon-kgeom-dc/v003/evaluation_verify.json` | `9b9a4040ee79ff77ef92b1fafa6c4fd5718c38e9ab5f4b11b96078761703eaf1` | unchanged=True |
| `artifacts/models/via-coupon-kgeom-dc/v003/evaluation_verify2.json` | `7abd555e87cae727294ea175085c935520bba3e53682995be1b446bc23590e2e` | unchanged=True |
| `artifacts/models/via-coupon-kgeom-dc/v003/artifact_manifest.json` | `a8b82fd654973e433aff97895d03955c35b99f17864a430bc9ab7868e66cdb74` | unchanged=True |
| `databases/simulation_factory.sqlite` | `3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c` | unchanged=True, matches_v016=True；以 `ro&immutable=1` 只读打开 |
| `artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json` | `38de48e311ce572f9074b2657f2c919bd3bf936cea0168d60874ab08914db886` | unchanged=True，历史状态 `FAILED` 保留 |

- 未重训/未 refit/未改模型状态/未写主 DB：`model_retrained_or_refit=False`、`model_status_changed=False`、`main_db_written=False`；v003 在 DB 中的历史只读记录仍为 `RELEASED_RESEARCH`（本次不晋级、不回滚、不重写）。
- 紧凑 JSON：`artifacts/models/via-coupon-kgeom-dc/domain_gate_hardening_v017.json`（30066 bytes < 102400）；无绝对主机路径。

## 6. 限制与未验证项

- **不声称模型物理精度提升**：冻结 v003 的数值预测未变（P1 `1.263540`、P2 `1.644483`、P3 `1.566131`）；P1/P2 的真实 FEMM 偏差 `+4.4402%/+4.7268%` 仍是历史观测事实。门禁修补只拒绝将这些不可靠的域内预测用于设计/上层流程，并强制回退真实仿真；P3 仍为域内对照（`0.0289%`）。
- 新规则只覆盖未联合支持的退化组合 `staggered=1, n_rows<=1`，不是对边际盒内其他未观测联合组合的穷尽覆盖证明；其他同类联合特征漏洞需另行检查。
- 离线重放仅使用已保存的 3 个真实 FEMM L2 DC 点（P1/P2/P3）与 v003 既有 TEST（4 点）/VERIFY2（5 点）split；未新跑求解器、未重训、未改 DB/模型/历史 v016 artifact。VERIFY split 同为 `r3_staggered`（`n_rows=3`），按构造不受影响，但本次未单独重算其覆盖。
- 旧 metadata 无 `joint_feature_support` 时从 `training_sample_ids` 对应训练行推断（params 为主、features 为后备）；若训练行/特征不可用，退化交错查询保守判域外并附 `joint_feature_support_unavailable`。
- `scripts/build_report.py` 的 KI-14 条目读取历史 v016 `FAILED` artifact，本次未修改该文件；本修补只证明门禁层已拒绝该类输入，不改变 v003 模型/DB 历史状态，也不声称 KI-14 的模型误差问题已通过重训解决。
- 证据仅限 L2 FEMM 2-D DC current-flow（0 Hz、固定 0 V 通孔电极、解析桶阻）；不含 AC 集肤/邻近/涡流、3-D、热或绝缘物理。研究证据，所有物理设计仍 `NOT_RELEASED`。
