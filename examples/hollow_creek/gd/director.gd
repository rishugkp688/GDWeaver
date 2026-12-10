extends Node3D
## Runs the match: intro, waves of zombies from spawn points out of the player's sight,
## intermissions, score and drops, the shotgun reward, and the win or loss.

signal wave_started(wave: int, total: int)
signal wave_cleared(wave: int, bonus: int)
signal intermission_tick(seconds: int)
signal remaining_changed(remaining: int)
signal banner(title: String, subtitle: String)
signal game_over(won: bool)

enum State { INTERMISSION, ACTIVE, OVER }

const WAVES := [
	{"walker": 8},
	{"walker": 10, "runner": 4},
	{"walker": 12, "runner": 6, "brute": 1},
	{"walker": 13, "runner": 8, "brute": 2},
	{"walker": 15, "runner": 10, "brute": 3},
	{"walker": 18, "runner": 12, "brute": 5},
]
const ZOMBIES := {
	"walker": preload("res://scenes/zombies/walker.tscn"),
	"runner": preload("res://scenes/zombies/runner.tscn"),
	"brute": preload("res://scenes/zombies/brute.tscn"),
}
const AMMO := preload("res://scenes/pickups/ammo.tscn")
const MEDKIT := preload("res://scenes/pickups/medkit.tscn")
const MAX_ALIVE := 14
const INTERMISSION := 12.0
const SHOTGUN_AFTER_WAVE := 2

var state := State.INTERMISSION
var wave := 0
var queue: Array[String] = []
var alive := 0
var spawn_timer := 0.0
var timer := 6.0
var capture_timer := 3.0
var capture_index := 0

@onready var player: Node3D = $Player
@onready var zombies_root: Node3D = $Zombies


func _ready() -> void:
	Input.mouse_mode = Input.MOUSE_MODE_CAPTURED
	if Game.run.is_empty():
		Game.new_run()
	player.died.connect(_on_player_died)
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--wave="):  # test hook: start later in the match
			wave = clampi(int(arg.trim_prefix("--wave=")) - 1, 0, WAVES.size() - 1)
			if wave >= SHOTGUN_AFTER_WAVE:
				player.unlock(2)
	print("GAME_STARTED")
	banner.emit.call_deferred("HOLD THE CROSSROADS", "Survive %d waves  ·  Difficulty: %s" % [
		WAVES.size(), Game.DIFFICULTY_NAMES[Game.difficulty]])
	intermission_tick.emit.call_deferred(int(ceil(timer)))


func remaining() -> int:
	return queue.size() + alive


func is_active() -> bool:
	return state == State.ACTIVE


func is_over() -> bool:
	return state == State.OVER


func total_waves() -> int:
	return WAVES.size()


func _process(delta: float) -> void:
	if state != State.OVER:
		Game.run.time += delta
	_test_capture(delta)
	match state:
		State.INTERMISSION:
			var before := int(ceil(timer))
			timer -= delta
			if int(ceil(timer)) != before and timer > 0.0:
				intermission_tick.emit(int(ceil(timer)))
			if timer <= 0.0:
				_start_wave(wave + 1)
		State.ACTIVE:
			spawn_timer -= delta
			if not queue.is_empty() and alive < MAX_ALIVE and spawn_timer <= 0.0:
				_spawn(queue.pop_back())
				spawn_timer = maxf(0.45, 1.5 - wave * 0.17) * randf_range(0.7, 1.3)
			if queue.is_empty() and alive == 0:
				_clear_wave()


func _unhandled_input(event: InputEvent) -> void:
	# Clicking back into the window recaptures the mouse.
	if event is InputEventMouseButton and event.pressed and state != State.OVER and not get_tree().paused:
		Input.mouse_mode = Input.MOUSE_MODE_CAPTURED


