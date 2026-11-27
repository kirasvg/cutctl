"""Read-only acoustic quiet proposals, explicit audition/commit through guarded OEP."""
import copy,json,math,shutil
from fractions import Fraction as F
from pathlib import Path
import numpy as np
from . import diagnostics as D,editorial,fsutil,native,notes,ops,runtime

SR=48000
SCHEMA='studio.talk-cleanup/1'
POLICY={'method':'per-output-frame max-channel RMS; acoustic quiet only, not speech/filler classification',
 'join':'existing 12 ms source-clip edge fades; no continuity/phonetic guarantee',
 'scope':'plain speed-one original CFR cuts, 48 kHz mono/stereo zero-origin audio; explicit accepted IDs only',
 'limits':'<=8 shots/sources, <=120 s each source/timeline, <=32 candidates, <=2 GiB/source',
 'review':'listen to audition, inspect both critic sheets; KEEP/questions/temporal anchors/planning conservatively block'}


def require(ok,message):
    if not ok:raise ValueError('talk cleanup: '+message)


def bounded_bytes(path):
    with Path(path).open('rb') as f:raw=f.read(1024*1024+1)
    require(len(raw)<=1024*1024,'JSON exceeds 1 MiB');return raw


def read_json(path):return json.loads(bounded_bytes(path))


def parameters(threshold=-42.,minimum=.6,padding=.12):
    for key,value,lo,hi in (('threshold',threshold,-80,-20),('minimum',minimum,.4,5),('padding',padding,.04,.5)):
        require(type(value) in (float,int) and math.isfinite(value) and lo<=value<=hi,key+' outside finite supported range')
    return {'threshold_dbfs':float(threshold),'minimum_quiet_s':float(minimum),'padding_s':float(padding)}


def quiet_ranges(pcm,fps,params):
    """Return strict interior removal ranges plus their enclosing measured quiet run."""
    require(type(fps) is int and 1<=fps<=120 and SR%fps==0,'fps must divide 48000 exactly')
    step=SR//fps;require(pcm.ndim==2 and pcm.shape[1] in (1,2) and len(pcm)%step==0 and np.isfinite(pcm).all(),'invalid complete frame-grid PCM')
    levels=np.sqrt(np.mean(pcm.reshape(-1,step,pcm.shape[1]).astype(np.float64)**2,axis=1)).max(axis=1)
    quiet=levels<=10**(params['threshold_dbfs']/20);pad=math.ceil(F(str(params['padding_s']))*fps);min_run=math.ceil(F(str(params['minimum_quiet_s']))*fps)
    result=[];a=None
    for i,is_quiet in enumerate(list(quiet)+[False]):
        if is_quiet and a is None:a=i
        if not is_quiet and a is not None:
            start=max(1,a+pad);end=min(len(quiet)-1,i-pad)
            if i-a>=min_run and end-start>=math.ceil(F(1,5)*fps):
                peak=float(levels[a:i].max());result.append({'start_frame':start,'end_frame':end,'quiet_run':[a,i],'max_channel_rms_dbfs':round(20*math.log10(max(peak,1e-9)),3)})
            a=None
    return result


def feedback(path):
    store,_=notes.paths(path)
    if not store.exists():return {},[]
    data=read_json(store);require(isinstance(data,dict) and isinstance(data.get('notes',[]),list) and isinstance(data.get('asks',[]),list),'invalid feedback store')
    blockers=[]
    try:ops._protections(path)
    except ops.Refused as exc:blockers.append(str(exc))
    if any(v for k,v in data.items() if k!='schema'):blockers.append('Temporal feedback/anchor mapping is unsupported; no cleanup commit/audition while this evidence exists')
    return data,blockers


