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
# baked only when asked for (maps=MAPS + ("emission",)). v0.6: opacity = the BSDF's Alpha; id = one flat colour per
# material; masks = R edge wear (chipped paint), G grime / dirt / weathering, B decals
OPTIONAL_MAPS = ("emission", "opacity", "id", "masks")
VERTEX_MASK_ATTR = "GritMask"

# v0.5: engine texture sets, written to a sub-folder next to the generic maps. "copy": generic map -> file suffix;
# "pack": suffix -> the source of each channel (R, G, B, A). "1-roughness" is smoothness, a float is a constant.
ENGINES = {
    "UNREAL": dict(label="Unreal Engine", dir="unreal", prefix="T_",
                   copy={"base_color": "_BC", "normal_dx": "_N", "orm": "_ORM", "emission": "_E", "height": "_H",
                         "opacity": "_A", "id": "_ID", "masks": "_MASK"},
                   pack={}),
    "UNITY": dict(label="Unity URP / Built-in", dir="unity", prefix="",
                  copy={"base_color": "_BaseMap", "normal": "_Normal", "ao": "_Occlusion", "emission": "_Emission",
                        "height": "_Height", "opacity": "_Opacity", "id": "_ID", "masks": "_Masks"},
                  pack={"_MetallicSmoothness": ("metallic", "metallic", "metallic", "1-roughness")}),
    "UNITY_HDRP": dict(label="Unity HDRP", dir="unity_hdrp", prefix="",
                       copy={"base_color": "_BaseMap", "normal": "_Normal", "emission": "_Emission",
                             "height": "_Height", "opacity": "_Opacity", "id": "_ID", "masks": "_Masks"},
                       pack={"_MaskMap": ("metallic", "ao", 1.0, "1-roughness")}),
    "GODOT": dict(label="Godot / glTF", dir="godot", prefix="",
                  copy={"base_color": "_albedo", "normal": "_normal", "orm": "_orm", "emission": "_emission",
                        "height": "_height", "opacity": "_opacity", "id": "_id", "masks": "_masks"},
                  pack={}),
}
GAME_COLLECTION = "Grit Game Assets"
# v0.9: file formats of the baked maps. TGA has no 16-bit mode: height and normal maps are written 8-bit there.
FORMATS = {"PNG": ".png", "TARGA": ".tga", "TIFF": ".tif"}


def is_map_file(value):
    return isinstance(value, str) and value.lower().endswith(tuple(FORMATS.values()))


# v0.8: the bake functions are generators. They yield a Step before each stage and a Bake for every Cycles bake,
# and whoever drives them decides how the bake runs: run_steps() runs each one at once and blocks until it is done
# (scripts, tests, background mode); the Bake PBR Maps operator starts Blender's own bake job for each, which keeps
# the interface alive, and resumes the generator when the job has ended. Closing the generator (cancel) or
# throwing into it runs the same clean-up as a finished bake.
class Step:
    """What the bake is doing now, and how far along it is (0..1)."""

    def __init__(self, text, fraction=0.0):
        self.text, self.fraction = text, fraction


class Bake(Step):
    """One Cycles bake. run('EXEC_DEFAULT') blocks; run('INVOKE_DEFAULT') starts the bake as a background job and
    returns {'RUNNING_MODAL'} at once, and the generator must not be resumed before that job has ended."""

    def __init__(self, text, fraction, objects, **kw):
        super().__init__(text, fraction)
        self.objects, self.kw = objects, kw

    def run(self, mode="EXEC_DEFAULT"):
        return _bake_op(self.objects, mode, **self.kw)


def run_steps(gen, progress=None):
    """Drive a bake generator to its end in this call. progress(step) is called for every step."""
    try:
        step = next(gen)
        while True:
            if progress is not None:
                progress(step)
            if isinstance(step, Bake):
                try:
                    step.run()
                except Exception as e:           # let the generator restore the scene; it re-raises
                    step = gen.throw(e)
                    continue
            step = next(gen)
    except StopIteration as e:
        return e.value


def gpu_available():
    """True when Cycles has a GPU device switched on in Preferences > System."""
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        if prefs.compute_device_type == "NONE":
            return False
        for refresh in ("refresh_devices", "get_devices"):
            if hasattr(prefs, refresh):
                getattr(prefs, refresh)()
                break
        return any(d.use and d.type != "CPU" for d in prefs.devices)
    except Exception:
        return False


def bake_device(choice):
    """'GPU' or 'CPU' for scene.cycles.device. AUTO takes the GPU when one is set up."""
    if choice == "GPU" or (choice == "AUTO" and gpu_available()):
        return "GPU"
    return "CPU"


