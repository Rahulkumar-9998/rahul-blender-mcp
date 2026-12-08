import os
from dataclasses import dataclass


@dataclass
class Config:
    host: str = "127.0.0.1"
    port: int = 9877
    token: str = ""
    timeout: float = 120.0          # default per-request timeout (seconds)
    connect_timeout: float = 3.0

    @classmethod
    def from_env(cls):
        return cls(
            host=os.environ.get("BLENDER_FORGE_HOST", "127.0.0.1"),
            port=int(os.environ.get("BLENDER_FORGE_PORT", "9877")),
            token=os.environ.get("BLENDER_FORGE_TOKEN", ""),
            timeout=float(os.environ.get("BLENDER_FORGE_TIMEOUT", "120")),
        )
