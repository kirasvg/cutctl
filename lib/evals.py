"""Regression evals: render fixed frames of every example and compare with saved fingerprints.

`./studio eval` re-renders chosen frames of each example (quarter size, raw pixels, no
encoding) and compares their fingerprints with evals/golden.json. A change means a code change
altered the picture: look at the saved frames and either fix the regression or accept it with
`./studio eval --update`. Also runs `check` on every example and the self-test.
"""
import hashlib
import json
import os
import shutil
import tempfile
import time

import numpy as np
from PIL import Image

from . import project, render, spec

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(HERE, "evals", "golden.json")


def _fingerprint(fr):
    # Quantise lightly so harmless float noise doesn't count as a change.
    q = (fr.astype(np.int16) // 4).astype(np.uint8)
    return hashlib.sha1(q.tobytes()).hexdigest()[:16]


def run(update=False, scale=0.25, log=print, selftest=True):
    os.makedirs(os.path.dirname(GOLDEN), exist_ok=True)
    golden = {}
    if os.path.exists(GOLDEN):
        with open(GOLDEN) as f:
            golden = json.load(f)
    out_dir = os.path.join(HERE, "evals", "frames")
    os.makedirs(out_dir, exist_ok=True)
    results, new = {"examples": {}, "changed": [], "skipped": []}, {}
    for name in sorted(os.listdir(os.path.join(HERE, "examples"))):
        if not name.endswith(".edit.json"):
            continue
        path = os.path.join(HERE, "examples", name)
        E = spec.load(path)
        errors, warns, rows = spec.check(E)
        if not errors:
            plan_errors, plan_notes, _ = project.check(path, E, require=True)
            errors.extend(plan_errors)
            warns.extend(plan_notes)
        if errors:
            results["skipped"].append({"example": name, "why": errors[:2]})
            continue
        fps = E["canvas"]["fps"]
        W = int(round(E["canvas"]["width"] * scale / 2)) * 2
        H = int(round(E["canvas"]["height"] * scale / 2)) * 2
        starts, g = [], 0
        for s in E["shots"]:
            starts.append(g)
            g += s["frames"]
        # a frame from the middle of every shot, plus each shot's 3rd frame (entrances, transitions)
        want = sorted({st + s["frames"] // 2 for st, s in zip(starts, E["shots"])} |
                      {st + min(2, s["frames"] - 1) for st, s in zip(starts, E["shots"])})
        tmp = tempfile.mkdtemp(prefix="studio-eval-")
        t0 = time.time()
        prints = {}
        try:
            for k, i, fr in render.stream(E, W, H, starts, list(range(len(E["shots"]))), tmp, None):
                f = starts[k] + i
                if f in want:
                    prints[str(f)] = _fingerprint(fr)
                    Image.fromarray(fr).save(os.path.join(out_dir, "%s_%05d.jpg" % (name.split(".")[0], f)),
                                         quality=85)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        new[name] = prints
        old = golden.get(name, {})
        changed = [f for f, h in prints.items() if old.get(f) and old[f] != h]
        results["examples"][name] = {"frames_checked": len(prints), "warnings": len(warns),
                                     "changed": changed, "seconds": round(time.time() - t0, 1),
                                     "new": not old}
        results["changed"] += ["%s frame %s" % (name, f) for f in changed]
        log("%-28s %2d frames  %s  (%.0fs)" % (name, len(prints),
            "NEW" if not old else ("CHANGED " + ",".join(changed)) if changed else "same", time.time() - t0))
    if update or not golden:
        with open(GOLDEN, "w") as f:
            json.dump(new, f, indent=1, sort_keys=True)
        results["golden"] = "written"
    if not selftest:
        results["selftest"] = "skipped"
        return results
    from . import selftest as suite
    results["selftest"] = "passed" if suite.run() == 0 else "FAILED"
    return results
