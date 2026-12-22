# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from opendex import blender, paths  # noqa: E402
from opendex.library import Asset  # noqa: E402


class Drops(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old, paths.DROPS = paths.DROPS, self.tmp.name
        self.addCleanup(lambda: setattr(paths, "DROPS", self.old))

    def asset(self, type_, files):
        return Asset({"name": "rock", "type": type_, "ext": "jpg", "files": files, "preview": ""}, "/a", "/a", "")

    def test_first_drag_brings_the_add_on_and_the_asset(self):
        a = self.asset("material", [["rock_arm.jpg", "arm", 2048], ["rock_diff.jpg", "color", 2048]])
        note = blender.drop_file(a, 2048)
        with zipfile.ZipFile(blender.first_drop(note, a)) as z:
            self.assertEqual(sorted(z.namelist()), ["__init__.py", "blender_manifest.toml", "first.opendex"])
            first = json.loads(z.read("first.opendex"))
        self.assertTrue(first["ask"])
        with open(first["note"], encoding="utf-8") as f:
            self.assertEqual(json.load(f)["maps"], {"arm": "/a/rock_arm.jpg", "color": "/a/rock_diff.jpg"})

    def test_a_loose_picture_can_be_a_texture(self):
        a = self.asset("image", [["wall.png", "", 0]])
        self.assertTrue(blender.takes(a))
        with open(blender.drop_file(a), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["maps"], {"color": "/a/wall.png"})


if __name__ == "__main__":
    unittest.main()
