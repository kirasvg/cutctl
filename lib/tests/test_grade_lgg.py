"""Encoded LGG: independent scalar/pixel oracle, alpha, validation and normal entry points."""
import copy,json,math,os,subprocess,unittest
from pathlib import Path
import numpy as np
from PIL import Image
from .. import curves, doctor, fx, grading, render, runtime, schema, scratch, spec
from ..ease import Ctx


def chart():
    x=np.arange(256,dtype=np.uint8);image=np.zeros((160,256,3),np.uint8)
    image[:32]=x[None,:,None]
    for channel in range(3):image[32+channel*32:64+channel*32,:,channel]=x
    for i,color in enumerate(((0,0,0),(64,64,64),(128,128,128),(255,255,255),(255,0,0),(0,255,0),(0,0,255),(255,255,0))):image[128:,i*32:(i+1)*32]=color
    return image


def oracle(image,lift,gamma,gain):
    def triple(value):return [float(value)]*3 if np.isscalar(value) else list(map(float,value))
    lift,gamma,gain=map(triple,(lift,gamma,gain));out=np.array(image,dtype=np.float64,copy=True)
    for row in out.reshape(-1,out.shape[-1]):
        for j in range(3):
            x=min(1,max(0,row[j]));z=max(0,gain[j]*(x+lift[j]*(1-x)))
            row[j]=min(1,max(0,math.pow(z,1/gamma[j])))
    return out


