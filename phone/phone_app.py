# SPDX-License-Identifier: GPL-3.0-or-later
"""The phone app's side of OpenDex: reading folders, searching and downloading is the computer
version's code; the 3D view is the same web page."""

import base64
import io
import json
import mimetypes
import os
import shutil
import threading
import time
import urllib.parse
import zipfile

import phone

os.environ["XDG_CONFIG_HOME"] = os.environ["XDG_DATA_HOME"] = phone.files
os.environ["XDG_CACHE_HOME"] = phone.cache

from PIL import Image  # noqa: E402

from opendex import archive, blend, library, online, paths, scan, specs  # noqa: E402

Image.MAX_IMAGE_PIXELS = 16384 * 16384
STORAGE = os.environ.get("PHONE_STORAGE", "/storage/emulated/0")
OWN = os.path.join(phone.files, "Library")
WEB = os.path.join(phone.data, "web")
WEB_IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
IMAGES = WEB_IMAGES | {".tif", ".tiff", ".tga", ".psd", ".dds"}
settings = paths.load_settings()
lib = library.Library()
_by_id, _items, _choices, _queue = {}, {}, {}, []
_listed = set()         # the sites whose whole list is in _items
_lock = threading.RLock()
_scan = threading.Lock()
_decode = threading.Semaphore(2)
_work, _stop = threading.Event(), threading.Event()


def _save_settings():
    paths.save_settings(settings)


def roots():
    out = [r for r in settings.get("folders", []) if os.path.isdir(r)]
    own = saves_to()
    return out + ([own] if os.path.isdir(own) and not any(paths.inside(own, r) for r in out) else [])


def saves_to():
    """Downloads go where other apps see them too, when this app may write there."""
    return os.path.join(STORAGE, "Download", "OpenDex") if settings.get("files") else OWN


def start(files):
    settings["files"] = files
    if files and "folders" not in settings:
        settings["folders"] = [os.path.join(STORAGE, "Download")]
    _save_settings()
    if not lib.dirs:
        db = scan.open_index()
        lib.load(db, roots())
        db.close()
    look()
    return state()


def state():
    with _lock:
        shown = lib.listed("")
        kinds = {}
        for a in shown:
            kinds[a.type] = kinds.get(a.type, 0) + 1
        return {"files": settings.get("files", False), "folders": settings.get("folders", []), "count": len(shown), "scanning": _scan.locked(),
                "kinds": [[t, library.TYPE_LABEL[t] if t != "material" else "Material", kinds[t]] for t, _ in library.TYPES if t in kinds]}


def look(full=False):
    """Reads the folders again, in the background."""
    def work():
        with _scan:
            db = scan.open_index()

            def put(m):
                if "dir" in m:
                    with _lock:
                        lib.put(m["dir"], m["root"], m["assets"])
            phone.emit("library", state())
            for r in roots():
                scan.scan(r, db, put, full)
            db.close()
        phone.emit("library", state())
    threading.Thread(target=work, daemon=True).start()


def folders(path=""):
    """For choosing one: the folders in a folder."""
    path = path or STORAGE
    try:
        names = sorted((e.name for e in os.scandir(path) if e.is_dir() and not e.name.startswith(".") and e.name != "Android"), key=str.lower)
    except OSError as e:
        raise phone.Problem("That folder can't be opened.") from e
    cards = []
    if path == STORAGE and phone.android():
        for d in list(phone.android().getExternalFilesDirs(None))[1:]:
            if d is not None:
                cards.append(d.getAbsolutePath().split("/Android/")[0])
    return {"path": path, "up": None if path == STORAGE else os.path.dirname(path) if paths.inside(path, STORAGE) and path != STORAGE else "", "cards": cards, "folders": names}


def add_folder(path):
    have = settings.setdefault("folders", [])
    if not any(paths.inside(path, r) for r in have):
        settings["folders"] = [r for r in have if not paths.inside(r, path)] + [path]
        _save_settings()
        look()
    return state()


def drop_folder(path):
    settings["folders"] = [r for r in settings["folders"] if r != path]
    _save_settings()
    with _lock:
        lib.drop_root(path)
    return state()


# ---- what's there ---------------------------------------------------------------------------

def find(text="", kind="", sort="newest"):
    with _lock:
        out = library.search(lib.listed(""), text, kind or None, sort=sort)
        _by_id.update({a.id: a for a in out})
        return [[a.id, a.name, a.subtitle()] for a in out[:3000]]


def _asset(id):
    a = _by_id.get(id)
    if a is None or not os.path.exists(a.main):
        raise phone.Problem("That one isn't there any more.")
    return a


