"""Real places as Godot scenes: terrain from an elevation model, buildings extruded from their
footprints, roads as ribbons draped on the terrain.

    import gdweaver as gd
    from gdweaver_geo import load_osm, read_hgt, build_scene

    with gd.open_project("town", create=True) as project:
        geo = build_scene(load_osm("town.osm"), read_hgt("N45E006.hgt"), cell_size=5.0)
        project.new_scene("res://town.tscn", geo.root).save()
        print(geo.report)

Everything becomes ordinary Godot resources saved in the scene (ArrayMesh, HeightMapShape3D,
ConcavePolygonShape3D); the game needs neither Python nor this package.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .dem import Elevation
from .osm import OsmData
from .project import LocalFrame


@dataclass
class GeoScene:
    root: Any                                  # the gd.Node3D to add or save
    frame: LocalFrame                          # lat/lon <-> scene metres
    heights: np.ndarray                        # the terrain grid: row 0 north (-z), column 0 west
    cell_size: float
    report: "GeoReport"

    def ground(self, x: Any, z: Any) -> np.ndarray:
        """Terrain height at scene (x, z), exactly on the terrain mesh's triangles."""
        return ground_height(self.heights, self.cell_size, x, z)


@dataclass
class GeoReport:
    buildings: int = 0
    roads: int = 0
    terrain: tuple[int, int] = (0, 0)
    extent_m: tuple[float, float] = (0.0, 0.0)
    skipped: dict[str, int] = field(default_factory=dict)

    def __str__(self) -> str:
        s = (f"terrain {self.terrain[0]}x{self.terrain[1]} samples over {self.extent_m[0]:.0f} x "
             f"{self.extent_m[1]:.0f} m; {self.buildings} buildings; {self.roads} roads")
        if self.skipped:
            s += "; skipped: " + ", ".join(f"{n} {why}" for why, n in sorted(self.skipped.items()))
        return s


# --- terrain ---------------------------------------------------------------------------------

def ground_height(h: np.ndarray, cell: float, x: Any, z: Any) -> np.ndarray:
    """Height on the triangulated grid of gdweaver.geometry.heightmap_mesh(h, cell): row r at
    z = (r - (rows-1)/2) * cell, column c at x = (c - (cols-1)/2) * cell, each quad split along
    the (r, c+1)-(r+1, c) diagonal as the mesh is."""
    rows, cols = h.shape
    fx = np.asarray(x, dtype=np.float64) / cell + (cols - 1) / 2
    fz = np.asarray(z, dtype=np.float64) / cell + (rows - 1) / 2
    fx = np.clip(fx, 0, cols - 1)
    fz = np.clip(fz, 0, rows - 1)
    c0 = np.minimum(np.floor(fx).astype(int), cols - 2)
    r0 = np.minimum(np.floor(fz).astype(int), rows - 2)
    u, v = fx - c0, fz - r0
    h00, h01 = h[r0, c0], h[r0, c0 + 1]
    h10, h11 = h[r0 + 1, c0], h[r0 + 1, c0 + 1]
    lower = u + v <= 1
    a = h00 + u * (h01 - h00) + v * (h10 - h00)
    b = h11 + (1 - u) * (h10 - h11) + (1 - v) * (h01 - h11)
    return np.where(lower, a, b)


MAX_TERRAIN_SAMPLES = 4097 * 4097


def terrain_grid(frame: LocalFrame, bbox: tuple[float, float, float, float], dem: Elevation | None,
                 cell: float) -> np.ndarray:
    """Heights on a regular metre grid centred on the frame origin, covering bbox."""
    if not (cell > 0 and math.isfinite(cell)):
        raise ValueError(f"cell_size must be a positive number of metres, got {cell}")
    min_lat, min_lon, max_lat, max_lon = bbox
    xs, zs = frame.to_local(np.array([min_lat, max_lat, min_lat, max_lat]),
                            np.array([min_lon, min_lon, max_lon, max_lon]))
    hx, hz = float(np.max(np.abs(xs))), float(np.max(np.abs(zs)))
    cols = max(2, int(math.ceil(2 * hx / cell)) + 1)
    rows = max(2, int(math.ceil(2 * hz / cell)) + 1)
    if rows * cols > MAX_TERRAIN_SAMPLES:
        raise ValueError(f"the area is {2 * hx / 1000:.1f} x {2 * hz / 1000:.1f} km: a {cols} x {rows} terrain "
                         f"grid at cell_size={cell:g} m is over {MAX_TERRAIN_SAMPLES} samples. Use a larger "
                         "cell_size or a smaller area (the local frame is meant for a few km)")
    if dem is None:
        return np.zeros((rows, cols))
    gx = (np.arange(cols) - (cols - 1) / 2) * cell
    gz = (np.arange(rows) - (rows - 1) / 2) * cell
    X, Z = np.meshgrid(gx, gz)
    lat, lon = frame.to_geo(X, Z)
    return dem.sample(np.clip(lat, dem.min_lat, dem.max_lat), np.clip(lon, dem.min_lon, dem.max_lon))


