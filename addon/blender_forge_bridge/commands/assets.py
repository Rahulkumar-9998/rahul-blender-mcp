"""Mesh QA and repair, UVs, mesh editing, raw mesh creation, scattering."""
import math
import random
import re

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

from .. import helpers as h
from ..cmdutil import edit_mode, get_collection, get_obj, get_objs, r, vec
from ..core.registry import CommandError, command

BUDGETS = {"mobile": 10_000, "web": 50_000, "game_prop": 20_000, "game_hero": 80_000, "film": 1_000_000}


def _meshes(names):
    if names:
        return get_objs(names, {"MESH"})
    return [o for o in bpy.context.scene.objects if o.type == "MESH"]


def _tris(me):
    return sum(max(1, len(p.vertices) - 2) for p in me.polygons)


def _analyze(o, eps=1e-5):
    me = o.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    info = {
        "name": o.name, "verts": len(bm.verts), "edges": len(bm.edges), "faces": len(bm.faces), "tris": _tris(me),
        "ngons": sum(1 for f in bm.faces if len(f.verts) > 4), "quads": sum(1 for f in bm.faces if len(f.verts) == 4),
        "loose_verts": sum(1 for v in bm.verts if not v.link_edges),
        "loose_edges": sum(1 for e in bm.edges if not e.link_faces),
        "non_manifold_edges": sum(1 for e in bm.edges if e.link_faces and not e.is_manifold),
        "boundary_edges": sum(1 for e in bm.edges if e.is_boundary),
        "zero_area_faces": sum(1 for f in bm.faces if f.calc_area() < 1e-9),
        "uv_layers": len(me.uv_layers), "materials": len(o.material_slots),
        "empty_material_slots": sum(1 for s in o.material_slots if s.material is None),
        "scale": r(o.scale), "dimensions": r(o.dimensions),
    }
    # duplicate vertices (coincident within eps) via spatial hashing
    seen, dup = {}, 0
    q = 1.0 / max(eps, 1e-9)
    for v in bm.verts:
        key = (round(v.co.x * q), round(v.co.y * q), round(v.co.z * q))
        if key in seen:
            dup += 1
        else:
            seen[key] = 1
    info["duplicate_verts"] = dup
    # flipped normals: on a closed mesh, outward faces have positive signed volume
    vol = sum(f.calc_center_median().dot(f.normal) * f.calc_area() for f in bm.faces) / 3.0 if bm.faces else 0.0
    info["closed"] = info["boundary_edges"] == 0 and info["non_manifold_edges"] == 0 and info["faces"] > 0
    info["inverted_normals"] = bool(info["closed"] and vol < 0)
    # unwrapped UVs that collapse to nothing or leave the 0-1 box
    if me.uv_layers:
        uv = bm.loops.layers.uv.active
        out = 0
        if uv:
            for f in bm.faces:
                for lp in f.loops:
                    u, v = lp[uv].uv
                    if u < -1e-4 or u > 1 + 1e-4 or v < -1e-4 or v > 1 + 1e-4:
                        out += 1
                        break
        info["faces_outside_uv_0_1"] = out
    bm.free()
    return info


