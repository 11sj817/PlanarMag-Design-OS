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

## 11. 交流箔片解析参考与 V0.1.3 AC/3D 数据口径

### 11.1 一维薄板精确解（`analytical/eddy.py`，符号约定 `exp(+jωt)`）

- 趋肤深度 `δ = sqrt(ρ/(π f μ0 μr))`，穿透比 `Δ = h/δ`，`z = (1+j)Δ`。
- 单面场（背面 H=0、正面 H=K；与 Dowell m=1 一致）：`F_R = Re[z·coth(z)] = Δ(sinh2Δ+sin2Δ)/(cosh2Δ−cos2Δ)`；高频 `→ Δ`；`Z_square = (ρ/h)·z·coth(z)`（Ω/square）。
- 孤立铜板两侧对称场（H=±K/2）：`F_R = Re[(z/2)·coth(z/2)]`；高频 `→ Δ/2`。比较 Maxwell/FEMM 时必须先确认模型磁场边界条件，不能混用两条参考。
- DC 电阻 `R_dc = ρL/(Wh)`；模块仅一维、均匀、线性、正弦稳态，无端部/过孔/边缘场。

### 11.2 FEMM 2-D AC 磁学探针（`solvers/femm/ac_probe.py`）

- API 约定（本机 FEMM 4.2 实测）：`newdocument(0)`；`mi_probdef(freq_hz, "millimeters", "planar", precision, depth_mm, minangle, acsolver)`；铜电导率在 `mi_addmaterial(..., Cduct=...)` 中单位为 **MS/m**（铜约 58.0046）；串联电路 `mi_addcircprop(name, i_peak, 1)` + `mi_setblockprop(..., circuit, turns=1)`；`mo_getcircuitproperties()` 返回复数 `[I, V, flux linkage]`；频域下 `mo_blockintegral(4)` 为时间平均损耗 `0.5·Re(V I*)`（峰值电流约定），0 Hz 为 `I²R`。
- 实测（10×0.5 mm 铜箔，深度 1 m，ρ=1.724e-8 Ω·m，1 A 峰值）：R_dc=3.448 mΩ；100 kHz R_ac=6.6219 mΩ（R_ac/R_dc=1.9205）；400 kHz R_ac=12.7801 mΩ（R_ac/R_dc=3.7065）；400 kHz 粗/细铜网格差 0.408%。结果落在双面对称 1-D 与单面 Dowell m=1 之间，差异来自有限宽 2-D 边缘电流拥挤；仅单铜箔 2-D 探针，无端接/过孔/磁芯，不是生产级 AC 模型。

### 11.3 Maxwell 3D EddyCurrent（AEDT 2026 R1 + PyAEDT 1.9.0，`artifacts/maxwell_v012/`）

- 运行期 `solution_type="EddyCurrent"` 返回 `AC Magnetic`；端面 `Current` 端子须位于 Region 边界（±X 零偏移），1 A 峰值相量、损耗为时间平均 → `R_ac = 2·SolidLoss/I_peak²`；PyAEDT `get_solution_data("SolidLoss")` 显示值为 **mW**，权威原始量为 `*.sd` 的 `SL(<W>)`。
- 模型 A 单铜板 20×5×0.5 mm（孤立、双面场参考 `Re[(z/2)coth(z/2)]`）：1/10/100/400 kHz 的 R_ac/R_dc=1.0010/1.0732/1.6933/3.3372，对 1-D 误差 +0.10/+7.12/+44.86/+41.69%。长度加倍控制仅 −1.0%，表明超差主要是 5 mm 有限宽度 3-D 边缘电流拥挤（导出 B 场未做，属推断）；约 2–3% 网格敏感度；状态 `UNVERIFIED_LIVE`（20% 最高频后验失败）。
- 模型 B 两片 20×5×0.5 mm、0.2 mm 真空隙、反向 1 A 峰值（近似单面场 Dowell m=1）：100/400 kHz 每片 R_ac/R_dc=1.8969/4.1829，偏差 −19.46%/−12.57%；运行后验 20% 容差内通过（`VERIFIED_LIVE`），但独立校验默认 15% 阈值会 FAIL 19.46% 点；不得只报一个阈值。
- 独立校验器阈值：DC/低频相对误差 ≤5%，损耗-R_ac 一致性 ≤2%，R_ac 非随频率下降（0.5% 容差），1-D slab 相对误差 ≤15%（默认；可 `--slab-tolerance 0.20` 对齐运行后验）；没有证据自称 VERIFIED 会判 FAIL。

### 11.4 耦合 N=20 全部布局与网格

