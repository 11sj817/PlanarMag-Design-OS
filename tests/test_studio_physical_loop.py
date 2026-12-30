"""Round 2 regressions for the routed four-layer teaching project."""
import copy
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from planarmag.studio import design_state, design_theory, loss_analyzer, optimizer
from planarmag.studio.auto_design import rerank, run_auto_design
from planarmag.studio.service import StudioService


class PhysicalLoopTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((ROOT / 'projects/V1-STUDIO-DEMO/round2.json').read_text('utf-8'))
        self.p = self.cfg['project']

    def test_turns_sequence_and_current_polarity(self):
        a = design_state.resolve_design(self.p)
        self.p['winding'].update(primary_turns=8, secondary_turns=2, sequence='PSPS')
        b = design_state.resolve_design(self.p)
        self.assertEqual([r['turns'] for r in b['layers']], [4, 2, 4, 2])
        self.assertEqual([r['direction'] for r in b['layers']], [1, -1, 1, -1])
        for design, count in [(a, 3), (b, 2)]:
            self.assertEqual(design_state.routed_losses(design)['primary_groups'], count)
            theory = design_theory.calculate_all(design['project'])['summary']
            losses = loss_analyzer.analyze_losses(design['project'])['summary']
            self.assertEqual(theory['layout_hash'], losses['layout_hash'])
            self.assertAlmostEqual(theory['p_cu_dc_w'], losses['p_dc_total_w'])
            self.assertAlmostEqual(theory['p_cu_w'], losses['p_cu_w'])
        self.assertGreater(design_state.winding_loss(b)['p_dc_total_w'], design_state.winding_loss(a)['p_dc_total_w'])
        with self.assertRaises(ValueError):
            loss_analyzer.analyze_losses(self.p, design=a)

    def test_screen_and_recompute(self):
        result = optimizer.optimize_design(self.p, self.cfg['options'])
        self.assertEqual(result['evaluations'], 3)
        self.assertEqual(result['pareto_size'], 2)
        self.assertIn('C4', str(result['rejected'][0]['failed_constraints']))
        self.assertEqual(result['preference']['method'], 'nondominated_id_order')
        for c in result['pareto']:
            self.assertFalse(any(ck['status'] == 'FAIL' for ck in c['constraints']))
            m = c['metrics']
            self.assertEqual(m['total_vias'], 24 + 3 * m['primary_via_count'])
            self.assertAlmostEqual(m['board_thickness_m'], .00116)
            layers = design_state.resolve_design(c['project'])['layout']['layers']
            expected = 0
            for row in layers:
                path = row['path_m']
                length = sum(math.dist(a, b) for a, b in zip(path, path[1:]))
                rms = 2.17 if row['net'] == 'P' else 8.333 / 2
                expected += length * rms**2 / (58e6 * row['width_m'] * .00014)
            self.assertAlmostEqual(expected, m['p_cu_dc_w'], places=12)
            for bank in m['routed_terminal']['banks'].values():
                self.assertAlmostEqual(sum(bank['rail_current_a']), bank['current_a'])
            self.assertEqual(rerank([c], [dict(id=c['id'], status='FAILED', eligible_for_rerank=False)]), [])
            with self.assertRaises(ValueError):
                rerank([c], [dict(id=c['id'], status='VERIFIED_LIVE_AC', eligible_for_rerank=True,
                                  geometry_hash=c['geometry_hash'], layout_hash='stale')])

    def test_cli_and_job_json_order_give_identical_ids(self):
        options = self.cfg['options']
        options['variables']['feed_width_m'] = [.0015, .0016]
        direct = optimizer.optimize_design(self.p, options)
        queued = optimizer.optimize_design(self.p, json.loads(json.dumps(options, sort_keys=True)))
        for group in ('pareto', 'candidates', 'rejected'):
            self.assertEqual([(c['id'], c['variables']) for c in direct[group]],
                             [(c['id'], c['variables']) for c in queued[group]])

    def test_peak_gate_is_independent_of_mean_current(self):
        self.p['constraints']['via_peak_j_proxy_limit_a_mm2'] = 20.0
        result = optimizer.optimize_design(self.p, self.cfg['options'])
        self.assertEqual(result['pareto'], [])
        self.assertTrue(any('via_peak_screen' in str(c['failed_constraints']) for c in result['rejected']))
        self.p['constraints']['via_peak_j_proxy_limit_a_mm2'] = 25.0
        result = optimizer.optimize_design(self.p, self.cfg['options'])
        self.assertEqual([c['metrics']['primary_via_count'] for c in result['candidates']], [6])
        candidate = result['pareto'][0]
        self.assertLessEqual(candidate['metrics']['via_peak_j_proxy_a_mm2'], 25.0)

    def test_api_versions_and_run_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            service = StudioService(workspace=folder, auto_start_engine=False)
            for _ in range(2):
                self.assertTrue(service.save_project(self.p)['ok'])
            self.p['winding']['layer_sequence'] = 'PSPS'
            self.assertTrue(service.save_project(self.p)['ok'])
            versions = service.versions()['versions']
            self.assertEqual(len(versions), 2)
            self.assertNotEqual(versions[0]['layout_hash'], versions[1]['layout_hash'])
            self.assertTrue(any(item['path'].startswith('metrics.') for item in versions[0]['changes']))
            self.assertEqual(service.get_project()['winding']['sequence'], 'PSPS')
            root = Path(folder) / 'study'
            study = run_auto_design(out_dir=root, **self.cfg)
            self.assertEqual(study['status'], 'PLANNED')
            self.assertEqual(study['reranked'], [])
            self.assertTrue(all(c['metrics']['primary_groups'] == 2 for c in study['optimization']['pareto']))
            self.p['frequency_hz'] = 400000
            with self.assertRaises(ValueError):
                run_auto_design(out_dir=root, **self.cfg)

    def test_missing_and_conflicting_inputs(self):
        for field, value in [('primary_turns', 3), ('secondary_turns', False), ('primary_current_rms_a', 0)]:
            p = copy.deepcopy(self.p)
            p['winding'][field] = value
            with self.assertRaises(ValueError):
                design_state.resolve_design(p)
        self.p['winding'].update(primary_turns=6, primary_turns_total=8)
        with self.assertRaises(ValueError):
            design_state.resolve_design(self.p)


if __name__ == '__main__':
    unittest.main()
