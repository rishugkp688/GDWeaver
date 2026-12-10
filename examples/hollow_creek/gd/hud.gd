extends CanvasLayer
## In-game HUD: health and stamina, ammo and weapon slots, wave and score, kill feed,
## banners, prompts, crosshair, hit markers and damage feedback.

const ACCENT := Color("#e5532d")
const GOLD := Color("#f2c14e")
const TEXT := Color("#ece6da")
const DIM := Color(1, 1, 1, 0.28)

var shown_score := 0.0
var damage_flash := 0.0
var health_ratio := 1.0
var banner_tween: Tween
var pulse := 0.0

@onready var player: Node = Game.player
@onready var director: Node = get_parent()
@onready var crosshair: Control = %Crosshair


func _ready() -> void:
	player.health_changed.connect(_on_health)
	player.stamina_changed.connect(func(r: float) -> void:
		%StaminaBar.value = r * 100.0
		%StaminaBar.modulate.a = 1.0 if r < 0.99 else 0.35)
	player.ammo_changed.connect(_on_ammo)
	player.weapon_changed.connect(_on_weapon)
	player.reload_changed.connect(_on_reload)
	player.hit_confirmed.connect(crosshair.hit)
	player.damaged.connect(_on_damaged)
	player.prompt_changed.connect(_on_prompt)
	director.wave_started.connect(_on_wave_started)
	director.intermission_tick.connect(_on_intermission)
	director.remaining_changed.connect(_on_remaining)
	director.banner.connect(show_banner)
	Game.score_popup.connect(_on_popup)
	Game.settings_changed.connect(_on_settings)
	_on_settings()
	%Banner.modulate.a = 0.0
	%PromptPanel.visible = false
	%ReloadBar.visible = false
	%WaveLabel.text = "GET READY"
	_on_health(player.health, 100.0)
	_on_weapon(player.current, String(player.weapon().name), player.unlocked)


func _process(delta: float) -> void:
	var target := float(Game.run.score)
	shown_score = move_toward(shown_score, target, delta * maxf(300.0, absf(target - shown_score) * 5.0))
	%ScoreValue.text = _thousands(int(shown_score))
	damage_flash = maxf(damage_flash - delta * 1.6, 0.0)
	pulse += delta * (3.0 + (1.0 - health_ratio) * 5.0)
	var low := 0.0
	if health_ratio < 0.4 and health_ratio > 0.0:
		low = (0.4 - health_ratio) * 1.6 * (0.75 + 0.25 * sin(pulse))
	if player.dead:
		low = 0.9
	(%DamageVignette.material as ShaderMaterial).set_shader_parameter("intensity", clampf(damage_flash + low, 0.0, 1.0))
	crosshair.spread = player.current_spread()
	crosshair.ads = player.ads
	crosshair.hidden_amount = 1.0 if (player.sprinting or player.dead or player.switch_left > 0.0) else 0.0
	crosshair.px_per_degree = get_viewport().get_visible_rect().size.y / maxf(player.camera.fov, 1.0)
	if Game.show_fps:
		%FPS.text = "%d FPS" % Engine.get_frames_per_second()


func _on_settings() -> void:
	%FPS.visible = Game.show_fps


func _on_health(current: float, maximum: float) -> void:
	health_ratio = current / maximum
	%HealthBar.value = current / maximum * 100.0
	%HealthText.text = str(int(ceil(current)))
	var fill := Color("#58c46a").lerp(Color("#e53b2d"), clampf((0.6 - health_ratio) / 0.4, 0.0, 1.0))
	(%HealthBar.get_theme_stylebox("fill") as StyleBoxFlat).bg_color = fill


func _on_ammo(mag: int, reserve: int) -> void:
	%MagLabel.text = str(mag)
	%ReserveLabel.text = "/ ∞" if reserve < 0 else "/ %d" % reserve
	var cap: int = int(player.weapon().mag)
	var low := mag <= int(ceil(cap * 0.25))
	%MagLabel.add_theme_color_override("font_color", ACCENT if low else TEXT)
	if mag == 0 and reserve == 0:
		%AmmoHint.text = "OUT OF AMMO  ·  SWITCH WEAPON"
	elif low and not player.is_reloading():
		%AmmoHint.text = "RELOAD  [R]"
	else:
		%AmmoHint.text = ""


