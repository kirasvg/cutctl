"""Read the brief and concept beside an edit and report the next production step."""
import hashlib
import json
import math
from pathlib import Path
import re


def paths(edit):
    edit = Path(edit)
    prefix = edit.name[:-len("edit.json")] if edit.name.endswith("edit.json") else ""
    return {kind: edit.with_name(prefix + kind + ".json") for kind in ("brief", "concept")}


def _strings(entries):
    return isinstance(entries, list) and all(isinstance(s, str) and s.strip() for s in entries)


def check(edit_path, edit, require=False):
    errors, notices, docs = [], [], {}
    for kind, path in paths(edit_path).items():
        if not path.is_file():
            (errors if require else notices).append("Create " + str(path))
            continue
        try:
            doc = json.loads(path.read_text())
            if not isinstance(doc, dict):
                raise ValueError("expected an object")
            docs[kind] = doc
        except (OSError, ValueError) as exc:
            errors.append("%s: %s" % (path.name, exc))
    brief = docs.get("brief")
    if brief is not None:
        for key in ("purpose", "audience", "platform", "tone"):
            if not isinstance(brief.get(key), str) or not brief[key].strip():
                errors.append("brief.%s needs nonempty text" % key)
        for key in ("must_include", "never_include", "names"):
            if not _strings(brief.get(key)):
                errors.append("brief.%s needs a list of names or phrases" % key)
        seconds = brief.get("length_s")
        fps = edit["canvas"]["fps"]
        duration = sum(s["frames"] for s in edit["shots"]) / fps
        if type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds <= 0:
            errors.append("brief.length_s must be positive seconds")
        elif abs(seconds - duration) > 1.01 / fps:
            errors.append("brief.length_s is %.2f s and the edit is %.2f s" % (seconds, duration))
        if brief.get("platform") != edit.get("platform", "any"):
            errors.append("brief.platform and edit.platform must match")
    concept = docs.get("concept")
    if concept is not None:
        for key in ("spine", "feeling"):
            if not isinstance(concept.get(key), str) or not concept[key].strip():
                errors.append("concept.%s needs nonempty text" % key)
        ideas = concept.get("ideas")
        planned = concept.get("shots")
        if not _strings(ideas) or not ideas or len({x.casefold() for x in ideas}) != len(ideas):
            errors.append("concept.ideas must list unique, nonempty idea names")
            ideas = []
        if not isinstance(planned, list) or any(not isinstance(s, dict) for s in planned):
            errors.append("concept.shots must contain objects with name and ideas")
            planned = []
        if [s.get("name") for s in planned] != [s["name"] for s in edit["shots"]]:
            errors.append("concept.shots must match the edit shot names in order")
        used, included = set(), set()
        for row in planned:
            uses, includes = row.get("ideas"), row.get("includes", [])
            if not isinstance(uses, list) or not uses or not _strings(includes):
                errors.append("concept shot %r needs ideas and optional include phrases" % row.get("name"))
                continue
            included.update(s.casefold() for s in includes)
            for use in uses:
                name = use if isinstance(use, str) else use.get("idea") if isinstance(use, dict) else None
                callback = isinstance(use, dict) and use.get("callback") is True
                if not isinstance(name, str) or name not in ideas:
                    errors.append("concept shot %r uses unknown idea %r" % (row.get("name"), name))
                elif name in used and not callback:
                    errors.append("idea %r repeats in %s; mark a deliberate callback" % (name, row.get("name")))
                elif name not in used and callback:
                    errors.append("idea %r cannot be a callback before its first use" % name)
                else:
                    used.add(name)
        for unused in sorted(set(ideas) - used):
            errors.append("concept idea %r is unused" % unused)
        if brief:
            if _strings(brief.get("must_include")):
                for phrase in brief["must_include"]:
                    if phrase.casefold() not in included:
                        errors.append("brief requirement %r is missing from concept shot includes" % phrase)
            if _strings(brief.get("never_include")):
                for phrase in brief["never_include"]:
                    if phrase.casefold() in included:
                        errors.append("concept schedules forbidden content %r" % phrase)
    if brief and _strings(brief.get("names")):
        for shot in edit["shots"]:
            for L in shot.get("layers", []):
                text = L.get("text") or " ".join(L.get("words", []))
                for name in brief["names"]:
                    hits = re.findall(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE)
                    # Spelling must match; all-caps and all-lowercase styling are deliberate.
                    if any(hit not in (name, name.upper(), name.lower()) for hit in hits):
                        errors.append("%s: write %r as %r" % (shot["name"], hits[0], name))
    return errors, notices, docs


def digest(path):
    h = hashlib.sha256(Path(path).read_bytes())
    for doc in paths(path).values():
        if doc.is_file():
            h.update(b"\0" + doc.read_bytes())
    return h.hexdigest()


def next_step(edit_path):
    from . import spec

    p = Path(edit_path)
    if p.is_dir():
        p = p / "edit.json"
    if not p.is_file():
        missing = [str(x) for x in paths(p).values() if not x.is_file()]
        if missing:
            return {"step": "plan", "missing": missing}
        return {"step": "edit", "missing": [str(p)]}
    try:
        edit = spec.load(p)
        errors, _, _ = spec.check(edit)
        plan_errors, _, _ = check(p, edit, require=True)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"step": "edit", "missing": [str(exc)]}
    if plan_errors:
        return {"step": "plan", "missing": plan_errors}
    from . import notes as review_notes
    all_notes = review_notes.load(p)
    open_notes = review_notes.open_changes(all_notes)
    keeps = [n["id"] for n in all_notes if review_notes.is_keep(n) and n.get("status") == "open"]
    if open_notes:
        return {"step": "notes", "missing": ["%d open review note(s): run ./studio notes %s" % (len(open_notes), p)]
                + (["keep notes %s: leave those ranges as they are" % keeps] if keeps else []),
                "notes": [{"id": n["id"], "text": n["text"], "frames": n["frames"]} for n in open_notes]}
    waiting = [q for q in review_notes.asks(p) if not q.get("answer")]
    if waiting:
        return {"step": "waiting", "missing": ["waiting on the person: Q%d %s" % (q["id"], q["text"]) for q in waiting]}
    if errors:
        return {"step": "check", "missing": errors}
    state_file = p.with_name("." + p.name + ".revisions.json")
    if state_file.is_file():
        try:
            records = json.loads(state_file.read_text())
            current = next(r for r in reversed(records) if r.get("status") == "complete" and not r.get("draft"))
            if not current.get("draft") and current.get("edit_digest") == digest(p):
                if current.get("critic_report") and Path(current["critic_report"]).is_file():
                    if current.get("critic_verdict") == "FAIL":
                        return {"step": "revise", "missing": ["Resolve the critic failures"], "render": current["file"]}
                    if current.get("delivery") and (Path(current["delivery"]) / "cover.jpg").is_file():
                        return {"step": "done", "missing": [], "delivery": current["delivery"]}
                    return {"step": "deliver", "missing": [], "render": current["file"]}
                return {"step": "critic", "missing": ["Critique the latest render"], "render": current["file"]}
        except (OSError, ValueError, KeyError, IndexError, TypeError, StopIteration):
            pass
    return {"step": "review_stills", "missing": ["Review stills, then render the approved edit"]}
