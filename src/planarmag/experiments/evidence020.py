"""Read-only legacy data checks and current protocol conversion for research observations."""
from __future__ import annotations

import json
import math
import sqlite3
import uuid
from contextlib import closing

from planarmag.experiments.campaign import ROOT, digest, fingerprint
from planarmag.experiments.store import SimulationStore
from planarmag.experiments.terminal_checks import read


def legacy_data():
    source = ROOT/'databases/simulation_factory.sqlite'
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as db:
        results = db.execute('''SELECT sample_id, target_value, split FROM samples JOIN runs USING(run_id)
            WHERE samples.tier='L2_FEMM_2D' AND target_name='geometry_factor_total' AND converged=1
            AND status='PASSED' ORDER BY sample_id''').fetchall()
    if not results or any(not math.isfinite(r[1]) or r[1]<=0 for r in results):
        raise ValueError('legacy L2 DC samples')
    root = ROOT/'artifacts/data_factory/ac_coupled_research_v018'
    manifests = read(root/'manifest.json')['output_files']
    sets = {}
    for entry in manifests:
        file = root/entry['path']
        if file.suffix!='.jsonl':
            continue
        if entry['sha256'] != digest(file):
            raise ValueError('legacy JSONL hash mismatch '+file.name)
        rows = [json.loads(line) for line in file.read_text(encoding='utf8').splitlines()]
        if len(rows)!=entry['records'] or not all(r['checks_passed'] and not r['is_training_sample'] for r in rows):
            raise ValueError('legacy evidence tier or count')
        sets[file.stem] = rows
    dc = sets['coupled_n20_layout_research_v018']
    ac = sets['ac_foil_research_v018']
    if any(r['frequency_hz']!=0 or not r['fixed0v_upper_bound_checks_passed'] for r in dc):
        raise ValueError('invalid L2 coupled record')
    variations = [r['rel_change_k_geom_total_coupled_vs_fixed0v'] for r in dc]
    v4 = ROOT/'artifacts/models/via-coupon-kgeom-dc/v004_candidate/evaluation.json'
    return {'L2_DC_count':len(results),'L2_DC_K_range':[min(r[1] for r in results),max(r[1] for r in results)],
            'fixed_0V_readonly_rows_sha256':fingerprint(results),'L2_coupled_count':len(dc),
            'coupled_k_change_fraction':[min(variations),max(variations)],'L2_AC_count':len(ac),
            'gap_study':[{'topology':r['topology'],'layer_gap_mm':r['layer_gap_mm'],'hz':r['frequency_hz'],
                          'F_R':r['f_r']} for r in ac if r['source_study_family']=='multilayer_gap_sweep_v017'],
            'sources':{m['path']:m['sha256'] for m in manifests if m['path'].endswith('.jsonl')},
            'v004':read(v4)['status'],'candidate_hash':digest(v4),'training':False,
            'prediction_used':False,'domain_decision':'3D terminal outside v003 DC sheet domain. Native solver only.'}


