# Zoetro

Zoetro is a local video editing engine for coding agents. It turns footage into
measurements, takes a JSON timeline, and renders a deterministic edit with audio stems.
Guarded changes support revision checks and undo.

| Workflow | What Zoetro does | Start with |
|---|---|---|
| Understand footage | Measure cuts, motion and speech and generate contact sheets | `zoetro perceive` |
| Edit | Apply guarded timing, picture and sound changes | `zoetro apply` |
| Finish colour and sound | Apply grades, effects and the audio mix from the timeline | `zoetro render` |
| Review | Watch the cut and leave notes on frames or ranges | `zoetro review` |
| Hand off to Resolve | Prepare source-linked OTIO cuts or a rendered-shot timeline | `zoetro resolve` |
| Deliver | Encode platform copies, a master, captions and a cover | `zoetro deliver` |

Requires Python 3.9+, NumPy, Pillow, FFmpeg and ffprobe. Optional native
perception features use macOS and Swift. Run `zoetro doctor` to check readiness.

Agents start with [AGENTS.md](AGENTS.md) and the [quick start](guides/agents-quickstart.md).
Use `zoetro` after local installation or `./studio` from the checkout. The
installed `studio` alias also works. Prefer `zoetro_*` for new MCP calls.

Try the [generated first cut](examples/README.md) in a fresh workspace. This
source distribution carries bundled [third-party notices](THIRD_PARTY_NOTICES.md).

Before contributing, enable the repository hook with
`git config --local core.hooksPath tools/hooks`. Run `python3 tools/check_public_tree.py` to check
the source tree for private material before staging changes.
