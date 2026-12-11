"""Pure-Python geometry for RIDGELINE: the circuit's centre line, the terrain around it and the
meshes built along it. No SDK import: build.py turns these lists into Godot resources.

Coordinates are Godot's: x east, y up, z south. The track runs clockwise seen from above,
starting on the main straight heading +x.
"""
from __future__ import annotations

import math
import random

# Control points: (x, z, height). The start line is at the first point.
CONTROL = [
    (-60, 0, 0.0), (60, 0, 0.0), (150, -4, 0.5), (215, -40, 2.0), (238, -110, 5.0),
    (215, -180, 9.0), (150, -205, 12.0), (95, -175, 12.0), (55, -120, 10.0), (0, -110, 8.0),
    (-45, -150, 6.5), (-70, -215, 5.0), (-135, -240, 3.5), (-205, -215, 2.0), (-245, -150, 1.0),
    (-240, -75, 0.5), (-190, -18, 0.0), (-130, 0, 0.0),
]
SCALE = 1.35          # applied to the control points' x and z
HEIGHT_SCALE = 1.6
HALF = 7.0            # half the asphalt width
SHOULDER = 11.0       # barrier line, from the centre
SKIRT = 13.5          # where the road's skirt meets the terrain
STEP = 2.0            # centre-line sample spacing (m)
WATER_Y = -3.0
LAKE = (10.0, -40.0, 0.0)  # filled in below: centre x, z and radius of the infield lake


def _catmull(p0, p1, p2, p3, t):
    t2, t3 = t * t, t * t * t
    return tuple(0.5 * (2 * b + (-a + c) * t + (2 * a - 5 * b + 4 * c - d) * t2 + (-a + 3 * b - 3 * c + d) * t3)
                 for a, b, c, d in zip(p0, p1, p2, p3))


def centre_line(control=CONTROL, step=STEP):
    """Closed Catmull-Rom spline through the control points, resampled every `step` metres.
    Returns a list of (x, y, z); the last point is not repeated."""
    control = [(x * SCALE, z * SCALE, h * HEIGHT_SCALE) for x, z, h in control]
    n = len(control)
    dense = []
    for i in range(n):
        p0, p1, p2, p3 = (control[(i + k - 1) % n] for k in range(4))
        for j in range(60):
            x, z, h = _catmull(p0, p1, p2, p3, j / 60)
            dense.append((x, h, z))
    # Resample by arc length.
    out = [dense[0]]
    acc = 0.0
    prev = dense[0]
    dense.append(dense[0])
    for p in dense[1:]:
        seg = math.dist(prev, p)
        while acc + seg >= step:
            f = (step - acc) / seg
            q = tuple(a + (b - a) * f for a, b in zip(prev, p))
            out.append(q)
            prev, seg, acc = q, math.dist(q, p), 0.0
        acc += seg
        prev = p
    if math.dist(out[-1], out[0]) < step * 0.5:
        out.pop()
    return _smooth_heights(out)


def _smooth_heights(pts, passes=40):
    ys = [p[1] for p in pts]
    n = len(ys)
    for _ in range(passes):
        ys = [(ys[i - 1] + 2 * ys[i] + ys[(i + 1) % n]) / 4 for i in range(n)]
    return [(p[0], y, p[2]) for p, y in zip(pts, ys)]


def frames(pts):
    """Per sample: (tangent, right) unit vectors in the ground plane (right = to the driver's right)."""
    n = len(pts)
    out = []
    for i in range(n):
        a, b = pts[i - 1], pts[(i + 1) % n]
        tx, tz = b[0] - a[0], b[2] - a[2]
        l = math.hypot(tx, tz)
        tx, tz = tx / l, tz / l
        out.append(((tx, tz), (-tz, tx)))   # right of +x heading is +z
    return out


def curvature(pts):
    """Signed curvature (1/m) per sample; positive turns right."""
    fr = frames(pts)
    n = len(pts)
    k = []
    for i in range(n):
        (ax, az), _ = fr[i - 1]
        (bx, bz), _ = fr[(i + 1) % n]
        cross = ax * bz - az * bx
        ang = math.atan2(cross, ax * bx + az * bz)
        k.append(ang / (2 * STEP))
    return k


def stats(pts):
    k = curvature(pts)
    n = len(pts)
    grades = [abs(pts[(i + 1) % n][1] - pts[i][1]) / STEP for i in range(n)]
    return {"length": n * STEP, "min_radius": 1 / max(abs(c) for c in k), "max_grade": max(grades)}


def speed_profile(pts, grip=15.5, brake=13.0, vmax=72.0):
    """Target speed (m/s) per sample for the AI: the corner limit sqrt(a / k) from a smoothed
    curvature, then a backward pass so it brakes in time."""
    k = curvature(pts)
    n = len(k)
    ks = [abs(c) for c in k]
    for _ in range(4):
        ks = [max(ks[i - 1], ks[i], ks[(i + 1) % n]) for i in range(n)]
    v = [min(vmax, math.sqrt(grip / max(c, 1e-4))) for c in ks]
    for _ in range(2):
        for i in range(n - 1, -1, -1):
            nxt = v[(i + 1) % n]
            v[i] = min(v[i], math.sqrt(nxt * nxt + 2 * brake * STEP))
    return v


