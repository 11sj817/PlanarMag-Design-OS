# V0.1.8 测试隔离性与跨平台可移植性独立审计

- 审计对象：`PlanarMag-Design-OS` 工作树（含其他并行子代理正在写入的 V0.1.8 未提交文件）；只读扫描 `tests/test_*.py`、`.gitattributes`/`.git/config`、`scripts/run_ci_checks.py` 与 `artifacts/DELIVERY_MANIFEST.json`。
- 审计时间/环境：2026-12-29（本地 Windows，Python **3.13.13**）。
- 审计方式：新增只读静态扫描器 `scripts/audit_test_isolation_v018.py`（AST/正则 + 可选受保护树前后 SHA-256）。扫描器**不导入/不执行任何测试**，不运行求解器、不联网、不调用 git，不写主数据；本次仅在仓库新增负责的 4 个文件，未修改任何被审测试/脚本/数据/DB/模型。硬件状态：**NOT_RELEASED**。
- 产物绑定（SHA-256）：

| 文件 | 字节 | SHA-256 |
|---|---:|---|
| `scripts/audit_test_isolation_v018.py` | — | `9abf09b4936e28afdae0ab677de925e002d98ea863bbe4bd164f29d7fff73516` |
| `tests/test_audit_test_isolation_v018.py` | — | `6923619c35485fd6158a19606776bf3f84915db1ae0f24339273b1293e4ddcb4` |
| `artifacts/validation/test_isolation_audit_v018.json` | 152,974 | `0097046383a3fe3ca1a60320b0c5e7a6d9c18cccf0f5aff21e50f4f2f0e94e53` |
| `docs/reviews/test_isolation_audit_v018.md` | — | 本文件 |

> 说明：其他 V0.1.8 文件在审计期间仍在并行写入（扫描时 114 个测试模块，其中 19 个新 V0.1.8 模块尚未登记到 `scripts/run_ci_checks.py`）。统计数字绑定上述 artifact 生成时点；JSON 含完整 issue 列表（高/中全部列出，低/信息按规则限流并给出全量计数）。

---

## 1. 结论摘要

**静态只读扫描完成，未发现测试直接写入真实交付物的高/中风险（`repo_write` 类高/中 = 0，`deliverable_side_effects` 直接写/危险脚本调用 = 0）。但发现明确的高风险跨平台/行尾可移植性问题：缺少 `.gitattributes`，`DELIVERY_MANIFEST.json` 有 193/746 条文本哈希依赖 CRLF 字节，42 处测试用原始字节 SHA 比较文本文件，25 处十六进制常量只匹配 CRLF 工作树字节；另有 4 个 V0.1.8 新测试无条件在 Windows 绝对路径下 `mkdir/TemporaryDirectory(dir=...)`，在 Linux/macOS 上会在仓库 CWD 创建字面量 `D:\Temp\...` 相对目录树。所有发现均未在本轮修复（不在负责文件范围内），完整修复建议见下。**

| 指标 | 结果 |
|---|---|
| 扫描测试模块 | 114（CI 离线列表 81，显式排除 14，未登记 19 个 V0.1.8 新模块） |
| 发现总数 / 输出条数 | 1151 / 181（高/中全部输出） |
| 严重度 | 高 **54**，中 **86**，低 965，信息 46 |
| 只读自检 | `scan_readonly=true`；protected tree 1258 文件前后 `tree_sha256=45da7831…` 一致，changed/added/removed = 0/0/0 |
| 文本行尾（非 archive，806 文件） | LF-only 601，CRLF-only **197**，mixed 0，no_newline 8；`artifacts/` 192 CRLF-only |
| Manifest（765 条；746 条文本） | raw 匹配 739，LF 匹配 546，**CRLF-only 哈希 193**，LF-only 0，未匹配/新增 7（并行新增/变更文件尚未重建 manifest） |
| 已知缓解核实 | 临时模型副本冻结评估 5 处、只读 SQLite URI 8 文件、LF 归一化哈希 18 文件、行尾变体候选 11 文件、`PMDOS_*` opt-in 门 10 处、`summarize_new_data` 临时输出重定向 1 处（详见 `verified_mitigations`） |
| 本审计测试 | `python -B -m unittest tests.test_audit_test_isolation_v018 -v` → **Ran 10 tests in 56.399s — OK** |

---

## 2. 高风险发现（54 条，按规则归并；逐条见 JSON `findings`）

