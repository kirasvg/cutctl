"""Strict C0/C1 foreign OTIO import and canonical re-import."""
import copy,hashlib,json,math,subprocess
from fractions import Fraction as F
from pathlib import Path
from urllib.parse import urlsplit,unquote
from . import fsutil,interchange as I,native,spec

SCHEMA='studio.otio-import/1'
POLICY={'scope':'flat Clip.1 cut Video plus one PCM audio clip/leading gap per Audio track; canonical OEP re-import',
 'transitions':'C1 one silent Video track, SMPTE dissolve with zero pre-cut offset and verified outgoing handles',
 'time':'literal rational value/rate -> exact integer frame grid; no rounding',
 'render':'Studio/OEP source-clip/file-cue 12 ms fades, declared loudness master, bicubic centre crop; not NLE-render parity',
 'limits':'4 MiB JSON; 128 picture clips; 8 audio tracks; 120 s timeline/source; 2 GiB media; <=1920 sides/1080x1920 pixels'}

class Refused(ValueError):
    code='import.unsupported'
    def __init__(self,pointer,message,rows):
        super().__init__(pointer+': '+message);self.pointer=pointer;self.rows=copy.deepcopy(rows)+[{'pointer':pointer,'status':'refused','message':message}]


def require(ok,pointer,message,rows):
    if not ok:raise Refused(pointer,message,rows)


def number(x):
    if type(x) not in (int,float) or abs(x)>2**53-1 or not math.isfinite(x):raise ValueError('finite JSON time number within exact integer bound required')
    return F(str(x))


def frames(t,fps):
    if not isinstance(t,dict) or set(t)!={'OTIO_SCHEMA','value','rate'} or t.get('OTIO_SCHEMA')!='RationalTime.1':raise ValueError('RationalTime.1 with value/rate required')
    rate=number(t['rate']);value=number(t['value'])
    if not 0<rate<=10**9 or value<0:raise ValueError('positive bounded rate/nonnegative time required')
    result=value/rate*fps
    if result.denominator!=1:raise ValueError('off-grid time; no rounding/snap adapter')
    return int(result)


def time_range(item,fps):
    r=item.get('source_range')
    if not isinstance(r,dict) or set(r)!={'OTIO_SCHEMA','start_time','duration'} or r.get('OTIO_SCHEMA')!='TimeRange.1':raise ValueError('explicit TimeRange.1 required')
    start=frames(r['start_time'],fps);count=frames(r['duration'],fps)
    if count<=0:raise ValueError('positive duration required')
    return start,count


def signature(model):
    return {'canvas':model['canvas'],'target_lufs':model['target_lufs'],
      'shots':[{k:s[k] for k in ('id','name','start','frames','focus','keep_audio','note')}|{'source_sha256':s['source']['sha256']}|({'transition':s['transition']} if 'transition' in s else {}) for s in model['shots']],
      'cues':[{k:c[k] for k in ('id','sha256','shot_id','frame','start','frames','gain_db')} for c in model['cues']]}


