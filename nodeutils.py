# SPDX-License-Identifier: GPL-3.0-or-later
"""Small helpers for building node trees from Python in a way that survives
Blender API changes between 4.2 LTS and 5.x (socket lookup by name/identifier,
interface creation, enum fallbacks)."""

import bpy

GROUP_VERSION = 12  # bump to force rebuilding node groups created by older add-on versions


def _usable(s):
    if getattr(s, "is_unavailable", False):
        return False
    return getattr(s, "enabled", True)


def sock(coll, key, prefer=None):
    """Find a socket in node.inputs/outputs by identifier or name, skipping unavailable ones.
    prefer: optional socket.type ('VALUE', 'RGBA', 'VECTOR', 'GEOMETRY', ...)."""
    if isinstance(key, int):
        return coll[key]
    # identifier matches first, then same-named sockets: on 4.x a multi-type node (Random Value, Switch, ...) keeps
    # one socket per data type, and the plain identifier ("Min") belongs to a type that may be switched off
    cands = [s for s in coll if s.identifier == key]
    cands += [s for s in coll if s.name == key and s.identifier != key]
    if not cands:
        raise KeyError(f"socket '{key}' not found in {[s.name for s in coll]}")
    good = [s for s in cands if _usable(s)] or cands
    if prefer:
        typed = [s for s in good if s.type == prefer]
        if typed:
            return typed[0]
    return good[0]


def set_mode(node, prop, value, socket_name=None):
    """Set an enum that is a node property in 4.x but a Menu input socket in newer versions."""
    try:
        setattr(node, prop, value)
        return
    except (AttributeError, TypeError):
        pass
    name = socket_name or prop.replace("_", " ").title()
    for s in node.inputs:
        if s.name == name and s.type == "MENU":
            for cand in (value, value.title(), value.replace("_", " ").title()):
                try:
                    s.default_value = cand
                    return
                except (TypeError, ValueError):
                    continue
    raise AttributeError(f"cannot set {node.bl_idname}.{prop}={value}")


def eevee_engine_id():
    """'BLENDER_EEVEE_NEXT' on 4.2-4.5, 'BLENDER_EEVEE' on 5.0+."""
    return "BLENDER_EEVEE_NEXT" if bpy.app.version < (5, 0, 0) and bpy.app.version >= (4, 2, 0) else "BLENDER_EEVEE"


def get_group(name, tree_type):
    """Return (group, needs_build). Existing groups from this add-on version are reused; older versions are
    rebuilt in place. Only the nodes inside are thrown away: the Builder re-declares the interface and keeps every
    socket that is still there (same name, direction and type), so the group nodes in existing materials keep
    their links and values, and Geometry Nodes modifiers keep their settings. (Clearing the interface, as before
    0.7.1, gave every socket a new identifier, which disconnected all of that.)"""
    ng = bpy.data.node_groups.get(name)
    if ng is not None and ng.bl_idname == tree_type:
        if ng.get("grit_version", 0) >= GROUP_VERSION and len(ng.nodes):
            return ng, False
        ng.nodes.clear()
    else:
        ng = bpy.data.node_groups.new(name, tree_type)
    ng["grit_version"] = GROUP_VERSION
    ng["grit_generated"] = True
    return ng, True


