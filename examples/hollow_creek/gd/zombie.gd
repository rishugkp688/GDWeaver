extends CharacterBody3D
## A zombie: rises out of the ground, chases the player along the navmesh, keeps its
## distance from other zombies, winds up a swipe when close, flashes and staggers when
## shot, and falls over when killed (a headshot kill also knocks its head off).
## In `demo` mode (main menu) it just shambles around its starting point.

signal died(zombie: Node3D, headshot: bool)

@export_enum("walker", "runner", "brute") var kind := "walker"
@export var max_health := 60.0
@export var speed := 2.2
@export var damage := 12.0
@export var attack_range := 1.6
@export var attack_windup := 0.45
@export var attack_cooldown := 1.0
@export var score_value := 100
@export var anim_rate := 1.0
@export var demo := false

const LEAN := -0.22  # forward hunch of the torso (also authored in the scene)
const SHIRTS := [Color("#5b6b3a"), Color("#6b3a3a"), Color("#3a4f6b"), Color("#6b5a3a"),
	Color("#4a4a4a"), Color("#7a6e5a"), Color("#3f5a52")]
const SKINS := [Color("#9fb38a"), Color("#8fa77e"), Color("#a8b090"), Color("#94a089")]

var health := 60.0
var dead := false
var rising := true
var attacking := false
var attack_timer := 0.0
var repath := 0.0
var stagger := 0.0
var anim_t := 0.0
var gravity: float = ProjectSettings.get_setting("physics/3d/default_gravity")
var wander_target := Vector3.ZERO
var home := Vector3.ZERO
var stuck_check := 1.0
var stuck_time := 0.0
var last_pos := Vector3.ZERO
var sidestep := Vector3.ZERO
var sidestep_time := 0.0

@onready var model: Node3D = $Model
@onready var leg_l: Node3D = $Model/Hips/LegL
@onready var leg_r: Node3D = $Model/Hips/LegR
@onready var torso: Node3D = $Model/Hips/Torso
@onready var arm_l: Node3D = $Model/Hips/Torso/ArmL
@onready var arm_r: Node3D = $Model/Hips/Torso/ArmR
@onready var head: Node3D = $Model/Hips/Torso/Head
@onready var agent: NavigationAgent3D = $Agent


func _ready() -> void:
	add_to_group("zombies")
	health = max_health * (1.0 if demo else Game.zombie_health_mult())
	anim_t = randf() * 10.0
	home = global_position
	wander_target = home
	# Per-instance colours: no unique materials needed.
	var shirt: Color = SHIRTS.pick_random()
	var skin: Color = SKINS.pick_random()
	for mesh in find_children("*", "MeshInstance3D", true, false):
		var part := String(mesh.name)
		if part.begins_with("Shirt"):
			mesh.set_instance_shader_parameter("tint", shirt * 1.6 if kind != "brute" else Color(0.55, 0.55, 0.6))
		elif part.begins_with("Skin"):
			mesh.set_instance_shader_parameter("tint", skin * 1.15)
	if demo:
		rising = false
		return
	# Rise out of the ground.
	collision_layer = 0
	model.position.y = -1.9
	model.rotation.x = -0.4
	var dirt := preload("res://scenes/fx/dirt.tscn").instantiate()
	add_child(dirt)
	var tween := create_tween().set_parallel()
	tween.tween_property(model, "position:y", 0.0, 1.1).set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)
	tween.tween_property(model, "rotation:x", 0.0, 1.1)
	tween.chain().tween_callback(func() -> void:
		rising = false
		collision_layer = 4)


