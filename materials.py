# SPDX-License-Identifier: GPL-3.0-or-later
"""Material layers (insert node groups into an existing Principled material) and one-click presets."""

import bpy
from . import shader_groups as sg
from . import geo_groups as gg
from . import library
from . import weathering as wx
from .nodeutils import ensure_material, sock, source_of, find_principled

NONCOLOR = "Non-Color"


def _group_node(nt, group, loc, label=None):
    n = nt.nodes.new("ShaderNodeGroup")
    n.node_tree = group
    n.location = loc
    n.label = label or group.name
    return n


def _set(nt, inp, value):
    if isinstance(value, bpy.types.NodeSocket):
        nt.links.new(value, inp)
    elif value is not None:
        if inp.type == "RGBA" and isinstance(value, (int, float)):
            value = (value, value, value, 1.0)
        if inp.type == "VALUE" and isinstance(value, tuple):
            value = sum(value[:3]) / 3.0
        inp.default_value = value


def box_image_node(nt, image, loc, scale=1.0, rotation=0.0, blend=0.25):
    """TexCoord(Object) -> Mapping -> Image Texture with Box projection (no UVs required)."""
    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.location = (loc[0] - 600, loc[1])
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.location = (loc[0] - 400, loc[1])
    mp.inputs["Scale"].default_value = (scale, scale, scale)
    mp.inputs["Rotation"].default_value = (0.0, 0.0, rotation)
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.location = loc
    tex.image = image
    tex.projection = "BOX"
    tex.projection_blend = blend
    tex.interpolation = "Cubic"
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], tex.inputs["Vector"])
    return tex, mp


def break_repetition(nt, tex, mapping, amount=1.0, patch_size=1.5):
    """Hide the tiling of a box-projected map: a second copy of it, turned, rescaled and shifted, replaces the
    first in large soft patches (a noise mask), so the same detail never lines up in a grid. Costs a second
    texture lookup. Returns the colour socket to use instead of tex.outputs['Color']."""
    x, y = tex.location
    mp2 = nt.nodes.new("ShaderNodeMapping")
    mp2.location = (mapping.location[0], y - 420)
    mp2.label = "Grit Repetition Breaker"
    sc = mapping.inputs["Scale"].default_value[0]
    rot = mapping.inputs["Rotation"].default_value
    mp2.inputs["Scale"].default_value = (sc * 0.731, sc * 0.731, sc * 0.731)
    mp2.inputs["Rotation"].default_value = (rot[0] + 0.35, rot[1] + 0.2, rot[2] + 2.117)
    mp2.inputs["Location"].default_value = (3.37, 1.71, 5.13)
    src = mapping.inputs["Vector"].links[0].from_socket
    nt.links.new(src, mp2.inputs["Vector"])
    tex2 = nt.nodes.new("ShaderNodeTexImage")
    tex2.location = (x, y - 420)
    tex2.image = tex.image
    tex2.projection, tex2.projection_blend, tex2.interpolation = tex.projection, tex.projection_blend, tex.interpolation
    nt.links.new(mp2.outputs["Vector"], tex2.inputs["Vector"])
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.location = (x, y - 760)
    noise.noise_dimensions = "3D"
    noise.inputs["Scale"].default_value = 1.0 / max(patch_size, 1e-3)
    noise.inputs["Detail"].default_value = 2.0
    nt.links.new(src, noise.inputs["Vector"])
    ramp = nt.nodes.new("ShaderNodeMapRange")
    ramp.location = (x + 180, y - 760)
    ramp.interpolation_type = "SMOOTHSTEP"
    ramp.inputs["From Min"].default_value, ramp.inputs["From Max"].default_value = 0.42, 0.58
    ramp.inputs["To Max"].default_value = amount
    nt.links.new(noise.outputs[0], ramp.inputs["Value"])
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.location = (x + 360, y - 420)
    mix.label = "Grit Repetition Mix"
    nt.links.new(ramp.outputs[0], mix.inputs[0])
    a, b_ = [i for i in mix.inputs if i.type == "RGBA"][:2]
    nt.links.new(tex.outputs["Color"], a)
    nt.links.new(tex2.outputs["Color"], b_)
    return [o for o in mix.outputs if o.type == "RGBA"][0]


def add_height(nt, bsdf, height_socket, distance=0.02, strength=0.7):
    """Add a height signal into the Bump node that feeds the Principled normal (create it if missing)."""
    ninp = bsdf.inputs["Normal"]
    bump = None
    if ninp.is_linked and ninp.links[0].from_node.bl_idname == "ShaderNodeBump":
        bump = ninp.links[0].from_node
    if bump is None:
        bump = nt.nodes.new("ShaderNodeBump")
        bump.location = (bsdf.location[0] - 250, bsdf.location[1] - 520)
        bump.label = "Grit Bump"
        bump.inputs["Strength"].default_value = strength
        sock(bump.inputs, "Distance").default_value = distance
        if ninp.is_linked:  # keep an existing normal map chained in
            nt.links.new(ninp.links[0].from_socket, bump.inputs["Normal"])
        nt.links.new(bump.outputs["Normal"], ninp)
    hin = bump.inputs["Height"]
    if hin.is_linked:
        add = nt.nodes.new("ShaderNodeMath")
        add.operation = "ADD"
        add.label = "Grit Height Sum"
        add.location = (bump.location[0] - 200, bump.location[1])
        nt.links.new(hin.links[0].from_socket, add.inputs[0])
        nt.links.new(height_socket, add.inputs[1])
        nt.links.new(add.outputs[0], hin)
    else:
        nt.links.new(height_socket, hin)
    return bump


def _edge_attr_nodes(nt, grp, loc):
    for attr, key in ((gg.EDGE_ATTR, "Edge Attribute"), (gg.CAVITY_ATTR, "Cavity Attribute")):
        a = nt.nodes.new("ShaderNodeAttribute")
        a.attribute_type = "GEOMETRY"
        a.attribute_name = attr
        a.location = loc
        loc = (loc[0], loc[1] - 160)
        nt.links.new(sock(a.outputs, "Fac"), sock(grp.inputs, key))


