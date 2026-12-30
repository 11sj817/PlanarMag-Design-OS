"""Serial campaign. Each attempt owns its stage, native project and immutable result."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from planarmag.experiments.campaign_spec import Campaign, RimCampaign
from planarmag.experiments.terminal_checks import evaluate, read
from planarmag.experiments.winding_spec import Winding
from planarmag.solvers.maxwell.terminal import save

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG = ROOT/'projects/EXPERIMENT-020/campaign.json'
LLC = ROOT.parents[1]/'100W半桥同步整流LLC/V1.6_样机验证/R1.6K_四层同板评审'
BACKENDS = {'terminal':'planarmag.solvers.maxwell.terminal', 'plecs':'planarmag.solvers.plecs.hot_window',
            'spps':'planarmag.solvers.maxwell.spps'}


def digest(file):
    with file.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,allow_nan=False).encode()).hexdigest()


def hashes(path):
    return {f.relative_to(path).as_posix():digest(f) for f in sorted(path.rglob('*'))
            if f.is_file() and f.name not in ('receipt.json','receipt.part')}


@contextmanager
def writer(path):
    """OS lease is released on interruption. Pending solver attempts are reconciled separately."""
    with path.open('a+b') as file:
        file.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(file.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield


def cases(spec, group, winding=None):
    if 'rim' in spec:
        if group not in ('all', 'landed') or winding:
            raise ValueError('rim study supports landed AC terminals only')
        group = 'landed'
    if group in ('all','plecs','benchmark'):
        yield 'plecs',{'backend':'plecs'}
    if group in ('spps','all','benchmark') and winding:
        for mesh in ('coarse','fine'):
            yield 'spps.'+mesh, {'backend':'spps','hz':winding['frequency_hz'],'mesh':mesh,'winding':winding}
    if group in ('plecs','spps'):
        return
    for landed in (False,True):
        if group=='bare' and landed or group=='landed' and not landed:
            continue
        for hz in spec['frequencies_hz']:
            if group=='benchmark' and landed and hz!=100000:
                continue
            for mesh in ('coarse','fine'):
                for layout in spec['layouts']:
                    label = '.'.join(['landed' if landed else 'bare',layout,str(hz),mesh])
                    yield label,{'layout':layout,'hz':hz,'mesh':mesh,'landed':landed}


def identity(spec,case,project):
    backend = case.get('backend','terminal')
    paths = [ROOT/'src'/Path(*BACKENDS[backend].split('.')).with_suffix('.py')]
    if backend=='plecs':
        paths.extend([project/'04_PLECS/LLC16K.plecs',project/'07_核验记录/原始数据/开关输入/终版系数.json',
                      ROOT/'scripts/run_plecs_llc_sim.py',ROOT/'src/planarmag/solvers/plecs/adapter.py'])
    elif backend=='spps':
        paths.extend(ROOT/'src/planarmag'/path for path in (
            'solvers/maxwell/terminal.py','solvers/maxwell/conduction.py',
            'solvers/maxwell/winding_core_plan_v018.py','experiments/winding_spec.py'))
    else:
        paths.append(ROOT/'src/planarmag/solvers/maxwell/via3d_runner.py')
        if 'rim' in spec:
            paths.append(ROOT/'src/planarmag/solvers/maxwell/rim.py')
            if spec['rim']['selection'] == 'transition_bands':
                paths.append(ROOT/'src/planarmag/solvers/maxwell/transition_bands.py')
        if not case['hz'] or 'rim' in spec:
            paths.append(ROOT/'src/planarmag/solvers/maxwell/conduction.py')
    return {'spec':spec,'case':case,'inputs':{p.name:digest(p) for p in paths}}


def cached(directory, key):
    if (directory/'pending.json').exists():
        return False
    try:
        receipt = read(directory/'receipt.json')
        # Early synchronous attempts have a parent receipt only. Later workers also
        # publish an exit receipt, which must agree with the parent and archived job.
        if (directory/'exit.json').is_file():
            exit_record = read(directory/'exit.json')
            if exit_record['code'] != 0 or exit_record['key'] != key:
                return False
        return (receipt['key']==key and receipt['attempt']==directory.name
                and receipt['returncode']==0 and receipt['files']==hashes(directory)
                and fingerprint(read(directory/'job.json'))==key)
    except (OSError,ValueError,KeyError,TypeError):
        return False


def matching_attempts(output, label, key):
    folder = output/'runs'/label/key[:16]
    return [p for p in sorted(folder.glob('*')) if p.is_dir() and cached(p,key)]


def finish_attempt(stage, final, code, elapsed, key, cmd):
    if list(stage.glob('*.lock')):
        raise BlockingIOError('native lock retained at '+str(stage))
    shutil.copytree(stage, final, dirs_exist_ok=True)
    expected = hashes(stage)
    actual = hashes(final)
    actual.pop('pending.json', None)
    if actual != expected or fingerprint(read(final/'job.json')) != key:
        raise OSError('native copy verification failed')
    save(final/'receipt.json',{'key':key,'files':actual,'returncode':code,'elapsed_s':elapsed,
                               'argv':cmd,'hardware':'NOT_RELEASED','attempt':final.name})
    (final/'pending.json').unlink()


def _worker_active(pid):
    if not isinstance(pid, int) or pid <= 0:
        raise ValueError('invalid native worker pid')
    if os.name == 'nt':
        active = subprocess.check_output(['tasklist', '/FI', f'PID eq {pid}', '/FO', 'CSV', '/NH'], timeout=10)
        rows = csv.reader(active.decode('ascii', errors='replace').splitlines())
        return any(len(row) > 1 and row[1] == str(pid) for row in rows)
    try:
        os.kill(pid, 0)  # POSIX existence probe, sends no signal
    except ProcessLookupError:
        return False
    return True


def recover_attempts(output, scratch):
    """Import a completed worker once. Keep unrelated backends available on a broken marker."""
    for marker in sorted((output/'runs').glob('*/*/*/pending.json')):
        final = marker.parent
        label = final.parents[1].name
        try:
            info = read(marker)
            stage = Path(info['stage']).resolve()
            if stage.parent != scratch or stage.name != final.name or not (stage/'exit.json').is_file():
                continue
            status = read(stage/'exit.json')
            if (status['key'] != info['key'] or info.get('pid') != status['pid']
                    or final.parent.name != info['key'][:16] or _worker_active(status['pid'])):
                continue
            if fingerprint(read(stage/'job.json')) != info['key']:
                raise ValueError('pending job signature mismatch')
            finish_attempt(stage,final,status['code'],status['elapsed_s'],info['key'],info['command'])
            log(output,label,'SOLVED' if not status['code'] else 'FAILED',
                recovered=True,attempt=final.name,key=info['key'])
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            log(output,label,'BLOCKED',reason='pending worker: '+str(exc),attempt=final.name)


def log(output, label, state, **details):
    row = {'utc':datetime.now(timezone.utc).isoformat(),'case':label,'state':state,**details}
    with (output/'events.jsonl').open('a',encoding='utf8') as stream:
        stream.write(json.dumps(row,ensure_ascii=False)+'\n')
    print(json.dumps(row,ensure_ascii=False),flush=True)


def stop_expired_rim(stage, key):
    """Bound the optional Windows COM request separately from the native worker."""
    if os.name != 'nt' or (stage/'solve.json').exists() or not (stage/'Coupon.aedt.lock').is_file():
        return 'no active Windows solution to stop'
    cmd = [sys.executable, '-B', '-X', 'utf8', '-m', 'planarmag.experiments.owned_aedt', str(stage), key]
    try:
        result = subprocess.run(cmd, cwd=stage, env={**os.environ, 'PYTHONPATH':str(ROOT/'src')},
                                timeout=15, capture_output=True, encoding='utf8', errors='replace')
        return (result.stderr if result.returncode else result.stdout).strip()[-440:]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return str(exc)


def run_job(spec, case, label, output, scratch, project, repeat=False, deadline=None):
    job = identity(spec,case,project)
    key = fingerprint(job)
    folder = output/'runs'/label/key[:16]
    folder.mkdir(parents=True,exist_ok=True)
    pending = next((output/'runs'/label).glob('*/*/pending.json'),None)
    if pending:
        log(output,label,'BLOCKED',reason='unresolved worker, check pending.json',path=str(pending))
        return None
    backend = case.get('backend','terminal')
    if not repeat:
        for attempt in sorted(folder.iterdir(),reverse=True):
            if cached(attempt,key):
                log(output,label,'SOLVED',cache=True,attempt=attempt.name,key=key)
                return attempt
    for marker in (output/'runs').glob('*/*/*/pending.json'):
        other = marker.parents[2].name
        if (other=='plecs') == (backend=='plecs'):
            log(output,label,'BLOCKED',reason='unresolved native worker for '+other,path=str(marker))
            return None
    log(output,label,'PLANNED',key=key)
    for trial in range(spec['budget']['retries']+1):
        if deadline is not None and time.monotonic()+spec['budget']['case_s'] > deadline:
            log(output,label,'BLOCKED',reason='remaining budget below one timebox')
            return None
        token = str(int(time.time()))+'-'+uuid.uuid4().hex[:8]
        stage, final = scratch/token,folder/token
        stage.mkdir(parents=True,exist_ok=False)
        final.mkdir()
        save(stage/'job.json',job)
        cmd = [sys.executable,'-B','-X','utf8','-u','-m','planarmag.experiments.worker',str(stage)]
        if backend=='plecs':
            cmd.append(str(project))
        start = time.monotonic()
        marker = final/'pending.json'
        save(marker,{'stage':str(stage),'key':key,'command':cmd})
        with (stage/'run.log').open('wb') as stream:
            try:
                proc = subprocess.Popen(cmd,cwd=stage,stdout=stream,stderr=subprocess.STDOUT,
                                        env={**os.environ,'PYTHONPATH':str(ROOT/'src')})
            except OSError:
                stream.write(traceback.format_exc().encode('utf8'))
                stream.flush()
                finish_attempt(stage,final,1,time.monotonic()-start,key,cmd)
                raise
            save(marker,{'stage':str(stage),'key':key,'pid':proc.pid,'command':cmd})
            log(output,label,'RUNNING',trial=trial,pid=proc.pid,attempt=token,key=key)
            try:
                code = proc.wait(timeout=spec['budget']['case_s'])
            except subprocess.TimeoutExpired:
                log(output,label,'BLOCKED',reason='worker timebox; no relaunch',pid=proc.pid,stage=str(stage))
                if 'rim' in spec:
                    response = stop_expired_rim(stage, key)
                    log(output, label, 'BLOCKED', reason='expired solver response', attempt=token, response=response)
                    if response.lower() == 'stopped':
                        try:
                            proc.wait(timeout=25)
                        except subprocess.TimeoutExpired:
                            pass
                return None
        elapsed = time.monotonic()-start
        if list(stage.glob('*.lock')):
            log(output,label,'BLOCKED',reason='native lock retained',stage=str(stage))
            return None
        finish_attempt(stage,final,code,elapsed,key,cmd)
        if code==0:
            log(output,label,'SOLVED',elapsed_s=elapsed,attempt=token,key=key)
            return final
        tail = (final/'run.log').read_text(encoding='utf8',errors='replace')[-1600:]
        transient = any(msg in tail for msg in ('resource gate','existing AEDT session','server busy'))
        log(output,label,'BLOCKED' if transient else 'FAILED',reason=tail[-440:],attempt=token,key=key)
        if not transient or trial>=spec['budget']['retries']:
            return None
        # Only retry a transient before a solve starts. Require an observed change.
        if (final/'solve.json').exists() or 'analyze {' in tail:
            return None
        if 'resource gate' in tail:
            from ctypes import c_uint64, windll, byref
            status = (c_uint64*8)(64)
            if (not windll.kernel32.GlobalMemoryStatusEx(byref(status))
                    or status[2]<spec['budget']['min_free_gib']*2**30 or shutil.disk_usage(stage).free<20*2**30):
                return None
        elif 'existing AEDT session' in tail:
            if b'ansysedt.exe' in subprocess.check_output(['tasklist','/FI','IMAGENAME eq ansysedt.exe','/NH'],timeout=10).lower():
                return None
        else:
            return None
    return None


def store_result(output, label, folder, record):
    record.update(case_id=label,source=folder.relative_to(output).as_posix(),hardware='NOT_RELEASED',
                  attempt=folder.name, schema_version='0.2.0',receipt_sha256=digest(folder/'receipt.json'))
    dest = output/'analysis'/folder.name
    dest.mkdir(exist_ok=True,parents=True)
    save(dest/'result.json',record)
    with closing(sqlite3.connect(output/'experiments.sqlite')) as db:
        db.execute('CREATE TABLE IF NOT EXISTS runs_v020 (attempt TEXT PRIMARY KEY, case_id TEXT, tier TEXT, state TEXT, source TEXT, evidence TEXT)')
        db.execute('INSERT OR REPLACE INTO runs_v020 VALUES(?,?,?,?,?,?)',
                   (folder.name,label,'CIRCUIT' if label=='plecs' else 'L3',record['state'],record['source'],
                    json.dumps(record,allow_nan=False,ensure_ascii=False)))
        db.commit()
    log(output,label,record['state'],attempt=folder.name,failed=record.get('failed',[]))


def analyze(output,label,folder):
    try:
        if label=='plecs':
            from planarmag.experiments.llc_window import analyze_window
            result = analyze_window(folder,output/'analysis'/folder.name)
        elif label.startswith('spps.'):
            from planarmag.experiments.winding_checks import evaluate_winding
            result = evaluate_winding(folder)
        else:
            result = evaluate(folder)
    except Exception as exc:
        result = {'state':'BLOCKED','failed':[str(exc)],'trace':traceback.format_exc()}
    return result


def process(output,label,folder):
    result = analyze(output,label,folder)
    store_result(output,label,folder,result)
    return result


def add_options(parser):
    parser.add_argument('--config',type=Path,default=DEFAULT_CONFIG)
    parser.add_argument('--only',choices=['all','bare','landed','plecs','spps','benchmark'],default='all')
    parser.add_argument('--winding',type=Path,help='SPPS supplement, defaults to winding.json next to config')
    parser.add_argument('--case',action='append',help='case name, repeatable')
    parser.add_argument('--llc-root',type=Path,default=LLC)
    parser.add_argument('--scratch',type=Path,default=Path(os.getenv('TEMP','D:/Temp'))/'PM020')
    parser.add_argument('--live',action='store_true',help='run missing native cases')
    parser.add_argument('--repeat',action='store_true',help='keep prior result and repeat selected cases')
    parser.add_argument('--replicate',action='store_true',help='ensure two independent coarse solves per selected terminal')
    parser.add_argument('--measurements',type=Path,help='strict L4 JSON(L) with relative raw files')
    parser.add_argument('--report',action='store_true',help='recompute accepted results from receipts')
    parser.set_defaults(func=main)


def main(args):
    raw = read(args.config)
    schema = RimCampaign if 'rim' in raw else Campaign
    spec = schema.model_validate(raw).model_dump()
    output = (ROOT/spec['output']).resolve()
    if not output.is_relative_to((ROOT/'artifacts/experiments').resolve()):
        raise ValueError('experiment output outside workspace')
    winding_path = args.winding or args.config.with_name('winding.json')
    winding = None
    if args.winding or args.only=='spps' or ('rim' not in spec and winding_path.is_file()):
        winding = Winding.model_validate_json(winding_path.read_bytes()).model_dump()
    available = dict(cases(spec,args.only,winding))
    labels = list(dict.fromkeys(args.case or available))
    if not set(labels)<=set(available):
        raise ValueError('unknown case or group')
    if not labels:
        raise ValueError('empty selection')
    if (args.repeat or args.replicate) and not args.live:
        raise ValueError('repeat or replicate requires --live')
    if args.measurements and not args.report:
        raise ValueError('measurements require --report')
    if not args.live and not args.report:
        print(json.dumps({'state':'PLANNED','cases':labels,'input_sha256':fingerprint(spec),
                          'winding_sha256':fingerprint(winding) if winding else None}))
        return 0
    scratch = args.scratch.resolve()
    if args.live and (not str(scratch).isascii() or scratch.is_relative_to(output)):
        raise ValueError('choose an ASCII --scratch path')
    output.mkdir(exist_ok=True,parents=True)
    with writer(output/'.writer'):
        # A report rebuild inspects every case, even when --case selects one job.
        archive = ROOT / 'artifacts/archive' / output.name / 'github'
        offline = archive / 'offloaded.json'
        history = ROOT / 'artifacts/archive/PM020-20261229-01a2c024/github/PM020-R12-index.json'
        missing = set()
        if history.is_file() and output.parent == ROOT / 'artifacts/experiments':
            prefix = output.relative_to(ROOT).as_posix() + '/runs/'
            for name, item in read(history)['files'].items():
                if not name.startswith(prefix) or not (name.endswith('.fld') or '.aedtresults/' in name):
                    continue
                label = name[len(prefix):].split('/', 1)[0]
                if label in missing or not (args.report or label in labels):
                    continue
                path = ROOT / name
                if not path.is_file() or path.stat().st_size != item['size']:
                    missing.add(label)
            restore = 'python scripts/restore_v1_history.py --github --scope all'
        elif offline.is_file():
            archived_cases = read(offline)['cases']
            for label in archived_cases if args.report else labels:
                for name, size in archived_cases.get(label, {}).items():
                    path = output / name
                    if not path.is_file() or path.stat().st_size != size:
                        missing.add(label)
                        break
            restore = 'python ' + (archive / 'restore_pm020.py').relative_to(ROOT).as_posix() + ' --github'
        if missing:
            print(json.dumps({'state': 'BLOCKED', 'reason': 'archived solver data',
                              'cases': sorted(missing), 'restore': restore}))
            return 1
        snapshot = output/(fingerprint(spec)+'.json')
        if not snapshot.exists():
            save(snapshot,spec)
        if read(snapshot)!=spec:
            raise ValueError('archived configuration has changed')
        prereg = output/'preregistered.json'
        if not prereg.exists():
            save(prereg,spec)
        initial = read(prereg)
        if any(initial.get(field) != spec.get(field) for field in initial.keys() | spec.keys() if field != 'budget'):
            raise ValueError('changed experiment inputs or acceptance limits require a new experiment id')
        if winding:
            frozen = output/'winding_input.json'
            if not frozen.exists():
                save(frozen,winding)
            if read(frozen)!=winding:
                raise ValueError('changed winding parameters require a new experiment id')
        deadline = time.monotonic()+spec['budget']['campaign_s']
        ok = True
        if args.live:
            scratch.mkdir(exist_ok=True,parents=True)
            recover_attempts(output,scratch)
            for label in labels:
                try:
                    case = available[label]
                    folder = run_job(spec,case,label,output,scratch,args.llc_root.resolve(),args.repeat,deadline)
                    if folder is None:
                        if 'rim' in spec:
                            recover_attempts(output, scratch)
                        ok = False
                        continue
                    result = process(output,label,folder)
                    if result['state'] in ('BLOCKED','FAILED'):
                        ok = False
                        continue
                    if args.replicate and case.get('mesh')=='coarse' and 'layout' in case:
                        key = read(folder/'receipt.json')['key']
                        if len(matching_attempts(output,label,key))<2:
                            other = run_job(spec,case,label,output,scratch,args.llc_root.resolve(),True,deadline)
                            if other is None or process(output,label,other)['state']!='SOLVED':
                                ok = False
                except Exception as exc:
                    ok = False
                    log(output,label,'FAILED',reason=repr(exc))
            recover_attempts(output,scratch)
        if args.report:
            from planarmag.reporting.experiment020 import report
            ok = report(output,spec,args.llc_root.resolve(),labels,args.measurements,
                        scratch if args.live and args.only in ('all','benchmark') and not args.case and 'rim' not in spec else None,
                        winding=winding) and ok
        return 0 if ok else 1
