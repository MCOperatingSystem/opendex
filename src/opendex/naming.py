# SPDX-License-Identifier: GPL-3.0-or-later
"""Works out which files belong together, from file names only.

Every texture site names its files differently (wood_nor_gl_2k.png, Wood_1K-JPG_NormalGL.jpg,
Normal_Wood.tif, T_Wood_N.tga ...). split_name() takes a name apart into what it's of, which
map it is and how big it is; group_folder() turns a folder's files into assets."""
import re

# map kind -> the ways people write it (joined, lower case)
_WORDS = {
    "color": "color colour col basecolor basecolour albedo alb diffuse diff dif diffusecolor "
             "basemap albedotransparency basecoloropacity colormap diffusemap albedomap bc clr "
             "albedom basecolormap col1 col2 col3 col4 coll1 coll2 coll3",
    "normal": "normal nor norm nrm nrml nml normalgl norgl normalopengl normalogl normalmap "
              "nmap normals tangentnormal nrmgl normgl openglnormal localnormal",
    "normal_dx": "normaldx nordx normaldirectx normaldirect nrmdx normdx directxnormal",
    "roughness": "roughness rough rgh roughnessmap roughmap rghness rougness",
    "gloss": "gloss glossiness glossy glossmap smoothness smooth glossinessmap",
    "metallic": "metallic metalness metal met mtl metallicmap metalnessmap mtlness",
    "specular": "specular spec reflection refl reflect specularmap reflectionmap specularlevel spc "
                "specior speciorlevel specularior speculariorlevel",
    "anisotropy": "anisotropy anisotropystrength anisotropylevel anisotropic anisotropicstrength aniso",
    "aniso_rotation": "anisotropyrotation anisotropyangle anisotropicrotation anisotropydirection "
                      "anisorotation anisoangle",
    "ao": "ao ambientocclusion occlusion occ ambient aomap mixedao aointernal",
    "height": "height displacement disp displace dis depth heightmap displacementmap hgt dsp",
    "bump": "bump bumpmap bmp",
    "opacity": "opacity alpha transparency mask cutout opac opacitymap alphamap alphamasked",
    "emission": "emission emissive emit emis glow selfillumination emissionmap emissivemap "
                "emissivecolor emissioncolor",
    "translucency": "translucency translucent transmission sss subsurface scattering "
                    "subsurfacecolor scatteringcolor thickness trans",
    "sheen": "sheen fuzz sheencolor fuzzmap",
    "cavity": "cavity curvature cav",
    # several grey maps in one picture's red, green and blue
    "arm": "arm orm aorm occlusionroughnessmetallic aoroughnessmetallic aoroughmetal "
           "aoroughnessmetalness occlusionroughnessmetalness aormt",
    "rma": "rma roughnessmetallicao roughnessmetalnessao mrao",
    "metalrough": "metallicroughness metalroughness metalrough metalroughnessmap metalnessroughness",
    "ao_rough": "aoroughness aorough occlusionroughness",
    "rough_ao": "roughao roughnessao",
    "maskmap": "maskmap mads",
    "metalsmooth": "metallicsmoothness metalsmoothness metallicsmooth",
}
MAPS = {w: k for k, words in _WORDS.items() for w in words.split()}
# one letter names (T_Rock_D) only count at the very end of a name
LETTERS = {"d": "color", "b": "color", "c": "color", "n": "normal", "r": "roughness", "g": "gloss",
           "m": "metallic", "s": "specular", "h": "height", "o": "ao", "e": "emission"}
