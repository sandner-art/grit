# SPDX-License-Identifier: GPL-3.0-or-later
"""Grit - procedural hard-surface texturing for sci-fi and fantasy assets.

Node groups are generated from Python at use time, so they match the running Blender version.
"""

import bpy
from bpy.props import (BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty)

from . import library, materials, operators, ui, shader_groups, geo_groups, bake, seamless, weathering, trim, uvtools  # noqa: F401
from . import decals, decal_lib, base_materials  # noqa: F401

VERSION = (0, 9, 0)   # keep in sync with blender_manifest.toml
AUTHOR = "Dan Sandner"
HOME = "https://github.com/sandner-art/grit"
__author__ = AUTHOR


# Blender 4.5+ warns about "//" paths unless the property opts in (flag absent before 4.5).
_REL = {"options": {"PATH_SUPPORTS_BLEND_RELATIVE"}} if bpy.app.version >= (4, 5, 0) else {}


def _imperf_items(self, context):
    return library.enum_items("imperfection")


class GRIT_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__
    user_texture_dir: StringProperty(
        name="Extra Texture Folder", subtype="DIR_PATH", **_REL,
        description="Folder with more imperfection maps, e.g. the 'imperfections' folder of the sandner-art/textures repo")

    pack_bundled: BoolProperty(
        name="Pack Bundled Textures", default=True,
        description="Pack the bundled maps a material uses into the .blend, so the file renders on machines "
                    "without Grit (each map adds 0.1-2 MB to the file)")

    user_decal_dir: StringProperty(
        name="Decal Folder", subtype="DIR_PATH", **_REL,
        description="Folder with your own decals: images (sign.png, sign_normal.png, sign_height.png, "
                    "sign_roughness.png, sign_alpha.png) and atlas .json files. They show up in the decal list")

    def draw(self, context):
        self.layout.prop(self, "user_texture_dir")
        self.layout.prop(self, "user_decal_dir")
        self.layout.prop(self, "pack_bundled")
        self.layout.label(text="Bundled maps: " + library.BUNDLED_DIR)
        ui.draw_about(self.layout.box(), context)


