"""Source conforming: HDR to SDR, repairs, redaction, and stabilising a camera that turns."""
import io
import json
import math
from pathlib import Path
import subprocess
import unittest

import numpy as np
from PIL import Image

from .. import conform, fx, media, motion, render, scratch, spec
from ..ease import Ctx


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, timeout=120)


def picture(w=480, h=360, seed=4):
    """A textured still with detail in every part of the frame."""
    r = np.random.RandomState(seed)
    small = r.randint(30, 225, (h // 12, w // 12, 3), dtype=np.uint8)
    return Image.fromarray(small).resize((w, h), Image.BICUBIC)


def write_raw(path, frames, fps=25, extra=()):
    h, w = frames[0].shape[:2]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (w, h),
                    "-r", str(fps), "-i", "-", *extra, "-c:v", "libx264", "-crf", "8", "-pix_fmt", "yuv420p", str(path)],
                   input=b"".join(f.tobytes() for f in frames), check=True, timeout=120)


def edit(root, source, **shot):
    doc = {"canvas": {"width": 320, "height": 240, "fps": 25}, "sources": {"a": str(source)},
           "shots": [dict({"name": "s", "source": "a", "frames": 5}, **shot)]}
    path = Path(root) / "t.edit.json"
    path.write_text(json.dumps(doc))
    return str(path)


