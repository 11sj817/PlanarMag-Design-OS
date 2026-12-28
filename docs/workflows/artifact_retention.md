# 仿真原始产物紧凑留存与清理规范（后续 Maxwell / FEMM / PLECS 等）

## 1. 目的与适用范围

后续三维/系统级仿真（Maxwell、FEMM、PLECS 等）会在每个 run 目录产生大量原始工程、网格与求解数据库文件（如 `.aedt`、`.aedtresults`、`.fec`、`.anc`、`.fem`、`.ans`、`.log`）。这些文件体积大、可重新生成，不适合长期随仓库/交付物保存。

本规范只约束**今后新增的仿真 run 目录**的留存与清理；工具实现为 `scripts/compact_solver_artifacts.py`。本轮只新增工具、规范与测试，**没有对任何真实 `artifacts/`、`databases/` 或源码执行清理**。

## 2. 本轮原则

1. **仿真原始工程/网格/求解器大文件不长期入库。** 原始 `.aedt` / `.aedtresults` / `.fec` / `.anc` / `.fem` / `.ans` / `.log` 等只作为临时工作文件；清理后不再依赖它们复现解读。
2. **每轮 / 每模型必须保留紧凑证据。** 至少包括：
   - 结果与指标：紧凑 JSON / CSV / Markdown（默认 `*.json`、`*.csv`、`*.md`、`*.txt`，且单文件 ≤ `max_keep_file_bytes`，默认 2,000,000 字节）；
   - 求解设置：solver + 版本、几何/材料/工况版本或哈希、settings、mesh/网格设置；
   - 收敛与校验：`status`、`converged`、后置校验（如 KCL/损耗/误差）与失败原因；失败 run 不静默丢弃，清理原始 solver 日志前必须先把失败状态与错误摘要写入紧凑 JSON/MD（默认不保留 `*.log`，如需保留小日志可用 `--keep-pattern "*.log"`）；
   - `raw_cleanup_manifest.json`：逐条记录被清理 raw 文件的相对路径、字节数 `size_bytes` 与 `sha256`（以及 `deleted` 状态），作为原始文件已被清理的审计轨迹。
3. **已纳入仓库的 V0.1 / V0.1.2 证据不追溯删除。** 既有 `artifacts/` 交付物（含 `DELIVERY_MANIFEST.json` 覆盖内容、`V0_1_RUN_REPORT.md`、validation、FEMM raw JSON 及其 `.fec`/`.anc` 等）、`databases/` 与源码保持原样；本工具不修改或删除已有 tracked 文件。
4. **历史归档不自动清理。** `artifacts/archive/**` 与历史快照不做自动清理，只能由明确的人工/单独批准流程处理。
5. **不自动清理未知目录。** 工具只接受显式传入的 run 目录（或显式传入的 run 列表），不会递归扫描 `artifacts/` 根目录；只删除该 run 目录内“未保留”的 raw 文件，以及因删除这些文件而变空的目录。

## 3. 工具接口

文件：`scripts/compact_solver_artifacts.py`（纯标准库，无第三方依赖）。

### 3.1 `audit_directory(path, *, top_n=20)`

只读统计目录，不写任何文件：

- 返回 `file_count`、`total_bytes`、`directory_count`；
- `by_extension`：按后缀聚合 `file_count` / `size_bytes` / `largest_file_bytes`，按总大小降序；
- `top_files`：按大小降序的 `top_n` 个文件（`path`、`size_bytes`、`extension`）；
- 目录不存在抛 `FileNotFoundError`，非目录或目录内存在符号链接/联接点抛 `ValueError`。

### 3.2 `compact_run_dir(run_dir, dest_dir, keep_patterns=("*.json", "*.csv", "*.md", "*.txt"), max_keep_file_bytes=2_000_000, delete_raw=True, dry_run=True)`

| 参数 | 默认 | 说明 |
|---|---|---|
| `run_dir` | 必填 | 待整理的单个 run 目录；必须真实存在、非符号链接/联接点；目录内部不允许任何符号链接/联接点 |
| `dest_dir` | 必填 | 紧凑留存目录；不能在 `run_dir` 内、不能等于 `run_dir`、不能是 `run_dir` 的祖先目录；已存在时必须是真实目录 |
| `keep_patterns` | `("*.json","*.csv","*.md","*.txt")` | glob 模式（对相对 POSIX 路径或文件名匹配，大小写不敏感） |
| `max_keep_file_bytes` | `2_000_000` | 匹配模式但超过此大小的文件视为 raw |
| `delete_raw` | `True` | 为 `False` 时仅复制保留文件并写清单，不删除 raw（“copy-only”模式） |
| `dry_run` | `True` | 默认仅扫描、哈希并返回计划摘要，**不写任何文件、不删除** |

