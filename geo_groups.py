# SPDX-License-Identifier: GPL-3.0-or-later
"""Geometry Nodes modifier groups."""

import bpy
from .nodeutils import Builder, get_group, sock

NG_EDGE_ATTR = "Grit Edge Attribute"  # v0.1 point-domain mask (legacy, needs vertex density)
NG_GREEBLES = "Grit Greebles"
NG_EDGE_DIST = "Grit Edge Distance"
NG_STREAKS = "Grit Gravity Streaks"
NG_ERODE = "Grit Erode Edges"
NG_PIPE_RUN = "Grit Pipe Run"
NG_PANEL_CELLS = "Grit Panel Cells"
NG_BEVEL = "Grit Shading Bevel"   # v0.8: bevel from normals alone

EDGE_ATTR = "grit_edge"
CAVITY_ATTR = "grit_cavity"
GREEBLE_ATTR = "grit_greeble"
# v0.2 attributes (encoding compatible with PDL spec v0.6 pdl_edge_d / pdl_cav_d: 1 + distance, 0 = missing)
EDGE_D_ATTR = "grit_edge_d"        # CORNER FLOAT_COLOR, 1 + distance to the face's 4 most convex edges / weight
CAV_D_ATTR = "grit_cav_d"          # CORNER FLOAT_COLOR, same for concave edges
FACE_SIZE_ATTR = "grit_face_size"  # FACE FLOAT, 2 * area / perimeter (inradius-like size)
PROTRUSION_ATTR = "grit_protrusion"  # POINT FLOAT, 0.5 = flat, >0.5 sticks out (0 = missing)
MAT_BORDER_ATTR = "grit_mat_border"   # v0.3: POINT float, 1 at material borders (EEVEE-safe mask)
STREAK_ATTR = "grit_streak"        # POINT FLOAT 0..1, gravity streak strength
SRC_DIST_ATTR = "pdl_src_dist"   # POINT FLOAT, distance to the streak source (PDL spec name)
ERODED_ATTR = "grit_eroded"        # POINT FLOAT 0..1, how much the GN erosion moved the point
PIPE_ID_ATTR = "grit_pipe_id"      # FACE INT, pipe index in a Pipe Run (clamps = -1)
PANEL_ID_ATTR = "pdl_panel_id"   # FACE INT
PANEL_UV_ATTR = "pdl_panel_uv"   # CORNER FLOAT2, 0..1 inside each panel
SEAM_D_ATTR = "grit_seam_d"        # CORNER FLOAT_COLOR, 1 + distance to panel seams
BEVEL_ATTR = "grit_bevel"          # CORNER FLOAT, 1 on a bevelled edge, 0 where the bevel ends
TRIM_UV = "UVMap"                # trim-sheet UV written by Pipe Run (corner FLOAT2 = UV map)
UNIQUE_UV = "UVUnique"           # non-overlapping 0..1 layout written by Pipe Run (for unique bakes)


def _modifier(ng):
    if hasattr(ng, "is_modifier"):
        ng.is_modifier = True


HAS_SET_NORMAL = hasattr(bpy.types, "GeometryNodeSetMeshNormal")      # Blender 4.5+


def subdivide_keep_shading(b, mesh, level, keep):
    """Subdivide Mesh (simple) that leaves the shading as it was. Returns the mesh socket.

    Simple subdivision adds points inside every face. Their normals are the flat face normal, so on a smooth-shaded
    mesh each face turns flat in the middle and only the outermost row of new faces still blends towards the
    neighbour: a narrow shading bevel along every smooth edge. To avoid that, the corner normals are captured before
    the subdivision (which interpolates them across each face, exactly as smooth shading does) and written back as
    custom normals. They include the mesh's sharp edges, so the modifier has to sit AFTER 'Smooth by Angle'
    (materials.order_modifiers does that). keep = a boolean socket: off gives the plain subdivision.
    Blender 4.2 has no Set Mesh Normal node: there the plain subdivision is all there is."""
    if not HAS_SET_NORMAL:
        sub = b.node("GeometryNodeSubdivideMesh", inputs={"Mesh": mesh, "Level": level})
        return sock(sub.outputs, "Mesh")
    cap = b.node("GeometryNodeCaptureAttribute", domain="CORNER")
    cap.capture_items.new("VECTOR", "Shading Normal")
    nrm = b.node("GeometryNodeInputNormal")
    if hasattr(nrm, "legacy_corner_normals"):
        nrm.legacy_corner_normals = False
    b.link(mesh, sock(cap.inputs, "Geometry"))
    b.link(sock(nrm.outputs, "Normal"), sock(cap.inputs, "Shading Normal"))
    sub = b.node("GeometryNodeSubdivideMesh", inputs={"Mesh": sock(cap.outputs, "Geometry"), "Level": level})
    setn = b.node("GeometryNodeSetMeshNormal", mode="FREE", domain="CORNER")
    b.link(sock(sub.outputs, "Mesh"), sock(setn.inputs, "Mesh"))
    b.link(b.vmath("NORMALIZE", sock(cap.outputs, "Shading Normal")), sock(setn.inputs, "Custom Normal"))
    sw = b.node("GeometryNodeSwitch", input_type="GEOMETRY")
    b.link(b.mul(b.math("GREATER_THAN", level, 0.5), b.math("GREATER_THAN", keep, 0.5)), sock(sw.inputs, "Switch"))
    b.link(sock(sub.outputs, "Mesh"), sock(sw.inputs, "False", prefer="GEOMETRY"))
    b.link(setn.outputs[0], sock(sw.inputs, "True", prefer="GEOMETRY"))
    return sw.outputs[0]


