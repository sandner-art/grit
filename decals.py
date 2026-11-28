# SPDX-License-Identifier: GPL-3.0-or-later
"""Projected decals (v0.3), decal library and decal tools (v0.6).

A decal is an Empty (cube display) parented to the target. Its local [-1, 1]^3 box is projected along -Z onto every
material of the target, in the shader: TexCoord(object=Empty).Object -> 'Grit Decal UV' -> image textures ->
'Grit Decal Blend' -> Principled inputs. Nothing depends on the target's UVs, so the decal crosses UV seams and
material borders, follows the target when it moves, and is baked by the Grit bake like any other layer:
  * colour / roughness / metallic feed the Principled BSDF,
  * the decal normal feeds the Normal input of the 'Grit Bump' node (wear and panel bump stay on top of it),
  * the decal height is summed into the Grit Bump height (height bake).
The tangent frame is rebuilt per pixel from the screen-space gradients of the decal u/v (two Bump nodes), so an
OpenGL tangent-space normal map works at any rotation on any surface. 'Wear Through' lets the material's Edge Wear
chips cut through the decal (paint the decal under the wear) instead of keeping it pristine on top.
"""
import json
import math
import os

import bpy
from mathutils import Matrix, Vector

from .nodeutils import Builder, get_group, sock, find_principled, ensure_material, source_of
from . import shader_groups as sg
from . import decal_lib

NG_DECAL_UV = "Grit Decal UV"
NG_DECAL_BLEND = "Grit Decal Blend"
TAG = "grit_decal"
F, C, V = "NodeSocketFloat", "NodeSocketColor", "NodeSocketVector"
ATLAS_DIR = os.path.join(os.path.dirname(__file__), "textures", "decals")
ATLAS_JSON = os.path.join(ATLAS_DIR, "grit_decal_atlas.json")


# ------------------------------------------------------------------------------------------------ atlas
load_atlas = decal_lib.load_atlas
cell_items = decal_lib.enum_items      # the whole decal library since 0.6 (bundled atlas cells come first)


def atlas_cell(index_or_name, atlas=None):
    atlas = atlas or load_atlas()
    cells = atlas["cells"]
    if isinstance(index_or_name, str):
        for c in cells:
            if c["name"] == index_or_name:
                return c
        raise KeyError(index_or_name)
    return cells[int(index_or_name) % len(cells)]


def _image(path, noncolor):
    from . import library
    img = bpy.data.images.load(path, check_existing=True)
    if noncolor:
        img.colorspace_settings.name = "Non-Color"
    return library.keep_portable(img)


# ------------------------------------------------------------------------------------------------ node groups
def decal_uv_group():
    ng, build = get_group(NG_DECAL_UV, "ShaderNodeTree")
    if not build:
        return ng
    b = Builder(ng)
    ng.description = "Decal space -> atlas UV, local U/V (0..1) and the inside-the-box mask (front faces only)"
    b.add_input("Vector", V, (0.0, 0.0, 0.0))
    b.add_input("Rect Min", V, (0.0, 0.0, 0.0))
    b.add_input("Rect Size", V, (1.0, 1.0, 0.0))
    b.add_input("Depth Fade", F, 0.2, 0.0, 1.0, "FACTOR", "Fade towards the ends of the projection box")
    b.add_input("Axis", V, (0.0, 0.0, 0.0), description="Decal +Z in world space (driven by the Empty); "
                                                          "surfaces facing away are skipped. Zero = no test")
    b.add_input("Flip U", F, 0.0, 0.0, 1.0, "FACTOR", "1 = mirror the decal left to right")
    b.add_input("Flip V", F, 0.0, 0.0, 1.0, "FACTOR", "1 = mirror the decal top to bottom")
    for n, t in (("UV", V), ("U", F), ("V", F), ("Mask", F)):
        b.add_output(n, t)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)
    px, py, pz = b.sep_xyz(I("Vector"))
    u = b.math("MULTIPLY_ADD", px, 0.5, 0.5)
    v = b.math("MULTIPLY_ADD", py, 0.5, 0.5)
    # mirrored here, before both the atlas UV and the U / V outputs: the blend group builds its tangent frame from
    # the gradients of U and V, so a mirrored normal map stays correct without touching its channels
    u = b.lerp(I("Flip U"), u, b.sub(1.0, u))
    v = b.lerp(I("Flip V"), v, b.sub(1.0, v))
    rx, ry, _ = b.sep_xyz(I("Rect Min"))
    sx, sy, _ = b.sep_xyz(I("Rect Size"))
    uv = b.comb_xyz(b.math("MULTIPLY_ADD", u, sx, rx), b.math("MULTIPLY_ADD", v, sy, ry), 0.0)
    inside = b.mul(b.math("LESS_THAN", b.math("ABSOLUTE", px), 1.0), b.math("LESS_THAN", b.math("ABSOLUTE", py), 1.0))
    az = b.math("ABSOLUTE", pz)
    zfade = b.map_range(az, 1.0, b.sub(1.0, b.math("MAXIMUM", I("Depth Fade"), 0.001)))
    mask = b.mul(inside, zfade)
    # front faces only. No derivative (Bump) nodes here: this mask also feeds the Grit Bump height, and Cycles
    # cannot evaluate Bump nodes nested inside another Bump's height input.
    ngeo = sock(b.node("ShaderNodeNewGeometry").outputs, "Normal")
    axis = I("Axis")
    no_axis = b.math("LESS_THAN", b.vmath("LENGTH", axis), 1e-6)
    facing = b.vmath("DOT_PRODUCT", b.vmath("NORMALIZE", axis), ngeo)
    mask = b.mul(mask, b.math("MAXIMUM", b.map_range(facing, 0.02, 0.12), no_axis))
    b.link(uv, sock(go.inputs, "UV"))
    b.link(u, sock(go.inputs, "U"))
    b.link(v, sock(go.inputs, "V"))
    b.link(mask, sock(go.inputs, "Mask"))
    return ng


def _grad(b, coord, ngeo, eps=1e-3):
    """Unit surface direction of increasing coord (from a Bump node on coord * eps)."""
    bump = b.node("ShaderNodeBump", inputs={"Strength": 1.0, "Distance": 1.0})
    b.link(b.mul(coord, eps), bump.inputs["Height"])
    return b.vmath("NORMALIZE", b.vmath("SUBTRACT", ngeo, bump.outputs["Normal"]))