- 全部 12 个布局（DC 0 Hz 2-D，集总 R_b）：S=1.2145–1.5036，K_geom,total=1.1468–1.3287，66.64 A RMS/20°C 孔壁损耗 0.2914–0.3608 W，0/12 满足 0.25 W；固定 S 的 N_min=24–29；旧固定 0 V 上界为 0.793–1.086 W（高估 K_geom 约 20–25%）。
- 最佳布局两档耦合网格（0.15 mm/12° vs 0.10 mm/6°）：节点 6209→9553、单元 12185→18832，S/K_geom 相对变化 0.011–0.019%（≤2%）；仅此一个布局两档，不是完整收敛外推。

### 11.5 磁芯 Steinmetz 数据集边界

- `datasets/core_loss/steinmetz_parameters_v013.jsonl` 含 41 条厂商来源参数（10 种铁氧体）；Ferroxcube 的 `Cm` 换算为 `k_SI(T)=Cm·(ct2T²−ct1T+ct0)`（`Pv[mW/cm³]=Cm·f[Hz]^x·B[T]^y·(ct2T²−ct1T+ct0)/1000`），TDK N87 MDT 仅报 `Pvsin, α, β`，`k` 为工具公式反推并明确标注。不同温度/频率范围/版本不能混用；部分材料（如 3C90 工作簿与旧规格书）存在明显差异，使用前必须逐条复核，不能直接当设计库。

## 12. V0.1.4 交叉验证与扩展数据口径

### 12.1 Maxwell 3-D vs FEMM 2-D AC（同截面交叉验证）

- 同一 5×0.5 mm 铜截面、1 A 峰值、ρ=1.724e-8 Ω·m：100 kHz FEMM 2-D `R_ac/R_dc=1.7628` vs Maxwell 3-D `1.6933`（FEMM 高 +4.11%）；400 kHz FEMM `3.3494` vs Maxwell `3.3372`（+0.37%）。
- 两者对无限宽双面 1-D `Re[(z/2)coth(z/2)]` 分别高 +50.8%/+42.2%（FEMM）与 +44.9%/+41.7%（Maxwell）；因此 Maxwell 单铜板相对 1-D 的 +42–45% 偏差主要来自有限宽度（w/t=10）的 2-D/3-D 边缘电流拥挤，而非 Maxwell 求解错误。该交叉验证仅检查 5% 工程阈值，未将 +4.11% 残差分解为网格/域边界/端部贡献，也不改变 Maxwell 原始记录 `UNVERIFIED_LIVE` 的 1-D 后验状态。
- 2-D planar 的 R_ac/R_dc 对挤出深度严格不变（深度 20 mm 与 1 m 下 R_ac 严格按 50 倍缩放，R_ac/R_dc 不变）；这只是 2-D 线性缩放验证，不代表 3-D 物理。

### 12.2 Maxwell 3-D 2via 双层铜 coupon（真实求解，100 kHz）

- 几何：上下铜层 12×3×0.035 mm；2 个过孔成品孔径 0.3 mm、镀层 25 µm（外径 0.35 mm）、桶长 1.6 mm、中心 (5.5,0)/(6.5,0) mm；每层桶外清空（clearance cutout）并合并为单一导体；1 A 峰值；100 kHz。
- 结果：`analyze_returned=True`、`is_solved=True`，Real AEDT 2026 R1 AC Magnetic；2 个自适应 pass（总单元 137,227→179,101；铜内 31,085 tets；能量误差 0.0298% / ΔEnergy 0.10037%）；原始 SolidLoss `0.001208164069 W`；按峰值相量 `R_ac=2·P/I_peak²=2.4163 mΩ`。
- 边界：单频、单网格档、无 400 kHz/扫频、无直流/低频锚点与端子功率平衡；`R_dc_naive=2.5108 mΩ` 仅一维条带+并联桶的尺度参考，不是验证过的 via 直流电阻，`R_ac/R_dc_naive=0.9624` 仅作 sanity，不证明物理一致。状态 `UNVERIFIED_LIVE`。

### 12.3 FEMM 2-D AC 单箔参数扫描（18 组真实解）

- w∈{5,10,20} mm、t∈{0.1,0.35,0.5} mm、f∈{100,400} kHz；铜网格固定 0.02 mm、空气 0.5 mm、深度 1 m、1 A 峰值、20°C；18/18 求解通过 KCL/功率/单调检查。
- `R_ac/R_dc`：100 kHz 1.1720–2.1149，400 kHz 1.4592–4.1379；相对双面对称 1-D 的带符号偏差 +17.17%…+91.58%，相对单面 Dowell m=1 为 −29.83%…+58.36%。
- 观测趋势：同厚度/频率下**箔越宽 R_ac/R_dc 越高**（12/12 对严格成立），更接近单面 Dowell、窄箔更接近双面对称；与预设“越窄越大”相反，已以真实数据为准并记录。V0.1.5 空气盒敏感性（30×20 / 60×40 / 80×50 mm，4 代表 case）显示最大 |ΔR_ac| 0.771%/0.859%，趋势在三种盒下保持（见 §13.4）；为孤立 2-D 单箔，无磁芯/邻近层/端接/过孔；不构成完整变压器 AC 损耗模型。

