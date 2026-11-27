"""Opt-in bounded Core Image exposure preview. CPU reference/default stays intact."""
import json,math,os,select,signal,subprocess,time,threading
import numpy as np
from . import fx,native

CONTRACT={'profile':'ci-exposure-preview-v1','default':False,'finals':'CPU only',
 'pixel_contract':'little-endian float32 RGBA, opaque alpha=1; code-space multiply then clamp; no colour management/resampling',
 'scope':'one static grade exposure in shot FX; all other chains/post/layers use CPU',
 'limits':'<=960 sides, <=540*960 pixels, <=300 frames/render; one in-flight frame; one helper/render; workers=1',
 'validation':'every eligible frame compared with CPU reference; mean<=1/max<=4 in rounded uint8 codes',
 'alpha_edges':'not eligible; opaque RGB stage only; no alpha-path parity claim'}


def exposure(effects):
    if not isinstance(effects,list) or len(effects)!=1:return None
    p=effects[0]
    if not isinstance(p,dict) or p.get('type')!='grade' or set(p)-{'id','type','exposure'}:return None
    value=p.get('exposure',1)
    return float(value) if type(value) in (int,float) and math.isfinite(value) and 0<=value<=4 else None


def policy(edit,w,h,workers=None,indices=None):
    if not edit.get('_draft_preview') and not edit.get('_ci_stills'):raise ValueError('CI preview requires --draft or --stills; finals remain CPU')
    if edit.get('_graph_enabled'):raise ValueError('CI preview and CPU graph flags cannot be combined')
    if workers not in (None,1):raise ValueError('CI preview requires workers=1')
    if not (0<w<=960 and 0<h<=960 and w*h<=540*960):raise ValueError('CI preview size exceeds <=960 sides / 540x960 pixel budget; reduce --scale')
    if sum(s['frames'] for s in edit['shots'])>300:raise ValueError('CI preview limited to <=300 authored frames')
    allowed={'name','note','id','source','in_s','frames','beats','focus','flip','mirror','background','fx','post','layers','keep_audio'}
    for shot in edit['shots']:
        if set(shot)-allowed:raise ValueError('CI preview first profile needs plain cuts; no retiming/mattes/analysis/recipes/transitions')
        for layer in shot.get('layers',[]):
            if layer.get('type') not in ('text','rect') or layer.get('behind_subject') or layer.get('fx') or 'track' in layer or layer.get('at')=='auto' or isinstance(layer.get('at'),dict) or layer.get('color')=='auto':
                raise ValueError('CI preview supports ordinary CPU text/rect layers; no look/matte/nested layers')
    selected=list(range(len(edit['shots']))) if indices is None else list(indices)
    chains=[edit['shots'][k].get('fx',[]) for k in selected]
    eligible=sum(exposure(c) is not None for c in chains)
    if not eligible:raise ValueError('CI preview has no eligible static grade-exposure shot FX; refusing zero GPU coverage')
    return {'contract':CONTRACT,'eligible_shots':eligible,'shots':len(chains),'eligible_nodes':eligible,
        'selected_shot_indices':selected,'fx_nodes':sum(len(c) for c in chains),'post_nodes_cpu':sum(len(s.get('post',[])) for s in edit['shots']),
        'gpu_frames':0,'cpu_fx_frames':0,'cpu_reference_seconds':0.,'ipc_and_ci_seconds':0.,'native_render_seconds':0.,
        'worst_mean_code_error':0.,'max_code_error':0,'helper_peak_rss_bytes':0,'actual_coverage':'counters describe processed frames, including still-render traversal'}


