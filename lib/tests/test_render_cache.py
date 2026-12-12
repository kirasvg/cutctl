"""Round E correctness and refusal tests; no live Vision requirement."""
from .. import scratch
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

from .. import fx, matte, matte_cache, media, render
from ..ease import Ctx


class MatteCacheTests(scratch.TestCase):
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-matte-key-');self.root=Path(self.tmp.name)
        self.source=self.root/'source.bin';self.source.write_bytes(b'original source')
        self.tool=self.root/'seg';self.tool.write_bytes(b'original tool')
        self.work=self.root/'work';self.work.mkdir()
        self.edit={'_edit_dir':str(self.root/'project'),'sources':{'main':str(self.source)},'canvas':{'fps':25},'_beat':10,'seed':7}
        self.shot={'source':'main','frames':3,'in_s':0,'focus':[.5,.5],'fx':[{'type':'grade','exposure':1.1}]}
        self.decodes=0;self.helpers=0
        self.patches=[patch.object(render,'_footage',self.footage),patch.object(media,'seg_exe',return_value=str(self.tool)),patch.object(matte,'generate',side_effect=self.generate)]
        for p in self.patches:p.start()
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.tmp.cleanup()
    def footage(self,shot,edit,w,h,start):
        self.decodes+=1
        # Each changed input gets distinct fake Vision-input pixels, so tests also
        # distinguish semantic-key misses from legitimate legacy exact-input hits.
        request=matte_cache.request(shot,edit,w,h,start,str(self.tool)) or 'fallback'
        level=int(__import__('hashlib').sha256(request.encode()).hexdigest()[:2],16)/255
        for i in range(shot['frames']):yield SimpleNamespace(i=i),np.full((h,w,3),level,np.float32)
    def generate(self,tool,folder,names,size):
        self.helpers+=1
        for name in names:Image.new('L',size,0).save(Path(folder)/(Path(name).stem+'.png'))
    def call(self,start=0):return render._mattes(self.shot,self.edit,6,8,start,str(self.work))
    def test_hit_skips_decoder_grade_jpeg_and_helper(self):
        first=self.call();images=[(Path(first)/('%05d.png'%i)).read_bytes() for i in range(3)]
        self.call();self.assertEqual((self.decodes,self.helpers),(1,1))
        self.assertEqual(images,[(self.work/'matte'/('%05d.png'%i)).read_bytes() for i in range(3)])
    def test_all_input_staleness_and_preserved_stat_bytes(self):
        self.call()
        for key,value in [('in_s',.2),('speed',1.5),('focus',[.2,.8]),('fx',[{'type':'grade','exposure':1.2}]),('reverse',True),('flip','horizontal'),('frames',4)]:
            before=self.decodes;old=copy.deepcopy(self.shot);self.shot[key]=value
            self.call();self.assertEqual(self.decodes,before+1,key);self.shot=old
        for path in (self.source,self.tool):
            self.call();before=self.decodes;st=path.stat();raw=path.read_bytes();path.write_bytes(bytes([raw[0]^1])+raw[1:]);os.utime(path,ns=(st.st_atime_ns,st.st_mtime_ns))
            self.call();self.assertEqual(self.decodes,before+1,str(path))
        for key,value in [('seed',8),('_beat',12),('_audio_features',{'mix':{'level':np.array([0,.5,1],np.float32)}}),('_graph_enabled',True)]:
            before=self.decodes;self.edit[key]=value;self.call();self.assertEqual(self.decodes,before+1,key)
        before=self.decodes;self.call(9);self.assertEqual(self.decodes,before+1)
        proxy=self.root/'proxy.bin';proxy.write_bytes(b'proxy pixels');before=self.decodes
        self.edit['_preview_sources']={'main':str(proxy)};self.call();self.assertEqual(self.decodes,before+1)
    def test_corruption_rebuild_failure_never_publishes(self):
        self.call();cache=next(p for p in (self.root/'project/.studio-cache').glob('matte_v2_*') if p.is_dir());before=self.decodes
        Image.new('L',(3,4),255).save(cache/'00000.png')
        self.call();self.assertEqual(self.decodes,before+1);self.assertEqual(matte.read(self.work/'matte/00000.png').getextrema(),(0,0))
        self.shot['in_s']=.9
        with patch.object(matte,'generate',side_effect=matte.MatteError('fake failure')):
            with self.assertRaises(matte.MatteError):self.call()
        self.assertEqual(len([p for p in (self.root/'project/.studio-cache').glob('matte_v2_*') if p.is_dir()]),1)
    def test_malformed_manifest_regenerates_and_hit_rechecks_identity(self):
        self.call();cache=next(p for p in (self.root/'project/.studio-cache').glob('matte_v2_*') if p.is_dir())
        for malformed in [[],{'request':'wrong','masks':None}]:
            (cache/'manifest.json').write_text(json.dumps(malformed));before=self.decodes
            self.call();self.assertEqual(self.decodes,before+1)
        original=matte_cache.request;calls=[0]
        def changed(*args):
            calls[0]+=1
            if calls[0]==2:self.source.write_bytes(b'changed between validation and copy')
            return original(*args)
        before=self.decodes
        with patch.object(matte_cache,'request',side_effect=changed):self.call()
        self.assertEqual(self.decodes,before+1)

    def test_preserved_stat_helper_change_cannot_reuse_legacy_masks(self):
        def constant(shot,edit,w,h,start):
            self.decodes+=1
            for i in range(shot['frames']):yield SimpleNamespace(i=i),np.zeros((h,w,3),np.float32)
        def masks(tool,folder,names,size):
            self.helpers+=1;level=255 if Path(tool).read_bytes().startswith(b'changed') else 0
            for name in names:Image.new('L',size,level).save(Path(folder)/(Path(name).stem+'.png'))
        with patch.object(render,'_footage',side_effect=constant),patch.object(matte,'generate',side_effect=masks):
            self.call();self.assertEqual(self.helpers,1)
            st=self.tool.stat();self.tool.write_bytes(b'changed tool');os.utime(self.tool,ns=(st.st_atime_ns,st.st_mtime_ns))
            self.call();self.assertEqual(self.helpers,2)
            self.assertEqual(matte.read(self.work/'matte/00000.png').getextrema(),(255,255))

    def test_source_change_during_work_does_not_publish_request(self):
        original=self.footage
        def changing(*args):
            for i,(c,pixels) in enumerate(original(*args)):
                if i==0:self.source.write_bytes(b'changed during decode')
                yield c,pixels
        with patch.object(render,'_footage',side_effect=changing):self.call()
        self.assertFalse(any(p.is_dir() for p in (self.root/'project/.studio-cache').glob('matte_v2_*')))

    def test_unidentified_or_custom_dependencies_decline(self):
        shot=dict(self.shot,fx=[{'type':'grade','exposure':1}])
        with patch.dict(fx.FX,{'grade':lambda x,*a:x}):self.assertIsNone(matte_cache.request(shot,self.edit,6,8,0,str(self.tool)))
        original_key=matte_cache.request(shot,self.edit,6,8,0,str(self.tool))
        with patch.object(fx,'LUMA',fx.LUMA+.001):
            self.assertNotEqual(matte_cache.request(shot,self.edit,6,8,0,str(self.tool)),original_key)
        sequence=self.root/'literal%03d.png';sequence.write_bytes(b'not a whole sequence')
        self.assertIsNone(matte_cache.request(self.shot,dict(self.edit,sources={'main':str(sequence)}),6,8,0,str(self.tool)))
        for change in [{'source':'missing'},{'fx':[{'type':'lut','file':'unidentified.cube'}]},{'fx':[{'type':'grain','amount':.02}]},{'_runtime_object':object()}]:
            self.assertIsNone(matte_cache.request(dict(self.shot,**change),self.edit,6,8,0,str(self.tool)))


