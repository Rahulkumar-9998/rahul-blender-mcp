"""In-Blender self test: exercises helpers, execute (incl. rollback), inspection, renders and checkpoints.

Runs in a temporary scene so the user's scene is untouched; everything it creates is removed afterwards.
A file checkpoint is taken first because the rollback test uses Blender's global undo stack.
"""
import base64
import traceback

import bpy

from .. import helpers as h
from ..core.registry import COMMANDS, CommandError, command
from .session import create_checkpoint

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _run(name, fn, report):
    try:
        detail = fn()
        report.append({"test": name, "ok": True, "detail": detail})
    except Exception as e:  # noqa: BLE001
        report.append({"test": name, "ok": False, "error": f"{type(e).__name__}: {e}",
                       "traceback": traceback.format_exc()[-600:]})


def _ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


def _tests(report, call):
    # ------------------------------------------------------------- helpers
    state = {}

    def t_helpers():
        m = h.mat("T_mat", "#336699", rough=0.3, emit="#ffcc00", emit_strength=3)
        _ok(h.mat("T_mat", "#336699") is m, "h.mat must reuse materials by name")
        c = h.collection("T_coll", make_default=True)
        b = h.box("T_box", (0, 0, 0), (2, 1, 0.5), m, bevel=0.02)
        hinge = h.box("T_hinge", (-0.02, -0.8, 0), (0.02, 0, 2), m, origin=(1, 1, 0), rotation=(0, 0, 45))
        cy = h.cylinder("T_cyl", 0.5, 2, (3, 0, 1), material=m)
        sp = h.sphere("T_sph", 0.5, (5, 0, 0.5), scale=(1, 0.5, 1))
        pl = h.plane("T_plane", 4, 2, (0, 5, 0))
        em = h.empty("T_empty", (0, 0, 3))
        h.light("T_sun", "SUN", (0, 0, 5), 3, "#fff2cc", target=(0, 0, 0))
        cam = h.camera("T_cam", (7, -7, 5), target=(1, 0.5, 0.5), lens=35)
        h.parent(cy, em)
        state.update(box=b)
        _ok([round(x, 3) for x in b.dimensions] == [2.0, 1.0, 0.5], f"box dims {list(b.dimensions)}")
        _ok([round(x, 3) for x in b.location] == [1.0, 0.5, 0.25], "box origin should be its center")
        _ok([round(x, 3) for x in hinge.location] == [1.0, 1.0, 0.0], "origin= must set the object origin")
        _ok([round(x, 3) for x in pl.dimensions][:2] == [4.0, 2.0], f"plane dims {list(pl.dimensions)}")
        _ok(all(o.users_collection[0] is c for o in (b, cy, sp, pl, em)), "objects go to the default collection")
        _ok(bpy.context.scene.camera is cam, "h.camera makes the camera active")
        _ok([round(x, 2) for x in cy.matrix_world.translation] == [3.0, 0.0, 1.0], "parent keeps world position")
        mn, mx, ctr, r = h.bbox()
        return {"bbox_radius": round(r, 2), "stats": h.stats(), "engines": {k: h.engine_id(k, fallback=True) for k in ("EEVEE", "CYCLES", "WORKBENCH")}}
    _run("helpers: geometry/lights/camera/parent/bbox/engines", t_helpers, report)

    def t_fcurves():
        b = state["box"]
        _ok(h.fcurves(b) == [], "no animation -> []")
        b.location = (0, 0, 0); b.keyframe_insert("location", frame=1)
        b.location = (1, 0, 0); b.keyframe_insert("location", frame=10)
        n = len(h.fcurves(b))
        _ok(n == 3, f"expected 3 fcurves, got {n}")
        return {"fcurves": n, "blender": bpy.app.version_string}
    _run("helpers: fcurves() on this Blender version", t_fcurves, report)

    # ----------------------------------------------------------- inspection
    def t_tree():
        d = call("scene_tree", {})
        names = {o["name"] for o in d["objects"]}
        _ok({"T_box", "T_cyl", "T_cam"} <= names, f"missing objects: {names}")
        _ok(d["scene_bbox"] is not None, "scene bbox")
        return {"total": d["total_matching"], "bbox_size": d["scene_bbox"]["size"]}
    _run("inspect: scene_tree", t_tree, report)

    def t_obj():
        d = call("inspect_object", {"name": "T_box"})
        _ok(d["mesh"]["faces"] == 6 and d["animation"]["fcurves"] == 3, f"unexpected: {d.get('mesh')} {d.get('animation')}")
        try:
            call("inspect_object", {"name": "T_bx"})
            raise AssertionError("expected NoSuchObject")
        except CommandError as e:
            _ok("T_box" in e.details["suggestions"], "should suggest close names")
        return {"animation": d["animation"], "materials": [m["name"] for m in d["material_details"]]}
    _run("inspect: inspect_object (+typo suggestions)", t_obj, report)

    def t_api():
        d = call("api_check", {"paths": ["bpy.types.Material.diffuse_color", "bpy.types.Material.no_such_prop",
                                         "bpy.ops.mesh.primitive_cube_add", "bpy.types.RenderSettings.engine=NOT_AN_ENGINE",
                                         "bpy.types.RenderSettings.engine=" + h.engine_id("WORKBENCH", fallback=True)]})
        r = d["results"]
        _ok(r[0]["exists"] and not r[1]["exists"] and r[2]["exists"], f"exists flags wrong: {r[:3]}")
        _ok(r[3]["value_valid"] is False and r[4]["value_valid"] is True, f"enum validation wrong: {r[3:]}")
        return {"engine_enum": r[3]["valid_values"]}
    _run("inspect: api_check (existence + enum validation)", t_api, report)

    def t_rna():
        d = call("describe_rna", {"type_name": "Material", "filter": "diffuse"})
        _ok(any(p["name"] == "diffuse_color" for p in d["properties"]), "diffuse_color listed")
        try:
            call("describe_rna", {"type_name": "Materal"})
            raise AssertionError("expected NoSuchType")
        except CommandError as e:
            _ok("Material" in e.details["suggestions"], "should suggest Material")
        return {"props_matching": len(d["properties"])}
    _run("inspect: describe_rna (+suggestions)", t_rna, report)

    def t_sockets():
        d = call("node_sockets", {"node_type": "ShaderNodeBsdfPrincipled"})
        names = [s["name"] for s in d["inputs"]]
        _ok("Base Color" in names and "Roughness" in names, f"principled inputs: {names[:8]}")
        _ok(not [n for n in bpy.data.node_groups if n.name.startswith("__forge_tmp__")], "temp node tree leaked")
        return {"n_inputs": len(names), "emission_socket": [n for n in names if "Emission" in n]}
    _run("inspect: node_sockets (+no leaked temp data)", t_sockets, report)

    def t_doc():
        d = call("helpers_doc", {})
        _ok(any(x["name"] == "h.box" for x in d["helpers"]), "h.box documented")
        return {"n_helpers": len(d["helpers"])}
    _run("inspect: helpers_doc", t_doc, report)

    # --------------------------------------------------------------- renders
    def t_views():
        d = call("render_views", {"views": ["front", "top"], "width": 96})
        for im in d["images"]:
            raw = base64.b64decode(im["png_base64"])
            _ok(raw.startswith(PNG_MAGIC) and len(raw) > 100, f"{im['view']}: not a PNG")
        _ok(not [o for o in bpy.data.objects if o.name.startswith("__forge_cam__")], "temp camera leaked")
        return {"views": [i["view"] for i in d["images"]], "radius": d["radius"]}
    _run("render: render_views (workbench, temp camera cleanup)", t_views, report)

    def t_preview():
        sc = bpy.context.scene
        before = (sc.render.engine, sc.render.resolution_x, sc.camera)
        d = call("render_preview", {"width": 96, "samples": 1})
        raw = base64.b64decode(d["png_base64"])
        _ok(raw.startswith(PNG_MAGIC), "not a PNG")
        _ok((sc.render.engine, sc.render.resolution_x, sc.camera) == before, "render settings were not restored")
        return {"engine": d["engine"], "size": [d["width"], d["height"]], "ms": d["elapsed_ms"]}
    _run("render: render_preview (settings restored)", t_preview, report)

    # ------------------------------------------------------------ checkpoints
    def t_ckpt():
        c = call("checkpoint_create", {"name": "selftest"})
        _ok(c["size_bytes"] > 0, "empty checkpoint")
        _ok(any(x["id"] == c["id"] for x in call("checkpoint_list", {})), "listed")
        call("checkpoint_delete", {"id": c["id"]})
        return {"size_bytes": c["size_bytes"]}
    _run("session: checkpoint create/list/delete", t_ckpt, report)

    # ------------------------------------------------------ execute + rollback
    def t_exec_ok():
        d = call("execute", {"code": "b = h.box('T_run', (0,0,0), (1,1,1))\nresult = {'n': 3}\nb.name"})
        _ok(d["result"] == {"n": 3} and d["value"] == "T_run", f"result/value {d['result']} {d['value']}")
        _ok(d["changes"]["created"] == 1 and d["changed"], f"changes {d['changes']}")
        d2 = call("execute", {"code": "b.name"})  # persistent namespace
        _ok(d2["value"] == "T_run", "namespace should persist between runs")
        return {"changes": d["changes"]}
    _run("execute: success, result/value, diff, persistence", t_exec_ok, report)

    def t_exec_syntax():
        try:
            call("execute", {"code": "x = (1,\ny = 2"})
            raise AssertionError("expected SyntaxError")
        except CommandError as e:
            _ok(e.type == "SyntaxError" and e.details.get("line"), f"{e.type} {e.details}")
        return "structured SyntaxError with line"
    _run("execute: syntax errors are structured", t_exec_syntax, report)

    def t_exec_block():
        try:
            call("execute", {"code": "import subprocess"})
            raise AssertionError("expected SafetyBlocked")
        except CommandError as e:
            _ok(e.type == "SafetyBlocked", e.type)
        return "dangerous code refused"
    _run("execute: safety block", t_exec_block, report)

    def t_exec_lint_hint():
        try:
            call("execute", {"code": "import bpy\nfor fc in bpy.data.actions[0].fcurves: pass" if bpy.data.actions else
                                     "raise AttributeError(\"'Action' object has no attribute 'fcurves'\")"})
        except CommandError as e:
            ids = [x["id"] for x in e.details.get("hints", [])] + [x["id"] for x in e.details.get("lint", [])]
            return {"hint_ids": ids, "blender": bpy.app.version_string}
        return "no error raised (this Blender still has Action.fcurves)"
    _run("execute: API-drift hints/lint", t_exec_lint_hint, report)

    def t_rollback():
        n0 = len(bpy.context.scene.objects)
        try:
            call("execute", {"code": "h.box('T_ghost1', (0,0,0), (1,1,1))\nh.box('T_ghost2', (0,0,0), (1,1,1))\n"
                                     "raise RuntimeError('boom')"})
            raise AssertionError("expected ExecutionError")
        except CommandError as e:
            d = e.details
            _ok(e.type == "ExecutionError" and d.get("line") == 3, f"{e.type} line={d.get('line')}")
            _ok(d["rolled_back"], f"rollback did not run: {d.get('note')}")
            _ok(d["rollback_verified"], "scene fingerprint differs after rollback")
        _ok(not [o for o in bpy.data.objects if o.name.startswith("T_ghost")], "ghost objects survived rollback")
        _ok(len(bpy.context.scene.objects) == n0, "object count changed after rollback")
        return "failed run rolled back and verified"
    _run("execute: transactional rollback (undo-stack based)", t_rollback, report)


