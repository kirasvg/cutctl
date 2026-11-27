"""Version-1 scalar sparse curves on the evaluator's local frame clock.

Pure data/evaluation only. This module does not grant mutation capabilities,
convert procedural animations, or claim all renderer fields are animatable.
"""
from bisect import bisect_right
import math
import numbers

MAX_KEYS=256
MAX_FRAME=10_000_000
MAX_VALUE=1_000_000_000_000

class Invalid(ValueError):pass


def scalar(value):
    return type(value) in (int,float) and -MAX_VALUE<=value<=MAX_VALUE


def validate(value):
    if not isinstance(value,dict) or set(value)!={'curve'}:raise Invalid('Sparse curve wrapper must contain only curve; legacy animation mixing is unsupported')
    curve=value['curve']
    if not isinstance(curve,dict) or set(curve)!={'version','clock','keys'} or type(curve.get('version')) is not int or curve['version']!=1 or curve.get('clock')!='local_frame':raise Invalid('Sparse curve needs version:1, clock:local_frame and keys')
    keys=curve['keys']
    if not isinstance(keys,list) or not 1<=len(keys)<=MAX_KEYS:raise Invalid('Sparse curve requires 1..256 keys')
    rows=[];previous=-1
    for index,key in enumerate(keys):
        if not isinstance(key,dict) or not {'frame','value'}<=set(key) or set(key)-{'frame','value','interp'}:raise Invalid('Sparse curve key %d needs frame/value and optional interp'%index)
        frame=key['frame'];item=key['value'];interp=key.get('interp','linear')
        if type(frame) is not int or not 0<=frame<=MAX_FRAME or frame<=previous:raise Invalid('Sparse curve frames must be unique strictly increasing whole local frames in 0..10000000')
        if not scalar(item):raise Invalid('Sparse curve values must be finite scalar numbers in [-1e12,1e12]; discrete/pair values are unsupported')
        if interp not in ('linear','hold'):raise Invalid('Sparse curve interp must be linear or hold (owned by the left key)')
        rows.append((frame,float(item),interp));previous=frame
    return tuple(rows)


def evaluate(value,frame):
    rows=validate(value)
    if isinstance(frame,bool) or not isinstance(frame,numbers.Real) or not isinstance(frame,numbers.Integral) and not math.isfinite(frame):raise Invalid('Sparse curve evaluation needs a finite numeric local frame')
    if frame<=rows[0][0]:return rows[0][1]
    if frame>=rows[-1][0]:return rows[-1][1]
    index=bisect_right(tuple(row[0] for row in rows),frame)-1
    left,right=rows[index],rows[index+1]
    if left[2]=='hold':return left[1]
    return left[1]+(right[1]-left[1])*((frame-left[0])/(right[0]-left[0]))


def constant(value,frame=0):
    result={'curve':{'version':1,'clock':'local_frame','keys':[{'frame':frame,'value':value}]}}
    validate(result);return result


def collapse(value):
    rows=validate(value);first=rows[0][1]
    if any(row[1]!=first for row in rows):raise Invalid('Cannot collapse a varying curve to a scalar without discarding time variation')
    return first


def sample_frames(value,count):
    """Include all active knots and pre-jump frames in existing domain checks.

    Linear segments cannot overshoot their endpoints. Arrays recurse, so pair
    validation sees both components' knots. Legacy procedural sampling is unchanged.
    """
    points={0,count//2,count-1};found=False
    def visit(node):
        nonlocal found
        if isinstance(node,(list,tuple)):
            for item in node:visit(item)
        elif isinstance(node,dict) and 'curve' in node:
            found=True
            for frame,_,_ in validate(node):
                for candidate in (frame-1,frame):
                    if 0<=candidate<count:points.add(candidate)
    visit(value)
    return sorted(points) if found else points


def schema():
    number={'type':'number','minimum':-MAX_VALUE,'maximum':MAX_VALUE}
    key={'type':'object','additionalProperties':False,'required':['frame','value'],
         'properties':{'frame':{'type':'integer','minimum':0,'maximum':MAX_FRAME},'value':number,'interp':{'enum':['linear','hold']}}}
    return {'type':'object','additionalProperties':False,'required':['curve'],
            'properties':{'curve':{'type':'object','additionalProperties':False,'required':['version','clock','keys'],
                'properties':{'version':{'const':1},'clock':{'const':'local_frame'},'keys':{'type':'array','minItems':1,'maxItems':MAX_KEYS,'items':key}}}},
            'description':'Version 1 scalar sparse curve; unique sorted local frame keys; left-owned linear/hold intervals; hold endpoint extrapolation. Ordering/finite checks are authoritative in studio check.'}


def health():
    linear={'curve':{'version':1,'clock':'local_frame','keys':[{'frame':0,'value':0},{'frame':4,'value':2}]}}
    held={'curve':{'version':1,'clock':'local_frame','keys':[{'frame':0,'value':0,'interp':'hold'},{'frame':4,'value':2}]}}
    measured=[evaluate(linear,2),evaluate(held,3),evaluate(held,4),evaluate(constant(3),-2)]
    return {'status':'fixture-evaluator-pass' if measured==[1.,0.,2.,3.] else 'fixture-evaluator-fail',
            'method':'in-process deterministic scalar/interior/hold/boundary fixture','measured':measured,
            'scope':'evaluator only; not authored-input, parameter compatibility, renderer, keyframe operations or human acceptance'}
