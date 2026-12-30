"""Four-layer, single-post research winding layout and KiCad round trip.

The mechanical geometry supplies each spiral.  The routed layout also accounts
for the series crossover and both parallel returns.  All XY dimensions are SI,
+y up, right-handed.  Only the KiCad boundary flips y and converts to nm.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys


COPPER_LAYERS = ('F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu')


def _positive(value, name):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f'{name} requires a positive finite number')
    return float(value)


def _count(value, name):
    if type(value) is not int or not 1 <= value <= 128:
        raise ValueError(f'{name} requires an integer in [1, 128]')
    return value


def _validate_design(design):
    from .design_state import fingerprint

    geometry = design['geometry']
    project = design['project']
    winding = project['winding']
    sequence = geometry['layer_stack']['sequence']
    if sequence != winding['layer_sequence'] or sequence not in ('SPPS', 'PSPS'):
        raise ValueError('winding board requires SPPS or PSPS')
    if geometry['core']['post_count'] != 1 or geometry['shape'] != 'rect':
        raise ValueError('routing requires rectangular, single-post windings')
    content = {k: v for k, v in geometry.items() if k not in ('hash', 'hash_algorithm', 'hash_scope')}
    if design['geometry_hash'] != geometry['hash'] or fingerprint(content) != design['geometry_hash']:
        raise ValueError('stale geometry hash')
    if 'project_hash' in design and fingerprint(project) != design['project_hash']:
        raise ValueError('stale project hash')
    if (winding['primary_series_parallel'] != 'series' or
            winding['secondary_series_parallel'] != 'parallel' or winding.get('center_tap')):
        raise ValueError('routing requires primary series and secondary parallel without taps')
    layers = geometry['layers']
    if len(layers) != 4 or ''.join(layer['side_code'] for layer in layers) != sequence:
        raise ValueError('geometry layer order differs from winding sequence')
    source = {layer['winding_layer']: layer for layer in layers}
    for side, turns in [('P', winding['primary_turns']), ('S', winding['secondary_turns'])]:
        pair = [source[side + str(i)] for i in (1, 2)]
        if pair[0]['turns'] * (2 if side == 'P' else 1) != turns:
            raise ValueError(f'{side} turn count differs from project')
        if pair[0]['spiral']['centerline_m'] != pair[1]['spiral']['centerline_m']:
            raise ValueError(f'{side} requires congruent winding layers')
        if pair[0]['track_width_m'] != pair[1]['track_width_m']:
            raise ValueError(f'{side} requires equal widths within a winding pair')
        if any(layer['dot_polarity'] != 1 for layer in pair):
            raise ValueError(f'{side} supports additive dots only')
    if not math.isclose(geometry['layer_stack']['total_thickness_m'], project['vias']['length_m']):
        raise ValueError('via length differs from copper + dielectric stack')
    return source


def _routed_path(layer, crossover_x, shift, secondary_y):
    # The first two points span the innermost horizontal arm. Subsequent
    # negative-y arms must move together to preserve inter-turn spacing.
    name = layer['winding_layer']
    path = [list(p) for p in layer['spiral']['centerline_m']]
    if len(path) != 4 * layer['turns'] + 1:
        raise ValueError(f'{name} requires an orthogonal, rectangular spiral')
    if name.startswith('P'):
        path[0][0] = -crossover_x
        for point in path[2:]:
            if point[1] < 0:
                point[1] -= shift
        if name == 'P1':
            # Mirror, then traverse outside-in, so the two series layers add.
            path = [[-x, y] for x, y in reversed(path)]
    else:
        delta = path[0][1] - secondary_y
        for point in path:
            if point[1] < 0:
                point[1] -= delta
    return path


def _length(path):
    return sum(math.dist(a, b) for a, b in zip(path, path[1:]))


def _via_rows(number, x_start, y_top, pitch, *, double=True):
    cols = (number + 1) // 2 if double else number
    return [[[x_start + (col + (cols - size) / 2) * pitch, y_top - row * pitch] for col in range(size)]
            for row, size in enumerate((cols, number - cols)) if size]


def build_winding_layout(design):
    """Return the same JSON-serializable conductor paths for KiCad and Maxwell."""
    source = _validate_design(design)
    project = design['project']
    geometry = design['geometry']
    config = project['vias']
    n_p = _count(config['primary_count'], 'primary_count')
    n_s = _count(config['count'], 'count')
    if n_s % 2:
        raise ValueError('secondary via count must split equally across the two parallel terminals')
    if config.get('type', 'plated_through_hole') != 'plated_through_hole':
        raise ValueError('only plated through holes are routed')
    pitch = _positive(config['pitch_m'], 'pitch_m')
    feed = config.get('feed_position', 'center')
    orientation = config.get('bank_orientation', 'double_row')
    if feed not in ('center', 'end') or orientation not in ('double_row', 'single_row'):
        raise ValueError('unknown feed position or bank orientation')
    if config.get('bank_orientation') == 'double_row' and n_s % 4:
        raise ValueError('double-row secondary banks need a multiple of four vias')
    two_rows = orientation == 'double_row' and n_s % 4 == 0
    drill = _positive(config['finished_diameter_m'], 'finished_diameter_m')
    plating = _positive(config['plating_m'], 'plating_m')
    pad = _positive(config.get('pad_diameter_m', drill + .00030), 'pad_diameter_m')
    if pad <= drill + 2 * plating or pitch < pad:
        raise ValueError('invalid plated barrel, annulus or via pitch')
    stack = geometry['layer_stack']
    gap = max(.00021, stack['min_copper_spacing_m'])
    clearance = pad / 2 + gap
    primary = source['P1']
    secondary = source['S1']
    p_width, s_width = primary['track_width_m'], secondary['track_width_m']
    inner_y = primary['spiral']['centerline_m'][0][1]
    crossover_x = (n_p - 1) * pitch / 2
    # Two rows of secondary PTHs sit between P turn 1 and P turn 2. Keep
    # the original stack, board outline and copper widths, and explicitly
    # report how each terminal adjustment changes the projected line length.
    bank_top = inner_y - p_width / 2 - clearance
    bank_bottom = bank_top - (pitch if two_rows else 0.0)
    secondary_y = min(secondary['spiral']['centerline_m'][0][1],
                      inner_y - clearance - s_width / 2, (bank_top + bank_bottom) / 2)
    shift = max(0.0, bank_top - bank_bottom + 2 * clearance - primary['spacing_m'])
    bounds = geometry['board']['bbox_m']
    if max(bounds['width_m'], bounds['depth_m']) > project['constraints']['max_footprint_m'] + 1e-12:
        raise ValueError('board outline exceeds project footprint')
    layer_list = []
    tracks, ports, vias = [], [], []
    top = geometry['layers'][0]['winding_layer']
    s_face, s_other = ('S1', 'S2') if top == 'S1' else ('S2', 'S1')

    winding = project['winding']
    ip = _positive(winding['primary_current_rms_a'], 'primary_current_rms_a')
    is_branch = _positive(winding['secondary_current_rms_a'], 'secondary_current_rms_a') / 2

    def track(layer, net, width, path, role, current_path='bank'):
        if len(path) >= 2 and _length(path) > 1e-10:
            # Mesh segments share current. Assigning the whole branch to
            # every bar would double-count parallel and overlapping copper.
            amps = ip if net == 'P' else is_branch
            if current_path == 'bank':
                amps = None
            tracks.append(dict(layer=layer, net=net, width_m=width, path_m=path, role=role,
                               current_path=current_path, current_rms_a=amps))

    def via_bank(group, net, rows, start, end):
        if start == end:
            raise ValueError(f'{group} has no layer change')
        for row in rows:
            for x, y in row:
                vias.append(dict(group=group, net=net, x_m=x, y_m=y, drill_m=drill,
                                 pad_m=pad, plating_m=plating, start_layer=start, end_layer=end))

    def port(name, pos, layer, rows):
        if feed == 'center' or name.startswith('S'):
            pos = [(rows[0][0][0] + rows[0][-1][0]) / 2, (rows[0][0][1] + rows[-1][0][1]) / 2]
            if feed == 'end':
                # The secondary contacts land directly on the winding or
                # collecting mesh, without an isolated full-current neck.
                pos[0] = rows[0][0 if name == 'S_IN' else -1][0]
                if len(rows) == 1 and len(rows[0]) > 1:
                    pos[0] += pitch / 2 if name == 'S_IN' else -pitch / 2
            if len(rows) == 1 and (len(rows[0]) == 1 or (feed == 'center' and len(rows[0]) % 2)):
                pos[1] -= pitch / 2
        nearest = min(math.dist(pos, point) for row in rows for point in row)
        radius = min(.00055, nearest - drill / 2 - plating - .00005)
        if radius < .00015:
            raise ValueError(f'{name} contact too close to a via hole')
        ports.append(dict(name=name, net=name[0], layer=layer, diameter_m=2 * radius,
                          current_rms_a=ip if name.startswith('P') else 2 * is_branch,
                          x_m=pos[0], y_m=pos[1], normal=[0, 0, 1 if layer == top else -1]))
        return pos

    for layer, kicad in zip(geometry['layers'], COPPER_LAYERS):
        name = layer['winding_layer']
        path = _routed_path(layer, crossover_x, shift, secondary_y)
        original = layer['spiral']['centerline_length_m']
        routed = _length(path)
        layer_list.append(dict(name=name, net=name[0], kicad_layer=kicad, z_m=layer['z_m'],
                               thickness_m=layer['thickness_m'], width_m=layer['track_width_m'],
                               turns=layer['turns'], path_m=path, length_m=routed,
                               original_length_m=original, delta_length_m=routed-original))
        track(name, name[0], layer['track_width_m'], path, 'winding', 'winding')
    paths = {layer['name']: layer['path_m'] for layer in layer_list}
    cross = [[-crossover_x + i * pitch, inner_y] for i in range(n_p)]
    via_bank('C4', 'P', [cross], 'P1', 'P2')

    # S1 and S2 carry the same signed winding current. Feed one end from
    # the accessible face. Each PTH array transfers half the secondary RMS.
    s_cols = n_s // (4 if two_rows else 2)
    s_left = -(s_cols - 1) * pitch / 2
    inner_left = s_left - .00065
    inner = _via_rows(n_s // 2, inner_left, bank_top, pitch, double=two_rows)
    via_bank('S_IN', 'S', inner, s_face, s_other)
    pad_offset = max(.00115, .00055 + clearance)
    port('S_IN', None, s_face, inner)

    # Physical exit widths use the actual foil area and the project RMS limit.
    # These connections are separate from the old single-net coupon array.
    limit = _positive(project['constraints']['j_max_a_mm2'], 'j_max_a_mm2') * 1e6
    default_width = is_branch / (limit * secondary['thickness_m'])
    requested = _positive(config.get('feed_width_m', default_width), 'feed_width_m')
    s_lead = min(s_width, requested)
    p_lead = min(p_width, requested * ip * secondary['thickness_m'] / (is_branch * primary['thickness_m']))
    if (s_lead + 1e-12 < default_width or p_lead + 1e-12 < ip / (limit * primary['thickness_m'])):
        raise ValueError('terminal copper exceeds the project RMS current-density limit')
    p_cols = (n_p + 1) // 2
    p_end = bounds['x_max_m'] - .00061 - max(pad, p_lead) / 2
    p_start = p_end - (p_cols - 1) * pitch
    groups = [('P_IN', n_p, p_start, 'P1', paths['P1'][0], p_lead),
              ('P_OUT', n_p, -p_end, 'P2', paths['P2'][-1], p_lead),
              ('S_OUT', n_s // 2, s_left + .00065, s_other, paths[s_other][-1], s_lead)]
    for group, size, left, layer_name, tip, width in groups:
        net = group[0]
        tab_y = bounds['y_min_m'] + .00053 + max(.00055, pad / 2, width / 2)
        rows = _via_rows(size, left, tab_y + pitch, pitch, double=net == 'P' or two_rows)
        contact_layer = s_face if net == 'S' else top
        contact_x = left - pad_offset if group == 'P_IN' else rows[0][-1][0] + pad_offset
        terminal = port(group, [contact_x, tab_y], contact_layer, rows)
        active_layers = [layer_name]
        if contact_layer == layer_name:
            track(layer_name, net, width, [tip, terminal], group, 'port_lead')
            continue
        active_layers.append(contact_layer)
        via_bank(group, net, rows, contact_layer, layer_name)
        for active in active_layers:
            for row in rows:
                track(active, net, width, row, group)
            if len(rows) == 2:
                for first, second in zip(*rows):
                    track(active, net, width, [first, second], group)
        if net == 'P':
            nearest = min(rows[-1], key=lambda pt: math.dist(pt, terminal))
            track(contact_layer, net, width, [nearest, terminal], group, 'port_lead')
            nearest = min(rows[0], key=lambda pt: math.dist(pt, tip))
            track(layer_name, net, width, [tip, nearest], group, 'branch_lead')
        else:
            # Walk the outer turn past its last bottom arm before turning
            # toward the terminal array. An early diagonal would short a turn.
            bend_y = tip[1] - s_width / 2 - gap - width / 2
            for active in active_layers:
                track(active, net, width, [tip, [tip[0], bend_y], rows[0][0]], group, 'branch_lead')
    layout = dict(schema_version='1.0', geometry_hash=design['geometry_hash'],
                  hardware='NOT_RELEASED', not_for_fabrication=True,
                  sequence=stack['sequence'], layers=layer_list, tracks=tracks, vias=vias, ports=ports,
                  board=geometry['board'], stackup=geometry['stackup'],
                  terminal_geometry=dict(secondary_rows=2 if two_rows else 1, feed_position=feed,
                                         secondary_lead_m=s_lead, primary_lead_m=p_lead, pitch_m=pitch),
                  cutouts=[geometry['core']['post'], *geometry['core']['legs']],
                  winding_reference='CCW for P_IN to P_OUT and S_IN to S_OUT, viewed from +z',
                  assumptions=['Rectangular single post, P series additive, S parallel, equal branch current.',
                               'PTH exits, circular contacts. S_IN on winding, S_OUT on collector mesh.',
                               'Contact spreading, bank current sharing and local crowding require field validation.',
                               'KiCad tracks have round caps. Routed lengths exclude lead-outs and barrel loss.'])
    _check_clearances(layout, max(.0002, stack['min_copper_spacing_m']))
    return layout



def _check_clearances(layout, gap):
    """KiCad cannot identify shorts between turns on the same net.

    Pairwise distances refer to the actual round-ended KiCad track capsules.
    Only consecutive segments, copper in a common terminal bank, and the
    designated end of that bank's spiral may touch.
    """
    from .pcb_geometry import _segment_distance, point_to_segment_distance

    ends = {'P1': ('P_IN', 'C4'), 'P2': ('C4', 'P_OUT'),
            'S1': ('S_IN', 'S_OUT'), 'S2': ('S_IN', 'S_OUT')}
    outline = layout['board']['bbox_m']
    windows = list(_edges(layout))[4:]
    for layer in layout['layers']:
        name, path = layer['name'], layer['path_m']
        # Each additive turn crosses the positive x ray once from -y to +y.
        count = sum(1 for a, b in zip(path, path[1:]) if a[0] > 0 and a[1] < 0 < b[1])
        if count != layer['turns']:
            raise ValueError(f'{name} winding direction or turn count mismatch')
        copper = []
        for track in layout['tracks']:
            if track['layer'] != name:
                continue
            pts = track['path_m']
            for i, (a, b) in enumerate(zip(pts, pts[1:])):
                winding = track['role'] == 'winding'
                group = track['role']
                if winding:
                    if i == 0:
                        group = ends[name][0]
                    elif i == len(pts) - 2:
                        group = ends[name][1]
                copper.append((a, b, track['width_m'] / 2, group, i if winding else None))
        segments = tuple(copper)

        def require_landing(point, group, barrel_radius=0):
            # A disconnected bar can look connected through the opposite
            # layer. Check each end individually before optimization.
            if not any(role == group and point_to_segment_distance(point, a, b) + barrel_radius < radius
                       for a, b, radius, role, _ in segments):
                raise ValueError(f'{name} {group} missing copper at the contact or plated barrel')

        for pad in layout['ports']:
            if pad['layer'] == name:
                pos = [pad['x_m'], pad['y_m']]
                require_landing(pos, pad['name'])
                copper.append((pos, pos, pad['diameter_m'] / 2, pad['name'], None))
        for via in layout['vias']:
            pos = [via['x_m'], via['y_m']]
            group = via['group'] if name in (via['start_layer'], via['end_layer']) else 'isolated'
            if group != 'isolated':
                require_landing(pos, group, via['drill_m'] / 2 + via['plating_m'])
            copper.append((pos, pos, via['pad_m'] / 2, group, None))
        for j, (a, b, radius, group, index) in enumerate(copper):
            edge = radius + .00050 - 1e-9
            if (min(a[0], b[0]) < outline['x_min_m'] + edge or max(a[0], b[0]) > outline['x_max_m'] - edge
                    or min(a[1], b[1]) < outline['y_min_m'] + edge or max(a[1], b[1]) > outline['y_max_m'] - edge):
                raise ValueError(f'{name} {group} violates outline clearance')
            for c, d in windows:
                if (max(c[0], d[0]) < min(a[0], b[0]) - edge or min(c[0], d[0]) > max(a[0], b[0]) + edge
                        or max(c[1], d[1]) < min(a[1], b[1]) - edge or min(c[1], d[1]) > max(a[1], b[1]) + edge):
                    continue
                if _segment_distance(a, b, c, d) < edge:
                    raise ValueError(f'{name} {group} violates magnetic core cutout clearance')
            for c, d, radius2, group2, index2 in copper[:j]:
                if index is not None and index2 is not None:
                    if index - index2 == 1:
                        continue
                elif group == group2:
                    continue
                minimum = radius + radius2 + gap - 1e-9
                if (max(c[0], d[0]) < min(a[0], b[0]) - minimum or min(c[0], d[0]) > max(a[0], b[0]) + minimum
                        or max(c[1], d[1]) < min(a[1], b[1]) - minimum or min(c[1], d[1]) > max(a[1], b[1]) + minimum):
                    continue
                distance = _segment_distance(a, b, c, d) - radius - radius2
                if distance < gap - 1e-9:
                    raise ValueError(f'{name} {group} / {group2} clearance {distance*1e3:.4f} mm < {gap*1e3:.4f} mm')



def _nm(metres):
    return round(metres * 1e9)


def _xy(point):
    # Point origin at 100 mm, 100 mm keeps DXF/SVG/native coordinates positive.
    return 100_000_000 + _nm(point[0]), 100_000_000 - _nm(point[1])


def _stack_layers(layout):
    for i, layer in enumerate(layout['layers']):
        if i:
            yield f'dielectric {i}', 'core', _nm(layout['stackup']['dielectric_layers'][i-1]['thickness_m'])
        yield layer['kicad_layer'], 'copper', _nm(layer['thickness_m'])


def _edges(layout):
    for rectangle in [layout['board']['bbox_m'], *layout['cutouts']]:
        x0, x1 = rectangle['x_min_m'], rectangle['x_max_m']
        y0, y1 = rectangle['y_min_m'], rectangle['y_max_m']
        corners = [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]
        yield from zip(corners, corners[1:])


def _segments(layout):
    for track in layout['tracks']:
        path = track['path_m']
        for start, end in zip(path, path[1:]):
            if _xy(start) != _xy(end):
                yield track, start, end


def _native_build(pcbnew, layout, output):
    """Run in the KiCad Python process. Keep all native access in this adapter."""
    board = pcbnew.BOARD()
    board.SetCopperLayerCount(4)
    board.GetDesignSettings().SetBoardThickness(_nm(layout['stackup']['total_thickness_m']))
    title = board.GetTitleBlock()
    title.SetTitle('PlanarMag ' + layout['sequence'] + ' research winding - NOT_RELEASED')
    title.SetComment(0, 'Barrel plating target (nm): ' + str(_nm(layout['vias'][0]['plating_m'])))
    title.SetComment(1, 'Geometry SHA-256: ' + layout['geometry_hash'])
    title.SetComment(2, 'Layout SHA-256: ' + _native_layout_hash(layout))
    board.SetTitleBlock(title)
    net = {side: pcbnew.NETINFO_ITEM(board, side) for side in ('P', 'S')}
    for item in net.values():
        board.Add(item)
    layer = {row['name']: board.GetLayerID(row['kicad_layer']) for row in layout['layers']}

    def vec(point):
        return pcbnew.VECTOR2I(*_xy(point))

    for start, end in _edges(layout):
        edge = pcbnew.PCB_SHAPE(board)
        edge.SetShape(pcbnew.SHAPE_T_SEGMENT)
        edge.SetLayer(pcbnew.Edge_Cuts)
        edge.SetStart(vec(start))
        edge.SetEnd(vec(end))
        edge.SetWidth(50_000)
        board.Add(edge)
    for track, start, end in _segments(layout):
        line = pcbnew.PCB_TRACK(board)
        line.SetNet(net[track['net']])
        line.SetLayer(layer[track['layer']])
        line.SetStart(vec(start))
        line.SetEnd(vec(end))
        line.SetWidth(_nm(track['width_m']))
        board.Add(line)
    for entry in layout['vias']:
        via = pcbnew.PCB_VIA(board)
        via.SetPosition(vec([entry['x_m'], entry['y_m']]))
        via.SetDrill(_nm(entry['drill_m']))
        via.SetWidth(_nm(entry['pad_m']))
        via.SetNet(net[entry['net']])
        board.Add(via)
    for entry in layout['ports']:
        position = vec([entry['x_m'], entry['y_m']])
        footprint = pcbnew.FOOTPRINT(board)
        if entry['normal'][2] < 0:
            footprint.SetLayer(pcbnew.B_Cu)
        footprint.SetReference(entry['name'])
        footprint.SetValue('PROBE')
        footprint.SetPosition(position)
        footprint.Reference().SetVisible(False)
        footprint.Value().SetVisible(False)
        pad = pcbnew.PAD(footprint)
        footprint.Add(pad)
        pad.SetNumber('1')
        pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
        size = _nm(entry['diameter_m'])
        pad.SetSize(pcbnew.VECTOR2I(size, size))
        layers = pcbnew.LSET()
        layers.AddLayer(layer[entry['layer']])
        layers.AddLayer(pcbnew.F_Mask if entry['normal'][2] > 0 else pcbnew.B_Mask)
        pad.SetLayerSet(layers)
        pad.SetPosition(position)
        pad.SetNet(net[entry['net']])
        board.Add(footprint)
        label = pcbnew.PCB_TEXT(board)
        label.SetLayer(pcbnew.Dwgs_User)
        label.SetText(entry['name'])
        label.SetPosition(vec([entry['x_m'], entry['y_m'] + .0011]))
        label.SetTextSize(pcbnew.VECTOR2I(450000, 450000))
        label.SetTextThickness(70000)
        board.Add(label)
    if not pcbnew.SaveBoard(str(output), board):
        raise RuntimeError('pcbnew.SaveBoard returned false')
    # KiCad 10 SWIG exposes an opaque BOARD_STACKUP *. Supply this one
    # native block explicitly and verify its dimensions after a true reload.
    text = output.read_text(encoding='utf-8')
    if text.count('(setup') != 1 or '(stackup' in text:
        raise ValueError('unexpected native KiCad setup or stackup')
    stack = '\n'.join(f'(layer "{name}" (type "{kind}") (thickness {nm/1e6:.6f}))'
                      for name, kind, nm in _stack_layers(layout))
    output.write_text(text.replace('(setup', '(setup\n(stackup\n' + stack + '\n)'), encoding='utf-8')


def _native_layout_hash(layout):
    # The bundled KiCad interpreter runs this adapter without importing Studio.
    encoded = json.dumps(layout, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()


def _readback(pcbnew, layout, output):
    # Normalize the inserted stack with KiCad, then verify the actual final file.
    parsed = pcbnew.LoadBoard(str(output))
    if not parsed or not pcbnew.SaveBoard(str(output), parsed):
        raise RuntimeError('KiCad round trip save failed')
    board = pcbnew.LoadBoard(str(output))
    if not board:
        raise RuntimeError('pcbnew.LoadBoard failed')
    settings = board.GetDesignSettings()
    board.BuildConnectivity()
    conn = board.GetConnectivity()
    layer = {row['name']: board.GetLayerID(row['kicad_layer']) for row in layout['layers']}
    names = {idx: name for name, idx in layer.items()}
    lines = []
    holes = []
    for item in board.GetTracks():
        if item.GetClass() == 'PCB_TRACK':
            lines.append((item.GetNetname(), names[item.GetLayer()], item.GetWidth(),
                          tuple(item.GetStart()), tuple(item.GetEnd())))
        elif item.GetClass() == 'PCB_VIA':
            connected = sorted(name for name, idx in layer.items() if conn.IsConnectedOnLayer(item, idx))
            holes.append((item.GetNetname(), tuple(item.GetPosition()), item.GetDrillValue(),
                          item.GetWidth(pcbnew.F_Cu), connected))
    # PAD.GetLayer() is F.Cu even for a B.Cu-only pad in KiCad 10 SWIG.
    ports = [(pad.GetParentFootprint().GetReference(), pad.GetNetname(), tuple(pad.GetPosition()),
              pad.GetSize().x, [names[idx] for idx in pad.GetLayerSet().CuStack()]) for pad in board.GetPads()]
    port_layers = {pad.GetParentFootprint().GetReference():
                   [names[idx] for idx in pad.GetLayerSet().CuStack() if conn.IsConnectedOnLayer(pad, idx)]
                   for pad in board.GetPads()}
    edges = [(tuple(edge.GetStart()), tuple(edge.GetEnd())) for edge in board.GetDrawings()
             if edge.GetLayer() == pcbnew.Edge_Cuts]
    expected_lines = [(track['net'], track['layer'], _nm(track['width_m']), _xy(a), _xy(b))
                      for track, a, b in _segments(layout)]
    expected_holes = [(v['net'], _xy([v['x_m'], v['y_m']]), _nm(v['drill_m']), _nm(v['pad_m']),
                       sorted([v['start_layer'], v['end_layer']])) for v in layout['vias']]
    expected_ports = [(p['name'], p['net'], _xy([p['x_m'], p['y_m']]), _nm(p['diameter_m']), [p['layer']])
                      for p in layout['ports']]
    text = output.read_text(encoding='utf-8')
    stack_rows = re.findall(r'\(layer "([^"]+)"\s+\(type "([^"]+)"\)\s+\(thickness ([0-9.]+)\)', text)
    stack = [(name, kind, round(float(mm) * 1e6)) for name, kind, mm in stack_rows]
    unconnected = conn.GetUnconnectedCount(False)
    target = 'Barrel plating target (nm): ' + str(_nm(layout['vias'][0]['plating_m']))
    title = board.GetTitleBlock()
    checks = dict(tracks=sorted(lines) == sorted(expected_lines),
                  plating_note=title.GetComment(0) == target,
                  geometry_hash=title.GetComment(1) == 'Geometry SHA-256: ' + layout['geometry_hash'],
                  layout_hash=title.GetComment(2) == 'Layout SHA-256: ' + _native_layout_hash(layout),
                  through_connections=sorted(holes) == sorted(expected_holes),
                  ports=sorted(ports) == sorted(expected_ports),
                  port_connections=port_layers == {p['name']: [p['layer']] for p in layout['ports']},
                  edges=sorted(edges) == sorted((_xy(a), _xy(b)) for a, b in _edges(layout)),
                  thickness=settings.GetBoardThickness() == _nm(layout['stackup']['total_thickness_m']),
                  stackup=settings.m_HasStackup and stack == list(_stack_layers(layout)),
                  sequence=board.GetCopperLayerCount() == 4, connected=unconnected == 0)
    return dict(version=pcbnew.Version(), checks=checks, ok=all(checks.values()), stackup_nm=stack,
                track_count=len(lines), via_count=len(holes), contacts=ports, nets=sorted({p[1] for p in ports}),
                port_layers=port_layers, via_connections=sorted(holes),
                board_thickness_nm=settings.GetBoardThickness(), unconnected=unconnected,
                unexpected_vias=[v for v in holes if v not in expected_holes],
                plating_target_nm=_nm(layout['vias'][0]['plating_m']),
                pcbnew_default_plating_nm=settings.GetHolePlatingThickness())



def export_winding_board(design, out_dir, *, run_drc=True):
    """Write a new board, check every native conductor and run KiCad DRC."""
    from .design_state import fingerprint
    from .kicad_export import _allocate_run_dir, _run_drc, find_kicad_tools

    result = dict(ok=False, status='BLOCKED', hardware='NOT_RELEASED', not_for_fabrication=True,
                  kind='winding_board', files={}, drc={}, readback={}, warnings=[], kicad_pcb=None)
    try:
        if not isinstance(run_drc, bool):
            raise ValueError('run_drc must be a boolean')
        layout = build_winding_layout(design)
        digest = fingerprint(layout)
        if 'layout_hash' in design and design['layout_hash'] != digest:
            raise ValueError('routed layout is stale; re-resolve the project before export')
        if 'layout' in design and fingerprint(design['layout']) != digest:
            raise ValueError('cached layout differs from the resolved winding')
        result.update(geometry_hash=design['geometry_hash'], layout_hash=digest,
                      project_hash=fingerprint(design['project']))
    except (KeyError, TypeError, IndexError, ValueError, AttributeError) as exc:
        result.update(status='INVALID_INPUT', error=str(exc))
        return result
    tools = find_kicad_tools()
    native, cli = tools.get('kicad_python'), tools.get('kicad_cli')
    if not native or (run_drc and not cli):
        result.update(error='KiCad bundled Python or kicad-cli unavailable')
        return result
    try:
        out = _allocate_run_dir(Path(out_dir).resolve())
    except (TypeError, RuntimeError, OSError, ValueError) as exc:
        result.update(status='FAILED', error=f'cannot allocate output directory: {exc}')
        return result
    files = dict(layout=out/'layout.json', board=out/'winding.kicad_pcb', readback=out/'readback.json',
                 drc=out/'drc.json', project=out/'winding.kicad_pro', report=out/'board_report.json')
    result.update(out_dir=str(out), run_dir=str(out), run_id=out.name)
    try:
        files['layout'].write_text(json.dumps(layout, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        run = subprocess.run([native, '-B', str(Path(__file__).resolve()), str(files['layout']),
                              str(files['board']), str(files['readback'])],
                             capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
        result['native'] = dict(returncode=run.returncode, stdout=run.stdout[-1000:], stderr=run.stderr[-1000:])
        if run.returncode:
            raise RuntimeError('KiCad board round trip failed: ' + run.stderr[-500:])
        readback = json.loads(files['readback'].read_text(encoding='utf-8'))
        result.update(readback=readback, kicad_pcb=str(files['board']))
        if readback['plating_target_nm'] != readback['pcbnew_default_plating_nm']:
            result['warnings'].append('Plating is a board title-block specification. KiCad native default '
                                      'differs from the barrel thickness used for the loss model.')
        result['warnings'].append('Port access, insulation, thermal and manufacturing review are pending.')
        if run_drc:
            drc = _run_drc(cli, files['board'], files['drc'])
            result['drc'] = drc
            if drc.get('returncode') != 0 or not drc.get('drc_clean'):
                raise RuntimeError('KiCad DRC failed or reported violations or unconnected items')
            raw = json.loads(files['drc'].read_text(encoding='utf-8-sig'))
            if (raw.get('source') != files['board'].name or raw.get('violations') != []
                    or raw.get('unconnected_items') != []):
                raise ValueError('KiCad DRC evidence missing or mismatched')
        if readback.get('ok') is not True:
            raise RuntimeError('native KiCad readback or connectivity mismatch')
        result.update(ok=True, status='VERIFIED_BOARD_CONNECTIVITY' if run_drc else 'READBACK_ONLY')
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as exc:
        result.update(status='FAILED', error=str(exc))
    result['files'] = {key: str(path) for key, path in files.items() if path.is_file() or key == 'report'}
    result['sha256'] = {key: hashlib.sha256(path.read_bytes()).hexdigest()
                        for key, path in files.items() if path.is_file()}
    files['report'].write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


if __name__ == '__main__':
    import pcbnew
    layout_path, board_path, result_path = map(Path, sys.argv[1:])
    routed = json.loads(layout_path.read_text(encoding='utf-8'))
    _native_build(pcbnew, routed, board_path)
    readback = _readback(pcbnew, routed, board_path)
    result_path.write_text(json.dumps(readback, indent=2), encoding='utf-8')
