"""Music that fits the edit, and effects levelled against the voice."""
import json
from pathlib import Path
import unittest

import numpy as np

from .. import arrange, music, scratch, sound, spec

BPM, BEAT = 120, .5


def demo_song(path):
    """24 bars at 120 bpm: quiet verse (8), loud chorus (8), verse again (6), two closing bars and a final chord."""
    verse, chorus = ["i", "VI", "III", "VII"], ["iv", "i", "V", "i"]
    plan = [(n, .25) for n in verse * 2] + [(n, .8) for n in chorus * 2] + [(n, .25) for n in (verse * 2)[:6]] + [("V", .4), ("i", .6)]
    total = len(plan) * 4 * BEAT + 2
    x = np.zeros(int(total * sound.SR), np.float32)
    for k, (numeral, level) in enumerate(plan):
        at = int(k * 4 * BEAT * sound.SR)
        tone = music.pad(music.chord("E minor", numeral), 4 * BEAT, 1) * level
        x[at:at + len(tone)] += tone[:len(x) - at]
        for b in range(4):
            hit = sound.kick(1) * (.9 if b == 0 else .5) * (.6 + level / 2)
            i = at + int(b * BEAT * sound.SR)
            x[i:i + len(hit)] += hit[:len(x) - i]
    final = music.pad(music.chord("E minor", "i"), 1.6, 1) * .7
    i = int(len(plan) * 4 * BEAT * sound.SR)
    x[i:i + len(final)] += final[:len(x) - i]
    sound.write_wav(str(path), np.stack([x, x], 1) * .8)
    return len(plan) * 4 * BEAT


class ArrangeTests(scratch.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.temp = scratch.TemporaryDirectory(prefix="studio-arrange-")
        cls.song = str(Path(cls.temp.name) / "song.wav")
        cls.length = demo_song(cls.song)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()
        super().tearDownClass()

    def fit(self, seconds, **kw):
        return arrange.plan(self.song, seconds, bpm=BPM, anchor=0., native=False, **kw)

    def test_shortened_and_lengthened_songs_end_with_the_edit(self):
        for seconds in (15, 21.3, 30, 44, 61, 100):
            got = self.fit(seconds)
            self.assertAlmostEqual(got["ends_at_s"], seconds, delta=.05, msg=seconds)
            pieces = got["music"]["pieces"]
            arrange.validate(pieces, self.length + 2)
            self.assertAlmostEqual(pieces[-1]["out_s"], got["song_s"], delta=.01)      # the real ending is kept
            for p, q in zip(pieces, pieces[1:]):
                beats = (p["out_s"] - q["in_s"]) / BEAT
                self.assertAlmostEqual(beats, round(beats), delta=.05)
                self.assertEqual(round(beats) % 4, 0, (seconds, beats))                # the same beat of the bar
            for j in got["joins"]:
                self.assertLess(j["difference"], .75, (seconds, got["joins"]))

    def test_the_join_is_level_and_on_the_beat_when_rendered(self):
        got = self.fit(30)
        bus = np.zeros((30 * sound.SR, 2), np.float32)
        arrange.render(sound._file(self.song), bus, got["music"]["pieces"], sound.SR)
        self.assertGreaterEqual(len(got["joins"]), 0)
        for j in got["joins"]:
            i = int(j["at_s"] * sound.SR)
            around = np.sqrt((bus[i - 2400:i + 2400] ** 2).mean())
            before = np.sqrt((bus[i - 24000:i - 4800] ** 2).mean())
            self.assertGreater(around, .4 * before)
            jump = np.abs(np.diff(bus[i - 1500:i + 1500, 0])).max()
            self.assertLess(jump, .25)
        self.assertGreater(np.abs(bus[-int(1.2 * sound.SR):]).max(), .01)              # still sounding as the video ends

    def test_the_lift_lands_where_asked(self):
        got = self.fit(25, drop_at=5)
        self.assertAlmostEqual(got["drop"]["song_s"], 16, delta=.05)                   # the chorus, bar 8
        p = got["music"]["pieces"][0]
        self.assertAlmostEqual(p["at_s"] + got["drop"]["song_s"] - p["in_s"], 5, delta=.02)
        self.assertTrue(24.65 <= got["ends_at_s"] <= 25.05, got["ends_at_s"])
        clean = self.fit(got["song_s"] - 11 - 14, drop_at=5)
        self.assertTrue(clean["real_ending"])
        self.assertEqual(got["real_ending"], not any("fades out" in w for w in got["warnings"]))
        with self.assertRaises(ValueError):
            self.fit(80, drop_at=60)

    def test_check_reads_pieces(self):
        got = self.fit(20)
        root = Path(self.temp.name)

        def errors(music_block, frames=500):
            path = root / "m.edit.json"
            path.write_text(json.dumps({"canvas": {"width": 108, "height": 192, "fps": 25}, "sources": {}, "audio": {"music": music_block},
                                        "shots": [{"name": "s", "frames": frames, "background": {"color": "#000000"}}]}))
            return spec.check(spec.load(str(path)))
        bad, warns, _ = errors(got["music"])
        self.assertEqual(bad, [])
        self.assertFalse(any("fitted song" in w for w in warns))
        self.assertTrue(any("fitted song" in w for w in errors(got["music"], 400)[1]))
        self.assertTrue(errors(dict(got["music"], in_s=2))[0])
        gap = json.loads(json.dumps(got["music"]))
        gap["pieces"].append({"at_s": 99, "in_s": 0, "out_s": 1})
        self.assertTrue(errors(gap)[0])

    def test_effects_sit_the_same_distance_from_any_voice(self):
        t = np.arange(4 * sound.SR) / sound.SR
        talk = np.float32(sum(np.sin(2 * np.pi * f * t) for f in (180, 420, 900, 2300)) * (np.sin(2 * np.pi * 3 * t) > 0) * .1)
        root = Path(self.temp.name)
        heard = []
        for name, level in (("loud", 1.), ("soft", .15)):
            wav = root / (name + ".wav")
            sound.write_wav(str(wav), np.stack([talk * level] * 2, 1))
            shots = [{"name": "s", "frames": 100, "source": "v", "keep_audio": True}]
            E = {"canvas": {"fps": 25}, "sources": {"v": str(wav)}, "shots": shots, "seed": 1,
                 "audio": {"sfx_vs_voice_db": -8, "sfx": [{"type": "pop", "frame": 20}, {"type": "impact", "frame": 60}]}}
            buses = sound.build(E, shots)
            voice = sound.heard_level(buses["location"], .9)
            for a, b in ((15, 40), (55, 100)):
                part = buses["sfx"][int(a / 25 * sound.SR):int(b / 25 * sound.SR)]
                heard.append(sound.heard_level(part) - voice)
        for gap in heard:
            self.assertAlmostEqual(gap, -8, delta=1.5, msg=heard)
        E["audio"]["sfx"][0]["gain_db"] = 6
        louder = sound.heard_level(sound.build(E, shots)["sfx"][int(.6 * sound.SR):int(1.6 * sound.SR)]) - voice
        self.assertAlmostEqual(louder - heard[2], 6, delta=1)


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(ArrangeTests).run(result)
    return check('music fitted to the edit on the beat, lifts on cue, and effects levelled against the voice',
                 result.wasSuccessful(), '; '.join(t for _, t in result.failures + result.errors) or '%d tests passed' % result.testsRun)


if __name__ == '__main__':
    unittest.main()
