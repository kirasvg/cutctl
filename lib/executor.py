"""Independent source-linked OTIO executor: original media -> FFmpeg -> export.

Does not import spec, render, sound, or baked Resolve artifacts.
"""
import json
import math
import os
from pathlib import Path
import tempfile
import time

from . import media
from . import diagnostics as D, interchange as I


def execute(path,out):
    path=Path(path).resolve();out=Path(out).resolve();raw=path.read_bytes()
    model=I.parse(json.loads(raw),path.parent)
    I.require(not any('transition' in shot for shot in model['shots']),
              'Independent executor does not implement C1 dissolve; use Studio render')
    I.require(not out.exists() and out!=path,'Output exists; choose a new export path')
    fps=model['canvas']['fps'];w=model['canvas']['width'];h=model['canvas']['height']
    inputs=[];filters=[];labels=[];at=0;starts={};t0=time.monotonic()
    for k,s in enumerate(model['shots']):
        inputs+=['-i',s['source']['path']];start=s['start'];n=s['frames'];duration=n/fps
        starts[s['id']]=at;at+=n
        speed=s.get('speed',1)
        # A retimed shot uses the renderer's own chain (setpts, then fps) on a few spare
        # source frames, so both executors pick the same frames; pad and trim to n exactly.
        retime=(',setpts=PTS/%g,fps=%d,tpad=stop_mode=clone:stop=%d,trim=end_frame=%d'%(speed,fps,n,n)) if speed!=1 else ''
        end=min(s['source']['frames'],start+math.ceil(n*speed)+1) if speed!=1 else start+n
        filters.append('[%d:v:0]trim=start_frame=%d:end_frame=%d,setpts=PTS-STARTPTS%s,scale=%d:%d:force_original_aspect_ratio=increase:flags=bicubic,crop=%d:%d:(iw-ow)*%s:(ih-oh)*%s,setsar=1,format=yuv420p[v%d]'%(k,start,end,retime,w,h,w,h,*s['focus'],k))
        if s['keep_audio'] and s['source']['audio']:
            gain=0 if s['keep_audio'] is True else s['keep_audio']
            filters.append('[%d:a:0]atrim=start=%.12f:duration=%.12f,asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=%sdB,afade=t=in:d=0.012,afade=t=out:st=%.12f:d=0.012,apad,atrim=duration=%.12f[a%d]'%(k,start/fps,duration,gain,max(0,duration-.012),duration,k))
        else:filters.append('anullsrc=r=48000:cl=stereo,atrim=duration=%.12f[a%d]'%(duration,k))
        labels+=['[v%d][a%d]'%(k,k)]
    filters.append(''.join(labels)+'concat=n=%d:v=1:a=1[v][location]'%len(model['shots']))
    audio=['[location]']
    for j,c in enumerate(model['cues']):
        index=len(model['shots'])+j;inputs+=['-i',c['path']];duration=c['frames']/fps
        delay=round((starts[c['shot_id']]+c['frame'])/fps*48000)
        filters.append('[%d:a:0]atrim=start=%.12f:duration=%.12f,asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=%sdB,afade=t=in:d=0.012,afade=t=out:st=%.12f:d=0.012,adelay=%dS:all=1[c%d]'%(index,c['start']/fps,duration,c['gain_db'],max(0,duration-.012),delay,j))
        audio.append('[c%d]'%j)
    for j,c in enumerate(model.get('independent_audio',[])):
        index=len(model['shots'])+len(model['cues'])+j;inputs+=['-i',c['path']]
        samples=c['frames']*(48000//fps);start=c['start']*(48000//fps);delay=c['timeline_start']*(48000//fps)
        f=min(int(c['fade_s']*48000),samples//2)
        fade=''
        if f:
            expression=('if(lt(n,1),0,if(gte(n,%d),0,1))'%(samples-1)) if f==1 else ('if(lt(n,%d),n/%d,if(gte(n,%d),(%d-n)/%d,1))'%(f,f-1,samples-f,samples-1,f-1))
            fade=",aeval='val(0)*(%s)|val(1)*(%s)'"%(expression,expression)
        filters.append('[%d:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,atrim=start_sample=%d:end_sample=%d,asetpts=PTS-STARTPTS,volume=%sdB:precision=float%s,adelay=%dS:all=1[ind%d]'%(index,start,start+samples,c['gain_db'],fade,delay,j))
        audio.append('[ind%d]'%j)
    audible=bool(model['cues']) or any(s['keep_audio'] and s['source']['audio'] for s in model['shots'])
    independent=bool(model.get('independent_audio'));proof=Path(str(out)+'.pcm.wav') if independent else None
    if independent:
        I.require(not proof.exists() and proof!=path,'Pre-master PCM output exists; choose a new export path')
        filters.append(''.join(audio)+'amix=inputs=%d:duration=first:normalize=0,asplit=2[a_pre][a_master]'%len(audio))
        filters.append('[a_master]loudnorm=I=%s:TP=-1:LRA=11,aresample=48000[a]'%model['target_lufs'])
    elif audible:
        filters.append(''.join(audio)+'amix=inputs=%d:duration=first:normalize=0,loudnorm=I=%s:TP=-1:LRA=11,aresample=48000[a]'%(len(audio),model['target_lufs']))
    else:
        # Nothing audible (every shot silent or retimed): loudnorm turns digital silence into NaN.
        filters.append(''.join(audio)+'amix=inputs=%d:duration=first:normalize=0,aresample=48000[a]'%len(audio))
    out.parent.mkdir(parents=True,exist_ok=True)
    stage=None;proof_stage=None
    try:
        with tempfile.NamedTemporaryFile(dir=out.parent,suffix='.mp4',delete=False) as f:stage=f.name
        extra=[]
        if independent:
            with tempfile.NamedTemporaryFile(dir=out.parent,suffix='.wav',delete=False) as f:proof_stage=f.name
            extra=['-map','[a_pre]','-c:a','pcm_f32le','-ar','48000','-ac','2',proof_stage]
        I.command(['ffmpeg','-v','error','-nostdin','-y','-filter_complex_threads','1']+inputs+['-filter_complex',';'.join(filters),'-map','[v]','-map','[a]','-r',str(fps),'-frames:v',str(at),'-c:v','libx264','-preset','fast','-crf','16','-pix_fmt','yuv420p',*media.aac(),'-b:a','192k','-movflags','+faststart',stage]+extra)
        probe=I.source_info(stage);I.require(probe['frames']==at and probe['width']==w and probe['height']==h,'Executor output geometry/frame count mismatch')
        os.replace(stage,out)
        if proof_stage:os.replace(proof_stage,proof)
    finally:
        if stage and os.path.exists(stage):os.unlink(stage)
        if proof_stage and os.path.exists(proof_stage):os.unlink(proof_stage)
    result=D.envelope(path,D.digest(raw),method='independent-ffmpeg-source-execution',artifact=str(out),frames=at,size=[w,h],seconds=round(time.monotonic()-t0,3),losses=[])
    if proof:result['pre_master_pcm']={'file':str(proof),'sha256':I.sha(proof),'sample_rate':48000,'channels':2,'format':'float32 WAV','scope':'independent FFmpeg mixed pre-master audio; no loudness/master acceptance'}
    result['unverified']=[{'code':'fidelity.lossy','scope':'export','message':'8-bit SDR lossy encode; no bit-exact studio/mastering parity or human quality acceptance.'}]
    return result
