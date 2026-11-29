#!/usr/bin/env python3
"""Measure Resolve placement using generated media in new scratch timelines."""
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

SOURCE_SIZE = (1280, 720)
SWEEPS = {
    "Pan": ((-48, -24, 24, 48), "center_x"),
    "Tilt": ((-48, -24, 24, 48), "center_y"),
    "AnchorPointX": ((-32, -16, 16, 32), "center_x"),
    "AnchorPointY": ((-32, -16, 16, 32), "center_y"),
    "CropLeft": ((8, 24, 48), "left"),
    "CropRight": ((8, 24, 48), "right"),
    "CropTop": ((8, 24, 48), "top"),
    "CropBottom": ((8, 24, 48), "bottom"),
    "ZoomX": ((0.8, 0.9, 1.1, 1.2), "span_x"),
    "ZoomY": ((0.8, 0.9, 1.1, 1.2), "span_y"),
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def fixture(out):
    image = Image.new("RGB", SOURCE_SIZE, (105, 105, 105))
    draw = ImageDraw.Draw(image)
    draw.rectangle((300, 160, 344, 204), fill=(230, 25, 30))
    draw.rectangle((936, 516, 980, 560), fill=(10, 216, 228))
    still = out / "fixture.png"
    image.save(still)
    clip = out / "fixture.mov"
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-loop", "1",
                    "-framerate", "25", "-i", str(still), "-t", "2",
                    "-c:v", "prores_ks", "-profile:v", "2", "-pix_fmt", "yuv422p10le",
                    str(clip)], check=True, timeout=30)
    return clip


def measures(path, size):
    with Image.open(path) as image:
        require(image.size == size, f"Still dimensions {image.size} differ from {size}")
        red, green, blue = np.asarray(image.convert("RGB")).transpose(2, 0, 1).astype(int)
    points = []
    for mask in ((red > 150) & (green < 90) & (blue < 100),
                 (red < 85) & (green > 140) & (blue > 140)):
        y, x = np.nonzero(mask)
        require(len(x) >= 16, "Fixture markers are missing in the composited still")
        points.append((float(x.mean()), float(y.mean())))
    (x0, y0), (x1, y1) = points
    y, x = np.nonzero((red > 65) & (green > 65) & (blue > 65))
    require(len(x) > 0, "Fixture edges are missing")
    return dict(center_x=(x0+x1)/2, center_y=(y0+y1)/2,
                span_x=x1-x0, span_y=y1-y0, left=int(x.min()), right=int(x.max()),
                top=int(y.min()), bottom=int(y.max()))


def fit(rows, baseline):
    points = [(r["requested"] - baseline["requested"], r["pixels"] - baseline["pixels"])
              for r in rows if r["accepted"] and isinstance(r.get("readback"), (int, float))
              and abs(r["readback"] - r["requested"]) < 0.0001 and "pixels" in r]
    if not isinstance(baseline.get("readback"), (int, float)) or abs(baseline["readback"] - baseline["requested"]) >= 0.0001:
        return {"status": "neutral readback differs"}
    if len(points) < 3:
        return {"status": "insufficient readback or visual evidence"}
    x, y = np.asarray(points).T
    if np.max(np.abs(y)) < 1:
        return {"status": "no visible change"}
    slope = float(np.dot(x, y) / np.dot(x, x))
    residual = float(np.max(np.abs(y - slope*x)))
    return {"status": "linear within one pixel" if residual <= 1 else "nonlinear or clipped",
            "pixels_per_property_unit": slope, "max_residual_px": residual,
            "samples_used": len(points)}


def timecode(frame):
    seconds, offset = divmod(frame, 25)
    minutes, second = divmod(seconds, 60)
    hour, minute = divmod(minutes, 60)
    return f"{hour:02}:{minute:02}:{second:02}:{offset:02}"


def scratch_project(manager, expected_uid):
    project = manager.GetCurrentProject()
    require(project and re.fullmatch(r"studio-scratch-\d{8}", project.GetName())
            and project.GetUniqueId() == expected_uid, "Expected disposable Resolve project is not open")
    return project