class GradingTests(scratch.TestCase):
    measurements={}
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-k2a-');self.root=Path(self.tmp.name).resolve();self.path=self.root/'edit.json'
        self.picture=chart();Image.fromarray(self.picture).save(self.root/'chart.png')
        self.effect={'type':'grade_lgg','domain':grading.DOMAIN,'lift':[.04,-.03,.01],'gamma':[1.1,.9,1.2],'gain':[1.02,.98,1.06]}
    def tearDown(self):self.tmp.cleanup()
    def doc(self,effect=None):
        return {'canvas':{'width':256,'height':160,'fps':25},'profile':'neutral','sources':{'chart':'chart.png'},
                'shots':[{'name':'numeric grade chart','source':'chart','frames':8,'fx':[effect or self.effect]}]}
    def write(self,doc):self.path.write_text(json.dumps(doc,indent=2)+'\n')
    def cli(self,*args):
        p=subprocess.run(runtime.command()+list(args),capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')))
        self.assertEqual(p.returncode,0,p.stdout+p.stderr);return p
    def test_float_oracle_neutral_channel_alpha_clipping_and_no_mutation(self):
        random=np.random.RandomState(23);controls=([.1,-.1,.05],[2,.5,1.1],[1.2,.8,1])
        maximum=0
        for dtype,tolerance in ((np.float32,4e-7),(np.float64,2e-15)):
            image=random.uniform(-.5,1.5,(13,17,4)).astype(dtype);before=image.copy()
            actual=grading.lgg(image,*controls);expected=oracle(image,*controls)
            error=float(np.max(np.abs(actual-expected)));maximum=max(maximum,error);self.assertLess(error,tolerance)
            self.assertEqual(actual.dtype,image.dtype);self.assertEqual(actual[...,3].tobytes(),image[...,3].tobytes());self.assertEqual(image.tobytes(),before.tobytes())
            neutral=random.uniform(0,1,(9,16,4)).astype(dtype);self.assertEqual(grading.lgg(neutral).tobytes(),neutral.tobytes())
        self.assertTrue(np.array_equal(grading.lgg(np.array([[0,.25,1]],np.float32),gamma=2),[[0,.5,1]]))
        for kwargs in ({'gamma':0},{'gain':True},{'lift':[0,0]}, {'gamma':float('nan')}):
            with self.assertRaises(ValueError):grading.lgg(np.zeros((1,3),np.float32),**kwargs)
        with self.assertRaises(ValueError):grading.lgg(np.zeros((1,3),np.uint8))
        type(self).measurements['numeric_max_error']=maximum
    def test_schema_and_semantic_domain_shape_sparse_and_nested_refusals(self):
        import jsonschema
        self.assertEqual(schema.build(),json.loads((runtime.ROOT/'schemas'/'edit.schema.json').read_text()))
        # The installed older validator mishandles the root's relative $id when given a dict.
        # Use a local validation copy; all vocabulary exercised here is also in Draft 7.
        local_schema=copy.deepcopy(schema.build());local_schema.pop('$id',None)
        validator=jsonschema.Draft7Validator(local_schema);validator.validate(self.doc())
        invalid=[dict(self.effect,domain='linear'),dict(self.effect,gamma=[1,1]),dict(self.effect,gain=True),
                 dict(self.effect,gamma=0),dict(self.effect,lift={'from':0,'to':.1}),dict(self.effect,gamma=curves.constant(-1))]
        missing=dict(self.effect);missing.pop('domain');invalid.append(missing)
        hidden=curves.constant(1);hidden['curve']['keys']=[{'frame':0,'value':1},{'frame':1,'value':0},{'frame':7,'value':1}];invalid.append(dict(self.effect,gamma=[1,hidden,1]))
        for effect in invalid:
            self.assertFalse(validator.is_valid(self.doc(effect)))
            self.write(self.doc(effect));errors=spec.check(spec.load(str(self.path)))[0];self.assertTrue(errors,str(effect))
            child=subprocess.run(runtime.command()+['check',str(self.path),'--json'],capture_output=True,text=True)
            self.assertNotEqual(child.returncode,0);self.assertLess(len(child.stdout+child.stderr),50000)
        nested=self.doc();nested['shots'][0].pop('source');nested['shots'][0].pop('fx');nested['shots'][0]['background']={'color':'#000000'}
        nested['shots'][0]['layers']=[{'type':'panel','source':'chart','box':[0,0,1,1],'fx':[dict(self.effect,gamma=0)]}]
        self.write(nested);errors=spec.check(spec.load(str(self.path)))[0];self.assertTrue(any('gamma' in error for error in errors),errors)
    def test_actual_raw_identity_numeric_grade_and_effect_local_sparse_animation(self):
        original=self.picture.astype(np.float32)/255
        for effect in ({'type':'grade_lgg','domain':grading.DOMAIN},self.effect):
            self.write(self.doc(effect));edit=spec.load(str(self.path));self.assertFalse(spec.check(edit)[0])
            actual=next(render.shot_frames(edit['shots'][0],edit,256,160,0,str(self.root)))
            expected=oracle(original,effect.get('lift',0),effect.get('gamma',1),effect.get('gain',1));expected=np.uint8(np.clip(expected,0,1)*255+.5)
            self.assertLessEqual(int(np.abs(actual.astype(int)-expected.astype(int)).max()),1)
            if len(effect)==2:self.assertEqual(actual.tobytes(),self.picture.tobytes())
        gamma=curves.constant(1);gamma['curve']['keys']=[{'frame':0,'value':1},{'frame':3,'value':4}]
        effect={'type':'grade_lgg','domain':grading.DOMAIN,'gamma':gamma,'from_frame':2,'to_frame':6}
        self.write(self.doc(effect));edit=spec.load(str(self.path));self.assertFalse(spec.check(edit)[0])
        actual=list(render.shot_frames(edit['shots'][0],edit,256,160,0,str(self.root)))
        for i,image in enumerate(actual):
            expected=oracle(original,0,1+(i-2) if 2<=i<6 else 1,1);expected=np.uint8(expected*255+.5)
            self.assertLessEqual(int(np.abs(image.astype(int)-expected.astype(int)).max()),1)
    def test_cli_encoded_chart_confined_mcp_catalog_health_and_cube(self):
        self.write(self.doc());self.cli('check',str(self.path),'--json')
        output=self.root/'grade.mp4';self.cli('render',str(self.path),'--draft','--out',str(output),'--workers','1')
        raw=subprocess.run(['ffmpeg','-v','error','-i',str(output),'-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True).stdout
        images=np.frombuffer(raw,np.uint8).reshape(-1,160,256,3);self.assertEqual(len(images),8)
        expected=np.uint8(oracle(self.picture.astype(float)/255,self.effect['lift'],self.effect['gamma'],self.effect['gain'])*255+.5)
        mae=max(float(np.abs(image.astype(float)-expected).mean()) for image in images);self.assertLess(mae,3)
        type(self).measurements['encoded_worst_frame_mae']=mae
        call={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_check','arguments':{'edit':str(self.path),'json':True}}}
        child=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(call)+'\n',capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')))
        self.assertEqual(child.returncode,0,child.stderr);answer=json.loads(child.stdout)['result'];self.assertFalse(answer.get('isError'),answer)
        from .. import spec_catalog
        self.assertIn('grade_lgg',fx.PARAMS);self.assertEqual(spec_catalog.catalog()['encoded LGG grading']['domain'],grading.DOMAIN)
        self.assertEqual(doctor.availability()['encoded_lgg_grading']['health']['status'],'fixture-reference-pass')
        # Baking at frame 0 is the existing LUT contract; compare the lattice nodes themselves.
        cube=self.root/'lgg.cube';fx.write_cube(str(cube),[self.effect],size=5)
        table=np.array([[float(v) for v in line.split()] for line in cube.read_text().splitlines()[2:]])
        g=np.linspace(0,1,5);b,green,r=np.meshgrid(g,g,g,indexing='ij');lattice=np.stack([r,green,b],-1).reshape(-1,3)
        self.assertLess(float(np.abs(table-oracle(lattice,self.effect['lift'],self.effect['gamma'],self.effect['gain'])).max()),1e-6)
        for effect in (dict(self.effect,from_frame=0),dict(self.effect,gamma=curves.constant(1))):
            refused=self.root/'refused.cube'
            with self.assertRaisesRegex(ValueError,'static unwindowed'):fx.write_cube(str(refused),[effect],size=5)
            self.assertFalse(refused.exists())


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(GradingTests).run(result)
    return check('K2a encoded LGG: independent numeric/raw/encoded oracle, alpha/identity, bounds, CLI/MCP and LUT nodes',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or json.dumps(GradingTests.measurements))