def decal_blend_group():
    ng, build = get_group(NG_DECAL_BLEND, "ShaderNodeTree")
    if not build:
        return ng
    b = Builder(ng)
    ng.description = ("Blend a decal over a PBR stack: colour, roughness, metallic, detail-preserving normal blend "
                      "(base + decal perturbation) and height; Wear Through lets edge-wear chips cut the decal")
    b.add_input("U", F, 0.5)
    b.add_input("V", F, 0.5)
    b.add_input("Mask", F, 1.0, 0.0, 1.0, "FACTOR")
    b.add_input("Decal Color", C, (1.0, 1.0, 1.0, 1.0))
    b.add_input("Decal Alpha", F, 1.0, 0.0, 1.0, "FACTOR")
    b.add_input("Decal Normal", C, (0.5, 0.5, 1.0, 1.0))
    b.add_input("Decal Height", F, 0.0, 0.0, 1.0)
    b.add_input("Decal Roughness", F, 0.45, 0.0, 1.0, "FACTOR")
    b.add_input("Decal Metallic", F, 0.0, 0.0, 1.0, "FACTOR")
    b.add_input("Opacity", F, 1.0, 0.0, 1.0, "FACTOR")
    b.add_input("Normal Strength", F, 1.0, 0.0, 4.0)
    b.add_input("Height Strength", F, 1.0, 0.0, 10.0)
    b.add_input("Wear Mask", F, 0.0, 0.0, 1.0, "FACTOR", "Edge Wear 'Chip Mask' (or any 0..1 mask)")
    b.add_input("Wear Through", F, 0.0, 0.0, 1.0, "FACTOR", "0 = decal on top of the wear, 1 = chipped with the paint")
    b.add_input("Weather Mask", F, 0.0, 0.0, 1.0, "FACTOR", "Where the material's weathering layers and grime are")
    b.add_input("Weather Through", F, 0.0, 0.0, 1.0, "FACTOR", "1 = rust, dirt and the other layers show through "
                "the decal where they are")
    b.add_input("Wear Vector", V, (0.0, 0.0, 0.0), description="Object-space position, for the decal's own wear")
    b.add_input("Self Wear", F, 0.0, 0.0, 1.0, "FACTOR", "The decal itself flakes off in patches")
    b.add_input("Scratches", F, 0.0, 0.0, 1.0, "FACTOR", "Thin scratches through the decal")
    b.add_input("Fade", F, 0.0, 0.0, 1.0, "FACTOR", "Sun-bleached: paler, greyer and a little transparent")
    b.add_input("Wear Scale", F, 1.0, 0.01, 100.0, description="Size of the flakes and scratches (larger = finer)")
    b.add_input("Tint", C, (1.0, 1.0, 1.0, 1.0))
    b.add_input("Tint Amount", F, 0.0, 0.0, 1.0, "FACTOR", "0 = the image's colours, 1 = the decal in the tint colour")
    b.add_input("Color Mix", F, 1.0, 0.0, 1.0, "FACTOR", "How much of the decal's colour, roughness and metallic "
                "is applied. 0 = only its normal and height (bolts, vents, panel details)")
    b.add_input("Base Color", C, (0.5, 0.5, 0.5, 1.0))
    b.add_input("Base Roughness", F, 0.5, 0.0, 1.0, "FACTOR")
    b.add_input("Base Metallic", F, 0.0, 0.0, 1.0, "FACTOR")
    b.add_input("Base Normal", V, (0.0, 0.0, 0.0), description="Unlinked = the shading normal")
    for n, t in (("Base Color", C), ("Roughness", F), ("Metallic", F), ("Normal", V), ("Height", F), ("Alpha", F)):
        b.add_output(n, t)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)
    a = b.mul(b.mul(I("Decal Alpha"), I("Mask")), I("Opacity"), clamp=True)
    a = b.mul(a, b.sub(1.0, b.mul(I("Wear Mask"), I("Wear Through"))), clamp=True)
    a = b.mul(a, b.sub(1.0, b.mul(I("Weather Mask"), I("Weather Through"))), clamp=True)
    # the decal's own wear, in the object's space: it belongs to the surface, so a decal dragged across it meets
    # other flakes, and two decals never share a pattern
    wv, ws = I("Wear Vector"), I("Wear Scale")

    def noise(scale, detail, stretch=None, rot=0.0):
        vec = wv
        if stretch is not None:
            mp = b.node("ShaderNodeMapping", inputs={"Scale": stretch, "Rotation": (0.0, 0.0, rot)})
            b.link(wv, mp.inputs[0])
            vec = mp.outputs[0]
        nn = b.node("ShaderNodeTexNoise", inputs={"Scale": b.mul(ws, scale), "Detail": detail, "Roughness": 0.6})
        b.link(vec, nn.inputs[0])
        return sock(nn.outputs, "Fac")
    sw = I("Self Wear")
    n = b.add(b.mul(noise(7.0, 6.0), 0.65), b.mul(noise(38.0, 3.0), 0.35))
    # the mixed noise is narrow (about 0.46 +- 0.05), so the threshold only has to travel from 0.36 to 0.57
    lo = b.math("MULTIPLY_ADD", sw, 0.21, 0.36)
    flake = b.sub(1.0, b.map_range(n, lo, b.add(lo, 0.03)))
    a = b.mul(a, b.sub(1.0, b.mul(flake, b.math("MINIMUM", b.mul(sw, 8.0), 1.0))), clamp=True)
    sc = I("Scratches")
    lines = b.math("MAXIMUM", noise(4.0, 2.0, (0.35, 26.0, 26.0), 0.35), noise(4.0, 2.0, (26.0, 0.35, 26.0), -0.2))
    t = b.math("MULTIPLY_ADD", sc, -0.2, 0.84)
    scratch = b.map_range(lines, t, b.add(t, 0.03))
    a = b.mul(a, b.sub(1.0, b.mul(scratch, b.math("MINIMUM", b.mul(sc, 8.0), 1.0))), clamp=True)
    fade = I("Fade")
    a = b.mul(a, b.sub(1.0, b.mul(fade, 0.3)), clamp=True)
    ac = b.mul(a, I("Color Mix"))
    dcol = b.mix(I("Tint Amount"), I("Decal Color"), I("Tint"))
    pale = b.math("MULTIPLY_ADD", b.to_bw(dcol), 0.55, 0.38)
    dcol = b.mix(b.mul(fade, 0.75), dcol, pale)
    col = b.mix(ac, I("Base Color"), dcol)
    rough = b.lerp(ac, I("Base Roughness"), I("Decal Roughness"))
    metal = b.lerp(ac, I("Base Metallic"), I("Decal Metallic"))
    ngeo = sock(b.node("ShaderNodeNewGeometry").outputs, "Normal")
    t, bt = _grad(b, I("U"), ngeo), _grad(b, I("V"), ngeo)
    nc = b.vmath("SUBTRACT", b.vmath("SCALE", I("Decal Normal"), None, scale=2.0), (1.0, 1.0, 1.0))
    nx, ny, nz = b.sep_xyz(nc)
    nd = b.vmath("ADD", b.vmath("ADD", b.vmath("SCALE", t, None, scale=nx), b.vmath("SCALE", bt, None, scale=ny)),
                 b.vmath("SCALE", ngeo, None, scale=nz))
    nd = b.vmath("NORMALIZE", nd)
    base_n = I("Base Normal")
    has_base = b.math("GREATER_THAN", b.vmath("LENGTH", base_n), 0.5)
    base_n = b.mix(has_base, ngeo, base_n, data_type="VECTOR")
    pert = b.vmath("SCALE", b.vmath("SUBTRACT", nd, ngeo), None, scale=b.mul(a, I("Normal Strength")))
    nout = b.vmath("NORMALIZE", b.vmath("ADD", base_n, pert))
    h = b.mul(b.mul(I("Decal Height"), a), I("Height Strength"))
    b.link(col, sock(go.inputs, "Base Color"))
    b.link(rough, sock(go.inputs, "Roughness"))
    b.link(metal, sock(go.inputs, "Metallic"))
    b.link(nout, sock(go.inputs, "Normal"))
    b.link(h, sock(go.inputs, "Height"))
    b.link(a, sock(go.inputs, "Alpha"))
    return ng


