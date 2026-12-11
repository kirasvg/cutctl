# Offline source-linked Resolve cuts

```sh
./studio resolve project.edit.json --otio-handoff resolve-cuts
```

M2 writes a new directory with `timeline.otio` and a `handoff.json` receipt.
Source trims and available ranges use the original ProRes frame clock.
The receipt binds the edit, named source media and M1 evidence by hash.
The timeline points to the original files. Keep those files available
at the recorded paths. The command performs no app or Bridge action. For MCP, call
`cutctl_resolve` with `edit` and `otio_handoff` (the fresh bundle directory).
A confined workspace allows only the offline mode. The standalone compiler
remains available.

This first profile accepts up to 32 forward plain cuts, a 25 fps timeline
up to 30 seconds and progressive, zero-origin ProRes 422 HQ MOV originals
with a single picture stream, square pixels and canvas-matching dimensions.
It refuses transforms, audio, layers, transition and speed changes, and
feedback or planning sidecars. Use the existing documented baked handoff
where its contract applies. The offline bundle is complete only when
`handoff.json` exists.

Claude on host can prepare the generated matrix fixture without opening
Resolve:

```sh
M2_WORK=$(mktemp -d /tmp/studio-m2-host.XXXXXX)
python3 tools/resolve_cut_handoff_test.py --fixture-out "$M2_WORK/fixture"
./studio resolve "$M2_WORK/fixture/edit.json" --otio-handoff "$M2_WORK/bundle"
open -R "$M2_WORK/bundle/timeline.otio"
```

Import the revealed file through Resolve's **File → Import → Timeline** in
a newly created disposable scratch project only. Verify a 25 fps timeline
with 44 frames, cut at frame 20, and source starts 10 and 40. Check the
picture is online and inspect both cut sides. Live app import and
persistence are separate from OpenTimelineIO parser checks. Do not render
or change an existing project.

Source ranges follow [OpenTimelineIO's time model](https://opentimelineio.readthedocs.io/en/latest/tutorials/time-ranges.html).

## Measured Resolve units (W2, Resolve 21.2)

`tools/resolve_matrix_probe.py` measured these in a disposable scratch
project with no render. The source is 1280×720, fitted to each timeline.
The probe writes one `report.json` per timeline. Every fit
is linear within one pixel unless the table says otherwise. Neither
handoff writes transforms yet: the offline cut profile refuses them and
the baked handoff ships finished frames. The table records what a
future transform profile can rely on.

| Property | 1920×1080 | 1080×1920 | Reading |
|---|---|---|---|
| Pan | +1.0 px/unit | +1.0 px/unit | timeline pixels |
| Tilt | −1.0 px/unit | **−0.318 px/unit** | timeline pixels, sign flipped (up is positive). The portrait value is close to (1080/1920)² = 0.316. Resolve refused `timelineUseVerticalResolution` from script, which may explain it. Refuse portrait tilt until a re-probe confirms it |
| AnchorPointX / Y | 0.151 / −0.150 px/unit at zoom 0.85 | 0.145 / **no evidence** | moves the picture by (1 − zoom) × anchor. Refuse portrait AnchorY until re-probed |
| Crop L/R, T/B | ±0.707, ±0.734 px/unit at zoom 0.72 | ±0.709 at zoom 0.72 | about zoom × units in timeline pixels |
| ZoomX / ZoomY | 953 / 535 px per unit of marker span | 535 / 302 | a plain multiplier on the fitted source (fit 1.5 landscape, 0.844 portrait) |

| Row | Status |
|---|---|
| Speed change (`SetProperty("Speed")`) | not scriptable: refused, duration unchanged |
| Fusion comp (`AddFusionComp`) | scriptable |
| Text+ title (`InsertFusionTitleIntoTimeline("Text+")`) | scriptable |
