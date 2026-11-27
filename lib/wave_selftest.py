"""Known pixel, timing and audio results for the first move-canon wave."""
import os
import wave

import numpy as np
from PIL import Image, ImageDraw

from . import filters, layers, legibility, reactive, render, sound, strokes
from .ease import Ctx, val


def run(tmp, check):
    W, H, fps = 160, 100, 25

    def ctx(i=0, n=20, features=None):
        return Ctx(i, n, i, fps, None, W, H, 7, features)

    def draw(L, i=0, n=20, plate=None, subject=None, state=None):
        frame = np.zeros((H, W, 3), dtype=np.float32) if plate is None else plate.copy()
        return layers.draw(L, frame, ctx(i, n), subject=subject, state=state)

    red = {"type": "rect", "size": [.25, .4], "color": "#ff0000"}
    plate = np.full((H, W, 3), .125, dtype=np.float32)
    blur = dict(red, fx=[{"type": "blur", "radius": .022}])
    finish = draw(blur, plate=plate)
    # The original box is [60,100) by [30,70); compare equidistant samples.
    ok = check("layer fx: symmetric alpha spread leaves distant footage alone",
               finish[50, 58, 0] > .2 and finish[50, 101, 0] > .2
               and abs(finish[50, 58, 0]-finish[50, 101, 0]) < .08
               and np.array_equal(finish[0], plate[0])
               and np.array_equal(finish, draw(blur, plate=plate)),
               "blurred red sprite on a grey plate")
    split = draw(dict(red, color="#ffffff", fx=[{"type": "rgb_split", "amount": .04}]))
    ok &= check("layer fx: channel split moves coverage with its colour",
                np.array_equal(split[50, 57], [1, 0, 0])
                and np.array_equal(split[50, 103], [0, 0, 1])
                and not np.any(split[0]), "red-left, blue-right")

    white = {"type": "rect", "size": [1, 1], "color": "#ffffff"}
    box = {"shape": "rect", "box": [0, 0, .5, 1]}
    left = draw(dict(white, mask=box))
    right = draw(dict(white, mask=dict(box, invert=True)))
    circle = draw(dict(white, mask={"shape": "circle", "radius": .2}))
    anim = {"shape": "rect", "box": [0, 0, {"from": .25, "to": .5, "over": 2}, 1]}
    ok &= check("masks: left/right invert, circle and exact moving edge",
                np.all(left[:, :80] == 1) and not np.any(left[:, 80:]) and np.array_equal(left+right, np.ones_like(left))
                and circle[50, 80, 0] == 1 and circle[0, 0, 0] == 0
                and draw(dict(white, mask=anim), 0)[50, 39:41, 0].tolist() == [1, 0]
                and draw(dict(white, mask=anim), 2)[50, 79:81, 0].tolist() == [1, 0],
                "left mask keeps the left half, invert keeps the right")
    subject = Image.new("L", (W, H))
    ImageDraw.Draw(subject).rectangle((60, 20, 99, 79), fill=255)
    person = draw(dict(white, mask={"shape": "subject"}), subject=subject)
    expected = np.broadcast_to((np.asarray(subject)/255)[..., None], person.shape)
    ok &= check("masks: synthetic subject matte matches exactly", np.array_equal(person, expected), "40x60 cutout")
    photo = os.path.join(tmp, "wave-red.png")
    Image.new("RGB", (W, H), "#ff0000").save(photo)
    glyph = {"shape": "text", "text": "O", "font": "anton", "fit": .5}
    applied = {"type": "panel", "source": "red", "box": [0, 0, 1, 1], "mask": glyph}
    shot = {"name": "knockout", "frames": 1, "background": {"color": "#000000"}, "layers": [applied]}
    edit = {"canvas": {"width": W, "height": H, "fps": fps}, "_beat": None, "seed": 7, "sources": {"red": photo}}
    frame = next(render.shot_frames(shot, edit, W, H, 0, tmp))
    ok &= check("masks: panel footage fills a glyph and preserves the counter",
                frame[:, :, 0].max() == 255 and frame[50, W//2, 0] == 0 and frame[50, :, 0].max() == 255
                and not np.any(frame[:, :, 1:]), "red O on black")
    hidden = {"type": "text", "text": "O", "font": "anton", "fit": .5,
              "mask": {"shape": "rect", "box": [0, 0, .05, .05]}}
    ok &= check("masks: completely masked text has zero measured coverage",
                not np.any(legibility.coverage(hidden, ctx(), H, W)), "legibility checks the clipped layer")

    image_mask = os.path.join(tmp, "half-mask.png")
    Image.fromarray(np.uint8(np.arange(W)[None,:] < W//2).repeat(H,axis=0)*255).save(image_mask)
    full = {"type":"particles", "count":1, "size":.04, "speed":0, "gravity":0,
            "mask":{"shape":"image","file":image_mask,"invert":True}}
    particles = draw(full)
    ok &= check("masks: full-canvas sprite respects grayscale image inversion",
                not np.any(particles[:,:W//2]), "particle canvas clipped by image")
    curve = {"type":"scribble","size":[.2,.12],"width":.007}
    valid = [draw(dict(curve,shape=shape),4) for shape in strokes.SHAPES]
    ok &= check("scribble: every advertised shape renders ink",
                all(np.any(f) for f in valid), "nine shapes")
    state1, state2 = {}, {}
    ghost = dict(red, fx=[{"type":"echo","decay":.5}])
    draw(ghost, state=state1)
    hidden_color = dict(ghost, color="#000000")
    ghosted = draw(hidden_color,1,state=state1)
    separate = draw(hidden_color,1,state=state2)
    ok &= check("layer fx: echo histories stay independent and measurement is read-only",
                np.any(ghosted) and not np.any(separate), "no layer shares another layer's history")

    line = {"type": "path", "points": [[.1, .5], [.9, .5]], "trim": .5, "width": .02}
    half = draw(line)
    arrow = draw(dict(line, arrow={"size": .11}))
    ok &= check("paths: trim reaches halfway and arrow widens the active end",
                half[50, 50, 0] > .9 and half[50, 106, 0] == 0
                and arrow[44, 66, 0] > half[44, 66, 0] and arrow[50, 106, 0] == 0,
                "line and arrow share their endpoint")
    boil = {"type": "scribble", "shape": "circle", "boil": 2, "jitter": .03}
    a, b, c = (draw(boil, i) for i in range(3))
    ok &= check("scribble: redraw on twos and repeat bytes",
                np.array_equal(a, b) and not np.array_equal(b, c) and np.array_equal(c, draw(boil, 2)),
                "frames 0=1, 1 differs from 2")
    gc = Ctx(3, 20, 103, fps, 10, 1080, 1920, 3)
    left = strokes.geometry({"type": "scribble", "at": [0.3, 0.4], "size": [0.2, 0.1]}, gc)
    right = strokes.geometry({"type": "scribble", "at": [0.7, 0.4], "size": [0.2, 0.1]}, gc)
    pinned = strokes.geometry({"type": "scribble", "at": [0.7, 0.4], "size": [0.2, 0.1], "seed": 4}, gc)
    pinned2 = strokes.geometry({"type": "scribble", "at": [0.3, 0.4], "size": [0.2, 0.1], "seed": 4}, gc)
    ok &= check("scribble: unseeded scribbles wobble differently; a shared seed repeats",
                not np.allclose(left, right) and np.allclose(pinned, pinned2), "two circles in one frame")

    clicks = {"canvas": {"fps": fps}, "bpm": 150, "seed": 7,
              "audio": {"sfx": [{"type": "kick", "frame": f} for f in (0, 10, 20, 30)],
                        "chords": [{"key": "C major", "progression": ["i"], "from_beat": 1, "to_beat": 3}]}}
    buses = sound.build(clicks, [{"name": "beat", "frames": 40}])
    requests = [{"audio": "sfx"}, {"audio": "score"}]
    features = reactive.collect(buses, fps, sound.SR, 40, requests)
    on = {"audio": "sfx", "feature": "onset", "base": .2, "gain": .8, "decay": 2}
    level = {"audio": "score", "feature": "level"}
    ok &= check("audio reaction: kick frames peak and chords rise from silence",
                np.flatnonzero(features["sfx"]["onset"]).tolist() == [0, 10, 20, 30]
                and val(on, ctx(10, 40, features)) == 1 and .2 < val(on, ctx(11, 40, features)) < 1
                and val(level, ctx(15, 40, features)) > .2 and val(level, ctx(0, 40, features)) == 0
                and val(level, ctx(36, 40, features)) == 0, "measured SFX and score buses")

    sr = 24000
    noise = np.random.RandomState(15).normal(0, .2, (sr*2, 2)).astype(np.float32)
    held, sweep = noise.copy(), noise.copy()
    settings = {"from_hz": 300, "to_hz": 300, "dur_s": 2, "mode": "lowpass"}
    filters.sweep(held, 0, settings, sr)
    filters.sweep(sweep, 0, dict(settings, to_hz=10000), sr)

    def high(x):
        return (np.abs(np.fft.rfft(x[:, 0]))**2)[len(x)//5:].sum()

    ok &= check("filter: held lowpass reduces highs; swept lowpass opens up",
                high(held[2000:6000]) < high(noise[2000:6000])*.05
                and high(sweep[-6000:-2000]) > 8*high(sweep[2000:6000]), "FFT energy above 4.8 kHz")
    highpass = noise.copy()
    filters.sweep(highpass, 0, dict(settings, mode="highpass", from_hz=5000, to_hz=5000), sr)
    raw_low = np.abs(np.fft.rfft(noise[2000:6000,0]))[:100].sum()
    high_low = np.abs(np.fft.rfft(highpass[2000:6000,0]))[:100].sum()
    ok &= check("filter: highpass suppresses low-frequency energy",
                high_low < raw_low * .2, "same noise through highpass")
    chained = noise.copy()
    filters.sweeps(chained, [(0, dict(settings, dur_s=1)), (1, dict(settings, dur_s=1, to_hz=10000))], sr)
    join = slice(sr - 400, sr + 400)
    ok &= check("filter: a hold then a sweep join without letting the full mix through",
                high(chained[join]) < high(noise[join]) * .05, "highs at the join between two moves")
    # This group owns its fixture; it must not depend on render_selftest's files.
    tone_path=os.path.join(tmp,'split-tone.wav')
    samples=np.round(np.sin(2*np.pi*440*np.arange(sound.SR)/sound.SR)*4095).astype('<i2')
    with wave.open(tone_path,'wb') as wav:
        wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(sound.SR);wav.writeframes(samples.tobytes())
    split_edit = {"canvas": {"fps": 10}, "sources": {"tone": tone_path}}
    shots = [{"name": "before", "frames": 3},
             {"name": "cut", "frames": 2, "source": "tone", "in_s": .2, "keep_audio": True,
              "audio_lead_s": .2, "audio_tail_s": .1}, {"name": "after", "frames": 3}]
    bus = sound.build(split_edit, shots)["location"]
    active = np.flatnonzero(bus[:, 0])
    ok &= check("split edits: J-cut starts 0.2 s early and L-cut trails 0.1 s",
                len(active) > 0 and abs(active[0]-round(.1*sound.SR)) <= 8
                and abs(active[-1]-round(.6*sound.SR)) <= 8, "location bus timestamps")

    wiggle = {"base": [.4, .6], "wiggle": .08, "freq": 1, "octaves": 2, "seed": 5}
    samples = np.asarray([val(wiggle, ctx(i)) for i in range(100)])
    ok &= check("wiggle: smooth, seeded, bounded, independent axes",
                np.max(np.abs(samples-[.4, .6])) <= .08
                and np.max(np.abs(np.diff(samples, axis=0))) < .035
                and np.array_equal(samples[30], val(wiggle, ctx(30)))
                and not np.array_equal(samples[30], val(dict(wiggle, seed=6), ctx(30)))
                and not np.allclose(samples[:, 0]-.4, samples[:, 1]-.6), "independent continuous paths")

    bar = dict(red, at=[.2, .5], anchor="left", size={"from": [0, .1], "to": [.5, .1], "over": 4})
    early, end = draw(bar, 2), draw(bar, 4)
    a = np.flatnonzero(early[50, :, 0])
    b = np.flatnonzero(end[50, :, 0])
    moved = draw(dict(red, out={"type": "slide", "frames": 4, "to": [.2, 0]}), 9, 10)
    wiped = draw(dict(red, out={"type": "wipe", "frames": 4}), 7, 10)
    ok &= check("shapes and exits: left anchor fixed, slide and wipe positions exact",
                not np.any(draw(bar, 0)) and (a[0], a[-1], b[0], b[-1]) == (32, 71, 32, 111)
                and np.flatnonzero(moved[50, :, 0]).tolist() == list(range(92, 132))
                and np.flatnonzero(wiped[50, :, 0]).tolist() == list(range(80, 100)),
                "bar, translated rect and half wipe")
    # Compare normal stream and selected stills through their supported entry points.
    edit["shots"] = [
        {"name":"a","frames":4,"background":{"color":"#080808"}},
        {"name":"b","frames":6,"background":{"color":"#080808"},"layers":[
            dict(white,opacity={"audio":"sfx","feature":"onset","base":0,"gain":1,"decay":1})]}]
    edit["audio"] = {"sfx":[{"type":"kick","frame":4}]}
    frames = {k*4+i:f for k,i,f in render.stream(edit,W,H,[0,4],[0,1],tmp,{})}
    only = {i:f for k,i,f in render.stream(edit,W,H,[0,4],[1],tmp,{})}
    # Global positions 4 and 5 map to local positions 0 and 1 in the second shot.
    ok &= check("audio reaction: partial and full streams agree on global timing",
                np.array_equal(frames[4],only[0]) and np.array_equal(frames[5],only[1])
                and frames[4].mean() > frames[5].mean(), "full and partial render entry points")
    return ok
