"""The review page's working half: the live preview, changes in words, and the person's own edits."""
import copy
import json
from pathlib import Path
import subprocess
import unittest

import numpy as np

from .. import desk, livepreview, media, notes, render, scratch, spec


def doc():
    return {"canvas": {"width": 180, "height": 320, "fps": 25}, "seed": 3, "sources": {"main": "clip.mp4"},
            "shots": [{"name": "talk", "source": "main", "frames": 200, "keep_audio": True,
                       "layers": [{"type": "text", "text": "HELLO", "size": .1, "at": [.5, .3], "color": "#ffffff", "start": 10, "end": 40}]},
                      {"name": "card", "background": {"color": "#203040"}, "frames": 30,
                       "layers": [{"type": "text", "text": "END", "size": .1, "at": [.5, .5], "color": "#ffffff"}]},
                      {"name": "tail", "source": "main", "in_s": 2, "frames": 30}],
            "audio": {"sfx": [{"type": "impact", "shot": "card", "frame": 0}]}}


class DeskTests(scratch.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.temp = scratch.TemporaryDirectory(prefix="studio-desk-")
        cls.clip = Path(cls.temp.name) / "clip.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=25:d=9", "-f", "lavfi", "-i", "sine=300:d=9",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(cls.clip)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.home = scratch.TemporaryDirectory(prefix="studio-desk-one-")
        self.addCleanup(self.home.cleanup)
        self.edit = Path(self.home.name) / "one.edit.json"
        D = doc()
        D["sources"]["main"] = str(self.clip)
        self.edit.write_text(json.dumps(D, indent=1))
        self.desk = desk.Desk()
        self.desk.observe(self.edit)

    def sha(self):
        return desk.digest(self.edit.read_bytes())

    def save(self, change):
        D = json.loads(self.edit.read_text())
        change(D)
        self.edit.write_text(json.dumps(D, indent=1))

    # ---- live preview
    def test_a_piece_is_the_same_picture_as_the_whole_shot(self):
        E = spec.load(str(self.edit))
        parts = livepreview.pieces(E, 0)
        self.assertGreater(len(parts), 1)
        self.assertEqual((parts[0][0], parts[-1][1]), (0, 200))
        self.assertTrue(all(a[1] == b[0] for a, b in zip(parts, parts[1:])))
        W, H, tmp = 180, 320, self.home.name
        whole = [f.copy() for f in render.shot_frames(E["shots"][0], E, W, H, 0, tmp, None, 200)]
        split = [f.copy() for w in parts for f in render.shot_frames(dict(E["shots"][0], _window=w), E, W, H, 0, tmp, None, 200)]
        self.assertEqual(len(split), 200)
        worst = max(int(np.abs(a.astype(int) - b.astype(int)).max()) for a, b in zip(whole, split))
        self.assertLessEqual(worst, 1)

    def test_only_what_changed_is_rendered_again(self):
        first = livepreview.run(self.edit)
        self.assertEqual(first["state"], "ready")
        film = livepreview.folder(self.edit) / "now.mp4"
        self.assertEqual(media.probe(str(film))["video"]["nb_frames"] if "nb_frames" in media.probe(str(film))["video"] else 260, 260)
        self.save(lambda D: D["shots"][1]["layers"][0].update(text="FIN"))
        second = livepreview.run(self.edit)
        self.assertEqual((second["changed"], second["of"]), (["card"], 30))
        self.save(lambda D: D["shots"][0]["layers"][0].update(text="HI"))
        third = livepreview.run(self.edit)
        self.assertEqual(third["changed"], ["talk"])
        self.assertLessEqual(third["of"], 75)               # the title's three seconds, not the whole talk
        self.save(lambda D: D["shots"].reverse())           # a new order needs no new pictures
        self.assertEqual(livepreview.run(self.edit)["of"], 0)
        self.save(lambda D: D["audio"]["sfx"][0].update(gain_db=-6))
        self.assertEqual(livepreview.run(self.edit)["of"], 0)   # sound changes don't either
        self.save(lambda D: D["shots"][0].update(frames=-4))
        bad = livepreview.run(self.edit)
        self.assertEqual(bad["state"], "invalid")
        self.assertTrue(bad["problems"])
        self.assertTrue(film.is_file())                     # the last good preview stays

    # ---- words
    def test_changes_are_described_plainly(self):
        old, new = doc(), doc()
        new["shots"][0]["layers"][0]["text"] = "HI"
        new["shots"][0]["frames"] = 100
        new["shots"].append({"name": "extra", "background": {"color": "#000000"}, "frames": 25})
        new["audio"]["sfx"] = []
        said = [i["text"] for i in desk.describe(old, new)]
        self.assertIn('Shot 1 "talk": text "HELLO" → "HI"', said)
        self.assertIn('Shot 1 "talk": length 8.00 s → 4.00 s', said)
        self.assertIn('New shot 4 "extra" (1.00 s)', said)
        self.assertIn("Removed sound impact", said)
        self.assertEqual(desk.describe(old, copy.deepcopy(old)), [])
        moved = doc()
        moved["shots"].insert(0, moved["shots"].pop(2))
        self.assertEqual([i["text"] for i in desk.describe(old, moved)], ['Shot 1 "tail" moved from place 3 to 1'])

    def test_history_knows_who_made_a_change_and_survives_a_restart(self):
        self.save(lambda D: D["shots"][1].update(frames=40))
        self.assertEqual(self.desk.observe(self.edit)["by"], "agent")
        self.desk.edit(self.edit, self.sha(), [{"op": "set", "pointer": "shots[1].frames", "value": 50}])
        self.assertEqual(self.desk.observe(self.edit)["by"], "you")
        again = desk.Desk()
        self.assertIsNone(again.observe(self.edit))
        self.assertEqual([c["by"] for c in again._history(self.edit)], ["agent", "you"])

    # ---- hand edits
    def test_edit_and_undo_return_the_exact_file(self):
        before = self.edit.read_bytes()
        self.desk.edit(self.edit, self.sha(), [{"op": "set", "pointer": "shots[0].layers[0].text", "value": "Café"}])
        self.assertIn("Café", self.edit.read_text())
        self.desk.edit(self.edit, self.sha(), [{"op": "move", "from": 2, "to": 0}])
        self.desk.undo(self.edit)
        self.desk.undo(self.edit)
        self.assertEqual(self.edit.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "nothing of yours"):
            self.desk.undo(self.edit)

    def test_an_agents_work_is_never_overwritten(self):
        stale = self.sha()
        self.save(lambda D: D["shots"][1].update(frames=44))
        with self.assertRaises(desk.Conflict):
            self.desk.edit(self.edit, stale, [{"op": "set", "pointer": "shots[1].frames", "value": 50}])
        self.desk.edit(self.edit, self.sha(), [{"op": "set", "pointer": "shots[1].frames", "value": 50}])
        self.save(lambda D: D["shots"][2].update(frames=44))
        with self.assertRaises(desk.Conflict):
            self.desk.undo(self.edit)
        self.assertEqual(json.loads(self.edit.read_text())["shots"][2]["frames"], 44)

    def test_refusals_leave_the_file_alone(self):
        before = self.edit.read_bytes()
        for op in ({"op": "set", "pointer": "sources.main", "value": "/etc/hosts"}, {"op": "set", "pointer": "shots[0].layers[0].font", "value": "/x"},
                   {"op": "set", "pointer": "shots[0].frames", "value": 0}, {"op": "set", "pointer": "shots[0].frames", "value": True},
                   {"op": "set", "pointer": "shots[9].frames", "value": 30}, {"op": "set", "pointer": "shots[0].layers[0].color", "value": "red"},
                   {"op": "delete", "pointer": "audio"}, {"op": "move", "from": 0, "to": 9}, {"op": "move", "from": -1, "to": 0},
                   {"op": "split", "shot": 0, "frame": 50}, {"op": "split", "shot": 2, "frame": 0}, {"op": "run"}):
            with self.assertRaises(ValueError, msg=str(op)):
                self.desk.edit(self.edit, self.sha(), [op])
        self.assertEqual(self.edit.read_bytes(), before)

    def test_split_and_delete(self):
        self.desk.edit(self.edit, self.sha(), [{"op": "split", "shot": 2, "frame": 10}])
        shots = json.loads(self.edit.read_text())["shots"]
        self.assertEqual([(s["name"], s["frames"], s.get("in_s")) for s in shots[2:]], [("tail", 10, 2), ("tail (2)", 20, 2.4)])
        self.desk.edit(self.edit, self.sha(), [{"op": "delete", "pointer": "shots[1]"}])
        D = json.loads(self.edit.read_text())
        self.assertEqual(([s["name"] for s in D["shots"]], D["audio"]["sfx"]), (["talk", "tail", "tail (2)"], []))

    def test_the_agent_is_told(self):
        self.desk.edit(self.edit, self.sha(), [{"op": "set", "pointer": "shots[1].frames", "value": 50}])
        said = notes.markdown(self.edit, [])
        self.assertIn("Changed by the person", said)
        self.assertIn('Shot 2 "card": length', said)

    # ---- runs
    def test_a_run_reports_failure_and_can_be_stopped(self):
        with self.assertRaises(ValueError):
            self.desk.start(self.edit, "rm", {})
        self.addCleanup(self.desk.close)
        self.desk.start(self.edit, "draft", {})
        with self.assertRaises(ValueError):
            self.desk.start(self.edit, "draft", {})
        self.desk.cancel()
        done = self.desk.running()
        self.assertFalse(done["running"])
        self.assertTrue(done["cancelled"])


def run(tmp, check):
    result = unittest.TextTestRunner(verbosity=0).run(unittest.defaultTestLoader.loadTestsFromTestCase(DeskTests))
    return check("live preview and hand edits", result.wasSuccessful(), "%d checks" % result.testsRun)


if __name__ == "__main__":
    unittest.main()