# ---------------------------------------------------------------------------------------------
# Layers
# ---------------------------------------------------------------------------------------------

def add_imperfection_layer(obj, map_path, scale=1.0, rotation=0.0, blend=0.25, strength=1.0, color_overlay=0.0,
                           dust=None, smudge=None, height=None, break_tiling=0.0):
    """break_tiling (0..1): how much of a second, differently placed copy of the map is mixed in to hide its
    repetition on large surfaces (see break_repetition)."""
    mat, bsdf, _out = ensure_material(obj)
    nt = mat.node_tree
    grp = _group_node(nt, sg.imperfection_mixer(), (bsdf.location[0] - 450, bsdf.location[1] + 200), "Imperfection Mixer")
    img = library.load_image(map_path, "sRGB" if color_overlay > 0 else NONCOLOR)
    tex, mapping = box_image_node(nt, img, (grp.location[0] - 520, grp.location[1]), scale, rotation, blend)
    color = break_repetition(nt, tex, mapping, break_tiling) if break_tiling > 0.0 else tex.outputs["Color"]
    nt.links.new(color, sock(grp.inputs, "Mask"))
    _set(nt, sock(grp.inputs, "Base Color"), source_of(bsdf.inputs["Base Color"]))
    _set(nt, sock(grp.inputs, "Roughness"), source_of(bsdf.inputs["Roughness"]))
    sock(grp.inputs, "Strength").default_value = strength
    sock(grp.inputs, "Color Overlay").default_value = color_overlay
    for key, val in (("Dust", dust), ("Smudge", smudge), ("Height Strength", height)):
        if val is not None:
            sock(grp.inputs, key).default_value = val
    nt.links.new(sock(grp.outputs, "Base Color"), bsdf.inputs["Base Color"])
    nt.links.new(sock(grp.outputs, "Roughness"), bsdf.inputs["Roughness"])
    add_height(nt, bsdf, sock(grp.outputs, "Height"))
    return grp


def add_edge_wear(obj, paint=None, metal=(0.72, 0.72, 0.74, 1.0), wear=0.5, use_attribute=False):
    mat, bsdf, _out = ensure_material(obj)
    nt = mat.node_tree
    grp = _group_node(nt, sg.edge_wear(), (bsdf.location[0] - 900, bsdf.location[1]), "Edge Wear & Grime")
    _set(nt, sock(grp.inputs, "Paint Color"), paint if paint is not None else source_of(bsdf.inputs["Base Color"]))
    _set(nt, sock(grp.inputs, "Paint Roughness"), source_of(bsdf.inputs["Roughness"]))
    sock(grp.inputs, "Metal Color").default_value = metal
    sock(grp.inputs, "Wear").default_value = wear
    sock(grp.inputs, "Attribute Weight").default_value = 1.0 if use_attribute else 0.0
    _edge_attr_nodes(nt, grp, (grp.location[0] - 250, grp.location[1] - 400))
    nt.links.new(sock(grp.outputs, "Base Color"), bsdf.inputs["Base Color"])
    nt.links.new(sock(grp.outputs, "Metallic"), bsdf.inputs["Metallic"])
    nt.links.new(sock(grp.outputs, "Roughness"), bsdf.inputs["Roughness"])
    hm = nt.nodes.new("ShaderNodeMath")
    hm.operation = "MULTIPLY"
    hm.inputs[1].default_value = 0.15
    hm.location = (grp.location[0] + 250, grp.location[1] - 450)
    nt.links.new(sock(grp.outputs, "Height"), hm.inputs[0])
    add_height(nt, bsdf, hm.outputs[0])
    return grp


def add_scifi_panels(obj, scale=2.0, vents=0.25, rivets=1.0, depth=1.0):
    mat, bsdf, _out = ensure_material(obj)
    nt = mat.node_tree
    grp = _group_node(nt, sg.scifi_panels(), (bsdf.location[0] - 600, bsdf.location[1] - 700), "Sci-Fi Panels")
    sock(grp.inputs, "Scale").default_value = scale
    sock(grp.inputs, "Vents").default_value = vents
    sock(grp.inputs, "Rivets").default_value = rivets
    sock(grp.inputs, "Line Depth").default_value = depth
    add_height(nt, bsdf, sock(grp.outputs, "Height"))
    # darken panel lines slightly (dirt in seams) by multiplying into base colour
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.location = (bsdf.location[0] - 220, bsdf.location[1] + 300)
    mix.label = "Grit Panel Line Dirt"
    _set(nt, sock(mix.inputs, "A_Color"), source_of(bsdf.inputs["Base Color"]))
    sock(mix.inputs, "B_Color").default_value = (0.12, 0.12, 0.12, 1.0)
    fac = nt.nodes.new("ShaderNodeMath")
    fac.operation = "MULTIPLY"
    fac.use_clamp = True
    fac.inputs[1].default_value = 1.0
    fac.location = (mix.location[0] - 200, mix.location[1] - 200)
    nt.links.new(sock(grp.outputs, "Lines"), fac.inputs[0])
    nt.links.new(fac.outputs[0], sock(mix.inputs, "Factor_Float"))
    nt.links.new(sock(mix.outputs, "Result_Color"), bsdf.inputs["Base Color"])
    return grp


