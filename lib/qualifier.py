"""Encoded RGB colour-domain HSL qualifier; not a semantic/spatial/temporal keyer."""
import numpy as np
from . import grading

CHROMA_EPS=1e-12
CONTRACT={'domain':grading.DOMAIN,'hue':'turns; circular center/core radius/outside smoothstep softness; chroma <=1e-12 excluded when hue selected',
          'saturation_lightness':'HSL min/max core, outside smoothstep softness; selected axes multiply',
          'input':'clipped effect-input encoded RGB, before this effect LGG; no colour-space conversion',
          'modes':['grade','matte'],'alpha':'straight alpha unchanged','scope':'static colour selector; no skin/object recognition, spatial feather, denoise or tracking; LUT export refuses'}


def definition(value):
    if not isinstance(value,dict) or not value or set(value)-{'hue','saturation','lightness'}:
        raise ValueError('qualifier needs explicit hue and/or saturation/lightness selectors')
    for name,p in value.items():
        fields={'center','radius','softness'} if name=='hue' else {'min','max','softness'}
        if not isinstance(p,dict) or set(p)!=fields:raise ValueError(name+' selector requires '+', '.join(sorted(fields)))
        if any(type(v) not in (int,float) or not 0<=v<=1 for v in p.values()):raise ValueError(name+' selector values must be finite numbers in [0,1]')
        if name=='hue':
            if p['radius']+p['softness']>.5:raise ValueError('hue radius + softness must be <=0.5 turns')
        elif p['min']>p['max']:raise ValueError(name+' min must be <= max')
    return value


def validate(effect):
    if effect.get('domain')!=grading.DOMAIN:raise ValueError('grade_hsl requires domain: encoded_rgb_v1 (unmanaged encoded RGB)')
    definition(effect.get('qualifier'))
    if effect.get('mode','grade') not in ('grade','matte'):raise ValueError('grade_hsl mode must be grade or matte')
    grading.validate(effect)  # shared LGG bounds and supported sparse components


def hls(image):
    if not isinstance(image,np.ndarray) or image.dtype not in (np.dtype('float32'),np.dtype('float64')) or image.ndim<1 or image.shape[-1] not in (3,4) or not np.isfinite(image).all():
        raise ValueError('grade_hsl needs finite float32/64 RGB or straight RGBA arrays')
    rgb=np.clip(image[...,:3],0,1).astype(np.float64);r,g,b=np.moveaxis(rgb,-1,0)
    high=rgb.max(-1);low=rgb.min(-1);delta=high-low;light=(high+low)/2;chromatic=delta>CHROMA_EPS
    safe=np.where(chromatic,delta,1)
    hue=np.remainder(np.where(high==r,(g-b)/safe,np.where(high==g,(b-r)/safe+2,(r-g)/safe+4))/6,1)
    hue=np.where(chromatic,hue,0);den=1-np.abs(2*light-1)
    saturation=np.divide(delta,den,out=np.zeros_like(light),where=chromatic&(den>0))
    return hue,light,np.clip(saturation,0,1),chromatic


def smooth(value):
    t=np.clip(value,0,1);return t*t*(3-2*t)


def band(value,low,high,softness):
    if softness==0:return ((value>=low)&(value<=high)).astype(np.float64)
    return smooth((value-low+softness)/softness)*smooth((high+softness-value)/softness)


def mask(image,selection):
    definition(selection);h,l,s,chromatic=hls(image);result=np.ones_like(l)
    for name,p in selection.items():
        if name=='hue':
            distance=np.abs(np.remainder(h-p['center']+.5,1)-.5)
            selected=(distance<=p['radius']).astype(np.float64) if p['softness']==0 else 1-smooth((distance-p['radius'])/p['softness'])
            result*=selected*chromatic
        else:result*=band(s if name=='saturation' else l,p['min'],p['max'],p['softness'])
    return result


def apply(image,selection,mode='grade',lift=0.,gamma=1.,gain=1.):
    if mode not in ('grade','matte'):raise ValueError('grade_hsl mode must be grade or matte')
    amount=mask(image,selection);graded=grading.lgg(image,lift,gamma,gain);out=image.copy()
    if mode=='matte':out[...,:3]=amount[...,None]
    else:
        base=np.clip(image[...,:3],0,1).astype(np.float64);target=graded[...,:3].astype(np.float64);weight=amount[...,None]
        mixed=base+(target-base)*weight
        out[...,:3]=np.clip(np.where(weight==1,target,mixed),0,1)
    return out


def schema():
    number={'type':'number','minimum':0,'maximum':1}
    def obj(fields):return {'type':'object','additionalProperties':False,'required':fields,'properties':{k:dict(number) for k in fields}}
    hue=obj(['center','radius','softness']);hue['properties']['radius']['maximum']=.5;hue['properties']['softness']['maximum']=.5
    return {'type':'object','minProperties':1,'additionalProperties':False,'properties':{
        'hue':hue,'saturation':obj(['min','max','softness']),'lightness':obj(['min','max','softness'])}}


def health():
    image=np.array([[1.,0,0],[.5,.5,.5],[0,1.,0]],np.float32);result=mask(image,{'hue':{'center':0,'radius':1/16,'softness':1/16}})
    return {'status':'fixture-mask-pass' if np.array_equal(result,[1,0,0]) else 'fixture-mask-fail',
            'method':'pure red/gray/green hue-selection fixture','measured':result.tolist(),
            'scope':'numeric selector only; not footage accuracy, spatial/temporal matte quality or human acceptance'}
