# SPDX-License-Identifier: GPL-3.0-or-later
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from opendex.naming import group_folder, pick_maps, split_name, stem_ext  # noqa: E402


def groups(*names):
    return {(a["type"], a["name"]): a for a in group_folder("folder", names)}


class Names(unittest.TestCase):
    def check(self, name, key, kind, res=0):
        n = split_name(stem_ext(name)[0])
        self.assertEqual((n.key, n.kind, n.res), (key, kind, res), name)

    def test_sites(self):
        self.check("PavingStones152_1K-JPG_AmbientOcclusion.jpg", "pavingstones152", "ao", 1024)
        self.check("PavingStones152_1K-JPG_NormalGL.jpg", "pavingstones152", "normal", 1024)
        self.check("PavingStones152_1K-JPG_NormalDX.jpg", "pavingstones152", "normal_dx", 1024)
        self.check("wood_floor_nor_gl_2k.exr", "wood_floor", "normal", 2048)
        self.check("wood_floor_nor_dx_2k.exr", "wood_floor", "normal_dx", 2048)
        self.check("wood_floor_diff_4k.jpg", "wood_floor", "color", 4096)
        self.check("wood_floor_arm_2k.jpg", "wood_floor", "arm", 2048)
        self.check("sbbihkp_2K_Albedo.jpg", "sbbihkp", "color", 2048)
        self.check("vjyhbjq_4K_Normal_LOD0.jpg", "vjyhbjq", "normal", 4096)
        self.check("Poliigon_WoodCladding_14123_BaseColor_2K.png", "poliigon_woodcladding_14123", "color", 2048)
        self.check("BricksOld_COL_2K_METALNESS.png", "bricksold", "color", 2048)
        self.check("BricksOld_METALNESS_2K_METALNESS.png", "bricksold", "metallic", 2048)
        self.check("TexturesCom_Wood_Planks_1K_roughness.tif", "texturescom_wood_planks", "roughness", 1024)

    def test_habits(self):
        self.check("Normal_GoldSatin.tif", "goldsatin", "normal")
        self.check("AO_DenimWeave.jpg", "denimweave", "ao")
        self.check("OakVeneerBaseColor.jpg", "oakveneer", "color")
        self.check("T_Rock_N.tga", "t_rock", "normal")
        self.check("T_Rock_ORM.tga", "t_rock", "arm")
        self.check("scen_MMaterial_AO_roughness.png", "scen_mmaterial", "ao_rough")
        self.check("wall base color.png", "wall", "color")
        self.check("rough_metal_plate_diff_1k.jpg", "rough_metal_plate", "color", 1024)
        self.check("robot_BaseColor.1001.png", "robot", "color")
        self.check("lamp_baseColorTexture.png", "lamp_basecolortexture", "")


class Groups(unittest.TestCase):
    def test_material_and_preview(self):
        g = groups("Bricks_1K-JPG_Color.jpg", "Bricks_1K-JPG_NormalGL.jpg", "Bricks_1K-JPG_NormalDX.jpg",
                   "Bricks_1K-JPG_Roughness.jpg", "Bricks_PREVIEW.jpg", "Bricks.png")
        self.assertEqual(list(g), [("material", "Bricks")])
        a = g["material", "Bricks"]
        self.assertEqual(a["preview"], "Bricks.png")
        self.assertNotIn("normal_dx", pick_maps(a["files"]))

    def test_sizes_are_one_material(self):
        g = groups("w_diff_1k.jpg", "w_diff_4k.jpg", "w_rough_1k.jpg", "w_rough_4k.jpg")
        self.assertEqual(len(g), 1)
        files = g["material", "w"]["files"]
        self.assertEqual(pick_maps(files)["color"], "w_diff_4k.jpg")
        self.assertEqual(pick_maps(files, 2048)["color"], "w_diff_1k.jpg")

    def test_plain_name_is_the_colour(self):
        g = groups("moss.jpg", "moss_normal.jpg", "moss_rough.jpg")
        self.assertEqual(pick_maps(g["material", "moss"]["files"])["color"], "moss.jpg")

    def test_photos_stay_photos(self):
        g = groups("IMG_0001.jpg", "IMG_0002.jpg", "rough_wood.jpg", "metal_01.jpg", "sunset.png")
        self.assertEqual({k[0] for k in g}, {"image"})
        self.assertEqual(len(g), 5)

    def test_cloth_with_anisotropy(self):
        names = [f"bi_stretch_{m}_2k.jpg" for m in (
            "anisotropy_rotation", "anisotropy_strength", "arm", "diff", "disp", "nor_gl", "spec_ior")]
        g = groups(*names)
        self.assertEqual(list(g), [("material", "bi_stretch")])
        self.assertEqual(set(pick_maps(g["material", "bi_stretch"]["files"])), {
            "aniso_rotation", "anisotropy", "arm", "color", "height", "normal", "specular"})

    def test_several_colours(self):
        g = groups("wall_col_01_1k.jpg", "wall_col_02_1k.jpg", "wall_nor_gl_1k.jpg", "wall_rough_ao_1k.jpg")
        self.assertEqual(list(g), [("material", "wall")])
        self.assertEqual(pick_maps(g["material", "wall"]["files"])["color"], "wall_col_01_1k.jpg")

    def test_two_materials(self):
        g = groups("a_col.png", "a_nrm.png", "b_col.png", "b_nrm.png")
        self.assertEqual(set(g), {("material", "a"), ("material", "b")})

    def test_models(self):
        g = groups("chair.fbx", "chair.png", "desk.obj", "desk.mtl", "tree_LOD0.fbx", "tree_LOD1.fbx",
                   "scene.gltf", "scene.bin", "house.blend")
        self.assertEqual(set(g), {("model", "chair"), ("model", "desk"), ("model", "tree"),
                                  ("model", "scene"), ("project", "house")})
        self.assertEqual(g["model", "chair"]["preview"], "chair.png")
        self.assertEqual([f[0] for f in g["model", "desk"]["files"]], ["desk.obj", "desk.mtl"])
        self.assertEqual(g["model", "tree"]["files"][0][0], "tree_LOD0.fbx")

    def test_hdri(self):
        g = groups("studio_1k.hdr", "studio_4k.hdr", "kloppenheim_puresky_4k.exr", "wood_disp_4k.exr")
        self.assertEqual(g["hdri", "studio"]["files"][0][0], "studio_4k.hdr")
        self.assertIn(("hdri", "kloppenheim_puresky"), g)
        self.assertIn(("image", "wood_disp_4k"), g)

    def test_nameless_maps_take_the_folder_name(self):
        self.assertIn(("material", "folder"), groups("albedo.png", "normal.png", "roughness.png"))


if __name__ == "__main__":
    unittest.main()
