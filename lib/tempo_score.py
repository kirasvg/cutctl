"""Bounded mapped drum scheduler; exact beat -> sample, existing one-shot voices."""
from fractions import Fraction
import numpy as np
from . import tempo

SR=48000
PATTERNS=('four','drive','half','build')
CONTRACT={'profile':'mapped-drums-v1','clock':'quarter-note beat -> exact cumulative seconds -> nearest half-even 48 kHz sample',
          'range':'half-open quarter-grid sections; global 16-step pattern phase; no per-section reset',
          'voices':'existing seeded kick/snare/hat, fixed one-shot duration; no stretching',
          'tails':'may cross section/tempo boundaries; truncated only at output end and reported/warned',
          'limits':'<=32 sections; <=4096 absolute quarter index/scanned ticks/events; BPM<=600; uint31 seed; mapped timeline <=120 s',
          'scope':'drums only; no bass/pump/chords/source audio/operations'}


def require(ok,message):
    if not ok:raise ValueError('tempo_map drums: '+message)


def schedule(document, clock, total_frames):
    from . import sound
    audio=document.get('audio',{})
    if 'drums' not in audio:return None
    sections=audio['drums']
    require(isinstance(sections,list) and 1<=len(sections)<=32,'1..32 drum sections required')
    seed=document.get('seed',1);require(type(seed) is int and 0<=seed<=2**31-1,'seed must be a uint31 integer')
    require(all(bpm<=600 for bpm in clock._bpms),'BPM above 600 is outside the drum profile')
    fps=document['canvas']['fps'];samples=round(Fraction(total_frames, fps)*SR)
    require(Fraction(total_frames,fps)<=120,'timeline exceeds 120-second bus memory bound')
    events=[];scanned=0
    for si,sec in enumerate(sections):
        require(isinstance(sec,dict) and {'from_beat','to_beat','pattern'}<=set(sec) and
                not set(sec)-{'from_beat','to_beat','pattern','gain_db'},'section needs from_beat/to_beat/pattern and optional gain_db')
        a=tempo.number(sec['from_beat'],'from_beat')*4;b=tempo.number(sec['to_beat'],'to_beat')*4
        require(a.denominator==b.denominator==1 and 0<=a<b<=4096,'section must be a nonempty quarter-grid range within beat 0..1024')
        scanned+=int(b-a);require(scanned<=4096,'more than 4096 scanned quarter ticks')
        require(clock.frame_at_beat(b/4,fps)<=total_frames,'section end exceeds rounded output timeline')
        pattern=sec['pattern'];require(isinstance(pattern,str) and pattern in PATTERNS and pattern in sound.PATTERNS,'unknown or unsupported mapped drum pattern')
        gain=sec.get('gain_db',0);require(type(gain) in (int,float) and -96<=gain<=12,'gain_db must be finite in -96..12')
        old=len(events)
        for k in range(int(a),int(b)):
            beat=Fraction(k,4);seconds=clock.seconds_at_beat(beat);sample=round(seconds*SR)
            for kind,mask,offset,count in zip(('kick','snare','hat'),sound.PATTERNS[pattern],(-3,-7,-13),(15360,9600,2880)):
                if mask[k%16]!='x':continue
                require(0<=sample<samples,'requested drum onset lies outside output; no dropped events')
                pan=(.25 if k%2 else -.25) if kind=='hat' else 0.
                mixed=min(count,samples-sample)
                events.append({'section':si,'quarter_index':k,'beat':str(beat),'seconds':str(seconds),'sample':sample,
                               'kind':kind,'seed':seed+k if kind=='hat' else seed,'gain_db':gain+offset,'pan':pan,
                               'voice_samples':count,'mixed_samples':mixed,'clipped_samples':count-mixed,
                               'nearest_frame':clock.frame_at_beat(beat,fps)})
                require(len(events)<=4096,'more than 4096 drum events')
        require(len(events)>old,'section schedules no drum events')
    return {'profile':CONTRACT['profile'],'sample_rate':SR,'samples':samples,'events':events,
            'audio_clock':CONTRACT['clock'],'tail_policy':CONTRACT['tails'],
            'picture_offset_bound':'half an output frame + half an audio sample; picture and audio quantize their own cumulative time'}


def mix(document,bus):
    from . import sound
    total=sum(s['frames'] for s in document['shots']);plan=schedule(document,tempo.TempoMap(document['tempo_map']),total)
    if plan is None:return None
    require(bus.shape==(plan['samples'],2) and bus.dtype==np.float32,'score bus must match the planned stereo float32 sample extent')
    for event in plan['events']:
        voice=getattr(sound,event['kind'])(event['seed'])
        require(len(voice)==event['voice_samples'],'voice length differs from declared one-shot contract')
        start=event['sample'];n=event['mixed_samples'];g=10**(event['gain_db']/20.)
        bus[start:start+n,0]+=voice[:n]*g*min(1.,1-event['pan'])
        bus[start:start+n,1]+=voice[:n]*g*min(1.,1+event['pan'])
    return plan


def drums_schema():
    return {'type':'array','minItems':1,'maxItems':32,'items':{
        'type':'object','required':['from_beat','to_beat','pattern'],'additionalProperties':False,
        'properties':{'from_beat':{'type':'number','minimum':0,'maximum':1024,'multipleOf':.25},
                      'to_beat':{'type':'number','exclusiveMinimum':0,'maximum':1024,'multipleOf':.25},
                      'pattern':{'enum':list(PATTERNS)},'gain_db':{'type':'number','minimum':-96,'maximum':12}}}}


def health():
    doc={'canvas':{'fps':25},'audio':{'drums':[{'from_beat':0,'to_beat':4,'pattern':'four'}]}}
    clock=tempo.TempoMap([{'beat':0,'bpm':120},{'beat':2,'bpm':60}]);plan=schedule(doc,clock,75)
    kicks=[e['sample'] for e in plan['events'] if e['kind']=='kick']
    return {'status':'fixture-event-pass' if kicks==[0,24000,48000,96000] else 'fixture-event-fail',
            'kick_samples':kicks,'scope':'event schedule only; not stem/AAC timing, mix or musical acceptance'}