### 12.4 核心材料查询边界（`analytical/core_materials.py`）

- 必须显式提供材料与温度；未声明范围（如 Ferroxcube 多数 `b_max_t=null`、N87 仅参考点）不等于覆盖；带越界条件默认 `ValueError`，`allow_extrapolation=True` 才外推并返回 warnings，且不会在并列记录中自动挑选（需显式 `record_id`）。
- 离散温度不插值（PC95/N87）；Ferroxcube 有温度多项式时按厂商多项式计算；V0.1.5 起对多项式施加**实现方保守温度边界** `[-40, 200] °C`（不是厂商声明；记录若提供可选 `temperature_range_c` 则优先使用），越界默认拒绝/显式外推并标 `extrapolation=True`；`k_source` 区分厂商 SI 值、单位换算、温度多项式和 N87 工具公式反推；3C90/旧规格书差异、3F3 Obsolete、3F36 `beta<alpha` 仅经典 Steinmetz、3C98 重叠记录、3F36 频段 1 Hz 缺口、单点延伸段、3F4 推断 B 下界均显式警告/拒绝。

## 13. V0.1.5 交叉验证、FEMM AC 扩展与失败记录口径

### 13.1 Maxwell 3D 2via 多频/多档网格验证（真实 campaign，状态 `FAILED`）

- 几何/激励与 V0.1.4 相同：两层 12×3×0.035 mm 铜 + 2 个 d=0.3 mm/25 µm/1.6 mm 过孔，1 A 峰值，粗网格 `mesh_max_length=0.20 mm`、细网格默认 0.15 mm；计划 3 个必需 case（`400k_coarse`、`100k_fine`、`400k_fine`）+ 可选精确复现 `100k_coarse_repro`。
- 真实结果：3 个必需 case 均在 AEDT `analyze` 阶段失败（`m3d.analyze returned falsy (False)`）；日志显示 2 例 `Process '3dedy' terminated abnormally. It may have run out of memory...`，1 例 `[error] Memory allocation error.`；0 adaptive passes、无 SolidLoss/R_ac。可选 `100k_coarse_repro` SOLVED，与 V0.1.4 完全一致（SolidLoss=0.001208164069 W，R_ac=2.416328138 mΩ，179,101 单元/31,085 铜 tets，相对差 0）。
- 状态判据：只有所有必需 case 真实 solved 且能量后验（末 pass Energy Error 与 ΔEnergy ≤ PercentError）、网格单元/tets 实际增长、两频两档网格 `|R_ac_fine−R_ac_coarse|/R_ac_coarse ≤ 5%`、`R_ac(400 kHz)>R_ac(100 kHz)`、复现通过、进程/临时清理通过，才可 `VERIFIED_LIVE_BENCHMARK`；任何显式求解器错误/必需 case 失败即 `FAILED`。本次总体 `FAILED`，无网格或频率收敛结论。
- 独立校验器 `scripts/validate_maxwell_via_results.py`：V0.1.4 单频/单网格 = `UNVERIFIED_LIVE`；V0.1.5 真实失败 = `FAILED`；不信任派生声明块，从 case 证据独立重算覆盖。

### 13.2 FEMM 2-D AC 双铜箔与 4 层多层扫描

- 双铜箔：两片 5×0.5 mm、0.2 mm 间隙、反向 ±1 A 峰值、30×20 mm 空气盒 A=0、深度 20 mm、ρ=1.724e-8 Ω·m；每片独立串联电路。100/400 kHz 每片 `R_ac/R_dc = 1.9250 / 4.0158`（每片 R_ac=0.26550/0.55386 mΩ，总功率恒等残差 ≤7.8e-11），vs 同几何 Maxwell 3-D 双箔每片 1.8969/4.1829 → `+1.48% / −3.99%`（≤10%）；相对 Dowell m=1 −18.27%/−16.07%，位于对称 1-D 与单面 Dowell 之间。44 项门控通过；400 kHz 铜网格 0.025 vs 0.015 mm 差 0.278%；深度线性与空气盒检查通过。状态 `VERIFIED_LIVE_AC_2D_TWO_FOIL`。
- 4 层多层：每层 10×0.5 mm、层间 0.2 mm、空气盒 30×20 mm、depth 1 m、每层独立电路 ±0.5 A（block `[+,+,-,-]`，interleaved `[+,-,+,-]`，ΣI²=1 A²，P_dc=0.001724 W）。100 kHz F_R,total = block 4.9784 / interleaved 1.8812（−62.2%）；400 kHz = 11.1877 / 4.0163（−64.1%）；Dowell 同口径 = 7.1008 / 2.3553 与 14.5015 / 4.7846（趋势一致，绝对 FEMM 更低，归因于无磁芯/开放窗口边界扩散，属未场验证推断）。6/6 求解通过；两档网格噪声 ≤0.242%。状态 `VERIFIED_LIVE_AC`。

