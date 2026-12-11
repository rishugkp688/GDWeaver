"""Low-poly geometry for ARCANE ASCENT, in numpy: floating islands, rocks, clouds, crystals
and scatter sampling. Every function returns plain arrays; build.py turns them into Godot
resources with godot_sdk.geometry.

Triangles are returned unshared, as (n, 3) vertex arrays read three at a time, each with
its own colour, so a face is one flat colour (the faceted look). Winding follows Godot:
clockwise seen from the front.
"""
from __future__ import annotations

import numpy as np

TAU = 2 * np.pi

GRASS = np.array([0.42, 0.66, 0.30])
GRASS_LIGHT = np.array([0.55, 0.75, 0.33])
DIRT = np.array([0.50, 0.36, 0.24])
ROCK_TOP = np.array([0.58, 0.52, 0.50])
ROCK_DEEP = np.array([0.30, 0.27, 0.34])
SAND = np.array([0.86, 0.79, 0.58])
STONE = np.array([0.62, 0.62, 0.66])


def orient(tris: np.ndarray, outward: np.ndarray) -> np.ndarray:
    """Flip triangles (m, 3, 3) so their front faces look along `outward` (m, 3)."""
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    flip = np.einsum("ij,ij->i", n, outward) > 0          # Godot: front = clockwise
    out = tris.copy()
    out[flip, 1], out[flip, 2] = tris[flip, 2], tris[flip, 1]
    return out


def _ring_tris(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Quads between two closed rings of equal length, as triangles (2k, 3, 3)."""
    a2, b2 = np.roll(a, -1, 0), np.roll(b, -1, 0)
    t1 = np.stack([a, a2, b], 1)
    t2 = np.stack([a2, b2, b], 1)
    return np.concatenate([t1, t2])


def _fan(center: np.ndarray, ring: np.ndarray) -> np.ndarray:
    c = np.broadcast_to(center, ring.shape)
    return np.stack([c, ring, np.roll(ring, -1, 0)], 1)


class Outline:
    """An island's irregular top edge: radius as a function of angle, on an ellipse."""

    def __init__(self, rx: float, rz: float, sides: int, rng: np.random.Generator, wobble: float = 0.1):
        self.rx, self.rz, self.sides = rx, rz, sides
        self.angles = np.linspace(0, TAU, sides, endpoint=False) + rng.uniform(-0.12, 0.12, sides)
        self.scale = 1.0 + rng.uniform(-wobble, wobble * 0.6, sides)

    def points(self, frac: float = 1.0, y: float = 0.0) -> np.ndarray:
        a = self.angles
        return np.stack([np.cos(a) * self.rx * self.scale * frac, np.full_like(a, y),
                         np.sin(a) * self.rz * self.scale * frac], 1)

    def radius_frac(self, x: np.ndarray, z: np.ndarray) -> np.ndarray:
        """How far out (x, z) is, as a fraction of the outline at that angle (1 = on it)."""
        ang = np.arctan2(z / self.rz, x / self.rx) % TAU
        a = np.concatenate([self.angles, self.angles[:1] + TAU])
        s = np.concatenate([self.scale, self.scale[:1]])
        ang = np.where(ang < a[0], ang + TAU, ang)
        edge = np.interp(ang, a, s)
        return np.hypot(x / self.rx, z / self.rz) / edge


def island(rx: float, rz: float, depth: float, rng: np.random.Generator, *, sides: int = 12,
           top=GRASS, lip=DIRT, wobble: float = 0.1, bumps: float = 0.06) -> tuple[np.ndarray, np.ndarray, Outline]:
    """A floating island with its walkable top at y=0: a grassy cap with a dirt lip, and a
    rocky underside that narrows to a jagged point `depth` metres below.
    Returns (vertices, colors, outline)."""
    ol = Outline(rx, rz, sides, rng, wobble)
    rings = []
    # Top: centre, two inner rings with small bumps, the outer edge at y=0.
    for frac in (0.4, 0.75):
        p = ol.points(frac)
        p[:, 1] = rng.uniform(-bumps, bumps, sides)
        rings.append(p)
    rings.append(ol.points(1.0))
    lip_ring = ol.points(1.03, -0.45)
    under = []
    for frac, y in ((0.97, -1.3), (0.78, -depth * 0.38), (0.48, -depth * 0.7)):
        p = ol.points(frac, y)
        p[:, [0, 2]] += rng.uniform(-0.35, 0.35, (sides, 2)) * min(rx, rz) * 0.08
        p[:, 1] += rng.uniform(-0.25, 0.25, sides) * depth * 0.1
        under.append(p)
    tip = np.array([rng.uniform(-0.6, 0.6), -depth, rng.uniform(-0.6, 0.6)])

    parts, colors = [], []

    def add(tris, outward, col, jitter=0.06):
        tris = orient(tris, outward)
        parts.append(tris)
        shade = 1.0 + rng.uniform(-jitter, jitter, (len(tris), 1))
        colors.append(np.repeat(np.clip(col * shade, 0, 1), 3, axis=0))

    up = lambda t: np.tile([0.0, 1.0, 0.0], (len(t), 1))  # noqa: E731
    centre = np.array([0.0, rng.uniform(-bumps, bumps), 0.0])
    t = _fan(centre, rings[0])
    add(t, up(t), np.tile(GRASS_LIGHT, (len(t), 1)) * 0.5 + np.tile(top, (len(t), 1)) * 0.5)
    for a, b in zip(rings, rings[1:]):
        t = _ring_tris(a, b)
        add(t, up(t), np.tile(top, (len(t), 1)), 0.08)

    def side(a, b, col):
        t = _ring_tris(a, b)
        c = t.mean(1)
        out = np.stack([c[:, 0], np.zeros(len(c)), c[:, 2]], 1)
        add(t, out, np.tile(col, (len(t), 1)) if np.ndim(col) == 1 else col, 0.08)

    side(rings[-1], lip_ring, top * 0.85)
    side(lip_ring, under[0], lip)
    depths = [ROCK_TOP, ROCK_TOP * 0.6 + ROCK_DEEP * 0.4, ROCK_DEEP]
    for i, (a, b) in enumerate(zip(under, under[1:])):
        side(a, b, depths[i])
    t = _fan(tip, under[-1])
    c = t.mean(1)
    add(t, np.stack([c[:, 0], -np.ones(len(c)) * 0.5, c[:, 2]], 1), np.tile(ROCK_DEEP * 0.85, (len(t), 1)))

    v = np.concatenate(parts).reshape(-1, 3)
    col = np.concatenate(colors)
    return v, col, ol


def disc(rx: float, rz: float, sides: int, rings: int = 3) -> np.ndarray:
    """A flat ellipse facing up, split into rings (so water can ripple per vertex)."""
    out = []
    prev = None
    a = np.linspace(0, TAU, sides, endpoint=False)
    for k in range(1, rings + 1):
        f = k / rings
        ring = np.stack([np.cos(a) * rx * f, np.zeros(sides), np.sin(a) * rz * f], 1)
        t = _fan(np.zeros(3), ring) if prev is None else _ring_tris(prev, ring)
        out.append(orient(t, np.tile([0.0, 1.0, 0.0], (len(t), 1))))
        prev = ring
    return np.concatenate(out).reshape(-1, 3)


def blob(rng: np.random.Generator, subdiv: int = 1, rough: float = 0.25, squash=(1.0, 1.0, 1.0)) -> np.ndarray:
    """A lumpy low-poly ball (a jittered, subdivided octahedron): rocks, clouds, bushes.
    Unit radius before `squash`. Returns unshared triangle vertices (n, 3)."""
    verts = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], float)
    faces = np.array([[0, 2, 4], [4, 2, 1], [1, 2, 5], [5, 2, 0], [0, 4, 3], [4, 1, 3], [1, 5, 3], [5, 0, 3]])
    for _ in range(subdiv):
        vl = list(verts)
        cache: dict = {}

        def mid(i, j):
            k = (min(i, j), max(i, j))
            if k not in cache:
                m = (vl[i] + vl[j]) / 2
                vl.append(m / np.linalg.norm(m))
                cache[k] = len(vl) - 1
            return cache[k]

        nf = []
        for a, b, c in faces:
            ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
            nf += [[a, ab, ca], [ab, b, bc], [ca, bc, c], [ab, bc, ca]]
        verts, faces = np.array(vl), np.array(nf)
    verts = verts * (1 + rng.uniform(-rough, rough, (len(verts), 1)))
    verts = verts * np.asarray(squash)
    t = verts[faces]
    return orient(t, t.mean(1)).reshape(-1, 3)


