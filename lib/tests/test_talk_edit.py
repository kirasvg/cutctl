"""Editing speech by its words, on tone bursts with a known script: every cut has a known right answer."""
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import numpy as np

from .. import fsutil, media, scratch, spec, talk_edit, transcribe


def recording(path, script, gap=.09, pause=.5):
    """A silent-between-words clip: each word is a tone burst. Returns the words as whisper would time them
    (each word's end touching the next word's start). '|' in the script is a pause of `pause` seconds, '||' of 1.5 s."""
    t, bursts, words = .3, [], []
    for token in script.split():
        if set(token) == {"|"}:
            t += pause if token == "|" else 1.5
            continue
        length = .12 + .03 * len(token)
        bursts.append((t, t + length))
        words.append(token)
        t += length + gap
    total = t + .4
    x = np.zeros(int(total * 48000), np.float32)
    for k, (a, b) in enumerate(bursts):
        i, j = int(a * 48000), int(b * 48000)
        x[i:j] = .3 * np.sin(np.arange(j - i) * 2 * np.pi * (200 + 37 * (k % 9)) / 48000)
    wav = Path(path).with_suffix(".wav")
    _wav(wav, x)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=96x160:rate=25:duration=%.3f" % total, "-i", str(wav),
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest", str(path)],
                   check=True, timeout=60)
    starts = [b[0] for b in bursts]
    ends = starts[1:] + [bursts[-1][1]]
    Path(str(path) + ".json").write_text(json.dumps({
        "time_base": "decoded_audio_local", "language": "en", "source": {"sha256": fsutil.sha256_file(path), "audio_start_s": None},
        "segments": [{"start_s": round(a, 2), "end_s": round(b, 2), "text": w, "confidence": .95} for a, b, w in zip(starts, ends, words)]}))
    return str(path), str(path) + ".json", bursts, words


def _wav(path, x):
    import wave
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(48000)
        f.writeframes((x * 32767).astype("<i2").tobytes())


SCRIPT = ("Hello everyone. | We tested um nine cottons before we found | We tested um nine other cottons before we found the right one. || "
          "We tested nine other cottons before we found the right one. | It was very very soft and it it did not crease. | "
          "I started I started talking to people. || Test everything twice.")


