# Grit

Procedural surface wear for Blender: edge wear, rust, grime, decals, pipe trims, greebles and a PBR bake for game
engines. Everything is built from regular Blender nodes, in object space, so most of it needs no UVs.

Blender 4.2 LTS, 4.5 LTS and 5.2 LTS. Formerly "Surface Forge" (see [CHANGELOG](CHANGELOG.md) for the rename).

<!-- TODO: screenshot of the 0.4 panel (the old one in the docs is from v0.2) -->

## Install

Download `grit-<version>.zip` from Releases, then in Blender: Edit > Preferences > Get Extensions > Install from
Disk. The panel is in the 3D Viewport and Shader Editor sidebars (N), tab **Grit**.

## What it does

| Area | Tools |
|---|---|
| One-click materials | 9 presets: sci-fi hull, white armor, rusted industrial, engraved fantasy metal, rusted hulk, desert scavenger, exhaust/heat, chemical tank, ancient stone |
| Base materials | Layered paint, anodized titanium, carbon fibre, brushed metal, worn rubber, ceramic tiles, gold leaf, emissive rune inlay |
| Layers | Edge wear and grime, imperfection maps, sci-fi panel lines, fantasy engraving, and 18 weathering layers (rust blotches/streaks/cavity rust, paint peel, scratches, soot, oil leaks, heat tint, salt stains, UV fade, dents, sand blast, acid pitting, water runnels, stone erosion, gravity grime, dust, panel cells) |
| Multi-material objects | "Apply to All Materials" keeps each material and wears it by role (paint, metal, rubber, other); wear continues across material borders |
| Decals | Projected decals (colour, normal, height, roughness) placed by click, movable afterwards, optionally chipped by the edge wear underneath |
| Geometry Nodes | Edge Distance (exact, scale-aware edge and cavity masks that work in EEVEE), Gravity Streaks, Erode Edges, Panel Cells, Greebles, Pipe Run |
| Trims | Generated pipe, cable and conduit trim sheets, exported as game-ready maps |
| Bake | Base colour, roughness, metallic, normal (OpenGL and DirectX), AO, 16-bit height, emission, packed ORM; texture sets named and packed for Unreal, Unity URP/Built-in, Unity HDRP, Godot/glTF; a game-ready mesh copy with one UV map |
| UVs | Check UVs (collapsed, overlapping, uneven density, px/m), Game UV unwrap into a new layer, trim-safe margins, gap filling |

## Quick start

1. Select a mesh, pick a preset, press **Apply Hard-Surface Material**.
2. Open **Layers** to stack more weathering, **Decals** to place markings.
3. Open **Bake & Export**, choose a folder, pick an **Engine Set**, tick **Create Game-Ready Copy**, press
   **Bake PBR Maps**. Export the `<name>_game` object.

More imperfection maps: point Preferences > Add-ons > Grit > *Extra Texture Folder* at the `imperfections`
folder of [sandner-art/textures](https://github.com/sandner-art/textures).

## Known limits

- Brushed-metal streaks only show in Cycles.
- On strongly curved surfaces with an inner wall close behind, the automatic decal depth can clip the decal's
  edges. Set Depth by hand.
- The bake runs on the CPU and blocks the interface until it is done.

## Develop

```
grit/                 the extension (this folder is what gets zipped)
tests/smoke_test.py   headless run of every feature
tools/                one-off scripts
```

Run the tests with a Blender binary or with the `bpy` module:

```
blender -b --factory-startup --python tests/smoke_test.py
pip install bpy==5.2.5 numpy && python tests/smoke_test.py
```

Build the extension:

```
blender --command extension build --source-dir grit --output-dir dist
```

## License

Code: GPL-3.0-or-later ([LICENSE](LICENSE)). Bundled texture maps in `grit/textures`: CC BY-SA 4.0, from the
"Surfaces & Imperfections" pack by Dan Sandner.
