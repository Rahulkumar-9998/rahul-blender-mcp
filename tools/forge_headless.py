"""Start the Forge bridge inside a background Blender.

    blender -b my_scene.blend --python tools/forge_headless.py -- --port 9877 [--token SECRET]

Then point the MCP server at it (BLENDER_FORGE_PORT=9877). Handy for servers, CI and batch jobs.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "addon"))

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=9877)
ap.add_argument("--host", default="127.0.0.1")
ap.add_argument("--token", default=None)
a = ap.parse_args(argv)

from blender_forge_bridge.headless import serve  # noqa: E402

print(f"[forge] headless bridge on {a.host}:{a.port} (Ctrl+C to stop)", flush=True)
serve(a.port, a.token, a.host)
