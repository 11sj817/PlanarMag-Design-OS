"""Read back a Studio native section study without contacting a solver."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]
from planarmag.studio.design_state import fingerprint, resolve_design
from planarmag.studio.winding_ac import build_winding_case
from planarmag.studio.auto_design import rerank
from test_studio_winding_ac import replay_native


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def audit(folder):
    study = read(folder / 'study.json')
    cfg = read(folder / 'input.json')
    require(fingerprint(cfg) == study['input_hash'], 'changed request')
    for name, expected in cfg['source_sha256'].items():
        path = 'solvers/dowell/engine.py' if name == 'dowell' else 'studio/' + name + '.py'
        raw = (ROOT / 'src/planarmag' / path).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == expected, 'changed source ' + name)
    opt = read(folder / 'optimization/result.json')
    require(fingerprint(opt) == (folder / 'optimization.sha256').read_text().strip(), 'optimization changed')
    require(study['solver'] and study['status'] == 'VERIFIED_2D_SECTIONS', 'unqualified study')
    db = sqlite3.connect((folder / 'research.sqlite').resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
    try:
        require(db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'SQLite integrity')
        cases = {key: json.loads(v) for key, v in db.execute('SELECT id,evidence FROM cases')}
        labels = {key: json.loads(v) for key, v in db.execute('SELECT input_hash,evidence FROM winding_ac')}
    finally:
        db.close()
    require(cases == {row['id']: row for row in study['solver']}, 'database and solver records differ')
    require(set(labels) == {row['input_hash'] for row in study['solver']}, 'unexpected label set')
    candidates = {row['id']: row for row in opt['candidates']}
    for candidate in opt['pareto']:
        require(candidate == candidates[candidate['id']], 'front and candidate record differ')
        require(candidate['feasible'] and all(c['status'] != 'FAIL' for c in candidate['constraints']),
                'infeasible candidate on analytical front')
    results = []
    for row in study['solver']:
        key = row['id']
        item = folder / key
        candidate = candidates[key]
        design = resolve_design(candidate['project'])
        require(fingerprint(design) == fingerprint(read(item / 'design.json')), key + ' stale design')
        require(build_winding_case(design)['input_hash'] == row['input_hash'], key + ' stale input')
        attempt = next((p for p in item.glob('attempt-*/result.json') if read(p)['run_id'] == row['run_id']), None)
        require(attempt, key + ' missing attempt')
        native = replay_native(attempt)
        require(native['input_hash'] == row['input_hash'], key + ' native mismatch')
        require(read(item / 'admission.json') == labels[row['input_hash']], key + ' database label')
        fine = native['meshes'][-1]
        for expected, actual in [(row['copper_loss_w'], fine['ac_w']), (row['dc_loss_w'], fine['dc_w']),
                                 (candidate['metrics']['p_cu_dc_w'], fine['dc_w'])]:
            require(math.isclose(expected, actual, rel_tol=1e-5), key + ' independent loss')
        board = item / 'kicad'
        if (folder / 'boards.json').exists():
            board_report = read(board / 'board_report.json')
            require(board_report['ok'] and board_report['layout_hash'] == design['layout_hash'], key + ' board review')
            require(fingerprint(read(board / 'layout.json')) == design['layout_hash'], key + ' board layout')
            readback = read(board / 'readback.json')
            require(all(readback['checks'].values()) and readback['via_count'] == len(design['layout']['vias']),
                    key + ' native board')
            drc = read(board / 'drc.json')
            require(not drc['violations'] and not drc['unconnected_items'], key + ' DRC')
            plan = read(next((item / 'maxwell').glob('*/plan.json')))
            require(plan['layout_hash'] == design['layout_hash'], key + ' Maxwell layout')
        results.append(dict(id=key, selection=row['selection'], layout_hash=design.get('layout_hash'),
                            meshes=native['meshes'], validation=native['validation']))
    front = rerank(list(candidates.values()), study['solver'])
    require(front == study['reranked'], 'front differs')
    return dict(status='VERIFIED_2D_SECTIONS', input_hash=study['input_hash'], samples=len(labels),
                eligible=results, front=[c['id'] for c in front], hardware='NOT_RELEASED')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('study_dir', type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.study_dir), ensure_ascii=False, indent=2))
