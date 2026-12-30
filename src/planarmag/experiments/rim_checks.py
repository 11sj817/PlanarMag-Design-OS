"""Verify the saved wall mesh and compare fixed physical sections across native solves."""
from __future__ import annotations

import math
import re

import numpy as np

from planarmag.experiments.terminal_checks import field

PLANES = ('mid', 'upper', 'lower')


def mesh_readback(project, spec, case, rb):
    """Check the saved operation against the intended contact areas and the solver face IDs."""
    g, rim = spec['geometry'], spec['rim']
    inner = g['drill_m'] / 2
    outer = inner + g['plating_m']
    free_height = g['height_m'] - 2 * g['foil_m']
    wall_area = 2 * math.pi * outer * free_height
    pad_area = math.pi * ((g['pad_m'] / 2) ** 2 - inner ** 2)
    areas = {'wall': wall_area, 'upper': pad_area, 'lower': pad_area}
    if rim['selection'] == 'transition_bands':
        width = rim['band_width_m']
        areas = {}
        for end in ('upper', 'lower'):
            areas[end + '_wall'] = 2 * math.pi * outer * width
            areas[end + '_foil'] = math.pi * ((outer + width) ** 2 - outer ** 2)
        foil = g['width_m'] * g['length_m'] - 2 * math.pi * inner ** 2
        volume = 2 * ((foil + 2 * pad_area) * g['foil_m'] + math.pi * (outer ** 2 - inner ** 2) * free_height)
        volumes = rb['copper_volume_m3']
        if len(volumes) != 2 or not all(math.isclose(v, volume, rel_tol=1e-6) for v in volumes):
            raise ValueError('copper volume differs from nominal')
    expected = {(i, side) for i in (0, 1) for side in areas}
    faces = rb['rim_faces']
    ids = {face['id'] for face in faces}
    if len(faces) != len(expected) or len(ids) != len(expected) or {(f['via'], f['side']) for f in faces} != expected:
        raise ValueError('incomplete rim face selection')
    if ids.intersection(rb['face_ids']) or ids != set(rb['rim_mesh']['Faces']):
        raise ValueError('rim face IDs conflict with terminals or mesh')
    for face in faces:
        area = areas[face['side']]
        if not math.isclose(face['area_m2'], area, rel_tol=1e-6):
            raise ValueError('wrong wall or pad area')
    data = project.read_bytes().decode('latin1')
    if len(re.findall(r"(?m)^\s*MaxLength=", data)) != 2:
        raise ValueError('unexpected Maxwell length operations')
    for name, inside, length in [('CopperLength', True, rim['global_m']),
                                 ('RimLength', False, spec['mesh_m'][case['mesh']])]:
        ops = re.findall(rf"\$begin '{name}'(.*?)\$end '{name}'", data, re.S)
        if len(ops) != 1:
            raise ValueError('missing or repeated operation ' + name)
        lines = {line.strip() for line in ops[0].splitlines()}
        flags = {"Type='LengthBased'", 'Enabled=true', 'RestrictLength=true',
                 'RefineInside=' + str(inside).lower(), 'RestrictElem=' + str(inside).lower()}
        sizes = re.findall(r"MaxLength='([.0-9eE+-]+)mm'", ops[0])
        if not flags <= lines or len(sizes) != 1 or not math.isclose(float(sizes[0]) / 1000, length):
            raise ValueError('wrong mesh settings for ' + name)
        if inside:
            if "NumMaxElem='150000'" not in lines:
                raise ValueError('changed background element budget')
        else:
            selected = re.findall(r'Faces\(([0-9, ]+)\)', ops[0])
            if len(selected) != 1 or set(map(int, selected[0].split(','))) != ids:
                raise ValueError('saved assignment differs from rim faces')
    return float(sizes[0]) / 1000


