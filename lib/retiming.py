"""J2b3/J2b4 sampled retimes; exact integration and measured renderer parity."""
import copy,hashlib,json,math
from fractions import Fraction
from pathlib import Path
from . import curves,editorial,footage

NAMES=('speed','speed_curve')
MAX_OUTPUT=10_000
MAX_DECODED=100_000
DENOMINATORS=(1,2,4,8,16)
CONDITIONS=['Studio JSON; retime-only batches; J1 CAS/KEEP/questions/validation/journal/exact undo and original-source proofs',
            'plain integer-CFR original cuts plus validated local sparse speeds; no attachments/planning/feedback anchors; implicit nearest only',
            'speed ratio reduced/dyadic, denominator 1/2/4/8/16, range 1/16..16; explicit output duration at timeline rate',
            'target already muted; audio_policy require-muted-target; never implicitly drops speech or changes pitch/stretches audio',
            'speed writes a one-key constant; floor(i*p/q); cannot overwrite a varying curve or convert scalar non-one/procedural clocks',
            'speed_curve replaces a complete local-frame linear/hold curve, explicit replace-from-local-zero phase; first key 0, all keys in output duration',
            'curve keys positive dyadic values in 1/16..16; exact discrete Fraction integration; every sampled index must equal current renderer or refuse',
            'source start unchanged; explicit output length ripples later shots; other speed-one shots may retain location audio',
            'each shot <=10000 output / <=100000 decoded frames; actual required source handles proved, no freeze fallback',
            'source start must be exactly representable on its frame grid through current decoder %g timestamp formatting',
            'source-handle proof view is internal only, not a changed edit/interchange timeline; no blend/flow/reverse/hold']


def schemas(identity,shape):
    curve_schema=copy.deepcopy(curves.schema());key=curve_schema['properties']['curve']['properties']['keys']['items']
    key['properties']['frame']['maximum']=MAX_OUTPUT-1
    key['properties']['value']={'type':'number','minimum':1/16,'maximum':16,'enum':[i/16 for i in range(1,257)]}
    key['properties']['interp']['type']='string'
    return {'speed':shape({'op':{'const':'speed'},'target':identity,
        'speed':shape({'num':{'type':'integer','minimum':1,'maximum':256},'den':{'type':'integer','enum':list(DENOMINATORS)}}),
        'duration':editorial.time_schema(shape,1,MAX_OUTPUT),'audio_policy':{'const':'require-muted-target'}}),
        'speed_curve':shape({'op':{'const':'speed_curve'},'target':identity,'speed':curve_schema,
        'duration':editorial.time_schema(shape,1,MAX_OUTPUT),'audio_policy':{'const':'require-muted-target'},
        'phase_policy':{'const':'replace-from-local-zero'}})}


def ratio(value):
    require=editorial._require
    result=Fraction(value)
    require(result.denominator in DENOMINATORS and Fraction(1,16)<=result<=16,'Speed must be a dyadic ratio in 1/16..16 with denominator <=16')
    return result


def authored_ratio(value):
    require=editorial._require
    if type(value) in (int,float) and value==1:return Fraction(1)
    require(isinstance(value,dict),'Scalar non-one speed uses a different sampler; no implicit clock conversion')
    try:curves.validate(value)
    except curves.Invalid as exc:require(False,'Invalid authored speed curve: '+str(exc))
    keys=value['curve']['keys'];require(len(keys)==1 and keys[0]['frame']==0,'Speed profile requires a one-key constant at local frame 0; varying/procedural conversion unsupported')
    return ratio(keys[0]['value'])


