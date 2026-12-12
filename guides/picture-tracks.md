# Two picture tracks

Use `studio.picture-tracks/1` as the root of an `edit.json`. cutctl compiles
the tracks in memory when opening the edit. Edit the input clip or gap and run
the same commands again. Check JSON and render sidecars map generated shot spans
to input item IDs and source frames.

```json
{
  "schema": "studio.picture-tracks/1",
  "canvas": {"width": 960, "height": 540, "fps": 25},
  "frames": 100,
  "sources": {"a": "camera-a.mov", "b": "camera-b.mov"},
  "tracks": [
    {"id": "lower", "items": [
      {"id": "main", "kind": "clip", "frames": 100, "source": "a", "source_frame": 0}
    ]},
    {"id": "upper", "items": [
      {"id": "lead", "kind": "gap", "frames": 25},
      {"id": "cover", "kind": "clip", "frames": 50, "source": "b", "source_frame": 12, "opacity": 0.5},
      {"id": "tail", "kind": "gap", "frames": 25}
    ]}
  ]
}
```

After perceiving both sources and inspecting their contact sheets, check the edit
and use the regular render and critic workflow.

```sh
./studio check stack.edit.json --json
./studio render stack.edit.json --stills 24,25,74,75 --out review --scale 0.5
./studio render stack.edit.json --draft --workers 1 --out stack-draft.mp4
./studio critic stack-draft.mp4 --out stack-critic
```

The same document works with `cutctl_check` and `cutctl_render` over MCP. Use
`studio schema`, `studio catalog`, and `studio capabilities` for discovery.
The optional standalone compiler can still write a new shot-based derivative:
`python3 tools/compose_tracks.py stack.edit.json --out flat.edit.json`.

Track order is lower then upper. Each track explicitly covers the project
with positive-length half-open clip and gap ranges. A gap shows the lower
track, and two gaps show opaque black. The upper track uses static whole-frame
opacity and cutctl's existing panel blend in decoded, nonlinear RGB. For
example, half opacity blends each channel as 0.5 times the lower value plus
0.5 times the upper value. The compiler splits at the union of track
boundaries and advances each clip's source offset across those splits.

Picture sources are always muted. This profile requires matching 8-bit SDR
geometry, square pixels, matching zero-origin CFR, no rotation, at most
eight sources of up to 128 MiB, a maximum 30-second timeline, and up to 12
items per track. Canvas dimensions must be even, no larger than 1920 each
and 2,073,600 pixels total. FPS is an integer from 1 to 60. Source paths
are local and may be relative to the edit file. Keep the sources fixed for
subsequent renders.

For independent location sound, add the WAV path to `sources` and put up
to eight absolute `audio.clips` in the same edit. Use stereo PCM16 WAV at
48 kHz and an integer FPS that divides 48,000. Each clip needs a unique
`id`, `source`, and `dur_s`. Set `frame` to the zero-based timeline start
and `in_s` to the source start in seconds. Start, duration and media handles
must land on the frame grid. Audio can start before a picture boundary and
continue across it. Optional `gain_db`, `fade_s`, and `audio.target_lufs`
use the bounded [independent PCM profile](independent-audio.md).

The authored tracks support direct document editing. OEP mutation, OTIO and
Resolve handoff require separate track-aware support. Nesting, transitions,
embedded alpha and colour management remain outside this profile.
Run the decoded picture and PCM integration fixture with
`python3 -m unittest lib.tests.test_picture_tracks -v`.
