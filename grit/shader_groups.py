# SPDX-License-Identifier: GPL-3.0-or-later
"""Shader node groups, built from Python so they adapt to the running Blender version."""

from .nodeutils import Builder, get_group, sock

NG_IMPERFECTION = "Grit Imperfection Mixer"
NG_EDGE_WEAR = "Grit Edge Wear & Grime"
NG_PANEL_2D = "Grit Panel Pattern 2D"
NG_PANELS = "Grit Sci-Fi Panels"
NG_ENGRAVE = "Grit Fantasy Engrave"

F, C, V = "NodeSocketFloat", "NodeSocketColor", "NodeSocketVector"


def imperfection_mixer():
    ng, build = get_group(NG_IMPERFECTION, "ShaderNodeTree")
    if not build:
        return ng
    b = Builder(ng)
    ng.description = "Drive roughness variation, smudges, dust and a colour overlay from an imperfection map"
    b.add_input("Mask", C, (0.5, 0.5, 0.5, 1.0), description="Imperfection map (connect a box-projected Image Texture)")
    b.add_input("Base Color", C, (0.5, 0.5, 0.5, 1.0))
    b.add_input("Roughness", F, 0.4, 0.0, 1.0, "FACTOR")
    b.add_input("Strength", F, 1.0, 0.0, 1.0, "FACTOR")
    b.add_input("Contrast", F, 1.2, 0.0, 10.0)
    b.add_input("Offset", F, 0.0, -1.0, 1.0)
    b.add_input("Invert", F, 0.0, 0.0, 1.0, "FACTOR")
    b.add_input("Roughness Variation", F, 0.35, 0.0, 1.0, "FACTOR")
    b.add_input("Smudge", F, 0.3, 0.0, 1.0, "FACTOR")
    b.add_input("Smudge Roughness", F, 0.12, 0.0, 1.0, "FACTOR")
    b.add_input("Dust", F, 0.1, 0.0, 1.0, "FACTOR")
    b.add_input("Dust Color", C, (0.42, 0.38, 0.33, 1.0))
    b.add_input("Dust Up Bias", F, 0.9, 0.0, 1.0, "FACTOR", "Dust settles on upward-facing surfaces")
    b.add_input("Color Overlay", F, 0.0, 0.0, 1.0, "FACTOR", "Blend the map's own colours over the base (rust, paint splatter)")
    b.add_input("Height Strength", F, 0.08, 0.0, 2.0)
    b.add_output("Base Color", C)
    b.add_output("Roughness", F)
    b.add_output("Height", F)
    b.add_output("Mask", F)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)

    m = b.to_bw(I("Mask"))
    m = b.lerp(I("Invert"), m, b.sub(1.0, m))
    m = b.add(b.add(b.mul(b.sub(m, 0.5), I("Contrast")), 0.5), I("Offset"), clamp=True)
    s = I("Strength")
    # roughness variation around the base value
    r = b.add(I("Roughness"), b.mul(b.mul(b.sub(m, 0.5), 2.0), b.mul(I("Roughness Variation"), s)), clamp=True)
    # smudges in the dark part of the map: glossy, slightly darker
    smask = b.mul(b.map_range(m, 0.45, 0.1, interp="SMOOTHSTEP"), b.mul(I("Smudge"), s))
    r = b.lerp(smask, r, I("Smudge Roughness"))
    col = b.mix(b.mul(I("Color Overlay"), s), I("Base Color"), I("Mask"))
    col = b.mix(b.mul(smask, 0.35), col, (0.02, 0.02, 0.02, 1.0), blend="MULTIPLY")
    # dust in the bright part, biased to up-facing normals
    geo = b.node("ShaderNodeNewGeometry")
    _, _, nz = b.sep_xyz(sock(geo.outputs, "Normal"))
    up = b.lerp(I("Dust Up Bias"), 1.0, b.map_range(nz, -0.2, 0.9))
    dmask = b.mul(b.mul(b.map_range(m, 0.55, 0.9, interp="SMOOTHSTEP"), b.mul(I("Dust"), s)), up, clamp=True)
    col = b.mix(dmask, col, I("Dust Color"))
    r = b.lerp(dmask, r, 0.9)
    h = b.mul(b.mul(b.sub(m, 0.5), I("Height Strength")), s)
    b.link(col, sock(go.inputs, "Base Color"))
    b.link(r, sock(go.inputs, "Roughness"))
    b.link(h, sock(go.inputs, "Height"))
    b.link(m, sock(go.inputs, "Mask"))
    return ng


