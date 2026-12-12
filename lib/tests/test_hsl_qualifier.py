"""HSL colour qualifier: independent colorsys/mask/blend oracle and real previews."""
import colorsys,copy,json,os,subprocess,unittest
from pathlib import Path
import numpy as np
from PIL import Image
from .. import doctor, fx, grading, qualifier, render, runtime, schema, scratch, spec, spec_catalog
from .test_grade_lgg import oracle as lgg_oracle


def wheel_chart():
    picture=np.zeros((160,256,3),np.uint8)
    for row,(light,sat) in enumerate(((.5,1),(.5,.5),(.25,1),(.75,1))):
        for x in range(256):picture[row*32:(row+1)*32,x]=np.uint8(np.array(colorsys.hls_to_rgb(x/256,light,sat))*255+.5)
    picture[128:]=np.arange(256,dtype=np.uint8)[None,:,None]
    return picture


def step(value):
    t=min(1.,max(0.,value));return t*t*(3-2*t)


def scalar_mask(rgb,selection):
    rgb=list(map(float,np.clip(rgb,0,1)));h,l,s=colorsys.rgb_to_hls(*rgb);chroma=max(rgb)-min(rgb)
    if chroma<=1e-12:h=s=0.
    result=1.
    for name,p in selection.items():
        if name=='hue':
            if chroma<=1e-12:return 0.
            distance=min(abs(h-p['center'])%1,1-abs(h-p['center'])%1)
            result*=float(distance<=p['radius']) if p['softness']==0 else 1-step((distance-p['radius'])/p['softness'])
        else:
            v=s if name=='saturation' else l
            result*=float(p['min']<=v<=p['max']) if p['softness']==0 else step((v-p['min']+p['softness'])/p['softness'])*step((p['max']+p['softness']-v)/p['softness'])
    return result


def oracle(image,effect):
    base=np.clip(np.asarray(image,np.float64)[...,:3],0,1);amount=np.array([scalar_mask(row,effect['qualifier']) for row in base.reshape(-1,3)]).reshape(base.shape[:-1])
    adjusted=lgg_oracle(image,effect.get('lift',0),effect.get('gamma',1),effect.get('gain',1));out=np.array(image,np.float64,copy=True)
    out[...,:3]=amount[...,None] if effect.get('mode')=='matte' else base+(adjusted[...,:3]-base)*amount[...,None]
    return out


