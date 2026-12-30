"""Bind the group's two references. Recompute the existing 6 kW four-port case only."""
from __future__ import annotations

import csv
import math
import shutil

import numpy as np

from planarmag.experiments.campaign import digest
from planarmag.experiments.terminal_checks import read, zpair
from planarmag.solvers.maxwell.terminal import save
from planarmag.winding.graph import check_winding_graph
from planarmag.winding.synthesis import WindingLayerConfig,synthesize_winding


PORTS = ['I_T1_P','I_T1_S','I_T2_P','I_T2_S']
CHANNELS = ['time_s','Ir1','Im1','Isec1','Vp1','Vout','Iload','Ir2','Im2','Isec2','Vp2']


def integrate_drive(data, hz, z):
    """Use one time origin. Isec is positive out of the dot, Z uses currents into the dots."""
    from scipy.integrate import trapezoid

    if data.ndim != 2 or data.shape[1] != len(CHANNELS) or len(data) < 128:
        raise ValueError('6 kW incomplete channels')
    samples = dict(zip(CHANNELS, data.T))
    t = data[:,0]-data[0,0]
    if (not np.isfinite(data).all() or np.any(np.diff(t)<0) or abs(t[-1]*hz-1)>1e-4
            or max(np.diff(t))*hz > 1/64):
        raise ValueError('6 kW incomplete time base')

    def average(signal):
        return trapezoid(signal,t)/t[-1]

    def rms(signal):
        return math.sqrt(average(signal*signal))

    signals, phasors = {}, {}
    for name in CHANNELS[1:]:
        y = samples[name]
        harmonic = math.sqrt(2)*average(y*np.exp(-2j*np.pi*hz*t))
        signals[name] = {'rms':rms(y), 'fundamental_rms':abs(harmonic),
                         'phase_deg':float(np.angle(harmonic,deg=True))}
        phasors[name] = harmonic
    residuals = []
    for cell in ('1','2'):
        ir,im,isec = (samples[key+cell] for key in ('Ir','Im','Isec'))
        if min(rms(ir),rms(isec)) <= 0:
            raise ValueError('6 kW inactive cell')
        residuals.append(rms(ir-im-isec/4)/rms(ir))
    if max(residuals) > 1e-6:
        raise ValueError('6 kW current sign or referred turns mismatch')
    drive = np.array([phasors['Ir1'], -phasors['Isec1'], phasors['Ir2'], -phasors['Isec2']])
    power = float(np.vdot(drive,z@drive).real)
    if power <= 0 or not math.isclose(power, float(np.vdot(drive,z.real@drive).real), rel_tol=1e-8):
        raise ValueError('6 kW matrix loss')
    return {'frequency_hz':hz, 'samples':len(t), 'signals':signals, 'kcl_fraction':residuals,
            'output_w':float(average(samples['Vout']*samples['Iload'])),
            'output_v':float(average(samples['Vout'])), 'ports':PORTS,
            'i_rms_fundamental_a':[zpair(i) for i in drive],
            'Pcu_fundamental_matrix_W':power,
            'drive_convention':'Ir1, -Isec1, Ir2, -Isec2. RMS fundamental, common time reference, currents into dots.'}


def replay_drive(dest, old, project):
    """Independent integration of the archived SR-timed 6 kW PLECS result."""

    drive = read(old/'Reference/drive.json')
    ref = drive['plecs']['rated']
    rated = project/'results/rated.csv'
    validation = project/'results/validation.json'
    model = project/'ISOP_Fig8_SR.plecs'
    if (digest(model)!=drive['source']['model_sha256'] or digest(rated)!=ref['sha256']
            or digest(validation)!=drive['source']['validation_sha256']):
        raise ValueError('6 kW SR waveform revision mismatch')
    case = read(validation)['cases']['rated']
    hz = case['raw']['fs']
    if hz!=615000 or case['raw']['model']!=digest(model):
        raise ValueError('6 kW operating point')
    with rated.open(encoding='utf-8-sig') as stream:
        header = next(stream).strip().split(',')
        data = np.loadtxt(stream,delimiter=',',usecols=[header.index(s) for s in CHANNELS])
    t = data[:,0]
    data = data[t>=t[-1]-1/hz-1e-13]
    z = impedance(dest/'candidate/pcb_z.txt',615000,PORTS)
    result = integrate_drive(data,hz,z)
    for name in CHANNELS[1:5]:
        if not math.isclose(result['signals'][name]['rms'],ref['data'][name]['rms'],rel_tol=1e-8):
            raise ValueError('6 kW RMS '+name)
    if not math.isclose(result['output_w'],ref['csv_last_cycle_Pout_W'],rel_tol=1e-8):
        raise ValueError('6 kW delivered power')
    csv_path = dest/'SR_615k_last_cycle.csv'
    np.savetxt(csv_path,data,delimiter=',',comments='',header=','.join(CHANNELS),fmt='%.17g')
    result.update(stage='SR_optimized, rated, 800 V / 50 V, stored final cycle only',
                  state='SOLVED', timing_basis=drive['timing_basis'], csv_sha256=digest(csv_path),
                  source_sha256={p.name:digest(p) for p in (model,rated,validation,old/'Reference/drive.json')},
                  source='Archived PLECS waveform applied to the linear Maxwell 615 kHz matrix, fundamental only')
    save(dest/'SR_615k.json',result)
    return result


