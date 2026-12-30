"""Read back an R2 study and independently process the 9:4:4 LLC hot-start window."""
from __future__ import annotations

import argparse
import copy
import csv
import json
from pathlib import Path
import sys

import matplotlib
matplotlib.use('Agg')
from matplotlib import pyplot as plt
from matplotlib.font_manager import fontManager
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from audit_v1_design import audit, read, require
from planarmag.studio import loss_analyzer, wave_feedback
from planarmag.studio.auto_design import write_json


def thermal_sensitivity(candidate):
    project = copy.deepcopy(candidate['project'])
    require(project['core']['material'] == '3C95', 'This sensitivity example requires 3C95')
    project['thermal'].update(rth_winding_ambient_k_per_w=10.0, rth_core_ambient_k_per_w=5.0,
                              explicit_thermal_inputs=True, loss_nodes={'p_other_w': 'winding', 'p_via_w': 'winding'})
    project['core'].update(record_id='ferroxcube_3c95_row18', allow_extrapolation=True)
    losses = loss_analyzer.analyze_losses(project)
    require(losses['summary']['layout_hash'] == candidate['layout_hash'], 'Changed routed layout')
    iteration = wave_feedback.electrothermal(project, losses)
    return dict(id=candidate['id'], layout_hash=candidate['layout_hash'], inputs=project,
                method='Temperature-dependent analytical losses. Assumed thermal resistances. Excluded from ranking.',
                initial_losses=losses['summary'], iteration=iteration, hardware='NOT_RELEASED')


def plot_front(rows, folder):
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.7), layout='constrained')
    labels = [r['id'] for r in rows]
    winding = np.array([r['copper_loss_w'] for r in rows]) * 1000
    total = np.array([r['conduction_loss_w'] for r in rows]) * 1000
    peak = np.array([r['via_peak_j_proxy_a_mm2'] for r in rows])
    axes[0].barh(labels, winding, label='FEMM 交流截面折算', color='#17557D', height=.43)
    bars = axes[0].barh(labels, total - winding, left=winding, height=.43, label='端接直流估计', color='#64B7B2')
    axes[0].bar_label(bars, labels=[f'{p:.2f}' for p in total], padding=4)
    axes[0].set(xlim=(0, 1.25 * max(total)), xlabel='导通损耗估计  (mW)')
    axes[0].legend(loc='lower center', ncol=2, bbox_to_anchor=(.5, 1), frameon=False, fontsize=9)
    bars = axes[1].barh(labels, peak, height=.43, color='#237D7A')
    for index, value in enumerate(peak):
        axes[1].text(.96 * value, index, f'{value:.2f}', ha='right', va='center', color='white')
    limit = rows[0]['project']['constraints'].get('via_peak_j_proxy_limit_a_mm2')
    if limit:
        axes[1].axvline(limit, color='#B95026', ls='--', lw=1.5)
        axes[1].set_title(f'虚线为本次初筛上限 {limit:g} A/mm²', fontsize=10, pad=12)
    axes[1].set(xlim=(0, 1.24 * max(max(peak), limit or 0)), xlabel='直流导轨估算孔壁峰值  (A/mm²)')
    for ax in axes:
        ax.invert_yaxis()
        ax.spines[['top', 'right', 'left']].set_visible(False)
        ax.grid(axis='x', alpha=.16)
        ax.set_axisbelow(True)
    fig.savefig(folder / 'front.png', dpi=180)
    plt.close(fig)


