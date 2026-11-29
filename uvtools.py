# SPDX-License-Identifier: GPL-3.0-or-later
"""UV quality checks, a 'Game UV' unwrap and bake gap filling (v0.2.1).

Why: edit-mode Inset / Extrude interpolate the parent face's UVs into the new wall faces, so recessed or raised parts
end up with zero-width UVs. A bake into such a layer smears one texel row over the whole wall ("stretched pixels
inside"). Smart UV Project fixes it but Grit never re-unwraps a user's layer, so:
  * uv_quality() measures collapsed / overlapping / stretched faces,
  * game_unwrap() writes a NEW layer (Smart Project -> relax the curved charts -> average scale -> pack),
  * fill_gaps() replaces the black background between islands by the nearest island pixel (no seam lines at mips).
"""

import math
import bpy
import bmesh
import numpy as np

GAME_UV = "UVGame"


# ----------------------------------------------------------------------------------------------- metrics
def _tri_fan(mesh):
    n = len(mesh.polygons)
    ls = np.empty(n, np.int64); tot = np.empty(n, np.int64)
    mesh.polygons.foreach_get("loop_start", ls); mesh.polygons.foreach_get("loop_total", tot)
    lv = np.empty(len(mesh.loops), np.int64); mesh.loops.foreach_get("vertex_index", lv)
    k = tot - 2
    f = np.repeat(np.arange(n), k)
    off = np.arange(k.sum()) - np.repeat(np.cumsum(k) - k, k)
    l0 = np.repeat(ls, k); l1 = l0 + off + 1; l2 = l1 + 1
    return f, l0, l1, l2, lv


def uv_quality(mesh, uv_name):
    """Per-layer stats. collapsed_pct: % of surface whose texel density is < 10% of the mesh average (thin or
    zero-width UVs -> stretched pixels). spread: area-weighted std of log2 texel density (0 = uniform).
    overlap: UV area sum > 1 (stacked / mirrored islands, a unique bake cannot hold both)."""
    layer = mesh.uv_layers.get(uv_name)
    if layer is None or not len(mesh.polygons):
        return None
    uv = np.empty(len(mesh.loops) * 2, np.float32); layer.data.foreach_get("uv", uv)
    uv = uv.reshape(-1, 2).astype(np.float64)
    co = np.empty(len(mesh.vertices) * 3, np.float32); mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3).astype(np.float64)
    f, l0, l1, l2, lv = _tri_fan(mesh)
    a, b, c = uv[l0], uv[l1], uv[l2]
    s_uv = 0.5 * ((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1]))
    A, B, C = co[lv[l0]], co[lv[l1]], co[lv[l2]]
    a3 = 0.5 * np.linalg.norm(np.cross(B - A, C - A), axis=1)
    nf = len(mesh.polygons)
    fuv = np.bincount(f, np.abs(s_uv), nf); f3 = np.bincount(f, a3, nf)
    ok = f3 > 1e-12
    if not ok.any() or fuv[ok].sum() <= 0:
        return dict(collapsed_pct=100.0, spread=99.0, overlap=False, out_of_01=False, uv_area=0.0, faces=nf)
    g = fuv[ok].sum() / f3[ok].sum()
    r = np.clip(fuv[ok] / f3[ok] / g, 1e-6, None)
    w = f3[ok] / f3[ok].sum()
    lr = np.log2(r); mu = float((w * lr).sum())
    uv_area = float(np.abs(s_uv).sum())
    return dict(collapsed_pct=round(100.0 * float(w[r < 0.1].sum()), 2),
                spread=round(math.sqrt(float((w * (lr - mu) ** 2).sum())), 3),
                overlap=uv_area > 1.02,
                out_of_01=bool(uv.min() < -1e-4 or uv.max() > 1 + 1e-4),
                uv_area=round(uv_area, 3), faces=nf)


