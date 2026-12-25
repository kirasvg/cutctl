# Motion estimation and observed background plates (wave 3)

Wave 3 permits deterministic motion-compensated in-betweens from the owner's footage.
No learned video generation, depth model or AI fill is used. The dependencies remain numpy,
Pillow and the existing ffmpeg. The showcase is `examples/moves3.edit.json`, **The Room Has
Other Plans**; its source proxy, observed plate, hole map and review data live in
`projects/moves3/`. Run a short proxy first on the 8 GB Mac.

**Flow slow motion.** Use `"speed":0.5,"interpolation":"flow"` on video shots or panels.
Speed curves work too. Flow runs after scaling/cropping at render size, with ffmpeg
`minterpolate` MCI/AOBMC, bidirectional estimation, variable-size compensation and FDIFF
scene detection at threshold 5. Curves decode a fixed 4× edit-rate stream and sample their
integrated positions. The normal nearest/blend paths are unchanged. Flow requires forward
progressive video and speed within (0,1]; exact frame lists, image sequences, hold, reverse
and step should use the other interpolation modes. Review occlusions, fingers, fast limbs
and source cuts: classical interpolation can warp those. Failed flow decoding reports an
error instead of silently delivering black frames. Source-cut detection is a heuristic.
Prefer it to `"blend"` when a clip lacks real frames: on two real clips with every second frame removed and rebuilt,
flow came 1.5 and 4.6 dB closer to the real frames, and blending showed doubled faces and arms.

**Cutouts that flicker, and cutouts without a Mac.** Each frame is cut out alone, so an edge or a patch of
background can switch on for one frame. `"matte": {"steady": true}` compares each mask with two frames on either side
and keeps what they agree on wherever the picture itself hasn't changed. In a test with a known mask, flicker in still
parts fell by more than half and the outline stayed as accurate. A fast-moving limb is still judged frame by frame.

On a Mac the person comes from Apple Vision. On Linux run `cutctl matte --setup` once: it adds MODNet (Apache-2.0) and
its runtime, about 290 MB. The edit file stays the same. MODNet kept hair better on the clip we looked at, but let
bits of a busy wall through beside fast hands, and takes about 0.3 s a frame. It has only been run on a Mac so far
(`STUDIO_CUTOUT=modnet` forces it there), so check the first result on Linux. On Windows use it inside WSL.

**Morph cut.** Put `{"type":"morph","frames":6}` in the incoming shot's `transition`.
It holds the outgoing **last visible frame** and incoming **first frame** as endpoints;
it does not render an outgoing moving tail. Phase correlation registers the endpoints,
ffmpeg interpolates residual movement, then the registration shifts gradually. Use nearly
matching framings and short transitions. Render checks report the measured offset and warn
above 8% of the proxy's long dimension; `check` always asks for a visual review. It can warp
faces or fail on a pose/scale change. Keep titles off the interpolation endpoints: start
incoming titles after the morph. Source/audio schedules continue after the transition, so
review lip motion too. Morph/mosh are stream transitions, not standalone pairwise blend
functions. Both are capped at 48 transition frames and clipped to the incoming shot length.

**Observed background plates.**

```sh
./studio plate clip.mov --in 2 --out 6 --out-file projects/edit/room.png --samples 48 --matte 'mask/%04d.png'
```

`--matte` is optional; without it, cutctl computes only the sampled Apple Vision mattes.
Supplied masks are source-frame aligned, 1-based at the source frame rate; use a CFR proxy
when supplying them. Sample times snap to unique source frames, so a short span may use
fewer samples than requested. Choose 2–64 samples. Output is capped at 1080 wide / 1920
high, preserving source aspect. Masks are dilated before rejection. A median of **unmasked**
samples is computed in eight-row strips; full sample/matte storage uses temporary uint8 disk
maps, not a full float RGB stack. At the largest 64×1080×1920 case the two maps occupy
530,841,600 bytes; one median float strip is about 6.33 MiB, with additional working copies.

