"""Single isolated foil: compare FEMM and Maxwell at the same depth, current and conductivity."""
from __future__ import annotations

import csv
import json
import math
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from planarmag.experiments.campaign import ROOT,digest
from planarmag.experiments.terminal_checks import read
from planarmag.solvers.dowell.engine import dowell_foil_factor
from planarmag.solvers.femm.ac_probe import FemmAcFoilSpec,simulate_ac_foil_case
from planarmag.solvers.femm import FemmSession
from planarmag.solvers.maxwell.terminal import save


def foil_matrix(output, scratch=None):
    target = output/'foil'
    target.mkdir(parents=True,exist_ok=True)
    sources = ROOT/'artifacts/maxwell_v012'
    original = sources/'ac_crosscheck_femm2d.json'
    block = sources/'maxwell_3d_block_eddy.json'
    ref = read(original)
    mw = read(block)
    if digest(block)!=ref['source_artifacts_read_only']['maxwell_block']['sha256_after']:
        raise ValueError('Maxwell foil reference has changed')
    conductor = mw['model']['conductors'][0]
    if (conductor['size_mm']!=[20,5,.5] or conductor['material']!='copper_58e6'
            or conductor['current_a']!=1 or conductor['current_direction']!='+x'
            or mw['model']['material']['conductivity_s_per_m_readback']!=58e6):
        raise ValueError('incompatible block')
    spec = FemmAcFoilSpec(spec_id='PM020_Foil',width_m=.005,thickness_m=.0005,depth_m=.020,
                          current_peak_a=1,rho_ohm_m=1/58e6,ac_frequencies_hz=(1000,10000))
    old = {int(c['frequency_hz']):c for c in ref['femm_cases'] if c['spec_key']=='w5_d20' and c['case_id'].endswith('fine')}
    new = target/'new.json'
    if not new.exists() and scratch is not None:
        if b'femm.exe' in subprocess.check_output(['tasklist','/FI','IMAGENAME eq femm.exe','/NH'],timeout=10).lower():
            raise BlockingIOError('FEMM already active')
        stage = scratch/('femm-'+uuid.uuid4().hex[:10])
        start = time.monotonic()
        fresh = []
        with FemmSession() as session:
            for hz in spec.ac_frequencies_hz:
                result = simulate_ac_foil_case(spec,hz,stage,session=session,case_id='foil_'+str(hz))
                fresh.append(result)
        shutil.copytree(stage,target/stage.name)
        save(new,{'runs':fresh,'elapsed_s':time.monotonic()-start,'raw':stage.name,
                  'sha256':{p.name:digest(p) for p in stage.iterdir() if p.is_file()}})
    additional = {}
    if new.exists():
        sampled = read(new)
        if not all(digest(target/sampled['raw']/p)==s for p,s in sampled['sha256'].items()):
            raise ValueError('FEMM native evidence mismatch')
        additional = {int(c['frequency_hz']):c for c in sampled['runs']}
    rows = []
    for entry in mw['results']:
        hz = int(entry['frequency_hz'])
        if hz not in old and hz not in additional:
            continue
        case = old.get(hz) or additional[hz]
        if (entry['amplitude_convention']!='peak' or not entry['raw_consistent']
                or max(abs(value) for value in case['checks'].values())>1e-5):
            raise ValueError('amplitude or FEMM residual')
        if not math.isclose(case['circuit']['current']['re'],1) or abs(case['circuit']['current']['im'])>1e-6:
            raise ValueError('FEMM current')
        dc = .02/(.005*.0005*58e6)
        current,volts = (complex(case['circuit'][s]['re'],case['circuit'][s]['im']) for s in ('current','voltage'))
        femm = (volts/current).real/dc
        maxwell = 2*entry['raw_solid_loss_w']/dc
        if (not math.isclose(maxwell,entry['r_ac_over_r_dc_total'],rel_tol=1e-7)
                or not math.isfinite(femm) or femm<1 or not math.isfinite(maxwell)):
            raise ValueError('mismatched DC normalization or nonfinite result')
        # In a symmetric slab the mid-plane H is zero. Use one half-thickness m=1 per face.
        half = dowell_foil_factor(.00025,hz,1,1/58e6)
        full = dowell_foil_factor(.0005,hz,1,1/58e6)
        rows.append({'hz':hz,'dowell_symmetric':half,'one_sided_reference':full,'femm':femm,'maxwell':maxwell,
                     'femm_minus_mw_pct':100*(femm/maxwell-1),'sym_minus_mw_pct':100*(half/maxwell-1),
                     'femm_source':'new L2' if hz in additional else 'stored L2','maxwell_source':'stored L3'})
    if sorted(r['hz'] for r in rows)!=[1000,10000,100000,400000]:
        raise ValueError('incomplete four-frequency reference matrix, run live FEMM for the missing points')
    with (target/'matrix.csv').open('w',newline='',encoding='utf8') as stream:
        writer = csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    save(target/'comparison.json',{'rows':rows,'source_sha256':{p.name:digest(p) for p in (original,block)},
         'scope':'20 x 5 x 0.5 mm, sigma 58 MS/m, reference 20 C, 1 A peak x, isolated foil, no terminals or winding',
         'dc_ohm':dc,'maxwell_status':mw['status'],'new_femm':len(additional)})
    fig,(ax,err) = plt.subplots(1,2,figsize=(10,4),layout='constrained')
    x = np.arange(len(rows))
    for key,color in [('dowell_symmetric','#947336'),('femm','#1565ac'),('maxwell','#198566')]:
        ax.plot(x,[r[key] for r in rows],marker='o',label=key,color=color)
    for offset,key,name,color in [(-.18,'femm_minus_mw_pct','FEMM','#1565ac'),(.18,'sym_minus_mw_pct','Dowell, symmetric','#947336')]:
        err.bar(x+offset,[r[key] for r in rows],.34,label=name,color=color)
    for a in [ax,err]:
        a.set_xticks(x,[f"{r['hz']/1000:g}" for r in rows]); a.set_xlabel('Frequency (kHz)')
        a.legend(); a.grid(axis='y',alpha=.2)
    ax.set_ylabel('Rac / Rdc'); err.set_ylabel('Deviation from Maxwell (%)')
    fig.savefig(target/'comparison.png',dpi=175); plt.close(fig)
    return rows
