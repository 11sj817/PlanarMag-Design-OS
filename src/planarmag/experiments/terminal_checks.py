"""Independent SI quadratures and physical acceptance of a terminal coupon."""
from __future__ import annotations

import hashlib
import json
import math
import re

import numpy as np


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def _outside_dc_copper(folder,name,data):
    """Maxwell DC exports NaN in voids. Do not fill missing conducting cells or normalise to I."""
    job = read(folder/'job.json')
    g = job['spec']['geometry']
    centers = job['spec']['layouts'][job['case']['layout']]
    radius = g['drill_m']/2
    distance = lambda point: np.linalg.norm(data[:,:2]-point,axis=1)
    if name=='J':
        return np.minimum(*[distance(c) for c in centers])<=radius
    r = distance(centers[int(name[-1])])
    # Boundary points within one grid cell of either wall can fall outside the faceted mesh.
    step = (g['drill_m']+2*g['plating_m'])/160
    return (r<=radius+step) | (r>=radius+g['plating_m']-step)


def field(folder, name, count, ac=True):
    def load(angle):
        path = folder/f'{name}_{angle}.fld'
        with path.open(encoding='utf8') as stream:
            grid, quantity = stream.readline(), stream.readline()
            if 'mm' not in grid or not quantity.startswith('X, Y, Z,'):
                raise ValueError(f'{name} unexpected units or coordinates')
            if ac:
                phase = re.search(r'AtPhase\(.+, ([\d.eE+-]+)\)',quantity)
                if not phase or not math.isclose(float(phase[1]), math.radians(angle), abs_tol=1e-9):
                    raise ValueError(f'{name} phase mismatch')
            data = np.loadtxt(stream,ndmin=2)
        if name.startswith('rim') and 'AtPhase(<Jx,Jy,Jz>,' not in quantity:
            raise ValueError('rim grid requires vector current density')
        cols = 6 if name in ('J','B') or name.startswith('rim') else 4
        if not ac and name in ('via0','via1','J') and data.shape==(count,cols):
            voids = np.isnan(data[:,3:]).all(axis=1)
            if np.any(voids & ~_outside_dc_copper(folder,name,data)):
                raise ValueError('missing DC values inside metal')
            data[voids,3:] = 0.
        if data.shape!=(count,cols) or not np.isfinite(data).all():
            raise ValueError(f'{name} incomplete or nonfinite grid {data.shape}')
        return data
    values = load(0)
    phasor = values[:,3:].astype(complex)
    if ac:
        quadrature = load(90)
        if not np.array_equal(values[:,:3],quadrature[:,:3]):
            raise ValueError('phase coordinate mismatch')
        phasor -= 1j*quadrature[:,3:]
    return values[:,:3],phasor.squeeze()


def circulation(folder, index, radius_um):
    prefix = f'loop{index}_{radius_um}_'
    sides = [field(folder,prefix+side,256)[1].mean() for side in ('xlo','yhi','xhi','ylo')]
    return -(sides[0]+sides[1]-sides[2]-sides[3])*2*radius_um*1e-6


def zpair(value):
    return [float(value.real),float(value.imag)]


def wall_quadrature(folder, case, spec, norm):
    """Integrate over the nominal annular cross section, independent of the interpolation halo."""
    g = spec['geometry']
    inner = g['drill_m']/2
    outer = inner+g['plating_m']
    area = (2*outer/160)**2
    reference = math.pi*(outer**2-inner**2)
    currents, full_grid, losses, coverage = [], [], [], []
    for index,center in enumerate(spec['layouts'][case['layout']]):
        coords, phasors = field(folder,'via'+str(index),25600,case['hz']>0)
        radii = np.linalg.norm(coords[:,:2]-center,axis=1)
        ring = (radii>=inner) & (radii<=outer)
        if not ring.any() or not np.allclose(coords[:,2],g['height_m']/2,rtol=1e-8,atol=1e-12):
            raise ValueError('wall position mismatch')
        current_density = -phasors/norm
        full_grid.append(current_density.sum()*area)
        j = current_density[ring]
        currents.append(j.sum()*area)
        coverage.append(float(np.count_nonzero(j)*area/reference))
        volume = area*(g['height_m']-2*g['foil_m'])
        losses.append(float(np.sum(abs(j)**2)*volume/spec['material']['sigma_s_m']))
    return currents, full_grid, losses, coverage


