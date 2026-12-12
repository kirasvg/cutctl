"""Contract and failure-path tests for the incremental OEP implementation."""
from .. import scratch
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

from .. import matte, media, policy, render, spec


class TrustTests(scratch.TestCase):
    def setUp(self):
        self.tmp = scratch.TemporaryDirectory(prefix='studio-trust-')
        self.root = Path(self.tmp.name)
        self.tool = self.root/'seg'; self.tool.write_text('fake helper')
        self.edit = {'_edit_dir':str(self.root/'project')}
        self.shot = {'frames':3}
        self.work = self.root/'work'; self.work.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def footage(self, s, *args):
        for i in range(s['frames']):
            yield SimpleNamespace(i=i), np.zeros((8,6,3),np.float32)

    def helper(self, cmd, **kwargs):
        for name in cmd[2:]:
            Image.new('L',(3,4),0).save(Path(cmd[1])/(Path(name).stem+'.png'))
        return SimpleNamespace(returncode=0,stdout='done',stderr='')

    def generated(self):
        return render._mattes(self.shot,self.edit,6,8,0,str(self.work))

    def test_empty_helper_cannot_publish(self):
        with patch.object(render,'_footage',self.footage),patch.object(media,'seg_exe',return_value=str(self.tool)),patch.object(subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='ANE unavailable',stderr='')):
            with self.assertRaisesRegex(matte.MatteError,'expected 3 PNGs, found 0'):
                self.generated()
        self.assertFalse(any(p.is_dir() for p in (self.root/'project'/'.studio-cache').glob('matte_*')))

    def test_black_masks_valid_and_cache_corruption_repaired(self):
        with patch.object(render,'_footage',self.footage),patch.object(media,'seg_exe',return_value=str(self.tool)),patch.object(subprocess,'run',side_effect=self.helper) as call:
            self.generated(); self.assertEqual(call.call_count,1)
            self.generated(); self.assertEqual(call.call_count,1)
            cache=next(p for p in (self.root/'project'/'.studio-cache').glob('matte_*') if p.is_dir())
            (cache/'00001.png').write_bytes(b'corrupt')
            self.generated();self.assertEqual(call.call_count,2)
            self.assertEqual(matte.read(cache/'00001.png').getextrema(),(0,0))

    def test_failed_last_batch_does_not_cache_partial(self):
        self.shot['frames']=201
        count=[0]
        def helper(cmd,**kwargs):
            count[0]+=1
            return self.helper(cmd,**kwargs) if count[0]==1 else SimpleNamespace(returncode=0,stdout='failed last frame',stderr='')
        with patch.object(render,'_footage',self.footage),patch.object(media,'seg_exe',return_value=str(self.tool)),patch.object(subprocess,'run',side_effect=helper):
            with self.assertRaisesRegex(matte.MatteError,'expected 201 PNGs, found 200'):self.generated()
        self.assertFalse(any(p.is_dir() for p in (self.root/'project'/'.studio-cache').glob('matte_*')))

    def test_mask_format_and_dimensions(self):
        p=self.root/'wrong.png';Image.new('L',(1,1)).save(p)
        with self.assertRaisesRegex(matte.MatteError,'expected'):matte.read(p,(3,4))
        p.write_bytes(b'not png')
        with self.assertRaises(matte.MatteError):matte.read(p)
        with self.assertRaises(matte.MatteError):matte.read(self.root/'missing.png')

    def test_missing_supplied_matte_fails_render(self):
        photo=self.root/'photo.png';Image.new('RGB',(8,8),'red').save(photo)
        E={'canvas':{'width':8,'height':8,'fps':25},'sources':{'s':str(photo)},'seed':1,'_beat':None,'shots':[]}
        s={'name':'required','frames':1,'source':'s','cutout':True,'matte':{'file':str(self.root/'mask%03d.png')}}
        with self.assertRaisesRegex(matte.MatteError,'required matte'):
            next(render.shot_frames(s,E,8,8,0,str(self.root)))

    def test_floor_cannot_be_lowered(self):
        profile=self.root/'weak.json'
        profile.write_text(json.dumps({'read_min_s':0,'read_s_per_word':0,'text_min_px':0}))
        name, rules, _=policy.resolve(override=str(profile))
        self.assertEqual((rules['read_min_s'],rules['read_s_per_word'],rules['text_min_px']),(1.0,0.3,60))

    def test_style_policy_and_loudness(self):
        E={'canvas':{'width':1080,'height':1920,'fps':25},'sources':{},'seed':1,'_beat':None,'audio':{},'shots':[{'name':n,'frames':150,'background':{},'fx':[{'type':'grade','exposure':1.05}]} for n in ['a','b']]}
        for name in ['talk','neutral']:
            E['profile']=name
            errors,warnings,_=spec.check(copy.deepcopy(E))
            self.assertFalse(errors,errors);self.assertFalse(warnings,warnings)
            self.assertEqual(policy.resolve(E)[2],-14)
        E['profile']='hype'
        self.assertEqual(policy.resolve(E)[2],-11)
        warnings=spec.check(copy.deepcopy(E))[1]
        self.assertTrue(any('No score' in w for w in warnings));self.assertTrue(any('same effects' in w for w in warnings))
        E['audio']['target_lufs']=-18;self.assertEqual(policy.resolve(E)[2],-18)
        self.assertEqual(policy.resolve(E,override='talk')[0],'talk')
        E.pop('profile');self.assertEqual(policy.resolve(E)[0],'hype')
        E['canvas'].update(width=1920,height=1080);self.assertEqual(policy.resolve(E)[0],'neutral')
        E['profile']='does-not-exist';self.assertTrue(spec.check(E)[0])


