"""J3d incoming-only dissolve boundaries over verified J2a plain source cuts."""
import copy
from . import editorial

NAMES=('transition_edit',)
MAX_FRAMES=48
TAIL_BUDGET=256*1024*1024
CONDITIONS=['Studio JSON; transition-only batches over J2a verified plain original-source integer-CFR cuts',
            'only explicit dissolve/type/frames transitions (1..48); no implicit/default/foreign transition conversion',
            'target is incoming shot; previous ID must equal its immediate predecessor; first-shot transition refuses',
            'transition occupies incoming [0,n); n <= incoming length; outgoing original tail handles required',
            'linear progress (i+1)/(n+1); fixed cut/durations; no audio crossfade, freeze or black fill',
            'unscaled simultaneous RGB tails <=256 MiB; no effects/layers/recipes/curves/captions/planning/feedback anchors',
            'null removes an existing supported dissolve; source proofs rechecked before publish',
            'J1 CAS/protection/validation/atomic publication/journal/exact undo; C1 interchange separately supports silent picture']


def transition_schema(shape):
    return shape({'type':{'const':'dissolve'},'frames':{'type':'integer','minimum':1,'maximum':MAX_FRAMES}})


def schemas(identity,shape):
    return {'transition_edit':shape({'op':{'const':'transition_edit'},'target':identity,'previous':identity,
                                    'transition':{'anyOf':[transition_schema(shape),{'type':'null'}]}})}


def schedule(model,document):
    """Prove original handles and return the actual half-open composite intervals."""
    require=editorial._require;rows=[];boundary=0;counts=[]
    for i,(shot,verified) in enumerate(zip(document['shots'],model['shots'])):
        value=shot.get('transition');n=0
        if 'transition' in shot:
            require(isinstance(value,dict) and set(value)=={'type','frames'} and value['type']=='dissolve',
                    'Only explicit dissolve/type/frames transitions are supported')
            n=value['frames'];require(type(n) is int and 1<=n<=MAX_FRAMES,'Dissolve length must be an integer in 1..48')
            require(i>0,'First shot has no incoming boundary')
            require(n<=verified['frames'],'Dissolve exceeds incoming duration; no implicit clipping')
            previous=model['shots'][i-1];tail=previous['start']+previous['frames']
            require(tail+n<=previous['source']['frames'],'Dissolve exceeds verified outgoing original source handles')
            rows.append({'previous':previous['id'],'target':verified['id'],'timeline':[boundary,boundary+n],
                         'outgoing_source':{'path':previous['source']['path'],'frames':[tail,tail+n]},
                         'incoming_source':{'path':verified['source']['path'],'frames':[verified['start'],verified['start']+n]}})
        counts.append(n);boundary+=verified['frames']
    canvas=model['canvas'];peak=max((counts[i]+(counts[i+1] if i+1<len(counts) else 0) for i in range(len(counts))),default=0)*canvas['width']*canvas['height']*3
    require(peak<=TAIL_BUDGET,'Dissolve RGB tails exceed the 256 MiB unscaled profile budget')
    return rows,peak


def model(document,path,feedback):
    normalized=copy.deepcopy(document)
    for shot in normalized.get('shots',[]):shot.pop('transition',None)
    verified=editorial.model(normalized,path,feedback)
    rows,peak=schedule(verified,document)
    return verified,rows,peak


def stage(document,op,path,feedback):
    require=editorial._require;require(path is not None,'Transition edits require a document location')
    before,old_rows,old_peak=model(document,path,feedback)
    positions=[i for i,shot in enumerate(before['shots']) if shot['id']==op['target']]
    require(len(positions)==1,'Transition target must identify an authored shot')
    i=positions[0];require(i>0,'First shot has no incoming boundary')
    require(before['shots'][i-1]['id']==op['previous'],'Stale boundary adjacency; previous ID does not match')
    shot=document['shots'][i];present='transition' in shot;old=copy.deepcopy(shot.get('transition'))
    if op['transition'] is None:
        require(present,'No authored transition to remove');shot.pop('transition')
    else:shot['transition']=copy.deepcopy(op['transition'])
    after,new_rows,new_peak=model(document,path,feedback)
    boundary=sum(s['frames'] for s in before['shots'][:i]);span=max((old or {}).get('frames',0),(op['transition'] or {}).get('frames',0))
    return {'op':op['op'],'target':op['target'],'affected_shot':op['target'],'affected_shots':[op['previous'],op['target']],
            'temporal':True,'before_present':present,'before':old,'after':copy.deepcopy(op['transition']),
            'affected_timeline_frames':[boundary,boundary+span],'duration_delta':0,
            'before_composites':old_rows,'after_composites':new_rows,'peak_rgb_tail_bytes':max(old_peak,new_peak),
            'source_proofs':{s['source']['path']:s['source']['sha256'] for s in before['shots']}}


def health():
    source={'path':'generated','frames':60}
    shots=[{'id':'a','frames':10,'start':5,'source':source},{'id':'b','frames':15,'start':25,'source':source}]
    rows,peak=schedule({'canvas':{'width':96,'height':64},'shots':shots},
                       {'shots':[{}, {'transition':{'type':'dissolve','frames':4}}]})
    return {'status':'fixture-contract-pass' if rows[0]['timeline']==[10,14] and rows[0]['outgoing_source']['frames']==[15,19] else 'fixture-contract-fail',
            'method':'pure generated source-handle/interval fixture','timeline':rows[0]['timeline'],'peak_rgb_tail_bytes':peak,
            'scope':'contract only; not source probing, publication, renderer or human quality'}
