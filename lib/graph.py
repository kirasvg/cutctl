"""Experimental CPU graph: grade -> transform -> grain, with explicit barriers.

Not a GPU renderer or a replacement for the reference FX registry. Grade's linear
case reassociates float32 arithmetic; transform retains Pillow's uint8 bilinear
barrier; grain retains the exact seeded half-grid sequence and 2x2 expansion.
"""
import copy
from dataclasses import dataclass
import math

import numpy as np
from PIL import Image

from . import fx
from .ease import Ctx, val

KINDS=('grade','transform','grain')
_NOISE=None
LIMITS={'grade':{'exposure':(0,4,1),'contrast':(0,2,1),'saturation':(0,2,1),'gamma':(.5,2,1),'warm':(-.1,.1,0),'teal':(-.1,.1,0)},
        'transform':{'zoom':(.5,2,1),'rotate':(-360,360,0),'x':(-1,1,0),'y':(-1,1,0)},'grain':{'amount':(0,.15,.035)}}


def clear_cache():
    global _NOISE
    _NOISE=None


@dataclass(frozen=True)
class Node:
    kind: str
    parameters: dict


class Graph:
    def __init__(self,effects):
        effects=effects or []
        kinds=[p.get('type') for p in effects]
        if any(k not in KINDS for k in kinds) or len(set(kinds))!=len(kinds) or kinds!=sorted(kinds,key=KINDS.index):
            raise ValueError('graph supports at most one each, in grade -> transform -> grain order')
        for p in effects:
            unknown=set(p)-fx.PARAMS[p['type']]-fx.COMMON
            if unknown:raise ValueError('graph unsupported parameters: '+str(sorted(unknown)))
        def reactive(value):
            if isinstance(value,dict):return 'audio' in value or any(reactive(v) for v in value.values())
            if isinstance(value,list):return any(reactive(v) for v in value)
            return False
        if reactive(effects):raise ValueError('graph reactive audio values are outside this experiment')
        self.nodes=tuple(Node(p['type'],copy.deepcopy(p)) for p in effects)

    @staticmethod
    def resolved(node,c):
        values={}
        for key,(lo,hi,default) in LIMITS[node.kind].items():
            value=val(node.parameters.get(key),c,default)
            if not isinstance(value,(int,float,np.number)) or not math.isfinite(value) or not lo<=value<=hi:
                raise ValueError('graph %s.%s outside [%s,%s]'%(node.kind,key,lo,hi))
            values[key]=value
        return values

    def validate(self,c):
        for node in self.nodes:
            p=node.parameters
            if p.get('from_frame',0)<=c.i<p.get('to_frame',10**9):
                self.resolved(node,c.local(c.i-p.get('from_frame',0),min(c.n,p.get('to_frame',c.n))-p.get('from_frame',0)))

    def run(self,x,c):
        if x.dtype!=np.float32 or x.shape!=(c.H,c.W,3) or c.H%2 or c.W%2:
            raise ValueError('graph needs even HxWx3 float32 frames matching the context')
        for node in self.nodes:
            p=node.parameters
            if c.i<p.get('from_frame',0) or c.i>=p.get('to_frame',10**9):continue
            local=c.local(c.i-p.get('from_frame',0),min(c.n,p.get('to_frame',c.n))-p.get('from_frame',0))
            p=self.resolved(node,local)
            if node.kind=='grade':x=self.grade(x,p,local)
            elif node.kind=='transform':x=self.transform(x,p,local)
            else:x=self.grain(x,p,local)
        return x

    @staticmethod
    def grade(x,p,c):
        exposure=val(p.get('exposure'),c,1);gamma=val(p.get('gamma'),c,1)
        contrast=val(p.get('contrast'),c,1);sat=val(p.get('saturation'),c,1)
        warm=val(p.get('warm'),c,0);teal=val(p.get('teal'),c,0)
        if warm or teal:
            if gamma!=1:
                out=x*np.float32(exposure);np.clip(out,0,None,out=out);np.power(out,np.float32(gamma),out=out)
                out*=np.float32(contrast)
            else:out=x*np.float32(exposure*contrast)
            out+=np.float32(.5*(1-contrast))
            l=out @ fx.LUMA
            if sat!=1:
                out*=np.float32(sat);out+=(l*np.float32(1-sat))[...,None]
            lc=np.clip(l,0,1);shadow=(1-lc)**2;light=lc*lc
            for ch,(a,b) in enumerate(zip((-teal,teal*.25,teal),(warm,warm*.35,-warm))):
                if a or b:out[...,ch]+=shadow*np.float32(a)+light*np.float32(b)
            return np.clip(out,0,1,out=out)
        if gamma!=1:
            x=x*np.float32(exposure);np.clip(x,0,None,out=x);np.power(x,np.float32(gamma),out=x);exposure=1
        coefficient=exposure*contrast
        out=x*np.float32(coefficient*sat)
        if sat!=1:
            l=x @ fx.LUMA;l*=np.float32(coefficient*(1-sat));out+=l[...,None]
        out+=np.float32(.5*(1-contrast))
        return np.clip(out,0,1,out=out)

    @staticmethod
    def transform(x,p,c):
        zoom=val(p.get('zoom'),c,1);rot=val(p.get('rotate'),c,0)
        dx=val(p.get('x'),c,0)*c.W;dy=val(p.get('y'),c,0)*c.H
        if zoom==1 and rot==0 and dx==0 and dy==0:return x
        a=math.radians(rot);ca,sa=math.cos(a)/zoom,math.sin(a)/zoom
        ox,oy=c.W/2+dx,c.H/2+dy
        coefficients=(ca,sa,c.W/2-ca*ox-sa*oy,-sa,ca,c.H/2+sa*ox-ca*oy)
        # Same round/clip/quantization as fx.to_u8, fewer intermediate arrays.
        pixels=np.empty_like(x);np.clip(x,0,1,out=pixels);pixels*=255;pixels+=.5
        image=Image.fromarray(pixels.astype(np.uint8)).transform((c.W,c.H),Image.AFFINE,coefficients,resample=Image.BILINEAR)
        return np.asarray(image,np.float32)/255

    def grain(self,x,p,c):
        global _NOISE
        key=(c.H,c.W,c.seed);bank=_NOISE
        if bank is None or bank[0]!=key:
            rng=np.random.RandomState(c.seed+3)
            bank=(key,[rng.standard_normal((c.H//2+1,c.W//2+1)).astype(np.float32) for _ in range(8)])
            _NOISE=bank  # One complete shape/seed bank; no unbounded graph cache.
        noise=bank[1][c.g%8][:c.H//2,:c.W//2]*np.float32(val(p.get('amount'),c,.035))
        out=x.copy();out.reshape(c.H//2,2,c.W//2,2,3)[:]+=noise[:,None,:,None,None]
        return np.clip(out,0,1,out=out)


def apply(effects,x,c,state):
    if '_graph_executor' not in state:state['_graph_executor']=Graph(effects)
    return state['_graph_executor'].run(x,c)


def check(edit,indices=None):
    """Refuse unsupported selected shots before output/revision creation."""
    indices=range(len(edit['shots'])) if indices is None else indices
    allowed={'name','note','id','source','in_s','frames','beats','speed','hold','reverse','focus','flip','mirror','interpolation','_source_frames','_nominal_frames','background','fx','post','layers','keep_audio'}
    starts=[];at=0
    for shot in edit['shots']:starts.append(at);at+=shot['frames']
    for k in indices:
        shot=edit['shots'][k]
        if set(shot)-allowed:raise ValueError('graph unsupported shot features in '+shot['name']+': '+str(sorted(set(shot)-allowed)))
        # Enforce ordering across FX and post; native layers remain between the stages.
        compiled=Graph(shot.get('fx',[])+shot.get('post',[]))
        for frame in range(shot['frames']):
            canvas=edit.get('canvas',{'width':2,'height':2,'fps':25})
            compiled.validate(Ctx(frame,shot['frames'],starts[k]+frame,canvas['fps'],edit.get('_beat'),canvas['width'],canvas['height'],edit.get('seed',1)))
        if set(shot.get('background',{}))-{'color','gradient'}:raise ValueError('graph supports only flat/gradient backgrounds')
        for layer in shot.get('layers',[]):
            if layer.get('type') not in ('text','rect') or layer.get('behind_subject') or layer.get('fx') or 'track' in layer or layer.get('at')=='auto' or isinstance(layer.get('at'),dict) or layer.get('color')=='auto':
                raise ValueError('graph supports ordinary CPU text/rect layers only (no mattes/analysis/layer FX)')
    return {'schema':'studio.graph/0.1','backend':'cpu-float32-experiment','order':list(KINDS),'uint8_max_error_limit':1,'uint8_mean_error_limit':.05,'default':False,'parameter_limits':LIMITS,
            'scope':'selected shot FX/post only; native decode, layers, audio and encoding retained; bounded one-shape/seed grain bank'}