def sample_duration(n,fps):
    # File-cue decoding truncates float seconds * SR. Preserve the exact selected
    # sample count when binary division lands one ULP below the integer boundary.
    value=n/fps;expected=n*(48000//fps)
    if int(value*48000)<expected:value=math.nextafter(value,math.inf)
    I.require(int(value*48000)==expected,'Duration cannot preserve the exact sample boundary')
    return value


def studio_document(model):
    doc={'canvas':copy.deepcopy(model['canvas']),'profile':'neutral','sources':{},'shots':[],'audio':{'target_lufs':model['target_lufs'],'sfx':[]}}
    for i,s in enumerate(model['shots']):
        source='source_'+str(i);doc['sources'][source]=s['source']['path'];doc['shots'].append({'id':s['id'],'name':s['name'],'note':s['note'],'source':source,'frames':s['frames'],'in_s':s['start']/model['canvas']['fps'],'keep_audio':s['keep_audio'],'focus':s['focus']})
        if 'transition' in s:doc['shots'][-1]['transition']=copy.deepcopy(s['transition'])
    names={s['id']:s['name'] for s in model['shots']}
    for c in model['cues']:
        I.require(c['start']==0,'Audio source offsets cannot be represented by the current Studio file cue profile')
        doc['audio']['sfx'].append({'id':c['id'],'file':c['path'],'shot':names[c['shot_id']],'frame':c['frame'],'dur_s':sample_duration(c['frames'],model['canvas']['fps']),'gain_db':c['gain_db']})
    return doc


class Parser:
    def __init__(self,raw,base,canvas,target,audio_policy):
        self.raw=raw;self.base=base;self.canvas=canvas;self.fps=canvas['fps'];self.target=target;self.audio_policy=audio_policy;self.rows=[];self.cache={};self.probed=set();self.hash='sha256:'+hashlib.sha256(raw).hexdigest()
    def need(self,ok,pointer,message):require(ok,pointer,message,self.rows)
    def row(self,pointer,status,**data):self.rows.append(dict(pointer=pointer,status=status,**data))
    def obj(self,obj,kind,pointer,extra=()):
        self.need(isinstance(obj,dict) and obj.get('OTIO_SCHEMA')==kind,pointer,'expected '+kind)
        self.need(isinstance(obj.get('name',''),str) and len(obj.get('name',''))<=256,pointer+'/name','bounded string name required')
        common={'OTIO_SCHEMA','name','metadata','enabled','effects','markers','source_range'}
        self.need(not set(obj)-common-set(extra),pointer,'unknown fields: '+str(sorted(set(obj)-common-set(extra))))
        self.need(obj.get('enabled',True) is True,pointer,'disabled objects unsupported')
        self.need(obj.get('effects',[])==[] and obj.get('markers',[])==[],pointer,'effects/markers need explicit adapters')
        meta=obj.get('metadata',{});self.need(isinstance(meta,dict) and not set(meta)-{'comment','description'} and all(isinstance(v,str) and len(v)<=2048 for v in meta.values()),pointer+'/metadata','only descriptive comment/description metadata supported')
        if meta:self.row(pointer+'/metadata','retained-not-executed',metadata=meta)
        self.row(pointer,'adapted',object=kind,name=obj.get('name',''),policy='flat sequential timing; labels retained in manifest')
    def rng(self,obj,pointer):
        try:return time_range(obj,self.fps)
        except (ValueError,TypeError,KeyError) as exc:raise Refused(pointer+'/source_range',str(exc),self.rows) from exc
    def path(self,ref,pointer):
        self.need(isinstance(ref,dict) and ref.get('OTIO_SCHEMA')=='ExternalReference.1',pointer,'local ExternalReference.1 required')
        self.need(not set(ref)-{'OTIO_SCHEMA','name','metadata','target_url','available_range'},pointer,'alternate media/reference fields unsupported')
        self.need(isinstance(ref.get('name',''),str) and len(ref.get('name',''))<=256,pointer+'/name','bounded string name required')
        meta=ref.get('metadata',{});self.need(isinstance(meta,dict) and not set(meta)-{'comment','description'} and all(isinstance(v,str) and len(v)<=2048 for v in meta.values()),pointer+'/metadata','unknown media metadata')
        if meta:self.row(pointer+'/metadata','retained-not-executed',metadata=meta)
        url=ref.get('target_url');self.need(isinstance(url,str) and bool(url),pointer,'target_url required');parts=urlsplit(url)
        self.need(parts.scheme in ('','file') and parts.netloc in ('','localhost') and not parts.query and not parts.fragment,pointer,'local path/file URI only; no network fetch')
        self.need(parts.scheme!='file' or Path(unquote(parts.path)).is_absolute(),pointer,'file URI must be absolute')
        path=(self.base/Path(unquote(parts.path))).resolve();self.need(path.is_file() and path.stat().st_size<=2*1024**3,pointer,'missing source or >2 GiB media')
        if path not in self.probed:
            raw,_=native.execute(['ffprobe','-v','error','-show_format','-of','json',str(path)],20)
            self.need(0<F(json.loads(raw)['format']['duration'])<=120,pointer,'source exceeds 120 s or has no bounded duration')
            self.probed.add(path)
        self.row(pointer,'verified-source',name=ref.get('name',''),local_path=str(path))
        return path
    def identity(self,pointer,prefix):return prefix+'_'+hashlib.sha256((self.hash+pointer).encode()).hexdigest()[:32]
    def available(self,ref,start,count,actual,pointer):
        self.need(start+count<=actual,pointer,'selection exceeds verified source handles')
        if ref.get('available_range') is not None:
            a,n=self.rng({'source_range':ref['available_range']},pointer+'/available_range')
            self.need(a==0 and a+n<=actual and start>=a and start+count<=a+n,pointer,'declared available_range conflicts with zero-origin verified source')
    def parse(self,doc):
        self.need(isinstance(doc,dict) and doc.get('OTIO_SCHEMA')=='Timeline.1','/','expected Timeline.1')
        self.need(not set(doc)-{'OTIO_SCHEMA','name','metadata','tracks','global_start_time'},'/','unsupported timeline fields')
        self.need(isinstance(doc.get('name',''),str) and len(doc.get('name',''))<=256,'/name','bounded string name required')
        origin=doc.get('global_start_time')
        if origin is not None:
            try:self.need(frames(origin,self.fps)==0,'/global_start_time','nonzero timeline origin unsupported')
            except (ValueError,TypeError) as exc:raise Refused('/global_start_time',str(exc),self.rows) from exc
        meta=doc.get('metadata',{})
        if isinstance(meta,dict) and isinstance(meta.get('oep'),dict) and meta['oep'].get('schema') in ('oep.otio/0.1','oep.otio/0.3'):
            stack=doc.get('tracks',{});tracks=stack.get('children') if isinstance(stack,dict) else None
            self.need(isinstance(tracks,list) and 1<=len(tracks)<=9,'/tracks','canonical tracks exceed C0 bounds')
            for ti,track in enumerate(tracks):
                children=track.get('children') if isinstance(track,dict) else None
                self.need(isinstance(children,list) and 1<=len(children)<=(255 if ti==0 and meta['oep']['schema']=='oep.otio/0.3' else 128 if ti==0 else 2),'/tracks','canonical clips exceed C0 bounds')
                for ci,clip in enumerate(children):
                    if isinstance(clip,dict) and 'media_reference' in clip:
                        ref=clip['media_reference'];self.need(isinstance(ref,dict),'/tracks','media reference required')
                        self.path(dict(ref,metadata={}),f'/tracks/children/{ti}/children/{ci}/media_reference')
            try:m=I.parse(doc,self.base)
            except (ValueError,KeyError,TypeError) as exc:raise Refused('/',str(exc),self.rows) from exc
            self.need(m['canvas']==self.canvas,'/metadata/oep/canvas','explicit canvas/fps differ from canonical input')
            self.need(self.target is None or self.target==m['target_lufs'],'/metadata/oep/target_lufs','canonical mastering override unsupported')
            self.need(not any(m['feedback'].values()),'/metadata/oep/feedback','protected feedback migration unsupported')
            self.need(len(m['shots'])<=128 and len(m['cues'])<=8 and sum(s['frames'] for s in m['shots'])<=120*self.fps,'/','canonical input exceeds C0 bounds')
            for i,s in enumerate(m['shots']):self.need(s['source']['frames']<=120*self.fps and Path(s['source']['path']).stat().st_size<=2*1024**3,'/tracks/'+str(i),'source exceeds C0 bounds')
            for c in m['cues']:
                self.need(Path(c['path']).stat().st_size<=2*1024**3,'/tracks','audio source exceeds 2 GiB')
                raw,_=native.execute(['ffprobe','-v','error','-show_format','-of','json',c['path']],20)
                self.need(0<F(json.loads(raw)['format']['duration'])<=120,'/tracks','audio source exceeds 120 s')
            self.row('/','preserved',mode='canonical-oep-reimport',model=signature(m));return m
        self.need(isinstance(meta,dict) and not set(meta)-{'comment','description'} and all(isinstance(v,str) and len(v)<=2048 for v in meta.values()),'/metadata','unsupported timeline metadata')
        if meta:self.row('/metadata','retained-not-executed',metadata=meta)
        self.row('/','adapted',object='Timeline.1',name=doc.get('name',''),policy='foreign flat profile')
        stack=doc.get('tracks');self.obj(stack,'Stack.1','/tracks',('children',));self.need(stack.get('source_range') is None,'/tracks','stack trims unsupported')
        tracks=stack.get('children');self.need(isinstance(tracks,list) and 1<=len(tracks)<=9,'/tracks/children','1 video / <=8 audio tracks required')
        videos=[(i,t) for i,t in enumerate(tracks) if isinstance(t,dict) and t.get('kind')=='Video']
        self.need(len(videos)==1,'/tracks/children','exactly one Video track required')
        vi,video=videos[0];self.obj(video,'Track.1','/tracks/children/'+str(vi),('children','kind'));self.need(video.get('source_range') is None,'/tracks','track trims unsupported')
        clips=video.get('children');self.need(isinstance(clips,list) and 1<=len(clips)<=255,'/tracks','bounded picture clip/transition count required')
        shots=[];starts={};total=0
        pending=None
        for i,clip in enumerate(clips):
            ptr=f'/tracks/children/{vi}/children/{i}'
            if isinstance(clip,dict) and clip.get('OTIO_SCHEMA')=='Transition.1':
                self.need(len(tracks)==1 and shots and pending is None,ptr,'C1 requires a dissolve between two silent picture clips')
                try:pending=I.dissolve_frames(clip,self.fps,frames)
                except (ValueError,KeyError,TypeError) as exc:raise Refused(ptr,str(exc),self.rows) from exc
                outgoing=shots[-1];tail=outgoing['start']+outgoing['frames']
                self.available(clips[i-1]['media_reference'],tail,pending,outgoing['source']['frames'],ptr)
                self.row(ptr,'conversion',timeline_frames=[total,total+pending],outgoing_frames=[tail,tail+pending],
                         policy='incoming-only Studio dissolve; blend curve and app playback may differ')
                continue
            self.need(len(shots)<128,ptr,'at most 128 picture clips')
            self.obj(clip,'Clip.1',ptr,('media_reference',));start,n=self.rng(clip,ptr);ref=clip.get('media_reference');path=self.path(ref,ptr+'/media_reference')
            if path not in self.cache:
                info=I.source_info(path);self.need(info['rate']=={'num':self.fps,'den':1} and info['frames']<=120*self.fps,ptr,'matching integer CFR / <=120 s source required');self.cache[path]=info
            info=self.cache[path];self.available(ref,start,n,info['frames'],ptr)
            identity=self.identity(ptr,'shot');name=clip.get('name') or 'Cut '+str(i+1);self.need(isinstance(name,str) and len(name)<=256,ptr,'bounded clip name required')
            # Names may repeat in an NLE; preserve original label in manifest and make Studio names unique.
            unique=name if not any(s['name']==name for s in shots) else name+' ('+str(i+1)+')';self.need(not any(s['name']==unique for s in shots),ptr,'generated readable name collision')
            shots.append({'id':identity,'name':unique,'start':start,'frames':n,'source':info,'focus':[.5,.5],'keep_audio':False,'note':''});starts[identity]=total
            self.row(ptr,'preserved',id=identity,name=name,timeline_frames=[total,total+n],source_frames=[start,start+n],source_sha256=info['sha256'],embedded_audio='not inferred from Video track')
            if pending is not None:
                self.need(pending<=n,ptr,'dissolve exceeds incoming clip duration')
                shots[-1]['transition']={'type':'dissolve','frames':pending}
                pending=None
            total+=n;self.need(total<=120*self.fps,ptr,'timeline exceeds 120 s')
        self.need(pending is None,'/tracks','C1 dissolve cannot end a track')
        cues=[]
        for ti,track in enumerate(tracks):
            if ti==vi:continue
            ptr='/tracks/children/'+str(ti);self.obj(track,'Track.1',ptr,('children','kind'));self.need(track.get('kind')=='Audio' and track.get('source_range') is None,ptr,'Audio track without trim required')
            children=track.get('children');self.need(isinstance(children,list) and 1<=len(children)<=2,ptr,'one audio clip with optional leading gap only')
            offset=0
            if len(children)==2:
                gap=children[0];self.obj(gap,'Gap.1',ptr+'/children/0');a,offset=self.rng(gap,ptr+'/children/0');self.need(a==0,ptr,'leading gap start must be zero');self.row(ptr+'/children/0','preserved',timeline_frames=[0,offset])
            cp=ptr+'/children/'+str(len(children)-1);clip=children[-1];self.obj(clip,'Clip.1',cp,('media_reference',));start,n=self.rng(clip,cp)
            self.need(start==0,cp,'nonzero audio source offset unsupported; never reset to zero')
            self.need(offset<total and offset+n<=total,cp,'audio selection exceeds picture timeline')
            self.need(self.audio_policy=='clip_fades' and self.target is not None,cp,'foreign audio requires explicit --audio-policy clip_fades and --target-lufs')
            ref=clip.get('media_reference');path=self.path(ref,cp+'/media_reference')
            raw,_=native.execute(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)],20);probe=json.loads(raw);streams=[s for s in probe['streams'] if s['codec_type']=='audio']
            self.need(len(streams)==1 and streams[0].get('codec_name') in ('pcm_s16le','pcm_s24le','pcm_s32le','pcm_f32le') and streams[0].get('sample_rate')=='48000' and streams[0].get('channels') in (1,2) and F(streams[0].get('start_time','0'))==0,cp,'zero-origin 48 kHz mono/stereo PCM required')
            available=F(probe['format']['duration'])*self.fps;self.need(0<available<=120*self.fps,cp,'audio source exceeds 120 s');self.available(ref,start,n,available,cp)
            anchor=next(s for s in reversed(shots) if starts[s['id']]<=offset);identity=self.identity(cp,'cue')
            cues.append({'id':identity,'path':str(path),'sha256':fsutil.sha256_file(path),'shot_id':anchor['id'],'frame':offset-starts[anchor['id']],'start':0,'frames':n,'gain_db':0})
            self.row(cp,'conversion',id=identity,timeline_frames=[offset,offset+n],source_frames=[0,n],source_sha256=cues[-1]['sha256'],audio_policy='existing 12 ms file-cue fades and declared master; not sample-identical NLE audio')
        self.row('/tracks','conversion',canvas=self.canvas,render_policy=POLICY['render'])
        return {'canvas':self.canvas,'shots':shots,'cues':cues,'target_lufs':-20 if self.target is None else self.target,'feedback':{'keeps':[],'pending_questions':[]}}


