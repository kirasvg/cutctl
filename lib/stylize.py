"""Deterministic colour, print and temporal treatments using numpy and Pillow."""
from collections import deque
from functools import lru_cache
import math

import numpy as np
from PIL import Image, ImageFilter

from .ease import val

LUMA = np.array([.2126, .7152, .0722], np.float32)


def luminance(x):
    return x @ LUMA


def edges(x, width=1):
    lum = luminance(x)
    if width > 1:
        im = Image.fromarray(np.uint8(np.clip(lum, 0, 1)*255))
        lum = np.asarray(im.filter(ImageFilter.GaussianBlur(width*.35)), np.float32)/255
    p = np.pad(lum, 1, mode="edge")
    gx = p[:-2,2:] + 2*p[1:-1,2:] + p[2:,2:] - p[:-2,:-2] - 2*p[1:-1,:-2] - p[2:,:-2]
    gy = p[2:,:-2] + 2*p[2:,1:-1] + p[2:,2:] - p[:-2,:-2] - 2*p[:-2,1:-1] - p[:-2,2:]
    return np.sqrt(gx*gx+gy*gy)/4


def bilinear(x, sx, sy):
    h,w = x.shape[:2]
    sx,sy = np.clip(sx,0,w-1), np.clip(sy,0,h-1)
    xx,yy = sx.astype(np.int32),sy.astype(np.int32)
    ax,ay = (sx-xx)[...,None],(sy-yy)[...,None]
    return ((x[yy,xx]*(1-ax)+x[yy,np.minimum(xx+1,w-1)]*ax)*(1-ay) +
            (x[np.minimum(yy+1,h-1),xx]*(1-ax)+x[np.minimum(yy+1,h-1),np.minimum(xx+1,w-1)]*ax)*ay).astype(np.float32)


@lru_cache(maxsize=12)
def image_map(file,w,h):
    with Image.open(file) as im:
        return np.asarray(im.convert("L").resize((w,h),Image.BILINEAR),np.float32)/255


def duotone(x,p,c,st):
    from .fx import color
    stops = np.asarray([color(s) for s in p.get("stops",["#160c24","#ff3b94","#fff1d6"])])
    t = np.clip(luminance(x),0,1)*(len(stops)-1)
    idx = np.minimum(t.astype(int),len(stops)-2)
    mix = (t-idx)[...,None]
    graded = stops[idx]*(1-mix)+stops[idx+1]*mix
    amount = val(p.get("amount"),c,1)
    return x*(1-amount)+graded*amount


def posterize(x,p,c,st):
    n = max(2, round(val(p.get("levels"),c,4)))-1
    if p.get("mode","rgb")=="luma":
        lum = luminance(x)
        q = np.round(lum*n)/n
        y = np.clip(x*q[...,None]/np.maximum(lum[...,None],1e-6),0,1)
    else:
        y = np.round(np.clip(x,0,1)*n)/n
    ink = val(p.get("ink"),c,0)
    if ink:
        y *= (1-np.clip(edges(x)*4*ink,0,1))[...,None]
    return y


