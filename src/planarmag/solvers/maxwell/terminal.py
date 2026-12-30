"""One isolated Maxwell run. All dimensions in the modeler and field grids are mm."""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import time
from importlib.metadata import version
from pathlib import Path

from planarmag.solvers.maxwell.via3d_runner import Via3DConfig


def require(value, label):
    if not value:
        raise RuntimeError(label)
    return value


def save(path, obj):
    temp = path.with_suffix('.part')
    temp.write_text(json.dumps(obj, indent=2, ensure_ascii=False, default=str, allow_nan=False), encoding='utf8')
    temp.replace(path)


def geometry(app, spec, case):
    g = spec['geometry']
    centers = spec['layouts'][case['layout']]
    config = Via3DConfig(top_copper_length_m=g['length_m'], bottom_copper_length_m=g['length_m'],
                         top_copper_width_m=g['width_m'], bottom_copper_width_m=g['width_m'],
                         top_copper_thickness_m=g['foil_m'], bottom_copper_thickness_m=g['foil_m'],
                         via_centers_m=centers, via_barrel_length_m=g['height_m'],
                         via_pitch_m=math.dist(*centers), via_finished_diameter_m=g['drill_m'],
                         via_plating_thickness_m=g['plating_m'],
                         copper_conductivity_s_per_m=spec['material']['sigma_s_m'])
    model = app.modeler
    model.model_units = 'mm'
    require(model.model_units == 'mm', 'unit mismatch')
    mat = require(app.materials.add_material('pm020_cu'), 'create Cu')
    mat.conductivity = config.copper_conductivity_s_per_m
    mat.permeability = 1
    mat.update()
    require(math.isclose(float(mat.conductivity.value), spec['material']['sigma_s_m']), 'sigma readback')
    length, width, height, thick = [g[k]*1000 for k in ('length_m','width_m','height_m','foil_m')]
    radius = 500*g['drill_m']
    outer = radius + 1000*g['plating_m']
    bodies = ['Top','Return']
    for name, z in zip(bodies, [height-thick,0]):
        require(model.create_box([0,-width/2,z],[length,width,thick],name=name,material='pm020_cu'), name)
    if case['landed']:
        require(model.create_box([0.5,-width/2,height/2-thick/2],[length-1,width,thick],
                                 name='Floating',material='pm020_cu'), 'reference plane')
    def cylinder(name, r, z, dz):
        require(model.create_cylinder('Z',[x,y,z],r,dz,num_sides=0,name=name,material='pm020_cu'), name)
        return name
    for index, (cx, cy) in enumerate(centers):
        x, y = cx*1000, cy*1000
        bodies.append(cylinder(f'Wall{index}',outer,thick,height-2*thick))
        if case['landed']:
            for side, z in enumerate([-thick,height]):
                bodies.append(cylinder(f'Pad{index}_{side}',g['pad_m']*500,z,thick))
            cut = cylinder(f'Clear{index}',g['antipad_m']*500,height/2-thick,2*thick)
            require(model.subtract('Floating',cut,keep_originals=False), 'antipad')
    require(model.unite(bodies), 'union')
    for index, (cx, cy) in enumerate(centers):
        x, y = cx*1000, cy*1000
        drill = cylinder(f'Drill{index}',radius,-2*thick,height+4*thick)
        require(model.subtract('Top',drill,keep_originals=False), 'through hole')
    solids = ['Top'] + (['Floating'] if case['landed'] else [])
    if case['hz']:
        # Only the x-min terminal pair may touch the region. The opposite end is open copper.
        padding = config.live_region_pad_mm()
        padding[0] = length/2
        region = require(model.create_region(pad_value=padding,pad_type='Absolute Offset',name='Region'), 'region')
        box = list(map(float,region.bounding_box))
        require(abs(box[0])<1e-6 and box[3]>length, 'x boundary isolation')
        require(app.eddy_effects_on(solids,enable_eddy_effects=True,enable_displacement_current=False),'eddy')
    faces = [model.get_faceid_from_position([0,0,z],assignment='Top') for z in [height-thick/2,thick/2]]
    require(all(faces),'terminal faces')
    require(len(set(faces))==2,'terminal identity')
    amp = f"{spec['current_peak_a']}A"
    one = require(app.assign_current([faces[0]],amplitude=amp,phase='0deg',solid=True,
                                     swap_direction=False,name='I_in'),'inlet')
    if case['hz']:
        other = app.assign_current([faces[1]],amplitude=amp,phase='0deg',solid=True,swap_direction=True,name='I_out')
        require(other,'outlet')
        from ansys.aedt.core.modules.boundary.maxwell_boundary import MatrixACMagnetic, SourceACMagnetic
        signal = SourceACMagnetic('I_in')
        require(app.assign_matrix(MatrixACMagnetic(signal_sources=[signal],matrix_name='Matrix1')), 'matrix')
    else:
        other = require(app.assign_sink([faces[1]],name='Sink_out'),'sink')
    mesh = spec['mesh_m'][case['mesh']]
    require(app.mesh.assign_length_mesh(solids,inside_selection=True,maximum_length=f'{mesh*1000:.12g}mm',
             maximum_elements=150000 if case['mesh']=='coarse' else 300000,name='CopperLength'),'mesh')
    return {'region_mm':box if case['hz'] else None,'face_ids':faces,'terminals':[dict(one.props),dict(other.props)],'solids':model.solid_names,
            'sigma':float(mat.conductivity.value),'centers_m':centers,'model_unit':model.model_units}


