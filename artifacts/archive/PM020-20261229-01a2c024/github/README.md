# PM-DOS V0.2.0 R12 数据恢复

实验基线 PM020-20261229-01a2c024 和加密专项 PM020-BAND-400-01a2c024。归档保存 6,768 个文件，原始长度合计 19,205,707,161 字节。72 个 ZIP 共 9,997,652,790 字节。完整快照包含本机 V0.2.0 的工作树内容及求解数据，GitHub 自动生成的源码压缩包对应归档基点 7ae4939。

[私有数据归档](https://github.com/11sj817/PlanarMag-Design-OS/releases/tag/data-pm020-r12-20261229-01a2c024)

## 在清理后的原工程中恢复

在工程根目录运行，使用 Python 3.13、requests 和具有该私有仓库读权限的 Git 凭据。脚本逐包校验 SHA-256，只写入缺失文件。如果同名文件内容不同，请保留现场，使用下面的独立目录恢复。

~~~powershell
python artifacts/archive/PM020-20261229-01a2c024/github/restore_pm020.py --github
python artifacts/archive/PM020-20261229-01a2c024/github/restore_pm020.py --check
python scripts/audit_experiment020.py
~~~

默认范围为首轮与试跑的 53 个 Maxwell 结果目录，共 1,567 个文件，14,229,298,537 字节。下载量约 7.81 GB，请预留 15 GB 磁盘空间。中断后重复相同命令即可补齐。只需单例时可在首条命令末尾添加 `--case bare.axial.0.fine`。重建首轮报告需要全部端接算例。仅检查时，退出码 0 表示选定范围文件和哈希一致，1 表示有缺项，2 表示有冲突或其他错误。

最新 400 kHz 专项及其原生文件保留在本机。该专项可使用以下命令独立回读。

~~~powershell
python scripts/audit_experiment020.py --config projects/EXPERIMENT-020/band400.json
~~~

## 在另一个目录恢复清理前的完整快照

将私有归档附件中的 `restore_pm020.py` 和 `PM020-R12-index.json` 放在同一目录，在该目录中执行。示例目标为 D 盘的独立空目录，需预留约 20 GB。

~~~powershell
python restore_pm020.py --all --github --to D:/PM020-R12
python restore_pm020.py --all --check --to D:/PM020-R12
~~~

也可以先下载全部 72 个 ZIP 到同一目录，保留原文件名。离线恢复使用 Python 标准库。

~~~powershell
python restore_pm020.py --all --from-dir D:/PM020-packages --to D:/PM020-R12
~~~

每个 ZIP 都是独立压缩包，内部路径相对于工程根目录。PM020-project-01.zip 保存源码、配置、模型、报告、数据库和回执。PM020-evidence- 前缀保存场数据与保留的原生结果，PM020-history- 前缀保存清理范围内的历史结果。ZIP 与文件的映射和逐件校验值见同目录索引。

## 校验依据

- 原始清单 artifacts/DELIVERY_MANIFEST.json 的 SHA-256 为 d2d0a86f9f239165be914f294a1118359956a9fc0448a7f1dd96e86450718bbf，覆盖 5,997 个交付文件。额外归档了历史快照、清单本身、回执及求解器临时格式的原始成员。排除五个运行锁及 Git 内部目录。
- PM020-R12-index.json 的 SHA-256 为 69df97758d3812186f4e4333f42443294144be0c0393af760e43b0e49c168afb。
- restore_pm020.py 的 SHA-256 为 8db309a146da215992b08944a366ad675eb00a63687d1f04c3e92bd49cda5988。
- 400 kHz 电气量通过，局部峰值电流密度超限。研究状态 PARTIAL。实测 0 条，硬件 NOT_RELEASED。
