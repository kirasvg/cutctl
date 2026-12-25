# Encoded-buffer grading reference (K2a)

`grade_lgg` is separate from the legacy `grade` effect. It requires
`"domain":"encoded_rgb_v1"` to make the working-domain assumption explicit.

```json
{"type":"grade_lgg","domain":"encoded_rgb_v1",
 "lift":[0.04,-0.03,0.01],"gamma":[1.1,0.9,1.2],"gain":[1.02,0.98,1.06]}
```

The working buffer is full-range encoded RGB produced by the existing decoder and
compositor. Its primaries and transfer are inherited, with no automatic conversion.
The operator applies numeric RGB adjustments in that buffer. This is an unmanaged
SDR finishing reference: it does not identify source colourimetry, linearise light,
transform gamuts, manage log/HDR or reproduce another application's colour wheels.
Managed input/working/output transforms remain a separate pipeline task. Prepare
source colour correctly before judging a grade; writing colour tags is not a transform.

| Control | Neutral | Range | Meaning |
|---|---|---|---|
| lift | 0 | -1..1 | Encoded black adjustment weighted by (1-x); white remains fixed before gain/power |
| gamma | 1 | 0.1..10 | Reciprocal power; greater than 1 brightens midtones |
| gain | 1 | 0..4 | Encoded multiplier before power |

Each control accepts a scalar for all channels, an RGB triple, or per-component
version-1 sparse scalar curves. The sparse clock is effect-local, including
`from_frame`/`to_frame` windows. Linear/hold segments stay inside their key bounds;
all key values are validated, including hidden intermediate keys. Other procedural
animation forms are initially refused by this operator.

For each RGB channel, in this order:

1. `x = clip(input, 0, 1)`.
2. `z = gain * (x + lift * (1-x))`.
3. `y = clip(max(z,0) ** (1/gamma), 0, 1)`.

Negative values are clipped before fractional power to prevent NaNs. Upper clipping
happens after power. This intentionally discards out-of-range RGB: it is not an
HDR/highlight-recovery transform. Straight alpha is copied unchanged, without
premultiply/unpremultiply. The reference takes finite float32/float64 RGB or RGBA
arrays and follows their dtype; the renderer normally supplies float32 RGB. Neutral
controls preserve an in-range buffer exactly, and the caller's input is not mutated.