def build_groups():
    return [decal_uv_group(), decal_blend_group()]


# ------------------------------------------------------------------------------------------------ placement
def decal_matrix(location, normal, size=0.5, rotation=0.0, aspect=1.0, depth=None):
    """World matrix of a decal Empty: +Z along the surface normal, local x/y half-size = size/2 (x * aspect)."""
    n = Vector(normal).normalized() if Vector(normal).length > 1e-9 else Vector((0, 0, 1))
    up = Vector((0, 0, 1)) if abs(n.z) < 0.999 else Vector((0, 1, 0))
    x = up.cross(n).normalized()
    y = n.cross(x).normalized()
    rot = Matrix((x, y, n)).transposed() @ Matrix.Rotation(rotation, 3, "Z")
    d = depth if depth is not None else size * 0.25
    m = rot.to_4x4()
    m.translation = Vector(location)
    return m @ Matrix.Diagonal((size * 0.5 * aspect, size * 0.5, max(d, 1e-4), 1.0))


def new_decal_empty(target, matrix, name="Grit Decal"):
    emp = bpy.data.objects.new(name, None)
    emp.empty_display_type = "CUBE"
    emp.empty_display_size = 1.0
    coll = target.users_collection[0] if target.users_collection else bpy.context.scene.collection
    coll.objects.link(emp)
    emp.parent = target
    emp.matrix_parent_inverse = target.matrix_world.inverted()
    emp.matrix_world = matrix
    emp["grit_decal_target"] = target.name   # marker + label only: the link itself is emp.parent (rename-safe)
    return emp


def is_decal(obj):
    return obj is not None and obj.type == "EMPTY" and obj.get("grit_decal_target") is not None


def decal_target(emp):
    """The object a decal Empty projects onto (its parent; falls back to the name stored at creation)."""
    if emp.parent is not None:
        return emp.parent
    return bpy.data.objects.get(emp.get("grit_decal_target", ""))


def fit_depth(target, location, normal, default, eps=1e-4):
    """Half-depth of the projection box: `default`, shortened so the box ends before the next surface below the
    hit point that faces the same way (an inner wall would otherwise receive the decal too). Back faces are already
    skipped by the shader, so only same-facing hits count."""
    n = Vector(normal).normalized()
    try:
        ev = target.evaluated_get(bpy.context.evaluated_depsgraph_get())
    except Exception:
        return default
    mw = target.matrix_world
    mi = mw.inverted()
    nmat = mw.to_3x3().inverted().transposed()
    start = Vector(location)
    # start on the real surface: a point computed from the ideal shape (a cylinder's radius, say) floats a little
    # above the facets, and the surface itself would then be taken for an inner wall
    ok, sloc, _snrm, _i = ev.closest_point_on_mesh(mi @ start)
    if ok and (mw @ sloc - start).length < default:
        start = mw @ sloc
    travelled = max(eps, default * 1e-3)
    for _ in range(16):
        if travelled >= default:
            break
        o_l = mi @ (start - n * travelled)
        e_l = mi @ (start - n * default)
        d_l = e_l - o_l
        if d_l.length < 1e-12:
            break
        ok, loc, nrm, _i = ev.ray_cast(o_l, d_l.normalized(), distance=d_l.length)
        if not ok:
            break
        dist = (start - mw @ loc).dot(n)
        if (nmat @ nrm).normalized().dot(n) > 0.02:
            return max(min(default, dist * 0.9), 1e-4)
        travelled = max(dist, travelled) + max(eps, default * 1e-3)
    return default


def fit_box_depth(target, matrix, default=None):
    """Half-depth for a decal box (its world matrix): deep enough to reach the surface under the whole rectangle
    (a curved surface falls away from the decal plane towards the edges), and never into an inner wall (see
    fit_depth). default = the usual depth (half the decal's half-height)."""
    m3 = matrix.to_3x3()
    x, y, n = m3.col[0].copy(), m3.col[1].copy(), m3.col[2].normalized()
    c = matrix.translation.copy()
    if default is None:
        default = y.length * 0.5
    reach = max(x.length, y.length)
    need = 0.0
    try:
        ev = target.evaluated_get(bpy.context.evaluated_depsgraph_get())
    except Exception:
        return default
    mw = target.matrix_world
    mi = mw.inverted()
    nmat = mw.to_3x3().inverted().transposed()
    ok, sloc, _n, _i = ev.closest_point_on_mesh(mi @ c)
    if ok and (mw @ sloc - c).length < reach:
        c = mw @ sloc
    for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, 0), (1, 0), (0, -1), (0, 1)):
        p = c + x * (a * 0.97) + y * (b * 0.97)
        o_l, e_l = mi @ (p + n * reach), mi @ (p - n * reach)
        d_l = e_l - o_l
        if d_l.length < 1e-12:
            continue
        ok, loc, nrm, _i = ev.ray_cast(o_l, d_l.normalized(), distance=d_l.length)
        if ok and (nmat @ nrm).normalized().dot(n) > 0.02:
            need = max(need, abs((c - mw @ loc).dot(n)))
    return fit_depth(target, c, n, max(default, min(need, reach) * 1.15))


def _mine(nt, emp):
    """Every node of decal `emp` in node tree nt. Matched by the Texture Coordinate node's object pointer (and the
    frame around the decal's nodes), so renaming the Empty keeps the link; the name tag is a fallback and is
    refreshed here."""
    frames = {n.parent for n in nt.nodes
              if n.bl_idname == "ShaderNodeTexCoord" and n.object == emp and n.parent is not None}
    name = emp.name
    out = [n for n in nt.nodes if n in frames or n.parent in frames
           or (n.bl_idname == "ShaderNodeTexCoord" and n.object == emp) or (not frames and n.get(TAG) == name)]
    for n in out:
        if n.get(TAG) != name:
            n[TAG] = name
        if n.bl_idname == "NodeFrame":
            n.label = "Grit Decal: " + name
    return out


def _tag(n, emp):
    n[TAG] = emp.name
    return n


def _chip_mask(nt):
    for n in nt.nodes:
        if n.bl_idname == "ShaderNodeGroup" and n.node_tree and n.node_tree.name.startswith(sg.NG_EDGE_WEAR):
            s = sock(n.outputs, "Chip Mask")
            if s is not None:
                return s
    return None


