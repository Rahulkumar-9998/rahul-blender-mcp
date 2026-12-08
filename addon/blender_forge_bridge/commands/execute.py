"""Transactional Python execution inside Blender.

Pipeline: parse -> safety scan -> lint -> snapshot (undo step) -> run with
captured stdout -> on error roll back + structured diagnostics, on success
return result/value/stdout and a diff of what changed in the scene.
"""
import ast
import contextlib
import io
import math
import time
import traceback

import bmesh
import bpy
import mathutils

from .. import helpers
from ..core import compat, safety
from ..core.registry import CommandError, command
from ..core.serialize import to_jsonable
from ..state import state
from ..util import ui_override, version
from .session import create_checkpoint, fingerprint

FILENAME = "<forge-code>"
MAX_OUTPUT = 20000


def base_namespace():
    return {
        "__name__": "__forge__", "bpy": bpy, "bmesh": bmesh, "math": math, "mathutils": mathutils,
        "Vector": mathutils.Vector, "Matrix": mathutils.Matrix, "Euler": mathutils.Euler,
        "Quaternion": mathutils.Quaternion, "Color": mathutils.Color, "h": helpers, "result": None,
    }


def _signature():
    sig = {}
    for o in bpy.context.scene.objects:
        sig[o.name] = (o.type, o.data.name if getattr(o, "data", None) else "",
                       tuple(round(v, 4) for v in o.location),
                       tuple(round(v, 4) for v in o.rotation_euler),
                       tuple(round(v, 4) for v in o.scale), len(o.modifiers),
                       o.parent.name if o.parent else "")
    return sig


def _diff(a, b, cap=40):
    created = sorted(set(b) - set(a))
    removed = sorted(set(a) - set(b))
    modified = sorted(k for k in set(a) & set(b) if a[k] != b[k])
    def cut(x):
        return x[:cap] + ([f"... +{len(x) - cap} more"] if len(x) > cap else [])
    return {"created": len(created), "removed": len(removed), "modified": len(modified),
            "created_names": cut(created), "removed_names": cut(removed), "modified_names": cut(modified)}


def _push(msg):
    try:
        with ui_override("VIEW_3D"):
            bpy.ops.ed.undo_push(message=msg)
        return True
    except Exception:
        return False


def _rollback():
    """Push the (broken) state as a step, then undo once -> back to the pre-run step."""
    try:
        with ui_override("VIEW_3D"):
            bpy.ops.ed.undo_push(message="forge: failed run")
            bpy.ops.ed.undo()
        return True
    except Exception:
        return False


def _clip(text):
    return text if len(text) <= MAX_OUTPUT else text[:MAX_OUTPUT] + f"\n... [{len(text) - MAX_OUTPUT} chars truncated]"


@command("execute")
def execute(params):
    code = params.get("code")
    if not isinstance(code, str) or not code.strip():
        raise CommandError("BadParams", "`code` must be a non-empty string")
    transactional = bool(params.get("transactional", True))
    persistent = bool(params.get("persistent", True))
    allow_dangerous = bool(params.get("allow_dangerous", False))
    ver = version()

    # 1. parse (structured syntax errors)
    try:
        tree = ast.parse(code, FILENAME)
    except SyntaxError as e:
        raise CommandError("SyntaxError", f"{e.msg} (line {e.lineno}, col {e.offset})",
                           line=e.lineno, source_line=(e.text or "").rstrip("\n"), rolled_back=False)

    # 2. safety
    findings = safety.scan(tree)
    blocked = safety.blocked(findings)
    if blocked and not allow_dangerous:
        raise CommandError(
            "SafetyBlocked", "Code contains operations that can damage the session or leave Blender.",
            findings=blocked,
            hint="Remove them, or if the user explicitly asked for this, retry with allow_dangerous=true.")
    warned = safety.warnings(findings)
    lint = compat.lint(code, ver)

    # 3. namespace
    ns = state.namespace if persistent else {}
    for k, v in base_namespace().items():
        ns.setdefault(k, v)
    ns["result"] = None

    # 4. snapshot
    checkpoint = None
    if warned or blocked:
        try:
            checkpoint = {k: v for k, v in create_checkpoint("auto-before-exec", auto=True).items() if k != "path"}
        except Exception as e:
            checkpoint = {"error": str(e)}
    sig_before, fp_before = _signature(), fingerprint()
    pushed = _push("forge: before run") if transactional else False

    # 5. run
    last_expr = None
    body = tree.body
    if body and isinstance(body[-1], ast.Expr):
        last_expr = ast.Expression(body[-1].value)
        tree.body = body[:-1]
    out, t0, value = io.StringIO(), time.perf_counter(), None
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            exec(compile(tree, FILENAME, "exec"), ns)
            if last_expr is not None:
                ast.fix_missing_locations(last_expr)
                value = eval(compile(last_expr, FILENAME, "eval"), ns)
    except BaseException as e:  # noqa: BLE001 - includes SystemExit from user code
        elapsed = (time.perf_counter() - t0) * 1000
        frames = [f for f in traceback.extract_tb(e.__traceback__) if f.filename == FILENAME]
        line = frames[-1].lineno if frames else None
        src = code.splitlines()[line - 1].strip() if line and line <= len(code.splitlines()) else None
        text = f"{type(e).__name__}: {e}"
        rolled = verified = False
        if transactional and pushed:
            rolled = _rollback()
            verified = rolled and fingerprint() == fp_before
            if rolled:
                for k in [k for k in ns if k not in base_namespace()]:
                    ns.pop(k, None)  # user variables may point at freed data now
        raise CommandError(
            "ExecutionError", text, line=line, source_line=src,
            traceback="".join(traceback.format_exception(type(e), e, e.__traceback__))[-3000:].replace(
                'File "<forge-code>"', "code"),
            stdout=_clip(out.getvalue()), hints=compat.hints_for_error(text, code, ver), lint=lint,
            rolled_back=rolled, rollback_verified=verified, namespace_reset=rolled,
            elapsed_ms=round(elapsed, 1),
            note=None if rolled else ("Changes made before the error were NOT rolled back." if transactional
                                      else "transactional=false: partial changes remain."))

    elapsed = (time.perf_counter() - t0) * 1000
    if transactional:
        _push("forge: execute")  # so one Ctrl+Z in the UI reverts the whole run
    changes = _diff(sig_before, _signature())
    return {
        "stdout": _clip(out.getvalue()),
        "result": to_jsonable(ns.get("result")),
        "value": to_jsonable(value) if value is not None else None,
        "changes": changes,
        "changed": fingerprint() != fp_before,
        "lint": lint,
        "warnings": [w["message"] for w in warned],
        "checkpoint": checkpoint,
        "elapsed_ms": round(elapsed, 1),
    }
