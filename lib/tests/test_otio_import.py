"""Independent foreign OTIO fixture, exact source frame/audio timeline-offset oracle."""
import copy,json,subprocess,unittest,wave
from pathlib import Path
from unittest import mock
import numpy as np
from .. import doctor, fsutil, interchange as I, mcp, otio_import as T, render, runtime, scratch, sound, spec
from .test_talk_cleanup import fixture


def foreign(root):
    # Authored independently of Studio's OTIO exporter, including float RationalTime values.
    def rt(n,rate=25.):return {'OTIO_SCHEMA':'RationalTime.1','value':float(n),'rate':rate}
    def span(a,n,rate=25.):return {'OTIO_SCHEMA':'TimeRange.1','start_time':rt(a,rate),'duration':rt(n,rate)}
    def clip(name,file,a,n,rate=25.):return {'OTIO_SCHEMA':'Clip.1','name':name,'source_range':span(a,n,rate),'media_reference':{'OTIO_SCHEMA':'ExternalReference.1','target_url':file}}
    return {'OTIO_SCHEMA':'Timeline.1','name':'Independent cuts','metadata':{'comment':'Fixture authored without Studio exporter'},'tracks':{'OTIO_SCHEMA':'Stack.1','children':[
      {'OTIO_SCHEMA':'Track.1','kind':'Video','children':[clip('cut','source.mov',0,20),clip('cut','source.mov',40,20)]},
      {'OTIO_SCHEMA':'Track.1','kind':'Audio','children':[{'OTIO_SCHEMA':'Gap.1','source_range':span(0,5)},clip('voice','voice.wav',0,38400,48000.)]}]}}


