"""RGBA nested compositions; children retain their own timing and effect histories."""
import math
import numpy as np
from PIL import Image
from .ease import val
from . import layerfx


def descendants(layers):
    for L in layers:
        yield L
        if L.get('type') == 'group':
            yield from descendants(L.get('layers', []))


def text_nodes(L):
    return [x for x in descendants(L.get('layers', []))
            if x.get('type') in {'text', 'caption', 'counter', 'handwrite', 'kinetic_text'} and x.get('read', True)]


def group(L, c):
    from . import layers as ly
    only = L.get('_only_text', False)
    # Keep one frame of cached variants: measurement must not advance video/effect histories twice.
    cache = L.setdefault('_group_cache', {}) if '_env' in L else {}
    stamp = (c.i, c.n, c.g, c.W, c.H)
    if cache.get('stamp') != stamp:
        cache.clear()
        cache['stamp'] = stamp
    if only in cache:
        return cache[only], c
    out = Image.new('RGBA', (c.W, c.H))
    state = L.setdefault('_group_states', {}) if '_env' in L else {}
    for k, child in enumerate(L.get('layers', [])):
        if only and child['type'] not in {'text', 'caption', 'counter', 'handwrite', 'kinetic_text', 'group'}:
            continue
        delay = k * round(val(L.get('stagger'), c, 0))
        end = min(c.n, child.get('end', c.n) + delay)
        child_start = child.get('start', 0) + delay
        if not child_start <= c.i < end:
            continue
        cfg = dict(child, start=child_start, end=end)
        if child['type'] == 'group':
            cfg.update(_only_text=only)
            for key in ('_env', '_subject'):
                if key in L:
                    cfg[key] = L[key]
            # Runtime state belongs to the original child, not the temporary timing copy.
            for key in ('_group_cache', '_group_states'):
                cfg[key] = child.setdefault(key, {}) if '_env' in L else {}
        lc = c.local(c.i - child_start, end - child_start)
        if child['type'] == 'panel':
            env = L.get('_env')
            if env is None:
                continue
            from .render import _decode
            from . import fx, footage
            E = env[0]
            key = ('panel', k)
            ps = state.setdefault(key, {})
            if ps.get('frame') != lc.i:
                if 'iterator' not in ps or lc.i < ps.get('frame', -1):
                    box = footage.panel_box(child['box'], c.W, c.H)
                    src = dict(child, frames=lc.n)
                    ps['iterator'] = _decode(E['sources'][child['source']], src, box[2] - box[0], box[3] - box[1],
                                             c.fps, c.g - lc.i, c.beat, c.audio, c.seed)
                    ps['frame'] = -1
                    ps['fx'] = {}
                while ps['frame'] < lc.i:
                    ps['raw'] = next(ps['iterator'])
                    ps['frame'] += 1
                raw = footage.layout(ps['raw'], child.get('flip'), child.get('mirror')).astype(np.float32) / 255
                box = footage.panel_box(child['box'], c.W, c.H)
                pc = type(c)(lc.i, lc.n, c.g, c.fps, c.beat, box[2] - box[0], box[3] - box[1], c.seed, c.audio)
                ps['rgb'] = fx.apply(child.get('fx'), raw, pc, ps['fx'])
            rgb = ps['rgb']
            if child.get('scroll'):
                sx, sy = val(child['scroll'], lc, [0, 0])
                rgb = np.roll(rgb, (round(sy * c.H), round(sx * c.W)), axis=(0, 1))
            spr, cx, cy = ly.panel_sprite(child, rgb, lc)
            scale, fade, dx, dy, _ = ly._anim(child, lc)
            if scale <= 0 or fade <= 0:
                continue
            if scale != 1:
                spr = spr.resize((max(1, round(spr.width * scale)), max(1, round(spr.height * scale))), Image.BILINEAR)
            cx += dx
            cy += dy
            x, y = round(cx - spr.width / 2), round(cy - spr.height / 2)
            opacity = val(child.get('opacity'), lc, 1) * fade
        else:
            placed = ly._placement(cfg, c)
            if placed is None:
                continue
            spr, x, y, opacity, _ = placed
            if cfg.get('fx'):
                spr, pad = layerfx.sprite(spr, cfg['fx'], lc, state.setdefault((k, only), {}))
                x -= pad
                y -= pad
        masks = layerfx.masks(child.get('mask'))
        wipe = layerfx.exit_mask(cfg, lc, x, y, spr.width, spr.height)
        if wipe:
            masks = [*masks, wipe]
        if child.get('shadow'):
            spr, dx, dy = ly._shadow(spr, child['shadow'], c)
            x -= dx
            y -= dy
        spr = spr.copy()
        alpha = np.asarray(spr.getchannel('A'), np.float32) * opacity
        if masks:
            alpha *= layerfx.alpha(masks, lc, (x, y, spr.width, spr.height), L.get('_subject'))
        spr.putalpha(Image.fromarray(np.uint8(np.clip(alpha, 0, 255))))
        if child.get('blend', 'normal') == 'normal':
            out.alpha_composite(spr, (x, y))
        else:
            # Blend RGB while retaining ordinary source-over coverage.
            canvas = np.asarray(out, np.float32) / 255
            temp = Image.new('RGBA', out.size)
            temp.alpha_composite(spr, (x, y))
            a = np.asarray(temp, np.float32) / 255
            sa, da = a[..., 3:4], canvas[..., 3:4]
            oa = sa + da * (1 - sa)
            blend = np.minimum(1, canvas[..., :3] + a[..., :3]) if child['blend'] == 'add' \
                else 1 - (1 - canvas[..., :3]) * (1 - a[..., :3])
            rgb = (a[..., :3] * sa * (1 - da) + blend * sa * da + canvas[..., :3] * da * (1 - sa)) / np.maximum(oa, 1e-6)
            out = Image.fromarray(np.uint8(np.clip(np.concatenate((rgb, oa), 2) * 255, 0, 255)))
    cache[only] = out
    return out, c