def _corner_band(b, name, width, size_factor):
    """Per-pixel band from a corner-distance attribute (grit_edge_d / grit_cav_d): 1 at the edge, 0 beyond `width`,
    with the width clamped to size_factor * grit_face_size so small faces never fill up. Returns (band, exists)."""
    a = b.node("ShaderNodeAttribute", attribute_type="GEOMETRY", attribute_name=name)
    sep = b.node("ShaderNodeSeparateColor")
    b.link(sock(a.outputs, "Color"), sep.inputs[0])
    m = b.math("MINIMUM", b.math("MINIMUM", sep.outputs[0], sep.outputs[1]),
               b.math("MINIMUM", sep.outputs[2], sock(a.outputs, "Alpha")))
    exists = b.math("GREATER_THAN", b.math("MAXIMUM", b.math("MAXIMUM", sep.outputs[0], sep.outputs[1]), sep.outputs[2]), 0.5)
    d = b.sub(m, 1.0)
    fs = b.node("ShaderNodeAttribute", attribute_type="GEOMETRY", attribute_name="grit_face_size")
    size = sock(fs.outputs, "Fac")
    has_size = b.math("GREATER_THAN", size, 1e-9)
    w = b.lerp(has_size, width, b.math("MINIMUM", width, b.mul(size, size_factor)))
    band = b.map_range(d, 0.0, b.math("MAXIMUM", w, 1e-6), 1.0, 0.0, interp="SMOOTHSTEP")
    return b.mul(band, exists), exists


