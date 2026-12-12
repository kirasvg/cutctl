"""Small J1 integration checks; full adversarial conformance lives in J4a."""
import copy
import json
from pathlib import Path
import subprocess
import unittest
from PIL import Image
import numpy as np
from .. import scratch, ops, diagnostics as D, entities, operation_registry as registry, runtime


def document():
    return {'canvas':{'width':160,'height':90,'fps':25},'profile':'neutral','shots':[
        {'id':'shot_a','name':'one','frames':25,'background':{'color':'#123456'},
         'layers':[{'id':'text_a','type':'text','text':'HI','font':'inter','fit':.5,'color':'#ffffff'},
                   {'id':'rect_a','type':'rect','size':[.2,.2],'color':'#112233'}],
         'fx':[{'id':'grade_a','type':'grade','exposure':1.1}]}]}


class J1Tests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-j1-');self.root=Path(self.temp.name).resolve();self.path=self.root/'edit.json'
        self.path.write_text(json.dumps(document(),indent=3)+' \n');self.raw=self.path.read_bytes()
    def tearDown(self):self.temp.cleanup()
    def batch(self,*items):return {'schema':registry.VERSION,'base_revision':D.digest(self.path.read_bytes()),'ops':list(items)}
    def test_ids_refusal_reports_current_revision_without_publishing(self):
        for flags in ([],['--base-revision','sha256:'+'0'*64]):
            result=subprocess.run(runtime.command()+['ids',str(self.path),'--write']+flags,capture_output=True,text=True)
            self.assertEqual(result.returncode,1,result.stdout+result.stderr)
            data=json.loads(result.stdout)
            self.assertEqual(data['document']['revision'],D.digest(self.raw))
            self.assertEqual(data['findings'][0]['code'],'revision.conflict')
            self.assertEqual(self.path.read_bytes(),self.raw)
            self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
    def test_staged_visual_batch_and_exact_undo(self):
        batch=self.batch({'op':'set','target':'text_a','field':'text','value':'NEW'},
            {'op':'insert','parent':'shot_a','collection':'layers','before':None,'operation_id':'insert_one','entity':{'id':'new_text','type':'text','text':'MORE'}},
            {'op':'move','target':'rect_a','before':'text_a'}, {'op':'remove','target':'new_text'})
        before={p.name:p.read_bytes() for p in self.root.iterdir()}
        result=ops.apply(self.path,batch,True)
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.root.iterdir()})
        self.assertEqual([e['id'] for e in result['document_preview']['shots'][0]['layers']],['rect_a','text_a'])
        self.assertEqual(result['document_preview']['shots'][0]['layers'][1]['text'],'NEW')
        self.assertEqual(len(result['changes']),4);self.assertFalse(result['temporal_effect']['duration_changed'])
        done=ops.apply(self.path,batch);self.assertEqual(done['document']['revision'],result['document']['revision'])
        ops.undo(self.path,D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),self.raw)
    def test_fx_migration_is_explicit_and_pixels_identical(self):
        from .. import spec, render
        d=document();d['shots'][0]['fx'][0].pop('id')
        d['shots'][0]['layers'][0]['fx']=[{'type':'grade','saturation':.5}]
        self.path.write_text(json.dumps(d));raw=self.path.read_bytes()
        before=render.run(spec.load(str(self.path)),str(self.root/'before'),stills=[0,12])
        a=ops.initialize(self.path);b=ops.initialize(self.path)
        self.assertEqual(a['added'],b['added']);self.assertEqual(len(a['added']),2);self.assertEqual(self.path.read_bytes(),raw)
        ops.initialize(self.path,True,D.digest(raw))
        after=render.run(spec.load(str(self.path)),str(self.root/'after'),stills=[0,12])
        for frame in (0,12):
            self.assertTrue(np.array_equal(np.array(Image.open(self.root/'before'/('frame_%05d.jpg'%frame))),np.array(Image.open(self.root/'after'/('frame_%05d.jpg'%frame)))))
        self.assertEqual(len([e for k,_,e in entities.walk(json.loads(self.path.read_bytes())) if k=='effect']),2)
    def test_non_temporal_rules_and_final_validation(self):
        for item in ({'op':'set','target':'shot_a','field':'frames','value':10},
                     {'op':'set','target':'grade_a','field':'exposure','value':True},
                     {'op':'set','target':'grade_a','field':'exposure','value':float('nan')},
                     {'op':'set','target':'text_a','field':'id','value':'changed'},
                     {'op':'move','target':'rect_a','before':'grade_a'},
                     {'op':'insert','parent':'shot_a','collection':'layers','before':None,'operation_id':'bad','entity':{'type':'text','text':'BAD','start':5}}):
            with self.assertRaises(ValueError):ops.apply(self.path,self.batch(item),True)
            self.assertEqual(self.path.read_bytes(),self.raw)
        d=document();d['shots'][0]['fx'][0]['exposure']={'from':1,'to':2};self.path.write_text(json.dumps(d))
        with self.assertRaisesRegex(ValueError,'animation'):ops.apply(self.path,self.batch({'op':'set','target':'grade_a','field':'exposure','value':1}),True)
        d=document();d['shots'][0]['frames']=0;self.path.write_text(json.dumps(d))
        with self.assertRaises(ops.Refused) as caught:ops.apply(self.path,self.batch({'op':'set','target':'text_a','field':'text','value':'REPAIR'}),True)
        self.assertEqual(caught.exception.code,'candidate.invalid')
    def test_deterministic_insert_and_retired_identity(self):
        item={'op':'insert','parent':'shot_a','collection':'fx','before':'grade_a','operation_id':'grade_insert','entity':{'type':'grade','contrast':1.2}}
        batch=self.batch(item);one=ops.apply(self.path,batch,True);two=ops.apply(self.path,batch,True)
        identity=one['changes'][0]['target'];self.assertEqual(identity,two['changes'][0]['target'])
        self.assertEqual(identity,registry.derive('effect','grade_insert','shot_a'))
        ops.apply(self.path,batch);ops.apply(self.path,self.batch({'op':'remove','target':identity}))
        item['operation_id']='different_request';item['entity']['id']=identity
        with self.assertRaisesRegex(ValueError,'retired'):ops.apply(self.path,self.batch(item),True)
    def test_generated_schema_capabilities_and_mcp(self):
        import jsonschema
        schema=registry.schema();jsonschema.Draft7Validator.check_schema(schema)
        self.assertEqual(schema,json.loads((runtime.ROOT/'schemas'/'ops-v0.2.schema.json').read_text()))
        self.assertEqual(ops.capabilities()['operation_profiles'][0],registry.discovery())
        batch=self.batch({'op':'set','target':'grade_a','field':'exposure','value':1.2});jsonschema.validate(batch,schema)
        messages=[{'jsonrpc':'2.0','id':1,'method':'tools/list'},
                  {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'studio_operation_schema','arguments':{}}},
                  {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'studio_apply_batch','arguments':{'edit':str(self.path),'batch':batch,'dry_run':True}}}]
        p=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input='\n'.join(map(json.dumps,messages))+'\n',capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stderr);answers=[json.loads(s)['result'] for s in p.stdout.splitlines()]
        tool=next(t for t in answers[0]['tools'] if t['name'].endswith('_apply_batch'))
        self.assertEqual(tool['inputSchema']['properties']['batch']['properties']['schema'],{'const':registry.VERSION})
        self.assertLess(len(json.dumps(tool)),4000)  # the full schema is served by operation_schema
        self.assertEqual(json.loads(answers[1]['content'][0]['text']),registry.discovery())
        self.assertFalse(answers[2]['isError'],answers[2]);self.assertEqual(self.path.read_bytes(),self.raw)
        self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(J1Tests).run(result)
    return check('J1 registry visual operations: staged batch, FX IDs, discovery, exact undo',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d integration tests passed'%result.testsRun)
