"""Code-value and tag verification through Studio check, MCP and render."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import numpy as np
from PIL import Image
from .. import scratch, schema

ROOT = Path(__file__).resolve().parents[2]


class SdrTest(scratch.TestCase):
    def test_managed_sdr_render(self):
        with scratch.TemporaryDirectory(prefix='studio-sdr-') as temp:
            root = Path(temp)
            colors = [(128, 128, 128), (176, 104, 75), (46, 131, 94)]
            image = Image.new('RGB', (192, 96))
            for i, color in enumerate(colors):
                image.paste(color, (i*64, 0, (i+1)*64, 96))
            image.save(root/'patch.png')
            effect = {'type':'grade_sdr','source_space':'display-p3','working_space':'display-p3',
                      'output_space':'bt709','gamut':'clip','exposure_stops':.25}
            edit = {'canvas':{'width':192,'height':96,'fps':25},'profile':'neutral',
                    'sources':{'chart':'patch.png'},
                    'shots':[{'name':'chart','source':'chart','frames':8,'fx':[effect]}]}
            path = root/'chart.edit.json'
            path.write_text(json.dumps(edit))
            studio = [sys.executable, str(ROOT/'studio'), '--workspace', temp]
            env = dict(os.environ, STUDIO_CACHE_DIR=str(root/'cache'))

            def command(*args, ok=True, data=None):
                proc = subprocess.run(studio+list(args), input=data, capture_output=True, env=env, timeout=45)
                self.assertEqual(proc.returncode == 0, ok, proc.stdout.decode()+proc.stderr.decode())
                return json.loads(proc.stdout)

            import jsonschema
            local = schema.build()
            local.pop('$id', None)
            getattr(jsonschema, 'Draft202012Validator', jsonschema.Draft7Validator)(local).validate(edit)
            self.assertEqual(schema.build(), json.loads((ROOT/'schemas'/'edit.schema.json').read_text()))
            self.assertEqual(command('check', str(path), '--json')['status'], 'ok')
            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_render','arguments':{'edit':str(path),'out':str(root/'preview'),'stills':'3'}}}
            reply = command('mcp',data=(json.dumps(request)+'\n').encode())['result']
            self.assertFalse(reply['isError'], reply)
            still = json.loads(reply['content'][0]['text'])['stills'][0]

            # Explicit reference P3-to-709 primaries and independent scalar transfers.
            matrix = [[1.22494018,-.22494018,0],[-.04205695,1.04205695,0],
                      [-.01963755,-.07863605,1.09827360]]
            def oracle(rgb):
                decoded = [(v/255)/12.92 if v/255 <= .04045 else ((v/255+.055)/1.055)**2.4 for v in rgb]
                linear = [min(1,max(0,sum(value*p for value,p in zip(decoded,row))*2**.25)) for row in matrix]
                return [round((4.5*x if x < .018 else 1.099*x**.45-.099)*255) for x in linear]
            expected = np.array([oracle(rgb) for rgb in colors])
            with Image.open(still) as rendered:
                actual = np.asarray(rendered.convert('RGB'))[48,[32,96,160]]
            still_error = np.abs(actual-expected).max()
            self.assertLessEqual(still_error, 1)

            video = root/'grade.mp4'
            command('render',str(path),'--draft','--out',str(video))
            meta = json.loads(subprocess.check_output(
                ['ffprobe','-v','error','-select_streams','v:0','-show_streams','-of','json',str(video)],timeout=15))
            stream = meta['streams'][0]
            self.assertEqual([stream[k] for k in ('color_space','color_primaries','color_transfer','color_range')],
                             ['bt709','bt709','bt709','tv'])
            raw = subprocess.check_output(['ffmpeg','-v','error','-i',str(video),'-frames:v','1',
                                           '-f','rawvideo','-pix_fmt','rgb24','-'],timeout=15)
            actual = np.frombuffer(raw,np.uint8).reshape(96,192,3)[48,[32,96,160]]
            video_error = np.abs(actual-expected).max()
            self.assertLessEqual(video_error, 3)
            print('E0 still/encoded max code error:', still_error, video_error)

            for change in ({'output_space':'display-p3'}, {'gamut':'reject'},
                           {'from_frame':1}, {'exposure_stops':{'from':0,'to':1}}):
                invalid = copy.deepcopy(edit)
                invalid['shots'][0]['fx'][0].update(change)
                path.write_text(json.dumps(invalid))
                self.assertEqual(command('check',str(path),'--json',ok=False)['status'],'error')
            image.convert('RGBA').save(root/'patch.png')
            path.write_text(json.dumps(edit))
            self.assertEqual(command('check',str(path),'--json',ok=False)['status'],'error')


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(SdrTest).run(result)
    details = '\n'.join(detail for _, detail in result.failures + result.errors)
    return check('E0 managed SDR grade through confined CLI/MCP, code values and BT.709 tags',
                 result.wasSuccessful(), details)
