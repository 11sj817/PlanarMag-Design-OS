"""Recompute current density and via current from PM020 field files. CSV goes to stdout."""
import argparse
import csv
import json
import math
import sys
from pathlib import Path

import numpy as np


def require(condition, message):
    if not condition:
        raise ValueError(message)


def phases(folder, name, ac):
    data = np.loadtxt(folder / f'{name}_0.fld', skiprows=2)
    cells = data[:, 3:]
    if ac:
        later = np.loadtxt(folder / f'{name}_90.fld', skiprows=2)
        require(np.array_equal(data[:, :3], later[:, :3]), f'{name} phase registration')
        cells = (cells - 1j * later[:, 3:]) / math.sqrt(2)
    return data[:, :3], cells


def via_current(folder, center, index, radius_um):
    # Clockwise traversal viewed from above, positive current flows down the hole.
    integral = 0j
    half = radius_um * 1e-6
    for side, axis, sign in [('xhi', 0, 1), ('yhi', 1, -1), ('xlo', 0, -1), ('ylo', 1, 1)]:
        xyz, h = phases(folder, f'loop{index}_{radius_um}_{side}', True)
        require(h.shape == (256, 1), 'H field dimension')
        edge = center[1-axis] + (half if side.endswith('hi') else -half)
        require(np.allclose(xyz[:, 1-axis], edge, rtol=0, atol=1e-11), f'H path {side}')
        points = xyz[:, axis]
        step = 2 * half / len(points)
        require(np.allclose(np.diff(points), step, rtol=1e-8, atol=1e-13), 'H path step')
        require(math.isclose(float(points.mean()), center[axis], abs_tol=1e-11), 'H path centre')
        integral += sign * step * sum(h[:, 0])
    return integral


def wall_loss(folder, spec, layout, ac):
    """Estimate axial Joule loss with a constant section along the free barrel length."""
    g = spec['geometry']
    length = g['height_m'] - 2 * g['foil_m']
    inner = g['drill_m'] / 2
    losses = []
    for index, center in enumerate(spec['layouts'][layout]):
        points, j = phases(folder, f'via{index}', ac)
        x, y = [np.unique(points[:, axis]) for axis in (0, 1)]
        require(len(x) * len(y) == len(points) and min(len(x), len(y)) > 1, 'wall sampling grid')
        area = float(np.diff(x).mean() * np.diff(y).mean())
        radius = np.hypot(*(points[:, :2] - center).T)
        ring = (radius >= inner) & (radius <= inner + g['plating_m'])
        density = j[ring, 0]
        # Facets in the DC model can export void cells at the nominal metal boundary.
        if not ac:
            void = np.isnan(density)
            margin = np.minimum(radius[ring] - inner, inner + g['plating_m'] - radius[ring])
            require(np.all(margin[void] <= math.sqrt(area)), 'missing DC metal sample')
            density = density[~void]
        require(np.isfinite(density).all() and len(density), 'invalid wall field')
        density2 = math.fsum(density.real**2 + density.imag**2)
        losses.append(density2 * area * length / spec['material']['sigma_s_m'])
    return losses


def check(folder, row):
    ac = int(row['hz']) > 0
    spec = json.loads((folder / 'job.json').read_bytes())['spec']
    geometry = spec['geometry']
    centers = spec['layouts'][row['layout']]
    xyz, j = phases(folder, 'J', ac)
    require(j.shape == (14400, 3), 'J field dimension')
    distance = np.minimum.reduce([np.hypot(*(xyz[:, :2] - c).T) for c in centers])
    if not ac:
        empty = np.isnan(j).all(axis=1)
        require(np.all(distance[empty] <= geometry['drill_m']/2), 'DC void')
        j[empty] = 0
    require(np.isfinite(j).all(), 'non-finite current density')
    density = np.sqrt(np.sum(j.real**2 + j.imag**2, axis=1))
    peak = int(np.argmax(density))
    p99 = float(np.quantile(density, 0.99))
    require(np.allclose([density[peak], p99], [float(row['surface_grid_j_rms_max_a_m2']),
            float(row['j_p99_a_m2'])], rtol=1e-10), 'J maxima or quantile')
    require(np.allclose(xyz[peak], json.loads(row['j_max_xyz_m']), atol=1e-13, rtol=0), 'J peak point')
    outer = geometry['drill_m']/2 + geometry['plating_m']
    losses = wall_loss(folder, spec, row['layout'], ac)
    require(np.allclose(losses, json.loads(row['barrel_jz_estimate_w']), rtol=1e-10, atol=1e-14), 'wall loss')
    heat = json.loads(row['volume_w'])
    rest = heat['Top'] - sum(losses)
    require(math.isclose(rest, float(row['foil_and_spreading_estimate_w']), rel_tol=1e-10), 'remaining copper')
    require(math.isclose(sum(heat.values()), float(row['loss_w']), rel_tol=spec['limits']['power_fraction']), 'total loss')
    result = {'case_id': row['case_id'], 'attempt': row['attempt'], 'grid_step_um': float(np.diff(xyz[:2,1])[0]*1e6),
              'J_max_A_mm2': density[peak]/1e6, 'J_p99_A_mm2': p99/1e6,
              'x_mm': xyz[peak,0]*1e3, 'y_mm': xyz[peak,1]*1e3, 'r_nearest_um': distance[peak]*1e6,
              'r_minus_outer_um': (distance[peak] - outer)*1e6, 'B_max_mT': None, 'H_path_error_fraction': None,
              'via1_est_uW': losses[0]*1e6, 'via2_est_uW': losses[1]*1e6,
              'foil_turn_est_uW': rest*1e6, 'floating_uW': heat.get('Floating', 0.)*1e6,
              'total_uW': float(row['loss_w'])*1e6}
    if ac:
        bxyz, b = phases(folder, 'B', True)
        require(np.array_equal(xyz[:,:2], bxyz[:,:2]), 'B and J xy grid')
        maximum = float(np.sqrt(np.sum(b.real**2 + b.imag**2, axis=1)).max())
        require(math.isclose(maximum, float(row['b_rms_grid_max_t']), rel_tol=1e-10), 'B maximum')
        result['B_max_mT'] = maximum * 1000
        differences = []
        for i, center in enumerate(centers):
            ref = complex(float(row[f'via{i+1}_a_re']), float(row[f'via{i+1}_a_im']))
            inner, outer_loop = [via_current(folder, center, i, r) for r in (260, 380)]
            require(abs(inner - ref) < 1e-10, 'reported via current and H integral')
            differences.append(abs(inner - outer_loop)/float(row['drive_rms_a']))
        require(max(differences) <= spec['limits']['via_sum_fraction'], 'H contour sensitivity')
        result['H_path_error_fraction'] = max(differences)
    return result


