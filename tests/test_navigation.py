"""Baking navigation while authoring, against the real Godot binary.

An authored region is not in a SceneTree, so the SDK bakes it through a copy of its scene
without scripts, added to the tree for one frame. These tests check that the result is the
same as Godot's own bake of the saved scene in a running game, that game code never runs,
that nothing is left behind, and that the baked mesh is saved and used by the stock game."""
from __future__ import annotations

import re
import warnings

import pytest

import godot_sdk as gd
from conftest import GODOT, needs_godot
from godot_sdk.runtime import GodotWarning

pytestmark = needs_godot

NM = gd.NavigationMesh
# Game code that must not run during the bake: it would leave a mark on the Engine singleton
# and move its node.
TRAP = '''extends Node3D
func _enter_tree() -> void:
	Engine.set_meta("trap_entered", true)
func _ready() -> void:
	Engine.set_meta("trap_ready", true)
	position.y += 100.0
'''
TRAP_2D = TRAP.replace("Node3D", "Node2D")
# Asks the navigation map for a path around the wall in the stock game. Nothing is baked at
# runtime: the region's mesh comes from the scene file.
PATHFINDER = '''extends Node3D
var frames := 0
func _physics_process(_delta: float) -> void:
	frames += 1
	# Navigation maps sync asynchronously: ask until a path appears, for at most 2 seconds.
	if frames >= 5 and frames <= 120:
		var region: NavigationRegion3D = $Holder/Nav
		var a := region.to_global(Vector3(-3, 0, -6))
		var b := region.to_global(Vector3(-3, 0, 6))
		var path := NavigationServer3D.map_get_path(get_world_3d().navigation_map, a, b, true)
		var length := 0.0
		for i in range(1, path.size()):
			length += path[i - 1].distance_to(path[i])
		if path.is_empty() and frames < 120:
			return
		frames = 1000
		print("PATH points=%d length=%.2f polygons=%d" % [path.size(), length,
			region.navigation_mesh.get_polygon_count()])
'''


@pytest.fixture
def project(tmp_path):
    with gd.open_project(tmp_path / "game", create=True, godot=GODOT) as p:
        yield p


def _mesh_data(s, res) -> tuple:
    return (list(s.call(res, "get_vertices")),
            [list(s.call(res, "get_polygon", i)) for i in range(s.call(res, "get_polygon_count"))])


def _wall_scene(project) -> None:
    """A wall as its own scene, instanced into the level (its collider lives in the sub-scene)."""
    wall = gd.StaticBody3D(name="Wall")
    wall.add(gd.CollisionShape3D(name="Shape", shape=gd.BoxShape3D(size=gd.Vector3(14, 3, 1))))
    wall.add(gd.MeshInstance3D(name="Mesh", mesh=gd.BoxMesh(size=gd.Vector3(14, 3, 1))))
    project.new_scene("res://wall.tscn", wall).save()


def _level(project, trap: bool = True) -> tuple:
    """A 20x20 floor with a wall across most of it (region-local x -10..4 at z 0), inside a
    moved and rotated parent so transforms matter."""
    _wall_scene(project)
    root = gd.Node3D(name="Level", position=gd.Vector3(30, 2, -10))
    if trap:
        root.script = project.scripts.create("res://trap.gd", TRAP)
    holder = root.add(gd.Node3D(name="Holder", rotation=gd.Vector3(0, 0.5, 0)))
    nm = NM(agent_radius=0.5, cell_size=0.25, cell_height=0.25,
            geometry_parsed_geometry_type=NM.PARSED_GEOMETRY_STATIC_COLLIDERS)
    region = holder.add(gd.NavigationRegion3D(name="Nav", navigation_mesh=nm, position=gd.Vector3(1, 0, 2)))
    floor = region.add(gd.StaticBody3D(name="Floor"))
    floor.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=gd.Vector3(20, 1, 20)), position=gd.Vector3(0, -0.5, 0)))
    floor.add(gd.MeshInstance3D(mesh=gd.BoxMesh(size=gd.Vector3(20, 1, 20)), position=gd.Vector3(0, -0.5, 0)))
    wall = project.load("res://wall.tscn", gd.PackedScene).instantiate()
    region.add(wall, name="Wall", position=gd.Vector3(-3, 1.5, 0))
    return root, region, nm


def _path_length(project, game, region_path: str) -> tuple[int, float]:
    s = project.session
    game.wait_for_navigation()                            # Godot 4.6 syncs maps asynchronously
    live = game.scene.find(region_path)
    a = s.call(live, "to_global", gd.Vector3(-3, 0, -6))
    b = s.call(live, "to_global", gd.Vector3(-3, 0, 6))
    world = s.call(live, "get_world_3d")
    path = s.call(project.NavigationServer3D, "map_get_path", world.navigation_map, a, b, True)
    pts = list(path)
    return len(pts), sum(pts[i - 1].distance_to(pts[i]) for i in range(1, len(pts)))


# --- 3D ---------------------------------------------------------------------------------------

