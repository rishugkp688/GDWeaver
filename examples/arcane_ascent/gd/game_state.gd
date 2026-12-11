extends Node
## Settings, records and scene changes (autoload "Game").

signal settings_changed

const SETTINGS_PATH := "user://settings.cfg"
const MENU := "res://scenes/main_menu.tscn"
const LEVEL := "res://scenes/level.tscn"

var mouse_sensitivity := 0.3
var invert_y := false
var fov := 70.0
var fullscreen := false
var show_fps := false
var best_time := 0.0          # seconds; 0 = never finished
var best_gems := 0

## Test hooks: `-- --autopilot` plays the level by itself, `--god` makes the mage take no
## damage (falls still respawn), `--capture=<dir>` saves screenshots at moments the game
## asks for (see capture()), `--checkpoint=N` starts at checkpoint N.
var autopilot := "--autopilot" in OS.get_cmdline_user_args()
var god_mode := "--god" in OS.get_cmdline_user_args()
var capture_dir := ""
var start_checkpoint := 0


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--capture="):
			capture_dir = arg.trim_prefix("--capture=")
			DirAccess.make_dir_recursive_absolute(capture_dir)
		elif arg.begins_with("--checkpoint="):
			start_checkpoint = int(arg.trim_prefix("--checkpoint="))
	load_settings()
	apply_settings()


## Stores a finished run; returns true if it is a new best time.
func record_run(time: float, gems: int) -> bool:
	var best := best_time <= 0.0 or time < best_time
	if best:
		best_time = time
	best_gems = max(best_gems, gems)
	save_settings()
	return best


static func format_time(t: float) -> String:
	var ms := int(t * 100.0) % 100
	var s := int(t)
	return "%d:%02d.%02d" % [s / 60, s % 60, ms]


func load_settings() -> void:
	var cfg := ConfigFile.new()
	if cfg.load(SETTINGS_PATH) != OK:
		return
	mouse_sensitivity = cfg.get_value("controls", "mouse_sensitivity", mouse_sensitivity)
	invert_y = cfg.get_value("controls", "invert_y", invert_y)
	fov = cfg.get_value("video", "fov", fov)
	fullscreen = cfg.get_value("video", "fullscreen", fullscreen)
	show_fps = cfg.get_value("video", "show_fps", show_fps)
	best_time = cfg.get_value("records", "best_time", 0.0)
	best_gems = cfg.get_value("records", "best_gems", 0)


func save_settings() -> void:
	if autopilot:
		return  # test runs never touch the player's saved settings
	var cfg := ConfigFile.new()
	cfg.set_value("controls", "mouse_sensitivity", mouse_sensitivity)
	cfg.set_value("controls", "invert_y", invert_y)
	cfg.set_value("video", "fov", fov)
	cfg.set_value("video", "fullscreen", fullscreen)
	cfg.set_value("video", "show_fps", show_fps)
	cfg.set_value("records", "best_time", best_time)
	cfg.set_value("records", "best_gems", best_gems)
	cfg.save(SETTINGS_PATH)


func apply_settings() -> void:
	if not autopilot and DisplayServer.get_name() != "headless":
		var mode := DisplayServer.WINDOW_MODE_FULLSCREEN if fullscreen else DisplayServer.WINDOW_MODE_WINDOWED
		if DisplayServer.window_get_mode() != mode:
			DisplayServer.window_set_mode(mode)
	settings_changed.emit()


func start_game() -> void:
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
