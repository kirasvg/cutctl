"""Known projective endpoints, witness failure, occlusion and explicit recovery."""
import json
from pathlib import Path
import subprocess
import sys
import os
import unittest

import numpy as np

from PIL import Image
from .. import scratch, schema
from ..planar_track import COLORS, UV, project

ROOT = Path(__file__).resolve().parents[2]


class TrackTest(scratch.TestCase):
    def test_cli_oracle(self):
        truth=[]
        frames=[]
        for index in range(8):
            h=np.array([[76,4,30+2*index],[5,68,30+index],[.08,.015,1.]])
            truth.append(project(h,UV))
            image=np.zeros((128,160,3),np.uint8)
            for i,((x,y),color) in enumerate(zip(truth[-1],COLORS)):
                if index==3 and i==1:
                    continue
                if index==6 and i==4:
                    y+=10
                x,y=round(x),round(y)
                image[y-2:y+3,x-2:x+3]=color
            frames.append(image)
        with scratch.TemporaryDirectory(prefix='studio-plane-') as tmp:
            root = Path(tmp)
            path = root/'target.mkv'
            subprocess.run(['ffmpeg','-v','error','-f','rawvideo','-pix_fmt','rgb24','-s','160x128',
                            '-r','25','-i','-','-c:v','ffv1','-pix_fmt','bgr0',str(path)],
                           input=np.asarray(frames).tobytes(),check=True,timeout=20)
            env = dict(os.environ, STUDIO_CACHE_DIR=str(root/'cache'))
            studio = [sys.executable, str(ROOT/'studio'), '--workspace', tmp]
            def command(*args, data=None, good=True):
                proc = subprocess.run(studio+list(args), input=data, env=env, capture_output=True, timeout=40)
                self.assertEqual(proc.returncode == 0, good, proc.stdout.decode()+proc.stderr.decode())
                return proc.stdout
            raw = command('track-plane', str(path), '--reanchor', '5')
            result = json.loads(raw)
            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_track_plane','arguments':{'file':str(path),'reanchor':[5]}}}
            reply = json.loads(command('mcp', data=(json.dumps(request)+'\n').encode()))['result']
            self.assertFalse(reply['isError'], reply)
            self.assertEqual(json.loads(reply['content'][0]['text']), result)

            from hashlib import sha256
            report = root/'plane.json'
            report.write_bytes(raw)
            anchor = {'file':'plane.json','sha256':'sha256:'+sha256(raw).hexdigest(),'uv':[.25,.75]}
            edit = {'canvas':{'width':160,'height':128,'fps':25}, 'profile':'neutral',
                    'sources':{'clip':'target.mkv'},
                    'shots':[{'name':'follow','source':'clip','in_s':.04,'frames':7,
                              'layers':[{'type':'rect','at':{'plane':anchor},'size':[.06,.07],'color':'#ffffff'}]}]}
            edit_path = root/'follow.edit.json'
            edit_path.write_text(json.dumps(edit))
            import jsonschema
            edit_schema = schema.build()
            edit_schema.pop('$id', None)
            validator = getattr(jsonschema, 'Draft202012Validator', jsonschema.Draft7Validator)(edit_schema)
            validator.validate(edit)
            self.assertEqual(json.loads(command('check', str(edit_path), '--json'))['status'], 'ok')
            rendered = json.loads(command('render',str(edit_path),'--stills','0,1,2,3,4,5,6',
                                          '--out',str(root/'stills'),'--workers','1'))
            visible = []
            for frame, image in enumerate(rendered['stills']):
                frame_source = frame+1
                with Image.open(image) as still:
                    yy, xx = np.nonzero(np.min(np.asarray(still.convert('RGB')),axis=2)>230)
                if frame_source in (3,4,6,7):
                    self.assertEqual(len(xx), 0)
                    continue
                self.assertGreater(len(xx), 10)
                h = np.array([[76,4,30+2*frame_source],[5,68,30+frame_source],[.08,.015,1.]])
                truth_at = project(h, [anchor['uv']])[0]
                error = np.linalg.norm([xx.mean()-truth_at[0], yy.mean()-truth_at[1]])
                visible.append(float(error))
                self.assertLess(error, 2.0)
            self.assertEqual(len(visible), 3)
            print('F0 decoded overlay max anchor error (px):', max(visible))
            report.write_bytes(raw+b' ')
            bad = json.loads(command('check',str(edit_path),'--json',good=False))
            self.assertIn('report changed',bad['findings'][0]['message'])
            report.write_bytes(raw)
            source_bytes = path.read_bytes()
            path.write_bytes(source_bytes+b'changed')
            bad = json.loads(command('check',str(edit_path),'--json',good=False))
            self.assertIn('source digest differs', bad['findings'][0]['message'])
            path.write_bytes(source_bytes)
            edit['shots'][0]['flip'] = 'horizontal'
            edit_path.write_text(json.dumps(edit))
            self.assertEqual(json.loads(command('check',str(edit_path),'--json',good=False))['status'], 'error')
        rows=result['rows']
        self.assertEqual([r['state'] for r in rows],
                         ['tracked','tracked','tracked','lost','lost','reanchored','lost','lost'])
        self.assertIn('residual',rows[6]['reason'])
        self.assertTrue(all('canvas_from_unit_plane' not in r for r in rows if r['state']=='lost'))
        errors=[float(np.linalg.norm(project(np.array(r['canvas_from_unit_plane']),UV)-t,axis=1).max())
                for r,t in zip(rows,truth) if r['state']!='lost']
        self.assertLess(max(errors),1)
        print('F0 synthetic reprojection p95/max:',float(np.percentile(errors,95)),max(errors))


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(TrackTest).run(result)
    details = '\n'.join(detail for _, detail in result.failures + result.errors)
    return check('F0 five-marker report through CLI, MCP and plane-following rendered placement', result.wasSuccessful(), details)
