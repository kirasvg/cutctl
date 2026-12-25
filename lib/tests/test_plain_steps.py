"""Editing in plain steps, and the loop that lets any model use them."""
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from lib import assist, helper, mcp, rhythm, spec

LINES = [{"text": t, "start": a, "end": b, "from": a - .1, "to": b + .2, "why": why, "words": [[a, b, t]]} for t, a, b, why in (
    ("Hi I'm Maya.", .4, 1.6, "abandoned"), ("Sorry, let me start again.", 2.2, 4.1, "the speaker stumbles here and starts again"),
    ("Hi I'm Maya and this is our cafe.", 4.8, 7.6, ""), ("We open on Friday.", 8.2, 9.8, ""))]
FACTS = {"talk": {"kind": "video", "length": 12., "light": .5, "moves": [], "screen": None, "lines": LINES},
         "sea": {"kind": "video", "length": 6., "light": .6, "moves": [], "screen": None, "lines": []},
         "green": {"kind": "video", "length": 4., "light": .4, "moves": [], "screen": "green", "lines": []}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for n in FACTS:
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=90x160:r=25:d=%g" % FACTS[n]["length"], "-pix_fmt", "yuv420p", "-c:v", "libx264",
                            "-preset", "ultrafast", str(root / (n + ".mp4"))], check=True)
        self.path = root / "a.edit.json"
        self.path.write_text(json.dumps({"canvas": {"width": 540, "height": 960, "fps": 25}, "profile": "talk", "sources": {n: n + ".mp4" for n in FACTS}, "shots": [
            {"name": "opening", "source": "sea", "in_s": 0, "frames": 50, "layers": [{"type": "text", "text": "Good morning", "font": "anton", "size": .05, "at": [.5, .2]}]},
            {"name": "maya", "source": "talk", "in_s": 4.7, "frames": 80, "keep_audio": True}]}))
        p = patch.object(helper.Desk, "_facts", lambda d, n: FACTS[n])
        p.start()
        self.addCleanup(p.stop)

    def desk(self, asked=""):
        d = helper.Desk(self.path, asked)
        d.brief()
        return d

    def edit(self):
        return json.loads(self.path.read_text())

    def ok(self, d, name, **given):
        text, wrong = d.call(name, given)
        self.assertFalse(wrong, text)
        self.assertEqual(spec.check(spec.load(str(self.path)))[0], [])
        return text


