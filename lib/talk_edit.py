"""Edit talking footage by its words: fillers, stutters, abandoned starts, retakes and long pauses.

cutctl measures and proposes; the agent (or person) decides; cutctl cuts. A line is one sentence as it was
said once. Lines are kept or dropped whole, so half a sentence from one take is never joined to half from
another. Only fillers, repeated words and long pauses are cut inside a line, and every cut is placed in
silence or at the quietest moment between two words.
"""
import difflib
import json
from pathlib import Path
import re
import unicodedata

import numpy as np

from . import fsutil, media, shorts
from .shorts import HOP, END, json_bytes, path_for, read_json, require, tokens

SCHEMA = "studio.talk-edit/1"
# Sounds that never carry meaning.
FILLERS = {"um", "umm", "uhm", "uh", "uhh", "erm", "er", "hmm", "hm", "mm", "mmm", "mhm", "ehm",
           "अम", "अम्म", "उम", "उम्म", "हम्म", "अं", "उं", "आं", "एं"}
# Words that are often filler and often not. Proposed, never cut unless chosen.
MAYBE = ["you know", "i mean", "sort of", "kind of", "like", "basically", "actually", "literally", "so yeah",
         "matlab", "yaani", "basically", "मतलब", "यानी", "बेसिकली", "एक्चुअली", "एक्चुली", "वो क्या है"]
# Doubling one of these is a stumble. Doubling any other word may be meant ("very very", "धीरे धीरे").
FUNCTION = set("the a an i to and of in is we it so that my you he she they was were are for on with at this but or if as be "
               "have had our your मैं तो के की का में है और से को ये वो यह वह हम आप कि पर ने".split())
KINDS = {"filler": "a sound with no meaning", "stutter": "words said twice in a row; the first copy goes",
         "maybe-filler": "often filler, sometimes meant: read it in the sentence", "repeat": "a doubled word that may be meant"}


def _norm(word):
    """A word without punctuation or case. Vowel signs stay: \\w alone would turn मैं into म."""
    text = unicodedata.normalize("NFC", word).casefold()
    return "".join(ch for ch in text if unicodedata.category(ch)[0] in "LMN")


def _energy(source):
    x = media.audio(str(source), 16000)
    hop = int(16000 * HOP)
    k = len(x) // hop
    require(k > 0, "Source has no decodable audio")
    return 20 * np.log10(np.sqrt((x[:k * hop].reshape(k, hop) ** 2).mean(1)) + 1e-9)


def _load(source, transcript):
    source, transcript = path_for(source), path_for(transcript)
    doc, revision = read_json(transcript)
    require(isinstance(doc, dict) and not doc.get("error") and doc.get("time_base") == "decoded_audio_local",
            "Expected a source-bound Studio transcript (studio transcribe --words)")
    digest = fsutil.sha256_file(source)
    require((doc.get("source") or {}).get("sha256") == digest, "Transcript belongs to another version of " + source.name)
    words = [{"text": s["text"].strip(), "start": float(s["start_s"]), "end": float(s["end_s"]), "conf": s.get("confidence")}
             for s in doc.get("segments", []) if tokens(s.get("text", ""))]
    require(words, "No words in the transcript of " + source.name)
    require(sum(len(w["text"].split()) for w in words) <= 1.3 * len(words),
            "Use a word-level transcript: studio transcribe --words --verbatim")
    require(all(a["start"] <= b["start"] for a, b in zip(words, words[1:])), "Transcript words are out of order")
    return source, words, digest, revision, doc.get("language") or doc.get("whisper_language")


def _lines(words, voiced):
    """Runs of words that make one spoken sentence: [first, last] indices. A sentence ends at its
    punctuation, or at a real silence of 0.7 s when the transcript has none."""
    out, first = [], 0
    for i, w in enumerate(words):
        last = i == len(words) - 1
        gap = None if last else _gap(voiced, words, i)
        if last or END.search(w["text"]) or (gap and gap[1] - gap[0] >= .7) or words[i]["end"] - words[first]["start"] > 25:
            out += _restarts(words, first, i)
            first = i + 1
    return out


