"""H1 candidate windows, measured energy and explicit unreviewed label truth."""
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import wave
import numpy as np
from . import fsutil,native

SR=48000
SCHEMA='studio.sound-events/1'


def _number(value,lo,hi):
    if type(value) not in (float,int) or not math.isfinite(value) or not lo<=value<=hi:raise ValueError('Value outside [%s,%s]'%(lo,hi))
    return value


def _time(value):
    if type(value.get('value')) is not int or type(value.get('timescale')) is not int or value['timescale']<=0:raise ValueError('Invalid native rational timestamp')
    return value['value']/value['timescale']


def union(spans):
    result=[]
    for a,b in sorted(spans):
        if b<=a:continue
        if result and a<=result[-1][1]:result[-1][1]=max(b,result[-1][1])
        else:result.append([a,b])
    return result


def intersection(a,b):return union([[max(x,u),min(y,v)] for x,y in a for u,v in b if min(y,v)>max(x,u)])
def length(spans):return sum(b-a for a,b in union(spans))


def energy(path,start):
    spans=[];cursor=0;total=0
    with wave.open(str(path),'rb') as file:
        if (file.getnchannels(),file.getsampwidth(),file.getframerate())!=(1,2,SR):raise ValueError('Expected canonical 48k mono PCM16')
        while True:
            raw=file.readframes(480) # 10 ms; one bounded array
            if not raw:break
            x=np.frombuffer(raw,np.int16).astype(np.float64)/32768;end=cursor+len(x)
            if np.sqrt(np.mean(x*x))<10**(-50/20):spans.append([start+cursor/SR,start+end/SR])
            cursor=end;total+=len(x)
    return {'method':'10ms RMS below -50 dBFS; measured energy, not semantic silence','silent_ranges':union(spans),'frames':total,'step_frames':480}


