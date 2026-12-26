# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads folders into the index. Runs as its own process (python -m opendex.scan ROOT...),
so a huge or slow drive never makes the window stutter. Prints one JSON line per folder that
changed: {"dir", "root", "assets"}; assets is null when the folder is gone.

A folder whose modification time is the same as last time isn't read again, so checking a
library that didn't change only costs one look per folder."""
import json
import os
import re
import sqlite3
import struct
import sys
import time
import urllib.parse

from . import archive, paths
from .naming import IMAGES, TEX_DIRS, group_folder, stem_ext

# raise when group_folder's rules change, so everything is grouped again
RULES = "3"
SKIP = {"node_modules", "__pycache__", "$recycle.bin", "system volume information", "lost+found",
        "__macosx"}


def open_index(path=None):
    path = path or paths.INDEX
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        return _open(path)
    except sqlite3.DatabaseError:
        for end in ("", "-wal", "-shm"):    # broken file: the index can always be made again
            try:
                os.remove(path + end)
            except OSError:
                pass
        return _open(path)


def _open(path):
    db = sqlite3.connect(path, timeout=30)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("CREATE TABLE IF NOT EXISTS dirs (path TEXT PRIMARY KEY, root TEXT, mtime INTEGER,"
                   " subdirs TEXT, assets TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        row = db.execute("SELECT value FROM meta WHERE key='rules'").fetchone()
        if not row or row[0] != RULES:
            db.execute("UPDATE dirs SET mtime=-1")
            db.execute("INSERT OR REPLACE INTO meta VALUES ('rules', ?)", (RULES,))
            db.commit()
    except sqlite3.DatabaseError:
        db.close()                          # Windows can't remove an open file
        raise
    return db


def exr_is_pano(path):
    """An .exr twice as wide as it's high, from its header."""
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
        if head[:4] != b"\x76\x2f\x31\x01":
            return False
        i = head.index(b"dataWindow\0box2i\0") + len(b"dataWindow\0box2i\0") + 4
        x0, y0, x1, y1 = struct.unpack_from("<4i", head, i)
        return x1 - x0 + 1 == 2 * (y1 - y0 + 1)
    except (OSError, ValueError, struct.error):
        return False


def text(name):
    """File names that aren't valid UTF-8 can't go into the index or JSON."""
    try:
        name.encode()
        return True
    except UnicodeEncodeError:
        return False


_PICTURE = re.compile(rb'[^\\/"\x00-\x1f<>|:*?]{1,150}\.(?:png|jpe?g|tga|tiff?|bmp|webp|exr|psd|dds)\b', re.I)


def pictures_in(path):
    """The names of the pictures a model file or .mtl asks for."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        data = f.read(1 << 18 if size > 8 << 20 else -1)
        if size > 8 << 20:                      # they're at the start or the end, the shape is between
            f.seek(-(2 << 20), 2)
            data += b"\n" + f.read()
    names = {m.decode("utf-8", "replace").strip().lower() for m in _PICTURE.findall(data)}
    if path.lower().endswith(".gltf"):
        names |= {urllib.parse.unquote(n) for n in names}
    # "map_Kd wood.png": the name comes after the last option
    return sorted(names | {n.rsplit(" ", 1)[-1] for n in names if path.lower().endswith(".mtl")})[:200]


def note_pictures(path, assets, names, subdirs):
    """Notes which pictures each model uses, if there are any near it. They are shown with it."""
    near = any(stem_ext(n)[1] in IMAGES for n in names) or any(d.lower() in TEX_DIRS for d in subdirs)
    if not near:
        try:
            near = any(d.lower() in TEX_DIRS for d in os.listdir(os.path.dirname(path)))
        except OSError:
            pass
    for a in assets if near else ():
        if a["type"] == "model" and a["ext"] in ("fbx", "gltf", "dae", "obj"):
            uses = set()
            for f in a["files"]:
                if stem_ext(f[0])[1] in ("fbx", "gltf", "dae", "mtl"):
                    try:
                        uses.update(pictures_in(os.path.join(path, f[0])))
                    except OSError:
                        pass
            if uses:
                a["uses"] = sorted(uses)


def read_dir(path):
    names, subdirs, times = [], [], {}
    with os.scandir(path) as it:
        for e in it:
            if e.name.startswith(".") or not text(e.name):
                continue
            try:
                if e.is_dir():
                    if e.name.lower() not in SKIP:
                        subdirs.append(e.name)
                else:
                    names.append(e.name)
            except OSError:
                continue
    assets = group_folder(os.path.basename(path) or path, names,
                          lambda n: exr_is_pano(os.path.join(path, n)))
    note_pictures(path, assets, names, subdirs)
    have, there = set(names), {d.lower() for d in subdirs}
    for n in names:
        if n.lower().endswith(".zip") and n[:-4].lower() not in there:
            a = archive.look_inside(os.path.join(path, n), have)
            if a:
                assets.append(a)
    for a in assets:
        try:
            times = os.stat(os.path.join(path, a["files"][0][0]))
            a["mtime"], a["size"] = int(times.st_mtime), times.st_size
        except OSError:
            a["mtime"] = a["size"] = 0
    return assets, sorted(subdirs, key=str.lower)


def scan(root, db, emit, full=False):
    """Walks root. Returns False if root isn't there (an unplugged drive keeps its index)."""
    if not os.path.isdir(root):
        return False
    known = {p: (m, s) for p, m, s in db.execute(
        "SELECT path, mtime, subdirs FROM dirs WHERE root=?", (root,))}
    seen, visited, stack, done = set(), set(), [root], 0
    while stack:
        path = stack.pop()
        try:
            st = os.stat(path)
        except OSError:
            continue
        if (st.st_dev, st.st_ino) in visited:       # a link back up the tree
            continue
        visited.add((st.st_dev, st.st_ino))
        old = known.get(path)
        if old and old[0] == st.st_mtime_ns and not full:
            subdirs = json.loads(old[1])
        else:
            try:
                assets, subdirs = read_dir(path)
            except OSError:
                if old:                             # can't be read right now: keep what we had
                    seen.add(path)
                continue
            # Changed just now: another change in the same tick of the drive's clock (2 seconds on
            # an exFAT stick) would look the same, so it's read once more next time.
            fresh = abs(time.time_ns() - st.st_mtime_ns) < 3 * 10**9
            db.execute("INSERT OR REPLACE INTO dirs VALUES (?,?,?,?,?)",
                       (path, root, -1 if fresh else st.st_mtime_ns, json.dumps(subdirs), json.dumps(assets)))
            emit({"dir": path, "root": root, "assets": assets})
            done += 1
            if done % 200 == 0:
                db.commit()
        seen.add(path)
        stack += [os.path.join(path, s) for s in reversed(subdirs)]
    if not os.path.isdir(root):                     # unplugged while reading
        db.commit()
        return False
    for path in known.keys() - seen:
        db.execute("DELETE FROM dirs WHERE path=? AND root=?", (path, root))
        emit({"dir": path, "root": root, "assets": None})
    db.commit()
    return True


def step_aside():
    """Only use the processor and the drive when nothing else wants them."""
    import ctypes
    if sys.platform == "win32":
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x40)      # idle
        return
    try:
        os.nice(14)
        if sys.platform != "linux":
            return
        call = {"x86_64": 251, "aarch64": 30}.get(os.uname().machine)
        if call:                                # ioprio_set(this process, idle)
            ctypes.CDLL(None).syscall(call, 1, 0, 3 << 13)
    except (OSError, AttributeError):
        pass


def main():
    step_aside()
    full = "--full" in sys.argv
    db = open_index()
    out = sys.stdout

    def emit(obj):
        out.write(json.dumps(obj) + "\n")
        out.flush()

    for root in [a for a in sys.argv[1:] if a != "--full"]:
        ok = scan(root, db, emit, full)
        emit({"done": root, "online": ok})


if __name__ == "__main__":
    try:
        main()
    except (BrokenPipeError, KeyboardInterrupt):
        pass
