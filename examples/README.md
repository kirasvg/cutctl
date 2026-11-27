# First cut

A three-second square motion card introduces two type compositions over
moving rules. It shows how a complete Studio edit can use generated picture,
a fixed frame clock and bundled type. The edit, brief and concept are the
editable sources. The example uses the built-in neutral profile.

```sh
./studio check examples/first-cut.edit.json
./studio render examples/first-cut.edit.json --stills 12,36,59 --out review-stills
```

Inspect the three stills, then export and run the critic.

```sh
./studio render examples/first-cut.edit.json --workers 1 --out first-cut.mp4
./studio critic first-cut.mp4 --profile neutral --out review
```

The frame size is 720 × 720 at 25 fps. All picture comes from the edit's
generated layers. The example is silent. The critic reports its signal
checks. Inspect both review sheets to verify their framing.

`demo.edit.json` renders two deterministic title cards and a synthesized cue.
It uses generated backgrounds and shapes. Run `./studio eval` to check both examples
against their recorded frame fingerprints.
