# SPDX-License-Identifier: GPL-3.0-or-later
"""Textures that belong to a model, and zipped downloads."""
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from opendex import archive, scan  # noqa: E402
from opendex.library import Library, search  # noqa: E402


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.top = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, name, data="x"):
        path = os.path.join(self.top, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(data)

    def library(self):
        db = scan.open_index(os.path.join(self.top, ".index", "i.sqlite"))
        scan.scan(self.top, db, lambda o: None)
        lib = Library()
        lib.load(db, [self.top])
        db.close()
        return lib


class Parts(Folder):
    def test_textures_go_with_their_model(self):
        self.file("chair/chair.gltf", '{"images":[{"uri":"textures/my%20chair_diff.jpg"},{"uri":"textures/seat_nor.jpg"}]}')
        for n in ("my chair_diff.jpg", "my chair_rough.jpg", "seat_diff.jpg", "seat_nor.jpg", "other.png"):
            self.file("chair/textures/" + n)
        self.file("desk/source/desk.obj")
        self.file("desk/source/desk.mtl", "newmtl a\nmap_Kd -s 1 1 1 top.png\n")
        self.file("desk/textures/top.png")
        self.file("walls/brick_diff.jpg")
        self.file("walls/brick_nor.jpg")
        lib = self.library()
        self.assertEqual({a.name for a in lib.listed("")}, {"chair", "desk", "other", "brick"})
        self.assertEqual({a.name for a in lib.all() if a.part}, {"my_chair", "seat", "top"})
        self.assertEqual(lib.hidden, 3)
        self.assertEqual({a.name for a in lib.listed(os.path.join(self.top, "desk", "textures"))}, {"top"})
        self.assertEqual([a.name for a in search(lib.listed("", True), "chair")], ["chair", "other", "my_chair", "seat"])
        lib.parts_too = True
        self.assertEqual(len(lib.listed("")), 7)


class Zips(Folder):
    def zip(self, name, files):
        with zipfile.ZipFile(os.path.join(self.top, name), "w") as z:
            for n in files:
                z.writestr(n, "x" * 10)

    def test_found_and_unpacked(self):
        self.zip("Bricks_1K-JPG.zip", ["Bricks_1K-JPG_Color.jpg", "Bricks_1K-JPG_NormalGL.jpg", "Bricks.png"])
        self.zip("letters.zip", ["a.txt", "holiday.jpg"])
        self.file("broken.zip", "not a zip")
        found = self.library().listed("")
        self.assertEqual([(a.name, a.type, a.shows) for a in found], [("Bricks_1K-JPG", "zip", "Bricks.png")])
        folder = archive.unpack(found[0].main)
        self.assertEqual(folder, os.path.join(self.top, "Bricks_1K-JPG"))
        self.assertEqual([(a.name, a.type) for a in self.library().listed("")], [("Bricks", "material")])

    def test_one_folder_inside_and_nothing_overwritten(self):
        self.zip("Chair.zip", ["Chair/chair.fbx", "Chair/textures/chair_diff.png"])
        self.file("Chair/mine.txt")
        folder = archive.unpack(os.path.join(self.top, "Chair.zip"))
        self.assertEqual(os.path.basename(folder), "Chair (2)")
        self.assertEqual(sorted(os.listdir(folder)), ["chair.fbx", "textures"])

    def test_no_way_out_of_the_folder(self):
        self.zip("bad.zip", ["../../evil.fbx", "a.fbx"])
        with self.assertRaises(ValueError):
            archive.unpack(os.path.join(self.top, "bad.zip"))
        self.assertEqual(os.listdir(self.top), ["bad.zip"])


if __name__ == "__main__":
    unittest.main()
