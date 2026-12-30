# V1 Data Lab — 统一研究数据库与无泄漏 ML 模型实验室

> 模块：`src/planarmag/studio/data_lab.py`（T17）
> 研究用途 · 硬件 **NOT_RELEASED** · 模型仅限固定 DC L2 via-coupon `K_geom` 代理
> 版本：PM-DOS V1（schema_version = 1）

## 1. 目的与硬边界

Data Lab 在 V1 Studio 工作区中提供一个**可累积、可追溯、只追加版本**的研究数据库和无泄漏机器学习实验环境，复用既有 V0 的 L0–L4 数据体系与模型门禁，不重复、不污染历史数据。

- 所有写入只发生在 `DataLab(workspace)` 指定的工作区内：`<workspace>/research.sqlite` 与 `<workspace>/models/<version>/`。
- 既有 `databases/simulation_factory.sqlite`、`artifacts/experiments/PM020-*/report/factory.sqlite`、`artifacts/models/via-coupon-kgeom-dc/v003/` 均以**只读**方式打开（SQLite `mode=ro` / 文件读取），源文件 SHA-256 在导入、训练、预测前后保持不变。
- 不调用任何求解器（FEMM/Maxwell/PLECS）、RPC、网络或子进程；训练只读取 V1 库内已导入的数据。
- 模型只学习 DC L2 FEMM current-flow via-coupon 的 `geometry_factor_total`（`K_geom,dc`），**禁止**用于 AC/涡流损耗、热、耦合 barrel、3-D 场或制造/放行决策。模型状态最高为 `CANDIDATE_RESEARCH_ONLY`，本模块没有任何 `RELEASED` 晋级路径。

## 2. 文件与产物

| 路径 | 说明 |
| --- | --- |
| `src/planarmag/studio/data_lab.py` | `DataLab` 类、CLI `python -m planarmag.studio.data_lab` |
| `tests/test_studio_data_lab.py` | 12 个离线测试（unittest） |
| `artifacts/v1_studio/data_lab/research.sqlite` | V1 研究数据库（WAL，foreign_keys=ON，user_version=1） |
| `artifacts/v1_studio/data_lab/models/vNNN/` | 每个版本的 `model.joblib`、`metadata.json`、`evaluation.json`、`artifact_manifest.json` |
| `artifacts/v1_studio/data_lab/import_summary.json` | 实际导入摘要（来源哈希、计数、tier） |
| `artifacts/v1_studio/data_lab/dataset_summary.json` | 数据集划分、排除项、泄漏检查、data_hash |
| `artifacts/v1_studio/data_lab/training_summary.json` | 6 个版本的真实训练结果 |
| `artifacts/v1_studio/data_lab/compare.json` / `model_report.json` / `stats.json` | 版本比较 / 模型报告 / 数据库统计 |
| `artifacts/v1_studio/data_lab/prediction_examples.json` | 域内预测与 OOD/联合支持/非 DC 作用域回退示例 |
| `artifacts/v1_studio/data_lab/test_log.txt` | 最近一次实际测试日志 |

## 3. 只读来源与数据层级

`import_existing_sources()` 读取两个既有 SQLite（路径相对项目根目录）：

| source_id | 路径 | 导入前 SHA-256 | 导入 runs | 导入 samples | 导入 legacy models |
| --- | --- | --- | ---: | ---: | ---: |
| `simulation_factory` | `databases/simulation_factory.sqlite` | `3a6a0cc4f241723bb6c4d7831de366e151106985ede21ca98a4786bada284c5c` | 82 | 82 | 3 |
| `pm020_factory` | `artifacts/experiments/PM020-20261229-01a2c024/report/factory.sqlite` | `abeb058adfd7b1ea4e7ad7bec8c96b94e88e753ce5d3ac22410d75ed6adda5f0` | 68 | 344 | 0 |
| **合计** | | | **150** | **426** | **3** |

实际导入的层级分布（`tier: samples / verified`）：