def _weather_masks(nt):
    """Mask outputs of the weathering layers and the grime in a material (what 'Weather Through' reads)."""
    from .weathering import PREFIX
    out = []
    for n in nt.nodes:
        if n.bl_idname != "ShaderNodeGroup" or n.node_tree is None or n.mute:
            continue
        name = n.node_tree.name
        if name.startswith(sg.NG_EDGE_WEAR):
            out.append(sock(n.outputs, "Grime Mask"))
        elif name.startswith(PREFIX) and "Mask" in n.outputs:
            out.append(sock(n.outputs, "Mask"))
    return out


def _grit_bump(nt, bsdf):
    ninp = bsdf.inputs["Normal"]
    if ninp.is_linked and ninp.links[0].from_node.bl_idname == "ShaderNodeBump":
        return ninp.links[0].from_node
    return None


def add_decal_to_material(mat, emp, images, rect=(0.0, 0.0, 1.0, 1.0), opacity=1.0, roughness=0.45, metallic=0.0,
                          normal_strength=1.0, height_strength=1.0, wear_through=0.0, height_scale=0.004,
                          alpha_mode="ALPHA", tint=(1.0, 1.0, 1.0), tint_amount=0.0, color_mix=None, flip_u=False,
                          flip_v=False, enabled=True, weather_through=0.0, self_wear=0.0, scratches=0.0, fade=0.0,
                          wear_scale=1.0):
    """Insert the decal nodes for Empty emp at the end of mat's PBR chain. images: dict with any of 'color',
    'normal', 'height', 'roughness', 'alpha' (a separate mask). alpha_mode says where the decal is: ALPHA (the
    colour image's alpha), LUMA (white), LUMA_INV (black), MAP (the 'alpha' image), OPAQUE (the whole rectangle).
    Without a colour image the decal only adds its normal and height.
    Wear and tear on the decal (v0.7): wear_through = the edge-wear chips cut it; weather_through = the
    material's weathering layers and grime show through it; self_wear / scratches / fade = the decal's own flaking,
    scratches and bleaching, sized by wear_scale. Returns the 'Grit Decal Blend' node."""
    from .materials import add_height
    if not mat.node_tree:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf, _out = find_principled(mat)
    if bsdf is None:
        return None
    b = Builder(nt)
    k = sum(1 for n in nt.nodes if n.bl_idname == "ShaderNodeGroup" and n.node_tree
            and n.node_tree.name.startswith(NG_DECAL_BLEND))
    x0, y0 = bsdf.location[0] - 1300, bsdf.location[1] + 900 + 700 * k
    frame = _tag(nt.nodes.new("NodeFrame"), emp)
    frame.label = "Grit Decal: " + emp.name

    def node(*a, **kw):
        n = _tag(b.node(*a, **kw), emp)
        n.parent = frame
        return n
    tc = node("ShaderNodeTexCoord", loc=(x0, y0))
    tc.object = emp
    uvg = node("ShaderNodeGroup", loc=(x0 + 200, y0), label="Decal UV")
    uvg.node_tree = decal_uv_group()
    nt.links.new(sock(tc.outputs, "Object"), sock(uvg.inputs, "Vector"))
    ax = node("ShaderNodeCombineXYZ", loc=(x0, y0 - 220), label="Decal Axis (driven)")
    for i in range(3):
        fc = ax.inputs[i].driver_add("default_value")
        drv = fc.driver
        drv.type = "AVERAGE"            # no Python expression: works without auto-run scripts
        var = drv.variables.new()
        var.type = "SINGLE_PROP"
        var.targets[0].id_type = "OBJECT"
        var.targets[0].id = emp
        var.targets[0].data_path = f"matrix_world[2][{i}]"   # RNA matrices are column-major
    nt.links.new(ax.outputs[0], sock(uvg.inputs, "Axis"))
    u0, v0, u1, v1 = rect
    sock(uvg.inputs, "Rect Min").default_value = (u0, v0, 0.0)
    sock(uvg.inputs, "Rect Size").default_value = (u1 - u0, v1 - v0, 0.0)
    bl = node("ShaderNodeGroup", loc=(x0 + 700, y0), label="Decal Blend")
    bl.node_tree = decal_blend_group()
    for key in ("U", "V", "Mask"):
        nt.links.new(sock(uvg.outputs, key), sock(bl.inputs, key))

    def tex(img, i):
        t = node("ShaderNodeTexImage", loc=(x0 + 420, y0 - 260 * i))
        t.image = img
        t.extension = "CLIP"
        t.interpolation = "Linear"
        nt.links.new(sock(uvg.outputs, "UV"), t.inputs["Vector"])
        return t
    tcol = None
    if images.get("color"):
        tcol = tex(images["color"], 0)
        nt.links.new(tcol.outputs["Color"], sock(bl.inputs, "Decal Color"))
    if color_mix is None:
        color_mix = 1.0 if (tcol is not None or images.get("alpha")) else 0.0
    if images.get("alpha"):
        alpha_mode = "MAP"
    elif tcol is None or alpha_mode not in ("ALPHA", "LUMA", "LUMA_INV", "OPAQUE"):
        alpha_mode = "OPAQUE" if tcol is None else "ALPHA"
    if alpha_mode == "MAP":
        tal = tex(images["alpha"], 4)
        tal.label = "Decal Alpha Map"
        bw = node("ShaderNodeRGBToBW", loc=(x0 + 560, y0 - 1040))
        nt.links.new(tal.outputs["Color"], bw.inputs[0])
        nt.links.new(bw.outputs[0], sock(bl.inputs, "Decal Alpha"))
    elif alpha_mode == "ALPHA":
        nt.links.new(tcol.outputs["Alpha"], sock(bl.inputs, "Decal Alpha"))
    elif alpha_mode in ("LUMA", "LUMA_INV"):
        bw = node("ShaderNodeRGBToBW", loc=(x0 + 560, y0 - 130))
        nt.links.new(tcol.outputs["Color"], bw.inputs[0])
        src = bw.outputs[0]
        if alpha_mode == "LUMA_INV":
            inv = node("ShaderNodeMath", loc=(x0 + 560, y0 - 190), label="Decal Alpha Invert")
            inv.operation = "SUBTRACT"
            inv.inputs[0].default_value = 1.0
            nt.links.new(src, inv.inputs[1])
            src = inv.outputs[0]
        nt.links.new(src, sock(bl.inputs, "Decal Alpha"))
    else:
        sock(bl.inputs, "Decal Alpha").default_value = 1.0
    if images.get("normal"):
        nt.links.new(tex(images["normal"], 1).outputs["Color"], sock(bl.inputs, "Decal Normal"))
    if images.get("height"):
        nt.links.new(tex(images["height"], 2).outputs["Color"], sock(bl.inputs, "Decal Height"))
    if images.get("roughness"):
        nt.links.new(tex(images["roughness"], 3).outputs["Color"], sock(bl.inputs, "Decal Roughness"))
    else:
        sock(bl.inputs, "Decal Roughness").default_value = roughness
    sock(bl.inputs, "Decal Metallic").default_value = metallic
    sock(bl.inputs, "Opacity").default_value = opacity if enabled else 0.0
    sock(bl.inputs, "Tint").default_value = (tint[0], tint[1], tint[2], 1.0)
    sock(bl.inputs, "Tint Amount").default_value = tint_amount
    sock(bl.inputs, "Color Mix").default_value = color_mix
    sock(uvg.inputs, "Flip U").default_value = 1.0 if flip_u else 0.0
    sock(uvg.inputs, "Flip V").default_value = 1.0 if flip_v else 0.0
    sock(bl.inputs, "Normal Strength").default_value = normal_strength
    sock(bl.inputs, "Height Strength").default_value = height_strength
    sock(bl.inputs, "Wear Through").default_value = wear_through
    chip = _chip_mask(nt)
    if chip is not None:
        nt.links.new(chip, sock(bl.inputs, "Wear Mask"))
    weather = None                    # the strongest of the weathering layers and the grime, where they are
    for k, src in enumerate(_weather_masks(nt)):
        if weather is None:
            weather = src
        else:
            mx = node("ShaderNodeMath", loc=(x0 + 420 + 40 * k, y0 + 240), label="Decal Weather Mask")
            mx.operation = "MAXIMUM"
            mx.hide = True
            nt.links.new(weather, mx.inputs[0])
            nt.links.new(src, mx.inputs[1])
            weather = mx.outputs[0]
    if weather is not None:
        nt.links.new(weather, sock(bl.inputs, "Weather Mask"))
    own = node("ShaderNodeTexCoord", loc=(x0 + 200, y0 + 240), label="Decal Wear Space")
    nt.links.new(sock(own.outputs, "Object"), sock(bl.inputs, "Wear Vector"))
    for key, val in (("Weather Through", weather_through), ("Self Wear", self_wear), ("Scratches", scratches),
                     ("Fade", fade), ("Wear Scale", wear_scale)):
        sock(bl.inputs, key).default_value = val
    # PBR chain: read what feeds the BSDF now, write the blend result back
    for src, dst in (("Base Color", "Base Color"), ("Roughness", "Base Roughness"), ("Metallic", "Base Metallic")):
        v = source_of(bsdf.inputs[src])
        inp = sock(bl.inputs, dst)
        if isinstance(v, bpy.types.NodeSocket):
            nt.links.new(v, inp)
        else:
            inp.default_value = v if inp.type == "RGBA" or not isinstance(v, tuple) else v[0]
    for src, dst in (("Base Color", "Base Color"), ("Roughness", "Roughness"), ("Metallic", "Metallic")):
        nt.links.new(sock(bl.outputs, src), bsdf.inputs[dst])
    # height into the Grit Bump (creates it if missing), decal normal into the bump's Normal input
    hm = node("ShaderNodeMath", loc=(x0 + 950, y0 - 300), label="Decal Height Scale")
    hm.operation = "MULTIPLY"
    hm.inputs[1].default_value = height_scale / 0.02   # Grit Bump distance is 0.02
    nt.links.new(sock(bl.outputs, "Height"), hm.inputs[0])
    bump = add_height(nt, bsdf, hm.outputs[0])
    nin = bump.inputs["Normal"]
    if nin.is_linked:
        nt.links.new(nin.links[0].from_socket, sock(bl.inputs, "Base Normal"))
    nt.links.new(sock(bl.outputs, "Normal"), nin)
    bl["grit_decal_rect"] = list(rect)
    bl["grit_alpha_mode"] = alpha_mode
    bl["grit_height_scale"] = height_scale
    bl["grit_opacity"] = opacity
    return bl


