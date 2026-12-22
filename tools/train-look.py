#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Teaches the look model about 3D assets, from the free (CC0) pictures and labels of Poly Haven
and ambientCG. SigLIP itself stays as it is: this learns one extra step after it, scored on
assets it has not seen, and which labels can be trusted.

    train-look.py MODEL WORK OUT

MODEL: made by make-look-model.py without --fit. WORK: a folder for the pictures (250 MB).
OUT gets fit.npy, labels.json, labels.npy and online.npz, for make-look-model.py --fit OUT.
Needs numpy, onnxruntime, PyQt6 and four processor cores for about five minutes."""
import collections
import concurrent.futures as futures
import json
import os
import re
import sys
import zlib

os.environ["OPENBLAS_NUM_THREADS"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import numpy as np  # noqa: E402

from opendex import online, paths  # noqa: E402
from opendex.look import model  # noqa: E402

FOLDS = 5
FEW = 12                        # a label needs this many examples
RIGHT = 0.5                     # how often a label must match the site's own labels
# not about how something looks, or too vague to be of use
JUNK = re.compile(r"\d|collection|backplates|smudge|^smear|footage|low poly|man made|africa|karoo|namaqua|^(photo|"
                  r"hdri|day|props?|even|used|cool|course|open|penny|plates?|partly|sheeting|random|rome|europe|"
                  r"chip|environment|view|uniform|straight|small|large|exterior|art|sport|race|walling|structures|"
                  r"infrastructure|surface|commercial|utility|empty|space|costal|weatherbeaten|sidewalk texture|"
                  r"natural|infinity|calm|serene|organic|raw|bare|course|durable|interior|material|texture|scan|"
                  r"photoscan(ned)?|seamless|tile?able|pbr|cc0)$")
SAME = {"wooden": "wood", "tiles": "tile", "tiled": "tile", "tiling": "tile", "bricks": "brick", "stones": "stone",
        "rocks": "rock", "gray": "grey", "rusted": "rust", "rusty": "rust", "mossy": "moss", "mosscovered": "moss",
        "planks": "plank", "trees": "tree", "plants": "plant", "leaves": "leaf", "clouds": "cloudy", "sun": "sunny",
        "skies": "sky", "pavers": "paving", "paved": "paving", "cracks": "cracked", "scratches": "scratched",
        "woven": "weave", "windows": "window", "buildings": "building", "cloth": "fabric", "textile": "fabric",
        "dusted": "dusty", "aged": "old", "timeworn": "worn", "plastered": "plaster", "outdoors": "outdoor",
        "patterned": "pattern", "natural wood grain": "wood grain", "natural grain": "wood grain",
        "natural wood": "wood", "raw wood": "wood", "wooden planks": "plank", "stripes": "striped", "slates": "slate",
        "plasterconcrete": "plaster", "plaster-concrete": "plaster", "paint": "painted", "veneer wood": "veneer", "natural veneer": "veneer",
        "wooden floor": "wood floor", "wooden flooring": "wood floor", "cracked cement": "cracked",
        "metal sheet": "metal", "pavement patterned": "paving", "tree bark": "bark", "tree trunk": "trunk",
        "footsteps": "footprints", "shelves": "shelf", "ground cover": "ground", "shoreline": "shore"}
PLACE = {"outdoor", "indoor", "urban", "nature"}        # says something about an HDRI or model, not a texture


def pictures(work):
    """[(id, type, family, labels, picture, flat picture or None)]"""
    paths.ONLINE = work
    items = [i for name in online.SOURCES for i in online.LISTS[name]()[0]]

    def fetch(i):
        flat = os.path.join(work, "flat", i.key + ".webp")
        try:
            pic = online.thumb(i)
        except OSError:
            return None
        if i.source == "Poly Haven" and i.type == "material" and not os.path.exists(flat):
            try:
                data = online.get(f"https://cdn.polyhaven.com/asset_img/map_previews/{i.key}/{i.key}_diff_1k.jpg?width=384")
                os.makedirs(os.path.dirname(flat), exist_ok=True)
                with open(flat, "wb") as f:
                    f.write(data)
            except OSError:
                pass
        tags = {" ".join(t.lower().split()) for t in i.tags if t != i.key}
        tags = {SAME.get(t, t) for t in tags if not JUNK.search(t)}
        # "Bricks 075 A" and "Bricks 075 B" must never be on both sides of a test
        family = " ".join(re.sub(r"\d+|\b[a-z]\b", " ", re.sub(r"(\d+)", r" \1 ", i.name.lower())).split())
        return i.id, i.type, family, tags, pic, flat if os.path.exists(flat) else None
    with futures.ThreadPoolExecutor(6) as pool:
        return [r for r in pool.map(fetch, items) if r]


def see(job):
    folder, files = job
    eyes = model.Eyes(folder)
    out = []
    for f in files:
        rgb = model.square(f)
        out.append(eyes.see(rgb) if rgb else np.zeros(model.SIZE, np.float32))
    return np.array(out)


def fit(x, t, y, steps=150, lr=1e-3, stay=1e-3):
    """The extra step: a matrix, kept close to changing nothing, that brings pictures nearer to
    their own labels than to all the others."""
    same = np.eye(x.shape[1], dtype=np.float32)
    w, m, v = same.copy(), np.zeros_like(same), np.zeros_like(same)
    often = y.mean(0).clip(1e-5, 1)
    base, start, b = (x @ t.T).mean(0), np.log(often / (1 - often)) - 1, np.zeros(len(t), np.float32)
    mb, vb = np.zeros_like(b), np.zeros_like(b)
    for i in range(1, steps + 1):
        guess = 1 / (1 + np.exp(-np.clip(40 * ((x @ w) @ t.T - base) + start + b, -30, 30)))
        off = (guess - y) / len(x)
        g, gb = 5 * (x.T @ off) @ t + stay * (w - same), off.sum(0)
        m, v = .9 * m + .1 * g, .99 * v + .01 * g * g
        mb, vb = .9 * mb + .1 * gb, .99 * vb + .01 * gb * gb
        w -= lr * (m / (1 - .9 ** i)) / (np.sqrt(v / (1 - .99 ** i)) + 1e-8)
        b -= .02 * (mb / (1 - .9 ** i)) / (np.sqrt(vb / (1 - .99 ** i)) + 1e-8)
    return ((w + same) / 2).astype(np.float32)          # halfway: words it wasn't taught stay good


def order_score(s, y):
    """How far up the right ones come (average precision), for every word."""
    y = np.take_along_axis(y, np.argsort(-s, 0), 0)
    p = np.cumsum(y, 0) / np.arange(1, len(y) + 1)[:, None]
    return np.where(y.sum(0) >= 2, (p * y).sum(0) / np.maximum(y.sum(0), 1), np.nan)


def test(job):
    x, t, y, held, hidden = job
    w = fit(x[~held], t[~hidden], y[~held][:, ~hidden])
    before, after = x[held] @ t.T, model.unit(x[held] @ w) @ t.T
    a, b = order_score(before, y[held]), order_score(after, y[held])
    return [np.nanmean(v[h]) for h in (~hidden, hidden) for v in (a, b)]


def held_out(job):
    x, t, y, held = job
    return model.unit(x[held] @ fit(x[~held], t, y[~held])) @ t.T


def main():
    folder, work, out = sys.argv[1:4]
    os.makedirs(out, exist_ok=True)
    rows = pictures(work)
    n = len(rows)
    files = [r[4] for r in rows] + [r[5] for r in rows if r[5]]
    of = np.array(list(range(n)) + [i for i, r in enumerate(rows) if r[5]])
    print(n, "assets,", len(files), "pictures", flush=True)
    with futures.ProcessPoolExecutor(4) as pool:
        kept = os.path.join(work, "seen.npy")       # delete it after changing the model or the pictures
        if not os.path.exists(kept):
            np.save(kept, np.concatenate(list(pool.map(see, [(folder, files[i:i + 200])
                                                             for i in range(0, len(files), 200)]))))
        x = np.load(kept)
        count = collections.Counter(t for r in rows for t in r[3])
        names = sorted(t for t, c in count.items() if c >= FEW)
        words = model.Words(folder)
        t = np.array([model.ask(words, w) for w in names])
        y = np.array([[w in rows[i][3] for w in names] for i in of], np.float32)
        kind = np.array([rows[i][1] for i in of])
        fold = np.array([zlib.crc32(rows[i][2].encode()) % FOLDS for i in of])

        tests = list(pool.map(test, [(x, t, y, fold == k, np.random.RandomState(k).rand(len(names)) < .25)
                                     for k in range(FOLDS)]))
        a = np.mean(tests, 0)
        print(f"on unseen assets: words it was taught {a[0]:.3f} -> {a[1]:.3f}, "
              f"words it was not taught {a[2]:.3f} -> {a[3]:.3f}", flush=True)
        s = np.zeros_like(y)
        for k, part in enumerate(pool.map(held_out, [(x, t, y, fold == k) for k in range(FOLDS)])):
            s[fold == k] = part
    labels, hits, given, there = [], 0, 0, 0
    for j, name in enumerate(names):
        bars = {}
        for type_ in ("material", "model", "hdri"):
            mine = kind == type_
            if y[mine, j].sum() < FEW or type_ == "material" and name in PLACE:
                continue
            o = np.argsort(-s[mine, j])
            right = np.cumsum(y[mine, j][o]) / np.arange(1, len(o) + 1)
            good = np.nonzero(right[4:] >= RIGHT)[0]
            if len(good):
                last = good[-1] + 4
                bars[type_] = round(float(s[mine, j][o[last]]), 4)
                hits, given = hits + right[last] * (last + 1), given + last + 1
            there += y[mine, j].sum()
        if bars:
            labels.append({"name": name, "from": bars, "row": len(labels), "word": j})
    print(f"{len(labels)} labels; on unseen assets {hits / given:.0%} of the labels given are also on the website, "
          f"{given / len(files):.1f} for each picture, {hits / there:.0%} of the website's labels found")
    w = fit(x, t, y)
    np.save(os.path.join(out, "fit.npy"), w.astype(np.float16))
    np.save(os.path.join(out, "labels.npy"), t[[i.pop("word") for i in labels]].astype(np.float16))
    with open(os.path.join(out, "labels.json"), "w") as f:
        json.dump([{"name": i["name"], "from": i["from"]} for i in labels], f, indent=0)
        f.write("\n")
    final = model.unit(x[:n] @ w)
    np.savez(os.path.join(out, "online.npz"), ids=np.array([r[0] for r in rows]), v=model.pack(final))


if __name__ == "__main__":
    main()