| # | 严重度 | 规则 / 位置（文件:行） | 证据（observation） | 修复建议 |
|---|---|---|---|---|
| H1 | 高 | `gitattributes_missing` — `.gitattributes`（不存在）；`TIS-001` | `.gitattributes` 缺失；197 个文本文件工作树为 CRLF-only；仓库 `.git/config` 未设置 `core.autocrlf`（本机全局配置为 `true`，因而同一份代码在不同克隆/OS 下工作树行尾不一致）；`manifest_eol_dependent_hash=193` | 新增 `.gitattributes`：`* text=auto eol=lf`，并为 `*.sqlite`、`*.joblib`、`*.png` 等声明 `binary`；统一按 LF 字节重建 manifest 与固定哈希。 |
| H2 | 高 | `manifest_eol_dependent_hash` — `artifacts/DELIVERY_MANIFEST.json`；`TIS-002` | 746 条文本中 **193 条**记录的 SHA-256 等于 CRLF 工作树字节哈希、不等于 LF 归一化哈希（例：`artifacts/models/via-coupon-kgeom-dc/v003/metadata.json`、`artifacts/analytical/thermal_examples_v016.json`、`artifacts/validation/datasets_validation_v013.json`、`docs/research/domain_gate_hardening_v017.md`）。Linux/LF 检出后 `scripts/audit_delivery.py` 的 manifest 校验将误报 193 个“篡改”。另有 7 条与当前字节不匹配（并行新文件尚未纳入/重建 manifest）。 | `build_report.py` 生成 manifest 与 `audit_delivery.py` 校验时对文本按 LF 归一化哈希（或至少接受 raw/LF/CRLF 变体），并在 `.gitattributes` 固定 LF 后重建 manifest。 |
| H3 | 高 | `raw_byte_hash_line_ending_sensitive` — 42 处，`TIS-004/005/006/007/008/009/010/016/017/018/021–032/033–046/047/048/050/051/052/054` 等 | 测试用 `sha256_file`/`hashlib.sha256(path.read_bytes())` 对仓库文本（模型 JSON、评估 JSON、文档、脚本 `.py`、FEMM/Maxwell 汇总）做原始字节哈希，并与记录值/常量比较。代表位置：`tests/test_domain_joint_support_v017.py:537,585,614,625,656,657,729`；`tests/test_domain_joint_support_v018.py:612,652,794,807,848`；`tests/test_additional_heldout_check_v017.py:301,953`；`tests/test_multifamily_femm_check_v018.py:301,307`；`tests/test_ood_family_check.py:279`；`tests/test_independent_family_check_v016.py:194`；`tests/test_analyze_external_benchmarks_v016.py:572`；`tests/test_analyze_fbw_trends_v017.py:370,574,575`；`tests/test_build_ac_coupled_dataset_v018.py:192`；`tests/test_compare_dowell_femm_scan.py:604`；`tests/test_compare_multilayer_dowell_v016.py:1153`；`tests/test_coupled_mesh_sensitivity.py:576`；`tests/test_external_datasets.py:597`；`tests/test_external_planar3d_data.py:444,709`；`tests/test_femm_ac_airbox_sensitivity.py:802,804`；`tests/test_femm_ac_foil_scan.py:457`；`tests/test_femm_ac_mesh_convergence.py:1267`；`tests/test_femm_ac_multilayer_gap_v017.py:1164`；`tests/test_femm_ac_multilayer_mesh_400k_v017.py:1379,1410`；`tests/test_femm_ac_multilayer_mesh_v016.py:1399,1423`；`tests/test_femm_ac_temperature_v016.py:1302,1304`；`tests/test_llc_fha_budget_v017.py:1429`；`tests/test_v004_candidate_v018.py:361`。 | 统一使用 LF 归一化哈希（`raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")`）或像 `test_maxwell_via_lowfreq_v017`/`test_plecs_llc_*` 一样接受 raw/LF/CRLF 候选；固定 `.gitattributes` 后从 LF 字节重新生成存储哈希。 |
| H4 | 高 | `raw_hash_literal_crlf_only` — 25 处，`TIS-011–015,019,020,049,053` 等 | 硬编码 64 位十六进制常量只匹配当前 CRLF 工作树字节、不匹配 LF 字节且未使用行尾变体容错：`tests/test_check_maxwell_terminal_balance_v018.py:63–67`（5 个历史汇总哈希）；`tests/test_curated_benchmark_points_v017.py:65` 与 `_v018.py:71`（`ce8eda…` 对应 `curated_benchmark_points_v014.jsonl`）；`tests/test_multifamily_femm_check_v018.py:59` 与 `tests/test_v004_candidate_v018.py:64`（`97fab7…` 对应 `v003/metadata.json`）；`tests/test_additional_heldout_check_v017.py:290`（`97fab7…`）。 | 改为 LF 规范哈希常量，或统一走 raw/LF/CRLF 变体匹配函数；避免在测试中钉住 Windows 工作树字节。 |

