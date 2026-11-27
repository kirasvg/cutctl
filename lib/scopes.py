"""K1: sampled BT.709 SDR code-value scopes, never a delivery verdict."""
import json
import colorsys
import math
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import numpy as np
from PIL import Image,ImageDraw,ImageFont,ImageChops
from . import fsutil,native,runtime

SCHEMA='studio.scopes/1'
YUV8={'yuv420p','yuv422p','yuv444p','yuvj420p','yuvj422p','yuvj444p','nv12'}


def number(value,lo,hi):
    if type(value) not in (int,float) or not math.isfinite(value) or not lo<=value<=hi:raise ValueError('Number must be finite in [%s,%s]'%(lo,hi))
    return value


def contract(video,assume=None):
    if assume not in (None,'limited','full'):raise ValueError('Unknown BT.709 assumption')
    if video.get('pix_fmt') not in YUV8:raise ValueError('Scopes profile requires 8-bit YUV; RGB/alpha/high-bit-depth/HDR are not implemented')
    if video.get('field_order') not in (None,'unknown','progressive'):raise ValueError('Interlaced scopes are not implemented')
    assumed=[];tags={}
    for key in ('color_space','color_transfer','color_primaries'):
        value=video.get(key)
        if value in (None,'unknown','unspecified'):
            if assume is None:raise ValueError('Missing %s: explicitly use --assume-bt709 limited|full only if justified'%key)
            value='bt709';assumed.append(key)
        if value!='bt709':raise ValueError('Only BT.709 SDR tags supported; explicit assumptions cannot override '+key)
        tags[key]=value
    value={'tv':'limited','pc':'full'}.get(video.get('color_range'))
    if value is None:
        if assume is None:raise ValueError('Missing colour range; explicit assumption required')
        value=assume;assumed.append('color_range')
    elif assume is not None and assume!=value:raise ValueError('Explicit assumed range conflicts with the tagged range')
    tags['range']=value
    return dict(tags,assumed_fields=assumed,domain="nonlinear encoded Y'CbCr / derived R'G'B'; no EOTF or linear-light transform",
                y_nominal=[16,235] if value=='limited' else [0,255],chroma_center=128,chroma_scale=224 if value=='limited' else 255,
                bit_depth=8,orientation='coded raster; no autorotation',rgb_display='round-to-nearest-even 0..255; display bins clamp, excursions counted separately')


