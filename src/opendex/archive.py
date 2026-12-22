# SPDX-License-Identifier: GPL-3.0-or-later
"""Zipped downloads: what's in them, a picture of it, and unpacking."""
import os
import shutil
import tempfile
import zipfile

from .naming import IMAGES, group_folder, stem_ext

_ORDER = ("material", "model", "hdri", "project")


def look_inside(path, beside=()):
    """The zip as an asset, or None when there are no 3D assets in it or they are unpacked already.
    Only reads the list at its end, not the files."""
    try:
        with zipfile.ZipFile(path) as z:
            infos = [i for i in z.infolist() if not i.is_dir() and "__MACOSX" not in i.filename]
    except (OSError, ValueError, zipfile.BadZipFile, NotImplementedError):
        return None
    if len(infos) > 20000:
        return None
    folders, sizes = {}, {}
    for i in infos:
        folder, _, name = i.filename.rpartition("/")
        if name and not name.startswith("."):
            folders.setdefault(folder, []).append(name)
            sizes[i.filename] = i.file_size
    counts, shown = {}, []
    stem = os.path.basename(path)[:-4]
    for folder, names in folders.items():
        for a in group_folder(os.path.basename(folder) or stem, names):
            if a["type"] not in _ORDER:
                continue
            counts[a["type"]] = counts.get(a["type"], 0) + 1
            colour = [f[0] for f in a["files"] if f[1] == "color"]
            for n, good in [(a["preview"], 0)] + [(c, 1) for c in colour[:1]]:
                if n and stem_ext(n)[1] in IMAGES - {"exr"}:
                    shown.append((good, sizes.get(folder + "/" + n if folder else n, 0),
                                  folder + "/" + n if folder else n))
    if not counts:
        return None
    if all(i.filename.rpartition("/")[2] in beside for i in infos):
        return None
    shown = sorted(s for s in shown if s[1] < 40 << 20)
    return {"name": stem, "type": "zip", "ext": "zip", "files": [[os.path.basename(path), "", 0]],
            "preview": "", "inside": counts, "shows": shown[0][2] if shown else ""}


def picture(path, member):
    """The bytes of one file in it."""
    with zipfile.ZipFile(path) as z:
        if z.getinfo(member).file_size > 40 << 20:
            return b""
        return z.read(member)


def unpack(path, progress=lambda done, total: None, stop=lambda: False):
    """Unpacks into a new folder beside the zip and returns it. The zip stays."""
    folder, name = os.path.split(path)
    base = target = os.path.join(folder, name[:-4].strip() or "unpacked")
    n = 2
    while os.path.exists(target):
        target, n = f"{base} ({n})", n + 1
    with zipfile.ZipFile(path) as z:
        infos = [i for i in z.infolist() if not i.is_dir() and "__MACOSX" not in i.filename]
        total, done = sum(i.file_size for i in infos), 0
        if shutil.disk_usage(folder).free < total + (100 << 20):
            raise ValueError(f"The drive is too full: it needs {total >> 20} MB.")
        if any(i.flag_bits & 1 for i in infos):
            raise ValueError("It has a password. Unpack it with your archive program.")
        work = tempfile.mkdtemp(prefix=".unpack-", dir=folder)      # hidden: the scan skips it
        try:
            root = os.path.realpath(work) + os.sep
            for i in infos:
                out = os.path.realpath(os.path.join(work, i.filename))
                if not out.startswith(root):
                    raise ValueError("It has a file with a bad name.")
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with z.open(i) as src, open(out, "wb") as f:
                    while data := src.read(1 << 20):
                        if stop():
                            return ""
                        f.write(data)
                        done += len(data)
                        progress(done, total)
            inner = os.listdir(work)            # "Chair.zip" with only a folder "Chair" in it
            if len(inner) == 1 and os.path.isdir(os.path.join(work, inner[0])):
                os.rename(os.path.join(work, inner[0]), target)
            else:
                os.chmod(work, 0o755)
                os.rename(work, target)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return target