def _tests_extended(report, call):
    """Checks for the typed command families. Everything created is named T_* so cleanup removes it."""
    import os

    def t_objects_materials():
        d = call("object_create", {"kind": "cylinder", "name": "T_pole", "size": [0.4, 0.4, 3], "location": [0, 0, 1.5],
                                   "material": {"name": "T_paint", "color": "#88aa99"}})
        _ok(abs(d["dimensions"][2] - 3) < 0.02, f"cylinder size not honoured: {d['dimensions']}")
        d = call("object_create", {"kind": "cube", "name": "T_junk", "bogus": 1})
        _ok("bogus" in d.get("ignored_params", []), "ignored parameter was not reported")
        call("material_create", {"name": "T_pbr", "color": "#cc3322", "rough": 0.4, "metal": 0.0})
        call("material_assign", {"names": ["T_pole"], "material": "T_pbr", "mode": "replace"})
        _ok(bpy.data.objects["T_pole"].material_slots[0].material.name == "T_pbr", "material_assign failed")
        return "create (size honoured, ignored params reported), material create/assign"
    _run("typed: objects and materials", t_objects_materials, report)

    def t_modifiers():
        call("modifier_add", {"object": "T_pole", "type": "bevel", "settings": {"width": 0.02, "segments": 2}})
        try:
            call("modifier_add", {"object": "T_pole", "type": "bevel", "settings": {"nonsense": 1}})
            raise AssertionError("invalid modifier setting was accepted")
        except CommandError as e:
            _ok(e.type == "BadSettings", e.type)
        _ok(len(bpy.data.objects["T_pole"].modifiers) == 1, "failed add left a modifier behind")
        r = call("modifier_apply", {"object": "T_pole", "name": "Bevel"})
        _ok(r[0]["verts_after"] > r[0]["verts_before"], "apply did not change geometry")
        return "add (atomic), apply"
    _run("typed: modifiers", t_modifiers, report)

    def t_animation():
        call("anim_settings", {"start": 1, "end": 24, "fps": 24})
        call("anim_preset", {"object": "T_pole", "kind": "bob", "length": 24, "step": 6})
        k = call("keyframes_list", {"object": "T_pole"})
        _ok(k["fcurves"] >= 1 and all(c["cyclic"] for c in k["curves"]), "bob preset did not loop")
        call("anim_clear", {"object": "T_pole"})
        return "preset loops, clear"
    _run("typed: animation", t_animation, report)

    def t_rig():
        call("armature_create", {"name": "T_rig", "bones": [{"name": "root", "head": [0, 0, 0], "tail": [0, 0, 1.5]},
                                                              {"name": "tip", "head": [0, 0, 1.5], "tail": [0, 0, 3],
                                                               "parent": "root", "connect": True}]})
        _ok(bpy.context.object is None or bpy.context.object.mode == "OBJECT", "left edit mode behind")
        call("object_create", {"kind": "cylinder", "name": "T_trunk", "size": [0.4, 0.4, 3], "location": [0, 0, 1.5]})
        r = call("rig_bind", {"armature": "T_rig", "mesh": "T_trunk", "method": "auto"})
        _ok(r[0]["vertex_groups"] == 2, f"expected 2 vertex groups, got {r[0]}")
        call("pose_set", {"armature": "T_rig", "poses": {"tip": {"rotation": [30, 0, 0]}}})
        call("pose_reset", {"armature": "T_rig"})
        return "armature from spec, auto-weight bind, pose, reset"
    _run("typed: rigging", t_rig, report)

    def t_scene_render_settings():
        r = call("render_settings_get", {"enums": True})
        _ok(r["valid"]["view_transform"] and r["available_engines"], "no engines / view transforms listed")
        d = call("render_settings_set", {"view_transform": "definitely-not-a-view"})
        err = d["errors"].get("view_settings.view_transform", {})
        _ok(err.get("valid"), "dynamic enum error did not list the real choices")
        call("world_set", {"mode": "color", "color": "#808080"})
        call("light_rig", {"preset": "three_point", "target": [0, 0, 0], "scale": 4, "prefix": "T_Rig"})
        _ok(len([o for o in bpy.data.objects if o.name.startswith("T_Rig_")]) == 3, "light rig size")
        return "render settings validated, world, light rig"
    _run("typed: scene, world, lighting", t_scene_render_settings, report)

    def t_assets_io():
        call("object_create", {"kind": "cube", "name": "T_crate", "scale": [2, 2, 2]})
        v = call("asset_validate", {"objects": ["T_crate"]})
        _ok(any(i["code"] == "unapplied_scale" for r in v["report"] for i in r["issues"]), "unapplied scale not detected")
        call("asset_fix", {"objects": ["T_crate"], "fixes": ["apply_scale", "unwrap"]})
        _ok(call("asset_validate", {"objects": ["T_crate"]})["ok"], "still failing after fix")
        from ..state import state
        out = []
        for ext_, kw in (("fbx", {"preset": "ue5"}), ("glb", {}), ("obj", {})):
            path = os.path.join(state.tmp_dir("selftest"), f"T_crate.{ext_}")
            d = call("export_scene", {"path": path, "objects": ["T_crate"], **kw})
            _ok(os.path.getsize(path) > 100, f"{ext_} export is empty")
            out.append(f"{ext_} {d['bytes']}B")
            os.remove(path)
        rep = call("scene_report", {})
        _ok(rep["objects"]["total"] >= 3, "scene_report counts wrong")
        return "validate -> fix -> re-validate, exports " + ", ".join(out)
    _run("typed: asset QA and export", t_assets_io, report)

    def t_api_search():
        d = call("api_search", {"query": "bevel modifier width"})
        _ok(any("BevelModifier.width" in r["name"] for r in d["results"]), "api_search missed BevelModifier.width")
        return f"{d['count']} hits on {d['version']}"
    _run("typed: api_search", t_api_search, report)

    def t_jobs():
        j = call("job_demo", {"steps": 2, "delay": 0.01})
        _ok(j["state"] in ("queued", "running"), j["state"])
        from ..state import state
        while state.jobs.tick(0.2):
            pass
        _ok(state.jobs.get(j["id"]).state == "done", "job did not finish")
        return "job started and finished"
    _run("jobs: start/progress/finish", t_jobs, report)


