extends CanvasLayer
## In-game HUD: hearts, mana, gems, timer, spell slots, crosshair, toasts and the fade used
## for respawns.

const SLOTS := ["fire", "frost", "wind"]

var toast_tween: Tween

@onready var level = get_parent()
@onready var hearts: HBoxContainer = %Hearts
@onready var fade: ColorRect = %Fade


func _ready() -> void:
	var player = level.get_node("Player")
	player.hearts_changed.connect(_on_hearts)
	player.mana_changed.connect(func(m: float, mx: float) -> void:
		%Mana.max_value = mx
		%Mana.value = m)
	player.cast.connect(_on_cast)
	level.gems_changed.connect(func(n: int, total: int) -> void:
		%GemCount.text = "%d / %d" % [n, total]
		var g: Control = %GemIcon
		g.pivot_offset = g.size * 0.5
		g.scale = Vector2.ONE * 1.5
		create_tween().tween_property(g, "scale", Vector2.ONE, 0.25))
	level.spell_unlocked.connect(func(_k: String) -> void: _refresh_slots())
	level.toast.connect(show_toast)
	level.finished.connect(func() -> void: %Root.visible = false)
	Game.settings_changed.connect(func() -> void: %FPS.visible = Game.show_fps)
	%FPS.visible = Game.show_fps
	%Toast.modulate.a = 0.0
	fade.color.a = 1.0
	fade_to(0.0, 0.8)
	_refresh_slots()


func _process(_delta: float) -> void:
	%Timer.text = Game.format_time(level.time)
	if %FPS.visible:
		%FPS.text = "%d FPS" % Engine.get_frames_per_second()


func _on_hearts(current: int, maximum: int) -> void:
	for k in hearts.get_child_count():
		var h = hearts.get_child(k)
		h.visible = k < maximum
		var was: float = h.fill
		h.fill = 1.0 if k < current else 0.0
		if was > h.fill:
			h.pivot_offset = h.size * 0.5
			h.scale = Vector2.ONE * 1.4
			create_tween().tween_property(h, "scale", Vector2.ONE, 0.3)


func _on_cast(kind: String) -> void:
	var slot: Control = %Slots.get_child(SLOTS.find(kind))
	slot.pivot_offset = slot.size * 0.5
	slot.scale = Vector2.ONE * 1.08
	create_tween().tween_property(slot, "scale", Vector2.ONE, 0.15)


func _refresh_slots() -> void:
	for k in SLOTS.size():
		var slot: Control = %Slots.get_child(k)
		var on: bool = level.has_spell(SLOTS[k])
		slot.modulate = Color.WHITE if on else Color(1, 1, 1, 0.28)
		slot.get_node("VBox/Name").text = slot.get_meta("spell_name") if on else "LOCKED"


func show_toast(title: String, subtitle: String, color: Color) -> void:
	%ToastTitle.text = title
	%ToastTitle.add_theme_color_override("font_color", color)
	%ToastSub.text = subtitle
	if toast_tween:
		toast_tween.kill()
	var t: Control = %Toast
	toast_tween = create_tween()
	toast_tween.tween_property(t, "modulate:a", 1.0, 0.25)
	toast_tween.tween_interval(2.6)
	toast_tween.tween_property(t, "modulate:a", 0.0, 0.6)


func fade_to(alpha: float, time: float) -> void:
	fade.visible = true
	var tween := create_tween()
	tween.tween_property(fade, "color:a", alpha, time)
	await tween.finished
	fade.visible = alpha > 0.0
