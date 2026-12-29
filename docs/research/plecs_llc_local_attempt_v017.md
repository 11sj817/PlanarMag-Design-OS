# V0.1.7 有界局部窗口 LLC16K PLECS live 尝试（2026-12-29）

## 结论

**成功返回 0–0.0002 s（0.2 ms）有界局部窗口的真实 PLECS 波形；状态 `UNVERIFIED_LIVE_PARTIAL_WAVEFORM` / `PARTIAL_WINDOW_SIMULATION_UNVERIFIED`。** 对唯一改名临时副本执行了 **1 次** `plecs.load` → `plecs.simulate` → `plecs.close`，显式 `SolverOpts.TimeSpan=0.0002` 被本机 PLECS 4.7.5 接受并真正缩短了求解：

| RPC | 超时请求 | 实际耗时 | 结果 |
|---|---:|---:|---|
| `plecs.load`（唯一临时副本绝对路径） | 2 s | 0.450 s | `VERIFIED_LIVE`，result=0 |
| `plecs.simulate`（唯一临时名，`Timeout=150 s`，`TimeSpan=0.0002 s`） | 180 s（socket，需 `--allow-extended-sim-timeout`） | **15.895 s** | `VERIFIED_LIVE`，返回 `Time`/`Values`（1001 点 × 53 列） |
| `plecs.close`（仅唯一临时名） | 2 s | 0.492 s | `VERIFIED_LIVE`，result=0 |

脚本墙钟 17.043 s，包装器墙钟 17.266 s（上限 300 s 未触发）。这是**仅局部窗口、未到稳态**的返回波形：**未做收敛、稳态、能量平衡、精度或物理有效性验证**；硬件状态仍为 `NOT_RELEASED`，不得据此推断全窗口可完成时间、损耗、热或设计结论。

## 只读前置检查与窗口选择

| 项 | 结果 |
|---|---|
| 端口 `127.0.0.1:1080` 只读探测（2026-12-29T02:17:42+00:00） | `listening=true`，`state=LISTENING`（TCP connect 后立即关闭，未发送载荷，未执行 RPC） |
| 源模型（仓库外，只读） | `...\04_PLECS\LLC16K.plecs`，100,882 字节，SHA-256 `8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7`（运行前后相同，mtime 未变） |
| 模型头窗口 | `StartTime=0.0`，`TimeSpan=0.475`，`Solver=radau`，`MaxStep=2.0e-7` |
| 所选局部窗口 | `--time-span 0.0002`（0.2 ms，0–0.0002 s），1001 个 `OutputTimes`（间隔 2.0e-7 s = 1 个 MaxStep） |
| 窗口理由 | 在建议的 0.0002/0.0005 s 中取更小的 0.0002 s：仅覆盖约 1000 个 MaxStep（0.0002 / 2.0e-7），在 150 s 服务端上限内最小化所需步数；同时 0.2 ms 仍远大于文件常量推算的标称开关周期（`f_min≈114.68 kHz` → 周期≈8.72 µs，约 23 个周期，仅文件常量估算、非仿真结论），足以检验 `SolverOpts.TimeSpan` 是否被 PLECS 4.7.5 真正接受并返回有界数据 |
| 超时预算 | `SolverOpts.Timeout=150 s`；socket 180 s（>120 s 上限，因此显式 `--allow-extended-sim-timeout`）；包装器硬墙钟上限 300 s；一次调用、不重试 |
| 唯一临时副本 | `D:\Temp\19863\opencode\plecs_llc_sim_tmp_7uq13jcf\LLC16K_PMDOS_20261229T021928Z_3032a0.plecs`，100,912 字节，SHA-256 `75dd7dc6236fc14cbf16f2d028c5c86f7c905d3648b94ee8944292b0a37b59b8`（仅改顶层 `Name` 头，运行前后哈希相同） |
| 实际模拟参数 | `OutputFormat="Plain"`，`SolverOpts={"Timeout": 150.0, "TimeSpan": 0.0002, "OutputTimes": [0.0 … 0.0002, 1001 点], "OutputTimesOption": "specified"}`；未改模型方程/步长/初值 |

