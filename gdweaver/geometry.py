"""numpy in, Godot resources out: meshes, terrain, MultiMesh instances, images and curves.

    import numpy as np
    import gdweaver as gd
    from gdweaver import geometry as geo

    heights = np.random.default_rng(1).random((65, 65)) * 4      # any (rows, cols) array
    scene.root.add(geo.terrain(heights, cell_size=2.0, material=grass))

    pines = geo.transforms(positions, yaw=rng.uniform(0, 6.28, n), scale=rng.uniform(0.8, 1.3, n))
    scene.root.add(gd.MultiMeshInstance3D(multimesh=geo.multimesh(pine_mesh, pines)))

Everything here builds ordinary Godot resources (ArrayMesh, HeightMapShape3D, MultiMesh,
Image, ImageTexture, Curve3D) that are saved with the scene like any other, so the game does
not need numpy or this package. Conventions follow Godot: +Y is up, a grid's rows run along +Z
and its columns along +X, and front faces wind clockwise.

Needs numpy (`pip install numpy`); the rest of gdweaver does not.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Sequence

from . import variant

try:
    import numpy as np
except ImportError as e:  # pragma: no cover - exercised only without numpy
    raise ImportError("gdweaver.geometry needs numpy: pip install numpy") from e

if TYPE_CHECKING:
    from numpy.typing import ArrayLike, NDArray
else:
    ArrayLike = Any
    NDArray = Any

__all__ = [
    "array_mesh", "smooth_normals", "flat_normals", "grid", "heightmap_mesh", "heightmap_shape",
    "terrain", "transforms", "multimesh", "multimesh_buffer", "image", "texture", "curve3d",
    "fetch_numpy", "mesh_arrays",
]


def _gd() -> Any:
    import gdweaver
    return gdweaver


def _f32(a: ArrayLike, width: int | None, what: str) -> NDArray:
    arr = np.asarray(a, dtype=np.float64)
    if width is not None:
        if arr.ndim == 1 and arr.size % width == 0 and width > 1 and arr.size:
            arr = arr.reshape(-1, width)
        if arr.ndim != 2 or arr.shape[1] != width:
            raise ValueError(f"{what} must have shape (n, {width}), got {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{what} contains NaN or infinity")
    return arr


# --- meshes ------------------------------------------------------------------------------

def smooth_normals(vertices: ArrayLike, indices: ArrayLike) -> NDArray:
    """Per-vertex normals averaged from the faces around each vertex (area-weighted)."""
    v = _f32(vertices, 3, "vertices")
    i = np.asarray(indices, dtype=np.int64).reshape(-1, 3)
    a, b, c = v[i[:, 0]], v[i[:, 1]], v[i[:, 2]]
    face = np.cross(c - a, b - a)            # Godot's front faces wind clockwise
    n = np.zeros_like(v)
    for k in range(3):
        np.add.at(n, i[:, k], face)
    length = np.linalg.norm(n, axis=1, keepdims=True)
    length[length == 0] = 1.0
    return n / length


def flat_normals(vertices: ArrayLike, indices: ArrayLike) -> tuple[NDArray, NDArray, NDArray]:
    """Unshares every vertex so each face gets its own normal (a faceted, low-poly look).
    Returns (vertices, normals, indices) for array_mesh()."""
    v = _f32(vertices, 3, "vertices")
    i = np.asarray(indices, dtype=np.int64).reshape(-1)
    fv = v[i]
    tri = fv.reshape(-1, 3, 3)
    face = np.cross(tri[:, 2] - tri[:, 0], tri[:, 1] - tri[:, 0])
    length = np.linalg.norm(face, axis=1, keepdims=True)
    length[length == 0] = 1.0
    fn = np.repeat(face / length, 3, axis=0)
    return fv, fn, np.arange(len(fv), dtype=np.int64)


def array_mesh(vertices: ArrayLike, indices: ArrayLike | None = None, *,
               normals: ArrayLike | str | None = "smooth", uvs: ArrayLike | None = None,
               colors: ArrayLike | None = None, uv2: ArrayLike | None = None,
               material: Any = None, mesh: Any = None, primitive: int | None = None) -> Any:
    """An ArrayMesh surface from arrays. Adds a surface to `mesh` when given (several
    materials on one mesh), otherwise makes a new ArrayMesh. Returns the mesh.

    vertices: (n, 3). indices: flat or (m, 3), clockwise seen from the front; None draws the
    vertices in order. normals: an (n, 3) array, "smooth" (computed), "flat" (faceted; the
    vertices are unshared first) or None (none stored). uvs / uv2: (n, 2). colors: (n, 3) or (n, 4),
    0..1. material: set on the new surface."""
    gd = _gd()
    if primitive is None:
        primitive = gd.Mesh.PRIMITIVE_TRIANGLES
    v = _f32(vertices, 3, "vertices")
    idx = None if indices is None else np.asarray(indices, dtype=np.int64).reshape(-1)
    if idx is not None and idx.size and (idx.min() < 0 or idx.max() >= len(v)):
        raise ValueError(f"indices refer to vertex {int(idx.max())}, but there are {len(v)} vertices")
    tri = primitive == gd.Mesh.PRIMITIVE_TRIANGLES
    if isinstance(normals, str):
        if normals not in ("smooth", "flat"):
            raise ValueError("normals must be an array, 'smooth', 'flat' or None")
        if not tri:
            raise ValueError(f"normals={normals!r} needs PRIMITIVE_TRIANGLES; pass an array instead")
        order = idx if idx is not None else np.arange(len(v))
        if order.size % 3:
            raise ValueError("triangle indices must come in threes")
        if normals == "flat":
            sel = order
            v, n, idx = flat_normals(v, order)
            uvs = None if uvs is None else np.asarray(uvs, dtype=np.float64).reshape(-1, 2)[sel]
            uv2 = None if uv2 is None else np.asarray(uv2, dtype=np.float64).reshape(-1, 2)[sel]
            if colors is not None:
                ca = np.asarray(colors, dtype=np.float64)
                colors = ca.reshape(-1, ca.shape[-1])[sel]
        else:
            n = smooth_normals(v, order)
    elif normals is not None:
        n = _f32(normals, 3, "normals")
    else:
        n = None
    # The arrays go to Godot as raw float32/int32 bytes straight from numpy (variant.Wire).
    wire = variant.packed_wire
    arrays: list[Any] = [None] * gd.Mesh.ARRAY_MAX
    arrays[gd.Mesh.ARRAY_VERTEX] = wire("PackedVector3Array", v)
    count = len(v)
    if n is not None:
        if len(n) != count:
            raise ValueError(f"{len(n)} normals for {count} vertices")
        arrays[gd.Mesh.ARRAY_NORMAL] = wire("PackedVector3Array", n)
    for slot, data, w, name in ((gd.Mesh.ARRAY_TEX_UV, uvs, 2, "uvs"), (gd.Mesh.ARRAY_TEX_UV2, uv2, 2, "uv2")):
        if data is not None:
            a = _f32(data, w, name)
            if len(a) != count:
                raise ValueError(f"{len(a)} {name} for {count} vertices")
            arrays[slot] = wire("PackedVector2Array", a)
    if colors is not None:
        c = np.asarray(colors, dtype=np.float64)
        if c.ndim == 2 and c.shape[1] == 3:
            c = np.concatenate([c, np.ones((len(c), 1))], axis=1)
        c = _f32(c, 4, "colors")
        if len(c) != count:
            raise ValueError(f"{len(c)} colors for {count} vertices")
        arrays[gd.Mesh.ARRAY_COLOR] = wire("PackedColorArray", c)
    if idx is not None:
        arrays[gd.Mesh.ARRAY_INDEX] = wire("PackedInt32Array", idx)
    if mesh is None:
        mesh = gd.ArrayMesh()
    surface = mesh.get_surface_count()
    mesh.add_surface_from_arrays(primitive, arrays)
    if material is not None:
        mesh.surface_set_material(surface, material)
    return mesh


def grid(rows: int, cols: int, cell_size: float = 1.0, *, center: bool = True) -> tuple[NDArray, NDArray, NDArray]:
    """A flat (rows x cols) vertex grid in the XZ plane: (vertices, uvs, indices).
    Row r is at z = r * cell_size, column c at x = c * cell_size (centred on the origin by
    default). UVs run 0..1 across the grid. Faces point up (+Y)."""
    if rows < 2 or cols < 2:
        raise ValueError("a grid needs at least 2 rows and 2 columns")
    zs, xs = np.mgrid[0:rows, 0:cols].astype(np.float64)
    x = xs * cell_size
    z = zs * cell_size
    if center:
        x -= (cols - 1) * cell_size / 2
        z -= (rows - 1) * cell_size / 2
    verts = np.stack([x.ravel(), np.zeros(rows * cols), z.ravel()], axis=1)
    uvs = np.stack([(xs / (cols - 1)).ravel(), (zs / (rows - 1)).ravel()], axis=1)
    r, c = np.mgrid[0:rows - 1, 0:cols - 1]
    i0 = (r * cols + c).ravel()
    i1, i2, i3 = i0 + 1, i0 + cols, i0 + cols + 1
    idx = np.stack([i0, i1, i2, i1, i3, i2], axis=1).ravel()
    return verts, uvs, idx


def _heights(heights: ArrayLike) -> NDArray:
    h = np.asarray(heights, dtype=np.float64)
    if h.ndim != 2 or h.shape[0] < 2 or h.shape[1] < 2:
        raise ValueError(f"heights must be a 2-D array of at least 2x2, got shape {h.shape}")
    if not np.all(np.isfinite(h)):
        raise ValueError("heights contain NaN or infinity")
    return h


def heightmap_mesh(heights: ArrayLike, cell_size: float = 1.0, *, material: Any = None,
                   uv_scale: float = 1.0, colors: ArrayLike | None = None,
                   normals: str = "smooth") -> Any:
    """A terrain ArrayMesh from a (rows, cols) height array, centred on the origin.
    uv_scale repeats the UVs (uv_scale=8 tiles a texture 8 times across). colors: optional
    (rows, cols, 3|4) per-vertex colours, for example from a slope or height ramp."""
    h = _heights(heights)
    rows, cols = h.shape
    v, uv, idx = grid(rows, cols, cell_size)
    v[:, 1] = h.ravel()
    col = None if colors is None else np.asarray(colors, dtype=np.float64).reshape(rows * cols, -1)
    return array_mesh(v, idx, normals=normals, uvs=uv * uv_scale, colors=col, material=material)


def heightmap_shape(heights: ArrayLike, cell_size: float = 1.0) -> tuple[Any, float]:
    """(HeightMapShape3D, scale) matching heightmap_mesh(heights, cell_size).

    Godot spaces HeightMapShape3D samples 1 unit apart, so the shape stores heights / cell_size
    and the CollisionShape3D needs a uniform scale of cell_size (uniform, which physics engines
    support): gd.CollisionShape3D(shape=shape, scale=(s, s, s))."""
    gd = _gd()
    h = _heights(heights)
    if cell_size <= 0:
        raise ValueError("cell_size must be positive")
    rows, cols = h.shape
    shape = gd.HeightMapShape3D(map_width=cols, map_depth=rows)
    shape.map_data = variant.packed_wire("PackedFloat32Array", (h / cell_size).ravel())
    return shape, float(cell_size)


def terrain(heights: ArrayLike, cell_size: float = 1.0, *, material: Any = None, name: str = "Terrain",
            uv_scale: float = 1.0, colors: ArrayLike | None = None, collision: bool = True,
            normals: str = "smooth") -> Any:
    """A StaticBody3D with the terrain mesh and (by default) a matching HeightMapShape3D
    collider, centred on the origin. Add it to a scene: scene.root.add(geo.terrain(h, 2.0))."""
    gd = _gd()
    body = gd.StaticBody3D(name=name)
    body.add(gd.MeshInstance3D(name="Mesh", mesh=heightmap_mesh(
        heights, cell_size, material=material, uv_scale=uv_scale, colors=colors, normals=normals)))
    if collision:
        shape, s = heightmap_shape(heights, cell_size)
        body.add(gd.CollisionShape3D(name="Collision", shape=shape, scale=(s, s, s)))
    return body


# --- instances -----------------------------------------------------------------------------

def _rot_y(yaw: NDArray) -> NDArray:
    c, s = np.cos(yaw), np.sin(yaw)
    z, o = np.zeros_like(yaw), np.ones_like(yaw)
    return np.stack([np.stack([c, z, s], -1), np.stack([z, o, z], -1), np.stack([-s, z, c], -1)], -2)


def transforms(positions: ArrayLike, *, yaw: ArrayLike | float | None = None,
               scale: ArrayLike | float | None = None, basis: ArrayLike | None = None) -> NDArray:
    """(n, 3, 4) transforms, the rows of [basis | origin], for multimesh().

    positions: (n, 3). yaw: radians about +Y, one value or one per instance. scale: one value,
    one per instance, or (n, 3). basis: (n, 3, 3) or (3, 3) rotation applied before the yaw."""
    p = _f32(positions, 3, "positions")
    n = len(p)
    b = np.broadcast_to(np.eye(3), (n, 3, 3)).copy()
    if basis is not None:
        b = np.broadcast_to(np.asarray(basis, dtype=np.float64), (n, 3, 3)).copy()
    if yaw is not None:
        b = _rot_y(np.broadcast_to(np.asarray(yaw, dtype=np.float64), (n,))) @ b
    if scale is not None:
        s = np.asarray(scale, dtype=np.float64)
        s = np.broadcast_to(s[:, None] if s.ndim == 1 else s, (n, 3))
        b = b * s[:, None, :]
    return np.concatenate([b, p[:, :, None]], axis=2)


def _xf_rows(xforms: Any) -> NDArray:
    if isinstance(xforms, np.ndarray) or (isinstance(xforms, Sequence) and xforms
                                          and not isinstance(xforms[0], variant.Transform3D)):
        a = np.asarray(xforms, dtype=np.float64)
        if a.ndim == 2 and a.shape[1] == 3:
            return transforms(a).reshape(-1, 12)
        if a.ndim == 3 and a.shape[1:] == (3, 4):
            return a.reshape(-1, 12)
        if a.ndim == 2 and a.shape[1] == 12:
            return a
        raise ValueError(f"transforms must be (n, 3) positions, (n, 3, 4) or (n, 12) rows, got {a.shape}")
    rows = []
    t: Any
    for t in xforms:
        if not isinstance(t, variant.Transform3D):
            raise ValueError(f"expected Transform3D values, got {type(t).__name__}")
        bx, by, bz, o = t.basis.x, t.basis.y, t.basis.z, t.origin
        rows.append([bx.x, by.x, bz.x, o.x, bx.y, by.y, bz.y, o.y, bx.z, by.z, bz.z, o.z])
    return np.asarray(rows, dtype=np.float64).reshape(-1, 12)


def multimesh_buffer(xforms: Any, colors: Any = None, custom_data: Any = None) -> NDArray:
    """The float32 MultiMesh.buffer layout for 3D transforms: per instance 12 transform floats
    (rows of [basis | origin]), then 4 colour floats if colors, then 4 custom floats."""
    parts = [_xf_rows(xforms)]
    n = len(parts[0])
    for data, name in ((colors, "colors"), (custom_data, "custom_data")):
        if data is None:
            continue
        a = np.asarray([tuple(c) if isinstance(c, variant.Color) else c for c in data] if not
                       isinstance(data, np.ndarray) else data, dtype=np.float64)
        if a.ndim == 2 and a.shape[1] == 3 and name == "colors":
            a = np.concatenate([a, np.ones((len(a), 1))], axis=1)
        if a.shape != (n, 4):
            raise ValueError(f"{name} must have shape ({n}, 4), got {a.shape}")
        parts.append(a)
    out = np.concatenate(parts, axis=1)
    if not np.all(np.isfinite(out)):
        raise ValueError("MultiMesh data contains NaN or infinity")
    return out.astype(np.float32).ravel()


def multimesh(mesh: Any, xforms: Any, *, colors: ArrayLike | None = None,
              custom_data: ArrayLike | None = None) -> Any:
    """A 3D MultiMesh with every instance set in one assignment.

    xforms: (n, 3) positions, (n, 3, 4) from transforms(), (n, 12) buffer rows, or a list of
    gd.Transform3D. colors: (n, 3|4) or gd.Color values (uses the material's vertex colour /
    INSTANCE_CUSTOM in shaders). custom_data: (n, 4)."""
    gd = _gd()
    buf = multimesh_buffer(xforms, colors, custom_data)
    stride = 12 + (4 if colors is not None else 0) + (4 if custom_data is not None else 0)
    mm = gd.MultiMesh(transform_format=gd.MultiMesh.TRANSFORM_3D, use_colors=colors is not None,
                      use_custom_data=custom_data is not None, mesh=mesh)
    mm.instance_count = len(buf) // stride
    mm.buffer = variant.packed_wire("PackedFloat32Array", buf)
    return mm


# --- images and curves ----------------------------------------------------------------------

def image(pixels: ArrayLike) -> Any:
    """A gd.Image from (h, w), (h, w, 3) or (h, w, 4) data. uint8 arrays become L8/RGB8/RGBA8;
    float arrays (0..1 for colour, any range for data such as heights) become RF/RGBF/RGBAF."""
    gd = _gd()
    a = np.asarray(pixels)
    if a.ndim == 2:
        a = a[:, :, None]
    if a.ndim != 3 or a.shape[2] not in (1, 3, 4):
        raise ValueError(f"pixels must be (h, w), (h, w, 3) or (h, w, 4), got {np.asarray(pixels).shape}")
    h, w, ch = a.shape
    if a.dtype == np.uint8:
        fmt = {1: gd.Image.FORMAT_L8, 3: gd.Image.FORMAT_RGB8, 4: gd.Image.FORMAT_RGBA8}[ch]
        data = np.ascontiguousarray(a).tobytes()
    elif np.issubdtype(a.dtype, np.floating) or np.issubdtype(a.dtype, np.integer):
        if not np.all(np.isfinite(a)):
            raise ValueError("pixels contain NaN or infinity")
        fmt = {1: gd.Image.FORMAT_RF, 3: gd.Image.FORMAT_RGBF, 4: gd.Image.FORMAT_RGBAF}[ch]
        data = np.ascontiguousarray(a, dtype="<f4").tobytes()
    else:
        raise ValueError(f"unsupported pixel dtype {a.dtype}")
    return gd.Image.create_from_data(w, h, False, fmt, variant.PackedByteArray(data))


def texture(pixels: ArrayLike) -> Any:
    """An ImageTexture from an array (see image()). Saved inside the scene or .tres that uses it."""
    gd = _gd()
    return gd.ImageTexture.create_from_image(image(pixels))


def curve3d(points: ArrayLike, *, smooth: float = 0.0, closed: bool = False) -> Any:
    """A Curve3D through (n, 3) points. smooth > 0 adds Catmull-Rom style handles, scaled by
    smooth (0.33 is a good start); closed repeats the first point at the end."""
    gd = _gd()
    p = _f32(points, 3, "points")
    if closed:
        p = np.concatenate([p, p[:1]])
    n = len(p)
    handles = np.zeros_like(p)
    if smooth and n > 2:
        nxt = np.roll(p, -1, axis=0)
        prv = np.roll(p, 1, axis=0)
        if not closed:
            nxt[-1] = p[-1]
            prv[0] = p[0]
        handles = (nxt - prv) * smooth / 2
        if closed:
            handles[-1] = handles[0]
    curve = gd.Curve3D()
    data = np.stack([-handles, handles, p], axis=1).reshape(-1, 3)
    # Curve3D's point data: in-handle, out-handle and position per point, plus tilts.
    curve.set("_data", {"points": variant.PackedVector3Array(data),
                        "tilts": variant.PackedFloat32Array(np.zeros(n))})
    if curve.point_count != n:
        raise RuntimeError(f"Curve3D took {curve.point_count} of {n} points")
    return curve


# --- reading large data back -----------------------------------------------------------------

def fetch_numpy(obj: Any, member: str, *args: Any) -> Any:
    """Read a property, or call a method, with numeric packed arrays in the result coming back
    as numpy arrays: (n,) for number arrays, (n, components) for vectors and colours. Much
    faster than the packed lists a normal read gives for large data (no object per element).

        heights = geo.fetch_numpy(shape, "map_data")                 # property
        arrays = geo.fetch_numpy(mesh, "surface_get_arrays", 0)      # method: a list of arrays

    Runs at once; not inside project.batch()."""
    from .objects import GodotObject
    if not isinstance(obj, GodotObject):
        raise TypeError(f"fetch_numpy needs a Godot object, got {type(obj).__name__}")
    s = object.__getattribute__(obj, "_s")
    if s._batch is not None:
        raise RuntimeError("fetch_numpy runs at once: call it outside project.batch()")
    b = s.batch()
    cls = type(obj)
    if not args and member in cls._prop_types:
        ref = b.get(obj, member)
    else:
        ref = b.call(obj, member, *args)
    b.as_numpy(ref)
    b.commit()
    return ref.value


_ARRAY_NAMES = ("vertex", "normal", "tangent", "color", "uv", "uv2", "custom0", "custom1",
                "custom2", "custom3", "bones", "weights", "index")


def mesh_arrays(mesh: Any, surface: int = 0) -> dict[str, NDArray]:
    """One surface of a Mesh as numpy arrays, by name: vertex (n, 3), normal (n, 3), tangent
    (n*4,), color (n, 4), uv / uv2 (n, 2), index (m,), ... Arrays the surface lacks are left
    out. The reverse of array_mesh()."""
    arrays = fetch_numpy(mesh, "surface_get_arrays", int(surface))
    return {name: a for name, a in zip(_ARRAY_NAMES, arrays) if a is not None and hasattr(a, "shape")}

