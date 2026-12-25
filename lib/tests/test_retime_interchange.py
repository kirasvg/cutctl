"""Constant-speed shots through OTIO: the renderer and the independent executor show the same source frames."""
import copy
import json
import subprocess
import unittest
from pathlib import Path

import numpy as np

from .. import executor, interchange as I, render, scratch, spec

W, H, FPS, BITS, LENGTH = 160, 96, 25, 7, 90


def cell(i):
    x = 4 + i * (W - 8) // BITS
    return x, 30, x + (W - 8) // BITS - 4, 66


def fixture(root):
    """Each frame shows its own index as black and white cells, so any frame can be identified."""
    raw = bytearray()
    for n in range(LENGTH):
        frame = np.full((H, W, 3), 128, np.uint8)
        for i in range(BITS):
            x0, y0, x1, y1 = cell(i)
            frame[y0:y1, x0:x1] = 255 if n >> i & 1 else 0
        raw += frame.tobytes()
    path = root / 'counter.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', '%dx%d' % (W, H),
                    '-r', str(FPS), '-i', '-', '-c:v', 'libx264', '-qp', '0', '-g', '1', '-pix_fmt', 'yuv444p', str(path)],
                   input=bytes(raw), check=True, timeout=60)
    return path


def indices(frames):
    out = []
    for f in frames:
        value = 0
        for i in range(BITS):
            x0, y0, x1, y1 = cell(i)
            value |= (f[(y0 + y1) // 2, (x0 + x1) // 2].mean() > 128) << i
        out.append(value)
    return out


def document(**changes):
    shots = [{'id': 'fast', 'name': 'fast', 'source': 'counter', 'in_s': 0, 'frames': 10, 'speed': 2},
             {'id': 'slow', 'name': 'slow', 'source': 'counter', 'in_s': 0.4, 'frames': 10, 'speed': 0.5},
             {'id': 'odd', 'name': 'odd', 'source': 'counter', 'in_s': 0.8, 'frames': 10, 'speed': 1.5},
             {'id': 'plain', 'name': 'plain', 'source': 'counter', 'in_s': 2, 'frames': 5}]
    doc = {'canvas': {'width': W, 'height': H, 'fps': FPS}, 'profile': 'neutral', 'sources': {'counter': 'counter.mp4'},
           'shots': shots, 'audio': {'target_lufs': -20}}
    for shot, values in changes.items():
        next(s for s in doc['shots'] if s['id'] == shot).update(values)
    return doc


class RetimeInterchangeTests(scratch.TestCase):
    def setUp(self):
        self.tmp = scratch.TemporaryDirectory(prefix='studio-retime-')
        self.root = Path(self.tmp.name).resolve()
        self.source = fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def renderer(self, doc):
        path = self.root / 'edit.json'
        path.write_text(json.dumps(doc))
        e = spec.load(str(path))
        frames, at = [], 0
        for s in e['shots']:
            frames.extend(render.shot_frames(s, e, W, H, at, str(self.root), {}))
            at += s['frames']
        return indices(frames)

    def test_both_executors_show_the_same_source_frames(self):
        doc = document()
        model = I.studio_model(doc, self.root)
        timeline = I.from_model(model)
        otio = self.root / 'retimed.otio'
        otio.write_text(json.dumps(timeline))
        parsed = I.parse(json.loads(otio.read_text()), self.root)
        self.assertEqual([s.get('speed', 1) for s in parsed['shots']], [2, 0.5, 1.5, 1])
        out = self.root / 'independent.mp4'
        executor.execute(otio, out)
        raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(out), '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'],
                             capture_output=True, check=True).stdout
        independent = indices(np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3))
        rendered = self.renderer(doc)
        self.assertEqual(independent, rendered)
        self.assertEqual(rendered[:10], list(range(0, 20, 2)))
        self.assertEqual(rendered[10:20], [10 + i // 2 for i in range(10)])
        self.assertEqual(rendered[30:], list(range(50, 55)))

    def test_refusals(self):
        cases = {'animated': {'speed': {'from': 1, 'to': 2}}, 'too fast': {'speed': 40}, 'zero': {'speed': 0},
                 'flag': {'speed': True}, 'audio': {'keep_audio': True}, 'past the end': {'in_s': 3.2}}
        for name, values in cases.items():
            with self.subTest(name):
                with self.assertRaises(I.Unsupported):
                    I.studio_model(document(fast=values), self.root)

    def test_otio_edits_outside_the_profile_are_refused(self):
        timeline = I.from_model(I.studio_model(document(), self.root))
        clip = timeline['tracks']['children'][0]['children'][0]
        for name, change in (('scalar', lambda e: e.update(time_scalar=40)), ('two warps', None), ('freeze', lambda e: e.update(OTIO_SCHEMA='FreezeFrame.1')),
                             ('extra', lambda e: e.update(metadata={'curve': 'ease'}))):
            with self.subTest(name):
                bad = copy.deepcopy(timeline)
                effects = bad['tracks']['children'][0]['children'][0]['effects']
                if change:
                    change(effects[0])
                else:
                    effects.append(copy.deepcopy(effects[0]))
                with self.assertRaises(I.Unsupported):
                    I.parse(bad, self.root)
        self.assertEqual(clip['effects'][0]['time_scalar'], 2)


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(RetimeInterchangeTests).run(result)
    return check('retimed OTIO: constant speed round-trips and both executors show the same source frames',
                 result.wasSuccessful(),
                 '; '.join(t for _, t in result.failures + result.errors) or '%d tests passed' % result.testsRun)
