# SPDX-License-Identifier: GPL-3.0-or-later
"""Grit v0.2 Geometry Nodes groups: per-corner edge distance (scale-aware edge wear on any density),
gravity streak sources, geometric edge erosion, conforming pipe runs with trim-sheet UVs, and UV-grid panel cells.

The corner-distance encoding is the one of the PDL texture spec v0.6 (pdl_edge_d): a COLOR corner attribute
holding 1 + distance to up to four weighted edges of the face (one per channel, divided by the edge weight).
Distance to a straight edge is affine across a planar face, so the shader recovers exact per-pixel edge bands
(min of the channels) on low-poly meshes without subdividing.
"""

import math
import bpy
from .nodeutils import Builder, get_group, sock, set_mode
from . import geo_groups as gg

DEBUG = False
F, I_, V, B, G = "NodeSocketFloat", "NodeSocketInt", "NodeSocketVector", "NodeSocketBool", "NodeSocketGeometry"


def _store(b, geo, name, value, dtype="FLOAT", domain="POINT"):
    pref = {"FLOAT": "VALUE", "INT": "INT", "FLOAT_COLOR": "RGBA", "FLOAT2": "VECTOR", "FLOAT_VECTOR": "VECTOR",
            "BOOLEAN": "BOOLEAN"}[dtype]
    st = b.node("GeometryNodeStoreNamedAttribute", data_type=dtype, domain=domain, inputs={"Name": name})
    b.link(geo, st.inputs[0])
    b.set(sock(st.inputs, "Value", prefer=pref), value)
    return st.outputs[0]


def _named(b, name, dtype="FLOAT"):
    n = b.node("GeometryNodeInputNamedAttribute", data_type=dtype, inputs={"Name": name})
    pref = {"FLOAT": "VALUE", "INT": "INT", "BOOLEAN": "BOOLEAN", "FLOAT_VECTOR": "VECTOR", "FLOAT2": "VECTOR",
            "FLOAT_COLOR": "RGBA"}.get(dtype)
    return sock(n.outputs, "Attribute", prefer=pref), sock(n.outputs, "Exists")


def _pos(b):
    return sock(b.node("GeometryNodeInputPosition").outputs, "Position")


def _normal(b):
    return sock(b.node("GeometryNodeInputNormal").outputs, "Normal")


def _index(b):
    return sock(b.node("GeometryNodeInputIndex").outputs, "Index")


def _random(b, dtype, seed, ident=None, **vals):
    n = b.node("FunctionNodeRandomValue", data_type=dtype)
    pref = {"FLOAT": "VALUE", "INT": "INT", "BOOLEAN": None, "FLOAT_VECTOR": "VECTOR"}[dtype]
    for k, v in vals.items():
        b.set(sock(n.inputs, k, prefer=pref), v)
    b.set(sock(n.inputs, "Seed"), seed)
    if ident is not None:
        b.set(sock(n.inputs, "ID"), ident)
    return [s for s in n.outputs if getattr(s, "enabled", True) and not getattr(s, "is_unavailable", False)][0]


def corner_distance(b, geo, w_edge, name):
    """Store `name` (CORNER FLOAT_COLOR): per channel 1 + distance from the corner to one of the face's four
    highest-weight edge lines, divided by that weight (weight 0 -> 1001, i.e. 'far')."""
    ev = b.node("GeometryNodeInputMeshEdgeVertices")
    p1, p2 = sock(ev.outputs, "Position 1"), sock(ev.outputs, "Position 2")
    pos = _pos(b)
    face = sock(b.node("GeometryNodeFaceOfCorner").outputs, "Face Index")

    def se(value, index, vec):
        n = b.node("GeometryNodeSampleIndex", data_type="FLOAT_VECTOR" if vec else "FLOAT", domain="EDGE")
        b.link(geo, n.inputs[0])
        b.link(value, sock(n.inputs, "Value", prefer="VECTOR" if vec else "VALUE"))
        b.link(index, sock(n.inputs, "Index"))
        return sock(n.outputs, "Value", prefer="VECTOR" if vec else "VALUE")

    nxt = sock(b.node("GeometryNodeEdgesOfCorner", inputs={"Corner Index": _index(b)}).outputs, "Next Edge Index")
    wc = b.mul(se(w_edge, nxt, False), -1.0)  # Corners of Face sorts ascending: most convex first
    ch = []
    for k in range(4):
        c = sock(b.node("GeometryNodeCornersOfFace", inputs={"Face Index": face, "Weights": wc, "Sort Index": k}).outputs,
                 "Corner Index")
        e = sock(b.node("GeometryNodeEdgesOfCorner", inputs={"Corner Index": c}).outputs, "Next Edge Index")
        a, bb, w = se(p1, e, True), se(p2, e, True), se(w_edge, e, False)
        ab = b.vmath("SUBTRACT", bb, a)
        d = b.math("DIVIDE", b.vmath("LENGTH", b.vmath("CROSS_PRODUCT", b.vmath("SUBTRACT", pos, a), ab)),
                   b.math("MAXIMUM", b.vmath("LENGTH", ab), 1e-7))
        ch.append(b.add(b.math("MINIMUM", b.math("DIVIDE", d, b.math("MAXIMUM", w, 1e-3)), 1000.0), 1.0))
    cc = b.node("FunctionNodeCombineColor")
    for i, x in enumerate(ch):
        b.link(x, cc.inputs[i])
    return _store(b, geo, name, cc.outputs[0], "FLOAT_COLOR", "CORNER")


# ------------------------------------------------------------------------------------------------
# Edge distance (default edge-wear source in v0.2)
# ------------------------------------------------------------------------------------------------

