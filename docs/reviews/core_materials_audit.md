# `core_materials.py` 与 v013 真实数据集一致性与边界行为独立审计

- 审计对象：`src/planarmag/analytical/core_materials.py`、`tests/test_core_materials.py`、`datasets/core_loss/steinmetz_parameters_v013.jsonl`、`datasets/core_loss/README.md`、`docs/research/core_loss_materials_v013.md`（均为当前工作树实际读取版本）。
- 基线版本：Git `HEAD = 8b717acacb6681e805f0af288eda786bd7eeb86c`（2026-12-28 13:55:46 +0800，`Fix remaining Linux CI portability checks for V0.1.4 artifacts`）。
- 审计时间：2026-12-28。Python 3.13.13（`D:\DevTools\Python313\python.exe`）。
- 审计方式：**只读独立复核**。未修改任何已有代码/数据/文档，未运行求解器（FEMM/Maxwell/PLECS/KiCad），未执行 `git commit/push`；全部 Python 以 `-B` + `PYTHONDONTWRITEBYTECODE=1` 运行，只读导入 `src/planarmag`。原厂 XLS/PDF 本轮未重新下载或重新解析（按 README/研究文档，仓库不保存原始文件）；采集脚本 `scripts/collect_core_loss_parameters.py` 未重跑。
- 临时脚本与原始输出仅写入 `D:\Temp\19863\opencode\core_materials_audit_scan.py`、`core_materials_audit_probe2.py` 及对应 `*_stdout.txt` / `*_out.txt`；仓库内唯一新增文件是本 Markdown。
- 工作树并发说明：审计期间及之后 `git status --porcelain=v1` 出现多个**非本审计产生**的未跟踪 V0.1.5 并发文件（审计开始时先见到 4 个：`artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json`、`docs/research/ood_family_check_v015.md`、`scripts/extract_oa_benchmarks_v015.py`、`scripts/run_ood_family_check.py`，随后并行会话又新增了 FEMM/Via/Maxwell/PLECS 相关脚本、测试与文档；全部为未跟踪 `??`，已跟踪文件 `git diff --stat` 为 0 行）；本轮未读取、未修改、未纳入结论。
- 证据标签：**observation** = 本轮实际运行输出；**inference** = 由观察推导；**unknown** = 本轮未复核。硬件/制造状态：**NOT_RELEASED**。本审计只证明软件读取、换算与域判定行为，不构成材料模型精度验证或设计放行。

被审对象哈希（observation）：

| 文件 | 大小 (bytes) | SHA-256 |
|---|---:|---|
| `src/planarmag/analytical/core_materials.py` | 58 878 | `22133867e8967ecb1c24f96f00a87f9a9ce59c8f2e66f855522471e64a79922f` |
| `src/planarmag/analytical/core_loss.py` | 17 817 | `ef69a5fbe175d899e9a3a458a6f0c68c15afd4ac25e305d58882064e0eb2e120` |
| `tests/test_core_materials.py` | 81 549 | `d1c8df1a4245a3484be5ab9c595ed09d8c25bb33cb2c9f400e38e99ac4e283d5` |
| `datasets/core_loss/steinmetz_parameters_v013.jsonl` | 125 341 | `42c40c8e60b8eb20df1ba19ce3cdf6ab89c4293d9abe401ca8f5b233d4dc5553`（与 README 一致） |
| `datasets/core_loss/README.md` | 16 837 | `606c3bcbf11fc5cb8461f9950e45e6fbdf093727ec34c184498a58dddeae64e3` |
| `docs/research/core_loss_materials_v013.md` | 33 753 | `7abafe03b54e3ceafd8744d735dd50222dae2454f5d7b0496e967edae6424059` |

---

## 1. 结论摘要

**总体结论：在 v013 范围内，`core_materials.py` 对 41 条真实数据的加载、`k_SI` 换算、温度模型、缺失范围拒绝、歧义拒绝与外推标记均与其文档契约一致（VERIFIED）；独立用 `core_loss.volumetric_loss_steinmetz` 复算 35 个成功示例全部逐浮点相等。未发现算错、单位错、静默把缺失范围当覆盖或静默替用户选记录的功能缺陷。发现 1 项与 `AGENTS.md` 措辞不一致的警告缺口（3C98 重叠）和若干边界/透明性风险（均不改变数值一致性结论）。**

| 审计维度 | 状态 | 关键实测证据（observation） |
|---|---|---|
| 数据集加载/模式 | **VERIFIED** | `load_steinmetz_records()` 返回 41 条、10 材料；`loaded == raw`；`record_id` 唯一；3 类键集合分别 21/6/14 条；全部 `retrieved_at=2026-12-28`、`waveform=sinusoidal`、https URL、非空 provenance |
| 字段/来源清点 | **VERIFIED** | Ferroxcube 21 / TDK Corporation 6 / TDK Electronics (EPCOS) 14；`PRIMARY_MANUFACTURER_FILE_READ` 21 / `PRIMARY_DATASHEET_READ` 6 / `PRIMARY_MANUFACTURER_TOOL_READ` 14；三组 reported 单位字段分别统一为 `(Hz,T,mW/cm^3)` 21 行与 `(kHz,mT,kW/m^3)` 20 行 |
| Ferroxcube 多项式 | **VERIFIED** | 21 行全部含 `temperature_factor`；独立复算 `Cm*(ct2*T²-ct1*T+ct0)` 与存储 `k_SI` 最大相对差 `3.991e-12`；`value_at_temp_c` 最大相对差 `1.110e-15`；所有 `temp_c=100`；多项式对全部实数 T 恒正（判别式均 <0，最小值 ≥0.6699） |
| PC95 范围与温度 | **VERIFIED** | 6 行温度恰为 `[25,60,80,100,120,140]`；`f∈[100k,300k]`、`b∈[0.05,0.2]`、`b_max=0.2`；独立复算 `k_SI` 最大相对差 `1.80e-16`；100 kHz/200 mT 复算 359.7/277.1/240.6/236.0/277.8/330.5 kW/m³，与 README/研究文档一致 |
| N87 温度/参考点/派生 k | **VERIFIED** | 14 行：`pl_temp` 9 行（40–120 °C，100 kHz/100 mT）+ `pl_freq` 5 行（25/50/200/300/500 kHz，100 mT/100 °C），100 kHz 行只存一次；`b_max/f_min/f_max` 全为 `null`，`reference_b_t` 全为 0.1；`k_value_as_reported` 全为 `null`；独立复算 `k_src` 相对差 0、`k_SI` 最大相对差 `2.98e-15`、参考点 `P_v` 最大相对差 `3.11e-16`；无重复参考元组 |
| 缺失范围不当覆盖 | **VERIFIED** | 3C95/3C90/3C98/3F3/3F36/3C94 行 `b_max_t=null`：带 `b_pk_t` 查询全部 `matched=0` 并给出 "b_max_t is not declared"；N87 非参考点频率/磁密、PC95 50 mT 以下与离散温度之间均拒绝；全部 41 行中仅 22 行（3F4 2 + PC95 6 + N87 14）在某条件下可无外推计算 |
| 合法查询/计算 | **VERIFIED** | PC95 100 kHz/0.1 T/100 °C → `tdk_pc95_100c`，`pv=37235.51206544377 W/m³`，`extrapolation=False`；3F4 1 MHz/0.04 T/100 °C → `ferroxcube_3f4_row29`，`pv=105902.01761737857 W/m³`，`extrapolation=False`；N87 100 kHz/0.1 T/100 °C → `pv=50700.0 W/m³`（浮点 `50700.00000000001`），`k_source=derived_from_vendor_tool_output` |
| 越界/缺失温度/外推 | **VERIFIED** | PC95 90 °C 无 `record_id`：无论 `allow_extrapolation` 真假均 `ValueError`（明确说明不插值、不替用户选记录）；给 `record_id=tdk_pc95_100c` + `allow=True` 才返回，`extrapolation=True` 并列出原因；PC95 50 kHz、0.25 T、3F4 0.06 T 同样先拒绝、显式允许后返回并带 `extrapolation:` 警告 |
| 歧义记录 | **VERIFIED（拒绝行为）** | 3C98 100 kHz 无 `record_id`：`allow=False` 拒绝（两条均因 b 未声明）；`allow=True` 报 `ambiguous`（row26/row27）。3C95 400001 Hz、3C94 400001 Hz、3F36 499999.5 Hz、N87 150 kHz 的 `allow=True` 均报歧义而不自动选行；显式 `record_id` 才返回。**但 3C98 重叠没有专门的 warning 文本（见 §4.1）** |
| 特殊警告 | **VERIFIED** | 3C90：1 条含 764/450/114/<=80/"not validated design data" 的警告；3F3 三行均含 `Obsolete` 警告；3F36 row33 含 `beta (2.49772) < alpha (2.61053)` 不能转 iGSE 警告（`steinmetz_k_to_igse_ki` 抛 `ValueError`）；N87 每次匹配/计算均带 "not printed by the vendor…derived" 警告；PC95 带 reference-fit 警告 |
| 独立 `core_loss` 复算/单位/显示 | **VERIFIED** | 35 个成功示例 `volumetric_loss_steinmetz` 复算值与返回值逐浮点相等（`indep_equal=True`，`rel=0.0`）；用原始 JSONL 字段独立重算的 `k_SI` 与返回值最大相对差 `1.81e-16`，`pv` 最大相对差 `2.82e-16`；`units` 明确 `W/m^3 / Hz / T (peak, sinusoidal) / degC` |
| `k_source` 诚实性 | **VERIFIED** | PC95 → `vendor_reported_k_converted_to_SI`；Ferroxcube → `vendor_temperature_polynomial`；N87 → `derived_from_vendor_tool_output`（`k_value_as_reported=null`，`find` 与计算结果均带派生警告）。未出现把 N87 派生 `k` 标成厂商印刷值的情况 |
| 测试 | **VERIFIED（现有 36/36 通过）；覆盖有缺口** | `python -B -m unittest tests.test_core_materials -v`：`Ran 36 tests in 2.492s` / `OK`；`tests.test_core_loss_dataset`：`Ran 8 tests in 0.155s` / `OK`。缺口见 §5（仅报告，未改测试） |
| 发现问题 | **无阻断性数值/域判定缺陷；1 项文档不一致 + 若干边界风险** | 3C98 重叠无显式 warning 文本（与 AGENTS.md 措辞不符）；多项式温度无查询侧范围且 `extrapolation=False`；3F36 印刷半开频段存在两个 1 Hz 缺口；单点延伸段无专门警告；3F4 `record_b_range_t.min=0.0` 为代码推断；N87 0.2 T 外推选 0.1 T 行得 346.45 kW/m³（比 MDT 200 mT 值低 11.83%） |

