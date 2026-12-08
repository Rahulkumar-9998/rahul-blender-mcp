"""Blender API drift knowledge base.

Used three ways: pre-flight lint (before running), error hints (after a
failure) and the `api_notes` command.  Entries come from Blender release notes
and from failures seen in practice; they are *hints* - confirm with
`api_check` / `describe_rna`, which ask the running Blender directly.
"""
import re

NOTES = [
    dict(id="action-fcurves", since=(5, 0), until=None,
         code=r"\.fcurves\b", error=r"has no attribute 'fcurves'",
         message="Action.fcurves no longer exists (layered/slotted actions).",
         fix="Use h.fcurves(obj_or_action), or action.layers[i].strips[j].channelbag(slot).fcurves."),
    dict(id="auto-smooth", since=(4, 1), until=None,
         code=r"use_auto_smooth|auto_smooth_angle", error=r"use_auto_smooth|auto_smooth_angle",
         message="Mesh auto-smooth was removed in 4.1.",
         fix="Use h.shade(obj, smooth=True/False) or the 'Smooth by Angle' modifier."),
    dict(id="principled-renames", since=(4, 0), until=None,
         code=r"inputs\[\s*['\"](Specular|Emission|Subsurface Color|Clearcoat Gloss)['\"]\s*\]",
         error=r"key ['\"](Specular|Emission|Subsurface Color|Clearcoat Gloss)['\"] not found",
         message="Principled BSDF sockets were renamed in 4.0.",
         fix="'Specular'->'Specular IOR Level', 'Emission'->'Emission Color' (+'Emission Strength'). "
             "List real names with blender_node_sockets('ShaderNodeBsdfPrincipled') or use h.mat()."),
    dict(id="eevee-id-next", since=(4, 2), until=(5, 0),
         code=r"['\"]BLENDER_EEVEE['\"]", error=r"enum ['\"]BLENDER_EEVEE['\"] not found",
         message="In Blender 4.2-4.x the EEVEE engine id is 'BLENDER_EEVEE_NEXT'.",
         fix="Use h.set_engine('EEVEE'), which picks the valid id for this version."),
    dict(id="eevee-id-legacy", since=(5, 0), until=None,
         code=r"BLENDER_EEVEE_NEXT", error=r"enum ['\"]BLENDER_EEVEE_NEXT['\"] not found",
         message="In Blender 5.x the EEVEE engine id is 'BLENDER_EEVEE' again.",
         fix="Use h.set_engine('EEVEE'), which picks the valid id for this version."),
    dict(id="musgrave", since=(4, 1), until=None,
         code=r"ShaderNodeTexMusgrave", error=r"ShaderNodeTexMusgrave",
         message="The Musgrave texture node was merged into Noise in 4.1.",
         fix="Use ShaderNodeTexNoise (noise_type / normalize inputs)."),
    dict(id="calc-normals", since=(4, 0), until=None,
         code=r"\.calc_normals\(", error=r"calc_normals",
         message="Mesh.calc_normals() was removed; normals are computed automatically.",
         fix="Delete the call."),
    dict(id="ops-context", since=(0, 0), until=None,
         code=None, error=r"poll\(\) failed, context is incorrect|Operator bpy\.ops\.[\w.]+ poll\(\) failed",
         message="A bpy.ops operator was called without the context it needs.",
         fix="Prefer bpy.data / bmesh. If an operator is unavoidable: set view_layer.objects.active first, "
             "and wrap it in `with h.ui_override('VIEW_3D'):`."),
]


def version_tuple(v):
    if isinstance(v, str):
        v = re.findall(r"\d+", v)[:3]
    v = tuple(int(x) for x in v)
    return (v + (0, 0, 0))[:3]


def _applies(note, ver):
    v2 = ver[:2]
    return note["since"] <= v2 and (note["until"] is None or v2 < note["until"])


def _fmt(n):
    return {"id": n["id"], "problem": n["message"], "fix": n["fix"]}


def lint(code, version):
    ver = version_tuple(version)
    return [_fmt(n) for n in NOTES
            if n["code"] and _applies(n, ver) and re.search(n["code"], code)]


def hints_for_error(error_text, code, version):
    ver = version_tuple(version)
    out = []
    for n in NOTES:
        if _applies(n, ver) and n["error"] and re.search(n["error"], error_text):
            out.append(_fmt(n))
    if "AttributeError" in error_text or "has no attribute" in error_text:
        out.append({"id": "verify-api", "problem": "Attribute missing in this Blender version.",
                    "fix": "Check it with blender_api_check(['bpy.types.<Type>.<attr>']) or blender_describe_rna('<Type>')."})
    return out


def notes_for_version(version):
    ver = version_tuple(version)
    return [dict(_fmt(n), since=".".join(map(str, n["since"]))) for n in NOTES if _applies(n, ver)]