def crystal(rng: np.random.Generator, sides: int = 6, height: float = 1.0, radius: float = 0.3) -> np.ndarray:
    """A double-pointed gem prism, centred on the origin."""
    a = np.linspace(0, TAU, sides, endpoint=False)
    mid_top = np.stack([np.cos(a) * radius, np.full(sides, height * 0.18), np.sin(a) * radius], 1)
    mid_bot = mid_top * [1, -1, 1]
    top = np.array([0, height * 0.5, 0.0])
    bot = np.array([0, -height * 0.5, 0.0])
    t = np.concatenate([_fan(top, mid_top), _ring_tris(mid_top, mid_bot), _fan(bot, mid_bot)])
    del rng
    return orient(t, t.mean(1)).reshape(-1, 3)


def scatter(outline: Outline, n: int, rng: np.random.Generator, *, inner: float = 0.0, outer: float = 0.85,
            avoid: list[tuple[float, float, float]] = (), segments: list[tuple] = (),
            seg_clear: float = 2.0) -> np.ndarray:
    """Up to n points (x, z) inside an island's outline, between the `inner` and `outer`
    fractions of its radius, away from circles `avoid` (x, z, r) and from line segments
    ((x0, z0), (x1, z1)) by seg_clear (the walking routes)."""
    k = n * 12
    x = rng.uniform(-outline.rx, outline.rx, k)
    z = rng.uniform(-outline.rz, outline.rz, k)
    f = outline.radius_frac(x, z)
    keep = (f > inner) & (f < outer)
    for ax, az, ar in avoid:
        keep &= np.hypot(x - ax, z - az) > ar
    for (x0, z0), (x1, z1) in segments:
        dx, dz = x1 - x0, z1 - z0
        t = np.clip(((x - x0) * dx + (z - z0) * dz) / max(dx * dx + dz * dz, 1e-9), 0, 1)
        keep &= np.hypot(x - (x0 + t * dx), z - (z0 + t * dz)) > seg_clear
    pts = np.stack([x[keep], z[keep]], 1)
    # Thin out points that are too close to each other.
    chosen: list[np.ndarray] = []
    for p in pts:
        if all(np.hypot(*(p - q)) > 1.1 for q in chosen):
            chosen.append(p)
        if len(chosen) >= n:
            break
    return np.array(chosen).reshape(-1, 2)
