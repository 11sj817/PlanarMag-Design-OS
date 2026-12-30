# PM-DOS Studio V1 环境安装、启动与诊断

本页说明 Studio V1 **只读环境检查**后端（`src/planarmag/studio/environment.py`）的运行方式，以及 V1 Studio 启动器的当前状态。所有输出均为研究用途，硬件状态固定为 **`NOT_RELEASED`**，不构成制造、上电、绝缘或热认证。

## 1. 环境要求与安装

- Python **>= 3.11**（当前验证环境：Windows 11 / CPython 3.13.13）。
- 必需依赖（与 `pyproject.toml` 一致）：`numpy`、`scipy`、`pandas`、`matplotlib`、`pydantic>=2`、`jsonschema`、`PyMuPDF`、`requests`。
- 可选依赖：
  - ML：`scikit-learn`（`.[ml]` extra）、`xgboost`、`lightgbm`（后两者未在 extra 中声明，需要时单独安装）；
  - Office/报告：`python-docx`、`openpyxl`、`reportlab`（`.[report]` extra）；
  - FEMM 自动化：`pyfemm`（`.[femm]` extra）。
- 求解器（可选，环境检查只读探测，**不会自动启动**）：
  - Ansys Electronics Desktop（`ansysedt.exe`）+ PyAEDT（`ansys.aedt.core` / `pyaedt`）；
  - FEMM 4.2（`femm.exe`，常见目录 `D:\Tools\femm42\bin` 或 PATH）；
  - PLECS Standalone（`PLECS.exe`）；XML-RPC 端口 `127.0.0.1:1080`（仅 TCP 探测）；
  - KiCad 10 的 `kicad-cli`（PATH 或 `D:\kicad\KiCad\bin` 等常见目录）。

在项目根目录（`PlanarMag-Design-OS/`）的 Python 环境中安装：

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
python -m pip install -e .
# 可选：python -m pip install -e ".[ml]" ; python -m pip install -e ".[report]" ; python -m pip install -e ".[femm]"
# 可选：python -m pip install xgboost lightgbm
```

## 2. 运行环境检查

```powershell
# 人类可读中文报告（退出码：ERRORS=1，OK/WARNINGS=0）
python -m planarmag.studio.environment

# 完整 JSON（供 server / GUI / 自动化调用）
python -m planarmag.studio.environment --json

# 指定项目根目录（默认自动定位到仓库根）
python -m planarmag.studio.environment --root "C:\path\to\PlanarMag-Design-OS"
```

作为 Python API 调用：

```python
from planarmag.studio.environment import format_report, scan_environment

