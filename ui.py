# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
from . import materials, library


class _GritPanel:
    bl_region_type = "UI"
    bl_category = "Grit"

    @classmethod
    def poll(cls, context):
        sp = context.space_data
        if sp.type == "NODE_EDITOR":
            return getattr(sp, "tree_type", "") == "ShaderNodeTree"
        return True


def _version():
    from . import VERSION
    return ".".join(map(str, VERSION))


def draw_main(layout, context):
    s = context.scene.grit
    col = layout.column(align=True)
    col.label(text=f"Hard-Surface Material  (v{_version()})", icon="MATERIAL")
    col.prop(s, "preset", text="")
    row = col.row(align=True)
    op = row.operator("grit.apply_hard_surface", icon="SHADING_RENDERED")
    op.preset = s.preset
    row = col.row(align=True)
    row.prop(s, "all_materials", toggle=True, icon="MATERIAL_DATA")
    sub = row.row(align=True)
    sub.active = s.all_materials
    sub.prop(s, "material_border", toggle=True, text="Borders")
    layout.separator()
    layout.label(text="Imperfection Map")
    layout.template_icon_view(s, "imperfection_map", show_labels=True, scale=5.0, scale_popup=6.0)


def draw_layers(layout, context):
    s = context.scene.grit
    o = context.active_object
    mat = o.active_material if o is not None and o.type == "MESH" else None
    if mat is not None:
        row = layout.row(align=True)
        row.prop(mat, "grit_wear_role", text="Wear Role")
        if mat.grit_wear_role == "AUTO":
            row.label(text=materials.guess_wear_role(mat).title())
        row.operator("grit.guess_wear_roles", text="", icon="FILE_REFRESH")
    layout.prop(s, "all_materials", text="Layers on All Materials")
    col = layout.column(align=True)
    col.operator("grit.add_imperfection", icon="TEXTURE")
    col.operator("grit.add_edge_wear", icon="MOD_BEVEL")
    col.operator("grit.add_panels", icon="MESH_GRID")
    col.operator("grit.add_engraving", icon="FONTPREVIEW")
    s = context.scene.grit
    row = layout.row(align=True)
    row.operator("grit.vary_per_object", icon="MOD_ARRAY").enable = True
    op = row.operator("grit.vary_per_object", text="Per Part", icon="FACESEL")
    op.enable, op.per_part = True, True
    row.operator("grit.vary_per_object", text="", icon="X").enable = False
    box = layout.box()
    box.label(text="Weathering / Rust / Erosion", icon="BRUSH_DATA")
    box.prop(s, "weather_kind", text="")
    box.operator("grit.add_weathering", icon="ADD")


def draw_base(layout, context):
    s = context.scene.grit
    col = layout.column(align=True)
    col.prop(s, "base_material", text="")
    col.prop(s, "base_wear_preset", text="Wear")
    op = col.operator("grit.apply_base_material", icon="NODE_MATERIAL")
    op.base = s.base_material
    op.wear_preset = s.base_wear_preset


