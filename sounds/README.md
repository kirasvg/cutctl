# Sound packs

Put recorded sample packs here, one folder per pack, each with a `pack.json`:

```json
{"license": "CC0-1.0", "source": "https://kenney.nl/assets/impact-sounds", "author": "Kenney"}
```

or the pack's own LICENSE file. Cues then name `pack/file` without the extension, e.g.
`{"sample": "impact-sounds/impactMetal_heavy_*", "shot": "drop", "frame": 0}` (a trailing `*`
picks one of several takes from the cue's seed). `./studio sounds` lists every pack with its
licence. Packs can also live in `~/.studio/sounds` or any folder listed in `$STUDIO_SOUNDS`.

Only add packs whose licence lets the person use them in their videos. CC0 is simplest. See
`guides/sound.md`.
