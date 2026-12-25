"""Green screen, hue curves, shape-limited effects, shared adjustments, clean-up, dialogue, search and Lottie."""
import json
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import unittest

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from lib import adjust, conform, dialogue, find, follow, fx, huecurves, keyer, lottie, render, spec
from lib.ease import Ctx

SR = 48000


def picture(w=360, h=640):
    """A skin-toned head with fine hair on an unevenly lit green screen, and the exact cut-out it should give."""
    im = Image.new("L", (w, h))
    d = ImageDraw.Draw(im)
    d.ellipse((100, 130, 260, 330), fill=255)
    d.rectangle((80, 310, 280, h), fill=255)
    for k in range(20):
        d.line((180, 140, 100 + k * 8, 100 + k % 5 * 4), fill=255)
    a = np.asarray(im.filter(ImageFilter.GaussianBlur(1)), np.float32) / 255
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    light = 1 - .4 * ((x / w - .3) ** 2 + (y / h - .4) ** 2)
    person = np.zeros((h, w, 3), np.float32)
    person[:] = .8, .58, .47
    person[320:480], person[480:] = (.9, .9, .92), (.12, .12, .14)
    screen = np.array([.12, .72, .2], np.float32) * light[..., None]
    noise = np.random.RandomState(0).normal(0, .01, (h, w, 3))
    return np.clip(person * a[..., None] + screen * (1 - a[..., None]) + noise, 0, 1).astype(np.float32), person, a


def voice(seconds, db, seed, vary=0., base=130):
    r, n = np.random.RandomState(seed), int(seconds * SR)
    t = np.arange(n) / SR
    phase = 2 * np.pi * np.cumsum(base + 10 * np.sin(2 * np.pi * .7 * t + seed)) / SR
    s, env, at = sum(np.sin(h * phase) / h for h in range(1, 25)), np.zeros(n), .2
    while at < seconds - .6:
        length = r.uniform(.2, .5)
        i, j = int(at * SR), int((at + length) * SR)
        env[i:j] = np.hanning(j - i) ** .5 * 10 ** (r.uniform(-vary, vary) / 20)
        at += length + r.uniform(.05, .35)
    s = s * env
    s = s / np.sqrt((s ** 2).mean()) * 10 ** (db / 20) + r.normal(0, 1e-3, n)
    return np.stack([s, s], 1).astype(np.float32)


class Keyer(unittest.TestCase):
    def test_cutout_matches_the_truth(self):
        x, person, a = picture()
        got, solid = keyer.pull(x, keyer.normal(True), {})
        self.assertLess(np.abs(solid - a).mean(), .01)
        self.assertEqual(solid[a == 0].max(), 0)
        self.assertLess((solid[a == 1] < .98).mean(), .001)
        over = got * solid[..., None] + .5 * (1 - solid[..., None])
        want = person * a[..., None] + .5 * (1 - a[..., None])
        edge = (a > .1) & (a < .9)
        green = (over - want)[edge]
        self.assertLess(abs(green[:, 1].mean() - green[:, [0, 2]].mean()), .06)

    def test_blue_and_missing_screens(self):
        x, _, a = picture()
        _, solid = keyer.pull(x[..., [0, 2, 1]], keyer.normal(True), {})
        self.assertLess(np.abs(solid - a).mean(), .01)
        with self.assertRaises(keyer.NoScreen):
            keyer.pull(np.full((90, 90, 3), .5, np.float32), keyer.normal(True), {})
        self.assertIn("screen", keyer.problem({"screen": "red"}))