### 13.3 FEMM 单箔多档铜网格与跨模型对比口径

- 单箔 400 kHz、10×0.5 与 5×0.5 mm、铜网格 0.030/0.020/0.012/0.008 mm（空气 0.5 mm 固定）：节点/单元逐档严格增长；最细两档 R_ac 相对变化 0.260% / 0.150%（≤1% 预注册阈值），符号为负（细化下降）。0.020 mm 档与 v014 数值完全一致。仅铜网格/2 case/单频，不含空气网格收敛或 Richardson 外推；状态 `VERIFIED_LIVE_AC`。
- 跨模型匹配规则：只有几何/边界/拓扑匹配（宽度、厚度、长度、箔数、间隙、场边界、电导率相对差 ≤0.1%）才计算差异；4 个匹配点（单箔 100/400 kHz、双箔每箔 100/400 kHz）FEMM vs Maxwell `R_ac/R_dc` max |rel|=4.105%、mean=2.488%。50 个不匹配配对全部 `comparable=False` 并排除统计。
- 18 点单箔扫描：相对对称双面 1-D +17.17%…+91.58%（均值 +57.21%，18/18 高于参考）；相对单面 Dowell m=1 −29.83%…+58.36%（均值 signed +3.70%、平均绝对 23.49%）；10/18 落在两条 1-D 参考之间，8/18 高于两者（全部薄箔 0.1 mm 6 例 + 2 个 0.35 mm/100 kHz 宽箔例）。仅本 18 组固定网格算例的经验观察，不是普适修正系数或设计规则。

### 13.4 空气盒尺寸敏感性与 OOD 域门禁

- 4 代表 case（w5/w20 × t0.5 × 100/400 kHz 匹配对）× 3 种空气盒（30×20 标准、60×40、80×50 mm），固定铜 0.02/空气 0.5 mm；12/12 求解通过。相对标准盒最大 |ΔR_ac|：60×40 = 0.771%、80×50 = 0.859%（80×50 vs 60×40 最大约 0.66%）；w20 呈非单调小幅变化，说明固定网格下 0.5% 量级差异包含网格噪声。宽度趋势在三种盒下均保持（宽箔 R_ac/R_dc 更高）；标准盒把宽度差距略放大 1.1–1.4 个百分点，但未制造趋势方向。
- OOD：未见族 r4_staggered（4×2 staggered，pitch 1.0×1.0 mm，8 孔，d=0.30 mm/25 µm/1.6 mm，1 A）真实 FEMM DC 得 K_geom=1.329260；v003 特征域 `in_domain=False`（`outside_z=1.462117 > 1.0`，`n_rows=4 > 训练上界 3`），原始参数域 `in_domain=False` → 正确回退真实仿真；硬预测 K_pred=1.430196（相对 +7.593%）仅作观察、`would_be_used=False`，不得用于设计。

## 14. V0.1.6 口径：Maxwell 2via 多频/网格、FEMM 扩展、域门禁漏洞与 L0 解析模块

### 14.1 Maxwell 3D 2via 多频/两档网格（`VERIFIED_LIVE_BENCHMARK`，简化 coupon）

- 同一 2via 双层铜几何（12×3×0.035 mm 双铜 + 2 via d=0.3 mm/25 µm/1.6 mm，1 A peak）：粗网格 `mesh_max_length=0.20 mm`、细网格 `0.15 mm`。V0.1.6 首轮 partial 中 `400k_coarse`、`100k_fine` 真实 SOLVED；`400k_fine` 因人工清理干扰在 construct 失败（记录保留）；`--resume-from` 仅补跑 `400k_fine`。
- 最终数值：100 kHz coarse（V0.1.4）R_ac=2.416328138 mΩ（179,101 单元/31,085 tets）→ fine 2.415683894 mΩ（303,938/52,799），相对变化 **−0.02666%**；400 kHz coarse 2.561313438 mΩ（179,100/32,172）→ fine 2.561306864 mΩ（303,941/53,110），相对变化 **−0.000257%**。三必需 case 末 pass Energy Error ≤0.045%、ΔEnergy ≤0.105%（判据 ≤1%），`R_ac=2P/I_peak²`。
- 频率趋势：粗网格 `R_ac(400k)/R_ac(100k)=1.060002`（+6.000%），细网格 `1.060282`（+6.028%），两档均正。可选 `100k_coarse_repro` 未执行（预算），按规则 optional skipped 允许；独立校验器总判 `VERIFIED`。
- 仍仅简化 coupon：无焊盘/反焊盘/磁芯/热/完整绕组；DC 锚点/端子电流与复功率平衡尚未实跑（`via_anchor_plan` 仅 dry-run，全部 `executed=False`）。