class GraphTests(scratch.TestCase):
    def test_reference_precision_timing_seed_and_input_ownership(self):
        from .. import graph
        inputs=np.random.RandomState(13).rand(96,64,3).astype(np.float32)
        for grade in ({'exposure':1.12,'contrast':1.16,'saturation':.6},{'exposure':.8,'contrast':1.03,'gamma':.85,'saturation':1.3},{'warm':.03,'teal':.02,'saturation':1.2},{}):
            effects=[dict(grade,type='grade',from_frame=1,to_frame=7),{'type':'transform','zoom':{'from':1,'to':1.18},'rotate':{'from':-2,'to':3},'x':.02},{'type':'grain','amount':{'base':.03,'pulse':.01,'decay':2},'from_frame':2}]
            executor=graph.Graph(effects);state={};before=inputs.copy()
            for i in range(10):
                c=Ctx(i,10,19+i,25,10,64,96,7)
                expected=fx.to_u8(fx.apply(effects,inputs,c,state));actual=fx.to_u8(executor.run(inputs,c))
                error=np.abs(actual.astype(float)-expected.astype(float))
                self.assertLessEqual(error.max(),1);self.assertLessEqual(error.mean(),.05)
                self.assertTrue(np.array_equal(inputs,before))
                self.assertTrue(np.array_equal(executor.run(inputs,c),graph.Graph(effects).run(inputs,c)))
    def test_order_features_and_shape_refuse(self):
        from .. import graph
        for effects in ([{'type':'vhs'}],[{'type':'grain'},{'type':'grade'}],[{'type':'grade'},{'type':'grade'}],[{'type':'grade','bogus':1}]):
            with self.assertRaises(ValueError):graph.Graph(effects)
        with self.assertRaises(ValueError):graph.Graph([]).run(np.zeros((3,3,3),np.float32),Ctx(0,1,0,25,None,3,3,1))
        with self.assertRaises(ValueError):graph.Graph([{'type':'grade','exposure':99}]).run(np.zeros((96,64,3),np.float32),Ctx(0,1,0,25,None,64,96,1))
        with self.assertRaises(ValueError):graph.Graph([{'type':'grain','amount':{'audio':'mix','feature':'level'}}])
        for change in ({'cutout':True},{'layers':[{'type':'text','text':'X','behind_subject':True}]},{'post':[{'type':'shake'}]},{'layers':[{'type':'text','text':'X','track':{'kind':'point'}}]}):
            with self.assertRaises(ValueError):graph.check({'shots':[dict({'name':'bad','frames':1},**change)]})
    def test_public_graph_and_default_paths(self):
        import subprocess
        from .. import bench, graph, spec
        with scratch.TemporaryDirectory(prefix='studio-graph-cli-') as folder:
            root=Path(folder);bench.media_inputs(root/'inputs');path=root/'task.edit.json'
            document=bench._initial(bench.task('cue-gain'))
            for s in document['shots']:
                s['fx']=[{'type':'grade','exposure':1.1,'contrast':1.05,'saturation':.8},{'type':'transform','zoom':1.05}]
                s['post']=[{'type':'grain','amount':.02}]
            path.write_text(json.dumps(document))
            for name,flags in [('reference',[]),('graph',['--graph'])]:
                r=subprocess.run([str(bench.ROOT/'studio'),'render',str(path),'--draft','--out',str(root/(name+'.mp4')),'--workers','1']+flags,capture_output=True,text=True)
                self.assertEqual(r.returncode,0,r.stdout+r.stderr)
                side=json.loads(Path(str(root/(name+'.mp4'))+'.studio.json').read_text())
                self.assertEqual('render_graph' in side,name=='graph')
            E=spec.load(str(path));starts=[0,10];graph.check(E)
            def frames(edit):return [fr for _,_,fr in render.stream(edit,96,64,starts,[0,1],str(root),None)]
            ref=frames(E);alt=frames(dict(E,_graph_enabled=True))
            self.assertEqual(len(ref),20)
            for a,b in zip(ref,alt):
                errors=np.abs(a.astype(float)-b.astype(float));self.assertLessEqual(errors.max(),1);self.assertLessEqual(errors.mean(),.05)
            document['shots'][0]['post']=[{'type':'vhs'}];path.write_text(json.dumps(document))
            r=subprocess.run([str(bench.ROOT/'studio'),'render',str(path),'--draft','--graph','--out',str(root/'forbidden.mp4')],capture_output=True,text=True)
            self.assertNotEqual(r.returncode,0);self.assertIn('graph supports',r.stderr);self.assertFalse((root/'forbidden.mp4').exists())
            r=subprocess.run([str(bench.ROOT/'studio'),'render',str(path),'--graph','--shots','2-2','--stills','0','--out',str(root/'forbidden-stills')],capture_output=True,text=True)
            self.assertNotEqual(r.returncode,0);self.assertFalse((root/'forbidden-stills').exists())


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromModule(__import__(__name__,fromlist=['_'])).run(result)
    return check('round E cache/graph contracts',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d tests passed'%result.testsRun)
