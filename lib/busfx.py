"""K4a opt-in post-duck/pre-master bus DSP; persistent FFmpeg state, bounded I/O."""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import time
import numpy as np
from . import fsutil,native,runtime

SR=48000
BUSES=('score','sfx','location')
# default, inclusive minimum, inclusive maximum; shared with schema/catalog.
SPECS={
 'eq':{'frequency_hz':(1000,20,20000),'q':(1,.1,20),'gain_db':(0,-24,24)},
 'compressor':{'threshold_db':(-18,-60,0),'ratio':(4,1,20),'knee_db':(0,0,18),
               'attack_ms':(10,.01,2000),'release_ms':(100,.01,9000),'makeup_db':(0,0,24)},
 'gate':{'threshold_db':(-42,-80,0),'range_db':(-24,-80,0),'ratio':(4,1,20),'knee_db':(6,0,18),'attack_ms':(10,.01,2000),'release_ms':(100,.01,9000)},
 'deesser':{'intensity':(.35,0,1),'max_deessing':(.5,0,1),'frequency_content':(.5,0,1)},
 'denoise':{'reduction_db':(9,1,15),'noise_floor_db':(-42,-70,-25),'smoothing_bins':(4,0,12)},
 'limiter':{'ceiling_db':(-3,-24,0),'lookahead_ms':(5,.1,80),'release_ms':(50,1,8000)}
}


def normalize(config,seconds=None):
    if not isinstance(config,dict) or set(config)-set(BUSES):raise ValueError('bus_fx must map score/sfx/location to ordered chains')
    result={}
    for bus,chain in config.items():
        if not isinstance(chain,list) or len(chain)>8:raise ValueError('Each bus_fx chain must contain at most 8 effects')
        result[bus]=[]
        for effect in chain:
            if not isinstance(effect,dict) or type(effect.get('type')) is not str or effect.get('type') not in SPECS:raise ValueError('Bus effect type must be '+', '.join(SPECS))
            kind=effect['type'];params=SPECS[kind]
            if set(effect)-set(params)-{'type'}:raise ValueError('Unknown '+kind+' bus parameters')
            normalized={'type':kind}
            for name,(default,lo,hi) in params.items():
                value=effect.get(name,default)
                if type(value) not in (int,float) or not math.isfinite(value) or not lo<=value<=hi:raise ValueError('%s.%s must be a static finite number in [%s,%s]'%(kind,name,lo,hi))
                if name=='smoothing_bins' and type(value) is not int:raise ValueError('denoise.smoothing_bins must be an integer')
                normalized[name]=value
            result[bus].append(normalized)
        if sum(effect['type']=='denoise' for effect in result[bus])>1:
            raise ValueError('At most one FFT denoiser per bus')
    if any(result.values()) and seconds is not None and (not math.isfinite(seconds) or not 0<seconds<=300):
        raise ValueError('Bus DSP profile requires 0 < edit audio <=300 seconds; no truncation/fallback')
    return result


def schema():
    variants=[]
    for kind,params in SPECS.items():
        variants.append({'type':'object','required':['type'],'additionalProperties':False,
            'properties':dict({'type':{'const':kind}},**{k:{'type':'integer' if k=='smoothing_bins' else 'number','default':d,'minimum':lo,'maximum':hi} for k,(d,lo,hi) in params.items()})})
    return {'type':'object','additionalProperties':False,
            'description':'Static post-duck/pre-master bus DSP; limiter ceiling is sample-peak dBFS, not final dBTP',
            'properties':{b:{'type':'array','maxItems':8,'items':{'oneOf':variants}} for b in BUSES}}


FFT_DELAY=1200


def denoise_filter(effect):
    return 'afftdn=nr=%s:nf=%s:gs=%s:nt=white:tn=0:tr=0:nl=average:om=output'%(
        effect['reduction_db'],effect['noise_floor_db'],effect['smoothing_bins'])