def observations(spec,rows,foil,measured,six):
    """Each stream keeps its physical quantity and provenance. Exclude these rows from fitting."""
    for item in rows:
        backend = item['case'].get('backend','terminal')
        tier = {'plecs':'CIRCUIT_PLECS','spps':'L3_MAXWELL_SPPS','terminal':'L3_MAXWELL_3D'}[backend]
        yields = [('input_power',item.get('pin_w'),'W'),('output_power',item.get('pout_w'),'W')]
        if backend=='spps':
            yields = [('Lm',item.get('lm_2m_h'),'H'),('Lsc',item.get('lsc_h'),'H'),
                      ('Pcu',item.get('loss_w'),'W'),('Bpost',item.get('post_mean_bz_rms_t'),'T')]
        if tier=='L3_MAXWELL_3D':
            yields = [('R_ac' if item['case']['hz'] else 'R_dc',item.get('R_ohm'),'ohm'),
                      ('loss',item.get('loss_w'),'W'),('loop_inductance',item.get('L_H'),'H'),
                      ('unbalance',item.get('unbalance'),'1'),('J_grid_max',item.get('surface_grid_j_rms_max_a_m2'),'A/m2'),
                      ('J_p99',item.get('j_p99_a_m2'),'A/m2'),('B_grid_max',item.get('b_rms_grid_max_t'),'T')]
            if 'rim' in spec:
                # A good terminal integral cannot qualify an unresolved local field as a target.
                if item.get('peak_state') != 'VERIFIED':
                    yields = [sample for sample in yields if sample[0] != 'J_grid_max']
                else:
                    yields.extend(('J_rim_' + plane, value, 'A/m2')
                                  for plane, value in item['rim_max_a_m2'].items())
        yield item['attempt'],tier,item['state'],item['source'],item.get('case',{}),yields
    for point in foil:
        for target,tier in [('dowell_symmetric','L1_DOWELL'),('femm','L2_FEMM_2D_AC'),('maxwell','L3_MAXWELL_STORED')]:
            key = 'foil-'+target+'-'+str(point['hz'])
            conditions = {'hz':point['hz'],'section_m':[.005,.0005],'depth_m':.02,'sigma_s_m':58e6,
                          'current_peak_a':1,'temperature_c':20}
            yield key,tier,'SOLVED','foil/comparison.json',conditions,[('F_R',point[target],'1')]
    if six:
        yield 'matrix6k','L3_RECALC','SOLVED','matrix6k/recalculation.json',six['assumptions'],[
            ('copper_loss',six['Pcu_W'],'W'),('Lsc_T1',six['Lsc_nH'][0]*1e-9,'H'),('Lm_T1',six['lm_4M_uH'][0]*1e-6,'H')]
        yield 'paper6k-p7','LITERATURE_MEASURED','PUBLISHED','matrix6k/difference.csv',{
            'paper_sha256':six['paper_sha256'],'page':7,'table_II_conflict':True},[
            ('Lm_per_transformer',13e-6,'H'),('Lr_per_transformer_text',85e-9,'H')]
        yield 'paper6k-p6','LITERATURE_SIMULATED','PUBLISHED','matrix6k/difference.csv',{
            'paper_sha256':six['paper_sha256'],'page':6,'winding_temperature_c':100},[
            ('secondary_loss',12.2,'W'),('termination_loss_approximate',18.,'W')]
        if 'sr_replay' in six:
            sr = six['sr_replay']
            yield 'matrix6k-sr','L3_RECALC','SOLVED','matrix6k/SR_615k.json',{
                'frequency_hz':sr['frequency_hz'],'cycle_count':1,'ports':sr['ports'],
                'i_rms_fundamental_a':sr['i_rms_fundamental_a'],'matrix_sha256':six['model']['pcb_z.txt']},[
                ('sr_fundamental_copper_loss',sr['Pcu_fundamental_matrix_W'],'W')]
            yield 'plecs6k-sr','CIRCUIT_PLECS_STORED','SOLVED','matrix6k/SR_615k_last_cycle.csv',{
                'frequency_hz':sr['frequency_hz'],'cycle_count':1,'samples':sr['samples']},[
                ('output_power',sr['output_w'],'W'),('output_voltage',sr['output_v'],'V')]
    for row in measured['records']:
        yield 'measurement-'+row['measurement_id'],'L4_EXPERIMENT','IMPORTED','measurements.json',row['conditions'],[
            (row['target_quantity'],row['value_si'],row['unit'])]


