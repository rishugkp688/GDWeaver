# Python data into Godot

The point of building Godot projects from Python is Python's libraries. numpy, scipy,
networkx, shapely, rasterio, trimesh, Pillow and the rest can compute the content, and
GDWeaver turns the results into ordinary Godot resources. Those resources are saved in your
scenes, so the shipped game needs none of these libraries.

`godot_sdk.geometry` needs numpy (`pip install numpy`). The rest of the SDK does not.

```python
import numpy as np
import godot_sdk as gd
from godot_sdk import geometry as geo
```

`examples/island/build.py` uses everything on this page: fractal noise and erosion, terrain,
colours from slope, forests by rejection sampling, and an EXR heightmap.

## Packed arrays and numpy

Every packed array type accepts a numpy array and converts back with `.to_numpy()`:

```python
pts = np.random.default_rng(0).random((10_000, 3))
arr = gd.PackedVector3Array(pts)          # (n, 3); a flat array of 3n numbers works too
shape = gd.ConcavePolygonShape3D()
shape.set_faces(arr)
back = shape.get_faces().to_numpy()       # (n, 3) float32
gd.PackedFloat32Array(heights.ravel())
gd.PackedColorArray(np.ones((n, 4)))
```

Numeric packed arrays cross the wire as raw little-endian bytes. Godot stores
`PackedFloat32Array`, vector arrays and colour arrays as 32-bit floats, so values are rounded
to float32 (exactly as Godot itself would round them). `PackedFloat64Array` and
`PackedInt64Array` are exact.

## Meshes

```python
mesh = geo.array_mesh(vertices, indices, uvs=uvs, colors=colors, material=mat)
scene.root.add(gd.MeshInstance3D(mesh=mesh))
```

- `vertices`: `(n, 3)`. `indices`: flat or `(m, 3)`. Front faces wind **clockwise** seen from
  the front, as in Godot.
- `normals`: `"smooth"` (the default: computed, area-weighted), `"flat"` (faceted low-poly; the
  vertices are unshared first), your own `(n, 3)` array, or `None`.
- `uvs`, `uv2`: `(n, 2)`. `colors`: `(n, 3)` or `(n, 4)` in 0..1. To use vertex colours as the
  albedo, set `vertex_color_use_as_albedo=True` and `vertex_color_is_srgb=True` on the
  StandardMaterial3D.
- `mesh=existing` adds a surface to an existing ArrayMesh (one material per surface).
- The helpers `geo.smooth_normals()`, `geo.flat_normals()` and `geo.grid()` are available
  separately.

Shapes are checked before anything is sent. Wrong array shapes, indices past the last vertex,
NaN and mismatched lengths raise `ValueError`, with the numbers that are wrong.

## Terrain

```python
heights = ...                                # (rows, cols) array of metres
terrain = geo.terrain(heights, cell_size=2.0, material=ground, colors=rgb)  # StaticBody3D
scene.root.add(terrain)
```

You get a StaticBody3D named "Terrain" holding a MeshInstance3D and a matching
HeightMapShape3D collider, centred on the origin. Rows run along +Z and columns along +X.
`uv_scale` repeats the texture coordinates across the terrain. `geo.heightmap_mesh()` and
`geo.heightmap_shape()` give you the pieces separately.

Godot spaces HeightMapShape3D samples 1 unit apart. The helper therefore stores
`heights / cell_size` and scales the CollisionShape3D uniformly by `cell_size`, which physics
engines handle correctly (non-uniform scale on collision shapes is not supported). Tests cast
rays at grid vertices and check that the collider sits at the array's heights.

**Size.** A 257 × 257 terrain is a 6 MB text scene. For bigger terrains, split it into
tiles, or save the terrain mesh as a binary resource:
`project.save(mesh, "res://terrain/mesh.res")`.

## Many instances: MultiMesh

```python
xf = geo.transforms(positions, yaw=angles, scale=sizes)   # (n, 3, 4)
forest = geo.multimesh(tree_mesh, xf, colors=greens)       # one round trip for all of them
scene.root.add(gd.MultiMeshInstance3D(multimesh=forest))
```