- `L2_FEMM_2D`：58 / 58（全部 `FEMM_CURRENT_FLOW`、`geometry_factor_total`、`PASSED`+converged；训练唯一来源）
- `L1_DOWELL`：28 / 24（主库 24/24 PASSED；PM020 4 行 SOLVED 无 acceptance → 未验证）
- `L3_MAXWELL_3D`：312 / 312（PM020 acceptance `VERIFIED` 摘要）; `L3_MAXWELL_SPPS` 8 / 8
- `CIRCUIT_PLECS` 2 / 2；`L2_FEMM_2D_AC` 4 / 0；`CIRCUIT_PLECS_STORED` 2 / 0；`L3_MAXWELL_STORED` 4 / 0；`L3_RECALC` 4 / 0；`LITERATURE_MEASURED` 2 / 0；`LITERATURE_SIMULATED` 2 / 0
- 总计 426 样本：**404 verified / 22 unverified**。未验证/失败样本**保留为带 `verified=0` 的记录**（保留来源、状态、tier），但不会被 `list_samples(verified_only=True)` 或 `build_via_dataset()` 采用为训练样本。

验证规则（`_is_verified_run`）：

1. 若源库存在 `acceptance` 记录：`state == 'VERIFIED'` 且 `failed` 为空；
2. 否则（无 acceptance）：`status ∈ {PASSED, VERIFIED}` 且 `converged=1`，且 tier/solver 非 `LITERATURE*`；
3. `SOLVED`、`PUBLISHED`、`FAILED` 以及非有限目标值均记为未验证并写明 `verified_reason`；
4. PM020 `acceptance.evidence` 只保存紧凑摘要（state、failed、case、receipt_sha256、R/loss/L、unbalance 等）。

导入幂等性：主键为 `<source_id>:<origin_run_id>` 与 `<source_id>:<origin_sample_id>`，使用 `INSERT` + 已存在集合跳过。第二次导入实测 `imported = {runs: 0, samples: 0, models: 0}`、`skipped_existing = {runs: 150, samples: 426, models: 3}`，数据内容哈希不变。`sources` 记录来源路径、SHA-256、大小、导入时间与计数。

## 4. V1 数据库 schema（`research.sqlite`）

`PRAGMA journal_mode=WAL`、`PRAGMA foreign_keys=ON`、`PRAGMA user_version=1`。共 7 张表：

- `sources(source_id PK, kind, path, sha256, size_bytes, status, metadata_json, first_imported_at, last_imported_at)`
- `runs(run_uid PK, origin_run_id, source_id FK→sources, project_id, tier, solver, solver_version, physics, status, state, converged, geometry_version, material_version, operating_point_version, geometry_hash, settings_json, mesh_json, source, artifact_dir, acceptance_state, acceptance_json, created_at, imported_at, metadata_json; UNIQUE(source_id, origin_run_id))`
- `samples(sample_uid PK, origin_sample_id, run_uid FK→runs, source_id FK→sources, tier, solver, target_name, target_value, target_unit, features_json, params_json, group_id, geometry_family, split, source, state, verified, verified_reason, created_at, imported_at, metadata_json; UNIQUE(source_id, origin_sample_id))`
- `datasets(dataset_id PK, name, tier, target_name, status, data_hash, n_samples, n_usable, n_excluded, feature_names_json, split_summary_json, groups_json, sample_ids_json, details_json, created_at)`
- `models(model_uid PK, model_id, version, name, kind, algorithm, target_name, status, scope, artifact_path, metadata_json, metrics_json, domain_json, data_hash, source_hash, code_sha256, dataset_id, created_at, notes; UNIQUE(model_id, version))`
- `model_metrics(model_uid FK→models, split, n, r2, mape_pct, max_abs_rel_error_pct, rmse, mae, domain_coverage, metrics_json; PK(model_uid, split))`
- `predictions(prediction_id INTEGER PK AUTOINCREMENT, model_uid, version, requested_at, in_domain, use_model, decision, predicted_k, predicted_std, input_json, output_json, reason)` — 每次 `predict()`（含回退）均留痕。