class Colour(unittest.TestCase):
    def test_only_the_chosen_hue_moves_and_greys_never_do(self):
        c = np.array([[[.2, .7, .2], [.7, .2, .2], [.5, .5, .5]]], np.float32)
        out = huecurves.apply(c, {"hue_vs_sat": [["green", 0]], "hue_vs_lum": [["green", .1]]})
        self.assertLess(np.ptp(out[0, 0]), .01)
        np.testing.assert_allclose(out[0, 1:], c[0, 1:], atol=1e-3)
        turned = huecurves.apply(c, {"hue_vs_hue": [["red", 60]]})[0, 1]
        self.assertGreater(turned[1], turned[2] + .2)            # red turned towards yellow
        self.assertAlmostEqual(float(turned @ huecurves.LUMA), float(c[0, 1] @ huecurves.LUMA), delta=.02)

    def test_problems_say_what_to_write(self):
        self.assertIn("orange", huecurves.problem({"hue_vs_sat": [["grass", 1]]}))
        self.assertIn("at least one", huecurves.problem({"type": "hue_curves"}))

    def test_effect_stays_inside_its_shape_and_follows_rows(self):
        x = np.full((100, 100, 3), .5, np.float32)
        rows = [[0, 0, 0, .2, 1], [10, .8, 0, .2, 1]]
        e = [{"type": "invert", "within": {"shape": "rect", "rows": rows}}, ]
        x[:] = .2
        for i, where in ((0, slice(0, 20)), (5, slice(40, 60)), (10, slice(80, 100))):
            out = fx.apply(e, x.copy(), Ctx(i, 11, i, 25, None, 100, 100, 1), {})
            changed = np.abs(out[50, :, 0] - .2) > .1
            self.assertTrue(changed[where].all())
            self.assertEqual(changed.sum(), 20)


class Shared(unittest.TestCase):
    def edit(self, rows):
        return {"canvas": {"width": 108, "height": 192, "fps": 25}, "adjust": rows,
                "shots": [{"name": n, "frames": 5, "background": {"color": "#404040"}} for n in "abc"]}

    def test_one_entry_reaches_the_named_shots(self):
        grain = {"type": "invert"}
        for row, want in (({"shots": "all", "except": ["b"], "fx": [grain]}, "ac"),
                          ({"from": "b", "fx": [grain]}, "bc"), ({"shots": ["a"], "post": [grain]}, "a"),
                          ({"shots": "all", "off": True, "fx": [grain]}, "")):
            E = spec.load("/tmp/x.json", self.edit([row]))
            self.assertEqual("".join(s["name"] for s in E["shots"] if s.get("fx") or s.get("post")), want)
            self.assertFalse([e for e in spec.check(E)[0]])

    def test_wrong_names_are_explained(self):
        errors = spec.check(spec.load("/tmp/x.json", self.edit([{"shots": ["z"], "fx": [{"type": "invert"}]}])))[0]
        self.assertTrue(any("the shots are a, b, c" in e for e in errors), errors)


