"""Build a complete 3D dungeon crawler with the godot_sdk authoring API.

    python examples/dungeon/build.py /path/to/new_folder

The level is laid out from the ASCII map below. Collect gems, find the key, open the
locked door, fight the slimes and reach the exit. Controls: WASD/arrows to move,
Space/J to swing the sword, R to restart from the end screen.

The result is an ordinary Godot 4.6 project: open it in the editor and press F5, or run
`godot --path <folder>`; pass `-- --autopilot` to let the player clear the dungeon by
itself along a route this script computes. Gameplay is native GDScript; nothing from
godot_sdk is needed to run or edit it.
"""
from __future__ import annotations

import sys
from collections import deque
from pathlib import Path

import godot_sdk as gd

# '#' wall  '.' floor  'P' player start  'G' gem  'K' key  'D' locked door
# 'S' slime  'E' exit. Rows grow along +Z (down the screen), columns along +X.
MAP = """\
###############
#P....#...G...#
#..G..#.......#
#.....S..##.K.#
#######..#....#
#E.G..#..#.S..#
#.....D.......#
#..G..#...G...#
###############"""

CELL = 3.0          # metres per map cell
WALL_HEIGHT = 3.0

GAME_STATE = '''extends Node
## Gems, key, health and level outcome, shared across scenes (autoload).

signal changed
signal notice(text: String)

const LEVEL := "res://scenes/dungeon.tscn"
const END_SCREEN := "res://scenes/end_screen.tscn"
const MAX_HEALTH := 5

var gems := 0
var total := 0
var has_key := false
var health := MAX_HEALTH
var won := false
var finished := false


func reset() -> void:
	gems = 0
	has_key = false
	health = MAX_HEALTH
	won = false
	finished = false
	changed.emit()


func add_gem() -> void:
	gems += 1
	print("GEM_COLLECTED ", gems)
	changed.emit()


func pick_key() -> void:
	has_key = true
	print("KEY_COLLECTED")
	notice.emit("You found the key")
	changed.emit()


func damage(amount: int) -> void:
	if finished:
		return
	health = max(health - amount, 0)
	print("PLAYER_HIT health=", health)
	changed.emit()
	if health == 0:
		finish(false)


func finish(win: bool) -> void:
	if finished:
		return
	finished = true
	won = win
	print("LEVEL_", "WON" if win else "LOST", " gems=", gems)
	get_tree().change_scene_to_file.call_deferred(END_SCREEN)


func restart() -> void:
	reset()
	get_tree().change_scene_to_file.call_deferred(LEVEL)
'''

PLAYER = '''extends CharacterBody3D
## Top-down movement and a sword swing. With `-- --autopilot` on the command line it
## follows `autopilot_path` and fights any slime that comes close (used to check the
## game in a plain Godot run).

signal attacked

@export var speed := 5.0
@export var attack_cooldown := 0.35
@export var autopilot_path := PackedVector3Array()

var gravity: float = ProjectSettings.get_setting("physics/3d/default_gravity")
var autopilot := "--autopilot" in OS.get_cmdline_user_args()
var waypoint := 0
var cooldown := 0.0

@onready var pivot: Node3D = $Pivot
@onready var sword: Area3D = $Pivot/Sword
@onready var slash: MeshInstance3D = $Pivot/Slash


func _physics_process(delta: float) -> void:
	cooldown -= delta
	var input := Input.get_vector("move_left", "move_right", "move_forward", "move_back")
	var direction := Vector3(input.x, 0.0, input.y)
	var want_attack := Input.is_action_just_pressed("attack")
	if autopilot:
		var enemy := _nearest_enemy(2.2)
		if enemy:
			_face(enemy.global_position - global_position)
			direction = Vector3.ZERO
			want_attack = true
		else:
			direction = _autopilot_direction()
	if direction.length() > 0.01:
		_face(direction)
	velocity.x = direction.x * speed
	velocity.z = direction.z * speed
	if not is_on_floor():
		velocity.y -= gravity * delta
	move_and_slide()
	if want_attack and cooldown <= 0.0:
		attack()


func attack() -> void:
	cooldown = attack_cooldown
	slash.visible = true
	get_tree().create_timer(0.12).timeout.connect(func() -> void: slash.visible = false)
	attacked.emit()
	for body in sword.get_overlapping_bodies():
		if body.is_in_group("enemies"):
			body.call("hit", 1)


func _face(direction: Vector3) -> void:
	if Vector2(direction.x, direction.z).length() > 0.01:
		pivot.rotation.y = atan2(direction.x, direction.z)


func _nearest_enemy(reach: float) -> Node3D:
	var best: Node3D = null
	var best_distance := reach
	for node in get_tree().get_nodes_in_group("enemies"):
		var enemy := node as Node3D
		var d := enemy.global_position.distance_to(global_position)
		if d < best_distance:
			best = enemy
			best_distance = d
	return best


func _autopilot_direction() -> Vector3:
	while waypoint < autopilot_path.size():
		var to := autopilot_path[waypoint] - global_position
		to.y = 0.0
		if to.length() > 0.25:
			return to.normalized()
		waypoint += 1
	return Vector3.ZERO
'''