func _on_weapon(index: int, weapon_name: String, unlocked: Array) -> void:
	%WeaponName.text = weapon_name
	for i in 3:
		var slot: Label = %Slots.get_child(i)
		if not unlocked[i]:
			slot.add_theme_color_override("font_color", Color(1, 1, 1, 0.15))
		elif i == index:
			slot.add_theme_color_override("font_color", GOLD)
		else:
			slot.add_theme_color_override("font_color", DIM)
	_on_ammo(player.mags[index], player.reserves[index])


func _on_reload(ratio: float) -> void:
	%ReloadBar.visible = ratio < 1.0
	%ReloadBar.value = ratio * 100.0
	if ratio < 1.0:
		%AmmoHint.text = "RELOADING"
	else:
		_on_ammo(player.mags[player.current], player.reserves[player.current])


func _on_damaged(from_direction: Vector3) -> void:
	damage_flash = minf(damage_flash + 0.55, 0.9)
	var local: Vector3 = player.global_basis.inverse() * from_direction
	crosshair.add_damage(atan2(local.x, -local.z))


func _on_prompt(text: String) -> void:
	%PromptPanel.visible = text != ""
	%PromptLabel.text = text


func _on_wave_started(wave: int, total: int) -> void:
	%WaveLabel.text = "WAVE %d / %d" % [wave, total]


func _on_remaining(remaining: int) -> void:
	if director.is_active():
		%WaveSub.text = "%d ZOMBIES LEFT" % remaining


func _on_intermission(seconds: int) -> void:
	%WaveSub.text = "NEXT WAVE IN %d" % seconds
	if director.wave == 0:
		%WaveLabel.text = "GET READY"
	else:
		%WaveLabel.text = "WAVE %d / %d" % [director.wave, director.total_waves()]


func show_banner(title: String, subtitle: String) -> void:
	%BannerTitle.text = title
	%BannerSub.text = subtitle
	var b: Control = %Banner
	b.pivot_offset = b.size / 2.0
	if banner_tween:
		banner_tween.kill()
	b.modulate.a = 0.0
	b.scale = Vector2(1.25, 1.25)
	banner_tween = create_tween()
	banner_tween.set_parallel()
	banner_tween.tween_property(b, "modulate:a", 1.0, 0.25)
	banner_tween.tween_property(b, "scale", Vector2.ONE, 0.35).set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)
	banner_tween.chain().tween_interval(2.4)
	banner_tween.chain().tween_property(b, "modulate:a", 0.0, 0.6)


func _on_popup(text: String, points: int) -> void:
	var label := Label.new()
	label.text = ("+%d  %s" % [points, text]) if points > 0 else text
	label.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	label.add_theme_font_size_override("font_size", 18)
	var col := TEXT
	if text == "HEADSHOT":
		col = GOLD
	elif text.ends_with("CLEARED"):
		col = Color("#7be08a")
	elif points == 0:
		col = Color("#8fd3ff")
	label.add_theme_color_override("font_color", col)
	label.add_theme_color_override("font_outline_color", Color(0, 0, 0, 0.8))
	label.add_theme_constant_override("outline_size", 4)
	%Feed.add_child(label)
	%Feed.move_child(label, 0)
	while %Feed.get_child_count() > 6:
		var old := %Feed.get_child(%Feed.get_child_count() - 1)
		%Feed.remove_child(old)
		old.queue_free()
	var tween := label.create_tween()
	tween.tween_interval(1.6)
	tween.tween_property(label, "modulate:a", 0.0, 0.5)
	tween.tween_callback(label.queue_free)


func _thousands(n: int) -> String:
	var s := str(n)
	var out := ""
	while s.length() > 3:
		out = "," + s.substr(s.length() - 3) + out
		s = s.substr(0, s.length() - 3)
	return s + out
