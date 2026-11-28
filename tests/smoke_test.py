# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless smoke test: registers the add-on and drives every feature once.

    blender -b --factory-startup --python tests/smoke_test.py
    python tests/smoke_test.py            # with the `bpy` module from PyPI

Options after `--`:  --module NAME (default grit)  --path DIR (folder that contains the add-on package)
Exit code 1 if any check fails.
"""
import argparse
import importlib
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
sys.path.insert(0, os.path.abspath(args.path))
mod = importlib.import_module(args.module)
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
