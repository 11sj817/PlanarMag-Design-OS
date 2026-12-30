"""Local refinement at both foil-to-barrel transitions of the existing AC coupon."""
from __future__ import annotations

import math

from planarmag.solvers.maxwell.conduction import native_project, solve_adaptive
from planarmag.solvers.maxwell.terminal import extract, geometry, require


def refine(app, spec, case):
    rim = spec['rim']
    g = spec['geometry']
    # Both levels use the same global operation, including its original element cap.
    background = {**spec, 'mesh_m': {'coarse': rim['global_m']}}
    info = geometry(app, background, {**case, 'mesh': 'coarse'})
    inner = g['drill_m'] / 2
    outer = inner + g['plating_m']
    pad = (inner + g['pad_m'] / 2) / 2
    probes = [('wall', outer, g['height_m'] / 4), ('upper', pad, g['height_m'] + g['foil_m']),
              ('lower', pad, -g['foil_m'])]
    faces = []
    for index, (x, y) in enumerate(info['centers_m']):
        for side, radius, z in probes:
            # Avoid the seam of the cylinder and all edges of the annular end faces.
            point = [x, y + radius, z]
            face_id = require(app.modeler.get_faceid_from_position([p * 1000 for p in point],
                              assignment='Top'), f'via {index} {side}')
            area = float(app.modeler.oeditor.GetFaceArea(face_id)) * 1e-6
            faces.append({'via': index, 'side': side, 'id': int(face_id), 'area_m2': area, 'point_m': point})
    ids = [f['id'] for f in faces]
    require(len(set(ids)) == 6, 'expected six distinct wall and pad faces')
    length = spec['mesh_m'][case['mesh']]
    op = require(app.mesh.assign_length_mesh(
        ids, inside_selection=False, maximum_length=f'{length * 1000:.12g}mm',
        maximum_elements=None, name='RimLength'), 'local length operation')
    info.update(rim_faces=faces, rim_mesh=dict(op.props))
    return info


def export_rim(app, folder, spec, case):
    """Nested XY grids at fixed physical depths. Preserve the original coarse field separately."""
    g, rim = spec['geometry'], spec['rim']
    span, pitch = rim['half_span_m'], rim['pitch_m']
    field = app.ofieldsreporter
    options = ['NAME:ExportOption', 'IncludePtInOutput:=', True, 'RefCSName:=', 'Global',
               'PtInSI:=', True, 'FieldInRefCS:=', True]
    variation = ['Freq:=', f"{case['hz']}Hz", 'Phase:=', '0deg']
    planes = {'mid': g['height_m'] - g['foil_m'] / 2,
              'upper': g['height_m'] - g['foil_m'] + rim['offset_m'],
              'lower': g['foil_m'] - rim['offset_m']}

    def mm(*coordinates):
        return [f'{value * 1000:.12g}mm' for value in coordinates]

    for i, (x, y) in enumerate(spec['layouts'][case['layout']]):
        for plane, z in planes.items():
            for phase in (0, 90):
                field.CalcStack('clear')
                field.EnterQty('J')
                field.EnterScalar(math.radians(phase))
                field.CalcOp('AtPhase')
                path = folder / f'rim{i}_{plane}_{phase}.fld'
                field.ExportOnGrid(str(path), mm(x - span, y - span, z), mm(x + span, y + span, z),
                                   mm(pitch, pitch, pitch), 'PM020 : LastAdaptive', variation, options,
                                   'Cartesian', ['0mm', '0mm', '0mm'], False)
                require(path.is_file() and path.stat().st_size > 100, 'missing ' + path.name)


def solve_rim(folder, spec, case):
    require(case['landed'] and case['hz'] > 0, 'landed AC terminal required')
    with native_project(folder, spec, 'Coupon.aedt', 'Terminal', 'EddyCurrent') as (app, free):
        info = refine(app, spec, case)
        solve_adaptive(app, folder, spec, case, info, free)
        extract(app, spec, case, folder)
        export_rim(app, folder, spec, case)