def wave_review(source, folder):
    feedback = wave_feedback.apply_waveform(wave_feedback.r16k_project(), source)
    require(feedback['ok'], feedback.get('reasons'))
    window = feedback['window']
    require(window['steady_20plus20'] == 'PASS', '20+20 qualification required')
    write_json(folder / 'waveform.json', feedback)
    reference = wave_feedback.r16k_square_reference(feedback['project'], sigma_s_m=58e6, temperature_c=20)
    write_json(folder / 'square_reference.json', reference)
    with (folder / 'branch_spectrum.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['branch', 'channel', 'order', 'hz', 'plecs_resistor_loss_w', 'square_rdc_loss_w'])
        for branch, resistor in window['resistor_spectrum'].items():
            section = reference.get('branches', {}).get(branch)
            for h, loss in enumerate(resistor['loss_by_order_w']):
                writer.writerow([branch, resistor['channel'], h, h * window['frequency_hz'], loss,
                                 section['loss_by_order_w'][h] if section else None])
            writer.writerow([branch, resistor['channel'], 'residual', None, resistor['residual_w'],
                             section['residual_w'] if section else None])
    with np.load(source / 'wave.npz', allow_pickle=False) as data:
        t, values = data['t'], data['values']
    edges = np.flatnonzero((values[:-1, 12] < .5) & (values[1:, 12] >= .5)) + 1
    ticks = (t[edges - 1] + t[edges]) / 2
    duration = ticks[-1] - ticks[-41]
    require(abs(40 / duration / window['frequency_hz'] - 1) < 1e-9, 'Switching frequency differs')
    samples = (t >= ticks[-41]) & (t < ticks[-1])
    current = values[samples][:, [0, 6, 7]]
    energy_rate = 0.0125 * current[:, 0]**2 + 0.00371405 * (current[:, 1]**2 + current[:, 2]**2)
    require(abs(energy_rate.mean() / window['winding_resistors_w'] - 1) < .001, 'Independent winding loss')
    keep = (t >= ticks[-4]) & (t <= ticks[-1])
    us = 1e6 * (t[keep] - ticks[-4])
    ir, im, vp, ia, ib = values[keep][:, [0, 1, 5, 6, 7]].T
    a, b = window['effective_ratios']
    fig, axes = plt.subplots(3, 1, sharex=True, figsize=(10, 5.8), layout='constrained')
    groups = [('电压  (V)', [('原边', vp), ('副边 A 折算', vp / a), ('副边 B 折算', -vp / b)]),
              ('原边电流  (A)', [('谐振', ir), ('励磁', im), ('折算负载', ir - im)]),
              ('副边电流  (A)', [('支路 A', ia), ('支路 B', ib)])]
    for ax, (unit, series) in zip(axes, groups):
        for (label, signal), color in zip(series, ['#155780', '#BF5929', '#178477']):
            ax.plot(us, signal, label=label, lw=1.35, color=color)
        ax.grid(alpha=.18)
        ax.set_ylabel(unit)
        ax.legend(loc='center left', bbox_to_anchor=(1, .5), frameon=False, fontsize=9)
        ax.spines[['top', 'right']].set_visible(False)
    axes[-1].set_xlabel('相对时间  (μs)')
    fig.suptitle(f"PLECS  100 W LLC  ·  9:4:4  ·  {window['frequency_hz']/1000:.3f} kHz  ·  40 个整周期中的最后 3 个周期")
    fig.savefig(folder / 'waveform.png', dpi=180)
    plt.close(fig)
    return reference['status']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('study', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--wave', type=Path, help='Independent 100 W LLC 9:4:4 study only')
    parser.add_argument('--thermal-demo', action='store_true', help='Assume 10 and 5 K/W for 3C95 sensitivity')
    args = parser.parse_args()
    installed = {f.name for f in fontManager.ttflist}
    for family in ('Microsoft YaHei', 'Noto Sans CJK SC', 'SimHei', 'SimSun'):
        if family in installed:
            plt.rcParams['font.family'] = family
            break
    native = audit(args.study)
    rows = read(args.study / 'study.json')['reranked']
    require(rows, 'Expected a nonempty verified front')
    args.out.mkdir(parents=True, exist_ok=False)
    write_json(args.out / 'audit.json', native)
    plot_front(rows, args.out)
    if args.thermal_demo:
        for candidate in rows:
            thermal = thermal_sensitivity(candidate)
            write_json(args.out / (candidate['id'] + '-thermal.json'), thermal)
            print(candidate['id'], thermal['iteration']['status'], thermal['iteration']['result']['converged'])
    if args.wave:
        print('9:4:4', wave_review(args.wave, args.out))


if __name__ == '__main__':
    main()
