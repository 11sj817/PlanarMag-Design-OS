# V0.1.6 有界长预算 LLC16K PLECS live 尝试（2026-12-28）

## 结论

**FAILED / UNVERIFIED（无波形）**。在用户明确授权的更长运行预算下，对唯一改名临时副本执行了 **1 次** `plecs.simulate`（完整模型窗口 0–0.475 s，1001 个 `OutputTimes`，`SolverOpts.Timeout=600 s`，客户端上限 620 s）。`plecs.load`/`plecs.close` 均成功；`plecs.simulate` 运行 **601.128 s** 后由 PLECS 服务端以 XML-RPC fault **-34000** 中止：

> `Simulation error: Simulation exceeded maximum runtime of 600 seconds.`

未返回 `Time`/`Values`，因此 `live_simulation_executed=false`、`simulation_result_received=false`，未生成 `llc_sim_long_summary_v016.json` 或 `llc16k_waveforms_long_v016.csv`。硬件状态仍为 `NOT_RELEASED`，无收敛/精度/能量/物理验证结论。

## 只读前置检查与产物

| 项 | 结果 |
|---|---|
| 端口 `127.0.0.1:1080` | 监听（TCP connect 后立即关闭，无载荷） |
| 源模型（仓库外，只读） | `...\04_PLECS\LLC16K.plecs`，100,882 字节，SHA-256 `8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7`（运行前后相同） |
| 唯一临时副本 | `D:\Temp\19863\opencode\plecs_llc_sim_tmp_3up3w2yx\LLC16K_PMDOS_20261228T132906Z_0257d4.plecs`，100,912 字节，SHA-256 `17c0b56fa1e546de172df9cba40d3938732f37eeb1ae99083f51baa65432cc16`（仅改顶层 `Name`） |
| 运行记录 | `artifacts/plecs_live/llc_sim_run_long_v016.json`，36,766 字节，SHA-256 `de2b661d6b07383eb3895e1ae2f9d42bc9bf9241811a59ccf40b8be18d0de800` |
| 开始时间（UTC） | `2026-12-28T13:29:06+00:00` |
| 脚本墙钟 / 包装器墙钟 | 602.175 s / 602.663 s |
| 临时副本清理 | 删除成功；清单 1 个文件，100,912 字节；目录已不存在 |
| 源模型与 v015 artifacts | 源 SHA-256 未变；v015 的 run/partial/plan/summary/probe 文件哈希均未变 |

## RPC 调用序列（实际）

| 顺序 | 方法 | 目标 | 超时请求 | 实际耗时 | 结果 |
|---:|---|---|---:|---:|---|
| 1 | `plecs.load` | 唯一临时副本绝对路径 | 5 s | 0.517 s | `VERIFIED_LIVE`，result=0 |
| 2 | `plecs.simulate` | `LLC16K_PMDOS_20261228T132906Z_0257d4` | 620 s | 601.128 s | fault -34000，`Simulation exceeded maximum runtime of 600 seconds.`，无结果 |
| 3 | `plecs.close` | `LLC16K_PMDOS_20261228T132906Z_0257d4`（仅唯一临时名） | 5 s | 0.471 s | `VERIFIED_LIVE`，result=0 |

仿真参数：`OutputFormat="Plain"`，`SolverOpts={"Timeout": 600.0, "OutputTimes": [0.0 … 0.475, 1001 点], "OutputTimesOption": "specified"}`；未覆盖 `TimeSpan`（使用模型头 `TimeSpan=0.475`），未修改模型方程/步长。未操作任何 PLECS 进程、注册表或首选项，未操作用户已打开模型。

## 脚本最小扩展（v016，向后兼容）