def place_decal(target, location, normal, size=0.5, rotation=0.0, cell=0, atlas=None, images=None, rect=None,
                aspect=None, depth=None, materials="ALL", name=None, **blend):
    """Project a decal onto target (world-space location/normal). Library mode (default): cell = a decal library
    id (see decal_lib) or an index into the bundled atlas; `atlas` = path to another atlas json, with cell = index
    or name in it. Image mode: images = {'color': path or Image, 'normal': ..., 'height': ..., 'roughness': ...,
    'alpha': ...} with an optional rect (u0, v0, u1, v1). materials: 'ALL' slots or 'ACTIVE'. Extra keyword args go
    to add_decal_to_material (opacity, wear_through, alpha_mode, tint ...). Returns the decal Empty."""
    imgs = {}
    if images:
        for k, v in images.items():
            if v is None:
                continue
            imgs[k] = v if isinstance(v, bpy.types.Image) else _image(bpy.path.abspath(v), k != "color")
        rect = rect or (0.0, 0.0, 1.0, 1.0)
        main = imgs.get("color") or imgs.get("alpha") or next(iter(imgs.values()))
        aspect = aspect or decal_lib.rect_aspect(main, rect)
        label = name or os.path.splitext(main.name)[0]
        if blend.get("alpha_mode", "AUTO") == "AUTO":
            blend["alpha_mode"] = decal_lib.guess_alpha_mode(decal_lib.pixels(main)) if "color" in imgs else "OPAQUE"
    elif not atlas:
        got = decal_lib.resolve(decal_lib.get(cell))
        imgs = got["images"]
        rect = rect or got["rect"]
        aspect = aspect or got["aspect"]
        label = name or got["label"]
        blend.setdefault("alpha_mode", got["alpha_mode"])
        blend.setdefault("roughness", 0.5 if got["kind"] != "rune" else 0.3)
        blend.setdefault("metallic", 1.0 if got["kind"] == "rune" else 0.0)
    else:
        at = load_atlas(atlas)
        c = atlas_cell(cell, at)
        rect = rect or tuple(c["rect"])
        aspect = aspect or c.get("aspect", 1.0)
        d = at["dir"]
        for k, key in (("color", "albedo"), ("normal", "normal"), ("height", "height"), ("roughness", "roughness")):
            if at["maps"].get(key):
                imgs[k] = _image(os.path.join(d, at["maps"][key]), k != "color")
        label = name or c["name"]
        blend.setdefault("roughness", 0.5 if c.get("kind") != "rune" else 0.3)
        blend.setdefault("metallic", 1.0 if c.get("kind") == "rune" else 0.0)
    if not depth:
        depth = fit_box_depth(target, decal_matrix(location, normal, size, rotation, aspect), size * 0.25)
    emp = new_decal_empty(target, decal_matrix(location, normal, size, rotation, aspect, depth), "Grit Decal " + label)
    emp["grit_decal_rect"] = list(rect)
    if not target.material_slots:
        ensure_material(target)
    if materials == "ACTIVE":
        mats = [target.active_material]
    else:
        mats = []
        for s in target.material_slots:
            if s.material and s.material not in mats:
                mats.append(s.material)
    for m in mats:
        if m is not None:
            add_decal_to_material(m, emp, imgs, rect=rect, **blend)
    sync_settings(emp)
    try:
        bpy.context.view_layer.update()   # evaluate the axis drivers now (bakes right after placing)
    except Exception:
        pass
    return emp