class Steps(Base):
    def wide(self):
        """A landscape edit whose title is sized by its width and stands on the right."""
        E = self.edit()
        E["canvas"].update(width=1920, height=1080)
        L = E["shots"][0]["layers"][0]
        del L["size"]
        L.update(text="LIFTOFF", fit=.3, at=[.78, .44])
        self.path.write_text(json.dumps(E))

    def test_a_title_sized_by_width_gets_bigger_when_asked(self):
        for size in ("much bigger", "bigger", "huge"):
            self.wide()
            d = self.desk("make the liftoff title much bigger")
            before = d._px(self.edit()["shots"][0]["layers"][0])
            self.ok(d, "change_text", words="LIFTOFF", size=size)
            L = self.edit()["shots"][0]["layers"][0]
            self.assertGreater(L["size"], before * 1.2, size)
            self.assertLess(L["at"][0], .78)         # moved in, so it doesn't run off the frame

    def test_a_new_colour_leaves_the_size_alone(self):
        self.wide()
        self.ok(self.desk(), "change_text", words="LIFTOFF", color="orange")
        self.assertEqual(self.edit()["shots"][0]["layers"][0]["fit"], .3)

    def test_the_brief_follows_a_new_length(self):
        long = lambda: sum(s["frames"] for s in self.edit()["shots"]) / 25
        brief = self.path.with_name("a.brief.json")
        for said, follows in ((long(), True), (60, False)):         # a brief that didn't match before is the person's own plan
            brief.write_text(json.dumps({"length_s": said}))
            d = self.desk("make the opening a bit shorter")
            self.ok(d, "change_shot", shot="opening", seconds=1.6 if follows else 1.4)
            for _ in range(4):
                if d.done is None or not d.done:
                    d.call("finish", {"message": "Shorter now."})
            self.assertEqual(json.loads(brief.read_text())["length_s"], long() if follows else 60)

    def test_vertical_keeps_every_shot(self):
        self.wide()
        brief = self.path.with_name("a.brief.json")
        brief.write_text(json.dumps({"platform": "16:9"}))
        d, was = self.desk("make it vertical for Instagram Reels"), self.edit()
        self.assertIn("1080 x 1920", self.ok(d, "set_shape", shape="vertical"))
        E = self.edit()
        self.assertEqual((E["canvas"]["width"], E["canvas"]["height"], E["platform"]), (1080, 1920, "reels"))
        self.assertEqual([(s["name"], s["frames"], s.get("in_s")) for s in E["shots"]], [(s["name"], s["frames"], s.get("in_s")) for s in was["shots"]])
        self.assertEqual(E["shots"][0]["layers"][0]["at"][0], .5)
        self.assertEqual(json.loads(brief.read_text())["platform"], "reels")
        self.assertIn("1920 x 1080 to 1080 x 1920", " ".join(d._changes()))
        self.assertTrue(d.call("set_shape", {"shape": "9:16"})[1])

    def test_names_and_numbers_are_forgiven(self):
        d = self.desk()
        self.ok(d, "change_shot", shot="the Opening shot", seconds="1.5 s")
        self.assertEqual(self.edit()["shots"][0]["frames"], 38)
        self.ok(d, "change_text", words="good morning", size="bigger", color="bright pink")
        L = self.edit()["shots"][0]["layers"][0]
        self.assertEqual((L["color"], L["text"].replace("\n", " ")), ("#ff4fa3", "Good morning"))
        self.assertGreater(L["size"], .055)
        text, wrong = d.call("change_shot", {"shot": "garden", "seconds": 2})
        self.assertTrue(wrong and "opening, maya" in text)

    def test_speech_lands_on_whole_words(self):
        d = self.desk()
        self.ok(d, "add_speech", clip="talk.mp4", lines=[3, 4], replace="maya")
        s = self.edit()["shots"][1]
        self.assertAlmostEqual(s["in_s"], 4.7)
        self.assertGreaterEqual(s["in_s"] + s["frames"] / 25, 9.8)
        self.ok(d, "add_speech", clip="talk", lines="4 and 1")
        self.assertEqual(len(self.edit()["shots"]), 4)      # lines that don't touch become two shots

    def test_green_screen_must_be_dealt_with(self):
        d = self.desk()
        self.ok(d, "add_shot", clip="green", seconds=9)
        self.assertEqual(self.edit()["shots"][2]["frames"], 100)     # the clip is 4 s long
        self.assertIn("green screen is still visible", d.call("finish", {"message": "done"})[0])
        self.ok(d, "replace_background", shot="green", behind="sea")
        self.assertEqual(d.call("finish", {"message": "done"})[0], "Finished.")
        self.assertIn("was not filmed on a green screen", d.call("replace_background", {"shot": "opening", "behind": "sea"})[0])

    def test_cut_to_beat_keeps_words(self):
        with patch.object(helper.Desk, "_music", lambda d: {"beat": .5, "first": 0., "at": 0.}):
            d = self.desk()
            self.ok(d, "change_shot", shot="maya", after="start")
            self.ok(d, "cut_to_beat")
            first = self.edit()["shots"][0]
            self.assertEqual(first["name"], "maya")
            self.assertGreaterEqual(first["in_s"] + first["frames"] / 25, 7.6)
            self.assertLessEqual(abs((first["frames"] + 6.25) % 12.5 - 6.25), 1)

    def test_a_cut_word_and_a_wrong_length_are_noticed(self):
        d = self.desk("make a 5 second video")
        self.assertIn("cut off", self.ok(d, "change_shot", shot="maya", seconds=1.5))
        text = d.call("finish", {"message": "done"})[0]
        self.assertIn("cuts off in the middle", text)
        self.assertIn("asked for 5 s", text)

    def test_a_line_played_twice_is_noticed(self):
        d = self.desk()
        self.ok(d, "add_speech", clip="talk", lines=[3, 4])
        self.assertIn("is heard twice, in maya and in talk", d.call("finish", {"message": "done"})[0])

    def test_a_time_in_the_whole_edit_is_answered_with_the_time_in_the_shot(self):
        text, wrong = self.desk().call("add_text", {"words": "Friday", "shot": "maya", "start": 4.0})
        self.assertTrue(wrong)
        self.assertIn("4 s into the edit is start 2.", text)

    def test_colour_warmth_works_on_dark_pictures(self):
        import numpy as np
        from lib import fx
        from lib.ease import Ctx
        x = np.full((8, 8, 3), 40 / 255, np.float32)
        y = fx.to_u8(fx.apply([{"type": "grade", "temperature": .5}], x, Ctx(0, 10, 0, 25, None, 8, 8, 1), {}))
        r, g, b = np.asarray(y, float)[0, 0]
        self.assertGreater(r - b, 8)
        self.assertLess(abs(.299 * r + .587 * g + .114 * b - 40), 2)

    def test_a_refused_step_may_be_tried_again_once_the_edit_changed(self):
        d = self.desk()
        self.ok(d, "remove_shot", shot="opening")
        self.assertIn("only shot left", d.call("remove_shot", {"shot": "maya"})[0])
        self.ok(d, "add_shot", clip="sea", seconds=2)
        self.ok(d, "remove_shot", shot="maya")

    def test_what_the_person_keeps_is_left_alone(self):
        self.path.with_name("a.edit.notes.json").write_text(json.dumps({"schema": 1, "notes": [
            {"id": 1, "status": "open", "intent": "keep", "revision": 1, "frames": [60, 70], "anchor": {"shot": "maya"}}]}))
        d = self.desk()
        self.assertIn("KEEP", d.timeline())
        for name, given in (("remove_shot", {"shot": "maya"}), ("set_look", {"shots": ["maya"], "brightness": 20}), ("add_captions", {"shots": ["maya"]}),
                            ("change_shot", {"shot": "maya", "seconds": 2})):
            text, wrong = d.call(name, given)
            self.assertTrue(wrong and "marked maya to be kept" in text, name + ": " + text)
        self.ok(d, "change_text", words="Good morning", color="pink")

    def test_other_footage_covers_speech_without_stopping_it(self):
        d = self.desk()
        self.ok(d, "cover_speech", clip="sea", shot="maya", words="this is our cafe", seconds=1.2)
        L = self.edit()["shots"][1]["layers"][0]
        self.assertEqual((L["type"], L["source"], L["start"]), ("panel", "sea", 0))       # no flash of the speaker first
        self.assertIn(L["end"], range(30, 36))
        self.assertGreaterEqual(L["in_s"], 2)               # the opening already shows the first two seconds
        self.assertTrue(self.edit()["shots"][1]["keep_audio"])
        self.assertIn("nobody speaks", d.call("cover_speech", {"clip": "sea", "shot": "opening"})[0].lower())
        self.assertIn("not said", d.call("cover_speech", {"clip": "green", "shot": "maya", "words": "giraffes"})[0] + d.call("cover_speech", {"clip": "sea", "shot": "maya", "words": "giraffes"})[0])

    def test_covering_again_changes_the_cover(self):
        d = self.desk()
        self.ok(d, "cover_speech", clip="sea", shot="maya")
        n = self.edit()["shots"][1]["frames"]
        self.ok(d, "cover_speech", clip="sea", shot="maya", seconds=n / 25)
        panels = [L for L in self.edit()["shots"][1]["layers"] if L["type"] == "panel"]
        self.assertEqual([(L["start"], L["end"]) for L in panels], [(0, n)])

    def test_polish_moves_the_camera_and_never_the_words(self):
        d = self.desk()
        self.ok(d, "add_speech", clip="talk", lines=[3, 4], replace="maya")
        before = self.edit()["shots"][1]
        self.ok(d, "polish")
        after = self.edit()["shots"][1]
        self.assertEqual({k: before[k] for k in ("source", "in_s", "frames")}, {k: after[k] for k in ("source", "in_s", "frames")})
        self.assertEqual(after["fx"][0]["type"], "transform")
        self.assertIn("nothing left", d.call("polish", {})[0])

    def test_a_length_they_asked_for_counts_even_if_it_was_wrong_before(self):
        d = self.desk("make a 12 second video")
        self.ok(d, "change_text", words="Good morning", color="pink")
        self.assertIn("asked for 12 s", d.call("finish", {"message": "done"})[0])

    def test_a_slow_new_video_is_sent_back_once(self):
        d = self.desk("make a video of Maya")
        self.ok(d, "add_speech", clip="talk", lines=[3, 4], replace="maya")
        self.ok(d, "add_shot", clip="talk", seconds=9, start=0)
        said = [d.call("finish", {"message": "done"})[0] for _ in range(4)]
        self.assertEqual(sum("An editor would" in x for x in said), 1)
        self.assertIn("Finished.", said)

    def test_a_silent_shot_of_a_speaker_says_so(self):
        d = self.desk()
        said = self.ok(d, "add_shot", clip="talk", seconds=3, start=0)
        self.assertIn("this shot is silent", said)
        self.assertIn("add_speech with replace", said)
        self.assertNotIn("silent", self.ok(d, "add_shot", clip="sea", seconds=1))

    def test_rhythm_counts_what_a_viewer_sees(self):
        from lib import rhythm
        shot = lambda name, a, n, **k: dict({"name": name, "source": "talk", "in_s": a, "frames": n}, **k)
        E = {"canvas": {"fps": 25}, "profile": "talk", "shots": [shot("a", 0, 50), shot("b", 2, 50), shot("c", 6, 100, keep_audio=True)]}
        self.assertEqual(rhythm.changes(E), [100])           # b carries straight on from a
        self.assertEqual(rhythm.jumps(E), ["c"])
        E["shots"][2]["layers"] = [{"type": "panel", "source": "sea", "box": [0, 0, 1, 1], "start": 25, "end": 75}]
        self.assertEqual(rhythm.changes(E), [100, 125, 175])
        E["shots"].append(shot("d", 6.5, 60))
        self.assertEqual([r[3:] for r in rhythm.repeats(E)], [("c", "d")])

    def test_a_whole_video_in_one_step(self):
        d = self.desk("make a 10 second video about the cafe")
        said = self.ok(d, "new_video", title="Our Cafe", seconds=10)
        self.assertIn("mistake", d.call("new_video", {"lines": [1, 2]})[0])
        E = self.edit()
        self.assertLessEqual(abs(sum(s["frames"] for s in E["shots"]) / 25 - 10), .6)
        self.assertIn("our cafe", said)
        self.assertNotIn("green", [s.get("source") for s in E["shots"]])
        self.assertEqual([L["text"] for s in E["shots"] for L in s.get("layers", []) if L.get("type") == "text"], ["Our Cafe"])
        self.assertEqual(d.problems(), [])
        self.assertEqual(helper.rhythm.repeats(E), [])
        self.ok(d, "new_video", lines=[4], show=["sea"], seconds=6, talking="end")
        self.assertEqual([s["source"] for s in self.edit()["shots"]], ["sea", "sea", "talk"] if len(self.edit()["shots"]) == 3 else ["sea", "talk"])
        self.ok(d, "new_video", lines=[], clip="sea", show=["sea"], seconds=5, title="Friday")
        self.assertNotIn("talk", [s["source"] for s in self.edit()["shots"]])
        short = self.ok(d, "new_video", seconds=4)
        self.assertIn("Left out to fit", short)

    def test_a_change_that_does_nothing_is_not_repeated(self):
        d = helper.Desk(self.path, "slower")
        name = self.edit()["shots"][0]["name"]
        self.ok(d, "change_shot", shot=name, seconds=1.4)
        self.assertIn("Nothing is different", self.ok(d, "change_shot", shot=name, seconds=1.4))
        text, wrong = d.call("change_shot", {"shot": name, "seconds": 1.4})
        self.assertTrue(wrong)
        self.assertIn("already tried", text)

    def test_shorter_by_a_second_is_not_a_second_long(self):
        fps, s = self.edit()["canvas"]["fps"], next(s for s in self.edit()["shots"] if s["frames"] / self.edit()["canvas"]["fps"] not in (1, 2))
        name, long = s["name"], s["frames"] / fps
        for asked in ("make it one second shorter", "trim the shot by 1 second"):
            d = helper.Desk(self.path, asked)
            text, wrong = d.call("change_shot", {"shot": name, "seconds": 1})
            self.assertTrue(wrong, asked)
            self.assertIn("seconds=%g" % (long - 1), text)
        self.ok(helper.Desk(self.path, "make it one second long"), "change_shot", shot=name, seconds=1)

    def test_a_clean_first_cut_is_accepted_at_once(self):
        d = helper.Desk(self.path, "make a new video, no text")
        self.ok(d, "new_video", title="Hello")
        self.assertEqual([L for s in self.edit()["shots"] for L in s.get("layers", []) if L.get("type") == "text"], [])
        self.assertEqual(self.ok(d, "finish", message="Made it."), "Finished.")
        d = helper.Desk(self.path, "make a new video with captions")
        self.ok(d, "new_video")
        self.assertIn("They asked", self.ok(d, "finish", message="Made it."))

    def test_a_new_order_counts_as_a_change(self):
        names = [s["name"] for s in self.edit()["shots"]]
        d = helper.Desk(self.path, "put the last shot first")
        self.ok(d, "change_shot", shot=names[-1], after="start")
        self.assertIn("the order is now " + names[-1], self.ok(d, "finish", message="Moved it."))

    def test_slower_but_as_long_as_before(self):
        s = self.edit()["shots"][0]
        self.ok(helper.Desk(self.path, "play it at half speed, but keep it as long as it is now"), "change_shot", shot=s["name"], speed=.5)
        self.assertEqual(self.edit()["shots"][0]["frames"], s["frames"])
        self.ok(helper.Desk(self.path, "back to normal"), "change_shot", shot=s["name"], speed=1, seconds=s["frames"] / self.edit()["canvas"]["fps"])
        self.ok(helper.Desk(self.path, "play it at half speed"), "change_shot", shot=s["name"], speed=.5)
        self.assertGreater(self.edit()["shots"][0]["frames"], s["frames"])

    def test_no_more_than_the_seconds_they_named(self):
        d = helper.Desk(self.path, "start over: only the good lines, under 7 seconds, no text")
        self.ok(d, "new_video", seconds=7, show=["sea"])
        self.assertLess(sum(s["frames"] for s in self.edit()["shots"]) / self.edit()["canvas"]["fps"], 7)
        self.assertEqual([p for p in d.problems() if "no more than" in p], [])

    def test_a_new_video_never_shows_footage_twice(self):
        for seconds in (8, 9, 10, 11, 12):
            d = helper.Desk(self.path, "a new video")
            self.ok(d, "new_video", seconds=seconds)
            self.assertEqual(rhythm.repeats(self.edit()), [], seconds)

    def test_requests_for_a_new_video_are_recognised(self):
        for yes in ("cut a 15 second reel out of this", "make me a short video about the cafe", "start over: just Maya", "I need an ad for friday", "make a short from this", "create another teaser with music"):
            self.assertTrue(helper.NEW.search(yes), yes)
        for no in ("make the video livelier", "make a short title", "cut the street out", "make the reel shorter", "this video is too dark", "add a whoosh", "make it louder"):
            self.assertFalse(helper.NEW.search(no), no)
        self.assertIn("Call new_video first", helper.Desk(self.path, "cut a reel from this").brief())

    def test_a_sound_lands_where_it_was_asked_for(self):
        from lib import soundfind
        d = self.desk("add a whoosh")
        with patch.object(soundfind, "ready", return_value=False):
            self.ok(d, "add_sound", sound="whoosh", shot="maya", start=1)
            self.ok(d, "add_sound", sound="camera shutter", shot="maya", start=1.04)
            cue, = self.edit()["audio"]["sfx"]          # one moment, one sound
            self.assertEqual((cue["shot"], cue["frame"], cue["align"]), ("maya", 26, "peak"))
            self.assertIn("sound effects: camera-shutter at 3.04 s", d.timeline())
            text, wrong = d.call("add_sound", {"sound": "zxqv blorp", "shot": "maya"})
            self.assertTrue(wrong, text)
            self.ok(d, "add_sound", sound="camera shutter", volume="off")
        self.assertFalse((self.edit().get("audio") or {}).get("sfx"))

    def test_repeats_stop_and_a_refused_step_changes_nothing(self):
        d, before = self.desk(), self.path.read_bytes()
        bad = {"words": "Hi", "shot": "opening", "size": "gigantic"}
        self.assertIn("small, medium, large, huge", d.call("add_text", bad)[0])
        self.assertIn("already tried", d.call("add_text", bad)[0])
        self.assertIn("doesn't take", d.call("add_text", {"words": "Hi", "shot": "opening", "font": "x"})[0])
        self.assertEqual(self.path.read_bytes(), before)
        self.ok(d, "remove_shot", shot="opening")
        self.ok(d, "undo_change")
        self.assertEqual(json.loads(before), self.edit())

    def test_one_last_look_at_the_request(self):
        d = self.desk("brighten it")
        self.ok(d, "set_look", shots=["all"], except_shots=["maya"], brightness=40)
        self.assertIn('They asked: "brighten it"', d.call("finish", {"message": "Brighter."})[0])
        self.assertEqual(d.call("finish", {"message": "Brighter."})[0], "Finished.")
        self.assertNotIn("fx", self.edit()["shots"][1])