The camera must be still. cutctl measures clear, unmasked background patches and refuses
motion above 3 output pixels or insufficient reliable background texture. Common mask edges
are excluded from correlation because they otherwise create a false zero-motion estimate.
It writes `room.png`, `room.holes.png` and `room.json` with sample motion, confidence and
hole coverage. Never-observed pixels are marked as holes and filled by a smooth multi-scale
blend of the colours around them; that fill is **approximate**, not recovered scene detail. Above 2% holes the
report warns. Inspect the hole map and get a better take/plate when hidden detail matters.
No fully observed background means no recoverable plate.

**Source-backed backgrounds.** With `cutout:true`, put
`"background":{"source":"room","focus":[0.5,0.5],"transform":{"zoom":{"from":1,"to":1.15}},"fx":[{"type":"blur","radius":0.012}]}`
and name the image/video in `sources`. Background `fx` run before its transform and have
independent history. Transform uses the existing zoom/rotate/x/y units; values accept the
usual animation and measured-audio forms. Background video can start at `in_s`. Keep the
subject matte aligned to the foreground source. Background grading can match the person;
a deliberate soft background can keep a partial plate out of attention, but cannot recover
its missing texture.

**Dolly zoom and video parallax.**

- `"recipe":"dolly_zoom","recipe_params":{"plate":"room","amount":0.15,"frames":24,"direction":"in"}`
  zooms the background while the independently cut-out person holds size. Direction can
  be out. Amount is (0,1], and recipe duration is a positive whole frame count. The person
  already holds size, so the recipe uses subject scale 1: an extra inverse scale would
  incorrectly shrink the person. This is a post-production perspective effect, not a
  reconstructed 3D camera move.
- `"recipe":"parallax","recipe_params":{"plate":"room","travel":[0.04,0],"depth":0.5}`
  moves the person by travel and background by depth times travel. Depth is 0–1. The
  background gets a fixed overscan to hide moving edges. The recipe retains any background
  fx supplied on the shot. Source must be video or a frame sequence; single-photo hidden
  background fill stays out of scope.

**Clones from another source time.** On a cutout shot, use
`{"type":"clone","in_s":3.2,"offset":[0.25,0],"scale":0.9,"pivot":[0.5,1],"opacity":1,"flip":"horizontal","treat":true}`.
A person cut off by the bottom of the frame must shrink about the bottom edge (`pivot` y of 1)
and must not be lifted, or the cut shows as a straight line across their legs; `check` warns.
The same holds for shot `subject`.
It defaults to the shot source; `source` may name another source. A frozen source moment is
the default. `moving:true` plays from that moment at edit rate. Optional `matte` takes file,
start, source_aligned and cleanup like a shot. A source-aligned shot matte is reused when
it belongs to the same source; otherwise only needed clone frames are segmented. Clones
have independent decoders, footage effects and mattes. They draw in list order behind the
main person and over behind-subject layers/background. `treat:true` applies the shot's
outline/sticker treatments to each clone. Offset, pivot, scale, rotation and opacity animate;
flip applies to both person and matte. Zero opacity also hides treatments. Frozen fixed poses
are cached per clone. Each moving clone retains only its current source/matte, but each
extra decoder and full-frame composition still costs memory and time.

Clones belong at shot level. Position them with offset/scale/rotate, not sprite `at`, masks,
blend modes or entrance animations. Clone `fx` process source picture like panel fx;
a frozen source moment freezes those effects too. The source-time anchor is in seconds.

**Motion-feedback datamosh.** Use
`{"type":"datamosh","from_frame":0,"to_frame":12,"block":0.04,"amount":1,"mode":"bloom"}`
on shot or panel footage. Numpy block matching on a proxy (long side at most 160 px) measures
backward motion between consecutive clean frames, then moves a frozen reference along it.
Amount 0 returns clean picture exactly. Block size has a four-proxy-pixel minimum; local
search radius is at most 12 proxy pixels. Feedback is one uint8 RGB frame per instance
(6,220,800 bytes at 1080×1920) plus a tiny previous grayscale frame and transient work arrays.
`mode` is bloom. This is computed motion feedback rather than codec bitstream editing.
`{"type":"mosh","frames":10,"block":0.04}` carries the outgoing last frame through the
incoming motion and settles to clean picture at its end. Instances have separate history;
transitions join exactly at their clean end. Neither effect is supported on RGBA sprites.
Run the flashing check on each actual export: high-contrast movement can flash.

