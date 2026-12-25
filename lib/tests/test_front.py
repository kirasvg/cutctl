"""The front door: short help, finding a command, mistyped commands, and what a confined agent may run."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest

from lib import cli, cutout, soundfind, workspace


def said(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli._front(argv)
    return code, out.getvalue(), err.getvalue()


class Front(unittest.TestCase):
    def test_help_is_short_and_finds_things(self):
        code, out, _ = said(["--help"])
        self.assertEqual(code, 0)
        self.assertLess(len(out.splitlines()), 40)
        self.assertIn("render", out)
        self.assertIn("fit-music", said(["help", "shorten"])[1])
        self.assertGreater(len(said(["help", "all"])[1]), len(out))
        self.assertEqual(said(["help", "zzqqx"])[0], 1)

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