def draw_decals(layout, context):
    from . import decals
    s = context.scene.grit
    o = context.active_object
    col = layout.column(align=True)
    col.template_icon_view(s, "decal_cell", show_labels=True, scale=5.0, scale_popup=5.0)
    col.prop(s, "decal_cell", text="")
    row = col.row(align=True)
    row.operator("grit.import_decals", icon="FILE_FOLDER")
    row.operator("grit.remove_library_decal", text="", icon="X")
    col.separator()
    row = col.row(align=True)
    row.prop(s, "decal_size")
    row.prop(s, "decal_wear_through", text="Wear Thru", slider=True)
    row = col.row(align=True)
    row.prop(s, "decal_weather_through", text="Weather Thru", slider=True)
    row.prop(s, "decal_self_wear", slider=True)
    col.prop(s, "decal_depth", text="Depth (0 = Auto)")
    col.separator()
    col.operator("grit.place_decal", icon="RESTRICT_SELECT_OFF")
    row = col.row(align=True)
    row.prop(s, "decal_where", text="")
    row.operator("grit.add_decal", text="Add", icon="ADD")
    if decals.is_decal(o):
        tgt = decals.decal_target(o)
        st = o.grit_decal
        box = layout.box()
        row = box.row(align=True)
        row.label(text=o.name, icon="IMAGE_RGB_ALPHA")
        row.prop(st, "enabled", text="", icon="HIDE_OFF" if st.enabled else "HIDE_ON", emboss=False)
        if tgt is not None:
            op = box.operator("grit.decal_select", text=f"On: {tgt.name}", icon="MESH_DATA")
            op.decal, op.parent = o.name, True
        c = box.column(align=True)
        c.prop(st, "opacity", slider=True)
        c.prop(st, "color_mix", slider=True)
        c = box.column(align=True)
        c.label(text="Wear and Tear", icon="BRUSH_DATA")
        c.prop(st, "wear_through", slider=True)
        c.prop(st, "weather_through", slider=True)
        c.prop(st, "self_wear", slider=True)
        c.prop(st, "scratches", slider=True)
        c.prop(st, "fade", slider=True)
        c.prop(st, "wear_scale")
        c = box.column(align=True)
        c.prop(st, "normal_strength")
        c.prop(st, "height_strength")
        c.prop(st, "roughness", slider=True)
        c.prop(st, "metallic", slider=True)
        row = box.row(align=True)
        row.prop(st, "tint", text="")
        row.prop(st, "tint_amount", slider=True)
        row = box.row(align=True)
        row.prop(st, "flip_u", toggle=True)
        row.prop(st, "flip_v", toggle=True)
        row.operator("grit.decal_transform", text="", icon="LOOP_BACK").action = "ROT_CCW"
        row.operator("grit.decal_transform", text="", icon="LOOP_FORWARDS").action = "ROT_CW"
        row = box.row(align=True)
        row.operator("grit.decal_transform", text="Snap to Surface", icon="SNAP_FACE").action = "SNAP"
        row.operator("grit.decal_duplicate", text="Duplicate", icon="DUPLICATE")
        row = box.row(align=True)
        row.operator("grit.decal_replace", text="Use Library Image", icon="FILE_REFRESH")
        row = box.row(align=True)
        row.operator("grit.decal_order", text="To Top", icon="TRIA_UP_BAR").direction = "FRONT"
        row.operator("grit.decal_order", text="", icon="TRIA_UP").direction = "UP"
        row.operator("grit.decal_order", text="", icon="TRIA_DOWN").direction = "DOWN"
        row.operator("grit.decal_order", text="To Bottom", icon="TRIA_DOWN_BAR").direction = "BACK"
        box.operator("grit.remove_decal", icon="TRASH")
        o = tgt
    if o is not None and o.type == "MESH":
        stack = decals.stack_order(o)
        if stack:
            box = layout.box()
            box.label(text=f"{len(stack)} decal(s) on {o.name}, top first", icon="RENDERLAYERS")
            for e in reversed(stack):
                row = box.row(align=True)
                st = e.grit_decal
                row.prop(st, "enabled", text="", icon="HIDE_OFF" if st.enabled else "HIDE_ON", emboss=False)
                row.operator("grit.decal_select", text=e.name.replace("Grit Decal ", ""),
                             emboss=e == context.active_object).decal = e.name
                op = row.operator("grit.decal_order", text="", icon="TRIA_UP")
                op.decal, op.direction = e.name, "UP"
                op = row.operator("grit.decal_order", text="", icon="TRIA_DOWN")
                op.decal, op.direction = e.name, "DOWN"
                row.operator("grit.remove_decal", text="", icon="X").decal = e.name
            row = box.row(align=True)
            row.operator("grit.decal_transform", text="Snap All", icon="SNAP_FACE").action = "SNAP_ALL"
            if context.active_object == o:
                row.operator("grit.remove_decal", text="Remove All", icon="TRASH")


def draw_about(layout, context):
    from . import AUTHOR, HOME
    col = layout.column(align=True)
    col.label(text=f"Grit {_version()}", icon="INFO")
    col.label(text=f"Author: {AUTHOR}")
    col.label(text="License: GPL-3.0-or-later")
    col.operator("wm.url_open", text="Website and bug reports", icon="URL").url = HOME


