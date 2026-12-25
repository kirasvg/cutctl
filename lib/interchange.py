"""Strict source-linked OTIO/FFmpeg interchange subset; no studio renderer dependency.

Unsupported features refuse, rather than becoming a falsely faithful baked export.
Time and gains in the namespaced metadata are part of this experimental contract.
"""
import copy
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess
from urllib.parse import urlparse, unquote

from . import diagnostics as D


class Unsupported(ValueError):
    code='interchange.unsupported'


def require(condition, message):
    if not condition: raise Unsupported(message)


def integer(value, minimum=0):
    return isinstance(value,int) and not isinstance(value,bool) and value>=minimum


def sha(path):
    from .fsutil import sha256_file
    return sha256_file(path)


def command(args):
    r=subprocess.run(args,capture_output=True,text=True)
    require(r.returncode==0,r.stderr[-2000:])
    return r.stdout


def source_info(path, preview=False):
    """Verify zero-origin CFR packet PTS and one-packet-per-frame supported media."""
    path=Path(path).resolve();require(path.is_file(),'Missing source: '+str(path))
    j=json.loads(command(['ffprobe','-v','error','-show_streams','-of','json',str(path)]))
    video=next((s for s in j['streams'] if s.get('codec_type')=='video' and not s.get('disposition',{}).get('attached_pic')),None)
    require(video is not None,'Source has no video')
    rate=Fraction(video.get('avg_frame_rate','0/1'));require(rate>0,'Unknown source rate')
    require((preview and video.get('pix_fmt') in ('yuv420p10le','yuv422p10le','yuv444p10le','p010le')) or video.get('pix_fmt') in ('yuv420p','yuv422p','yuv444p','yuvj420p','yuvj422p','yuvj444p','rgb24','bgr24','bgr0','rgb0','gbrp','gray','nv12'),'Only 8-bit SDR source formats are supported')
    require(video.get('color_transfer','unknown') not in ('smpte2084','arib-std-b67'),'HDR is unsupported')
    timestamps=command(['ffprobe','-v','error','-select_streams','v:0','-show_entries','packet=pts_time','-of','csv=p=0',str(path)])
    stamps=[]
    for line in timestamps.splitlines():
        token=line.split(',')[0].strip()
        if token:
            try:stamps.append(float(token))
            except ValueError:raise Unsupported('Unknown frame timestamp')
    stamps.sort()  # packet order can be decode order for B-frames
    require(video.get('codec_name') in ('h264','hevc','ffv1','prores','rawvideo','mpeg4'),'Unsupported packet/frame mapping codec')
    require(bool(stamps),'No video packets')
    advertised=video.get('nb_frames')
    require(not advertised or advertised=='N/A' or int(advertised)==len(stamps),'Packet/frame count mismatch')
    require(all(abs(t-i/float(rate))<=max(0.0001,0.002/float(rate)) for i,t in enumerate(stamps)),'VFR/nonzero-origin media needs an explicit mapping; unsupported in v0')
    rotation=int(video.get('tags',{}).get('rotate',0))
    for side in video.get('side_data_list',[]):
        if 'rotation' in side:rotation=round(float(side['rotation']))
    require(rotation%90==0,'Non-right-angle rotation unsupported')
    w,h=video['width'],video['height']
    if abs(rotation)%180==90:w,h=h,w
    require(video.get('sample_aspect_ratio','1:1') in ('1:1','N/A','0:1'),'Non-square pixels unsupported')
    return {'path':str(path),'sha256':sha(path),'rate':{'num':rate.numerator,'den':rate.denominator},'frames':len(stamps),'width':w,'height':h,'rotation':rotation,'pix_fmt':video.get('pix_fmt'),'audio':any(s.get('codec_type')=='audio' for s in j['streams'])}


def absolute(path,base):
    p=Path(path).expanduser()
    return p.resolve() if p.is_absolute() else (base/p).resolve()


