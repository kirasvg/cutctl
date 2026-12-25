"""Run any model as the editor: one on this Mac, or any server that speaks the OpenAI chat format.

    cutctl assist my.edit.json "make the title bigger" --url http://127.0.0.1:8080/v1

The model only ever sees plain text and the steps in `helper`. The loop does what a small model can't be trusted to:
keep the conversation short, stop it repeating a call that failed, turn a badly written call into one that works,
and refuse to stop while the edit has a problem that can be measured.
"""
import ast
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from . import helper

MODELS = Path(os.environ.get("CUTCTL_MODELS") or Path.home() / ".cutctl" / "models")
TURNS = 30
RULES = """You edit one short video for a person, using the tools. You can't see the video; the notes below say what is in it.

How to work:
- Read the request and list for yourself every separate thing it asks for. Do them one at a time with the tools.
- Use the exact shot names, clip names, line numbers and seconds from the notes. All times are in seconds.
- Do only what was asked. Leave everything else as it is.
- When they ask for a whole new video, call new_video first, with the lines and title that fit, then change only what they want different.
- When they want the video livelier: show other clips with cover_speech while somebody talks, then call polish once, last of all.
- To show words when something is seen, call add_text with when_seen, such as when_seen="a red car". To show the moment itself, call find_moment and make a shot that includes those seconds.
- When everything is done, call finish with one or two plain sentences for the person. Don't mention tools or settings."""


class Down(RuntimeError):
    """The model can't be reached."""


def _post(url, body, key=None, limit=600, tries=2):
    head = {"Content-Type": "application/json"}
    if key:
        head["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", json.dumps(body).encode(), head)
    try:
        with urllib.request.urlopen(req, timeout=limit) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        if exc.code == 500 and tries:           # out of graphics memory for a moment, usually while a frame was drawn
            time.sleep(4)
            return _post(url, body, key, limit, tries - 1)
        said = exc.read()[:600].decode(errors="replace")
        if exc.code == 400 and "max_tokens" in said and "max_tokens" in body:        # newer hosted models renamed it, and some fix the temperature
            return _post(url, dict({k: v for k, v in body.items() if k != "max_tokens"}, max_completion_tokens=body["max_tokens"]), key, limit, tries)
        if exc.code == 400 and "temperature" in said and "temperature" in body:
            return _post(url, {k: v for k, v in body.items() if k != "temperature"}, key, limit, tries)
        if exc.code in (429, 503) and tries:
            time.sleep(8)
            return _post(url, body, key, limit, tries - 1)
        raise Down("The model refused the request (%d): %s" % (exc.code, said[:300]))
    except (OSError, ValueError) as exc:
        raise Down("No answer from the model at %s: %s" % (url, exc))


def _arguments(raw):
    """Arguments as a dict, also when a small model writes them slightly wrong."""
    if isinstance(raw, dict):
        return raw
    text = str(raw or "").strip()
    for read in (json.loads, ast.literal_eval, lambda t: json.loads(re.sub(r",\s*([}\]])", r"\1", t) + "}" * (t.count("{") - t.count("}")))):
        try:
            v = read(text)
            if isinstance(v, str):
                v = json.loads(v)
            if isinstance(v, dict):
                return v
        except (ValueError, SyntaxError, TypeError):
            pass
    return {}


def _calls(message):
    """Tool calls, also when the model writes them into its text instead of calling."""
    calls = [(c.get("id") or "c%d" % i, c["function"]["name"], _arguments(c["function"].get("arguments"))) for i, c in enumerate(message.get("tool_calls") or [])]
    if calls:
        return calls
    text = message.get("content") or ""
    for m in re.finditer(r"<tool_call>\s*(\{.*?\})\s*</tool_call>|```(?:json)?\s*(\{.*?\})\s*```", text, re.S):
        v = _arguments(m.group(1) or m.group(2))
        name = v.get("name") or v.get("tool")
        if name in helper.STEPS:
            calls.append(("t%d" % len(calls), name, _arguments(v.get("arguments") or v.get("parameters") or {})))
    for m in re.finditer(r"<function=(\w+)>(.*?)</function>", text, re.S):
        if m.group(1) in helper.STEPS:
            given = {k: v.strip() for k, v in re.findall(r"<parameter=(\w+)>(.*?)</parameter>", m.group(2), re.S)}
            calls.append(("t%d" % len(calls), m.group(1), given))
    return calls


