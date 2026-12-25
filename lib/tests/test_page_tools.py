"""Media, chat and speech in the review page: what is accepted, what is refused, and what an agent can't reach."""
import io
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest import mock

from .. import chat, desk, runtime, scratch, shelf, voice, workspace

FAKE = """import json, sys, pathlib, time
said = sys.stdin.read()
def out(**k): print(json.dumps(k), flush=True)
out(type="system", subtype="init", session_id="s1")
if "resume-lost" in said and "--resume" in sys.argv:
    out(type="result", is_error=True, result="No conversation found with session ID"); sys.exit(1)
if "signed out" in said:
    out(type="result", is_error=True, result="Failed to authenticate"); sys.exit(1)
if "slowly" in said: time.sleep(60)
p = pathlib.Path("cut.edit.json")
if "bigger" in said:
    out(type="assistant", message={"content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": str(p)}}]})
    d = json.loads(p.read_text()); d["shots"][0]["frames"] = 20; p.write_text(json.dumps(d)); pathlib.Path("extra.txt").write_text("made")
if "steal" in said:
    d = json.loads(p.read_text()); d["sources"]["x"] = said.split("steal ")[1].strip(); p.write_text(json.dumps(d))
out(type="stream_event", event={"type": "content_block_start", "content_block": {"type": "text"}})
out(type="stream_event", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Done. resumed=%s" % ("--resume" in sys.argv)}})
out(type="result", is_error=False, result="Done")
"""


