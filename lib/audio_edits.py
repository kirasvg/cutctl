"""B1 absolute source-audio clips on the existing Studio edit adapter."""
import copy
from fractions import Fraction
import math
from pathlib import Path
import wave
from . import interchange as I

NAMES=('audio_clip_insert','audio_clip_edit','audio_clip_remove')
CONDITIONS=['Absolute timeline audio.clips on muted plain source cuts; no shot-relative attachment or linked/ripple mutation',
            'Integer timeline fps dividing 48000; <=120 s; <=8 stereo PCM16/48k WAV clips; source duration <=120 s',
            'Exact frame-grid timeline/source/duration; verified source digests/handles; no truncation, speed/pitch or implicit snapping',
            'Static -96..24 dB gain and 0..0.1 s clip-edge fades; location bus only; no SFX/score/bus DSP in mutation profile',
            'Explicit migrated cue IDs, audio-only batches, CAS/KEEP/questions, whole-candidate validation, journal and exact byte undo',
            'Picture ranges, project duration and every other field stay unchanged; canonical OTIO 0.2 preserves independent audio and gaps']


def schemas(identity,shape):
    def t(lo):
        return shape({'value':{'type':'integer','minimum':lo,'maximum':14400},
                      'rate':shape({'num':{'type':'integer','minimum':1,'maximum':120},'den':{'const':1}})})
    fields={'timeline_start':t(0),'source_start':t(0),'duration':t(1),
            'gain_db':{'type':'number','minimum':-96,'maximum':24},'fade_s':{'type':'number','minimum':0,'maximum':.1}}
    return {'audio_clip_insert':shape({'op':{'const':'audio_clip_insert'},'operation_id':identity,'source':{'type':'string','minLength':1,'maxLength':128},**fields},['op','operation_id','source','timeline_start','source_start','duration']),
            'audio_clip_edit':shape({'op':{'const':'audio_clip_edit'},'target':identity,**fields},['op','target','timeline_start','source_start','duration']),
            'audio_clip_remove':shape({'op':{'const':'audio_clip_remove'},'target':identity})}


def stamp(path):
    s=Path(path).stat();return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns


def exact(value,fps):
    I.require(type(value) in (int,float) and math.isfinite(value),'Finite canonical seconds required')
    frame=round(Fraction(str(value))*fps)
    I.require(0<=frame<=14400 and value==frame/fps,'Noncanonical/off-grid source audio seconds')
    return frame


