# 理论公式、单位、适用条件与局限（V0.1）

## 1. 铜电阻率温度修正（L0）

`rho(T) = rho20 * [1 + alpha20 * (T - 20°C)]`

- `rho20 = 1.724e-8 Ω·m`，`alpha20 = 3.93e-3 1/K`（退火铜工程取值）。
- 适用：常规温度范围的线性近似；未包含热循环、加工织构、表面粗糙度或焊料。
- 代码：`analytical.conductor.copper_resistivity`。

## 2. 趋肤深度（L0，背景）

`delta = sqrt(rho / (pi * f * mu0 * mu_r))`，`mu0 = 4π×10^-7 H/m`。

- 400 kHz、ρ=1.724e-8 Ω·m 时 delta ≈ 0.1045 mm。仅用于特征尺度比较；过孔直流电阻公式不含频率。
- 正弦磁通密度采用精确因子 `√2π = 4.4428829…`（`B_pk = V_rms/(√2π f N Ae)`），不再使用会带来约 0.065% 偏移的四舍五入常数 4.44。

## 3. 过孔孔壁直流（L0）

成品孔径 `d`，孔铜厚度 `t`，有效导电长度 `L_eff`：

- 孔壁截面积：`A = pi * t * (d + t)`（成品孔与外壁之间的环形面积；不含焊盘/塞孔/焊料）
- 单孔直流电阻：`R = rho(T) * L_eff / A`
- N 个并联、均流系数 `K_share = N * Σ(I_k^2) / I_total^2 ≥ 1`：
  `P_group = K_share * R * I_total^2 / N`；理想均流 `K_share=1`。
- 损耗预算 `P_budget` 下最少孔数（理想均流）：`N_min = ceil(R * I_total^2 / P_budget)`。
- 平均电流密度：`J_avg = (I_total/N) / A`。
- 给定 N 反推所需成品孔径：
  `R_allow = P_budget*N/(K_share*I_total^2)`，`d_req = rho*L_eff/(pi*t*R_allow) - t`。
- 适用：直流、直圆柱孔、均匀温度、理想或给定均流系数；不包含高频 AC、三维端接、热、焊料填充。

### BENCHMARK-001 校验

d=0.30 mm, t=25 µm, L=1.60 mm, ρ20=1.724e-8 Ω·m:
A = **0.0255254 mm²**；R = **1.08065 mΩ**。66.64 A、0.25 W → N_min=**20**（P=0.23995 W）；N=20 反推 d_req=**0.28694 mm**（0.25 mm 不足，0.30 mm 满足）。这些数值是教学假设，不是厂商参数。

## 4. 铜箔直流与宽度初选（L0）

- `A_f = w * t`；`R_dc = rho*l/(w*t)`；`J = I/(w*t)`；给定 `J_limit`：`w_req = |I|/(J_limit*t)`。
- 仅一维均匀直流近似；实际出线存在扩展/收缩与三维电流拥挤。

## 5. Dowell 1-D 箔片模型（L1）

设 `Delta = h/delta`，m 个相同箔片层，一维切向场：

```
F_R = Delta * [ (sinh(2D)+sin(2D))/(cosh(2D)-cos(2D))
              + (2/3)*(m^2 - 1) * (sinh(D)-sin(D))/(cosh(D)+cos(D)) ]
R_ac = F_R * R_dc ; P_ac = I_rms^2 * R_ac
```

多谐波：`P = Σ_h I_rms,h^2 * R_dc * F_R(h*f0)`。

**假设**：无限宽箔片、正弦稳态、均匀材料、切向 1-D 场。**不包含**：端接/过孔、三维边缘效应、气隙边缘场、磁芯损耗、绕组外部场、温度耦合、非线性。

### 层解析 1-D 箔片求解器

沿叠层逐层更新边界切向场 `H_k`：

