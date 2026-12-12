# Third-party notices

- Bundled typefaces retain their original SIL Open Font License notices in
  `fonts/OFL-*.txt`, including copyright and reserved font names.
- Hershey coordinate data retain `fonts/hershey/NOTICE.txt` and `ORIGIN.txt`.
  Preserve the original acknowledgements and format restriction.
- `sounds/impact-sounds` and `sounds/ui-audio` are Kenney's "Impact Sounds" and
  "UI SFX Set" (kenney.nl), released under CC0 1.0. Each folder keeps its
  `License.txt` and a `pack.json` with the source URL.
- Recipe sources and the origin of the editable glyph data are recorded in
  `recipes/PROVENANCE.md`.
- Separately installed dependencies include Python, NumPy, Pillow, FFmpeg
  and ffprobe. Optional workflows can use further local libraries, SDKs,
  models or tools. Those binaries and model weights are outside this tree.
- The optional raea adapter uses a separately installed FSL-1.1-ALv2 engine.
  The default transparent overlay workflow uses numbered PNGs and FFmpeg.

cutctl code is licensed under Apache-2.0. Original third-party notices
govern their respective material.

The review styling adapts the unslop design method by Damir Sokolovsky
(@heydamir), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
[Upstream method](https://github.com/heydamir/unslop).

The LibriSpeech evaluation excerpt is CC BY 4.0. Credit Vassil Panayotov,
Guoguo Chen, Daniel Povey and Sanjeev Khudanpur and the LibriVox readers.
The pinned excerpt was converted to mono PCM. See its
[provenance](protocol/fixtures/asr/PROVENANCE.json).
The astronaut test photograph is NASA public-domain material. See its
[provenance](protocol/fixtures/native/astronaut.PROVENANCE.json).
