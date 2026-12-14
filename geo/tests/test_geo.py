"""GDWeaver Geo prototype: projection, file readers, meshing, and a whole scene built and run
in stock Godot, from synthetic sample data (nothing is downloaded)."""
from __future__ import annotations

import math
import os
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gdweaver as gd                                                         # noqa: E402
from gdweaver_geo import (LocalFrame, build_scene, building_mesh_data, from_array, ground_height,  # noqa: E402
                          haversine, load_osm, read_hgt, road_mesh_data, triangulate, write_hgt)
from gdweaver_geo.samples import ORIGIN, hill, write_sample                  # noqa: E402

GODOT = os.environ.get("GODOT_BIN") or shutil.which("godot") or shutil.which("godot4")
needs_godot = pytest.mark.skipif(not GODOT, reason="no Godot binary: set GODOT_BIN")


def test_local_frame_distances_and_axes():
    f = LocalFrame(*ORIGIN)
    x, z = f.to_local(ORIGIN[0] + 0.01, ORIGIN[1])            # north
    assert abs(x) < 1e-9 and z < 0
    # 0.01° of latitude at 45.5°N is 1111.4 m on the WGS84 ellipsoid (meridional arc); a sphere
    # (haversine) gives 1112.0 m: the two agree to the sphere's 0.1 %
    assert -z == pytest.approx(1111.415, abs=0.01)
    assert -z == pytest.approx(haversine(*ORIGIN, ORIGIN[0] + 0.01, ORIGIN[1]), rel=1e-3)
    x, z = f.to_local(ORIGIN[0], ORIGIN[1] + 0.01)            # east
    assert x > 0 and abs(z) < 1e-9
    assert x == pytest.approx(haversine(*ORIGIN, ORIGIN[0], ORIGIN[1] + 0.01), rel=4e-3)
    lat, lon = f.to_geo(*f.to_local(45.51234, 6.48766))
    assert abs(lat - 45.51234) < 1e-12 and abs(lon - 6.48766) < 1e-12


def test_hgt_reader(tmp_path):
    h = hill()
    h[10, 20:25] = -32768                                     # voids
    p = write_hgt(tmp_path / "N45E006.hgt", h)
    e = read_hgt(p)
    assert (e.min_lat, e.min_lon, e.max_lat, e.max_lon) == (45, 6, 46, 7)
    assert e.voids_filled == 5
    assert e.heights[10, 22] > 0                               # filled from neighbours
    assert abs(float(e.sample(45.51, 6.5)) - 900) < 1          # the peak, 0.01° north of the centre
    assert abs(float(e.sample(46, 6)) - round(h[0, 0])) < 1e-9  # north-west corner is row 0, col 0
    with pytest.raises(ValueError, match="outside"):
        e.sample(47, 6.5)
    with pytest.raises(ValueError, match="south-west"):
        read_hgt(p.rename(tmp_path / "tile.hgt"))
    s = read_hgt(write_hgt(tmp_path / "S12W077.hgt", np.zeros((1201, 1201))))
    assert (s.min_lat, s.min_lon) == (-12, -77)
    g = from_array([[1, 2], [3, 4]], 0, 0, 1, 1)
    assert float(g.sample(1, 0)) == 1 and float(g.sample(0, 1)) == 4 and float(g.sample(0.5, 0.5)) == 2.5


def test_osm_reader(tmp_path):
    osm_path, _ = write_sample(tmp_path)
    osm = load_osm(osm_path)
    assert len(osm.buildings) == 8 and len(osm.roads) == 3
    heights = sorted(b.height for b in osm.buildings if b.height)
    assert heights == [6.0, 7.0, 9.0, pytest.approx(12.192), 22.0]          # levels, m, ft
    assert sum(b.height is None for b in osm.buildings) == 3
    main = next(r for r in osm.roads if r.tags.get("name") == "Main Street")
    assert main.kind == "primary" and main.width == 10.0 and len(main.points) == 9
    assert osm.skipped == {"multipolygon relation (not supported)": 1}
    assert osm.bbox() == osm.bounds