行为：

- 保留文件：复制到 `dest_dir` 并保持相对路径（原子写 + 复制后 SHA-256 校验），`run_dir` 中的保留文件本身不动；
- 未保留文件：扫描阶段逐个计算 SHA-256，写入 `dest_dir/raw_cleanup_manifest.json`；
- 删除：只有 `dry_run=False` 且 `delete_raw=True` 才删除 raw 文件与因删除而变空的目录（不删 `run_dir` 自身，不删预先存在且无关的空目录）；
- `dest_dir` 内的清单与已保留文件永不被删除（删除目标必须解析在 `run_dir` 内且不在 `dest_dir` 内）；
- 返回 JSON 可序列化摘要（见 3.4）。

安全与失败语义：

- 符号链接/联接点（`run_dir` 自身、内部任意目录/文件、`dest_dir`、`dest_dir` 内路径组件、已有清单）一律拒绝；
- `dest_dir` 已存在同名保留文件且内容不同 → 抛 `FileExistsError`，不覆盖、不删除；
- 已存在的 `raw_cleanup_manifest.json` 无法解析、schema 不符或属于其他 `run_dir` → 抛 `ValueError`，不覆盖、不删除；
- 扫描/哈希阶段任何异常、或删除前重新校验（路径仍在 `run_dir` 内、非链接、大小与 SHA-256 未变）任一失败 → 抛异常，**本次不写入清单、不执行任何删除**；
- 清单采用原子写；正式删除前先写入 `state="deletion_pending"` 的清单，删除后更新逐文件 `deleted` 与 `state="compacted"`；若个别删除失败则停止后续删除，把实际结果写入 `state="partial_error"` 并抛 `RuntimeError`；
- 幂等：首次 `apply` 成功后再运行，raw 已为空且清单存在、保留文件一致时原样保留清单返回 `status="already_compacted"`，不改写清单、不重复复制；
- 运行目录根下若存在名为 `raw_cleanup_manifest.json` 的保留文件会与工具清单冲突 → 直接拒绝。

### 3.3 `compact_many(run_dirs, dest_root, ...)` 与 CLI

- `compact_many` 对显式传入的多个 `run_dirs` 逐个调用 `compact_run_dir`，目标为 `dest_root/<run目录名>`；重名时追加 `_2`、`_3`…；`dest_root` 必须与每个 run 目录互不包含；单个 run 失败记入 `errors`（默认继续处理其余 run，`fail_fast=True` 则立即抛出），失败 run 不受其他 run 影响。
- CLI（默认 dry-run，写操作必须显式 `--apply`）：

```powershell
# 只读审计
python scripts/compact_solver_artifacts.py --audit <run_dir> --top 20

# 默认 dry-run（不写文件、不删除；输出 JSON 摘要）
python scripts/compact_solver_artifacts.py --run-dir <run_dir> --dest-dir <dest_dir>

# 正式执行：复制保留文件 + 写清单 + 删除 raw 文件与空目录
python scripts/compact_solver_artifacts.py --run-dir <run_dir> --dest-dir <dest_dir> --apply

# 只复制保留文件并写清单，不删除 raw
python scripts/compact_solver_artifacts.py --run-dir <run_dir> --dest-dir <dest_dir> --apply --no-delete-raw

# 多个 run（目标为 <dest_root>/<run名>）
python scripts/compact_solver_artifacts.py --run-dir <run1> <run2> --dest-dir <dest_root> --apply

# 自定义保留规则/大小阈值
python scripts/compact_solver_artifacts.py --run-dir <run_dir> --dest-dir <dest_dir> --apply `
  --keep-pattern "*.json" --keep-pattern "*.csv" --keep-pattern "*.log" --max-keep-file-bytes 500000