**Translation stabilization.** Use
`"stabilize":{"smooth":15,"crop":"auto"}` on a shot. It estimates global translation
on proxies with long side at most 320 px, smooths the path with a centered average, and
corrects picture **before** shot fx. Smooth may animate within 3–301; its evaluated frame
count is rounded to an odd centered window. Crop can be auto or none. Auto reports the zoom
needed to hide all measured offsets. Source-aligned supplied mattes receive the same sampling
transform; generated mattes are computed from corrected frames. A speed ramp and partial
render use the same nominal shot analysis, excluding transition tails. Cache files live beside
the edit in `.studio-cache/`, keyed by source identity, selection, dimensions and audio features.
The `studio.stabilization/1` algorithm version is part of the key; bump it if changing the
estimator. Only two small gray frames and a compact path/confidence list are retained.

This stabilizer handles translation, not rotation, rolling shutter or camera solving. A large
moving subject may dominate the estimate. Review the reported confidence and crop before
using it on a long take. Capture a cleaner take when a large zoom is needed.

## Experimental VideoToolbox flow (I1)

Keep `"interpolation":"flow"` for the existing FFmpeg minterpolate backend. To explicitly
request the experimental native backend on a **shot**, add `"flow_backend":"vt"`.
`"flow_backend":"ffmpeg"` is equivalent to the existing flow path. No explicit VT request
falls back to another backend. `./studio flow-probe` (MCP `cutctl_flow_probe`) reports
configuration support for 540×960; optional width/height select another probe geometry.
It compiles the helper on first use and does not process frames or install models.

The first VT profile requires macOS 15.4+ and successful native processing, **2–120 output
frames**, fixed speed **0.25 ≤ speed < 1**, integer edit FPS 1–120 matching the source's
nominal average/real rate tags, a frame-aligned `in_s`, and a next-frame source handle.
Canvas sides must be even, 64–1920, with <=2,073,600 pixels. Source is a regular <=2 GB
video, <=4K pixels, tagged progressive yuv420p/nv12 8-bit, square pixels and explicit
limited-range BT.709 matrix/transfer/primaries. Unknown/HDR/nonzero video-origin or missing
duration refuses. Curves, stills, sequences, holds, reverse, exact/grouped/stepped frames
and panels are outside this initial subset. Larger/slower cases retain the existing flow
or blend options. Nominal CFR tags are not an exhaustive source-PTS audit: the software
decoder samples its input FPS grid, and the report explicitly names that limitation.

VT revision 1 / quality / internally computed flow currently advertises **RGBA half-float**
on this M3. Transport therefore uses software-decoded RGB8, explicit inverse BT.709 OETF,
opaque linear BT.709 RGBA binary16, and a two-reference/one-destination frame window.
Output uses the forward OETF and rounds/clamps at the renderer's RGB8 boundary; nonfinite
values or unexpected alpha refuse, and out-of-linear-range channel counts are recorded.
The cached FFV1 RGB video is lossless with respect to those final RGB8 values. This is
an explicit colour/precision contract, not a claim of native quality or HDR support.
The CPU transfer fixture covers all 256 byte levels with zero round-trip error.

Speed is represented by a rational denominator <=1,000,000 within 1e-9 of the requested
number (otherwise refusal), with integer source-pair selection and Float32 interpolation
phase. Each pair submission is `random`, which clears VT's temporal cache; this prioritises
a simple correctness contract over a performance claim. Source/destination buffers are
retained until the asynchronous callback completes. No processing across shot boundaries
or automatic source-cut detection is supplied: review internal cuts/occlusions before use.

The shared native-heavy lease covers bounded source decode, processing and cache encode.
Raw spools are on disk and processed frame-by-frame, not retained as a full in-memory
video. Scratch preflight reserves 100 MB plus the calculated simultaneous spool/cache
budget. Decode/encode have 60-second deadlines each, processing 120 seconds, compilation
90 seconds; helper peak RSS is checked after every frame against 2 GiB. Those checks do
not certify instantaneous peak, GPU/OS-service memory or total 8 GB system fit.

