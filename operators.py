# SPDX-License-Identifier: GPL-3.0-or-later
import math
import os
import bpy
from bpy.props import (BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty)
from . import materials, geo_groups as gg, shader_groups as sg, bake, seamless, library, weathering, trim, uvtools
from . import decals, decal_lib, base_materials


def _mesh_obj(context):
    o = context.active_object
    return o if o and o.type == "MESH" else None


def _imperf_items(self, context):
    return library.enum_items("imperfection")


def _orn_items(self, context):
    return library.enum_items("ornament")


class GRIT_OT_apply_hard_surface(bpy.types.Operator):
    """One click: build a layered hard-surface material (edge wear, panels/engraving, imperfections) on the selection"""
    bl_idname = "grit.apply_hard_surface"
    bl_label = "Apply Hard-Surface Material"
    bl_options = {"REGISTER", "UNDO"}

    preset: EnumProperty(name="Preset", items=materials.preset_items)
    edge_mode: EnumProperty(name="Edge Source", items=materials.EDGE_MODES, default="DISTANCE")
    layers: BoolProperty(name="Weathering Layers", default=True, description="Add the preset's weathering/rust/erosion stack")
    geometry_effects: BoolProperty(name="Geometry Effects", default=True,
                                   description="Add the preset's Geometry Nodes effects (gravity streaks, erosion)")
    imperf_scale: FloatProperty(name="Imperfection Scale", default=1.0, min=0.01, max=100.0)
    break_tiling: FloatProperty(
        name="Break Repetition", default=1.0, min=0.0, max=1.0, subtype="FACTOR",
        description="Hide the repetition of the imperfection map on large surfaces: a second, differently placed copy of it "
                    "is mixed in through a noise mask (one more texture lookup). 0 = off")
    all_materials: BoolProperty(name="Apply to All Materials", default=False,
                                description="Keep every material slot and inject the preset's wear into each one "
                                            "(per-material wear role: paint / metal / rubber / other)")
    material_border: BoolProperty(name="Wear Material Borders", default=True,
                                  description="All Materials: borders between materials count as worn edges")

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def invoke(self, context, event):
        s = context.scene.grit
        self.all_materials = s.all_materials
        self.material_border = s.material_border
        return self.execute(context)

    def execute(self, context):
        s = context.scene.grit
        objs = [o for o in context.selected_objects if o.type == "MESH"] or [context.active_object]
        for o in objs:
            materials.apply_hard_surface(o, self.preset, imperf_path=(s.imperfection_map if s.imperfection_map != "NONE" else None),
                                         edge_mode=self.edge_mode, imperf_scale=self.imperf_scale,
                                         layers=self.layers, geometry_effects=self.geometry_effects,
                                         all_materials=self.all_materials, material_border=self.material_border,
                                         break_tiling=self.break_tiling)
        self.report({"INFO"}, f"Grit: applied '{materials.PRESETS[self.preset]['label']}' to {len(objs)} object(s)")
        return {"FINISHED"}


class GRIT_OT_add_imperfection(bpy.types.Operator):
    """Add an Imperfection Mixer layer (box-projected map driving roughness, smudges, dust) to the active material"""
    bl_idname = "grit.add_imperfection"
    bl_label = "Add Imperfection Layer"
    bl_options = {"REGISTER", "UNDO"}
    map: EnumProperty(name="Map", items=_imperf_items)
    scale: FloatProperty(name="Scale", default=1.0, min=0.001, max=1000.0)
    rotation: FloatProperty(name="Rotation", default=0.0, subtype="ANGLE")
    blend: FloatProperty(name="Box Blend", default=0.25, min=0.0, max=1.0)
    strength: FloatProperty(name="Strength", default=1.0, min=0.0, max=1.0)
    color_overlay: FloatProperty(name="Color Overlay", default=0.0, min=0.0, max=1.0,
                                 description="Blend the map's own colours over the base colour")
    break_tiling: FloatProperty(
        name="Break Repetition", default=1.0, min=0.0, max=1.0, subtype="FACTOR",
        description="Hide the repetition of the imperfection map on large surfaces: a second, differently placed copy of it "
                    "is mixed in through a noise mask (one more texture lookup). 0 = off")
    all_materials: BoolProperty(name="All Materials", default=False,
                                description="Add the layer to every material of the object (shared seed, so the "
                                            "pattern continues across material borders)")

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def invoke(self, context, event):
        s = context.scene.grit
        if s.imperfection_map and s.imperfection_map != "NONE":
            self.map = s.imperfection_map
        return self.execute(context)

    def execute(self, context):
        if self.map == "NONE":
            self.report({"ERROR"}, "No imperfection maps found (set a folder in the add-on preferences)")
            return {"CANCELLED"}
        o = context.active_object

        def one(_i=None, _m=None):
            materials.add_imperfection_layer(o, self.map, self.scale, self.rotation, self.blend,
                                             self.strength, self.color_overlay, break_tiling=self.break_tiling)
        materials.for_each_material(o, one) if self.all_materials else one()
        return {"FINISHED"}


class GRIT_OT_add_edge_wear(bpy.types.Operator):
    """Add Edge Wear & Grime (chipped paint over metal + cavity grime) to the active material"""
    bl_idname = "grit.add_edge_wear"
    bl_label = "Add Edge Wear & Grime"
    bl_options = {"REGISTER", "UNDO"}
    wear: FloatProperty(name="Wear", default=0.5, min=0.0, max=1.0)
    metal: bpy.props.FloatVectorProperty(name="Metal", subtype="COLOR", size=4, default=(0.72, 0.72, 0.74, 1.0), min=0.0, max=1.0)
    with_attribute: BoolProperty(name="Add Edge Distance Modifier", default=True,
                                 description="Add 'Grit Edge Distance' (exact, scale-aware edges; works in EEVEE)")
    all_materials: BoolProperty(name="All Materials", default=False,
                                description="Add the layer to every material of the object (shared seed, so the "
                                            "pattern continues across material borders)")
    material_border: BoolProperty(name="Wear Material Borders", default=False,
                                  description="Borders between materials count as worn edges (Edge Distance)")

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def invoke(self, context, event):
        self.all_materials = context.scene.grit.all_materials
        self.material_border = context.scene.grit.material_border and self.all_materials
        return self.execute(context)

    def execute(self, context):
        o = context.active_object
        if self.all_materials:
            materials.for_each_material(o, lambda i, m: materials.add_edge_wear_role(o, tuple(self.metal), self.wear))
        else:
            materials.add_edge_wear(o, metal=tuple(self.metal), wear=self.wear, use_attribute=False)
        if self.with_attribute or self.material_border:
            materials.add_edge_distance_modifier(o, **{"Material Border Weight": 1.0 if self.material_border else 0.0})
        return {"FINISHED"}


class GRIT_OT_add_panels(bpy.types.Operator):
    """Add shader-only sci-fi panel lines, rivets and vents (bump) to the active material"""
    bl_idname = "grit.add_panels"
    bl_label = "Add Sci-Fi Panels"
    bl_options = {"REGISTER", "UNDO"}
    scale: FloatProperty(name="Scale", default=2.0, min=0.01, max=1000.0)
    vents: FloatProperty(name="Vents", default=0.25, min=0.0, max=1.0)
    rivets: FloatProperty(name="Rivets", default=1.0, min=0.0, max=1.0)

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def execute(self, context):
        materials.add_scifi_panels(context.active_object, self.scale, self.vents, self.rivets)
        return {"FINISHED"}


class GRIT_OT_add_engraving(bpy.types.Operator):
    """Add a Fantasy Engrave layer (engraved/embossed pattern with metal inlay) to the active material"""
    bl_idname = "grit.add_engraving"
    bl_label = "Add Fantasy Engraving"
    bl_options = {"REGISTER", "UNDO"}
    pattern: EnumProperty(name="Pattern", items=_orn_items)
    scale: FloatProperty(name="Scale", default=1.0, min=0.001, max=1000.0)
    emboss: BoolProperty(name="Emboss", default=False)
    depth: FloatProperty(name="Depth", default=0.6, min=0.0, max=5.0)
    inlay: FloatProperty(name="Inlay", default=0.85, min=0.0, max=1.0)

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def execute(self, context):
        if self.pattern == "NONE":
            self.report({"ERROR"}, "No ornament masks found")
            return {"CANCELLED"}
        materials.add_engraving(context.active_object, self.pattern, self.scale, self.emboss, self.depth, self.inlay)
        return {"FINISHED"}


