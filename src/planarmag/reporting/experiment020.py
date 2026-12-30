"""Regenerate SI results and Chinese research notes from native receipts, not cached verdicts."""
from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path

from planarmag.experiments.campaign import (
    ROOT, analyze, cached, cases, digest, fingerprint, identity, log, read, save, store_result,
)
from planarmag.experiments.coupon_measurements import pair_measurements
from planarmag.experiments.evidence020 import legacy_data,publish_store
from planarmag.experiments.foil_matrix import foil_matrix
from planarmag.experiments.reference6k import stored_replay
from planarmag.experiments.terminal_checks import replay_open_boundary
from planarmag.experiments.terminal_doe import assess,pair_deltas,pareto
from planarmag.experiments.winding_checks import assess_winding
from planarmag.reporting.experiment_figures import plot_fields,plot_window,plot_winding,plot_current_paths


def write_csv(path,rows):
    keys = list(dict.fromkeys(k for row in rows for k in row))
    temp = path.with_suffix('.part')
    serialized = []
    for row in rows:
        values = {}
        for key in keys:
            value = row.get(key)
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False, allow_nan=False)
            values[key] = '' if value is None else str(value)
        serialized.append(values)
    with temp.open('w',encoding='utf-8-sig',newline='') as f:
        writer = csv.DictWriter(f,fieldnames=keys or ['state'])
        writer.writeheader()
        writer.writerows(serialized)
    with temp.open(encoding='utf-8-sig',newline='') as f:
        if list(csv.DictReader(f)) != serialized:
            raise ValueError('CSV round-trip failed')
    temp.replace(path)


def gather(output,spec,project,winding):
    terminals,windows,windings,history = [],[],[],[]
    states = {}
    for name,case in cases(spec,'all',winding):
        folder = output/'runs'/name
        states[name] = 'PLANNED'
        if not folder.exists():
            continue
        try:
            key = fingerprint(identity(spec,case,project))
        except OSError as exc:
            states[name] = 'BLOCKED'
            history.append({'case':name,'state':'BLOCKED','reason':str(exc)})
            continue
        for directory in sorted(folder.glob('*/*')):
            if not directory.is_dir():
                continue
            item = {'case':name,'attempt':directory.name,'path':directory.relative_to(output).as_posix()}
            if directory.parent.name!=key[:16]:
                history.append({**item,'state':'SUPERSEDED','reason':'different solver or input signature'})
                continue
            if not cached(directory,key):
                try:
                    receipt = read(directory/'receipt.json')
                    code = receipt['returncode']
                    reason = 'native worker exit '+str(code) if code else 'receipt or file hash mismatch'
                    state = 'FAILED' if code else 'BLOCKED'
                    if code and (directory/'run.log').is_file():
                        last = (directory/'run.log').read_text(encoding='utf8',errors='replace').strip().splitlines()
                        if last:
                            reason = last[-1][-300:]
                        if 'BlockingIOError' in reason:
                            state = 'BLOCKED'
                except (OSError,ValueError,KeyError,TypeError):
                    state = 'BLOCKED'
                    reason = 'pending or unreadable receipt'
                states[name] = state
                history.append({**item,'state':state,'reason':reason,
                                'unresolved':(directory/'pending.json').exists() or not (directory/'receipt.json').exists()
                                             or reason=='receipt or file hash mismatch' or reason=='pending or unreadable receipt'})
                continue
            record = analyze(output,name,directory)
            record.update(attempt=directory.name,case_id=name,case=case,source=item['path'],
                          elapsed_s=read(directory/'receipt.json')['elapsed_s'],key=key)
            if name=='plecs':
                windows.append(record)
            elif name.startswith('spps.'):
                windings.append(record)
            else:
                terminals.append(record)
    # An interrupted copy or a mismatched hash must invalidate ranking, including its paired mesh.
    unresolved = {item['case'] for item in history if item.get('unresolved')}
    for item in terminals+windows+windings:
        if item['case_id'] in unresolved:
            item['state'] = 'BLOCKED'
            item['failed'].append('unresolved native attempt')
    return terminals, windows, windings, states, history


def export_terminal_rows(rows):
    for row in rows:
        values = {k:v for k,v in row.items() if k not in ('checks','case','group_checks','trace')}
        for k in ('i_top_a','i_bottom_a','loop_voltage_v','complex_power_va','Z_ohm'):
            if k in values:
                values[k+'_re'],values[k+'_im'] = values.pop(k)
        for i,z in enumerate(values.pop('via_a',[]),1):
            values[f'via{i}_a_re'],values[f'via{i}_a_im'] = z
        if 'rim_sampling_fraction' in values:
            values['rim_sampling_fraction_by_plane'] = values.pop('rim_sampling_fraction')
        yield {**values,**row['case'],**row.get('checks',{}),**row.get('group_checks',{})}