func _start_wave(n: int) -> void:
	wave = n
	Game.run.wave = n
	state = State.ACTIVE
	queue.clear()
	var spec: Dictionary = WAVES[n - 1]
	var brutes: Array[String] = []
	for kind in spec:
		for i in int(spec[kind]):
			if kind == "brute":
				brutes.append(kind)
			else:
				queue.append(kind)
	queue.shuffle()
	# Brutes come in the second half of the wave (the queue pops from the back).
	for b in brutes:
		queue.insert(randi_range(0, maxi(queue.size() / 2, 0)), b)
	spawn_timer = 0.5
	print("WAVE_STARTED ", n)
	wave_started.emit(n, WAVES.size())
	banner.emit("WAVE %d" % n, "FINAL WAVE" if n == WAVES.size() else "They're coming...")
	remaining_changed.emit(remaining())


func _spawn(kind: String) -> void:
	var points := get_tree().get_nodes_in_group("spawn_points")
	var camera := get_viewport().get_camera_3d()
	var scored: Array = []
	for p in points:
		var pos: Vector3 = p.global_position
		var d := pos.distance_to(player.global_position)
		if d < 12.0:
			continue
		var score := d * 0.5 + randf() * 12.0
		if camera and not camera.is_position_in_frustum(pos + Vector3.UP):
			score += 15.0  # prefer spawning out of sight
		scored.append([score, pos])
	if scored.is_empty():
		for p in points:
			scored.append([randf(), p.global_position])
	scored.sort_custom(func(a: Array, b: Array) -> bool: return a[0] > b[0])
	var at: Vector3 = scored[randi() % mini(3, scored.size())][1]
	var zombie: Node3D = ZOMBIES[kind].instantiate()
	zombie.position = at + Vector3(randf_range(-1.5, 1.5), 0.05, randf_range(-1.5, 1.5))
	zombie.rotation.y = randf() * TAU
	zombies_root.add_child(zombie)
	zombie.died.connect(_on_zombie_died)
	alive += 1


func _on_zombie_died(zombie: Node3D, headshot: bool) -> void:
	alive -= 1
	Game.run.kills += 1
	if headshot:
		Game.run.headshots += 1
		Game.add_score(int(zombie.score_value) + 50, "HEADSHOT")
	else:
		Game.add_score(int(zombie.score_value), "KILL")
	var roll := randf()
	var drop: PackedScene = null
	if roll < (0.6 if zombie.kind == "brute" else 0.16):
		drop = AMMO
	elif roll < (0.9 if zombie.kind == "brute" else 0.23):
		drop = MEDKIT
	if drop:
		var item: Node3D = drop.instantiate()
		item.position = zombie.global_position + Vector3(0, 0.05, 0)
		add_child(item)
	remaining_changed.emit(remaining())


func _clear_wave() -> void:
	var bonus := 250 * wave
	Game.add_score(bonus, "WAVE %d CLEARED" % wave)
	print("WAVE_CLEARED ", wave)
	wave_cleared.emit(wave, bonus)
	for crate in get_tree().get_nodes_in_group("supply_crate"):
		crate.restock()
	if wave >= WAVES.size():
		_finish(true)
		return
	state = State.INTERMISSION
	timer = INTERMISSION
	if wave == SHOTGUN_AFTER_WAVE and not player.unlocked[2]:
		player.unlock(2)
		banner.emit("SHOTGUN UNLOCKED", "Press 3 to equip  ·  Supply crate restocked")
	else:
		banner.emit("WAVE %d CLEARED" % wave, "+%d bonus  ·  Supply crate restocked" % bonus)
	intermission_tick.emit(int(ceil(timer)))


func _on_player_died() -> void:
	_finish(false)


func _finish(won: bool) -> void:
	if state == State.OVER:
		return
	state = State.OVER
	Game.run.won = won
	print("GAME_OVER won=", won, " wave=", wave, " score=", Game.run.score, " kills=", Game.run.kills)
	await get_tree().create_timer(1.6 if not won else 0.8).timeout
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	game_over.emit(won)


func _test_capture(delta: float) -> void:
	if Game.capture_dir == "":
		return
	capture_timer -= delta
	if capture_timer <= 0.0:
		capture_timer = 5.0
		capture_index += 1
		Game.capture("play_%02d" % capture_index)