def test_bake_while_authoring(project):
    root, region, nm = _level(project)
    s = project.session
    tree_root = s.get(project.tree, "root")
    kids_before = s.call(tree_root, "get_child_count")
    orphans_before = project.orphans()["created_unparented"]
    with warnings.catch_warnings():
        warnings.simplefilter("error", GodotWarning)
        info = region.bake_navigation_mesh()
    assert info["polygons"] > 4 and info["vertices"] > 8 and info["in_tree"] is False
    assert s.call(nm, "get_polygon_count") == info["polygons"]
    # Game code did not run, and nothing was left behind.
    assert not s.call(project.Engine, "has_meta", "trap_entered")
    assert not s.call(project.Engine, "has_meta", "trap_ready")
    assert root.position.y == 2
    assert s.call(tree_root, "get_child_count") == kids_before
    assert project.orphans()["created_unparented"] == orphans_before
    assert [str(s.get(c, "name")) for c in s.call(region, "get_children")] == ["Floor", "Wall"]
    assert region.find("Wall").scene_file_path == "res://wall.tscn"
    assert root.script is not None
    # The authored tree is still not in the tree, and baking again gives the same result.
    assert not s.call(region, "is_inside_tree")
    first = _mesh_data(s, nm)
    region.bake_navigation_mesh(on_thread=False)
    assert _mesh_data(s, nm) == first


def test_authored_bake_matches_runtime_bake(project):
    """The reference: Godot's own bake of the saved scene, inside a running game."""
    root, region, nm = _level(project)
    region.bake_navigation_mesh()
    s = project.session
    authored = _mesh_data(s, nm)
    project.new_scene("res://level.tscn", root).save()
    text = project.abspath("res://level.tscn").read_text()
    assert "vertices = PackedVector3Array(" in text and "polygons = [" in text
    with project.play("res://level.tscn") as game:
        live = game.scene.find("Nav")
        mesh = live.navigation_mesh
        assert _mesh_data(s, mesh) == authored            # loaded from the file
        info = live.bake_navigation_mesh(on_thread=False)  # Godot's bake in the running tree
        assert info["in_tree"] is True
        assert _mesh_data(s, mesh) == authored
        live.bake_navigation_mesh()                       # threaded bake in a running scene
        game.wait_for(live, "bake_finished")
        assert _mesh_data(s, mesh) == authored


def test_prebaked_mesh_used_by_stock_game(project):
    root, region, nm = _level(project, trap=False)
    region.bake_navigation_mesh()
    root.script = project.scripts.create("res://finder.gd", PATHFINDER)
    project.new_scene("res://level.tscn", root).save()
    with project.play("res://level.tscn") as game:
        points, length = _path_length(project, game, "Nav")
    assert points > 2 and length > 15                     # around the wall, not straight through (12)
    r = project.run("res://level.tscn", frames=150)
    assert r.ok, r.output
    m = re.search(r"PATH points=(\d+) length=([\d.]+) polygons=(\d+)", r.output)
    assert m, r.output
    assert int(m.group(1)) > 2 and float(m.group(2)) > 15 and int(m.group(3)) == project.session.call(nm, "get_polygon_count")


def test_unbaked_region_has_no_path(project):
    """Control for the test above: without the bake the stock game has no navigation."""
    root, region, nm = _level(project, trap=False)
    project.new_scene("res://level.tscn", root).save()
    with project.play("res://level.tscn") as game:
        points, _ = _path_length(project, game, "Nav")
    assert points == 0


def test_bake_mesh_geometry_with_csg(project):
    """Parsed meshes, including CSG, whose mesh is only built once the node is in a tree."""
    root = gd.Node3D(name="Level")
    nm = NM(agent_radius=0.5, geometry_parsed_geometry_type=NM.PARSED_GEOMETRY_MESH_INSTANCES)
    region = root.add(gd.NavigationRegion3D(name="Nav", navigation_mesh=nm))
    region.add(gd.MeshInstance3D(name="Floor", mesh=gd.BoxMesh(size=gd.Vector3(20, 1, 20)),
                                 position=gd.Vector3(0, -0.5, 0)))
    region.add(gd.CSGBox3D(name="Wall", size=gd.Vector3(14, 3, 1), position=gd.Vector3(-3, 1.5, 0)))
    # A combiner with a hole cut out of a block, on the far side: nested (non-root) CSG shapes.
    combo = region.add(gd.CSGCombiner3D(name="Combo", position=gd.Vector3(6, 1, -7)))
    combo.add(gd.CSGBox3D(name="Block", size=gd.Vector3(3, 2, 3)))
    combo.add(gd.CSGCylinder3D(name="Hole", radius=0.5, height=3, operation=gd.CSGShape3D.OPERATION_SUBTRACTION))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", GodotWarning)     # Godot: parsing visual meshes is slow at runtime
        info = region.bake_navigation_mesh()
    assert info["polygons"] > 8
    s = project.session
    authored = _mesh_data(s, nm)
    project.new_scene("res://csg.tscn", root).save()
    with project.play("res://csg.tscn") as game:
        points, length = _path_length(project, game, "Nav")
        assert points > 2 and length > 15
        live = game.scene.find("Nav")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", GodotWarning)
            live.bake_navigation_mesh(on_thread=False)
        assert _mesh_data(s, live.navigation_mesh) == authored