# --- polygons ----------------------------------------------------------------------------------

def _clean_ring(p: np.ndarray, eps: float = 1e-3) -> np.ndarray:
    keep = [p[0]]
    for q in p[1:]:
        if np.hypot(*(q - keep[-1])) > eps:
            keep.append(q)
    if len(keep) > 1 and np.hypot(*(keep[0] - keep[-1])) <= eps:
        keep.pop()
    out = np.array(keep)
    # drop collinear points
    changed = True
    while changed and len(out) > 3:
        changed = False
        n = len(out)
        for i in range(n):
            a, b, c = out[i - 1], out[i], out[(i + 1) % n]
            if abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) < 1e-6:
                out = np.delete(out, i, axis=0)
                changed = True
                break
    return out


def signed_area(p: np.ndarray) -> float:
    x, y = p[:, 0], p[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))


def is_simple(p: np.ndarray) -> bool:
    """True when no two non-adjacent edges of the closed ring (n, 2) touch or cross."""
    n = len(p)
    a = p
    b = np.roll(p, -1, axis=0)

    def orient(o: np.ndarray, q: np.ndarray, r: np.ndarray) -> np.ndarray:
        return np.sign((q[..., 0] - o[..., 0]) * (r[..., 1] - o[..., 1]) - (q[..., 1] - o[..., 1]) * (r[..., 0] - o[..., 0]))

    for i in range(n):
        js = [j for j in range(i + 2, n) if not (i == 0 and j == n - 1)]
        if not js:
            continue
        c, d = a[js], b[js]
        o1, o2 = orient(a[i], b[i], c), orient(a[i], b[i], d)
        o3, o4 = orient(c, d, a[i]), orient(c, d, b[i])
        if np.any((o1 * o2 <= 0) & (o3 * o4 <= 0) & ~((o1 == 0) & (o2 == 0))):
            return False
        if np.any((o1 == 0) & (o2 == 0)):        # collinear edges: overlap check on projections
            for j in np.array(js)[(o1 == 0) & (o2 == 0)]:
                lo1, hi1 = np.minimum(a[i], b[i]), np.maximum(a[i], b[i])
                lo2, hi2 = np.minimum(a[j], b[j]), np.maximum(a[j], b[j])
                if np.all(lo1 <= hi2) and np.all(lo2 <= hi1):
                    return False
    return True


def triangulate(p: np.ndarray) -> list[tuple[int, int, int]]:
    """Ear clipping of a simple polygon (n, 2). Returns index triples; raises ValueError when
    the polygon is degenerate or self-intersecting."""
    n = len(p)
    if n < 3:
        raise ValueError("fewer than 3 distinct points")
    if not is_simple(p):
        raise ValueError("the polygon crosses itself")
    ccw = signed_area(p) > 0
    idx = list(range(n)) if ccw else list(range(n))[::-1]
    tris: list[tuple[int, int, int]] = []

    def cross(o: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
        return float((a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]))

    guard = 0
    while len(idx) > 3:
        guard += 1
        if guard > 4 * n * n:
            raise ValueError("not a simple polygon")
        m = len(idx)
        for k in range(m):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % m]
            a, b, c = p[i0], p[i1], p[i2]
            if cross(a, b, c) <= 1e-12:
                continue                           # reflex or flat corner
            inside = False
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                q = p[j]
                if cross(a, b, q) >= 0 and cross(b, c, q) >= 0 and cross(c, a, q) >= 0:
                    inside = True
                    break
            if not inside:
                tris.append((i0, i1, i2))
                idx.pop(k)
                break
        else:
            raise ValueError("not a simple polygon")
    tris.append((idx[0], idx[1], idx[2]))
    return tris


def _face_up(v: np.ndarray, tris: np.ndarray, want: np.ndarray) -> np.ndarray:
    """Flip triangles whose Godot front-face normal (cross(c - a, b - a)) points away from
    `want` (one vector, or one per triangle)."""
    a, b, c = v[tris[:, 0]], v[tris[:, 1]], v[tris[:, 2]]
    n = np.cross(c - a, b - a)
    flip = np.einsum("ij,ij->i", n, np.broadcast_to(want, n.shape)) < 0
    tris = tris.copy()
    tris[flip] = tris[flip][:, [0, 2, 1]]
    return tris


