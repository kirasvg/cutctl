"""Literal B1 J/L cut, source PCM, two-executor and transaction conformance."""
import copy
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import wave
import numpy as np
from .. import audio_edits as A, diagnostics as D, executor, interchange as I, ops, operation_registry as R, runtime, scratch, sound, spec


def tm(value,rate=25):return {'value':value,'rate':{'num':rate,'den':1}}
def request(path,items):return {'schema':R.VERSION,'base_revision':D.digest(path.read_bytes()),'ops':items}
def tree(root):return {str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}


class AudioTests(scratch.TestCase):
    measurements=[]
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-b1-');self.root=Path(self.tmp.name).resolve();self.path=self.root/'edit.json'
        frames=np.zeros((100,64,96,3),np.uint8);frames[:40]=[160,80,40];frames[40:]=[35,90,170]
        subprocess.run(['ffmpeg','-v','error','-f','rawvideo','-pix_fmt','rgb24','-s','96x64','-r','25','-i','-','-c:v','ffv1','-pix_fmt','bgr0',str(self.root/'picture.mkv')],input=frames.tobytes(),capture_output=True,check=True)
        t=np.arange(192000)/48000
        self.pcm=np.stack([.09*np.sin(2*np.pi*(173*t+13*t*t))+.04*np.sin(2*np.pi*997*t),.08*np.sin(2*np.pi*(239*t+17*t*t))],-1)
        self.pcm=(self.pcm*32767).astype(np.int16)
        with wave.open(str(self.root/'voice.wav'),'wb') as f:f.setparams((2,2,48000,len(t),'NONE','not compressed'));f.writeframes(self.pcm.tobytes())
        self.document={'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','seed':7,
            'sources':{'picture':'picture.mkv','voice':'voice.wav'},
            'shots':[{'id':'shot_a','name':'A','source':'picture','in_s':0,'frames':40,'keep_audio':False},
                     {'id':'shot_b','name':'B','source':'picture','in_s':1.6,'frames':40,'keep_audio':False}],
            'audio':{'target_lufs':-20,'clips':[{'id':'dialog','source':'voice','frame':40,'in_s':.8,'dur_s':1.52,'gain_db':-3,'fade_s':.012}]}}
        self.raw=(json.dumps(self.document,indent=1)+'\n').encode();self.path.write_bytes(self.raw)
    def tearDown(self):self.tmp.cleanup()
    def edit(self,at=28,start=20,n=50):return {'op':'audio_clip_edit','target':'dialog','timeline_start':tm(at),'source_start':tm(start),'duration':tm(n)}
    def apply(self,items,dry=False):return ops.apply(self.path,request(self.path,items),dry)
    def cli(self,*args):
        p=subprocess.run(runtime.command()+list(args),capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')),timeout=90)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr);return p
    def read_pcm(self,path):
        p=subprocess.run(['ffmpeg','-v','error','-i',str(path),'-map','0:a:0','-ac','2','-ar','48000','-f','f32le','-'],capture_output=True,check=True)
        return np.frombuffer(p.stdout,np.float32).reshape(-1,2)
    def expected(self,case):
        a,b=case['source_samples'];lo,hi=case['timeline_samples']
        result=np.zeros((153600,2),np.float32);clip=self.pcm[a:b].astype(np.float32)/32768;clip*=10**(-3/20)
        ramp=np.linspace(0,1,576,dtype=np.float32)[:,None];clip[:576]*=ramp;clip[-576:]*=ramp[::-1]
        result[lo:hi]=clip;return result
    def test_literal_j_l_and_slip_two_executors_pcm_and_undo(self):
        fixture=json.loads((runtime.ROOT/'protocol/fixtures/b1-audio.json').read_text())
        for case in fixture['cases']:
            self.path.write_bytes(self.raw);item=self.edit(case['timeline_start'],case['source_start'],case['duration']);before=tree(self.root)
            dry=self.apply([item],True);self.assertEqual(tree(self.root),before)
            self.assertEqual(dry['document_preview']['shots'],self.document['shots']);self.assertEqual(dry['temporal_effect'],{'duration_changed':False,'source_maps_changed':False,'audio_changed':True})
            self.apply([item]);document=json.loads(self.path.read_bytes());expected=self.expected(case)
            loaded=spec.load(str(self.path));native=sound.build(loaded,loaded['shots'])['location']
            self.assertEqual(native.shape,expected.shape);native_error=float(np.max(np.abs(native-expected)));self.assertLess(native_error,2e-7)
            model=I.studio_model(document,self.root);otio=I.from_model(model);self.assertEqual(otio['metadata']['oep']['schema'],'oep.otio/0.2')
            self.assertEqual(I.parse(otio,self.root),dict(model,feedback={'keeps':[],'pending_questions':[]}))
            track=otio['tracks']['children'][-1];self.assertEqual([x['OTIO_SCHEMA'] for x in track['children']],['Gap.1','Clip.1','Gap.1'])
            path=self.root/(case['name']+'.otio');path.write_text(json.dumps(otio));out=self.root/(case['name']+'-independent.mp4')
            with patch('lib.render.run',side_effect=AssertionError('independent executor called native render')):
                report=executor.execute(path,out)
            pcm=self.read_pcm(report['pre_master_pcm']['file']);self.assertEqual(pcm.shape,expected.shape)
            independent_error=float(np.max(np.abs(pcm-expected)));self.assertLess(independent_error,2e-6)
            native_out=self.root/(case['name']+'-studio.mp4');self.cli('render',str(self.path),'--draft','--out',str(native_out),'--workers','1')
            images=[]
            for video in (native_out,out):
                p=subprocess.run(['ffmpeg','-v','error','-i',str(video),'-map','0:v:0','-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True)
                image=np.frombuffer(p.stdout,np.uint8).reshape(-1,64,96,3);self.assertEqual(len(image),80);images.append(image)
                self.assertGreater(float(image[:40,:,:,0].mean()),float(image[:40,:,:,2].mean()))
                self.assertGreater(float(image[40:,:,:,2].mean()),float(image[40:,:,:,0].mean()))
                audio=self.read_pcm(video);lo,hi=case['timeline_samples'];actual=audio[lo+1024:hi-1024].ravel();reference=expected[lo+1024:hi-1024].ravel()
                self.assertGreater(float(np.corrcoef(actual,reference)[0,1]),.99)
            frame_error=float(np.abs(images[0].astype(float)-images[1]).mean());self.assertLess(frame_error,3)
            ops.undo(self.path,D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),self.raw)
            type(self).measurements.append({'case':case['name'],'frames':80,'samples':153600,'native_pcm_max_error':native_error,'independent_pcm_max_error':independent_error,'decoded_video_mae':frame_error})
    def test_lifecycle_identity_retirement_and_mixed_atomic_refusal(self):
        insert={'op':'audio_clip_insert','operation_id':'new_dialog','source':'voice','timeline_start':tm(0),'source_start':tm(0),'duration':tm(20),'fade_s':0}
        expected_id=R.derive('cue','new_dialog','audio.clips');result=self.apply([insert]);self.assertEqual(result['changes'][0]['created_ids'],[expected_id])
        self.apply([{'op':'audio_clip_remove','target':expected_id}])
        before=tree(self.root)
        with self.assertRaises(ValueError):self.apply([insert])
        self.assertEqual(tree(self.root),before)
        with self.assertRaises(ValueError):self.apply([self.edit(),{'op':'set','target':'shot_a','field':'color','value':'#fff000'}],True)
        with self.assertRaises(ValueError):self.apply([self.edit(),dict(self.edit(),target='missing')])
        self.assertEqual(tree(self.root),before)
        self.apply([{'op':'audio_clip_remove','target':'dialog'}])
        self.assertEqual(json.loads(self.path.read_bytes())['audio']['clips'],[])
        self.assertEqual(spec.check(spec.load(str(self.path)))[0],[])
        ops.undo(self.path,D.digest(self.path.read_bytes()))
        self.assertEqual(json.loads(self.path.read_bytes())['audio']['clips'],self.document['audio']['clips'])
    def test_guards_handles_pcm_profile_and_source_race(self):
        baseline=tree(self.root)
        for item in (self.edit(60,20,50),self.edit(0,90,30),self.edit(-1,20,50),dict(self.edit(),duration=tm(10,24)),dict(self.edit(),fade_s=.2)):
            with self.assertRaises(ValueError):self.apply([item],True)
            self.assertEqual(tree(self.root),baseline)
        for mutation in ('retained','shot-relative','compressed','truncated'):
            self.path.write_bytes(self.raw);doc=copy.deepcopy(self.document)
            if mutation=='retained':doc['shots'][0]['keep_audio']=True
            elif mutation=='shot-relative':doc['audio']['clips'][0]['shot']='A'
            elif mutation=='compressed':doc['audio']['clips'][0]['source']='picture'
            else:
                data=(self.root/'voice.wav').read_bytes();(self.root/'voice.wav').write_bytes(data[:100])
            self.path.write_text(json.dumps(doc));before=tree(self.root)
            with self.assertRaises(ValueError):self.apply([self.edit()],True)
            self.assertEqual(tree(self.root),before)
            if mutation=='truncated':(self.root/'voice.wav').write_bytes(data)
        self.path.write_bytes(self.raw)
        batch=request(self.path,[self.edit()]);batch['base_revision']='sha256:'+'0'*64
        with self.assertRaises(ops.Refused) as caught:ops.apply(self.path,batch)
        self.assertEqual(caught.exception.code,'revision.conflict')
        notes=self.root/'edit.notes.json';notes.write_text(json.dumps({'schema':'studio.notes/1','notes':[{'intent':'keep','status':'open','text':'fixture'}],'asks':[]}))
        with self.assertRaises(ops.Refused):self.apply([self.edit()])
        notes.unlink();verify=__import__('lib.editorial',fromlist=['verify_sources']).verify_sources
        def race(changes):
            with (self.root/'voice.wav').open('ab') as f:f.write(b'changed')
            return verify(changes)
        with patch('lib.editorial.verify_sources',side_effect=race):
            with self.assertRaises(ops.Refused) as caught:self.apply([self.edit()])
        self.assertEqual(caught.exception.code,'source.conflict');self.assertEqual(self.path.read_bytes(),self.raw)
    def test_discovery_cli_mcp_and_legacy_interchange_unchanged(self):
        self.assertTrue(set(A.NAMES)<=set(R.operation_schemas()));self.assertIn('audio_conditions',R.discovery())
        doc=copy.deepcopy(self.document);doc['audio'].pop('clips')
        old=I.from_model(I.studio_model(doc,self.root));self.assertEqual(old['metadata']['oep']['schema'],'oep.otio/0.1');self.assertNotIn('audio_profile',old['metadata']['oep'])
        batch=self.root/'batch.json';batch.write_text(json.dumps(request(self.path,[self.edit()])))
        response=json.loads(self.cli('apply',str(self.path),str(batch),'--dry-run').stdout);self.assertTrue(response['dry_run'])
        msg={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_apply_batch','arguments':{'edit':str(self.path),'batch':request(self.path,[self.edit()]),'dry_run':True}}}
        p=subprocess.run(runtime.command()+['--workspace',str(self.root),'mcp'],input=json.dumps(msg)+'\n',capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')),timeout=30)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr);self.assertFalse(json.loads(p.stdout)['result']['isError']);self.assertEqual(self.path.read_bytes(),self.raw)

    def test_canonical_tampering_overlap_and_output_refusals(self):
        document=copy.deepcopy(self.document)
        document['audio']['clips'].append(dict(document['audio']['clips'][0],id='overlap'))
        self.path.write_text(json.dumps(document))
        before=self.path.read_bytes()
        with self.assertRaisesRegex(ValueError,'does not define a policy'):
            I.trim(document,{'op':'trim','target':'shot_b','source_start':tm(40),'duration':tm(20),'ripple':True},self.path)
        self.assertEqual(json.loads(before),document)
        model=I.studio_model(document,self.root);wire=I.from_model(model)
        self.assertEqual(len(I.parse(wire,self.root)['independent_audio']),2)
        loaded=spec.load(str(self.path));single=sound.build(spec.load(str(self.path),document=self.document),self.document['shots'])['location']
        np.testing.assert_array_equal(sound.build(loaded,loaded['shots'])['location'],single*2)
        for field in ('gap','digest','fade','profile'):
            bad=copy.deepcopy(wire)
            if field=='gap':bad['tracks']['children'][-1]['children'][0]['source_range']['duration']['value']+=1
            elif field=='digest':bad['tracks']['children'][-1]['children'][1]['media_reference']['metadata']['oep']['sha256']='0'*64
            elif field=='fade':bad['tracks']['children'][-1]['children'][1]['metadata']['oep']['fade_s']=True
            else:bad['metadata']['oep']['schema']='oep.otio/0.1'
            with self.assertRaises(ValueError):I.parse(bad,self.root)
        from .. import otio_import
        path=self.root/'overlap.otio';path.write_text(json.dumps(wire))
        with self.assertRaises(ValueError):otio_import.import_file(path,self.root/'foreign-import',96,64,25)
        self.assertFalse((self.root/'foreign-import').exists())
        out=self.root/'blocked.mp4';proof=Path(str(out)+'.pcm.wav');proof.write_bytes(b'keep')
        before=tree(self.root)
        with self.assertRaises(ValueError):executor.execute(path,out)
        self.assertEqual(tree(self.root),before)
        # Audio-only acceptance must never allow missing picture streams.
        bad=copy.deepcopy(document);bad['shots'][0]['source']='voice'
        errors=spec.check(spec.load(str(self.path),document=bad))[0]
        self.assertTrue(any("has no video stream" in x for x in errors))


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(AudioTests).run(result)
    return check('B1 independent PCM clips: guarded J/L/trim/insert/remove, exact undo and independent OTIO/FFmpeg frame/PCM conformance',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or json.dumps(AudioTests.measurements))
