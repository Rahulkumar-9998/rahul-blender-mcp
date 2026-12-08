"""Turn arbitrary Blender/Python values into JSON-safe structures."""
import base64

_VEC = {"Vector", "Euler", "Quaternion", "Color"}


def to_jsonable(o, depth=0, max_depth=6, max_items=500):
    if o is None or isinstance(o, (bool, int, str)):
        return o
    if isinstance(o, float):
        return round(o, 6) if o == o and o not in (float("inf"), float("-inf")) else str(o)
    if depth >= max_depth:
        return repr(o)[:200]
    tn = type(o).__name__
    if tn in _VEC:
        return [round(float(x), 6) for x in o]
    if tn == "Matrix":
        return [[round(float(x), 6) for x in row] for row in o]
    if isinstance(o, (bytes, bytearray)):
        return {"__bytes_base64__": base64.b64encode(bytes(o)).decode()[:4096], "length": len(o)}
    if isinstance(o, dict):
        items = list(o.items())[:max_items]
        return {str(k): to_jsonable(v, depth + 1, max_depth, max_items) for k, v in items}
    if isinstance(o, (list, tuple, set, frozenset)):
        seq = list(o)
        out = [to_jsonable(v, depth + 1, max_depth, max_items) for v in seq[:max_items]]
        if len(seq) > max_items:
            out.append(f"... {len(seq) - max_items} more")
        return out
    if hasattr(o, "bl_rna"):  # bpy ID / struct
        return {"__bpy__": tn, "name": getattr(o, "name", None)}
    try:
        seq = list(o)  # other iterables (bpy_prop_array, generators of numbers)
        if len(seq) <= max_items:
            return [to_jsonable(v, depth + 1, max_depth, max_items) for v in seq]
    except TypeError:
        pass
    return repr(o)[:500]
