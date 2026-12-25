"""Enlarging a clip with Apple's model: size, timing, sound and refusals."""
from pathlib import Path
import subprocess
import unittest

from .. import media, scratch, upscale


class UpscaleTests(scratch.TestCase):
    def clip(self, home, size="128x96", extra=()):
        path = str(Path(home) / "small.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=%s:r=25:d=0.4" % size, "-f", "lavfi", "-i", "sine=300:d=0.4",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", *media.aac(), *extra, path], check=True)
        return path

    def test_size_frames_and_sound(self):
        with scratch.TemporaryDirectory(prefix="studio-upscale-") as home:
            src, out = self.clip(home), str(Path(home) / "big.mov")
            try:
                rep = upscale.run(src, out, 384)
            except ValueError as exc:
                if any(w in str(exc) for w in ("isn't installed", "needs macOS", "can't upscale", "would not start")):
                    self.skipTest(str(exc))
                raise
            info = media.probe(out)
            self.assertEqual((info["video"]["width"], info["video"]["height"], rep["frames"]), (384, 288, 10))
            self.assertTrue(info["audio"])

    def test_refusals_write_nothing(self):
        with scratch.TemporaryDirectory(prefix="studio-upscale-no-") as home:
            src, out = self.clip(home), Path(home) / "big.mov"
            for size in (100, 128, 4000):
                with self.assertRaises(ValueError):
                    upscale.run(src, str(out), size)
            with self.assertRaises(ValueError):
                upscale.run(src, src, 256)
            self.assertFalse(out.exists())


def run(tmp, check):
    result = unittest.TextTestRunner(verbosity=0).run(unittest.defaultTestLoader.loadTestsFromTestCase(UpscaleTests))
    return check("upscale", result.wasSuccessful(), "%d checks" % result.testsRun)


if __name__ == "__main__":
    unittest.main()