def rim_grid(folder, spec, case, index, plane):
    g, rim = spec['geometry'], spec['rim']
    offset, pitch = rim['offset_m'], rim['pitch_m']
    x, y = spec['layouts'][case['layout']][index]
    z = {'mid': g['height_m'] - g['foil_m'] / 2,
         'upper': g['height_m'] - g['foil_m'] + offset, 'lower': g['foil_m'] - offset}[plane]
    n = round(rim['half_span_m'] / pitch)
    side = 2 * n + 1
    xyz, phasor = field(folder, f'rim{index}_{plane}', side * side)
    steps = np.arange(-n, n + 1) * pitch
    coords = xyz.reshape(side, side, 3)
    if (not np.allclose(coords[:, :, 0], x + steps[:, None], atol=1e-12, rtol=0)
            or not np.allclose(coords[:, :, 1], y + steps[None, :], atol=1e-12, rtol=0)
            or not np.allclose(coords[:, :, 2], z, atol=1e-12, rtol=0)):
        raise ValueError('rim field coordinates or units')
    rms = np.linalg.norm(phasor, axis=1).reshape(side, side) / math.sqrt(2)
    if not np.isfinite(rms).all() or rms.max() <= 0:
        raise ValueError('invalid rim field magnitude')
    return coords, rms


def sampled_peaks(folder, spec, case):
    samples = []
    pitch = spec['rim']['pitch_m']
    sigma = spec['material']['sigma_s_m']
    for index in (0, 1):
        center = spec['layouts'][case['layout']][index]
        for plane in PLANES:
            xyz, rms = rim_grid(folder, spec, case, index, plane)
            peak = np.unravel_index(rms.argmax(), rms.shape)
            shifted = [float(rms[dx::2, dy::2].max()) for dx in (0, 1) for dy in (0, 1)]
            # Integrate the heat density across the fixed XY window, including zero in the bore.
            # A single slice yields W/m. It cannot replace the volume loss or the maximum J.
            heat = rms**2 / sigma
            cells = (heat[1:, 1:] + heat[1:, :-1] + heat[:-1, 1:] + heat[:-1, :-1]) / 4
            samples.append({'via': index, 'plane': plane, 'xyz_m': xyz[peak].tolist(),
                            'radius_m': math.dist(xyz[peak][:2], center),
                            'section_loss_w_m': float(cells.sum() * pitch**2),
                            'j_a_m2': float(rms[peak]), 'double_pitch_j_a_m2': shifted[0],
                            'offset_peaks_a_m2': shifted})
    maxima, sampling = {}, {}
    for plane in PLANES:
        pair = [s for s in samples if s['plane'] == plane]
        maxima[plane] = max(s['j_a_m2'] for s in pair)
        sampling[plane] = abs(max(s['double_pitch_j_a_m2'] for s in pair) / maxima[plane] - 1)
    return {'rim_samples': samples, 'rim_max_a_m2': maxima, 'rim_sampling_fraction': sampling,
            'rim_global_mesh_m': spec['rim']['global_m'], 'rim_pitch_m': spec['rim']['pitch_m']}


def assess_peaks(runs, spec, checks):
    """Keep the original full-plane maximum gate and require each added section to pass too."""
    limits = spec['limits']
    coarse = [r for r in runs if r['case']['mesh'] == 'coarse']
    fine = [r for r in runs if r['case']['mesh'] == 'fine']
    if len(coarse) < 2 or not fine or any('rim_samples' not in r for r in runs):
        return {'peak_state': 'BLOCKED', 'peak_reasons': ['missing_rim_mesh_or_repeat']}
    failures = []
    if checks['j_max_mesh_fraction'] > limits['mesh_fraction']:
        failures.append('J_grid_max_not_converged')
    for plane in PLANES:
        metric = 'rim_' + plane + '_mesh_fraction'
        checks[metric] = max(abs(c['rim_max_a_m2'][plane] / f['rim_max_a_m2'][plane] - 1)
                             for c in coarse for f in fine)
        if checks[metric] > limits['mesh_fraction']:
            failures.append(metric)
    checks['rim_sampling_fraction'] = max(max(r['rim_sampling_fraction'].values()) for r in runs)
    if checks['rim_sampling_fraction'] > spec['rim']['sampling_fraction']:
        failures.append('rim_sampling_fraction')
    repeat = []
    for mesh in (coarse, fine):
        peaks = [[r['surface_grid_j_rms_max_a_m2'] for r in mesh]]
        peaks.extend([r['rim_max_a_m2'][plane] for r in mesh] for plane in PLANES)
        repeat.extend(max(values) / min(values) - 1 for values in peaks)
    checks['rim_repeat_fraction'] = max(repeat)
    if checks['rim_repeat_fraction'] > limits['repeat_fraction']:
        failures.append('rim_repeat_fraction')
    return {'peak_state': 'FAILED' if failures else 'VERIFIED', 'peak_reasons': failures}
