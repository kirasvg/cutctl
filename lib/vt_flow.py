"""Explicit experimental VT slow motion, raw bounded transport and verified cache."""
import fcntl
from fractions import Fraction
import json
import math
import os
import platform
import plistlib
import sys
from pathlib import Path
import shutil
import tempfile
import time
import numpy as np
from . import native,fsutil,runtime,footage

PROFILE={'revision':1,'quality':'quality','use_precomputed_flow':False,'submission':'random pair (clears internal temporal cache)',
         'pixel_format':'opaque linear BT.709 RGBA binary16, little endian','transfer':'BT.709 inverse OETF before FRC, OETF after; alpha=1','primaries':'bt709',
         'cache_codec':'FFV1 bgr0 RGB8; output clamp/round at the renderer RGB8 boundary','timing':'speed rational denominator <=1e6, error <=1e-9; integer source pairs, Float32 phase','model_asset_revision':None}


def validate(shot,width,height,fps):
    if shot.get('interpolation')!='flow' or shot.get('flow_backend')!='vt':raise ValueError('VT requires interpolation:flow and flow_backend:vt')
    if shot.get('type')=='panel' or any(shot.get(k) for k in ('hold','reverse')) or any(k in shot for k in ('_source_frames','step')):raise ValueError('VT flow initially supports plain forward video shots, no panels/holds/reverse/exact/stepped frames')
    n=shot.get('frames');speed=shot.get('speed',1);start=shot.get('in_s',0);focus=shot.get('focus',[.5,.5])
    if type(n) is not int or not 2<=n<=120:raise ValueError('VT flow profile needs 2..120 output frames')
    if type(speed) not in (int,float) or not math.isfinite(speed) or not .25<=speed<1:raise ValueError('VT flow initially needs constant speed in [0.25,1)')
    if type(fps) not in (int,float) or not math.isfinite(fps) or not 1<=fps<=120 or int(fps)!=fps:raise ValueError('VT flow profile requires integer edit FPS in 1..120')
    if type(width) is not int or type(height) is not int or min(width,height)<64 or max(width,height)>1920 or width*height>2073600 or width%2 or height%2:raise ValueError('VT flow profile requires even 64..1920 sides / <=2,073,600 pixels')
    if type(start) not in (int,float) or not math.isfinite(start) or start<0 or abs(start*fps-round(start*fps))>1e-6:raise ValueError('VT flow needs a finite nonnegative frame-aligned in_s')
    if not isinstance(focus,(list,tuple)) or len(focus)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=1 for v in focus):raise ValueError('VT flow requires fixed focus fractions')
    ratio=Fraction(str(speed)).limit_denominator(1_000_000)
    if ratio>=1 or abs(float(ratio)-speed)>1e-9:raise ValueError('VT speed exceeds initial rational timing precision; use ffmpeg flow')
    return {'frames':n,'input_frames':((n-1)*ratio.numerator)//ratio.denominator+2,'speed_ratio':[ratio.numerator,ratio.denominator],'speed':speed,'in_s':start,'focus':list(focus),'fps':int(fps),'width':width,'height':height}


def source_contract(path,request):
    if footage.is_photo(str(path)) or footage.is_sequence(str(path)) or not path.is_file():raise ValueError('VT flow requires a regular video file')
    if path.stat().st_size>2_000_000_000:raise ValueError('VT flow source hash budget is 2 GB')
    raw,_=native.execute(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)],15)
    info=json.loads(raw);stream=next((s for s in info['streams'] if s.get('codec_type')=='video' and not s.get('disposition',{}).get('attached_pic')),None)
    if not stream:raise ValueError('VT flow source has no video')
    if stream.get('field_order')!='progressive' or stream.get('pix_fmt') not in ('yuv420p','nv12'):raise ValueError('VT flow profile requires tagged progressive 8-bit yuv420p/nv12')
    if stream.get('sample_aspect_ratio','1:1') not in ('1:1','0:1','N/A'):raise ValueError('VT flow profile requires square pixels')
    if any(stream.get(k)!='bt709' for k in ('color_space','color_transfer','color_primaries')) or stream.get('color_range')!='tv':raise ValueError('VT flow needs explicit limited BT.709 SDR tags; no implicit colour assumptions or HDR conversion')
    try:average=Fraction(stream.get('avg_frame_rate','0/1'));real=Fraction(stream.get('r_frame_rate','0/1'))
    except (ValueError,ZeroDivisionError) as exc:raise ValueError('VT flow source FPS unavailable') from exc
    if average!=real or average!=request['fps']:raise ValueError('VT flow needs nominal CFR matching the integer edit FPS')
    origin=float(stream.get('start_time',0));duration=float(stream.get('duration') or info.get('format',{}).get('duration',0))
    if not math.isfinite(origin+duration) or abs(origin)>1e-6 or duration<=0:raise ValueError('VT flow requires a zero-origin video with measured duration')
    if request['in_s']+request['input_frames']/request['fps']>duration+1e-6:raise ValueError('VT flow needs a next-frame source handle; no end-frame fabrication')
    if not 0<stream['width']*stream['height']<=3840*2160:raise ValueError('VT flow source exceeds 4K pixel budget')
    return {k:stream.get(k) for k in ('width','height','pix_fmt','field_order','avg_frame_rate','r_frame_rate','start_time','duration','sample_aspect_ratio','color_range','color_space','color_transfer','color_primaries')}


