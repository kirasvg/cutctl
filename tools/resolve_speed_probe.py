#!/usr/bin/env python3
"""Measure how Resolve imports OTIO LinearTimeWarp speed, in a disposable scratch project.

Builds a fixture whose frames carry their own index as black and white cells, writes an
OTIO timeline of retimed clips, imports it as a new timeline, and records each clip's
placement, the source frames Resolve shows (decoded from exported stills) and Resolve's
own OTIO export. Never renders and never edits an existing timeline.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.resolve import _Bridge

FPS = 25
SIZE = (1280, 720)
BITS = 8
SOURCE_FRAMES = 120
# (name, source start, source_range duration, time_scalar)
CLIPS = [("x2", 0, 40, 2.0), ("x0.5", 0, 20, 0.5), ("x1.5", 0, 30, 1.5), ("x1", 10, 10, None)]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def cell(i):
    x = 64 + i * (SIZE[0] - 128) // BITS
    return x, 300, x + 120, 420


def fixture(out):
    frames = out / "frames"
    frames.mkdir()
    for n in range(SOURCE_FRAMES):
        image = Image.new("RGB", SIZE, (128, 128, 128))
        draw = ImageDraw.Draw(image)
        for i in range(BITS):
            draw.rectangle(cell(i), fill=(255, 255, 255) if n >> i & 1 else (0, 0, 0))
        image.save(frames / ("%04d.png" % n))
    clip = out / "speed-fixture.mov"
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-framerate", str(FPS), "-i", str(frames / "%04d.png"),
                    "-c:v", "prores_ks", "-profile:v", "2", "-pix_fmt", "yuv422p10le", str(clip)],
                   check=True, timeout=120)
    return clip


def decode(path):
    with Image.open(path) as image:
        w, h = image.size
        luma = np.asarray(image.convert("L")).astype(float)
    value = 0
    for i in range(BITS):
        x0, y0, x1, y1 = cell(i)
        cx, cy = (x0 + x1) / 2 * w / SIZE[0], (y0 + y1) / 2 * h / SIZE[1]
        patch = luma[int(cy) - 8:int(cy) + 8, int(cx) - 8:int(cx) + 8].mean()
        require(patch < 60 or patch > 195, "Ambiguous cell %d (luma %.0f) in %s" % (i, patch, path.name))
        value |= (patch > 128) << i
    return value


def rt(value):
    return {"OTIO_SCHEMA": "RationalTime.1", "value": value, "rate": FPS}


def timeline(clip_path):
    children = []
    for name, start, duration, scalar in CLIPS:
        effects = [] if scalar is None else [{"OTIO_SCHEMA": "LinearTimeWarp.1", "name": "speed", "effect_name": "LinearTimeWarp",
                                              "metadata": {}, "time_scalar": scalar}]
        children.append({"OTIO_SCHEMA": "Clip.1", "name": name, "enabled": True, "effects": effects, "markers": [], "metadata": {},
                         "source_range": {"OTIO_SCHEMA": "TimeRange.1", "start_time": rt(start), "duration": rt(duration)},
                         "media_reference": {"OTIO_SCHEMA": "ExternalReference.1", "target_url": clip_path.as_uri(), "metadata": {},
                                             "available_range": {"OTIO_SCHEMA": "TimeRange.1", "start_time": rt(0),
                                                                 "duration": rt(SOURCE_FRAMES)}}})
    track = {"OTIO_SCHEMA": "Track.1", "name": "V1", "kind": "Video", "enabled": True, "effects": [], "markers": [],
             "metadata": {}, "source_range": None, "children": children}
    return {"OTIO_SCHEMA": "Timeline.1", "name": "speed probe", "metadata": {}, "global_start_time": None,
            "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "enabled": True, "effects": [], "markers": [],
                       "metadata": {}, "source_range": None, "children": [track]}}


def timecode(frame):
    seconds, offset = divmod(frame, FPS)
    minutes, second = divmod(seconds, 60)
    hour, minute = divmod(minutes, 60)
    return "%02d:%02d:%02d:%02d" % (hour, minute, second, offset)


def probe(resolve, out, otio_path):
    project = resolve.GetProjectManager().GetCurrentProject()
    require(project and re.fullmatch(r"studio-scratch-\d{8}", project.GetName()),
            "Open the disposable studio-scratch-YYYYMMDD project first")
    uid = project.GetUniqueId()
    name = "speed-probe-" + out.name
    existing = {project.GetTimelineByIndex(i).GetName() for i in range(1, project.GetTimelineCount() + 1)}
    require(name not in existing, "Probe timeline already exists")
    pool = project.GetMediaPool()
    imported = pool.ImportTimelineFromFile(str(otio_path), {"timelineName": name, "importSourceClips": True})
    require(imported, "Resolve refused the OTIO import")
    require(project.SetCurrentTimeline(imported), "Could not open the imported probe timeline")
    timeline = project.GetCurrentTimeline()
    require(timeline.GetName() == name, "Current timeline is not the probe")

    def guard():
        current = resolve.GetProjectManager().GetCurrentProject()
        require(current.GetUniqueId() == uid and current.GetCurrentTimeline().GetName() == name,
                "Project or timeline changed during the probe")

    base = timeline.GetStartFrame()
    report = {"project": project.GetName(), "timeline": name, "fps": timeline.GetSetting("timelineFrameRate"),
              "resolution": [timeline.GetSetting("timelineResolutionWidth"), timeline.GetSetting("timelineResolutionHeight")],
              "requested": [dict(zip(("name", "source_start", "source_duration", "time_scalar"), c)) for c in CLIPS],
              "items": []}
    items = timeline.GetItemListInTrack("video", 1) or []
    for item in items:
        guard()
        row = {"name": item.GetName(), "start": item.GetStart() - base, "end": item.GetEnd() - base,
               "duration": item.GetDuration(), "left_offset": item.GetLeftOffset(), "right_offset": item.GetRightOffset()}
        for key in ("Speed", "RetimeProcess"):
            try:
                row[key] = item.GetProperty(key)
            except Exception as error:  # property names differ between Resolve versions
                row[key] = "error: %s" % error
        shown = []
        for k in range(row["duration"]):
            frame = item.GetStart() + k
            guard()
            require(timeline.SetCurrentTimecode(timecode(frame)), "Seek failed")
            still = out / ("%s-%03d.png" % (re.sub(r"[^\w.]", "_", row["name"]), k))
            require(project.ExportCurrentFrameAsStill(str(still)), "Still export failed")
            shown.append(decode(still))
            still.unlink()
        row["source_frames_shown"] = shown
        report["items"].append(row)
    guard()
    exported = out / "resolve-export.otio"
    try:
        report["resolve_otio_export"] = bool(timeline.Export(str(exported), resolve.EXPORT_OTIO))
    except Exception as error:
        report["resolve_otio_export"] = "error: %s" % error
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New output directory")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir()
    clip = fixture(out)
    otio_path = out / "speed-probe.otio"
    otio_path.write_text(json.dumps(timeline(clip), indent=1) + "\n")
    with _Bridge() as resolve:
        report = probe(resolve, out, otio_path)
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
