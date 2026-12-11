# Core Image two-plane preview

D0 is a standalone experiment over a short, unrotated, progressive H.264
yuv420p proxy with no audio. It lays a fixed 50% opacity rectangle over the
central half of the decoded frame. The helper uses one persistent Metal
Core Image context, builds the two-plane graph, and renders into an
IOSurface-backed encoder pool capped at eight output buffers. Source and
output dimensions and frame grids match. It never hands per-node pixels
back to Python. The helper may still incur internal decoder, framework
and encoder copies. This is not a proof of zero copies or whole-system
memory use.

```sh
STUDIO_CACHE_DIR=/tmp/studio-d0-cache python3 tools/composite_preview.py render proxy.mov --out preview.mov
```

This is a preview-only path with independent source and output hashes,
one active frame per loop, at most 300 frames, and at most 518,400 pixels.
It uses unmanaged decoded RGB. The explicit `--backend cpu` path uses
Core Image software with the same native decoder and encoder. For normal
editing, the existing cutctl renderer is the fallback. Metal failures
refuse with no partial output. CPU fallback is never implicit.

Claude on host, run with a fresh destination:

```sh
STUDIO_CACHE_DIR=/tmp/studio-d0-cache python3 tools/composite_preview.py bench --out /tmp/studio-d0-host
```

The default keeps the 160×96, 24-frame rectangle-only smoke fixture. Run the
portrait profiles sequentially from the source checkout:

```sh
STUDIO_CACHE_DIR=/tmp/studio-d0-cache python3 tools/composite_preview.py bench --width 540 --height 960 --frames 120 --out /tmp/studio-d0-540-host
STUDIO_CACHE_DIR=/tmp/studio-d0-cache python3 tools/composite_preview.py bench --width 1080 --height 1920 --frames 120 --out /tmp/studio-d0-1080-host
```

Each portrait profile uses synthetic moving footage, the translucent rectangle
and a centered title. Custom benchmarks accept even sides from 64 to 1920,
up to 2,073,600 pixels and 300 frames. The helper processes frames sequentially,
caps the output pool at eight buffers and refuses a measured peak RSS above
2 GiB on the layered path.

`timing.json` records three separate processes per backend. Frame p50/p95
includes decoding, compositing and encoder backpressure. Total fps includes
helper setup and encoder drain and excludes compilation and fixture generation.
Peak RSS is the helper's Darwin process high-water mark in bytes. It does
not measure system-wide memory or GPU allocations. `parity.json` compares the
last CPU/Metal pair one decoded H.264 frame at a time, reporting the largest
frame mean, maximum channel error and maximum error at the rectangle edges.
D3 still requires separate renderer evidence on its evaluation frames. Use
`./studio critic` on an export before delivery and inspect both sheets.

Sources: [Core Image contexts](https://developer.apple.com/documentation/coreimage/cicontext),
[AVFoundation buffer pool](https://developer.apple.com/documentation/avfoundation/avassetwriterinputpixelbufferadaptor),
[Core Image text generator](https://developer.apple.com/documentation/coreimage/cifilter-swift.class/textimagegenerator%28%29),
[Darwin getrusage](https://github.com/apple/darwin-xnu/blob/main/bsd/man/man2/getrusage.2),
[FFmpeg rawvideo](https://ffmpeg.org/ffmpeg-formats.html#rawvideo).