**范围限制**：本轮没有重新访问厂商网站/原始 PDF/XLS，故“数据与厂商原始文件一致”不在本轮验证范围（沿用采集脚本/数据集测试的声明）；物理精度（平面磁芯修正、非正弦/iGSE、直流偏置、热耦合）未验证；硬件仍 `NOT_RELEASED`。详见 §7。

---

## 2. 审计范围与方法

- 逐行阅读：`AGENTS.md`、`src/planarmag/analytical/core_materials.py`（全部 1 377 行）、`src/planarmag/analytical/core_loss.py`（451 行）、`tests/test_core_materials.py`（1 594 行）、`tests/test_core_loss_dataset.py`（前 150 行 + 运行结果）、`datasets/core_loss/steinmetz_parameters_v013.jsonl`（全部 41 行）、`datasets/core_loss/README.md`、`docs/research/core_loss_materials_v013.md`。
- 独立脚本 `D:\Temp\19863\opencode\core_materials_audit_scan.py`（输出 `core_materials_audit_stdout.txt`，705 行）与 `core_materials_audit_probe2.py`（输出 `core_materials_audit_probe2_out.txt`）只读调用 `load_steinmetz_records`、`find_steinmetz_records`、`steinmetz_loss_density`、`core_loss.volumetric_loss_steinmetz`、`core_loss.steinmetz_k_to_igse_ki`。
- 独立复算不调用 `core_materials` 内部换算函数（`_k_to_si`/`_validate_record` 等），而是在审计脚本中按 README §3 公式重新实现 `k_SI` 换算：`k*p_scale*f_scale^(-α)*b_scale^(-β)`、Ferroxcube 二次多项式、N87 `k_src=P_vsin/(f_khz^α*B_mT^β)`。
- 运行测试模块时使用 `python -B`（`PYTHONPATH=src`、`PYTHONDONTWRITEBYTECODE=1`），避免写入字节码。测试输出保存于 `D:\Temp\19863\opencode\core_materials_unittest_out.txt`、`core_loss_dataset_unittest_out.txt`。
- 未运行 `scripts/validate_datasets.py`、`scripts/collect_core_loss_parameters.py` 或任何求解器；未检查与 `core_materials.py` 无关的其他模块。

---

## 3. 实测输出表

### 3.1 数据集体量与模式（observation）

| 项目 | 实测 |
|---|---|
| 行数 / 字节 / SHA-256 | 41 行 / 125 341 B / `42c40c8e…d4dc5553`（与 README、测试常量一致） |
| `load_steinmetz_records()` | 41 条，`loaded == raw_rows` 为 `True`，顺序保持 |
| `record_id` 唯一性 | 41 个唯一值，无重复 |
| 键集合形态 | 3 种：Ferroxcube 类 21 行、PC95 类 6 行、N87 类 14 行；全部键并集 42 个 |
| 材料分布 | 3C90:1、3C94:3、3C95:3、3C96:3、3C98:3、3F3:3、3F36:3、3F4:2、N87:14、PC95:6 |
| 验证状态 | `PRIMARY_MANUFACTURER_FILE_READ` 21、`PRIMARY_DATASHEET_READ` 6、`PRIMARY_MANUFACTURER_TOOL_READ` 14；`SECONDARY_VERIFIED` 0 |
| `vendor_material_status` | Standard 6（3C90:1 + 3C94:3 + 3F4:2）、Design in 12（3C95/3C96/3C98/3F36 各 3）、Obsolete 3（3F3 三行） |
| 单位 | Ferroxcube 21 行 `(Hz, T, mW/cm^3)`；PC95/N87 20 行 `(kHz, mT, kW/m^3)` |
| 缺失范围的实际分布 | `b_max_t=null` 的 Ferroxcube 行 19/21（仅 3F4 两行为 0.05）；N87 14 行 `f_min/f_max/b_max` 全 `null`（有 `reference_*`）；PC95 6 行范围齐全 |

### 3.2 `k_SI`、温度与派生字段独立复算（observation）

