"""Native AC two-port, two series primary turns and two parallel secondary foils."""
from __future__ import annotations

import cmath
import math

from planarmag.experiments.winding_spec import Winding
from planarmag.solvers.maxwell.conduction import native_project, solve_adaptive
from planarmag.solvers.maxwell.terminal import require, save

SETUP = 'PM020'
SOLUTION = SETUP+' : LastAdaptive'
COPPER = 'spps_copper'
CORE = 'spps_linear'
DIELECTRIC = 'spps_dielectric'


def materials(app, w, sigma):
    cards = {}
    for name,values in [(COPPER, {'conductivity':sigma, 'permeability':1}),
                        (CORE, {'conductivity':0, 'permeability':w.linear_mu_r}),
                        (DIELECTRIC, {'conductivity':0, 'permittivity':w.dielectric_er})]:
        card = require(app.materials.add_material(name), name)
        for prop,value in values.items():
            setattr(card,prop,value)
        card.update()
        cards[name] = {prop:float(getattr(card,prop).value) for prop in values}
        require(cards[name]==values, 'material readback '+name)
    return cards


def build(app, spec, case, w):
    from ansys.aedt.core.modules.boundary.maxwell_boundary import MatrixACMagnetic, SourceACMagnetic

    m = app.modeler
    m.model_units = 'mm'
    core = w.core_spec()
    cards = materials(app,w,spec['material']['sigma_s_m'])
    x,y = 500*w.outer_x_m,500*w.outer_y_m
    hx,hy = 500*w.bore_x_m,500*w.bore_y_m
    foil,ins,lead = 1000*w.foil_m,1000*w.dielectric_m,1000*w.lead_extension_m
    z0 = {n:1000*z-foil/2 for n,z in w.layer_z_m.items()}
    slot = 500*w.slot_m
    via_r = 500*w.via_bore_m
    wall_r = via_r+1000*w.via_plating_m

    def box(name,x0,x1,y0,y1,z,dz,material=COPPER):
        start = [round(a,9) for a in (x0,y0,z)]
        size = [round(a,9) for a in (x1-x0,y1-y0,dz)]
        return require(m.create_box(start,size,name=name,material=material),name).name

    def cylinder(name,cx,cy,r,z,h):
        return require(m.create_cylinder('Z',[cx,cy,round(z,9)],r,round(h,9),
                                         name=name,material=COPPER),name).name

    def remove(part,tools):
        require(m.subtract(part,tools,keep_originals=False),'subtract from '+part)

    def bore(part,z,thickness):
        remove(part,box(part+'_window',-hx,hx,-hy,hy,z-foil,thickness+2*foil,'vacuum'))

    # Two yokes, two shared return legs and one gapped winding post.
    ex,ey = 500*core.core_outer_x_m,500*core.core_outer_y_m
    px,py = 500*core.center_leg_x_m,500*core.center_leg_y_m
    h,d = 500*w.window_height_m,1000*w.yoke_m
    leg,gap = 1000*w.return_leg_m,1000*w.gap_m
    for name,z in [('YokeTop',h),('YokeBase',-h-d)]:
        box(name,-ex,ex,-ey,ey,z,d,CORE)
        m[name].transparency = .8
    for name,start in [('ReturnLeft',-ex),('ReturnRight',ex-leg)]:
        box(name,start,start+leg,-ey,ey,-h,2*h,CORE)
    app['gap'] = f'{gap:.12g}mm'
    for name,start in [('PostTop','gap/2'),('PostBase',-h)]:
        require(m.create_box([-px,-py,start],[2*px,2*py,f'{h:.12g}mm-gap/2'],
                             name=name,material=CORE),name)
    require(m.create_box([-px,-py,'-gap/2'],[2*px,2*py,'gap'],name='Gap',material='vacuum'),'Gap')

    parts = {'P':[], 'S':[]}
    for layer,z in z0.items():
        p = layer.startswith('P')
        end = y if p else y+lead/2
        plate = box(layer,-x,x,-y,end,z,foil)
        bore(plate,z,foil)
        # P1 right bank to P2 left bank. At x=0 the series barrel lies between both slots.
        center = {'P1':-.30*hx, 'P2':.30*hx}.get(layer,0.)
        ymin,ymax = (-y-foil,0.) if p else (0.,end+foil)
        remove(plate,box(layer+'_slot',center-slot,center+slot,ymin,ymax,z-foil,3*foil,'vacuum'))
        parts[layer[0]].append(plate)
    # The two return cuts are in the right-hand leads, with identical ZX normals.
    parts['P'].extend([
        box('Lead1',-.75*x,-.25*x,-y-lead/2,-y,z0['P1'],foil),
        box('Lead2',.25*x,.75*x,-y-lead,-y,z0['P2'],foil),
        box('BridgeP',-.75*x,.75*x,-y-lead,-y-lead/2,z0['P1'],foil)])
    parts['S'].append(box('BridgeS',-x,x,y+lead/2,y+lead,z0['S1'],foil))
    vias = [('Series',0.,-(hy+y)/2,'P1','P2'), ('Close',.5*x,-y-.75*lead,'P1','P2'),
            ('SLeft',-.5*x,y+.25*lead,'S1','S2'), ('SRight',.5*x,y+.25*lead,'S1','S2')]
    for name,cx,cy,upper,lower in vias:
        z = z0[lower]+foil
        parts[upper[0]].append(cylinder(name,cx,cy,wall_r,z,z0[upper]-z))
    for winding,objects in parts.items():
        require(m.unite(objects),'union '+winding)
        body = m[objects[0]]
        body.name = winding
        body.color = (206,93,32) if winding=='P' else (23,123,161)
    for name,cx,cy,upper,lower in vias:
        z = z0[lower]-foil/2
        remove(upper[0],cylinder('Hole'+name,cx,cy,via_r,z,z0[upper]+1.5*foil-z))
    for index,lower in enumerate(('P1','P2','S2'),1):
        z = z0[lower]+foil
        sheet = box('Dielectric'+str(index),-x,x,-y,y,z,ins,DIELECTRIC)
        bore(sheet,z,ins)
        if lower=='P2':
            remove(sheet,cylinder('CoreDrill',0.,-(hy+y)/2,wall_r,z-foil,ins+2*foil))
        m[sheet].transparency = .85

    # Each cut crosses one conductor only. The upper S lead carries both branches here.
    cuts = [([.25*x,-y-.25*lead,z0['P2']],.5*x),
            ([slot,y+.375*lead,z0['S1']],x-slot)]
    terminals = []
    for port,phasor,(origin,width) in zip(w.ports,w.currents,cuts):
        require(m.create_rectangle('ZX',origin,[foil,width],name='Cut_'+port),port+' sheet')
        current = app.assign_current('Cut_'+port,amplitude=f'{abs(phasor)*math.sqrt(2):.12g}A',
                    phase=f'{math.degrees(cmath.phase(phasor)):.12g}deg',solid=True,swap_direction=False,name=port)
        terminals.append(dict(require(current,port).props))
    require(m.create_region(pad_value=120),'region')
    require(app.eddy_effects_on(['P','S'],enable_eddy_effects=True,enable_displacement_current=False),'eddy')
    require(app.assign_matrix(MatrixACMagnetic(signal_sources=[SourceACMagnetic(p) for p in w.ports],
                                               matrix_name='Matrix1')),'two-port matrix')
    mesh = 1000*w.mesh_m[case['mesh']]
    for name,objs,size in [('GapLength',['Gap'],mesh/2),('ConductorLength',['P','S'],mesh)]:
        require(app.mesh.assign_length_mesh(objs,inside_selection=True,maximum_length=f'{size:.12g}mm',
                                             maximum_elements=None,name=name),name)
    parts3d = {name: m[name].material_name for name in m.solid_names}
    return {'materials':cards, 'solids':parts3d,'model_unit':m.model_units,'ports':list(app.excitation_names),
            'terminals':terminals,'gap':str(app['gap']),'via_centers_mm':vias,'cuts_mm':cuts,
            'layer_center_m':w.layer_z_m,'mesh_m':mesh/1000}


