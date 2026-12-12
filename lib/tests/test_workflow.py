"""Exercise the production workflow through the public CLI."""
import json
from pathlib import Path
import subprocess

from .. import mcp


def run(tmp, check):
    root = Path(tmp) / "workflow"
    root.mkdir()
    edit, brief, concept = (root / (n + ".json") for n in ("edit", "brief", "concept"))
    doc = {"canvas": {"width": 270, "height": 480, "fps": 25}, "platform": "reels", "shots": [
        {"name": "a", "frames": 12, "background": {"color": "#420a58"},
         "layers": [{"type": "caption", "chunks": [{"start": 0, "end": 12,
                                                    "words": [{"w": "Hello", "s": 0, "e": 12}]}]}]},
        {"name": "b", "frames": 12, "background": {"color": "#105845"}}]}

    def save(path, obj):
        path.write_text(json.dumps(obj))

    def run(*args):
        return subprocess.run([mcp.EXE, *map(str, args)], capture_output=True, text=True)

    save(edit, doc)
    out = root / "cut.mp4"
    missing = run("render", edit, "--out", out)
    preview = run("render", edit, "--out", root / "stills", "--stills", 3)
    ok = check("workflow: full render needs the plan, still preview works",
               missing.returncode == 1 and "brief.json" in missing.stderr and not preview.returncode,
               "public render CLI")
    save(brief, {"purpose": "test the workflow", "audience": "editors", "platform": "reels",
                 "tone": "plain", "length_s": 24 / 25, "must_include": [], "never_include": [], "names": []})
    plan = {"spine": "an idea and its callback", "feeling": "clear", "ideas": ["gag"],
            "shots": [{"name": "a", "ideas": ["gag"]}, {"name": "b", "ideas": ["gag"]}]}
    save(concept, plan)
    repeat = run("check", edit)
    plan["shots"][1]["ideas"] = [{"idea": "gag", "callback": True}]
    save(concept, plan)
    first = run("render", edit, "--out", out)
    ok &= check("workflow: repeated idea requires an explicit callback",
                repeat.returncode == 1 and "mark a deliberate callback" in repeat.stdout and not first.returncode,
                "check rejects the repeat, full render accepts the callback")
    doc["shots"][1]["background"]["color"] = "#b71842"
    save(edit, doc)
    second = run("render", edit, "--out", out, "--note", "Updated closing colour")
    if second.returncode:
        check("workflow: revision renders", False, second.stderr[-300:])
        return False
    revised = json.loads(second.stdout)
    pairs = Path(revised["revision_dir"]) / "comparison"
    ok &= check("workflow: archive both revisions with paired stills",
                revised["version"] == 2 and len(list(pairs.glob("*.jpg"))) == 12
                and Path(revised["previous"]).is_file(), "six matched timestamps")
    critic = root / "critic"
    reply = run("critic", out, "--profile", "neutral", "--out", critic)
    moments = json.loads((critic / "report.json").read_text())["review_moments"] if not reply.returncode else []
    delivered = run("deliver", out, "--out", root / "delivery", "--preset", "whatsapp", "--whatsapp-mb", 1)
    ok &= check("workflow: review stills, SRT and delivery size limit",
                len(moments) == 6 and all(Path(m["still"]).is_file() for m in moments)
                and not delivered.returncode and (root / "delivery/whatsapp.mp4").stat().st_size < 1024 ** 2
                and (root / "delivery/captions.srt").read_text() == "1\n00:00:00,000 --> 00:00:00,480\nHello\n",
                "six review moments and a one-cue SRT")
    return ok
