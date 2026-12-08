"""Node graphs: read and edit shader / world / geometry-node / compositor trees from a plain JSON spec."""
import difflib

import bpy

from .. import helpers as h
from ..cmdutil import get_obj, lookup, need, to_plain
from ..core.registry import CommandError, command

SOCKET_TYPES = {
    "float": "NodeSocketFloat", "int": "NodeSocketInt", "bool": "NodeSocketBool", "vector": "NodeSocketVector",
    "color": "NodeSocketColor", "geometry": "NodeSocketGeometry", "object": "NodeSocketObject",
    "material": "NodeSocketMaterial", "string": "NodeSocketString", "collection": "NodeSocketCollection",
    "image": "NodeSocketImage", "rotation": "NodeSocketRotation", "matrix": "NodeSocketMatrix",
}
TREE_TYPES = {"shader": "ShaderNodeTree", "geometry": "GeometryNodeTree", "compositor": "CompositorNodeTree",
              "texture": "TextureNodeTree"}


def tree_from(target, create=False):
    """target: {"material": n} | {"world": n|true} | {"node_group": n} | {"compositor": true}  ->  NodeTree"""
    if not isinstance(target, dict) or len(target) != 1:
        raise CommandError("BadTarget", 'target must be one of {"material": name}, {"world": name|true}, '
                                        '{"node_group": name}, {"compositor": true}')
    (kind, val), = target.items()
    if kind == "material":
        m = lookup(bpy.data.materials, val, "Material")
        if getattr(m, "node_tree", None) is None:
            try:
                m.use_nodes = True
            except Exception:  # noqa: BLE001
                pass
        return m.node_tree
    if kind == "world":
        w = bpy.data.worlds.get(val) if isinstance(val, str) else bpy.context.scene.world
        if w is None:
            if not create:
                raise CommandError("NoSuchWorld", "scene has no world; use world_set to create one")
            w = bpy.data.worlds.new("World")
            bpy.context.scene.world = w
        if getattr(w, "node_tree", None) is None:
            try:
                w.use_nodes = True
            except Exception:  # noqa: BLE001
                pass
        return w.node_tree
    if kind == "node_group":
        return lookup(bpy.data.node_groups, val, "NodeGroup")
    if kind == "compositor":
        sc = bpy.context.scene
        tree = getattr(sc, "compositing_node_group", None)
        if tree is None:
            if hasattr(sc, "compositing_node_group"):  # Blender 5.x: the compositor is an assignable node group
                tree = bpy.data.node_groups.new("Compositing", "CompositorNodeTree")
                sc.compositing_node_group = tree
            else:
                sc.use_nodes = True
                tree = sc.node_tree
        return tree
    raise CommandError("BadTarget", f"unknown target kind {kind!r}", valid=["material", "world", "node_group", "compositor"])


def _sock(s):
    d = {"name": s.name, "id": s.identifier, "type": s.type, "linked": s.is_linked}
    if hasattr(s, "default_value") and not s.is_linked:
        try:
            d["value"] = to_plain(s.default_value)
        except Exception:  # noqa: BLE001
            pass
    return d


_SKIP_PROPS = {"rna_type", "name", "label", "location", "width", "height", "dimensions", "inputs", "outputs", "parent",
               "select", "show_options", "show_preview", "show_texture", "hide", "mute", "internal_links", "color",
               "use_custom_color", "width_hidden", "bl_idname", "bl_label", "bl_description", "bl_icon",
               "bl_static_type", "bl_width_default", "bl_width_min", "bl_width_max", "bl_height_default",
               "bl_height_min", "bl_height_max", "type", "location_absolute", "warning_propagation"}


def dump_node(n, full=True):
    d = {"name": n.name, "type": n.bl_idname, "label": n.label or None, "location": [round(n.location.x), round(n.location.y)]}
    if full:
        d["inputs"] = [_sock(s) for s in n.inputs if s.enabled]
        d["outputs"] = [_sock(s) for s in n.outputs if s.enabled]
        props = {}
        for p in n.bl_rna.properties:
            if p.identifier in _SKIP_PROPS or p.type in ("COLLECTION",):
                continue
            try:
                v = getattr(n, p.identifier)
            except Exception:  # noqa: BLE001
                continue
            props[p.identifier] = getattr(v, "name", None) if p.type == "POINTER" else to_plain(v)
        if props:
            d["props"] = {k: v for k, v in props.items() if v is not None}
    return d


