"""Steadied mattes, the cutout add-on's contract, and which slow motion needs in-between frames."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from lib import cutout, footage, matte, media, spec_common


class Steady(unittest.TestCase):
    def run_steady(self, frames, mattes):
        with tempfile.TemporaryDirectory() as tmp:
            names = []
            for i, (f, m) in enumerate(zip(frames, mattes)):
                names.append(os.path.join(tmp, "%05d.jpg" % i))
                Image.fromarray(f).save(names[-1], quality=95)
                Image.fromarray(m).save(os.path.join(tmp, "%05d.png" % i))
            matte.steady(names, tmp)
            return [np.asarray(Image.open(os.path.join(tmp, "%05d.png" % i))) for i in range(len(names))]

    def scene(self, x):
        frame = np.full((120, 160, 3), 60, np.uint8)
        mask = np.zeros((120, 160), np.uint8)
        frame[30:110, x:x + 40] = 200
        mask[30:110, x:x + 40] = 255
        return frame, mask

    def test_a_patch_that_flashes_on_for_one_frame_goes(self):
        rows = [self.scene(60) for _ in range(7)]
        mattes = [m.copy() for _, m in rows]
        mattes[3][90:, :30] = 200
        mattes[4][40:60, 70:80] = 0
        for out, (_, want) in zip(self.run_steady([f for f, _ in rows], mattes), rows):
            np.testing.assert_array_equal(out, want)

    def test_a_moving_subject_keeps_its_own_matte(self):
        rows = [self.scene(5 + 18 * i) for i in range(6)]
        for out, (_, want) in zip(self.run_steady([f for f, _ in rows], [m for _, m in rows]), rows):
            self.assertLess((np.abs(out.astype(int) - want) > 40).mean(), .002)


class AddOn(unittest.TestCase):
    def test_not_set_up_is_said_and_nothing_downloads(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cutout, "HOME", Path(tmp)), patch.dict(os.environ, {"STUDIO_CUTOUT": "modnet"}), \
                patch.object(subprocess, "run", side_effect=AssertionError("ran something")):
            errors = []
            spec_common._check_subject({"source": "a", "cutout": True}, "shot", errors.append)
            self.assertIn("matte --setup", errors[0])
            with self.assertRaisesRegex(ValueError, "matte --setup"):
                media.seg_exe()

    def test_tool_takes_the_same_arguments_as_the_apple_one(self):
        with tempfile.TemporaryDirectory(prefix="a folder ") as tmp, patch.object(cutout, "HOME", Path(tmp)), patch.object(cutout, "ready", return_value=True):
            home = Path(tmp)
            (home / "venv" / "bin").mkdir(parents=True)
            (home / "venv" / "bin" / "python").write_text('#!/bin/sh\necho "$@"\n')
            (home / "venv" / "bin" / "python").chmod(0o755)
            tool = cutout.tool()
            said = subprocess.run([tool, "out", "a b.jpg"], capture_output=True, text=True).stdout
            self.assertIn("cutout_worker.py %s/modnet.onnx out a b.jpg" % tmp, said)
            before = os.stat(tool).st_mtime_ns
            self.assertEqual(cutout.tool(), tool)
            self.assertEqual(os.stat(tool).st_mtime_ns, before)      # an unchanged tool keeps the matte cache


class SlowMotion(unittest.TestCase):
    def test_only_missing_frames_count(self):
        def rate(fps):
            return patch.object(media, "probe", return_value={"video": {"fps": fps}})
        with rate(24):
            self.assertTrue(footage.repeats("a.mp4", .5, 25))
            self.assertFalse(footage.repeats("a.mp4", 1, 25))
            self.assertFalse(footage.repeats("a.jpg", .5, 25))
        with rate(60):
            self.assertFalse(footage.repeats("a.mp4", .5, 25))
            self.assertTrue(footage.repeats("a.mp4", .25, 25))


if __name__ == "__main__":
    unittest.main()
