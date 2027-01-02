# 双向电磁热耦合的原场归档与回读

在 Maxwell 与 Icepak 的逐轮研究中，电磁场和热场常各有一份原场 ZIP。项目可以保留一套已校验的备份卷，在本地只常驻小表、工程和可视化文件。脚本 [restore_archived_fields.py](../../scripts/restore_archived_fields.py) 提供按轮次校验与提取功能。它只读本地文件，不启动求解器，也不执行清理。

## 使用条件

- 使用 Python 3.11 或更高版本。代码仅依赖标准库。ZIP 压缩方式须受当前解释器支持。
- 每行指向外层卷中的一个完整 ZIP 成员。跨卷分块、内容去重引用和重启目录需用原备份工具另行还原。
- 在可信的本地目录中使用，操作期间暂停对归档和目标目录的写入。恢复目标和原始卷使用互不包含的目录，目标文件系统需支持硬链接。最终文件是独立副本，临时文件与最终文件仅在发布时短暂共享数据。
- 原始场、实验清单、项目标识和本机路径保留在研究环境。仓库中只提供工具、说明和动态生成的合成测试。

## CSV 约定

清单采用 UTF-8，可带 BOM。第一行严格使用以下顺序。

```csv
cycle,kind,volume,member,relative_path,bytes,sha256
```

| 字段 | 说明 |
| --- | --- |
| cycle | 从 1 开始的热轮次。每份清单只描述一个算例 |
| kind | em 表示电磁场，thermal 表示热场 |
| volume | 备份卷文件名，位于指定的卷目录内 |
| member | 外层 ZIP 中的完整成员路径，使用正斜杠 |
| relative_path | 相对输出目录的 ZIP 路径，使用正斜杠 |
| bytes | 内层 ZIP 文件自身的字节数 |
| sha256 | 内层 ZIP 文件的 64 位小写十六进制 SHA-256，取自可信原始记录 |

## 回读和恢复

以下路径均为示例。先省略输出目录，核对清单中每个归档成员的实际字节数及摘要。

```sh
python -I -B scripts/restore_archived_fields.py --manifest local/fields.csv --volumes local/volumes
```

只取第一轮热场时传入两个筛选条件。去掉两个筛选条件即可处理清单的全部轮次。

```sh
python -I -B scripts/restore_archived_fields.py --manifest local/fields.csv --volumes local/volumes --out local/recovered --cycle 1 --kind thermal
```

- verified 表示实际读取了卷内成员并与摘要比对。existing 表示目标文件已与清单一致，本次跳过对应卷内成员。需要核验卷本身时省略 --out。
- restored 表示已核对临时文件后发布到目标路径。遇到冲突不会覆盖，操作逐文件生效，出现错误时先前已成功的文件保留。
- 成功返回 0，数据或读取错误返回 1，命令行参数错误返回 2。检查范围为所选 ZIP 的字节一致性。它不判断 ZIP 内数据的物理有效性、网格独立性、软件兼容性或硬件放行。

## 数据口径与留存

建议按算例和热轮次分别保存电磁侧导出、热端接收、映射热源和冷却介质吸热。节点峰温和单元峰温应标注各自位置。重启元数据、原始工程和同名结果目录各有用途，文件名近似不足以判断冗余。释放展开副本前，先核对独立备份，再把待清理项恢复到空目录，逐项比对并检查使用中的文件。追溯表保留卷名、成员路径、目标路径和摘要。

离线测试可在仓库根目录运行，覆盖冲突拒绝、过滤、重复执行、损坏数据和缺失成员。

```sh
python -I -B tests/test_restore_archived_fields.py -v
```