对比：V0.1.5 的 5 ms partial 调用（未真正发送 `TimeSpan`）45 s 超时失败；V0.1.6 的完整 0.475 s 窗口 600 s 超时失败。本次 0.2 ms 局部窗口 15.895 s 返回，说明显式 `TimeSpan` 路径有效（仅此窗口）。

## 返回数据（真实样本、仅描述性统计）

- 形状：`Time` 1001 点，`Values` 原始方向 `columns_time_transposed`（53 行 × 1001 列，转置后每时间点 53 个信号）。
- 时间：`0.0 … 0.0002 s`，1001 点全部有限，单调非降；步长 min `1.9999999999997776e-07 s`、max `2.0000000000000486e-07 s`。
- 信号命名：Plain 载荷不带信号名，按位置记为 `signal_1 … signal_53`（**未映射**到元件/探针/物理量，不得按序号猜测）。
- 描述统计（基于返回样本，见 `llc_sim_local_summary_v017.json` 的 `statistics.per_signal`）：
  - 46 列在全部 1001 点上恒为 `0.0`；
  - `signal_34`、`signal_38` 恒为 `999.0`；
  - 其余 5 列仅在索引 0（t=0）到索引 1（t=2.0e-7 s）之间发生一次跳变，之后索引 1…1000 保持常数：
    - `signal_17`：`1.55` → `2.0736386837142513`
    - `signal_19`：`0.0` → `12.109182537414966`
    - `signal_40`：`0.0` → `323.0`
    - `signal_43`：`999.0` → `0.0`
    - `signal_45`：`0.0` → `1.0`
  - 在这 0.2 ms 窗口内，返回的 53 列中**没有观察到周期性开关纹波**（仅为 CSV 样本的观察事实；原因未验证，不作物理解释）。
- 启动瞬态：返回窗口从模型 `StartTime=0.0` 开始（`startup_transient.includes_model_start=true`），覆盖初始启动区间；`startup_transient_complete="UNVERIFIED"`，是否含启动瞬态、是否衰减、是否进入稳态均**未验证**。
- 紧凑 CSV：`artifacts/plecs_live/llc16k_waveforms_local_v017.csv`，139,849 字节（<150,000），1001 行数据 × 54 列（`time_s` + `signal_1..signal_53`），`.9g` 格式，`decimation_stride=1`（未抽样）；与摘要统计逐列交叉核对一致（离线测试）。

## 状态与产物

| 产物 | 大小 | SHA-256 |
|---|---:|---|
| `artifacts/plecs_live/llc_sim_run_local_v017.json` | 84,837 B | `5781b253059459743684ec1f6535b5930b9f3310c3a96999ca3170a51a09abc2` |
| `artifacts/plecs_live/llc_sim_local_summary_v017.json` | 33,813 B | `d464564125f10d92df869420f61471b96de5888700e4c1441f416794cc969167` |
| `artifacts/plecs_live/llc16k_waveforms_local_v017.csv` | 139,849 B | `6e2b061a9659ae978d2c00907a3ceb0b5a859b98b2dc5ab0a94cd91addcf9246` |
| `scripts/run_plecs_llc_sim.py`（修改后） | 98,350 B | `ddd25b398a2b8efe01b4f71335279c53217aabf829434bcef1923e28fded4e6f` |
| `tests/test_plecs_llc_local_v017.py` | 43,347 B | `8e155fee08231bf423f8b4b3d5b0c521c5ded67b3cbe1c3d2573ee2fa0f67f74` |