The cache request binds source bytes and signal tags, rational timing, crop/size, working
precision, request revision/quality, helper source/binary/compiler, OS build/kernel,
Python/NumPy and FFmpeg identity/filters. Cached video bytes are hashed on reuse. Changed
inputs, partial output or native errors publish no candidate. `vt_flow` in the render
sidecar maps the request to its shot and reports cache hits separately from the original
generation. API/config support and a cache hit are not fresh processing health. Doctor
records the last measured native health, which can remain unavailable even when the
configuration probe succeeds. Hidden OS model revision/hash is unknown; uncached
regeneration after model/OS updates is not certified deterministic. Preserve verified
render/cache evidence for pinned work; no default/tolerance policy changes here.

Native processing, repeated fresh vs reference comparisons, occlusion/cut/limb quality
and human motion judgement remain unverified when the execution context cannot create a
session. `VTFrameProcessor.startSession` currently refuses in this sandbox despite support
being reported; no synthetic or simulated result is labelled successful native flow.

Primary API references: [configuration](https://developer.apple.com/documentation/videotoolbox/vtframerateconversionconfiguration.md),
[parameters](https://developer.apple.com/documentation/videotoolbox/vtframerateconversionparameters.md),
[frame lifetime](https://developer.apple.com/documentation/videotoolbox/vtframeprocessorframe.md),
[processor session/callback](https://developer.apple.com/documentation/videotoolbox/vtframeprocessor.md).

## Experimental translation shutter (I2)

A shot can opt into `"motion_exposure": {"backend":"translation-cpu", "shutter":0.5,
"samples":5}`. This adds an exposure approximation from the decoded current frame
under estimated **global translation**; it does not recover a scene’s instantaneous
irradiance or remove existing camera blur. Existing `motion_blur` remains a separate
directional smear. No automatic fallback or default substitution occurs.

`shutter` is the centered exposure duration in output-frame periods: 0.5 at 25 fps
is 20 ms. It must be in (0,1]. Samples are 3, 5 or 7 equally weighted **midpoints**
within `[-shutter/2,+shutter/2]`; they are integrated in linear BT.709 light, then
encoded/rounded/clamped to RGB8. Spatial sampling clamps at the current-frame edges;
newly exposed edge texture is not reconstructed. Order is source crop → exposure →
flip/mirror → shot FX → subject/layers/post (subject compositing is refused initially).

The first profile requires constant speed 1, nearest interpolation, fixed focus, a
plain progressive nominal-CFR source matching integer edit FPS 1..120, square pixels,
zero stream origin, 8-bit yuv420p/nv12 and explicit limited BT.709 range/matrix/transfer/
primaries. Output is 1..120 frames, even sides 64..960 and <=540×960 pixels; source
<=4K / 2 GB. Panels, retimes, holds, reverse, exact-frame lists, stepping, stabilization,
recipes and subject mattes are refused. Set a frame-aligned `in_s` >=1/FPS: there must
be one actual source frame **before and after** the output centers. Missing/truncated
handles refuse; the decoder never invents endpoint frames. This grid is nominal CFR,
not an exhaustive original-PTS audit.

An FFT estimator measures signed adjacent translation. Confidence <0.6, per-axis displacement
>16 px (or 1/8 the shorter side), aligned mean absolute RGB residual >0.02, or adjacent
velocity difference >0.75 px refuses the entire new cache. Shutter samples must also
be <=1 pixel apart along the measured velocity: if not, reduce shutter or choose
more samples (up to 7). This prevents accepting sparse comb trails as blur. Every shift/confidence/
residual and Python process peak RSS is in render checks `motion_exposure`; these
heuristics **do not certify** no small source cuts, local limb motion, parallax, or
occlusion. Real footage quality still needs visual review. This is a narrow opt-in
experiment, not general dense-flow blur or an approved final-quality default.

Decode and integration run sequentially, with raw RGB disk transport and a rolling
three-frame input window. Processing is cooperatively limited to 120 s and 2 GiB
Python process peak RSS (FFmpeg/system-family memory excluded); decode has a 60 s
owned-process deadline. Preflight keeps 6 GB disk free after bounded input/output
allocation. Validated RGB caches include source/implementation/FFmpeg/runtime/profile
identities and are checked before reuse; at most 187 MB per maximum-size request, so
changing requests can consume disk until preflight refuses. In a confined workspace, an
installed FFmpeg outside the workspace is identified by version/resolved-path/stat:
its byte hash is explicitly null rather than widening the read boundary. Unconfined
execution additionally hashes the executable bytes. No cache is published on
a failed motion guard or changed source. Cache hits are not fresh health measurements.

The reused source/transfer contract is the I1 contract. Alternatives and background:
[FFmpeg motion interpolation](https://ffmpeg.org/ffmpeg-filters.html#minterpolate),
[temporal frame averaging](https://ffmpeg.org/ffmpeg-filters.html#tmix), and
[BT.709 signal transfer](https://www.itu.int/rec/R-REC-BT.709/en). Neither plain frame
averaging nor a single-frame spatial smear is the same exposure approximation.

The OTIO+FFmpeg second executor refuses this shot extension; it does not silently
discard it. Reproduce synthetic measurements with
`python3 tools/bench_motion_exposure.py --out /tmp/i2-new-evidence --long`
(use a fresh output directory; omit `--long` for the one-second proxy only).

## Bringing real footage in

**HDR.** Phone clips in HLG or PQ are converted to SDR wherever cutctl decodes footage, through OpenFilm's tables
(`vendor/openfilm/`, MIT). SDR files are untouched. `perceive` says when a clip is HDR. Dolby Vision profile 5 is
refused: it has no plain HDR layer to convert. On two iPhone clips the colour balance matched Apple's own SDR
version; ours was about 10% brighter.

**Repairs**, per shot or panel: `"repair": {"deinterlace": true, "crop_bars": "auto", "straighten": -1.5}`
(`straighten` in degrees). `perceive` points out interlaced clips and burned-in black bars.

**Rotation.** `"stabilize": {"rotation": true}` also takes out roll. It is off by default because it crops a little more.

**Following something.** `"follow": {"keys": [[source seconds, x, y], ...]}` moves the crop with a subject.
`cutctl follow CLIP --what cursor|face|object --out track.json` measures the keys; for an object give `--point X Y` or
`--box X Y W H` at a moment. `--masks DIR` also writes a mask per frame for `shot.matte`, so any object can be cut
out. A thing held in a hand counts as part of the person: following it works, cutting it out alone doesn't.

**Hiding something.** `{"type": "redact", "box": [x, y, w, h], "mode": "pixelate"}` in `fx` (`blur`, `solid`). With
`cutctl follow ... --edit EDIT --shot NAME --hide pixelate` you get a moving box that stays on the subject. Watch the
whole shot before publishing: a tracker can slip for a frame, and `solid` is the only mode that can't be reversed.

**Enlarging (experimental).** `cutctl upscale CLIP --out BIG.mov --long-side 1920` uses Apple's on-device model on
macOS 26+. It draws plausible detail. On talking footage edges came out crisper but a plain resize measured slightly
closer to the true frames (SSIM 0.918 against 0.901), so compare before using it, above all on faces and small text.

## Green and blue screens

```json
{"name": "host", "source": "host", "chroma_key": true, "background": {"color": "#203040"}}
```

`true` finds green or blue by itself. Options: `screen`, `strength` (0.5; more removes more), `spill` (1; the screen's
colour taken off the person) and `region` (a mask; only what is inside it is kept). To put footage behind the
person, add a full-frame `panel` layer with `"behind_subject": true`. Text and shapes with `behind_subject` go behind too.
It was measured on generated screens with uneven light, noise and hair. Look at edges on your own footage.

## Noise, flicker and lens

`"repair": {"denoise": 0.5, "deflicker": true, "lens": -0.15}` on a shot. `denoise` (0 to 1) is slow: about a second a frame
at 1080p. `deflicker` evens brightness that pumps from frame to frame. `lens` (-0.5 to 0.5) bends lines straight:
negative for wide lenses that bulge. The frame is cropped where bending would leave empty corners.