def texel_density(mesh, uv_name, resolution, matrix_world=None, unit_scale=1.0):
    """Average texel density of a UV layer in px per metre at `resolution` (area weighted: sqrt of UV area over
    world-space surface area). matrix_world applies the object scale; unit_scale is the scene's Unit Scale.
    None when the layer or the surface is empty."""
    layer = mesh.uv_layers.get(uv_name)
    if layer is None or not len(mesh.polygons):
        return None
    uv = np.empty(len(mesh.loops) * 2, np.float32); layer.data.foreach_get("uv", uv)
    uv = uv.reshape(-1, 2).astype(np.float64)
    co = np.empty(len(mesh.vertices) * 3, np.float32); mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3).astype(np.float64)
    if matrix_world is not None:
        co = co @ np.array(matrix_world.to_3x3(), np.float64).T
    f, l0, l1, l2, lv = _tri_fan(mesh)
    a, b, c = uv[l0], uv[l1], uv[l2]
    s_uv = np.abs(0.5 * ((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1]))).sum()
    A, B, C = co[lv[l0]], co[lv[l1]], co[lv[l2]]
    s_3d = (0.5 * np.linalg.norm(np.cross(B - A, C - A), axis=1)).sum() * unit_scale * unit_scale
    if s_3d <= 1e-12 or s_uv <= 0:
        return None
    return float(math.sqrt(s_uv / s_3d) * resolution)


def resolution_for_density(density_px_m, resolution, target_px_m, sizes=(256, 512, 1024, 2048, 4096, 8192)):
    """Smallest texture size that reaches target_px_m, given the density measured at `resolution`."""
    if not density_px_m or density_px_m <= 0:
        return None
    need = resolution * target_px_m / density_px_m
    return next((s for s in sizes if s >= need * 0.999), sizes[-1])


def needs_unwrap(q, collapsed_limit=2.0):
    """True when a bake into this layer would visibly smear or fight (collapsed or overlapping UVs)."""
    return q is None or q["collapsed_pct"] > collapsed_limit or (q["overlap"] and not q["out_of_01"])


def describe(q):
    if q is None:
        return "no UVs"
    bits = []
    if q["collapsed_pct"] > 0.05:
        bits.append(f"{q['collapsed_pct']}% of the surface has collapsed/thin UVs (stretched pixels)")
    if q["overlap"]:
        n = q.get("overlap_faces")
        bits.append(f"overlapping UVs ({n} faces)" if n else f"overlapping UVs (area {q['uv_area']})")
    if q["spread"] > 1.0:
        bits.append(f"texel density varies by {q['spread']} stops")
    return "; ".join(bits) or f"ok (density spread {q['spread']} stops)"