- 运行 JSON：`schema_version=plecs_llc_sim_plan_v015`，`mode=execute`，`status=UNVERIFIED`，`block_code=null`，`live_simulation_executed=true`，`simulation_result_received=true`，`physical_verification=UNVERIFIED`；`simulation_window` 标记 `source=cli_override`、`time_span_s=0.0002`、`solver_opts_timespan_field_sent=true`、`solver_opts_timespan_s=0.0002`、`covers_full_model_header_window=false`；`execution.rpc_calls[1].params_summary` 含 `SolverOpts.TimeSpan=0.0002`。
- 摘要 JSON：`schema_version=plecs_llc_long_summary_v016`，`status=UNVERIFIED_LIVE_PARTIAL_WAVEFORM`，`window_classification=PARTIAL_WINDOW_SIMULATION_UNVERIFIED`，`partial_window=true`，`verification_status=UNVERIFIED`，`physical_verification=UNVERIFIED`，`hardware_release=NOT_RELEASED`；`validation_flags` 中 convergence/steady-state/energy-balance/accuracy/startup-transient-complete 全为 `false`；含模型/副本/原始结果哈希、RPC 方法/参数/耗时、TimeSpan/OutputTimes、输出点与逐信号统计、限制声明。
- 源模型与 v015/v016 artifacts：运行前后快照对比仅新增本 V0.1.7 三个产物并修改脚本；源模型、`llc_sim_run_v015.json`、`llc_sim_run_partial_v015.json`、`llc_sim_plan_v015.json`、`llc_sim_live_attempt_summary_v015.json`、`probe_summary.json`、`rpc_transport_probe_v015.json`、`llc_sim_run_long_v016.json` 哈希均未变。

## 脚本最小向后兼容扩展（V0.1.7）

- `run_llc_sim`：`simulation_window` 新增 `solver_opts_timespan_field_sent` / `solver_opts_timespan_s`（仅显式 `--time-span` 时为 true/数值，默认完整窗口为 false/null）；记录的 `plecs.simulate` `params_summary.SolverOpts` 在存在 `TimeSpan` 时如实包含它（默认完整窗口记录形状不变）。
- `compact_long_simulate_result`：当 `window_info.covers_full_model_header_window == false` 时输出 `status="UNVERIFIED_LIVE_PARTIAL_WAVEFORM"`、`window_classification="PARTIAL_WINDOW_SIMULATION_UNVERIFIED"`、`partial_window=true`、`validation_flags`（全 false）、`startup_transient` 块及局部窗口限制说明；完整窗口仍输出 v016 的 `UNVERIFIED_LIVE_WAVEFORM_RETURNED` 标签，旧测试零修改通过。
- 未新增 CLI 标志；实际调用参数：`--allow-rpc --execute --allow-extended-sim-timeout --time-span 0.0002 --plecs-timeout 150 --sim-rpc-timeout 180 --output-samples 1001 --output artifacts/plecs_live/llc_sim_run_local_v017.json --long-summary-output artifacts/plecs_live/llc_sim_local_summary_v017.json --long-waveform-output artifacts/plecs_live/llc16k_waveforms_local_v017.csv --long-waveform-max-bytes 150000 --temp-root D:\Temp\19863\opencode --quiet`。
- 边界遵守：未写 PLECS 注册表/首选项，未启动/重启/结束任何 PLECS 进程，未操作用户已打开模型；`plecs.load`/`simulate`/`close` 只针对唯一临时副本/唯一模型名 `LLC16K_PMDOS_20261229T021928Z_3032a0`；源 `LLC16K.plecs` 只读未改；未执行 git commit/push。

## 测试（离线）

`python -m unittest tests.test_plecs_llc_local_v017 tests.test_plecs_llc_sim_script tests.test_plecs_llc_long_v016 tests.test_plecs_structure tests.test_plecs_adapter_unit -v`：**111 项全部通过**（新增 9 项 + 旧脚本 59 项 + v016 12 项 + 结构 16 项 + adapter 15 项）。新增测试覆盖：局部窗口 mock 流程（真实 `SolverOpts.TimeSpan` 传入、partial 状态/`validation_flags`/`startup_transient`、单次调用不重试、fault 分支不写摘要、清理清单）、CLI 参数离线门控（关闭端口不调用 RPC）、以及本次记录 artifact 的只读 schema/哈希/清理/CSV 统计交叉核对/v015-v016 哈希未变/无临时残留。测试仅证明脚本状态机、记录契约与记录一致性，不证明求解器收敛、稳态或物理正确性。

