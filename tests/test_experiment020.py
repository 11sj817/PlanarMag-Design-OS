"""Offline PM020 fixtures only. No worker, instrument or model is launched."""
from __future__ import annotations

import argparse
import copy
import json
import math
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from planarmag.experiments import campaign
from planarmag.experiments.campaign_spec import Campaign, RimCampaign
from planarmag.experiments.rim_checks import PLANES, mesh_readback, sampled_peaks
from planarmag.experiments.coupon_measurements import geometry_id, pair_measurements
from planarmag.experiments.evidence020 import publish_store
from planarmag.experiments.terminal_checks import convergence, extract_matrix, field, mesh_length_m, read
from planarmag.experiments.terminal_doe import assess, pair_deltas, pareto
from planarmag.experiments.winding_checks import network
from planarmag.experiments.winding_spec import Winding
from tests.test_l4_measurements import RAW_BYTES, make_record


def config():
    return Campaign.model_validate_json(campaign.DEFAULT_CONFIG.read_bytes()).model_dump()


class Inputs(unittest.TestCase):
    def test_planner(self):
        parser = argparse.ArgumentParser()
        campaign.add_options(parser)
        args = parser.parse_args([])
        stream = StringIO()
        with redirect_stdout(stream), patch.object(campaign, 'run_job') as launch:
            self.assertEqual(args.func(args), 0)
        launch.assert_not_called()
        plan = json.loads(stream.getvalue())
        self.assertEqual(plan['state'], 'PLANNED')
        self.assertEqual(len(set(plan['cases'])), 35)
        self.assertEqual(plan['input_sha256'], campaign.fingerprint(config()))
        self.assertIn('landed.transverse.400000.fine', plan['cases'])
        with self.assertRaisesRegex(ValueError, 'unknown case'):
            campaign.main(parser.parse_args(['--case', 'mistyped']))

    def test_bad_units_coordinates_and_constraints(self):
        spec = config()
        for path, replacement in [
            (('units',), 'mm'), (('current_peak_a',), float('nan')),
            (('frequencies_hz',), [100, 100]), (('ports',), spec['ports'][::-1]),
            (('mesh_m', 'fine'), spec['mesh_m']['coarse']), (('output',), '../sample'),
            (('layouts', 'axial'), spec['layouts']['transverse'][::-1]),
            (('layouts', 'axial'), [[0.006, 0.0], [0.0061, 0.0]]),
            (('geometry', 'drill_m'), 0.30), (('geometry', 'antipad_m'), 0.00031),
            (('limits', 'power_fraction'), 3),
            (('budget', 'retries'), 15), (('plecs', 'cycles'), 9),
        ]:
            with self.subTest(path=path):
                raw = copy.deepcopy(spec)
                parent = raw if len(path) == 1 else raw[path[0]]
                parent[path[-1]] = replacement
                with self.assertRaises(ValueError):
                    Campaign.model_validate(raw)

    def test_winding_ports_and_polarity(self):
        model = Winding.model_validate_json(campaign.DEFAULT_CONFIG.with_name('winding.json').read_bytes())
        self.assertEqual(model.currents, [1 - 0.25j, -2])
        self.assertEqual(tuple(model.layer_z_m), ('S1', 'P1', 'P2', 'S2'))
        with self.assertRaises(ValueError):
            Winding.model_validate({**model.model_dump(), 'ports': ['I_S', 'I_P']})
        freq = 100000
        inductance = np.array([[1.1, 0.5], [0.5, 0.25]]) * 1e-6
        z = np.diag([0.01, 0.004]) + 2j * math.pi * freq * inductance
        record = network(z, freq, model.currents)
        self.assertAlmostEqual(record['lm_2m_h'] * 1e6, 1)
        self.assertAlmostEqual(record['lsc_ideal_h'] * 1e9, 100)
        self.assertAlmostEqual(record['matrix_power_w'], 0.01 * 1.0625 + 0.004 * 4)
        z[0, 1] *= -1
        z[1, 0] *= -1
        with self.assertRaisesRegex(ValueError, 'polarity'):
            network(z, freq, model.currents)

    def test_phase_and_frequency(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            for angle, value in [(0, 3), (90, 4)]:
                (path / f'in_{angle}.fld').write_text(
                    f'Grid mm\nX, Y, Z, AtPhase(J, {math.radians(angle)})\n0 0 0 {value}\n0 1 0 {value}\n')
            _, current = field(path, 'in', 2)
            np.testing.assert_array_equal(current, [3 - 4j, 3 - 4j])
            (path / 'in_90.fld').write_bytes((path / 'in_0.fld').read_bytes())
            with self.assertRaisesRegex(ValueError, 'phase mismatch'):
                field(path, 'in', 2)
            matrix = path / 'Z.txt'
            data = 'Resistance Unit: ohm\n100000Hz\nRe(Z), Im(Z)\nI_in\nI_in 0.002,0.004\n'
            matrix.write_text(data)
            self.assertEqual(extract_matrix(matrix, 100000), 0.002 + 0.004j)
            with self.assertRaisesRegex(ValueError, 'frequency'):
                extract_matrix(matrix, 400000)
            matrix.write_text(data.replace('ohm', 'mohm'))
            with self.assertRaisesRegex(ValueError, 'units'):
                extract_matrix(matrix, 100000)

    def test_assignment_and_adaptive_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'project.aedt'
            path.write_bytes(b"\tMaxLength='0.15mm'\r\n")
            self.assertAlmostEqual(mesh_length_m(path), 0.00015)
            path.write_bytes(path.read_bytes() * 2)
            with self.assertRaisesRegex(ValueError, 'ambiguous'):
                mesh_length_m(path)
            conv = path.with_suffix('.conv')
            history = 'Current : (0.03, -0.75)\n 1| 1400 | 10\n 2| 1800 | 8\n'
            conv.write_text(history)
            self.assertEqual(convergence(conv), (0.75, 1800, 2))
            for changed in [history.replace('2|', '3|'), history.replace(', -0.75', '')]:
                conv.write_text(changed)
                with self.assertRaises(ValueError):
                    convergence(conv)


class Dispatcher(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.output = self.base / 'results'
        self.scratch = self.base / 'scratch'
        self.spec = config()
        self.label, self.case = next(campaign.cases(self.spec, 'bare'))
        self.key = campaign.fingerprint(campaign.identity(self.spec, self.case, None))
        self.args = (self.spec, self.case, self.label, self.output, self.scratch, None)
        self.enterContext(redirect_stdout(StringIO()))
        self.launch = self.enterContext(patch.object(campaign.subprocess, 'Popen'))
        self.proc = self.launch.return_value
        self.proc.pid = 7253
        self.proc.wait.return_value = 0

    def test_cached_launch_invalidates_on_mutation(self):
        first = campaign.run_job(*self.args)
        self.assertEqual(campaign.run_job(*self.args), first)
        self.launch.assert_called_once()
        self.assertTrue(campaign.cached(first, self.key))
        self.assertEqual(campaign.analyze(self.output, self.label, first)['state'], 'BLOCKED')
        (first / 'run.log').write_text('changed')
        self.assertFalse(campaign.cached(first, self.key))
        second = campaign.run_job(*self.args)
        self.assertNotEqual(first, second)
        self.assertEqual(campaign.matching_attempts(self.output, self.label, self.key), [second])
        self.assertEqual((first / 'run.log').read_text(), 'changed')

    def test_deadline(self):
        self.assertIsNone(campaign.run_job(*self.args, deadline=0))
        self.launch.assert_not_called()

    def test_broken_marker_isolated_from_other_backends(self):
        orphan = self.output / 'runs/plecs/abc/123/pending.json'
        orphan.parent.mkdir(parents=True)
        orphan.write_text('{')
        campaign.recover_attempts(self.output, self.scratch)
        self.assertTrue(orphan.exists())
        self.assertIsNotNone(campaign.run_job(*self.args))
        self.launch.assert_called_once()
        first = (self.output / 'events.jsonl').read_text(encoding='utf8').splitlines()[0]
        self.assertEqual(json.loads(first)['state'], 'BLOCKED')

    def test_timeout_prevents_overlap_and_recovers_finished_worker(self):
        self.proc.wait.side_effect = subprocess.TimeoutExpired(['worker'], 600)
        self.assertIsNone(campaign.run_job(*self.args))
        marker = next((self.output / 'runs').glob('*/*/*/pending.json'))
        stage = Path(read(marker)['stage'])
        self.assertIsNone(campaign.run_job(*self.args))
        self.launch.assert_called_once()
        self.proc.kill.assert_not_called()
        self.proc.terminate.assert_not_called()
        exit_record = {'pid': self.proc.pid, 'key': self.key, 'code': 0, 'elapsed_s': 601}
        with patch.object(campaign, '_worker_active', return_value=False):
            campaign.save(stage / 'exit.json', {**exit_record, 'key': 'someone-else'})
            campaign.recover_attempts(self.output, self.scratch)
            self.assertTrue(marker.exists())
            campaign.save(stage / 'exit.json', exit_record)
            with patch.object(campaign, '_worker_active', return_value=True):
                campaign.recover_attempts(self.output, self.scratch)
                self.assertTrue(marker.exists())
            (stage / 'native.lock').touch()
            campaign.recover_attempts(self.output, self.scratch)
            self.assertTrue(marker.exists())
            (stage / 'native.lock').unlink()
            campaign.recover_attempts(self.output, self.scratch)
        self.assertFalse(marker.exists())
        self.assertEqual(campaign.run_job(*self.args), marker.parent)
        self.launch.assert_called_once()

    def test_targeted_retry_only_after_resource_changes(self):
        def transient(*args, stdout, **kwargs):
            stdout.write(b'BlockingIOError: existing AEDT session')
            return self.proc

        self.launch.side_effect = transient
        self.proc.wait.return_value = 1
        with patch.object(campaign.subprocess, 'check_output', return_value=b''):
            self.assertIsNone(campaign.run_job(*self.args))
        self.assertEqual(self.launch.call_count, 2)
        self.assertEqual(len(list((self.output / 'runs').glob('*/*/*/receipt.json'))), 2)
        with patch.object(campaign.subprocess, 'check_output', return_value=b'ansysedt.exe'):
            self.assertIsNone(campaign.run_job(*self.args))
        self.assertEqual(self.launch.call_count, 3)

    def test_permanent_failure_keeps_receipt(self):
        self.proc.wait.return_value = 2
        self.assertIsNone(campaign.run_job(*self.args))
        self.launch.assert_called_once()
        receipt = next(self.output.glob('runs/*/*/*/receipt.json'))
        self.assertEqual(read(receipt)['returncode'], 2)
        self.assertFalse(campaign.cached(receipt.parent, self.key))
        events = (self.output / 'events.jsonl').read_text().splitlines()
        self.assertEqual([json.loads(line)['state'] for line in events], ['PLANNED', 'RUNNING', 'FAILED'])


def observations(layout='axial', hz=100000):
    return [dict(attempt=f'fixture-{layout}-{hz}-{i}', failed=[], state='SOLVED',
                 case=dict(layout=layout, hz=hz, mesh=mesh, landed=False),
                 tetrahedra=120 if mesh == 'fine' else 100,
                 drive_rms_a=1 / math.sqrt(2) if hz else 1, R_ohm=0.002,
                 loss_w=0.001 if hz else 0.002, L_H=1e-9 if hz else None,
                 sharing=1.1, unbalance=0.1, surface_grid_j_rms_max_a_m2=2e7,
                 b_rms_grid_max_t=1e-3 if hz else None, j_p99_a_m2=1e7,
                 source='test-only') for i, mesh in enumerate(['coarse', 'coarse', 'fine'])]


class RimStudy(unittest.TestCase):
    def setUp(self):
        self.spec = RimCampaign.model_validate_json(campaign.DEFAULT_CONFIG.with_name('band400.json').read_bytes()).model_dump()
        self.case = next(campaign.cases(self.spec, 'all'))[1]

    def test_timeout_scoped_to_the_owned_project_and_active_solve(self):
        from planarmag.experiments.owned_aedt import request_stop, stop_if_owned

        stage = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        job = campaign.identity(self.spec, self.case, None)
        campaign.save(stage / 'job.json', job)
        campaign.save(stage / 'readback.json', {})
        self.assertEqual(request_stop(stage, campaign.fingerprint(job)), 'budget not expired')
        self.assertEqual(request_stop(stage, 'different'), 'missing ownership evidence')
        desktop = Mock()
        desktop.GetProcessID.return_value = 12567
        desktop.GetProjectList.return_value = ['Coupon']
        project = desktop.GetActiveProject.return_value
        project.GetName.return_value = 'Coupon'
        project.GetPath.return_value = str(stage)
        desktop.AreThereSimulationsRunning.return_value = True
        desktop.StopSimulations.return_value = 'stopped'
        self.assertEqual(stop_if_owned(desktop, stage, 12567), 'no active solve')
        (stage/'Coupon.aedt.lock').touch()
        self.assertEqual(stop_if_owned(desktop, stage, 999), 'unmatched session')
        self.assertEqual(stop_if_owned(desktop, stage.parent, 12567), 'unmatched project')
        desktop.GetProjectList.return_value = ['Coupon','another']
        self.assertEqual(stop_if_owned(desktop, stage, 12567), 'unmatched session')
        desktop.GetProjectList.return_value = ['Coupon']
        desktop.StopSimulations.assert_not_called()
        self.assertEqual(stop_if_owned(desktop, stage, 12567), 'stopped')
        (stage/'solve.json').touch()
        self.assertEqual(stop_if_owned(desktop, stage, 12567), 'no active solve')
        desktop.StopSimulations.assert_called_once_with(False)

    def test_scoped_planner_and_input_identity(self):
        self.assertEqual(len(list(campaign.cases(self.spec, 'all'))), 4)
        with self.assertRaises(ValueError):
            list(campaign.cases(self.spec, 'bare'))
        job = campaign.identity(self.spec, self.case, None)
        for name in ['terminal.py', 'conduction.py', 'rim.py', 'transition_bands.py']:
            self.assertIn(name, job['inputs'])
        for key, bad in [('band_width_m', 8e-5), ('offset_m', 3.5e-5), ('pitch_m', 0.25),
                         ('corner', 'filleted'), ('sampling_fraction', 0.06)]:
            altered = copy.deepcopy(self.spec)
            altered['rim'][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                RimCampaign.model_validate(altered)
        with self.assertRaises(ValueError):
            RimCampaign.model_validate({**self.spec, 'frequencies_hz': [0]})
        with self.assertRaises(ValueError):
            Campaign.model_validate({k: v for k, v in self.spec.items() if k != 'rim'})

    def test_fixed_sections_vector_rms_and_pitch(self):
        spec = self.spec
        spec['rim']['pitch_m'] = 12.5e-6
        axis = np.arange(-20, 21) * spec['rim']['pitch_m']
        xs, ys = np.meshgrid(axis, axis, indexing='ij')
        centers = spec['layouts'][self.case['layout']]
        heights = {'mid': .0015825, 'upper': .001570, 'lower': .000030}

        def sample(folder, label, count):
            i, plane = label.split('_')
            x, y = centers[int(i[-1])]
            self.assertEqual(count, xs.size)
            coords = np.column_stack([x + xs.ravel(), y + ys.ravel(), np.full(xs.size, heights[plane])])
            vector = np.tile([3., -4j, 0.], (count, 1))
            vector[42, 2] = 12j
            return coords, vector

        with patch('planarmag.experiments.rim_checks.field', side_effect=sample):
            result = sampled_peaks(None, spec, self.case)
            self.assertEqual(len(result['rim_samples']), 6)
            self.assertAlmostEqual(result['rim_max_a_m2']['upper'], 13 / math.sqrt(2))
            self.assertAlmostEqual(result['rim_sampling_fraction']['lower'], 1 - 5 / 13)
            np.testing.assert_allclose(result['rim_samples'][0]['offset_peaks_a_m2'], np.array([5, 5, 5, 13]) / math.sqrt(2))
            # Uniform background over the window, plus one interior node of additional Jz.
            expected = (25 * (40 * 12.5e-6)**2 + 144 * (12.5e-6)**2) / (2 * spec['material']['sigma_s_m'])
            for sample in result['rim_samples']:
                self.assertAlmostEqual(sample['section_loss_w_m'] / expected, 1.)
                self.assertAlmostEqual(sample['radius_m'], math.sqrt(2) * 19 * 12.5e-6)
            heights['upper'] = heights['mid']
            with self.assertRaisesRegex(ValueError, 'coordinates'):
                sampled_peaks(None, spec, self.case)

    def test_saved_mesh_face_binding(self):
        spec = RimCampaign.model_validate_json(campaign.DEFAULT_CONFIG.with_name('rim400.json').read_bytes()).model_dump()
        faces = [{'via': i, 'side': side, 'area_m2': area, 'id': 10 * (i + 1) + k}
                 for i in (0, 1) for k, (side, area) in enumerate([
                     ('wall', math.pi * .00035 * .00153), ('upper', math.pi * 1.375e-7),
                     ('lower', math.pi * 1.375e-7)])]
        info = {'rim_faces': faces, 'face_ids': [3, 4], 'rim_mesh': {'Faces': [f['id'] for f in faces]}}
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        file = folder / 'mesh.aedt'
        ops = []
        for name, inside, h in [('CopperLength', 'true', '0.2'), ('RimLength', 'false', '0.024')]:
            ops += [f"$begin '{name}'", "Type='LengthBased'", 'Enabled=true', 'RestrictLength=true',
                    'RefineInside=' + inside, 'RestrictElem=' + inside, "NumMaxElem='150000'",
                    f"MaxLength='{h}mm'", 'Faces(10, 11, 12, 20, 21, 22)', f"$end '{name}'"]
        data = '\n'.join(ops)
        file.write_text(data)
        self.assertAlmostEqual(mesh_readback(file, spec, self.case, info), 24e-6)
        for old, new in [('21, 22', '21, 23'), ('0.024mm', '0.024m'), ('Enabled=true', 'Enabled=false')]:
            file.write_text(data.replace(old, new))
            with self.assertRaises(ValueError):
                mesh_readback(file, spec, self.case, info)

    def test_peak_gates_control_ranking_and_factory(self):
        from planarmag.experiments.evidence020 import observations as records
        for failure in ('pass', 'grid', 'upper', 'step', 'repeat', 'missing'):
            with self.subTest(failure=failure):
                rows = observations('axial', 400000) + observations('transverse', 400000)
                for row in rows:
                    row['case']['landed'] = True
                    row['rim_max_a_m2'] = dict.fromkeys(PLANES, 3e7)
                    row['rim_sampling_fraction'] = dict.fromkeys(PLANES, 0.01)
                    row['rim_samples'] = [{'plane': p} for p in PLANES]
                if failure == 'grid':
                    rows[2]['surface_grid_j_rms_max_a_m2'] *= 1.15
                if failure == 'upper':
                    rows[2]['rim_max_a_m2']['upper'] *= 1.15
                if failure == 'step':
                    rows[0]['rim_sampling_fraction']['lower'] = 0.051
                if failure == 'repeat':
                    rows[0]['rim_max_a_m2']['mid'] *= 1.011
                if failure == 'missing':
                    del rows[1]['rim_samples']
                groups = assess(rows, self.spec)
                self.assertEqual(groups[0]['state'], 'VERIFIED')
                passed = failure == 'pass'
                self.assertEqual(groups[0]['peak_state'] == 'VERIFIED', passed)
                self.assertEqual([r['rank'] for r in pareto(groups, self.spec)], [1, 1] if passed else [None, None])
                targets = next(records(self.spec, rows, [], {}, {}))[-1]
                self.assertEqual('J_grid_max' in [t[0] for t in targets], passed)

    def test_failed_terminal_with_local_fields_stays_exportable(self):
        from planarmag.reporting.rim_report import rim_rows

        rows = observations('axial', 400000)
        for row in rows:
            row['case']['landed'] = True
            row.update(mesh_m=self.spec['mesh_m'][row['case']['mesh']], rim_pitch_m=2.5e-6,
                       rim_samples=[dict(xyz_m=[0., 0., 0.], j_a_m2=3e7, double_pitch_j_a_m2=2.9e7,
                                         plane='mid', via=0)])
        rows[0].update(state='FAILED', failed=['power_fraction'])
        groups = assess(rows, self.spec)
        exported = list(rim_rows(rows))
        self.assertEqual(len(exported), 3)
        self.assertTrue(all(s['peak_state'] == 'BLOCKED' for s in exported))
        self.assertTrue(all(s['section_loss_w_m'] is None for s in exported))
        self.assertIsNone(pareto(groups, self.spec)[0]['rank'])

    def test_electrical_pass_does_not_clear_a_failed_peak(self):
        from planarmag.reporting import experiment020 as reporting

        output = Path(self.enterContext(tempfile.TemporaryDirectory()))
        labels = list(dict(campaign.cases(self.spec, 'landed')))
        rows = observations('axial', 400000) + observations('transverse', 400000)
        for r in rows:
            r['case']['landed'] = True
            r['case_id'] = f"landed.{r['case']['layout']}.400000.{r['case']['mesh']}"
            r['source'] = 'test-only/' + r['attempt']
            native = output / r['source']
            native.mkdir(parents=True)
            campaign.save(native / 'receipt.json', {'attempt': r['attempt']})
            r.update(elapsed_s=2., key='fixture', mesh_m=self.spec['mesh_m'][r['case']['mesh']],
                     rim_max_a_m2=dict.fromkeys(PLANES, 2e7),
                     rim_sampling_fraction=dict.fromkeys(PLANES, .01), rim_samples=[])
        rows[2]['rim_max_a_m2']['lower'] = 2.5e7
        gathered = (rows, [], [], dict.fromkeys(labels, 'PLANNED'), [])
        with (patch.object(reporting, 'gather', return_value=gathered),
              patch.object(reporting, 'readbacks', return_value={}), patch.object(reporting, 'plot_fields', return_value=[]),
              patch('planarmag.reporting.rim_report.plot_rims', return_value=[]),
              patch('planarmag.reporting.rim_report.plot_check_deltas', return_value=[]), redirect_stdout(StringIO())):
            self.assertFalse(reporting.report(output, self.spec, None, labels))
        report = output / 'report'
        summary = read(report / 'summary.json')
        self.assertEqual(summary['counts'], {'VERIFIED': 4})
        self.assertEqual(summary['combined_states']['landed.axial.400000.fine'], 'FAILED')
        self.assertEqual(summary['combined_states']['landed.transverse.400000.fine'], 'VERIFIED')
        for entry in reporting.native_index(output, rows):
            self.assertEqual(entry['state_scope'], 'electrical')
            self.assertEqual(entry['state'], 'VERIFIED')
            self.assertEqual(entry['peak_state'], summary['peak_states'][entry['case_id']])
            self.assertEqual(entry['combined_state'], summary['combined_states'][entry['case_id']])
        self.assertTrue(all(item['rank'] is None for item in summary['pareto']))
        self.assertEqual(len(read(report / 'failures.json')), 3)
        with closing(sqlite3.connect((report/'factory.sqlite').as_uri()+'?mode=ro', uri=True)) as db:
            ids = {r[0] for r in db.execute("SELECT run_id FROM samples WHERE target_name LIKE 'J_rim_%'")}
            self.assertEqual(ids, {r['attempt'] for r in rows[3:]})


class Acceptance(unittest.TestCase):
    def test_incomplete_duplicate_and_failed_physics(self):
        spec = config()
        missing = assess(observations()[1:], spec)[0]
        self.assertEqual(missing['state'], 'SOLVED')
        self.assertIn('independent_coarse_repeat', missing['missing'])
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            assess(observations() + observations(), spec)
        for failure in ('incomplete', 'current', 'repeat', 'mesh', 'not_refined'):
            with self.subTest(failure=failure):
                rows = observations()
                if failure == 'incomplete':
                    rows[0].update(state='BLOCKED', failed=['partial extraction'])
                if failure == 'current':
                    rows[0].update(state='FAILED', failed=['via_sum_fraction'])
                if failure == 'repeat':
                    rows[0]['R_ohm'] *= 1.02
                if failure == 'mesh':
                    rows[-1]['R_ohm'] *= 1.07
                if failure == 'not_refined':
                    rows[-1]['tetrahedra'] = 99
                result = assess(rows, spec)
                self.assertEqual(result[0]['state'], 'SOLVED' if failure == 'incomplete' else 'FAILED')
                self.assertFalse(pareto(result, spec)[0]['feasible'])

    def test_dc_and_low_frequency_anchor(self):
        rows = observations(hz=0) + observations(hz=100)
        for row in rows[3:]:
            row['R_ohm'] *= 1.06
        groups = assess(rows, config())
        self.assertEqual([g['state'] for g in groups], ['FAILED', 'FAILED'])
        self.assertIn('fine_dc_anchor_fraction', groups[0]['failed'])

    def test_doe_same_function_and_unconverged_peak(self):
        spec = config()
        rows = observations() + observations('transverse')
        for row in rows[3:]:
            row['loss_w'] *= 2
        groups = assess(rows, spec)
        self.assertEqual(pair_deltas(groups)[0]['state'], 'VERIFIED')
        self.assertEqual([r['rank'] for r in pareto(groups, spec)], [1, 2])
        groups[1]['unbalance'] = 0.01
        self.assertEqual([r['rank'] for r in pareto(groups, spec)], [1, 1])
        groups[1]['checks']['j_max_mesh_fraction'] = 0.29
        self.assertEqual([r['rank'] for r in pareto(groups, spec)], [None, None])
        groups[1]['variant'] = 'landed'
        self.assertEqual(pair_deltas(groups), [])

    def test_factory_reopen_and_failure_history(self):
        spec = config()
        rows = observations()
        rows[0].update(state='FAILED', failed=['power_fraction'])
        groups = assess(rows, spec)
        empty = pair_measurements(None, groups, spec)
        history = [{'case': 'example', 'state': 'BLOCKED'}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'factory.sqlite'
            publish_store(path, spec, rows, [], empty, {}, history, pareto(groups, spec))
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM acceptance').fetchone()[0], 3)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM samples').fetchone()[0], 0)
                self.assertEqual(db.execute('SELECT state FROM run_history').fetchone()[0], 'BLOCKED')
                self.assertEqual(db.execute('SELECT COUNT(*) FROM measurements').fetchone()[0], 0)

    def test_plecs_report_keeps_figure_in_all_evidence_stores(self):
        from planarmag.reporting import experiment020 as reporting

        spec = config()
        case = {'backend': 'plecs'}
        job = {'case': case, 'spec': spec}
        window = dict(case_id='plecs', attempt='fixture', source='runs/fixture', case=case, key=campaign.fingerprint(job),
                      state='VERIFIED', elapsed_s=1., samples=2, pin_w=48., pout_w=45.)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            native = output / window['source']
            native.mkdir(parents=True)
            campaign.save(native / 'job.json', job)
            campaign.save(native / 'receipt.json', {})
            analysis = output / 'analysis/fixture'
            analysis.mkdir(parents=True)
            (analysis / 'cycles.csv').write_text(
                'Iin_A,Vload_V,Iload_A\n1,5,9\n1,5,9\n', encoding='utf8')
            gathered = ([], [window], [], {'plecs': 'PLANNED'}, [])
            with (patch.object(reporting, 'gather', return_value=gathered),
                  patch.object(reporting, 'plot_window', return_value='plecs_fixture.png'),
                  patch.object(reporting, 'foil_matrix', return_value=[]),
                  patch.object(reporting, 'legacy_data', return_value={}),
                  patch('planarmag.reporting.experiment_notes.write_notes'),
                  redirect_stdout(StringIO())):
                self.assertTrue(reporting.report(output, spec, output, ['plecs']))
            recorded = read(analysis / 'result.json')
            self.assertEqual(recorded.get('figure'), 'plecs_fixture.png')
            self.assertEqual(read(output / 'report/summary.json')['windows'], [recorded])
            for path, table in [('experiments.sqlite', 'runs_v020'), ('report/factory.sqlite', 'acceptance')]:
                with closing(sqlite3.connect((output / path).as_uri() + '?mode=ro', uri=True)) as db:
                    evidence = db.execute(f'SELECT evidence FROM {table}').fetchone()[0]
                    self.assertEqual(json.loads(evidence), recorded)

    def test_temporary_l4_intake_and_mismatch(self):
        spec = config()
        groups = assess(observations(), spec)
        item = make_record('r_ac', sample_id='PM020-axial-001', coupon_class='C_via')
        item['temperature_k'] = 293.15
        item['coupon'].update(geometry_id=geometry_id(spec, 'axial'), material_id=spec['versions']['material'],
                              geometry_version=spec['versions']['geometry'], material_version=spec['versions']['material'])
        test = item['conditions']
        test.update(sop_id='PM020-K4-v1', fixture='S1-S2', repetitions=3)
        test['calibration']['load'] = True
        test['excitation'].update(level=1, convention='peak', unit='A_peak')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'intake.json'
            (root / 'raw').mkdir()
            (root / 'raw' / 'foil_dc.csv').write_bytes(RAW_BYTES)
            campaign.save(path, item)
            matched = pair_measurements(path, groups, spec)
            self.assertEqual(matched['matched_count'], 1)
            self.assertTrue(matched['comparisons'])
            item['temperature_k'] += 1
            campaign.save(path, item)
            self.assertEqual(pair_measurements(path, groups, spec)['matched_count'], 0)
            item['data_class'] = 'SYNTHETIC_EXAMPLE_NOT_MEASUREMENT'
            campaign.save(path, item)
            with self.assertRaises(ValueError):
                pair_measurements(path, groups, spec)


if __name__ == '__main__':
    unittest.main()
