# Studio V1 任务引擎（`planarmag.studio.tasks`）

持久化、线程安全的统一任务引擎，供 Studio 本地 Web server / CLI 使用。仅依赖 Python 标准库
（`sqlite3`、`threading`、`msvcrt`/`fcntl` 等），**不启动任何求解器、RPC 或网络调用**；`SUCCEEDED`
只表示注册的 handler 正常返回。硬件状态恒为 `NOT_RELEASED`。

- 实现：`src/planarmag/studio/tasks.py`
- 测试：`tests/test_studio_tasks.py`（18 项，全部合成 handler + 临时目录）
- 存储：`<workspace>/tasks.sqlite3`（WAL，`busy_timeout=10000`，`synchronous=NORMAL`）
  - 表：`jobs`（任务状态/参数/结果/诊断/checkpoint/阻塞信息/runner 租约）、`job_logs`（追加日志，自增 id 游标）、
    `job_locks`（当前持锁记录，审计用；真正的互斥由 OS 文件锁保证）、`job_attempts`（每次 handler 执行的 receipt/历史）、
    `studio_meta`（`schema_version=1`）
  - 工作目录：`<workspace>/jobs/<job_id>/`；锁文件：`<workspace>/locks/<safe>-<sha16>.lock`

## 1. 公开 API

```python
engine = TaskEngine(workspace_dir, max_workers=1, resource_check=None)
engine.register_handler(kind, fn)          # fn(job: dict, ctx: JobContext) -> JSON-serialisable result
engine.submit(kind, params, key=None, timeout_s=None, max_attempts=1, metadata=None,
              auto_start=True, force=False) -> job dict
engine.start() -> engine ; engine.shutdown(wait=True) -> engine
engine.list_jobs(limit=100, status=None, kind=None) -> list[job]
engine.get_job(id) -> job | None            # 含 receipts 历史
engine.get_logs(id, after=0, limit=None) -> list[{id, job_id, ts, level, message}]
engine.get_logs_page(id, after=0, limit=200) -> {"lines": [...], "next": last_log_id_or_after}
engine.pause(id) / engine.resume(id) / engine.cancel(id) / engine.retry(id) -> job dict
engine.wait(id, timeout=None) -> job dict   # 阻塞到 SUCCEEDED/FAILED/CANCELLED；超时抛 TimeoutError；仅测试/CLI
engine.acquire_lock(name, timeout=0, job_id=None) -> bool ; engine.release_lock(name) -> bool
engine.cleanup_workdir(job_id, keep=False) -> bool
engine.diagnose_failure(job_or_id) -> diagnosis dict   # 同时写 job['diagnosis'] 并持久化
```

- 公开控制方法参数名按规格为 `id`（支持 `get_job(id=...)` 等关键字调用）；`cleanup_workdir` 用 `job_id`。
- 构造时不启动线程；`submit(..., auto_start=True)` 会惰性调用 `start()`。`start()` 幂等；`shutdown(wait=True)`
  幂等并关闭 SQLite 连接（之后调用任意方法会按需重新打开）。可 `with engine:`。
- 非法迁移抛 `ValueError`，未知 id 抛 `KeyError`（`get_job` 返回 `None`，`get_logs` 返回 `[]`，
  `cancel` 对终态幂等返回）。`submit` 校验 `params` 必须是 JSON object 且无 NaN/Infinity。
- `auto_start=False`：创建 `held=True` 的 `PENDING` 任务，调度器跳过它，直到 `resume(id)` 清除 hold；
  `start()` 不会清除 hold。

### job 字典主要字段

`id, kind, params, key(custom_key|null), dedupe_key, status, result, error, diagnosis, checkpoint, metadata,
timeout_s, max_attempts, attempts(本轮已开始执行次数), round(从 1 起), created_at, updated_at, started_at,
finished_at, runner_pid, pause_requested, cancel_requested, held, interrupted, forced, blocked_kind
('resource'|'interrupted'|null), blocked_reason, waiting_for(等待的锁列表), resource_status, workdir,
hardware='NOT_RELEASED', receipts(仅 get_job/wait/submit；list_jobs 不含)`。
`submit` 返回值另含 `cache_hit`、`reused` 布尔标记（不落库）。时间戳为 UTC ISO-8601（毫秒，`Z`）。

