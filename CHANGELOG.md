# Changelog

## 0.5.0

### Added
- Bake: **Engine Set**. Writes the maps a second time into a sub-folder with one engine's file names and channel
  packing: Unreal (`T_Name_BC`, `_N` DirectX, `_ORM`), Unity URP / Built-in (`_BaseMap`, `_Normal`,
  `_MetallicSmoothness` with smoothness in alpha, `_Occlusion`), Unity HDRP (`_MaskMap`), Godot / glTF.
- Bake: **Create Game-Ready Copy**. Keeps the baked mesh as `<name>_game` in the collection "Grit Game Assets":
  modifiers applied, only the baked UV layout left and named `UVMap`, one slot with the baked image material.
  Before, a bake into `UVGame` left that layout as the second UV channel, and engines read the first.
- Texel density: Check UVs and the bake report give px/m at the bake size (object scale and Unit Scale counted)
  and the texture size that reaches **Target px/m**. Also written to `<name>_bake.json`.
- Make Seamless detects tangent-space normal maps and renormalises them; a plain crossfade shortened the normals
  and flattened the relief inside the blend band.

### Fixed
- Bake: the UV Map setting is per scene, and Game UV sets it to `UVGame`. Baking another object without that
  layer failed with "UV map not found"; it now falls back to that object's active render UV with a warning.

## 0.4.0

Renamed from Surface Forge to **Grit**. Extension id `grit`, operators `bpy.ops.grit.*`, scene settings
`scene.grit`, node groups and modifiers `Grit ...`, mesh attributes and custom properties `grit_*`.

Scenes saved with Surface Forge 0.3 keep their `SF ...` node groups and `sf_*` attributes. They still render,
but Grit's tools (decal edit/remove, bake helpers, modifier ordering) do not recognise them. Re-apply the
material with Grit, or finish those scenes on 0.3.

### Fixed
- Decals: renaming a decal Empty or its target object no longer breaks edit and remove. The link is the
  Texture Coordinate node's object pointer and the Empty's parent, not the names.
- Decals: the projection box now stops before an inner wall that faces the same way (automatic depth). A new
  Depth setting overrides it; 0 = automatic.
- Greebles: on Blender 4.2 and 4.5 the Extrude Min/Max and Scale Min/Max inputs were wired to a switched-off
  socket of the Random Value node and had no effect; Panel Cells had the same fault on one random input.
- Greebles: Density Mask now also thins the scattered parts (it was linked to a Poisson-only socket).
- Bake: the scene's bake settings (margin, margin type, target, clear, normal space) are restored afterwards.
- Bake: warnings (collapsed UVs, bake redirected to `UVGame`, result kept as `<name>_bake_mesh`) now show in
  Blender's status bar and Info editor, not only in the console.
- Wear roles: the name guess matches whole words. "Light Grey Paint" is paint, "Value" is no longer aluminium;
  "light" only means a lamp as the last word ("Tail Light").

### Added
- Preference "Pack Bundled Textures" (on by default): bundled maps a material uses are packed into the .blend,
  so the file renders on machines without the add-on.
- `tests/smoke_test.py`, a headless run of every feature, and a GitHub Actions workflow for Blender 4.2, 4.5, 5.2.

### Known limits
- Brushed-metal streaks only show in Cycles (EEVEE has no anisotropy).
- On a strongly curved surface with an inner wall close behind it, the automatic depth can clip the decal's
  edges; raise Depth by hand there.
- Bundled textures are CC BY-SA 4.0. extensions.blender.org requires CC0 for bundled assets.

## 0.3.0
Base materials, per-material wear roles, projected decals, emission bake. (Released as Surface Forge.)