### 14.2 FEMM 2-D AC V0.1.6 扩展（均为孤立/简化 2-D 研究 coupon）

- **4 层箔网格**（100 kHz，4×10×0.5 mm，间隙 0.2 mm，±0.5 A peak）：铜网格 0.035/0.020/0.012 mm，最细两档总 F_R 相对变化 block −0.0786%、interleaved −0.0466%（逐层最大 0.0911%）；空气网格 0.25→0.50 mm 变化 −0.0465%/−0.0272%。最细档 FEMM 相对 Dowell 1-D 仍低：block −29.95%、interleaved −20.17%（三档持续；开放无磁芯边界回流磁通外扩为推断，未场验证）。
- **双铜箔收敛**（5×0.5 mm，间隙 0.2 mm，反向 ±1 A）：400 kHz 铜网格 0.035/0.025/0.015/0.010 mm，最细两档每片 R_ac 变化 **0.0722%**（100 kHz 0.0085%）；空气网格 0.50→0.25 mm +0.0351%；空气盒 30×20→60×40 mm +0.4148%；最细档 vs Maxwell 3-D 每片 400 kHz −4.06%、100 kHz +1.47%。
- **1 MHz 单箔**（ρ=1.724e-8 Ω·m，20°C，depth 1 m，30×20 mm 盒）：1 MHz 下 3.6×0.07 / 2.56×0.08 / 10×0.5 mm 的 R_ac/R_dc = 1.5197 / 1.5005 / 5.8656；1 MHz 细/粗铜网格（0.006 vs 0.010 mm、0.008 vs 0.010 mm）相对差 0.242%/0.333%/0.407%（≤1%）。Li 2026 总绕组 54.3 mΩ 仍不可由单箔直接验证。
- **温度扫描**：ρ(T)=ρ20[1+α20(T−20)]，ρ20=1.724e-8 Ω·m，α20=0.00393/K（20/60/100°C）。10×0.5 与 5×0.1 mm × 100/400 kHz 主网格 12 + 2 网格噪声：20→100°C 时 R_dc +31.44%，绝对 R_ac +13.47%…+26.71%（8/8 对上升），R_ac/R_dc 下降 3.60%…13.67%（8/8 对），与 δ 增大、涡流相对减弱一致；仅均匀等温线性电阻率，无自热/热网络。

### 14.3 域门禁漏洞（KI-14）与 OOD 口径

- v003 训练族为 `r1_rect/r2_rect/r2_staggered/r3_rect`；在原始参数盒（n_rows∈[1,3] 等）与 pattern 枚举中，唯一未见于训练/验证/测试的标签族为 `r1_staggered`（n_rows=1 时退化，孔位等同 r1_rect，但 `staggered=1` 联合特征组合未观测）。真实 FEMM DC：P1（1×2 stagger 1.4×1.2，K=1.209821310）与 P2（1×4 stagger 1.3×1.1，K=1.570259569）被特征域与原始参数域逐特征边界判 `in_domain=True` 且 `would_be_used=True`，但冻结 v003 预测 1.263540/1.644483，相对误差 **+4.440%/+4.727%**（预注册容限 2%）；对照 P3（2×4 rect 1.4×1.2，K=1.566584）误差 −0.029% 通过。结论：逐特征 [min,max] 盒无法拒绝未见联合特征组合，KI-14 OPEN/HIGH；未重训/未改 DB，v003 不得用于该联合特征，需收紧门禁或重训并重新独立验证。

### 14.4 L0 热阻、LLC FHA 与损耗预算公式（`analytical/` V0.1.6）

