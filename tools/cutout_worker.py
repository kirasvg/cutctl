"""Person mattes with MODNet for lib/cutout.py, for computers without Apple Vision. Runs in the add-on's own Python.
Usage: cutout_worker.py MODEL.onnx OUTDIR FRAME... (writes OUTDIR/<frame name>.png, 8-bit grey, same size)"""
import os, sys
import numpy as np, onnxruntime as ort
from PIL import Image
model, out, names = sys.argv[1], sys.argv[2], sys.argv[3:]
opt = ort.SessionOptions(); opt.intra_op_num_threads = min(4, os.cpu_count() or 1); opt.inter_op_num_threads = 1
net = ort.InferenceSession(model, opt, providers=["CPUExecutionProvider"])
feed = net.get_inputs()[0].name
for name in names:
    im = Image.open(name).convert("RGB")
    k = 512 / min(im.size)
    size = tuple(max(32, int(round(v * k / 32)) * 32) for v in im.size)
    x = np.asarray(im.resize(size, Image.BILINEAR), np.float32) / 127.5 - 1
    y = net.run(None, {feed: x.transpose(2, 0, 1)[None]})[0][0, 0]
    mask = Image.fromarray((np.clip(y, 0, 1) * 255 + .5).astype(np.uint8)).resize(im.size, Image.BILINEAR)
    mask.save(os.path.join(out, os.path.splitext(os.path.basename(name))[0] + ".png"))
print("done")