def plot_comparison(rows, fields, path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    def average(records, layout, quantity):
        cases = [r for r in records if r['case_id'] == f'landed.{layout}.400000.fine']
        require(cases, '400 kHz landed pair required')
        return math.fsum(quantity(r) for r in cases)/len(cases)

    def current(row, hole):
        return math.hypot(float(row[f'via{hole}_a_re']), float(row[f'via{hole}_a_im']))

    layouts = ['axial', 'transverse']
    currents = [average(rows, layout, lambda row: current(row, hole)) for layout in layouts for hole in (1, 2)]
    terms = [lambda r: r['via1_est_uW']+r['via2_est_uW'], lambda r: r['foil_turn_est_uW'],
             lambda r: r['floating_uW'], lambda r: r['total_uW']]
    delta = [average(fields, 'transverse', term) - average(fields, 'axial', term) for term in terms]
    require(abs(sum(delta[:3])-delta[3]) < 0.001, 'loss components and total')
    ink, gray = '#162D42', '#506578'
    teal, blue, rust = '#087F75', '#285EA0', '#B7502B'
    plt.rcParams.update({'font.sans-serif': ['Microsoft YaHei', 'Noto Sans CJK SC', 'SimHei'],
                         'axes.unicode_minus': False, 'text.color': ink, 'font.size': 11})
    fig, (a, b) = plt.subplots(1, 2, figsize=(12.8, 5.9))
    fig.subplots_adjust(left=.117, right=.965, bottom=.242, top=.70, wspace=.42)
    fig.text(.035, .884, '400 kHz 带焊盘双过孔的纵排与横排对照', size=20, weight='bold')
    fig.text(.036, .818, 'Maxwell 3D    /    12 × 3 mm 铜箔    /    铜温 20 ℃    /    正弦电流峰值 1 A    /    细网格 0.15 mm', color=gray, size=11)
    a.set_title('每孔电流幅值（A，有效值）', loc='left', pad=13, size=13, weight='bold')
    a.barh(range(4), currents, height=.54, color=[blue, blue, teal, teal])
    a.set_yticks(range(4), ['纵排 · 近孔','纵排 · 远孔','横排 · 孔 1','横排 · 孔 2'])
    a.set_xlim(0, max(currents)*1.28)
    for i, value in enumerate(currents):
        a.text(value+.009, i, f'{value:.4f}', va='center', size=11)
    b.set_title('横排减纵排的损耗变化（µW）', loc='left', pad=13, size=13, weight='bold')
    b.set_yticks(range(4), ['两孔轴向估计','铜箔与过渡区估计','浮置层','总损耗'])
    b.barh(range(4), delta, height=.54, color=[teal, rust, gray, ink])
    pad = (max([0, *delta])-min([0, *delta]))*.25
    b.set_xlim(min([0, *delta])-pad, max([0, *delta])+pad)
    b.axvline(0, color=gray, linewidth=1)
    for i, value in enumerate(delta):
        label = f'{value:+.4f}' if abs(value)<.01 else f'{value:+.2f}'
        b.text(value+math.copysign(1.0, value), i, label, va='center', ha='left' if value>=0 else 'right', size=11)
    for ax in (a, b):
        ax.set_ylim(3.55, -.55)
        ax.set_axisbelow(True)
        ax.grid(axis='x', color='#DFE6EB', linewidth=.8)
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, pad=6, labelcolor=gray)
        ax.axhline(1.5 if ax is a else 2.5, color='#D3DCE4')
    fig.text(.036, .088, '总损耗取自 SolidLoss。孔壁轴向损耗按中截面电流密度积分估算，铜箔及过渡区取主导体剩余损耗。', size=10.5, color=gray)
    with path.open('xb') as stream:
        fig.savefig(stream, format='png', dpi=190)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('experiment', type=Path, help='Experiment directory with report and runs')
    parser.add_argument('--plot', type=Path, help='New PNG for the PM020 400 kHz landed comparison')
    options = parser.parse_args()
    base = options.experiment
    with (base/'report/terminals.csv').open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    require(rows, 'empty terminal matrix')
    results = [check(base / row['source'], row) for row in rows]
    if options.plot:
        plot_comparison(rows, results, options.plot)
    writer = csv.DictWriter(sys.stdout, fieldnames=results[0].keys(), lineterminator='\n')
    writer.writeheader()
    writer.writerows(results)


if __name__ == '__main__':
    main()
