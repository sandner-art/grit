# SPDX-License-Identifier: GPL-3.0-or-later
"""Bake procedural materials to game-ready PBR maps with Cycles, plus a packed ORM texture."""

import json
import os
import shutil
import bpy
import numpy as np
from .nodeutils import find_principled, sock
from . import uvtools

MAPS = ("base_color", "roughness", "metallic", "normal", "ao", "height")
OPTIONAL_MAPS = ("emission",)   # v0.3: baked only when asked for (maps=MAPS + ("emission",))

# v0.5: engine texture sets, written to a sub-folder next to the generic maps. "copy": generic map -> file suffix;
# "pack": suffix -> the source of each channel (R, G, B, A). "1-roughness" is smoothness, a float is a constant.
ENGINES = {
    "UNREAL": dict(label="Unreal Engine", dir="unreal", prefix="T_",
                   copy={"base_color": "_BC", "normal_dx": "_N", "orm": "_ORM", "emission": "_E", "height": "_H"},
                   pack={}),
    "UNITY": dict(label="Unity URP / Built-in", dir="unity", prefix="",
                  copy={"base_color": "_BaseMap", "normal": "_Normal", "ao": "_Occlusion", "emission": "_Emission",
                        "height": "_Height"},
                  pack={"_MetallicSmoothness": ("metallic", "metallic", "metallic", "1-roughness")}),
    "UNITY_HDRP": dict(label="Unity HDRP", dir="unity_hdrp", prefix="",
                       copy={"base_color": "_BaseMap", "normal": "_Normal", "emission": "_Emission",
                             "height": "_Height"},
                       pack={"_MaskMap": ("metallic", "ao", 1.0, "1-roughness")}),
    "GODOT": dict(label="Godot / glTF", dir="godot", prefix="",
                  copy={"base_color": "_albedo", "normal": "_normal", "orm": "_orm", "emission": "_emission",
                        "height": "_height"},
                  pack={}),
}
GAME_COLLECTION = "Grit Game Assets"


def export_engine_set(engine, images, results, out_dir, prefix, resolution, report=print):
    """Write the baked maps again with one engine's names and channel packing. Returns {suffix: path}."""
    spec = ENGINES[engine]
    folder = os.path.join(out_dir, spec["dir"])
    os.makedirs(folder, exist_ok=True)
    base = spec["prefix"] + prefix
    out, missing = {}, []
    for key, suffix in spec["copy"].items():
        src = results.get(key)
        if isinstance(src, str) and os.path.exists(src):
            out[suffix] = os.path.join(folder, base + suffix + ".png")
            shutil.copyfile(src, out[suffix])
        elif key not in ("emission", "height"):
            missing.append(key)
    for suffix, channels in spec["pack"].items():
        need = {c.replace("1-", "") for c in channels if isinstance(c, str)}
        if not all(k in images for k in need):
            missing.append(f"{suffix[1:]} (needs {', '.join(sorted(need - set(images)))})")
            continue
        px = np.ones((resolution, resolution, 4), np.float32)
        for i, c in enumerate(channels):
            if isinstance(c, str):
                v = _pixels(images[c.replace("1-", "")])[..., 0]
                px[..., i] = 1.0 - v if c.startswith("1-") else v
            else:
                px[..., i] = c
        img = bpy.data.images.new(base + suffix, resolution, resolution, alpha=True, is_data=True)
        img.colorspace_settings.name = "Non-Color"
        img.alpha_mode = "CHANNEL_PACKED"      # alpha is data (smoothness), never premultiplied
        img.pixels.foreach_set(px.ravel())
        out[suffix] = os.path.join(folder, base + suffix + ".png")
        _save(img, out[suffix])
        bpy.data.images.remove(img)
    report(f"{spec['label']} set: {len(out)} files -> {folder}")
    if missing:
        report(f"Grit: warning: {spec['label']} set is incomplete, not baked: {', '.join(missing)}")
    return out


