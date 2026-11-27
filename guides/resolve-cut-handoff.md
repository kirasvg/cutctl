# Offline source-linked Resolve cuts

```sh
./studio resolve project.edit.json --otio-handoff resolve-cuts
```

M2 writes a new directory with `timeline.otio` and a `handoff.json` receipt.
Source trims and available ranges use the original ProRes frame clock.
The receipt binds the edit, named source media and M1 evidence by hash.
The timeline points to the original files. Keep those files available
at the recorded paths. The command performs no app or Bridge action. For MCP, call
`zoetro_resolve` with `edit` and `otio_handoff` (the fresh bundle directory).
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