def _restarts(words, a, b):
    """Split a run where the speaker begins the same sentence again without a pause."""
    live = [i for i in range(a, b + 1) if _norm(words[i]["text"]) not in FILLERS]
    n = [_norm(words[i]["text"]) for i in live]
    for j in range(3, len(n) - 2):
        if n[j:j + 2] == n[:2] and len(n) - j >= .8 * j and _similar(n[:j], n[j:2 * j + 1]) >= .7:
            return [[a, live[j] - 1]] + _restarts(words, live[j], b)
    return [[a, b]]


def _inner_cuts(words, a, b):
    """Fillers and stumbles inside one line."""
    n = [_norm(w["text"]) for w in words[a:b + 1]]
    cuts, taken = [], set()
    for i, t in enumerate(n):
        if t in FILLERS:
            cuts.append(("filler", i, i, True))
            taken.add(i)
    live = [i for i in range(len(n)) if i not in taken]      # "I, um, I think" is a stutter too
    k = 0
    while k < len(live):
        for size in range(min(6, (len(live) - k) // 2), 0, -1):
            one, two = live[k:k + size], live[k + size:k + 2 * size]
            if [n[i] for i in one] == [n[i] for i in two]:
                sure = size > 1 or n[one[0]] in FUNCTION
                cuts.append(("stutter" if sure else "repeat", one[0], one[-1], sure))
                taken.update(one)
                k += size
                break
        else:
            k += 1
    for phrase in dict.fromkeys(MAYBE):
        parts = phrase.split()
        for i in range(len(n) - len(parts) + 1):
            span = range(i, i + len(parts))
            if n[i:i + len(parts)] == [_norm(p) for p in parts] and not taken & set(span):
                cuts.append(("maybe-filler", i, i + len(parts) - 1, False))
                taken.update(span)
    return [{"kind": k, "words": [a + i, a + j], "text": " ".join(w["text"] for w in words[a + i:a + j + 1]), "cut": sure}
            for k, i, j, sure in sorted(cuts, key=lambda c: c[1])]


def _similar(p, q):
    m = difflib.SequenceMatcher(None, p, q, autojunk=False)
    return m.ratio() if m.real_quick_ratio() > .6 and m.quick_ratio() > .6 else 0.


OPENERS = {"so", "and", "but", "okay", "ok", "well", "तो", "और", "लेकिन", "अच्छा"}


def _abandoned(p, q):
    """Line p stops short and line q starts again with the same words."""
    p, q = (t[1:] if t and t[0] in OPENERS else t for t in (p, q))
    if len(p) < 2 or len(p) >= len(q):
        return False
    head = q[:len(p) + 1]
    same = sum(b.size for b in difflib.SequenceMatcher(None, p, head, autojunk=False).get_matching_blocks())
    return p[0] == q[0] and same >= max(2, .75 * len(p))


def propose(sources, transcripts):
    """Every line, what is wrong inside it, which lines are takes of the same sentence, and a suggested cut."""
    require(len(sources) == len(transcripts) and 1 <= len(sources) <= 12, "Give one transcript per source, 1 to 12 sources")
    files, lines, cuts = [], [], []
    per = []
    for f, (source, transcript) in enumerate(zip(sources, transcripts)):
        source, words, digest, revision, language = _load(source, transcript)
        db = _energy(source)
        voiced = shorts._voiced(source)
        speech = db[:len(voiced)][voiced[:len(db)]]
        files.append({"path": str(source), "sha256": digest, "transcript": str(path_for(transcript)), "transcript_sha256": revision,
                      "language": language, "speech_db": round(float(np.percentile(speech, 70)), 1) if len(speech) else None})
        per.append((words, voiced))
        for a, b in _lines(words, voiced):
            line = {"id": "l%d" % (len(lines) + 1), "file": f, "words": [a, b], "start_s": round(words[a]["start"], 2),
                    "end_s": round(words[b]["end"], 2), "text": " ".join(w["text"] for w in words[a:b + 1])}
            for c in _inner_cuts(words, a, b):
                cuts.append(dict(c, id="c%d" % (len(cuts) + 1), line=line["id"]))
            gaps = [_gap(voiced, words, i) for i in range(a, b)]
            hidden = [w["text"] for i, w in enumerate(words[a:b + 1], a) if _unheard(voiced, words, i)]
            if hidden:
                line["unwritten_speech"] = "more was said around %s than the transcript shows; listen here" % ", ".join('"%s"' % t for t in hidden)
            line["longest_pause_s"] = round(max([g[1] - g[0] for g in gaps if g] or [0]), 2)
            line["confidence"] = shorts._mean(w["conf"] for w in words[a:b + 1])
            line["ends_cleanly"] = bool(END.search(words[b]["text"]))
            lines.append(line)
    clean = []
    for line in lines:
        words = per[line["file"]][0]
        gone = {i for c in cuts if c["line"] == line["id"] and c["cut"] for i in range(c["words"][0], c["words"][1] + 1)}
        clean.append([_norm(words[i]["text"]) for i in range(line["words"][0], line["words"][1] + 1) if i not in gone])
    for line, t in zip(lines, clean):
        line.update(keep=bool(t), why=None if t else "only filler")
    for i, line in enumerate(lines):
        for j in range(i + 1, min(i + 4, len(lines))):
            # Across files only the last thing said in one and the first in the next can be a restart.
            touching = lines[j]["file"] == line["file"] or (j == i + 1 and lines[j]["file"] == line["file"] + 1)
            if line["keep"] and touching and _abandoned(clean[i], clean[j]):
                line.update(keep=False, why="abandoned: starts again in " + lines[j]["id"])
                break
    parent = list(range(len(lines)))

    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i
    for i in range(len(lines)):
        for j in range(i + 1, len(lines)):
            if not (lines[i]["keep"] and lines[j]["keep"]) or min(len(clean[i]), len(clean[j])) < 4:
                continue
            near = lines[i]["file"] != lines[j]["file"] or lines[j]["start_s"] - lines[i]["end_s"] < 120
            if near and _similar(clean[i], clean[j]) >= .72:
                parent[root(j)] = root(i)
    members = {}
    for i in range(len(lines)):
        members.setdefault(root(i), []).append(i)
    groups, previous = [], None
    for m in sorted((m for m in members.values() if len(m) > 1), key=lambda m: m[0]):
        longest = max(len(clean[i]) for i in m)
        takes = []
        for order, i in enumerate(m):
            line = lines[i]
            mine = [c for c in cuts if c["line"] == line["id"]]
            fillers = sum(c["kind"] == "filler" for c in mine)
            stumbles = sum(c["kind"] == "stutter" for c in mine)
            short = len(clean[i]) < .85 * longest or not line["ends_cleanly"]
            score = 100 - 35 * short - 8 * fillers - 8 * stumbles - 12 * max(0, line["longest_pause_s"] - .5) \
                - 40 * (1 - (line["confidence"] or .8)) + 2 * order / len(m)
            takes.append({"line": line["id"], "score": round(float(score), 1), "complete": not short, "fillers": fillers,
                          "stumbles": stumbles, "longest_pause_s": line["longest_pause_s"], "confidence": line["confidence"]})
        best = max(takes, key=lambda t: t["score"])
        if previous is not None:        # nearly equal: stay with the take the last chosen line came from
            index = {ln["id"]: k for k, ln in enumerate(lines)}
            flow = [t for t in takes if best["score"] - t["score"] <= 6 and index[t["line"]] > previous
                    and lines[index[t["line"]]]["file"] == lines[previous]["file"]]
            if flow:
                best = min(flow, key=lambda t: index[t["line"]])
        gid = "g%d" % (len(groups) + 1)
        groups.append({"id": gid, "best": best["line"], "takes": takes})
        for i in m:
            lines[i]["take_of"] = gid
            if lines[i]["id"] == best["line"]:
                previous = i
            else:
                lines[i].update(keep=False, why="another take is better: " + best["line"])
    return {"schema": SCHEMA, "files": files, "lines": lines, "cuts": cuts, "take_groups": groups, "kinds": KINDS,
            "scope": "Suggestions from the transcript and measured pauses. Scores compare completeness, stumbles, pauses and "
                     "transcript confidence, not performance: listen to close takes. Fillers whisper did not write down are not found."}


def _unheard(voiced, words, i):
    """Whether far more is spoken from word i to the next than the word accounts for."""
    w = words[i]
    until = words[i + 1]["start"] if i + 1 < len(words) else min(len(voiced) * HOP, w["end"] + 2)
    spoken = float(voiced[int(w["start"] / HOP):int(until / HOP)].sum()) * HOP
    return spoken > .8 + .11 * len(w["text"])


def _gap(voiced, words, i):
    """The silence between word i and the next: (start, end) seconds, or None when they run together."""
    a, b = words[i], words[i + 1]
    # Whisper stretches a word to the next one, so look from just inside this word to just inside the next.
    lo, hi = a["start"] + .05, b["start"] + max(.12, min(.4, (b["end"] - b["start"]) / 2))
    if hi - lo < .1:
        return None
    return shorts._longest_silence(voiced, (lo + hi) / 2, (hi - lo) / 2 + .01, lo, hi)


def _seam(voiced, db, words, i):
    """Where to cut between word i and word i + 1: (end of the left side, start of the right side)."""
    g = _gap(voiced, words, i)
    if g:
        return g
    lo = int(max((words[i]["start"] + words[i]["end"]) / 2, words[i + 1]["start"] - .12) / HOP)
    hi = max(lo + 1, int((words[i + 1]["start"] + words[i + 1]["end"]) / 2 / HOP))
    t = (lo + int(np.argmin(db[lo:hi])) + .5) * HOP if lo < len(db) else words[i]["end"]
    return t, t


def _choose(plan, choices):
    known, cut_ids = {ln["id"]: ln for ln in plan["lines"]}, {c["id"] for c in plan["cuts"]}
    require(isinstance(choices, dict) and not set(choices) - {"lines", "keep", "drop", "cut", "leave"},
            "Choices take lines (ids in order), keep, drop, cut and leave")
    for key, value in choices.items():
        pool = cut_ids if key in ("cut", "leave") else known
        require(isinstance(value, list) and len(set(value)) == len(value) and all(v in pool for v in value),
                "Unknown or repeated id in " + key)
    require(not set(choices.get("keep", [])) & set(choices.get("drop", [])) and not set(choices.get("cut", [])) & set(choices.get("leave", [])),
            "An id is in two opposite lists")
    if "lines" in choices:
        require(not {"keep", "drop"} & set(choices), "Use lines, or keep and drop, not both")
        order = choices["lines"]
    else:
        order = [ln["id"] for ln in plan["lines"]
                 if (ln["keep"] or ln["id"] in choices.get("keep", [])) and ln["id"] not in choices.get("drop", [])]
    require(order, "Nothing is kept")
    cut = {c["id"] for c in plan["cuts"] if (c["cut"] or c["id"] in choices.get("cut", [])) and c["id"] not in choices.get("leave", [])}
    return order, cut


def spans(plan, choices=None, max_pause=.6, breath=.35, lead=.08, tail=.14):
    """Source ranges to play, in order: (file, start_s, end_s, line id, kept word indices)."""
    order, cut = _choose(plan, choices or {})
    known = {ln["id"]: ln for ln in plan["lines"]}
    data = []
    for f in plan["files"]:
        source, words, digest, revision, _ = _load(f["path"], f["transcript"])
        require(digest == f["sha256"] and revision == f["transcript_sha256"], "A source or transcript changed; propose again")
        data.append((words, shorts._voiced(source), _energy(source)))
    kept = []
    for lid in order:
        ln = known[lid]
        gone = {i for c in plan["cuts"] if c["line"] == lid and c["id"] in cut for i in range(c["words"][0], c["words"][1] + 1)}
        kept += [(ln["file"], i, lid) for i in range(ln["words"][0], ln["words"][1] + 1) if i not in gone]
    require(kept, "Everything was cut")

    def head(f, i):
        words, voiced, db = data[f]
        if i == 0:
            t = shorts._edge(voiced, words[0]["start"], False)
            return max(0., t - lead)
        a, b = _seam(voiced, db, words, i - 1)
        return b - min(lead, (b - a) / 2)

    def foot(f, i, room=tail):
        words, voiced, db = data[f]
        if i == len(words) - 1:
            t = shorts._edge(voiced, words[-1]["end"], True)
            return min(len(voiced) * HOP, t + room)
        a, b = _seam(voiced, db, words, i)
        return a + min(room, (b - a) / 2)
    out, run = [], [kept[0]]
    for (f, i, lid), (g, j, mid) in zip(kept, kept[1:]):
        words, voiced, db = data[f]
        pause = _gap(voiced, words, i) if f == g and j == i + 1 else None
        if f == g and j == i + 1 and not (pause and pause[1] - pause[0] > max_pause):
            run.append((g, j, mid))
            continue
        # A long pause inside or between lines keeps a breath, split across the cut.
        long_pause = f == g and j == i + 1
        out.append((f, head(f, run[0][1]) if not out or not out[-1][5] else out[-1][5], foot(f, i, breath * .6 if long_pause else tail),
                    run[0][2], [k for _, k, _ in run], pause[1] - breath * .4 if long_pause else None))
        run = [(g, j, mid)]
    out.append((run[0][0], head(run[0][0], run[0][1]) if not out or not out[-1][5] else out[-1][5], foot(run[-1][0], run[-1][1]),
                run[0][2], [k for _, k, _ in run], None))
    return [r[:5] for r in out], data, cut, order


def build(plan_path, out, choices_path=None, size=None, fps=None, max_pause=.6, punch_in=0.):
    """Write the cut as a plain edit.json, with its words re-timed and a list of what was removed."""
    plan, plan_sha = read_json(path_for(plan_path))
    require(isinstance(plan, dict) and plan.get("schema") == SCHEMA, "Expected a talk-edit proposal")
    require(.3 <= max_pause <= 3 and 0 <= punch_in <= .25, "max pause is 0.3 to 3 s; punch-in is 0 to 0.25")
    fresh = propose([f["path"] for f in plan["files"]], [f["transcript"] for f in plan["files"]])
    require(fresh == plan, "The proposal was changed or its inputs did; propose again and put decisions in the choices file")
    choices = read_json(path_for(choices_path))[0] if choices_path else {}
    ranges, data, cut, order = spans(plan, choices, max_pause)
    first = media.probe(plan["files"][0]["path"])["video"]
    require(first, "The first source has no picture")
    fps = int(fps or min(60, max(1, round(first["fps"]))))
    W, H = size or ((1080, 1920) if first["height"] > first["width"] else (1920, 1080) if first["width"] > first["height"] else (1080, 1080))
    levels = [f["speech_db"] for f in plan["files"]]
    loudest = max((v for v in levels if v is not None), default=0)
    lines = {ln["id"]: ln for ln in plan["lines"]}
    shots, words_out, clock, names = [], [], 0, {}
    ends = [int(media.probe(f["path"])["duration"] * fps) for f in plan["files"]]
    for k, (f, a, b, lid, kept) in enumerate(ranges):
        lo, hi = int(max(0, a) * fps + 1e-6), min(ends[f], -int(-b * fps // 1))
        if hi - lo < 2:
            continue
        name = "%s %s" % (lid, " ".join(lines[lid]["text"].split()[:4]))
        names[name] = names.get(name, 0) + 1
        gain = 0 if levels[f] is None else round(min(9., loudest - levels[f]), 1)
        shot = {"name": name if names[name] == 1 else "%s (%d)" % (name, names[name]), "source": "take%d" % (f + 1), "in_s": round(lo / fps, 6),
                "frames": hi - lo, "keep_audio": gain if gain >= 1 else True}
        if punch_in and len(shots) % 2:
            shot["fx"] = [{"type": "transform", "zoom": round(1 + punch_in, 4)}]
        for i in kept:
            w = data[f][0][i]
            s, e = max(w["start"], lo / fps), min(w["end"], hi / fps)
            words_out.append({"start_s": round(clock / fps + s - lo / fps, 2), "end_s": round(clock / fps + max(s + .02, e) - lo / fps, 2),
                              "text": w["text"], "confidence": w["conf"]})
        shots.append(shot)
        clock += hi - lo
    edit = {"canvas": {"width": W, "height": H, "fps": fps}, "profile": "talk", "platform": "reels" if H > W else "16:9",
            "sources": {"take%d" % (i + 1): f["path"] for i, f in enumerate(plan["files"]) if any(s["source"] == "take%d" % (i + 1) for s in shots)},
            "shots": shots}
    directory = path_for(out, write=True)
    directory.mkdir(mode=0o700, parents=True)
    fsutil.atomic_write(directory / "talk.edit.json", json_bytes(edit))
    fsutil.atomic_write(directory / "words.json", json_bytes({"language": plan["files"][0]["language"], "time_base": "edit", "segments": words_out}))
    _seed_captions(directory, plan, data)
    original = sum(d["end_s"] - d["start_s"] for d in plan["lines"])
    review = _review(plan, order, cut, ranges, clock / fps, original)
    fsutil.atomic_write(directory / "cuts.md", review.encode())
    receipt = {"schema": SCHEMA, "status": "built", "proposal_sha256": plan_sha, "lines": order, "cuts": sorted(cut, key=lambda c: int(c[1:])),
               "shots": len(shots), "seconds": round(clock / fps, 2), "speech_seconds_before": round(original, 2),
               "edit": str(directory / "talk.edit.json"), "words": str(directory / "words.json"), "review": str(directory / "cuts.md"),
               "human_acceptance": "unverified: listen to every join"}
    fsutil.atomic_write(directory / "receipt.json", json_bytes(receipt))
    return receipt


def _seed_captions(directory, plan, data):
    """Captions would transcribe again; these are the same words."""
    from . import captions
    for f, (words, _, _) in zip(plan["files"], data):
        target = Path(captions._cache_path(str(directory), f["path"], "auto"))
        target.parent.mkdir(exist_ok=True)
        fsutil.atomic_write(target, json.dumps([{"w": w["text"], "start": w["start"], "end": w["end"], "conf": w["conf"]} for w in words],
                                               ensure_ascii=False).encode())


def _review(plan, order, cut, ranges, seconds, before):
    known = {ln["id"]: ln for ln in plan["lines"]}
    out = ["# What was cut", "", "%.1f s of speech became %.1f s in %d pieces. Listen to every join." % (before, seconds, len(ranges)), "", "## Kept, in order", ""]
    for lid in order:
        gone = [c for c in plan["cuts"] if c["line"] == lid and c["id"] in cut]
        out.append("- **%s** %s%s" % (lid, known[lid]["text"], "" if not gone else "  \n  removed: " + ", ".join('"%s"' % c["text"] for c in gone)))
    dropped = [ln for ln in plan["lines"] if ln["id"] not in order]
    if dropped:
        out += ["", "## Dropped lines", ""] + ["- **%s** (%.1f s in %s) %s  \n  %s" % (
            ln["id"], ln["start_s"], Path(plan["files"][ln["file"]]["path"]).name, ln["text"], ln["why"] or "chosen") for ln in dropped]
    odd = [known[i] for i in order if known[i].get("unwritten_speech")]
    if odd:
        out += ["", "## Check by ear", ""] + ["- %s at %.1f s: %s" % (ln["id"], ln["start_s"], ln["unwritten_speech"]) for ln in odd]
    maybe = [c for c in plan["cuts"] if c["id"] not in cut and c["line"] in order]
    if maybe:
        out += ["", "## Left in, worth a look", ""] + ['- %s in %s: "%s" (%s)' % (c["id"], c["line"], c["text"], c["kind"]) for c in maybe]
    return "\n".join(out) + "\n"


def save_plan(sources, transcripts, out):
    report = propose(sources, transcripts)
    target = path_for(out, write=True)
    require(not target.exists(), "Output exists; choose a fresh path")
    fsutil.atomic_write(target, json_bytes(report))
    return dict(report, status="planned", file=str(target))