class TalkEditTests(scratch.TestCase):
    def setUp(self):
        self.temp = scratch.TemporaryDirectory(prefix="studio-talk-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_finds_fillers_stutters_restarts_and_the_best_take(self):
        clip, transcript, _, _ = recording(self.root / "a.mp4", SCRIPT)
        plan = talk_edit.propose([clip], [transcript])
        kept = [ln["text"] for ln in plan["lines"] if ln["keep"]]
        self.assertEqual(kept, ["Hello everyone.", "We tested nine other cottons before we found the right one.",
                                "It was very very soft and it it did not crease.", "I started I started talking to people.", "Test everything twice."])
        self.assertTrue(plan["lines"][1]["why"].startswith("abandoned"))
        self.assertEqual(len(plan["take_groups"]), 1)
        kinds = {(c["kind"], c["text"], c["cut"]) for c in plan["cuts"]}
        self.assertTrue({("filler", "um", True), ("repeat", "very", False), ("stutter", "it", True), ("stutter", "I started", True)} <= kinds)

    def test_hindi_doubling_is_kept_and_restarts_without_pause_split(self):
        words = [{"text": t, "start": i * .4, "end": i * .4 + .3, "conf": .9} for i, t in enumerate("धीरे धीरे मैं मैं आगे बढ़ी।".split())]
        cuts = talk_edit._inner_cuts(words, 0, 5)
        self.assertEqual([(c["text"], c["cut"]) for c in cuts], [("धीरे", False), ("मैं", True)])
        text = "we tested nine cottons before we found we tested nine other cottons before we found the right one".split()
        words = [{"text": t} for t in text]
        self.assertEqual(talk_edit._restarts(words, 0, len(words) - 1), [[0, 6], [7, 17]])
        words = [{"text": t} for t in "we like red and we like blue and green".split()]     # a list, not a restart
        self.assertEqual(len(talk_edit._restarts(words, 0, len(words) - 1)), 1)

    def test_build_cuts_between_words_and_retimes_them(self):
        clip, transcript, bursts, words = recording(self.root / "a.mp4", SCRIPT)
        talk_edit.save_plan([clip], [transcript], str(self.root / "p.json"))
        got = talk_edit.build(str(self.root / "p.json"), str(self.root / "out"))
        E = spec.load(got["edit"])
        self.assertEqual(spec.check(E)[0], [])
        used = [(s["in_s"], s["in_s"] + s["frames"] / 25) for s in E["shots"]]
        text = []
        for (a, b), w in zip(bursts, words):
            whole = any(lo <= a + .012 and hi >= b - .012 for lo, hi in used)
            touched = any(lo < b - .02 and hi > a + .02 for lo, hi in used)
            self.assertEqual(whole, touched, (w, a, b, used))       # never part of a word
            if whole:
                text.append(w)
        self.assertEqual(" ".join(text), "Hello everyone. We tested nine other cottons before we found the right one. It was very very soft and it "
                                         "did not crease. I started talking to people. Test everything twice.")
        segments = json.loads(Path(got["words"]).read_text())["segments"]
        self.assertEqual([s["text"] for s in segments], text)
        self.assertTrue(all(p["start_s"] <= q["start_s"] for p, q in zip(segments, segments[1:])))
        # Each re-timed word plays where its tone is in the finished edit.
        x = np.concatenate([media.audio(clip, 16000)[int(a * 16000):int(b * 16000)] for a, b in used])
        for s in segments:
            i = int((s["start_s"] + .06) * 16000)
            self.assertGreater(float(np.abs(x[i:i + 480]).max()), .1, s)
        self.assertIn("very", Path(got["review"]).read_text())

    def test_choices_reorder_restore_and_refuse(self):
        clip, transcript, _, _ = recording(self.root / "a.mp4", SCRIPT)
        plan = talk_edit.save_plan([clip], [transcript], str(self.root / "p.json"))
        build = lambda choices, name: (Path(self.root / (name + ".c")).write_text(json.dumps(choices)),
                                       talk_edit.build(str(self.root / "p.json"), str(self.root / name), str(self.root / (name + ".c"))))[1]
        got = build({"lines": ["l7", "l1"]}, "re")
        self.assertEqual([s["name"][:2] for s in json.loads(Path(got["edit"]).read_text())["shots"]], ["l7", "l1"])
        very = next(c["id"] for c in plan["cuts"] if c["text"] == "very")
        texts = [s["text"] for s in json.loads(Path(build({"cut": [very]}, "very")["words"]).read_text())["segments"]]
        self.assertEqual(texts.count("very"), 1)
        for bad in ({"lines": ["l99"]}, {"lines": ["l1"], "drop": ["l2"]}, {"drop": [ln["id"] for ln in plan["lines"]]}, {"hide": []}):
            with self.assertRaises(ValueError):
                build(bad, "bad%d" % len(json.dumps(bad)))
        doc = json.loads((self.root / "p.json").read_text())
        doc["lines"][0]["text"] = "Changed"
        (self.root / "p.json").write_text(json.dumps(doc))
        with self.assertRaises(ValueError):
            talk_edit.build(str(self.root / "p.json"), str(self.root / "stale"))

    def test_two_files_match_levels_and_catch_a_restart_across_them(self):
        a = recording(self.root / "a.mp4", "This is the plan. | So I am still learning")
        b = recording(self.root / "b.mp4", "I am still learning and building things. | See you soon.")
        plan = talk_edit.propose([a[0], b[0]], [a[1], b[1]])
        self.assertFalse(plan["lines"][1]["keep"])
        self.assertEqual([ln["keep"] for ln in plan["lines"]], [True, False, True, True])

    def test_long_pauses_shrink_to_a_breath(self):
        clip, transcript, _, _ = recording(self.root / "a.mp4", "One two three || four five six.")
        talk_edit.save_plan([clip], [transcript], str(self.root / "p.json"))
        plan = json.loads((self.root / "p.json").read_text())
        self.assertEqual(len(plan["lines"]), 2)         # no punctuation: a 1.5 s silence ends the line
        got = talk_edit.build(str(self.root / "p.json"), str(self.root / "o"))
        shots = json.loads(Path(got["edit"]).read_text())["shots"]
        lost = shots[1]["in_s"] - (shots[0]["in_s"] + shots[0]["frames"] / 25)
        self.assertAlmostEqual(lost, 1.59 - .35, delta=.1)

    def test_verbatim_splits_at_pauses_and_offsets_every_word(self):
        clip, _, bursts, _ = recording(self.root / "a.mp4", "one two three || four five six || seven eight nine")
        calls = []

        def fake(cmd, **kw):
            outs = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-of"]
            calls.append((cmd, len(outs)))
            for o in outs:
                Path(o + ".json").write_text(json.dumps({"result": {"language": "en"}, "transcription": [
                    {"text": " word", "offsets": {"from": 200, "to": 500}, "tokens": [{"text": "word", "p": .9}]}]}))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        real = subprocess.run
        with patch.object(transcribe, "available", lambda: None), patch.object(transcribe, "model_path", lambda: "ggml-small.bin"), \
                patch.object(transcribe.subprocess, "run", lambda cmd, **kw: fake(cmd, **kw) if cmd[0] == "whisper-cli" else real(cmd, **kw)):
            got = transcribe.run(clip, "en", verbatim=True, asr="whisper", names=["Clock In"])
        self.assertEqual(calls[0][1], 3)
        self.assertIn("Clock In", calls[0][0][calls[0][0].index("--prompt") + 1])
        self.assertTrue(got["verbatim"])
        for s, first in zip(got["segments"], (0, 3, 6)):
            self.assertAlmostEqual(s["start_s"], bursts[first][0], delta=.08)


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(TalkEditTests).run(result)
    return check('talk-edit: fillers, stutters, restarts, takes, cuts between words, choices and verbatim transcripts',
                 result.wasSuccessful(), '; '.join(t for _, t in result.failures + result.errors) or '%d tests passed' % result.testsRun)


if __name__ == '__main__':
    unittest.main()