def extract_matrix(path, hz):
    text = path.read_text(encoding='utf8')
    if 'Resistance Unit: ohm' not in text:
        raise ValueError('unknown R units')
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines.count(f'{hz}Hz') != 1:
        raise ValueError('explicit frequency block missing from matrix')
    start = lines.index(f'{hz}Hz') + 1
    if lines[start] != 'Re(Z), Im(Z)':
        raise ValueError('complex matrix required')
    pairs = lines[start+1:start+3]
    if pairs[0].split()!=['I_in'] or pairs[1].split()[0]!='I_in':
        raise ValueError('expected single loop source I_in')
    return complex(*map(float,pairs[1].split(None,1)[1].split(',')))


def replay_open_boundary(output, spec):
    """Quantify the rejected two-end region before comparing corrected runs to V0.1.8."""
    from planarmag.experiments.campaign import ROOT, digest

    path = output/'pilot/pilot-cbb51a'
    if not path.is_dir():
        return None
    job = read(path/'job.json')
    audit = ROOT/'artifacts/validation/maxwell_terminal_balance_v018.json'
    old = read(audit)
    case = next(c for c in old['cases'] if c['case_uid']=='v014_100k_live:100k_live')
    archive = path/'reopened'
    native = read(archive/'native.json')
    source = ROOT/case['source_relpath']
    # V0.1.8 audited the LF git blob. The Windows checkout also carries its exact byte hash.
    canonical = hashlib.sha256(source.read_bytes().replace(b'\r\n',b'\n')).hexdigest()
    if (canonical!=case['source_sha256'] or not native['match']
            or digest(path/'Coupon.aedt')!=native['project_sha256']
            or digest(path/'terminal.py')!=job['worker_sha']
            or any(job['spec'][k]!=spec[k] for k in ('geometry','material','layouts','ports','current_peak_a'))):
        raise ValueError('historical boundary reproduction inputs changed')
    g = spec['geometry']
    inlet = field(path,'in',6000)[1].mean()*g['width_m']*g['foil_m']
    through = sum(circulation(archive,n,260) for n in range(2))
    far = sum(circulation(archive,n,380) for n in range(2))
    z = extract_matrix(archive/'Z.txt',100000)
    r = 2*read(path/'solid.json')['loss_w'][0]/spec['current_peak_a']**2
    previous = case['recomputed']['r_ac_reported_ohm']
    residual = abs(through-inlet)/spec['current_peak_a']
    if (residual<=spec['limits']['via_sum_fraction'] or abs(through-far)>spec['limits']['via_sum_fraction']
            or abs(z.real/r-1)>spec['limits']['power_fraction']):
        raise ValueError('rejected boundary diagnosis changed')
    return {'state':'FAILED','source':'pilot/pilot-cbb51a','reason':'via_sum_fraction',
            'historical_solved':sum(c['solved'] for c in old['cases']), 'audit_sha256':digest(audit),
            'checkout_sha256':digest(source),'lf_sha256':canonical,
            'historical_ohm':previous, 'pilot_ohm':r, 'delta_fraction':r/previous-1,
            'i_in_peak_a':zpair(inlet),'via_sum_peak_a':zpair(through),'via_sum_fraction':residual,
            'path_delta_a':abs(through-far),'z_ohm':zpair(z),'project_sha256':native['project_sha256']}


def convergence(path):
    lines = path.read_text(encoding='utf8')
    target = re.search(r'Current\s*:\s*\(([^)]+)\)',lines)
    rows = [line.split('|') for line in lines.splitlines() if re.match(r'^\s*\d+\s*\|',line)]
    if not target or len(rows) < 2:
        raise ValueError('missing convergence statistics')
    values = [abs(float(s)) for s in target.group(1).split(',')]
    if len(values) != 2 or not all(math.isfinite(v) for v in values):
        raise ValueError('incomplete or nonfinite convergence statistics')
    if [int(row[0]) for row in rows] != list(range(1, len(rows) + 1)):
        raise ValueError('missing or duplicate adaptive pass')
    return max(values), int(rows[-1][1]), len(rows)


def mesh_length_m(path):
    # Read the saved Maxwell assignment, independently of the requested size in job.json.
    with path.open('rb') as project:
        sizes = [float(match[1]) / 1000 for line in project
                 if (match := re.fullmatch(rb"\s*MaxLength='([.0-9eE+-]+)mm'\s*", line))]
    if len(sizes) != 1:
        raise ValueError('missing or ambiguous Maxwell length assignment')
    return sizes[0]


