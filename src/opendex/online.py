# SPDX-License-Identifier: GPL-3.0-or-later
"""Free (CC0) assets from Poly Haven and ambientCG: the list, the pictures, the downloads."""
import glob
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from . import paths

AGENT = "opendex"
KEEP = 24 * 3600                # how long a saved list counts as new
SOURCES = ("Poly Haven", "ambientCG")


class Stopped(Exception):
    pass


class Item:
    __slots__ = ("source", "key", "name", "type", "tags", "thumb", "page", "low", "options", "date",
                 "groups", "size")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))
        self.low = (self.name + " " + " ".join(self.tags or [])).lower()

    @property
    def id(self):
        return f"{self.source}:{self.key}"

    def subtitle(self):
        kind = {"material": "PBR material", "model": "Model", "hdri": "HDRI"}[self.type]
        return f"{kind} · {self.source}"


def get(url, tries=3):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "*/*"})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429 or n == tries - 1:
                raise
        except OSError:
            if n == tries - 1:
                raise
        time.sleep(1 + 2 * n)


def explain(e):
    if isinstance(e, urllib.error.HTTPError):
        return f"The website answered with an error ({e.code}). Try again in a bit."
    if isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError)):
        return "The website can't be reached. Check the internet connection."
    if isinstance(e, OSError) and e.errno == 28:
        return "The drive is full."
    return str(e) or type(e).__name__


def _cached(name, make):
    """(data, None) or, when the site can't be reached, (the last saved data, the error)."""
    path = os.path.join(paths.ONLINE, name)
    old = None
    try:
        with open(path) as f:
            old = json.load(f)
        if time.time() - os.path.getmtime(path) < KEEP:
            return old, None
    except (OSError, ValueError):
        pass
    try:
        new = make()
    except (OSError, ValueError, KeyError) as e:
        if old is None:
            raise
        return old, e
    os.makedirs(paths.ONLINE, exist_ok=True)
    with open(path + ".part", "w") as f:
        json.dump(new, f)
    os.replace(path + ".part", path)
    return new, None


# ---- lists ----------------------------------------------------------------------------------

def polyhaven():
    data, error = _cached("polyhaven.json",
                          lambda: json.loads(get("https://api.polyhaven.com/assets")))
    kinds = {0: "hdri", 1: "material", 2: "model"}
    out = []
    for key, a in data.items():
        if a.get("type") not in kinds:
            continue
        thumb = a.get("thumbnail_url") or f"https://cdn.polyhaven.com/asset_img/thumbs/{key}.png?width=256&height=256"
        out.append(Item(source="Poly Haven", key=key, name=a.get("name") or key, type=kinds[a["type"]],
                        tags=(a.get("tags") or []) + (a.get("categories") or []), thumb=thumb,
                        page=f"https://polyhaven.com/a/{key}", date=a.get("date_published") or 0,
                        groups=[c.replace("_", " ") for c in a.get("categories") or []],
                        size=[mm / 1000 for mm in a.get("dimensions") or []] if kinds[a["type"]] == "model" else None))
    return out, error


def _ambient_list():
    found, offset = [], 0
    while True:
        page = json.loads(get("https://ambientcg.com/api/v2/full_json?type=Material,HDRI,3DModel&sort=Latest"
                              f"&limit=500&offset={offset}&include=downloadData,imageData,displayData,tagData"))
        part = page.get("foundAssets") or []
        for a in part:
            options = {}
            for folder in (a.get("downloadFolders") or {}).values():
                for kind in (folder.get("downloadFiletypeCategories") or {}).values():
                    for d in kind.get("downloads") or []:
                        options[d["attribute"]] = [d.get("fullDownloadPath") or d["downloadLink"],
                                                   d.get("size") or 0, d.get("fileName") or ""]
            pics = a.get("previewImage") or {}
            thumb = pics.get("256-PNG") or pics.get("256-JPG-FFFFFF") or next(iter(pics.values()), "")
            found.append({"id": a["assetId"], "name": a.get("displayName") or a["assetId"],
                          "type": a.get("dataType"), "tags": a.get("tags") or [], "thumb": thumb,
                          "options": options, "date": a.get("releaseDate") or ""})
        offset += len(part)
        if not part or offset >= (page.get("numberOfResults") or 0):
            return found


def _group(id_):
    """PavingStones150 -> Paving stones, the site's own category."""
    name = re.sub(r"(HDRI)?\d*[A-Z]*$", "", id_) or id_
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).capitalize()


def ambientcg():
    data, error = _cached("ambientcg.json", _ambient_list)
    kinds = {"Material": "material", "HDRI": "hdri", "3DModel": "model"}
    out = []
    for n, a in enumerate(data):
        if a["type"] in kinds and a["options"]:
            out.append(Item(source="ambientCG", key=a["id"], name=a["name"], type=kinds[a["type"]],
                            tags=a["tags"] + [a["id"]], thumb=a["thumb"], options=a["options"],
                            page=f"https://ambientcg.com/a/{a['id']}", date=-n,
                            groups=[_group(a["id"])]))
    return out, error


LISTS = {"Poly Haven": polyhaven, "ambientCG": ambientcg}


def thumb(item):
    """Path of the item's picture, downloaded once."""
    path = os.path.join(paths.ONLINE, "pictures", hashlib.sha1(item.thumb.encode()).hexdigest())
    if not os.path.exists(path):
        data = get(item.thumb, 2)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, part = tempfile.mkstemp(dir=os.path.dirname(path))
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(part, path)
    return path


