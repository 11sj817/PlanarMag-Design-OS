"""Compare only matched native terminals. Replicates are distinct native solves at the same mesh."""
from __future__ import annotations

import math
from collections import defaultdict
from itertools import combinations

from planarmag.optimization.via_optimizer import pareto_indices


def _spread(values):
    return (max(values)-min(values))/min(values)


def _mesh_checks(runs, limits):
    missing, failed = [], []
    metrics = {}
    meshes = {m:[r for r in runs if r['case']['mesh']==m] for m in ('coarse','fine')}
    for mesh, group in meshes.items():
        if not group:
            missing.append(mesh)
        if len(group)>1:
            delta = _spread([r['R_ohm'] for r in group])
            metrics[mesh+'_repeat_fraction'] = delta
            if delta>limits['repeat_fraction']:
                failed.append(mesh+'_repeat_fraction')
    if len(meshes['coarse'])<2:
        missing.append('independent_coarse_repeat')
    if all(meshes.values()):
        for coarse in meshes['coarse']:
            for fine in meshes['fine']:
                if fine['tetrahedra']<=coarse['tetrahedra']:
                    failed.append('mesh_not_refined')
                deviation = abs(coarse['R_ohm']/fine['R_ohm']-1)
                metrics['mesh_fraction'] = max(metrics.get('mesh_fraction',0.),deviation)
                for quantity,metric in [('surface_grid_j_rms_max_a_m2','j_max_mesh_fraction'),
                                        ('j_p99_a_m2','j_p99_mesh_fraction'),('L_H','l_mesh_fraction'),
                                        ('b_rms_grid_max_t','b_mesh_fraction')]:
                    if coarse.get(quantity) and fine.get(quantity):
                        delta = abs(coarse[quantity]/fine[quantity]-1)
                        metrics[metric] = max(metrics.get(metric,0.),delta)
                spread = abs(coarse['unbalance']-fine['unbalance'])
                metrics['unbalance_abs_change'] = max(metrics.get('unbalance_abs_change',0.),spread)
        if metrics['mesh_fraction']>limits['mesh_fraction']:
            failed.append('mesh_fraction')
    return metrics, missing, failed


def assess(rows, spec):
    """Group all observations of a condition, including failed outcomes. Never select a best run."""
    unique = set()
    groups = defaultdict(list)
    for row in rows:
        if row['attempt'] in unique:
            raise ValueError('duplicate attempt cannot establish repeatability')
        unique.add(row['attempt'])
        case = row['case']
        groups[(case['landed'],case['layout'],case['hz'])].append(row)
    limits = spec['limits']
    # Freeze individual solver verdicts before the DC and 100 Hz comparisons update group states.
    valid = {r['attempt'] for r in rows if r['state']=='SOLVED'}
    output = []
    for (landed,layout,hz), observed in sorted(groups.items()):
        good = [r for r in observed if r['state']=='SOLVED']
        checks,missing,failures = _mesh_checks(good,limits)
        if len(good)!=len(observed):
            if any(r['state']=='FAILED' for r in observed):
                failures.append('native_or_physics_failure')
            else:
                missing.append('incomplete_evidence')
        if hz in (0,100) and {0,100}<=set(spec['frequencies_hz']):
            for mesh in ('coarse','fine'):
                dc, low = [[r for r in groups.get((landed,layout,f),[]) if r['case']['mesh']==mesh
                            and r['attempt'] in valid] for f in (0,100)]
                if not dc or not low:
                    missing.append('dc_100hz_'+mesh)
                    continue
                delta = max(abs(b['R_ohm']/a['R_ohm']-1) for a in dc for b in low)
                checks[mesh+'_dc_anchor_fraction'] = delta
                if delta>limits['dc_anchor_fraction']:
                    failures.append(mesh+'_dc_anchor_fraction')
        state = 'FAILED' if failures else 'SOLVED' if missing else 'VERIFIED'
        if not good and not failures:
            state = 'BLOCKED'
        peak = {}
        if 'rim' in spec:
            from planarmag.experiments.rim_checks import assess_peaks
            peak = assess_peaks(good, spec, checks)
            if state != 'VERIFIED':
                peak = {'peak_state': 'BLOCKED', 'peak_reasons': ['electrical_checks_pending_or_failed']}
            for item in observed:
                item.update(peak)
        for item in good:
            item['state'] = state
            item['group_checks'] = checks
            item['missing'] = missing
            item['failed'].extend(failures)
        fine = [r for r in good if r['case']['mesh']=='fine']
        result = {**peak,'variant':'landed' if landed else 'bare','layout':layout,'hz':hz,'state':state,
                  'checks':checks,'missing':missing,'failed':failures,
                  'attempts':[r['attempt'] for r in observed], 'n_solved':len(good)}
        if good:
            # Publish every replicate. The descriptive mean below never suppresses a failed gate.
            selected = fine or good
            result['mesh'] = 'fine' if fine else 'coarse'
            result['descriptive_attempts'] = [r['attempt'] for r in selected]
            for key in ('R_ohm','loss_w','L_H','sharing','unbalance','surface_grid_j_rms_max_a_m2',
                        'b_rms_grid_max_t','drive_rms_a','j_p99_a_m2'):
                values = [r[key] for r in selected if r[key] is not None]
                result[key] = math.fsum(values)/len(values) if values else None
            result['peak_sampled_j_a_m2'] = max(r['surface_grid_j_rms_max_a_m2'] for r in selected)
            if 'rim' in spec:
                sampled = [max(r['rim_max_a_m2'].values()) for r in selected if 'rim_max_a_m2' in r]
                if sampled:
                    result['rim_peak_a_m2'] = max(sampled)
        output.append(result)
    return output