| 来源组 | 行数 | 独立复算公式 | 最大相对差 | 备注 |
|---|---:|---|---|---|
| Ferroxcube | 21 | `k_SI = Cm*(ct2*T²−ct1*T+ct0)`，`T=temp_c=100` | `k_SI`: `3.991e-12`（row32）；`value_at_temp_c`: `1.110e-15` | 差异来自 JSONL 中 `k_SI` 保留约 12 位有效数字；`temp_c` 全为 100.0；100 °C 因子示例：3C94 row14=1.000003547、3C96 row20/row21=1.000000522/0.999997647、3F36 row31–33=0.993825465/1.00230855/1.008516573、3F3 row45–47=1.000003367/1.000003077/1.000000472，与 README §3 一致（其余行因子=1.0） |
| TDK PC95 | 6 | `k_SI = k*1000^(1+β−α)`（按原单位一般式复算） | `1.796e-16` | 与存储值逐位一致到浮点舍入 |
| TDK N87 | 14 | `k_src=P_vsin/(f_khz^α*B_mT^β)`；`k_SI=k_src*1000^(1+β−α)` | `k_src`: `0`；`k_SI`: `2.981e-15`；参考点 `pv`: `3.106e-16` | 参考点 `pv` 复算等于 `reference_pv_kw_per_m3*1000`；无重复 `(f,b,T,α,β)` |

PC95 6 行在 100 kHz/200 mT 的复算（observation，单位 kW/m³）：

| 记录 | T (°C) | 复算 | 文档 p.4 概览表 | 偏差 |
|---|---:|---:|---:|---:|
| `tdk_pc95_25c` | 25 | 359.735 | 350 | +2.78% |
| `tdk_pc95_60c` | 60 | 277.147 | 300 | −7.62% |
| `tdk_pc95_80c` | 80 | 240.574 | 无该温度值 | — |
| `tdk_pc95_100c` | 100 | 235.994 | 280 | −15.72% |
| `tdk_pc95_120c` | 120 | 277.806 | 330 | −15.82% |
| `tdk_pc95_140c` | 140 | 330.510 | 无该温度值 | — |

与 `docs/research/core_loss_materials_v013.md` §2.2 表列值（359.7/277.1/240.6/236.0/277.8/330.5 及 +2.8/−7.6/−15.7/−15.8%）一致。

Ferroxcube 温度多项式全局性质（observation）：21 个二次式均 `ct2>0`、判别式 `<0`，故对任意实数 T 恒正；全局最小值最小者为 3F4 row30 的 `0.669926`（T≈1.47 °C），其余最小值 ≥0.772574（3C95 row19）。在 `T=1000 °C` 时因子为 34.57（3F4 row30）至 443.72（3C96 row20），仍为正——这解释了为何查询侧不会因非正因子拒绝任何真实行（见 §4.2）。

频段连续性（按半开区间 `[f_min, f_max)` 独立推导，observation）：

| 材料 | 频段 (Hz) | 关系 |
|---|---|---|
| 3C90 | [20 000, 200 001) | 单段，含 200 kHz（200001 开） |
| 3C94 | [20 000, 150 000), [150 000, 400 000), [400 000, 400 001) | 连续；row16 为 1 Hz 单点延伸段 |
| 3C95 | [20 000, 150 000), [150 000, 300 000), [300 000, 400 001) | 连续 |
| 3C96 | [20 000, 100 000), [100 000, 200 000), [200 000, 400 001) | 连续 |
| 3C98 | [25 000, 100 001), [100 000, 300 001), [300 000, 600 000) | **重叠** `[100000,100001)`（row26/27）与 `[300000,300001)`（row27/28） |
| 3F3 | [20 000, 100 000), [100 000, 300 000), [300 000, 500 001) | 连续；三行 `Obsolete` |
| 3F4 | [500 000, 3 000 000), [3 000 000, 3 000 001) | 连续；row30 为 1 Hz 单点延伸段，`b_max=0.05` |
| 3F36 | [100 000, 499 999), [500 000, 799 999), [800 000, 1 200 000) | **缺口** `[499999, 500000)` 与 `[799999, 800000)`（各 1 Hz，见 §4.3） |

### 3.3 `find_steinmetz_records` 真实数据查询（observation）

| 查询 | 实际返回 | 与 README/文档一致性 |
|---|---|---|
| 无条件 | `matched=41, excluded=0`，每条带来源相关 caveat 警告 | 一致（无默认材料过滤） |
| `PC95, T=100, f=100k, b=0.1` | `tdk_pc95_100c`；basis 全 `in_declared_range/discrete_exact`；1 条 PC95 reference-fit 警告 | 一致 |
| `PC95, T=140, f=300k, b=0.2`；`T=25, f=100k, b=0.05` | `tdk_pc95_140c`；`tdk_pc95_25c`（闭区间端点均含） | 一致 |
| `PC95, T=90`；`PC95, T=100, f=100k, b=0.049` | `matched=0, excluded=41` | 一致（不插值、不把 50 mT 以下当覆盖） |
| `3C95, f=100k, b=0.1` | `matched=0`；row17 排除原因 `b_max_t is not declared ... missing bound is not treated as coverage` | 一致 |
| `3C95, T=80`（仅温度） | 3 行全中；basis `temperature_polynomial`；警告含 "no temperature validity range is declared" | 一致 |
| `3F4, T=100, f=1e6, b=0.04`；`f=3e6, b=0.04` | `ferroxcube_3f4_row29`；`ferroxcube_3f4_row30` | 一致 |
| `N87, T=100, f=100k, b=0.1` | `tdk_n87_mdt_ftemp_f100k_b100m_t100c`；basis `reference_point_exact/reference_point_exact/discrete_exact`；2 条警告（reference-only + 派生 k） | 一致 |
| `N87, T=100, f=150k, b=0.1`；`N87, T=45, f=100k, b=0.1` | `matched=0`；45 °C 排除原因含 "interpolation" | 一致 |
| `3C98, f=100k, T=100`；`f=300k, T=100` | 分别返回 `[row26,row27]`、`[row27,row28]`；`matched=2`；警告文本**无** "overlap"/"ambiguous" | 重叠被暴露为 2 条匹配，但无专门 overlap caveat（§4.1） |
| `3C98, f=100001`；`f=300001` | 仅 `row27`；仅 `row28` | 一致 |
| `3F36, f=499999.5`；`f=799999.5`（T=100） | `matched=0` | 半开区间与印刷 499999/799999 的后果（§4.3） |
| `3C95, T=1000` | 3 行全中（`temperature_polynomial`） | 与"任意 T 匹配多项式"语义一致，但见 §4.2 |
| `3C99` | `matched=0, excluded=41`（逐条 material 不匹配） | 一致 |

### 3.4 `steinmetz_loss_density` 行为矩阵（observation，真实数据集）

单位均为 W/m³；`allow` 简写 `allow_extrapolation`；`extrap` 为返回的 `extrapolation` 标志。

