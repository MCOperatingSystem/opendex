# SPDX-License-Identifier: GPL-3.0-or-later
"""Takes what's dragged out of OpenDex: a texture becomes a finished material on the object
under the mouse, a model is placed under the mouse with its textures, an HDRI lights the scene.

OpenDex drops one small .opendex file that says which asset it is and where its files are."""
import json
import math
import os
import time

import addon_utils
import blf
import bpy
import gpu
from bpy.app.handlers import persistent
from gpu_extras.batch import batch_for_shader
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector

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
                             ("rma", "Red", "Green", False), ("ao_rough", "Green", None, False), ("rough_ao", "Red", None, False),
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
    # Woven cloth, brushed metal: as Poly Haven's own materials do it
    aniso = image("anisotropy")
    if aniso:
        links.new(aniso.outputs["Color"], bsdf.inputs["Anisotropic"])
        turn = image("aniso_rotation")
        if turn:
            links.new(turn.outputs["Color"], bsdf.inputs["Anisotropic Rotation"])
        if uvs:
            tangent = side("ShaderNodeTangent", -520)
            tangent.direction_type = "UV_MAP"
            links.new(tangent.outputs["Tangent"], bsdf.inputs["Tangent"])
    if rough and "gloss" not in maps:           # beside gloss it's the older kind, a colour
        spec = image("specular")
        if spec:
            links.new(spec.outputs["Color"], bsdf.inputs["Specular IOR Level"])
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
        # Threads are far lower than bricks. Poly Haven's cloth is all near half a millimetre.
        disp.inputs["Scale"].default_value = 0.0005 if aniso else 0.02
        links.new(height.outputs["Color"], disp.inputs["Height"])
        links.new(disp.outputs["Displacement"], out.inputs["Displacement"])
    return mat


def can_have(obj):
    return obj is not None and hasattr(obj.data, "materials") and not obj.library and not obj.data.library


def show_materials(context):
    """Solid view doesn't show textures, so the first one turns on Material Preview.
    Whoever goes back to Solid after that keeps it."""
    shading = getattr(context.space_data, "shading", None)
    if shading and shading.type in {"SOLID", "WIREFRAME"} and not show_materials.done:
        shading.type = "MATERIAL"
    show_materials.done = True


show_materials.done = False


def apply_material(data, obj, slot):
    has_uvs = bool(getattr(obj.data, "uv_layers", None))
    name = data["name"] if has_uvs else data["name"] + " (no UVs)"
    made_of = json.dumps(data["maps"], sort_keys=True)
    mat = next((m for m in bpy.data.materials if m.get("opendex") == made_of
                and m.name.startswith(name) and not m.library), None)
    if mat is None:
        mat = fill_material(bpy.data.materials.new(name), data["maps"], has_uvs)
        mat["opendex"] = made_of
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


def load_model(context, data):
    """Brings the model in as its file has it, and returns its objects."""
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
    context.view_layer.objects.active = next((o for o in new if o.type == "MESH"), new[0])
    return new


def bounds(context, objects):
    """(lowest corner, highest corner) of everything that can be seen, or None."""
    context.view_layer.update()
    points = [o.matrix_world @ Vector(c) for o in objects
              if o.type in {"MESH", "CURVE", "CURVES", "SURFACE", "META", "FONT", "POINTCLOUD", "VOLUME"}
              for c in o.bound_box]
    if not points:
        return None
    return tuple(Vector(pick(p[i] for p in points) for i in range(3)) for pick in (min, max))


def foot(box):
    """The middle of a box's floor: that's what stands where the mouse is."""
    return Vector(((box[0].x + box[1].x) / 2, (box[0].y + box[1].y) / 2, box[0].z)) if box else Vector()


def placed_at(at, turn):
    """Moves something that stands on (0, 0, 0) to where it goes."""
    return Matrix.Translation(at) @ Matrix.Rotation(turn, 4, "Z")