- 热阻：平板 `R_th=L/(kA)`；矩形柱 `L/(kwt)`；圆筒径向 `ln(r2/r1)/(2πkL)`；过孔桶 `A=πb(d+b)`（`via_barrel_area`）、`R_th=L/(kA)`；串联 `ΣR_i`，并联 `1/Σ(1/R_i)`，`ΔT=P R_th`；稳态线性节点网络 `G T = P`（纯 Python 高斯消元，拒绝悬空/奇异网络）。不内置材料 k 默认值。
- LLC FHA：`fr=1/(2π√(LrCr))`、`k=Lm/Lr`、`Zr=√(Lr/Cr)`、`R_ac=(8/π²)n²R_load`、`Q=Zr/R_ac`、`Z_series=j(ωLr−1/(ωCr))`、`Z_p=jωLm∥R_ac`、`H=Z_p/(Z_series+Z_p)`、`Vo=k_inv|H|Vin/n`（全桥 k_inv=1，半桥 1/2）；`|Zin|` 相位仅作容/感性必要判据，不是完整 ZVS/损耗/模式验证。
- 损耗预算：`P_total=P_foil(Dowell L1)+P_core(P_v·V_core, Steinmetz L0)+P_via(DC L0)+P_bar(DC L0)`，`P_in=P_out+P_total`，`η=P_out/P_in`；所有几何/体积/电流/材料须显式输入并透传域警告；不含热、漏感、端接、气隙边缘、谐波/偏磁、3-D/均流（`sharing_factor=1` 为假设）。
- 过孔热阻复现：Fineline 记录（d=250 µm、b=25 µm、l=1.6 mm、k=384 W/mK）→ `A=2.15984495e-8 m²`、`R_th=192.915083 K/W`（原文印刷面积 0.021588 mm² → 193.008461 K/W）；TI AN-2020（r=0.01524 cm、t=0.00175 cm、L=0.165 cm、k=400 W/mK）→ 261.156239 K/W；均仅 L0 一维理想解析，不含焊盘/扩散/对流/辐射。

## 15. V0.1.7 口径：域门禁加固、低频准直流锚点、FEMM 扩展、局部窗口与 L0 瞬态/系统预算

### 15.1 联合特征支持门禁（KI-14 加固）

- 规则：当查询 `pattern="staggered"`（或特征 `staggered>=0.5`）且 `n_rows<=1` 时，要求训练/验证行中实际出现过 `(staggered=1, n_rows<=1)` 联合组合；否则 `joint_feature_in_domain=False`、原因码 `degenerate_staggered_joint_feature`、`in_domain=False`、`decision=OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION`、`fallback_to_real_simulation=True`；支持数据不可用时保守拒绝并标记 `joint_feature_support_unavailable`。旧 metadata（v003 无 `joint_feature_support` 字段）从训练 `params` 与 8-D 训练特征矩阵推断。
- 重放结果（只读真实 FEMM 证据）：P1/P2 `r1_staggered` 由 in_domain=True/would_be_used=True → in_domain=False/would_be_used=False（OOD_REJECTED）；P3 2×4 rect 仍域内；TEST 4/4、VERIFY2 5/5 域覆盖保持 1.0；硬预测数值不变；模型/DB/历史评估哈希未变、未重训。仅拒绝不可靠预测，非模型物理精度提升；规则不覆盖全部可能联合组合。

### 15.2 Maxwell 3D 2via 100 Hz/1 kHz 低频 EddyCurrent 锚点

- 几何/网格与 V0.1.4 coarse 一致（12×3×0.035 mm 双层铜 + 2 via d=0.3 mm/25 µm/1.6 mm，1 A peak，σ=58 MS/m，mesh_max_length 0.20 mm/max 150,000 elements，2 adaptive passes）。`R_ac=2*SolidLoss/I_peak²`：100 Hz SolidLoss=0.001193494496 W → **R_ac=2.386988992 mΩ**（179,096 单元/31,085 铜 tets，Energy Error 0.028213%/Δ 0.10068%）；1 kHz SolidLoss=0.001193496311 W → 2.386992622 mΩ（差 +0.000152%）。
- 口径：100 Hz 趋肤深度 6.6085 mm、t/δ≈0.0053，涡流/邻近物理上极小但非零；这是 EddyCurrent 准直流锚点，**不是 DC Conduction 求解或认证 R_dc**（`is_certified_rdc=false`），且单粗网格、无低频网格收敛、无端子电流/功率平衡。合理性：相对 naive 分段 2.510810 mΩ −4.932%、相对改进 ladder 2.417879 mΩ −1.278%（±5% 带内），相对 V0.1.4 100 kHz −1.214%，R_ac(100/400 kHz) ≥ 低频成立。状态 `UNVERIFIED_LIVE`，独立只读校验 `ARTIFACT_CONSISTENT` 94/94。

### 15.3 FEMM 2-D AC V0.1.7 扩展（均孤立 2-D 研究 coupon）