def surface_at(target, world_point):
    """(location, normal) of the closest point of target's evaluated surface to world_point (world space)."""
    dg = bpy.context.evaluated_depsgraph_get()
    ev = target.evaluated_get(dg)
    mw = target.matrix_world
    ok, loc, nrm, _i = ev.closest_point_on_mesh(mw.inverted() @ Vector(world_point))
    if not ok:
        return mw.translation.copy(), Vector((0, 0, 1))
    return mw @ loc, (mw.to_3x3().inverted().transposed() @ nrm).normalized()


def selection_point(target):
    """Centre and average normal (world) of the selected faces (edit or object mode data); None if no selection."""
    import bmesh
    me = target.data
    if target.mode == "EDIT":
        bm = bmesh.from_edit_mesh(me)
        faces = [f for f in bm.faces if f.select]
        if not faces:
            return None
        c = sum((f.calc_center_median() * f.calc_area() for f in faces), Vector()) / max(sum(f.calc_area() for f in faces), 1e-12)
        n = sum((f.normal * f.calc_area() for f in faces), Vector())
    else:
        faces = [p for p in me.polygons if p.select]
        if not faces:
            return None
        c = sum((p.center * p.area for p in faces), Vector()) / max(sum(p.area for p in faces), 1e-12)
        n = sum((p.normal * p.area for p in faces), Vector())
    mw = target.matrix_world
    return mw @ c, (mw.to_3x3().inverted().transposed() @ n).normalized()


def top_point(target):
    """A point on the side of target facing +Z through its bounding-box centre (a reasonable default spot)."""
    mw = target.matrix_world
    bb = [mw @ Vector(c) for c in target.bound_box]
    cen = sum(bb, Vector()) / 8.0
    top = max(v.z for v in bb)
    return surface_at(target, Vector((cen.x, cen.y, top + 1.0)))


def place_at(target, where="CURSOR", **kw):
    """Non-modal placement (works in background mode): where = CURSOR (closest surface point to the 3D cursor),
    SELECTION (selected faces) or CENTER (top of the bounding box)."""
    hit = None
    if where == "SELECTION":
        hit = selection_point(target)
    elif where == "CURSOR":
        hit = surface_at(target, bpy.context.scene.cursor.location)
    if hit is None:
        hit = top_point(target)
    return place_decal(target, hit[0], hit[1], **kw)


def decals_of(target):
    return [o for o in bpy.data.objects if is_decal(o) and decal_target(o) == target]


def remove_decal(emp, delete_empty=True):
    """Undo a decal: relink every consumer of its blend outputs to the blend's base inputs, drop its nodes."""
    for mat in bpy.data.materials:
        nt = mat.node_tree
        if not nt:
            continue
        mine = _mine(nt, emp)
        if not mine:
            continue
        for bl in [n for n in mine if n.bl_idname == "ShaderNodeGroup" and n.node_tree
                   and n.node_tree.name.startswith(NG_DECAL_BLEND)]:
            pairs = {"Base Color": "Base Color", "Roughness": "Base Roughness", "Metallic": "Base Metallic",
                     "Normal": "Base Normal"}
            for out_name, in_name in pairs.items():
                out, inp = sock(bl.outputs, out_name), sock(bl.inputs, in_name)
                for link in list(out.links):
                    to = link.to_socket
                    nt.links.remove(link)
                    if inp.is_linked:
                        nt.links.new(inp.links[0].from_socket, to)
                    elif out_name != "Normal":
                        v = inp.default_value
                        try:
                            to.default_value = v if to.type == inp.type else v
                        except Exception:
                            pass
        # height: collapse the 'Grit Height Sum' node the decal height was added through
        for n in mine:
            if n.bl_idname != "ShaderNodeMath":
                continue
            for link in list(n.outputs[0].links):
                add = link.to_node
                if add.bl_idname == "ShaderNodeMath" and add.label == "Grit Height Sum" and not add.get(TAG):
                    other = add.inputs[1] if link.to_socket == add.inputs[0] else add.inputs[0]
                    if other.is_linked:
                        src = other.links[0].from_socket
                        for ol in list(add.outputs[0].links):
                            nt.links.new(src, ol.to_socket)
                        nt.nodes.remove(add)
        for n in mine:
            if n.bl_idname == "ShaderNodeCombineXYZ":
                for i in range(3):
                    try:
                        n.inputs[i].driver_remove("default_value")
                    except Exception:
                        pass
        frames = [n for n in mine if n.bl_idname == "NodeFrame"]
        for n in [n for n in mine if n.bl_idname != "NodeFrame"]:
            nt.nodes.remove(n)
        for n in frames:
            nt.nodes.remove(n)
    if delete_empty and emp.name in bpy.data.objects:
        bpy.data.objects.remove(emp, do_unlink=True)


_PARAM_SOCKETS = {"opacity": "Opacity", "wear_through": "Wear Through", "normal_strength": "Normal Strength",
                  "height_strength": "Height Strength", "roughness": "Decal Roughness", "metallic": "Decal Metallic",
                  "tint_amount": "Tint Amount", "color_mix": "Color Mix", "weather_through": "Weather Through",
                  "self_wear": "Self Wear", "scratches": "Scratches", "fade": "Fade", "wear_scale": "Wear Scale"}


def _blend_nodes(emp):
    for mat in bpy.data.materials:
        if not mat.node_tree:
            continue
        for n in _mine(mat.node_tree, emp):
            if n.bl_idname == "ShaderNodeGroup" and n.node_tree and n.node_tree.name.startswith(NG_DECAL_BLEND):
                yield mat, n


def _uv_nodes(emp):
    for mat in bpy.data.materials:
        if not mat.node_tree:
            continue
        for n in _mine(mat.node_tree, emp):
            if n.bl_idname == "ShaderNodeGroup" and n.node_tree and n.node_tree.name.startswith(NG_DECAL_UV):
                yield mat, n


def get_decal_params(emp):
    """Blend settings of a decal, read from its nodes (the first material it is projected on)."""
    for _mat, n in _blend_nodes(emp):
        out = {k: sock(n.inputs, v).default_value for k, v in _PARAM_SOCKETS.items()}
        out["tint"] = tuple(sock(n.inputs, "Tint").default_value)[:3]
        out["enabled"] = out["opacity"] > 0.0 or n.get("grit_opacity", 1.0) <= 0.0
        if not out["enabled"]:
            out["opacity"] = n.get("grit_opacity", 1.0)
        for _m, u in _uv_nodes(emp):
            out["flip_u"] = sock(u.inputs, "Flip U").default_value > 0.5
            out["flip_v"] = sock(u.inputs, "Flip V").default_value > 0.5
            break
        return out
    return {}