def rt(n,fps):return {'OTIO_SCHEMA':'RationalTime.1','value':n,'rate':fps}
def tr(start,n,fps):return {'OTIO_SCHEMA':'TimeRange.1','start_time':rt(start,fps),'duration':rt(n,fps)}


SPEED_RANGE=(0.1,10)


# How a LinearTimeWarp clip's source_range.duration is counted: 'timeline' (OTIO core:
# the clip occupies that many frames on its track) or 'source' (frames read from media).
# Set from tools/resolve_speed_probe.py measured in Resolve.
RETIME_RANGE='timeline'


def retime_duration(frames,speed):
    if RETIME_RANGE=='timeline':return frames
    n=frames*speed;require(abs(n-round(n))<1e-9,'Retimed shot must read a whole number of source frames for Resolve')
    return round(n)


def time_warp(speed):
    return {'OTIO_SCHEMA':'LinearTimeWarp.1','name':'speed','effect_name':'LinearTimeWarp','metadata':{},'time_scalar':speed}


def source_frames(frames,speed):
    """Source frames a constant-speed shot reads: the last sample plus one spare frame
    that FFmpeg's fps filter looks at before it settles the final output frame."""
    if speed==1:return frames
    return math.ceil((frames-1)*speed-1e-9)+2


def studio_model(document, base, *, source_probe=None):
    from . import entities
    require(not entities.errors(document),'; '.join(entities.errors(document)))
    require(not set(document)-{'schema','canvas','sources','shots','audio','seed','profile','title','platform'},'Unsupported studio extension (bpm/captions/planning timing/other top-level keys)')
    canvas=document.get('canvas',{});require(set(canvas)=={'width','height','fps'},'Canvas must specify width, height, fps only')
    fps=canvas['fps'];require(integer(fps,1),'Interchange v0 requires integer timeline fps')
    require(all(integer(canvas[k],2) and canvas[k]%2==0 for k in ('width','height')),'Canvas must have positive even dimensions')
    audio=document.get('audio',{});require(not set(audio)-{'sfx','clips','target_lufs'},'Unsupported audio bus: only source location audio and file SFX')
    from . import policy
    target=policy.resolve(dict(document,_edit_dir=str(base)))[2];require(isinstance(target,(int,float)) and not isinstance(target,bool) and math.isfinite(target) and -70<=target<=-5,'target_lufs must be in FFmpeg loudnorm range [-70,-5]')
    media={};shots=[];names=set();ids=set()
    def identity(item):
        require(isinstance(item.get('id'),str) and item['id'] not in ids,'Explicit unique IDs required before interchange');ids.add(item['id'])
    for s in document.get('shots',[]):
        require(not set(s)-{'id','name','note','source','in_s','frames','keep_audio','focus','transition','speed'},'Unsupported shot extension; no effects, layers, animated retime or matte baking')
        identity(s);require(s.get('name') not in names and isinstance(s.get('name'),str),'Unique shot names required');names.add(s['name'])
        require(integer(s.get('frames'),1),'Positive integer shot frames required')
        key=s.get('source');require(key in document.get('sources',{}),'Shot needs original source')
        if key not in media:media[key]=(source_probe or source_info)(absolute(document['sources'][key],base))
        src=media[key];require(src['rate']=={'num':fps,'den':1},'Source and timeline rates must match in v0')
        start=Fraction(str(s.get('in_s',0)))*fps;require(abs(float(start)-round(start))<1e-7,'Source start must be frame aligned');start=round(start)
        speed=s.get('speed',1)
        require(isinstance(speed,(int,float)) and not isinstance(speed,bool) and math.isfinite(speed) and SPEED_RANGE[0]<=speed<=SPEED_RANGE[1],
                'Constant speed between %g and %g required; animated speed curves stay in Studio render'%SPEED_RANGE)
        require(start>=0 and start+source_frames(s['frames'],speed)<=src['frames'],'Source range outside media')
        focus=s.get('focus',[.5,.5]);require(isinstance(focus,list) and len(focus)==2 and all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and 0<=v<=1 for v in focus),'Static bounded focus required')
        keep=s.get('keep_audio',False);require(isinstance(keep,(bool,int,float)) and math.isfinite(keep),'Static location gain required')
        require(speed==1 or keep is False,'Location audio needs speed 1; retimed shots are picture only')
        if speed!=1:retime_duration(s['frames'],speed)
        shots.append({'id':s['id'],'name':s['name'],'start':start,'frames':s['frames'],'source':src,'focus':focus,'keep_audio':keep,'note':s.get('note',''),**({'speed':speed} if speed!=1 else {})})
    require(bool(shots),'At least one shot required')
    cues=[]
    for cue in audio.get('sfx',[]):
        require(not set(cue)-{'id','file','shot','frame','gain_db','dur_s'},'Only external file SFX without treatments supported')
        identity(cue);require(cue.get('shot') in names,'Cue must be anchored to an existing shot')
        require(integer(cue.get('frame',0)),'Cue frame must be nonnegative integer')
        shot=next(s for s in shots if s['name']==cue['shot']);require(cue.get('frame',0)<shot['frames'],'Cue starts outside shot')
        require(isinstance(cue.get('file'),str),'Interchange needs file SFX; synthesis unsupported')
        file=absolute(cue['file'],base);require(file.is_file(),'Missing cue file')
        probe=json.loads(command(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(file)]))
        require(any(s['codec_type']=='audio' for s in probe['streams']),'Cue file has no audio')
        available=float(probe['format']['duration']);start=0;gain=cue.get('gain_db',0)
        # Without dur_s, play the whole file rounded down to whole frames (files rarely end on a frame).
        duration=cue['dur_s'] if 'dur_s' in cue else math.floor((available-start)*fps+1e-9)/fps
        require(duration>0,'Cue file is shorter than one frame')
        require(all(isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) for x in (start,duration,gain)),'Invalid cue numbers')
        require(start>=0 and duration>0 and start+duration<=available+1e-6 and -96<=gain<=24,'Cue bounds/gain invalid')
        require(abs(start*fps-round(start*fps))<1e-7 and abs(duration*fps-round(duration*fps))<1e-7,'Cue ranges must be frame aligned')
        cues.append({'id':cue['id'],'path':str(file),'sha256':sha(file),'shot_id':shot['id'],'frame':cue.get('frame',0),'start':round(start*fps),'frames':round(duration*fps),'gain_db':gain})
    from . import audio_edits
    independent=audio_edits.clip_model(document,base,sum(s['frames'] for s in shots))
    for clip in independent:identity(clip)
    result={'canvas':dict(canvas),'shots':shots,'cues':cues,'target_lufs':target}
    if independent:result['independent_audio']=independent
    if any('transition' in shot for shot in document['shots']):
        from . import boundary_edits
        require(not audio.get('clips') and not cues and all(not shot['keep_audio'] for shot in shots),
                'C1 transition interchange requires silent picture')
        require(not any('speed' in shot for shot in shots),'C1 transition interchange does not carry retimed shots')
        boundary_edits.schedule(result,document)
        for authored,shot in zip(document['shots'],shots):
            if 'transition' in authored:shot['transition']=copy.deepcopy(authored['transition'])
    return result