def _make_game_asset(obj, tmp, results, uv_name):
    """Turn the baked mesh copy into an export-ready object: modifiers applied (it is the evaluated mesh), only the
    baked UV layout left and named 'UVMap' (engines read UV channel 0), one slot with the baked image material."""
    me = tmp.data
    name = f"{obj.name}_game"
    old = bpy.data.objects.get(name)
    if old is not None and old.get("grit_game_asset") is not None and old != tmp:
        old_me = old.data
        bpy.data.objects.remove(old)
        if old_me.users == 0:
            bpy.data.meshes.remove(old_me)
    for m in [m for m in bpy.data.materials if m.get("grit_baked") == obj.name and m.users == 0]:
        bpy.data.materials.remove(m)
    for n in [l.name for l in me.uv_layers if l.name != uv_name]:
        me.uv_layers.remove(me.uv_layers[n])
    me.uv_layers[0].name = "UVMap"
    me.uv_layers[0].active = True
    me.uv_layers[0].active_render = True
    mat = build_baked_material(obj, dict(results, uv_map="UVMap"), name=f"{obj.name}_baked")
    mat["grit_baked"] = obj.name
    me.materials.clear()
    me.materials.append(mat)
    me.polygons.foreach_set("material_index", np.zeros(len(me.polygons), np.int32))
    for n in [a.name for a in me.attributes if a.name.startswith("grit_") and not a.is_required]:
        try:
            me.attributes.remove(me.attributes[n])
        except (RuntimeError, KeyError):
            pass
    me.update()
    tmp.name = name
    me.name = name
    tmp["grit_game_asset"] = obj.name
    tmp.hide_render = False
    coll = bpy.data.collections.get(GAME_COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(GAME_COLLECTION)
        bpy.context.scene.collection.children.link(coll)
    for c in list(tmp.users_collection):
        c.objects.unlink(tmp)
    coll.objects.link(tmp)
    return tmp


def _emit_source(mat, key):
    """Socket (or constant) that drives the given channel of the material's Principled BSDF."""
    if key == "_coverage":
        return (1.0, 1.0, 1.0, 1.0)
    bsdf, _ = find_principled(mat)
    if bsdf is None:
        return None
    if key == "height":
        n = bsdf.inputs["Normal"]
        if n.is_linked and n.links[0].from_node.bl_idname == "ShaderNodeBump":
            h = n.links[0].from_node.inputs["Height"]
            return h.links[0].from_socket if h.is_linked else 0.0
        return 0.0
    if key == "emission":
        return ("EMISSION", _emit_source_named(bsdf, ("Emission Color", "Emission")),
                _emit_source_named(bsdf, ("Emission Strength",)))
    name = {"base_color": "Base Color", "metallic": "Metallic", "roughness": "Roughness"}[key]
    inp = bsdf.inputs[name]
    if inp.is_linked:
        return inp.links[0].from_socket
    v = inp.default_value
    return tuple(v) if hasattr(v, "__len__") else float(v)


def _emit_source_named(bsdf, names):
    for n in names:
        inp = bsdf.inputs.get(n)
        if inp is not None:
            if inp.is_linked:
                return inp.links[0].from_socket
            v = inp.default_value
            return tuple(v) if hasattr(v, "__len__") else float(v)
    return 0.0


class _EmitRewire:
    """Temporarily route a channel into an Emission shader on every material of the object."""

    def __init__(self, mats, key):
        self.mats, self.key, self.saved = mats, key, []

    def __enter__(self):
        for mat in self.mats:
            nt = mat.node_tree
            bsdf, out = find_principled(mat)
            if out is None:
                continue
            src = _emit_source(mat, self.key)
            em = nt.nodes.new("ShaderNodeEmission")
            em.inputs["Strength"].default_value = 1.0
            col = em.inputs["Color"]
            if isinstance(src, tuple) and src and src[0] == "EMISSION":
                _, csrc, ssrc = src
                for inp, v in ((col, csrc), (em.inputs["Strength"], ssrc)):
                    if isinstance(v, bpy.types.NodeSocket):
                        nt.links.new(v, inp)
                    elif isinstance(v, tuple):
                        inp.default_value = v if inp.type == "RGBA" else sum(v[:3]) / 3.0
                    else:
                        inp.default_value = (v, v, v, 1.0) if inp.type == "RGBA" else v
                src = None
            elif isinstance(src, bpy.types.NodeSocket):
                nt.links.new(src, col)
            elif isinstance(src, tuple):
                col.default_value = src
            elif src is not None:
                col.default_value = (src, src, src, 1.0)
            surf = out.inputs["Surface"]
            old = surf.links[0].from_socket if surf.is_linked else None
            nt.links.new(em.outputs[0], surf)
            self.saved.append((nt, out, old, em))
        return self

    def __exit__(self, *exc):
        for nt, out, old, em in self.saved:
            if old is not None:
                nt.links.new(old, out.inputs["Surface"])
            nt.nodes.remove(em)


def ensure_uvs(obj, report=print):
    """Only for meshes with NO UV layer at all (v0.1 behaviour, kept): Smart UV Project on the object's own mesh.
    Never called when any UV layer exists, and bake_pbr never calls it on objects with modifiers (it unwraps a
    temporary evaluated copy instead, see bake_pbr)."""
    if obj.type != "MESH" or obj.data.uv_layers:
        return False
    _smart_project(obj)
    report("Grit: object had no UVs, created a Smart UV Project map")
    return True


def _smart_project(obj):
    ctx_obj = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=1.15192, island_margin=0.02)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.objects.active = ctx_obj


