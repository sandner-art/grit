# SPDX-License-Identifier: GPL-3.0-or-later
"""Weathering, rust and erosion layer groups (v0.2).

Every layer is a shader node group "Grit Weather <Label>" with one shared interface so layers can be stacked
in any order (see materials.add_weathering):

    in : Base Color, Base Roughness, Base Metallic, Mask, Amount, Scale, Seed, Color, <kind extras>
    out: Color, Roughness, Metallic, Height, Mask

Mask (0..1, default 1) limits where the layer may appear (plug a painted / attribute / image mask), Amount is the
layer strength or coverage, Scale multiplies the object-space noise frequency, Seed offsets the noise. Height
is a signed delta (0 = untouched, positive = raised, negative = recessed) meant to be summed into the material's
"Grit Bump" (materials.add_height). The groups read the optional v0.2 geometry attributes when present
(grit_edge_d / grit_cav_d / grit_face_size from "Grit Edge Distance", grit_streak from "Grit Gravity Streaks", grit_eroded from
"Grit Erode Edges") and fall back to Bevel / AO / noise when they are missing, so every layer also works on a
plain mesh.
"""

import math
import bpy
from .nodeutils import Builder, get_group, sock

C, F, V = "NodeSocketColor", "NodeSocketFloat", "NodeSocketVector"
PREFIX = "Grit Weather "
HAS_RAYCAST = hasattr(bpy.types, "ShaderNodeRaycast")   # Blender 5.1+


# ---------------------------------------------------------------------------------------------
# Shared context / helpers
# ---------------------------------------------------------------------------------------------

