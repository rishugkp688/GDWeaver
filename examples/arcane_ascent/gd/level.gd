extends Node3D
## The level director: run timer, gems, spells, braziers and keys, checkpoints, respawns
## and the finish at the Dawn Crystal. Prints one line per milestone (LEVEL_STARTED,
## SPELL frost, CHECKPOINT 2, KEY gate1, RESPAWN water, LEVEL_COMPLETE ...) for tests.

signal gems_changed(count: int, total: int)
signal spell_unlocked(kind: String)
signal key_opened(key: String, instant: bool)
signal toast(title: String, subtitle: String, color: Color)
signal checkpoint_reached(index: int)
signal respawned(reason: String)
signal finished

const SPELL_INFO := {
	"fire": ["FIREBOLT", "Left click: light braziers, burn slimes and sentinels", Color("#ff8a3d")],
	"frost": ["FROST", "Right click: freeze the lake into ice rafts, and enemies into blocks", Color("#8fe3ff")],
	"wind": ["WIND DASH", "Shift: dash through the air (once per jump)", Color("#9dffc2")],
}

var time := 0.0
var running := false
var done := false
var gems := 0
var gems_total := 0
var deaths := 0
var spells := {"fire": true, "frost": false, "wind": false}
var open_keys := {}
var checkpoint = null
var respawning := false

@onready var player = $Player
@onready var hud = $HUD


func _enter_tree() -> void:
	add_to_group("level")


func _ready() -> void:
	gems_total = get_tree().get_nodes_in_group("gems").size()
	var cps: Array = get_tree().get_nodes_in_group("checkpoints")
	cps.sort_custom(func(a, b) -> bool: return a.index < b.index)
	checkpoint = cps[0]
	for cp in cps:
		if cp.index == Game.start_checkpoint and cp.index > 0:
			for s in cp.spells:
				spells[s] = true
			for k in cp.keys:
				_open_key(k, true)
			checkpoint = cp
	checkpoint.set_active(true)
	player.respawn(checkpoint.spawn.global_transform, true)
	gems_changed.emit(gems, gems_total)
	running = true
	print("LEVEL_STARTED gems=", gems_total, " checkpoint=", checkpoint.index)
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE if Game.autopilot else Input.MOUSE_MODE_CAPTURED
	toast.emit("THE SKY ISLES", "Climb to the Dawn Crystal atop the old tower", Color("#ffe27a"))


var frames := 0


func _process(delta: float) -> void:
	if running and not get_tree().paused:
		time += delta
		frames += 1


func is_over() -> bool:
	return done


func has_spell(kind: String) -> bool:
	return spells.get(kind, false)


func is_key_open(key: String) -> bool:
	return open_keys.has(key)


# --- events from the world ----------------------------------------------------------------

func brazier_lit(brazier) -> void:
	var key: String = brazier.key
	if key == "" or is_key_open(key):
		return
	var lit := 0
	var total := 0
	var all: Array = get_tree().get_nodes_in_group("braziers")
	for b in all:
		if b.key == key:
			total += 1
			lit += 1 if b.lit else 0
	print("BRAZIER ", key, " ", lit, "/", total)
	if lit >= total:
		_open_key(key, false)
		toast.emit("THE WAY OPENS", "Stones rise from the clouds", Color("#ffb45a"))
	else:
		toast.emit("BRAZIER LIT", "%d of %d" % [lit, total], Color("#ffb45a"))


func _open_key(key: String, instant: bool) -> void:
	if open_keys.has(key):
		return
	open_keys[key] = true
	var all: Array = get_tree().get_nodes_in_group("braziers")
	for b in all:
		if b.key == key:
			b.ignite(true)
	print("KEY ", key)
	key_opened.emit(key, instant)


func collect(item) -> void:
	match item.kind:
		"gem":
			gems += 1
			gems_changed.emit(gems, gems_total)
		"heart":
			player.heal(1)
		"tome_frost", "tome_wind":
			var kind: String = item.kind.trim_prefix("tome_")
			spells[kind] = true
			var info: Array = SPELL_INFO[kind]
			print("SPELL ", kind)
			spell_unlocked.emit(kind)
			toast.emit(info[0] + " LEARNED", info[1], info[2])
			Game.capture("spell_" + kind)
		"crystal":
			_finish()


func enemy_defeated(_enemy: Node) -> void:
	pass


func reach_checkpoint(cp) -> void:
	if cp.index <= checkpoint.index:
		return
	checkpoint.set_active(false)
	checkpoint = cp
	cp.set_active(true)
	print("CHECKPOINT ", cp.index)
	checkpoint_reached.emit(cp.index)
	toast.emit("CHECKPOINT", "The rune stone remembers you", Color("#7fe8ff"))
	Game.capture("checkpoint_%d" % cp.index)


func player_fell(reason: String) -> void:
	if respawning or done:
		return
	respawning = true
	deaths += 1
	print("RESPAWN ", reason)
	player.frozen = true
	await hud.fade_to(1.0, 0.35)
	player.respawn(checkpoint.spawn.global_transform, true)
	respawned.emit(reason)
	await get_tree().create_timer(0.2).timeout
	player.frozen = false
	respawning = false
	hud.fade_to(0.0, 0.45)


func _finish() -> void:
	if done:
		return
	done = true
	running = false
	player.frozen = true
	print("LEVEL_COMPLETE time=%.1f gems=%d/%d deaths=%d" % [time, gems, gems_total, deaths])
	print("AVERAGE_FPS %.0f" % (frames / maxf(time, 0.001)))
	var cam := $FinishCamera as Camera3D
	cam.make_current()
	cam.set_process(true)
	finished.emit()
