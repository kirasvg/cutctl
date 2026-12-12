"""CLI compilation and decoded frames against a literal two-track oracle."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
import wave

import numpy as np

from .. import scratch, schema

ROOT = Path(__file__).resolve().parents[2]


class CompositionTest(scratch.TestCase):
    def test_track_order_gaps_and_offsets_through_cli(self):
        with scratch.TemporaryDirectory(prefix='studio-b2-') as tmp:
            root = Path(tmp)
            def run(*cmd, input=None, ok=True):
                env = dict(os.environ, STUDIO_CACHE_DIR=str(root / 'cache'))
                p = subprocess.run(cmd, cwd=root, env=env, input=input, capture_output=True, timeout=60)
                self.assertEqual(p.returncode == 0, ok, p.stderr.decode(errors='replace'))
                return p.stdout

            for key, levels in (('bottom', [34, 64, 94, 124, 154, 184, 214, 244]),
                                ('top', [200, 180, 160, 140, 120, 100, 80, 60])):
                raw = np.broadcast_to(np.array(levels, dtype=np.uint8)[:, None, None, None], (8, 64, 96, 3)).tobytes()
                run('ffmpeg', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', '96x64',
                    '-r', '25', '-i', '-', '-c:v', 'ffv1', '-pix_fmt', 'bgr0', key + '.mkv', input=raw)

            def gap(id_, frames):
                return {'id': id_, 'kind': 'gap', 'frames': frames}

            def clip(id_, frames, source, source_frame, **kwargs):
                return {'id': id_, 'kind': 'clip', 'frames': frames, 'source': source,
                        'source_frame': source_frame, **kwargs}

            doc = {'schema': 'studio.picture-tracks/1', 'canvas': {'width': 96, 'height': 64, 'fps': 25},
                   'frames': 8, 'sources': {'bottom': 'bottom.mkv', 'top': 'top.mkv'},
                   'tracks': [
                       {'id': 'v1', 'items': [clip('b1', 3, 'bottom', 1), gap('g1', 3), clip('b2', 2, 'bottom', 5)]},
                       {'id': 'v2', 'items': [gap('g2', 1), clip('t1', 4, 'top', 2, opacity=0.5),
                                              gap('g3', 2), clip('t2', 1, 'top', 0, opacity=1)]}]}
            inp = root / 'tracks.json'
            inp.write_text(json.dumps(doc))
            compiler = [sys.executable, str(ROOT / 'tools/compose_tracks.py'), 'tracks.json', '--out']
            report = json.loads(run(*compiler, 'stack.edit.json'))
            self.assertEqual([r['frames'] for r in report['spans']], [[0,1],[1,3],[3,5],[5,6],[6,7],[7,8]])
            before = (root / 'stack.edit.json').read_bytes()
            run(*compiler, 'stack.edit.json', ok=False)
            self.assertEqual((root / 'stack.edit.json').read_bytes(), before)
            studio = [sys.executable, str(ROOT / 'studio')]
            run(*studio, 'check', 'stack.edit.json')
            run(*studio, 'render', 'stack.edit.json', '--draft', '--workers', '1', '--out', 'stack.mp4')
            raw = run('ffmpeg', '-v', 'error', '-i', 'stack.mp4', '-map', '0:v:0', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-')
            frames = np.frombuffer(raw, np.uint8).reshape(-1, 64, 96, 3)
            # First frame lower-only, next two 50/50, next two upper over black,
            # then both gaps, one lower-only, and finally opaque upper over lower.
            expected = [64, 127, 132, 60, 50, 0, 184, 200]
            self.assertEqual(len(frames), len(expected))
            error = float(np.max(np.abs(frames.astype(float) - np.array(expected)[:, None, None, None])))
            self.assertLessEqual(error, 3.0)
            print('B2 decoded frame means:', frames.mean(axis=(1,2,3)).tolist(), 'maximum error:', error)
            signal = (4500*np.sin(2*np.pi*431*np.arange(19200)/48000)).astype('<i2')
            with wave.open(str(root/'voice.wav'), 'wb') as wav:
                wav.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
                wav.writeframes(np.repeat(signal[:,None], 2, axis=1).tobytes())
            doc['sources']['voice'] = 'voice.wav'
            doc['audio'] = {'target_lufs': -70, 'clips': [
                {'id': 'dialog', 'source': 'voice', 'frame': 2,
                 'in_s': .04, 'dur_s': .16, 'fade_s': 0},
            ]}
            authored = root/'project.edit.json'
            authored.write_text(json.dumps(doc))
            authored_bytes = authored.read_bytes()
            import jsonschema
            validator = getattr(jsonschema, 'Draft202012Validator', jsonschema.Draft7Validator)(schema.build())
            validator.validate(doc)
            self.assertEqual(schema.build(), json.loads((ROOT/'schemas'/'edit.schema.json').read_text()))
            workspace_studio = studio+['--workspace', str(root)]
            check = json.loads(run(*workspace_studio, 'check', str(authored), '--json'))
            self.assertEqual(check['status'], 'ok', check)
            plan = check['picture_tracks']
            self.assertEqual(plan['spans'], report['spans'])
            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_check','arguments':{'edit':str(authored),'json':True}}}
            message = json.loads(run(*workspace_studio, 'mcp', input=(json.dumps(request)+'\n').encode()))['result']
            self.assertFalse(message['isError'], message)
            self.assertEqual(json.loads(message['content'][0]['text'])['picture_tracks'], plan)
            run(*studio, 'render', str(authored), '--draft', '--workers', '1', '--out', 'authored.mp4')
            request['params'] = {'name':'studio_render','arguments':{
                'edit':str(authored),'draft':True,'out':str(root/'mcp.mp4')}}
            message = json.loads(run(*workspace_studio, 'mcp', input=(json.dumps(request)+'\n').encode()))['result']
            self.assertFalse(message['isError'], message)
            receipt = json.loads(message['content'][0]['text'])
            self.assertEqual(receipt['checks']['picture_tracks'], plan)
            self.assertEqual(receipt['frames'], 8)
            direct = run('ffmpeg', '-v', 'error', '-i', 'authored.mp4', '-map', '0:v:0', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-')
            self.assertEqual(raw, direct)
            sidecar = json.loads((root/'authored.mp4.studio.json').read_text())
            self.assertEqual(sidecar['picture_tracks'], plan)
            with wave.open(str(root/'authored_stems/location.wav'), 'rb') as stem:
                actual = np.frombuffer(stem.readframes(8*1920), '<i2').reshape(-1, 2)
            self.assertEqual(len(actual), 15360)
            self.assertFalse(np.any(actual[:3840]))
            self.assertFalse(np.any(actual[11520:]))
            correlation = np.corrcoef(actual[3840:11520, 0], signal[1920:9600])[0,1]
            self.assertGreater(correlation, .999)
            self.assertTrue(np.array_equal(actual[:,0], actual[:,1]))
            print('B2 direct render location: active range [3840,11520), source correlation:', correlation)
            batch = root/'batch.json'
            batch.write_text(json.dumps({'schema':'oep.ops/0.2','base_revision':check['document']['revision'],'ops':[]}))
            denied = json.loads(run(*studio, 'apply', str(authored), str(batch), ok=False))
            self.assertEqual(denied['findings'][0]['code'], 'tracks.unsupported')
            self.assertEqual(authored.read_bytes(), authored_bytes)
            self.assertFalse((root/'project.edit.json.lock').exists())
            doc['audio']['clips'][0]['frame'] = 7
            authored.write_text(json.dumps(doc))
            self.assertEqual(json.loads(run(*studio,'check',str(authored),'--json',ok=False))['status'], 'error')
            del doc['audio']
            for bad in ({'frames': 3}, {'source_frame': 7}, {'opacity': True}, {'children': []}):
                item = doc['tracks'][1]['items'][1]
                saved = item.copy()
                item.update(bad)
                inp.write_text(json.dumps(doc))
                run(*compiler, 'refused.edit.json', ok=False)
                self.assertFalse((root/'refused.edit.json').exists())
                item.clear()
                item.update(saved)



def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(CompositionTest).run(result)
    details = '\n'.join(detail for _, detail in result.failures + result.errors)
    return check('B2 editable picture tracks and B1 PCM through CLI and MCP', result.wasSuccessful(), details)