def _uv_values(mesh, name):
    layer = mesh.uv_layers.get(name)
    if layer is None:
        return None
    a = np.empty(len(mesh.loops) * 2, np.float32)
    layer.data.foreach_get("uv", a)
    return a.reshape(-1, 2)


def _face_int(mesh, name):
    at = mesh.attributes.get(name)
    if at is None or at.domain != "FACE":
        return None
    a = np.empty(len(at.data), np.int32)
    at.data.foreach_get("value", a)
    return a


def _pixels(img):
    a = np.empty(img.size[0] * img.size[1] * 4, dtype=np.float32)
    img.pixels.foreach_get(a)
    return a.reshape(img.size[1], img.size[0], 4)


def _save(img, path, fmt="PNG", depth="8"):
    img.filepath_raw = path
    img.file_format = fmt
    s = bpy.context.scene.render.image_settings
    old = (s.file_format, s.color_depth, s.color_mode)
    try:
        # Image.save() writes using the image's own buffer; for 16-bit we go through save_render
        # with view transform disabled so values are written unchanged.
        if depth == "16":
            s.file_format = fmt
            s.color_mode = "RGB"
            s.color_depth = "16"
            vs = bpy.context.scene.view_settings
            old_vt, old_look = vs.view_transform, vs.look
            vs.view_transform = "Standard"
            vs.look = "None"
            try:
                if hasattr(s, "color_management"):
                    s.color_management = "FOLLOW_SCENE"
                img.save_render(path, scene=bpy.context.scene)
            finally:
                vs.view_transform, vs.look = old_vt, old_look
        else:
            img.save()
    finally:
        s.file_format, s.color_depth, s.color_mode = old


def is_trim_mapped(mesh, uv_name):
    """True when the UV layer is a trim-sheet layout (Pipe Run 'UVMap' or a material carrying grit_trim)."""
    from .geo_groups import TRIM_UV, PIPE_ID_ATTR
    if uv_name == TRIM_UV and mesh.attributes.get(PIPE_ID_ATTR) is not None:
        return True
    if uv_name != TRIM_UV:
        return False
    return any(m is not None and m.get("grit_trim") for m in mesh.materials)


