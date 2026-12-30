"""SI evidence tables and matched-color maps for fixed-position via sections."""
from __future__ import annotations

from collections import defaultdict

import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import Circle
import numpy as np

from planarmag.experiments.rim_checks import PLANES, rim_grid
from planarmag.reporting.experiment_notes import value

TITLES = {'mid': '上层铜箔中面', 'upper': '上端转角', 'lower': '下端转角'}
LAYOUTS = {'axial': '纵排', 'transverse': '横排'}


def rim_rows(rows):
    for row in rows:
        for sample in row.get('rim_samples', []):
            x, y, z = sample['xyz_m']
            # Early workers exported only the zero-offset subset. Leave absent diagnostics empty.
            _, y_shift, x_shift, both = sample.get('offset_peaks_a_m2', (None,) * 4)
            yield {'attempt': row['attempt'], **row['case'], 'mesh_m': row['mesh_m'],
                   'pitch_m': row['rim_pitch_m'], 'via': sample['via'] + 1, 'plane': sample['plane'],
                   'x_m': x, 'y_m': y, 'z_m': z, 'j_a_m2': sample['j_a_m2'],
                   'radius_m': sample.get('radius_m'), 'section_loss_w_m': sample.get('section_loss_w_m'),
                   'double_pitch_j_a_m2': sample['double_pitch_j_a_m2'],
                   'shift_x_j_a_m2': x_shift, 'shift_y_j_a_m2': y_shift, 'shift_xy_j_a_m2': both,
                   'electrical_state': row['state'], 'peak_state': row.get('peak_state', 'BLOCKED')}


def plot_rims(output, dest, spec, rows):
    """One scale per plane and frequency across all layouts and both meshes."""
    chosen = defaultdict(dict)
    for row in rows:
        if 'rim_samples' in row:
            case = row['case']
            chosen[case['hz']].setdefault((case['layout'], case['mesh']), row)
    pictures = []
    for hz, cases in chosen.items():
        layouts = list(dict.fromkeys(layout for layout, _ in cases))
        for plane in PLANES:
            fields = {}
            for (layout, mesh), row in cases.items():
                for via in (0, 1):
                    coords, rms = rim_grid(output / row['source'], spec, row['case'], via, plane)
                    center = spec['layouts'][layout][via]
                    fields[layout, mesh, via] = ((coords[:, :, :2] - center) * 1e6, rms * 1e-6)
            vmax = max(grid.max() for _, grid in fields.values())
            for start in range(0, len(layouts), 4):
                subset = layouts[start:start+4]
                name = f'rim_{hz}_{plane}_{start // 4 + 1}.png'
                title = f'{hz / 1000:g} kHz    |    {plane}    |    z = {coords[0, 0, 2] * 1e6:g} µm'
                plot_page(dest / name, spec, subset, fields, vmax, title)
                pictures.append(name)
    return pictures


