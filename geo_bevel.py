# SPDX-License-Identifier: GPL-3.0-or-later
"""Grit Shading Bevel: rounded-looking hard edges without changing the shape.

Every face is split, in its own plane, into an inner face, one strip along each edge and a small patch at each
corner. Only the normals differ: the inner face keeps the shading it had, the outer side of a strip takes the
average of the two faces that meet at the edge, and the tip of a corner patch takes the average of all faces around
the vertex. The renderer blends between them, which reads as a bevel of the chosen width in EEVEE and in Cycles.

The silhouette, the UV layout and the material are unchanged, so the bevel can also be baked into a tangent-space
normal map for the unmodified low-poly mesh (bake.py does that with a selected-to-active pass).

Needs the Set Mesh Normal node (Blender 4.5 and newer).
"""

import math
import bpy
from .nodeutils import Builder, get_group, sock
from . import geo_groups as gg
from .geo_v02 import _store, _named, _pos, _index, F, V, B, G

UV_INPUTS = ("UV Map", "UV Map 2", "UV Map 3")
_PREF = {"FLOAT": "VALUE", "INT": "INT", "FLOAT_VECTOR": "VECTOR", "BOOLEAN": "BOOLEAN"}
# corner attributes other Grit modifiers write. They are affine across a face (distances to edge lines, panel UVs),
# so they can be carried over to the new corners exactly, like the UV maps.
_COLOR_ATTRS = (gg.EDGE_D_ATTR, gg.CAV_D_ATTR, gg.SEAM_D_ATTR)
_VEC2_ATTRS = (gg.PANEL_UV_ATTR,)


