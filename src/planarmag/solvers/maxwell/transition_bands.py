"""Refine only the wall and foil within a fixed distance of each sharp bend."""
from __future__ import annotations

import math

from planarmag.solvers.maxwell.conduction import native_project, solve_adaptive
from planarmag.solvers.maxwell.rim import export_rim
from planarmag.solvers.maxwell.terminal import extract, geometry, require, save


def imprint_bands(app, spec, case, info):
    model = app.modeler
    g = spec['geometry']
    thickness, height = g['foil_m'], g['height_m']
    outer = g['drill_m'] / 2 + g['plating_m']
    width = spec['rim']['band_width_m']
    length = spec['mesh_m'][case['mesh']]
    before = float(model.oeditor.GetObjectVolume('Top')) * 1e-9
    tools, probes = [], []
    for index, (x, y) in enumerate(info['centers_m']):
        for end, z, direction in [('upper', height - thickness, -1), ('lower', thickness, 1)]:
            name = f'Cut{index}_{end}'
            require(model.create_cylinder('Z', [x * 1000, y * 1000, (z - width) * 1000],
                                          (outer + width) * 1000, 2 * width * 1000,
                                          name=name, material='vacuum'), name)
            tools.append(name)
            probes.append((index, end + '_wall', [x, y + outer, z + direction * width / 2]))
            probes.append((index, end + '_foil', [x, y + outer + width / 2, z]))
    # Only split boundary faces. Material, barrel thickness and conduction path must survive.
    require(model.imprint(['Top'], tools, keep_originals=False), 'imprint rim bands')
    after = float(model.oeditor.GetObjectVolume('Top')) * 1e-9
    require(before > 0 and math.isclose(before, after, rel_tol=1e-8), 'imprint changed copper volume')
    require(set(model.solid_names) == set(info['solids']), 'tool solids remain after imprint')
    ports = [model.get_faceid_from_position([0, 0, z * 1000], assignment='Top')
             for z in (height - thickness / 2, thickness / 2)]
    require(ports == info['face_ids'], 'imprint changed terminal assignment')
    faces = []
    for index, side, point in probes:
        face = require(model.get_faceid_from_position([v * 1000 for v in point], assignment='Top'), side)
        area = float(model.oeditor.GetFaceArea(face)) * 1e-6
        expected = 2 * math.pi * width * (outer if side.endswith('wall') else outer + width / 2)
        require(math.isclose(area, expected, rel_tol=1e-6), f'wrong {side} area {area}, expected {expected}')
        faces.append({'via': index, 'side': side, 'id': int(face), 'point_m': point, 'area_m2': area})
    ids = [f['id'] for f in faces]
    require(len(set(ids)) == 8, 'expected eight transition faces')
    operation = require(app.mesh.assign_length_mesh(ids, inside_selection=False, maximum_elements=None,
                        maximum_length=f'{length * 1000:.12g}mm', name='RimLength'), 'band length operation')
    info.update(rim_faces=faces, rim_mesh=dict(operation.props), copper_volume_m3=[before, after])


def solve_bands(folder, spec, case):
    require(case['landed'] and case['hz'] > 0, 'landed AC terminal required')
    with native_project(folder, spec, 'Coupon.aedt', 'Terminal', 'EddyCurrent') as (app, free):
        background = {**spec, 'mesh_m': {'coarse': spec['rim']['global_m']}}
        info = geometry(app, background, {**case, 'mesh': 'coarse'})
        try:
            imprint_bands(app, spec, case, info)
        except Exception:
            save(folder / 'construction.json', info)
            app.save_project()
            raise
        solve_adaptive(app, folder, spec, case, info, free)
        extract(app, spec, case, folder)
        export_rim(app, folder, spec, case)