func _physics_process(delta: float) -> void:
	if dead or rising:
		return
	anim_t += delta * anim_rate
	attack_timer -= delta
	stagger = maxf(stagger - delta, 0.0)
	var dir := Vector3.ZERO
	var player := Game.player
	if demo or player == null or player.get("dead"):
		dir = _wander()
	elif not attacking:
		var to_player := player.global_position - global_position
		to_player.y = 0.0
		var dist := to_player.length()
		if dist <= attack_range and attack_timer <= 0.0:
			_attack(player)
		elif dist > attack_range * 0.75:
			dir = _chase_direction(player, to_player, dist, delta)
			dir = _unstick(dir, dist, delta)
		_face(to_player if dist < 4.0 else dir, delta)
	else:
		var to_player := player.global_position - global_position
		to_player.y = 0.0
		_face(to_player, delta)
	if dir != Vector3.ZERO and not attacking:
		_face(dir, delta)
	dir += _separation() * 0.8
	var move_speed := speed * (0.25 if stagger > 0.0 else 1.0) * (0.0 if attacking else 1.0)
	if demo:
		move_speed *= 0.45
	var target_vel := dir.limit_length(1.0) * move_speed
	velocity.x = lerpf(velocity.x, target_vel.x, minf(delta * 6.0, 1.0))
	velocity.z = lerpf(velocity.z, target_vel.z, minf(delta * 6.0, 1.0))
	if not is_on_floor():
		velocity.y -= gravity * delta
	else:
		velocity.y = -0.1
	move_and_slide()
	_animate(Vector2(velocity.x, velocity.z).length())


func _chase_direction(player: Node3D, to_player: Vector3, dist: float, delta: float) -> Vector3:
	repath -= delta
	if repath <= 0.0:
		agent.target_position = player.global_position
		repath = 0.2 + randf() * 0.15
	if dist < 3.0:
		return to_player.normalized()
	var next := agent.get_next_path_position()
	var d := next - global_position
	d.y = 0.0
	if d.length() < 0.05:
		return to_player.normalized()
	return d.normalized()


## Zombies that stop making progress first sidestep, and if they stay stuck where the
## player cannot see them, climb out at another spawn point: a wave can never stall.
func _unstick(dir: Vector3, dist: float, delta: float) -> Vector3:
	if sidestep_time > 0.0:
		sidestep_time -= delta
		return sidestep
	stuck_check -= delta
	if stuck_check > 0.0:
		return dir
	stuck_check = 1.0
	var moved := global_position.distance_to(last_pos)
	last_pos = global_position
	stuck_time = stuck_time + 1.0 if moved < 0.4 and stagger <= 0.0 else 0.0
	if stuck_time >= 8.0:
		_relocate()
	elif stuck_time >= 2.0:
		var side := dir.cross(Vector3.UP).normalized() * (1.0 if randf() < 0.5 else -1.0)
		sidestep = (side - dir * 0.5).normalized()
		sidestep_time = 0.8
		return sidestep
	return dir


func _relocate() -> void:
	var camera := get_viewport().get_camera_3d()
	if camera and camera.is_position_in_frustum(global_position + Vector3.UP) \
			and camera.global_position.distance_to(global_position) < 40.0:
		return  # never teleport in plain view
	var points := get_tree().get_nodes_in_group("spawn_points")
	points.sort_custom(func(a: Node3D, b: Node3D) -> bool:
		return a.global_position.distance_to(Game.player.global_position) < b.global_position.distance_to(Game.player.global_position))
	for p in points:
		if p.global_position.distance_to(Game.player.global_position) > 14.0:
			print("ZOMBIE_UNSTUCK ", name)
			global_position = p.global_position + Vector3(0, 0.05, 0)
			velocity = Vector3.ZERO
			stuck_time = 0.0
			return


func _wander() -> Vector3:
	var d := wander_target - global_position
	d.y = 0.0
	if d.length() < 0.6:
		wander_target = home + Vector3(randf_range(-4, 4), 0, randf_range(-4, 4))
	return d.normalized()


func _separation() -> Vector3:
	var push := Vector3.ZERO
	for other in get_tree().get_nodes_in_group("zombies"):
		if other == self or other.dead:
			continue
		var d: Vector3 = global_position - other.global_position
		d.y = 0.0
		var l := d.length()
		if l < 1.1 and l > 0.001:
			push += d / l * (1.1 - l)
	return push


func _face(direction: Vector3, delta: float) -> void:
	if Vector2(direction.x, direction.z).length() < 0.01:
		return
	rotation.y = lerp_angle(rotation.y, atan2(-direction.x, -direction.z), minf(delta * 7.0, 1.0))


