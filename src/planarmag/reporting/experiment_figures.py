"""Shared scales for comparable terminal sections and the R1.6K window."""
from __future__ import annotations

import math
from collections import defaultdict

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Circle
import numpy as np

from planarmag.experiments.terminal_checks import field,read


def plot_fields(output, dest, spec, rows):
    groups = defaultdict(list)
    for row in rows:
        if 'R_ohm' in row:
            c = row['case']
            groups[(c['landed'],c['hz'],c['mesh'])].append(row)
    paths = []
    for (landed,hz,mesh),group in sorted(groups.items()):
        # One trace per layout. Replicate statistics and all raw fields are separately exported.
        first = {}
        for item in group:
            first.setdefault(item['case']['layout'],item)
        for page in range(0,len(first),4):
            subset = list(first.values())[page:page+4]
            ac = bool(hz)
            fields = ['J','B'] if ac else ['J']
            kind = 'landed' if landed else 'bare'
            name = f'{kind}_{hz}_{mesh}_{page//4+1}.png'
            fig,axes = plt.subplots(len(subset),len(fields),squeeze=False,
                                    figsize=(6.5*len(fields),2.35*len(subset)+.85),layout='constrained')
            fig.suptitle(f'{kind}   |   {hz:g} Hz   |   {mesh}   |   x = 0: top in / bottom out; arrows at 0 deg',size=11)
            for col,key in enumerate(fields):
                maps = []
                for r in subset:
                    pos, vector = field(output/r['source'],key,14400,ac)
                    pos = pos.reshape(240,60,3)*1e3
                    vector = vector.reshape(240,60,3)/(math.sqrt(2) if ac else 1)
                    if not np.all(np.diff(pos[:,0,0])>0) or not np.all(np.diff(pos[0,:,1])>0):
                        raise ValueError('grid indexing changed')
                    scale = 1e-6 if key=='J' else 1e3
                    maps.append((pos,vector,np.linalg.norm(vector,axis=2)*scale))
                vmax = max(m.max() for _,_,m in maps)
                for i,(item,(pos,v,m)) in enumerate(zip(subset,maps)):
                    ax = axes[i,col]
                    im = ax.pcolormesh(pos[:,:,0],pos[:,:,1],m,shading='nearest',vmin=0,vmax=vmax,
                                       cmap='inferno' if key=='J' else 'viridis',rasterized=True)
                    if key=='J':
                        # This is an in-plane projection of measured phasors. Downward currents use the via cut.
                        sl = (slice(4,None,10),slice(5,None,10))
                        xy = v[sl][:,:,:2].real
                        lengths = np.linalg.norm(xy,axis=2)
                        unit = xy/np.maximum(lengths[:,:,None],.03*np.max(lengths))
                        ax.quiver(pos[sl][:,:,0],pos[sl][:,:,1],unit[:,:,0],unit[:,:,1],
                                  angles='xy',scale_units='xy',scale=3.5,color='white',width=.0026,alpha=.85)
                    layout = item['case']['layout']
                    for cx,cy in spec['layouts'][layout]:
                        ax.add_patch(Circle((cx*1e3,cy*1e3),spec['geometry']['drill_m']*500,
                                            fill=False,edgecolor='white',linewidth=.65))
                    via = [abs(complex(*pair)) for pair in item['via_a']]
                    caption = f'I down = {via[0]:.4f}, {via[1]:.4f} A' if key=='J' else 'z = 0.70 h'
                    verdict = 'electrical ' + item['state']
                    if key == 'J' and 'peak_state' in item:
                        verdict = 'J peak ' + item['peak_state']
                    ax.set_title(f'{layout}   |   {caption}   |   {verdict}', fontsize=9)
                    ax.set_aspect('equal')
                    ax.set_ylabel('y (mm)')
                    if i==len(subset)-1:
                        ax.set_xlabel('x (mm)')
                label = ('Top mid-foil J (A/mm²)' if key=='J' else 'B (mT)')+(' RMS' if ac else ' DC')
                fig.colorbar(im,ax=list(axes[:,col]),label=label,shrink=.85,pad=.02)
            fig.savefig(dest/name,dpi=185)
            plt.close(fig)
            paths.append(name)
    return paths