def _clip(name,path,start,n,fps,meta,source_meta):
    return {'OTIO_SCHEMA':'Clip.1','name':name,'enabled':True,'effects':[],'markers':[],
            'metadata':{'oep':copy.deepcopy(meta)},'source_range':tr(start,n,fps),
            'media_reference':{'OTIO_SCHEMA':'ExternalReference.1','target_url':Path(path).as_uri(),'metadata':{'oep':copy.deepcopy(source_meta)},'available_range':None}}


def dissolve_item(n,fps):
    return {'OTIO_SCHEMA':'Transition.1','name':'Dissolve','metadata':{},
            'transition_type':'SMPTE_Dissolve','in_offset':rt(0,fps),'out_offset':rt(n,fps)}


def dissolve_frames(item,fps,read_frames):
    require(set(item) <= {'OTIO_SCHEMA','name','metadata','transition_type','in_offset','out_offset'}
            and item.get('OTIO_SCHEMA')=='Transition.1'
            and item.get('transition_type')=='SMPTE_Dissolve'
            and item.get('metadata',{})=={} and isinstance(item.get('name',''),str)
            and len(item.get('name',''))<=256,
            'C1 requires a plain SMPTE_Dissolve transition')
    require(read_frames(item['in_offset'],fps)==0,
            'C1 cannot represent pre-cut overlap; in_offset must be zero')
    n=read_frames(item['out_offset'],fps)
    require(1<=n<=48,'C1 dissolve requires 1..48 outgoing handle frames')
    return n