def publish_store(path,spec,rows,foil,measured,six,history=(),fronts=()):
    """Create a replaceable snapshot. Native attempts and the append-only log remain the source of truth."""
    temp = path.with_suffix('.'+uuid.uuid4().hex[:12]+'.new.sqlite')
    db = SimulationStore(temp)
    samples = []
    for name,tier,state,source,params,values in observations(spec,rows,foil,measured,six):
        versions = spec['versions']
        terminal = tier=='L3_MAXWELL_3D'
        winding = tier=='L3_MAXWELL_SPPS'
        mesh = {}
        if terminal:
            params = {**params,'geometry':spec['geometry'],'centers_m':spec['layouts'][params['layout']],
                      'material':spec['material'],'current_peak_a':spec['current_peak_a'],'ports':spec['ports']}
            mesh = {'h_m':spec['mesh_m'][params['mesh']]}
            if 'rim' in spec:
                mesh.update(spec['rim'])
        elif winding:
            mesh = {'h_m':params['winding']['mesh_m'][params['mesh']]}
            params = {**params,'copper':spec['material']}
        elif tier=='CIRCUIT_PLECS':
            params = {'model':'LLC16K','condition':'eqA48_5','v_dc':48,'window':spec['plecs']}
        version = {'L3_MAXWELL_3D':spec['solver']['aedt'],'L3_MAXWELL_SPPS':spec['solver']['aedt'],
                   'L2_FEMM_2D_AC':spec['solver']['femm'],
                   'CIRCUIT_PLECS':spec['solver']['plecs']}.get(tier)
        db.upsert_run({'run_id':name,'project_id':spec['id'],'tier':tier,'solver':tier,'solver_version':version,
                       'status':state,'converged':state in ('VERIFIED','SOLVED'),'source':source,
                       'geometry_hash':fingerprint(params),'settings_json':params,
                       'mesh_json':mesh,
                       'geometry_version':versions['geometry'] if terminal else params.get('winding',{}).get('model_version',name),
                       'material_version':versions['material'] if terminal or winding else name,
                       'operating_point_version':versions['operating_point'] if terminal else params.get('winding',{}).get('model_version',name)})
        if state in ('FAILED','BLOCKED'):
            continue
        for target,value,unit in values:
            if value is None:
                continue
            if not math.isfinite(value):
                raise ValueError('nonfinite stored observation')
            samples.append({'run_id':name,'sample_id':name+'-'+target,'tier':tier,'solver':tier,'target_name':target,
                            'target_value':value,'target_unit':unit,'params_json':params,'features_json':{},
                            'split':'LAYOUT_SCAN' if terminal else 'OBSERVATION_ONLY','group_id':tier,
                            'source':source})
    db.add_samples(samples)
    with db.transaction() as conn:
        conn.execute('CREATE TABLE acceptance(run_id TEXT PRIMARY KEY REFERENCES runs(run_id), evidence TEXT NOT NULL)')
        conn.executemany('INSERT INTO acceptance VALUES (?,?)',
                         [(r['attempt'],json.dumps(r,ensure_ascii=False,allow_nan=False)) for r in rows])
        conn.execute('CREATE TABLE run_history(case_id TEXT, state TEXT, evidence TEXT NOT NULL)')
        conn.executemany('INSERT INTO run_history VALUES (?,?,?)',
                         [(r['case'],r['state'],json.dumps(r,ensure_ascii=False,allow_nan=False)) for r in history])
        conn.execute('CREATE TABLE terminal_doe(variant TEXT, layout TEXT, hz REAL, rank INTEGER, evidence TEXT NOT NULL)')
        conn.executemany('INSERT INTO terminal_doe VALUES (?,?,?,?,?)',
                         [(r['variant'],r['layout'],r['hz'],r['rank'],json.dumps(r,ensure_ascii=False,allow_nan=False)) for r in fronts])
        conn.execute('CREATE TABLE measurements(measurement_id TEXT PRIMARY KEY, evidence TEXT NOT NULL)')
        conn.executemany('INSERT INTO measurements VALUES (?,?)',
                         [(r['measurement_id'],json.dumps(r,ensure_ascii=False,allow_nan=False)) for r in measured['records']])
    with closing(sqlite3.connect(temp)) as conn:
        values = dict(conn.execute('SELECT sample_id,target_value FROM samples'))
        for table,expected in [('acceptance',rows),('run_history',history),('terminal_doe',fronts),
                               ('measurements',measured['records'])]:
            stored = [json.loads(r[0]) for r in conn.execute(f'SELECT evidence FROM {table} ORDER BY rowid')]
            if stored!=list(expected):
                raise ValueError('evidence round trip '+table)
        if (conn.execute('PRAGMA integrity_check').fetchone()!=('ok',) or conn.execute('PRAGMA foreign_key_check').fetchall()
                or len(values)!=len(samples) or any(values[s['sample_id']]!=s['target_value'] for s in samples)):
            raise ValueError('saved factory readback mismatch')
    counts = db.summary()['by_tier']
    temp.replace(path)
    return counts