SLIME = '''extends CharacterBody3D
## Chases the player while it can see them, and hurts on contact.

signal died

@export var speed := 2.6
@export var sight := 9.0
@export var health := 2

var gravity: float = ProjectSettings.get_setting("physics/3d/default_gravity")
var bite_cooldown := 0.0

@onready var body_mesh: MeshInstance3D = $Mesh


func _physics_process(delta: float) -> void:
	bite_cooldown -= delta
	var direction := Vector3.ZERO
	var player := get_tree().get_first_node_in_group("player") as Node3D
	if player:
		var to := player.global_position - global_position
		to.y = 0.0
		if to.length() < sight and _can_see(player):
			direction = to.normalized()
		if to.length() < 1.3 and bite_cooldown <= 0.0:
			bite_cooldown = 1.0
			GameState.damage(1)
	velocity.x = direction.x * speed
	velocity.z = direction.z * speed
	if not is_on_floor():
		velocity.y -= gravity * delta
	move_and_slide()


func _can_see(target: Node3D) -> bool:
	var eye := global_position + Vector3.UP * 0.5
	var query := PhysicsRayQueryParameters3D.create(eye, target.global_position + Vector3.UP * 0.8)
	query.exclude = [get_rid()]
	var hit_info := get_world_3d().direct_space_state.intersect_ray(query)
	return not hit_info.is_empty() and hit_info["collider"] == target


func hit(amount: int) -> void:
	health -= amount
	var tween := create_tween()
	tween.tween_property(body_mesh, "scale", Vector3(1.4, 0.6, 1.4), 0.06)
	tween.tween_property(body_mesh, "scale", Vector3.ONE, 0.1)
	if health <= 0:
		print("ENEMY_DEFEATED ", name)
		died.emit()
		queue_free()
'''

PICKUP = '''extends Area3D
## A spinning pickup: a gem or the key, chosen by `kind`.

signal collected

@export_enum("gem", "key") var kind := "gem"


func _process(delta: float) -> void:
	rotate_y(delta * 2.0)


func _on_body_entered(body: Node3D) -> void:
	if not body.is_in_group("player"):
		return
	if kind == "key":
		GameState.pick_key()
	else:
		GameState.add_gem()
	collected.emit()
	queue_free()
'''

DOOR = '''extends StaticBody3D
## Opens (sinks into the floor) when the player reaches it holding the key.

signal opened

const SINK_DEPTH := 3.2

var is_open := false

@onready var trigger: Area3D = $Trigger


func _physics_process(_delta: float) -> void:
	if is_open or not GameState.has_key:
		return
	for body in trigger.get_overlapping_bodies():
		if body.is_in_group("player"):
			open()
			return


func open() -> void:
	is_open = true
	print("DOOR_OPENED")
	$CollisionShape3D.set_deferred("disabled", true)
	var tween := create_tween()
	tween.tween_property($Mesh, "position:y", -SINK_DEPTH, 0.6)
	opened.emit()


func _on_trigger_body_entered(body: Node3D) -> void:
	if not is_open and not GameState.has_key and body.is_in_group("player"):
		print("DOOR_LOCKED")
		GameState.notice.emit("The door is locked. Find the key.")
'''