def edge_distance():
    ng, build = get_group(gg.NG_EDGE_DIST, "GeometryNodeTree")
    if not build:
        return ng
    gg._modifier(ng)
    b = Builder(ng)
    ng.description = ("Per-corner distance to convex / concave edges (grit_edge_d, grit_cav_d), face size (grit_face_size) "
                      "and protrusion (grit_protrusion). Exact per-pixel edge bands on any mesh density; the "
                      "Edge Wear layer reads them automatically. Put it after modifiers that change topology")
    b.add_input("Geometry", G)
    b.add_input("Convex Min Angle", F, math.radians(12), 0.0, math.pi, "ANGLE", "Edges below this get no wear")
    b.add_input("Convex Max Angle", F, math.radians(35), 0.0, math.pi, "ANGLE", "Edges above this get full wear (a 3-segment 90 deg bevel has 30 deg steps)")
    b.add_input("Concave Min Angle", F, math.radians(12), 0.0, math.pi, "ANGLE")
    b.add_input("Concave Max Angle", F, math.radians(45), 0.0, math.pi, "ANGLE")
    b.add_input("Convex Weight", F, 1.0, 0.0, 1.0, "FACTOR")
    b.add_input("Concave Weight", F, 1.0, 0.0, 1.0, "FACTOR")
    b.add_input("Sharp Weight", F, 0.0, 0.0, 1.0, "FACTOR", "Edges marked Sharp count as full edges")
    b.add_input("Bevel Weight", F, 1.0, 0.0, 1.0, "FACTOR", "Scale of the edge Bevel Weight attribute")
    b.add_input("Boundary Weight", F, 0.5, 0.0, 1.0, "FACTOR", "Open borders (holes, cut-outs)")
    b.add_input("Bevel Reach", F, 0.04, 0.0, 10.0, "DISTANCE",
                "Convex edges also measure the surface turn within this distance, so a bevelled or rounded corner "
                "(many small steps) counts as one full edge while cylinder facets do not. 0 = local angle only")
    b.add_input("Protrusion Blur", I_, 8, 0, 100, description="Neighbourhood size for grit_protrusion")
    b.add_input("Protrusion Scale", F, 0.1, 0.0001, 100.0, "DISTANCE")
    b.add_input("Material Border Weight", F, 0.0, 0.0, 1.0, "FACTOR",
                "Edges between faces with different materials count as edges (paint chips along a stripe border)")
    b.add_output("Geometry", G)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)
    mesh = I("Geometry")
    signed = sock(b.node("GeometryNodeInputMeshEdgeAngle").outputs, "Signed Angle")
    sharp, _ = _named(b, "sharp_edge", "BOOLEAN")
    bevw, _ = _named(b, "bevel_weight_edge", "FLOAT")
    nb = sock(b.node("GeometryNodeInputMeshEdgeNeighbors").outputs, "Face Count")
    boundary = b.mul(b.math("LESS_THAN", nb, 1.5), I("Boundary Weight"))
    marked = b.math("MAXIMUM", b.mul(sharp, I("Sharp Weight")), b.mul(bevw, I("Bevel Weight")))
    # v0.3 material border: the material index of the faces around an edge (or point) varies <=> E[i^2] - E[i]^2 > 0
    # (face -> edge / point interpolation averages the adjacent faces)
    mi = sock(b.node("GeometryNodeInputMaterialIndex").outputs, "Material Index")
    fm1 = b.node("GeometryNodeFieldOnDomain", data_type="FLOAT", domain="FACE")
    b.link(mi, fm1.inputs[0])
    fm2 = b.node("GeometryNodeFieldOnDomain", data_type="FLOAT", domain="FACE")
    b.link(b.mul(mi, mi), fm2.inputs[0])
    mat_border = b.math("GREATER_THAN", b.sub(fm2.outputs[0], b.mul(fm1.outputs[0], fm1.outputs[0])), 1e-3)
    marked = b.math("MAXIMUM", marked, b.mul(mat_border, I("Material Border Weight")))
    pos_side = b.math("GREATER_THAN", signed, -1e-4)
    # macro angle: surface turn across the edge within Bevel Reach (probe both sides, slightly below the edge)
    evp = b.node("GeometryNodeInputMeshEdgeVertices")
    q1, q2 = sock(evp.outputs, "Position 1"), sock(evp.outputs, "Position 2")
    en = b.vmath("NORMALIZE", _normal(b))
    tdir = b.vmath("NORMALIZE", b.vmath("SUBTRACT", q2, q1))
    sdir = b.vmath("NORMALIZE", b.vmath("CROSS_PRODUCT", tdir, en))
    mid = b.vmath("SCALE", b.vmath("ADD", q1, q2), None, scale=0.5)
    reach = I("Bevel Reach")
    down = b.vmath("SCALE", en, None, scale=b.mul(reach, -0.5))
    fn = b.node("GeometryNodeFieldOnDomain", data_type="FLOAT_VECTOR", domain="FACE")
    b.link(_normal(b), fn.inputs[0])
    probes = []
    for sign in (1.0, -1.0):
        pp = b.vmath("ADD", b.vmath("ADD", mid, b.vmath("SCALE", sdir, None, scale=b.mul(reach, sign))), down)
        ns = b.node("GeometryNodeSampleNearestSurface", data_type="FLOAT_VECTOR")
        b.link(mesh, ns.inputs[0])
        b.link(fn.outputs[0], sock(ns.inputs, "Value", prefer="VECTOR"))
        b.link(pp, sock(ns.inputs, "Sample Position"))
        probes.append(b.vmath("NORMALIZE", sock(ns.outputs, "Value", prefer="VECTOR")))
    cosm = b.math("MINIMUM", b.math("MAXIMUM", b.vmath("DOT_PRODUCT", probes[0], probes[1]), -1.0), 1.0)
    macro = b.math("ARCCOSINE", cosm)
    use_macro = b.mul(b.math("GREATER_THAN", signed, math.radians(1.0)), b.math("GREATER_THAN", reach, 0.0))
    cvx_angle = b.lerp(use_macro, signed, b.math("MAXIMUM", signed, macro))
    w_cvx = b.mul(b.map_range(cvx_angle, I("Convex Min Angle"), I("Convex Max Angle")), I("Convex Weight"))
    w_cvx = b.math("MAXIMUM", b.math("MAXIMUM", w_cvx, b.mul(marked, pos_side)), boundary)
    w_ccv = b.mul(b.map_range(b.mul(signed, -1.0), I("Concave Min Angle"), I("Concave Max Angle")), I("Concave Weight"))
    w_ccv = b.math("MAXIMUM", w_ccv, b.mul(marked, b.sub(1.0, pos_side)))
    # face size = 2 * area / perimeter
    ev = b.node("GeometryNodeInputMeshEdgeVertices")
    elen = b.vmath("LENGTH", b.vmath("SUBTRACT", sock(ev.outputs, "Position 2"), sock(ev.outputs, "Position 1")))
    nxt = sock(b.node("GeometryNodeEdgesOfCorner", inputs={"Corner Index": _index(b)}).outputs, "Next Edge Index")
    si = b.node("GeometryNodeSampleIndex", data_type="FLOAT", domain="EDGE")
    b.link(mesh, si.inputs[0]); b.link(elen, sock(si.inputs, "Value", prefer="VALUE")); b.link(nxt, sock(si.inputs, "Index"))
    face = sock(b.node("GeometryNodeFaceOfCorner").outputs, "Face Index")
    acc = b.node("GeometryNodeAccumulateField", data_type="FLOAT", domain="CORNER")
    b.link(sock(si.outputs, "Value", prefer="VALUE"), sock(acc.inputs, "Value", prefer="VALUE"))
    b.link(face, sock(acc.inputs, "Group ID", prefer="INT"))
    perf = b.node("GeometryNodeFieldOnDomain", data_type="FLOAT", domain="FACE")
    b.link(sock(acc.outputs, "Total", prefer="VALUE"), perf.inputs[0])
    area = sock(b.node("GeometryNodeInputMeshFaceArea").outputs, "Area")
    size = b.math("DIVIDE", b.mul(area, 2.0), b.math("MAXIMUM", perf.outputs[0], 1e-7))
    geo = corner_distance(b, mesh, w_cvx, gg.EDGE_D_ATTR)
    # bevel strips: thin, elongated faces between weighted convex edges are entirely "edge" (distance 0),
    # otherwise each bevel segment gets its own band and the bevel looks striped
    wsum_si = b.node("GeometryNodeSampleIndex", data_type="FLOAT", domain="EDGE")
    b.link(mesh, wsum_si.inputs[0]); b.link(w_cvx, sock(wsum_si.inputs, "Value", prefer="VALUE")); b.link(nxt, sock(wsum_si.inputs, "Index"))
    wacc = b.node("GeometryNodeAccumulateField", data_type="FLOAT", domain="CORNER")
    b.link(sock(wsum_si.outputs, "Value", prefer="VALUE"), sock(wacc.inputs, "Value", prefer="VALUE"))
    b.link(face, sock(wacc.inputs, "Group ID", prefer="INT"))
    wf = b.node("GeometryNodeFieldOnDomain", data_type="FLOAT", domain="FACE")
    b.link(sock(wacc.outputs, "Total", prefer="VALUE"), wf.inputs[0])
    perim = perf.outputs[0]
    elong = b.math("GREATER_THAN", b.math("DIVIDE", b.mul(perim, perim), b.math("MAXIMUM", area, 1e-12)), 24.0)
    narrow = b.math("LESS_THAN", size, I("Bevel Reach"))
    strip = b.mul(b.mul(elong, narrow), b.math("GREATER_THAN", wf.outputs[0], 1.5))
    cur, _ = _named(b, gg.EDGE_D_ATTR, "FLOAT_COLOR")
    sw = b.node("GeometryNodeSwitch", input_type="RGBA")
    b.link(b.math("GREATER_THAN", strip, 0.5), sock(sw.inputs, "Switch"))
    b.link(cur, sock(sw.inputs, "False", prefer="RGBA"))
    b.set(sock(sw.inputs, "True", prefer="RGBA"), (1.0, 1.0, 1.0, 1.0))
    geo = _store(b, geo, gg.EDGE_D_ATTR, sw.outputs[0], "FLOAT_COLOR", "CORNER")
    geo = corner_distance(b, geo, w_ccv, gg.CAV_D_ATTR)
    geo = _store(b, geo, gg.FACE_SIZE_ATTR, size, "FLOAT", "FACE")
    # protrusion: offset from the blurred neighbourhood along the normal
    blur = b.node("GeometryNodeBlurAttribute", data_type="FLOAT_VECTOR")
    b.link(_pos(b), sock(blur.inputs, "Value", prefer="VECTOR"))
    b.link(I("Protrusion Blur"), sock(blur.inputs, "Iterations"))
    off = b.vmath("DOT_PRODUCT", b.vmath("SUBTRACT", _pos(b), sock(blur.outputs, "Value", prefer="VECTOR")), _normal(b))
    prot = b.map_range(off, b.mul(I("Protrusion Scale"), -1.0), I("Protrusion Scale"), 0.02, 1.0)
    geo = _store(b, geo, gg.PROTRUSION_ATTR, prot, "FLOAT", "POINT")
    geo = _store(b, geo, gg.MAT_BORDER_ATTR, mat_border, "FLOAT", "POINT")
    b.link(geo, sock(go.inputs, "Geometry"))
    return ng