# --- buildings ---------------------------------------------------------------------------------

def building_mesh_data(footprints: list[np.ndarray], heights: list[float], ground: Any,
                       bury: float = 1.0) -> tuple[np.ndarray, np.ndarray, int, dict[str, int]]:
    """Walls and flat roofs for footprints (each (n, 2) as scene x, z). The base sits at the
    lowest ground under the footprint (walls go `bury` metres below it so slopes show no gap);
    the roof is at that base plus the height. Returns (vertices, triangles, built, skipped)."""
    verts: list[np.ndarray] = []
    tris: list[np.ndarray] = []
    skipped: dict[str, int] = {}
    built = 0
    off = 0
    for fp, height in zip(footprints, heights):
        ring = _clean_ring(np.asarray(fp, dtype=np.float64))
        if len(ring) < 3 or abs(signed_area(ring)) < 1.0:
            skipped["building footprint under 1 m²"] = skipped.get("building footprint under 1 m²", 0) + 1
            continue
        try:
            roof_t = np.array(triangulate(ring))
        except ValueError:
            skipped["building footprint that is not a simple polygon"] = skipped.get(
                "building footprint that is not a simple polygon", 0) + 1
            continue
        g = ground(ring[:, 0], ring[:, 1])
        base, top = float(g.min()), float(g.min()) + height
        n = len(ring)
        roof = np.c_[ring[:, 0], np.full(n, top), ring[:, 1]]
        lo = np.c_[ring[:, 0], np.full(n, base - bury), ring[:, 1]]
        # walls: one quad per edge, own vertices so each wall is flat-shaded
        j = (np.arange(n) + 1) % n
        wall_v = np.stack([lo, lo[j], roof[j], roof], axis=1).reshape(-1, 3)
        q = np.arange(n)[:, None] * 4
        wall_t = np.concatenate([q + [0, 1, 2], q + [0, 2, 3]])
        edge = ring[j] - ring
        # Right of travel, (dz, -dx), is outward for a counter-clockwise ring in (x, z).
        out = np.c_[edge[:, 1], np.zeros(n), -edge[:, 0]]
        if signed_area(ring) < 0:
            out = -out
        wall_t = _face_up(wall_v, wall_t, np.concatenate([out, out]))     # tris q+[0,1,2] then q+[0,2,3]
        roof_t = _face_up(roof, roof_t, np.array([0.0, 1.0, 0.0]))
        verts += [roof, wall_v]
        tris += [roof_t + off, wall_t + off + n]
        off += n + len(wall_v)
        built += 1
    if not verts:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=int), 0, skipped
    return np.concatenate(verts), np.concatenate(tris), built, skipped


# --- roads ---------------------------------------------------------------------------------------

def _densify(p: np.ndarray, step: float) -> np.ndarray:
    out = [p[0]]
    for a, b in zip(p[:-1], p[1:]):
        d = float(np.hypot(*(b - a)))
        k = max(1, int(math.ceil(d / step)))
        for t in range(1, k + 1):
            out.append(a + (b - a) * t / k)
    return np.array(out)