### `JobContext`（handler 第二参数）

| 成员 | 语义 |
|---|---|
| `ctx.workdir` | `pathlib.Path`，`<workspace>/jobs/<job_id>/`，attempt 开始时自动创建，跨重试保留 |
| `ctx.log(level, msg)` | 追加持久化日志（level 大写，如 `INFO/WARNING/ERROR`）；超时/挂起后调用会抛控制异常 |
| `ctx.checkpoint(value)` | 立即持久化 JSON checkpoint 并更新 `job['checkpoint']`；非 JSON 值抛 `TypeError` |
| `ctx.get_checkpoint()` / `ctx.checkpoint_value` | 读取最新 checkpoint（重跑/恢复后 handler 可续跑） |
| `ctx.should_cancel()` | 协作取消查询（查询 DB 标志；超时后返回 True） |
| `ctx.should_pause()` | 是否收到暂停请求 |
| `ctx.wait_if_paused()` | 协作暂停点：进入 `PAUSED` 并等待 `resume`；取消时抛 `TaskCancelled`；引擎关停时抛内部 `TaskSuspended` |
| `ctx.check_timeout()` | 显式检查 `timeout_s`，超时抛 `TaskTimeout`（`log/checkpoint` 也会检查） |
| `ctx.job_id, ctx.round, ctx.attempt, ctx.max_attempts, ctx.params` | 当前 attempt 元数据 |

`TaskCancelled` / `TaskTimeout` / `TaskSuspended` 继承 `BaseException`，避免被 handler 里的
`except Exception` 吞掉。handler 返回的 `job` 字典是快照（含 `checkpoint`、`params` 等）且不含 `receipts`。

## 2. 去重与缓存（submit）

- 规范 JSON：`json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)`，
  去重键为 UTF-8 SHA-256：
  - 默认：`sha256(canonical({"kind": kind, "params": params}))`
  - 自定义 `key`：`sha256(canonical({"kind": kind, "key": key}))`（同 kind+key 复用，忽略 params 差异）
- 非 `force` 时在 `BEGIN IMMEDIATE` 事务内按顺序查找：
  1. 同 `dedupe_key` 的 `SUCCEEDED` 任务（最新）→ 返回既有 job，`cache_hit=True, reused=True`，不执行 handler；
  2. 同 `dedupe_key` 的活跃任务 `PENDING/RUNNING/PAUSED/BLOCKED` → 复用返回，`cache_hit=False, reused=True`；
  3. 否则新建 `PENDING`。跨线程/跨引擎并发同键只会产生并执行一个任务（由 SQLite 写事务与条件更新保证）。
- `force=True`：跳过 1/2 的查找，总是新建任务并执行；`dedupe_key` 仍为常规值，因此之后非 force 的
  同键提交可命中该 forced 任务的 `SUCCEEDED` 结果。
- `reused` 且 `auto_start=True` 时：若既有任务为 `held` 则清除 hold；若为 `BLOCKED/blocked_kind='interrupted'`
  则自动 `resume` 重新入队；`PAUSED` 不会被自动恢复。

## 3. 状态机

```
                 submit(auto_start)                dispatch(拿到 handler/资源/锁)
   (new) ─────────────────────────────► PENDING ───────────────────────────────► RUNNING ──► SUCCEEDED
                                          │  ▲  │                                   │  │
                    pause(PENDING)        │  │  │ resume / resource_check 通过      │  │ handler 异常/超时
                                          ▼  │  ▼                                   ▼  │ (attempts < max_attempts)
                                        PAUSED BLOCKED ◄── resource_check 不满足 ── RUNNING│
                                          │     │   ▲                                  │  ▼
                       resume(非活动)     │     │   └── 引擎重启恢复时 RUNNING ───────┘ PENDING(自动重试)
                                          ▼     │ resume / resource 恢复
                                        PENDING │
                                          │     ▼
                        cancel(任意非终态) ▼  CANCELLED/FAILED ── retry(round+1) ──► PENDING
                                      CANCELLED/FAILED/SUCCEEDED（终态；CANCELLED/FAILED 可 retry）
```

