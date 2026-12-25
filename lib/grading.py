"""Version-1 encoded-buffer grading reference; no colour-management transform."""
import copy
import numpy as np
from . import curves

DOMAIN='encoded_rgb_v1'
SPECS={'lift':(0.,-1.,1.),'gamma':(1.,.1,10.),'gain':(1.,0.,4.)}
CURVE_CHANNELS=('master','red','green','blue')
IDENTITY=((0.,0.),(1.,1.))
MIN_SPACING=1e-6
CONTRACT={'domain':DOMAIN,'working_space':'unmanaged full-range encoded RGB; primaries/transfer inherited from decoder/compositor',
          'formula':'clip(max(gain*(clip(x,0,1)+lift*(1-clip(x,0,1))),0) ** (1/gamma),0,1)',
          'alpha':'straight alpha copied unchanged; no premultiply/unpremultiply',
          'precision':'float32 or float64 follows array input; renderer normally float32',
          'scope':'numeric SDR buffer finishing only; no automatic gamut/transfer/HDR/CMS or software-wheel parity'}


def _triple(value,lo,hi,name):
    data=np.asarray(value)
    if data.dtype.kind not in 'iuf' or data.shape not in ((),(3,)) or not np.isfinite(data).all() or not ((data>=lo)&(data<=hi)).all():
        raise ValueError('%s must be a finite scalar or RGB triple in [%g,%g]'%(name,lo,hi))
    return np.broadcast_to(data,(3,))


def lgg(image,lift=0.,gamma=1.,gain=1.):
    """Straight RGB[A] float reference. Never mutates the caller's array."""
    if not isinstance(image,np.ndarray) or image.dtype not in (np.dtype('float32'),np.dtype('float64')) or image.ndim<1 or image.shape[-1] not in (3,4) or not np.isfinite(image).all():
        raise ValueError('grade_lgg needs finite float32/64 RGB or straight RGBA arrays')
    controls=[_triple(v,*SPECS[k][1:],k).astype(image.dtype) for k,v in (('lift',lift),('gamma',gamma),('gain',gain))]
    lift,gamma,gain=controls;out=image.copy();x=np.clip(image[...,:3],0,1)
    if np.all(lift==0) and np.all(gamma==1) and np.all(gain==1):out[...,:3]=x;return out
    z=gain*(x+lift*(1-x));np.maximum(z,0,out=z)
    np.power(z,np.array(1,dtype=image.dtype)/gamma,out=z);np.clip(z,0,1,out=z);out[...,:3]=z
    return out


def validate(effect):
    if effect.get('domain')!=DOMAIN:raise ValueError('grade_lgg requires domain: encoded_rgb_v1 (unmanaged encoded buffer; no colour-space conversion)')
    def component(value,name,lo,hi):
        if isinstance(value,dict):
            rows=curves.validate(value)
            if not all(lo<=row[1]<=hi for row in rows):raise ValueError(name+' sparse keys are outside the registered grading range')
        elif type(value) not in (int,float) or not lo<=value<=hi:raise ValueError(name+' needs finite numbers or v1 sparse scalar curves')
    for name,(default,lo,hi) in SPECS.items():
        value=effect.get(name,default)
        if isinstance(value,list):
            if len(value)!=3:raise ValueError(name+' needs exactly three RGB components')
            for item in value:component(item,name,lo,hi)
        else:component(value,name,lo,hi)


def check(effect,where,err):
    kind=effect.get('type')
    if kind=='hue_curves':
        from . import huecurves
        problem=huecurves.problem(effect)
        if problem:err('%s: %s'%(where,problem))
        return
    if kind not in ('grade_lgg','grade_curves','grade_hsl'):return
    try:
        if kind=='grade_hsl':
            from . import qualifier
            qualifier.validate(effect)
        else:(validate if kind=='grade_lgg' else validate_tone)(effect)
    except (ValueError,TypeError,KeyError,ArithmeticError) as exc:err('%s: %s'%(where,exc))


