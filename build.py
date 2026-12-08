"""Build dist/blender_forge_bridge-<version>.zip (Blender extension layout: manifest at the zip root)."""
import os
import re
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "addon", "blender_forge_bridge")
ver = re.search(r'^version\s*=\s*"([\d.]+)"', open(os.path.join(SRC, "blender_manifest.toml")).read(), re.M).group(1)
out_dir = os.path.join(ROOT, "dist")
os.makedirs(out_dir, exist_ok=True)
out = os.path.join(out_dir, f"blender_forge_bridge-{ver}.zip")
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for base, dirs, files in os.walk(SRC):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for f in files:
            if f.endswith((".pyc", ".pyo")):
                continue
            p = os.path.join(base, f)
            z.write(p, os.path.relpath(p, SRC))
print("built", out)