DUNGEON = '''extends Node3D
## Counts the gems and wins at the exit.


func _ready() -> void:
	GameState.total = get_tree().get_nodes_in_group("gems").size()
	GameState.changed.emit()


func _on_exit_body_entered(body: Node3D) -> void:
	if body.is_in_group("player"):
		GameState.finish(true)
'''

HUD = '''extends CanvasLayer

@onready var status: Label = $Status
@onready var hint: Label = $Hint


func _ready() -> void:
	GameState.changed.connect(_on_changed)
	GameState.notice.connect(_on_notice)
	_on_changed()


func _on_changed() -> void:
	status.text = "Gems %d / %d    HP %d / %d    Key: %s" % [
		GameState.gems, GameState.total, GameState.health, GameState.MAX_HEALTH,
		"yes" if GameState.has_key else "no"]


func _on_notice(text: String) -> void:
	hint.text = text
	await get_tree().create_timer(2.5).timeout
	if hint.text == text:
		hint.text = ""
'''

END_SCREEN = '''extends Control

@onready var message: Label = $Message


func _ready() -> void:
	if GameState.won:
		message.text = "You escaped!  Gems: %d / %d\\nPress R to play again" % [GameState.gems, GameState.total]
	else:
		message.text = "You died in the dungeon\\nPress R to try again"
	print("END_SCREEN won=", GameState.won)
	if "--autopilot" in OS.get_cmdline_user_args():
		get_tree().quit.call_deferred()


func _process(_delta: float) -> void:
	if Input.is_action_just_pressed("restart"):
		GameState.restart()
'''


# --- map helpers (also used by the tests) -------------------------------------------------

def grid() -> list[str]:
    return MAP.splitlines()


def cells(ch: str) -> list[tuple[int, int]]:
    """(row, col) of every cell holding `ch`, in reading order."""
    return [(r, c) for r, line in enumerate(grid()) for c, x in enumerate(line) if x == ch]


def world(r: int, c: int, y: float = 0.0) -> tuple[float, float, float]:
    """Centre of a map cell in world space."""
    return (c * CELL, y, r * CELL)


def autopilot_route() -> list[tuple[float, float, float]]:
    """Waypoints that visit every gem and the key, open the door and reach the exit.

    Greedy nearest-target BFS over the map; the door is passable only once the key is
    taken. Straight runs are collapsed to their turning points and targets."""
    g = grid()
    start = cells("P")[0]
    targets = set(cells("G") + cells("K"))
    has_key = False

    def bfs(src):
        prev = {src: None}
        q = deque([src])
        while q:
            r, c = q.popleft()
            for n in ((r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)):
                ch = g[n[0]][n[1]]
                if n in prev or ch == "#" or (ch == "D" and not has_key):
                    continue
                prev[n] = (r, c)
                q.append(n)
        return prev

    def walk(prev, dst):
        out = []
        while dst is not None:
            out.append(dst)
            dst = prev[dst]
        return out[::-1]

    route, keep, here = [start], {start}, start
    while True:
        prev = bfs(here)
        reachable = [t for t in targets if t in prev]
        if reachable:
            dst = min(reachable, key=lambda t: len(walk(prev, t)))
        else:
            assert not targets, f"unreachable targets: {targets}"
            dst = cells("E")[0]
        route += walk(prev, dst)[1:]
        keep.add(dst)
        if dst in targets:
            targets.discard(dst)
            has_key = has_key or g[dst[0]][dst[1]] == "K"
            here = dst
            continue
        break

    points = []
    for i, p in enumerate(route):
        if 0 < i < len(route) - 1 and p not in keep:
            a, b = route[i - 1], route[i + 1]
            if (p[0] - a[0], p[1] - a[1]) == (b[0] - p[0], b[1] - p[1]):
                continue              # straight through: not a waypoint
        if not points or points[-1] != world(*p):
            points.append(world(*p))
    return points


# --- scene building -----------------------------------------------------------------------

def key(code: int) -> object:
    return gd.InputEventKey(physical_keycode=code)


def mat(color: str, roughness: float = 0.9, emission: str | None = None, energy: float = 1.0):
    m = gd.StandardMaterial3D(albedo_color=gd.Color(color), roughness=roughness)
    if emission:
        m.emission_enabled = True
        m.emission = gd.Color(emission)
        m.emission_energy_multiplier = energy
    return m


