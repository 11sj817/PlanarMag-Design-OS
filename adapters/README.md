# Adapters

外部工具适配器位于此处或 `src/planarmag/solvers/`、`src/planarmag/eda/` 中。原则：

- 不改动已有 EDA/CAE 工具和用户工程；只调用、读取、写入本项目输出目录。
- 运行必须记录工具版本、输入/输出哈希与真实错误；失败不伪造。
- 当前状态：
  - `solvers/femm/`：真实 2D 电流场适配器（DC，已运行）。
  - `solvers/maxwell/`：仅接口探测；`maxwell/maxwell_via_scaffold_UNVERIFIED.py` 是未验证脚手架，不参与任何结果。
  - `solvers/plecs/`：仅接口探测/只读模型头解析，未执行仿真。
  - `kicad/build_via_array_board.py`：用 KiCad 自带 Python/pcbnew 无界面生成研究用 via-array coupon，带 `RESEARCH COUPON - NOT FOR FABRICATION` 标注；不是制造发布。