Legacy `grade` retains its original exposure multiplier and direct gamma exponent;
there is no automatic parameter migration. RGB wheel conventions differ between
applications. See [Blender's colour-balance guide](https://docs.blender.org/manual/en/4.4/compositing/types/color/adjust/color_balance.html)
and the [OCIO CDL API](https://opencolorio.readthedocs.io/en/stable/api/transforms.html)
for other conventions, not numerical conformance targets for `grade_lgg`.

The effect is available in shot fx/post and the existing panel/clone colour-effect
path. The pure CPU reference preserves RGBA alpha; that does not add unsupported
sprite effects or change renderer compositing order. Static, unwindowed instances
can be baked by `studio lut`. Animated or windowed LGG LUT export refuses: a static
LUT cannot represent that timeline. Lattice-node tests do not guarantee a particular
error between LUT nodes, especially near clipped blacks or strong gamma changes.

`doctor` reports a small numeric identity/midtone fixture, with its scope stated.
The selftest compares an independent scalar oracle, neutral/alpha identity, bounds,
raw pixels, actual CLI and confined MCP, decoded chart exports and LUT nodes. These
checks establish numeric behaviour; visual intent, source colour interpretation,
banding and appearance on the delivery display still need inspection. Tone curves are documented below; HSL qualification is documented below; matching proposals and managed colour
transforms are later slices.

## Monotone master/RGB tone curves (K2b)

```json
{"type":"grade_curves","domain":"encoded_rgb_v1",
 "master":[[0,0],[0.3,0.15],[0.7,0.82],[1,1]],
 "red":[[0,0.02],[0.5,0.58],[1,1]],
 "blue":[[0,0],[0.6,0.5],[1,0.95]]}
```

The order is input RGB clipping to [0,1], **master independently on each RGB
channel**, then the red, green and blue channel curves respectively. An omitted
curve is identity. This is not a master-luminance or hue-preserving transform.
The same explicit unmanaged encoded-buffer domain, source colour assumptions
and straight-alpha contract as LGG apply; legacy grade and LGG math are unchanged.

Each static curve is 2..32 `[input,output]` pairs. Coordinates are finite numbers
in [0,1]; input endpoints must be exactly 0 and 1. Inputs strictly increase with
at least 1e-6 spacing; outputs must be nondecreasing. Plateaus are allowed.
Output endpoints may lift black or compress white. Interpolation is piecewise
linear, with no cubic overshoot or hidden smoothing. The tiny spacing bound avoids
unbounded slopes on effectively coincident knots. There is no temporal animation
of knots or use of the sparse keyframe syntax in this operator.

The CPU reference interpolates in float64 and casts final RGB to the input's
float32/float64 dtype. Alpha is copied unchanged; input is never mutated. Identity
curves, including redundant identity knots, preserve in-range buffers exactly.
Monotonic curves preserve ordering in each channel; they can still alter colour,
contrast and clipping by design. Mathematical monotonicity is not an aesthetic verdict.

Shot fx/post and the existing panel/clone colour-effect path support the operator.
`from_frame`/`to_frame` use the normal effect-window semantics; the knots themselves
are static encoded-value coordinates. Static unwindowed instances can be baked
with `studio lut`; windowed tone effects refuse export to a static LUT. Lattice
node checks do not guarantee error between nodes when a curve has sharp corners.

Schema checks structural ranges/shapes; semantic validation also enforces knot
ordering, spacing, endpoints and monotonicity (including nested effect paths).
The reference and tests explicitly validate these conditions rather than relying
on [NumPy interp](https://numpy.org/doc/stable/reference/generated/numpy.interp.html)
to detect unordered knots. `doctor` reports a small numeric interpolation fixture.
Tests compare independent scalar interiors/order, all ramp codes, monotonicity,
identity/alpha, clipping, real raw/encoded charts, CLI/confined MCP and LUT nodes.
Source interpretation, managed/HDR transforms, display/banding and visual intent
still need separate verification.

## Soft HSL colour qualifier (K2c)

```json
{"type":"grade_hsl","domain":"encoded_rgb_v1",
 "qualifier":{
   "hue":{"center":0.97,"radius":0.08,"softness":0.05},
   "saturation":{"min":0.2,"max":1,"softness":0.1},
   "lightness":{"min":0.2,"max":0.8,"softness":0.1}
 },
 "gamma":[1.2,1.1,1],"gain":[1.03,1,1],"mode":"grade"}
```

The qualifier selects colours, not objects or skin. It is computed from this
effect's clipped encoded-RGB input, before its LGG adjustment. Earlier effects
can therefore change the selection. The same explicit unmanaged domain and source
assumptions as the other graders apply; no colour-space conversion is performed.

At least one selector is required; omitted dimensions do not restrict the mask.
Every supplied selector is static, with all listed fields explicitly required.

- Hue is in turns, with center 0..1 (0 and 1 are equivalent), a fully selected
  core radius and outside softness. Radius + softness must be <=0.5. Distance is
  circular, so red selection can cross the 0/1 boundary.
- Saturation and lightness use HSL coordinates in 0..1, not HSV value or perceived
  luminance. The inclusive min/max core has weight 1. Softness extends outside
  that core; zero softness gives an explicit hard interval.
- Each falloff uses `smoothstep(t)=t*t*(3-2*t)` with t clamped to [0,1]. Selector
  masks multiply. Softness is in colour space, not a spatial feather or blur.
- When a hue selector is present, pixels with RGB chroma <=1e-12 are excluded.
  Grey has no defined hue and must not accidentally match red. Omit hue to select
  greys explicitly with saturation/lightness.

HLS conversion/intermediate mask math uses float64; the mask API returns float64
weights in [0,1]. The rendering effect retains input float32/64 dtype and straight
alpha. `mode: grade` blends the existing LGG result with clipped input by the
mask; neutral LGG preserves an in-range input exactly. LGG bounds and supported
per-component sparse animation are inherited. The selector itself is not animated.

Set `mode: matte` to render the mask as RGB grey for inspection, with alpha still
unchanged. Preview the mask on the actual footage before accepting the grade.
Normal effect windows apply. This is not a semantic mask, denoiser, spatial keyer
or tracked matte, and it provides no temporal stability/footage accuracy guarantee.

Schema and semantic checks reject missing/unknown selectors, bad ranges, invalid
mode/domain and temporal selector objects, including nested RGB-effect paths.
Initial `grade_hsl` LUT export explicitly refuses, even in mixed colour chains;
it will not silently omit the qualifier or promise unmeasured narrow-band LUT
accuracy. CPU rendering remains available.

[Python colorsys](https://docs.python.org/3/library/colorsys.html) uses HLS ordering
(hue, lightness, saturation); [W3C HSL](https://www.w3.org/TR/css-color-4/) describes
achromatic hue as powerless. They are numeric convention references, not a claim
of CSS source colour management. Independent tests cover conversion/selection,
wrap/grey/softness products, identity/alpha, raw/encoded matte previews, blend
behaviour, actual CLI/confined MCP and non-destructive LUT refusal.

## Pinned shot-match proposals

`studio match-grade` reads two **explicitly chosen exported RGB PNG samples**, not
whole shots. Choose the intended source and reference frame and prepare both in the
same declared `encoded_rgb_v1` interpretation and at the intended input FX stage.
Record their extraction time/frame and shot identity in your project plan. The CLI
requires the SHA-256 of each complete PNG; a changed sample refuses before fitting.
It reads the same bytes for hashing and decoding. Example:

```sh
./studio match-grade source-sample.png reference-sample.png \
  --source-sha256 <64-lowercase-hex> --reference-sha256 <64-lowercase-hex> \
  --domain encoded_rgb_v1 > match-proposal.json
```

MCP exposes `cutctl_match_grade` with the same five required fields. Workspace
confinement checks both paths. The command writes JSON to stdout and never changes
an edit or applies/accepts its proposal. A numerical candidate returns exit 0 with
`status: needs-review`; guarded fits return exit 1 with `status: refused` and a null
proposal. Bad pins/inputs return exit 1 with `status: error`.

The bounded profile requires opaque RGB PNGs, dimensions at least 8×8, at most
16,777,216 pixels and 32 MiB encoded. ICC profiles and EXIF orientation other than 1
are refused; prepare samples explicitly. PNG gamma/chromaticity tags are not
transforms. Raw encoded values are compared, without identifying a gamut/transfer.
The report records paths, bytes, file/pixel hashes, dimensions, NumPy/Pillow versions,
grid origin/strides/shape, candidate hash and a canonical report hash (computed before
adding that hash). Paths are local evidence and should be redacted before publishing.

Sampling takes every `ceil(width/128)`th column and `ceil(height/128)`th row from
(0,0), with no resizing or hidden crop; each sample needs at least 64 sampled pixels.
For each RGB channel, linear quantiles at 0, .1, .25, .5, .75, .9 and 1 are measured.
The five internal source/reference quantile pairs become static `grade_curves` knots,
with fixed endpoints (0,0) and (1,1). All RGB channels must have 10–90% spread >= .05,
strictly spaced x knots >= 1e-6, segment slopes .25–4, and adjusted/source 10–90%
contrast ratio .5–2. Newly clipped zero/one fractions must not grow by more than .005
per channel. Overall quantile MAE must not increase. These are conservative proposal
filters, not editorial quality thresholds or a universal matching score.

Diagnostics include before/after quantile error, source/reference/adjusted endpoint
fractions, and contrast ratios. All of these describe the sampled grid only, not
every pixel or timestamp; sparse grids can miss small or periodic features. Strictly increasing channel curves preserve each
channel's ordering and pixel positions; they can still alter hue, skin, relationships
between channels and the intended lighting. Spatially different pictures can share
histograms and pass. No Lab-distance, semantic, skin, temporal or perceptual acceptance
is claimed. Check the exact samples, intent and other frames, preview the explicit
candidate and choose whether to apply it through your normal guarded edit workflow.
Do not stack it on a different FX stage or assume one frame represents the shot.

The numeric method uses the installed local NumPy and Pillow; no model/download.
References: [NumPy linear quantiles](https://numpy.org/doc/stable/reference/generated/numpy.quantile.html)
and [Pillow image modes, loading and size](https://pillow.readthedocs.io/en/stable/reference/Image.html).

## Curves by hue, and effects inside a shape

`hue_curves` picks colours the way a colourist does. Hues are degrees or names (red, orange, yellow, green,
cyan, blue, purple, magenta, pink, skin). Greys never move.

```json
{"type": "hue_curves", "hue_vs_sat": [["green", 0.4]], "hue_vs_hue": [["orange", 8]], "lum_vs_sat": [[0, 0.3], [0.3, 1]]}
```

`hue_vs_sat` multiplies saturation, `hue_vs_hue` turns the hue in degrees, `hue_vs_lum` lifts or lowers it (-0.5 to 0.5).
`lum_vs_sat` and `sat_vs_sat` change saturation by brightness and by saturation. `width` is the reach of one hue point (30).

Any effect takes `within`, which limits it to a shape, or to the person:

```json
{"type": "grade", "exposure": 1.4, "within": {"shape": "ellipse", "box": [0.3, 0.2, 0.4, 0.4], "feather": 0.1}}
{"type": "grade", "saturation": 0, "within": {"shape": "subject", "invert": true}}
```

The `subject` shape works in a shot's `post` list only.

To make the shape follow something, run `cutctl follow clip.mp4 --what object --box X Y W H --edit my.edit.json --shot NAME --out track.json`: the report holds a
`within` with one row per tracked frame (`"rows": [[frame, x, y, w, h], ...]`) to paste in.

`grade.temperature` (-1 to 1) is white balance: it warms or cools every tone and keeps brightness. `warm` only
tints highlights, so on a dark shot it does nothing you can see.

## One look across several shots

```json
"adjust": [{"shots": "all", "except": ["title"], "fx": [{"type": "grade", "temperature": 0.2}]},
           {"from": "arrival", "to": "sunset", "post": [{"type": "film_grain", "amount": 0.03}]}]
```

Each entry runs after a shot's own effects. Remove the entry, or set `"off": true`, and every shot is back as it was.
