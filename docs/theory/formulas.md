# 理论公式、单位、适用条件与局限（V0.1.2）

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

### N=20 非均流损耗与耦合孔壁电阻（V0.1.2，L2 DC 2D）

- 逐孔电流形状因子：`S = N * Σ I_k^2 / I_total^2 >= 1`。给定 1 A 求解电流、目标有效值 `I_target=66.64 A` 时，线性直流标度只缩放电流：
  `P_barrel(I_target) = R_single * Σ (I_k * I_target/I_solve)^2 = R_single * I_target^2 * S / N`。
  20°C→60°C 用 `rho(T)` 线性模型缩放（耦合网络中片层与孔壁同时乘同一 `rho(T)`，无量纲电流分配不变）。
- 旧 adapter / 12 布局 LAYOUT_SCAN 数据集把每个孔设为固定 0 V 电极，求解后再解析附加 `R_b`。这相当于只优化片层损耗、忽略孔壁压降对电流分配的反馈，因此给出**偏高的总损耗/电流集中上界**，不是真实耦合解。
- 耦合原型 `solvers/femm/coupled.py`：将入口(0)与 N 个孔作为端口，逐端口施加 1 V（其余 0 V）做 `N+1` 次 FEMM 求解，得到端口导纳矩阵 `G`（端口电压→注入片层电流）。每个孔经恒定集中电阻 `R_b(T)` 接到公共 0 V：`v_k = R_b I_k`，求解
  `(I_N + G_vv * diag(R_b)) I = -G_vi V_in`，总电流平衡 `I_total = G_ii V_in + G_iv * diag(R_b) I`。
  片层损耗 `P_sheet = V_in I_total - Σ R_b I_k^2`，孔壁损耗 `P_barrel = Σ R_b I_k^2`，总有效电阻 `R_total = V_in / I_total`；数值上对总功率、KCL、非负性、直接 FEMM 复验（入口定流+孔固定为耦合电位）做检查。
- 3×3 对比：固定 0 V 的 `K_geom,total=1.3907, S=2.5258`；耦合 `1.1143, 1.1106`（旧模型高估约 19.9%）。N=20 两代表布局见 `artifacts/benchmark-001/n20_coupled_loss_summary.json`；仍为 DC 0 Hz 2-D、等温、集总 R_b，无 AC/3-D/热反馈。
- 给定 `S` 不变假设的所需孔数 `N_min = ceil(N * P_barrel(N) / P_budget)` 只是教学灵敏度；S 随 N、布局变化，不得当最终设计规则。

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
- 当前发布模型 v003：特征 `[inv_sqrt_n, log_n, staggered, n_rows, d_over_px, d_over_py, px_over_py, inlet_over_width]`，训练域参数 `n_rows∈{1,2,3}`、`n_cols∈{2,3,4}`、`px∈{1.0,1.4} mm`、`py∈{1.0,1.2} mm`；固定 `d=0.30 mm`、plating=25 µm、L=1.60 mm、inlet=3.0 mm、pad width=4.0 mm、copper=35 µm、temp=20°C。模型目标 K_geom 基于旧固定 0 V 电极数据集。
- 适用域检查（V0.1.2）：对训练中恒定特征使用 `scale_floor = 0.05*max(|min|,|max|,1e-6)` 而非 `std=1.0`，明显偏离即判域外；**并联合检查原始参数域**（`n_rows, n_cols, pitch_x_mm, pitch_y_mm, finished_diameter_mm, plating_um, barrel_length_mm, inlet_length_mm, pad_width_mm, edge_margin_mm, copper_thickness_um, temp_c` 的训练 min/max，容差 1e-9）。改变任一原始参数超出范围即 `in_domain=False`，即使 8 维特征不变（例如 plating 25→18 µm、barrel 1.6→2.4 mm、copper 35→70 µm、temp 20→60°C）。
- `release_research_model` 要求 TEST 与未触碰 `VERIFY2` 域内覆盖率均 100%，且 R²≥0.75、MAPE≤5%、最大相对误差≤10%，两集群组/sample 与训练不重叠且无物理重复设计。超过此域必须回退真实仿真，不能用于 AC/热/耦合/制造放行。
- 最新真实数据（V0.1.2 重建）：TEST n=4 R²=0.99856、MAPE=0.2276%、max rel=0.366%；VERIFY2（5 个独立 `r3_staggered` 参数点，无重复）R²=0.98919、MAPE=0.5954%、max rel=1.093%，5/5 域内。v002（VERIFY-A 域内 0/5）保持 `CANDIDATE`。