# --- spatial index for "distance to the track" ----------------------------------------------------

class TrackIndex:
    def __init__(self, pts, cell=24.0):
        self.pts = pts
        self.cell = cell
        self.grid: dict = {}
        for i, p in enumerate(pts):
            self.grid.setdefault((int(p[0] // cell), int(p[2] // cell)), []).append(i)

    def nearest(self, x, z, reach=2):
        """(distance, index) of the nearest sample, or (inf, -1) beyond `reach` cells."""
        cx, cz = int(x // self.cell), int(z // self.cell)
        best, bi = float("inf"), -1
        for gx in range(cx - reach, cx + reach + 1):
            for gz in range(cz - reach, cz + reach + 1):
                for i in self.grid.get((gx, gz), ()):
                    p = self.pts[i]
                    d = (p[0] - x) ** 2 + (p[2] - z) ** 2
                    if d < best:
                        best, bi = d, i
        return math.sqrt(best), bi

    def lateral(self, x, z, reach=2):
        """(distance, height) using the segment to the nearest sample's neighbours."""
        d, i = self.nearest(x, z, reach)
        if i < 0:
            return d, 0.0
        n = len(self.pts)
        best = (d, self.pts[i][1])
        for j in (i - 1, i):
            a, b = self.pts[j % n], self.pts[(j + 1) % n]
            ex, ez = b[0] - a[0], b[2] - a[2]
            t = max(0.0, min(1.0, ((x - a[0]) * ex + (z - a[2]) * ez) / (ex * ex + ez * ez)))
            px, pz = a[0] + ex * t, a[2] + ez * t
            dd = math.hypot(x - px, z - pz)
            if dd < best[0]:
                best = (dd, a[1] + (b[1] - a[1]) * t)
        return best


# --- terrain ---------------------------------------------------------------------------------------

def _hash(ix, iz, seed):
    h = (ix * 374761393 + iz * 668265263 + seed * 2147483647) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((h ^ (h >> 16)) & 0xFFFF) / 65535.0


def value_noise(x, z, seed=0):
    ix, iz = math.floor(x), math.floor(z)
    fx, fz = x - ix, z - iz
    ux, uz = fx * fx * (3 - 2 * fx), fz * fz * (3 - 2 * fz)
    a, b = _hash(ix, iz, seed), _hash(ix + 1, iz, seed)
    c, d = _hash(ix, iz + 1, seed), _hash(ix + 1, iz + 1, seed)
    return (a + (b - a) * ux) + ((c + (d - c) * ux) - (a + (b - a) * ux)) * uz


def fbm(x, z, octaves=4, seed=0):
    s, amp, f, norm = 0.0, 1.0, 1.0, 0.0
    for o in range(octaves):
        s += value_noise(x * f, z * f, seed + o * 17) * amp
        norm += amp
        amp *= 0.5
        f *= 2.03
    return s / norm


def base_height(x, z):
    """Rolling hills, a bowl for the lake in the infield, rising ground towards the edges."""
    h = (fbm(x / 140, z / 140, 4, 3) - 0.45) * 30.0
    r = math.hypot(x + 10, z + 150)
    h += max(0.0, r - 380) * 0.14
    lx, lz, lr = LAKE
    dl = math.hypot(x - lx, z - lz)
    if dl < lr + 60:
        # Shore profile: a bowl under the water, then ground that stays above the waterline.
        shore = WATER_Y - 4.0 + 4.6 * (dl / lr) if dl < lr else WATER_Y + 0.6 + (dl - lr) * 0.12
        if dl < lr:
            h = shore
        else:
            f = (dl - lr) / 60.0
            f = f * f * (3 - 2 * f)
            h = shore * (1 - f) + max(h, shore) * f
    return h


def place_lake(pts):
    """Put the lake where the infield is widest: the infield point farthest from the track."""
    idx = TrackIndex(pts, cell=24.0)
    best = (0.0, 0.0, 0.0)
    for x in range(-320, 320, 6):
        for z in range(-330, -20, 6):
            if not inside(pts, x, z):
                continue
            d, _ = idx.nearest(x, z, reach=8)
            if d > best[2]:
                best = (float(x), float(z), d)
    global LAKE
    LAKE = (best[0], best[1], max(12.0, min(75.0, best[2] - 34.0)))
    return LAKE


def inside(pts, x, z):
    """Point-in-polygon test against the centre line."""
    c = False
    n = len(pts)
    for i in range(n):
        ax, az = pts[i][0], pts[i][2]
        bx, bz = pts[i - 1][0], pts[i - 1][2]
        if (az > z) != (bz > z) and x < (bx - ax) * (z - az) / (bz - az) + ax:
            c = not c
    return c


def terrain_height(idx, x, z):
    """Final terrain height: the base hills, pulled to just under the road near it."""
    h = base_height(x, z)
    d, rh = idx.lateral(x, z, reach=3)
    if d < 60:
        target = rh - 0.6
        f = max(0.0, min(1.0, (d - SKIRT + 1.0) / 40.0))
        f = f * f * (3 - 2 * f)
        h = target + (h - target) * f
    return h


# --- meshes ----------------------------------------------------------------------------------------

class Mesh:
    """Triangle list with indices; normals computed smooth or flat."""

    def __init__(self):
        self.v, self.n, self.uv, self.c, self.i = [], [], [], [], []

    def vert(self, p, uv=(0.0, 0.0), n=None, c=None):
        self.v.append(tuple(p))
        self.uv.append(tuple(uv))
        self.n.append(n)
        self.c.append(c)
        return len(self.v) - 1

    def tri(self, a, b, c):
        self.i += [a, b, c]

    def quad(self, a, b, c, d):
        """a-b-c-d counter-clockwise seen from the front (Godot culls clockwise... see flip)."""
        self.i += [a, b, c, a, c, d]

    def smooth_normals(self):
        acc = [[0.0, 0.0, 0.0] for _ in self.v]
        for k in range(0, len(self.i), 3):
            a, b, c = self.i[k:k + 3]
            pa, pb, pc = self.v[a], self.v[b], self.v[c]
            e1 = [pb[j] - pa[j] for j in range(3)]
            e2 = [pc[j] - pa[j] for j in range(3)]
            # Godot's front faces wind clockwise, so the outward normal is e2 x e1.
            nx = e2[1] * e1[2] - e2[2] * e1[1]
            ny = e2[2] * e1[0] - e2[0] * e1[2]
            nz = e2[0] * e1[1] - e2[1] * e1[0]
            for v in (a, b, c):
                acc[v][0] += nx
                acc[v][1] += ny
                acc[v][2] += nz
        for k, (nx, ny, nz) in enumerate(acc):
            if self.n[k] is None:
                l = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
                self.n[k] = (nx / l, ny / l, nz / l)
        return self

    def faces(self):
        return [self.v[j] for j in self.i]


def strip(pts, fr, offsets, heights, u, closed=True, v_scale=1.0, colors=None, mesh=None, subset=None):
    """A ribbon along the track. `offsets[k]` and `heights[k]` give, for each of the ribbon's
    cross-section points, its distance right of the centre line and its height above it.
    `u[k]` is the across-texture coordinate; v is the distance along the track."""
    m = mesh or Mesh()
    n = len(pts)
    rows = subset if subset is not None else list(range(n)) + ([0] if closed else [])
    base = len(m.v)
    for r, i in enumerate(rows):
        p = pts[i]
        _, (rx, rz) = fr[i]
        dist = (r if subset is None else i) * STEP
        if subset is None and r == len(rows) - 1 and closed:
            dist = n * STEP
        for k, (o, h) in enumerate(zip(offsets, heights)):
            col = colors[k] if colors else None
            m.vert((p[0] + rx * o, p[1] + h, p[2] + rz * o), (u[k], dist * v_scale), c=col)
    w = len(offsets)
    for r in range(len(rows) - 1):
        if subset is not None and rows[r + 1] != (rows[r] + 1) % n:
            continue
        for k in range(w - 1):
            a = base + r * w + k
            b = a + 1
            c = a + w + 1
            d = a + w
            # Offsets grow to the right; with the track running along +v, this winding faces up.
            m.i += [a, d, c, a, c, b]
    return m


def runs(mask):
    """Indices where mask is true, grown by 3 samples, as a sorted list."""
    n = len(mask)
    on = set()
    for i, f in enumerate(mask):
        if f:
            for d in range(-3, 4):
                on.add((i + d) % n)
    return sorted(on)


def png(path, w, h, pixel):
    """Debug: write an RGB PNG; pixel(x, y) -> (r, g, b)."""
    import struct
    import zlib
    raw = b"".join(b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(w)) for y in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    import sys
    pts = centre_line()
    print(stats(pts), "samples", len(pts))
    print("lake", place_lake(pts))
    v = speed_profile(pts)
    print("min target speed", min(v) * 3.6, "km/h; lap estimate", sum(STEP / s for s in v), "s")
    if len(sys.argv) > 1:
        idx = TrackIndex(pts)
        W, H, S = 300, 160, 2.6

        def pix(px, py):
            x, z = -380 + px * S, -360 + py * S
            d, _ = idx.nearest(x, z, reach=1)
            if d < HALF:
                return (40, 40, 40)
            if d < SHOULDER:
                return (200, 60, 60)
            if math.hypot(x - LAKE[0], z - LAKE[1]) < LAKE[2]:
                return (40, 90, 160)
            g = int(80 + base_height(x, z) * 3)
            return (40, max(0, min(255, g)), 40)
        png(sys.argv[1], W, H, pix)
