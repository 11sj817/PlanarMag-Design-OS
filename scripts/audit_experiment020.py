"""Independent read-only PM020 replay. No production solver or validator imports."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'projects/EXPERIMENT-020/campaign.json'


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(file):
    return json.loads(file.read_text(encoding='utf-8-sig'))


def digest(file):
    with file.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def listed(file):
    with file.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def close(actual, expected, label):
    if not np.allclose(actual, expected, rtol=1e-8, atol=1e-13):
        raise ValueError(f'{label} differs: {actual} vs {expected}')


def matrix(path, hz, ports):
    text = path.read_text(encoding='utf8')
    require('Resistance Unit: ohm' in text, 'resistance units')
    parts = re.split(rf'(?m)^\s*{hz}Hz\s*$', text)
    require(len(parts) == 2, 'missing or duplicated frequency')
    lines = parts[1].strip().splitlines()
    require(lines[0].strip() == 'Re(Z), Im(Z)' and lines[1].split() == ports, 'port order')
    values = []
    for i, port in enumerate(ports):
        name, *numbers = lines[i+2].replace(',', ' ').split()
        require(name == port and len(numbers) == 2*len(ports), 'matrix width')
        pairs = np.asarray(numbers, dtype=float).reshape(-1, 2)
        values.append(pairs[:, 0] + 1j*pairs[:, 1])
    return np.asarray(values)


def raw_scalar(folder, name, ac):
    a = np.loadtxt(folder / (name+'_0.fld'), skiprows=2, usecols=3)
    if not ac:
        return a
    b = np.loadtxt(folder / (name+'_90.fld'), skiprows=2, usecols=3)
    return (a - 1j*b) / math.sqrt(2)


def check_terminal(folder, row, spec):
    hz = int(row['hz'])
    ac = hz != 0
    g = spec['geometry']
    limits = spec['limits']
    drive = spec['current_peak_a'] / (math.sqrt(2) if ac else 1)
    area = g['width_m'] * g['foil_m']
    inlet = raw_scalar(folder, 'in', ac).mean() * area
    outlet = raw_scalar(folder, 'out', ac).mean() * area
    kcl = abs(inlet+outlet) / drive
    require(max(kcl, abs(inlet/drive-1), abs(outlet/drive+1)) <= limits['kcl_fraction'], 'terminal polarity/KCL')
    via = [complex(float(row[f'via{i}_a_re']), float(row[f'via{i}_a_im'])) for i in [1, 2]]
    via_error = abs(sum(via)-inlet) / drive
    require(via_error <= limits['via_sum_fraction'], 'via KCL')
    # Reintegrate Jz on nominal annuli, including for AC where reported via I uses H circulation.
    inner = g['drill_m']/2
    outer = inner + g['plating_m']
    differences = []
    for i, center in enumerate(spec['layouts'][row['layout']]):
        xy = np.loadtxt(folder/f'via{i}_0.fld', skiprows=2, usecols=(0, 1))
        radius = np.hypot(*(xy-center).T)
        wall = (radius >= inner) & (radius <= outer)
        jz = raw_scalar(folder, f'via{i}', ac)[wall]
        current = -np.nansum(jz) * (2*outer)**2 / len(radius)
        differences.append(abs(current - via[i])/drive)
    require(max(differences) <= limits['via_sum_fraction'], 'Jz and via estimate')
    if ac:
        voltage = matrix(folder/'Z.txt', hz, ['I_in'])[0, 0] * drive
    else:
        voltage = raw_scalar(folder, 'Vin', False).mean() - raw_scalar(folder, 'Vout', False).mean()
    volumes = ['Top', 'Floating'] if row['landed'] == 'True' else ['Top']
    heat = math.fsum(float((folder/(s+'.loss')).read_text().splitlines()[-1]) for s in volumes)
    loss = read(folder/'solid.json')['loss_w'][0] if ac else heat
    power_error = abs((voltage * inlet.conjugate()).real/loss - 1)
    require(max(power_error, abs(heat/loss-1)) <= limits['power_fraction'], 'complex power and heat')
    close(float(row['drive_rms_a']), drive, 'peak-to-RMS current')
    close(float(row['R_ohm']), loss / drive**2, 'loss normalization')
    close(float(row['loss_w']), loss, 'loss CSV')
    close(float(row['kcl_fraction']), kcl, 'terminal residual')
    close(float(row['via_sum_fraction']), via_error, 'via residual')
    close(float(row['power_fraction']), power_error, 'active power residual')
    close(float(row['unbalance']), abs(abs(via[0])-abs(via[1]))/sum(map(abs, via)), 'imbalance')
    return {'KCL': float(kcl), 'via_sum': float(via_error), 'Jz_vs_via': float(max(differences)),
            'P': float(power_error), 'R_from_voltage_vs_loss': float(abs(voltage.real*drive/loss - 1))}


def check_sweep(base, spec, results):
    path = base/'report'
    rows = listed(path/'terminals.csv')
    expected_rows = {k for k, row in results.items() if 'layout' in row['case']}
    require(len(rows) == len(expected_rows) and {row['attempt'] for row in rows} == expected_rows,
            'terminal CSV coverage and uniqueness')
    conditions = defaultdict(lambda: defaultdict(list))
    residuals = []
    for r in rows:
        native = results[r['attempt']]
        require(r['state'] == native['state'] == 'VERIFIED', 'terminal verdict '+r['case_id'])
        close(native['R_ohm'], float(r['R_ohm']), 'terminal JSON')
        residuals.append(check_terminal(base/native['source'], r, spec))
        conditions[(r['landed'], r['layout'], int(r['hz']))][r['mesh']].append(r)
    limits = spec['limits']
    mesh, repeat, anchors = [], [], []
    variants = ('True',) if 'rim' in spec else ('True', 'False')
    expected = {(variant, layout, hz) for variant in variants
                for layout in spec['layouts'] for hz in spec['frequencies_hz']}
    require(set(conditions) == expected, 'missing layout or frequency')
    for (variant, layout, hz), by_mesh in conditions.items():
        coarse, fine = by_mesh['coarse'], by_mesh['fine']
        require(len(coarse) >= 2 and fine, 'missing mesh or repeat')
        require(len({r['attempt'] for r in coarse}) == len(coarse), 'duplicated replicate')
        require(max(int(r['tetrahedra']) for r in coarse) < min(int(r['tetrahedra']) for r in fine), 'mesh refinement')
        for name, group in by_mesh.items():
            values = [float(r['R_ohm']) for r in group]
            repeat.append(max(values)/min(values) - 1)
            if hz == 100:
                dc = conditions[(variant, layout, 0)][name]
                anchors.extend(abs(value/float(d['R_ohm'])-1) for value in values for d in dc)
        mesh.extend(abs(float(a['R_ohm'])/float(b['R_ohm'])-1) for a in coarse for b in fine)
    require(max(mesh) <= limits['mesh_fraction'] and max(repeat) <= limits['repeat_fraction'], 'mesh or repeat error')
    if anchors:
        require(max(anchors) <= limits['dc_anchor_fraction'], 'DC anchor')
    pairs = listed(path/'comparisons.csv')
    require(len(pairs) == len(variants)*len(spec['frequencies_hz'])*math.comb(len(spec['layouts']), 2), 'pair count')
    for r in pairs:
        tag = str(r['variant']=='landed')
        values = [np.mean([float(r['R_ohm']) for r in conditions[tag, layout, int(r['hz'])]['fine']])
                  for layout in (r['a'], r['b'])]
        close(values[1]/values[0]-1, float(r['R_b_over_a_minus_one']), 'matched pair')
    ranks = listed(path/'pareto.csv')
    for r in ranks:
        if r['rank']:
            require(r['feasible']=='True' and float(r['j_max_mesh_fraction']) <= limits['mesh_fraction'], 'unresolved J ranked')
    return {'runs':len(rows), 'pairs':len(pairs), 'four_objective_ranked':sum(bool(r['rank']) for r in ranks),
            'mesh_fraction':max(mesh), 'repeat_fraction':max(repeat), 'dc_anchor_fraction':max(anchors, default=None),
            'max_fraction':{k:max(item[k] for item in residuals) for k in residuals[0]}}


def check_window(folder, row, derived):
    with np.load(folder/'wave.npz', allow_pickle=False) as data:
        times, v = data['t'], data['values']
    count = row['cycles']
    edges = np.where(np.diff((v[:, 12]>=0.5).astype(int))==1)[0][-count-1:]
    boundaries = (times[edges]+times[edges+1])/2
    close(boundaries, row['edge_times_s'], 'edge timing')
    duration = boundaries[-1] - boundaries[0]
    close(row['hz'], count / duration, 'switching frequency')
    wave = np.genfromtxt(derived/'cycles.csv', delimiter=',', names=True)
    t = wave['time_s']
    close(t, np.linspace(boundaries[0], boundaries[-1], row['samples'], endpoint=False), 'sample times')
    for k, col in [('Ir_A', 0), ('Im_A', 1), ('Vp_V', 5), ('Ia_A', 6), ('Ib_A', 7),
                   ('Iin_A', 8), ('Vload_V', 51), ('Iload_A', 52)]:
        # Use the inferred, full-precision times to avoid time rounding at commutations.
        values = np.interp(np.linspace(boundaries[0], boundaries[-1], len(t), endpoint=False), times, v[:, col])
        close(values, wave[k], k)
    close(wave['Ir_A']-wave['Im_A'], wave['Ip_A'], 'Ir-Im')
    pin = float(48 * np.mean(wave['Iin_A']))
    pout = float(np.mean(wave['Vload_V']*wave['Iload_A']))
    close([pin, pout], [row['pin_w'], row['pout_w']], 'LLC input and output')
    rms = math.sqrt(float(np.mean(wave['Ip_A']**2)))
    harmonics = read(derived/'harmonics.json')['Ip_A']
    close(rms, harmonics['fft_rms'], 'primary RMS')
    fundamental = math.sqrt(2)*abs(np.mean(wave['Ip_A']*np.exp(-2j*math.pi*count*(t-t[0])/duration)))
    close(fundamental, harmonics['fundamental_rms'], 'primary Fourier projection')
    residual = pin-pout-math.fsum(row['losses_w'].values())-row['delta_E_over_T_w']
    close(residual, row['unallocated_w'], 'energy budget')
    return {'cycles':count,'hz':count/duration,'duration_s':duration,'pin_w':pin,'pout_w':pout,
            'ip_rms_a':rms,'ip_h1_rms_a':float(fundamental),'unallocated_w':residual}


def check_winding(folder, row):
    model = row['case']['winding']
    hz = model['frequency_hz']
    z = matrix(folder/'Z.txt', hz, ['I_P', 'I_S'])
    current = np.array([model['primary_load_rms_a'] - 1j*model['magnetizing_rms_a'],
                        -2*model['primary_load_rms_a']])
    # Driving-point impedance with Vs=0 follows from the corresponding admittance element.
    lsc = (1/np.linalg.inv(z)[0, 0]).imag / (math.tau*hz)
    lm = z[1, 0].imag / (math.pi*hz)
    copper = float((z.real @ current * current.conj()).real.sum())
    b = abs(raw_scalar(folder, 'post', True).mean())
    close([lm, lsc, copper, b], [row['lm_2m_h'], row['lsc_h'], row['loss_w'], row['post_mean_bz_rms_t']], 'SPPS')
    cuts = {name: complex(*item['signed_a']) for name, item in row['cuts'].items()}
    errors = [abs(cuts[layer]/current[0] - 1) for layer in ('P1', 'P2')]
    errors.append(abs((cuts['S1']+cuts['S2'])/current[1] - 1))
    require(max(errors) <= read(folder/'job.json')['spec']['limits']['kcl_fraction'], 'winding currents')
    return {'mesh':row['case']['mesh'], 'lm_h':float(lm), 'lsc_h':float(lsc), 'copper_w':copper,
            'post_t':float(b), 'max_current_fraction':float(max(errors))}


def check_reference(base):
    folder = base/'matrix6k'
    data = read(folder/'recalculation.json')
    native = folder/'candidate'
    for name, sha in data['model'].items():
        require(digest(native/name) == sha, name)
    sr = read(folder/'SR_615k.json')
    cycle = folder/'SR_615k_last_cycle.csv'
    require(digest(cycle)==sr['csv_sha256'], '6 kW waveform hash')
    z = matrix(native/'pcb_z.txt', 615000, ['I_T1_P','I_T1_S','I_T2_P','I_T2_S'])
    phasors = np.array(data['current_rms_magnitude_a']) * np.exp(1j*np.deg2rad(data['current_phase_deg']))
    rated = float(np.vdot(phasors, z.real@phasors).real)
    close(rated, data['Pcu_W'], '6 kW loss')
    source = np.genfromtxt(cycle, names=True, delimiter=',')
    t = source['time_s'] - source['time_s'][0]
    dt = np.diff(t)
    weights = (np.r_[0., dt]+np.r_[dt, 0.]) / (2*t[-1])
    excitation = np.array([source['Ir1'], -source['Isec1'], source['Ir2'], -source['Isec2']])
    i = excitation @ (weights * np.exp(-2j*math.pi*615000*t)) * math.sqrt(2)
    replay = float(np.vdot(i, z.real@i).real)
    close(replay, sr['Pcu_fundamental_matrix_W'], '6 kW fundamental')
    close(weights @ (source['Vout']*source['Iload']), sr['output_w'], '6 kW output')
    require(len(listed(folder/'difference.csv')) >= 8, 'paper comparison')
    interface = read(folder/'group16k5_interface.json')
    require(interface['status']=='BLOCKED' and not interface['migration'], '16.5 kW migration status')
    return {'matrix_w':rated, 'sr_w':replay, 'waveform_samples':len(t), 'paper_sha256':data['paper_sha256']}


def check_foil(base):
    path = base/'foil'
    rows = listed(path/'matrix.csv')
    require({int(row['hz']) for row in rows} == {1000, 10000, 100000, 400000}, 'foil frequencies')
    fresh = read(path/'new.json')
    for name, sha in fresh['sha256'].items():
        require(digest(path/fresh['raw']/name)==sha, 'FEMM raw '+name)
    for row in rows:
        ratio = float(row['femm'])/float(row['maxwell'])
        close((ratio-1)*100, float(row['femm_minus_mw_pct']), 'foil comparison')
        # Symmetrically excited slab: Re(q*coth(q)), q=(1+j) b/(2*delta).
        delta = 1/math.sqrt(math.pi*float(row['hz'])*4e-7*math.pi*58e6)
        q = (1+1j)*0.00025/delta
        close((q/np.tanh(q)).real, float(row['dowell_symmetric']), 'symmetric slab')
    return {'matched_frequencies':len(rows), 'max_femm_vs_maxwell_pct':max(abs(float(r['femm_minus_mw_pct'])) for r in rows)}


def rim_field(folder, name):
    points, values = [], []
    for angle in (0, 90):
        with (folder / f'{name}_{angle}.fld').open(encoding='utf8') as stream:
            units, vector = stream.readline(), stream.readline()
            require('mm' in units and 'AtPhase(<Jx,Jy,Jz>,' in vector, 'J units and vector')
            angle_rad = float(vector.rsplit(',', 1)[1].split(')')[0])
            close(angle_rad, math.radians(angle), 'J phase')
            raw = np.loadtxt(stream)
        require(raw.shape[1] == 6 and np.isfinite(raw).all(), 'rim vector data')
        points.append(raw[:, :3])
        values.append(np.sum(raw[:, 3:] ** 2, axis=1))
    require(np.array_equal(*points), 'rim phase coordinates')
    return points[0], np.sqrt((values[0] + values[1]) * 0.5)


def rim_run(base, spec, row, samples):
    folder = base / row['source']
    case, geometry, rim = row['case'], spec['geometry'], spec['rim']
    for i in (0, 1):
        prefix = f'loop{i}_260_'
        loop = {k: raw_scalar(folder, prefix+k, True) for k in ('xlo','ylo','xhi','yhi')}
        current = (loop['xhi'] - loop['xlo'] + loop['ylo'] - loop['yhi']).sum() * 520e-6 / 256
        close(current, complex(*row['via_a'][i]), 'H contour direction')
    native = (folder / 'Coupon.aedt').read_bytes().decode('latin1')
    local = native.split("$begin 'RimLength'")[1].split("$end 'RimLength'")[0]
    size = float(local.split("MaxLength='")[1].split('mm')[0]) * 1e-3
    close(size, spec['mesh_m'][case['mesh']], 'native length cap')
    ids = {int(s) for s in local.split('Faces(')[1].split(')')[0].split(',')}
    rb = read(folder / 'readback.json')
    require(ids == {entry['id'] for entry in rb['rim_faces']}, 'native rim faces')
    if rim['selection'] == 'transition_bands':
        require(len(ids) == 8, 'missing transition band')
        before, after = rb['copper_volume_m3']
        require(before > 0 and abs(after/before-1) <= 1e-8, 'imprint volume drift')
    _, whole = rim_field(folder, 'J')
    close(whole.max(), row['surface_grid_j_rms_max_a_m2'], 'original peak')
    heights = [geometry['height_m'] - geometry['foil_m']/2,
               geometry['height_m'] - geometry['foil_m'] + rim['offset_m'], geometry['foil_m'] - rim['offset_m']]
    pitch = rim['pitch_m']
    n = round(rim['half_span_m'] / pitch)
    peaks = {'full': float(whole.max())}
    changes = []
    for plane, z in zip(('mid','upper','lower'), heights):
        group, subset = [], []
        for index, center in enumerate(spec['layouts'][case['layout']]):
            xyz, magnitude = rim_field(folder, f'rim{index}_{plane}')
            close(xyz[:, 2], z, 'physical depth')
            steps = (xyz[:, :2] - center) / pitch
            lattice = np.rint(steps).astype(int)
            # Compare reconstructed coordinates in metres. Index zero has no relative precision.
            xy_error = np.abs(xyz[:, :2] - (center + pitch * lattice))
            require(xy_error.max() <= 16 * math.ulp(geometry['length_m']), 'rim pitch in SI')
            require(len(lattice) == (2*n+1)**2 and np.abs(lattice).max() <= n and
                    np.unique(lattice, axis=0).shape[0] == len(lattice), 'incomplete XY grid')
            alternate = (lattice % 2 == 0).all(axis=1)
            group.append(float(magnitude.max()))
            subset.append(float(magnitude[alternate].max()))
            sample = samples[row['attempt'], plane, index+1]
            close(group[-1], float(sample['j_a_m2']), 'window peak')
            close(subset[-1], float(sample['double_pitch_j_a_m2']), 'nested grid')
            parity = lattice % 2
            for offset, suffix in [((1, 0), 'x'), ((0, 1), 'y'), ((1, 1), 'xy')]:
                shifted = magnitude[(parity == offset).all(axis=1)]
                close(shifted.max(), float(sample[f'shift_{suffix}_j_a_m2']), 'offset sampling ' + suffix)
            # Adjacent samples can share an element. Independent summation can break a tie differently.
            location = [float(sample[k]) for k in ('x_m','y_m','z_m')]
            hit = np.all(xyz == location, axis=1)
            require(hit.sum() == 1 and group[-1] - magnitude[hit][0] <= 16 * math.ulp(group[-1]),
                    'reported point must exist and attain the maximum to floating-point precision')
            close(math.dist(location[:2], center), float(sample['radius_m']), 'peak radius')
            # Independent tensor trapezoid weights: corners 1/4, other edge nodes 1/2.
            weights = np.prod(np.where(np.abs(lattice) == n, .5, 1.), axis=1)
            line_loss = (weights * magnitude**2).sum() * pitch**2 / spec['material']['sigma_s_m']
            close(line_loss, float(sample['section_loss_w_m']), 'section loss per unit thickness')
            saved, = [s for s in row['rim_samples'] if s['plane'] == plane and s['via'] == index]
            close(saved['xyz_m'], location, 'CSV and JSON location')
            close(saved['section_loss_w_m'], line_loss, 'stored section loss')
        peaks[plane] = max(group)
        changes.append(1 - max(subset) / peaks[plane])
        close(peaks[plane], row['rim_max_a_m2'][plane], 'plane maximum')
    return peaks, max(changes)


def check_rim(base, spec, results, summary):
    report = base / 'report'
    rows = listed(report / 'rim_samples.csv')
    samples = {(r['attempt'], r['plane'], int(r['via'])): r for r in rows}
    require(len(samples) == len(rows) == 6 * len(results), 'sample records')
    with closing(sqlite3.connect((base/'experiments.sqlite').as_uri()+'?mode=ro', uri=True)) as db:
        records = dict(db.execute('SELECT attempt, evidence FROM runs_v020'))
        require(all(json.loads(records[key]) == row for key, row in results.items()), 'run database')
    with closing(sqlite3.connect((report/'factory.sqlite').as_uri()+'?mode=ro', uri=True)) as db:
        stored = [json.loads(row[0]) for row in db.execute('SELECT evidence FROM terminal_doe ORDER BY rowid')]
        require(stored == summary['pareto'], 'ranking mismatch in factory')
        accepted = {row[0] for row in db.execute("SELECT run_id FROM samples WHERE target_name='J_grid_max' OR target_name LIKE 'J_rim_%'")}
        require(accepted == {key for key, row in results.items() if row['peak_state'] == 'VERIFIED'},
                'unverified peak in samples or missing verified data')
    conditions = defaultdict(lambda: defaultdict(list))
    for row in results.values():
        case = row['case']
        conditions[case['layout'], case['hz']][case['mesh']].append(rim_run(base, spec, row, samples))
    decisions = {}
    limits = spec['limits']
    ranked = listed(report / 'pareto.csv')
    for (layout, hz), levels in conditions.items():
        coarse, fine = levels['coarse'], levels['fine']
        drift = {key: max(abs(a[key]/b[key]-1) for a, _ in coarse for b, _ in fine) for key in fine[0][0]}
        repeat = max(max(p[key] for p, _ in rows)/min(p[key] for p, _ in rows)-1
                     for rows in (coarse, fine) for key in drift)
        step = max(diff for _, diff in coarse+fine)
        ok = (max(drift.values()) <= limits['mesh_fraction'] and repeat <= limits['repeat_fraction']
              and step <= spec['rim']['sampling_fraction'])
        item, = [r for r in ranked if r['layout'] == layout and int(r['hz']) == hz]
        group, = [r for r in summary['groups'] if r['layout'] == layout and r['hz'] == hz]
        expected = 'VERIFIED' if ok else 'FAILED'
        require(item['peak_state'] == group['peak_state'] == expected and item['feasible'] == str(ok), 'peak gate')
        for mesh in levels:
            name = f'landed.{layout}.{hz}.{mesh}'
            require(summary['combined_states'][name] == summary['peak_states'][name] == expected,
                    'combined and peak acceptance')
        require(ok or not item['rank'], 'unqualified layout ranked')
        for key in drift:
            metric = 'j_max_mesh_fraction' if key == 'full' else f'rim_{key}_mesh_fraction'
            close(group['checks'][metric], drift[key], 'mesh comparison ' + key)
        close(group['checks']['rim_repeat_fraction'], repeat, 'repeat')
        close(group['checks']['rim_sampling_fraction'], step, 'sample resolution')
        close(float(item['j_a_m2']), max(max(p.values()) for p, _ in fine), 'Pareto J')
        decisions[f'{layout}.{hz}'] = {'peak_state': expected, 'mesh_fraction': drift,
                                      'repeat_fraction': repeat, 'sampling_fraction': step}
    return decisions


def inspect(config):
    spec = read(config)
    base = ROOT / spec['output']
    report = base/'report'
    summary = read(report/'summary.json')
    require(summary['id'] == spec['id'] and summary['hardware']=='NOT_RELEASED', 'experiment identity')
    require(not summary['independent_errors'], 'unresolved report errors')
    require(spec['limits'] == read(base/'preregistered.json')['limits'] == summary['limits'], 'threshold drift')
    local = 'rim' in spec
    count = 2*len(spec['frequencies_hz'])*len(spec['layouts'])
    if not local:
        count = 3 + 2*count
    require(summary['counts'] == {'VERIFIED': count}, 'incomplete case coverage '+str(summary['counts']))
    index = listed(report/'native_index.csv')
    require(len(index) == len(summary['attempts']) and {i['attempt'] for i in index} == set(summary['attempts']),
            'attempt coverage')
    results = {}
    with closing(sqlite3.connect((report/'factory.sqlite').as_uri()+'?mode=ro', uri=True)) as db:
        require(db.execute('PRAGMA integrity_check').fetchone() == ('ok',), 'factory integrity')
        require(not db.execute('PRAGMA foreign_key_check').fetchall(), 'foreign keys')
        for attempt, evidence in db.execute('SELECT run_id, evidence FROM acceptance'):
            record = read(base/'analysis'/attempt/'result.json')
            require(record==json.loads(evidence), 'JSON vs database '+attempt)
            results[attempt] = record
        sizes = dict(db.execute('SELECT tier,count(*) FROM samples GROUP BY tier'))
        require(sizes.get('L4_EXPERIMENT',0) == summary['L4_count'], 'measured count')
        history = db.execute('SELECT count(*) FROM run_history').fetchone()[0]
        require(history == len(read(report/'failures.json')), 'audit history count')
        require(set(results) == set(summary['attempts']), 'database vs report attempts')
    by_label = defaultdict(list)
    total_bytes = 0
    for item in index:
        attempt = item['attempt']
        row = results[attempt]
        by_label[item['case_id']].append(row)
        require(item['state'] == row['state'] == 'VERIFIED', 'native index verdict')
        folder = base/row['source']
        receipt = read(folder/'receipt.json')
        require(digest(folder/'receipt.json') == row['receipt_sha256'] == summary['attempts'][attempt], 'receipt '+attempt)
        require(receipt['returncode']==0 and (base/item['log']).is_file() and (base/item['project']).is_file(), 'project and log')
        require(not (folder/'pending.json').exists() and not list(folder.glob('*.lock')), 'pending copy')
        job = read(folder/'job.json')
        require(job['spec'] == spec and job['case']==row['case'], 'archived inputs')
        key = hashlib.sha256(json.dumps(job, sort_keys=True, allow_nan=False).encode()).hexdigest()
        require(key == receipt['key'] == item['input_sha256'], 'input fingerprint')
        if local:
            require(item['state_scope'] == 'electrical' and item['peak_state'] == row['peak_state']
                    and item['combined_state'] == summary['combined_states'][item['case_id']],
                    'native index scope and peak verdict')
            exit_info = read(folder/'exit.json')
            require(exit_info['key'] == key and exit_info['pid'] > 0 and exit_info['code'] == 0,
                    'worker exit for ' + attempt)
            require(receipt['attempt'] == folder.name == attempt, 'worker folder')
            require(set(receipt['files']) == {p.relative_to(folder).as_posix() for p in folder.rglob('*')
                                              if p.is_file() and p.name != 'receipt.json'}, 'receipt coverage')
        for name, sha in receipt['files'].items():
            file = folder/name
            require(digest(file) == sha, 'raw file '+name)
            total_bytes += file.stat().st_size
    require(set(by_label)==set(summary['states']), 'case coverage')
    checks = {'terminal':check_sweep(base, spec, results)}
    if local:
        checks['rim'] = check_rim(base, spec, results, summary)
    else:
        checks.update(foil=check_foil(base), reference=check_reference(base))
        checks['plecs'] = [check_window(base/r['source'], r, base/'analysis'/r['attempt']) for r in by_label['plecs']]
        checks['spps'] = [check_winding(base/r['source'], r) for m in ['coarse','fine'] for r in by_label['spps.'+m]]
        for layout in spec['layouts']:
            drc = read(base/'fixtures3'/(layout+'.drc.json'))
            require(not drc['violations'] and not drc['unconnected_items'] and drc['source']==layout+'.kicad_pcb', 'KiCad '+layout)
        require(summary['old_boundary']['state']=='FAILED' and summary['old_boundary']['via_sum_fraction'] > spec['limits']['via_sum_fraction'], 'historical boundary')
    brief = (report/'研究简报.md').read_text(encoding='utf8')
    linked = [link for link in re.findall(r'\]\(([^)]+)\)', brief) if '://' not in link]
    for link in linked:
        require((report/link).is_file() and (report/link).stat().st_size > 0, 'brief link '+link)
    return {'status':'VERIFIED', 'scope':'PM020 archived cases and independent arithmetic only',
            **({'peak_states':summary['peak_states']} if local else {}),
            'id':spec['id'], 'hardware':'NOT_RELEASED', 'cases':len(by_label),'attempts':len(index),
            'raw_bytes':total_bytes,'linked_files':len(linked), 'history_entries':history,
            'factory_counts':sizes, 'checks':checks,'configuration_sha256':digest(config),
            'summary_sha256':digest(report/'summary.json'), 'brief_sha256':digest(report/'研究简报.md')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=CONFIG)
    args = parser.parse_args()
    try:
        outcome = inspect(args.config)
    except (OSError, sqlite3.Error) as exc:
        outcome = {'status':'BLOCKED', 'reason':str(exc)}
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError) as exc:
        outcome = {'status':'FAILED', 'reason':str(exc)}
    outcome['utc'] = datetime.now(timezone.utc).isoformat()
    outcome['auditor_sha256'] = digest(Path(__file__))
    print(json.dumps(outcome, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if outcome['status'] == 'VERIFIED' else 1


if __name__ == '__main__':
    sys.exit(main())