def native_index(output, records):
    """Use relative native paths so the experiment folder can move as a unit."""
    index = []
    for item in records:
        path = output / item['source']
        backend = item['case'].get('backend', 'terminal')
        project = 'SPPS.aedt' if backend == 'spps' else 'Coupon.aedt'
        if backend == 'plecs':
            project = next((p.name for p in path.glob('*.plecs')), '')
        source = path.relative_to(output).as_posix()
        index.append({'case_id': item['case_id'], 'attempt': item['attempt'], 'state': item['state'],
                      'elapsed_s': item['elapsed_s'], 'solver_s': item.get('run_s'),
                      'project': source + '/' + project if (path / project).is_file() else None,
                      'log': source + '/run.log', 'receipt': source + '/receipt.json',
                      'receipt_sha256': item['receipt_sha256'], 'input_sha256': item['key'],
                      'analysis': 'analysis/' + item['attempt'] + '/result.json'})
        if 'peak_state' in item:
            combined = item['peak_state'] if item['state'] == 'VERIFIED' else item['state']
            index[-1].update(state_scope='electrical', peak_state=item['peak_state'], combined_state=combined)
    return index


def readbacks(output, spec, rows):
    results = {}
    for row in rows:
        folder = output/row['source']
        cfg = read(folder/'job.json')
        if cfg['spec']!=spec or cfg['case']!=row['case']:
            raise ValueError('wrong archived input')
        result = read(output/'analysis'/row['attempt']/'result.json')
        if row!=result:
            raise ValueError('saved JSON differs from evaluated case')
        if 'R_ohm' in row:
            amp = spec['current_peak_a']
            factor = 2 if row['case']['hz'] else 1
            r_power = factor*row['loss_w']/amp**2
            r_z = row['Z_ohm'][0]
            if abs(r_power/row['R_ohm']-1)>1e-9:
                raise ValueError('impedance readback differs from normalized loss')
            results[row['attempt']] = {'power_R_ohm':r_power,'Z_real_ohm':r_z,
                'deviation':abs(r_power/r_z-1),'grid':row['tetrahedra']}
        elif 'matrix_power_w' in row:
            current = [complex(*i) for i in row['i_rms_a']]
            voltage = [complex(*v) for v in row['v_rms_v']]
            power = sum((v*i.conjugate()).real for v,i in zip(voltage,current))
            if abs(power/row['matrix_power_w']-1)>1e-9:
                raise ValueError('two-port power readback')
            results[row['attempt']] = {'port_w':power,'volume_w':sum(row['volume_w'].values()),
                                       'solid_w':row['loss_w'],'grid':row['tetrahedra']}
        elif 'pin_w' in row:
            import numpy as np
            samples = np.genfromtxt(output/'analysis'/row['attempt']/'cycles.csv',delimiter=',',names=True)
            values = {'pin_w':float(np.mean(48*samples['Iin_A'])),
                      'pout_w':float(np.mean(samples['Vload_V']*samples['Iload_A']))}
            if len(samples)!=row['samples'] or any(abs(values[k]/row[k]-1)>1e-9 for k in values):
                raise ValueError('cycle table power readback')
            results[row['attempt']] = values
    return results