LABELS = {
    "color": "Color", "normal": "Normal", "normal_dx": "Normal (DirectX)",
    "roughness": "Roughness", "gloss": "Gloss", "metallic": "Metalness", "specular": "Specular",
    "ao": "Ambient occlusion", "height": "Height", "bump": "Bump", "opacity": "Opacity",
    "emission": "Emission", "translucency": "Translucency", "sheen": "Sheen", "cavity": "Cavity",
    "arm": "AO + Roughness + Metal", "rma": "Roughness + Metal + AO",
    "metalrough": "Metal + Roughness", "ao_rough": "AO + Roughness", "rough_ao": "Roughness + AO",
    "anisotropy": "Anisotropy strength", "aniso_rotation": "Anisotropy rotation",
    "maskmap": "Mask map",
    "metalsmooth": "Metal + Smoothness", "preview": "Preview", "model": "Model", "": "File",
}
# without one of these it isn't a material
_CORE = {"color", "normal", "normal_dx", "roughness", "gloss", "arm", "rma", "metalrough", "height"}

IMAGES = {"jpg", "jpeg", "png", "tif", "tiff", "tga", "bmp", "webp", "exr", "psd", "gif", "dds",
          "avif", "jxl"}
# folders that hold the textures of the models beside them
TEX_DIRS = ("textures", "texture", "tex", "maps", "materials", "images")
MODELS = {"fbx", "obj", "gltf", "glb", "stl", "ply", "dae", "usd", "usda", "usdc", "usdz", "abc",
          "3ds"}
PROJECTS = {"blend", "max", "c4d", "ma", "mb", "skp", "ztl", "zpr", "spp", "sbsar", "sbs", "hip",
            "hiplc", "hipnc", "lwo", "3dm"}
SIDECARS = {"mtl", "bin"}
KNOWN = IMAGES | MODELS | PROJECTS | SIDECARS | {"hdr"}

_PREVIEW = {"preview", "thumb", "thumbnail", "thumbs", "render", "rendered", "sphere", "ball",
            "cube", "renderball", "previews"}
_FORMAT = {"jpg", "jpeg", "png", "tif", "tiff", "tga", "exr", "gl", "ogl", "opengl", "map", "maps",
           "tex", "texture", "srgb", "linear", "raw", "8bit", "16bit", "32bit", "8b", "16b", "udim",
           "noncolor", "hdr", "seamless", "tileable"}
_WORKFLOW = {"metalness", "specular", "metallic"}      # Poliigon: X_COL_2K_METALNESS.png
_RES = re.compile(r"^(\d{1,2})k$|^(256|512|1024|2048|4096|8192|16384)(?:px)?$|^(\d{3,5})x\d{3,5}$",
                  re.I)