def unique_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('duplicate JSON key: '+key)
        result[key]=value
    return result


def import_file(path,out,width,height,fps,target_lufs=None,audio_policy=None):
    path=Path(path).resolve();out=Path(out).resolve();rows=[]
    require(not out.exists(),'/output','output directory exists; choose a new bundle',rows)
    require(all(type(v) is int and v>0 for v in (width,height,fps)) and width%2==height%2==0 and max(width,height)<=1920 and width*height<=1080*1920 and fps<=120 and 48000%fps==0,'/canvas','bounded even canvas and integer fps dividing 48000 required',rows)
    require(target_lufs is None or type(target_lufs) in (int,float) and math.isfinite(target_lufs) and -70<=target_lufs<=-5,'/target_lufs','finite target in -70..-5 required',rows)
    with path.open('rb') as f:raw=f.read(4*1024*1024+1)
    require(len(raw)<=4*1024*1024,'/','input exceeds 4 MiB',rows)
    parser=Parser(raw,path.parent,{'width':width,'height':height,'fps':fps},target_lufs,audio_policy)
    try:
        original=parser.parse(json.loads(raw,object_pairs_hook=unique_object));doc=studio_document(original);model=I.studio_model(doc,out);canonical=I.from_model(model);reparsed=I.parse(canonical,out)
        parser.need(signature(original)==signature(model)==signature(reparsed),'/','semantic model round trip differs')
        normalized=spec.load(str(out/'edit.json'),document=doc);errors,_,_=spec.check(normalized);parser.need(not errors,'/','imported Studio candidate invalid: '+'; '.join(errors))
        parser.need(path.read_bytes()==raw,'/','input changed during import')
        for s in model['shots']:parser.need(fsutil.sha256_file(s['source']['path'])==s['source']['sha256'],'/sources','source changed before publication')
        for c in model['cues']:parser.need(fsutil.sha256_file(c['path'])==c['sha256'],'/sources','audio changed before publication')
    except Refused:raise
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:raise Refused('/',str(exc),parser.rows) from exc
    report={'schema':SCHEMA,'status':'imported','input':str(path),'input_sha256':parser.hash,'policy':POLICY,'constructs':parser.rows,'inventory_complete':True,'model_roundtrip':'passed','semantic_signature':signature(model),'external_editor_roundtrip':'unverified'}
    # Stage first, reserve the new directory exclusively, then publish the receipt last.
    # A crash can leave an incomplete bundle; without import-report.json it is not complete.
    import tempfile,shutil,os
    out.parent.mkdir(parents=True,exist_ok=True);stage=Path(tempfile.mkdtemp(prefix='.studio-import-',dir=out.parent))
    try:
        for name,value in (('edit.json',doc),('timeline.otio',canonical),('import-report.json',report)):(stage/name).write_text(json.dumps(value,indent=2)+'\n')
        out.mkdir()  # exclusive: never replace even an empty existing directory
        for name in ('edit.json','timeline.otio','import-report.json'):os.link(stage/name,out/name)
    finally:
        if stage.exists():shutil.rmtree(stage)
    return {'schema':SCHEMA,'status':'ok','edit':str(out/'edit.json'),'timeline':str(out/'timeline.otio'),'report':str(out/'import-report.json'),'shots':len(model['shots']),'audio_clips':len(model['cues']),'model_roundtrip':'passed','external_editor_roundtrip':'unverified'}


def health():
    t={'OTIO_SCHEMA':'RationalTime.1','value':9600.,'rate':48000.}
    exact=frames(t,25)==5
    t['value']=4800.
    try:frames(t,25);refuses=False
    except ValueError:refuses=True
    def time(value):
        return {'OTIO_SCHEMA':'RationalTime.1','value':value,'rate':25}
    dissolve = {'OTIO_SCHEMA':'Transition.1','transition_type':'SMPTE_Dissolve',
                'in_offset':time(0),'out_offset':time(4)}
    cut = I.dissolve_frames(dissolve, 25, frames)
    return {'status':'fixture-time-pass' if exact and refuses and cut==4 else 'fixture-failed',
            'incoming_dissolve_frames':cut,
            'scope':'exact-grid time and C1 transition clocks; no media/app round trip'}
