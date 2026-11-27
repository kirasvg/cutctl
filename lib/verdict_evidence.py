"""Bounded public verdict counts and separate private input evidence."""
from collections import Counter
import hashlib
import json
import math
import os
import stat

from . import verdicts, workspace

MAX_INPUTS = 100
MAX_TOTAL = 32 * 1024**2

class Refused(ValueError):
    pass


def strict_json(raw):
    def pairs(items):
        out = {}
        for k, v in items:
            if k in out:
                raise Refused('duplicate JSON member')
            out[k] = v
        return out
    def constant(_):
        raise Refused('nonfinite JSON constant')
    def finite_float(text):
        value = float(text)
        if not math.isfinite(value):
            raise Refused('nonfinite JSON number')
        return value
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant, parse_float=finite_float)


def read_store(path):
    policy = workspace.active()
    if policy is not None and not policy.beneath(policy.asset(path),policy.root):
        raise Refused('Notes store must be inside the workspace')
    # Explicit local input only. No scan, media decode or creating engine lock files.
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > verdicts.MAX_BYTES:
            raise Refused('regular input <=8 MiB required')
        with os.fdopen(fd, 'rb', closefd=False) as f:
            raw = f.read(verdicts.MAX_BYTES + 1)
        after = os.fstat(fd)
        if len(raw) > verdicts.MAX_BYTES or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise Refused('input changed while reading')
        data = strict_json(raw)
        if not isinstance(data, dict) or data.get('schema') != 'studio.notes/1':
            raise Refused('studio.notes/1 store required')
        rows = verdicts._rows(data)
        # Exact undo/supersession semantics are not inferred from ID order alone.
        latest = {}
        for row in rows:
            target = row['target']
            if target['frames'][1] <= target['frames'][0] or (target['kind'] == 'revision' and target['shot_id'] is not None) or (target['kind'] == 'shot' and not target['shot_id']):
                raise Refused('invalid target interval or identity')
            key = (row['revision'], row['scope'], row['target']['kind'], row['target']['shot_id'])
            if row['supersedes'] != latest.get(key):
                raise Refused('inconsistent supersession chain')
            latest[key] = row['id']
        return raw, rows, set(latest.values())
    finally:
        os.close(fd)


def build(paths):
    if not 1 <= len(paths) <= MAX_INPUTS:
        raise Refused('1..100 explicit stores required')
    seen = set()
    total = 0
    stores = []
    duplicates = 0
    manifest = []
    for path in paths:
        raw, rows, latest = read_store(path)
        total += len(raw)
        if total > MAX_TOTAL:
            raise Refused('total input exceeds 32 MiB')
        digest = hashlib.sha256(raw).hexdigest()
        manifest.append({'sha256': digest, 'bytes': len(raw)})
        if digest in seen:
            duplicates += 1
            continue
        seen.add(digest)
        stores.append((rows, latest))
    history = Counter()
    effective = Counter()
    revisions = 0
    revised = 0
    zero = 0
    records = superseded = slots = 0
    with_rows = 0
    for rows, latest in stores:
        zero += not bool(rows)
        with_rows += bool(rows)
        records += len(rows)
        superseded += len(rows) - len(latest)
        slots += len(latest)
        rs = {r['revision'] for r in rows}
        revisions += len(rs)
        revised += len(rs) > 1
        for row in rows:
            key = (row['scope'], row['target']['kind'], row['decision'])
            history[key] += 1
            if row['id'] in latest:
                effective[key] += 1
    def cells():
        # Fixed closed vocabulary: no copied user strings, even as dictionary keys.
        return [{'scope': s, 'target_kind': t, 'decision': d,
                 'history_records': history[(s,t,d)], 'last_per_revision_target': effective[(s,t,d)]}
                for s in verdicts.SCOPES for t in ('revision','shot') for d in verdicts.DECISIONS]
    result = {'schema': 'studio.verdict-evidence/1', 'status': 'descriptive-only',
              'sample': {'supplied_stores': len(paths), 'unique_content_stores': len(stores),
                         'duplicate_content_inputs_excluded': duplicates, 'stores_with_verdicts': with_rows,
                         'stores_without_verdicts': zero, 'recorded_revision_groups': revisions,
                         'stores_with_multiple_recorded_revisions': revised,
                         'history_records': records, 'superseded_records': superseded,
                         'last_per_revision_target_records': slots},
              'cells': cells(),
              'missingness': {'current_revision_state': 'not measured', 'media_digest_validation': 'not measured',
                              'critic_linkage': 'not measured', 'independent_projects': 'unknown',
                              'verified_humans': 'unknown', 'records_without_scope': 0},
              'limitations': [
                  'Offline schema-valid review-surface declarations, not authenticated humans or media acceptance.',
                  'Last record is per stored revision/scope/target; it does not mean current, fresh or approved final.',
                  'Revisions, shots and repeated judgments are correlated; no prediction, association or ranking.',
                  'Content deduplication catches exact copies only; stores are not independent projects.',
                  'Explicitly selected inputs are not a representative sample; counts disclose selection and missingness.',
                  'No paths, raw text, IDs or stable groups in this report; small counts may still disclose information.',
                  'Private input-digest evidence is separate and must not accompany a shared report by default.']}
    return result, {'schema': 'studio.verdict-evidence.private/1', 'private': True,
                    'inputs_in_supplied_order': manifest,
                    'warning': 'Local integrity evidence only; hashes can link private inputs. Do not share by default.'}



def public_report(paths):
    try:
        if not isinstance(paths,list) or any(not isinstance(p,str) or not p for p in paths):
            raise Refused('Expected explicit notes-store paths')
        return build(paths)[0]
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return {'status':'refused','code':'evidence.input',
                'message':'Require 1–100 bounded valid notes stores within the selected workspace.'}
