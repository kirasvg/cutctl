"""Opt-in global-translation shutter integration, with strict temporal handles.

This is a CPU translation subset, not dense optical flow. Guards are heuristics;
small occlusions/cuts can pass. No fresh-native/determinism/quality claim is made.
"""
from pathlib import Path
import json,math,os,platform,resource,shutil,sys,tempfile,time
import numpy as np
from PIL import __version__ as PILLOW_VERSION
from . import footage,fsutil,motion,native,nested,runtime,stylize,vt_flow

PROFILE={'revision':1,'backend':'translation-cpu','exposure':'centered uniform midpoint samples, shutter in output-frame periods',
         'light':'inverse BT.709 OETF, float32 integration, BT.709 OETF round/clamp to RGB8',
         'ordering':'source crop -> exposure -> flip/mirror -> shot FX -> layers -> post',
         'edge':'clamp spatial sampling to current-frame edges; no newly exposed texture reconstruction',
         'guards':{'confidence_min':.6,'aligned_mean_absolute_rgb_max':.02,'velocity_change_px_max':.75,'displacement_px_max':16,'sample_spacing_px_max':1},
         'quality':'experimental global translation only; small cuts, local motion, parallax and occlusions are not certified'}


def code_identity():
    return {name:fsutil.sha256_file(runtime.ROOT/'lib'/name) for name in ('motion_exposure.py','motion.py','stylize.py','vt_flow.py')}


def save_health(status,detail):
    exe=Path(shutil.which('ffmpeg') or '/missing');info=exe.stat()
    row={'status':status,'detail':detail,'measured_at':time.time(),'code':code_identity(),'ffmpeg_stat':[str(exe),info.st_size,info.st_mtime_ns],
         'runtime':[sys.version,np.__version__,PILLOW_VERSION,platform.platform()]}
    fsutil.atomic_write(runtime.cache_dir()/'motion-exposure-health.json',(json.dumps(row,allow_nan=False)+'\n').encode())


def health():
    try:
        path=runtime.cache_dir()/'motion-exposure-health.json'
        if path.stat().st_size>65536:return {'status':'not-probed'}
        row=json.loads(path.read_text());exe=Path(shutil.which('ffmpeg') or '/missing');info=exe.stat()
        if row['code']!=code_identity() or row['ffmpeg_stat']!=[str(exe),info.st_size,info.st_mtime_ns] or row['runtime']!=[sys.version,np.__version__,PILLOW_VERSION,platform.platform()]:return {'status':'stale-probe'}
        return row
    except (OSError,ValueError,KeyError,TypeError):return {'status':'not-probed'}


def validate(shot,width,height,fps):
    cfg=shot.get('motion_exposure')
    if not isinstance(cfg,dict) or set(cfg)-{'backend','shutter','samples'} or cfg.get('backend')!='translation-cpu':raise ValueError('motion_exposure requires backend:translation-cpu, shutter and optional samples')
    shutter=cfg.get('shutter');samples=cfg.get('samples',5)
    if type(shutter) not in (int,float) or not math.isfinite(shutter) or not 0<shutter<=1:raise ValueError('motion_exposure shutter must be a finite fraction in (0,1] of one output-frame period')
    if type(samples) is not int or samples not in (3,5,7):raise ValueError('motion_exposure samples must be 3, 5 or 7 uniform midpoint samples')
    if shot.get('type')=='panel' or any(shot.get(k) for k in ('hold','reverse','cutout','matte','subject')) or any(k in shot for k in ('_source_frames','step','stabilize','flow_backend','_recipe')):raise ValueError('motion_exposure initially needs plain forward video, no panels/holds/reverse/exact/stepped frames/stabilization/mattes/recipes')
    if any(layer.get('behind_subject') or layer.get('type') in ('outline','sticker') for layer in nested.descendants(shot.get('layers',[]))):raise ValueError('motion_exposure initial profile excludes subject-matte layers')
    speed=shot.get('speed',1)
    if type(speed) not in (int,float) or speed!=1 or shot.get('interpolation','nearest')!='nearest':raise ValueError('motion_exposure initially requires constant speed 1 and nearest interpolation')
    n=shot.get('frames');start=shot.get('in_s',0);focus=shot.get('focus',[.5,.5])
    if type(n) is not int or not 1<=n<=120:raise ValueError('motion_exposure requires 1..120 output frames')
    if type(fps) not in (int,float) or not math.isfinite(fps) or not 1<=fps<=120 or int(fps)!=fps:raise ValueError('motion_exposure requires integer edit FPS in 1..120')
    if type(width) is not int or type(height) is not int or min(width,height)<64 or max(width,height)>960 or width*height>540*960 or width%2 or height%2:raise ValueError('motion_exposure requires even 64..960 sides and <=540x960 pixels; use a short proxy first')
    if type(start) not in (int,float) or not math.isfinite(start) or start*fps<1-1e-6 or abs(start*fps-round(start*fps))>1e-6:raise ValueError('motion_exposure needs a frame-aligned in_s and one original previous-frame handle')
    if not isinstance(focus,(list,tuple)) or len(focus)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=1 for v in focus):raise ValueError('motion_exposure requires fixed focus fractions')
    return {'frames':n,'input_frames':n+2,'fps':int(fps),'width':width,'height':height,'in_s':round(start*fps)/fps-1/fps,'center_in_s':start,'focus':list(focus),'shutter':shutter,'samples':samples}


