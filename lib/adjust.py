"""One look across several shots.

  "adjust": [
    {"shots": "all", "fx": [{"type": "grade", "warm": 0.03}]},
    {"from": "arrival", "to": "sunset", "except": ["title"], "post": [{"type": "film_grain", "amount": 0.03}]}
  ]

Each entry's effects run after a shot's own `fx` (or `post`), in list order, so one line changes every shot and
taking the line out puts them all back. Moves inside an effect are timed within each shot.
"""
import copy

KEYS = {"shots", "from", "to", "except", "fx", "post", "note", "off"}


def _picked(row, names):
    if "from" in row or "to" in row:
        a = names.index(row["from"]) if "from" in row else 0
        b = names.index(row["to"]) if "to" in row else len(names) - 1
        chosen = names[a:b + 1]
    else:
        chosen = names if row.get("shots", "all") == "all" else row["shots"]
    return [n for n in chosen if n not in (row.get("except") or [])]


def _problem(row, names):
    if not isinstance(row, dict) or set(row) - KEYS:
        return "takes " + ", ".join(sorted(KEYS))
    if "shots" in row and ("from" in row or "to" in row):
        return "choose shots, or from and to, not both"
    listed = row.get("shots", "all")
    if listed != "all" and not (isinstance(listed, list) and listed and all(isinstance(n, str) for n in listed)):
        return 'shots is "all" or a list of shot names'
    if not isinstance(row.get("except", []), list):
        return "except is a list of shot names"
    named = ([] if listed == "all" else listed) + row.get("except", []) + [row[k] for k in ("from", "to") if k in row]
    for n in named:
        if n not in names:
            return "there is no shot called %r; the shots are %s" % (n, ", ".join(names))
    if "from" in row and "to" in row and names.index(row["from"]) > names.index(row["to"]):
        return "from comes after to"
    if not any(row.get(k) for k in ("fx", "post")):
        return "needs fx or post: a list of effects"
    for k in ("fx", "post"):
        if not isinstance(row.get(k, []), list) or not all(isinstance(e, dict) for e in row.get(k, [])):
            return k + " is a list of effects"
    if not _picked(row, names):
        return "covers no shots"
    return None


def _names(E):
    return [s.get("name") for s in E.get("shots", []) if isinstance(s, dict)]


def expand(E):
    rows, names = E.get("adjust"), _names(E)
    if not isinstance(rows, list):
        return
    by_name = {s.get("name"): s for s in E.get("shots", [])}
    for row in rows:
        if _problem(row, names) or row.get("off"):
            continue            # check() says why
        for n in _picked(row, names):
            for stage in ("fx", "post"):
                if row.get(stage) and isinstance(by_name[n].get(stage, []), list):
                    extra = [{k: v for k, v in e.items() if k != "id"} for e in copy.deepcopy(row[stage])]
                    by_name[n][stage] = by_name[n].get(stage, []) + extra


def check(E, err):
    rows = E.get("adjust")
    if rows is None:
        return
    if not isinstance(rows, list):
        err("adjust is a list; each entry has shots (or from/to) and fx or post")
        return
    for k, row in enumerate(rows):
        problem = _problem(row, _names(E))
        if problem:
            err("adjust %d: %s" % (k + 1, problem))


def schema(effects):
    names = {"type": "array", "items": {"type": "string"}}
    return {"type": "array", "description": "effects shared by several shots, after each shot's own",
            "items": {"type": "object", "additionalProperties": False, "properties": {
                "shots": {"oneOf": [{"const": "all"}, dict(names, minItems=1)]}, "from": {"type": "string"},
                "to": {"type": "string"}, "except": names, "fx": effects, "post": effects,
                "note": {"type": "string"}, "off": {"type": "boolean", "description": "keep the entry but don't use it"}}}}
