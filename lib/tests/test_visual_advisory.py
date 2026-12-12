"""Independent proxy/routing/top-k contracts; native labels are advisory."""
import copy
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import unittest
from unittest.mock import patch
import numpy as np
from PIL import Image,ImageDraw
from .. import visual_observations as V, native, runtime, scratch, perceive, mcp


def backend(mode,n=3,k=2,available=True):
    rows=[]
    for i in range(n):
        if not available:row={'index':i,'status':'unavailable','reason':'fixture missing model'}
        elif mode=='aesthetics':row={'index':i,'status':'observed','overall_score':[-.4,.5,.1][i%3],'is_utility':i==0}
        else:
            order=sorted((abs([0,0,10][i%3]-[0,0,10][j%3]),j) for j in range(n) if j!=i)[:k]
            row={'index':i,'status':'observed','self_distance':0.,'feature_sha256':'sha256:'+'a'*64,'element_count':2048,
                 'neighbours':[{'index':j,'distance':d} for d,j in order]}
        rows.append(row)
    return {'status':'observed' if available else 'unavailable','mode':mode,'metadata':{'feature_revision':2,'aesthetics_revision':1,'feature_crop':'scaleFit','os_build':'fixture'},'samples':rows,'peak_rss_bytes':123}


class VisualTests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-h4-test-');self.root=Path(self.temp.name).resolve();self.files=[]
        for i in range(3):
            path=self.root/('%d.png'%i);Image.new('RGB',(64,32),('red','red','blue')[i]).save(path);self.files.append(str(path))
        self.helper=self.root/'helper';self.helper.write_bytes(b'fixture')
        self.cache=patch.object(runtime,'cache_dir',return_value=self.root/'cache');self.cache.start()
        self.addCleanup(self.cache.stop)
    def tearDown(self):self.temp.cleanup()
    def execute(self,argv,timeout):
        self.assertEqual(timeout,120);mode=argv[1];return json.dumps(backend(mode,len(argv)-3,int(argv[2]))).encode(),.1
    def analyze(self,out='out'):
        with patch.object(native,'build',return_value=(self.helper,{'helper_compiled':True,'compile_seconds':2.})),patch.object(native,'execute',side_effect=self.execute):
            return V.analyze(self.files,str(self.root/out))
    def test_proxies_orientation_letterbox_alpha_and_input_bounds(self):
        image=Image.new('RGB',(40,20),'red');ImageDraw.Draw(image).rectangle((20,0,39,19),fill='green');exif=Image.Exif();exif[274]=6
        path=self.root/'oriented.jpg';image.save(path,quality=100,subsampling=0,exif=exif)
        out=V.image_proxy(path);self.assertEqual(out.size,(512,512));self.assertEqual(out.getpixel((0,0)),(128,128,128))
        self.assertGreater(out.getpixel((256,30))[0],240);self.assertGreater(out.getpixel((256,480))[1],110)
        Image.new('RGBA',(16,16),(0,0,255,128)).save(self.root/'alpha.png');rgb=V.image_proxy(self.root/'alpha.png').getpixel((256,256))
        self.assertTrue(all(abs(a-b)<=1 for a,b in zip(rgb,(64,64,192))))
        with patch.object(V.Image,'open') as opened:
            opened.return_value.__enter__.return_value.width=4096;opened.return_value.__enter__.return_value.height=4096
            with self.assertRaisesRegex(ValueError,'4K'):V.image_proxy(path)
    def test_saved_schema_distances_scores_and_compact_summary(self):
        import jsonschema
        report=self.analyze();jsonschema.validate(report,json.loads((runtime.ROOT/'schemas'/'visual-observations.schema.json').read_text()))
        self.assertEqual(report['status'],'observed');self.assertEqual(report['samples'][0]['feature']['neighbours'][0],{'index':1,'distance':0})
        self.assertEqual(report['samples'][0]['aesthetics']['overall_score'],-.4);self.assertTrue(report['samples'][0]['aesthetics']['is_utility'])
        self.assertTrue(report['provenance']['helper_compiled']);self.assertEqual(report['profile']['proxy_size'],[512,512])
        summary=V.summary(report,self.root/'out');self.assertLess(len(json.dumps(summary)),1000);self.assertNotIn('samples',summary)
        with self.assertRaisesRegex(ValueError,'new visual'):V.analyze(self.files,self.root/'out')
    def test_backend_validation_refuses_inconsistent_or_fabricated_results(self):
        mutations=[lambda r:r['samples'].pop(),lambda r:r['samples'][0].update(index=99),lambda r:r['metadata'].update(feature_revision=1),
                   lambda r:r['samples'][0]['neighbours'][0].update(index=0),lambda r:r['samples'][0]['neighbours'][0].update(distance=float('nan')),
                   lambda r:r['samples'][0].update(self_distance=True),lambda r:r['samples'][0]['neighbours'].reverse(),lambda r:r.update(status='unavailable')]
        for change in mutations:
            value=backend('features');change(value)
            with self.assertRaises(ValueError):V.checked_backend(value,'features',3,2)
        unavailable=backend('aesthetics',available=False);unavailable['samples'][0]['overall_score']=0
        with self.assertRaises(ValueError):V.checked_backend(unavailable,'aesthetics',3,2)
        for change in ({'overall_score':2},{'overall_score':None},{'overall_score':float('nan')},{'is_utility':0}):
            value=backend('aesthetics');value['samples'][0].update(change)
            with self.assertRaises(ValueError):V.checked_backend(value,'aesthetics',3,2)
    def test_unknown_results_are_not_scores_or_health(self):
        import jsonschema
        with patch.object(native,'build',return_value=(self.helper,{})),patch.object(native,'execute',side_effect=lambda argv,timeout:(json.dumps(backend(argv[1],3,3,False)).encode(),.1)):
            report=V.analyze(self.files,self.root/'unknown')
        jsonschema.validate(report,json.loads((runtime.ROOT/'schemas'/'visual-observations.schema.json').read_text()))
        self.assertEqual(report['status'],'unavailable');self.assertEqual(report['counts']['features'],0)
        self.assertNotIn('overall_score',report['samples'][0]['aesthetics']);self.assertEqual(native.health('visual_native')['status'],'unavailable')
    def test_source_changed_no_publish_and_no_busy_fallback(self):
        def execute(argv,timeout):
            if argv[1]=='features':Path(self.files[0]).write_bytes(Path(self.files[0]).read_bytes()+b'changed')
            return self.execute(argv,timeout)
        with patch.object(native,'build',return_value=(self.helper,{})),patch.object(native,'execute',side_effect=execute):
            with self.assertRaisesRegex(ValueError,'Source changed'):V.analyze(self.files,self.root/'changed')
        self.assertFalse((self.root/'changed').exists())
        with patch.object(native,'build',side_effect=native.Busy('busy')),patch.object(native,'execute') as execute:
            with self.assertRaises(native.Busy):V.analyze(self.files,self.root/'busy')
            execute.assert_not_called()
        self.assertFalse((self.root/'busy').exists())
    def test_limits_before_native_or_publish(self):
        for files,kwargs in (([],{}),(self.files,{'samples':0}),(self.files,{'top_k':11}),(self.files*6,{}),([self.files[0],self.files[0]],{})):
            with self.assertRaises(ValueError):V.analyze(files,self.root/'limits',**kwargs)
        five=[]
        for i in range(5):path=self.root/('v%d.bin'%i);path.write_bytes(b'fixture');five.append(str(path))
        with patch.object(V,'sample_source',return_value=({'kind':'video'},[{'nominal_frame':i,'t_s':i} for i in range(16)])),patch.object(native,'build') as build:
            with self.assertRaisesRegex(ValueError,'64'):V.analyze(five,self.root/'limits',16)
            build.assert_not_called()
        with patch.object(V.os,'statvfs') as space:
            space.return_value.f_bavail=0;space.return_value.f_frsize=4096
            with self.assertRaisesRegex(ValueError,'disk reserve'):V.analyze(self.files,self.root/'limits')
    def test_real_video_sampling_and_proxy_geometry(self):
        path=self.root/'pattern.mp4'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=64x32:rate=2:duration=2','-c:v','libx264','-pix_fmt','yuv420p',str(path)],capture_output=True,check=True)
        info,rows=V.sample_source(path,4);self.assertEqual(info['fps'],[2,1]);self.assertEqual([x['t_s'] for x in rows],[0,.5,1,1.5])
        proxy=V.video_proxy(path,.5);self.assertEqual(proxy.size,(512,512));self.assertEqual(proxy.getpixel((0,0)),(128,128,128))
        with patch.object(native,'execute',return_value=(b'{}',.1)):
            with self.assertRaises((KeyError,ValueError)):V.sample_source(path,4)
    def test_default_perceive_unchanged_and_explicit_optin_sidecar(self):
        with patch.object(perceive,'clip',return_value={'fixture':True}),patch.object(V,'analyze') as analyze:
            _,base=perceive.run(self.files,str(self.root/'perceive'))
            analyze.assert_not_called();self.assertNotIn('visual_observations',base)
            analyze.return_value={'status':'unavailable','counts':{'samples':3,'features':0,'aesthetics':0},'top_k':3}
            _,extra=perceive.run(self.files,str(self.root/'perceive'),visual_observations=True)
        self.assertEqual(extra['visual_observations']['status'],'unavailable');self.assertEqual(analyze.call_count,1)
        self.assertEqual(len(extra['not_measured']),len(base['not_measured'])+1)
    def test_cli_and_confined_mcp_public_errors_and_paths(self):
        command=runtime.command()+['visual-observe','--samples','0','--out',str(self.root/'cli'),'--',self.files[0]]
        p=subprocess.run(command,capture_output=True,text=True);self.assertEqual(p.returncode,1);self.assertEqual(json.loads(p.stdout)['status'],'error')
        argv=mcp._args('studio_visual_observe',{'files':['--probe'],'out':str(self.root/'mcp')});self.assertEqual(argv[-2:],['--','--probe'])
        self.assertIn('--visual-observations',mcp._args('studio_perceive',{'files':self.files,'out':str(self.root/'perceive'),'visual_observations':True}))
        request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_visual_observe','arguments':{'files':self.files,'out':str(self.root/'mcp'),'samples':0}}}
        p=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(request)+'\n',capture_output=True,text=True)
        response=json.loads(p.stdout)['result'];self.assertTrue(response['isError']);self.assertIn('Expected integer',response['content'][0]['text'])
        self.assertFalse((self.root/'mcp').exists())


