"""PM-DOS Studio V1 round 2, file-based entry point."""
from pathlib import Path
import argparse
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from planarmag.studio.auto_design import run_auto_design, write_json


def review_boards(result, folder, maxwell):
    from planarmag.studio.design_state import resolve_design
    from planarmag.studio.kicad_export import export_kicad_research_board
    from planarmag.studio.maxwell_winding import prepare_maxwell

    reviews = []
    for record in result['solver']:
        if not record.get('eligible_for_rerank'):
            continue
        root = folder / record['id']
        candidate = json.loads((root / 'design.json').read_text('utf-8'))
        design = resolve_design(candidate['project'])
        if not design.get('layout_hash') or design['layout_hash'] != record['layout_hash']:
            raise ValueError('Eligible FEMM section lacks a matching routed board')
        board = export_kicad_research_board(design['project'], out_dir=root / 'kicad', options={'mode': 'winding'})
        matches = board.get('layout_hash') == design['layout_hash'] and board.get('ok')
        stage = prepare_maxwell(design, root / 'maxwell', execute=maxwell and matches is True)
        reviews.append(dict(id=record['id'], layout_hash=design['layout_hash'],
                            kicad=board['status'], kicad_ok=bool(matches), board=board.get('kicad_pcb'),
                            maxwell=stage['status'], prepared=stage['prepared'], receipt=stage['files']['receipt'],
                            blocking_reasons=stage.get('blocking_reasons'), physical=stage.get('physical_validation')))
    if reviews:
        name = 'boards' if not (folder / 'boards.json').exists() else 'boards-' + str(len(list(folder.glob('boards*.json'))))
        write_json(folder / (name + '.json'), reviews)
    return reviews


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--config', type=Path, default=ROOT / 'projects/V1-STUDIO-DEMO/round2.json')
    cli.add_argument('--out', required=True, type=Path)
    cli.add_argument('--execute', action='store_true', help='solve shortlisted sections with FEMM')
    cli.add_argument('--boards', action='store_true', help='Run KiCad and prepare Maxwell B/C for each accepted section')
    cli.add_argument('--maxwell-b', action='store_true', help='Request B coarse if native preflight permits it')
    args = cli.parse_args()
    if (args.boards or args.maxwell_b) and not args.execute:
        cli.error('Board review needs an executed section study (--execute)')
    config = json.loads(args.config.read_text('utf-8-sig'))
    result = run_auto_design(out_dir=args.out, execute=args.execute, **config)
    detail = result['optimization']
    if args.boards or args.maxwell_b:
        boards = review_boards(result, args.out, args.maxwell_b)
        print(json.dumps(boards, ensure_ascii=False))
        if any(not row['kicad_ok'] or not row['prepared'] for row in boards):
            return 3
    print(json.dumps(dict(status=result['status'], input_hash=result['input_hash'], archive=result['archive'],
                          evaluations=detail['evaluations'], feasible=len(detail['candidates']),
                          pareto=detail['pareto_size'], solver=result['solver'],
                          reranked=[c['id'] for c in result['reranked']]), ensure_ascii=False))
    if args.maxwell_b and any(row['maxwell'] != 'SOLVED' for row in boards):
        return 4
    return 0 if result['status'] in ('PLANNED', 'VERIFIED_2D_SECTIONS') else 2


if __name__ == '__main__':
    raise SystemExit(main())
