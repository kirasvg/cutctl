"""Local advisory image-to-frame search on short Studio proxies."""
import hashlib
import io
import json
import math
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time

import numpy as np
from PIL import Image, __version__ as pillow_version

from . import visual_gallery, workspace

MODEL = '5f2b401c1a4fc095702a5d45348e17ad46c4f87064085365b43c6e8eaa5c0070'
SIZE = 224


def sha(path):
    with path.open('rb') as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def pixels(image):
    resized = image.convert('RGB').resize((SIZE, SIZE), Image.Resampling.BILINEAR)
    return np.asarray(resized, dtype=np.float32).transpose(2, 0, 1)[None] / 127.5 - 1


def histogram(image):
    values = np.asarray(image.convert('RGB').resize((SIZE, SIZE)))
    counts = np.concatenate([np.histogram(values[:, :, c], bins=16, range=(0, 256))[0] for c in range(3)])
    return counts / np.linalg.norm(counts)


def samples(source, stride):
    if not source.is_file() or source.stat().st_size > 32 * 1024**2:
        raise ValueError('Expected a local video proxy up to 32 MiB')
    data = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                                               '-show_streams', '-of', 'json', str(source.resolve())], timeout=15))
    if len(data['streams']) != 1:
        raise ValueError('Expected one usable video stream')
    stream = data['streams'][0]
    count = int(stream.get('nb_frames', '0'))
    if not 1 <= count <= 300 or not 1 <= stream['width'] <= 960 or not 1 <= stream['height'] <= 960:
        raise ValueError('Expected finite proxy metadata: ≤300 frames and ≤960 pixels per side')
    positions = list(range(0, count, stride))
    if len(positions) > 32:
        raise ValueError('Choose a stride that yields at most 32 images')
    raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(source.resolve()),
                                   '-map', '0:v:0', '-vf', f'select=not(mod(n\\,{stride})),scale=224:224:flags=bilinear',
                                   '-fps_mode', 'passthrough', '-frames:v', str(len(positions)+1),
                                   '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], timeout=30)
    frames = np.frombuffer(raw, np.uint8).reshape(-1, SIZE, SIZE, 3)
    if len(frames) != len(positions):
        raise ValueError('Decoded frame count disagrees with metadata')
    return positions, [Image.fromarray(frame) for frame in frames]


def timed_samples(source, stride):
    positions, images = samples(source, stride)
    report = subprocess.check_output(
        ['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-read_intervals', '%+#301',
         '-show_frames', '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', str(source)],
        timeout=15,
    )
    timing = json.loads(report)['frames']
    rows = []
    for frame, image in zip(positions, images):
        pts = float(timing[frame]['best_effort_timestamp_time'])
        if not math.isfinite(pts):
            raise ValueError('Video frame requires a finite presentation timestamp')
        rows.append((frame, pts, image))
    return rows


def gallery_key(source_sha, stride, ort):
    tools = {name: hashlib.sha256(subprocess.check_output([name, '-version'], timeout=5)).hexdigest()
             for name in ('ffmpeg', 'ffprobe')}
    return {'schema': visual_gallery.SCHEMA, 'source_sha256': source_sha, 'stride': stride,
            'model_sha256': MODEL, 'runtime': ort.__version__, 'numpy': np.__version__,
            'pillow': pillow_version, 'platform': platform.system(), 'release': platform.release(),
            'machine': platform.machine(),
            'tool_versions': tools}


