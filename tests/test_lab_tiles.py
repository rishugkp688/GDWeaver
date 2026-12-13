"""Tile world lab: TileSet, TileMapLayer, terrains, scene tiles and GridMap, authored from Python.

The tests check what the tiles do, not only that the calls return: the terrain solver picks
the tile whose peering bits match the painted neighbours, tile collision stops a falling body,
tile navigation routes around walls, scene tiles become nodes, and GridMap cells collide where
their mesh library says. Everything is saved and loaded back first, and the last test plays
the level in stock Godot without the SDK."""
from __future__ import annotations

import json
import random
import re

import numpy as np
import pytest

import godot_sdk as gd
from conftest import GODOT, needs_godot

pytestmark = needs_godot

TS = gd.TileSet
TILE = 16
# Atlas source 0: 16 terrain tiles, atlas (m % 4, m // 4) has the side bits of m (1 right,
# 2 bottom, 4 left, 8 top). Atlas source 1: (0, 0) floor (navigable), (1, 0) wall (solid).
SIDES = [TS.CELL_NEIGHBOR_RIGHT_SIDE, TS.CELL_NEIGHBOR_BOTTOM_SIDE, TS.CELL_NEIGHBOR_LEFT_SIDE,
         TS.CELL_NEIGHBOR_TOP_SIDE]
OFFSETS = [(1, 0), (0, 1), (-1, 0), (0, -1)]
TERRAIN, PIECES, SCENES = 0, 1, 2
FLOOR, WALL = gd.Vector2i(0, 0), gd.Vector2i(1, 0)
GROUND_ROW = 10                      # the Ground platform: cells (0..19, 10)
MAZE_AT = gd.Vector2(0, 400)         # Maze layer position
WALL_X, WALL_TO_Y = 5, 7             # Maze wall: cells (5, 0..7); the gap is y 8..9
COIN_CELL = gd.Vector2i(3, 6)

SQUARE = [(-8, -8), (8, -8), (8, 8), (-8, 8)]

FALLER = '''extends CharacterBody2D
func _physics_process(delta: float) -> void:
	velocity.y += 980.0 * delta
	move_and_slide()
'''
# The stock-game report: what the level does after 1.5 s, with no SDK in the process.
WORLD = '''extends Node2D
var ticks := 0
func _physics_process(_delta: float) -> void:
	ticks += 1
	if ticks != 90:
		return
	var f: CharacterBody2D = $Faller
	print("FALLER on_floor=%s y=%.3f" % [f.is_on_floor(), f.position.y])
	print("KIND ", $Ground.get_cell_tile_data(Vector2i(3, 10)).get_custom_data("kind"), " ",
		$Maze.get_cell_tile_data(Vector2i(5, 3)).get_custom_data("kind"))
	print("COINS ", $Items.get_child_count())
	var a: Vector2 = $Maze.to_global($Maze.map_to_local(Vector2i(2, 2)))
	var b: Vector2 = $Maze.to_global($Maze.map_to_local(Vector2i(8, 2)))
	var path := NavigationServer2D.map_get_path(get_world_2d().navigation_map, a, b, true)
	var cells := []
	for p in path:
		var c: Vector2i = $Maze.local_to_map($Maze.to_local(p))
		cells.append([c.x, c.y])
	print("PATH ", JSON.stringify(cells))
'''


def _poly(points=SQUARE) -> gd.PackedVector2Array:
    return gd.PackedVector2Array([gd.Vector2(*p) for p in points])


