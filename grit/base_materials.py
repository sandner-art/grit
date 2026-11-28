# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.3 PBR base materials (procedural, object-space, no UVs needed).

Each builder writes into the Principled BSDF of a material and routes its height through the 'Grit Bump' node
(materials.add_height), so every Grit wear / weathering layer and decal can be stacked on top and the
Grit bake picks it up. Each base also sets the material's wear role (Paint / Metal / Rubber / Other) for
'Apply to All Materials'.
"""
import os

import bpy

from .nodeutils import Builder, sock, find_principled, ensure_material

BASE_DIR = os.path.join(os.path.dirname(__file__), "textures", "base")
ORNAMENT = os.path.join(os.path.dirname(__file__), "textures", "ornament_runes_01.png")


def _in(bsdf, *names):
    for n in names:
        s = sock(bsdf.inputs, n)
        if s is not None:
            return s
    return None


def _set(b, bsdf, name, value):
    s = _in(bsdf, name)
    if s is not None:
        b.set(s, value)
    return s


def _obj(b):
    return sock(b.node("ShaderNodeTexCoord").outputs, "Object")


def _noise(b, scale, detail=6.0, rough=0.55, vec=None):
    n = b.node("ShaderNodeTexNoise", inputs={"Scale": scale, "Detail": detail, "Roughness": rough})
    b.link(vec if vec is not None else _obj(b), n.inputs["Vector"])
    return sock(n.outputs, "Fac")


def _height(nt, bsdf, h, distance):
    from .materials import add_height
    bump = add_height(nt, bsdf, h)
    sock(bump.inputs, "Distance").default_value = distance
    return bump


def _box_tex(b, path, noncolor, scale, blend=0.15):
    img = bpy.data.images.load(path, check_existing=True)
    if noncolor:
        img.colorspace_settings.name = "Non-Color"
    from . import library
    library.keep_portable(img)
    t = b.node("ShaderNodeTexImage", image=img, projection="BOX", projection_blend=blend)
    mp = b.node("ShaderNodeMapping", inputs={"Scale": (scale, scale, scale)})
    b.link(_obj(b), mp.inputs["Vector"])
    b.link(mp.outputs[0], t.inputs["Vector"])
    return t.outputs["Color"]


# ------------------------------------------------------------------------------------------------ builders
def layered_paint(nt, b, bs, s):
    """Top coat / primer / bare metal by thresholds of one object-space wear field."""
    w = _noise(b, 7.0 * s, 8.0, 0.6)
    primer = b.map_range(w, 0.58, 0.6)
    metal = b.map_range(w, 0.66, 0.68)
    col = b.mix(primer, (0.10, 0.22, 0.12, 1.0), (0.55, 0.45, 0.30, 1.0))
    col = b.mix(metal, col, (0.62, 0.62, 0.64, 1.0))
    b.link(col, bs.inputs["Base Color"])
    b.link(metal, bs.inputs["Metallic"])
    b.link(b.lerp(metal, b.lerp(primer, 0.45, 0.7), 0.3), bs.inputs["Roughness"])
    _height(nt, bs, b.sub(1.0, b.add(b.mul(primer, 0.5), b.mul(metal, 0.5))), 0.004)
    return "PAINT"


def anodized_titanium(nt, b, bs, s):
    """Thin-film interference (Blender 4.2+ Principled Thin Film): heat tint from a height gradient + noise."""
    z = b.sep_xyz(_obj(b))[2]
    th = b.add(b.mul(b.add(z, 1.0), 260.0), b.mul(_noise(b, 3.0 * s, 4.0), 180.0))
    b.set(bs.inputs["Base Color"], (0.55, 0.53, 0.5, 1.0))
    b.set(bs.inputs["Metallic"], 1.0)
    b.link(b.map_range(_noise(b, 40.0 * s, 3.0), 0.3, 0.7, 0.18, 0.28), bs.inputs["Roughness"])
    tf = _in(bs, "Thin Film Thickness")
    if tf is not None:
        b.link(th, tf)
        _set(b, bs, "Thin Film IOR", 2.2)
    else:   # older Principled: fake the tint ramp in the colour
        r = b.node("ShaderNodeValToRGB")
        b.link(b.mul(th, 0.0015), r.inputs["Fac"])
        el = r.color_ramp.elements
        el[0].color = (0.6, 0.45, 0.2, 1.0)
        el[1].color = (0.25, 0.35, 0.8, 1.0)
        b.link(r.outputs["Color"], bs.inputs["Base Color"])
    _height(nt, bs, b.mul(_noise(b, 80.0 * s, 2.0), 0.2), 0.001)
    return "METAL"


def carbon_fibre(nt, b, bs, s):
    """2x2 twill (bundled tile, box projected) under a glossy clear coat."""
    c = _box_tex(b, os.path.join(BASE_DIR, "grit_carbon_color.png"), False, 0.6 * s)
    h = _box_tex(b, os.path.join(BASE_DIR, "grit_carbon_height.png"), True, 0.6 * s)
    b.link(c, bs.inputs["Base Color"])
    b.link(b.map_range(b.to_bw(h), 0.0, 1.0, 0.45, 0.25), bs.inputs["Roughness"])
    _set(b, bs, "Coat Weight", 1.0)
    _set(b, bs, "Coat Roughness", 0.03)
    _height(nt, bs, b.mul(b.to_bw(h), 0.5), 0.003)
    return "OTHER"


def brushed_metal(nt, b, bs, s):
    """Anisotropic steel: streaks = noise stretched along X, radial tangent around Z."""
    mp = b.node("ShaderNodeMapping", inputs={"Scale": (0.5, 60.0, 60.0)})
    b.link(_obj(b), mp.inputs["Vector"])
    st = _noise(b, 6.0 * s, 10.0, 0.6, mp.outputs[0])
    b.set(bs.inputs["Base Color"], (0.7, 0.7, 0.72, 1.0))
    b.set(bs.inputs["Metallic"], 1.0)
    b.link(b.map_range(st, 0.3, 0.7, 0.18, 0.32), bs.inputs["Roughness"])
    _set(b, bs, "Anisotropic", 0.85)
    tg = b.node("ShaderNodeTangent", direction_type="RADIAL", axis="Z")
    t = _in(bs, "Tangent")
    if t is not None:
        b.link(tg.outputs[0], t)
    _height(nt, bs, b.mul(st, 0.15), 0.0008)
    return "METAL"


def worn_rubber(nt, b, bs, s):
    """Dark rough rubber, lighter scuffs on exposed areas, dust in cavities."""
    ao_in = b.node("ShaderNodeAmbientOcclusion", inputs={"Distance": 0.08}, inside=True, only_local=True)
    exposed = b.sub(1.0, sock(ao_in.outputs, "AO"))
    scuff = b.map_range(b.add(b.mul(exposed, 1.6), b.mul(_noise(b, 14.0 * s, 6.0), 0.6)), 0.42, 0.7)
    ao = b.node("ShaderNodeAmbientOcclusion", inputs={"Distance": 0.3}, only_local=True)
    dust = b.map_range(b.add(b.sub(1.0, sock(ao.outputs, "AO")), b.mul(_noise(b, 5.0 * s), 0.3)), 0.25, 0.6)
    base = b.mix(_noise(b, 2.5 * s, 3.0), (0.014, 0.014, 0.016, 1.0), (0.03, 0.029, 0.03, 1.0))
    col = b.mix(scuff, base, (0.11, 0.105, 0.1, 1.0))
    col = b.mix(dust, col, (0.32, 0.29, 0.25, 1.0))
    b.link(col, bs.inputs["Base Color"])
    b.set(bs.inputs["Metallic"], 0.0)
    b.link(b.lerp(scuff, 0.82, 0.6), bs.inputs["Roughness"])
    _height(nt, bs, b.mul(_noise(b, 60.0 * s, 4.0), 0.5), 0.003)
    return "RUBBER"


def ceramic_tiles(nt, b, bs, s):
    """Glazed tiles on a 3D grid (works on every face), crackle, grout, per-tile tint, clear glaze coat."""
    co = b.vmath("SCALE", _obj(b), None, scale=3.0 * s)
    fr = b.vmath("SUBTRACT", b.vmath("FRACTION", co), (0.5, 0.5, 0.5))
    x, y, zz = b.sep_xyz(b.vmath("ABSOLUTE", fr))
    nx, ny, nz = b.sep_xyz(b.vmath("ABSOLUTE", sock(b.node("ShaderNodeTexCoord").outputs, "Normal")))
    m = b.math("MAXIMUM", b.math("MAXIMUM", b.mul(x, b.sub(1.0, nx)), b.mul(y, b.sub(1.0, ny))), b.mul(zz, b.sub(1.0, nz)))
    mortar = b.map_range(m, 0.44, 0.47)
    vor = b.node("ShaderNodeTexVoronoi", feature="DISTANCE_TO_EDGE", inputs={"Scale": 22.0 * s})
    b.link(_obj(b), vor.inputs["Vector"])
    crack = b.map_range(sock(vor.outputs, "Distance"), 0.0, 0.015, 1.0, 0.0)
    tint = b.node("ShaderNodeTexWhiteNoise")
    b.link(b.vmath("FLOOR", co), tint.inputs["Vector"])
    tilecol = b.mix(b.mul(sock(tint.outputs, "Value"), 0.5), (0.06, 0.30, 0.36, 1.0), (0.10, 0.40, 0.44, 1.0))
    col = b.mix(b.mul(crack, 0.35), tilecol, (0.02, 0.05, 0.06, 1.0))
    col = b.mix(mortar, col, (0.55, 0.52, 0.46, 1.0))
    b.link(col, bs.inputs["Base Color"])
    b.set(bs.inputs["Metallic"], 0.0)
    b.link(b.lerp(mortar, 0.08, 0.9), bs.inputs["Roughness"])
    cw = _in(bs, "Coat Weight")
    if cw is not None:
        b.link(b.sub(1.0, mortar), cw)
    _set(b, bs, "Coat Roughness", 0.02)
    _height(nt, bs, b.sub(1.0, mortar), 0.012)
    return "OTHER"


def gold_leaf(nt, b, bs, s):
    """Gold leaf with fine cracks and flaked patches revealing the red bole underneath."""
    v2 = b.node("ShaderNodeTexVoronoi", feature="DISTANCE_TO_EDGE", inputs={"Scale": 5.0 * s})
    b.link(_obj(b), v2.inputs["Vector"])
    crack = b.map_range(b.add(sock(v2.outputs, "Distance"), b.mul(_noise(b, 25.0 * s, 6.0), 0.04)), 0.045, 0.025)
    flake = b.map_range(_noise(b, 3.5 * s, 8.0, 0.65), 0.62, 0.66)
    gap = b.math("MAXIMUM", crack, flake)
    b.link(b.mix(gap, (1.0, 0.76, 0.33, 1.0), (0.42, 0.08, 0.05, 1.0)), bs.inputs["Base Color"])
    b.link(b.sub(1.0, gap), bs.inputs["Metallic"])
    b.link(b.lerp(gap, b.map_range(_noise(b, 12.0 * s), 0.0, 1.0, 0.12, 0.3), 0.75), bs.inputs["Roughness"])
    _height(nt, bs, b.sub(1.0, gap), 0.002)
    return "METAL"


def rune_inlay(nt, b, bs, s):
    """Dark stone/metal with engraved runes (bundled ornament map, box projected) that glow."""
    t = _box_tex(b, ORNAMENT, True, 0.7 * s, 0.2)
    rune = b.map_range(b.to_bw(t), 0.35, 0.65)
    b.link(b.mix(_noise(b, 4.0 * s), (0.05, 0.05, 0.06, 1.0), (0.11, 0.1, 0.1, 1.0)), bs.inputs["Base Color"])
    b.set(bs.inputs["Metallic"], 0.0)
    b.link(b.lerp(rune, 0.6, 0.35), bs.inputs["Roughness"])
    ec = _in(bs, "Emission Color", "Emission")
    if ec is not None:
        b.link(b.mix(rune, (0.0, 0.0, 0.0, 1.0), (0.1, 0.7, 1.0, 1.0)), ec)
    es = _in(bs, "Emission Strength")
    if es is not None:
        b.link(b.mul(rune, 6.0), es)
    _height(nt, bs, b.sub(1.0, rune), 0.02)
    return "OTHER"


BASES = {
    "LAYERED_PAINT": ("Layered Paint (top / primer / metal)", layered_paint),
    "ANODIZED_TITANIUM": ("Anodized / Heat-Tinted Titanium", anodized_titanium),
    "CARBON_FIBRE": ("Carbon Fibre (twill + coat)", carbon_fibre),
    "BRUSHED_METAL": ("Brushed Metal (anisotropic)", brushed_metal),
    "WORN_RUBBER": ("Worn Rubber", worn_rubber),
    "CERAMIC_TILES": ("Glazed Ceramic Tiles", ceramic_tiles),
    "GOLD_LEAF": ("Gold Leaf", gold_leaf),
    "RUNE_INLAY": ("Emissive Rune Inlay", rune_inlay),
}


BASE_ITEMS = [(k, v[0], v[1].__doc__.strip().splitlines()[0], i) for i, (k, v) in enumerate(BASES.items())]


def base_items(self=None, context=None):
    return BASE_ITEMS


def build_base_material(key, name=None, scale=1.0):
    """New material with the base `key` (see BASES). Returns the material."""
    label, fn = BASES[key]
    mat = bpy.data.materials.new(name or "Grit " + label)
    try:
        mat.use_nodes = True
    except Exception:
        pass
    bsdf, _out = find_principled(mat)
    b = Builder(mat.node_tree)
    role = fn(mat.node_tree, b, bsdf, scale)
    mat["grit_base"] = key
    if hasattr(mat, "grit_wear_role"):
        mat.grit_wear_role = role
    else:
        mat["grit_base_role"] = role
    return mat


def apply_base_material(obj, key, scale=1.0, slot="ACTIVE", wear_preset=None, material_border=True):
    """Assign base `key` to obj (ACTIVE slot, or ALL slots), optionally stacking a hard-surface preset's wear
    (materials.apply_to_all_materials) on top. Returns the material."""
    from . import materials
    mat = build_base_material(key, scale=scale)
    if not obj.material_slots:
        obj.data.materials.append(mat)
    elif slot == "ALL":
        for s in obj.material_slots:
            s.material = mat
    else:
        obj.material_slots[obj.active_material_index].material = mat
    if wear_preset and wear_preset != "NONE":
        materials.apply_to_all_materials(obj, wear_preset, material_border=material_border,
                                         only_material=mat)
    return mat