def analyze(path,start=0,duration=30):
    _number(start,0,86400);_number(duration,.01,300)
    source=Path(path).expanduser().resolve()
    if not source.is_file():raise ValueError('Source must exist')
    source_hash=fsutil.sha256_file(source)
    raw,_=native.execute(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(source)],15)
    probe=json.loads(raw);audio=next((s for s in probe['streams'] if s.get('codec_type')=='audio'),None)
    if audio is None:raise ValueError('Source has no audio')
    origin=audio.get('start_time');origin=float(origin) if origin not in (None,'N/A') else (0. if probe.get('format',{}).get('format_name')=='wav' else None)
    if origin is not None and not math.isfinite(origin):origin=None
    try:
        with tempfile.TemporaryDirectory(prefix='studio-sound-events-') as tmp:
            out=Path(tmp)/'audio.wav'
            available=os.statvfs(tmp);free=available.f_bavail*(available.f_frsize or available.f_bsize)
            if free<duration*SR*2+50_000_000:raise ValueError('Insufficient scratch space for bounded PCM analysis')
            native.execute(['ffmpeg','-v','error','-nostdin','-y','-i',str(source),'-map','0:a:0','-vn','-sn','-af',
                'asetpts=PTS-STARTPTS,atrim=start=%s:duration=%s,asetpts=PTS-STARTPTS'%(start,duration),'-ac','1','-ar',str(SR),'-c:a','pcm_s16le',str(out)],45)
            measured=energy(out,start);seconds=measured['frames']/SR
            if seconds<=0:raise ValueError('Requested span contains no decoded audio')
            result,provenance=native.call('sound_events',[out],45)
    except native.Unavailable as exc:
        native.save_health('sound_events','unavailable',str(exc));raise
    if fsutil.sha256_file(source)!=source_hash:raise ValueError('Source changed during analysis; discard the observation')
    metadata={k:v for k,v in result['metadata'].items() if k!='labels'};window=_number(metadata['window_s'],.01,60);overlap=_number(metadata['overlap'],0,.99)
    labels=metadata['curated_labels'];end=start+seconds;windows=[];coverage=[]
    for row in result['windows']:
        offset=row.get('input_start_frame',0)
        if type(offset) is not int or not 0<=offset<=measured['frames']:raise ValueError('Invalid native input offset')
        a=_time(row['start'])+offset/SR;n=_time(row['duration']);_number(a,0,seconds+window);_number(n,.00001,window+.001)
        b=min(end,start+a+n);a=max(start,start+a)
        if a>=b:continue
        for score in row['scores']+row['top']:_number(score['score'],0,1)
        if any(s['label'] not in labels for s in row['scores']):raise ValueError('Unknown curated model label')
        candidates=[s for s in row['scores'] if s['score']>=.5]
        windows.append({'start_s':a,'end_s':b,'native_range':{'start':row['start'],'duration':row['duration'],'input_start_frame':offset},
                        'alignment':row.get('alignment','grid'),'overlapping':row.get('overlapping',False),
                        'scores':row['scores'],'top':row['top'],'candidates':candidates,'unknown':not bool(candidates)})
        coverage.append([a,b])
    covered=union(coverage);cursor=start;uncovered=[]
    for a,b in covered:
        if a>cursor:uncovered.append([cursor,a])
        cursor=max(cursor,b)
    if cursor<end:uncovered.append([cursor,end])
    report={'schema':SCHEMA,'status':'ok' if not uncovered else 'partial','source':{'path':str(source),'sha256':source_hash,'audio_start_s':origin},
            'processing':{'sample_rate':SR,'channels':1,'encoding':'pcm_s16le','downmix':'FFmpeg default mono; no loudness normalization'},
            'time_base':'decoded_audio_local','span':[start,end],'requested_duration_s':duration,'sample_rate':SR,
            'window_s':window,'hop_s':window*(1-overlap),'threshold':.5,'curated_labels':labels,'windows':windows,
            'uncovered_ranges':uncovered,'energy':measured,'native':metadata,'provenance':provenance,
            'label_validation':{'status':'pending-person-labels','precision':None,'recall':None},
            'unverified':['Only the recorded span is analyzed; status describes window coverage there, not whole-file coverage.',
                          'Scores are native model scores, not calibrated event probabilities; windows are candidate moments, not cut points.',
                          'Real-excerpt label precision/recall needs person annotations. No semantic labels were supplied by this tool.',
                          'Underlying model asset revision is not exposed; cache hits or OS identity do not prove deterministic regeneration.',
                          'Native helper peak RSS excludes Python/FFmpeg/system allocations; this is not whole-machine memory certification.',
                          'Uncovered spans have no classification; audio-local times map to source PTS only when audio_start_s is known.']}
    native.save_health('sound_events','healthy-inference' if windows else 'no-windows',{'windows':len(windows),'peak_rss_bytes':metadata.get('peak_rss_bytes'),'os_build':metadata.get('os_build')})
    return report


def summary(report,path):
    counts={label:0 for label in report['curated_labels']}
    for window in report['windows']:
        for item in window['candidates']:counts[item['label']]+=1
    return {'schema':'studio.sound-events.summary/1','status':report['status'],'span':report['span'],
            'windows':len(report['windows']),'candidate_windows':{k:v for k,v in counts.items() if v},
            'uncovered_ranges':report['uncovered_ranges'],'path':str(Path(path).resolve()),'provenance':report['provenance']}


def template(report):
    return {'schema':'studio.sound-labels/1','source_sha256':report['source']['sha256'],'time_base':report['time_base'],
            'status':'pending','actor':None,'reviewer':None,'reviewed_labels':[],'reviewed_spans':[], 'events':[],
            'instructions':'Person: listen to this exact source, mark reviewed spans/labels and event intervals, set actor:person and status:complete. Empty unreviewed regions are not negative truth.'}


