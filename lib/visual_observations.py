"""Bounded, opt-in Vision observations; no automatic ranking or quality verdict."""
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time
from fractions import Fraction
from PIL import Image,ImageOps
from . import native,runtime,fsutil

SCHEMA='studio.visual-observations/1'
STILLS={'.png','.jpg','.jpeg','.webp'}
PROFILE={'proxy_size':[512,512],'resize':'LANCZOS for stills; FFmpeg bilinear for video; aspect fit, 128 RGB letterbox',
         'colour':'8-bit unmanaged display RGB; image ICC not converted; no colour-quality or HDR claim',
         'orientation':'EXIF transpose for stills; FFmpeg autorotate for video; native orientation up',
         'feature_request':'VNGenerateImageFeaturePrintRequest','feature_revision':2,'feature_crop':'scaleFit',
         'aesthetics_request':'VNCalculateImageAestheticsScoresRequest','aesthetics_revision':1,'model_asset_revision':None}


def probe():
    try:
        raw,provenance=native.call('visual_native',['--probe'],15)
        return dict(raw,schema='studio.visual-probe/1',provenance=provenance,unverified=['API availability is not native inference health or semantic quality.'])
    except (OSError,ValueError) as exc:return {'schema':'studio.visual-probe/1','status':'unavailable','reason':str(exc),'native_inference':False}


def integer(value,low,high):
    if type(value) is not int or not low<=value<=high:raise ValueError('Expected integer in %d..%d'%(low,high))
    return value


