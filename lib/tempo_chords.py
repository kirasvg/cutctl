"""Positively gated pad and arpeggio progressions on exact cumulative beat/sample boundaries."""
from fractions import Fraction as F
import numpy as np
from . import music,tempo

SR=48000
KEYS=tuple(root+' '+mode for root in music.NAMES for mode in ('major','minor'))
NUMERALS=tuple(music.ROMAN)+tuple(n.upper() for n in music.ROMAN)
CONTRACT={'profile':'mapped-pad-chords-v1',
 'clock':'cumulative exact beat seconds -> nearest ties-even 48 kHz samples; subtract rounded endpoints',
 'voice':'existing supersaw pad, exact sample extent; pitch unchanged; envelope uses full chord duration',
 'phase':'section-local progression; seed + section index + progression index, reset on loop',
 'tails':'full chord synthesised then clipped at half-open section end; final min(2400, section samples // 4) sample linear fade',
 'limits':'8 sections / 8 numerals / 128 chords / 8 s per full chord / 120 s summed synthesis',
 'scope':'canonical major/minor triads; pad or eighth-note bell/pluck; no bass/pump/cues/map operations'}


def require(ok,message):
    if not ok:raise ValueError('tempo_map chords: '+message)


def grid(value,name):
    q=tempo.number(value,name)*4
    require(q.denominator==1 and 0<=q<=4096,name+' must be on quarter grid in 0..1024')
    return q/4


