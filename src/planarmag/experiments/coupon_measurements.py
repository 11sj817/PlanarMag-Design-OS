"""Pair approved low-energy records with verified simulations of this coupon only."""
from __future__ import annotations

import math
import re
from datetime import date

from planarmag.experiments.campaign import digest, fingerprint
from planarmag.experiments.l4_measurements import (
    ModelReference, compare_l4_to_reference, load_l4_records, require_formal_acceptance,
)


def geometry_id(spec, layout):
    key = fingerprint({'geometry':spec['geometry'],'centres':spec['layouts'][layout],
                       'ports':spec['ports'],'variant':'bare'})
    return 'PM020-'+layout+'-'+key[:16]


def compatible(record, group, spec):
    coupon, test = record.coupon, record.conditions
    level, cal = test.excitation, test.calibration
    layout, hz = group['layout'],group['hz']
    if (group['state']!='VERIFIED' or group['variant']!='bare'
            or coupon.coupon_class!='C_via' or coupon.geometry_basis!='as_built'
            or coupon.geometry_id!=geometry_id(spec,layout)
            or coupon.geometry_version!=spec['versions']['geometry']
            or coupon.material_version!=spec['versions']['material']
            or coupon.material_id!=spec['versions']['material']
            or not re.fullmatch('PM020-'+re.escape(layout)+r'-[0-9]{3}', record.sample_id)):
        return False
    if (test.frequency_hz!=hz or record.target_quantity!=('r_ac' if hz else 'r_dc')
            or level.kind!='current' or level.reversed != (hz==0) or test.sop_id!='PM020-K4-v1'
            or test.fixture!='S1-S2' or (test.repetitions or 0)<3):
        return False
    if (cal is None or not (cal.reference_check or '').strip() or (hz and not (cal.open and cal.short and cal.load))
            or record.uncertainty.standard_k1_si<=0 or record.uncertainty.coverage_factor!=2
            or date.fromisoformat(record.measured_at[:10])>date.fromisoformat(record.instrument.cal_due_utc)):
        return False
    excitation = level.level/math.sqrt(2) if level.convention=='peak' else level.level
    return (math.isclose(excitation,group['drive_rms_a'],rel_tol=1e-6)
            and math.isclose(record.temperature_k,273.15+spec['material']['temperature_c'],abs_tol=1e-6))


def pair_measurements(file,groups,spec):
    plan = {'schema_version':'0.2.0','hardware':'NOT_RELEASED','sop_id':'PM020-K4-v1',
            'simulation_reference':'bare. S1 to S2 only. Exclude leads. Confirm as-built dimensions separately.',
            'samples':{f'PM020-{name}-001':geometry_id(spec,name) for name in spec['layouts']},
            'geometry_m':spec['geometry'],'layout_centers_m':spec['layouts'],'versions':spec['versions'],
            'temperature_k':273.15+spec['material']['temperature_c'],'frequencies_hz':spec['frequencies_hz'],
            'dc_a':spec['current_peak_a'],'ac_rms_a':spec['current_peak_a']/math.sqrt(2),
            'real_count':0,'matched_count':0,'unmatched':[],'records':[], 'comparisons':None}
    if file is None:
        return plan
    batch = load_l4_records(file,archive_root=file.resolve().parent,require_raw_files_present=True,strict=True)
    require_formal_acceptance(batch)
    references = []
    plan['input_sha256'] = digest(file)
    for record in batch.formally_accepted_records:
        plan['records'].append(record.model_dump(mode='json'))
        matches = [g for g in groups if compatible(record,g,spec)]
        if len(matches)!=1:
            plan['unmatched'].append({'id':record.measurement_id,
                                      'reason':'no unique verified condition matching specimen, calibration, T, f and I'})
            continue
        group = matches[0]
        references.append(ModelReference(record.measurement_id,group['R_ohm'],model_id=record.coupon.geometry_id,
            source=','.join(group['descriptive_attempts']),model_version=spec['model_version'],
            target_quantity=record.target_quantity,unit='ohm'))
    plan['real_count'] = len(plan['records'])
    plan['matched_count'] = len(references)
    if references:
        plan['comparisons'] = compare_l4_to_reference(batch,references)
    return plan