def pair(a,b):
    if np.array_equal(a,b):return np.zeros(2),{'delta_px':[0.,0.],'confidence':1.,'aligned_mean_absolute_rgb':0.}
    # Full-resolution phase correlation on a <=320-pixel proxy. Residual is
    # measured on the original decoded RGB frames, excluding the warped border.
    aa=motion.gray(a,320);bb=motion.gray(b,320);delta,confidence=motion.translation(aa,bb)
    delta=delta*np.array([a.shape[1]/aa.shape[1],a.shape[0]/aa.shape[0]])
    if confidence<.6 or np.max(np.abs(delta))>min(16,min(a.shape[:2])/8):raise ValueError('motion_exposure unsupported motion: low translation confidence or displacement exceeds profile')
    yy,xx=np.mgrid[:a.shape[0],:a.shape[1]].astype(np.float32)
    predicted=stylize.bilinear(a.astype(np.float32)/255,xx-delta[0],yy-delta[1])
    margin=np.ceil(np.abs(delta)).astype(int)+2;mx,my=margin
    residual=float(np.abs(predicted[my:-my,mx:-mx]-b[my:-my,mx:-mx]/255.).mean())
    if not math.isfinite(residual) or residual>.02:raise ValueError('motion_exposure unsupported motion/source cut: aligned RGB residual exceeds 0.02')
    return delta,{'delta_px':delta.tolist(),'confidence':confidence,'aligned_mean_absolute_rgb':residual}


def expose(current,velocity,shutter,samples):
    if np.max(np.abs(velocity))<1e-6:return current.copy()
    linear=vt_flow.inverse_oetf(current.astype(np.float32)/255);acc=np.zeros_like(linear)
    yy,xx=np.mgrid[:current.shape[0],:current.shape[1]].astype(np.float32)
    for index in range(samples):
        offset=((index+.5)/samples-.5)*shutter
        acc+=stylize.bilinear(linear,xx-float(velocity[0])*offset,yy-float(velocity[1])*offset)
    return np.clip(np.rint(vt_flow.oetf(acc/samples)*255),0,255).astype(np.uint8)


def peak_rss():
    value=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(value*(1 if sys.platform=='darwin' else 1024))


def frames(path,width,height,count):
    size=width*height*3
    with Path(path).open('rb') as source:
        for _ in range(count):
            raw=source.read(size)
            if len(raw)!=size:raise ValueError('motion_exposure incomplete frame transport; no endpoint repetition')
            yield np.frombuffer(raw,np.uint8).reshape(height,width,3)
        if source.read(1):raise ValueError('motion_exposure unexpected trailing frame bytes')


def integrate(input_path,output_path,request):
    source=frames(input_path,request['width'],request['height'],request['input_frames']);rows=[];started=time.monotonic()
    try:
        previous=next(source);current=next(source);before,measurement=pair(previous,current)
        with Path(output_path).open('wb') as target:
            for index in range(request['frames']):
                following=next(source);after,following_measurement=pair(current,following)
                if np.max(np.abs(after-before))>.75:raise ValueError('motion_exposure accelerating/inconsistent translation exceeds 0.75 px per frame')
                velocity=(before+after)/2
                if np.linalg.norm(velocity)*request['shutter']/request['samples']>1+1e-6:raise ValueError('motion_exposure sampling exceeds 1 px per shutter sample; reduce shutter or increase samples within the profile')
                target.write(expose(current,velocity,request['shutter'],request['samples']).tobytes())
                rows.append({'frame':index,'velocity_px_per_frame':velocity.tolist(),'before':measurement,'after':following_measurement})
                previous,current=current,following;before,measurement=after,following_measurement
                if peak_rss()>2*1024**3:raise ValueError('motion_exposure process exceeds 2 GiB peak RSS budget')
                if time.monotonic()-started>120:raise ValueError('motion_exposure integration exceeds cooperative 120-second deadline')
            try:next(source)
            except StopIteration:pass
    finally:source.close()
    return {'frames':rows,'peak_python_process_rss_bytes':peak_rss(),'integration_seconds':time.monotonic()-started,'memory_note':'Process high-water mark, not incremental/native/FFmpeg/system-family RSS'}