def canonical_frames(item,fps):
    require(item.get('OTIO_SCHEMA')=='RationalTime.1' and item.get('rate')==fps
            and integer(item.get('value')), 'Invalid canonical transition offset')
    return item['value']


def from_model(model):
    fps=model['canvas']['fps'];video=[];tracks=[]
    def track(kind,name,items):
        return {'OTIO_SCHEMA':'Track.1','kind':kind,'name':name,'enabled':True,'effects':[],'markers':[],'source_range':None,'metadata':{},'children':items}
    starts={};at=0
    for s in model['shots']:
        starts[s['id']]=at;at+=s['frames']
        if 'transition' in s:video.append(dissolve_item(s['transition']['frames'],fps))
        if 'speed' in s:
            clip=_clip(s['name'],s['source']['path'],s['start'],retime_duration(s['frames'],s['speed']),fps,{k:s[k] for k in ('id','focus','keep_audio','note','frames')},s['source'])
            clip['effects']=[time_warp(s['speed'])];video.append(clip)
        else:video.append(_clip(s['name'],s['source']['path'],s['start'],s['frames'],fps,{k:s[k] for k in ('id','focus','keep_audio','note')},s['source']))
    tracks.append(track('Video','Shots',video))
    for c in model['cues']:
        offset=starts[c['shot_id']]+c['frame'];items=[]
        if offset:items.append({'OTIO_SCHEMA':'Gap.1','name':'offset','source_range':tr(0,offset,fps),'effects':[],'markers':[],'metadata':{}})
        items.append(_clip(c['id'],c['path'],c['start'],c['frames'],fps,{k:c[k] for k in ('id','shot_id','frame','gain_db')},{'sha256':c['sha256']}))
        tracks.append(track('Audio',c['id'],items))
    for c in model.get('independent_audio',[]):
        from . import entities
        def gap(n,role):
            return {'OTIO_SCHEMA':'Gap.1','name':role,'source_range':tr(0,n,fps),'effects':[],'markers':[],
                    'metadata':{'oep':{'id':entities.derived(c['id'],role)}}}
        items=[]
        if c['timeline_start']:items.append(gap(c['timeline_start'],'leading-gap'))
        items.append(_clip(c['id'],c['path'],c['start'],c['frames'],fps,
                     {**{k:c[k] for k in ('id','timeline_start','gain_db','fade_s')},'role':'independent_audio'},
                     {'sha256':c['sha256']}))
        tail=at-c['timeline_start']-c['frames']
        if tail:items.append(gap(tail,'trailing-gap'))
        row=track('Audio',c['id'],items)
        row['metadata']={'oep':{'id':entities.derived(c['id'],'independent-audio-track'),'role':'independent_audio'}}
        tracks.append(row)
    return {'OTIO_SCHEMA':'Timeline.1','name':'OEP source-linked slice','global_start_time':rt(0,fps),'metadata':{'oep':{'schema':('oep.otio/0.3' if any('transition' in s for s in model['shots']) else 'oep.otio/0.4' if any('speed' in s for s in model['shots']) else 'oep.otio/0.2' if model.get('independent_audio') else 'oep.otio/0.1'),**({'audio_profile':'independent-pcm-clips-v1'} if model.get('independent_audio') else {}),'canvas':model['canvas'],'target_lufs':model['target_lufs'],'losses':[],'feedback':copy.deepcopy(model.get('feedback',{'keeps':[],'pending_questions':[]}))}},
            'tracks':{'OTIO_SCHEMA':'Stack.1','name':'tracks','enabled':True,'effects':[],'markers':[],'source_range':None,'metadata':{},'children':tracks}}