def draw_order_warning(layout, context):
    """Shown when a Grit edge modifier sits before another modifier (usually 'Smooth by Angle')."""
    from . import materials
    o = context.active_object
    if o is not None and o.type == "MESH" and not materials.modifier_order_ok(o):
        box = layout.box()
        box.alert = True
        box.label(text="Grit's edge modifiers are not last", icon="ERROR")
        box.operator("grit.order_modifiers", icon="SORTSIZE")


def draw_geometry(layout, context):
    draw_order_warning(layout, context)
    s = context.scene.grit
    col = layout.column(align=True)
    col.operator("grit.add_edge_distance", icon="MOD_EDGESPLIT")
    col.operator("grit.add_streaks", icon="FORCE_FORCE")
    col.operator("grit.add_shading_bevel", icon="MOD_BEVEL")
    col.operator("grit.add_erode", icon="MOD_DECIM")
    col.operator("grit.add_panel_cells", icon="MESH_GRID")
    col.separator()
    col.prop(s, "greeble_collection", text="Kitbash")
    col.operator("grit.add_greebles", icon="GEOMETRY_NODES")
    col.operator("grit.add_edge_attribute", icon="DOT")
    draw_shading_bevel(layout, context)


def draw_shading_bevel(layout, context):
    """Live sliders of the active object's Shading Bevel modifier."""
    from . import materials, geo_groups
    o = context.active_object
    md = materials.shading_bevel_modifier(o) if o is not None and o.type == "MESH" else None
    if md is None:
        return
    box = layout.box()
    row = box.row(align=True)
    row.label(text="Shading Bevel", icon="MOD_BEVEL")
    row.prop(md, "show_viewport", text="")
    row.prop(md, "show_render", text="")
    col = box.column(align=True)
    for name in ("Width", "Strength", "Corner", "Min Angle", "Flatten", "Max Width", "Concave"):
        found = geo_groups.modifier_input(md, name)
        if found is not None:
            try:
                col.prop(found[0], found[1], text=name, slider=name not in ("Width", "Concave"))
            except (TypeError, AttributeError, KeyError):
                pass
    box.label(text="Bake onto Clean Mesh puts it into the normal map", icon="INFO")


def draw_trims(layout, context):
    s = context.scene.grit
    col = layout.column(align=True)
    col.prop(s, "trim_kind", text="")
    row = col.row(align=True)
    row.prop(s, "trim_wear", slider=True)
    row.prop(s, "trim_dirt", slider=True)
    row.prop(s, "trim_rust", slider=True)
    col.operator("grit.add_trim_material", icon="MATERIAL")
    col.operator("grit.add_pipe_run", icon="CURVE_PATH")
    col.separator()
    col.prop(s, "trim_output", text="")
    col.prop(s, "trim_resolution", text="")
    col.operator("grit.export_trim", icon="EXPORT")
    col.label(text="Pipe Run: select surface, then guide curve (active)", icon="INFO")
    box = layout.box()
    box.label(text="Map Faces onto a Trim Sheet", icon="UV")
    col = box.column(align=True)
    col.prop(s, "trim_fit_row", text="")
    if s.trim_fit_row == "CUSTOM":
        row = col.row(align=True)
        row.prop(s, "trim_fit_v_min")
        row.prop(s, "trim_fit_v_max")
    col.prop(s, "trim_fit_aspect")
    row = col.row(align=True)
    row.operator("grit.trim_fit", icon="UV_FACESEL")
    row.operator("grit.trim_fit", text="Unwrap + Fit").unwrap = True


