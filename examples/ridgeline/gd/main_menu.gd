extends Node3D
## Title screen over the circuit: race setup, garage (paint), settings, controls, quit.

const Car := preload("res://scripts/car.gd")

var busy := false
var panels: Array[Control] = []

@onready var car: Car = $Showcase


func _ready() -> void:
	get_tree().paused = false
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	panels = [%RacePanel, %GaragePanel, %Settings, %ControlsPanel]
	%Race.pressed.connect(func() -> void: _show_panel(%RacePanel))
	%Garage.pressed.connect(func() -> void: _show_panel(%GaragePanel))
	%SettingsButton.pressed.connect(func() -> void: _show_panel(%Settings))
	%Controls.pressed.connect(func() -> void: _show_panel(%ControlsPanel))
	%Quit.pressed.connect(func() -> void: get_tree().quit())
	%Start.pressed.connect(_on_start)
	for b in [%RaceBack, %GarageBack, %ControlsBack]:
		b.pressed.connect(func() -> void: _show_panel(null))
	%Settings.closed.connect(func() -> void: _show_panel(null))
	# Race setup.
	var laps: OptionButton = %Laps
	for n in Game.LAP_CHOICES:
		laps.add_item("%d lap%s" % [n, "" if n == 1 else "s"])
	laps.select(maxi(Game.LAP_CHOICES.find(Game.laps), 0))
	laps.item_selected.connect(func(i: int) -> void:
		Game.laps = Game.LAP_CHOICES[i]
		Game.save_settings())
	var diff: OptionButton = %Difficulty
	for name in Game.DIFFICULTY_NAMES:
		diff.add_item(name)
	diff.select(Game.difficulty)
	diff.item_selected.connect(func(i: int) -> void:
		Game.difficulty = i
		Game.save_settings())
	# Garage: one swatch per paint.
	var swatches: Node = %Swatches
	for k in swatches.get_child_count():
		var b: Button = swatches.get_child(k)
		var info: Dictionary = Game.PAINTS[k]
		var sb := StyleBoxFlat.new()
		sb.bg_color = info.paint
		sb.set_corner_radius_all(6)
		sb.border_color = info.stripe
		sb.set_border_width_all(3)
		var hover: StyleBoxFlat = sb.duplicate()
		hover.border_color = Color.WHITE
		hover.set_border_width_all(5)
		b.add_theme_stylebox_override("normal", sb)
		b.add_theme_stylebox_override("hover", hover)
		b.add_theme_stylebox_override("pressed", hover)
		b.add_theme_stylebox_override("focus", hover)
		b.pressed.connect(_set_paint.bind(k))
	_set_paint(Game.paint)
	_records()
	for p in panels:
		p.visible = false
	var fade: ColorRect = %Fade
	fade.visible = true
	fade.color.a = 1.0
	var tween := create_tween()
	tween.tween_property(fade, "color:a", 0.0, 0.9)
	tween.tween_callback(func() -> void: fade.visible = false)
	var col: Control = %MenuColumn
	col.modulate.a = 0.0
	var t2 := create_tween()
	t2.tween_interval(0.3)
	t2.tween_property(col, "modulate:a", 1.0, 0.6)
	%Race.grab_focus()
	print("MAIN_MENU")
	if Game.autopilot:
		_autopilot()


func _records() -> void:
	var parts := []
	parts.append("BEST LAP  " + Game.format_time(Game.best_lap))
	parts.append("WINS  %d" % Game.wins)
	%Records.text = "     ·     ".join(parts)


func _set_paint(k: int) -> void:
	Game.paint = k
	var info: Dictionary = Game.paint_info()
	car.paint = info.paint
	car.stripe = info.stripe
	car.stripe_width = 0.16
	car.apply_paint()
	%PaintName.text = info.name.to_upper()
	Game.save_settings()


func _show_panel(panel: Control) -> void:
	for p in panels:
		p.visible = false
	if panel == null:
		%Race.grab_focus()
		return
	if panel == %Settings:
		%Settings.open()
	else:
		panel.visible = true
		var focus := {%RacePanel: %Start, %GaragePanel: %Swatches.get_child(Game.paint),
			%ControlsPanel: %ControlsBack}
		(focus[panel] as Control).grab_focus()
	panel.modulate.a = 0.0
	panel.create_tween().tween_property(panel, "modulate:a", 1.0, 0.2)


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("ui_cancel"):
		for p in [%RacePanel, %GaragePanel, %ControlsPanel]:
			if p.visible:
				_show_panel(null)


func _on_start() -> void:
	if busy:
		return
	busy = true
	var fade: ColorRect = %Fade
	fade.visible = true
	var tween := create_tween()
	tween.tween_property(fade, "color:a", 1.0, 0.5)
	tween.tween_callback(Game.start_race)


func _autopilot() -> void:
	await get_tree().create_timer(1.8).timeout
	await Game.capture("menu_main")
	_show_panel(%GaragePanel)
	_set_paint(4)
	await get_tree().create_timer(0.6).timeout
	await Game.capture("menu_garage")
	_show_panel(%RacePanel)
	await get_tree().create_timer(0.5).timeout
	await Game.capture("menu_race")
	_on_start()
