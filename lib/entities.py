"""Persisted entity identity; reads never mint random IDs or rewrite a document."""
import re
import uuid

PATTERN = r'^[A-Za-z][A-Za-z0-9_.:-]{0,127}$'


def walk(document):
    def effects(items,path):
        for i,item in enumerate(items):yield "effect",path+"/%d"%i,item
    def layers(items, path):
        for i, item in enumerate(items):
            pointer = path + '/%d' % i
            yield 'layer', pointer, item
            yield from effects(item.get('fx', []),pointer+'/fx')
            if item.get('type') == 'group':
                yield from layers(item.get('layers', []), pointer + '/layers')
    for i, shot in enumerate(document.get('shots', [])):
        pointer = '/shots/%d' % i
        yield 'shot', pointer, shot
        yield from layers(shot.get('layers', []), pointer + '/layers')
        for stage in ('fx','post'):
            yield from effects(shot.get(stage, []),pointer+'/'+stage)
        yield from effects(shot.get('background', {}).get('fx', []),pointer+'/background/fx')
    for bus in ('sfx', 'clips', 'fx'):
        for i, cue in enumerate(document.get('audio', {}).get(bus, [])):
            yield 'cue', '/audio/%s/%d' % (bus, i), cue


def errors(document):
    seen, errors_ = set(), []
    for kind, pointer, entity in walk(document):
        value = entity.get('id')
        if 'id' not in entity:
            continue
        if not isinstance(value, str) or not re.fullmatch(PATTERN, value):
            errors_.append('%s: invalid entity id %r' % (pointer, value))
        elif value in seen:
            errors_.append('%s: duplicate entity id %r' % (pointer, value))
        else:
            seen.add(value)
    return errors_


def assign(document, revision):
    """Explicit migration only; deterministic proposal for identical input bytes."""
    bad = errors(document)
    if bad:
        raise ValueError('; '.join(bad))
    added = []
    for kind, pointer, entity in walk(document):
        if 'id' not in entity:
            entity['id'] = kind + '_' + uuid.uuid5(uuid.NAMESPACE_URL, revision + pointer).hex
            added.append({'id': entity['id'], 'pointer': pointer})
    return added


def derived(origin, role):
    return 'derived_' + uuid.uuid5(uuid.NAMESPACE_URL, origin + '/' + role).hex


def text_pointer(pointer):
    return re.sub(r'/([0-9]+)', r'[\1]', pointer).replace('/', '.').lstrip('.')