def add_engraving(obj, pattern_path, scale=1.0, emboss=False, depth=0.6, inlay=0.85,
                  inlay_color=(1.0, 0.68, 0.22, 1.0)):
    mat, bsdf, _out = ensure_material(obj)
    nt = mat.node_tree
    grp = _group_node(nt, sg.fantasy_engrave(), (bsdf.location[0] - 450, bsdf.location[1] - 250), "Fantasy Engrave")
    img = library.load_image(pattern_path, NONCOLOR)
    tex, _ = box_image_node(nt, img, (grp.location[0] - 320, grp.location[1] - 100), scale, 0.0, 0.1)
    nt.links.new(tex.outputs["Color"], sock(grp.inputs, "Pattern"))
    for key in ("Base Color", "Metallic", "Roughness"):
        target = {"Base Color": "Base Color", "Metallic": "Base Metallic", "Roughness": "Base Roughness"}[key]
        _set(nt, sock(grp.inputs, target), source_of(bsdf.inputs[key]))
        nt.links.new(sock(grp.outputs, key), bsdf.inputs[key])
    sock(grp.inputs, "Emboss").default_value = 1.0 if emboss else 0.0
    sock(grp.inputs, "Depth").default_value = depth
    sock(grp.inputs, "Inlay").default_value = inlay
    sock(grp.inputs, "Inlay Color").default_value = inlay_color
    add_height(nt, bsdf, sock(grp.outputs, "Height"))
    return grp


def add_weathering(obj, kind, amount=None, scale=None, seed=None, color=None, mask=None, height_scale=0.12, **extras):
    """Stack a weathering / rust / erosion / grime layer (weathering.KINDS) on the active material:
    reads the current Base Color/Roughness/Metallic feeding the Principled, writes the layer result back
    and sums the layer height into the Grit Bump. Extra kind inputs by socket name (spaces -> underscores)."""
    mat, bsdf, _out = ensure_material(obj)
    nt = mat.node_tree
    n_existing = sum(1 for n in nt.nodes if n.bl_idname == "ShaderNodeGroup" and n.node_tree
                     and n.node_tree.name.startswith(wx.PREFIX))
    grp = _group_node(nt, wx.weather_group(kind), (bsdf.location[0] - 450 - 40 * n_existing,
                                                   bsdf.location[1] + 650 + 260 * n_existing),
                      wx.KINDS[kind]["label"])
    for src, dst in (("Base Color", "Base Color"), ("Roughness", "Base Roughness"), ("Metallic", "Base Metallic")):
        _set(nt, sock(grp.inputs, dst), source_of(bsdf.inputs[src]))
    for key, val in (("Amount", amount), ("Scale", scale), ("Seed", seed), ("Color", color), ("Mask", mask)):
        if val is not None:
            _set(nt, sock(grp.inputs, key), val)
    for k, val in extras.items():
        want = k.replace("_", " ").lower()
        target = next((s for s in grp.inputs if s.name.lower() == want), None)
        if target is None:
            raise KeyError(f"{kind}: no input {k!r}")
        _set(nt, target, val)
    nt.links.new(sock(grp.outputs, "Color"), bsdf.inputs["Base Color"])
    nt.links.new(sock(grp.outputs, "Roughness"), bsdf.inputs["Roughness"])
    nt.links.new(sock(grp.outputs, "Metallic"), bsdf.inputs["Metallic"])
    hm = nt.nodes.new("ShaderNodeMath")
    hm.operation = "MULTIPLY"
    hm.inputs[1].default_value = height_scale
    hm.label = "Grit Layer Height"
    hm.location = (grp.location[0] + 220, grp.location[1] - 200)
    nt.links.new(sock(grp.outputs, "Height"), hm.inputs[0])
    add_height(nt, bsdf, hm.outputs[0])
    return grp


_RANK = {gg.NG_ERODE: 1, gg.NG_PANEL_CELLS: 2, gg.NG_EDGE_DIST: 3, gg.NG_BEVEL: 4, gg.NG_EDGE_ATTR: 5, gg.NG_STREAKS: 6}


def _rank(md):
    if md.type == "NODES" and md.node_group:
        for k, v in _RANK.items():
            if md.node_group.name.startswith(k):
                return v
    return 0


def _wanted_order(obj):
    """Modifier order Grit needs, and which of them it pins.

    other modifiers -> Erode Edges -> Panel Cells | pinned: the user's pinned ones ('Smooth by Angle') -> Edge
    Distance -> Shading Bevel -> Edge Attribute -> Gravity Streaks.

    Edge data must see the final shape, and the two that subdivide (Edge Attribute, Gravity Streaks) keep the
    shading by reading the normals 'Smooth by Angle' produced, so they must come after it. Shading Bevel reads
    those normals too. It comes after Edge Distance, whose per-face data it carries over to its own faces, and
    before the two that subdivide, because its width is limited by the size of the faces it finds. Blender keeps a pinned
    modifier ('Pin to Last', which Shade Auto Smooth sets) behind every unpinned one, so Grit's edge modifiers are
    pinned too; that is the only way to get behind it."""
    mods = list(obj.modifiers)
    pin = [md for md in mods if _rank(md) >= 3]
    pinned = [md for md in mods if md not in pin and getattr(md, "use_pin_to_last", False)]
    free = [md for md in mods if md not in pin and md not in pinned]
    want = sorted(free, key=_rank) + pinned + sorted(pin, key=_rank)     # sorts are stable: user order is kept
    return want, pin


def modifier_order_ok(obj):
    """False when a Grit edge modifier is not where it has to be (e.g. it still sits before 'Smooth by Angle')."""
    want, pin = _wanted_order(obj)
    return list(obj.modifiers) == want and all(getattr(md, "use_pin_to_last", True) for md in pin)


def order_modifiers(obj):
    """Put Grit's Geometry Nodes modifiers where they work (see _wanted_order). Returns True if anything moved."""
    want, pin = _wanted_order(obj)
    changed = False
    for md in pin:
        if hasattr(md, "use_pin_to_last") and not md.use_pin_to_last:
            md.use_pin_to_last = True
            changed = True
    for i, md in enumerate(want):
        cur = list(obj.modifiers).index(md)
        if cur != i:
            obj.modifiers.move(cur, i)
            changed = True
    return changed


def _find_mod(obj, ng_name):
    for m in obj.modifiers:
        if m.type == "NODES" and m.node_group and m.node_group.name.startswith(ng_name):
            return m
    return None


def shading_bevel_modifier(obj):
    return _find_mod(obj, gg.NG_BEVEL)


