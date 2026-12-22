# SPDX-License-Identifier: GPL-3.0-or-later
"""Search by look for real: gets the Python packages, labels pictures with meaningless names and
finds them by words and by another picture.
Run: python3 tests/look.py MODEL PICTURES   (PICTURES: a folder with <word>.<ext> files, or
nothing for a few drawn here; then only that everything runs is checked)"""
import os
import shutil
import sys
import tempfile
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "src"))
model = os.path.abspath(sys.argv[1])
given = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else ""
home = os.environ["HOME"] = tempfile.mkdtemp()
# without the last ones onnxruntime would keep quiet by itself, and hide that it reports home elsewhere
for v in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "CI", "GITHUB_ACTIONS"):
    os.environ.pop(v, None)
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = ("--no-sandbox --enable-unsafe-swiftshader --ignore-gpu-blocklist "
                                            "--disable-gpu-compositing")


from PyQt6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from opendex import app  # noqa: E402
from opendex.look import files  # noqa: E402

lib = os.path.join(home, "stuff")
os.makedirs(lib)
qa = QApplication(sys.argv[:1])
names = {}
if given:
    for i, f in enumerate(sorted(os.listdir(given))):
        names[f"IMG_{i * 37 + 1000}x"] = os.path.splitext(f)[0]
        shutil.copy(os.path.join(given, f), os.path.join(lib, f"IMG_{i * 37 + 1000}x_color" + os.path.splitext(f)[1]))
        shutil.copy(os.path.join(given, f), os.path.join(lib, f"IMG_{i * 37 + 1000}x_roughness" + os.path.splitext(f)[1]))
else:
    img = QImage(512, 512, QImage.Format.Format_RGB32)
    img.fill(QColor("#c8c0b0"))
    p = QPainter(img)
    for y in range(16):
        for x in range(-1, 8):
            p.fillRect(x * 68 + (y % 2) * 34, y * 32, 64, 28, QColor(150 + x * 5, 60 + y * 2, 45))
    p.end()
    img.save(os.path.join(lib, "IMG_1000x.png"))
    names["IMG_1000x"] = "brick"
with open(os.path.join(lib, "zzz.obj"), "w") as f:
    f.write("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nv 0 0 1\nv 1 0 1\nv 1 1 1\nv 0 1 1\n"
            "f 1 4 3 2\nf 5 6 7 8\nf 1 2 6 5\nf 2 3 7 6\nf 3 4 8 7\nf 4 1 5 8\n")

os.makedirs(files.MODEL)
for n in files.LIST["files"]:
    os.symlink(os.path.join(model, n), os.path.join(files.MODEL, n))
assert files._missing_files() == [], files._missing_files()


def until(what, done, seconds):
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "waited too long: " + what
        qa.processEvents()
        time.sleep(0.02)


w = app.Window()
w.show()
w.add_root(lib)
until("the scan", lambda: len(w.lib.all()) == len(names) + 1, 60)
w.get_look()
until("the packages", lambda: w.look.on, 300)
print("on:", w.bar.text.text())
began = time.monotonic()
until("labelling", lambda: len(w.look.labels) == len(names) + 1, 240)
print(f"{len(names) + 1} assets looked at in {time.monotonic() - began:.1f} s")
by_name = {a.name: a for a in w.lib.all()}
for n, a in sorted(by_name.items()):
    print(" ", n, names.get(n, "a box"), "->", w.look.labels_of(a))


def ask(text):
    w.local.search.setText(text)
    until("an answer", lambda: w.looks.get("text") == text, 60)
    return [names.get(a.name, a.name) for a in w.local.cards.items]


t = time.monotonic()
for q in sorted(set(names.values())):
    print(f"“{q.replace('_', ' ')}” ->", ask(q.replace("_", " "))[:4], f"{time.monotonic() - t:.2f} s")
    t = time.monotonic()
w.find_like(by_name[sorted(names)[0]])
until("the same look", lambda: "like" in w.looks, 60)
assert w.local.cards.items[0].name == sorted(names)[0], "an asset doesn't look like itself"
first = os.path.join(lib, next(f for f in sorted(os.listdir(lib)) if f.startswith("IMG_")))
w.end_like()
w.start_like("photo", picture=first)
until("search with a picture", lambda: "like" in w.looks, 60)
assert w.local.cards.items[0].name == sorted(names)[0], "a picture doesn't find its asset"
w.start_like("broken", picture=os.path.join(lib, "zzz.obj"))
until("the error", lambda: "can't be read" in w.bar.text.text(), 60)
w.end_like()
w.drop_look()
assert not os.path.exists(files.HOME) and not w.look.on
assert not os.path.exists(os.path.join(home, ".cache", "Microsoft")), "onnxruntime reports to Microsoft"
w.close()
print("look ok")
sys.stdout.flush()
os._exit(0)
