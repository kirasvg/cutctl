# Sampled SDR signal scopes (K1)

```sh
./studio scopes original.mp4 --out projects/example/source-scopes --role source
./studio scopes rendered.mp4 --out projects/example/render-scopes --role rendered --duration 20 --fps 1
# Only if justified: fill missing tags with an explicit signal/range assumption.
./studio scopes untagged.mkv --out projects/example/assumed-scopes --assume-bt709 limited
```

MCP: `cutctl_scopes` has the same file/out/start/duration/fps/max_side/assume_bt709/role
arguments. It returns compact JSON; the fresh output directory contains `report.json`,
`bins.npz` and `scopes.png`. Existing directories are never overwritten. I/O failure can
leave partial artifacts in a newly created directory; no success/report is implied.

The first profile accepts **8-bit YUV BT.709 SDR**, with explicit matrix, transfer,
primaries and limited/full range. Missing tags require the named assumption; it cannot
override a known contradictory tag. HDR, other matrices, RGB/alpha, high bit depth and
known interlacing refuse. Unknown tags are not proof of BT.709, including on old exports.
This is not an HDR detector or colour calibration. Stream tags do not prove every frame's
metadata. There is no gamut/transfer conversion, tone mapping, EOTF or linear-light claim.

FFmpeg software decode uses a fixed BT.709 matrix and the **same input/output range**,
planar yuv444p, bilinear+bitexact resizing and no autorotation. Coded geometry and analysis
geometry are distinct; chroma upsampling/resizing affect measured samples. Source headers
are limited to 3840x2160 pixels and 8192 on either axis; max_side is 16..1920 (default 640).
One decoder, one bounded frame and fixed accumulators run under the shared-cache heavy
lease. Deadline is 90 seconds; stderr is drained with only a 4000-byte tail retained,
and publication requires 20 MB available space. Sampling is <=300 frames, duration <=300 seconds, fps
0.1..12; duration x fps must fit the frame budget. No whole-video frame array is retained.
These are working bounds, not certification of system/decoder memory pressure.

Input seek/duration bound demux/decode to the requested span (plus codec preroll).
Start is a seek offset relative to the container start; sampling is the retained-video
FFmpeg FPS grid. It may omit/duplicate original frames and
resize spatial detail. Requested span, actual frame count/pixel observations and filter
are recorded, with `exhaustive:false`. The grid is not an assertion of exact original PTS
or frame identity, particularly for VFR/offset starts. Do not infer full-source clipping
percentages from sampled/downscaled observations. Run a separate scope on a source and
export when comparing; the role is caller-declared and does not establish grading causality.
Source bytes are SHA256-bound before/after; changed source refuses publication. FFmpeg
version/filter and implementation hash identify the computation. Doctor exposes last
measured decode/accumulator health with code/executable freshness, not merely availability.

Signal units:

- Y waveform: raw 8-bit Y' codes 0..255 by **analysis** column. Nominal limited Y is
  16..235; full is 0..255. Foot/headroom is retained before RGB conversion.
- Normalize Y as (code-black)/(white-black), Cb/Cr as (code-128)/224 for limited or /255
  for full. This full-range extension is explicitly the tool's convention. Derive encoded
  R'=Y'+1.5748 Cr, B'=Y'+1.8556 Cb, G'=(Y'-.2126 R'-.0722 B')/.7152.
- RGB parade/histograms display nearest-even rounded 0..255 bins, **clamped for display**.
  Separate unclamped RGB minima/maxima and below/above-nominal fractions remain in the
  report. Each density panel/channel is normalized independently; brightness/line height
  is not a cross-panel count comparison. NPZ preserves exact integer bin counts.
- Vectorscope: raw Cb code on x, Cr code on y, center 128. Computed 75%/100% encoded-RGB amplitude targets use the BT.709 matrix. The skin-hue reference is the conventional positive YIQ I axis converted through RGB to BT.709 CbCr; it is not a biological target, skin detector or quality judgement. Waveform rails also show 0/50/100% nominal signal (not HDR luminance).
- Rail hits, excursions and dark-luma (normalized Y' <=0.01) fractions use **analyzed pixel
  observations** as denominator, including repeated frames. They are neutral counts,
  not proof of clipping, perceptual black, intent or delivery compliance. Quantization,
  out-of-gamut colours and deliberate whites/blacks can all produce these values.

`findings` is deliberately empty. No critic failure/warning is added before fixture and
human review establish an appropriate rule. Existing render/critic defaults are unchanged.
Charts and counts can help inspection; they do not judge a grade or how the edit feels.

References: [ITU-R BT.709-6](https://www.itu.int/rec/R-REC-BT.709-6-201506-I/en)
for encoded signal coefficients/nominal coding, and
[FFmpeg scale](https://ffmpeg.org/ffmpeg-filters.html#scale) for matrix/range controls.
