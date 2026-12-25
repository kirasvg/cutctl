# Advisory local image search

Studio can rank frames in a short proxy against a query image. Run with an
independently provisioned ONNX Runtime CPU environment and the pinned
quantized SigLIP2 vision model. The model and runtime are separate local
dependencies.

For the verified macOS arm64 and CPython 3.12 setup, install from the
[hash-pinned dependency list](../requirements/visual-search-macos-arm64-py312.txt)
into the same virtual environment as Studio:

```sh
python -m pip install --require-hashes -r requirements/visual-search-macos-arm64-py312.txt
```

For an offline setup, add `--no-index --find-links /path/to/wheelhouse`.
Use the [pinned vision model](https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve/ba1f3b0843f24bc5417d38e19c37b287d719b2f4/onnx/vision_model_quantized.onnx)
as `vision.onnx`. Its length is 94,553,333 bytes and SHA-256 is
`5f2b401c1a4fc095702a5d45348e17ad46c4f87064085365b43c6e8eaa5c0070`.

```sh
studio search proxy.mp4 query.png --model vision.onnx --stride 12
```

The proxy can have up to 300 frames and 960 pixels per side. Select a stride
that yields up to 32 images. The report includes decoded frame ordinals,
presentation timestamps, model and input hashes, a visual similarity score
and an RGB histogram baseline. Check the shot before using a match in an
edit. Use `--cache-embeddings` to reuse the last gallery locally.

## Find a moment by describing it

```bash
cutctl find "a red car" footage/ --sheet found.jpg
```

Ranks moments against the words with a small local model, and searches transcripts for what was said. `cutctl find --setup` fetches
the model once (SigLIP 2, Apache-2.0, about 410 MB, checksummed, into `~/.cutctl/search`); nothing is uploaded.
Scores only rank moments against each other: there is always a best match, even when nothing fits, so look at the sheet.