```

退出码：`0` 成功；`1` 运行错误（错误 JSON 写到 stderr，多 run 时任一失败也返回 1）；`2` 参数错误。

### 3.4 返回摘要（compact JSON）

关键字段：

- `dry_run`、`delete_raw`、`status`：`dry_run` / `compacted`（已删除 raw）/ `recorded`（copy-only，raw 保留）/ `kept_only`（无 raw，仅保留同步并写清单）/ `already_compacted`（幂等，清单原样保留）；
- `kept_file_count`、`kept_bytes`、`kept_files`（`path`、`size_bytes`、`sha256`）；
- `raw_file_count`、`raw_bytes`、`raw_files`（`path`、`size_bytes`、`sha256`、`reason`：`pattern_mismatch` 或 `exceeds_max_keep_file_bytes`）；
- `copied_files`、`already_present_files`；
- `deleted_file_count`、`deleted_bytes`、`deleted_files`（本次实际删除）；
- `removed_empty_dirs`、`manifest_path`、`manifest_written`、`manifest_preserved`、`errors`。

### 3.5 `raw_cleanup_manifest.json` 结构

示例（写入 `dest_dir/raw_cleanup_manifest.json`，与保留文件同目录）：

```json
{
  "schema_version": 1,
  "generated_at_utc": "2026-12-28T08:00:00+00:00",
  "state": "compacted",
  "run_dir": "D:/work/run_20261228_maxwell_001",
  "dest_dir": "artifacts/maxwell/run_20261228_maxwell_001",
  "keep_patterns": ["*.json", "*.csv", "*.md", "*.txt"],
  "max_keep_file_bytes": 2000000,
  "delete_raw": true,
  "raw_files": [
    {
      "path": "project/design.aedt",
      "size_bytes": 18432000,
      "sha256": "<64 hex>",
      "reason": "pattern_mismatch",
      "deleted": true
    }
  ],
  "kept_files": [
    {"path": "result.json", "size_bytes": 1843, "sha256": "<64 hex>"}
  ],
  "removed_empty_dirs": ["project/design.aedtresults", "project"],
  "summary": {
    "raw_file_count": 1,
    "raw_bytes": 18432000,
    "deleted_file_count": 1,
    "deleted_bytes": 18432000,
    "kept_file_count": 1,
    "kept_bytes": 1843
  }
}
```

说明：`raw_files` 记录工具已知的全部 raw 条目（按 `path` 唯一、排序）；重复 `--apply` 时保留此前已记录条目的历史，同路径新文件以最新扫描结果为准；`state` 取值 `deletion_pending` / `compacted` / `partial_error` / `retained` / `kept_only`。

## 4. 每轮建议流程

1. 仿真完成后确认紧凑 JSON/MD 已写入求解器设置、版本、网格、收敛与后置校验；失败 run 的失败原因已写入紧凑文件。
2. `--audit <run_dir>` 查看文件数、总大小与大文件分布。
3. 先运行默认 dry-run，核对 `kept_files` / `raw_files` / `kept_bytes` / `raw_bytes` 是否符合预期。
4. 需要保留 raw 备份时先自行归档；否则执行 `--apply`。
5. 检查 `dest_dir`：保留文件完整、`raw_cleanup_manifest.json` 中 raw 条目的 `deleted=true` 且 `size_bytes`/`sha256` 正确；仅将 `dest_dir` 的紧凑结果与清单纳入后续版本库/交付清单，不纳入 raw。
6. 如输出/报告清单依赖原 run 目录，按后续轮次流程重新生成报告与清单；不要手工修改 `raw_cleanup_manifest.json`。

## 5. 限制与明确不做的事

- **只记录元数据，不备份 raw 内容**：`--apply` 删除后不可由本工具恢复；需要保留原文件时先复制到归档目录或使用 `--no-delete-raw`。
- 不处理正在被求解器写入/加锁的活跃 run；只应在求解结束并确认输出稳定后运行。
- 不压缩文件内容，只做“保留/不保留”的选择；不做数据库、归档目录或未知目录的清理。
- 不删除 `run_dir` 自身，也不清理与 raw 删除无关的已有空目录。
- `dest_dir` 已存在不同内容的保留文件时拒绝覆盖（保护既有证据），不做自动合并/覆盖。
- 扫描时会读取 raw 文件一次计算 SHA-256，删除前再完整重读校验一次；超大 raw 文件会有额外 I/O 时间。
- 多文件删除不是事务操作：删除阶段若发生 OS 级失败，会停止后续删除、写入 `state="partial_error"` 清单并报错，已删除的文件无法回滚。
- 本工具不能替代 `AGENTS.md` 的求解记录规则（solver/version、geometry/material/operating point 版本与哈希、settings、mesh、convergence/status、timestamps）；这些信息必须已经落在保留的紧凑文件中。
- 硬件状态仍为 `NOT_RELEASED`；保留/清理产物不改变任何验证或放行状态。

## 6. 验证

```powershell
python -m unittest tests.test_compact_solver_artifacts -v
```

测试仅在 `tempfile` 临时目录构造模拟 run（小 JSON 保留、超限 JSON 与大 raw 文件清理、dry-run、copy-only、正式 apply、空目录清理、清单哈希、幂等、路径逃逸/符号链接拒绝、冲突/哈希异常安全、CLI），不读写真实 `artifacts/` 或 `databases/`。
