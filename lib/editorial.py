"""J2a/J2b: exact integer-frame editorial operations on standalone plain source cuts.

The authored in_s adapter recognizes canonical frame-boundary floats only. No
rounded measurements, time curves, attachments or new location-audio join policy.
"""
import copy
from fractions import Fraction
import math
from pathlib import Path
from . import interchange as I, project

NAMES=('split','slip','trim','ripple_delete','roll','slide','excise')
LIMIT=(1<<53)-1
CONDITIONS=['Studio JSON standalone plain original-source cuts; matching integer CFR, forward speed one',
            'editorial-only batches; visual/editorial mixing is unsupported',
            'explicit shot IDs; canonical frame-aligned in_s; exact reduced rational operation times',
            'no layers/fx/transitions/captions/BPM/retiming, external cues/buses, planning or feedback anchors',
            'split refuses retained source audio: existing per-clip fades cannot preserve that boundary',
            'excise: pinned source SHA, strict interior local frame range; explicit audio_join clip_fades; no continuity/phonetic guarantee',
            'slip/trim/delete retain existing source-audio cut-edge fades; no stretching or pitch changes',
            'roll: target incoming shot and expected previous ID; exact delta moves boundary later when positive; pair duration fixed',
            'roll retains existing per-clip audio fades on its changed source ranges; no audio continuity/pitch/stretch guarantee',
            'slide: target middle shot and expected previous/next IDs; middle source/duration unchanged; outer lengths compensate delta',
            'slide preserves three-shot duration; retained location audio follows shifted cuts with existing clip-edge fades',
            'verified original source handles/digests; half-open intervals; nonempty resulting timeline',
            'revision/feedback guards, atomic batch, journal and exact undo; no atomic media-file transaction']


def time_schema(shape,minimum,maximum=LIMIT):
    return shape({'value':{'type':'integer','minimum':minimum,'maximum':maximum},
                  'rate':shape({'num':{'type':'integer','minimum':1,'maximum':10**9},'den':{'type':'integer','minimum':1,'maximum':10**9}})})


def operation_schemas(identity,shape):
    def time(minimum):return time_schema(shape,minimum)
    return {'excise':shape({'op':{'const':'excise'},'target':identity,'operation_id':identity,'start':time(1),'end':time(1),
                            'source_sha256':{'type':'string','pattern':'^sha256:[0-9a-f]{64}$'},'audio_join':{'const':'clip_fades'}}),
            'split':shape({'op':{'const':'split'},'target':identity,'operation_id':identity,'at':time(1)}),
            'slip':shape({'op':{'const':'slip'},'target':identity,'delta':time(-LIMIT)}),
            'trim':shape({'op':{'const':'trim'},'target':identity,'source_start':time(0),'duration':time(1),'ripple':{'const':True}}),
            'ripple_delete':shape({'op':{'const':'ripple_delete'},'target':identity}),
            'roll':shape({'op':{'const':'roll'},'target':identity,'previous':identity,'delta':time(-LIMIT)}),
            'slide':shape({'op':{'const':'slide'},'target':identity,'previous':identity,'next':identity,'delta':time(-LIMIT)})}


def _require(condition,message):
    from .operation_registry import Invalid
    if not condition:raise Invalid(message)


def _time(value,fps):
    rate=value['rate'];_require(math.gcd(rate['num'],rate['den'])==1,'Operation rates must be reduced')
    _require(Fraction(rate['num'],rate['den'])==fps,'Operation rate must equal the timeline rate; off-grid conversion is unsupported')
    return value['value']


def _stamp(path):
    s=Path(path).stat();return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)


def model(document,path,feedback):
    _require(not document.get('OTIO_SCHEMA'),'J2a supports Studio JSON only')
    _require(not any(p.exists() for p in project.paths(path).values()),'Planning sidecar dependencies need an explicit migration; J2a refuses')
    _require(not any(v for k,v in feedback.items() if k!='schema'),'Temporal feedback/anchor mapping is unsupported; preserve that evidence')
    _require(not set(document.get('audio',{}))-{'target_lufs','sfx'} and not document.get('audio',{}).get('sfx'),
             'J2a refuses all external audio/cue/bus attachments')
    normalized=copy.deepcopy(document)
    for shot in normalized.get('shots',[]):
        # Explicit identity flags are accepted only when they mean the plain default.
        if 'speed' in shot:
            _require(type(shot['speed']) in (int,float) and shot['speed']==1,'Only constant forward speed one is supported');shot.pop('speed')
        for key in ('reverse','hold'):
            if key in shot:_require(shot[key] is False,'Hold/reverse is unsupported');shot.pop(key)
    paths={I.absolute(v,path.parent) for v in normalized.get('sources',{}).values()}
    stamps={str(p):_stamp(p) for p in paths}
    result=I.studio_model(normalized,path.parent)
    for p in paths:_require(_stamp(p)==stamps[str(p)],'Source changed during proof: '+str(p))
    fps=result['canvas']['fps']
    for original,shot in zip(document['shots'],result['shots']):
        value=original.get('in_s',0)
        _require(type(value) in (int,float) and math.isfinite(value),'Source start must be a finite canonical boundary')
        integer=round(Fraction(str(value))*fps)
        _require(0<=integer<=LIMIT and value==integer/fps,'Noncanonical/off-grid legacy in_s; no implicit rounding')
        _require(integer==shot['start'],'Source adapter disagrees with the verified model')
    return result


