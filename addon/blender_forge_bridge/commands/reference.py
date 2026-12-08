"""Reference-image tools: palette extraction and render-vs-reference comparison with actionable feedback."""
import base64
import os
import time

import bpy

from ..core.registry import CommandError, command
from ..state import state

_REGIONS = ["top-left", "top", "top-right", "left", "centre", "right", "bottom-left", "bottom", "bottom-right"]


def _np():
    try:
        import numpy as np
        return np
    except ImportError:
        raise CommandError("NoNumpy", "this tool needs numpy, which this Blender build does not ship")


def _load(path, size=None):
    """Load an image file into a float32 (H, W, 3) array of raw sRGB-encoded values, top row first."""
    np = _np()
    p = os.path.abspath(bpy.path.abspath(path))
    if not os.path.exists(p):
        raise CommandError("FileNotFound", f"image not found: {p}")
    img = bpy.data.images.load(p, check_existing=False)
    try:
        img.colorspace_settings.name = "Non-Color"           # raw encoded values, no colour-management surprises
        if size:
            img.scale(int(size[0]), int(size[1]))
        w, h = img.size
        if w == 0 or h == 0:
            raise CommandError("BadImage", f"cannot decode {p}")
        a = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(a)
        a = a.reshape(h, w, 4)[::-1, :, :3].copy()           # Blender stores bottom row first
        return a, (w, h)
    finally:
        bpy.data.images.remove(img)


def _hex(c):
    return "#%02x%02x%02x" % tuple(int(round(max(0, min(1, x)) * 255)) for x in c)


def _kmeans(px, k, seed=1, iters=8):
    np = _np()
    rng = np.random.default_rng(seed)
    if len(px) > 20000:
        px = px[rng.choice(len(px), 20000, replace=False)]
    cent = px[rng.choice(len(px), k, replace=False)].copy()
    for _ in range(iters):
        d = ((px[:, None, :] - cent[None]) ** 2).sum(-1)
        lab = d.argmin(1)
        for j in range(k):
            m = lab == j
            if m.any():
                cent[j] = px[m].mean(0)
    d = ((px[:, None, :] - cent[None]) ** 2).sum(-1)
    lab = d.argmin(1)
    frac = np.bincount(lab, minlength=k) / len(px)
    order = np.argsort(-frac)
    return cent[order], frac[order]


@command("image_palette")
def image_palette(params):
    """Dominant colours of an image (k-means) plus a 3x3 region grid of average colours: use it to pick materials
    and to see where each colour lives."""
    np = _np()
    a, (w, h) = _load(params.get("path"))
    k = max(2, min(int(params.get("colors", 6)), 12))
    cent, frac = _kmeans(a.reshape(-1, 3), k)
    ys, xs = np.array_split(np.arange(a.shape[0]), 3), np.array_split(np.arange(a.shape[1]), 3)
    grid = {}
    for gy in range(3):
        for gx in range(3):
            cell = a[ys[gy][0]:ys[gy][-1] + 1, xs[gx][0]:xs[gx][-1] + 1].reshape(-1, 3)
            grid[_REGIONS[gy * 3 + gx]] = _hex(cell.mean(0))
    lum = a @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    return {"size": [w, h], "palette": [{"hex": _hex(c), "fraction": round(float(f), 3)} for c, f in zip(cent, frac)],
            "regions": grid, "brightness": round(float(lum.mean()), 3), "contrast": round(float(lum.std()), 3)}


def _save_png(arr, path):
    np = _np()
    h, w, _ = arr.shape
    img = bpy.data.images.new("forge_tmp", w, h, alpha=False)
    try:
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[..., :3] = np.clip(arr[::-1], 0, 1)
        img.colorspace_settings.name = "Non-Color"
        img.pixels.foreach_set(rgba.ravel())
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)


def _sobel(g):
    np = _np()
    gx = np.zeros_like(g)
    gy = np.zeros_like(g)
    gx[:, 1:-1] = g[:, 2:] - g[:, :-2]
    gy[1:-1, :] = g[2:, :] - g[:-2, :]
    return np.hypot(gx, gy)


def _corr(a, b):
    np = _np()
    a, b = a.ravel() - a.mean(), b.ravel() - b.mean()
    d = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / d) if d > 1e-9 else 0.0