class Speech(unittest.TestCase):
    def test_hum_goes_and_voices_are_not_mistaken_for_it(self):
        for k, base in enumerate((100, 120, 150, 180, 240)):
            self.assertIsNone(dialogue.find_hum(voice(5, -20, k, base=base)))
        t = np.arange(5 * SR) / SR
        clean = voice(5, -20, 2)
        for hz in (50, 60):
            hum = sum(.01 / h * np.sin(2 * np.pi * hz * h * t + h) for h in (1, 2, 3, 5))[:, None].astype(np.float32)
            found = dialogue.find_hum(clean + hum)
            self.assertEqual(found["hz"], hz)
            left = dialogue.remove_hum(clean + hum, **found) - dialogue.remove_hum(clean, **found)
            quiet = slice(SR // 4, -SR // 4)
            self.assertLess(10 * np.log10((left[quiet] ** 2).mean() / (hum[quiet] ** 2).mean()), -25)

    def test_clips_meet_and_room_tone_is_left_alone(self):
        room = np.random.RandomState(3).normal(0, .003, (2 * SR, 2)).astype(np.float32)
        pieces = [{"name": "near", "audio": voice(5, -15, 1, 6)}, {"name": "far", "audio": voice(5, -31, 2)},
                  {"name": "room", "audio": room.copy()}]
        report = dialogue.treat(pieces, True)
        levels = [dialogue.measure(p["audio"])["voice"] for p in pieces[:2]]
        self.assertLess(abs(levels[0] - levels[1]), 1.5)
        np.testing.assert_array_equal(pieces[2]["audio"], room)
        self.assertIn("left alone", report[2]["voice"])


class Repairs(unittest.TestCase):
    def test_filters_reduce_noise_and_flicker(self):
        with tempfile.TemporaryDirectory() as tmp:
            def make(name, vf):
                p = os.path.join(tmp, name)
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=0.6", "-vf", vf + ",format=yuv420p",
                                "-c:v", "libx264", "-qp", "0", p], check=True)
                return p

            def read(p, vf):
                raw = subprocess.run(["ffmpeg", "-v", "error", "-i", p, "-vf", vf or "null", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                                     capture_output=True).stdout
                return np.frombuffer(raw, np.uint8).reshape(-1, 180, 320).astype(float)
            clean = read(make("a.mp4", "null"), None)
            noisy = make("b.mp4", "noise=alls=18:allf=t")
            fixed = read(noisy, ",".join(conform.finish({"denoise": .6})))
            self.assertLess(((fixed - clean) ** 2).mean(), .6 * ((read(noisy, None) - clean) ** 2).mean())
            lamp = make("c.mp4", "eq=brightness='0.06*sin(n*2.4)':eval=frame")
            step = lambda x: np.abs(np.diff(x.mean((1, 2)))).mean()
            self.assertLess(step(read(lamp, ",".join(conform.finish({"deflicker": True})))), .3 * step(read(lamp, None)))

    def test_lens_leaves_no_empty_corner(self):
        for k in (.3, -.3):
            raw = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white:s=640x360:d=0.1", "-vf",
                                  ",".join(conform.filters("/none.mp4", {"lens": k})), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                                 capture_output=True).stdout
            self.assertGreater(min(raw), 250)


class Together(unittest.TestCase):
    def test_a_keyed_shot_renders_over_its_background_with_words_behind(self):
        with tempfile.TemporaryDirectory() as tmp:
            x, _, a = picture()
            Image.fromarray(fx.to_u8(x)).save(os.path.join(tmp, "p.png"))
            subprocess.run(["ffmpeg", "-v", "error", "-loop", "1", "-i", os.path.join(tmp, "p.png"), "-t", "0.4", "-r", "25", "-c:v", "libx264",
                            "-crf", "12", "-pix_fmt", "yuv420p", os.path.join(tmp, "g.mp4")], check=True)
            edit = {"canvas": {"width": 360, "height": 640, "fps": 25}, "sources": {"g": "g.mp4"}, "shots": [
                {"name": "k", "frames": 5, "source": "g", "chroma_key": True, "background": {"color": "#3050a0"},
                 "layers": [{"type": "rect", "at": [.5, .3], "size": [1, .1], "color": "#ffffff", "behind_subject": True},
                            {"type": "text", "text": "hello there", "font": "anton", "size": .05, "at": [.5, .9]}]}]}
            path = os.path.join(tmp, "e.json")
            Path(path).write_text(json.dumps(edit))
            E = spec.load(path)
            self.assertEqual(spec.check(E)[0], [])
            made = render.run(E, os.path.join(tmp, "s"), stills=[0, 2])
            out = np.asarray(Image.open(made["stills"][1]).convert("RGB")).astype(int)
            self.assertLess(np.abs(out[20, 20] - (0x30, 0x50, 0xa0)).max(), 12)     # screen gone
            self.assertGreater(out[192, 20].min(), 235)                             # white bar beside the person
            self.assertLess(np.abs(out[230, 180] - np.array([204, 148, 120])).max(), 25)   # and hidden by the face


