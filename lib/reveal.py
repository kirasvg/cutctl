"""Threshold maps shared by luma, ink, burn and person transitions."""
from functools import lru_cache
import hashlib
import json
import math

import numpy as np
from PIL import Image, ImageFilter

from .ease import val
from . import stylize


def salt(spec,c):
    if "seed" in spec:
        return round(val(spec["seed"],c))
    data={k:v for k,v in spec.items() if not k.startswith("_")}
    return int(hashlib.sha256(json.dumps([data,spec.get("_instance")],sort_keys=True).encode()).hexdigest()[:8],16)


@lru_cache(maxsize=24)
def noise(w,h,scale,seed):
    rng=np.random.RandomState(seed%(2**32))
    small=np.uint8(rng.uniform(0,256,(max(2,scale),max(2,round(scale*w/h)))))
    im=Image.fromarray(small).resize((w,h),Image.BICUBIC)
    a=np.asarray(im,np.float32)/255
    return a


def field(spec,a,b,c):
    h,w=a.shape[:2]
    yy,xx=np.mgrid[0:h,0:w].astype(np.float32)
    kind=spec["type"]
    mp=spec.get("map","a")
    if kind=="subject":
        mask=spec.get("_matte")
        if mask is None:
            raise ValueError("subject transition requires the selected shot's person matte")
        # Small-grid chamfer distance bounds both memory and dilation cost.
        small=mask.convert("L").resize((max(2,w//32),max(2,h//32)),Image.BILINEAR)
        filled=np.asarray(small)>20
        result=np.where(filled,0.,1.).astype(np.float32)
        steps=max(small.size)
        for i in range(1,steps+1):
            if filled.all():
                break
            small=small.filter(ImageFilter.MaxFilter(3))
            filled=np.asarray(small)>20
            result=np.minimum(result,np.where(filled,i/steps,1.))
        result=np.asarray(Image.fromarray(result).resize((w,h),Image.BILINEAR))
        return np.clip(result/max(.01,val(spec.get("grow"),c,1)),0,1)
    if kind=="ink":
        at=val(spec.get("at"),c,[.5,.5])
        radial=np.hypot((xx/w-at[0])*w/h,yy/h-at[1])
        n=noise(w,h,9,salt(spec,c)^c.seed)
        f=radial+.30*(n-.5)+.07*np.sin(np.arctan2(yy/h-at[1],xx/w-at[0])*9)
        return np.clip((f-f.min())/max(float(f.max()-f.min()),1e-6),0,1)
    if kind=="burn" or (isinstance(mp,str) and mp in ("a","b")):
        return 1-stylize.luminance(b if mp=="b" and kind!="burn" else a)
    if "file" in mp:
        return stylize.image_map(mp["file"],w,h)
    if "radial" in mp:
        cx,cy=val(mp["radial"],c)
        f=np.hypot((xx/w-cx)*w/h,yy/h-cy)
    elif "linear" in mp:
        angle=math.radians(val(mp["linear"],c))
        f=xx/w*math.cos(angle)+yy/h*math.sin(angle)
    else:
        return noise(w,h,max(2,round(val(mp.get("noise"),c,3))),salt(mp,c)^c.seed)
    return (f-f.min())/max(float(f.max()-f.min()),1e-6)


def apply(a,b,p,spec):
    from .fx import color
    if p<=0:
        return a
    if p>=1:
        return b
    c=spec["_context"]
    f=field(spec,a,b,c)
    if spec.get("invert"):
        f=1-f
    softness=max(1e-5,val(spec.get("softness"),c,.08))
    threshold=p*(1+softness*2)-softness
    m=np.clip((threshold-f)/softness+.5,0,1)
    out=a*(1-m[...,None])+b*m[...,None]
    edge=spec.get("edge") or ({"color":"#ffad41","width":.018,"glow":.4} if spec["type"]=="burn" else {})
    if edge:
        width=max(1e-5,val(edge.get("width"),c,.015))
        e=np.clip(1-np.abs(f-threshold)/width,0,1)
        if edge.get("glow"):
            radius=max(.5,width*c.W*.35)
            im=Image.fromarray(np.uint8(e*255)).filter(ImageFilter.GaussianBlur(radius))
            e=np.maximum(e,np.asarray(im,np.float32)/255*val(edge["glow"],c))
        tint=color(edge.get("color","#ffffff"))
        out=out*(1-e[...,None])+tint*e[...,None]
    return out
