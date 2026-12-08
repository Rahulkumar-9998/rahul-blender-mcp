"""Whole-scene knowledge: API search, file/texture audit, one-call scene report."""
import difflib
import os
import re

import bpy

from ..core.registry import CommandError, command
from ..cmdutil import world_bbox


# ---------------------------------------------------------------- API search
def _doc1(obj):
    d = getattr(obj, "description", None) or getattr(obj, "bl_description", None) or ""
    return " ".join(str(d).split())[:140]


def _score(query_terms, name, desc):
    n, dsc = name.lower(), desc.lower()
    s = 0
    for t in query_terms:
        if n == t:
            s += 10
        elif t in n:
            s += 6 if n.startswith(t) else 4
        elif t in dsc:
            s += 1
        else:
            return 0                       # every term must appear somewhere
    return s


@command("api_search")
def api_search(params):
    """Search this Blender's own API by keyword: types, operators, and properties (with their owner type).
    Answers 'what is the thing called' without guessing, for the exact running version."""
    q = str(params.get("query", "")).strip()
    if not q:
        raise CommandError("BadParams", "`query` is required")
    terms = [t for t in re.split(r"[\s_.]+", q.lower()) if t]
    kinds = params.get("kinds") or ["types", "operators", "properties"]
    limit = max(1, min(int(params.get("limit", 15)), 60))
    hits = []
    if "types" in kinds:
        for n in dir(bpy.types):
            if n.startswith("_"):
                continue
            t = getattr(bpy.types, n, None)
            try:
                desc = _doc1(t.bl_rna) if hasattr(t, "bl_rna") else ""
            except Exception:  # noqa: BLE001
                desc = ""
            sc = _score(terms, n, desc)
            if sc:
                hits.append((sc, {"kind": "type", "name": f"bpy.types.{n}", "doc": desc}))
    if "operators" in kinds:
        for mod in dir(bpy.ops):
            if mod.startswith("_"):
                continue
            for fn in dir(getattr(bpy.ops, mod)):
                if fn.startswith("_"):
                    continue
                full = f"{mod}.{fn}"
                try:
                    desc = _doc1(getattr(getattr(bpy.ops, mod), fn).get_rna_type())
                except Exception:  # noqa: BLE001
                    desc = ""
                sc = _score(terms, full, desc)
                if sc:
                    hits.append((sc, {"kind": "operator", "name": f"bpy.ops.{full}", "doc": desc}))
    if "properties" in kinds:
        for n in dir(bpy.types):
            t = getattr(bpy.types, n, None)
            rna = getattr(t, "bl_rna", None)
            if rna is None:
                continue
            try:
                props = rna.properties
            except Exception:  # noqa: BLE001
                continue
            for p in props:
                if p.identifier == "rna_type":
                    continue
                sc = _score(terms, f"{n}.{p.identifier}", p.description or "")
                if sc:
                    hits.append((sc - 1, {"kind": "property", "name": f"{n}.{p.identifier}", "type": p.type,
                                          "doc": " ".join((p.description or "").split())[:140]}))
    hits.sort(key=lambda x: (-x[0], x[1]["name"]))
    out, seen = [], set()
    for _, h in hits:
        if h["name"] not in seen:
            seen.add(h["name"])
            out.append(h)
        if len(out) >= limit:
            break
    res = {"query": q, "version": bpy.app.version_string, "count": len(out), "results": out}
    if not out:
        names = [n for n in dir(bpy.types) if not n.startswith("_")]
        res["suggestions"] = difflib.get_close_matches(q, names, n=5)
    return res


# ---------------------------------------------------------------- file audit
@command("file_audit")
def file_audit(params):
    """External files the scene depends on: missing textures/libraries/fonts, absolute paths, packed status.
    fix='make_relative' | 'pack' applies a repair (needs the .blend to be saved for relative paths)."""
    fix = params.get("fix")
    if fix not in (None, "make_relative", "pack"):
        raise CommandError("BadFix", f"unknown fix {fix!r}", valid=["make_relative", "pack"])
    rows, problems = [], []
    for kind, coll in (("image", bpy.data.images), ("library", bpy.data.libraries), ("font", bpy.data.fonts),
                       ("sound", bpy.data.sounds), ("movie_clip", bpy.data.movieclips)):
        for d in coll:
            path = getattr(d, "filepath", "")
            if not path or getattr(d, "source", "FILE") in ("GENERATED", "VIEWER") or d.name in ("Render Result", "Viewer Node"):
                continue
            absp = bpy.path.abspath(path)
            packed = bool(getattr(d, "packed_file", None) or getattr(d, "packed_files", None))
            exists = packed or os.path.exists(absp)
            row = {"kind": kind, "name": d.name, "path": path, "exists": exists, "packed": packed, "relative": path.startswith("//"),
                   "users": d.users}
            rows.append(row)
            if not exists:
                problems.append({"severity": "error", "message": f"{kind} {d.name!r} is missing: {path}"})
            elif not row["relative"] and not packed and bpy.data.filepath:
                problems.append({"severity": "info", "message": f"{kind} {d.name!r} uses an absolute path (breaks if the project moves)"})
    applied = []
    if fix == "pack":
        try:
            bpy.ops.file.pack_all()
            applied.append("pack_all")
        except RuntimeError as e:
            raise CommandError("PackFailed", str(e).strip().splitlines()[-1])
    elif fix == "make_relative":
        if not bpy.data.filepath:
            raise CommandError("NoFilepath", "save the .blend first; relative paths need a file location")
        bpy.ops.file.make_paths_relative()
        applied.append("make_paths_relative")
    return {"files": rows, "problems": problems, "missing": sum(1 for r in rows if not r["exists"]), "applied": applied,
            "blend_saved": bool(bpy.data.filepath)}


