"""I1 mapping/transfer/cache oracles; simulated interpolation is not VT quality."""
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
from PIL import Image
from .. import vt_flow as V, render, spec, native, runtime, scratch, fsutil, mcp


def shot():return {'name':'flow','source':'main','frames':4,'speed':.5,'interpolation':'flow','flow_backend':'vt'}

def make_video(path,w=64,h=64,n=8):
    images=[]
    for i in range(n):
        frame=np.full((h,w,3),[30,70,120],np.uint8);frame[8:24,4+i*3:16+i*3]=[220,150,40];images.append(frame)
    subprocess.run(render._encoder(w,h,25,1,str(path)),input=np.stack(images).tobytes(),capture_output=True,check=True)


class FlowTests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-i1-test-');self.root=Path(self.temp.name).resolve();self.source=self.root/'source.mp4';make_video(self.source)
        self.helper=self.root/'helper';self.helper.write_bytes(b'fixture');self.calls=0
        self.cache=patch.object(runtime,'cache_dir',return_value=self.root/'cache');self.cache.start();self.addCleanup(self.cache.stop)
        self.real_execute=native.execute
        self.provenance={'helper_source_sha256':'fixture-source','helper_binary_sha256':'fixture-binary','compiler':'fixture compiler','platform_kernel':'fixture kernel','helper_compiled':False}
    def tearDown(self):self.temp.cleanup()
    def execute(self,argv,timeout):
        if str(argv[0])==str(self.helper):
            self.calls+=1;_,_,inp,out,w,h,m,n,num,den,fps=argv;w,h,m,n,num,den=map(int,(w,h,m,n,num,den))
            with Path(inp).open('rb') as source,Path(out).open('wb') as target:
                # Tiny reference fixture can load 3 small frames; production helper
                # streams 2 references. This is a deliberately simulated linear blend.
                frames=np.frombuffer(source.read(),dtype='<f2').reshape(m,h,w,4).astype(np.float32)
                for i in range(n):
                    index,remainder=divmod(i*num,den);phase=remainder/den
                    target.write(((1-phase)*frames[index]+phase*frames[index+1]).astype('<f2').tobytes())
            result={'status':'processed','metadata':{'revision':1},'frames':n,'interpolated_frames':sum(i*num%den!=0 for i in range(n)),'peak_rss_bytes':123,'fixture':'simulated linear blend, not VT'}
            return json.dumps(result).encode(),.1
        return self.real_execute(argv,timeout)
    def prepared(self,cfg=None,w=64,h=64):
        with patch.object(native,'build',return_value=(self.helper,self.provenance)),patch.object(native,'execute',side_effect=self.execute):
            return V.prepare(self.source,cfg or shot(),w,h,25)
    def test_half_transfer_all_levels_endpoints_and_nonfinite_refusal(self):
        values=np.arange(256,dtype=np.uint8);expected=np.tile(values,(1,1,3)).reshape(1,256,3);raw=self.root/'input.rgb';raw.write_bytes(expected.tobytes())
        V.encode_linear(raw,self.root/'half',256,1,1);report=V.decode_linear(self.root/'half',self.root/'roundtrip',256,1,1)
        self.assertEqual(raw.read_bytes(),(self.root/'roundtrip').read_bytes());self.assertEqual(report['below_linear_zero_channels'],0)
        half=np.ones((1,256,4),dtype='<f2');half[0,0,0]=float('nan');(self.root/'bad').write_bytes(half.tobytes())
        with self.assertRaisesRegex(ValueError,'Nonfinite'):V.decode_linear(self.root/'bad',self.root/'bad.rgb',256,1,1)
        half[0,0,0]=0;half[0,0,3]=.5;(self.root/'bad').write_bytes(half.tobytes())
        with self.assertRaisesRegex(ValueError,'alpha'):V.decode_linear(self.root/'bad',self.root/'bad.rgb',256,1,1)
    def test_rational_schedule_handles_and_refusals(self):
        request=V.validate(dict(shot(),frames=51,speed=.58),64,64,25)
        self.assertEqual(request['speed_ratio'],[29,50]);self.assertEqual(request['input_frames'],31)
        for updates in ({'speed':1},{'speed':.1},{'speed':{'from':.5,'to':.8}},{'frames':121},{'frames':True},{'reverse':True},{'_source_frames':[0,1]},{'step':2},{'hold':True},{'type':'panel'},{'in_s':.01},{'focus':[2,.5]}):
            with self.assertRaises(ValueError):V.validate(dict(shot(),**updates),64,64,25)
        for dimensions in ((63,64,25),(64,64,29.97),(1922,1080,25)):
            with self.assertRaises(ValueError):V.validate(shot(),*dimensions)
        with self.assertRaisesRegex(ValueError,'handle'):V.source_contract(self.source,V.validate(dict(shot(),in_s=.28),64,64,25))
    def test_lossless_cache_and_integer_frame_oracle(self):
        path,evidence=self.prepared();self.assertFalse(evidence['cache_hit']);self.assertEqual(self.calls,1)
        with patch.object(render.media,'HW',[]):
            data=np.stack(list(render._decode_linear(path,{'frames':4},64,64,25)))
            original=np.stack(list(render._decode_linear(str(self.source),{'frames':3},64,64,25)))
        self.assertTrue(np.array_equal(data[0],original[0]));self.assertTrue(np.array_equal(data[2],original[1]))
        again,hit=self.prepared();self.assertEqual(again,path);self.assertTrue(hit['cache_hit']);self.assertEqual(self.calls,1)
        with Path(path).open('ab') as file:file.write(b'corrupt')
        self.prepared();self.assertEqual(self.calls,2)
        self.prepared(dict(shot(),focus=[.2,.5]));self.assertEqual(self.calls,3)
    def test_native_failure_source_change_and_disk_no_publish(self):
        def failed(argv,timeout):
            if str(argv[0])==str(self.helper):raise native.Unavailable('fixture processor failed; no fallback')
            return self.real_execute(argv,timeout)
        with patch.object(native,'build',return_value=(self.helper,self.provenance)),patch.object(native,'execute',side_effect=failed):
            with self.assertRaisesRegex(ValueError,'no fallback'):V.prepare(self.source,shot(),64,64,25)
        self.assertFalse(list((self.root/'cache/vt-flow').glob('*/manifest.json')))
        def changed(argv,timeout):
            result=self.execute(argv,timeout)
            if str(argv[0])==str(self.helper):self.source.write_bytes(self.source.read_bytes()+b'changed')
            return result
        with patch.object(native,'build',return_value=(self.helper,self.provenance)),patch.object(native,'execute',side_effect=changed):
            with self.assertRaisesRegex(ValueError,'Source changed'):V.prepare(self.source,shot(),64,64,25)
        self.assertFalse(list((self.root/'cache/vt-flow').glob('*/manifest.json')))
        with patch.object(native,'build',return_value=(self.helper,self.provenance)),patch.object(V.os,'statvfs') as space:
            space.return_value.f_bavail=0;space.return_value.f_frsize=4096
            with self.assertRaisesRegex(ValueError,'scratch'):V.prepare(self.source,shot(),64,64,25)
    def test_signal_refusals_and_unchanged_ffmpeg_route(self):
        raw,_=self.real_execute(['ffprobe','-v','error','-show_streams','-of','json',str(self.source)],15);base=json.loads(raw)
        for update in ({'color_transfer':'smpte2084'},{'color_primaries':'unknown'},{'field_order':'unknown'},{'pix_fmt':'yuv420p10le'},{'avg_frame_rate':'24/1'},{'start_time':'1'}):
            candidate=copy.deepcopy(base);candidate['streams'][0].update(update)
            with patch.object(native,'execute',return_value=(json.dumps(candidate).encode(),.1)):
                with self.assertRaises(ValueError):V.source_contract(self.source,V.validate(shot(),64,64,25))
        with patch.object(V,'prepare') as prepare:
            a=np.stack(list(render._decode(str(self.source),{'frames':4,'speed':.5,'interpolation':'flow'},64,64,25)))
            b=np.stack(list(render._decode(str(self.source),{'frames':4,'speed':.5,'interpolation':'flow','flow_backend':'ffmpeg'},64,64,25)))
            self.assertTrue(np.array_equal(a,b));prepare.assert_not_called()
    def test_schema_renderer_evidence_and_public_refusals(self):
        from .. import schema
        import jsonschema
        doc={'canvas':{'width':64,'height':64,'fps':25},'seed':7,'profile':'neutral','sources':{'main':str(self.source)},'shots':[shot()]}
        field=schema.build(shared=False)['properties']['shots']['items']['properties']['flow_backend']
        jsonschema.validate('vt',field)
        with self.assertRaises(jsonschema.ValidationError):jsonschema.validate('unknown',field)
        edit=spec.load(str(self.root/'edit.json'),document=doc);self.assertFalse(spec.check(edit)[0])
        cached,evidence=self.prepared()
        with patch.object(V,'prepare',return_value=(cached,evidence)):
            result=render.run(edit,str(self.root/'stills'),stills=[0,1])
        self.assertEqual(result['checks']['vt_flow'][0]['backend'],'vt');self.assertEqual(len(result['stills']),2)
        self.assertEqual(mcp._args('studio_flow_probe',{'width':540,'height':960}),['flow-probe','--width','540','--height','960'])
        p=subprocess.run(runtime.command()+['flow-probe','--width','1'],capture_output=True,text=True);self.assertEqual(p.returncode,1);self.assertEqual(json.loads(p.stdout)['status'],'unavailable')
        doc['shots'][0]['speed']={'from':.5,'to':.8};edit=spec.load(str(self.root/'edit.json'),document=doc)
        self.assertTrue(any('constant speed' in x for x in spec.check(edit)[0]))


