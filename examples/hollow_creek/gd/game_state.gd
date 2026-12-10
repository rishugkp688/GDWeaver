extends Node
## Settings, the current run's stats and scene changes (autoload "Game").

signal settings_changed
signal score_changed(score: int)
signal score_popup(text: String, points: int)

const SETTINGS_PATH := "user://settings.cfg"
const MENU := "res://scenes/main_menu.tscn"
const LEVEL := "res://scenes/game.tscn"
const DIFFICULTY_NAMES := ["Easy", "Normal", "Hard"]
const ZOMBIE_HEALTH := [0.7, 1.0, 1.35]
const ZOMBIE_DAMAGE := [0.55, 1.0, 1.5]

var mouse_sensitivity := 0.35
var fov := 80.0
var difficulty := 1
var fullscreen := false
var show_fps := false
var best_score := 0
var best_wave := 0

var player: Node3D = null
var run := {}

## Test hooks: `-- --autopilot` plays the game by itself, `--god` makes the player take no
## damage, `--capture=<dir>` saves screenshots at the moments the game asks for (see capture()).
var autopilot := "--autopilot" in OS.get_cmdline_user_args()
var god_mode := "--god" in OS.get_cmdline_user_args()
var capture_dir := ""


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--capture="):
			capture_dir = arg.trim_prefix("--capture=")
			DirAccess.make_dir_recursive_absolute(capture_dir)
	load_settings()
	apply_settings()
	new_run()


func new_run() -> void:
	run = {"score": 0, "kills": 0, "headshots": 0, "shots": 0, "hits": 0, "wave": 0,
		"time": 0.0, "won": false}


func add_score(points: int, label: String) -> void:
	run.score += points
	score_changed.emit(run.score)
	score_popup.emit(label, points)


func accuracy() -> float:
	return 0.0 if run.shots == 0 else float(run.hits) / float(run.shots)


## Stores the run if it beats the best one; returns true for a new best.
func record_run() -> bool:
	var best: bool = run.score > best_score
	if best:
		best_score = run.score
	best_wave = max(best_wave, int(run.wave))
	save_settings()
	return best


func zombie_health_mult() -> float:
	return ZOMBIE_HEALTH[difficulty]


func zombie_damage_mult() -> float:
	return ZOMBIE_DAMAGE[difficulty]


func load_settings() -> void:
	var cfg := ConfigFile.new()
	if cfg.load(SETTINGS_PATH) != OK:
		return
	mouse_sensitivity = cfg.get_value("controls", "mouse_sensitivity", mouse_sensitivity)
	fov = cfg.get_value("video", "fov", fov)
	fullscreen = cfg.get_value("video", "fullscreen", fullscreen)
	show_fps = cfg.get_value("video", "show_fps", show_fps)
	difficulty = clampi(cfg.get_value("game", "difficulty", difficulty), 0, 2)
	best_score = cfg.get_value("records", "best_score", 0)
	best_wave = cfg.get_value("records", "best_wave", 0)


func save_settings() -> void:
	if autopilot:
		return  # test runs never touch the player's saved settings
	var cfg := ConfigFile.new()
	cfg.set_value("controls", "mouse_sensitivity", mouse_sensitivity)
	cfg.set_value("video", "fov", fov)
	cfg.set_value("video", "fullscreen", fullscreen)
	cfg.set_value("video", "show_fps", show_fps)
	cfg.set_value("game", "difficulty", difficulty)
	cfg.set_value("records", "best_score", best_score)
	cfg.set_value("records", "best_wave", best_wave)
	cfg.save(SETTINGS_PATH)


func apply_settings() -> void:
	if not autopilot and DisplayServer.get_name() != "headless":
		var mode := DisplayServer.WINDOW_MODE_FULLSCREEN if fullscreen else DisplayServer.WINDOW_MODE_WINDOWED
		if DisplayServer.window_get_mode() != mode:
			DisplayServer.window_set_mode(mode)
	settings_changed.emit()


func start_game() -> void:
	new_run()
	get_tree().paused = false
	Input.mouse_mode = Input.MOUSE_MODE_CAPTURED
	get_tree().change_scene_to_file.call_deferred(LEVEL)


func goto_menu() -> void:
	get_tree().paused = false
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	get_tree().change_scene_to_file.call_deferred(MENU)


func capture(shot_name: String) -> void:
	if capture_dir == "" or DisplayServer.get_name() == "headless":
		return
	await RenderingServer.frame_post_draw
	var image := get_viewport().get_texture().get_image()
	image.save_png(capture_dir.path_join(shot_name + ".png"))
	print("CAPTURED ", shot_name)
