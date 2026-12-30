"""DC conduction and the shared managed native entry for small PM020 Maxwell designs."""
from __future__ import annotations

import ctypes
import shutil
import subprocess
import time
from contextlib import contextmanager
from importlib.metadata import version

from planarmag.solvers.maxwell.terminal import extract, geometry, require, save


@contextmanager
def native_project(folder, spec, filename, design, kind):
    require(folder.is_absolute() and str(folder).isascii(), 'ASCII stage required')
    require(version('pyaedt')==spec['solver']['pyaedt'], 'PyAEDT version')
    running = subprocess.check_output(['tasklist','/FI','IMAGENAME eq ansysedt.exe','/NH'],timeout=10)
    if b'ansysedt.exe' in running.lower():
        raise BlockingIOError('existing AEDT session')
    memory = (ctypes.c_uint64*8)()
    memory[0] = 64
    require(ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)), 'memory check')
    if memory[2]<spec['budget']['min_free_gib']*2**30 or shutil.disk_usage(folder).free<20*2**30:
        raise BlockingIOError('resource gate: available RAM or drive space')
    from ansys.aedt.core import Maxwell3d
    path = folder/filename
    require(not path.exists(), 'fresh stage required')
    app = Maxwell3d(project=str(path),design=design,solution_type=kind,version=spec['solver']['aedt'],
                    non_graphical=True,new_desktop=True,close_on_exit=True)
    try:
        print('session',app.desktop_class.aedt_process_id,app.solution_type,flush=True)
        yield app, memory[2]
    finally:
        app.release_desktop(close_projects=True,close_desktop=True)


def solve_adaptive(app,folder,spec,case,info,free_bytes):
    ac = bool(case['hz'])
    setup = require(app.create_setup(name='PM020',setup_type='EddyCurrent' if ac else 'DC Conduction'),'setup')
    values = {'MaximumPasses':spec['budget']['max_passes'],'MinimumPasses':2,
              'MinimumConvergedPasses':1,'PercentError':spec['limits']['energy_pct']}
    if ac:
        values.update(Frequency=f"{case['hz']}Hz",SolveMatrixAtLast=True)
    setup.props.update(values)
    require(setup.update(),'setup update')
    info.update(setup=dict(setup.props),pid=app.desktop_class.aedt_process_id,
                aedt=app.desktop_class.aedt_version_id,solution_type=app.solution_type,free_bytes=free_bytes)
    save(folder/'readback.json',info)
    require(app.save_project(),'save')
    start = time.monotonic()
    print('analyze',case,flush=True)
    ok = app.analyze(setup='PM020',blocking=True,cores=spec['solver']['cores'])
    sweeps = list(app.existing_analysis_sweeps)
    solved = 'PM020 : LastAdaptive' in sweeps and (not ac or bool(setup.is_solved))
    save(folder/'solve.json',{'analyze':bool(ok),'is_solved':solved,'s':time.monotonic()-start,
                              'sweeps':sweeps,'messages':list(app.odesktop.GetMessages('','',1))[-14:]})
    require(ok and solved,'solver did not complete')
    require(app.save_project(),'save after solve')


def solve_dc(folder,spec,case):
    with native_project(folder,spec,'Coupon.aedt','Terminal','DC Conduction') as (app,free):
        info = geometry(app,spec,case)
        # Default DC facetting left a 5.49% via-sum error with nominal 25 um plating.
        deviation = '0.0004mm' if case['mesh']=='coarse' else '0.0002mm'
        curved = require(app.mesh.assign_surface_mesh_manual(['Top'],surface_deviation=deviation,
                         normal_dev='8deg',name='WallFacets'),'wall surface mesh')
        info['wall_facets'] = dict(curved.props)
        solve_adaptive(app,folder,spec,case,info,free)
        extract(app,spec,case,folder)