def run(tmp,check,skip):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(FlowTests).run(result)
    ok=check('I1 rational VT mapping, half-transfer, cache/no-write guards and renderer routing',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d tests passed'%result.testsRun)
    if sys.platform!='darwin' or tuple(int(x) for x in (platform.mac_ver()[0] or '0').split('.')[:2])<(15,4):
        skip('I1 native VT flow','requires macOS 15.4+; no native processing');return ok
    with patch.dict(os.environ,STUDIO_CACHE_DIR=os.environ.get('STUDIO_VT_FLOW_TEST_CACHE',str(Path(tmp)/'vt-flow-cache'))):
        p=V.probe();ok &= check('I1 actual VT configuration probe (not processing)',p.get('status')=='probe-only',json.dumps(p))
        metadata=p.get('metadata',{})
        if not metadata.get('processor_supported') or not metadata.get('configuration_created'):
            skip('I1 native VT processing','processor/configuration unavailable here; no fallback');return ok
        source=Path(tmp)/'vt-flow-native.mp4';make_video(source,540,960,8)
        try:
            path,evidence=V.prepare(source,dict(shot(),frames=6),540,960,25)
            ok &= check('I1 actual bounded native processing transport',Path(path).is_file() and evidence['generation']['native']['interpolated_frames']==3,json.dumps(evidence['generation']))
            skip('I1 native motion quality','transport only; real occlusion/cut/limb comparisons, repeated native determinism and human tolerance remain unverified')
        except (OSError,ValueError) as exc:
            # Known device/service denials stay explicit; unexpected algorithm or
            # transport failures must not silently become a successful integration.
            if any(word in str(exc) for word in ('Cannot allocate','unsupported','unavailable','not supported','VideoToolbox','VTFrameProcessor','Error Domain')):
                skip('I1 native VT processing',str(exc)[-1500:])
            else:ok &= check('I1 native VT processing transport',False,str(exc))
    return ok