def plot_current_paths(dest, rows, spec):
    """Projected path with measured section phasors. The projections are not interpolated streamlines."""
    from matplotlib.patches import Rectangle

    paths = []
    geom = spec['geometry']
    length = geom['length_m']*1000
    height = geom['height_m']*1000
    for landed in (False,True):
        selected = {}
        for row in rows:
            c = row['case']
            if 'via_a' in row and c['landed']==landed and c['mesh']=='fine' and ('rim' in spec or c['hz']==100000):
                selected.setdefault((c['layout'], c['hz']),row)
        if not selected:
            continue
        for index,((layout,hz),item) in enumerate(selected.items()):
            variant = 'landed' if landed else 'bare'
            centers = spec['layouts'][layout]
            fig,axes = plt.subplots(1,2,figsize=(10,3.1),layout='constrained',
                                    gridspec_kw={'width_ratios':[1.45,1]})
            fig.suptitle(f'{variant}  /  {layout}  /  {hz/1000:g} kHz  /  RMS phasors, A  /  electrical {item["state"]}',size=11)
            for i,(ax,coord,title) in enumerate(zip(axes,[0,1],['x–z   |   current reference','y–z   |   via positions'])):
                width = length if i==0 else geom['width_m']*1000
                left = 0 if i==0 else -width/2
                places = [c[coord]*1000 for c in centers]
                thick = geom['foil_m'] * 1000
                for z in [0, height-thick]:
                    ax.add_patch(Rectangle((left,z),width,thick,color='#be7242'))
                if landed:
                    diameter = geom['pad_m'] * 1000
                    clearance = geom['antipad_m'] * 500
                    margin = 0 if i else .5
                    start = left + margin
                    for position in sorted(set(places)):
                        for z in [-thick, height]:
                            ax.add_patch(Rectangle((position - diameter/2, z), diameter, thick, color='#be7242'))
                        if position - clearance > start:
                            ax.hlines(height/2, start, position - clearance, color='#b3bac1', lw=2, linestyles='dashed')
                        start = position + clearance
                    ax.hlines(height/2, start, left + width - margin, color='#b3bac1', lw=2, linestyles='dashed')
                for j,position in enumerate(places):
                    if places[0]==places[1] and j==1:
                        continue
                    same = places[0]==places[1]
                    color = '#007e82' if same or j==0 else '#8059ae'
                    ax.annotate('',xy=(position,.03),xytext=(position,height-.03),
                                arrowprops={'arrowstyle':'-|>','lw':2,'color':color})
                    if same:
                        ax.text(position+.03*width,height*.65,'1 + 2',color=color,size=9)
                    else:
                        amp = complex(*item['via_a'][j])
                        off = -1 if position==min(places) else 1
                        caption = f'{j+1}   {abs(amp):.4f} A' + chr(10) + f'{np.angle(amp,deg=True):+.2f}°'
                        ax.text(position+off*width*.024,height*.68,caption,va='center',
                                ha='left' if off>0 else 'right',color=color,size=9)
                if i==0:
                    for z,key in [(height,'i_top_a'),(0,'i_bottom_a')]:
                        start,finish = (-width*.085,width*.19) if z else (width*.19,-width*.085)
                        ax.annotate('',xy=(finish,z),xytext=(start,z),arrowprops={'arrowstyle':'-|>','lw':2,'color':'#13497e'})
                        amp = complex(*item[key]) * (1 if z else -1)
                        ax.text(0,z+(.16 if z else -.25),f'{abs(amp):.4f} A  {np.angle(amp,deg=True):+.3f}°',color='#13497e',size=8)
                ax.set(xlim=(left-.12*width,left+1.05*width),ylim=(-.45,height+.45),xlabel='xy'[i]+' (mm)',ylabel='z (mm)')
                ax.set_title(title,size=9)
                ax.spines[['top','right']].set_visible(False)
            name = f'path_{variant}_{index+1}.png'
            fig.savefig(dest/name,dpi=170)
            plt.close(fig)
            paths.append(name)
    return paths