---

## 3. 中风险发现（86 条，按规则归并；逐条见 JSON `findings`）

| # | 严重度 | 规则 / 位置（文件:行） | 证据 | 修复建议 |
|---|---|---|---|---|
| M1 | 中 | `posix_windows_temp_dir_pollution` — 14 处（非 opt-in 4 文件 10 处 + opt-in 降级 4 处）：`tests/test_l4_hardening_v018.py:39–40`；`tests/test_plecs_waveform_hardening_v018.py:126–127,572–574`；`tests/test_check_maxwell_terminal_balance_v018.py:95–96`；`tests/test_plecs_runtime_strategy_v018.py:606–607` | 这些新测试把 `Path(r"D:\Temp\19863\opencode\...")` 当 `TemporaryDirectory(dir=...)` 的父目录并无条件 `.mkdir(parents=True)`。在 Linux/macOS 上 `Path(r"D:\...")` 是相对路径，会在当前工作目录（CI 为仓库根）创建名字含反斜杠的字面量目录树；即使 leaf `rmdir`，父目录 `D:\Temp\19863\opencode` 仍残留为仓库污染。这些模块尚未登记到 `run_ci_checks.py`，一旦加入 CI 即触发。 | 使用 `tempfile.TemporaryDirectory()` 默认临时目录（如 `tests/test_map_plecs_signals_v018.py:42–46` 的 `.drive` 守卫，已验证为可移植模式），或仅在 `os.name == "nt"`/`.drive` 存在时使用固定路径并清理父目录。 |
| M2 | 中 | `windows_abs_path_in_fs` — 27 处（多数为只读/存在性检查或负向 fixture）：真实主机路径常量 `tests/test_plecs_llc_long_v016.py:31`（未使用的 `C:\Users\19863\Desktop\AHB\...\LLC16K.plecs`）、`tests/test_plecs_runtime_strategy_v018.py:27`；Zotero 路径 `tests/test_zotero_numeric_mining.py:41–42,371`、`tests/test_literature.py:48`；共享临时根/专用临时路径常数 `tests/test_coupled_n20_full.py:33`、`tests/test_plecs_llc_local_v017.py:30`、`tests/test_plecs_llc_long_v016.py:34`、`tests/test_plecs_llc_sim_script.py:375,1710`、`tests/test_femm_ac_multilayer_mesh_400k_v017.py:267` 及 10 余个 excluded/opt-in 测试。 | 删除未使用的绝对主机路径常量；所有临时/外部资源路径改用项目相对路径 + `TemporaryDirectory` 或显式 `skipTest` 探测；不要把个人目录路径写入测试。 |
| M3 | 中 | `live_solver_availability_gated` — 5 处：`tests/test_femm_coupled.py:318–349`（`test_real_femm_coupled_3x3_coupon`）；`tests/test_femm_integration.py:19,46,54`；`tests/test_kicad_integration.py:46,79` | 这些真实 FEMM/KiCad 调用只按“工具可用性”跳过，没有 `PMDOS_*` 显式 opt-in；在装有 FEMM/KiCad 批处理 Python 的主机上跑全量测试会自动真实求解/DRC。它们都在 `run_ci_checks.py` 的排除列表，因此 CI 无影响；未发现直接 solver SDK 顶层导入或未 mock 的网络调用。 | 对这些集成测试同样加 `@unittest.skipUnless(os.environ.get("PMDOS_RUN_...") == "1")`；保留可用性跳过作为第二道门。 |
| M4 | 中 | `manifest_hash_mismatch` — `artifacts/DELIVERY_MANIFEST.json`（7 条文本条目） | 当前工作树 7 个文本条目与 manifest 中记录的 raw/LF 哈希都不匹配：并行 V0.1.8 修改/新增文件尚未触发 manifest 重建（或 manifest 生成后又变更）。 | 收尾时按既定顺序重建 `summarize_new_data → build_report → audit_delivery`，并确认 manifest 覆盖新文件。 |