class Builder:
    """Thin wrapper around a node tree. Values passed where a socket is expected may be
    sockets (linked) or plain Python values (set as default_value)."""

    def __init__(self, tree):
        self.tree = tree
        self.nodes = tree.nodes
        self.links = tree.links
        self._col = 0
        self._row = 0
        # interface sockets from an older build of this group, to be reused by add_input / add_output
        self._old = {}
        self._count = {"INPUT": 0, "OUTPUT": 0}
        self._added = []          # (identifier, default) of inputs that are new in a rebuilt group
        for item in tree.interface.items_tree:
            if getattr(item, "item_type", "") == "SOCKET":
                self._old.setdefault((item.in_out, item.name), []).append(item)
        self._rebuild = bool(self._old)

    # ---- interface -------------------------------------------------------------
    def _socket(self, name, in_out, stype):
        """The existing interface socket of that name, direction and type (its identifier is what outside links
        and modifier values hang on), or a new one. Either way it is moved to the next position, so a rebuilt
        group lists its sockets in the declared order."""
        iface = self.tree.interface
        item = None
        olds = self._old.get((in_out, name))
        while olds and item is None:
            cand = olds.pop(0)
            if cand.socket_type == stype:
                item = cand
            else:
                iface.remove(cand)                       # same name, other type: cannot be kept
        self._fresh = item is None
        if item is None:
            item = iface.new_socket(name, in_out=in_out, socket_type=stype)
        # Blender lists all outputs first, then the inputs, and move() inserts before the given index
        k = self._count[in_out]
        if in_out == "INPUT":
            k += sum(1 for i in iface.items_tree if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "OUTPUT")
        try:
            if item.position != k:
                iface.move(item, k)
        except (RuntimeError, TypeError, AttributeError):
            pass
        self._count[in_out] += 1
        return item

    def add_input(self, name, stype, default=None, mn=None, mx=None, subtype=None, description=""):
        s = self._socket(name, "INPUT", stype)
        if subtype:
            try:
                s.subtype = subtype
            except Exception:
                pass
        if mn is not None and hasattr(s, "min_value"):
            s.min_value = mn
        if mx is not None and hasattr(s, "max_value"):
            s.max_value = mx
        if default is not None and hasattr(s, "default_value"):
            s.default_value = default
        if description:
            s.description = description
        if self._rebuild and self._fresh and default is not None:
            self._added.append((s.identifier, default))
        return s

    def _push_new_defaults(self):
        """A socket added to a group that is already in use shows up on the existing group nodes and modifiers
        with a zero value, not with its default. Give them the default."""
        tree = self.tree
        try:
            tree.interface_update(bpy.context)
        except Exception:
            pass
        owners = [m.node_tree for m in bpy.data.materials if m.node_tree] + list(bpy.data.node_groups)
        for nt in owners:
            for n in nt.nodes:
                if getattr(n, "node_tree", None) == tree:
                    for ident, default in self._added:
                        sk = next((i for i in n.inputs if i.identifier == ident), None)
                        if sk is not None and not sk.is_linked and hasattr(sk, "default_value"):
                            try:
                                sk.default_value = default
                            except (TypeError, ValueError):
                                pass
        if tree.bl_idname == "GeometryNodeTree":
            for ob in bpy.data.objects:
                for md in ob.modifiers:
                    if md.type == "NODES" and md.node_group == tree:
                        for ident, default in self._added:
                            try:
                                props = getattr(md, "properties", None)
                                if props is not None and hasattr(props, "inputs"):      # Blender 5.x
                                    getattr(props.inputs, ident).value = default
                                else:
                                    md[ident] = default
                            except (AttributeError, TypeError, KeyError, ValueError):
                                pass
                        ob.update_tag()

    def add_output(self, name, stype):
        return self._socket(name, "OUTPUT", stype)

    def io(self):
        # every builder declares its sockets before this point: what is left over is no longer part of the group
        for olds in self._old.values():
            for item in olds:
                self.tree.interface.remove(item)
        self._old.clear()
        if self._added:
            self._push_new_defaults()
            self._added = []
        gi = self.node("NodeGroupInput", loc=(-1400, 0))
        go = self.node("NodeGroupOutput", loc=(1400, 0))
        return gi, go

    # ---- nodes -----------------------------------------------------------------
    def node(self, bl_idname, loc=None, inputs=None, label=None, **props):
        n = self.nodes.new(bl_idname)
        for k, v in props.items():
            try:
                setattr(n, k, v)
            except (AttributeError, TypeError) as e:
                print(f"[grit] {bl_idname}.{k}={v!r} not set: {e}")
        if loc is None:
            loc = (-1100 + self._col * 200, 400 - self._row * 160)
            self._row += 1
            if self._row > 6:
                self._row = 0
                self._col += 1
        n.location = loc
        if label:
            n.label = label
        if inputs:
            for k, v in inputs.items():
                self.set(sock(n.inputs, k), v)
        return n

    def set(self, inp, value):
        if value is None:
            return
        if isinstance(value, bpy.types.NodeSocket):
            self.links.new(value, inp)
        else:
            if isinstance(value, (int, float)) and inp.type in ("RGBA",):
                value = (value, value, value, 1.0)
            elif isinstance(value, (int, float)) and inp.type == "VECTOR":
                value = (value, value, value)
            inp.default_value = value

    def link(self, a, b):
        return self.links.new(a, b)

    # ---- maths -----------------------------------------------------------------
    def math(self, op, a, b=None, c=None, clamp=False):
        n = self.node("ShaderNodeMath", operation=op, use_clamp=clamp)
        for i, v in enumerate((a, b, c)):
            if v is not None:
                self.set(n.inputs[i], v)
        return n.outputs[0]

    def add(self, a, b, clamp=False):
        return self.math("ADD", a, b, clamp=clamp)

    def sub(self, a, b, clamp=False):
        return self.math("SUBTRACT", a, b, clamp=clamp)

    def mul(self, a, b, clamp=False):
        return self.math("MULTIPLY", a, b, clamp=clamp)

    def vmath(self, op, a, b=None, scale=None):
        n = self.node("ShaderNodeVectorMath", operation=op)
        if a is not None:
            self.set(n.inputs[0], a)
        if b is not None:
            self.set(n.inputs[1], b)
        if scale is not None:
            self.set(sock(n.inputs, "Scale"), scale)
        out = n.outputs[1] if op in ("DOT_PRODUCT", "LENGTH", "DISTANCE") else n.outputs[0]
        return out

    def map_range(self, v, fmin, fmax, tmin=0.0, tmax=1.0, clamp=True, interp="LINEAR"):
        n = self.node("ShaderNodeMapRange", clamp=clamp, interpolation_type=interp)
        n.data_type = "FLOAT"
        for key, val in (("Value", v), ("From Min", fmin), ("From Max", fmax), ("To Min", tmin), ("To Max", tmax)):
            self.set(sock(n.inputs, key, prefer="VALUE"), val)
        return sock(n.outputs, "Result", prefer="VALUE")

    def mix(self, fac, a, b, data_type="RGBA", blend="MIX", clamp_result=False):
        n = self.node("ShaderNodeMix")
        n.data_type = data_type
        if data_type == "RGBA":
            n.blend_type = blend
            n.clamp_result = clamp_result
        suffix = {"RGBA": "Color", "FLOAT": "Float", "VECTOR": "Vector"}[data_type]
        self.set(sock(n.inputs, "Factor_Float"), fac)
        self.set(sock(n.inputs, "A_" + suffix), a)
        self.set(sock(n.inputs, "B_" + suffix), b)
        return sock(n.outputs, "Result_" + suffix)

    def lerp(self, fac, a, b):
        return self.mix(fac, a, b, data_type="FLOAT")

    def sep_xyz(self, v):
        n = self.node("ShaderNodeSeparateXYZ")
        self.set(n.inputs[0], v)
        return n.outputs[0], n.outputs[1], n.outputs[2]

    def comb_xyz(self, x, y, z=0.0):
        n = self.node("ShaderNodeCombineXYZ")
        for i, v in enumerate((x, y, z)):
            self.set(n.inputs[i], v)
        return n.outputs[0]

    def to_bw(self, c):
        n = self.node("ShaderNodeRGBToBW")
        self.set(n.inputs[0], c)
        return n.outputs[0]