def export_fields(app, spec, case, folder, *, contours_only=False):
    field = app.ofieldsreporter
    sol = 'PM020 : LastAdaptive'
    opts = ['NAME:ExportOption','IncludePtInOutput:=',True,'RefCSName:=','Global',
            'PtInSI:=',True,'FieldInRefCS:=',True]
    freq = case['hz']
    variation = ['Freq:=',f'{freq}Hz','Phase:=','0deg'] if freq else []
    g = spec['geometry']
    width, thick, height, length = [g[k]*1000 for k in ('width_m','foil_m','height_m','length_m')]
    def grid(label, qty, lo, hi, counts, component=None):
        step = [(b-a)/n if b>a else 1 for a,b,n in zip(lo,hi,counts)]
        def mm(vals):
            return [f'{x:.12g}mm' for x in vals]
        start = [a+d/2 if b>a else a for a,b,d in zip(lo,hi,step)]
        stop = [b-d/2 if b>a else b for a,b,d in zip(lo,hi,step)]
        for phase in ([0,90] if freq else [0]):
            field.CalcStack('clear')
            field.EnterQty(qty)
            if freq:
                field.EnterScalar(math.radians(phase))
                field.CalcOp('AtPhase')
            if component:
                field.CalcOp(component)
            path = folder/f'{label}_{phase}.fld'
            field.ExportOnGrid(str(path),mm(start),mm(stop),mm(step),sol,variation,opts,
                               'Cartesian',['0mm','0mm','0mm'],False)
            require(path.stat().st_size>100, 'empty field '+label)
    if freq:
        # Counterclockwise (+z) H circulation. The plane stays below the floating layer.
        for index,(cx,cy) in enumerate(spec['layouts'][case['layout']]):
            x,y,z = cx*1000,cy*1000,height*0.375
            for radius in (0.26,0.38):
                prefix = f'loop{index}_{round(radius*1000)}_'
                for side, shift in [('lo',-radius),('hi',radius)]:
                    grid(prefix+'x'+side,'H',[x-radius,y+shift,z],[x+radius,y+shift,z],[256,1,1],'ScalarX')
                    grid(prefix+'y'+side,'H',[x+shift,y-radius,z],[x+shift,y+radius,z],[1,256,1],'ScalarY')
    if contours_only:
        return
    for name,z in [('in',height-thick),('out',0)]:
        grid(name,'J',[0.01,-width/2,z],[0.01,width/2,z+thick],[1,300,20],'ScalarX')
        grid('end_'+name,'J',[length-0.1,-width/2,z],[length-0.1,width/2,z+thick],[1,300,20],'ScalarX')
    for i,(cx,cy) in enumerate(spec['layouts'][case['layout']]):
        x,y = cx*1000,cy*1000
        r = (g['drill_m']/2+g['plating_m'])*1000
        grid('via'+str(i),'J',[x-r,y-r,height/2],[x+r,y+r,height/2],[160,160,1],'ScalarZ')
    grid('J','J',[0,-width/2,height-thick/2],[length,width/2,height-thick/2],[240,60,1])
    if freq:
        grid('B','B',[0,-width/2,height*0.7],[length,width/2,height*0.7],[240,60,1])
    else:
        grid('Vin','Voltage',[0,-width/2,height-thick],[0,width/2,height],[1,30,4])
        grid('Vout','Voltage',[0,-width/2,0],[0,width/2,thick],[1,30,4])


