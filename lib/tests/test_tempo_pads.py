"""Mapped pad score: independent rational grid and PCM/voice oracle."""
import copy,json,os,subprocess,unittest,wave
from fractions import Fraction as F
from pathlib import Path
import numpy as np
from .. import doctor, music, runtime, schema, scratch, sound, spec, tempo, tempo_chords


def seconds(b):return b/2 if b<2 else b-1


def pad_oracle(notes,count,seed):
    t=np.arange(count)/48000.;r=np.random.RandomState(seed);out=np.zeros(count,np.float32)
    for note in notes:
        for detune in (-.12,-.05,0,.05,.12):
            f=440.*2**((note-69)/12.)*2**(detune/12.)
            out+=(2*((t*f+r.uniform(0,1))%1)-1).astype(np.float32)
    freqs=np.fft.rfftfreq(count,1./48000)
    out=np.fft.irfft(np.fft.rfft(out)/np.sqrt(1+(freqs/1800)**4),count).astype(np.float32)/(5*len(notes))
    env=np.minimum(1,t/.25)*np.minimum(1,(count/48000.-t)/.35)
    return (out*np.clip(env,0,1)*.9).astype(np.float32)


class ChordTests(scratch.TestCase):
    measurements={}
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-k5b2b2b1-');self.root=Path(self.tmp.name).resolve();self.path=self.root/'edit.json'
    def tearDown(self):self.tmp.cleanup()
    def document(self):
        return {'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','seed':7,
          'tempo_map':[{'beat':0,'bpm':120},{'beat':2,'bpm':60}],
          'shots':[{'name':'pads','frames':100,'background':{'color':'#204060'}}],
          'audio':{'target_lufs':-20,'chords':[{'from_beat':0,'to_beat':5,'key':'C major','progression':['I','IV'],'beats_per_chord':1,'instrument':'pad','gain_db':-6,'pan':.25}]}}
    def cli(self,*args):
        r=subprocess.run(runtime.command()+list(args),capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')))
        self.assertEqual(r.returncode,0,r.stdout+r.stderr);return r

    def test_bell_arpeggio_across_offbeat_tempo_change(self):
        doc=self.document()
        doc['tempo_map'][1]['beat']=1.25
        doc['audio']['chords'][0].update(instrument='bell',beats_per_chord=3,to_beat=2.75,gain_db=0,pan=0)
        self.path.write_text(json.dumps(doc))
        checked=json.loads(self.cli('check',str(self.path),'--json').stdout)
        plan=checked['tempo_timing']['chords']
        self.assertEqual(plan['profile'],'mapped-bell-chords-v1')
        starts=[0,12000,24000,42000,66000,90000]
        notes=[60,64,67,72,76,79]
        self.assertEqual([(n['sample'],n['midi']) for n in plan['events'][0]['arpeggio']],list(zip(starts,notes)))
        oracle=np.zeros(192000,np.float32)
        for a,note in zip(starts,notes):
            span=min(48000,102000-a)
            t=np.arange(span)/48000
            f=440*2**((note-69)/12)
            phase=2*np.pi*f*t
            voice=.6*np.sin(phase+4*np.exp(-3*t)*np.sin(phase*3.5))*np.exp(-2.5*t)
            oracle[a:a+span]+=.5*voice.astype(np.float32)
        oracle[99600:102000]*=np.linspace(1,0,2400)
        edit=spec.load(str(self.path));pcm=sound.build(edit,edit['shots'])['score']
        error=float(np.max(np.abs(pcm-oracle[:,None])))
        self.assertLess(error,2e-6)
        self.measurements.update(bell_onsets=starts,bell_pcm_max_error=error)

    def test_pluck_arpeggio_crosses_tempo_change_and_clips_tail(self):
        doc=self.document()
        doc['tempo_map'][1]['beat']=1.25
        doc['audio']['chords'][0].update(instrument='pluck',beats_per_chord=2,to_beat=1.75,gain_db=0,pan=0)
        self.path.write_text(json.dumps(doc))
        plan=json.loads(self.cli('check',str(self.path),'--json').stdout)['tempo_timing']['chords']
        self.assertEqual(plan['profile'],'mapped-pluck-chords-v1')
        onsets=[0,12000,24000,42000];notes=[60,64,67,72]
        self.assertEqual([(r['sample'],r['midi'],r['seed']) for r in plan['events'][0]['arpeggio']],
                         list(zip(onsets,notes,[7,8,9,10])))
        oracle=np.zeros(192000,np.float32)
        for seed,(at,note) in enumerate(zip(onsets,notes),7):
            span=54000-at if at else 48000
            period=int(48000/(440*2**((note-69)/12)))
            delay=np.random.RandomState(seed+note).uniform(-1,1,period).astype(np.float32)
            wave=np.empty(span,np.float32)
            for i in range(span):
                j=i%period
                wave[i]=delay[j]
                delay[j]=.498*(delay[j]+delay[(j+1)%period])
            oracle[at:at+span]+=.4*wave
        oracle[51600:54000]*=np.linspace(1,0,2400)
        edit=spec.load(str(self.path));pcm=sound.build(edit,edit['shots'])['score']
        error=float(np.max(np.abs(pcm-oracle[:,None])))
        self.assertLess(error,3e-6)
        self.assertFalse(np.any(pcm[54000:]))
        self.measurements.update(pluck_onsets=onsets,pluck_pcm_max_error=error)

    def test_independent_synth_spans_overlap_loop_clipping_and_legacy(self):
        d=self.document();d['audio']['chords'][0].update(from_beat=.25,to_beat=4.5,beats_per_chord=1.5)
        d['audio']['chords'].append(dict(d['audio']['chords'][0],from_beat=1.25,to_beat=3.5,gain_db=-12,pan=-.5))
        e=spec.load(str(self.path),document=d);self.assertFalse(spec.check(e)[0]);plan=e['_tempo']['chords']
        oracle=np.zeros((192000,2),np.float32);expected=[]
        for si,section in enumerate(d['audio']['chords']):
            a=F(str(section['from_beat']));b=F(str(section['to_beat']));step=F(3,2);end=round(seconds(b)*48000);begin=round(seconds(a)*48000);fade=min(2400,(end-begin)//4);k=0
            while a<b:
                at=round(seconds(a)*48000);count=round(seconds(a+step)*48000)-at;used=min(count,end-at);pi=k%2
                notes=[48,52,55] if pi==0 else [53,57,60]
                voice=pad_oracle(notes,count,7+si+pi)[:used].copy();fade_start=end-fade;x=max(at,fade_start)
                if x<at+used:voice[x-at:]*=np.linspace(1,0,fade)[x-fade_start:at+used-fade_start]
                gain=10**(section['gain_db']/20);pan=section['pan']
                oracle[at:at+used,0]+=voice*gain*min(1.,1-pan);oracle[at:at+used,1]+=voice*gain*min(1.,1+pan)
                expected.append((at,count,used,7+si+pi,notes));a+=step;k+=1
        self.assertEqual([(r['sample'],r['voice_samples'],r['mixed_samples'],r['seed'],r['midi']) for r in plan['events']],expected)
        actual=sound.build(e,e['shots'])['score'];self.assertEqual(actual.tobytes(),oracle.tobytes())
        self.assertTrue(any(r['clipped_samples'] for r in plan['events']));self.assertTrue(any('chord tail' in w for w in spec.check(e)[1]))
        # Mapped drums and pad harmony share the score bus without losing either.
        combined=copy.deepcopy(d);combined['audio']['drums']=[{'from_beat':0,'to_beat':4,'pattern':'four'}]
        drums=copy.deepcopy(combined);drums['audio'].pop('chords')
        ce=spec.load(str(self.path),document=combined);de=spec.load(str(self.path),document=drums)
        expected=oracle+sound.build(de,de['shots'])['score']
        self.assertEqual(sound.build(ce,ce['shots'])['score'].tobytes(),expected.tobytes())
        # Whole loops at exact sample periods retain legacy raw score bytes.
        d=self.document();d['tempo_map']=[{'beat':0,'bpm':120}];d['audio']['chords'][0]['to_beat']=8
        mapped=spec.load(str(self.path),document=d);old=copy.deepcopy(d);old.pop('tempo_map');old['bpm']=120
        legacy=spec.load(str(self.path),document=old)
        self.assertEqual(sound.build(mapped,mapped['shots'])['score'].tobytes(),sound.build(legacy,legacy['shots'])['score'].tobytes())
        self.measurements.update(independent_synth_byte_exact=True,overlap_events=len(plan['events']),constant_legacy_byte_exact=True)

    def test_ties_drift_and_voice_count(self):
        d=self.document();d['tempo_map']=[{'beat':0,'bpm':512}];d['audio']['chords'][0].update(to_beat=2,beats_per_chord=.25)
        p=spec.load(str(self.path),document=d)['_tempo']['chords'];bounds=[r['sample'] for r in p['events']]+[p['sections'][0]['end_sample']]
        self.assertEqual(bounds,[round(F(k,4)*F(60,512)*48000) for k in range(9)])
        self.assertEqual(bounds[2],2812);self.assertEqual(bounds[6],8438)
        d=self.document();d['shots'][0]['frames']=2000;d['tempo_map']=[{'beat':0,'bpm':123},{'beat':1.75,'bpm':137.5},{'beat':10,'bpm':97.25}];d['audio']['chords'][0].update(to_beat=64,beats_per_chord=1)
        p=spec.load(str(self.path),document=d)['_tempo']['chords']
        def exact(b):
            return b*F(60,123) if b<F(7,4) else F(7,4)*F(60,123)+(b-F(7,4))*F(24,55) if b<10 else F(7,4)*F(60,123)+F(33,4)*F(24,55)+(b-10)*F(240,389)
        for k,event in enumerate(p['events']):
            self.assertEqual(event['sample'],round(exact(F(k))*48000));self.assertEqual(event['voice_samples'],round(exact(F(k+1))*48000)-round(exact(F(k))*48000))
        # Exact sample count fixes durations whose float multiplication truncates a sample.
        for n in (1406,2813,48001):self.assertEqual(len(music.pad([48,52,55],n/48000.,7,sample_count=n)),n)
        self.measurements.update(half_sample_boundaries=bounds,long_grid_events=len(p['events']))

    def test_real_cli_pcm_aac_manifest_mcp_and_schema(self):
        d=self.document();self.path.write_text(json.dumps(d));e=spec.load(str(self.path));raw=sound.build(e,e['shots'])['score'].mean(1).astype(float)
        checked=json.loads(self.cli('check',str(self.path),'--json').stdout);out=self.root/'pads.mp4';self.cli('render',str(self.path),'--draft','--out',str(out),'--workers','1')
        side=json.loads(Path(str(out)+'.studio.json').read_text());self.assertEqual(side['tempo_timing']['chords'],checked['tempo_timing']['chords'])
        with wave.open(str(self.root/'pads_stems/score.wav'),'rb') as f:
            self.assertEqual((f.getnframes(),f.getframerate()),(192000,48000));pcm=np.frombuffer(f.readframes(f.getnframes()),np.int16).reshape(-1,2).mean(1)/32768.
        r=subprocess.run(['ffmpeg','-v','error','-i',str(out),'-vn','-ac','1','-ar','48000','-f','f32le','-'],capture_output=True,check=True);aac=np.frombuffer(r.stdout,np.float32)
        self.assertGreater(float(np.corrcoef(raw,pcm)[0,1]),.999)
        correlations=[];lags=[]
        for start,count in ((0,24000),(24000,24000),(48000,48000),(96000,48000),(144000,48000)):
            a=start+1000;b=start+count-1000;ref=raw[a:b]
            scores=[(float(np.corrcoef(ref,aac[a+lag:b+lag])[0,1]),lag) for lag in range(-4,5)]
            corr,lag=max(scores);self.assertGreater(corr,.99);self.assertLessEqual(abs(lag),1);correlations.append(corr);lags.append(lag)
        msg={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_check','arguments':{'edit':str(self.path),'json':True}}}
        r=subprocess.run(runtime.command()+['--workspace',str(self.root),'mcp'],input=json.dumps(msg)+'\n',text=True,capture_output=True,check=True);response=json.loads(r.stdout)['result'];self.assertFalse(response['isError']);self.assertEqual(json.loads(response['content'][0]['text'])['tempo_timing']['chords'],checked['tempo_timing']['chords'])
        import jsonschema
        local=schema.build();local.pop('$id',None);jsonschema.Draft7Validator(local).validate(d);self.assertEqual(schema.build(),json.loads((runtime.ROOT/'schemas'/'edit.schema.json').read_text()));self.assertEqual(doctor.availability()['tempo_pad_chords']['health']['status'],'fixture-event-pass')
        self.measurements.update(chord_samples=[0,24000,48000,96000,144000],pcm_samples=192000,aac_sample_lags=lags,min_aac_correlation=min(correlations))

    def test_closed_profile_no_write_resource_and_seed_limits(self):
        cases=[]
        for field,value in (('key','c major'),('key','Db major'),('instrument','sine'),('progression',[]),('progression',['bII']),('progression',['VIII']),('progression',['I']*9),('beats_per_chord',.1),('beats_per_chord',0),('gain_db',True),('pan',float('nan')),('pan',1.1),('from_beat',-.25),('to_beat',6),('pump',True)):
            d=self.document();d['audio']['chords'][0][field]=value;cases.append(d)
        for val in (None,{},[],[{}]):
            d=self.document();d['audio']['chords']=val;cases.append(d)
        d=self.document();d['audio']['chords']*=9;cases.append(d)
        for val in (-1,True,2**31):
            d=self.document();d['seed']=val;cases.append(d)
        d=self.document();d['tempo_map']=[{'beat':0,'bpm':6}];d['shots'][0]['frames']=3000;d['audio']['chords'][0].update(to_beat=1,beats_per_chord=1);cases.append(d)
        d=self.document();d['shots'][0]['frames']=3000;d['audio']['chords']*=8
        for s in d['audio']['chords']:s.update(to_beat=32,beats_per_chord=2)
        cases.append(d)
        d=self.document();d['tempo_map']=[{'beat':0,'bpm':600}];d['audio']['chords'][0].update(to_beat=40,beats_per_chord=.25);cases.append(d)
        for d in cases:
            self.path.write_text(json.dumps(d));before=self.path.read_bytes()
            with self.assertRaises(ValueError):spec.load(str(self.path))
            self.assertEqual(self.path.read_bytes(),before)


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(ChordTests).run(result)
    return check('K5b2b2b1 mapped pad chords: exact spans/ties/loops, independent synth/legacy bytes, PCM/AAC, positive profile/resource gates',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or json.dumps(ChordTests.measurements))
