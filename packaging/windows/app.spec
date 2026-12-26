# -*- mode: python -*-
# PyInstaller: OpenDex for Windows, one folder. Built by build.ps1.
import os
import sys
from PyInstaller.utils.hooks import collect_all, collect_submodules

root = os.path.abspath(os.path.join(SPECPATH, "..", ".."))
src = os.path.join(root, "src")
sys.path.insert(0, src)
hidden, datas, binaries = [], [(os.path.join(root, "VERSION"), ".")], []
import glob
hidden += collect_submodules("opendex")
datas += [(os.path.join(src, "opendex", "web"), "opendex/web"), (os.path.join(src, "opendex", "look", "files.json"), "opendex/look"),
          (os.path.join(root, "blender", "opendex_drop"), "blender/opendex_drop")]
# search by look downloads onnxruntime, which needs these
for name in ("msvcp140*.dll", "vcruntime140*.dll") if sys.platform == "win32" else ():
    binaries += [(f, ".") for f in glob.glob(os.path.join(os.environ["SystemRoot"], "System32", name))]
# the whole standard library: numpy is downloaded later and may need any of it
for m in sys.stdlib_module_names - {"antigravity", "this", "idlelib", "lib2to3", "tkinter", "turtle", "turtledemo", "test"}:
    try:
        hidden += collect_submodules(m)
    except Exception:
        pass

a = Analysis([os.path.join(root, "src/opendex-app")], pathex=[src], hiddenimports=hidden,
             datas=datas, binaries=binaries, excludes=["tkinter"],
             runtime_hooks=[os.path.join(SPECPATH, "runtime.py")])
pyz = PYZ(a.pure)
utf8 = [("X utf8_mode=1", None, "OPTION")]  # files are UTF-8, like on Linux
icon = os.path.join(root, "data", "icon.png")
icon = icon if os.path.exists(icon) else "NONE"
gui = EXE(pyz, a.scripts, utf8, exclude_binaries=True, name="OpenDex", console=False, icon=icon)

coll = COLLECT(gui, a.binaries, a.datas, name="OpenDex")