def extract(app, spec, case, folder):
    freq = case['hz']
    errors = {}
    def capture(name, action):
        try:
            action()
        except Exception as exc:
            errors[name] = repr(exc)
            print(name,exc,flush=True)
    capture('conv',lambda:app.odesign.ExportConvergence('PM020','',str(folder/'mesh.conv'),True))
    if freq:
        capture('matrix',lambda:app.export_matrix('Matrix1',folder/'Z.txt',setup='PM020',is_format_default=False,
                                                   width=26,precision=14,is_exponential=True))
        def report():
            data = app.post.get_solution_data(expressions='SolidLoss',setup_sweep_name='PM020 : LastAdaptive',
                                               report_category='AC Magnetic')
            xs,ys = data.get_expression_data(expression='SolidLoss',formula='real',convert_to_SI=True)
            save(folder/'solid.json',{'axis':list(map(float,xs)),'loss_w':list(map(float,ys))})
        capture('SolidLoss',report)
    def volume(name):
        field = app.ofieldsreporter
        field.CalcStack('clear')
        field.EnterQty('OhmicLoss')
        field.EnterVol(name)
        field.CalcOp('Integrate')
        var = ['Freq:=',f'{freq}Hz','Phase:=','0deg'] if freq else []
        field.CalculatorWrite(str(folder/(name+'.loss')),['Solution:=','PM020 : LastAdaptive'],var)
    for solid in (['Top','Floating'] if case['landed'] else ['Top']):
        capture(solid,lambda:volume(solid))
    capture('grids',lambda:export_fields(app,spec,case,folder))
    save(folder/'extraction.json',errors)


def solve(folder):
    job = json.loads((folder/'job.json').read_text(encoding='utf8'))
    spec,case = job['spec'],job['case']
    require(folder.is_absolute() and str(folder).isascii(),'ASCII stage required')
    require(version('pyaedt')==spec['solver']['pyaedt'],'PyAEDT version')
    running = subprocess.check_output(['tasklist','/FI','IMAGENAME eq ansysedt.exe','/NH'],timeout=10)
    if b'ansysedt.exe' in running.lower():
        raise BlockingIOError('existing AEDT session')
    import ctypes
    memory = (ctypes.c_uint64*8)()
    memory[0] = 64
    require(ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)), 'memory check')
    if memory[2] < spec['budget']['min_free_gib']*2**30 or shutil.disk_usage(folder).free<20*2**30:
        raise BlockingIOError('resource gate: available RAM or drive space')
    from ansys.aedt.core import Maxwell3d
    path = folder/'Coupon.aedt'
    require(not path.exists(), 'fresh stage required')
    ac = bool(case['hz'])
    kind = 'EddyCurrent' if ac else 'DC Conduction'
    app = Maxwell3d(project=str(path),design='Terminal',solution_type=kind,version=spec['solver']['aedt'],
                    non_graphical=True,new_desktop=True,close_on_exit=True)
    try:
        print('session',app.desktop_class.aedt_process_id,app.solution_type,flush=True)
        info = geometry(app,spec,case)
        setup = require(app.create_setup(name='PM020',setup_type=kind),'setup')
        values = {'MaximumPasses':spec['budget']['max_passes'],'MinimumPasses':2,
                  'MinimumConvergedPasses':1,'PercentError':spec['limits']['energy_pct']}
        if ac:
            values.update(Frequency=f"{case['hz']}Hz",SolveMatrixAtLast=True)
        setup.props.update(values)
        require(setup.update(),'setup update')
        info.update(setup=dict(setup.props),pid=app.desktop_class.aedt_process_id,
                    aedt=app.desktop_class.aedt_version_id,solution_type=app.solution_type,free_bytes=memory[2])
        save(folder/'readback.json',info)
        require(app.save_project(),'save')
        start = time.monotonic()
        print('analyze',case,flush=True)
        ok = app.analyze(setup='PM020',blocking=True,cores=spec['solver']['cores'])
        # In PyAEDT 1.9 the generic report used by is_solved is absent for DC Conduction.
        # Verify the native adaptive solution and require successful DC field exports downstream.
        sweeps = list(app.existing_analysis_sweeps)
        solved = bool(setup.is_solved) if ac else 'PM020 : LastAdaptive' in sweeps
        save(folder/'solve.json',{'analyze':bool(ok),'is_solved':solved,'s':time.monotonic()-start,
                                  'sweeps':sweeps,'messages':list(app.odesktop.GetMessages('','',1))[-14:]})
        require(ok and solved,'solver did not complete')
        require(app.save_project(),'save after solve')
        extract(app,spec,case,folder)
    finally:
        app.release_desktop(close_projects=True,close_desktop=True)


if __name__ == '__main__':
    solve(Path(sys.argv[1]).resolve())