class GRIT_OT_add_edge_attribute(bpy.types.Operator):
    """Legacy v0.1: per-vertex grit_edge / grit_cavity mask (needs subdivision). Prefer Add Edge Distance"""
    bl_idname = "grit.add_edge_attribute"
    bl_label = "Add Legacy Edge Mask (v0.1)"
    bl_options = {"REGISTER", "UNDO"}
    subdivide: IntProperty(name="Subdivide", default=-1, min=-1, max=6, description="-1 = automatic from face count")

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def execute(self, context):
        materials.add_edge_attribute_modifier(context.active_object, self.subdivide)
        return {"FINISHED"}


class GRIT_OT_add_greebles(bpy.types.Operator):
    """Add the Grit Greebles Geometry Nodes modifier (inset/extruded panels + scattered kitbash parts)"""
    bl_idname = "grit.add_greebles"
    bl_label = "Add Greebles Modifier"
    bl_options = {"REGISTER", "UNDO"}
    seed: IntProperty(name="Seed", default=0)
    density: FloatProperty(name="Scatter Density", default=40.0, min=0.0)
    subdivisions: IntProperty(name="Panel Subdivisions", default=2, min=0, max=6)

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def execute(self, context):
        o = context.active_object
        mod = gg.add_modifier(o, gg.greebles(), "Grit Greebles")
        gg.set_modifier_input(mod, "Seed", self.seed)
        gg.set_modifier_input(mod, "Scatter Density", self.density)
        gg.set_modifier_input(mod, "Panel Subdivisions", self.subdivisions)
        coll = context.scene.grit.greeble_collection
        if coll:
            gg.set_modifier_input(mod, "Use Collection", True)
            gg.set_modifier_input(mod, "Collection", coll)
        # edge data / streak modifiers after the greebles so greebles get edge wear too
        materials.order_modifiers(o)
        return {"FINISHED"}


# ---- bake: progress shown in the panel, and the state of the background bake -------------------------------
_BAKE = {"running": False, "done": False, "cancelled": False}


def _on_bake_done(*_args):
    _BAKE["done"] = True


def _on_bake_cancel(*_args):
    _BAKE["cancelled"] = True


def _watch_bake(on):
    for handlers, fn in ((bpy.app.handlers.object_bake_complete, _on_bake_done),
                         (bpy.app.handlers.object_bake_cancel, _on_bake_cancel)):
        while fn in handlers:
            handlers.remove(fn)
        if on:
            handlers.append(fn)


def _job_running():
    return bpy.app.is_job_running("OBJECT_BAKE")


def _show_progress(context, text, fraction=0.0):
    """Status line of the Bake section (empty text hides it), also in Blender's status bar."""
    wm = context.window_manager
    wm.grit_bake_status = text
    wm.grit_bake_progress = min(max(fraction, 0.0), 1.0)
    try:
        context.workspace.status_text_set(f"Grit: {text}  (Esc cancels)" if text else None)
    except Exception:
        pass
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type in {"VIEW_3D", "PROPERTIES"}:
                area.tag_redraw()


class GRIT_OT_bake_pbr(bpy.types.Operator):
    """Bake the active object's materials to PBR maps (Cycles), or all selected objects into one shared set.
    With 'Keep Blender Responsive' the maps are baked one after another as background jobs: the interface stays
    usable, the Bake section shows the progress and Esc cancels"""
    bl_idname = "grit.bake_pbr"
    bl_label = "Bake PBR Maps"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        o = context.active_object
        return o is not None and o.type in {"MESH", "CURVE"}

    # ---- what to bake: a generator of bake steps and what to do with its result ---------------------------------
    def _plan(self, context):
        s = context.scene.grit
        maps = [m for m in bake.MAPS + bake.OPTIONAL_MAPS if getattr(s, "bake_" + m, False)]
        if not maps:
            self.report({"ERROR"}, "No maps selected")
            return None
        if s.bake_output.startswith("//") and not bpy.data.filepath:
            self.report({"ERROR"}, "Save the .blend first or choose an absolute output folder")
            return None
        msgs = []

        def note(m):
            print("[grit]", m)
            msgs.append(m)
        for o in ([context.active_object] if s.bake_scope == "ACTIVE" else context.selected_objects):
            if o is not None and o.type == "MESH":
                materials.order_modifiers(o)          # a 'Smooth by Angle' added after Grit's modifiers
        if s.bake_scope == "SELECTED":
            objs = [o for o in context.selected_objects
                    if o.type in {"MESH", "CURVE"} and not o.get("grit_game_asset")]
            if len(objs) < 2:
                self.report({"ERROR"}, "Grit: select two or more objects for a shared texture set")
                return None
            gen = bake.bake_set_steps(objs, s.bake_output, s.bake_set_name or "Set", int(s.bake_resolution),
                                      s.bake_samples, s.bake_margin, maps, s.bake_pack_orm, s.bake_directx_normal,
                                      report=note, fill_gaps=s.bake_fill_gaps, engine=s.bake_engine,
                                      normal_16bit=s.bake_normal_16bit, vertex_masks=s.bake_vertex_masks,
                                      seam_mode=s.uv_seam_mode, device=s.bake_device,
                                      clean_mesh=s.bake_clean_mesh, file_format=s.bake_file_format)

            def finish(res):
                n = sum(1 for v in res.values() if bake.is_map_file(v))
                d = res.get("texel_density")
                self.report({"INFO"}, f"Grit: {len(res['game_assets'])} objects baked into one set of {n} maps"
                                      + (f" at {d:.0f} px/m" if d else "") + f" ({bpy.path.abspath(s.bake_output)})")
            return gen, finish
        # the UV name is a scene setting (Game UV sets it to 'UVGame'), but layers belong to objects: an object
        # without that layer bakes into its active render UV instead of failing
        obj = context.active_object
        sources = None
        if s.bake_scope == "HIGH_LOW":
            sources = [o for o in context.selected_objects if o is not obj and o.type in {"MESH", "CURVE"}]
            if obj.type != "MESH" or not sources:
                self.report({"ERROR"}, "Grit: select the high-poly object(s), then the low-poly mesh last (active)")
                return None
        uv_pick = s.bake_uv_map or None
        if uv_pick:
            ev = obj.evaluated_get(context.evaluated_depsgraph_get()).data
            layers = getattr(ev, "uv_layers", None)
            if layers is not None and uv_pick not in layers:
                note(f"Grit: warning: '{obj.name}' has no UV map '{uv_pick}'; using its active render UV map")
                uv_pick = None
        gen = bake.bake_pbr_steps(obj, s.bake_output, int(s.bake_resolution), s.bake_samples,
                                  s.bake_margin, maps, s.bake_pack_orm, s.bake_directx_normal,
                                  report=note,
                                  uv_map=uv_pick, trim_safe_margin=s.bake_trim_safe_margin,
                                  uv_mode=s.bake_uv_mode, fill_gaps=s.bake_fill_gaps,
                                  engine=s.bake_engine, game_asset=s.bake_game_asset,
                                  normal_16bit=s.bake_normal_16bit, vertex_masks=s.bake_vertex_masks,
                                  seam_mode=s.uv_seam_mode, device=s.bake_device,
                                  clean_mesh=s.bake_clean_mesh, sources=sources,
                                  ray_distance=s.bake_ray_distance, file_format=s.bake_file_format)

        def finish(res):
            if s.bake_make_material and not s.bake_game_asset:
                bake.build_baked_material(obj, res)
            d = res.get("texel_density")
            dens = ""
            if d:
                want = uvtools.resolution_for_density(d, int(s.bake_resolution), s.texel_target)
                dens = f", {d:.0f} px/m"
                if want and want != int(s.bake_resolution):
                    dens += f" ({want} px gives {s.texel_target:.0f} px/m)"
            for m in msgs:   # things the user has to know about, not just the console
                if "warning" in m.lower() or "_bake_mesh" in m or "-> baking into" in m:
                    self.report({"WARNING"}, m.replace("Grit: warning: ", "Grit: "))
            n = sum(1 for v in res.values() if bake.is_map_file(v))
            self.report({"INFO"}, f"Grit: baked {n} maps (UV '{res['uv_map']}'{dens}, margin {res['margin']}px, "
                                  f"{res['margin_reason']}{', gaps filled' if res.get('gap_fill') else ''}"
                                  f"{', onto the clean mesh' if res.get('baked_from') and not sources else ''}"
                                  f"{', from the selected objects' if sources else ''}) to "
                                  f"{bpy.path.abspath(s.bake_output)}"
                                  + (f"; game-ready copy '{res['game_asset']}'" if res.get("game_asset") else ""))
        return gen, finish

    # ---- blocking: scripts, background mode, or the option switched off -----------------------------------------
    def execute(self, context):
        if _BAKE["running"]:
            self.report({"ERROR"}, "Grit: a bake is already running")
            return {"CANCELLED"}
        plan = self._plan(context)
        if plan is None:
            return {"CANCELLED"}
        gen, finish = plan
        wm = context.window_manager
        wm.progress_begin(0, 100)
        try:
            res = bake.run_steps(gen, progress=lambda st: wm.progress_update(int(st.fraction * 100)))
        except RuntimeError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        finally:
            wm.progress_end()
        finish(res)
        return {"FINISHED"}

    # ---- in the background: one Blender bake job per map --------------------------------------------------------
    def invoke(self, context, event):
        s = context.scene.grit
        if bpy.app.background or context.window is None or not s.bake_background:
            return self.execute(context)
        if _BAKE["running"] or _job_running():
            self.report({"ERROR"}, "Grit: a bake is already running")
            return {"CANCELLED"}
        plan = self._plan(context)
        if plan is None:
            return {"CANCELLED"}
        self._gen, self._finish = plan
        self._waiting = False
        self._idle = 0
        _BAKE.update(running=True, done=False, cancelled=False)
        _watch_bake(True)
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.2, window=context.window)
        wm.modal_handler_add(self)
        _show_progress(context, "Preparing the bake", 0.0)
        return {"RUNNING_MODAL"}

    def _end(self, context, result=None, error=None, cancelled=False):
        try:
            self._gen.close()                    # restores the scene if the bake did not run to its end
        except Exception as e:
            print("[grit] clean-up after the bake:", e)
        if getattr(self, "_timer", None) is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        _watch_bake(False)
        _BAKE.update(running=False, done=False, cancelled=False)
        _show_progress(context, "")
        if error is not None:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if cancelled or result is None:
            self.report({"WARNING"}, "Grit: bake cancelled; nothing was changed")
            return {"CANCELLED"}
        self._finish(result)
        return {"FINISHED"}

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}              # everything else goes to Blender: the interface stays usable
        running = _job_running()
        if _BAKE["cancelled"]:                   # Esc in Blender's bake job, or the Stop button
            if running:
                return {"PASS_THROUGH"}          # the job is still winding down / finishing its map
            return self._end(context, cancelled=True)
        if self._waiting:                        # a bake job is running
            self._idle = 0 if running else self._idle + 1
            # normally the 'bake complete' handler says so; a job that is gone for three ticks has ended too
            if not (_BAKE["done"] and not running) and self._idle < 3:
                return {"PASS_THROUGH"}
            self._waiting = False
        try:
            while True:                          # up to the next bake that runs as a job
                step = next(self._gen)
                _show_progress(context, step.text, step.fraction)
                if not isinstance(step, bake.Bake):
                    continue
                _BAKE.update(done=False, cancelled=False)
                started = step.run("INVOKE_DEFAULT")
                if "RUNNING_MODAL" in started:
                    self._waiting, self._idle = True, 0
                    return {"PASS_THROUGH"}
                if "FINISHED" not in started:    # Blender would not start it as a job: bake this one here
                    step.run("EXEC_DEFAULT")
        except StopIteration as e:
            return self._end(context, result=e.value)
        except Exception as e:                   # a failed bake: the scene is restored in _end
            return self._end(context, error=e)

    def cancel(self, context):                   # Blender ends the operator (file load, quit)
        if getattr(self, "_gen", None) is not None:
            self._end(context, cancelled=True)


