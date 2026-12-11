extends CanvasLayer
## The summit screen: time, gems, falls, best time; play again or go to the menu.

@onready var root: Control = $Root
@onready var level = get_parent()


func _ready() -> void:
	root.visible = false
	level.finished.connect(_show)
	%Again.pressed.connect(Game.start_game)
	%Menu.pressed.connect(Game.goto_menu)


func _show() -> void:
	await get_tree().create_timer(1.6).timeout
	var best := Game.record_run(level.time, level.gems)
	%Time.text = Game.format_time(level.time)
	%Gems.text = "%d / %d" % [level.gems, level.gems_total]
	%Falls.text = str(level.deaths)
	%Best.text = "NEW BEST TIME!" if best else "BEST  " + Game.format_time(Game.best_time)
	%Best.add_theme_color_override("font_color", Color("#ffe27a") if best else Color(1, 1, 1, 0.5))
	%Rank.text = _rank()
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	root.visible = true
	root.modulate.a = 0.0
	create_tween().tween_property(root, "modulate:a", 1.0, 0.6)
	%Again.grab_focus()
	print("VICTORY_SCREEN")
	if Game.autopilot:
		await get_tree().create_timer(1.0).timeout
		await Game.capture("victory")
		get_tree().quit()


func _rank() -> String:
	var ratio := float(level.gems) / maxf(1.0, float(level.gems_total))
	if ratio >= 1.0 and level.deaths == 0:
		return "ARCHMAGE"
	if ratio >= 0.75:
		return "SORCERER"
	if ratio >= 0.4:
		return "ADEPT"
	return "APPRENTICE"
