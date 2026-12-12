"""Incoming dissolve: independently decoded pixels/PCM, handles and guarded undo."""
import copy,json,os,subprocess,unittest,wave
from pathlib import Path
from unittest.mock import patch
import numpy as np
from .. import boundary_edits as B, doctor, editorial, notes, ops, render, runtime, scratch, spec, diagnostics as D, operation_registry as R
from .test_plain_cuts import make_source,doc,request
from .test_operation_conformance import tree


class BoundaryTests(scratch.TestCase):
    measurements={}
    @classmethod
    def setUpClass(cls):
        cls._scratch_failed=False;cls.shared=scratch.TemporaryDirectory(owner=cls,prefix='studio-j3d-source-');cls.root=Path(cls.shared.name).resolve()
        cls.source,_=make_source(cls.root,25)
        raw=subprocess.run(['ffmpeg','-v','error','-i',str(cls.source),'-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True).stdout
        cls.decoded=np.frombuffer(raw,np.uint8).reshape(-1,64,96,3)
    @classmethod
    def tearDownClass(cls):cls.shared.cleanup()
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(dir=self.root,prefix='case-');self.work=Path(self.tmp.name);self.path=self.work/'edit.json';self.raw=self.write(doc(self.source))
    def tearDown(self):self.tmp.cleanup()
    def write(self,value):self.path.write_text(json.dumps(value,indent=3)+' \n');return self.path.read_bytes()
    def op(self,n=4,**kwargs):return {'op':'transition_edit','target':'shot_b','previous':'shot_a','transition':None if n is None else {'type':'dissolve','frames':n},**kwargs}
    def apply(self,*items,dry=False):return ops.apply(self.path,request(self.path,list(items)),dry)
    def cli(self,*args):
        result=subprocess.run(runtime.command()+list(args),capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr);return result
    def images(self,value):
        edit=spec.load(str(self.path),document=value)
        return [frame for _,_,frame in render.stream(edit,96,64,[0,10],[0,1],str(self.work),{})]
    def reference(self,n):
        frames=list(self.decoded[5:15].copy())+list(self.decoded[25:40].copy())
        for i in range(n):
            p=(i+1)/(n+1);a=self.decoded[15+i].astype(np.float64);b=self.decoded[25+i].astype(np.float64)
            frames[10+i]=np.floor(a*(1-p)+b*p+.5).astype(np.uint8)
        return frames
    def test_add_replace_remove_exact_boundary_pixels_duration_pcm_and_undo(self):
        base=doc(self.source);before=tree(self.work);preview=self.apply(self.op(),dry=True)
        self.assertEqual(tree(self.work),before);self.assertEqual(preview['temporal_effect'],{'duration_changed':False,'source_maps_changed':True,'audio_changed':False})
        receipt=self.apply(self.op());state1=self.path.read_bytes();change=receipt['changes'][0]
        self.assertEqual(change['affected_shots'],['shot_a','shot_b']);self.assertEqual(change['affected_timeline_frames'],[10,14])
        self.assertEqual(change['after_composites'][0]['outgoing_source']['frames'],[15,19])
        errors=[]
        for n in (4,6):
            if n==6:self.apply(self.op(n))
            actual=self.images(json.loads(self.path.read_bytes()));expected=self.reference(n)
            self.assertEqual(len(actual),25)
            maximum=max(int(np.abs(a.astype(int)-b.astype(int)).max()) for a,b in zip(actual,expected));errors.append(maximum)
            self.assertLessEqual(maximum,1)  # float32 renderer versus independent float64 arithmetic
            self.assertTrue(np.array_equal(actual[9],self.decoded[14]));self.assertTrue(np.array_equal(actual[10+n],self.decoded[25+n]))
        state2=self.path.read_bytes();self.apply(self.op(None));state3=self.path.read_bytes()
        self.assertNotIn('transition',json.loads(state3)['shots'][1]);self.assertTrue(all(np.array_equal(a,b) for a,b in zip(self.images(json.loads(state3)),self.reference(0))))
        for expected in (state2,state1,self.raw):ops.undo(self.path,D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),expected)
        # Normal CLI encodes: output length stays 25 frames and the unextended cut audio is byte-identical.
        plain=self.work/'plain.mp4';self.cli('render',str(self.path),'--draft','--out',str(plain),'--workers','1')
        self.apply(self.op());blended=self.work/'blend.mp4';self.cli('render',str(self.path),'--draft','--out',str(blended),'--workers','1')
        pcm=[]
        for path in (plain,blended):
            with wave.open(str(path.with_name(path.stem+'_stems')/'location.wav'),'rb') as f:
                self.assertEqual(f.getnframes(),48000);pcm.append(f.readframes(f.getnframes()))
            decoded=subprocess.run(['ffmpeg','-v','error','-i',str(path),'-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True).stdout
            self.assertEqual(len(decoded)//(96*64*3),25)
            if path==blended:
                frames=np.frombuffer(decoded,np.uint8).reshape(-1,64,96,3)
                encoded_mae=max(float(np.abs(a.astype(float)-b.astype(float)).mean()) for a,b in zip(frames,self.reference(4)))
                self.assertLess(encoded_mae,3)
        self.assertEqual(pcm[0],pcm[1]);type(self).measurements={'raw_max_error':max(errors),'encoded_max_frame_mae':encoded_mae,'output_frames':25,'location_pcm_equal':True,'samples':48000}
    def test_profile_schema_handles_and_adjacency_refuse_without_writes(self):
        import jsonschema
        for n in (0,49,True,1.5):
            batch=request(self.path,[self.op(n)]);self.assertFalse(R.matches(batch,R.schema()));self.assertFalse(jsonschema.Draft7Validator(R.schema()).is_valid(batch))
        cases=[(doc(self.source),self.op(16)),(doc(self.source),self.op(previous='missing')),
               (doc(self.source),self.op(target='shot_a',previous='shot_b')),(doc(self.source),self.op(None))]
        for transition in ({'type':'wipe','frames':4},{'type':'dissolve'},{'type':'dissolve','frames':4,'ease':'linear'},None):
            value=doc(self.source);value['shots'][1]['transition']=transition;cases.append((value,self.op(None)))
        for key,value in (('layers',[]),('speed',{'from':1,'to':2}),('transition',{'type':'dissolve','frames':4})):
            document=doc(self.source);document['shots'][0][key]=value;cases.append((document,self.op()))
        handles=doc(self.source);handles['shots'][0]['in_s']=50/25;cases.append((handles,self.op(1)))
        for document,item in cases:
            self.write(document);before=tree(self.work)
            with self.assertRaises(ValueError):self.apply(item,dry=True)
            self.assertEqual(tree(self.work),before)
        # Pure contract working-set bound, independent of a decoder or available disk.
        model={'canvas':{'width':8192,'height':8192},'shots':[{'id':'a','frames':10,'start':0,'source':{'path':'x','frames':100}},
              {'id':'b','frames':10,'start':20,'source':{'path':'x','frames':100}}]}
        with self.assertRaisesRegex(ValueError,'256 MiB'):B.schedule(model,{'shots':[{}, {'transition':{'type':'dissolve','frames':4}}]})
    def test_cas_protections_atomicity_and_source_conflict(self):
        batch=request(self.path,[self.op()]);batch['base_revision']='sha256:'+'0'*64
        with self.assertRaises(ops.Refused):ops.apply(self.path,batch)
        store,_=notes.paths(self.path)
        for feedback in ({'notes':[{'status':'open','intent':'keep'}]},{'asks':[{'answer':None}]},{'notes':[{'status':'resolved','anchor':{'shot_id':'shot_a'}}]}):
            store.write_text(json.dumps(feedback))
            with self.assertRaises(ops.Refused):self.apply(self.op())
            self.assertEqual(self.path.read_bytes(),self.raw)
        store.unlink()
        with self.assertRaises(ValueError):self.apply(self.op(),self.op(previous='stale'))
        with self.assertRaises(ValueError):self.apply(self.op(),{'op':'slip','target':'shot_a','delta':{'value':1,'rate':{'num':25,'den':1}}})
        with self.assertRaises(ValueError):self.apply(self.op(),{'op':'grade_edit','target':'x','changes':{'exposure':1}})
        (self.work/'brief.json').write_text('{}')
        with self.assertRaises(ValueError):self.apply(self.op(),dry=True)
        (self.work/'brief.json').unlink();self.assertEqual(self.path.read_bytes(),self.raw)
        source=self.work/'own.mov';source.write_bytes(self.source.read_bytes());value=doc(source);raw=self.write(value)
        verify=editorial.verify_sources
        def changed(changes):
            with source.open('ab') as f:f.write(b'changed')
            verify(changes)
        with patch.object(editorial,'verify_sources',side_effect=changed):
            with self.assertRaises(ops.Refused) as caught:self.apply(self.op())
        self.assertEqual(caught.exception.code,'source.conflict');self.assertEqual(self.path.read_bytes(),raw)
        self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
    def test_schema_discovery_health_cli_and_confined_mcp(self):
        import jsonschema
        batch=request(self.path,[self.op()]);jsonschema.validate(batch,R.schema())
        self.assertEqual(R.schema(),json.loads((runtime.ROOT/'schemas'/'ops-v0.2.schema.json').read_text()))
        self.assertIn('transition_edit',R.discovery()['operations']);self.assertIn('transition_conditions',R.discovery())
        self.assertEqual(doctor.availability()['dissolve_boundary_edits']['health']['status'],'fixture-contract-pass')
        payload=self.work/'batch.json';payload.write_text(json.dumps(batch));self.cli('apply',str(self.path),str(payload))
        raw=self.path.read_bytes();batch=request(self.path,[self.op(None)])
        call={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_apply_batch','arguments':{'edit':str(self.path),'batch':batch,'dry_run':True}}}
        child=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(call)+'\n',capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.work/'cache')))
        self.assertEqual(child.returncode,0,child.stderr);answer=json.loads(child.stdout)['result'];self.assertFalse(answer.get('isError'),answer)
        self.assertIn('transition_edit',answer['content'][0]['text']);self.assertEqual(self.path.read_bytes(),raw)
        ops.undo(self.path,D.digest(raw));self.assertEqual(self.path.read_bytes(),self.raw)


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(BoundaryTests).run(result)
    return check('J3d dissolve boundary: decoded pixels/PCM, handles, protection, CLI/MCP and exact undo',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or json.dumps(BoundaryTests.measurements))