def _time_range(item,fps):
    r=item['source_range'];require(r.get('OTIO_SCHEMA')=='TimeRange.1','Invalid source range')
    for t in (r['start_time'],r['duration']):
        require(t.get('OTIO_SCHEMA')=='RationalTime.1' and t.get('rate')==fps and integer(t.get('value')),'Invalid RationalTime or mismatched rate')
    require(r['duration']['value']>0,'Empty duration')
    return r['start_time']['value'],r['duration']['value']


def parse(document,base):
    """Accept exactly our emitted subset, then revalidate every original source hash."""
    require(document.get('OTIO_SCHEMA')=='Timeline.1','Expected Timeline.1')
    meta=document.get('metadata',{}).get('oep',{});require(meta.get('schema') in ('oep.otio/0.1','oep.otio/0.2','oep.otio/0.3','oep.otio/0.4'),'Expected known source-linked OEP OTIO, not baked export')
    if meta['schema']=='oep.otio/0.2':require(meta.get('audio_profile')=='independent-pcm-clips-v1','Unknown OTIO 0.2 audio profile')
    require(meta.get('losses')==[],'Document reports unsupported losses')
    canvas=meta['canvas'];fps=canvas['fps'];stack=document['tracks'];tracks=stack['children']
    require(stack.get('OTIO_SCHEMA')=='Stack.1' and stack.get('enabled') is True and not stack.get('effects') and not stack.get('source_range'),'Unsupported stack')
    require(bool(tracks) and tracks[0]['kind']=='Video' and all(t['kind']=='Audio' for t in tracks[1:]),'Only one leading video track plus cue tracks supported')
    if meta['schema']=='oep.otio/0.3':require(len(tracks)==1,'C1 canonical timeline requires one video track')
    studio={'canvas':canvas,'profile':'neutral','sources':{},'shots':[],'audio':{'target_lufs':meta['target_lufs'],**({'sfx':[]} if meta['schema'] in ('oep.otio/0.1','oep.otio/0.4') else {})}}
    expected={};starts={};at=0
    for k,track in enumerate(tracks):
        require(track.get('OTIO_SCHEMA')=='Track.1' and track.get('enabled') is True and not track.get('effects') and not track.get('source_range'),'Unsupported track modification')
        items=track['children']
        if k==0:
            pending=None
            for i,clip in enumerate(items):
                if clip.get('OTIO_SCHEMA')=='Transition.1':
                    require(meta['schema']=='oep.otio/0.3' and studio['shots'] and pending is None,
                            'C1 dissolve must sit between two picture clips')
                    pending=dissolve_frames(clip,fps,canonical_frames)
                    continue
                require(clip.get('OTIO_SCHEMA')=='Clip.1','Only cut clips in video track')
                m=clip['metadata']['oep'];start,n=_time_range(clip,fps);ref=clip['media_reference'];url=urlparse(ref['target_url']);require(url.scheme=='file' and url.netloc in ('','localhost'),'Local original source URI required')
                source='s%d'%i;studio['sources'][source]=unquote(url.path)
                retime={}
                if clip.get('effects'):
                    warp=clip['effects']
                    require(meta['schema']=='oep.otio/0.4' and len(warp)==1 and warp[0].get('OTIO_SCHEMA')=='LinearTimeWarp.1','Unsupported OTIO effect: only one LinearTimeWarp per clip')
                    speed=warp[0].get('time_scalar');require(isinstance(speed,(int,float)) and not isinstance(speed,bool),'LinearTimeWarp needs a numeric time_scalar')
                    require(integer(m.get('frames'),1),'Retimed clip needs its timeline length in metadata')
                    retime={'speed':speed};n=m['frames']
                studio['shots'].append({'id':m['id'],'name':clip['name'],'source':source,'in_s':start/fps,'frames':n,'focus':m['focus'],'keep_audio':m['keep_audio'],'note':m['note'],**retime})
                if pending is not None:
                    studio['shots'][-1]['transition']={'type':'dissolve','frames':pending}
                    pending=None
                expected[m['id']]=ref['metadata']['oep']['sha256'];starts[m['id']]=at;at+=n
            require(pending is None,'C1 dissolve cannot end a track')
        else:
            independent=[x for x in items if x.get('OTIO_SCHEMA')=='Clip.1' and x.get('metadata',{}).get('oep',{}).get('role')=='independent_audio']
            if independent:
                require(meta['schema']=='oep.otio/0.2' and len(independent)==1 and 1<=len(items)<=3,'One independent clip with explicit leading/trailing gaps required')
                clip=independent[0];m=clip['metadata']['oep'];start,n=_time_range(clip,fps);position=items.index(clip);offset=0
                require(position in (0,1),'Independent clip needs at most one leading gap')
                if position:
                    require(items[0].get('OTIO_SCHEMA')=='Gap.1','Leading audio gap required');gs,offset=_time_range(items[0],fps);require(gs==0,'Gap start must be zero')
                require(offset==m['timeline_start'],'Independent audio placement metadata differs')
                ref=clip['media_reference'];url=urlparse(ref['target_url']);require(url.scheme=='file' and url.netloc in ('','localhost'),'Independent audio needs local source URI')
                key='independent_%d'%k;studio['sources'][key]=unquote(url.path)
                studio['audio'].setdefault('clips',[]).append({'id':m['id'],'source':key,'frame':offset,'in_s':start/fps,'dur_s':n/fps,'gain_db':m['gain_db'],'fade_s':m['fade_s']})
                expected[m['id']]=ref['metadata']['oep']['sha256'];continue
            require(1<=len(items)<=2,'One cue with optional gap per audio track')
            clip=items[-1];m=clip['metadata']['oep'];start,n=_time_range(clip,fps)
            offset=0
            if len(items)==2:
                require(items[0].get('OTIO_SCHEMA')=='Gap.1','Unsupported audio gap');gs,offset=_time_range(items[0],fps);require(gs==0,'Gap start must be zero')
            require(m['shot_id'] in starts and offset==starts[m['shot_id']]+m['frame'],'Cue offset disagrees with shot-relative anchor')
            name=next(s['name'] for s in studio['shots'] if s['id']==m['shot_id'])
            ref=clip['media_reference'];url=urlparse(ref['target_url']);require(url.scheme=='file' and url.netloc in ('','localhost'),'Cue needs local file URI')
            studio['audio']['sfx'].append({'id':m['id'],'file':unquote(url.path),'shot':name,'frame':m['frame'],'dur_s':n/fps,'gain_db':m['gain_db']})
            expected[m['id']]=ref['metadata']['oep']['sha256']
    model=studio_model(studio,base)
    feedback=meta.get('feedback')
    require(isinstance(feedback,dict) and set(feedback)=={'keeps','pending_questions'} and all(isinstance(feedback[k],list) for k in feedback),'Malformed feedback snapshot')
    model['feedback']=copy.deepcopy(feedback)
    for s in model['shots']:require(s['source']['sha256']==expected[s['id']],'Source identity mismatch: '+s['id'])
    for c in model['cues']+model.get('independent_audio',[]):require(c['sha256']==expected[c['id']],'Cue identity mismatch: '+c['id'])
    # A canonical structural comparison catches every unsupported effect, property,
    # alternate media representation, metadata or range rather than silently dropping it.
    require(document==from_model(model),'Unsupported OTIO modification or metadata; canonical v0 subset required')
    return model


