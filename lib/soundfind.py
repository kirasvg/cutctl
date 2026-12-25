"""Find a sound by describing it: "a wooden door slamming", "rain on a window", "notification".

Four places are asked, nearest first:
  built in   cutctl's own effects (`cutctl sounds`): whooshes, hits, risers, interface and comedy sounds
  packs      recorded packs on this machine (~/.studio/sounds)
  earshot    922 everyday sounds rendered here from code learned from public-domain recordings. No network.
             Leon Lin's Earshot (MIT, github.com/Leonxlnx/earshot); set up once with `cutctl sounds --setup earshot`
  openverse  5 million openly licensed clips (Freesound, Wikimedia, Jamendo). Only when you ask with --online:
             the words are sent to openverse.org. CC0 and public domain by default; CC BY with --credit, and then
             the credit line is kept beside the file and written out on delivery. Never non-commercial or no-derivatives.

`uisfx` (78 CC0 interface sounds, uisfx.com) can be added as a pack with `cutctl sounds --setup uisfx`.
"""
import base64
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.parse

from . import fsutil, media, samples

HOME = Path(os.environ.get("STUDIO_EARSHOT_HOME", "~/.cutctl/earshot")).expanduser()
COMMIT = "613c86743cc912c1dbbbf7a8c54ac472184b5b05"
EARSHOT = "https://github.com/Leonxlnx/earshot/archive/%s.tar.gz" % COMMIT
UISFX = ("https://registry.npmjs.org/uisfx/-/uisfx-0.4.0.tgz",
         "W891N75C09cvpaNeChP+7BiP0Yp5VSbrIcRgZvzpFUT3o/2DxZqROmUcX50oxeyMnY4Hqxu4jEfjndVUpmheEQ==")
KEYS = Path(os.environ.get("STUDIO_OPENVERSE_KEYS", "~/.cutctl/openverse.json")).expanduser()
API = "https://api.openverse.org/v1/"
HOSTS = ("freesound.org", "wikimedia.org", "jamendo.com")
FREE, CREDITED = ("cc0", "pdm"), ("cc0", "pdm", "by")
BOOK = "sounds.json"
FILLER = set("a an the of in on at to and or with is are for from it its sound sounds effect effects sfx noise audio some one single like very really big small "
             "loud quiet soft hard fast slow short long heavy light deep nice good".split())
SAME = {"slam": "door", "swoosh": "whoosh", "swish": "whoosh", "swooshing": "whoosh", "boom": "impact", "thud": "impact", "bang": "impact", "ding": "bell", "chime": "bell",
        "tap": "click", "press": "click", "clicking": "click", "money": "cash", "kaching": "cash", "camera": "shutter", "photo": "shutter", "typing": "keyboard",
        "applause": "clap", "clapping": "clap", "transition": "whoosh", "buildup": "riser", "build": "riser", "rising": "riser", "raining": "rain", "footsteps": "footstep", "steps": "footstep"}


class Missing(ValueError):
    pass


# ---- setting up
def python():
    return HOME / "venv" / "bin" / "python"


def ready():
    return python().exists() and (HOME / "commit").is_file() and (HOME / "commit").read_text().strip() == COMMIT