def edge_wear():
    ng, build = get_group(NG_EDGE_WEAR, "ShaderNodeTree")
    if not build:
        return ng
    b = Builder(ng)
    ng.description = ("Chipped paint over metal on edges and grime in cavities. Edge source: the 'Grit Edge Distance' "
                      "corner attributes when present (exact, scale-aware, any density, EEVEE), otherwise the Cycles "
                      "Bevel node; position factors (exposure, up, height, protrusion) shape where wear happens")
    b.add_input("Paint Color", C, (0.13, 0.22, 0.32, 1.0))
    b.add_input("Paint Roughness", F, 0.45, 0.0, 1.0, "FACTOR")
    b.add_input("Metal Color", C, (0.72, 0.72, 0.74, 1.0))
    b.add_input("Metal Roughness", F, 0.28, 0.0, 1.0, "FACTOR")
    b.add_input("Edge Width", F, 0.02, 0.0, 1.0, "DISTANCE", "Bevel radius used to detect edges (Cycles fallback / refine)")
    b.add_input("Wear", F, 0.5, 0.0, 1.0, "FACTOR")
    b.add_input("Breakup Scale", F, 6.0, 0.0, 100.0)
    b.add_input("Breakup", F, 0.7, 0.0, 1.0, "FACTOR")
    b.add_input("Edge Attribute", F, 0.0, 0.0, 1.0, "FACTOR", "Legacy v0.1 'grit_edge' point mask")
    b.add_input("Attribute Weight", F, 0.0, 0.0, 1.0, "FACTOR", "Weight of the legacy 'grit_edge' point mask")
    b.add_input("Cavity Attribute", F, 0.0, 0.0, 1.0, "FACTOR", "Legacy v0.1 'grit_cavity' point mask")
    b.add_input("Grime", F, 0.4, 0.0, 1.0, "FACTOR")
    b.add_input("Grime Color", C, (0.07, 0.055, 0.04, 1.0))
    b.add_input("Grime Distance", F, 0.15, 0.0, 10.0, "DISTANCE")
    # v0.2
    b.add_input("Wear Width", F, 0.05, 0.0, 10.0, "DISTANCE", "Edge band width from the grit_edge_d attribute")
    b.add_input("Cavity Width", F, 0.08, 0.0, 10.0, "DISTANCE", "Cavity band width from the grit_cav_d attribute")
    b.add_input("Size Factor", F, 0.6, 0.0, 10.0, description="Band width is at most this x face size (grit_face_size)")
    b.add_input("Bevel Refine", F, 0.0, 0.0, 1.0, "FACTOR", "Also add the Cycles Bevel edge where the attributes exist")
    b.add_input("Exposure", F, 0.5, 0.0, 1.0, "FACTOR", "Sheltered edges (AO) wear less")
    b.add_input("Up Bias", F, 0.3, 0.0, 1.0, "FACTOR", "Edges facing down wear less (top edges get rubbed)")
    b.add_input("Height Bias", F, 0.0, 0.0, 1.0, "FACTOR", "Lower parts of the object wear more")
    b.add_input("Protrusion", F, 0.3, 0.0, 1.0, "FACTOR", "Recessed areas wear less (grit_protrusion)")
    # v0.3
    b.add_input("Worn Metallic", F, 1.0, 0.0, 1.0, "FACTOR", "Metallic of the worn layer (0 for rubber / plastic scuffs)")
    for n, t in (("Base Color", C), ("Metallic", F), ("Roughness", F), ("Height", F), ("Edge Mask", F), ("Grime Mask", F),
                 ("Chip Mask", F)):
        b.add_output(n, t)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)

    tc = b.node("ShaderNodeTexCoord")
    obj = sock(tc.outputs, "Object")
    bev = b.node("ShaderNodeBevel", samples=8, inputs={"Radius": I("Edge Width")})
    geo = b.node("ShaderNodeNewGeometry")
    d = b.vmath("DOT_PRODUCT", sock(bev.outputs, "Normal"), sock(geo.outputs, "Normal"))
    bevel_edge = b.map_range(b.sub(1.0, d), 0.0, 0.12)
    band, has_attr = _corner_band(b, "grit_edge_d", I("Wear Width"), I("Size Factor"))
    edge = b.lerp(has_attr, bevel_edge, b.math("MAXIMUM", band, b.mul(bevel_edge, I("Bevel Refine"))))
    edge = b.math("MAXIMUM", edge, b.mul(I("Edge Attribute"), I("Attribute Weight")))
    # position factors
    ao = b.node("ShaderNodeAmbientOcclusion", samples=16, only_local=True, inputs={"Distance": I("Grime Distance")})
    aov = sock(ao.outputs, "AO")
    expo = b.lerp(I("Exposure"), 1.0, b.map_range(aov, 0.35, 0.95))
    nz = b.sep_xyz(sock(geo.outputs, "Normal"))[2]
    upf = b.sub(1.0, b.mul(I("Up Bias"), b.sub(0.5, b.mul(nz, 0.5))))
    gz = b.sep_xyz(sock(tc.outputs, "Generated"))[2]
    hf = b.sub(1.0, b.mul(I("Height Bias"), gz))
    pa = b.node("ShaderNodeAttribute", attribute_type="GEOMETRY", attribute_name="grit_protrusion")
    pv = sock(pa.outputs, "Fac")
    pf = b.lerp(b.math("GREATER_THAN", pv, 0.001), 1.0, b.sub(1.0, b.mul(I("Protrusion"), b.map_range(pv, 0.5, 0.0))))
    edge = b.mul(b.mul(edge, expo), b.mul(b.mul(upf, hf), pf))
    noise = b.node("ShaderNodeTexNoise", inputs={"Vector": obj, "Scale": I("Breakup Scale"), "Detail": 8.0, "Roughness": 0.65})
    nf = sock(noise.outputs, "Fac")
    noise2 = b.node("ShaderNodeTexNoise", inputs={"Vector": obj, "Scale": b.mul(I("Breakup Scale"), 4.0), "Detail": 4.0})
    nf2 = sock(noise2.outputs, "Fac")
    # breakup modulates the edge mask; a sharp threshold makes chips instead of a soft gradient
    ncon = b.add(b.mul(b.sub(nf, 0.5), 3.0), 0.5, clamp=True)
    v = b.sub(edge, b.mul(b.sub(1.0, ncon), I("Breakup")))
    thr = b.sub(1.0, I("Wear"))
    chip = b.map_range(v, thr, b.add(thr, 0.06))
    chip = b.mul(chip, b.math("GREATER_THAN", I("Wear"), 0.001))
    # cavity grime: AO, concave corner band, legacy point attribute
    cband, _ = _corner_band(b, "grit_cav_d", I("Cavity Width"), b.mul(I("Size Factor"), 1.5))
    cav = b.math("MAXIMUM", b.math("MAXIMUM", b.sub(1.0, aov), I("Cavity Attribute")), cband)
    grime = b.mul(b.map_range(b.mul(cav, b.add(0.5, nf2)), 0.15, 0.7), I("Grime"), clamp=True)
    col = b.mix(chip, I("Paint Color"), I("Metal Color"))
    col = b.mix(grime, col, I("Grime Color"))
    rough = b.lerp(chip, I("Paint Roughness"), I("Metal Roughness"))
    rough = b.lerp(grime, rough, 0.85)
    metal = b.mul(b.mul(chip, I("Worn Metallic")), b.sub(1.0, b.mul(grime, 0.7)))
    height = b.mul(b.sub(1.0, chip), 0.5)
    b.link(col, sock(go.inputs, "Base Color"))
    b.link(metal, sock(go.inputs, "Metallic"))
    b.link(rough, sock(go.inputs, "Roughness"))
    b.link(height, sock(go.inputs, "Height"))
    b.link(edge, sock(go.inputs, "Edge Mask"))
    b.link(grime, sock(go.inputs, "Grime Mask"))
    b.link(chip, sock(go.inputs, "Chip Mask"))
    return ng