def probe(width=540,height=960):
    try:
        # A probe validates geometry with an otherwise valid profile; no source read.
        validate({'flow_backend':'vt','interpolation':'flow','frames':2,'speed':.5},width,height,25)
        raw,provenance=native.call('vt_flow',['--probe',str(width),str(height)],15)
        raw.update(schema='studio.vt-flow-probe/1',provenance=provenance,unverified=['Processor/config support is not successful allocation, processing, speed, quality or determinism.'])
        return raw
    except (OSError,ValueError) as exc:return {'schema':'studio.vt-flow-probe/1','status':'unavailable','reason':str(exc),'native_processing':False}


def prepare(path,shot,width,height,fps):
    request=validate(shot,width,height,fps);source=Path(path).expanduser().resolve();signal=source_contract(source,request)
    digest=fsutil.sha256_file(source);exe,build=native.build('vt_flow')
    ffmpeg=Path(shutil.which('ffmpeg') or '/missing');version,_=native.execute([str(ffmpeg),'-version'],10)
    filters='fps=%d,scale=%d:%d:force_original_aspect_ratio=increase:flags=bicubic:in_color_matrix=bt709:out_color_matrix=bt709:in_range=tv:out_range=tv,crop=%d:%d:(iw-ow)*%.17g:(ih-oh)*%.17g,format=rgb24'%(request['fps'],width,height,width,height,*request['focus'])
    try:
        with Path('/System/Library/CoreServices/SystemVersion.plist').open('rb') as f:os_build=plistlib.load(f).get('ProductBuildVersion')
    except (OSError,ValueError):os_build=None
    identity={'schema':'studio.vt-flow-request/1','source_sha256':digest,'source':str(source),'signal':signal,'request':request,'profile':PROFILE,
              'helper_source_sha256':build['helper_source_sha256'],'helper_binary_sha256':build['helper_binary_sha256'],'compiler':build['compiler'],'kernel':build['platform_kernel'],
              'runtime':{'python':sys.version,'platform':platform.platform(),'os_build':os_build,'numpy':np.__version__},'implementation_sha256':fsutil.sha256_file(Path(__file__)),'ffmpeg_sha256':fsutil.sha256_file(ffmpeg),'ffmpeg_version':version.decode(errors='replace').splitlines()[0],
              'decode_filter':filters,'decode_policy':'software requested; nominal input-FPS grid, not an exhaustive original-PTS audit'}
    key=fsutil_digest(json.dumps(identity,sort_keys=True,allow_nan=False).encode());root=runtime.cache_dir()/'vt-flow';root.mkdir(parents=True,exist_ok=True)
    target=root/key.split(':')[1];frame_bytes=width*height*8
    def evidence(manifest,hit):return {'backend':'vt','cache_hit':hit,'request_sha256':key,'request':identity,'build':build,'generation':manifest['generation'],
        'unverified':['Experimental opt-in: native motion/occlusions, cross-update determinism and whole-system memory unverified.',
                      'Linear RGBA half processing; RGB8 output clamp/round; no native quality/parity or invented-detail claim.','Native cache hit is not fresh processing health.']}
    with native.heavy_job():
        with (root/(target.name+'.lock')).open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise native.Busy('VT flow cache request already running; retry after completion')
            if target.is_dir():
                try:
                    manifest=json.loads((target/'manifest.json').read_text())
                    if manifest['request_sha256']!=key or fsutil.sha256_file(target/'video.mkv')!=manifest['video_sha256']:raise ValueError('cache integrity changed')
                    if fsutil.sha256_file(source)!=digest:raise ValueError('Source changed during VT cache lookup')
                    return str(target/'video.mkv'),evidence(manifest,True)
                except (OSError,ValueError,KeyError):shutil.rmtree(target)
            space=os.statvfs(root);reserve=100_000_000+width*height*(11*request['input_frames']+15*request['frames'])
            if space.f_bavail*(space.f_frsize or space.f_bsize)<reserve:raise ValueError('Insufficient VT flow scratch/cache space; need %d bytes reserve'%reserve)
            started=time.monotonic()
            with tempfile.TemporaryDirectory(prefix='.vt-flow-',dir=root) as directory:
                stage=Path(directory);rgb_source=stage/'source.rgb';inputs=stage/'input.rgba16f';output=stage/'output.rgba16f';rgb_output=stage/'output.rgb';video=stage/'video.mkv'
                native.execute([str(ffmpeg),'-v','error','-nostdin','-threads','1','-ss','%.17g'%request['in_s'],'-i',str(source),'-map','0:v:0','-an','-sn','-vf',filters,'-frames:v',str(request['input_frames']),'-threads','1','-pix_fmt','rgb24','-f','rawvideo',str(rgb_source)],60)
                if rgb_source.stat().st_size!=width*height*3*request['input_frames']:raise ValueError('VT source handle/decode incomplete; no repeated end frame')
                encode_linear(rgb_source,inputs,width,height,request['input_frames']);rgb_source.unlink()
                try:
                    raw,seconds=native.execute([str(exe),'run',str(inputs),str(output),str(width),str(height),str(request['input_frames']),str(request['frames']),str(request['speed_ratio'][0]),str(request['speed_ratio'][1]),str(request['fps'])],120)
                    result=json.loads(raw)
                    if result.get('status')!='processed' or result.get('frames')!=request['frames'] or result.get('metadata',{}).get('revision')!=1 or result.get('interpolated_frames')!=sum((i*request['speed_ratio'][0])%request['speed_ratio'][1]!=0 for i in range(request['frames'])):raise ValueError('Invalid/missing VT processing result')
                    if output.stat().st_size!=frame_bytes*request['frames']:raise ValueError('VT output incomplete; no publish')
                except (OSError,ValueError) as exc:
                    native.save_health('vt_flow','unavailable',{'reason':str(exc)[-2000:]});raise
                boundary=decode_linear(output,rgb_output,width,height,request['frames'])
                params='format=bgr0,setparams=color_primaries=bt709:color_trc=bt709:colorspace=gbr:range=pc'
                native.execute([str(ffmpeg),'-v','error','-nostdin','-f','rawvideo','-pixel_format','rgb24','-video_size','%dx%d'%(width,height),'-framerate',str(request['fps']),'-i',str(rgb_output),'-frames:v',str(request['frames']),'-vf',params,'-c:v','ffv1','-pix_fmt','bgr0','-threads','1',str(video)],60)
                if fsutil.sha256_file(source)!=digest:raise ValueError('Source changed during VT processing; discard candidate')
                generation={'native':result,'rgb8_boundary':boundary,'native_seconds':seconds,'decode_process_encode_seconds':time.monotonic()-started}
                manifest={'schema':'studio.vt-flow-cache/1','request_sha256':key,'video_sha256':fsutil.sha256_file(video),'generation':generation}
                (stage/'manifest.json').write_text(json.dumps(manifest,allow_nan=False)+'\n');inputs.unlink();output.unlink();rgb_output.unlink();os.replace(stage,target)
            native.save_health('vt_flow','healthy-processing',{'frames':request['frames'],'peak_rss_bytes':result.get('peak_rss_bytes'),'quality':'unverified'})
            return str(target/'video.mkv'),evidence(manifest,False)