- 大 Δ 渐近：`F_R → Δ[1 + (2/3)(m²−1)]`（Δ>20 时启用，避免溢出并保持连续）。
- 层解析模型必须以输入 `rho_ohm_m` 计算 R_dc（不再硬编码 ρ20）；`Delta ≈ 1, 15, 34, 76, 106` 等测试与闭式相对差 <1e-9。
- 层内复扩散方程：`H'' = gamma^2 H`，`gamma = sqrt(j*omega*mu*sigma)`；
- 边界条件：`H(0)=H_bottom`，`H(h)=H_top`；`H_top - H_bottom = I_layer / w`；
- 损耗：`P = (w/sigma) * ∫ |J(x)|^2 dx`，`J = gamma*(H_b*sinh(gamma x) + B*cosh(gamma x))`；
- 层序闭合条件：`Σ I_layer / w = 0`（安匝平衡/闭合磁窗）。
- 数值实现：指数缩放基函数（避免高 Δ 相消/溢出）+ 边界层加密复合 Gauss-Legendre 积分；层序须闭合磁窗且至少一层电流非零；当 m 个相同层 + 一个回流层时，与闭式 Dowell 的 F_R 相对差 < 1e-9（测试覆盖高穿透比与不同 ρ）。
- 用途：比较层序（如 PPPPSSSS vs PSPSPSPS）的邻近效应趋势；平行层电流分配未知时需外部给出每层电流。

## 6. 阻抗矩阵连接复现（文献方法，Xie 2026）

论文给定层阻抗矩阵 `Zcoil`（3×3）、源支路并联大电阻 `R_s = 1e9 Ω`：

```
Z = block_diag(Zcoil, R_s*I_2)
I = B^T (B Z B^T)^-1 (B U_s - B Z I_s)
P_coil = 0.5 * Re(I_L^H Zcoil I_L)     # 与论文报告毫瓦值一致的相量约定
```

- 论文的 `Zcoil`、`B1`、`B2`、`I_s` 见 `knowledge/reproduction.py`。
- 在复现中，源支路 1e9 Ω 的损耗不计入线圈损耗；若计入会得到约 2 GW，与论文报告不符。
- 论文正文方案 2 的打印电流三元组与自身 Zcoil/B2 不一致，已单独记录。该案例说明文献数据也需要一致性检查。

## 7. 物理驱动修正模型（L2，DC 2D）

```
R_dc_ideal(params) = rho(T)*L_inlet/(W*t) + R_via_single/N
K_geom = R_total_eff / R_total_ideal
R_total_eff = (P_sheet_FEMM + R_via_single * Σ I_k^2) / I_in^2
```

- `P_sheet_FEMM` 来自真实 FEMM 2D 电流场块积分；`I_k` 为各孔电极电流；`R_via_single` 为解析孔壁电阻。
- 学习模型只预测 `K_geom(features)`，不替代确定性公式；输出 `R_pred = R_ideal * K_pred`。
- 当前发布模型 v003：特征 `[inv_sqrt_n, log_n, staggered, n_rows, d_over_px, d_over_py, px_over_py, inlet_over_width]`，训练域参数 `n_rows∈{1,2,3}`、`n_cols∈{2,3,4}`、`px∈{1.0,1.4} mm`、`py∈{1.0,1.2} mm`；固定 `d=0.30 mm`、plating=25 µm、L=1.60 mm、inlet=3.0 mm、pad width=4.0 mm、copper=35 µm、temp=20°C。
- 适用域检查：对训练中恒定特征使用 `scale_floor = 0.05*max(|min|,|max|,1e-6)` 而非 `std=1.0`，明显偏离即判域外；`release_research_model` 要求 TEST 与未触碰 `VERIFY2` 域内覆盖率均 100%，且 R²≥0.75、MAPE≤5%、最大相对误差≤10%。超过此域必须回退真实仿真，不能用于 AC/热/制造放行。

## 8. 单位与数值注意

- FEMM 材料电导率输入单位为 S/m：铜需填 `58e6`（不是 58）；FEMM 的 2D planar `depth` 与几何长度使用同一长度单位。V0.1 适配器统一用 mm 建模、铜电阻率用 Ω·m、输出转化时小心 1e3/1e6 因子。
- FEMM `.fec` 电流场输出 `.anc`，不能使用磁学 `.fem` 后缀；ASCII 暂存路径后复制到 Unicode 工程目录。
- FEMM 点值返回的 Jx/Jy 为 A/m²，需确认单位后再换算（例如 mm² 下 1e6 A/m² = 1 A/mm²）。