class GRIT_OT_bake_cancel(bpy.types.Operator):
    """Stop the background bake after the map that is being baked (Esc stops that map at once). Nothing is
    changed by a stopped bake"""
    bl_idname = "grit.bake_cancel"
    bl_label = "Stop"

    def execute(self, context):
        if _BAKE["running"] and not _BAKE["cancelled"]:
            _BAKE["cancelled"] = True
            _show_progress(context, "Stopping after this map", context.window_manager.grit_bake_progress)
        else:                                    # nothing is running any more: clear a stale progress line
            _watch_bake(False)
            _BAKE.update(running=False, done=False, cancelled=False)
            _show_progress(context, "")
        return {"FINISHED"}


class GRIT_OT_make_seamless(bpy.types.Operator):
    """Make an image tileable (offset + crossfade of the border band). Creates '<name>_seamless' (packed)"""
    bl_idname = "grit.make_seamless"
    bl_label = "Make Seamless"
    bl_options = {"REGISTER", "UNDO"}
    image_name: StringProperty(name="Image", description="Image datablock name (empty = from panel / editor)")
    blend: FloatProperty(name="Blend Width", default=0.15, min=0.01, max=1.0)
    replace_in_nodes: BoolProperty(name="Use in Material", default=True,
                                   description="Swap the result into the active Image Texture node")

    def _image(self, context):
        if self.image_name:
            return bpy.data.images.get(self.image_name)
        sp = context.space_data
        if sp and sp.type == "IMAGE_EDITOR" and sp.image:
            return sp.image
        if sp and sp.type == "NODE_EDITOR" and sp.edit_tree:
            n = sp.edit_tree.nodes.active
            if n and n.bl_idname == "ShaderNodeTexImage" and n.image:
                return n.image
        return context.scene.grit.seamless_image

    def execute(self, context):
        img = self._image(context)
        if img is None:
            self.report({"ERROR"}, "No image: pick one in the Image Tools panel")
            return {"CANCELLED"}
        try:
            res, before, after = seamless.make_seamless_image(img, self.blend)
        except RuntimeError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        if self.replace_in_nodes:
            sp = context.space_data
            if sp and sp.type == "NODE_EDITOR" and sp.edit_tree:
                n = sp.edit_tree.nodes.active
                if n and n.bl_idname == "ShaderNodeTexImage" and n.image == img:
                    n.image = res
            if sp and sp.type == "IMAGE_EDITOR":
                sp.image = res
        context.scene.grit.seamless_image = res
        self.report({"INFO"}, f"{res.name}: seam ratio H {before[0]:.2f}->{after[0]:.2f}, V {before[1]:.2f}->{after[1]:.2f}")
        return {"FINISHED"}


class GRIT_OT_rebuild_groups(bpy.types.Operator):
    """(Re)create all Grit node groups in this file"""
    bl_idname = "grit.rebuild_groups"
    bl_label = "Create / Update Node Groups"
    bl_options = {"REGISTER", "UNDO"}
    mark_assets: BoolProperty(name="Mark as Assets", default=False)

    def execute(self, context):
        groups = sg.build_all() + gg.build_all()
        if self.mark_assets:
            for g in groups:
                if g.name not in (sg.NG_PANEL_2D, gg.NG_EDGE_ATTR):
                    g.asset_mark()
        self.report({"INFO"}, f"Grit: {len(groups)} node groups ready")
        return {"FINISHED"}


# ---------------------------------------------------------------------------------------------
# v0.2
# ---------------------------------------------------------------------------------------------

class GRIT_OT_add_weathering(bpy.types.Operator):
    """Stack a weathering / rust / erosion / grime layer on the active material (shared Mask/Amount interface)"""
    bl_idname = "grit.add_weathering"
    bl_label = "Add Weathering Layer"
    bl_options = {"REGISTER", "UNDO"}
    kind: EnumProperty(name="Layer", items=weathering.kind_items)
    amount: FloatProperty(name="Amount", default=0.5, min=0.0, max=1.0)
    scale: FloatProperty(name="Scale", default=1.0, min=0.001, max=1000.0)
    seed: FloatProperty(name="Seed", default=0.0, min=0.0, max=1000.0)
    add_geometry: BoolProperty(name="Add Needed Modifiers", default=True,
                               description="Add Edge Distance (and Gravity Streaks for streak-based layers) if missing")
    all_materials: BoolProperty(name="All Materials", default=False,
                                description="Add the layer to every material of the object (shared seed, so the "
                                            "pattern continues across material borders)")

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def invoke(self, context, event):
        self.kind = context.scene.grit.weather_kind
        self.all_materials = context.scene.grit.all_materials
        return self.execute(context)

    def execute(self, context):
        o = context.active_object
        if self.all_materials:
            materials.for_each_material(o, lambda i, m: materials.add_weathering(o, self.kind, amount=self.amount,
                                                                                 scale=self.scale, seed=self.seed))
        else:
            materials.add_weathering(o, self.kind, amount=self.amount, scale=self.scale, seed=self.seed)
        if self.add_geometry:
            materials.ensure_edge_sources(o, streaks=self.kind in ("gravity_grime", "rust_streak", "oil_leak",
                                                                    "water_runnels"))
        return {"FINISHED"}


class _GeoOp:
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None