## 8. 单位与数值注意

- FEMM 材料电导率输入单位为 S/m：铜需填 `58e6`（不是 58）；FEMM 的 2D planar `depth` 与几何长度使用同一长度单位。V0.1 适配器统一用 mm 建模、铜电阻率用 Ω·m、输出转化时小心 1e3/1e6 因子。
- FEMM `.fec` 电流场输出 `.anc`，不能使用磁学 `.fem` 后缀；ASCII 暂存路径后复制到 Unicode 工程目录。
- FEMM 点值返回的 Jx/Jy 为 A/m²，需确认单位后再换算（例如 mm² 下 1e6 A/m² = 1 A/mm²）。

## 9. 磁芯损耗基础（L0 数值工具，`analytical/core_loss.py`）

- 经典 Steinmetz：`P_v [W/m^3] = k * f_hz^alpha * B_pk_t^beta`，`k` 必须按 Hz/T/W/m³ 约定；kHz/mT 表值不能直接代入。`B_pk=0` 返回 0。
- 分段线性周期 B(t) 的 iGSE：`p_v(t) = k_i * |dB/dt|^alpha * ΔB^(beta-alpha)`，`ΔB=B_max-B_min` 为整个闭合周期峰峰值；要求 `beta>=alpha`、首尾 B 闭合（相对容差 1e-9）、时间严格递增。`k_i` 采用正弦一致归一化：
  `k_i = k*(2π)^(1-alpha)*2^(alpha-beta)/I_alpha`，`I_alpha = 2√π Γ((alpha+1)/2)/Γ((alpha+2)/2)`；纯正弦下与经典 Steinmetz 等价。
- `fit_steinmetz` 对 `ln P_v = ln k + alpha ln f + beta ln B` 做最小二乘，要求正样本、`f`/`B` 对数空间不共线，返回 k/alpha/beta、R²、残差；**不提供材料参数库/置信区间/温度或偏磁修正**，工程使用需真实实测材料数据。
- 局限：iGSE 为经验模型，不含 DC 偏磁对磁导率/回线损耗、温度、饱和、小回线/弛豫。当前仅合成参数测试通过，未接入变压器总损耗/热模型。

## 10. 矩形平面螺旋几何（L0 几何，`geometry/spiral.py`）

- 均匀节距矩形螺旋：`pitch = track_width_m + spacing_m`；中心线为从内端到外端的开口折线；`inner_width_m × inner_length_m` 是居中矩形禁布内窗。`turns=1` 为开口 C 形环。
- 支持 `square`（90° 斜接）与 `chamfer`（45° 直切，`chamfer_m` 为切角边长）；倒角时整体外扩 `d = chamfer_m - (track_width_m/2)*(2-√2)` 以保持内窗无铜。多边形面积和 = `track_width_m × centerline_length_m`（数值验证）。
- 中心线长度 `L` 与理想直流电阻 `R_dc = rho(T)*L/(track_width_m*copper_thickness_m)`；**不含**端接、过孔、接触电阻、电流拥挤/交流效应、蚀刻偏差；铜多边形为 2D 平面近似，不是 KiCad DRC/耐压/工艺签核。`spacing_m=0` 仅保证不重叠，不提供电气隔离。
