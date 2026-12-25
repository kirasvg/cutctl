"""Plain-cut map conformance: cumulative timing, decoded cuts/PCM, hard refusals."""
import copy
import json
import os
from pathlib import Path
import subprocess
import shutil
import unittest
import wave
from fractions import Fraction
import numpy as np
from PIL import Image
from .. import diagnostics as D, doctor, ops, render, runtime, scratch, spec, schema, tempo_profile
from .test_plain_cuts import make_source, frame
from .test_operation_conformance import tree


class TempoProfileTests(scratch.TestCase):
    measurements = {}

    @classmethod
    def setUpClass(cls):
        cls._scratch_failed = False
        cls.shared = scratch.TemporaryDirectory(owner=cls, prefix='studio-k5b1-source-')
        cls.root = Path(cls.shared.name).resolve()
        cls.source, _ = make_source(cls.root, 25)

    @classmethod
    def tearDownClass(cls):
        cls.shared.cleanup()

    def setUp(self):
        self.tmp = scratch.TemporaryDirectory(prefix='studio-k5b1-')
        self.work = Path(self.tmp.name).resolve()
        self.path = self.work / 'edit.json'
        self.music = self.work / 'absolute.wav'
        pcm = np.zeros(48000, np.int16)
        t = np.arange(4800) / 48000
        pcm[:4800] = np.int16(.1 * np.sin(2 * np.pi * 1000 * t) * 32767)
        pcm[24000:28800] = pcm[:4800]  # second absolute event after the tempo change
        with wave.open(str(self.music), 'wb') as f:
            f.setnchannels(1); f.setsampwidth(2); f.setframerate(48000); f.writeframes(pcm.tobytes())

    def tearDown(self):
        self.tmp.cleanup()

    def document(self):
        return {'canvas': {'width': 96, 'height': 64, 'fps': 25}, 'profile': 'neutral',
                'tempo_map': [{'beat': 0, 'bpm': 120}, {'beat': 1.5, 'bpm': 60}],
                'sources': {'main': str(self.source)},
                'shots': [{'id': 'shot_a', 'name': 'A', 'source': 'main', 'in_s': 0, 'beats': 1},
                          {'id': 'shot_b', 'name': 'B', 'source': 'main', 'in_s': .8, 'beats': 1},
                          {'id': 'shot_c', 'name': 'C', 'source': 'main', 'in_s': 1.2, 'frames': 5},
                          {'id': 'shot_d', 'name': 'D', 'source': 'main', 'in_s': .4, 'beats': .4}],
                'audio': {'target_lufs': -20, 'music': {'file': str(self.music), 'start_s': .5}}}

    def write(self, document):
        self.path.write_text(json.dumps(document, indent=2) + '\n')

    def cli(self, *args, ok=True):
        r = subprocess.run(runtime.command() + list(args), capture_output=True, text=True,
                           env=dict(os.environ, STUDIO_CACHE_DIR=str(self.work / 'cache')))
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        else:
            self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_literal_mixed_timing_manifest_and_stale_refusal(self):
        self.write(self.document()); e = spec.load(str(self.path))
        # 0..1=.5 s ->12; beat2=1.25 s ->31; +5 explicit ->36;
        # re-anchor at 1.44s (beat2.19); +.4 ->1.84s ->46, not from ideal1.25.
        self.assertEqual([s['frames'] for s in e['shots']], [12, 19, 5, 10])
        self.assertEqual([(s['start_frame'], s['end_frame']) for s in e['_tempo']['shots']], [(0,12),(12,31),(31,36),(36,46)])
        self.assertEqual(e['_tempo']['shots'][2]['end_beat'], '219/100')
        self.assertFalse(spec.check(e)[0])
        altered = copy.deepcopy(e); altered['shots'][1]['frames'] += 1
        self.assertTrue(any('stale' in row for row in spec.check(altered)[0]))
        altered = copy.deepcopy(e); altered['_tempo']['total_frames'] += 1
        self.assertTrue(any('manifest' in row for row in spec.check(altered)[0]))
        import jsonschema
        local = schema.build(); local.pop('$id', None)
        jsonschema.Draft7Validator(local).validate(self.document())
        self.assertEqual(schema.build(), json.loads((runtime.ROOT /'schemas'/'edit.schema.json').read_text()))
        self.assertEqual(doctor.availability()['tempo_map_plain_cuts']['health']['status'], 'fixture-timing-pass')

    def test_raw_encoded_boundaries_and_absolute_music_pcm(self):
        self.write(self.document()); checked = json.loads(self.cli('check', str(self.path), '--json').stdout)
        self.assertEqual(checked['tempo_timing']['total_frames'], 46)
        e = spec.load(str(self.path)); expected = list(range(12)) + list(range(20,39)) + list(range(30,35)) + list(range(10,20))
        raw = []; start = 0
        for shot in e['shots']:
            raw.extend(render.shot_frames(shot, e, 96, 64, start, str(self.work))); start += shot['frames']
        raw_mae = max(float(np.abs(a.astype(float)-frame(i)).mean()) for a,i in zip(raw, expected))
        self.assertEqual(len(raw), 46); self.assertLess(raw_mae, 1)
        out = self.work / 'mapped.mp4'
        self.cli('render', str(self.path), '--draft', '--out', str(out), '--workers', '1')
        self.assertEqual(json.loads(Path(str(out)+'.studio.json').read_text())['tempo_timing'], e['_tempo'])
        data = subprocess.run(['ffmpeg','-v','error','-i',str(out),'-an','-f','rawvideo','-pix_fmt','rgb24','-'], capture_output=True, check=True).stdout
        images = np.frombuffer(data, np.uint8).reshape(-1,64,96,3)
        self.assertEqual(len(images),46)
        mae = max(float(np.abs(a.astype(float)-frame(i)).mean()) for a,i in zip(images, expected)); self.assertLess(mae,3)
        stems = out.with_name('mapped_stems')
        with wave.open(str(stems / 'score.wav'), 'rb') as f:
            self.assertEqual(f.getnframes(), 88320)
            pcm = np.frombuffer(f.readframes(f.getnframes()), np.int16).reshape(-1,2).mean(1)
        active = np.flatnonzero(np.abs(pcm)>10)
        self.assertGreater(len(active),100)
        with wave.open(str(self.music), 'rb') as f:
            original = np.frombuffer(f.readframes(f.getnframes()), np.int16).astype(float)
        # Existing absolute-music placement applies a 12 ms linear edge fade.
        original[:576] *= np.linspace(0, 1, 576)
        original[-576:] *= np.linspace(1, 0, 576)
        expected_pcm = np.zeros_like(pcm); expected_pcm[24000:24000+len(original)] = original
        gain = float(expected_pcm @ pcm / (expected_pcm @ expected_pcm))
        error = float(np.sqrt(np.mean((pcm - expected_pcm * gain)**2)) / 32768)
        self.assertGreater(gain, .001); self.assertLess(error, 2/32768)
        self.assertLess(float(np.max(np.abs(pcm[:24000]))), 1)
        self.assertLess(float(np.max(np.abs(pcm[28800:48000]))), 1)
        self.assertLess(float(np.max(np.abs(pcm[52800:]))), 1)
        decoded = subprocess.run(['ffmpeg','-v','error','-i',str(out),'-vn','-ac','1','-ar','48000','-f','f32le','-'],
                                 capture_output=True, check=True).stdout
        audio = np.frombuffer(decoded, np.float32)
        self.assertGreaterEqual(len(audio),88320)
        blocks = audio[:(len(audio)//240)*240].reshape(-1,240)
        rms = np.sqrt(np.mean(blocks**2,axis=1)); anchors=[]
        for at in (.5,1.):
            lo,hi=round((at-.05)*200),round((at+.15)*200)
            window=rms[lo:hi];strong=np.flatnonzero(window>.25*window.max())
            self.assertGreater(len(strong),0)
            estimate=(lo+int(strong[0]))/200;anchors.append(estimate)
            self.assertLessEqual(abs(estimate-at),.015)  # AAC envelope/5 ms measurement bins
        self.measurements.update(frames=46, raw_worst_frame_mae=raw_mae, encoded_worst_frame_mae=mae,
                                 score_samples=88320, absolute_music_active_samples=[int(active[0]),int(active[-1])], absolute_pcm_rmse=error,
                                 decoded_aac_event_seconds=anchors)

    def test_unsupported_features_zero_frames_bad_map_and_hard_handles(self):
        base = self.document(); cases=[]
        d=copy.deepcopy(base);d['bpm']=120;cases.append(d)
        # Things that would have to guess a beat: recipes, word cycles beside other layers, pulses inside a panel.
        pulse={'base':1,'pulse':.1,'every':1}
        for k,v in (('recipe','kinetic_words'),('layers',[{'type':'text','text':'A','size':.1},{'type':'text','words':['A','B'],'size':.1}]),
                    ('layers',[{'type':'panel','source':'main','box':[0,0,1,1],'scale':pulse}]),('focus',[pulse,.5])):
            d=copy.deepcopy(base);d['shots'][0][k]=v;cases.append(d)
        for k,v in (('drums',[]),('chords',[])):
            d=copy.deepcopy(base);d['audio'][k]=v;cases.append(d)
        d=copy.deepcopy(base);d['shots'][0]['frames']=10;cases.append(d)
        d=copy.deepcopy(base);d['shots'][0]['beats']=.001;cases.append(d)
        d=copy.deepcopy(base);d['tempo_map']=[{'beat':1,'bpm':120}];cases.append(d)
        d=copy.deepcopy(base);d['canvas']['fps']=29.97;cases.append(d)
        d=copy.deepcopy(base);d['shots'][0]['beats']=float('nan');cases.append(d)
        for d in cases:
            self.write(d)
            with self.assertRaises(ValueError):spec.load(str(self.path))
        for start in (2.,.001,20000.04):
            d=copy.deepcopy(base);d['shots'][1]['in_s']=start;self.write(d)
            errors=spec.check(spec.load(str(self.path)))[0];self.assertTrue(errors)
        # Hard overrun refuses before creating a render, not a warning/frozen frame.
        d=copy.deepcopy(base);d['shots'][1]['in_s']=2.;self.write(d)
        refused=self.work/'refused.mp4';self.cli('render',str(self.path),'--draft','--out',str(refused),ok=False)
        self.assertFalse(refused.exists())

    def test_everything_else_equals_written_out_frames(self):
        """The map only sets shot lengths, so the picture and sound match an edit with those lengths typed in."""
        d=self.document();a,b,c,e=d['shots']
        a.update(keep_audio=False,fx=[{'type':'grade','contrast':1.2}],post=[{'type':'film_grain','amount':.05}],speed=.5)
        b.update(beats=2,layers=[{'type':'text','text':'HI','size':.3,'at':[.5,.5],'in':{'type':'slam','frames':4}}])
        c.update(fx=[{'type':'grade','exposure':{'from':1,'to':1.4}}]);e.update(beats=1,transition={'type':'dissolve','frames':3})
        d['audio']['sfx']=[{'type':'impact','shot':'B','frame':2}]
        mapped=spec.load(str(self.path),document=copy.deepcopy(d));self.assertEqual(spec.check(mapped)[0],[])
        self.assertEqual(mapped['_tempo']['profile'],'frame-timed-v1')
        plain=copy.deepcopy(d);plain.pop('tempo_map')
        for s,m in zip(plain['shots'],mapped['shots']):s.pop('beats',None);s['frames']=m['frames']
        plain=spec.load(str(self.path),document=plain);self.assertEqual(spec.check(plain)[0],[])
        def pictures(E):
            starts=np.cumsum([0]+[s['frames'] for s in E['shots']])[:-1].tolist()
            return [fr.copy() for _,_,fr in render.stream(E,96,64,starts,range(len(E['shots'])),str(self.work),None)]
        x,y=pictures(mapped),pictures(plain)
        self.assertEqual(len(x),mapped['_tempo']['total_frames']);self.assertTrue(all(np.array_equal(p,q) for p,q in zip(x,y)))
        from .. import sound
        x,y=sound.build(mapped,mapped['shots']),sound.build(plain,plain['shots'])
        self.assertTrue(all(np.array_equal(x[k],y[k]) for k in x))

    def test_pulses_in_any_effect_follow_the_map(self):
        d=self.document();d['shots']=[{'name':'A','beats':4,'background':{'color':'#204060'},'layers':[
            {'type':'rect','at':[.5,.5],'size':[.2,.2],'color':'#ffffff'}],'post':[{'type':'transform','zoom':{'base':1,'pulse':.5,'every':1,'decay':1}},{'type':'film_grain','amount':.01}]}]
        e=spec.load(str(self.path),document=d)
        errors=spec.check(e)[0]
        self.assertEqual(errors,[]);self.assertIn('pulse_clock',e['_tempo'])
        from ..ease import Ctx,val
        from ..tempo import TempoMap
        clock=TempoMap(d['tempo_map']);value=d['shots'][0]['post'][0]['zoom'];n=e['shots'][0]['frames']
        peaks=[g for g in range(n) if val(value,Ctx(g,n,g,25,None,1,1,1,None,clock))>1.49]
        self.assertEqual(peaks,[clock.frame_at_beat(b,25) for b in range(4)])

    def test_ops_legacy_and_modern_refuse_without_writes(self):
        self.write(self.document()); before=tree(self.work)
        for version in ('0.1','0.2'):
            batch={'schema':'oep.ops/'+version,'base_revision':D.digest(self.path.read_bytes()),
                   'ops':[{'op':'set','target':'shot_a','field':'note','value':'no hidden timing change'}]}
            for dry in (True, False):
                with self.assertRaisesRegex(ValueError,'tempo_map'):
                    ops.apply(self.path,batch,dry_run=dry)
                self.assertEqual(tree(self.work),before)
        # Normal MCP route uses the same checked profile and reports actual frame spans.
        message={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_check','arguments':{'edit':str(self.path),'json':True}}}
        r=subprocess.run(runtime.command()+['--workspace',str(self.work),'mcp'],input=json.dumps(message)+'\n',capture_output=True,text=True)
        # Source is outside this fixture's confined workspace: must refuse rather than leak assets.
        response=json.loads(r.stdout)['result'];self.assertTrue(response['isError'])
        shutil.copyfile(self.source, self.work/'source.mov')
        d=self.document();d['sources']['main']='source.mov';self.write(d)
        r=subprocess.run(runtime.command()+['--workspace',str(self.work),'mcp'],input=json.dumps(message)+'\n',capture_output=True,text=True)
        response=json.loads(r.stdout)['result'];self.assertFalse(response['isError'],response)

    def test_background_still_long_cadence_and_legacy_rounding(self):
        base={'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral',
              'tempo_map':[{'beat':0,'bpm':123}],
              'shots':[{'name':str(i),'beats':1,'background':{'color':'#204060'}} for i in range(128)]}
        e=spec.load(str(self.path),document=base)
        self.assertFalse(spec.check(e)[0])
        self.assertEqual(sum(s['frames'] for s in e['shots']),round(Fraction(128*25*60,123)))
        self.assertTrue(all(abs(Fraction(s['end_rounding_frames']))<=Fraction(1,2) for s in e['_tempo']['shots']))
        legacy=copy.deepcopy(base);legacy.pop('tempo_map');legacy['bpm']=123
        old=spec.load(str(self.path),document=legacy)
        self.assertEqual([s['frames'] for s in old['shots']],[12]*128)  # legacy stays independently rounded
        Image.new('RGB',(96,64),'#204060').save(self.work/'still.png')
        still={'canvas':base['canvas'],'profile':'neutral','tempo_map':[{'beat':0,'bpm':120},{'beat':2,'bpm':60}],
               'sources':{'still':'still.png'},'shots':[{'name':str(i),'source':'still','beats':1} for i in range(4)]}
        loaded=spec.load(str(self.path),document=still);self.assertFalse(spec.check(loaded)[0])
        self.assertEqual([s['frames'] for s in loaded['shots']],[12,13,25,25])
        for invalid in (dict(base,shots=base['shots']*3),dict(base,shots=[{'frames':15001,'background':{'color':'#000000'}}])):
            with self.assertRaises(ValueError):spec.load(str(self.path),document=invalid)

    def test_large_timing_manifest_is_complete_mcp_json(self):
        d={'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','tempo_map':[{'beat':0,'bpm':600}],
           'shots':[{'name':'plain cut '+str(i),'beats':1,'background':{'color':'#204060'}} for i in range(256)]}
        self.write(d)
        message={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_check','arguments':{'edit':str(self.path),'json':True}}}
        r=subprocess.run(runtime.command()+['--workspace',str(self.work),'mcp'],input=json.dumps(message)+'\n',capture_output=True,text=True)
        response=json.loads(r.stdout)['result'];self.assertFalse(response['isError'],response)
        text=response['content'][0]['text'];self.assertGreater(len(text),60000)
        checked=json.loads(text);self.assertEqual(len(checked['tempo_timing']['shots']),256)
        self.assertEqual(checked['tempo_timing']['total_frames'],640)


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(TempoProfileTests).run(result)
    return check('K5b1 plain-cut tempo maps: mixed cumulative timing, decoded cuts/absolute PCM, feature/handle/refusal and OEP no-write gates',
                 result.wasSuccessful(), '; '.join(t for _,t in result.errors+result.failures) or json.dumps(TempoProfileTests.measurements))
