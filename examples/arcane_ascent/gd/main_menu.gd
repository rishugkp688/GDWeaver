extends Node3D
## Title screen over the sky isles: play, how to play, settings, quit.

var busy := false


func _ready() -> void:
	get_tree().paused = false
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	%Play.pressed.connect(_on_play)
	%HowTo.pressed.connect(func() -> void: _show_panel(%HowToPanel))
	%SettingsButton.pressed.connect(func() -> void: _show_panel(%Settings))
	%Quit.pressed.connect(func() -> void: get_tree().quit())
	%HowToBack.pressed.connect(func() -> void: _show_panel(null))
	%Settings.closed.connect(func() -> void: _show_panel(null))
	%Best.text = "BEST TIME  " + (Game.format_time(Game.best_time) if Game.best_time > 0.0 else "--:--.--") \
		+ "     ·     MOST GEMS  %d" % Game.best_gems
	%HowToPanel.visible = false
	%Settings.visible = false
	var fade: ColorRect = %Fade
	fade.visible = true
	fade.color.a = 1.0
	var tween := create_tween()
	tween.tween_property(fade, "color:a", 0.0, 0.9)
	tween.tween_callback(func() -> void: fade.visible = false)
	var menu: Control = %MenuColumn
	menu.modulate.a = 0.0
	var t2 := create_tween()
	t2.tween_interval(0.3)
	t2.tween_property(menu, "modulate:a", 1.0, 0.7)
	%Play.grab_focus()
	print("MAIN_MENU")
	if Game.autopilot:
		_autopilot()


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("ui_cancel") and %HowToPanel.visible:
		_show_panel(null)


func _show_panel(panel: Control) -> void:
	for p in [%HowToPanel, %Settings]:
		p.visible = false
	if panel == null:
		%Play.grab_focus()
		return
	if panel == %Settings:
		%Settings.open()
	else:
		panel.visible = true
		%HowToBack.grab_focus()
	panel.modulate.a = 0.0
	panel.create_tween().tween_property(panel, "modulate:a", 1.0, 0.2)


func _on_play() -> void:
	if busy:
		return
	busy = true
	var fade: ColorRect = %Fade
	fade.visible = true
	var tween := create_tween()
	tween.tween_property(fade, "color:a", 1.0, 0.5)
	tween.tween_callback(Game.start_game)


func _autopilot() -> void:
	await get_tree().create_timer(1.8).timeout
	await Game.capture("menu_main")
	_show_panel(%HowToPanel)
	await get_tree().create_timer(0.5).timeout
	await Game.capture("menu_howto")
	_show_panel(%Settings)
	await get_tree().create_timer(0.5).timeout
	await Game.capture("menu_settings")
	_show_panel(null)
	_on_play()
