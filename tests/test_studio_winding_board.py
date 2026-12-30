"""Four-layer routing gates and optional native KiCad integration."""
from __future__ import annotations

from collections import Counter
import copy
import hashlib
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from planarmag.studio import kicad_export
from planarmag.studio.design_state import fingerprint, resolve_design
from planarmag.studio.winding_board import _check_clearances, export_winding_board


DEMO = Path(__file__).resolve().parents[1] / 'projects/V1-STUDIO-DEMO/project.json'


def candidate(sequence='SPPS', turns=4, count=6, **vias):
    project = json.loads(DEMO.read_text(encoding='utf-8'))
    project.update(routing='winding_board', geometry=dict(edge_clearance_m=.00055, post_clearance_m=.00055))
    project['core'].update(ae_m2=83.2e-6, aw_m2=64e-6, le_m=.0592, ve_m3=4.9152e-6)
    project['winding'].update(foil_thickness_m=.00014, layer_sequence=sequence,
                              primary_turns=turns, secondary_turns=turns // 4)
    project['vias'].update(count=24, primary_count=count, bank_orientation='double_row',
                           feed_position='center', feed_width_m=.0015)
    project['vias'].update(vias)
    return project


class WindingLayoutTests(unittest.TestCase):
    def test_layer_order_signed_turns_paths_and_used_vias(self):
        for sequence, turns, count in [('SPPS', 4, 5), ('SPPS', 8, 6), ('PSPS', 8, 5)]:
            with self.subTest(sequence=sequence, turns=turns, count=count):
                project = candidate(sequence, turns, count)
                original = copy.deepcopy(project)
                design = resolve_design(project)
                self.assertEqual(project, original)
                layout = design['layout']
                self.assertEqual(fingerprint(layout), design['layout_hash'])
                self.assertEqual(''.join(row['net'] for row in layout['layers']), sequence)
                self.assertAlmostEqual(layout['stackup']['total_thickness_m'], .00116)
                for route, layer in zip(layout['layers'], design['layers'], strict=True):
                    path = route['path_m']
                    signed = sum((1 if a[1] < 0 < b[1] else -1 if b[1] < 0 < a[1] else 0)
                                 for a, b in zip(path, path[1:]) if a[0] > 0)
                    self.assertEqual(signed, turns // (2 if route['net'] == 'P' else 4))
                    self.assertEqual(layer['name'], route['name'])
                    self.assertEqual(layer['width_m'], route['width_m'])
                    self.assertAlmostEqual(layer['length_m'], sum(math.dist(a, b) for a, b in zip(path, path[1:])))
                expected = dict(C4=count, P_OUT=count, S_IN=12, S_OUT=12)
                if sequence == 'SPPS':
                    expected['P_IN'] = count
                self.assertEqual(Counter(v['group'] for v in layout['vias']), expected)
                for terminal in ('P_OUT', 'P_IN'):
                    bank = [v['x_m'] for v in layout['vias'] if v['group'] == terminal]
                    if bank:
                        pad = next(p for p in layout['ports'] if p['name'] == terminal)
                        self.assertAlmostEqual(sum(bank) / len(bank), pad['x_m'])

    def test_secondary_lands_on_copper_and_leads_are_per_branch(self):
        for position in ('center', 'end'):
            design = resolve_design(candidate(feed_position=position))
            layout = design['layout']
            secondary = [p for p in layout['ports'] if p['net'] == 'S']
            self.assertEqual([p['current_rms_a'] for p in secondary], [8.333, 8.333])
            self.assertFalse(any(t['role'] == 'S_IN' for t in layout['tracks']))
            for track in layout['tracks']:
                if track['current_path'] == 'bank':
                    self.assertIsNone(track['current_rms_a'])
                    continue
                amps = 2.17 if track['net'] == 'P' else 4.1665
                self.assertAlmostEqual(track['current_rms_a'], amps)
                self.assertLessEqual(amps / (.00014 * track['width_m']) * 1e-6, 20.0)
                if track['net'] == 'S':
                    self.assertIn(track['current_path'], ('winding', 'branch_lead'))

    def test_same_net_turn_short_and_disconnected_barrel_fail_before_export(self):
        layout = resolve_design(candidate())['layout']
        damaged = copy.deepcopy(layout)
        path = next(layer['path_m'] for layer in damaged['layers'] if layer['name'] == 'P2')
        damaged['tracks'].append(dict(layer='P2', net='P', role='C4', width_m=.0005,
                                      path_m=[[0, path[0][1]], [0, path[4][1]]]))
        with self.assertRaisesRegex(ValueError, 'clearance'):
            _check_clearances(damaged, .0002)
        via = next(v for v in layout['vias'] if v['group'] == 'S_IN')
        via['y_m'] = 0
        with self.assertRaisesRegex(ValueError, 'missing copper'):
            _check_clearances(layout, .0002)

    def test_reject_invalid_width_counts_polarity_and_layer_choice(self):
        for key, value in [('feed_width_m', .0011), ('count', 25), ('count', 26),
                           ('primary_count', True), ('pitch_m', -1)]:
            project = candidate()
            project['vias'][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                resolve_design(project)
        project = candidate()
        project['winding']['dot_polarity']['P2'] = -1
        with self.assertRaisesRegex(ValueError, 'additive dots'):
            resolve_design(project)
        for options in [dict(copper_layers=2), dict(run_drc='false')]:
            result = kicad_export.export_research_board(candidate(), options=options)
            self.assertEqual(result['status'], 'INVALID_INPUT')

    def test_mutating_a_cached_design_does_not_export_old_copper(self):
        design = resolve_design(candidate())
        for root, key in [('project', 'id'), ('layout', 'sequence'), ('geometry', 'shape')]:
            damaged = copy.deepcopy(design)
            damaged[root][key] = 'edited'
            self.assertEqual(export_winding_board(damaged, None)['status'], 'INVALID_INPUT')
        supplied = copy.deepcopy(design['geometry'])
        supplied['layers'][0]['track_width_m'] *= .5
        result = kicad_export.export_research_board(design['project'], supplied)
        self.assertEqual(result['status'], 'INVALID_INPUT')

    def test_missing_tools_and_bad_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'existing'
            with patch.object(kicad_export, 'find_kicad_tools', return_value={}):
                result = kicad_export.export_research_board(candidate(), out_dir=out)
                self.assertEqual(result['status'], 'BLOCKED')
                self.assertFalse(out.exists())
            out.write_text('keep', encoding='utf-8')
            with patch.object(kicad_export, 'find_kicad_tools', return_value=dict(kicad_cli='cli', kicad_python='python')):
                result = kicad_export.export_research_board(candidate(), out_dir=out)
                self.assertEqual(result['status'], 'FAILED')
                self.assertEqual(out.read_text(encoding='utf-8'), 'keep')


class NativeKiCadWindingTests(unittest.TestCase):
    def test_spps_and_psps_readback_plus_drc_in_same_output_directory(self):
        tools = kicad_export.find_kicad_tools()
        if not tools.get('kicad_cli') or not tools.get('kicad_python'):
            self.skipTest('KiCad CLI and bundled pcbnew required')
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'windings'
            originals = {}
            for sequence, turns, count, position in [('SPPS', 4, 5, 'end'), ('PSPS', 8, 6, 'center')]:
                project = candidate(sequence, turns, count, feed_position=position)
                design = resolve_design(project)
                options = {}
                if sequence == 'PSPS':
                    del project['routing']
                    options['mode'] = 'winding'
                result = kicad_export.export_research_board(project, design['geometry'], out, options)
                self.assertEqual(result['status'], 'VERIFIED_BOARD_CONNECTIVITY', result.get('error'))
                self.assertEqual(result['layout_hash'], design['layout_hash'])
                self.assertEqual(result['hardware'], 'NOT_RELEASED')
                native = result['readback']
                self.assertTrue(all(native['checks'].values()))
                self.assertEqual(native['nets'], ['P', 'S'])
                self.assertEqual(native['board_thickness_nm'], 1160000)
                self.assertEqual(native['plating_target_nm'], 25000)
                self.assertEqual(native['via_count'], len(design['layout']['vias']))
                self.assertEqual(native['port_layers']['S_IN'], ['S1' if sequence == 'SPPS' else 'S2'])
                self.assertEqual(native['port_layers']['S_OUT'], native['port_layers']['S_IN'])
                drc = json.loads(Path(result['files']['drc']).read_text(encoding='utf-8-sig'))
                self.assertEqual((drc['violations'], drc['unconnected_items']), ([], []))
                board = Path(result['kicad_pcb'])
                self.assertNotIn(board, originals)
                originals[board] = result['sha256']['board']
            for board, digest in originals.items():
                self.assertEqual(hashlib.sha256(board.read_bytes()).hexdigest(), digest)