| # | 调用（material, f, b, T） / 选项 | 实际结果 | 预期/文档一致性 |
|---:|---|---|---|
| 1 | `PC95, 100k, 0.1, 100` | OK `tdk_pc95_100c`；`pv=37235.51206544377`；`extrap=False`；`k_source=vendor_reported_k_converted_to_SI`；1 条 PC95 警告 | 一致 |
| 2 | `PC95, 300k, 0.2, 140` | OK `tdk_pc95_140c`；`pv=2656342.332601511`；`extrap=False` | 一致（闭区间上界） |
| 3 | `PC95, 100k, 0.05, 25` | OK `tdk_pc95_25c`；`pv=14170.224060921397`；`extrap=False` | 一致（闭区间下界） |
| 4 | `PC95, 100k, 0.1, 90` | `ValueError`："stored discrete temperatures are [25, 60, 80, 100, 120, 140] C and no temperature interpolation rule is declared…" | 一致（不插值） |
| 5 | #4 + `allow=True`（无 `record_id`） | `ValueError`：同上 + "allow_extrapolation=True without record_id does not choose among records" | 一致 |
| 6 | #4 + `record_id=tdk_pc95_100c, allow=True` | OK `tdk_pc95_100c`；`pv=37235.51206544377`（与 100 °C 行相同，未插值）；`extrap=True`；原因：temp 90 ≠ 100 | 一致 |
| 7 | `PC95, 50k, 0.1, 100` | `ValueError`（`frequency_hz=50000 is outside declared frequency range [100000, 300000] Hz`） | 一致 |
| 8 | #7 + `allow=True` | OK `tdk_pc95_100c`；`pv=9956.283373877819`；`extrap=True`；1 条 frequency 原因 | 一致 |
| 9 | `PC95, 100k, 0.25, 100, allow=True` | OK `tdk_pc95_100c`；`pv=427631.32793217176`；`extrap=True`；原因 `exceeds declared b_max_t=0.2 T` | 一致 |
| 10 | `PC95, 100k, 0.02, 100`；`b=0.0` | 均 `ValueError`："below the declared calculation range minimum 0.05 T" | 一致 |
| 11 | `PC95, 100k, 0.0, 100, allow=True` | OK；`pv=0.0`；`extrap=True`；原因 b 低于 0.05 T | 一致（先域判定再算 0） |
| 12 | `3F4, 1e6, 0.04, 100` | OK `ferroxcube_3f4_row29`；`pv=105902.01761737857`；`extrap=False`；`k_source=vendor_temperature_polynomial`；1 条 toroid 警告 | 一致 |
| 13 | `3F4, 3e6, 0.05, 100`；`3F4, 3000000.5, 0.05, 100` | 均 OK `ferroxcube_3f4_row30`；`pv=194168.46329034492` / `194168.46432590994`；`extrap=False` | 数值在印刷 `[3000000,3000001)` 内；但无单点延伸段警告（§4.4） |
| 14 | `3F4, 3000001, 0.05, 100`；`3F4, 1e6, 0.06, 100` | 均 `ValueError`（越界/超 `b_max_t=0.05`） | 一致 |
| 15 | `3F4, 1e6, 0.06, 100, allow=True` | OK `row29`；`pv=385335.06403643166`；`extrap=True`；原因 `exceeds declared b_max_t=0.05 T` | 一致 |
| 16 | `3F4, 1e6, 0.04, 120` | OK `row29`；`pv=126870.61710561955`；`k_si=2314536000.0000005`；`extrap=False`；警告含 "recomputed at temperature_c=120 … no temperature validity range" | 与多项式语义一致；`extrap=False` 见 §4.2 |
| 17 | `3F4, 1e6, 0.04, 1000`（及 T=-100、-41、201、500） | 均 OK 且 `extrap=False`；1000 °C：`pv=9017556.800119786`，`k_si=1.645098e11`，3 条警告（recomputed + toroid + >1e6 不可靠）；-100 °C：`pv=338886.45637561136` | 无查询侧温度范围；仅警告（§4.2） |
| 18 | `3F4, 1e6, 0.0, 100` | OK；`pv=0.0`；`extrap=False`（低界 0 为代码默认，见 §4.5） | 与实现一致，透明性小问题 |
| 19 | `3C95, 100k, 0.1, 100` | `ValueError`（b 未声明；列出 row17/18/19） | 一致 |
| 20 | #19 + `allow=True` | OK `ferroxcube_3c95_row17`；`pv=56178.84253086288`；`extrap=True`；唯一原因 `b_max_t is not declared…`；警告 2 条（extrapolation + toroid） | 一致；与测试断言值逐位一致 |
| 21 | `3C95, 100k, 0.1, 80, allow=True` | OK `row17`；`k_si=91.48570766145646`；`pv=55763.914389785314`；`extrap=True`；警告 3 条（含 recomputed at 80） | 一致（温度用多项式重算） |
| 22 | `3C95, 149999.5 / 150k / 300k / 400000.5, 0.1, 100, allow=True` | row17（`85819.630…`）/ row18（`83678.704…`）/ row19（`413463.242…`）/ row19（`746770.451…`） | 半开区段选择一致 |
| 23 | `3C95, 400001, 0.1, 100, allow=True` | `ValueError: extrapolation is ambiguous … 3 equally compatible records (row17,row18,row19)` | 一致（不自动选） |
| 24 | `3C98, 100k, 0.1, 100`（`allow=False`） | `ValueError`：row26/row27 均因 b 未声明被排除，row28 另因频率越界 | 拒绝一致，但错误未提"重叠" |
| 25 | #24 + `allow=True`（无 `record_id`） | `ValueError: extrapolation is ambiguous … 2 equally compatible records (row26,row27)` | 一致（歧义拒绝） |
| 26 | `3C98, 100k, row26/row27 + allow=True` | OK；`pv=35313.438615568826`（row26）/ `41425.95085871503`（row27）；警告仅 extrapolation(b) + toroid，**无 overlap** | 数值一致；缺重叠警告（§4.1） |
| 27 | `3C98, 250k, 0.1, 100, allow=True` | 唯一 `row27`；`pv=225663.59457736107`；`extrap=True` | 一致 |
| 28 | `3C90, 100k, 0.2, 100, allow=True` | OK `row7`；`pv=763804.9461517684`；`extrap=True`；警告 3 条：extrapolation(b)、3C90-datasheet（764 vs 450、114 vs <=80、not validated design data）、toroid | 一致，与 README 764 kW/m³ 一致 |
| 29 | `3C90, 100k, 0.1, 100, allow=True`；`0.3, 100, allow=True`；`25k, 0.2, 100, allow=True` | `pv=113540.28455474414`（113.54 kW/m³）；`2329342.9190207347`（2.33 MW/m³，多出 >1e6 不可靠警告）；`100.919 kW/m³` | 与 README 114/100.9 kW/m³ 及 >1000 mW/cm³ 警告一致 |
| 30 | `3F3, 200k, 0.1, 100, allow=True` | OK `ferroxcube_3f3_row46`；`pv=243612.79662155412`；`extrap=True`；警告 3 条含 `Vendor workbook marks this material's status as 'Obsolete'` | 一致；另 400k/0.05 → row47 `150576.003…`（150.6 kW/m³），100k/0.1 → row46 `85.535 kW/m³`，与 README 一致 |
| 31 | `3F36, 1e6, 0.1, 100, allow=True` | OK `row33`；`pv=3305608.6830418375`；`extrap=True`；警告 4 条含 `beta (2.49772) < alpha (2.61053): classical Steinmetz only; this record cannot be converted to iGSE k_i.` 与 >1e6 不可靠 | 一致；`steinmetz_k_to_igse_ki` 按 core_loss.py L185 抛 `ValueError`（测试亦断言） |
| 32 | `3F36, 499999 / 499999.5 / 799999 / 799999.5, 0.1, 100, allow=True` | 全部 `ValueError: extrapolation is ambiguous … 3 equally compatible records (row31,row32,row33)` | 缺口导致 3 路歧义（§4.3）；`799998.999` → row32 `1951896.967…`；`800000` → row33 `1846141.327…`；`500000` → row32 `695639.288…` |
| 33 | `N87, 100k, 0.1, 100` | OK `tdk_n87_mdt_ftemp_f100k_b100m_t100c`；`pv=50700.00000000001`；`extrap=False`；`k_source=derived_from_vendor_tool_output`；1 条派生警告 | 一致（50.7 kW/m³） |
| 34 | `N87, 200k, 0.1, 100`；`N87, 50k, 0.1, 100` | `f200k`：`pv=175000.00000000003`；`f50k`：`pv=17480.000000000004`；均 `extrap=False`；派生警告 1 条 | 一致（README 175 / 17.48 kW/m³） |
| 35 | `N87, 150k, 0.1, 100`；+`allow=True` | 前者 `ValueError`；后者 `ValueError: extrapolation is ambiguous … 6 equally compatible records (t100c + 5 个 ffreq)` | 一致（不自动选） |
| 36 | `N87, 150k, 0.1, 100, record_id=f200k, allow=True` | OK `f200k`；`pv=103098.11485922974`；`extrap=True`；原因 `150000 does not equal reference_f_hz=200000 …` | 一致 |
| 37 | `N87, 100k, 0.15, 100, allow=True` | OK `t100c`；`pv=156040.94945937957`；`extrap=True`；原因 b 0.15 ≠ reference 0.1 | 一致（测试同点） |
| 38 | `N87, 100k, 0.2, 100, allow=True` | OK `t100c`（β=2.7726）；`pv=346452.52055218496`（346.45 kW/m³）；`extrap=True` | 非静默外推，但比 MDT 200 mT 表值 392.92 kW/m³ 低 11.83%（§4.6） |
| 39 | `N87, 100k, 0.1, 45`；+`allow=True`；+`record_id=t40c, allow=True` | 前两者 `ValueError`（离散温度 [40…120]，不插值/不选行）；显式 t40c → OK `pv=108960.00000000001`；`extrap=True` | 一致 |
| 40 | `N87, 100k, 0.1, 100, record_id=tdk_pc95_100c`；`manufacturer="TDK Corporation"` | `ValueError: record_id ... belongs to material 'PC95'`；`ValueError: no Steinmetz records found for material 'N87' and manufacturer 'TDK Corporation'; ... no default material is selected` | 一致 |
| 41 | `PC95, 100k, 0.1, 100, record_id=tdk_pc95_120c`；+`allow=True` | 前者 `ValueError`（temp 100 ≠ 120）；后者 OK `pv=43229.166270294896`；`extrap=True` | 一致 |
| 42 | 缺 `material` 关键字；`material=None/''/'   '/3C99`；`T/f/b=None`；`f=0`；`b=-0.01`；`T=nan`；`T=True`；`allow=1`；`record_id=no_such`；`manufacturer=Ferroxcube`（对 PC95） | 缺位置参数 → `TypeError`；其余全部 `ValueError`，消息明确 | 一致（无默认材料/无默认温度） |