class Accumulator:
    def __init__(self,width,signal):
        self.width=width;self.signal=signal;self.frames=0;self.pixels=0
        self.wave=np.zeros((256,width),np.uint64);self.parade=np.zeros((3,256,width),np.uint64)
        self.hist=np.zeros((3,256),np.uint64);self.vector=np.zeros((256,256),np.uint64)
        self.counts={k:0 for k in ('y_at_or_below_black_rail','y_at_or_above_white_rail','y_below_nominal','y_above_nominal','dark_luma')}
        self.under=np.zeros(3,np.uint64);self.over=np.zeros(3,np.uint64)
        self.minimum=np.full(3,np.inf);self.maximum=np.full(3,-np.inf)
    def add(self,planes):
        if planes.dtype!=np.uint8 or planes.ndim!=3 or planes.shape[0]!=3 or planes.shape[2]!=self.width:raise ValueError('Expected planar uint8 YCbCr matching width')
        y,cb,cr=planes;low,high=self.signal['y_nominal'];scale=self.signal['chroma_scale']
        yf=(y.astype(np.float64)-low)/(high-low);u=(cb.astype(np.float64)-128)/scale;v=(cr.astype(np.float64)-128)/scale
        r=yf+1.5748*v;b=yf+1.8556*u;g=(yf-.2126*r-.0722*b)/.7152
        rgb=np.stack([r,g,b]);self.minimum=np.minimum(self.minimum,rgb.min(axis=(1,2)));self.maximum=np.maximum(self.maximum,rgb.max(axis=(1,2)));bins=np.rint(rgb*255).clip(0,255).astype(np.int64)
        x=np.broadcast_to(np.arange(self.width),y.shape)
        self.wave+=np.bincount((y.astype(np.int64)*self.width+x).ravel(),minlength=256*self.width).reshape(256,self.width).astype(np.uint64)
        for i in range(3):
            self.parade[i]+=np.bincount((bins[i]*self.width+x).ravel(),minlength=256*self.width).reshape(256,self.width).astype(np.uint64)
            self.hist[i]+=np.bincount(bins[i].ravel(),minlength=256).astype(np.uint64)
        self.vector+=np.bincount((cr.astype(np.int64)*256+cb).ravel(),minlength=256*256).reshape(256,256).astype(np.uint64)
        for name,mask in [('y_at_or_below_black_rail',y<=low),('y_at_or_above_white_rail',y>=high),
                          ('y_below_nominal',y<low),('y_above_nominal',y>high),('dark_luma',yf<=.01)]:
            self.counts[name]+=int(np.count_nonzero(mask))
        self.under+=np.count_nonzero(rgb < -1e-9,axis=(1,2)).astype(np.uint64)
        self.over+=np.count_nonzero(rgb > 1+1e-9,axis=(1,2)).astype(np.uint64)
        self.frames+=1;self.pixels+=y.size
    def stats(self):
        if not self.pixels:raise ValueError('Requested span contains no scope samples')
        return {'frames':self.frames,'pixels':self.pixels,'counts':self.counts,
                'fractions':{k:v/self.pixels for k,v in self.counts.items()},
                'rgb_min':self.minimum.tolist(),'rgb_max':self.maximum.tolist(),'rgb_below_nominal_fraction':(self.under/self.pixels).tolist(),'rgb_above_nominal_fraction':(self.over/self.pixels).tolist(),
                'interpretation':'Fractions describe analyzed samples only. Rail hits/dark values are not proof of clipping, intent, or a critic failure.'}


