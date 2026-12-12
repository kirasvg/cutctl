"""Verify offline handoff timing and negative cases without loading Resolve."""
import json
from pathlib import Path
import subprocess
import sys
import os
import unittest

from .. import scratch

ROOT = Path(__file__).resolve().parents[2]


def fixture(root):
    root.mkdir()
    media=root/'source.mov'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=96x64:rate=25',
                    '-frames:v','80','-an','-c:v','prores_ks','-profile:v','3',
                    '-pix_fmt','yuv422p10le',str(media)],check=True,timeout=20)
    data={'canvas':{'width':96,'height':64,'fps':25},'sources':{'a':'source.mov'},
          'shots':[{'id':'shot-a','name':'Opening','source':'a','in_s':.4,'frames':20},
                   {'id':'shot-b','name':'Second','source':'a','in_s':1.6,'frames':24}]}
    edit=root/'edit.json'
    edit.write_text(json.dumps(data))
    return edit


class HandoffTest(scratch.TestCase):
    def test_source_linked_offsets_and_refusals(self):
        with scratch.TemporaryDirectory(prefix='studio-otio-handoff-') as directory:
            fixture_dir=Path(directory)/'fixture'
            edit=fixture(fixture_dir)
            out=fixture_dir/'bundle'
            before=edit.read_bytes()
            studio = [sys.executable, str(ROOT/'studio'), '--workspace', directory]
            env = dict(os.environ, STUDIO_CACHE_DIR=str(Path(directory)/'cache'))
            command = studio+['resolve',str(edit),'--otio-handoff']
            report=json.loads(subprocess.check_output(command+[str(out)], timeout=25, env=env))
            self.assertEqual(report['duration_frames'],44)
            self.assertEqual([s['timeline_frames'] for s in report['shots']],[[0,20],[20,44]])
            self.assertEqual([s['source_frames'] for s in report['shots']],[[10,30],[40,64]])
            self.assertFalse(report['rendered_media'])
            wire=(out/'timeline.otio').read_bytes()
            clips=json.loads(wire)['tracks']['children'][0]['children']
            self.assertEqual([s['source_range']['start_time']['value'] for s in clips],[10,40])
            self.assertEqual([s['metadata']['studio']['id'] for s in clips],['shot-a','shot-b'])
            self.assertTrue(all(s['media_reference']['target_url']==(fixture_dir/'source.mov').resolve().as_uri() for s in clips))
            self.assertEqual(set(p.name for p in out.iterdir()),{'timeline.otio','handoff.json'})
            rejects = [(out,None), (fixture_dir/'nonzero-focus',{'focus':[.6,.5]}),
                       (fixture_dir/'layers',{'layers':[]}), (fixture_dir/'handle',{'in_s':3.12}),
                       (fixture_dir/'retime',{'speed':2})]
            for goal,patch in rejects:
                if patch:
                    doc=json.loads(before)
                    doc['shots'][0].update(patch)
                    edit.write_text(json.dumps(doc))
                run=subprocess.run(command+[str(goal)],env=env,capture_output=True,timeout=25)
                self.assertEqual(run.returncode,1)
                if patch:self.assertFalse(goal.exists())
            self.assertEqual((out/'timeline.otio').read_bytes(),wire)
            edit.write_bytes(before)
            (fixture_dir/'edit.notes.json').write_text('{}')
            blocked=subprocess.run(command+[str(fixture_dir/'notes-blocked')],env=env,capture_output=True,timeout=25)
            self.assertEqual(blocked.returncode,1)
            self.assertFalse((fixture_dir/'notes-blocked').exists())

            (fixture_dir/'edit.notes.json').unlink()
            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_resolve','arguments':{'edit':str(edit),'otio_handoff':str(fixture_dir/'mcp')}}}
            rpc = subprocess.run(studio+['mcp'], env=env, input=(json.dumps(request)+'\n').encode(),
                                 capture_output=True,timeout=25,check=True)
            result = json.loads(rpc.stdout)['result']
            self.assertFalse(result['isError'],result)
            self.assertEqual(json.loads(result['content'][0]['text']),report)
            self.assertEqual((fixture_dir/'mcp'/'timeline.otio').read_bytes(),wire)
            legacy = subprocess.run(studio+['resolve',str(edit),'--video',str(fixture_dir/'source.mov')],
                                    env=env,capture_output=True,timeout=10)
            self.assertEqual(legacy.returncode,1)
            self.assertIn('Only --otio-handoff', legacy.stdout.decode())
            self.assertEqual(edit.read_bytes(),before)


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(HandoffTest).run(result)
    return check('M2 offline confined CLI/MCP source-linked handoff and refusals', result.wasSuccessful(),
                 '\n'.join(text for _,text in result.failures+result.errors))
