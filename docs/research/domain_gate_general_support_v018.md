# V0.1.8 域门禁通用化：通用 joint-feature support 框架（KI-14 后续，非模型精度提升）

- 检查 ID：`domain_gate_general_support_v018`；状态：**VERIFIED_OFFLINE_GATE_GENERALIZATION**（`P1_P2_V015_R4_OOD_REJECTED_P3_H1_H5_IN_DOMAIN_TEST_VERIFY2_COVERAGE_1_0`）；硬件状态：`NOT_RELEASED`
- 生成时间（UTC）：2026-12-29T05:24:10+00:00
- 范围：离线只读重放 V0.1.8 通用 joint-feature support 门禁；不重训、不 refit、不写主 DB、不改 v003 `model.joblib`/`metadata.json`/`evaluation*.json`、不改历史 v015/v016/v017 artifact。
- 重要边界：**本修补不提升模型物理精度、不重训、不关闭 KI-14**。KI-14 保持 **OPEN**；冻结 v003 数值预测完全未变，官方指标/评估文件/历史 v016 `FAILED` 记录均未改写。本改动只把 V0.1.7 的单一特殊拒绝升级为通用、可配置的训练支持门禁层。

## 1. 规则与接口变化

在 `src/planarmag/experiments/domain.py` 中，V0.1.7 仅硬编码 `staggered=1, n_rows<=1` 的拒绝，V0.1.8 改为从训练/验证行提取离散/结构化联合支持并按透明规则查询：

1. **离散 pattern 支持**（`unobserved_discrete_pattern`，默认开启）：查询的离散 `pattern` 必须在训练/验证行中至少出现一次，否则拒绝。
2. **退化交互精确支持**（`degenerate_staggered_joint_feature`，默认开启，保留 V0.1.7 原因码/详情/警告原文）：`staggered` 处于退化 `n_rows<=1` 区间（仅 row 0，存在奇数行位移恒 0、孔位等同 `rect`）时，必须有该区间内观测到的 `staggered` 联合单元，不能从活跃区间（`n_rows>=2`）外推。
3. **交互活跃区间支持**（`unobserved_interaction_regime`，默认开启）：交互敏感 pattern（`staggered`）在 `n_rows>1` 活跃区间查询且精确单元未观测时，要求训练/验证在该活跃区间至少观测过一个同 pattern 单元；`(staggered, n_rows=3)` 在已观测 `(staggered, n_rows=2)` 时视为区间内有支持，数值范围仍由特征盒和原始参数盒约束。
4. **可选精确互斥单元约束**（`unobserved_pattern_n_rows_combination`，默认关闭，可配置）：`constraints.require_exact_pattern_n_rows=True` 时要求精确 `(pattern, n_rows)` 单元观测到；默认不开启，因为 v003 训练从未观测 `(staggered, 3)`，开启会把官方 `r3_staggered` TEST/VERIFY2 判为域外。
5. **支持不可用保守回退**（`joint_feature_support_unavailable`）：无任何支持数据时仅对退化交错查询保守拒绝（原因码顺序 `joint_feature_support_unavailable`, `degenerate_staggered_joint_feature`）；非退化查询不由此层拒绝，保持旧行为。

- 所有规则拒绝时：`joint_feature_in_domain=False`，`in_domain = feature_in_domain AND raw_param_in_domain AND joint_feature_in_domain = False`，`decision = "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION"`，`fallback_to_real_simulation=True`，上层 `would_be_used=False`，并写入 `warnings`。
- 可配置约束（`DEFAULT_JOINT_SUPPORT_CONSTRAINTS`）：`require_observed_pattern=True`、`require_active_interaction_regime=True`、`require_exact_pattern_n_rows=False`、`max_n_rows_degenerate_staggered=1`；可通过 `build_joint_feature_support(..., constraints=...)`、`check_joint_feature_support(..., constraints=...)`、`evaluate_domain(..., joint_support_constraints=...)` 或支持块内 `constraints` 覆盖。
- 支持摘要新增/保留字段：`schema_version="2.0"`、`rule`、`constraints`、`active_rules`、`observed_patterns`、`observed_pattern_n_rows`（保留旧结构）、`pattern_support`、`discrete_support_available`、`support_available`、`degenerate_staggered_joint_supported`、`degenerate_staggered_training_row_count`、`source`。
- 结果新增字段（不删除任何 V0.1.7 旧键）：`joint_feature_active_rules`、`joint_feature_constraints`；既有 `joint_feature_in_domain/joint_feature_outside/joint_feature_details/joint_feature_warnings/joint_feature_support/joint_feature_rule/decisions/fallback_to_real_simulation/any_fallback_to_real_simulation/warnings` 全部保留。
- 向后兼容：旧 metadata（v003 无 `joint_feature_support` 字段）由 `resolve_joint_feature_support` 自动从 `training_sample_ids` 对应训练行的 `params`（8-D 特征为后备）推断；旧 schema 1.0 存储支持块经 `normalize_joint_feature_support` 兼容补齐；`check_raw_param_domain` 仍是纯原始参数盒检查。

