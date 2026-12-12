"""Monotone encoded curves: scalar oracle, rank/alpha, real frames and entry points."""
import copy,json,os,subprocess,unittest
from pathlib import Path
import numpy as np
from PIL import Image
from .. import doctor, fx, grading, render, runtime, schema, scratch, spec, spec_catalog
from .test_grade_lgg import chart


def sample(value,points):
    value=min(1.,max(0.,float(value)))
    for (x0,y0),(x1,y1) in zip(points,points[1:]):
        if value<=x1:return y0+(value-x0)/(x1-x0)*(y1-y0)
    return points[-1][1]


def oracle(image,effect):
    result=np.array(image,dtype=np.float64,copy=True)
    for row in result.reshape(-1,result.shape[-1]):
        for i,name in enumerate(('red','green','blue')):
            common=sample(row[i],effect.get('master',grading.IDENTITY))
            row[i]=sample(common,effect.get(name,grading.IDENTITY))
    return result


class ToneTests(scratch.TestCase):
    measurements={}
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-k2b-');self.root=Path(self.tmp.name).resolve();self.path=self.root/'edit.json';self.picture=chart()
        Image.fromarray(self.picture).save(self.root/'chart.png')
        self.effect={'type':'grade_curves','domain':grading.DOMAIN,'master':[[0,0],[.3,.15],[.7,.82],[1,1]],
                     'red':[[0,.02],[.5,.58],[1,1]],'blue':[[0,0],[.6,.5],[1,.95]]}
    def tearDown(self):self.tmp.cleanup()
    def doc(self,effect=None):
        return {'canvas':{'width':256,'height':160,'fps':25},'profile':'neutral','sources':{'chart':'chart.png'},
                'shots':[{'name':'tone curve chart','source':'chart','frames':8,'fx':[effect or self.effect]}]}
    def write(self,doc):self.path.write_text(json.dumps(doc,indent=2)+'\n')
    def cli(self,*args):
        child=subprocess.run(runtime.command()+list(args),capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')))
        self.assertEqual(child.returncode,0,child.stdout+child.stderr);return child
    def test_numeric_oracle_neutral_alpha_order_clipping_and_monotonicity(self):
        maximum=0;random=np.random.RandomState(27);controls={k:v for k,v in self.effect.items() if k in grading.CURVE_CHANNELS}
        for dtype,tolerance in ((np.float32,4e-8),(np.float64,1e-15)):
            image=random.uniform(-.2,1.2,(9,13,4)).astype(dtype);before=image.copy();actual=grading.tone(image,**controls);expected=oracle(image,self.effect)
            error=float(np.max(np.abs(actual-expected)));maximum=max(maximum,error);self.assertLess(error,tolerance)
            self.assertEqual(actual.dtype,image.dtype);self.assertEqual(actual[...,3].tobytes(),image[...,3].tobytes());self.assertEqual(image.tobytes(),before.tobytes())
            neutral=random.uniform(0,1,(8,16,4)).astype(dtype)
            self.assertEqual(grading.tone(neutral).tobytes(),neutral.tobytes())
            self.assertEqual(grading.tone(neutral,master=[[0,0],[.2,.2],[1,1]]).tobytes(),neutral.tobytes())
        ramp=np.repeat(np.linspace(0,1,8193,dtype=np.float32)[:,None],3,axis=1);graded=grading.tone(ramp,**controls)
        self.assertTrue(np.all(np.diff(graded,axis=0)>=0));self.assertTrue(np.isfinite(graded).all());self.assertGreaterEqual(graded.min(),0);self.assertLessEqual(graded.max(),1)
        probe=np.array([[.5,.5,.5]],np.float64);actual=grading.tone(probe,**controls)[0,0]
        reverse=sample(sample(.5,self.effect['red']),self.effect['master']);self.assertGreater(abs(actual-reverse),.01)
        self.assertAlmostEqual(graded[0,0],.02,places=6);self.assertAlmostEqual(graded[-1,2],.95,places=6)
        plateau=grading.tone(np.array([[.25,.5,.75]],np.float64),master=[[0,0],[.25,.4],[.75,.4],[1,1]])
        self.assertTrue(np.array_equal(plateau,np.full((1,3),.4)))
        type(self).measurements['numeric_max_error']=maximum
    def test_schema_knot_order_domain_static_and_nested_refusals(self):
        import jsonschema
        self.assertEqual(schema.build(),json.loads((runtime.ROOT/'schemas'/'edit.schema.json').read_text()))
        local=copy.deepcopy(schema.build());local.pop('$id',None);validator=jsonschema.Draft7Validator(local);validator.validate(self.doc())
        invalid=[dict(self.effect,master=[]),dict(self.effect,master=[[0,0],[0,.2],[1,1]]),dict(self.effect,master=[[0,0],[.7,.8],[.3,.9],[1,1]]),
                 dict(self.effect,master=[[0,0],[.5,.8],[1,.7]]),dict(self.effect,master=[[.1,0],[1,1]]),
                 dict(self.effect,master=[[0,0],[1,True]]),dict(self.effect,master=[[0,0],[1,float('nan')]]),
                 dict(self.effect,master=[[0,0],[1e-8,.5],[1,1]]),dict(self.effect,master={'curve':{}}),dict(self.effect,domain='linear')]
        missing=dict(self.effect);missing.pop('domain');invalid.append(missing)
        too_many=[[i/32,i/32] for i in range(33)];invalid.append(dict(self.effect,master=too_many))
        for effect in invalid:
            self.write(self.doc(effect));errors=spec.check(spec.load(str(self.path)))[0];self.assertTrue(errors,str(effect))
            child=subprocess.run(runtime.command()+['check',str(self.path),'--json'],capture_output=True,text=True)
            self.assertNotEqual(child.returncode,0);self.assertLess(len(child.stdout+child.stderr),50000)
        self.assertFalse(validator.is_valid(self.doc(missing)))
        nested=self.doc();shot=nested['shots'][0];shot.pop('source');shot.pop('fx');shot['background']={'color':'#000000'}
        shot['layers']=[{'type':'panel','source':'chart','box':[0,0,1,1],'fx':[dict(self.effect,blue=[[0,1],[1,0]])]}]
        self.write(nested);errors=spec.check(spec.load(str(self.path)))[0];self.assertTrue(any('blue' in error for error in errors),errors)
    def test_raw_neutral_and_master_rgb_windowed_frames(self):
        base=self.picture.astype(np.float32)/255
        for effect in ({'type':'grade_curves','domain':grading.DOMAIN},self.effect,dict(self.effect,from_frame=2,to_frame=6)):
            self.write(self.doc(effect));edit=spec.load(str(self.path));self.assertFalse(spec.check(edit)[0])
            frames=list(render.shot_frames(edit['shots'][0],edit,256,160,0,str(self.root)))
            for i,actual in enumerate(frames):
                controls=effect if effect.get('from_frame',0)<=i<effect.get('to_frame',8) else {}
                expected=np.uint8(oracle(base,controls)*255+.5)
                self.assertLessEqual(int(np.abs(actual.astype(int)-expected.astype(int)).max()),1)
                if len(effect)==2:self.assertEqual(actual.tobytes(),self.picture.tobytes())
    def test_cli_encoded_mcp_catalog_health_and_lut_nodes(self):
        self.write(self.doc());self.cli('check',str(self.path),'--json');output=self.root/'tone.mp4';self.cli('render',str(self.path),'--draft','--out',str(output),'--workers','1')
        raw=subprocess.run(['ffmpeg','-v','error','-i',str(output),'-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True).stdout
        frames=np.frombuffer(raw,np.uint8).reshape(-1,160,256,3);self.assertEqual(len(frames),8);expected=np.uint8(oracle(self.picture.astype(float)/255,self.effect)*255+.5)
        mae=max(float(np.abs(image.astype(float)-expected).mean()) for image in frames);self.assertLess(mae,3);type(self).measurements['encoded_worst_frame_mae']=mae
        call={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_check','arguments':{'edit':str(self.path),'json':True}}}
        child=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(call)+'\n',capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')))
        self.assertEqual(child.returncode,0,child.stderr);answer=json.loads(child.stdout)['result'];self.assertFalse(answer.get('isError'),answer)
        self.assertEqual(doctor.availability()['encoded_tone_curves']['health']['status'],'fixture-reference-pass');self.assertIn('encoded tone curves',spec_catalog.catalog())
        path=self.root/'tone.cube';self.cli('lut',str(self.path),'--shot','tone curve chart','--out',str(path),'--size','5')
        table=np.array([[float(v) for v in line.split()] for line in path.read_text().splitlines()[2:]])
        g=np.linspace(0,1,5);b,green,r=np.meshgrid(g,g,g,indexing='ij');lattice=np.stack([r,green,b],-1).reshape(-1,3)
        self.assertLess(float(np.abs(table-oracle(lattice,self.effect)).max()),1e-6)
        refused=self.root/'refused.cube'
        with self.assertRaisesRegex(ValueError,'unwindowed'):fx.write_cube(str(refused),[dict(self.effect,from_frame=0)],size=5)
        self.assertFalse(refused.exists())


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(ToneTests).run(result)
    return check('K2b tone curves: independent order/interior oracle, rank/alpha/identity, raw/encoded, bounds, CLI/MCP and LUT nodes',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or json.dumps(ToneTests.measurements))