# ------------------------------------------------------------------------------------------------
# Gravity streaks
# ------------------------------------------------------------------------------------------------

def gravity_streaks():
    ng, build = get_group(gg.NG_STREAKS, "GeometryNodeTree")
    if not build:
        return ng
    gg._modifier(ng)
    b = Builder(ng)
    ng.description = ("Gravity streak sources: sharp edges and downward faces (greeble undersides, ledges) emit "
                      "streaks that run down the walls below them. Stores grit_streak (0..1) and pdl_src_dist on points; "
                      "the Gravity Grime / Rust Streaks layers read them. Subdivides for point density")
    b.add_input("Geometry", G)
    b.add_input("Subdivide", I_, 2, 0, 6, description="Point density for the streak attribute (simple subdivision)")
    b.add_input("Source Angle", F, 0.4, 0.0, math.pi, "ANGLE", "Edges sharper than this emit streaks")
    b.add_input("Downward Sources", F, 1.0, 0.0, 1.0, "FACTOR", "Faces looking down (undersides) emit streaks")
    b.add_input("Source Spacing", F, 0.03, 0.001, 10.0, "DISTANCE")
    b.add_input("Streak Length", F, 0.5, 0.001, 100.0, "DISTANCE")
    b.add_input("Streak Width", F, 0.05, 0.0001, 10.0, "DISTANCE")
    b.add_input("Anisotropy", F, 0.12, 0.01, 1.0, "FACTOR", "Vertical squash of the nearest-source search")
    b.add_input("Seed", I_, 0)
    b.add_input("Keep Shading", "NodeSocketBool", True, description=gg.KEEP_SHADING_TIP)
    b.add_output("Geometry", G)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)
    mesh = I("Geometry")
    ua = sock(b.node("GeometryNodeInputMeshEdgeAngle").outputs, "Unsigned Angle")
    sep = b.node("GeometryNodeSeparateGeometry", domain="EDGE")
    b.link(mesh, sep.inputs[0]); b.link(b.math("GREATER_THAN", ua, I("Source Angle")), sock(sep.inputs, "Selection"))
    m2c = b.node("GeometryNodeMeshToCurve"); b.link(sock(sep.outputs, "Selection"), m2c.inputs[0])
    c2p = b.node("GeometryNodeCurveToPoints", mode="LENGTH"); b.link(m2c.outputs[0], c2p.inputs[0])
    b.link(I("Source Spacing"), sock(c2p.inputs, "Length"))
    nz = b.sep_xyz(_normal(b))[2]
    m2p = b.node("GeometryNodeMeshToPoints", mode="FACES"); b.link(mesh, m2p.inputs[0])
    b.link(b.mul(b.math("LESS_THAN", nz, -0.4), b.math("GREATER_THAN", I("Downward Sources"), 0.5)), sock(m2p.inputs, "Selection"))
    j = b.node("GeometryNodeJoinGeometry")
    b.link(sock(c2p.outputs, "Points"), j.inputs[0]); b.link(sock(m2p.outputs, "Points"), j.inputs[0])
    src = j.outputs[0]
    # per-source strength for breakup
    src = _store(b, src, "grit_src_w", _random(b, "FLOAT", I("Seed"), Min=0.35, Max=1.0), "FLOAT", "POINT")
    nsrc = sock(b.node("GeometryNodeAttributeDomainSize", component="POINTCLOUD", inputs={"Geometry": src}).outputs, "Point Count")
    geo = gg.subdivide_keep_shading(b, mesh, I("Subdivide"), I("Keep Shading"))
    aniso = b.comb_xyz(1.0, 1.0, I("Anisotropy"))
    sq = b.node("GeometryNodeTransform"); b.link(src, sq.inputs[0]); b.link(aniso, sock(sq.inputs, "Scale"))
    pos = _pos(b)
    sn = b.node("GeometryNodeSampleNearest", domain="POINT"); b.link(sq.outputs[0], sn.inputs[0])
    b.link(b.vmath("MULTIPLY", pos, aniso), sock(sn.inputs, "Sample Position"))
    idx = sock(sn.outputs, "Index")

    def samp(value, dtype):
        n = b.node("GeometryNodeSampleIndex", data_type=dtype, domain="POINT"); b.link(src, n.inputs[0])
        b.link(value, sock(n.inputs, "Value", prefer="VECTOR" if dtype == "FLOAT_VECTOR" else "VALUE"))
        b.link(idx, sock(n.inputs, "Index"))
        return sock(n.outputs, "Value", prefer="VECTOR" if dtype == "FLOAT_VECTOR" else "VALUE")

    d = b.vmath("SUBTRACT", samp(_pos(b), "FLOAT_VECTOR"), pos)
    sw, _ = _named(b, "grit_src_w")
    w = samp(sw, "FLOAT")
    dx, dy, dz = b.sep_xyz(d)
    dxy = b.vmath("LENGTH", b.comb_xyz(dx, dy, 0.0))
    below = b.math("GREATER_THAN", dz, -0.005)
    fall = b.math("EXPONENT", b.math("DIVIDE", b.mul(b.math("MAXIMUM", dz, 0.0), -1.0), I("Streak Length")))
    lat = b.map_range(dxy, 0.0, I("Streak Width"), 1.0, 0.0, interp="SMOOTHSTEP")
    streak = b.mul(b.mul(b.mul(below, fall), b.mul(lat, w)), b.math("GREATER_THAN", nsrc, 0.5))
    geo = _store(b, geo, gg.STREAK_ATTR, streak)
    geo = _store(b, geo, gg.SRC_DIST_ATTR, b.vmath("LENGTH", d))
    b.link(geo, sock(go.inputs, "Geometry"))
    gg.reorder_users(ng)
    return ng


