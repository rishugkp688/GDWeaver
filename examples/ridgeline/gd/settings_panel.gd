extends PanelContainer
## Video settings, shared by the main menu and (as an instance) nowhere else yet.

signal closed


func _ready() -> void:
	var q: OptionButton = %Quality
	for name in Game.QUALITY_NAMES:
		q.add_item(name)
	q.item_selected.connect(func(i: int) -> void:
		Game.quality = i
		_changed())
	%Fullscreen.toggled.connect(func(on: bool) -> void:
		Game.fullscreen = on
		_changed())
	%ShowFps.toggled.connect(func(on: bool) -> void:
		Game.show_fps = on
		_changed())
	%Back.pressed.connect(func() -> void: closed.emit())


func open() -> void:
	visible = true
	%Quality.select(Game.quality)
	%Fullscreen.set_pressed_no_signal(Game.fullscreen)
	%ShowFps.set_pressed_no_signal(Game.show_fps)
	%Back.grab_focus()


func _changed() -> void:
	Game.apply_settings()
	Game.save_settings()


func _unhandled_input(event: InputEvent) -> void:
	if visible and event.is_action_pressed("ui_cancel"):
		closed.emit()
		get_viewport().set_input_as_handled()