class Ctx:
    def __init__(self, b, gi):
        self.b = b
        self.gi = gi
        self._cache = {}

    def I(self, name):
        return sock(self.gi.outputs, name)

    def _once(self, key, fn):
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]

    @property
    def tc(self):
        return self._once("tc", lambda: self.b.node("ShaderNodeTexCoord"))

    @property
    def geo(self):
        return self._once("geo", lambda: self.b.node("ShaderNodeNewGeometry"))

    @property
    def N(self):
        return sock(self.geo.outputs, "Normal")

    @property
    def nz(self):
        return self._once("nz", lambda: self.b.sep_xyz(self.N)[2])

    @property
    def gz(self):
        """0 at the bottom of the object's bounds, 1 at the top."""
        return self._once("gz", lambda: self.b.sep_xyz(sock(self.tc.outputs, "Generated"))[2])

    @property
    def co(self):
        """Object coordinates * Scale + seed offset (noise lookups)."""
        def mk():
            b = self.b
            off = b.vmath("SCALE", (1.37, 2.11, 0.73), None, scale=self.I("Seed"))
            return b.vmath("ADD", b.vmath("SCALE", sock(self.tc.outputs, "Object"), None, scale=self.I("Scale")), off)
        return self._once("co", mk)

    @property
    def vert(self):
        """1 on vertical walls, 0 on floors / ceilings."""
        return self._once("vert", lambda: self.b.map_range(self.b.math("ABSOLUTE", self.nz), 0.5, 0.92, 1.0, 0.0))

    def noise(self, vec=None, scale=4.0, detail=4.0, rough=0.55, stretch=None):
        b = self.b
        vec = self.co if vec is None else vec
        if stretch is not None:
            mp = b.node("ShaderNodeMapping", inputs={"Scale": stretch})
            b.link(vec, mp.inputs[0])
            vec = mp.outputs[0]
        n = b.node("ShaderNodeTexNoise", inputs={"Scale": scale, "Detail": detail, "Roughness": rough})
        b.link(vec, n.inputs[0])
        return sock(n.outputs, "Fac")

    def voronoi(self, scale, feature="F1", vec=None, rand=1.0):
        b = self.b
        v = b.node("ShaderNodeTexVoronoi", feature=feature, inputs={"Scale": scale, "Randomness": rand})
        b.link(self.co if vec is None else vec, v.inputs[0])
        return v

    def attr(self, name):
        a = self.b.node("ShaderNodeAttribute", attribute_type="GEOMETRY", attribute_name=name)
        return sock(a.outputs, "Fac")

    def ao(self, dist=0.15):
        a = self.b.node("ShaderNodeAmbientOcclusion", samples=16, only_local=True, inputs={"Distance": dist})
        return sock(a.outputs, "AO")

    def edge(self, width=0.04):
        """Convex edge band: grit_edge_d when present, else Cycles Bevel."""
        def mk():
            from .shader_groups import _corner_band
            b = self.b
            band, has = _corner_band(b, "grit_edge_d", width, 0.6)
            bv = b.node("ShaderNodeBevel", samples=8, inputs={"Radius": width})
            bev = b.map_range(b.sub(1.0, b.vmath("DOT_PRODUCT", sock(bv.outputs, "Normal"), self.N)), 0.02, 0.12)
            return b.lerp(has, bev, band)
        return self._once(("edge", width), mk)

    def cavity(self, width=0.08, dist=0.15):
        def mk():
            from .shader_groups import _corner_band
            b = self.b
            band, _ = _corner_band(b, "grit_cav_d", width, 0.9)
            return b.math("MAXIMUM", band, b.map_range(self.ao(dist), 0.4, 0.95, 1.0, 0.0))
        return self._once(("cav", width), mk)

    def streak(self):
        """Gravity streak coverage: grit_streak attribute (GN) or a vertical stretched-noise fallback."""
        def mk():
            b = self.b
            s = self.attr("grit_streak")
            has = b.math("GREATER_THAN", s, 1e-4)
            # no GN streaks: sparse vertical noise drips, below upward-facing ledges only via Raycast (5.1+) / AO
            fall = b.map_range(self.noise(scale=1.0, detail=4.0, rough=0.6, stretch=(26.0, 26.0, 1.4)), 0.56, 0.8)
            fall = b.mul(b.mul(fall, self.vert), b.map_range(self.noise(scale=1.5, detail=2.0), 0.35, 0.65))
            streaky = b.map_range(self.noise(scale=1.0, detail=3.0, stretch=(30.0, 30.0, 1.6)), 0.0, 1.0, 0.3, 1.0)
            return b.lerp(has, fall, b.mul(s, streaky))
        return self._once("streak", mk)

    def ramp(self, fac, stops):
        cr = self.b.node("ShaderNodeValToRGB")
        el = cr.color_ramp.elements
        for i, (p, c) in enumerate(stops):
            e = el[i] if i < 2 else el.new(p)
            e.position = p
            e.color = (*c, 1.0)
        self.b.link(fac, cr.inputs[0])
        return cr.outputs[0]

    def thresh(self, v, soft=0.04, lo=0.0, hi=1.0):
        """Coverage threshold driven by Amount over the typical value range [lo, hi] of v:
        Amount 0 -> nothing passes, 0.5 -> roughly half of the range, 1 -> everything."""
        b = self.b
        t = b.sub(hi, b.mul(self.I("Amount"), hi - lo))
        return b.map_range(v, t, b.add(t, soft))


# ---------------------------------------------------------------------------------------------
# Kinds: each returns dict(mask, color, rough, metal, height) for the layer material.
# ---------------------------------------------------------------------------------------------

KINDS = {}


def kind(key, label, color, desc, extras=(), group="Weathering"):
    def deco(fn):
        KINDS[key] = dict(label=label, color=color, desc=desc, extras=extras, fn=fn, group=group)
        return fn
    return deco


@kind("heat", "Heat Tint", (0.55, 0.3, 0.15, 1.0), "Temper colours of heated metal (exhaust, weld) along a heat axis",
      extras=(("Heat Direction", V, (0.0, 0.0, -1.0)), ("Spread", F, 0.6)))