def _issues(o, info, budget, naming):
    out = []

    def add(sev, code, msg, fix=None):
        out.append({"severity": sev, "code": code, "message": msg, **({"fix": fix} if fix else {})})

    if any(abs(s - 1) > 1e-4 for s in o.scale):
        add("error", "unapplied_scale", f"scale is {info['scale']}; exporters and physics expect 1,1,1", "apply_scale")
    if info["duplicate_verts"]:
        add("warning", "duplicate_verts", f"{info['duplicate_verts']} coincident vertices", "merge_vertices")
    if info["loose_verts"] or info["loose_edges"]:
        add("warning", "loose_geometry", f"{info['loose_verts']} loose verts, {info['loose_edges']} loose edges", "delete_loose")
    if info["inverted_normals"]:
        add("error", "inverted_normals", "closed mesh has inward-facing normals", "recalc_normals")
    if info["zero_area_faces"]:
        add("warning", "zero_area_faces", f"{info['zero_area_faces']} faces with no area", "dissolve_degenerate")
    if info["non_manifold_edges"]:
        add("info", "non_manifold", f"{info['non_manifold_edges']} non-manifold edges (fine for planes, bad for solids)")
    if not info["uv_layers"]:
        add("warning", "no_uv", "no UV map; textures and lightmaps will not work", "unwrap")
    elif info.get("faces_outside_uv_0_1"):
        add("info", "uv_outside_0_1", f"{info['faces_outside_uv_0_1']} faces have UVs outside 0-1 (ok for tiling textures)")
    if info["empty_material_slots"]:
        add("warning", "empty_material_slots", f"{info['empty_material_slots']} empty material slots", "clean_material_slots")
    if info["ngons"]:
        add("info", "ngons", f"{info['ngons']} n-gons (triangulate before export if the engine needs it)")
    if info["tris"] > budget:
        add("warning", "over_budget", f"{info['tris']} triangles exceeds the {budget} budget")
    if naming and re.search(r"\.\d{3}$", o.name):
        add("info", "duplicate_name_suffix", f"name {o.name!r} ends in a .001-style suffix", "rename")
    if naming and re.search(r"[^A-Za-z0-9_.\-]", o.name):
        add("info", "odd_characters", f"name {o.name!r} contains spaces/symbols", "rename")
    d = max(info["dimensions"]) if info["dimensions"] else 0
    if d > 1000 or (0 < d < 0.001):
        add("warning", "suspicious_size", f"largest dimension is {d} m")
    return out


@command("mesh_stats")
def mesh_stats(params):
    rows = [_analyze(o) for o in _meshes(params.get("objects"))]
    return {"objects": rows, "total_tris": sum(x["tris"] for x in rows), "total_verts": sum(x["verts"] for x in rows)}


@command("asset_validate")
def asset_validate(params):
    """QA pass over meshes. budget: a triangle count or one of mobile|web|game_prop|game_hero|film."""
    b = params.get("budget", "game_prop")
    budget = BUDGETS.get(b) if isinstance(b, str) else int(b)
    if budget is None:
        raise CommandError("BadBudget", f"unknown budget {b!r}", valid=sorted(BUDGETS))
    objs = _meshes(params.get("objects"))
    report, counts = [], {"error": 0, "warning": 0, "info": 0}
    for o in objs:
        info = _analyze(o)
        iss = _issues(o, info, budget, params.get("naming", True))
        for i in iss:
            counts[i["severity"]] += 1
        if iss or params.get("include_clean"):
            report.append({"object": o.name, "tris": info["tris"], "issues": iss})
    return {"checked": len(objs), "budget_tris": budget, "counts": counts, "ok": counts["error"] == 0,
            "report": report, "fixable_with": "asset_fix (fixes: apply_scale, merge_vertices, delete_loose, recalc_normals, "
                                              "dissolve_degenerate, unwrap, clean_material_slots, rename)"}


FIXES = ["apply_scale", "merge_vertices", "delete_loose", "recalc_normals", "dissolve_degenerate", "unwrap",
         "clean_material_slots", "rename", "triangulate"]