### 3.5 警告与 `k_source` 核对（observation）

| 检查项 | 实测 |
|---|---|
| 3C90 差异 | `ferroxcube_3c90_row7` 的 `find`/计算均带且仅带 1 条 3C90-datasheet 警告（含 764、450、约 114、<=80、"not validated design data"）；`k_source=vendor_temperature_polynomial` |
| 3F3 Obsolete | 3 行 `vendor_material_status='Obsolete'`；`find` 与 `3F3 200k` 计算结果均含 `Vendor workbook marks this material's status as 'Obsolete'.`；无升级为拒绝，符合 README |
| 3F36 β<α | 唯一行 row33（α=2.61053, β=2.49772）；`find` 与计算均警告；`steinmetz_k_to_igse_ki` 拒绝（`beta must be >= alpha for iGSE`）；其余 40 行 β≥α |
| 3C98 重叠 | `find(3C98@100k)` 返回 2 条，但 JSON 中无 "overlap"/"ambiguous"；`steinmetz_loss_density(..., record_id=row26/row27, allow=True)` 警告只有 `extrapolation: b_max_t…` 与 toroid，**无 overlap 提示** |
| 单点延伸段 | `3C94 row16`、`3F4 row30` 的 `find`/计算结果均无 "single-point/extension" 字样；`3F4 3e6/0.5 Hz` 仍 `extrap=False` |
| N87 派生 k | 14 行 `k_value_as_reported=null`；`find` 每条 match 与每次计算均有 1 条 "k is not printed by the vendor: k_SI is derived from the TDK MDT printed P_vsin…"；`k_source=derived_from_vendor_tool_output` |
| PC95 参考拟合 | 6 行 `find`/计算均带 1 条 PC95 警告（含 "-16%"、"236 vs 280"、"T20X5X10"、"reference estimate only"）；`k_source=vendor_reported_k_converted_to_SI` |
| `vendor_reported_k_SI` 分支 | 真实 41 行中无记录命中（仅合成夹具 `SYN-A` 覆盖）；对真实数据无影响，分类诚实 |
| >1e6 W/m³ 不可靠警告 | 仅当 Ferroxcube `notes` 同时含 "1000 mW/cm^3" 与 "not reliable" 且 `pv>1e6` 时追加；实测 3C90 0.3 T（2.33e6）、3F36 row33 1 MHz/0.1 T（3.31e6）、3F4 1000 °C（9.02e6）、3C94 row16 400000.5 Hz/0.1 T（1.37e6）均触发；3F3 row46 200 kHz/0.1 T 为 2.44e5 W/m³（低于阈值不触发）、3C90 0.2 T 为 7.64e5（低于阈值不触发）；PC95/N87 不触发（其 notes 不含上述措辞） |

### 3.6 独立复算示例（`core_loss.volumetric_loss_steinmetz`，observation）

对 §3.4 中 35 个成功结果全部复算：`indep_equal=True`、`indep_rel=0.0`（35/35）。代表性样例如下（`pv_raw_rel` 指用原始 JSONL 字段独立重算 `k_SI` 再算 `pv` 与返回值的相对差）：

| 示例 | 记录 | `k_si` 来源 | 返回 `pv_w_m3` | `indep_equal` | `k_rel` | `pv_raw_rel` |
|---|---|---|---|---:|---|---:|---:|
| PC95 100k/0.1/100 °C | `tdk_pc95_100c` | 印刷 k 换算 | `37235.51206544377` | True | `0` | `0` |
| PC95 300k/0.2/140 °C（上界） | `tdk_pc95_140c` | 印刷 k 换算 | `2656342.332601511` | True | `1.12e-16` | `1.75e-16` |
| PC95 100k/0.05/25 °C（下界） | `tdk_pc95_25c` | 印刷 k 换算 | `14170.224060921397` | True | `0` | `0` |
| 3F4 1 MHz/0.04 T/100 °C | `ferroxcube_3f4_row29` | 多项式 T=100 | `105902.01761737857` | True | `0` | `0` |
| 3F4 3 MHz/0.05 T/100 °C | `ferroxcube_3f4_row30` | 多项式 T=100 | `194168.46329034492` | True | `0` | `0` |
| 3C95 100k/0.1 T/100 °C（allow） | `ferroxcube_3c95_row17` | 多项式 T=100 | `56178.84253086288` | True | `0` | `0` |
| 3C95 100k/0.1 T/80 °C（allow，重算 k） | `ferroxcube_3c95_row17` | 多项式 T=80（k=91.4857076615） | `55763.914389785314` | True | `0` | `0` |
| 3C90 100k/0.2 T/100 °C（allow） | `ferroxcube_3c90_row7` | 多项式 T=100 | `763804.9461517684` | True | `0` | `0` |
| 3F3 200k/0.1 T/100 °C（allow） | `ferroxcube_3f3_row46` | 多项式 T=100 | `243612.79662155412` | True | `0` | `0` |
| 3F36 1 MHz/0.1 T/100 °C（allow） | `ferroxcube_3f36_row33` | 多项式 T=100 | `3305608.6830418375` | True | `0` | `0` |
| N87 100k/0.1 T/100 °C（参考点） | `tdk_n87_mdt_ftemp_f100k_b100m_t100c` | 派生 k（k_src=3.029758128657952e-08） | `50700.00000000001` | True | `1.81e-16` | `1.44e-16` |
| N87 200k/0.1 T/100 °C（参考点） | `tdk_n87_mdt_ffreq_b100m_t100c_f200k` | 派生 k | `175000.00000000003` | True | `1.63e-16` | `1.66e-16` |
| N87 50k/0.1 T/100 °C（参考点） | `tdk_n87_mdt_ffreq_b100m_t100c_f50k` | 派生 k | `17480.000000000004` | True | `0` | `0` |

