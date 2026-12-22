# SPDX-License-Identifier: GPL-3.0-or-later
"""Everything that was found, kept in memory so searching is instant."""
import json
import os

from .naming import LABELS, TEX_DIRS, pick_maps, split_name, stem_ext

TYPES = [("material", "Texture"), ("model", "Model"), ("hdri", "HDRI"), ("project", "Project"),
         ("image", "Image"), ("zip", "Zip")]
TYPE_LABEL = {"material": "PBR material", "model": "Model", "hdri": "HDRI", "project": "Project",
              "image": "Image", "zip": "Zipped"}
INSIDE = {"material": "PBR material", "model": "model", "hdri": "HDRI", "project": "project"}


class Asset:
    __slots__ = ("name", "type", "ext", "dir", "root", "files", "preview", "mtime", "size", "low",
                 "where", "key", "uses", "part", "parts", "inside", "shows")

    def __init__(self, d, dir_, root, where):
        self.name, self.type, self.ext = d["name"], d["type"], d["ext"]
        self.dir, self.root, self.files, self.preview = dir_, root, d["files"], d["preview"]
        self.mtime, self.size = d.get("mtime", 0), d.get("size", 0)
        self.low, self.where = self.name.lower().replace("_", " "), where
        self.uses = d.get("uses") or ()         # names of the pictures a model asks for
        self.part, self.parts = False, ()       # part of a model; the parts of this model
        self.inside, self.shows = d.get("inside"), d.get("shows", "")
        self.key = None                         # its name in search by look, made when needed

    @property
    def main(self):
        return os.path.join(self.dir, self.files[0][0])

    @property
    def id(self):
        return self.type + ":" + self.main

    def paths(self):
        return [os.path.join(self.dir, f[0]) for f in self.files]

    def maps(self, limit=0):
        return {k: os.path.join(self.dir, f) for k, f in pick_maps(self.files, limit).items()}

    def subtitle(self):
        label = TYPE_LABEL[self.type]
        if self.type == "material":
            return f"{label} · {len(self.files)} files"
        if self.type == "zip":
            return f"{label} · " + ", ".join(
                f"{n} {INSIDE[k]}{'s' if n > 1 else ''}" for k, n in self.inside.items())
        return f"{label} · {self.ext.upper()}"

    def file_label(self, f):
        name, kind, res = f
        label = LABELS.get(kind, "File")
        if not kind:
            label = {"model": "Extra file", "hdri": "HDRI", "project": "Project",
                     "image": "Image"}.get(self.type, "File")
        return f"{label} ({res // 1024}K)" if res >= 1024 else label


class Library:
    def __init__(self):
        self.dirs = {}              # (root, folder) -> [Asset]
        self._all = None
        self.parts_too = False      # also list the textures that belong to a model by themselves
        self.hidden = 0

    def load(self, db, roots):
        wanted = set(roots)
        for path, root, assets in db.execute("SELECT path, root, assets FROM dirs"):
            if root in wanted:
                self.put(path, root, json.loads(assets))

    def put(self, path, root, assets):
        self._all = None
        if not assets:
            if assets is None:
                self.dirs.pop((root, path), None)
            else:
                self.dirs[root, path] = []
            return
        rel = os.path.relpath(path, os.path.dirname(root) or "/")
        where = rel.lower().replace("_", " ")
        self.dirs[root, path] = [Asset(a, path, root, where) for a in assets]

    def drop_root(self, root):
        self._all = None
        for key in [k for k in self.dirs if k[0] == root]:
            del self.dirs[key]

    def all(self):
        if self._all is None:
            seen, out = set(), []
            for (root, path), assets in self.dirs.items():
                if path not in seen:        # a folder inside another added folder
                    seen.add(path)
                    out += assets
            self._all = out
            self._join()
        return self._all

    def _join(self):
        """Finds the materials and pictures that models use, so they aren't listed as well."""
        folders, kids = {}, {}
        for (_, path), assets in self.dirs.items():
            if path not in folders:
                folders[path] = assets
                kids.setdefault(os.path.dirname(path), []).append(path)
        shared = {up: [d for d in below if os.path.basename(d).lower() in TEX_DIRS]
                  for up, below in kids.items()}
        for a in self._all:
            a.part, a.parts = False, ()
        for a in self._all:
            if not a.uses:
                continue
            up = os.path.dirname(a.dir)
            near = [a.dir] + kids.get(a.dir, []) + [k for d in kids.get(a.dir, []) for k in kids.get(d, [])]
            near += shared.get(up, [])
            uses = set(a.uses)
            a.parts = [b for d in near for b in folders.get(d, ()) if b.type in ("material", "image")
                       and any(f[0].lower() in uses for f in b.files)]
            for b in a.parts:
                b.part = True
        self.hidden = sum(a.part for a in self._all)

    def listed(self, folder, parts=False):
        """The assets to show. A folder that only has parts of models shows them."""
        out = self.under(folder)
        if parts or self.parts_too:
            return out
        return [a for a in out if not a.part] or out

    def under(self, folder):
        everything = self.all()
        if not folder:
            return everything
        prefix = folder.rstrip("/") + "/"
        seen, out = set(), []
        for (root, path), assets in self.dirs.items():
            if (path == folder or path.startswith(prefix)) and path not in seen:
                seen.add(path)
                out += assets
        return out

    def counts(self):
        """{folder: assets in it and below}, for every folder with something in it."""
        self.all()
        total, seen = {}, set()
        for (root, path), assets in self.dirs.items():
            if not self.parts_too:
                assets = [a for a in assets if not a.part]
            if not assets or path in seen:
                continue
            seen.add(path)
            p = path
            while True:
                total[p] = total.get(p, 0) + len(assets)
                parent = os.path.dirname(p)
                if parent == p:
                    break
                p = parent
        return total


