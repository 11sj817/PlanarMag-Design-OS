"""Run using KiCad's bundled Python. Research fixture only, no CAM export."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pcbnew as pcb


def point(x,y):
    return pcb.VECTOR2I(pcb.FromMM(float(x)),pcb.FromMM(float(y)))


def generate(path,name,centers,g):
    board = pcb.BOARD()
    net = pcb.NETINFO_ITEM(board,'KELVIN_LOOP')
    board.Add(net)
    edges = [(95,90),(117,90),(117,104),(95,104)]
    for begin,end in zip(edges,edges[1:]+edges[:1]):
        seg = pcb.PCB_SHAPE(board)
        seg.SetShape(pcb.SHAPE_T_SEGMENT)
        seg.SetStart(point(*begin))
        seg.SetEnd(point(*end))
        seg.SetWidth(pcb.FromMM(.05))
        seg.SetLayer(pcb.Edge_Cuts)
        board.Add(seg)
    for x,y in centers:
        via = pcb.PCB_VIA(board)
        via.SetPosition(point(100+x*1000,97+y*1000))
        via.SetDrill(pcb.FromMM(1000*g['drill_m']))
        via.SetWidth(pcb.FromMM(1000*g['pad_m']))
        via.SetNet(net)
        board.Add(via)
    for k,(copper,mask,side) in enumerate([(pcb.F_Cu,pcb.F_Mask,'IN'),(pcb.B_Cu,pcb.B_Mask,'OUT')]):
        for x,label in [(97.5,'F'),(100,'S')]:
            fp = pcb.FOOTPRINT(board)
            fp.SetReference(label+str(k+1))
            fp.SetValue(label+'_'+side)
            fp.Reference().SetVisible(False)
            fp.Value().SetVisible(False)
            fp.SetPosition(point(x,97))
            fp.SetLayer(copper)
            contact = pcb.PAD(fp)
            fp.Add(contact)
            contact.SetNumber('1')
            contact.SetAttribute(pcb.PAD_ATTRIB_SMD)
            contact.SetShape(pcb.PAD_SHAPE_RECT)
            contact.SetSize(point(1.4,2.4))
            contact.SetPosition(point(x,97))
            layers = pcb.LSET()
            layers.AddLayer(copper)
            layers.AddLayer(mask)
            contact.SetLayerSet(layers)
            contact.SetNet(net)
            board.Add(fp)
        strip = pcb.PCB_TRACK(board)
        strip.SetLayer(copper)
        strip.SetStart(point(97.5,97))
        strip.SetEnd(point(100,97))
        strip.SetWidth(pcb.FromMM(1000*g['width_m']))
        strip.SetNet(net)
        board.Add(strip)
        # Keep the rectangular tail as a filled conductor beyond the last hole.
        # The only trace connects the force and sense pads at the reference plane.
        zone = pcb.ZONE(board)
        zone.SetLayer(copper)
        zone.SetNet(net)
        zone.SetPadConnection(pcb.ZONE_CONNECTION_FULL)
        zone.SetMinThickness(pcb.FromMM(.10))
        outline = zone.Outline()
        outline.NewOutline()
        for xx,yy in [(0,-.5),(1,-.5),(1,.5),(0,.5)]:
            corner = point(100+xx*g['length_m']*1000,97+yy*g['width_m']*1000)
            outline.Append(corner.x,corner.y)
        board.Add(zone)
    label = pcb.PCB_TEXT(board)
    label.SetText('R&D '+name.upper())
    label.SetTextSize(point(.8,.8))
    label.SetTextThickness(pcb.FromMM(.14))
    label.SetLayer(pcb.F_SilkS)
    label.SetPosition(point(106,93))
    board.Add(label)
    if not pcb.SaveBoard(str(path),board):
        raise RuntimeError('save')
    drc = path.with_suffix('.drc.json')
    result = subprocess.run([str(Path(sys.executable).with_name('kicad-cli.exe')),'pcb','drc',
                             '--refill-zones','--save-board','--exit-code-violations','--format','json',
                             '-o',str(drc),str(path)],timeout=90)
    report = json.loads(drc.read_text(encoding='utf8'))
    if result.returncode or report['violations'] or report['unconnected_items']:
        raise ValueError(f'DRC failed, see {drc}')
    checked = pcb.LoadBoard(str(path))
    if len(checked.Zones())!=2 or not all(zone.IsFilled() for zone in checked.Zones()):
        raise ValueError('two copper zones must persist')
    vias = [obj for obj in checked.GetTracks() if obj.GetClass()=='PCB_VIA']
    contacts = {fp.GetReference():[p.GetNetname() for p in fp.Pads()] for fp in checked.GetFootprints()}
    if len(vias)!=2 or contacts!={k:['KELVIN_LOOP'] for k in ['F1','S1','F2','S2']}:
        raise ValueError('saved board connectivity')
    actual = [(v.GetPosition().x,v.GetPosition().y) for v in vias]
    expected = [point(100+x*1000,97+y*1000) for x,y in centers]
    if sorted(actual)!=sorted((p.x,p.y) for p in expected):
        raise ValueError('saved hole positions')
    print(json.dumps({'sample':name,'pad_nets':contacts,'vias_nm':actual,'hardware':'NOT_RELEASED'}))


if __name__=='__main__':
    spec = json.loads(Path(sys.argv[1]).read_text(encoding='utf8'))
    out = Path(sys.argv[2])
    out.mkdir(exist_ok=False,parents=True)
    for layout,coords in spec['layouts'].items():
        generate(out/(layout+'.kicad_pcb'),layout,coords,spec['geometry'])
