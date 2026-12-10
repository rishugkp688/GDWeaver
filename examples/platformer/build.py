"""Build a complete 2D platformer with the godot_sdk authoring API.

    python examples/platformer/build.py /path/to/new_folder

The result is an ordinary Godot 4.6 project: open it in the editor and press F5, or run
`godot --path <folder>`; pass `-- --autopilot` to let the player run the level by itself.
Gameplay is native GDScript; nothing from godot_sdk is needed to run or edit it.
"""
from __future__ import annotations

import sys
from pathlib import Path

import godot_sdk as gd

GAME_STATE = '''extends Node
## Score and level outcome, shared across scenes (autoload).

signal score_changed(score: int)

const LEVEL := "res://scenes/level_1.tscn"
const END_SCREEN := "res://scenes/end_screen.tscn"

var score := 0
var total := 0
var won := false
var finished := false


func reset() -> void:
	score = 0
	won = false
	finished = false
	score_changed.emit(score)


func add_coin() -> void:
	score += 1
	print("COIN_COLLECTED ", score)
	score_changed.emit(score)


func finish(win: bool) -> void:
	if finished:
		return
	finished = true
	won = win
	print("LEVEL_", "WON" if win else "LOST", " score=", score)
	get_tree().change_scene_to_file.call_deferred(END_SCREEN)


func restart() -> void:
	reset()
	get_tree().change_scene_to_file.call_deferred(LEVEL)
'''

PLAYER = '''extends CharacterBody2D
## Run and jump. With `-- --autopilot` on the command line it runs right and jumps at
## walls and ledges by itself (used to check the game in a plain Godot run).

signal jumped

@export var speed := 220.0
@export var jump_velocity := -460.0

var gravity: float = ProjectSettings.get_setting("physics/2d/default_gravity")
var autopilot := "--autopilot" in OS.get_cmdline_user_args()

@onready var ledge: RayCast2D = $LedgeCheck


func _physics_process(delta: float) -> void:
	if not is_on_floor():
		velocity.y += gravity * delta
	var direction := Input.get_axis("move_left", "move_right")
	var want_jump := Input.is_action_just_pressed("jump")
	if autopilot:
		direction = 1.0
		want_jump = is_on_wall() or not ledge.is_colliding()
	if want_jump and is_on_floor():
		velocity.y = jump_velocity
		jumped.emit()
	velocity.x = direction * speed
	move_and_slide()
'''

COIN = '''extends Area2D

signal collected


func _on_body_entered(body: Node2D) -> void:
	if body.is_in_group("player"):
		GameState.add_coin()
		collected.emit()
		queue_free()
'''

LEVEL = '''extends Node2D
## Win at the goal, lose in the pit.


func _ready() -> void:
	GameState.total = get_tree().get_nodes_in_group("coins").size()
	GameState.score_changed.emit(GameState.score)


func _on_goal_body_entered(body: Node2D) -> void:
	if body.is_in_group("player"):
		GameState.finish(true)


func _on_kill_zone_body_entered(body: Node2D) -> void:
	if body.is_in_group("player"):
		GameState.finish(false)
'''

HUD = '''extends CanvasLayer

@onready var label: Label = $Score


func _ready() -> void:
	GameState.score_changed.connect(_on_score_changed)
	_on_score_changed(GameState.score)


func _on_score_changed(score: int) -> void:
	label.text = "Coins: %d / %d" % [score, GameState.total]
'''

END_SCREEN = '''extends Control

@onready var message: Label = $Message


func _ready() -> void:
	if GameState.won:
		message.text = "You win!  Coins: %d / %d\\nPress R to play again" % [GameState.score, GameState.total]
	else:
		message.text = "Game over\\nPress R to try again"
	print("END_SCREEN won=", GameState.won)
	if "--autopilot" in OS.get_cmdline_user_args():
		get_tree().quit.call_deferred()


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("restart"):
		GameState.restart()


func _process(_delta: float) -> void:
	if Input.is_action_just_pressed("restart"):
		GameState.restart()
'''


def key(code: int) -> object:
    return gd.InputEventKey(physical_keycode=code)


def rect(w: float, h: float) -> gd.PackedVector2Array:
    return gd.PackedVector2Array([(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)])


def octagon(r: float) -> gd.PackedVector2Array:
    import math
    return gd.PackedVector2Array([(r * math.cos(i * math.pi / 4), r * math.sin(i * math.pi / 4)) for i in range(8)])


def platform(parent, name: str, left: float, top: float, width: float, height: float = 40,
             color: str = "#4a7a3a"):
    """A static platform: collision and a matching polygon, positioned by its top-left corner."""
    body = parent.add(gd.StaticBody2D(name=name, position=(left + width / 2, top + height / 2)))
    body.add(gd.CollisionShape2D(shape=gd.RectangleShape2D(size=(width, height))))
    body.add(gd.Polygon2D(polygon=rect(width, height), color=color))
    return body