class GRIT_OT_add_edge_distance(_GeoOp, bpy.types.Operator):
    """Add 'Grit Edge Distance': exact per-corner edge/cavity distances (grit_edge_d, grit_cav_d, grit_face_size,
    grit_protrusion) with per-edge-type weights. Default edge source for Edge Wear and the weathering layers"""
    bl_idname = "grit.add_edge_distance"
    bl_label = "Add Edge Distance"

    def execute(self, context):
        materials.add_edge_distance_modifier(context.active_object)
        return {"FINISHED"}


class GRIT_OT_add_streaks(_GeoOp, bpy.types.Operator):
    """Add 'Grit Gravity Streaks': anisotropic streaks below ledges/edges (grit_streak, pdl_src_dist)"""
    bl_idname = "grit.add_streaks"
    bl_label = "Add Gravity Streaks"
    subdivide: IntProperty(name="Subdivide", default=-1, min=-1, max=4, description="-1 = automatic")

    def execute(self, context):
        materials.add_streak_modifier(context.active_object, self.subdivide)
        return {"FINISHED"}


class GRIT_OT_add_shading_bevel(_GeoOp, bpy.types.Operator):
    """Add 'Grit Shading Bevel': hard edges look rounded, with an adjustable width, while the shape, the UVs and
    the silhouette stay as they are. Works in EEVEE and Cycles; the bake writes it into the normal map. Run it
    again on an object that has it to pick up new UV maps"""
    bl_idname = "grit.add_shading_bevel"
    bl_label = "Add Shading Bevel"
    width: FloatProperty(name="Width", default=0.0, min=0.0, soft_max=1.0, subtype="DISTANCE", unit="LENGTH",
                         description="Width of the bevel on each face. 0 = 1.5 % of the object's size")
    strength: FloatProperty(name="Strength", default=1.0, min=0.0, max=1.0, subtype="FACTOR")
    corner: FloatProperty(name="Corner", default=1.0, min=0.0, max=1.0, subtype="FACTOR",
                          description="1 = round corners, 0 = mitred corners")
    flatten: FloatProperty(name="Flatten", default=0.0, min=0.0, max=1.0, subtype="FACTOR",
                           description="Flat facets with soft bands between them on smooth-shaded surfaces")

    @classmethod
    def poll(cls, context):
        if not gg.HAS_SET_NORMAL:
            cls.poll_message_set("Shading Bevel needs Blender 4.5 or newer")
            return False
        return _mesh_obj(context) is not None

    def execute(self, context):
        objs = [o for o in context.selected_objects if o.type == "MESH"] or [context.active_object]
        if context.active_object not in objs and context.active_object.type == "MESH":
            objs.append(context.active_object)
        for o in objs:
            had = materials.shading_bevel_modifier(o) is not None
            kw = {}
            if not had or self.options.is_repeat or self.properties.is_property_set("width"):
                kw["Width"] = self.width if self.width > 0.0 else 0.015 * max(max(o.dimensions), 1e-6)
            for key, prop in (("Strength", "strength"), ("Corner", "corner"), ("Flatten", "flatten")):
                if not had or self.options.is_repeat or self.properties.is_property_set(prop):
                    kw[key] = getattr(self, prop)
            if self.flatten > 0.0 and (not had or self.properties.is_property_set("flatten")):
                kw["Min Angle"] = math.radians(3.0)             # the facets of a smooth surface meet at small angles
            materials.add_shading_bevel_modifier(o, **kw)
            if len(o.data.uv_layers) > 3:
                self.report({"WARNING"}, f"'{o.name}' has more than three UV maps; only the first three are kept "
                                         "in place on the bevel faces")
        return {"FINISHED"}


class GRIT_OT_add_erode(_GeoOp, bpy.types.Operator):
    """Add 'Grit Erode Edges': geometric chipping/rounding of sharp edges (hero props; heavy)"""
    bl_idname = "grit.add_erode"
    bl_label = "Add Erode Edges"
    subdivide: IntProperty(name="Subdivide", default=-1, min=-1, max=7, description="-1 = automatic")

    def execute(self, context):
        materials.add_erode_modifier(context.active_object, self.subdivide)
        return {"FINISHED"}


class GRIT_OT_add_panel_cells(_GeoOp, bpy.types.Operator):
    """Add 'Grit Panel Cells': UV-conforming panel cells (pdl_panel_id, pdl_panel_uv, grit_seam_d); add the
    'Panel Cells' weathering layer to shade them"""
    bl_idname = "grit.add_panel_cells"
    bl_label = "Add Panel Cells"
    shade: BoolProperty(name="Add Panel Cells Layer", default=True)

    def execute(self, context):
        o = context.active_object
        if not o.data.uv_layers:
            self.report({"WARNING"}, "Panel Cells follow the UV map; this mesh has none")
        materials.add_panel_cells_modifier(o)
        if self.shade:
            materials.add_weathering(o, "panel_cells", amount=0.8)
        return {"FINISHED"}


_TRIM_ITEMS = [(k, v, v) for k, v in trim.KINDS.items()]


def _trim_items(self, context):
    return _TRIM_ITEMS


class GRIT_OT_add_trim_material(bpy.types.Operator):
    """Generate a pipe/cable trim sheet material (packed images, samples the 'UVMap' layer) and assign it"""
    bl_idname = "grit.add_trim_material"
    bl_label = "Add Trim Material"
    bl_options = {"REGISTER", "UNDO"}
    kind: EnumProperty(name="Trim", items=_trim_items)
    resolution: EnumProperty(name="Height", default="512", items=[(str(r), f"{2 * r} x {r}", "") for r in (256, 512, 1024, 2048)])

    def invoke(self, context, event):
        self.kind = context.scene.grit.trim_kind
        return self.execute(context)

    def execute(self, context):
        s = context.scene.grit
        mat = trim.trim_material(self.kind, int(self.resolution), wear=s.trim_wear, dirt=s.trim_dirt, rust=s.trim_rust)
        o = context.active_object
        if o and o.type == "MESH":
            if o.material_slots:
                o.material_slots[o.active_material_index].material = mat
            else:
                o.data.materials.append(mat)
        self.report({"INFO"}, f"Grit: {mat.name}")
        return {"FINISHED"}


class GRIT_OT_trim_fit(bpy.types.Operator):
    """Lay the selected faces onto a strip of a trim sheet: each UV island is turned so that its long side runs
    along the strip, scaled to the strip's height and moved to its start. Texels stay square; the strip repeats
    along U. With no faces selected (or in Object Mode) every face is placed"""
    bl_idname = "grit.trim_fit"
    bl_label = "Fit to Trim Strip"
    bl_options = {"REGISTER", "UNDO"}
    unwrap: BoolProperty(name="Unwrap First", default=False,
                         description="Unwrap the selected faces before placing them (Edit Mode; cuts at seams)")
    turn: BoolProperty(name="Turn 90\u00b0", default=False, description="Run the short side along the strip")
    flip: BoolProperty(name="Flip", default=False, description="Turn the faces upside down on the strip")

    @classmethod
    def poll(cls, context):
        o = context.active_object
        return o is not None and o.type == "MESH"

    def execute(self, context):
        s = context.scene.grit
        o = context.active_object
        v0, v1 = {"WRAP": trim.WRAP_ROW, "CARD": trim.CARD_ROW}.get(s.trim_fit_row, (s.trim_fit_v_min, s.trim_fit_v_max))
        if v1 - v0 < 1e-4:
            self.report({"ERROR"}, "Grit: the strip has no height (V Max must be above V Min)")
            return {"CANCELLED"}
        if self.unwrap:
            if o.mode != "EDIT":
                self.report({"ERROR"}, "Grit: Unwrap First works in Edit Mode, on the selected faces")
                return {"CANCELLED"}
            bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=0.0)
        try:
            n = uvtools.fit_to_strip(o, v0, v1, aspect=s.trim_fit_aspect, turn=self.turn, flip=self.flip)
        except RuntimeError as e:
            self.report({"ERROR"}, f"Grit: {e}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Grit: {n} UV island(s) placed on the strip V {v0:.3f} to {v1:.3f}")
        return {"FINISHED"}