# ------------------------------------------------------------------------------------------------
# Geometric edge erosion
# ------------------------------------------------------------------------------------------------

def erode_edges():
    ng, build = get_group(gg.NG_ERODE, "GeometryNodeTree")
    if not build:
        return ng
    gg._modifier(ng)
    b = Builder(ng)
    ng.description = ("Hero-mesh edge erosion: subdivides, then pushes points near sharp edges inwards with noise "
                      "(chipped stone, worn metal). Stores grit_eroded for shading. Heavy: use on single props")
    b.add_input("Geometry", G)
    b.add_input("Subdivide", I_, 4, 0, 7)
    b.add_input("Angle", F, 0.5, 0.0, math.pi, "ANGLE")
    b.add_input("Width", F, 0.06, 0.0, 10.0, "DISTANCE")
    b.add_input("Width Noise", F, 0.16, 0.0, 10.0, "DISTANCE")
    b.add_input("Depth", F, 0.06, 0.0, 10.0, "DISTANCE")
    b.add_input("Noise Scale", F, 6.0, 0.0, 1000.0)
    b.add_input("Seed", F, 0.0)
    b.add_output("Geometry", G)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)
    src = I("Geometry")
    ea = sock(b.node("GeometryNodeInputMeshEdgeAngle").outputs, "Signed Angle")
    sep = b.node("GeometryNodeSeparateGeometry", domain="EDGE"); b.link(src, sep.inputs[0])
    b.link(b.math("GREATER_THAN", ea, I("Angle")), sock(sep.inputs, "Selection"))
    sub = b.node("GeometryNodeSubdivideMesh", inputs={"Mesh": src, "Level": I("Subdivide")})
    prox = b.node("GeometryNodeProximity", target_element="EDGES")
    b.link(sock(sep.outputs, "Selection"), prox.inputs[0])
    d = sock(prox.outputs, "Distance")
    pos = _pos(b)
    nz = b.node("ShaderNodeTexNoise", inputs={"Scale": I("Noise Scale"), "Detail": 6.0, "Roughness": 0.6})
    b.link(b.vmath("ADD", pos, b.comb_xyz(I("Seed"), b.mul(I("Seed"), 1.7), 0.0)), nz.inputs[0])
    nn = sock(nz.outputs, "Fac")
    width = b.add(I("Width"), b.mul(nn, I("Width Noise")))
    fall = b.map_range(d, 0.0, width, 1.0, 0.0, interp="SMOOTHSTEP")
    amt = b.mul(fall, b.mul(I("Depth"), b.add(0.25, b.mul(b.map_range(nn, 0.35, 0.7), 1.5))))
    sp = b.node("GeometryNodeSetPosition", inputs={"Geometry": sock(sub.outputs, "Mesh")})
    b.link(b.vmath("SCALE", _normal(b), None, scale=b.mul(amt, -1.0)), sock(sp.inputs, "Offset"))
    geo = _store(b, sp.outputs[0], gg.ERODED_ATTR, b.math("DIVIDE", amt, b.math("MAXIMUM", b.mul(I("Depth"), 1.75), 1e-6)))
    b.link(geo, sock(go.inputs, "Geometry"))
    return ng


