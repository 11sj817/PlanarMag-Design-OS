"""Independent two-port network and winding section checks, using raw SI fields."""
from __future__ import annotations

import cmath
import math
from itertools import product

import numpy as np

from planarmag.experiments.reference6k import graph, impedance
from planarmag.experiments.terminal_checks import convergence, field, read, zpair
from planarmag.experiments.winding_spec import Winding


def network(z, hz, rms):
    """Complex short at the secondary. The real-valued L-only reduction is a separate diagnostic."""
    omega = math.tau*hz
    inductance = z.imag/omega
    if (not np.isfinite(z).all() or not np.isfinite(rms).all()
            or np.linalg.eigvalsh(inductance).min()<=0 or np.linalg.eigvalsh(z.real).min()<=0):
        raise ValueError('nonpassive or invalid Z')
    m = inductance[0,1]
    if m<=0:
        raise ValueError('opposite dot polarity')
    short = np.array([1.,-z[1,0]/z[1,1]])
    voltage = z@np.asarray(rms)
    zsc = (z@short)[0]
    lsc = zsc.imag/omega
    if not 0<lsc<inductance[0,0] or abs((z@short)[1])>1e-10:
        raise ValueError('invalid short-circuit reduction')
    loss = float(np.vdot(rms,voltage).real)
    return {
        'z_ohm':[[zpair(val) for val in row] for row in z], 'l_h':inductance.tolist(),
        'v_rms_v':[zpair(v) for v in voltage], 'i_rms_a':[zpair(i) for i in rms],
        'k':float(m/np.sqrt(inductance[0,0]*inductance[1,1])),
        'lm_2m_h':float(2*m), 'lp_open_h':float(inductance[0,0]),
        'lsc_h':float(lsc), 'lsc_ideal_h':float(inductance[0,0]-m*m/inductance[1,1]),
        'short_is_per_ip':zpair(short[1]), 'open_voltage_ratio':float(abs(z[0,0]/z[1,0])),
        'matrix_power_w':loss, 'reciprocity':float(abs(z[0,1]/z[1,0]-1))}


def layer_currents(folder,w):
    area = (w.outer_x_m-w.bore_x_m)*w.foil_m/2
    cuts = {}
    for layer,zc in w.layer_z_m.items():
        sides = []
        for side,sign in [('L',-1),('R',1)]:
            xyz,density = field(folder,layer+side,256*20)
            if (not np.allclose(xyz[:,1],0.,atol=1e-11)
                    or not math.isclose(xyz[:,2].mean(),zc,rel_tol=1e-7)
                    or not math.isclose(sign*xyz[:,0].mean(),(w.outer_x_m+w.bore_x_m)/4,rel_tol=1e-7)):
                raise ValueError('winding section coordinates')
            sides.append(complex(density.mean())*area/math.sqrt(2))
        cuts[layer] = {'left_a':zpair(sides[0]),'right_a':zpair(sides[1]),
                       'signed_a':zpair((sides[0]-sides[1])/2),'error_a':abs(sum(sides))}
    return cuts