def draw_bake(layout, context):
    s = context.scene.grit
    wm = context.window_manager
    if wm.grit_bake_status:                     # a bake runs in the background
        box = layout.box()
        row = box.row(align=True)
        row.progress(factor=wm.grit_bake_progress, text=wm.grit_bake_status)
        row.operator("grit.bake_cancel", text="", icon="CANCEL")
        box.label(text="Esc cancels. Do not edit the baked objects", icon="INFO")
    col = layout.column()
    col.prop(s, "bake_output", text="")
    row = col.row(align=True)
    row.prop(s, "bake_resolution", text="")
    row.prop(s, "bake_samples")
    col.prop(s, "texel_target")
    col.prop(s, "bake_margin")
    col.prop(s, "bake_trim_safe_margin")
    col.prop(s, "bake_fill_gaps")
    col.prop(s, "bake_uv_mode")
    col.prop(s, "uv_seam_mode")
    row = col.row(align=True)
    row.operator("grit.check_uvs", icon="UV")
    row.operator("grit.game_uv", icon="UV_DATA")
    o = context.active_object
    if o is not None and o.type == "MESH":
        try:
            ev = o.evaluated_get(context.evaluated_depsgraph_get()).data
            col.prop_search(s, "bake_uv_map", ev, "uv_layers", text="UV")
        except Exception:
            col.prop(s, "bake_uv_map", text="UV")
    else:
        col.prop(s, "bake_uv_map", text="UV")
    grid = col.grid_flow(columns=2, align=True)
    for m in ("base_color", "roughness", "metallic", "normal", "ao", "height", "emission", "opacity", "id",
              "masks"):
        grid.prop(s, "bake_" + m, toggle=True)
    col.prop(s, "bake_pack_orm")
    col.prop(s, "bake_directx_normal")
    col.prop(s, "bake_normal_16bit")
    col.prop(s, "bake_file_format")
    col.prop(s, "bake_clean_mesh")
    col.prop(s, "bake_device")
    col.prop(s, "bake_background")
    col.prop(s, "bake_engine")
    col.prop(s, "bake_scope")
    shared = s.bake_scope == "SELECTED"
    if shared:
        col.prop(s, "bake_set_name")
    if s.bake_scope == "HIGH_LOW":
        col.prop(s, "bake_ray_distance")
        col.label(text="Active = low-poly, other selected = source", icon="INFO")
    sub = col.column()
    sub.active = not (s.bake_game_asset or shared)
    sub.prop(s, "bake_make_material")
    sub = col.column()
    sub.active = not shared                      # a shared set always makes the copies
    sub.prop(s, "bake_game_asset")
    sub = col.column()
    sub.active = s.bake_game_asset or shared
    sub.prop(s, "bake_vertex_masks")
    row = col.row()
    row.enabled = not wm.grit_bake_status
    row.operator("grit.bake_pbr", icon="RENDER_STILL",
                 text="Bake Shared Texture Set" if shared else
                 "Bake Selected onto Active" if s.bake_scope == "HIGH_LOW" else "Bake PBR Maps")


def draw_image(layout, context):
    s = context.scene.grit
    col = layout.column(align=True)
    col.template_ID(s, "seamless_image", open="image.open")
    col.operator("grit.make_seamless", icon="IMAGE_DATA")
    layout.operator("grit.rebuild_groups", icon="NODETREE")


SECTIONS = (("Grit", draw_main, None), ("Base Materials", draw_base, "DEFAULT_CLOSED"),
            ("Layers", draw_layers, "DEFAULT_CLOSED"), ("Decals", draw_decals, "DEFAULT_CLOSED"),
            ("Geometry", draw_geometry, "DEFAULT_CLOSED"), ("Trims & Pipes", draw_trims, "DEFAULT_CLOSED"),
            ("Bake & Export", draw_bake, "DEFAULT_CLOSED"),
            ("Image Tools", draw_image, "DEFAULT_CLOSED"), ("About", draw_about, "DEFAULT_CLOSED"))


def _make_panels():
    classes = []
    for space, tag in (("VIEW_3D", "VIEW3D"), ("NODE_EDITOR", "NODE")):
        parent_id = None
        for i, (label, fn, opt) in enumerate(SECTIONS):
            idname = f"GRIT_PT_{tag}_{i}"
            attrs = {"bl_idname": idname, "bl_label": label, "bl_space_type": space,
                     "draw": (lambda f: (lambda self, context: f(self.layout, context)))(fn)}
            if opt:
                attrs["bl_options"] = {opt}
            if parent_id:
                attrs["bl_parent_id"] = parent_id
            cls = type(idname, (_GritPanel, bpy.types.Panel), attrs)
            classes.append(cls)
            if i == 0:
                parent_id = idname
    return classes


classes = _make_panels()
