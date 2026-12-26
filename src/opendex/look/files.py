# SPDX-License-Identifier: GPL-3.0-or-later
"""Fetches what search by look needs, once: the model, and the two Python packages that run it
when the system doesn't have them. Without numpy, so the window can use this."""
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import sys
import urllib.request
import zipfile

from .. import online, paths

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(paths.DATA, "look")
WHEELS = os.path.join(HOME, "python%d.%d-%s" % (*sys.version_info[:2], platform.machine()))
SEEN = os.path.join(HOME, "seen.sqlite")
NEEDS = ("numpy", "onnxruntime")
with open(os.path.join(HERE, "files.json")) as _f:
    LIST = json.load(_f)        # {"release": tag, "files": {name: [bytes, sha256]}}
MODEL = os.path.join(HOME, LIST["release"])


def add_wheels():
    if os.path.isdir(WHEELS):
        sys.path.insert(0, WHEELS)


def _missing_packages():
    if os.path.exists(os.path.join(WHEELS, "ready")):
        return []
    # both from the same place: a numpy of the system with another onnxruntime may not fit
    return [] if all(importlib.util.find_spec(n) for n in NEEDS) else list(NEEDS)


def _missing_files():
    out = []
    for name, (size, _) in LIST["files"].items():
        try:
            if os.path.getsize(os.path.join(MODEL, name)) == size:
                continue
        except OSError:
            pass
        out.append(name)
    return out


def download_size():
    """About how much there is to get."""
    return sum(LIST["files"][n][0] for n in _missing_files()) + (45 << 20) * bool(_missing_packages())


def ready():
    return not _missing_files() and not _missing_packages()


def _pick(name):
    """(address, bytes, sha256) of the newest version that runs here."""
    info = json.loads(online.get(f"https://pypi.org/pypi/{name}/json"))
    me = "cp%d%d" % sys.version_info[:2]
    libc = platform.libc_ver()[1].split(".")
    libc = (int(libc[0]), int(libc[1])) if len(libc) > 1 else (0, 0)
    for f in info["urls"]:
        parts = f["filename"][:-4].split("-")
        if not f["filename"].endswith(".whl") or parts[-3:-1] != [me, me] or f.get("yanked"):
            continue
        if sys.platform == "win32":
            if parts[-1] == "win_" + platform.machine().lower():
                return f["url"], f["size"], f["digests"]["sha256"]
            continue
        if sys.platform == "darwin":
            # every tag names the oldest macOS it runs on
            mac = tuple(int(n) for n in platform.mac_ver()[0].split(".")[:2])
            for a, b, machine in re.findall(r"macosx_(\d+)_(\d+)_(\w+?)(?:\.|$)", parts[-1]):
                if machine in (platform.machine(), "universal2") and (int(a), int(b)) <= mac:
                    return f["url"], f["size"], f["digests"]["sha256"]
            continue
        for a, b, machine in re.findall(r"manylinux_(\d+)_(\d+)_(\w+?)(?:\.|$)", parts[-1]):
            if machine == platform.machine() and (int(a), int(b)) <= libc:
                return f["url"], f["size"], f["digests"]["sha256"]
    raise RuntimeError(f"{name} isn't available for this computer yet (Python {platform.python_version()}, "
                       f"{platform.machine()})")


def _fetch(url, path, size, sha, progress, stop):
    if not url.startswith("https://"):
        raise ValueError("the download address isn't safe")
    req = urllib.request.Request(url, headers={"User-Agent": online.AGENT})
    h, part = hashlib.sha256(), path + ".part"
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
        while data := r.read(1 << 18):
            if stop():
                raise online.Stopped
            f.write(data)
            h.update(data)
            progress(len(data))
    if h.hexdigest() != sha:
        os.remove(part)
        raise ValueError("the download was damaged on the way")
    os.replace(part, path)


def download(progress=lambda done, total: None, stop=lambda: False):
    """Gets what's missing. Can be stopped and started again; whole files are kept."""
    os.makedirs(MODEL, exist_ok=True)
    wheels = [_pick(n) for n in _missing_packages()]
    base = f"https://github.com/MCOperatingSystem/opendex/releases/download/{LIST['release']}/"
    jobs = [(base + n, os.path.join(MODEL, n), *LIST["files"][n]) for n in _missing_files()]
    total = sum(w[1] for w in wheels) + sum(j[2] for j in jobs)
    if shutil.disk_usage(HOME).free < 2 * total + (200 << 20):
        raise RuntimeError(f"The drive is too full: {(2 * total >> 20) + 200} MB must be free.")
    done = 0

    def more(n):
        nonlocal done
        done += n
        progress(done, total)
    if wheels:
        work = WHEELS + ".new"
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(WHEELS, ignore_errors=True)
        os.makedirs(work)
        for url, size, sha in wheels:
            whl = os.path.join(work, "w.whl")
            _fetch(url, whl, size, sha, more, stop)
            with zipfile.ZipFile(whl) as z:
                z.extractall(work)
            os.remove(whl)
        open(os.path.join(work, "ready"), "w").close()
        os.rename(work, WHEELS)
    for job in jobs:
        _fetch(*job, more, stop)
    for old in os.listdir(HOME):                # the model of an earlier version
        if old.startswith("look-") and old != LIST["release"]:
            shutil.rmtree(os.path.join(HOME, old), ignore_errors=True)


def remove():
    shutil.rmtree(HOME, ignore_errors=True)
