# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from opendex import blender, online, paths  # noqa: E402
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

    def test_something_that_is_not_downloaded_yet(self):
        item = online.Item(source="Poly Haven", key="chair", name="Chair", type="model", size=[1, 2, 3])
        note = blender.waiting_note(item)

        def read(path):
            with open(path) as f:
                return json.load(f)
        self.assertEqual(read(note), {"name": "Chair", "type": "model", "size": [1, 2, 3], "waiting": True})
        self.assertEqual(read(note + ".state"), {"state": "loading", "at": 0})
        self.assertFalse(blender.taken(note) or blender.called_off(note))
        for sign in ("taken", "stop"):
            open(f"{note}.{sign}", "w").close()
        self.assertTrue(blender.taken(note) and blender.called_off(note))

    def test_the_asset_in_a_download(self):
        folder = os.path.join(self.tmp.name, "wall")
        os.makedirs(os.path.join(folder, "textures"))
        for name in ("wall_diff_2k.jpg", "wall_rough_2k.jpg", "readme.txt"):
            open(os.path.join(folder, "textures", name), "w").close()
        a = blender.asset_in(folder, "material")
        self.assertEqual(sorted(a.maps()), ["color", "roughness"])
        with self.assertRaises(ValueError):
            blender.asset_in(folder, "hdri")

    def test_old_half_downloads_go_away(self):
        for name, age in (("old", 90000), ("new", 0)):
            path = os.path.join(self.tmp.name, ".download-" + name)
            os.makedirs(path)
            os.utime(path, (time.time() - age,) * 2)
        online._clean(self.tmp.name)
        self.assertEqual(os.listdir(self.tmp.name), [".download-new"])


class AddOn(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"HOME": self.tmp.name, "XDG_CONFIG_HOME": self.tmp.name + "/config"})
        for p in (env, mock.patch.object(paths, "DATA", self.tmp.name + "/data"),
                  mock.patch.object(blender, "version_of", lambda exe: "5.3" if exe else "")):
            p.start()
            self.addCleanup(p.stop)
        os.makedirs(paths.DATA)

    def put(self, folder, version):
        folder = os.path.join(self.tmp.name, folder, "opendex_drop")
        os.makedirs(folder)
        for name, text in (("__init__.py", "old"), ("blender_manifest.toml", f'version = "{version}"\n')):
            with open(os.path.join(folder, name), "w") as f:
                f.write(text)
        return folder

    def text(self, folder):
        with open(os.path.join(folder, "__init__.py")) as f:
            return f.read()

    def test_nothing_there(self):
        self.assertFalse(blender.installed("/b") or blender.older())

    def test_too_old_to_load_itself_again(self):
        folder = self.put("config/blender/5.3/extensions/user_default", "1.3.0")
        self.assertFalse(blender.installed("/b"))
        self.assertEqual((self.text(folder), blender.older()), ("old", True))

    def test_updated_without_asking(self):
        folder = self.put("config/blender/5.3/extensions/user_default", "1.5.0")
        with mock.patch.object(blender, "_version", lambda p, real=blender._version:
                               "1.10.0" if p.startswith(blender.SOURCE) else real(p)):
            self.assertTrue(blender.installed("/b"))
        self.assertIn("bpy", self.text(folder))
        self.assertEqual(sorted(os.listdir(folder)), ["__init__.py", "blender_manifest.toml"])

    def test_found_where_the_add_on_says(self):
        folder = self.put("elsewhere", blender._version(os.path.join(blender.SOURCE, "blender_manifest.toml")))
        self.assertFalse(blender.installed("/b"))
        with open(os.path.join(paths.DATA, "blender-5.3.json"), "w") as f:
            json.dump({"blender": "5.3", "folder": folder}, f)
        self.assertTrue(blender.installed("/b"))


if __name__ == "__main__":
    unittest.main()