- 关键数值与文档对照：N87 100 kHz/0.1 T/100 °C `50700.00000000001`（相对差 `1.44e-16` 对 50700）、200 kHz `175000.00000000003`、50 kHz `17480.000000000004`；3C90 100 kHz/0.2 T `763804.9461517684`；3C95 100 kHz/0.1 T `56178.84253086288`（与测试断言 `delta=1e-6` 一致）。
- 单位与显示：全部成功结果的 `units` 均为 `pv_w_m3="W/m^3"`、`frequency_hz="Hz"`、`b_pk_t="T (peak, sinusoidal)"`、`temperature_c="degC"`、`k_SI="W/m^3 / (Hz^alpha * T^beta)"`；`conditions.record_frequency_range_hz.rule` 对 Ferroxcube 为 `"[f_min, f_max)"`、对 PC95 为 `"[f_min, f_max]"`；PC95 `record_b_range_t={"min":0.05,"max":0.2}`、3F4 `{"min":0.0,"max":0.05}`。

### 3.7 测试运行（observation）

| 命令（`PYTHONPATH=src`、`python -B`） | 结果 |
|---|---|
| `python -B -m unittest tests.test_core_materials -v` | `Ran 36 tests in 2.492s` / `OK`（36 条 `... ok`，0 fail/error/skip） |
| `python -B -m unittest tests.test_core_loss_dataset -v` | `Ran 8 tests in 0.155s` / `OK` |

---

## 4. 发现的问题与风险

> 总述：**未发现会导致错误损耗数值、错误单位换算、把缺失边界当覆盖或静默自动选行的缺陷。** 以下 §4.1–§4.6 为 1 项文档不一致、2 项边界/数据缺口与 3 项透明性/建模风险提示（§4.7 为设计说明，非缺陷）；均不推翻 §1 的 VERIFIED 结论。

### 4.1 问题 1（文档/警告不一致，轻度）：3C98 重叠没有显式 warning

- **观察**：`AGENTS.md` §4 写 "N87 derived k / 3C90 discrepancy / 3C98 overlap are explicit warnings"。实际 `_record_caveat_warnings()`（`core_materials.py` L737–788）只包含 N87 派生、3C90 差异、Ferroxcube toroid、3F3 Obsolete、PC95 reference-fit 与 β<α，共 6 类，**没有 3C98 重叠警告**。
- **实测**：`find_steinmetz_records(material="3C98", frequency_hz=100e3, temperature_c=100)` 返回 `[row26,row27]`，整个 JSON 无 `overlap`/`ambiguous`；`steinmetz_loss_density("3C98", 100e3, 0.1, 100, record_id="ferroxcube_3c98_row26", allow_extrapolation=True)` 的 warnings 仅 `extrapolation: b_max_t…` 与 toroid 两条。重叠只通过 `matched=2` 或"不传 `record_id` 时 `allow=True` 报 `extrapolation is ambiguous`"间接暴露；不传 `record_id` 且 `allow=False` 时的错误只列出 b 未声明原因，不提"存在重叠频段"。
- **影响**：默认计算 API 不会静默算错（会拒绝）；但用 `find` 取首条或显式 `record_id` 的调用方看不到"该频率处于两条记录重叠区"的提醒，且与 AGENTS.md 措辞不符。
- **建议**（后续另行变更，不在本次）：在 `_record_caveat_warnings` 或匹配逻辑中，当查询频率落入同材料其他记录的重叠区时追加 warning（如 "frequency lies in the overlap of row26 and row27"）；同步修正 AGENTS.md 措辞或补充实现；增加测试。

### 4.2 风险 1（边界语义，中）：Ferroxcube 多项式温度无查询侧范围，极端温度 `extrapolation=False`

- **观察**：`_validate_record` 把记录字段 `temp_c` 限制在 `[-40, 200]`（L375），但 `steinmetz_loss_density` 对查询 `temperature_c` 只要求有限数值（`_required_number`，无范围）；`_assess_temperature` 对含 `temperature_factor` 的行恒返回 `covered=True`（`status="temperature_polynomial"`）。因此只要多项式因子为正（真实 21 行对全部实数 T 恒正，最小值 ≥0.6699）且 f/b 在声明范围内，`extrapolation` 就为 `False`。
- **实测**：`steinmetz_loss_density("3F4", 1e6, 0.04, 1000)` → OK，`pv=9017556.800119786`，`k_si=1.645098e11`，**`extrapolation=False`**，3 条 warnings（其中一条明说 "k_SI recomputed at temperature_c=1000 … no temperature validity range"）；T=-100 °C、-41 °C、201 °C、500 °C 同样 `extrapolation=False`；`find_steinmetz_records(material="3C95", temperature_c=1000.0)` 返回 3 条匹配。README §4 记录工作簿 `Plots` 表只列 20–120 °C，研究文档明确该多项式无声明适用温度范围。
- **影响**：模块文档确实声明"温度无声明范围、用 warning 提示"，所以这是已文档化的语义而非算错；但下游若只看 `extrapolation` 布尔值、不看 `warnings`，会把远超居里温度/物理合理范围的温度当成在域内。同时查询温度没有被记录 `temp_c` 同样的 `[-40,200]` 校验，校验不对称。
- **建议**：下游接入层单独做温度合理性门限（至少与记录校验一致的 `[-40,200]`，研究用途建议默认限定工作簿 20–120 °C 或明确要求调用方确认）；或后续在 API 中对超出建议范围的查询温度置 `extrapolation=True`/增加独立 `temperature_in_advisory_range` 字段。

### 4.3 问题 2（数据边界，轻度）：3F36 印刷半开频段有两个 1 Hz 缺口，未文档化/未测试

- **观察**：数据集 3F36 的 `f_max_hz` 为 499999 与 799999，配合模块的半开规则 `f_min <= f < f_max`，得到 `[100000,499999)`、`[500000,799999)`、`[800000,1200000)`，在 `[499999,500000)` 与 `[799999,800000)` 各留下 1 Hz 无记录覆盖区。
- **实测**：`find_steinmetz_records(material="3F36", temperature_c=100, frequency_hz=499999.5 / 799999.5)` 均 `matched=0`；`steinmetz_loss_density("3F36", 499999.0 / 499999.5 / 799999.0 / 799999.5, 0.1, 100, allow_extrapolation=True)` 均报 `extrapolation is ambiguous … 3 equally compatible records (row31,row32,row33)`；而 `799998.999` → row32、`800000` → row33 正常。行为是**保守拒绝**而非静默覆盖，数值安全。
- **影响**：这是对工作簿印刷边界（`freq < Freq max`）的忠实实现，不是换算错误；但 README §1.1/§4 只提到单点延伸段与 3C98 重叠，没有提 3F36 缺口，用户恰在 499999 Hz 等边界会意外收到"无记录"或三路歧义。
- **建议**：在 README/数据说明中补充 3F36 两个 1 Hz 缺口；后续可考虑对落在已知频段缺口的查询给出明确的 caveat 警告；加入测试固定行为。

### 4.4 风险 2（透明性，轻度）：单点延伸段（3C94 row16、3F4 row30）无专门警告

