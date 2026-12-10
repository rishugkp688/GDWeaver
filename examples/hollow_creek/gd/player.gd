extends CharacterBody3D
## First-person survivor: movement, sprint/stamina, three hitscan weapons with recoil,
## spread, aim-down-sights and reloads, weapon sway and bob, damage and regeneration.
## With Game.autopilot it aims at the nearest visible zombie and fights by itself.

signal health_changed(current: float, maximum: float)
signal stamina_changed(ratio: float)
signal ammo_changed(mag: int, reserve: int)
signal weapon_changed(index: int, weapon_name: String, unlocked: Array)
signal reload_changed(ratio: float)
signal fired
signal hit_confirmed(kill: bool, headshot: bool)
signal damaged(from_direction: Vector3)
signal prompt_changed(text: String)
signal died

const WALK_SPEED := 5.2
const SPRINT_SPEED := 8.4
const ADS_SPEED := 3.0
const JUMP_VELOCITY := 4.8
const ACCEL := 11.0
const AIR_ACCEL := 3.0
const MAX_HEALTH := 100.0
const REGEN_DELAY := 5.0
const REGEN_RATE := 4.0
const SHOT_MASK := 1 | 4  # world + zombies

const WEAPONS := [
	{"name": "SIDEARM", "node": "Pistol", "damage": 30.0, "pellets": 1, "rate": 0.15,
		"mag": 12, "reserve": -1, "reload": 1.1, "spread": 0.7, "auto": false, "recoil": 2.2,
		"kick": 0.06, "range": 90.0, "ads_fov": 0.8,
		"hip": Vector3(0.25, -0.24, -0.55), "ads": Vector3(0.0, -0.074, -0.4)},
	{"name": "CARBINE", "node": "Rifle", "damage": 24.0, "pellets": 1, "rate": 0.095,
		"mag": 30, "reserve": 150, "reload": 1.8, "spread": 1.3, "auto": true, "recoil": 1.0,
		"kick": 0.035, "range": 120.0, "ads_fov": 0.65,
		"hip": Vector3(0.24, -0.25, -0.52), "ads": Vector3(0.0, -0.091, -0.36)},
	{"name": "SHOTGUN", "node": "Shotgun", "damage": 15.0, "pellets": 9, "rate": 0.8,
		"mag": 6, "reserve": 24, "reload": 2.1, "spread": 5.5, "auto": false, "recoil": 6.0,
		"kick": 0.16, "range": 35.0, "ads_fov": 0.85,
		"hip": Vector3(0.26, -0.26, -0.55), "ads": Vector3(0.0, -0.06, -0.4)},
]

const BLOOD := preload("res://scenes/fx/blood.tscn")
const IMPACT := preload("res://scenes/fx/impact.tscn")
const TRACER := preload("res://scenes/fx/tracer.tscn")

var health := MAX_HEALTH
var stamina := 1.0
var dead := false
var current := 0
var unlocked := [true, true, false]
var mags := [12, 30, 6]
var reserves := [-1, 90, 12]
var cooldown := 0.0
var reload_left := 0.0
var switch_left := 0.0
var ads := 0.0
var sprinting := false
var since_damage := 99.0
var recoil_pitch := 0.0
var recoil_yaw := 0.0
var kick := 0.0
var bob_time := 0.0
var sway := Vector2.ZERO
var shake := 0.0
var bloom := 0.0  # extra spread from sustained fire, decays
var trigger_released := true
var last_prompt := ""
var gravity: float = ProjectSettings.get_setting("physics/3d/default_gravity")
var ai_target: Node3D = null
var ai_retarget := 0.0

@onready var head: Node3D = $Head
@onready var camera: Camera3D = $Head/Camera
@onready var hands: Node3D = $Head/Camera/Hands
@onready var muzzle_light: OmniLight3D = $Head/Camera/MuzzleLight
@onready var interact_ray: RayCast3D = $Head/Camera/Interact


func _ready() -> void:
	Game.player = self
	add_to_group("player")
	camera.fov = Game.fov
	Game.settings_changed.connect(func() -> void: camera.fov = Game.fov)
	for i in WEAPONS.size():
		mags[i] = WEAPONS[i].mag
	_show_weapon(0)
	health_changed.emit(health, MAX_HEALTH)


func weapon() -> Dictionary:
	return WEAPONS[current]


func is_reloading() -> bool:
	return reload_left > 0.0


