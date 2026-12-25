"""3D type, the spin transition, caption baselines, styles, vetted blocks, hand edits on pages, and Blender overlays."""
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import numpy as np

from .. import media
from .. import blocks, gfx, layers, runtime, scratch, spec, styles, transitions, type3d
from ..ease import Ctx
from .test_conform import picture, write_raw


class MotionDesignTests(scratch.TestCase):
    def setUp(self):
        self.temp = scratch.TemporaryDirectory(prefix="studio-motion-design-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_type3d_turns_in_place_and_gains_sides(self):
        c = Ctx(0, 10, 0, 25, None, 540, 960, 1)
        L = {"type": "type3d", "text": "CLOCK", "fit": .6, "depth": .3}
        flat = np.asarray(layers.DRAW["type3d"](dict(L, yaw=0, pitch=0, depth=0), c)[0])
        for material in type3d.MATERIALS:
            turned = np.asarray(layers.DRAW["type3d"](dict(L, material=material, yaw=35, pitch=0), c)[0])
            again = np.asarray(layers.DRAW["type3d"](dict(L, material=material, yaw=35, pitch=0), c)[0])
            self.assertTrue(np.array_equal(turned, again))
            self.assertGreater((turned[..., 3] > 128).sum(), 0)
        wide = lambda im: np.ptp(np.nonzero(im[..., 3].max(0) > 128)[0])
        self.assertLess(wide(np.asarray(layers.DRAW["type3d"](dict(L, yaw=60, pitch=0, depth=0), c)[0])), .7 * wide(flat))
        left = np.asarray(layers.DRAW["type3d"](dict(L, yaw=35, pitch=0), c)[0])
        self.assertLess(abs(np.nonzero(left[..., 3].max(0) > 128)[0].mean() - left.shape[1] / 2), .08 * left.shape[1])

    def test_check_knows_type3d(self):
        def errors(**extra):
            path = self.root / "e.edit.json"
            path.write_text(json.dumps({"canvas": {"width": 270, "height": 480, "fps": 25}, "sources": {}, "shots": [
                {"name": "s", "frames": 30, "background": {"color": "#223344"}, "layers": [dict({"type": "type3d", "text": "HI", "fit": .5, "at": [.5, .4]}, **extra)]}]}))
            return spec.check(spec.load(str(path)))[0]
        self.assertEqual(errors(yaw={"from": -30, "to": 30}, material="gold"), [])
        for bad in ({"material": "wood"}, {"yaw": 120}, {"depth": 9}, {"text": "a\nb"}):
            self.assertTrue(errors(**bad), bad)

    def test_spin_starts_and_ends_clean_and_never_shows_black(self):
        a = np.asarray(picture(180, 320, 3), np.float32) / 255 * .6 + .3
        b = np.asarray(picture(180, 320, 5), np.float32) / 255 * .6 + .3
        T = {"type": "spin"}
        self.assertLess(np.abs(transitions.apply(T, a, b, 0.) - a).mean(), .01)
        self.assertLess(np.abs(transitions.apply(T, a, b, 1.) - b).mean(), .01)
        for p in (.2, .4, .5, .6, .8):
            self.assertGreater(transitions.apply(T, a, b, p).min(), .25, p)
        self.assertIsNone(transitions.check_type(T))

    def test_caption_words_share_a_baseline(self):
        c = Ctx(5, 40, 5, 25, None, 1080, 1920, 1)
        words = ["moon", "gym", "ten", "Pay"]
        L = {"type": "caption", "font": "inter", "size": .05, "stroke": 0, "style": "plain", "chunks": [
            {"start": 0, "end": 40, "words": [{"w": w, "s": 0, "e": 5} for w in words]}]}
        im = np.asarray(layers.DRAW["caption"](L, c)[0])[..., 3] > 128
        columns = im.any(0)
        edges = np.flatnonzero(np.diff(np.r_[0, columns.astype(int), 0]))
        letters = [(a, b) for a, b in zip(edges[::2], edges[1::2])]
        # The letters m, o, n, t, e stand on the line; g, y descend below it. The most common foot is the baseline.
        feet = [np.nonzero(im[:, a:b].any(1))[0].max() for a, b in letters]
        base = max(set(feet), key=feet.count)
        standing = [f for f in feet if abs(f - base) <= 2]
        self.assertGreaterEqual(len(standing), 8, feet)
        self.assertTrue(all(f >= base - 2 for f in feet), feet)

    def test_every_style_makes_a_clean_edit(self):
        clip = self.root / "talk.mp4"
        write_raw(clip, [np.asarray(picture(270, 480))] * 200)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-f", "lavfi", "-i", "sine=200:d=8", "-c:v", "copy", *media.aac(),
                        "-shortest", str(self.root / "t2.mp4")], check=True)
        plain = {"canvas": {"width": 1080, "height": 1920, "fps": 25}, "platform": "reels", "profile": "talk", "sources": {"a": str(self.root / "t2.mp4")},
                 "shots": [{"name": "s%d" % k, "source": "a", "in_s": k * 1.5, "frames": 37, "keep_audio": True} for k in range(5)]}
        from .. import captions
        self.assertGreaterEqual(len(styles.names()), 6)
        said = [{"w": w, "start": i * .5, "end": i * .5 + .4, "conf": .9} for i, w in enumerate("we made a small thing and it grew into a brand today".split())]
        for name in styles.names():
            doc = styles.apply(plain, name, "Why I started")
            self.assertEqual([(s["in_s"], s["frames"]) for s in doc["shots"]], [(s["in_s"], s["frames"]) for s in plain["shots"]])
            path = self.root / (name + ".edit.json")
            path.write_text(json.dumps(doc))
            with patch.object(captions, "words_for", lambda *a, **k: said):
                E = spec.load(str(path))
                bad, warns, _ = spec.check(E)
            self.assertEqual(bad, [], name)
            self.assertFalse([w for w in warns if "refuse" in w or "runs off" in w or "safe zone" in w], (name, warns))
            with self.assertRaises(ValueError):
                styles.apply(doc, name)            # never stacked on another look
        self.assertEqual(plain["shots"][0], {"name": "s0", "source": "a", "in_s": 0.0, "frames": 37, "keep_audio": True})

    def test_blocks_are_checked_and_made_local(self):
        data = blocks.catalog()
        self.assertGreaterEqual(len(data["blocks"]), 20)
        page = b'<html><head><script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script></head><body></body></html>'
        fake = dict(data, blocks={"one": {"title": "One", "about": "x", "page": "one.html", "size": [1920, 1080], "duration_s": 2, "variables": {},
                                          "files": {"one.html": hashlib.sha256(page).hexdigest()}}})
        with patch.object(blocks, "catalog", lambda: fake):
            got = blocks.add("one", self.root / "one", fetch=lambda url: page)
            text = Path(got["page"]).read_text()
            self.assertIn('src="gsap.min.js"', text)
            self.assertNotIn("https://", text)
            with self.assertRaises(ValueError):
                blocks.add("one", self.root / "two", fetch=lambda url: page + b" ")
            self.assertFalse((self.root / "two").exists())
        self.assertTrue(blocks.listing("lower third") and not blocks.listing("no such thing"))

    def test_hand_edits_are_validated_and_reported_when_lost(self):
        page = self.root / "index.html"
        page.write_text('<html><head></head><body><h1 id="a" class="big">Old</h1><script>go()</script></body></html>')
        edits = self.root / "index.overrides.json"
        edits.write_text(json.dumps([{"at": "#a", "text": "</script>New", "style": {"color": "#fff"}}, {"at": ".gone", "hide": True}]))
        rows, _ = gfx.overrides_for(str(page))
        out = gfx.apply_overrides(page.read_text(), rows)
        self.assertLess(out.index("rows="), out.index("go()</script>"))
        self.assertEqual(out.count("</script>"), 2)
        self.assertEqual(gfx.missing_targets(page.read_text(), rows), [".gone"])
        for bad in ([{"text": "x"}], [{"at": "#a", "style": {"color": "red;} body{display:none"}}], [{"at": "#a", "style": {"background": "url(http://x)"}}],
                    [{"at": "#a", "move": [1]}], {"at": "#a"}):
            edits.write_text(json.dumps(bad))
            with self.assertRaises(SystemExit):
                gfx.overrides_for(str(page))

    @unittest.skipUnless(gfx.find_hyperframes() and gfx.find_node() and os.path.exists(os.path.join(gfx.HF_HOME, "node_modules", "gsap")), "HyperFrames not installed")
    def test_hand_edits_show_in_the_render(self):
        from .test_gfx_hyperframes import PAGE
        page = self.root / "index.html"
        page.write_text(PAGE % '<script src="gsap.min.js"></script>')
        (self.root / "index.overrides.json").write_text(json.dumps([{"at": "#b", "style": {"background": "#00ff00"}, "move": [20, 10]}]))
        got = gfx.run(str(self.root), str(self.root / "o.mov"), fps=25, frames=10)
        self.assertIn("1 hand edits", got["engine_notes"][0])
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.root / "o.mov"), "-vf", "select=eq(n\\,9)", "-frames:v", "1", "-pix_fmt", "rgba", "-f",
                              "rawvideo", "-"], capture_output=True, check=True).stdout
        x = np.frombuffer(raw, np.uint8).reshape(64, 64, 4)
        ys, xs = np.nonzero(x[..., 3] > 200)
        self.assertAlmostEqual(xs.min(), 28, delta=2)
        self.assertAlmostEqual(ys.min(), 18, delta=2)
        self.assertGreater(x[28, 38, 1], 200)
        self.assertLess(x[28, 38, 0], 60)
        self.assertFalse([n for n in os.listdir(self.root) if n.startswith("studio-edited")])

    @unittest.skipUnless(gfx.find_blender(), "Blender not installed")
    def test_blender_scene_renders_with_a_clear_ground(self):
        got = gfx.run(str(runtime.ROOT / "examples" / "gfx" / "blender-ring" / "scene.py"), str(self.root / "r.mov"), fps=25, size=(96, 96), frames=2)
        self.assertEqual((got["engine"], got["size"], got["frames"]), ("blender", [96, 96], 2))
        self.assertTrue(.4 < got["alpha"]["transparent_share"] < .95)
        self.assertTrue(math.isclose(got["fps"], 25))
        broken = self.root / "bad.py"
        broken.write_text("raise RuntimeError('no scene')\n")
        with self.assertRaises(SystemExit):
            gfx.run(str(broken), str(self.root / "b.mov"), fps=25, size=(96, 96), frames=1)


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(MotionDesignTests).run(result)
    return check('3D type, spin, caption baselines, styles, vetted blocks, hand edits and Blender overlays', result.wasSuccessful(),
                 '; '.join(t for _, t in result.failures + result.errors) or '%d tests passed, %d skipped' % (result.testsRun, len(result.skipped)))


if __name__ == '__main__':
    unittest.main()