def decoded(argv,width,height,limit,timeout=90):
    """One bounded frame/error tail, checked exit, live owned group and wall deadline."""
    frame_bytes=width*height*3;buffer=bytearray();errors=bytearray();frames=0
    p=subprocess.Popen(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True,bufsize=0)
    main=threading.current_thread() is threading.main_thread()
    previous=signal.getsignal(signal.SIGTERM) if main else None
    def interrupted(signum,frame):raise SystemExit(128+signum)
    if main:signal.signal(signal.SIGTERM,interrupted)
    selector=selectors.DefaultSelector();selector.register(p.stdout,selectors.EVENT_READ,'frame');selector.register(p.stderr,selectors.EVENT_READ,'error')
    deadline=time.monotonic()+timeout
    try:
        while selector.get_map():
            remaining=deadline-time.monotonic()
            if remaining<=0:raise ValueError('Scopes decoder deadline exceeded')
            for key,_ in selector.select(min(.2,remaining)):
                chunk=os.read(key.fd,65536 if key.data=='error' else min(65536,frame_bytes-len(buffer)))
                if not chunk:selector.unregister(key.fileobj);continue
                if key.data=='error':
                    errors.extend(chunk);del errors[:-4000];continue
                buffer.extend(chunk)
                if len(buffer)==frame_bytes:
                    if frames>=limit:raise ValueError('Scopes frame budget exceeded')
                    yield np.frombuffer(bytes(buffer),np.uint8).reshape(3,height,width)
                    buffer.clear();frames+=1
        code=p.wait(timeout=max(.01,deadline-time.monotonic()))
        if code:raise ValueError('Scopes decoder failed (exit %s): '%code+errors.decode(errors='replace'))
        if buffer:raise ValueError('Scopes decoder returned a truncated raw frame')
    finally:
        selector.close();p.stdout.close();p.stderr.close()
        try:
            try:
                if p.returncode is None:
                    try:os.killpg(p.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
            finally:p.wait(timeout=5)
        finally:
            if main:signal.signal(signal.SIGTERM,previous)


def graticules(signal):
    """Encoded BT.709 RGB amplitude targets, not measured skin or a gamut verdict."""
    def cbcr(rgb):
        r,g,b=rgb;y=.2126*r+.7152*g+.0722*b
        return (128+signal['chroma_scale']*(b-y)/1.8556,
                128+signal['chroma_scale']*(r-y)/1.5748)
    colors={'R':(1,0,0),'Mg':(1,0,1),'B':(0,0,1),'Cy':(0,1,1),'G':(0,1,0),'Yl':(1,1,0)}
    targets=[{'label':name,'amplitude':amp,'code':cbcr(tuple(amp*c for c in rgb))}
             for name,rgb in colors.items() for amp in (.75,1.)]
    # A conventional positive YIQ I-axis converted through RGB to this plot's
    # BT.709 CbCr coordinates. No biological target or skin segmentation claim.
    cb,cr=cbcr(colorsys.yiq_to_rgb(.5,.15,0));u,v=cb-128,cr-128
    reach=min(127/abs(u),127/abs(v))
    return {'targets':targets,'skin_reference_end':(128+reach*u,128+reach*v),
            'waveform':[(percent,signal['y_nominal'][0]+percent/100*(signal['y_nominal'][1]-signal['y_nominal'][0])) for percent in (0,50,100)]}


def chart(acc,path):
    canvas=Image.new('RGB',(1200,830),'#101620');draw=ImageDraw.Draw(canvas)
    overlay=Image.new('RGB',canvas.size,'black');grid=ImageDraw.Draw(overlay)
    font=ImageFont.truetype(str(runtime.ROOT/'fonts/Inter-Variable.ttf'),16)
    title=ImageFont.truetype(str(runtime.ROOT/'fonts/Inter-Variable.ttf'),24)
    draw.text((24,12),'SDR SIGNAL SCOPES',font=title,fill='#ecf2fc')
    draw.text((24,47),'%d sampled frames / %d pixel observations | independent log-density panels | no quality verdict'%(acc.frames,acc.pixels),font=font,fill='#b4c2d5')
    def density(data,color):
        if data.shape[1]>520:
            reduced=np.zeros((data.shape[0],520),np.uint64)
            for column in range(data.shape[1]):reduced[:,column*520//data.shape[1]]+=data[:,column]
            data=reduced # sum columns, do not discard rare peaks during display resize
        value=np.log1p(data[::-1].astype(np.float64))
        if value.max():value/=value.max()
        rgb=(value[...,None]*np.asarray(color)).astype(np.uint8)
        return Image.fromarray(rgb).resize((520,285),getattr(Image,'Resampling',Image).NEAREST)
    panes=[(32,116,'Y waveform: 8-bit code / analysis column',acc.wave,(95,240,180)),
           (638,116,'RGB parade: display 0..1 / analysis column',np.concatenate(list(acc.parade),axis=1),(190,215,255)),
           (32,486,'RGB histograms: display bins / log count',None,None),
           (638,486,'Vectorscope: Cb code x / Cr code y',acc.vector,(180,220,255))]
    for x,y,label,data,color in panes:
        draw.text((x,y-30),label,font=font,fill='#e0eaf8')
        if data is not None:canvas.paste(density(data,color),(x,y))
        draw.rectangle((x-1,y-1,x+520,y+285),outline='#52647a')
        top='1.0' if 'parade' in label else 'max' if data is None else '255'
        draw.text((x-29,y-7),top,font=font,fill='#a4b4ca');draw.text((x-12,y+270),'0',font=font,fill='#a4b4ca')
    for i,label in enumerate(('R','G','B')):draw.text((638+i*520/3+78,403),label,font=font,fill=('#ff697b','#60dfaa','#73b3ff')[i])
    references=graticules(acc.signal)
    small=ImageFont.truetype(str(runtime.ROOT/'fonts/Inter-Variable.ttf'),12)
    for percent,code in references['waveform']:
        yy=116+round((255-code)*285/255);grid.line((32,yy,552,yy),fill='#778391');draw.text((555,yy-8),'%g / %d%%'%(code,percent),font=small,fill='#d1d8e0')
    for i,color in enumerate(('#ff697b','#60dfaa','#73b3ff')):
        values=np.log1p(acc.hist[i].astype(np.float64));maximum=max(1,float(values.max()))
        points=[(32+j*520/255,771-v*280/maximum) for j,v in enumerate(values)]
        draw.line(points,fill=color,width=2)
    grid.line((638+128*520/255,486,638+128*520/255,771),fill='#4f6175')
    grid.line((638,486+(255-128)*285/255,1158,486+(255-128)*285/255),fill='#4f6175')
    def xy(code):return (638+code[0]*520/255,486+(255-code[1])*285/255)
    grid.line((*xy((128,128)),*xy(references['skin_reference_end'])),fill='#8c7869',width=1)
    for target in references['targets']:
        x,y=xy(target['code']);radius=3 if target['amplitude']==.75 else 5
        grid.rectangle((x-radius,y-radius,x+radius,y+radius),outline='#a4b4ca')
        if target['amplitude']==1.:grid.text((max(640,min(1120,x+7)),max(488,min(751,y-8))),target['label'],font=small,fill='#d9e3f2')
    grid.text((638,434),'75/100% RGB targets | skin-hue guide: +YIQ I axis',font=small,fill='#acbbc9')
    canvas=ImageChops.lighter(canvas,overlay);draw=ImageDraw.Draw(canvas)
    draw.text((32,405),'0',font=font,fill='#a4b4ca');draw.text((514,405),str(acc.width-1),font=font,fill='#a4b4ca')
    for x in (32,638):
        draw.text((x,775),'0',font=font,fill='#a4b4ca');draw.text((x+485,775),'255',font=font,fill='#a4b4ca')
    draw.text((24,800),'RGB display bins clamp 0..1; outside-range counts and extrema remain in report. Y/Cb/Cr bins retain 0..255.',font=font,fill='#b4c2d5')
    canvas.save(path)


def health():
    try:
        path=runtime.cache_dir()/'scopes-health.json'
        if path.stat().st_size>65536:return {'status':'not-probed'}
        row=json.loads(path.read_text())
        if row['source_sha256']!=fsutil.sha256_file(Path(__file__)):return {'status':'stale-probe'}
        exe=Path(shutil.which('ffmpeg') or '/missing');stat=exe.stat()
        if row['ffmpeg_stat']!=[str(exe),stat.st_size,stat.st_mtime_ns]:return {'status':'stale-probe'}
        return row
    except (OSError,ValueError,KeyError,TypeError):return {'status':'not-probed'}


def analyze(path,out,start=0,duration=30,fps=1,max_side=640,assume=None,role='unknown'):
    number(start,0,86400);number(duration,.01,300);number(fps,.1,12)
    if type(max_side) is not int or not 16<=max_side<=1920:raise ValueError('max_side must be 16..1920')
    limit=math.ceil(duration*fps)
    if limit>300:raise ValueError('Scopes profile limits sampling to 300 frames; reduce duration/fps')
    if role not in ('source','rendered','unknown'):raise ValueError('Unknown source role')
    source=Path(path).expanduser().resolve();output=Path(out).expanduser().resolve()
    if output.exists():raise ValueError('Choose a new scope output directory')
    if not source.is_file():raise ValueError('Source must exist')
    digest=fsutil.sha256_file(source)
    raw,_=native.execute(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(source)],15)
    probe=json.loads(raw);video=next((v for v in probe['streams'] if v.get('codec_type')=='video' and not v.get('disposition',{}).get('attached_pic')),None)
    if video is None:raise ValueError('Source has no video')
    signal_contract=contract(video,assume)
    iw,ih=video['width'],video['height']
    if type(iw) is not int or type(ih) is not int or min(iw,ih)<1 or max(iw,ih)>8192 or iw*ih>3840*2160:raise ValueError('Scopes source geometry exceeds bounded 4K pixel profile')
    ancestor=output.parent
    while not ancestor.is_dir() and ancestor!=ancestor.parent:ancestor=ancestor.parent
    space=os.statvfs(ancestor)
    if space.f_bavail*(space.f_frsize or space.f_bsize)<20_000_000:raise ValueError('Insufficient free space for scope artifacts (20 MB reserve)')
    factor=min(1,max_side/max(iw,ih));w=max(1,int(iw*factor));h=max(1,int(ih*factor))
    rng='tv' if signal_contract['range']=='limited' else 'pc'
    filters='setpts=PTS-STARTPTS,fps=%s,scale=%d:%d:flags=bilinear+bitexact:in_color_matrix=bt709:out_color_matrix=bt709:in_range=%s:out_range=%s,format=yuv444p'%(fps,w,h,rng,rng)
    argv=['ffmpeg','-v','error','-nostdin','-threads','1','-noautorotate','-ss','%.9f'%start,'-t','%.9f'%duration,'-i',str(source),'-map','0:'+str(video['index']),'-an','-sn','-vf',filters,'-frames:v',str(limit),'-threads','1','-pix_fmt','yuv444p','-f','rawvideo','-']
    version,_=native.execute(['ffmpeg','-version'],10)
    acc=Accumulator(w,signal_contract);started=time.monotonic()
    with native.heavy_job():
        for frame in decoded(argv,w,h,limit):acc.add(frame)
    elapsed=time.monotonic()-started;stats=acc.stats()
    if fsutil.sha256_file(source)!=digest:raise ValueError('Source changed during scopes; discard observation')
    report={'schema':SCHEMA,'status':'observed','source':{'path':str(source),'sha256':digest,'role_declared':role,
             'stream_index':video['index'],'stream_tags':{k:video.get(k) for k in ('pix_fmt','color_range','color_space','color_transfer','color_primaries','field_order','start_time','chroma_location','sample_aspect_ratio')}},
            'signal':signal_contract,'sampling':{'requested_span':[start,start+duration],'fps':fps,'frame_budget':limit,'frames':acc.frames,
             'coded_size':[iw,ih],'analysis_size':[w,h],'resize':'bilinear+bitexact','exhaustive':False,
             'time_base':'start is input seek offset relative to container start; nominal retained-video FPS grid; may omit/duplicate source frames; exact original PTS mapping not established'},
            'statistics':stats,'provenance':{'ffmpeg':version.decode(errors='replace').splitlines()[0],'filter':filters,
             'implementation_sha256':fsutil.sha256_file(Path(__file__)),'decode_and_accumulate_s':elapsed,'backend':'software FFmpeg; one streaming decoder','limits':{'decoder_seconds':90,'stderr_tail_bytes':4000,'artifact_free_bytes':20000000}},
            'findings':[],'unverified':['Measurements describe sampled/downscaled pixels, not exhaustive source clipping or mastering compliance.',
             'Intentional black/highlights and out-of-gamut values are observations, never automatic critic failures.',
             'Stream tags/explicit assumptions are not colour calibration or exhaustive detection of changing frame metadata.',
             'No HDR, high-bit-depth, RGB/alpha input, skin segmentation, skin-line judgement or linear-light measurement.',
             'A source/rendered role is caller-declared. This tool does not attribute a difference to grading.',
             'Whole-process-family/system memory and pressure are not certified by the frame bounds.']}
    output.mkdir(parents=True,exist_ok=False)
    np.savez_compressed(output/'bins.npz',waveform_y=acc.wave,parade_rgb=acc.parade,histogram_rgb=acc.hist,vectorscope_cbcr=acc.vector)
    chart(acc,output/'scopes.png')
    report['artifacts']={name:{'file':name,'sha256':fsutil.sha256_file(output/name)} for name in ('bins.npz','scopes.png')}
    try:
        exe=Path(shutil.which('ffmpeg'));stat=exe.stat();cache=runtime.cache_dir();cache.mkdir(parents=True,exist_ok=True)
        fsutil.atomic_write(cache/'scopes-health.json',(json.dumps({'status':'healthy-decode-and-accumulate','measured_at':time.time(),
            'source_sha256':fsutil.sha256_file(Path(__file__)),'ffmpeg_stat':[str(exe),stat.st_size,stat.st_mtime_ns],'frames':acc.frames})+'\n').encode())
    except OSError as exc:report['unverified'].append('Optional health cache write failed: '+str(exc))
    fsutil.atomic_write(output/'report.json',(json.dumps(report,indent=2,allow_nan=False)+'\n').encode())
    return report