## Spread in degrees right now: used by shooting and by the HUD crosshair.
func current_spread() -> float:
	var w := weapon()
	var moving := Vector2(velocity.x, velocity.z).length() / WALK_SPEED
	var s: float = w.spread * (1.0 + moving * 0.8 + (0.0 if is_on_floor() else 1.5)) + bloom
	return s * lerpf(1.0, 0.3, ads)


func _unhandled_input(event: InputEvent) -> void:
	if dead or Game.autopilot:
		return
	if event is InputEventMouseMotion and Input.mouse_mode == Input.MOUSE_MODE_CAPTURED:
		var sens := Game.mouse_sensitivity * 0.005 * lerpf(1.0, 0.6, ads)
		rotate_y(-event.relative.x * sens)
		head.rotation.x = clampf(head.rotation.x - event.relative.y * sens, -1.5, 1.5)
		sway += Vector2(event.relative.x, event.relative.y) * 0.0006
	elif event.is_action_pressed("weapon_1"):
		switch_to(0)
	elif event.is_action_pressed("weapon_2"):
		switch_to(1)
	elif event.is_action_pressed("weapon_3"):
		switch_to(2)
	elif event.is_action_pressed("next_weapon"):
		_cycle(1)
	elif event.is_action_pressed("prev_weapon"):
		_cycle(-1)
	elif event.is_action_pressed("reload"):
		start_reload()
	elif event.is_action_pressed("interact"):
		_interact()


func _physics_process(delta: float) -> void:
	if dead:
		velocity.x = move_toward(velocity.x, 0.0, delta * 20.0)
		velocity.z = move_toward(velocity.z, 0.0, delta * 20.0)
		velocity.y -= gravity * delta
		move_and_slide()
		return
	cooldown -= delta
	since_damage += delta
	bloom = move_toward(bloom, 0.0, delta * 6.0)
	if since_damage > REGEN_DELAY and health < MAX_HEALTH:
		health = minf(health + REGEN_RATE * delta, MAX_HEALTH)
		health_changed.emit(health, MAX_HEALTH)

	var input := Vector2.ZERO
	var want_fire := false
	var want_ads := false
	var want_jump := false
	var want_sprint := false
	if Game.autopilot:
		var ai := _autopilot(delta)
		input = ai.move
		want_fire = ai.fire
		want_ads = ai.ads
	else:
		input = Input.get_vector("move_left", "move_right", "move_forward", "move_back")
		want_fire = Input.is_action_pressed("fire") if weapon().auto else Input.is_action_pressed("fire") and trigger_released
		trigger_released = not Input.is_action_pressed("fire")
		want_ads = Input.is_action_pressed("aim")
		want_jump = Input.is_action_just_pressed("jump")
		want_sprint = Input.is_action_pressed("sprint")

	# Sprint only forward-ish, not while aiming or shooting, and only with stamina.
	sprinting = want_sprint and input.y < -0.3 and not want_ads and stamina > 0.05 and is_on_floor() and not want_fire
	if sprinting:
		stamina = maxf(stamina - delta * 0.22, 0.0)
	else:
		stamina = minf(stamina + delta * 0.16, 1.0)
	stamina_changed.emit(stamina)

	ads = move_toward(ads, 1.0 if want_ads and switch_left <= 0.0 else 0.0, delta * 7.0)
	var speed := SPRINT_SPEED if sprinting else lerpf(WALK_SPEED, ADS_SPEED, ads)
	var direction := (transform.basis * Vector3(input.x, 0.0, input.y))
	direction.y = 0.0
	direction = direction.normalized() * minf(input.length(), 1.0)
	var accel := ACCEL if is_on_floor() else AIR_ACCEL
	velocity.x = lerpf(velocity.x, direction.x * speed, minf(accel * delta, 1.0))
	velocity.z = lerpf(velocity.z, direction.z * speed, minf(accel * delta, 1.0))
	if is_on_floor():
		if want_jump:
			velocity.y = JUMP_VELOCITY
	else:
		velocity.y -= gravity * delta
	move_and_slide()

	# Reloading and switching.
	if switch_left > 0.0:
		switch_left -= delta
	if reload_left > 0.0:
		reload_left -= delta
		reload_changed.emit(1.0 - reload_left / float(weapon().reload))
		if reload_left <= 0.0:
			_finish_reload()
	if want_fire and not sprinting:
		try_fire()

	_update_view(delta, direction.length())
	_update_prompt()


func try_fire() -> void:
	if cooldown > 0.0 or switch_left > 0.0 or reload_left > 0.0:
		return
	if mags[current] <= 0:
		start_reload()
		return
	_shoot()


