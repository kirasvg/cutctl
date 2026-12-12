"""K1 independent code/range and real lossless decoder fixtures."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import numpy as np
from .. import scopes as S, scratch, runtime, fsutil


def video():
    return {'pix_fmt':'yuv444p','color_space':'bt709','color_transfer':'bt709','color_primaries':'bt709','color_range':'tv','field_order':'progressive'}


def planes():
    result=np.full((3,4,4),128,np.uint8);result[0]=[16,235,0,255]
    return result


def fixture(path,data=None,tagged=True):
    data=planes() if data is None else data
    if data.ndim==4:count,_,h,w=data.shape;payload=data.tobytes()
    else:count=2;_,h,w=data.shape;payload=data.tobytes()*2
    cmd=['ffmpeg','-v','error','-nostdin','-f','rawvideo','-pixel_format','yuv444p','-video_size','%dx%d'%(w,h),'-framerate','1','-i','-',
         '-frames:v',str(count),'-c:v','ffv1','-pix_fmt','yuv444p']
    if tagged:cmd+=['-vf','setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709','-colorspace','bt709','-color_trc','bt709','-color_primaries','bt709','-color_range','tv']
    p=subprocess.run(cmd+[str(path)],input=payload,capture_output=True)
    if p.returncode:raise ValueError(p.stderr.decode())


class ScopeTests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-scopes-test-');self.root=Path(self.temp.name).resolve()
        self.env=patch.dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'.studio-cache'));self.env.start()
    def tearDown(self):self.env.stop();self.temp.cleanup()
    def test_reference_graticules(self):
        for rng,low,high,scale in [('limited',16,235,224),('full',0,255,255)]:
            refs=S.graticules({'y_nominal':[low,high],'chroma_scale':scale})
            self.assertEqual(refs['waveform'],[(0,low),(50,(low+high)/2),(100,high)])
            red=next(t for t in refs['targets'] if t['label']=='R' and t['amplitude']==1.)
            self.assertAlmostEqual(red['code'][1],128+scale/2)
            self.assertAlmostEqual(red['code'][0],128-scale*.1145721061,places=6)
            small=next(t for t in refs['targets'] if t['label']=='R' and t['amplitude']==.75)
            self.assertAlmostEqual(small['code'][1]-128,.75*(red['code'][1]-128))
            self.assertLess(refs['skin_reference_end'][0],128);self.assertGreater(refs['skin_reference_end'][1],128)

    def test_exact_neutral_rails_excursions_and_bin_mass(self):
        acc=S.Accumulator(4,S.contract(video()));acc.add(planes());r=acc.stats()
        self.assertEqual(r['pixels'],16);self.assertEqual(r['fractions']['dark_luma'],.5)
        self.assertEqual(r['fractions']['y_at_or_below_black_rail'],.5)
        self.assertEqual(r['fractions']['y_at_or_above_white_rail'],.5)
        self.assertEqual(r['fractions']['y_below_nominal'],.25);self.assertEqual(r['fractions']['y_above_nominal'],.25)
        np.testing.assert_allclose(r['rgb_min'],[-16/219]*3);np.testing.assert_allclose(r['rgb_max'],[239/219]*3)
        self.assertEqual(r['rgb_below_nominal_fraction'],[.25]*3);self.assertEqual(r['rgb_above_nominal_fraction'],[.25]*3)
        self.assertEqual(int(acc.wave.sum()),16);self.assertEqual(int(acc.vector[128,128]),16)
        for i in range(3):
            self.assertEqual(int(acc.parade[i].sum()),16);self.assertEqual(int(acc.hist[i,0]),8);self.assertEqual(int(acc.hist[i,255]),8)
        full=S.Accumulator(4,S.contract(dict(video(),color_range='pc')));full.add(planes())
        self.assertEqual(full.stats()['fractions']['y_below_nominal'],0);self.assertEqual(full.stats()['fractions']['y_at_or_above_white_rail'],.25)
    def test_known_red_and_vector_axes(self):
        # Independently quantized BT.709 red: Y=63, Cb=102, Cr=240.
        red=np.array([[[63]],[[102]],[[240]]],np.uint8)
        acc=S.Accumulator(1,S.contract(video()));acc.add(red)
        self.assertEqual(np.argmax(acc.hist[0]),255);self.assertLessEqual(np.argmax(acc.hist[1]),1);self.assertLessEqual(np.argmax(acc.hist[2]),1)
        self.assertEqual(int(acc.vector[240,102]),1);self.assertEqual(int(acc.wave[63,0]),1)
    def test_unknown_hdr_depth_range_and_bounds_refuse(self):
        self.assertEqual(S.contract({'pix_fmt':'yuv420p'},'full')['range'],'full')
        for change in ({'color_transfer':'smpte2084'},{'color_primaries':'bt2020'},{'color_space':'smpte170m'},{'pix_fmt':'yuv420p10le'},{'field_order':'tt'}):
            with self.assertRaises(ValueError):S.contract(dict(video(),**change),'limited')
        with self.assertRaises(ValueError):S.contract({'pix_fmt':'yuv420p'})
        with self.assertRaises(ValueError):S.contract(dict(video(),color_range='pc'),'limited')
        for kwargs in ({'fps':True},{'duration':float('nan')},{'fps':12,'duration':300},{'max_side':0}):
            with self.assertRaises(ValueError):S.analyze('missing',self.root/'out',**kwargs)
    def test_real_lossless_decode_artifacts_schema_and_health(self):
        import jsonschema
        source=self.root/'fixture.mkv';fixture(source);before=source.read_bytes()
        out=self.root/'scopes';r=S.analyze(source,out,duration=2,fps=1)
        self.assertEqual(r['statistics']['frames'],2);self.assertEqual(r['statistics']['pixels'],32)
        self.assertEqual(r['statistics']['fractions']['y_below_nominal'],.25)
        self.assertEqual(r['statistics']['fractions']['y_above_nominal'],.25) # FFmpeg preserved head/footroom
        with np.load(out/'bins.npz',allow_pickle=False) as data:
            self.assertEqual(int(data['waveform_y'].sum()),32);self.assertEqual(int(data['vectorscope_cbcr'][128,128]),32)
        self.assertEqual(source.read_bytes(),before);self.assertEqual(r['findings'],[])
        self.assertEqual(S.health()['status'],'healthy-decode-and-accumulate')
        jsonschema.validate(r,json.loads((runtime.ROOT/'schemas'/'scopes.schema.json').read_text()))
        self.assertEqual(r['artifacts']['scopes.png']['sha256'],fsutil.sha256_file(out/'scopes.png'))
        with self.assertRaisesRegex(ValueError,'new scope output'):S.analyze(source,out)
        with patch.object(S.os,'statvfs',return_value=SimpleNamespace(f_bavail=1,f_frsize=1,f_bsize=1)):
            with self.assertRaisesRegex(ValueError,'20 MB reserve'):S.analyze(source,self.root/'no-space')
        self.assertFalse((self.root/'no-space').exists())
    def test_input_seek_bounds_observed_span(self):
        source=self.root/'timing.mkv';a=np.full((3,4,4),128,np.uint8);b=a.copy();a[0]=16;b[0]=235
        fixture(source,np.stack([a,b]));report=S.analyze(source,self.root/'late',start=1,duration=1,fps=1)
        self.assertEqual(report['statistics']['frames'],1);self.assertEqual(report['statistics']['fractions']['y_at_or_above_white_rail'],1)
        self.assertEqual(report['statistics']['fractions']['dark_luma'],0)

    def test_stream_errors_deadline_and_source_change_publish_nothing(self):
        for code,message in [("import sys;sys.stdout.buffer.write(b'abc')",'truncated'),("import sys;sys.exit(3)",'decoder failed'),("import time;time.sleep(5)",'deadline')]:
            started=time.monotonic()
            with self.assertRaisesRegex(ValueError,message):list(S.decoded([sys.executable,'-c',code],2,2,1,.15))
            self.assertLess(time.monotonic()-started,2)
        with self.assertRaisesRegex(ValueError,'marker') as error:
            list(S.decoded([sys.executable,'-c',"import sys;sys.stderr.write('x'*1000000+'marker');sys.exit(2)"],2,2,1,2))
        self.assertLess(len(str(error.exception)),4200)
        source=self.root/'fixture.mkv';fixture(source);real=fsutil.sha256_file;calls=[]
        def changing(path):
            if Path(path)==source:
                calls.append(1);return 'sha256:'+str(len(calls))*64
            return real(path)
        with patch.object(fsutil,'sha256_file',side_effect=changing):
            with self.assertRaisesRegex(ValueError,'Source changed'):S.analyze(source,self.root/'out',duration=2)
        self.assertFalse((self.root/'out').exists());self.assertEqual(S.health()['status'],'not-probed')
    def test_cli_confined_mcp_and_missing_tag_assumption(self):
        source=self.root/'fixture.mkv';fixture(source,tagged=False)
        cmd=runtime.command()+['scopes',str(source),'--out',str(self.root/'refused'),'--duration','2']
        p=subprocess.run(cmd,capture_output=True,text=True);self.assertEqual(p.returncode,1,p.stdout+p.stderr)
        self.assertFalse((self.root/'refused').exists())
        request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_scopes','arguments':{
            'file':str(source),'out':str(self.root/'mcp-out'),'duration':2,'assume_bt709':'limited','role':'rendered'}}}
        p=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(request)+'\n',capture_output=True,text=True)
        result=json.loads(p.stdout)['result'];self.assertFalse(result['isError'],result)
        summary=json.loads(result['content'][0]['text']);self.assertEqual(summary['frames'],2);self.assertFalse(summary['exhaustive'])
        r=json.loads((self.root/'mcp-out/report.json').read_text());self.assertTrue(r['signal']['assumed_fields'])
        self.assertEqual(r['source']['role_declared'],'rendered');self.assertLess(len(p.stdout),2000)


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(ScopeTests).run(result)
    return check('K1 scopes: exact code/range bins, real decode, refusals and confined CLI/MCP',result.wasSuccessful(),
                 '; '.join(t for _,t in result.failures+result.errors) or '%d fixture tests passed'%result.testsRun)