def parameter_schema(name):
    _,lo,hi=SPECS[name];animated=copy.deepcopy(curves.schema())
    animated['properties']['curve']['properties']['keys']['items']['properties']['value']={'type':'number','minimum':lo,'maximum':hi}
    scalar={'anyOf':[{'type':'number','minimum':lo,'maximum':hi},animated]}
    return {'oneOf':[scalar,{'type':'array','minItems':3,'maxItems':3,'items':scalar}]}


def health():
    image=np.array([[0.,.25,1.]],np.float32);identity=lgg(image);sample=lgg(image,gamma=2)
    return {'status':'fixture-reference-pass' if np.array_equal(identity,image) and np.array_equal(sample,np.array([[0.,.5,1.]],np.float32)) else 'fixture-reference-fail',
            'method':'in-process identity/black/midtone/white CPU fixture','measured':sample.tolist(),
            'scope':'numeric reference only; not source colourimetry, renderer/export or aesthetic acceptance'}


def knots(value):
    if not isinstance(value,(list,tuple)) or not 2<=len(value)<=32:raise ValueError('tone curve needs 2..32 [input,output] knots')
    for point in value:
        if not isinstance(point,(list,tuple)) or len(point)!=2 or any(type(v) not in (int,float) or not 0<=v<=1 for v in point):
            raise ValueError('tone curve knots must be finite numeric [input,output] pairs in [0,1]')
    points=np.asarray(value,np.float64)
    if points[0,0]!=0 or points[-1,0]!=1:raise ValueError('tone curve input endpoints must be exactly 0 and 1')
    if np.any(np.diff(points[:,0])<MIN_SPACING):raise ValueError('tone curve inputs must increase with spacing >=1e-6; no duplicate/unsorted knots')
    if np.any(np.diff(points[:,1])<0):raise ValueError('tone curve outputs must be nondecreasing; plateaus are allowed')
    return points


def validate_tone(effect):
    if effect.get('domain')!=DOMAIN:raise ValueError('grade_curves requires domain: encoded_rgb_v1 (unmanaged encoded buffer; no colour-space conversion)')
    for name in CURVE_CHANNELS:
        try:knots(effect.get(name,IDENTITY))
        except ValueError as exc:raise ValueError(name+': '+str(exc)) from exc


def tone(image,master=IDENTITY,red=IDENTITY,green=IDENTITY,blue=IDENTITY):
    """Master per encoded channel, then channel-specific; float64 interpolation, dtype-preserving output."""
    if not isinstance(image,np.ndarray) or image.dtype not in (np.dtype('float32'),np.dtype('float64')) or image.ndim<1 or image.shape[-1] not in (3,4) or not np.isfinite(image).all():
        raise ValueError('grade_curves needs finite float32/64 RGB or straight RGBA arrays')
    mappings=[knots(v) for v in (master,red,green,blue)];out=image.copy();rgb=np.clip(image[...,:3],0,1)
    if all(np.array_equal(p[:,0],p[:,1]) for p in mappings):out[...,:3]=rgb;return out
    m=mappings[0];common=np.interp(rgb,m[:,0],m[:,1])
    for channel,p in enumerate(mappings[1:]):out[...,channel]=np.interp(common[...,channel],p[:,0],p[:,1])
    return out


def tone_schema():
    return {'type':'array','minItems':2,'maxItems':32,'items':{'type':'array','minItems':2,'maxItems':2,'items':{'type':'number','minimum':0,'maximum':1}},
            'description':'Static monotone [input,output] knots; x endpoints 0/1, increasing by >=1e-6, nondecreasing y; semantic checks enforce ordering.'}


def tone_health():
    sample=tone(np.array([[.25,.5,.75]],np.float32),master=((0.,0.),(.5,.25),(1.,1.)))
    return {'status':'fixture-reference-pass' if np.array_equal(sample,np.array([[.125,.25,.625]],np.float32)) else 'fixture-reference-fail',
            'method':'in-process piecewise-linear interior-knot CPU fixture','measured':sample.tolist(),
            'scope':'numeric reference only; not source colourimetry, export, display or aesthetic acceptance'}
