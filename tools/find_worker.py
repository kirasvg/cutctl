"""Embeds pictures and words for lib/find.py. Runs in the search model's own Python, so onnxruntime never has to
match the Python that runs cutctl. Usage: find_worker.py JOB.json"""
import json, sys
import numpy as np, onnxruntime as ort
job = json.load(open(sys.argv[1]))
opt = ort.SessionOptions(); opt.intra_op_num_threads = 4; opt.inter_op_num_threads = 1
def unit(a): return (a / np.linalg.norm(a, axis=-1, keepdims=True)).astype(np.float32)
for row in job["images"]:
    s = globals().get("vis") or ort.InferenceSession(job["home"] + "/vision.onnx", opt, providers=["CPUExecutionProvider"]); vis = s
    x = np.load(row["in"]); out = []
    for k in range(0, len(x), 8):
        b = x[k:k + 8].transpose(0, 3, 1, 2).astype(np.float32) / 127.5 - 1
        out.append(s.run(["pooler_output"], {"pixel_values": b})[0])
    np.save(row["out"], unit(np.concatenate(out)))
vis = None
if job["texts"]:
    from tokenizers import Tokenizer
    t = Tokenizer.from_file(job["home"] + "/tokenizer.json")
    ids = np.zeros((len(job["texts"]), 64), np.int64)
    for i, w in enumerate(job["texts"]):
        e = t.encode(w.lower(), add_special_tokens=False).ids[:63] + [1]
        ids[i, :len(e)] = e
    s = ort.InferenceSession(job["home"] + "/text.onnx", opt, providers=["CPUExecutionProvider"])
    np.save(job["text_out"], unit(np.concatenate([s.run(["pooler_output"], {"input_ids": r[None]})[0] for r in ids])))
