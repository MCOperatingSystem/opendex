# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns pictures and words into numbers that can be compared, with Google's SigLIP 2 base
(Apache 2.0) made four times smaller. Runs on one processor core of this computer."""
import os

# onnxruntime reports its use to Microsoft unless this is set before it loads
# (its own disable_telemetry_events() comes too late: tested with 1.32)
os.environ["ORT_DISABLE_TELEMETRY"] = "1"

import numpy as np  # noqa: E402
import onnxruntime  # noqa: E402

SIDE = 256
SIZE = 768
_LENGTH = 64


def _session(path):
    o = onnxruntime.SessionOptions()
    o.intra_op_num_threads = o.inter_op_num_threads = 1
    o.enable_cpu_mem_arena = False
    o.log_severity_level = 3
    return onnxruntime.InferenceSession(path, o, providers=["CPUExecutionProvider"])


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


def pack(v):
    """In 8 bits each: 768 bytes for a picture."""
    v = np.asarray(v, np.float32)
    return np.round(v * (127 / np.maximum(np.abs(v).max(-1, keepdims=True), 1e-9))).astype(np.int8)


def square(path):
    """The picture as SIDE x SIDE x 3 bytes, all of it, on grey. None if it can't be read."""
    from PyQt6.QtCore import QRectF
    from PyQt6.QtGui import QImage, QPainter

    from ..server import read_image
    img = read_image(path, SIDE)
    if img.isNull():
        return None
    s = img.size().toSizeF() * (SIDE / max(img.width(), img.height()))
    whole = QImage(SIDE, SIDE, QImage.Format.Format_RGB888)
    whole.fill(0xFF808080)
    p = QPainter(whole)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.drawImage(QRectF((SIDE - s.width()) / 2, (SIDE - s.height()) / 2, s.width(), s.height()), img)
    p.end()
    bits = whole.constBits()
    bits.setsize(whole.sizeInBytes())
    return np.frombuffer(bytes(bits), np.uint8).reshape(SIDE, -1)[:, :SIDE * 3].tobytes()


class Eyes:
    def __init__(self, folder):
        self.net = _session(os.path.join(folder, "see.onnx"))

    def see(self, rgb):
        """rgb: SIDE x SIDE x 3 bytes."""
        x = np.frombuffer(rgb, np.uint8).reshape(1, SIDE, SIDE, 3).astype(np.float32) / 127.5 - 1
        return self.net.run(None, {"in": x.transpose(0, 3, 1, 2)})[0]


class Words:
    def __init__(self, folder):
        self.net = _session(os.path.join(folder, "read.onnx"))
        with open(os.path.join(folder, "pieces.txt"), encoding="utf-8", newline="\n") as f:
            self.ids = {p: i for i, p in enumerate(f.read().split("\n")[:-1])}
        self.table = np.load(os.path.join(folder, "pieces.npy"), mmap_mode="r")
        self.scale = np.load(os.path.join(folder, "scale.npy"))

    def cut(self, text):
        parts = list(" ".join(text.lower().split()).replace(" ", "▁"))
        while len(parts) > 1:
            best = min(range(len(parts) - 1), key=lambda i: self.ids.get(parts[i] + parts[i + 1], 1 << 30))
            if parts[best] + parts[best + 1] not in self.ids:
                break
            parts[best:best + 2] = [parts[best] + parts[best + 1]]
        ids = []
        for p in parts:
            if p in self.ids:
                ids.append(self.ids[p])
            else:
                ids += [self.ids[f"<0x{b:02X}>"] for b in p.encode()]
        return ids[:_LENGTH - 1] + [1]          # 1 ends the text, 0 fills up

    def read(self, text):
        ids = self.cut(text)
        ids += [0] * (_LENGTH - len(ids))
        x = self.table[ids].astype(np.float32) * self.scale[ids]
        return self.net.run(None, {"in": x[None]})[0]


ASK = ("{}", "a photo of {}.", "{} texture", "a 3d render of {}.")


def ask(words, text):
    return unit(np.mean([words.read(a.format(text)) for a in ASK], 0))