def positions(count,speed):
    editorial._require(type(count) is int and 1<=count<=MAX_OUTPUT,'Retime profile requires 1..10000 integer output frames per shot')
    result=[i*speed.numerator//speed.denominator for i in range(count)]
    editorial._require(result[-1]+1<=MAX_DECODED,'Retime decoded extent exceeds 100000 frames')
    return result


def curve_positions(count,value):
    """Exact authored-key left-sampled sum; refuse any legacy sampler discrepancy."""
    require=editorial._require
    positions(count,Fraction(1))  # shared count bound
    try:curves.validate(value)
    except curves.Invalid as exc:require(False,'Invalid authored speed curve: '+str(exc))
    keys=value['curve']['keys'];require(keys[0]['frame']==0 and keys[-1]['frame']<count,'Speed curve keys must start at 0 and stay inside output [0,frames)')
    values=[ratio(key['value']) for key in keys];cursor=0;total=Fraction(0);result=[]
    for i in range(count):
        while cursor+1<len(keys) and keys[cursor+1]['frame']<=i:cursor+=1
        result.append(total.numerator//total.denominator);step=values[cursor]
        if cursor+1<len(keys) and keys[cursor].get('interp','linear')=='linear':
            step+=(values[cursor+1]-step)*Fraction(i-keys[cursor]['frame'],keys[cursor+1]['frame']-keys[cursor]['frame'])
        total+=step
    require(result[-1]+1<=MAX_DECODED,'Retime decoded extent exceeds 100000 frames')
    actual=footage.selection({'frames':count,'speed':value},25,0,None)
    require(actual==result,'Exact speed integration differs from current renderer sampler; refusing phase/rounding drift')
    return result


def model(document,path,feedback):
    """Adapt an explicit sampled-source handle view to J2a proof, then restore output lengths."""
    require=editorial._require;normalized=copy.deepcopy(document);plans=[]
    for shot in normalized.get('shots',[]):
        count=shot.get('frames');speed_value=shot.get('speed',1)
        if isinstance(speed_value,dict):
            samples=curve_positions(count,speed_value)
            speed=ratio(speed_value['curve']['keys'][0]['value']) if len(speed_value['curve']['keys'])==1 else None
            require(not shot.get('keep_audio'), 'Sparse speed requires an already-muted shot; location audio is not retimed')
        else:speed=authored_ratio(speed_value);samples=positions(count,speed)
        plans.append((count,speed,samples));shot.pop('speed',None);shot['frames']=samples[-1]+1
    result=editorial.model(normalized,Path(path),feedback);fps=result['canvas']['fps']
    for original,verified,(count,speed,samples) in zip(document['shots'],result['shots'],plans):
        require(Fraction('%g'%original.get('in_s',0))==Fraction(verified['start'],fps),
                'Source start does not survive decoder timestamp formatting exactly on its frame grid')
        verified.update(frames=count,source_extent=samples[-1]+1,speed_ratio={'num':speed.numerator,'den':speed.denominator} if speed is not None else None,
                        sampling={'clock':'local_frame','rule':'floor(i*p/q)' if speed is not None else 'floor(sum(v(k), k=0..i-1))',
                                  'count':count,'first_source_frame':verified['start'],
                                  'last_source_frame':verified['start']+samples[-1],
                                  'index_sha256':hashlib.sha256(json.dumps([verified['start']+i for i in samples],separators=(',',':')).encode()).hexdigest()})
    result['proof_view']='sampled source handles; frames restored to authored output duration'
    return result


def ranges(verified):
    rows=[];offset=0
    for shot in verified['shots']:
        rows.append({'id':shot['id'],'timeline':[offset,offset+shot['frames']],
                     'source':shot['source']['path'],'source_range':[shot['start'],shot['start']+shot['source_extent']],
                     'speed_ratio':shot['speed_ratio'],'sampling':shot['sampling'],'keep_audio':shot['keep_audio']})
        offset+=shot['frames']
    return rows


def stage(document,op,path,feedback):
    require=editorial._require;require(path is not None,'Speed edits require a document location')
    before=model(document,path,feedback);found=[i for i,s in enumerate(before['shots']) if s['id']==op['target']]
    require(len(found)==1,'Speed target must identify an authored source shot')
    index=found[0];shot=document['shots'][index];old=copy.deepcopy(shot)
    require(not shot.get('keep_audio'),'Speed target must already be muted; refusing implicit speech loss')
    duration=editorial._time(op['duration'],before['canvas']['fps'])
    if op['op']=='speed':
        authored_ratio(shot.get('speed',1))  # do not widen old constant replacement semantics
        num=op['speed']['num'];den=op['speed']['den'];require(math.gcd(num,den)==1,'Speed ratio must be reduced')
        speed=ratio(Fraction(num,den));positions(duration,speed);value=curves.constant(float(speed))
    else:
        require(op['op']=='speed_curve' and op['phase_policy']=='replace-from-local-zero','Unsupported speed curve phase policy')
        curve_positions(duration,op['speed']);value=copy.deepcopy(op['speed'])
    shot.update(speed=value,frames=duration)
    after=model(document,path,feedback)
    return {'op':op['op'],'target':op['target'],'affected_shot':op['target'],'temporal':True,'before':old,'after':copy.deepcopy(shot),
            **({'phase_policy':op['phase_policy'],'integration':'exact discrete left-sampled sum; current renderer index parity proved'} if op['op']=='speed_curve' else {}),
            'audio_policy':op['audio_policy'],'sampler':'local-frame-floor','before_ranges':ranges(before),'after_ranges':ranges(after),
            'samples_changed':before['shots'][index]['sampling']['index_sha256']!=after['shots'][index]['sampling']['index_sha256'],
            'duration_delta':duration-old['frames'],'source_proofs':{s['source']['path']:s['source']['sha256'] for s in before['shots']}}


def health():
    measured=[positions(8,Fraction(1,2)),positions(6,Fraction(3,2))]
    return {'status':'fixture-sampler-pass' if measured==[[0,0,1,1,2,2,3,3],[0,1,3,4,6,7]] else 'fixture-sampler-fail',
            'method':'pure dyadic source-index fixture','measured':measured,
            'scope':'sampling algebra only; not source probing, timestamp adapter, transaction, pixels or audio'}


def sparse_health():
    value={'curve':{'version':1,'clock':'local_frame','keys':[{'frame':0,'value':1},{'frame':3,'value':2}]}}
    measured=curve_positions(6,value)
    return {'status':'fixture-integration-pass' if measured==[0,1,2,4,6,8] else 'fixture-integration-fail',
            'method':'exact Fraction discrete integration and current renderer sampling parity','measured':measured,
            'scope':'integration/sampler only; not source probing, publication, decoded pixels, audio or human acceptance'}