def shading_bevel():
    if not gg.HAS_SET_NORMAL:
        return None
    ng, build = get_group(gg.NG_BEVEL, "GeometryNodeTree")
    if not build:
        return ng
    gg._modifier(ng)
    b = Builder(ng)
    ng.description = ("Rounded-looking edges from normals alone: an adjustable bevel on every hard edge with no change "
                      "to the shape, the UVs or the silhouette. Works in EEVEE and Cycles and can be baked into the "
                      "normal map. Put it after Smooth by Angle and Grit Edge Distance")
    b.add_input("Geometry", G)
    b.add_input("Width", F, 0.02, 0.0, 100.0, "DISTANCE", "Width of the bevel on each face, measured from the edge")
    b.add_input("Strength", F, 1.0, 0.0, 1.0, "FACTOR",
                "How far the edge is rounded: 1 blends the two faces completely, lower values keep a crease")
    b.add_input("Corner", F, 1.0, 0.0, 1.0, "FACTOR",
                "Shape where bevelled edges meet: 1 is a round corner, 0 a mitred one like a picture frame")
    b.add_input("Min Angle", F, math.radians(20.0), 0.0, math.pi, "ANGLE",
                "Only edges where the shading breaks by more than this angle are bevelled. Smooth edges never are, "
                "unless Flatten turns them into facets")
    b.add_input("Flatten", F, 0.0, 0.0, 1.0, "FACTOR",
                "Shade the inside of every face flat. On a smooth-shaded surface this gives flat facets with soft "
                "bands between them (lower Min Angle below the angle between the facets)")
    b.add_input("Concave", B, True, description="Also bevel inner (concave) edges")
    b.add_input("Max Width", F, 1.0, 0.0, 2.0, "FACTOR",
                "Limit of the width on small faces, relative to the face's size. 1 never overlaps; up to 2 fits "
                "compact faces such as squares")
    for i, name in enumerate(UV_INPUTS):
        b.add_input(name, "NodeSocketString", "UVMap" if i == 0 else "",
                    description="A UV map to keep in place on the new faces (set by the Add Shading Bevel button)")
    b.add_output("Geometry", G)
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)

    # ---- small helpers -------------------------------------------------------------------------------------
    def at(value, index, dtype="FLOAT_VECTOR", domain="CORNER"):
        n = b.node("GeometryNodeFieldAtIndex", data_type=dtype, domain=domain)
        b.set(sock(n.inputs, "Value", prefer=_PREF[dtype]), value)
        b.link(index, sock(n.inputs, "Index"))
        return sock(n.outputs, "Value", prefer=_PREF[dtype])

    def on(value, domain, dtype="FLOAT_VECTOR"):
        n = b.node("GeometryNodeFieldOnDomain", data_type=dtype, domain=domain)
        b.set(sock(n.inputs, "Value", prefer=_PREF[dtype]), value)
        return sock(n.outputs, "Value", prefer=_PREF[dtype])

    def mean(value, domain, dtype="FLOAT_VECTOR"):
        """A corner field averaged over the corners of each face / around each point."""
        return on(on(value, "CORNER", dtype), domain, dtype)

    def switch_int(cond, if_false, if_true):
        n = b.node("GeometryNodeSwitch", input_type="INT")
        b.link(cond, sock(n.inputs, "Switch"))
        b.link(if_false, sock(n.inputs, "False", prefer="INT"))
        b.link(if_true, sock(n.inputs, "True", prefer="INT"))
        return sock(n.outputs, "Output", prefer="INT")

    def off(corner, k):
        return sock(b.node("GeometryNodeOffsetCornerInFace", inputs={"Corner Index": corner, "Offset": k}).outputs,
                    "Corner Index")

    def vert(corner):
        return sock(b.node("GeometryNodeVertexOfCorner", inputs={"Corner Index": corner}).outputs, "Vertex Index")

    def face_of(corner):
        n = b.node("GeometryNodeFaceOfCorner", inputs={"Corner Index": corner})
        return sock(n.outputs, "Face Index"), sock(n.outputs, "Index in Face")

    eq = lambda a, k: b.math("COMPARE", a, k, 0.25)
    AND = b.mul
    OR = lambda a, c: b.math("MAXIMUM", a, c)
    pickf = lambda cond, t, f: b.mix(cond, f, t, "FLOAT")
    pickv = lambda cond, t, f: b.mix(cond, f, t, "VECTOR")
    vadd = lambda a, c: b.vmath("ADD", a, c)
    vsub = lambda a, c: b.vmath("SUBTRACT", a, c)
    scale = lambda a, s: b.vmath("SCALE", a, scale=s)
    dot = lambda a, c: b.vmath("DOT_PRODUCT", a, c)
    cross = lambda a, c: b.vmath("CROSS_PRODUCT", a, c)
    vlen = lambda a: b.vmath("LENGTH", a)
    unit = lambda a: b.vmath("NORMALIZE", a)

    # ---- per-corner fields on the incoming mesh -------------------------------------------------------------
    # corner c sits at vertex V of face F; its 'next edge' runs to the next corner (at V'), its 'previous edge'
    # comes from the previous one. u, v are unit vectors from V along those two edges.
    idx = _index(b)
    nxt, prv = off(idx, 1), off(idx, -1)
    pos = _pos(b)
    E1, E0 = vsub(at(pos, nxt), pos), vsub(at(pos, prv), pos)
    L1, L0 = b.math("MAXIMUM", vlen(E1), 1e-9), b.math("MAXIMUM", vlen(E0), 1e-9)
    u, v = scale(E1, b.math("DIVIDE", 1.0, L1)), scale(E0, b.math("DIVIDE", 1.0, L0))

    nrm = b.node("GeometryNodeInputNormal")
    if hasattr(nrm, "legacy_corner_normals"):
        nrm.legacy_corner_normals = False
    n_shade = sock(nrm.outputs, "Normal")                     # corner domain: the normal the mesh is shaded with
    n_face = on(n_shade, "FACE")
    n_in = unit(pickv(I("Flatten"), n_face, n_shade))         # what the inside of the face keeps

    # the face on the other side of the next edge, and its corners at V and at V'
    e1 = sock(b.node("GeometryNodeEdgesOfCorner", inputs={"Corner Index": idx}).outputs, "Next Edge Index")
    coe = [b.node("GeometryNodeCornersOfEdge", inputs={"Edge Index": e1, "Sort Index": k}) for k in (0, 1)]
    c_a, c_b = (sock(n.outputs, "Corner Index") for n in coe)
    has_nb = b.math("GREATER_THAN", sock(coe[0].outputs, "Total"), 1.5)
    other = switch_int(eq(c_a, idx), c_a, c_b)
    flipped = eq(vert(other), vert(idx))                      # neighbour wound the other way round
    ac_v = switch_int(flipped, off(other, 1), other)
    ac_v2 = switch_int(flipped, other, off(other, 1))
    n_next = at(n_in, nxt)
    n_ac_v, n_ac_v2 = at(n_in, ac_v), at(n_in, ac_v2)

    # an edge is bevelled where the shading breaks across it
    cos_break = b.math("MINIMUM", dot(n_in, n_ac_v), dot(n_next, n_ac_v2))
    limit = b.math("MINIMUM", b.math("COSINE", I("Min Angle")), 0.99999)
    signed = at(sock(b.node("GeometryNodeInputMeshEdgeAngle").outputs, "Signed Angle"), e1, "FLOAT", "EDGE")
    convex_ok = OR(I("Concave"), b.math("GREATER_THAN", signed, -1e-4))
    b1 = AND(AND(has_nb, b.math("LESS_THAN", cos_break, limit)), convex_ok)     # the next edge is bevelled
    b0 = at(b1, prv, "FLOAT")                                                   # the previous edge is

    # width, limited per face so that opposite strips cannot overlap: area / length of the bevelled edges
    face_idx, _ = face_of(idx)
    ncorn = sock(b.node("GeometryNodeCornersOfFace", inputs={"Face Index": face_idx}).outputs, "Total")
    sum_len = b.mul(mean(b.mul(b1, L1), "FACE", "FLOAT"), ncorn)
    area = sock(b.node("GeometryNodeInputMeshFaceArea").outputs, "Area")
    w_face = b.math("MINIMUM", I("Width"),
                    b.mul(I("Max Width"), b.math("DIVIDE", area, b.math("MAXIMUM", sum_len, 1e-9))))
    w1, w0 = b.mul(b1, w_face), b.mul(b0, w_face)

    # the inset corner: w1 away from the next edge and w0 away from the previous one
    den = dot(n_face, cross(u, v))
    regular = b.math("GREATER_THAN", b.math("ABSOLUTE", den), 0.05)
    d_reg = scale(vadd(scale(u, w0), scale(v, w1)), b.math("DIVIDE", 1.0, pickf(regular, den, 1.0)))
    d_col = scale(cross(n_face, u), b.math("MAXIMUM", w0, w1))            # vertex inside a straight side
    d = pickv(regular, d_reg, d_col)
    d = scale(d, b.math("MINIMUM", 1.0, b.math("DIVIDE", b.mul(w_face, 4.0), b.math("MAXIMUM", vlen(d), 1e-12))))

    # corner patch: how far along each edge it reaches; the same on both sides of an edge, so the faces still meet
    r = b.mul(I("Corner"), b.math("GREATER_THAN", I("Corner"), 0.02))
    both = b.mul(r, AND(b0, b1))
    a1 = b.mul(both, b.math("MINIMUM", b.math("MAXIMUM", dot(d, u), 0.0), b.mul(L1, 0.45)))
    a0 = b.mul(both, b.math("MINIMUM", b.math("MAXIMUM", dot(d, v), 0.0), b.mul(L0, 0.45)))

    def along_edge(corner):                                  # that corner's patch size along this corner's next edge
        return pickf(eq(at(e1, corner, "INT"), e1), at(a1, corner, "FLOAT"), at(a0, corner, "FLOAT"))
    a1s = pickf(has_nb, b.math("MINIMUM", a1, along_edge(ac_v)), a1)
    a0_next = at(a0, nxt, "FLOAT")
    a0s = at(pickf(has_nb, b.math("MINIMUM", a0_next, along_edge(ac_v2)), a0_next), prv, "FLOAT")

    # normals
    strength = I("Strength")

    def soft(n_self, n_across, bevelled):
        return unit(pickv(b.mul(strength, bevelled), unit(vadd(n_self, n_across)), n_self))
    n_edge_next = soft(n_in, n_ac_v, b1)                                  # at V, on the next edge
    n_edge_prev = at(soft(n_next, n_ac_v2, b1), prv)                      # at V, on the previous edge
    angle = b.math("ARCCOSINE", b.math("MINIMUM", b.math("MAXIMUM", dot(u, v), -1.0), 1.0))
    n_vertex = unit(pickv(strength, unit(mean(scale(n_in, angle), "POINT")), n_in))

    # the face's best-conditioned corner gives the frame in which UVs and other corner data are carried over
    f_idx = _index(b)
    c_star = sock(b.node("GeometryNodeCornersOfFace",
                         inputs={"Face Index": f_idx, "Weights": b.mul(vlen(cross(E1, E0)), -1.0), "Sort Index": 0}).outputs,
                  "Corner Index")
    c_star_n, c_star_p = off(c_star, 1), off(c_star, -1)

    def gradient(x, dtype):
        base = at(x, c_star, dtype)
        sub = vsub if dtype == "FLOAT_VECTOR" else b.sub
        return sub(at(x, c_star_n, dtype), base), sub(at(x, c_star_p, dtype), base)

    mesh = I("Geometry")
    carried = []      # (kind, name socket or string, exists, gradients...)
    for name in UV_INPUTS:
        x, exists = _named(b, I(name), "FLOAT_VECTOR")
        carried.append(("VEC2", I(name), exists, gradient(x, "FLOAT_VECTOR")))
    for name in _VEC2_ATTRS:
        x, exists = _named(b, name, "FLOAT_VECTOR")
        carried.append(("VEC2", name, exists, gradient(x, "FLOAT_VECTOR")))
    for name in _COLOR_ATTRS:
        x, exists = _named(b, name, "FLOAT_COLOR")
        sep = b.node("FunctionNodeSeparateColor", inputs={"Color": x})
        rgb = b.comb_xyz(*(sock(sep.outputs, k) for k in ("Red", "Green", "Blue")))
        carried.append(("COLOR", name, exists, gradient(rgb, "FLOAT_VECTOR"),
                        gradient(sock(sep.outputs, "Alpha"), "FLOAT")))

    def single(value_field):                                  # a field's value as one number (first corner)
        n = b.node("GeometryNodeSampleIndex", data_type="BOOLEAN", domain="CORNER")
        b.link(mesh, n.inputs[0])
        b.link(value_field, sock(n.inputs, "Value", prefer="BOOLEAN"))
        b.set(sock(n.inputs, "Index"), 0)
        return sock(n.outputs, "Value", prefer="BOOLEAN")

    # ---- capture everything on the incoming mesh -------------------------------------------------------------
    def capture(geo, domain, items):
        cap = b.node("GeometryNodeCaptureAttribute", domain=domain)
        outs = []
        for i, (dtype, value) in enumerate(items):
            cap.capture_items.new({"FLOAT_VECTOR": "VECTOR"}.get(dtype, dtype), f"v{i}")
        b.link(geo, sock(cap.inputs, "Geometry"))
        for i, (dtype, value) in enumerate(items):
            b.link(value, sock(cap.inputs, f"v{i}"))
            outs.append(sock(cap.outputs, f"v{i}"))
        return sock(cap.outputs, "Geometry"), outs

    geo, (d_in, d_a, d_b, c_n_in, c_n_next, c_n_prev, c_n_vert, c_b1, c_b0) = capture(mesh, "CORNER", [
        ("FLOAT_VECTOR", d), ("FLOAT_VECTOR", scale(u, a1s)), ("FLOAT_VECTOR", scale(v, a0s)),
        ("FLOAT_VECTOR", n_in), ("FLOAT_VECTOR", n_edge_next), ("FLOAT_VECTOR", n_edge_prev),
        ("FLOAT_VECTOR", n_vertex), ("FLOAT", b1), ("FLOAT", b0)])
    face_items = [("FLOAT_VECTOR", at(E1, c_star)), ("FLOAT_VECTOR", at(E0, c_star)), ("FLOAT", area)]
    for entry in carried:
        for grad, dtype in zip(entry[3:], ("FLOAT_VECTOR", "FLOAT")):
            face_items += [(dtype, grad[0]), (dtype, grad[1])]
    geo, face_caps = capture(geo, "FACE", face_items)
    f_e1, f_e0, f_area = face_caps[:3]
    face_caps = face_caps[3:]

    # ---- topology: inner face + a strip per edge + two triangles per corner -----------------------------------
    def extrude(geo, selection=None):
        ex = b.node("GeometryNodeExtrudeMesh", mode="FACES", inputs={"Offset Scale": 0.0, "Individual": True})
        b.link(geo, sock(ex.inputs, "Mesh"))
        if selection is not None:
            b.link(selection, sock(ex.inputs, "Selection"))
        return sock(ex.outputs, "Mesh"), sock(ex.outputs, "Top"), sock(ex.outputs, "Side")

    geo, top1, side1 = extrude(geo)
    # a side quad of corner c lists its corners as: inner at V', inner at V, outer at V, outer at V'
    geo, (role,) = capture(geo, "CORNER", [("INT", face_of(idx)[1])])
    geo, top2, side2 = extrude(geo, side1)
    # the second extrusion turns each strip into: the strip itself (top2) and four quads around it. Those list
    # their corners as [strip k+1, strip k, old k, old k+1] for the strip edge k -> k+1, so the role stored on the
    # second corner tells which of the four it is: 0 inner seam, 1 the patch at V, 2 outer seam, 3 the patch at V'
    j = face_of(idx)[1]
    kind = b.math("ROUND", b.mul(mean(b.mul(eq(j, 1), role), "FACE", "FLOAT"), 4.0))
    strip = top2
    t0, t1, t2, t3 = (AND(side2, eq(kind, k)) for k in range(4))
    is_a = OR(AND(strip, eq(role, 2)), OR(AND(t1, eq(j, 0)), AND(t2, eq(j, 1))))
    is_b = OR(AND(strip, eq(role, 3)), OR(AND(t3, eq(j, 1)), AND(t2, eq(j, 0))))
    is_v = OR(AND(t1, eq(j, 3)), OR(AND(t3, eq(j, 2)), AND(t2, b.math("GREATER_THAN", j, 1.5))))
    is_in = b.sub(1.0, b.math("MINIMUM", b.add(is_a, b.add(is_b, is_v)), 1.0))

    delta = vadd(scale(d_in, is_in), vadd(scale(d_a, is_a), scale(d_b, is_b)))
    normal = unit(vadd(vadd(scale(c_n_in, is_in), scale(c_n_next, is_a)),
                       vadd(scale(c_n_prev, is_b), scale(c_n_vert, is_v))))
    mask = b.add(b.mul(is_a, c_b1), b.add(b.mul(is_b, c_b0), b.mul(is_v, b.math("MAXIMUM", c_b0, c_b1))))

    # where the new corner sits, in the frame of the face's best corner: delta = ka * E1 + kb * E0
    cr = cross(f_e1, f_e0)
    cr_len = b.math("MAXIMUM", vlen(cr), 1e-20)
    cr_n = scale(cr, b.math("DIVIDE", 1.0, cr_len))
    ka = b.math("DIVIDE", dot(cross(delta, f_e0), cr_n), cr_len)
    kb = b.math("DIVIDE", dot(cross(f_e1, delta), cr_n), cr_len)

    geo, (c_normal, c_mask, c_delta) = capture(geo, "CORNER", [("FLOAT_VECTOR", normal), ("FLOAT", mask),
                                                                 ("FLOAT_VECTOR", delta)])
    k = 0
    for entry in carried:
        kind_, name, exists = entry[:3]
        if kind_ == "VEC2":
            gn, gp = face_caps[k], face_caps[k + 1]
            k += 2
            x, _ = _named(b, name, "FLOAT_VECTOR")
            value = vadd(x, vadd(scale(gn, ka), scale(gp, kb)))
            stored = _store(b, geo, name, value, "FLOAT2", "CORNER")
        else:
            gn, gp, an, ap = face_caps[k:k + 4]
            k += 4
            x, _ = _named(b, name, "FLOAT_COLOR")
            sep = b.node("FunctionNodeSeparateColor", inputs={"Color": x})
            rgb = b.comb_xyz(*(sock(sep.outputs, c) for c in ("Red", "Green", "Blue")))
            rgb = vadd(rgb, vadd(scale(gn, ka), scale(gp, kb)))
            alpha = b.add(sock(sep.outputs, "Alpha"), b.add(b.mul(an, ka), b.mul(ap, kb)))
            cc = b.node("FunctionNodeCombineColor")
            for i, c in enumerate(b.sep_xyz(rgb) + (alpha,)):
                b.link(c, cc.inputs[i])
            stored = _store(b, geo, name, cc.outputs[0], "FLOAT_COLOR", "CORNER")
        sw = b.node("GeometryNodeSwitch", input_type="GEOMETRY")
        b.link(single(exists), sock(sw.inputs, "Switch"))
        b.link(geo, sock(sw.inputs, "False", prefer="GEOMETRY"))
        b.link(stored, sock(sw.inputs, "True", prefer="GEOMETRY"))
        geo = sw.outputs[0]

    # every corner at a vertex asks for the same move, so the average over its corners is that move
    setp = b.node("GeometryNodeSetPosition")
    b.link(geo, sock(setp.inputs, "Geometry"))
    b.link(on(c_delta, "CORNER"), sock(setp.inputs, "Offset"))
    geo = sock(setp.outputs, "Geometry")

    # drop what has no area (strips of edges that are not bevelled, the seams), then weld the pieces together
    dele = b.node("GeometryNodeDeleteGeometry", domain="FACE")
    b.link(geo, sock(dele.inputs, "Geometry"))
    b.link(OR(t2, b.math("LESS_THAN", sock(b.node("GeometryNodeInputMeshFaceArea").outputs, "Area"),
                         b.mul(f_area, 1e-6))), sock(dele.inputs, "Selection"))
    merge = b.node("GeometryNodeMergeByDistance")
    b.link(sock(dele.outputs, "Geometry"), sock(merge.inputs, "Geometry"))
    b.set(sock(merge.inputs, "Distance"),
          b.math("MAXIMUM", b.math("MINIMUM", b.mul(I("Width"), 0.02), 1e-5), 1e-7))
    # faces marked flat keep their face normal as the base of a tangent-space bake, whatever the custom normals
    # say, so everything is marked smooth; with custom normals set that flag has no other effect
    smooth = sock(merge.outputs, "Geometry")
    for domain in ("FACE", "EDGE"):
        sm = b.node("GeometryNodeSetShadeSmooth", domain=domain, inputs={"Shade Smooth": True})
        b.link(smooth, sock(sm.inputs, "Geometry"))
        smooth = sock(sm.outputs, "Geometry")
    setn = b.node("GeometryNodeSetMeshNormal", mode="FREE", domain="CORNER")
    b.link(smooth, sock(setn.inputs, "Mesh"))
    b.link(c_normal, sock(setn.inputs, "Custom Normal"))
    geo = _store(b, setn.outputs[0], gg.BEVEL_ATTR, c_mask, "FLOAT", "CORNER")
    b.link(geo, sock(go.inputs, "Geometry"))
    gg.reorder_users(ng)
    return ng