def run(tmp,check,skip):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(VisualTests).run(result)
    ok=check('H4 advisory proxies, source guards, top-k validation and public CLI/MCP',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d tests passed'%result.testsRun)
    if sys.platform!='darwin' or int((platform.mac_ver()[0] or '0').split('.')[0])<14:
        skip('H4 native observations','requires existing macOS 14+ toolchain; no inference performed');return ok
    with patch.dict(os.environ,STUDIO_CACHE_DIR=os.environ.get('STUDIO_VISUAL_TEST_CACHE',str(Path(tmp)/'visual-cache'))):
        try:
            probe=V.probe();ok &= check('H4 compiled visual API probe',probe.get('status')=='probe-only',json.dumps(probe))
            policy,_=native.call('visual_native',['--selftest-neighbours'],15)
            ok &= check('H4 compiled top-k tie/duplicate control',policy.get('status')=='fixture-policy' and policy.get('cases')==3,json.dumps(policy))
            files=[]
            rng=np.random.RandomState(41);pattern=rng.randint(0,256,(128,192,3),np.uint8)
            for i,array in enumerate((pattern,pattern,255-pattern)):
                path=Path(tmp)/('visual-native-%d.png'%i);Image.fromarray(array).save(path);files.append(str(path))
            report=V.analyze(files,Path(tmp)/'visual-native-observations',samples=1,top_k=2)
            if report['counts']['features']==3:
                rows=report['samples'];near=rows[0]['feature']['neighbours']
                ok &= check('H4 actual native duplicate/unrelated ordering (not editorial merit)',near[0]['index']==1 and near[0]['distance']<=near[1]['distance'] and max(r['feature']['self_distance'] for r in rows)<=1e-6,json.dumps(near))
            else:skip('H4 native feature semantics','unavailable/partial: '+str(report['samples'][0]['feature'].get('reason','inspect report'))[-900:])
            if report['counts']['aesthetics']<3:skip('H4 native aesthetics','unavailable/partial: '+str(report['samples'][0]['aesthetics'].get('reason','inspect report'))[-900:])
            else:skip('H4 editorial aesthetics quality','native scores observed; real human creative judgement remains unvalidated')
        except (OSError,ValueError) as exc:ok &= check('H4 native helper transport',False,str(exc))
    return ok