## 2. 训练支持摘要与通用规则探针（离线合成）

- v003 训练行（只读 DB，`training_sample_ids` 32 行）：解析 32/32；观测 pattern：`['rect', 'staggered']`；`degenerate_staggered_joint_supported=False`；旧 metadata 无 `joint_feature_support` 字段：`True`（推断来源 `inferred_from_training_rows`）。
- 观测 `(pattern, n_rows)` 单元：`rect n_rows=1`（7）、`rect n_rows=2`（8）、`rect n_rows=3`（8）、`staggered n_rows=2`（9）。
- `pattern_support`：`rect`: observed_n_rows=[1, 2, 3], interaction_sensitive=False, active_region_n_rows=[1, 2, 3], inactive_region_n_rows=[]；`staggered`: observed_n_rows=[2], interaction_sensitive=True, active_region_n_rows=[2], inactive_region_n_rows=[]。
- 推断一致性：params-only 与 features-only 后备得到的 `observed_pattern_n_rows`/`pattern_support` 与合并结果一致（`True`）。

| 合成探针 | 查询 | 规则结果 | joint_feature_outside / reason | in_domain | decision |
|---|---|---|---|---|---|
| 未观测离散 pattern | pattern=`hex`, n_rows=2 | feature=True, raw=True | `['unobserved_discrete_pattern']` | **False** | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` |
| 训练仅见退化交错、查询活跃交错 | staggered n_rows=3 | feature=True, raw=True | `['unobserved_interaction_regime']` | **False** | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` |
| 活跃区间支持（默认） | staggered n_rows=3（训练含 staggered n_rows=2） | joint=True | `[]` | **True** | `IN_DOMAIN` |
| 严格精确单元约束（`require_exact_pattern_n_rows=True`） | 同上 | joint=False | `['unobserved_pattern_n_rows_combination']` | **False** | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` |
| 合成训练拒绝退化交错 | staggered n_rows=1 | feature=True, raw=True | `['degenerate_staggered_joint_feature']` | **False** | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` |

## 3. 真实 FEMM 证据只读引用（P1/P2/P3、v015 r4_staggered、v017 H1–H5）

- 来源（只读，哈希见 §6）：`ood_family_check_v015.json`（状态 `VERIFIED_OOD_REJECTED`）、`independent_family_check_v016.json`（历史状态 `FAILED` / `IN_DOMAIN_LARGE_DEVIATION_GATE_LOOPHOLE`，P1/P2/P3 真实 L2 FEMM 2-D DC 求解均 `VERIFIED_LIVE_DC`、KCL 通过）、`additional_heldout_check_v017.json`（`VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION`，H1–H5 均真实 FEMM、`IN_DOMAIN_PASS`，观测性证据、非官方 VERIFY2）。容限 2.0%（预注册）；误差为只读引用，未重算、未改变。

