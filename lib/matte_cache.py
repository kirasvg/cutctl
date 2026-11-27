"""Verified request cache before the legacy exact-JPEG matte cache.

Every lookup hashes source bytes, dependencies and implementation/tool identities.
Unsupported dependencies decline this optimization, never change rendering semantics.
The old exact-input cache remains the migration/fallback path.
"""
import fcntl
import hashlib
import json
import marshal
import inspect
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

import numpy as np
import PIL

from . import ease, footage, fsutil, fx, matte, media

ROOT=Path(__file__).resolve().parent


def _canonical(value, files):
    if isinstance(value,np.ndarray):
        if value.dtype.hasobject:raise ValueError('object array dependency')
        return {'array':fsutil_digest(value.tobytes()),'shape':list(value.shape),'dtype':str(value.dtype)}
    if isinstance(value,np.generic):return value.item()
    if isinstance(value,dict):return {k:_canonical(v,files) for k,v in sorted(value.items())}
    if isinstance(value,(list,tuple)):return [_canonical(v,files) for v in value]
    if isinstance(value,str):
        if '%' in value and ('d' in value or 's' in value):raise ValueError('unbounded file pattern')
        path=Path(value).expanduser()
        if path.is_file():files[str(path.resolve())]=fsutil.sha256_file(path)
        return value
    if value is None or isinstance(value,(int,float,bool)):return value
    raise ValueError('runtime object without a stable content identity')


def fsutil_digest(raw):return 'sha256:'+hashlib.sha256(raw).hexdigest()


def request(shot,edit,width,height,start,tool):
    """None means a conservative legacy path, not a render failure."""
    try:
        # Source sequences, procedural/external backgrounds and dynamically registered
        # effect implementations have no fast identity contract in this first slice.
        source=edit.get('_preview_sources',edit.get('sources',{})).get(shot.get('source'))
        if not source or not Path(source).is_file() or footage.is_sequence(source):return None
        kernels={'grade':fx._grade,'transform':fx._transform}
        if any(p.get('type') not in kernels or inspect.unwrap(fx.FX[p['type']]) is not kernels[p['type']] for p in shot.get('fx',[])):return None
        files={};canonical=_canonical(shot,files)
        source=str(Path(source).resolve());files[source]=fsutil.sha256_file(source)
        ffmpeg=shutil.which('ffmpeg')
        if not ffmpeg:return None
        def function_identity(function):
            function=inspect.unwrap(function)
            return {'code':fsutil_digest(marshal.dumps(function.__code__)),
                    'defaults':_canonical(function.__defaults__,files),
                    'kwdefaults':_canonical(function.__kwdefaults__,files),
                    'closure':_canonical([cell.cell_contents for cell in (function.__closure__ or ())],files)}
        identity={'schema':'studio.matte-request/1','shot':canonical,'source':source,'files':files,
                  'matte_profile':matte.profile(shot),'size':[width,height],'start':start,'fps':edit['canvas']['fps'],'beat':edit.get('_beat'),
                  'seed':edit.get('seed',1),'audio':_canonical(edit.get('_audio_features'),files),
                  'graph':bool(edit.get('_graph_enabled')),
                  'tool':{'path':str(Path(tool).resolve()),'sha256':fsutil.sha256_file(tool)},
                  'renderer':{p.name:fsutil.sha256_file(p) for p in sorted(ROOT.glob('*.py'))},
                  'runtime':[sys.version,platform.platform(),np.__version__,PIL.__version__],
                  'ffmpeg':{'path':str(Path(ffmpeg).resolve()),'sha256':fsutil.sha256_file(ffmpeg),
                            'version':subprocess.run([ffmpeg,'-version'],capture_output=True,text=True,check=True).stdout},
                  'decoder_flags':media.HW,'luma':_canonical(fx.LUMA,files),
                  'ease':{name:function_identity(fn) for name,fn in ease.EASE.items()},
                  'kernels':{name:function_identity(fn) for name,fn in kernels.items()}}
        raw=json.dumps(identity,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
        return fsutil_digest(raw)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,subprocess.SubprocessError):return None


def cached(shot,edit,width,height,start,tmp,tool,legacy):
    key=request(shot,edit,width,height,start,tool)
    if key is None or not edit.get('_edit_dir'):return legacy()
    root=Path(edit['_edit_dir'])/'.studio-cache';root.mkdir(parents=True,exist_ok=True)
    cache=root/('matte_v2_'+key.split(':')[1]);wanted=['%05d.png'%i for i in range(shot['frames'])]
    destination=Path(tmp)/'matte'
    with open(str(cache)+'.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if cache.exists() and not cache.is_dir():cache.unlink()
        if cache.is_dir():
            try:
                manifest=json.loads((cache/'manifest.json').read_text())
                if not isinstance(manifest,dict) or not isinstance(manifest.get('masks'),dict) or manifest.get('request')!=key or set(manifest['masks'])!=set(wanted):raise ValueError('manifest mismatch')
                matte.validate(cache,wanted,(width//2,height//2))
                if any(fsutil.sha256_file(cache/name)!=manifest['masks'][name] for name in wanted):raise ValueError('mask content changed')
                if matte.any_subject(shot) and fsutil.sha256_file(cache/'foreground.json')!=manifest.get('foreground_sha256'):raise ValueError('foreground provenance missing/changed')
                shutil.rmtree(destination,ignore_errors=True);destination.mkdir()
                for name in wanted:shutil.copyfile(cache/name,destination/name)
                if matte.any_subject(shot):shutil.copyfile(cache/'foreground.json',destination/'foreground.json')
                if request(shot,edit,width,height,start,tool)!=key:return legacy()
                return str(destination)
            except (OSError,ValueError):
                shutil.rmtree(cache)
        result=legacy()  # Existing exact-JPEG cache can seed this without new Vision.
        matte.validate(result,wanted,(width//2,height//2))
        # Do not publish an identity whose inputs changed while decoding/inferencing.
        if request(shot,edit,width,height,start,tool)!=key:return result
        with tempfile.TemporaryDirectory(prefix='.matte-request-',dir=root) as stage:
            complete=Path(stage)/'complete';complete.mkdir()
            for name in wanted:shutil.copyfile(Path(result)/name,complete/name)
            manifest={'schema':'studio.matte-cache/2','request':key,'profile':matte.profile(shot),'masks':{name:fsutil.sha256_file(complete/name) for name in wanted}}
            if matte.any_subject(shot):
                shutil.copyfile(Path(result)/'foreground.json',complete/'foreground.json')
                manifest['foreground_sha256']=fsutil.sha256_file(complete/'foreground.json')
            fsutil.atomic_write(complete/'manifest.json',(json.dumps(manifest,sort_keys=True)+'\n').encode())
            os.replace(complete,cache)
        return result