class OperationTests(scratch.TestCase):
    def setUp(self):
        from .. import ops, diagnostics
        self.ops=ops;self.D=diagnostics
        self.tmp=scratch.TemporaryDirectory(prefix='studio-ops-');self.root=Path(self.tmp.name)
        self.path=self.root/'edit.json'
        self.document={'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','shots':[{'id':'shot_a','name':'one','frames':25,'background':{'color':'#000000'}}], 'audio':{'sfx':[{'id':'cue_a','type':'click','shot':'one','frame':0,'gain_db':-3}]}}
        self.path.write_text(json.dumps(self.document,ensure_ascii=False,indent=3)+'  \n')
        self.raw=self.path.read_bytes()
    def tearDown(self):self.tmp.cleanup()
    def batch(self,*ops):return {'schema':'oep.ops/0.1','base_revision':self.D.digest(self.path.read_bytes()),'ops':list(ops or [{'op':'gain','target':'cue_a','gain_db':-12}])}
    def test_gain_undo_exact_dry_run_and_schemas(self):
        import jsonschema
        before={p.name:p.read_bytes() for p in self.root.iterdir()}
        batch=self.batch();result=self.ops.apply(self.path,batch,True)
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.root.iterdir()})
        jsonschema.validate(batch,json.loads(Path('schemas/ops.schema.json').read_text()))
        jsonschema.validate(result,json.loads(Path('schemas/diagnostics.schema.json').read_text()))
        self.ops.apply(self.path,batch)
        self.assertEqual(json.loads(self.path.read_text())['audio']['sfx'][0]['gain_db'],-12)
        self.ops.undo(self.path,self.D.digest(self.path.read_bytes()))
        self.assertEqual(self.path.read_bytes(),self.raw)
        self.assertGreater(len(self.ops._rows(self.path)),0)
    def test_failed_batch_stale_nan_and_wrong_target_no_write(self):
        for batch in [self.batch({'op':'gain','target':'cue_a','gain_db':-1},{'op':'gain','target':'missing','gain_db':-3}),self.batch({'op':'gain','target':'cue_a','gain_db':float('nan')}),self.batch({'op':'gain','target':'shot_a','gain_db':-3})]:
            with self.assertRaises(ValueError):self.ops.apply(self.path,batch,True)
            self.assertEqual(self.path.read_bytes(),self.raw)
        batch=self.batch();batch['base_revision']='sha256:stale'
        with self.assertRaisesRegex(ValueError,'base_revision'):self.ops.apply(self.path,batch)
        self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
    def test_external_head_and_feedback_refuse(self):
        self.ops.apply(self.path,self.batch());self.path.write_bytes(self.path.read_bytes()+b' ')
        with self.assertRaisesRegex(ValueError,'External edit'):self.ops.undo(self.path,self.D.digest(self.path.read_bytes()))
        from .. import notes
        store,_=notes.paths(self.path)
        for data in [{'notes':[{'status':'open','intent':'keep'}]},{'asks':[{'answer':None}]}]:
            store.write_text(json.dumps(data))
            with self.assertRaises(ValueError):self.ops.apply(self.path,self.batch(),True)
    def test_recovery_before_after_and_external_conflict(self):
        # Crash between WAL and replacement: abort; crash after replacement: commit.
        for replaced in (False,True):
            path=self.root/('crash%s.json'%replaced);path.write_bytes(self.raw)
            after=self.raw+b'\n';tid=str(replaced)
            self.ops._append(path,{'event':'prepare','transaction':tid,'kind':'apply','before_revision':self.D.digest(self.raw),'after_revision':self.D.digest(after),'before':'','after':''})
            if replaced:path.write_bytes(after)
            with self.assertRaisesRegex(ValueError,'Interrupted'):self.ops.apply(path,{'schema':'oep.ops/0.1','base_revision':self.D.digest(path.read_bytes()),'ops':[{'op':'gain','target':'cue_a','gain_db':0}]},True)
            self.ops.recover(path)
            self.assertEqual(self.ops._rows(path)[-1]['event'],'commit' if replaced else 'abort')
        path=self.root/'conflict.json';path.write_bytes(self.raw)
        self.ops._append(path,{'event':'prepare','transaction':'x','before_revision':'before','after_revision':'after'})
        with self.assertRaisesRegex(ValueError,'conflicts'):self.ops.recover(path)
    def test_cli_dry_run_no_files_and_check_envelope(self):
        batch=self.root/'batch.json';batch.write_text(json.dumps(self.batch()))
        files=set(self.root.iterdir())
        r=subprocess.run(['./studio','apply',str(self.path),str(batch),'--dry-run'],capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stderr+r.stdout);self.assertEqual(set(self.root.iterdir()),files)
        r=subprocess.run(['./studio','check',str(self.path),'--json'],capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.assertEqual(json.loads(r.stdout)['schema'],'oep.diagnostics/0.1')
    def test_explicit_ids_nested_generated_read_stability_and_pixels(self):
        from .. import entities, typecraft
        d=copy.deepcopy(self.document);d['shots'][0].pop('id');d['audio']['sfx'][0].pop('id')
        d['shots'][0]['layers']=[{'type':'group','layers':[{'type':'text','text':'HI'}]}]
        self.path.write_text(json.dumps(d));before=self.path.read_bytes()
        a=self.ops.initialize(self.path);b=self.ops.initialize(self.path)
        self.assertEqual(a['added'],b['added']);self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(len(a['added']),4)
        self.ops.initialize(self.path,True,self.D.digest(before));raw=self.path.read_bytes()
        spec.load(str(self.path));self.D.check_document(self.path);self.assertEqual(self.path.read_bytes(),raw)
        dup=json.loads(raw);dup['shots'][0]['id']=dup['audio']['sfx'][0]['id'];self.assertTrue(entities.errors(dup))
        layer={'type':'text','text':'NOISE'}
        self.assertEqual(typecraft.seed(layer,SimpleNamespace(seed=1)),typecraft.seed(dict(layer,id='layer_x'),SimpleNamespace(seed=1)))
    def test_note_identity_survives_rename_and_reorder(self):
        from .. import notes
        n={'frames':[1,2],'anchor':{'shot':'old','shot_id':'shot_a','shot_frames':[1,2]}}
        self.assertEqual(notes.remap(n,{'shots':[{'id':'shot_b','name':'old','start':0,'frames':5},{'id':'shot_a','name':'new','start':5,'frames':10}]})[0],[6,7])
        self.assertIsNone(notes.remap(n,{'shots':[{'id':'shot_b','name':'old','start':0,'frames':5}]})[0])


    def test_concurrent_stale_writers_and_interrupted_commit(self):
        import concurrent.futures
        batchfile=self.root/'same-batch.json';batchfile.write_text(json.dumps(self.batch()))
        def writer(_):return subprocess.run(['./studio','apply',str(self.path),str(batchfile)],capture_output=True,text=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(writer,range(2)))
        self.assertEqual(sorted(r.returncode for r in results),[0,1],[(r.stdout,r.stderr) for r in results])
        self.assertEqual(sum(r.get('event')=='commit' for r in self.ops._rows(self.path)),1)
        # Model a crash after document replacement but before commit fsync.
        append=self.ops._append
        def fail_commit(path,row):
            if row['event']=='commit':raise OSError('simulated crash')
            return append(path,row)
        batch=self.batch({'op':'gain','target':'cue_a','gain_db':-8})
        with patch.object(self.ops,'_append',side_effect=fail_commit):
            with self.assertRaises(OSError):self.ops.apply(self.path,batch)
        self.assertEqual(json.loads(self.path.read_text())['audio']['sfx'][0]['gain_db'],-8)
        self.ops.recover(self.path)
        self.ops.undo(self.path,self.D.digest(self.path.read_bytes()))
        self.assertEqual(json.loads(self.path.read_text())['audio']['sfx'][0]['gain_db'],-12)

    def test_recipe_identity_and_read_only_derived_pointers(self):
        from .. import entities, notes
        d=copy.deepcopy(self.document)
        d['shots'][0].update(recipe='title_slam',recipe_params={'text':'TITLE'})
        d['shots'][0]['layers']=[{'id':'authored_layer','type':'text','text':'AUTHORED','read':False}]
        self.path.write_text(json.dumps(d));raw=self.path.read_bytes()
        a=spec.load(str(self.path));b=spec.load(str(self.path))
        self.assertEqual([e.get('id') for _,_,e in entities.walk(a)],[e.get('id') for _,_,e in entities.walk(b)])
        self.assertTrue(any(e.get('id','').startswith('derived_') for _,_,e in entities.walk(a)))
        side={'shots':[{'id':'shot_a','name':'old','start':0,'frames':25}]}
        with patch.object(notes,'sidecar',return_value=side):ctx=notes.context(self.path,{'file':'unused'},0,1)
        authored=next(l for l in ctx['shots'][0]['layers'] if l.get('id')=='authored_layer')
        self.assertEqual(authored['pointer'],'shots[0].layers[0]')
        self.assertTrue(all(l.get('pointer') is None for l in ctx['shots'][0]['layers'] if l.get('id','').startswith('derived_')))
        self.assertEqual(self.path.read_bytes(),raw)


class ConformanceTests(scratch.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._scratch_failed=False
        from .. import interchange as I
        cls.tmp=scratch.TemporaryDirectory(owner=cls,prefix='studio-conformance-');cls.root=Path(cls.tmp.name)
        cls.fixture=json.loads(Path('protocol/fixtures/cut-trim-gain.json').read_text())
        source=cls.root/'source.mkv';cue=cls.root/'tone.wav'
        # Actual frame indices encoded in a grayscale plate; retain a distinct original
        # 440 Hz location track, against which the 880 Hz cue gain can be measured.
        cmd=['ffmpeg','-v','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','96x64','-r','25','-i','-','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=1.6','-c:v','ffv1','-pix_fmt','bgr0','-c:a','pcm_s16le',str(source)]
        frames=b''.join(np.full((64,96,3),5+5*i,np.uint8).tobytes() for i in range(40))
        r=subprocess.run(cmd,input=frames,capture_output=True);assert r.returncode==0,r.stderr
        I.command(['ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=880:sample_rate=48000:duration=0.4','-c:a','pcm_s16le',str(cue)])
        cls.document={'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','sources':{'main':str(source)},'shots':[{'id':'shot_a','name':'one','frames':10,'source':'main','in_s':0,'keep_audio':True},{'id':'shot_b','name':'two','frames':10,'source':'main','in_s':.8,'keep_audio':True}],'audio':{'sfx':[{'id':'cue_tone','file':str(cue),'shot':'one','frame':0,'dur_s':.4,'gain_db':0}],'target_lufs':-14}}
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def path(self,name):
        path=self.root/name;path.write_text(json.dumps(self.document));return path
    def batch(self,path):
        from .. import diagnostics as D
        return {'schema':'oep.ops/0.1','base_revision':D.digest(path.read_bytes()),'ops':copy.deepcopy(self.fixture['operations'])}
    def test_shared_cut_trim_gain_two_executors(self):
        from .. import interchange as I, executor, ops
        path=self.path('native.json');otio=self.root/'source.otio'
        if otio.exists():otio.unlink()
        I.export(path,otio)
        for p in (path,otio):ops.apply(p,self.batch(p))
        native=self.root/'native.mp4';independent=self.root/'independent.mp4'
        if independent.exists():independent.unlink()
        E=spec.load(str(path));render.run(E,str(native),workers=1,log=None)
        # This fails loudly if the second engine tries to use the first renderer.
        with patch.object(render,'run',side_effect=AssertionError('studio renderer forbidden')):
            executor.execute(otio,independent)
        expected=np.array(self.fixture['expected']['source_frames'])*5+5
        measured={}
        for p in (native,independent):
            info=I.source_info(p);self.assertEqual(info['frames'],18);self.assertEqual([info['width'],info['height']],[96,64])
            frames=list(media.frames(str(p),'25',(96,64)));actual=np.array([f.mean() for f in frames])
            self.assertLessEqual(float(np.abs(actual-expected).max()),5,(p,actual,expected))
            audio=subprocess.run(['ffmpeg','-v','error','-i',str(p),'-f','f32le','-ac','1','-ar','48000','-'],capture_output=True,check=True).stdout
            samples=np.frombuffer(audio,np.float32)[2400:16800];t=np.arange(len(samples))/48000
            amp=lambda hz:abs(np.sum(samples*np.exp(-2j*np.pi*hz*t)))
            relative=20*np.log10(amp(880)/amp(440));self.assertLess(abs(relative-(-6)),1,(p,relative));measured[p.name]={'max_pixel_error':float(np.abs(actual-expected).max()),'relative_gain_db':float(relative)}
        print('Two-engine fixture:',json.dumps(measured))
    def test_unsupported_loss_source_identity_and_trim_bounds(self):
        from .. import interchange as I, ops
        path=self.path('refuse.json');d=copy.deepcopy(self.document);d['shots'][1]['layers']=[{'type':'text','text':'NO'}]
        with self.assertRaisesRegex(ValueError,'Unsupported shot'):I.studio_model(d,self.root)
        for start,duration in ((39,8),(22,0)):
            batch=self.batch(path);batch['ops'][1]['source_start']['value']=start;batch['ops'][1]['duration']['value']=duration
            before=path.read_bytes()
            with self.assertRaises(ValueError):ops.apply(path,batch,True)
            self.assertEqual(path.read_bytes(),before)
        model=I.studio_model(self.document,self.root);doc=I.from_model(model)
        doc['tracks']['children'][0]['children'][0]['media_reference']['metadata']['oep']['sha256']='sha256:tampered'
        with self.assertRaisesRegex(ValueError,'identity mismatch'):I.parse(doc,self.root)
        doc=I.from_model(model);doc['tracks']['children'][0]['children'][0]['effects']=[{'name':'unsupported'}]
        with self.assertRaisesRegex(ValueError,'Unsupported OTIO'):I.parse(doc,self.root)
        batch=self.batch(path);batch['ops'][1]['target']='shot_a'
        with self.assertRaisesRegex(ValueError,'dependent cues'):ops.apply(path,batch,True)
    def test_proxy_mapping_sampling_cache_and_final_guard(self):
        from .. import proxy, interchange as I
        path=self.path('preview.json');E=spec.load(str(path));source=E['sources']['main']
        with patch.object(proxy,'hardware_health',return_value={'encoder':'libx264','videotoolbox':'test software branch'}):
            first=proxy.build(source,48,self.root/'proxies');second=proxy.build(source,48,self.root/'proxies')
            self.assertFalse(first['cache_hit']);self.assertTrue(second['cache_hit'])
            preview=proxy.attach(E,[first['manifest']]);self.assertEqual(E['sources'],preview['sources'])
            self.assertNotEqual(preview['_preview_sources'],preview['sources'])
            for fields in ({'in_s':.2,'frames':6},{'in_s':.2,'frames':6,'speed':2},{'in_s':.2,'frames':6,'hold':True},{'in_s':.2,'frames':6,'reverse':True},{'in_s':.2,'frames':6,'focus':[0,1]}):
                shot=dict(E['shots'][0],**fields)
                original=list(render._decode(source,shot,96,64,25));proxied=list(render._decode(first['proxy'],shot,96,64,25))
                self.assertEqual(len(original),len(proxied));self.assertLess(max(abs(float(a.mean())-float(b.mean())) for a,b in zip(original,proxied)),5)
            with self.assertRaisesRegex(ValueError,'finals/eval'):render.run(preview,str(self.root/'forbidden.mp4'))
            self.assertFalse((self.root/'forbidden.mp4').exists())
            Path(first['proxy']).write_bytes(b'broken')
            with self.assertRaises(ValueError):proxy.validate(json.loads(Path(first['manifest']).read_text()))
            repaired=proxy.build(source,48,self.root/'proxies');self.assertFalse(repaired['cache_hit'])
            self.assertEqual(repaired['parameters']['source_sha256'],I.sha(source))
    def test_cli_interchange_operations_executor(self):
        path=self.path('cli-native.json');otio=self.root/'cli.otio';out=self.root/'cli.mp4'
        for p in (otio,out):
            if p.exists():p.unlink()
        batch=self.root/'cli-ops.json'
        for args in (['interchange',str(path),'--out',str(otio)],):
            r=subprocess.run(['./studio']+args,capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        batch.write_text(json.dumps(self.batch(otio)))
        for args in (['apply',str(otio),str(batch)],['execute',str(otio),'--out',str(out)]):
            r=subprocess.run(['./studio']+args,capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertTrue(out.is_file())


    def test_proxy_rotation_vfr_and_source_identity(self):
        from .. import proxy, interchange as I
        base=self.root/'rotate-base.mp4';rotated=self.root/'rotated.mp4'
        I.command(['ffmpeg','-v','error','-y','-i',self.document['sources']['main'],'-an','-c:v','libx264',str(base)])
        I.command(['ffmpeg','-v','error','-y','-display_rotation:v:0','90','-i',str(base),'-c','copy',str(rotated)])
        with patch.object(proxy,'hardware_health',return_value={'encoder':'libx264','videotoolbox':'test software branch'}):
            result=proxy.build(rotated,48,self.root/'rotation-proxies');p=I.source_info(result['proxy'])
            self.assertEqual([p['width'],p['height']],[32,48]);self.assertEqual(p['rotation'],0)
            rotated.write_bytes(rotated.read_bytes()+b'external-change')
            with self.assertRaisesRegex(ValueError,'Stale'):proxy.validate(json.loads(Path(result['manifest']).read_text()))
        vfr=self.root/'vfr.mp4'
        I.command(['ffmpeg','-v','error','-y','-i',str(base),'-vf',"select='not(eq(n,3))'",'-fps_mode','vfr','-c:v','libx264',str(vfr)])
        with self.assertRaisesRegex(ValueError,'VFR'):I.source_info(vfr)

    def test_proxy_captions_original_audio_and_matte_cache_separation(self):
        from .. import proxy, captions, sound
        path=self.path('captions.json');d=json.loads(path.read_text());d['captions']={'style':'plain'};path.write_text(json.dumps(d))
        words=[{'w':'TEST','start':0,'end':.3,'conf':1}]
        with patch.object(captions,'words_for',return_value=words) as call:E=spec.load(str(path))
        self.assertTrue(call.called);self.assertTrue(all(args[0]==d['sources']['main'] for args,kw in call.call_args_list))
        with patch.object(proxy,'hardware_health',return_value={'encoder':'libx264','videotoolbox':'test software branch'}):p=proxy.build(d['sources']['main'],48,self.root/'caption-proxies')
        preview=proxy.attach(E,[p['manifest']]);self.assertEqual(E['shots'],preview['shots'])
        a=sound.build(E,E['shots']);b=sound.build(preview,preview['shots'])
        self.assertTrue(all(np.array_equal(a[k],b[k]) for k in a))
        original=copy.deepcopy(E);preview=copy.deepcopy(preview)
        # Force distinct decoder pixels deterministically, while testing the real cache
        # path and cache lookup. The integration test above measures real proxy pixels.
        def decoded(s,e,w,h,g):
            value=.25 if not e.get('_preview_sources') else .3
            for i in range(s['frames']):yield SimpleNamespace(i=i),np.full((h,w,3),value,np.float32)
        tool=self.root/'fake-segment';tool.write_text('fake')
        work=self.root/'mask-work';work.mkdir(exist_ok=True)
        def masks(cmd,**kw):
            for frame in cmd[2:]:Image.new('L',(3,4),0).save(Path(cmd[1])/(Path(frame).stem+'.png'))
            return SimpleNamespace(returncode=0,stdout='',stderr='')
        shot={'frames':2}
        with patch.object(render,'_footage',side_effect=decoded),patch.object(media,'seg_exe',return_value=str(tool)),patch.object(subprocess,'run',side_effect=masks) as call:
            render._mattes(shot,original,6,8,0,str(work));render._mattes(shot,preview,6,8,0,str(work));render._mattes(shot,original,6,8,0,str(work))
            self.assertEqual(call.call_count,2)

    def test_export_feedback_snapshot_and_schema_results(self):
        import jsonschema
        from .. import interchange as I, ops, notes, diagnostics as D
        path=self.path('protected.json');store,_=notes.paths(path);store.write_text(json.dumps({'notes':[{'id':1,'status':'open','intent':'keep'}]}))
        otio=self.root/'protected.otio'
        if otio.exists():otio.unlink()
        I.export(path,otio)
        with self.assertRaisesRegex(ValueError,'snapshot'):ops.apply(otio,self.batch(otio),True)
        report={'file':self.document['sources']['main'],'checks':[{'id':'measured','message':'Fixture only','status':'PASS'}],'verdict':'PASS','sheets':[]}
        summary=D.critic_summary(report)
        jsonschema.validate(summary,json.loads(Path('schemas/diagnostics.schema.json').read_text()))
        self.assertEqual(summary['acceptance'][0]['level'],'measured');self.assertTrue(summary['unverified'])
        from .. import mcp
        self.assertEqual(mcp._args('studio_apply',{'edit':'e','operations':'o','dry_run':True}),['apply','e','o','--dry-run'])
        self.assertEqual(mcp._args('studio_execute',{'edit':'t','out':'v'}),['execute','t','--out','v'])


class ReviewFixTests(scratch.TestCase):
    """Regressions for the review of rounds A-C."""
    def setUp(self):
        from .. import ops, diagnostics
        self.ops=ops;self.D=diagnostics
        self.tmp=scratch.TemporaryDirectory(prefix='studio-fixes-');self.root=Path(self.tmp.name)
        self.path=self.root/'edit.json'
        self.document={'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','shots':[{'id':'shot_a','name':'one','frames':25,'background':{'color':'#000000'}}],'audio':{'sfx':[{'id':'cue_a','type':'click','shot':'one','frame':0,'gain_db':-3}]}}
        self.path.write_text(json.dumps(self.document,indent=2)+'\n')
    def tearDown(self):self.tmp.cleanup()
    def batch(self,gain=-12):return {'schema':'oep.ops/0.1','base_revision':self.D.digest(self.path.read_bytes()),'ops':[{'op':'gain','target':'cue_a','gain_db':gain}]}
    def test_journal_rows_small_snapshots_undo(self):
        raw=self.path.read_bytes()
        for g in (-12,-6):self.ops.apply(self.path,self.batch(g))
        rows=self.ops._rows(self.path)
        self.assertTrue(all('before' not in r and 'after' not in r for r in rows))
        self.assertEqual(len(list(Path(str(self.path)+'.history').glob('*.json'))),3)
        for _ in range(2):self.ops.undo(self.path,self.D.digest(self.path.read_bytes()))
        self.assertEqual(self.path.read_bytes(),raw)
    def test_abandon_recovers_after_external_edit(self):
        raw=self.path.read_bytes()
        self.ops._append(self.path,{'event':'prepare','transaction':'t1','kind':'apply','before_revision':self.D.digest(raw),'after_revision':'sha256:'+'0'*64})
        self.path.write_text(self.path.read_text().replace('-3','-4'))  # the person edits by hand
        with self.assertRaisesRegex(ValueError,'--abandon'):self.ops.recover(self.path)
        self.ops.recover(self.path,abandon=True)
        self.assertEqual(self.ops._rows(self.path)[-1]['event'],'abort')
        self.ops.apply(self.path,self.batch())  # operations work again
    def test_conflict_during_publish_closes_transaction(self):
        before=self.path.read_bytes()
        with self.assertRaisesRegex(ValueError,'changed during publication'):
            self.path.write_bytes(before+b' ')
            self.ops._publish(self.path,before,before.replace(b'-3',b'-5'),'apply')
        self.assertEqual(self.ops._rows(self.path)[-1]['event'],'abort')
    def test_trim_capability_is_partial(self):
        trim=next(f for f in self.ops.capabilities()['features'] if f['name']=='trim')
        self.assertEqual(trim['support'],'partial')
    def test_reading_floor_same_by_name_or_path(self):
        by_name=policy.resolve({'profile':'hype'})[1]['read_min_s']
        by_path=policy.resolve({'profile':str(Path('profiles/hype.json').resolve())})[1]['read_min_s']
        self.assertEqual(by_name,by_path)
        self.assertEqual(policy.resolve({'profile':'neutral'})[1]['read_min_s'],1.0)
    def test_unprofiled_landscape_warns_about_loudness(self):
        E={'canvas':{'width':96,'height':64,'fps':25},'shots':[{'name':'a','frames':5,'background':{'color':'#000000'}}]}
        path=self.root/'land.json';path.write_text(json.dumps(E))
        _,warns,_=spec.check(spec.load(str(path)))
        self.assertTrue(any('-14 LUFS' in w for w in warns),warns)
    def test_streamed_hash_matches(self):
        from .. import fsutil
        big=self.root/'big.bin';big.write_bytes(os.urandom(3*(1<<20)+7))
        self.assertEqual(fsutil.sha256_file(big),self.D.digest(big.read_bytes()))



class ProxyCueFixTests(ConformanceTests):
    """Proxy fallback and cue-duration regressions, on the conformance fixture media."""
    def test_hardware_failure_falls_back_without_deadlock(self):
        import threading
        from .. import proxy, interchange as I
        source=self.document['sources']['main'];real=I.command
        def fake(args):
            if 'h264_videotoolbox' in args:raise I.Unsupported('simulated videotoolbox setup failure')
            return real(args)
        out={}
        with patch.object(proxy,'hardware_health',return_value={'encoder':'h264_videotoolbox','videotoolbox':'healthy (test)'}),patch.object(I,'command',fake):
            t=threading.Thread(target=lambda:out.setdefault('r',proxy.build(source,40,self.root/'fallback')),daemon=True)
            t.start();t.join(120)
        self.assertFalse(t.is_alive(),'proxy.build deadlocked on the hardware fallback')
        self.assertEqual(out['r']['hardware']['encoder'],'libx264')
    def test_reuse_validation_skips_rehash_when_unchanged(self):
        from .. import proxy, interchange as I
        source=self.document['sources']['main']
        with patch.object(proxy,'hardware_health',return_value={'encoder':'libx264','videotoolbox':'test'}):
            m=proxy.build(source,40,self.root/'fast')
        with patch.object(I,'sha',side_effect=AssertionError('re-hashed')):proxy.validate(m)
    def test_cue_without_duration_uses_whole_frames(self):
        from .. import interchange as I
        cue=self.root/'odd.wav'
        I.command(['ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=660:sample_rate=48000:duration=0.4513','-c:a','pcm_s16le',str(cue)])
        d=copy.deepcopy(self.document);d['audio']['sfx']=[{'id':'cue_odd','file':str(cue),'shot':'one','frame':0}]
        model=I.studio_model(d,self.root)
        self.assertEqual(model['cues'][0]['frames'],11)  # floor(0.4513 s * 25)


for _name in [n for n in vars(ConformanceTests) if n.startswith('test_')]:
    setattr(ProxyCueFixTests, _name, None)  # reuse the fixture media, not the inherited tests

def run(tmp, check, skip=None):
    ok=True
    for cls in [TrustTests,OperationTests,ConformanceTests,ReviewFixTests,ProxyCueFixTests]:
        suite=unittest.defaultTestLoader.loadTestsFromTestCase(cls)
        result=unittest.TestResult();suite.run(result)
        problems={str(case):detail for case,detail in result.failures+result.errors}
        for name in unittest.defaultTestLoader.getTestCaseNames(cls):
            case=cls(name);detail=problems.get(str(case),'passed')
            ok &= check('OEP '+name,str(case) not in problems,detail)
        for case,detail in result.errors:
            if str(case) not in [str(cls(n)) for n in unittest.defaultTestLoader.getTestCaseNames(cls)]:
                ok &= check('OEP fixture setup/cleanup',False,detail)
    # Only the platform integration probe can skip; unit/failure checks above always run.
    import sys
    if skip:
        if sys.platform!='darwin':skip('Apple Vision integration','requires macOS')
        else:
            folder=Path(tmp)/'vision-health';folder.mkdir(exist_ok=True)
            photo=folder/'probe.jpg';Image.new('RGB',(32,48),'gray').save(photo)
            output=folder/'masks';output.mkdir(exist_ok=True)
            try:
                matte.generate(media.seg_exe(),str(output),[str(photo)],(32,48))
                ok &= check('Apple Vision integration',True,'readable mask produced (foreground may be empty)')
            except matte.MatteError as exc:
                if any(x in str(exc) for x in ['ANECF','failed to load ANE','Could not build inference plan']):
                    skip('Apple Vision integration',str(exc)[-1000:])
                else:ok &= check('Apple Vision integration',False,str(exc))
    return ok