_VARIANT = re.compile(r"^(?:var|variant|variation|v)\d{1,3}$", re.I)
_LOD = re.compile(r"^lod\d{1,2}$", re.I)
_UDIM = re.compile(r"^1[01]\d\d$")
_SEP = re.compile(r"[\s_\-.()\[\]+,&]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def stem_ext(name):
    stem, dot, ext = name.rpartition(".")
    return (stem, ext.lower()) if dot and stem else (name, "")


class Name:
    __slots__ = ("base", "key", "kind", "res", "variant", "lod", "preview", "udim")


def _find_map(tokens, junk):
    """(start, end, kind) of the map word in tokens, or None. The last one wins, because
    rough_metal_diff.jpg is a colour map."""
    last = max((i for i in range(len(tokens)) if not junk[i]), default=-1)
    i = last
    while i >= 0:
        for start in range(max(0, i - 3), i + 1):       # longest run of words ending at i first
            if start != i and any(junk[start:i]) and not all(
                    t.lower() in ("gl", "dx", "map") for t, j in zip(tokens[start:i], junk[start:i]) if j):
                continue
            word = "".join(tokens[start:i + 1]).lower()
            kind = MAPS.get(word)
            if kind is None and i == last and start == i and i > 0:
                kind = LETTERS.get(word)
            if kind:
                return start, i + 1, kind
        i -= 1
    return None


def split_name(stem):
    n = Name()
    n.kind, n.res, n.variant, n.lod, n.preview, n.udim = "", 0, "", -1, False, ""
    tokens = [t for t in _SEP.split(stem) if t]
    if tokens:                      # OakVeneerNormal -> Oak Veneer Normal, only when it helps
        parts = _CAMEL.split(tokens[-1])
        if len(parts) > 1 and tokens[-1].lower() not in MAPS and not _RES.match(tokens[-1]):
            for take in (3, 2, 1):
                if len(parts) > take or (len(parts) == take and len(tokens) > 1):
                    word = "".join(parts[-take:])
                    if len(word) > 2 and word.lower() in MAPS:
                        head = "".join(parts[:-take])
                        tokens[-1:] = [head, word] if head else [word]
                        break
    junk = []
    for i, t in enumerate(tokens):
        low = t.lower()
        res = _RES.match(t)
        bad = False
        if res and i:
            k, exact, wide = res.groups()
            n.res = int(k) * 1024 if k else int(exact or wide)
            bad = True
        elif i and _LOD.match(t):
            n.lod, bad = int(low[3:]), True
        elif i and _VARIANT.match(t):
            n.variant, bad = low, True
        elif i and _UDIM.match(t):
            n.udim, bad = low, True
        elif i and low in _PREVIEW:
            n.preview = bad = True
        elif i and low in _FORMAT:
            bad = True
        junk.append(bad)
    # X_COL_2K_METALNESS: the last word names the workflow, the map comes before it
    if len(tokens) > 2 and tokens[-1].lower() in _WORKFLOW:
        shorter = _find_map(tokens[:-1], junk[:-1])
        if shorter and shorter[0] > 0 and any(junk[shorter[1]:-1]):
            junk[-1] = True
    found = _find_map(tokens, junk)
    if found:
        start, end, n.kind = found
        after = [t.lower() for t in tokens[end:end + 1]]
        if n.kind == "normal" and after in (["dx"], ["directx"]):
            n.kind, junk[end] = "normal_dx", True
        for i in range(start, end):
            junk[i] = True
    kept = [t for t, j in zip(tokens, junk) if not j]
    n.base = "_".join(kept)
    n.key = n.base.lower()
    return n


def pretty(key, fallback):
    return key or fallback


def hdr_like(name):
    """Panoramas in .exr files mostly say so in their name."""
    words = {t.lower() for t in _SEP.split(name)}
    return bool(words & {"hdri", "hdr", "pano", "panorama", "sky", "env", "environment", "latlong",
                         "equirectangular", "puresky", "skydome"})


def group_folder(folder_name, names, is_pano=None):
    """Assets in one folder. names: its file names. is_pano(name) looks inside an .exr.
    Returns [{"name", "type", "ext", "files": [[file, kind, resolution], ...], "preview"}],
    the main file first in files."""
    images, models, sidecars, out = [], {}, [], []
    for name in sorted(names, key=str.lower):
        stem, ext = stem_ext(name)
        if ext not in KNOWN:
            continue
        if ext in SIDECARS:
            sidecars.append((name, stem.lower()))
        elif ext == "hdr":
            n = split_name(stem)
            out.append(["hdri", n, name, stem, ext])
        elif ext in IMAGES:
            images.append((name, stem, ext, split_name(stem)))
        elif ext in PROJECTS:
            out.append(["project", split_name(stem), name, stem, ext])
        else:
            n = split_name(stem)
            # chair_LOD0.fbx, chair_LOD1.fbx are one chair
            key = (n.key if n.lod >= 0 else stem.lower(), ext)
            models.setdefault(key, []).append((n.lod, name, stem, n))

    assets = []
    # the same panorama in several sizes is one HDRI
    panos = {}
    for kind, n, name, stem, ext in out:
        if kind == "project":
            assets.append({"name": stem, "type": "project", "ext": ext, "files": [[name, "", 0]],
                           "_key": n.key})
        else:
            panos.setdefault(n.key or stem.lower(), []).append((n, name, stem, ext))

    groups, single = {}, []
    for img in images:
        name, stem, ext, n = img
        if n.preview or not n.kind:
            single.append(img)
        else:
            groups.setdefault(n.key, []).append(img)

    leftovers = []
    for key, members in groups.items():
        kinds = {m[3].kind for m in members}
        if len(kinds) >= 2 and kinds & _CORE:
            shown = next((m[3].base for m in members if m[3].kind == "color"), members[0][3].base)
            assets.append({"name": pretty(shown, folder_name), "type": "material",
                           "ext": members[0][2], "_key": key,
                           "files": [[m[0], m[3].kind, m[3].res] for m in members]})
        else:
            leftovers += members
    materials = {a["_key"]: a for a in assets if a["type"] == "material"}
    # wall_col_01.jpg, wall_col_02.jpg: the colours wall comes in
    bare = {k for k, a in materials.items() if not any(f[1] == "color" for f in a["files"])}
    for img in leftovers[:]:
        key, _, number = img[3].key.rpartition("_")
        if img[3].kind == "color" and number.isdigit() and len(number) < 3 and key in bare:
            materials[key]["files"].append([img[0], "color", img[3].res])
            leftovers.remove(img)

    for (key, ext), members in models.items():
        members.sort(key=lambda m: m[0])
        lod, name, stem, n = members[0]
        stems = {m[2].lower() for m in members}
        files = [[m[1], "model", 0] for m in members]
        files += [[s, "", 0] for s, sstem in sidecars if sstem in stems]
        assets.append({"name": n.base if lod >= 0 else stem, "type": "model", "ext": ext,
                       "files": files, "_key": n.key})

    # pictures without a map word: a preview of something here, a colour map, or just a picture
    rest = []
    for img in single:
        name, stem, ext, n = img
        mat = materials.get(n.key) or materials.get(stem.lower())
        if mat and not n.preview and not any(f[1] == "color" for f in mat["files"]) \
                and not n.variant:
            mat["files"].append([name, "color", n.res])
            continue
        same = [a for a in assets if a["_key"] == n.key]
        if same and (n.preview or mat or any(a["type"] != "material" for a in same)):
            for a in same:
                a.setdefault("preview", name)
            continue
        if n.preview or stem.lower() in _PREVIEW:
            if len(assets) == 1:
                assets[0].setdefault("preview", name)
                continue
        rest.append(img)

    for name, stem, ext, n in rest + leftovers:
        if ext == "exr" and not n.kind and (hdr_like(stem) or (is_pano and is_pano(name))):
            panos.setdefault(n.key or stem.lower(), []).append((n, name, stem, ext))
        else:
            assets.append({"name": stem, "type": "image", "ext": ext,
                           "files": [[name, n.kind, n.res]], "_key": n.key})
    for members in panos.values():
        members.sort(key=lambda m: (-m[0].res, m[3] != "hdr"))
        stem = members[0][2]
        assets.append({"name": members[0][0].base or stem, "type": "hdri", "ext": members[0][3],
                       "files": [[m[1], "", m[0].res] for m in members], "_key": ""})
    for a in assets:
        del a["_key"]
        a.setdefault("preview", "")
    return assets


def pick_maps(files, limit=0):
    """{kind: file} for a material: the biggest of each map (up to limit, if any fits),
    the plain normal map before the DirectX one."""
    best = {}
    for name, kind, res in files:
        if not kind or kind in ("preview", "model"):
            continue
        fits = not limit or res <= limit
        rank = (fits, res if fits else -res, not split_name(stem_ext(name)[0]).variant,
                stem_ext(name)[1] not in ("exr", "tif", "tiff", "psd"))
        if kind not in best or rank > best[kind][0]:
            best[kind] = (rank, name)
    maps = {k: v[1] for k, v in best.items()}
    if "normal" in maps:
        maps.pop("normal_dx", None)
    return maps