def set_decal_param(emp, **params):
    """Change settings of a decal in every material it is projected on: opacity, wear_through, normal_strength,
    height_strength, roughness, metallic, tint (r, g, b), tint_amount, color_mix, flip_u, flip_v, enabled."""
    st = getattr(emp, "grit_decal", None)
    if st is not None:                       # the panel sliders are the same values
        global _syncing
        _syncing = True
        try:
            for k, v in params.items():
                if hasattr(st, k):
                    setattr(st, k, v)
        finally:
            _syncing = False
    cur = get_decal_params(emp)
    cur.update(params)
    for _mat, n in _blend_nodes(emp):
        for k, name in _PARAM_SOCKETS.items():
            sk = sock(n.inputs, name)
            if k == "opacity":
                n["grit_opacity"] = cur["opacity"]
                sk.default_value = cur["opacity"] if cur.get("enabled", True) else 0.0
            elif k in cur and not sk.is_linked:
                sk.default_value = cur[k]
        if "tint" in cur:
            t = cur["tint"]
            sock(n.inputs, "Tint").default_value = (t[0], t[1], t[2], 1.0)
    for _mat, u in _uv_nodes(emp):
        sock(u.inputs, "Flip U").default_value = 1.0 if cur.get("flip_u") else 0.0
        sock(u.inputs, "Flip V").default_value = 1.0 if cur.get("flip_v") else 0.0


# ------------------------------------------------------------------------------------------------ live settings
_syncing = False
SETTING_KEYS = ("enabled", "opacity", "wear_through", "normal_strength", "height_strength", "roughness", "metallic",
                "tint", "tint_amount", "color_mix", "flip_u", "flip_v", "weather_through", "self_wear", "scratches",
                "fade", "wear_scale")


def _settings_update(self, context):
    if not _syncing:
        emp = self.id_data
        set_decal_param(emp, **{k: (tuple(getattr(self, k)) if k == "tint" else getattr(self, k))
                                for k in SETTING_KEYS})


class GRIT_DecalSettings(bpy.types.PropertyGroup):
    """Per-decal settings, stored on the decal Empty. Changing one updates the decal in every material."""
    _f = dict(update=_settings_update, options=set())
    enabled: bpy.props.BoolProperty(name="Visible", default=True, description="Show or hide this decal", **_f)
    opacity: bpy.props.FloatProperty(name="Opacity", default=1.0, min=0.0, max=1.0, subtype="FACTOR", **_f)
    wear_through: bpy.props.FloatProperty(
        name="Wear Through", default=0.0, min=0.0, max=1.0, subtype="FACTOR",
        description="0: the decal stays pristine on top of the wear; 1: edge-wear chips cut it", **_f)
    weather_through: bpy.props.FloatProperty(
        name="Weather Through", default=0.0, min=0.0, max=1.0, subtype="FACTOR",
        description="Rust, dirt, grime and the other weathering layers of the material show through the decal "
                    "where they are", **_f)
    self_wear: bpy.props.FloatProperty(
        name="Flaking", default=0.0, min=0.0, max=1.0, subtype="FACTOR",
        description="The decal itself flakes off in patches, whatever the material under it does", **_f)
    scratches: bpy.props.FloatProperty(name="Scratches", default=0.0, min=0.0, max=1.0, subtype="FACTOR",
                                       description="Thin scratches through the decal", **_f)
    fade: bpy.props.FloatProperty(name="Fade", default=0.0, min=0.0, max=1.0, subtype="FACTOR",
                                  description="Sun-bleached: paler, greyer and a little transparent", **_f)
    wear_scale: bpy.props.FloatProperty(name="Wear Scale", default=1.0, min=0.05, max=50.0,
                                        description="Size of the flakes and scratches (larger = finer)", **_f)
    normal_strength: bpy.props.FloatProperty(name="Normal Strength", default=1.0, min=0.0, max=4.0, **_f)
    height_strength: bpy.props.FloatProperty(name="Height Strength", default=1.0, min=0.0, max=10.0, **_f)
    roughness: bpy.props.FloatProperty(name="Roughness", default=0.45, min=0.0, max=1.0, subtype="FACTOR",
                                       description="Ignored when the decal has a roughness map", **_f)
    metallic: bpy.props.FloatProperty(name="Metallic", default=0.0, min=0.0, max=1.0, subtype="FACTOR", **_f)
    tint: bpy.props.FloatVectorProperty(name="Tint", size=3, subtype="COLOR", default=(1.0, 1.0, 1.0), min=0.0,
                                        max=1.0, **_f)
    tint_amount: bpy.props.FloatProperty(
        name="Tint Amount", default=0.0, min=0.0, max=1.0, subtype="FACTOR",
        description="0: the image's own colours; 1: the whole decal in the tint colour (stencils, masks)", **_f)
    color_mix: bpy.props.FloatProperty(
        name="Color Mix", default=1.0, min=0.0, max=1.0, subtype="FACTOR",
        description="How much colour, roughness and metallic the decal adds. 0: only its normal and height", **_f)
    flip_u: bpy.props.BoolProperty(name="Flip X", default=False, description="Mirror left to right", **_f)
    flip_v: bpy.props.BoolProperty(name="Flip Y", default=False, description="Mirror top to bottom", **_f)
    del _f


def sync_settings(emp):
    """Copy a decal's node values into its settings (after it was built or rebuilt)."""
    st = getattr(emp, "grit_decal", None)
    if st is None:
        return
    global _syncing
    _syncing = True
    try:
        for k, v in get_decal_params(emp).items():
            if hasattr(st, k):
                setattr(st, k, v)
    finally:
        _syncing = False


# ------------------------------------------------------------------------------------------------ decal tools
_ROLE_SOCKETS = {"color": "Decal Color", "normal": "Decal Normal", "height": "Decal Height",
                 "roughness": "Decal Roughness"}


def read_state(emp):
    """Everything needed to build a decal's nodes again: {'materials', 'images', 'rect', 'alpha_mode',
    'height_scale', 'params'}. Read from the nodes, so hand-made changes to the images survive. None if the Empty
    has no decal nodes."""
    mats, first = [], None
    for mat, bl in _blend_nodes(emp):
        if mat not in mats:
            mats.append(mat)
        if first is None:
            first = (mat, bl)
    if first is None:
        return None
    mat, bl = first
    images = {}
    for role, name in _ROLE_SOCKETS.items():
        inp = sock(bl.inputs, name)
        if inp.is_linked and inp.links[0].from_node.bl_idname == "ShaderNodeTexImage":
            images[role] = inp.links[0].from_node.image
    for n in _mine(mat.node_tree, emp):
        if n.bl_idname == "ShaderNodeTexImage" and n.label == "Decal Alpha Map" and n.image:
            images["alpha"] = n.image
    return {"materials": mats, "images": {k: v for k, v in images.items() if v is not None},
            "rect": tuple(bl.get("grit_decal_rect", (0.0, 0.0, 1.0, 1.0))),
            "alpha_mode": bl.get("grit_alpha_mode", "ALPHA"), "height_scale": bl.get("grit_height_scale", 0.004),
            "params": get_decal_params(emp)}


