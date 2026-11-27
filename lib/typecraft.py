"""Fixed-layout decode type, counters, curved type and true centre-line handwriting."""
import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from .ease import EASE, val
from . import strokes


def seed(L,c):
    if 'seed' in L:
        value=round(val(L['seed'],c))
    else:
        def without_ids(value):
            if isinstance(value, dict):
                return {k:without_ids(v) for k,v in value.items() if k != 'id'}
            if isinstance(value, list):
                return [without_ids(v) for v in value]
            return value
        public=without_ids({k:v for k,v in L.items() if not k.startswith('_')})
        value=int(hashlib.sha256(json.dumps([public,L.get('_instance')],sort_keys=True).encode()).hexdigest()[:8],16)
    return value ^ c.seed


def scramble(L,c,text):
    cfg=L.get('in') or {}
    n=max(1,round(cfg.get('frames',12)))
    if c.i>=n-1:
        return text
    settled=math.floor(len(text)*c.i/max(1,n-1))
    sets={'upper':'ABCDEFGHIJKLMNOPQRSTUVWXYZ','lower':'abcdefghijklmnopqrstuvwxyz','digits':'0123456789','alnum':'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'}
    chars=sets.get(cfg.get('charset','upper'),cfg.get('charset','upper'))
    rng=np.random.RandomState((seed(dict(L,seed=cfg['seed']) if 'seed' in cfg else L,c)+c.i*7919)%(2**32))
    return ''.join(ch if k<settled or ch.isspace() else chars[rng.randint(len(chars))] for k,ch in enumerate(text))