class Following(unittest.TestCase):
    @unittest.skipUnless(shutil.which("swiftc"), "needs macOS")
    def test_a_range_that_starts_later_is_really_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            x, y = np.meshgrid(np.arange(320), np.arange(240))
            for i in range(50):
                a = np.full((240, 320, 3), 60, np.uint8)
                cx = 60 + 4 * i
                a[abs(y - 120) < 30] = (90, 90, 90)
                a[(abs(x - cx) < 24) & (abs(y - 120) < 16)] = (220, 40, 40)
                a[(x - cx) ** 2 + (y - 120) ** 2 < 80] = (250, 250, 250)
                Image.fromarray(a).save(os.path.join(tmp, "%03d.png" % i))
            path = os.path.join(tmp, "a.mp4")
            subprocess.run(["ffmpeg", "-v", "error", "-r", "25", "-i", os.path.join(tmp, "%03d.png"), "-pix_fmt", "yuv420p", path], check=True)
            got = follow.track(path, 1., box=[(160 - 24) / 320, (120 - 16) / 240, 48 / 320, 32 / 240], start=1., end=2.)
            self.assertEqual(len(got["times"]), 25)
            last = got["boxes"][-1]
            self.assertLess(abs(last[0] + last[2] / 2 - (60 + 4 * 49) / 320), .06)


class Finding(unittest.TestCase):
    def test_words_in_the_transcript_and_clear_refusals(self):
        segments = [{"start_s": 1, "end_s": 3, "text": "We launched the website yesterday"}, {"start_s": 4, "end_s": 6, "text": "hello there"}]
        self.assertEqual([r["start_s"] for r in find._said("talking about the launch of the website", segments)], [1])
        self.assertEqual(find._said("someone laughing", segments), [])
        with self.assertRaisesRegex(ValueError, "Nothing to search"):
            find.run("a dog", ["/nowhere.mp4"])

    def test_moments_are_separate_and_best_first(self):
        score = np.zeros(40)
        score[10:12], score[30] = .1, .2
        got = find._moments(score, .5, 2)
        self.assertEqual([g[0] for g in got], [30, 10])
        self.assertLessEqual(got[1][2] - got[1][1], 8)

    @unittest.skipIf(find.ready(), "search model not installed")
    def test_the_model_ranks_the_right_clip_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, src in (("bars", "smptebars=s=320x180"), ("blue", "color=c=#1030d0:s=320x180")):
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", src + ":r=10:d=1", "-pix_fmt", "yuv420p", os.path.join(tmp, name + ".mp4")], check=True)
            r = find.run("a plain solid blue background", [tmp], sheet=os.path.join(tmp, "s.jpg"))
            self.assertEqual(os.path.basename(r["seen"][0]["clip"]), "blue.mp4")
            self.assertTrue(os.path.getsize(r["sheet"]) > 1000)


class Lottie(unittest.TestCase):
    def test_files_are_recognised_and_strangers_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            good, bad = os.path.join(tmp, "a.json"), os.path.join(tmp, "b.json")
            doc = {"fr": 30, "ip": 0, "op": 60, "w": 100, "h": 100, "layers": [], "assets": []}
            Path(good).write_text(json.dumps(doc))
            Path(bad).write_text("{}")
            self.assertTrue(lottie.is_lottie(good))
            self.assertFalse(lottie.is_lottie(bad))
            Path(bad).write_text(json.dumps(dict(doc, assets=[{"u": "../", "p": "secret.png"}])))
            with self.assertRaises(SystemExit):
                lottie._load(bad)
            self.assertTrue(lottie._expressions({"p": {"k": 1, "x": "var $bm_rt;"}}))


def run(tmp, check):
    suite = unittest.defaultTestLoader.loadTestsFromModule(__import__(__name__, fromlist=["x"]))
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    return check("green screen, curves, shapes, shared looks, clean-up, dialogue, search, Lottie", result.wasSuccessful(),
                 "%d tests" % result.testsRun)
