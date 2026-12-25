# Third-party notices

- Bundled typefaces retain their original SIL Open Font License notices in
  `fonts/OFL-*.txt`, including copyright and reserved font names.
- Hershey coordinate data retain `fonts/hershey/NOTICE.txt` and `ORIGIN.txt`.
  Preserve the original acknowledgements and format restriction.
- `sounds/impact-sounds` and `sounds/ui-audio` are Kenney's "Impact Sounds" and
  "UI SFX Set" (kenney.nl), released under CC0 1.0. Each folder keeps its
  `License.txt` and a `pack.json` with the source URL.
- `vendor/openfilm` holds OpenFilm's HLG and PQ to SDR colour tables (MIT). Its
  `LICENSE` and `PROVENANCE.json` give the notice, source and hashes. The rotation
  method in `lib/motion.py` is a Python rewrite from the same project.
- Recipe sources and the origin of the editable glyph data are recorded in
  `recipes/PROVENANCE.md`.
- Separately installed dependencies include Python, NumPy, Pillow, FFmpeg
  and ffprobe. Optional workflows can use further local libraries, SDKs,
  models or tools. Those binaries and model weights are outside this tree.
- Downloaded only when asked for, never shipped: SigLIP 2 base (Google, Apache-2.0;
  ONNX files by onnx-community), ONNX Runtime (MIT) and tokenizers (Apache-2.0) with
  `find --setup`; lottie-web 5.13.0 (Airbnb, MIT) with `gfx --setup-lottie`; MODNet (Zhanghan Ke and
  others, Apache-2.0, code and model) and Pillow with `matte --setup`; Earshot (MIT) with `sounds --setup earshot`;
  the uisfx sounds (CC0, code MIT) with `sounds --setup uisfx`. Sound placement rules follow measurements published
  with the real-sfx skill (Clipwing, MIT); none of its code or sounds are copied. Models for
  `assist` are files you choose; Qwen3.5-4B, used for the measurements, is Apache-2.0.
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

The film, stills and sound on the project page (`docs/film/`) come from NASA's
"Artemis I Isolated Launch Views" (16 November 2022), public-domain material. NASA does
not endorse cutctl. See [docs/film/README.md](docs/film/README.md). The page's fonts in
`docs/fonts/` are Anton, Covered By Your Grace and IBM Plex, all under the SIL Open Font
License 1.1; the licence texts are beside them.