def move(context, objects, by, title):
    """by: a matrix. Models with a moving part get a parent, or their first frame would take them back."""
    roots = [o for o in objects if o.parent is None or o.parent not in objects]
    if any(o.animation_data and (o.animation_data.action or o.animation_data.nla_tracks) for o in roots):
        empty = bpy.data.objects.new(title, None)
        context.collection.objects.link(empty)
        for o in roots:
            o.parent = empty
        empty.matrix_world = by
        objects.append(empty)
        return
    for o in roots:
        o.matrix_world = by @ o.matrix_world


KINDS = ("objects", "collections", "meshes", "curves", "armatures", "materials", "images", "actions",
         "cameras", "lights", "node_groups", "shape_keys", "texts")


def everything():
    return {k: set(getattr(bpy.data, k)) for k in KINDS}


def undo_load(before):
    """Takes out all that came in since everything() was asked."""
    new = [x for k in KINDS if k != "shape_keys" for x in getattr(bpy.data, k) if x not in before[k]]
    bpy.data.batch_remove(new)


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


# ---- staying up to date ---------------------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))


def version_here():
    try:
        with open(os.path.join(HERE, "blender_manifest.toml"), encoding="utf-8") as f:
            return next((x.split('"')[1] for x in f if x.startswith("version")), "")
    except (OSError, IndexError):
        return ""


VERSION = version_here()        # of the code that runs now. OpenDex may put newer files here


def tell_opendex(note):
    """Leaves word where this add-on is, so OpenDex finds it wherever Blender keeps its add-ons."""
    drops = os.path.dirname(os.path.dirname(os.path.abspath(note)))
    if os.path.basename(drops) != "drops":
        return
    blender = "%d.%d" % bpy.app.version[:2]
    path = os.path.join(os.path.dirname(drops), f"blender-{blender}.json")
    text = json.dumps({"blender": blender, "folder": HERE})
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                if f.read() == text:
                    return
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass


def load_newer(context, note):
    """Loads the newer files of this add-on, and then drops the note again at the same place."""
    window, area = context.window, context.area
    region = context.region

    def again():
        addon_utils.disable(__package__, default_set=False)
        addon_utils.enable(__package__, default_set=False)
        with bpy.context.temp_override(window=window, area=area, region=region):
            bpy.ops.opendex.drop("INVOKE_DEFAULT", filepath=note)
    bpy.app.timers.register(again, first_interval=0.01)


# ---- the drop -----------------------------------------------------------------------------

def under_mouse(context, xy):
    """(object, material slot, point, which way its surface faces) under the mouse in the 3D view.
    With nothing there, the point is on the floor."""
    region, view = context.region, context.region_data
    start = view3d_utils.region_2d_to_origin_3d(region, view, xy)
    way = view3d_utils.region_2d_to_vector_3d(region, view, xy)
    graph = context.evaluated_depsgraph_get()
    hit, point, normal, face, obj, _ = context.scene.ray_cast(graph, start, way)
    if hit:
        slot = 0
        try:
            slot = obj.evaluated_get(graph).data.polygons[face].material_index
        except (AttributeError, IndexError):
            pass
        return obj, slot, point, -normal if normal.dot(way) > 0 else normal.copy()
    if abs(way.z) > 1e-4 and -start.z / way.z > 0:
        point = start + way * (-start.z / way.z)
        if point.length < 1000:
            return None, 0, point, UP
    return None, 0, Vector((0, 0, 0)), UP


def snap(context, box, point, normal):
    """(where the foot of this box goes, how far it's turned) so that it touches the surface there: it stands
    on top, hangs below, or has its back to a wall."""
    size = box[1] - box[0]
    if normal.z > 0.5:
        return point, 0.0
    if normal.z < -0.7:
        return point - Vector((0, 0, size.z)), 0.0
    out = Vector((normal.x, normal.y, 0)).normalized()
    at = point + out * (size.y / 2 + 0.001)
    at.z -= size.z / 2
    # Near the ground it stands on that. From just above the mouse's height, as the ground may be a table.
    hit, floor, *_ = context.scene.ray_cast(context.evaluated_depsgraph_get(), Vector((at.x, at.y, point.z)),
                                            Vector((0, 0, -1)))
    ground = floor.z if hit else 0.0 if point.z >= 0 else None
    if ground is not None and at.z < ground + size.z * 0.25:
        at.z = ground
    return at, math.atan2(out.x, -out.y)        # a model's front is -Y


