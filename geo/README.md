# GDWeaver Geo (prototype)

GDWeaver Geo turns real places into native Godot scenes from local files: terrain from an
elevation model, buildings from OpenStreetMap footprints, and roads draped on the terrain.

```python
import gdweaver as gd
from gdweaver_geo import load_osm, read_hgt, build_scene

with gd.open_project("town", create=True) as project:
    geo = build_scene(load_osm("town.osm"), read_hgt("N45E006.hgt"), cell_size=5.0)
    project.new_scene("res://town.tscn", geo.root).save()
    print(geo.report)
# terrain 61x61 samples over 240 x 240 m; 6 buildings; 3 roads; skipped: ...
```

The result is an ordinary Godot scene. The game needs neither Python nor this package:

```
Geo (Node3D, metadata geo_origin = (lat, lon) of the scene origin)
├── Terrain    StaticBody3D: ArrayMesh + HeightMapShape3D collider
├── Buildings  StaticBody3D: one ArrayMesh (walls and flat roofs) + ConcavePolygonShape3D collider
└── Roads      MeshInstance3D: ribbons, UVs across (0..1) and along (metres)
```

This package is separate from gdweaver and the core does not depend on it. It needs gdweaver
and numpy only: no GIS library and no network access.

## Inputs

- **OpenStreetMap XML** (`.osm`), for example an export from openstreetmap.org, or an Overpass
  query saved as XML. `load_osm` reads it with the standard library:
  - Buildings are closed ways tagged `building=*`.
    - Height comes from `height`, `building:height` (metres, `ft` or `'`) or
      `building:levels` × 3 m.
    - Buildings without these tags get `default_height` (6 m).
  - Roads are ways tagged `highway=*`.
    - Width comes from `width`, then `lanes` × 3.25 m, then a typical width for the road class.
- **Elevation**:
  - `read_hgt` reads SRTM/NASADEM `.hgt` tiles (1201² or 3601²). It fills voids from their
    neighbours and reports how many it filled.
  - `from_array(heights, min_lat, min_lon, max_lat, max_lon)` takes any grid you read yourself,
    for example a GeoTIFF read with a GIS library of your choice.
  - Without elevation, the ground is flat.

`gdweaver_geo.samples.write_sample(folder)` writes a made-up town on a hill (`sample.osm` and
`N45E006.hgt`) for trying it out and for the tests.

## Coordinates

`LocalFrame(lat0, lon0)` maps latitude and longitude to metres: +X east, -Z north (Godot's
forward), +Y up. It is a local tangent plane with the WGS84 radii at the origin, which is
right to well under a metre across a few kilometres: a town, a valley, a race track. It is not
a survey projection, and areas tens of kilometres across distort. `geo.frame.to_geo(x, z)`
converts back, and `geo.ground(x, z)` gives the terrain height exactly on the mesh's triangles,
for placing things.

## What is built

- **Terrain**: the elevation is resampled to a regular grid (`cell_size` metres) centred on the
  area, with `gdweaver.geometry.terrain`. The collider matches the mesh.
- **Buildings**:
  - Footprints are triangulated by ear clipping and extruded to flat roofs, with flat-shaded
    walls facing outward.
  - The base sits at the lowest ground under the footprint, and the walls reach 1 m below it,
    so slopes show no gaps.
- **Roads**: centre lines are sampled every `cell_size / 4` metres, given mitred joints
  (clamped at sharp turns) and lifted 0.15 m above the terrain.

## Limits (prototype)

- **Not supported** (skipped and counted in `report.skipped`): multipolygon relations, which
  include buildings with courtyards, and self-intersecting footprints.
- Roofs are flat; `roof:shape` is ignored.
- No bridges, tunnels, or layers: every road is draped on the terrain.
- No water, land use, trees or labels.
- One elevation tile at a time, so an area that crosses a tile edge needs the tiles merged with
  `from_array` first.
- The terrain is a single mesh, without level of detail. Thousands of cells are fine, but a
  city-sized area at fine resolution is not: grids over 4097 x 4097 samples are refused
  (raise `cell_size` or crop the area).
- Data that spans the antimeridian works: the bounding box takes the shortest longitude span
  (`west > east` when it crosses), and the local frame wraps longitudes. One `.hgt` tile still
  covers one side only. Origins within 1 degree of a pole are refused.
- `building=no` ways are not buildings. A `building:levels` of 0 or less counts as unknown
  (`default_height`). Nodes without coordinates (deleted nodes in history files) are skipped
  and counted.

## Tests

```bash
GODOT_BIN=/path/to/godot pytest geo/tests
```

The tests check:
- the projection against known distances;
- the readers;
- triangulation and winding, roof and wall orientation, and road draping;
- a whole sample town built, saved and run in stock Godot, with physics: a ball dropped on the
  church roof stops on the roof, and one dropped near the road stops on the terrain.
