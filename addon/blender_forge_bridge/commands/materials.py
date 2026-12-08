"""Materials: PBR (with texture files), procedural presets, assignment, editing, listing and cleanup."""
import os
import re

import bpy

from .. import helpers as h
from ..cmdutil import get_mat, get_objs, lookup, need, set_props, to_plain
from ..core.registry import CommandError, command

DATA_MAPS = {"roughness", "metallic", "normal", "height", "ao", "alpha", "specular"}
TEXTURE_SLOTS = ["base_color", "roughness", "metallic", "normal", "height", "emission", "alpha", "ao"]


def _principled(m):
    nt = m.node_tree
    b = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if b is None:
        b = nt.nodes.new("ShaderNodeBsdfPrincipled")
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None) or nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(b.outputs["BSDF"], out.inputs["Surface"])
    return b


def _fresh(name):
    """Get-or-create a material with an empty principled node tree (fully rebuilt by the caller)."""
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    if not m.use_nodes:
        try:
            m.use_nodes = True
        except Exception:  # noqa: BLE001
            pass
    m.node_tree.nodes.clear()
    out = m.node_tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (400, 0)
    b = m.node_tree.nodes.new("ShaderNodeBsdfPrincipled")
    b.location = (100, 0)
    m.node_tree.links.new(b.outputs["BSDF"], out.inputs["Surface"])
    return m, b


def _s(sockets, *names):
    """Find a socket by identifier or name, trying each candidate in order (names differ between Blender versions:
    'Fac' vs 'Factor'; and Mix-node sockets like 'A' exist once per data type, so match identifiers like 'A_Color')."""
    for n in names:
        for sk in sockets:
            if sk.identifier == n and sk.enabled:
                return sk
        for sk in sockets:
            if sk.name == n and sk.enabled:
                return sk
        for sk in sockets:
            if sk.identifier == n or sk.name == n:
                return sk
    raise CommandError("NoSuchSocket", f"none of the sockets {names} exist", available=[x.name for x in sockets])


def _in(node, names, value):
    for n in (names if isinstance(names, (list, tuple)) else (names,)):
        s = node.inputs.get(n)
        if s is not None:
            s.default_value = value
            return True
    return False


def _link(nt, a, b):
    nt.links.new(a, b)


def build_textures(m, bsdf, textures, scale=1.0, use_uv=True):
    nt = m.node_tree
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (scale, scale, 1.0)
    _link(nt, tc.outputs["UV" if use_uv else "Object"], mp.inputs["Vector"])
    tc.location, mp.location = (-900, 200), (-700, 200)
    used = []
    for i, slot in enumerate(textures):
        path = textures[slot]
        if slot not in TEXTURE_SLOTS:
            raise CommandError("BadTextureSlot", f"unknown texture slot {slot!r}", valid=TEXTURE_SLOTS)
        full = bpy.path.abspath(path)
        if not os.path.exists(full) and path not in bpy.data.images:
            raise CommandError("FileNotFound", f"texture file not found: {path}")
        img = bpy.data.images.get(path) or bpy.data.images.load(full, check_existing=True)
        if slot in DATA_MAPS:
            img.colorspace_settings.name = "Non-Color"
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image, tex.label, tex.location = img, slot, (-450, 300 - 280 * i)
        _link(nt, mp.outputs["Vector"], tex.inputs["Vector"])
        col, fac = tex.outputs["Color"], tex.outputs["Color"]
        if slot == "base_color":
            _link(nt, col, bsdf.inputs["Base Color"])
        elif slot in ("roughness", "metallic"):
            _link(nt, col, bsdf.inputs[slot.title()])
        elif slot == "emission":
            _link(nt, col, bsdf.inputs.get("Emission Color") or bsdf.inputs["Emission"])
            _in(bsdf, "Emission Strength", 1.0)
        elif slot == "alpha":
            _link(nt, tex.outputs["Color"], bsdf.inputs["Alpha"])
        elif slot == "normal":
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nm.location = (-200, 100 - 280 * i)
            _link(nt, col, nm.inputs["Color"])
            _link(nt, nm.outputs["Normal"], bsdf.inputs["Normal"])
        elif slot == "height":
            if "normal" not in textures:
                bp = nt.nodes.new("ShaderNodeBump")
                bp.location = (-200, 100 - 280 * i)
                _link(nt, col, bp.inputs["Height"])
                _link(nt, bp.outputs["Normal"], bsdf.inputs["Normal"])
        elif slot == "ao":
            base = next((l for l in nt.links if l.to_socket == bsdf.inputs["Base Color"]), None)
            mix = nt.nodes.new("ShaderNodeMix")
            mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
            mix.location = (-200, 300)
            _s(mix.inputs, "Factor_Float", "Factor").default_value = 1.0
            if base:
                _link(nt, base.from_socket, _s(mix.inputs, "A_Color"))
            _link(nt, col, _s(mix.inputs, "B_Color"))
            _link(nt, _s(mix.outputs, "Result_Color", "Result"), bsdf.inputs["Base Color"])
        used.append(slot)
    return used


