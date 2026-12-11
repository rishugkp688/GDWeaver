extends CanvasLayer
## Pause: resume, restart, change the camera hint, quit to the menu.

signal restart_requested


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	visible = false
	%Resume.pressed.connect(close)
	%Restart.pressed.connect(func() -> void: restart_requested.emit())
	%Quit.pressed.connect(Game.goto_menu)


func open() -> void:
	visible = true
	get_tree().paused = true
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	%Resume.grab_focus()


func close() -> void:
	visible = false
	get_tree().paused = false


func _unhandled_input(event: InputEvent) -> void:
	if visible and event.is_action_pressed("pause"):
		close()
		get_viewport().set_input_as_handled()