def dump_tree(tree, full=True):
    out = {"name": tree.name, "tree_type": tree.bl_idname,
           "nodes": [dump_node(n, full) for n in tree.nodes],
           "links": [{"from": f"{l.from_node.name}.{l.from_socket.identifier}", "to": f"{l.to_node.name}.{l.to_socket.identifier}",
                      "from_name": l.from_socket.name, "to_name": l.to_socket.name} for l in tree.links]}
    iface = getattr(tree, "interface", None)
    if iface is not None:
        out["interface"] = [{"name": i.name, "in_out": getattr(i, "in_out", None), "socket_type": getattr(i, "socket_type", None),
                             "id": getattr(i, "identifier", None)} for i in iface.items_tree if i.item_type == "SOCKET"]
    return out


@command("node_tree_get")
def node_tree_get(params):
    tree = tree_from(params.get("target"), create=False)
    d = dump_tree(tree, bool(params.get("full", True)))
    lim = int(params.get("limit", 200))
    if len(d["nodes"]) > lim:
        d["nodes"], d["truncated"] = d["nodes"][:lim], True
    return d


def _find_socket(node, key, outputs):
    socks = node.outputs if outputs else node.inputs
    if isinstance(key, int) or (isinstance(key, str) and key.startswith("#")):
        i = int(str(key).lstrip("#"))
        if 0 <= i < len(socks):
            return socks[i]
    for s in socks:
        if s.identifier == key or s.name == key:
            return s
    names = [s.name for s in socks if s.enabled]
    raise CommandError("NoSuchSocket", f"{node.name!r} has no {'output' if outputs else 'input'} socket {key!r}",
                       available=names, suggestions=difflib.get_close_matches(str(key), names, n=3))


def _node(tree, name):
    n = tree.nodes.get(name)
    if n is None:
        raise CommandError("NoSuchNode", f"no node named {name!r}", available=[x.name for x in tree.nodes][:50],
                           suggestions=difflib.get_close_matches(str(name), [x.name for x in tree.nodes], n=3))
    return n


def _set_socket(sock, value):
    from ..cmdutil import h as _h
    dv = sock.default_value
    if isinstance(value, str) and value.startswith("#") and len(value) in (4, 7):
        value = list(_h.srgb(value)) + ([1.0] if len(dv) == 4 else [])
    if hasattr(dv, "__len__") and not isinstance(dv, str):
        value = list(value)
        if len(value) == 3 and len(dv) == 4:
            value.append(1.0)
        sock.default_value = value
    elif sock.type == "BOOLEAN":
        sock.default_value = bool(value)
    elif sock.type in ("INT",):
        sock.default_value = int(value)
    elif sock.type in ("VALUE",):
        sock.default_value = float(value)
    elif sock.type in ("OBJECT", "MATERIAL", "COLLECTION", "IMAGE"):
        coll = {"OBJECT": bpy.data.objects, "MATERIAL": bpy.data.materials, "COLLECTION": bpy.data.collections,
                "IMAGE": bpy.data.images}[sock.type]
        sock.default_value = None if value is None else lookup(coll, value, sock.type.title())
    else:
        sock.default_value = value


def _set_node_props(node, props):
    for k, v in (props or {}).items():
        if not hasattr(node, k):
            raise CommandError("NoSuchProperty", f"{node.bl_idname} has no property {k!r}",
                               suggestions=difflib.get_close_matches(k, [p.identifier for p in node.bl_rna.properties], n=3))
        prop = node.bl_rna.properties[k]
        if prop.type == "POINTER" and isinstance(v, str):
            fixed = prop.fixed_type.identifier
            if fixed == "Image":
                v = bpy.data.images.get(v) or bpy.data.images.load(bpy.path.abspath(v))
            else:
                from ..cmdutil import ID_COLLECTIONS
                v = lookup(getattr(bpy.data, ID_COLLECTIONS.get(fixed, "objects")), v, fixed)
        elif prop.type == "ENUM":
            items = [e.identifier for e in prop.enum_items]
            if v not in items:
                raise CommandError("BadValue", f"{k}: {v!r} is not valid for {node.bl_idname}", valid=items)
        setattr(node, k, v)