def setup(what, say=print):
    if what == "earshot":
        base = next((p for p in map(shutil.which, ("python3.12", "python3.13", "python3.11", "python3.10")) if p), None)
        if not base:
            raise Missing("Earshot needs Python 3.10 to 3.13 beside this one (brew install python@3.12)")
        if shutil.disk_usage(Path.home()).free < 1200 << 20:
            raise Missing("Earshot needs about 400 MB, and the disk is nearly full")
        HOME.mkdir(parents=True, exist_ok=True)
        if not python().exists():
            subprocess.run([base, "-m", "venv", str(HOME / "venv")], check=True)
        say("installing Earshot (about 350 MB, once; it runs offline after this)")
        got = subprocess.run([str(python()), "-m", "pip", "--disable-pip-version-check", "-q", "install", EARSHOT], capture_output=True, text=True)
        if got.returncode:
            raise Missing("Earshot could not be installed: " + got.stderr.strip()[-300:])
        fsutil.atomic_write(HOME / "commit", (COMMIT + "\n").encode())
        return {"status": "ready", "folder": str(HOME)}
    if what == "uisfx":
        home = Path("~/.studio/sounds/uisfx").expanduser()
        if home.exists():
            return {"status": "ready", "folder": str(home)}
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "uisfx.tgz"
            _curl(UISFX[0], file, 20)
            if base64.b64encode(hashlib.sha512(file.read_bytes()).digest()).decode() != UISFX[1]:
                raise Missing("uisfx arrived damaged; run the setup again")
            stage = Path(tmp) / "uisfx"
            stage.mkdir()
            with tarfile.open(file) as tar:
                for m in tar:
                    name = re.fullmatch(r"package/sounds/((?:[\w-]+/)*)([\w-]+\.mp3)", m.name)
                    if m.isfile() and name:
                        out = stage / name.group(1) / name.group(2)
                        out.parent.mkdir(parents=True, exist_ok=True)
                        out.write_bytes(tar.extractfile(m).read())
                    elif m.isfile() and m.name == "package/LICENSE-AUDIO":
                        (stage / "LICENSE").write_bytes(tar.extractfile(m).read())
            (stage / "pack.json").write_text(json.dumps({"license": "CC0-1.0", "source": "https://uisfx.com", "author": "Yuki Capital"}, indent=1))
            home.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(stage), str(home))
        return {"status": "ready", "folder": str(home)}
    raise Missing("--setup takes earshot or uisfx")


# ---- words
def _words(text):
    out = []
    for w in re.findall(r"[a-z0-9]+", str(text).lower()):
        if w not in FILLER and len(w) > 1:
            out.append(SAME.get(w, w))
    return list(dict.fromkeys(out))


def _near(w, bag):
    stem = lambda x: re.sub(r"(ing|ed|es|s|er)$", "", x) if len(x) > 4 else x
    return w in bag or any(stem(w) == stem(b) or len(w) > 4 and difflib.SequenceMatcher(None, w, b).ratio() > .86 for b in bag)


def here(words, top=5):
    """Sounds already on this machine, best first: [{"use", "about", "score"}]. 1.0 means every word was found."""
    from . import sound
    want = _words(words)
    if not want:
        return []
    rows = []
    for name in sound.SFX:
        info = sound.SFX_INFO.get(name, {})
        title, about = _words(name.replace("_", " ")), _words(info.get("about") or "")
        hit = sum(1. if _near(w, title) else .6 if _near(w, about) else 0 for w in want)
        rows.append({"use": {"type": name}, "about": info.get("about"), "license": "made by cutctl", "score": hit / len(want) - .02 * len(title), "from": "built in"})
    for pack in samples.listing():
        for f in pack["files"]:
            title = _words(re.sub(r"[_/\d-]+", " ", re.sub(r"([a-z])([A-Z])", r"\1 \2", f)))
            hit = sum(_near(w, title) for w in want)
            rows.append({"use": {"sample": pack["pack"] + "/" + f}, "about": f, "license": pack["license"], "score": hit / len(want) - .02 * len(title) - .03, "from": pack["pack"]})
    rows = [r for r in rows if r["score"] > .3]
    rows.sort(key=lambda r: -r["score"])
    seen, out = set(), []
    for r in rows:      # several takes of one recording are one answer
        key = re.sub(r"[_-]?\d+$", "", str(list(r["use"].values())[0]))
        if key not in seen:
            seen.add(key)
            out.append(dict(r, score=round(max(0, r["score"]), 2)))
    return out[:top]


