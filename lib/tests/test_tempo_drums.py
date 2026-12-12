"""Mapped drums: independent rational/event oracle, actual voices/stems/AAC."""
import copy
from fractions import Fraction as F
import json
import os
from pathlib import Path
import subprocess
import unittest
import wave
import numpy as np
from .. import doctor, runtime, scratch, schema, sound, spec, tempo, tempo_score

MASKS={'four':('x...x...x...x...','....x.......x...','..x...x...x...x.'),
       'drive':('x...x..xx...x.x.','....x.......x...','x.x.x.x.x.x.x.xx'),
       'half':('x.........x.....','........x.......','x.x.x.x.x.xxx.x.'),
       'build':('x.x.x.x.xxxxxxxx','x.x.x.x.xxxxxxxx','................')}


def seconds(beat):return beat/2 if beat<2 else beat-1


class DrumTests(scratch.TestCase):
    measurements={}
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-k5b2b2a-');self.root=Path(self.tmp.name).resolve();self.path=self.root/'edit.json'
    def tearDown(self):self.tmp.cleanup()
    def document(self,pattern='four'):
        return {'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','seed':7,
                'tempo_map':[{'beat':0,'bpm':120},{'beat':2,'bpm':60}],
                'shots':[{'name':'before','frames':25,'background':{'color':'#204060'}},
                         {'name':'after','frames':50,'background':{'color':'#602040'}}],
                'audio':{'target_lufs':-20,'drums':[{'from_beat':0,'to_beat':4,'pattern':pattern,'gain_db':-3}]}}
    def cli(self,*args):
        r=subprocess.run(runtime.command()+list(args),capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')))
        self.assertEqual(r.returncode,0,r.stdout+r.stderr);return r

    def test_independent_events_real_voice_mix_and_legacy_constant_identity(self):
        for pattern in MASKS:
            d=self.document(pattern);e=spec.load(str(self.path),document=d);self.assertFalse(spec.check(e)[0])
            plan=e['_tempo']['score'];expected=[];oracle=np.zeros((144000,2),np.float32)
            for k in range(16):
                at=round(seconds(F(k,4))*48000)
                for name,mask,offset in zip(('kick','snare','hat'),MASKS[pattern],(-3,-7,-13)):
                    if mask[k%16]!='x':continue
                    expected.append((k,name,at));seed=7+k if name=='hat' else 7
                    voice=getattr(sound,name)(seed);gain=10**((-3+offset)/20)
                    left,right=(1.,.75) if name=='hat' and k%2==0 else (.75,1.) if name=='hat' else (1.,1.)
                    n=min(len(voice),len(oracle)-at)
                    oracle[at:at+n,0]+=voice[:n]*gain*left;oracle[at:at+n,1]+=voice[:n]*gain*right
            self.assertEqual([(r['quarter_index'],r['kind'],r['sample']) for r in plan['events']],expected)
            actual=sound.build(e,e['shots'])['score'];self.assertEqual(actual.tobytes(),oracle.tobytes())
            for event in plan['events']:
                self.assertLessEqual(abs(F(event['sample'],48000)-F(event['nearest_frame'],25)),F(1,50)+F(1,96000))
            # Existing single-BPM branch remains byte-identical for a constant-grid fixture.
            constant=copy.deepcopy(d);constant['tempo_map']=[{'beat':0,'bpm':120}]
            old=copy.deepcopy(d);old.pop('tempo_map');old['bpm']=120
            c=spec.load(str(self.path),document=constant);o=spec.load(str(self.path),document=old)
            self.assertEqual(sound.build(c,c['shots'])['score'].tobytes(),sound.build(o,o['shots'])['score'].tobytes())
        self.measurements.update(real_voice_mix_byte_exact=True,constant_legacy_fixtures=4)

    def test_half_sample_ties_fractional_drift_and_clipped_tail(self):
        d=self.document();d['tempo_map']=[{'beat':0,'bpm':512}]
        e=spec.load(str(self.path),document=d);hats=[r['sample'] for r in e['_tempo']['score']['events'] if r['kind']=='hat']
        self.assertEqual(hats,[2812,8438,14062,19688])
        # Independent piecewise integration over a longer nonintegral grid, no audio allocation.
        d=self.document('build');d['tempo_map']=[{'beat':0,'bpm':123},{'beat':1.75,'bpm':137.5},{'beat':10,'bpm':97.25}]
        d['shots']=[{'frames':3000,'background':{'color':'#204060'}}];d['audio']['drums'][0]['to_beat']=128
        e=spec.load(str(self.path),document=d)
        def exact(b):
            return b*F(60,123) if b<F(7,4) else F(7,4)*F(60,123)+(b-F(7,4))*F(24,55) if b<10 else F(7,4)*F(60,123)+F(33,4)*F(24,55)+(b-10)*F(240,389)
        for r in e['_tempo']['score']['events']:self.assertEqual(r['sample'],round(exact(F(r['quarter_index'],4))*48000))
        long_count=len(e['_tempo']['score']['events'])
        d=self.document();d['shots']=[{'frames':31,'background':{'color':'#204060'}}]
        d['audio']['drums']=[{'from_beat':2,'to_beat':2.25,'pattern':'four'}]
        e=spec.load(str(self.path),document=d);plan=e['_tempo']['score'];self.assertEqual(len(plan['events']),1)
        event=plan['events'][0];self.assertEqual((event['sample'],event['mixed_samples'],event['clipped_samples']),(48000,11520,3840))
        self.assertTrue(any('tail' in r for r in spec.check(e)[1]));self.assertEqual(len(sound.build(e,e['shots'])['score']),59520)
        self.measurements.update(half_sample_hats=hats,long_grid_events=long_count,tail_clipped_samples=3840)

    def test_cli_stems_decoded_aac_and_confined_manifest(self):
        d=self.document();self.path.write_text(json.dumps(d));checked=json.loads(self.cli('check',str(self.path),'--json').stdout)
        kicks=[r['sample'] for r in checked['tempo_timing']['score']['events'] if r['kind']=='kick']
        self.assertEqual(kicks,[0,24000,48000,96000])
        out=self.root/'drums.mp4';self.cli('render',str(self.path),'--draft','--out',str(out),'--workers','1')
        side=json.loads(Path(str(out)+'.studio.json').read_text());self.assertEqual(side['tempo_timing']['score'],checked['tempo_timing']['score'])
        with wave.open(str(self.root/'drums_stems/score.wav'),'rb') as f:
            self.assertEqual(f.getnframes(),144000);self.assertEqual(f.getframerate(),48000)
            pcm=np.frombuffer(f.readframes(f.getnframes()),np.int16).reshape(-1,2).mean(1).astype(float)/32768
        r=subprocess.run(['ffmpeg','-v','error','-i',str(out),'-vn','-ac','1','-ar','48000','-f','f32le','-'],capture_output=True,check=True)
        decoded=np.frombuffer(r.stdout,np.float32);self.assertGreaterEqual(len(decoded),len(pcm))
        # Compare actual PCM/AAC waveform alignment around every beat, not only metadata.
        errors=[];stem_lags=[];aac_lags=[]
        for i,sample in enumerate(kicks):
            a=pcm[sample:sample+9000];b=decoded[sample:sample+9000];corr=float(np.corrcoef(a,b)[0,1]);self.assertGreater(corr,.95)
            errors.append(corr)
            reference=sound.kick(7)[:9000].astype(float)*10**(-6/20)
            if i in (1,3):reference+=sound.snare(7)[:9000]*10**(-10/20)
            for data,found in ((pcm,stem_lags),(decoded,aac_lags)):
                scores=[]
                for lag in range(-16 if sample else 0,17):
                    segment=data[sample+lag:sample+lag+9000]
                    scores.append((float(reference@segment)/(float(np.linalg.norm(reference)*np.linalg.norm(segment))+1e-30),lag))
                found.append(max(scores)[1])
        self.assertEqual(stem_lags,[0]*4);self.assertTrue(all(abs(v)<=2 for v in aac_lags),aac_lags)
        message={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_check','arguments':{'edit':str(self.path),'json':True}}}
        p=subprocess.run(runtime.command()+['--workspace',str(self.root),'mcp'],input=json.dumps(message)+'\n',capture_output=True,text=True)
        response=json.loads(p.stdout)['result'];self.assertFalse(response['isError'],response)
        self.assertEqual(json.loads(response['content'][0]['text'])['tempo_timing']['score']['samples'],144000)
        import jsonschema
        local=schema.build();local.pop('$id',None);jsonschema.Draft7Validator(local).validate(d)
        self.assertEqual(schema.build(),json.loads((runtime.ROOT/'schemas'/'edit.schema.json').read_text()))
        self.assertEqual(doctor.availability()['tempo_drum_score']['health']['status'],'fixture-event-pass')
        self.measurements.update(kick_samples=kicks,score_samples=144000,pcm_aac_min_correlation=min(errors),stem_sample_lags=stem_lags,aac_sample_lags=aac_lags)

    def test_large_real_mcp_render_receipt_is_complete_json(self):
        d=self.document('build');d['tempo_map']=[{'beat':0,'bpm':512}]
        d['shots']=[{'frames':200,'background':{'color':'#204060'}}];d['audio']['drums'][0]['to_beat']=64
        self.path.write_text(json.dumps(d));out=self.root/'dense.mp4'
        message={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_render','arguments':{'edit':str(self.path),'out':str(out),'draft':True}}}
        p=subprocess.run(runtime.command()+['--workspace',str(self.root),'mcp'],input=json.dumps(message)+'\n',capture_output=True,text=True)
        response=json.loads(p.stdout)['result'];self.assertFalse(response['isError'],response)
        text=response['content'][0]['text'];self.assertGreater(len(text),60000)
        receipt=json.loads(text);self.assertEqual(receipt['frames'],200)
        self.assertEqual(len(receipt['checks']['tempo_timing']['score']['events']),384)
        # A short final kick must preserve its check warning in a parseable MCP receipt.
        tail=self.document();tail['shots']=[{'frames':31,'background':{'color':'#204060'}}]
        tail['audio']['drums']=[{'from_beat':2,'to_beat':2.25,'pattern':'four'}]
        self.path.write_text(json.dumps(tail));message['params']['arguments']['out']=str(self.root/'tail.mp4')
        p=subprocess.run(runtime.command()+['--workspace',str(self.root),'mcp'],input=json.dumps(message)+'\n',capture_output=True,text=True)
        response=json.loads(p.stdout)['result'];self.assertFalse(response['isError'],response)
        receipt=json.loads(response['content'][0]['text']);self.assertTrue(any('tail' in warning for warning in receipt['cli_warnings']))

    def test_closed_profile_resources_grid_onset_and_no_write(self):
        cases=[]
        for field,value in (('bass','E2'),('pump',True),('pattern','unknown'),('from_beat',.1),('to_beat',float('nan')),('to_beat',0),('gain_db',True),('gain_db',13)):
            d=self.document();d['audio']['drums'][0][field]=value;cases.append(d)
        for value in (-1,True,2**31):
            d=self.document();d['seed']=value;cases.append(d)
        d=self.document();d['audio']['drums']=[];cases.append(d)
        for malformed in (None,{},'four'):
            d=self.document();d['audio']['drums']=malformed;cases.append(d)
        d=self.document();d['audio']['drums']*=33;cases.append(d)
        d=self.document();d['tempo_map']=[{'beat':0,'bpm':601}];cases.append(d)
        d=self.document();d['audio']['drums'][0]['to_beat']=8;cases.append(d)
        d=self.document();d['audio']['drums'][0].update(from_beat=.25,to_beat=.5);cases.append(d) # no hit
        d=self.document();d['shots']=[{'frames':3025,'background':{'color':'#204060'}}];cases.append(d)
        d=self.document();d['audio']['chords']=[];cases.append(d)
        for d in cases:
            self.path.write_text(json.dumps(d));before=self.path.read_bytes()
            with self.assertRaises(ValueError):spec.load(str(self.path))
            self.assertEqual(self.path.read_bytes(),before)
        # Even without drums, a low-FPS map cannot allocate unbounded stereo buses.
        d=self.document();d['audio'].pop('drums');d['canvas']['fps']=1;d['shots']=[{'frames':121,'background':{'color':'#204060'}}]
        with self.assertRaises(ValueError):spec.load(str(self.path),document=d)


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(DrumTests).run(result)
    return check('K5b2b2a mapped drum score: rational samples/ties, real-voice/legacy equality, clipping, PCM/AAC and closed resource/profile gates',
                 result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or json.dumps(DrumTests.measurements))