# ---- what can be downloaded -----------------------------------------------------------------

def _k(s):
    m = re.match(r"(\d+)k", s, re.I)
    return int(m.group(1)) if m else 0


def choices(item):
    """[(label, total bytes, [(address, relative path, bytes, md5), ...])], smallest first."""
    out = []
    if item.source == "ambientCG":
        for label, (url, size, name) in item.options.items():
            if label.upper().endswith("-PNG"):
                continue                        # same pictures, five times the size
            out.append((label, size, [(url, name or f"{item.key}_{label}.zip", size, "")]))
        return sorted(out, key=lambda c: (_k(c[0]), c[1]))
    data = json.loads(get(f"https://api.polyhaven.com/files/{urllib.parse.quote(item.key)}"))
    if item.type == "hdri":
        for res, kinds in data.get("hdri", {}).items():
            f = kinds.get("hdr") or kinds.get("exr")
            if f:
                out.append((res.upper(), f["size"], [_file(f)]))
    elif item.type == "model":
        kind = next((k for k in ("gltf", "fbx", "blend") if data.get(k)), None)
        for res, kinds in data.get(kind, {}).items():
            f = kinds.get(kind)
            if f:
                files = [_file(f)] + [_file(g, p) for p, g in (f.get("include") or {}).items()]
                out.append((res.upper(), sum(x[2] for x in files), files))
    else:
        skip = {"blend", "gltf", "mtlx", "fbx", "nor_dx", "usd"}
        arm = "arm" in data
        for name, sizes in data.items():
            if name in skip or arm and name.lower() in ("ao", "rough", "metal", "rough_ao"):
                continue
            for res, kinds in sizes.items():
                f = kinds.get("jpg") or kinds.get("png")
                if not f:
                    continue
                for c in out:
                    if c[0] == res.upper():
                        c[1].append(_file(f))
                        break
                else:
                    out.append((res.upper(), [_file(f)]))
        out = [(res, sum(x[2] for x in files), files) for res, files in out]
    return sorted(out, key=lambda c: _k(c[0]))


def _file(f, path=None):
    return f["url"], path or f["url"].split("?")[0].rsplit("/", 1)[-1], f.get("size") or 0, f.get("md5") or ""


def best_choice(options, limit=2):
    """Index of a sensible size: limit (in K), or the nearest below."""
    good = [i for i, c in enumerate(options) if _k(c[0]) <= limit]
    return good[-1] if good else 0


def _safe(base, rel):
    path = os.path.realpath(os.path.join(base, rel))
    if not path.startswith(os.path.realpath(base) + os.sep):
        raise ValueError("the download has a file with a bad name")
    return path


def folder_for(root, item):
    kind = {"material": "Textures", "model": "Models", "hdri": "HDRIs"}[item.type]
    name = re.sub(r"[^\w\- ]+", "_", item.key)
    return os.path.join(root, item.source, kind, name)


def _clean(root):
    """Half downloads from when the app was closed or the power went out."""
    for d in glob.glob(os.path.join(glob.escape(root), ".download-*")):
        try:
            if time.time() - os.path.getmtime(d) > 86400:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def download(item, choice, root, progress=lambda done, total: None, stop=lambda: False):
    """Downloads one choice and returns its folder. Nothing half finished is ever left there."""
    label, total, files = choice
    final = folder_for(root, item)
    os.makedirs(root, exist_ok=True)
    _clean(root)
    work = tempfile.mkdtemp(prefix=".download-", dir=root)      # hidden: the scan skips it
    try:
        done = 0
        for url, rel, size, md5 in files:
            path = _safe(work, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            for attempt in range(3):
                try:
                    done = _fetch(url, path, size, md5, done, total, progress, stop)
                    break
                except (OSError, ValueError) as e:
                    if attempt == 2 or getattr(e, "errno", 0) == 28 or \
                            isinstance(e, urllib.error.HTTPError) and e.code in (403, 404):
                        raise
                    time.sleep(1 + 2 * attempt)
            if path.lower().endswith(".zip"):
                _unzip(path, os.path.dirname(path), item.type != "model")
                os.remove(path)
        os.makedirs(final, exist_ok=True)
        for here, _, names in os.walk(work):
            for n in names:
                target = os.path.join(final, os.path.relpath(os.path.join(here, n), work))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.replace(os.path.join(here, n), target)
        return final
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _fetch(url, path, size, md5, done, total, progress, stop):
    if not url.startswith("https://"):
        raise ValueError("the download address isn't safe")
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    h, got = hashlib.md5(usedforsecurity=False), 0
    with urllib.request.urlopen(req, timeout=60) as r, open(path, "wb") as f:
        while part := r.read(1 << 18):
            if stop():
                raise Stopped
            f.write(part)
            h.update(part)
            got += len(part)
            progress(done + got, total)
        length = r.headers.get("Content-Length")
    if length and int(length) != got or md5 and h.hexdigest() != md5:
        raise ValueError("the download was damaged on the way")
    return done + got


def _unzip(path, folder, pictures):
    """pictures: leave out ambientCG's extra copies as scenes for other programs."""
    try:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                low = info.filename.lower()
                if info.is_dir() or pictures and (low.endswith(
                        (".blend", ".usdc", ".usda", ".mtlx", ".tres")) or "_tonemapped" in low):
                    continue
                target = _safe(folder, info.filename)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(info) as src, open(target, "wb") as f:
                    shutil.copyfileobj(src, f, 1 << 20)
    except zipfile.BadZipFile:
        raise ValueError("the download was damaged on the way") from None
