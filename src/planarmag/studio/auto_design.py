"""Reproducible Studio screening, native AC sections and evidence-based re-ranking."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import time
from contextlib import contextmanager
import uuid

from .design_state import SCHEMA, fingerprint, resolve_design
from .optimizer import optimize_design, pareto_front_indices


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    os.replace(tmp, path)


def _read(path):
    return Path(path).read_text(encoding='utf-8-sig')


def _check(candidate):
    if not candidate['feasible'] or any(c['status'] == 'FAIL' for c in candidate['constraints']):
        raise ValueError('Infeasible candidate')
    design = resolve_design(candidate['project'])
    if any(design.get(k) != candidate.get(k) for k in ('geometry_hash', 'layout_hash')):
        raise ValueError('Geometry or routing differs from optimization')
    return design


def _accept(result, design, input_hash):
    from .active_learning import winding_sample
    from .design_state import winding_loss

    admission = winding_sample(result, geometry_hash=design['geometry_hash'], input_hash=input_hash)
    if not admission['ok']:
        raise ValueError(f'Native readback rejected: {admission}')
    if not math.isclose(result['dc_loss_w'], winding_loss(design)['p_dc_total_w'], rel_tol=1e-6):
        raise ValueError('FEMM and PCB length-based DC references differ')
    return admission['sample']


@contextmanager
def _study_lock(folder):
    """Lock the output during solver execution, including resume after a crash."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    with (folder.parent / ('.' + folder.name + '.lock')).open('a+b') as lock:
        lock.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _case(candidate, path, execute, timeout_s):
    from .winding_ac import build_winding_case, run_winding_ac

    design = _check(candidate)
    case = build_winding_case(design)
    expected = case['input_hash']
    path.mkdir(parents=True, exist_ok=True)
    snapshot = path / 'design.json'
    if snapshot.exists() and fingerprint(json.loads(_read(snapshot))) != fingerprint(design):
        raise ValueError('Saved design does not match resolved candidate')
    if not snapshot.exists():
        write_json(snapshot, design)
    reused = False
    attempts = sorted(path.glob('attempt-*'))
    if execute and attempts:
        prior = attempts[-1]
        if not (prior / 'result.json').is_file():
            raise RuntimeError('Previous FEMM attempt unresolved, inspect ' + str(prior))
        result = json.loads(_read(prior / 'result.json'))
        if result.get('worker_state') == 'IN_FLIGHT_OR_UNKNOWN':
            raise RuntimeError('FEMM worker unresolved, inspect ' + str(prior))
        if result.get('eligible_for_rerank'):
            result['output_dir'] = str(prior)
            if result.get('raw_relative_dir') == 'native':
                result['raw_dir'] = str(prior / 'native')
            sample = _accept(result, design, expected)
            reused = True
        elif len(attempts) >= 3:
            raise RuntimeError('Three attempts recorded. Diagnose before starting a new study.')
    if not reused:
        attempt = path / f'attempt-{len(attempts)+1:02}'
        result = run_winding_ac(design, attempt, execute=execute, timeout_s=timeout_s)
        sample = None
        if execute and result.get('eligible_for_rerank'):
            sample = _accept(result, design, expected)
    record = {key: result.get(key) for key in ('status', 'copper_loss_w', 'dc_loss_w', 'validation',
                                               'blocked_reason', 'errors', 'output_dir', 'run_id')}
    record.update(id=candidate['id'], input_hash=expected, geometry_hash=design['geometry_hash'],
                  layout_hash=design.get('layout_hash'), eligible_for_rerank=bool(sample), reused=reused)
    if sample:
        write_json(path / 'admission.json', sample)
    return record, sample


