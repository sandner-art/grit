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
