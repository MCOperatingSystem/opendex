# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds Blender, puts the drop add-on into it, and writes what a drag hands over."""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

from . import paths
from .library import Library, textures_for
from .scan import read_dir

ADDON = "opendex_drop"
RELOADS = (1, 5, 0)             # from this version on the add-on notices newer files and loads them
FLATPAK = "org.blender.Blender"
_here = os.path.dirname(os.path.abspath(__file__))
SOURCE = next((p for p in (os.path.join(_here, "..", "blender", ADDON),
                           os.path.join(_here, "..", "..", "blender", ADDON)) if os.path.isdir(p)), "")
TAKES = {"fbx", "obj", "gltf", "glb", "stl", "ply", "dae", "abc", "usd", "usda", "usdc", "usdz", "blend"}


def running():
    """The program file of a Blender that's open now, or ''."""
    if sys.platform == "win32":
        return _running_windows()
    if sys.platform == "darwin":
        said = subprocess.run(["ps", "-axo", "comm="], capture_output=True, text=True, errors="replace").stdout
        return next((p for p in said.splitlines() if p.endswith("/Contents/MacOS/Blender")), "")
    for link in glob.glob("/proc/[0-9]*/exe"):
        try:
            exe = os.readlink(link)
        except OSError:
            continue
        if os.path.basename(exe) in ("blender", "blender-bin"):
            return exe
    return ""


def _running_windows():
    import ctypes
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    ids, got = (ctypes.c_uint32 * 8192)(), ctypes.c_uint32()
    kernel.K32EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(got))
    for pid in ids[:got.value // 4]:
        handle = ctypes.c_void_p(kernel.OpenProcess(0x1000, False, pid))    # only to ask its name
        if handle:
            name, size = ctypes.create_unicode_buffer(1024), ctypes.c_uint32(1024)
            ok = kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size))
            kernel.CloseHandle(handle)
            if ok and os.path.basename(name.value).lower() == "blender.exe":
                return name.value
    return ""


def _installed_windows():
    """Where Blender's installer and Steam put it, the newest first."""
    found = []
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        base = glob.escape(os.environ.get(var) or "C:\\Program Files")
        found += glob.glob(os.path.join(base, "Blender Foundation", "Blender*", "blender.exe"))
        found += glob.glob(os.path.join(base, "Steam", "steamapps", "common", "Blender", "blender.exe"))
    return sorted(dict.fromkeys(found), key=lambda p: _number(os.path.basename(os.path.dirname(p))), reverse=True)


def commands():
    """How to start each Blender on this computer."""
    found = []
    exe = running()
    if exe and not exe.startswith("/app/") and os.access(exe, os.X_OK):
        found.append([exe])
    if shutil.which("blender"):
        found.append([shutil.which("blender")])
    if sys.platform == "win32":
        found += [[p] for p in _installed_windows()]
    if sys.platform == "darwin":
        for base in ("/Applications", os.path.expanduser("~/Applications")):
            found += [[p] for p in sorted(glob.glob(f"{glob.escape(base)}/Blender*.app/Contents/MacOS/Blender"), reverse=True)]
    if shutil.which("flatpak") and any(os.path.isdir(os.path.join(d, FLATPAK)) for d in (
            "/var/lib/flatpak/app", os.path.expanduser("~/.local/share/flatpak/app"))):
        found.append(["flatpak", "run", f"--filesystem={paths.DATA}:ro", FLATPAK])
    out = []
    for c in found:
        if os.path.realpath(c[0]) not in [os.path.realpath(o[0]) for o in out]:
            out.append(c)
    return out


def _version(path):
    try:
        with open(path, encoding="utf-8") as f:
            m = re.search(r'^version\s*=\s*"([^"]+)"', f.read(), re.M)
            return m.group(1) if m else ""
    except OSError:
        return ""


_versions = {}


def version_of(exe):
    """"5.3" for the Blender at this path, or '' when it can't be asked (Flatpak)."""
    if not exe or exe.startswith("/app/"):
        return ""
    if exe not in _versions:
        try:
            out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30,
                                 errors="replace").stdout
        except (OSError, subprocess.TimeoutExpired):
            return ""
        m = re.search(r"Blender (\d+\.\d+)", out)
        _versions[exe] = m.group(1) if m else ""
    return _versions[exe]


