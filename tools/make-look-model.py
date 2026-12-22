#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes the small model that search by look uses, out of Google's SigLIP 2 base (Apache 2.0).

    make-look-model.py siglip2_b32_256.npz gemma_tokenizer.model OUT [--exact] [--fit tools/look] [--write TAG]

--fit adds what train-look.py learned about 3D assets. Both files are at https://storage.googleapis.com/big_vision/ (siglip2/ and the top folder).
Writes see.onnx (pictures), read.onnx (words), pieces.npy + pieces.txt (what each word piece
means; only Latin letters, digits and signs are kept). Everything is stored in 8 bits, a quarter
of the size. --write puts the sizes and checksums in the app's files.json for the release called TAG;
without it they are compared with that file. Needs numpy, onnx, onnxruntime and sentencepiece."""
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import unicodedata

os.environ["ORT_DISABLE_TELEMETRY"] = "1"      # before onnxruntime loads
import numpy as np  # noqa: E402
import onnx  # noqa: E402
from onnx import TensorProto as T  # noqa: E402
from onnx import helper as h  # noqa: E402
from onnx import numpy_helper  # noqa: E402


class Graph:
    def __init__(self, inputs):
        self.nodes, self.weights, self.inputs, self.n = [], [], inputs, 0
        self.after = []         # the multiplication after each Gelu
        self.exact = []         # always kept exact

    def const(self, value):
        self.n += 1
        name = f"w{self.n}"
        self.weights.append(numpy_helper.from_array(np.asarray(value), name))
        return name

    def op(self, kind, *inputs, **attrs):
        self.n += 1
        out = f"x{self.n}"
        self.nodes.append(h.make_node(kind, [i if isinstance(i, str) else self.const(i) for i in inputs],
                                      [out], name=out, **attrs))
        return out

    def dense(self, x, kernel, bias):
        return self.op("Add", self.op("MatMul", x, kernel), bias)

    def norm(self, x, p, name):
        return self.op("LayerNormalization", x, p[name + "/scale"], p[name + "/bias"], axis=-1, epsilon=1e-6)

    def attend(self, q, kv, p, name, length_q):
        width = p[name + "/out/bias"].shape[0]
        heads, size = p[name + "/query/bias"].shape

        def side(x, which, order):
            y = self.dense(x, p[f"{name}/{which}/kernel"].reshape(width, width), p[f"{name}/{which}/bias"].reshape(-1))
            y = self.op("Reshape", y, np.array([1, -1, heads, size], np.int64))
            return self.op("Transpose", y, perm=order)
        a = self.op("MatMul", side(q, "query", [0, 2, 1, 3]), side(kv, "key", [0, 2, 3, 1]))
        a = self.op("Softmax", self.op("Mul", a, np.float32(size ** -0.5)), axis=-1)
        y = self.op("Transpose", self.op("MatMul", a, side(kv, "value", [0, 2, 1, 3])), perm=[0, 2, 1, 3])
        y = self.op("Reshape", y, np.array([1, length_q, width], np.int64))
        return self.dense(y, p[name + "/out/kernel"].reshape(width, width), p[name + "/out/bias"])

    def mlp(self, x, p, name):
        x = self.dense(x, p[name + "/Dense_0/kernel"], p[name + "/Dense_0/bias"])
        x = self.op("MatMul", self.op("Gelu", x, approximate="tanh"), p[name + "/Dense_1/kernel"])
        self.after.append(x)
        return self.op("Add", x, p[name + "/Dense_1/bias"])

    def blocks(self, x, params, prefix, length):
        depth = params[prefix + "/encoderblock/LayerNorm_0/scale"].shape[0]
        for i in range(depth):
            p = {k[len(prefix) + 14:]: v[i] for k, v in params.items() if k.startswith(prefix + "/encoderblock/")}
            n = self.norm(x, p, "LayerNorm_0")
            x = self.op("Add", x, self.attend(n, n, p, "MultiHeadDotProductAttention_0", length))
            x = self.op("Add", x, self.mlp(self.norm(x, p, "LayerNorm_1"), p, "MlpBlock_0"))
        return self.norm(x, params, prefix + "/encoder_norm")

    def save(self, x, path, exact, spare):
        x = self.op("LpNormalization", self.op("Reshape", x, np.array([-1], np.int64)), axis=0)
        width = 768
        self.nodes.append(h.make_node("Identity", [x], ["out"]))
        g = h.make_graph(self.nodes, "look", self.inputs, [h.make_tensor_value_info("out", T.FLOAT, [width])], self.weights)
        m = h.make_model(g, opset_imports=[h.make_opsetid("", 20)])
        m.ir_version = 9
        if exact:
            onnx.save(m, path)
            return
        from onnxruntime.quantization import QuantType, quantize_dynamic
        with tempfile.TemporaryDirectory() as d:
            onnx.save(m, d + "/m.onnx")
            quantize_dynamic(d + "/m.onnx", path, weight_type=QuantType.QInt8, per_channel=True,
                             reduce_range=True, op_types_to_quantize=["MatMul"], nodes_to_exclude=[self.after[spare]] + self.exact,
                             extra_options={"MatMulConstBOnly": True})


def see(p, path, exact, fit=None):
    kernel = p["img/embedding/kernel"].transpose(3, 2, 0, 1)
    grid = int(p["img/pos_embedding"].shape[1] ** 0.5)
    side = grid * kernel.shape[2]
    g = Graph([h.make_tensor_value_info("in", T.FLOAT, [1, 3, side, side])])
    x = g.op("Conv", "in", kernel, p["img/embedding/bias"], strides=list(kernel.shape[2:]))
    x = g.op("Transpose", g.op("Reshape", x, np.array([1, kernel.shape[0], -1], np.int64)), perm=[0, 2, 1])
    x = g.blocks(g.op("Add", x, p["img/pos_embedding"]), p, "img/Transformer", grid * grid)
    m = "img/MAPHead_0"
    x = g.attend(g.const(p[m + "/probe"]), x, p, m + "/MultiHeadDotProductAttention_0", 1)
    x = g.op("Add", x, g.mlp(g.norm(x, p, m + "/LayerNorm_0"), p, m + "/MlpBlock_0"))
    if fit is not None:
        x = g.op("MatMul", g.op("LpNormalization", x, axis=-1), fit.astype(np.float32))
        g.exact.append(x)
    g.save(x, path, exact, 5)       # 8 bits in block 5 spoils it: 0.82 alike with it, 0.99 without


def read(p, path, exact):
    length = p["txt/pos_embedding"].shape[1]
    g = Graph([h.make_tensor_value_info("in", T.FLOAT, [1, length, 768])])
    x = g.blocks(g.op("Add", "in", p["txt/pos_embedding"]), p, "txt/Encoder_0", length)
    x = g.op("Gather", x, np.array(length - 1, np.int64), axis=1)
    g.save(g.dense(x, p["txt/head/kernel"], p["txt/head/bias"]), path, exact, 0)     # the same for block 0 here


def latin(piece):
    return all(ord(c) < 128 or c == "▁" or unicodedata.name(c, "").startswith("LATIN") for c in piece)


def pieces(p, tokenizer, out):
    import sentencepiece
    sp = sentencepiece.SentencePieceProcessor(model_file=tokenizer)
    keep = []
    for i in range(sp.get_piece_size()):
        t = sp.id_to_piece(i)
        if i < 4 or sp.is_byte(i) or not (sp.is_control(i) or sp.is_unused(i)) and latin(t) and \
                not re.search(r"[\n\r]", t) and t == t.lower():
            keep.append(i)
    table = p["txt/Embed_0/embedding"][keep]
    scale = np.abs(table).max(1, keepdims=True) / 127
    np.save(os.path.join(out, "pieces.npy"), np.round(table / np.maximum(scale, 1e-12)).astype(np.int8))
    np.save(os.path.join(out, "scale.npy"), scale.astype(np.float32))
    with open(os.path.join(out, "pieces.txt"), "w", encoding="utf-8", newline="\n") as f:
        for i in keep:              # the earlier in the list, the sooner two pieces are joined
            f.write(sp.id_to_piece(i) + "\n")
    print(len(keep), "word pieces")


def main():
    weights, tokenizer, out = sys.argv[1:4]
    exact = "--exact" in sys.argv
    z = np.load(weights)
    p = {k[7:]: z[k] for k in z.files}
    os.makedirs(out, exist_ok=True)
    fit = None
    if "--fit" in sys.argv:
        learned = sys.argv[sys.argv.index("--fit") + 1]
        fit = np.load(os.path.join(learned, "fit.npy"))
        for name in ("labels.json", "labels.npy", "online.npz"):
            shutil.copy(os.path.join(learned, name), out)
    see(p, os.path.join(out, "see.onnx"), exact, fit)
    read(p, os.path.join(out, "read.onnx"), exact)
    pieces(p, tokenizer, out)
    if not exact:
        check(out)


def check(out):
    listed = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "opendex", "look", "files.json")
    made = {}
    for name in sorted(os.listdir(out)):
        with open(os.path.join(out, name), "rb") as f:
            made[name] = [os.path.getsize(f.name), hashlib.file_digest(f, "sha256").hexdigest()]
    if "--write" in sys.argv:
        with open(listed, "w") as f:
            json.dump({"release": sys.argv[sys.argv.index("--write") + 1], "files": made}, f, indent=1)
            f.write("\n")
        return
    with open(listed) as f:
        want = json.load(f)["files"]
    wrong = [n for n in {**want, **made} if want.get(n) != made.get(n)]
    if wrong:
        sys.exit(f"not the files the app expects: {', '.join(wrong)}\n{json.dumps(made, indent=1)}")


if __name__ == "__main__":
    main()