class PageToolTests(scratch.TestCase):
    def setUp(self):
        self.box = scratch.TemporaryDirectory(prefix="studio-page-tools-")
        self.addCleanup(self.box.cleanup)
        self.top = Path(self.box.name).resolve()
        self.root = self.top / "project"
        self.root.mkdir()
        self.edit = self.root / "cut.edit.json"
        self.edit.write_text(json.dumps({"canvas": {"width": 108, "height": 192, "fps": 25}, "sources": {}, "shots": [{"name": "a", "frames": 10}]}))
        self.shelf = shelf.Shelf(self.top / "links.json")
        self.addCleanup(self.shelf.close)
        fake = self.top / "claude.py"
        fake.write_text(FAKE)
        self.chat = chat.Chat(self.top / "chat", self.shelf)
        self.addCleanup(self.chat.close)
        real = chat.command

        def command(agent, root, home, session, model=None):
            argv, extra = real(agent, root, home, session)
            return [sys.executable, str(fake), *argv[1:]], extra
        for p in (mock.patch.object(chat, "command", command), mock.patch.object(chat, "_exe", lambda n: "/bin/" + n if n == "claude" else None)):
            p.start()
            self.addCleanup(p.stop)

    def media(self, name, *args):
        path = self.top / name
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", *args, str(path)], check=True)
        return path

    def add(self, path, name=None):
        raw = path.read_bytes()
        return self.shelf.receive(self.edit, name or path.name, io.BytesIO(raw), len(raw))

    def talk(self, text, wait=True):
        self.chat.send(self.edit, text)
        end = time.time() + 20
        while wait and self.chat.view(self.edit)["working"] and time.time() < end:
            time.sleep(.02)
        return self.chat.view(self.edit)["messages"][-1]

    def test_upload_names_and_refusals(self):
        tone = self.media("tone.wav", "-i", "sine=300:d=0.5")
        first = self.add(tone, "../../My song.WAV")
        self.assertEqual((first["name"], first["kind"], Path(first["path"]).parent), ("My song.wav", "audio", self.root / "media"))
        self.assertEqual(self.add(tone, "copy.wav")["id"], first["id"])         # the same bytes are not stored twice
        other = self.media("other.wav", "-i", "sine=500:d=0.5")
        self.assertEqual(self.add(other, "My song.wav")["name"], "My song (2).wav")
        for path, name in ((tone, "run.sh"), (tone, "fake.png"), (tone, "fake.txt")):
            with self.assertRaises(ValueError):
                self.add(path, name)
        with self.assertRaises(ValueError):
            self.shelf.receive(self.edit, "short.wav", io.BytesIO(b"abc"), 900)
        self.assertEqual([p.name for p in (self.root / "media").iterdir() if p.name.startswith(".upload")], [])

    def test_remove_keeps_the_file_and_guards_use(self):
        row = self.add(self.media("tone.wav", "-i", "sine=300:d=0.5"))
        doc = json.loads(self.edit.read_text())
        doc["audio"] = {"music": {"file": "media/tone.wav"}}
        self.edit.write_text(json.dumps(doc))
        with self.assertRaises(ValueError):
            self.shelf.remove(self.edit, row["id"])
        doc.pop("audio")
        self.edit.write_text(json.dumps(doc))
        self.shelf.remove(self.edit, row["id"])
        self.assertEqual(len(list((self.root / "media/removed").iterdir())), 1)
        self.assertEqual(self.shelf.rows(self.edit), [])

    def test_only_linked_files_open_to_a_confined_agent(self):
        tone, secret = self.media("tone.wav", "-i", "sine=300:d=0.5"), self.media("secret.wav", "-i", "sine=200:d=0.5")
        row = self.shelf.link(self.edit, tone)
        self.assertTrue(row["linked"] and tone.is_file() and not (self.root / "media/tone.wav").exists())
        with mock.patch.object(shelf, "LINKS", self.shelf.links):
            policy = workspace.Policy(self.root)
        self.assertEqual(policy.asset(str(tone)), tone)
        for refused in (lambda: policy.asset(str(secret)), lambda: policy.asset(str(tone), write=True), lambda: policy.path(str(self.shelf.links), write=True)):
            with self.assertRaises(workspace.Denied):
                refused()

    def test_reply_undo_and_memory(self):
        before = self.edit.read_bytes()
        got = self.talk("make it bigger")
        self.assertEqual((got["state"], got["text"], got["steps"], got["changed"]), ("done", "Done. resumed=False", ["Changing the edit"], ["cut.edit.json", "extra.txt"]))
        self.chat.undo(self.edit, got["id"])
        self.assertEqual((self.edit.read_bytes(), (self.root / "extra.txt").exists()), (before, False))
        self.assertEqual(self.talk("again")["text"], "Done. resumed=True")
        self.assertEqual(self.talk("resume-lost")["text"], "Done. resumed=False")

    def test_undo_never_loses_newer_work(self):
        got = self.talk("make it bigger")
        self.edit.write_text(self.edit.read_text().replace("20", "30"))
        with self.assertRaises(desk.Conflict):
            self.chat.undo(self.edit, got["id"])
        self.assertIn("30", self.edit.read_text())

    def test_undo_leaves_notes_renders_and_hand_edits(self):
        (self.root / "cut.mp4").write_bytes(b"x")
        for n in ("cut.json", "cut.edit.json.notes.json"):
            (self.root / n).write_text("{}")
        (self.root / "cut.edit.revisions").mkdir()
        (self.root / "cut.edit.revisions/r.json").write_text("{}")
        self.assertEqual(sorted(chat._snapshot(self.root)), ["cut.edit.json"])
        self.chat.by_hand = lambda edit, since: True
        got = self.talk("make it bigger")
        self.assertTrue(got["mixed"] and "undoable" not in got)
        with self.assertRaises(ValueError):
            self.chat.undo(self.edit, got["id"])

    def test_tampered_library_is_ignored(self):
        (self.root / "media").mkdir()
        (self.root / "media/library.json").write_text(json.dumps({"items": [{"id": "../../../x", "name": "a.mp4", "kind": "video"}, 3]}))
        self.assertEqual(self.shelf.rows(self.edit), [])

    def test_stop_and_sign_in(self):
        self.talk("slowly", wait=False)
        time.sleep(.3)
        with self.assertRaises(ValueError):
            self.chat.send(self.edit, "another")
        t = time.time()
        self.chat.stop(self.edit)
        while self.chat.view(self.edit)["working"] and time.time() - t < 10:
            time.sleep(.02)
        self.assertEqual(self.chat.view(self.edit)["messages"][-1]["state"], "stopped")
        self.assertLess(time.time() - t, 5)
        self.assertIn("isn't signed in", self.talk("signed out")["error"])

    def test_agent_cannot_widen_its_reach(self):
        mine, secret = self.media("mine.wav", "-i", "sine=300:d=0.5"), self.media("secret.wav", "-i", "sine=200:d=0.5")
        doc = json.loads(self.edit.read_text())
        doc["sources"]["m"] = str(mine)
        self.edit.write_text(json.dumps(doc))
        self.talk("steal " + str(secret))
        self.talk("hello")
        self.assertEqual(self.shelf.linked(self.edit), [str(mine)])
        argv, _ = chat.command("claude", self.root, self.top, None)
        self.assertTrue({"--restricted", "--strict-mcp-config"} <= set(argv))
        self.assertNotIn("Bash", " ".join(argv))
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "x", "GEMINI_API_KEY": "x"}):
            self.assertFalse({"ANTHROPIC_API_KEY", "GEMINI_API_KEY"} & set(chat._clean_env()))

    def test_speech_refusals(self):
        for raw, mime in ((b"", "audio/webm"), (b"x", "text/html"), (b"not sound", "audio/webm")):
            with self.assertRaises(ValueError):
                voice.hear(raw, mime)


def run(tmp, check):
    result = unittest.TextTestRunner(verbosity=0).run(unittest.defaultTestLoader.loadTestsFromTestCase(PageToolTests))
    return check("page tools", result.wasSuccessful(), "%d checks" % result.testsRun)


if __name__ == "__main__":
    unittest.main()