def _heat(c):
    b = c.b
    g = b.vmath("SUBTRACT", sock(c.tc.outputs, "Generated"), (0.5, 0.5, 0.5))
    t = b.add(b.vmath("DOT_PRODUCT", g, b.vmath("NORMALIZE", c.I("Heat Direction"))), 0.5)   # 1 at the hot end
    t = b.add(t, b.mul(b.sub(c.noise(scale=2.5), 0.5), 0.35))
    t = b.map_range(t, b.sub(1.0, c.I("Spread")), 1.0)
    col = c.ramp(t, [(0.0, (0.6, 0.6, 0.62)), (0.25, (0.8, 0.65, 0.3)), (0.45, (0.6, 0.3, 0.14)),
                     (0.62, (0.38, 0.17, 0.45)), (0.8, (0.2, 0.25, 0.58)), (1.0, (0.28, 0.28, 0.3))])
    tint = b.mix(c.I("Amount"), c.I("Color"), col)
    m = b.mul(b.map_range(t, 0.0, 0.15), b.math("MINIMUM", b.mul(c.I("Amount"), 2.0), 1.0))
    return dict(mask=m, color=tint, rough=b.map_range(t, 0, 1, 0.25, 0.45), metal=1.0, height=0.0)


@kind("soot", "Soot & Scorch", (0.02, 0.02, 0.02, 1.0), "Soot around a burn source with a scorched brown rim",
      extras=(("Source", V, (0.0, 0.0, -0.5)), ("Radius", F, 0.8), ("Scorch Color", C, (0.32, 0.18, 0.07, 1.0))))
def _soot(c):
    b = c.b
    d = b.vmath("DISTANCE", sock(c.tc.outputs, "Object"), c.I("Source"))
    s = b.sub(b.map_range(d, 0.0, c.I("Radius"), 1.0, 0.0), b.mul(c.noise(scale=6.0), 0.6))
    s = b.add(s, b.mul(b.sub(c.I("Amount"), 0.5), 0.6))
    soot = b.map_range(s, 0.0, 0.35)
    scorch = b.mul(b.map_range(s, -0.15, 0.05), b.sub(1.0, soot))
    col = b.mix(soot, c.I("Scorch Color"), c.I("Color"))
    m = b.math("MAXIMUM", soot, b.mul(scorch, 0.85))
    return dict(mask=m, color=col, rough=b.map_range(soot, 0, 1, 0.55, 0.95), metal=0.0, height=0.0)


@kind("oil_leak", "Oil Leaks", (0.03, 0.025, 0.012, 1.0), "Dark glossy drips running down from a source height",
      extras=(("Source Height", F, 0.85), ("Run Length", F, 0.6)))
def _oil(c):
    b = c.b
    z = c.gz
    below = b.math("LESS_THAN", z, c.I("Source Height"))
    run = b.map_range(b.sub(c.I("Source Height"), z), 0.0, b.math("MAXIMUM", c.I("Run Length"), 1e-3), 1.0, 0.0)
    drips = b.map_range(c.noise(scale=1.0, detail=3.0, stretch=(28.0, 28.0, 1.2)), b.sub(0.66, b.mul(c.I("Amount"), 0.25)), 0.68)
    leak = b.mul(b.mul(below, run), b.mul(drips, c.vert))
    leak = b.math("MAXIMUM", leak, b.mul(c.streak(), b.mul(c.I("Amount"), 0.8)))
    return dict(mask=leak, color=c.I("Color"), rough=0.06, metal=0.0, height=b.mul(leak, 0.15))


@kind("paint_peel", "Paint Peel", (0.5, 0.5, 0.52, 1.0), "Flaking paint exposing primer and bare metal, more on edges",
      extras=(("Primer Color", C, (0.6, 0.22, 0.12, 1.0)), ("Edge Bias", F, 0.5)))
def _peel(c):
    b = c.b
    n2 = c.noise(scale=5.0, detail=6.0, rough=0.65)
    m = b.add(n2, b.mul(c.edge(0.05), c.I("Edge Bias")))
    t = b.sub(0.95, b.mul(c.I("Amount"), 0.55))
    peel = b.map_range(m, t, b.add(t, 0.02))
    primer = b.map_range(m, b.sub(t, 0.06), b.sub(t, 0.04))
    col = b.mix(peel, c.I("Primer Color"), c.I("Color"))
    h = b.mul(b.add(b.mul(primer, 0.5), b.mul(peel, 0.5)), -0.3)
    return dict(mask=primer, color=col, rough=b.lerp(peel, 0.6, 0.3), metal=peel, height=h)


