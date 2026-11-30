# Grit

Procedural surface wear for Blender, as an extension (add-on): edge wear, rust, grime, decals, pipe trims, greebles
and a PBR bake for game engines.

Grit builds layered materials from regular Blender nodes, in object space, so most of it needs no UVs. One click
gives a painted, chipped, dirty hard-surface material; more layers stack on top. Decals are projected from an Empty
you can move, and you can bring your own decal images. For game assets, Grit unwraps, bakes the result to texture
sets named and packed for Unreal, Unity or Godot, and leaves an export-ready copy of the mesh.

- Author: Dan Sandner ([sandner-art](https://github.com/sandner-art))
- Version: 0.9.0
- Blender: 4.5 LTS or newer (tested on 4.5.17 and 5.2.5 LTS, Linux)
- License: GPL-3.0-or-later (see `LICENSE`); bundled texture maps CC0 1.0 (public domain)
- Home: https://github.com/sandner-art/grit

![A crate with the Sci-Fi Hull preset and four decals, a drum with Rusted Industrial and an imported mask decal](docs/images/crate_and_drum.jpg)

## Install

### From a release zip (recommended)

1. Download `grit-<version>.zip`.
2. In Blender, open **Edit > Preferences > Get Extensions**. Choose **Install from Disk** from the drop-down menu
   in the top right and pick the zip. You can also drag and drop the zip into the Blender window.
3. Make sure **Grit** is enabled in the list.

Grit then appears on the Sidebar (N) of the 3D Viewport and of the Shader Editor, tab **Grit**. Blender installs
extensions added this way into a local repository and does not update them automatically. To upgrade, install the
newer zip the same way.

### From a GitHub "Download ZIP" of this repository

`blender_manifest.toml` sits in the repository root, so a source ZIP from GitHub also installs with Install from
Disk. Blender accepts an extension whose files are inside one folder in the archive. That source ZIP also contains
`docs/`, `tests/` and `tools/`, so release zips built with `tools/build.sh` are smaller and cleaner.

### Development install (live source, no zipping)

Link a clone into a user extensions repository so edits are picked up after a restart (or after
**Refresh Local** in Preferences > Get Extensions).

Linux / macOS:

```sh
git clone https://github.com/sandner-art/grit.git
# Linux (or $XDG_CONFIG_HOME/blender/5.2/... if set):
ln -s "$PWD/grit" ~/.config/blender/5.2/extensions/user_default/grit
# macOS:
# ln -s "$PWD/grit" ~/"Library/Application Support/Blender/5.2/extensions/user_default/grit"
```

Windows (run in a terminal; a junction does not need admin rights):

```bat
mklink /J "%APPDATA%\Blender Foundation\Blender\5.2\extensions\user_default\grit" C:\path\to\grit
```

The link must be named `grit`, the same as the manifest `id`. Use `4.5` in the path for Blender 4.5.
Create `extensions/user_default` if it does not exist yet; Blender creates it the first time you install an
extension. Then enable Grit in Preferences > Get Extensions. Do not install a release zip and a development link at
the same time.

## Build a release zip

```sh
tools/build.sh /path/to/blender      # -> dist/grit-<version>.zip, then validated
```

The script checks that `VERSION` in `__init__.py` matches `version` in `blender_manifest.toml`. It then runs
Blender's `--command extension build` and `--command extension validate`. `docs/`, `tests/`, `tools/`, `dist/` and
caches are left out of the zip (`[build] paths_exclude_pattern` in the manifest).

### On GitHub

`.github/workflows/build.yml` runs `tests/smoke_test.py` on every push with the `bpy` module (4.5.17 and 5.2.5),
then downloads Blender, runs `tools/build.sh` and uploads `grit-<version>.zip` as a workflow artifact (kept for 90
days under Actions > the run > Artifacts). `dist/` and `*.zip` are in `.gitignore`, so the zip is never committed.

A tag `v<version>` makes the same workflow create a GitHub release with the zip attached. The tag must sit on the
commit that carries that version; the workflow stops with a message if the tag and `blender_manifest.toml`
disagree. The complete sequence, from the repository folder:

```sh
# 1. the version: the same number in blender_manifest.toml (version) and __init__.py (VERSION)
git status                                   # what changed
git add -A
git update-index --chmod=+x tools/build.sh   # Windows only: keep the build script executable
git commit -m "Grit 0.9.0"
git push origin main                         # tests and build run; wait for the green check under Actions

# 2. the release
git tag v0.9.0
git push origin v0.9.0
```

A tag that was pushed on the wrong commit is removed with:

```sh
git tag -d v0.9.0
git push origin --delete v0.9.0
```

## Using it

1. Select a mesh. In **Grit**, pick a preset and press **Apply Hard-Surface Material**.
2. **Layers**: stack more wear (rust, scratches, soot, dust ...). **Decals**: place markings.
3. **Bake & Export**: choose a folder and an **Engine Set**, tick **Create Game-Ready Copy**, press
   **Bake PBR Maps**. Export the `<name>_game` object.

| Section | What it has |
|---|---|
| Grit | 9 one-click presets: sci-fi hull, white armor, rusted industrial, engraved fantasy metal, rusted hulk, desert scavenger, exhaust/heat, chemical tank, ancient stone. "Apply to All Materials" keeps each material and wears it by role (paint, metal, rubber, other) |
| Base Materials | Layered paint, anodized titanium, carbon fibre, brushed metal, worn rubber, ceramic tiles, gold leaf, emissive rune inlay |
| Layers | Edge wear and grime, imperfection maps, sci-fi panel lines, fantasy engraving, 18 weathering layers, **Vary per Object** and **per Part** |
| Decals | A library of decals with thumbnails, your own images, live settings, wear and tear on the decal itself, and tools to flip, turn, snap, duplicate, replace and reorder |
| Geometry | Edge Distance (edge and cavity masks that also work in EEVEE), Gravity Streaks, Erode Edges, Panel Cells, Greebles |
| Trims & Pipes | Generated pipe, cable and conduit trim sheets, clean or with wear, dirt and rust; Pipe Run along a curve on a surface |
| Bake & Export | PBR maps, engine texture sets, shared sets for several objects, game-ready copies, UV check and Game UV |
| Image Tools | Make Seamless (colour and normal maps) |

### Decals

A decal is an Empty parented to the object. Its box is projected onto the object's materials in the shader, so the
decal ignores UV seams and material borders, follows the object, and is baked like any other layer. Move, rotate
and scale the Empty to move the decal.

**Placing.** Pick a decal in the library, then **Place Decal (Interactive)**: move over the surface, wheel = size,
Ctrl+wheel = rotation, Left/Right = another decal from the library, F = flip, click = place, Shift+click = place
and start another. **Add** places one at the 3D cursor, the selected faces or the top of the object. The depth of
the projection box is automatic: deeper on curved surfaces, and it stops before an inner wall.

**Your own decals.** Three ways, all end up in the same library list:

- **Import Decals** adds image files to the current .blend (packed, so they travel with the file).
- Preferences > Add-ons > Grit > **Decal Folder**: every image and atlas `.json` in that folder is listed in
  every file.
- For scripts: `decals.place_decal(obj, location, normal, images={"color": path, ...})`.

Files that share a name are one decal: `sign.png`, `sign_normal.png`, `sign_height.png`, `sign_roughness.png`,
`sign_alpha.png` (also `_albedo`, `_basecolor`, `_nrm`, `_disp`, `_rough`, `_mask`, `_opacity`). Normal maps are
OpenGL. A decal made only of a normal and/or height map adds relief and no colour (bolts, vents, seams).

An image without an alpha channel works too. **Alpha From** says where the decal is: the image's alpha, white
pixels, black pixels, or the whole rectangle. *Auto* looks at the image: a black-and-white image becomes a mask.
Imported decals are cropped to their content. **Grid Columns / Rows** cut one sheet into several decals. An atlas
`.json` (see `textures/decals/grit_decal_atlas.json`) names the cells of a sheet by hand.

**Changing a decal.** Select its Empty (or click its name in the list under the object). The sliders act at once,
in every material the decal is on:

- Opacity, Color Mix (0 = only relief), Normal and Height Strength, Roughness, Metallic.
- Tint and Tint Amount: recolour the decal; with Tint Amount 1 a mask becomes a stencil in that colour.
- Flip X / Flip Y, rotate by 90°, **Snap to Surface** (after moving the Empty by hand or editing the mesh),
  **Duplicate**, **Use Library Image** (swap the image, keep everything else).
- Order: where decals overlap, the top one in the list wins. To Top / Up / Down / To Bottom change that; the eye
  hides a decal.

### Wear and tear on decals

![Flaked and scratched stripes, a faded sign, rust through the number, a pipe run with a worn trim sheet](docs/images/wear_on_decals_and_trims.jpg)

A new decal sits pristine on top of the material. Five sliders on the decal age it; all of them also cut its
normal and height, and all of them bake:

| Slider | What it does |
|---|---|
| Wear Through | The material's edge-wear chips cut the decal: it is chipped away with the paint |
| Weather Through | Rust, soot, dust, grime and the other weathering layers show through the decal where they are |
| Flaking | The decal itself flakes off in patches, whatever the material under it does |
| Scratches | Thin scratches through the decal |
| Fade | Sun-bleached: paler, greyer and a little transparent |

**Wear Scale** sets the size of the flakes and scratches. Flaking and scratches live in the object's space, so two
decals never share a pattern. The Decals panel has Wear Thru, Weather Thru and Flaking for decals you are about to
place. A weathering layer added after a decal lies on top of it anyway.

### Wear and tear on trims

Two ways, and they combine:

- **In the sheet.** The Trims & Pipes panel has **Wear**, **Dirt** and **Rust**. They are generated into the
  trim sheet itself, so they tile with it and export with it (a worn sheet also gets a `_masks` map: R = chips,
  G = dirt, B = rust). Paint on steel chips to bare metal, first on ridges and ring edges; rubber, braid and
  plastic are abraded instead and do not rust; dirt collects between pipes and at ring roots. Press **Add Trim
  Material** again after moving a slider: the same material is updated, on every object that uses it.
- **On the object.** Everything in **Layers** works on a trim material and on a Pipe Run, as do presets with
  "Apply to All Materials" and decals. These are in the object's space, so they do not repeat with the sheet. To
  take them into a game engine, bake the object (Pipe Run: UV map `UVUnique`).

### Shading and Grit's modifiers

Gravity Streaks and the legacy Edge Attribute subdivide the mesh to have points for their masks. With **Keep
Shading** (on by default, Blender 4.5+) the object is shaded exactly as before; switch it off on the modifier for
flat facets with a narrow shading bevel along their edges. Grit's edge modifiers are pinned to the end of the
stack, behind "Smooth by Angle", because they read the finished shape and its normals. Modifiers you add later
go in front of them, as they do with Smooth by Angle. If the panel says "Grit's edge modifiers are not last",
press **Fix Modifier Order**.

### Shading Bevel

![A box as modelled, with the Shading Bevel modifier, and its low-poly copy with the bevel baked into the normal map](docs/images/shading_bevel.jpg)

*Left: the mesh as modelled, 14 faces. Middle: Shading Bevel. Right: the 14-face game-ready copy with the bevel
baked into its normal map.*

Geometry > **Add Shading Bevel** makes hard edges look rounded without touching the shape. Each face is split,
in its own plane, into an inner face, a strip along every hard edge and a small patch at every corner, and only
the normals of the strips and patches are turned towards the neighbouring faces. The silhouette, the UV maps and
the materials stay as they are, and it shows in EEVEE and in Cycles.

The sliders appear in the Geometry section once an object has the modifier:

- **Width**: the bevel's width on each face, in scene units. The button starts with 1.5 % of the object's size.
- **Strength**: 1 rounds the edge completely, lower values keep a crease.
- **Corner**: 1 gives round corners where bevelled edges meet, 0 mitres them like a picture frame.
- **Min Angle**: only edges where the shading breaks by more than this are bevelled. That follows edges marked
  sharp, Smooth by Angle and flat-shaded faces. Smooth edges are left alone.
- **Flatten**: shades the inside of every face flat. On a smooth-shaded surface this gives flat facets with soft
  bands between them (lower Min Angle below the angle between the facets).
- **Concave**: off leaves inner edges hard.
- **Max Width**: keeps the strips of small faces from overlapping. The bevel is narrower there.

What else it gives you:

- **Bake**: with **Bake onto Clean Mesh** (on by default) the bake leaves the bevel faces out and writes the
  bevel into the tangent-space normal map, so the plain low-poly mesh shows it in a game engine. The bevel needs
  about three texels of width to read; **Check UVs** shows the texel density.
- **`grit_bevel`**: a face-corner attribute, 1 on a bevelled edge and 0 where the bevel ends. Read it with an
  Attribute node for an edge mask of exactly the bevel's width, on any mesh density.
- UV maps (three at most) and Grit's own edge distances are carried over exactly. Run **Add Shading Bevel** again
  after adding or renaming UV maps.

It costs faces: one inner face, plus a strip and two triangles for each bevelled edge of a face (13 for a quad
with four hard edges). Gravity Streaks and the legacy Edge Attribute come after it in the stack and subdivide what
they find, bevel faces included: a cylinder of 194 faces becomes 642 with the bevel and 168,000 with Edge
Attribute at Subdivide 4 behind it. Use Edge Distance, which does not subdivide, or lower Subdivide.

### Bake and export

- **Maps**: base colour, roughness, metallic, normal (OpenGL, optionally DirectX; 16-bit or 8-bit), AO, 16-bit
  height, emission, opacity, material ID, masks (R = edge wear, G = grime and weathering, B = decals), packed ORM.
- **Engine Set** writes the maps again into a sub-folder with one engine's names and packing: Unreal
  (`T_Name_BC`, `_N` DirectX, `_ORM`), Unity URP / Built-in (`_BaseMap`, `_Normal`, `_MetallicSmoothness`,
  `_Occlusion`), Unity HDRP (`_MaskMap`), Godot / glTF (`_albedo`, `_normal`, `_orm`).
- **Keep Blender Responsive** (on by default) bakes each map as one of Blender's background bake jobs. You can
  keep working, the Bake section shows which map is being baked and how far the set is, Esc cancels the map in
  work and the Stop button ends the set after it. A cancelled bake changes nothing. Do not edit the objects being
  baked meanwhile. Switch it off to bake in one go with Blender waiting, as before.
- **Device**: Automatic uses the GPU when Cycles has one set up under Preferences > System, else the CPU.
- **Format**: PNG, TGA or TIFF. TGA is 8-bit only, so height and normal maps are 8-bit there.
- **Bake onto Clean Mesh** (on by default): Shading Bevel, Gravity Streaks and Edge Attribute add faces that do
  not change the surface. The maps are baked from the full object onto the mesh without them, so the bevel is in
  the normal map, the streaks are in the colour and roughness maps, and the game-ready copy keeps your topology.
- **Bake: Selected onto Active** is a high-poly to low-poly bake. Select the high-poly object(s), then the
  low-poly mesh last, and bake: the sources' materials and shape are baked onto the low-poly's UV map. The
  low-poly needs UVs but no material. **Ray Distance** is how far outside the low-poly the rays start; it must
  reach past the high-poly surface (0 = 2 % of the object's size).
- **Create Game-Ready Copy** keeps the baked mesh as `<name>_game` in the collection "Grit Game Assets": modifiers
  applied, one UV map, the baked image material. **Masks to Vertex Colors** also stores the masks in the colour
  attribute `GritMask`.
- **Bake: Selected, Shared Set** bakes all selected objects into one texture set. Every object gets a game-ready
  copy; the copies share one material and one texel density.
- **Check UVs** reports collapsed, overlapping and uneven UVs and the texel density (px/m), and says which texture
  size reaches **Target px/m**. **Game UV** writes a new `UVGame` layout and leaves your UV maps alone. With
  **Game UV Cuts: Seams + Sharp Edges** it cuts at your seams and at edges marked sharp.
- `<name>_bake.json` next to the maps records the UV map, margin, texel density, file names and ID colours.

### Mapping faces onto a trim sheet

Trims & Pipes > **Fit to Trim Strip** lays the selected faces onto one strip of a trim sheet. Each UV island is
turned so that its long side runs along the strip, scaled to the strip's height and moved to its start. The scale
along the strip comes from the faces' real size and the **Sheet Aspect**, so texels are square whatever the unwrap
looked like, and the strip simply repeats along U. **Strip** picks the lower or upper row of a Grit sheet, or
**Custom** with V Min and V Max for any strip of any sheet. **Unwrap + Fit** unwraps the selection first (Edit
Mode). In the redo panel, **Turn 90°** runs the short side along the strip and **Flip** turns it upside down.

### Varying objects and parts

**Vary per Object** gives every selected object its own seed, so objects that share a material get their rust,
grime and imperfection maps in different places. **Per Part** does the same for the parts of one mesh, such as a
welded hull or a joined set of panels. It reads a face attribute that numbers the parts, and uses the first of these
that a selected mesh has:
- `qp_region`: [QuadPlate](https://github.com/sandner-art/quadplate) Panel Lines regions (one per plate);
- `_PLATE_ID`: QuadPlate's Finalize / Export Prep;
- `rqmesh_part`: [RQMesh](https://github.com/sandner-art/rqmesh-blender) Rig Hard Surface;
- `rqmesh_piece`: RQMesh UVs from Structure.

Set **Part Attribute** in the redo panel to use another one. Part 0, and every mesh without the attribute, keeps the
object's own look, so other objects with the same material do not change. The variation is in the material, so
bakes and game-ready copies have it too.

### More texture maps

**Break Repetition** (Apply Hard-Surface Material and Add Imperfection Layer, on by default) mixes in a second
copy of the imperfection map, turned, rescaled and shifted, through a noise mask, so the 1K maps do not show their
tiling on large surfaces. It costs one more texture lookup; set it to 0 to switch it off.

Point Preferences > Add-ons > Grit > **Extra Texture Folder** at the `imperfections` folder of
[sandner-art/textures](https://github.com/sandner-art/textures). Bundled maps that a material uses are packed into
the .blend (preference **Pack Bundled Textures**), so the file renders on machines without Grit.

## Known limits (0.9.0)

- Not run in a live Blender window by the author of this version: the background bake (the tests stand in for
  Blender's bake job), GPU baking (no GPU on the test machines), and the panels as drawn on screen, click-to-place
  and the file browser of Import Decals. If a bake does not start or does not finish, switch **Keep Blender
  Responsive** off; that path is the one all bake tests use.
- Brushed-metal streaks only show in Cycles (EEVEE has no anisotropy).
- There are no UDIM tiles: one texture set per bake.
- Selected onto Active uses a ray distance, not a cage mesh. Where the low-poly has hard edges far from the
  high-poly surface, raise Ray Distance or add a bevel to the low-poly's shading.
- Shading Bevel: the silhouette stays sharp, as with any normal-only bevel. The width is limited by the size of
  each face, so it steps where a large and a small face share an edge.
- Erode Edges, Panel Cells and Greebles change the surface, so their faces stay in the game-ready copy.
- **Vary per Object** stores a seed on each object. A duplicate inherits the seed of its source, so run it again
  after duplicating.
- Changing the decal order rebuilds the decals. They then sit above weathering layers that were added after them.
- Wear in a trim sheet repeats with the sheet: the same chip comes back every tile. Add an object-space layer
  where that shows.
- Weather Through reads the layers the material had when the decal was placed or last rebuilt (reordering,
  replacing its image).
- On a strongly curved surface with an inner wall close behind it, the automatic decal depth stops at the wall and
  can clip the decal's edges. Set Depth by hand there.
- Grit generates trim sheets for pipes and cables only. Fit to Trim Strip works with any sheet, but it places
  islands that are already unwrapped; it does not cut or straighten them.
- Scenes made with Surface Forge 0.3 (Grit's earlier name) keep their `SF ...` node groups, which Grit does not
  recognise. Re-apply the material.
- Grit is not on extensions.blender.org yet. Its licences fit the rules there (GPL-3.0-or-later code, CC0
  assets); the listing still needs a submission and a review.
- The screenshots in this README are renders. There is no screenshot of the panel.

## Reporting bugs

Open an issue at https://github.com/sandner-art/grit/issues (there is a template). Include the Grit and Blender
versions, the message Grit reported, and a small .blend if you can.

## Tested versions

`tests/smoke_test.py` registers the add-on and drives every feature once, bakes included, and compares baked
pixels with what the feature should produce. 42 checks pass on:

| Blender | How |
|---|---|
| 4.5.17 LTS | `bpy` 4.5.17 from PyPI, Python 3.11, Linux |
| 5.2.5 LTS | `bpy` 5.2.5 from PyPI, Python 3.13, Linux |

With Vary per Part (unreleased) there are 43 checks; they passed on `bpy` 4.5.16 and 5.2.4.

```sh
blender -b --factory-startup --python tests/smoke_test.py
pip install bpy==5.2.5 numpy && python tests/smoke_test.py
python tests/smoke_test.py --only decal          # only the checks whose name contains "decal"
```

## Repository layout

```
blender_manifest.toml   extension manifest (id, version, license, build excludes)
__init__.py             registration, settings, preferences
ui.py                   the Sidebar panels
operators.py            every button
materials.py            presets, layers, wear roles, per-object variation
shader_groups.py        edge wear, panels, engraving, imperfection mixer node groups
weathering.py           the 18 weathering layer node groups
base_materials.py       procedural base materials
decals.py               decal projection, settings, tools
decal_lib.py            decal library: bundled atlas, decal folder, imported images
geo_groups.py, geo_v02.py   Geometry Nodes groups
geo_bevel.py            Shading Bevel
trim.py                 trim sheets and Pipe Run
bake.py                 PBR bake, engine sets, shared sets, game-ready copies
uvtools.py              UV checks, Game UV, packing
seamless.py             Make Seamless
library.py              imperfection map library
nodeutils.py            node building helpers (4.x to 5.x differences)
textures/               bundled maps (CC0 1.0)
tests/smoke_test.py     headless test of every feature
tools/build.sh          build and validate the release zip
tools/rename_from_surface_forge.py   one-off: rewrite old Surface Forge names in tests or scripts
docs/images/            README images
```

## License

Copyright (C) 2026 Dan Sandner.

Grit is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License
as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later
version. It is distributed WITHOUT ANY WARRANTY. See `LICENSE` for the full text.

The texture maps in `textures/` are by Dan Sandner, most of them from the "Surfaces & Imperfections" pack, and are
dedicated to the public domain under CC0 1.0 (see `textures/LICENSE.txt`).
