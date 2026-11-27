"""Read guides/moves.md: the whole guide, or one move's section."""
import os
import re

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(HERE, "guides", "moves.md")


def _text():
    with open(PATH) as f:
        return f.read()


def moves():
    return re.findall(r"^## (\w+)$", _text(), re.M) + ["refuse"]


def get(move=None):
    t = _text()
    if not move:
        return t
    if move == "refuse":
        m = re.search(r"^## Refuse unless.*?(?=^## |\Z)", t, re.M | re.S)
    else:
        m = re.search(r"^## %s$.*?(?=^## |^---|\Z)" % re.escape(move), t, re.M | re.S)
    return m.group(0).strip() if m else None


def suggest(text):
    """Small advisory phrase matcher derived from the move guide, with evidence.

    Negated phrases are ignored. Sound-specific language extends the guide's resound
    examples; an unrecognised request deliberately yields no suggestion.
    """
    text = str(text).lower().replace("’", "'")
    table = re.findall(r"^\| (.+?) \| `(\w+)` \|$", _text(), re.M)
    found = {}
    def matches(phrase):
        for match in re.finditer(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text):
            prefix = text[max(0, match.start() - 80):match.start()]
            if not re.search(r"\b(?:not|never|don't|do not|isn't|is not)\s+(?:\w+\s+){0,5}$", prefix):
                return True
        return False
    for phrases, move in table:
        evidence = [p.strip() for p in phrases.split(",") if matches(p.strip())]
        if evidence:
            found[move] = evidence
    if re.search(r"\b(?:sound|music|score|drums?|effects?|sfx|cues?|shutters?|pops?)\b", text):
        evidence = [p for p in ("buried", "louder", "sound is thin") if matches(p)]
        if evidence:
            found.setdefault("resound", []).extend(evidence)
    return [{"move": move, "matched_words": list(dict.fromkeys(words)), "advisory": True}
            for move, words in found.items()]