def rerank(candidates, solver):
    """Replace winding watts once. Never put unsolved estimates on this front."""
    by_id = {candidate['id']: candidate for candidate in candidates}
    rows = []
    for solution in solver:
        if not solution.get('eligible_for_rerank') or solution['status'] != 'VERIFIED_LIVE_AC':
            continue
        candidate = by_id[solution['id']]
        if any(solution.get(k) != candidate.get(k) for k in ('geometry_hash', 'layout_hash')):
            raise ValueError('Cannot transfer results between designs')
        if not candidate['feasible'] or any(c['status'] == 'FAIL' for c in candidate['constraints']):
            raise ValueError('Rejected candidate cannot enter a verified front')
        metrics = candidate['metrics']
        ac = solution['copper_loss_w']
        rows.append(dict(id=solution['id'], geometry_hash=solution['geometry_hash'],
                         layout_hash=solution['layout_hash'], project=candidate['project'],
                         copper_loss_w=ac, analytical_copper_loss_w=metrics['p_cu_w'],
                         change_pct=100 * (ac / metrics['p_cu_w'] - 1),
                         conduction_loss_w=ac + metrics['p_term_w'] + metrics['p_via_w'],
                         via_peak_j_proxy_a_mm2=metrics.get('via_peak_j_proxy_a_mm2'),
                         via_peak_to_mean=metrics['via_peak_to_mean'],
                         via_effective_area_mm2=metrics['via_effective_area_mm2'], volume_m3=metrics['volume_m3']))
    keys = ('conduction_loss_w', 'via_peak_to_mean', 'via_effective_area_mm2', 'volume_m3')
    if rows and all(row['via_peak_j_proxy_a_mm2'] is not None for row in rows):
        keys += ('via_peak_j_proxy_a_mm2',)
    front = pareto_front_indices([[row[k] for k in keys] for row in rows]) if rows else []
    return sorted([rows[i] for i in front], key=lambda row: row['id'])


def _priority(candidates, limit):
    # Give different primary groups a chance at the same solver budget.
    first, other, groups = [], [], set()
    for candidate in candidates:
        group = candidate['metrics']['primary_via_count']
        (other if group in groups else first).append(candidate)
        groups.add(group)
    return (first + other)[:limit]


def _challenger(optimization, tried, records):
    """Use measured analytical error only to allocate the next FEMM run."""
    lookup = {c['id']: c for c in tried}
    deviations = [r['copper_loss_w'] / lookup[r['id']]['metrics']['p_cu_w'] - 1
                  for r in records if r.get('eligible_for_rerank')]
    if not deviations:
        return None
    front = rerank(tried, records)
    # Probe the nearest untested point whose optimistic winding loss would
    # improve at least one solved point. No estimated watts enter the database.
    best = min(c['conduction_loss_w'] for c in front)
    radius = max(abs(v) for v in deviations)
    seen = {c['layout_hash'] or c['geometry_hash'] for c in tried}
    choices = []
    for c in optimization['candidates']:
        m = c['metrics']
        if (c['layout_hash'] or c['geometry_hash']) in seen:
            continue
        if m['conduction_loss_w'] - radius * m['p_cu_w'] <= best:
            choices.append(c)
    return min(choices, key=lambda c: (abs(c['metrics']['conduction_loss_w'] - best), c['id']), default=None)


