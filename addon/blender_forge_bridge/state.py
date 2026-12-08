"""Process-wide mutable state for the bridge (kept free of `bpy` imports)."""
import os
import tempfile
import time
import uuid

from .core.jobs import JobManager


class State:
    def __init__(self):
        self.session_id = uuid.uuid4().hex[:12]
        self.epoch = 0                 # bumped whenever a file load/reset replaces the scene
        self.expect_reload = False     # set by commands that intentionally reload the file
        self.started = time.time()
        self.namespace = {}            # persistent execute() namespace
        self.checkpoints = {}          # id -> dict
        self.checkpoint_seq = 0
        self.server = None             # BridgeServer instance
        self.jobs = JobManager()       # background jobs (renders, exports)

    def tmp_dir(self, *parts):
        d = os.path.join(tempfile.gettempdir(), "blender_forge", self.session_id, *parts)
        os.makedirs(d, exist_ok=True)
        return d


state = State()
