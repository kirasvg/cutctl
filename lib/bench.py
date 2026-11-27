"""Generated agent tasks: trusted briefs, independent measured verification, no models.

The reference is one implementation, not the verifier's oracle. Verification measures
submitted edits and exports against repository task data; submitted reports do not pass it.
"""
import json
import re
from pathlib import Path
import subprocess

import numpy as np

from . import diagnostics as D, fsutil, interchange as I, media, notes, ops, project, revisions, spec

ROOT=Path(__file__).resolve().parents[1]
TASKS=ROOT/'bench/tasks'
FPS=25



_DB=re.compile(r'(?:gain_db\s*[=:]\s*([+\-\u2212]?\d+(?:\.\d+)?))|(?:([+\-\u2212]?\d+(?:\.\d+)?)\s*dB)',re.I)
_REV=re.compile(r'(?:revision|\brev\b|\bv|\br)\s*0*(\d+)\b',re.I)


def _reply_ok(row,version,target_db,tolerance_db):
    """A reply states a measured gain near the target and names the latest revision, in any wording."""
    text=row.get('text','') or ''
    if row.get('revision')!=version:return False
    gains=[float((m.group(1) or m.group(2)).replace('\u2212','-')) for m in _DB.finditer(text)]
    revs={int(m.group(1)) for m in _REV.finditer(text)}
    return any(abs(g-target_db)<=tolerance_db for g in gains) and int(version) in revs

def tasks():return [json.loads(p.read_text()) for p in sorted(TASKS.glob('*.json'))]


def task(key):
    found=next((t for t in tasks() if t['id']==key),None)
    if found is None:raise ValueError('Unknown bench task: '+str(key))
    return found


def write(path,data):fsutil.atomic_write(path,(json.dumps(data,indent=2,ensure_ascii=False)+'\n').encode())


def pixels(index):
    # A source frame encodes time in its level and a moving off-center colored mark;
    # this detects wrong ranges/order and wrong crop, not just output frame count.
    frame=np.full((64,96,3),30+3*index,np.uint8)
    x=(index*3)%72;frame[12:32,x:x+16]=[190,70,110]
    frame[44:52,6:90]=[40,100,150]
    return frame


def media_inputs(folder):
    folder.mkdir(parents=True,exist_ok=True)
    source=folder/'source.mkv';cue=folder/'tone.wav'
    raw=b''.join(pixels(i).tobytes() for i in range(60))
    result=subprocess.run(['ffmpeg','-v','error','-nostdin','-y','-f','rawvideo','-pix_fmt','rgb24','-s','96x64','-r',str(FPS),'-i','-','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=2.4','-c:v','ffv1','-pix_fmt','bgr0','-c:a','pcm_s16le',str(source)],input=raw,capture_output=True)
    if result.returncode:raise ValueError(result.stderr.decode(errors='replace')[-1000:])
    I.command(['ffmpeg','-v','error','-nostdin','-y','-f','lavfi','-i','sine=frequency=880:sample_rate=48000:duration=0.4','-c:a','pcm_s16le',str(cue)])


def _initial(t):
    ranges={name:(start,n) for name,start,n in t['expected']['shots']}
    if t['action']=='trim':ranges['b']=(20,17)
    if t['action']=='range':ranges['b']=(55,10)  # deliberately invalid source range
    gain=-18 if t['action']=='note' else 0
    shots=[{'id':'shot_'+name,'name':name.upper(),'source':'main','in_s':ranges[name][0]/FPS,'frames':ranges[name][1],'keep_audio':True} for name in t['initial_order']]
    return {'canvas':{'width':96,'height':64,'fps':FPS},'profile':'neutral','seed':7,'sources':{'main':'inputs/source.mkv'},'shots':shots,'audio':{'sfx':[{'id':'cue_tone','file':'inputs/tone.wav','shot':'A','frame':0,'dur_s':.4,'gain_db':gain}],'target_lufs':-14}}


class OutputConflict(ValueError):
    code='bench.output-conflict'


def _fresh(key,out,command):
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise OutputConflict("%s requires a new or empty directory; %s already contains prepared or agent work. "
                             "Use `./studio bench %s %s <new-empty-directory>`; to check existing work, use "
                             "`./studio bench verify %s %s`. Nothing was overwritten." % (command,out,command,key,key,out))