def run(edit, asked, url, model="local", key=None, context="", tell=lambda kind, value: None, stopped=lambda: False, history=(), limit=1500, revive=None):
    """Do one request. Returns {"reply", "steps", "finished", "problems"}."""
    desk = helper.Desk(edit, asked)
    about = desk.brief()
    chat = [{"role": "system", "content": RULES + "\n\n" + about}]
    for you, reply in list(history)[-3:]:
        chat += [{"role": "user", "content": you[:600]}, {"role": "assistant", "content": reply[:600]}]
    chat.append({"role": "user", "content": (context + "\n\n" if context else "") + asked})
    steps, quiet, bad, t = [], 0, 0, time.time()
    says = ""
    while len(steps) < TURNS and time.time() - t < limit and not stopped():
        body = {"model": model, "messages": _short(chat), "tools": helper.tools(), "temperature": .2 if not bad else .7, "max_tokens": 900,
                "chat_template_kwargs": {"enable_thinking": False}}
        if not re.match(r"https?://(127\.0\.0\.1|localhost)[:/]", url):
            body.pop("chat_template_kwargs")
            body["max_tokens"] = 4000           # a hosted model may think before it answers
        try:
            answer = _post(url, body, key, 150 if revive else 600)
        except Down:
            if not revive:
                raise
            tell("step", "loading_again")       # nothing is lost: the conversation so far is sent again
            url, revive = revive(), None
            answer = _post(url, body, key, 300)
        message = (answer.get("choices") or [{}])[0].get("message") or {}
        calls = _calls(message)
        says = re.sub(r"<think>.*?</think>|<tool_call>.*", "", message.get("content") or "", flags=re.S).strip()
        if not calls:
            quiet += 1
            changed = desk.path.read_bytes() != _bytes(desk.first) and bool(desk.undo_stack)
            if says.endswith("?") and not changed and not steps or quiet > 2:     # a real question, or it won't call anything
                break
            chat += [{"role": "assistant", "content": says or "..."},
                     {"role": "user", "content": "If the request is done, call finish. If not, call the next tool now."}]
            continue
        quiet = 0
        chat.append({"role": "assistant", "content": says, "tool_calls": [
            {"id": i, "type": "function", "function": {"name": n, "arguments": json.dumps(a)}} for i, n, a in calls]})
        for i, name, given in calls:
            tell("step", name)
            text, wrong = desk.call(name, given)
            steps.append({"step": name, "given": given, "said": text, "wrong": wrong})
            bad = bad + 1 if wrong else 0
            chat.append({"role": "tool", "tool_call_id": i, "content": text})
        if desk.done is not None:
            return {"reply": desk.done, "steps": steps, "finished": True, "problems": desk.problems()}
        if bad >= 5:
            break
    desk._load()
    left = desk.problems()
    changed = desk._changes()
    if not changed and says.endswith("?"):
        reply = says
    else:
        reply = "I stopped before everything was done. " + ("So far: %s." % "; ".join(changed) if changed else "Nothing was changed.")
    return {"reply": reply, "steps": steps, "finished": False, "problems": left}


def _bytes(doc):
    return (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode()


def _short(chat, keep=5):
    """Older answers repeat the whole timeline; only the latest one is true, so only that is kept."""
    out, seen = [], 0
    for m in reversed(chat):
        if m["role"] == "tool":
            seen += 1
            if seen > 1 and "\nThe edit now" in m["content"]:
                m = dict(m, content=m["content"].split("\nThe edit now")[0])
        out.append(m)
    return out[::-1]


# ---- a model on this Mac
def local():
    """Model files that can be used here, best first."""
    rows = sorted(MODELS.glob("*.gguf"), key=lambda p: -p.stat().st_size) if MODELS.is_dir() else []
    return [p for p in rows if "mmproj" not in p.name.lower()]


# The server ends with the program that started it, even when that is killed.
KEEPER = """import os,subprocess,sys,time
p=subprocess.Popen(sys.argv[2:],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
import signal
signal.signal(signal.SIGTERM,lambda *_:(p.kill(),p.wait(),sys.exit(0)))
while p.poll() is None:
    time.sleep(1)
    try:os.kill(int(sys.argv[1]),0)
    except OSError:p.kill()"""


class Local:
    """llama.cpp's server with one model, on this Mac only, stopped when no longer needed."""

    def __init__(self, model=None, context=12288):
        self.exe = shutil.which("llama-server") or next((p for p in ("/opt/homebrew/bin/llama-server", "/usr/local/bin/llama-server") if os.access(p, os.X_OK)), None)
        if not self.exe:
            raise Down("llama.cpp isn't installed. brew install llama.cpp")
        found = [Path(model)] if model else local()
        if not found or not found[0].is_file():
            raise Down("No model file in %s. Put a .gguf model with tool calling there" % MODELS)
        self.file, self.name, self.context, self.process = found[0], found[0].stem, context, None
        self.start()

    def start(self):
        """Load the model, again if it was running. A model that ran out of graphics memory stays up but answers nothing."""
        self.close()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = "http://127.0.0.1:%d/v1" % port
        self.process = subprocess.Popen([sys.executable, "-c", KEEPER, str(os.getpid()), self.exe, "-m", str(self.file), "--host", "127.0.0.1", "--port", str(port),
                                         "-c", str(self.context), "--jinja", "-np", "1", "--no-webui",
                                         "-ub", "256", "-ctk", "q8_0", "-ctv", "q8_0", "-fa", "on"],        # room for the footage tools beside it on an 8 GB Mac
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        t = time.time()
        while time.time() - t < 180:
            if self.process.poll() is not None:
                raise Down("The model stopped while loading. It may need more memory than is free")
            try:
                with urllib.request.urlopen(self.url[:-3] + "/health", timeout=2) as r:
                    if r.status == 200:
                        return self.url
            except OSError:
                time.sleep(.5)
        self.close()
        raise Down("The model took too long to load")

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