- `--sim-rpc-timeout` 默认上限仍为 120 s（`MAX_SCRIPT_RPC_TIMEOUT_S=120.0` 不变）；新增显式 opt-in `--allow-extended-sim-timeout`，允许使用上限 620 s（`MAX_EXTENDED_SCRIPT_RPC_TIMEOUT_S=620.0`）。未带 opt-in 时 `--sim-rpc-timeout 121` 仍被 CLI 拒绝（退出码 2）。
- 新增 `--long-summary-output` / `--long-waveform-output` / `--long-waveform-max-bytes`：仅当 live 返回 `Time`/`Values` 时写 `UNVERIFIED_LIVE_WAVEFORM_RETURNED` 摘要（状态、模型/副本哈希、RPC 方法/参数/耗时、输出点数、真实样本的开端/末端/峰值/全段 RMS/首尾 10% 局部 RMS、限制声明）；CSV 仅在紧凑文本严格小于字节阈值时写入，否则只保留摘要与抽样行。本次失败未触发这两个输出。
- 修复 `--time-span`：v015 脚本只缩短 `OutputTimes` 并在记录中标记 partial，`SolverOpts` 未包含 `TimeSpan`（v015 partial artifact 的 SolverOpts 仅有 `Timeout`/`OutputTimes`/`OutputTimesOption`）。v016 仅在显式 `--time-span` 时补发 `SolverOpts.TimeSpan`；默认完整窗口的选项形状不变。本次 live 使用完整窗口，未使用该 override。
- 运行 JSON 新增 `flags.allow_extended_sim_timeout`、`flags.long_outputs_requested`、`execution.result_mode`、`execution.wall_elapsed_s`、`execution.cleanup.manifest_files` 与 `manifest_total_bytes`；旧 v015 schema 名与默认行为保持兼容。

## 测试（离线）

- `python -m unittest tests.test_plecs_llc_long_v016 -v`：12 项全部通过（含 mock 扩展超时/成功摘要/CSV 超限省略/服务端 fault/客户端 timeout/清理，以及只读校验本次失败 artifact 与 v015 未变哈希）。
- `python -m unittest tests.test_plecs_llc_sim_script -q`：59 项全部通过（旧测试未修改）。
- 测试不联网、不调用真实 RPC、不启动/操作 PLECS；只证明脚本状态机、输出契约与记录一致性，不证明求解器收敛或物理正确性。

## 临时文件哈希清理

- 脚本临时副本目录 `plecs_llc_sim_tmp_3up3w2yx` 已由脚本清理（1 文件 / 100,912 字节，哈希见运行 JSON cleanup manifest）。
- 工作目录 `plecs_llc_long_tmp_v016_work` 删除前清单：8 个文件，共 142,629 字节；删除后目录不存在；`D:\Temp\19863\opencode` 下无 `plecs_llc_long_tmp_*` 或 `plecs_llc_sim_tmp_*` 残留：

```text
live_exit.txt                                  35 32127310b70ec33a0aced4cfe73315f8598a484483e5e3c1a4c93bbf5063efd2
live_stderr.txt                                 0 e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
live_stdout.txt                                 0 e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
llc_sim_run_long_v016.raw_from_badpath.json 36766 de2b661d6b07383eb3895e1ae2f9d42bc9bf9241811a59ccf40b8be18d0de800
preflight_plan_v016.json                    32996 ef745a225b6010e8aca2f3bd1c770fd06e2f25576301c4d28ec32a2a8719ff47
run_live_once.ps1                            1193 ab3c69a3b4fedc71513a23e2d1dbb8130aa87edca321a60701763f4e53f1d72a
run_plecs_llc_sim.py.v015.bak               70940 3c5ea453b0e6bc9c9951e76c7dbb36d939ca84ada30549d181680760791a0eca
v015_hashes_before.txt                        699 9792fee9e3de963d3d1bcf4d146926a00957650bd3cb82dd2905f0449bcb9b70
```

执行包装器备注：后台 PowerShell 包装器（UTF-8 无 BOM）被 Windows PowerShell 5.1 按 ANSI 解析，导致 `--output` 参数里的中文绝对路径被乱码化；脚本因此先把唯一的运行 JSON 写到新建的错误派生目录。该文件已原样复制到仓库目标路径（字节/SHA-256 不变），仅含该文件的错误新建目录已删除。仿真本身使用真实仓库脚本、只读源模型和正确临时目录，参数与记录未受影响。

## 后续注意

- 完整 0.475 s 窗口在 600 s 服务端上限内仍未完成；不要将本次记录解释为任何波形或物理结论。
- 如用户另行授权下一次尝试：优先考虑明确记录的有界窗口（本次脚本现已能把 `--time-span` 真正写入 `SolverOpts.TimeSpan`，仍需实测验证 PLECS 4.7.5 是否接受该选项），或先排查 `Startup_SR` CScript/MaxStep 造成的运行时间瓶颈；不应在未授权下盲目重复或继续加大超时。