def filters(chain):
    result=[]
    for p in chain:
        kind=p['type']
        if kind=='eq':
            result.append('equalizer=frequency=%s:width_type=q:width=%s:gain=%s:mix=1:channels=all:normalize=0:transform=tdii:precision=f64:blocksize=0'%(p['frequency_hz'],p['q'],p['gain_db']))
        elif kind=='compressor':
            result.append('acompressor=level_in=1:mode=downward:threshold=%.17g:ratio=%s:attack=%s:release=%s:makeup=%.17g:knee=%.17g:link=maximum:detection=peak:level_sc=1:mix=1'%
                (10**(p['threshold_db']/20),p['ratio'],p['attack_ms'],p['release_ms'],10**(p['makeup_db']/20),10**(p['knee_db']/20)))
        elif kind=='gate':
            result.append('agate=level_in=1:mode=downward:range=%.17g:threshold=%.17g:ratio=%s:attack=%s:release=%s:makeup=1:knee=%.17g:detection=peak:link=maximum:level_sc=1'%
                (10**(p['range_db']/20),10**(p['threshold_db']/20),p['ratio'],p['attack_ms'],p['release_ms'],10**(p['knee_db']/20)))
        elif kind=='deesser':
            result.append('deesser=i=%s:m=%s:f=%s:s=o'%(p['intensity'],p['max_deessing'],p['frequency_content']))
        elif kind=='denoise':
            result.append('apad=pad_len=%d,%s,atrim=start_sample=%d,asetpts=PTS-STARTPTS'%(
                FFT_DELAY,denoise_filter(p),FFT_DELAY))
        else:
            result.append('alimiter=level_in=1:level_out=1:limit=%.17g:attack=%s:release=%s:asc=0:asc_level=0.5:level=0:latency=1'%
                (10**(p['ceiling_db']/20),p['lookahead_ms'],p['release_ms']))
    return ','.join(result)


def verify_fft_delay(root, effect):
    """Refuse a backend whose FFT onsets differ from the compensated profile."""
    probe=root/'fft-probe.f32'
    impulse=np.zeros((9600,2),dtype='<f4');impulse[3600]=.5
    probe.write_bytes(impulse.tobytes())
    data,_=native.execute(['ffmpeg','-v','error','-nostdin','-f','f32le','-ar',str(SR),'-ac','2',
                           '-i',str(probe),'-filter_threads','1','-af',denoise_filter(effect),
                           '-f','f32le','-'],10)
    peak=np.frombuffer(data,'<f4').reshape(-1,2)
    if peak.shape!=impulse.shape or not np.isfinite(peak).all() or not np.all(
        np.argmax(np.abs(peak),axis=0)==3600+FFT_DELAY
    ) or np.max(np.abs(peak))<.05:
        raise ValueError('FFmpeg FFT timing probe differs from the 1200-sample profile')


class ProcessedBuses(dict):
    """Metadata is an attribute, never another item mixed into the audio."""
    def window(self,start,end):
        result=ProcessedBuses({k:bus[start:end] for k,bus in self.items()})
        result.dsp_report=dict(self.dsp_report,rendered_sample_range=[start,end],rendered_frames=end-start,
            hash_scope='whole-edit pre-master float32 PCM; render window is listed separately')
        return result


def health():
    try:
        path=runtime.cache_dir()/'bus-dsp-health.json'
        if path.stat().st_size>65536:return {'status':'not-probed'}
        row=json.loads(path.read_text());exe=Path(shutil.which('ffmpeg') or '/missing');stat=exe.stat()
        if row['code']!=fsutil.sha256_file(Path(__file__)) or row['ffmpeg_stat']!=[str(exe),stat.st_size,stat.st_mtime_ns]:return {'status':'stale-probe'}
        return row
    except (OSError,ValueError,KeyError,TypeError):return {'status':'not-probed'}