- **终态**：`SUCCEEDED`、`FAILED`、`CANCELLED`。**非终态**：`PENDING`、`RUNNING`、`PAUSED`、`BLOCKED`。
- `pause(id)`：`PENDING→PAUSED`（未执行）；`RUNNING` 仅设置 `pause_requested=1`，handler 在下一次
  `ctx.wait_if_paused()` 时把状态改为 `PAUSED`（协作式；不调用则继续运行）；`PAUSED` 幂等；`BLOCKED`/终态抛 `ValueError`。
- `resume(id)`：
  - 活动且暂停的 attempt：同一 attempt 内 `PAUSED→RUNNING`，截止时间顺延暂停时长，不重跑 handler；
  - 非活动 `PAUSED`（PENDING 时暂停或跨重启）：`PAUSED→PENDING`，重新入队，handler 从 checkpoint 续跑；
  - `BLOCKED→PENDING`（清空阻塞字段、错误与诊断）；`PENDING` 清 hold；终态抛 `ValueError`。
- `cancel(id)`：`PENDING/PAUSED(非活动)/BLOCKED→CANCELLED`（`error='cancelled'`，不产生 attempt receipt）；
  活动 `RUNNING/PAUSED` 仅设置 `cancel_requested=1` 并唤醒 ctx，由 handler 协作退出（`ctx.should_cancel()` 返回 True，
  `ctx.wait_if_paused()` 抛 `TaskCancelled`）；即使 handler 正常返回，只要取消标志已置位，结果被丢弃并记 `CANCELLED`。
  终态幂等返回。若 RUNNING 属于其他引擎/进程，只写标志等待其协作响应。
- `retry(id)`：仅允许 `FAILED`/`CANCELLED`；`round += 1`、`attempts=0`，清空 result/error/diagnosis/阻塞字段，
  **保留 checkpoint、workdir、receipts 与日志**；重新入队 `PENDING`（引擎未启动时等 `start()` 调度）。
- **attempt / round**：`attempts` 是本轮已开始执行的 handler 次数；每次 dispatch +1，`attempts >= max_attempts`
  后失败即 `FAILED`，否则自动回到 `PENDING` 等待下一 attempt。暂停挂起或中断恢复的 attempt 不计入预算（dispatch 时 +1，
  挂起/中断时退回 -1）。`retry()` 开启新 round，历史 receipt 全部保留在 `job_attempts`。

## 4. 超时、失败与 receipt

- 调度线程每个 tick（约 30 ms）检查 `RUNNING` 且 `deadline_epoch <= now` 的任务；超时由 watchdog 直接结算为
  失败（receipt `TIMEOUT`），不等待未协作的 handler 返回。handler 内调用 `ctx.log/checkpoint/wait_if_paused/should_cancel`
  或 `ctx.check_timeout()` 也会触发 `TaskTimeout`。
- `PAUSED` 期间不计时；恢复时把暂停时长加回截止时间。
- handler 异常：`error = "<ExceptionType>: <message>"`，完整 traceback 截断后写入 receipt（`traceback`，≤4000 字符），
  日志追加 `ERROR` 行摘要（末 8 行/≤2400 字符）；失败终态自动计算并持久化 `diagnosis`。结果不是合法 JSON 也按失败处理。
- `receipts`（`job_attempts`）字段：`id, job_id, round, attempt, status(RUNNING/SUCCEEDED/FAILED/TIMEOUT/CANCELLED/PAUSED/INTERRUPTED),
  started_at, finished_at, elapsed_s, error, traceback, worker_pid, runner_id`。
- 自动重试期间（`attempts < max_attempts`）任务回到 `PENDING`，`error` 暂存最近一次错误，下次 dispatch 清空。
- 关停时正在失败的 attempt：若仍有重试预算则保留 `PENDING` 供下次 `start()` 继续，不直接判 `FAILED`。

## 5. 资源锁与 `resource_check`

