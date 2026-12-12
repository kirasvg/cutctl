"""Sparse curves: independent time/value oracles and real interior-frame pixels."""
import copy,json,os,subprocess,unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image
from .. import curves, ease, fx, render, schema, spec, scratch, runtime, operation_registry as R
from ..spec_common import _check_step,_values


def curve(keys):return {'curve':{'version':1,'clock':'local_frame','keys':keys}}
def key(frame,value,interp='linear'):return {'frame':frame,'value':value,'interp':interp}
def context(frame,n=12,global_frame=100,fps=25):return ease.Ctx(frame,n,global_frame,fps,None,96,64,7)


class CurveTests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-j3a-');self.root=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def document(self,value):
        return {'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','sources':{},'shots':[{'name':'curve','frames':8,'background':{'color':'#406080'},'fx':[{'type':'grade','exposure':value}]}]}
    def test_independent_boundaries_linear_hold_local_clock_and_no_mutation(self):
        value=curve([key(2,10),key(6,18,'hold'),key(9,30)]);saved=copy.deepcopy(value)
        expected={-1:10,0:10,2:10,2.5:11,4:14,6:18,8.99:18,9:30,999:30}
        for frame,want in expected.items():
            self.assertEqual(ease.val(value,context(frame)),want)
            self.assertEqual(ease.val(value,context(frame,n=999,global_frame=-1000,fps=120)),want)
        self.assertEqual(value,saved)
        self.assertEqual(ease.val(value,context(np.int64(4))),14)
        self.assertEqual(ease.val(value,context(np.float64(2.5))),11)
        pair=[curve([key(0,0),key(4,1)]),curve([key(0,2),key(8,4)])]
        self.assertEqual(ease.val(pair,context(2)),[.5,2.5])
    def test_constants_and_legacy_evaluation_are_identical(self):
        for value in (-1e12,-2,.1,0,1e12):
            constant=curves.constant(value,7)
            for frame in (-20,0,7,100):self.assertEqual(ease.val(value,context(frame)),ease.val(constant,context(frame)))
            self.assertEqual(curves.collapse(constant),value)
        value=curve([key(0,2,'hold'),key(20,2)]);self.assertEqual(curves.collapse(value),2)
        with self.assertRaises(curves.Invalid):curves.collapse(curve([key(0,1),key(2,2)]))
        sparse=curve([key(0,.5),key(7,1.5)])
        old={'from':.5,'to':1.5,'over':7}
        for frame in range(-2,14):self.assertEqual(ease.val(sparse,context(frame)),ease.val(old,context(frame)))
        self.assertEqual(ease.val({'base':2,'wave':1,'period':4},context(1)),3)
        self.assertEqual(ease.val({'base':2,'hit':3,'decay':1},context(0)),5)
    def test_malformed_nonfinite_discrete_duplicates_and_hybrids_refuse(self):
        valid=curve([key(0,1),key(3,2)])
        invalid=[{},dict(valid,base=3),dict(valid,audio='score'),{'curve':None}]
        for changes in ({'version':2},{'version':True},{'clock':'seconds'},{'keys':[]},{'extra':1},{'keys':[key(2,1),key(2,2)]},{'keys':[key(2,1),key(1,2)]},{'keys':[key(0,1)]*257}):
            row=copy.deepcopy(valid);row['curve'].update(changes);invalid.append(row)
        for frame in (-1,True,.5,10_000_001):invalid.append(curve([key(frame,1)]))
        for value in (True,None,'red',[1,2],{},float('nan'),float('inf'),10**1000):invalid.append(curve([key(0,value)]))
        for interp in ('bezier',None,[],{}):invalid.append(curve([key(0,1,interp)]))
        for value in invalid:
            with self.subTest(value=str(value)[:90]),self.assertRaises(curves.Invalid):curves.validate(value)
        for value in invalid[1:]:
            if 'curve' in value:
                errors=[];_values({'amount':value},'fixture',errors.append);self.assertTrue(errors)
        for frame in (True,float('nan'),float('inf'),'0'):
            with self.assertRaises(curves.Invalid):curves.evaluate(valid,frame)
    def test_internal_knots_and_hold_predecessors_are_not_skipped(self):
        value=curve([key(0,1),key(1,.5),key(2,1),key(7,1)])
        errors=[];_check_step({'step':value},context(0,n=8),'fixture',errors.append)
        self.assertTrue(errors,'invalid middle key must not hide behind 0/middle/end')
        held=curve([key(0,1,'hold'),key(3,2),key(7,3)])
        self.assertTrue({0,2,3,4,6,7}<=set(curves.sample_frames(held,8)))
        self.assertEqual(curves.sample_frames({'base':2,'wave':1},8),{0,4,7})
    def test_actual_rendered_interior_pixels_and_effect_local_time(self):
        sparse=curve([key(0,.5),key(3,1.5),key(7,.5)])
        doc=self.document(sparse);edit=spec.load(str(self.root/'edit.json'),document=doc)
        self.assertFalse(spec.check(edit)[0]);frames=list(render.shot_frames(edit['shots'][0],edit,96,64,0,str(self.root)))
        factors=[.5,.5+1/3,.5+2/3,1.5,1.25,1,.75,.5]
        # Independent per-frame numeric effects are the rendering reference.
        for i,(frame,factor) in enumerate(zip(frames,factors)):
            reference=self.document(factor);e=spec.load(str(self.root/'reference.json'),document=reference)
            expected=next(render.shot_frames(e['shots'][0],e,96,64,0,str(self.root)))
            self.assertTrue(np.array_equal(frame,expected),'interior frame %d'%i)
        plate=np.full((64,96,3),.2,np.float32)
        moving={'type':'grade','from_frame':3,'to_frame':8,'exposure':curve([key(0,1),key(4,2)])}
        self.assertTrue(np.array_equal(fx.apply([moving],plate.copy(),context(5),{}),fx.apply([{'type':'grade','exposure':1.5}],plate.copy(),context(5),{})))
    def test_generic_set_cannot_create_or_erase_curves_and_refusals_do_not_write(self):
        from .. import ops, diagnostics as D
        from .test_visual_operations import document
        doc=document();path=self.root/'guarded.json';value=curve([key(0,1),key(5,2)])
        path.write_text(json.dumps(doc));raw=path.read_bytes()
        batch={'schema':R.VERSION,'base_revision':D.digest(raw),'ops':[{'op':'set','target':'grade_a','field':'exposure','value':value}]}
        with self.assertRaises(ValueError):ops.apply(path,batch,True)
        self.assertEqual(path.read_bytes(),raw);self.assertFalse(Path(str(path)+'.history.jsonl').exists())
        doc['shots'][0]['fx'][0]['exposure']=value;path.write_text(json.dumps(doc));raw=path.read_bytes()
        batch.update(base_revision=D.digest(raw));batch['ops'][0]['value']=1
        with self.assertRaisesRegex(ValueError,'animation|compound'):ops.apply(path,batch,True)
        self.assertEqual(path.read_bytes(),raw);self.assertFalse(Path(str(path)+'.history.jsonl').exists())

    def test_schema_cli_confined_mcp(self):
        import jsonschema
        sparse=curve([key(0,.5),key(3,1.5),key(7,.5)])
        jsonschema.validate(sparse,schema.build()['$defs']['value'],resolver=jsonschema.RefResolver.from_schema(schema.build()))
        for invalid in (dict(sparse,base=1),curve([key(0,'red')])):
            with self.assertRaises(jsonschema.ValidationError):jsonschema.validate(invalid,curves.schema())
        edit=self.root/'edit.json';edit.write_text(json.dumps(self.document(sparse)))
        env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache'))
        result=subprocess.run(runtime.command()+['check',str(edit)],capture_output=True,text=True,env=env);self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        result=subprocess.run(runtime.command()+['render',str(edit),'--draft','--stills','0,1,3,6,7','--out',str(self.root/'stills')],capture_output=True,text=True,env=env)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertEqual(len(json.loads(result.stdout)['stills']),5)
        request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_render','arguments':{'edit':str(edit),'out':str(self.root/'mcp-stills'),'stills':'1,3,6','draft':True}}}
        result=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(request)+'\n',capture_output=True,text=True,env=env)
        answer=json.loads(result.stdout)['result'];self.assertFalse(answer.get('isError'),answer)
        self.assertEqual(curves.health()['status'],'fixture-evaluator-pass')


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(CurveTests).run(result)
    return check('J3a sparse curves: numeric/time/interior-pixel oracles, schema and CLI/MCP',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or '%d tests passed'%result.testsRun)
