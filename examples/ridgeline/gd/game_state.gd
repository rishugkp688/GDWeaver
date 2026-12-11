extends Node
## Settings, the chosen car and race options, records and scene changes (autoload "Game").

signal settings_changed

const SETTINGS_PATH := "user://ridgeline.cfg"
const MENU := "res://scenes/main_menu.tscn"
const RACE := "res://scenes/race.tscn"
const ENVIRONMENT := "res://world/environment.tres"

const PAINTS := [
	{"name": "Ember Red", "paint": Color("#c4161c"), "stripe": Color("#f4f1ea")},
	{"name": "Glacier White", "paint": Color("#e8e8ea"), "stripe": Color("#1d4ed8")},
	{"name": "Midnight Blue", "paint": Color("#14306e"), "stripe": Color("#f5c518")},
	{"name": "Racing Green", "paint": Color("#0f4a2c"), "stripe": Color("#e7e1cf")},
	{"name": "Solar Orange", "paint": Color("#f26a10"), "stripe": Color("#141414")},
	{"name": "Graphite", "paint": Color("#2a2d33"), "stripe": Color("#22d3ee")},
	{"name": "Sunburst Yellow", "paint": Color("#f2b705"), "stripe": Color("#151515")},
	{"name": "Violet", "paint": Color("#5b21b6"), "stripe": Color("#f0abfc")},
]
const LAP_CHOICES := [1, 2, 3, 5]
const DIFFICULTY_NAMES := ["Easy", "Normal", "Hard"]
const AI_PACE := [0.84, 0.92, 0.99]
const QUALITY_NAMES := ["Low", "Medium", "High"]

var paint := 0
var laps := 3
var difficulty := 1
var quality := 2
var fullscreen := false
var show_fps := false
var best_lap := 0.0
var best_race := 0.0
var wins := 0

## The last race's result, for the results screen.
var result := {}

## Test hooks: `-- --autopilot` lets the AI drive the player's car and clicks through the
## menus, `--laps=N` overrides the lap count, `--capture=<dir>` saves screenshots.
var autopilot := "--autopilot" in OS.get_cmdline_user_args()
var capture_dir := ""


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	load_settings()
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--capture="):
			capture_dir = arg.trim_prefix("--capture=")
			DirAccess.make_dir_recursive_absolute(capture_dir)
		elif arg.begins_with("--laps="):
			laps = clampi(int(arg.trim_prefix("--laps=")), 1, 9)
	apply_settings.call_deferred()


func paint_info(index: int = -1) -> Dictionary:
	return PAINTS[(paint if index < 0 else index) % PAINTS.size()]


func ai_pace() -> float:
	return AI_PACE[difficulty]


func load_settings() -> void:
	var cfg := ConfigFile.new()
	if cfg.load(SETTINGS_PATH) != OK:
		return
	paint = clampi(cfg.get_value("car", "paint", paint), 0, PAINTS.size() - 1)
	laps = cfg.get_value("race", "laps", laps)
	difficulty = clampi(cfg.get_value("race", "difficulty", difficulty), 0, 2)
	quality = clampi(cfg.get_value("video", "quality", quality), 0, 2)
	fullscreen = cfg.get_value("video", "fullscreen", fullscreen)
	show_fps = cfg.get_value("video", "show_fps", show_fps)
	best_lap = cfg.get_value("records", "best_lap", 0.0)
	best_race = cfg.get_value("records", "best_race", 0.0)
	wins = cfg.get_value("records", "wins", 0)


func save_settings() -> void:
	if autopilot:
		return  # test runs never touch the player's saved settings
	var cfg := ConfigFile.new()
	cfg.set_value("car", "paint", paint)
	cfg.set_value("race", "laps", laps)
	cfg.set_value("race", "difficulty", difficulty)
	cfg.set_value("video", "quality", quality)
	cfg.set_value("video", "fullscreen", fullscreen)
	cfg.set_value("video", "show_fps", show_fps)
	cfg.set_value("records", "best_lap", best_lap)
	cfg.set_value("records", "best_race", best_race)
	cfg.set_value("records", "wins", wins)
	cfg.save(SETTINGS_PATH)


## Quality presets change the shared Environment resource and the viewport.
func apply_settings() -> void:
	if not ResourceLoader.exists(ENVIRONMENT):
		return
	var env: Environment = load(ENVIRONMENT)
	env.ssao_enabled = quality >= 1
	env.ssil_enabled = quality >= 2
	env.ssr_enabled = quality >= 2
	env.volumetric_fog_enabled = quality >= 2
	env.glow_enabled = true
	var vp := get_viewport()
	vp.msaa_3d = [Viewport.MSAA_DISABLED, Viewport.MSAA_2X, Viewport.MSAA_4X][quality]
	vp.scaling_3d_scale = [0.8, 1.0, 1.0][quality]
	RenderingServer.directional_shadow_atlas_set_size([2048, 4096, 4096][quality], true)
	RenderingServer.directional_soft_shadow_filter_set_quality(
		[RenderingServer.SHADOW_QUALITY_HARD, RenderingServer.SHADOW_QUALITY_SOFT_LOW,
		RenderingServer.SHADOW_QUALITY_SOFT_HIGH][quality])
	if not autopilot and DisplayServer.get_name() != "headless":
		var mode := DisplayServer.WINDOW_MODE_FULLSCREEN if fullscreen else DisplayServer.WINDOW_MODE_WINDOWED
		if DisplayServer.window_get_mode() != mode:
			DisplayServer.window_set_mode(mode)
	settings_changed.emit()


## Records a finished race; returns {"best_lap": bool, "best_race": bool}.
func record(position: int, total: float, fastest: float) -> Dictionary:
	var out := {"best_lap": false, "best_race": false}
	if fastest > 0.0 and (best_lap == 0.0 or fastest < best_lap):
		best_lap = fastest
		out.best_lap = true
	if position == 1:
		wins += 1
		if laps == 3 and (best_race == 0.0 or total < best_race):
			best_race = total
			out.best_race = true
	save_settings()
	return out


func start_race() -> void:
	get_tree().paused = false
	get_tree().change_scene_to_file.call_deferred(RACE)


func goto_menu() -> void:
	get_tree().paused = false
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	get_tree().change_scene_to_file.call_deferred(MENU)


static func format_time(t: float) -> String:
	if t <= 0.0:
		return "--:--.---"
	var m := int(t / 60.0)
	var s := t - m * 60.0
	return "%d:%06.3f" % [m, s]


func capture(shot_name: String) -> void:
	if capture_dir == "" or DisplayServer.get_name() == "headless":
		return
	await RenderingServer.frame_post_draw
	var image := get_viewport().get_texture().get_image()
	image.save_png(capture_dir.path_join(shot_name + ".png"))
	print("CAPTURED ", shot_name)