@command("asset_fix")
def asset_fix(params):
    objs = _meshes(params.get("objects"))
    fixes = params.get("fixes") or [f for f in FIXES if f not in ("triangulate", "rename")]
    bad = [f for f in fixes if f not in FIXES]
    if bad:
        raise CommandError("BadFix", f"unknown fixes {bad}", valid=FIXES)
    dist = float(params.get("merge_distance", 1e-5))
    log = []
    for o in objs:
        me = o.data
        if me.users > 1:
            o.data = me = me.copy()
        done = []
        if "apply_scale" in fixes and any(abs(s - 1) > 1e-6 for s in o.scale):
            m = Matrix.Diagonal((*o.scale, 1.0))
            me.transform(m)
            o.scale = (1, 1, 1)
            if m.determinant() < 0:                          # mirrored scale flips winding
                bm = bmesh.new(); bm.from_mesh(me); bmesh.ops.reverse_faces(bm, faces=bm.faces); bm.to_mesh(me); bm.free()
            done.append("apply_scale")
        bm = bmesh.new()
        bm.from_mesh(me)
        if "merge_vertices" in fixes:
            n = len(bm.verts)
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=dist)
            if len(bm.verts) != n:
                done.append(f"merge_vertices(-{n - len(bm.verts)})")
        if "dissolve_degenerate" in fixes:
            n = len(bm.faces)
            bmesh.ops.dissolve_degenerate(bm, dist=dist, edges=bm.edges)
            if len(bm.faces) != n:
                done.append("dissolve_degenerate")
        if "delete_loose" in fixes:
            lv = [v for v in bm.verts if not v.link_edges]
            le = [e for e in bm.edges if not e.link_faces]
            if le:
                bmesh.ops.delete(bm, geom=le, context="EDGES")
            lv = [v for v in bm.verts if not v.link_edges]
            if lv:
                bmesh.ops.delete(bm, geom=lv, context="VERTS")
            if lv or le:
                done.append(f"delete_loose(-{len(lv)}v,-{len(le)}e)")
        if "recalc_normals" in fixes and bm.faces:
            closed = all(e.is_manifold for e in bm.edges if e.link_faces)
            if closed:
                bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
                done.append("recalc_normals")
        if "triangulate" in fixes:
            bmesh.ops.triangulate(bm, faces=bm.faces)
            done.append("triangulate")
        bm.to_mesh(me)
        bm.free()
        me.update()
        if "clean_material_slots" in fixes and any(s.material is None for s in o.material_slots):
            # remove from the end so indices stay valid
            for i in reversed(range(len(o.material_slots))):
                if o.material_slots[i].material is None:
                    o.active_material_index = i
                    with bpy.context.temp_override(object=o, active_object=o):
                        bpy.ops.object.material_slot_remove()
            done.append("clean_material_slots")
        if "unwrap" in fixes and not me.uv_layers:
            _unwrap(o, "smart", 66.0, 0.02)
            done.append("unwrap")
        if "rename" in fixes:
            new = re.sub(r"[^A-Za-z0-9_.\-]+", "_", re.sub(r"\.\d{3}$", "", o.name))
            if new != o.name and new not in bpy.data.objects:
                done.append(f"rename({o.name}->{new})")
                o.name = new
        if done:
            log.append({"object": o.name, "applied": done})
    h.update()
    return {"fixed": log, "objects_checked": len(objs)}


def _unwrap(o, method, angle, margin, uv_name=None):
    me = o.data
    if uv_name:
        layer = me.uv_layers.get(uv_name) or me.uv_layers.new(name=uv_name)
        me.uv_layers.active = layer
    elif not me.uv_layers:
        me.uv_layers.new(name="UVMap")
    with edit_mode(o):
        bpy.ops.mesh.select_all(action="SELECT")
        if method == "smart":
            bpy.ops.uv.smart_project(angle_limit=math.radians(angle), island_margin=margin)
        elif method == "cube":
            bpy.ops.uv.cube_project(cube_size=1.0)
        elif method == "lightmap":
            bpy.ops.uv.lightmap_pack(PREF_MARGIN_DIV=max(margin, 0.02))
        elif method == "unwrap":
            bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=margin)
        else:
            raise CommandError("BadMethod", f"unknown unwrap method {method!r}", valid=["smart", "cube", "lightmap", "unwrap"])


@command("uv_unwrap")
def uv_unwrap(params):
    """method: smart | cube | lightmap | unwrap. Use uv_name='LightMap' with method=lightmap for UE's second UV channel."""
    objs = _meshes(params.get("objects"))
    method = str(params.get("method", "smart")).lower()
    for o in objs:
        if o.data.users > 1:
            o.data = o.data.copy()
        _unwrap(o, method, float(params.get("angle", 66)), float(params.get("margin", 0.02)), params.get("uv_name"))
    return [{"object": o.name, "uv_layers": [u.name for u in o.data.uv_layers]} for o in objs]


