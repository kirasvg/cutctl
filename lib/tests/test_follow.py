"""Following: a moving crop, the pointer in a screen recording, any object, tracked redaction, video-aligned
mattes, and shorts from rotated or fractional-rate phone clips."""
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

import numpy as np
from PIL import Image, ImageDraw

from .. import cli, follow, fsutil, media, render, scratch, shorts, spec
from .test_conform import ff, picture, write_raw


def desktop(w=640, h=360):
    im = Image.new("RGB", (w, h), (240, 240, 244))
    d = ImageDraw.Draw(im)
    r = np.random.RandomState(1)
    for k in range(40):
        x, y = int(r.randint(0, w - 60)), int(r.randint(0, h - 12))
        d.rectangle((x, y, x + int(r.randint(20, 60)), y + 5), fill=tuple(int(v) for v in r.randint(40, 200, 3)))
    return im


def pointer(im, x, y):
    im = im.copy()
    ImageDraw.Draw(im).polygon([(x, y), (x, y + 17), (x + 5, y + 13), (x + 12, y + 12)], fill=(0, 0, 0), outline=(255, 255, 255))
    return np.asarray(im)


class FollowTests(scratch.TestCase):
    def setUp(self):
        self.temp = scratch.TemporaryDirectory(prefix="studio-follow-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args):
        out, old = io.StringIO(), sys.stdout
        sys.stdout = out
        try:
            code = cli.main([str(a) for a in args])
        finally:
            sys.stdout = old
        return code, json.loads(out.getvalue())

    def test_crop_matches_a_static_focus_and_glides(self):
        clip = self.root / "wide.mp4"
        write_raw(clip, [np.asarray(picture(640, 360))] * 30)
        shot = {"frames": 25, "in_s": 0}
        W, H = 120, 216
        for x in (.0, .5, .9):
            centred = list(render._decode(str(clip), dict(shot, frames=1, follow={"keys": [[0, x, .5]]}), W, H, 25))[0]
            DW, DH = follow.cover(str(clip), W, H)
            fx, _ = follow.focus_at([[0, x, .5]], 0, DW, DH, W, H)
            fixed = list(render._decode(str(clip), dict(shot, frames=1, focus=[fx, .5]), W, H, 25))[0]
            self.assertLess(np.abs(centred.astype(int) - fixed).mean(), 2)
        frames = list(render._decode(str(clip), dict(shot, follow={"keys": [[0, .2, .5], [1, .8, .5]]}), W, H, 25))
        self.assertEqual(len(frames), 25)
        whole = list(render._decode(str(clip), {"frames": 1}, *follow.cover(str(clip), W, H), 25))[0]
        for i in (0, 12, 24):
            want = follow.crop(whole, [[0, .2, .5], [1, .8, .5]], i / 25, W, H)
            self.assertLess(np.abs(frames[i].astype(int) - want).mean(), 2, i)

    def test_camera_rests_then_eases(self):
        still = [(0.5 + .03 * math.sin(i), .5) for i in range(48)]
        self.assertLess(np.ptp(follow.camera(still, 12)[:, 0]), .002)
        jump = [(.3, .5)] * 24 + [(.8, .5)] * 36
        path = follow.camera(jump, 12)
        self.assertLess(np.abs(np.diff(path[:, 0])).max(), .12)
        self.assertAlmostEqual(path[-1, 0], .8 - .12, delta=.01)
        keys = follow.thin(np.arange(60) / 12, path)
        self.assertLess(len(keys), 25)
        self.assertLess(max(abs(follow.centre(keys, i / 12)[0] - path[i, 0]) for i in range(60)), .003)

    def test_cursor_is_found_through_pauses_and_scrolls(self):
        base = desktop()
        path = lambda i: (100 + 8 * i, 80 + 3 * i) if i < 40 else (412, 197) if i < 70 else (412 - 6 * (i - 70), 197)
        frames = []
        for i in range(110):
            bg = base if i < 55 else Image.fromarray(np.roll(np.asarray(base), -60, 0))     # a scroll at frame 55
            frames.append(pointer(bg, *path(i)))
        clip = self.root / "screen.mp4"
        write_raw(clip, frames)
        code, report = self.run_cli("follow", clip, "--what", "cursor", "--out", self.root / "c.json")
        self.assertFalse(code)
        points, _ = follow.cursor(str(clip), 0, 110 / 25)
        errors = [math.hypot(p[0] * 640 - path(round(k * 25 / 12))[0], p[1] * 360 - path(round(k * 25 / 12))[1])
                  for k, p in enumerate(points) if 2 <= k and round(k * 25 / 12) < 108]
        self.assertLess(np.median(errors), 12)
        self.assertLess(np.percentile(errors, 95), 30)
        saved = json.loads((self.root / "c.json").read_text())
        problems = []
        follow.validate(saved["follow"], "t", problems.append)
        self.assertEqual(problems, [])
        still = self.root / "still.mp4"
        write_raw(still, [np.asarray(base)] * 20)
        with self.assertRaises(ValueError):
            follow.plan(str(still), "cursor")

    @unittest.skipUnless(sys.platform == "darwin", "Apple Vision needs macOS")
    def test_object_is_tracked_both_ways_and_redacted_in_a_shot(self):
        r = np.random.RandomState(3)
        patch = np.kron(r.randint(0, 255, (8, 8, 3)), np.ones((8, 8, 1))).astype(np.uint8)
        ground = (np.asarray(picture(640, 360, 9)) * .35 + 90).astype(np.uint8)
        where = lambda i: (60 + 8 * i, 100 + int(40 * math.sin(i / 8)))
        frames = []
        for i in range(50):
            f = ground.copy()
            x, y = where(i)
            f[y:y + 64, x:x + 64] = patch
            frames.append(f)
        clip = self.root / "thing.mp4"
        write_raw(clip, frames)
        edit = self.root / "e.edit.json"
        edit.write_text(json.dumps({"canvas": {"width": 270, "height": 480, "fps": 25}, "sources": {"a": str(clip)},
                                    "shots": [{"name": "s", "source": "a", "in_s": .4, "frames": 30, "focus": [.45, .5]}]}))
        x, y = where(25)
        box = [x / 640, y / 360, 64 / 640, 64 / 360]
        code, report = self.run_cli("follow", clip, "--what", "object", "--at", 1, "--box", *box, "--edit", edit, "--shot", "s",
                                    "--hide", "solid", "--out", self.root / "o.json")
        full = json.loads((self.root / "o.json").read_text())
        self.assertGreater(full["lowest_confidence"], .3, report)
        for t, bx, by, bw, bh in full["boxes"][::7]:
            x, y = where(round(t * 25))
            self.assertLess(math.hypot((bx + bw / 2) * 640 - x - 32, (by + bh / 2) * 360 - y - 32), 20, t)
        # The redact effect, in the shot's own framing, covers the patch wherever it is.
        doc = json.loads(edit.read_text())
        plain = list(render._decode(str(clip), doc["shots"][0], 270, 480, 25))
        doc["shots"][0]["fx"] = [full["redact"]]
        edit.write_text(json.dumps(doc))
        E = spec.load(str(edit))
        self.assertEqual(spec.check(E)[0], [])
        E["shots"][0]["fx"][0]["color"] = "#00ff00"
        hidden = [np.uint8(x * 255) for _, x in render._footage(E["shots"][0], E, 270, 480, 0)]
        s = 480 / 360
        for i in (0, 14, 29):
            x, y = where(10 + i)
            cx = (x + 32) * s - .45 * (640 * s - 270)
            cy = (y + 32) * s
            if 0 < cx < 270:
                self.assertTrue(np.array_equal(hidden[i][int(cy), int(cx)], [0, 255, 0]), i)
            self.assertTrue(np.array_equal(hidden[i][-1, -1], plain[i][-1, -1]))

    def test_video_aligned_matte_uses_the_source_frame(self):
        clip = self.root / "v.mp4"
        write_raw(clip, [np.asarray(picture(320, 240))] * 40)
        for n in range(40):
            m = np.zeros((240, 320), np.uint8)
            m[:, n * 8:n * 8 + 8] = 255
            Image.fromarray(m).save(self.root / ("%05d.png" % n))
        doc = {"canvas": {"width": 320, "height": 240, "fps": 25}, "sources": {"a": str(clip)}, "shots": [
            {"name": "s", "source": "a", "in_s": .4, "speed": 2, "frames": 10, "cutout": True, "background": {"color": "#000000"},
             "matte": {"file": str(self.root / "%05d.png"), "start": 0, "source_aligned": True, "cleanup": False}}]}
        path = self.root / "m.edit.json"
        path.write_text(json.dumps(doc))
        E = spec.load(str(path))
        self.assertEqual(spec.check(E)[0], [])
        out = list(render.shot_frames(E["shots"][0], E, 320, 240, 0, str(self.root)))
        for i in (0, 4, 9):
            column = np.asarray(out[i]).astype(int).sum((0, 2))
            self.assertAlmostEqual(float((column * np.arange(320)).sum() / column.sum()), (10 + 2 * i) * 8 + 3.5, delta=1.5)
        doc["shots"][0]["frames"] = 20
        path.write_text(json.dumps(doc))
        self.assertTrue(any("missing frame" in e for e in spec.check(spec.load(str(path)))[0]))

    def test_shorts_take_a_rotated_fractional_rate_phone_clip(self):
        flat = self.root / "flat.mp4"
        clip = self.root / "phone.mov"
        ff("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30000/1001:duration=6", "-f", "lavfi", "-i",
           "sine=frequency=500:sample_rate=48000:duration=6", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", flat)
        ff("-display_rotation", "90", "-i", flat, "-c", "copy", clip)
        self.assertEqual((media.probe(str(clip))["video"]["width"], media.probe(str(clip))["video"]["height"]), (240, 320))
        transcript = self.root / "t.json"
        transcript.write_text(json.dumps({"time_base": "decoded_audio_local", "source": {"sha256": fsutil.sha256_file(clip), "audio_start_s": None},
                                          "segments": [{"start_s": 1, "end_s": 4, "text": "the red door"}]}))
        plan = shorts.save_plan(str(clip), str(transcript), "red door", str(self.root / "p.json"))
        self.assertEqual(plan["fps"], 30)
        got = shorts.select(str(clip), str(transcript), str(self.root / "p.json"), plan["candidates"][0]["id"], str(self.root / "d"))
        E = spec.load(got["edit"])
        self.assertEqual(spec.check(E)[0], [])
        frame = next(render._decode(str(clip), dict(E["shots"][0], frames=1), 270, 480, 30))
        self.assertGreater(frame.std(), 20)


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(FollowTests).run(result)
    return check('following: moving crop, pointer, objects, tracked redaction, video mattes, phone clips in shorts',
                 result.wasSuccessful(), '; '.join(t for _, t in result.failures + result.errors) or '%d tests passed' % result.testsRun)


if __name__ == '__main__':
    unittest.main()