# ---- making one with Earshot
def make(words, out, seed=0, sound_id=None, seconds=None):
    """Render the sound to `out` (.wav). Returns what it is, and what Earshot says it could not do."""
    if not ready():
        raise Missing("Earshot isn't set up. Run: cutctl sounds --setup earshot (about 350 MB, once)")
    words = re.sub(r"\s+", " ", str(words)).strip()[:300]
    if not words or words.startswith("-"):
        raise Missing("Say what the sound is, such as: a wooden door closing")
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(python()), "-I", "-m", "earshot", "make", words, "-o", str(out), "--json", "--seed", str(int(seed))]
    cmd += ["--sound", sound_id] if sound_id else []
    cmd += ["--dur", "%g" % seconds] if seconds else []
    got = subprocess.run(cmd, capture_output=True, text=True, timeout=180, env=dict(os.environ, EARSHOT_OFFLINE="1", EARSHOT_THREADS="2"))
    try:
        data = json.loads(got.stdout)
        take = data["takes"][0]
    except (ValueError, LookupError):
        raise Missing("Earshot could not make that: " + (got.stderr.strip() or got.stdout.strip())[-200:])
    lacks = [w for w in data.get("unknown", []) + data.get("not_in_sound", []) if w not in FILLER]
    return {"file": str(out), "is": data["sound"], "also": data.get("also", []), "lacks": lacks, "seconds": take["dur_s"], "lands_s": take.get("peak_s"),
            "seed": int(seed), "from": "earshot", "license": "yours: rendered by Earshot (MIT) from public-domain recordings", "asked": words}


def best(words, folder):
    """The sound to use for these words, without a choice to make: {"use", "seconds", "nearest"}.

    An exact name here wins, then Earshot when it has the thing, then whatever comes nearest, which is said."""
    near = here(words, 1)
    if near and near[0]["score"] >= .9:
        return near[0]
    made = None
    if ready() and _words(words):
        out = Path(folder) / (slug(words) + ".wav")
        with tempfile.TemporaryDirectory() as tmp:
            try:
                made = make(words, Path(tmp) / "x.wav")
            except Missing:
                made = None
            if made and (not made["lacks"] or not near):
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(made["file"], str(out))
                note(out, {k: made[k] for k in ("asked", "is", "seed", "license", "from")})
                return {"use": {"file": str(out)}, "seconds": made["seconds"], "nearest": made["is"].replace("/", ", ").replace("_", " ") if made["lacks"] else None}
    if near:
        return dict(near[0], nearest=str(list(near[0]["use"].values())[0]))
    raise Missing("There is no sound like \"%s\" on this Mac. Describe it with a common word (whoosh, click, bell, door, rain, applause)%s" % (
        str(words)[:60], "" if ready() else ", or run cutctl sounds --setup earshot for 922 everyday sounds"))


# ---- asking Openverse
def _curl(url, out=None, megabytes=30, headers=(), data=None):
    # Secrets travel through stdin, never the command line, where any program could read them.
    cmd = ["curl", "-fsS" if out else "-sS", "-L", "--proto", "=https", "--proto-redir", "=https", "--max-time", "60", "--max-filesize", str(megabytes << 20), "-A", "media-search/1.0", "-K", "-"]
    quote = lambda v: '"%s"' % v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "")
    lines = ["url = " + quote(url)] + ["header = " + quote(h) for h in headers] + (["data = " + quote(data)] if data else [])
    if out:
        lines.append("output = " + quote(str(out)))
    else:
        lines.append('write-out = "\\n%{http_code}"')
    r = subprocess.run(cmd, input="\n".join(lines).encode(), capture_output=True)
    if r.returncode:
        raise Missing("The download failed: " + r.stderr.decode(errors="replace").strip()[-200:])
    if out:
        return None
    body, _, code = r.stdout.decode(errors="replace").rpartition("\n")
    return int(code), body