env = scan_environment()          # 或 scan_environment(root="...")
print(env["status"], env["hardware"])   # 例如 WARNINGS NOT_RELEASED
print(format_report(env))
```

按 `docs/v1/STUDIO_API_CONTRACT.md`，主控 server 的 `GET /api/environment` 应返回 `scan_environment()` 的结果（`GET /api/bootstrap` 的 `environment` 字段亦同）。

### 返回结构（`schema_version = "studio_environment_v1"`）

| 字段 | 含义 |
| --- | --- |
| `status` | `OK` / `WARNINGS` / `ERRORS`（由 `checks` 汇总：任一 `required=True` 的 `FAIL` → `ERRORS`；否则任一 `WARN`/`FAIL` → `WARNINGS`） |
| `hardware` | 固定 `NOT_RELEASED` |
| `scanned_at` / `scanned_at_utc` | UTC 扫描时间 |
| `root` / `root_exists` | 解析后的项目根与是否存在 |
| `python` | 版本、实现、可执行文件、平台、位数、虚拟环境信息 |
| `project` | `planarmag.__version__`、Studio 版本、`hardware` |
| `git` | 只读 `git`（设置 `GIT_OPTIONAL_LOCKS=0`）探测：`branch`、`head`、`head_short`、`worktree_entries`、`dirty`、`method`（`git`/`dotgit`）；失败不崩溃 |
| `dependencies` | `required`（8 个必需包）、`optional`（全部 6 个可选包）、`ml`、`office`；逐项 `version`、`installed`、`importable`（`importlib.metadata` + `find_spec`，不导入目标模块） |
| `solvers` | `pyaedt`、`ansysedt`、`femm`（含 `pyfemm`）、`plecs`（安装/进程/`port`）、`kicad`、`process_probe` |
| `resources` | 物理内存（`psutil` → Windows `GlobalMemoryStatusEx` → Unix `sysconf` 回退）、CPU 逻辑核、项目盘与临时盘空间 |
| `directories` | 关键目录/文件存在性；`v1_workspace`（同时在顶层提供别名） |
| `v1_workspace` | `artifacts/v1_studio` 的 `exists` / `is_dir` / `writable`（`os.access(W_OK)`，不写探测文件、不存在时不创建） |
| `versions` | 扁平版本字典（`python`、`planarmag`、`studio`、依赖、求解器、`kicad_cli`） |
| `checks` | `[{name, status: PASS/WARN/FAIL, detail, required}]` |
| `diagnostics` | 中文字符串列表：安装/运行建议与只读提示 |
| `check_counts` | `PASS` / `WARN` / `FAIL` / `total` 计数 |

## 3. 状态与诊断含义

- **必需项**（`required=true`）：Python 版本、8 个必需依赖（`pydantic` 需 `>=2`）、`datasets`/`artifacts`/`projects` 目录、`pyproject.toml`、`README.md`。缺失 → `FAIL` → 总状态 `ERRORS`。
- **可选项**（`required=false`）：6 个可选依赖、求解器及其进程/端口、项目/临时磁盘空间、Git、关键可选文件、`src/planarmag/studio/static` 等。缺失或探测失败 → `WARN` 中文诊断，不使总状态变为 `ERRORS`。
- **资源阈值**：可用物理内存 `< 5.0 GiB` 或项目盘/临时盘可用空间 `< 5.0 GiB` 时给出 `WARN`（5 GiB 内存门槛与项目 V0.1.8 Maxwell 3D 重型任务规划门槛一致）。
- 常见处理：
  - 缺必需/可选包：按 `diagnostics` 中给出的 `python -m pip install <包>` 命令安装（或 `python -m pip install -e .`）。
  - `solver_pyfemm` 为 `WARN` 且提示“有发行版元数据但模块不可导入”：说明 `pyfemm` 安装不完整，请重新安装并检查 FEMM 路径。
  - 缺 `ansysedt.exe`：安装 Ansys Electronics Desktop，或设置 `ANSYSEM_ROOT*` / `AWP_ROOT*` 环境变量。
  - 缺 `femm.exe` / `kicad-cli`：安装对应工具并加入 PATH，或放到脚本检查的常见安装目录。
  - 端口 1080 未监听：如需 PLECS 联调，请手动在 PLECS 中开启 XML-RPC 服务；本检查**不会**启动 PLECS 或发送 RPC。
  - 内存/磁盘不足：关闭占用内存的程序、清理临时文件；**不要**终止他人正在运行的 AEDT/FEMM/PLECS 进程。
  - V1 工作区不可写或不存在：由主控/用户创建 `artifacts/v1_studio` 并授予写权限；检查本身不会创建目录或写文件。

## 4. V1 Studio 启动器

截至本文件编写时（2026-12-30，基线 `main@7ae4939`），主控已在 `src/planarmag/studio/` 建立应用层包与 `docs/v1/STUDIO_API_CONTRACT.md`，但**仓库内尚未包含 `server.py` / 可执行的 V1 Studio 启动器**，因此不能声称启动器已可运行。

启动器由主控交付后，请以其说明为准；按 API 契约，服务默认监听 `http://127.0.0.1:8765`，启动前可先运行上面的环境检查命令确认状态。若主控采用模块入口，对应命令形如 `python -m planarmag.studio.server`（**仅当该模块实际存在时可用**）。

## 5. 只读与安全边界

- 检查不启动/终止任何求解器或许可服务，不调用 PLECS XML-RPC，不读写注册表/首选项，不写探测文件。
- 只读子进程仅限：`git -C <root> rev-parse/status`（`GIT_OPTIONAL_LOCKS=0`）、`tasklist`（或 POSIX `ps`）、`kicad-cli version`。
- 端口探测仅 `socket.connect_ex(("127.0.0.1", 1080))`（超时 0.25 s），不发送任何字节。
- 不输出环境变量全量，也不回显 token/代理值；仅使用 `ANSYSEM_ROOT*` 等安装根定位求解器路径。

## 6. 离线测试

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
python -m unittest tests.test_studio_environment -v
# 或：python -m unittest discover -s tests -p "test_studio_environment.py" -v
```

测试覆盖真实扫描结构/状态与 JSON 可序列化、缺失必需/可选依赖、`pydantic<2`、低内存与内存回退、缺失求解器、运行中进程/端口、TCP 探测无载荷、工作区可写性与不自动创建、异常隔离、敏感环境变量不回显以及 CLI/报告格式；不需要网络或求解器。