# ----------------------------------------------------------------------------------------------- unwrap
def _islands(bm, lay, use_seams=False):
    parent = list(range(len(bm.faces)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for e in bm.edges:
        ll = e.link_loops
        if len(ll) != 2:
            continue
        l1, l2 = ll
        if use_seams:
            if e.seam:
                continue
        else:
            a1, b1 = l1[lay].uv, l1.link_loop_next[lay].uv
            a2, b2 = l2.link_loop_next[lay].uv, l2[lay].uv
            if (a1 - a2).length > 1e-5 or (b1 - b2).length > 1e-5:
                continue
        parent[find(l1.face.index)] = find(l2.face.index)
    groups = {}
    for f in bm.faces:
        groups.setdefault(find(f.index), []).append(f)
    return list(groups.values())


def _angle_error(faces, lay):
    err = area = 0.0
    for f in faces:
        fa = f.calc_area()
        e = 0.0
        for l in f.loops:
            p, r = l.link_loop_prev, l.link_loop_next
            v1, v2 = p.vert.co - l.vert.co, r.vert.co - l.vert.co
            u1, u2 = p[lay].uv - l[lay].uv, r[lay].uv - l[lay].uv
            if v1.length < 1e-12 or v2.length < 1e-12:
                continue
            a2 = u1.angle(u2, 0.0) if u1.length > 1e-12 and u2.length > 1e-12 else 0.0
            e += abs(v1.angle(v2, 0.0) - a2)
        err += fa * e / max(len(f.loops), 1)
        area += fa
    return math.degrees(err / area) if area > 0 else 0.0


def _unmirror(bm, lay):
    """Smart Project can return mirrored charts (negative UV winding). Tangent-space bakes cope, but mirrored charts
    confuse texture painting and some engines' tangent setups, so flip them back (mirror U about the chart centre)."""
    n = 0
    for isl in _islands(bm, lay):
        area = 0.0
        for f in isl:
            uvs = [l[lay].uv for l in f.loops]
            area += sum(uvs[i].x * uvs[i - 1].y - uvs[i - 1].x * uvs[i].y for i in range(len(uvs))) * -0.5
        if area < 0:
            us = [l[lay].uv.x for f in isl for l in f.loops]
            c = 0.5 * (min(us) + max(us))
            for f in isl:
                for l in f.loops:
                    l[lay].uv.x = 2 * c - l[lay].uv.x
            n += 1
    return n


def game_unwrap(obj, layer=GAME_UV, resolution=1024, margin_px=8, angle_limit=66.0, relax_above=1.0,
                rotate=True, seam_mode="ANGLE"):
    """Write a game-ready layout into a NEW (or Grit-owned) UV layer of obj.data; other layers are untouched and the
    mesh's seam flags are restored afterwards.
    seam_mode 'MARKED' (v0.6): islands are cut where YOU say: at marked seams, at edges marked sharp, and at edges
    steeper than angle_limit; everything else stays in one island and gets a real unwrap. A hard (sharp) edge
    inside a UV island shades wrong in a tangent-space normal map, which is why sharp edges count. Islands that
    still distort badly (a closed smooth shape without seams) fall back to the projection below.
    seam_mode 'ANGLE' (default):
      1 Smart UV Project (angle_limit, area weight 0): planar hard-surface charts come out distortion-free;
      2 charts whose angle error > relax_above deg (curved: pipes, domes, bevel rounds) get seams from their island
        border and a real unwrap (Angle Based, same result on 4.2 / 4.5 / 5.2), which removes most of the
        projection stretch;
      3 Average Islands Scale (uniform texel density) and Pack Islands (Concave, any rotation, margin SCALED: it is
        3-10x faster than FRACTION in 5.2 and packs ~10% tighter) with a gap of >= 2 x margin_px.
    Returns stats incl. the measured smallest island gap in px."""
    me = obj.data
    if obj.type != "MESH" or not len(me.polygons):
        raise RuntimeError("Game UV needs a mesh with faces")
    prev_active = bpy.context.view_layer.objects.active
    prev_mode = obj.mode
    lay_obj = me.uv_layers.get(layer) or me.uv_layers.new(name=layer)
    if lay_obj is None:
        raise RuntimeError("Could not add a UV layer (8 layers max)")
    prev_uv_active = me.uv_layers.active.name if me.uv_layers.active else None
    me.uv_layers.active = lay_obj
    seams = np.empty(len(me.edges), bool)
    me.edges.foreach_get("use_seam", seams)
    ts = bpy.context.scene.tool_settings
    prev_sync = ts.use_uv_select_sync
    gap_uv = 2.0 * margin_px / resolution
    relaxed = mirrored = 0
    # edit mode is multi-object: every other selected mesh would be unwrapped and packed together with obj
    prev_sel = [o for o in bpy.context.view_layer.objects if o.select_get()]
    for o in prev_sel:
        o.select_set(False)
    obj.select_set(True)
    try:
        with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj],
                                       selected_editable_objects=[obj]):
            bpy.context.view_layer.objects.active = obj
            if obj.mode != "EDIT":
                bpy.ops.object.mode_set(mode="EDIT")
            ts.use_uv_select_sync = True
            bpy.ops.mesh.reveal()
            bpy.ops.mesh.select_mode(type="FACE")
            bpy.ops.mesh.select_all(action="SELECT")
            marked = seam_mode == "MARKED"
            badset = set()
            if marked:
                bm = bmesh.from_edit_mesh(me)
                lim = math.radians(angle_limit)
                for e in bm.edges:
                    if not e.smooth or (len(e.link_faces) == 2 and e.calc_face_angle(0.0) > lim):
                        e.seam = True
                bm.faces.ensure_lookup_table()
                lay = bm.loops.layers.uv[layer]
                # a piece with no seam and no open border on it is a closed shell: it cannot be flattened
                closed = {f.index for isl in _islands(bm, lay, use_seams=True)
                          if not any(e.seam or len(e.link_faces) != 2 for f in isl for e in f.edges) for f in isl}
                bmesh.update_edit_mesh(me)
                bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=0.0)
                bm = bmesh.from_edit_mesh(me)
                lay = bm.loops.layers.uv[layer]
                badset = set(closed)
                for isl in _islands(bm, lay, use_seams=True):
                    if _angle_error(isl, lay) > 12.0:
                        badset.update(f.index for f in isl)
                if badset:                      # these fall back to the projection (and its relax step below)
                    for f in bm.faces:
                        f.select = f.index in badset
                    bmesh.update_edit_mesh(me)
                    bpy.ops.uv.smart_project(angle_limit=lim, island_margin=0.0, area_weight=0.0)
                    bpy.ops.mesh.select_all(action="SELECT")
            else:
                bpy.ops.uv.smart_project(angle_limit=math.radians(angle_limit), island_margin=0.0, area_weight=0.0)
            if relax_above > 0 and (not marked or badset):
                bm = bmesh.from_edit_mesh(me)
                lay = bm.loops.layers.uv[layer]
                bad = [isl for isl in _islands(bm, lay) if len(isl) > 1 and _angle_error(isl, lay) > relax_above
                       and (not marked or isl[0].index in badset)]
                if bad:
                    badset = {f.index for isl in bad for f in isl}
                    for f in bm.faces:
                        f.select = f.index in badset
                    bmesh.update_edit_mesh(me)
                    bpy.ops.uv.seams_from_islands(mark_seams=True, mark_sharp=False)
                    bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=0.0)
                    relaxed = len(badset)
                    bpy.ops.mesh.select_all(action="SELECT")
            bm = bmesh.from_edit_mesh(me)
            lay = bm.loops.layers.uv[layer]
            mirrored = _unmirror(bm, lay)
            if mirrored:
                bmesh.update_edit_mesh(me)
            bpy.ops.uv.average_islands_scale()
            kw = dict(rotate=rotate, margin_method="SCALED", margin=gap_uv * 1.45, shape_method="CONCAVE")
            if rotate:
                kw["rotate_method"] = "ANY"
            bpy.ops.uv.pack_islands(**kw)
            bpy.ops.object.mode_set(mode="OBJECT")
            if prev_mode != "OBJECT":
                bpy.ops.object.mode_set(mode=prev_mode)
    finally:
        ts.use_uv_select_sync = prev_sync
        if obj.mode == "OBJECT":
            me.edges.foreach_set("use_seam", seams)
            me.update()
        bpy.context.view_layer.objects.active = prev_active
        obj.select_set(False)
        for o in prev_sel:
            o.select_set(True)
    if prev_uv_active and prev_uv_active in me.uv_layers:
        me.uv_layers.active = me.uv_layers[prev_uv_active]
    q = uv_quality(me, layer) or {}
    q["relaxed_faces"] = relaxed
    q["unmirrored_islands"] = mirrored
    q["min_gap_px"] = min_island_gap_px(me, layer, resolution)
    return q


