"""Known translation/shutter oracles, strict handles, atomic caches and CLI."""
import copy,json,os,subprocess,sys,unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image
from .. import doctor, motion_exposure as M, render, runtime, scratch, spec, schema, vt_flow, native, fsutil


def shot():return {'name':'exposure','source':'main','frames':4,'in_s':.04,'motion_exposure':{'backend':'translation-cpu','shutter':1,'samples':5}}

def fixture(path,static=False,cut=False):
    rng=np.random.RandomState(91);base=rng.randint(20,230,(64,96,3),dtype=np.uint8)
    # Larger texture features retain a reliable phase peak after YUV conversion.
    base=np.asarray(Image.fromarray(base).resize((24,16),Image.BILINEAR).resize((96,64),Image.NEAREST))
    frames=[np.roll(base,0 if static else 4*i,axis=1) for i in range(10)]
    if cut:frames[3:]=[255-f for f in frames[3:]]
    subprocess.run(render._encoder(96,64,25,1,str(path)),input=np.stack(frames).tobytes(),capture_output=True,check=True)
    return frames


class ExposureTests(scratch.TestCase):
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-i2-');self.root=Path(self.tmp.name).resolve();self.source=self.root/'source.mp4';fixture(self.source)
        self.cache=patch.object(runtime,'cache_dir',return_value=self.root/'cache');self.cache.start();self.addCleanup(self.cache.stop)
    def tearDown(self):self.tmp.cleanup()
    def prepare(self,s=None):return M.prepare(str(self.source),s or shot(),96,64,25)
    def test_translation_direction_extent_and_linear_shutter_oracle(self):
        rng=np.random.RandomState(6);a=rng.randint(0,256,(96,128,3),dtype=np.uint8);b=np.roll(a,8,axis=1)
        delta,row=M.pair(a,b);self.assertGreater(row['confidence'],.6);self.assertLess(np.max(np.abs(delta-[8,0])),.3)
        # Analytic integer translations at midpoint times: ±2, ±1, 0 px.
        expected=np.zeros(a.shape,np.float32);linear=vt_flow.inverse_oetf(a.astype(np.float32)/255)
        for shift in (-2,-1,0,1,2):expected+=np.roll(linear,shift,axis=1)/5
        expected=np.clip(np.rint(vt_flow.oetf(expected)*255),0,255).astype(np.uint8)
        result=M.expose(a,np.array([5.,0]),1,5)
        self.assertLessEqual(np.max(np.abs(result[:,5:-5].astype(int)-expected[:,5:-5].astype(int))),1)
        impulse=np.zeros((64,96,3),np.uint8);impulse[:,48]=255
        blurred=M.expose(impulse,np.array([5.,0]),1,5)
        columns=np.flatnonzero(blurred[32,:,0]);self.assertEqual(columns.tolist(),[46,47,48,49,50])
        self.assertTrue(np.array_equal(blurred[1],blurred[-2]))
    def test_static_identity_and_deterministic_samples(self):
        a=np.random.RandomState(8).randint(0,256,(64,96,3),dtype=np.uint8)
        delta,row=M.pair(a,a);self.assertTrue(np.array_equal(delta,[0,0]));self.assertEqual(row['aligned_mean_absolute_rgb'],0)
        self.assertTrue(np.array_equal(M.expose(a,delta,.8,7),a))
        self.assertTrue(np.array_equal(M.expose(a,np.array([3.,1]),.5,7),M.expose(a,np.array([3.,1]),.5,7)))
        fixture(self.source,static=True);cached,evidence=self.prepare()
        baseline=np.stack(list(render._decode_linear(str(self.source),{'frames':4,'in_s':.04},96,64,25)))
        self.assertTrue(np.array_equal(np.stack(list(M.frames(cached,96,64,4))),baseline))
        self.assertEqual(len(evidence['generation']['frames']),4)
        self.assertEqual(doctor.availability()['motion_exposure']['health']['status'],'healthy-processing')
    def test_cache_integrity_parameter_identity_and_atomic_refusal(self):
        first,evidence=self.prepare();self.assertFalse(evidence['cache_hit']);self.assertEqual(first.stat().st_size,4*96*64*3)
        second,hit=self.prepare();self.assertEqual(first,second);self.assertTrue(hit['cache_hit'])
        original=first.read_bytes();first.write_bytes(b'broken');rebuilt,row=self.prepare();self.assertFalse(row['cache_hit']);self.assertEqual(rebuilt.stat().st_size,4*96*64*3);self.assertEqual(rebuilt.read_bytes(),original)
        cfg=shot();cfg['motion_exposure']['shutter']=.5;other,_=self.prepare(cfg);self.assertNotEqual(first,other)
        source=self.root/'cut.mp4';fixture(source,cut=True)
        before=set((self.root/'cache/motion-exposure').iterdir())
        with self.assertRaisesRegex(ValueError,'unsupported motion|inconsistent'):
            M.prepare(source,shot(),96,64,25)
        self.assertEqual(before,set((self.root/'cache/motion-exposure').iterdir()))
        self.assertFalse(list((self.root/'cache/motion-exposure').glob('.motion-exposure-*')))
    def test_profile_and_endpoint_refusals(self):
        for changes in ({'in_s':0},{'speed':.5},{'reverse':True},{'frames':121},{'step':2},{'interpolation':'flow'},{'cutout':True},{'type':'panel'},{'stabilize':{}},{'flow_backend':'vt'}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):M.validate(dict(shot(),**changes),96,64,25)
        for changes in ({'backend':'vt'},{'samples':4},{'samples':True},{'shutter':0},{'shutter':float('nan')},{'shutter':'180'},{'extra':1}):
            cfg=shot();cfg['motion_exposure'].update(changes)
            with self.subTest(changes=changes),self.assertRaises(ValueError):M.validate(cfg,96,64,25)
        with self.assertRaisesRegex(ValueError,'handle'):self.prepare(dict(shot(),in_s=.32))
        with self.assertRaisesRegex(ValueError,'incomplete'):
            path=self.root/'short.rgb';path.write_bytes(b'no');list(M.frames(path,96,64,4))
        with patch.object(M.shutil,'disk_usage',return_value=type('Space',(),{'free':6_000_000_001})()):
            with self.assertRaisesRegex(ValueError,'6 GB'):self.prepare()
    def test_nontranslation_occlusion_fast_motion_and_velocity_refusals(self):
        a=np.random.RandomState(11).randint(0,256,(64,96,3),dtype=np.uint8)
        for b in (255-a,np.roll(a,20,axis=1)):
            with self.assertRaises(ValueError):M.pair(a,b)
        b=a.copy();b[:40]=255-b[:40]
        with self.assertRaises(ValueError):M.pair(a,b)
        req=M.validate(shot(),96,64,25);data=self.root/'accel.rgb'
        data.write_bytes(b''.join(np.roll(a,offset,axis=1).tobytes() for offset in (0,4,12,20,28,36)))
        with self.assertRaisesRegex(ValueError,'inconsistent'):M.integrate(data,self.root/'out.rgb',req)
    def test_undersampled_exposure_refuses_instead_of_comb_trails(self):
        a=np.random.RandomState(17).randint(0,256,(64,96,3),dtype=np.uint8);data=self.root/'sparse.rgb'
        data.write_bytes(b''.join(np.roll(a,6*i,axis=1).tobytes() for i in range(6)))
        with self.assertRaisesRegex(ValueError,'sampling exceeds'):M.integrate(data,self.root/'output.rgb',M.validate(shot(),96,64,25))

    def test_normal_cli_schema_sidecar_and_disabled_path(self):
        document={'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','sources':{'main':str(self.source)},'shots':[shot()]}
        file=self.root/'edit.json';file.write_text(json.dumps(document))
        self.assertFalse(spec.check(spec.load(str(file)))[0]);self.assertIn('motion_exposure',schema.build(shared=False)['properties']['shots']['items']['properties'])
        env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache'))
        check=subprocess.run(runtime.command()+['check',str(file)],capture_output=True,text=True,env=env);self.assertEqual(check.returncode,0,check.stdout+check.stderr)
        p=subprocess.run(runtime.command()+['render',str(file),'--draft','--stills','0,3','--out',str(self.root/'stills')],capture_output=True,text=True,env=env)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr);result=json.loads(p.stdout);row=result['checks']['motion_exposure'][0]
        self.assertEqual(row['backend'],'translation-cpu');self.assertEqual(row['shot'],'exposure');self.assertEqual(len(row['generation']['frames']),4)
        request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_render','arguments':{'edit':str(file),'out':str(self.root/'mcp-stills'),'stills':'0','draft':True}}}
        child=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(request)+'\n',capture_output=True,text=True,env=env)
        answer=json.loads(child.stdout)['result'];self.assertFalse(answer.get('isError'),answer)
        self.assertIn('motion_exposure',answer['content'][0]['text'])
        body,_=json.JSONDecoder().raw_decode(answer['content'][0]['text'].lstrip())
        executable=body['checks']['motion_exposure'][0]['request']['ffmpeg_identity']
        self.assertIsNone(executable['sha256']);self.assertIn('workspace',executable['hash_unavailable_reason'])
        cfg=shot();cfg.pop('motion_exposure')
        with patch.object(M,'prepare',side_effect=AssertionError('disabled operator ran')):
            old=np.stack(list(render._decode(str(self.source),cfg,96,64,25)))
        baseline=np.stack(list(render._decode_linear(str(self.source),cfg,96,64,25)))
        self.assertTrue(np.array_equal(old,baseline))


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(ExposureTests).run(result)
    return check('I2 translation exposure: shutter oracle, static identity, handles/cuts, cache and CLI',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or '%d fixture tests passed'%result.testsRun)