def export(app,folder,w):
    app.odesign.ExportConvergence(SETUP,'',str(folder/'mesh.conv'),True)
    app.export_matrix('Matrix1',folder/'Z.txt',setup=SETUP,is_format_default=False,
                      width=26,precision=14,is_exponential=True)
    args = ['Freq:=',f'{w.frequency_hz}Hz','Phase:=','0deg']
    field = app.ofieldsreporter
    for name in ('P','S'):
        field.CalcStack('clear')
        field.EnterQty('OhmicLoss')
        field.EnterVol(name)
        field.CalcOp('Integrate')
        field.CalculatorWrite(str(folder/(name+'.loss')),['Solution:=',SOLUTION],args)
    data = app.post.get_solution_data(expressions='SolidLoss',setup_sweep_name=SOLUTION,report_category='AC Magnetic')
    xs,ys = data.get_expression_data(expression='SolidLoss',formula='real',convert_to_SI=True)
    save(folder/'solid.json',{'axis':list(map(float,xs)),'loss_w':list(map(float,ys))})
    options = ['NAME:ExportOption','IncludePtInOutput:=',True,'RefCSName:=','Global',
               'PtInSI:=',True,'FieldInRefCS:=',True]

    def grid(label,quantity,component,lo,hi,counts):
        step = [(b-a)/n if a!=b else 1e-3 for a,b,n in zip(lo,hi,counts)]
        start = [a+d/2 if b!=a else a for a,b,d in zip(lo,hi,step)]
        stop = [b-d/2 if b!=a else b for a,b,d in zip(lo,hi,step)]
        def mm(values):
            return [f'{value*1000:.12g}mm' for value in values]
        for phase in (0,90):
            field.CalcStack('clear')
            field.EnterQty(quantity)
            field.EnterScalar(math.radians(phase))
            field.CalcOp('AtPhase')
            if component:
                field.CalcOp(component)
            path = folder/f'{label}_{phase}.fld'
            field.ExportOnGrid(str(path),mm(start),mm(stop),mm(step),SOLUTION,args,options,
                               'Cartesian',['0mm','0mm','0mm'],False)
            require(path.stat().st_size>100,'empty field '+label)

    for layer,z in w.layer_z_m.items():
        for side,x0,x1 in [('L',-w.outer_x_m/2,-w.bore_x_m/2),('R',w.bore_x_m/2,w.outer_x_m/2)]:
            grid(layer+side,'J','ScalarY',[x0,0,z-w.foil_m/2],[x1,0,z+w.foil_m/2],[256,1,20])
    core = w.core_spec()
    px,py,h = core.center_leg_x_m/2,core.center_leg_y_m/2,core.half_height_m
    z = (w.window_height_m+w.gap_m)/4
    grid('post','B','ScalarZ',[-px,-py,z],[px,py,z],[100,80,1])
    grid('B','B',None,[-core.core_outer_x_m/2,0,-h],[core.core_outer_x_m/2,0,h],[240,1,120])
    names = [name for name in app.modeler.solid_names if name not in ('Region','Gap')]
    app.modeler.export_3d_model('SPPS',str(folder),'.step',assignment_to_export=names)
    require((folder/'SPPS.step').stat().st_size>10000,'STEP geometry')


def solve_winding(folder,spec,case):
    w = Winding.model_validate(case['winding'])
    require(case['hz']==w.frequency_hz,'frequency')
    with native_project(folder,spec,'SPPS.aedt','SinglePost','EddyCurrent') as (app,free):
        info = build(app,spec,case,w)
        solve_adaptive(app,folder,spec,case,info,free)
        # AEDT validates the full design, including a solution setup created by solve_adaptive.
        require(app.validate_simple(log_file=folder/'validate.log'),'SPPS design validation')
        export(app,folder,w)