class _CleanMesh:
    """Bake objects without Grit's helper faces, and keep a full copy of each ('high') to bake from.

    Shading Bevel adds strips whose normals carry the bevel; Gravity Streaks and Edge Attribute subdivide to have
    points for their masks. None of them changes the surface. Baking the object as it is would put all those
    faces into the game-ready copy, and a tangent-space bake of a mesh onto itself cannot hold the bevel. So the
    maps are baked onto the mesh without these modifiers, from the copy that has them (selected to active; both
    have the same surface): the bevel ends up in the normal map, the streaks in the colour and roughness maps."""

    def __init__(self, objs, enabled):
        self.objs, self.enabled = objs, enabled
        self.high, self.mods = {}, []

    def __enter__(self):
        if not self.enabled:
            return self
        from . import geo_groups as gg
        helper = (gg.NG_BEVEL, gg.NG_STREAKS, gg.NG_EDGE_ATTR)
        scene = bpy.context.scene
        dg = bpy.context.evaluated_depsgraph_get()
        for o in self.objs:
            mods = [md for md in getattr(o, "modifiers", ()) if md.type == "NODES" and md.node_group is not None
                    and md.node_group.name in helper and md.show_viewport]
            if not mods:
                continue
            me = bpy.data.meshes.new_from_object(o.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
            h = bpy.data.objects.new(f"{o.name}__grit_high", me)
            me.name = h.name
            h.matrix_world = o.matrix_world.copy()
            _copy_seed(o, h)
            scene.collection.objects.link(h)
            h.hide_render = True
            self.high[o] = h
            self.mods += mods
        for md in self.mods:
            md.show_viewport = False
        if self.mods:
            bpy.context.view_layer.update()
        return self

    def __exit__(self, *exc):
        for md in self.mods:
            try:
                md.show_viewport = True
            except ReferenceError:
                pass
        for h in self.high.values():
            try:
                me = h.data
                bpy.data.objects.remove(h)
                bpy.data.meshes.remove(me)
            except ReferenceError:
                pass
        if self.mods:
            bpy.context.view_layer.update()


def _cage_distance(obj, fraction=1e-3):
    """Ray start offset for a selected-to-active pass, as a fraction of the object's size: a thousandth when both
    meshes have the same surface, more for a real high-poly."""
    co = np.empty(len(obj.data.vertices) * 3, np.float32)
    obj.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    size = float((co.max(0) - co.min(0)).max()) if len(co) else 1.0
    return max(size * max(abs(x) for x in obj.matrix_world.to_scale()) * fraction, 1e-5)


def export_engine_set(engine, images, results, out_dir, prefix, resolution, report=print, file_format="PNG"):
    """Write the baked maps again with one engine's names and channel packing. Returns {suffix: path}."""
    spec = ENGINES[engine]
    folder = os.path.join(out_dir, spec["dir"])
    os.makedirs(folder, exist_ok=True)
    base = spec["prefix"] + prefix
    out, missing = {}, []
    for key, suffix in spec["copy"].items():
        src = results.get(key)
        if isinstance(src, str) and os.path.exists(src):
            out[suffix] = os.path.join(folder, base + suffix + os.path.splitext(src)[1])
            shutil.copyfile(src, out[suffix])
        elif key not in OPTIONAL_MAPS + ("height",):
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
        out[suffix] = os.path.join(folder, base + suffix + FORMATS[file_format])
        _save(img, out[suffix], file_format)
        bpy.data.images.remove(img)
    report(f"{spec['label']} set: {len(out)} files -> {folder}")
    if missing:
        report(f"Grit: warning: {spec['label']} set is incomplete, not baked: {', '.join(missing)}")
    return out


def _make_game_asset(obj, tmp, results, uv_name, material=None, material_name=None):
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
    tag = material_name or obj.name
    for m in [m for m in bpy.data.materials if m.get("grit_baked") == tag and m.users == 0 and m != material]:
        bpy.data.materials.remove(m)
    for n in [l.name for l in me.uv_layers if l.name != uv_name]:
        me.uv_layers.remove(me.uv_layers[n])
    me.uv_layers[0].name = "UVMap"
    me.uv_layers[0].active = True
    me.uv_layers[0].active_render = True
    mat = material or build_baked_material(obj, dict(results, uv_map="UVMap"),
                                           name=material_name or f"{obj.name}_baked")
    mat["grit_baked"] = tag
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


def id_color(index):
    """Flat colour of material number `index` in the ID map (golden-ratio hues: neighbours differ clearly)."""
    import colorsys
    r, g, b = colorsys.hsv_to_rgb((0.11 + index * 0.61803398875) % 1.0, 0.85, 1.0)
    return (r, g, b, 1.0)


def _mask_sources(nt):
    """Mask outputs of the Grit layers in a material: (wear, grime, decal) lists of sockets."""
    from .shader_groups import NG_EDGE_WEAR, NG_IMPERFECTION
    from .decals import NG_DECAL_BLEND
    from .weathering import PREFIX
    wear, grime, decal = [], [], []
    for n in nt.nodes:
        if n.bl_idname != "ShaderNodeGroup" or n.node_tree is None or n.mute:
            continue
        name = n.node_tree.name
        if name.startswith(NG_DECAL_BLEND):
            decal.append(n.outputs["Alpha"])
        elif name.startswith(NG_EDGE_WEAR):
            wear.append(n.outputs["Chip Mask"])
            grime.append(n.outputs["Grime Mask"])
        elif (name.startswith(PREFIX) or name.startswith(NG_IMPERFECTION)) and "Mask" in n.outputs:
            grime.append(n.outputs["Mask"])      # not every generated group: 'Grit Decal UV' has a Mask output too
    return wear, grime, decal


def _emit_source(mat, key, index=0, temp=None):
    """Socket (or constant) that drives the given channel of the material's Principled BSDF. Nodes made for it
    are appended to `temp` (the caller removes them)."""
    if key == "_coverage":
        return (1.0, 1.0, 1.0, 1.0)
    if key == "id":
        return id_color(index)
    bsdf, _ = find_principled(mat)
    if bsdf is None:
        return None
    if key == "opacity":
        return _emit_source_named(bsdf, ("Alpha",)) if bsdf.inputs.get("Alpha") is not None else 1.0
    if key == "masks":
        nt = mat.node_tree
        comb = nt.nodes.new("ShaderNodeCombineXYZ")
        temp.append(comb)
        for i, socks in enumerate(_mask_sources(nt)):
            cur = None
            for sk in socks:
                if cur is None:
                    cur = sk
                else:
                    m = nt.nodes.new("ShaderNodeMath")
                    m.operation = "MAXIMUM"
                    temp.append(m)
                    nt.links.new(cur, m.inputs[0])
                    nt.links.new(sk, m.inputs[1])
                    cur = m.outputs[0]
            if cur is not None:
                clamp = nt.nodes.new("ShaderNodeClamp")
                temp.append(clamp)
                nt.links.new(cur, clamp.inputs[0])
                nt.links.new(clamp.outputs[0], comb.inputs[i])
        return comb.outputs[0]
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
        for index, mat in enumerate(self.mats):
            nt = mat.node_tree
            bsdf, out = find_principled(mat)
            if out is None:
                continue
            temp = []
            src = _emit_source(mat, self.key, index, temp)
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
            self.saved.append((nt, out, old, em, temp))
        return self

    def __exit__(self, *exc):
        for nt, out, old, em, temp in self.saved:
            if old is not None:
                nt.links.new(old, out.inputs["Surface"])
            nt.nodes.remove(em)
            for n in temp:
                nt.nodes.remove(n)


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
    if fmt == "TARGA" and depth == "16":
        depth = "8f"
    img.filepath_raw = path
    img.file_format = fmt
    s = bpy.context.scene.render.image_settings
    old = (s.file_format, s.color_depth, s.color_mode)
    try:
        # Image.save() writes using the image's own buffer; for 16-bit we go through save_render
        # with view transform disabled so values are written unchanged.
        if depth in ("16", "8f"):          # "8f": an 8-bit file from a float buffer, values unchanged
            s.file_format = fmt
            s.color_mode = "RGB"
            s.color_depth = "16" if depth == "16" else "8"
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


def _copy_seed(src, dst):
    """The per-object variation seed (materials.vary_per_object) must be the same on the bake copy."""
    if src.get("grit_seed") is not None:
        dst["grit_seed"] = src["grit_seed"]


def _bake_op(tmps, mode="EXEC_DEFAULT", **kw):
    # explicit context: the caller's override may still name the (now render-hidden) original object.
    # Several objects bake into the same images in one call (Blender does not clear between them). The first
    # object is the active one (the target of a selected-to-active bake).
    tmps = list(tmps) if isinstance(tmps, (list, tuple)) else [tmps]
    with bpy.context.temp_override(active_object=tmps[0], object=tmps[0], selected_objects=tmps,
                                   selected_editable_objects=tmps):
        return bpy.ops.object.bake(mode, **kw)


def _coverage(tmp, mats, uv_name, resolution):
    """Bool (H, W) mask of the texels whose centre lies on a face in uv_name (one 1-sample Emit bake, margin 0).
    A generator: use `covered = yield from _coverage(...)`."""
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
            yield Bake("Measuring the UV layout", 0.0, tmp, type="EMIT", margin=0, uv_layer=uv_name)
        return _pixels(img)[..., 0] > 0.5
    finally:
        scene.cycles.samples = old_samples
        for node, nt in nodes:
            nt.nodes.remove(node)
        bpy.data.images.remove(img)


def bake_pbr(*args, **kw):
    """Bake the object's materials to PBR maps and return when it is done (see bake_pbr_steps for the arguments).
    Returns {map: filepath} plus 'uv_map', 'margin' info."""
    return run_steps(bake_pbr_steps(*args, **kw))


def bake_pbr_steps(obj, out_dir, resolution=1024, samples=16, margin=8, maps=MAPS, pack_orm=True,
                   directx_normal=False, prefix=None, report=print, uv_map=None, trim_safe_margin=True,
                   uv_mode="EXISTING", fill_gaps=True, engine="NONE", game_asset=False, normal_16bit=True,
                   vertex_masks=False, seam_mode="ANGLE", device="CPU", clean_mesh=True, sources=None,
                   ray_distance=0.0, file_format="PNG"):
    """bake_pbr as a generator of Step / Bake (see run_steps).

    v0.8: device 'CPU', 'GPU' or 'AUTO'.
    v0.9: clean_mesh: the object is baked without Grit's helper faces (Shading Bevel, the subdivision of Gravity
    Streaks and Edge Attribute), from a copy that has them (see _CleanMesh). sources: other objects to bake FROM
    (a high-poly, with their materials) onto obj, the low-poly; ray_distance is how far outside obj the rays start
    for that (0 = 2 % of its size). file_format: a key of FORMATS."""
    sources = [o for o in (sources or []) if o is not obj and o.type in ("MESH", "CURVE", "SURFACE", "FONT", "META")]
    with _CleanMesh([obj], clean_mesh and not sources) as cm:
        return (yield from _bake_pbr_steps(obj, out_dir, resolution, samples, margin, maps, pack_orm, directx_normal,
                                           prefix, report, uv_map, trim_safe_margin, uv_mode, fill_gaps, engine,
                                           game_asset, normal_16bit, vertex_masks, seam_mode, device,
                                           sources or cm.high.get(obj), ray_distance if sources else None,
                                           file_format))


def _bake_pbr_steps(obj, out_dir, resolution, samples, margin, maps, pack_orm, directx_normal, prefix, report,
                    uv_map, trim_safe_margin, uv_mode, fill_gaps, engine, game_asset, normal_16bit, vertex_masks,
                    seam_mode, device, high, ray_distance, file_format):
    """Bake the object's materials to PBR maps. Returns {map: filepath} plus 'uv_map', 'margin' info.
    high: None, the object's full copy, or the list of source objects of a high-to-low bake.

    v0.6: normal_16bit=False writes 8-bit normal maps; vertex_masks (with game_asset) also bakes the wear / grime
    / decal masks into the colour attribute 'GritMask' of the game-ready copy; seam_mode is passed to Game UV.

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
    _copy_seed(obj, tmp)
    scene.collection.objects.link(tmp)
    keep_tmp = False
    if not mesh.uv_layers:
        if uv_mode in ("AUTO", "GAME"):
            uvtools.game_unwrap(tmp, uvtools.GAME_UV, resolution, max(margin, 2), seam_mode=seam_mode)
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
    if not trim_layout:
        uvtools.refine_overlap(tmp, uv_name, quality)      # exact test: stacked islands in a half-empty layout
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
            unwrap_info = uvtools.game_unwrap(obj, uvtools.GAME_UV, resolution, max(margin, 2), seam_mode=seam_mode)
            obj.data.update()
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
            mesh.name = f"{prefix}__grit_bake"
            tmp = bpy.data.objects.new(f"{prefix}__grit_bake", mesh)
            tmp.matrix_world = obj.matrix_world.copy()
            _copy_seed(obj, tmp)
            scene.collection.objects.link(tmp)
        else:
            unwrap_info = uvtools.game_unwrap(tmp, uvtools.GAME_UV, resolution, max(margin, 2), seam_mode=seam_mode)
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
    target_mat = None
    if isinstance(high, list):
        # high to low: the maps come from the sources' materials; the low-poly only needs a material to hold the
        # image the bake writes into
        if not mats:
            target_mat = bpy.data.materials.new(f"{prefix}__grit_target")
            target_mat.use_nodes = True
            mesh.materials.append(target_mat)
            mats = [target_mat]
        src_mats = [s.material for h in high for s in h.material_slots if s.material and s.material.node_tree]
        if not src_mats:
            bpy.data.objects.remove(tmp)
            bpy.data.meshes.remove(mesh)
            if target_mat is not None:
                bpy.data.materials.remove(target_mat)
            raise RuntimeError("The selected objects to bake from have no node materials")
        mats = src_mats + mats
        if not ray_distance:
            ray_distance = _cage_distance(tmp, 0.02)
        report(f"bake from {len(high)} object(s) onto '{obj.name}', rays start {ray_distance:.4g} outside it")
    mats = list(dict.fromkeys(mats))
    if not mats:
        bpy.data.objects.remove(tmp)
        bpy.data.meshes.remove(mesh)
        raise RuntimeError("Object has no node materials to bake")

    results, images, nearest = {}, {}, None
    done = False
    try:
        with _BakeScene([obj], [tmp], samples, margin, device):
            results, images, nearest = yield from _bake_maps(
                [tmp], mats, uv_name, resolution, margin, maps, out_dir, prefix, pack_orm, directx_normal, engine,
                fill_gaps and not trim_layout, normal_16bit, vertex_masks and game_asset, report, [high],
                ray_distance, file_format)
        done = True
    finally:
        if target_mat is not None:
            if mesh.materials and mesh.materials[-1] == target_mat:
                mesh.materials.pop(index=len(mesh.materials) - 1)
            bpy.data.materials.remove(target_mat)
        if game_asset and done:
            pass                      # finished below, once the scene state is restored
        elif keep_tmp and done:
            tmp.name = f"{obj.name}_bake_mesh"
            tmp.data.name = tmp.name
            tmp.hide_render = True
        else:
            bpy.data.objects.remove(tmp)
            bpy.data.meshes.remove(mesh)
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
    _write_report(out_dir, prefix, results, resolution, engine, mats)
    return results


class _BakeScene:
    """Scene state for a bake: Cycles on the chosen device, the originals hidden from the render (their copies
    replace them, so AO and bevels are not occluded twice), the copies selected. Everything is put back on exit."""

    def __init__(self, originals, tmps, samples, margin, device="CPU"):
        # game-ready copies of earlier bakes sit exactly on their objects: hidden too, or they shadow the bake
        names = {o.name for o in originals}
        copies = [o for o in bpy.context.scene.objects
                  if o.get("grit_game_asset") in names and o not in originals and o not in tmps]
        originals = list(originals) + copies
        self.originals, self.tmps, self.samples, self.margin = originals, tmps, samples, margin
        self.device = bake_device(device)

    def __enter__(self):
        scene = bpy.context.scene
        bake = scene.render.bake
        self.prev = dict(engine=scene.render.engine, samples=scene.cycles.samples, device=scene.cycles.device,
                         denoise=scene.cycles.use_denoising)
        self.prev_sel = [o for o in bpy.context.selected_objects]
        self.prev_active = bpy.context.view_layer.objects.active
        self.prev_hide = [o.hide_render for o in self.originals]
        self.prev_bake = {k: getattr(bake, k) for k in ("margin", "margin_type", "use_selected_to_active", "target",
                                                        "use_clear", "normal_space") if hasattr(bake, k)}
        for o in self.originals:
            o.hide_render = True
        scene.render.engine = "CYCLES"
        scene.cycles.device = self.device
        scene.cycles.samples = self.samples
        scene.cycles.use_denoising = False
        for o in self.prev_sel:
            o.select_set(False)
        for t in self.tmps:
            t.select_set(True)
        bpy.context.view_layer.objects.active = self.tmps[0]
        bake.margin = self.margin
        if hasattr(bake, "margin_type"):
            bake.margin_type = "EXTEND"
        bake.use_selected_to_active = False
        bake.target = "IMAGE_TEXTURES"
        bake.use_clear = True
        return self

    def __exit__(self, *exc):
        scene = bpy.context.scene
        bake = scene.render.bake
        for o, h in zip(self.originals, self.prev_hide):
            o.hide_render = h
        for k, v in self.prev_bake.items():
            setattr(bake, k, v)
        scene.render.engine = self.prev["engine"]
        scene.cycles.samples = self.prev["samples"]
        scene.cycles.device = self.prev["device"]
        scene.cycles.use_denoising = self.prev["denoise"]
        for o in self.originals + self.tmps:
            try:
                o.select_set(False)
            except (ReferenceError, RuntimeError):
                pass
        for o in self.prev_sel:
            try:
                o.select_set(True)
            except (ReferenceError, RuntimeError):
                pass
        bpy.context.view_layer.objects.active = self.prev_active


def _bake_maps(tmps, mats, uv_name, resolution, margin, maps, out_dir, prefix, pack_orm, directx_normal, engine,
               fill_gaps, normal_16bit, vertex_masks, report, highs=None, ray_distance=None, file_format="PNG"):
    """Bake every map of `maps` from the objects in tmps (all using UV layer uv_name) into one texture set and
    save it. Call inside _BakeScene. A generator (see Step / Bake); returns (results, images, nearest).
    highs: per object, the objects to bake from (its full copy, see _CleanMesh, or the user's high-poly
    meshes) or None to bake the object onto itself. ray_distance: how far outside the object the rays start for
    those (None: a thousandth of its size, right for a copy with the same surface)."""
    scene = bpy.context.scene
    bake = scene.render.bake
    img_nodes = []
    results, images = {}, {}
    nearest = covered = None
    highs = [list(h) if isinstance(h, (list, tuple)) else ([h] if h is not None else None)
             for h in (highs or [None] * len(tmps))]
    from_high = any(h for h in highs)
    ext = FORMATS[file_format]
    stages = len(maps) + (1 if vertex_masks else 0)

    def each(label, frac, margin_px, **kw):
        """The bakes for one map: one call for all objects, or one per object where some bake from a 'high'."""
        if not from_high:
            yield Bake(label, frac, tmps, margin=margin_px, uv_layer=uv_name, **kw)
            return
        # one bake per object: its own margin could run into another object's islands, so there is none when the
        # gaps are filled afterwards anyway
        own = margin_px if (len(tmps) == 1 or nearest is None) else 0
        for k, (t, hs) in enumerate(zip(tmps, highs)):
            if not hs:
                yield Bake(label, frac, [t], margin=own, uv_layer=uv_name, use_clear=(k == 0), **kw)
                continue
            shown = [(h, h.hide_render) for h in hs]
            for h in hs:
                h.hide_render = False
            # the target lies on (or just inside) the surface that is baked: no ray may see it, or it shadows
            # that surface (a black AO map)
            rays = [a for a in ("visible_camera", "visible_diffuse", "visible_glossy", "visible_transmission",
                                "visible_volume_scatter", "visible_shadow") if hasattr(t, a)]
            seen = [(a, getattr(t, a)) for a in rays]
            for a in rays:
                setattr(t, a, False)
            try:
                # a copy with the same surface is hit right where the ray starts; a real high-poly may lie
                # anywhere inside the low-poly, so those rays have no limit
                eps = ray_distance or _cage_distance(t)
                yield Bake(label, frac, [t] + hs, margin=own, uv_layer=uv_name, use_clear=(k == 0),
                           use_selected_to_active=True, cage_extrusion=eps,
                           max_ray_distance=0.0 if ray_distance else eps * 2.0, **kw)
            finally:
                for a, was in seen:
                    setattr(t, a, was)
                for h, was in shown:
                    h.hide_render = was
    try:
        if fill_gaps or "height" in maps:
            covered = yield from _coverage(tmps, mats, uv_name, resolution)
            if fill_gaps and covered.any() and not covered.all():
                nearest = uvtools.nearest_index(covered)
        for stage, key in enumerate(maps):
            label = f"Baking {key.replace('_', ' ')} ({stage + 1} of {len(maps)})"
            frac = stage / stages
            yield Step(label, frac)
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
                yield from each(label, frac, margin, type="NORMAL")
                if from_high:
                    px = _pixels(img)
                    missed = px[..., :3].sum(axis=-1) < 0.05        # no hit: black is not a direction
                    if missed.any():
                        px[missed, 0], px[missed, 1], px[missed, 2] = 0.5, 0.5, 1.0
                        img.pixels.foreach_set(px.ravel())
            elif key == "ao":
                yield from each(label, frac, margin, type="AO")
            elif key == "roughness":
                yield from each(label, frac, margin, type="ROUGHNESS")
            else:
                with _EmitRewire(mats, key):
                    yield from each(label, frac, margin, type="EMIT")
            images[key] = img
            if nearest is not None:
                img.pixels.foreach_set(uvtools.fill_gaps(_pixels(img), covered, nearest).ravel())
            path = os.path.join(out_dir, f"{prefix}_{key}{ext}")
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
                _save(img, path, file_format, depth="16")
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
                _save(img, path, file_format)
            elif key == "normal":
                ndepth = "16" if normal_16bit else "8f"
                _save(img, path, file_format, depth=ndepth)
                if directx_normal:
                    px = _pixels(img).copy()
                    px[..., 1] = 1.0 - px[..., 1]
                    dx = bpy.data.images.new(f"{prefix}_normal_dx", resolution, resolution, float_buffer=True, is_data=True)
                    dx.colorspace_settings.name = "Non-Color"
                    dx.pixels.foreach_set(px.ravel())
                    p2 = os.path.join(out_dir, f"{prefix}_normal_dx{ext}")
                    _save(dx, p2, file_format, depth=ndepth)
                    results["normal_dx"] = p2
            else:
                _save(img, path, file_format)
            results[key] = path
            report(f"baked {key} -> {path}")

        if from_high:
            results["baked_from"] = "high"
        if pack_orm and all(k in images for k in ("ao", "roughness", "metallic")):
            ao, ro, me = (_pixels(images[k]) for k in ("ao", "roughness", "metallic"))
            orm = np.ones_like(ao)
            orm[..., 0], orm[..., 1], orm[..., 2] = ao[..., 0], ro[..., 0], me[..., 0]
            oi = bpy.data.images.new(f"{prefix}_orm", resolution, resolution, alpha=False, is_data=True)
            oi.colorspace_settings.name = "Non-Color"
            oi.pixels.foreach_set(orm.ravel())
            p = os.path.join(out_dir, f"{prefix}_orm{ext}")
            _save(oi, p, file_format)
            results["orm"] = p
            report(f"packed ORM -> {p}")
        if engine:
            results["engine_files"] = export_engine_set(engine, images, results, out_dir, prefix, resolution, report,
                                                        file_format)
        if vertex_masks:
            # the same wear / grime / decal masks as the 'masks' map, per face corner: engines can drive a tiling
            # material with them on assets too large for unique textures
            for n in img_nodes:
                n[1].nodes.remove(n[0])
            img_nodes = []
            for t in tmps:
                ca = t.data.color_attributes
                attr = ca.get(VERTEX_MASK_ATTR) or ca.new(VERTEX_MASK_ATTR, "BYTE_COLOR", "CORNER")
                ca.active_color = attr
                if hasattr(ca, "render_color_index"):
                    ca.render_color_index = list(ca).index(attr)
            bake.target = "VERTEX_COLORS"
            try:
                with _EmitRewire(mats, "masks"):
                    yield from each("Baking vertex masks", len(maps) / stages, 0, type="EMIT")
            finally:
                bake.target = "IMAGE_TEXTURES"
            results["vertex_masks"] = VERTEX_MASK_ATTR
            report(f"wear / grime / decal masks -> colour attribute '{VERTEX_MASK_ATTR}'")
    finally:
        for n, nt in img_nodes:
            nt.nodes.remove(n)
    return results, images, nearest


def _write_report(out_dir, prefix, results, resolution, engine, mats, objects=None):
    with open(os.path.join(out_dir, f"{prefix}_bake.json"), "w") as f:
        json.dump(dict(uv_map=results.get("uv_map"), margin_px=results.get("margin"),
                       margin_reason=results.get("margin_reason"), resolution=resolution,
                       uv_quality=results.get("uv_quality"), uv_unwrap=results.get("uv_unwrap"),
                       gap_fill=results.get("gap_fill"), texel_density_px_per_m=results.get("texel_density"),
                       objects=objects, engine=engine,
                       engine_files={k: os.path.basename(v) for k, v in results.get("engine_files", {}).items()},
                       material_ids={m.name: [round(c, 4) for c in id_color(i)[:3]] for i, m in enumerate(mats)}
                       if "id" in results else None,
                       maps={k: os.path.basename(v) for k, v in results.items() if is_map_file(v)}),
                  f, indent=1)


def bake_set(*args, **kw):
    """Bake several objects into one texture set and return when it is done (see bake_set_steps)."""
    return run_steps(bake_set_steps(*args, **kw))


def bake_set_steps(objs, out_dir, name, resolution=1024, samples=16, margin=8, maps=MAPS, pack_orm=True,
                   directx_normal=False, report=print, fill_gaps=True, engine="NONE", normal_16bit=True,
                   vertex_masks=False, seam_mode="ANGLE", device="CPU", clean_mesh=True, file_format="PNG"):
    """bake_set as a generator of Step / Bake (see run_steps); device, clean_mesh and file_format as in
    bake_pbr_steps."""
    objs = [o for o in dict.fromkeys(objs) if o.type in ("MESH", "CURVE")]
    with _CleanMesh(objs, clean_mesh) as cm:
        return (yield from _bake_set_steps(objs, out_dir, name, resolution, samples, margin, maps, pack_orm,
                                           directx_normal, report, fill_gaps, engine, normal_16bit, vertex_masks,
                                           seam_mode, device, cm.high, file_format))


def _bake_set_steps(objs, out_dir, name, resolution, samples, margin, maps, pack_orm, directx_normal, report,
                    fill_gaps, engine, normal_16bit, vertex_masks, seam_mode, device, highs, file_format):
    """Bake several objects into ONE texture set (a shared atlas), named `name`.

    Every object is copied with its modifiers applied; each copy is unwrapped on its own (Game UV), then all
    islands are scaled to the same texel density (object scale counted) and packed into one 0..1 square. The
    copies stay as '<object>_game' in the collection 'Grit Game Assets', each with one UV map and all sharing the
    material '<name>_baked'. The originals are not changed, and each one keeps its own object-space wear pattern,
    because it is baked from its own copy and not from a joined mesh."""
    scene = bpy.context.scene
    objs = [o for o in dict.fromkeys(objs) if o.type in ("MESH", "CURVE")]
    if not objs:
        raise RuntimeError("No mesh objects to bake")
    out_dir = bpy.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    prefix = bpy.path.clean_name(name)
    engine = engine if engine in ENGINES else None
    directx_normal = directx_normal or engine == "UNREAL"
    dg = bpy.context.evaluated_depsgraph_get()
    tmps = []
    try:
        for o in objs:
            mesh = bpy.data.meshes.new_from_object(o.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
            if not len(mesh.polygons):
                bpy.data.meshes.remove(mesh)
                continue
            t = bpy.data.objects.new(f"{o.name}__grit_bake", mesh)
            t.matrix_world = o.matrix_world.copy()
            _copy_seed(o, t)
            scene.collection.objects.link(t)
            tmps.append((o, t))
        if not tmps:
            raise RuntimeError("The objects have no faces to bake")
        for _o, t in tmps:
            uvtools.game_unwrap(t, uvtools.GAME_UV, resolution, max(margin, 2), seam_mode=seam_mode)
        info = uvtools.pack_together([t for _o, t in tmps], uvtools.GAME_UV, resolution, max(margin, 2),
                                     scene.unit_settings.scale_length)
        uv_name = uvtools.GAME_UV
        mats = []
        for _o, t in tmps:
            me = t.data
            me.uv_layers.active = me.uv_layers[uv_name]
            for l in me.uv_layers:
                l.active_render = (l.name == uv_name)
            mats += [s.material for s in t.material_slots if s.material and s.material.node_tree]
        mats = list(dict.fromkeys(mats))
        if not mats:
            raise RuntimeError("The objects have no node materials to bake")
        with _BakeScene([o for o, _t in tmps], [t for _o, t in tmps], samples, margin, device):
            results, _images, nearest = yield from _bake_maps(
                [t for _o, t in tmps], mats, uv_name, resolution, margin, maps, out_dir, prefix, pack_orm,
                directx_normal, engine, fill_gaps, normal_16bit, vertex_masks, report,
                [highs.get(o) for o, _t in tmps], None, file_format)
    except BaseException:                 # GeneratorExit too: a cancelled bake leaves no copies behind
        for _o, t in tmps:
            me = t.data
            bpy.data.objects.remove(t)
            bpy.data.meshes.remove(me)
        raise
    results.update(uv_map=uv_name, margin=margin, margin_reason="requested", gap_fill=nearest is not None,
                   uv_unwrap=info, texel_density=info.get("texel_density"))
    shared = None
    made = []
    for o, t in tmps:
        ga = _make_game_asset(o, t, results, uv_name, material=shared, material_name=f"{prefix}_baked")
        shared = ga.data.materials[0]
        made.append(ga.name)
    results["game_assets"] = made
    results["material"] = shared.name
    report(f"{len(made)} objects share the texture set '{prefix}' and the material '{shared.name}' "
           f"(collection '{GAME_COLLECTION}')")
    _write_report(out_dir, prefix, results, resolution, engine, mats, objects=made)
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
    if "opacity" in results and bsdf.inputs.get("Alpha") is not None:
        t = nt.nodes.new("ShaderNodeTexImage")
        t.image = bpy.data.images.load(results["opacity"], check_existing=True)
        t.image.colorspace_settings.name = "Non-Color"
        t.location = (-500, y)
        y -= 280
        if uvn:
            nt.links.new(uvn.outputs["UV"], t.inputs["Vector"])
        nt.links.new(t.outputs["Color"], bsdf.inputs["Alpha"])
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