class GRIT_OT_export_trim(bpy.types.Operator):
    """Export a trim sheet as game-ready PNGs: albedo, normal (GL + DX), 16-bit height, roughness, metallic, AO,
    ID, packed ORM, plus a json with the row layout and the safe bake margin"""
    bl_idname = "grit.export_trim"
    bl_label = "Export Trim Sheet"
    bl_options = {"REGISTER"}
    kind: EnumProperty(name="Trim", items=_trim_items)
    resolution: EnumProperty(name="Height", default="1024", items=[(str(r), f"{2 * r} x {r}", "") for r in (256, 512, 1024, 2048)])

    def invoke(self, context, event):
        s = context.scene.grit
        self.kind = s.trim_kind
        self.resolution = s.trim_resolution
        return self.execute(context)

    def execute(self, context):
        s = context.scene.grit
        if s.trim_output.startswith("//") and not bpy.data.filepath:
            self.report({"ERROR"}, "Save the .blend first or choose an absolute output folder")
            return {"CANCELLED"}
        paths = trim.export_trim(self.kind, s.trim_output, int(self.resolution), wear=s.trim_wear, dirt=s.trim_dirt,
                                 rust=s.trim_rust)
        self.report({"INFO"}, f"Grit: trim sheet ({len(paths) - 1} maps) -> {bpy.path.abspath(s.trim_output)}")
        return {"FINISHED"}


class GRIT_OT_add_pipe_run(bpy.types.Operator):
    """Pipe/cable bundle along the active curve (or mesh edges), snapped onto the other selected mesh, with clamps;
    UVs go into the trim sheet's wrap row ('UVMap') plus a unique bake layout ('UVUnique')"""
    bl_idname = "grit.add_pipe_run"
    bl_label = "Add Pipe Run"
    bl_options = {"REGISTER", "UNDO"}
    pipe_trim: EnumProperty(name="Pipe Trim", items=_trim_items)
    clamp_trim: EnumProperty(name="Clamp Trim", items=_trim_items, default=1)
    count: IntProperty(name="Count", default=3, min=1, max=16)
    radius: FloatProperty(name="Radius", default=0.04, min=0.0001, subtype="DISTANCE")
    clamp_spacing: FloatProperty(name="Clamp Spacing", default=0.4, min=0.0, subtype="DISTANCE")

    @classmethod
    def poll(cls, context):
        o = context.active_object
        return o is not None and o.type in {"CURVE", "MESH"}

    def invoke(self, context, event):
        self.pipe_trim = context.scene.grit.trim_kind
        return self.execute(context)

    def execute(self, context):
        guide = context.active_object
        surface = next((o for o in context.selected_objects if o is not guide and o.type == "MESH"), None)
        me = bpy.data.meshes.new("Grit Pipe Run")
        obj = bpy.data.objects.new("Grit Pipe Run", me)
        context.collection.objects.link(obj)
        ts = context.scene.grit
        worn = dict(wear=ts.trim_wear, dirt=ts.trim_dirt, rust=ts.trim_rust)
        pmat = trim.trim_material(self.pipe_trim, 512, **worn)
        cmat = pmat if self.clamp_trim == self.pipe_trim else trim.trim_material(self.clamp_trim, 512, **worn)
        me.materials.append(pmat)
        if cmat is not pmat:
            me.materials.append(cmat)
        mod = gg.add_modifier(obj, gg.pipe_run(), "Grit Pipe Run")
        for k, v in (("Guide", guide), ("Surface", surface), ("Count", self.count), ("Radius", self.radius),
                     ("Clamp Spacing", self.clamp_spacing), ("Pipe Material", pmat), ("Clamp Material", cmat)):
            gg.set_modifier_input(mod, k, v)
        obj["grit_trim_gutter"] = trim.GUTTER
        for o in context.selected_objects:
            o.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        self.report({"INFO"}, "Grit: Pipe Run" + (f" on '{surface.name}'" if surface else " (no surface selected)"))
        return {"FINISHED"}


class GRIT_OT_game_uv(bpy.types.Operator):
    """Write a game-ready UV layout into a new 'UVGame' layer (existing UV layers are not changed): Smart UV Project,
relax curved charts with a real unwrap, average texel density, pack with rotation"""
    bl_idname = "grit.game_uv"
    bl_label = "Game UV"
    bl_options = {"REGISTER", "UNDO"}

    angle_limit: bpy.props.FloatProperty(name="Angle Limit", default=66.0, min=1.0, max=89.0,
                                         description="Smart UV Project chart angle (degrees)")
    relax_above: bpy.props.FloatProperty(name="Relax Above", default=1.0, min=0.0, max=30.0,
                                         description="Charts with more angle distortion (deg) get a real unwrap; 0 = off")
    set_render: bpy.props.BoolProperty(name="Make Active Render UV", default=False)

    @classmethod
    def poll(cls, context):
        o = context.active_object
        return o is not None and o.type == "MESH"

    def execute(self, context):
        o = context.active_object
        s = context.scene.grit
        try:
            q = uvtools.game_unwrap(o, uvtools.GAME_UV, int(s.bake_resolution), s.uv_margin_px, self.angle_limit,
                                    self.relax_above, seam_mode=s.uv_seam_mode)
        except RuntimeError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        if self.set_render:
            for l in o.data.uv_layers:
                l.active_render = (l.name == uvtools.GAME_UV)
        s.bake_uv_map = uvtools.GAME_UV
        self.report({"INFO"}, f"Grit: '{uvtools.GAME_UV}' written ({uvtools.describe(q)}, coverage "
                              f"{round(100 * q['uv_area'])}%, smallest gap {q['min_gap_px']} px, "
                              f"{q['relaxed_faces']} faces relaxed)")
        return {"FINISHED"}


class GRIT_OT_check_uvs(bpy.types.Operator):
    """Report collapsed, overlapping and stretched UVs of every UV layer of the active object (evaluated mesh)"""
    bl_idname = "grit.check_uvs"
    bl_label = "Check UVs"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        o = context.active_object
        return o is not None and o.type == "MESH"

    def execute(self, context):
        o = context.active_object
        me = o.evaluated_get(context.evaluated_depsgraph_get()).data
        if not me.uv_layers:
            self.report({"WARNING"}, "Grit: no UV layers (the bake would create 'UVGame')")
            return {"FINISHED"}
        s = context.scene.grit
        res = int(s.bake_resolution)
        names = [l.name for l in me.uv_layers]
        # The exact overlap test runs in Edit Mode on a throw-away copy of the evaluated mesh. Edit Mode
        # re-allocates mesh data, so nothing read from a mesh before this point is used after it.
        pm = bpy.data.meshes.new_from_object(o.evaluated_get(context.evaluated_depsgraph_get()),
                                             preserve_all_data_layers=True,
                                             depsgraph=context.evaluated_depsgraph_get())
        probe = bpy.data.objects.new("__grit_uv_probe", pm)
        context.scene.collection.objects.link(probe)
        try:
            overlaps = {n: uvtools.overlapping_faces(probe, n) for n in names}
        finally:
            bpy.data.objects.remove(probe)
            bpy.data.meshes.remove(pm)
        me = o.evaluated_get(context.evaluated_depsgraph_get()).data
        for name in names:
            q = uvtools.uv_quality(me, name)
            n = overlaps.get(name)
            if q is not None and n is not None and not q["out_of_01"]:
                q["overlap_faces"], q["overlap"] = n, bool(q["overlap"] or n > 0)
            d = uvtools.texel_density(me, name, res, o.matrix_world, context.scene.unit_settings.scale_length)
            dens = ""
            if d:
                want = uvtools.resolution_for_density(d, res, s.texel_target)
                dens = f"; {d:.0f} px/m at {res} px"
                if want and want != res:
                    dens += f" ({want} px gives {s.texel_target:.0f} px/m)"
            self.report({"WARNING"} if uvtools.needs_unwrap(q) else {"INFO"},
                        f"UV '{name}': {uvtools.describe(q)}{dens}")
        return {"FINISHED"}


# ---------------------------------------------------------------------------------------------
# v0.3: base materials, wear roles, decals
# ---------------------------------------------------------------------------------------------

class GRIT_OT_apply_base_material(bpy.types.Operator):
    """Assign a procedural PBR base material (object space, no UVs needed), optionally with a hard-surface wear stack"""
    bl_idname = "grit.apply_base_material"
    bl_label = "Apply Base Material"
    bl_options = {"REGISTER", "UNDO"}
    base: EnumProperty(name="Base", items=base_materials.base_items)
    scale: FloatProperty(name="Pattern Scale", default=1.0, min=0.01, max=100.0)
    slot: EnumProperty(name="Slots", default="ACTIVE", items=[("ACTIVE", "Active Slot", ""), ("ALL", "All Slots", "")])
    wear_preset: EnumProperty(name="Wear", items=materials.wear_preset_items)
    material_border: BoolProperty(name="Wear Material Borders", default=True)

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def invoke(self, context, event):
        s = context.scene.grit
        self.base = s.base_material
        self.wear_preset = s.base_wear_preset
        return self.execute(context)

    def execute(self, context):
        objs = [o for o in context.selected_objects if o.type == "MESH"] or [context.active_object]
        for o in objs:
            base_materials.apply_base_material(o, self.base, self.scale, self.slot, self.wear_preset,
                                               self.material_border)
        self.report({"INFO"}, f"Grit: base '{base_materials.BASES[self.base][0]}' on {len(objs)} object(s)")
        return {"FINISHED"}