def plot_page(path, spec, layouts, fields, vmax, title):
    g = spec['geometry']
    r = g['drill_m'] * 5e5
    fig, axes = plt.subplots(len(layouts), 4, figsize=(13.2, 3 * len(layouts) + 1.1),
                             layout='constrained', squeeze=False)
    fig.suptitle(title + '    |    white rings = bore / wall OD, cyan cross = sampled maximum', fontsize=13)
    for i, layout in enumerate(layouts):
        for col, ax in enumerate(axes[i]):
            mesh = ('coarse', 'fine')[col // 2]
            via = col % 2
            key = (layout, mesh, via)
            if key not in fields:
                ax.set_axis_off()
                continue
            xy, current = fields[key]
            im = ax.pcolormesh(xy[:, :, 0], xy[:, :, 1], current, shading='nearest',
                               vmin=0, vmax=vmax, cmap='inferno', rasterized=True)
            for radius in (r, r + g['plating_m'] * 1e6):
                ax.add_patch(Circle((0, 0), radius, fill=False, color='white', lw=.65, alpha=.8))
            peak = np.unravel_index(current.argmax(), current.shape)
            ax.plot(*xy[peak], '+', color='#23f8ff', ms=10, mew=1.5)
            size = spec['mesh_m'][mesh] * 1e6
            ax.set_title(f'{layout} {via+1}   /   {size:g} µm   /   {current.max():.2f}', fontsize=10)
            ax.set_aspect('equal')
            if not col:
                ax.set_ylabel('Δy (µm)')
            if i == len(layouts) - 1:
                ax.set_xlabel('Δx (µm)')
    fig.colorbar(im, ax=axes, label='|J| RMS (A/mm²)', pad=.02, shrink=.85)
    fig.savefig(path, dpi=175)
    plt.close(fig)


def plot_check_deltas(dest, spec, groups):
    """Show each independent error against the registered limit, including rejected cases."""
    items = [r for r in groups if 'rim_lower_mesh_fraction' in r['checks']]
    if not items:
        return []
    metrics = ['mesh_fraction', 'j_max_mesh_fraction', 'rim_mid_mesh_fraction', 'rim_upper_mesh_fraction',
               'rim_lower_mesh_fraction', 'rim_sampling_fraction']
    chinese = 'Microsoft YaHei' in font_manager.get_font_names()
    labels = (['回路电阻', '全板中面 J', '局部中面 J', '上转角 J', '下转角 J', '采样步距'] if chinese else
              ['Resistance', 'Full plane J', 'Local mid J', 'Upper J', 'Lower J', 'Sampling'])
    limits = np.array([spec['limits']['mesh_fraction']] * 5 + [spec['rim']['sampling_fraction']]) * 100
    pictures = []
    style = {'font.family': 'Microsoft YaHei'} if chinese else {}
    with plt.rc_context(style):
        for start in range(0, len(items), 4):
            part = items[start:start+4]
            fig, ax = plt.subplots(figsize=(10.8, 4.6 + 0.65 * len(part)), layout='constrained')
            y = np.arange(len(labels))
            width = .72 / len(part)
            for index, group in enumerate(part):
                values = [100 * group['checks'][key] for key in metrics]
                name = group['layout']
                if chinese:
                    name = LAYOUTS.get(name, name)
                legend = f"{name}   {group['hz'] / 1000:g} kHz"
                offset = (index - (len(part)-1)/2) * width
                bars = ax.barh(y + offset, values, height=width * .84, label=legend,
                               color=['#155783', '#ca6319', '#277965', '#754893'][index])
                ax.bar_label(bars, labels=[f'{v:.3f}%' for v in values], padding=9, fontsize=10)
            ax.hlines(y - .5, 0, max(np.max(limits), ax.dataLim.xmax), color='#ededed', lw=.7)
            ax.vlines(limits, y - .4, y + .4, color='#a82340', lw=2.1,
                      label='预登记上限' if chinese else 'Registered limit')
            ax.set_yticks(y, labels, fontsize=11)
            ax.invert_yaxis()
            ax.set_xlim(0, max(np.max(limits), ax.dataLim.xmax) * 1.23)
            ax.spines[['left', 'top', 'right']].set_visible(False)
            ax.tick_params(axis='y', length=0, pad=10)
            ax.set_xlabel('相对差异 (%)' if chinese else 'Relative difference (%)')
            title = '双孔端接   /   两档网格与采样步距的独立检查' if chinese else 'Two vias   /   Mesh and sampling checks'
            ax.set_title(title, loc='left', fontsize=15, pad=36)
            ax.legend(loc='lower left', bbox_to_anchor=(0, 1), ncols=len(part)+1, frameon=False, fontsize=10)
            name = f'checks_{start // 4 + 1}.png'
            fig.savefig(dest / name, dpi=175)
            plt.close(fig)
            pictures.append(name)
    return pictures


def write_notes(dest, spec, summary, rows):
    rim, g, limits = spec['rim'], spec['geometry'], spec['limits']
    local = '两处孔壁外面与四个焊盘端面'
    if 'band_width_m' in rim:
        local = f"两孔上下转角各沿孔壁及铜箔延伸 {rim['band_width_m'] * 1e6:g} µm 的八个环带面"
    runtime = summary['runtime']
    lines = [f"# PM-DOS 孔口网格实验 · {summary['id']}", '', spec['objective'], '',
             f"原生运行 {runtime['attempts']} 次，含建模及提取共 {runtime['worker_s'] / 60:.2f} 分钟。"
             f"当前通过电气校验的对照 {summary['verified_pairs']} 组。实测 {summary['L4_count']} 条，硬件 NOT_RELEASED。", '',
             '[原生工程与耗时](native_index.csv) · [端口与功率](terminals.csv) · [每孔极值和坐标](rim_samples.csv) · '
             '[四目标排序](pareto.csv) · [结果库](factory.sqlite) · [求解事件](../events.jsonl) · [失败记录](failures.json)', '',
             '## 端接损耗与均流', '',
             '|布局|频率 kHz|Rac mΩ|总损耗 µW|不均衡 %|R 网格差 %|R 重复差 %|电气判定|峰值判定|',
             '|---|---:|---:|---:|---:|---:|---:|---|---|']
    for group in summary['groups']:
        metrics = group['checks']
        lines.append('|' + '|'.join([LAYOUTS.get(group['layout'], group['layout']), str(group['hz'] / 1000),
                     value(group.get('R_ohm'), 1e3, 6), value(group.get('loss_w'), 1e6, 3),
                     value(group.get('unbalance'), 100), value(metrics.get('mesh_fraction'), 100),
                     value(metrics.get('coarse_repeat_fraction'), 100), group['state'], group['peak_state']]) + '|')
    lines += ['', '上层入口和下层出口截面电流均取 +x 为正，孔电流向下为正。用两条闭合 H 回路和孔壁截面 Jz 复核电流。'
              '不均衡度取两孔电流幅值之差的绝对值除以幅值之和。P 取 SolidLoss，Rac = P / I有效²。', '']
    for pair in summary['pairs']:
        if pair['state'] == 'VERIFIED':
            a, b = (LAYOUTS.get(pair[key], pair[key]) for key in ('a', 'b'))
            lines += [f"{pair['hz'] / 1000:g} kHz，{b}相对{a}的回路电阻变化 {pair['R_b_over_a_minus_one']:+.4%}，"
                      f"不均衡度变化 {pair['imbalance_b_minus_a'] * 100:+.4f} 个百分点。", '']
    if summary['current_paths']:
        lines += ['箭头按截面相量的参考方向绘制。灰色虚线表示有反焊盘避让的悬浮铜层，重合投影以 1 + 2 标识。', '']
        lines.extend(f'![端口与孔电流投影]({path})' for path in summary['current_paths'])
        lines.append('')
    lines += ['## 采样峰值复核', '',
              f"固定背景长度上限 {rim['global_m'] * 1e6:g} µm，在{local}上设 "
              f"{spec['mesh_m']['coarse'] * 1e6:g} 和 {spec['mesh_m']['fine'] * 1e6:g} µm 长度上限。"
              '实际四面体数来自每次自适应记录。孔口采用理想直角，工艺圆角待实测。', '',
              f"各孔中心 ±{rim['half_span_m'] * 1e6:g} µm 窗口，在上层铜箔中面和距上下转角各向铜箔内偏 "
              f"{rim['offset_m'] * 1e6:g} µm 处采样。0° 和 90° 三分量平方和除以 2 后开方。"
              f"每个截面的两孔共同最大值同时检查网格差 |粗/细−1| ≤{limits['mesh_fraction']:.1%}、"
              f"{rim['pitch_m'] * 2e6:g} 与 {rim['pitch_m'] * 1e6:g} µm 嵌套采样差 ≤{rim['sampling_fraction']:.1%}。"
              f"原全板上层中面最大值保留网格判据。同档重复差 ≤{limits['repeat_fraction']:.1%}。", '',
              '|布局与频率|全板网格差 %|局部中面 %|上转角 %|下转角 %|最大步距差 %|最大重复差 %|四目标前沿或退出原因|',
              '|---|---:|---:|---:|---:|---:|---:|---|']
    for group, front in zip(summary['groups'], summary['pareto'], strict=True):
        keys = ['j_max_mesh_fraction', 'rim_mid_mesh_fraction', 'rim_upper_mesh_fraction',
                'rim_lower_mesh_fraction', 'rim_sampling_fraction', 'rim_repeat_fraction']
        deltas = [value(group['checks'].get(key), 100, 3) for key in keys]
        label = f"{LAYOUTS.get(group['layout'], group['layout'])} {group['hz'] / 1000:g} kHz"
        lines.append('|' + '|'.join([label, *deltas, str(front['rank'] or front['reason'])]) + '|')
    lines += ['', '四目标为总损耗、两孔不均衡度、所有采样截面最大 J 及孔组包络面积。各频率独立排序，电气与峰值同时合格的布局至少需要两个。'
              'P99 仅供诊断。所有极值均限所列离散截面，真实三维转角峰值待工艺和更细空间证据。', '',
              '|布局|网格 µm|四面体|上层全板|局部中面|上转角|下转角|原始记录|',
              '|---|---:|---:|---:|---:|---:|---:|---|']
    for row in rows:
        if 'rim_samples' not in row:
            continue
        peaks = [row['surface_grid_j_rms_max_a_m2'], *(row['rim_max_a_m2'][p] for p in PLANES)]
        lines.append('|' + '|'.join([row['case']['layout'], value(row['mesh_m'], 1e6, 1), str(row['tetrahedra']),
                     *(value(p, 1e-6, 3) for p in peaks), f"[{row['attempt']}](../{row['source']}/mesh.conv)"]) + '|')
    lines += ['', '表中 J 为 A/mm² 有效值。同一截面的两种布局和两档网格共用色标，青色十字标出每个窗口极值。重复求解逐条列出，图取每档第一次有效导出。', '']
    lines += [f"步距检查取各次运行和三个局部截面中最大的 |粗采样/密采样−1|。另将同一密网格按 x、y 各偏移 0 或 "
              f"{rim['pitch_m'] * 1e6:g} µm 分为四组。每组步距 {rim['pitch_m'] * 2e6:g} µm，"
              '四组极值写入每孔坐标表，预登记的零偏移组参与判定。', '']
    if any('section_loss_w_m' in s for row in rows for s in row.get('rim_samples', [])):
        lines += ['## 峰值位置与窗口发热', '',
                  '分别在上、下转角截面找出两孔中 J 最大的窗口。下表的半径从对应孔中心量起，'
                  f"名义孔壁外半径为 {(g['drill_m'] / 2 + g['plating_m']) * 1e6:g} µm。"
                  '平移范围取该孔四种采样原点得到的极值范围。', '',
                  '两孔窗口各自对 J有效² / σ 做平面梯形积分后相加，单位为 W/m。此量只描述指定高度每单位厚度的发热，'
                  '用于诊断局部积分和单点极值的敏感度。总损耗沿用原生体积分，排名沿用原峰值判据。', '',
                  '|布局|网格 µm|截面|峰值孔号|峰值半径 µm|平移后 J 范围 A/mm²|两孔窗口合计 W/m|运行号|',
                  '|---|---:|---|---:|---:|---:|---:|---|']
        for row in rows:
            for plane in ('upper', 'lower'):
                pair = [s for s in row.get('rim_samples', []) if s['plane'] == plane]
                if len(pair) != 2 or any('section_loss_w_m' not in s for s in pair):
                    continue
                top = max(pair, key=lambda s: s['j_a_m2'])
                shifted = top['offset_peaks_a_m2']
                loss = sum(s['section_loss_w_m'] for s in pair)
                layout = row['case']['layout']
                lines.append('|' + '|'.join([LAYOUTS.get(layout, layout), value(row['mesh_m'], 1e6, 1),
                             TITLES[plane], str(top['via'] + 1), value(top['radius_m'], 1e6, 2),
                             f'{min(shifted)*1e-6:.2f}–{max(shifted)*1e-6:.2f}', f'{loss:.5f}', row['attempt']]) + '|')
        lines.append('')
    for name in summary['figures']:
        if name.startswith('checks_'):
            lines += [f'![两档网格与步距差异]({name})', '']
        elif name.startswith('rim_'):
            lines += [f"![{TITLES[name.split('_')[2]]}]({name})", '']
        else:
            lines += [f'![全板电流密度与磁通密度 {name}]({name})', '']
    lines += ['## 模型与复跑', '',
              f"铜箔 {g['length_m'] * 1e3:g} × {g['width_m'] * 1e3:g} mm，厚 {g['foil_m'] * 1e6:g} µm。"
              f"成品孔径 {g['drill_m'] * 1e6:g} µm，孔铜厚 {g['plating_m'] * 1e6:g} µm，"
              f"铜电导率 {spec['material']['sigma_s_m'] / 1e6:g} MS/m，等温 {spec['material']['temperature_c']:g} ℃，"
              f"交流激励 {spec['current_peak_a']:g} A 峰值。配置和判据见[预登记](../preregistered.json)。", '',
              '~~~powershell', f"python scripts/experiment020.py --config {spec['output']}/preregistered.json --live --replicate --report",
              '~~~', '', '全部选中项的电气和峰值判据均通过时命令返回 0。超限、缺解和运行故障分别见[摘要](summary.json)与[失败记录](failures.json)。']
    temp = dest / 'brief.part'
    temp.write_text('\n'.join(lines) + '\n', encoding='utf8')
    temp.replace(dest / '研究简报.md')
