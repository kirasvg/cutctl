"""Word timing/glyph/legibility proof with a separate origin-relative oracle."""
import copy
from fractions import Fraction as F
import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest
import numpy as np
from .. import critic, doctor, layers, render, runtime, schema, scratch, spec, tempo, tempo_words
from ..ease import Ctx


def event_time(beat):
    return beat/2 if beat<2 else beat-1


class WordTests(scratch.TestCase):
    measurements={}
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-k5b2b1-');self.root=Path(self.tmp.name).resolve();self.path=self.root/'edit.json'
        self.layer={'type':'text','words':['ONE','TWO','THREE'],'font':'inter','size':.16,'color':'#ffffff','every':1,'start':5,'end':60}
    def tearDown(self):self.tmp.cleanup()
    def document(self):
        return {'canvas':{'width':256,'height':144,'fps':25},'profile':'neutral','tempo_map':[{'beat':0,'bpm':120},{'beat':2,'bpm':60}],
            'shots':[{'name':'lead','frames':7,'background':{'color':'#000000'}},
                     {'name':'words','frames':68,'background':{'color':'#000000'},'layers':[copy.deepcopy(self.layer)]}]}
    def cli(self,*args):
        r=subprocess.run(runtime.command()+list(args),capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')))
        self.assertEqual(r.returncode,0,r.stdout+r.stderr);return r
    def raw(self,d):
        e=spec.load(str(self.path),document=d);self.assertFalse(spec.check(e)[0]);frames=[];g=0;report={}
        for s in e['shots']:
            frames.extend(render.shot_frames(s,e,256,144,g,str(self.root),report));g+=s['frames']
        return frames,render.summarize(report)

    def test_independent_origin_ticks_legacy_and_raw_glyphs(self):
        e=spec.load(str(self.path),document=self.document());clock=tempo.TempoMap(e['tempo_map'])
        origin=F(24,25);events=[round(event_time(origin+k)*25) for k in range(20)]
        self.assertEqual(events[:4],[12,24,49,74])
        for g in range(12,400):
            k=max(i for i,f in enumerate(events) if f<=g)
            self.assertEqual(clock.tick_at_frame(g,25,origin_frame=12),(k,g-events[k]))
        actual,_=self.raw(self.document());oracle=[]
        for g in range(75):
            image=np.zeros((144,256,3),np.float32)
            if 12<=g<67:
                k=max(i for i,f in enumerate(events) if f<=g)
                static={key:v for key,v in self.layer.items() if key not in ('words','every')};static['text']=self.layer['words'][k%3]
                image=layers.draw(static,image,Ctx(g-7,68,g,25,None,256,144,1))
            oracle.append(np.uint8(np.clip(image,0,1)*255+.5))
        self.assertEqual(len(actual),75)
        self.assertEqual([hashlib.sha256(a.tobytes()).hexdigest() for a in actual],[hashlib.sha256(a.tobytes()).hexdigest() for a in oracle])
        legacy=Ctx(19,68,26,25,12.5,256,144,1)
        plain=copy.deepcopy(self.layer);plain.pop('start');plain.pop('end')
        sprite,_=layers._text(plain,legacy)
        expected=dict(plain,text='TWO');expected.pop('words');expected.pop('every')
        self.assertEqual(sprite.tobytes(),layers._text(expected,legacy)[0].tobytes())
        with self.assertRaises(ValueError):clock.tick_at_frame(1,25,origin_frame=2)
        self.measurements.update(raw_frames=75,raw_all_frame_glyph_bytes_identical=True,tick_frames=events[:4])

    def test_exact_reading_intervals_truncated_and_unreadable(self):
        _,checks=self.raw(self.document());row=checks['text_reading'][0]
        self.assertNotIn('per_word_s',row)
        spans=row['word_intervals'];self.assertEqual([(r['text'],r['start_frame'],r['end_frame']) for r in spans],[('ONE',12,24),('TWO',24,49),('THREE',49,67)])
        self.assertEqual([r['measured_frames'] for r in spans],[12,25,18])
        self.assertEqual([r['readable_frames'] for r in spans],[12,25,18])
        self.assertEqual([r['readable_s'] for r in spans],[.48,1.,.72])
        results=[];critic._reading_checks(checks,{'read_min_s':1.,'read_s_per_word':.3},lambda *args:results.append(args),None,256,144)
        reading=next(r for r in results if r[0]=='reading_time');self.assertEqual(reading[1],'WARN')
        self.assertTrue(any("'ONE'" in r for r in reading[2]));self.assertTrue(any("'THREE'" in r for r in reading[2]))
        d=self.document();d['shots'][1]['layers'][0]['color']='#000000'
        _,dark=self.raw(d);self.assertEqual([r['readable_frames'] for r in dark['text_reading'][0]['word_intervals']],[0,0,0])
        results=[];critic._reading_checks(dark,{},lambda *args:results.append(args),None,256,144)
        self.assertEqual(next(r for r in results if r[0]=='reading_time')[1],'WARN')
        same=self.document();same['shots'][1]['layers'][0]['words']=['SAME']
        _,held=self.raw(same);results=[];critic._reading_checks(held,{},lambda *args:results.append(args),None,256,144)
        self.assertEqual(next(r for r in results if r[0]=='reading_time')[1],'PASS')
        # A measured unreadable boundary cannot join two otherwise matching holds.
        broken=copy.deepcopy(held);broken['text_reading'][0]['word_intervals'][0]['readable_end']=False
        results=[];critic._reading_checks(broken,{},lambda *args:results.append(args),None,256,144)
        self.assertEqual(next(r for r in results if r[0]=='reading_time')[1],'WARN')
        self.measurements.update(word_measured_frames=[12,25,18],word_readable_seconds=[.48,1.,.72],dark_word_readable_frames=[0,0,0])

    def test_cli_encoded_workers_metadata_schema_and_mcp(self):
        d=self.document();self.path.write_text(json.dumps(d));self.cli('check',str(self.path),'--json')
        raw,_=self.raw(d);maes=[]
        for workers in (1,2):
            out=self.root/('words%d.mp4'%workers);self.cli('render',str(self.path),'--draft','--out',str(out),'--workers',str(workers))
            result=subprocess.run(['ffmpeg','-v','error','-i',str(out),'-an','-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True)
            frames=np.frombuffer(result.stdout,np.uint8).reshape(-1,144,256,3);self.assertEqual(len(frames),75)
            mae=max(float(np.abs(a.astype(float)-b.astype(float)).mean()) for a,b in zip(frames,raw));self.assertLess(mae,3);maes.append(mae)
            side=json.loads(Path(str(out)+'.studio.json').read_text());spans=side['text_reading'][0]['word_intervals']
            self.assertEqual([r['measured_frames'] for r in spans],[12,25,18]);self.assertEqual(side['tempo_timing']['profile'],'cuts-words-v1')
        import jsonschema
        local=schema.build();local.pop('$id',None);jsonschema.Draft7Validator(local).validate(d)
        self.assertEqual(schema.build(),json.loads((runtime.ROOT/'schemas'/'edit.schema.json').read_text()))
        message={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_check','arguments':{'edit':str(self.path),'json':True}}}
        p=subprocess.run(runtime.command()+['--workspace',str(self.root),'mcp'],input=json.dumps(message)+'\n',capture_output=True,text=True)
        r=json.loads(p.stdout)['result'];self.assertFalse(r['isError'],r)
        self.assertTrue(json.loads(r['content'][0]['text'])['tempo_timing']['word_layers'][0]['timing_only'])
        self.assertEqual(doctor.availability()['tempo_word_cycles']['health']['status'],'fixture-word-timing-pass')
        self.measurements['encoded_worst_frame_mae_workers_1_2']=maes

    def test_positive_gates_and_exposure_before_words(self):
        for key,value in (('font','anton'),('read',False),('color','#ffffff80'),('at','auto'),('size',.02),('every',True),('every',.1),('words',['two words']),('words',['हिन्दी']),('start',-1),('end',1000),('in',{'type':'pop'}),('opacity',.5),('colors',['#ffffff']),('type','group')):
            d=self.document();d['shots'][1]['layers'][0][key]=value
            with self.assertRaises(ValueError,msg=key):spec.load(str(self.path),document=d)
        d=self.document();d['shots'][1]['layers'][0]['at']=[0,0]
        with self.assertRaises(ValueError):spec.load(str(self.path),document=d)
        d=self.document();d['shots'][1]['post']=[{'type':'grade','exposure':1}]
        with self.assertRaises(ValueError):spec.load(str(self.path),document=d)
        d=self.document();d['shots'][1]['fx']=[{'type':'grade','exposure':{'base':1,'pulse':.1,'decay':3,'every':1}}]
        self.assertFalse(spec.check(spec.load(str(self.path),document=d))[0])


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(WordTests).run(result)
    return check('K5b2b1 mapped word cycles: independent layer-origin glyph/tick oracle, per-frame readable intervals, encoded workers, schema/MCP and refusal gates',
                 result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or json.dumps(WordTests.measurements))