def evaluate(folder):
    job = read(folder/'job.json')
    if (folder/'extraction.json').is_file() and read(folder/'extraction.json'):
        raise ValueError('partial Maxwell extraction, see extraction.json')
    case,spec = job['case'],job['spec']
    g,lim = spec['geometry'],spec['limits']
    solve = read(folder/'solve.json')
    rb = read(folder/'readback.json')
    ac = case['hz']>0
    if not (solve['is_solved'] and solve['analyze']):
        raise ValueError('solver did not produce a solution')
    if not all((folder/f).is_file() and (folder/f).stat().st_size
               for f in ('Coupon.aedt','Coupon.aedtresults/Terminal.asol')):
        raise ValueError('missing native Maxwell project or adaptive solution')
    err, nodes, passes = convergence(folder/'mesh.conv')
    local = {}
    if 'rim' in spec:
        from planarmag.experiments.rim_checks import mesh_readback, sampled_peaks
        length_limit = mesh_readback(folder/'Coupon.aedt', spec, case, rb)
        local = sampled_peaks(folder, spec, case)
    else:
        length_limit = mesh_length_m(folder/'Coupon.aedt')
    norm = math.sqrt(2) if ac else 1.0
    amp = spec['current_peak_a']/norm
    def cut(label):
        xyz, current = field(folder, label, 6000, ac)
        x = g['length_m'] - 0.0001 if label.startswith('end_') else 0.00001
        z = g['height_m'] - g['foil_m']/2 if label.endswith('in') else g['foil_m']/2
        if (not np.allclose(xyz[:, 0], x, rtol=1e-8, atol=1e-12)
                or not np.allclose(xyz.mean(axis=0), [x, 0, z], rtol=1e-8, atol=1e-12)):
            raise ValueError('wrong terminal section '+label)
        return current.mean()*g['width_m']*g['foil_m']/norm
    i_in,i_out = [cut(k) for k in ('in','out')]
    jvia, full_grid, barrels, coverage = wall_quadrature(folder,case,spec,norm)
    volume = {k:float((folder/(k+'.loss')).read_text().strip().splitlines()[-1])
              for k in (['Top','Floating'] if case['landed'] else ['Top'])}
    if any(v<0 or not math.isfinite(v) for v in volume.values()):
        raise ValueError('invalid OhmicLoss volume integral')
    checks = {'energy_pct':err,'in_fraction':abs(i_in-amp)/amp,'out_fraction':abs(i_out+amp)/amp,
              'kcl_fraction':abs(i_in+i_out)/amp,
              'annulus_area_fraction':max(abs(ratio-1) for ratio in coverage)}
    if ac:
        path = folder/'reopened' if (folder/'reopened').is_dir() else folder
        via = [circulation(path,i,260)/norm for i in range(2)]
        far = [circulation(path,i,380)/norm for i in range(2)]
        checks['path_fraction'] = max(abs(a-b) for a,b in zip(via,far))/amp
        z = extract_matrix(folder/'Z.txt',case['hz'])
        voltage = z*amp
        loss_data = read(folder/'solid.json')
        if loss_data['axis'] != [case['hz']] or len(loss_data['loss_w'])!=1:
            raise ValueError('frequency mismatch')
        loss = loss_data['loss_w'][0]
    else:
        via = jvia
        voltage = complex(field(folder,'Vin',120,False)[1].mean()-field(folder,'Vout',120,False)[1].mean())
        z = voltage/amp
        loss = sum(volume.values())
    if not loss>0 or z.real<=0 or not math.isfinite(abs(z)) or not math.isfinite(loss):
        raise ValueError('nonpositive or nonfinite impedance/loss')
    power = voltage*i_in.conjugate()
    checks.update(via_sum_fraction=abs(sum(via)-i_in)/amp,power_fraction=abs(power.real-loss)/loss,
                  volume_fraction=abs(sum(volume.values())-loss)/loss)
    checks['tail_fraction'] = max(abs(cut('end_'+k)) for k in ('in','out'))/amp
    checks['resistance_fraction'] = abs(loss / amp**2 / z.real - 1)
    if ac:
        checks['field_fraction'] = max(abs(j-h) for j,h in zip(jvia,via))/amp
    tolerances = {**lim,'in_fraction':lim['kcl_fraction'],'out_fraction':lim['kcl_fraction'],
                  'tail_fraction':lim['kcl_fraction'],'field_fraction':lim['via_sum_fraction'],
                  'annulus_area_fraction':lim['kcl_fraction'],'resistance_fraction':lim['power_fraction'],
                  'path_fraction':lim['via_sum_fraction'],'volume_fraction':lim['power_fraction']}
    failed = [k for k,v in checks.items() if not math.isfinite(v) or v>tolerances[k]]
    if rb['model_unit']!='mm' or rb['sigma']!=spec['material']['sigma_s_m'] or rb['centers_m']!=spec['layouts'][case['layout']]:
        failed.append('readback')
    if ac and ('region_mm' not in rb or rb['region_mm'][3]<=1000*g['length_m']):
        failed.append('open_end_on_region')
    if (rb['aedt']!=spec['solver']['aedt'] or len(set(rb['face_ids']))!=2
            or [v['Faces'] for v in rb['terminals']] != [[f] for f in rb['face_ids']]
            or rb['terminals'][0]['Point out of terminal']
            or ('Floating' in rb['solids'])!=case['landed']):
        failed.append('solver_or_contacts')
    expected_kind = 'AC Magnetic' if ac else 'DC Conduction'
    if (rb['solution_type'] != expected_kind or rb['setup']['PercentError'] != lim['energy_pct']
            or rb['setup']['MaximumPasses'] != spec['budget']['max_passes']
            or not math.isclose(length_limit, spec['mesh_m'][case['mesh']], rel_tol=1e-9)
            or passes>spec['budget']['max_passes'] or nodes<=0):
        failed.append('solver_setup')
    if ac:
        directions = [p['Point out of terminal'] for p in rb['terminals']]
        if directions!=[False,True] or any(p['Phase']!='0deg' or not p['IsSolid'] for p in rb['terminals']):
            failed.append('polarity')
        if rb['setup']['Frequency'] != f"{case['hz']}Hz" or z.imag<=0:
            failed.append('frequency_or_reactance')
    if any(not math.isclose(float(p['Current'].removesuffix('A')),spec['current_peak_a'])
           for p in rb['terminals'][:2 if ac else 1]):
        failed.append('source')
    coords, j = field(folder,'J',14400,ac)
    if not np.isclose(coords[:,0].max(), g['length_m']*(1-1/480),rtol=1e-7,atol=1e-10):
        failed.append('grid_length_unit')
    b_peak = None
    if ac:
        b_coords, b = field(folder,'B',14400)
        if not np.array_equal(b_coords[:,:2],coords[:,:2]):
            failed.append('grid_mismatch')
        b_peak = float(np.linalg.norm(b,axis=1).max()/norm)
    if any(x.real<=0 for x in via):
        failed.append('via_direction')
    midplane_j = np.linalg.norm(j,axis=1)/norm
    return {**local, 'state':'FAILED' if failed else 'SOLVED','failed':failed,'checks':checks,'case':case,
            'run_s':solve['s'],'mesh_m':length_limit,'tetrahedra':nodes,'passes':passes,'R_ohm':loss/amp**2,'Z_ohm':zpair(z),
            'b_rms_grid_max_t':b_peak,'barrel_jz_estimate_w':barrels,
            'foil_and_spreading_estimate_w':volume['Top']-sum(barrels),
            'unbalance':abs(abs(via[0])-abs(via[1]))/sum(map(abs,via)),
            'drive_rms_a':amp,'temperature_c':spec['material']['temperature_c'],
            'L_H':z.imag/(2*math.pi*case['hz']) if ac else None,'loss_w':loss,'volume_w':volume,
            'complex_power_va':zpair(power),'loop_voltage_v':zpair(voltage),'i_top_a':zpair(i_in),
            'i_bottom_a':zpair(i_out),'via_a':[zpair(x) for x in via],'via_j_diagnostic_a':[zpair(x) for x in jvia],
            'annulus_area_ratios':coverage,'unmasked_grid_a':[zpair(x) for x in full_grid],
            'unmasked_grid_residual':abs(sum(full_grid)-i_in)/amp,
            'via_j_residual':abs(sum(jvia)-i_in)/amp,'current_method':'H circulation' if ac else 'J area',
            'sharing':max(abs(x) for x in via)/(amp/2),'surface_grid_j_rms_max_a_m2':float(midplane_j.max()),
            'j_p99_a_m2':float(np.percentile(midplane_j,99)),
            'j_max_xyz_m':coords[np.argmax(midplane_j)].tolist(),
            'phasor':'RMS exp(+jwt), terminal cuts positive +x, via positive down' if ac else 'DC',
            'dc_quadrature':None if ac else 'nominal inner <= r <= outer; void cells zero, no I rescaling'}