- **观察**：`[400000,400001)`（3C94 row16）与 `[3000000,3000001)`（3F4 row30）被当作普通半开频段，`_record_caveat_warnings` 不识别 `f_max - f_min == 1`。实测 `steinmetz_loss_density("3F4", 3000000.5, 0.05, 100)` → `row30`，`extrapolation=False`，仅 toroid 通用警告；`3C94 400000 / 400000.5 allow=True` → `row16`，`extrapolation=True` 只因 b 未声明，仍无"单点段"字样。
- **影响**：3F4 row30 的 1 Hz 段在数值上把 `3000000.5 Hz` 视为域内（工作簿公式确实对 3000000 ≤ f < 3000001 成立，且 f^0.032 对 0.5 Hz 的差异可忽略），不构成数值错误；但 README 提醒"单点延伸段不要当宽频段外推"，API 层面缺少对应提示。
- **建议**：后续为 `f_max - f_min == 1` 的行追加 caveat 警告（"single-point/extension segment: only the stated frequency is intended"）。

### 4.5 透明性小问题：`record_b_range_t.min = 0.0` 是代码默认而非记录声明

- **观察**：3F4 两行只声明 `b_max_t=0.05`（无 `calculation_range_b_t`）；`_b_range()` 在 `calc is None` 时令 `low=0.0`，结果 `conditions["record_b_range_t"]={"min":0.0,"max":0.05}`，`domain_assessment.b_pk_t.detail` 写成 `"declared flux-density range [0, 0.05] T (b_max_t=0.05 T)"`。对比 PC95 的 `[0.05, 0.2]` 来自显式 `calculation_range_b_t`。
- **影响**：字段名与 "declared" 措辞把推断下界 0.0 呈现为记录声明；对 `b=0`，3F4 返回 `pv=0.0, extrapolation=False`。无安全后果（0 T 损耗为 0 物理正确），仅是透明性/命名细节。
- **建议**：后续把该字段改名为 "effective_b_range_t" 或单独标出下界来源（"min_inferred_from_b_max_only": true）。

### 4.6 建模风险提示：N87 在 b=0.2 T 使用 `allow_extrapolation=True` 自动选 0.1 T 的局部行

- **观察**：`steinmetz_loss_density("N87", 100e3, 0.2, 100, allow_extrapolation=True)` 无 `record_id` 时，6 个 100 kHz/100 °C 相关行中仅 `t100c`（`reference_f_hz=100 kHz`，β=2.7726）频率无违反，被唯一选中（b 违反不算并列），返回 `pv=346452.52055218496 W/m³`（346.45 kW/m³），`extrapolation=True` 并带派生警告。README/研究文档记录 MDT 在 100 kHz/200 mT/100 °C 的 `pl_flux_density` 表值为 392.92 kW/m³（对应另一局部指数 β=1.5184，未纳入数据集），差 −11.83%。
- **影响**：不是静默结果（`extrapolation=True`、原因写明 b 0.2 ≠ reference 0.1、带派生 k 警告），但自动"最少违反"选行会让调用方看到一个由 0.1 T 局部系数外推到 0.2 T 的数，容易被误当成 MDT 的 200 mT 值。测试只覆盖了 0.15 T（`test_n87_off_reference_requires_extrapolation_and_explicit_record_id`），未覆盖 0.2 T。
- **建议**：接入 N87 时只允许精确参考点（`extrapolation=False`），拒绝或显式要求 `record_id` 才能离开参考点；若需 200 mT 工况，应在后续数据版本补采 MDT `pl_flux_density` 对应行并记录来源，而不是用 0.1 T 局部 β 外推。

### 4.7 设计说明（非缺陷）：19/41 行因 `b_max_t=null` 永远需要 `allow_extrapolation=True`

- 3F4 之外的 19 条 Ferroxcube 行（3C90/3C94/3C95/3C96/3C98/3F3/3F36）`b_max_t=null`。由于 `steinmetz_loss_density` 必须传入 `b_pk_t`，这些行在任意查询下都会把 `b_pk_t` 判为 `undeclared`，因此**任何成功计算都必然是 `extrapolation=True`**（即使频率在频段内、温度用多项式重算）。实测 3C95 100k/0.1/100 allow → 唯一外推原因正是 `b_max_t is not declared`，值 `56178.84253086288` 与文档一致。这符合"缺失边界不当覆盖"的既定原则，但下游不要把 `extrapolation=True` 简单等同于"频率越界"；应读取 `extrapolation_reasons` 与 `domain_assessment`。

### 4.8 明确检查通过、未发现问题的项

- 41 行全部被严格加载且字段无损；`k_SI` 与原始字段/换算公式一致（最大相对差 `3.99e-12`，来自 Ferroxcube 存储值约 12 位有效数字的四舍五入）；无 NaN/Infinity、无重复 `record_id`。
- 3C90 差异警告、3F3 Obsolete 警告、3F36 β<α 警告、PC95 reference-fit 警告、N87 派生 k 警告均真实存在于 `find` 与计算结果中，内容与数据/文档一致。
- 未把缺失范围当覆盖：b 未声明、N87 非参考点、PC95 离散温度之间、PC95 50 mT 以下、3C95 400001 Hz、3C98 重叠区、3F36 缺口区在无显式覆盖时全部拒绝或报歧义。
- 无默认材料/默认温度：缺 `material` 抛 `TypeError`；空/未知材料、`None` 温度、`None` 频率/磁密均抛 `ValueError`。
- 单位与显示单位正确：`k_value_as_reported` 从不直接当 SI `k` 使用；Ferroxcube 计算时按请求温度重算 `k_SI`；N87 计算时使用由 `P_vsin` 推导的 `k_SI`；返回值单位字典明确标注 SI 与峰值正弦约定。

---

## 5. 测试覆盖缺口（只报告，不改测试）

现有 `tests/test_core_materials.py` 共 36 项测试，覆盖加载严格性、真实数据 schema/来源、PC95 全温度/边界、Ferroxcube 半开频段与多项式重算、3C98 歧义、3F4 全边界、N87 参考点/派生警告、3C90/3F3/3F36 警告、显式 `record_id` 与非法参数。以下边界**未被现有测试固定**（均经本轮实测确认行为，但测试套件若未来回归不会发现变化）：

| 缺口 | 现有覆盖 | 建议新增（后续任务） |
|---|---|---|
| 查询温度为极端值（如 1000 °C、-41 °C、201 °C）的多项式行行为；`extrapolation` 仍为 `False` | 无；记录 `temp_c` 的 `[-40,200]` 范围有测 | 明确期望（拒绝或标 extrapolation）后加测试 |
| 查询温度 NaN/Inf/bool 已有覆盖，但**查询温度无范围校验**的不对称性无测试 | 记录 `temp_c` 越界有测（250/-50） | 若加查询温度范围则测试；否则文档化 |
| 3F36 频段缺口 `[499999,500000)`、`[799999,800000)`；`499999/499999.5/799999/799999.5` 的 0 匹配与三路歧义 | 无；仅测 3C95 400001 三路歧义 | `find` 与 `steinmetz_loss_density`（`allow=True` 歧义 + 显式 `record_id`）各加一例 |
| 3C94 row16 单点延伸段（400000、400000.5、400001）的计算行为 | 仅在 `find` 测 `f=400e3`；无 3C94 计算测试 | 补 3C94 边界/单点计算测试 |
| 3F4 row30 的 1 Hz 段上界内点 `3000000.5`（`extrapolation=False`）与单点警告缺失 | 仅测 `3e6` 计算与 `3000001` find 拒绝 | 固定 3000000.5 行为或加警告后测试 |
| 3C98 重叠区的 warning 文本（`find` 的 `match_details`、显式 `record_id` 计算返回） | 仅测歧义异常与两行数值 | 若补 overlap 警告则加断言；否则修正 AGENTS 文档 |
| 多项式的查询期非正/非有限因子拒绝路径（`_resolve_k_si` L814–824） | 无；真实数据所有二次式恒正，无法触发 | 合成记录（如 `ct0` 为负）覆盖零/负因子抛 `ValueError` |
| 3F4/PC95 `b_pk_t=0.0` 的计算行为（3F4 域内 `pv=0.0/extrap=False`；PC95 拒绝后再 allow） | `find` 测了 3F4 `b=0.0` 匹配；计算只测 3F4 `0.04/0.06`、PC95 `0.02/0.25` | 各加一例计算断言 |
| N87 `b=0.2 T`（0.1 T 局部 β 外推得 346.45 kW/m³） | 只测 0.15 T 外推 | 若决定禁止 N87 自动外推则改测试；否则至少固定该行为/警告 |
| `steinmetz_loss_density` 厂家过滤后池为空（如 N87 + `manufacturer="TDK Corporation"`） | `find` 测过无匹配；`record_id` 厂家不符有测；材料-厂家组合空池未测 | 加一条 `ValueError` 断言 |
| 3F4 `1000 mW/cm³` 不可靠警告的 `pv>1e6` 阈值附近（3C90 0.2 T 不触发 / 0.3 T 触发） | 3F36 row33 断言触发；无 3C90 0.3 T 或阈值以下对照 | 补阈值两侧各一例 |
| `verify_status` 过滤与内联 `records=` 同时使用 | 内联 `records` 与文件 `verify_status` 分开测 | 补一条内联+过滤断言 |
| 缺 `k_SI` 的合成记录用显式 `record_id` 选择时的报错路径 | 只测材料选择路径 `SYN-B` | 补 `record_id="syn_missing_k"` 断言 |
| 3C90 README 的 114/100.9 kW/m³ 对照点 | 计算测试只断言 764 kW/m³ | 可在 `core_materials` 测试补充 0.1 T/25 kHz 对照 |
| `retrieved_at` 仅接受 `YYYY-MM-DD` 的格式边界（如 ISO 周日期 `2026-W01-1` 长度 10 且 `date.fromisoformat` 在 3.13 可解析） | 只测 `28-12-2026` 与 `2026-13-40` | 若需严格格式，应加正则并测试；当前真实数据不受影响 |

