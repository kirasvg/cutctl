# Rendered caption audit

Pair a cutctl render with its original caption sidecar explicitly:

```sh
./studio critic preview.mp4 --out critic --caption-pixel-audit preview.mp4.studio.json
```

The tool samples up to eight uniform frames and one midpoint per caption,
using the original CFR frame indices. It compares case- and
punctuation-normalized caption tokens with Vision's recognized text.
Readable matching and mismatching tokens, unexpected text, unread and
unknown frames are distinct. A title or visible text in footage can account
for an unexpected-text observation. The comparison is advisory and does
not establish reading time, intelligibility, contrast, or caption placement.

Look for `caption_pixel_audit` in `report.json` or add `--json` to print the
diagnostic envelope. The Markdown report summarizes the counts. The audit
has no effect on the critic verdict. For MCP, call `cutctl_critic` with
`file`, `out`, `caption_pixel_audit` (the explicit sidecar path), and
`json: true`. The original standalone tool remains available.

The sidecar has no original video digest. The report hashes the two
supplied inputs and identifies their pairing as caller-supplied. The first
profile accepts one active caption interval at a time, at most 16 intervals
and a proxy of at most 900 frames. An OCR backend error produces unknown,
including when the pixels visibly contain text.

Claude on host can run all four independent painted fixture checks:

```sh
STUDIO_REQUIRE_OCR=1 python3 -m unittest lib.tests.test_caption_pixel_audit -v
```