@command("selftest")
def selftest(params):
    # NOTE: undo (used by the rollback test) reloads data, so every bpy reference held across it goes stale.
    # Keep only *names* and re-fetch.
    wins = list(bpy.context.window_manager.windows)
    orig_name = bpy.context.scene.name
    test_name = "__forge_selftest__"
    try:
        safety_ckpt = create_checkpoint("pre-selftest", auto=True)["id"]
    except Exception as e:  # noqa: BLE001
        safety_ckpt = f"failed: {e}"
    ts = bpy.data.scenes.new(test_name)
    if wins:
        wins[0].scene = ts
    report = []

    def call(name, p):
        return COMMANDS[name](p)

    try:
        _tests(report, call)
        _tests_extended(report, call)
    finally:
        wins = list(bpy.context.window_manager.windows)
        orig = bpy.data.scenes.get(orig_name)
        if wins and orig is not None:
            wins[0].scene = orig
        h.set_default_collection(None)
        for o in list(bpy.data.objects):
            if o.name.startswith("T_"):
                bpy.data.objects.remove(o, do_unlink=True)
        for coll in (bpy.data.meshes, bpy.data.materials, bpy.data.lights, bpy.data.cameras, bpy.data.actions,
                     bpy.data.armatures, bpy.data.curves):
            for b in list(coll):
                if b.name.startswith("T_") or b.users == 0:
                    coll.remove(b)
        for c in list(bpy.data.collections):
            if c.name.startswith("T_"):
                bpy.data.collections.remove(c)
        t = bpy.data.scenes.get(test_name)
        if t is not None and len(bpy.data.scenes) > 1:
            bpy.data.scenes.remove(t)
    failed = [r for r in report if not r["ok"]]
    return {"blender": bpy.app.version_string, "passed": len(report) - len(failed), "failed": len(failed),
            "safety_checkpoint": safety_ckpt, "report": report}