def prepare(path,shot,width,height,fps):
    request=validate(shot,width,height,fps);source=Path(path).expanduser().resolve()
    try:signal=vt_flow.source_contract(source,request)
    except ValueError as exc:raise ValueError(str(exc).replace('VT flow','motion_exposure')) from exc
    digest=fsutil.sha256_file(source);ffmpeg=Path(shutil.which('ffmpeg') or '/missing')
    version,_=native.execute([str(ffmpeg),'-version'],10)
    filters='fps=%d,scale=%d:%d:force_original_aspect_ratio=increase:flags=bicubic:in_color_matrix=bt709:out_color_matrix=bt709:in_range=tv:out_range=tv,crop=%d:%d:(iw-ow)*%.17g:(ih-oh)*%.17g,format=rgb24'%(request['fps'],width,height,width,height,*request['focus'])
    stat=ffmpeg.stat();workspace=os.environ.get('STUDIO_WORKSPACE')
    readable=not workspace or ffmpeg.resolve().is_relative_to(Path(workspace).resolve())
    executable={'path':str(ffmpeg.resolve()),'size_bytes':stat.st_size,'mtime_ns':stat.st_mtime_ns,
                'sha256':fsutil.sha256_file(ffmpeg) if readable else None,
                'hash_unavailable_reason':None if readable else 'Executable bytes are outside the workspace read boundary; identity uses version/path/stat, not a byte hash.'}
    identity={'schema':'studio.motion-exposure-request/1','source_sha256':digest,'signal':signal,'request':request,'profile':PROFILE,
              'implementations':code_identity(),
              'ffmpeg_identity':executable,'ffmpeg_version':version.decode(errors='replace').splitlines()[0],
              'runtime':{'python':sys.version,'numpy':np.__version__,'pillow':PILLOW_VERSION,'platform':platform.platform()},'decode_filter':filters,'decode_policy':'software requested, nominal CFR grid; not an exhaustive original-PTS audit'}
    key=vt_flow.fsutil_digest(json.dumps(identity,sort_keys=True,allow_nan=False).encode());root=runtime.cache_dir()/'motion-exposure';root.mkdir(parents=True,exist_ok=True);target=root/key.split(':')[1]
    def evidence(manifest,hit):return {'backend':'translation-cpu','cache_hit':hit,'request_sha256':key,'request':identity,'generation':manifest['generation'],'quality':'unverified on real pans/occlusions/local motion; heuristic guards are not a cut oracle'}
    with native.heavy_job():
        if target.is_dir():
            try:
                if (target/'manifest.json').stat().st_size>1_000_000:raise ValueError('Cache manifest exceeds profile limit')
                manifest=json.loads((target/'manifest.json').read_text())
                if manifest['request_sha256']!=key or (target/'frames.rgb').stat().st_size!=request['frames']*width*height*3 or fsutil.sha256_file(target/'frames.rgb')!=manifest['frames_sha256'] or fsutil.sha256_file(source)!=digest:raise ValueError('Cache/source integrity changed')
                return target/'frames.rgb',evidence(manifest,True)
            except (OSError,ValueError,KeyError):shutil.rmtree(target)
        reserve=6_000_000_000+(request['frames']+request['input_frames'])*width*height*3+10_000_000
        if shutil.disk_usage(root).free<reserve:raise ValueError('motion_exposure requires 6 GB free after bounded raw scratch/cache allocation')
        with tempfile.TemporaryDirectory(prefix='.motion-exposure-',dir=root) as directory:
            stage=Path(directory);inputs=stage/'source.rgb';output=stage/'frames.rgb'
            try:
                native.execute([str(ffmpeg),'-v','error','-nostdin','-threads','1','-ss','%.17g'%request['in_s'],'-i',str(source),'-map','0:v:0','-an','-sn','-vf',filters,'-frames:v',str(request['input_frames']),'-threads','1','-pix_fmt','rgb24','-f','rawvideo',str(inputs)],60)
                if inputs.stat().st_size!=width*height*3*request['input_frames']:raise ValueError('motion_exposure source handle/decode incomplete; no endpoint fabrication')
                generation=integrate(inputs,output,request)
                if fsutil.sha256_file(source)!=digest:raise ValueError('Source changed during motion_exposure; discard candidate')
                manifest={'schema':'studio.motion-exposure-cache/1','request_sha256':key,'frames_sha256':fsutil.sha256_file(output),'generation':generation}
                inputs.unlink();(stage/'manifest.json').write_text(json.dumps(manifest,allow_nan=False)+'\n');os.replace(stage,target)
            except (OSError,ValueError) as exc:
                save_health('unavailable',{'reason':str(exc)[-2000:]});raise
        save_health('healthy-processing',{'frames':request['frames'],'quality':'translation-only experiment; real motion unverified','peak_python_process_rss_bytes':generation['peak_python_process_rss_bytes']})
        return target/'frames.rgb',evidence(manifest,False)