def find_principled(mat):
    """Principled BSDF feeding the active material output (or any principled)."""
    nt = mat.node_tree
    out = None
    for n in nt.nodes:
        if n.bl_idname == "ShaderNodeOutputMaterial" and n.is_active_output:
            out = n
            break
    if out and out.inputs["Surface"].is_linked:
        n = out.inputs["Surface"].links[0].from_node
        if n.bl_idname == "ShaderNodeBsdfPrincipled":
            return n, out
    for n in nt.nodes:
        if n.bl_idname == "ShaderNodeBsdfPrincipled":
            return n, out
    return None, out


def ensure_material(obj, name="Grit Material"):
    """Active material of obj with a Principled BSDF; creates one if needed."""
    mat = obj.active_material
    if mat is None:
        mat = bpy.data.materials.new(name)
        if obj.data and hasattr(obj.data, "materials"):
            obj.data.materials.append(mat)
        obj.active_material = mat
    if hasattr(mat, "use_nodes") and not mat.use_nodes:
        try:
            mat.use_nodes = True
        except Exception:
            pass
    if mat.node_tree is None:
        # Blender 5.x materials always have node trees; this is a 4.x fallback.
        mat.use_nodes = True
    bsdf, out = find_principled(mat)
    nt = mat.node_tree
    if out is None:
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        out.location = (400, 0)
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (0, 0)
        nt.links.new(bsdf.outputs[0], out.inputs["Surface"])
    return mat, bsdf, out


def source_of(inp):
    """Socket currently linked into inp, or its default value."""
    if inp.is_linked:
        return inp.links[0].from_socket
    v = inp.default_value
    try:
        return tuple(v)
    except TypeError:
        return v