- `params["resource_lock"]`：字符串或字符串列表（名称非空、≤200 字符，如 `solver:aedt` / `solver:femm` / `solver:plecs`）。
  调度器 dispatch 前按名称排序逐个非阻塞获取（避免死锁）；任一不可得则释放已获取的锁，任务保持 `PENDING`，
  `waiting_for` 列出缺失锁并只记录一次等待日志，后续 tick 与其他锁释放唤醒后自动重试；不需要该锁的其他任务照常运行。
- 锁实现：进程内 `_lock_mutex` + 跨进程 OS 文件锁（Windows `msvcrt.locking(LK_NBLCK)`，POSIX `fcntl.flock(LOCK_EX|LOCK_NB)`），
  文件位于 `<workspace>/locks/`。同一引擎内不可重入；`acquire_lock(name, timeout=0)` 非阻塞尝试，`timeout>0` 轮询等待，
  `timeout=None` 无限等待。任务声明的锁在 worker `finally` 中释放（异常/超时/取消均释放）；持锁记录写入 `job_locks`。
- `resource_check` 回调（构造参数）：
  - 接受 ≥1 个位置参数时调用 `resource_check(job_dict)`，否则零参调用；返回值应为 `{ok, reason|reasons|message, free_gib, ...}`
    或 `bool`。`ok` 为假 → 任务转 `BLOCKED`（`blocked_kind='resource'`，`blocked_reason`、`resource_status` 持久化，
    日志记 `BLOCKED by resource_check`），**不启动 handler，不增加 attempts，不产生 receipt**。
  - 调度线程每个 tick 自动复检 `BLOCKED(resource)` 任务；`ok` 变真后自动回到 `PENDING` 并执行。`resume(id)` 也可手动重排
    （若仍不满足会再次 `BLOCKED`）。回调抛异常按不满足处理并写入原因，不会击穿为运行。
- `resource_check` 在 handler 执行前、锁获取之前调用；已在等待锁的 `PENDING` 任务每次重试也会经过该回调。

## 6. 重启恢复与关停语义

- `start()` 先在同一写事务内恢复，再启动 1 个调度线程 + `max_workers` 个 daemon worker：
  - 任意 `RUNNING` 任务（均属于之前的 runner/进程）→ `BLOCKED`，`blocked_kind='interrupted'`、`interrupted=1`、
    `error/blocked_reason` 说明 pid 是否存活、任务被中断/终止，`diagnosis` 归为「进程被终止/中断」；RUNNING receipt 改为
    `INTERRUPTED`，退还该 attempt（`attempts-1`）；等待 `resume(id)` 重新入队，checkpoint 保留。
  - `PAUSED` 任务保持 `PAUSED`（不自动执行）；清理旧 runner 字段、把遗留 RUNNING receipt 标为 `PAUSED` 并退还 attempt；
    `resume(id)` 后以 `PENDING` 重新入队并从 checkpoint 续跑。
  - `PENDING`（含 `held`）任务保留；非 held 任务立即参与调度。
  - 死亡进程遗留的 `job_locks` 行被清除（OS 文件锁随进程结束自动释放）。
- `shutdown(wait=True)`：停止接收新调度；唤醒暂停中的 ctx（抛 `TaskSuspended` → 任务保持 `PAUSED`、attempt 退还、
  receipt `PAUSED`、清 runner）；等待正在运行的 handler 结束并记账；释放本引擎残留手动锁；关闭 SQLite 连接。
  暂停任务不会阻止关停，也不会丢 checkpoint。
- `shutdown(wait=False)`：仅停止调度并唤醒，最多等调度线程 0.5 s；不等待运行中的 handler、不强制释放其锁、
  不关闭连接（daemon 线程可能在进程退出时直接消失，DB 中 RUNNING 由下次 `start()` 恢复为 interrupted）。

## 7. 日志、工作目录、诊断与 CLI

- 日志追加写入 `job_logs`（自增 id 全局递增）。`get_logs(id, after=cursor, limit=N)` 返回 `id > after` 的行，
  可直接把最后一行 `id` 作为下一次 `after`；`get_logs_page` 返回 `{lines, next}` 对应 Web 契约
  `GET /api/jobs/{id}/logs?after=`。引擎自动记录提交、attempt 开始/结束、暂停/恢复、阻塞/放行、重试等事件。
