"""Constant retime: literal interior samples, real renders, audio refusal and undo."""
import hashlib,json,os,subprocess,unittest,wave
from pathlib import Path
from unittest.mock import patch
import numpy as np
from .. import curves, doctor, editorial, notes, ops, render, retiming, runtime, scratch, diagnostics as D, operation_registry as R
from .test_plain_cuts import make_source,doc,request,tm,frame
from .test_operation_conformance import tree

FIXTURE=runtime.ROOT/'protocol/fixtures/j2b3-speed.json'


class SpeedTests(scratch.TestCase):
    measurements=[]
    @classmethod
    def setUpClass(cls):
        cls._scratch_failed=False;cls.shared=scratch.TemporaryDirectory(owner=cls,prefix='studio-j2b3-source-');cls.root=Path(cls.shared.name).resolve()
        cls.source,cls.pcm=make_source(cls.root,25)
        raw=subprocess.run(['ffmpeg','-v','error','-i',str(cls.source),'-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True).stdout
        cls.decoded=np.frombuffer(raw,np.uint8).reshape(-1,64,96,3)
    @classmethod
    def tearDownClass(cls):cls.shared.cleanup()
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(dir=self.root,prefix='case-');self.work=Path(self.tmp.name);self.path=self.work/'edit.json';self.raw=self.write(self.document())
    def tearDown(self):self.tmp.cleanup()
    def document(self):
        value=doc(self.source)
        value['shots'].append({'id':'shot_c','name':'C','source':'main','in_s':45/25,'frames':5,'keep_audio':False})
        for shot in value['shots']:shot['keep_audio']=False
        return value
    def write(self,value):self.path.write_text(json.dumps(value,indent=3)+' \n');return self.path.read_bytes()
    def op(self,num=2,den=1,n=6,**kwargs):return {'op':'speed','target':'shot_b','speed':{'num':num,'den':den},'duration':tm(n),'audio_policy':'require-muted-target',**kwargs}
    def apply(self,*items,dry=False):return ops.apply(self.path,request(self.path,list(items)),dry)
    def cli(self,*args):
        child=subprocess.run(runtime.command()+list(args),capture_output=True,text=True);self.assertEqual(child.returncode,0,child.stdout+child.stderr);return child
    def test_literal_samples_raw_and_encoded_pixels_duration_and_exact_undo(self):
        type(self).measurements=[]
        for case in json.loads(FIXTURE.read_text())['cases']:
            speed=case['speed'];offsets=case['offsets'];item=self.op(speed['num'],speed['den'],len(offsets))
            before=tree(self.work);preview=self.apply(item,dry=True);self.assertEqual(tree(self.work),before)
            payload=self.work/'batch.json';payload.write_text(json.dumps(request(self.path,[item])))
            receipt=json.loads(self.cli('apply',str(self.path),str(payload)).stdout);candidate=json.loads(self.path.read_bytes());shot=candidate['shots'][1]
            self.assertEqual(candidate,preview['document_preview']);self.assertEqual(shot['in_s'],1);self.assertFalse(shot['keep_audio'])
            self.assertEqual(shot['speed'],curves.constant(speed['num']/speed['den']));self.assertNotIn('proof_view',candidate);self.assertNotIn('source_extent',shot)
            change=receipt['changes'][0];self.assertEqual(change['after_ranges'][1]['source_range'],[25,26+offsets[-1]])
            self.assertEqual(change['after_ranges'][1]['sampling']['index_sha256'],hashlib.sha256(json.dumps([25+i for i in offsets],separators=(',',':')).encode()).hexdigest())
            self.assertEqual(change['after_ranges'][2]['timeline'],[10+len(offsets),15+len(offsets)]);self.assertEqual(change['duration_delta'],len(offsets)-15)
            self.assertEqual(change['samples_changed'],case['name']!='identity');self.assertFalse(receipt['temporal_effect']['audio_changed'])
            actual=list(render._decode(str(self.source),shot,96,64,25));maximum=max(int(np.abs(a.astype(int)-self.decoded[25+i].astype(int)).max()) for a,i in zip(actual,offsets))
            self.assertEqual(len(actual),len(offsets));self.assertEqual(maximum,0)
            output=self.work/(case['name']+'.mp4');self.cli('render',str(self.path),'--draft','--out',str(output),'--workers','1')
            raw=subprocess.run(['ffmpeg','-v','error','-i',str(output),'-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True).stdout
            images=np.frombuffer(raw,np.uint8).reshape(-1,64,96,3);indices=list(range(5,15))+[25+i for i in offsets]+list(range(45,50))
            self.assertEqual(len(images),len(indices));mae=max(float(np.abs(a.astype(float)-frame(i)).mean()) for a,i in zip(images,indices));self.assertLess(mae,3)
            ops.undo(self.path,D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),self.raw)
            type(self).measurements.append({'case':case['name'],'frames':len(indices),'raw_max_error':maximum,'worst_frame_mae':mae})
    def test_end_handles_slow_output_longer_than_source_and_restore_speed(self):
        value=self.document();value['shots'][1].update(in_s=58/25,frames=2);raw=self.write(value)
        candidate=self.apply(self.op(1,2,4),dry=True)['document_preview'];actual=list(render._decode(str(self.source),candidate['shots'][1],96,64,25))
        self.assertTrue(all(np.array_equal(a,self.decoded[i]) for a,i in zip(actual,[58,58,59,59])));self.assertEqual(len(actual),4)
        for item in (self.op(1,2,5),self.op(2,1,2)):
            with self.assertRaises(ValueError):self.apply(item,dry=True)
            self.assertEqual(self.path.read_bytes(),raw)
        self.write(self.document());first=self.apply(self.op());state=self.path.read_bytes()
        with self.assertRaises(ValueError):self.apply({'op':'slip','target':'shot_a','delta':tm(1)})
        self.assertEqual(self.path.read_bytes(),state)
        self.apply(self.op(1,2,20));self.apply(self.op(1,1,15))
        shot=json.loads(self.path.read_bytes())['shots'][1]
        self.assertTrue(all(np.array_equal(a,b) for a,b in zip(render._decode(str(self.source),shot,96,64,25),self.decoded[25:40])))
        for _ in range(2):ops.undo(self.path,D.digest(self.path.read_bytes()))
        self.assertEqual(self.path.read_bytes(),state);ops.undo(self.path,D.digest(state));self.assertEqual(self.path.read_bytes(),self.raw)
    def test_muted_target_and_later_location_audio_timing(self):
        value=self.document();value['shots'][1]['keep_audio']=True;raw=self.write(value)
        with self.assertRaisesRegex(ValueError,'muted'):self.apply(self.op())
        self.assertEqual(self.path.read_bytes(),raw);self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
        value=self.document();value['shots'][2]['keep_audio']=True;self.write(value);receipt=self.apply(self.op())
        self.assertTrue(receipt['temporal_effect']['audio_changed']);output=self.work/'later-audio.mp4';self.cli('render',str(self.path),'--draft','--out',str(output),'--workers','1')
        with wave.open(str(output.with_name(output.stem+'_stems')/'location.wav'),'rb') as f:
            self.assertEqual(f.getnframes(),21*1920);audio=np.frombuffer(f.readframes(f.getnframes()),np.int16).reshape(-1,2).mean(1)/32768
        self.assertLessEqual(float(np.max(np.abs(audio[:16*1920]))),1/32768)
        actual=audio[16*1920+800:21*1920-800];expected=self.pcm[45*1920+800:50*1920-800]
        gain=float(expected@actual/(expected@expected));self.assertGreater(gain,.01)
        self.assertGreater(float(np.corrcoef(expected,actual)[0,1]),.999);self.assertLess(float(np.sqrt(np.mean((actual-expected*gain)**2))),.001)
    def test_profile_clock_and_schema_refusals_are_no_write(self):
        cases=[]
        for speed in (2,{'from':1,'to':2},{'curve':{'version':1,'clock':'local_frame','keys':[{'frame':0,'value':1},{'frame':3,'value':2}]}}):
            value=self.document();value['shots'][1]['speed']=speed;cases.append((value,self.op()))
        for key,entry in (('interpolation','blend'),('layers',[]),('reverse',True)):
            value=self.document();value['shots'][1][key]=entry;cases.append((value,self.op()))
        value=self.document();value['shots'][1]['in_s']=.123;cases.append((value,self.op()))
        for item in (self.op(1,3),self.op(2,2),self.op(17),self.op(n=0),self.op(n=10001),self.op(16,n=10000),self.op(duration=tm(6,24))):cases.append((self.document(),item))
        for value,item in cases:
            self.write(value);before=tree(self.work)
            with self.assertRaises(ValueError):self.apply(item,dry=True)
            self.assertEqual(tree(self.work),before)
        source24,_=make_source(self.work,24);value=doc(source24,24,mute=True);value['shots'][1]['keep_audio']=False;self.write(value)
        with self.assertRaisesRegex(ValueError,'timestamp formatting'):self.apply(self.op(duration=tm(6,24)),dry=True)
        for shot in value['shots']:shot['in_s']=0
        self.write(value);candidate=self.apply(self.op(duration=tm(6,24)),dry=True)['document_preview']
        self.assertEqual(candidate['canvas']['fps'],24);self.assertEqual(candidate['shots'][1]['frames'],6)
    def test_guards_atomic_source_conflict_cli_mcp_and_discovery(self):
        import jsonschema
        batch=request(self.path,[self.op()]);jsonschema.validate(batch,R.schema());self.assertEqual(R.schema(),json.loads((runtime.ROOT/'schemas'/'ops-v0.2.schema.json').read_text()))
        self.assertEqual(doctor.availability()['constant_speed_edits']['health']['status'],'fixture-sampler-pass')
        bad=dict(batch,base_revision='sha256:'+'0'*64)
        with self.assertRaises(ops.Refused):ops.apply(self.path,bad)
        store,_=notes.paths(self.path)
        for feedback in ({'notes':[{'status':'open','intent':'keep'}]},{'asks':[{'answer':None}]}):
            store.write_text(json.dumps(feedback))
            with self.assertRaises(ops.Refused):self.apply(self.op())
            self.assertEqual(self.path.read_bytes(),self.raw)
        store.unlink()
        with self.assertRaises(ValueError):self.apply(self.op(),self.op(17))
        with self.assertRaises(ValueError):self.apply(self.op(),{'op':'slip','target':'shot_a','delta':tm(1)})
        self.assertEqual(self.path.read_bytes(),self.raw);self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
        call={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_apply_batch','arguments':{'edit':str(self.path),'batch':batch,'dry_run':True}}}
        child=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(call)+'\n',capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.work/'cache')))
        self.assertEqual(child.returncode,0,child.stderr);answer=json.loads(child.stdout)['result'];self.assertFalse(answer.get('isError'),answer);self.assertEqual(self.path.read_bytes(),self.raw)
        source=self.work/'own.mov';source.write_bytes(self.source.read_bytes());value=self.document();value['sources']['main']=str(source);raw=self.write(value);verify=editorial.verify_sources
        def changed(changes):
            with source.open('ab') as f:f.write(b'changed')
            verify(changes)
        with patch.object(editorial,'verify_sources',side_effect=changed):
            with self.assertRaises(ops.Refused) as caught:self.apply(self.op())
        self.assertEqual(caught.exception.code,'source.conflict');self.assertEqual(self.path.read_bytes(),raw);self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(SpeedTests).run(result)
    return check('J2b3 speed: literal/raw/encoded samples, handles, duration, mute/audio timing, guards, CLI/MCP and undo',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or json.dumps(SpeedTests.measurements))