def ranges(model):
    out=[];start=0
    for s in model['shots']:
        out.append({'id':s['id'],'timeline':[start,start+s['frames']],
                    'source':s['source']['path'],'source_range':[s['start'],s['start']+s['frames']],
                    'keep_audio':s['keep_audio']})
        start+=s['frames']
    return out


def compensated_ranges(left,right,delta,operation):
    """Pure source-frame plan; source identity/CFR proof remains in model()."""
    a=left['frames']+delta;b=right['frames']-delta;start=right['start']+delta
    _require(a>0 and b>0,operation+' must preserve two nonempty neighbours')
    _require(0<=start and start+b<=right['source']['frames'] and left['start']+a<=left['source']['frames'],
             operation+' exceeds verified original source handles')
    return a,start,b


def roll_health():
    left={'start':5,'frames':10,'source':{'frames':60}};right={'start':25,'frames':15,'source':{'frames':60}}
    measured=[compensated_ranges(left,right,d,'Roll') for d in (3,-3)]
    return {'status':'fixture-range-pass' if measured==[(13,28,12),(7,22,18)] else 'fixture-range-fail',
            'method':'pure positive/negative integer source-range fixture','measured':measured,
            'scope':'range math only; not source probing, transaction, pixels, PCM or human acceptance'}


def slide_health():
    left={'start':5,'frames':10,'source':{'frames':60}};right={'start':45,'frames':5,'source':{'frames':60}}
    measured=[compensated_ranges(left,right,d,'Slide') for d in (3,-3)]
    return {'status':'fixture-range-pass' if measured==[(13,48,2),(7,42,8)] else 'fixture-range-fail',
            'method':'pure positive/negative outer-neighbour source-range fixture','measured':measured,
            'scope':'range math only; not middle-shot invariance, source probing, transaction, pixels, PCM or human acceptance'}