`models.kind` 区分：`data_lab`（V1 训练模型，`model_uid = data_lab:vNNN`）与 `legacy_imported`（历史 V0 注册行，`model_uid = legacy:<model_id>:<version>`，只读元数据，不能被 `predict()` 加载）。`geometry_family` 在导入时由 `params.family` 或 `r{n_rows}_{pattern}` 或 `group_id` 生成。

## 5. 数据集构造与防泄漏（`build_via_dataset()`）

输入筛选：仅 `tier='L2_FEMM_2D'`、`target_name='geometry_factor_total'`、`solver='FEMM_CURRENT_FLOW'`、`verified=1`、目标有限且为正。特征使用既有 `experiments.features.FEATURE_NAMES`（8 维：`inv_sqrt_n, log_n, staggered, n_rows, d_over_px, d_over_py, px_over_py, inlet_over_width`）；若库内 `features_json` 与由 `params` 重算的 `params_to_features` 不一致（容差 `1e-6·max(1,|v|)`）则排除。

实际结果（`via_coupon_kgeom_dc_2fa257855573`，`data_hash=2fa25785557394106d2268f76dcc56ea9d206a13cb94585ef9a757220c3c8d87`）：

| 划分 | 来源原标签 | 样本数 | 几何族 |
| --- | --- | ---: | --- |
| FIT | `FIT` | 28 | `r1_rect, r2_rect, r2_staggered, r3_rect` |
| VAL | `VAL` | 4 | 同上（每族 1 个） |
| TEST | `TEST` | 4 | `r3_staggered` |
| HOLDOUT | `VERIFY` + `VERIFY2` | 10 | `r3_staggered`（5 + 5） |
| 排除 | `LAYOUT_SCAN` | 12 | `layout20_*`（工程布局扫描，禁止进入训练/评估） |

- **可用 46 / 候选 58 / 排除 12**；`LAYOUT_SCAN` 在 `excluded` 与 `excluded_details` 中逐条记录。
- **重复物理设计拦截**：用既有 `features.physical_design_key` / `physical_design_hash`（12 个原始几何/材料参数 + pattern 的规范化 SHA-256）。重复项按划分优先级 `FIT < VAL < TEST < HOLDOUT` 保留首个、其余以 `duplicate_physical_design` 排除并记录 `duplicate_of`；真实库 58 个设计全部唯一（移除 0）。
- **分组泄漏拦截**：`group_id`（几何族）若同时出现在 FIT/VAL 与 TEST/HOLDOUT，则移除评估侧样本并记 `group_leakage_with_train`；若 TEST/HOLDOUT 因此不足则返回 `INSUFFICIENT_DATA`，不落库、不训练。真实库移除 0。
- TEST 与 HOLDOUT 共用 `r3_staggered` 族（沿用 V0 协议：同一 held-out 族的独立样本，其中 VERIFY/VERIFY2 从未参与拟合/选择）；`leakage.test_holdout_group_overlap` 明确记录。
- 最低数据门槛：FIT ≥ 6、VAL ≥ 2、TEST ≥ 1、训练族 ≥ 2；否则返回 `status='INSUFFICIENT_DATA'` 与 `reasons`（如无源数据、未验证、组泄漏）。
- 数据集记录写入 `datasets`（`dataset_id = via_coupon_kgeom_dc_<data_hash[:12]>`），保存 sample ids、分组、划分、排除原因、泄漏摘要、tier 与 `data_hash`（对样本 id/source/tier/group/split/target/features/物理设计键规范化后 SHA-256）。

## 6. 训练协议（`train_model`）

