"""Frozen three-checkpoint editorial task, independent of P1 model trials."""
import copy
import json
from pathlib import Path
import shutil
import subprocess

import numpy as np

from . import bench_hard as H, diagnostics, fsutil, ops

SCHEMA = 'studio.bench-horizon/1'
FPS = 25
SOURCE_FRAMES = 1740
CHECKPOINTS = (
    ('roll-ab', 'Roll the A/B boundary 5 frames later. Preserve C and the total duration.',
     ((0, 505), (585, 495), (1200, 500))),
    ('slip-c', 'Keep the first boundary change. Slip C 6 source frames forward without changing its timeline range.',
     ((0, 505), (585, 495), (1206, 500))),
    ('roll-bc', 'Keep the previous decisions. Roll the B/C boundary 4 frames later.',
     ((0, 505), (585, 499), (1210, 496))),
)
FILES = ('source.mkv', 'initial.json', 'brief.json')


def inputs():
    return {'canvas': {'width': 96, 'height': 64, 'fps': FPS}, 'profile': 'neutral',
            'seed': 7, 'sources': {'main': 'inputs/source.mkv'},
            'shots': [{'id': 'shot_'+letter.lower(), 'name': letter, 'source': 'main',
                       'in_s': start/FPS, 'frames': 500, 'keep_audio': False}
                      for letter, start in zip('ABC', (0, 580, 1200))],
            'audio': {'target_lufs': -20}}


def freeze(out):
    directory = Path(out).resolve()
    H.require(shutil.disk_usage(directory.parent).free >= 6*1024**3, 'Insufficient disk reserve')
    root = H.fresh(directory)
    H.save(root/'initial.json', inputs())
    H.save(root/'brief.json', {'schema': SCHEMA, 'duration_frames': 1500, 'fps': FPS,
                             'checkpoints': [{'id': name, 'instruction': note}
                                             for name, note, _ in CHECKPOINTS],
                             'instructions': 'Use one guarded apply transaction per checkpoint. Verify each checkpoint before proceeding. Keep all unspecified fields. After checkpoint 3, render a draft at scale 1 to export.mp4.'})
    # Large flat patches encode the source frame as two base-42 digits.
    # This gives an independent source-clock signal on every decoded frame.
    data = b''.join(bytes([6*(i//42)])*(96*32*3) + bytes([6*(i%42)])*(96*32*3)
                    for i in range(SOURCE_FRAMES))
    subprocess.run(
        ['ffmpeg','-v','error','-nostdin','-f','rawvideo','-pix_fmt','rgb24','-s','96x64',
         '-r',str(FPS),'-i','-','-an','-c:v','ffv1','-pix_fmt','bgr0',str(root/'source.mkv')],
        input=data, check=True, timeout=30,
    )
    manifest = {'schema': SCHEMA, 'files': {name: fsutil.sha256_file(root/name) for name in FILES},
                'code': runtime_pins(), 'media_toolchain': toolchain(),
                'visibility':'source-visible deterministic fixture',
                'human_acceptance':'unverified'}
    H.save(root/'freeze.json', manifest)
    digest = fsutil.sha256_file(root/'freeze.json')
    (root/'freeze.sha256').write_text(digest+'\n')
    return {'status':'frozen','freeze':str(root),'freeze_sha256':digest,'model_calls':False}


def verified_freeze(root):
    root = Path(root).resolve(strict=True)
    manifest = H.read(root/'freeze.json')
    digest = fsutil.sha256_file(root/'freeze.json')
    H.require((root/'freeze.sha256').read_text().strip() == digest and manifest['schema'] == SCHEMA,
              'Freeze manifest changed')
    H.require(manifest['code'] == runtime_pins(), 'Frozen runtime changed; restore it or start a new run')
    H.require(manifest['media_toolchain'] == toolchain(), 'Frozen media tool version changed')
    H.require(set(manifest['files']) == set(FILES), 'Freeze inventory changed')
    for name, expected in manifest['files'].items():
        file = H.local(root, name)
        H.require(file.is_file() and fsutil.sha256_file(file) == expected, 'Frozen input changed: '+name)
    return root, manifest, digest


def toolchain():
    return {name: subprocess.check_output([name, '-version'], text=True, timeout=10).splitlines()[0]
            for name in ('ffmpeg', 'ffprobe')}


def runtime_pins():
    # The runtime generates schemas from Python, so pin the implementation
    # and supporting assets instead of the exported schema copies.
    return {name: pin for name, pin in H.code_pins().items() if not name.endswith('.schema.json')}


def prepare(frozen, out):
    root, _, digest = verified_freeze(frozen)
    work = H.fresh(out)
    (work/'inputs').mkdir()
    for src, dst in [('source.mkv','inputs/source.mkv'),('brief.json','brief.json'),
                     ('initial.json','task.edit.json')]:
        shutil.copyfile(root/src, work/dst)
    return {'status':'prepared','work':str(work),'freeze_sha256':digest}


def verify(frozen, work, checkpoint=None):
    root, manifest, digest = verified_freeze(frozen)
    work = Path(work).resolve(strict=True)
    if checkpoint is not None:
        H.require(type(checkpoint) is int and 1 <= checkpoint <= 3, 'Choose checkpoint 1, 2 or 3')
    final = checkpoint is None
    count = 3 if final else checkpoint
    for path, name in [('inputs/source.mkv','source.mkv'),('brief.json','brief.json')]:
        H.require(fsutil.sha256_file(H.local(work,path)) == manifest['files'][name], 'Work input changed: '+path)
    edit = H.local(work,'task.edit.json')
    H.require(edit.stat().st_size <= 128*1024, 'Candidate exceeds edit limit')
    final_bytes = edit.read_bytes()
    baseline = (root/'initial.json').read_bytes()
    H.require(H.replay(work, baseline, final_bytes) == count, 'Expected one guarded transaction per checkpoint')
    rows = [row for row in ops._rows(edit) if row['event']=='prepare']
    for row, (name, _, ranges) in zip(rows, CHECKPOINTS):
        raw = ops._load_snapshot(edit, row, 'after')
        H.require(diagnostics.digest(raw) == row['after_revision'], 'Checkpoint snapshot changed')
        expected = copy.deepcopy(json.loads(baseline))
        for shot, (start, length) in zip(expected['shots'], ranges):
            shot.update(in_s=start/FPS, frames=length)
        H.require(json.loads(raw) == expected, 'Checkpoint differs: '+name)
    report = {'status':'verified','freeze_sha256':digest,'checkpoints':count,
              'current_revision':diagnostics.digest(final_bytes),'human_acceptance':'unverified'}
    if final:
        export = H.local(work,'export.mp4')
        exported = H.decode(export, 1500)
        wanted = np.concatenate([np.arange(start,start+length) for start,length in CHECKPOINTS[-1][2]])
        # Read only the flat centers, away from the patch boundary.
        top = exported[:,16,48,0].astype(int)
        bottom = exported[:,48,48,0].astype(int)
        error = max(int(np.max(np.abs(top-(wanted//42)*6))),
                    int(np.max(np.abs(bottom-(wanted%42)*6))))
        H.require(error <= 2, 'Decoded export frame witness differs from the frozen source clock')
        report.update(export_frames=1500, max_code_error=error, export_sha256=fsutil.sha256_file(export))
    return report
