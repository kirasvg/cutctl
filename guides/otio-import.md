# Cut-only OTIO import

`studio import-otio input.otio --out new-bundle --width 1080 --height 1920 --fps 25`
imports a deliberately small, flat OTIO JSON subset. `cutctl_import_otio` exposes the
same arguments over MCP. No OTIO Python package or application connection is needed.
Use a new directory; existing directories (including empty ones) are refused.

The bundle contains `edit.json`, source-linked canonical `timeline.otio`, and
`import-report.json`. The report is the completion receipt, published last. A crash or
I/O failure can leave an incomplete new directory without that receipt; choose another
output rather than reuse it. Input/media bytes are never modified. Media stays linked
at its absolute local path, not copied; move/relink deliberately before moving a bundle.

## Accepted profile

- One `Timeline.1` with an untrimmed `Stack.1`, exactly one `Track.1` of kind `Video`,
  containing sequential `Clip.1` cuts using local `ExternalReference.1` media.
- Explicit source ranges, zero timeline origin, positive exact integer-frame durations.
  RationalTime values/rates may be JSON floats, but conversion must land exactly on the
  requested frame grid. No snapping, timecode/VFR mapping or fractional timeline fps.
- Video sources must match timeline CFR, with verified zero-origin packet/frame mapping,
  existing SDR 8-bit source support and valid source handles. Picture is centre-cropped
  bicubically to the explicit canvas. Embedded Video audio is muted; it is never inferred.
- Up to eight additional Audio tracks, each one Clip optionally preceded by one Gap.
  Each audio clip starts at source time zero and is mono/stereo 48 kHz PCM. The Gap
  positions its start on the picture timeline, including across cuts. The clip must fit.
  **Nonzero audio source offsets refuse**; the current file-cue adapter cannot preserve
  them. Use a deliberately prepared PCM selection, not an importer that resets an offset.
- Foreign audio needs **both** `--audio-policy clip_fades --target-lufs -20` (choose an
  explicit target). cutctl applies its existing 12 ms cue-edge fades and loudness master.
  The report calls this a conversion, not sample-identical NLE audio. Picture-only imports
  default to -20 LUFS for the silent bus.
- Names and descriptive `comment`/`description` metadata are retained in the manifest.
  Duplicate cut names get readable suffixes in cutctl; IDs derive deterministically from
  input bytes and object pointers. Unknown metadata/fields, effects, markers, transitions,
  disabled objects, nesting, Video gaps, stack/track trims and remote URLs refuse.
- Limits: 4 MiB JSON, 128 picture clips, 120 s per source/timeline, 2 GiB per file;
  even canvas dimensions <=1920 and <=1080×1920 pixels, integer fps <=120 dividing 48000.

The existing exact canonical `oep.otio/0.1` profile can also be re-imported: IDs, source
proofs, focus, location audio and mastering are preserved, with no protected-feedback
migration. Explicit canvas/fps must match, and mastering overrides refuse. This path has
its own existing canonical audio contract; it is not a way to accept foreign extensions.
The old exporter/parser remains strict and unchanged.

## Evidence and losses

Each accepted construct is reported with its object pointer and disposition; cut and
cue rows include half-open source/timeline frame ranges and source SHA256. A refused CLI
or MCP call returns a partial inventory with `inventory_complete: false` and the failing
pointer, and creates no bundle for input/validation refusals. It does not pretend to list
all later unsupported objects after the first failure.

Import checks the semantic signature through cutctl reconstruction and canonical OTIO
reparse, then validates the cutctl candidate. That proves this subset's model round trip;
it does **not** prove Resolve/Premiere/FCP or another editor imports, displays, mixes or
saves it correctly. External-editor round trips remain `unverified`.

`studio check new-bundle/edit.json --json`, draft stills, a short draft and its critic
are the normal next checks. `studio execute new-bundle/timeline.otio --out new.mp4`
uses the independent FFmpeg executor on original sources. Review crop/colour, audio
joins and the master by eye and ear before real delivery; source-linked import has no
creative/human approval claim.

Time semantics follow the official [OTIO structure](https://opentimelineio.readthedocs.io/en/v0.18.1/tutorials/otio-timeline-structure.html)
and [time domains](https://opentimelineio.readthedocs.io/en/v0.18.1/tutorials/time-ranges.html).

## C1 incoming-only dissolve

The normal `studio import-otio` command also accepts an independently authored
`Transition.1` between two ordinary clips in a single silent Video track. The
transition must be `SMPTE_Dissolve`, with exact zero `in_offset` and 1–48 exact
whole frames of `out_offset`. The incoming shot and verified outgoing source
handle must both cover that interval. The timeline duration and clip starts
stay fixed. cutctl's existing dissolve blends at weights
`(i+1)/(n+1)` during the first `n` incoming frames. The receipt describes the
blend conversion. External editors may use a different curve or placement.

The output `timeline.otio` uses canonical `oep.otio/0.3`. The existing
`studio interchange EDIT --out PATH` command exports that profile, and
`studio import-otio` re-imports it while checking source hashes and ranges.
Use `studio render` for the dissolve. The independent executor, legacy OTIO
mutations, and legacy cutctl ripple trim refuse the dissolve profile.
Round trips through external editors have not been verified.

### Claude on host: native import check for C1

Generate a small H.264/yuv420p transition fixture and prepare the canonical
timeline from the checkout root:

```sh
C1_WORK=$(mktemp -d /tmp/studio-c1-host.XXXXXX)
ffmpeg -v error -f lavfi -i testsrc2=size=96x64:rate=25 -frames:v 50 -c:v libx264 -pix_fmt yuv420p "$C1_WORK/source.mp4" &&
python3 -c 'import json,sys; from lib.tests.test_otio_dissolve import fixture; print(json.dumps(fixture(sys.argv[1])))' source.mp4 >"$C1_WORK/input.otio" &&
./studio import-otio "$C1_WORK/input.otio" --out "$C1_WORK/bundle" --width 96 --height 64 --fps 25 &&
open -R "$C1_WORK/bundle/timeline.otio"
```

Use the approved disposable Resolve scratch project. Verify a 25-frame
timeline and a dissolve across frames [10,14), then reopen and check the
transition still exists. Record any curve or placement difference. Skip
rendering.