# ------------------------------------------------------------------------------------------------
# Pipe Run
# ------------------------------------------------------------------------------------------------

# Trim layout written by trim.py: two rows per sheet, "wrap" (detail only, for round geometry) at the bottom,
# "card" (with cylinder profiles, for flat strips) on top; a gutter keeps bake margins inside a row.
TRIM_GUTTER = 1.0 / 64.0          # fraction of the sheet height on each side of a row border
WRAP_ROW = (0.0 + TRIM_GUTTER, 0.5 - TRIM_GUTTER)
CARD_ROW = (0.5 + TRIM_GUTTER, 1.0 - TRIM_GUTTER)
TRIM_ASPECT = 2.0                 # sheet width / height
# texels: half the circumference maps onto the row content height (mirrored), the sheet width is one U tile
TRIM_TILE_RATIO = TRIM_ASPECT / (WRAP_ROW[1] - WRAP_ROW[0]) * 1.0


def pipe_run():
    ng, build = get_group(gg.NG_PIPE_RUN, "GeometryNodeTree")
    if not build:
        return ng
    gg._modifier(ng)
    b = Builder(ng)
    ng.description = ("Pipe / cable bundle along a guide curve (or mesh edges), snapped onto a surface, with clamps. "
                      "Writes 'UVMap' laid into the trim sheet's wrap row (U tiles along the pipe) and 'UVUnique' "
                      "(non-overlapping 0..1 layout for unique bakes)")
    b.add_input("Geometry", G)
    b.add_input("Keep Input", B, False, description="Join the modifier object's own mesh to the output")
    b.add_input("Guide", "NodeSocketObject", description="Curve object, or a mesh whose edges are the path")
    b.add_input("Surface", "NodeSocketObject", description="Mesh to snap onto (optional)")
    b.add_input("Count", I_, 3, 1, 16)
    b.add_input("Radius", F, 0.04, 0.0001, 100.0, "DISTANCE")
    b.add_input("Radius Variation", F, 0.25, 0.0, 1.0, "FACTOR")
    b.add_input("Spacing", F, 2.3, 0.0, 100.0, description="Distance between pipe centres, in radii")
    b.add_input("Surface Gap", F, 0.1, -1.0, 10.0, description="Gap to the surface, in radii")
    b.add_input("Point Spacing", F, 0.02, 0.0005, 10.0, "DISTANCE")
    b.add_input("Smoothing", I_, 6, 0, 200)
    b.add_input("Profile Resolution", I_, 16, 3, 128)
    b.add_input("Clamp Spacing", F, 0.4, 0.0, 100.0, "DISTANCE", "0 = no clamps")
    b.add_input("Clamp Width", F, 0.05, 0.0, 10.0, "DISTANCE")
    b.add_input("Clamp Height", F, 1.5, 0.0, 10.0, description="Clamp half height, in radii")
    b.add_input("Pipe Material", "NodeSocketMaterial")
    b.add_input("Clamp Material", "NodeSocketMaterial")
    b.add_input("Trim V Min", F, WRAP_ROW[0], 0.0, 1.0, "FACTOR", "Trim row band (default: wrap row, gutter excluded)")
    b.add_input("Trim V Max", F, WRAP_ROW[1], 0.0, 1.0, "FACTOR")
    b.add_input("Trim Tile Ratio", F, TRIM_TILE_RATIO, 0.001, 1000.0,
                description="Sheet width / row height; keeps trim texels square along the pipe")
    b.add_input("UV Scale", F, 1.0, 0.0001, 1000.0)
    b.add_input("Seed", I_, 0)
    b.add_output("Geometry", G)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)

    # guide curves (curve object or mesh edges)
    gin = b.node("GeometryNodeObjectInfo", transform_space="RELATIVE"); b.link(I("Guide"), sock(gin.inputs, "Object"))
    sc = b.node("GeometryNodeSeparateComponents"); b.link(sock(gin.outputs, "Geometry"), sc.inputs[0])
    m2c = b.node("GeometryNodeMeshToCurve"); b.link(sock(sc.outputs, "Mesh"), m2c.inputs[0])
    jc = b.node("GeometryNodeJoinGeometry"); b.link(sock(sc.outputs, "Curve"), jc.inputs[0]); b.link(m2c.outputs[0], jc.inputs[0])
    rs = b.node("GeometryNodeResampleCurve"); set_mode(rs, "mode", "LENGTH"); b.link(jc.outputs[0], sock(rs.inputs, "Curve"))
    b.link(I("Point Spacing"), sock(rs.inputs, "Length"))
    crv = sock(rs.outputs, "Curve")
    # surface
    sin = b.node("GeometryNodeObjectInfo", transform_space="RELATIVE"); b.link(I("Surface"), sock(sin.inputs, "Object"))
    surf = sock(sin.outputs, "Geometry")
    has_surf = b.math("GREATER_THAN", sock(b.node("GeometryNodeAttributeDomainSize", component="MESH",
                                                  inputs={"Geometry": surf}).outputs, "Face Count"), 0.5)

    def sns(value, at=None):
        n = b.node("GeometryNodeSampleNearestSurface", data_type="FLOAT_VECTOR"); b.link(surf, n.inputs[0])
        b.link(value, sock(n.inputs, "Value", prefer="VECTOR")); b.link(at or _pos(b), sock(n.inputs, "Sample Position"))
        return sock(n.outputs, "Value", prefer="VECTOR")

    def vswitch(cond, a_false, a_true):
        n = b.node("GeometryNodeSwitch", input_type="VECTOR"); b.link(cond, sock(n.inputs, "Switch"))
        b.set(sock(n.inputs, "False", prefer="VECTOR"), a_false); b.set(sock(n.inputs, "True", prefer="VECTOR"), a_true)
        return n.outputs[0]

    N = vswitch(has_surf, (0.0, 0.0, 1.0), sns(_normal(b)))
    cap = b.node("GeometryNodeCaptureAttribute", domain="POINT"); cap.capture_items.new("VECTOR", "N")
    b.link(crv, cap.inputs[0]); b.link(N, sock(cap.inputs, "N"))
    crv, Nc = cap.outputs[0], sock(cap.outputs, "N")
    snapped = b.vmath("ADD", sns(_pos(b)), b.vmath("SCALE", Nc, None, scale=b.mul(I("Radius"), b.add(1.0, I("Surface Gap")))))
    sp = b.node("GeometryNodeSetPosition", inputs={"Geometry": crv}); b.link(vswitch(has_surf, _pos(b), snapped), sock(sp.inputs, "Position"))
    blur = b.node("GeometryNodeBlurAttribute", data_type="FLOAT_VECTOR"); b.link(_pos(b), sock(blur.inputs, "Value", prefer="VECTOR"))
    b.link(I("Smoothing"), sock(blur.inputs, "Iterations"))
    sp2 = b.node("GeometryNodeSetPosition", inputs={"Geometry": sp.outputs[0]})
    b.link(sock(blur.outputs, "Value", prefer="VECTOR"), sock(sp2.inputs, "Position"))
    path = sp2.outputs[0]
    tan = sock(b.node("GeometryNodeInputTangent").outputs, "Tangent")
    cap2 = b.node("GeometryNodeCaptureAttribute", domain="POINT"); cap2.capture_items.new("VECTOR", "Side")
    b.link(path, cap2.inputs[0]); b.link(b.vmath("NORMALIZE", b.vmath("CROSS_PRODUCT", tan, Nc)), sock(cap2.inputs, "Side"))
    path, side = cap2.outputs[0], sock(cap2.outputs, "Side")

    # --- clamps along the centre path
    c2p = b.node("GeometryNodeCurveToPoints", mode="LENGTH"); b.link(path, c2p.inputs[0])
    b.link(b.math("MAXIMUM", I("Clamp Spacing"), 0.001), sock(c2p.inputs, "Length"))
    pts = sock(c2p.outputs, "Points")
    al = b.node("FunctionNodeAlignRotationToVector", axis="Z")
    b.link(sock(c2p.outputs, "Tangent"), sock(al.inputs, "Vector"))
    al2 = b.node("FunctionNodeAlignRotationToVector", axis="Y", pivot_axis="Z")
    b.link(sock(al.outputs, "Rotation"), sock(al2.inputs, "Rotation"))
    b.link(vswitch(has_surf, sock(c2p.outputs, "Normal"), sns(_normal(b))), sock(al2.inputs, "Vector"))
    cube = b.node("GeometryNodeMeshCube", inputs={"Size": (1.0, 1.0, 1.0)})
    cube_m = _store(b, sock(cube.outputs, "Mesh"), "grit_cube_uv", sock(cube.outputs, "UV Map"), "FLOAT2", "CORNER")
    width_x = b.add(b.mul(b.mul(b.sub(I("Count"), 1.0), I("Spacing")), I("Radius")), b.mul(I("Radius"), 3.2))
    iop = b.node("GeometryNodeInstanceOnPoints", inputs={"Points": pts, "Instance": cube_m})
    b.link(b.math("GREATER_THAN", I("Clamp Spacing"), 0.0), sock(iop.inputs, "Selection"))
    b.link(sock(al2.outputs, "Rotation"), sock(iop.inputs, "Rotation"))
    b.link(b.comb_xyz(width_x, b.mul(I("Radius"), b.mul(I("Clamp Height"), 2.0)), I("Clamp Width")), sock(iop.inputs, "Scale"))
    inst = _store(b, iop.outputs[0], "grit_clamp_idx", _index(b), "INT", "INSTANCE")
    nclamp = sock(b.node("GeometryNodeAttributeDomainSize", component="INSTANCES", inputs={"Geometry": inst}).outputs, "Instance Count")
    clamps = sock(b.node("GeometryNodeRealizeInstances", inputs={"Geometry": inst}).outputs, "Geometry")
    cuv, _ = _named(b, "grit_cube_uv", "FLOAT_VECTOR")
    cidx, _ = _named(b, "grit_clamp_idx", "INT")
    cu, cv, _z = b.sep_xyz(cuv)
    vmin, vmax = I("Trim V Min"), I("Trim V Max")
    clamps = _store(b, clamps, gg.TRIM_UV, b.comb_xyz(b.mul(cu, 0.25), b.add(vmin, b.mul(cv, b.sub(vmax, vmin)))), "FLOAT2", "CORNER")
    uu = b.math("DIVIDE", b.add(cidx, b.add(0.05, b.mul(cu, 0.9))), b.math("MAXIMUM", nclamp, 1.0))
    clamps = _store(b, clamps, gg.UNIQUE_UV, b.comb_xyz(uu, b.add(0.905, b.mul(cv, 0.09))), "FLOAT2", "CORNER")
    clamps = _store(b, clamps, gg.PIPE_ID_ATTR, -1, "INT", "FACE")
    cm = b.node("GeometryNodeSetMaterial", inputs={"Geometry": clamps}); b.link(I("Clamp Material"), sock(cm.inputs, "Material"))
    clamps = cm.outputs[0]

    # --- bundle: duplicate each guide spline Count times, offset sideways, re-snap
    dup = b.node("GeometryNodeDuplicateElements", domain="SPLINE"); b.link(path, dup.inputs[0])
    b.link(I("Count"), sock(dup.inputs, "Amount"))
    curves = _store(b, sock(dup.outputs, "Geometry"), "grit_dup", sock(dup.outputs, "Duplicate Index"), "INT", "CURVE")
    curves = _store(b, curves, gg.PIPE_ID_ATTR, _index(b), "INT", "CURVE")
    pid, _ = _named(b, gg.PIPE_ID_ATTR, "INT")
    dd, _ = _named(b, "grit_dup", "INT")
    rfac = b.add(1.0, b.mul(I("Radius Variation"), _random(b, "FLOAT", I("Seed"), pid, Min=-0.5, Max=0.5)))
    ri = b.mul(I("Radius"), rfac)
    offset = b.mul(b.sub(dd, b.mul(b.sub(I("Count"), 1.0), 0.5)), b.mul(I("Spacing"), I("Radius")))
    so = b.node("GeometryNodeSetPosition", inputs={"Geometry": curves})
    b.link(b.vmath("SCALE", side, None, scale=offset), sock(so.inputs, "Offset"))
    resnap = b.vmath("ADD", sns(_pos(b)), b.vmath("SCALE", sns(_normal(b)), None, scale=b.mul(ri, b.add(1.0, I("Surface Gap")))))
    so2 = b.node("GeometryNodeSetPosition", inputs={"Geometry": so.outputs[0]})
    b.link(vswitch(has_surf, _pos(b), resnap), sock(so2.inputs, "Position"))
    rad = b.node("GeometryNodeSetCurveRadius", inputs={"Curve": so2.outputs[0]}); b.link(rfac, sock(rad.inputs, "Radius"))
    sparam = b.node("GeometryNodeSplineParameter")
    pc = b.node("GeometryNodeCaptureAttribute", domain="POINT")
    for nm in ("len", "fac", "r"):
        pc.capture_items.new("FLOAT", nm)
    b.link(rad.outputs[0], pc.inputs[0])
    b.link(sock(sparam.outputs, "Length"), sock(pc.inputs, "len")); b.link(sock(sparam.outputs, "Factor"), sock(pc.inputs, "fac"))
    b.link(ri, sock(pc.inputs, "r"))
    L, Fa, R = sock(pc.outputs, "len"), sock(pc.outputs, "fac"), sock(pc.outputs, "r")
    # open full-circle profile (first point == last) so the circumference factor runs exactly 0..1
    arc = b.node("GeometryNodeCurveArc", mode="RADIUS", inputs={"Resolution": b.add(b.mul(b.math("CEIL", b.mul(I("Profile Resolution"), 0.5)), 2.0), 1.0), "Radius": I("Radius"),
                                                                "Sweep Angle": 2.0 * math.pi, "Start Angle": -0.5 * math.pi})
    prof = sock(arc.outputs, "Curve")
    qc = b.node("GeometryNodeCaptureAttribute", domain="POINT"); qc.capture_items.new("FLOAT", "pf")
    b.link(prof, qc.inputs[0]); b.link(sock(b.node("GeometryNodeSplineParameter").outputs, "Factor"), sock(qc.inputs, "pf"))
    c2m = b.node("GeometryNodeCurveToMesh"); b.link(pc.outputs[0], sock(c2m.inputs, "Curve")); b.link(qc.outputs[0], sock(c2m.inputs, "Profile Curve"))
    pipes = sock(c2m.outputs, "Mesh")
    pf = sock(qc.outputs, "pf")
    mirrored = b.sub(1.0, b.math("ABSOLUTE", b.sub(b.mul(pf, 2.0), 1.0)))
    tv = b.add(vmin, b.mul(mirrored, b.sub(vmax, vmin)))
    tu = b.mul(b.math("DIVIDE", L, b.mul(b.mul(R, math.pi), I("Trim Tile Ratio"))), I("UV Scale"))
    pipes = _store(b, pipes, gg.TRIM_UV, b.comb_xyz(tu, tv), "FLOAT2", "CORNER")
    if DEBUG:
        pipes = _store(b, pipes, "dbg_L", L); pipes = _store(b, pipes, "dbg_R", R)
    npipe = sock(b.node("GeometryNodeAttributeDomainSize", component="CURVE", inputs={"Geometry": curves}).outputs, "Spline Count")
    band = b.math("DIVIDE", 0.9, b.math("MAXIMUM", npipe, 1.0))
    uv_u = b.add(0.01, b.mul(Fa, 0.98))
    uv_v = b.mul(b.add(pid, b.add(0.04, b.mul(pf, 0.92))), band)
    pipes = _store(b, pipes, gg.UNIQUE_UV, b.comb_xyz(uv_u, uv_v), "FLOAT2", "CORNER")
    pid_f, _ = _named(b, gg.PIPE_ID_ATTR, "INT")
    pipes = _store(b, pipes, gg.PIPE_ID_ATTR, pid_f, "INT", "FACE")
    mg = b.node("GeometryNodeMergeByDistance", inputs={"Geometry": pipes, "Distance": 1e-6})
    try:
        set_mode(mg, "mode", "CONNECTED")
    except AttributeError:
        pass
    pm = b.node("GeometryNodeSetMaterial", inputs={"Geometry": mg.outputs[0]}); b.link(I("Pipe Material"), sock(pm.inputs, "Material"))
    smooth = b.node("GeometryNodeSetShadeSmooth", inputs={"Geometry": pm.outputs[0]})
    join = b.node("GeometryNodeJoinGeometry")
    b.link(smooth.outputs[0], join.inputs[0]); b.link(clamps, join.inputs[0])
    keep = b.node("GeometryNodeSwitch", input_type="GEOMETRY"); b.link(I("Keep Input"), sock(keep.inputs, "Switch"))
    b.link(I("Geometry"), sock(keep.inputs, "True", prefer="GEOMETRY"))
    b.link(keep.outputs[0], join.inputs[0])
    # drop helper attributes
    rm = b.node("GeometryNodeRemoveAttribute", inputs={"Geometry": join.outputs[0], "Name": "grit_cube_uv"})
    out = rm.outputs[0]
    for nm in ("grit_clamp_idx", "grit_dup", "grit_src_w"):
        r2 = b.node("GeometryNodeRemoveAttribute", inputs={"Geometry": out, "Name": nm}); out = r2.outputs[0]
    b.link(out, sock(go.inputs, "Geometry"))
    return ng