def panel_2d():
    ng, build = get_group(NG_PANEL_2D, "ShaderNodeTree")
    if not build:
        return ng
    b = Builder(ng)
    ng.description = "Internal: 2D panel lines / rivets / vents pattern (used by Grit Sci-Fi Panels)"
    b.add_input("Vector", V, (0.0, 0.0, 0.0))
    b.add_input("Scale", F, 2.0)
    b.add_input("Line Width", F, 0.012)
    b.add_input("Rivet Density", F, 12.0)
    b.add_input("Rivet Size", F, 0.35)
    b.add_input("Vents", F, 0.3)
    b.add_input("Vent Frequency", F, 18.0)
    for n in ("Lines", "Rivets", "Vents", "Panel ID"):
        b.add_output(n, F)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)
    vec = I("Vector")

    def brick(vector, scale, mortar, width, row, offset=0.5, freq=2):
        n = b.node("ShaderNodeTexBrick", offset=offset, offset_frequency=freq, squash=1.0, squash_frequency=2,
                   inputs={"Vector": vector, "Scale": scale, "Mortar Size": mortar, "Mortar Smooth": 0.0,
                           "Bias": 0.0, "Brick Width": width, "Row Height": row,
                           "Color1": (0, 0, 0, 1), "Color2": (1, 1, 1, 1), "Mortar": (1, 1, 1, 1)})
        return sock(n.outputs, "Fac"), b.to_bw(sock(n.outputs, "Color"))

    lw = I("Line Width")
    a_fac, a_id = brick(vec, I("Scale"), lw, 1.0, 0.5, 0.37)
    a_wide, _ = brick(vec, I("Scale"), b.mul(lw, 5.0), 1.0, 0.5, 0.37)
    a_inset, _ = brick(vec, I("Scale"), b.mul(lw, 14.0), 1.0, 0.5, 0.37)
    x, y, _ = b.sep_xyz(vec)
    swapped = b.comb_xyz(b.add(y, 17.3), x, 0.0)
    b_fac, _ = brick(swapped, b.mul(I("Scale"), 0.7), b.mul(lw, 1.4), 0.6, 0.3, 0.5)
    # secondary lines only inside some panels -> varied panel sizes
    sub_on = b.math("GREATER_THAN", a_id, 0.55)
    lines = b.math("MAXIMUM", a_fac, b.mul(b_fac, sub_on))
    # rivets on a band along the main lines
    band = b.sub(a_wide, a_fac, clamp=True)
    rv = b.vmath("SCALE", vec, scale=b.mul(I("Scale"), I("Rivet Density")))
    rv = b.vmath("SUBTRACT", b.vmath("FRACTION", rv), (0.5, 0.5, 0.0))
    rd = b.vmath("LENGTH", b.vmath("MULTIPLY", rv, (1.0, 1.0, 0.0)))
    rad = b.mul(I("Rivet Size"), 0.5)
    dots = b.map_range(rd, rad, b.mul(rad, 0.55), interp="SMOOTHSTEP")
    rivets = b.mul(dots, b.math("GREATER_THAN", band, 0.5))
    # vents: slotted grilles in a random subset of panels, away from the panel border
    vent_panel = b.math("GREATER_THAN", a_id, b.sub(1.0, I("Vents")))
    inside = b.sub(1.0, a_inset)
    wave = b.node("ShaderNodeTexWave", wave_type="BANDS", bands_direction="Y", wave_profile="SIN",
                  inputs={"Vector": vec, "Scale": b.mul(I("Scale"), I("Vent Frequency")), "Distortion": 0.0, "Detail": 0.0})
    slots = b.map_range(sock(wave.outputs, "Fac"), 0.55, 0.75)
    vents = b.mul(b.mul(vent_panel, inside), slots)
    b.link(lines, sock(go.inputs, "Lines"))
    b.link(rivets, sock(go.inputs, "Rivets"))
    b.link(vents, sock(go.inputs, "Vents"))
    b.link(a_id, sock(go.inputs, "Panel ID"))
    return ng


