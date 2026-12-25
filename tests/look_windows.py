# SPDX-License-Identifier: GPL-3.0-or-later
"""Search by look in the installed Windows app: gets the packages and the model with the app's
own Python, then searches with words and with a picture.
Run: "OpenDex.exe" -m look_windows REPORT, with this folder in PYTHONPATH"""
import json
import os
import subprocess
import sys

from PyQt6.QtGui import QColor, QImage

from opendex.look import files

os.environ["ORT_DISABLE_TELEMETRY"] = "1"        # like the app does
with open(sys.argv[1], "w", encoding="utf-8") as report:
    sys.stdout = sys.stderr = report
    files.download()
    assert files.ready()
    picture = os.path.join(files.HOME, "test é.png")
    image = QImage(256, 256, QImage.Format.Format_RGB32)
    image.fill(QColor("#a04020"))
    assert image.save(picture)
    for ask in ({"id": 1, "text": "brick wall"}, {"id": 2, "picture": picture}):
        p = subprocess.run([sys.executable, "-m", "opendex.look.worker", "find"],
                           input=json.dumps(ask).encode() + b"\n", capture_output=True, timeout=240)
        print(p.stdout.decode()[:300], p.stderr.decode()[-3000:], flush=True)
        assert p.returncode == 0 and json.loads(p.stdout).get("web"), "no answer"
    files.remove()
    print("search by look ok")
