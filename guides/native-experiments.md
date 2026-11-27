# Native readiness experiments

## VT super-resolution (I3 first part)

```
STUDIO_CACHE_DIR=/tmp/studio-native-probes ./studio upscale-probe
./studio upscale-probe --width 960 --height 540 --factor 4
```

Read-only SDK-26 **video** configuration/model query, not an upscaler. First call compiles
one bundled Swift helper; cached calls record compilation and probe times separately.
Doctor's `vt_upscale` row reads the cached, source/kernel-bound observation; it is not a
fresh readiness test and never promises processing health. Workspace mode is supported
with its cache inside the workspace. Invalid geometry refuses before any helper call.

Even source sides 64..1920 × 64..1080, factor 2 or 4, revision 1, normal quality. Supported
factors come from the runtime; this M3 reports **[4]**, and factor 2 cannot create a
configuration. Default 540×960/4 requests 2160×3840. Source 1080×1920 exceeds the video
height limit; no hidden rotation, image-mode switch or resizing is attempted. Output
geometry describes the request, not a generated file.

Reports processor/configuration support, supported formats/revisions/scales, model state
and fraction downloaded, source/destination attributes, OS/compiler/helper hashes and
explicit `native_processing:false`, `downloads_requested:false`, `processing_implemented:false`.
On this Mac the final 4× probe creates a configuration, but reports **download-required / 0**.
No model download, session start, pixel allocation, inference, media encode or output file.
Asset revision and download byte count are unknown; this API exposes neither here. The
6 GiB free-space floor prevents guessing an opaque asset's budget. No assets are bundled
or redistributed, and no new system terms are accepted.

No `deliver --upscale vt` implementation exists yet. Existing delivery resizing is unchanged.
To enable it later: establish exact asset size/provenance and disk/RAM fit, explicit asset
activation, then a ≤2 s proxy with measured allocation/processing/peak memory, repeated
output comparisons, cut resets and colour/alpha/time/audio contracts. Inspect detail and
temporal artifacts against ordinary resizing; a result must be labelled **upscaled**,
never recovered/original-detail 4K. Output dimensions alone cannot prove restored detail.
Do not promote to default or final from a readiness probe.

[Apple configuration/model documentation](https://developer.apple.com/documentation/videotoolbox/vtsuperresolutionscalerconfiguration)
and installed SDK-26 header `VTFrameProcessor_SuperResolutionScaler.h` checked 2026-11-26.
No external software/model download is required for this probe.

## Installed-only headless translation (K6 first part)

```
STUDIO_CACHE_DIR=/tmp/studio-native-translation ./studio translation-probe --source en --target es
STUDIO_CACHE_DIR=/tmp/studio-native-translation ./studio translation-probe --source en --target es --exercise
```

macOS **26.4+**, pinned **lowLatency** strategy, explicit bounded language tags. Normal
probe reads pair availability; it creates no session. `supported-not-installed` is distinct
from `installed`, `unsupported`, `unknown` and `not-probed`. These are the framework's
reported state **in the current environment**, not a global claim about language support.
The doctor row caches a source/kernel-bound observation for the selected pair, not all pairs.

`--exercise` is optional and accepts an English source only: fixed **Hello.**, never user
captions. It creates the non-UI `TranslationSession(installedSource:target:preferredStrategy:)`
only after **installed** status, requires `canRequestDownloads == false` and `isReady`,
then translates once and cancels the session. No UI translation task, preparation call,
asset request, download, account or credentials. A missing/unsupported pair blocks and
exits 1; successful query without exercise exits 0 even when the pair is unavailable.
A helper timeout/crash during exercise conservatively marks **request_outcome_unknown**,
with `translation_performed:null`; never automatically retry it or claim no translation.

Sample output is `generated_needs_review:true`; a greeting proves transport only, not
semantic accuracy, multilingual editorial quality or a word alignment. No caption IDs,
original text/language, intervals, words or edit JSON are changed. Caption timing and re-segmentation are outside the fixed greeting probe. The optional caption report below preserves originals and labels generated text for review.

On this sandbox's macOS 26.6.2, **en→es and en→hi report unsupported** with lowLatency.
The explicit en→es exercise returns **exercise-blocked**, creates no session and performs
no translation. This does not establish those languages are unsupported on the host.
**Claude on host:** run the two commands above (reuse the exact helper/cache path when
comparing results). If the pair is installed, retain the sample response/error and compare
readiness with actual headless execution. Otherwise leave it blocked; do not silently
activate language packs, change strategy, open an account or bypass OS UI/terms. A successful greeting verifies transport only.

[Apple pair states](https://developer.apple.com/documentation/translation/languageavailability/status),
[non-UI installed-source initializer](https://developer.apple.com/documentation/translation/translationsession/init(installedsource:target:))
and installed SDK-26 interface checked 2026-11-26. The API performs on-device translation;
this tool does not claim independently measured network isolation or model quality.

### Installed-only caption report

The optional next adapter uses caption intervals from a Zoetro render sidecar.
It returns a separate JSON report with the original and generated text in each
unchanged half-open interval. It does not edit the sidecar, edit file, or
assign translated word timings. The report is a review draft. Semantic
accuracy, line breaks, fit and read time must be reviewed.

```sh
STUDIO_CACHE_DIR=/tmp/studio-k6-cache ./studio translate-captions preview.mp4.studio.json --source en --target es
```

The helper checks the exact requested low-latency pair again before opening a
non-downloading session. At most 12 captions, 768 UTF-8 bytes per caption and
a 300 s end time are accepted. A failed or interrupted session publishes no
translated spans, and the result may record an unknown request outcome. There
is no automatic retry or pack installation. A successful native caption run
requires an installed pair and human review.