## 临时文件哈希清理

- 脚本临时副本目录 `D:\Temp\19863\opencode\plecs_llc_sim_tmp_7uq13jcf` 已由脚本清理（`cleanup.deleted=true`，`kept=false`，目录不存在）：2 个文件，**420,221 字节**：
  - `LLC16K_PMDOS_20261229T021928Z_3032a0.plecs`：100,912 B，`75dd7dc6236fc14cbf16f2d028c5c86f7c905d3648b94ee8944292b0a37b59b8`
  - `raw_plecs_simulate_result.json`：319,309 B，`090180d90fa5d76044ca91f11aebc8b66ecb89762e6043f0f1b0001e7f4cd257`
- 工作目录 `D:\Temp\19863\opencode\plecs_llc_local_tmp_v017_work` 删除前清单：13 个文件，**160,072 字节**；删除后目录不存在；`D:\Temp\19863\opencode` 下无 `plecs_llc_sim_tmp_*` / `plecs_llc_local_tmp_*` 残留：

```text
analyze_csv_v017.py                      2212 e2b4c39de8b8a189a4519e3fca7d379301b894da19918ddd644ee32618810268
inspect_v017.py                          3604 95ef58b1b5736722182a922b74dd9fe4baf86e4cf37bc8e687a8ecece1219cf1
live_exit.txt                             858 4a45bc562b4f958b3f719ccef6717af22646e8cb48f106876d0451cbac091011
live_stderr.txt                             0 e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
live_stdout.txt                             0 e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
port_probe_v017.json                       253 a4ede1bb7dcf28f7782c7915289623bd2fd5ef011dfd3354ad3c89b99c24e8fe
preflight_plan_v017.json                41642 28e38f45543a243bec9f716cdc773ff456b7ecc83b7a69bccab93a097737b404
probe_port_v017.py                        650 d8ab74e3deb899e959c74f68227b2c329e2951925a4813f4e65e20c1e03b3fff
run_live_v017.py                         2439 3933913af393bcee80bdad1dba8619e456dc3e4d4370d6cd4bb34819429b3eaf
run_plecs_llc_sim.py.v016.bak           94353 f023aa1ddac881f5344b74c58e0169cf20ab876bb076392dea1d8b5fdb03eb11
snapshot_after.json                      6426 11c9230f5f9bf4d77b0fe5ed693889fbdb826cb5269c5112805fb20cdbc2fa5e
snapshot_before.json                     5222 4cfdcdab213328da8e65d57e969af1247c57bfcd5035e3aca06b4bf68ed8a85a
snapshot_v017.py                         2413 48587d22d6115d4095df6e61fcde1da593213b22d0255c200ecb755ede06909a
```

## 后续注意

- 本结果仅为 0–0.0002 s 局部窗口，模型头 `TimeSpan=0.475 s` 的完整窗口**仍未被仿真验证**；不得将本记录表述为稳态、全周期、收敛或能量平衡结果，也不得据此计算损耗/热/器件应力或放行硬件。
- 观察事实：0.2 ms 窗口耗时 15.895 s。若**仅作线性外推**（每 0.2 ms 约 15.9 s），0.475 s 约需 3.77e4 s（约 10.5 h），但这只是粗略量级估计，未验证分段/步长变化后的实际缩放，不构成对后续运行的承诺。
- 返回的 53 列只有 5 列在首个输出步后发生一次跳变，其余恒定（46 列恒 0、2 列恒 999），窗口内未见开关纹波；原因未查明（Plain 载荷无信号名）。如需物理结论，后续应先确认输出信号映射（例如明确输出名/探针列表）、检查 `Startup_SR` CScript 与求解器步长/初值行为，再在单独授权和预算下逐步扩大有界窗口。
- 本子代理仅负责上述文件；`AGENTS.md`、路线图与报告生成文件未在本轮更新。
