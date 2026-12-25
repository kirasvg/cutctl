"""Fetching a reference by link, against a stand-in for yt-dlp: no network."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from .. import reference, scratch

STAND_IN = """#!/bin/sh
echo "$@" >> "$(dirname "$0")/calls"
for a in "$@"; do last="$a"; if [ "$prev" = "-o" ]; then out="$a"; fi; prev="$a"; done
case "$last" in *private*) echo "ERROR: This video is private" >&2; exit 1;; esac
base="${out%.*}"
printf film > "$base.mp4"
printf '{"title":"A reel","uploader":"Someone","formats":[{"url":"https://signed"}],"duration":12}' > "$base.info.json"
"""


class ReferenceTests(scratch.TestCase):
    def test_link_is_fetched_once_with_its_origin_and_refusals_are_clear(self):
        with scratch.TemporaryDirectory(prefix="studio-reference-") as temp:
            root = Path(temp)
            exe = root / "yt-dlp"
            exe.write_text(STAND_IN)
            exe.chmod(0o755)
            with patch.dict(os.environ, STUDIO_YTDLP=str(exe)):
                got = reference.fetch("https://example.com/reel/1", root / "refs")
                self.assertEqual(Path(got).read_text(), "film")
                self.assertEqual(reference.fetch("https://example.com/reel/1", root / "refs"), got)
                self.assertEqual(len((root / "calls").read_text().splitlines()), 1)
                call = (root / "calls").read_text()
                self.assertIn("--ignore-config", call)
                self.assertIn("--no-cookies", call)
                origin = json.loads(next((root / "refs").glob("*.origin.json")).read_text())
                self.assertEqual((origin["title"], origin["link"]), ("A reel", "https://example.com/reel/1"))
                self.assertFalse(any("signed" in p.read_text() for p in (root / "refs").glob("*.json")))
                with self.assertRaisesRegex(ValueError, "private"):
                    reference.fetch("https://example.com/private/2", root / "refs")
                for bad in ("https://user:pass@example.com/x", "http://"):
                    with self.assertRaises(ValueError):
                        reference.fetch(bad, root / "refs")
            with patch.dict(os.environ, {"STUDIO_YTDLP": ""}), patch.object(reference.shutil, "which", lambda n: None):
                with self.assertRaisesRegex(ValueError, "brew install yt-dlp"):
                    reference.fetch("https://example.com/reel/3", root / "refs")
            self.assertTrue(reference.is_link("HTTPS://x.y/z") and not reference.is_link("clip.mp4"))


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(ReferenceTests).run(result)
    return check('teardown references by link: fetched once, origin kept, no cookies, clear refusals', result.wasSuccessful(),
                 '; '.join(t for _, t in result.failures + result.errors) or '%d tests passed' % result.testsRun)


if __name__ == '__main__':
    unittest.main()