def score(report,annotations):
    if report.get('schema')!=SCHEMA or annotations.get('schema')!='studio.sound-labels/1':raise ValueError('Unknown report/label schema')
    if annotations.get('source_sha256')!=report['source']['sha256'] or annotations.get('time_base')!=report['time_base']:raise ValueError('Label source/time base differs')
    if annotations.get('status')=='pending':return {'schema':'studio.sound-events.score/1','status':'pending-person-labels','metrics':None}
    if annotations.get('status')!='complete' or annotations.get('actor') not in ('person','fixture') or not annotations.get('reviewer'):raise ValueError('Completed labels need explicit actor/reviewer provenance')
    labels=annotations.get('reviewed_labels',[])
    if not isinstance(labels,list) or not labels or len(set(labels))!=len(labels) or set(labels)-set(report['curated_labels']):raise ValueError('Select unique supported labels actually reviewed')
    _number(report.get('threshold'),0,1)
    lo,hi=report['span']
    def valid(spans):
        for a,b in spans:_number(a,lo,hi);_number(b,lo,hi);_number(b-a,.000001,hi-lo)
        return union(spans)
    reviewed=valid(annotations.get('reviewed_spans',[]))
    if not reviewed:raise ValueError('No reviewed coverage; unlabelled audio is not negative truth')
    for w in report['windows']:
        valid([[w['start_s'],w['end_s']]])
        for item in w['scores']:
            if item['label'] not in report['curated_labels']:raise ValueError('Unknown report label')
            _number(item['score'],0,1)
    truth={label:[] for label in labels}
    for event in annotations.get('events',[]):
        if event.get('label') not in labels:raise ValueError('Event label was not declared reviewed')
        truth[event['label']]+=valid([[event['start_s'],event['end_s']]])
    metrics={}
    for label in labels:
        predicted=valid([[w['start_s'],w['end_s']] for w in report['windows'] if any(s['label']==label and s['score']>=report['threshold'] for s in w['scores'])])
        p=intersection(predicted,reviewed);t=intersection(truth[label],reviewed);tp=length(intersection(p,t));fp=max(0,length(p)-tp);fn=max(0,length(t)-tp)
        metrics[label]={'tp_seconds':tp,'fp_seconds':fp,'fn_seconds':fn,'temporal_precision':tp/(tp+fp) if tp+fp else None,'temporal_recall':tp/(tp+fn) if tp+fn else None}
    return {'schema':'studio.sound-events.score/1','status':'scored','evidence':annotations['actor'],'reviewer':annotations['reviewer'],
            'method':'time-weighted union/intersection within reviewed spans; overlaps counted once; no onset accuracy claim',
            'threshold':report['threshold'],'reviewed_seconds':length(reviewed),'metrics':metrics,'unscored_labels':sorted(set(report['curated_labels'])-set(labels))}


def health_probe():
    with tempfile.TemporaryDirectory(prefix='studio-sound-probe-') as tmp:
        file=Path(tmp)/'known.wav';x=np.zeros(SR*6,np.int16);x[SR:SR*2]=np.random.RandomState(7).randint(-8000,8000,SR)
        with wave.open(str(file),'wb') as f:f.setnchannels(1);f.setsampwidth(2);f.setframerate(SR);f.writeframes(x.tobytes())
        report=analyze(file,duration=6)
        starts=[w['start_s'] for w in report['windows']];hop=report['hop_s']
        if not starts or abs(starts[0])>1/SR or any(abs(b-a-hop)>1/SR for a,b in zip(starts,starts[1:])):raise native.Unavailable('Synthetic native window timing invariant failed')
        if report['energy']['silent_ranges']!=[[0.,1.],[2.,6.]]:raise native.Unavailable('Synthetic measured-energy clock failed')
        short=analyze(file,duration=3.685)
        tail=[w for w in short['windows'] if w['alignment']=='span_end']
        if short['uncovered_ranges'] or len(tail)!=1 or abs(tail[0]['start_s']-.685)>1/SR or abs(tail[0]['end_s']-3.685)>1/SR or not tail[0]['overlapping']:raise native.Unavailable('Synthetic end-aligned tail clock failed')
        discovery,_=native.call('sound_events',['--probe'])
        return {'known_labels':discovery['metadata']['labels'],'curated_labels':report['curated_labels'],'tail_probe':{'span':short['span'],'windows':[[w['start_s'],w['end_s']] for w in short['windows']]},'status':'healthy-inference','native_windows':len(starts),'window_s':report['window_s'],'hop_s':hop,'native_starts':starts,
                'sample_rate':SR,'silence_ranges':report['energy']['silent_ranges'],'peak_rss_bytes':report['native'].get('peak_rss_bytes'),'provenance':report['provenance'],
                'label_precision_recall':'pending person labels; synthetic probe proves clock/transport only'}
