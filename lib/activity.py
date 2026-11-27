"""An append-only activity log per project folder, so a person can watch any agent work.

Every `./studio` command that touches an edit or an output folder appends JSON lines to
`<folder>/.studio-activity.jsonl`: when it started and finished, render progress (with a
small live frame at `<folder>/.studio-live.jpg`), check and critic results, and anything
an agent says with `./studio say`. The review UI tails the file; nothing reads it back for
the edit itself, so a missing or unwritable log never stops a command.
"""
import json
import os
import threading
import time

NAME = ".studio-activity.jsonl"
LIVE = ".studio-live.jpg"
_state = {"dir": None, "run": None, "last_live": 0.0}
_lock = threading.Lock()


def folder_for(args):
    """The project folder a command acts on: its edit's folder, else its output folder."""
    for key in ("edit", "file"):
        value = getattr(args, key, None)
        if isinstance(value, str) and value.endswith(".json") and os.path.exists(value):
            return os.path.dirname(os.path.abspath(value))
        if key == "edit" and isinstance(value, str) and os.path.isdir(value):
            return os.path.abspath(value)
    out = getattr(args, "out", None)
    if isinstance(out, str) and out:
        out = os.path.abspath(out)
        return out if not os.path.splitext(out)[1] else os.path.dirname(out)
    return None


def start(folder, cmd, argv):
    if not folder:
        _state.update(dir=None, run=None, last_live=0.0)
        return
    _state.update(dir=folder, run="%s-%d-%d" % (cmd, os.getpid(), int(time.time() * 1000)), last_live=0.0)
    emit("start", cmd=cmd, argv=list(argv))


def finish(code, seconds, summary=None):
    if _state["dir"]:
        emit("finish", code=code, seconds=round(seconds, 2), summary=summary)


def emit(kind, folder=None, **data):
    folder = folder or _state["dir"]
    if not folder:
        return
    row = {"t": round(time.time(), 3), "kind": kind, "run": _state["run"]}
    row.update({k: v for k, v in data.items() if v is not None})
    try:
        os.makedirs(folder, exist_ok=True)
        line = json.dumps(row, default=str) + "\n"
        with _lock, open(os.path.join(folder, NAME), "a") as f:
            f.write(line)
    except OSError:
        pass


def progress(done, total, fps, frame=None, every_s=1.0):
    """Render progress; at most once a second also refresh the live preview frame."""
    if not _state["dir"]:
        return
    now = time.time()
    live = None
    if frame is not None and now - _state["last_live"] >= every_s:
        _state["last_live"] = now
        try:
            from PIL import Image
            im = Image.fromarray(frame)
            im.thumbnail((360, 640))
            path = os.path.join(_state["dir"], LIVE)
            tmp = path + ".part.jpg"
            im.save(tmp, quality=80)
            os.replace(tmp, path)
            live = LIVE
        except (OSError, ValueError):
            pass
    if live or done == total or done % 25 == 0:
        emit("progress", done=done, total=total, fps=round(fps, 2), live=live)


def tail(folder, offset=0, limit=2000):
    """Lines appended since `offset` (bytes). Returns (rows, new offset)."""
    path = os.path.join(folder, NAME)
    try:
        size = os.path.getsize(path)
    except OSError:
        return [], 0
    if size < offset:
        offset = 0
    rows = []
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read()
    end = data.rfind(b"\n") + 1
    for line in data[:end].splitlines()[-limit:]:
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return rows, offset + end