def counter(L,c):
    from . import layers as ly
    duration=max(1,val(L.get('over'),c,20))
    p=EASE[L.get('ease','linear')](min(1,max(0,c.i/duration)))
    first,last=val(L.get('from'),c,0),val(L.get('to'),c,100)
    value=first+(last-first)*p
    fmt=L.get('format','{:,.0f}')
    label=lambda v:L.get('prefix','')+fmt.format(v)+L.get('suffix','')
    text=label(value)
    px=ly.text_px(dict(L,text=label(last),size=val(L.get('size'),c,.06)),c.W,c.H)
    f=ly._font_obj(ly.L_font(L),px)
    cell=math.ceil(max(f.getlength(str(k)) for k in range(10)))+4

    def advance(ch):
        # Digits share one cell so the number never wobbles; separators and signs keep their own width.
        return cell if ch.isdigit() else max(1,math.ceil(f.getlength(ch))+2)

    width=max(sum(advance(ch) for ch in s) for s in (label(first),label(last),text))
    out=Image.new('RGBA',(max(1,width),max(1,round(px*1.5))))
    fill=ly._rgba(L.get('color','#ffffff'))
    x=width  # right-aligned, so the last digit stays put as the count grows
    for k in range(len(text)-1,-1,-1):
        ch=text[k];w=advance(ch);x-=w
        glyph=ly._text_sprite(ch,ly.L_font(L),px,fill,0,None,0,'center')
        tile=Image.new('RGBA',(w,out.height))
        y=(out.height-glyph.height)//2
        if L.get('roll') and ch.isdigit() and 0<p<1:
            # Decimal place determines the odometer phase; each digit stays clipped to its cell.
            rank=sum(d.isdigit() for d in text[k+1:])
            phase=(abs(value)/10**rank)%1
            dy=round(phase*out.height)
            tile.alpha_composite(glyph,((w-glyph.width)//2,y-dy))
            nxt=ly._text_sprite(str((int(ch)+1)%10),ly.L_font(L),px,fill,0,None,0,'center')
            tile.alpha_composite(nxt,((w-nxt.width)//2,y-dy+out.height))
        else:
            tile.alpha_composite(glyph,((w-glyph.width)//2,y))
        out.alpha_composite(tile,(x,0))
    return out,c


def decode_sprite(L,c,full,args):
    from . import layers as ly
    changed=scramble(L,c,full)
    final=ly._text_sprite(full,*args)
    if changed==full:return final,c
    font,px,fill,stroke,stroke_fill,tracking,align,var=args
    # Final advances and final vertical bounds stay fixed even while replacement glyphs change.
    f=ly._font_obj(font,px,var)
    widths=[f.getlength(ch)+tracking for ch in full]
    bb=f.getbbox(full or ' ')
    out=Image.new('RGBA',final.size)
    d=ImageDraw.Draw(out);x=2+stroke
    for ch,advance in zip(changed,widths):
        cw=f.getlength(ch)
        d.text((x+(advance-tracking-cw)/2,2+stroke-bb[1]),ch,font=f,fill=fill,stroke_width=stroke,stroke_fill=stroke_fill)
        x+=advance
    return out,c


def path_text(L,c):
    from . import layers as ly
    cfg=L['path'];p=np.asarray(val(cfg['points'],c),float)*[c.W,c.H]
    if cfg.get('smooth'):
        p=strokes._smooth(p)
    distance=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p,axis=0),axis=1))]
    length=distance[-1]
    out=Image.new('RGBA',(c.W,c.H))
    px=ly.text_px(L,c.W,c.H);f=ly._font_obj(ly.L_font(L),px)
    pos=val(cfg.get('offset'),c,0)*length
    for ch in L.get('text',''):
        advance=f.getlength(ch)+L.get('tracking',0)*px
        center=pos+advance/2
        if 0<=center<=length:
            t=min(len(p)-2,max(0,np.searchsorted(distance,center)-1))
            tangent=p[t+1]-p[t]
            angle=math.degrees(math.atan2(tangent[1],tangent[0]))
            xy=np.array([np.interp(center,distance,p[:,k]) for k in (0,1)])
            # Anchor glyph to the font baseline before rotation; path itself is the baseline.
            tile=Image.new('RGBA',(max(4,math.ceil(advance+px*2)),max(4,px*3)))
            ImageDraw.Draw(tile).text((tile.width/2-advance/2,tile.height/2),ch,font=f,anchor='ls',fill=ly._rgba(L.get('color','#ffffff')),stroke_width=round(L.get('stroke',0)*px),stroke_fill=ly._rgba(L.get('stroke_color','#000000')))
            tile=tile.rotate(-angle,resample=Image.BICUBIC,expand=True)
            out.alpha_composite(tile,(round(xy[0]-tile.width/2),round(xy[1]-tile.height/2)))
        pos+=advance
    return out,'full'


@lru_cache(maxsize=3)
def hershey(style):
    data=(Path(__file__).resolve().parent.parent/'fonts'/'hershey'/(style+'.jhf')).read_text().splitlines()
    glyphs={}
    for code,line in enumerate(data,32):
        n=int(line[5:8]);coords=line[8:8+2*n]
        left,right=[ord(x)-ord('R') for x in coords[:2]]
        paths=[];path=[]
        for i in range(2,len(coords),2):
            pair=coords[i:i+2]
            if pair==' R':
                if path:paths.append(np.asarray(path,float));path=[]
            elif len(pair)==2:
                path.append([ord(pair[0])-ord('R')-left,ord(pair[1])-ord('R')])
        if path:paths.append(np.asarray(path,float))
        glyphs[chr(code)]=(right-left,paths)
    return glyphs


def handwrite(L,c):
    from . import layers as ly
    glyphs=hershey(L.get('font','script'))
    scale=val(L.get('size'),c,.08)*c.H/24
    paths=[];x=0
    for ch in L.get('text',''):
        advance,parts=glyphs.get(ch,glyphs['?'])
        paths.extend([(q+[x,12])*scale for q in parts if len(q)>1]);x+=advance
    width=max(1,math.ceil(x*scale+8));height=max(1,math.ceil(40*scale+8))
    ss=2
    out=Image.new('RGBA',(width*ss,height*ss));d=ImageDraw.Draw(out)
    lengths=[np.linalg.norm(np.diff(q,axis=0),axis=1).sum() for q in paths]
    remaining=np.clip(val(L.get('trim'),c,1),0,1)*sum(lengths)
    boil=max(1,round(val(L.get('boil'),c,2)))
    rng=np.random.RandomState((seed(L,c)+(c.i//boil)*7919)%(2**32))
    jitter=val(L.get('jitter'),c,0)*c.W
    for q,length in zip(paths,lengths):
        if remaining<=1e-7:break
        distance=np.r_[0,np.cumsum(np.linalg.norm(np.diff(q,axis=0),axis=1))]
        t=min(remaining,length)
        points=np.vstack([q[distance<t],[np.interp(t,distance,q[:,k]) for k in (0,1)]])
        points+=rng.uniform(-jitter,jitter,points.shape)+[4,4]
        if len(points)>1:
            d.line([tuple(z*ss) for z in points],fill=ly._rgba(L.get('color','#ffffff')),width=max(1,round(val(L.get('width'),c,.003)*c.W*ss)),joint='curve')
        remaining-=length
    return out.resize((width,height),Image.LANCZOS),c