def overlapping_faces(obj, layer):
    """Number of faces whose UVs overlap another face's in `layer` (Blender's own UV overlap test, in Edit Mode).
    Catches stacked or mirrored islands even when the layout is far from full, which the area sum in uv_quality
    cannot. obj must be linked to the view layer. None if the test could not run."""
    me = obj.data
    if obj.type != "MESH" or layer not in me.uv_layers or not len(me.polygons):
        return None
    prev_active = bpy.context.view_layer.objects.active
    prev_sel = [o for o in bpy.context.view_layer.objects if o.select_get()]
    prev_uv = me.uv_layers.active.name if me.uv_layers.active else None
    ts = bpy.context.scene.tool_settings
    prev_sync = ts.use_uv_select_sync
    count = None
    try:
        for o in prev_sel:
            o.select_set(False)
        obj.select_set(True)
        me.uv_layers.active = me.uv_layers[layer]
        with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj],
                                       selected_editable_objects=[obj]):
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.mode_set(mode="EDIT")
            try:
                ts.use_uv_select_sync = True
                bpy.ops.mesh.reveal()
                bpy.ops.mesh.select_mode(type="FACE")
                bpy.ops.mesh.select_all(action="DESELECT")
                bpy.ops.uv.select_overlap()
                bm = bmesh.from_edit_mesh(me)
                count = sum(1 for f in bm.faces if f.select)
                bpy.ops.mesh.select_all(action="DESELECT")
            finally:
                bpy.ops.object.mode_set(mode="OBJECT")
    except RuntimeError:
        count = None
    finally:
        ts.use_uv_select_sync = prev_sync
        if prev_uv and prev_uv in me.uv_layers:
            me.uv_layers.active = me.uv_layers[prev_uv]
        obj.select_set(False)
        for o in prev_sel:
            o.select_set(True)
        bpy.context.view_layer.objects.active = prev_active
    return count


