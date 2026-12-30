"""Reproduce the matched 400 kHz loss split and common-location field checks, read only."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

STUDY = Path(__file__).resolve().parents[1]
REFERENCE = STUDY.parent / 'PM020-20261229-01a2c024'


def read(file):
    return json.loads(file.read_text(encoding='utf8'))


def aligned_grid_error(directory, spec, case):
    """Use coincident sample positions on the full plane and the dense midplane grids."""
    common, error = 0, 0.
    span = spec['rim']['half_span_m']
    for angle in (0, 90):
        full = np.loadtxt(directory / f'J_{angle}.fld', skiprows=2)
        for index, center in enumerate(spec['layouts'][case['layout']]):
            window = np.abs(full[:, :2] - center).max(axis=1) <= span
            original = full[window]
            dense = np.loadtxt(directory / f'rim{index}_mid_{angle}.fld', skiprows=2)
            offsets = (original[:, :2] - center + span) / spec['rim']['pitch_m']
            index_x, index_y = np.rint(offsets).astype(int).T
            side = round(len(dense) ** .5)
            same = dense[index_x * side + index_y]
            np.testing.assert_allclose(original[:, :3], same[:, :3], atol=1e-15, rtol=0)
            delta = np.linalg.norm(original[:, 3:] - same[:, 3:], axis=1)
            reference = np.linalg.norm(original[:, 3:], axis=1).max()
            error = max(error, float(delta.max() / reference))
            common += len(original)
    if common == 0 or error > 1e-10:
        raise ValueError('inconsistent field at coincident locations')
    return {'coincident_phase_points': common, 'max_phase_vector_delta_over_section_max': error}


def check_loss_split(directory, spec, row):
    """Reintegrate axial heat over the free height from two saved phase cuts."""
    g = spec['geometry']
    inner = g['drill_m'] / 2
    outer = inner + g['plating_m']
    height = g['height_m'] - 2 * g['foil_m']
    walls = []
    for i, center in enumerate(spec['layouts'][row['case']['layout']]):
        a, b = [np.loadtxt(directory / f'via{i}_{angle}.fld', skiprows=2) for angle in (0, 90)]
        np.testing.assert_array_equal(a[:, :3], b[:, :3])
        np.testing.assert_allclose(a[:, 2], g['height_m'] / 2, rtol=0, atol=1e-15)
        area = 1.
        for axis in (0, 1):
            grid = np.unique(a[:, axis])
            np.testing.assert_allclose(np.diff(grid), 2 * outer / len(grid), rtol=1e-10, atol=0)
            area *= (grid[-1] - grid[0]) / (len(grid) - 1)
        r = np.hypot(*(a[:, :2] - center).T)
        mask = (inner <= r) & (r <= outer)
        mean_square = .5 * (a[mask, 3]**2 + b[mask, 3]**2)
        walls.append(math.fsum(mean_square) * area * height / spec['material']['sigma_s_m'])
    top, floating = [float((directory / name).read_text().splitlines()[-1])
                     for name in ('Top.loss', 'Floating.loss')]
    np.testing.assert_allclose(walls, row['barrel_jz_estimate_w'], rtol=1e-9, atol=0)
    np.testing.assert_allclose(top - sum(walls), row['foil_and_spreading_estimate_w'], rtol=1e-9, atol=0)
    np.testing.assert_allclose(floating, row['volume_w']['Floating'], rtol=1e-9, atol=0)
    np.testing.assert_allclose(top + floating, row['loss_w'], rtol=1e-6, atol=0)


def records(folder):
    summary = read(folder / 'report/summary.json')
    spec = read(folder / 'preregistered.json')
    selected = []
    for attempt in summary['attempts']:
        row = read(folder / 'analysis' / attempt / 'result.json')
        c = row['case']
        if c.get('landed') and c['hz'] == 400000:
            if row['state'] != 'VERIFIED':
                raise ValueError('missing electrical acceptance ' + attempt)
            check_loss_split(folder / row['source'], spec, row)
            selected.append(row)
    return selected


def compare(rows):
    by_mesh = {}
    for mesh in ('coarse', 'fine'):
        stats = {}
        for layout in ('axial', 'transverse'):
            runs = [r for r in rows if r['case']['mesh'] == mesh and r['case']['layout'] == layout]
            if len(runs) < (2 if mesh == 'coarse' else 1):
                raise ValueError('missing replicate or mesh')
            values = []
            for row in runs:
                via = sum(row['barrel_jz_estimate_w'])
                foil = row['foil_and_spreading_estimate_w']
                isolated = row['volume_w']['Floating']
                np.testing.assert_allclose(via + foil + isolated, row['loss_w'], atol=0, rtol=1e-6)
                values.append([row['R_ohm'] * 1e3, row['unbalance'] * 100, via * 1e6, foil * 1e6,
                               isolated * 1e6, row['loss_w'] * 1e6, row['surface_grid_j_rms_max_a_m2'] * 1e-6])
            names = ['R_mohm', 'mismatch_pct', 'wall_est_uW', 'foil_turn_est_uW', 'floating_uW', 'total_uW', 'full_J_A_mm2']
            if all(r.get('rim_samples') for r in runs):
                for plane in ('mid', 'upper', 'lower'):
                    names.append(plane + '_heat_W_per_m')
                    for data, row in zip(values, runs, strict=True):
                        data.append(math.fsum(s['section_loss_w_m'] for s in row['rim_samples'] if s['plane'] == plane))
            stats[layout] = dict(zip(names, np.mean(values, axis=0).tolist(), strict=True))
        stats['transverse_minus_axial'] = {name: stats['transverse'][name] - stats['axial'][name] for name in names}
        by_mesh[mesh] = stats
    return by_mesh


def main():
    spec = read(STUDY / 'preregistered.json')
    baseline = read(REFERENCE / 'preregistered.json')
    for key in ('material', 'geometry', 'layouts', 'ports', 'current_peak_a', 'solver', 'limits', 'versions'):
        if spec[key] != baseline[key]:
            raise ValueError('benchmark drift ' + key)
    fresh = records(STUDY)
    comparison = {'original': compare(records(REFERENCE)), 'local': compare(fresh), 'common_grid': {}}
    for key in ('original', 'local'):
        result = comparison[key]
        delta = result['fine']['transverse_minus_axial']
        result['fine_R_change_pct'] = 100 * delta['R_mohm'] / result['fine']['axial']['R_mohm']
        result['mesh_change_pct'] = {
            layout: {name: 100 * (result['coarse'][layout][name] / value - 1)
                     for name, value in result['fine'][layout].items() if name.endswith('W_per_m') or name == 'R_mohm'}
            for layout in ('axial', 'transverse')}
    for row in fresh:
        grid = aligned_grid_error(STUDY / row['source'], spec, row['case'])
        comparison['common_grid'][row['attempt']] = grid
    print(json.dumps(comparison, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