@kind("scratches", "Directional Scratches", (0.75, 0.75, 0.76, 1.0), "Fine scratches; one direction per patch, rotated by Angle",
      extras=(("Angle", F, 0.0), ("Random Direction", F, 1.0), ("Length", F, 160.0)))
def _scratch(c):
    b = c.b
    vc = c.voronoi(2.2)
    ang = b.add(c.I("Angle"), b.mul(b.mul(b.to_bw(sock(vc.outputs, "Color")), math.pi), c.I("Random Direction")))
    rot = b.node("ShaderNodeVectorRotate", rotation_type="Z_AXIS")
    b.link(c.co, rot.inputs[0])
    b.link(ang, sock(rot.inputs, "Angle"))
    st = b.comb_xyz(2.0, c.I("Length"), 2.0)
    mp = b.node("ShaderNodeMapping")
    b.link(rot.outputs[0], mp.inputs[0])
    b.link(st, sock(mp.inputs, "Scale"))
    lines = b.map_range(c.noise(mp.outputs[0], 1.0, 2.0), 0.58, 0.64)
    dens = b.map_range(c.noise(scale=3.0), b.sub(1.0, c.I("Amount")), b.sub(1.1, c.I("Amount")))
    s = b.mul(lines, dens)
    return dict(mask=s, color=c.I("Color"), rough=0.2, metal=1.0, height=b.mul(s, -0.1))


@kind("salt_water", "Salt & Water Stains", (0.85, 0.85, 0.8, 1.0), "Tide lines and darkened wet bands below a water level",
      extras=(("Water Level", F, 0.35), ("Wet Color", C, (0.12, 0.16, 0.18, 1.0))))
def _salt(c):
    b = c.b
    lvl = b.sub(b.add(c.gz, b.mul(c.noise(scale=3.0), 0.15)), c.I("Water Level"))
    tide = b.math("FRACT", b.mul(lvl, 18.0))
    lines = b.mul(b.map_range(tide, 0.0, 0.12, 1.0, 0.0), b.math("LESS_THAN", lvl, 0.0))
    lines = b.mul(lines, b.math("MINIMUM", b.mul(c.I("Amount"), 2.0), 1.0))
    wet = b.mul(b.map_range(lvl, -0.25, 0.0, 0.7, 0.0), b.math("MINIMUM", b.mul(c.I("Amount"), 1.5), 1.0))
    col = b.mix(lines, c.I("Wet Color"), c.I("Color"))
    m = b.math("MAXIMUM", wet, lines)
    return dict(mask=m, color=col, rough=b.lerp(lines, 0.35, 0.9), metal=0.0, height=b.mul(lines, 0.05))


@kind("uv_fade", "UV Fade", (0.85, 0.82, 0.7, 1.0), "Sun bleaching: faces turned to the sun lose saturation and gloss",
      extras=(("Sun Direction", V, (0.3, -0.2, 0.93)),))
def _fade(c):
    b = c.b
    sun = b.map_range(b.vmath("DOT_PRODUCT", c.N, b.vmath("NORMALIZE", c.I("Sun Direction"))), 0.0, 1.0)
    sun = b.mul(b.mul(sun, c.I("Amount")), b.map_range(c.noise(scale=3.0), 0.2, 0.8, 0.7, 1.0))
    hsv = b.node("ShaderNodeHueSaturation", inputs={"Saturation": 0.35, "Value": 1.25})
    b.link(c.I("Base Color"), sock(hsv.inputs, "Color"))
    col = b.mix(0.35, sock(hsv.outputs, "Color"), c.I("Color"))
    return dict(mask=sun, color=col, rough=0.8, metal=c.I("Base Metallic"), height=0.0)


@kind("dents", "Impact Dents", (0.55, 0.55, 0.56, 1.0), "Round dents with cracked paint at the centre (crack colour = Color)",
      extras=(("Dent Size", F, 0.3),))