def gain(document,target,value):
    require(not document.get('OTIO_SCHEMA') or document.get('metadata',{}).get('oep',{}).get('schema')=='oep.otio/0.1','Legacy OTIO mutations only; use Studio audio_clip operations for 0.2')
    matches=[t['children'][-1] for t in document['tracks']['children'][1:] if t['children'][-1].get('metadata',{}).get('oep',{}).get('id')==target]
    require(len(matches)==1,'Gain must name an existing cue ID');matches[0]['metadata']['oep']['gain_db']=value


def _frames(time,fps):
    require(isinstance(time,dict) and set(time)=={'value','rate'},'Time needs value and rational rate')
    rate=time['rate'];require(isinstance(rate,dict) and set(rate)=={'num','den'} and integer(rate['num'],1) and integer(rate['den'],1),'Invalid rational rate')
    require(integer(time['value']) and Fraction(rate['num'],rate['den'])==fps,'Time must use the timeline rate')
    return time['value']


def trim(document,op,path):
    require(not document.get('OTIO_SCHEMA') or document.get('metadata',{}).get('oep',{}).get('schema')=='oep.otio/0.1','Legacy OTIO mutations only; use Studio audio_clip operations for 0.2')
    require(set(op)=={'op','target','source_start','duration','ripple'} and op['ripple'] is True,'Trim needs target, absolute source_start/duration and ripple:true only')
    is_otio=bool(document.get('OTIO_SCHEMA'));model=parse(document,path.parent) if is_otio else studio_model(document,path.parent)
    require(not model.get('independent_audio'),'Legacy ripple trim does not define a policy for independent audio clips')
    require(not any('transition' in shot for shot in model['shots']),
            'Legacy ripple trim does not define a policy for C1 dissolves')
    fps=model['canvas']['fps'];start=_frames(op['source_start'],fps);n=_frames(op['duration'],fps)
    matches=[s for s in model['shots'] if s['id']==op['target']];require(len(matches)==1,'Trim needs an existing shot ID');s=matches[0]
    require(n>0 and start+n<=s['source']['frames'],'Trim outside source bounds')
    require(not any(c['shot_id']==s['id'] for c in model['cues']),'Trim of a shot with dependent cues is unsupported')
    s.update(start=start,frames=n)
    if is_otio:document.clear();document.update(from_model(model))
    else:
        original=next(s for s in document['shots'] if s['id']==op['target']);original.update(in_s=start/fps,frames=n)
        # Any existing planning conflict must be resolved explicitly, never auto-rewritten.
        from . import spec,project
        e=spec.load(str(path),document=document,expand_captions=False)
        errors,_,_=project.check(path,e,require=False);require(not errors,'Planning sidecar conflict: '+'; '.join(errors))


def export(path,out):
    path=Path(path).resolve();out=Path(out).resolve();require(out!=path,'Export cannot overwrite its source document')
    raw=path.read_bytes();model=studio_model(json.loads(raw),path.parent)
    from . import notes,project
    require(not any(p.exists() for p in project.paths(path).values()),'Planning sidecars are outside the source-linked v0 slice; resolve a standalone cut fixture first')
    store,_=notes.paths(path)
    feedback=json.loads(store.read_bytes()) if store.exists() else {}
    require(isinstance(feedback,dict),'Malformed feedback store')
    model['feedback']={'keeps':[n['id'] for n in feedback.get('notes',[]) if n.get('status')=='open' and notes.is_keep(n)],'pending_questions':[q['id'] for q in feedback.get('asks',[]) if not q.get('answer')]}
    doc=from_model(model)
    parse(doc,out.parent)
    require(not out.exists(),'Output exists; choose a new interchange path')
    out.write_text(json.dumps(doc,indent=2)+'\n')
    return D.envelope(path,D.digest(raw),method='source-linked-interchange',artifact=str(out),losses=[])
