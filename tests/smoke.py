# SPDX-License-Identifier: GPL-3.0-or-later
"""Opens the real window on a small library and checks that things are found and drawn.
Run: QT_QPA_PLATFORM=offscreen python3 tests/smoke.py [path to the app's lib folder]"""
import os
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "..", "src"))
home = os.environ["HOME"] = tempfile.mkdtemp()
for v in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ.pop(v, None)
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = ("--no-sandbox --enable-unsafe-swiftshader --ignore-gpu-blocklist "
                                            "--disable-gpu-compositing")

from PyQt6.QtCore import QTimer  # noqa: E402
from PyQt6.QtGui import QColor, QImage  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from opendex import app  # noqa: E402

lib = os.path.join(home, "my stuff")
os.makedirs(os.path.join(lib, "deep", "textures"))
for name, colour in (("Red_Wall_Color.png", "#c03020"), ("Red_Wall_Roughness.png", "#808080"),
                     ("Red_Wall_NormalGL.png", "#8080ff"), ("holiday.png", "#00ff00")):
    img = QImage(64, 64, QImage.Format.Format_RGB32)
    img.fill(QColor(colour))
    assert img.save(os.path.join(lib, name))
with open(os.path.join(lib, "deep", "box.obj"), "w") as f:
    f.write("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nv 0 0 1\nv 1 0 1\nv 1 1 1\nv 0 1 1\n"
            "f 1 4 3 2\nf 5 6 7 8\nf 1 2 6 5\nf 2 3 7 6\nf 3 4 8 7\nf 4 1 5 8\n")

qa = QApplication(sys.argv[:1])
w = app.Window()
w.show()
w.add_root(lib)
shown = []
w.viewer.said.connect(shown.append)
left = [150 if os.environ.get("SMOKE_NO_3D") else 600]


def check():
    left[0] -= 1
    got = {a.name: a for a in w.lib.all()}
    done = [n for n, a in got.items() if a.id in w.local.cards.pictures]
    if len(done) == 3 and not w.viewer.isVisible():
        w.local.grid.setCurrentIndex(w.local.cards.index(w.local.cards.row_of(got["Red_Wall"].id)))
        w.open_viewer()
    if any(m["what"] == "shown" for m in shown) or not left[0]:
        qa.quit()


timer = QTimer(interval=100)
timer.timeout.connect(check)
timer.start()
qa.exec()
pictures = {a.name: w.local.cards.pictures.get(a.id) for a in w.lib.all()}
print({n: bool(p) for n, p in pictures.items()}, shown)
assert set(pictures) == {"Red_Wall", "holiday", "box"}, "didn't find the right assets"
if os.environ.get("SMOKE_NO_3D"):       # a machine without a graphics card, where the browser can't draw 3D
    assert pictures["holiday"], "the picture's preview is missing"
    print("no graphics card here: the 3D previews weren't checked")
else:
    assert all(pictures.values()), "a preview is missing"
    middle = pictures["Red_Wall"].toImage().pixelColor(160, 160)
    assert middle.red() > 2 * middle.blue() > 0, f"the material isn't red: {middle.name()}"
    assert any(m["what"] == "shown" for m in shown), "the big viewer didn't show the material"
w.local.search.setText("red wa")
w.apply()
assert [a.name for a in w.local.cards.items] == ["Red_Wall"], "search is wrong"
w.close()
print("window ok")
sys.stdout.flush()
os._exit(0)