def image_proxy(path):
    with Image.open(path) as image:
        if image.width*image.height>3840*2160 or image.width<1 or image.height<1:raise ValueError('Still exceeds 4K pixel budget')
        if getattr(image,'n_frames',1)!=1:raise ValueError('Animated/multi-frame stills need an explicit video source')
        image=ImageOps.exif_transpose(image).convert('RGBA')
        base=Image.new('RGBA',image.size,(128,128,128,255));base.alpha_composite(image)
        image=ImageOps.contain(base.convert('RGB'),(512,512),getattr(Image,'Resampling',Image).LANCZOS)
        result=Image.new('RGB',(512,512),(128,128,128));result.paste(image,((512-image.width)//2,(512-image.height)//2))
        return result


def sample_source(path,samples):
    if path.suffix.lower() in STILLS:
        with Image.open(path) as image:
            details={'coded_size':list(image.size),'exif_orientation':image.getexif().get(274,1)}
        return dict(details,kind='still',sampling='one upright still; t_s is null'),[{'nominal_frame':None,'t_s':None}]
    raw,_=native.execute(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)],15)
    info=json.loads(raw);video=next((v for v in info['streams'] if v.get('codec_type')=='video' and not v.get('disposition',{}).get('attached_pic')),None)
    if not video:raise ValueError('Source has no video stream')
    if not 0<video['width']*video['height']<=3840*2160:raise ValueError('Video exceeds 4K pixel budget')
    if video.get('sample_aspect_ratio','1:1') not in ('1:1','N/A','0:1'):raise ValueError('Visual profile requires square pixels')
    if video.get('color_transfer') in ('smpte2084','arib-std-b67'):raise ValueError('HDR requires an explicit display transform; visual profile is SDR only')
    try:rate=Fraction(video.get('avg_frame_rate') or video.get('r_frame_rate') or '0/1')
    except (ValueError,ZeroDivisionError) as exc:raise ValueError('Missing/invalid video FPS') from exc
    duration=float(video.get('duration') or info.get('format',{}).get('duration',0))
    if not math.isfinite(duration) or not 0<duration<=3600 or not 0<rate<=240:raise ValueError('Visual video profile requires <=1 hour and 0<fps<=240')
    frames=max(1,math.floor(duration*float(rate)));count=min(samples,frames)
    indices=[frames//2] if count==1 else [i*(frames-1)//(count-1) for i in range(count)]
    return {'kind':'video','fps':[rate.numerator,rate.denominator],'duration_s':duration,'coded_size':[video['width'],video['height']],
            'sampling':'nominal FPS grid seek relative to input start; original source PTS/frame identity not established',
            'stream_tags':{k:video.get(k) for k in ('color_transfer','color_space','color_primaries','sample_aspect_ratio')}},[{'nominal_frame':i,'t_s':i/float(rate)} for i in indices]


def video_proxy(path,t_s):
    filters='scale=512:512:force_original_aspect_ratio=decrease:flags=bilinear,pad=512:512:(ow-iw)/2:(oh-ih)/2:color=0x808080,setsar=1,format=rgb24'
    raw,_=native.execute(['ffmpeg','-v','error','-nostdin','-threads','1','-ss','%.9f'%t_s,'-i',str(path),'-map','0:v:0','-an','-sn','-vf',filters,'-frames:v','1','-threads','1','-f','rawvideo','-pix_fmt','rgb24','-'],30)
    if len(raw)!=512*512*3:raise ValueError('Missing/incomplete visual proxy frame; no fabricated sample')
    return Image.frombytes('RGB',(512,512),raw)


def checked_backend(raw,mode,count,k):
    if raw.get('status') not in ('observed','partial','unavailable') or raw.get('mode')!=mode:raise ValueError('Invalid visual helper status/mode')
    rows=raw.get('samples')
    if not isinstance(rows,list) or len(rows)!=count:raise ValueError('Missing visual observations')
    metadata=raw.get('metadata',{})
    if metadata.get('feature_revision')!=2 or metadata.get('aesthetics_revision')!=1 or metadata.get('feature_crop')!='scaleFit':raise ValueError('Visual request profile changed')
    def number(value,low=0,high=float('inf')):
        if type(value) not in (float,int) or not math.isfinite(value) or not low<=value<=high:raise ValueError('Invalid visual observation number')
    observed={i for i,row in enumerate(rows) if row.get('status')=='observed'}
    expected='observed' if len(observed)==count else 'partial' if observed else 'unavailable'
    if raw['status']!=expected:raise ValueError('Inconsistent visual helper status')
    for i,row in enumerate(rows):
        if row.get('index')!=i or row.get('status') not in ('observed','unavailable','not-attempted'):raise ValueError('Invalid visual observation identity')
        if i not in observed:
            if not isinstance(row.get('reason'),str) or not row['reason']:raise ValueError('Missing unavailable reason')
            if set(row)&{'overall_score','is_utility','self_distance','feature_sha256','element_count','neighbours'}:raise ValueError('Unavailable observation cannot contain a score/feature')
            continue
        if mode=='aesthetics':
            number(row.get('overall_score'),-1,1)
            if type(row.get('is_utility')) is not bool:raise ValueError('Invalid utility flag')
        else:
            number(row.get('self_distance'))
            if not re.fullmatch(r'sha256:[a-f0-9]{64}',row.get('feature_sha256','')):raise ValueError('Missing feature signature')
            if type(row.get('element_count')) is not int or not 0<row['element_count']<=100000:raise ValueError('Invalid feature length')
            neighbours=row.get('neighbours')
            if not isinstance(neighbours,list) or len(neighbours)!=min(k,len(observed)-1):raise ValueError('Invalid neighbour count')
            seen=set();order=[]
            for match in neighbours:
                index=match.get('index')
                if type(index) is not int or index==i or index not in observed or index in seen:raise ValueError('Invalid neighbour identity')
                seen.add(index);number(match.get('distance'));order.append((match['distance'],index))
            if order!=sorted(order):raise ValueError('Neighbours must be distance-sorted with index tie breaks')
    return raw


def analyze(files,out,samples=4,top_k=3):
    integer(samples,1,16);integer(top_k,1,10)
    if not isinstance(files,(list,tuple)) or not 1<=len(files)<=16:raise ValueError('Visual profile requires 1..16 source files')
    paths=[Path(p).expanduser().resolve() for p in files];destination=Path(out).expanduser().resolve()
    if destination.exists():raise ValueError('Choose a new visual observation output directory')
    if len(set(paths))!=len(paths):raise ValueError('Duplicate source paths; choose distinct files')
    sources=[];observations=[];total=0;started=time.monotonic()
    def deadline():
        if time.monotonic()-started>180:raise ValueError('Visual preparation deadline exceeded')
    for path in paths:
        if not path.is_file() or not 0<path.stat().st_size<=1_000_000_000:raise ValueError('Source must be a nonempty file <=1 GB')
        total+=path.stat().st_size
        if total>2_000_000_000:raise ValueError('Visual source bytes exceed 2 GB aggregate budget')
        digest=fsutil.sha256_file(path);info,times=sample_source(path,samples);deadline()
        if len(observations)+len(times)>64:raise ValueError('Visual profile limits total samples to 64; reduce files/samples')
        source_index=len(sources);sources.append(dict(info,path=str(path),sha256=digest))
        for entry in times:observations.append(dict(entry,index=len(observations),source_index=source_index))
    ancestor=destination.parent
    while not ancestor.is_dir() and ancestor!=ancestor.parent:ancestor=ancestor.parent
    st=os.statvfs(ancestor)
    if st.f_bavail*(st.f_frsize or st.f_bsize)<100_000_000:raise ValueError('Visual observation artifacts require 100 MB disk reserve')
    with tempfile.TemporaryDirectory(prefix='studio-visual-') as directory:
        proxies=[]
        for row in observations:
            path=paths[row['source_index']]
            proxy=image_proxy(path) if sources[row['source_index']]['kind']=='still' else video_proxy(path,row['t_s'])
            output=Path(directory)/('%03d.png'%row['index']);proxy.save(output);proxies.append(str(output))
            row['proxy_sha256']=fsutil.sha256_file(output);deadline()
        exe,provenance=native.build('visual_native');backends={};timings={}
        for mode in ('features','aesthetics'):
            with native.heavy_job():raw,seconds=native.execute([str(exe),mode,str(top_k),*proxies],120)
            data=checked_backend(json.loads(raw),mode,len(proxies),top_k)
            backends[mode]=data;timings[mode]=seconds
    for source,path in zip(sources,paths):
        if fsutil.sha256_file(path)!=source['sha256']:raise ValueError('Source changed during visual observations; discard report')
    observed={mode:sum(row['status']=='observed' for row in data['samples']) for mode,data in backends.items()}
    known=sum(observed.values());status='observed' if known==2*len(observations) else 'partial' if known else 'unavailable'
    for i,row in enumerate(observations):
        row['feature']=backends['features']['samples'][i];row['aesthetics']=backends['aesthetics']['samples'][i]
    result={'schema':SCHEMA,'status':status,'advisory':True,'sources':sources,'profile':dict(PROFILE),'samples':observations,
            'counts':dict(observed,samples=len(observations)),'top_k':top_k,
            'provenance':dict(provenance,preparation_and_inference_seconds=time.monotonic()-started,backend_seconds=timings,
                              requests={mode:data['metadata'] for mode,data in backends.items()},peak_helper_rss_bytes={mode:data.get('peak_rss_bytes') for mode,data in backends.items()}),
            'unverified':['Sampled aesthetics is not editing merit, sharpness, a quality verdict or an acceptance decision.',
                'Feature distances are raw smaller-is-nearer values, not calibrated percentages, identities or match-cut scores.',
                'No cross-request-revision/OS/model comparison, native-regeneration determinism or complete temporal coverage claimed.',
                'Native helper RSS checks exclude compiler, decoder and OS services; whole-system 8 GB fit is not certified.',
                'No suggest ranking, critic verdict, render output or default perception behaviour changed.']}
    native.save_health('visual_native','healthy-inference' if status=='observed' else 'partial-inference' if known else 'unavailable',{'counts':result['counts'],'backend_status':{k:v['status'] for k,v in backends.items()}})
    destination.mkdir(parents=True,exist_ok=False)
    fsutil.atomic_write(destination/'report.json',(json.dumps(result,indent=2,allow_nan=False)+'\n').encode())
    return result


def summary(report,out):
    return {'schema':SCHEMA,'status':report['status'],'advisory':True,'counts':report['counts'],'top_k':report['top_k'],
            'report':str(Path(out).resolve()/'report.json'),'unverified':['No quality verdict; native observations may be unavailable. Read per-sample reasons in report.']}
