# SPDX-License-Identifier: GPL-3.0-or-later
"""What the 3D view needs to draw an asset, and where its preview is kept. (No Qt here: the phone app uses it too.)"""
import hashlib
import os

from . import paths
from .library import textures_for
from .naming import LABELS

SIZE = 320
LOOK = "4"                      # raise when previews should be drawn again
SHOWN = {"fbx", "obj", "gltf", "glb", "stl", "ply", "dae", "usd", "usda", "usdc", "usdz"}
# Opening a file takes far more memory than its size on the drive.
BIG = {"model": 100 << 20, "hdri": 120 << 20}       # no preview by itself over this
TOO_BIG = {"model": 400 << 20, "hdri": 160 << 20}   # not even when asked


def spec_for(asset, server, limit):
    """What view.js needs to draw an asset."""
    if asset.type == "material":
        maps = asset.maps()
        order = list(LABELS)
        pictures = [{"label": LABELS[k], "url": server.url(p, 4096), "small": server.url(p, 72)}
                    for k, p in sorted(maps.items(), key=lambda kv: order.index(kv[0]))
                    if not p.lower().endswith(".exr")]
        return {"type": "material", "maps": {k: server.url(p, limit) for k, p in maps.items()},
                "pictures": pictures}
    if asset.type == "model":
        files, sets = textures_for(asset)
        spec = {"type": "model", "ext": asset.ext, "model": server.url(asset.main),
                "files": {n: server.url(p, limit) for n, p in files.items()},
                "sets": [{"name": s["name"], "maps": {k: server.url(p, limit) for k, p in s["maps"].items()}}
                         for s in sets]}
        for f in asset.files[1:]:
            low = f[0].lower()
            path = os.path.join(asset.dir, f[0])
            if low.endswith(".mtl"):
                spec["mtl"] = server.url(path)
            elif low.endswith(".bin"):
                spec["files"][low] = server.url(path)
        if asset.ext in ("gltf", "obj"):        # their extra files can have any name
            try:
                for n in os.listdir(asset.dir):
                    if n.lower().endswith((".bin", ".mtl")):
                        spec["files"].setdefault(n.lower(), server.url(os.path.join(asset.dir, n)))
            except OSError:
                pass
        return spec
    if asset.type == "hdri":
        # the smallest size there is, it's plenty for a preview
        files = sorted(asset.files, key=lambda f: f[2] or 1 << 20)
        pick = files[0] if limit <= 1024 else next(
            (f for f in reversed(files) if f[2] <= 4096), files[0])
        return {"type": "hdri", "url": server.url(os.path.join(asset.dir, pick[0]))}
    return {"type": "image", "url": server.url(asset.main, 8192)}


def smallest(asset):
    """Bytes of the file that a preview would open."""
    if asset.type != "hdri" or len(asset.files) == 1:
        return asset.size
    try:
        return min(os.path.getsize(p) for p in asset.paths())
    except OSError:
        return asset.size


def cache_path(asset):
    key = f"{LOOK}|{asset.type}|{asset.main}|{asset.mtime}|{asset.size}|{len(asset.files)}|{asset.preview}"
    h = hashlib.sha1(key.encode("utf-8", "surrogateescape")).hexdigest()
    return os.path.join(paths.THUMBS, h[:2], h + ".png")