@command("mesh_edit")
def mesh_edit(params):
    """Run mesh operations in order. ops: [{op:'subdivide', cuts:2}, {op:'bevel', width:0.02, segments:2}, ...]
    Available: subdivide, bevel, triangulate, flip_normals, recalc_normals, merge_vertices, delete_loose,
    smooth_vertices, extrude_faces, inset_faces, solidify, scale_vertices."""
    o = get_obj(params.get("object"), {"MESH"})
    ops = params.get("ops")
    if not ops:
        raise CommandError("BadParams", "`ops` must be a list of {op, ...}")
    if o.data.users > 1:
        o.data = o.data.copy()
    bm = bmesh.new()
    bm.from_mesh(o.data)
    log = []
    try:
        for step in ops:
            op = step.get("op")
            before = (len(bm.verts), len(bm.faces))
            if op == "subdivide":
                bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=int(step.get("cuts", 1)), use_grid_fill=True)
            elif op == "bevel":
                bmesh.ops.bevel(bm, geom=bm.edges[:] if step.get("edges", "all") == "all" else [e for e in bm.edges if e.is_boundary is False],
                                offset=float(step.get("width", 0.02)), segments=int(step.get("segments", 2)), affect="EDGES")
            elif op == "triangulate":
                bmesh.ops.triangulate(bm, faces=bm.faces[:])
            elif op == "flip_normals":
                bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
            elif op == "recalc_normals":
                bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            elif op == "merge_vertices":
                bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=float(step.get("distance", 1e-4)))
            elif op == "delete_loose":
                bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_edges], context="VERTS")
            elif op == "smooth_vertices":
                bmesh.ops.smooth_vert(bm, verts=bm.verts[:], factor=float(step.get("factor", 0.5)),
                                      use_axis_x=True, use_axis_y=True, use_axis_z=True)
            elif op == "extrude_faces":
                res = bmesh.ops.extrude_discrete_faces(bm, faces=bm.faces[:])
                d = float(step.get("distance", 0.1))
                for f in res["faces"]:
                    for v in f.verts:
                        v.co += f.normal * d
            elif op == "inset_faces":
                bmesh.ops.inset_region(bm, faces=bm.faces[:], thickness=float(step.get("thickness", 0.05)), use_even_offset=True)
            elif op == "solidify":
                bmesh.ops.solidify(bm, geom=bm.faces[:], thickness=float(step.get("thickness", 0.05)))
            elif op == "scale_vertices":
                f = vec(step.get("factor", 1.0), 3, "factor")
                for v in bm.verts:
                    v.co = Vector((v.co.x * f[0], v.co.y * f[1], v.co.z * f[2]))
            else:
                raise CommandError("BadOp", f"unknown mesh op {op!r}",
                                   valid=["subdivide", "bevel", "triangulate", "flip_normals", "recalc_normals", "merge_vertices",
                                          "delete_loose", "smooth_vertices", "extrude_faces", "inset_faces", "solidify", "scale_vertices"])
            log.append({"op": op, "verts": [before[0], len(bm.verts)], "faces": [before[1], len(bm.faces)]})
        bm.to_mesh(o.data)
    finally:
        bm.free()
    o.data.update()
    h.update()
    return {"object": o.name, "steps": log, "tris": _tris(o.data)}


