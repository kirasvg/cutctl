"""Slide conformance: literal ranges, unchanged middle, decoded pictures and PCM."""
import json,os,subprocess,unittest,wave
from pathlib import Path
from unittest.mock import patch
import numpy as np
from .. import doctor, editorial, notes, ops, runtime, scratch, diagnostics as D, operation_registry as R
from .test_plain_cuts import make_source,doc,request,tm,frame
from .test_operation_conformance import tree

FIXTURE=runtime.ROOT/'protocol/fixtures/j2b2-slide.json'


class SlideTests(scratch.TestCase):
    measurements=[]
    @classmethod
    def setUpClass(cls):
        cls._scratch_failed=False;cls.shared=scratch.TemporaryDirectory(owner=cls,prefix='studio-j2b2-source-');cls.root=Path(cls.shared.name).resolve()
        cls.source,cls.pcm=make_source(cls.root,25)
    @classmethod
    def tearDownClass(cls):cls.shared.cleanup()
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(dir=self.root,prefix='case-');self.work=Path(self.tmp.name);self.path=self.work/'edit.json'
        self.raw=self.write(self.document())
    def tearDown(self):self.tmp.cleanup()
    def document(self):
        value=doc(self.source);value['shots'] += [
            {'id':'shot_c','name':'C','source':'main','in_s':45/25,'frames':5,'keep_audio':True},
            {'id':'shot_d','name':'D','source':'main','in_s':55/25,'frames':3,'keep_audio':True}]
        return value
    def write(self,value):self.path.write_text(json.dumps(value,indent=3)+' \n');return self.path.read_bytes()
    def op(self,d=3,**kwargs):return {'op':'slide','target':'shot_b','previous':'shot_a','next':'shot_c','delta':tm(d),**kwargs}
    def apply(self,*items,dry=False):return ops.apply(self.path,request(self.path,list(items)),dry)
    def cli(self,*args):
        result=subprocess.run(runtime.command()+list(args),capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr);return result
    def test_literal_ranges_decoded_pixels_pcm_middle_and_later_cut_and_undo(self):
        type(self).measurements=[]
        for case in json.loads(FIXTURE.read_text())['cases']:
            with self.subTest(case=case['name']):
                item=self.op(case['delta']);before=tree(self.work);preview=self.apply(item,dry=True);self.assertEqual(tree(self.work),before)
                payload=self.work/'batch.json';payload.write_text(json.dumps(request(self.path,[item])))
                receipt=json.loads(self.cli('apply',str(self.path),str(payload)).stdout);candidate=json.loads(self.path.read_bytes())
                self.assertEqual(candidate,preview['document_preview'])
                self.assertEqual([(round(s['in_s']*25),s['frames']) for s in candidate['shots']],[tuple(r) for r in case['ranges']])
                self.assertEqual([s['id'] for s in candidate['shots']],['shot_a','shot_b','shot_c','shot_d'])
                self.assertEqual(candidate['shots'][1],self.document()['shots'][1]);self.assertEqual(candidate['shots'][3],self.document()['shots'][3])
                self.assertEqual(sum(s['frames'] for s in candidate['shots'][:3]),30)
                change=receipt['changes'][0];self.assertEqual(change['affected_shots'],['shot_a','shot_b','shot_c'])
                self.assertEqual(change['before_affected'],self.document()['shots'][:3]);self.assertEqual(change['duration_delta'],0)
                self.assertEqual(change['after_ranges'][1]['timeline'],[10+case['delta'],25+case['delta']])
                self.assertEqual(change['after_ranges'][3]['timeline'],[30,33])
                self.assertEqual(receipt['temporal_effect'],{'duration_changed':False,'source_maps_changed':case['delta']!=0,'audio_changed':case['delta']!=0})
                out=self.work/(case['name']+'.mp4');self.cli('render',str(self.path),'--draft','--out',str(out),'--workers','1')
                decoded=subprocess.run(['ffmpeg','-v','error','-i',str(out),'-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True).stdout
                images=np.frombuffer(decoded,np.uint8).reshape(-1,64,96,3);indices=[i for start,n in case['ranges'] for i in range(start,start+n)]
                self.assertEqual(len(images),33);mae=max(float(np.abs(a.astype(float)-frame(i)).mean()) for a,i in zip(images,indices));self.assertLess(mae,3)
                with wave.open(str(out.with_name(out.stem+'_stems')/'location.wav'),'rb') as f:
                    self.assertEqual(f.getnframes(),63360);audio=np.frombuffer(f.readframes(f.getnframes()),np.int16).reshape(-1,2).mean(1)/32768
                refs=[];actual=[];offset=0
                for start,n in case['ranges']:
                    samples=n*1920;refs.extend(self.pcm[start*1920+800:(start+n)*1920-800]);actual.extend(audio[offset+800:offset+samples-800]);offset+=samples
                refs=np.array(refs);actual=np.array(actual);gain=float(refs@actual/(refs@refs));error=float(np.sqrt(np.mean((actual-refs*gain)**2)));corr=float(np.corrcoef(refs,actual)[0,1])
                self.assertGreater(gain,.01);self.assertLess(error,.001);self.assertGreater(corr,.999)
                ops.undo(self.path,D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),self.raw)
                type(self).measurements.append({'case':case['name'],'frames':33,'worst_frame_mae':mae,'location_samples':63360,'audio_rmse':error,'audio_correlation':corr})
    def test_adjacency_handles_nonempty_offgrid_schema_and_profile_refusals(self):
        import jsonschema
        cases=[(self.document(),self.op(5)),(self.document(),self.op(-10)),
               (self.document(),self.op(previous='stale')),(self.document(),self.op(next='stale')),
               (self.document(),self.op(target='shot_a')),(self.document(),self.op(target='shot_d')),
               (self.document(),self.op(delta=tm(1,24))),(self.document(),self.op(delta={'value':1,'rate':{'num':50,'den':2}}))]
        handles=self.document();handles['shots'][0]['in_s']=50/25;cases.append((handles,self.op(1)))
        handles=self.document();handles['shots'][2]['in_s']=0;cases.append((handles,self.op(-1)))
        for key,value in (('fx',[]),('transition',{'type':'dissolve','frames':4}),('speed',{'from':1,'to':2})):
            document=self.document();document['shots'][0][key]=value;cases.append((document,self.op()))
        for document,item in cases:
            self.write(document);before=tree(self.work)
            with self.assertRaises(ValueError):self.apply(item,dry=True)
            self.assertEqual(tree(self.work),before)
        invalid=self.op();invalid.pop('next');batch=request(self.path,[invalid])
        self.assertFalse(R.matches(batch,R.schema()));self.assertFalse(jsonschema.Draft7Validator(R.schema()).is_valid(batch))
        value=self.document();value['shots'][2].pop('in_s');self.write(value)
        self.assertEqual(self.apply(self.op(0),dry=True)['document_preview'],value)
        for shot in value['shots']:shot['keep_audio']=False
        self.write(value);self.assertFalse(self.apply(self.op(1),dry=True)['temporal_effect']['audio_changed'])
    def test_protection_atomic_failure_and_source_change_before_publication(self):
        batch=request(self.path,[self.op()]);batch['base_revision']='sha256:'+'0'*64
        with self.assertRaises(ops.Refused):ops.apply(self.path,batch)
        store,_=notes.paths(self.path)
        for feedback in ({'notes':[{'status':'open','intent':'keep'}]},{'asks':[{'answer':None}]}):
            store.write_text(json.dumps(feedback))
            with self.assertRaises(ops.Refused):self.apply(self.op())
            self.assertEqual(self.path.read_bytes(),self.raw)
        store.unlink()
        with self.assertRaises(ValueError):self.apply(self.op(),self.op(next='stale'))
        self.assertEqual(self.path.read_bytes(),self.raw);self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
        source=self.work/'own.mov';source.write_bytes(self.source.read_bytes());value=self.document();value['sources']['main']=str(source);raw=self.write(value)
        verify=editorial.verify_sources
        def changed(changes):
            with source.open('ab') as f:f.write(b'changed')
            verify(changes)
        with patch.object(editorial,'verify_sources',side_effect=changed):
            with self.assertRaises(ops.Refused) as caught:self.apply(self.op())
        self.assertEqual(caught.exception.code,'source.conflict');self.assertEqual(self.path.read_bytes(),raw);self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
    def test_schema_capabilities_health_cli_and_confined_mcp(self):
        import jsonschema
        batch=request(self.path,[self.op()]);jsonschema.validate(batch,R.schema());self.assertTrue(R.matches(batch,R.schema()))
        self.assertEqual(R.schema(),json.loads((runtime.ROOT/'schemas'/'ops-v0.2.schema.json').read_text()))
        self.assertIn('slide',R.discovery()['operations']);self.assertIn('speed',R.discovery()['operations'])
        self.assertEqual(doctor.availability()['slide_edits']['health']['status'],'fixture-range-pass')
        call={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_apply_batch','arguments':{'edit':str(self.path),'batch':batch,'dry_run':True}}}
        child=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(call)+'\n',capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.work/'cache')))
        self.assertEqual(child.returncode,0,child.stderr);answer=json.loads(child.stdout)['result'];self.assertFalse(answer.get('isError'),answer)
        self.assertIn('slide',answer['content'][0]['text']);self.assertEqual(self.path.read_bytes(),self.raw)


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(SlideTests).run(result)
    return check('J2b2 slide: literal ranges, middle invariance, decoded pixels/PCM, later cuts, guards, CLI/MCP and undo',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or json.dumps(SlideTests.measurements))
