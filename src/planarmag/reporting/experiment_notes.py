"""Build the brief from the evaluated batch and link the supporting measurements."""
from __future__ import annotations

def value(x,scale=1,digits=4):
    return '待核' if x is None else f'{x*scale:.{digits}f}'


def write_notes(dest,spec,summary,rows):
    groups, limits = summary['groups'],summary['limits']
    g, material = spec['geometry'],spec['material']
    lines = [f"# PM-DOS V0.2.0 实验简报 · {spec['id']}", '',
             f"生成时间 {summary['generated_utc']}。本次通过双网格、重复求解和物理检查的同条件对照共 {summary['verified_pairs']} 组。"
             f"本机实测 {summary['L4_count']} 条，成功配对 {summary['L4_matched']} 条。硬件 NOT_RELEASED。",'']
    add = lines.append
    cases = summary['counts']
    runtime = summary['runtime']
    add(f"{sum(cases.values())} 个配置中有 {cases.get('VERIFIED',0)} 个通过，包含端接、绕组与电路窗口。"
        f"可回读的独立运行共 {runtime['attempts']} 次，含重复实验。原生求解累计 {runtime['solver_s']/60:.1f} 分钟，"
        f"含建模和提取的工作进程累计 {runtime['worker_s']/60:.1f} 分钟。缓存命中不重复计时。 [工程、日志、用时和哈希](native_index.csv)")
    add('')
    if rows:
        accepted = [r for r in rows if r['state']=='VERIFIED']
        if accepted:
            max_check = lambda metric: max(r['checks'][metric] for r in accepted)
            add(f"通过的端接运行中，端口 KCL 最大残差 {max_check('kcl_fraction'):.4%}，两孔合流最大残差 {max_check('via_sum_fraction'):.4%}，"
                f"末端最大残流占激励 {max_check('tail_fraction'):.5%}，端口有功与导体损耗最大偏差 {max_check('power_fraction'):.4%}。")
            add('')
    add('## 同一回路的两种端接')
    add('')
    add(f"两层铜箔各 {g['length_m']*1e3:g} × {g['width_m']*1e3:g} mm，厚 {g['foil_m']*1e6:g} µm。上下外表面间距 {g['height_m']*1e3:g} mm，"
        f"成品孔径 {g['drill_m']*1e3:g} mm，孔壁铜厚 {g['plating_m']*1e6:g} µm。电导率 {material['sigma_s_m']/1e6:g} MS/m，"
        f"按 {material['temperature_c']:g} ℃ 等温输入，交流峰值 {spec['current_peak_a']:g} A，直流 {spec['current_peak_a']:g} A。")
    add('')
    add('上层 x=0 流入，两孔并联向下换层，底层回到 x=0。铜箔末端位于空气域内部。axial 沿电流方向排孔，transverse 沿宽度排孔。'
        '同一行对照只移动孔及随孔移动的焊盘和避让区。bare 是双铜箔和孔壁基准。'
        f"landed 在外表面加直径 {g['pad_m']*1e3:g} mm 的铜环，加中间浮置铜面和直径 {g['antipad_m']*1e3:g} mm 的避让孔。")
    add('')
    add('|模型|布局|频率 Hz|网格|电阻 mΩ|损耗 mW|回路 L nH|不均衡 %|J 样本最大 A/mm²|J 最大值网格差 %|J P99 网格差 %|电阻网格差 %|电阻重复差 %|判定|')
    add('|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|')
    for r in groups:
        metrics = r['checks']
        add('|'+ '|'.join([r['variant'],r['layout'],str(r['hz']),r.get('mesh','—'),value(r.get('R_ohm'),1e3,6),
             value(r.get('loss_w'),1e3,6),value(r.get('L_H'),1e9) if r['hz'] else '—',value(r.get('unbalance'),100),
             value(r.get('peak_sampled_j_a_m2'),1e-6,2),value(metrics.get('j_max_mesh_fraction'),100,2),
             value(metrics.get('j_p99_mesh_fraction'),100,2),value(metrics.get('mesh_fraction'),100),
             value(metrics.get('coarse_repeat_fraction'),100),r['state']])+'|')
    add('')
    for pair in summary['pairs']:
        if pair['state']=='VERIFIED':
            add(f"- {pair['variant']}，{pair['hz']:g} Hz，{pair['b']} 相对 {pair['a']} 的电阻变化 "
                f"{100*pair['R_b_over_a_minus_one']:+.3f}%，不均衡度变化 {100*pair['imbalance_b_minus_a']:+.3f} 个百分点，"
                f"铜箔中面 J 采样峰值变化 {100*pair['J_b_over_a_minus_one']:+.2f}%。")
    add('')
    add('不均衡度为两孔电流幅值之差的绝对值除以两者幅值之和，守恒用复数相加检查。电阻比较采用细网格，重复性使用同网格不同求解进程的最大、最小值。'
        'Pareto 同时最小化损耗、不均衡度、采样峰值和孔组包络面积。未通过项保留缺项与原因。峰值仅适用于固定采样网格，未作尖角外推。 [全部工况](terminals.csv) · [对照](comparisons.csv) · [排序](pareto.csv)')
    add('')
    sensitive = [r for r in groups if r['checks'].get('j_max_mesh_fraction',0)>limits['mesh_fraction']]
    if groups:
        ranked = [r for r in summary['pareto'] if r['rank'] is not None]
        add(f"共 {len(groups)} 个候选工况，{len(sensitive)} 个 J 峰值网格差超过 {limits['mesh_fraction']:.1%}，"
            f"{len(ranked)} 个有同条件合格对手并进入四目标排序。")
        add('')
        for r in ranked:
            add(f"- 第 {r['rank']} 前沿，{r['variant']} {r['layout']}，{r['hz']} Hz。损耗 {r['loss_w']*1000:.5f} mW，"
                f"不均衡 {r['unbalance']:.4%}，采样峰值 {r['j_a_m2']/1e6:.3f} A/mm²，孔组面积 {r['area_m2']*1e6:.4f} mm²。")
        if ranked:
            add('')
    if sensitive:
        worst = max(sensitive,key=lambda r:r['checks']['j_max_mesh_fraction'])
        add(f"按 |粗/细−1| 计算，{worst['variant']} {worst['layout']} 在 {worst['hz']} Hz 的中面 J 样本最大值网格差为 "
            f"{worst['checks']['j_max_mesh_fraction']:.2%}。P99 是同一网格的第 99 百分位数。电阻判据只用于电阻，"
            '局部峰值收敛待查。J 最大值缺证据或网格差超限的方案保留在表中，退出四目标排名。后续应固定孔口圆角并沿壁厚加密。')
        add('')
    if summary['current_paths']:
        add('图中箭头给出正方向，标注取自端口 J 截面和孔周 H 环路积分。几何为投影示意，两个孔的投影重合时用 1 + 2 标示。')
        add('')
        for name in summary['current_paths']:
            add(f'![入口、并联换层和返回端的电流]({name})')
        add('')
    for fn in summary['figures']:
        if '_100000_fine_' in fn:
            add(f'![同色标的铜箔电流与层间磁密]({fn})')
        else:
            add(f'[{fn}]({fn})  ')
    add('')
    add('## 物理校核与失败记录')
    add('')
    old = summary['old_boundary']
    if old:
        add(f"V0.1.8 审计的 {old['historical_solved']} 条旧解缺端子证据。按旧边界复跑纵排 100 kHz，"
            f"得到 {old['pilot_ohm']*1e3:.6f} mΩ，与历史 {old['historical_ohm']*1e3:.6f} mΩ 相差 {old['delta_fraction']:+.4%}。"
            f"两孔电流的复数和与入口仍差 {old['via_sum_fraction']:.3%}，越过 {limits['via_sum_fraction']:.0%} 门槛，判 FAILED。"
            '旧模型两端都贴求解域边界，远端出现旁路。现仅入口端贴边，另一端增加半片长的空气，并在距末端 0.1 mm 处检查残流。'
            '旧结果保留历史判定。 [复核数据](rejected_boundary.json) · [旧模型](../pilot/pilot-cbb51a/Coupon.aedt)')
        add('')
    add('交流采用 exp(jωt)，0° 和 90° 两相合成 (F₀−jF₉₀)/√2。电流截面距入口 10 µm，沿 +x 为正。交流孔电流取两条 H 环路，另用孔壁 Jz 截面复核。'
        '回路电压为复阻抗矩阵 Z 乘激励有效值，底端为参考。P=Re(V·I入口*) 与 SolidLoss、各实体 OhmicLoss 体积分核对。直流电压直接取两端面电势差，孔电流用 Jz。电阻另算 P/I²。')
    add('')
    add(f"收敛误差和变化量 ≤{limits['energy_pct']:g}%，各端偏差及 KCL ≤{limits['kcl_fraction']:.1%}，孔电流和 ≤{limits['via_sum_fraction']:.1%}，"
        f"有功偏差 ≤{limits['power_fraction']:.1%}，网格差 ≤{limits['mesh_fraction']:.1%}，重复差 ≤{limits['repeat_fraction']:.1%}，"
        f"100 Hz 与同档 DC 差 ≤{limits['dc_anchor_fraction']:.1%}。DC Conduction 用 Loss Error，AC Magnetic 用 Energy Error。")
    add('')
    for r in groups:
        observed = [row for row in rows if row['attempt'] in r['attempts'] and 'checks' in row]
        if not observed:
            continue
        worst = {k:max(x['checks'][k] for x in observed) for k in ('energy_pct','kcl_fraction','via_sum_fraction','power_fraction')}
        tag = ''.join(f"，100 Hz / DC {mesh} 偏差 {r['checks'][key]:.4%}" for mesh,key in
                       [('粗网格','coarse_dc_anchor_fraction'),('细网格','fine_dc_anchor_fraction')] if key in r['checks'])
        note = '，待核 '+', '.join(r['missing']+r['failed']) if r['missing'] or r['failed'] else ''
        add(f"- {r['variant']} {r['layout']} {r['hz']} Hz，最大收敛指标 {worst['energy_pct']:.4f}%，KCL {worst['kcl_fraction']:.5%}，"
            f"孔和 {worst['via_sum_fraction']:.4%}，有功 {worst['power_fraction']:.5%}{tag}{note}。")
    add('')
    add('孔壁分项用中截面 ∫|Jz|²/σ dA 乘有效孔长估算，余量包含铜箔与转角扩散。浮置层单独做实体体积分。铜环由图纸内外半径限定。'
        '导出的整方格积分也留在 unmasked_grid_residual，用于追查边界插值。直流域外空值按几何检查，导体内部缺值阻断验收。 [核算](readback.json) · [异常与历史](failures.json) · [日志](../events.jsonl)')
    add('')
    add('DC Conduction 解电位与导电电流，Rdc 用 P/I² 和端面压差除以直流电流两种方法核对。100 Hz 使用时谐涡流方程，保留感抗。'
        '两者在低频接近，仍分别入库。频率升高后，趋肤与邻近效应改变铜箔和孔壁的电流分布。')
    add('')
    add('## 100 W LLC 运行窗口')
    add('')
    if not summary['windows']:
        add('缺少本配置的 PLECS 回执。')
    for r in summary['windows']:
        if 'pin_w' not in r:
            add(f"{r['state']}，{r['failed']}")
            continue
        add(f"{r['state']}。R1.6K 原模型独立副本，48 V、eqA48_5 热启动，运行 1.2 ms。末 240 µs 取 {r['raw_samples']}×53 点，"
            f"从 {r['edge_times_s'][0]*1e3:.5f} 至 {r['edge_times_s'][-1]*1e3:.5f} ms 截取 {r['cycles']} 周期，"
            f"开关频率 {r['hz']/1e3:.3f} kHz，前后半窗最大漂移 {r['checks']['steady_fraction']:.4%}。")
        add('')
        signals = r['signals']
        add(f"谐振电流 {signals['Ir_A']['value']:.3f} A，励磁 {signals['Im_A']['value']:.3f} A，理想变压器输入 Ir−Im 为 {signals['Ip_A']['value']:.3f} A，"
            f"两路副边 {signals['Ia_A']['value']:.3f} / {signals['Ib_A']['value']:.3f} A，以上均为有效值。Vp 取 Lm 两端，Va、Vb 按模型匝比和极性折算，"
            f"方向为 3→4、6→5。输入 {r['pin_w']:.3f} W，负载 {r['pout_w']:.3f} W，储能变化率 {r['delta_E_over_T_w']:.4f} W，"
            f"未分配 {r['unallocated_w']:.3f} W，平衡残差 {r['checks']['plecs_balance_fraction']:.3%}，包含未分解的开关、吸收等损耗。")
        add('')
        add(f"热启动模拟用时 {r['run_s']:.2f} s。驱动上升沿确定周期，统一重采样 {r['samples']} 点，逐支路交叉核对时域有效值与 FFT，谐波取 2 至 15 次。"
            f"驱动指令 {r['command_hz']/1000:.3f} kHz，折算电流及输入支路最大 KCL 残差 {r['checks']['kcl_fraction']:.4%}。")
        add('')
        add('原冷启动的 0.2 ms 波形早于 3.223 ms 驱动和 8.523 ms 母线上升。热启动使用已有平衡态参数，冷启动时序另需验证。')
        add('')
        path = '../analysis/'+r['attempt']
        add(f'[逐点波形]({path}/cycles.csv) · [逐周期]({path}/per_cycle.csv) · [谐波]({path}/harmonics.json) · [原始数据](../{r["source"]}/wave.npz)')
        add('')
        add(f"![运行窗口]({r['figure']})")
    add('')
    add('## 同截面校验')
    add('')
    add('20 × 5 × 0.5 mm 孤立铜箔，58 MS/m，20 ℃ 参考，1 A 峰值，Rdc=137.931 µΩ。对称一维解每侧取半厚度，单侧 Dowell 另列。'
        'FEMM 取 Re(V/I)，Maxwell 取 2P/Ipk²。两者按同一 Rdc 归一化。')
    add('')
    add('|频率 kHz|对称 1D|单侧 Dowell|FEMM|Maxwell|二维相对三维|')
    add('|---:|---:|---:|---:|---:|---:|')
    for r in summary['foil']:
        add(f"|{r['hz']/1e3:g}|{r['dowell_symmetric']:.5f}|{r['one_sided_reference']:.5f}|{r['femm']:.5f}|{r['maxwell']:.5f}|{r['femm_minus_mw_pct']:+.4f}%|")
    if summary['foil']:
        add('')
        add('FEMM 1、10 kHz 为补算点，100、400 kHz 与 Maxwell 四点复用既有原始记录。有限宽度引入边缘电流拥挤，一维对称解漏掉该效应。'
            '二维与三维的差还受端面、空气域及网格影响，现有点不能唯一归因。既有 Maxwell 单铜块相对一维模型的 20% 验收仍为 UNVERIFIED_LIVE。截面对照只用于铜箔。')
        add('')
        add('![同条件对照和误差](../foil/comparison.png)')
    d = summary['legacy']
    if d:
        add('')
        add(f"复用 {d['L2_DC_count']} 条 FEMM 直流、{d['L2_coupled_count']} 种耦合布局、{d['L2_AC_count']} 条独立交流研究记录。"
            f"耦合模型相对固定零电势的 K 变化范围 {d['coupled_k_change_fraction'][0]:.2%} 至 {d['coupled_k_change_fraction'][1]:.2%}。"
            '层间距扫描反映邻近效应，详细数值见 summary.json。v003 仅用于原直流训练域，v004 为候选，本轮端接全部走真实求解。')
    six = summary['matrix6k']
    if six:
        add('')
        add('## 6 kW 八层候选和 16.5 kW 接口')
        add('')
        add(f"Prakash 与 Li，APEC 2026。两单元各采用 SPPSSPPS，原边四层串联，副边四层并联。重新读取既有 615 kHz、0.320 mm 气隙四端口矩阵，"
            f"开路 4M 为 {six['lm_4M_uH'][0]:.4f} / {six['lm_4M_uH'][1]:.4f} µH，短路 Lsc 为 {six['Lsc_nH'][0]:.2f} / {six['Lsc_nH'][1]:.2f} nH，"
            f"基波铜损 {six['Pcu_W']:.3f} W。副边端部、回流连接、磁材曲线存在假设。原文 p5 设计 25 µH，p7 实测 13 µH、85 nH，表 II 70 nH。"
            '13 µH/85 nH=152.94，13 µH/70 nH=185.71。保留两种口径。Fig.12 副边层电流顺序与原图不符，计量边界及峰值定义待核。 [原文](https://doi.org/10.1109/APEC51134.2026.11517167) · [差异表](../matrix6k/difference.csv) · [候选模型](../matrix6k/candidate/PCB_links.aedt)')
        add('')
        add('原文第 6 页给出 100 ℃ 副边绕组仿真损耗 12.2 W 和同步整流端接仿真损耗约 18 W。候选的端部与铜箔合并积分，'
            '两项的独立复现仍缺 SR 铜面、孔阵列及回流尺寸。第 7 页图 16 和第 8 页正文给出的 98.75% 峰值、97.8% 满载效率是实物整机数据。')
        if 'sr_replay' in six:
            record = six['sr_replay']
            loss = record['Pcu_fundamental_matrix_W']
            add('')
            add(f"独立复算 6 kW ISOP 的同步整流 PLECS 存档，615 kHz 末周期 {record['samples']} 点，"
                f"输出 {record['output_v']:.3f} V、{record['output_w']:.2f} W。两路 Ir−Im−Isec/4 的归一化残差最大为 {max(record['kcl_fraction']):.2e}。"
                f"按同一时标取基波有效值，T1 的 Ir 为 {record['signals']['Ir1']['fundamental_rms']:.4f} A，Isec 为 {record['signals']['Isec1']['fundamental_rms']:.4f} A。"
                f"按流入同名端的方向将 [Ir1, −Isec1, Ir2, −Isec2] 代入同一线性 Z，Re(IᴴZI)={loss:.3f} W，"
                f"相对额定矩阵激励变化 {loss/six['Pcu_W']-1:+.3%}。此处仅重算存档单周期基波，谐波与热反馈待验证。 [末周期](../matrix6k/SR_615k_last_cycle.csv) · [相量](../matrix6k/SR_615k.json)")
        add('')
        add('16.5 kW 的 16 层 SPPS×4 和 400 kHz 为候选接口。组内简报要求谐振频率大于 400 kHz，逐层连接、每组孔的功能和独立激励待确认。 [接口](../matrix6k/group16k5_interface.json)')
    add('')
    winding = summary['spps']
    if winding:
        add('## 四层单磁柱 SPPS')
        add('')
        w = winding['runs'][0]['case']['winding']
        add(f"{winding['state']}。S1、P1、P2、S2 依次向下，每层一匝。P1 和 P2 槽口错开，用中心孔串联，副边两侧孔连接 S1 和 S2。"
            f"端部回流片定义矩阵切面。{w['frequency_hz']/1e3:g} kHz，原边 {w['primary_load_rms_a']:g}−j{w['magnetizing_rms_a']:g} A、"
            f"副边 −{2*w['primary_load_rms_a']:g} A 有效值。假设 μr={w['linear_mu_r']:g}、气隙 {w['gap_m']*1e3:g} mm、"
            f"铜厚 {w['foil_m']*1e6:g} µm、层间介质 {w['dielectric_m']*1e6:g} µm。磁芯线性无损，关闭位移电流。")
        add('')
        add('|网格|四面体|自感 Lpp / Lss µH|互感 M µH|励磁 2M µH|短路 Lsc nH|耦合系数|磁柱平均 Bz RMS mT|铜损 mW|端口功率偏差 %|')
        add('|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|')
        for r in winding['runs']:
            if 'l_h' in r:
                l = r['l_h']
                add(f"|{r['case']['mesh']}|{r['tetrahedra']}|{l[0][0]*1e6:.5f} / {l[1][1]*1e6:.5f}|{l[0][1]*1e6:.5f}|"
                    f"{r['lm_2m_h']*1e6:.5f}|{r['lsc_h']*1e9:.4f}|{r['k']:.6f}|{r['post_mean_bz_rms_t']*1e3:.4f}|"
                    f"{r['loss_w']*1e3:.4f}|{r['checks']['power_fraction']*100:.5f}|")
        add('')
        add('L=Im(Z)/ω。副边短路取 Im(Zpp−Zps·Zsp/Zss)/ω。两侧 Jy 截面积分复核原边串联、两副边之和、回流及极性。'
            '磁柱截面磁通与 −M·(Ip+Is/2) 相比，含漏磁误差。网格比较采用两档的励磁、短路电感、总铜损和磁柱磁密。 [矩阵与校核](winding.json) · [汇总表](winding.csv)')
        add('')
        for r in winding['runs']:
            if 'l_h' in r:
                add(f"- {r['case']['mesh']}，原边截面偏差 {r['checks']['series_fraction']:.3%}，副边合流偏差 {r['checks']['parallel_fraction']:.3%}，"
                    f"磁通偏差 {r['checks']['post_flux_fraction']:.3%}。 [原生模型](../{r['source']}/SPPS.aedt) · [STEP](../{r['source']}/SPPS.step)")
            if r['failed']:
                add(f"- {r['case']['mesh']} 待查 {r['failed']}。 [原始日志](../{r['source']}/run.log)")
        add('')
        for fn in winding['figures']:
            add(f'![磁密截面与绕组相量]({fn})')
        add('')
    add('## 数据与复跑')
    add('')
    add('原始工程、收敛记录与日志按工况保存在 runs。报告中的 VERIFIED 只对应具体试片和工况。缺原始解、差异超限或缺独立复跑的工况由 summary.json 列明。 [结果摘要](summary.json) · [实验数据库](factory.sqlite) · [实测配对](measurements.json)')
    add('')
    add('工程根目录运行以下命令。已有回执逐文件复查，缺解时启动原生程序。批次预算耗尽后重复同一命令续跑。')
    add('')
    add('```powershell')
    add('python scripts/experiment020.py --only all --live --replicate --report')
    add('```')
    add('')
    add('后续实验先核对孔口局部网格，再用独立低能量试片检查电阻和均流。6 kW 需补齐整流端接尺寸、层电流定义和磁材曲线。')
    if summary['independent_errors']:
        add('')
        add('待恢复项 '+str(summary['independent_errors']))
    text = '\n'.join(lines)+'\n'
    target = dest/'研究简报.md'
    temp = target.with_suffix('.part')
    temp.write_text(text,encoding='utf8')
    temp.replace(target)
