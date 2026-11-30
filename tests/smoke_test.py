# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless smoke test: registers the add-on and drives every feature once.

    blender -b --factory-startup --python tests/smoke_test.py
    python tests/smoke_test.py            # with the `bpy` module from PyPI

The add-on is loaded straight from the repository root (the folder with blender_manifest.toml), whatever that
folder is called. Options after `--`:  --path DIR (another add-on folder)  --only NAME (run matching checks).
Exit code 1 if any check fails.
"""
import argparse
import importlib
import importlib.util
import os
import sys
import tempfile
import traceback

import bpy

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else (sys.argv[1:] if "bpy" in sys.modules and not bpy.app.binary_path else [])
ap = argparse.ArgumentParser()
ap.add_argument("--module", default="grit")
ap.add_argument("--path", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ap.add_argument("--only", default="")
args, _ = ap.parse_known_args(argv)
_root = os.path.abspath(args.path)
_spec = importlib.util.spec_from_file_location(args.module, os.path.join(_root, "__init__.py"),
                                               submodule_search_locations=[_root])
mod = importlib.util.module_from_spec(_spec)
sys.modules[args.module] = mod
_spec.loader.exec_module(mod)
OPS = lambda: getattr(bpy.ops, args.module)
OUT = tempfile.mkdtemp(prefix="grit_smoke_")
RESULTS = []


def check(fn):
    if args.only and args.only not in fn.__name__:
        return fn
    reset()
    try:
        fn()
        RESULTS.append((fn.__name__, None))
        print("PASS", fn.__name__, flush=True)
    except Exception:
        RESULTS.append((fn.__name__, traceback.format_exc()))
        print("FAIL", fn.__name__, "\n" + traceback.format_exc(), flush=True)
    return fn


def reset():
    for coll in (bpy.data.objects, bpy.data.meshes, bpy.data.curves, bpy.data.materials):
        for d in list(coll):
            coll.remove(d)


def cube(name="Cube", size=2.0, loc=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=size, location=loc)
    o = bpy.context.active_object
    o.name = name
    return o


def settings():
    return getattr(bpy.context.scene, args.module)


def assert_links_valid():
    bad = []
    for owner in list(bpy.data.materials) + list(bpy.data.node_groups):
        nt = owner.node_tree if isinstance(owner, bpy.types.Material) else owner
        if nt is None:
            continue
        bad += [f"{owner.name}: {l.from_node.name} -> {l.to_node.name}" for l in nt.links if not l.is_valid]
    assert not bad, f"invalid node links: {bad[:5]}"


def decal_nodes(emp_or_name):
    """Material nodes that sample the decal Empty (pointer based, so it also works after a rename)."""
    out = []
    for m in bpy.data.materials:
        if m.node_tree:
            out += [n for n in m.node_tree.nodes if n.bl_idname == "ShaderNodeTexCoord" and n.object is not None
                    and (n.object == emp_or_name or n.object.name == emp_or_name)]
    return out


mod.register()


@check
def groups_build():
    assert OPS().rebuild_groups() == {"FINISHED"}
    assert len(bpy.data.node_groups) > 10
    assert_links_valid()


@check
def presets_all():
    for key in mod.materials.PRESETS:
        o = cube(key)
        mat = mod.materials.apply_hard_surface(o, key)
        assert mat is not None and o.active_material == mat, key
    bpy.context.view_layer.update()
    assert_links_valid()


@check
def preset_all_materials_roles():
    o = cube()
    for name, col, metal in (("Hull Paint", (0.1, 0.2, 0.3, 1), 0.0), ("Steel Trim", (0.6, 0.6, 0.6, 1), 1.0),
                             ("Light Grey Paint", (0.7, 0.7, 0.7, 1), 0.0), ("Value Coat", (0.3, 0.1, 0.1, 1), 0.0)):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        b = next(n for n in m.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
        b.inputs["Base Color"].default_value = col
        b.inputs["Metallic"].default_value = metal
        o.data.materials.append(m)
    roles = mod.materials.apply_to_all_materials(o, "SCIFI_HULL")
    assert roles["Hull Paint"] == "PAINT" and roles["Steel Trim"] == "METAL", roles
    assert roles["Light Grey Paint"] == "PAINT", f"'light' inside a paint name must not disable edge wear: {roles}"
    assert roles["Value Coat"] == "PAINT", f"'alu' inside 'Value' must not mean metal: {roles}"
    assert_links_valid()


@check
def base_materials_all():
    for key in mod.base_materials.BASES:
        o = cube(key)
        assert mod.base_materials.apply_base_material(o, key) is not None, key
    assert_links_valid()


@check
def weathering_all():
    o = cube()
    mod.materials.ensure_material(o)
    for key in mod.weathering.KINDS:
        mod.materials.add_weathering(o, key, amount=0.5)
    mod.materials.ensure_edge_sources(o, streaks=True)
    bpy.context.view_layer.update()
    assert_links_valid()


@check
def layers_and_geometry_ops():
    o = cube()
    ops = OPS()
    for name in ("add_edge_wear", "add_panels", "add_imperfection", "add_engraving", "add_edge_distance",
                 "add_streaks", "add_panel_cells", "add_greebles", "add_erode"):
        assert getattr(ops, name)() == {"FINISHED"}, name
    bpy.context.view_layer.update()
    ev = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
    assert len(ev.data.polygons) > 6
    assert_links_valid()


@check
def decal_add_edit_remove():
    o = cube()
    mod.materials.apply_hard_surface(o, "SCIFI_HULL")
    emp = mod.decals.place_at(o, "CENTER", cell=0, size=0.5)
    assert emp.parent == o and decal_nodes(emp)
    mod.decals.set_decal_param(emp, opacity=0.5)
    assert abs(mod.decals.get_decal_params(emp)["opacity"] - 0.5) < 1e-6
    n_before = len(o.active_material.node_tree.nodes)
    mod.decals.remove_decal(emp)
    assert not decal_nodes("x") and len(o.active_material.node_tree.nodes) < n_before
    assert_links_valid()


@check
def decal_survives_renames():
    o = cube()
    mod.materials.apply_hard_surface(o, "SCIFI_HULL")
    emp = mod.decals.place_at(o, "CENTER", cell=1, size=0.5)
    emp.name = "My Renamed Decal"
    o.name = "Renamed Hull"
    assert mod.decals.decals_of(o) == [emp], "decals_of must find the decal after both renames"
    mod.decals.set_decal_param(emp, opacity=0.25)
    assert abs(mod.decals.get_decal_params(emp).get("opacity", -1) - 0.25) < 1e-6, "edit after rename"
    mod.decals.remove_decal(emp)
    assert not decal_nodes("My Renamed Decal"), "remove after rename must drop the decal nodes"
    assert_links_valid()


@check
def decal_depth_stops_before_inner_wall():
    import bmesh
    # an outer plate at z=0 and a second, same-facing wall 0.02 below it (one object)
    me = bpy.data.meshes.new("Plates")
    bm = bmesh.new()
    for z in (0.0, -0.02):
        vs = [bm.verts.new((x, y, z)) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        bm.faces.new(vs)
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("Plates", me)
    bpy.context.scene.collection.objects.link(o)
    bpy.context.view_layer.objects.active = o
    bpy.context.view_layer.update()
    emp = mod.decals.place_decal(o, (0, 0, 0), (0, 0, 1), size=0.5, cell=0)
    depth = emp.matrix_world.to_scale().z
    assert depth < 0.02, f"projection box reaches {depth:.4f} below the surface; the inner wall is at 0.02"
    emp2 = mod.decals.place_decal(cube("Solid"), (0, 0, 1), (0, 0, 1), size=0.5, cell=0)
    assert abs(emp2.matrix_world.to_scale().z - 0.125) < 1e-4, "no inner wall: default depth (size / 4)"


@check
def bundled_images_are_packed():
    o = cube()
    mod.materials.apply_hard_surface(o, "RUSTED_INDUSTRIAL")
    mod.base_materials.apply_base_material(cube("C2"), "CARBON_FIBRE" if "CARBON_FIBRE" in mod.base_materials.BASES
                                           else list(mod.base_materials.BASES)[0])
    mod.decals.place_at(o, "CENTER", cell=0)
    root = os.path.dirname(os.path.abspath(mod.__file__))
    used = [i for i in bpy.data.images if i.filepath and os.path.abspath(bpy.path.abspath(i.filepath)).startswith(root)]
    assert used, "expected bundled images in use"
    loose = [i.name for i in used if i.packed_file is None]
    assert not loose, f"bundled images linked by absolute path, not packed: {loose}"


@check
def bake_all_maps():
    o = cube()
    mod.materials.apply_hard_surface(o, "SCIFI_HULL")
    mod.decals.place_at(o, "CENTER", cell=0)
    s = settings()
    s.bake_output = os.path.join(OUT, "bake") + os.sep
    s.bake_resolution = "256"
    s.bake_samples = 1
    s.bake_emission = True
    s.bake_directx_normal = True
    s.bake_make_material = True
    bake = bpy.context.scene.render.bake
    before = (bpy.context.scene.render.engine, bake.margin, bake.use_clear, bake.target)
    bpy.context.view_layer.objects.active = o
    o.select_set(True)
    assert OPS().bake_pbr() == {"FINISHED"}
    files = sorted(os.listdir(s.bake_output))
    for key in ("base_color", "roughness", "metallic", "normal", "normal_dx", "ao", "height", "emission", "orm"):
        assert any(f.endswith(f"_{key}.png") for f in files), f"{key} missing in {files}"
    after = (bpy.context.scene.render.engine, bake.margin, bake.use_clear, bake.target)
    assert before == after, f"bake must restore scene settings: {before} -> {after}"
    assert not [x for x in bpy.data.objects if "bake" in x.name.lower() and x.name != o.name + "_bake_mesh"]


@check
def trims_pipes_uv_seamless():
    s = settings()
    s.trim_output = os.path.join(OUT, "trim") + os.sep
    s.trim_resolution = "256"
    assert OPS().export_trim() == {"FINISHED"} and len(os.listdir(s.trim_output)) > 5
    surface = cube("Surface")
    bpy.ops.curve.primitive_bezier_curve_add(location=(0, 0, 1.0))
    guide = bpy.context.active_object
    surface.select_set(True)
    assert OPS().add_pipe_run() == {"FINISHED"}
    pipe = bpy.context.active_object
    bpy.context.view_layer.update()
    assert len(pipe.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.polygons) > 0
    bpy.context.view_layer.objects.active = surface
    assert OPS().game_uv() == {"FINISHED"} and OPS().check_uvs() == {"FINISHED"}
    img = bpy.data.images.new("noise", 64, 64)
    assert OPS().make_seamless(image_name=img.name) == {"FINISHED"}
    del guide


def _load_px(path):
    import numpy as np
    img = bpy.data.images.load(path, check_existing=False)
    img.colorspace_settings.name = "Non-Color"
    img.alpha_mode = "CHANNEL_PACKED"
    w, h = img.size
    a = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(a)
    bpy.data.images.remove(img)
    return a.reshape(h, w, 4)


@check
def texel_density_readout():
    o = cube(size=2.0)            # default cube UVs: six 0.25 x 0.25 squares on 6 x 4 m2
    d = mod.uvtools.texel_density(o.data, o.data.uv_layers[0].name, 1024, o.matrix_world)
    assert abs(d - 128.0) < 0.5, d
    o.scale = (2, 2, 2)
    bpy.context.view_layer.update()
    d2 = mod.uvtools.texel_density(o.data, o.data.uv_layers[0].name, 1024, o.matrix_world)
    assert abs(d2 - 64.0) < 0.5, f"object scale must count: {d2}"
    assert mod.uvtools.resolution_for_density(d, 1024, 512.0) == 4096
    assert OPS().check_uvs() == {"FINISHED"}


@check
def engine_texture_sets():
    import numpy as np
    o = cube("Crate")
    mod.materials.apply_hard_surface(o, "RUSTED_INDUSTRIAL")
    names = {}
    for engine in mod.bake.ENGINES:
        out = os.path.join(OUT, "engine_" + engine)
        res = mod.bake.bake_pbr(o, out, 128, 1, 4, ("base_color", "roughness", "metallic", "normal", "ao"),
                                engine=engine, uv_mode="EXISTING")
        names[engine] = sorted(os.path.basename(f) for f in res["engine_files"].values())
        if engine == "UNITY":
            ms = _load_px(res["engine_files"]["_MetallicSmoothness"])
            rough, metal = _load_px(res["roughness"])[..., 0], _load_px(res["metallic"])[..., 0]
            assert np.abs(ms[..., 3] - (1.0 - rough)).max() < 0.02, "alpha must be smoothness = 1 - roughness"
            assert np.abs(ms[..., 0] - metal).max() < 0.02, "RGB must stay metallic (no premultiplied alpha)"
            assert 0.05 < ms[..., 3].mean() < 0.95
        if engine == "UNITY_HDRP":
            mk = _load_px(res["engine_files"]["_MaskMap"])
            assert np.abs(mk[..., 1] - _load_px(res["ao"])[..., 0]).max() < 0.02
        if engine == "UNREAL":
            n_gl, n_dx = _load_px(res["normal"]), _load_px(res["engine_files"]["_N"])
            assert np.abs(n_dx[..., 1] - (1.0 - n_gl[..., 1])).max() < 0.01, "Unreal normal must have green flipped"
    assert names["UNREAL"] == ["T_Crate_BC.png", "T_Crate_N.png", "T_Crate_ORM.png"], names
    assert names["UNITY"] == ["Crate_BaseMap.png", "Crate_MetallicSmoothness.png", "Crate_Normal.png",
                              "Crate_Occlusion.png"], names
    assert names["UNITY_HDRP"] == ["Crate_BaseMap.png", "Crate_MaskMap.png", "Crate_Normal.png"], names
    assert names["GODOT"] == ["Crate_albedo.png", "Crate_normal.png", "Crate_orm.png"], names


@check
def game_ready_copy():
    o = cube("Prop")
    mod.materials.apply_hard_surface(o, "SCIFI_HULL")
    bev = o.modifiers.new("Bevel", "BEVEL")
    bev.width = 0.02
    s = settings()
    s.bake_output = os.path.join(OUT, "game") + os.sep
    s.bake_resolution = "256"
    s.bake_samples = 1
    s.bake_game_asset = True
    s.bake_uv_mode = "GAME"                        # fresh 'UVGame' layout on the bevelled (evaluated) mesh
    n_uv, n_mods, mats = len(o.data.uv_layers), len(o.modifiers), [m.name for m in o.data.materials]
    for _ in range(2):                             # twice: the second bake must replace, not pile up
        bpy.context.view_layer.objects.active = o
        assert OPS().bake_pbr() == {"FINISHED"}
    s.bake_game_asset = False
    s.bake_uv_mode = "AUTO"
    g = bpy.data.objects.get("Prop_game")
    assert g is not None and not bpy.data.objects.get("Prop_game.001")
    assert [l.name for l in g.data.uv_layers] == ["UVMap"], [l.name for l in g.data.uv_layers]
    assert not g.modifiers and len(g.data.polygons) > len(o.data.polygons), "modifiers must be applied on the copy"
    assert len(g.data.materials) == 1 and set(p.material_index for p in g.data.polygons) == {0}
    imgs = [n.image.name for n in g.data.materials[0].node_tree.nodes if n.bl_idname == "ShaderNodeTexImage"]
    assert len(imgs) >= 4, imgs
    q = mod.uvtools.uv_quality(g.data, "UVMap")
    assert q["collapsed_pct"] < 2.0 and not q["overlap"], q
    assert g.users_collection[0].name == mod.bake.GAME_COLLECTION
    assert len(o.modifiers) == n_mods and [m.name for m in o.data.materials] == mats, "original must stay as it was"
    assert len(o.data.uv_layers) == n_uv, "original UV layers must stay as they were"
    assert not [x for x in bpy.data.objects if "__grit_bake" in x.name]
    assert_links_valid()


@check
def seamless_keeps_normals_unit_length():
    import numpy as np
    rng = np.random.default_rng(1)
    v = rng.normal(0, 0.6, (64, 64, 3)).astype(np.float32)
    v[..., 2] = 1.0
    v /= np.linalg.norm(v, axis=-1, keepdims=True)
    a = np.concatenate([v * 0.5 + 0.5, np.ones((64, 64, 1), np.float32)], -1)
    assert mod.seamless.looks_like_normal_map(a) and not mod.seamless.looks_like_normal_map(rng.random((64, 64, 4)))
    length = lambda x: np.linalg.norm(x[..., :3] * 2 - 1, axis=-1)
    plain = mod.seamless.make_seamless_array(a, 0.3, normal_map=False)
    fixed = mod.seamless.make_seamless_array(a, 0.3)
    assert length(plain).min() < 0.9, "a plain crossfade shortens normals (this is what the fix is for)"
    assert abs(length(fixed) - 1.0).max() < 1e-3
    assert mod.seamless.seam_ratio(fixed) < mod.seamless.seam_ratio(a)


def _png(path, a, alpha=True):
    """Write a float array (h, w, 4), row 0 at the bottom, as PNG."""
    import numpy as np
    h, w = a.shape[:2]
    img = bpy.data.images.new("__t", w, h, alpha=alpha)
    img.pixels.foreach_set(np.ascontiguousarray(a, np.float32).ravel())
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    return path


def _solid(rgb, n=32, alpha=1.0):
    import numpy as np
    a = np.empty((n, n, 4), np.float32)
    a[..., :3] = rgb
    a[..., 3] = alpha
    return a


def _decal_files():
    """A folder of test art; returns its path."""
    import numpy as np
    d = os.path.join(OUT, "decal_art")
    if os.path.isdir(d):
        return d
    os.makedirs(d)
    yy, xx = np.mgrid[0:64, 0:128]
    a = _solid((1.0, 0.0, 0.0), 64, 0.0)                         # stencil.png: a red disc, transparent border
    a = np.zeros((64, 128, 4), np.float32)
    a[..., 0] = 1.0
    a[..., 3] = ((xx - 80) ** 2 + (yy - 32) ** 2 < 20 ** 2).astype(np.float32)
    _png(os.path.join(d, "stencil.png"), a)
    b = _solid((1.0, 1.0, 1.0), 64)                              # stamp.png: black bar on white, no alpha
    b[24:40, 8:56, :3] = 0.0
    _png(os.path.join(d, "stamp.png"), b, alpha=False)
    c = _solid((0.0, 0.0, 0.0), 64)                              # mask.png: white square on black
    c[16:48, 16:48, :3] = 1.0
    _png(os.path.join(d, "mask.png"), c, alpha=False)
    n = _solid((0.5, 0.5, 1.0), 64)                              # bolt: normal + height only
    n[24:40, 24:40, :3] = (0.9, 0.5, 0.75)
    _png(os.path.join(d, "bolt_normal.png"), n, alpha=False)
    hgt = _solid((0.0, 0.0, 0.0), 64)
    hgt[24:40, 24:40, :3] = 1.0
    _png(os.path.join(d, "bolt_height.png"), hgt, alpha=False)
    _png(os.path.join(d, "sign.png"), _solid((0.0, 1.0, 0.0), 32))
    _png(os.path.join(d, "sign_normal.png"), _solid((0.5, 0.5, 1.0), 32), alpha=False)
    _png(os.path.join(d, "sign_roughness.png"), _solid((0.9, 0.9, 0.9), 32), alpha=False)
    sh = np.zeros((64, 64, 4), np.float32)                       # sheet.png: 2 x 2 grid, bottom right cell empty
    sh[40:56, 8:24] = (1, 0, 0, 1)                               # top left: red
    sh[40:56, 40:56] = (0, 1, 0, 1)                              # top right: green
    sh[8:24, 4:28] = (0, 0, 1, 1)                                # bottom left: blue, wider
    _png(os.path.join(d, "sheet.png"), sh)
    lr = _solid((1.0, 0.0, 0.0), 32)                             # leftright.png: left red, right blue
    lr[:, 16:, :3] = (0.0, 0.0, 1.0)
    _png(os.path.join(d, "leftright.png"), lr)
    for name, rgb in (("red", (1, 0, 0)), ("green", (0, 1, 0)), ("blue", (0, 0, 1))):
        _png(os.path.join(d, name + ".png"), _solid(rgb, 16))
    wide = _solid((1.0, 1.0, 0.0), 32)[:16]                      # wide.png: 32 x 16
    _png(os.path.join(d, "wide.png"), wide)
    return d


def _plane(name="Plane"):
    """2 x 2 m plane with UV u = (x + 1) / 2, v = (y + 1) / 2 and a plain grey material."""
    bpy.ops.mesh.primitive_plane_add(size=2.0)
    o = bpy.context.active_object
    o.name = name
    mat, bsdf, _out = mod.nodeutils.ensure_material(o)
    bsdf.inputs["Base Color"].default_value = (0.5, 0.5, 0.5, 1.0)
    return o


def _bake_plane(o, maps=("base_color",), res=64):
    """Bake the plane and return {map: pixels}; pixel [y, x] is world ((x + .5) / res * 2 - 1, same for y)."""
    out = tempfile.mkdtemp(prefix="plane_", dir=OUT)
    r = mod.bake.bake_pbr(o, out, res, 1, 2, maps, pack_orm=False, uv_mode="EXISTING", fill_gaps=False,
                          report=lambda m: None)
    return {m: _load_px(r[m]) for m in maps}


def _at(px, x, y):
    """Mean colour of a baked plane map around world (x, y)."""
    res = px.shape[0]
    i, j = int((y + 1) / 2 * res), int((x + 1) / 2 * res)
    return px[i - 1:i + 2, j - 1:j + 2, :3].reshape(-1, 3).mean(axis=0)


GREY = (0.735, 0.735, 0.735)     # the plane's 0.5 linear grey as stored in the sRGB base colour map


def _is(rgb, want, tol=0.12):
    return all(abs(float(a) - b) < tol for a, b in zip(rgb, want))


def _import(names, **kw):
    d = _decal_files()
    assert OPS().import_decals(directory=d, files=[{"name": n} for n in names], **kw) == {"FINISHED"}
    return d


@check
def decal_library_import():
    L = mod.decal_lib
    before = len(L.entries())
    assert before == 14 and L.get(0)["id"] == "warning_stripes" and L.get("arrow")["source"] == "bundled"
    _import(["stencil.png", "stamp.png", "mask.png", "bolt_normal.png", "sign.png", "sheet.png"])
    ids = [e["id"] for e in L.entries()]
    assert "img:stencil.png" in ids and "img:stamp.png" in ids and "img:sign.png" in ids, ids
    assert len(L.entries()) == before + 6, ids                    # 5 single decals + 1 sheet entry (no grid given)
    st = L.get("img:stencil.png")
    assert st["alpha_mode"] == "ALPHA"
    u0, v0, u1, v1 = st["rect"]                                   # disc at x 60..100 of 128, y 12..52 of 64
    assert abs(u0 - 58 / 128) < 0.03 and abs(u1 - 102 / 128) < 0.03 and abs(v0 - 10 / 64) < 0.04, st["rect"]
    assert abs(st["aspect"] - 1.0) < 0.1, "cropped to the disc, so about square"
    assert L.get("img:stamp.png")["alpha_mode"] == "LUMA_INV" and L.get("img:mask.png")["alpha_mode"] == "LUMA"
    assert abs(L.get("img:stamp.png")["aspect"] - 3.0) < 0.5, L.get("img:stamp.png")
    sign = L.get("img:sign.png")
    assert set(sign["maps"]) == {"color", "normal", "roughness"}, "companions found by file name"
    bolt = L.get("img:bolt_normal.png")
    assert bolt["kind"] == "detail" and set(bolt["maps"]) == {"normal", "height"}
    assert all(i.packed_file is not None for i in sign["maps"].values()), "imported decals are packed"
    # the same sheet again as a 2 x 2 grid: three cells with content
    _import(["sheet.png"], columns=2, rows=2)
    cells = [e for e in L.entries() if e["id"].startswith("img:sheet.png#")]
    assert len(cells) == 3, [e["id"] for e in L.entries()]
    assert abs(cells[2]["aspect"] - 1.5) < 0.35, cells[2]         # the wide blue one, cropped (+ padding)
    assert "img:sheet.png" not in [e["id"] for e in L.entries()]
    # enum for the panel, selection, removal
    items = L.enum_items()
    assert [i[0] for i in items] == [e["id"] for e in L.entries()]
    settings().decal_cell = "img:stamp.png"
    assert OPS().remove_library_decal() == {"FINISHED"} and "img:stamp.png" not in [e["id"] for e in L.entries()]
    settings().decal_cell = "arrow"
    assert not OPS().remove_library_decal.poll()
    thumb = L.write_thumb(L.get("arrow")["maps"]["color"], L.get("arrow")["rect"], os.path.join(OUT, "t.png"), 64)
    assert _load_px(thumb).shape[0] <= 64


@check
def decal_folder_library():
    L = mod.decal_lib
    d = _decal_files()
    import json as _json
    with open(os.path.join(d, "my_atlas.json"), "w") as f:
        _json.dump({"maps": {"albedo": "sheet.png"}, "cells": [
            {"name": "top_left", "rect": [0.0, 0.5, 0.5, 1.0], "aspect": 1.0}]}, f)
    old = L.user_dir
    L.user_dir = lambda: d
    try:
        ids = [e["id"] for e in L.entries(refresh=True)]
        assert "my_atlas/top_left" in ids and "file:bolt" in ids and "file:sign" in ids and "file:stamp" in ids, ids
        assert "file:sheet" not in ids, "an image used by an atlas .json is not listed twice"
        assert "file:sign_normal" not in ids and "file:bolt_height" not in ids
        o = _plane()
        got = L.resolve(L.get("file:stamp"))
        assert got["alpha_mode"] == "LUMA_INV" and got["rect"][0] > 0.05
        emp = mod.decals.place_decal(o, (0, 0, 0), (0, 0, 1), size=1.0, cell="file:stamp")
        px = _bake_plane(o)["base_color"]
        assert _is(_at(px, 0.0, 0.0), (0, 0, 0)), _at(px, 0.0, 0.0)          # the black bar
        assert _is(_at(px, 0.0, 0.8), GREY), _at(px, 0.0, 0.8)               # outside the decal: the grey plane
        assert px[..., :3].max() < 0.9, "the white paper around the bar must be transparent"
        mod.decals.remove_decal(emp)
        emp = mod.decals.place_decal(o, (0, 0, 0), (0, 0, 1), size=1.0, cell="my_atlas/top_left")
        assert _is(_at(_bake_plane(o)["base_color"], 0.0, 0.0), (1, 0, 0))
    finally:
        L.user_dir = old
        os.remove(os.path.join(d, "my_atlas.json"))
        L.entries(refresh=True)


@check
def decal_detail_and_mask_modes():
    import numpy as np
    _import(["bolt_normal.png"])
    _import(["mask.png"], crop=False)            # keep the black surround, to check that it is transparent
    o = _plane()
    clean = _bake_plane(o, ("base_color", "normal", "height"))
    emp = mod.decals.place_decal(o, (0, 0, 0), (0, 0, 1), size=1.0, cell="img:bolt_normal.png")
    assert emp.grit_decal.color_mix == 0.0
    got = _bake_plane(o, ("base_color", "normal", "height"))
    assert np.abs(got["base_color"][..., :3] - clean["base_color"][..., :3]).max() < 0.02, "detail decal: no colour"
    assert np.abs(got["normal"][..., :3] - clean["normal"][..., :3]).max() > 0.1, "detail decal: normal changes"
    assert np.abs(got["height"][..., :3] - clean["height"][..., :3]).max() > 0.2, "detail decal: height changes"
    mod.decals.remove_decal(emp)
    emp = mod.decals.place_decal(o, (0, 0, 0), (0, 0, 1), size=1.0, cell="img:mask.png")
    emp.grit_decal.tint = (1.0, 1.0, 0.0)
    emp.grit_decal.tint_amount = 1.0
    px = _bake_plane(o)["base_color"]
    assert _is(_at(px, 0.0, 0.0), (1, 1, 0)), f"white-on-black mask in the tint colour: {_at(px, 0, 0)}"
    assert _is(_at(px, 0.4, 0.4), GREY), f"the black part of the mask is transparent: {_at(px, 0.4, 0.4)}"
    mod.decals.remove_decal(emp)
    back = _bake_plane(o)["base_color"]
    assert np.abs(back[..., :3] - clean["base_color"][..., :3]).max() < 0.02, "removing restores the material"
    assert_links_valid()


@check
def decal_tools():
    D = mod.decals
    _import(["red.png", "green.png", "blue.png", "leftright.png", "wide.png"])
    o = _plane()
    r = D.place_decal(o, (0, 0, 0), (0, 0, 1), size=1.0, cell="img:red.png")
    g = D.place_decal(o, (0, 0, 0), (0, 0, 1), size=1.0, cell="img:green.png")
    b = D.place_decal(o, (0, 0, 0), (0, 0, 1), size=1.0, cell="img:blue.png")
    top = lambda: _at(_bake_plane(o)["base_color"], 0.0, 0.0)
    assert D.stack_order(o) == [r, g, b] and _is(top(), (0, 0, 1))
    assert OPS().decal_order(decal=r.name, direction="FRONT") == {"FINISHED"}
    assert D.stack_order(o) == [g, b, r] and _is(top(), (1, 0, 0))
    D.move_in_stack(r, "DOWN")
    assert D.stack_order(o) == [g, r, b] and _is(top(), (0, 0, 1))
    D.move_in_stack(b, "BACK")
    assert D.stack_order(o) == [b, g, r]
    r.grit_decal.enabled = False                                  # hide the top one (panel eye button)
    assert _is(top(), (0, 1, 0)), "hidden decal must not show"
    r.grit_decal.enabled = True
    r.grit_decal.opacity = 0.5
    assert abs(D.get_decal_params(r)["opacity"] - 0.5) < 1e-6 and _is(top(), (0.735, 0.735, 0.0))
    r.grit_decal.opacity = 1.0
    # replace: image and proportions change, stack position and settings stay
    r.grit_decal.wear_through = 0.3
    settings().decal_cell = "img:wide.png"
    bpy.context.view_layer.objects.active = r
    assert OPS().decal_replace() == {"FINISHED"}
    assert D.stack_order(o) == [b, g, r] and _is(top(), (1, 1, 0))
    assert abs(r.scale[0] / r.scale[1] - 2.0) < 0.01 and abs(r.grit_decal.wear_through - 0.3) < 1e-6
    for e in (g, b):
        assert OPS().remove_decal(decal=e.name) == {"FINISHED"}
    assert D.decals_of(o) == [r]
    # flips and quarter turns, checked on a left-red / right-blue image
    D.replace_source(r, "img:leftright.png")
    side = lambda x, y: _at(_bake_plane(o)["base_color"], x, y)
    assert _is(side(-0.25, 0), (1, 0, 0)) and _is(side(0.25, 0), (0, 0, 1))
    r.grit_decal.flip_u = True
    assert _is(side(-0.25, 0), (0, 0, 1)) and _is(side(0.25, 0), (1, 0, 0)), "Flip X"
    r.grit_decal.flip_u = False
    bpy.context.view_layer.objects.active = r
    assert OPS().decal_transform(action="ROT_CCW") == {"FINISHED"}
    bpy.context.view_layer.update()
    assert _is(side(0, -0.25), (1, 0, 0)) and _is(side(0, 0.25), (0, 0, 1)), "90 degrees left: red is now below"
    assert OPS().decal_transform(action="ROT_CW") == {"FINISHED"}
    # snap back after dragging the Empty off the surface and tilting it
    from mathutils import Matrix
    r.matrix_world = Matrix.Translation((0.2, 0.1, 0.4)) @ Matrix.Rotation(0.5, 4, "X") @ r.matrix_world
    bpy.context.view_layer.update()
    assert OPS().decal_transform(action="SNAP") == {"FINISHED"}
    bpy.context.view_layer.update()
    mw = r.matrix_world
    assert abs(mw.translation.z) < 1e-4 and mw.to_3x3().col[2].normalized().z > 0.999, mw
    assert abs(mw.to_scale().x - 0.5) < 1e-3 and abs(mw.to_scale().y - 0.5) < 1e-3, "snap keeps the size"
    # duplicate
    r.matrix_world = D.decal_matrix((-0.4, 0, 0), (0, 0, 1), 0.5)
    bpy.context.view_layer.update()
    assert OPS().decal_duplicate() == {"FINISHED"}
    d2 = bpy.context.active_object
    assert d2 != r and D.is_decal(d2) and d2.parent == o and set(D.decals_of(o)) == {r, d2}
    assert abs(d2.matrix_world.translation.x - (-0.4 + 0.25 * 2.1)) < 0.01, d2.matrix_world.translation
    assert _is(side(-0.5, 0), (1, 0, 0)) and _is(side(0.0, 0), (1, 0, 0)), "both copies project"
    d2.name = "Second"
    assert OPS().decal_select(decal="Second") == {"FINISHED"} and bpy.context.active_object == d2
    bpy.context.view_layer.objects.active = o
    assert OPS().remove_decal() == {"FINISHED"} and not D.decals_of(o)
    assert not [n for n in o.active_material.node_tree.nodes if n.get("grit_decal")]
    assert_links_valid()


def _flat_material(name, rgb):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = next(n for n in m.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
    b.inputs["Base Color"].default_value = (*rgb, 1.0)
    return m


def _uv_islands(o, layer):
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.faces.ensure_lookup_table()
    n = len(mod.uvtools._islands(bm, bm.loops.layers.uv[layer]))
    bm.free()
    return n


@check
def bake_mask_id_opacity_maps():
    import json as _json
    import numpy as np
    o = cube("Two", size=0.4)            # small, so the edge-wear band is several texels wide
    mod.materials.apply_hard_surface(o, "SCIFI_HULL")
    o.data.materials.append(_flat_material("Second", (0.2, 0.6, 0.2)))
    for p in list(o.data.polygons)[:3]:
        p.material_index = 1
    mod.decals.place_at(o, "CENTER", cell=0, size=0.2)
    out = os.path.join(OUT, "masks")
    r = mod.bake.bake_pbr(o, out, 128, 1, 2, ("base_color", "normal", "opacity", "id", "masks"), pack_orm=False,
                          uv_mode="EXISTING", fill_gaps=False, normal_16bit=False, directx_normal=True,
                          report=lambda m: None)
    ids = _load_px(r["id"])[..., :3]
    lit = ids[ids.max(axis=-1) > 0.5]
    share = [float((np.abs(lit - np.array(mod.bake.id_color(i)[:3], np.float32)).max(axis=-1) < 0.05).mean())
             for i in (0, 1)]
    assert min(share) > 0.2 and sum(share) > 0.9, f"ID map: two flat colours, one per material ({share})"
    masks = _load_px(r["masks"])
    assert masks[..., 0].max() > 0.5, f"R: edge wear present ({masks[..., 0].max()})"
    assert masks[..., 1].max() > 0.5, "G: grime / weathering present"
    assert masks[..., 2].max() > 0.5, "B: the decal"
    assert 0.0 < (masks[..., 2] > 0.5).mean() < 0.5
    assert _load_px(r["opacity"])[..., 0].max() > 0.99
    for key in ("normal", "normal_dx"):
        img = bpy.data.images.load(r[key], check_existing=False)
        assert img.depth == 24, f"8-bit {key} asked for, file has depth {img.depth}"
        bpy.data.images.remove(img)
    n8 = _load_px(r["normal"])
    assert abs(float(n8[..., 2].mean()) - 1.0) < 0.2, "8-bit normal map keeps its values (mostly +Z)"
    info = _json.load(open(os.path.join(out, "Two_bake.json")))
    assert set(info["material_ids"]) == {m.name for m in o.data.materials}
    r16 = mod.bake.bake_pbr(o, out, 64, 1, 2, ("normal",), pack_orm=False, uv_mode="EXISTING", report=lambda m: None)
    img = bpy.data.images.load(r16["normal"], check_existing=False)
    assert img.depth > 24, f"default stays 16-bit (Blender loads it as float), got depth {img.depth}"
    bpy.data.images.remove(img)
    assert_links_valid()
    assert not [n for m in o.data.materials for n in m.node_tree.nodes if n.bl_idname == "ShaderNodeEmission"]


@check
def vertex_masks_on_game_copy():
    import numpy as np
    o = cube("VC")
    mod.materials.apply_hard_surface(o, "SCIFI_HULL")
    sub = o.modifiers.new("Subdiv", "SUBSURF")
    sub.subdivision_type = "SIMPLE"
    sub.levels = 4
    mod.decals.place_at(o, "CENTER", cell=0, size=1.0)
    r = mod.bake.bake_pbr(o, os.path.join(OUT, "vc"), 64, 1, 2, ("base_color",), pack_orm=False, uv_mode="GAME",
                          game_asset=True, vertex_masks=True, report=lambda m: None)
    g = bpy.data.objects[r["game_asset"]]
    attr = g.data.color_attributes.get(mod.bake.VERTEX_MASK_ATTR)
    assert attr is not None and attr.domain == "CORNER"
    col = np.empty(len(attr.data) * 4, np.float32)
    attr.data.foreach_get("color", col)
    col = col.reshape(-1, 4)
    assert col[:, 2].max() > 0.5 and 0.0 < (col[:, 2] > 0.5).mean() < 0.5, "blue = decal, on part of the corners"
    assert col[:, 0].max() > 0.3, "red = edge wear"
    assert not [a.name for a in g.data.attributes if a.name.startswith("grit_")]


@check
def shared_texture_set():
    import numpy as np
    a, b, c = cube("Red"), cube("Blue", loc=(4, 0, 0)), cube("Green", loc=(8, 0, 0))
    b.scale = (0.5, 0.5, 0.5)
    for o, rgb in ((a, (1, 0, 0)), (b, (0, 0, 1)), (c, (0, 1, 0))):
        o.data.materials.append(_flat_material(o.name + "Mat", rgb))
    c.modifiers.new("Bevel", "BEVEL").width = 0.05
    bpy.context.view_layer.update()
    s = settings()
    s.bake_output = os.path.join(OUT, "set") + os.sep
    s.bake_resolution, s.bake_samples, s.bake_scope, s.bake_set_name = "256", 1, "SELECTED", "Kit"
    for m in ("roughness", "metallic", "normal", "ao", "height"):
        setattr(s, "bake_" + m, False)
    for o in (a, b, c):
        o.select_set(True)
    bpy.context.view_layer.objects.active = a
    try:
        assert OPS().bake_pbr() == {"FINISHED"}
    finally:
        s.bake_scope = "ACTIVE"
        for m in ("roughness", "metallic", "normal", "ao", "height"):
            setattr(s, "bake_" + m, True)
    px = _load_px(os.path.join(s.bake_output, "Kit_base_color.png"))
    res = px.shape[0]
    copies = [bpy.data.objects[n + "_game"] for n in ("Red", "Blue", "Green")]
    assert len({g.data.materials[0] for g in copies}) == 1 and copies[0].data.materials[0].name == "Kit_baked"
    dens = []
    for g, rgb in zip(copies, ((1, 0, 0), (0, 0, 1), (0, 1, 0))):
        assert [l.name for l in g.data.uv_layers] == ["UVMap"] and not g.modifiers
        uv = np.empty(len(g.data.loops) * 2, np.float32)
        g.data.uv_layers[0].data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2)
        assert uv.min() > -1e-4 and uv.max() < 1 + 1e-4
        wrong = 0
        for p in g.data.polygons:                                # the texel under every face centre is this object's
            cen = uv[list(p.loop_indices)].mean(axis=0)
            if not _is(px[int(cen[1] * res), int(cen[0] * res), :3], rgb, 0.2):
                wrong += 1
        assert wrong == 0, f"{g.name}: {wrong} of {len(g.data.polygons)} faces sample another object's texels"
        dens.append(mod.uvtools.texel_density(g.data, "UVMap", res, g.matrix_world))
    assert (max(dens) - min(dens)) / max(dens) < 0.03, f"same texel density on every object: {dens}"
    assert len(copies[2].data.polygons) > 6, "the bevel is applied on the copy"
    for o in (a, b, c):
        assert not o.hide_render and len(o.data.materials) == 1 and len(o.data.uv_layers) == 1
    assert not [x for x in bpy.data.objects if "__grit_bake" in x.name]


@check
def game_uv_cuts_at_seams_and_sharp_edges():
    import bmesh
    me = bpy.data.meshes.new("Fold")                             # two quads, folded 30 degrees along x = 0
    bm = bmesh.new()
    import math
    v = [bm.verts.new(p) for p in ((-1, 0, 0), (0, 0, 0), (0, 1, 0), (-1, 1, 0),
                                   (math.cos(math.radians(30)), 0, math.sin(math.radians(30))),
                                   (math.cos(math.radians(30)), 1, math.sin(math.radians(30))))]
    bm.faces.new((v[0], v[1], v[2], v[3]))
    bm.faces.new((v[1], v[4], v[5], v[2]))
    bm.edges.get((v[1], v[2])).smooth = False                    # marked sharp
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("Fold", me)
    bpy.context.scene.collection.objects.link(o)
    bpy.context.view_layer.objects.active = o
    mod.uvtools.game_unwrap(o, "UVGame", 256, 4)
    assert _uv_islands(o, "UVGame") == 1, "by angle: a 30 degree fold stays one island"
    mod.uvtools.game_unwrap(o, "UVGame", 256, 4, seam_mode="MARKED")
    assert _uv_islands(o, "UVGame") == 2, "marked: the sharp edge is a UV border"
    assert not any(e.use_seam for e in me.edges), "the mesh's own seam flags are put back"
    bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=1, depth=2)
    cyl = bpy.context.active_object
    for p in cyl.data.polygons:
        p.use_smooth = True
    side = [e for e in cyl.data.edges if abs(cyl.data.vertices[e.vertices[0]].co.z -
                                             cyl.data.vertices[e.vertices[1]].co.z) > 1.0]
    seam = side[0].index
    side[0].use_seam = True
    q = mod.uvtools.game_unwrap(cyl, "UVGame", 256, 4, seam_mode="MARKED")
    assert _uv_islands(cyl, "UVGame") == 3, "one seam: the side is a single strip, plus two caps"
    assert q["collapsed_pct"] < 1.0 and not q["overlap"], q
    assert [e.index for e in cyl.data.edges if e.use_seam] == [seam]
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8)
    sph = bpy.context.active_object
    q = mod.uvtools.game_unwrap(sph, "UVGame", 256, 4, seam_mode="MARKED")
    assert not mod.uvtools.needs_unwrap(q) and _uv_islands(sph, "UVGame") > 1, "no seams at all: falls back"
    settings().uv_seam_mode = "MARKED"
    bpy.context.view_layer.objects.active = o
    assert OPS().game_uv() == {"FINISHED"} and _uv_islands(o, "UVGame") == 2
    settings().uv_seam_mode = "ANGLE"
    settings().bake_uv_map = ""


@check
def uv_overlap_exact_test():
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=2, y_subdivisions=1, size=2)
    o = bpy.context.active_object
    lay = o.data.uv_layers[0]
    sq = ((0.1, 0.1), (0.3, 0.1), (0.3, 0.3), (0.1, 0.3))
    for p in o.data.polygons:                                     # both faces on the same small square
        order = sorted(p.loop_indices, key=lambda li: (o.data.vertices[o.data.loops[li].vertex_index].co.y > 0,
                                                       o.data.vertices[o.data.loops[li].vertex_index].co.x))
        for li, uv in zip(order, (sq[0], sq[1], sq[3], sq[2])):
            lay.data[li].uv = uv
    name = lay.name                      # Edit Mode re-allocates mesh data: keep the name, not the layer
    q = mod.uvtools.uv_quality(o.data, name)
    assert not q["overlap"], "the area sum (0.08) cannot see this overlap"
    assert mod.uvtools.overlapping_faces(o, name) == 2
    mod.uvtools.refine_overlap(o, name, q)
    assert q["overlap"] and mod.uvtools.needs_unwrap(q) and "2 faces" in mod.uvtools.describe(q)
    assert o.mode == "OBJECT"
    assert OPS().check_uvs() == {"FINISHED"}
    o.data.materials.append(_flat_material("M", (0.5, 0.5, 0.5)))
    r = mod.bake.bake_pbr(o, os.path.join(OUT, "ov"), 64, 1, 2, ("base_color",), pack_orm=False, uv_mode="AUTO",
                          report=lambda m: None)
    assert r["uv_map"] == "UVGame", "Auto must not bake into stacked UVs"
    clean = cube()
    assert mod.uvtools.overlapping_faces(clean, clean.data.uv_layers[0].name) == 0


@check
def vary_per_object_keeps_bake_exact():
    import numpy as np
    a = cube("A")
    mat = mod.materials.apply_hard_surface(a, "RUSTED_INDUSTRIAL")
    b = cube("B", loc=(5, 0, 0))
    b.data.materials.append(mat)

    def base(o):
        r = mod.bake.bake_pbr(o, tempfile.mkdtemp(dir=OUT), 64, 1, 2, ("base_color",), pack_orm=False,
                              uv_mode="EXISTING", fill_gaps=False, report=lambda m: None)
        return _load_px(r["base_color"])[..., :3]
    same = np.abs(base(a) - base(b)).mean()
    assert same < 0.01, f"shared material, same shape: identical before ({same})"
    for o in (a, b):
        o.select_set(True)
    bpy.context.view_layer.objects.active = a
    assert OPS().vary_per_object() == {"FINISHED"}
    assert mod.materials.varies_per_object(a) and a["grit_seed"] != b["grit_seed"]
    pa, pb = base(a), base(b)
    assert np.abs(pa - pb).mean() > max(0.005, 10 * same), f"the two objects must differ now ({np.abs(pa - pb).mean()})"
    assert np.abs(pa - base(a)).mean() < 0.01, "and a second bake of the same object must not change"
    assert OPS().vary_per_object(enable=False) == {"FINISHED"}
    assert not mod.materials.varies_per_object(a) and np.abs(base(a) - base(b)).mean() < 0.01
    assert_links_valid()


@check
def vary_per_part_varies_parts_only():
    import numpy as np

    def parted(name, part, x):
        o = cube(name, loc=(x, 0, 0))
        if part is not None:
            a = o.data.attributes.new("qp_region", "INT", "FACE")
            a.data.foreach_set("value", np.full(len(o.data.polygons), part, np.int32))
        return o
    a = parted("A", 3, 0)
    mat = mod.materials.apply_hard_surface(a, "RUSTED_INDUSTRIAL")
    b, c, z = parted("B", 8, 5), parted("C", None, 10), parted("Z", 0, 15)
    for o in (b, c, z):
        o.data.materials.append(mat)

    def base(o):
        r = mod.bake.bake_pbr(o, tempfile.mkdtemp(dir=OUT), 64, 1, 2, ("base_color",), pack_orm=False,
                              uv_mode="EXISTING", fill_gaps=False, report=lambda m: None)
        return _load_px(r["base_color"])[..., :3]
    for o in (a, b, c, z):
        o.select_set(True)
    bpy.context.view_layer.objects.active = a
    p = b.data.attributes.new("_PLATE_ID", "INT", "FACE")          # B also comes from another source object
    p.data.foreach_set("value", np.full(len(b.data.polygons), 2, np.int32))
    assert OPS().vary_per_object(per_part=True) == {"FINISHED"}
    assert mod.materials.varies_per_part(a) == ["qp_region", "_PLATE_ID"]
    for o in (a, b, c, z):
        o["grit_seed"] = 0.5                                   # one seed for all: only the parts can differ
    pa, pb, pc, pz = (base(o) for o in (a, b, c, z))
    assert np.abs(pa - pb).mean() > 0.005, f"parts 3 and 8 must differ ({np.abs(pa - pb).mean()})"
    assert np.abs(pc - pz).mean() < 0.01, "part 0 must look like a mesh without the attribute"
    b.data.attributes["qp_region"].data.foreach_set("value", np.full(len(b.data.polygons), 3, np.int32))
    pb2 = base(b)
    assert np.abs(pa - pb2).mean() > 0.005, "the same region in another source object must still differ"
    assert OPS().vary_per_object() == {"FINISHED"}             # per object only again
    assert mod.materials.varies_per_part(a) == []
    for o in (a, c):
        o["grit_seed"] = 0.5
    assert np.abs(base(a) - pc).mean() < 0.01, "a mesh without the attribute must not change with Per Part"
    assert mod.materials.part_attributes([c]) == [] and mod.materials.part_attributes([c, a]) == ["qp_region"]
    assert mod.materials.part_attributes([a, b]) == ["qp_region", "_PLATE_ID"]
    assert OPS().vary_per_object(per_part=True) == {"FINISHED"} and mod.materials.varies_per_part(a)
    assert OPS().vary_per_object(enable=False) == {"FINISHED"}
    assert not mod.materials.varies_per_object(a) and not any(
        n.get(mod.materials.VARY_TAG) for n in mat.node_tree.nodes), "removing must leave no Vary nodes"
    assert_links_valid()


@check
def decal_depth_follows_curved_surface():
    import math
    bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=0.75, depth=2.2)
    drum = bpy.context.active_object
    mat, bsdf, _o = mod.nodeutils.ensure_material(drum)
    # a point on the ideal radius floats 1.6 mm above the facets: it must not be taken for an inner wall
    emp = mod.decals.place_decal(drum, (0.75, 0.0, 0.0), (1, 0, 0), size=0.5, cell="warning_stripes")
    hx, hy, depth = emp.matrix_world.to_scale()
    sag = 0.75 - math.sqrt(0.75 ** 2 - hx ** 2)                  # how far the cylinder falls away at the decal edge
    assert depth >= sag, f"depth {depth:.3f} must reach the surface at the decal's edge ({sag:.3f} below the plane)"
    assert depth < 0.75, "but not through the drum"
    r = mod.bake.bake_pbr(drum, tempfile.mkdtemp(dir=OUT), 256, 1, 2, ("masks",), pack_orm=False,
                          uv_mode="EXISTING", fill_gaps=False, report=lambda m: None)
    cover = float((_load_px(r["masks"])[..., 2] > 0.5).mean())
    assert cover > 0.004, f"the decal must show on the drum (covers {cover:.4f} of the map)"
    flat = cube("Flat")
    e2 = mod.decals.place_decal(flat, (0, 0, 1), (0, 0, 1), size=0.5, cell="arrow")
    assert abs(e2.matrix_world.to_scale().z - 0.125) < 1e-4, "flat surface: the usual depth"


def _red_cover(px, half=0.42):
    """Share of the texels inside the decal's footprint (|x|, |y| < half on the test plane) that are decal red."""
    res = px.shape[0]
    lo, hi = int((1 - half) / 2 * res), int((1 + half) / 2 * res)
    c = px[lo:hi, lo:hi, :3]
    return float(((c[..., 0] > 0.6) & (c[..., 1] < 0.4) & (c[..., 2] < 0.4)).mean())


