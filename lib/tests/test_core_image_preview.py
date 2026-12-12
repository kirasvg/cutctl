"""CI transport tests use an explicitly simulated child, never GPU-quality evidence."""
import copy,json,os,signal,subprocess,sys,unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from .. import ci_preview as C, fx, mcp, native, render, runtime, scratch, spec
from ..ease import Ctx

FAKE=r'''
import json,sys,time
mode=sys.argv[1];inp=sys.stdin.buffer;out=sys.stdout.buffer
out.write(json.dumps({'status':'ready','backend':'core-image-metal','device':'SIMULATED test child; NOT GPU'}).encode()+b'\n');out.flush()
count=0
while True:
 line=inp.readline()
 if not line:break
 h=json.loads(line);n=h['bytes'];data=inp.read(n);count+=1
 if mode=='hang':time.sleep(10)
 if mode=='header':out.write(b'x'*5000+b'\n');out.flush();break
 if mode=='bad':n+=1
 if mode=='short':out.write(json.dumps({'status':'frame','bytes':n,'frame':count}).encode()+b'\n'+data[:-1]);out.flush();break
 import numpy as np
 a=np.frombuffer(data,dtype='<f4').copy().reshape(-1,4);a[:,:3]=np.clip(a[:,:3]*np.float32(h['exposure']),0,1)
 if mode=='alpha':a[:,3]=0
 if mode=='nan':a[0,0]=float('nan')
 if mode=='wrong':a[:,:3]=0
 r={'status':'frame','bytes':n,'frame':count,'render_seconds':.001,'peak_rss_bytes':1234}
 out.write(json.dumps(r).encode()+b'\n'+a.tobytes());out.flush()
'''