@command("mesh_from_data")
def mesh_from_data(params):
    """Create a mesh from raw data: vertices [[x,y,z]], faces [[i,j,k,...]], optional edges, uvs (per-loop [[u,v]]),
    material, collection. Indices are validated."""
    verts, faces = params.get("vertices"), params.get("faces") or []
    if not verts:
        raise CommandError("BadParams", "`vertices` is required")
    n = len(verts)
    for fi, f in enumerate(faces):
        if len(f) < 3 or any((not isinstance(i, int)) or i < 0 or i >= n for i in f):
            raise CommandError("BadFace", f"face {fi} {f} is invalid (needs >=3 integer indices in 0..{n - 1})")
    name = params.get("name") or "Mesh"
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], params.get("edges") or [], [tuple(f) for f in faces])
    me.validate()
    if params.get("uvs"):
        uvs = params["uvs"]
        expected = len(me.loops)
        if len(uvs) != expected:
            bpy.data.meshes.remove(me)
            raise CommandError("BadUVs", f"uvs needs one [u,v] per face corner: expected {expected}, got {len(uvs)}")
        layer = me.uv_layers.new(name="UVMap")
        for i, uv in enumerate(uvs):
            layer.data[i].uv = uv
    ob = bpy.data.objects.new(name, me)
    h.link(ob, get_collection(params.get("collection"), create=True) if params.get("collection") else None)
    if params.get("material"):
        me.materials.append(bpy.data.materials.get(params["material"]) or h.mat(params["material"]))
    if params.get("smooth"):
        for p in me.polygons:
            p.use_smooth = True
    ob.location = vec(params.get("location"), 3, "location", (0, 0, 0))
    h.update()
    return {"object": ob.name, "verts": len(me.vertices), "faces": len(me.polygons), "tris": _tris(me)}


@command("scatter")
def scatter(params):
    """Scatter linked instances of `source` over `surface` (random points weighted by face area).
    count, seed, scale:[min,max], rotation_z random, align_to_normal, offset (lift along normal), collection."""
    src = get_obj(params.get("source"))
    surf = get_obj(params.get("surface"), {"MESH"})
    count = int(params.get("count", 20))
    if not 1 <= count <= 5000:
        raise CommandError("BadParams", "count must be 1..5000")
    rnd = random.Random(int(params.get("seed", 0)))
    h.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev = surf.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        tris = []
        me.calc_loop_triangles()
        for lt in me.loop_triangles:
            vs = [surf.matrix_world @ me.vertices[i].co for i in lt.vertices]
            area = ((vs[1] - vs[0]).cross(vs[2] - vs[0])).length / 2
            if area > 1e-12:
                nrm = (surf.matrix_world.to_3x3() @ lt.normal).normalized()
                tris.append((vs, area, nrm))
    finally:
        ev.to_mesh_clear()
    if not tris:
        raise CommandError("EmptySurface", f"{surf.name!r} has no faces to scatter on")
    only_up = params.get("min_up")                          # e.g. 0.5: only places whose normal points mostly up
    if only_up is not None:
        tris = [t for t in tris if t[2].z >= float(only_up)]
        if not tris:
            raise CommandError("NoValidFaces", f"no faces have normal.z >= {only_up}")
    weights = [t[1] for t in tris]
    smin, smax = vec(params.get("scale", [0.8, 1.2]), 2, "scale")
    coll = get_collection(params["collection"], create=True) if params.get("collection") else (src.users_collection[0] if src.users_collection else bpy.context.scene.collection)
    lift = float(params.get("offset", 0.0))
    out = []
    for i in range(count):
        vs, _, nrm = rnd.choices(tris, weights=weights)[0]
        a, b = rnd.random(), rnd.random()
        if a + b > 1:
            a, b = 1 - a, 1 - b
        p = vs[0] + (vs[1] - vs[0]) * a + (vs[2] - vs[0]) * b + nrm * lift
        inst = src.copy()                                   # linked data: instances share the mesh
        inst.name = f"{src.name}_s{i:03d}"
        coll.objects.link(inst)
        inst.parent = None
        inst.location = p
        if params.get("align_to_normal"):
            q = nrm.to_track_quat("Z", "Y")
            e = q.to_euler()
        else:
            e = Euler((0, 0, 0))
        if params.get("random_rotation", True):
            e.rotate_axis("Z", rnd.uniform(0, math.tau))
        inst.rotation_euler = e
        s = rnd.uniform(smin, smax)
        inst.scale = tuple(c * s for c in src.scale)
        out.append(inst.name)
    if params.get("hide_source"):
        src.hide_viewport = src.hide_render = True
    h.update()
    return {"created": len(out), "first": out[:5], "source": src.name, "surface": surf.name, "shared_mesh": src.type == "MESH"}
