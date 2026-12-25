"""Source-time person copies with independent, lazily decoded frames and mattes."""
from pathlib import Path
import tempfile
import numpy as np
from PIL import Image, ImageOps
from . import footage, fx, matte
from .ease import val


def frames(L, shot, E, W, H, g0, tmp):
    from . import render
    n = L.get('end', shot['frames']) - L.get('start', 0)
    source = L.get('source', shot['source'])
    moving = L.get('moving', False)
    count = n if moving else 1
    cfg = dict(name='clone', source=source, frames=count, in_s=L.get('in_s', 0), speed=1, hold=not moving,
               focus=shot.get('focus', [.5, .5]), fx=L.get('fx', shot.get('fx', [])))
    if shot.get('repair') and source == shot.get('source'):
        cfg['repair'] = shot['repair']
    pack = L.get('matte') or (shot.get('matte') if (shot.get('matte') or {}).get('source_aligned')
                              and source == shot['source'] else {}) or {}
    with tempfile.TemporaryDirectory(prefix='clone-', dir=tmp) as directory:
        matte_dir = render._mattes(cfg, E, W, H, g0, directory) if not pack.get('file') else None
        if pack.get('source_aligned'):
            path = E['sources'][source]
            if footage.is_sequence(path):
                numbers = footage.sequence_numbers(path, cfg, E['canvas']['fps'], g0, E['_beat'])
            else:
                numbers = [pack.get('start', 1) + round((cfg['in_s'] + i / E['canvas']['fps']) * E['canvas']['fps'])
                           for i in range(count)]
        else:
            numbers = [pack.get('start', 1) + i for i in range(count)]
        last = None
        for c, rgb in render._footage(cfg, E, W, H, g0):
            filename = pack['file'] % numbers[c.i] if pack.get('file') else str(Path(matte_dir) / ('%05d.png' % c.i))
            mask = ImageOps.fit(matte.read(filename), (W, H), Image.BILINEAR, centering=tuple(cfg['focus']))
            if pack.get('cleanup', True):
                mask, _ = matte.clean(mask)
            if L.get('flip'):
                rgb = footage.layout(rgb, L['flip'])
                mask = Image.fromarray(footage.layout(np.asarray(mask), L['flip']))
            last = (rgb, mask)
            yield last
        if not moving:
            for _ in range(n - 1):
                yield last


def draw(L, picture, person, mask, c, treatments, state=None):
    lc = c.local(c.i - L.get('start', 0), L.get('end', c.n) - L.get('start', 0))
    opacity = val(L.get('opacity'), lc, 1)
    if opacity <= 0:
        return picture
    pose = {k: val(L[k], lc) for k in ('scale', 'rotate', 'offset', 'pivot') if k in L}
    # A frozen copy with a fixed pose should not resample millions of pixels on every frame.
    key = (id(person), id(mask), repr(pose)) if not L.get('moving') and state is not None else None
    if key is not None and state.get('key') == key:
        person, mask = state['posed']
    else:
        person, mask = matte.move(person, mask, pose, lc)
        if key is not None:
            state.update(key=key, posed=(person, mask))
    if L.get('treat'):
        for treatment in treatments:
            picture = matte.composite(dict(treatment, opacity=val(treatment.get('opacity'), lc, 1) * opacity),
                                      picture, mask, c)
    alpha = np.asarray(mask, np.float32)[..., None] / 255 * opacity
    return picture * (1 - alpha) + person * alpha