func _shoot() -> void:
	var w := weapon()
	mags[current] -= 1
	cooldown = w.rate
	Game.run.shots += 1
	var space := get_world_3d().direct_space_state
	var origin := camera.global_position
	var forward := -camera.global_basis.z
	var spread := deg_to_rad(current_spread())
	var muzzle: Node3D = hands.get_node(String(w.node) + "/Muzzle")
	var any_hit := false
	var any_kill := false
	var any_head := false
	for i in int(w.pellets):
		var dir := _cone(forward, spread)
		var query := PhysicsRayQueryParameters3D.create(origin, origin + dir * float(w.range), SHOT_MASK, [get_rid()])
		var hit := space.intersect_ray(query)
		var end := origin + dir * float(w.range)
		if not hit.is_empty():
			end = hit.position
			var collider: Object = hit.collider
			if collider.has_method("take_hit"):
				var owner_id: int = collider.shape_find_owner(hit.shape)
				var shape_node: Node = collider.shape_owner_get_owner(owner_id)
				var headshot := shape_node != null and shape_node.name == "HeadShape"
				var dmg: float = w.damage * (2.2 if headshot else 1.0)
				var killed: bool = collider.take_hit(dmg, hit.position, dir, headshot)
				any_hit = true
				any_kill = any_kill or killed
				any_head = any_head or headshot
				_spawn_fx(BLOOD, hit.position, hit.normal)
			else:
				_spawn_fx(IMPACT, hit.position, hit.normal)
		if i < 3:
			var tracer := TRACER.instantiate()
			get_tree().current_scene.add_child(tracer)
			tracer.setup(muzzle.global_position, end)
	if any_hit:
		Game.run.hits += 1
		hit_confirmed.emit(any_kill, any_head)
	# Feedback: recoil, kick, flash, bloom.
	recoil_pitch += deg_to_rad(float(w.recoil) * randf_range(0.8, 1.2) * lerpf(1.0, 0.6, ads))
	recoil_yaw += deg_to_rad(randf_range(-0.5, 0.5) * float(w.recoil) * 0.4)
	kick = float(w.kick)
	bloom = minf(bloom + float(w.spread) * 0.35, 4.0)
	shake = maxf(shake, float(w.recoil) * 0.006)
	var flash: Node3D = hands.get_node(String(w.node) + "/Flash")
	flash.visible = true
	flash.rotation.z = randf() * TAU
	muzzle_light.global_position = muzzle.global_position
	muzzle_light.visible = true
	get_tree().create_timer(0.05).timeout.connect(func() -> void:
		flash.visible = false
		muzzle_light.visible = false)
	ammo_changed.emit(mags[current], reserves[current])
	fired.emit()
	if mags[current] == 0 and reserves[current] != 0:
		get_tree().create_timer(0.25).timeout.connect(start_reload)


func _cone(forward: Vector3, angle: float) -> Vector3:
	if angle <= 0.0:
		return forward
	var side := forward.cross(Vector3.UP)
	if side.length() < 0.01:
		side = Vector3.RIGHT
	side = side.normalized()
	var up := side.cross(forward).normalized()
	var r := sqrt(randf()) * tan(angle)
	var a := randf() * TAU
	return (forward + side * cos(a) * r + up * sin(a) * r).normalized()


func _spawn_fx(scene: PackedScene, at: Vector3, normal: Vector3) -> void:
	var fx: Node3D = scene.instantiate()
	get_tree().current_scene.add_child(fx)
	fx.global_position = at
	if normal.length() > 0.1 and absf(normal.dot(Vector3.UP)) < 0.99:
		fx.look_at(at + normal, Vector3.UP)
	elif normal.length() > 0.1:
		fx.look_at(at + normal, Vector3.FORWARD)


func start_reload() -> void:
	var w := weapon()
	if reload_left > 0.0 or switch_left > 0.0 or mags[current] >= int(w.mag) or reserves[current] == 0 or dead:
		return
	reload_left = float(w.reload)
	reload_changed.emit(0.0)


func _finish_reload() -> void:
	reload_left = 0.0
	var w := weapon()
	var need: int = int(w.mag) - mags[current]
	if reserves[current] < 0:
		mags[current] = int(w.mag)
	else:
		var take: int = mini(need, reserves[current])
		mags[current] += take
		reserves[current] -= take
	reload_changed.emit(1.0)
	ammo_changed.emit(mags[current], reserves[current])


func switch_to(index: int) -> void:
	if index == current or not unlocked[index] or dead:
		return
	reload_left = 0.0
	reload_changed.emit(1.0)
	current = index
	switch_left = 0.35
	_show_weapon(index)