def pareto(groups, spec):
    """Loss, magnitude mismatch, sampled peak J and via envelope are minimized at fixed frequency."""
    batches = defaultdict(list)
    results = []
    for group in groups:
        layout = group['layout']
        points = spec['layouts'][layout]
        diameter = spec['geometry']['pad_m'] if group['variant']=='landed' else (
            spec['geometry']['drill_m']+2*spec['geometry']['plating_m'])
        area = math.prod(max(axis)-min(axis)+diameter for axis in zip(*points))
        reasons = group['failed']+group['missing']
        peak_change = group['checks'].get('j_max_mesh_fraction')
        if peak_change is None or peak_change > spec['limits']['mesh_fraction']:
            reasons.append('J_grid_max_not_converged')
        j_peak = group.get('peak_sampled_j_a_m2')
        if 'rim' in spec:
            if group.get('peak_state') != 'VERIFIED':
                reasons.extend(group.get('peak_reasons') or ['missing_rim_verdict'])
            j_peak = max(j_peak or 0, group.get('rim_peak_a_m2', 0)) or None
            reasons = list(dict.fromkeys(reasons))
        entry = {'variant':group['variant'],'hz':group['hz'],'layout':layout,'state':group['state'],
                 'loss_w':group.get('loss_w'),'unbalance':group.get('unbalance'),
                 'j_a_m2':j_peak,'area_m2':area,
                 'j_max_mesh_fraction':group['checks'].get('j_max_mesh_fraction'),
                 'j_p99_mesh_fraction':group['checks'].get('j_p99_mesh_fraction'),
                 'scope':'sampled field only, no extrapolated peak',
                 'feasible':group['state']=='VERIFIED' and not reasons,
                 'rank':None,'reason':','.join(reasons)}
        if 'rim' in spec:
            entry.update(peak_state=group.get('peak_state', 'BLOCKED'),
                         scope='full top midplane and three local sections, sampled RMS only')
        batches[(group['variant'],group['hz'])].append(entry)
        results.append(entry)
    objectives = ['loss_w','unbalance','j_a_m2','area_m2']
    for batch in batches.values():
        feasible = [r for r in batch if r['feasible']]
        if len(feasible)<2:
            for row in feasible:
                row['reason'] = 'missing verified comparator'
            continue
        rank = 1
        while feasible:
            front = set(pareto_indices(feasible,objectives))
            if not front:
                raise ValueError('nonfinite objective or empty Pareto front')
            for i in front:
                feasible[i]['rank'] = rank
                if rank>1:
                    feasible[i]['reason'] = 'dominated'
            feasible = [r for i,r in enumerate(feasible) if i not in front]
            rank += 1
    return results


def pair_deltas(groups):
    pairs = []
    for a,b in combinations(groups,2):
        if (a['variant'],a['hz'])!=(b['variant'],b['hz']) or 'mesh' not in a or a.get('mesh')!=b.get('mesh'):
            continue
        state = 'VERIFIED' if a['state']==b['state']=='VERIFIED' else 'UNVERIFIED'
        pairs.append({'state':state,'variant':a['variant'],'hz':a['hz'],'mesh':a['mesh'],
                      'a':a['layout'],'b':b['layout'],'R_b_over_a_minus_one':b['R_ohm']/a['R_ohm']-1,
                      'imbalance_b_minus_a':b['unbalance']-a['unbalance'],
                      'J_b_over_a_minus_one':b['peak_sampled_j_a_m2']/a['peak_sampled_j_a_m2']-1})
        if 'peak_state' in a or 'peak_state' in b:
            pairs[-1]['state_scope'] = 'electrical checks'
            pairs[-1]['J_scope'] = 'full top midplane, descriptive comparison'
            pairs[-1]['J_validated'] = a.get('peak_state') == b.get('peak_state') == 'VERIFIED'
    return pairs
