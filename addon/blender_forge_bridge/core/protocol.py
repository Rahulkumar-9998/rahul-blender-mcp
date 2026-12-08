"""Wire protocol: newline-delimited UTF-8 JSON, one response per request.

Request : {"id": str, "cmd": str, "params": {...}, "token": str|None, "timeout": float|None}
Response: {"id": str, "ok": bool, "data": ..., "error": {...}, "meta": {...}}
"""
import json

PROTOCOL_VERSION = 1
MAX_MESSAGE_BYTES = 512 * 1024 * 1024


def encode(msg):
    text = json.dumps(msg, separators=(",", ":"), ensure_ascii=False, default=repr)
    return (text + "\n").encode("utf-8")


def decode(line):
    msg = json.loads(line.decode("utf-8"))
    if not isinstance(msg, dict):
        raise ValueError("message must be a JSON object")
    return msg


class LineReader:
    """Buffered newline-delimited reader over a blocking socket."""

    def __init__(self, sock, chunk=1 << 20):
        self.sock = sock
        self.chunk = chunk
        self.buf = bytearray()

    def read_line(self):
        """Return the next non-empty line (bytes) or None on EOF."""
        while True:
            i = self.buf.find(b"\n")
            if i >= 0:
                line = bytes(self.buf[:i])
                del self.buf[: i + 1]
                if line.strip():
                    return line
                continue
            if len(self.buf) > MAX_MESSAGE_BYTES:
                raise ValueError("message too large")
            data = self.sock.recv(self.chunk)
            if not data:
                return None
            self.buf.extend(data)