class GRIT_OT_guess_wear_roles(bpy.types.Operator):
    """Reset every material of the active object to the guessed wear role and report the result"""
    bl_idname = "grit.guess_wear_roles"
    bl_label = "Guess Wear Roles"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def execute(self, context):
        out = []
        for _i, m in materials.material_slots_unique(context.active_object):
            m.grit_wear_role = "AUTO"
            out.append(f"{m.name}: {materials.guess_wear_role(m).title()}")
        self.report({"INFO"}, "; ".join(out) or "No materials")
        return {"FINISHED"}


class _DecalProps:
    source: EnumProperty(name="Source", default="ATLAS", items=[
        ("ATLAS", "Library", "A decal from the library: bundled, your decal folder, or imported into this file"),
        ("IMAGE", "Image Files", "Colour (+alpha) / normal / height / roughness image files, used once")])
    cell: EnumProperty(name="Decal", items=decals.cell_items)
    alpha_mode: EnumProperty(name="Alpha From", default="AUTO", items=decal_lib.ALPHA_MODES,
                             description="Image Files: where the decal is when the image has no alpha channel")
    alpha_image: StringProperty(name="Alpha / Mask", subtype="FILE_PATH")
    atlas: StringProperty(name="Atlas JSON", subtype="FILE_PATH", default="",
                          description="Other atlas description (empty = bundled sample atlas)")
    color_image: StringProperty(name="Color + Alpha", subtype="FILE_PATH")
    normal_image: StringProperty(name="Normal (OpenGL)", subtype="FILE_PATH")
    height_image: StringProperty(name="Height", subtype="FILE_PATH")
    roughness_image: StringProperty(name="Roughness", subtype="FILE_PATH")
    rect: bpy.props.FloatVectorProperty(name="UV Rect", size=4, default=(0.0, 0.0, 1.0, 1.0), min=0.0, max=1.0,
                                        description="Images: u0 v0 u1 v1 of the region to use")
    size: FloatProperty(name="Size", default=0.4, min=0.0001, max=1000.0, subtype="DISTANCE")
    depth: FloatProperty(name="Depth", default=0.0, min=0.0, max=1000.0, subtype="DISTANCE",
                         description="Reach above and below the surface. 0 = automatic (size / 4, more on curved "
                                     "surfaces, shortened to stop before an inner wall)")
    rotation: FloatProperty(name="Rotation", default=0.0, subtype="ANGLE")
    opacity: FloatProperty(name="Opacity", default=1.0, min=0.0, max=1.0)
    wear_through: FloatProperty(name="Wear Through", default=0.0, min=0.0, max=1.0,
                                description="0: decal stays pristine on top of the wear; 1: edge-wear chips cut it")
    weather_through: FloatProperty(name="Weather Through", default=0.0, min=0.0, max=1.0,
                                   description="The material's weathering layers and grime show through the decal")
    self_wear: FloatProperty(name="Flaking", default=0.0, min=0.0, max=1.0,
                             description="The decal itself flakes off in patches")
    scratches: FloatProperty(name="Scratches", default=0.0, min=0.0, max=1.0)
    fade: FloatProperty(name="Fade", default=0.0, min=0.0, max=1.0)
    normal_strength: FloatProperty(name="Normal Strength", default=1.0, min=0.0, max=4.0)
    height_strength: FloatProperty(name="Height Strength", default=1.0, min=0.0, max=10.0)
    material_scope: EnumProperty(name="Materials", default="ALL", items=[
        ("ALL", "All Materials", "Project onto every material of the object"), ("ACTIVE", "Active Material", "")])

    def _from_scene(self, context):
        s = context.scene.grit
        self.cell = s.decal_cell
        self.size = s.decal_size
        self.depth = s.decal_depth
        self.wear_through = s.decal_wear_through
        self.weather_through = s.decal_weather_through
        self.self_wear = s.decal_self_wear

    def _kwargs(self):
        kw = dict(size=self.size, rotation=self.rotation, depth=(self.depth or None),
                  materials=self.material_scope, opacity=self.opacity,
                  wear_through=self.wear_through, normal_strength=self.normal_strength,
                  height_strength=self.height_strength, weather_through=self.weather_through,
                  self_wear=self.self_wear, scratches=self.scratches, fade=self.fade)
        if self.source == "IMAGE":
            kw["images"] = {"color": self.color_image or None, "normal": self.normal_image or None,
                            "height": self.height_image or None, "roughness": self.roughness_image or None,
                            "alpha": self.alpha_image or None}
            kw["rect"] = tuple(self.rect)
            kw["alpha_mode"] = self.alpha_mode
        else:
            kw["cell"] = self.cell
            if self.atlas:
                kw["atlas"] = bpy.path.abspath(self.atlas)
        return kw


class GRIT_OT_add_decal(_DecalProps, bpy.types.Operator):
    """Project a decal (colour, alpha, roughness, normal, height) onto the active object at the 3D cursor, the
    selected faces or its top; the decal is an Empty you can move, rotate and scale afterwards"""
    bl_idname = "grit.add_decal"
    bl_label = "Add Decal"
    bl_options = {"REGISTER", "UNDO"}
    where: EnumProperty(name="Place At", default="CURSOR", items=[
        ("CURSOR", "3D Cursor", "Closest surface point to the 3D cursor"),
        ("SELECTION", "Selected Faces", "Centre / normal of the selected faces"),
        ("CENTER", "Top Center", "Top of the object's bounding box")])

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def invoke(self, context, event):
        self._from_scene(context)
        self.where = context.scene.grit.decal_where
        return self.execute(context)

    def execute(self, context):
        if self.source == "IMAGE" and not (self.color_image or self.normal_image or self.height_image
                                           or self.alpha_image):
            self.report({"ERROR"}, "Pick at least one image (colour, alpha, normal or height)")
            return {"CANCELLED"}
        o = context.active_object
        emp = decals.place_at(o, self.where, **self._kwargs())
        self.report({"INFO"}, f"Grit: decal '{emp.name}' on {o.name}")
        return {"FINISHED"}