func _cycle(step: int) -> void:
	var i := current
	for _n in WEAPONS.size():
		i = posmod(i + step, WEAPONS.size())
		if unlocked[i]:
			switch_to(i)
			return


func _show_weapon(index: int) -> void:
	for i in WEAPONS.size():
		hands.get_node(String(WEAPONS[i].node)).visible = i == index
	hands.position = Vector3(0.0, -0.35, 0.0)  # raised by _update_view: a quick draw animation
	weapon_changed.emit(index, String(WEAPONS[index].name), unlocked)
	ammo_changed.emit(mags[index], reserves[index])


func unlock(index: int) -> void:
	unlocked[index] = true
	if reserves[index] >= 0:
		reserves[index] = maxi(reserves[index], int(WEAPONS[index].mag) * 3)
	switch_to(index)
	weapon_changed.emit(current, String(weapon().name), unlocked)


## Ammo pack: a magazine and a half for every unlocked weapon with limited reserve.
func add_ammo_pack() -> bool:
	var took := false
	for i in WEAPONS.size():
		if unlocked[i] and reserves[i] >= 0:
			reserves[i] += int(ceil(float(WEAPONS[i].mag) * 1.5))
			took = true
	ammo_changed.emit(mags[current], reserves[current])
	return took


func resupply() -> void:
	for i in WEAPONS.size():
		mags[i] = int(WEAPONS[i].mag)
		if reserves[i] >= 0:
			reserves[i] = maxi(reserves[i], int(WEAPONS[i].mag) * 5)
	ammo_changed.emit(mags[current], reserves[current])


func heal(amount: float) -> bool:
	if health >= MAX_HEALTH:
		return false
	health = minf(health + amount, MAX_HEALTH)
	health_changed.emit(health, MAX_HEALTH)
	return true


func take_damage(amount: float, from_position: Vector3) -> void:
	if dead:
		return
	if Game.god_mode:
		amount = 0.0
	health = maxf(health - amount, 0.0)
	since_damage = 0.0
	shake = maxf(shake, 0.12)
	recoil_pitch += deg_to_rad(randf_range(-2.0, 2.0))
	health_changed.emit(health, MAX_HEALTH)
	damaged.emit(from_position - global_position)
	print("PLAYER_HIT health=", int(health))
	if health <= 0.0:
		_die()


func _die() -> void:
	dead = true
	reload_left = 0.0
	hands.visible = false
	prompt_changed.emit("")
	var tween := create_tween().set_parallel()
	tween.tween_property(head, "position:y", 0.35, 0.9).set_trans(Tween.TRANS_BOUNCE).set_ease(Tween.EASE_OUT)
	tween.tween_property(head, "rotation:z", 0.6, 0.9)
	died.emit()


func _update_view(delta: float, move_amount: float) -> void:
	var w := weapon()
	# Recoil recovers smoothly.
	recoil_pitch = lerpf(recoil_pitch, 0.0, minf(delta * 9.0, 1.0))
	recoil_yaw = lerpf(recoil_yaw, 0.0, minf(delta * 9.0, 1.0))
	kick = lerpf(kick, 0.0, minf(delta * 14.0, 1.0))
	camera.rotation = Vector3(recoil_pitch, recoil_yaw, 0.0)
	shake = maxf(shake - delta * 0.6, 0.0)
	camera.h_offset = randf_range(-1.0, 1.0) * shake
	camera.v_offset = randf_range(-1.0, 1.0) * shake
	var target_fov: float = Game.fov * lerpf(1.0, float(w.ads_fov), ads) * (1.06 if sprinting else 1.0)
	camera.fov = lerpf(camera.fov, target_fov, minf(delta * 12.0, 1.0))

	# Weapon placement: hip/ADS blend, bob, sway, kick, reload dip, sprint tilt.
	var speed_ratio := clampf(Vector2(velocity.x, velocity.z).length() / WALK_SPEED, 0.0, 1.6)
	if is_on_floor():
		bob_time += delta * (7.0 + speed_ratio * 4.0) * minf(move_amount + 0.05, 1.0)
	var bob := Vector3(cos(bob_time * 0.5) * 0.012, absf(sin(bob_time * 0.5)) * 0.014, 0.0) * speed_ratio * lerpf(1.0, 0.15, ads)
	sway = sway.lerp(Vector2.ZERO, minf(delta * 8.0, 1.0))
	var target: Vector3 = (w.hip as Vector3).lerp(w.ads, ads) + bob
	target += Vector3(-sway.x, sway.y, 0.0) * lerpf(1.0, 0.3, ads)
	target.z += kick
	var tilt := Vector3.ZERO
	if reload_left > 0.0:
		var p := 1.0 - reload_left / float(w.reload)
		var dip := sin(p * PI)
		target.y -= dip * 0.12
		tilt = Vector3(-dip * 0.5, 0.0, dip * 0.6)
	if sprinting:
		target += Vector3(-0.05, -0.06, 0.04)
		tilt += Vector3(-0.25, 0.5, 0.15)
	var model: Node3D = hands.get_node(String(w.node))
	model.position = model.position.lerp(target, minf(delta * 16.0, 1.0))
	model.rotation = model.rotation.lerp(tilt + Vector3(kick * 2.0, -sway.x * 2.0, 0.0), minf(delta * 12.0, 1.0))
	hands.position = hands.position.lerp(Vector3.ZERO, minf(delta * 10.0, 1.0))
	# Gentle head bob for the camera itself.
	head.position.y = 1.62 + sin(bob_time) * 0.025 * speed_ratio * (0.0 if dead else 1.0)