def test_triangulation_and_extrusion():
    sq = np.array([[0, 0], [10, 0], [10, 10], [0, 10]], float)
    assert len(triangulate(sq)) == 2 and len(triangulate(sq[::-1])) == 2
    ell = np.array([[0, 0], [20, 0], [20, 10], [10, 10], [10, 25], [0, 25]], float)
    t = triangulate(ell)
    def area2(u, w):
        return abs(u[0] * w[1] - u[1] * w[0]) / 2
    area = sum(area2(ell[b] - ell[a], ell[c] - ell[a]) for a, b, c in t)
    assert len(t) == 4 and area == pytest.approx(20 * 10 + 10 * 15)
    with pytest.raises(ValueError, match="crosses itself"):
        triangulate(np.array([[0, 0], [10, 10], [10, 0], [0, 10]], float))   # bow tie
    with pytest.raises(ValueError, match="crosses itself"):
        triangulate(np.array([[0, 0], [20, 15], [20, 0], [0, 10]], float))   # unequal lobes
    flat = lambda x, z: np.zeros_like(np.asarray(x, float))                  # noqa: E731
    for ring in (ell, ell[::-1]):
        v, tris, built, skipped = building_mesh_data([ring], [8.0], flat)
        assert built == 1 and not skipped
        a, b, c = v[tris[:, 0]], v[tris[:, 1]], v[tris[:, 2]]
        n = np.cross(c - a, b - a)                                           # Godot front-face normal
        roof = np.all(np.isclose([a[:, 1], b[:, 1], c[:, 1]], 8.0), axis=0)
        assert roof.sum() == 4 and np.all(n[roof][:, 1] > 0)                # roofs face up
        centre = (a + b + c)[~roof] / 3
        inside = np.array([5.0, 0, 5.0])        # a point inside the L (x=5, z=5)
        out = np.einsum("ij,ij->i", n[~roof], centre - inside)
        # every wall faces away from the inside (for this L, every wall plane has the point behind it)
        assert np.all(out > 0)
        assert v[:, 1].min() == -1.0                                         # buried 1 m


def test_road_ribbons_follow_the_ground():
    h = np.add.outer(np.arange(11.0), np.zeros(11))          # slope: rising to the south (+z)
    ground = lambda x, z: ground_height(h, 2.0, x, z)        # noqa: E731
    line = np.array([[-8, -8], [0, 0], [8, -8]], float)
    v, t, uv = road_mesh_data([line], [4.0], ground, step=0.5, lift=0.2)
    assert np.allclose(v[:, 1], ground(v[:, 0], v[:, 2]) + 0.2)
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    assert np.all(np.cross(c - a, b - a)[:, 1] > 0)
    w = np.hypot(*(v[0::2, [0, 2]] - v[1::2, [0, 2]]).T)
    assert np.allclose(w[[0, -1]], 4.0) and w.max() <= 8.0 + 1e-9          # mitre, clamped at 2x
    assert uv[-1, 1] == pytest.approx(2 * math.hypot(8, 8))
    # ground_height is exact on the mesh's own vertices
    rows, cols = h.shape
    gx = (np.arange(cols) - (cols - 1) / 2) * 2.0
    gz = (np.arange(rows) - (rows - 1) / 2) * 2.0
    X, Z = np.meshgrid(gx, gz)
    assert np.allclose(ground_height(h, 2.0, X, Z), h)


@needs_godot
def test_a_town_scene_builds_and_runs_in_stock_godot(tmp_path):
    osm_path, hgt_path = write_sample(tmp_path / "data")
    osm, dem = load_osm(osm_path), read_hgt(hgt_path)
    with gd.open_project(tmp_path / "town", create=True, godot=GODOT) as project:
        geo = build_scene(osm, dem, cell_size=4.0)
        r = geo.report
        assert r.buildings == 6 and r.roads == 3
        assert r.skipped == {"multipolygon relation (not supported)": 1, "building footprint under 1 m²": 1,
                             "building footprint that is not a simple polygon": 1}
        assert r.extent_m[0] >= 240 and r.extent_m[1] >= 240
        # the terrain is the hill's southern slope: it rises to the north (-z)
        assert geo.ground(0, 0) == pytest.approx(float(dem.sample(*ORIGIN)), abs=0.5)
        assert float(geo.ground(0, -120)) > float(geo.ground(0, 120)) + 20
        root = geo.root
        assert [c.name for c in root.get_children()] == ["Terrain", "Buildings", "Roads"]
        assert root.get_meta("geo_origin") == gd.Vector2(*ORIGIN)
        from gdweaver import geometry as g
        bv = g.mesh_arrays(root.find("Buildings/Mesh").mesh)["vertex"]
        church = bv[(np.abs(bv[:, 0] - 40) <= 12.01) & (np.abs(bv[:, 2] - 30) <= 12.01)]
        church_base = float(geo.ground(np.array([28, 52, 28, 52]), np.array([18, 18, 42, 42])).min())
        assert church[:, 1].max() == pytest.approx(church_base + 22.0, abs=1e-3)   # height="22 m"
        assert church[:, 1].min() == pytest.approx(church_base - 1.0, abs=1e-3)    # buried 1 m
        project.new_scene("res://town.tscn", root).save()
        project.settings["application/run/main_scene"] = "res://town.tscn"
        # physics in the saved scene: a ball dropped on the church roof stops on it (the trimesh
        # collider); one dropped on the road stops on the terrain (the heightmap collider)
        drop = gd.Node3D(name="Drop")
        drop.add(project.load("res://town.tscn").instantiate())
        for name, x, z in (("OnRoof", 40.0, 30.0), ("OnRoad", -50.0, 0.0)):
            ball = gd.RigidBody3D(name=name, position=(x, church_base + 60, z))
            ball.add(gd.CollisionShape3D(shape=gd.SphereShape3D(radius=0.5)))
            drop.add(ball)
        project.new_scene("res://drop.tscn", drop).save()
        with project.play("res://drop.tscn") as game:
            game.advance(240, physics=True)
            roof_ball = game.find("OnRoof").position.replace()       # values, not live views
            road_ball = game.find("OnRoad").position.replace()
        assert roof_ball.y == pytest.approx(church_base + 22.0 + 0.5, abs=0.1)
        # the slope may roll it: compare with the ground under where it ended up (a 0.5 m
        # sphere on a slope rests a little higher than 0.5 m above the point below its centre)
        assert road_ball.y == pytest.approx(float(geo.ground(road_ball.x, road_ball.z)) + 0.5, abs=0.2)
    out = gd.run_project(tmp_path / "town", frames=10, godot=GODOT)
    assert out.ok, out.output
    assert (tmp_path / "town" / "town.tscn").stat().st_size > 50_000
    assert not any("gdweaver" in p.name for p in (tmp_path / "town").rglob("*"))