class GRIT_OT_place_decal(_DecalProps, bpy.types.Operator):
    """Click to place a decal: move over the surface, Wheel scales, Ctrl+Wheel rotates, LMB / Enter places,
    Shift+LMB places and starts another one, Esc / RMB cancels"""
    bl_idname = "grit.place_decal"
    bl_label = "Place Decal (Interactive)"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None and context.area is not None and context.area.type == "VIEW_3D"

    def _new(self, context):
        kw = self._kwargs()
        kw["size"], kw["rotation"] = self.size, self.rotation
        self.emp = decals.place_at(self.target, "CENTER", **kw)
        self.aspect = self.emp.scale[0] / max(self.emp.scale[1], 1e-9)
        self.hit = None

    def _update(self):
        if self.hit is None:
            return
        loc, nrm = self.hit
        depth = self.depth or decals.fit_box_depth(
            self.target, decals.decal_matrix(loc, nrm, self.size, self.rotation, self.aspect), self.size * 0.25)
        self.emp.matrix_world = decals.decal_matrix(loc, nrm, self.size, self.rotation, self.aspect, depth)

    def _raycast(self, context, event):
        from bpy_extras import view3d_utils
        region, rv3d = context.region, context.region_data
        co = (event.mouse_region_x, event.mouse_region_y)
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, co)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, co)
        ev = self.target.evaluated_get(context.evaluated_depsgraph_get())
        mi = self.target.matrix_world.inverted()
        ok, loc, nrm, _i = ev.ray_cast(mi @ origin, (mi.to_3x3() @ direction).normalized())
        if ok:
            mw = self.target.matrix_world
            self.hit = (mw @ loc, (mw.to_3x3().inverted().transposed() @ nrm).normalized())

    def invoke(self, context, event):
        if context.area is None or context.area.type != "VIEW_3D":
            self.report({"ERROR"}, "Run from a 3D Viewport (use Add Decal for scripts / background)")
            return {"CANCELLED"}
        self._from_scene(context)
        self.target = context.active_object
        self._new(context)
        self._raycast(context, event)
        self._update()
        context.window_manager.modal_handler_add(self)
        self._header(context)
        return {"RUNNING_MODAL"}

    def _header(self, context):
        context.area.header_text_set(f"Decal: size {self.size:.3f}  rot {math.degrees(self.rotation):.0f}°  |  "
                                     "LMB place, Shift+LMB place + next, Wheel scale, Ctrl+Wheel rotate, "
                                     "Left/Right other decal, F flip, Esc/RMB cancel")

    def _cycle(self, context, step):
        ids = [e["id"] for e in decal_lib.entries()]
        if self.source != "ATLAS" or not ids:
            return
        self.cell = ids[(ids.index(self.cell) + step) % len(ids)] if self.cell in ids else ids[0]
        context.scene.grit.decal_cell = self.cell
        decals.replace_source(self.emp, self.cell)
        self.aspect = self.emp.scale[0] / max(self.emp.scale[1], 1e-9)
        self._update()

    def modal(self, context, event):
        if event.type in {"MIDDLEMOUSE", "TRACKPADPAN", "TRACKPADZOOM", "NUMPAD_1", "NUMPAD_3", "NUMPAD_7",
                          "NUMPAD_5", "NUMPAD_PERIOD"}:
            return {"PASS_THROUGH"}
        if event.type == "MOUSEMOVE":
            self._raycast(context, event)
            self._update()
        elif event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            up = event.type == "WHEELUPMOUSE"
            if event.ctrl:
                self.rotation += math.radians(15.0 if up else -15.0)
            else:
                self.size *= 1.1 if up else 1 / 1.1
            self._update()
            self._header(context)
        elif event.type in {"LEFT_ARROW", "RIGHT_ARROW"} and event.value == "PRESS":
            self._cycle(context, 1 if event.type == "RIGHT_ARROW" else -1)
        elif event.type == "F" and event.value == "PRESS":
            self.emp.grit_decal.flip_u = not self.emp.grit_decal.flip_u
        elif event.type in {"LEFTMOUSE", "RET", "NUMPAD_ENTER"} and event.value == "PRESS":
            if self.hit is None:
                return {"RUNNING_MODAL"}
            context.scene.grit.decal_size = self.size
            if event.shift and event.type == "LEFTMOUSE":
                self._new(context)
                self._raycast(context, event)
                self._update()
                return {"RUNNING_MODAL"}
            context.area.header_text_set(None)
            return {"FINISHED"}
        elif event.type in {"RIGHTMOUSE", "ESC"} and event.value == "PRESS":
            decals.remove_decal(self.emp)
            context.area.header_text_set(None)
            return {"CANCELLED"}
        return {"RUNNING_MODAL"}

    def execute(self, context):   # redo / scripted call: same as Add Decal at the 3D cursor
        emp = decals.place_at(context.active_object, "CURSOR", **self._kwargs())
        return {"FINISHED"} if emp else {"CANCELLED"}


class GRIT_OT_order_modifiers(bpy.types.Operator):
    """Move Grit's edge modifiers behind every other modifier, 'Smooth by Angle' included. They read the final
    shape, and the ones that subdivide keep the shading only from there"""
    bl_idname = "grit.order_modifiers"
    bl_label = "Fix Modifier Order"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def execute(self, context):
        objs = [o for o in context.selected_objects if o.type == "MESH"] or [context.active_object]
        n = sum(1 for o in objs if materials.order_modifiers(o))
        self.report({"INFO"}, f"Grit: modifier order fixed on {n} object(s)" if n else "Grit: the order was fine")
        return {"FINISHED"}


class GRIT_OT_vary_per_object(bpy.types.Operator):
    """Make the selected objects look different although they share materials: every weathering layer and
    imperfection map is shifted by the object's own seed. Run it again after duplicating objects (copies inherit
    the seed), or with Enable off to remove it"""
    bl_idname = "grit.vary_per_object"
    bl_label = "Vary per Object"
    bl_options = {"REGISTER", "UNDO"}
    enable: BoolProperty(name="Enable", default=True)
    amount: FloatProperty(name="Amount", default=1.0, min=0.0, max=10.0)
    per_part: BoolProperty(
        name="Per Part", default=False,
        description="Also vary each part of a mesh, by face attributes that number the parts: QuadPlate's qp_region "
                    "and _PLATE_ID (Finalize), rqmesh's rqmesh_part and rqmesh_piece. Part 0 keeps the object's look")
    part_attribute: StringProperty(
        name="Part Attribute", default="",
        description="Face attribute with the part numbers. Empty: those of qp_region, _PLATE_ID, rqmesh_part and "
                    "rqmesh_piece that a selected mesh has (up to three, combined)")

    @classmethod
    def description(cls, context, props):
        if props.per_part:
            return ("Vary every part of the selected meshes as well as every object: each part number in a face "
                    "attribute (qp_region, _PLATE_ID, rqmesh_part, rqmesh_piece) shifts the weathering and "
                    "imperfection maps. For one welded mesh made of panels or parts")
        return " ".join(cls.__doc__.split())

    @classmethod
    def poll(cls, context):
        return _mesh_obj(context) is not None

    def execute(self, context):
        objs = [o for o in context.selected_objects if o.type == "MESH"] or [context.active_object]
        if context.active_object not in objs:
            objs.append(context.active_object)
        part = []
        if self.enable and self.per_part:
            part = materials.part_attributes(objs, self.part_attribute.strip())
            if not part:
                want = self.part_attribute.strip() or ", ".join(materials.PART_ATTRS)
                self.report({"WARNING"}, f"Grit: no selected mesh has a face attribute {want}; varying per object only")
        n = 0
        for o in objs:
            n = max(n, materials.vary_per_object(o, self.enable, self.amount, part))
        if self.enable:
            materials.reseed(objs)
        if not self.enable:
            self.report({"INFO"}, "Grit: variation removed")
        elif part:
            self.report({"INFO"}, f"Grit: {n} layer(s) vary on {len(objs)} object(s) and per part by "
                                  + ", ".join(f"'{nm}'" for nm in part))
        elif not self.per_part:
            self.report({"INFO"}, f"Grit: {n} layer(s) vary on {len(objs)} object(s)")
        return {"FINISHED"}


def _decal_from(op, context):
    """The decal an operator acts on: the one named in op.decal (panel list buttons), else the active Empty."""
    o = bpy.data.objects.get(getattr(op, "decal", "") or "") or context.active_object
    return o if decals.is_decal(o) else None