def road_mesh_data(lines: list[np.ndarray], widths: list[float], ground: Any, step: float,
                   lift: float = 0.15) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Ribbons along centre lines (each (n, 2) as scene x, z): mitred joints (clamped at sharp
    turns), sampled every `step` metres and lifted `lift` metres above the terrain.
    Returns (vertices, triangles, uvs): u across the road 0..1, v along it in metres."""
    verts, tris, uvs = [], [], []
    off = 0
    for line, w in zip(lines, widths):
        p = _densify(np.asarray(line, dtype=np.float64), step)
        keep = np.r_[True, np.hypot(*(np.diff(p, axis=0).T)) > 1e-6]
        p = p[keep]
        if len(p) < 2:
            continue
        d = np.diff(p, axis=0)
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        seg_n = np.c_[-d[:, 1], d[:, 0]]
        n = np.empty_like(p)
        n[0], n[-1] = seg_n[0], seg_n[-1]
        if len(p) > 2:
            m = seg_n[:-1] + seg_n[1:]
            ml = np.linalg.norm(m, axis=1, keepdims=True)
            ml[ml < 1e-9] = 1.0
            m /= ml
            scale = 1.0 / np.clip(np.einsum("ij,ij->i", m, seg_n[1:]), 0.5, None)   # miter, clamped
            n[1:-1] = m * scale[:, None]
        left, right = p + n * (w / 2), p - n * (w / 2)
        hl, hr = ground(left[:, 0], left[:, 1]) + lift, ground(right[:, 0], right[:, 1]) + lift
        k = len(p)
        v = np.empty((2 * k, 3))
        v[0::2] = np.c_[left[:, 0], hl, left[:, 1]]
        v[1::2] = np.c_[right[:, 0], hr, right[:, 1]]
        along = np.r_[0, np.cumsum(np.hypot(*(np.diff(p, axis=0).T)))]
        uv = np.empty((2 * k, 2))
        uv[0::2] = np.c_[np.zeros(k), along]
        uv[1::2] = np.c_[np.ones(k), along]
        i = np.arange(k - 1)[:, None] * 2
        t = np.concatenate([i + [0, 1, 2], i + [1, 3, 2]])
        t = _face_up(v, t, np.array([0.0, 1.0, 0.0]))
        verts.append(v)
        uvs.append(uv)
        tris.append(t + off)
        off += len(v)
    if not verts:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=int), np.zeros((0, 2))
    return np.concatenate(verts), np.concatenate(tris), np.concatenate(uvs)


# --- the scene -------------------------------------------------------------------------------

def build_scene(osm: OsmData, dem: Elevation | None = None, *, cell_size: float = 5.0,
                default_height: float = 6.0, road_step: float | None = None,
                collision: bool = True, materials: dict[str, Any] | None = None,
                name: str = "Geo") -> GeoScene:
    """A Node3D with Terrain, Buildings and Roads children for the area of `osm`.

    Needs an open gdweaver session (gd.open_project). cell_size: terrain sample spacing in
    metres. default_height: for buildings without height or building:levels tags.
    materials: optional {"terrain", "buildings", "roads"} materials. Without `dem` the ground
    is flat at 0."""
    import gdweaver as gd
    from gdweaver import geometry as geo

    bbox = osm.bbox()
    frame = LocalFrame((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2)
    h = terrain_grid(frame, bbox, dem, cell_size)
    report = GeoReport(terrain=(h.shape[0], h.shape[1]),
                       extent_m=((h.shape[1] - 1) * cell_size, (h.shape[0] - 1) * cell_size),
                       skipped=dict(osm.skipped))
    mats = dict(materials or {})
    mats.setdefault("terrain", gd.StandardMaterial3D(albedo_color=gd.Color(0.36, 0.45, 0.27), roughness=1.0))
    mats.setdefault("buildings", gd.StandardMaterial3D(albedo_color=gd.Color(0.78, 0.74, 0.68)))
    mats.setdefault("roads", gd.StandardMaterial3D(albedo_color=gd.Color(0.22, 0.22, 0.24), roughness=0.9))

    def ground(x: Any, z: Any) -> np.ndarray:
        return ground_height(h, cell_size, x, z)

    root = gd.Node3D(name=name)
    root.set_meta("geo_origin", gd.Vector2(frame.lat0, frame.lon0))     # lat, lon of the scene origin
    root.add(geo.terrain(h, cell_size, material=mats["terrain"], collision=collision))

    fps, hs = [], []
    for b in osm.buildings:
        lat, lon = np.array(b.ring).T
        x, z = frame.to_local(lat, lon)
        fps.append(np.c_[x, z])
        hs.append(b.height or default_height)
    bv, bt, built, bskip = building_mesh_data(fps, hs, ground)
    for k, v in bskip.items():
        report.skipped[k] = report.skipped.get(k, 0) + v
    report.buildings = built
    if built:
        mesh = geo.array_mesh(bv, bt, normals="flat", material=mats["buildings"])
        body = gd.StaticBody3D(name="Buildings")
        body.add(gd.MeshInstance3D(name="Mesh", mesh=mesh))
        if collision:
            body.add(gd.CollisionShape3D(name="Collision", shape=mesh.create_trimesh_shape()))
        root.add(body)

    lines, ws = [], []
    for r in osm.roads:
        lat, lon = np.array(r.points).T
        x, z = frame.to_local(lat, lon)
        lines.append(np.c_[x, z])
        ws.append(r.width)
    rv, rt, ruv = road_mesh_data(lines, ws, ground, road_step or cell_size / 4)
    report.roads = len(lines)
    if len(rv):
        root.add(gd.MeshInstance3D(name="Roads", mesh=geo.array_mesh(
            rv, rt, normals="smooth", uvs=ruv, material=mats["roads"])))
    return GeoScene(root, frame, h, cell_size, report)