def reorder_users(ng):
    """After a subdividing group was (re)built: every object that uses it gets its Grit modifiers behind 'Smooth by
    Angle'. Without that, Keep Shading would read the normals before the sharp edges exist and smooth them away."""
    from . import materials
    for ob in bpy.data.objects:
        if any(md.type == "NODES" and md.node_group == ng for md in ob.modifiers):
            materials.order_modifiers(ob)


KEEP_SHADING_TIP = ("Subdividing adds points inside the faces, which flattens smooth shading into facets with a "
                    "narrow shading bevel along their edges. On: the object is shaded as before the subdivision "
                    "(Blender 4.5+; the modifier must come after Smooth by Angle). Off: keep the facet look")


def edge_attribute():
    ng, build = get_group(NG_EDGE_ATTR, "GeometryNodeTree")
    if not build:
        return ng
    _modifier(ng)
    b = Builder(ng)
    ng.description = ("Stores a convex edge mask ('grit_edge') and a concave cavity mask ('grit_cavity') as point attributes "
                      "(distance to sharp edges), so edge wear and grime also work in EEVEE, where the Bevel node "
                      "is not available. Low-poly meshes need some Subdivide levels for a smooth mask")
    b.add_input("Geometry", "NodeSocketGeometry")
    b.add_input("Subdivide", "NodeSocketInt", 0, 0, 6, description="Extra resolution for low-poly meshes (simple, no smoothing)")
    b.add_input("Angle Threshold", "NodeSocketFloat", 0.35, 0.0, 3.1416, "ANGLE",
                "Edges sharper than this count as edges (bevel segments usually exceed ~20 degrees)")
    b.add_input("Edge Width", "NodeSocketFloat", 0.08, 0.0, 100.0, "DISTANCE")
    b.add_input("Cavity Width", "NodeSocketFloat", 0.15, 0.0, 100.0, "DISTANCE")
    b.add_input("Keep Shading", "NodeSocketBool", True, description=KEEP_SHADING_TIP)   # last: older inputs keep their ids
    b.add_output("Geometry", "NodeSocketGeometry")
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)
    mesh = subdivide_keep_shading(b, I("Geometry"), I("Subdivide"), I("Keep Shading"))
    ea = b.node("GeometryNodeInputMeshEdgeAngle")
    signed = sock(ea.outputs, "Signed Angle")
    geo = mesh
    for name, sel, width in ((EDGE_ATTR, b.math("GREATER_THAN", signed, I("Angle Threshold")), I("Edge Width")),
                             (CAVITY_ATTR, b.math("LESS_THAN", signed, b.mul(I("Angle Threshold"), -1.0)), I("Cavity Width"))):
        sep = b.node("GeometryNodeSeparateGeometry", domain="EDGE")
        b.link(mesh, sep.inputs[0])
        b.link(sel, sock(sep.inputs, "Selection"))
        edges = sock(sep.outputs, "Selection")
        prox = b.node("GeometryNodeProximity", target_element="EDGES")
        b.link(edges, sock(prox.inputs, "Target" if any(x.name == "Target" for x in prox.inputs) else "Geometry"))
        dist = sock(prox.outputs, "Distance")
        size = b.node("GeometryNodeAttributeDomainSize", component="MESH")
        b.link(edges, size.inputs[0])
        has = b.math("GREATER_THAN", sock(size.outputs, "Edge Count"), 0.5)
        mask = b.mul(b.map_range(dist, 0.0, width, 1.0, 0.0, interp="SMOOTHSTEP"), has)
        st = b.node("GeometryNodeStoreNamedAttribute", data_type="FLOAT", domain="POINT", inputs={"Name": name})
        b.link(geo, st.inputs[0])
        b.link(mask, sock(st.inputs, "Value", prefer="VALUE"))
        geo = st.outputs[0]
    b.link(geo, sock(go.inputs, "Geometry"))
    reorder_users(ng)
    return ng