def probe_timeline(manager, project, pool, media, out, size, uid):
    def check_context():
        active = scratch_project(manager, uid).GetCurrentTimeline()
        require(active and active.GetUniqueId() == timeline_uid,
                "Current timeline changed during the probe")

    name = f"unit-probe-{out.parent.parent.name}-{out.parent.name}-{out.name}"
    existing = {project.GetTimelineByIndex(i).GetName() for i in range(1, project.GetTimelineCount()+1)}
    require(name not in existing, "Probe timeline already exists")
    scratch_project(manager, uid)
    timeline = pool.CreateEmptyTimeline(name)
    require(timeline and project.SetCurrentTimeline(timeline), "Could not open a new probe timeline")
    timeline_uid = timeline.GetUniqueId()
    require(bool(timeline_uid), "Missing scratch timeline identity")
    width, height = size
    settings = {"useCustomSettings": "1", "timelineUseVerticalResolution": "1" if height > width else "0",
                "timelineResolutionWidth": str(width), "timelineResolutionHeight": str(height),
                "timelineFrameRate": "25"}
    for key, value in settings.items():
        check_context()
        if str(timeline.GetSetting(key)) != value:
            ok = timeline.SetSetting(key, value)
            # Resolve 21.2 refuses timelineUseVerticalResolution via script; the
            # width/height readback below is the real check (Claude host run 2026-11-28).
            require(ok or key == "timelineUseVerticalResolution", f"Could not set timeline {key}")
    for key in ("timelineFrameRate", "timelineResolutionWidth", "timelineResolutionHeight"):
        require(float(timeline.GetSetting(key)) == float(settings[key]), f"Timeline readback differs for {key}")

    def clip_at(frame):
        check_context()
        items = pool.AppendToTimeline([{"mediaPoolItem": media, "startFrame": 0, "endFrame": 19,
                                        "recordFrame": frame, "trackIndex": 1, "mediaType": 1}])
        require(items and len(items) == 1 and items[0].GetStart() == frame,
                "Unexpected fixture clip placement")
        return items[0]

    def seek(item, frame):
        check_context()
        requested = timecode(frame)
        require(timeline.SetCurrentTimecode(requested) and timeline.GetCurrentTimecode() == requested,
                "Resolve did not seek to the requested fixture frame")
        active_item = timeline.GetCurrentVideoItem()
        require(active_item and active_item.GetUniqueId() == item.GetUniqueId(),
                "The probe playhead is outside the requested fixture clip")

    base_frame = timeline.GetStartFrame()
    cursor = base_frame
    result = {"timeline": name, "timeline_size": size, "source_size": SOURCE_SIZE, "sweeps": {}}
    for kind, (values, measure) in SWEEPS.items():
        neutral = 1 if kind.startswith("Zoom") else 0
        rows = []
        for value in (neutral, *values):
            item = clip_at(cursor)
            check_context()
            require(item.SetProperty("ZoomGang", False), "Could not unlink zoom axes")
            # Leave headroom around the source edges so translated/cropped edges are measurable.
            zoom = 0.85 if kind.startswith("Anchor") else 0.72
            if not kind.startswith("Zoom"):
                require(item.SetProperty("ZoomX", zoom) and item.SetProperty("ZoomY", zoom),
                        "Could not set fixture zoom")
            accepted = bool(item.SetProperty(kind, value)) if value != neutral else True
            readback = item.GetProperty(kind)
            seek(item, cursor+5)
            filename = f"{kind}-{len(rows)}.png"
            check_context()
            require(project.ExportCurrentFrameAsStill(str(out / filename)), "Still export failed")
            try:
                row = {"pixels": measures(out/filename, size)[measure]}
            except RuntimeError as error:
                row = {"measurement_error": str(error)}
            rows.append(dict(row, requested=value, accepted=accepted, readback=readback, still=filename))
            cursor += 25
        baseline = rows[0]
        result["sweeps"][kind] = {"measure": measure, "samples": rows,
                                 "fit": fit(rows[1:], baseline) if "pixels" in baseline else
                                 {"status": "missing baseline"}}

    item = clip_at(cursor)
    check_context()
    old_duration = item.GetDuration()
    speed = bool(item.SetProperty("Speed", 200))
    speed_readback = item.GetProperty("Speed")
    new_duration = item.GetDuration()
    check_context()
    before_fusion = item.GetFusionCompCount()
    comp = item.AddFusionComp()
    after_fusion = item.GetFusionCompCount()
    title_base = clip_at(cursor+25)
    seek(title_base, cursor+30)
    check_context()
    title = timeline.InsertFusionTitleIntoTimeline("Text+")
    title_comp = title.GetFusionCompCount() if title else None
    result["additional"] = {
        "speed": {"status": "partial" if speed else "not scriptable via tested property",
                  "accepted": speed, "readback": speed_readback, "before_frames": old_duration,
                  "after_frames": new_duration},
        "fusion_comp": {"status": "scriptable" if comp and after_fusion == before_fusion+1 else
                        "partial" if comp else "not scriptable via tested API", "before": before_fusion,
                        "after": after_fusion},
        "text_plus": {"status": "scriptable" if title and title_comp else
                      "partial" if title else "not scriptable via tested template",
                      "inserted": bool(title), "comp_count": title_comp},
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True, help="Exact ID from the open scratch project")
    parser.add_argument("--out", required=True, type=Path, help="New output directory")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir()
    clip = fixture(out)
    for size in ((1920, 1080), (1080, 1920)):
        folder = out / f"{size[0]}x{size[1]}"
        folder.mkdir()
        # Each aspect ratio has its own bridge deadline.
        with _Bridge() as resolve:
            manager = resolve.GetProjectManager()
            project = scratch_project(manager, args.project_id)
            pool = project.GetMediaPool()
            media = pool.ImportMedia([str(clip)])
            require(media and len(media) == 1, "Could not import the generated ProRes fixture")
            report = probe_timeline(manager, project, pool, media[0], folder, size, args.project_id)
            (folder / "report.json").write_text(json.dumps(report, indent=2)+"\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
