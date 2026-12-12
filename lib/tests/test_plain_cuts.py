"""Plain-cut conformance using independent frame-code and PCM source expectations."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import unittest
import wave
import numpy as np
from .. import scratch, runtime, ops, diagnostics as D, editorial, operation_registry as R
from .test_operation_conformance import tree

FIXTURE=runtime.ROOT/'protocol/fixtures/j2a-cuts.json'


def tm(value,fps=25):return {'value':value,'rate':{'num':fps,'den':1}}
def frame(n):
    image=np.full((64,96,3),25+n*3,np.uint8);image[8:24,4+(n%5)*12:16+(n%5)*12]=[190,40,90];return image

def make_source(root,fps):
    sr=48000;t=np.arange(round(60/fps*sr))/sr
    tone=((.08+.003*np.floor(t*fps))*np.sin(2*np.pi*(170*t+37*t*t)))
    pcm=np.int16(tone*32767);wav=root/('source%d.wav'%fps)
    with wave.open(str(wav),'wb') as f:
        f.setnchannels(2);f.setsampwidth(2);f.setframerate(sr);f.writeframes(np.repeat(pcm[:,None],2,axis=1).tobytes())
    source=root/('source%d.mov'%fps)
    p=subprocess.run(['ffmpeg','-v','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','96x64','-r',str(fps),'-i','-','-i',str(wav),'-c:v','libx264','-preset','ultrafast','-crf','0','-pix_fmt','yuv444p','-c:a','pcm_s16le','-shortest',str(source)],input=b''.join(frame(i).tobytes() for i in range(60)),capture_output=True)
    if p.returncode:raise ValueError(p.stderr.decode())
    return source,pcm.astype(np.float64)/32768


def doc(source,fps=25,mute=False):
    return {'canvas':{'width':96,'height':64,'fps':fps},'profile':'neutral','sources':{'main':str(source)},
            'shots':[{'id':'shot_a','name':'A','source':'main','in_s':5/fps,'frames':10,'keep_audio':not mute},
                     {'id':'shot_b','name':'B','source':'main','in_s':25/fps,'frames':15,'keep_audio':True}],
            'audio':{'target_lufs':-20}}


def request(path,items):return {'schema':R.VERSION,'base_revision':D.digest(path.read_bytes()),'ops':items}


class EditorialTests(scratch.TestCase):
    measurements=[]
    @classmethod
    def setUpClass(cls):
        cls._scratch_failed=False;cls.shared=scratch.TemporaryDirectory(owner=cls,prefix='studio-j2a-sources-');cls.root=Path(cls.shared.name).resolve()
        cls.source,cls.pcm=make_source(cls.root,25);cls.source24,_=make_source(cls.root,24)
    @classmethod
    def tearDownClass(cls):cls.shared.cleanup()
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-j2a-case-',dir=self.root);self.work=Path(self.temp.name);self.path=self.work/'edit.json'
        self.path.write_text(json.dumps(doc(self.source),indent=3)+'  \n');self.raw=self.path.read_bytes()
    def tearDown(self):self.temp.cleanup()
    def cli(self,*args):
        p=subprocess.run(runtime.command()+list(args),capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr);return json.loads(p.stdout)
    def test_all_families_decoded_frames_audio_and_exact_undo(self):
        type(self).measurements=[]
        for case in json.loads(FIXTURE.read_text())['cases']:
            with self.subTest(case=case['id']):
                self.path=self.work/(case['id']+'.edit.json')
                self.path.write_text(json.dumps(doc(self.source,mute=case.get('mute_a',False)),indent=3)+' \n');raw=self.path.read_bytes()
                batch=request(self.path,case['ops']);before=tree(self.work);dry=ops.apply(self.path,batch,True);self.assertEqual(before,tree(self.work))
                batchfile=self.work/'batch.json';batchfile.write_text(json.dumps(batch));result=self.cli('apply',str(self.path),str(batchfile))
                candidate=json.loads(self.path.read_bytes());self.assertEqual([s['id'] for s in candidate['shots']],case['ids'])
                self.assertEqual([(round(s['in_s']*25),s['frames'],s['keep_audio']) for s in candidate['shots']],[tuple(r) for r in case['ranges']])
                self.assertTrue(all('before_ranges' in c and 'after_ranges' in c and c['source_proofs'] for c in result['changes']))
                output=self.work/(case['id']+'.mp4');self.cli('render',str(self.path),'--draft','--out',str(output),'--workers','1')
                decoded=subprocess.run(['ffmpeg','-v','error','-i',str(output),'-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True).stdout
                images=np.frombuffer(decoded,np.uint8).reshape(-1,64,96,3)
                indices=[i for start,n,_ in case['ranges'] for i in range(start,start+n)]
                self.assertEqual(len(images),len(indices));mae=max(float(np.abs(a.astype(float)-frame(i)).mean()) for a,i in zip(images,indices));self.assertLess(mae,3)
                stem=output.with_name(output.stem+'_stems')/'location.wav'
                if any(keep for _,_,keep in case['ranges']):
                    self.assertTrue(stem.exists())
                    with wave.open(str(stem),'rb') as f:
                        self.assertEqual(f.getframerate(),48000);audio=np.frombuffer(f.readframes(f.getnframes()),np.int16).reshape(-1,2).mean(1)/32768
                else:
                    silent=subprocess.run(['ffmpeg','-v','error','-i',str(output),'-vn','-ac','1','-ar','48000','-f','f32le','-'],capture_output=True,check=True).stdout
                    self.assertLessEqual(float(np.max(np.abs(np.frombuffer(silent,np.float32)))),1e-6)
                    audio=np.zeros(len(indices)*1920)
                self.assertEqual(len(audio),len(indices)*1920)
                references=[];actual=[];offset=0
                for start,n,keep in case['ranges']:
                    samples=n*1920
                    if keep:
                        references.extend(self.pcm[start*1920+800:(start+n)*1920-800]);actual.extend(audio[offset+800:offset+samples-800])
                    else:self.assertLessEqual(float(np.max(np.abs(audio[offset:offset+samples]))),1/32768)
                    offset+=samples
                if references:
                    expected=np.array(references);observed=np.array(actual);gain=float(expected@observed/(expected@expected))
                    error=float(np.sqrt(np.mean((observed-expected*gain)**2)));corr=float(np.corrcoef(expected,observed)[0,1])
                    self.assertGreater(gain,.01);self.assertLess(error,.001);self.assertGreater(corr,.999)
                else:error=0.;corr=1.
                ops.undo(self.path,D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),raw)
                type(self).measurements.append({'case':case['id'],'frames':len(indices),'max_frame_mae':mae,'audio_rmse':error,'audio_correlation':corr})
    def test_refusals_are_no_write_and_schema_discovery_matches(self):
        import jsonschema
        self.assertEqual(R.schema(),json.loads((runtime.ROOT/'schemas'/'ops-v0.2.schema.json').read_text()))
        for op in ({'op':'split','target':'shot_a','operation_id':'sound_cut','at':tm(4)},
                   {'op':'split','target':'shot_a','operation_id':'empty_cut','at':tm(10)},
                   {'op':'slip','target':'shot_a','delta':tm(-6)},
                   {'op':'trim','target':'shot_a','source_start':tm(55),'duration':tm(10),'ripple':True},
                   {'op':'slip','target':'shot_a','delta':tm(1,24)},
                   {'op':'slip','target':'shot_a','delta':{'value':1,'rate':{'num':50,'den':2}}},
                   {'op':'ripple_delete','target':'missing'}):
            before=tree(self.work)
            with self.assertRaises(ValueError):ops.apply(self.path,request(self.path,[op]),True)
            self.assertEqual(tree(self.work),before)
        base=doc(self.source,mute=True)
        changes=[lambda d:d['shots'][0].update(in_s=.20000000001),lambda d:d['shots'][0].update(speed=.5),
                 lambda d:d['shots'][0].update(layers=[]),lambda d:d.update(captions={}),
                 lambda d:d['audio'].update(sfx=[{'id':'cue','type':'click','shot':'A','frame':0}])]
        for change in changes:
            d=copy.deepcopy(base);change(d);self.path.write_text(json.dumps(d));before=tree(self.work)
            with self.assertRaises(ValueError):ops.apply(self.path,request(self.path,[{'op':'slip','target':'shot_a','delta':tm(1)}]),True)
            self.assertEqual(tree(self.work),before)
        self.path.write_text(json.dumps(base));batch=request(self.path,[{'op':'slip','target':'shot_a','delta':tm(1)}]);jsonschema.validate(batch,R.schema())
        store=self.path.with_name('edit.notes.json');store.write_text(json.dumps({'notes':[{'status':'resolved','anchor':{'shot_id':'shot_a'}}]}))
        with self.assertRaises(ValueError):ops.apply(self.path,batch,True)
        store.unlink();(self.work/'brief.json').write_text('{}')
        with self.assertRaises(ValueError):ops.apply(self.path,batch,True)
        (self.work/'brief.json').unlink();base['shots']=base['shots'][:1];self.path.write_text(json.dumps(base))
        with self.assertRaises(ValueError):ops.apply(self.path,request(self.path,[{'op':'ripple_delete','target':'shot_a'}]),True)
    def test_canonical_24fps_split_and_identity_collision(self):
        self.path.write_text(json.dumps(doc(self.source24,24,mute=True)))
        operation={'op':'split','target':'shot_a','operation_id':'split_24','at':tm(3,24)}
        a=ops.apply(self.path,request(self.path,[operation]),True);b=ops.apply(self.path,request(self.path,[operation]),True)
        right=a['changes'][0]['created_ids'][0];self.assertEqual(right,b['changes'][0]['created_ids'][0])
        shots=a['document_preview']['shots'];self.assertEqual(shots[1]['in_s'],8/24);self.assertEqual(shots[0]['frames']+shots[1]['frames'],10)
        bad=doc(self.source24,24,mute=True);bad['shots'][1]['id']=right;self.path.write_text(json.dumps(bad))
        with self.assertRaisesRegex(ValueError,'collides'):ops.apply(self.path,request(self.path,[operation]),True)
    def test_split_name_is_readable_and_collision_refuses(self):
        base=doc(self.source,mute=True);self.path.write_text(json.dumps(base))
        op={'op':'split','target':'shot_a','operation_id':'readable_split','at':tm(4)}
        preview=ops.apply(self.path,request(self.path,[op]),True)
        right=preview['document_preview']['shots'][1]
        self.assertEqual(right['name'],'A (2)');self.assertEqual(len(right['id']),69)
        self.assertEqual(preview['changes'][0]['lineage'],{'origin':'shot_a','role':'split.right','right_id':right['id']})
        base['shots'][1]['name']='A (2)';self.path.write_text(json.dumps(base));before=tree(self.work)
        with self.assertRaisesRegex(ValueError,'name collides'):ops.apply(self.path,request(self.path,[op]),True)
        self.assertEqual(tree(self.work),before)
    def test_mcp_temporal_dry_run_and_stale_commit(self):
        batch=request(self.path,[{'op':'slip','target':'shot_a','delta':tm(1)}]);before=tree(self.work)
        message={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_apply_batch','arguments':{'edit':str(self.path),'batch':batch,'dry_run':True,'include_preview':True}}}
        wire=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(message)+'\n',capture_output=True,text=True)
        result=json.loads(wire.stdout)['result'];self.assertFalse(result['isError'],result)
        preview=json.loads(result['content'][0]['text']);self.assertEqual(preview['document_preview']['shots'][0]['in_s'],6/25)
        del message['params']['arguments']['include_preview']
        wire=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(message)+'\n',capture_output=True,text=True)
        lean=json.loads(json.loads(wire.stdout)['result']['content'][0]['text'])
        self.assertNotIn('document_preview',lean);self.assertIn('changes',lean)
        self.assertEqual(tree(self.work),before)
        mixed=request(self.path,[{'op':'slip','target':'shot_a','delta':tm(1)},{'op':'set','target':'missing','field':'text','value':'NO'}])
        with self.assertRaisesRegex(ValueError,'Mixed'):ops.apply(self.path,mixed,True)
        ops.apply(self.path,batch);head=self.path.read_bytes()
        with self.assertRaisesRegex(ValueError,'base_revision'):ops.apply(self.path,batch,True)
        self.assertEqual(self.path.read_bytes(),head)
    def test_source_change_before_publication_refuses(self):
        # Source proof verification happens after the candidate document check.
        from unittest.mock import patch
        batch=request(self.path,[{'op':'slip','target':'shot_a','delta':tm(1)}]);before=tree(self.work)
        original=editorial.I.sha;calls=[]
        def changed(path):
            calls.append(path);return original(path) if len(calls)<=2 else 'sha256:'+'f'*64
        with patch.object(editorial.I,'sha',side_effect=changed):
            with self.assertRaises(ops.Refused) as caught:ops.apply(self.path,batch,True)
        self.assertEqual(caught.exception.code,'source.conflict');self.assertEqual(before,tree(self.work))


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(EditorialTests).run(result)
    return check('J2a plain cuts: source frames/audio, rational boundaries, handles, refusals and undo',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or json.dumps({'tests':result.testsRun,'measurements':EditorialTests.measurements}))