# ---------------------------------------------------------------- scene report
@command("scene_report")
def scene_report(params):
    """One call that answers 'what is in this file and is it healthy?' - counts, polygons, materials, textures and their
    memory, lights, cameras, animation, and a prioritised list of things worth fixing."""
    sc = bpy.context.scene
    objs = list(sc.objects)
    by_type = {}
    for o in objs:
        by_type[o.type] = by_type.get(o.type, 0) + 1
    meshes = [o for o in objs if o.type == "MESH"]
    tris = verts = 0
    heaviest = []
    for o in meshes:
        me = o.data
        t = sum(max(1, len(p.vertices) - 2) for p in me.polygons)
        tris += t
        verts += len(me.vertices)
        heaviest.append((t, o.name))
    heaviest.sort(reverse=True)
    tex_mem = 0
    textures = []
    for im in bpy.data.images:
        if im.source in ("FILE", "GENERATED") and im.size[0] and im.name not in ("Render Result", "Viewer Node"):
            mb = im.size[0] * im.size[1] * 4 * (4 if im.is_float else 1) / 1e6
            tex_mem += mb
            textures.append({"name": im.name, "size": list(im.size), "mb": round(mb, 2)})
    textures.sort(key=lambda t: -t["mb"])
    used_mats = {s.material.name for o in meshes for s in o.material_slots if s.material}
    unused = [m.name for m in bpy.data.materials if m.users == 0]
    lights = [o for o in objs if o.type == "LIGHT"]
    issues = []

    def add(sev, msg):
        issues.append({"severity": sev, "message": msg})

    if not [o for o in objs if o.type == "CAMERA"]:
        add("info", "no camera in the scene")
    elif sc.camera is None:
        add("warning", "scene has cameras but none is active")
    if not lights and not (sc.world and sc.world.use_nodes if hasattr(sc.world, "use_nodes") else sc.world):
        add("warning", "no lights and no world: renders will be black")
    if unused:
        add("info", f"{len(unused)} unused materials (material_cleanup removes them)")
    dup = [m.name for m in bpy.data.materials if re.search(r"\.\d{3}$", m.name)]
    if dup:
        add("info", f"{len(dup)} materials with .001-style names, probably duplicates (material_cleanup merges them)")
    big = [t for t in textures if t["size"][0] > 4096 or t["size"][1] > 4096]
    if big:
        add("warning", f"{len(big)} textures larger than 4K: {', '.join(b['name'] for b in big[:3])}")
    unapplied = [o.name for o in meshes if any(abs(s - 1) > 1e-4 for s in o.scale)]
    if unapplied:
        add("warning", f"{len(unapplied)} meshes with unapplied scale (e.g. {unapplied[0]}); asset_fix apply_scale")
    no_uv = [o.name for o in meshes if not o.data.uv_layers and o.material_slots]
    if no_uv:
        add("info", f"{len(no_uv)} textured meshes without UVs (e.g. {no_uv[0]})")
    missing = sum(1 for im in bpy.data.images if im.source == "FILE" and im.filepath and not im.packed_file
                  and not os.path.exists(bpy.path.abspath(im.filepath)))
    if missing:
        add("error", f"{missing} image files are missing on disk (file_audit lists them)")
    bounds = None
    if meshes:
        lo, hi = world_bbox(meshes)
        bounds = {"min": [round(x, 3) for x in lo], "max": [round(x, 3) for x in hi],
                  "size": [round(b - a, 3) for a, b in zip(lo, hi)]}
    anim = [o.name for o in objs if o.animation_data and o.animation_data.action]
    return {
        "file": bpy.data.filepath or None, "dirty": bpy.data.is_dirty, "blender": bpy.app.version_string,
        "scene": sc.name, "engine": sc.render.engine, "frame_range": [sc.frame_start, sc.frame_end], "fps": sc.render.fps,
        "objects": {"total": len(objs), "by_type": by_type},
        "geometry": {"triangles": tris, "vertices": verts, "heaviest": [{"object": n, "tris": t} for t, n in heaviest[:5]],
                     "bounds": bounds},
        "materials": {"total": len(bpy.data.materials), "used": len(used_mats), "unused": len(unused)},
        "textures": {"count": len(textures), "memory_mb": round(tex_mem, 1), "largest": textures[:3]},
        "lights": [{"name": o.name, "type": o.data.type, "energy": round(o.data.energy, 2)} for o in lights][:12],
        "cameras": [o.name for o in objs if o.type == "CAMERA"],
        "animated_objects": anim[:20], "animated_count": len(anim),
        "collections": [c.name for c in bpy.data.collections], "issues": issues,
    }