def folders(exe=""):
    """Where this Blender (or, without one, any here) has the add-on: the usual places, and where the
    add-on itself said it is."""
    v = version_of(exe)
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    homes = [os.path.join(config, "blender"), os.path.expanduser(f"~/.var/app/{FLATPAK}/config/blender")]
    if sys.platform == "win32":
        homes = [os.path.join(os.environ.get("APPDATA", ""), "Blender Foundation", "Blender")]
    if sys.platform == "darwin":
        homes = [os.path.expanduser("~/Library/Application Support/Blender")]
    found = [f for h in homes
             for f in glob.glob(f"{h}/{v or '*'}/extensions/user_default/{ADDON}")]
    for path in glob.glob(os.path.join(glob.escape(paths.DATA), "blender-*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                said = json.load(f)
            if (not v or said["blender"] == v) and os.path.basename(said["folder"]) == ADDON:
                found.append(said["folder"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return [f for f in dict.fromkeys(found) if _version(os.path.join(f, "blender_manifest.toml"))]


def installed(exe=""):
    """True when it has this version of the add-on. One that can load itself again is brought up to date."""
    mine = _version(os.path.join(SOURCE, "blender_manifest.toml"))
    ready = False
    for folder in folders(exe):
        theirs = _version(os.path.join(folder, "blender_manifest.toml"))
        if theirs != mine and _number(theirs) >= RELOADS:
            try:
                for name in ("__init__.py", "blender_manifest.toml"):       # the manifest last: it says it's done
                    part = os.path.join(folder, name + ".part")
                    shutil.copyfile(os.path.join(SOURCE, name), part)
                    os.replace(part, os.path.join(folder, name))
                theirs = mine
            except OSError:
                pass
        ready |= theirs == mine
    return ready


def _number(version):
    return tuple(int(n) for n in re.findall(r"\d+", version))


def older():
    """True when a Blender here has some version of the add-on."""
    return bool(folders())


def pack(path, first=None):
    """Writes the add-on as a zip that Blender can install."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("__init__.py", "blender_manifest.toml"):
            z.write(os.path.join(SOURCE, name), name)
        if first:
            z.writestr("first.opendex", json.dumps(first))
    return path


def first_drop(note, asset):
    """What to drag into an open Blender without the add-on: Blender asks to install it, and it then
    goes on with this asset."""
    return pack(os.path.join(os.path.dirname(note), "OpenDex for Blender.zip"),
                {"note": note, "time": time.time(), "ask": asset.type != "hdri"})


def install():
    """Puts the add-on into every Blender here. Returns '' or what went wrong."""
    cmds = commands()
    if not cmds:
        return "Blender isn't installed on this computer."
    os.makedirs(paths.DATA, exist_ok=True)
    zip_path = pack(os.path.join(paths.DATA, ADDON + ".zip"))
    errors, good = [], 0
    for cmd in cmds:
        try:
            r = subprocess.run(cmd + ["--background", "--command", "extension", "install-file",
                                      "-r", "user_default", "--enable", zip_path],
                               capture_output=True, text=True, timeout=180, errors="replace")
        except (OSError, subprocess.TimeoutExpired) as e:
            errors.append(str(e))
            continue
        if r.returncode == 0:
            good += 1
        else:
            errors.append((r.stderr or r.stdout).strip()[-600:])
    if good and installed():
        return ""
    v = ""
    try:
        v = subprocess.run(cmds[0] + ["--version"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        pass
    m = re.search(r"Blender (\d+)\.(\d+)", v)
    if m and (int(m[1]), int(m[2])) < (4, 2):
        return f"This needs Blender 4.2 or newer, and yours is {m[1]}.{m[2]}."
    return "Blender didn't take the add-on.\n\n" + "\n".join(errors)


def takes(asset):
    if asset.type in ("material", "hdri", "image"):
        return True
    return asset.type in ("model", "project") and asset.ext in TAKES


def drop_data(asset, texture_size=0):
    data = {"name": asset.name, "type": asset.type, "ext": asset.ext, "main": asset.main}
    if asset.type == "material":
        data["maps"] = asset.maps(texture_size)
    elif asset.type == "image":
        data["maps"] = {"color": asset.main}
    elif asset.type == "model":
        data["files"], data["sets"] = textures_for(asset)
    return data


def drop_file(asset, texture_size=0):
    """Writes the .opendex file that Blender's add-on reads, and returns its path."""
    return _write_note(asset.name, drop_data(asset, texture_size))


# ---- a drag of something that isn't downloaded yet ------------------------------------------
# The note names a second file, which says how far it is and in the end what to add. Blender leaves
# note.taken when it has the note, and note.stop when it's called off there.

def waiting_note(item):
    note = _write_note(item.name, {"name": item.name, "type": item.type, "size": item.size, "waiting": True})
    tell(note, "loading", at=0)
    return note


def tell(note, state, **more):
    """state: loading (at: 0 to 1), ready (drop: what a normal note says), failed (why) or stopped."""
    part = note + ".part"
    try:
        with open(part, "w", encoding="utf-8") as f:
            json.dump({"state": state, **more}, f)
        os.replace(part, note + ".state")
    except OSError:
        pass                                    # Blender notices that nothing comes any more


def taken(note):
    return os.path.exists(note + ".taken")


def called_off(note):
    return os.path.exists(note + ".stop")


def asset_in(folder, type_):
    """The asset of this type in a folder that was just downloaded."""
    lib, stack = Library(), [folder]
    while stack:
        path = stack.pop()
        assets, subdirs = read_dir(path)
        lib.put(path, folder, assets)
        stack += [os.path.join(path, s) for s in subdirs]
    fits = [a for a in lib.all() if a.type == type_ and takes(a)]
    if not fits:
        raise ValueError("there's nothing in it that Blender takes")
    return max(fits, key=lambda a: len(a.files))


def _write_note(title, data):
    os.makedirs(paths.DROPS, exist_ok=True)
    for old in glob.glob(os.path.join(glob.escape(paths.DROPS), "*")):
        try:
            if time.time() - os.path.getmtime(old) > 86400:
                shutil.rmtree(old)
        except OSError:
            pass
    folder = tempfile.mkdtemp(dir=paths.DROPS)
    name = re.sub(r"[^\w\- ]+", "_", title).strip()[:80] or "asset"
    path = os.path.join(folder, name + ".opendex")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path