class Loop(Base):
    def serve(self, replies):
        asked = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                m = replies[min(len(asked), len(replies)) - 1]
                code, raw = (m[0], m[1].encode()) if isinstance(m, tuple) else (200, json.dumps({"choices": [{"message": m}]}).encode())
                self.send_response(code)
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *_):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return "http://127.0.0.1:%d/v1" % server.server_port, asked

    @staticmethod
    def tool(name, raw):
        return {"role": "assistant", "content": None, "tool_calls": [{"id": "1", "type": "function", "function": {"name": name, "arguments": raw}}]}

    def test_badly_written_calls_still_work(self):
        url, asked = self.serve([self.tool("change_text", '{"words": "Good morning", "color": "pink",}'),
                                 {"role": "assistant", "content": '<tool_call>{"name": "remove_shot", "arguments": {"shot": "maya"}}</tool_call>'},
                                 {"role": "assistant", "content": "All done!"}, self.tool("finish", '{"message": "Pink title, and Maya is out."}')])
        r = assist.run(self.path, "make the title pink and drop maya", url)
        self.assertTrue(r["finished"])
        self.assertEqual(r["reply"], "Pink title, and Maya is out.")
        self.assertEqual([s["name"] for s in self.edit()["shots"]], ["opening"])
        self.assertIn("call finish", asked[3]["messages"][-1]["content"])

    def test_a_stuck_model_is_stopped_and_says_so(self):
        url, asked = self.serve([self.tool("remove_shot", '{"shot": "garden"}')])
        r = assist.run(self.path, "drop the garden", url)
        self.assertFalse(r["finished"])
        self.assertIn("Nothing was changed", r["reply"])
        self.assertLessEqual(len(asked), 6)

    def test_a_model_that_dies_is_loaded_again(self):
        url, asked = self.serve([self.tool("finish", '{"message": "Nothing to do."}')])
        again = []
        r = assist.run(self.path, "x", "http://127.0.0.1:9/v1", revive=lambda: again.append(1) or url)
        self.assertEqual((again, r["finished"]), ([1], True))

    def test_a_server_with_other_rules_is_met_halfway(self):
        url, asked = self.serve([(400, "Unsupported parameter: 'max_tokens'"), (400, "temperature is fixed"), self.tool("finish", '{"message": "Fine."}')])
        self.assertTrue(assist.run(self.path, "x", url)["finished"])
        self.assertIn("max_completion_tokens", asked[2])
        self.assertNotIn("temperature", asked[2])

    def test_nobody_there(self):
        with self.assertRaisesRegex(assist.Down, "No answer"):
            assist.run(self.path, "x", "http://127.0.0.1:9/v1")


class OverMcp(Base):
    def test_the_plain_pack_replaces_the_operation_tools(self):
        names = mcp.selection(packs=("plain",))
        self.assertIn("add_speech", names)
        self.assertNotIn("apply_batch", names)
        self.assertLessEqual(len(names), 23)
        self.assertNotIn("open_edit", mcp.selection())
        mcp._desk = None
        self.assertTrue(mcp.call("cutctl_remove_shot", {"shot": "maya"})[1])
        self.assertIn("maya", mcp.call("cutctl_open_edit", {"edit": str(self.path), "request": "drop maya"})[0])
        self.assertFalse(mcp.call("cutctl_remove_shot", {"shot": "maya"})[1])
        self.assertEqual(len(self.edit()["shots"]), 1)


def run(tmp, check):
    suite = unittest.defaultTestLoader.loadTestsFromModule(__import__(__name__, fromlist=["x"]))
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    return check("plain steps for any model, and the loop around them", result.wasSuccessful(), "%d tests" % result.testsRun)
