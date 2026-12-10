extends CanvasLayer
## Esc pauses: resume, settings, restart or quit to the menu.

@onready var root: Control = $Root
@onready var director: Node = get_parent()


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	root.visible = false
	%Settings.visible = false
	%Resume.pressed.connect(func() -> void: set_paused(false))
	%SettingsButton.pressed.connect(_open_settings)
	%Restart.pressed.connect(Game.start_game)
	%Quit.pressed.connect(Game.goto_menu)
	%Settings.closed.connect(_close_settings)
	if Game.autopilot and Game.capture_dir != "":
		_test_capture()


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("pause"):
		if director.is_over():
			return
		if %Settings.visible:
			_close_settings()
		else:
			set_paused(not get_tree().paused)
		get_viewport().set_input_as_handled()


func set_paused(paused: bool) -> void:
	get_tree().paused = paused
	root.visible = paused
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE if paused else Input.MOUSE_MODE_CAPTURED
	if paused:
		%Buttons.visible = true
		%Settings.visible = false
		%Resume.grab_focus()


func _open_settings() -> void:
	%Buttons.visible = false
	%Settings.open()


func _close_settings() -> void:
	%Settings.visible = false
	%Buttons.visible = true
	%SettingsButton.grab_focus()


func _test_capture() -> void:
	await get_tree().create_timer(7.0).timeout
	set_paused(true)
	await get_tree().create_timer(0.3).timeout
	await Game.capture("pause_menu")
	set_paused(false)