- 4 层 400 kHz：Cu 0.035/0.020/0.012 mm，最细两档总 F_R 相对变化 block −0.233%、interleaved −0.232%（逐层最大 0.241%，阈值 1.5%/2%）；空气网格 0.25→0.50 mm 最大 0.0431%；节点/单元逐档严格增长；最细 F_R block 11.1616916/interleaved 4.0069420；Dowell 400 kHz 14.5014712/4.7845654（FEMM 低 23.03%/16.25%）；0.020 mm 档与 V0.1.5 完全复现。
- 4 层间隙（100 kHz，0.020 mm Cu/0.25 mm air）：gap 0.1/0.2/0.5/0.8 mm，F_R block 5.263904/4.978352/4.330103/3.874855（0.1→0.8 −26.388%），interleaved 1.941689/1.881176/1.750743/1.667319（−14.130%）；interleaved 降幅 63.11%→56.97%；Dowell `FoilLayer` 无 gap/pitch 参数，1-D F_R 严格与 gap 无关（block 7.100830、interleaved 2.355339），FEMM 全档更低；0.2 mm 与 v015/v016 完全复现。
- 1 MHz 3 档网格：A(3.6×0.07) 网格 0.010/0.008/0.006 mm，最细两档 |ΔR_ac| 0.0359%；C(2.56×0.08) 0.1800%；B(10×0.5) 0.015/0.010/0.008/0.006 mm，0.0077%（均 ≤1%）；6/6 v016 重叠点完全复现；空气网格最大 0.0385%；最细 R_ac/R_dc=1.5197/1.5005/5.8656。
- 100°C 宽频（ρ(100)=2.2660256e-8 Ω·m）：10×0.5 与 5×0.1 mm × 25/50/100/200/400/800/1000 kHz（14 主 + 2 网格噪声）：R_ac/R_dc 总体 1.0152–5.1761，随频率 12/12 严格递增；25→1000 kHz 比值增长厚箔 ×4.0004、薄箔 ×1.6234；6/6 v016 100°C 重叠点完全复现；0.015 mm 网格噪声 0.343%/0.223%。

### 15.4 L0 瞬态热、系统预算与 PLECS 局部窗口口径

- 一阶热模型：`C_th dT/dt = P - (T-T_amb)/R_th`；阶跃 `ΔT(t)=P R_th(1-e^{-t/τ})`，`τ=R_th C_th`；半衰期 `τ ln2`；矩形脉冲与分段恒定功率用精确指数递推 `ΔT_k=ΔT_{k−1}+(P_k R_th−ΔT_{k−1})(1−e^{−Δt_k/τ})`；过孔阵列 `1/R_eq=n_vias/R_single+Σ1/R_extra,i`。仅单节点、线性、恒物性；无内置材料/几何默认值；瞬态参数为示例合成，非实测/FEA。
- LLC FHA 系统预算：`Vo=k_inv|H|Vin/n`；`P_total=P_foil(Dowell)+P_core(Steinmetz显式材料/温度/体积)+P_via(DC)+P_bar(DC)`；`η=P_out/(P_out+P_total)`；主示例 125 kHz/PC95 100°C/0.1 T 总损 2.573965 W、η=97.4506%，显式 1-D 热网络 `T_winding=95.114°C`、`T_core=99.949°C`；单频正弦 FHA 与实际 LLC 非正弦/中心抽头波形失配，磁芯/几何/热阻均为 illustrative，且不回代谐振腔。
- N=20 等温温度缩放：全铜同比 `ρ(T)=ρ20 f(T)` 且固定总电流时，`G_sheet(T)=G(20)/f`、`R_b(T)=fR_b(20)`，耦合方程形式不变 → S/K/电流分配不变，`P_total(T)=f(T)P_total(20)`、`V_in(T)=f V_in(20)`；100°C 孔壁 0.3831–0.4742 W、总铜损 1.8835–2.1822 W、0/12 通过 0.25 W、N_min 31–38；T 是输入而非热预测/实测。
- PLECS 局部窗口：`SolverOpts.TimeSpan=0.0002 s` 返回 1001 点 × 53 列，仅 0–0.2 ms 启动瞬态、未达稳态；无周期纹波、Plain 信号无名、多数恒定，未做收敛/能量/信号映射/精度验证；`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`，不可外推稳态或用于损耗/热/应力/放行。

## 16. V0.1.8 口径：通用联合支持门禁、隔离 v004 候选、Maxwell DC/端子证据与 PLECS 映射/策略

### 16.1 通用 joint-feature support 与 v004 候选特征