def add_shading_bevel_modifier(obj, **inputs):
    """Bevel from normals alone (geo_bevel.py). Returns the modifier, or None on Blender older than 4.5.
    The object's UV maps (active render one first, three at most) are named on the modifier so they stay in place
    on the new faces; call again after adding or renaming UV maps."""
    group = gg.shading_bevel()
    if group is None:
        return None
    mod = _find_mod(obj, gg.NG_BEVEL)
    if mod is None:
        mod = gg.add_modifier(obj, group, "Grit Shading Bevel")
    from .geo_bevel import UV_INPUTS
    layers = sorted(obj.data.uv_layers, key=lambda l: not l.active_render)
    names = [l.name for l in layers][:len(UV_INPUTS)]
    for key, name in zip(UV_INPUTS, names + [""] * len(UV_INPUTS)):
        gg.set_modifier_input(mod, key, name)
    for k, v in inputs.items():
        gg.set_modifier_input(mod, k, v)
    order_modifiers(obj)
    return mod


def add_edge_distance_modifier(obj, **inputs):
    """v0.2 default edge source: exact per-corner distances (grit_edge_d, grit_cav_d, grit_face_size, grit_protrusion)."""
    mod = _find_mod(obj, gg.NG_EDGE_DIST)
    if mod is None:
        mod = gg.add_modifier(obj, gg.edge_distance(), "Grit Edge Distance")
    for k, v in inputs.items():
        gg.set_modifier_input(mod, k, v)
    order_modifiers(obj)
    return mod


def add_streak_modifier(obj, subdivide=-1, budget=250000, **inputs):
    """Gravity streaks (grit_streak, pdl_src_dist). Placed after Edge Distance; subdivision interpolates its corner data."""
    mod = _find_mod(obj, gg.NG_STREAKS)
    if mod is not None:
        mod.show_viewport = mod.show_render = False   # measure the mesh without this modifier
    if subdivide < 0:
        subdivide = min(auto_subdivide_level(obj, budget=budget, max_level=3), 3)
    if mod is None:
        mod = gg.add_modifier(obj, gg.gravity_streaks(), "Grit Gravity Streaks")
    mod.show_viewport = mod.show_render = True
    gg.set_modifier_input(mod, "Subdivide", subdivide)
    for k, v in inputs.items():
        gg.set_modifier_input(mod, k, v)
    order_modifiers(obj)
    return mod


def add_erode_modifier(obj, subdivide=-1, budget=200000, **inputs):
    mod = _find_mod(obj, gg.NG_ERODE)
    if mod is not None:
        mod.show_viewport = mod.show_render = False   # measure the mesh without this modifier
    if subdivide < 0:
        subdivide = max(1, auto_subdivide_level(obj, budget=budget, max_level=5))
    if mod is None:
        mod = gg.add_modifier(obj, gg.erode_edges(), "Grit Erode Edges")
    mod.show_viewport = mod.show_render = True
    gg.set_modifier_input(mod, "Subdivide", subdivide)
    for k, v in inputs.items():
        gg.set_modifier_input(mod, k, v)
    order_modifiers(obj)
    return mod


def add_panel_cells_modifier(obj, **inputs):
    mod = _find_mod(obj, gg.NG_PANEL_CELLS)
    if mod is None:
        mod = gg.add_modifier(obj, gg.panel_cells(), "Grit Panel Cells")
    for k, v in inputs.items():
        gg.set_modifier_input(mod, k, v)
    order_modifiers(obj)
    return mod


def ensure_edge_sources(obj, streaks=False):
    """Edge Distance (+ optional Gravity Streaks) after any existing modifiers (greebles etc.)."""
    add_edge_distance_modifier(obj)
    if streaks:
        add_streak_modifier(obj)


# ---------------------------------------------------------------------------------------------
# One-click presets
# ---------------------------------------------------------------------------------------------

RUST_METAL = (0.3, 0.29, 0.28, 1.0)