class GRIT_OT_remove_decal(bpy.types.Operator):
    """Remove the active decal Empty (or, with a mesh active, all of its Grit decals) and restore the materials"""
    bl_idname = "grit.remove_decal"
    bl_label = "Remove Decal"
    bl_options = {"REGISTER", "UNDO"}
    decal: StringProperty(name="Decal", default="", options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        o = context.active_object
        return o is not None and (decals.is_decal(o) or o.type == "MESH")

    def execute(self, context):
        o = context.active_object
        one = _decal_from(self, context)
        targets = [one] if one is not None else decals.decals_of(o)
        n = len(targets)
        for e in targets:
            decals.remove_decal(e)
        self.report({"INFO"}, f"Grit: removed {n} decal(s)")
        return {"FINISHED"}


class GRIT_OT_edit_decal(bpy.types.Operator):
    """Change the active decal's blend settings in every material it is projected on (the panel sliders do the
    same, live)"""
    bl_idname = "grit.edit_decal"
    bl_label = "Decal Settings"
    bl_options = {"REGISTER", "UNDO"}
    opacity: FloatProperty(name="Opacity", default=1.0, min=0.0, max=1.0)
    wear_through: FloatProperty(name="Wear Through", default=0.0, min=0.0, max=1.0)
    normal_strength: FloatProperty(name="Normal Strength", default=1.0, min=0.0, max=4.0)
    height_strength: FloatProperty(name="Height Strength", default=1.0, min=0.0, max=10.0)

    @classmethod
    def poll(cls, context):
        return decals.is_decal(context.active_object)

    def invoke(self, context, event):
        vals = decals.get_decal_params(context.active_object)
        for k in ("opacity", "wear_through", "normal_strength", "height_strength"):
            if k in vals:
                setattr(self, k, vals[k])
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        decals.set_decal_param(context.active_object, opacity=self.opacity, wear_through=self.wear_through,
                               normal_strength=self.normal_strength, height_strength=self.height_strength)
        return {"FINISHED"}


class GRIT_OT_import_decals(bpy.types.Operator):
    """Add your own images to this file's decal library. Files that share a name are one decal (sign.png,
    sign_normal.png, sign_height.png, sign_roughness.png, sign_alpha.png); an image without alpha can be used as a
    mask; a sheet can be cut into a grid of decals"""
    bl_idname = "grit.import_decals"
    bl_label = "Import Decals"
    bl_options = {"REGISTER", "UNDO"}
    files: bpy.props.CollectionProperty(type=bpy.types.OperatorFileListElement, options={"HIDDEN", "SKIP_SAVE"})
    directory: StringProperty(subtype="DIR_PATH", options={"HIDDEN", "SKIP_SAVE"})
    filepath: StringProperty(subtype="FILE_PATH", options={"HIDDEN", "SKIP_SAVE"})
    filter_image: BoolProperty(default=True, options={"HIDDEN"})
    filter_folder: BoolProperty(default=True, options={"HIDDEN"})
    alpha_mode: EnumProperty(name="Alpha From", default="AUTO", items=decal_lib.ALPHA_MODES)
    columns: IntProperty(name="Grid Columns", default=1, min=1, max=32,
                         description="More than 1: the image is a sheet with this many decals per row")
    rows: IntProperty(name="Grid Rows", default=1, min=1, max=32)
    crop: BoolProperty(name="Crop to Content", default=True,
                       description="Leave out the empty border around each decal")
    pack: BoolProperty(name="Pack into .blend", default=True,
                       description="Store the images in the file, so the decals travel with it")

    def invoke(self, context, event):
        self.alpha_mode = context.scene.grit.decal_import_alpha
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        paths = [os.path.join(self.directory, f.name) for f in self.files if f.name]
        if not paths and self.filepath:
            paths = [self.filepath]
        ids = decal_lib.import_images(paths, self.alpha_mode, self.columns, self.rows, self.crop, self.pack)
        if not ids:
            self.report({"ERROR"}, "Grit: no image files picked")
            return {"CANCELLED"}
        try:
            context.scene.grit.decal_cell = ids[0]
        except TypeError:
            pass
        self.report({"INFO"}, f"Grit: {len(ids)} decal(s) added to the library")
        return {"FINISHED"}


class GRIT_OT_remove_library_decal(bpy.types.Operator):
    """Take the chosen decal out of this file's library (decals already placed keep their image). Bundled decals
    and decals from the decal folder cannot be removed here"""
    bl_idname = "grit.remove_library_decal"
    bl_label = "Remove from Library"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return str(context.scene.grit.decal_cell).startswith("img:")

    def execute(self, context):
        key = context.scene.grit.decal_cell
        if not decal_lib.remove(key):
            self.report({"WARNING"}, "Grit: only decals imported into this file can be removed")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Grit: '{key}' removed from the library")
        return {"FINISHED"}


class GRIT_OT_decal_replace(bpy.types.Operator):
    """Swap the decal's image for the one chosen in the library. Position, size, settings and stacking stay"""
    bl_idname = "grit.decal_replace"
    bl_label = "Replace Image"
    bl_options = {"REGISTER", "UNDO"}
    decal: StringProperty(name="Decal", default="", options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return context.active_object is not None

    def execute(self, context):
        emp = _decal_from(self, context)
        if emp is None or not decals.replace_source(emp, context.scene.grit.decal_cell):
            self.report({"ERROR"}, "Grit: select a decal Empty")
            return {"CANCELLED"}
        return {"FINISHED"}


class GRIT_OT_decal_duplicate(bpy.types.Operator):
    """Make a copy of the decal next to it, with the same image and settings"""
    bl_idname = "grit.decal_duplicate"
    bl_label = "Duplicate Decal"
    bl_options = {"REGISTER", "UNDO"}
    decal: StringProperty(name="Decal", default="", options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return context.active_object is not None

    def execute(self, context):
        emp = _decal_from(self, context)
        if emp is None:
            self.report({"ERROR"}, "Grit: select a decal Empty")
            return {"CANCELLED"}
        new = decals.duplicate_decal(emp)
        for o in context.selected_objects:
            o.select_set(False)
        new.select_set(True)
        context.view_layer.objects.active = new
        return {"FINISHED"}


class GRIT_OT_decal_transform(bpy.types.Operator):
    """Turn the decal by 90 degrees, or put it back onto the surface after moving it or editing the mesh"""
    bl_idname = "grit.decal_transform"
    bl_label = "Decal Transform"
    bl_options = {"REGISTER", "UNDO"}
    decal: StringProperty(name="Decal", default="", options={"SKIP_SAVE"})
    action: EnumProperty(name="Action", default="SNAP", items=[
        ("ROT_CW", "Rotate 90° Right", ""), ("ROT_CCW", "Rotate 90° Left", ""),
        ("SNAP", "Snap to Surface", "Move onto the closest surface point and align with it"),
        ("SNAP_ALL", "Snap All to Surface", "Snap every decal of the active object")])

    @classmethod
    def poll(cls, context):
        return context.active_object is not None

    def execute(self, context):
        if self.action == "SNAP_ALL":
            o = context.active_object
            target = decals.decal_target(o) if decals.is_decal(o) else o
            n = sum(1 for e in decals.decals_of(target) if decals.snap_to_surface(e))
            self.report({"INFO"}, f"Grit: {n} decal(s) snapped")
            return {"FINISHED"}
        emp = _decal_from(self, context)
        if emp is None:
            self.report({"ERROR"}, "Grit: select a decal Empty")
            return {"CANCELLED"}
        if self.action == "SNAP":
            decals.snap_to_surface(emp)
        else:
            decals.rotate_decal(emp, math.radians(-90.0 if self.action == "ROT_CW" else 90.0))
        return {"FINISHED"}


class GRIT_OT_decal_order(bpy.types.Operator):
    """Change which decal is on top where decals overlap"""
    bl_idname = "grit.decal_order"
    bl_label = "Decal Order"
    bl_options = {"REGISTER", "UNDO"}
    decal: StringProperty(name="Decal", default="", options={"SKIP_SAVE"})
    direction: EnumProperty(name="Move", default="FRONT", items=[
        ("UP", "Up", "One step towards the top"), ("DOWN", "Down", "One step towards the bottom"),
        ("FRONT", "To Top", "Above every other decal"), ("BACK", "To Bottom", "Below every other decal")])

    @classmethod
    def poll(cls, context):
        return context.active_object is not None

    def execute(self, context):
        emp = _decal_from(self, context)
        if emp is None:
            self.report({"ERROR"}, "Grit: select a decal Empty")
            return {"CANCELLED"}
        decals.move_in_stack(emp, self.direction)
        return {"FINISHED"}


class GRIT_OT_decal_select(bpy.types.Operator):
    """Select this decal's Empty (to move, rotate or scale it, or change its settings)"""
    bl_idname = "grit.decal_select"
    bl_label = "Select Decal"
    bl_options = {"REGISTER", "UNDO"}
    decal: StringProperty(name="Decal", default="", options={"SKIP_SAVE"})
    parent: BoolProperty(name="Select Object", default=False, options={"SKIP_SAVE"},
                         description="Select the object the decal is on instead")

    def execute(self, context):
        o = bpy.data.objects.get(self.decal)
        if o is not None and self.parent:
            o = decals.decal_target(o)
        if o is None:
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for x in context.selected_objects:
            x.select_set(False)
        o.hide_set(False)
        o.select_set(True)
        context.view_layer.objects.active = o
        return {"FINISHED"}


classes = (GRIT_OT_apply_hard_surface, GRIT_OT_add_imperfection, GRIT_OT_add_edge_wear, GRIT_OT_add_panels,
           GRIT_OT_add_engraving, GRIT_OT_add_edge_attribute, GRIT_OT_add_greebles, GRIT_OT_bake_pbr, GRIT_OT_bake_cancel,
           GRIT_OT_make_seamless, GRIT_OT_rebuild_groups, GRIT_OT_add_weathering, GRIT_OT_add_edge_distance,
           GRIT_OT_add_streaks, GRIT_OT_add_shading_bevel, GRIT_OT_add_erode, GRIT_OT_add_panel_cells, GRIT_OT_add_trim_material, GRIT_OT_export_trim, GRIT_OT_trim_fit,
           GRIT_OT_add_pipe_run, GRIT_OT_game_uv, GRIT_OT_check_uvs,
           GRIT_OT_apply_base_material, GRIT_OT_guess_wear_roles, GRIT_OT_add_decal, GRIT_OT_place_decal,
           GRIT_OT_remove_decal, GRIT_OT_edit_decal, GRIT_OT_import_decals, GRIT_OT_remove_library_decal,
           GRIT_OT_decal_replace, GRIT_OT_decal_duplicate, GRIT_OT_decal_transform, GRIT_OT_decal_order,
           GRIT_OT_decal_select, GRIT_OT_vary_per_object, GRIT_OT_order_modifiers)
