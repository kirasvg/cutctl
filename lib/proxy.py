"""Explicit, content-addressed preview proxies; originals remain authoritative."""
import json
import os
from pathlib import Path
import sys
import tempfile

from . import diagnostics as D, fsutil, interchange as I


def hardware_health():
    if sys.platform!='darwin':return {'encoder':'libx264','videotoolbox':'unavailable (requires macOS)'}
    # Hardware is checked once per explicit invocation; actual transcode failure also
    # falls back. Never treat successful process launch as successful acceleration.
    try:
        with tempfile.TemporaryDirectory(prefix='studio-vt-') as tmp:
            out=Path(tmp)/'probe.mp4'
            I.command(['ffmpeg','-v','error','-nostdin','-y','-f','lavfi','-i','color=s=64x64:r=25','-frames:v','2','-c:v','h264_videotoolbox',str(out)])
            I.require(I.source_info(out)['frames']==2,'Hardware probe produced incomplete output')
        return {'encoder':'h264_videotoolbox','videotoolbox':'healthy encode probe; decode acceleration not claimed'}
    except (ValueError,OSError) as exc:return {'encoder':'libx264','videotoolbox':'software fallback: '+str(exc)[-600:]}


def build(source,max_side,cache=None,_health=None):
    I.require(I.integer(max_side,2),'--max-side must be an integer >=2')
    source=Path(source).resolve();info=I.source_info(source,preview=True)
    version=I.command(['ffmpeg','-version']).splitlines()[0]
    health=_health or hardware_health()
    ratio=min(1,max_side/max(info['width'],info['height']))
    width=max(2,int(info['width']*ratio)//2*2);height=max(2,int(info['height']*ratio)//2*2)
    # The cache key leaves out the encoder, so a hardware fallback reuses the same slot.
    params={'schema':'studio.proxy/1','source_sha256':info['sha256'],'source_rate':info['rate'],'frames':info['frames'],'source_size':[info['width'],info['height']],'source_pix_fmt':info['pix_fmt'],'rotation':info['rotation'],'size':[width,height],'max_side':max_side,'ffmpeg':version,'quality':'preview-8bit-sdr-full-fov-no-audio'}
    key=D.digest(json.dumps(params,sort_keys=True).encode()).split(':')[1]
    cache=Path(cache).resolve() if cache else source.parent/'.studio-cache'/'proxies';cache.mkdir(parents=True,exist_ok=True)
    manifest=cache/(key+'.json');video=cache/(key+'.mp4')
    import fcntl
    with open(str(manifest)+'.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if manifest.is_file():
            try:
                old=json.loads(manifest.read_text());validate(old,deep=True)
                if old['parameters']==params:return dict(old,cache_hit=True,manifest=str(manifest))
            except (OSError,ValueError,KeyError):pass
        # One lock for the whole build: a hardware failure retries in software here, not by
        # re-entering build(), which would flock the same file again and wait forever.
        for attempt in ((health,) if health['encoder']=='libx264' else (health,{'encoder':'libx264','videotoolbox':'software fallback: full transcode failed after healthy probe'})):
            stage=None
            try:
                with tempfile.NamedTemporaryFile(dir=cache,suffix='.mp4',delete=False) as f:stage=f.name
                args=['ffmpeg','-v','error','-nostdin','-y','-i',str(source),'-map','0:v:0','-an','-sn','-vf','fps=%d/%d,scale=%d:%d:flags=area,setsar=1'%(info['rate']['num'],info['rate']['den'],width,height),'-map_metadata','-1','-metadata:s:v:0','rotate=0','-c:v',attempt['encoder']]
                quality=['-q:v','65'] if attempt['encoder']=='h264_videotoolbox' else ['-preset','fast','-crf','18']
                try:I.command(args+quality+['-pix_fmt','yuv420p','-movflags','+faststart',stage])
                except ValueError:
                    if attempt['encoder']=='libx264':raise
                    continue
                got=I.source_info(stage)
                I.require(got['frames']==info['frames'] and got['rate']==info['rate'] and got['rotation']==0 and [got['width'],got['height']]==[width,height],'Proxy frame/time/rotation validation failed')
                os.replace(stage,video)
                result={'schema':'studio.proxy/1','source':str(source),'proxy':str(video),'proxy_sha256':I.sha(video),'parameters':params,'hardware':attempt,
                        'stamps':{'source':fsutil.stamp(source),'proxy':fsutil.stamp(video)},
                        'mapping':{'kind':'identity-frame','original_rotation_applied':True,'original_audio':True},'fidelity':'degraded preview; originals for final/eval'}
                fsutil.atomic_write(manifest,(json.dumps(result,indent=2)+'\n').encode(),0o644)
                return dict(result,cache_hit=False,manifest=str(manifest))
            finally:
                if stage and os.path.exists(stage):os.unlink(stage)
        raise I.Unsupported('Proxy transcode failed')


def validate(manifest,deep=False):
    """Fast by default: unchanged size and mtime of source and proxy since the verified build.
    Re-hashes and re-probes both files when the stamps differ, are missing, or deep=True."""
    I.require(manifest.get('schema')=='studio.proxy/1','Invalid proxy manifest')
    params=manifest['parameters'];stamps=manifest.get('stamps') or {}
    try:
        fresh=stamps.get('source')==fsutil.stamp(manifest['source']) and stamps.get('proxy')==fsutil.stamp(manifest['proxy'])
    except OSError as exc:
        raise I.Unsupported('Proxy or source missing: %s'%exc)
    if fresh and not deep:return manifest
    info=I.source_info(manifest['source'],preview=True)
    I.require(info['sha256']==params['source_sha256'],'Stale proxy source identity')
    I.require(I.sha(manifest['proxy'])==manifest['proxy_sha256'],'Corrupt proxy digest')
    got=I.source_info(manifest['proxy'])
    I.require(got['frames']==info['frames']==params['frames'] and got['rate']==info['rate']==params['source_rate'] and [got['width'],got['height']]==params['size'] and got['rotation']==0,'Proxy mapping invalid')
    return manifest


def attach(edit,manifest_paths):
    """An in-memory decoder map only; original audio/perception/captions paths survive."""
    sources={};evidence=[]
    for path in manifest_paths:
        m=validate(json.loads(Path(path).read_text()));matched=False
        for key,source in edit['sources'].items():
            if Path(source).resolve()==Path(m['source']).resolve():sources[key]=m['proxy'];matched=True
        I.require(matched,'Proxy manifest does not match an edit source')
        evidence.append({'manifest':str(Path(path).resolve()),'source_sha256':m['parameters']['source_sha256'],'proxy_sha256':m['proxy_sha256'],'fidelity':m['fidelity']})
    # Stabilization/observed plates/clone tracking depend on original pixel geometry;
    # v0 refuses these instead of inventing a coordinate mapping for measurements.
    from . import nested
    for s in edit['shots']:
        I.require(not s.get('stabilize') and not s.get('plate'),'Preview proxies do not support stabilization/plate analysis')
        for layer in nested.descendants(s.get('layers',[])):
            I.require(layer.get('type') not in ('clone','clones'),'Preview proxies do not support clone analysis')
            I.require('_plane_positions' not in layer, 'Plane placement requires tracked source bytes')
    return dict(edit,_preview_sources=dict(edit['sources'],**sources),_preview_evidence=evidence)


def picture_sources(edit):return edit.get('_preview_sources',edit['sources'])