def _tileset(project) -> gd.TileSet:
    px = np.zeros((64, 64, 4), np.uint8)
    px[..., 3] = 255
    px[..., 1] = np.arange(64, dtype=np.uint8)[None, :] * 4
    tex = project.save_image(px, "res://tiles/atlas.png")
    ts = TS(tile_size=gd.Vector2i(TILE, TILE))
    ts.add_physics_layer()
    ts.add_navigation_layer()
    ts.add_custom_data_layer()
    ts.set_custom_data_layer_name(0, "kind")
    ts.set_custom_data_layer_type(0, gd.TYPE_STRING)
    ts.add_terrain_set()
    ts.set_terrain_set_mode(0, TS.TERRAIN_MODE_MATCH_SIDES)
    ts.add_terrain(0)
    ts.set_terrain_name(0, 0, "ground")
    ts.set_terrain_color(0, 0, gd.Color(0.2, 0.8, 0.2))

    terrain = gd.TileSetAtlasSource(texture=tex, texture_region_size=gd.Vector2i(TILE, TILE))
    assert ts.add_source(terrain, TERRAIN) == TERRAIN
    for m in range(16):
        c = gd.Vector2i(m % 4, m // 4)
        terrain.create_tile(c)
        td = terrain.get_tile_data(c, 0)
        td.terrain_set = 0
        td.terrain = 0
        for i, side in enumerate(SIDES):
            if m >> i & 1:
                td.set_terrain_peering_bit(side, 0)
        td.add_collision_polygon(0)
        td.set_collision_polygon_points(0, 0, _poly())
        td.set_custom_data("kind", "ground")

    pieces = gd.TileSetAtlasSource(texture=tex, texture_region_size=gd.Vector2i(TILE, TILE))
    assert ts.add_source(pieces, PIECES) == PIECES
    pieces.create_tile(FLOOR)
    pieces.create_tile(WALL)
    nav = gd.NavigationPolygon(vertices=_poly())
    nav.add_polygon(gd.PackedInt32Array([0, 1, 2, 3]))
    floor = pieces.get_tile_data(FLOOR, 0)
    floor.set_navigation_polygon(0, nav)
    floor.set_custom_data("kind", "floor")
    wall = pieces.get_tile_data(WALL, 0)
    wall.add_collision_polygon(0)
    wall.set_collision_polygon_points(0, 0, _poly())
    wall.set_custom_data("kind", "wall")

    coin = gd.Area2D(name="Coin")
    coin.add(gd.CollisionShape2D(shape=gd.CircleShape2D(radius=4)))
    project.new_scene("res://tiles/coin.tscn", coin).save()
    scenes = gd.TileSetScenesCollectionSource()
    assert ts.add_source(scenes, SCENES) == SCENES
    assert scenes.create_scene_tile(project.load("res://tiles/coin.tscn"), 1) == 1
    project.save(ts, "res://tiles/tiles.tres")
    return ts


def _maze_cells() -> dict[tuple[int, int], gd.Vector2i]:
    return {(x, y): (WALL if x == WALL_X and y <= WALL_TO_Y else FLOOR) for x in range(10) for y in range(10)}


def _world(project, ts) -> None:
    root = gd.Node2D(name="World")
    root.script = project.scripts.create("res://world.gd", WORLD)
    ground = root.add(gd.TileMapLayer(name="Ground", tile_set=ts))
    ground.set_cells_terrain_connect([gd.Vector2i(x, GROUND_ROW) for x in range(20)], 0, 0)
    maze = root.add(gd.TileMapLayer(name="Maze", tile_set=ts, position=MAZE_AT))
    for (x, y), atlas in _maze_cells().items():
        maze.set_cell(gd.Vector2i(x, y), PIECES, atlas)
    items = root.add(gd.TileMapLayer(name="Items", tile_set=ts))
    items.set_cell(COIN_CELL, SCENES, gd.Vector2i(0, 0), 1)
    faller = root.add(gd.CharacterBody2D(name="Faller", position=gd.Vector2(40, 100)))
    faller.add(gd.CollisionShape2D(shape=gd.RectangleShape2D(size=gd.Vector2(8, 8))))
    faller.script = project.scripts.create("res://faller.gd", FALLER)
    project.new_scene("res://world.tscn", root).save()


def _grid(project) -> None:
    lib = gd.MeshLibrary()
    lib.create_item(0)
    lib.set_item_name(0, "block")
    lib.set_item_mesh(0, gd.BoxMesh(size=gd.Vector3(2, 1, 2)))
    lib.set_item_shapes(0, [gd.BoxShape3D(size=gd.Vector3(2, 1, 2)), gd.Transform3D()])
    lib.create_item(1)
    lib.set_item_name(1, "post")                       # a mesh with no collision shape
    lib.set_item_mesh(1, gd.BoxMesh(size=gd.Vector3(0.5, 1, 0.5)))
    project.save(lib, "res://tiles/blocks.tres")
    root = gd.Node3D(name="Grid")
    gm = root.add(gd.GridMap(name="GM", mesh_library=lib, cell_size=gd.Vector3(2, 1, 2)))
    for x in range(5):
        for z in range(5):
            if (x, z) != (4, 4):                       # one hole
                gm.set_cell_item(gd.Vector3i(x, 0, z), 0)
    rot = gm.get_orthogonal_index_from_basis(gd.Basis(gd.Vector3(0, 1, 0), 1.5707963267948966))
    gm.set_cell_item(gd.Vector3i(2, 1, 2), 1, rot)
    project.new_scene("res://grid.tscn", root).save()


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    with gd.open_project(tmp_path_factory.mktemp("tiles") / "game", create=True, godot=GODOT) as p:
        ts = _tileset(p)
        _world(p, ts)
        _grid(p)
        yield p


def _side_mask(cell, painted) -> int:
    return sum(1 << i for i, (dx, dy) in enumerate(OFFSETS) if (cell[0] + dx, cell[1] + dy) in painted)


def _mask_of(layer, cell) -> int:
    assert layer.get_cell_source_id(gd.Vector2i(*cell)) == TERRAIN, cell
    a = layer.get_cell_atlas_coords(gd.Vector2i(*cell))
    return a.x + a.y * 4


# --- authoring and files ----------------------------------------------------------------------

def test_tileset_survives_save_and_load(project):
    s = project.session
    ts = s.load("res://tiles/tiles.tres", fresh=True)
    assert ts.tile_size == gd.Vector2i(TILE, TILE)
    assert (ts.get_physics_layers_count(), ts.get_navigation_layers_count(), ts.get_custom_data_layers_count()) == (1, 1, 1)
    assert ts.get_custom_data_layer_name(0) == "kind" and ts.get_custom_data_layer_type(0) == gd.TYPE_STRING
    assert ts.get_terrain_sets_count() == 1 and ts.get_terrain_set_mode(0) == TS.TERRAIN_MODE_MATCH_SIDES
    assert ts.get_terrain_name(0, 0) == "ground"
    assert [ts.get_source_id(i) for i in range(ts.get_source_count())] == [TERRAIN, PIECES, SCENES]
    terrain = ts.get_source(TERRAIN)
    assert terrain.texture.resource_path == "res://tiles/atlas.png"
    assert terrain.get_tiles_count() == 16
    for m in range(16):
        td = terrain.get_tile_data(gd.Vector2i(m % 4, m // 4), 0)
        bits = [td.get_terrain_peering_bit(side) for side in SIDES]
        assert bits == [0 if m >> i & 1 else -1 for i in range(4)], m
        assert list(td.get_collision_polygon_points(0, 0)) == list(_poly())
        assert td.get_custom_data("kind") == "ground"
    pieces = ts.get_source(PIECES)
    nav = pieces.get_tile_data(FLOOR, 0).get_navigation_polygon(0)
    assert list(nav.vertices) == list(_poly()) and list(nav.get_polygon(0)) == [0, 1, 2, 3]
    assert pieces.get_tile_data(WALL, 0).get_collision_polygons_count(0) == 1
    scenes = ts.get_source(SCENES)
    assert scenes.get_scene_tile_scene(1).resource_path == "res://tiles/coin.tscn"


def test_scenes_reference_the_saved_resources(project):
    """project.save() makes the resource the file's own, so the scenes saved later reference
    tiles.tres and blocks.tres instead of embedding copies."""
    world = project.abspath("res://world.tscn").read_text()
    assert '[ext_resource type="TileSet" path="res://tiles/tiles.tres"' in world
    assert 'sub_resource type="TileSet"' not in world and "TileSetAtlasSource" not in world
    grid = project.abspath("res://grid.tscn").read_text()
    assert '[ext_resource type="MeshLibrary" path="res://tiles/blocks.tres"' in grid
    assert "sub_resource" not in grid


def test_cells_and_coordinates(project):
    s = project.session
    root = s.load("res://world.tscn", fresh=True).instantiate()
    maze = root.find("Maze")
    want = _maze_cells()
    assert {(c.x, c.y) for c in maze.get_used_cells()} == set(want)
    for (x, y), atlas in want.items():
        c = gd.Vector2i(x, y)
        assert (maze.get_cell_source_id(c), maze.get_cell_atlas_coords(c), maze.get_cell_alternative_tile(c)) == (PIECES, atlas, 0)
    assert maze.get_cell_tile_data(gd.Vector2i(5, 3)).get_custom_data("kind") == "wall"
    assert maze.get_cell_tile_data(gd.Vector2i(5, 9)).get_custom_data("kind") == "floor"
    assert maze.get_used_rect() == gd.Rect2i(0, 0, 10, 10)
    assert maze.get_cell_source_id(gd.Vector2i(10, 0)) == -1
    # map_to_local is the cell centre; local_to_map is its inverse, also for points off centre.
    rng = random.Random(4)
    for _ in range(20):
        c = gd.Vector2i(rng.randint(-50, 50), rng.randint(-50, 50))
        assert maze.map_to_local(c) == gd.Vector2(c.x * TILE + TILE / 2, c.y * TILE + TILE / 2)
        off = gd.Vector2(rng.uniform(-7.9, 7.9), rng.uniform(-7.9, 7.9))
        assert maze.local_to_map(maze.map_to_local(c) + off) == c
    items = root.find("Items")
    assert (items.get_cell_source_id(COIN_CELL), items.get_cell_alternative_tile(COIN_CELL)) == (SCENES, 1)
    # Editing a loaded layer: erase and set, then the cell data is what was asked for.
    data = bytes(maze.tile_map_data)
    maze.erase_cell(gd.Vector2i(0, 0))
    assert maze.get_cell_source_id(gd.Vector2i(0, 0)) == -1 and bytes(maze.tile_map_data) != data
    maze.set_cell(gd.Vector2i(0, 0), PIECES, FLOOR)
    assert sorted(bytes(maze.tile_map_data)) == sorted(data)
    root.free()


@pytest.mark.parametrize("shape", ["line", "plus", "ring", "blob", "single"])
def test_terrain_connect_matches_neighbours(project, shape):
    """Godot's terrain solver, driven from Python: every painted cell gets the tile whose side
    bits are exactly its painted neighbours."""
    cells = {
        "line": [(x, 0) for x in range(6)],
        "plus": [(2, 0), (2, 1), (2, 2), (2, 3), (2, 4), (0, 2), (1, 2), (3, 2), (4, 2)],
        "ring": [(x, y) for x in range(4) for y in range(4) if not (x in (1, 2) and y in (1, 2))],
        "blob": [(x, y) for x in range(5) for y in range(3)] + [(6, 1)],
        "single": [(3, 3)],
    }[shape]
    layer = gd.TileMapLayer(tile_set=project.load("res://tiles/tiles.tres"))
    layer.set_cells_terrain_connect([gd.Vector2i(*c) for c in cells], 0, 0)
    painted = set(cells)
    assert {(c.x, c.y) for c in layer.get_used_cells()} == painted
    assert {c: _mask_of(layer, c) for c in cells} == {c: _side_mask(c, painted) for c in cells}
    layer.free()


def test_terrain_path_connects_only_along_the_path(project):
    """set_cells_terrain_path joins consecutive cells only: a U-turn leaves its two ends,
    which are neighbours, unjoined."""
    path = [(0, 0), (1, 0), (2, 0), (2, 1), (1, 1), (0, 1)]
    layer = gd.TileMapLayer(tile_set=project.load("res://tiles/tiles.tres"))
    layer.set_cells_terrain_path([gd.Vector2i(*c) for c in path], 0, 0)
    joined = {c: 0 for c in path}
    for a, b in zip(path, path[1:]):
        for (p, q) in [(a, b), (b, a)]:
            joined[p] |= 1 << OFFSETS.index((q[0] - p[0], q[1] - p[1]))
    assert {c: _mask_of(layer, c) for c in path} == joined
    assert not _mask_of(layer, (1, 0)) & 2                 # (1, 0) and (1, 1) touch but are not joined
    layer.free()


# --- in the running game ----------------------------------------------------------------------

def test_tile_collision_stops_a_falling_body(project):
    with project.play("res://world.tscn") as game:
        game.seconds(1.5)
        faller = game.find("Faller")
        assert faller.is_on_floor()
        top = GROUND_ROW * TILE                            # the tile polygons fill the cell
        assert abs(faller.position.y - (top - 4)) < 0.1, faller.position


def test_tile_navigation_routes_around_the_wall(project):
    s = project.session
    with project.play("res://world.tscn") as game:
        game.wait_for_navigation()
        maze = game.find("Maze")
        a = maze.to_global(maze.map_to_local(gd.Vector2i(2, 2)))
        b = maze.to_global(maze.map_to_local(gd.Vector2i(8, 2)))
        world = s.call(game.scene, "get_world_2d")
        path = list(s.call(project.NavigationServer2D, "map_get_path", world.navigation_map, a, b, True))
        assert len(path) > 2
        cells = [maze.local_to_map(maze.to_local(p)) for p in path]
        assert all(_maze_cells()[(c.x, c.y)] == FLOOR for c in cells), cells
        assert max(c.y for c in cells) >= WALL_TO_Y + 1        # through the gap below the wall
        length = sum(path[i - 1].distance_to(path[i]) for i in range(1, len(path)))
        assert length > 2 * (WALL_TO_Y + 1 - 2) * TILE         # far longer than the straight 96 px


def test_scene_tiles_become_nodes(project):
    with project.play("res://world.tscn") as game:
        game.advance(2)
        items = game.find("Items")
        kids = list(items.get_children())
        assert [str(k.name) for k in kids] == ["Coin"] and kids[0].scene_file_path == "res://tiles/coin.tscn"
        assert kids[0].position == items.map_to_local(COIN_CELL)


def test_gridmap_survives_save_and_load(project):
    s = project.session
    root = s.load("res://grid.tscn", fresh=True).instantiate()
    gm = root.find("GM")
    assert gm.mesh_library.resource_path == "res://tiles/blocks.tres"
    assert gm.mesh_library.get_item_list() == gd.PackedInt32Array([0, 1])
    assert gm.mesh_library.get_item_name(1) == "post"
    cells = {(c.x, c.y, c.z) for c in gm.get_used_cells()}
    assert cells == {(x, 0, z) for x in range(5) for z in range(5)} - {(4, 0, 4)} | {(2, 1, 2)}
    assert {(c.x, c.y, c.z) for c in gm.get_used_cells_by_item(1)} == {(2, 1, 2)}
    assert gm.get_cell_item(gd.Vector3i(4, 0, 4)) == gd.GridMap.INVALID_CELL_ITEM
    b = gm.get_cell_item_basis(gd.Vector3i(2, 1, 2))
    assert b.is_equal_approx(gd.Basis(gd.Vector3(0, 1, 0), 1.5707963267948966))
    # Cell centres (cell_center_x/y/z are on by default).
    assert gm.map_to_local(gd.Vector3i(3, 0, 1)) == gd.Vector3(7, 0.5, 3)
    assert gm.local_to_map(gd.Vector3(7.9, 0.1, 2.1)) == gd.Vector3i(3, 0, 1)
    root.free()


def test_gridmap_cells_collide(project):
    """A ray down hits the top of a block cell, misses the hole, and goes through the post
    (its item has no shape)."""
    s = project.session
    with project.play("res://grid.tscn") as game:
        game.advance(3, physics=True)
        gm = game.find("GM")
        space = s.call(gm, "get_world_3d").direct_space_state

        def down(cell) -> dict:
            c = gm.map_to_local(gd.Vector3i(*cell))
            q = s.call_static("PhysicsRayQueryParameters3D", "create", c + gd.Vector3(0, 10, 0), c - gd.Vector3(0, 10, 0))
            return s.call(space, "intersect_ray", q)

        hit = down((1, 0, 3))
        assert hit and abs(hit["position"].y - 1.0) < 1e-4 and hit["collider"] == gm
        assert not down((4, 0, 4))
        assert abs(down((2, 1, 2))["position"].y - 1.0) < 1e-4


def test_stock_game_tiles(project):
    r = project.run("res://world.tscn", frames=120, extra_args=["--fixed-fps", "60"])
    assert r.ok, r.output
    m = re.search(r"FALLER on_floor=(\w+) y=([\d.-]+)", r.output)
    assert m and m.group(1) == "true" and abs(float(m.group(2)) - (GROUND_ROW * TILE - 4)) < 0.1, r.output
    assert "KIND ground wall" in r.output and "COINS 1" in r.output, r.output
    m = re.search(r"PATH (.*)", r.output)
    assert m, r.output
    cells = [tuple(c) for c in json.loads(m.group(1))]
    assert len(cells) > 2 and all(_maze_cells()[c] == FLOOR for c in cells), cells
    assert max(c[1] for c in cells) >= WALL_TO_Y + 1, cells