def test_bake_group_sources(project):
    """Geometry found through a group, outside the region's own children."""
    root = gd.Node3D(name="Level", position=gd.Vector3(-5, 0, 5))
    nm = NM(agent_radius=0.5, geometry_parsed_geometry_type=NM.PARSED_GEOMETRY_STATIC_COLLIDERS,
            geometry_source_geometry_mode=NM.SOURCE_GEOMETRY_GROUPS_WITH_CHILDREN,
            geometry_source_group_name="walkable")
    region = root.add(gd.NavigationRegion3D(name="Nav", navigation_mesh=nm))
    ground = root.add(gd.StaticBody3D(name="Ground", position=gd.Vector3(4, 0, 0)))
    ground.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=gd.Vector3(10, 1, 10))))
    ground.add_to_group("walkable", True)
    ignored = root.add(gd.StaticBody3D(name="NotInGroup", position=gd.Vector3(40, 0, 0)))
    ignored.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=gd.Vector3(10, 1, 10))))
    region.bake_navigation_mesh()
    s = project.session
    authored = _mesh_data(s, nm)
    xs = [v.x for v in authored[0]]
    assert authored[1] and min(xs) > -2 and max(xs) < 10    # only the grouped ground
    project.new_scene("res://groups.tscn", root).save()
    with project.play("res://groups.tscn") as game:
        live = game.scene.find("Nav")
        live.bake_navigation_mesh(on_thread=False)
        assert _mesh_data(s, live.navigation_mesh) == authored


def test_region_as_scene_root(project):
    region = gd.NavigationRegion3D(name="Nav", navigation_mesh=NM())
    floor = region.add(gd.StaticBody3D(name="Floor"))
    floor.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=gd.Vector3(8, 1, 8))))
    assert region.bake_navigation_mesh()["polygons"] > 0
    project.new_scene("res://nav_root.tscn", region).save()


# --- 2D ---------------------------------------------------------------------------------------

def test_bake_2d_while_authoring_matches_runtime(project):
    s = project.session
    root = gd.Node2D(name="Level", position=gd.Vector2(100, 50))
    root.script = project.scripts.create("res://trap2d.gd", TRAP_2D)
    poly = gd.NavigationPolygon(agent_radius=8.0,
                                parsed_geometry_type=gd.NavigationPolygon.PARSED_GEOMETRY_STATIC_COLLIDERS)
    s.call(poly, "add_outline", gd.PackedVector2Array([(0, 0), (400, 0), (400, 300), (0, 300)]))
    region = root.add(gd.NavigationRegion2D(name="Nav", navigation_polygon=poly))
    block = region.add(gd.StaticBody2D(name="Block", position=gd.Vector2(200, 150)))
    block.add(gd.CollisionShape2D(shape=gd.RectangleShape2D(size=gd.Vector2(60, 200))))
    info = region.bake_navigation_polygon()
    assert info["polygons"] > 2 and info["in_tree"] is False
    assert not s.call(project.Engine, "has_meta", "trap_ready")
    authored = _mesh_data(s, poly)
    # The block's hole is cut out: no vertex lies strictly inside it.
    inside = [v for v in authored[0] if 175 < v.x < 225 and 55 < v.y < 245]
    assert not inside, inside
    project.new_scene("res://level2d.tscn", root).save()
    with project.play("res://level2d.tscn") as game:
        live = game.scene.find("Nav")
        assert _mesh_data(s, live.navigation_polygon) == authored
        live.bake_navigation_polygon(on_thread=False)
        assert _mesh_data(s, live.navigation_polygon) == authored


# --- refusals and warnings --------------------------------------------------------------------

def test_bake_errors_and_warnings(project, tmp_path):
    bare = gd.NavigationRegion3D(name="Bare")
    with pytest.raises(gd.GodotSDKError, match="no navigation_mesh to bake into"):
        bare.bake_navigation_mesh()
    bare.free()

    empty = gd.NavigationRegion3D(name="Empty", navigation_mesh=NM())
    with pytest.warns(GodotWarning, match="produced no polygons"):
        assert empty.bake_navigation_mesh()["polygons"] == 0
    empty.free()

    # A NavigationMesh that is its own file: the scene save does not save it.
    nm = NM()
    project.save(nm, "res://nav/level_nav.tres")
    region = gd.NavigationRegion3D(name="Nav", navigation_mesh=project.load("res://nav/level_nav.tres"))
    floor = region.add(gd.StaticBody3D(name="Floor"))
    floor.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=gd.Vector3(8, 1, 8))))
    with pytest.warns(GodotWarning, match=r"own file res://nav/level_nav\.tres.*project\.save"):
        region.bake_navigation_mesh()
    project.save(region.navigation_mesh, "res://nav/level_nav.tres", overwrite=True)
    assert "polygons = [" in project.abspath("res://nav/level_nav.tres").read_text()
    region.free()