func _animate(ground_speed: float) -> void:
	if attacking:
		return
	var stride := clampf(ground_speed / maxf(speed, 0.1), 0.15, 1.2)
	var t := anim_t * (4.0 + speed * 1.4)
	leg_l.rotation.x = sin(t) * 0.6 * stride
	leg_r.rotation.x = -sin(t) * 0.6 * stride
	arm_l.rotation.x = 1.35 + sin(t * 0.5 + 0.4) * 0.12
	arm_r.rotation.x = 1.25 + sin(t * 0.5 + 2.0) * 0.12
	torso.rotation.z = sin(t) * 0.07
	torso.position.y = absf(cos(t)) * 0.04
	head.rotation.z = sin(anim_t * 1.3) * 0.25
	head.rotation.x = 0.15 + sin(anim_t * 0.9) * 0.1


func _attack(player: Node3D) -> void:
	attacking = true
	var tween := create_tween()
	tween.set_parallel()
	tween.tween_property(arm_l, "rotation:x", 2.6, attack_windup).set_ease(Tween.EASE_OUT)
	tween.tween_property(arm_r, "rotation:x", 2.6, attack_windup).set_ease(Tween.EASE_OUT)
	tween.tween_property(torso, "rotation:x", 0.25, attack_windup)
	tween.chain().tween_callback(_strike.bind(player))
	tween.set_parallel()
	tween.tween_property(arm_l, "rotation:x", 0.9, 0.12)
	tween.tween_property(arm_r, "rotation:x", 0.9, 0.12)
	tween.tween_property(torso, "rotation:x", -0.3, 0.12)
	tween.chain().tween_interval(0.25)
	tween.chain().tween_callback(func() -> void:
		torso.rotation.x = LEAN
		attacking = false)


func _strike(player: Node3D) -> void:
	if dead or not is_instance_valid(player):
		return
	attack_timer = attack_cooldown
	var to := player.global_position - global_position
	to.y = 0.0
	var facing := -global_basis.z
	if to.length() <= attack_range + 0.5 and facing.dot(to.normalized()) > 0.3:
		player.take_damage(damage * Game.zombie_damage_mult(), global_position)


## Called by the player's weapons. Returns true when this hit killed the zombie.
func take_hit(amount: float, at: Vector3, direction: Vector3, headshot: bool) -> bool:
	if dead:
		return false
	health -= amount
	stagger = 0.12 if kind != "brute" else 0.05
	velocity += Vector3(direction.x, 0, direction.z).normalized() * (2.5 if kind != "brute" else 0.8)
	_flash()
	if health <= 0.0:
		_die(direction, headshot)
		return true
	return false


func _flash() -> void:
	var tween := create_tween()
	tween.tween_method(_set_flash, 0.85, 0.0, 0.15)


func _set_flash(value: float) -> void:
	for mesh in model.find_children("*", "MeshInstance3D", true, false):
		mesh.set_instance_shader_parameter("flash", value)


func _die(direction: Vector3, headshot: bool) -> void:
	dead = true
	attacking = false
	collision_layer = 0
	collision_mask = 1
	remove_from_group("zombies")
	died.emit(self, headshot)
	if headshot:
		head.visible = false
		var burst := preload("res://scenes/fx/blood.tscn").instantiate()
		get_parent().add_child(burst)
		burst.global_position = head.global_position
		burst.scale = Vector3.ONE * 1.4
	# Fall away from the shot.
	var away := Vector3(direction.x, 0, direction.z).normalized()
	var local := global_basis.inverse() * away
	var fall_x := 1.45 if local.z >= 0.0 else -1.45
	var tween := create_tween().set_parallel()
	tween.tween_property(model, "rotation:x", fall_x, 0.45).set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_IN)
	tween.tween_property(model, "position:y", 0.12, 0.45)
	tween.tween_property(arm_l, "rotation:x", 2.8, 0.4)
	tween.tween_property(arm_r, "rotation:x", 2.6, 0.4)
	tween.tween_property(leg_l, "rotation:x", 0.2, 0.4)
	tween.tween_property(leg_r, "rotation:x", -0.1, 0.4)
	tween.chain().tween_interval(4.0)
	tween.chain().tween_property(model, "position:y", -1.0, 1.5)
	tween.chain().tween_callback(queue_free)