# ------------------------------------------------------------------------------------------------
# Panel cells (UV grid / edge-loop mode)
# ------------------------------------------------------------------------------------------------

def panel_cells():
    ng, build = get_group(gg.NG_PANEL_CELLS, "GeometryNodeTree")
    if not build:
        return ng
    gg._modifier(ng)
    b = Builder(ng)
    ng.description = ("Panels that follow the surface: rows and staggered columns in UV space, so seams run along "
                      "edge loops on quad meshes. Stores pdl_panel_id (face), pdl_panel_uv (0..1 per panel, for "
                      "decals) and grit_seam_d (exact per-pixel seam distance). Needs a UV map")
    b.add_input("Geometry", G)
    b.add_input("UV Map", "NodeSocketString", "UVMap")
    b.add_input("Rows", I_, 8, 1, 1000)
    b.add_input("Min Columns", I_, 8, 1, 1000)
    b.add_input("Column Step", I_, 4, 0, 1000, description="Rows get Min + Step * (0..Variants-1) columns")
    b.add_input("Variants", I_, 3, 1, 16)
    b.add_input("Stagger", F, 0.5, 0.0, 1.0, "FACTOR")
    b.add_input("Seed", I_, 0)
    b.add_output("Geometry", G)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)
    geo = I("Geometry")
    uvn = b.node("GeometryNodeInputNamedAttribute", data_type="FLOAT_VECTOR"); b.link(I("UV Map"), sock(uvn.inputs, "Name"))
    uv = sock(uvn.outputs, "Attribute", prefer="VECTOR")
    fuv = b.node("GeometryNodeFieldOnDomain", data_type="FLOAT_VECTOR", domain="FACE"); b.link(uv, fuv.inputs[0])
    fu, fv, _ = b.sep_xyz(fuv.outputs[0])
    rows = I("Rows")
    row = b.math("FLOOR", b.mul(fv, rows))
    var = b.math("FLOOR", _random(b, "FLOAT", I("Seed"), b.math("ROUND", row), Min=0.0, Max=b.sub(I("Variants"), 0.001)))
    cols = b.add(I("Min Columns"), b.mul(I("Column Step"), var))
    stag = b.mul(b.math("FLOORED_MODULO", row, 2.0), I("Stagger"))
    col = b.math("FLOOR", b.add(b.mul(fu, cols), stag))
    pid = b.add(b.mul(row, 1000.0), col)
    geo = _store(b, geo, gg.PANEL_ID_ATTR, pid, "INT", "FACE")
    cu, cv, _ = b.sep_xyz(uv)
    luv = b.comb_xyz(b.sub(b.add(b.mul(cu, cols), stag), col), b.sub(b.mul(cv, rows), row))
    geo = _store(b, geo, gg.PANEL_UV_ATTR, luv, "FLOAT2", "CORNER")
    pida, _ = _named(b, gg.PANEL_ID_ATTR, "INT")
    fsb = b.node("GeometryNodeMeshFaceSetBoundaries"); b.link(pida, sock(fsb.inputs, "Face Group ID"))
    geo = corner_distance(b, geo, b.mul(sock(fsb.outputs, "Boundary Edges"), 1.0), gg.SEAM_D_ATTR)
    b.link(geo, sock(go.inputs, "Geometry"))
    return ng