说明：现有测试已经断言了 3C90/3F3/3F36 警告、3C98 两行返回与歧义异常、3C95 半开边界、PC95 闭区间与无插值、N87 全部 14 个参考点及派生 `k` 警告、以及真实数据集 SHA-256/大小只读约束；上表主要是**极端值、缺口与透明性路径**的补充。

---

## 6. 对后续接入与模型验证的建议

1. **接入层保留显式 `material + temperature`，不要包装默认值**：`core_materials.py` 的无默认语义正确；上层若提供工程默认材料或默认温度，应在独立配置/调用层显式声明并记录 provenance，不要绕过 `extrapolation`/`warnings` 检查。
2. **把 `extrapolation` 与 `extrapolation_reasons` 分开消费**：`extrapolation=True` 不等于"频率越界"——19 条 Ferroxcube 行仅因 `b_max_t=null` 就恒为 `True`。接入层应检查 `domain_assessment` 各维度状态与 `extrapolation_reasons`，并单独记录 "频率/磁密/温度" 三态。
3. **温度单独设门限**：Ferroxcube 多项式行对任意查询温度都返回 `extrapolation=False`（仅 warning）。接入层应至少限制在与记录校验一致的 `[-40,200] °C`，研究默认建议收紧到工作簿 `Plots` 20–120 °C 或目标磁芯实测温升范围；对 PC95/N87 仅接受离散温度，不自行插值。
4. **重叠与缺口显式化**：3C98 重叠频段（精确为 `[100000,100001)` 与 `[300000,300001)`）以及 3F36 的 1 Hz 缺口需在接入层面对用户提示；当 `find` 返回多条匹配时必须显式选择 `record_id` 并把选择理由写入结果元数据，不得取首条。建议后续为 3C98 重叠、单点延伸段、3F36 缺口补 warning（需另开变更并更新测试）。
5. **N87 只作精确参考点使用**：只调用 `extrapolation=False` 的参考点结果；不要在 200 mT 等非参考点用 0.1 T 局部 β 外推并与 MDT 200 mT 表值混用。若项目需要 100 kHz/200 mT 附近的 N87 局部系数，应在后续数据版本补采 `pl_flux_density` 行（保持来源/哈希/日期）。
6. **3C90 继续作为"仅警示/复核前禁用"处理**：模块已给出 764 vs 450 的差异警告，但不会拒绝计算；接入层在工程计算路径中应将 `ferroxcube_3c90_row7` 默认为 blocked / review-required，直到找到与工作簿匹配的旧版规格书或厂商确认。
7. **把本模块输出严格定位为 L0 参考估计**：所有 `pv_w_m3` 只对应正弦、无直流偏置、典型 toroid/测试磁芯条件；不得直接进入热设计、效率保证、绝缘/磁芯尺寸最终定案或任何 `RELEASED` 声明。iGSE 转换还应继续强制 `β ≥ α`（仅 row33 被拒），且未用非正弦实测校准前不得声称 L1 已验证。
8. **可追溯性与版本锁定**：调用结果已包含 `record_id`、`source_url`、`verification_status`、`provenance.notes` 等；接入层应把 `record_id`、查询条件、`k_si`、`k_source`、`extrapolation_reasons` 与使用的数据文件 SHA-256（`42c40c8e…5553`）一并写入结果记录，防止数据集更新后无法回溯。后续若升级 v014+ 数据集，需版本化并重跑本审计中的复算。
9. **验证路线**：用真实平面磁芯（非 T25/15/10、T20X5X10 toroid/测试磁芯）在目标频率/磁密/温度/波形下实测，至少覆盖 PC95 6 个温度点、3C95/3F3 数据表对照点与 N87 参考点；在此之前将数据精度标为 `UNVERIFIED`（研究参考值），不要用同一厂商公式自洽复算作为"实测验证"。
10. **后续修复顺序（若主会话排期）**：P0 无；P1 = 3C98 重叠 warning 与 AGENTS.md 对齐（或修订措辞）；P2 = 查询温度门限/标志（需明确 API 契约变更）；P3 = 3F36 缺口与单点段文档/测试；P4 = 补充 §5 边界测试；P5 = N87 非参考点策略与 `record_b_range_t` 命名。

---

## 7. 范围限制与未验证项

- **未复核（unknown）**：厂商原始 XLS/PDF 是否仍与 2026-12-28 采集时一致；原始文件不在仓库，本轮未联网下载/重新解析，也未运行 `scripts/collect_core_loss_parameters.py` 或 `scripts/validate_datasets.py`。因此"数据集与厂商源逐字节/逐值一致"沿用采集脚本/数据集测试的声明，本轮只验证了数据→模块→文档三者内部一致。
- **未复核**：除 `tests/test_core_materials.py` 与 `tests/test_core_loss_dataset.py` 外，未重跑全仓测试/CI，未检查 `artifacts/` 中的历史日志是否与本轮 36 项一致；未运行任何 FEMM/Maxwell/PLECS/KiCad 求解器。
- **未验证（物理）**：本模块与数据集不提供对真实平面磁芯、直流偏置、非正弦波形、温度耦合、气隙边缘场、老化/应力的精度保证；`iGSE` 非正弦精度未校准；所有结果仅为 L0 研究参考。硬件状态 `NOT_RELEASED`。
- **工作树并发**：审计基线为 `HEAD 8b717aca…`；工作树另有并行会话产生的未跟踪 V0.1.5 文件（见文首，数量在审计期间/之后增加），不属于本审计范围；本轮仅创建 `docs/reviews/core_materials_audit.md`，未改动任何已跟踪的代码、数据、测试或配置，被审 3 个核心文件审计后哈希与审计开始时一致（`core_materials.py` `22133867…9922f`、数据集 `42c40c8e…5553`、测试 `d1c8df1a…83d5`）。
