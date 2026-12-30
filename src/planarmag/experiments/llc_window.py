"""R1.6K: compare the observed node currents and powers on a measured-edge window."""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

import numpy as np

from planarmag.experiments.terminal_checks import read
from planarmag.solvers.plecs.waveform_analysis import compute_harmonics, compute_time_stats
from planarmag.solvers.maxwell.terminal import save


def rms(x):
    return float(np.sqrt(np.mean(np.square(x))))


def analyze_window(folder: Path, out: Path):
    out.mkdir(parents=True,exist_ok=True)
    job = read(folder/'job.json')
    spec = job['spec']
    rpc = read(folder/'rpc.json')
    if not rpc['original_unchanged'] or [c['status'] for c in rpc['calls']]!=['VERIFIED_LIVE']*3:
        raise ValueError('RPC or source evidence incomplete')
    if [c['method'] for c in rpc['calls']]!=['plecs.load','plecs.simulate','plecs.close']:
        raise ValueError('RPC call order')
    body = (folder/(rpc['name']+'.plecs')).read_bytes()
    original = body.replace(f'Name          "{rpc["name"]}"'.encode(),b'Name          "LLC16K"')
    inputs = job.get('inputs',{})
    if (hashlib.sha256(original).hexdigest()!=rpc['source_sha256']
            or rpc['source_sha256']!=inputs.get('LLC16K.plecs',rpc['source_sha256'])
            or rpc['seed_sha256']!=inputs.get('终版系数.json',rpc['seed_sha256'])):
        raise ValueError('model or measured-window source hash mismatch')
    text = body.decode('utf8')
    params = {k:float(v) for k,v in re.findall(r'^"(\w+) = ([-+0-9.eE]+);',text,flags=re.M)}
    params.update(rpc['params'])
    a,b = params['na3'], params['nb3']
    with np.load(folder/'wave.npz',allow_pickle=False) as wave:
        t,v = wave['t'],wave['values']
    compute_time_stats(t.tolist())
    left,right,n = rpc['output_times_s']
    if (v.shape!=(n,53) or not np.isfinite(v).all() or not np.isfinite(t).all()
            or not np.allclose(t,np.linspace(left,right,n),rtol=0,atol=1e-12)
            or np.any(np.diff(t)<=0)):
        raise ValueError('bad R1.6K waveform')
    count = spec['plecs']['cycles']
    edges = np.flatnonzero((v[:-1,12]<0.5)&(v[1:,12]>=0.5))+1
    if edges.size<count+1:
        raise ValueError('insufficient GH edges')
    edges = edges[-count-1:]
    times = (t[edges-1]+t[edges])/2
    duration = times[-1]-times[0]
    frequency = count/duration
    size = spec['plecs']['samples_per_cycle']*count
    window = np.linspace(times[0],times[-1],size+1)
    raw = np.array([np.interp(window,t,col) for col in v.T])
    def sig(n):
        return raw[n-1,:-1]
    ir,im,vp,ia,ib = map(sig,(1,2,6,7,8))
    ip = ir-im
    # Winding A measures from terminal 3 to 4, B from 6 to 5 (opposite dot).
    va,vb = vp/a,-vp/b
    pin = params['V_DC']*sig(9)
    pout = sig(52)*sig(53)
    pprim,psec = ip*vp,ia*va+ib*vb
    series = {'Ir_A':ir,'Im_A':im,'Ip_A':ip,'Ia_A':ia,'Ib_A':ib,'Vp_V':vp,
              'Va_V':va,'Vb_V':vb,'Iin_A':sig(9),'Vload_V':sig(52),'Iload_A':sig(53),
              'Pin_W':pin,'Pload_W':pout,'T1_in_W':pprim,'T1_out_W':psec}
    data = np.column_stack([window[:-1],*series.values()])
    header = 'time_s,'+','.join(series)
    np.savetxt(out/'cycles.csv',data,delimiter=',',header=header,comments='',fmt='%.14g')
    half = size//2
    stats = {}
    for name,signal in series.items():
        measure = np.mean if name.endswith('_W') else rms
        first,second = float(measure(signal[:half])),float(measure(signal[half:]))
        value = float(measure(signal))
        stats[name] = {'value':value,'first_half':first,'second_half':second,
                       'drift':abs(second-first)/max(abs(value),1e-12)}
    periods = np.diff(times)
    # Use individual edge intervals for cycle-to-cycle ripple, distinct from the coherent FFT grid.
    per_cycle = np.column_stack((times[:-1],periods,1/periods))
    for name,signal in series.items():
        measure = np.mean if name.endswith('_W') else rms
        trace = np.r_[signal,signal[0]]
        values = [measure(np.interp(np.linspace(a,b,size//count,endpoint=False),window,trace))
                  for a,b in zip(times,times[1:])]
        per_cycle = np.column_stack((per_cycle,values))
    np.savetxt(out/'per_cycle.csv',per_cycle,delimiter=',',comments='',
               header='edge_s,period_s,frequency_hz,'+','.join(series),fmt='%.14g')
    power = float(np.mean(pin))
    delivered = float(np.mean(pout))
    if min(power,delivered,np.mean(pprim),rms(im),rms(ia),rms(ib))<=0:
        raise ValueError('no positive delivered power or inactive branch')
    # Resistive contributions with observed currents only. All unobserved dissipation stays in residual.
    losses = {'inlet':params['Rfeed']*rms(sig(47))**2,'bus_bleed':rms(sig(48))**2/21000,
              'winding':params['R_wp']*rms(ir)**2+params['R_ws']*(rms(ia)**2+rms(ib)**2),
              'output_link':params['Rpath']*rms(sig(53))**2,'bleed':rms(sig(3))**2/params['Rbleed'],
              'output_esr':params['ESR']*rms(sig(49))**2+(params['Rdamp']+params['ESRdam'])*rms(sig(50))**2}
    terms = {1:params['L_ext']+params['Lp3']+params['L_stray'],2:params['Lmag3'],4:params['C_r'],
             5:params['C_pole'],7:params['La3'],8:params['Lb3'],48:params['Cbus'],51:params['Cdam']}
    energy = sum(0.5*c*raw[n-1]**2 for n,c in terms.items())
    energy += 0.5*params['C_o']*(raw[2]-params['ESR']*raw[48])**2
    stored = float((energy[-1]-energy[0])/duration)
    residual = power-delivered-sum(losses.values())-stored
    harmonics = {}
    for name in ('Ir_A','Ip_A','Im_A','Ia_A','Ib_A','Vp_V'):
        signal = series[name]
        spectrum = compute_harmonics(window.tolist(),np.r_[signal,signal[0]].tolist(),fundamental_hz=frequency,max_harmonic=15)
        coeff = np.fft.rfft(signal)/size
        fft_rms = math.sqrt(float(abs(coeff[0])**2+2*np.sum(abs(coeff[1:-1])**2)+abs(coeff[-1])**2))
        if (not math.isclose(fft_rms,rms(signal),rel_tol=1e-9) or not spectrum['coherent_sampling']
                or spectrum['thd'] is None or not math.isfinite(spectrum['thd'])):
            raise ValueError('FFT normalization or time base')
        harmonics[name] = {'fft_rms':fft_rms,'fundamental_rms':float(abs(coeff[count])*math.sqrt(2)),
                           'thd_2_15':spectrum['thd'],'harmonics':spectrum['harmonics']}
    save(out/'harmonics.json',harmonics)
    balance = max(abs(residual)/power,abs(np.mean(pprim-psec))/power)
    limits = spec['limits']
    checks = {'steady_fraction':max(s['drift'] for s in stats.values()),
              'kcl_fraction':max(rms(ip-ia/a+ib/b)/rms(ip),rms(sig(9)+sig(47))/rms(sig(9))),
              'plecs_balance_fraction':float(balance)}
    failed = [key for key,value in checks.items() if value>limits[key]]
    if t[1]-t[0] > min(periods)/spec['plecs']['samples_per_cycle']:
        failed.append('insufficient native samples')
    native = v[edges[0]:edges[-1]+1]
    if np.any(native[:,17]!=0) or np.any(native[:,12]*native[:,13]>0.01):
        failed.append('trip or overlap')
    if np.any(native[:,14]*native[:,15]>0.01):
        failed.append('SR overlap')
    command_hz = float(native[:,16].mean()*1e5)
    if not math.isclose(command_hz,frequency,rel_tol=limits['steady_fraction']):
        failed.append('gate/command frequency')
    if not params['f_min']<=frequency<=params['f_max'] or not np.all(np.abs(np.diff(times)*frequency-1)<0.02):
        failed.append('frequency or cycle gap')
    return {'state':'FAILED' if failed else 'VERIFIED','failed':failed,'checks':checks,'signals':stats,
            'scope':'R1.6K eqA48_5 hot start, periodic window, partial component-loss budget',
            'edge_times_s':times.tolist(),'cycles':count,'samples':size,'hz':frequency,
            'switching_span_hz':[float(min(1/np.diff(times))),float(max(1/np.diff(times)))],
            'ratios':[a,b],'losses_w':losses,'delta_E_over_T_w':stored,'unallocated_w':residual,
            'pin_w':power,'pout_w':delivered,'run_s':rpc['calls'][1]['runtime_s'],
            'energy_boundary':'Vdc to Load, observed R and energy terms only. Switch, snubber and auxiliary losses unresolved.',
            'duration_s':duration, 'energy_in_j':power*duration, 'energy_load_j':delivered*duration,
            'raw_samples':len(t),'seed':rpc['case'],'solver_api':spec['solver']['plecs'],'command_hz':command_hz,
            'mapping':'Ir=Lr, Im=Lm, Ip=Ir-Im, Vp=Lm, Ia=RwA 3->4, Ib=RwB 6->5, Va=Vp/na3, Vb=-Vp/nb3'}