def evaluate_winding(folder):
    job,rb,solve = (read(folder/name) for name in ('job.json','readback.json','solve.json'))
    spec,case = job['spec'],job['case']
    w = Winding.model_validate(case['winding'])
    if not all((folder/name).is_file() and (folder/name).stat().st_size for name in (
            'SPPS.aedt','SPPS.aedtresults/SinglePost.asol','SPPS.step')):
        raise ValueError('missing winding project, solution or STEP')
    if (not solve['analyze'] or not solve['is_solved'] or rb['aedt']!=spec['solver']['aedt']
            or rb['solution_type']!='AC Magnetic' or rb['model_unit']!='mm'
            or rb['setup']['Frequency']!=f'{w.frequency_hz}Hz' or w.frequency_hz!=case['hz']
            or rb['setup']['PercentError']!=spec['limits']['energy_pct']
            or not math.isclose(rb['mesh_m'],w.mesh_m[case['mesh']])):
        raise ValueError('winding solution or units mismatch')
    if (set(rb['ports'])!=set(w.ports) or len(rb['terminals'])!=2
            or not math.isclose(float(rb['gap'].removesuffix('mm'))/1000,w.gap_m)
            or rb['materials']['spps_linear']['permeability']!=w.linear_mu_r
            or rb['materials']['spps_copper']['conductivity']!=spec['material']['sigma_s_m']
            or rb['materials']['spps_dielectric']['permittivity']!=w.dielectric_er):
        raise ValueError('winding readback')
    for expected,kind in [({'P','S'},'spps_copper'),({'Dielectric1','Dielectric2','Dielectric3'},'spps_dielectric'),
                          ({'PostTop','PostBase','YokeTop','YokeBase','ReturnLeft','ReturnRight'},'spps_linear')]:
        if {k for k,v in rb['solids'].items() if v.lower()==kind}!=expected:
            raise ValueError('winding solids '+kind)
    for terminal,desired in zip(rb['terminals'],w.currents):
        angle = math.radians(float(terminal['Phase'].removesuffix('deg')))
        amp = float(terminal['Current'].removesuffix('A'))/math.sqrt(2)
        if (not terminal['IsSolid'] or terminal['Point out of terminal']
                or not cmath.isclose(cmath.rect(amp,angle),desired,rel_tol=1e-7)):
            raise ValueError('wrong port magnitude, phase or direction')
    topology = graph(w.layers)
    if not topology['check']['ok'] or topology['turns']!={'primary':2,'secondary':1}:
        raise ValueError('invalid SPPS winding graph')
    error,nodes,passes = convergence(folder/'mesh.conv')
    if nodes<=0 or passes>spec['budget']['max_passes']:
        raise ValueError('missing or over-budget mesh')
    z = impedance(folder/'Z.txt',w.frequency_hz,w.ports)
    circuit = network(z,w.frequency_hz,w.currents)
    solid = read(folder/'solid.json')
    if solid['axis']!=[w.frequency_hz] or len(solid['loss_w'])!=1:
        raise ValueError('solid loss operating point')
    copper = {k:float((folder/(k+'.loss')).read_text().strip().splitlines()[-1]) for k in ('P','S')}
    loss = solid['loss_w'][0]
    if not all(math.isfinite(v) and v>0 for v in [loss,*copper.values()]):
        raise ValueError('missing or invalid winding losses')
    cuts = layer_currents(folder,w)
    currents = {layer:complex(*row['signed_a']) for layer,row in cuts.items()}
    ip,isec = w.currents
    post_xyz,post_bz = field(folder,'post',8000)
    if not math.isclose(post_xyz[:,2].mean(),(w.window_height_m+w.gap_m)/4,rel_tol=1e-7):
        raise ValueError('wrong flux section')
    core = w.core_spec()
    post_area = core.center_leg_x_m*core.center_leg_y_m
    flux = complex(post_bz.mean())*post_area/math.sqrt(2)
    # Left +y, right -y gives a -z winding normal. Mutual flux excludes leakage and resistance.
    magnetizing_flux = -circuit['l_h'][0][1]*(ip+isec/2)
    _,b = field(folder,'B',240*120)
    checks = {
        'energy_pct':error, 'reciprocity_fraction':circuit['reciprocity'],
        'turn_ratio_fraction':abs(circuit['open_voltage_ratio']/2-1),
        'post_flux_fraction':abs(flux/magnetizing_flux-1),
        'power_fraction':abs(circuit['matrix_power_w']/loss-1),
        'volume_fraction':abs(sum(copper.values())/loss-1),
        'series_fraction':max(abs(currents[k]/ip-1) for k in ('P1','P2')),
        'parallel_fraction':abs((currents['S1']+currents['S2'])/isec-1),
        'return_fraction':max(row['error_a'] for row in cuts.values())/abs(ip)}
    lim = spec['limits']
    tolerances = {**lim,**w.limits.model_dump(),'volume_fraction':lim['power_fraction'],
                  'series_fraction':lim['kcl_fraction'],'parallel_fraction':lim['kcl_fraction'],
                  'return_fraction':lim['kcl_fraction']}
    failed = [k for k,v in checks.items() if not math.isfinite(v) or v>tolerances[k]]
    if any((currents[k]/isec).real<=0 for k in ('S1','S2')):
        failed.append('secondary_polarity')
    return {**circuit,'state':'FAILED' if failed else 'SOLVED','failed':failed,'case':case,
            'checks':checks,'tetrahedra':nodes,'passes':passes,'run_s':solve['s'],
            'volume_w':copper,'loss_w':loss,'cuts':cuts,'graph':topology,
            'post_flux_rms_wb':zpair(flux),'mutual_flux_rms_wb':zpair(magnetizing_flux),
            'post_mean_bz_rms_t':abs(flux)/post_area,'section_b_rms_max_t':float(np.linalg.norm(b,axis=1).max()/math.sqrt(2)),
            'material':spec['material'],'assumption':w.assumption}


def assess_winding(records):
    if not records:
        return {}
    good = [r for r in records if r['state']=='SOLVED']
    groups = {mesh:[r for r in good if r['case']['mesh']==mesh] for mesh in ('coarse','fine')}
    missing = [key for key,rows in groups.items() if not rows]
    failed = [reason for row in records for reason in row.get('failed',[]) if row['state']=='FAILED']
    if any(r['state']=='BLOCKED' for r in records):
        missing.append('incomplete evidence')
    changes = {}
    for coarse,fine in product(groups['coarse'],groups['fine']):
        if fine['tetrahedra']<=coarse['tetrahedra']:
            failed.append('mesh_not_refined')
        for name in ('lm_2m_h','lsc_h','loss_w','post_mean_bz_rms_t'):
            delta = abs(coarse[name]/fine[name]-1)
            changes[name] = max(changes.get(name,0.),delta)
            if delta>fine['case']['winding']['limits']['mesh_fraction']:
                failed.append(name+'_mesh')
    state = 'FAILED' if failed else 'SOLVED' if missing else 'VERIFIED'
    if not good and not failed:
        state = 'BLOCKED'
    for row in good:
        row.update(state=state,group_checks=changes,missing=missing,failed=failed)
    return {'state':state,'checks':changes,'failed':failed,'missing':missing,
            'attempts':[r['attempt'] for r in records], 'runs':records}