def inverse_oetf(value):
    value=np.asarray(value,dtype=np.float32)
    return np.where(value<.081,value/4.5,((value+.099)/1.099)**(1/.45))


def oetf(value):
    value=np.asarray(value,dtype=np.float32)
    return np.where(value<.018,4.5*value,1.099*np.maximum(value,0)**.45-.099)


def encode_linear(rgb_path,half_path,width,height,count):
    with Path(rgb_path).open('rb') as source,Path(half_path).open('wb') as output:
        for _ in range(count):
            raw=source.read(width*height*3)
            if len(raw)!=width*height*3:raise ValueError('Short RGB source frame')
            rgba=np.ones((height,width,4),dtype='<f2');rgba[...,:3]=inverse_oetf(np.frombuffer(raw,np.uint8).reshape(height,width,3)/255.)
            output.write(rgba.tobytes())
        if source.read(1):raise ValueError('Unexpected trailing RGB input')


def decode_linear(half_path,rgb_path,width,height,count):
    low=high=0;alpha_min=1.;alpha_max=1.
    with Path(half_path).open('rb') as source,Path(rgb_path).open('wb') as output:
        for _ in range(count):
            raw=source.read(width*height*8)
            if len(raw)!=width*height*8:raise ValueError('Short RGBA half output frame')
            rgba=np.frombuffer(raw,dtype='<f2').reshape(height,width,4).astype(np.float32)
            if not np.isfinite(rgba).all():raise ValueError('Nonfinite VT output; refusing fabricated pixels')
            alpha_min=min(alpha_min,float(rgba[...,3].min()));alpha_max=max(alpha_max,float(rgba[...,3].max()))
            if alpha_min<.999 or alpha_max>1.001:raise ValueError('VT output alpha differs from opaque source contract')
            rgb=rgba[...,:3];low+=int(np.count_nonzero(rgb<0));high+=int(np.count_nonzero(rgb>1))
            output.write(np.clip(np.rint(oetf(rgb)*255),0,255).astype(np.uint8).tobytes())
        if source.read(1):raise ValueError('Unexpected trailing RGBA output')
    return {'below_linear_zero_channels':low,'above_linear_one_channels':high,'alpha_min':alpha_min,'alpha_max':alpha_max,'encoding':'BT.709 OETF then round/clamp to RGB8'}


def fsutil_digest(raw):
    import hashlib
    return 'sha256:'+hashlib.sha256(raw).hexdigest()
