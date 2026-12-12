"""Small fixtures with known pixel, frame and sample positions."""
import os
import subprocess

import numpy as np
from PIL import Image, ImageDraw

from ..ease import Ctx
from .. import cards, emoji, footage, layers, matte, platforms, recipes, render, song, sound, spec


def run(tmp, check):
    w, h, fps = 32, 24, 10
    rng = np.random.RandomState(17)
    pattern = rng.randint(0, 256, (6, h, w, 3), dtype=np.uint8)
    video = os.path.join(tmp, "pixel-pattern.mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "%dx%d" % (w, h), "-r", str(fps), "-i", "-", "-f", "lavfi",
                    "-i", "sine=frequency=440:sample_rate=48000", "-c:v", "ffv1",
                    "-c:a", "pcm_s16le", "-shortest", video], input=pattern.tobytes(), check=True)
    decoded = np.stack(list(render._decode(video, {"frames": 6}, w, h, fps)))
    reverse = np.stack(list(render._decode(video, {"frames": 6, "reverse": True}, w, h, fps)))
    stutter = np.stack(list(render._decode(video, {"frames": 4, "_source_frames": [3, 3, 5, 1]}, w, h, fps)))
    ramp = footage.selection({"frames": 4, "speed": {"from": 1, "to": 3}}, fps, 0, None)
    ok = check("footage: reverse and stutter use exact samples",
               np.array_equal(decoded, pattern) and np.array_equal(reverse, decoded[::-1])
               and np.array_equal(stutter, decoded[[3, 3, 5, 1]]) and ramp == [0, 1, 2, 5],
               "lossless six-frame source")
    sequence = os.path.join(tmp, "px-%04d.png")
    for index, frame in enumerate(pattern[:3], 1):
        Image.fromarray(frame).save(sequence % index)
    selected = np.stack(list(render._decode(sequence, {"frames": 3, "_source_frames": [2, 0, 2]}, w, h, fps)))
    ok &= check("footage: numbered image sequence samples exact frames",
                np.array_equal(selected, pattern[[2, 0, 2]]), "frame list [2, 0, 2]")
    averaged = np.stack(list(render._decode(video, {"frames": 2, "_source_frames": [[0, 1], 2]}, w, h, fps)))
    mean = np.round((pattern[0].astype(np.float32) + pattern[1]) / 2)
    ok &= check("footage: a list inside frames averages those samples",
                np.abs(averaged[0].astype(np.float32) - mean).max() <= 1 and np.array_equal(averaged[1], pattern[2]),
                "[[0, 1], 2]")
    from ..ease import val as _val
    wave = [_val({"base": 1, "wave": 2, "period": 4}, Ctx(i, 8, i, fps, None, w, h, 1)) for i in range(4)]
    pair = _val({"from": [0, 1], "to": [1, 3], "over": 2}, Ctx(1, 3, 1, fps, None, w, h, 1))
    ok &= check("values: wave sways around its base; from/to moves a pair", pair == [0.5, 2.0] and np.allclose(wave, [1, 3, 1, -1], atol=1e-9), str(wave))
    mirrored = footage.layout(pattern[0], mirror="left")
    ok &= check("footage: mirror symmetric and preserves left half",
                np.array_equal(mirrored, mirrored[:, ::-1]) and np.array_equal(mirrored[:, :w//2], pattern[0, :, :w//2]),
                "pixel comparison")

    photo = os.path.join(tmp, "red.png")
    Image.new("RGB", (15, 9), (255, 0, 0)).save(photo)
    shot = {"name": "panel", "frames": 4, "layers": [
        {"type": "panel", "source": "photo", "box": [0.25, 0.25, 0.5, 0.5], "fx": [{"type": "invert"}]}]}
    edit = {"canvas": {"width": w, "height": h, "fps": fps}, "shots": [shot], "seed": 1,
            "_beat": None, "sources": {"photo": photo, "video": video}}
    actual = next(render.shot_frames(shot, edit, w, h, 0, tmp))
    expected = np.zeros((h, w, 3), dtype=np.uint8)
    expected[6:18, 8:24] = [0, 255, 255]
    ok &= check("footage: graded photo panel lands on exact pixel box",
                np.array_equal(actual, expected), "x=8:24, y=6:18")

    turned = dict(shot, layers=[{"type": "panel", "source": "photo", "box": [0.25, 0.25, 0.5, 0.5], "rotate": 90}])
    image = next(render.shot_frames(turned, edit, w, h, 0, tmp))
    ok &= check("panels: rotate 90 turns the box about its centre",
                image[5, 16, 0] > 200 and image[12, 6].max() == 0 and image[12, 23].max() == 0
                and image[19, 16, 0] > 200, "16x12 box becomes 12x16 at the same centre")
    framed = dict(shot, layers=[{"type": "panel", "source": "photo", "box": [0.25, 0.25, 0.5, 0.5],
                                 "frame": {"color": "#00ff00", "width": 0.0625, "bottom": 0.125},
                                 "offset": [0.0, -0.1]}])
    image = next(render.shot_frames(framed, edit, w, h, 0, tmp))
    ok &= check("panels: a print frame grows around the box and offset moves it",
                np.array_equal(image[10, 7], [0, 255, 0]) and image[10, 16, 0] > 200
                and np.array_equal(image[19, 16], [0, 255, 0]) and image[23, 16].max() == 0,
                "2 px border, 4 px chin, shifted up 2 px")
    half = np.zeros((h, w, 3), np.uint8)
    half[:, :w // 2] = 255
    halves = os.path.join(tmp, "halves.png")
    Image.fromarray(half).save(halves)
    edit["sources"]["halves"] = halves
    rolled = dict(shot, layers=[{"type": "panel", "source": "halves", "box": [0, 0, 1, 1], "scroll": [0.25, 0]}])
    image = next(render.shot_frames(rolled, edit, w, h, 0, tmp))
    ok &= check("panels: scroll slides the picture inside its box and wraps",
                image[12, 2].max() == 0 and image[12, 10].min() == 255 and image[12, 26].max() == 0,
                "white half moved 8 px right")
    edit["audio"] = {"clips": [{"source": "video", "shot": "panel", "frame": 1, "in_s": 0.1,
                               "dur_s": 0.1, "fade_s": 0}]}
    loc = sound.build(edit, [shot])["location"]
    a, b = sound.SR // 10, sound.SR // 5
    ok &= check("audio: location clip starts and ends on requested frames",
                not np.any(loc[:a]) and np.any(loc[a:b]) and not np.any(loc[b:]),
                "one frame of audio from another source")
    mask = Image.new("L", (120, 120))
    draw = ImageDraw.Draw(mask)
    draw.ellipse((20, 20, 100, 100), fill=56)
    draw.ellipse((30, 30, 90, 90), fill=255)
    draw.rectangle((7, 7, 14, 14), fill=255)
    fixed, raw = matte.clean(mask)
    after = matte.inspect(fixed)
    ok &= check("matte: remove a planted halo and disconnected blob",
                raw["halo"] > 0.01 and raw["blobs"] > 0.001 and fixed.getpixel((10, 10)) == 0
                and fixed.getpixel((22, 60)) == 0 and fixed.getpixel((60, 60)) == 255
                and after["halo"] < 0.001 and after["blobs"] == 0,
                "planted halo and island flagged before cleanup")
    from ..ease import Ctx as _Ctx
    lc = _Ctx(5, 10, 5, 25, None, 540, 960, 1)
    hollow, _ = layers.DRAW["text"]({"type": "text", "text": "I", "size": 0.3, "font": "anton", "color": "#ffffff00",
                                     "stroke": 0.02, "stroke_color": "#ff0000"}, lc)
    glass, _ = layers.DRAW["rect"]({"type": "rect", "size": [0.1, 0.1], "color": "#000000aa"}, lc)
    hollow = np.asarray(hollow)
    ok &= check("layers: #rrggbbaa alpha gives outlined text and translucent plates",
                hollow[hollow.shape[0] // 2, hollow.shape[1] // 2, 3] == 0 and hollow[..., 3].max() == 255
                and np.asarray(glass)[2, 2, 3] == 170, "hollow letter centre, 67% plate")
    group = Image.new("L", (300, 200))
    for x in (50, 150, 250):
        ImageDraw.Draw(group).ellipse((x - 35, 30, x + 35, 170), fill=255)
    kept, _ = matte.clean(group)
    ok &= check("matte: cleanup keeps every person in a group of three",
                all(kept.getpixel((x, 100)) > 128 for x in (50, 150, 250)), "three equal shapes")
    mask.save(os.path.join(tmp, "shape-0001.png"))
    sticker = {"name": "sticker", "frames": 1, "source": "photo", "cutout": True,
               "background": {"color": "#0000ff"}, "matte": {"file": os.path.join(tmp, "shape-%04d.png")},
               "layers": [{"type": "sticker", "width": 0.08}]}
    image = next(render.shot_frames(sticker, edit, 120, 120, 0, tmp))
    ok &= check("matte: sticker puts a white rim over the plate and preserves the subject",
                np.array_equal(image[60, 60], [255, 0, 0])
                and np.array_equal(image[0, 0], [0, 0, 255]) and image[60, 24].min() > 150,
                "red subject, white rim, blue plate")
    moved = {"name": "moved", "frames": 1, "source": "photo", "cutout": True,
             "background": {"color": "#0000ff"}, "matte": {"file": os.path.join(tmp, "shape-%04d.png")},
             "subject": {"offset": [0.25, 0], "scale": 0.5, "pivot": [0.5, 0.5]}}
    image = next(render.shot_frames(moved, edit, 120, 120, 0, tmp))
    ok &= check("matte: subject scales about its pivot and moves with its matte",
                np.array_equal(image[60, 90], [255, 0, 0]) and np.array_equal(image[60, 60], [0, 0, 255])
                and np.array_equal(image[60, 112], [0, 0, 255]), "half size, 30 px right")
    title = {"type": "text", "text": "PEAK", "font": "anton", "fit": 0.96,
             "in": {"type": "pop", "frames": 10}, "shadow": {"offset": [0.01, 0.01]}}
    placement = [layers.animated_text_bounds(title, Ctx(i, 30, i, 25, None, 270, 480, 1)) for i in range(20)]
    spec_edit = {"canvas": {"width": 270, "height": 480, "fps": 25}, "_beat": None, "sources": {}, "seed": 1,
                 "shots": [{"name": "peak", "frames": 30, "background": {}, "layers": [title]}]}
    errors, warnings, _ = spec.check(spec_edit)
    ok &= check("text: detect PEAK bounce overshoot while resting glyphs fit",
                not errors and any("during entrance" in w for w in warnings)
                and 0 <= placement[-1][0] < placement[-1][2] <= 270
                and any(b[0] < 0 or b[2] > 270 for b in placement),
                "centred title fits at rest")
    w, h, fps = 270, 480, 25
    zones = platforms.zones("any")
    safe = tuple(round(v) for v in (w * zones["left"], h * zones["top"],
                                    w * (1 - zones["right"]), h * (1 - zones["bottom"])))
    unsafe = []
    for name, (_, params, _) in cards.CARDS.items():
        options = {"text": "STUDIO", "subtitle": "Sample edition"} if "text" in params else {}
        if name == "polaroid_stack":
            options.update(source="photo", second_source="photo")
        recipe = {"name": name, "recipe": name, "recipe_params": options, "frames": 75}
        recipes.expand(recipe, fps, None)
        for L in recipe["layers"]:
            if L["type"] == "panel":
                boxes = [footage.panel_box(L["box"], w, h)]
            else:
                boxes = [layers.animated_text_bounds(L, Ctx(i, 75, i, fps, None, w, h, 1))
                         for i in [*range(10), 26, 52, 74]]
            if any(b and (b[0] < safe[0] or b[1] < safe[1] or b[2] > safe[2] or b[3] > safe[3]) for b in boxes):
                unsafe.append(name)
    ok &= check("cards: every default recipe stays in the shared vertical safe zone",
                not unsafe, str(unsafe) if unsafe else "%d recipes" % len(cards.CARDS))
    if emoji.available():
        title = {"type": "text", "font": "inter", "text": "Hi 👩🏽‍🎤 🇮🇳 ❤️", "fit": 0.68}
        spr, _ = layers._text(title, Ctx(0, 30, 0, fps, None, w, h, 1))
        rgb = np.asarray(spr)
        colored = (np.ptp(rgb[..., :3], axis=2) > 32) & (rgb[..., 3] > 128)
        ok &= check("text: mixed emoji has coloured glyph pixels", colored.sum() > 30 and spr.width < 200,
                    "includes ZWJ, skin tone and flag runs")
    sr, fps = 1000, 25
    source = np.repeat(np.repeat([[0.1], [0.2], [0.55], [0.9]], 2 * sr, axis=0), 2, axis=1)
    dest = np.zeros((4 * sr, 2), dtype=np.float32)
    config = {"splices": [{"at_bar": 0, "in_bar": 0, "out_bar": 1},
                          {"at_bar": 1, "in_bar": 3, "out_bar": 4}],
              "crossfade_s": 0.024, "silence": [[75, 80]]}
    song.splice(source, dest, config, fps, 120, sr)
    splice = np.flatnonzero(dest[:, 0] > 0.5)[0]
    ok &= check("song: crossfaded music splice and dropout land on expected frames",
                abs(splice - 2 * sr) <= sr / fps and np.all(dest[3000:3200] == 0)
                and dest[1100, 0] < 0.11 and dest[2500, 0] > 0.89,
                "bar 1 at %.3f s" % (splice / sr))
    ok &= _parallel(tmp, check)
    return ok


def _parallel(tmp, check):
    """Parallel runs of shots must give the same frames as one process, and split only at
    hard cuts (a transition needs the previous shot underneath)."""
    from .. import render as R
    shots = []
    for k, color in enumerate(["#202040", "#402020", "#204020", "#404020", "#204040", "#402040"]):
        s = {"name": "s%d" % k, "frames": 14, "background": {"gradient": [color, "#000000"]},
             "layers": [{"type": "text", "text": "SHOT %d" % k, "size": 0.2, "at": [0.5, 0.5], "color": "#ffffff",
                         "in": {"type": "pop", "frames": 4}}],
             "post": [{"type": "shake", "amount": 0.02, "decay": 3}]}
        if k in (2, 4):
            s["transition"] = {"type": "dissolve", "frames": 5}
        shots.append(s)
    E = {"canvas": {"width": 96, "height": 160, "fps": 25}, "seed": 4, "_beat": None, "shots": shots,
         "audio": {"sfx": [{"type": "pop", "shot": "s1", "frame": 0}]}}
    split = R._chunks(shots, 0, len(shots), 3)
    starts_ok = all(not shots[c[0]].get("transition") for c in split[1:])
    a, b = [], []
    R.run(dict(E), os.path.join(tmp, "serial.mp4"), workers=1, _prints=a, log=None)
    res = R.run(dict(E), os.path.join(tmp, "parallel.mp4"), workers=3, _prints=b, log=None)
    dur = [float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p],
                                capture_output=True, text=True).stdout or 0)
           for p in (os.path.join(tmp, "serial.mp4"), os.path.join(tmp, "parallel.mp4"))]
    return check("render: parallel runs of shots give identical frames, split at hard cuts",
                 a == b and len(a) == 84 and res["workers"] > 1 and starts_ok and abs(dur[0] - dur[1]) < 0.05,
                 "%d runs %s, %d frames, durations %s" % (res["workers"], [[c[0], c[-1]] for c in split], len(b), dur))