def _token():
    """A person who registered with Openverse gets more searches. Their keys stay in one private file."""
    if not KEYS.is_file():
        return []
    try:
        k = json.loads(KEYS.read_text())
        code, body = _curl(API + "auth_tokens/token/", headers=["Content-Type: application/x-www-form-urlencoded"],
                           data=urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": k["client_id"], "client_secret": k["client_secret"]}))
        return ["Authorization: Bearer " + json.loads(body)["access_token"]] if code == 200 else []
    except (ValueError, KeyError, Missing):
        return []


def online(words, credit=False, top=8, longest=30.):
    """Openly licensed clips from openverse.org, shortest useful ones first in its own order."""
    allowed = CREDITED if credit else FREE
    q = urllib.parse.urlencode({"q": str(words)[:200], "license": ",".join(allowed), "page_size": 20, "filter_dead": "true"})
    code, body = _curl(API + "audio/?" + q, headers=_token())
    if code == 429:
        raise Missing("Openverse allows 10 searches a day from one network without a key, and they are used up. Search again tomorrow, or register a free key "
                      "yourself (guides/sound.md) and put it in %s" % str(KEYS).replace(str(Path.home()), "~"))
    if code != 200:
        raise Missing("Openverse did not answer (%d). Try again later" % code)
    return pick(json.loads(body).get("results", []), allowed, longest)[:top]


def pick(results, allowed, longest):
    """Only clips whose licence and address were checked here too, whatever the service returned."""
    rows = []
    for r in results:
        licence, url = str(r.get("license")).lower(), str(r.get("url"))
        host = urllib.parse.urlsplit(url).hostname or ""
        seconds = (r.get("duration") or 0) / 1000.
        if licence not in allowed or urllib.parse.urlsplit(url).scheme != "https" or not any(host == h or host.endswith("." + h) for h in HOSTS) or not 0 < seconds <= longest:
            continue
        name = {"cc0": "CC0-1.0", "pdm": "public domain", "by": "CC BY " + str(r.get("license_version") or "")}[licence].strip()
        rows.append({"id": r.get("id"), "title": str(r.get("title"))[:120], "by": str(r.get("creator") or "unknown")[:80], "seconds": round(seconds, 2), "license": name, "license_url": r.get("license_url"),
                     "page": r.get("foreign_landing_url"), "url": url, "source": r.get("source")})
    return rows


def fetch(row, folder, say=None):
    """Download one clip, prove it is sound, and keep where it came from beside it."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / (slug(row["title"]) + "-" + re.sub(r"\W", "", str(row["id"]))[:6] + ".flac")
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "clip"
        _curl(row["url"], raw)
        try:
            info = media.probe(str(raw))
        except SystemExit:
            info = {}
        if not info.get("audio"):
            raise Missing("%s could not be opened as sound" % row["title"])
        # Written fresh, so nothing but the sound itself is kept from the download.
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-map", "0:a:0", "-map_metadata", "-1", "-ar", "48000", "-c:a", "flac", str(Path(tmp) / "x.flac")], check=True)
        shutil.move(str(Path(tmp) / "x.flac"), str(out))
    note(out, {k: row[k] for k in ("title", "by", "license", "license_url", "page", "source")})
    return out


def slug(text):
    return "-".join(re.findall(r"[a-z0-9]+", str(text).lower()))[:48].strip("-") or "sound"


def note(file, facts):
    """Remember where a sound came from, in sounds.json beside it."""
    file = Path(file)
    book = file.parent / BOOK
    try:
        rows = json.loads(book.read_text())
    except (OSError, ValueError):
        rows = {}
    rows[file.name] = facts
    fsutil.atomic_write(book, (json.dumps(rows, indent=1, ensure_ascii=False, sort_keys=True) + "\n").encode())


def credits(E, folder="."):
    """[(line, needed)] for every sound in an edit that says where it came from."""
    A = E.get("audio") or {}
    files = [e.get("file") for e in A.get("sfx", []) if isinstance(e, dict)] + [(A.get("music") or {}).get("file")]
    files += [str(samples.matches(e["sample"])[0][0]) for e in A.get("sfx", []) if isinstance(e, dict) and e.get("sample") and samples.matches(e["sample"])]
    out = []
    for f in dict.fromkeys(x for x in files if x):
        p = Path(os.path.expanduser(f))
        p = p if p.is_absolute() else Path(folder) / p
        try:
            r = json.loads((p.parent / BOOK).read_text()).get(p.name)
        except (OSError, ValueError):
            continue
        if r and r.get("title"):
            out.append(("“%s” by %s, %s (%s). %s" % (r["title"], r["by"], r["license"], r.get("license_url") or "", r.get("page") or ""), str(r["license"]).startswith("CC BY")))
    return out
