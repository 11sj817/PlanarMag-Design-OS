"""Replay the registered 400 kHz fields on all translated subgrids, without interpolation."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

PLANES = ('mid', 'upper', 'lower')
LAYOUTS = ('axial', 'transverse')


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def field(folder, receipt, name):
    phases = []
    for angle in (0, 90):
        file = folder / f'{name}_{angle}.fld'
        if digest(file) != receipt['files'][file.name]:
            raise ValueError('field changed ' + str(file))
        phases.append(np.loadtxt(file, skiprows=2))
    a, b = phases
    np.testing.assert_array_equal(a[:, :3], b[:, :3])
    if a.shape[1] != 6 or not all(np.isfinite(data).all() for data in phases):
        raise ValueError('missing vector data')
    rms = np.sqrt(np.sum(a[:, 3:]**2 + b[:, 3:]**2, axis=1) / 2)
    return a[:, :3], rms * 1e-6


def replay(folder, record, spec):
    receipt = read(folder / 'receipt.json')
    if digest(folder / 'receipt.json') != record['receipt_sha256'] or receipt['returncode'] != 0:
        raise ValueError('invalid raw receipt')
    case = record['case']
    rim = spec['rim']
    pitch = rim['pitch_m']
    n = round(rim['half_span_m'] / pitch)
    if n != 100 or pitch != 2.5e-6 or case['hz'] != 400000 or read(folder / 'job.json')['spec'] != spec:
        raise ValueError('this diagnostic uses the registered 201 by 201 grid at 400 kHz')
    centers = spec['layouts'][case['layout']]
    points, whole = field(folder, receipt, 'J')
    locations = np.any([np.max(np.abs(points[:, :2] - c), axis=1) < rim['half_span_m'] for c in centers], axis=0)
    if locations.sum() != 200:
        raise ValueError('expected 100 original midplane points per via')
    native_mid = whole[locations].max()
    steps = np.arange(-n, n+1) * pitch
    for plane in PLANES:
        grids = []
        for via, center in enumerate(centers):
            xyz, magnitude = field(folder, receipt, f'rim{via}_{plane}')
            dim = 2 * n + 1
            xy = xyz[:, :2].reshape(dim, dim, 2)
            np.testing.assert_allclose(xy[:, :, 0] - center[0] - steps[:, None], 0, atol=1e-14)
            np.testing.assert_allclose(xy[:, :, 1] - center[1] - steps[None, :], 0, atol=1e-14)
            grids.append(magnitude.reshape(dim, dim))
        # The same registration applies to both via centers, which are separated by 1000 µm.
        maximum = np.maximum(*grids)
        peak = maximum.max()
        np.testing.assert_allclose(peak, record['rim_max_a_m2'][plane] * 1e-6, rtol=1e-12, atol=0)
        for stride in (1, 2, 4, 10, 20):
            values = np.array([[maximum[x::stride, y::stride].max() for y in range(stride)]
                               for x in range(stride)])
            if values.max() != peak:
                raise ValueError('subgrids omit a sampled maximum')
            if stride == 2:
                np.testing.assert_allclose(1 - values[0, 0] / peak, record['rim_sampling_fraction'][plane], atol=1e-12)
            if plane == 'mid' and stride == 20:
                # Original 50 µm cell centers begin 25 µm inside both edges of the window.
                np.testing.assert_allclose(values[10, 10], native_mid, rtol=1e-12, atol=0)
            yield {'attempt':record['attempt'], 'layout':case['layout'], 'mesh':case['mesh'], 'plane':plane,
                   'step_um':pitch * stride * 1e6, 'origins':values.size, 'dense_A_mm2':peak,
                   'origin_00_A_mm2':values[0, 0], 'min_A_mm2':values.min(), 'median_A_mm2':np.median(values),
                   'max_A_mm2':values.max(), 'max_drop_pct':100 * (1 - values.min() / peak),
                   'native_mid_in_windows_A_mm2':native_mid if plane == 'mid' else '',
                   'native_mid_whole_A_mm2':whole.max() if plane == 'mid' else ''}


def draw(records, target):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    plt.rcParams.update({'font.family':'Microsoft YaHei', 'axes.unicode_minus':False, 'font.size':10,
                         'text.color':'#1e3341', 'axes.labelcolor':'#1e3341'})
    fig, axes = plt.subplots(1, 3, figsize=(12.5, 4.95), sharey=True)
    fig.subplots_adjust(left=.08, right=.985, bottom=.22, top=.71, wspace=.14)
    fig.text(.032, .90, '改变采样起点后，局部电流密度峰值能差多少？', fontsize=18, weight='bold')
    fig.text(.033, .813, '400 kHz   /   局部网格上限 10 µm   /   每孔 500 × 500 µm 窗口   /   取两孔共同最大值', color='#526876')
    colors=['#155783','#bc5915']
    steps=[2.5,5,10,25,50]
    for ax, plane, title in zip(axes, PLANES, ('上层铜箔中面', '上转角内偏 5 µm', '下转角内偏 5 µm')):
        for k, layout in enumerate(LAYOUTS):
            data=[r for r in records if r['plane']==plane and r['layout']==layout and r['mesh']=='fine']
            if not data:
                raise ValueError('missing fine solution for ' + layout)
            first = min(r['attempt'] for r in data)
            data = [r for r in data if r['attempt'] == first]
            x=np.arange(len(steps)) + (k - .5)*.27
            low=[r['min_A_mm2'] for r in data]
            high=[r['max_A_mm2'] for r in data]
            ax.vlines(x,low,high,colors=colors[k],lw=3,alpha=.8)
            ax.scatter(x,[r['median_A_mm2'] for r in data],s=39,c=colors[k],ec='white',lw=.8,zorder=3)
            if plane=='mid':
                ax.scatter(x[-1],data[-1]['native_mid_in_windows_A_mm2'],s=50,marker='x',color='#172b35',zorder=4)
        ax.set_xticks(range(len(steps)),steps)
        ax.set(xlim=(-.5,4.5),ylim=(0,47),xlabel='取样步距（µm）')
        ax.set_title(title,fontsize=12,pad=10)
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, pad=5)
        ax.set_axisbelow(True)
        ax.grid(axis='y',color='#e2e9ee')
    axes[0].set_ylabel('采样峰值（A/mm²，有效值）')
    handles=[Line2D([],[],marker='o',color=c,lw=2,label=t) for c,t in zip(colors,('纵排','横排'))]
    fig.legend(handles=handles,frameon=False,ncols=2,loc='upper right',bbox_to_anchor=(.98,.951))
    fig.text(.033,.047,'竖线为采样原点平移后的极值范围，圆点为中位数，叉号为全板网格在两孔窗口内的结果。同布局、同截面各档从同一组原始场数据抽取。',fontsize=10,color='#526876')
    with target.open('xb') as stream:
        fig.savefig(stream,format='png',dpi=170)
    plt.close(fig)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('experiment',type=Path)
    parser.add_argument('--plot',type=Path)
    args=parser.parse_args()
    base=args.experiment
    summary=read(base/'report/summary.json')
    spec=read(base/'preregistered.json')
    if spec.get('rim', {}).get('selection') != 'transition_bands' or spec['mesh_m']['fine'] != 10e-6:
        raise ValueError('expected the 10 µm transition band study')
    records=[]
    for attempt, signature in summary['attempts'].items():
        row=read(base/'analysis'/attempt/'result.json')
        if row['receipt_sha256']!=signature:
            raise ValueError('summary and record differ')
        records.extend(replay(base/row['source'],row,spec))
    if not records:
        raise ValueError('empty terminal report')
    if args.plot:
        draw(records,args.plot)
    writer=csv.DictWriter(sys.stdout,fieldnames=list(records[0]),lineterminator='\n')
    writer.writeheader()
    writer.writerows(records)


if __name__=='__main__':
    main()