def plot_winding(output, dest, rows):
    paths = []
    for row in rows:
        if 'l_h' not in row:
            continue
        coordinates,values = field(output/row['source'],'B',240*120)
        section = coordinates.reshape(240,120,3)*1e3
        flux = np.linalg.norm(values,axis=1).reshape(240,120)*1e3/math.sqrt(2)
        fig,(ax,branches) = plt.subplots(1,2,figsize=(11,3.8),layout='constrained',
                                        gridspec_kw={'width_ratios':[1.65,1]})
        im = ax.pcolormesh(section[:,:,0],section[:,:,2],flux,cmap='viridis',shading='nearest')
        fig.colorbar(im,ax=ax,label='B RMS (mT)',shrink=.83)
        ax.set(aspect='equal',xlabel='x (mm)',ylabel='z (mm)',title='Field at y = 0')
        labels = ['S1','P1','P2','S2']
        for layer in labels:
            i = complex(*row['cuts'][layer]['signed_a'])
            branches.scatter(i.real,i.imag,c='#006b70' if layer.startswith('P') else '#b05317')
            branches.annotate(layer,(i.real,i.imag),xytext=(0,11 if layer.endswith('1') else -15),
                              textcoords='offset points',ha='center')
        branches.margins(x=.15,y=.21)
        branches.grid(alpha=.25)
        branches.set(xlabel='Re(I) RMS (A)',ylabel='Im(I) RMS (A)',title='Signed layer currents')
        fig.suptitle(f"SPPS   /   {row['case']['hz']/1e3:g} kHz   /   {row['case']['mesh']}   /   {row['state']}")
        name = 'winding_'+row['attempt']+'.png'
        fig.savefig(dest/name,dpi=175)
        plt.close(fig)
        paths.append(name)
    return paths


def plot_window(out, dest, row):
    directory = out/'analysis'/row['attempt']
    data = np.genfromtxt(directory/'cycles.csv',names=True,delimiter=',')
    t = 1e6*(data['time_s']-data['time_s'][0])
    fig,axes = plt.subplots(4,1,figsize=(11,8),layout='constrained')
    fig.suptitle(f"R1.6K  /  48 V hot start  /  {row['cycles']} cycles  /  {row['hz']/1e3:.3f} kHz  /  {row['state']}")
    for ax,names,label in zip(axes,[('Ir_A','Ip_A','Im_A'),('Ia_A','Ib_A'),('Vp_V','Va_V','Vb_V')],
                              ['Primary (A)','Secondary (A)','Winding (V)']):
        for name,color in zip(names,['#0b6770','#ca5917','#4e5c9a']):
            ax.plot(t,data[name],label=name.split('_')[0],lw=1.15,color=color)
        ax.set_xlim(0,2e6/row['hz'])
        ax.set_ylabel(label)
        ax.grid(alpha=.18)
        ax.legend(loc='center left',bbox_to_anchor=(1.005,.5),fontsize=9)
    axes[2].set_xlabel('First two cycles, time from opening edge (µs)')
    cycles = np.genfromtxt(directory/'per_cycle.csv',names=True,delimiter=',')
    for name,color in [('Pin_W','#0b6770'),('Pload_W','#ca5917')]:
        axes[3].plot(np.arange(1,row['cycles']+1),cycles[name],'.-',color=color,label=name.split('_')[0])
    axes[3].set_ylabel('Cycle mean (W)')
    axes[3].set_xlabel('Switching cycle')
    axes[3].legend(loc='center left',bbox_to_anchor=(1.005,.5))
    axes[3].grid(alpha=.18)
    path = dest/('plecs_'+row['attempt']+'.png')
    fig.savefig(path,dpi=160)
    plt.close(fig)
    harmonics = read(directory/'harmonics.json')
    for name,entry in harmonics.items():
        if not math.isclose(math.sqrt(np.mean(data[name]**2)),entry['fft_rms'],rel_tol=1e-9):
            raise ValueError('saved cycle data RMS mismatch '+name)
    return path.name
