# Changelog

## 0.7.0

### Wear and tear on decals
- **Weather Through**: the material's weathering layers and grime (rust, soot, dust ...) show through a decal
  where they are. Until now only the edge-wear chips could cut a decal (Wear Through).
- **Flaking**, **Scratches** and **Fade**: the decal's own wear, independent of the material under it, with a
  **Wear Scale**. All of it also cuts the decal's normal and height, and all of it bakes.
- The Decals panel sets Weather Thru and Flaking for new decals; every decal has the five sliders.

### Wear and tear on trims
- Trim sheets take **Wear**, **Dirt** and **Rust**, generated into the sheet so they tile and export with it.
  Paint on steel chips to bare metal; rubber, braid and plastic are abraded and do not rust. A worn sheet exports
  a `_masks` map. Clean sheets are bit-identical to 0.6.
- Checked by test: weathering layers, "Apply to All Materials" presets and decals work on trim materials and on a
  Pipe Run, and the trim's own normal map survives them.

### Fixed
- Masks map (0.6.0): the green channel counted the box of every decal as grime, so it was solid inside decals.

## 0.6.0

### Decals
- **Decal library**: one list with thumbnails for the bundled atlas, a **Decal Folder** (preference) and decals
  imported into the .blend. **Import Decals** takes your image files and packs them into the file.
- Files that share a name are one decal (`sign.png`, `sign_normal.png`, `sign_height.png`, `sign_roughness.png`,
  `sign_alpha.png`). A decal with only a normal or height map adds relief without colour.
- Images without an alpha channel: **Alpha From** = image alpha, white, black or opaque; Auto detects masks.
  Imported decals are cropped to their content; a sheet can be cut into a grid of decals.
- Live settings on every decal (stored on its Empty, shown in the panel): visible, opacity, wear through, colour
  mix, normal and height strength, roughness, metallic, tint, flip X / Y.
- Tools: rotate 90°, Snap to Surface, Duplicate, Use Library Image (swap the image in place), To Top / Up / Down /
  To Bottom, and a list of the object's decals with select, hide, reorder and remove.
- Interactive placement: Left / Right cycles through the library, F flips.
- Fixed: the automatic depth was near zero when the placement point floated above the facets of a curved mesh,
  which made the decal invisible. It now starts from the real surface and is deep enough for the surface under
  the whole decal, so decals wrap around cylinders and domes.

### Textures and bake
- New maps: **Opacity**, **Material ID** (one flat colour per material, listed in `<name>_bake.json`) and
  **Masks** (R = edge wear, G = grime and weathering, B = decals). Engine sets include them.
- **16-bit Normal** can be switched off for 8-bit normal maps.
- **Masks to Vertex Colors**: the masks as the colour attribute `GritMask` on the game-ready copy.
- **Bake: Selected, Shared Set**: several objects into one texture set, with equal texel density, a game-ready copy
  per object and one shared material.
- **Vary per Object**: objects that share a material get their own seed, which shifts every weathering layer and
  imperfection map. The seed is a stored property, so the bake matches the viewport.

### UVs
- **Game UV Cuts: Seams + Sharp Edges**: Game UV cuts at your seams, at edges marked sharp and at steep edges, and
  keeps the rest in one island. Closed shapes without seams fall back to the projection.
- Check UVs and the bake's Auto mode use Blender's exact overlap test, so stacked islands in a half-empty layout
  are found (the area sum missed them).

### Project
- Repository layout like QuadPlate: `blender_manifest.toml` in the root, so a GitHub source ZIP installs with
  Install from Disk; `tools/build.sh`; a workflow that tests, builds, validates and attaches the zip to `v*` tags.
- Author credit: `AUTHORS.md`, the README header, the manifest, the add-on preferences and an **About** section
  in the panel.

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