func _update_prompt() -> void:
	var text := ""
	if interact_ray.is_colliding():
		var c := interact_ray.get_collider()
		if c and c.has_method("get_prompt"):
			text = c.get_prompt()
	if text != last_prompt:
		last_prompt = text
		prompt_changed.emit(text)


func _interact() -> void:
	if interact_ray.is_colliding():
		var c := interact_ray.get_collider()
		if c and c.has_method("interact"):
			c.interact(self)


# --- autopilot (test hook) ---------------------------------------------------------------

func _autopilot(delta: float) -> Dictionary:
	var out := {"move": Vector2.ZERO, "fire": false, "ads": false}
	ai_retarget -= delta
	if ai_retarget <= 0.0 or not is_instance_valid(ai_target) or ai_target.get("dead"):
		ai_target = _visible_zombie()
		ai_retarget = 0.3
	# Use the best weapon that has ammo.
	for i in [2, 1, 0]:
		if unlocked[i] and (mags[i] > 0 or reserves[i] != 0):
			if i != current and switch_left <= 0.0 and reload_left <= 0.0:
				if i != 2 or (ai_target and global_position.distance_to(ai_target.global_position) < 9.0):
					switch_to(i)
			break
	var home := Vector3(0, global_position.y, 2.5)
	if ai_target and is_instance_valid(ai_target):
		var aim_at: Vector3 = ai_target.global_position + Vector3.UP * 1.25
		var to := aim_at - camera.global_position
		var yaw := atan2(-to.x, -to.z)
		var pitch := atan2(to.y, Vector2(to.x, to.z).length())
		rotation.y = lerp_angle(rotation.y, yaw, minf(delta * 10.0, 1.0))
		head.rotation.x = lerpf(head.rotation.x, pitch, minf(delta * 10.0, 1.0))
		var facing := -camera.global_basis.z
		out.fire = facing.angle_to(to.normalized()) < deg_to_rad(4.0)
		var dist := global_position.distance_to(ai_target.global_position)
		out.ads = dist > 12.0 and current != 2
		if dist < 4.0:  # back away from close zombies
			out.move = Vector2(0, 1)
	else:
		if mags[current] < int(weapon().mag):
			start_reload()
		var crate := get_tree().get_first_node_in_group("supply_crate") as Node3D
		if crate and crate.call("available"):
			home = crate.global_position + Vector3(0, 0, 2.0)
			if global_position.distance_to(home) < 1.5:
				crate.interact(self)
	var to_home := home - global_position
	to_home.y = 0.0
	if out.move == Vector2.ZERO and to_home.length() > 1.0:
		var local := transform.basis.inverse() * to_home.normalized()
		out.move = Vector2(local.x, local.z)
	return out


func _visible_zombie() -> Node3D:
	var best: Node3D = null
	var best_d := 60.0
	var space := get_world_3d().direct_space_state
	for z in get_tree().get_nodes_in_group("zombies"):
		var zombie := z as Node3D
		if zombie.get("dead") or zombie.get("rising"):
			continue
		var d := zombie.global_position.distance_to(global_position)
		if d >= best_d:
			continue
		var q := PhysicsRayQueryParameters3D.create(camera.global_position, zombie.global_position + Vector3.UP * 1.2, SHOT_MASK, [get_rid()])
		var hit := space.intersect_ray(q)
		if not hit.is_empty() and hit.collider == zombie:
			best = zombie
			best_d = d
	return best