1. 算法：`gpr`、`rf`、`gbdt`、`xgboost`、`lightgbm`、`ridge`（后两者可选依赖缺失时返回 `ALGORITHM_UNAVAILABLE`；非法算法返回 `INVALID_ALGORITHM`）。
2. 目标：直接拟合 `K = geometry_factor_total`；物理基线固定 `K=1 → R_dc,eff = R_dc_ideal(params)`，其中 `R_dc_ideal = ρ(T)·L_inlet/(W·t) + R_via_single/N`（`features.ideal_total_dc_resistance_ohm`）。
3. 所有模型采用 `Pipeline(StandardScaler → estimator)`。GPR 使用与既有 V0 相同的 `ConstantKernel·RBF(ARD)+WhiteKernel` 核与 `normalize_y=True`（`quick=True` 时 `n_restarts_optimizer=0`，非 quick 为 2）；树模型/线性模型按 `_candidate_specs` 设置小网格（ridge α∈{0.01,0.1,1,10,100}；rf/boosters quick 降低树数）。
4. 选择：候选仅在 **FIT** 上拟合、在 **VAL** 上按 RMSE 选优；最优配置在 **FIT+VAL** 上重拟合；**TEST 与 HOLDOUT 全程不参与拟合/选择**，仅做独立评估（与既有 `experiments.fitting.train_model_version` 协议一致）。
5. 运行期再次断言：样本 id 不跨划分、训练族与评估族不相交；违反则 `LEAKAGE_DETECTED`。
6. 不确定度：GPR 为原生后验 std（`gpr_native_posterior`）；RF 为树间预测 std（`rf_tree_ensemble_std`，非校准置信区间）；ridge/gbdt/xgboost/lightgbm 为训练残差 RMSE 的常数启发式（`residual_std_heuristic`），在 metadata 的 `residual_std` 与预测结果 `uncertainty.type/note` 中明确标注。
7. 指标：`n, mae, rmse, r2, mape_pct, max_abs_error, max_abs_rel_error_pct, mean_error_bias`，覆盖 fit/val/train/test/holdout；按族（geometry family）给出模型与物理基线误差；同时给出 TEST/HOLDOUT 的域覆盖率与域内指标。
8. 域：只用 FIT+VAL 训练行构建 `experiments.domain` 的特征 min/max、`build_raw_param_domain`（12 个原始参数）与 `build_joint_feature_support`（观测到的 `(pattern, n_rows)` 联合单元）；`evaluate_domain` 计算 TEST/HOLDOUT 覆盖。
9. 门禁（与 `experiments.fitting.acceptance_gate` 同阈值：`n_test≥3, R²≥0.75, MAPE≤5%, max_rel_error≤10%`）**并且** TEST 与 HOLDOUT 域覆盖率均须为 100%：
   - 通过 → `CANDIDATE_RESEARCH_ONLY`（research-only，绝不 release）；
   - 未通过 → `UNVERIFIED`，`status_reason` 列出失败项。
10. 对比：同时计算物理基线（K=1）在相同划分上的指标；只读加载 `artifacts/models/via-coupon-kgeom-dc/v003/model.joblib` 与 metadata，在同一 TEST/HOLDOUT 样本上冻结评估（不重训）并复核 v003 域覆盖（异常时记录 `evaluation_error` 并仅保留记录指标）。

## 7. 域门禁与 `predict()` 规则

`predict(version_or_name, features=None, raw_params=None, **kwargs)` 在查询时**重新调用** `planarmag.experiments.domain.evaluate_domain`（与训练同源：8 维特征箱 + 原始参数箱 + joint-feature support），并额外做 DC 作用域守卫：

- 输入：`features` 可为 8 维 dict / 8 元序列；`raw_params` 为原始设计 dict（含 `pattern, n_rows, n_cols, pitch_*, finished_diameter_mm, plating_um, barrel_length_mm, inlet_length_mm, pad_width_mm, edge_margin_mm, copper_thickness_um, temp_c`）。`features` 直接传完整设计 dict 时自动由 `params_to_features` 计算特征；`raw_params` 缺失时原始参数检查会拒绝（无法认证域）。
- 域内：返回 `status='OK'`、`decision='IN_DOMAIN'`、`use_model=True`、`prediction`/`predicted_K`（K）、`std`、`uncertainty{std,type,note}`、`physical_baseline{R_dc_ideal_ohm, R_dc_eff_pred_ohm, equation}`、`domain` 摘要、版本/名称/算法/模型状态/`data_hash`/`code_sha256`/`artifact_path`/`model_created_at`、`scope='DC_L2_COUPON_KGEOM_ONLY'`、`hardware='NOT_RELEASED'`。
- 域外/缺特征/缺原始参数/联合支持拒绝：
  `status = decision = 'OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION'`，`use_model=False`，`prediction=None`，`uncertainty.available=False`，`fallback='REAL_SIMULATION_REQUIRED'`，`reasons`（如 `raw_param_out_of_domain:['plating_um']`、`feature_out_of_domain:[...]`、`joint_feature_out_of_domain:['degenerate_staggered_joint_feature']`、`missing_feature_keys:[...]`）与 `domain` 明细。