def scifi_panels():
    inner = panel_2d()
    ng, build = get_group(NG_PANELS, "ShaderNodeTree")
    if not build:
        return ng
    b = Builder(ng)
    ng.description = "Shader-only sci-fi panel lines, rivets and vents with triplanar (box) projection; no UVs needed"
    b.add_input("Scale", F, 2.0, 0.0, 1000.0)
    b.add_input("Line Width", F, 0.012, 0.0, 0.2)
    b.add_input("Line Depth", F, 1.0, 0.0, 1.0, "FACTOR")
    b.add_input("Panel Variation", F, 0.3, 0.0, 1.0, "FACTOR", "Random height offset per panel")
    b.add_input("Rivets", F, 1.0, 0.0, 1.0, "FACTOR")
    b.add_input("Rivet Density", F, 12.0, 1.0, 100.0)
    b.add_input("Rivet Size", F, 0.35, 0.0, 1.0, "FACTOR")
    b.add_input("Vents", F, 0.25, 0.0, 1.0, "FACTOR", "Fraction of panels that get vent slots")
    b.add_input("Vent Frequency", F, 18.0, 1.0, 200.0)
    b.add_input("Seed", F, 0.0)
    b.add_input("Blend", F, 0.2, 0.0, 1.0, "FACTOR", "Triplanar blend softness")
    for n in ("Height", "Lines", "Rivets", "Vents", "Panel ID"):
        b.add_output(n, F)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)
    tc = b.node("ShaderNodeTexCoord")
    p = b.vmath("ADD", sock(tc.outputs, "Object"), b.comb_xyz(b.mul(I("Seed"), 3.17), b.mul(I("Seed"), 1.73), b.mul(I("Seed"), 2.31)))
    px, py, pz = b.sep_xyz(p)
    nx, ny, nz = b.sep_xyz(sock(tc.outputs, "Normal"))
    expo = b.lerp(I("Blend"), 40.0, 2.0)
    w = [b.math("POWER", b.math("ABSOLUTE", c), expo) for c in (nx, ny, nz)]
    tot = b.add(b.add(w[0], w[1]), b.add(w[2], 1e-6))
    w = [b.math("DIVIDE", wi, tot) for wi in w]
    projs = [b.comb_xyz(py, pz), b.comb_xyz(px, pz), b.comb_xyz(px, py)]
    outs = {k: [] for k in ("Lines", "Rivets", "Vents", "Panel ID")}
    for i, vec in enumerate(projs):
        g = b.node("ShaderNodeGroup", loc=(-200, 600 - i * 300))
        g.node_tree = inner
        for k in ("Scale", "Line Width", "Rivet Density", "Rivet Size", "Vents", "Vent Frequency"):
            b.link(I(k), sock(g.inputs, k))
        b.link(vec, sock(g.inputs, "Vector"))
        for k in outs:
            outs[k].append(b.mul(sock(g.outputs, k), w[i]))
    res = {k: b.add(b.add(v[0], v[1]), v[2]) for k, v in outs.items()}
    lines = b.mul(res["Lines"], I("Line Depth"))
    rivets = b.mul(res["Rivets"], I("Rivets"))
    h = b.sub(1.0, lines)
    h = b.sub(h, b.mul(res["Vents"], 0.6))
    h = b.add(h, b.mul(rivets, 0.5))
    h = b.add(h, b.mul(b.sub(res["Panel ID"], 0.5), b.mul(I("Panel Variation"), 0.3)))
    b.link(h, sock(go.inputs, "Height"))
    b.link(lines, sock(go.inputs, "Lines"))
    b.link(rivets, sock(go.inputs, "Rivets"))
    b.link(res["Vents"], sock(go.inputs, "Vents"))
    b.link(res["Panel ID"], sock(go.inputs, "Panel ID"))
    return ng