def refine_overlap(obj, layer, quality):
    """Add the exact overlap count to a uv_quality dict (and set 'overlap' when faces really overlap)."""
    if quality is None or quality.get("out_of_01"):
        return quality
    n = overlapping_faces(obj, layer)
    if n is not None:
        quality["overlap_faces"] = n
        quality["overlap"] = bool(quality["overlap"] or n > 0)
    return quality


def pack_together(objs, layer=GAME_UV, resolution=1024, margin_px=8, unit_scale=1.0):
    """Pack the `layer` UVs of several objects into one shared 0..1 square, all at the same texel density (object
    scale counted). Each object must already have its own layout in `layer`. Returns stats."""
    gap_uv = 2.0 * margin_px / resolution
    for o in objs:
        d = texel_density(o.data, layer, 1.0, o.matrix_world, unit_scale)      # UV units per metre
        if not d:
            continue
        lay = o.data.uv_layers[layer]
        uv = np.empty(len(o.data.loops) * 2, np.float32)
        lay.data.foreach_get("uv", uv)
        lay.data.foreach_set("uv", (uv / d).astype(np.float32))
        o.data.uv_layers.active = lay
    prev_active = bpy.context.view_layer.objects.active
    prev_sel = [o for o in bpy.context.view_layer.objects if o.select_get()]
    ts = bpy.context.scene.tool_settings
    prev_sync = ts.use_uv_select_sync
    for o in prev_sel:
        o.select_set(False)
    for o in objs:
        o.select_set(True)
    try:
        with bpy.context.temp_override(active_object=objs[0], object=objs[0], selected_objects=list(objs),
                                       selected_editable_objects=list(objs)):
            bpy.context.view_layer.objects.active = objs[0]
            bpy.ops.object.mode_set(mode="EDIT")          # multi-object edit mode: all of objs
            try:
                ts.use_uv_select_sync = True
                bpy.ops.mesh.reveal()
                bpy.ops.mesh.select_mode(type="FACE")
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.uv.pack_islands(rotate=True, rotate_method="ANY", margin_method="SCALED",
                                        margin=gap_uv * 1.45, shape_method="CONCAVE", scale=True)
            finally:
                bpy.ops.object.mode_set(mode="OBJECT")
    finally:
        ts.use_uv_select_sync = prev_sync
        for o in objs:
            o.select_set(False)
        for o in prev_sel:
            o.select_set(True)
        bpy.context.view_layer.objects.active = prev_active
    dens = [texel_density(o.data, layer, resolution, o.matrix_world, unit_scale) for o in objs]
    dens = [d for d in dens if d]
    area = sum((uv_quality(o.data, layer) or {}).get("uv_area", 0.0) for o in objs)
    return dict(objects=len(objs), uv_area=round(area, 3),
                texel_density=round(sum(dens) / len(dens), 1) if dens else None,
                density_spread_pct=round(100.0 * (max(dens) - min(dens)) / max(dens), 2) if dens else None)