@check
def decal_own_wear_and_tear():
    import numpy as np
    _import(["red.png"])
    o = _plane()
    e = mod.decals.place_decal(o, (0, 0, 0), (0, 0, 1), size=1.0, cell="img:red.png")
    st = e.grit_decal
    bake = lambda: _bake_plane(o, res=128)["base_color"]
    assert _red_cover(bake()) > 0.99, "a new decal is whole"
    covers = []
    for amount in (0.25, 0.5, 0.75, 1.0):
        st.self_wear = amount
        covers.append(_red_cover(bake()))
    assert covers[0] > covers[1] > covers[2] > covers[3], f"more flaking, less decal: {covers}"
    assert covers[0] > 0.7 and 0.2 < covers[1] < 0.9 and covers[3] < 0.12, covers
    st.self_wear = 0.5
    a = bake()
    st.wear_scale = 3.0
    assert np.abs(a - bake()).mean() > 0.02, "Wear Scale changes the size of the flakes"
    assert abs(mod.decals.get_decal_params(e)["self_wear"] - 0.5) < 1e-6
    st.self_wear, st.wear_scale = 0.0, 1.0
    st.scratches = 1.0
    sc = _red_cover(bake())
    assert 0.4 < sc < 0.985, f"scratches cut thin lines, not the whole decal: {sc}"
    st.scratches = 0.0
    st.fade = 1.0
    c = _at(bake(), 0.0, 0.0)
    assert c[0] - c[1] < 0.6 and c[1] > 0.25, f"faded red is paler and greyer: {c}"
    st.fade = 0.0
    assert _red_cover(bake()) > 0.99, "all sliders back at 0: whole again"
    # a second decal elsewhere flakes in another pattern (wear is in the object's space)
    e2 = mod.decals.place_decal(o, (0, 0, 0), (0, 0, 1), size=1.0, cell="img:red.png", self_wear=0.5, scratches=0.3)
    assert abs(e2.grit_decal.self_wear - 0.5) < 1e-6 and abs(e2.grit_decal.scratches - 0.3) < 1e-6
    mod.decals.move_in_stack(e, "FRONT")
    assert abs(e2.grit_decal.self_wear - 0.5) < 1e-6, "reordering keeps the wear settings"
    assert abs(mod.decals.get_decal_params(e2)["scratches"] - 0.3) < 1e-6
    assert_links_valid()