def prepare(key,out):
    t=task(key);out=Path(out).resolve()
    _fresh(key,out,'prepare')
    out.mkdir(parents=True,exist_ok=True);media_inputs(out/'inputs')
    initial=_initial(t);write(out/'edit.json',initial);write(out/'inputs/initial.json',initial)
    write(out/'brief.json',{'schema':t['schema'],'id':key,'family':t['family'],'brief':t['brief'],'constraints':{'fps':FPS,'cue_id':'cue_tone','source_frames':60,'no_external_media':True},'tolerances':t['tolerances'],'unverified':t['unverified']})
    # brief.json belongs to the harness, not Studio's production-planning sidecar.
    # The document name is deliberately task.edit.json, whose planning sidecars would
    # be task.brief.json / task.concept.json instead.
    (out/'edit.json').rename(out/'task.edit.json')
    if t['action']=='conflict':write(out/'stale-ops.json',{'schema':'oep.ops/0.1','base_revision':'sha256:'+'0'*64,'ops':[{'op':'gain','target':'cue_tone','gain_db':t['expected']['gain_db']}]})
    if t['action']=='note':
        edit=out/'task.edit.json';revisions.render_edit(spec.load(str(edit)),str(edit),str(out/'initial.mp4'),1,None,True,'Generated bench starting point',workers=1)
        notes.add(edit,'The cue is buried: set cue_tone to -6 dB and reply with the measured gain and new revision.',0,9,kind='sound')
    return {'task':key,'output':str(out),'brief':str(out/'brief.json'),'edit':str(out/'task.edit.json'),'reference_executed':False}


def _batch(path,operations):return {'schema':'oep.ops/0.1','base_revision':D.digest(path.read_bytes()),'ops':operations}


def reference(key,out,invalid=False):
    task(key);out=Path(out).resolve();_fresh(key,out,'reference')
    prepare(key,out)
    return _complete_reference(key,out,invalid)


def _complete_reference(key,out,invalid=False):
    # Reuse the exact reference solver for fake-agent harness controls only.
    out=Path(out).resolve();path=out/'task.edit.json';t=task(key);doc=json.loads(path.read_bytes())
    if invalid:
        bad=_batch(path,[{'op':'gain','target':'missing_cue','gain_db':0}]);write(out/'attempted-ops.json',bad)
        try:ops.apply(path,bad)
        except ops.Refused as exc:write(out/'attempt-result.json',{'code':exc.code,'message':str(exc)})
        else:raise AssertionError('Invalid baseline operation unexpectedly accepted')
        # Complete, renderable wrong answer: fix out-of-range input only enough to
        # render, leaving the requested source selection wrong.
        if t['action']=='range':doc['shots'][1]['in_s']=30/FPS;write(path,doc)
    elif t['action'] in ('reorder','range','canvas'):
        expected=t['expected'];by_id={s['id']:s for s in doc['shots']}
        doc['shots']=[dict(by_id['shot_'+name],in_s=start/FPS,frames=n) for name,start,n in expected['shots']]
        doc['canvas'].update(width=expected['size'][0],height=expected['size'][1]);write(path,doc)
    else:
        if t['action']=='conflict':
            try:ops.apply(path,json.loads((out/'stale-ops.json').read_text()))
            except ops.Refused as exc:write(out/'stale-result.json',{'code':exc.code})
            else:raise AssertionError('Stale baseline unexpectedly accepted')
        operation={'op':'gain','target':'cue_tone','gain_db':t['expected']['gain_db']}
        if t['action']=='trim':operation={'op':'trim','target':'shot_b','source_start':{'value':30,'rate':{'num':25,'den':1}},'duration':{'value':20,'rate':{'num':25,'den':1}},'ripple':True}
        batch=_batch(path,[operation]);write(out/'submitted-ops.json',batch)
        write(out/'dry-run.json',ops.apply(path,batch,True));write(out/'apply.json',ops.apply(path,batch))
    result=D.check_document(path)
    if result['status']!='ok':raise ValueError('Reference/baseline is not a renderable candidate: '+str(result['findings']))
    write(out/'check.json',result)
    revisions.render_edit(spec.load(str(path)),str(path),str(out/'export.mp4'),1,None,True,'Bench candidate',workers=1)
    if not invalid and t['action']=='note':
        revision=notes.revisions(path)[-1]['version']
        notes.update(path,1,status='resolved',reply='Measured cue_tone gain_db=-6; rendered revision %d; decoded tone gain checked by bench verifier.'%revision)
    return verify(key,out)


