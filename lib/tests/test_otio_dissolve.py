"""Independently authored incoming-only OTIO dissolve round trip."""
import copy
import json
import os
from pathlib import Path
import subprocess
import unittest

import numpy as np

from .. import executor, otio_import, render, runtime, scratch, spec
from .test_plain_cuts import make_source


def fixture(name):
    def time(n):
        return {'OTIO_SCHEMA': 'RationalTime.1', 'value': n, 'rate': 25.0}
    def clip(label, start, length):
        return {'OTIO_SCHEMA': 'Clip.1', 'name': label,
                'source_range': {'OTIO_SCHEMA': 'TimeRange.1', 'start_time': time(start), 'duration': time(length)},
                'media_reference': {'OTIO_SCHEMA': 'ExternalReference.1', 'target_url': name}}
    transition = {'OTIO_SCHEMA': 'Transition.1', 'name': 'Incoming dissolve', 'transition_type': 'SMPTE_Dissolve',
                  'in_offset': time(0), 'out_offset': time(4)}
    return {'OTIO_SCHEMA': 'Timeline.1', 'name': 'Fixture',
            'tracks': {'OTIO_SCHEMA': 'Stack.1', 'children': [
                {'OTIO_SCHEMA': 'Track.1', 'kind': 'Video',
                 'children': [clip('A', 5, 10), transition, clip('B', 25, 15)]}]}}


class DissolveImportTests(scratch.TestCase):
    def test_foreign_cli_export_canonical_reimport_and_frames(self):
        with scratch.TemporaryDirectory(prefix='studio-c1-') as tmp:
            root = Path(tmp)
            movie, _ = make_source(root, 25)
            incoming = root / 'input.otio'
            foreign = fixture(movie.name)
            incoming.write_text(json.dumps(foreign))
            initial = incoming.read_bytes()
            imported = subprocess.run(runtime.command() + ['import-otio', str(incoming), '--out', str(root/'bundle'),
                                      '--width', '96', '--height', '64', '--fps', '25'], capture_output=True, text=True)
            self.assertEqual(imported.returncode, 0, imported.stdout + imported.stderr)
            receipt = json.loads(imported.stdout)
            path = Path(receipt['edit'])
            raw = json.loads(path.read_text())
            self.assertEqual(raw['shots'][1]['transition'], {'type': 'dissolve', 'frames': 4})
            studio = runtime.command() + ['--workspace', str(root)]
            env = dict(os.environ, STUDIO_CACHE_DIR=str(root/'cache'))
            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_import_otio','arguments':{'file':str(incoming),'out':str(root/'mcp'),
                                                        'width':96,'height':64,'fps':25}}}
            rpc = subprocess.run(studio+['mcp'],input=json.dumps(request)+'\n',text=True,env=env,
                                 capture_output=True,timeout=40,check=True)
            result = json.loads(rpc.stdout)['result']
            self.assertFalse(result['isError'], result)
            mcp = json.loads(result['content'][0]['text'])
            self.assertEqual(path.read_bytes(),Path(mcp['edit']).read_bytes())
            self.assertEqual(Path(receipt['timeline']).read_bytes(),Path(mcp['timeline']).read_bytes())
            canon = root / 'exported.otio'
            subprocess.run(studio+['interchange',str(path),'--out',str(canon)],env=env,
                           capture_output=True,timeout=40,check=True)
            self.assertEqual(canon.read_bytes(), Path(receipt['timeline']).read_bytes())
            again = otio_import.import_file(canon, root/'again', 96, 64, 25)
            self.assertEqual(path.read_bytes(), Path(again['edit']).read_bytes())
            with self.assertRaisesRegex(ValueError, 'does not implement C1'):
                executor.execute(canon, root/'blocked.mp4')
            self.assertFalse((root/'blocked.mp4').exists())
            decoded = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(movie), '-map', '0:v:0',
                                               '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'])
            source = np.frombuffer(decoded, np.uint8).reshape(-1, 64, 96, 3)
            expected = np.concatenate([source[5:15], source[25:40]])
            for j in range(4):
                weight = (j+1) / 5
                expected[10+j] = np.floor(source[15+j] * (1-weight) + source[25+j] * weight + 0.5)
            edit = spec.load(str(path))
            frames = np.stack([frame for _, _, frame in render.stream(edit, 96, 64, [0, 10], [0, 1], tmp, {})])
            self.assertEqual(len(frames), 25)
            max_error = int(np.abs(frames.astype(int)-expected).max())
            self.assertLessEqual(max_error, 1)
            self.assertEqual(incoming.read_bytes(), initial)
            print('C1 25 raw frames, blend [10,14), max code error:', max_error)
            for index, change in enumerate(('precut', 'off-grid', 'unsupported', 'handles', 'last')):
                bad = copy.deepcopy(foreign)
                items = bad['tracks']['children'][0]['children']
                if change == 'precut':
                    items[1]['in_offset']['value'] = 1
                elif change == 'off-grid':
                    items[1]['out_offset']['value'] = 2.5
                elif change == 'unsupported':
                    items[1]['transition_type'] = 'wipe'
                elif change == 'handles':
                    items[0]['source_range']['start_time']['value'] = 47
                else:
                    items.pop()
                incoming.write_text(json.dumps(bad))
                out = root/f'bad-{index}'
                with self.assertRaises(otio_import.Refused):
                    otio_import.import_file(incoming, out, 96, 64, 25)
                self.assertFalse(out.exists())


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(DissolveImportTests).run(result)
    return check('C1 incoming-only OTIO dissolve', result.wasSuccessful(),
                 '; '.join(t for _, t in result.failures + result.errors) or '25 decoded frames and five refusals')