def greebles():
    ng, build = get_group(NG_GREEBLES, "GeometryNodeTree")
    if not build:
        return ng
    _modifier(ng)
    b = Builder(ng)
    ng.description = ("Hard-surface greebles: random inset/extruded panels plus scattered kitbash parts "
                      "(built-in primitives or a user collection) with a density mask")
    b.add_input("Geometry", "NodeSocketGeometry")
    b.add_input("Seed", "NodeSocketInt", 0)
    b.add_input("Panel Subdivisions", "NodeSocketInt", 2, 0, 6)
    b.add_input("Panel Probability", "NodeSocketFloat", 0.3, 0.0, 1.0, "FACTOR")
    b.add_input("Extrude Min", "NodeSocketFloat", 0.01, -1.0, 1.0, "DISTANCE")
    b.add_input("Extrude Max", "NodeSocketFloat", 0.05, -1.0, 1.0, "DISTANCE")
    b.add_input("Inset", "NodeSocketFloat", 0.8, 0.0, 1.0, "FACTOR", "Scale of the extruded panel tops")
    b.add_input("Density Mask", "NodeSocketFloat", 1.0, 0.0, 1.0, "FACTOR",
                "Field: use the attribute toggle in the modifier to drive it from a vertex group")
    b.add_input("Scatter Density", "NodeSocketFloat", 40.0, 0.0, 100000.0)
    b.add_input("Scale Min", "NodeSocketFloat", 0.03, 0.0, 100.0)
    b.add_input("Scale Max", "NodeSocketFloat", 0.08, 0.0, 100.0)
    b.add_input("Use Collection", "NodeSocketBool", False)
    b.add_input("Collection", "NodeSocketCollection")
    b.add_input("Greeble Material Index", "NodeSocketInt", 0, 0, 32767)
    b.add_output("Geometry", "NodeSocketGeometry")
    gi, go = b.io()
    I = lambda n: sock(gi.outputs, n)

    def rnd(dtype, seed_off, **vals):
        n = b.node("FunctionNodeRandomValue", data_type=dtype)
        pref = {"FLOAT": "VALUE", "INT": "INT", "BOOLEAN": None}[dtype]
        for k, v in vals.items():
            b.set(sock(n.inputs, k, prefer=pref), v)
        b.set(sock(n.inputs, "Seed"), b.math("ADD", I("Seed"), seed_off))
        out = [s for s in n.outputs if (getattr(s, "enabled", True) and not getattr(s, "is_unavailable", False))]
        return out[0]

    sub = b.node("GeometryNodeSubdivideMesh", inputs={"Mesh": I("Geometry"), "Level": I("Panel Subdivisions")})
    sel = rnd("BOOLEAN", 0, Probability=b.mul(I("Panel Probability"), I("Density Mask")))
    ext = b.node("GeometryNodeExtrudeMesh", mode="FACES", inputs={
        "Mesh": sock(sub.outputs, "Mesh"), "Selection": sel,
        "Offset Scale": rnd("FLOAT", 1, Min=I("Extrude Min"), Max=I("Extrude Max")), "Individual": True})
    sc = b.node("GeometryNodeScaleElements", domain="FACE", inputs={
        "Geometry": sock(ext.outputs, "Mesh"), "Selection": sock(ext.outputs, "Top"), "Scale": I("Inset")})
    panels = sc.outputs[0]

    # scatter on the original surface. RANDOM mode has no usable 'Density Factor' socket (Poisson only), so the
    # mask is multiplied into the density
    dist = b.node("GeometryNodeDistributePointsOnFaces", distribute_method="RANDOM", inputs={
        "Mesh": I("Geometry"), "Density": b.mul(I("Scatter Density"), I("Density Mask")),
        "Seed": b.math("ADD", I("Seed"), 3)})
    cube = b.node("GeometryNodeMeshCube", inputs={"Size": (1.0, 1.0, 1.0)})
    slab = b.node("GeometryNodeMeshCube", inputs={"Size": (1.6, 0.8, 0.35)})
    cyl = b.node("GeometryNodeMeshCylinder", inputs={"Vertices": 12, "Radius": 0.35, "Depth": 1.0})
    pipe = b.node("GeometryNodeMeshCylinder", inputs={"Vertices": 8, "Radius": 0.12, "Depth": 2.5})
    tr = b.node("GeometryNodeTransform", inputs={"Geometry": sock(pipe.outputs, "Mesh"), "Rotation": (0.0, 1.5708, 0.0)})
    g2i = b.node("GeometryNodeGeometryToInstance")
    for s in (sock(cube.outputs, "Mesh"), sock(slab.outputs, "Mesh"), sock(cyl.outputs, "Mesh"), tr.outputs[0]):
        b.link(s, g2i.inputs[0])
    ci = b.node("GeometryNodeCollectionInfo", transform_space="ORIGINAL",
                inputs={"Collection": I("Collection"), "Separate Children": True, "Reset Children": True})
    sw = b.node("GeometryNodeSwitch", input_type="GEOMETRY")
    b.link(I("Use Collection"), sock(sw.inputs, "Switch"))
    b.link(g2i.outputs[0], sock(sw.inputs, "False", prefer="GEOMETRY"))
    b.link(sock(ci.outputs, "Instances"), sock(sw.inputs, "True", prefer="GEOMETRY"))
    iop = b.node("GeometryNodeInstanceOnPoints", inputs={
        "Points": sock(dist.outputs, "Points"), "Instance": sw.outputs[0], "Pick Instance": True,
        "Instance Index": rnd("INT", 4, Min=0, Max=1000),
        "Rotation": sock(dist.outputs, "Rotation"),
        "Scale": rnd("FLOAT", 5, Min=I("Scale Min"), Max=I("Scale Max"))})
    real = b.node("GeometryNodeRealizeInstances", inputs={"Geometry": iop.outputs[0]})
    st = b.node("GeometryNodeStoreNamedAttribute", data_type="FLOAT", domain="FACE", inputs={"Name": GREEBLE_ATTR})
    b.link(real.outputs[0], st.inputs[0])
    b.set(sock(st.inputs, "Value", prefer="VALUE"), 1.0)
    join = b.node("GeometryNodeJoinGeometry")
    b.link(st.outputs[0], join.inputs[0])
    b.link(panels, join.inputs[0])
    # set the index after joining: primitives carry no material slots, Join would map them to an empty slot
    na = b.node("GeometryNodeInputNamedAttribute", data_type="FLOAT", inputs={"Name": GREEBLE_ATTR})
    sel = b.math("GREATER_THAN", sock(na.outputs, "Attribute", prefer="VALUE"), 0.5)
    smi = b.node("GeometryNodeSetMaterialIndex", inputs={"Geometry": join.outputs[0], "Selection": sel,
                                                         "Material Index": I("Greeble Material Index")})
    b.link(smi.outputs[0], sock(go.inputs, "Geometry"))
    return ng


