extends CanvasLayer
## Race HUD: position, lap, timing, standings, minimap, speedometer, start lights and messages.

const Car := preload("res://scripts/car.gd")

var race = null
var flash_time := 0.0
var lap_note_time := 0.0
var rows: Array[Control] = []


func setup(r) -> void:
	race = r
	%Minimap.setup(r)
	for k in r.cars.size():
		var row: HBoxContainer = %Standings.get_child(k)
		rows.append(row)
	%Message.modulate.a = 0.0
	%LapNote.modulate.a = 0.0
	%WrongWay.visible = false
	%FPS.visible = Game.show_fps
	set_lights(0, false)


func set_lights(lit: int, go: bool) -> void:
	%Lights.visible = lit > 0 or go
	for k in %Lights.get_child_count():
		var lamp: Panel = %Lights.get_child(k)
		var on := go or k < lit
		var col := Color("#22c55e") if go else Color("#ef4444")
		lamp.self_modulate = col if on else Color(0.18, 0.18, 0.2)


func flash(text: String, color: Color) -> void:
	%Message.text = text
	%Message.add_theme_color_override("font_color", color)
	%Message.modulate.a = 1.0
	%Message.scale = Vector2(1.25, 1.25)
	flash_time = 1.6
	var t := create_tween()
	t.tween_property(%Message, "scale", Vector2.ONE, 0.25).set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)


func lap_done(lap: int, lap_time: float, total: int) -> void:
	var p: Car = race.player
	var best: bool = p.best_lap == lap_time
	%LapNote.text = "LAP %d   %s%s" % [lap, Game.format_time(lap_time), "   ·   BEST" if best else ""]
	%LapNote.modulate.a = 1.0
	lap_note_time = 3.0
	if lap == total - 1:
		flash("FINAL LAP", Color("#facc15"))


func _process(delta: float) -> void:
	if race == null or race.player == null:
		return
	var p: Car = race.player
	%Speedo.set_values(absf(p.speed) * 3.6, p.rpm, p.gear)
	%Position.text = "%d" % p.position_in_race
	%PositionOf.text = "/%d" % race.cars.size()
	var lap := clampi(p.crossings, 1, race.total_laps)
	%Lap.text = "%d/%d" % [lap, race.total_laps]
	var current := 0.0
	if race.state >= 2 and not p.finished:
		current = race.race_time - p.last_cross
	%Time.text = Game.format_time(race.race_time) if race.state >= 2 else "0:00.000"
	%Current.text = Game.format_time(current)
	%Best.text = Game.format_time(p.best_lap)
	var last: float = p.lap_times[-1] if p.lap_times.size() > 0 else 0.0
	%Last.text = Game.format_time(last)
	for k in race.order.size():
		var car: Car = race.order[k]
		var row: HBoxContainer = rows[k]
		(row.get_child(0) as Label).text = str(k + 1)
		(row.get_child(1) as ColorRect).color = car.paint
		var name_label := row.get_child(2) as Label
		name_label.text = car.driver_name.to_upper()
		var you: bool = car == p
		name_label.add_theme_color_override("font_color", Color("#facc15") if you else Color(1, 1, 1, 0.85))
	%WrongWay.visible = p.wrong_way and race.state == 2 and not p.finished
	if flash_time > 0.0:
		flash_time -= delta
		if flash_time < 0.5:
			%Message.modulate.a = maxf(flash_time / 0.5, 0.0)
	if lap_note_time > 0.0:
		lap_note_time -= delta
		if lap_note_time < 0.6:
			%LapNote.modulate.a = maxf(lap_note_time / 0.6, 0.0)
	if %FPS.visible:
		%FPS.text = "%d FPS" % Engine.get_frames_per_second()
	if race.state == 1:
		%Hint.text = "GET READY"
	elif race.state == 0:
		%Hint.text = "RIDGELINE CIRCUIT  ·  %d LAPS" % race.total_laps
	else:
		%Hint.text = ""