@command("material_create")
def material_create(params):
    (name,) = need(params, "name")
    m, b = _fresh(name)
    lin = h.srgb(params.get("color", "#cccccc")) + (1.0,)
    m.diffuse_color = lin
    _in(b, "Base Color", lin)
    _in(b, "Roughness", float(params.get("rough", 0.6)))
    _in(b, "Metallic", float(params.get("metal", 0.0)))
    if params.get("ior"):
        _in(b, "IOR", float(params["ior"]))
    if params.get("alpha") is not None:
        _in(b, "Alpha", float(params["alpha"]))
    if params.get("emit"):
        _in(b, ("Emission Color", "Emission"), h.srgb(params["emit"]) + (1.0,))
        _in(b, "Emission Strength", float(params.get("emit_strength", 1.0)))
    if params.get("transmission") is not None:
        _in(b, ("Transmission Weight", "Transmission"), float(params["transmission"]))
    textures = build_textures(m, b, params["textures"], float(params.get("uv_scale", 1.0))) if params.get("textures") else []
    if params.get("alpha") is not None or "alpha" in (params.get("textures") or {}):
        try:
            m.surface_render_method = "BLENDED" if params.get("blend", True) else "DITHERED"
        except Exception:  # noqa: BLE001
            pass
    return {"material": m.name, "textures": textures, "nodes": len(m.node_tree.nodes)}


# ------------------------------------------------------------------- presets
def _ramp(nt, c1, c2, loc=(-250, 0)):
    rp = nt.nodes.new("ShaderNodeValToRGB")
    rp.color_ramp.elements[0].color = h.srgb(c1) + (1.0,)
    rp.color_ramp.elements[1].color = h.srgb(c2) + (1.0,)
    rp.location = loc
    return rp


def _noise(nt, scale, detail=8.0, loc=(-500, 0), vector=None):
    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = scale
    n.inputs["Detail"].default_value = detail
    n.location = loc
    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.location = (loc[0] - 250, loc[1])
    _link(nt, (vector or tc.outputs["Object"]), n.inputs["Vector"])
    return n


def _bump(nt, fac_socket, bsdf, strength=0.3, loc=(-50, -250)):
    bp = nt.nodes.new("ShaderNodeBump")
    bp.inputs["Strength"].default_value = strength
    bp.location = loc
    _link(nt, fac_socket, bp.inputs["Height"])
    _link(nt, bp.outputs["Normal"], bsdf.inputs["Normal"])


PRESETS = ["wood", "brick", "concrete", "metal", "glass", "plastic", "emissive", "fabric", "wall_paint", "planks", "leaf",
          "rubber", "ground"]