def fantasy_engrave():
    ng, build = get_group(NG_ENGRAVE, "ShaderNodeTree")
    if not build:
        return ng
    b = Builder(ng)
    ng.description = "Engrave or emboss a pattern from a height mask, with optional metal inlay (gold runes)"
    b.add_input("Pattern", C, (0.0, 0.0, 0.0, 1.0), description="Height mask, white = pattern")
    b.add_input("Emboss", F, 0.0, 0.0, 1.0, "FACTOR", "0 = engraved (carved in), 1 = embossed (raised)")
    b.add_input("Depth", F, 0.6, 0.0, 5.0)
    b.add_input("Threshold", F, 0.5, 0.0, 1.0, "FACTOR")
    b.add_input("Softness", F, 0.25, 0.0, 1.0, "FACTOR")
    b.add_input("Base Color", C, (0.35, 0.33, 0.31, 1.0))
    b.add_input("Base Metallic", F, 1.0, 0.0, 1.0, "FACTOR")
    b.add_input("Base Roughness", F, 0.35, 0.0, 1.0, "FACTOR")
    b.add_input("Inlay Color", C, (1.0, 0.68, 0.22, 1.0))
    b.add_input("Inlay", F, 0.85, 0.0, 1.0, "FACTOR")
    b.add_input("Inlay Roughness", F, 0.18, 0.0, 1.0, "FACTOR")
    for n, t in (("Base Color", C), ("Metallic", F), ("Roughness", F), ("Height", F), ("Mask", F)):
        b.add_output(n, t)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)
    p = b.to_bw(I("Pattern"))
    half = b.mul(I("Softness"), 0.5)
    m = b.map_range(p, b.sub(I("Threshold"), half), b.add(I("Threshold"), b.add(half, 0.001)), interp="SMOOTHSTEP")
    sign = b.sub(b.mul(I("Emboss"), 2.0), 1.0)
    h = b.mul(b.mul(m, I("Depth")), sign)
    inl = b.mul(m, I("Inlay"))
    col = b.mix(inl, I("Base Color"), I("Inlay Color"))
    met = b.lerp(inl, I("Base Metallic"), 1.0)
    rough = b.lerp(inl, I("Base Roughness"), I("Inlay Roughness"))
    b.link(col, sock(go.inputs, "Base Color"))
    b.link(met, sock(go.inputs, "Metallic"))
    b.link(rough, sock(go.inputs, "Roughness"))
    b.link(h, sock(go.inputs, "Height"))
    b.link(m, sock(go.inputs, "Mask"))
    return ng


def build_all():
    from . import weathering, decals
    return ([imperfection_mixer(), edge_wear(), panel_2d(), scifi_panels(), fantasy_engrave()] + weathering.build_all()
            + decals.build_groups())
