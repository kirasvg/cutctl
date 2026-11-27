"""Keep numbered renders and matched timecode stills beside a project edit."""
import contextlib
import datetime
import fcntl
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

from PIL import Image

from . import media, project, sheets, runtime, fsutil


def _state(edit):
    edit = Path(edit).resolve()
    return edit.with_name("." + edit.name + ".revisions.json")



@contextlib.contextmanager
def file_lock(path,exclusive=True,nonblocking=False):
    """Cooperating writers: no-follow regular single-link lock file; no content writes."""
    flags=os.O_RDWR|os.O_CREAT|getattr(os,'O_CLOEXEC',0)|getattr(os,'O_NOFOLLOW',0)
    fd=os.open(path,flags,0o600)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError('Unsafe revision lock file: '+str(path))
        mode=fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        fcntl.flock(fd,mode|(fcntl.LOCK_NB if nonblocking else 0))
        try:yield
        finally:fcntl.flock(fd,fcntl.LOCK_UN)
    finally:os.close(fd)


@contextlib.contextmanager
def lifetime(edit,exclusive=False,nonblocking=False):
    """Order: lifetime -> feedback -> revision index. Render owns SH for its full run."""
    with file_lock(_state(edit).with_suffix('.lifetime.lock'),exclusive,nonblocking):yield


@contextlib.contextmanager
def _records(index):
    with index.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        records = json.loads(index.read_text()) if index.exists() else []
        yield records
        with tempfile.NamedTemporaryFile("w", dir=index.parent, delete=False) as stage:
            json.dump(records, stage, indent=1)
        os.replace(stage.name, index)


def _copy(src, dst):
    dst = Path(dst).absolute()
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".studio-copy-", dir=dst.parent) as tmp:
        stage = Path(tmp) / dst.name
        try:
            os.link(src, stage)
        except OSError:
            shutil.copy2(src, stage)
        os.replace(stage, dst)


def _stills(video, frames, directory, label):
    info = media.probe(str(video))["video"]
    directory.mkdir(parents=True, exist_ok=True)
    for frame, rgb in media.grab(str(video), info["fps_str"], frames, sheets.thumb_size(info, 270)).items():
        Image.fromarray(rgb).save(directory / ("%05d-%s.jpg" % (frame, label)), quality=90)


def render_edit(E, edit, out, scale, shots, draft, note, workers=None):
    with lifetime(edit):
        return _render_edit(E,edit,out,scale,shots,draft,note,workers)


def _render_edit(E, edit, out, scale, shots, draft, note, workers=None):
    from . import render

    index = _state(edit)
    root = runtime.revision_dir(edit)
    root.mkdir(exist_ok=True)
    with _records(index) as records:
        old = next((r for r in reversed(records) if r.get("status") == "complete" and r.get("media_state") not in ("pruning","pruned") and Path(r.get("file", "")).is_file() and r["draft"] == draft), None)
        number = max((r["version"] for r in records), default=0) + 1
        folder = root / ("%04d" % number)
        folder.mkdir()
        archived = folder / "render.mp4"
        record = {"version": number, "edit_digest": project.digest(edit), "draft": draft, "status": "rendering",
                  "file": str(archived), "requested": os.path.abspath(out), "notes": note or "Render", "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
        records.append(record)
    try:
        result = render.run(E, str(archived), scale, shots, workers=workers)
        report = result["checks"]
        report["revision"] = {"index": str(index), "version": number}
        Path(str(archived) + ".studio.json").write_text(json.dumps(report, indent=1))
        if old:
            previous = old["file"]
            prior = media.probe(previous)["video"]
            current = media.probe(str(archived))["video"]
            common = min(prior["duration"], current["duration"])
            if prior["fps_str"] == current["fps_str"]:
                total = min(prior["frames"] or round(common * current["fps"]), result["frames"])
                picks = sorted({round((total - 1) * p) for p in (0, 0.18, 0.38, 0.59, 0.8, 1)})
                _stills(previous, picks, folder / "comparison", "before")
                _stills(archived, picks, folder / "comparison", "after")
            else:
                _stills(previous, sorted({round(common * prior["fps"] * p) for p in (0, 0.2, 0.4, 0.6, 0.8)}),
                        folder / "comparison", "before")
                _stills(archived, sorted({round(common * current["fps"] * p) for p in (0, 0.2, 0.4, 0.6, 0.8)}),
                        folder / "comparison", "after")
        for stem in Path(result["stems"]).glob("*.wav"):
            _copy(stem, Path(os.path.splitext(out)[0] + "_stems") / stem.name)
        dsp = Path(result["stems"]) / "bus-dsp.json"
        delivered_dsp = Path(os.path.splitext(out)[0] + "_stems") / "bus-dsp.json"
        if dsp.is_file():
            _copy(dsp, delivered_dsp)
        else:
            # Reserved generated metadata must not describe a later bypass render.
            delivered_dsp.unlink(missing_ok=True)
        _copy(archived, out)
        _copy(str(archived) + ".studio.json", out + ".studio.json")
        result.update(file=out, stems=os.path.splitext(out)[0] + "_stems", version=number,
                      revision_dir=str(folder), previous=old["file"] if old else None)
    except BaseException:
        with _records(index) as records:
            next(r for r in records if r["version"] == number)["status"] = "failed"
        raise
    with _records(index) as records:
        next(r for r in records if r["version"] == number).update(status="complete",media_digest=fsutil.sha256_file(archived))
        log = ["# Render changelog", ""]
        for r in sorted(records, key=lambda r: -r["version"]):
            log.append("- v%04d (%s%s) %s" % (r["version"], r["status"], ", draft" if r["draft"] else "", r["notes"]))
        (root / "CHANGELOG.md").write_text("\n".join(log) + "\n")
    return result


def record_status(revision, video, **updates):
    index = Path(revision.get("index", ""))
    if not index.name.endswith(".revisions.json") or not index.is_file():
        return
    video = os.path.abspath(video)
    try:
        initial = json.loads(index.read_text())
    except (OSError, ValueError):
        return
    if not any(row.get("version") == revision.get("version") and video in (row.get("file"), row.get("requested"))
               for row in initial):
        return
    with _records(index) as records:
        for row in records:
            if row["version"] == revision.get("version"):
                row.update(updates)
                break