def _dents(c):
    b = c.b
    v = c.voronoi(3.5)
    keep = b.math("GREATER_THAN", b.to_bw(sock(v.outputs, "Color")), b.sub(1.0, b.mul(c.I("Amount"), 0.9)))
    d = sock(v.outputs, "Distance")
    r = c.I("Dent Size")
    dent = b.mul(b.math("POWER", b.map_range(d, 0.0, r, 1.0, 0.0), 2.0), keep)
    crack = b.mul(b.mul(b.map_range(d, b.mul(r, 0.25), b.mul(r, 0.4), 1.0, 0.0), keep),
                  b.map_range(c.noise(scale=30.0), 0.5, 0.55))
    col = b.mix(crack, b.mix(b.mul(dent, 0.5), c.I("Base Color"), (0.05, 0.05, 0.05, 1.0)), c.I("Color"))
    m = b.math("MAXIMUM", b.mul(dent, 0.6), crack)
    return dict(mask=m, color=col, rough=c.I("Base Roughness"), metal=crack, height=b.mul(dent, -6.0))


# ---- rust ---------------------------------------------------------------------------------------
RUST_STOPS = [(0.0, (0.035, 0.016, 0.008)), (0.3, (0.1, 0.035, 0.012)), (0.6, (0.2, 0.065, 0.02)), (0.85, (0.32, 0.12, 0.035)),
              (1.0, (0.42, 0.2, 0.07))]


def _rust_look(c, m):
    b = c.b
    tone = b.add(b.mul(c.noise(scale=14.0, detail=6.0, rough=0.7), 0.7), b.mul(c.noise(scale=3.0, detail=3.0), 0.3))
    tone = b.map_range(tone, 0.3, 0.75)
    ramp = c.ramp(tone, RUST_STOPS)
    # Color tints the ramp (default Color = neutral tint for the ramp's own browns)
    col = b.mix(0.5, ramp, b.mix(1.0, ramp, c.I("Color"), blend="MULTIPLY"))
    col = b.mix(0.5, ramp, col)
    flake = b.sub(c.noise(scale=60.0, detail=2.0), 0.5)
    return dict(mask=m, color=col, rough=b.add(0.82, b.mul(flake, 0.2)), metal=0.0,
                height=b.mul(m, b.add(0.08, b.mul(flake, 0.25))))


@kind("rust_blotch", "Rust Blotches", (1.0, 0.85, 0.75, 1.0), "Surface rust patches with bubbled edges", group="Rust")
def _rust_blotch(c):
    b = c.b
    n = b.add(c.noise(scale=2.5, detail=8.0, rough=0.6), b.mul(c.edge(0.04), 0.25))
    n = b.add(n, b.mul(c.cavity(), 0.25))
    return _rust_look(c, c.thresh(n, 0.05, 0.35, 0.85))


@kind("rust_streak", "Rust Streaks", (1.0, 0.8, 0.7, 1.0), "Rust running down from edges/sources (uses grit_streak when present)",
      group="Rust")
def _rust_streak(c):
    b = c.b
    s = b.mul(c.streak(), b.map_range(c.noise(scale=1.0, detail=2.0, stretch=(40.0, 40.0, 2.0)), 0.3, 0.7, 0.4, 1.0))
    s = b.math("MAXIMUM", s, b.mul(c.edge(0.03), 0.3))
    return _rust_look(c, c.thresh(s, 0.1, 0.0, 0.6))


@kind("rust_cavity", "Cavity Rust", (0.85, 0.7, 0.6, 1.0), "Rust gathering in cavities, seams and concave corners",
      extras=(("Cavity Width", F, 0.08),), group="Rust")
def _rust_cav(c):
    b = c.b
    from .shader_groups import _corner_band
    band, _ = _corner_band(b, "grit_cav_d", c.I("Cavity Width"), 0.9)
    cav = b.math("MAXIMUM", band, b.map_range(c.ao(0.2), 0.35, 0.95, 1.0, 0.0))
    v = b.mul(cav, b.add(0.5, c.noise(scale=8.0, detail=6.0)))
    return _rust_look(c, c.thresh(v, 0.08, 0.0, 1.0))


