extends CanvasLayer
## End-of-match screen: win or loss, stats with a counting score, best score, retry or menu.

@onready var root: Control = $Root


func _ready() -> void:
	root.visible = false
	get_parent().game_over.connect(show_result)
	%Retry.pressed.connect(Game.start_game)
	%Menu.pressed.connect(Game.goto_menu)


func show_result(won: bool) -> void:
	var run := Game.run
	var new_best := Game.record_run()
	%Title.text = "YOU SURVIVED" if won else "YOU DIED"
	%Title.add_theme_color_override("font_color", Color("#7be08a") if won else Color("#e5532d"))
	%Subtitle.text = "The night is over. Hollow Creek is quiet again." if won else \
		"Overrun on wave %d of %d." % [max(int(run.wave), 1), get_parent().total_waves()]
	%Waves.text = "%d / %d" % [int(run.wave) if won else max(int(run.wave) - 1, 0), get_parent().total_waves()]
	%Kills.text = str(run.kills)
	%Headshots.text = str(run.headshots)
	%Accuracy.text = "%d%%" % int(round(Game.accuracy() * 100.0))
	var secs := int(run.time)
	%Time.text = "%d:%02d" % [secs / 60, secs % 60]
	%Best.text = "NEW BEST SCORE!" if new_best else "BEST  %d" % Game.best_score
	%Best.add_theme_color_override("font_color", Color("#f2c14e") if new_best else Color(1, 1, 1, 0.5))
	root.visible = true
	root.modulate.a = 0.0
	var panel: Control = %Panel
	var tween := create_tween()
	tween.tween_property(root, "modulate:a", 1.0, 0.5)
	tween.parallel().tween_method(func(v: int) -> void: %Score.text = str(v), 0, int(run.score), 1.2)
	%Retry.grab_focus()
	print("END_SCREEN won=", won)
	Game.capture("game_over")
	if Game.autopilot:
		await get_tree().create_timer(1.5).timeout
		Game.capture("game_over")
		get_tree().quit()
