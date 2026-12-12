"""Exercise real decoded marker motion with independently specified sampled curves."""
import json
from pathlib import Path
import subprocess
import sys
import os
import unittest

import numpy as np

from ..motion_teardown import property_fit
from ..planar_track import COLORS
from .. import scratch

ROOT = Path(__file__).resolve().parents[2]


class MotionTest(scratch.TestCase):
    def test_declines_unknown(self):
        self.assertEqual(property_fit(np.zeros(40),25)['easing'],'?')
        self.assertEqual(property_fit(np.arange(40),25)['easing'],'?')

    def test_compare_cli(self):
        with scratch.TemporaryDirectory(prefix='studio-motion-teardown-') as tmp:
            root=Path(tmp)
            def fixture(name,start,duration,curve):
                frames=[]
                for frame in range(46):
                    t=min(1,max(0,(frame-start)/duration))
                    offset=round(72*curve(t))
                    image=np.zeros((110,180,3),dtype=np.uint8)
                    for (x,y),color in zip([(20,20),(80,20),(80,80),(20,80),(50,50)],COLORS):
                        x+=offset
                        image[y-2:y+3,x-2:x+3]=color
                    frames.append(image)
                out=root/name
                subprocess.run(['ffmpeg','-v','error','-f','rawvideo','-pix_fmt','rgb24','-s','180x110',
                                '-r','25','-i','-','-c:v','ffv1','-pix_fmt','bgr0',str(out)],
                               input=np.asarray(frames).tobytes(),check=True,timeout=30)
                return str(out)
            a=fixture('ref.mkv',5,24,lambda t:t*t)
            b=fixture('candidate.mkv',7,26,lambda t:t*t)
            c=fixture('other.mkv',5,24,lambda t:1-(1-t)**3)
            studio = [sys.executable, str(ROOT/'studio'), '--workspace', tmp]
            env = dict(os.environ, STUDIO_CACHE_DIR=str(root/'cache'))
            def measure(candidate, output):
                command = studio+['teardown',a,'--motion','--compare',candidate,'--out',str(output)]
                return json.loads(subprocess.check_output(command,env=env,timeout=40))
            matched = measure(b, root/'match')
            different = measure(c, root/'different')
            report = root/'match/motion.json'
            self.assertEqual(json.loads(report.read_bytes())['comparison'], matched['comparison'])
            before = report.read_bytes()
            refused = subprocess.run(studio+['teardown',a,'--motion','--out',str(report.parent)],
                                     env=env,capture_output=True,timeout=20)
            self.assertEqual(refused.returncode,1)
            self.assertEqual(report.read_bytes(),before)
            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_teardown','arguments':{'files':[a],'motion':True,'compare':b,'out':str(root/'mcp')}}}
            rpc = subprocess.run(studio+['mcp'],env=env,input=(json.dumps(request)+'\n').encode(),
                                 capture_output=True,timeout=40,check=True)
            reply = json.loads(rpc.stdout)['result']
            self.assertFalse(reply['isError'],reply)
            self.assertEqual(json.loads(reply['content'][0]['text'])['comparison'],matched['comparison'])
        self.assertEqual(matched['reference']['properties']['x']['easing'],'in_quad')
        self.assertEqual(matched['comparison']['x'],{'start_error_ms':80.0,'duration_error_ms':80.0,'easing_family_match':True})
        self.assertFalse(different['comparison']['x']['easing_family_match'])
        self.assertEqual(matched['comparison']['y']['status'],'unread')
        print('T1 recovered',matched['comparison']['x'],'and rejected a different easing family')


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(MotionTest).run(result)
    return check('T1 motion teardown through CLI/MCP with decoded timing and easing oracle', result.wasSuccessful(),
                 '\n'.join(text for _,text in result.failures+result.errors))
