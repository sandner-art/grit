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
    s = context.scene.grit
    o = context.active_object
    col = layout.column(align=True)
    col.prop(s, "decal_cell", text="")
    row = col.row(align=True)
    row.prop(s, "decal_size")
    row.prop(s, "decal_wear_through", text="Wear Thru", slider=True)
    col.prop(s, "decal_depth", text="Depth (0 = Auto)")
    col.separator()
    col.operator("grit.place_decal", icon="RESTRICT_SELECT_OFF")
    row = col.row(align=True)
    row.prop(s, "decal_where", text="")
    row.operator("grit.add_decal", text="Add", icon="ADD")
    from . import decals
    if decals.is_decal(o):
        tgt = decals.decal_target(o)
        box = layout.box()
        box.label(text=f"Decal on {tgt.name if tgt else '(missing object)'}", icon="IMAGE_RGB_ALPHA")
        row = box.row(align=True)
        row.operator("grit.edit_decal", icon="PREFERENCES")
        row.operator("grit.remove_decal", text="", icon="TRASH")
    elif o is not None and o.type == "MESH":
        n = len(decals.decals_of(o))
        if n:
            layout.operator("grit.remove_decal", text=f"Remove {n} Decal(s)", icon="TRASH")


def draw_geometry(layout, context):
    s = context.scene.grit
    col = layout.column(align=True)
    col.operator("grit.add_edge_distance", icon="MOD_EDGESPLIT")
    col.operator("grit.add_streaks", icon="FORCE_FORCE")
    col.operator("grit.add_erode", icon="MOD_DECIM")
    col.operator("grit.add_panel_cells", icon="MESH_GRID")
    col.separator()
    col.prop(s, "greeble_collection", text="Kitbash")
    col.operator("grit.add_greebles", icon="GEOMETRY_NODES")
    col.operator("grit.add_edge_attribute", icon="DOT")


def draw_trims(layout, context):
    s = context.scene.grit
    col = layout.column(align=True)
    col.prop(s, "trim_kind", text="")
    col.operator("grit.add_trim_material", icon="MATERIAL")
    col.operator("grit.add_pipe_run", icon="CURVE_PATH")
    col.separator()
    col.prop(s, "trim_output", text="")
    col.prop(s, "trim_resolution", text="")
    col.operator("grit.export_trim", icon="EXPORT")
    col.label(text="Pipe Run: select surface, then guide curve (active)", icon="INFO")


def draw_bake(layout, context):
    s = context.scene.grit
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
    for m in ("base_color", "roughness", "metallic", "normal", "ao", "height", "emission"):
        grid.prop(s, "bake_" + m, toggle=True)
    col.prop(s, "bake_pack_orm")
    col.prop(s, "bake_directx_normal")
    col.prop(s, "bake_engine")
    sub = col.column()
    sub.active = not s.bake_game_asset
    sub.prop(s, "bake_make_material")
    col.prop(s, "bake_game_asset")
    col.operator("grit.bake_pbr", icon="RENDER_STILL")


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
            ("Image Tools", draw_image, "DEFAULT_CLOSED"))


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
