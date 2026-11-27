"""Prepare an offline source-linked Resolve bundle within the tested cuts profile."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from . import interchange as I, notes, project, workspace
from .runtime import ROOT

MATRIX = ROOT/'protocol/fixtures/resolve-native-cuts.json'
MATRIX_SHA = '74fb817b6036f9a7ba2619a95b738f981bab65d64b9cad790870fb3fae69eb55'
POLICY_SHA = 'bf0aeb4c693d08c8d569cb2f037af418f8213b6ce3737d815c8173c3ce7cb665'
MAX_SOURCE_BYTES = 256*1024**2


def prores_source(path):
    I.require(path.is_file() and path.suffix.lower()=='.mov' and path.stat().st_size<=MAX_SOURCE_BYTES,
              'Expected local ProRes MOV up to 256 MiB')
    probe = subprocess.run(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)],
                           capture_output=True,text=True,check=True,timeout=15)
    metadata=json.loads(probe.stdout)
    streams=metadata['streams']
    I.require(len(streams)==1,'Expected one picture stream with no embedded audio or timecode track')
    video=streams[0]
    I.require(video.get('codec_type')=='video' and video.get('codec_name')=='prores'
              and video.get('profile')=='HQ' and video.get('pix_fmt')=='yuv422p10le'
              and video.get('field_order')=='progressive',
              'M2 requires progressive ProRes 422 HQ yuv422p10le')
    I.require(float(metadata['format']['duration'])<=30,'Source exceeds 30-second profile')
    I.require(not any(k.lower()=='timecode' for where in (video,metadata['format'])
                      for k in where.get('tags',{})), 'Source timecode mapping is outside the profile')
    result=I.source_info(path,preview=True)
    I.require(result['rotation']==0 and result['rate']=={'num':25,'den':1} and 1<=result['frames']<=750,
              'Expected unrotated zero-origin 25 fps ProRes')
    return result


def build(path, out):
    path = Path(path).expanduser().resolve(strict=True)
    out = Path(out).expanduser().absolute()
    policy = workspace.active()
    if policy is not None:
        policy.asset(path)
        policy.asset(out, write=True)
    I.require(not os.path.lexists(out),'Choose a fresh output bundle')
    I.require(hashlib.sha256(MATRIX.read_bytes()).hexdigest()==POLICY_SHA,
              'M1 evidence profile changed; review the mapping before handoff')
    with path.open('rb') as f:raw=f.read(256*1024+1)
    I.require(len(raw)<=256*1024,'Input edit exceeds 256 KiB')
    doc=json.loads(raw)
    I.require(isinstance(doc,dict) and doc.get('canvas',{}).get('fps')==25 and
              isinstance(doc.get('shots'),list) and 1<=len(doc['shots'])<=32,
              'Expected a 25 fps edit with 1–32 source cuts')
    I.require(not doc.get('audio'),'Any authored audio requires a separate handoff profile')
    for shot in doc['shots']:
        I.require(isinstance(shot,dict) and not set(shot)-{'id','name','source','note','in_s','frames','focus','keep_audio'}
                  and shot.get('keep_audio',False) is False and shot.get('focus',[.5,.5])==[.5,.5],
                  'Only muted plain picture cuts; no effects, transforms, layers, non-centred focus or timing changes')
    sidecars=(*notes.paths(path),*project.paths(path).values())
    I.require(not any(os.path.lexists(p) for p in sidecars),
              'Feedback and planning sidecars require their own mapping')
    model=I.studio_model(doc,path.parent,source_probe=prores_source)
    canvas=model['canvas']
    I.require(64<=canvas['width']<=1920 and 64<=canvas['height']<=1080
              and sum(shot['frames'] for shot in model['shots'])<=750,
              'Expected a canvas up to 1920x1080 and timeline up to 30 seconds')
    wire=I.from_model(model)
    wire['name']='Studio source-linked cuts'
    wire['metadata']={'studio':{'profile':'resolve-native-cuts-v1','fps':25}}
    rows=[]
    at=0
    for shot,clip in zip(model['shots'],wire['tracks']['children'][0]['children']):
        source=shot['source']
        I.require((source['width'],source['height'])==(canvas['width'],canvas['height']),
                  'Source raster must match the canvas; resize/crop is outside this profile')
        clip['media_reference']['available_range']=I.tr(0,source['frames'],25)
        clip['media_reference']['metadata']={}
        clip['metadata']={'studio':{'id':shot['id'],'note':shot['note']}}
        rows.append({'id':shot['id'],'mode':'native-source-cut','timeline_frames':[at,at+shot['frames']],
                     'source_frames':[shot['start'],shot['start']+shot['frames']],
                     'source_sha256':source['sha256'],'source':source['path']})
        at+=shot['frames']
    report={'schema':'studio.resolve-cut-handoff/1','status':'prepared-offline',
            'matrix_sha256':MATRIX_SHA,'profile_sha256':POLICY_SHA,'edit_sha256':hashlib.sha256(raw).hexdigest(),'canvas':canvas,
            'duration_frames':at,'shots':rows,'live_import':'unverified','rendered_media':False,
            'policy':'Source-linked original ProRes cuts. Unsupported constructs refuse; existing baked handoff is separate.'}
    source_hashes={r['source']:r['source_sha256'] for r in rows}
    I.require(raw==path.read_bytes() and not any(os.path.lexists(p) for p in sidecars)
              and all(I.sha(source)==digest for source,digest in source_hashes.items()),
              'Edit or source changed during preparation')
    I.require(shutil.disk_usage(out.parent).free>=6*1024**3,'Insufficient 6 GiB workspace reserve')
    with tempfile.TemporaryDirectory(prefix='.studio-m2-',dir=out.parent) as tmp:
        stage=Path(tmp)
        for name,value in [('timeline.otio',wire),('handoff.json',report)]:
            (stage/name).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n')
        out.mkdir()
        # The receipt is the last link. An interrupted bundle without it is incomplete.
        for name in ('timeline.otio','handoff.json'):
            os.link(stage/name,out/name)
    return report



def response(edit, out):
    try:
        return build(edit, out)
    except workspace.Denied:
        return {'status':'refused','message':'Handoff inputs and destination must be permitted by the workspace'}
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        return {'status':'refused','message':str(exc)[:500]}
