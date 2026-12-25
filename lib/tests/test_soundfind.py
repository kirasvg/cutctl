"""Finding, making and fetching sounds: licences, addresses and credits, without going online."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lib import soundfind


class Here(unittest.TestCase):
    def test_words_find_the_built_in_sound(self):
        self.assertGreaterEqual(soundfind.here("whoosh", 1)[0]["score"], .9)
        self.assertEqual(soundfind.here("zxqv blorp", 3), [])

    def test_nothing_near_says_what_to_do(self):
        with patch.object(soundfind, "ready", return_value=False), self.assertRaisesRegex(ValueError, "--setup earshot"):
            soundfind.best("zxqv blorp", "/nowhere")


class Online(unittest.TestCase):
    def test_licence_and_address_are_checked_here_too(self):
        def row(url="https://cdn.freesound.org/a.mp3", licence="cc0", ms=900):
            return {"id": "1", "title": "a", "license": licence, "url": url, "duration": ms}
        keep = soundfind.pick([row(), row(licence="by")], ("cc0", "pdm"), 30)
        self.assertEqual([r["license"] for r in keep], ["CC0-1.0"])
        for bad in (row("https://example.com/a.mp3"), row("http://cdn.freesound.org/a.mp3"), row("file:///etc/passwd"), row("https://freesound.org.example.com/a.mp3"),
                    row(licence="by-nc"), row(ms=0), row(ms=90000)):
            self.assertEqual(soundfind.pick([bad], ("cc0", "pdm", "by"), 30), [], bad)


class Credits(unittest.TestCase):
    def test_a_by_sound_owes_a_credit_and_a_cc0_one_does_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("a.flac", "b.flac"):
                (Path(tmp) / name).write_bytes(b"x")
            soundfind.note(Path(tmp) / "a.flac", {"title": "Door", "by": "Someone", "license": "CC BY 4.0", "page": "https://freesound.org/s/1", "credit": True})
            soundfind.note(Path(tmp) / "b.flac", {"title": "Rain", "by": "Other", "license": "CC0 1.0", "page": "https://freesound.org/s/2"})
            E = {"audio": {"sfx": [{"file": "a.flac", "shot": "x"}, {"file": "b.flac", "shot": "x"}, {"type": "whoosh", "shot": "x"}]}}
            rows = soundfind.credits(E, tmp)
            self.assertEqual([needed for _, needed in rows], [True, False])
            self.assertIn("Someone", rows[0][0])


if __name__ == "__main__":
    unittest.main()