`transforms()` takes `(n, 3)` positions, plus an optional yaw (radians about +Y), uniform or
per-axis scale, and a base rotation. `multimesh()` also accepts `(n, 3)` positions, `(n, 12)`
buffer rows or a list of `gd.Transform3D`, plus `colors` and `custom_data` arrays.

The plain Godot API works as well, and is saved correctly:

```python
mm = gd.MultiMesh(transform_format=gd.MultiMesh.TRANSFORM_3D, use_colors=True, mesh=mesh)
mm.instance_count = 100
with project.batch():
    for i in range(100):
        mm.set_instance_transform(i, gd.Transform3D(gd.Basis(), (i, 0, 0)))
        mm.set_instance_color(i, gd.Color(1, 0, 0))
```

Godot's headless renderer ignores `set_instance_*` (the data would be lost), so the SDK
writes these calls into the MultiMesh `buffer` instead. Instances you never set are identity
transforms, white, with zero custom data. This applies to calls from Python only. GDScript
in a headless play session still loses them; in a real window they work as usual.

## Images and textures

```python
img = geo.image(pixels)            # (h, w), (h, w, 3) or (h, w, 4)
tex = project.save_image(pixels, "res://textures/noise.png")   # written, imported, loaded
mat = gd.StandardMaterial3D(albedo_texture=tex)
```

- uint8 arrays become L8/RGB8/RGBA8 images. Float arrays become RF/RGBF/RGBAF, which keeps
  heights or masks exact.
- `project.save_image()` picks the format from the extension: `.png`, `.exr` (float data such
  as heightmaps), `.webp` or `.jpg`. It imports the file and returns the imported Texture2D, an
  ordinary asset that the editor re-saves unchanged.
- `geo.texture(pixels)` makes an ImageTexture embedded in the scene. That's fine for
  generated-only projects, but the editor gives the embedded Image a new internal id each time
  it re-saves, so prefer `save_image()` for projects people also edit by hand.

## Curves and paths

```python
road = geo.curve3d(points, smooth=0.33, closed=True)    # Curve3D through (n, 3) points
scene.root.add(gd.Path3D(name="Road", curve=road))
```

`smooth` adds Catmull-Rom-style handles. Use the curve for Path3D/PathFollow3D, CSGPolygon3D
extrusions or camera rails.

## Files made by other Python libraries

Anything Godot can import can be written by Python and imported in the same session:

```python
import trimesh
trimesh.creation.icosphere(subdivisions=3).export(project.path / "models" / "rock.glb")
project.import_files()                             # Godot's import step; no restart needed
rock = project.load("res://models/rock.glb", gd.PackedScene)
scene.root.add(rock.instantiate(), name="Rock")
```

This works the same for glTF/GLB, PNG/EXR/WebP, WAV/OGG and fonts. `project.import_files()`
raises `ImportFailed` with Godot's messages if an asset is rejected. From the shell, use
`gdweaver import <project>`.

## Data-driven content

Plain Python data turns into scenes, resources and script variables directly:

```python
import csv
for row in csv.DictReader(open("enemies.csv")):
    enemy = base.instantiate()
    enemy.vars.health = int(row["health"])
    enemy.vars.speed = float(row["speed"])
    level.add(enemy, name=row["name"], position=(float(row["x"]), 0, float(row["z"])))
```

Script variables accept the matching values: numbers, strings, value types, packed arrays
(for example a precomputed path as `gd.PackedVector3Array`), dictionaries and typed arrays.
The RIDGELINE example stores a racing line and a speed profile computed in Python on its
track node this way.

## Performance tips

- Wrap loops that create or modify many objects in `with project.batch():`.
- Prefer one array-based call (`geo.multimesh`, `array_mesh`, packed-array properties) over
  thousands of per-element calls.
- Building 200,000 Vector3 values from numpy takes about 0.4 s, and the transfer about 0.3 s.
  Most of that is creating Python objects, so it grows with the element count.