# ---- erosion ------------------------------------------------------------------------------------
@kind("wind_sand", "Wind / Sand Blast", (0.62, 0.58, 0.47, 1.0), "Faces and edges turned into the wind are sanded matte, paint stripped",
      extras=(("Wind Direction", V, (0.35, -0.9, 0.25)), ("Bare Color", C, (0.55, 0.53, 0.5, 1.0))), group="Erosion")
def _wind(c):
    b = c.b
    lead = b.map_range(b.vmath("DOT_PRODUCT", c.N, b.vmath("NORMALIZE", c.I("Wind Direction"))), 0.1, 0.9)
    pits = c.noise(scale=90.0, detail=2.0)
    blast = b.add(b.mul(lead, 0.45), b.mul(c.edge(0.05), b.add(0.2, b.mul(lead, 0.6))))
    m = b.add(b.sub(blast, b.mul(c.noise(scale=2.0, stretch=(3.0, 3.0, 14.0)), 0.55)), b.mul(pits, 0.25))
    t = b.sub(0.75, b.mul(c.I("Amount"), 0.6))
    worn = b.map_range(m, b.add(t, 0.26), b.add(t, 0.32))
    prim = b.map_range(m, t, b.add(t, 0.06))
    col = b.mix(worn, c.I("Color"), c.I("Bare Color"))
    return dict(mask=prim, color=col, rough=b.lerp(lead, 0.6, 0.88), metal=b.mul(worn, 0.8),
                height=b.mul(b.mul(b.sub(pits, 0.5), lead), 0.3))


@kind("acid_pitting", "Acid / Chemical Pitting", (0.55, 0.6, 0.25, 1.0), "Corrosion pits with discoloured halos",
      extras=(("Pit Color", C, (0.12, 0.1, 0.06, 1.0)), ("Pit Scale", F, 18.0)), group="Erosion")
def _acid(c):
    b = c.b
    v = c.voronoi(c.I("Pit Scale"))
    dens = b.map_range(c.noise(scale=2.0), b.sub(0.8, c.I("Amount")), b.sub(1.0, c.I("Amount")))
    rr = b.mul(b.to_bw(sock(v.outputs, "Color")), b.mul(dens, 0.45))
    dd = b.sub(sock(v.outputs, "Distance"), rr)
    pit = b.mul(b.map_range(dd, 0.0, 0.03, 1.0, 0.0), dens)
    halo = b.mul(b.map_range(dd, 0.0, 0.18, 1.0, 0.0), dens)
    col = b.mix(pit, c.I("Color"), c.I("Pit Color"))
    return dict(mask=halo, color=col, rough=b.lerp(pit, 0.8, 0.95), metal=b.mul(c.I("Base Metallic"), b.sub(1.0, halo)),
                height=b.mul(pit, -1.0))


@kind("water_runnels", "Water Runnels", (0.07, 0.065, 0.06, 1.0), "Dark wet channels carved down vertical faces", group="Erosion")
def _runnels(c):
    b = c.b
    ch = c.noise(scale=1.0, detail=4.0, stretch=(14.0, 14.0, 1.0))
    run = b.mul(b.map_range(ch, b.sub(0.72, b.mul(c.I("Amount"), 0.25)), 0.72), c.vert)
    run = b.math("MAXIMUM", run, b.mul(c.streak(), b.mul(c.I("Amount"), 0.5)))
    return dict(mask=b.mul(run, 0.85), color=c.I("Color"), rough=0.35, metal=0.0, height=b.mul(run, -0.4))


@kind("stone_erosion", "Stone Erosion", (0.72, 0.68, 0.6, 1.0), "Weathered stone: worn bright edges (grit_eroded / edges), "
      "pitting, moss on upward ledges (fantasy ruins)", extras=(("Moss", F, 0.4), ("Moss Color", C, (0.18, 0.3, 0.08, 1.0))),
      group="Erosion")