- `cleanup_workdir(job_id, keep=False)`：校验 job id 格式（`[A-Za-z0-9][A-Za-z0-9_.-]{0,127}`）且任务存在；
  `keep=True` 不动文件返回 `False`；`RUNNING` 任务抛 `RuntimeError`；仅删除解析后父目录严格等于
  `<workspace>/jobs` 的 `<job_id>` 目录（越界/遍历 id 抛 `ValueError`，未知 id 抛 `KeyError`），不动 workspace 外、
  DB、锁文件或其他任务目录。不会自动清理。
- `diagnose_failure(job_or_id)`：综合 `error`、`blocked_reason`、receipts 的 error/traceback 与最近 200 条日志，
  按 `timeout / memory / license / lock / killed / connection` 中英文关键词匹配（license > memory > lock > killed >
  connection > timeout 作为同分优先级），返回并持久化：`category`（中文类别，如「任务超时」「内存不足」
  「许可证/授权问题」「资源锁冲突」「进程被终止/中断」「连接/RPC 失败」「未知错误」）、`code`、`advice`（中文建议）、
  `suggestions`（列表）、`matched`、`evidence`、`hardware`。该结果是关键词启发式诊断，不是根因证明。
- CLI（只读/控制自身 SQLite，不启动 worker 或任何求解器）：
  `python -m planarmag.studio.tasks --workspace <dir> list [--limit N --status S --kind K]`
  `show <id> [--logs N]`、`logs <id> [--after N --limit N]`、`pause|resume|cancel|retry|diagnose <id>`；
  成功输出 JSON（stdout），错误输出 `{"ok": false, "error": ...}`（stderr）并返回 1。

## 8. Web server 对接示例（主控）

```python
engine = TaskEngine(workspace / "jobs_engine", max_workers=1, resource_check=probe_resources)
for kind, fn in HANDLERS.items():       # workflow/optimize/femm_sweep/maxwell_case/plecs_window/report/validate
    engine.register_handler(kind, fn)
engine.start()
# POST /api/jobs        -> engine.submit(body["kind"], body.get("params") or {})
# GET  /api/jobs        -> engine.list_jobs(limit=...)
# GET  /api/jobs/{id}   -> {"job": engine.get_job(id), "logs": engine.get_logs(id, after=0)[-100:]}
# POST .../pause|resume|cancel -> getattr(engine, action)(id)
# GET  /api/jobs/{id}/logs?after= -> engine.get_logs_page(id, after=after, limit=...)
# 进程退出               -> engine.shutdown(wait=True)
```

## 9. 边界与已知限制

- 推荐每个 workspace 只运行一个活动 `TaskEngine`（Web server）。同进程多引擎并发 `submit`/锁互斥有测试覆盖，
  但新引擎 `start()` 会把数据库中所有既有 `RUNNING` 视为旧 runner 并标为 `BLOCKED(interrupted)`，因此不要让两个
  活动引擎同时消费同一 workspace。`submit` 的同键去重由 SQLite 事务保证，跨进程同时提交同键不会重复建任务。
- Python 线程无法被强杀：`timeout_s`/`cancel` 对不调用 ctx、不返回的 handler 只能先结算 job 状态（超时→`FAILED`/重试，
  取消在 handler 返回时生效）；该僵尸线程仍占用一个 worker 槽和已声明的资源锁，直到 handler 返回。真实求解器 handler
  应轮询 `ctx.should_cancel()`/`wait_if_paused()` 或周期性调用 `ctx.log/checkpoint`。
- 暂停、取消是协作式的；`timeout_s` 的最小实际粒度约为调度 tick（~30 ms）。
- 资源锁是可重入性为「否」的命名互斥，不提供公平队列/优先级；`job_locks` 表只作现状记录。
- `cleanup_workdir` 不删除数据库记录；需要保留证据时由调用方决定 `keep=True` 或归档。
- 所有测试均为合成 handler 的离线测试；未调用真实 FEMM/Maxwell/PLECS/KiCad、RPC 或网络。硬件 NOT_RELEASED。