def area(parent, name: str, pos, size, color: str | None = None):
    a = parent.add(gd.Area2D(name=name, position=pos))
    a.add(gd.CollisionShape2D(shape=gd.RectangleShape2D(size=size)))
    if color:
        a.add(gd.Polygon2D(polygon=rect(*size), color=color))
    return a


def build(path: str | Path, godot: str | None = None) -> Path:
    with gd.open_project(path, create=True, name="SDK Platformer", godot=godot) as project:
        s = project.scripts
        s.create("res://scripts/game_state.gd", GAME_STATE)
        # Scripts below use the GameState autoload. Godot binds autoload names when the
        # engine starts, so register it and restart before creating those scripts.
        project.settings["autoload/GameState"] = "*res://scripts/game_state.gd"
        project.restart()
        s = project.scripts
        player_gd = s.create("res://scripts/player.gd", PLAYER)
        coin_gd = s.create("res://scripts/coin.gd", COIN)
        level_gd = s.create("res://scripts/level.gd", LEVEL)
        hud_gd = s.create("res://scripts/hud.gd", HUD)
        end_gd = s.create("res://scripts/end_screen.gd", END_SCREEN)

        project.settings.update({
            "application/run/main_scene": "res://scenes/level_1.tscn",
            "display/window/size/viewport_width": 960,
            "display/window/size/viewport_height": 540,
            "rendering/environment/defaults/default_clear_color": gd.Color("#1d2436"),
            "input/move_left": {"deadzone": 0.5, "events": [key(gd.KEY_A), key(gd.KEY_LEFT)]},
            "input/move_right": {"deadzone": 0.5, "events": [key(gd.KEY_D), key(gd.KEY_RIGHT)]},
            "input/jump": {"deadzone": 0.5, "events": [key(gd.KEY_SPACE), key(gd.KEY_W), key(gd.KEY_UP)]},
            "input/restart": {"deadzone": 0.5, "events": [key(gd.KEY_R)]},
        })

        # Player scene: body, collision, look, ledge sensor and a following camera.
        player = gd.CharacterBody2D(name="Player")
        player.script = player_gd
        player.add_to_group("player", True)
        player.add(gd.CollisionShape2D(shape=gd.RectangleShape2D(size=(24, 40))))
        player.add(gd.Polygon2D(name="Body", polygon=rect(24, 40), color="#4fa3ff"))
        player.add(gd.RayCast2D(name="LedgeCheck", position=(18, 0), target_position=(0, 40)))
        player.add(gd.Camera2D(name="Camera", position_smoothing_enabled=True, limit_left=0,
                               limit_bottom=640))
        project.new_scene("res://scenes/player.tscn", root=player).save()

        # Coin scene: an Area2D whose body_entered signal is connected to its own script.
        coin = gd.Area2D(name="Coin")
        coin.script = coin_gd
        coin.add_to_group("coins", True)
        coin.add(gd.CollisionShape2D(shape=gd.CircleShape2D(radius=10)))
        coin.add(gd.Polygon2D(polygon=octagon(10), color="#ffd23f"))
        coin.body_entered.connect(gd.Callable(coin, "_on_body_entered"))
        project.new_scene("res://scenes/coin.tscn", root=coin).save()

        # The level: platforms, a pit, coins, goal, kill zone, HUD.
        level = gd.Node2D(name="Level1")
        level.script = level_gd
        platform(level, "Ground1", 0, 500, 800)
        platform(level, "Step", 600, 440, 200, 60)
        platform(level, "Ground2", 950, 500, 800)
        platform(level, "Ledge", 1200, 440, 150, 60)
        platform(level, "WallLeft", -40, 0, 40, 540, "#2c3e50")
        coin_scene = project.load("res://scenes/coin.tscn", gd.PackedScene)
        for i, (x, y) in enumerate([(300, 470), (700, 410), (880, 400), (1275, 410), (1500, 470)]):
            level.add(coin_scene.instantiate(), name=f"Coin{i + 1}", position=(x, y))
        goal = area(level, "Goal", (1650, 460), (30, 80), "#3fd27a")
        goal.body_entered.connect(gd.Callable(level, "_on_goal_body_entered"))
        kill = area(level, "KillZone", (850, 800), (4000, 100))
        kill.body_entered.connect(gd.Callable(level, "_on_kill_zone_body_entered"))
        level.add(project.load("res://scenes/player.tscn", gd.PackedScene).instantiate(),
                  name="Player", position=(100, 450))
        hud = level.add(gd.CanvasLayer(name="HUD"))
        hud.script = hud_gd
        label = hud.add(gd.Label(name="Score", text="Coins: 0 / 5", position=(16, 12)))
        label.add_theme_font_size_override("font_size", 28)
        project.new_scene("res://scenes/level_1.tscn", root=level).save()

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