# ---- what OpenDex is still downloading ------------------------------------------------------

def state_of(note):
    """How far OpenDex is with it: {"state": loading, ready, failed or stopped, ...}"""
    try:
        with open(note + ".state", encoding="utf-8") as f:
            state = json.load(f)
        if state["state"] == "loading" and time.time() - max(
                os.path.getmtime(note + ".state"), os.path.getmtime(note + ".taken")) > 30:
            return {"state": "failed", "why": "OpenDex was closed."}
        return state
    except (OSError, ValueError, KeyError):
        return {"state": "loading", "at": 0}


def leave(note, what):
    """A sign for OpenDex: taken or stop."""
    try:
        with open(f"{note}.{what}", "w"):
            pass
    except OSError:
        pass


def draw_lines(points, color):
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    shader.bind()
    shader.uniform_float("color", color)
    batch_for_shader(shader, "LINES", {"pos": points}).draw(shader)


class Coming:
    """Something that has its place already and is still being downloaded. Work goes on meanwhile."""
    all = []

    def __init__(self, note, data, point, obj, slot, turn):
        self.note, self.title, self.type = note, data["name"], data["type"]
        self.point, self.slot, self.turn = Vector(point or (0, 0, 0)), slot, turn
        self.obj = obj.name if obj else ""
        self.box = box_of(data) if self.type in ("model", "project") else None
        self.at = 0
        self.lines = (bpy.types.SpaceView3D.draw_handler_add(self.draw_box, (), "WINDOW", "POST_VIEW"),
                      bpy.types.SpaceView3D.draw_handler_add(self.draw_text, (), "WINDOW", "POST_PIXEL"))
        Coming.all.append(self)
        if not bpy.app.timers.is_registered(look_after):
            bpy.app.timers.register(look_after, first_interval=0.1)

    def forget(self):
        for h in self.lines:
            bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
        Coming.all.remove(self)

    def draw_box(self):
        if self.box:
            by = placed_at(self.point, self.turn)
            draw_lines([by @ p for p in corner_lines(*self.box)], (0.85, 0.9, 0.25, 1.0))

    def draw_text(self):
        region, view = bpy.context.region, bpy.context.region_data
        at = None
        if view and self.type != "hdri":
            at = view3d_utils.location_3d_to_region_2d(region, view, self.point)
        if at is None:
            at = Vector((region.width / 2, 40 + 20 * Coming.all.index(self)))
        size = bpy.context.preferences.system.ui_scale
        text = f"{self.title}  {int(100 * self.at)}%"
        blf.size(0, 13 * size)
        blf.color(0, 1, 1, 1, 1)
        blf.enable(0, blf.SHADOW)
        blf.shadow(0, 3, 0, 0, 0, 1)
        blf.position(0, at.x - blf.dimensions(0, text)[0] / 2, at.y - 24 * size, 0)
        blf.draw(0, text)
        blf.disable(0, blf.SHADOW)


def box_of(data):
    """A box as big as the website says, standing on (0, 0, 0). Without that, one metre."""
    x, y, z = data.get("size") or (1, 1, 1)
    return Vector((-x / 2, -y / 2, 0)), Vector((x / 2, y / 2, z))


def views():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                yield window, area, next(r for r in area.regions if r.type == "WINDOW")


def say(text):
    window = next(iter(bpy.context.window_manager.windows), None)
    if window:
        with bpy.context.temp_override(window=window):
            bpy.context.window_manager.popup_menu(lambda m, c: m.layout.label(text=text), title="OpenDex", icon="ERROR")