- 非 DC 作用域守卫：传入 `frequency_hz/frequency_khz/freq_hz/hz > 0` 或 `application/analysis/mode/physics/scope/study/target_application` 非 DC 允许值（如 `ac`、`thermal`、`manufacturing`）→ 同样返回 `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION` + `use_model=False` + `scope_violation=True`、`fallback_reason='OUT_OF_SCOPE_NON_DC_COUPON_APPLICATION'`。
- 未知模型 → `MODEL_NOT_FOUND`，`use_model=False`；legacy 导入行 → `MODEL_NOT_PREDICTABLE_LEGACY_IMPORT`，`use_model=False`；产物缺失 → `MODEL_ARTIFACT_MISSING`。
- 每次预测写入 `predictions` 表（输入、输出、原因、`prediction_id`）并返回 `prediction_id`。

## 8. 版本管理与模型元数据

- 版本号 `vNNN` 在 `kind='data_lab'` 内全局递增（由 DB 现存最大编号 +1 自动生成）；`model_uid = data_lab:vNNN`，`model_id = via-coupon-kgeom-dc-datalab`，`name = kgeom-dc-<algorithm>-vNNN`。
- **不覆盖**：显式传入已存在版本或目标目录已存在时返回 `VERSION_EXISTS`，旧产物原样保留；版本字符串限制 `^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`（防路径穿越），非法返回 `INVALID_VERSION`。
- 每个版本目录（独占创建 `mkdir(exist_ok=False)`）：
  - `model.joblib`：`{model: Pipeline, algorithm, feature_names, version, name}`；
  - `metadata.json`：模型标识/算法/超参/候选比较/seed/quick、特征名、训练/选择/测试/holdout sample ids、分组、训练参数与特征（用于预测时域检查）、特征箱统计、`raw_param_domain`、`joint_feature_support`、`data_hash`、`dataset_id`、`code_sha256`（`data_lab.py` 文件 SHA-256）、依赖版本、指标摘要、门禁、状态、作用域与禁用列表、`hardware='NOT_RELEASED'`；
  - `evaluation.json`：各划分指标、按族指标、域覆盖率与完整域结果、TEST/HOLDOUT/VAL 预测明细、物理基线、v003 同样本对比；
  - `artifact_manifest.json`：上述三文件 SHA-256。
- DB 同步写入 `models`、`model_metrics`（fit/val/train/test/holdout）。若落库失败则清理本次新建目录，不影响旧版本。`status` 仅 `CANDIDATE_RESEARCH_ONLY` 或 `UNVERIFIED`。

## 9. 实际训练结果（real L2 DC 数据，`quick=True, seed=42`）

环境：Python 3.13.13，numpy 2.4.4，scikit-learn 1.9.1，joblib 1.6.0，xgboost 3.4.1，lightgbm 4.7.0。
`code_sha256 = 2c770d84d3dcd061f8c368b3b40cc825620dbb600e2fbf32f3af34f20b3b07d1`（6 个版本的 metadata 均记录此值；后续任何源码修改都会产生不同哈希）。

