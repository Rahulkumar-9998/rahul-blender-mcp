"""Static pre-flight scan of code before it runs inside Blender.

Findings have a level:
  block - refused unless the caller passes allow_dangerous=True
          (leaves the sandbox: shell, network, deleting files, resetting/quitting the session)
  warn  - allowed, but a file checkpoint is taken first so it can be undone
          (mass deletion, purging data, changing the current file path)
"""
import ast

BLOCK_CALLS = {
    "os.system": "runs a shell command",
    "os.popen": "runs a shell command",
    "os.remove": "deletes a file",
    "os.unlink": "deletes a file",
    "os.rmdir": "deletes a directory",
    "os.removedirs": "deletes directories",
    "shutil.rmtree": "deletes a directory tree",
    "bpy.ops.wm.quit_blender": "quits Blender (the whole session is lost)",
    "bpy.ops.wm.read_factory_settings": "resets the whole session",
    "bpy.ops.wm.read_homefile": "resets the whole session",
    "bpy.ops.wm.open_mainfile": "replaces the open file (the session is lost)",
    "bpy.ops.wm.revert_mainfile": "reverts the open file (unsaved work is lost)",
    "bpy.ops.wm.save_mainfile": "overwrites the user's .blend file on disk",
    "bpy.ops.wm.save_userpref": "changes the user's Blender preferences",
}
BLOCK_PREFIXES = {
    "subprocess.": "spawns a process",
    "socket.": "opens a network socket",
    "urllib.": "accesses the network",
    "requests.": "accesses the network",
    "http.client.": "accesses the network",
    "ctypes.": "calls native code",
}
BLOCK_IMPORTS = {"subprocess", "socket", "urllib", "requests", "http", "ctypes"}
WARN_CALLS = {
    "h.clear_scene": "removes every object in the scene",
    "bpy.ops.object.delete": "deletes objects",
    "bpy.data.orphans_purge": "purges unused data-blocks",
    "bpy.ops.outliner.orphans_purge": "purges unused data-blocks",
    "bpy.data.batch_remove": "removes data-blocks",
}


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def scan(tree):
    """Return a list of {level, rule, message, line} for an ast.Module."""
    out = []

    def add(level, rule, message, node):
        out.append({"level": level, "rule": rule, "message": message,
                    "line": getattr(node, "lineno", None)})

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in BLOCK_IMPORTS:
                    add("block", f"import {a.name}", f"imports '{a.name}' (process/network/native access)", node)
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] in BLOCK_IMPORTS:
                add("block", f"import {node.module}", f"imports '{node.module}' (process/network/native access)", node)
        elif isinstance(node, ast.Call):
            name = _dotted(node.func)
            if not name:
                continue
            if name in BLOCK_CALLS:
                add("block", name, f"{name}: {BLOCK_CALLS[name]}", node)
                continue
            pre = next((p for p in BLOCK_PREFIXES if name.startswith(p)), None)
            if pre:
                add("block", name, f"{name}: {BLOCK_PREFIXES[pre]}", node)
                continue
            if name in WARN_CALLS:
                add("warn", name, f"{name}: {WARN_CALLS[name]}", node)
            elif name.startswith("bpy.data.") and name.endswith(".remove"):
                add("warn", name, f"{name}: removes data-blocks", node)
            elif name == "bpy.ops.wm.save_as_mainfile":
                copy = next((k.value for k in node.keywords if k.arg == "copy"), None)
                if not (isinstance(copy, ast.Constant) and copy.value is True):
                    add("warn", name, "save_as_mainfile without copy=True changes the current file path", node)
    return out


def blocked(findings):
    return [f for f in findings if f["level"] == "block"]


def warnings(findings):
    return [f for f in findings if f["level"] == "warn"]