class ConformTests(scratch.TestCase):
    def setUp(self):
        self.temp = scratch.TemporaryDirectory(prefix="studio-conform-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def hdr(self, trc, name):
        """Eight grey steps, written as BT.2020 code values with an HDR transfer tag."""
        ramp = np.repeat(np.repeat(np.linspace(0, 65535, 8).astype("<u2")[None, :], 64, 0), 32, 1)
        planes = np.stack([ramp] * 3).tobytes()
        path = self.root / name
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gbrp16le", "-s", "256x64", "-r", "25",
                        "-i", "-", "-vf", "scale=out_color_matrix=bt2020:out_range=tv,format=yuv422p10le,setparams="
                        "color_primaries=bt2020:color_trc=%s:colorspace=bt2020nc:range=tv" % trc,
                        "-c:v", "prores_ks", "-color_primaries", "bt2020", "-color_trc", trc, "-colorspace", "bt2020nc",
                        str(path)], input=planes * 6, check=True, timeout=60)
        return str(path)

    def test_hdr_is_converted_and_sdr_is_untouched(self):
        for trc, kind in (("arib-std-b67", "hlg"), ("smpte2084", "pq")):
            path = self.hdr(trc, kind + ".mov")
            self.assertEqual(conform.facts(path)["hdr"], kind)
            table = Path(conform.HERE, "vendor", "openfilm", conform.TABLES[kind])
            # Greys lie on the cube's diagonal, where tetrahedral interpolation reads only the diagonal.
            rows = np.array([[float(v) for v in ln.split()] for ln in table.read_text().splitlines() if ln[:1].isdigit()])
            diagonal = rows[np.arange(17) * (1 + 17 + 17 * 17)] * 255
            want = np.stack([np.interp(np.linspace(0, 1, 8), np.linspace(0, 1, 17), diagonal[:, k]) for k in range(3)], 1)
            for got in (next(render._decode(path, {"frames": 1}, 256, 64, 25)), next(iter(media.frames(path, 25, (256, 64)))),
                        media.grab(path, 25, [0], (256, 64))[0]):
                steps = got[32, 16::32].astype(float)
                self.assertLess(np.abs(steps - want).max(), 4, (kind, steps, want))
                self.assertTrue(np.all(np.diff(steps.mean(1)) >= 0))
                self.assertLess(np.ptp(steps, axis=1).max(), 4)      # greys stay grey
        sdr = self.root / "sdr.mp4"
        ff("-f", "lavfi", "-i", "testsrc2=size=256x64:rate=25:duration=0.4", "-pix_fmt", "yuv420p", sdr)
        self.assertEqual(conform.filters(str(sdr)), [])
        self.assertEqual(conform.notes(str(sdr)), [])

    def test_filter_paths_are_escaped(self):
        odd = self.root / "it's, a:b [1]"
        odd.mkdir()
        table = odd / "t.cube"
        table.write_bytes(Path(conform.HERE, "vendor", "openfilm", conform.TABLES["hlg"]).read_bytes())
        ff("-f", "lavfi", "-i", "color=gray:s=32x32:d=0.1", "-vf", "lut3d=file=" + conform.escape(str(table)), "-f", "null", "-")

    def test_black_bars(self):
        base = np.asarray(picture(320, 240))
        framed = np.zeros((240, 320, 3), np.uint8)
        framed[40:200] = base[40:200]
        dark = np.zeros_like(framed)
        write_raw(self.root / "bars.mp4", [dark] * 10 + [framed] * 40)     # opens on black
        box = conform.bars(str(self.root / "bars.mp4"))
        self.assertTrue(abs(box[1] - 40 / 240) < .02 and abs(box[3] - 160 / 240) < .03, box)
        write_raw(self.root / "full.mp4", [base] * 10)
        self.assertIsNone(conform.bars(str(self.root / "full.mp4")))
        frame = next(render._decode(str(self.root / "bars.mp4"), {"frames": 1, "in_s": 1, "repair": {"crop_bars": "auto"}},
                                    320, 160, 25))
        self.assertGreater(frame[:4].mean(), 25)
        self.assertGreater(frame[-4:].mean(), 25)
        self.assertTrue(any("Black bars" in n for n in conform.notes(str(self.root / "bars.mp4"))))

    def test_straighten_levels_the_picture_with_no_empty_corner(self):
        base = picture(480, 360)
        level = np.asarray(base)
        tilted = np.asarray(base.rotate(4, Image.BICUBIC))          # counter-clockwise, so 4 clockwise fixes it
        write_raw(self.root / "tilt.mp4", [tilted] * 5)
        got = next(render._decode(str(self.root / "tilt.mp4"), {"frames": 1, "repair": {"straighten": 4}}, 480, 360, 25))
        z = conform.straighten_zoom(480, 360, 4)
        cw, ch = 480 / z, 360 / z
        want = Image.fromarray(level).crop((240 - cw / 2, 180 - ch / 2, 240 + cw / 2, 180 + ch / 2)).resize((480, 360), Image.BICUBIC)
        err = np.abs(got.astype(int) - np.asarray(want).astype(int)).mean()
        wrong = next(render._decode(str(self.root / "tilt.mp4"), {"frames": 1, "repair": {"straighten": -4}}, 480, 360, 25))
        self.assertLess(err, 8)
        self.assertGreater(np.abs(wrong.astype(int) - np.asarray(want).astype(int)).mean(), 3 * err)
        self.assertGreater(min(got[0, 0].mean(), got[0, -1].mean(), got[-1, 0].mean(), got[-1, -1].mean()), 8)

    def test_deinterlace_removes_combing(self):
        path = self.root / "tv.mp4"
        ff("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=50:duration=1", "-vf", "scroll=h=0.02,interlace=scan=tff:lowpass=0",
           "-c:v", "libx264", "-flags", "+ildct+ilme", "-x264opts", "tff=1", "-pix_fmt", "yuv420p", "-crf", "10", path)
        self.assertTrue(conform.interlaced(str(path)))
        self.assertTrue(any("Interlaced" in n for n in conform.notes(str(path))))
        comb = lambda f: np.abs(f[1:-1].astype(int) * 2 - f[:-2] - f[2:]).mean()
        raw = next(render._decode(str(path), {"frames": 1, "in_s": .4}, 320, 240, 25))
        fixed = next(render._decode(str(path), {"frames": 1, "in_s": .4, "repair": {"deinterlace": True}}, 320, 240, 25))
        self.assertLess(comb(fixed), .6 * comb(raw))

    def test_check_accepts_and_refuses_repairs(self):
        clip = self.root / "c.mp4"
        write_raw(clip, [np.asarray(picture(320, 240))] * 10)

        def errors(**shot):
            found = spec.check(spec.load(edit(self.root, clip, **shot)))[0]
            return found
        self.assertEqual(errors(repair={"straighten": 2, "crop_bars": [0, .1, 1, .8], "deinterlace": False},
                                fx=[{"type": "redact", "box": [.2, .2, .3, .3]}],
                                stabilize={"smooth": 15, "rotation": True}), [])
        for bad in ({"repair": {"straighten": 40}}, {"repair": {"crop_bars": [.5, 0, .8, 1]}}, {"repair": {"flip": 1}},
                    {"fx": [{"type": "redact"}]}, {"fx": [{"type": "redact", "box": [1.2, 0, .1, .1]}]},
                    {"fx": [{"type": "redact", "box": [0, 0, 1, 1], "mode": "smear"}]},
                    {"stabilize": {"rotation": "yes"}}):
            self.assertTrue(errors(**bad), bad)

    def test_redact_hides_the_box_and_nothing_else(self):
        x = np.asarray(picture(480, 360), np.float32) / 255
        c = Ctx(5, 10, 5, 25, None, 480, 360, 1)
        for mode in fx.REDACT_MODES:
            y = fx.apply([{"type": "redact", "box": [.25, .25, .5, .5], "mode": mode, "size": .08}], x, c, {})
            inside = np.abs(y - x)[90:270, 120:360]
            self.assertGreater(inside.mean(), .05)
            y[90:270, 120:360] = x[90:270, 120:360]
            self.assertTrue(np.array_equal(x, y))
        moving = {"type": "redact", "mode": "solid", "box": {"from": [0, 0, .1, .1], "to": [.9, .9, .1, .1]}}
        y = fx.apply([moving], x, Ctx(9, 10, 9, 25, None, 480, 360, 1), {})
        self.assertEqual(float(y[-1, -1].sum()), 0)

    def test_camera_move_measures_shift_and_turn(self):
        big = picture(320, 320, seed=8)
        crop = lambda im: np.asarray(im.crop((64, 88, 256, 232)).convert("L"), np.float32) / 255
        a = crop(big)
        for deg, dx, dy in ((0, 3, -2), (1.5, 0, 0), (-1, 2, 1)):
            moved = big.rotate(-deg, Image.BICUBIC, center=(160, 160), translate=(dx, dy))
            (gx, gy, turn), confidence = motion.camera_move(a, crop(moved))
            self.assertAlmostEqual(math.degrees(turn), deg, delta=.25)
            self.assertAlmostEqual(gx, dx, delta=.6)
            self.assertAlmostEqual(gy, dy, delta=.6)
            self.assertGreater(confidence, .4)

    def test_rotation_stabiliser_beats_translation_only(self):
        big = picture(560, 480, seed=8)
        r = np.random.RandomState(2)
        frames = []
        for i in range(40):
            deg = 1.8 * math.sin(i * .9) + r.uniform(-.4, .4)
            im = big.rotate(deg, Image.BICUBIC, center=(280, 240), translate=(float(3 * math.sin(i * 1.3)), float(2 * math.cos(i * 1.1))))
            frames.append(np.asarray(im.crop((120, 120, 440, 360))))
        clip = self.root / "shaky.mp4"
        write_raw(clip, frames)

        def turning(**extra):
            E = spec.load(edit(self.root, clip, frames=40, **extra))
            out = self.root / "o.mp4"
            render.run(E, str(out), workers=1, log=io.StringIO())
            got = [motion.gray(f, 192) for f in media.frames(str(out), 25, (320, 240))]
            moves = np.array([motion.camera_move(p, q)[0] for p, q in zip(got[8:-8], got[9:-8])])
            return np.degrees(np.abs(moves[:, 2])).mean(), np.abs(moves[:, :2]).mean()
        raw, _ = turning()
        old, _ = turning(stabilize={"smooth": 15})
        new, shift = turning(stabilize={"smooth": 15, "rotation": True})
        self.assertLess(new, .35 * raw, (raw, old, new))
        self.assertLess(new, .5 * old, (raw, old, new))
        self.assertLess(shift, 1)


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(ConformTests).run(result)
    return check('source conforming: HDR to SDR, repairs, redaction and rotation stabilising', result.wasSuccessful(),
                 '; '.join(t for _, t in result.failures + result.errors) or '%d tests passed' % result.testsRun)


if __name__ == '__main__':
    unittest.main()