@command("compare_reference")
def compare_reference(params):
    """Render the scene camera at the reference's aspect and compare with the reference image.
    Returns metrics, per-region colour differences with plain-language hints, and a side-by-side PNG
    (reference | render | difference) saved to `out_path` or a temp file."""
    np = _np()
    ref_path = params.get("reference")
    if not ref_path:
        raise CommandError("BadParams", "`reference` (image path) is required")
    N = max(128, min(int(params.get("size", 384)), 1024))
    ref0, (rw, rh) = _load(ref_path)
    tw, th = N, max(64, int(round(N * rh / rw)))
    from .render import render_preview
    rp = render_preview({"camera": params.get("camera"), "width": tw, "height": th, "samples": params.get("samples", 16),
                         "engine": params.get("engine")})
    png = base64.b64decode(rp["png_base64"])
    tmp = os.path.join(state.tmp_dir("compare"), f"render_{int(time.time() * 1000)}.png")
    with open(tmp, "wb") as f:
        f.write(png)
    try:
        ren, _ = _load(tmp, size=(tw, th))
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    ref, _ = _load(ref_path, size=(tw, th))
    L = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    lr, lg = ref @ L, ren @ L
    mad = float(np.abs(ref - ren).mean())
    lum_corr = _corr(lr, lg)
    edge_corr = _corr(_sobel(lr), _sobel(lg))

    def hist(a):
        q = np.clip((a * 3.999).astype(int), 0, 3)
        idx = q[..., 0] * 16 + q[..., 1] * 4 + q[..., 2]
        hh = np.bincount(idx.ravel(), minlength=64).astype(np.float32)
        return hh / hh.sum()

    colour_overlap = float(np.minimum(hist(ref), hist(ren)).sum())
    score = max(0.0, min(1.0, 0.35 * (1 - mad * 2.5) + 0.25 * max(lum_corr, 0) + 0.2 * max(edge_corr, 0) + 0.2 * colour_overlap))
    # 3x3 region analysis
    ys, xs = np.array_split(np.arange(th), 3), np.array_split(np.arange(tw), 3)
    regions = []
    for gy in range(3):
        for gx in range(3):
            sl = (slice(ys[gy][0], ys[gy][-1] + 1), slice(xs[gx][0], xs[gx][-1] + 1))
            a, b = ref[sl].reshape(-1, 3).mean(0), ren[sl].reshape(-1, 3).mean(0)
            dl = float((b @ L) - (a @ L))
            hint = []
            if abs(dl) > 0.08:
                hint.append("render is too bright here" if dl > 0 else "render is too dark here")
            dc = b - a
            if np.abs(dc - dc.mean()).max() > 0.08:
                ch = int(np.abs(dc - dc.mean()).argmax())
                hint.append(f"{'more' if (dc - dc.mean())[ch] > 0 else 'less'} {'red green blue'.split()[ch]} than the reference")
            regions.append({"region": _REGIONS[gy * 3 + gx], "reference": _hex(a), "render": _hex(b),
                            "difference": round(float(np.abs(a - b).mean()), 3), "hint": "; ".join(hint) or "close"})
    worst = sorted(regions, key=lambda x: -x["difference"])[:3]
    diff = np.abs(ref - ren)
    heat = np.clip(np.stack([diff.mean(-1) * 3, diff.mean(-1) * 1.0, diff.mean(-1) * 0.3], -1), 0, 1)
    sheet = np.concatenate([ref, ren, heat], axis=1)
    out = params.get("out_path") or os.path.join(state.tmp_dir("compare"), f"compare_{int(time.time() * 1000)}.png")
    out = os.path.abspath(bpy.path.abspath(out))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    _save_png(sheet, out)
    with open(out, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    from .renderjobs import lighting_warnings
    warns = lighting_warnings(bpy.context.scene) if "WORKBENCH" not in rp["engine"].upper() else []
    verdict = "very close" if score > 0.8 else "close" if score > 0.65 else "recognisable" if score > 0.5 else "far off"
    return {"score": round(score, 3), "verdict": verdict,
            "metrics": {"mean_abs_diff": round(mad, 4), "luminance_correlation": round(lum_corr, 3),
                        "edge_correlation": round(edge_corr, 3), "colour_overlap": round(colour_overlap, 3)},
            "warnings": warns, "worst_regions": worst, "regions": regions, "sheet_path": out, "png_base64": b64,
            "sheet_layout": "reference | render | difference (brighter = more different)",
            "note": "scores compare composition, tone and colour, not object correctness: use them to steer, then look at the images"}
