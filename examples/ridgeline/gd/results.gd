extends CanvasLayer
## Final standings after the player crosses the line.


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	%Again.pressed.connect(Game.start_race)
	%Menu.pressed.connect(Game.goto_menu)


func show_results(result: Dictionary) -> void:
	visible = true
	var pos: int = result.position
	%Title.text = ["", "VICTORY", "2ND PLACE", "3RD PLACE"][pos] if pos <= 3 else "%dTH PLACE" % pos
	%Title.add_theme_color_override("font_color", Color("#facc15") if pos == 1 else Color("#f8fafc"))
	var notes := []
	if result.record.best_lap:
		notes.append("NEW BEST LAP")
	if result.record.best_race:
		notes.append("NEW RECORD RACE TIME")
	%Subtitle.text = "   ·   ".join(notes) if notes.size() > 0 else "Ridgeline Circuit  ·  %d laps" % Game.laps
	var grid: GridContainer = %Table
	for row in result.rows:
		var cells := [str(row.pos), "#%d  %s" % [row.number, row.name],
			Game.format_time(row.time) if row.pos == 1 else ("+%.3f" % row.gap) + ("" if row.finished else " *"),
			Game.format_time(row.best)]
		for k in cells.size():
			var l := Label.new()
			l.text = cells[k]
			l.add_theme_font_size_override("font_size", 20)
			if row.player:
				l.add_theme_color_override("font_color", Color("#facc15"))
			if k == 1:
				l.custom_minimum_size.x = 260
			if k >= 2:
				l.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
				l.custom_minimum_size.x = 130
			grid.add_child(l)
	var panel: Control = %Panel
	panel.modulate.a = 0.0
	create_tween().tween_property(panel, "modulate:a", 1.0, 0.4)
	%Again.grab_focus()
	if Game.autopilot:
		_autopilot()


func _autopilot() -> void:
	await get_tree().create_timer(1.0).timeout
	await Game.capture("results")
	print("END_SCREEN")
	get_tree().quit()