def look_after():
    """Adds what has arrived, once nothing else is going on in Blender."""
    for c in list(Coming.all):
        state = state_of(c.note)
        kind = state["state"]
        if kind == "loading":
            c.at = state.get("at", 0)
            continue
        c.at = 1
        if kind == "ready":
            place = next(views(), None)
            busy = any(len(w.modal_operators) for w in bpy.context.window_manager.windows)
            if place is None or busy or bpy.context.mode != "OBJECT":
                continue                        # never into the middle of something
            c.forget()
            window, area, region = place
            try:
                with bpy.context.temp_override(window=window, area=area, region=region):
                    bpy.ops.opendex.drop("EXEC_DEFAULT", True, filepath=c.note, placed=True, at=c.point,
                                         onto=c.obj, slot=c.slot, turn=c.turn)
            except RuntimeError as e:
                say(str(e).strip())
        else:
            c.forget()
            if kind == "failed":
                say(f"{c.title} couldn't be added. {state.get('why', '')}")
    for _, area, _ in views():
        area.tag_redraw()
    return 0.4 if Coming.all else None


@persistent
def another_file(*a):
    """What was on its way belongs to the scene that's closed now."""
    for c in list(Coming.all):
        c.forget()


UP = Vector((0, 0, 1))
EDGES = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7))
# What still goes to the 3D view while an operator waits for a click: turning, moving and zooming it
VIEW = {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "WHEELINMOUSE", "WHEELOUTMOUSE", "TRACKPADPAN",
        "TRACKPADZOOM", "MOUSEROTATE", "MOUSESMARTZOOM", "HOME"}


def corner_lines(low, high):
    """The corners of a box, each as three short lines."""
    out = []
    for i in range(8):
        at = Vector((high if i >> k & 1 else low)[k] for k in range(3))
        for k in range(3):
            end = at.copy()
            end[k] += (high[k] - low[k]) * (-0.2 if i >> k & 1 else 0.2)
            out += [at, end]
    return out


def grid_lines(at, wide, deep, n=8):
    """A small grid on the floor that fades towards its edge: (points, colours)."""
    points, colors = [], []
    for i in range(1, n):
        for k in range(n):
            for turn in (False, True):
                for j in (k, k + 1):
                    x, y = 2 * i / n - 1, 2 * j / n - 1
                    if turn:
                        x, y = y, x
                    points.append(at + Vector((x * wide, y * deep, 0)))
                    colors.append((1, 1, 1, max(0.0, 0.8 * (1 - (x * x + y * y) ** 0.5))))
    return points, colors


