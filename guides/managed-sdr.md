# Managed SDR patch reference

`python3 tools/sdr_transform.py chart.json --source srgb --working display-p3 --output display-p3 --gamut reject`
converts a JSON array of normalized, encoded RGB triplets. The receipt names
the source, linear working and encoded output spaces. Supported spaces are
sRGB and Display P3, both with D65 white and the sRGB transfer curve.
An optional `--exposure-stops` multiplies the linear working RGB. Gamut
checks apply after conversion to the output primaries. Choose `--gamut clip`
explicitly to clamp and report out-of-gamut patches. A neutral, identical
source/working/output configuration returns the original numeric values.
The reference handles patch data. The separate shot effect below converts
declared PNG inputs to the video renderer’s colour encoding.

`python3 tools/sdr_transform_test.py -v` checks published primary anchors,
transfer/exposure, gamut policy, and round trips on a 256-step gray ramp
and four colour patches.

Source: [W3C colour conversion reference](https://www.w3.org/TR/css-color-4/#color-conversion-code).

## Grade an opaque PNG in a cutctl edit

Declare the RGB encoding explicitly. Use this as the first effect in
the shot's `fx` list, covering the whole shot:

```json
{"type":"grade_sdr","source_space":"display-p3","working_space":"display-p3","output_space":"bt709","gamut":"clip","exposure_stops":0.25}
```

`source_space` and `working_space` may each be `srgb` or `display-p3`.
The transform decodes the source transfer, applies exposure in linear
working RGB, converts to BT.709 primaries and clips before encoding
the BT.709 transfer. The normal video encoder writes BT.709 limited-range
video. Exposure is static within ±4 stops. Use cutctl check and render,
or the existing `cutctl_check` and `cutctl_render` MCP tools.

The input is one opaque RGB PNG up to 16 MiB and 2,073,600 pixels.
ICC, conflicting colour metadata, alpha and animated PNG inputs refuse.
The declaration establishes the source assumption. cutctl's usual crop
and resize happen before this grade. Video ingest, pixel-wide colour
management for overlays, P3 exports and HDR remain outside this effect.

Run `python3 -m unittest lib.tests.test_sdr_transform -v` for the rendered
chart and encoder-tag fixture. [ITU-R BT.709](https://www.itu.int/rec/R-REC-BT.709).