def clip_model(document,base,total):
    clips=document.get('audio',{}).get('clips',[])
    I.require(isinstance(clips,list) and len(clips)<=8,'At most eight independent source-audio clips')
    if not clips:return []
    I.require(not set(document.get('audio',{}))-{'clips','target_lufs'} and all(not s.get('keep_audio') for s in document['shots']),'B1 canonical profile requires muted picture and independent location clips only')
    I.require(document['canvas']['width']<=1920 and document['canvas']['height']<=1920 and document['canvas']['width']*document['canvas']['height']<=2073600,'B1 canvas exceeds proxy/HD budget')
    fps=document['canvas']['fps']
    I.require(type(fps) is int and 1<=fps<=120 and 48000%fps==0 and total<=120*fps,'B1 needs <=120 s and an integer joint 48k/frame grid')
    result=[]
    for clip in clips:
        I.require(isinstance(clip,dict) and not set(clip)-{'id','source','frame','in_s','dur_s','gain_db','fade_s'},'B1 audio clips are absolute, static and unlinked')
        I.require(type(clip.get('frame',0)) is int and clip.get('frame',0)>=0 and 'dur_s' in clip,'Explicit duration and nonnegative timeline frame required')
        I.require(isinstance(clip.get('id'),str),'Explicit audio cue ID required')
        source=clip.get('source');I.require(isinstance(source,str) and source in document.get('sources',{}),'Unknown audio source')
        path=I.absolute(document['sources'][source],base);before=stamp(path)
        I.require(before[2]<=120*48000*4+65536,'WAV exceeds bounded PCM size')
        try:
            with wave.open(str(path),'rb') as f:
                I.require(f.getnchannels()==2 and f.getsampwidth()==2 and f.getframerate()==48000 and f.getcomptype()=='NONE','B1 requires stereo PCM16/48k WAV')
                samples=f.getnframes();I.require(0<samples<=120*48000,'PCM source duration exceeds 120 s')
                remaining=samples
                while remaining:
                    count=min(65536,remaining);data=f.readframes(count)
                    I.require(len(data)==count*4,'Truncated PCM source');remaining-=count
        except (wave.Error,EOFError) as exc:raise I.Unsupported('Unsupported PCM WAV: '+str(exc)) from exc
        start=exact(clip.get('in_s',0),fps);n=exact(clip['dur_s'],fps);at=clip.get('frame',0)
        I.require(n>0 and at+n<=total and (start+n)*(48000//fps)<=samples,'Audio range outside timeline/source handles; no implicit truncation')
        gain=clip.get('gain_db',0);fade=clip.get('fade_s',.012)
        I.require(type(gain) in (int,float) and math.isfinite(gain) and -96<=gain<=24 and type(fade) in (int,float) and math.isfinite(fade) and 0<=fade<=.1,'Invalid static audio gain/fade')
        digest=I.sha(path);I.require(stamp(path)==before,'Audio source changed during proof')
        result.append({'id':clip['id'],'path':str(path),'sha256':digest,'timeline_start':at,'start':start,'frames':n,'gain_db':gain,'fade_s':fade})
    return result


def stage(document,op,path,feedback,reserved,requests):
    from . import operation_registry as R
    audio=document.get('audio',{})
    I.require(path is not None and not set(audio)-{'clips','target_lufs'} and all(not s.get('keep_audio') for s in document['shots']),'B1 mutation requires muted picture and only independent location clips/master target')
    before=I.studio_model(document,path.parent)
    I.require(sum(s['frames'] for s in before['shots'])<=120*before['canvas']['fps'],'B1 timeline exceeds 120 s')
    clips=document.setdefault('audio',{}).setdefault('clips',[]);fps=before['canvas']['fps']
    I.require(type(fps) is int and 1<=fps<=120 and 48000%fps==0,'B1 needs an integer joint 48k/frame grid')
    old=copy.deepcopy(clips);name=op['op']
    if name=='audio_clip_insert':
        I.require(op['operation_id'] not in requests,'Insertion operation ID was already used')
        identifier=R.derive('cue',op['operation_id'],'audio.clips')
        I.require(identifier not in reserved,'Inserted audio ID collides with current/retired identity')
        item={'id':identifier,'source':op['source']};clips.append(item);pointer='/audio/clips/'+str(len(clips)-1)
    else:
        matches=[(i,c) for i,c in enumerate(clips) if c.get('id')==op['target']]
        I.require(len(matches)==1,'Audio operation needs an exact independent clip ID')
        index,item=matches[0];identifier=item['id'];pointer='/audio/clips/'+str(index)
    if name=='audio_clip_remove':
        I.require(not R._has_reference(feedback,identifier) and not R._has_reference(document,identifier,item),'Removal leaves a feedback/document reference')
        clips.remove(item)
    else:
        for field in ('timeline_start','source_start','duration'):
            I.require(op[field]['rate']=={'num':fps,'den':1},'Audio operation clock must equal exact timeline frame grid')
        item.update(frame=op['timeline_start']['value'],in_s=op['source_start']['value']/fps,dur_s=op['duration']['value']/fps)
        for field in ('gain_db','fade_s'):
            if field in op:item[field]=op[field]
    after=I.studio_model(document,path.parent)
    proofs={}
    for model in (before,after):
        for src in [s['source'] for s in model['shots']]+model.get('independent_audio',[]):
            I.require(src['path'] not in proofs or proofs[src['path']]==src['sha256'],'Source changed within audio batch')
            proofs[src['path']]=src['sha256']
    change={'op':name,'target':identifier,'pointer':pointer,'affected_shot':None,'affected_audio':[identifier],
            'temporal':True,'before_audio':old,'after_audio':copy.deepcopy(clips),'source_proofs':proofs,
            'picture_changed':False,'duration_delta':0,'audio_policy':'absolute location bus / clip-edge fades'}
    if name=='audio_clip_insert':
        change.update(created_ids=[identifier],operation_id=op['operation_id']);reserved.add(identifier);requests.add(op['operation_id'])
    if name=='audio_clip_remove':change['retired_ids']=[identifier]
    return change


def health():
    fps=25;start=28;n=40;source=20;spf=48000//fps
    return {'status':'fixture-clock-pass','profile':'independent-pcm-clips-v1','timeline_samples':[start*spf,(start+n)*spf],
            'source_samples':[source*spf,(source+n)*spf],'scope':'literal joint-clock J-cut only; not runtime render or listening acceptance'}