| 点 | 来源 / 族 / 角色 | 真实 FEMM K_geom | 冻结 v003 K_pred ± std | 相对误差（观测，不变） |
|---|---|---|---|---|
| P1 | independent_family_check_v016.json / `r1_staggered` / unseen_family_in_domain | 1.209821310 | 1.263540220 ± 0.041471781 | **4.4402%**（signed +0.053718909） |
| P2 | independent_family_check_v016.json / `r1_staggered` / unseen_family_in_domain | 1.570259569 | 1.644482710 ± 0.043735688 | **4.7268%**（signed +0.074223141） |
| P3 | independent_family_check_v016.json / `r2_rect` / within_family_unseen_combination_control | 1.566583983 | 1.566131243 ± 0.001803714 | **0.0289%**（signed -0.000452740） |
| V015_R4 | ood_family_check_v015.json / `r4_staggered` / ood_family_observation_only_r4_staggered | 1.329260052 | 1.430195981 ± 0.106617682 | **7.5934%**（signed +0.100935929） |
| H1 | additional_heldout_check_v017.json / `r3_staggered` / additional_heldout_r3_staggered | 1.322423204 | 1.320520822 ± 0.041142493 | **0.1439%**（signed -0.001902382） |
| H2 | additional_heldout_check_v017.json / `r3_staggered` / additional_heldout_r3_staggered | 1.518132611 | 1.515637306 ± 0.039410265 | **0.1644%**（signed -0.002495306） |
| H3 | additional_heldout_check_v017.json / `r3_staggered` / additional_heldout_r3_staggered | 1.587964507 | 1.572608238 ± 0.043165672 | **0.9670%**（signed -0.015356269） |
| H4 | additional_heldout_check_v017.json / `r3_staggered` / additional_heldout_r3_staggered | 1.344402574 | 1.349841685 ± 0.038705937 | **0.4046%**（signed +0.005439111） |
| H5 | additional_heldout_check_v017.json / `r3_staggered` / additional_heldout_r3_staggered | 1.526207385 | 1.528207213 ± 0.038828639 | **0.1310%**（signed +0.001999828） |

## 4. before / after 对照（离线内存重放；模型数值预测不变）

before = 历史 artifact 中冻结 v003 原始门禁（仅 8-D 特征盒 + 原始参数盒，无 joint 层）的记录；after = V0.1.8 通用 `evaluate_domain` 重放（`meta`=v003 旧 metadata，支持从 32 行训练行推断）。

| 点 | 阶段 | feature | raw | joint / 原因 | in_domain | decision | would_be_used | 点级判定 |
|---|---|---|---|---|---|---|---|---|
| P1 | 前 | True | True | （无联合检查） | True | `IN_DOMAIN` | True | `IN_DOMAIN_LARGE_DEVIATION` |
| P1 | 后 | True | True | False / `['degenerate_staggered_joint_feature']` | **False** | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | **False** | **`OOD_REJECTED`** |
| P2 | 前 | True | True | （无联合检查） | True | `IN_DOMAIN` | True | `IN_DOMAIN_LARGE_DEVIATION` |
| P2 | 后 | True | True | False / `['degenerate_staggered_joint_feature']` | **False** | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | **False** | **`OOD_REJECTED`** |
| P3 | 前 | True | True | （无联合检查） | True | `IN_DOMAIN` | True | `IN_DOMAIN_PASS` |
| P3 | 后 | True | True | True / `[]` | **True** | `IN_DOMAIN` | **True** | **`IN_DOMAIN_PASS`** |
| V015_R4 | 前 | False | False | （无联合检查） | False | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | False | `OOD_REJECTED` |
| V015_R4 | 后 | False | False | True / `[]` | **False** | `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` | **False** | **`OOD_REJECTED`** |
| H1 | 前 | True | True | （无联合检查） | True | `IN_DOMAIN` | True | `IN_DOMAIN_PASS` |
| H1 | 后 | True | True | True / `[]` | **True** | `IN_DOMAIN` | **True** | **`IN_DOMAIN_PASS`** |
| H2 | 前 | True | True | （无联合检查） | True | `IN_DOMAIN` | True | `IN_DOMAIN_PASS` |
| H2 | 后 | True | True | True / `[]` | **True** | `IN_DOMAIN` | **True** | **`IN_DOMAIN_PASS`** |
| H3 | 前 | True | True | （无联合检查） | True | `IN_DOMAIN` | True | `IN_DOMAIN_PASS` |
| H3 | 后 | True | True | True / `[]` | **True** | `IN_DOMAIN` | **True** | **`IN_DOMAIN_PASS`** |
| H4 | 前 | True | True | （无联合检查） | True | `IN_DOMAIN` | True | `IN_DOMAIN_PASS` |
| H4 | 后 | True | True | True / `[]` | **True** | `IN_DOMAIN` | **True** | **`IN_DOMAIN_PASS`** |
| H5 | 前 | True | True | （无联合检查） | True | `IN_DOMAIN` | True | `IN_DOMAIN_PASS` |
| H5 | 后 | True | True | True / `[]` | **True** | `IN_DOMAIN` | **True** | **`IN_DOMAIN_PASS`** |

