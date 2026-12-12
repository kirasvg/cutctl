"""Mapped exposure: independent tick enumeration, global phase, raw/encoded proof."""
import copy
from fractions import Fraction as F
import json
import math
import os
from pathlib import Path
import subprocess
import unittest
import numpy as np
from .. import doctor, render, runtime, schema, scratch, spec, tempo, tempo_profile
from ..ease import Ctx, val


def oracle_time(beat):
    # Two step changes; beat 1 at exactly 12.5 frames, beat 3 at 37.5.
    return beat/2 if beat < 4 else 2+(beat-4) if beat < 6 else 4+(beat-6)*F(3,4)


def oracle_events(fps=25,every=F(1),count=100):
    return [round(oracle_time(F(i)*every)*fps) for i in range(count)]


def oracle_phase(frame,events):
    candidates=[(i,t) for i,t in enumerate(events) if t<=frame]
    index,event=candidates[-1]
    return index,frame-event


class PulseTests(scratch.TestCase):
    measurements={}

    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-k5b2a-');self.root=Path(self.tmp.name).resolve();self.path=self.root/'edit.json'
        self.steps=[{'beat':0,'bpm':120},{'beat':4,'bpm':60},{'beat':6,'bpm':80}]
        self.value={'base':.9,'pulse':.2,'decay':3,'every':1}
        self.effect={'type':'grade','exposure':self.value}

    def tearDown(self):self.tmp.cleanup()

    def document(self):
        return {'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','tempo_map':copy.deepcopy(self.steps),
                'shots':[{'name':'first','beats':1.5,'background':{'color':'#505050'},'fx':[copy.deepcopy(self.effect)]},
                         {'name':'later cut','beats':3.5,'background':{'color':'#505050'},'post':[dict(copy.deepcopy(self.effect),from_frame=2,to_frame=50)]}]}

    def cli(self,*args):
        r=subprocess.run(runtime.command()+list(args),capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')))
        self.assertEqual(r.returncode,0,r.stdout+r.stderr);return r

    def test_independent_tick_oracle_half_ties_changes_and_dense_events(self):
        clock=tempo.TempoMap(self.steps)
        for every in (F(1),F(1,2),F(3,2),F(2)):
            events=oracle_events(every=every,count=1000)
            for g in range(700):
                self.assertEqual(clock.tick_at_frame(g,25,every),oracle_phase(g,events))
        self.assertEqual([clock.tick_at_frame(g,25) for g in (11,12,13,37,38)],[(0,11),(1,0),(1,1),(2,12),(3,0)])
        # Many ticks share a frame: reference picks latest index without a loop/epsilon.
        dense=tempo.TempoMap.constant(6000)
        events=[round(F(i,100)*25) for i in range(1000)]
        for g in range(20):self.assertEqual(dense.tick_at_frame(g,25),oracle_phase(g,events))
        for frame,fps,every in ((-1,25,1),(True,25,1),(1,0,1),(1,25,0),(1,25,float('nan'))):
            with self.assertRaises(ValueError):clock.tick_at_frame(frame,fps,every)

    def test_context_local_global_phase_and_legacy_period_unchanged(self):
        clock=tempo.TempoMap(self.steps);events=oracle_events()
        for g in range(150):
            expected=.9+.2*math.exp(-oracle_phase(g,events)[1]/3)
            c=Ctx(0,10,g,25,None,96,64,7,tempo_clock=clock)
            self.assertEqual(val(self.value,c),expected)
            self.assertIs(c.local(0,2).tempo_clock,clock)
            self.assertEqual(val(self.value,c.local(0,2)),expected)
            # Frame-period values keep the existing modulo path even with a map.
            self.assertEqual(val(dict(self.value,period=7),c),.9+.2*math.exp(-(g%7)/3))
            legacy=Ctx(2,10,g,25,12.5,96,64,7)
            self.assertEqual(val(self.value,legacy),.9+.2*math.exp(-(g%12.5)/3))
            del legacy.tempo_clock  # old duck-typed contexts need no new field
            self.assertEqual(val(self.value,legacy),.9+.2*math.exp(-(g%12.5)/3))
        self.assertEqual(doctor.availability()['tempo_grade_pulses']['health']['status'],'fixture-phase-pass')

    def test_raw_encoded_cut_window_worker_and_schema_proof(self):
        d=self.document();self.path.write_text(json.dumps(d));e=spec.load(str(self.path));self.assertFalse(spec.check(e)[0])
        self.assertEqual([s['frames'] for s in e['shots']],[19,56])
        self.assertEqual(e['_tempo']['profile'],'cuts-grade-pulse-v1')
        events=oracle_events();expected=[];raw=[];start=0
        for index,shot in enumerate(e['shots']):
            raw.extend(render.shot_frames(shot,e,96,64,start,str(self.root)))
            for i in range(shot['frames']):
                multiplier=1. if index==1 and not 2<=i<50 else .9+.2*math.exp(-oracle_phase(start+i,events)[1]/3)
                expected.append(int(np.uint8(np.clip((80/255)*multiplier,0,1)*255+.5)))
            start+=shot['frames']
        errors=[abs(int(a[0,0,0])-b) for a,b in zip(raw,expected)]
        self.assertEqual(len(raw),75);self.assertLessEqual(max(errors),1)
        # Global 19 starts mid-beat. A window at global 21 must not retrigger at either boundary.
        self.assertNotEqual(expected[21],round(80*1.1))
        self.assertEqual(expected[25],round(80*1.1))
        decoded=[]
        for workers in (1,2):
            out=self.root/('pulse%d.mp4'%workers);self.cli('render',str(self.path),'--draft','--out',str(out),'--workers',str(workers))
            data=subprocess.run(['ffmpeg','-v','error','-i',str(out),'-an','-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True).stdout
            images=np.frombuffer(data,np.uint8).reshape(-1,64,96,3);self.assertEqual(len(images),75)
            mae=max(float(np.abs(a.astype(float)-b).mean()) for a,b in zip(images,expected));self.assertLess(mae,3)
            decoded.append(images)
            side=json.loads(Path(str(out)+'.studio.json').read_text());self.assertEqual(side['tempo_timing'],e['_tempo'])
        self.assertEqual(decoded[0].tobytes(),decoded[1].tobytes())
        import jsonschema
        local=schema.build();local.pop('$id',None);jsonschema.Draft7Validator(local).validate(d)
        self.assertEqual(schema.build(),json.loads((runtime.ROOT/'schemas'/'edit.schema.json').read_text()))
        self.measurements.update(raw_max_code_error=max(errors),encoded_worst_frame_mae=mae,frames=75,workers_1_2_decoded_identical=True)

    def test_profile_refusals_static_variant_and_mcp(self):
        cases=[]
        for changes in ({'period':7},{'wave':1},{'every':0},{'every':True},{'pulse':-.1},{'pulse':.3},{'decay':float('nan')},{'base':3}):
            d=self.document();d['shots'][0]['fx'][0]['exposure'].update(changes);cases.append(d)
        for field,value in (('contrast',1),('type','shake'),('from_frame',-1),('to_frame',0),('to_frame',1000)):
            d=self.document();d['shots'][0]['fx'][0][field]=value;cases.append(d)
        d=self.document();d['shots'][0]['post']=[self.effect];cases.append(d)
        d=self.document();d['tempo_map'][0]['bpm']=240;cases.append(d)
        d=self.document();d['canvas']['fps']=1;cases.append(d)
        for d in cases:
            with self.assertRaises(ValueError):spec.load(str(self.path),document=d)
        d=self.document();d['shots'][0]['fx'][0]['exposure']=1.1
        self.path.write_text(json.dumps(d));self.assertFalse(spec.check(spec.load(str(self.path)))[0])
        message={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_check','arguments':{'edit':str(self.path),'json':True}}}
        r=subprocess.run(runtime.command()+['--workspace',str(self.root),'mcp'],input=json.dumps(message)+'\n',capture_output=True,text=True)
        result=json.loads(r.stdout)['result'];self.assertFalse(result['isError'],result)
        self.assertEqual(json.loads(result['content'][0]['text'])['tempo_timing']['profile'],'cuts-grade-pulse-v1')


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(PulseTests).run(result)
    return check('K5b2a mapped exposure pulses: independent half-tie/event oracle, global/local/windows, raw/encoded worker identity and gated refusals',
                 result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or json.dumps(PulseTests.measurements))