@check
def decal_weathering_shows_through():
    import numpy as np
    _import(["red.png"])
    picked = None
    for key in mod.weathering.KINDS:                             # a layer that covers part of the test plane
        o = _plane("W_" + key)
        mod.materials.add_weathering(o, key, amount=0.85)
        m = _bake_plane(o, ("masks",), res=64)["masks"][16:48, 16:48, 1]
        if 0.15 < float((m > 0.5).mean()) < 0.85:
            picked = (o, key)
            break
    assert picked, "no weathering layer gives a partial mask on a flat plane"
    o, key = picked
    bare = _bake_plane(o, res=128)["base_color"]
    e = mod.decals.place_decal(o, (0, 0, 0), (0, 0, 1), size=1.0, cell="img:red.png")
    lo, hi = int(0.29 * 128), int(0.71 * 128)                    # inside the decal's footprint
    top = _bake_plane(o, ("base_color", "masks"), res=128)
    assert _red_cover(top["base_color"]) > 0.99, "Weather Through 0: the decal covers the weathering"
    assert top["masks"][lo:hi, lo:hi, 2].min() > 0.95, "and its alpha is whole"
    e.grit_decal.weather_through = 1.0
    thr = _bake_plane(o, ("base_color", "masks"), res=128)
    layer, alpha = thr["masks"][lo:hi, lo:hi, 1], thr["masks"][lo:hi, lo:hi, 2]
    assert np.abs(alpha - (1.0 - layer)).mean() < 0.06, f"{key}: the decal is cut exactly where the layer is"
    assert _red_cover(thr["base_color"]) < _red_cover(top["base_color"]) - 0.1
    heavy = layer > 0.9
    if heavy.any():
        d = np.abs(thr["base_color"][lo:hi, lo:hi, :3] - bare[lo:hi, lo:hi, :3]).max(axis=-1)[heavy]
        assert (d < 0.2).mean() > 0.85, "where the layer is solid, the weathered surface shows instead of the decal"
    e.grit_decal.weather_through = 0.5
    half = _bake_plane(o, ("masks",), res=128)["masks"][lo:hi, lo:hi, 2]
    assert np.abs(half - (1.0 - 0.5 * layer)).mean() < 0.06, "half way: half the cut"
    s = settings()
    s.decal_cell, s.decal_weather_through, s.decal_self_wear, s.decal_where = "img:red.png", 0.7, 0.2, "CENTER"
    bpy.context.view_layer.objects.active = o
    # Without a window, Blender runs execute() and skips invoke(), so the step invoke() does is done here: the
    # panel's values are copied onto the operator, then passed on.
    import types
    panel = types.SimpleNamespace()
    mod.operators._DecalProps._from_scene(panel, bpy.context)
    assert abs(panel.weather_through - 0.7) < 1e-6 and abs(panel.self_wear - 0.2) < 1e-6 and panel.cell == "img:red.png"
    assert OPS().add_decal(cell=panel.cell, where="CENTER", weather_through=panel.weather_through,
                           self_wear=panel.self_wear) == {"FINISHED"}
    newest = [x for x in mod.decals.decals_of(o) if x != e][0]
    got = (newest.grit_decal.weather_through, newest.grit_decal.self_wear)
    assert abs(got[0] - 0.7) < 1e-6 and abs(got[1] - 0.2) < 1e-6, f"new decals take the panel's wear: {got}"
    s.decal_weather_through, s.decal_self_wear = 0.0, 0.0
    assert_links_valid()