@command("node_tree_edit")
def node_tree_edit(params):
    """Spec: {target, clear?, nodes:[{name?,type,location?,label?,props?,inputs?}], set:[{node,socket,value}],
    links:[{from:"Node.Socket", to:"Node.Socket"}], remove:[names]}. Added nodes are rolled back if the spec is invalid."""
    tree = tree_from(params.get("target"), create=True)
    created = []
    try:
        if params.get("clear"):
            tree.nodes.clear()
        for name in params.get("remove") or []:
            tree.nodes.remove(_node(tree, name))
        for spec in params.get("nodes") or []:
            ntype = spec.get("type")
            try:
                n = tree.nodes.new(ntype)
            except Exception as e:  # noqa: BLE001
                raise CommandError("BadNodeType", f"cannot create node {ntype!r} in a {tree.bl_idname}: {e}",
                                   hint="use blender_node_types to search valid node type ids")
            created.append(n)
            if spec.get("name"):
                n.name = spec["name"]
            if spec.get("label"):
                n.label = spec["label"]
            if spec.get("location"):
                n.location = spec["location"][:2]
            _set_node_props(n, spec.get("props"))
            for sk, sv in (spec.get("inputs") or {}).items():
                _set_socket(_find_socket(n, sk, False), sv)
        for s in params.get("set") or []:
            _set_socket(_find_socket(_node(tree, s["node"]), s["socket"], False), s["value"])
        for lk in params.get("links") or []:
            fn, _, fs = str(lk["from"]).rpartition(".")
            tn, _, ts = str(lk["to"]).rpartition(".")
            tree.links.new(_find_socket(_node(tree, fn), fs, True), _find_socket(_node(tree, tn), ts, False))
    except CommandError as e:
        for n in created:
            try:
                tree.nodes.remove(n)
            except Exception:  # noqa: BLE001
                pass
        e.details["rolled_back_nodes"] = len(created)
        raise
    return {"tree": tree.name, "nodes_added": [n.name for n in created], "node_count": len(tree.nodes), "link_count": len(tree.links)}


@command("node_tree_create")
def node_tree_create(params):
    kind = str(params.get("kind", "geometry")).lower()
    if kind not in TREE_TYPES:
        raise CommandError("BadKind", f"kind must be one of {list(TREE_TYPES)}")
    (name,) = need(params, "name")
    tree = bpy.data.node_groups.new(name, TREE_TYPES[kind])
    iface = tree.interface

    def add(items, in_out):
        for it in items or []:
            stype = SOCKET_TYPES.get(str(it.get("type", "float")).lower(), it.get("type"))
            s = iface.new_socket(it["name"], in_out=in_out, socket_type=stype)
            if "default" in it and hasattr(s, "default_value"):
                s.default_value = it["default"]
            for k in ("min", "max"):
                if k in it and hasattr(s, f"{k}_value"):
                    setattr(s, f"{k}_value", it[k])

    if kind == "geometry":
        inputs = params.get("inputs")
        outputs = params.get("outputs")
        add([{"name": "Geometry", "type": "geometry"}] if params.get("geometry_io", True) else [], "INPUT")
        add(inputs, "INPUT")
        add([{"name": "Geometry", "type": "geometry"}] if params.get("geometry_io", True) else [], "OUTPUT")
        add(outputs, "OUTPUT")
        if params.get("passthrough", True) and params.get("geometry_io", True):
            gi, go = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
            gi.location, go.location = (-200, 0), (200, 0)
            tree.links.new(gi.outputs[0], go.inputs[0])
    else:
        add(params.get("inputs"), "INPUT")
        add(params.get("outputs"), "OUTPUT")
    return dump_tree(tree)