def rebuild(emp, state, materials=None):
    """Build a decal's nodes from a state (see read_state). Existing nodes of the decal are removed first, so the
    decal ends up on top of every other decal."""
    remove_decal(emp, delete_empty=False)
    for m in (materials or state["materials"]):
        add_decal_to_material(m, emp, state["images"], rect=state["rect"], alpha_mode=state["alpha_mode"],
                              height_scale=state["height_scale"], **state["params"])
    emp["grit_decal_rect"] = list(state["rect"])
    sync_settings(emp)
    return emp


def _owner(node):
    """The decal Empty a decal node belongs to (through the frame around the decal's nodes)."""
    frame = node.parent
    for n in node.id_data.nodes:
        if n.bl_idname == "ShaderNodeTexCoord" and n.object is not None and (n.parent == frame if frame else n == node):
            if is_decal(n.object):
                return n.object
    return None


def stack_order(target):
    """The target's decals from bottom to top (the last one covers the others where they overlap)."""
    mine = decals_of(target)
    order = []
    for slot in target.material_slots:
        mat = slot.material
        if mat is None or not mat.node_tree:
            continue
        bsdf, _out = find_principled(mat)
        if bsdf is None:
            continue
        found, seen, todo = [], set(), [bsdf.inputs["Base Color"]]
        while todo:                                   # upstream from the BSDF: the first blend met is the top one
            inp = todo.pop()
            if not inp.is_linked:
                continue
            n = inp.links[0].from_node
            if n.as_pointer() in seen:
                continue
            seen.add(n.as_pointer())
            if n.bl_idname == "ShaderNodeGroup" and n.node_tree and n.node_tree.name.startswith(NG_DECAL_BLEND):
                found.append(n)
                todo.append(sock(n.inputs, "Base Color"))
            else:
                todo.extend(reversed([i for i in n.inputs if i.is_linked]))
        for n in reversed(found):
            e = _owner(n)
            if e is not None and e in mine and e not in order:
                order.append(e)
    return order + [e for e in mine if e not in order]


def restack(target, order, states=None):
    """Rebuild the target's decals in `order` (bottom to top). states: optional {Empty: state} overrides.
    Decals end up above weathering layers that were added after them."""
    states = dict(states or {})
    current = stack_order(target)
    for e in current:
        states.setdefault(e, read_state(e))
    for e in reversed(current):
        remove_decal(e, delete_empty=False)
    for e in order:
        if states.get(e):
            rebuild(e, states[e])
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass


def move_in_stack(emp, direction):
    """direction: UP, DOWN, FRONT, BACK. Returns the new position (0 = bottom)."""
    target = decal_target(emp)
    order = stack_order(target)
    i = order.index(emp)
    j = {"UP": min(i + 1, len(order) - 1), "DOWN": max(i - 1, 0), "FRONT": len(order) - 1, "BACK": 0}[direction]
    if j != i:
        order.insert(j, order.pop(i))
        restack(target, order)
    return j


def rotate_decal(emp, angle):
    """Turn the decal about its projection axis; the rectangle keeps its width and height."""
    loc, rot, scale = emp.matrix_world.decompose()
    m = Matrix.Translation(loc) @ (rot.to_matrix() @ Matrix.Rotation(angle, 3, "Z")).to_4x4()
    emp.matrix_world = m @ Matrix.Diagonal((scale.x, scale.y, scale.z, 1.0))


def snap_to_surface(emp, refit_depth=True):
    """Move the decal onto the closest point of its target and align it with the surface there. Size and the
    rotation about the projection axis are kept. Use it after moving the Empty by hand or editing the mesh."""
    target = decal_target(emp)
    if target is None or target.type != "MESH":
        return False
    mw = emp.matrix_world
    loc, n = surface_at(target, mw.translation)
    sx, sy, sz = mw.to_scale()
    x_old = mw.to_3x3().col[0].normalized()
    x = x_old - n * x_old.dot(n)
    if x.length < 1e-6:
        x = (mw.to_3x3().col[1].normalized()).cross(n)
    x.normalize()
    y = n.cross(x).normalized()
    m = Matrix((x, y, n)).transposed().to_4x4()
    m.translation = loc
    if refit_depth:
        sz = fit_box_depth(target, m @ Matrix.Diagonal((sx, sy, 1.0, 1.0)), sy * 0.5)
    emp.matrix_world = m @ Matrix.Diagonal((sx, sy, max(sz, 1e-4), 1.0))
    return True


def duplicate_decal(emp, offset=True):
    """A copy of the decal with the same image and settings, placed next to it on the surface."""
    state = read_state(emp)
    new = emp.copy()
    for c in (emp.users_collection or [bpy.context.scene.collection]):
        c.objects.link(new)
    if offset:
        mw = emp.matrix_world.copy()
        mw.translation = mw.translation + mw.to_3x3().col[0] * 2.1
        new.matrix_world = mw
        bpy.context.view_layer.update()
        snap_to_surface(new)
    if state:
        for m in state["materials"]:
            add_decal_to_material(m, new, state["images"], rect=state["rect"], alpha_mode=state["alpha_mode"],
                                  height_scale=state["height_scale"], **state["params"])
        sync_settings(new)
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass
    return new


def replace_source(emp, key=None, images=None, rect=None, alpha_mode=None, keep_size="HEIGHT"):
    """Swap the image of an existing decal: key = a decal library id, or images = {'color': Image ...}. Placement,
    settings and the position in the stack stay; the rectangle takes the new image's proportions."""
    state = read_state(emp)
    if state is None:
        return False
    if images is None:
        got = decal_lib.resolve(decal_lib.get(key))
        images, rect, alpha_mode, aspect = got["images"], rect or got["rect"], alpha_mode or got["alpha_mode"], \
            got["aspect"]
        emp.name = "Grit Decal " + got["label"]
    else:
        rect = rect or (0.0, 0.0, 1.0, 1.0)
        main = images.get("color") or images.get("alpha") or next(iter(images.values()))
        aspect = decal_lib.rect_aspect(main, rect)
        alpha_mode = alpha_mode or ("OPAQUE" if "color" not in images else
                                    decal_lib.guess_alpha_mode(decal_lib.pixels(main)))
    params = dict(state["params"])
    had_color, has_color = "color" in state["images"], "color" in images or "alpha" in images
    if had_color != has_color:
        params["color_mix"] = 1.0 if has_color else 0.0
    state.update(images=images, rect=tuple(rect), alpha_mode=alpha_mode, params=params)
    loc, rot, scale = emp.matrix_world.decompose()
    if keep_size == "HEIGHT":
        scale.x = scale.y * aspect
    else:
        scale.y = scale.x / max(aspect, 1e-9)
    emp.matrix_world = Matrix.Translation(loc) @ rot.to_matrix().to_4x4() @ Matrix.Diagonal((*scale, 1.0))
    target = decal_target(emp)
    restack(target, stack_order(target), {emp: state})
    return True
