"""Images in and out, image comparison, and golden-image checks for visual regression tests.

    from gdweaver import visual
    rgb = renderer.capture()
    visual.write_png("shot.png", rgb)
    diff = visual.compare(rgb, visual.read_png("golden/shot.png"))
    print(diff)                      # changed 0.03% of pixels, max 9/255, PSNR 61.2 dB
    visual.assert_matches(rgb, "golden/shot.png")   # pytest-friendly; writes the golden once

Needs numpy only: PNG files are read and written here (8-bit grey, grey+alpha, RGB and RGBA,
non-interlaced, which is what Godot's Image.save_png and write_png produce), so no imaging
library is required. Depth maps and other float arrays are stored as .npy.

Renders are repeatable on one machine and driver, but not bit-identical across GPUs and
drivers. A golden test therefore allows a per-pixel threshold and a fraction of pixels that
may exceed it; keep goldens per machine (or per CI runner) rather than in a shared folder.
"""
from __future__ import annotations

import os
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    import numpy as np

UPDATE_ENV = "GDWEAVER_UPDATE_GOLDENS"
_SIG = b"\x89PNG\r\n\x1a\n"
_CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}          # PNG colour type -> channels
_COLOR_TYPE = {1: 0, 2: 4, 3: 2, 4: 6}


def _np() -> Any:
    try:
        import numpy as np
    except ImportError:  # pragma: no cover
        raise ImportError("gdweaver.visual needs numpy: pip install numpy") from None
    return np


class ImageMismatch(AssertionError):
    """An image differs from its golden by more than the allowed amount."""


# --- PNG ----------------------------------------------------------------------------------

def write_png(path: str | os.PathLike, image: "np.ndarray", *, overwrite: bool = True) -> Path:
    """Write a (h, w), (h, w, 1|2|3|4) uint8 array (or a float array in 0..1, which is
    rounded) as an 8-bit PNG. Returns the path."""
    np = _np()
    a = np.asarray(image)
    if a.dtype != np.uint8:
        if not np.issubdtype(a.dtype, np.floating):
            raise TypeError(f"write_png takes uint8 or float images, got {a.dtype}")
        a = np.clip(np.rint(a * 255.0), 0, 255).astype(np.uint8)
    if a.ndim == 2:
        a = a[..., None]
    if a.ndim != 3 or a.shape[2] not in _COLOR_TYPE:
        raise ValueError(f"write_png takes (h, w) or (h, w, 1-4) arrays, got shape {a.shape}")
    h, w, ch = a.shape
    p = Path(path)
    if p.exists() and not overwrite:
        raise FileExistsError(f"{p} exists; pass overwrite=True to replace it")
    raw = np.empty((h, w * ch + 1), np.uint8)
    raw[:, 0] = 0                                     # filter type None on every row
    raw[:, 1:] = a.reshape(h, w * ch)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, _COLOR_TYPE[ch], 0, 0, 0)
    data = _SIG + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw.tobytes(), 6)) + chunk(b"IEND", b"")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return p