class QualifierTests(scratch.TestCase):
    measurements={}
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-k2c-');self.root=Path(self.tmp.name).resolve();self.path=self.root/'edit.json';self.picture=wheel_chart()
        Image.fromarray(self.picture).save(self.root/'wheel.png')
        self.effect={'type':'grade_hsl','domain':grading.DOMAIN,'qualifier':{'hue':{'center':.97,'radius':.08,'softness':.05},
             'saturation':{'min':.2,'max':1,'softness':.1},'lightness':{'min':.2,'max':.8,'softness':.1}},'gamma':[1.2,1.1,1.],'gain':[1.03,1.,1.]}
    def tearDown(self):self.tmp.cleanup()
    def doc(self,effect=None):
        return {'canvas':{'width':256,'height':160,'fps':25},'profile':'neutral','sources':{'wheel':'wheel.png'},
                'shots':[{'name':'colour qualifier chart','source':'wheel','frames':8,'fx':[effect or self.effect]}]}
    def write(self,doc):self.path.write_text(json.dumps(doc,indent=2)+'\n')
    def cli(self,*args):
        child=subprocess.run(runtime.command()+list(args),capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')))
        self.assertEqual(child.returncode,0,child.stdout+child.stderr);return child
    def test_numeric_colorsys_mask_blend_gray_wrap_alpha_and_identity(self):
        random=np.random.RandomState(29);image=random.rand(512,4).astype(np.float64);h,l,s,chromatic=qualifier.hls(image)
        expected=np.array([colorsys.rgb_to_hls(*row[:3]) for row in image]);hls_error=float(np.abs(np.stack([h,l,s],-1)-expected).max());self.assertLess(hls_error,1e-13)
        mask=qualifier.mask(image,self.effect['qualifier']);truth=np.array([scalar_mask(row[:3],self.effect['qualifier']) for row in image]);mask_error=float(np.abs(mask-truth).max());self.assertLess(mask_error,1e-13)
        for dtype,tolerance in ((np.float32,3e-7),(np.float64,2e-15)):
            data=image.astype(dtype);before=data.copy();neutral=qualifier.apply(data,self.effect['qualifier']);self.assertEqual(neutral.tobytes(),data.tobytes())
            for mode in ('grade','matte'):
                actual=qualifier.apply(data,self.effect['qualifier'],mode=mode,gamma=self.effect['gamma'],gain=self.effect['gain']);effect=dict(self.effect,mode=mode)
                error=float(np.abs(actual-oracle(data,effect)).max());self.assertLess(error,tolerance);self.assertEqual(actual.dtype,data.dtype)
                self.assertEqual(actual[...,3].tobytes(),data[...,3].tobytes());self.assertEqual(data.tobytes(),before.tobytes())
        pixels=np.array([colorsys.hls_to_rgb(v,.5,1) for v in (0,3/32,29/32,.5,1/8,15/16)]+[(.5,.5,.5),(0,0,0),(1,1,1)],np.float64)
        selected=qualifier.mask(pixels,{'hue':{'center':0,'radius':1/16,'softness':1/16}});self.assertTrue(np.allclose(selected,[1,.5,.5,0,0,1,0,0,0],atol=1e-14))
        gray=qualifier.mask(pixels,{'saturation':{'min':0,'max':0,'softness':0}});self.assertTrue(np.array_equal(gray[-3:],[1,1,1]))
        combo={'hue':{'center':0,'radius':1/16,'softness':1/16},'saturation':{'min':.6,'max':.8,'softness':.2},'lightness':{'min':.3,'max':.6,'softness':.2}}
        value=qualifier.mask(np.array([colorsys.hls_to_rgb(3/32,.2,.5)]),combo)[0];self.assertAlmostEqual(value,.125,places=12)
        type(self).measurements.update(hls_max_error=hls_error,mask_max_error=mask_error)
    def test_schema_domain_static_ranges_nested_and_mode_refusals(self):
        import jsonschema
        self.assertEqual(schema.build(),json.loads((runtime.ROOT/'schemas'/'edit.schema.json').read_text()));local=copy.deepcopy(schema.build());local.pop('$id',None);validator=jsonschema.Draft7Validator(local);validator.validate(self.doc())
        invalid=[dict(self.effect,qualifier={}),dict(self.effect,qualifier={'hue':{'center':0,'radius':.4,'softness':.4}}),
            dict(self.effect,qualifier={'lightness':{'min':.8,'max':.2,'softness':.1}}),dict(self.effect,mode='skin'),dict(self.effect,domain='linear'),
            dict(self.effect,qualifier={'hue':{'center':0,'radius':.1,'softness':{'curve':{}}}}),dict(self.effect,gamma=0),
            dict(self.effect,qualifier={'object':'person'}),dict(self.effect,qualifier={'hue':{'center':True,'radius':.1,'softness':.1}})]
        missing=dict(self.effect);missing.pop('qualifier');invalid.append(missing)
        for effect in invalid:
            self.write(self.doc(effect));errors=spec.check(spec.load(str(self.path)))[0];self.assertTrue(errors,str(effect))
            child=subprocess.run(runtime.command()+['check',str(self.path),'--json'],capture_output=True,text=True);self.assertNotEqual(child.returncode,0)
        self.assertFalse(validator.is_valid(self.doc(missing)))
        nested=self.doc();shot=nested['shots'][0];shot.pop('source');shot.pop('fx');shot['background']={'color':'#000000'}
        shot['layers']=[{'type':'panel','source':'wheel','box':[0,0,1,1],'fx':[dict(self.effect,qualifier={})]}]
        self.write(nested);errors=spec.check(spec.load(str(self.path)))[0];self.assertTrue(any('qualifier' in error for error in errors),errors)
    def test_real_raw_grade_matte_and_effect_window(self):
        data=self.picture.astype(np.float32)/255
        for effect in (self.effect,dict(self.effect,mode='matte'),dict(self.effect,from_frame=2,to_frame=6)):
            self.write(self.doc(effect));edit=spec.load(str(self.path));self.assertFalse(spec.check(edit)[0]);frames=list(render.shot_frames(edit['shots'][0],edit,256,160,0,str(self.root)))
            expected=np.uint8(np.clip(oracle(data,effect),0,1)*255+.5)
            for i,image in enumerate(frames):
                reference=expected if effect.get('from_frame',0)<=i<effect.get('to_frame',8) else self.picture
                self.assertLessEqual(int(np.abs(image.astype(int)-reference.astype(int)).max()),1)
    def test_cli_encoded_matte_mcp_health_catalog_and_lut_refusal(self):
        effect=dict(self.effect,mode='matte');self.write(self.doc(effect));self.cli('check',str(self.path),'--json');output=self.root/'mask.mp4';self.cli('render',str(self.path),'--draft','--out',str(output),'--workers','1')
        raw=subprocess.run(['ffmpeg','-v','error','-i',str(output),'-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True).stdout
        frames=np.frombuffer(raw,np.uint8).reshape(-1,160,256,3);self.assertEqual(len(frames),8);expected=np.uint8(oracle(self.picture.astype(float)/255,effect)*255+.5)
        mae=max(float(np.abs(frame.astype(float)-expected).mean()) for frame in frames);self.assertLess(mae,3);type(self).measurements['encoded_matte_worst_frame_mae']=mae
        call={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_check','arguments':{'edit':str(self.path),'json':True}}}
        child=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(call)+'\n',capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')))
        self.assertEqual(child.returncode,0,child.stderr);answer=json.loads(child.stdout)['result'];self.assertFalse(answer.get('isError'),answer)
        self.assertEqual(doctor.availability()['hsl_colour_qualifier']['health']['status'],'fixture-mask-pass');self.assertIn('HSL colour qualifier',spec_catalog.catalog())
        # A preceding colour effect must not cause this effect to be silently dropped by CLI filtering.
        mixed=self.doc();mixed['shots'][0]['fx'].insert(0,{'type':'grade_lgg','domain':grading.DOMAIN});self.write(mixed)
        path=self.root/'refused.cube';path.write_text('preserve existing output\n')
        child=subprocess.run(runtime.command()+['lut',str(self.path),'--shot','colour qualifier chart','--out',str(path),'--size','5'],capture_output=True,text=True)
        self.assertNotEqual(child.returncode,0);self.assertIn('grade_hsl LUT export',child.stdout+child.stderr);self.assertEqual(path.read_text(),'preserve existing output\n')


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(QualifierTests).run(result)
    return check('K2c HSL qualifier: colorsys/mask/blend oracle, gray/wrap/softness/alpha, raw/matte, guards, CLI/MCP and LUT refusal',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or json.dumps(QualifierTests.measurements))