def source_pcm(source,fps):
    p=Path(source['path']);stamp=editorial._stamp(p);require(p.stat().st_size<=2*1024**3,'source exceeds 2 GiB')
    require(F(source['frames'],fps)<=120,'source video exceeds 120 s')
    raw,_=native.execute(['ffprobe','-v','error','-select_streams','a:0','-show_entries','stream=sample_rate,channels,start_time','-of','json',str(p)],20)
    streams=json.loads(raw)['streams'];require(len(streams)==1,'source needs audio')
    a=streams[0];channels=a.get('channels');require(a.get('sample_rate')=='48000' and channels in (1,2) and F(a.get('start_time','1'))==0,'requires zero-origin 48 kHz mono/stereo source audio')
    duration=source['frames']/fps
    raw,_=native.execute(['ffmpeg','-v','error','-nostdin','-i',str(p),'-vn','-t',str(duration+1/SR),'-ac',str(channels),'-ar',str(SR),'-f','f32le','-'],45)
    require(len(raw)%(channels*4)==0,'unaligned decoded PCM')
    pcm=np.frombuffer(raw,np.float32).reshape(-1,channels);expected=source['frames']*(SR//fps)
    require(expected<=len(pcm)<=expected+2,'audio is shorter than verified video extent or exceeds bounded decode')
    require(np.isfinite(pcm).all(),'nonfinite source PCM')
    require(fsutil.sha256_file(p)==source['sha256'] and editorial._stamp(p)==stamp,'source changed during analysis')
    return pcm[:expected]


def propose(path,threshold=-42.,minimum=.6,padding=.12):
    path=Path(path).resolve();raw=bounded_bytes(path);doc=json.loads(raw)
    params=parameters(threshold,minimum,padding);require('tempo_map' not in doc,'tempo maps are not supported')
    require(1<=len(doc.get('shots',[]))<=8,'1..8 authored shots required')
    # Feedback can be reported as blocked without discarding or remapping it.
    fb,blockers=feedback(path);m=editorial.model(doc,path,{})
    canvas=m['canvas'];require(max(canvas['width'],canvas['height'])<=1920 and canvas['width']*canvas['height']<=1920*1080,'audition canvas exceeds 1920-side / 1080x1920 pixel budget')
    fps=m['canvas']['fps'];require(type(fps) is int and SR%fps==0 and 1<=fps<=120,'timeline fps must divide 48000')
    require(sum(s['frames'] for s in m['shots'])<=120*fps,'timeline exceeds 120 s')
    require(all(s['keep_audio'] is True for s in m['shots']),'shots must explicitly retain source audio at unity gain')
    rows=[];proofs={};global_frame=0
    for shot in m['shots']:
        src=shot['source'];proofs[src['path']]=src['sha256'];pcm=source_pcm(src,fps)
        start=shot['start']*(SR//fps);end=start+shot['frames']*(SR//fps)
        for q in quiet_ranges(pcm[start:end],fps,params):
            identity='quiet_'+__import__('hashlib').sha256(json.dumps([D.digest(raw),src['sha256'],shot['id'],q['start_frame'],q['end_frame']],separators=(',',':')).encode()).hexdigest()[:24]
            rows.append(dict(q,id=identity,shot_id=shot['id'],timeline_frames=[global_frame+q['start_frame'],global_frame+q['end_frame']],source_frames=[shot['start']+q['start_frame'],shot['start']+q['end_frame']],source_sha256=src['sha256'],state='blocked' if blockers else 'needs-listening-review'))
            require(len(rows)<=32,'more than 32 candidates; use shorter input')
        global_frame+=shot['frames'];del pcm
    require(bounded_bytes(path)==raw,'edit changed during analysis')
    for file,digest in proofs.items():require(fsutil.sha256_file(file)==digest,'source changed after analysis')
    return {'schema':SCHEMA,'base_revision':D.digest(raw),'parameters':params,'policy':copy.deepcopy(POLICY),'fps':fps,'source_proofs':proofs,'blocked':blockers,'candidates':rows,'semantic_acceptance':False}


def batch_from_report(path,report,accepted):
    require(isinstance(report,dict) and report.get('schema')==SCHEMA,'invalid proposal schema')
    params=report.get('parameters',{});require(isinstance(params,dict) and set(params)=={'threshold_dbfs','minimum_quiet_s','padding_s'},'invalid proposal parameters')
    require(D.digest(bounded_bytes(path))==report.get('base_revision'),'stale proposal edit revision')
    fresh=propose(path,params['threshold_dbfs'],params['minimum_quiet_s'],params['padding_s'])
    require(fresh==report,'proposal changed/tampered or source/feedback changed; regenerate')
    require(not fresh['blocked'],'feedback/KEEP/question blocks cleanup')
    require(isinstance(accepted,list) and 1<=len(accepted)<=32 and all(isinstance(x,str) for x in accepted) and len(set(accepted))==len(accepted),'explicit unique accepted candidate IDs required')
    chosen=[r for r in fresh['candidates'] if r['id'] in accepted];require(len(chosen)==len(accepted),'unknown accepted ID')
    # Later local ranges first: the origin ID remains on each retained left span.
    chosen.sort(key=lambda r:(r['shot_id'],r['start_frame']),reverse=True);rate={'num':fresh['fps'],'den':1}
    journal=ops._journal(Path(path).resolve());attempt=fsutil.sha256_file(journal)[-12:] if journal.exists() else 'initial'
    return {'schema':'oep.ops/0.2','base_revision':fresh['base_revision'],'ops':[{'op':'excise','target':r['shot_id'],'operation_id':r['id']+'_'+attempt,'source_sha256':r['source_sha256'],'start':{'value':r['start_frame'],'rate':rate},'end':{'value':r['end_frame'],'rate':rate},'audio_join':'clip_fades'} for r in chosen]}


def audition(path,batch,directory):
    path=Path(path).resolve();preview=ops.apply(path,batch,True);candidate=preview['document_preview'];directory=Path(directory).resolve()
    # Explicit derivative only; original sources retain their original directory base.
    candidate=copy.deepcopy(candidate);candidate['sources']={k:str((path.parent/Path(v).expanduser()).resolve()) for k,v in candidate['sources'].items()}
    ancestor=directory.parent
    while not ancestor.exists():ancestor=ancestor.parent
    require(shutil.disk_usage(ancestor).free>=6*1024**3+512*1024**2,'audition needs 6 GiB free floor plus 512 MiB reserve')
    directory.mkdir(parents=True,exist_ok=False);edit=directory/'edit.json';edit.write_text(json.dumps(candidate,indent=2)+'\n');(directory/'batch.json').write_text(json.dumps(batch,indent=2)+'\n')
    video=directory/'audition.mp4';cmd=runtime.command()+['render',str(edit),'--draft','--scale','.5','--workers','1','--out',str(video)]
    try:
        raw,_=native.execute(cmd,180);(directory/'render.log').write_bytes(raw)
    except (ValueError,OSError) as exc:
        (directory/'render.log').write_text(str(exc));raise ValueError('audition render failed; original unchanged, inspect derivative render.log') from exc
    try:
        raw,_=native.execute(runtime.command()+['critic',str(video),'--profile','neutral','--out',str(directory/'critic')],60)
        (directory/'critic.log').write_bytes(raw)
    except (ValueError,OSError) as exc:
        (directory/'critic.log').write_text(str(exc))
        require((directory/'critic/report.json').exists(),'audition critic failed before report; inspect derivative critic.log')
    critic=read_json(directory/'critic/report.json')
    return {'status':'needs-listening-review','original_unchanged':D.digest(bounded_bytes(path))==batch['base_revision'],'edit':str(edit),'video':str(video),'critic_verdict':critic['verdict'],'critic_report':str(directory/'critic/report.json'),'semantic_acceptance':False,'batch':batch}


def health():
    p=parameters();x=np.ones((48000*2,1),np.float32)*.1;x[24000:72000]=0
    rows=quiet_ranges(x,25,p)
    return {'status':'fixture-range-pass' if [(r['start_frame'],r['end_frame']) for r in rows]==[(16,34)] else 'fixture-range-fail','method':POLICY['method'],'scope':'range math only; no speech/editorial acceptance'}
