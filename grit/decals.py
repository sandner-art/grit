# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.3 projected decals.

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

NG_DECAL_UV = "Grit Decal UV"
NG_DECAL_BLEND = "Grit Decal Blend"
TAG = "grit_decal"
F, C, V = "NodeSocketFloat", "NodeSocketColor", "NodeSocketVector"
ATLAS_DIR = os.path.join(os.path.dirname(__file__), "textures", "decals")
ATLAS_JSON = os.path.join(ATLAS_DIR, "grit_decal_atlas.json")


# ------------------------------------------------------------------------------------------------ atlas
_atlas_cache = {}


def load_atlas(path=ATLAS_JSON):
    """Atlas description: {'maps': {albedo, normal, height}, 'cells': [{name, rect [u0 v0 u1 v1], aspect}], 'dir'}."""
    if path not in _atlas_cache:
        with open(path) as f:
            data = json.load(f)
        data["dir"] = os.path.dirname(path)
        _atlas_cache[path] = data
    return _atlas_cache[path]


def atlas_cell(index_or_name, atlas=None):
    atlas = atlas or load_atlas()
    cells = atlas["cells"]
    if isinstance(index_or_name, str):
        for c in cells:
            if c["name"] == index_or_name:
                return c
        raise KeyError(index_or_name)
    return cells[int(index_or_name) % len(cells)]


_CELL_ITEMS = []


def cell_items(self=None, context=None):
    """Enum items for the bundled atlas cells (cached: Blender needs the strings to stay referenced)."""
    if not _CELL_ITEMS:
        try:
            _CELL_ITEMS.extend((c["name"], c["name"].replace("_", " ").title(), f"Atlas cell {i}", i)
                               for i, c in enumerate(load_atlas()["cells"]))
        except Exception:
            _CELL_ITEMS.append(("NONE", "No atlas", "", 0))
    return _CELL_ITEMS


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
    for n, t in (("UV", V), ("U", F), ("V", F), ("Mask", F)):
        b.add_output(n, t)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)
    px, py, pz = b.sep_xyz(I("Vector"))
    u = b.math("MULTIPLY_ADD", px, 0.5, 0.5)
    v = b.math("MULTIPLY_ADD", py, 0.5, 0.5)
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
    col = b.mix(a, I("Base Color"), I("Decal Color"))
    rough = b.lerp(a, I("Base Roughness"), I("Decal Roughness"))
    metal = b.lerp(a, I("Base Metallic"), I("Decal Metallic"))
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


def _grit_bump(nt, bsdf):
    ninp = bsdf.inputs["Normal"]
    if ninp.is_linked and ninp.links[0].from_node.bl_idname == "ShaderNodeBump":
        return ninp.links[0].from_node
    return None


def add_decal_to_material(mat, emp, images, rect=(0.0, 0.0, 1.0, 1.0), opacity=1.0, roughness=0.45, metallic=0.0,
                          normal_strength=1.0, height_strength=1.0, wear_through=0.0, height_scale=0.004):
    """Insert the decal nodes for Empty emp at the end of mat's PBR chain. images: dict with 'color' (RGBA, alpha =
    mask) and optional 'normal', 'height', 'roughness'. Returns the 'Grit Decal Blend' node."""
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
    tcol = tex(images["color"], 0)
    nt.links.new(tcol.outputs["Color"], sock(bl.inputs, "Decal Color"))
    nt.links.new(tcol.outputs["Alpha"], sock(bl.inputs, "Decal Alpha"))
    if images.get("normal"):
        nt.links.new(tex(images["normal"], 1).outputs["Color"], sock(bl.inputs, "Decal Normal"))
    if images.get("height"):
        nt.links.new(tex(images["height"], 2).outputs["Color"], sock(bl.inputs, "Decal Height"))
    if images.get("roughness"):
        nt.links.new(tex(images["roughness"], 3).outputs["Color"], sock(bl.inputs, "Decal Roughness"))
    else:
        sock(bl.inputs, "Decal Roughness").default_value = roughness
    sock(bl.inputs, "Decal Metallic").default_value = metallic
    sock(bl.inputs, "Opacity").default_value = opacity
    sock(bl.inputs, "Normal Strength").default_value = normal_strength
    sock(bl.inputs, "Height Strength").default_value = height_strength
    sock(bl.inputs, "Wear Through").default_value = wear_through
    chip = _chip_mask(nt)
    if chip is not None:
        nt.links.new(chip, sock(bl.inputs, "Wear Mask"))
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
    return bl


def place_decal(target, location, normal, size=0.5, rotation=0.0, cell=0, atlas=None, images=None, rect=None,
                aspect=None, depth=None, materials="ALL", name=None, **blend):
    """Project a decal onto target (world-space location/normal). Atlas mode (default): cell = index or name of
    the bundled atlas (or `atlas` = path to another atlas json). Image mode: images = {'color': path or Image,
    'normal': ..., 'height': ..., 'roughness': ...} with an optional rect (u0, v0, u1, v1). materials: 'ALL' slots or
    'ACTIVE'. Extra keyword args go to add_decal_to_material (opacity, wear_through, normal_strength ...).
    Returns the decal Empty."""
    imgs = {}
    if images:
        for k, v in images.items():
            if v is None:
                continue
            imgs[k] = v if isinstance(v, bpy.types.Image) else _image(bpy.path.abspath(v), k != "color")
        rect = rect or (0.0, 0.0, 1.0, 1.0)
        aspect = aspect or (imgs["color"].size[0] * (rect[2] - rect[0]) /
                            max(1, imgs["color"].size[1] * (rect[3] - rect[1])) if imgs["color"].size[1] else 1.0)
        label = name or os.path.splitext(imgs["color"].name)[0]
    else:
        at = load_atlas(atlas) if atlas else load_atlas()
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
        depth = fit_depth(target, location, normal, size * 0.25)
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
                  "height_strength": "Height Strength", "roughness": "Decal Roughness", "metallic": "Decal Metallic"}


def _blend_nodes(emp):
    for mat in bpy.data.materials:
        if not mat.node_tree:
            continue
        for n in _mine(mat.node_tree, emp):
            if n.bl_idname == "ShaderNodeGroup" and n.node_tree and n.node_tree.name.startswith(NG_DECAL_BLEND):
                yield mat, n


def get_decal_params(emp):
    for _mat, n in _blend_nodes(emp):
        return {k: sock(n.inputs, v).default_value for k, v in _PARAM_SOCKETS.items()}
    return {}


def set_decal_param(emp, **params):
    """Change blend settings (opacity, wear_through, normal_strength, height_strength, roughness, metallic) of a
    decal in every material it is projected on."""
    for _mat, n in _blend_nodes(emp):
        for k, v in params.items():
            s = sock(n.inputs, _PARAM_SOCKETS.get(k, k))
            if s is not None and not s.is_linked:
                s.default_value = v