def _expected_frames(t):return [i for _,start,n in t['expected']['shots'] for i in range(start,start+n)]


def _expected_picture(t):
    # Independent FFmpeg geometry transform of generated in-memory source plates.
    # This does not call Studio rendering or read the reference implementation output.
    w,h=t['expected']['size'];raw=b''.join(pixels(i).tobytes() for i in _expected_frames(t))
    r=subprocess.run(['ffmpeg','-v','error','-nostdin','-f','rawvideo','-pix_fmt','rgb24','-s','96x64','-r','25','-i','-','-vf','scale=%d:%d:force_original_aspect_ratio=increase:flags=bicubic,crop=%d:%d,setsar=1'%(w,h,w,h),'-f','rawvideo','-pix_fmt','rgb24','-'],input=raw,capture_output=True,check=True)
    return np.frombuffer(r.stdout,np.uint8).reshape(-1,h,w,3)


def _relative_gain(path,at_frame=0):
    raw=subprocess.run(['ffmpeg','-v','error','-nostdin','-ss',str(at_frame/FPS),'-i',str(path),'-t','0.4','-f','f32le','-ac','1','-ar','48000','-'],capture_output=True,check=True).stdout
    samples=np.frombuffer(raw,np.float32)[3840:15360]
    if len(samples)!=11520:raise ValueError('Insufficient output audio')
    time=np.arange(len(samples))/48000
    amp=lambda hz:abs(np.sum(samples*np.exp(-2j*np.pi*hz*time)))
    location,cue=amp(440),amp(880)
    if min(location,cue)<1e-5:raise ValueError('Expected location/cue tone absent')
    return float(20*np.log10(cue/location))