def stage(document,op,path,feedback,reserved,request_ids):
    from .operation_registry import derive
    _require(path is not None,'Editorial operations require a document location')
    path=Path(path);before=model(document,path,feedback);fps=before['canvas']['fps']
    matches=[i for i,s in enumerate(before['shots']) if s['id']==op['target']]
    _require(len(matches)==1,'Target must identify one authored shot')
    index=matches[0];source=before['shots'][index];shot=document['shots'][index]
    old=copy.deepcopy(shot);start=source['start'];length=source['frames'];created=[];retired=[]
    affected=[op['target']];old_affected=None
    if op['op']=='split':
        at=_time(op['at'],fps);_require(0<at<length,'Split must produce two nonempty half-open ranges')
        _require(not source['keep_audio'],'Split with retained source audio needs a continuity/fade policy; unsupported')
        _require(op['operation_id'] not in request_ids,'Split operation_id was already used')
        identifier=derive('shot',op['operation_id'],shot['id'],'split.right')
        _require(identifier not in reserved,'Split right ID collides with current/retired identity')
        right=copy.deepcopy(shot);right.update(id=identifier,name=shot['name']+' (2)',in_s=(start+at)/fps,frames=length-at)
        _require(not any(s['name']==right['name'] for s in document['shots']),'Split right name collides')
        shot['frames']=at;document['shots'].insert(index+1,right);created=[identifier]
        reserved.add(identifier);request_ids.add(op['operation_id'])
    elif op['op']=='excise':
        _require(48000%fps==0 and len(document['shots'])<40 and sum(s['frames'] for s in document['shots'])<=120*fps,'Excise needs a <=120 s / <=40-fragment timeline with exact 48 kHz frame alignment')
        a=_time(op['start'],fps);b=_time(op['end'],fps)
        _require(0<a<b<length,'Excise requires two nonempty retained fragments and a nonempty half-open interior range')
        _require(op['source_sha256']==source['source']['sha256'],'Excise source SHA differs from accepted proposal')
        _require(op['audio_join']=='clip_fades','Excise requires explicit existing clip-fade join policy')
        _require(op['operation_id'] not in request_ids,'Excise operation_id was already used')
        identifier=derive('shot',op['operation_id'],shot['id'],'excise.right')
        _require(identifier not in reserved,'Excise right ID collides with current/retired identity')
        right=copy.deepcopy(shot);right.update(id=identifier,name=shot['name']+' (cut '+identifier[-8:]+')',in_s=(start+b)/fps,frames=length-b)
        _require(not any(s['name']==right['name'] for s in document['shots']),'Excise right name collides')
        shot['frames']=a;document['shots'].insert(index+1,right);created=[identifier]
        reserved.add(identifier);request_ids.add(op['operation_id'])
    elif op['op']=='slip':
        new=start+_time(op['delta'],fps)
        _require(0<=new and new+length<=source['source']['frames'],'Slip exceeds verified original source handles')
        shot['in_s']=new/fps
    elif op['op']=='trim':
        new=_time(op['source_start'],fps);n=_time(op['duration'],fps)
        _require(n>0 and new+n<=source['source']['frames'],'Trim exceeds verified original source handles')
        shot.update(in_s=new/fps,frames=n)
    elif op['op']=='roll':
        _require(index>0,'Roll requires an incoming shot with a previous neighbour')
        left=before['shots'][index-1];left_shot=document['shots'][index-1]
        _require(left['id']==op['previous'],'Stale roll adjacency; previous ID does not match')
        delta=_time(op['delta'],fps)
        a,new,b=compensated_ranges(left,source,delta,'Roll')
        affected=[left['id'],op['target']];old_affected=[copy.deepcopy(left_shot),copy.deepcopy(shot)]
        if delta:
            left_shot['frames']=a;shot.update(in_s=new/fps,frames=b)
    elif op['op']=='slide':
        _require(0<index<len(before['shots'])-1,'Slide requires a middle shot with both neighbours')
        left=before['shots'][index-1];right=before['shots'][index+1]
        _require(left['id']==op['previous'] and right['id']==op['next'],'Stale slide adjacency; previous/next IDs do not match')
        delta=_time(op['delta'],fps);a,new,c=compensated_ranges(left,right,delta,'Slide')
        affected=[left['id'],op['target'],right['id']];old_affected=copy.deepcopy(document['shots'][index-1:index+2])
        if delta:
            document['shots'][index-1]['frames']=a
            document['shots'][index+1].update(in_s=new/fps,frames=c)
    else:
        _require(len(document['shots'])>1,'Cannot ripple-delete the final shot')
        document['shots'].pop(index);retired=[shot['id']]
    after=model(document,path,feedback)
    proofs={s['source']['path']:s['source']['sha256'] for s in before['shots']}
    return {'op':op['op'],'target':op['target'],'affected_shot':op['target'],'temporal':True,
            'before':old,'after':[copy.deepcopy(s) for s in document['shots'] if s['id'] in affected+created],
            **({'affected_shots':affected,'before_affected':old_affected} if old_affected is not None else {}),
            'before_ranges':ranges(before),'after_ranges':ranges(after),
            'duration_delta':sum(s['frames'] for s in after['shots'])-sum(s['frames'] for s in before['shots']),
            'created_ids':created,'retired_ids':retired,'source_proofs':proofs,
            **({'lineage':{'origin':op['target'],'role':'excise.right' if op['op']=='excise' else 'split.right','right_id':created[0]}} if created else {}),
            **({'operation_id':op['operation_id']} if 'operation_id' in op else {})}


def verify_sources(changes):
    proofs={}
    for c in changes:
        for path,digest in c.get('source_proofs',{}).items():
            _require(path not in proofs or proofs[path]==digest,'Source proof changed within the staged batch')
            proofs[path]=digest
    for path,digest in proofs.items():
        stamp=_stamp(path)
        _require(I.sha(path)==digest and _stamp(path)==stamp,'Original source changed before publication: '+path)


def impact(before,after):
    def frames(d):return sum(s['frames'] for s in d['shots'])
    def video(d):return [(s.get('source'),s.get('in_s',0),s['frames'],s.get('transition'),s.get('speed',1)) for s in d['shots']]
    def audio(d):
        items=[];offset=0
        for s in d['shots']:
            if s.get('keep_audio'):items.append((offset,s.get('source'),s.get('in_s',0),s['frames'],s['keep_audio']))
            offset+=s['frames']
        return items+copy.deepcopy(d.get('audio',{}).get('clips',[]))
    return {'duration_changed':frames(before)!=frames(after),'source_maps_changed':video(before)!=video(after),'audio_changed':audio(before)!=audio(after)}
