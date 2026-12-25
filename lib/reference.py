"""Fetch a public reference video for `teardown`, so a reel can be studied from its link.

Uses yt-dlp when it is installed; nothing else in cutctl needs it. The file is for measuring only: it stays in
the teardown folder, never becomes a source, and its origin is recorded beside it. No sign-in, cookies or
workarounds: if a site refuses, the answer is no.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import urllib.parse

MAX_MB, MAX_S = 200, 900


def is_link(text):
    return isinstance(text, str) and re.match(r"https?://", text.strip(), re.I) is not None


def fetch(url, folder):
    """Path of the downloaded reference. Raises ValueError with what to do instead when it can't."""
    url = url.strip()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise ValueError("teardown: give an ordinary public http(s) link")
    exe = os.environ.get("STUDIO_YTDLP") or shutil.which("yt-dlp")
    if not exe:
        raise ValueError("teardown: links need yt-dlp (free: brew install yt-dlp). Or save the video yourself and give the file")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(url.encode()).hexdigest()[:12]
    done = [p for p in folder.glob("reference-%s.*" % key) if p.suffix in (".mp4", ".mkv", ".webm", ".mov")]
    if done:
        return str(done[0])
    cmd = [exe, "--ignore-config", "--no-playlist", "--no-cookies", "--no-cookies-from-browser", "--no-progress", "--no-warnings", "--restrict-filenames",
           "--max-filesize", "%dM" % MAX_MB, "--match-filters", "duration <=? %d & !is_live" % MAX_S, "--socket-timeout", "20", "--retries", "2",
           "-f", "bv*[height<=1920][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b", "--merge-output-format", "mp4", "--write-info-json",
           "-o", str(folder / ("reference-%s.%%(ext)s" % key)), "--", url]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise ValueError("teardown: the download took over five minutes; save the video yourself and give the file")
    got = [p for p in folder.glob("reference-%s.*" % key) if p.suffix in (".mp4", ".mkv", ".webm", ".mov")]
    info = {}
    for p in folder.glob("reference-%s*.info.json" % key):
        try:
            raw = json.loads(p.read_text())
            info = {k: raw.get(k) for k in ("title", "uploader", "extractor_key", "duration", "license", "webpage_url")}
        except ValueError:
            pass
        p.unlink()          # it holds signed addresses and more about the page than a teardown needs
    if not got:
        why = next((ln for ln in reversed((r.stderr + r.stdout).strip().splitlines()) if ln.strip()), "no video found")
        raise ValueError("teardown: could not fetch that link (%s). It must be public, under %d minutes and %d MB. "
                         "Or save the video yourself and give the file" % (why.replace("ERROR: ", "")[:220], MAX_S // 60, MAX_MB))
    (folder / ("reference-%s.origin.json" % key)).write_text(json.dumps(dict(
        info, link=url, fetched=time.strftime("%Y-%m-%d"), use="Reference for measuring only. The rights stay with its maker; do not put it in an edit."),
        indent=1, ensure_ascii=False) + "\n")
    return str(got[0])