def _save_results(folder, records, samples):
    with (folder / 'sections.csv').open('w', newline='', encoding='utf-8-sig') as stream:
        fields = ['id', 'status', 'input_hash', 'geometry_hash', 'layout_hash', 'dc_loss_w',
                  'copper_loss_w', 'eligible_for_rerank', 'elapsed_s', 'error']
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(records)
    db = sqlite3.connect(folder / 'research.sqlite')
    try:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS cases (id TEXT PRIMARY KEY, status TEXT, evidence TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS winding_ac (input_hash TEXT PRIMARY KEY, evidence TEXT)')
            db.execute('DELETE FROM cases')
            db.execute('DELETE FROM winding_ac')
            for record in records:
                db.execute('INSERT INTO cases VALUES (?,?,?)', (record['id'], record['status'], json.dumps(record)))
            for sample in samples:
                db.execute('INSERT OR IGNORE INTO winding_ac VALUES (?,?)', (sample['input_hash'], json.dumps(sample)))
    finally:
        db.close()


def _report(folder, records, front):
    lines = ['# 绕组截面复核', '', '硬件 NOT_RELEASED。端接采用直流近似，三维孔电流待验证。', '',
             '|候选|状态|直流绕组 W|FEMM 折算 W|进入复排|', '|---|---|---:|---:|---|']
    for row in records:
        values = [row.get(key) for key in ('id', 'status', 'dc_loss_w', 'copper_loss_w', 'eligible_for_rerank')]
        lines.append('|' + '|'.join('—' if v is None else str(v) for v in values) + '|')
    lines.extend(['', '复排前沿 ' + (', '.join(c['id'] for c in front) or '空'), '',
                  '详见 study.json、sections.csv 和 research.sqlite。'])
    (folder / 'report.md').write_text(chr(10).join(lines), encoding='utf-8')


def run_auto_design(project, out_dir, options=None, *, execute=False, max_cases=2, timeout_s=120, context=None):
    with _study_lock(Path(out_dir).resolve()):
        return _run(project, out_dir, options, execute, max_cases, timeout_s, context)


def _run(project, out_dir, options, execute, max_cases, timeout_s, context):
    if type(max_cases) is not int or not 1 <= max_cases <= 12:
        raise ValueError('max_cases must be between 1 and 12')
    if not 0 < timeout_s <= 300:
        raise ValueError('timeout_s must be in (0,300]')
    options = dict(options or {})
    options.pop('output_dir', None)
    options.setdefault('population', 16)
    options.setdefault('generations', 6)
    options.setdefault('seed', 20261230)
    folder = Path(out_dir).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    modules = ['auto_design', 'design_state', 'optimizer', 'termination_designer', 'pcb_geometry',
               'winding_ac', 'winding_board', 'loss_analyzer', 'femm_runner', 'active_learning',
               'thermal_coupled', 'design_theory', 'winding_designer', 'via_designer', 'wave_feedback']
    sources = {name: hashlib.sha256(Path(__file__).with_name(name + '.py').read_bytes()).hexdigest()
               for name in modules}
    engine = Path(__file__).resolve().parents[1] / 'solvers/dowell/engine.py'
    sources['dowell'] = hashlib.sha256(engine.read_bytes()).hexdigest()
    request = dict(schema=SCHEMA, project=project, options=options, execute=execute, max_cases=max_cases,
                   timeout_s=timeout_s, source_sha256=sources)
    digest = fingerprint(request)
    receipt = folder / 'input.json'
    if receipt.exists():
        if digest != fingerprint(json.loads(_read(receipt))):
            raise ValueError('Run directory contains a different request or implementation. Choose a new directory.')
    elif any(folder.iterdir()):
        raise ValueError('Expected an empty or matching run directory')
    else:
        write_json(receipt, request)
    stamp = datetime.now(timezone.utc).isoformat()
    start = time.perf_counter()
    archive = folder / 'optimization'
    saved = archive / 'result.json'
    if saved.exists() and (folder / 'optimization.sha256').exists():
        optimization = json.loads(_read(saved))
        if fingerprint(optimization) != _read(folder / 'optimization.sha256').strip():
            raise ValueError('Optimization receipt changed')
    else:
        if archive.exists():
            archive.rename(folder / ('incomplete-' + uuid.uuid4().hex[:10]))
        optimization = optimize_design(project, dict(options, output_dir=str(archive)))
        write_json(saved, optimization)
        (folder / 'optimization.sha256').write_text(fingerprint(optimization), encoding='ascii')
    candidates = _priority(optimization['pareto'], max_cases)
    solver, samples = [], []
    for index in range(max_cases):
        feedback = index == len(candidates)
        if feedback:
            extra = _challenger(optimization, candidates, solver)
            if extra is None:
                break
            candidates.append(extra)
        candidate = candidates[index]
        if context:
            context.wait_if_paused()
            context.check_timeout()
            context.log('INFO', 'FEMM ' + candidate['id'])
        case_start = time.perf_counter()
        try:
            record, sample = _case(candidate, folder / candidate['id'], execute, timeout_s)
            if sample:
                samples.append(sample)
        except Exception as exc:
            record = dict(id=candidate['id'], status='FAILED', eligible_for_rerank=False,
                          error=f'{type(exc).__name__}: {exc}')
        record['selection'] = 'feedback' if feedback else 'analytical_front'
        record['elapsed_s'] = time.perf_counter() - case_start
        solver.append(record)
        write_json(folder / 'progress.json', solver)
    front = rerank(candidates, solver)
    _save_results(folder, solver, samples)
    _report(folder, solver, front)
    if not candidates:
        status = 'NO_FEASIBLE_CANDIDATE'
    elif not execute:
        status = 'PLANNED' if all(r['status'] == 'DRY_RUN' for r in solver) else 'BLOCKED'
    elif len(samples) == len(candidates):
        status = 'VERIFIED_2D_SECTIONS'
    elif samples:
        status = 'PARTIAL'
    else:
        status = 'FAILED' if any(r['status'] == 'FAILED' for r in solver) else 'BLOCKED'
    result = dict(ok=bool(samples) or status == 'PLANNED', status=status, input_hash=digest,
                  started_utc=stamp, elapsed_s=time.perf_counter() - start, archive=str(folder),
                  optimization=optimization, selected=optimization['selected'], solver=solver, reranked=front,
                  scope='2D AC sections scaled to layer lengths + L0 terminations; 3D verification pending',
                  hardware='NOT_RELEASED')
    receipt = {**result, 'optimization': 'optimization/result.json'}
    write_json(folder / 'study.json', receipt)
    with (folder / 'history.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(dict(started_utc=stamp, elapsed_s=result['elapsed_s'], status=status,
                                     solver=solver), ensure_ascii=False) + chr(10))
    return result