class _Addresses:
    """specs.py asks this for the address of a file."""
    @staticmethod
    def url(path, limit=0):
        return "/~/file/" + urllib.parse.quote(path.lstrip("/")) + (f"?max={limit}" if limit else "")


def spec(id, small=False):
    a = _asset(id)
    if a.type in ("project", "zip") or a.type == "model" and a.ext not in specs.SHOWN:
        return None
    if specs.smallest(a) > (specs.BIG if small else specs.TOO_BIG).get(a.type, 1 << 60):
        if small:
            return None
        raise phone.Problem("This file is too big to open on a phone.")
    return specs.spec_for(a, _Addresses, 512 if small else 1024)


def detail(id):
    a = _asset(id)
    size = 0
    for p in a.paths():
        try:
            size += os.path.getsize(p)
        except OSError:
            pass
    return {"name": a.name, "type": a.type, "about": a.subtitle(), "size": size, "folder": a.dir.replace(STORAGE + "/", "").replace(phone.files + "/", ""),
            "files": [[f[0], a.file_label(f)] for f in a.files], "own": paths.inside(a.dir, saves_to()) and a.dir != saves_to(),
            "path": a.main if len(a.files) == 1 and a.type != "model" else None}


def packed(id):
    """An asset's files as one file, for sharing."""
    a = _asset(id)
    out = os.path.join(phone.cache, "share", a.name.replace("/", "_") + ".zip")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    extra = [os.path.join(a.dir, "textures")] if a.type == "model" else []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        for p in a.paths() + [p for b in a.parts for p in b.paths()]:
            z.write(p, os.path.relpath(p, a.dir) if paths.inside(p, a.dir) else os.path.basename(p))
        for d in extra:
            for here, _, names in os.walk(d):
                for n in names:
                    p = os.path.join(here, n)
                    if os.path.relpath(p, a.dir) not in z.namelist():
                        z.write(p, os.path.relpath(p, a.dir))
    return out


def unpack(id):
    a = _asset(id)
    try:
        archive.unpack(a.main, lambda d, t: phone.busy("Unpacking " + a.name, d / t if t else None))
    except Exception as e:  # noqa: BLE001
        raise phone.Problem(online.explain(e)) from e
    finally:
        phone.busy(None)
    look()


def remove(id):
    """Only what OpenDex downloaded."""
    a = _asset(id)
    if not paths.inside(a.dir, saves_to()) or a.dir == saves_to():
        raise phone.Problem("OpenDex only deletes what it downloaded itself.")
    folder = a.dir
    while os.path.dirname(os.path.dirname(os.path.dirname(folder))) != saves_to():
        up = os.path.dirname(folder)
        if not paths.inside(up, saves_to()) or up == saves_to():
            break
        folder = up
    shutil.rmtree(folder, ignore_errors=True)
    look()


# ---- pictures -------------------------------------------------------------------------------

def _picture(path_or_bytes, limit):
    """A picture as the web page can show it, at most limit pixels wide and high."""
    with _decode, Image.open(path_or_bytes if isinstance(path_or_bytes, str) else io.BytesIO(path_or_bytes)) as img:
        if limit:
            img.draft("RGB", (limit, limit))
        if img.mode.startswith("I"):                # 16 bits of gray
            img = img.convert("I").point(lambda v: v / 257).convert("L")
        alpha = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
        img = img.convert("RGBA" if alpha else "RGB")
        if limit:
            img.thumbnail((limit, limit))
        out = io.BytesIO()
        img.save(out, "PNG" if alpha else "JPEG", **({"compress_level": 1} if alpha else {"quality": 88}))
        return ("image/png" if alpha else "image/jpeg"), out.getvalue()


def _thumb(a):
    """(mime, bytes), or None when the screens have to draw it."""
    kept = specs.cache_path(a)
    if os.path.exists(kept):
        with open(kept, "rb") as f:
            return "image/png", f.read()
    try:
        if a.preview:
            return _picture(os.path.join(a.dir, a.preview), specs.SIZE)
        if a.type == "image" and a.ext != "exr":
            return _picture(a.main, specs.SIZE)
        if a.type == "zip" and a.shows:
            return _picture(archive.picture(a.main, a.shows), specs.SIZE)
        if a.type == "project" and a.ext == "blend":
            t = blend.thumbnail(a.main)
            if t:
                out = io.BytesIO()
                Image.frombytes("RGBA", (t[0], t[1]), bytes(t[2])).save(out, "PNG")
                return "image/png", out.getvalue()
    except Exception as e:  # noqa: BLE001 (a damaged picture)
        print("no preview:", a.main, e)
    return None