def schedule(document,clock,total_frames):
    audio=document.get('audio',{})
    if 'chords' not in audio:return None
    sections=audio['chords'];require(isinstance(sections,list) and 1<=len(sections)<=8,'1..8 sections required')
    seed=document.get('seed',1);require(type(seed) is int and 0<=seed<=2**31-1,'seed must be uint31')
    samples=round(F(total_frames,document['canvas']['fps'])*SR)
    require(0<samples<=120*SR,'output must be within 120 s')
    events=[];rows=[];work=0;note_count=0;note_work=0
    for si,sec in enumerate(sections):
        fields={'from_beat','to_beat','key','progression','beats_per_chord','instrument'}
        require(isinstance(sec,dict) and fields<=set(sec) and not set(sec)-fields-{'gain_db','pan'},'explicit from_beat/to_beat/key/progression/beats_per_chord/instrument required; optional gain_db/pan only')
        a=grid(sec['from_beat'],'from_beat');b=grid(sec['to_beat'],'to_beat');step=grid(sec['beats_per_chord'],'beats_per_chord')
        require(a<b and F(1,4)<=step<=64,'nonempty section and beats_per_chord .25..64 required')
        key=sec['key'];nums=sec['progression']
        require(isinstance(key,str) and key in KEYS,'use canonical sharp major/minor key')
        require(isinstance(nums,list) and 1<=len(nums)<=8 and all(isinstance(n,str) and n in NUMERALS for n in nums),'1..8 canonical triad numerals required')
        instrument=sec['instrument']
        require(instrument in ('pad','bell','pluck'),'only pad, bell and pluck are enabled')
        if instrument!='pad':
            require((step*2).denominator==1 and F(1,2)<=step<=8,
                    'arpeggios need 0.5..8 beats_per_chord on the eighth-note grid')
        gain=sec.get('gain_db',-6);pan=sec.get('pan',0)
        require(type(gain) in (int,float) and -96<=gain<=12,'finite gain_db in -96..12 required')
        require(type(pan) in (int,float) and -1<=pan<=1,'finite pan in -1..1 required')
        start=round(clock.seconds_at_beat(a)*SR);end=round(clock.seconds_at_beat(b)*SR)
        require(0<=start<end<=samples,'exact audio section must lie inside output')
        fade=min(2400,(end-start)//4);rows.append({'section':si,'start_sample':start,'end_sample':end,'fade_samples':fade})
        cursor=a;k=0
        while cursor<b:
            require(len(events)<128,'more than 128 chord events')
            stop=cursor+step;t0=clock.seconds_at_beat(cursor);t1=clock.seconds_at_beat(stop)
            at=round(t0*SR);full_end=round(t1*SR);count=full_end-at;used=min(full_end,end)-at
            require(0<count<=8*SR and used>0,'full chord must occupy 1 sample..8 s with nonempty mixed span')
            work+=count;require(work<=120*SR,'summed full chord synthesis exceeds 120 s')
            pi=k%len(nums);num=nums[pi]
            events.append({'section':si,'index':k,'progression_index':pi,'numeral':num,'midi':music.chord(key,num,3),
                'start_beat':str(cursor),'full_end_beat':str(stop),'seconds':str(t0),'full_end_seconds':str(t1),
                'sample':at,'voice_samples':count,'mixed_samples':used,'clipped_samples':count-used,
                'seed':seed+si+pi,'gain_db':gain,'pan':pan})
            if instrument!='pad':
                event=events[-1]
                if instrument=='pluck':event['instrument']='pluck'
                event['midi']=music.chord(key,num,4)
                notes=[]
                for j in range(int(step*2)):
                    beat=cursor+F(j,2)
                    onset=round(clock.seconds_at_beat(beat)*SR)
                    remaining=at+used-onset
                    if remaining<=0:
                        break
                    voice_samples=min(SR,count)
                    mixed=min(remaining,voice_samples)
                    note_count+=1;note_work+=mixed
                    require(note_count<=512 and note_work<=120*SR,'arpeggio note count or synthesis budget exceeded')
                    notes.append({'beat':str(beat),'sample':onset,
                                  'midi':event['midi'][j%3]+(12 if j%6>=3 else 0),
                                  'voice_samples':voice_samples,'mixed_samples':mixed})
                    if instrument=='pluck':notes[-1]['seed']=seed+si+j
                event['arpeggio']=notes
            cursor=stop;k+=1
    profile=('mapped-pluck-chords-v1' if any(e.get('instrument')=='pluck' for e in events) else
             'mapped-bell-chords-v1' if any('arpeggio' in e for e in events) else CONTRACT['profile'])
    return {'profile':profile,'sample_rate':SR,'samples':samples,'sections':rows,'events':events,
            'clock':CONTRACT['clock'],'phase':CONTRACT['phase'],'tail_policy':CONTRACT['tails']}


def mix(document,bus):
    plan=schedule(document,tempo.TempoMap(document['tempo_map']),sum(s['frames'] for s in document['shots']))
    if plan is None:return None
    require(bus.shape==(plan['samples'],2) and bus.dtype==np.float32,'expected planned stereo float32 bus')
    for event in plan['events']:
        count=event['voice_samples'];used=event['mixed_samples'];at=event['sample']
        if 'arpeggio' in event:
            voice=np.zeros(used,np.float32)
            for note in event['arpeggio']:
                start=note['sample']-at
                n=note['mixed_samples']
                if event.get('instrument')=='pluck':
                    samples=music.pluck(note['midi'],seed=note['seed'],sample_count=n)
                else:
                    samples=music.bell(note['midi'],sample_count=n)
                voice[start:start+n]+=samples*.5
        else:
            voice=music.pad(event['midi'],count/float(SR),event['seed'],sample_count=count)[:used].copy()
        sec=plan['sections'][event['section']];fade=sec['fade_samples'];a=max(at,sec['end_sample']-fade)
        if fade and a<at+used:
            # Apply the same full-section linspace, indexed at the actual chord span.
            ramp=np.linspace(1,0,fade);fade_start=sec['end_sample']-fade
            voice[a-at:]*=ramp[a-fade_start:at+used-fade_start]
        gain=10**(event['gain_db']/20.);pan=event['pan']
        bus[at:at+used,0]+=voice*gain*min(1.,1-pan)
        bus[at:at+used,1]+=voice*gain*min(1.,1+pan)
    return plan


def chords_schema():
    return {'type':'array','minItems':1,'maxItems':8,'items':{'type':'object','additionalProperties':False,
      'required':['from_beat','to_beat','key','progression','beats_per_chord','instrument'],
      'properties':{'from_beat':{'type':'number','minimum':0,'maximum':1024,'multipleOf':.25},
        'to_beat':{'type':'number','exclusiveMinimum':0,'maximum':1024,'multipleOf':.25},
        'beats_per_chord':{'type':'number','minimum':.25,'maximum':64,'multipleOf':.25},
        'key':{'enum':list(KEYS)},'progression':{'type':'array','minItems':1,'maxItems':8,'items':{'enum':list(NUMERALS)}},
        'instrument':{'enum':['pad','bell','pluck']},'gain_db':{'type':'number','minimum':-96,'maximum':12},'pan':{'type':'number','minimum':-1,'maximum':1}}}}


def health():
    doc={'canvas':{'fps':25},'audio':{'chords':[{'from_beat':0,'to_beat':4,'key':'C major','progression':['I','IV'],'beats_per_chord':1,'instrument':'pad'}]}}
    p=schedule(doc,tempo.TempoMap([{'beat':0,'bpm':120},{'beat':2,'bpm':60}]),75)
    spans=[e['voice_samples'] for e in p['events']]
    return {'status':'fixture-event-pass' if spans==[24000,24000,48000,48000] else 'fixture-event-fail','sample_spans':spans,'scope':'schedule only; not PCM/AAC or human mix acceptance'}
