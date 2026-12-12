"""R14 real encoder metadata and decoded-pixel invariance fixtures."""
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import numpy as np
from .. import scratch, render, delivery, resolve


class ColourTests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-colour-tags-');self.root=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def tags(self,path):
        p=subprocess.run(['ffprobe','-v','error','-select_streams','v:0','-show_streams','-of','json',str(path)],capture_output=True,check=True)
        stream=json.loads(p.stdout)['streams'][0]
        self.assertEqual({k:stream.get(k) for k in ('color_range','color_space','color_transfer','color_primaries')},
                         {'color_range':'tv','color_space':'bt709','color_transfer':'bt709','color_primaries':'bt709'})
    def pixels(self,path):
        return subprocess.run(['ffmpeg','-v','error','-i',str(path),'-pix_fmt','yuv420p','-f','rawvideo','-'],capture_output=True,check=True).stdout
    def test_render_tags_and_pixel_invariance(self):
        payload=np.random.RandomState(7).randint(0,256,(4,32,32,3),dtype=np.uint8).tobytes()
        outputs=[]
        for old in (True,False):
            path=self.root/('old.mp4' if old else 'new.mp4');cmd=render._encoder(32,32,25,1,str(path))
            if old:cmd[cmd.index('-vf')+1]=cmd[cmd.index('-vf')+1].split(',setparams=')[0]
            subprocess.run(cmd,input=payload,capture_output=True,check=True);outputs.append(path)
        self.tags(outputs[1]);self.assertEqual(self.pixels(outputs[0]),self.pixels(outputs[1]))
    def test_delivery_and_offline_prores_split_tags(self):
        source=self.root/'input.mp4'
        subprocess.run(render._encoder(32,32,25,1,str(source)),input=bytes([120,30,80])*32*32*4,capture_output=True,check=True)
        # Real production entry points; tiny dimensions avoid a needless 4K test.
        with patch.dict(delivery.PRESETS,{'reels':(32,32),'master':(32,32),'whatsapp':(32,32)}):
            result=delivery.run(str(source),str(self.root/'delivery'),['reels','master','whatsapp'])
        for item in result['presets'].values():self.tags(item['file'])
        clips=resolve.split({'canvas':{'fps':25},'shots':[{'name':'a','frames':2},{'name':'b','frames':2}]},str(source),str(self.root/'clips'))
        for _,path,_,_ in clips:self.tags(path)


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(ColourTests).run(result)
    return check('R14 render/delivery/offline ProRes tags and identical decoded pixels',result.wasSuccessful(),
                 '; '.join(t for _,t in result.failures+result.errors) or '%d fixture tests passed'%result.testsRun)