def box_body(parent, name: str, center, size, material):
    body = parent.add(gd.StaticBody3D(name=name, position=center))
    body.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=size)))
    body.add(gd.MeshInstance3D(name="Mesh", mesh=gd.BoxMesh(size=size, material=material)))
    return body


def wall_runs() -> list[tuple[int, int, int]]:
    """Horizontal runs of wall cells as (row, first_col, last_col): one body per run."""
    runs = []
    for r, line in enumerate(grid()):
        c = 0
        while c < len(line):
            if line[c] != "#":
                c += 1
                continue
            start = c
            while c + 1 < len(line) and line[c + 1] == "#":
                c += 1
            runs.append((r, start, c))
            c += 1
    return runs


def build(path: str | Path, godot: str | None = None) -> Path:
    rows, cols = len(grid()), len(grid()[0])
    assert all(len(line) == cols for line in grid()), "map rows must have equal length"

    with gd.open_project(path, create=True, name="SDK Dungeon", godot=godot) as project:
        project.scripts.create("res://scripts/game_state.gd", GAME_STATE)
        # Scripts below use the GameState autoload. Godot binds autoload names when the
        # engine starts, so register it and restart before creating those scripts.
        project.settings["autoload/GameState"] = "*res://scripts/game_state.gd"
        project.restart()
        s = project.scripts
        player_gd = s.create("res://scripts/player.gd", PLAYER)
        slime_gd = s.create("res://scripts/slime.gd", SLIME)
        pickup_gd = s.create("res://scripts/pickup.gd", PICKUP)
        door_gd = s.create("res://scripts/door.gd", DOOR)
        dungeon_gd = s.create("res://scripts/dungeon.gd", DUNGEON)
        hud_gd = s.create("res://scripts/hud.gd", HUD)
        end_gd = s.create("res://scripts/end_screen.gd", END_SCREEN)

        project.settings.update({
            "application/run/main_scene": "res://scenes/dungeon.tscn",
            "display/window/size/viewport_width": 1280,
            "display/window/size/viewport_height": 720,
            "input/move_forward": {"deadzone": 0.5, "events": [key(gd.KEY_W), key(gd.KEY_UP)]},
            "input/move_back": {"deadzone": 0.5, "events": [key(gd.KEY_S), key(gd.KEY_DOWN)]},
            "input/move_left": {"deadzone": 0.5, "events": [key(gd.KEY_A), key(gd.KEY_LEFT)]},
            "input/move_right": {"deadzone": 0.5, "events": [key(gd.KEY_D), key(gd.KEY_RIGHT)]},
            "input/attack": {"deadzone": 0.5, "events": [key(gd.KEY_SPACE), key(gd.KEY_J)]},
            "input/restart": {"deadzone": 0.5, "events": [key(gd.KEY_R)]},
        })

        # Shared materials, saved as resource files so every scene refers to the same ones.
        stone = project.load(project.save(mat("#5b5f6a"), "res://materials/stone.tres"))
        floor_mat = project.load(project.save(mat("#3a332c"), "res://materials/floor.tres"))
        gem_mat = project.load(project.save(mat("#46e0ff", 0.2, "#1aa7d6", 1.5), "res://materials/gem.tres"))
        gold = project.load(project.save(mat("#ffcc33", 0.3, "#b08400", 1.0), "res://materials/gold.tres"))
        slime_mat = project.load(project.save(mat("#6fdc4a", 0.4, "#1e5c10", 0.6), "res://materials/slime.tres"))
        wood = project.load(project.save(mat("#7a4b25", 0.8), "res://materials/door.tres"))

        # Player: capsule body, a pivot that turns to face the movement (nose, sword
        # hitbox and slash effect), a lantern and a top-down camera.
        player = gd.CharacterBody3D(name="Player")
        player.script = player_gd
        player.add_to_group("player", True)
        player.add(gd.CollisionShape3D(shape=gd.CapsuleShape3D(radius=0.4, height=1.6), position=(0, 0.8, 0)))
        pivot = player.add(gd.Node3D(name="Pivot"))
        pivot.add(gd.MeshInstance3D(name="Body", position=(0, 0.8, 0), mesh=gd.CapsuleMesh(
            radius=0.4, height=1.6, material=mat("#4f8dff", 0.6))))
        pivot.add(gd.MeshInstance3D(name="Nose", position=(0, 1.2, 0.4), mesh=gd.BoxMesh(
            size=(0.2, 0.2, 0.3), material=mat("#ffffff"))))
        sword = pivot.add(gd.Area3D(name="Sword", position=(0, 0.8, 1.0)))
        sword.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=(1.6, 1.2, 1.4))))
        pivot.add(gd.MeshInstance3D(name="Slash", position=(0, 0.9, 0.9), visible=False, mesh=gd.BoxMesh(
            size=(1.4, 0.08, 0.5), material=mat("#ffffff", 0.2, "#ffffff", 3.0))))
        player.add(gd.OmniLight3D(name="Lantern", position=(0, 2.2, 0), light_color=gd.Color("#ffd9a0"),
                                  light_energy=1.6, omni_range=8.0, shadow_enabled=True))
        player.add(gd.Camera3D(name="Camera", fov=55.0,
                               transform=gd.Transform3D(origin=(0, 11, 7)).looking_at((0, 0, 0.5))))
        project.new_scene("res://scenes/player.tscn", root=player).save()

        # Slime: chases and bites.
        slime = gd.CharacterBody3D(name="Slime")
        slime.script = slime_gd
        slime.add_to_group("enemies", True)
        slime.add(gd.CollisionShape3D(shape=gd.SphereShape3D(radius=0.5), position=(0, 0.5, 0)))
        slime.add(gd.MeshInstance3D(name="Mesh", position=(0, 0.45, 0),
                                    mesh=gd.SphereMesh(radius=0.55, height=0.9, material=slime_mat)))
        project.new_scene("res://scenes/slime.tscn", root=slime).save()

        # Pickups share one script; body_entered is connected inside each pickup scene.
        def pickup(scene_path: str, name: str, kind: str, group: str, mesh) -> None:
            node = gd.Area3D(name=name)
            node.script = pickup_gd
            node.vars.kind = kind
            node.add_to_group(group, True)
            node.add(gd.CollisionShape3D(shape=gd.SphereShape3D(radius=0.6), position=(0, 0.8, 0)))
            node.add(gd.MeshInstance3D(name="Mesh", position=(0, 0.8, 0), mesh=mesh))
            node.add(gd.OmniLight3D(name="Glow", position=(0, 1.2, 0), light_color=mesh.material.emission,
                                    light_energy=0.8, omni_range=3.0))
            node.body_entered.connect(gd.Callable(node, "_on_body_entered"))
            project.new_scene(scene_path, root=node).save()

        pickup("res://scenes/gem.tscn", "Gem", "gem", "gems",
               gd.PrismMesh(size=(0.5, 0.7, 0.5), material=gem_mat))
        pickup("res://scenes/key.tscn", "Key", "key", "keys",
               gd.TorusMesh(inner_radius=0.15, outer_radius=0.35, material=gold))

        # Door: a blocking slab plus a trigger area a cell wide on each side.
        door = gd.StaticBody3D(name="Door")
        door.script = door_gd
        slab = (CELL * 0.3, WALL_HEIGHT, CELL)
        door.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=slab), position=(0, WALL_HEIGHT / 2, 0)))
        door.add(gd.MeshInstance3D(name="Mesh", mesh=gd.BoxMesh(size=slab, material=wood),
                                   position=(0, WALL_HEIGHT / 2, 0)))
        trigger = door.add(gd.Area3D(name="Trigger"))
        trigger.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=(CELL * 1.6, 2.0, CELL * 0.8)),
                                        position=(0, 1.0, 0)))
        trigger.body_entered.connect(gd.Callable(door, "_on_trigger_body_entered"))
        project.new_scene("res://scenes/door.tscn", root=door).save()

        # The dungeon itself.
        level = gd.Node3D(name="Dungeon")
        level.script = dungeon_gd
        level.add(gd.WorldEnvironment(name="Environment", environment=gd.Environment(
            background_mode=gd.Environment.BG_COLOR, background_color=gd.Color("#07070b"),
            ambient_light_source=gd.Environment.AMBIENT_SOURCE_COLOR,
            ambient_light_color=gd.Color("#5a6080"), ambient_light_energy=0.35)))

        floor_size = (cols * CELL, 0.2, rows * CELL)
        box_body(level, "Floor", ((cols - 1) * CELL / 2, -0.1, (rows - 1) * CELL / 2), floor_size, floor_mat)
        walls = level.add(gd.Node3D(name="Walls"))
        for i, (r, c0, c1) in enumerate(wall_runs()):
            center = ((c0 + c1) / 2 * CELL, WALL_HEIGHT / 2, r * CELL)
            box_body(walls, f"Wall{i + 1}", center, ((c1 - c0 + 1) * CELL, WALL_HEIGHT, CELL), stone)

        torches = level.add(gd.Node3D(name="Torches"))
        for i, (r, c) in enumerate([(1, 3), (2, 8), (6, 12), (6, 3), (3, 12)]):
            torches.add(gd.OmniLight3D(name=f"Torch{i + 1}", position=world(r, c, 2.6),
                                       light_color=gd.Color("#ff9a3c"), light_energy=1.2, omni_range=7.0))

        gem_scene = project.load("res://scenes/gem.tscn", gd.PackedScene)
        for i, (r, c) in enumerate(cells("G")):
            level.add(gem_scene.instantiate(), name=f"Gem{i + 1}", position=world(r, c))
        (kr, kc), = cells("K")
        level.add(project.load("res://scenes/key.tscn", gd.PackedScene).instantiate(),
                  name="Key", position=world(kr, kc))
        slime_scene = project.load("res://scenes/slime.tscn", gd.PackedScene)
        for i, (r, c) in enumerate(cells("S")):
            level.add(slime_scene.instantiate(), name=f"Slime{i + 1}", position=world(r, c, 0.05))
        (dr, dc), = cells("D")
        level.add(project.load("res://scenes/door.tscn", gd.PackedScene).instantiate(),
                  name="Door", position=world(dr, dc))

        (er, ec), = cells("E")
        exit_area = level.add(gd.Area3D(name="Exit", position=world(er, ec)))
        exit_area.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=(CELL * 0.6, 2.0, CELL * 0.6)),
                                          position=(0, 1.0, 0)))
        exit_area.add(gd.MeshInstance3D(name="Portal", position=(0, 0.05, 0), mesh=gd.CylinderMesh(
            top_radius=1.0, bottom_radius=1.0, height=0.1, material=mat("#3fd27a", 0.3, "#2fbf5f", 2.0))))
        exit_area.add(gd.OmniLight3D(name="Glow", position=(0, 1.5, 0), light_color=gd.Color("#3fd27a"),
                                     light_energy=1.5, omni_range=5.0))
        exit_area.body_entered.connect(gd.Callable(level, "_on_exit_body_entered"))

        (pr, pc), = cells("P")
        hero = level.add(project.load("res://scenes/player.tscn", gd.PackedScene).instantiate(),
                         name="Player", position=world(pr, pc, 0.1))
        hero.vars.autopilot_path = gd.PackedVector3Array(autopilot_route())

        hud = level.add(gd.CanvasLayer(name="HUD"))
        hud.script = hud_gd
        status = hud.add(gd.Label(name="Status", text="", position=(16, 12)))
        status.add_theme_font_size_override("font_size", 26)
        hint = hud.add(gd.Label(name="Hint", text="", position=(16, 52)))
        hint.add_theme_font_size_override("font_size", 22)
        hint.add_theme_color_override("font_color", gd.Color("#ffd23f"))
        project.new_scene("res://scenes/dungeon.tscn", root=level).save()

        # End screen (win or lose) with restart.
        end = gd.Control(name="EndScreen")
        end.script = end_gd
        end.set_anchors_and_offsets_preset(gd.Control.PRESET_FULL_RECT)
        msg = end.add(gd.Label(name="Message", text="", horizontal_alignment=gd.HORIZONTAL_ALIGNMENT_CENTER,
                               vertical_alignment=gd.VERTICAL_ALIGNMENT_CENTER))
        msg.set_anchors_and_offsets_preset(gd.Control.PRESET_FULL_RECT)
        msg.add_theme_font_size_override("font_size", 40)
        project.new_scene("res://scenes/end_screen.tscn", root=end).save()
    return Path(path)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    out = build(sys.argv[1])
    print(f"built {out}; run: godot --path {out}")