class GRIT_SceneSettings(bpy.types.PropertyGroup):
    preset: EnumProperty(name="Preset", items=materials.preset_items)
    imperfection_map: EnumProperty(name="Imperfection Map", items=_imperf_items)
    greeble_collection: PointerProperty(name="Kitbash Collection", type=bpy.types.Collection,
                                        description="Optional collection of parts to scatter as greebles")
    seamless_image: PointerProperty(name="Image", type=bpy.types.Image)
    bake_output: StringProperty(name="Output", subtype="DIR_PATH", default="//textures_baked/", **_REL)
    bake_resolution: EnumProperty(name="Resolution", default="1024", items=[
        (str(r), f"{r} px", "") for r in (256, 512, 1024, 2048, 4096)])
    bake_samples: IntProperty(name="Samples", default=16, min=1, max=4096)
    bake_margin: IntProperty(name="Margin", default=8, min=0, max=64)
    bake_base_color: BoolProperty(name="Base Color", default=True)
    bake_roughness: BoolProperty(name="Roughness", default=True)
    bake_metallic: BoolProperty(name="Metallic", default=True)
    bake_normal: BoolProperty(name="Normal", default=True)
    bake_ao: BoolProperty(name="AO", default=True)
    bake_height: BoolProperty(name="Height", default=True)
    bake_pack_orm: BoolProperty(name="Pack ORM (AO/Rough/Metal)", default=True)
    bake_directx_normal: BoolProperty(name="Also DirectX Normal (Unreal)", default=False)
    bake_make_material: BoolProperty(name="Create Baked Material", default=False)
    bake_engine: EnumProperty(name="Engine Set", default="NONE", items=[
        ("NONE", "None", "Only the generic maps")] + [(k, v["label"], "Also write the maps with this engine's "
                                                         "file names and channel packing, into a sub-folder")
                                                        for k, v in bake.ENGINES.items()],
        description="Unreal: T_Name_BC / _N (DirectX) / _ORM. Unity: _BaseMap, _Normal, _MetallicSmoothness, "
                    "_Occlusion. Unity HDRP: _MaskMap. Godot / glTF: _albedo, _normal, _orm")
    bake_opacity: BoolProperty(name="Opacity", default=False, description="Also bake the material's Alpha")
    bake_id: BoolProperty(name="Material ID", default=False,
                          description="Also bake a map with one flat colour per material (the colours are listed "
                                      "in <name>_bake.json)")
    bake_masks: BoolProperty(name="Masks", default=False,
                             description="Also bake the layer masks: R = edge wear (chipped paint), G = grime, "
                                         "dirt and weathering, B = decals")
    bake_normal_16bit: BoolProperty(name="16-bit Normal", default=True,
                                    description="Off: 8-bit normal maps (a third of the file size; fine for most "
                                                "game assets, can band on large smooth curves)")
    bake_vertex_masks: BoolProperty(
        name="Masks to Vertex Colors", default=False,
        description="Game-ready copy: also bake the wear / grime / decal masks into the color attribute 'GritMask', "
                    "for engine shaders on assets too large for unique textures")
    bake_scope: EnumProperty(name="Bake", default="ACTIVE", items=[
        ("ACTIVE", "Active Object", "One texture set for the active object"),
        ("SELECTED", "Selected, Shared Set", "All selected objects into ONE texture set (a shared atlas): each "
                                             "gets a game-ready copy, all copies share one baked material"),
        ("HIGH_LOW", "Selected onto Active", "High-poly to low-poly: bake the other selected objects, with their "
                                             "materials and their shape, onto the active object's UV map")])
    bake_ray_distance: FloatProperty(
        name="Ray Distance", default=0.0, min=0.0, soft_max=1.0, subtype="DISTANCE", unit="LENGTH",
        description="Selected onto Active: how far outside the active object the rays start. It must reach past "
                    "the high-poly surface. 0 = 2 % of the object's size")
    bake_file_format: EnumProperty(name="Format", default="PNG", items=[
        ("PNG", "PNG", "8-bit; height and (optionally) normal maps 16-bit"),
        ("TARGA", "TGA", "8-bit only: height and normal maps are written 8-bit too"),
        ("TIFF", "TIFF", "8-bit; height and (optionally) normal maps 16-bit")],
        description="File format of the baked maps")
    bake_device: EnumProperty(name="Device", default="AUTO", items=[
        ("AUTO", "Automatic", "The GPU when Cycles has one set up (Preferences > System), else the CPU"),
        ("GPU", "GPU", "Bake on the GPU set up for Cycles"),
        ("CPU", "CPU", "Bake on the CPU")],
        description="Where Cycles bakes. The GPU is usually several times faster; very large maps can exceed "
                    "its memory")
    bake_background: BoolProperty(
        name="Keep Blender Responsive", default=True,
        description="Bake each map as a background job: the interface stays usable, the progress is shown here "
                    "and Esc cancels. Do not edit the objects being baked meanwhile. Off: Blender waits until "
                    "all maps are done")
    bake_clean_mesh: BoolProperty(
        name="Bake onto Clean Mesh", default=True,
        description="Leave Grit's helper faces out of the baked mesh: the strips of Shading Bevel and the "
                    "subdivision of Gravity Streaks and Edge Attribute. The maps are baked from the full object "
                    "onto the mesh without them, so the bevel ends up in the normal map and the game-ready copy "
                    "keeps your topology. Off: the object is baked onto itself, helper faces included")
    bake_set_name: StringProperty(name="Set Name", default="Set", description="File prefix of a shared texture set")
    uv_seam_mode: EnumProperty(name="Game UV Cuts", default="ANGLE", items=[
        ("ANGLE", "By Angle", "Smart UV Project by angle; your seams and sharp marks are not read"),
        ("MARKED", "Seams + Sharp Edges", "Cut at marked seams, at edges marked sharp and at steep edges; the rest "
                                          "stays in one island. Hard edges then always sit on a UV border, which "
                                          "tangent-space normal maps need")])
    bake_game_asset: BoolProperty(
        name="Create Game-Ready Copy", default=False,
        description="Keep the baked mesh as '<name>_game': modifiers applied, only the baked UV map (as channel 0, "
                    "the one engines read) and the baked image material. The original object stays as it is")
    texel_target: FloatProperty(name="Target px/m", default=512.0, min=1.0, max=100000.0,
                                description="Texel density to aim for. Check UVs and the bake report tell which "
                                            "texture size reaches it")
    bake_uv_map: StringProperty(name="UV Map", default="",
                                description="UV layer of the evaluated mesh to bake into (empty = active render UV). "
                                            "Pipe Run: 'UVUnique' for unique maps; 'UVMap' is the tiling trim layout")
    bake_trim_safe_margin: BoolProperty(name="Trim-Safe Margin", default=True,
                                        description="Clamp the margin to the trim gutter / UV island gap so it cannot "
                                                    "bleed into a neighbouring trim row")
    bake_uv_mode: EnumProperty(name="Bake UV", default="AUTO", items=[
        ("AUTO", "Auto", "Use the chosen UV layer; if it has collapsed (zero-width walls after Inset/Extrude) or "
                         "overlapping UVs, bake into a new 'UVGame' layout instead (existing layers stay untouched)"),
        ("EXISTING", "Existing", "Always bake into the chosen UV layer (v0.2 behaviour); only warn about bad UVs"),
        ("GAME", "Game UV", "Always bake into a fresh 'UVGame' layout (Smart Project, relaxed curved charts, packed)")],
        description="What to do when the UV layer would smear the bake")
    bake_fill_gaps: BoolProperty(name="Fill Gaps", default=True,
                                 description="Fill all texels between UV islands with the nearest island texel, so "
                                             "seams stay clean at lower mip levels (no dark lines along edges)")
    uv_margin_px: IntProperty(name="Island Gap px", default=8, min=1, max=64,
                              description="Game UV: half the gap between islands, in px of the bake resolution")
    # v0.2
    weather_kind: EnumProperty(name="Layer", items=weathering.kind_items)
    trim_kind: EnumProperty(name="Trim", items=[(k, v, v) for k, v in trim.KINDS.items()])
    trim_resolution: EnumProperty(name="Trim Size", default="1024", items=[
        (str(r), f"{2 * r} x {r}", "") for r in (256, 512, 1024, 2048)])
    trim_output: StringProperty(name="Trim Output", subtype="DIR_PATH", default="//trims/", **_REL)
    trim_fit_row: EnumProperty(name="Strip", default="WRAP", items=[
        ("WRAP", "Lower Row", "The lower half of a Grit trim sheet (pipes, cables: the wrap row)"),
        ("CARD", "Upper Row", "The upper half of a Grit trim sheet (the flat card row)"),
        ("CUSTOM", "Custom", "Any strip of any trim sheet: set its lower and upper edge")])
    trim_fit_v_min: FloatProperty(name="V Min", default=0.0, min=0.0, max=1.0, description="Lower edge of the strip")
    trim_fit_v_max: FloatProperty(name="V Max", default=0.25, min=0.0, max=1.0, description="Upper edge of the strip")
    trim_fit_aspect: FloatProperty(name="Sheet Aspect", default=2.0, min=0.01, soft_max=8.0,
                                   description="Width / height of the trim sheet image. Grit's sheets are 2")
    # v0.3
    bake_emission: BoolProperty(name="Emission", default=False, description="Also bake an emission map (HDR peak "
                                "stored as the emission strength)")
    all_materials: BoolProperty(name="Apply to All Materials", default=False,
                                description="Presets and layers keep every material and add the wear to each one")
    material_border: BoolProperty(name="Wear Material Borders", default=True,
                                  description="Borders between materials count as worn edges (Edge Distance)")
    base_material: EnumProperty(name="Base Material", items=base_materials.base_items)
    base_wear_preset: EnumProperty(name="Wear", items=materials.wear_preset_items)
    decal_cell: EnumProperty(name="Decal", items=decals.cell_items)
    decal_size: FloatProperty(name="Size", default=0.4, min=0.0001, max=1000.0, subtype="DISTANCE")
    decal_wear_through: FloatProperty(name="Wear Through", default=0.0, min=0.0, max=1.0,
                                      description="0: decal pristine on top of the wear; 1: edge-wear chips cut it")
    decal_depth: FloatProperty(name="Depth", default=0.0, min=0.0, max=1000.0, subtype="DISTANCE",
                               description="How far the decal reaches above and below the surface. 0 = automatic: "
                                           "a quarter of the size, more on curved surfaces, shortened to stop "
                                           "before an inner wall")
    decal_weather_through: FloatProperty(name="Weather Through", default=0.0, min=0.0, max=1.0,
                                         description="New decals: the material's rust, dirt and other weathering "
                                                     "layers show through them")
    decal_self_wear: FloatProperty(name="Flaking", default=0.0, min=0.0, max=1.0,
                                   description="New decals: the decal itself flakes off in patches")
    trim_wear: FloatProperty(name="Wear", default=0.0, min=0.0, max=1.0, subtype="FACTOR",
                             description="Trim sheet: paint chips to bare metal on ridges and in patches, scuffs "
                                         "along the run; rubber and plastic are abraded")
    trim_dirt: FloatProperty(name="Dirt", default=0.0, min=0.0, max=1.0, subtype="FACTOR",
                             description="Trim sheet: grime in the gaps between pipes and at ring roots")
    trim_rust: FloatProperty(name="Rust", default=0.0, min=0.0, max=1.0, subtype="FACTOR",
                             description="Trim sheet: rust on bare and chipped metal")
    decal_import_alpha: EnumProperty(name="Alpha From", default="AUTO", items=decal_lib.ALPHA_MODES)
    decal_where: EnumProperty(name="Place At", default="CURSOR", items=[
        ("CURSOR", "3D Cursor", ""), ("SELECTION", "Selected Faces", ""), ("CENTER", "Top Center", "")])


classes = (GRIT_Preferences, GRIT_SceneSettings, decals.GRIT_DecalSettings) + operators.classes + tuple(ui.classes)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.grit = PointerProperty(type=GRIT_SceneSettings)
    bpy.types.Object.grit_decal = PointerProperty(type=decals.GRIT_DecalSettings)
    bpy.types.Material.grit_wear_role = EnumProperty(
        name="Wear Role", items=materials.WEAR_ROLES, default="AUTO",
        description="How Grit wears this material with 'Apply to All Materials'")
    # progress of a running bake: not saved with the file, not part of undo
    bpy.types.WindowManager.grit_bake_status = StringProperty(options={"SKIP_SAVE"})
    bpy.types.WindowManager.grit_bake_progress = FloatProperty(min=0.0, max=1.0, options={"SKIP_SAVE"})


def unregister():
    del bpy.types.Scene.grit
    del bpy.types.Object.grit_decal
    del bpy.types.Material.grit_wear_role
    del bpy.types.WindowManager.grit_bake_status
    del bpy.types.WindowManager.grit_bake_progress
    operators._watch_bake(False)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
    library.unregister()
    decal_lib.clear_previews()