| 版本 | 算法 | 状态 | TEST R² | TEST MAPE% | TEST max rel% | HOLDOUT MAPE% | TEST/HOLDOUT 域覆盖 | 物理基线 TEST MAPE% |
| --- | --- | --- | ---: | ---: | ---: | ---: | --- | ---: |
| `v001` | gpr | **CANDIDATE_RESEARCH_ONLY** | 0.99856 | 0.228 | 0.366 | 0.499 | 1.0 / 1.0 | 31.54 |
| `v002` | rf | UNVERIFIED | 0.10164 | 5.511 | 9.255 | 4.610 | 1.0 / 1.0 | 31.54 |
| `v003` | ridge | UNVERIFIED（TEST 达标但 HOLDOUT R²=0.746<0.75） | 0.81857 | 2.593 | 4.030 | 3.402 | 1.0 / 1.0 | 31.54 |
| `v004` | gbdt | UNVERIFIED | 0.64092 | 3.174 | 5.569 | 3.886 | 1.0 / 1.0 | 31.54 |
| `v005` | xgboost | UNVERIFIED | 0.51876 | 3.557 | 6.624 | 4.739 | 1.0 / 1.0 | 31.54 |
| `v006` | lightgbm | UNVERIFIED | -0.21782 | 6.053 | 10.040 | 8.156 | 1.0 / 1.0 | 31.54 |

`v001` (GPR) 细节：FIT 28 / VAL 4 / TRAIN 32 / TEST 4 / HOLDOUT 10；TRAIN R²=0.9999987、VAL MAPE=0.0082%；HOLDOUT R²=0.99293、MAPE=0.499%、max rel=1.093%；按族 r3_staggered（TEST n=4：MAPE 0.228%、max rel 0.366%；HOLDOUT n=10：MAPE 0.499%、max rel 1.093%）。与冻结 v003 在同一 TEST/HOLDOUT 样本上的结果一致（TEST R²=0.998564、MAPE=0.2276%；HOLDOUT MAPE=0.4986%，域覆盖 1.0/1.0），因为 `quick=True` 的 GPR 在相同 FIT+VAL 上收敛到与 v003 等价的解；本次仅作对照记录，未改变或替代 v003。测试样本 `sample-test-r3_staggered-1-kg` 的域内预测：实际 K=1.329883，预测 1.334750 ± 0.038707（GPR 后验 std），相对误差 0.366%；`R_dc_ideal=5.495365e-4 Ω → R_dc,eff_pred=7.334941e-4 Ω`。`plating_um=250` 触发 `raw_param_out_of_domain:['plating_um']`；退化 `r1_staggered` 触发 `joint_feature_out_of_domain:['degenerate_staggered_joint_feature']`；`frequency_hz=100000` 触发作用域拒绝；全部 `use_model=False`。

## 10. API 摘要

```python
from planarmag.studio.data_lab import DataLab
lab = DataLab("artifacts/v1_studio/data_lab")          # 自动定位项目根；可传 project_root=...
summary = lab.import_existing_sources()                  # 只读、幂等导入；返回各 tier/来源/导入/跳过/哈希
runs = lab.list_runs({"tier": "L2_FEMM_2D"})             # 或 list_runs(tier=...)
samples = lab.list_samples("L2_FEMM_2D", verified_only=True)
st = lab.stats()
ds = lab.build_via_dataset()                             # READY 或 INSUFFICIENT_DATA（含 reasons）
res = lab.train_model("gpr", seed=42, quick=True, version=None)  # OK / VERSION_EXISTS / INSUFFICIENT_DATA / INVALID_ALGORITHM / ALGORITHM_UNAVAILABLE / TRAINING_FAILED
pred = lab.predict("v001", features=..., raw_params=...) # 或 predict("gpr", raw_params={...})
models = lab.list_models(); model = lab.get_model("v001")  # 支持 uid/version/name/algorithm/legacy id
cmp = lab.compare_models(); report = lab.model_report(write=True)
```

CLI（只操作 V1 工作区；默认工作区 `<project>/artifacts/v1_studio/data_lab`）：

```powershell
$env:PYTHONPATH="src"; $env:PYTHONDONTWRITEBYTECODE=1
python -m planarmag.studio.data_lab --import
python -m planarmag.studio.data_lab --train gpr --quick
python -m planarmag.studio.data_lab --stats
python -m planarmag.studio.data_lab --compare
python -m planarmag.studio.data_lab --report
python -m planarmag.studio.data_lab --predict v001 --params-json '{"n_rows":3,"n_cols":2,...}'
```