@command("material_preset")
def material_preset(params):
    (name, preset) = need(params, "name", "preset")
    preset = str(preset).lower()
    if preset not in PRESETS:
        raise CommandError("BadPreset", f"unknown preset {preset!r}", valid=PRESETS)
    m, b = _fresh(name)
    nt, scale = m.node_tree, float(params.get("scale", 1.0))
    color = params.get("color")
    if preset == "wood":
        wv = nt.nodes.new("ShaderNodeTexWave")
        wv.inputs["Scale"].default_value, wv.inputs["Distortion"].default_value = 3.0 * scale, 6.0
        wv.location = (-500, 0)
        nz = _noise(nt, 4.0 * scale, vector=None, loc=(-750, -200))
        _link(nt, _s(nz.outputs, "Fac", "Factor"), wv.inputs["Vector"])
        rp = _ramp(nt, "#3b2212", color or "#8a5a32")
        _link(nt, _s(wv.outputs, "Color"), _s(rp.inputs, "Fac", "Factor"))
        _link(nt, rp.outputs["Color"], b.inputs["Base Color"])
        _in(b, "Roughness", 0.55)
        _bump(nt, _s(wv.outputs, "Factor", "Fac"), b, 0.15)
    elif preset in ("brick", "planks"):
        br = nt.nodes.new("ShaderNodeTexBrick")
        c1, c2 = ("#8a3a2e", "#a8503c") if preset == "brick" else ("#803a34", "#a05042")
        br.inputs["Color1"].default_value = h.srgb(color or c1) + (1.0,)
        br.inputs["Color2"].default_value = h.srgb(c2) + (1.0,)
        br.inputs["Mortar"].default_value = h.srgb("#2a1a16" if preset == "planks" else "#b8b0a0") + (1.0,)
        br.inputs["Scale"].default_value = scale * (4.0 if preset == "brick" else 1.0)
        br.inputs["Mortar Size"].default_value = 0.01 if preset == "brick" else 0.006
        br.inputs["Row Height"].default_value = 0.25 if preset == "brick" else 0.17
        br.inputs["Brick Width"].default_value = 0.5 if preset == "brick" else 1.2
        br.location = (-450, 0)
        tc = nt.nodes.new("ShaderNodeTexCoord")
        tc.location = (-700, 0)
        _link(nt, tc.outputs["Object"], br.inputs["Vector"])
        _link(nt, br.outputs["Color"], b.inputs["Base Color"])
        _in(b, "Roughness", 0.85 if preset == "brick" else 0.45)
        _bump(nt, _s(br.outputs, "Factor", "Fac"), b, 0.4 if preset == "brick" else 0.1)
    elif preset in ("concrete", "ground", "fabric", "wall_paint"):
        base = {"concrete": ("#6e6e6c", "#9a9a96"), "ground": ("#3a2f22", "#5c4a36"), "fabric": ("#40506a", "#5a6a86"),
                "wall_paint": ("#628c7e", "#80a596")}[preset]
        c2 = color or base[1]
        nz = _noise(nt, {"fabric": 60.0, "wall_paint": 2.2}.get(preset, 6.0) * scale, 8.0)
        rp = _ramp(nt, base[0] if not color else color, c2)
        _link(nt, _s(nz.outputs, "Fac", "Factor"), _s(rp.inputs, "Fac", "Factor"))
        _link(nt, rp.outputs["Color"], b.inputs["Base Color"])
        _in(b, "Roughness", 0.95 if preset in ("fabric", "wall_paint", "ground") else 0.85)
        if preset != "wall_paint":
            _bump(nt, _s(nz.outputs, "Fac", "Factor"), b, 0.25)
    elif preset == "metal":
        _in(b, "Base Color", h.srgb(color or "#b8bcc2") + (1.0,))
        _in(b, "Metallic", 1.0)
        nz = _noise(nt, 40.0 * scale, 4.0)
        mp = nt.nodes.new("ShaderNodeMapRange")
        mp.inputs["To Min"].default_value, mp.inputs["To Max"].default_value = 0.25, 0.45
        mp.location = (-250, -250)
        _link(nt, _s(nz.outputs, "Fac", "Factor"), mp.inputs["Value"])
        _link(nt, mp.outputs["Result"], b.inputs["Roughness"])
    elif preset == "glass":
        _in(b, "Base Color", h.srgb(color or "#e8f4ff") + (1.0,))
        _in(b, ("Transmission Weight", "Transmission"), 1.0)
        _in(b, "Roughness", 0.03)
        _in(b, "IOR", 1.45)
    elif preset in ("plastic", "rubber"):
        _in(b, "Base Color", h.srgb(color or "#c43030") + (1.0,))
        _in(b, "Roughness", 0.35 if preset == "plastic" else 0.85)
        if preset == "plastic":
            _in(b, ("Coat Weight", "Clearcoat"), 0.5)
    elif preset == "emissive":
        _in(b, "Base Color", h.srgb(color or "#ffd9a0") + (1.0,))
        _in(b, ("Emission Color", "Emission"), h.srgb(color or "#ffd9a0") + (1.0,))
        _in(b, "Emission Strength", float(params.get("strength", 5.0)))
    elif preset == "leaf":
        nz = _noise(nt, 8.0 * scale, 4.0)
        rp = _ramp(nt, "#1c5a22", color or "#4f9a3a")
        _link(nt, _s(nz.outputs, "Fac", "Factor"), _s(rp.inputs, "Fac", "Factor"))
        _link(nt, rp.outputs["Color"], b.inputs["Base Color"])
        _in(b, "Roughness", 0.55)
    m.diffuse_color = tuple(b.inputs["Base Color"].default_value)
    return {"material": m.name, "preset": preset, "nodes": len(nt.nodes)}


