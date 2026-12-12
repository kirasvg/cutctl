"""Semantic wrappers exercise J1 publication, refusals, pixels and exact undo."""
import json,os,subprocess,unittest
from pathlib import Path
import numpy as np
from .. import curves, doctor, notes, ops, render, runtime, scratch, spec, diagnostics as D, operation_registry as R
from .test_visual_operations import document
from .test_operation_conformance import tree


class SemanticTests(scratch.TestCase):
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-j3c-');self.root=Path(self.tmp.name).resolve();self.path=self.root/'edit.json'
        self.raw=self.write(document())
    def tearDown(self):self.tmp.cleanup()
    def write(self,doc):
        self.path.write_text(json.dumps(doc,indent=3)+' \n');return self.path.read_bytes()
    def batch(self,*items):return {'schema':R.VERSION,'base_revision':D.digest(self.path.read_bytes()),'ops':list(items)}
    def text(self,**changes):return {'op':'text_edit','target':'text_a','changes':changes}
    def grade(self,**changes):return {'op':'grade_edit','target':'grade_a','changes':changes}
    def image(self,doc):
        edit=spec.load(str(self.path),document=doc)
        return next(render.shot_frames(edit['shots'][0],edit,160,90,0,str(self.root)))
    def test_multi_field_primitive_equivalence_pixels_receipts_and_exact_undo(self):
        items=[self.text(text='NEW',color='#ff4466',font='anton'),self.grade(exposure=1.4,contrast=1.2,warm=.02)]
        before=tree(self.root);preview=ops.apply(self.path,self.batch(*items),True)
        self.assertEqual(tree(self.root),before)
        primitive=[{'op':'set','target':item['target'],'field':field,'value':value} for item in items for field,value in item['changes'].items()]
        plain=ops.apply(self.path,self.batch(*primitive),True)['document_preview']
        self.assertEqual(preview['document_preview'],plain)
        expected=document();expected['shots'][0]['layers'][0].update(items[0]['changes']);expected['shots'][0]['fx'][0].update(items[1]['changes'])
        actual=self.image(preview['document_preview'])
        self.assertTrue(np.array_equal(actual,self.image(expected)));self.assertFalse(np.array_equal(actual,self.image(document())))
        receipt=ops.apply(self.path,self.batch(*items))
        self.assertEqual(receipt['document']['revision'],preview['document']['revision'])
        self.assertEqual(receipt['changes'][0]['changed_fields'],['color','font','text'])
        grade=receipt['changes'][1];self.assertEqual(grade['before_present'],{'contrast':False,'exposure':True,'warm':False})
        self.assertEqual(grade['before'],{'contrast':None,'exposure':1.1,'warm':None});self.assertEqual(grade['after'],items[1]['changes'])
        self.assertTrue(all(change['affected_shot']=='shot_a' for change in receipt['changes']))
        self.assertEqual(receipt['temporal_effect'],{'duration_changed':False,'source_maps_changed':False,'audio_changed':False})
        ops.undo(self.path,D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),self.raw)
    def test_schema_runtime_agreement_and_registered_profile_refusals(self):
        import jsonschema
        invalid=[self.text(),self.grade(),self.text(text=''),self.text(font='system-font'),self.text(color='red'),
                 self.text(fit=.9),self.grade(exposure=True),self.grade(gamma=.1),self.grade(warm=.2),
                 self.grade(exposure=float('nan')),self.grade(exposure=curves.constant(1)),self.grade(frames=10)]
        for item in invalid:
            with self.subTest(item=item):
                batch=self.batch(item);self.assertFalse(R.matches(batch,R.schema()))
                # JSON Schema does not define NaN; transport/runtime must reject it.
                if not any(isinstance(v,float) and np.isnan(v) for v in item['changes'].values()):
                    self.assertFalse(jsonschema.Draft7Validator(R.schema()).is_valid(batch))
                with self.assertRaises(ValueError):ops.apply(self.path,batch,True)
                self.assertEqual(self.path.read_bytes(),self.raw)
        for item in ({'op':'text_edit','target':'grade_a','changes':{'text':'X'}},
                     {'op':'grade_edit','target':'text_a','changes':{'exposure':1}},
                     {'op':'text_edit','target':'unknown','changes':{'text':'X'}}):
            self.assertTrue(R.matches(self.batch(item),R.schema()))
            with self.assertRaises(ValueError):ops.apply(self.path,self.batch(item),True)
        self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
    def test_late_compound_failure_is_atomic_for_field_and_batch(self):
        for animated in (curves.constant(1),{'from':1,'to':2}):
            doc=document();doc['shots'][0]['fx'][0]['exposure']=animated;raw=self.write(doc)
            with self.assertRaisesRegex(ValueError,'animation/compound'):
                ops.apply(self.path,self.batch(self.text(text='FIRST'),self.grade(contrast=1.2,exposure=1.5)))
            self.assertEqual(self.path.read_bytes(),raw);self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
        # Scalar wrappers can update an independent field without erasing the curve.
        preview=ops.apply(self.path,self.batch(self.grade(saturation=.8)),True)['document_preview']
        self.assertEqual(preview['shots'][0]['fx'][0]['exposure'],animated)
    def test_cas_keep_questions_and_invalid_whole_candidate(self):
        item=self.text(text='NEW');batch=self.batch(item);batch['base_revision']='sha256:'+'0'*64
        with self.assertRaises(ops.Refused) as caught:ops.apply(self.path,batch)
        self.assertEqual(caught.exception.code,'revision.conflict')
        store,_=notes.paths(self.path)
        for feedback in ({'notes':[{'status':'open','intent':'keep'}]},{'asks':[{'answer':None}]}):
            store.write_text(json.dumps(feedback))
            with self.assertRaises(ops.Refused):ops.apply(self.path,self.batch(item))
            self.assertEqual(self.path.read_bytes(),self.raw)
        store.unlink();doc=document();doc['shots'][0]['frames']=0;raw=self.write(doc)
        with self.assertRaises(ops.Refused) as caught:ops.apply(self.path,self.batch(item))
        self.assertEqual(caught.exception.code,'candidate.invalid');self.assertEqual(self.path.read_bytes(),raw)
        self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
    def test_discovery_health_cli_and_confined_mcp(self):
        import jsonschema
        self.assertEqual(R.schema(),json.loads((runtime.ROOT/'schemas'/'ops-v0.2.schema.json').read_text()))
        self.assertEqual({row['operation'] for row in R.discovery()['semantic_rules']},set(R.WRAPPERS))
        self.assertTrue(set(R.WRAPPERS)<={row['operation'] for row in R.capability_rows()})
        self.assertEqual(doctor.availability()['semantic_visual_edits']['health']['status'],'fixture-stage-pass')
        batch=self.batch(self.text(text='CLI',color='#ffcc88'),self.grade(saturation=.8));jsonschema.validate(batch,R.schema())
        payload=self.root/'batch.json';payload.write_text(json.dumps(batch));env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache'))
        child=subprocess.run(runtime.command()+['apply',str(self.path),str(payload)],capture_output=True,text=True,env=env)
        self.assertEqual(child.returncode,0,child.stdout+child.stderr);self.assertEqual(json.loads(child.stdout)['changes'][0]['op'],'text_edit')
        raw=self.path.read_bytes();batch=self.batch(self.grade(exposure=1.5))
        call={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_apply_batch','arguments':{'edit':str(self.path),'batch':batch,'dry_run':True}}}
        child=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(call)+'\n',capture_output=True,text=True,env=env)
        self.assertEqual(child.returncode,0,child.stderr);answer=json.loads(child.stdout)['result']
        self.assertFalse(answer.get('isError'),answer);self.assertIn('grade_edit',answer['content'][0]['text']);self.assertEqual(self.path.read_bytes(),raw)
        ops.undo(self.path,D.digest(raw));self.assertEqual(self.path.read_bytes(),self.raw)


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(SemanticTests).run(result)
    return check('J3c semantic text/grade: primitive and pixel parity, atomicity, protection, CLI/MCP and undo',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or '%d tests passed'%result.testsRun)