- 门禁 schema 2.0：从训练/验证行提取 `pattern × n_rows` 支持；默认规则：未观测离散 pattern 拒绝（`unobserved_discrete_pattern`）；`staggered` 且 `n_rows<=1` 且无退化交错训练单元拒绝（`degenerate_staggered_joint_feature`）；`staggered` 且 `n_rows>1` 但无任何活跃区间训练单元拒绝（`unobserved_interaction_regime`）；可选 `require_exact_pattern_n_rows=True` 时未见精确 `(pattern,n_rows)` 单元拒绝（默认关，否则 v003 的 r3_staggered TEST/VERIFY2 会被误拒）。P1/P2 与新退化 r1 点全部 OOD/fallback；P3/H1–H5/TEST/VERIFY2 保持；v003/DB/历史评估未改。不是模型精度提升，KI-14 仍 OPEN。
- 隔离 v004 候选：以物理启发 `staggered_effective = staggered * I(n_rows>=2)` 替代原始 staggered（n_rows=1 与 rect 孪生等价），GPR 仅在 V004_FIT（4 训练族 40 行）重拟合；held-out r1_staggered 4 点 max 0.2557%（冻结 v003 4.5849%）；r3_staggered 18 点 MAPE 0.3560%/max 1.1700%（v003 0.4170%/1.0931%）；r4_staggered OOD 100% 拒识；`CANDIDATE_RESEARCH_ONLY`，未写主 DB/未晋级。
- 多族独立 FEMM：10 点/4 族（r1_staggered 4、r4_staggered 2、r2_rect 2、r3_rect 2）全 PASS；当前门禁覆盖 4/10，r2/r3_rect 域内最大 0.2605%；旧边际门禁下 r1_staggered 4 点误差 3.09–4.58% 现被通用门禁拒识；observation-only，不关闭 KI-14。

### 16.2 Maxwell DC / 端子平衡 / 绕组计划口径

- 真实 DC Conduction 状态 `BLOCKED`：可用物理内存 3.5–4.7 GiB < 5 GB 门槛，未启动 AEDT，无 R_dc/电流/电压/功率/能量；不是 DC 求解失败结果。计划口径：`solution_type="DC Conduction"`，1 A DC，`R_dc=P_ohmic/I_dc²`（无因子 2/无 0.5），`R_dc=(V_in−V_out)/I_dc`。待内存 ≥5 GB 重跑。
- 端子平衡：现有 V0.1.4–17 的 9 个 SOLVED case 均无端子 V/I/复功率 → `INSUFFICIENT_TERMINAL_EVIDENCE`；仅 `R_ac=2·SolidLoss/I_peak²`、k=2、SolidLoss 四源一致。后续 EddyCurrent 需导出端子复电流/电压/复功率，校验 `S=(1/2)ΣV·conj(I)`、`Re(S)≈SolidLoss`（≤2%）、KCL≤1%、`R_from_V` 与 `R_loss` ≤1%；DC Conduction 用无 0.5 的实功率；多绕组安匝 `|ΣN·p·I|/Σ|N·I|≤1%`。
- A–D 绕组/磁芯/热扩展全部 dry-run（115 个 executed=False、32 门限），无实体螺旋/磁材/热 FEA。

### 16.3 PLECS 列映射、窗口策略与边界加固公式

- 53 列映射：Output Index 1–12 = Measurements 探针（`signal_1..12`）；13–46 = Startup_SR `OutputFcn` 34 路（`NumOutputs` 第 8 lane=34）；47–53 = ThermalInputs 7 探针；7 列（17/19/34/38/40/43/45）按 StartFcn/首 tick 公式数值互证，其余 46 列结构性映射且与全零观测一致（其中 2 列恒 999）。
- 窗口策略：Ts=5 ns → 0.475 s 需 95,000,000 tick；MaxStep=2e-7 s → 2,375,000 步下界；0.1/0.2/0.5/1/2 ms 均在 `Pdel=3.222857 ms`/`Bus_Td=8.522857 ms` 之前，仅验证窗口/步进/耗时；由 0.2 ms 15.895 s 外推完整窗口约 0.6–10.5 h；600 s 需平均 ≤6.316 µs/tick 或固定开销占 ≥98.45%；建议先做需批准的有界 0.1 ms 窗口 + 0.5 ms 线性检验；G1–G8 未满足，0.2 ms 仍 UNVERIFIED。
- 模块加固：`loss_budget/llc` 极端值/溢出/零除转 `ValueError`、有限输出、单箔闭合纯相对容差；`waveform_analysis` CSV 路径仅允许 base_dir/source 目录（阻断 `..`/绝对/UNC/符号链接，显式 opt-in 例外）、派生量有限守卫、重复 JSON key/非法 CSV 数字拒绝、可选基波相位；`l4_measurements` 默认 `preflight` 非正式接收，`strict=True` 需 `archive_root` + 全部 raw 存在/路径不逃逸/SHA-256/声明大小通过，合成记录默认隔离仅显式 demo 转换且保持非实测标记；`thermal/thermal_dynamic` 绝对温度>0 K、溢出/下溢/刚性网络 `ValueError` 或确定性均衡重试。
- L0 绝缘/EMC 原型公式：`E=V/d`、`C=ε0εrA/d`、clearance/creepage `margin=actual−required`（required 显式输入，不查标准）、双圆线 `L≈(μ0l/π)(ln(d/a)+1/4)`、宽片回流 `L≈μ0hl/w`、共模位移电流 `I_cm=2πfCV`；全部输入显式、无材料/标准默认值、无合规结论。
