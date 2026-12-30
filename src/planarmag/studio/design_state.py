"""Single source of winding parameters for Studio design, screening and native jobs."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any

SCHEMA = 'PM-V1-R2'


def fingerprint(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def positive(value, field, *, integer=False):
    if (type(value) not in (float, int) or not math.isfinite(value) or value <= 0
            or (integer and not float(value).is_integer())):
        raise ValueError(f'{field} must be a positive ' + ('integer' if integer else 'finite number'))
    return int(value) if integer else float(value)


def resolve_winding(source):
    """Derive layer labels, MMF signs and turns from port data without reusing stale caches."""
    w = copy.deepcopy(source)
    previous = w.get('resolved_inputs', {})
    if previous.get('sequence') and w.get('layer_sequence') != w.get('sequence') and (
            previous['sequence'] not in (w.get('sequence'), w.get('layer_sequence'))):
        raise ValueError('Conflicting layer sequence edits')
    sequence = w.get('layer_sequence', w.get('sequence'))
    if previous.get('sequence') == sequence and 'sequence' in w:
        sequence = w['sequence']
    if not isinstance(sequence, str) or set(sequence.upper()) != {'P', 'S'}:
        raise ValueError('Expected a P/S layer sequence')
    sequence = sequence.upper()
    if w.get('center_tap'):
        raise ValueError('A center tap requires explicit branch mapping. Use wave_feedback for 9:4:4.')
    w.update(sequence=sequence, layer_sequence=sequence, layers=len(sequence), layer_count=len(sequence))
    windings = w.setdefault('windings', {})
    currents, directions, dots = {}, {}, {}
    inputs = {'sequence': sequence}
    for side, label, default, sign in [('P', 'primary', 'series', 1), ('S', 'secondary', 'parallel', -1)]:
        spec = windings.setdefault(side, {})
        connection = w.get(label + '_series_parallel', spec.get('connection', default))
        if connection not in ('series', 'parallel'):
            raise ValueError(f'{side} unsupported connection {connection}')
        count = sequence.count(side)
        branches = count if connection == 'parallel' else 1
        key = label + '_turns'
        total = w.get(key, w.get(key + '_total'))
        old = previous.get(key, spec.get('expected_turns'))
        if key + '_total' in w and total != w[key + '_total'] and old not in (total, w[key + '_total']):
            raise ValueError(f'Conflicting edits to {key}')
        if total == old and key + '_total' in w:
            total = w[key + '_total']
        total = positive(total, key, integer=True)
        if total * branches % count:
            raise ValueError(f'{key}={total} cannot be split evenly over {count} {connection} layers')
        per_layer = total * branches // count
        inputs[key] = total
        w[key] = w[key + '_total'] = total
        w[label + '_series_parallel'] = connection
        w['parallel_' + label] = branches
        spec.update(connection=connection, turns_per_layer=per_layer, expected_turns=total)
        current = positive(w.get(label + '_current_rms_a'), label + '_current_rms_a')
        for index in range(1, count + 1):
            name = f'{side}{index}'
            currents[name] = current / branches
            directions[name] = (w.get('current_direction') or {}).get(name, sign)
            dots[name] = (w.get('dot_polarity') or {}).get(name, 1)
            for v in (directions[name], dots[name]):
                if type(v) not in (int, float) or v not in (-1, 1):
                    raise ValueError(f'Invalid sign for {name}')
    w.update(layer_currents_a=currents, current_direction=directions, dot_polarity=dots,
             resolved_inputs=inputs)
    return w


def normalize_project(project):
    p = copy.deepcopy(dict(project))
    w = p['winding'] = resolve_winding(p['winding'])
    hz = positive(p.get('frequency_hz', p.get('switching_frequency_hz')), 'frequency_hz')
    p.update(design_schema=SCHEMA, frequency_hz=hz, switching_frequency_hz=hz, hardware='NOT_RELEASED')
    geometry = {**p.get('geometry', {}), **p.get('pcb_geometry', {})}
    spacing = geometry.get('dielectric_thickness_m', w.get('dielectric_thickness_m', 0.0002))
    w['dielectric_thickness_m'] = positive(spacing, 'dielectric_thickness_m')
    w['sigma_s_m'] = positive(w.get('sigma_s_m', 58e6), 'sigma_s_m')
    w.setdefault('copper_temperature_c', 20.0)
    copper_rho(w)
    t = positive(w.get('foil_thickness_m'), 'foil_thickness_m')
    positive(w.get('foil_width_m'), 'foil_width_m')
    vias = p['vias']
    vias['primary_count'] = positive(vias.get('primary_count', 1), 'vias.primary_count', integer=True)
    vias['count'] = positive(vias.get('count'), 'vias.count', integer=True)
    for field in ('finished_diameter_m', 'plating_m', 'pitch_m'):
        positive(vias.get(field), 'vias.' + field)
    vias['length_m'] = t * w['layer_count'] + spacing * (w['layer_count'] - 1)
    vias['sigma_s_m'] = w['sigma_s_m']
    if vias.get('type') == 'plated_through_hole':
        vias['layers'] = f"1-{w['layer_count']}"
    return p


def copper_rho(w, temperature_c=None):
    temp = w['copper_temperature_c'] if temperature_c is None else temperature_c
    if type(temp) not in (int, float) or not math.isfinite(temp) or not -100 <= temp <= 300:
        raise ValueError('copper_temperature_c outside linear copper model range')
    return (1.0 + 0.00393 * (temp - 20.0)) / w['sigma_s_m']


def resolve_design(project):
    from .pcb_geometry import generate_geometry

    p = normalize_project(project)
    result = generate_geometry(p)
    if not result['ok']:
        failures = [c['detail'] for c in result['checks'] if c['status'] == 'FAIL']
        raise ValueError('PCB geometry: ' + ' | '.join(failures[:3] or result['warnings'][:2]))
    geom = result['geometry']
    stack = geom['layer_stack']
    w = p['winding']
    if not math.isclose(stack['total_thickness_m'], p['vias']['length_m'], abs_tol=1e-12):
        raise ValueError('PCB stack and via barrel thickness disagree')
    layers = []
    for layer in geom['layers']:
        name, side = layer['winding_layer'], layer['side_code']
        turns = layer['turns']
        if turns != w['windings'][side]['turns_per_layer']:
            raise ValueError(f'{name} turns contradict winding totals')
        spiral = layer['spiral']
        if 'per_post' in spiral:
            raise ValueError('Multiple posts require explicit per-post connectivity')
        length = sum(math.dist(a, b) for a, b in zip(spiral['centerline_m'], spiral['centerline_m'][1:]))
        if not math.isclose(length, spiral['centerline_length_m'], rel_tol=1e-8):
            raise ValueError(f'{name} centerline mismatch')
        width, thickness = layer['track_width_m'], layer['thickness_m']
        current = w['layer_currents_a'][name]
        layers.append(dict(name=name, side=side, turns=turns, width_m=width, length_m=length,
                           thickness_m=thickness, z_m=layer['z_m'], direction=w['current_direction'][name],
                           dot_polarity=w['dot_polarity'][name], current_rms_a=current,
                           j_a_mm2=current / (width * thickness) * 1e-6))
    widths = {side: min(row['width_m'] for row in layers if row['side'] == side) for side in 'PS'}
    bbox = geom['board']
    design = dict(schema_version=SCHEMA, project=p, geometry=geom, layers=layers,
                geometry_hash=result['geometry_hash'], project_hash=fingerprint(p),
                width_m=widths, footprint_m=max(bbox['width_m'], bbox['depth_m']),
                adjusted_width=any(v < w['foil_width_m'] - 1e-12 for v in widths.values()),
                warnings=result['warnings'], hardware='NOT_RELEASED')
    if p.get('routing') == 'winding_board':
        from .winding_board import build_winding_layout
        layout = build_winding_layout(design)
        routes = {r['name']: r for r in layout['layers']}
        for layer in layers:
            route = routes[layer['name']]
            layer['spiral_length_m'] = layer['length_m']
            layer['length_m'] = route['length_m']
        design.update(layout=layout, layout_hash=fingerprint(layout))
    return design


def _rail(bank, feed, pitch, width, thickness, current, rho, barrel):
    """One resistive rail with shunts to a plane. Rows share a column voltage.

    A centre feed is a virtual node between the two central columns when even.
    This is a DC sensitivity estimate. It excludes pad spreading and the return rail.
    """
    from collections import Counter
    import numpy as np

    xs = [round(v['x_m'], 12) for v in bank]
    counts = Counter(xs)
    origin = round((min(xs) + max(xs)) / 2, 12)
    if feed == 'end':
        origin = max(xs) if bank[0]['group'].endswith('_OUT') else min(xs)
    nodes = sorted(set(xs + [origin]))
    conductance = np.diag([counts[x] / barrel for x in nodes])
    for i, (a, b) in enumerate(zip(nodes, nodes[1:])):
        g = width * thickness / (rho * (b - a))
        conductance[i:i+2, i:i+2] += g * np.array([[1., -1.], [-1., 1.]])
    injected = np.zeros(len(nodes))
    injected[nodes.index(origin)] = current
    volts = np.linalg.solve(conductance, injected)
    currents = [float(volts[nodes.index(x)] / barrel) for x in xs]
    via = sum(i**2 for i in currents) * barrel
    rail = float(sum(dv**2 * width * thickness / (rho * (b - a))
                     for dv, a, b in zip(np.diff(volts), nodes, nodes[1:])))
    if not math.isclose(sum(currents), current, rel_tol=1e-8) or not math.isclose(
            via + rail, float(injected @ volts), rel_tol=1e-8):
        raise ValueError('Rail KCL or power mismatch')
    return dict(count=len(bank), rows=len({v['y_m'] for v in bank}), current_a=current,
                rail_current_a=currents, peak_to_mean=max(currents) * len(bank) / current,
                pitch_m=pitch, rail_width_m=width, feed=feed, barrel_ohm=barrel,
                p_uniform_w=current**2 * barrel / len(bank), p_nonuniform_w=via, p_rail_w=rail)


def routed_losses(design, *, temperature_c=None):
    """Return DC terminals based on routed branches and layer-centre via spans."""
    from collections import defaultdict

    layout = design['layout']
    project = design['project']
    v, w = project['vias'], project['winding']
    rho = copper_rho(w, temperature_c)
    layers = {layer['name']: layer for layer in design['layers']}
    area = math.pi * v['plating_m'] * (v['finished_diameter_m'] + v['plating_m'])
    geometry = layout['terminal_geometry']
    groups = defaultdict(list)
    for via in layout['vias']:
        groups[via['group']].append(via)
    banks = {}
    loss = dict(P=0., S=0.)
    leads = []
    for track in layout['tracks']:
        if track['current_path'] not in ('branch_lead', 'port_lead'):
            continue
        width = track['width_m']
        thickness = layers[track['layer']]['thickness_m']
        current = track['current_rms_a']
        length = sum(math.dist(a, b) for a, b in zip(track['path_m'], track['path_m'][1:]))
        power = current**2 * rho * length / (width * thickness)
        loss[track['net']] += power
        leads.append(dict(group=track['role'], layer=track['layer'], length_m=length, width_m=width,
                          current_rms_a=current, j_a_mm2=current / (width * thickness) * 1e-6, p_dc_w=power))
    for label, bank in groups.items():
        via = bank[0]
        side = via['net']
        start, end = layers[via['start_layer']], layers[via['end_layer']]
        span = abs(start['z_m'] - end['z_m'])
        if side == 'P':
            current, width = w['primary_current_rms_a'], geometry['primary_lead_m']
        else:
            current, width = w['secondary_current_rms_a'] / 2, geometry['secondary_lead_m']
        if label == 'C4':
            width = design['width_m']['P']
        if len(bank) != (v['primary_count'] if side == 'P' else v['count'] // 2):
            raise ValueError('Routed via count and project differ')
        feed = 'center' if label == 'C4' else geometry['feed_position']
        row = _rail(bank, feed, v['pitch_m'], width, w['foil_thickness_m'], current, rho, rho * span / area)
        loss[side] += row['p_rail_w']
        row.update(net=side, span_m=span, mean_j_a_mm2=current / len(bank) / area * 1e-6,
                   peak_j_proxy_a_mm2=max(row['rail_current_a']) / area * 1e-6)
        banks[label] = row
    via_loss = sum(b['p_nonuniform_w'] for b in banks.values())
    return dict(banks=banks, leads=leads, p_via_w=via_loss, p_term_w=sum(loss.values()),
                p_term_primary_w=loss['P'], p_term_secondary_w=loss['S'],
                p_via_uniform_w=sum(b['p_uniform_w'] for b in banks.values()),
                primary_groups=sum(b['net'] == 'P' for b in banks.values()),
                total_vias=len(layout['vias']), peak_to_mean=max(b['peak_to_mean'] for b in banks.values()),
                peak_j_proxy_a_mm2=max(b['peak_j_proxy_a_mm2'] for b in banks.values()),
                method='L0 DC, layer-centre barrel spans, one rail to plane, C4 centre assumed')


def via_screen(design):
    """DC rail sensitivity. Each feed point sees a line of shunts to a return plane.

    This is an L0 sharing indicator, not a measured local peak. Two secondary
    terminals each transfer half of the port current through half of the holes.
    """
    p = design['project']
    v, w = p['vias'], p['winding']
    rho = copper_rho(w)
    area = math.pi * v['plating_m'] * (v['finished_diameter_m'] + v['plating_m'])
    resistance = rho * v['length_m'] / area
    feed = v.get('feed_position', 'center')
    orientation = v.get('bank_orientation', 'double_row')
    if feed not in ('center', 'end') or orientation not in ('single_row', 'double_row'):
        raise ValueError('Unknown rail feed or via bank arrangement')
    groups = {}
    for side, name, count, amps in [
        ('P', 'primary', v['primary_count'], w['primary_current_rms_a']),
        ('S', 'secondary', v['count'] // 2, w['secondary_current_rms_a'] / 2),
    ]:
        if not 1 <= count <= 512:
            raise ValueError('via group count outside supported design range')
        rows = 2 if orientation == 'double_row' and side == 'S' and count % 2 == 0 else 1
        columns = count // rows
        width = min(design['width_m'][side], positive(v.get('feed_width_m', design['width_m'][side]), 'feed_width_m'))
        step = rho * v['pitch_m'] / (w['foil_thickness_m'] * width)
        # Symmetric middle feed is modelled as two equal half currents for even counts.
        weights = [1.0]
        cumulative = 1.0
        for _ in range(1, columns if feed == 'end' else (columns + 1) // 2):
            weights.append(weights[-1] + cumulative * step * rows / resistance)
            cumulative += weights[-1]
        if feed == 'center':
            weights += weights[:columns // 2][::-1]
        total = sum(weights) * rows
        currents = [amps * value / total for value in weights] * rows
        mean_j = amps / (count * area) * 1e-6
        groups[name] = dict(count=count, rows=rows, current_a=amps, mean_j_a_mm2=mean_j,
                            rail_current_a=currents, peak_to_mean=max(currents) * count / amps,
                            pitch_m=v['pitch_m'], rail_width_m=width, feed=feed,
                            p_uniform_w=amps**2 * resistance / count,
                            p_nonuniform_w=sum(i*i*resistance for i in currents))
    return groups


def winding_loss(design, *, frequency_hz=None, temperature_c=None):
    """Screening only. One MMF sheet per layer, with N side-by-side turns."""
    from planarmag.solvers.dowell.engine import foil_layer_loss

    p = design['project']
    freq = p['frequency_hz'] if frequency_hz is None else positive(frequency_hz, 'frequency_hz')
    rho = copper_rho(p['winding'], temperature_c)
    layers = design['layers']
    mmf = [row['direction'] * row['current_rms_a'] * row['turns'] for row in layers]
    # Split residual excitation symmetrically between exterior faces. This keeps
    # the local H jump equal to I / width even when P and S widths differ.
    boundary = -sum(mmf) / 2
    rows = []
    for layer, ampere_turns in zip(layers, mmf):
        width, t, length = layer['width_m'], layer['thickness_m'], layer['length_m']
        span = layer['turns'] * width
        h1, h2 = boundary / span, (boundary + ampere_turns) / span
        boundary += ampere_turns
        r = rho * length / (width * t)
        dc = r * layer['current_rms_a'] ** 2
        ac = foil_layer_loss(t, width, freq, h1, h2, rho) * length
        rows.append(dict(**layer, layer_id=layer['name'], r_dc_ohm=r, p_dc_w=dc, p_total_w=ac,
                         f_r=ac / dc, p_excess_w=ac - dc, h1_a_per_m=h1, h2_a_per_m=h2,
                         p_dc_w_per_m=dc / length, p_total_w_per_m=ac / length))
    dc, ac = [sum(row[k] for row in rows) for k in ('p_dc_w', 'p_total_w')]
    return dict(layer_rows=rows, p_dc_total_w=dc, p_total_w=ac, f_r_total=ac / dc,
                model_method='geometry_mmf_sheet', layer_resolved_used=True, rho_ohm_m=rho,
                layer_resolved_applicable=True, copper_status='VALID', reasons=[], missing_for_copper=[],
                residual_ampere_turns=sum(mmf), geometry_hash=design['geometry_hash'])