def search(assets, text, type_=None, ext=None, sort="name", reverse=False, labels=None, looks=None):
    """labels: gives an asset's labels. looks: {asset key: how well it fits}, best shown first,
    after everything that has the words in its name, folder or labels."""
    if type_:
        assets = [a for a in assets if a.type == type_]
    if ext:
        assets = [a for a in assets if a.ext == ext]
    words = text.lower().replace("_", " ").split()
    alike = []
    if words:
        named, placed = [], []
        for a in assets:
            low = a.low
            for w in words:
                if w not in low:
                    break
            else:
                named.append(a)
                continue
            both = low + "/" + a.where
            if all(w in both for w in words):
                placed.append(a)
                continue
            if labels:
                both += "/" + labels(a)
                if all(w in both for w in words):
                    placed.append(a)
                elif looks and a.key in looks:
                    alike.append(a)
    else:
        named, placed = list(assets), []
    key = {"name": lambda a: a.low, "newest": lambda a: -a.mtime, "size": lambda a: -a.size}[sort]
    for part in (named, placed):        # names that match come before folders that match
        part.sort(key=key, reverse=reverse)
    if alike:
        alike.sort(key=lambda a: -looks[a.key])
    out = named + placed + alike
    if words:                               # a model's textures come after everything else
        out.sort(key=lambda a: a.part)
    return out


# ---- a model's textures -----------------------------------------------------------------


def textures_for(asset, limit=4000):
    """Pictures and material sets that could belong to a model: beside it, below it, and in a
    textures folder next to its folder. Model files rarely say correctly where they are.
    Returns ({lower case file name: path}, [{"name", "maps": {kind: path}}])."""
    from .naming import IMAGES, group_folder
    start = [asset.dir]
    parent = os.path.dirname(asset.dir)
    try:
        start += [os.path.join(parent, d) for d in os.listdir(parent)
                  if d.lower() in TEX_DIRS and os.path.join(parent, d) != asset.dir]
    except OSError:
        pass
    files, sets, count = {}, [], 0
    for top in start:
        for path, dirs, names in os.walk(top):
            depth = os.path.relpath(path, top).count("/") + (path != top)
            dirs[:] = [] if depth >= 3 else sorted(d for d in dirs if not d.startswith("."))
            names = [n for n in names if stem_ext(n)[1] in IMAGES]
            count += len(names)
            if count > limit:
                return files, sets
            for n in names:
                files.setdefault(n.lower(), os.path.join(path, n))
            for g in group_folder(os.path.basename(path), names):
                if g["type"] == "material":
                    sets.append({"name": g["name"], "maps": {
                        k: os.path.join(path, f) for k, f in pick_maps(g["files"]).items()}})
    return files, relevant(asset, sets)


def _plain(s):
    return "".join(c for c in s.lower() if c.isalnum())


def relevant(asset, sets):
    """In a folder shared by many models, only the sets named after this one."""
    mine = _plain(split_name(stem_ext(asset.files[0][0])[0]).base)
    named = [s for s in sets if mine and (mine in _plain(s["name"]) or
                                          (len(_plain(s["name"])) > 3 and _plain(s["name"]) in mine))]
    return named or sets


def match_set(material, sets, alone=False):
    """The set that belongs to a model's material name, or None."""
    m = _plain(material)
    best, score = None, 0
    for s in sets:
        n = _plain(s["name"])
        if not n or not m:
            continue
        points = 3 if n == m else 2 if len(m) > 2 and n.endswith(m) else \
            1 if len(m) > 3 and len(n) > 3 and (m in n or n in m) else 0
        if points > score:
            best, score = s, points
    if best is None and alone and len(sets) == 1:
        return sets[0]
    return best