def min_island_gap_px(mesh, uv_name, resolution=1024, max_segments=40000):
    """Smallest distance between boundary edges of different UV islands, in px at resolution (None if 1 island)."""
    bm = bmesh.new()
    bm.from_mesh(mesh)
    try:
        lay = bm.loops.layers.uv.get(uv_name)
        if lay is None:
            return None
        bm.faces.ensure_lookup_table()
        isl_of = {}
        for k, isl in enumerate(_islands(bm, lay)):
            for f in isl:
                isl_of[f.index] = k
        if len(set(isl_of.values())) < 2:
            return None
        segs = []
        for e in bm.edges:
            ll = e.link_loops
            if len(ll) == 2 and isl_of[ll[0].face.index] == isl_of[ll[1].face.index]:
                l1, l2 = ll
                if (l1[lay].uv - l2.link_loop_next[lay].uv).length < 1e-5 and \
                        (l1.link_loop_next[lay].uv - l2[lay].uv).length < 1e-5:
                    continue
            for l in ll:
                segs.append((isl_of[l.face.index], *l[lay].uv, *l.link_loop_next[lay].uv))
    finally:
        bm.free()
    if not segs or len(segs) > max_segments:
        return None
    s = np.array(segs)
    isl, A, B = s[:, 0].astype(np.int64), s[:, 1:3], s[:, 3:5]
    D = B - A
    dd = np.maximum((D * D).sum(1), 1e-20)
    best = np.inf
    for i in range(0, len(A), 256):
        P = A[i:i + 256, None, :]
        t = np.clip(((P - A[None]) * D[None]).sum(-1) / dd[None], 0.0, 1.0)
        dist = np.linalg.norm(P - (A[None] + t[..., None] * D[None]), axis=-1)
        dist[isl[i:i + 256, None] == isl[None]] = np.inf
        best = min(best, float(dist.min()))
    return None if not np.isfinite(best) else round(best * resolution, 1)


# ----------------------------------------------------------------------------------------------- gap fill
def nearest_index(covered):
    """Jump-flood nearest covered pixel for every pixel. covered: (H, W) bool. Returns flat indices (H*W,)."""
    h, w = covered.shape
    yy, xx = np.mgrid[0:h, 0:w]
    sy = np.where(covered, yy, -1).astype(np.int32)
    sx = np.where(covered, xx, -1).astype(np.int32)
    big = np.int64(1) << 40
    n = 1 << int(math.ceil(math.log2(max(h, w, 2))))
    steps = []
    while n > 1:
        n //= 2
        steps.append(n)
    for step in steps + [1]:          # JFA+1: an extra unit pass fixes most JFA misses
        best_d = np.where(sy >= 0, (sy - yy).astype(np.int64) ** 2 + (sx - xx).astype(np.int64) ** 2, big)
        by, bx = sy.copy(), sx.copy()
        for dy in (-step, 0, step):
            for dx in (-step, 0, step):
                if dy == 0 and dx == 0:
                    continue
                ny = np.roll(sy, (dy, dx), (0, 1)); nx = np.roll(sx, (dy, dx), (0, 1))
                # no wrap-around across the image border
                valid = ny >= 0
                if dy > 0: valid[:dy] = False
                if dy < 0: valid[dy:] = False
                if dx > 0: valid[:, :dx] = False
                if dx < 0: valid[:, dx:] = False
                d = np.where(valid, (ny - yy).astype(np.int64) ** 2 + (nx - xx).astype(np.int64) ** 2, big)
                better = d < best_d
                best_d = np.where(better, d, best_d)
                by = np.where(better, ny, by); bx = np.where(better, nx, bx)
        sy, sx = by, bx
    sy = np.where(sy < 0, 0, sy); sx = np.where(sx < 0, 0, sx)
    return (sy.astype(np.int64) * w + sx).ravel()


def fill_gaps(px, covered, nearest=None):
    """px (H, W, C) float array; every pixel outside `covered` takes the value of its nearest covered pixel."""
    if nearest is None:
        nearest = nearest_index(covered)
    flat = px.reshape(-1, px.shape[-1])
    out = flat[nearest].reshape(px.shape)
    out[covered] = px[covered]
    return out