---

## 4. 低风险/信息与误报边界

- `strict_float_equality` 170 处、`float_high_precision_assert`（`places>=14`）674 处，均为 **low**：多为确定性公式/存储 JSON 重算的严格比较或 `places=12` 之外的高精度断言；代表位置如 `tests/test_assess_n20_coupled_temperature_v017.py:301`（`rho_factor(t) == copper_resistivity(t)/COPPER_RHO_20_OHM_M`）、`tests/test_llc_fha_budget_v017.py:1183`（`efficiency == output/input`）、`tests/test_analytical_hardening_v018.py:252,299`（`closed_window_tolerance` 等值）、`tests/test_data_factory.py:170–171`（`places=12`）。跨 Python/libm/NumPy 版本风险低但非零；建议高精度/超越函数断言改用显式容差或 `places<=12`。
- `write_target_unclassified` 89 处、`store_mutation_unclassified` 3 处、`store_open_unclassified` 1 处、`sqlite_connect_unclassified` 1 处、`cleanup_target_unclassified` 0 处：静态污点无法解析某些辅助函数返回值/变量，保守标为 low；人工抽查真实仓库未发现其中隐藏的真实主数据写入（高/中 `repo_write` 为 0）。
- `shared_host_temp_scan` 4 处（low）：`tests/test_plecs_llc_local_v017.py:832,836`、`tests/test_plecs_llc_long_v016.py:756,758` 扫描共享根 `D:\Temp\19863\opencode` 的残留目录；Windows 上受其他并行运行影响，Linux 上因路径不存在而 `skipTest`。建议只检查本测试创建的目录。
- `windows_path_literal_occurrences` 46 处（info）：绝大多数是路径清洗/负向 fixture 字面量（如 `C:\Users\alice`、`\\server\share`、`D:\Fake\ansysedt.exe`），属于有意测试数据，不构成主机依赖；已与真实 `Path(...)` 使用区分。

---

## 5. 已核实的历史缓解（known mitigations，observation）

- **`test_data_factory` 临时模型副本**：`tests/test_data_factory.py:29–32` 复制 DB 到临时目录；`158–174` `shutil.copytree(MODEL_DIR, model_copy)` + `UPDATE models SET artifact_dir=?` 后再 `evaluate_frozen_model`，并断言临时副本生成 `evaluation_verify2.json`；`rollback_model` 仅作用于临时 store（`194–197`）。**VERIFIED（静态模式 + 测试通过）**。
- **`test_domain_raw`**：DB 以 `?mode=ro&immutable=1` 只读打开（`82–85`）；`setUp` 复制 DB+模型到 `TemporaryDirectory` 并重定向 `artifact_dir`（`340–354`）；训练写 `artifact_root=self.tmp_path/"trained_models"`（`425–430`）；冻结评估均走临时副本。**VERIFIED**。
- **`test_domain_joint_support_v017`**：只读 DB URI + `PRAGMA query_only`（`81–85`）；临时 DB/模型副本后再评估（`695–708`）。**VERIFIED**。但该文件同时存在 H3 的原始字节哈希问题（`537/585/614/625/656/657/729`），未修复。
- **V0.1.7 行尾缓解**：`test_assess_n20_coupled_temperature_v017.py:205–208,760` 对哈希做 LF 归一化；`test_audit_maxwell_via_v016.py` 配合 `scripts/audit_maxwell_via_v016.py:241–250` 生成 LF 规范哈希并保留 raw/LF/CRLF 候选（测试仅对临时副本做篡改）；`test_maxwell_via_lowfreq_v017.py:64–71` 使用 `_hash_candidates`；`test_plecs_llc_long_v016.py:652–658` 与 `test_plecs_llc_local_v017.py:825–829` 接受 raw/LF/CRLF 变体。**VERIFIED（静态）**。
- **报告/summary/交付审计副作用**：`test_report_builder.py` 只导入纯 helper、从不调用 `build_report.main()` 或 subprocess（临时 fixture only）；`test_summarize_new_data.py:2551–2554` 对真实根调用时用 `--json-out/--md-out` 指向临时目录；`test_audit_delivery.py:921–929` 对真实根仅调用只读 `run_audit(ROOT, db_path=<temp copy>)` 且不写默认输出。`checks.deliverable_side_effects.direct_repo_write_findings=0`、`unsafe_script_invocation_findings=0`。**VERIFIED（静态）**。
- **真实求解器 opt-in**：10 个 FEMM live 测试作用域均以 `PMDOS_* == "1"` 门控（`verified_mitigations.optin_solver_gates`）；`test_map_plecs_signals_v018.py:42–46` 使用 `.drive` 守卫（已验证的可移植 Windows 临时路径模式）。直接 solver SDK 导入=0，未 mock 网络调用=0；PLECS RPC/OpenAlex/PDF 下载测试均使用 fake socket/注入 `get_fn`/mock patch。