def read_png(path: str | os.PathLike) -> "np.ndarray":
    """Read an 8-bit, non-interlaced PNG (grey, grey+alpha, RGB, RGBA) as a (h, w, channels)
    uint8 array ((h, w) for grey)."""
    np = _np()
    b = Path(path).read_bytes()
    if b[:8] != _SIG:
        raise ValueError(f"{path} is not a PNG file")
    pos, idat, hdr = 8, [], None
    while pos < len(b):
        n, = struct.unpack(">I", b[pos:pos + 4])
        kind = b[pos + 4:pos + 8]
        data = b[pos + 8:pos + 8 + n]
        pos += 12 + n
        if kind == b"IHDR":
            hdr = struct.unpack(">IIBBBBB", data)
        elif kind == b"IDAT":
            idat.append(data)
        elif kind == b"IEND":
            break
    if hdr is None:
        raise ValueError(f"{path}: no IHDR chunk")
    w, h, depth, ctype, _, _, interlace = hdr
    if depth != 8 or ctype not in _CHANNELS or interlace:
        raise ValueError(f"{path}: only 8-bit non-interlaced grey/RGB(A) PNGs are supported "
                         f"(bit depth {depth}, colour type {ctype}, interlace {interlace})")
    ch = _CHANNELS[ctype]
    stride = w * ch
    raw = np.frombuffer(zlib.decompress(b"".join(idat)), np.uint8).reshape(h, stride + 1)
    out = np.zeros((h, stride), np.uint8)
    prev = np.zeros(stride, np.int32)
    for y in range(h):
        f = int(raw[y, 0])
        line = raw[y, 1:].astype(np.int32)
        if f == 0:
            cur = line
        elif f == 2:
            cur = (line + prev) & 255
        elif f == 1:      # Sub: a running sum per channel
            cur = np.cumsum(line.reshape(w, ch), axis=0).reshape(stride) & 255
        elif f in (3, 4):  # Average, Paeth: depend on the reconstructed left pixel
            cur = np.zeros(stride, np.int32)
            L = line.reshape(w, ch)
            U = prev.reshape(w, ch)
            C = cur.reshape(w, ch)
            zero = np.zeros(ch, np.int32)
            for x in range(w):
                left = C[x - 1] if x else zero
                up = U[x]
                if f == 3:
                    pred = (left + up) >> 1
                else:
                    ul = U[x - 1] if x else zero
                    pa, pb, pc = np.abs(up - ul), np.abs(left - ul), np.abs(left + up - 2 * ul)
                    pred = np.where((pa <= pb) & (pa <= pc), left, np.where(pb <= pc, up, ul))
                C[x] = (L[x] + pred) & 255
        else:
            raise ValueError(f"{path}: bad PNG filter type {f} on row {y}")
        out[y] = cur
        prev = cur
    a = out.reshape(h, w, ch)
    return a[..., 0] if ch == 1 else a


def save(path: str | os.PathLike, image: "np.ndarray") -> Path:
    """write_png for 8-bit images; numpy's .npy for float data such as depth maps."""
    np = _np()
    a = np.asarray(image)
    p = Path(path)
    if p.suffix.lower() == ".npy":
        p.parent.mkdir(parents=True, exist_ok=True)
        np.save(p, a)
        return p
    return write_png(p, a)


def load(path: str | os.PathLike) -> "np.ndarray":
    p = Path(path)
    if p.suffix.lower() == ".npy":
        return _np().load(p)
    return read_png(p)


# --- comparison ------------------------------------------------------------------------------

@dataclass
class Diff:
    """How two images differ. For 8-bit images the values are in 0..255 units."""
    shape: tuple[int, ...]
    max_diff: float               # largest per-channel difference
    mean_diff: float              # mean absolute per-channel difference
    changed: float                # fraction of pixels with any channel above the threshold
    threshold: float
    psnr: float                   # dB (inf when identical)
    diff_image: Any = None        # (h, w) uint8: 255 where a pixel changed, else its scaled difference

    @property
    def identical(self) -> bool:
        return self.max_diff == 0

    def __str__(self) -> str:
        if self.identical:
            return "identical"
        return (f"changed {self.changed * 100:.3f}% of pixels (threshold {self.threshold:g}), "
                f"max {self.max_diff:g}, mean {self.mean_diff:.4g}, PSNR {self.psnr:.1f} dB")


def compare(a: "np.ndarray", b: "np.ndarray", *, threshold: float | None = None) -> Diff:
    """Compare two images of the same shape. threshold is the per-channel difference a pixel
    may have without counting as changed (default: 2/255 for 8-bit images, 1e-3 relative for
    float data such as depth, where inf equals inf)."""
    np = _np()
    a = np.asarray(a)
    b = np.asarray(b)
    if a.shape != b.shape:
        raise ValueError(f"images differ in shape: {a.shape} vs {b.shape}")
    integer = a.dtype == np.uint8 and b.dtype == np.uint8
    fa, fb = a.astype(np.float64), b.astype(np.float64)
    if integer:
        d = np.abs(fa - fb)
        thr = 2.0 if threshold is None else float(threshold)
        peak = 255.0
    else:
        both_inf = np.isinf(fa) & np.isinf(fb) & (np.sign(fa) == np.sign(fb))
        with np.errstate(invalid="ignore"):
            d = np.where(both_inf, 0.0, np.abs(fa - fb))
        d = np.where(np.isnan(d), np.inf, d)      # NaN against anything counts as different
        if threshold is None:
            finite = np.abs(fa[np.isfinite(fa)])
            scale = float(finite.max()) if finite.size else 1.0
            thr = 1e-3 * max(scale, 1e-12)
        else:
            thr = float(threshold)
        peak = float(np.abs(fa[np.isfinite(fa)]).max()) if np.isfinite(fa).any() else 1.0
    per_px = d if d.ndim == 2 else d.max(axis=-1)
    changed = float((per_px > thr).mean()) if per_px.size else 0.0
    finite_d = d[np.isfinite(d)]
    mse = float((finite_d ** 2).mean()) if finite_d.size else 0.0
    psnr = float("inf") if mse == 0 and np.isfinite(d).all() else (
        10 * np.log10(peak * peak / mse) if mse > 0 else 0.0)
    m = float(d.max()) if d.size else 0.0
    if not np.isfinite(m):
        m = float("inf")
    with np.errstate(over="ignore", invalid="ignore"):
        scaled = np.clip(np.nan_to_num(per_px / max(thr, 1e-12) * 32.0, posinf=255.0), 0, 254)
    vis = np.where(per_px > thr, 255, scaled).astype(np.uint8)
    mean = float(np.nan_to_num(d, posinf=0).mean()) if d.size else 0.0
    return Diff(tuple(a.shape), m, mean, changed, thr, psnr, vis)