def build_all():
    groups = [edge_attribute(), greebles(), edge_distance(), gravity_streaks(), erode_edges(), pipe_run(), panel_cells(),
              shading_bevel()]
    return [g for g in groups if g is not None]            # Shading Bevel needs Blender 4.5+


def add_modifier(obj, group, name=None):
    mod = obj.modifiers.new(name or group.name, "NODES")
    mod.node_group = group
    return mod


def modifier_input(mod, name):
    """(owner, property path) for layout.prop() and reading of a Geometry Nodes modifier input, or None."""
    for item in mod.node_group.interface.items_tree:
        if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" and item.name == name:
            props = getattr(mod, "properties", None)
            if props is not None and hasattr(props, "inputs"):  # Blender 5.x
                return getattr(props.inputs, item.identifier), "value"
            return mod, f'["{item.identifier}"]'
    return None


def get_modifier_input(mod, name):
    found = modifier_input(mod, name)
    if found is None:
        return None
    owner, path = found
    return owner.value if path == "value" else mod[path[2:-2]]


def set_modifier_input(mod, name, value):
    """Set a Geometry Nodes modifier input by interface name."""
    for item in mod.node_group.interface.items_tree:
        if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" and item.name == name:
            props = getattr(mod, "properties", None)
            if props is not None and hasattr(props, "inputs"):  # Blender 5.x modifier interface
                getattr(props.inputs, item.identifier).value = value
            else:  # Blender 4.x: ID properties on the modifier
                mod[item.identifier] = value
            mod.id_data.update_tag()  # property writes do not always trigger re-evaluation
            return True
    return False


# v0.2 groups live in geo_v02.py (imported last: they use the constants above)
from .geo_v02 import edge_distance, gravity_streaks, erode_edges, pipe_run, panel_cells  # noqa: E402,F401
from .geo_bevel import shading_bevel  # noqa: E402,F401