def _stone(c):
    b = c.b
    er = c.attr("grit_eroded")
    wornedge = b.math("MAXIMUM", er, b.mul(c.edge(0.06), 0.8))
    pits = c.noise(scale=25.0, detail=3.0)
    worn = b.mul(b.map_range(b.add(wornedge, b.mul(pits, 0.3)), 0.25, 0.6), c.I("Amount"))
    moss = b.mul(b.math("GREATER_THAN", c.nz, 0.55),
                 b.map_range(b.add(c.noise(scale=8.0), b.mul(c.cavity(), 0.4)), b.sub(1.05, c.I("Moss")), b.sub(1.2, c.I("Moss"))))
    col = b.mix(moss, c.I("Color"), c.I("Moss Color"))
    m = b.math("MAXIMUM", worn, moss)
    return dict(mask=m, color=col, rough=b.lerp(moss, 0.85, 0.95), metal=0.0,
                height=b.add(b.mul(b.sub(pits, 0.5), b.mul(c.I("Amount"), 0.6)), b.mul(moss, 0.2)))


# ---- grime --------------------------------------------------------------------------------------
@kind("gravity_grime", "Gravity Grime", (0.05, 0.04, 0.03, 1.0), "Dirt streaks running down from ledges (grit_streak) "
      "plus pooling on upward ledges against walls; Raycast refine on Blender 5.1+ (Cycles)",
      extras=(("Pooling", F, 0.6), ("Raycast", F, 0.0), ("Ray Length", F, 0.6)), group="Grime")
def _ggrime(c):
    b = c.b
    s = c.streak()
    if HAS_RAYCAST:
        p = b.vmath("ADD", sock(c.geo.outputs, "Position"), b.vmath("SCALE", c.N, None, scale=0.004))
        rc = b.node("ShaderNodeRaycast")
        b.link(p, sock(rc.inputs, "Position"))
        b.link(b.comb_xyz(0.0, 0.0, 1.0), sock(rc.inputs, "Direction"))  # must be linked (default ignored)
        b.link(c.I("Ray Length"), sock(rc.inputs, "Length"))
        hit = b.mul(sock(rc.outputs, "Is Hit"),
                    b.map_range(sock(rc.outputs, "Hit Distance"), 0.0, c.I("Ray Length"), 1.0, 0.0))
        s = b.math("MAXIMUM", s, b.mul(b.mul(hit, c.vert), c.I("Raycast")))
    up = b.map_range(c.nz, 0.6, 0.9)
    pool = b.mul(b.mul(up, b.map_range(c.ao(0.25), 0.55, 0.95, 1.0, 0.0)), c.I("Pooling"))
    pool = b.mul(pool, b.add(0.4, c.noise(scale=6.0)))
    g = b.math("MAXIMUM", s, pool)
    m = b.mul(b.map_range(g, 0.05, 0.6), b.math("MINIMUM", b.mul(c.I("Amount"), 1.6), 1.0))
    return dict(mask=m, color=c.I("Color"), rough=0.85, metal=0.0, height=b.mul(pool, 0.05))


@kind("dust", "Dust", (0.55, 0.52, 0.46, 1.0), "Dust settled on upward faces and in corners", group="Grime")
def _dust(c):
    b = c.b
    up = b.map_range(c.nz, 0.2, 0.9)
    d = b.add(b.mul(up, b.add(0.4, b.mul(c.noise(scale=12.0, detail=5.0), 0.8))), b.mul(c.cavity(), 0.3))
    m = c.thresh(b.mul(d, 0.8), 0.25, 0.0, 1.0)
    return dict(mask=b.mul(m, 0.9), color=c.I("Color"), rough=0.95, metal=0.0, height=0.0)


# ---- panels (reads the Grit Panel Cells attributes) ----------------------------------------------
@kind("panel_cells", "Panel Cells", (0.08, 0.08, 0.08, 1.0), "Seam lines and per-panel tint/roughness variation from the "
      "'Grit Panel Cells' attributes (grit_seam_d, pdl_panel_id); no effect without them",
      extras=(("Seam Width", F, 0.004), ("Tint Variation", F, 0.08), ("Rough Variation", F, 0.1)), group="Panels")