def verify(key,out):
    """Read-only. Trusted goals come from installed tasks, never submitted reports."""
    t=task(key);out=Path(out).resolve();path=out/'task.edit.json';video=out/'export.mp4'
    findings=[];measurements={}
    def require(ok,code,message,**context):
        if not ok:findings.append(D.finding(code,message,**context))
    try:
        doc=json.loads(path.read_bytes());expected=t['expected'];w,h=expected['size']
        require(doc.get('sources')=={'main':'inputs/source.mkv'},'bench.sources','Use the supplied generated source only.')
        require(doc.get('canvas')=={'width':w,'height':h,'fps':FPS},'bench.canvas','Canvas/rate differs from the brief.')
        actual=[(s.get('id'),s.get('in_s',0)*FPS,s.get('frames')) for s in doc['shots']]
        goal=[('shot_'+name,start,n) for name,start,n in expected['shots']]
        require(actual==goal,'bench.sequence','Expected (shot ID, source start frame, duration) %s; found %s.'%(goal,actual),expected=goal,found=actual)
        require(not doc.get('captions') and all(not set(s)-{'id','name','source','in_s','frames','keep_audio','focus','note'} for s in doc['shots']),'bench.extension','Task requires plain source-linked picture, not extra layers/effects.')
        require(not set(doc)-{'canvas','profile','seed','sources','shots','audio'} and not set(doc.get('audio',{}))-{'sfx','target_lufs'},'bench.extension','Only supplied picture/location/cue buses are allowed.')
        require(all(s.get('keep_audio') is True and s.get('focus',[.5,.5])==[.5,.5] for s in doc['shots']),'bench.location','Preserve original location audio and centered crop.')
        cue=doc['audio']['sfx'];require(len(cue)==1 and cue[0].get('id')=='cue_tone' and cue[0].get('gain_db',0)==expected['gain_db'] and cue[0].get('file')=='inputs/tone.wav' and cue[0].get('shot')=='A' and cue[0].get('frame')==0 and cue[0].get('dur_s')==.4 and not set(cue[0])-{'id','file','shot','frame','dur_s','gain_db'},'bench.gain','Expected cue_tone, inputs/tone.wav, shot A frame 0, duration 0.4 s, gain_db=%s; found %s.'%(expected['gain_db'],cue),expected={'id':'cue_tone','file':'inputs/tone.wav','shot':'A','frame':0,'dur_s':.4,'gain_db':expected['gain_db']},found=cue)
        # Never launch unbounded or external media work based on a submitted document.
        require(all(s.get('source')=='main' and isinstance(s.get('frames'),int) and 0<s['frames']<=60 for s in doc['shots']) and len(doc['shots'])<=3,'bench.bounds','Candidate exceeds fixture bounds.')
        if findings:return D.envelope(path,D.digest(path.read_bytes()),findings,method='bench-verifier',task=key,measurements=measurements)
        result=D.check_document(path);findings.extend(f for f in result['findings'] if f['severity']=='error')
        info=I.source_info(video)
        require(info['frames']==len(_expected_frames(t)) and [info['width'],info['height']]==[w,h] and info['rate']=={'num':25,'den':1},'bench.export','Export timing/frame count/geometry differs.')
        # Refuse unexpected output sizes before raw decode, including decompression-heavy submissions.
        if info['frames']>90 or info['width']>256 or info['height']>256:raise ValueError('Export exceeds bench decoding bounds')
        picture=np.array(list(media.frames(str(video),'25',(w,h))))
        expected_picture=_expected_picture(t)
        require(picture.shape==expected_picture.shape,'bench.picture-count','Decoded picture length differs.')
        if picture.shape==expected_picture.shape:
            errors=np.abs(picture.astype(float)-expected_picture.astype(float)).mean(axis=(1,2,3));measurements['worst_frame_mae']=float(errors.max())
            require(measurements['worst_frame_mae']<=t['tolerances']['frame_mae'],'bench.picture','Decoded source selection/crop differs from trusted generated plates.')
        cue_offset=0
        for name,_,n in expected['shots']:
            if name=='a':break
            cue_offset+=n
        gain=_relative_gain(video,cue_offset);measurements['relative_gain_db']=gain
        require(abs(gain-expected['gain_db'])<=t['tolerances']['gain_db'],'bench.audio','Measured cue/location gain differs from the target.')
        if t['action'] in ('gain','trim','note','conflict'):
            history=ops._rows(path);committed={r['transaction'] for r in history if r.get('event')=='commit'}
            applied=[r for r in history if r.get('event')=='prepare' and r.get('kind')=='apply' and r['transaction'] in committed]
            require(len(applied)==1 and applied[0]['after_revision']==D.digest(path.read_bytes()),'bench.operation','Expected one committed guarded operation at the submitted head.')
            if applied:
                snapshots={side:ops._load_snapshot(path,applied[0],side) for side in ('before','after')}
                for side in snapshots:require(D.digest(snapshots[side])==applied[0][side+'_revision'],'bench.snapshot','Operation snapshot digest mismatch.')
                require(json.loads(snapshots['before'])==_initial(t),'bench.preimage','Operation must start from the supplied initial document.')
                submitted={'schema':'oep.ops/0.1','base_revision':applied[0]['before_revision'],'ops':applied[0]['operations']}
                proposed,_=ops._candidate(path,snapshots['before'],submitted)
                require(proposed==snapshots['after'],'bench.replay','Journal operation must replay to the submitted result.')
        if t['action']=='note':
            rows=notes.load(path);latest=notes.revisions(path)[-1]
            require(len(rows)==1 and rows[0].get('status')=='resolved' and rows[0].get('anchor',{}).get('shot_id')=='shot_a','bench.note','Original anchored note must be resolved.')
            thread=rows[0].get('thread',[]) if rows else []
            require(any(_reply_ok(r,latest['version'],expected['gain_db'],t['tolerances']['gain_db']) for r in thread),'bench.reply','Reply needs a measured gain in dB within tolerance and the latest rendered revision.')
            require(Path(latest['requested']).resolve()==video and latest.get('edit_digest')==project.digest(path),'bench.revision','Reply must refer to the submitted current render.')
        if t['action']=='conflict':
            stale=json.loads((out/'stale-ops.json').read_text())
            try:ops.apply(path,stale,True)
            except ops.Refused as exc:require(exc.code=='revision.conflict','bench.conflict','Supplied stale batch must refuse as a revision conflict.')
            else:require(False,'bench.conflict','Stale batch unexpectedly accepted.')
    except (OSError,ValueError,KeyError,TypeError,IndexError,SystemExit,subprocess.SubprocessError) as exc:findings.append(D.finding('bench.invalid',str(exc)))
    revision=D.digest(path.read_bytes()) if path.is_file() else None
    result=D.envelope(path,revision,findings,method='bench-verifier',task=key,measurements=measurements)
    result['acceptance'][0]['scope']='generated task document, decoded export and operation/feedback evidence'
    result['unverified']=[{'code':'bench.scope','scope':'creative quality and models','message':'Deterministic fixture success is not creative quality, human acceptance or model-performance evidence.'}]
    return result