def apply(buses,config,sr=SR,block_frames=SR*5):
    if config is None:return buses
    chains=normalize(config)
    if not any(chains.values()):return buses # identical legacy objects, no I/O or metadata
    if sr!=SR or type(block_frames) is not int or not 1<=block_frames<=SR*5:raise ValueError('Bus DSP requires 48k stereo and 1..240000-frame I/O blocks')
    if set(buses)!=set(BUSES):raise ValueError('Expected exactly the three stable buses')
    n=len(buses['score']);normalize(config,n/sr)
    for bus in buses.values():
        if not isinstance(bus,np.ndarray) or bus.dtype!=np.float32 or bus.shape!=(n,2):raise ValueError('Bus DSP requires equal-length float32 stereo arrays')
    version,_=native.execute(['ffmpeg','-version'],10)
    report={'schema':'studio.bus-dsp/1','stage':'post-source-duck / pre-master','sample_rate':sr,'channels':2,'frames':n,
            'io_block_frames':block_frames,'limits':{'max_seconds':300,'max_chain_length':8,'process_deadline_s':120,'scratch_required_bytes':n*2*4*2+50_000_000},'ffmpeg':version.decode(errors='replace').splitlines()[0],'implementation_sha256':fsutil.sha256_file(Path(__file__)),
            'state':'zero initial filter state once per bus; persistent across all I/O blocks; no bus-to-bus state sharing',
            'latency':'EQ causal phase response; compressor/gate no lookahead; limiter latency compensation enabled; exact output sample count checked',
            'tail':'no edit extension; EQ ring-down beyond the existing end is truncated',
            'buses':{},'unverified':['Bus limiter is sample-peak, not a final true-peak ceiling. Existing mastering can change gain and peak.',
              'Global bus/master changes can affect protected ranges; verify the new render and person feedback.',
              'Naturalness, timbre, pumping and human listening are unverified.',
              'Existing engine-owned whole-edit bus arrays remain; only additional DSP I/O/state is bounded. Whole-device pressure is not certified.']}
    with native.heavy_job(),tempfile.TemporaryDirectory(prefix='studio-bus-dsp-') as tmp:
        root=Path(tmp);space=os.statvfs(root)
        if space.f_bavail*(space.f_frsize or space.f_bsize)<n*2*4*2+50_000_000:raise ValueError('Insufficient scratch space for two bounded bus PCM files plus 50 MB')
        for name,chain in chains.items():
            if not chain:continue
            for effect in chain:
                if effect['type']=='denoise':verify_fft_delay(root,effect)
            bus=buses[name];input_file=root/'input.f32';output_file=root/'output.f32';before=hashlib.sha256()
            with input_file.open('wb') as f:
                for at in range(0,n,block_frames):
                    block=bus[at:at+block_frames]
                    if not np.isfinite(block).all():raise ValueError('Nonfinite input bus samples')
                    raw=block.astype('<f4',copy=False).tobytes();before.update(raw);f.write(raw)
            graph=filters(chain)
            _,seconds=native.execute(['ffmpeg','-v','error','-nostdin','-y','-threads','1','-f','f32le','-ar',str(sr),'-ac','2','-i',str(input_file),
                '-filter_threads','1','-af',graph,'-ar',str(sr),'-ac','2','-c:a','pcm_f32le','-f','f32le',str(output_file)],120)
            if output_file.stat().st_size!=n*2*4:raise ValueError('Bus DSP changed sample count; refuse unaligned audio')
            after=hashlib.sha256();peak=0.
            with output_file.open('rb') as f:
                while True:
                    raw=f.read(block_frames*2*4)
                    if not raw:break
                    block=np.frombuffer(raw,'<f4')
                    if not np.isfinite(block).all():raise ValueError('Nonfinite processed bus samples')
                    after.update(raw);peak=max(peak,float(np.max(np.abs(block))))
            # Validate the complete temporary output before replacing any samples.
            with output_file.open('rb') as f:
                for at in range(0,n,block_frames):
                    count=min(block_frames,n-at);raw=f.read(count*2*4)
                    if len(raw)!=count*2*4:raise ValueError('Bus PCM changed before publication')
                    bus[at:at+count]=np.frombuffer(raw,'<f4').reshape(count,2)
            report['buses'][name]={'effects':chain,'filter':graph,'seconds':seconds,'input_sha256':'sha256:'+before.hexdigest(),
                'output_sha256':'sha256:'+after.hexdigest(),'sample_peak':peak}
            if any(effect['type']=='denoise' for effect in chain):
                report['buses'][name]['fft_compensated_samples']=FFT_DELAY
            input_file.unlink();output_file.unlink()
    try:
        exe=Path(shutil.which('ffmpeg'));stat=exe.stat();cache=runtime.cache_dir();cache.mkdir(parents=True,exist_ok=True)
        fsutil.atomic_write(cache/'bus-dsp-health.json',(json.dumps({'status':'healthy-processing','code':fsutil.sha256_file(Path(__file__)),
            'ffmpeg_stat':[str(exe),stat.st_size,stat.st_mtime_ns],'measured_at':time.time(),
            'filter_types':sorted({e['type'] for chain in chains.values() for e in chain})})+'\n').encode())
    except OSError as exc:report['unverified'].append('Optional DSP health cache write failed: '+str(exc))
    result=ProcessedBuses(buses);result.dsp_report=report
    return result