# ------------------------------------------------------------ edit / assign
@command("material_edit")
def material_edit(params):
    """Set Principled inputs by socket name: values={'Base Color': '#ff0000', 'Roughness': 0.2, 'Emission Strength': 3}."""
    m = get_mat(params.get("name"))
    b = _principled(m)
    from .nodes import _find_socket, _set_socket
    done, errors = {}, {}
    for k, v in (params.get("values") or {}).items():
        try:
            _set_socket(_find_socket(b, k, False), v)
            done[k] = to_plain(v)
        except CommandError as e:
            errors[k] = {"type": e.type, "message": e.message, **e.details}
        except Exception as e:  # noqa: BLE001
            errors[k] = {"type": type(e).__name__, "message": str(e)}
    if "Base Color" in done:
        m.diffuse_color = tuple(b.inputs["Base Color"].default_value)
    for k, v in (params.get("settings") or {}).items():
        r = set_props(m, {k: v})
        done.update(r["set"]); errors.update(r["errors"])
    if errors and not done:
        raise CommandError("NothingSet", "no value could be applied", errors=errors)
    return {"material": m.name, "set": done, "errors": errors}


@command("material_assign")
def material_assign(params):
    objs = get_objs(params.get("objects") or params.get("names"))
    m = get_mat(params.get("material"))
    mode = params.get("mode", "replace")      # replace: all slots -> this | append: add slot | slot: set slot N
    out = []
    for o in objs:
        if o.type not in {"MESH", "CURVE", "FONT", "SURFACE", "META"}:
            raise CommandError("WrongObjectType", f"{o.name!r} ({o.type}) cannot hold materials")
        data = o.data
        if mode == "append" or not data.materials:
            data.materials.append(m)
        elif mode == "slot":
            i = int(params.get("slot", 0))
            if i >= len(data.materials):
                raise CommandError("BadSlot", f"{o.name!r} has {len(data.materials)} slot(s); slot {i} does not exist")
            data.materials[i] = m
        else:
            for i in range(len(data.materials)):
                data.materials[i] = m
        out.append({"object": o.name, "slots": [s.material.name if s.material else None for s in o.material_slots]})
    return out


@command("material_list")
def material_list(params):
    rows = []
    for m in bpy.data.materials:
        users = [o.name for o in bpy.data.objects if any(s.material == m for s in o.material_slots)]
        imgs = sorted({n.image.name for n in m.node_tree.nodes if n.type == "TEX_IMAGE" and n.image}) if m.node_tree else []
        b = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if m.node_tree else None
        row = {"name": m.name, "users": m.users, "objects": users[:20], "images": imgs,
               "nodes": len(m.node_tree.nodes) if m.node_tree else 0}
        if b:
            row["principled"] = {k: to_plain(b.inputs[k].default_value) for k in ("Base Color", "Roughness", "Metallic") if k in b.inputs}
        rows.append(row)
    return {"count": len(rows), "materials": rows}


@command("material_cleanup")
def material_cleanup(params):
    """Merge 'Name.001'-style duplicates into the original and remove unused materials."""
    merge, remove_unused = params.get("merge_duplicates", True), params.get("remove_unused", True)
    merged, removed = [], []
    if merge:
        for m in list(bpy.data.materials):
            mm = re.match(r"^(.*)\.\d{3}$", m.name)
            base = bpy.data.materials.get(mm.group(1)) if mm else None
            if base is not None and base is not m:
                for o in bpy.data.objects:
                    for s in o.material_slots:
                        if s.material == m:
                            s.material = base
                merged.append({"from": m.name, "into": base.name})
    if remove_unused:
        for m in list(bpy.data.materials):
            if m.users == 0 and not m.use_fake_user:
                removed.append(m.name)
                bpy.data.materials.remove(m)
    return {"merged": merged, "removed": removed, "dry_run": False}


@command("material_delete")
def material_delete(params):
    m = get_mat(params.get("name"))
    n = m.users
    bpy.data.materials.remove(m)
    return {"deleted": params.get("name"), "had_users": n}
