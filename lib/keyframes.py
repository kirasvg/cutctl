"""Registered J3b mutations for scalar grade curves; transaction kernel lives in ops."""
import copy,re
from . import curves

NAMES=('keyframe_add','keyframe_update','keyframe_move','keyframe_remove','curve_collapse')
DEFAULTS={'exposure':1,'contrast':1,'saturation':1,'gamma':1,'warm':0,'teal':0}
CONDITIONS=['Studio JSON; explicit authored IDs and whole-candidate J1 CAS/protection/journal/exact undo',
            'unwindowed grade effect directly in shot fx/post; positive integer-frame shot; no recipe/beats',
            'registered numeric grade fields only; scalar/default or version-1 scalar sparse curve',
            'all keys in owner-local [0,frames), <=256, values within the registered field range',
            'no procedural conversion, arbitrary paths, discrete/text/pair animation or source/time editing',
            'add to scalar: frame 0 preserves default before a later key; add at 0 authors the replacement key',
            'authored collisions/missing keys refuse; update preserves interp unless supplied; move preserves value/interp',
            'remove-last refuses; collapse only constant curves; generic set cannot erase a curve',
            'owning shot affected conservatively; timeline duration/source maps/audio unchanged']


def schemas(identity,shape,fields):
    frame={'type':'integer','minimum':0,'maximum':curves.MAX_FRAME}
    result={name:[] for name in ('keyframe_add','keyframe_update')}
    for field,rule in fields.items():
        base={'target':identity,'field':{'const':field}}
        for name in result:
            result[name].append(shape({'op':{'const':name},**base,'frame':frame,'value':rule,'interp':{'type':'string','enum':['linear','hold']}},['op','target','field','frame','value']))
    typed={name:{'oneOf':rows} for name,rows in result.items()}
    base={'target':identity,'field':{'type':'string','enum':list(fields)}}
    typed.update(keyframe_move=shape({'op':{'const':'keyframe_move'},**base,'frame':frame,'to_frame':frame}),
                 keyframe_remove=shape({'op':{'const':'keyframe_remove'},**base,'frame':frame}),
                 curve_collapse=shape({'op':{'const':'curve_collapse'},**base}))
    return typed


def stage(document,index,op,fields,matches):
    from .operation_registry import Invalid
    def require(ok,message):
        if not ok:raise Invalid(message)
    target=index.get(op['target']);require(target is not None,'Unknown authored keyframe target')
    kind,pointer,entity=target
    position=re.fullmatch(r'/shots/(\d+)/(fx|post)/(\d+)',pointer)
    require(kind=='effect' and entity.get('type')=='grade' and position is not None,'Keyframes initially target authored top-level grade effects only')
    require(not set(entity)&{'from_frame','to_frame'},'Keyframe profile requires an unwindowed grade effect')
    owner=document['shots'][int(position[1])];count=owner.get('frames')
    require(type(count) is int and count>0 and 'beats' not in owner and not owner.get('recipe'),'Keyframe profile requires an integer-frame shot without beats/recipes')
    field=op['field'];rule=fields.get(field);require(rule is not None,'Unregistered animatable field')
    present=field in entity;old=copy.deepcopy(entity.get(field,DEFAULTS[field]));name=op['op']
    is_curve=isinstance(old,dict) and 'curve' in old
    if is_curve:
        try:curves.validate(old)
        except curves.Invalid as exc:raise Invalid(str(exc)) from exc
        keys=copy.deepcopy(old['curve']['keys'])
    else:
        require(type(old) in (int,float) and matches(old,rule),'Existing value is outside the numeric profile; procedural/compound conversion is unsupported')
        require(name=='keyframe_add','This operation requires an existing sparse curve')
        keys=[] if op['frame']==0 else [{'frame':0,'value':old}]
    require(all(0<=key['frame']<count and matches(key['value'],rule) for key in keys),'Existing keys are outside owner frames or the registered field range')
    for key in ('frame','to_frame'):
        if key in op:require(0<=op[key]<count,'Key frame must lie in the owner-local [0,frames) interval')
    by_frame={key['frame']:key for key in keys}
    if name=='keyframe_add':
        require(op['frame'] not in by_frame,'Authored key frame collision; use keyframe_update')
        keys.append({'frame':op['frame'],'value':op['value'],'interp':op.get('interp','linear')})
    elif name=='keyframe_update':
        require(op['frame'] in by_frame,'Key frame does not exist')
        by_frame[op['frame']]['value']=op['value']
        if 'interp' in op:by_frame[op['frame']]['interp']=op['interp']
    elif name=='keyframe_move':
        require(op['frame'] in by_frame,'Key frame does not exist')
        require(op['to_frame'] not in by_frame,'Destination key frame collision')
        by_frame[op['frame']]['frame']=op['to_frame']
    elif name=='keyframe_remove':
        require(op['frame'] in by_frame,'Key frame does not exist');require(len(keys)>1,'Cannot remove the last key; collapse a constant curve explicitly')
        keys.remove(by_frame[op['frame']])
    else:require(name=='curve_collapse','Unknown keyframe operation')
    value={'curve':{'version':1,'clock':'local_frame','keys':sorted(keys,key=lambda key:key['frame'])}}
    try:
        curves.validate(value)
        if name=='curve_collapse':value=curves.collapse(value)
    except curves.Invalid as exc:raise Invalid(str(exc)) from exc
    values=[key['value'] for key in value['curve']['keys']] if isinstance(value,dict) else [value]
    require(all(matches(item,rule) for item in values),'Curve value outside registered field range')
    entity[field]=value
    return {'op':name,'target':op['target'],'pointer':pointer,'field':field,'before_present':present,
            'before':old if present else None,'implicit_default':None if present else old,'after':copy.deepcopy(value),
            'affected_shot':owner['id'],'affected_local_frames':[0,count],'animation_edit':True,'clock':'local_frame'}