def assert_matches(image: "np.ndarray", golden: str | os.PathLike, *, threshold: float | None = None,
                   max_changed: float = 0.001, update: bool | None = None) -> Diff:
    """Compare an image with a golden file (.png for 8-bit images, .npy for float arrays).

    The golden is written when it does not exist yet, or when update=True or the
    GDWEAVER_UPDATE_GOLDENS environment variable is set; the test then passes. Otherwise more
    than max_changed (a fraction, 0.001 = 0.1%) of pixels over the threshold raises
    ImageMismatch, after writing <golden>.actual.png and <golden>.diff.png beside it so the
    change can be looked at. Returns the Diff."""
    np = _np()
    g = Path(golden)
    if update is None:
        update = bool(os.environ.get(UPDATE_ENV))
    img = np.asarray(image)
    if update or not g.exists():
        save(g, img)
        return compare(img, img, threshold=threshold)
    ref = load(g)
    if ref.shape != img.shape:
        _save_failure(g, img, None)
        raise ImageMismatch(f"{g}: golden shape {ref.shape}, image shape {img.shape} "
                            f"(set {UPDATE_ENV}=1 to accept the new image)")
    d = compare(ref, img, threshold=threshold)
    if d.changed > max_changed:
        _save_failure(g, img, d)
        raise ImageMismatch(f"{g}: {d}; allowed {max_changed * 100:g}% changed pixels. Wrote "
                            f"{g.name}.actual and {g.name}.diff.png beside it "
                            f"(set {UPDATE_ENV}=1 to accept the new image)")
    for extra in (_actual_path(g), g.with_name(g.name + ".diff.png")):
        extra.unlink(missing_ok=True)
    return d


def _actual_path(g: Path) -> Path:
    return g.with_name(g.name + (".actual.npy" if g.suffix.lower() == ".npy" else ".actual.png"))


def _save_failure(g: Path, img: Any, d: Diff | None) -> None:
    save(_actual_path(g), img)
    if d is not None and d.diff_image is not None:
        write_png(g.with_name(g.name + ".diff.png"), d.diff_image)


def colorize_ids(ids: "np.ndarray") -> "np.ndarray":
    """Instance ids as a (h, w, 3) uint8 picture with a distinct colour per id (0 is black)."""
    np = _np()
    x = ids.astype(np.uint64) * np.uint64(2654435761)
    rgb = np.stack([(x >> np.uint64(s)) & np.uint64(255) for s in (0, 8, 16)], axis=-1).astype(np.uint8)
    rgb = (rgb // 2 + 64).astype(np.uint8)
    rgb[ids == 0] = 0
    return rgb


def depth_to_png(depth: "np.ndarray", near: float | None = None, far: float | None = None) -> "np.ndarray":
    """A depth map as a (h, w) uint8 picture: near is white, far and empty are black."""
    np = _np()
    d = np.asarray(depth, np.float64)
    finite = d[np.isfinite(d)]
    if finite.size == 0:
        return np.zeros(d.shape, np.uint8)
    lo = float(finite.min()) if near is None else near
    hi = float(finite.max()) if far is None else far
    if near is not None and far is not None and far <= near:
        raise ValueError(f"depth_to_png: far ({far}) must be greater than near ({near})")
    t = np.clip((d - lo) / max(hi - lo, 1e-12), 0, 1)
    out = np.rint((1 - t) * 255).astype(np.uint8)
    out[~np.isfinite(d)] = 0
    return out