class PreviewTests(scratch.TestCase):
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-l1-');self.root=Path(self.tmp.name).resolve();self.fake=self.root/'simulated.py';self.fake.write_text(FAKE)
    def tearDown(self):self.tmp.cleanup()
    def edit(self):return {'_draft_preview':True,'shots':[{'frames':2,'fx':[{'type':'grade','exposure':1.25}]}]}
    def session(self,e,mode='ok',timeout=5):return C.Session(e,_command=[sys.executable,str(self.fake),mode],timeout=timeout)
    def test_persistent_asymmetric_levels_ownership_and_cpu_fallback(self):
        e=C.policy(self.edit(),32,16);x=np.arange(16*32*3,dtype=np.float32).reshape(16,32,3)%256/255;before=x.copy()
        with self.session(e) as session:
            pid=session.process.pid
            for gain in (0,.5,1.,1.25,4.):
                actual=session.frame(x,gain);np.testing.assert_array_equal(actual,np.clip(x*np.float32(gain),0,1));self.assertEqual(session.process.pid,pid)
            actual=session.apply([{'type':'grade','exposure':1.25}],x,Ctx(0,2,0,25,None,32,16,7),{})
            np.testing.assert_array_equal(actual,np.clip(x*np.float32(1.25),0,1))
            original=[{'type':'grade','contrast':1.1}];actual=session.apply(original,x,Ctx(0,2,0,25,None,32,16,7),{})
            np.testing.assert_array_equal(actual,fx.apply(original,x,Ctx(0,2,0,25,None,32,16,7),{}))
            process=session.process
        self.assertIsNotNone(process.poll());np.testing.assert_array_equal(x,before)
        self.assertEqual((e['gpu_frames'],e['cpu_fx_frames'],e['max_code_error']),(1,1,0))
    def test_malformed_partial_timeout_alpha_and_parity_refusals_reap_child(self):
        x=np.ones((8,8,3),np.float32)*.5
        for mode in ('bad','short','header','alpha','nan','hang','wrong'):
            e=C.policy(self.edit(),8,8);session=self.session(e,mode,timeout=.4 if mode=='hang' else 5)
            with self.assertRaises((ValueError,OSError)):
                with session:
                    process=session.process;session.apply([{'type':'grade','exposure':1.25}],x,Ctx(0,2,0,25,None,8,8,7),{})
            self.assertIsNone(session.process);self.assertIsNotNone(process.poll())
        session=self.session(C.policy(self.edit(),8,8))
        with self.assertRaises(KeyboardInterrupt):
            with session:process=session.process;raise KeyboardInterrupt()
        self.assertIsNotNone(process.poll())
        previous=signal.getsignal(signal.SIGTERM)
        with self.assertRaises(SystemExit):
            with self.session(C.policy(self.edit(),8,8)) as session:
                process=session.process;os.kill(os.getpid(),signal.SIGTERM)
        self.assertIsNotNone(process.poll());self.assertEqual(signal.getsignal(signal.SIGTERM),previous)
    def test_policy_cli_mcp_and_default_bypass(self):
        for change in ({'_draft_preview':False},{'_graph_enabled':True},{'shots':[{'frames':301,'fx':[{'type':'grade','exposure':1.25}]}]},{'shots':[{'frames':1,'fx':[{'type':'grade','contrast':1.1}]}]}):
            d=self.edit();d.update(change)
            with self.assertRaises(ValueError):C.policy(d,32,32)
        for w,h,workers in ((1080,1920,1),(960,960,1),(32,32,2)):
            with self.assertRaises(ValueError):C.policy(self.edit(),w,h,workers)
        self.assertIsNone(C.exposure([{'type':'grade','exposure':True}]))
        self.assertEqual(mcp._args('studio_render',{'edit':'x','out':'y','draft':True,'ci_preview':True}),['render','x','--out','y','--draft','--ci-preview'])
        document={'canvas':{'width':32,'height':32,'fps':25},'profile':'neutral','shots':[{'name':'plain','frames':2,'background':{'color':'#204060'},'fx':[{'type':'grade','exposure':1.25}]}]}
        path=self.root/'edit.json';path.write_text(json.dumps(document));edit=spec.load(str(path))
        with patch.object(C,'Session',side_effect=AssertionError('default must not spawn CI')):
            result=render.run(edit,str(self.root/'plain'),stills=[0]);self.assertNotIn('ci_preview',result['checks'])
        out=self.root/'refused.mp4';r=subprocess.run(runtime.command()+['render',str(path),'--out',str(out),'--ci-preview'],text=True,capture_output=True)
        self.assertNotEqual(r.returncode,0);self.assertIn('--ci-preview requires',r.stderr);self.assertFalse(out.exists())
    def test_real_render_plumbing_with_simulated_child(self):
        document={'canvas':{'width':32,'height':32,'fps':25},'profile':'neutral','shots':[{'name':'eligible','frames':2,'background':{'color':'#204060'},'fx':[{'type':'grade','exposure':1.25}]},{'name':'cpu','frames':2,'background':{'color':'#406020'},'fx':[{'type':'grade','contrast':1.1}]}]}
        path=self.root/'edit.json';path.write_text(json.dumps(document));edit=spec.load(str(path));edit.update(_ci_preview=True,_ci_stills=True)
        real=C.Session
        with patch.object(C,'Session',side_effect=lambda e:real(e,_command=[sys.executable,str(self.fake),'ok'])):
            result=render.run(edit,str(self.root/'mixed'),stills=[0,2])
        self.assertEqual(len(result['stills']),2);e=result['checks']['ci_preview'];self.assertEqual((e['gpu_frames'],e['cpu_fx_frames']),(2,2));self.assertEqual(e['device']['device'],'SIMULATED test child; NOT GPU')


def run(tmp,check,skip):
    r=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(PreviewTests).run(r)
    ok=check('L1 bounded CI policy/transport, timeout/error/reap, simulated pixels and renderer wiring (not GPU evidence)',r.wasSuccessful(),'; '.join(t for _,t in r.errors+r.failures) or '%d tests passed'%r.testsRun)
    with patch.dict(os.environ,STUDIO_CACHE_DIR=os.environ.get('STUDIO_CI_TEST_CACHE',str(Path(tmp)/'ci-cache'))):
        e=C.policy({'_draft_preview':True,'shots':[{'frames':2,'fx':[{'type':'grade','exposure':1.25}]}]},96,64)
        try:
            with C.Session(e) as s:
                x=np.random.RandomState(7).rand(64,96,3).astype(np.float32)
                for i in range(2):s.apply([{'type':'grade','exposure':1.25}],x,Ctx(i,2,i,25,None,96,64,7),{})
            native.save_health('ci_preview','fixture-pass',e)
            ok &= check('L1 actual Metal exposure parity (bounded fixture only)',e['gpu_frames']==2,json.dumps(e))
        except (ValueError,OSError) as exc:
            native.save_health('ci_preview','unavailable',str(exc))
            if 'Metal device unavailable' in str(exc) or 'Requires macOS' in str(exc):skip('L1 actual Metal preview',str(exc))
            else:ok &= check('L1 actual Metal preview',False,str(exc))
    return ok