class ImportTests(scratch.TestCase):
    measurements={}
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-c0-');self.root=Path(self.tmp.name).resolve();_,self.source,self.pcm=fixture(self.root)
        self.doc=foreign(self.root);self.path=self.root/'foreign.otio';self.write(self.doc)
    def tearDown(self):self.tmp.cleanup()
    def write(self,doc):self.path.write_text(json.dumps(doc,indent=2)+'\n')
    def imported(self,name='imported',**kw):return T.import_file(self.path,self.root/name,96,64,25,**dict({'target_lufs':-20,'audio_policy':'clip_fades'},**kw))
    def cli(self,*args):
        r=subprocess.run(runtime.command()+list(args),capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stdout+r.stderr);return json.loads(r.stdout)

    def test_frame_pcm_offset_and_roundtrip(self):
        originals={p:p.read_bytes() for p in (self.path,self.source,self.root/'voice.wav')};r=self.imported();e=spec.load(r['edit']);self.assertEqual(spec.check(e)[0],[])
        self.assertEqual([s['name'] for s in e['shots']],['cut','cut (2)']);self.assertTrue(all(s['keep_audio'] is False for s in e['shots']))
        actual=[];g=0
        for s in e['shots']:actual.extend(render.shot_frames(s,e,96,64,g,str(self.root),{}));g+=s['frames']
        raw=subprocess.run(['ffmpeg','-v','error','-i',str(self.source),'-pix_fmt','rgb24','-f','rawvideo','-'],capture_output=True,check=True).stdout
        decoded=np.frombuffer(raw,np.uint8).reshape(-1,64,96,3);oracle=np.concatenate([decoded[:20],decoded[40:60]])
        err=int(np.max(np.abs(np.stack(actual).astype(int)-oracle.astype(int))));self.assertLessEqual(err,1)
        audio=np.zeros((40*1920,2),np.float32);part=self.pcm[:20*1920].copy();ramp=np.linspace(0,1,576,dtype=np.float32)[:,None];part[:576]*=ramp;part[-576:]*=ramp[::-1];audio[5*1920:25*1920]=part
        buses=sound.build(e,e['shots']);self.assertEqual(buses['sfx'].tobytes(),audio.tobytes());self.assertFalse(np.any(buses['location']))
        report=json.loads(Path(r['report']).read_text());self.assertEqual(report['model_roundtrip'],'passed');self.assertTrue(any(x['status']=='conversion' for x in report['constructs']))
        r2=T.import_file(r['timeline'],self.root/'reimported',96,64,25)
        self.assertEqual(report['semantic_signature'],json.loads(Path(r2['report']).read_text())['semantic_signature'])
        for p,b in originals.items():self.assertEqual(p.read_bytes(),b)
        self.measurements.update(frames=40,pixel_max_error=err,audio_samples=76800,audio_offset_samples=9600,pcm_byte_exact=True,source_bytes_unchanged=True,canonical_reimport_equal=True)

    def test_refusals_never_publish(self):
        v=lambda d:d['tracks']['children'][0]['children'];a=lambda d:d['tracks']['children'][1]['children']
        cases=[]
        def case(name,fn):d=copy.deepcopy(self.doc);fn(d);cases.append((name,d))
        case('source-offset',lambda d:a(d)[1]['source_range']['start_time'].update(value=1920))
        case('offgrid',lambda d:a(d)[0]['source_range']['duration'].update(value=2.5))
        case('video-gap',lambda d:v(d)[0].update(OTIO_SCHEMA='Gap.1'))
        case('effect',lambda d:v(d)[0].update(effects=[{'OTIO_SCHEMA':'Effect.1'}]))
        case('marker',lambda d:v(d)[0].update(markers=[{}]))
        case('disabled',lambda d:v(d)[0].update(enabled=False))
        case('unknown-meta',lambda d:v(d)[0].update(metadata={'speed':2}))
        case('nested',lambda d:v(d)[0].update(OTIO_SCHEMA='Stack.1'))
        case('remote',lambda d:v(d)[0]['media_reference'].update(target_url='https://example.org/video.mov'))
        case('overrun',lambda d:v(d)[0]['source_range']['duration'].update(value=1000))
        case('available',lambda d:v(d)[0]['media_reference'].update(available_range=I.tr(0,200,25)))
        case('second-video',lambda d:d['tracks']['children'][1].update(kind='Video'))
        case('bad-oep',lambda d:d.update(metadata={'oep':[]}))
        for name,d in cases:
            with self.subTest(name=name):
                self.write(d);before=self.path.read_bytes()
                with self.assertRaises(T.Refused):self.imported(name)
                self.assertFalse((self.root/name).exists());self.assertEqual(self.path.read_bytes(),before)
        self.write(self.doc)
        for args in ({'audio_policy':None},{'target_lufs':None}):
            with self.assertRaises(T.Refused):self.imported(**args)
        for size in ((95,64,25),(96,64,24),(96,64,29)):
            with self.assertRaises(T.Refused):T.import_file(self.path,self.root/'badsize',*size,target_lufs=-20,audio_policy='clip_fades')
        self.measurements['refusal_cases']=len(cases)+5

    def test_existing_output_race_and_source_change(self):
        out=self.root/'exists';out.mkdir();(out/'person.txt').write_text('keep')
        with self.assertRaises(T.Refused):self.imported('exists')
        self.assertEqual((out/'person.txt').read_text(),'keep')
        original=I.studio_model
        def changed(*args):
            m=original(*args);self.source.write_bytes(self.source.read_bytes()+b'changed');return m
        with mock.patch.object(I,'studio_model',changed):
            with self.assertRaises(T.Refused):self.imported('stale')
        self.assertFalse((self.root/'stale').exists())
        # Simulate a concurrent empty target appearing after validation: exclusive mkdir refuses.
        source_bytes=self.source.read_bytes();self.source.write_bytes(source_bytes[:-7])
        original_mkdir=Path.mkdir;target=self.root/'raced'
        def raced(p,*args,**kw):
            if p==target:original_mkdir(target)
            return original_mkdir(p,*args,**kw)
        with mock.patch.object(Path,'mkdir',raced):
            with self.assertRaises(FileExistsError):self.imported('raced')
        self.assertEqual(list(target.iterdir()),[])

    def test_sample_boundary_and_canonical_feedback(self):
        # 29/25*48000 is 55679.99999999999 in binary float: do not lose a sample.
        pcm=np.full((80*1920,2),1234,np.int16)
        with wave.open(str(self.root/'voice.wav'),'wb') as f:f.setnchannels(2);f.setsampwidth(2);f.setframerate(48000);f.writeframes(pcm.tobytes())
        self.doc['tracks']['children'][1]['children'][1]['source_range']['duration']['value']=29*1920
        self.write(self.doc);r=self.imported();e=spec.load(r['edit']);actual=sound.build(e,e['shots'])['sfx']
        expected=np.zeros((40*1920,2),np.float32);part=pcm[:29*1920].astype(np.float32)/32768;ramp=np.linspace(0,1,576,dtype=np.float32)[:,None];part[:576]*=ramp;part[-576:]*=ramp[::-1];expected[5*1920:34*1920]=part
        self.assertEqual(actual.tobytes(),expected.tobytes())
        for fps in range(1,121):
            if 48000%fps:continue
            for n in range(1,120*fps+1):self.assertEqual(int(T.sample_duration(n,fps)*48000),n*(48000//fps))
        canonical=json.loads(Path(r['timeline']).read_text());canonical['metadata']['oep']['feedback']['keeps']=[1]
        self.write(canonical)
        with self.assertRaises(T.Refused):self.imported('protected',target_lufs=None,audio_policy=None)
        self.assertFalse((self.root/'protected').exists())
        for raw in ('{"OTIO_SCHEMA":"Timeline.1","OTIO_SCHEMA":"other"}', '{"OTIO_SCHEMA":"Timeline.1","metadata":NaN}'):
            self.path.write_text(raw)
            with self.assertRaises(T.Refused):self.imported('malformed')
            self.assertFalse((self.root/'malformed').exists())
        self.measurements.update(all_supported_frame_durations_sample_exact=True,ulp_boundary_pcm_byte_exact=True,canonical_feedback_refused=True,duplicate_json_keys_refused=True)

    def test_independent_executor(self):
        r=self.imported();out=self.root/'independent.mp4';result=self.cli('execute',r['timeline'],'--out',str(out))
        self.assertEqual(result['status'],'ok')
        def decoded(path):
            raw=subprocess.run(['ffmpeg','-v','error','-i',str(path),'-pix_fmt','rgb24','-f','rawvideo','-'],capture_output=True,check=True).stdout
            return np.frombuffer(raw,np.uint8).reshape(-1,64,96,3)
        source=decoded(self.source);expected=np.concatenate([source[:20],source[40:60]]);actual=decoded(out);self.assertEqual(len(actual),40)
        mae=float(np.abs(actual.astype(float)-expected).mean());self.assertLess(mae,2.)
        pcm=subprocess.run(['ffmpeg','-v','error','-i',str(out),'-vn','-ac','2','-ar','48000','-f','f32le','-'],capture_output=True,check=True).stdout
        pcm=np.frombuffer(pcm,np.float32).reshape(-1,2)
        pre=float(np.sqrt(np.mean(pcm[:8000]**2)));active=float(np.sqrt(np.mean(pcm[12000:40000]**2)));tail=float(np.sqrt(np.mean(pcm[52000:74000]**2)))
        self.assertLess(pre,.0001);self.assertGreater(active,.01);self.assertLess(tail,.0001)
        self.measurements.update(independent_executor_frames=40,independent_executor_pixel_mae=mae,independent_audio_rms={'before':pre,'active':active,'after':tail})

    def test_real_cli_mcp_health_and_structured_refusal(self):
        args=['import-otio',str(self.path),'--out',str(self.root/'cli'),'--width','96','--height','64','--fps','25','--audio-policy','clip_fades','--target-lufs','-20']
        self.assertEqual(self.cli(*args)['shots'],2)
        msg={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_import_otio','arguments':{'file':str(self.path),'out':str(self.root/'mcp'),'width':96,'height':64,'fps':25,'audio_policy':'clip_fades','target_lufs':-20}}}
        r=subprocess.run(runtime.command()+['--workspace',str(self.root),'mcp'],input=json.dumps(msg)+'\n',capture_output=True,text=True);data=json.loads(r.stdout)['result'];self.assertFalse(data['isError'],data);self.assertEqual(json.loads(data['content'][0]['text'])['audio_clips'],1)
        msg['params']['arguments'].update(file=str(self.root/'mcp/timeline.otio'),out=str(self.root/'mcp-reimport'))
        r=subprocess.run(runtime.command()+['--workspace',str(self.root),'mcp'],input=json.dumps(msg)+'\n',capture_output=True,text=True);data=json.loads(r.stdout)['result'];self.assertFalse(data['isError'],data)
        self.assertEqual(json.loads((self.root/'mcp/import-report.json').read_text())['semantic_signature'],json.loads((self.root/'mcp-reimport/import-report.json').read_text())['semantic_signature'])
        bad=copy.deepcopy(self.doc);bad['tracks']['children'][0]['children'][0]['effects']=[{}];self.write(bad)
        args[3]=str(self.root/'refused');r=subprocess.run(runtime.command()+args,capture_output=True,text=True);self.assertEqual(r.returncode,1,r.stdout+r.stderr);ref=json.loads(r.stdout);self.assertFalse(ref['inventory_complete']);self.assertEqual(ref['constructs'][-1]['status'],'refused');self.assertFalse((self.root/'refused').exists())
        self.assertEqual(doctor.availability()['otio_import']['health']['status'],'fixture-time-pass')
        self.measurements.update(real_cli=True,confined_mcp=True,structured_refusal=True)


def run(tmp,check):
    r=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(ImportTests).run(r)
    return check('C0 strict foreign OTIO: independent cuts/PCM offsets, exact model roundtrip, refusals/no-clobber and real CLI/MCP',r.wasSuccessful(),'; '.join(t for _,t in r.errors+r.failures) or json.dumps(ImportTests.measurements))
