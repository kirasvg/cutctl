"""Guarded grade keyframes: true transaction/undo paths and interior pixels."""
import copy,json,os,subprocess,unittest
from pathlib import Path
import numpy as np
from .. import curves, diagnostics as D, keyframes, notes, ops, render, runtime, scratch, spec, operation_registry as R
from .test_visual_operations import document
from .test_operation_conformance import tree


class KeyframeTests(scratch.TestCase):
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-j3b-');self.root=Path(self.tmp.name).resolve();self.path=self.root/'edit.json'
        self.path.write_text(json.dumps(document(),indent=3)+' \n');self.raw=self.path.read_bytes()
    def tearDown(self):self.tmp.cleanup()
    def op(self,name,**kwargs):return {'op':name,'target':'grade_a','field':'exposure',**kwargs}
    def batch(self,*items):return {'schema':R.VERSION,'base_revision':D.digest(self.path.read_bytes()),'ops':list(items)}
    def preview(self,*items):return ops.apply(self.path,self.batch(*items),True)['document_preview']['shots'][0]['fx'][0]
    def write(self,doc):self.path.write_text(json.dumps(doc,indent=3)+' \n');return self.path.read_bytes()
    def image(self,doc,index):
        edit=spec.load(str(self.path),document=doc)
        for i,frame in enumerate(render.shot_frames(edit['shots'][0],edit,160,90,0,str(self.root))):
            if i==index:return frame
    def test_add_move_update_remove_collapse_and_exact_multilevel_undo(self):
        before=tree(self.root);preview=ops.apply(self.path,self.batch(self.op('keyframe_add',frame=5,value=2,interp='hold')),True)
        self.assertEqual(tree(self.root),before);self.assertEqual(preview['temporal_effect'],{'duration_changed':False,'source_maps_changed':False,'audio_changed':False})
        first=ops.apply(self.path,self.batch(self.op('keyframe_add',frame=5,value=2,interp='hold')))
        state1=self.path.read_bytes();doc1=json.loads(state1);value=doc1['shots'][0]['fx'][0]['exposure']
        self.assertEqual(value['curve']['keys'][0],{'frame':0,'value':1.1});self.assertEqual(first['changes'][0]['affected_local_frames'],[0,25])
        reference=document();reference['shots'][0]['fx'][0]['exposure']=1.46
        self.assertTrue(np.array_equal(self.image(doc1,2),self.image(reference,0)))
        ops.apply(self.path,self.batch(self.op('keyframe_move',frame=5,to_frame=10)))
        state2=self.path.read_bytes();doc2=json.loads(state2);moved=doc2['shots'][0]['fx'][0]['exposure']['curve']['keys'][1]
        self.assertEqual(moved,{'frame':10,'value':2,'interp':'hold'})
        self.assertFalse(np.array_equal(self.image(doc1,2),self.image(doc2,2)))
        reference['shots'][0]['fx'][0]['exposure']=1.28
        self.assertTrue(np.array_equal(self.image(doc2,2),self.image(reference,0)))
        ops.apply(self.path,self.batch(self.op('keyframe_update',frame=10,value=1.8),self.op('keyframe_remove',frame=0),self.op('curve_collapse')))
        self.assertEqual(json.loads(self.path.read_bytes())['shots'][0]['fx'][0]['exposure'],1.8)
        for expected in (state2,state1,self.raw):
            ops.undo(self.path,D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),expected)
    def test_registered_defaults_and_zero_frame_scalar_conversion(self):
        choices={'exposure':2,'contrast':1.2,'saturation':.8,'gamma':1.5,'warm':.05,'teal':-.05}
        for field,value in choices.items():
            with self.subTest(field=field):
                doc=document();doc['shots'][0]['fx'][0].pop(field,None);raw=self.write(doc)
                result=ops.apply(self.path,self.batch(self.op('keyframe_add',field=field,frame=4,value=value)),True)
                keys=result['document_preview']['shots'][0]['fx'][0][field]['curve']['keys']
                self.assertEqual(keys[0],{'frame':0,'value':keyframes.DEFAULTS[field]});self.assertFalse(result['changes'][0]['before_present']);self.assertEqual(self.path.read_bytes(),raw)
                self.assertTrue(np.array_equal(self.image(doc,0),self.image(result['document_preview'],0)))
        self.write(document());effect=self.preview(self.op('keyframe_add',frame=0,value=2))
        self.assertEqual(effect['exposure']['curve']['keys'],[{'frame':0,'value':2,'interp':'linear'}])
    def test_collisions_missing_last_key_domains_and_procedural_refusals(self):
        constant=curves.constant(1)
        animated={'curve':{'version':1,'clock':'local_frame','keys':[{'frame':0,'value':1,'interp':'hold'},{'frame':5,'value':2}]}}
        cases=[(animated,self.op('keyframe_add',frame=5,value=2)),(animated,self.op('keyframe_move',frame=5,to_frame=0)),
               (animated,self.op('keyframe_move',frame=4,to_frame=6)),(animated,self.op('keyframe_update',frame=3,value=2)),
               (animated,self.op('curve_collapse')),(constant,self.op('keyframe_remove',frame=0)),
               ({'from':1,'to':2},self.op('keyframe_add',frame=3,value=2)),
               (1,self.op('keyframe_add',frame=25,value=2)),(1,self.op('keyframe_add',frame=-1,value=2)),
               (1,self.op('keyframe_add',frame=2,value=True)),(1,self.op('keyframe_add',frame=2,value=5)),
               (1,self.op('keyframe_add',frame=2,value=float('nan')))]
        for value,item in cases:
            with self.subTest(item=item):
                doc=document();doc['shots'][0]['fx'][0]['exposure']=value;raw=self.write(doc)
                with self.assertRaises(ValueError):ops.apply(self.path,self.batch(item),True)
                self.assertEqual(self.path.read_bytes(),raw);self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
    def test_target_clock_profile_and_whole_curve_range_refusals(self):
        cases=[]
        timed=document();timed['shots'][0]['fx'][0]['from_frame']=0;cases.append((timed,self.op('keyframe_add',frame=4,value=2)))
        beats=document();beats['bpm']=120;beats['shots'][0].pop('frames');beats['shots'][0]['beats']=2;cases.append((beats,self.op('keyframe_add',frame=4,value=2)))
        nested=document();nested['shots'][0]['layers'][0]['fx']=[{'id':'nested_grade','type':'grade'}];cases.append((nested,self.op('keyframe_add',target='nested_grade',frame=4,value=2)))
        cases.append((document(),self.op('keyframe_add',target='text_a',frame=4,value=2)))
        cases.append((document(),self.op('keyframe_add',field='frames',frame=4,value=2)))
        bad=document();bad['shots'][0]['fx'][0]['gamma']={'curve':{'version':1,'clock':'local_frame','keys':[{'frame':0,'value':1},{'frame':2,'value':.1},{'frame':24,'value':1}]}};cases.append((bad,self.op('keyframe_add',field='gamma',frame=4,value=1)))
        for doc,item in cases:
            raw=self.write(doc)
            with self.assertRaises(ValueError):ops.apply(self.path,self.batch(item),True)
            self.assertEqual(self.path.read_bytes(),raw)
        # Update preserves an authored hold unless explicitly changed.
        doc=document();doc['shots'][0]['fx'][0]['exposure']=curves.constant(1);doc['shots'][0]['fx'][0]['exposure']['curve']['keys'][0]['interp']='hold';self.write(doc)
        value=self.preview(self.op('keyframe_update',frame=0,value=2))['exposure']
        self.assertEqual(value['curve']['keys'][0]['interp'],'hold')
    def test_cas_keep_question_and_atomic_failure_do_not_publish(self):
        item=self.op('keyframe_add',frame=5,value=2)
        batch=self.batch(item);batch['base_revision']='sha256:'+'0'*64
        with self.assertRaises(ops.Refused) as caught:ops.apply(self.path,batch)
        self.assertEqual(caught.exception.code,'revision.conflict');self.assertEqual(self.path.read_bytes(),self.raw)
        store,_=notes.paths(self.path)
        for feedback in ({'notes':[{'status':'open','intent':'keep'}]},{'asks':[{'answer':None}]}):
            store.write_text(json.dumps(feedback))
            with self.assertRaises(ops.Refused):ops.apply(self.path,self.batch(item))
            self.assertEqual(self.path.read_bytes(),self.raw)
        store.unlink()
        with self.assertRaises(ValueError):ops.apply(self.path,self.batch(item,item))
        self.assertEqual(self.path.read_bytes(),self.raw);self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
    def test_cli_confined_mcp_schema_and_discovery(self):
        import jsonschema
        item=self.op('keyframe_add',frame=5,value=2)
        request=self.batch(item);jsonschema.validate(request,R.schema())
        self.assertEqual(set(R.FIELDS[('effect','grade')]),set(keyframes.DEFAULTS))
        self.assertTrue(set(keyframes.NAMES)<=set(R.discovery()['operations']));self.assertEqual(R.schema(),json.loads((runtime.ROOT/'schemas'/'ops-v0.2.schema.json').read_text()))
        payload=self.root/'batch.json';payload.write_text(json.dumps(request))
        env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache'))
        child=subprocess.run(runtime.command()+['apply',str(self.path),str(payload)],capture_output=True,text=True,env=env)
        self.assertEqual(child.returncode,0,child.stdout+child.stderr);self.assertEqual(json.loads(child.stdout)['changes'][0]['op'],'keyframe_add')
        raw=self.path.read_bytes();batch=self.batch(self.op('keyframe_update',frame=5,value=1.5))
        call={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_apply_batch','arguments':{'edit':str(self.path),'batch':batch,'dry_run':True}}}
        child=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(call)+'\n',capture_output=True,text=True,env=env)
        answer=json.loads(child.stdout)['result'];self.assertFalse(answer.get('isError'),answer);self.assertIn('keyframe_update',answer['content'][0]['text']);self.assertEqual(self.path.read_bytes(),raw)
        ops.undo(self.path,D.digest(raw));self.assertEqual(self.path.read_bytes(),self.raw)


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(KeyframeTests).run(result)
    return check('J3b guarded grade keys: range/clock/profile, pixels, CAS/KEEP/atomicity and undo',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or '%d tests passed'%result.testsRun)