def stored_replay(output):
    """Recheck the local, hash-bound 8-layer candidate when the external project is offline."""
    dest = output/'matrix6k'
    result = read(dest/'recalculation.json')
    source = dest/'candidate'
    if not all(digest(source/f)==v for f,v in result['model'].items()):
        raise ValueError('changed 6 kW candidate')
    z = impedance(source/'pcb_z.txt',615000,PORTS)
    current = read(source/'pcb.json')
    i = np.array(current['actual_Isource_rms_A'])*np.exp(1j*np.deg2rad(current['phase_deg']))
    if not math.isclose(float(np.vdot(i,z@i).real),result['Pcu_W'],rel_tol=1e-8):
        raise ValueError('6 kW copper loss replay')
    lm,lsc = reduce_matrix(z)
    if (not np.allclose(lm,result['lm_4M_uH'],rtol=1e-8)
            or not np.allclose(lsc,result['Lsc_nH'],rtol=1e-8)):
        raise ValueError('6 kW open or short replay')
    if (dest/'SR_615k.json').exists():
        sr = read(dest/'SR_615k.json')
        path = dest/'SR_615k_last_cycle.csv'
        with path.open(encoding='utf8') as f:
            if digest(path)!=sr['csv_sha256'] or next(f).strip().split(',')!=CHANNELS:
                raise ValueError('6 kW waveform integrity')
            wave = integrate_drive(np.loadtxt(f,delimiter=','),615000,z)
        for k in ('Pcu_fundamental_matrix_W','output_w','output_v'):
            if not math.isclose(wave[k],sr[k],rel_tol=1e-8):
                raise ValueError('6 kW waveform replay '+k)
        result['sr_replay'] = wave
    return result


def graph(sequence):
    layers = [WindingLayerConfig('P','primary','Primary','primary',sequence.count('P'),connection='series'),
              WindingLayerConfig('S','secondary','Secondary','secondary',sequence.count('S'),connection='parallel')]
    model = synthesize_winding(layers,template='custom',sequence=sequence)
    return {'sequence':sequence,'graph':model.graph.model_dump(mode='json'),
            'check':check_winding_graph(model.graph).as_dict(),'turns':model.total_turns_by_winding}


def impedance(file, hz, ports):
    text = file.read_text(encoding='utf8')
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    if lines.count(str(hz)+'Hz')!=1:
        raise ValueError('missing or duplicate frequency in impedance export')
    k = lines.index(str(hz)+'Hz')
    if 'Resistance Unit: ohm' not in lines or lines[k+1]!='Re(Z), Im(Z)' or lines[k+2].split()!=ports:
        raise ValueError('impedance order/units')
    z = []
    for offset,name in enumerate(ports):
        title,*v = lines[k+3+offset].replace(',',' ').split()
        if name!=title or len(v)!=2*len(ports):
            raise ValueError('matrix rows')
        z.append([complex(float(x),float(y)) for x,y in zip(v[::2],v[1::2])])
    matrix = np.asarray(z)
    if not np.isfinite(matrix).all() or not np.allclose(matrix,matrix.T,rtol=1e-5,atol=1e-10):
        raise ValueError('matrix is nonfinite or nonreciprocal')
    return matrix


def reduce_matrix(z):
    omega = math.tau*615000
    p,s = [0,2],[1,3]
    oc = np.array([1.,0.,1.,0.],complex)
    sc = oc.copy()
    sc[s] = np.linalg.solve(z[np.ix_(s,s)],-(z@oc)[s])
    if np.max(np.abs((z@sc)[s]))>1e-7:
        raise ValueError('secondary short residual')
    return 4*(z@oc)[s].imag/omega*1e6, (z@sc)[p].imag/omega*1e9