class Session:
    def __init__(self,evidence,*,_command=None,timeout=15):
        self.evidence=evidence;self.command=_command;self.timeout=timeout;self.process=None;self.lock=None;self.count=0;self.previous_term=None
    def __enter__(self):
        if threading.current_thread() is threading.main_thread():
            self.previous_term=signal.getsignal(signal.SIGTERM)
            def interrupted(signum,frame):raise SystemExit(128+signum)
            signal.signal(signal.SIGTERM,interrupted)
        try:
            if self.command is None:
                self.lock=native.heavy_job();self.lock.__enter__();exe,provenance=native._build('ci_preview')
                self.command=[str(exe)];self.evidence['provenance']=provenance
            self.process=subprocess.Popen(self.command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=True)
            os.set_blocking(self.process.stdin.fileno(),False);os.set_blocking(self.process.stdout.fileno(),False)
            ready=self._header()
            if ready.get('status')!='ready' or ready.get('backend')!='core-image-metal':raise native.Unavailable('CI preview helper unavailable: '+str(ready))
            self.evidence['device']=ready
            return self
        except BaseException:
            self.__exit__(None,None,None);raise
    def _read(self,n,deadline=None):
        out=bytearray();deadline=time.monotonic()+self.timeout if deadline is None else deadline;fd=self.process.stdout.fileno()
        while len(out)<n:
            left=deadline-time.monotonic()
            if left<=0 or not select.select([fd],[],[],max(0,left))[0]:raise native.Unavailable('CI preview read timed out')
            chunk=os.read(fd,min(n-len(out),65536))
            if not chunk:raise native.Unavailable('CI preview child ended/truncated response')
            out.extend(chunk)
        return out
    def _header(self):
        line=bytearray();deadline=time.monotonic()+self.timeout
        while len(line)<=4096:
            if time.monotonic()>deadline:raise native.Unavailable('CI preview header timed out')
            c=self._read(1,deadline)
            if c==b'\n':
                try:row=json.loads(line)
                except (ValueError,UnicodeError) as exc:raise native.Unavailable('CI preview invalid JSON header') from exc
                if not isinstance(row,dict):raise native.Unavailable('CI preview invalid response object')
                return row
            line.extend(c)
        raise native.Unavailable('CI preview header exceeds 4096 bytes')
    def _write(self,payload):
        view=memoryview(payload).cast('B');deadline=time.monotonic()+self.timeout;fd=self.process.stdin.fileno()
        while view:
            left=deadline-time.monotonic()
            if left<=0 or not select.select([],[fd],[],max(0,left))[1]:raise native.Unavailable('CI preview write timed out')
            try:n=os.write(fd,view[:65536])
            except (BrokenPipeError,OSError) as exc:raise native.Unavailable('CI preview input closed') from exc
            view=view[n:]
    def frame(self,x,value):
        if self.process is None or self.process.poll() is not None:raise native.Unavailable('CI preview process not active')
        if x.dtype!=np.float32 or x.ndim!=3 or x.shape[2]!=3 or not np.isfinite(x).all() or np.min(x)<0 or np.max(x)>1:raise ValueError('CI preview needs finite float32 HxWx3 code values in 0..1')
        h,w,_=x.shape
        if not (0<w<=960 and 0<h<=960 and w*h<=540*960) or type(value) not in (float,int) or not math.isfinite(value) or not 0<=value<=4:raise ValueError('CI preview frame/parameter outside profile')
        self.count+=1
        if self.count>300:raise ValueError('CI preview frame cap exceeded')
        rgba=np.empty((h,w,4),dtype='<f4');rgba[...,:3]=x;rgba[...,3]=1
        header={'width':w,'height':h,'bytes':rgba.nbytes,'exposure':value}
        start=time.perf_counter();self._write(json.dumps(header).encode()+b'\n');self._write(rgba)
        response=self._header()
        if response.get('status')!='frame' or response.get('bytes')!=rgba.nbytes or response.get('frame')!=self.count:raise native.Unavailable('CI preview invalid frame receipt: '+str(response))
        raw=self._read(rgba.nbytes);result=np.frombuffer(raw,dtype='<f4').reshape(h,w,4)
        if not np.isfinite(result).all() or np.any(result[...,3]!=1) or np.min(result)<0 or np.max(result)>1:raise native.Unavailable('CI preview invalid pixels/opaque alpha')
        e=self.evidence;e['ipc_and_ci_seconds']+=time.perf_counter()-start
        native_seconds=response.get('render_seconds');rss=response.get('peak_rss_bytes')
        if type(native_seconds) not in (float,int) or not math.isfinite(native_seconds) or native_seconds<0 or type(rss) is not int or rss<0:raise native.Unavailable('CI preview invalid measurement receipt')
        e['native_render_seconds']+=native_seconds;e['helper_peak_rss_bytes']=max(e['helper_peak_rss_bytes'],rss)
        e.setdefault('frame_metrics',[]).append({'frame':self.count,'native_render_seconds':native_seconds,'peak_rss_bytes':rss})
        return result[...,:3].copy()
    def apply(self,effects,x,c,state):
        value=exposure(effects)
        if value is None:
            if effects:self.evidence['cpu_fx_frames']+=1
            return fx.apply(effects,x,c,state)
        start=time.perf_counter();reference=fx.apply(effects,x,c,state);self.evidence['cpu_reference_seconds']+=time.perf_counter()-start
        actual=self.frame(x,value)
        error=np.abs(fx.to_u8(reference).astype(np.int16)-fx.to_u8(actual).astype(np.int16));mean=float(error.mean());peak=int(error.max())
        e=self.evidence;e['worst_mean_code_error']=max(e['worst_mean_code_error'],mean);e['max_code_error']=max(e['max_code_error'],peak)
        if mean>1 or peak>4:raise native.Unavailable('CI preview exceeds D3 parity gate; output refused')
        e['gpu_frames']+=1
        return actual
    def __exit__(self,*args):
        try:
            if self.process is not None:
                p=self.process
                try:
                    try:p.stdin.close()
                    except OSError:pass
                    try:p.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        if p.poll() is None:
                            try:os.killpg(p.pid,signal.SIGKILL)
                            except ProcessLookupError:pass
                        p.wait()
                finally:
                    if p.stdout:p.stdout.close()
                    self.process=None
        finally:
            if self.lock is not None:self.lock.__exit__(None,None,None);self.lock=None
            if self.previous_term is not None:signal.signal(signal.SIGTERM,self.previous_term);self.previous_term=None


def health():return native.health('ci_preview')