---

## 6. 测试与验证结果（本轮实测）

| 检查 | 命令 | 结果 |
|---|---|---|
| 审计脚本语法/运行 | `python -B scripts/audit_test_isolation_v018.py --verify-readonly --output artifacts/validation/test_isolation_audit_v018.json --quiet` | rc=0；152,974 B < 200 KB；`scan_readonly=true`；114 模块；1151 条发现（高 54/中 86/低 965/信息 46），输出 181 条 |
| 新增单测 | `python -B -m unittest tests.test_audit_test_isolation_v018 -v` | **Ran 10 tests in 56.399s — OK**：合成恶意 fixture 覆盖 repo 写/删、SQLite/SimulationStore/`evaluate_frozen_model`/`train_model_version`、真实 solver 导入/调用、未 mock 网络、opt-in 与 fake 排除、Windows 绝对路径与 POSIX 目录污染、`.drive` 守卫、原始 SHA/CRLF manifest/CRLF 常量、严格 float；真实仓库 schema/计数/高·中全量输出/紧凑大小/确定性两次运行一致/受保护文件前后哈希不变；CLI 输出路径拒绝、`--fail-on-high`、snapshot 对比漂移检测 |
| 清理 | 临时探针全部位于 `D:\Temp\19863\opencode\v018_tisaudit_tmp`，收尾已删除 | — |

> 未执行：真实 FEMM/Maxwell/PLECS/KiCad 求解、联网、git commit/push；未运行全量 81 模块 CI（不在本子任务范围）。行尾导致的失败为基于“记录哈希等于 CRLF 字节而非 LF 字节”的静态判定，未在 LF 副本上实跑被审测试。

---

## 7. 残余风险与建议（按优先级）

1. **先修行尾策略（H1/H2/H3/H4）**：添加 `.gitattributes` → 统一 LF 检出 → 将脚本/测试中的文本哈希改为 LF 归一化或变体匹配 → 从 LF 内容重建 `DELIVERY_MANIFEST.json` → 重新生成固定哈希常量。否则同一提交在 Windows 新克隆（`core.autocrlf=true` 会把 LF 文件变 CRLF，破坏按 LF 记录的原始哈希测试）和 Linux CI（LF，破坏按 CRLF 记录的原始哈希测试）至少一侧会失败。
2. **清理新 V0.1.8 测试的 Windows 临时路径（M1/M2）**：`test_l4_hardening_v018`、`test_plecs_waveform_hardening_v018`、`test_check_maxwell_terminal_balance_v018`、`test_plecs_runtime_strategy_v018` 在加入离线 CI 前改为 `TemporaryDirectory()` 默认目录或 `.drive`/`os.name` 守卫；删除未使用的主机绝对路径常量（`test_plecs_llc_long_v016.py:31`、`test_plecs_runtime_strategy_v018.py:27` 等）。
3. **给真实 solver 集成测试补显式 opt-in（M3）**，避免装有 FEMM/KiCad 的机器上全量 unittest 意外触发求解/DRC。
4. **收尾重建 manifest（M4）**，并审计新 V0.1.8 文件的 raw-hash/CRLF 常量（`test_check_maxwell_terminal_balance_v018`、`test_multifamily_femm_check_v018`、`test_v004_candidate_v018`、`test_curated_benchmark_points_v018`、`test_domain_joint_support_v018`）。
5. **降低高精度 float 断言**：跨 Python/平台发布前将 `places>=14` 与严格 `==` 的浮点重算断言改为明确容差；此项为低风险改进。

**审计本身限制**：纯静态 AST/启发式污点分析，无法覆盖动态别名、运行时 monkeypatch、`importlib` 动态加载测试外的副作用；`--verify-readonly` 只证明扫描过程本身未改受保护树，不证明外部测试运行安全；结果绑定扫描时工作树状态，其他子代理后续改动需重跑审计脚本。