_ID_SOCKETS = {"NodeSocketObject": "objects", "NodeSocketMaterial": "materials", "NodeSocketCollection": "collections",
               "NodeSocketImage": "images"}


def _gn_interface_inputs(group):
    return {i.name: i for i in group.interface.items_tree
            if i.item_type == "SOCKET" and getattr(i, "in_out", "") == "INPUT" and i.socket_type != "NodeSocketGeometry"}


def gn_set_input(mod, item, value):
    """Set one Geometry Nodes modifier input. Blender 5.x: modifier.properties.inputs.<id>.value; older: modifier[id]."""
    coll = _ID_SOCKETS.get(item.socket_type)
    if coll and isinstance(value, str):
        value = lookup(getattr(bpy.data, coll), value, "Item")
    if item.socket_type == "NodeSocketColor" and isinstance(value, str):
        value = list(h.srgb(value)) + [1.0]
    props = getattr(mod, "properties", None)
    inputs = getattr(props, "inputs", None) if props is not None else None
    if inputs is not None:
        getattr(inputs, item.identifier).value = value
    else:
        mod[item.identifier] = value


def gn_get_inputs(mod):
    group = mod.node_group
    if group is None:
        return {}
    out = {}
    props = getattr(mod, "properties", None)
    inputs = getattr(props, "inputs", None) if props is not None else None
    for name, it in _gn_interface_inputs(group).items():
        try:
            v = getattr(inputs, it.identifier).value if inputs is not None else mod[it.identifier]
            out[name] = to_plain(getattr(v, "name", v))
        except Exception:  # noqa: BLE001
            out[name] = None
    return out


@command("geonodes_assign")
def geonodes_assign(params):
    obj = get_obj(params.get("object"))
    group = lookup(bpy.data.node_groups, params.get("group"), "NodeGroup")
    want = params.get("modifier")
    mod = next((m for m in obj.modifiers if m.type == "NODES" and (m.name == want if want else m.node_group is group)), None)
    if mod is None:
        mod = obj.modifiers.new(want or group.name, "NODES")
    mod.node_group = group
    applied, errors = {}, {}
    sockets = _gn_interface_inputs(group)
    for k, v in (params.get("inputs") or {}).items():
        it = sockets.get(k)
        if it is None:
            errors[k] = {"message": "no such group input", "available": list(sockets),
                         "suggestions": difflib.get_close_matches(k, list(sockets), n=3)}
            continue
        try:
            gn_set_input(mod, it, v)
            applied[k] = to_plain(v)
        except CommandError as e:
            errors[k] = {"message": e.message, **e.details}
        except Exception as e:  # noqa: BLE001
            errors[k] = {"message": f"{type(e).__name__}: {e}"}
    obj.update_tag()
    h.update()
    return {"object": obj.name, "modifier": mod.name, "group": group.name, "inputs_set": applied, "errors": errors,
            "current_inputs": gn_get_inputs(mod)}


@command("node_types")
def node_types(params):
    """Search node type ids available in this Blender, e.g. query='noise' tree='shader'."""
    q = str(params.get("query", "")).lower()
    tree = str(params.get("tree", "")).lower()
    prefix = {"shader": ("ShaderNode",), "geometry": ("GeometryNode", "FunctionNode", "ShaderNode"),
              "compositor": ("CompositorNode",), "texture": ("TextureNode",)}.get(tree)
    found = []
    for name in dir(bpy.types):           # node classes are native types, not Python subclasses of Node
        if not name.endswith(("Node", )) and "Node" not in name:
            continue
        if prefix and not name.startswith(prefix):
            continue
        if q and q not in name.lower():
            continue
        cls = getattr(bpy.types, name, None)
        try:
            if not (isinstance(cls, type) and issubclass(cls, bpy.types.Node)) or cls is bpy.types.Node:
                continue
            label = cls.bl_rna.name
        except Exception:  # noqa: BLE001
            continue
        if getattr(cls, "bl_idname", name) != name and not hasattr(cls, "bl_rna"):
            continue
        found.append({"type": name, "label": label})
    lim = int(params.get("limit", 60))
    return {"count": len(found), "types": found[:lim], "truncated": len(found) > lim}
