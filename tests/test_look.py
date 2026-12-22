# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import sys
import unittest

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "src"))
from opendex.library import Asset, search  # noqa: E402


def asset(name):
    a = Asset({"name": name, "type": "image", "ext": "png", "files": [[name + ".png", "", 0]], "preview": None},
              "/a", "/a", "a")
    a.key = "key " + name
    return a


class Look(unittest.TestCase):
    def test_names_then_labels_then_looks(self):
        assets = [asset(n) for n in ("IMG_1", "IMG_2", "IMG_3", "brick", "IMG_4")]
        labels = {"key IMG_4": "brick, red"}
        found = search(assets, "brick", labels=lambda a: labels.get(a.key, ""),
                       looks={"key IMG_1": .1, "key IMG_3": .3, "key brick": .2})
        self.assertEqual([a.name for a in found], ["brick", "IMG_4", "IMG_3", "IMG_1"])

    def test_without_it_nothing_changes(self):
        assets = [asset("IMG_1"), asset("brick")]
        self.assertEqual([a.name for a in search(assets, "brick")], ["brick"])

    def test_every_file_of_the_model_has_a_checksum(self):
        with open(os.path.join(here, "..", "src", "opendex", "look", "files.json")) as f:
            d = json.load(f)
        self.assertRegex(d["release"], r"^look-\d+$")
        self.assertEqual({"see.onnx", "read.onnx", "pieces.npy", "pieces.txt", "scale.npy", "labels.json",
                          "labels.npy", "online.npz"}, set(d["files"]))
        for size, sha in d["files"].values():
            self.assertTrue(size > 0 and len(sha) == 64)


if __name__ == "__main__":
    unittest.main()