def report(output,spec,project,labels,measurements=None,scratch=None,*,winding=None):
    dest = output/'report'
    dest.mkdir(exist_ok=True)
    prereg = output/'preregistered.json'
    if prereg.is_file() and read(prereg)['limits']!=spec['limits']:
        raise ValueError('changed acceptance limits require a new experiment id')
    rows, windows, windings, states, history = gather(output,spec,project,winding)
    groups = assess(rows,spec)
    spps = assess_winding(windings)
    pairs = pair_deltas(groups)
    fronts = pareto(groups,spec)
    # Finalize the window before publishing the same evidence to JSON and both databases.
    for window in windows:
        if 'pin_w' in window:
            window['figure'] = plot_window(output, dest, window)
    records = rows+windows+windings
    precedence = {'VERIFIED':0,'SOLVED':1,'BLOCKED':2,'FAILED':3}
    observed = {}
    for record in records:
        label = record['case_id']
        store_result(output,label,output/record['source'],record)
        observed.setdefault(label,[]).append(record['state'])
    for label,verdicts in observed.items():
        states[label] = max(verdicts,key=precedence.get)
    for event in history:
        if event.get('unresolved'):
            states[event['case']] = 'BLOCKED'
    write_csv(dest/'terminals.csv',list(export_terminal_rows(rows)))
    index = native_index(output, records)
    write_csv(dest/'native_index.csv', index)
    write_csv(dest/'comparisons.csv',pairs)
    write_csv(dest/'pareto.csv',fronts)
    save(dest/'readback.json',readbacks(output,spec,records))
    pictures = plot_fields(output,dest,spec,rows)
    paths = plot_current_paths(dest,rows,spec)
    if 'rim' in spec:
        from planarmag.reporting.rim_report import plot_check_deltas, plot_rims, rim_rows
        write_csv(dest/'rim_samples.csv', list(rim_rows(rows)))
        pictures.extend(plot_check_deltas(dest, spec, groups))
        pictures.extend(plot_rims(output, dest, spec, rows))
    if spps:
        spps['figures'] = plot_winding(output,dest,windings)
        write_csv(dest/'winding.csv',[{k:v for k,v in r.items() if k not in ('graph','trace')} for r in windings])
        save(dest/'winding.json',spps)
    errors = {}
    boundary = None
    try:
        boundary = replay_open_boundary(output,spec)
        if boundary:
            save(dest/'rejected_boundary.json',boundary)
            history.append({'case':'historical_region',**boundary})
    except Exception as exc:
        errors['boundary'] = repr(exc)
    foil,legacy,six = [],{},{}
    if 'rim' not in spec:
        try:
            foil = foil_matrix(output,scratch)
        except Exception as exc:
            errors['foil'] = repr(exc)
        try:
            legacy = legacy_data()
        except Exception as exc:
            errors['legacy'] = repr(exc)
    if (output/'matrix6k/recalculation.json').exists():
        try:
            six = stored_replay(output)
        except Exception as exc:
            errors['matrix6k'] = repr(exc)
    try:
        measured = pair_measurements(measurements,groups,spec)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        # A rejected measurement batch must never promote an L4 sample or discard native evidence.
        measured = pair_measurements(None,groups,spec)
        measured['rejected'] = str(exc)
        errors['measurements'] = repr(exc)
    save(dest/'measurements.json',measured)
    if measured['unmatched']:
        errors['measurements'] = 'unmatched measurement conditions'
    for row in records:
        if row['state'] in ('FAILED', 'BLOCKED'):
            history.append({'case': row['case_id'], 'attempt': row['attempt'], 'state': row['state'],
                            'reason': row['failed'], 'path': row['source']})
        if row.get('peak_state') in ('FAILED', 'BLOCKED'):
            history.append({'case': row['case_id'], 'attempt': row['attempt'], 'state': row['peak_state'],
                            'metric': 'sampled_J', 'reason': row['peak_reasons'], 'path': row['source']})
    events = output/'events.jsonl'
    if events.is_file():
        for line in events.read_text(encoding='utf8').splitlines():
            event = json.loads(line)
            if event['state'] in ('FAILED','BLOCKED'):
                history.append(event)
    save(dest/'failures.json',history)
    factory = publish_store(dest/'factory.sqlite',spec,records,foil,measured,six,history,fronts)
    summary = {'schema_version':'0.2.0','hardware':'NOT_RELEASED','id':spec['id'],
               'generated_utc':datetime.now(timezone.utc).isoformat(),'spec_sha256':fingerprint(spec),
               'units':'SI','states':states,'counts':dict(Counter(states.values())),
               'groups':groups,'pairs':pairs,'pareto':fronts,'windows':windows,'figures':pictures,
               'spps':spps, 'current_paths':paths, 'old_boundary':boundary,
               'winding_sha256':fingerprint(winding) if winding else None,
               'independent_errors':errors,'foil':foil,'legacy':legacy,'matrix6k':six,
               'factory_sample_counts':factory,'L4_count':measured['real_count'],
               'L4_matched':measured['matched_count'],'limits':spec['limits'],
               'verified_pairs':sum(p['state']=='VERIFIED' for p in pairs),
               'runtime':{'attempts':len(index), 'solver_s':sum(r['solver_s'] or 0 for r in index),
                          'worker_s':sum(r['elapsed_s'] for r in index)},
               'attempts':{r['attempt']:r['receipt_sha256'] for r in records}}
    if 'rim' in spec:
        from planarmag.reporting.rim_report import write_notes
        summary['peak_states'] = {label: 'BLOCKED' for label in states}
        for row in rows:
            summary['peak_states'][row['case_id']] = row.get('peak_state', 'BLOCKED')
        summary['state_scope'] = 'electrical checks only, see peak_states and combined_states for J acceptance'
        summary['combined_states'] = {name: summary['peak_states'][name] if state == 'VERIFIED' else state
                                      for name, state in states.items()}
    else:
        from planarmag.reporting.experiment_notes import write_notes
    save(dest/'summary.json',summary)
    write_notes(dest,spec,summary,rows)
    verified = [name for name in labels if states[name]=='VERIFIED']
    accepted = [name for name in labels if summary.get('combined_states', states)[name]=='VERIFIED']
    passed = len(accepted) == len(labels) and not errors
    print(json.dumps({'report':str(dest/'研究简报.md'),'counts':summary['counts'],
                      'selected_verified':len(accepted),'selected':len(labels),'errors':errors,
                      'verified_pairs':summary['verified_pairs'],
                      **({'electrical_verified':len(verified), 'peak_states':summary['peak_states']}
                         if 'rim' in spec else {})},ensure_ascii=False))
    return passed
