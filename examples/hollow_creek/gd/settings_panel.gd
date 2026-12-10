extends PanelContainer
## Settings shared by the main menu and the pause menu. Changes apply and save at once.

signal closed


func _ready() -> void:
	var diff: OptionButton = %Difficulty
	diff.clear()
	for d in Game.DIFFICULTY_NAMES:
		diff.add_item(d)
	_sync()
	%Sensitivity.value_changed.connect(func(v: float) -> void:
		Game.mouse_sensitivity = v
		_changed())
	%Fov.value_changed.connect(func(v: float) -> void:
		Game.fov = v
		_changed())
	diff.item_selected.connect(func(i: int) -> void:
		Game.difficulty = i
		_changed())
	%Fullscreen.toggled.connect(func(on: bool) -> void:
		Game.fullscreen = on
		_changed())
	%ShowFps.toggled.connect(func(on: bool) -> void:
		Game.show_fps = on
		_changed())
	%Back.pressed.connect(func() -> void: closed.emit())


func open() -> void:
	_sync()
	visible = true
	%Sensitivity.grab_focus()


func _sync() -> void:
	%Sensitivity.set_value_no_signal(Game.mouse_sensitivity)
	%Fov.set_value_no_signal(Game.fov)
	%Difficulty.select(Game.difficulty)
	%Fullscreen.set_pressed_no_signal(Game.fullscreen)
	%ShowFps.set_pressed_no_signal(Game.show_fps)
	_labels()


func _labels() -> void:
	%SensitivityValue.text = "%.2f" % Game.mouse_sensitivity
	%FovValue.text = "%d°" % int(Game.fov)


func _changed() -> void:
	_labels()
	Game.apply_settings()
	Game.save_settings()


func _unhandled_input(event: InputEvent) -> void:
	if visible and event.is_action_pressed("ui_cancel") and owner and owner.name == "MainMenu":
		closed.emit()
		get_viewport().set_input_as_handled()
