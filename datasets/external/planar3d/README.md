# datasets/external/planar3d — 平面绕组 / 平面变压器公开数值参考（v015）

> 本目录只收录许可证清晰（MIT / Apache-2.0）、固定 commit、可追溯的小型公开数值参考数据。
> 由 `scripts/harvest_planar3d_data_v015.py` 生成；主清单：`datasets/external/planar3d_benchmarks_v015.json`；
> 调研文档：`docs/research/github_planar3d_data_v015.md`；离线测试：`python -m unittest tests.test_external_planar3d_data -v`。
> 生成时间（UTC）：`2026-12-28T12:39:44Z`。

## 1. 来源与许可

| 仓库 | 固定 commit | 许可证 | 本地保留文件 | 用途 |
|---|---|---|---|---|
| [johnatmorlock/kicad-pcb-magnetics](https://github.com/johnatmorlock/kicad-pcb-magnetics) | `208a79489a2ba72296f2033d8a19f99e55ad7ccf` | MIT | `licenses/kicad-pcb-magnetics-LICENSE.md`、`sources/kicad-pcb-magnetics/*` | 16 个 8 层 2 oz PCB 平面螺旋的 FastHenry 3.0.1 vs 解析模型（L、R_dc+via、100 kHz/1 MHz/5 MHz R_ac）；35 行 P55–P70 MHz 验证表；6 条公开发表平面变压器/螺旋参考（EPC9149/EPC9174、Ouyang 2012、2L 20 mm 螺旋） |
| [woutershans/FBW-open](https://github.com/woutershans/FBW-open) | `252c7c85dabcaf6904393ac2c2ddeb6680109f31` | MIT | `licenses/FBW-open-LICENSE.md`、`sources/FBW-open/*` | ANSYS Maxwell SolidLoss 扫频（0.2–10000 kHz × 1–6 oz，FBW vs INT 各 858 行，原始 `.tab` + 选取点）；Litz 线 LCR 测量未收录 |
| [jonahsaunders/litzgen](https://github.com/jonahsaunders/litzgen) | `12712b55060f1d835db7b7953a0fc86cc16aa7dc` | MIT | `licenses/litzgen-LICENSE.md`、`sources/litzgen/DESIGN.md`、`sources/litzgen/paper_coil.json` | 160 mm 5 匝 4×4 股 PCB Litz 线圈：实测/HFSS/LitzGen 的 L、ESR、Q（6.78 MHz）与 6.4→7.2 MHz ESR 频带；单过孔桶阻模型值 0.83 mΩ |
| [ansys/ansys-pyetk](https://github.com/ansys/ansys-pyetk) | `d513c9630a547163a020e1fd29aa022741de2873` | Apache-2.0 | `licenses/ansys-pyetk-LICENSE.md`、`sources/ansys-pyetk/{EP,EI,RM}_planar_rectangular.json` | PyETK 平面变压器 Maxwell 3D 输入配置（EP20/EI14/RM12；8/8/15 层；1 kHz–1 MHz 扫频）；EI 绕组体积单测断言值 28.413999191615822（单位未明示） |

## 2. 文件清单与 SHA-256

| 文件（相对 `datasets/external/`） | 字节 | SHA-256 |
|---|---:|---|
| `planar3d/licenses/FBW-open-LICENSE.md` | 1069 | `8d5fc49519e39152505561e0551c6a88db3bec11511161be437ada5a98a6a15f` |
| `planar3d/licenses/ansys-pyetk-LICENSE.md` | 11388 | `8d7da2b2d97ac13d64af8a03f296204fe7c0ee771075b4abf0f44e613e001550` |
| `planar3d/licenses/kicad-pcb-magnetics-LICENSE.md` | 1070 | `e5b91d665be31a4dc00ddb339a70d518f1a3138e408d99ccc005abdbcee3fd35` |
| `planar3d/licenses/litzgen-LICENSE.md` | 1071 | `aa4e2015ceae60f505a6154114d9ea8f2155c1e98b945fbec5b0644ce62deb3a` |
| `planar3d/sources/FBW-open/ansys_fr_vs_freq_fbw.tab` | 30368 | `28bda646353182b808053436adf2d4efd58626f233f46921172360e786c080f5` |
| `planar3d/sources/FBW-open/ansys_fr_vs_freq_int.tab` | 30388 | `81b4cdeeafb10fae83f9f853d19bee8b9f337dab046359a39e68a5c6f3cabb0e` |
| `planar3d/sources/FBW-open/data_README.md` | 3808 | `2a5913d6e3f8aa43c6b5f05eb48b5029e6219b483a0ce19b5bd167a9b4ccb298` |
| `planar3d/sources/ansys-pyetk/EI_planar_rectangular.json` | 15453 | `03c03ec8fa8bfc0d4dd9a90cf479ff922ae7f3231023ba13044fc9d70af2349a` |
| `planar3d/sources/ansys-pyetk/EP_planar_rectangular.json` | 13424 | `21adb56fd601a2a5ddef48c79f5cde6734fd132ae27781c1657e4c5ff5d36b3a` |
| `planar3d/sources/ansys-pyetk/RM_planar_rectangular.json` | 20299 | `abc761ac47474dc60411fbb84631b1de518706572b8fb0a0dd123218f1062e20` |
| `planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_README.md` | 5701 | `2043dc36508fba46725626d6803aaae3939303ccb448e83ec6e4610f79760d65` |
| `planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_cases.json` | 5573 | `6b411ced0ecbd42c917932535184693576ef4011b8a7ac928bfdc7957abe1c7d` |
| `planar3d/sources/kicad-pcb-magnetics/jlcpcb_8l_fasthenry_results.json` | 104366 | `f9773bdc607a016154f5858726085720d7749cc488f4bf7cc5c3b8cb553a6f21` |
| `planar3d/sources/kicad-pcb-magnetics/p66_p70_mhz_validation_README.md` | 9857 | `c21f68e6069057c7735498fa1542436cc3be18245b4ad1187e211868447029b2` |
| `planar3d/sources/kicad-pcb-magnetics/p66_p70_mhz_validation_results.json` | 29117 | `9759a89eb1963524491032f23943153cf2c85f4747a83efa11215da13872e24d` |
| `planar3d/sources/litzgen/DESIGN.md` | 13968 | `19e83cd21ed748d2524f70b8c6c0f51fb1474c6b4747fbf33dbc306b0c3c9365` |
| `planar3d/sources/litzgen/paper_coil.json` | 2702 | `1671ace48c848bf19ce32d732f1da4e246108002920593ce16baf7bf964e818a` |

以上条目不含本 `README.md`（共 17 个文件、299622 字节）；本 README 自身的大小、SHA-256 以及 `planar3d/` 合计值见主清单 `planar3d_benchmarks_v015.json` 的 `local_files` / `local_total_bytes`。主清单另计，总大小仍远低于 1 MB；单个文件均 < 200 KB。

## 3. 校验器说明

- `sources/FBW-open/ansys_fr_vs_freq_fbw.tab` 与 `ansys_fr_vs_freq_int.tab` 是逐字保留的上游 ASCII `.tab` 原始表；按 `datasets/SCHEMA.md` 它们不是 JSON 数据文件，`scripts/validate_datasets.py` 会报 2 条 `unsupported_file_type` WARN（不 FAIL，文件在 `skipped.other_files` 中列出）。表中数值已在主清单 `cases` 中按精确网格点结构化（每文件 858 行 = 6 个铜重 × 143 个频点；清单收录每铜重的 0.2/≈100/1000/10000 kHz 共 48 个点），并由离线测试重新解析核对。
- `.md` 文件（LICENSE、上游 README/DESIGN 文档、本 README）被校验器作为文档跳过（`documentation_files`），不解析；其余 `.json` 文件全部为带 provenance 的包装对象或主清单。
- 包装对象（`pmdos-external-provenance-wrapper-v015`）：`records[0]` 为上游 JSON 对象原样（语义不变），顶层含 `source_repo`/`source_url`/`upstream_url`/`source_path`/`commit`/`license`/`license_file`/`usage`/`retrieved_at`/`upstream_bytes`/`upstream_sha256`/`upstream_canonical_sha256`/`status`。

## 4. 必读限制

- All cases are UNVERIFIED_EXTERNAL_REFERENCE: third-party numbers quoted from repositories, not reproduced by PM-DOS (no FEM/PEEC/HFSS/FastHenry solver was run).
- Several values are secondary transcriptions from papers or vendor documents (P55-P70 rows, EPC9149/EPC9174, Ouyang 2012, Kale & Wicht WPTCE 2026 via litzgen docs); the original papers/documents were not re-read in this task.
- No qualifying MIT/Apache-2.0/BSD PCB-via 3D FEM or measured via numeric dataset was found; planar3d contains no direct via current-crowding validation data.
- FBW-open ANSYS tables document only oz / frequency / SolidLoss; excitation, stackup and solver dimensionality are not stated in the data README.
- kicad-pcb-magnetics FastHenry values are 3D PEEC (not FEM) for air-core PCB spirals; the repo README and results.json meta disagree on dielectric gaps (180/120/... vs 130/260/... um).
- litzgen values combine paper measurements, HFSS and a third-party model for a 4-layer PCB Litz coil with 944 microvias - not a standard foil/sheet planar winding coupon.
- Copper/material conventions differ between sources (e.g. rho=1.7241e-8 ohm*m at 20 C in kicad-pcb-magnetics; 1.724e-8/3.93e-3 in FBW design.py; PyETK copper 58 MS/m); align explicitly before comparison.
- Datasets do not authorize hardware fabrication or release; hardware remains NOT_RELEASED.

## 5. 复现

```powershell
python scripts/harvest_planar3d_data_v015.py
python -m unittest tests.test_external_planar3d_data -v
python scripts/validate_datasets.py
```

脚本只访问 `raw.githubusercontent.com` 的固定 commit URL，并校验记录的 SHA-256 与字节数；任何不匹配即中止且不写输出。