def rank(source, query, model, stride, cache_embeddings=False):
    source, query, model = (Path(value).expanduser().absolute() for value in (source, query, model))
    policy = workspace.active()
    if policy is not None:
        for path in (source, query, model):
            if not policy.beneath(policy.asset(path), policy.root):
                raise workspace.Denied('Search inputs must be inside the workspace')
    if type(stride) is not int or not 1 <= stride <= 300:
        raise ValueError('Expected integer stride 1–300')
    if type(cache_embeddings) is not bool:
        raise ValueError('Expected a boolean cache_embeddings option')
    if not query.is_file() or query.stat().st_size > 8 * 1024**2:
        raise ValueError('Expected a local query image up to 8 MiB')
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise ValueError('Start Studio with the pinned visual-search Python environment') from exc

    if model.stat().st_size != 94553333 or sha(model) != MODEL:
        raise ValueError('Model must match the pinned quantized SigLIP2 vision SHA-256')
    if not source.is_file() or source.stat().st_size > 32 * 1024**2:
        raise ValueError('Expected a local video proxy up to 32 MiB')
    before = sha(source)
    key = gallery_key(before, stride, ort) if cache_embeddings else None
    vectors = visual_gallery.load(key) if key else None
    cache_status = 'hit' if vectors is not None else ('miss' if key else 'disabled')
    frames = timed_samples(source, stride) if vectors is None else ()
    query_bytes = query.read_bytes()
    if len(query_bytes) > 8 * 1024**2:
        raise ValueError('Query image exceeds 8 MiB')
    with Image.open(io.BytesIO(query_bytes)) as img:
        if img.width * img.height > 2073600:
            raise ValueError('Query image exceeds two megapixels')
        query_image = img.convert('RGB')
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    t0 = time.monotonic()
    session = ort.InferenceSession(str(model.resolve()), sess_options=options, providers=['CPUExecutionProvider'])
    setup = time.monotonic() - t0
    if [i.name for i in session.get_inputs()] != ['pixel_values'] or 'pooler_output' not in [o.name for o in session.get_outputs()]:
        raise ValueError('Pinned encoder interface did not match')
    def embed(image):
        result = session.run(['pooler_output'], {'pixel_values': pixels(image)})[0]
        norm = np.linalg.norm(result)
        if result.shape != (1, 768) or result.dtype != np.float32 or not np.isfinite(norm) or norm <= 0:
            raise ValueError('Encoder returned an invalid embedding')
        return result[0] / norm
    t0 = time.monotonic()
    target = embed(query_image)
    baseline = histogram(query_image)
    if vectors is None:
        vectors = [(frame, pts, embed(image), histogram(image)) for frame, pts, image in frames]
    rows = [{'frame': frame, 'source_pts_s': pts, 'cosine': float(target @ embedding),
             'rgb_histogram_cosine': float(baseline @ hist)} for frame, pts, embedding, hist in vectors]
    if before != sha(source):
        raise ValueError('Source changed during search')
    if key and sha(model) != MODEL:
        raise ValueError('Model changed during search')
    if cache_status == 'miss' and not visual_gallery.store(key, vectors):
        cache_status = 'miss-unwritten'
    return {'schema': 'studio.visual-search/1', 'status': 'ok', 'source_sha256': before,
            'query_sha256': hashlib.sha256(query_bytes).hexdigest(), 'model_sha256': MODEL,
            'runtime': ort.__version__, 'samples': len(rows), 'setup_seconds': setup,
            'gallery_cache': cache_status,
            'query_and_search_seconds': time.monotonic() - t0,
            'peak_rss_bytes': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == 'darwin' else 1024),
            'matches': sorted(rows, key=lambda row: (-row['cosine'], row['frame'])),
            'histogram_order': [r['frame'] for r in sorted(rows, key=lambda row: (-row['rgb_histogram_cosine'], row['frame']))],
            'scope': 'advisory image similarity, not text search or editorial acceptance'}



def response(source, query, model, stride=12, cache_embeddings=False):
    try:
        return rank(source, query, model, stride, cache_embeddings)
    except workspace.Denied:
        return {'schema': 'studio.visual-search/1', 'status': 'refused', 'code': 'workspace.escape',
                'message': 'Search inputs must be inside the workspace'}
    except (OSError, ValueError, TypeError, IndexError, KeyError, RuntimeError,
            Image.DecompressionBombError, subprocess.SubprocessError) as exc:
        return {'schema': 'studio.visual-search/1', 'status': 'refused', 'code': 'search.unavailable',
                'message': str(exc)[:400]}