class OPENDEX_OT_drop(bpy.types.Operator):
    bl_idname = "opendex.drop"
    bl_label = "Add from OpenDex"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})
    # Only for what had its place before it was downloaded
    placed: bpy.props.BoolProperty(options={"SKIP_SAVE", "HIDDEN"})
    at: bpy.props.FloatVectorProperty(options={"SKIP_SAVE", "HIDDEN"})
    onto: bpy.props.StringProperty(options={"SKIP_SAVE", "HIDDEN"})
    slot: bpy.props.IntProperty(options={"SKIP_SAVE", "HIDDEN"})
    turn: bpy.props.FloatProperty(options={"SKIP_SAVE", "HIDDEN"})

    def read(self):
        with open(self.filepath, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("waiting"):
            if not os.path.exists(self.filepath + ".taken"):
                leave(self.filepath, "taken")
            state = state_of(self.filepath)
            if state["state"] == "ready":
                return state["drop"]
            if state["state"] != "loading":
                raise ValueError(state.get("why") or "it was stopped in OpenDex")
        return data

    def invoke(self, context, event):
        tell_opendex(self.filepath)
        newer = version_here()
        tried = bpy.app.driver_namespace.get("opendex_tried")
        if not Coming.all and newer not in ("", VERSION, tried):
            bpy.app.driver_namespace["opendex_tried"] = newer       # once, should it not work
            load_newer(context, self.filepath)
            return {"CANCELLED"}
        self.target, self.pulse = (None, 0, None, UP), None
        if context.region_data and context.area.type == "VIEW_3D":
            self.target = under_mouse(context, (event.mouse_region_x, event.mouse_region_y))
            try:
                data = self.read()
                self.waiting = bool(data.get("waiting"))
                if data["type"] == "material" and not can_have(self.target[0]):
                    return self.ask(context, "Click the object that gets this texture.  Right-click cancels.",
                                    "EYEDROPPER")
                if data["type"] in ("model", "project"):
                    return self.place(context, data)
            except (OSError, ValueError, KeyError, RuntimeError) as e:
                self.report({"ERROR"}, f"That can't be added: {e}")
                return {"CANCELLED"}
        return self.execute(context)

    # A model: it's loaded, but until the click only a box shows where it will stand
    def place(self, context, data):
        self.title = data["name"]
        if self.waiting:
            self.box = box_of(data)
            self.spot = snap(context, self.box, *self.target[2:])
            return self.ask(context, "Click where it should stand.  Right-click cancels.", "")
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        self.before = everything()
        context.window.cursor_set("WAIT")
        try:
            self.new = load_model(context, data)
        except Exception:
            undo_load(self.before)
            raise
        finally:
            context.window.cursor_set("DEFAULT")
        self.box = bounds(context, self.new)
        if self.box is None:
            move(context, self.new, Matrix.Translation(self.target[2]), self.title)
            return {"FINISHED"}
        self.active = context.view_layer.objects.active
        self.shown = [o for o in self.new if o.name in context.view_layer.objects and not o.hide_get()]
        self.selected = [o for o in self.shown if o.select_get()]
        for o in self.shown:
            o.hide_set(True)
        self.spot = snap(context, self.box, *self.target[2:])
        return self.ask(context, "Click where it should stand.  Right-click cancels.", "")

    # A texture that wasn't dropped on an object: the next click says which one
    def ask(self, context, text, cursor):
        self.over = None
        self.area, self.region = context.area, context.region
        self.lines = bpy.types.SpaceView3D.draw_handler_add(self.outline, (), "WINDOW", "POST_VIEW")
        self.cursor = cursor
        if cursor:
            context.window.cursor_modal_set(cursor)
        self.text = text
        if self.waiting:
            self.pulse = context.window_manager.event_timer_add(0.5, window=context.window)
        self.area.header_text_set(text)
        self.area.tag_redraw()
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def outline(self):
        try:
            if bpy.context.region != self.region:
                return
            if self.placing:
                by = placed_at(*self.spot)
                low, high = (c - foot(self.box) for c in self.box)
                draw_lines([by @ p for p in corner_lines(low, high)], (0.85, 0.9, 0.25, 1.0))
                points, colors = grid_lines(Vector(), (high.x - low.x) * 0.4, (high.y - low.y) * 0.4)
                points = [by @ p for p in points]
                shader = gpu.shader.from_builtin("SMOOTH_COLOR")
                gpu.state.blend_set("ALPHA")
                batch_for_shader(shader, "LINES", {"pos": points, "color": colors}).draw(shader)
                gpu.state.blend_set("NONE")
            elif self.over is not None:
                c = [self.over.matrix_world @ Vector(v) for v in self.over.bound_box]
                draw_lines([c[i] for pair in EDGES for i in pair], (1.0, 0.45, 0.1, 1.0))
        except ReferenceError:
            pass

    @property
    def placing(self):
        return getattr(self, "box", None) is not None

    def stop(self, context):
        bpy.types.SpaceView3D.draw_handler_remove(self.lines, "WINDOW")
        if self.cursor:
            context.window.cursor_modal_restore()
        if self.pulse:
            context.window_manager.event_timer_remove(self.pulse)
        self.area.header_text_set(None)
        self.area.tag_redraw()

    def cancel(self, context):
        self.stop(context)

    def modal(self, context, event):
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            self.stop(context)
            if self.waiting:
                leave(self.filepath, "stop")
            elif self.placing:
                undo_load(self.before)
            return {"CANCELLED"}
        if event.type == "TIMER" and self.waiting:
            state = state_of(self.filepath)
            if state["state"] in ("failed", "stopped"):
                self.stop(context)
                if state["state"] == "failed":
                    self.report({"ERROR"}, f"That can't be added: {state.get('why', '')}")
                return {"CANCELLED"}
            self.area.header_text_set(self.text + (
                f"  Downloading: {int(100 * state.get('at', 0))}%" if state["state"] == "loading" else ""))
        click = event.type == "LEFTMOUSE" and event.value == "PRESS"
        if event.type == "MOUSEMOVE" or click:
            x, y = event.mouse_x - self.region.x, event.mouse_y - self.region.y
            if not (0 <= x < self.region.width and 0 <= y < self.region.height):
                return {"RUNNING_MODAL"}
            with context.temp_override(area=self.area, region=self.region):
                found = under_mouse(bpy.context, (x, y))
            self.over = found[0] if can_have(found[0]) else None
            if self.placing or self.over is not None:
                self.target = found
            if self.placing:
                self.spot = snap(context, self.box, *found[2:])
            self.area.tag_redraw()
            if click and self.placing:
                self.stop(context)
                if self.waiting:
                    return self.execute(context)
                return self.stand(context)
            if click and self.over is not None:
                self.stop(context)
                with context.temp_override(area=self.area, region=self.region):
                    return self.execute(bpy.context)
            return {"RUNNING_MODAL"}
        # Everything else waits: an undo in the middle of this would take the model away
        if event.type in VIEW or event.type.startswith(("NUMPAD_", "NDOF_", "TIMER")):
            self.area.tag_redraw()
            return {"PASS_THROUGH"}
        return {"RUNNING_MODAL"}

    def stand(self, context):
        for o in self.shown:
            o.hide_set(False)
        move(context, self.new, placed_at(*self.spot) @ Matrix.Translation(-foot(self.box)), self.title)
        for o in context.selected_objects:
            o.select_set(False)
        for o in self.selected:
            o.select_set(True)
        context.view_layer.objects.active = self.active
        self.report({"INFO"}, f"Added {self.title}")
        return {"FINISHED"}

    def execute(self, context):
        obj, slot, point, _ = getattr(self, "target", (None, 0, None, UP))
        turn = 0.0
        if self.placed:
            obj, slot, point, turn = bpy.data.objects.get(self.onto), self.slot, Vector(self.at), self.turn
        elif self.placing:
            point, turn = self.spot
        try:
            data = self.read()
            if data.get("waiting"):
                Coming(self.filepath, data, point, obj, slot, turn)
                return {"CANCELLED"}            # nothing to undo yet
            if context.mode != "OBJECT" and data["type"] in ("model", "project"):
                bpy.ops.object.mode_set(mode="OBJECT")
            if data["type"] == "image" and not can_have(obj):
                if context.mode != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
                bpy.ops.object.empty_image_add(filepath=data["main"], location=point or (0, 0, 0),
                                               align="VIEW")
            elif data["type"] in ("material", "image"):
                if not can_have(obj):
                    self.report({"ERROR" if self.placed else "WARNING"}, "Drop the texture on an object")
                    return {"CANCELLED"}
                apply_material(data, obj, slot)
                show_materials(context)
            elif data["type"] == "hdri":
                add_hdri(context, data)
            else:
                new = load_model(context, data)
                move(context, new, placed_at(point or Vector(), turn)
                     @ Matrix.Translation(-foot(bounds(context, new))), data["name"])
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


FIRST = os.path.join(HERE, "first.opendex")


def add_first():
    """The first drag installs this add-on. This goes on with what was dragged."""
    try:
        with open(FIRST, encoding="utf-8") as f:
            data = json.load(f)
        os.remove(FIRST)
        note = data["note"]
        fresh = time.time() - data["time"] < 1800 and os.path.exists(note)
    except (OSError, ValueError, KeyError):
        return None
    if not fresh:
        return None
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type != "VIEW_3D":
                continue
            region = next(r for r in area.regions if r.type == "WINDOW")
            with bpy.context.temp_override(window=window, area=area, region=region):
                # A texture asks which object it's for, a model where it should stand
                bpy.ops.opendex.drop("INVOKE_DEFAULT" if data["ask"] else "EXEC_DEFAULT", filepath=note)
            return None
    return None


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.app.handlers.load_pre.append(another_file)
    if os.path.exists(FIRST) and not bpy.app.background:
        bpy.app.timers.register(add_first, first_interval=0.3)


def unregister():
    another_file()
    bpy.app.handlers.load_pre.remove(another_file)
    if bpy.app.timers.is_registered(look_after):
        bpy.app.timers.unregister(look_after)
    if bpy.app.timers.is_registered(add_first):
        bpy.app.timers.unregister(add_first)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
