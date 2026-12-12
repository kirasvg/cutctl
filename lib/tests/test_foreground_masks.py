"""Foreground union plumbing with exact supplied masks; native quality is separate."""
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
from .. import matte, render, spec, scratch, native, runtime, matte_cache, fsutil
from .test_render_cache import MatteCacheTests


class ForegroundTests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-h3-');self.root=Path(self.temp.name)
        self.source=self.root/'source.png';Image.new('RGB',(96,64),'red').save(self.source)
        self.mask=self.root/'mask-1.png';mask=Image.new('L',(48,32));d=ImageDraw.Draw(mask);d.rectangle((4,4,20,28),fill=255);d.rectangle((33,9,39,15),fill=255);mask.save(self.mask)
        self.document={'canvas':{'width':96,'height':64,'fps':25},'seed':7,'profile':'neutral','sources':{'main':str(self.source)},
                       'shots':[{'name':'union','source':'main','frames':2,'background':{'color':'#0000ff'},'cutout':{'subject':'any'},'matte':{'file':str(self.root/'mask-%d.png'),'start':1}}]}
        Image.open(self.mask).save(self.root/'mask-2.png')
    def tearDown(self):self.temp.cleanup()
    def edit(self,doc=None):return spec.load(str(self.root/'edit.json'),document=doc or self.document)
    def test_schema_validation_and_bounded_profile(self):
        import jsonschema
        from .. import schema
        jsonschema.validate(self.document,schema.build())
        self.assertFalse(spec.check(self.edit())[0])
        for value in ({},{'subject':'person'},{'subject':'any','extra':True},'any',1):
            doc=copy.deepcopy(self.document);doc['shots'][0]['cutout']=value
            with self.assertRaises(jsonschema.ValidationError):jsonschema.validate(doc,schema.build())
            self.assertTrue(any('cutout' in e for e in spec.check(self.edit(doc))[0]))
        doc=copy.deepcopy(self.document);doc['shots'][0].pop('matte');doc['shots'][0]['frames']=301
        self.assertTrue(any('<=300' in e for e in spec.check(self.edit(doc))[0]))
    def test_supplied_mask_union_keeps_small_object_and_legacy_pixels(self):
        e=self.edit();report={};new=next(render.shot_frames(e['shots'][0],e,96,64,0,str(self.root),report=report))
        legacy=copy.deepcopy(self.document);legacy['shots'][0]['cutout']=True;old=self.edit(legacy)
        old_frame=next(render.shot_frames(old['shots'][0],old,96,64,0,str(self.root)))
        self.assertGreater(int(new[24,72,0]),240);self.assertLess(int(old_frame[24,72,0]),10)
        self.assertEqual(report['matte_requests'][0]['origin'],'supplied')
        self.assertEqual(tuple(new[0,0]),(0,0,255));self.assertEqual(tuple(new[25,20]),(255,0,0))
        # With edge cleanup bypassed both branches use the exact same supplied mask.
        for doc in (self.document,legacy):doc['shots'][0]['matte']['cleanup']=False
        a=self.edit();b=self.edit(legacy)
        self.assertTrue(np.array_equal(next(render.shot_frames(a['shots'][0],a,96,64,0,str(self.root))),next(render.shot_frames(b['shots'][0],b,96,64,0,str(self.root)))))
    def test_portrait_empty_and_alpha_edges(self):
        doc=copy.deepcopy(self.document);doc['canvas'].update(width=64,height=96);doc['shots'][0]['matte']['cleanup']=False
        mask=Image.new('L',(32,48));ImageDraw.Draw(mask).rectangle((0,10,12,36),fill=128);mask.save(self.mask)
        e=self.edit(doc);frame=next(render.shot_frames(e['shots'][0],e,64,96,0,str(self.root)))
        self.assertEqual(frame.shape,(96,64,3));self.assertLessEqual(abs(int(frame[40,10,0])-128),1)
        self.assertLessEqual(abs(int(frame[40,10,2])-127),1)
        Image.new('L',(32,48)).save(self.mask)
        frame=next(render.shot_frames(e['shots'][0],e,64,96,0,str(self.root)))
        self.assertTrue(np.all(frame==np.array([0,0,255],np.uint8)))
    def test_source_aligned_supplied_mask_follows_flip(self):
        image=Image.new('RGB',(96,64),'green');ImageDraw.Draw(image).rectangle((0,0,47,63),fill='red')
        for i in (0,1):image.save(self.root/('frame-%02d.png'%i))
        mask=Image.new('L',(48,32));ImageDraw.Draw(mask).rectangle((0,0,15,31),fill=255)
        for i in (0,1):mask.save(self.root/('mask-%d.png'%i))
        doc=copy.deepcopy(self.document);doc['sources']['main']=str(self.root/'frame-%02d.png')
        doc['shots'][0].update(flip='horizontal',matte={'file':str(self.root/'mask-%d.png'),'source_aligned':True,'cleanup':False})
        e=self.edit(doc);frame=next(render.shot_frames(e['shots'][0],e,96,64,0,str(self.root)))
        self.assertEqual(tuple(frame[20,85]),(255,0,0));self.assertEqual(tuple(frame[20,10]),(0,0,255))

    def test_normal_cli_stills_preserves_foreground_evidence(self):
        edit=self.root/'edit.json';edit.write_text(json.dumps(self.document))
        p=subprocess.run(runtime.command()+['render',str(edit),'--draft','--stills','0','--out',str(self.root/'stills')],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        result=json.loads(p.stdout)
        self.assertEqual(result['checks']['matte_requests'][0]['profile']['revision'],1)
        self.assertEqual(result['checks']['matte_requests'][0]['origin'],'supplied')

    def test_request_id_changes_for_policy_and_no_fallback(self):
        tool=self.root/'helper';tool.write_bytes(b'helper');e=self.edit();s=e['shots'][0];s.pop('matte')
        base=matte_cache.request(s,e,96,64,0,str(tool));self.assertIsNotNone(base)
        changed=dict(s,cutout=True);self.assertNotEqual(base,matte_cache.request(changed,e,96,64,0,str(tool)))
        with patch.object(matte,'profile',return_value={'revision':2}):self.assertNotEqual(base,matte_cache.request(s,e,96,64,0,str(tool)))
        with patch.object(native,'build',side_effect=native.Unavailable('foreground unavailable')),patch.object(render.media,'seg_exe') as person:
            with self.assertRaisesRegex(ValueError,'foreground unavailable'):render._mattes(s,e,96,64,0,str(self.root))
            person.assert_not_called()
    def test_foreground_transport_missing_masks_refuses(self):
        folder=self.root/'masks';folder.mkdir()
        result={'status':'generated','instance_counts':[0],'peak_rss_bytes':42,'profile':{'revision':1}}
        with patch.object(native,'execute',return_value=(json.dumps(result).encode(),.1)),patch.object(native,'save_health'),patch.object(runtime,'cache_dir',return_value=self.root):
            with self.assertRaises(matte.MatteError):matte.generate_foreground('fixture',str(folder),[str(self.source)],(96,64))


class ForegroundCacheTests(MatteCacheTests):
    # Reuse the independent cache oracle, but run only this foreground behaviour
    # in run() below; inherited legacy cases run in test_render_cache already.
    def test_foreground_both_cache_layers_and_provenance(self):
        self.shot['cutout']={'subject':'any'}
        def generate(tool,folder,names,size):
            self.generate(tool,folder,names,size)
            (Path(folder)/'foreground.json').write_text(json.dumps({'profile':matte.profile(self.shot),'helper_binary_sha256':fsutil.sha256_file(Path(tool))}))
        with patch.object(native,'build',return_value=(self.tool,{})),patch.object(matte,'generate_foreground',side_effect=generate):
            first=self.call();self.assertEqual(self.helpers,1);saved=(Path(first)/'foreground.json').read_bytes()
            self.call();self.assertEqual((self.decodes,self.helpers),(1,1));self.assertEqual((Path(first)/'foreground.json').read_bytes(),saved)
            # Remove the request layer only: legacy exact-frame cache still reuses.
            import shutil
            for p in (self.root/'project/.studio-cache').glob('matte_v2_*'):
                if p.is_dir():shutil.rmtree(p)
            self.call();self.assertEqual((self.decodes,self.helpers),(2,1))
            self.shot['matte']={'cleanup':False};self.call();self.assertEqual(self.helpers,2)
            self.shot['cutout']=True;self.call();self.assertEqual(self.helpers,3)


def run(tmp,check,skip):
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(ForegroundTests)
    suite.addTest(ForegroundCacheTests('test_foreground_both_cache_layers_and_provenance'))
    result=unittest.TestResult();suite.run(result)
    ok=check('H3 foreground union: supplied-mask pixels, both caches, policy and refusals',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d tests passed'%result.testsRun)
    if sys.platform!='darwin' or int((platform.mac_ver()[0] or '0').split('.')[0])<14:
        skip('H3 native foreground','requires macOS 14+; no inference performed');return ok
    with patch.dict(os.environ,STUDIO_CACHE_DIR=os.environ.get('STUDIO_FOREGROUND_TEST_CACHE',str(Path(tmp)/'foreground-cache'))):
        try:
            probe,_=native.call('foreground',['--probe'],15)
            ok &= check('H3 compiled foreground request revision/union probe',probe['profile']['revision']==1 and probe['inference'] is False,json.dumps(probe))
            source=Path(tmp)/'foreground-proxy.png';Image.new('RGB',(512,512),'#ee8844').save(source)
            output=Path(tmp)/'foreground-masks';output.mkdir()
            tool,_=native.build('foreground')
            object_source=Path(tmp)/'foreground-object.png'
            fixture=runtime.ROOT/'protocol/fixtures/native/astronaut.png'
            Image.open(fixture).convert('RGB').save(object_source)
            matte.generate_foreground(str(tool),str(output),[str(source),str(object_source)],(512,512))
            data=json.loads((output/'foreground.json').read_text())
            ok &= check('R16 native empty/object detections recorded (not guaranteed semantic foreground)',len(data['instance_counts'])==2 and 0 in data['empty_indices'] and matte.read(str(output/source.with_suffix('.png').name)).getbbox() is None,json.dumps({'instance_counts':data['instance_counts'],'empty_indices':data['empty_indices'],'flat_bbox':matte.read(str(output/source.with_suffix('.png').name)).getbbox()}))
            ok &= check('R16 NASA photo has a detected foreground instance',data['instance_counts'][1]>0,json.dumps({'instance_counts':data['instance_counts'],'fixture':'NASA astronaut, public domain'}))
            skip('H3 semantic foreground accuracy','flat empty + public-domain NASA photo transport succeeded; pixel-labelled IoU and temporal stability remain unverified')
        except (OSError,ValueError) as exc:
            native.save_health('foreground','unavailable',{'reason':str(exc)[-2000:]})
            if any(word in str(exc) for word in ('ANECF','Could not build inference plan','failed to load ANE model')):
                skip('H3 native foreground inference',str(exc)[-1200:])
            else:ok &= check('H3 native foreground transport',False,str(exc))
    return ok