PRESETS = {
    "SCIFI_HULL": dict(label="Sci-Fi Hull (painted panels)", paint=(0.11, 0.17, 0.24, 1.0), metal=(0.7, 0.7, 0.72, 1.0),
                       paint_rough=0.42, wear=0.45, panels=True, panel_scale=0.8, vents=0.25,
                       imperf="grunge_stains_gray", overlay=0.0, engrave=None, dust=0.12, smudge=0.35,
                       layers=[("gravity_grime", dict(amount=0.35))]),
    "ARMOR_WHITE": dict(label="Sci-Fi Armor (white)", paint=(0.78, 0.78, 0.76, 1.0), metal=(0.55, 0.56, 0.58, 1.0),
                        paint_rough=0.32, wear=0.35, panels=True, panel_scale=0.6, vents=0.1,
                        imperf="splatter_ink_bw", overlay=0.0, engrave=None, dust=0.05, smudge=0.25,
                        layers=[("scratches", dict(amount=0.35, scale=1.5)), ("uv_fade", dict(amount=0.3))]),
    "RUSTED_INDUSTRIAL": dict(label="Rusted Industrial", paint=(0.42, 0.06, 0.03, 1.0), metal=(0.35, 0.33, 0.32, 1.0),
                              paint_rough=0.6, wear=0.62, panels=True, panel_scale=0.7, vents=0.15,
                              imperf="rust_cracked_01", overlay=0.45, engrave=None, dust=0.15, smudge=0.1,
                              layers=[("rust_cavity", dict(amount=0.45)), ("rust_streak", dict(amount=0.4))],
                              streaks=True),
    "FANTASY_ENGRAVED": dict(label="Fantasy Engraved Metal", paint=(0.08, 0.09, 0.1, 1.0), metal=(0.8, 0.79, 0.76, 1.0),
                             paint_rough=0.35, wear=0.5, panels=False, panel_scale=1.0, vents=0.0,
                             imperf="cracks_dry_gray", overlay=0.0, engrave="ornament_runes_01", dust=0.05, smudge=0.3,
                             engrave_scale=0.35),
    # ---- v0.2 weathering presets ----
    "RUSTED_HULK": dict(label="Rusted Hulk (rust pack)", paint=(0.2, 0.26, 0.2, 1.0), metal=RUST_METAL,
                        paint_rough=0.6, wear=0.7, panels=True, panel_scale=0.7, vents=0.1,
                        imperf="grunge_stains_gray", overlay=0.0, engrave=None, dust=0.1, smudge=0.1,
                        layers=[("paint_peel", dict(amount=0.55)), ("rust_blotch", dict(amount=0.6)),
                                ("rust_cavity", dict(amount=0.7)), ("rust_streak", dict(amount=0.7)),
                                ("dents", dict(amount=0.25))],
                        streaks=True),
    "DESERT_SCAVENGER": dict(label="Desert Scavenger (wind/sand)", paint=(0.55, 0.42, 0.25, 1.0), metal=(0.6, 0.58, 0.55, 1.0),
                             paint_rough=0.6, wear=0.55, panels=True, panel_scale=0.8, vents=0.2,
                             imperf="grunge_stains_gray", overlay=0.0, engrave=None, dust=0.3, smudge=0.1,
                             layers=[("wind_sand", dict(amount=0.55)), ("uv_fade", dict(amount=0.55)),
                                     ("scratches", dict(amount=0.3)), ("dust", dict(amount=0.45))]),
    "EXHAUST_HEAT": dict(label="Exhaust / Heat (soot, oil)", paint=(0.4, 0.4, 0.42, 1.0), metal=(0.75, 0.74, 0.72, 1.0),
                         paint_rough=0.3, wear=0.35, panels=False, panel_scale=1.0, vents=0.0,
                         imperf="grunge_stains_gray", overlay=0.0, engrave=None, dust=0.05, smudge=0.4,
                         layers=[("heat", dict(amount=0.7)), ("soot", dict(amount=0.5)), ("oil_leak", dict(amount=0.45))],
                         streaks=True),
    "CHEMICAL_TANK": dict(label="Chemical Tank (acid, salt)", paint=(0.75, 0.68, 0.2, 1.0), metal=(0.62, 0.62, 0.62, 1.0),
                          paint_rough=0.45, wear=0.4, panels=True, panel_scale=0.9, vents=0.0,
                          imperf="splatter_ink_bw", overlay=0.0, engrave=None, dust=0.1, smudge=0.2,
                          layers=[("acid_pitting", dict(amount=0.55)), ("salt_water", dict(amount=0.6)),
                                  ("gravity_grime", dict(amount=0.45))],
                          streaks=True),
    "ANCIENT_STONE": dict(label="Ancient Stone (erosion)", paint=(0.36, 0.33, 0.3, 1.0), metal=(0.5, 0.47, 0.42, 1.0),
                          paint_rough=0.85, wear=0.25, panels=False, panel_scale=1.0, vents=0.0,
                          imperf="cracks_dry_gray", overlay=0.0, engrave="ornament_runes_01", dust=0.15, smudge=0.0,
                          engrave_scale=0.35,
                          layers=[("stone_erosion", dict(amount=0.7, Moss=0.45)), ("water_runnels", dict(amount=0.45)),
                                  ("dust", dict(amount=0.3))],
                          erode=True),
}


def preset_items(_self=None, _context=None):
    return [(k, v["label"], v["label"]) for k, v in PRESETS.items()]


EDGE_MODES = (("DISTANCE", "Edge Distance (v0.2)", "Exact per-corner edge/cavity distances, scale-aware (default)"),
              ("POINT", "Point Mask (v0.1)", "Legacy per-vertex 'grit_edge' mask with auto-subdivision"),
              ("NONE", "Bevel Only", "Shader-only: Cycles Bevel and AO, no modifiers"))


def apply_hard_surface(obj, preset="SCIFI_HULL", imperf_path=None, edge_attribute=True, new_material=True,
                       imperf_scale=1.0, panel_scale=None, paint=None, edge_mode="DISTANCE", layers=True,
                       geometry_effects=True, all_materials=False, material_border=True, break_tiling=0.0):
    """One-click material. edge_attribute=False is the v0.1 way of saying edge_mode='NONE'.
    break_tiling (v0.9): hide the repetition of the imperfection map (see break_repetition).
    layers: add the preset's weathering stack; geometry_effects: add the preset's GN effects (streaks / erode).
    all_materials (v0.3): keep every material slot and inject the preset's wear stack into each one instead of
    replacing the active material (see apply_to_all_materials)."""
    if all_materials:
        return apply_to_all_materials(obj, preset, imperf_path=imperf_path, imperf_scale=imperf_scale,
                                      panel_scale=panel_scale, edge_mode=("NONE" if not edge_attribute else edge_mode),
                                      layers=layers, geometry_effects=geometry_effects,
                                      material_border=material_border, break_tiling=break_tiling)
    cfg = PRESETS[preset]
    if not edge_attribute:
        edge_mode = "NONE"
    if new_material:
        mat = bpy.data.materials.new("Grit " + cfg["label"])
        if hasattr(mat, "use_nodes"):
            try:
                mat.use_nodes = True
            except Exception:
                pass
        if obj.material_slots:
            obj.material_slots[obj.active_material_index].material = mat
        else:
            obj.data.materials.append(mat)
        obj.active_material = mat
    mat, bsdf, _out = ensure_material(obj)
    mat["grit_preset"] = preset
    bsdf.inputs["Base Color"].default_value = paint or cfg["paint"]
    bsdf.inputs["Roughness"].default_value = cfg["paint_rough"]
    try:
        bsdf.inputs["IOR"].default_value = 1.5
    except KeyError:
        pass
    # order matters: wear -> engraving -> panels -> imperfections -> weathering stack
    wear = add_edge_wear(obj, paint=paint or cfg["paint"], metal=cfg["metal"], wear=cfg["wear"],
                         use_attribute=(edge_mode == "POINT"))
    if cfg["engrave"]:
        add_engraving(obj, library.default_map(cfg["engrave"], "ornament"), scale=cfg.get("engrave_scale", 1.0))
    if cfg["panels"]:
        add_scifi_panels(obj, scale=panel_scale or cfg["panel_scale"], vents=cfg["vents"])
    path = imperf_path or library.default_map(cfg["imperf"], "imperfection")
    add_imperfection_layer(obj, path, scale=imperf_scale, color_overlay=cfg["overlay"],
                           strength=1.0, dust=cfg.get("dust"), smudge=cfg.get("smudge"), break_tiling=break_tiling)
    if layers:
        for kind, kw in cfg.get("layers", ()):
            kw = dict(kw)
            add_weathering(obj, kind, amount=kw.pop("amount", None), scale=kw.pop("scale", None), **kw)
    if geometry_effects and cfg.get("erode"):
        add_erode_modifier(obj)
    if edge_mode == "DISTANCE":
        add_edge_distance_modifier(obj)
    elif edge_mode == "POINT":
        add_edge_attribute_modifier(obj)
    if geometry_effects and cfg.get("streaks"):
        add_streak_modifier(obj)
    return mat