def draw(id):
    """What to draw for an asset without a picture: a spec, or None when there's nothing to try."""
    a = _asset(id)
    return None if os.path.exists(specs.cache_path(a) + ".no") else spec(id, True)


def drawn(id, data):
    p = specs.cache_path(_asset(id))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p if data else p + ".no", "wb") as f:
        f.write(base64.b64decode(data.split(",", 1)[1]) if data else b"")


def serve(path, query):
    what, _, rest = path.partition("/")
    if what == "web":
        f = os.path.realpath(os.path.join(WEB, rest))
        kinds = {"js": "text/javascript", "wasm": "application/wasm"}
        return (kinds.get(f.rsplit(".", 1)[-1]) or mimetypes.guess_type(f)[0], f) if f.startswith(os.path.realpath(WEB) + "/") else None
    if what == "thumb":
        a = _by_id.get(query["id"])
        return _thumb(a) if a else None
    if what == "file":
        f, ext, limit = "/" + rest, os.path.splitext(rest)[1].lower(), int(query.get("max", 0))
        if ext in IMAGES and (limit or ext not in WEB_IMAGES):
            return _picture(f, limit)
        return mimetypes.guess_type(f)[0] or "application/octet-stream", f
    return None


# ---- free online ----------------------------------------------------------------------------

def online_find(text="", kind=""):
    """[id, name, about, picture] of the free assets, newest first."""
    wrong = []

    def get(name):
        for again in (True, False):
            try:
                got, bad = online.LISTS[name]()
                _items.update({i.id: i for i in got})
                if not bad:
                    _listed.add(name)
                    return
            except Exception as e:  # noqa: BLE001
                bad = e
            if again:
                time.sleep(1.5)
        print(name, "didn't answer:", repr(bad))
        wrong.append(bad)
    # (a site that didn't answer is asked again next time)
    work = [threading.Thread(target=get, args=(n,)) for n in online.LISTS if n not in _listed]
    [t.start() for t in work]
    [t.join() for t in work]
    if not _items:
        raise phone.Problem(online.explain(wrong[0]))
    words = text.lower().split()
    out = [i for i in _items.values() if (not kind or i.type == kind) and all(w in i.low for w in words)]
    new = {s: sorted((i for i in out if i.source == s), key=lambda i: -i.date) for s in online.SOURCES}
    mixed = [i for pair in zip(*new.values()) for i in pair]        # both sites get their turn
    seen = {i.id for i in mixed}
    mixed += [i for part in new.values() for i in part if i.id not in seen]
    return [[i.id, i.name, i.subtitle(), i.thumb, os.path.isdir(online.folder_for(saves_to(), i))] for i in mixed]


def online_choices(id):
    i = _items[id]
    try:
        got = _choices[id] = online.choices(i)
    except Exception as e:  # noqa: BLE001
        raise phone.Problem(online.explain(e)) from e
    if not got:
        raise phone.Problem("There's nothing to download for this one.")
    return {"page": i.page, "best": online.best_choice(got), "choices": [[c[0], c[1]] for c in got]}


def online_get(id, choice):
    with _lock:
        if not any(q["id"] == id for q in _queue):
            _queue.append({"id": id, "name": _items[id].name, "choice": choice, "part": 0})
        if not _work.is_set():
            _work.set()
            threading.Thread(target=_download, daemon=True).start()
    phone.emit("downloads", _queue)


def online_stop():
    with _lock:
        del _queue[1:]
        _stop.set()


def _download():
    while True:
        with _lock:
            if not _queue:
                _work.clear()
                break
            q = _queue[0]
            _stop.clear()
        item, wrong = _items[q["id"]], ""

        def tell(done, total):
            part = done / total if total else 0
            if part - q["part"] >= .01:
                q["part"] = part
                phone.busy("Downloading " + q["name"], part)
                phone.emit("downloads", _queue)
        try:
            phone.busy("Downloading " + q["name"], 0)
            online.download(item, _choices[q["id"]][q["choice"]], saves_to(), tell, _stop.is_set)
        except online.Stopped:
            wrong = "stopped"
        except Exception as e:  # noqa: BLE001
            wrong = online.explain(e)
        with _lock:
            _queue.pop(0)
        phone.emit("downloads", _queue)
        phone.emit("downloaded", {"id": q["id"], "name": q["name"], "wrong": wrong})
        look()
    phone.busy(None)