def pixelate(x,p,c,st):
    n = max(1, round(val(p.get("size"),c,.04)*c.W))
    if n==1:
        return x
    h,w=x.shape[:2]
    ax,ay=val(p.get("at"),c,[0,0])
    ox,oy=round(ax*c.W)%n,round(ay*c.H)%n
    left,top=(n-ox)%n,(n-oy)%n
    pw,ph=math.ceil((w+left)/n)*n,math.ceil((h+top)/n)*n
    pad=np.pad(x,((top,ph-h-top),(left,pw-w-left),(0,0)),mode="edge")
    means=pad.reshape(ph//n,n,pw//n,n,3).mean(axis=(1,3))
    return np.repeat(np.repeat(means,n,0),n,1)[top:top+h,left:left+w]


def screen(lum,cell,angle,shape):
    h,w=lum.shape
    yy,xx=np.mgrid[0:h,0:w].astype(np.float32)
    a=math.radians(angle)
    u=(xx*math.cos(a)+yy*math.sin(a))/cell
    v=(-xx*math.sin(a)+yy*math.cos(a))/cell
    # Low-frequency sample sets the size of each mark while analytic edge coverage antialiases it.
    coords=np.stack((np.floor(u)+.5,np.floor(v)+.5),axis=-1)
    cx=(coords[...,0]*math.cos(a)-coords[...,1]*math.sin(a))*cell
    cy=(coords[...,0]*math.sin(a)+coords[...,1]*math.cos(a))*cell
    tone=1-bilinear(lum[...,None],cx,cy)[...,0]
    du,dv=(u%1-.5),(v%1-.5)
    if shape=="line":
        dist=np.abs(du); radius=tone/2
    elif shape=="square":
        dist=np.maximum(np.abs(du),np.abs(dv));radius=np.sqrt(tone)/2
    else:
        dist=np.sqrt(du*du+dv*dv);radius=np.sqrt(tone/np.pi)
    return np.clip((radius-dist)*cell+.5,0,1)


def halftone(x,p,c,st):
    from .fx import color
    cell=max(2,val(p.get("cell"),c,.016)*c.W)
    angle=val(p.get("angle"),c,22.5)
    if p.get("mode")=="cmyk":
        k=1-x.max(axis=2)
        colors=np.clip((1-x-k[...,None])/np.maximum(1-k[...,None],1e-6),0,1)
        out=np.ones_like(x)
        for channel,a in enumerate((15,75,0)):
            coverage=screen(1-colors[...,channel],cell,a+angle,p.get("shape","dot"))
            out[...,channel]*=1-coverage
        black=screen(1-k,cell,45+angle,p.get("shape","dot"))
        return out*(1-black[...,None])
    ink,paper=[color(k) for k in p.get("colors",["#171122","#fff0db"])]
    a=screen(luminance(x),cell,angle,p.get("shape","dot"))[...,None]
    return ink*a+paper*(1-a)


def sketch(x,p,c,st):
    from .fx import color
    width=max(.5,val(p.get("width"),c,.0015)*c.W)
    e=edges(x,width)
    threshold=val(p.get("threshold"),c,.10)
    coverage=np.clip((e-threshold)*10+.5,0,1)[...,None]
    paper=color(p.get("paper","#fff3df"));ink=color(p.get("color","#1b1522"))
    y=paper*(1-coverage)+ink*coverage
    amount=val(p.get("amount"),c,1)
    return x*(1-amount)+y*amount


def kaleidoscope(x,p,c,st):
    h,w=x.shape[:2]
    yy,xx=np.mgrid[0:h,0:w].astype(np.float32)
    cx,cy=np.asarray(val(p.get("at"),c,[.5,.5]))*[w-1,h-1]
    xx,yy=xx-cx,yy-cy
    radius=np.hypot(xx,yy)/max(.01,val(p.get("zoom"),c,1))
    count=max(2,round(val(p.get("segments"),c,6)))
    angle=math.radians(val(p.get("angle"),c,0))
    sector=2*math.pi/count
    theta=np.abs((np.arctan2(yy,xx)-angle+sector/2)%sector-sector/2)
    return bilinear(x,cx+radius*np.cos(theta+angle),cy+radius*np.sin(theta+angle))


def pixel_sort(x,p,c,st):
    from . import layerfx
    vertical=p.get("direction")=="vertical"
    src=x.swapaxes(0,1) if vertical else x
    lum=luminance(src)
    lo,hi=val(p.get("threshold"),c,[.1,.9])
    eligible=(lum>=lo)&(lum<=hi)
    if p.get("mask"):
        mask=layerfx.alpha(p["mask"],c,(0,0,x.shape[1],x.shape[0]))
        eligible &= (mask.T if vertical else mask)>.5
    out=src.copy()
    for r in range(len(src)):
        valid=eligible[r]
        # Include excluded pixels as singleton groups so sorting never bridges a gap.
        starts=np.r_[True, ~valid[1:] | ~valid[:-1]]
        group=np.cumsum(starts)
        order=np.lexsort((lum[r],group))
        out[r]=src[r,order]
    out=out.swapaxes(0,1) if vertical else out
    amount=val(p.get("amount"),c,1)
    return x*(1-amount)+out*amount


def slit_scan(x,p,c,st):
    depth=max(0,min(48,round(val(p.get("depth"),c,12))))
    history=st.setdefault("history",deque(maxlen=48))
    if history and history[-1].shape!=x.shape:
        history.clear()
    h,w=x.shape[:2]
    mode=p.get("map",p.get("direction","vertical"))
    if isinstance(mode,dict) and "file" in mode:
        g=image_map(mode["file"],w,h)
    elif mode=="horizontal":
        g=np.broadcast_to(np.arange(w,dtype=np.float32)[None,:]/w,(h,w))
    else:
        g=np.broadcast_to(np.arange(h,dtype=np.float32)[:,None]/h,(h,w))
    delays=np.minimum(np.rint(depth*g).astype(np.int16),len(history))
    out=x.copy()
    for d in np.unique(delays):
        if d:
            select=delays==d
            out[select]=history[-int(d)][select]/255
    history.append(np.uint8(np.clip(x,0,1)*255+.5))
    return out


FUNCTIONS = {
    "duotone": (duotone, ("stops","amount")),
    "posterize": (posterize, ("levels","mode","ink")),
    "pixelate": (pixelate, ("size","at")),
    "halftone": (halftone, ("cell","angle","shape","colors","mode")),
    "sketch": (sketch, ("threshold","width","color","paper","amount")),
    "kaleidoscope": (kaleidoscope, ("segments","angle","at","zoom")),
    "pixel_sort": (pixel_sort, ("threshold","direction","amount","mask")),
    "slit_scan": (slit_scan, ("depth","direction","map")),
}
