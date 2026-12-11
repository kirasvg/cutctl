# Contributing

Thanks for helping. Small, focused pull requests are easiest to review.

## Set up

```sh
git clone https://github.com/kirasvg/cutctl && cd cutctl
git config --local core.hooksPath tools/hooks   # runs the public-tree check before each commit
./studio doctor
./studio selftest
```

You need Python 3.9+, NumPy, Pillow, FFmpeg and ffprobe. Some tests need macOS and Swift;
on other systems they are skipped and the run says so.

## Before you open a pull request

1. `./studio selftest` passes.
2. `./studio eval` passes. If you changed how something renders on purpose, look at the
   frames in `evals/frames/`, then accept them with `./studio eval --update` and say so in
   the PR.
3. `python3 -m lib.agent_docs --write` if you added or renamed a command or MCP tool.
4. `python3 tools/check_public_tree.py` reports no private material.
5. Add a line to `CHANGELOG.md` for anything a user would notice.

## Adding to the library

New effects, layers and sounds are registered functions (`@fx`, `@layer`, `@sfx`) in
`lib/fx.py`, `lib/layers.py` and `lib/sfxlib.py`. Keep them deterministic (seeded) and
size them in fractions of the frame. They appear in `catalog` and `check` automatically.
See "Adding to the library" in [AGENTS.md](AGENTS.md).

## Rules the project keeps

- No AI-generated video. Picture comes from footage plus computed elements.
- Renders are deterministic: the same edit gives the same frames.
- Bundled fonts, sounds and models must be freely licensed, with provenance recorded in
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

By contributing you agree that your contribution is licensed under Apache-2.0, and you
agree to follow the [code of conduct](CODE_OF_CONDUCT.md).