def auto_subdivide_level(obj, budget=120000, max_level=4):
    """Subdivide level so large flat faces get enough vertices for a smooth point-domain mask,
    based on the evaluated face count (existing modifiers included) and a face budget."""
    try:
        n = len(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.polygons)
    except Exception:
        n = len(obj.data.polygons)
    level = 0
    while level < max_level and n * 4 ** (level + 1) <= budget:
        level += 1
    return level


def add_edge_attribute_modifier(obj, subdivide=-1):
    for m in obj.modifiers:
        if m.type == "NODES" and m.node_group and m.node_group.name.startswith(gg.NG_EDGE_ATTR):
            return m
    mod = gg.add_modifier(obj, gg.edge_attribute(), "Grit Edge Attribute")
    if subdivide < 0:
        subdivide = auto_subdivide_level(obj)
    gg.set_modifier_input(mod, "Subdivide", subdivide)
    # make edge-wear groups in this object's materials use the attribute
    for slot in obj.material_slots:
        if slot.material and slot.material.node_tree:
            for n in slot.material.node_tree.nodes:
                if n.bl_idname == "ShaderNodeGroup" and n.node_tree and n.node_tree.name.startswith(sg.NG_EDGE_WEAR):
                    sock(n.inputs, "Attribute Weight").default_value = 1.0
    order_modifiers(obj)
    return mod


# ------------------------------------------------------------------------------------------------
# v0.3: multi-material objects
# ------------------------------------------------------------------------------------------------

_WEAR_PRESET_ITEMS = []


def wear_preset_items(self=None, context=None):
    """'None' + the hard-surface presets (cached: Blender needs the enum strings to stay referenced)."""
    if not _WEAR_PRESET_ITEMS:
        _WEAR_PRESET_ITEMS.append(("NONE", "None (base only)", "Only the base material"))
        _WEAR_PRESET_ITEMS.extend((k, v["label"], "Stack this preset's wear on the base") for k, v in PRESETS.items())
    return _WEAR_PRESET_ITEMS


WEAR_ROLES = [
    ("AUTO", "Auto", "Guess from the material: metallic -> Metal, dark and rough -> Rubber, otherwise Paint"),
    ("PAINT", "Paint", "Paint / coating that chips down to bare metal on edges"),
    ("METAL", "Metal", "Bare metal: edges get polished brighter, no chips of another colour"),
    ("RUBBER", "Rubber / Plastic", "Scuffs a little lighter, never metallic"),
    ("OTHER", "Other (grime only)", "No edge wear, only grime, dust and the weathering layers"),
]
# Matched against whole words of the material name (word prefix), in this order. Paint words win, so
# "Light Grey Paint" is paint; "light" only counts as a lamp when it is the last word ("Tail Light").
_NAME_HINTS = (("PAINT", ("paint", "coat", "primer", "lacquer", "enamel", "varnish")),
               ("RUBBER", ("rubber", "tire", "tyre", "gasket", "seal")),
               ("METAL", ("metal", "steel", "chrome", "iron", "alu", "brass", "copper", "titan", "bronze", "gold",
                          "silver")),
               ("OTHER", ("glass", "emiss", "lamp", "led", "glow", "screen", "lens", "headlight", "lights")))