def _panels(c):
    b = c.b
    seam_d = c.attr("grit_seam_d")
    pid = c.attr("pdl_panel_id")
    has = b.math("GREATER_THAN", b.add(seam_d, pid), 1e-6)
    seam = b.mul(b.map_range(seam_d, 0.0, c.I("Seam Width"), 1.0, 0.0), has)
    wn = b.node("ShaderNodeTexWhiteNoise", noise_dimensions="1D")
    b.link(b.add(pid, b.mul(c.I("Seed"), 0.618)), sock(wn.inputs, "W"))
    rnd = b.sub(sock(wn.outputs, "Value"), 0.5)
    hsv = b.node("ShaderNodeHueSaturation")
    b.link(c.I("Base Color"), sock(hsv.inputs, "Color"))
    b.link(b.add(1.0, b.mul(b.mul(rnd, c.I("Tint Variation")), 4.0)), sock(hsv.inputs, "Value"))
    tinted = b.mix(has, c.I("Base Color"), sock(hsv.outputs, "Color"))
    col = b.mix(b.mul(seam, c.I("Amount")), tinted, c.I("Color"))
    rough = b.add(c.I("Base Roughness"), b.mul(b.mul(rnd, c.I("Rough Variation")), has))
    return dict(mask=1.0, color=col, rough=b.lerp(seam, rough, 0.8), metal=c.I("Base Metallic"),
                height=b.mul(seam, b.mul(c.I("Amount"), -0.6)))


# ---------------------------------------------------------------------------------------------
# Group construction
# ---------------------------------------------------------------------------------------------

def group_name(key):
    return PREFIX + KINDS[key]["label"]


def weather_group(key):
    spec = KINDS[key]
    ng, build = get_group(group_name(key), "ShaderNodeTree")
    if not build:
        return ng
    b = Builder(ng)
    ng.description = spec["desc"]
    ng["grit_weather_kind"] = key
    b.add_input("Base Color", C, (0.5, 0.5, 0.5, 1.0))
    b.add_input("Base Roughness", F, 0.5, 0.0, 1.0, "FACTOR")
    b.add_input("Base Metallic", F, 0.0, 0.0, 1.0, "FACTOR")
    b.add_input("Mask", F, 1.0, 0.0, 1.0, "FACTOR", "Where this layer may appear")
    b.add_input("Amount", F, 0.5, 0.0, 1.0, "FACTOR")
    b.add_input("Scale", F, 1.0, 0.0, 100.0, description="Noise frequency multiplier (object space)")
    b.add_input("Seed", F, 0.0, 0.0, 1000.0)
    b.add_input("Color", C, spec["color"])
    for name, t, default in spec["extras"]:
        b.add_input(name, t, default)
    for n, t in (("Color", C), ("Roughness", F), ("Metallic", F), ("Height", F), ("Mask", F)):
        b.add_output(n, t)
    gi, go = b.io()
    c = Ctx(b, gi)
    r = spec["fn"](c)
    m = b.math("MULTIPLY", r["mask"], c.I("Mask"), clamp=True) if not isinstance(r["mask"], (int, float)) \
        else b.math("MULTIPLY", c.I("Mask"), float(r["mask"]), clamp=True)
    b.link(b.mix(m, c.I("Base Color"), r["color"]), sock(go.inputs, "Color"))
    b.link(b.lerp(m, c.I("Base Roughness"), r["rough"]), sock(go.inputs, "Roughness"))
    b.link(b.lerp(m, c.I("Base Metallic"), r["metal"]), sock(go.inputs, "Metallic"))
    h = r["height"]
    b.link(b.mul(h, c.I("Mask")) if not isinstance(h, (int, float)) else b.mul(c.I("Mask"), float(h)),
           sock(go.inputs, "Height"))
    b.link(m, sock(go.inputs, "Mask"))
    return ng


_ITEMS = []


def kind_items(_self=None, _context=None):
    # cached: Blender keeps raw pointers to dynamic enum strings
    if not _ITEMS:
        _ITEMS.extend((k, f"{v['group']}: {v['label']}", v["desc"]) for k, v in KINDS.items())
    return _ITEMS


def build_all():
    return [weather_group(k) for k in KINDS]