# ---- v0.9: place faces on a strip of a trim sheet ---------------------------------------------------------------
def fit_to_strip(obj, v_min, v_max, aspect=1.0, turn=False, flip=False, uv_name=None, u_start=0.0):
    """Lay the UV islands of the selected faces (all faces when none is selected) onto one horizontal strip of a
    trim sheet: each island is turned so that its long side runs along U, scaled so that it spans v_min..v_max, and
    moved to start at u_start. The scale along U follows from the faces' real size and the sheet's `aspect` (image
    width / height), so the texels are square whatever the unwrap's own proportions were; U may run past 1, where
    the strip repeats. turn: the short side along U instead. flip: half a turn (upside down). The islands must
    already be unwrapped. Works in Object and Edit Mode.
    Returns the number of islands placed."""
    mesh = obj.data
    edit = obj.mode == "EDIT"
    bm = bmesh.from_edit_mesh(mesh) if edit else bmesh.new()
    if not edit:
        bm.from_mesh(mesh)
    layer = bm.loops.layers.uv.get(uv_name) if uv_name else bm.loops.layers.uv.active
    if layer is None:
        if not edit:
            bm.free()
        raise RuntimeError("The mesh has no UV map")
    faces = [f for f in bm.faces if f.select] or list(bm.faces)
    chosen = set(faces)
    seen, islands = set(), []
    for f0 in faces:                                   # islands: faces joined across edges where the UVs agree
        if f0 in seen:
            continue
        seen.add(f0)
        stack, isl = [f0], []
        while stack:
            f = stack.pop()
            isl.append(f)
            for l in f.loops:
                for o in l.link_loops:                 # the same edge in the neighbouring faces
                    g = o.face
                    if g in seen or g not in chosen:
                        continue
                    a0, a1 = l[layer].uv, l.link_loop_next[layer].uv
                    b0, b1 = o[layer].uv, o.link_loop_next[layer].uv
                    same = ((a0 - b1).length < 1e-5 and (a1 - b0).length < 1e-5) or \
                           ((a0 - b0).length < 1e-5 and (a1 - b1).length < 1e-5)
                    if same:
                        seen.add(g)
                        stack.append(g)
        islands.append(isl)
    world = obj.matrix_world.to_3x3()
    placed = 0
    for isl in islands:
        loops = [l for f in isl for l in f.loops]
        uv = np.array([l[layer].uv[:] for l in loops], np.float64)
        duv = np.array([(l.link_loop_next[layer].uv - l[layer].uv)[:] for l in loops], np.float64)
        length = np.array([(world @ (l.link_loop_next.vert.co - l.vert.co)).length for l in loops], np.float64)
        # the direction most of the edges run in (by their real length) becomes an axis of the strip
        deg = np.degrees(np.arctan2(duv[:, 1], duv[:, 0])) % 180.0
        ok = np.hypot(duv[:, 0], duv[:, 1]) > 1e-9
        if not ok.any():
            continue
        best, best_len = 0.0, -1.0
        for a in np.unique(np.round(deg[ok], 1)):
            near = np.minimum(np.abs(deg - a), 180.0 - np.abs(deg - a)) < 2.0
            total = float(length[near & ok].sum())
            if total > best_len:
                best, best_len = float(a), total
        theta = -math.radians(best)
        c, s_ = math.cos(theta), math.sin(theta)
        turn_m = np.array([[c, s_], [-s_, c]])
        quarter = np.array([[0.0, 1.0], [-1.0, 0.0]])
        rot, drot = uv @ turn_m, duv @ turn_m

        def metres_per_uv(d):
            """Real length of one UV unit along each axis (least squares over the edges): an island that was
            stretched before, for example by an earlier fit, is measured as it is on the model."""
            sol = np.linalg.lstsq(d[ok] ** 2, length[ok] ** 2, rcond=None)[0]
            a2, b2 = (float(x) if x > 1e-12 else 0.0 for x in sol)
            if a2 <= 0.0 or b2 <= 0.0:
                both = math.sqrt(max(a2, b2, 1e-12))
                return both, both
            return math.sqrt(a2), math.sqrt(b2)
        mu, mv = metres_per_uv(drot)
        ext = rot.max(0) - rot.min(0)
        long_along_u = ext[0] * mu >= ext[1] * mv
        if long_along_u == bool(turn):                  # the wrong side runs along U: a quarter turn
            rot, drot = rot @ quarter, drot @ quarter
            mu, mv = metres_per_uv(drot)
        if flip:
            rot = -rot
        lo = rot.min(0)
        ext = rot.max(0) - lo
        if ext[1] * mv < 1e-9:
            continue
        k = (v_max - v_min) / (ext[1] * mv)             # V per metre
        out = np.empty_like(rot)
        out[:, 0] = u_start + (rot[:, 0] - lo[0]) * mu * k / max(aspect, 1e-6)
        out[:, 1] = v_min + (rot[:, 1] - lo[1]) * mv * k
        for l, (u_, v_) in zip(loops, out):
            l[layer].uv = (u_, v_)
        placed += 1
    if edit:
        bmesh.update_edit_mesh(mesh)
    else:
        bm.to_mesh(mesh)
        bm.free()
        mesh.update()
    return placed
