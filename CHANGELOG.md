# Changelog

## Unreleased

### Added
- **Vary per Part** (Layers > Per Part, or Vary per Object with Per Part on): every part of one mesh gets its own
  shift of the weathering layers and box-projected imperfection maps, from a face attribute that numbers the parts:
  `qp_region` (QuadPlate), `_PLATE_ID` (QuadPlate's Finalize), `rqmesh_part` or `rqmesh_piece` (RQMesh), or any
  attribute named in **Part Attribute**. Part 0 and meshes without the attribute keep the object's look.
  `materials.vary_per_object(..., part_attr=)`, `materials.part_attribute()`, `materials.varies_per_part()`.

## 0.9.0

### Added
- **Bake onto Clean Mesh** (replaces "Bevel into Normal Map"): the faces Shading Bevel, Gravity Streaks and Edge
  Attribute add are left out of the baked mesh, and every map is baked from the full object onto the mesh without
  them. The game-ready copy keeps the object's own topology.
- **Bake: Selected onto Active**: high-poly to low-poly. The selected objects' materials and shape are baked onto
  the active object's UV map; **Ray Distance** sets where the rays start. The low-poly needs no material.
- **Format**: PNG, TGA or TIFF for the baked maps and engine sets.
- **Fit to Trim Strip** (Trims & Pipes): lays the selected faces' UV islands onto a strip of any trim sheet, with
  square texels from the faces' real size.
- **Break Repetition** on Apply Hard-Surface Material and Add Imperfection Layer: a second, differently placed
  copy of the imperfection map is mixed in through a noise mask.

### Fixed
- **Black AO on a second bake.** The game-ready copy of an earlier bake sits exactly on its object and shadowed
  it. Copies are now hidden from the render while their object is baked.
- **Release workflow.** The build job stops with a clear message when a tag does not match the version in the
  manifest (a tag on an older commit used to build that older version and then fail to publish).

### Changed
- **Blender 4.5 is the minimum** (was 4.2). Shading Bevel and Keep Shading need the Set Mesh Normal node, which
  4.2 does not have. The tests run on 4.5.17 and 5.2.5.
- `bake_pbr` / `bake_set`: `bevel_normal` is now `clean_mesh`; new `sources`, `ray_distance`, `file_format`.

## 0.8.0

### Added
- **Shading Bevel** (Geometry > Add Shading Bevel, Blender 4.5+): an adjustable bevel on every hard edge, made
  from normals alone. Faces are split in their own plane into an inner face, edge strips and corner patches; the
  shape, the silhouette, the UV maps and Grit's edge distances stay exact. Width, Strength, Corner (round or
  mitred), Min Angle, Flatten (flat facets with soft bands on smooth surfaces), Concave, Max Width. Writes the
  face-corner attribute `grit_bevel` (1 on the edge, 0 where the bevel ends).
- **Bevel into Normal Map**: an object with a Shading Bevel is baked without the bevel faces, and the bevel is
  baked into the tangent-space normal map (a selected-to-active pass from the bevelled mesh). The game-ready copy
  keeps the low-poly topology. Works for single objects and shared texture sets.
- **Keep Blender Responsive**: the bake runs map by map as Blender's background bake jobs, with a progress bar
  and a Stop button in the Bake section; Esc cancels. A cancelled or failed bake restores the scene.
- **Device**: bake on the GPU, the CPU, or automatically on the GPU when Cycles has one set up.

### Changed
- The bundled texture maps are now **CC0 1.0** (were CC BY-SA 4.0), following the textures repository. The
  manifest declares `GPL-3.0-or-later` and `CC0-1.0`.
- `bake.bake_pbr` and `bake.bake_set` are thin wrappers around the generators `bake_pbr_steps` and
  `bake_set_steps`; `bake.run_steps` drives them. Their results are unchanged.
- Modifier order: Edge Distance, Shading Bevel, Edge Attribute, Gravity Streaks, all pinned behind Smooth by
  Angle.

### Known limits
- The background bake and GPU baking have not been run in a live Blender window; the tests stand in for Blender's
  bake job. Switch Keep Blender Responsive off if a bake misbehaves.
- The game-ready copy still contains the faces Gravity Streaks and Edge Attribute add when they subdivide.

## 0.7.1

### Fixed
- **Shading changed when a layer was added.** Gravity Streaks (added by the gravity grime, rust streak and oil
  leak layers and by some presets) and the legacy Edge Attribute subdivide the mesh. The new points inside each
  face have the flat face normal, so a smooth-shaded object turned into flat facets with a narrow shading bevel
  along every smooth edge. Both modifiers now have **Keep Shading** (on by default, Blender 4.5 and newer): the
  normals are captured before the subdivision and written back, so the object is shaded as before.
- **Modifier order.** Grit's edge modifiers must come after "Smooth by Angle", but Blender keeps that one pinned
  to the end, so they stayed in front of it. They are now pinned too and placed behind it. Objects from older
  files get a warning in the panel with a **Fix Modifier Order** button; baking fixes the order as well.
- **Upgrading broke existing scenes.** When a newer Grit rebuilt its node groups in an older file, every Grit
  group node in existing materials lost its links and values, and Geometry Nodes modifiers lost their settings.
  Groups are now rebuilt without changing their sockets; inputs that are new get their default value.
- Workflow: the tag build has permission to create the release.

### Known limits
- Blender 4.2 has no node to set normals, so Keep Shading does nothing there and the facet look remains.
- Erode Edges, Panel Cells and Greebles change the surface on purpose and are not covered by Keep Shading.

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