- 数值不变证明：9 个点 `k_geom_pred` 增量与 `k_geom_std` 增量均为 `0.0`（`all_hard_predictions_numerically_unchanged=True`）；P1/P2/V015_R4 被拒仅为域外回退，不改冻结模型输出，也不改历史观测误差。
- 与 V0.1.7 门禁对照：P1/P2/P3 的 in_domain、decision、joint_feature_outside、joint_feature_details、warnings、k_geom_pred/std、rel_error_pct 与历史 `domain_gate_hardening_v017.json` 逐字段一致（`v017_p1_p2_p3_outcome_preserved=True`）。
- P1/P2 仍被 `degenerate_staggered_joint_feature` 拒绝并保留 V0.1.7 详情/警告原文；V015_R4（`r4_staggered`）joint 检查通过（`joint_feature_in_domain=True`），仍由特征盒/原始参数盒拒绝（`raw_param_outside=['n_rows']`），`in_domain=False`、回退真实仿真；P3 与 H1–H5 保持域内、零警告。

## 5. v003 TEST / VERIFY2 域覆盖（保持 1.0）

| split | 样本数 | 族 | 既有 evaluation 域覆盖 | V0.1.8 重算域覆盖 | 域内列表一致 | joint 全 True | 既有 evaluation 文件 SHA-256（前后不变） |
|---|---|---|---|---|---|---|---|
| TEST | 4 | `['r3_staggered']` | **1.0** | **1.0** | True | True | `f62f53384b6e67d2e7a29a2eb808583a38e8e5491b7d6e45e3f02e019b31e999` |
| VERIFY2 | 5 | `['r3_staggered']` | **1.0** | **1.0** | True | True | `7abd555e87cae727294ea175085c935520bba3e53682995be1b446bc23590e2e` |

- 既有评估数值只读未改：TEST `n=4, mape_pct=0.22763257186782243, max_abs_rel_error_pct=0.3660407325072742`；VERIFY2 `n=5, mape_pct=0.5953622904900072, max_abs_rel_error_pct=1.0930642881429384`。
- TEST 4 点与 VERIFY2 5 点均为 `r3_staggered`（`n_rows=3`）：离散 pattern `staggered` 已观测，活跃区间因训练含 `(staggered, n_rows=2)` 而受支持，且特征盒/原始参数盒均通过；因此通用规则不会误拒 `r3_staggered`，域覆盖保持 1.0。
- 既有 `evaluation_verify.json` 只读且 SHA-256 未变（覆盖 1.0）；本次未单独重算 VERIFY split（同为 `r3_staggered`）。

## 6. 完整性（哈希前后不变证明）与临时清理

| 对象 | SHA-256（前后一致） | 说明 |
|---|---|---|
| `artifacts/models/via-coupon-kgeom-dc/v003/artifact_manifest.json` | `a8b82fd654973e433aff97895d03955c35b99f17864a430bc9ab7868e66cdb74` | unchanged=True |
| `artifacts/models/via-coupon-kgeom-dc/v003/evaluation.json` | `f62f53384b6e67d2e7a29a2eb808583a38e8e5491b7d6e45e3f02e019b31e999` | unchanged=True |
| `artifacts/models/via-coupon-kgeom-dc/v003/evaluation_verify.json` | `9b9a4040ee79ff77ef92b1fafa6c4fd5718c38e9ab5f4b11b96078761703eaf1` | unchanged=True |
| `artifacts/models/via-coupon-kgeom-dc/v003/evaluation_verify2.json` | `7abd555e87cae727294ea175085c935520bba3e53682995be1b446bc23590e2e` | unchanged=True |
| `artifacts/models/via-coupon-kgeom-dc/v003/metadata.json` | `97fab781bb94bee5fcd065441123da9c454516c8674335719d61399108cecb3d` | unchanged=True, matches_v016=True |
| `artifacts/models/via-coupon-kgeom-dc/v003/model.joblib` | `ce64033e6373f0aa50db7dbb7f34bffc495b68cfb21211c169b789f38ef3a593` | unchanged=True, matches_v016=True |
| `databases/simulation_factory.sqlite` | `3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c` | unchanged=True, matches_v016=True；以 `ro&immutable=1` 只读打开 |
| `artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json` | `ae3e5bb15083e27bf7079cbda6031fa5629b10223bdcbe485a793c2c60b36666` | unchanged=True，历史状态 `VERIFIED_OOD_REJECTED` 保留 |
| `artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json` | `38de48e311ce572f9074b2657f2c919bd3bf936cea0168d60874ab08914db886` | unchanged=True，历史状态 `FAILED` 保留 |
| `artifacts/models/via-coupon-kgeom-dc/domain_gate_hardening_v017.json` | `7310e8e12175868aa63bdcd8e34fb0ee4018e92fb622abe92df9a93e49b2660e` | unchanged=True，历史状态 `VERIFIED_OFFLINE_GATE_HARDENING` 保留 |
| `artifacts/models/via-coupon-kgeom-dc/additional_heldout_check_v017.json` | `d4e596408388cad71882d22168f92d27a306f352460299a2c1fb99301d2e7639` | unchanged=True，历史状态 `VERIFIED_INDEPENDENT_HELDOUT_OBSERVATION` 保留 |
| `src/planarmag/experiments/domain.py` | `a73682da3c9f0dd293167a3e4da23349f6e7f2cbd4ca30b519250fc2c45a60bf` | 本文件为唯一修改的源码；记录生成时哈希用于复核 |