所有公开方法返回值经 `_json_safe` 处理：numpy 标量转 Python 类型，NaN/±Inf 转 `None`，可用 `json.dumps(..., allow_nan=False)` 严格序列化（测试覆盖）。

## 11. 测试

`python -m unittest tests.test_studio_data_lab -v` → **12 tests OK**（日志 `artifacts/v1_studio/data_lab/test_log.txt`）。覆盖：

- 真实双源导入计数（426/404 verified、L2 58/58、PM020 344/322）与源库 SHA-256 前后不变；重复导入幂等（imported=0）；查询 API；WAL/表齐全；legacy 模型只读导入。
- 未验证/失败样本不进入训练；缺失来源 graceful；无源数据时 `INSUFFICIENT_DATA`。
- 合成夹具（标记 `SYNTHETIC_TEST_ONLY`，仅存在于临时目录）：重复物理设计按优先级去重并记录 `duplicate_of`；`LAYOUT_SCAN` 排除；同族跨 train/test 组泄漏被拦截（评估侧移除、TEST 为空则 `INSUFFICIENT_DATA` 且不落库）；FIT/VAL/TEST/HOLDOUT 分组无泄漏；重复构建 `dataset_id/data_hash` 稳定。
- 真实数据训练 `gpr`/`rf` quick：产物齐全、metadata 字段完整、v001 GPR 通过门禁为 `CANDIDATE_RESEARCH_ONLY`、v002 RF 保留但不达标为 `UNVERIFIED`、v003 对比可读；物理基线对比；历史版本 `v001` 碰撞返回 `VERSION_EXISTS` 且旧 manifest 哈希不变；非法版本/算法 graceful；`model_metrics`、`compare_models`、`model_report`。
- `predict()`：域内预测+物理基线+不确定度；原始参数越界、特征越界、联合支持退化、缺特征、缺原始参数、非 DC 作用域（AC/热/制造）全部回退且 `use_model=False`；未知模型与 legacy 行拒绝；预测留痕；JSON 严格可序列化。
- 隔离合成夹具上验证 `ridge/gbdt/xgboost/lightgbm` quick 训练与域门禁预测；不写生产工作区。
- 静态检查：`data_lab.py` 不含 pyfemm/requests/urllib/socket/subprocess/win32com/http(s) 等求解器或网络调用；DC-only 作用域声明固定。

## 12. 局限与未决

- **训练数据有限**：仅 46 个可用 L2 DC 样本（FIT 28 / VAL 4 / TEST 4 / HOLDOUT 10），TEST 仅 4 个点且只来自单一 `r3_staggered` 族；指标方差大、树模型样本外外推弱（v002–v006 未达门禁）。更大的 `r1_staggered` 退化族与 `r4_staggered` 仍未在训练域内（沿用 V0 的 joint-support 拒绝规则，KI-14 的正式闭合仍需新数据/独立验证）。
- **非 AC/热/耦合/制造模型**：仅固定 0 V、2-D、0 Hz、等温 DC current-flow + 解析 barrel 的 `K_geom` 研究代理；不能替代 FEMM/Maxwell/PLECS 或实测，不得用于损耗、温升、绕组/磁芯设计放行或生产。
- **无真实 L4 实验数据**：库内 L4 仍为 0；PM020 的 LITERATURE 行为 `verified=0`，不参与训练。
- **legacy v003 仍为 V0 `RELEASED_RESEARCH` 历史记录**：本模块只读导入其元数据并在同一样本上冻结对比，不改写其状态、不复用其 `RELEASED` 状态到 V1；V1 最高状态为 `CANDIDATE_RESEARCH_ONLY`。
- **非 quick 训练路径**（更多候选/重启）未在生产实跑，仅代码路径存在；`quick=True` 结果不应当作超参最优证明。
- **合成数据**：正式 `research.sqlite` 不含任何合成样本；`SYNTHETIC_TEST_ONLY` 夹具只在测试临时目录创建并清理。
- 硬件始终 **NOT_RELEASED**。