def _name_words(name):
    import re
    return re.findall(r"[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower())


def _const(inp):
    v = source_of(inp)
    return v if not isinstance(v, bpy.types.NodeSocket) else None


def guess_wear_role(mat):
    """Wear role from the material name and its Principled constants (linked inputs count as unknown)."""
    if mat is None:
        return "OTHER"
    words = _name_words(mat.name)
    for role, hints in _NAME_HINTS:
        if any(w.startswith(h) for w in words for h in hints):
            return role
    if words and words[-1] == "light":
        return "OTHER"
    bsdf, _ = find_principled(mat) if mat.node_tree else (None, None)
    if bsdf is None:
        return "OTHER"
    met, rough, col = _const(bsdf.inputs["Metallic"]), _const(bsdf.inputs["Roughness"]), _const(bsdf.inputs["Base Color"])
    lum = 0.2126 * col[0] + 0.7152 * col[1] + 0.0722 * col[2] if isinstance(col, tuple) else 0.5
    if isinstance(met, float) and met > 0.5:
        return "METAL"
    if isinstance(rough, float) and rough > 0.7 and lum < 0.08:
        return "RUBBER"
    return "PAINT"


def wear_role(mat):
    """The material's grit_wear_role override, or the guess when it is AUTO."""
    r = getattr(mat, "grit_wear_role", "AUTO") if mat is not None else "OTHER"
    return guess_wear_role(mat) if r == "AUTO" else r


def _role_wear(role, base_col, preset_metal, wear):
    """(metal colour, metal roughness, wear amount, worn metallic) for a role."""
    if role == "METAL":
        c = base_col if isinstance(base_col, tuple) else (0.6, 0.6, 0.62, 1.0)
        bright = tuple(min(0.95, x * 1.12 + 0.03) for x in c[:3]) + (1.0,)
        return bright, 0.18, wear * 0.7, 1.0
    if role == "RUBBER":
        c = base_col if isinstance(base_col, tuple) else (0.02, 0.02, 0.02, 1.0)
        scuff = tuple(min(1.0, x * 2.5 + 0.06) for x in c[:3]) + (1.0,)
        return scuff, 0.9, wear * 0.6, 0.0
    if role == "OTHER":
        return preset_metal, 0.3, 0.0, 1.0
    return preset_metal, 0.28, wear, 1.0


def material_slots_unique(obj):
    """(slot index, material) once per distinct node material of obj."""
    seen, out = set(), []
    for i, slot in enumerate(obj.material_slots):
        m = slot.material
        if m is None or m.name in seen:
            continue
        seen.add(m.name)
        out.append((i, m))
    return out


def for_each_material(obj, fn, only_material=None):
    """Call fn(material_index, material) with each distinct material made active (restores the active slot).
    An object without materials gets one first. only_material: restrict to that one material."""
    if not obj.material_slots:
        ensure_material(obj)
    prev = obj.active_material_index
    results = []
    try:
        for i, m in material_slots_unique(obj):
            if only_material is not None and m != only_material:
                continue
            obj.active_material_index = i
            ensure_material(obj)
            results.append(fn(i, m))
    finally:
        obj.active_material_index = prev
    return results


def add_edge_wear_role(obj, preset_metal=(0.72, 0.72, 0.74, 1.0), wear=0.5, use_attribute=False):
    """Edge Wear on the active material, tuned by its wear role (paint chips, metal polish, rubber scuffs)."""
    mat, bsdf, _ = ensure_material(obj)
    role = wear_role(mat)
    metal, mrough, w, wm = _role_wear(role, _const(bsdf.inputs["Base Color"]), preset_metal, wear)
    grp = add_edge_wear(obj, paint=None, metal=metal, wear=w, use_attribute=use_attribute)
    sock(grp.inputs, "Metal Roughness").default_value = mrough
    sock(grp.inputs, "Worn Metallic").default_value = wm
    mat["grit_wear_role_used"] = role
    return grp


def apply_to_all_materials(obj, preset="SCIFI_HULL", imperf_path=None, imperf_scale=1.0, panel_scale=None,
                           edge_mode="DISTANCE", layers=True, geometry_effects=True, material_border=True,
                           only_material=None, break_tiling=0.0):
    """Keep every material's own colour/roughness/metallic and stack the preset's wear on each one.
    All Grit masks use object-space noise or mesh attributes with shared seeds, so chips, grime, dust and rust
    continue across material borders. material_border: borders between materials also count as worn edges
    (Grit Edge Distance 'Material Border Weight'). Returns {material name: role}."""
    cfg = PRESETS[preset]
    path = imperf_path or library.default_map(cfg["imperf"], "imperfection")

    def one(_i, mat):
        role = wear_role(mat)
        add_edge_wear_role(obj, cfg["metal"], cfg["wear"], use_attribute=(edge_mode == "POINT"))
        if role in ("PAINT", "METAL"):
            if cfg["engrave"]:
                add_engraving(obj, library.default_map(cfg["engrave"], "ornament"), scale=cfg.get("engrave_scale", 1.0))
            if cfg["panels"]:
                add_scifi_panels(obj, scale=panel_scale or cfg["panel_scale"], vents=cfg["vents"])
        add_imperfection_layer(obj, path, scale=imperf_scale, color_overlay=0.0, strength=1.0,
                               dust=cfg.get("dust"), smudge=cfg.get("smudge"), break_tiling=break_tiling)
        if layers:
            for kind, kw in cfg.get("layers", ()):
                kw = dict(kw)
                add_weathering(obj, kind, amount=kw.pop("amount", None), scale=kw.pop("scale", None), **kw)
        mat["grit_preset"] = preset
        return mat.name, role
    roles = dict(for_each_material(obj, one, only_material))
    if geometry_effects and cfg.get("erode"):
        add_erode_modifier(obj)
    if edge_mode == "DISTANCE":
        add_edge_distance_modifier(obj, **{"Material Border Weight": 1.0 if material_border else 0.0})
    elif edge_mode == "POINT":
        add_edge_attribute_modifier(obj)
    if geometry_effects and cfg.get("streaks"):
        add_streak_modifier(obj)
    return roles


# ---------------------------------------------------------------------------------------------
# v0.6: per-object variation
# ---------------------------------------------------------------------------------------------
VARY_TAG = "grit_vary"
SEED_PROP = "grit_seed"       # object custom property, 0..1; read in the material by an Attribute node
# face attributes that number the parts of one mesh: QuadPlate's Panel Lines regions (not qp_part, which is the
# role of a face: top, rim, bottom), QuadPlate's Finalize / Export Prep (one number per source object), and rqmesh
# (Rig Hard Surface parts, UVs from Structure pieces). Up to three that a mesh has are combined.
PART_ATTRS = ("qp_region", "_PLATE_ID", "rqmesh_part", "rqmesh_piece")


def part_attributes(objs, name=""):
    """The face attributes that number the parts of these meshes: [name] when given and present, else those of
    PART_ATTRS that one of them has (at most three, in that order). [] when there is none."""
    found = []
    for nm in ([name] if name else PART_ATTRS):
        for o in objs:
            a = o.data.attributes.get(nm) if o.type == "MESH" else None
            if a is not None and a.domain == "FACE" and a.data_type in ("INT", "INT8", "FLOAT", "BOOLEAN"):
                found.append(nm)
                break
    return found[:3]


def reseed(objs):
    """Give every object its own 'grit_seed' (0..1). Objects without one use 0, the unvaried look."""
    import random
    used = set()
    for o in objs:
        v = round(random.uniform(0.05, 1.0), 4)
        while v in used:
            v = round(random.uniform(0.05, 1.0), 4)
        used.add(v)
        o[SEED_PROP] = v


def vary_per_object(obj, enable=True, amount=1.0, part_attr=None):
    """Make objects that share a material look different: the object's 'grit_seed' custom property shifts the Seed
    of every weathering layer and the position of every box-projected imperfection map. Without it, every
    duplicate carries the identical rust patch in the identical place. The seed is a stored property (not Object
    Info > Random), so a bake of the object's copy shows exactly what the viewport shows, and renaming the object
    changes nothing. enable=False removes the nodes again. Returns the number of layers that now vary.
    part_attr: also vary each part of the mesh, by the face attribute of that name, or by up to three combined
    (see PART_ATTRS): every combination of part numbers adds its own random shift. Part 0 (all of them 0), and
    every face of a mesh without the attributes, keeps the object's look, so other objects that share the material
    are not changed."""
    from . import weathering
    count = 0
    mats = []
    for slot in obj.material_slots:
        if slot.material and slot.material.node_tree and slot.material not in mats:
            mats.append(slot.material)
    for mat in mats:
        nt = mat.node_tree
        for n in [n for n in nt.nodes if n.get(VARY_TAG)]:
            nt.nodes.remove(n)
        if not enable:
            continue
        info = nt.nodes.new("ShaderNodeAttribute")
        info.attribute_type = "OBJECT"
        info.attribute_name = SEED_PROP
        info[VARY_TAG] = 1
        info.label = "Grit Vary per Object"
        bsdf, _out = find_principled(mat)
        x, y = (bsdf.location[0] - 2400, bsdf.location[1] + 600) if bsdf else (-2400, 600)
        info.location = (x, y)
        rnd = info.outputs["Fac"]
        made = [info]
        names = [part_attr] if isinstance(part_attr, str) else list(part_attr or ())
        if names:
            # white noise of the part numbers, minus that of all zeros: a missing attribute reads 0, so a mesh
            # without them, and part 0, keep the object's look
            xyz, zero = nt.nodes.new("ShaderNodeCombineXYZ"), nt.nodes.new("ShaderNodeCombineXYZ")
            made += [xyz, zero]
            for k, nm in enumerate(names[:3]):
                pa = nt.nodes.new("ShaderNodeAttribute")
                pa.attribute_type = "GEOMETRY"
                pa.attribute_name = nm
                pa.label = f"Grit Vary per Part ({nm})"
                pa.location = (x, y - 200 - 160 * k)
                nt.links.new(pa.outputs["Fac"], xyz.inputs[k])
                made.append(pa)
            w1, w0 = nt.nodes.new("ShaderNodeTexWhiteNoise"), nt.nodes.new("ShaderNodeTexWhiteNoise")
            for w, v in ((w1, xyz), (w0, zero)):
                w.noise_dimensions = "3D"
                nt.links.new(v.outputs[0], w.inputs["Vector"])      # linked: an unlinked Vector reads Generated
            d = nt.nodes.new("ShaderNodeMath")
            d.operation = "SUBTRACT"
            nt.links.new(sock(w1.outputs, "Value"), d.inputs[0])
            nt.links.new(sock(w0.outputs, "Value"), d.inputs[1])
            add = nt.nodes.new("ShaderNodeMath")
            add.operation = "ADD"
            nt.links.new(rnd, add.inputs[0])
            nt.links.new(d.outputs[0], add.inputs[1])
            made += [w1, w0, d, add]
            for k, n in enumerate((xyz, zero, w1, w0, d, add)):
                n.location = (x + 200 * (k // 2 + 1), y - 220 * (k % 2) - 200)
                n.hide = True
            for n in made:
                n[VARY_TAG] = 1
            rnd = add.outputs[0]
        for n in list(nt.nodes):
            if (n.bl_idname == "ShaderNodeGroup" and n.node_tree and n.node_tree.name.startswith(weathering.PREFIX)
                    and "Seed" in n.inputs and not n.inputs["Seed"].is_linked):
                m = nt.nodes.new("ShaderNodeMath")
                m.operation = "MULTIPLY_ADD"
                m[VARY_TAG] = 1
                m.location = (n.location[0] - 180, n.location[1] - 260)
                m.hide = True
                nt.links.new(rnd, m.inputs[0])
                m.inputs[1].default_value = 997.0 * amount
                m.inputs[2].default_value = n.inputs["Seed"].default_value
                nt.links.new(m.outputs[0], n.inputs["Seed"])
                count += 1
            elif n.bl_idname == "ShaderNodeMapping" and not n.inputs["Location"].is_linked and any(
                    l.to_node.bl_idname == "ShaderNodeTexImage" and l.to_node.projection == "BOX"
                    for l in n.outputs[0].links):
                v = nt.nodes.new("ShaderNodeVectorMath")
                v.operation = "MULTIPLY_ADD"
                v[VARY_TAG] = 1
                v.location = (n.location[0] - 180, n.location[1] - 260)
                v.hide = True
                nt.links.new(rnd, v.inputs[0])
                v.inputs[1].default_value = (37.1 * amount, 17.3 * amount, 53.7 * amount)
                v.inputs[2].default_value = tuple(n.inputs["Location"].default_value)
                nt.links.new(v.outputs[0], n.inputs["Location"])
                count += 1
        if not count:
            for n in made:
                nt.nodes.remove(n)
    return count


def varies_per_part(obj):
    """The part attributes the object's materials vary by ([] when none)."""
    for s in obj.material_slots:
        if s.material and s.material.node_tree:
            names = [n.attribute_name for n in s.material.node_tree.nodes
                     if n.get(VARY_TAG) and n.bl_idname == "ShaderNodeAttribute" and n.attribute_type == "GEOMETRY"]
            if names:
                return sorted(names, key=lambda nm: PART_ATTRS.index(nm) if nm in PART_ATTRS else len(PART_ATTRS))
    return []


def varies_per_object(obj):
    return any(n.get(VARY_TAG) for s in obj.material_slots if s.material and s.material.node_tree
               for n in s.material.node_tree.nodes)
