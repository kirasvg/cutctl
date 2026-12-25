"""The front door: short help, finding a command, mistyped commands, and what a confined agent may run."""
import contextlib
import io
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import numpy as np

from lib import cli, cutout, media, runtime, soundfind, workspace


def said(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli._front(argv)
    return code, out.getvalue(), err.getvalue()


class Front(unittest.TestCase):
    def test_version(self):
        for ask in ("--version", "-V", "version"):
            self.assertEqual(said([ask]), (0, "cutctl %s\n" % runtime.VERSION, ""))

    def test_help_is_short_and_finds_things(self):
        code, out, _ = said(["--help"])
        self.assertEqual(code, 0)
        self.assertLess(len(out.splitlines()), 40)
        self.assertIn("render", out)
        self.assertIn("fit-music", said(["help", "shorten"])[1])
        self.assertGreater(len(said(["help", "all"])[1]), len(out))
        self.assertEqual(said(["help", "zzqqx"])[0], 1)

    def test_sound_encoding_never_hangs_and_goes_through_one_place(self):
        old = {"aac": media._aac_can_average}
        try:
            media._aac_can_average = lambda f: False
            self.assertEqual(media.aac(), ["-c:a", "aac"])
            media._aac_can_average = lambda f: True
            self.assertEqual(media.aac(), ["-c:a", "aac", "-aac_rc", "abr"])
        finally:
            media._aac_can_average = old["aac"]
        lib = Path(media.__file__).parent
        named = [p.name for p in lib.rglob("*.py") if p.name not in ("media.py", "test_front.py")
                 and re.search(r"-c:a.{1,6}aac\b", p.read_text(encoding="utf-8"))]
        self.assertEqual(named, [], "use media.aac(): naming the encoder directly can hang on FFmpeg 9.1")
        with tempfile.TemporaryDirectory() as home:         # tones between silences: this one hung for good
            t = np.arange(int(24.15 * 48000)) / 48000
            x = np.zeros(len(t))
            r = np.random.RandomState(2)
            for _ in range(20):
                a = r.randint(0, len(x) - 4800)
                b = min(len(x), a + r.randint(4800, 60000))
                x[a:b] = r.uniform(.05, .6) * np.sin(np.arange(b - a) * 2 * np.pi * r.uniform(60, 4000) / 48000)
            out = Path(home) / "a.m4a"
            for rate in ("64k", "128k", "192k", "256k"):
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", "48000", "-ac", "1", "-i", "-", *media.aac(), "-b:a", rate, str(out)],
                               input=(x * 32767).astype("<i2").tobytes(), check=True, timeout=30)

    def test_a_mistyped_command_is_answered(self):
        code, _, err = said(["rendr"])
        self.assertEqual(code, 2)
        self.assertIn("render", err)
        self.assertIsNone(said(["render", "x.json"])[0])


class Confined(unittest.TestCase):
    def test_the_sound_add_on_writes_only_inside_the_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "project"
            root.mkdir()
            policy = workspace.Policy(str(root))
            argv = lambda out: [str(soundfind.python()), "-I", "-m", "earshot", "make", "a door", "-o", str(out), "--json"]
            self.assertTrue(policy.child(argv(root / "door.wav")))
            with self.assertRaises(workspace.Denied):
                policy.child(argv(root.parent / "door.wav"))
            with self.assertRaises(workspace.Denied):
                policy.path(cutout.HOME / "seg", write=True)


if __name__ == "__main__":
    unittest.main()