def safe_margin(mesh, uv_name, resolution, margin):
    """Largest bake margin (px) that cannot bleed into a neighbouring trim row / UV island.
    Trim sheet layouts: the gutter (resolution / 64). Pipe Run 'UVUnique': half the smallest band gap.
    Other layouts: the requested margin. Returns (margin, reason)."""
    from .geo_groups import UNIQUE_UV, PIPE_ID_ATTR
    from . import trim
    pid = _face_int(mesh, PIPE_ID_ATTR)
    if uv_name == UNIQUE_UV and pid is not None:
        npipe = max(1, len(set(pid[pid >= 0].tolist())))
        nclamp = max(1, int((pid < 0).sum()) // 6)
        gap = min(0.08 * 0.9 / npipe, 0.1 / nclamp)
        g = int(resolution * gap * 0.5)
        return max(1, min(margin, g)), f"UVUnique island gap {g}px"
    if is_trim_mapped(mesh, uv_name):
        g = int(resolution * trim.GUTTER)
        return max(1, min(margin, g)), f"trim gutter {g}px"
    return margin, "requested"


def _bake_op(tmp, **kw):
    # explicit context: the caller's override may still name the (now render-hidden) original object
    with bpy.context.temp_override(active_object=tmp, object=tmp, selected_objects=[tmp],
                                   selected_editable_objects=[tmp]):
        return bpy.ops.object.bake(**kw)


def _coverage(tmp, mats, uv_name, resolution):
    """Bool (H, W) mask of the texels whose centre lies on a face in uv_name (one 1-sample Emit bake, margin 0)."""
    scene = bpy.context.scene
    img = bpy.data.images.new("__grit_coverage", resolution, resolution, alpha=False, float_buffer=True, is_data=True)
    nodes = []
    old_samples = scene.cycles.samples
    try:
        for mat in mats:
            nt = mat.node_tree
            node = nt.nodes.new("ShaderNodeTexImage")
            node.image = img
            for n in nt.nodes:
                n.select = False
            node.select = True
            nt.nodes.active = node
            nodes.append((node, nt))
        scene.cycles.samples = 1
        with _EmitRewire(mats, "_coverage"):
            _bake_op(tmp, type="EMIT", margin=0, uv_layer=uv_name)
        return _pixels(img)[..., 0] > 0.5
    finally:
        scene.cycles.samples = old_samples
        for node, nt in nodes:
            nt.nodes.remove(node)
        bpy.data.images.remove(img)


def bake_pbr(obj, out_dir, resolution=1024, samples=16, margin=8, maps=MAPS, pack_orm=True,
             directx_normal=False, prefix=None, report=print, uv_map=None, trim_safe_margin=True,
             uv_mode="EXISTING", fill_gaps=True, engine="NONE", game_asset=False):
    """Bake the object's materials to PBR maps. Returns {map: filepath} plus 'uv_map', 'margin' info.

    v0.2 correctness rules:
    * the bake runs on a temporary object holding the *evaluated* mesh (modifiers / Geometry Nodes applied,
      GN-written UV maps and attributes kept); the user's object and its UVs are never modified;
    * an existing UV layer is never re-unwrapped (no Smart UV Project, pack or average). `uv_map` picks the layer
      (default: the evaluated mesh's active-render layer). Only when the evaluated mesh has no UVs at all is the
      temporary copy Smart-UV-projected; that copy is then kept as '<name>_bake_mesh' so the maps have matching
      geometry (an object without modifiers is unwrapped in place, as in v0.1);
    * margin uses EXTEND and is clamped to the trim gutter / island gap of trim layouts (safe_margin).

    v0.2.1:
    * the chosen layer is quality-checked (uvtools.uv_quality). Edit-mode Inset/Extrude leave zero-width UVs on the
      new walls, which bake as smeared texel rows. uv_mode 'AUTO' bakes such a layer (collapsed or overlapping
      UVs) into a new 'UVGame' layout instead, 'GAME' always does, 'EXISTING' only warns. The existing layers are
      still never modified: an object without modifiers (or with topology-preserving ones such as Grit Edge
      Distance) gets the extra 'UVGame' layer; when modifiers change the topology the evaluated copy is unwrapped and
      kept as '<name>_bake_mesh'. Trim layouts are never replaced;
    * fill_gaps: every texel outside the UV islands takes its nearest island texel (jump flood), so no black
      background reaches seams at lower mip levels (the "thin lines along edges" in game engines). Trim layouts keep
      the clamped EXTEND margin only. The height range is measured on covered texels only."""
    scene = bpy.context.scene
    out_dir = bpy.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    prefix = prefix or bpy.path.clean_name(obj.name)
    engine = engine if engine in ENGINES else None
    directx_normal = directx_normal or engine == "UNREAL"
    if obj.type == "MESH" and not obj.modifiers and not obj.data.uv_layers:
        ensure_uvs(obj, report)

    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    mesh = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
    mesh.name = f"{prefix}__grit_bake"
    tmp = bpy.data.objects.new(f"{prefix}__grit_bake", mesh)
    tmp.matrix_world = obj.matrix_world.copy()
    scene.collection.objects.link(tmp)
    keep_tmp = False
    if not mesh.uv_layers:
        if uv_mode in ("AUTO", "GAME"):
            uvtools.game_unwrap(tmp, uvtools.GAME_UV, resolution, max(margin, 2))
        else:
            _smart_project(tmp)
        keep_tmp = True
        if not game_asset:
            report(f"Grit: evaluated mesh has no UVs; baked onto an unwrapped copy kept as '{obj.name}_bake_mesh'")
    uv_name = uv_map or next((l.name for l in mesh.uv_layers if l.active_render), mesh.uv_layers[0].name)
    if uv_name not in mesh.uv_layers:
        bpy.data.objects.remove(tmp)
        bpy.data.meshes.remove(mesh)
        raise RuntimeError(f"UV map '{uv_name}' not found on the evaluated mesh ({[l.name for l in obj.data.uv_layers]})")
    trim_layout = is_trim_mapped(mesh, uv_name) or (uv_name == "UVUnique" and _face_int(mesh, "grit_pipe_id") is not None)
    quality = uvtools.uv_quality(mesh, uv_name)
    unwrap_info = None
    if not trim_layout and not keep_tmp and (uv_mode == "GAME" or (uv_mode == "AUTO" and uvtools.needs_unwrap(quality))):
        report(f"Grit: UV '{uv_name}': {uvtools.describe(quality)} -> baking into a new '{uvtools.GAME_UV}' layout")
        base = obj.data if obj.type == "MESH" else None
        same_topology = base is not None and all(
            len(getattr(base, k)) == len(getattr(mesh, k)) for k in ("vertices", "edges", "polygons", "loops"))
        if same_topology:
            # no modifiers, or only topology-preserving ones (Grit Edge Distance, Displace...): UV layers pass through
            bpy.data.objects.remove(tmp)
            bpy.data.meshes.remove(mesh)
            unwrap_info = uvtools.game_unwrap(obj, uvtools.GAME_UV, resolution, max(margin, 2))
            obj.data.update()
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
            mesh.name = f"{prefix}__grit_bake"
            tmp = bpy.data.objects.new(f"{prefix}__grit_bake", mesh)
            tmp.matrix_world = obj.matrix_world.copy()
            scene.collection.objects.link(tmp)
        else:
            unwrap_info = uvtools.game_unwrap(tmp, uvtools.GAME_UV, resolution, max(margin, 2))
            keep_tmp = True
            if not game_asset:
                report(f"Grit: modifiers change the topology; baked onto the evaluated copy kept as "
                       f"'{obj.name}_bake_mesh' (apply them, or use Game UV before adding them, to bake onto the "
                       "object)")
        uv_name = uvtools.GAME_UV
        quality = uvtools.uv_quality(mesh, uv_name)
    elif quality is not None and uvtools.needs_unwrap(quality) and not trim_layout:
        report(f"Grit: warning: UV '{uv_name}': {uvtools.describe(quality)}. Use Game UV (or Bake UV "
               "'Auto') to avoid stretched pixels")
    mesh.uv_layers.active = mesh.uv_layers[uv_name]
    for l in mesh.uv_layers:
        l.active_render = (l.name == uv_name)
    reason = "requested"
    if trim_safe_margin:
        margin, reason = safe_margin(mesh, uv_name, resolution, margin)
    uv = _uv_values(mesh, uv_name)
    if uv is not None and len(uv) and (uv.min() < -1e-4 or uv.max() > 1 + 1e-4):
        report(f"Grit: warning: UV '{uv_name}' leaves 0..1 (tiling trim layout). A bake can only hold one "
               "texture tile; use the trim sheet's own maps (Export Trim Sheet) or bake the 'UVUnique' layout")
    density = uvtools.texel_density(mesh, uv_name, resolution, obj.matrix_world, scene.unit_settings.scale_length)
    mats = [s.material for s in tmp.material_slots if s.material and s.material.node_tree]
    mats = list(dict.fromkeys(mats))
    if not mats:
        bpy.data.objects.remove(tmp)
        bpy.data.meshes.remove(mesh)
        raise RuntimeError("Object has no node materials to bake")

    # --- scene / selection setup
    prev = dict(engine=scene.render.engine, samples=scene.cycles.samples, device=scene.cycles.device,
                denoise=scene.cycles.use_denoising)
    prev_sel = [o for o in bpy.context.selected_objects]
    prev_active = bpy.context.view_layer.objects.active
    prev_hide = obj.hide_render
    obj.hide_render = True          # the temp copy replaces it (no double occlusion in AO / bevel)
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = False
    for o in prev_sel:
        o.select_set(False)
    tmp.select_set(True)
    bpy.context.view_layer.objects.active = tmp
    bake = scene.render.bake
    prev_bake = {k: getattr(bake, k) for k in ("margin", "margin_type", "use_selected_to_active", "target",
                                               "use_clear", "normal_space") if hasattr(bake, k)}
    bake.margin = margin
    if hasattr(bake, "margin_type"):
        bake.margin_type = "EXTEND"
    bake.use_selected_to_active = False
    bake.target = "IMAGE_TEXTURES"
    bake.use_clear = True

    img_nodes = []
    results, images = {}, {}
    nearest = covered = None
    done = False
    try:
        if fill_gaps or "height" in maps:
            covered = _coverage(tmp, mats, uv_name, resolution)
            if fill_gaps and not trim_layout and covered.any() and not covered.all():
                nearest = uvtools.nearest_index(covered)
        for key in maps:
            linear = key not in ("base_color", "emission")
            img = bpy.data.images.new(f"{prefix}_{key}", resolution, resolution, alpha=False,
                                      float_buffer=(key in ("height", "normal", "emission")), is_data=linear)
            img.colorspace_settings.name = "Non-Color" if linear else "sRGB"
            for n in img_nodes:
                n[1].nodes.remove(n[0])
            img_nodes = []
            for mat in mats:
                nt = mat.node_tree
                node = nt.nodes.new("ShaderNodeTexImage")
                node.image = img
                node.label = "Grit Bake Target"
                node.location = (-2000, -1200)
                for n in nt.nodes:
                    n.select = False
                node.select = True
                nt.nodes.active = node
                img_nodes.append((node, nt))
            if key == "normal":
                bake.normal_space = "TANGENT"
                _bake_op(tmp, type="NORMAL", margin=margin, uv_layer=uv_name)
            elif key == "ao":
                _bake_op(tmp, type="AO", margin=margin, uv_layer=uv_name)
            elif key == "roughness":
                _bake_op(tmp, type="ROUGHNESS", margin=margin, uv_layer=uv_name)
            else:
                with _EmitRewire(mats, key):
                    _bake_op(tmp, type="EMIT", margin=margin, uv_layer=uv_name)
            images[key] = img
            if nearest is not None:
                img.pixels.foreach_set(uvtools.fill_gaps(_pixels(img), covered, nearest).ravel())
            path = os.path.join(out_dir, f"{prefix}_{key}.png")
            if key == "height":
                # normalise height to 0..1, remember the range for displacement setups
                px = _pixels(img)
                h = px[..., 0]
                hc = h[covered] if covered is not None and covered.any() else h
                lo, hi = float(hc.min()), float(hc.max())
                rng = max(hi - lo, 1e-8)
                hn = np.clip((h - lo) / rng, 0.0, 1.0)
                px[..., 0] = px[..., 1] = px[..., 2] = hn
                img.pixels.foreach_set(px.ravel())
                with open(os.path.join(out_dir, f"{prefix}_height_range.json"), "w") as f:
                    json.dump({"min": lo, "max": hi}, f)
                _save(img, path, depth="16")
            elif key == "emission":
                # HDR emission: store colour / peak in the PNG and the peak as the emission strength
                px = _pixels(img)
                peak = float(max(px[..., :3].max(), 1e-8))
                if peak > 1.0:
                    px[..., :3] /= peak
                    img.pixels.foreach_set(px.ravel())
                with open(os.path.join(out_dir, f"{prefix}_emission_strength.json"), "w") as f:
                    json.dump({"strength": max(peak, 1.0)}, f)
                results["emission_strength"] = max(peak, 1.0)
                _save(img, path)
            elif key == "normal":
                _save(img, path, depth="16")
                if directx_normal:
                    px = _pixels(img).copy()
                    px[..., 1] = 1.0 - px[..., 1]
                    dx = bpy.data.images.new(f"{prefix}_normal_dx", resolution, resolution, float_buffer=True, is_data=True)
                    dx.colorspace_settings.name = "Non-Color"
                    dx.pixels.foreach_set(px.ravel())
                    p2 = os.path.join(out_dir, f"{prefix}_normal_dx.png")
                    _save(dx, p2, depth="16")
                    results["normal_dx"] = p2
            else:
                _save(img, path)
            results[key] = path
            report(f"baked {key} -> {path}")

        if pack_orm and all(k in images for k in ("ao", "roughness", "metallic")):
            ao, ro, me = (_pixels(images[k]) for k in ("ao", "roughness", "metallic"))
            orm = np.ones_like(ao)
            orm[..., 0], orm[..., 1], orm[..., 2] = ao[..., 0], ro[..., 0], me[..., 0]
            oi = bpy.data.images.new(f"{prefix}_orm", resolution, resolution, alpha=False, is_data=True)
            oi.colorspace_settings.name = "Non-Color"
            oi.pixels.foreach_set(orm.ravel())
            p = os.path.join(out_dir, f"{prefix}_orm.png")
            _save(oi, p)
            results["orm"] = p
            report(f"packed ORM -> {p}")
        if engine:
            results["engine_files"] = export_engine_set(engine, images, results, out_dir, prefix, resolution, report)
        done = True
    finally:
        for n, nt in img_nodes:
            nt.nodes.remove(n)
        obj.hide_render = prev_hide
        if game_asset and done:
            pass                      # finished below, once the scene state is restored
        elif keep_tmp:
            tmp.name = f"{obj.name}_bake_mesh"
            tmp.data.name = tmp.name
            tmp.hide_render = True
        else:
            bpy.data.objects.remove(tmp)
            bpy.data.meshes.remove(mesh)
        for k, v in prev_bake.items():
            setattr(bake, k, v)
        scene.render.engine = prev["engine"]
        scene.cycles.samples = prev["samples"]
        scene.cycles.device = prev["device"]
        scene.cycles.use_denoising = prev["denoise"]
        obj.select_set(False)
        for o in prev_sel:
            o.select_set(True)
        bpy.context.view_layer.objects.active = prev_active
    results["uv_map"] = uv_name
    results["texel_density"] = round(density, 1) if density else None
    if game_asset:
        ga = _make_game_asset(obj, tmp, results, uv_name)
        results["game_asset"] = ga.name
        report(f"game-ready copy '{ga.name}' in collection '{GAME_COLLECTION}': modifiers applied, one UV map, "
               "baked material")
    results["margin"] = margin
    results["margin_reason"] = reason
    results["uv_quality"] = quality
    results["uv_unwrap"] = unwrap_info
    results["gap_fill"] = nearest is not None
    report(f"bake: UV '{uv_name}', margin {margin}px ({reason}), EXTEND"
           + (", gaps filled with nearest island texels" if nearest is not None else ""))
    with open(os.path.join(out_dir, f"{prefix}_bake.json"), "w") as f:
        json.dump(dict(uv_map=uv_name, margin_px=margin, margin_reason=reason, resolution=resolution,
                       uv_quality=quality, uv_unwrap=unwrap_info, gap_fill=nearest is not None,
                       texel_density_px_per_m=results["texel_density"], engine=engine,
                       engine_files={k: os.path.basename(v) for k, v in results.get("engine_files", {}).items()},
                       maps={k: os.path.basename(v) for k, v in results.items() if isinstance(v, str) and v.endswith(".png")}),
                  f, indent=1)
    return results


def build_baked_material(obj, results, name=None):
    """Create a plain image-based PBR material from baked maps (for checking / export)."""
    mat = bpy.data.materials.new(name or f"{obj.name}_baked")
    if hasattr(mat, "use_nodes"):
        try:
            mat.use_nodes = True
        except Exception:
            pass
    nt = mat.node_tree
    bsdf, _ = find_principled(mat)
    y = 300
    uv_name = results.get("uv_map")
    uvn = None
    if uv_name:
        uvn = nt.nodes.new("ShaderNodeUVMap")
        uvn.uv_map = uv_name
        uvn.location = (-900, 0)
    for key, inp, cs in (("base_color", "Base Color", "sRGB"), ("roughness", "Roughness", "Non-Color"),
                         ("metallic", "Metallic", "Non-Color")):
        if key in results:
            t = nt.nodes.new("ShaderNodeTexImage")
            t.image = bpy.data.images.load(results[key], check_existing=True)
            t.image.colorspace_settings.name = cs
            t.location = (-500, y)
            y -= 280
            if uvn:
                nt.links.new(uvn.outputs["UV"], t.inputs["Vector"])
            nt.links.new(t.outputs["Color"], bsdf.inputs[inp])
    if "emission" in results:
        t = nt.nodes.new("ShaderNodeTexImage")
        t.image = bpy.data.images.load(results["emission"], check_existing=True)
        t.location = (-500, y)
        y -= 280
        if uvn:
            nt.links.new(uvn.outputs["UV"], t.inputs["Vector"])
        ec = bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")
        nt.links.new(t.outputs["Color"], ec)
        es = bsdf.inputs.get("Emission Strength")
        if es is not None:
            es.default_value = results.get("emission_strength", 1.0)
    if "normal" in results:
        t = nt.nodes.new("ShaderNodeTexImage")
        t.image = bpy.data.images.load(results["normal"], check_existing=True)
        t.image.colorspace_settings.name = "Non-Color"
        t.location = (-700, y)
        if uvn:
            nt.links.new(uvn.outputs["UV"], t.inputs["Vector"])
        nm = nt.nodes.new("ShaderNodeNormalMap")
        if uv_name:
            nm.uv_map = uv_name
        nm.location = (-250, y)
        nt.links.new(t.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    return mat