def test_local_frame_edge_cases():
    # across the antimeridian a point 0.2° east is a few km away, not around the globe
    f = LocalFrame(-17.0, 179.9)
    x, _ = f.to_local(-17.0, -179.9)
    assert 0 < float(x) < 30_000
    lat, lon = f.to_geo(x, 0.0)
    assert float(lon) == pytest.approx(-179.9, abs=1e-9)
    for bad in [(90.0, 0.0), (-89.5, 0.0), (0.0, 200.0), (float("nan"), 0.0)]:
        with pytest.raises(ValueError):
            LocalFrame(*bad)


def test_from_array_refuses_empty_bounds():
    with pytest.raises(ValueError, match="max > min"):
        from_array(np.zeros((3, 3)), 1.0, 1.0, 1.0, 2.0)


def test_osm_edge_cases(tmp_path):
    p = tmp_path / "edge.osm"
    p.write_text("""<?xml version='1.0'?><osm version="0.6">
<node id="1" lat="0" lon="0"/><node id="2" lat="0" lon="0.001"/><node id="3" lat="0.001" lon="0.001"/>
<node id="4" visible="false"/>
<way id="10"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="1"/><tag k="building" v="no"/></way>
<way id="11"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="1"/><tag k="building" v="yes"/>
<tag k="building:levels" v="-1"/></way>
</osm>""")
    data = load_osm(p)
    assert [b.id for b in data.buildings] == [11]
    assert data.buildings[0].height is None
    assert data.skipped["node without coordinates"] == 1


def test_terrain_grid_refuses_huge_areas():
    from gdweaver_geo.build import terrain_grid
    f = LocalFrame(0.0, 0.0)
    with pytest.raises(ValueError, match="cell_size"):
        terrain_grid(f, (-1.0, -1.0, 1.0, 1.0), None, 5.0)        # 220 km square
    with pytest.raises(ValueError, match="positive"):
        terrain_grid(f, (-0.001, -0.001, 0.001, 0.001), None, 0.0)


def test_bbox_across_the_antimeridian(tmp_path):
    from gdweaver_geo import bbox_center, lon_span
    from gdweaver_geo.build import terrain_grid
    p = tmp_path / "fiji.osm"
    p.write_text("""<?xml version='1.0'?><osm version="0.6">
<node id="1" lat="-17.000" lon="179.995"/><node id="2" lat="-17.000" lon="-179.995"/>
<node id="3" lat="-16.995" lon="-179.995"/><node id="4" lat="-16.995" lon="179.995"/>
<way id="10"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="1"/><tag k="building" v="yes"/></way>
</osm>""")
    box = load_osm(p).bbox()
    assert box == (-17.0, 179.995, -16.995, -179.995)          # west > east: crosses
    lat, lon = bbox_center(box)
    assert lat == pytest.approx(-16.9975) and abs(lon) == pytest.approx(180.0)
    h = terrain_grid(LocalFrame(lat, lon), box, None, 10.0)
    assert h.shape[1] < 120                                    # about 1.1 km east-west, not the globe
    assert lon_span([10.0, 12.0, 11.0]) == (10.0, 12.0)
    assert lon_span([170.0, -170.0, 175.0]) == (170.0, -170.0)
    assert bbox_center((0.0, 10.0, 1.0, 12.0)) == (0.5, 11.0)