def reproduce(output, old, paper, brief):
    import fitz
    dest = output/'matrix6k'
    dest.mkdir(parents=True,exist_ok=True)
    src = old/'PCB'
    receipt = read(old/'checks/PCB_verification.json')
    if digest(src/'PCB_links.aedt')!=receipt['sha256'] or digest(src/'pcb_z.txt')!=receipt['matrix_sha256']:
        raise ValueError('external Maxwell revision mismatch')
    if digest(paper)!='3179766b8f61a9c7e91623fa3408af83ef4a482098b91eec7f8b96c6c4ae33cf':
        raise ValueError('paper hash mismatch')
    with fitz.open(paper) as pdf:
        for page, terms in [(5,['25 µH']),(6,['12.2 W','100 °C','18 W']),
                            (7,['13 µH','85 nH','70 nH','615 kHz','DMR59','Fig. 16:']),
                            (8,['98.75%','97.8%'])]:
            raw = ' '.join(pdf[page-1].get_text().split())
            if not all(t in raw for t in terms):
                raise ValueError('missing paper condition on page '+str(page))
    z = impedance(src/'pcb_z.txt',615000,PORTS)
    lm,lsc = reduce_matrix(z)
    stored = read(src/'pcb.json')
    current = np.array(stored['actual_Isource_rms_A'])*np.exp(1j*np.deg2rad(stored['phase_deg']))
    copper = float(np.vdot(current,z@current).real)
    if not (np.allclose(lm,stored['Lm_4M_uH'],rtol=1e-7) and np.allclose(lsc,stored['Lsc_nH'],rtol=1e-7)
            and math.isclose(copper,sum(stored['actual_Pcu_W']),rel_tol=1e-6)):
        raise ValueError('matrix/volume mismatch')
    native = dest/'candidate'
    native.mkdir(exist_ok=True)
    files = ['PCB_links.aedt','PCB_links.step','pcb_z.txt','pcb.conv','cuts.csv','pcb.json']
    signature = {f:digest(src/f) for f in files}
    for name in files:
        if not (native/name).exists():
            shutil.copy2(src/name,native/name)
        if digest(native/name)!=signature[name]:
            raise ValueError('candidate source changed')
    # Full fields remain alongside the source project. Copy the editable geometry, never write the source.
    inputs = {'paper_sha256':digest(paper),'paper':paper.name,'frequency_hz':615000,'model':signature,
              'doi':'10.1109/APEC51134.2026.11517167','current_phase_deg':stored['phase_deg'],
              'source':'prior local Maxwell AC Magnetic, Series_parallel, gap=0.320 mm',
              'scope':'stored model and matrix replay only; source .aedtresults retained externally',
              'assumptions':{'gap_mm':0.32,'mu_r':1300,'sigma_s_m':44127000,'t_mm':.07,'pitch_mm':.35,
                             'not_published':['via and SR landing geometry','terminal return straps','complex material curves']},
              'graph_per_cell':graph('SPPSSPPS'),'current_rms_magnitude_a':list(map(float,abs(current))),
              'lm_4M_uH':lm.tolist(),'Lsc_nH':lsc.tolist(),'Pcu_W':copper,
              'volume_w':stored['actual_Pcu_W'],'ratio_85':13000/85,'ratio_70':13000/70,
              'source_class':'L3_RECALC_FROM_STORED_MATRIX','hardware':'NOT_RELEASED'}
    save(dest/'recalculation.json',inputs)
    with (native/'cuts.csv').open(encoding='utf-8-sig') as stream:
        currents = [float(r['Ipk_A']) for r in csv.DictReader(stream) if r['leg']=='T1' and r['layer'].startswith('S')]
    diff = [('p5 §IV','loss trade-off choice','Lm','25 uH','scope unresolved','design choice, no averaging or fit'),
            ('p7 §VI','paper measurement per transformer','Lm','13 uH',f'{lm[0]:.5f} / {lm[1]:.5f} uH','4M open, both primaries in phase'),
            ('p7 §VI','paper measurement per transformer','Lr','85 nH',f'{lsc[0]:.4f} / {lsc[1]:.4f} nH','shorted secondaries Lsc proxy; 13000/85=152.94'),
            ('p7 Table II','paper table per transformer','Lr','70 nH',f'{lsc[0]:.4f} / {lsc[1]:.4f} nH','13000/70=185.71; fits stated Ln, conflict open'),
            ('p6 Fig.12','paper simulation','S1..S4','25/27/27/25 A',' / '.join(f'{v:.3f}' for v in currents)+' A peak','T1 section, source peak or RMS unresolved'),
            ('p6 Fig.12','paper simulation 100 C','secondary loss','12.2 W',str(stored['actual_Pcu_W'][1::2])+' W','includes links, no direct error vs winding-only'),
            ('p6 §V','paper simulation 100 C','SR termination loss','approx. 18 W','unresolved','via, pad and SR current return geometry missing'),
            ('p7 Fig.16 / p8 text','prototype test','efficiency','98.75% peak / 97.8% full load','unavailable','copper-only simulation')]
    with (dest/'difference.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer = csv.writer(f);writer.writerow(['page','kind','quantity','paper','local','qualification']);writer.writerows(diff)
    if digest(brief)!='204b8b6e9646ea0d5930bdee2046c1767cd4dbc5f8c4ad5c22450d492406a9c9':
        raise ValueError('group brief changed')
    save(dest/'group16k5_interface.json',{'status':'BLOCKED','source_sha256':digest(brief),'pages':[7,9,10,11],
         'group_requirement':'resonance >400 kHz','candidate_hz':400000,'layout_candidate':'SPPS x 4',
         'layers':16,'confirmed_netlist':None,'via_roles':None,'excitation':None,'migration':False})
    return inputs