- 未重训/未 refit/未改模型状态/未写主 DB：`model_retrained_or_refit=False`、`model_status_changed=False`、`official_metrics_modified=False`；v003 在 DB 中的历史只读记录仍为 `RELEASED_RESEARCH`。
- 紧凑 JSON：`artifacts/models/via-coupon-kgeom-dc/domain_gate_general_support_v018.json`（76021 bytes < 153600）；无绝对主机路径。
- 临时文件：`<TEMP>/v018_gate_tmp/` 下共 1 个文件 / 81190 bytes，已按相对路径、大小与 SHA-256 记录并删除（`gen_domain_gate_v018.py`，SHA-256 `44209610012f60e3fe8351c13a5159e8cb66b4c9c0b989656fab0b27605351d3`）；生成后目录已移除。

## 7. 残余风险与限制

- **不是模型精度提升**：冻结 v003 模型、特征、metadata 与数值预测全部未变（P1 `1.263540`、P2 `1.644483`、P3 `1.566131`，H1–H5 预测不变）；P1/P2 的真实 FEMM 偏差 `+4.4402%/+4.7268%` 仍是历史观测事实。门禁只拒绝不可靠的域内代理预测并强制回退真实仿真。
- **不重训、不关闭 KI-14**：KI-14 保持 **OPEN**；本次不重训/不 refit、不新增模型版本、不晋级/不回滚、不改官方评估文件与历史 v016 `FAILED` 记录；`scripts/build_report.py` 的 KI-14 条目未改。
- **泛化规则边界（透明但非穷尽证明）**：默认活跃区间支持允许交互 pattern 在已观测活跃区间内出现未观测单元（如训练有 `(staggered,2)` 时接受 `(staggered,3)`，数值仍受特征盒/12 参数原始盒约束）；rect 默认也只需 pattern 支持；严格逐单元约束 `require_exact_pattern_n_rows=True` 可开启但会拒绝官方 `r3_staggered` TEST/VERIFY2（训练从未观测 `(staggered,3)`），故默认关闭并在文档中明示。其它多参数联合组合（盒内未观测交互）仍是残余风险，本框架不声称完全覆盖。
- **支持推断依赖训练行**：旧 metadata 无 `joint_feature_support` 时从 `training_sample_ids` 行（params 为主、特征后备）推断；若训练行/特征不可用，仅退化交错查询保守拒绝并附 `joint_feature_support_unavailable`，非退化查询由特征/原始盒把关。
- **离线范围**：仅重放 9 个已保存真实 L2 FEMM 2-D DC 点与 TEST/VERIFY2 split；未新跑求解器；VERIFY split 未单独重算。
- **物理范围**：仅 L2 FEMM 2-D DC current-flow（0 Hz、固定 0 V 通孔电极、解析桶阻）；不含 AC 集肤/邻近/涡流、3-D、热或绝缘物理；研究证据，所有物理设计仍 `NOT_RELEASED`。
