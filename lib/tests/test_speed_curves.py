"""Sparse retimes: independent literal indices, real pictures/PCM and fail-closed phase."""
import copy,hashlib,json,os,subprocess,unittest,wave
from pathlib import Path
from fractions import Fraction
from unittest.mock import patch
import numpy as np
from .. import curves, doctor, editorial, footage, notes, ops, render, retiming, runtime, scratch, diagnostics as D, operation_registry as R
from .test_plain_cuts import make_source,doc,request,tm,frame
from .test_operation_conformance import tree

FIXTURE=runtime.ROOT/'protocol/fixtures/j2b4-speed-curves.json'
def curve(keys):return {'curve':{'version':1,'clock':'local_frame','keys':copy.deepcopy(keys)}}


class SparseSpeedTests(scratch.TestCase):
    measurements=[]
    @classmethod
    def setUpClass(cls):
        cls._scratch_failed=False;cls.shared=scratch.TemporaryDirectory(owner=cls,prefix='studio-j2b4-source-');cls.root=Path(cls.shared.name).resolve()
        cls.source,cls.pcm=make_source(cls.root,25)
        raw=subprocess.run(['ffmpeg','-v','error','-i',str(cls.source),'-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True).stdout
        cls.decoded=np.frombuffer(raw,np.uint8).reshape(-1,64,96,3)
    @classmethod
    def tearDownClass(cls):cls.shared.cleanup()
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(dir=self.root,prefix='case-');self.work=Path(self.tmp.name);self.path=self.work/'edit.json';self.raw=self.write(self.document())
    def tearDown(self):self.tmp.cleanup()
    def document(self):
        value=doc(self.source);value['shots'].append({'id':'shot_c','name':'C','source':'main','in_s':45/25,'frames':5,'keep_audio':False})
        for shot in value['shots']:shot['keep_audio']=False
        return value
    def write(self,value):self.path.write_text(json.dumps(value,indent=3)+' \n');return self.path.read_bytes()
    def op(self,keys=None,n=6,**kwargs):
        return {'op':'speed_curve','target':'shot_b','speed':curve(keys or [{'frame':0,'value':1},{'frame':3,'value':2}]),
                'duration':tm(n),'audio_policy':'require-muted-target','phase_policy':'replace-from-local-zero',**kwargs}
    def apply(self,*items,dry=False):return ops.apply(self.path,request(self.path,list(items)),dry)
    def cli(self,*args):
        child=subprocess.run(runtime.command()+list(args),capture_output=True,text=True);self.assertEqual(child.returncode,0,child.stdout+child.stderr);return child
    def test_literal_indices_raw_encoded_pictures_phase_receipts_and_undo(self):
        type(self).measurements=[]
        for case in json.loads(FIXTURE.read_text())['cases']:
            offsets=case['offsets'];item=self.op(case['keys'],len(offsets));before=tree(self.work);preview=self.apply(item,dry=True)
            self.assertEqual(tree(self.work),before);payload=self.work/'batch.json';payload.write_text(json.dumps(request(self.path,[item])))
            receipt=json.loads(self.cli('apply',str(self.path),str(payload)).stdout);candidate=json.loads(self.path.read_bytes());shot=candidate['shots'][1]
            self.assertEqual(candidate,preview['document_preview']);self.assertEqual(shot['speed'],curve(case['keys']));self.assertEqual(shot['in_s'],1)
            self.assertNotIn('proof_view',candidate);change=receipt['changes'][0]
            self.assertEqual(change['phase_policy'],'replace-from-local-zero');self.assertEqual(change['sampler'],'local-frame-floor')
            summary=change['after_ranges'][1];self.assertEqual(summary['source_range'],[25,26+offsets[-1]])
            self.assertEqual(summary['sampling']['index_sha256'],hashlib.sha256(json.dumps([25+i for i in offsets],separators=(',',':')).encode()).hexdigest())
            self.assertEqual(change['after_ranges'][2]['timeline'],[10+len(offsets),15+len(offsets)])
            actual=list(render._decode(str(self.source),shot,96,64,25));self.assertEqual(len(actual),len(offsets))
            maximum=max(int(np.abs(a.astype(int)-self.decoded[25+i].astype(int)).max()) for a,i in zip(actual,offsets));self.assertEqual(maximum,0)
            # The local curve is independent of timeline start and rate; no implicit phase normalization.
            self.assertEqual(footage.selection(shot,24,999,None),offsets)
            output=self.work/(case['name']+'.mp4');self.cli('render',str(self.path),'--draft','--out',str(output),'--workers','1')
            raw=subprocess.run(['ffmpeg','-v','error','-i',str(output),'-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True).stdout
            images=np.frombuffer(raw,np.uint8).reshape(-1,64,96,3);indices=list(range(5,15))+[25+i for i in offsets]+list(range(45,50))
            self.assertEqual(len(images),len(indices));mae=max(float(np.abs(a.astype(float)-frame(i)).mean()) for a,i in zip(images,indices));self.assertLess(mae,3)
            ops.undo(self.path,D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),self.raw)
            type(self).measurements.append({'case':case['name'],'frames':len(indices),'raw_max_error':maximum,'worst_frame_mae':mae})
    def test_end_handles_replacement_and_phase_guard(self):
        value=self.document();value['shots'][1].update(in_s=57/25,frames=3);raw=self.write(value)
        keys=[{'frame':0,'value':.25,'interp':'hold'},{'frame':4,'value':.5}]
        candidate=self.apply(self.op(keys,8),dry=True)['document_preview'];actual=list(render._decode(str(self.source),candidate['shots'][1],96,64,25))
        self.assertEqual(len(actual),8);self.assertTrue(all(np.array_equal(a,self.decoded[i]) for a,i in zip(actual,[57,57,57,57,58,58,59,59])))
        with self.assertRaises(ValueError):self.apply(self.op(keys,9),dry=True)
        self.assertEqual(self.path.read_bytes(),raw)
        self.write(self.document());self.apply(self.op());state=self.path.read_bytes()
        constant={'op':'speed','target':'shot_b','speed':{'num':1,'den':1},'duration':tm(6),'audio_policy':'require-muted-target'}
        with self.assertRaisesRegex(ValueError,'one-key'):self.apply(constant)
        with self.assertRaises(ValueError):self.apply({'op':'split','target':'shot_b','operation_id':'no_phase_reset','at':tm(2)})
        self.assertEqual(self.path.read_bytes(),state)
        self.apply(self.op([{'frame':0,'value':1}],15));shot=json.loads(self.path.read_bytes())['shots'][1]
        self.assertEqual(shot['speed'],curves.constant(1));ops.undo(self.path,D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),state)
        ops.undo(self.path,D.digest(state));self.assertEqual(self.path.read_bytes(),self.raw)
        with patch.object(footage,'selection',return_value=[0]*6):
            with self.assertRaisesRegex(ValueError,'differs from current renderer'):self.apply(self.op(),dry=True)
        self.assertEqual(self.path.read_bytes(),self.raw)
    def test_maximum_duration_precision_against_closed_form(self):
        # Independent arithmetic-series oracle at/between keys, including an exact integer at the end.
        value=curve([{'frame':0,'value':.5},{'frame':9999,'value':2}]);actual=retiming.curve_positions(10000,value)
        for i in (0,1,2,100,4321,9999):
            total=Fraction(i,2)+Fraction(3*i*(i-1),4*9999)
            self.assertEqual(actual[i],total.numerator//total.denominator)
        self.assertEqual(len(actual),10000);self.assertEqual(actual[-1],12498)
    def test_key_domains_order_duration_clock_and_phase_refuse_without_writes(self):
        import jsonschema
        invalid=[self.op([{'frame':1,'value':1}]),self.op([{'frame':0,'value':1},{'frame':6,'value':2}]),
                 self.op([{'frame':0,'value':1},{'frame':0,'value':2}]),self.op([{'frame':0,'value':0}]),
                 self.op([{'frame':0,'value':1/3}]),self.op([{'frame':0,'value':17}]),self.op(phase_policy='preserve-global'),
                 self.op(speed={'from':1,'to':2}),self.op(duration=tm(6,24))]
        for item in invalid:
            before=tree(self.work)
            with self.assertRaises(ValueError):self.apply(item,dry=True)
            self.assertEqual(tree(self.work),before)
        missing=self.op();missing.pop('phase_policy');batch=request(self.path,[missing]);self.assertFalse(R.matches(batch,R.schema()));self.assertFalse(jsonschema.Draft7Validator(R.schema()).is_valid(batch))
        value=self.document();value['shots'][1]['keep_audio']=True;raw=self.write(value)
        with self.assertRaisesRegex(ValueError,'muted'):self.apply(self.op())
        self.assertEqual(self.path.read_bytes(),raw)
    def test_later_location_audio_timing_is_preserved(self):
        value=self.document();value['shots'][2]['keep_audio']=True;self.write(value);receipt=self.apply(self.op())
        self.assertTrue(receipt['temporal_effect']['audio_changed']);output=self.work/'later-audio.mp4';self.cli('render',str(self.path),'--draft','--out',str(output),'--workers','1')
        with wave.open(str(output.with_name(output.stem+'_stems')/'location.wav'),'rb') as f:
            self.assertEqual(f.getnframes(),21*1920);audio=np.frombuffer(f.readframes(f.getnframes()),np.int16).reshape(-1,2).mean(1)/32768
        self.assertLessEqual(float(np.max(np.abs(audio[:16*1920]))),1/32768)
        actual=audio[16*1920+800:21*1920-800];expected=self.pcm[45*1920+800:50*1920-800]
        gain=float(expected@actual/(expected@expected));self.assertGreater(gain,.01)
        self.assertGreater(float(np.corrcoef(expected,actual)[0,1]),.999);self.assertLess(float(np.sqrt(np.mean((actual-expected*gain)**2))),.001)
    def test_guards_atomic_source_conflict_cli_mcp_schema_and_health(self):
        import jsonschema
        batch=request(self.path,[self.op()]);jsonschema.validate(batch,R.schema());self.assertEqual(R.schema(),json.loads((runtime.ROOT/'schemas'/'ops-v0.2.schema.json').read_text()))
        self.assertEqual(doctor.availability()['sparse_speed_edits']['health']['status'],'fixture-integration-pass')
        with self.assertRaises(ops.Refused):ops.apply(self.path,dict(batch,base_revision='sha256:'+'0'*64))
        store,_=notes.paths(self.path)
        for feedback in ({'notes':[{'status':'open','intent':'keep'}]},{'asks':[{'answer':None}]}):
            store.write_text(json.dumps(feedback))
            with self.assertRaises(ops.Refused):self.apply(self.op())
            self.assertEqual(self.path.read_bytes(),self.raw)
        store.unlink()
        with self.assertRaises(ValueError):self.apply(self.op(),self.op(phase_policy='bad'))
        with self.assertRaises(ValueError):self.apply(self.op(),self.op([{'frame':0,'value':1},{'frame':6,'value':2}]))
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
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(SparseSpeedTests).run(result)
    return check('J2b4 sparse speed: exact integrated/raw/encoded samples, phase/source/guard refusals, audio, CLI/MCP and undo',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or json.dumps(SparseSpeedTests.measurements))
