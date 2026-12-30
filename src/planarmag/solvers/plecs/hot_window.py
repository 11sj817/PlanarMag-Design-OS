"""Replay the existing 48 V R1.6K engineering hot-start, under a unique native model name."""
from __future__ import annotations

import hashlib
import json
import sys
import time
import uuid
from pathlib import Path

import numpy as np

from planarmag.solvers.plecs.adapter import call_plecs_rpc


def acquire(folder, spec, project):
    root = Path(project)
    source = root/'04_PLECS/LLC16K.plecs'
    jobs = root/'07_核验记录/原始数据/开关输入/终版系数.json'
    original = source.read_bytes()
    library = json.loads(jobs.read_text(encoding='utf-8-sig'))
    digest = hashlib.sha256(original).hexdigest()
    if digest != library['model'] or digest != '8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7':
        raise ValueError('unrecognized model, verify signal map before running')
    [(case,duration_ms,params)] = [row for row in library['jobs'] if row[0]=='eqA48_5']
    if not (params['V_DC']==48 and params['labHot']==1 and params['Ctl']==0 and duration_ms==1.2):
        raise ValueError('wrong operating condition')
    name = 'PM020_'+uuid.uuid4().hex[:12]
    target = folder/(name+'.plecs')
    token = b'Name          "LLC16K"'
    if original.count(token)!=1:
        raise ValueError('ambiguous name')
    target.write_bytes(original.replace(token, f'Name          "{name}"'.encode()))
    from run_plecs_llc_sim import build_simulate_options, _local_bounded_rpc_call
    duration = duration_ms*1e-3
    times = np.linspace(duration-0.00024,duration,12001)
    timeout = spec['plecs']['timeout_s']
    options = build_simulate_options(timeout,times,time_span_s=duration)
    options['ModelVars'] = params
    log = {'solver':'PLECS RPC','name':name,'source_sha256':digest,'case':case,'params':params,
           'seed_sha256':hashlib.sha256(jobs.read_bytes()).hexdigest(),'duration_s':duration,
           'output_times_s':[times[0],times[-1],len(times)],'timeout_s':timeout,'calls':[]}
    def record():
        (folder/'rpc.json').write_text(json.dumps(log,indent=2,ensure_ascii=False),encoding='utf8')
    def rpc(method,args):
        start = time.monotonic()
        if method=='plecs.simulate':
            raw = _local_bounded_rpc_call(method,args,allow_network_call=True,port=1080,
                                          timeout_s=timeout+15,max_timeout_s=timeout+15)
        else:
            raw = call_plecs_rpc(method,args,allow_network_call=True,port=1080,timeout_s=5)
        log['calls'].append({'method':method,'runtime_s':time.monotonic()-start,
                            **{k:raw.get(k) for k in ('status','error','fault_string','error_type')}})
        record()
        print(log['calls'][-1],flush=True)
        if raw['status']!='VERIFIED_LIVE':
            raise RuntimeError(str(log['calls'][-1]))
        return raw['result']
    record()
    rpc('plecs.load',[str(target)])
    try:
        raw = rpc('plecs.simulate',[name, options])
        t = np.asarray(raw['Time'],float).reshape(-1)
        values = np.asarray(raw['Values'],float)
        if values.shape==(53,len(t)):
            values = values.T
        if values.shape != (len(t),53) or not np.isfinite(values).all():
            raise ValueError(f'unexpected waveform shape {values.shape} or nonfinite')
        np.savez_compressed(folder/'wave.npz',t=t,values=values)
        print(t.shape,t[0],t[-1],values.min(0)[:18],values.max(0)[:18],flush=True)
    finally:
        log['original_unchanged'] = source.read_bytes()==original
        rpc('plecs.close',[name])


if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parents[4]/'scripts'))
    stage = Path(sys.argv[1]).resolve()
    params = json.loads((stage/'job.json').read_text(encoding='utf8'))
    acquire(stage,params['spec'],sys.argv[2])
