# SPDX-License-Identifier: GPL-3.0-or-later
"""Takes what's dragged out of OpenDex: a texture becomes a finished material on the object
under the mouse, a model is placed under the mouse with its textures, an HDRI lights the scene.

OpenDex drops one small .opendex file that says which asset it is and where its files are."""
import json
import os

import bpy
from bpy_extras import view3d_utils
from mathutils import Vector

DATA_MAPS = {"color", "emission", "sheen"}      # every other map is numbers, not colours


def _plain(s):
    return "".join(c for c in s.lower() if c.isalnum())


def match_set(material, sets, alone=False):
    """The texture set that belongs to a material's name (as library.py in the app)."""
    m = _plain(material)
    best, score = None, 0
    for s in sets:
        n = _plain(s["name"])
        if not n or not m:
            continue
        points = 3 if n == m else 2 if len(m) > 2 and n.endswith(m) else \
            1 if len(m) > 3 and len(n) > 3 and (m in n or n in m) else 0
        if points > score:
            best, score = s, points
    if best is None and alone and len(sets) == 1:
        return sets[0]
    return best


# ---- materials ----------------------------------------------------------------------------

def fill_material(mat, maps, uvs=True):
    """Sets up a Principled BSDF with the maps {kind: file}."""
    if mat.node_tree is None:
        mat.use_nodes = True
    tree = mat.node_tree
    nodes, links = tree.nodes, tree.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (500, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (150, 0)
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    coords = nodes.new("ShaderNodeTexCoord")
    coords.location = (-1150, 0)
    mapping = nodes.new("ShaderNodeMapping")
    mapping.location = (-950, 0)
    links.new(coords.outputs["UV" if uvs else "Object"], mapping.inputs["Vector"])
    row = [400]

    def image(kind):
        path = maps.get(kind)
        if not path:
            return None
        try:
            img = bpy.data.images.load(path, check_existing=True)
        except RuntimeError:
            return None
        if kind not in DATA_MAPS:
            img.colorspace_settings.is_data = True
        node = nodes.new("ShaderNodeTexImage")
        node.image, node.label = img, kind.replace("_", " ").title()
        node.location = (-700, row[0])
        node.hide = True
        row[0] -= 60
        if not uvs:
            node.projection, node.projection_blend = "BOX", 0.2
        links.new(mapping.outputs["Vector"], node.inputs["Vector"])
        return node

    def side(kind, y):
        n = nodes.new(kind)
        n.location = (-350, y)
        return n

    def split(node, y):
        n = side("ShaderNodeSeparateColor", y)
        links.new(node.outputs["Color"], n.inputs["Color"])
        return n

    def invert(socket, y):
        n = side("ShaderNodeInvert", y)
        links.new(socket, n.inputs["Color"])
        return n.outputs["Color"]

    color = image("color")
    if color:
        links.new(color.outputs["Color"], bsdf.inputs["Base Color"])
    rough = image("roughness")
    metal = image("metallic")
    rough = rough and rough.outputs["Color"]
    metal = metal and metal.outputs["Color"]
    if not rough and "gloss" in maps:
        gloss = image("gloss")
        rough = gloss and invert(gloss.outputs["Color"], 100)
    for kind, r, m, flip in (("arm", "Green", "Blue", False), ("metalrough", "Green", "Blue", False),
                             ("rma", "Red", "Green", False), ("ao_rough", "Green", None, False),
                             ("maskmap", "Alpha", "Red", True), ("metalsmooth", "Alpha", "Red", True)):
        if kind not in maps or (rough and (metal or m is None)):
            continue
        node = image(kind)
        if not node:
            continue
        rgb = split(node, 0)
        if not rough:
            rough = node.outputs["Alpha"] if r == "Alpha" else rgb.outputs[r]
            if flip:
                rough = invert(rough, 60)
        if not metal and m:
            metal = rgb.outputs[m]
    if rough:
        links.new(rough, bsdf.inputs["Roughness"])
    if metal:
        links.new(metal, bsdf.inputs["Metallic"])
    normal = image("normal")
    normal = normal and normal.outputs["Color"]
    if not normal and "normal_dx" in maps:      # green points the other way in DirectX maps
        dx = image("normal_dx")
        if dx:
            rgb = split(dx, -200)
            flip = side("ShaderNodeMath", -260)
            flip.operation = "SUBTRACT"
            flip.inputs[0].default_value = 1.0
            links.new(rgb.outputs["Green"], flip.inputs[1])
            join = side("ShaderNodeCombineColor", -320)
            links.new(rgb.outputs["Red"], join.inputs["Red"])
            links.new(flip.outputs[0], join.inputs["Green"])
            links.new(rgb.outputs["Blue"], join.inputs["Blue"])
            normal = join.outputs["Color"]
    last = None
    if normal:
        last = nodes.new("ShaderNodeNormalMap")
        last.location = (-100, -300)
        links.new(normal, last.inputs["Color"])
    if "bump" in maps:
        node = image("bump")
        if node:
            bump = nodes.new("ShaderNodeBump")
            bump.location = (-100, -450)
            bump.inputs["Strength"].default_value = 0.3
            links.new(node.outputs["Color"], bump.inputs["Height"])
            if last:
                links.new(last.outputs["Normal"], bump.inputs["Normal"])
            last = bump
    if last:
        links.new(last.outputs["Normal"], bsdf.inputs["Normal"])
    opacity = image("opacity")
    if opacity:
        links.new(opacity.outputs["Color"], bsdf.inputs["Alpha"])
    emission = image("emission")
    if emission:
        links.new(emission.outputs["Color"], bsdf.inputs["Emission Color"])
        bsdf.inputs["Emission Strength"].default_value = 1.0
    height = image("height")
    if height:
        disp = nodes.new("ShaderNodeDisplacement")
        disp.location = (150, -450)
        disp.inputs["Scale"].default_value = 0.02
        links.new(height.outputs["Color"], disp.inputs["Height"])
        links.new(disp.outputs["Displacement"], out.inputs["Displacement"])
    return mat


def apply_material(data, obj, slot):
    has_uvs = bool(getattr(obj.data, "uv_layers", None))
    name = data["name"] if has_uvs else data["name"] + " (no UVs)"
    mat = bpy.data.materials.get(name)
    if mat is None or mat.get("opendex") != data["main"]:
        mat = fill_material(bpy.data.materials.new(name), data["maps"], has_uvs)
        mat["opendex"] = data["main"]
    if not obj.material_slots:
        obj.data.materials.append(mat)
    else:
        obj.material_slots[min(slot, len(obj.material_slots) - 1)].material = mat
    return mat


# ---- models -------------------------------------------------------------------------------

def _op(*names):
    """The first of these operators this Blender has."""
    for name in names:
        area, op = name.split(".")
        found = getattr(getattr(bpy.ops, area), op)
        try:
            found.get_rna_type()
            return found
        except KeyError:
            continue
    return None


IMPORTERS = {
    "fbx": ("wm.fbx_import", "import_scene.fbx"), "obj": ("wm.obj_import",),
    "gltf": ("import_scene.gltf",), "glb": ("import_scene.gltf",), "stl": ("wm.stl_import",),
    "ply": ("wm.ply_import",), "dae": ("wm.collada_import",), "abc": ("wm.alembic_import",),
    "usd": ("wm.usd_import",), "usda": ("wm.usd_import",), "usdc": ("wm.usd_import",),
    "usdz": ("wm.usd_import",),
}


def _find(path, files):
    name = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name in files:
        return files[name]
    stem = name.rpartition(".")[0]
    return next((p for n, p in files.items() if stem and n.rpartition(".")[0] == stem), None)


def _fix_textures(objects, images, data):
    """Points the new pictures at files that exist, and gives untextured materials theirs."""
    files, sets = data.get("files", {}), data.get("sets", [])
    for img in images:
        if img.source == "FILE" and not img.packed_file and \
                not os.path.exists(bpy.path.abspath(img.filepath)):
            found = _find(img.filepath or img.name, files)
            if found:
                img.filepath = found
                img.reload()
    mats = {s.material for o in objects for s in o.material_slots if s.material}
    bare = [o for o in objects if o.type == "MESH" and not any(s.material for s in o.material_slots)]
    for mat in mats:
        used = [n.image for n in (mat.node_tree.nodes if mat.node_tree else ())
                if n.type == "TEX_IMAGE" and n.image]
        if any(i.packed_file or os.path.exists(bpy.path.abspath(i.filepath)) for i in used):
            continue
        s = match_set(mat.name.split(".")[0], sets, len(mats) == 1)
        if s:
            fill_material(mat, s["maps"])
    if bare and not mats and len(sets) == 1:
        mat = fill_material(bpy.data.materials.new(sets[0]["name"]), sets[0]["maps"])
        for o in bare:
            o.data.materials.append(mat)


def add_model(context, data, where):
    path, ext = data["main"], data["ext"]
    before, had = set(bpy.data.objects), set(bpy.data.images)
    if ext == "blend":
        with bpy.data.libraries.load(path) as (inside, wanted):
            wanted.objects = list(inside.objects)
        new = [o for o in wanted.objects if o and o.type not in {"CAMERA", "LIGHT"}]
        for o in wanted.objects:
            if o and o not in new:
                bpy.data.objects.remove(o)
        for o in new:
            context.collection.objects.link(o)
        for o in context.selected_objects:
            o.select_set(False)
        for o in new:
            o.select_set(True)
    else:
        op = _op(*IMPORTERS.get(ext, ()))
        if op is None:
            raise ValueError(f"this Blender can't open .{ext} files")
        op(filepath=path)
        new = [o for o in bpy.data.objects if o not in before]
    if not new:
        raise ValueError("there was nothing in the file")
    _fix_textures(new, [i for i in bpy.data.images if i not in had], data)
    if where is not None:
        for o in new:
            if o.parent is None or o.parent not in new:
                o.matrix_world.translation += where
    context.view_layer.objects.active = next((o for o in new if o.type == "MESH"), new[0])
    return new


def add_hdri(context, data):
    world = bpy.data.worlds.new(data["name"])
    if world.node_tree is None:
        world.use_nodes = True
    nodes, links = world.node_tree.nodes, world.node_tree.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputWorld")
    back = nodes.new("ShaderNodeBackground")
    env = nodes.new("ShaderNodeTexEnvironment")
    mapping = nodes.new("ShaderNodeMapping")
    coords = nodes.new("ShaderNodeTexCoord")
    for i, n in enumerate((coords, mapping, env, back, out)):
        n.location = (-800 + i * 220, 0)
    env.image = bpy.data.images.load(data["main"], check_existing=True)
    links.new(coords.outputs["Generated"], mapping.inputs["Vector"])
    links.new(mapping.outputs["Vector"], env.inputs["Vector"])
    links.new(env.outputs["Color"], back.inputs["Color"])
    links.new(back.outputs["Background"], out.inputs["Surface"])
    context.scene.world = world
    return world


# ---- the drop -----------------------------------------------------------------------------

def under_mouse(context, xy):
    """(object, material slot, point) under the mouse in the 3D view. With nothing there,
    the point is on the floor."""
    region, view = context.region, context.region_data
    start = view3d_utils.region_2d_to_origin_3d(region, view, xy)
    way = view3d_utils.region_2d_to_vector_3d(region, view, xy)
    graph = context.evaluated_depsgraph_get()
    hit, point, _, face, obj, _ = context.scene.ray_cast(graph, start, way)
    if hit:
        slot = 0
        try:
            slot = obj.evaluated_get(graph).data.polygons[face].material_index
        except (AttributeError, IndexError):
            pass
        return obj, slot, point
    if abs(way.z) > 1e-4 and -start.z / way.z > 0:
        point = start + way * (-start.z / way.z)
        if point.length < 1000:
            return None, 0, point
    return None, 0, Vector((0, 0, 0))


class OPENDEX_OT_drop(bpy.types.Operator):
    bl_idname = "opendex.drop"
    bl_label = "Add from OpenDex"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})

    def invoke(self, context, event):
        self.target = (None, 0, None)
        if context.region_data and context.area.type == "VIEW_3D":
            self.target = under_mouse(context, (event.mouse_region_x, event.mouse_region_y))
        return self.execute(context)

    def execute(self, context):
        obj, slot, point = getattr(self, "target", (None, 0, None))
        try:
            with open(self.filepath, encoding="utf-8") as f:
                data = json.load(f)
            if context.mode != "OBJECT" and data["type"] in ("model", "project"):
                bpy.ops.object.mode_set(mode="OBJECT")
            if data["type"] == "material":
                if obj is None or not hasattr(obj.data, "materials"):
                    self.report({"WARNING"}, "Drop the texture on an object")
                    return {"CANCELLED"}
                if obj.library or obj.data.library:
                    self.report({"WARNING"}, "That object is linked from another file")
                    return {"CANCELLED"}
                apply_material(data, obj, slot)
            elif data["type"] == "hdri":
                add_hdri(context, data)
            else:
                add_model(context, data, point)
        except (OSError, ValueError, KeyError, RuntimeError) as e:
            self.report({"ERROR"}, f"That can't be added: {e}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Added {data['name']}")
        return {"FINISHED"}


class OPENDEX_FH_drop(bpy.types.FileHandler):
    bl_idname = "OPENDEX_FH_drop"
    bl_label = "OpenDex"
    bl_import_operator = "opendex.drop"
    bl_file_extensions = ".opendex"

    @classmethod
    def poll_drop(cls, context):
        return context.area is not None and context.area.type == "VIEW_3D"


CLASSES = (OPENDEX_OT_drop, OPENDEX_FH_drop)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