@check
def trim_sheets_wear_dirt_rust():
    import numpy as np
    T = mod.trim
    for kind in T.KINDS:
        clean, same = T.generate(kind, 256), T.generate(kind, 256, wear=0.0, dirt=0.0, rust=0.0)
        assert all(np.array_equal(clean[k], same[k]) for k in clean if k != "meta")
        worn = T.generate(kind, 256, wear=0.8, dirt=0.6, rust=0.6)
        bad = [k for k, v in T.tile_check(worn).items() if not v["ok"]]
        assert not bad, f"{kind}: worn maps must still tile along u: {bad}"
        assert T.gutter_check(worn), f"{kind}: rows must not bleed into their gutters"
        assert np.abs(worn["albedo"] - clean["albedo"]).mean() > 0.02 and worn["masks"].max() > 0.9
        assert float(clean["masks"].max()) == 0.0
    pipes = T.generate("pipe_bundle", 256)
    chipped = T.generate("pipe_bundle", 256, wear=1.0)
    assert chipped["metallic"].mean() > pipes["metallic"].mean() + 0.05, "paint on steel chips to bare metal"
    assert T.generate("pipe_bundle", 256, wear=0.3)["masks"][..., 0].mean() < chipped["masks"][..., 0].mean()
    conduit = T.generate("corrugated_conduit", 256, wear=1.0, rust=1.0)
    assert float(conduit["metallic"].max()) == 0.0, "plastic conduit is abraded, never chipped to metal"
    assert float(conduit["masks"][..., 2].max()) == 0.0, "and plastic does not rust"
    rusty = T.generate("pipe_bundle", 256, rust=1.0)
    assert rusty["masks"][..., 2].mean() > 0.03 and rusty["metallic"].mean() < pipes["metallic"].mean()
    dirty = T.generate("pipe_bundle", 256, dirt=1.0)
    assert dirty["albedo"].mean() < pipes["albedo"].mean() and dirty["roughness"].mean() > pipes["roughness"].mean()
    # material and export through the panel settings
    o = cube("Trimmed")
    s = settings()
    s.trim_kind, s.trim_wear, s.trim_dirt, s.trim_rust = "pipe_bundle", 0.7, 0.5, 0.5
    assert OPS().add_trim_material(kind="pipe_bundle", resolution="256") == {"FINISHED"}
    mat = o.active_material
    img = next(n.image for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeTexImage" and n.label == "Trim albedo")
    w, h = img.size
    px = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    assert np.abs(px.reshape(h, w, 4)[..., :3] - pipes["albedo"]).mean() > 0.015, "the material shows the worn sheet"
    assert list(mat["grit_trim_wear"]) == [s.trim_wear, s.trim_dirt, s.trim_rust]
    s.trim_output, s.trim_resolution = os.path.join(OUT, "trim_worn") + os.sep, "256"
    assert OPS().export_trim() == {"FINISHED"}
    assert any(f.endswith("_masks.png") for f in os.listdir(s.trim_output))
    s.trim_wear = s.trim_dirt = s.trim_rust = 0.0
    s.trim_output = os.path.join(OUT, "trim_clean") + os.sep
    assert OPS().export_trim() == {"FINISHED"}
    assert not any(f.endswith("_masks.png") for f in os.listdir(s.trim_output)), "a clean sheet has no masks map"
    assert OPS().add_trim_material(kind="pipe_bundle", resolution="256") == {"FINISHED"}
    assert o.active_material == mat, "the same material is updated in place"
    img = next(n.image for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeTexImage" and n.label == "Trim albedo")
    img.pixels.foreach_get(px)
    assert np.abs(px.reshape(h, w, 4)[..., :3] - pipes["albedo"]).max() < 0.01, "sliders at 0: the clean sheet again"


@check
def layers_and_decals_work_on_trim_materials():
    import numpy as np
    o = cube("TrimCube")
    assert OPS().add_trim_material(kind="pipe_bundle", resolution="256") == {"FINISHED"}
    trim_mat = o.active_material

    def bake(maps=("base_color",)):
        r = mod.bake.bake_pbr(o, tempfile.mkdtemp(dir=OUT), 128, 1, 2, maps, pack_orm=False, uv_mode="EXISTING",
                              fill_gaps=False, report=lambda m: None)
        return {m: _load_px(r[m]) for m in maps}
    before = bake(("base_color", "normal"))
    key = "dust"
    mod.materials.add_weathering(o, key, amount=0.9)
    after = bake(("base_color", "normal", "masks"))
    assert o.active_material == trim_mat and trim_mat.get("grit_trim"), "the trim material is kept"
    assert np.abs(after["base_color"][..., :3] - before["base_color"][..., :3]).mean() > 0.01, "the layer shows"
    assert after["masks"][..., 1].max() > 0.5
    flat = np.abs(after["normal"][..., :2] - 0.5).mean()
    assert flat > 0.4 * np.abs(before["normal"][..., :2] - 0.5).mean(), "the trim's own normal map survives the layer"
    mod.decals.place_decal(o, (0, 0, 1), (0, 0, 1), size=1.2, cell="warning_stripes", weather_through=0.5)
    assert bake(("masks",))["masks"][..., 2].max() > 0.5, "a decal projects onto a trim material"
    assert_links_valid()
    # a preset on top of trims: 'All Materials' keeps the trim and adds the wear to it
    o2 = cube("TrimCube2")
    assert OPS().add_trim_material(kind="braided_cable", resolution="256") == {"FINISHED"}
    m2 = o2.active_material
    mod.materials.apply_hard_surface(o2, "RUSTED_INDUSTRIAL", all_materials=True)
    assert o2.active_material == m2 and m2.get("grit_trim")
    assert len([n for n in m2.node_tree.nodes if n.bl_idname == "ShaderNodeGroup"]) >= 1
    assert_links_valid()
    # Pipe Run geometry takes layers too
    surface = cube("Wall")
    bpy.ops.curve.primitive_bezier_curve_add(location=(0, 0, 1.0))
    surface.select_set(True)
    assert OPS().add_pipe_run() == {"FINISHED"}
    pipe = bpy.context.active_object
    mod.materials.add_weathering(pipe, key, amount=0.8)
    bpy.context.view_layer.update()
    assert len(pipe.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.polygons) > 0
    assert_links_valid()


def _mod_inputs(md):
    """{input name: value} of a Geometry Nodes modifier (4.x and 5.x)."""
    out = {}
    for it in md.node_group.interface.items_tree:
        if getattr(it, "item_type", "") == "SOCKET" and it.in_out == "INPUT" and it.socket_type != "NodeSocketGeometry":
            props = getattr(md, "properties", None)
            if props is not None and hasattr(props, "inputs"):
                v = getattr(getattr(props.inputs, it.identifier, None), "value", None)
            else:
                v = md.get(it.identifier)
            out[it.name] = round(v, 4) if isinstance(v, float) else v
    return out


@check
def upgrade_keeps_materials_and_modifiers():
    """A newer Grit rebuilds its node groups inside old files. Existing materials must stay wired, and modifiers
    must keep their settings (before 0.7.1 the rebuild disconnected and zeroed all of it)."""
    o = cube("Old")
    assert OPS().apply_hard_surface(preset="RUSTED_INDUSTRIAL") == {"FINISHED"}
    e = mod.decals.place_at(o, "CENTER", cell=0, wear_through=0.4)
    mat = o.active_material
    streaks = next(m for m in o.modifiers if m.node_group and m.node_group.name.startswith(mod.geo_groups.NG_STREAKS))
    mod.geo_groups.set_modifier_input(streaks, "Streak Length", 1.23)
    mod.geo_groups.set_modifier_input(streaks, "Subdivide", 2)

    def snapshot():
        nodes = {}
        for n in mat.node_tree.nodes:
            if n.bl_idname == "ShaderNodeGroup" and n.node_tree:
                nodes[n.name] = ([i.identifier for i in n.inputs if i.is_linked], [x.identifier for x in n.outputs if x.is_linked],
                                 {i.name: round(i.default_value, 4) for i in n.inputs if i.type == "VALUE" and not i.is_linked})
        return len(mat.node_tree.links), nodes, {m.name: _mod_inputs(m) for m in o.modifiers if m.type == "NODES"}
    before = snapshot()
    # make the groups look like an older version: lower version tag, and without the inputs added since
    dropped = {mod.decals.NG_DECAL_BLEND: ("Wear Scale", "Color Mix", "Fade"), mod.geo_groups.NG_STREAKS: ("Keep Shading",)}
    for ng in bpy.data.node_groups:
        ng["grit_version"] = 1
        for prefix, names in dropped.items():
            if ng.name.startswith(prefix):
                for it in [i for i in ng.interface.items_tree if getattr(i, "item_type", "") == "SOCKET" and i.name in names]:
                    ng.interface.remove(it)
    assert OPS().rebuild_groups() == {"FINISHED"}
    bpy.context.view_layer.update()
    after = snapshot()
    assert after[0] == before[0], f"material links {before[0]} -> {after[0]}"
    for name, (ins, outs, vals) in before[1].items():
        a_ins, a_outs, a_vals = after[1][name]
        assert (a_ins, a_outs) == (ins, outs), f"{name}: links changed"
        diff = {k: (v, a_vals.get(k)) for k, v in vals.items() if a_vals.get(k) != v}
        assert not diff, f"{name}: values changed {diff}"
    for name, vals in before[2].items():
        diff = {k: (v, after[2][name].get(k)) for k, v in vals.items() if after[2][name].get(k) != v}
        assert not diff, f"modifier {name}: settings changed {diff}"
    assert after[2][streaks.name]["Streak Length"] == 1.23 and after[2][streaks.name]["Subdivide"] == 2
    p = mod.decals.get_decal_params(e)                           # the inputs that were 'new' carry their defaults
    assert p["wear_scale"] == 1.0 and p["color_mix"] == 1.0 and p["fade"] == 0.0 and abs(p["wear_through"] - 0.4) < 1e-6, p
    assert after[2][streaks.name]["Keep Shading"] is True, after[2][streaks.name]
    blend = next(g for g in bpy.data.node_groups if g.name.startswith(mod.decals.NG_DECAL_BLEND))
    fresh = [i.name for i in blend.interface.items_tree if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"]
    assert fresh.index("Wear Scale") < fresh.index("Tint"), "sockets are listed in the declared order after a rebuild"
    assert_links_valid()


def _eval_copy(o):
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    return bpy.data.meshes.new_from_object(o.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)


def _shading_deviation(ref, test):
    """(max, mean) angle in degrees between test's corner normals and the normal `ref` is shaded with at the same
    place (ref's corner normals, interpolated over its render triangles)."""
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from mathutils.interpolate import poly_3d_calc

    def cn(me):
        a = np.empty(len(me.loops) * 3, np.float32)
        me.corner_normals.foreach_get("vector", a)
        return a.reshape(-1, 3)
    rn, tn = cn(ref), cn(test)
    ref.calc_loop_triangles()
    verts = [v.co.copy() for v in ref.vertices]
    tris = [tuple(t.vertices) for t in ref.loop_triangles]
    tri_loops = [tuple(t.loops) for t in ref.loop_triangles]
    bvh = BVHTree.FromPolygons(verts, tris)
    out = []
    for p in test.polygons:
        c = p.center
        for li in p.loop_indices:
            co = test.vertices[test.loops[li].vertex_index].co
            loc, _n, idx, _d = bvh.find_nearest(co + (c - co) * 0.02)       # just inside this face
            w = poly_3d_calc([verts[i] for i in tris[idx]], loc)
            n = sum((Vector(rn[l]) * wi for l, wi in zip(tri_loops[idx], w)), Vector()).normalized()
            out.append(np.degrees(np.arccos(np.clip(n.dot(Vector(tn[li]).normalized()), -1.0, 1.0))))
    out = np.array(out)
    return float(out.max()), float(out.mean())


def _smooth_by_angle(o, angle=0.5236):
    """Stand-in for Blender's 'Smooth by Angle' modifier (the asset is not loaded without a window): edges
    sharper than `angle` are marked sharp, and the modifier is pinned to the end like the real one."""
    ng = bpy.data.node_groups.get("Smooth by Angle")
    if ng is None:
        ng = bpy.data.node_groups.new("Smooth by Angle", "GeometryNodeTree")
        ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        gi, go = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
        ea = ng.nodes.new("GeometryNodeInputMeshEdgeAngle")
        cmp_ = ng.nodes.new("ShaderNodeMath")
        cmp_.operation = "LESS_THAN"
        cmp_.inputs[1].default_value = angle
        ss = ng.nodes.new("GeometryNodeSetShadeSmooth")
        ss.domain = "EDGE"
        ng.links.new(ea.outputs["Unsigned Angle"], cmp_.inputs[0])
        ng.links.new(gi.outputs[0], ss.inputs["Geometry"])
        ng.links.new(cmp_.outputs[0], ss.inputs["Shade Smooth"])
        ng.links.new(ss.outputs[0], go.inputs[0])
    md = o.modifiers.new("Smooth by Angle", "NODES")
    md.node_group = ng
    md.use_pin_to_last = True
    return md


def _drum(name, smooth_by_angle=True):
    bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=1.0, depth=1.4)
    o = bpy.context.active_object
    o.name = name
    for p in o.data.polygons:
        p.use_smooth = True
    if smooth_by_angle:
        _smooth_by_angle(o)
    return o


@check
def subdividing_modifiers_keep_the_shading():
    M, G = mod.materials, mod.geo_groups
    for adder, label in ((lambda ob: M.add_streak_modifier(ob, subdivide=3), "Gravity Streaks"),
                         (lambda ob: M.add_edge_attribute_modifier(ob, subdivide=3), "Edge Attribute")):
        for sba in (True, False):                                 # auto smooth, and plain Shade Smooth
            o = _drum(f"{label} {sba}", sba)
            ref = _eval_copy(o)
            md = adder(o)
            names = [m.name for m in o.modifiers]
            assert M.modifier_order_ok(o) and md.use_pin_to_last, names
            if sba:
                assert names.index("Smooth by Angle") < names.index(md.name), f"Grit must come after it: {names}"
            got = _eval_copy(o)
            assert len(got.polygons) > 20 * len(ref.polygons), "the modifier still subdivides"
            mx, mean = _shading_deviation(ref, got)
            if G.HAS_SET_NORMAL:
                assert mx < 2.5 and mean < 0.3, f"{label}, Smooth by Angle {sba}: shading changed by {mx:.2f} / {mean:.3f} deg"
                G.set_modifier_input(md, "Keep Shading", False)
                o.update_tag()
                off = _shading_deviation(ref, _eval_copy(o))
                assert off[0] > 3.5, f"Keep Shading off gives the facet look ({off})"
                G.set_modifier_input(md, "Keep Shading", True)
            else:
                assert mx > 3.5, "Blender 4.2 cannot set normals in Geometry Nodes: the facet look is expected"
            if sba:                                                 # a modifier the user adds later stays in front
                o.modifiers.new("Bevel", "BEVEL")
                names = [m.name for m in o.modifiers]
                assert names.index("Bevel") < names.index("Smooth by Angle") < names.index(md.name), names
                assert M.modifier_order_ok(o)
    # the layout of the reported file: Grit's modifier unpinned, in front of a pinned Smooth by Angle
    o = _drum("Reported")
    ref = _eval_copy(o)
    md = G.add_modifier(o, G.edge_attribute(), "Grit Edge Attribute")
    G.set_modifier_input(md, "Subdivide", 3)
    assert [m.name for m in o.modifiers] == ["Grit Edge Attribute", "Smooth by Angle"] and not M.modifier_order_ok(o)
    bpy.context.view_layer.objects.active = o
    assert OPS().order_modifiers() == {"FINISHED"}
    assert [m.name for m in o.modifiers] == ["Smooth by Angle", "Grit Edge Attribute"] and M.modifier_order_ok(o)
    if G.HAS_SET_NORMAL:
        assert _shading_deviation(ref, _eval_copy(o))[0] < 2.5
    # flat-shaded objects stay flat
    c = cube("Flat")
    ref = _eval_copy(c)
    M.add_streak_modifier(c, subdivide=2)
    assert _shading_deviation(ref, _eval_copy(c))[0] < 0.5
    if bpy.app.version >= (5, 0, 0):                                # the real operator, run AFTER Grit's modifier
        o = _drum("Real", smooth_by_angle=False)
        md = M.add_streak_modifier(o, subdivide=3)
        bpy.context.view_layer.objects.active = o
        o.select_set(True)
        if bpy.ops.object.shade_auto_smooth() == {"FINISHED"}:
            names = [m.name for m in o.modifiers]
            assert names.index(md.name) == len(names) - 1 and M.modifier_order_ok(o), f"Blender put it in front: {names}"
            md.show_viewport = False
            ref = _eval_copy(o)
            md.show_viewport = True
            assert _shading_deviation(ref, _eval_copy(o))[0] < 2.5


def _open_edges(me):
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(me)
    n = sum(1 for e in bm.edges if len(e.link_faces) != 2)
    area = sum(f.calc_area() for f in bm.faces)
    bm.free()
    return n, area


def _corner_normals(me):
    import numpy as np
    a = np.empty(len(me.loops) * 3, np.float32)
    me.corner_normals.foreach_get("vector", a)
    return a.reshape(-1, 3)


def _bracket(name):
    """L profile, extruded: one concave edge, two six-sided caps."""
    import bmesh
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    prof = [(0, 0), (1.4, 0), (1.4, 0.5), (0.5, 0.5), (0.5, 1.4), (0, 1.4)]
    lo = [bm.verts.new((x, -0.6, z)) for x, z in prof]
    hi = [bm.verts.new((x, 0.6, z)) for x, z in prof]
    bm.faces.new(lo)
    bm.faces.new(hi[::-1])
    for i in range(6):
        bm.faces.new((lo[(i + 1) % 6], lo[i], hi[i], hi[(i + 1) % 6]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    return o


@check
def shading_bevel_rounds_edges_and_keeps_the_shape():
    import math
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    M, G = mod.materials, mod.geo_groups
    if not G.HAS_SET_NORMAL:                                    # Blender 4.2: no node to set normals
        assert G.shading_bevel() is None and M.add_shading_bevel_modifier(cube("None")) is None
        assert not OPS().add_shading_bevel.poll()
        return
    W = 0.2
    o = cube("Bevel")
    ref = _eval_copy(o)
    md = M.add_shading_bevel_modifier(o, Width=W)
    assert md.use_pin_to_last and M.modifier_order_ok(o)
    assert G.get_modifier_input(md, "UV Map") == "UVMap" and abs(G.get_modifier_input(md, "Width") - W) < 1e-6
    got = _eval_copy(o)
    # per face: the inner face, 4 strips, 8 corner triangles; per cube: 8 + 24 edge points + 24 inner points
    assert (len(got.vertices), len(got.polygons)) == (56, 78), (len(got.vertices), len(got.polygons))
    opened, area = _open_edges(got)
    assert opened == 0 and abs(area - 24.0) < 1e-4, f"the pieces must weld into the same closed surface: {opened}, {area}"
    ref.calc_loop_triangles()
    bvh = BVHTree.FromPolygons([v.co.copy() for v in ref.vertices], [tuple(t.vertices) for t in ref.loop_triangles])
    assert max(bvh.find_nearest(v.co)[3] for v in got.vertices) < 1e-5, "every new point lies on the old surface"
    cn = _corner_normals(got)
    uv = got.uv_layers["UVMap"].data
    ruv = ref.uv_layers["UVMap"].data
    mask = got.attributes[G.BEVEL_ATTR].data
    seen = set()
    for p in got.polygons:
        fn = Vector(p.normal)
        rp = ref.polygons[ref.loop_triangles[bvh.find_nearest(p.center)[2]].polygon_index]
        # the old face's UVs are an affine function of the position: UV = uv0 + a * (uv1 - uv0) + b * (uv3 - uv0)
        c0, c1, c3 = (ref.vertices[rp.vertices[i]].co for i in (0, 1, 3))
        u0, u1, u3 = (Vector(ruv[rp.loop_indices[i]].uv) for i in (0, 1, 3))
        for li in p.loop_indices:
            co = got.vertices[got.loops[li].vertex_index].co
            a = (co - c0).dot(c1 - c0) / (c1 - c0).length_squared
            bb = (co - c0).dot(c3 - c0) / (c3 - c0).length_squared
            want = u0 + a * (u1 - u0) + bb * (u3 - u0)
            assert (Vector(uv[li].uv) - want).length < 1e-5, f"UV moved: {tuple(uv[li].uv)} != {tuple(want)} at {tuple(co)}"
            n = Vector(cn[li])
            on_edge = sorted(abs(abs(x) - 1.0) < 1e-5 for x in co)      # how many coordinates sit on the cube's hull
            k = sum(on_edge)
            if k == 1:                                                  # inside the face: at least W from every edge
                assert n.angle(fn) < 1e-3 and mask[li].value < 1e-4, "the inside of a face keeps its normal"
                assert max(abs(x) for x in co) > 1.0 - 1e-5 and sorted(abs(x) for x in co)[1] <= 1.0 - W + 1e-5
                seen.add("inner")
            elif k == 2:                                                # on an edge: halfway between the two faces
                assert abs(math.degrees(n.angle(fn)) - 45.0) < 0.05 and mask[li].value > 0.999
                seen.add("edge")
            else:                                                       # the cube's corner: all three faces
                assert abs(math.degrees(n.angle(fn)) - 54.7356) < 0.05
                seen.add("corner")
    assert seen == {"inner", "edge", "corner"}
    # Strength 0.5 halves the turn at the edge; Corner 0 mitres (no corner triangles); Width 0 changes nothing
    G.set_modifier_input(md, "Strength", 0.5)
    got = _eval_copy(o)
    cn = _corner_normals(got)
    turns = [math.degrees(Vector(cn[li]).angle(Vector(p.normal))) for p in got.polygons for li in p.loop_indices]
    assert abs(max(turns) - 0.5 * 54.7356) < 2.0 and min(turns) < 1e-2, max(turns)
    G.set_modifier_input(md, "Strength", 1.0)
    G.set_modifier_input(md, "Corner", 0.0)
    got = _eval_copy(o)
    assert (len(got.vertices), len(got.polygons)) == (32, 30) and _open_edges(got)[0] == 0
    G.set_modifier_input(md, "Corner", 1.0)
    G.set_modifier_input(md, "Width", 0.0)
    got = _eval_copy(o)
    assert (len(got.vertices), len(got.polygons)) == (8, 6) and _shading_deviation(ref, got)[0] < 0.01
    # a width larger than the faces is limited, not folded over
    G.set_modifier_input(md, "Width", 5.0)
    got = _eval_copy(o)
    opened, area = _open_edges(got)
    assert opened == 0 and abs(area - 24.0) < 1e-4

    # a drum under Smooth by Angle: only the two rims are bevelled, and the bevel runs round them without facets
    d = _drum("BevelDrum")
    ref = _eval_copy(d)
    md = M.add_shading_bevel_modifier(d, Width=0.1)
    assert [m.name for m in d.modifiers] == ["Smooth by Angle", md.name]
    got = _eval_copy(d)
    opened, area = _open_edges(got)
    assert opened == 0 and abs(area - _open_edges(ref)[1]) < 1e-4
    cn = _corner_normals(got)
    mask = got.attributes[G.BEVEL_ATTR].data
    rim = {}
    for p in got.polygons:
        for li in p.loop_indices:
            co = got.vertices[got.loops[li].vertex_index].co
            if mask[li].value > 0.5:
                assert abs(abs(co.z) - 0.7) < 1e-5, "only the rims are bevelled"
                assert abs(abs(cn[li][2]) - math.sin(math.radians(45.0))) < 0.03, cn[li]
                rim.setdefault(tuple(round(x, 4) for x in co), []).append(Vector(cn[li]))
            elif abs(p.normal.z) < 0.5 and abs(co.z) < 0.7 - 0.1 + 1e-5:
                radial = Vector((co.x, co.y, 0.0)).normalized()
                assert Vector(cn[li]).angle(radial) < math.radians(0.6), "the wall keeps its smooth shading"
    assert len(rim) >= 64 and max(a.angle(b) for ns in rim.values() for a in ns for b in ns) < math.radians(2.5), \
        "faces that meet on the rim agree on the normal there"
    # Flatten: the same drum as flat facets with soft bands between them
    G.set_modifier_input(md, "Flatten", 1.0)
    G.set_modifier_input(md, "Min Angle", math.radians(3.0))
    got = _eval_copy(d)
    cn = _corner_normals(got)
    mask = got.attributes[G.BEVEL_ATTR].data
    walls = [p for p in got.polygons if abs(p.normal.z) < 0.5]
    assert max(Vector(cn[li]).angle(Vector(p.normal)) for p in walls for li in p.loop_indices if mask[li].value < 0.5) < 1e-3
    assert any(mask[li].value > 0.5 and abs(got.vertices[got.loops[li].vertex_index].co.z) < 0.65
               for p in walls for li in p.loop_indices), "the edges between the facets are bevelled now"

    # an inner (concave) edge is bevelled too, unless Concave is off; six-sided caps work
    br = _bracket("BevelBracket")
    md = M.add_shading_bevel_modifier(br, Width=0.08)
    def concave_bevelled():
        me = _eval_copy(br)
        assert _open_edges(me)[0] == 0
        mk = me.attributes[G.BEVEL_ATTR].data
        return any(mk[li].value > 0.5 and abs(v.co.x - 0.5) < 1e-5 and abs(v.co.z - 0.5) < 1e-5 and abs(v.co.y) < 0.55
                   for p in me.polygons for li in p.loop_indices for v in [me.vertices[me.loops[li].vertex_index]])
    assert concave_bevelled()
    G.set_modifier_input(md, "Concave", False)
    assert not concave_bevelled()

    # with the other Grit modifiers: order, edge distances carried over exactly, shading kept through a subdivision
    c = cube("BevelStack")
    M.add_streak_modifier(c, subdivide=2)
    M.add_edge_distance_modifier(c)
    md = M.add_shading_bevel_modifier(c, Width=W)
    assert [m.node_group.name for m in c.modifiers] == [G.NG_EDGE_DIST, G.NG_BEVEL, G.NG_STREAKS], [m.name for m in c.modifiers]
    streaks = c.modifiers[2]
    streaks.show_viewport = False
    got = _eval_copy(c)
    ed = got.attributes[G.EDGE_D_ATTR].data
    for p in got.polygons:
        for li in p.loop_indices:
            co = got.vertices[got.loops[li].vertex_index].co
            dist = 1.0 - sorted(abs(x) for x in co)[1]                  # distance to the nearest cube edge
            assert abs(min(ed[li].color) - 1.0 - dist) < 1e-4, f"edge distance {min(ed[li].color) - 1.0} != {dist} at {tuple(co)}"
    streaks.show_viewport = True
    sub = _eval_copy(c)
    assert len(sub.polygons) > 4 * len(got.polygons)
    dev = _shading_deviation(got, sub)
    assert dev[0] < 2.5, f"the subdivision after the bevel changed the shading by {dev}"

    # the operator: automatic width, sliders drawn, and a second run keeps the settings
    c2 = cube("BevelOp", size=4.0)
    bpy.context.view_layer.objects.active = c2
    for ob in bpy.context.selected_objects:
        ob.select_set(False)
    c2.select_set(True)
    assert OPS().add_shading_bevel() == {"FINISHED"}
    md = M.shading_bevel_modifier(c2)
    assert abs(G.get_modifier_input(md, "Width") - 0.06) < 1e-6
    G.set_modifier_input(md, "Width", 0.11)
    c2.data.uv_layers.new(name="Second")
    assert OPS().add_shading_bevel() == {"FINISHED"}
    assert abs(G.get_modifier_input(md, "Width") - 0.11) < 1e-6 and G.get_modifier_input(md, "UV Map 2") == "Second"


def _bake_state():
    """Everything a bake changes while it runs and has to put back."""
    sc = bpy.context.scene
    bk = sc.render.bake
    return (sc.render.engine, sc.cycles.samples, sc.cycles.device, bk.use_selected_to_active, bk.target, bk.margin,
            sorted(o.name for o in bpy.data.objects), sorted(m.name for m in bpy.data.meshes),
            sorted((o.name, o.hide_render, o.select_get()) for o in bpy.data.objects),
            sorted((m.name, len(m.node_tree.nodes), len(m.node_tree.links)) for m in bpy.data.materials if m.node_tree),
            sorted((o.name, md.name, md.show_viewport) for o in bpy.data.objects for md in o.modifiers))


@check
def shading_bevel_bakes_into_the_normal_map():
    import numpy as np
    from mathutils import Vector
    M, G, BK = mod.materials, mod.geo_groups, mod.bake
    if not G.HAS_SET_NORMAL:
        return
    R = 128

    def blue(path):
        img = bpy.data.images.load(path)
        px = np.array(img.pixels[:]).reshape(img.size[1], img.size[0], -1)[..., 2]
        bpy.data.images.remove(img)
        return px

    o = cube("NBevel")
    mod.nodeutils.ensure_material(o)
    md = M.add_shading_bevel_modifier(o, Width=0.25)
    before = _bake_state()
    res = BK.bake_pbr(o, os.path.join(OUT, "bevel_n"), resolution=R, samples=2, maps=("normal", "base_color"),
                      game_asset=True)
    assert res.get("baked_from") == "high"
    ga = bpy.data.objects[res["game_asset"]]
    assert len(ga.data.polygons) == 6 and not ga.modifiers, "the game-ready copy has no bevel faces"
    assert md.show_viewport and not [x.name for x in list(bpy.data.objects) + list(bpy.data.meshes) if "__grit" in x.name]
    b = blue(res["normal"])
    uv = ga.data.uv_layers[0].data
    for p in ga.data.polygons:
        uvs = [Vector(uv[li].uv) for li in p.loop_indices]
        c = sum(uvs, Vector((0.0, 0.0))) / len(uvs)
        assert b[int(c.y * R), int(c.x * R)] > 0.985, "the middle of a face stays flat"
        for i in range(4):
            mid = (uvs[i] + uvs[(i + 1) % 4]) / 2
            near = mid + (c - mid) * 0.07                    # just inside the edge; the bevel covers a quarter
            assert b[int(near.y * R), int(near.x * R)] < 0.93, \
                f"no bevel in the normal map at the edge: blue {b[int(near.y * R), int(near.x * R)]:.3f}"
    # switched off: the map is flat and the copy carries the bevel faces instead
    res = BK.bake_pbr(o, os.path.join(OUT, "bevel_off"), resolution=R, samples=2, maps=("normal",), game_asset=True,
                      clean_mesh=False)
    assert "baked_from" not in res and len(bpy.data.objects[res["game_asset"]].data.polygons) == 78
    assert blue(res["normal"]).min() > 0.97
    bpy.data.objects.remove(bpy.data.objects[res["game_asset"]])
    assert _bake_state()[:6] == before[:6]
    # a shared set: one object with the bevel, one without
    o2 = cube("NPlain", loc=(3, 0, 0))
    o2.data.materials.append(o.data.materials[0])
    res = BK.bake_set([o, o2], os.path.join(OUT, "bevel_set"), "Pair", resolution=R, samples=2, maps=("normal",))
    assert res.get("baked_from") == "high"
    assert [len(bpy.data.objects[n].data.polygons) for n in res["game_assets"]] == [6, 6]
    b = blue(res["normal"])
    assert (b < 0.93).mean() > 0.02 and (b > 0.985).mean() > 0.2, "bevel on one object, flat on the other"
    assert md.show_viewport and not [x.name for x in bpy.data.objects if "__grit" in x.name]


def _px(path):
    import numpy as np
    img = bpy.data.images.load(path)
    px = np.array(img.pixels[:]).reshape(img.size[1], img.size[0], -1)
    bpy.data.images.remove(img)
    return px


@check
def bake_onto_the_clean_mesh_matches_baking_the_object_itself():
    """Gravity Streaks subdivides. Baked onto the clean mesh the copy keeps the 6 faces, and the maps are the same
    as when the subdivided object is baked onto itself."""
    import numpy as np
    M, G, BK = mod.materials, mod.geo_groups, mod.bake
    o = cube("Clean")
    M.apply_hard_surface(o, "RUSTED_INDUSTRIAL")
    md = M.add_streak_modifier(o, subdivide=2)
    maps = ("base_color", "roughness", "normal", "ao")
    kw = dict(resolution=128, samples=8, maps=maps, game_asset=True)
    res = BK.bake_pbr(o, os.path.join(OUT, "clean_off"), clean_mesh=False, **kw)
    assert "baked_from" not in res and len(bpy.data.objects[res["game_asset"]].data.polygons) == 6 * 16
    ref = {k: _px(res[k]) for k in maps}
    before = _bake_state()
    res = BK.bake_pbr(o, os.path.join(OUT, "clean_on"), **kw)
    ga = bpy.data.objects[res["game_asset"]]
    assert res.get("baked_from") == "high" and len(ga.data.polygons) == 6, len(ga.data.polygons)
    assert md.show_viewport and not [x.name for x in list(bpy.data.objects) + list(bpy.data.meshes) if "__grit" in x.name]
    assert _bake_state()[:6] == before[:6]
    for k in maps:
        got = _px(res[k])
        diff = float(np.abs(got[..., :3] - ref[k][..., :3]).mean())
        assert diff < 0.03, f"{k}: baked onto the clean mesh differs from the object's own bake by {diff:.4f}"
    ao = _px(res["ao"])[..., 0]
    assert ao.mean() > 0.8, f"the copies occlude each other: AO {ao.mean():.3f}"


@check
def high_poly_bakes_onto_low_poly():
    import numpy as np
    from mathutils import Vector
    BK = mod.bake
    low = cube("Low")
    assert not low.data.materials
    high = cube("High")
    bev = high.modifiers.new("Bevel", "BEVEL")
    bev.width, bev.segments = 0.25, 4
    for p in high.data.polygons:
        p.use_smooth = True
    mat = bpy.data.materials.new("Red")
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (0.8, 0.05, 0.02, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.3
    high.data.materials.append(mat)
    R = 128
    before = _bake_state()
    try:
        BK.bake_pbr(low, os.path.join(OUT, "h2l"), resolution=R, samples=2, maps=("base_color",))
        raise AssertionError("a low-poly without a material baked without sources")
    except RuntimeError:
        pass
    res = BK.bake_pbr(low, os.path.join(OUT, "h2l"), resolution=R, samples=4, maps=("base_color", "normal", "roughness"),
                      game_asset=True, sources=[high], file_format="TARGA", engine="UNREAL")
    assert res.get("baked_from") == "high" and all(res[k].endswith(".tga") and os.path.isfile(res[k])
                                                   for k in ("base_color", "normal", "roughness"))
    assert all(v.endswith(".tga") and os.path.isfile(v) for v in res["engine_files"].values()), res["engine_files"]
    assert not low.data.materials and not [m.name for m in bpy.data.materials if "__grit" in m.name]
    assert not high.hide_render and _bake_state()[:6] == before[:6]
    ga = bpy.data.objects[res["game_asset"]]
    assert len(ga.data.polygons) == 6 and ga.data.materials[0].get("grit_baked")
    col, nrm, rough = (_px(res[k]) for k in ("base_color", "normal", "roughness"))
    uv = ga.data.uv_layers[0].data
    for p in ga.data.polygons:
        uvs = [Vector(uv[li].uv) for li in p.loop_indices]
        c = sum(uvs, Vector((0.0, 0.0))) / len(uvs)
        y, x = int(c.y * R), int(c.x * R)
        assert col[y, x, 0] > 0.8 and col[y, x, 1] < 0.3, f"the source's colour did not arrive: {col[y, x]}"
        assert abs(rough[y, x, 0] - 0.3) < 0.05 and nrm[y, x, 2] > 0.98
        mid = (uvs[0] + uvs[1]) / 2
        near = mid + (c - mid) * 0.08
        assert nrm[int(near.y * R), int(near.x * R), 2] < 0.95, "the high-poly bevel is not in the normal map"
    # the operator: high-poly selected, low-poly active
    s = settings()
    s.bake_scope, s.bake_output, s.bake_file_format, s.bake_engine = "HIGH_LOW", os.path.join(OUT, "h2l_op"), "TIFF", "NONE"
    s.bake_resolution, s.bake_samples, s.bake_game_asset, s.bake_make_material = "256", 2, False, False
    for m in BK.MAPS + BK.OPTIONAL_MAPS:
        setattr(s, "bake_" + m, m in ("base_color", "height"))
    for ob in bpy.context.selected_objects:
        ob.select_set(False)
    high.select_set(True)
    low.select_set(True)
    bpy.context.view_layer.objects.active = low
    assert OPS().bake_pbr() == {"FINISHED"}
    assert _px(os.path.join(OUT, "h2l_op", "Low_base_color.tif"))[128, 128, 0] > 0.8
    assert os.path.isfile(os.path.join(OUT, "h2l_op", "Low_height.tif"))
    low.select_set(False)
    bpy.context.view_layer.objects.active = high
    try:
        OPS().bake_pbr()
        raise AssertionError("baked without a low-poly target")
    except RuntimeError as e:
        assert "low-poly" in str(e)
    s.bake_scope, s.bake_file_format = "ACTIVE", "PNG"


@check
def faces_fit_onto_a_trim_strip():
    import bmesh
    import numpy as np
    U, T = mod.uvtools, mod.trim

    def strip(name, loc=(0, 0, 0)):
        """Four 2 x 2 quads in a row (8 x 2), unwrapped upright: turned a quarter, small, off in a corner."""
        me = bpy.data.meshes.new(name)
        bm = bmesh.new()
        vs = [[bm.verts.new((x * 2.0, y * 2.0, 0.0)) for x in range(5)] for y in range(2)]
        uvl = bm.loops.layers.uv.new("UVMap")
        for x in range(4):
            f = bm.faces.new((vs[0][x], vs[0][x + 1], vs[1][x + 1], vs[1][x]))
            for l in f.loops:
                l[uvl].uv = (0.3 - l.vert.co.y * 0.05, 0.1 + l.vert.co.x * 0.05)
        bm.to_mesh(me)
        bm.free()
        o = bpy.data.objects.new(name, me)
        o.location = loc
        bpy.context.scene.collection.objects.link(o)
        return o

    def uvs(o):
        a = np.empty(len(o.data.loops) * 2, np.float32)
        o.data.uv_layers["UVMap"].data.foreach_get("uv", a)
        return a.reshape(-1, 2)

    def signed_area(uv):
        q = uv.reshape(-1, 4, 2)
        return float(sum(0.5 * np.sum(f[:, 0] * np.roll(f[:, 1], -1) - np.roll(f[:, 0], -1) * f[:, 1]) for f in q))

    o = strip("TrimStrip")
    was = signed_area(uvs(o))
    assert U.fit_to_strip(o, 0.25, 0.5, aspect=2.0) == 1
    uv = uvs(o)
    assert abs(uv[:, 1].min() - 0.25) < 1e-6 and abs(uv[:, 1].max() - 0.5) < 1e-6, "the island spans the strip"
    # 2 units of height take 0.25 of V, so 8 units of length take 1.0 of a square sheet and 0.5 of a 2:1 sheet
    assert abs(uv[:, 0].min()) < 1e-6 and abs(uv[:, 0].max() - 0.5) < 1e-6, uv[:, 0].max()
    assert signed_area(uv) * was > 0, "the faces must not be mirrored"
    first = uv.copy()
    U.fit_to_strip(o, 0.25, 0.5, aspect=2.0, flip=True)
    assert np.allclose(uvs(o)[:, 1], 0.75 - first[:, 1], atol=1e-6) and signed_area(uvs(o)) * was > 0
    U.fit_to_strip(o, 0.0, 1.0, aspect=1.0, turn=True)                 # the short side along U
    uv = uvs(o)
    assert abs(uv[:, 1].max() - 1.0) < 1e-6 and abs(uv[:, 0].max() - 0.25) < 1e-6
    # the operator in Edit Mode: only the selected faces move; the rows of a Grit sheet come from the setting
    s = settings()
    s.trim_fit_row, s.trim_fit_aspect = "CARD", 2.0
    bpy.context.view_layer.objects.active = o
    for ob in bpy.context.selected_objects:
        ob.select_set(False)
    o.select_set(True)
    before = uvs(o).copy()
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        bm = bmesh.from_edit_mesh(o.data)
        for i, f in enumerate(bm.faces):
            f.select = i < 2
        bmesh.update_edit_mesh(o.data)
        assert OPS().trim_fit() == {"FINISHED"}
        assert OPS().trim_fit(unwrap=True) == {"FINISHED"}
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    uv = uvs(o)
    assert np.allclose(uv[8:], before[8:], atol=1e-6), "faces that were not selected moved"
    assert abs(uv[:8, 1].min() - T.CARD_ROW[0]) < 1e-5 and abs(uv[:8, 1].max() - T.CARD_ROW[1]) < 1e-5
    span = T.CARD_ROW[1] - T.CARD_ROW[0]
    assert abs((uv[:8, 0].max() - uv[:8, 0].min()) - span * 2.0 / 2.0) < 2e-3, "4 x 2 units on a 2:1 sheet"
    s.trim_fit_row, s.trim_fit_v_min, s.trim_fit_v_max = "CUSTOM", 0.5, 0.5
    try:
        OPS().trim_fit()
        raise AssertionError("a strip without height was accepted")
    except RuntimeError:
        pass
    s.trim_fit_row = "WRAP"
    mod.ui.draw_trims(_Layout(), bpy.context) if "_Layout" in globals() else None


@check
def repetition_breaker_changes_the_pattern_not_the_look():
    import numpy as np
    M = mod.materials
    path = mod.library.default_map("grunge", "imperfection")
    pics = {}
    for amount in (0.0, 1.0):
        o = cube(f"Rep{amount}", size=8.0)
        M.ensure_material(o) if hasattr(M, "ensure_material") else mod.nodeutils.ensure_material(o)
        M.add_imperfection_layer(o, path, scale=1.0, break_tiling=amount)
        nt = o.data.materials[0].node_tree
        imgs = [n for n in nt.nodes if n.bl_idname == "ShaderNodeTexImage"]
        assert len(imgs) == (2 if amount else 1) and len({n.image for n in imgs}) == 1
        res = mod.bake.bake_pbr(o, os.path.join(OUT, f"rep{int(amount)}"), resolution=128, samples=2, maps=("roughness",))
        pics[amount] = _px(res["roughness"])[..., 0]
        bpy.data.objects.remove(o)
    a, b = pics[0.0], pics[1.0]
    assert float(np.abs(a - b).mean()) > 0.01, "the second copy of the map is not mixed in"
    assert abs(float(a.mean()) - float(b.mean())) < 0.05 and abs(float(a.std()) - float(b.std())) < 0.05, \
        f"the layer's overall look changed: mean {a.mean():.3f} / {b.mean():.3f}, spread {a.std():.3f} / {b.std():.3f}"
    # the operators switch it on by default
    o = cube("RepOp")
    bpy.context.view_layer.objects.active = o
    assert OPS().apply_hard_surface(preset="RUSTED_INDUSTRIAL") == {"FINISHED"}
    assert any(n.label == "Grit Repetition Mix" for n in o.data.materials[0].node_tree.nodes)


@check
def bake_runs_in_steps_and_can_be_cancelled():
    """The bake as the operator drives it: step by step, stopped in the middle, and with Blender's bake job
    stood in for (there is no window in a test run)."""
    import types
    M, G, BK, O = mod.materials, mod.geo_groups, mod.bake, mod.operators
    assert BK.bake_device("CPU") == "CPU" and BK.bake_device("GPU") == "GPU"
    assert BK.bake_device("AUTO") == ("GPU" if BK.gpu_available() else "CPU")
    o = cube("Steps")
    M.apply_hard_surface(o, "SCIFI_HULL")
    if G.HAS_SET_NORMAL:
        M.add_shading_bevel_modifier(o, Width=0.2)
    before = _bake_state()
    kw = dict(resolution=64, samples=1, maps=("base_color", "normal", "ao"), game_asset=True)
    # stopped while the second map is being baked: everything is as it was
    gen = BK.bake_pbr_steps(o, os.path.join(OUT, "steps"), **kw)
    seen = []
    for step in gen:
        seen.append(step.text)
        if isinstance(step, BK.Bake):
            if "normal" in step.text:
                break
            step.run()
    gen.close()
    assert any("base color" in t for t in seen) and _bake_state() == before, "a cancelled bake leaves traces"
    # a bake that fails: the error arrives, and the scene is restored
    gen = BK.bake_pbr_steps(o, os.path.join(OUT, "steps"), **kw)

    def failing(step):
        if isinstance(step, BK.Bake) and "normal" in step.text:
            step.run = lambda *a: (_ for _ in ()).throw(RuntimeError("no memory"))
    try:
        BK.run_steps(gen, progress=failing)
        raise AssertionError("the bake error was swallowed")
    except RuntimeError as e:
        assert "no memory" in str(e)
    assert _bake_state() == before
    # progress: fractions rise from 0 towards 1, one Step per map
    marks = []
    res = BK.run_steps(BK.bake_pbr_steps(o, os.path.join(OUT, "steps"), **kw),
                       progress=lambda st: marks.append((type(st).__name__, st.text, st.fraction)))
    fr = [f for k, _t, f in marks if k == "Step"]
    assert len(fr) == 3 and fr == sorted(fr) and fr[0] == 0.0 and fr[-1] < 1.0, marks
    copy = bpy.data.objects[res["game_asset"]]
    copy_mesh = copy.data
    bpy.data.objects.remove(copy)
    bpy.data.meshes.remove(copy_mesh)
    for m in [m for m in bpy.data.materials if m.get("grit_baked")]:
        bpy.data.materials.remove(m)

    # the operator's modal loop, with the bake job faked: 'INVOKE_DEFAULT' bakes at once but reports a running
    # job, which "ends" two timer ticks later
    Op = O.GRIT_OT_bake_pbr
    s = settings()
    s.bake_output = os.path.join(OUT, "modal")
    s.bake_resolution, s.bake_samples = "256", 1
    for m in BK.MAPS + BK.OPTIONAL_MAPS:
        setattr(s, "bake_" + m, m in ("base_color", "normal", "ao"))
    s.bake_scope, s.bake_game_asset, s.bake_device = "ACTIVE", False, "CPU"
    s.bake_engine, s.bake_directx_normal, s.bake_uv_map, s.bake_uv_mode = "NONE", False, "", "EXISTING"
    s.bake_make_material, s.bake_vertex_masks, s.bake_clean_mesh, s.bake_background = False, False, True, True
    s.bake_file_format = "PNG"
    bpy.context.view_layer.objects.active = o
    job = {"ticks": 0, "launched": 0, "cancel_at": None}
    real_run, real_job = BK.Bake.run, O._job_running

    def fake_run(self, mode="EXEC_DEFAULT"):
        real_run(self, "EXEC_DEFAULT")
        if mode != "INVOKE_DEFAULT":
            return {"FINISHED"}
        job["launched"] += 1
        job["ticks"] = 2
        return {"RUNNING_MODAL"}

    def fake_job():
        return job["ticks"] > 0

    class Shim:
        modal, _end, _plan, cancel = Op.modal, Op._end, Op._plan, Op.cancel
        _timer = None

        def __init__(self):
            self.said = []

        def report(self, kind, text):
            self.said.append((next(iter(kind)), text))

    def drive(cancel_at=None):
        op = Shim()
        plan = op._plan(bpy.context)
        assert plan is not None, op.said
        op._gen, op._finish = plan
        op._waiting, op._idle = False, 0
        O._BAKE.update(running=True, done=False, cancelled=False)
        job.update(ticks=0, launched=0)
        timer = types.SimpleNamespace(type="TIMER")
        assert op.modal(bpy.context, types.SimpleNamespace(type="MOUSEMOVE")) == {"PASS_THROUGH"}
        statuses = []
        for _tick in range(400):
            if job["ticks"] > 0:
                job["ticks"] -= 1
                if job["ticks"] == 0:
                    if cancel_at is not None and job["launched"] >= cancel_at:
                        O._on_bake_cancel()             # Esc in Blender's job
                    else:
                        O._on_bake_done()
            out = op.modal(bpy.context, timer)
            statuses.append(bpy.context.window_manager.grit_bake_status)
            if out != {"PASS_THROUGH"}:
                return op, out, statuses, job["launched"]
        raise AssertionError("the modal loop never ended")

    BK.Bake.run, O._job_running = fake_run, fake_job
    try:
        op, out, statuses, launched = drive()
        assert out == {"FINISHED"} and launched == 4, (out, launched, op.said)    # layout + three maps
        assert any("normal (2 of 3)" in t for t in statuses) and statuses[-1] == ""
        assert any(k == "INFO" and "baked 3 maps" in t for k, t in op.said), op.said
        now = _bake_state()
        assert not O._BAKE["running"] and now == before, [(a, b_) for a, b_ in zip(before, now) if a != b_]
        assert os.path.isfile(os.path.join(OUT, "modal", "Steps_normal.png"))
        os.remove(os.path.join(OUT, "modal", "Steps_ao.png"))
        op, out, statuses, launched = drive(cancel_at=3)                          # Esc during the normal map
        assert out == {"CANCELLED"} and launched == 3 and statuses[-1] == ""
        assert any("cancelled" in t for _k, t in op.said) and not O._BAKE["running"]
        assert _bake_state() == before and not os.path.isfile(os.path.join(OUT, "modal", "Steps_ao.png"))
        # the Stop button: the map in work is finished, then the bake ends
        O._BAKE.update(running=True, done=False, cancelled=False)
        assert OPS().bake_cancel() == {"FINISHED"} and O._BAKE["cancelled"]
        assert OPS().bake_cancel() == {"FINISHED"} and not O._BAKE["running"]     # pressed again: clears a stale state
    finally:
        BK.Bake.run, O._job_running = real_run, real_job
        O._BAKE.update(running=False, done=False, cancelled=False)
        O._watch_bake(False)
    # without a window the operator itself bakes in one go
    assert OPS().bake_pbr("INVOKE_DEFAULT") == {"FINISHED"}
    assert os.path.isfile(os.path.join(OUT, "modal", "Steps_ao.png")) and _bake_state() == before


class _Op:
    """Stands in for the operator properties layout.operator() returns; rejects unknown property names."""
    def __init__(self, rna):
        object.__setattr__(self, "_rna", rna)

    def __setattr__(self, k, v):
        assert k in self._rna.properties, f"operator {self._rna.identifier} has no property '{k}'"


class _Layout:
    """Stands in for a UILayout: checks that every property and operator a panel draws exists."""
    def __getattr__(self, name):
        def call(*a, **k):
            if name in ("prop", "prop_search", "template_icon_view", "template_ID", "prop_enum"):
                data, prop = a[0], a[1]
                if prop.startswith('["'):                       # custom property (a modifier input on 4.x)
                    assert prop[2:-2] in data.keys(), f"{type(data).__name__} has no custom property {prop}"
                else:
                    assert prop in data.bl_rna.properties, f"{type(data).__name__} has no property '{prop}'"
            if name == "operator":
                m, f = a[0].split(".")
                return _Op(getattr(getattr(bpy.ops, m), f).get_rna_type())
            return self if name in ("row", "column", "box", "split", "grid_flow", "column_flow") else None
        return call

    def __setattr__(self, k, v):
        pass


@check
def panels_draw():
    o = cube()
    mod.materials.apply_hard_surface(o, "SCIFI_HULL")
    emp = mod.decals.place_at(o, "CENTER", cell=0)
    mod.decals.place_at(o, "CENTER", cell=1)
    mod.materials.add_shading_bevel_modifier(o)             # its sliders are drawn in the Geometry section (4.5+)
    for active in (o, emp):
        bpy.context.view_layer.objects.active = active
        for label, fn, _opt in mod.ui.SECTIONS:
            fn(_Layout(), bpy.context)
    mod.ui.draw_about(_Layout(), bpy.context)


@check
def unregister_clean():
    mod.unregister()
    assert not hasattr(bpy.types.Scene, args.module)
    mod.register()


failed = [r for r in RESULTS if r[1]]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed on Blender {bpy.app.version_string}")
for name, tb in failed:
    print(" FAILED:", name, "-", tb.strip().splitlines()[-1])
mod.unregister()
sys.stdout.flush()
sys.stderr.flush()
if bpy.app.binary_path:
    sys.exit(1 if failed else 0)
# `bpy` from PyPI: the 4.2 module segfaults in interpreter teardown once any add-on has been registered (the
# original 0.3.0 does too), which would turn a green run red. Skip the teardown; the result is already printed.
os._exit(1 if failed else 0)
