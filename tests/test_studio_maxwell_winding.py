"""Offline checks of the routed PCB -> AC Magnetic candidate boundary."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from planarmag.studio import maxwell_design as md
from planarmag.studio import maxwell_winding as mw
from planarmag.studio.design_state import resolve_design


DEMO = Path(__file__).resolve().parents[1] / 'projects/V1-STUDIO-DEMO/project.json'


def candidate(sequence='SPPS', turns=4, primary_count=6, drill=.0003):
    source = json.loads(DEMO.read_text(encoding='utf-8'))
    source.update(routing='winding_board', frequency_hz=400000,
                  geometry={'edge_clearance_m': .00055, 'post_clearance_m': .00055})
    source['core'].update(ae_m2=83.2e-6, aw_m2=64e-6, le_m=.0592, ve_m3=4.9152e-6)
    source['winding'].update(layer_sequence=sequence, primary_turns=turns, secondary_turns=turns // 4,
                             mean_turn_length_m=.044, foil_thickness_m=.00014, copper_temperature_c=80.)
    source['vias'].update(count=24, primary_count=primary_count, finished_diameter_m=drill, feed_width_m=.0015)
    return resolve_design(source)


class RoutedMaxwell(unittest.TestCase):
    def setUp(self):
        self.launch = self.enterContext(patch.object(mw, '_launch', side_effect=AssertionError('unexpected worker')))
        self.enterContext(patch.object(mw.subprocess, 'Popen', side_effect=AssertionError('unexpected process')))
        self.enterContext(patch.object(md, '_probe_processes', return_value={'probe_available': True, 'running': []}))
        self.enterContext(patch.object(md, '_probe_memory', return_value={'available_gib': 24, 'total_gib': 32}))
        self.enterContext(patch.object(md, '_probe_disk', return_value={'path': 'test', 'free_gib': 50}))
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_existing_spec_api_propagates_turns_current_temperature_and_routes(self):
        hashes = set()
        for sequence, turns, n, d in [('SPPS', 4, 5, .0002), ('PSPS', 8, 6, .0003)]:
            with self.subTest(sequence=sequence, turns=turns):
                design = candidate(sequence, turns, n, d)
                project = copy.deepcopy(design['project'])
                specs = md.maxwell_stage_specs(project)['by_stage']
                self.assertEqual(design['project'], project)
                for key in ('B', 'C'):
                    spec = specs[key]
                    self.assertEqual(spec['status'], 'PLANNED', spec['missing_inputs'])
                    geometry = spec['geometry']
                    self.assertEqual(geometry['geometry_hash'], design['geometry_hash'])
                    self.assertEqual(geometry['layout_hash'], design['layout_hash'])
                    self.assertEqual(geometry['terminal_cuts'], [])
                    self.assertEqual(geometry['dimensions']['via_bore_m'], d)
                    self.assertEqual(geometry['dimensions']['via_plating_m'], .000025)
                    self.assertAlmostEqual(geometry['dimensions']['stack_height_m'], .00116)
                    self.assertEqual(geometry['dimensions']['layer_sequence'], sequence)
                    self.assertEqual(len(geometry['via_groups']['C4']), n)
                    self.assertEqual(len(geometry['via_groups']['S_IN']), 12)
                    self.assertEqual(len(geometry['via_groups']['S_OUT']), 12)
                    self.assertEqual(spec['terminals'], design['layout']['ports'])
                    self.assertAlmostEqual(spec['materials']['copper']['sigma_s_m'], 58e6 / (1 + .00393 * 60))
                    for row, layer in zip(geometry['layer_stack'], design['layers'], strict=True):
                        self.assertEqual(row['name'], layer['name'])
                        self.assertEqual(row['turns'], turns // (2 if row['side'] == 'P' else 4))
                        self.assertAlmostEqual(row['length_m'], layer['length_m'])
                        self.assertAlmostEqual(row['width_m'], layer['width_m'])
                        self.assertAlmostEqual(row['z_center_m'], layer['z_m'])
                    self.assertEqual(spec['parameters']['values']['layer_currents_signed_rms_a'],
                                     dict(P1=2.17, P2=2.17, S1=-4.1665, S2=-4.1665))
                    excitations = [row for row in spec['excitations'] if row.get('port')]
                    self.assertEqual([e['phase_deg'] for e in excitations], [0, 180])
                    for exc, rms in zip(excitations, (2.17, 8.333), strict=True):
                        self.assertEqual(exc['frequency_hz'], 400000)
                        self.assertAlmostEqual(exc['amplitude_peak_a'], rms * math.sqrt(2))
                        self.assertEqual(exc['return_terminal'], exc['port'][-1] + '_OUT')
                    hashes.add(geometry['layout_hash'])
        self.assertEqual(len(hashes), 2)

    def test_csg_drills_core_and_fixture_match_routed_board(self):
        design = candidate()
        result = mw.prepare_maxwell(design, self.out, stage='C', mesh='fine')
        self.assertEqual(result['status'], 'PLANNED', result['blocking_reasons'])
        self.assertEqual(result['physical_validation'], 'UNVERIFIED')
        self.assertEqual(result['hardware'], 'NOT_RELEASED')
        for key, digest in result['sha256'].items():
            self.assertEqual(hashlib.sha256(Path(result['files'][key]).read_bytes()).hexdigest(), digest)
        objects = {name: json.loads(Path(file).read_text(encoding='utf-8')) for name, file in result['files'].items()}
        self.assertEqual(result, objects['receipt'])
        self.assertEqual(objects['plan']['layout'], design['layout'])
        for key in ('B', 'C'):
            stage = objects['plan']['stages'][key]
            solids = objects['solids_' + key]
            self.assertEqual(stage['solid_hash'], md.canonical_sha256(solids))
            self.assertEqual(objects['preflight'][key]['stage_spec_sha256'], stage['spec_hash'])
            self.assertEqual(len(solids['sheets']), 3)
            self.assertEqual(len(solids['linear_core']), 0 if key == 'B' else 6)
            self.assertEqual(len(solids['drills']['P']), 18)
            self.assertEqual(len(solids['drills']['S']), 24)
            for via, cut in zip(design['layout']['vias'], solids['dielectric_cuts'][3:], strict=True):
                self.assertEqual([via['x_m'], via['y_m']], cut['center_m'])
                self.assertAlmostEqual(cut['radius_m'], via['drill_m'] / 2 + via['plating_m'])
                self.assertAlmostEqual(cut['height_m'], design['project']['vias']['length_m'])
            self.assertEqual(set(solids['face_centers_m']), {'P_IN', 'P_OUT', 'S_IN', 'S_OUT'})
            for port in design['layout']['ports']:
                x, y, z = solids['face_centers_m'][port['name']]
                self.assertAlmostEqual(x, port['x_m'])
                self.assertLess(y, design['layout']['board']['bbox_m']['y_min_m'])
                self.assertTrue(.00116 / 2 < z * port['normal'][2] < .0015)
        core = objects['plan']['stages']['C']['geometry']['core']
        self.assertAlmostEqual(core['centre_post_area_m2'], 83.2e-6)
        self.assertAlmostEqual(core['total_height_m'], .007)
        self.assertAlmostEqual(core['window_half_height_m'], .0015)
        post_top, post_base = objects['solids_C']['linear_core'][-2:]
        self.assertAlmostEqual(post_top['origin_m'][2] - sum((post_base['origin_m'][2], post_base['size_m'][2])), .0002)

    def test_routing_error_never_uses_reference_and_other_stages_survive(self):
        project = candidate()['project']
        project['vias']['count'] = 23
        project['maxwell_design'] = {'winding_projection': {'layout_hash': 'stale'}}
        specs = md.maxwell_stage_specs(project)['by_stage']
        self.assertEqual(specs['A']['status'], 'PLANNED')
        for key in ('B', 'C'):
            self.assertEqual(specs[key]['status'], 'BLOCKED')
            self.assertIsNone(specs[key]['geometry']['layout_hash'])
            self.assertIn('PCB routing:', str(specs[key]['missing_inputs']))
            self.assertFalse(md.preflight_maxwell_design(key, project)['ready'])
        self.assertEqual(md.build_pyaedt_case_spec('C', project, self.out)['written_files'], [])
        failed = mw.prepare_maxwell(None, self.out, project=project)
        self.assertEqual(failed['status'], 'BLOCKED')
        self.assertFalse(failed['prepared'])
        self.assertIn('project', failed['sha256'])

    def test_bad_core_does_not_remove_stage_b(self):
        project = candidate()['project']
        project['maxwell_design'] = {'inputs': {'C': {'core_geometry': {'gap_m': .001}}}}
        design = resolve_design(project)
        receipt = mw.prepare_maxwell(design, self.out, stage='C', execute=True)
        self.assertEqual(receipt['status'], 'BLOCKED')
        self.assertIn('C.core_geometry', str(receipt['blocking_reasons']))
        self.assertIn('solids_B', receipt['files'])
        self.assertNotIn('solids_C', receipt['files'])
        self.assertEqual(receipt['stages']['B']['status'], 'READY')

    def test_stale_design_fails_before_worker(self):
        for field in ('project', 'geometry', 'layout', 'layers'):
            with self.subTest(field=field):
                design = candidate()
                if field == 'project':
                    design['project']['vias']['finished_diameter_m'] *= .9
                elif field == 'geometry':
                    design['geometry']['layers'][0]['turns'] += 1
                elif field == 'layout':
                    design['layout']['vias'][0]['x_m'] += .0001
                else:
                    design['layers'][0]['direction'] *= -1
                receipt = mw.prepare_maxwell(design, self.out, execute=True)
                self.assertEqual(receipt['status'], 'BLOCKED')
                self.assertFalse(receipt['ok'])
                self.assertFalse(receipt['prepared'])

    def test_insufficient_resources_block_even_if_geometry_prepared(self):
        with patch.object(md, '_probe_memory', return_value={'available_gib': 7, 'total_gib': 16}), \
             patch.object(md, '_probe_processes', return_value={'probe_available': True, 'running': [
                 {'pid': 12345, 'name': 'ansysedt.exe'}]}), \
             patch.object(md, '_probe_disk', return_value={'free_gib': 12, 'path': 'test'}):
            result = mw.prepare_maxwell(candidate(), self.out, execute=True)
        self.assertTrue(result['prepared'])
        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(result['physical_validation'], 'UNVERIFIED')
        for stage, minimum in [('B', 8.69), ('C', 14.163)]:
            self.assertEqual(result['stages'][stage]['gate_gib'], minimum)
            reasons = result['stages'][stage]['blocking_reasons']
            for reason in ('MEMORY_BELOW_GATE', 'EXISTING_AEDT_PROCESS_RUNNING',
                           'SCRATCH_DISK_BELOW_GATE', 'OUTPUT_DISK_BELOW_GATE'):
                self.assertIn(reason, reasons)
        self.launch.assert_not_called()

    def test_recheck_rejects_changed_inputs(self):
        plan, project = mw._plan(candidate())
        project['frequency_hz'] = project['switching_frequency_hz'] = 150000.
        check = mw._preflight(plan['stages']['B'], project, self.out)
        self.assertFalse(check['ready'])
        self.assertIn('STAGE_CHANGED_AFTER_PLANNING', check['blocking_reasons'])

