extends CharacterBody3D
## The mage: third-person movement with coyote time, jump buffering, variable jump height,
## a double jump, the Wind Dash, Firebolt and Frost casting from the staff, mana, hearts,
## knockback and a procedurally animated low-poly body. With Game.autopilot the Autopilot
## node fills the ai_* fields instead of the keyboard and mouse.

signal hearts_changed(current: int, maximum: int)
signal mana_changed(current: float, maximum: float)
signal cast(kind: String)
signal dashed
signal jumped(double: bool)
signal landed(impact: float)
signal damaged

const RUN_SPEED := 7.5
const GROUND_ACCEL := 60.0
const AIR_ACCEL := 32.0
const GRAVITY := 28.0
const FALL_MULT := 1.3
const MAX_FALL := 32.0
const JUMP_VELOCITY := 10.5
const DOUBLE_JUMP_VELOCITY := 9.5
const COYOTE := 0.12
const JUMP_BUFFER := 0.14
const DASH_SPEED := 20.0
const DASH_TIME := 0.18
const MAX_HEARTS := 4
const MAX_MANA := 100.0
const MANA_REGEN := 24.0
const KILL_Y := -40.0
const AIM_MASK := 1 | 4 | 8  # world, enemies, water

const SPELLS := {
	"fire": {"mana": 12.0, "cooldown": 0.26, "color": Color("#ff7a2a")},
	"frost": {"mana": 20.0, "cooldown": 0.45, "color": Color("#7fdcff")},
	"wind": {"mana": 25.0, "cooldown": 0.35, "color": Color("#b7ffcf")},
}
const BOLT := preload("res://scenes/spells/bolt.tscn")
const PUFF := preload("res://scenes/fx/puff.tscn")

var hearts := MAX_HEARTS
var mana := MAX_MANA
var since_cast := 99.0
var cooldown := 0.0
var coyote := 0.0
var jump_buffer := 0.0
var air_jumps := 1
var air_dashes := 1
var jumping := false
var dash_left := 0.0
var dash_dir := Vector3.ZERO
var invulnerable := 0.0
var stun := 0.0             # after a hit: momentum carries, control is weak
var updrafts: Array[Area3D] = []
var frozen := false           # no control: respawning, victory
var face_dir := Vector3.FORWARD
var face_lock := 0.0
var was_on_floor := true
var last_fall_speed := 0.0
var anim_t := 0.0
var cast_anim := 0.0
var squash := 0.0
var orb_kind := "fire"

# Camera.
var yaw := 0.0
var pitch := -0.32

# Filled by the Autopilot node when Game.autopilot is on.
var ai_move := Vector3.ZERO
var ai_jump := false
var ai_jump_held := false
var ai_dash := false
var ai_cast := ""
var ai_aim := Vector3.ZERO

@onready var level = get_tree().get_first_node_in_group("level")
@onready var model: Node3D = $Model
@onready var body: Node3D = $Model/Body
@onready var hat: Node3D = $Model/Body/Hat
@onready var staff: Node3D = $Model/Body/Staff
@onready var orb: MeshInstance3D = $Model/Body/Staff/Orb
@onready var orb_light: OmniLight3D = $Model/Body/Staff/OrbLight
@onready var rig: Node3D = $CameraRig
@onready var pitch_node: Node3D = $CameraRig/Pitch
@onready var arm: SpringArm3D = $CameraRig/Pitch/Arm
@onready var camera: Camera3D = $CameraRig/Pitch/Arm/Camera
@onready var shadow: Node3D = $BlobShadow
@onready var floor_ray: RayCast3D = $FloorRay


func _ready() -> void:
	add_to_group("player")
	rig.top_level = true
	shadow.top_level = true
	yaw = rotation.y
	rotation = Vector3.ZERO
	face_dir = Vector3.FORWARD.rotated(Vector3.UP, yaw)
	camera.fov = Game.fov
	Game.settings_changed.connect(func() -> void: camera.fov = Game.fov)
	arm.add_excluded_object(get_rid())
	rig.global_position = global_position + Vector3(0, 1.4, 0)
	_set_orb("fire")
	hearts_changed.emit(hearts, MAX_HEARTS)
	mana_changed.emit(mana, MAX_MANA)


func has_spell(kind: String) -> bool:
	return level == null or level.has_spell(kind)


func _unhandled_input(event: InputEvent) -> void:
	if Game.autopilot:
		return
	if event is InputEventMouseMotion and Input.mouse_mode == Input.MOUSE_MODE_CAPTURED:
		var sens := Game.mouse_sensitivity * 0.006
		yaw -= event.relative.x * sens
		pitch -= event.relative.y * sens * (-1.0 if Game.invert_y else 1.0)
		pitch = clampf(pitch, -1.25, 0.55)


# --- per-frame -----------------------------------------------------------------------------

func _physics_process(delta: float) -> void:
	_timers(delta)
	var input := _move_input()
	if frozen:
		input = Vector3.ZERO

	var on_floor := is_on_floor()
	if on_floor:
		coyote = COYOTE
		air_jumps = 1
		air_dashes = 1
		jumping = false
	if not updrafts.is_empty():
		air_jumps = 1
		air_dashes = 1

	# Jumps: buffered presses, coyote time, a double jump, and a short hop when released early.
	if not frozen and _jump_pressed():
		jump_buffer = JUMP_BUFFER
	if jump_buffer > 0.0 and dash_left <= 0.0:
		if coyote > 0.0:
			_jump(JUMP_VELOCITY, false)
		elif air_jumps > 0:
			air_jumps -= 1
			_jump(DOUBLE_JUMP_VELOCITY, true)
	if jumping and velocity.y > 0.0 and not _jump_held():
		velocity.y *= 0.5
		jumping = false

	# Wind Dash.
	if not frozen and _dash_pressed() and dash_left <= 0.0 and air_dashes > 0 and has_spell("wind") \
			and cooldown <= 0.0 and _spend("wind"):
		if not on_floor:
			air_dashes -= 1
		dash_dir = input if input.length() > 0.1 else face_dir
		dash_dir = Vector3(dash_dir.x, 0, dash_dir.z).normalized()
		dash_left = DASH_TIME
		face_dir = dash_dir
		_spawn_puff(global_position + Vector3(0, 0.8, 0), Color("#d8fff0"))
		dashed.emit()
		cast.emit("wind")

	# Velocity.
	if dash_left > 0.0:
		velocity = dash_dir * DASH_SPEED
		velocity.y = 0.6
	else:
		var target := input * RUN_SPEED
		var accel := (GROUND_ACCEL if on_floor else AIR_ACCEL) * (0.12 if stun > 0.0 else 1.0)
		var horiz := Vector3(velocity.x, 0, velocity.z).move_toward(target, accel * delta)
		velocity.x = horiz.x
		velocity.z = horiz.z
		if not updrafts.is_empty():
			var top := -INF
			for u in updrafts:
				top = maxf(top, u.global_position.y + float(u.get("lift_top")))
			var want := 12.0 if global_position.y < top else 1.0
			velocity.y = move_toward(velocity.y, want, 55.0 * delta)
		elif not on_floor:
			var g := GRAVITY * (FALL_MULT if velocity.y < 0.0 else 1.0)
			velocity.y = maxf(velocity.y - g * delta, -MAX_FALL)
	if velocity.y < 0.0:
		last_fall_speed = -velocity.y
	move_and_slide()

	# Landing, platforms that react to being stood on (crumbling stones).
	var now_on_floor := is_on_floor()
	if now_on_floor and not was_on_floor:
		squash = clampf(last_fall_speed / 18.0, 0.15, 0.6)
		landed.emit(last_fall_speed)
	was_on_floor = now_on_floor
	if now_on_floor:
		for i in get_slide_collision_count():
			var hit := get_slide_collision(i)
			var col := hit.get_collider()
			if col and col.has_method("stepped_on") and hit.get_normal().y > 0.6:
				col.stepped_on(self)

	# Facing.
	var hv := Vector3(velocity.x, 0, velocity.z)
	if face_lock <= 0.0 and hv.length() > 0.5 and input.length() > 0.1:
		face_dir = hv.normalized()

	# Spells.
	if not frozen and cooldown <= 0.0:
		var want := _cast_pressed()
		if want != "" and has_spell(want) and _spend(want):
			_cast(want)

	if global_position.y < KILL_Y and level and not frozen:
		level.player_fell("void")


func _process(delta: float) -> void:
	_camera(delta)
	_animate(delta)
	_shadow()


func _timers(delta: float) -> void:
	coyote -= delta
	jump_buffer -= delta
	cooldown -= delta
	dash_left -= delta
	face_lock -= delta
	invulnerable -= delta
	stun -= delta
	since_cast += delta
	if since_cast > 0.45 and mana < MAX_MANA:
		mana = minf(MAX_MANA, mana + MANA_REGEN * delta)
		mana_changed.emit(mana, MAX_MANA)


func _jump(v: float, double: bool) -> void:
	velocity.y = v
	jump_buffer = 0.0
	coyote = 0.0
	jumping = true
	squash = -0.35
	if double:
		_spawn_puff(global_position + Vector3(0, 0.1, 0), Color("#cfe8ff"))
	jumped.emit(double)


# --- input (keyboard/mouse/gamepad, or the autopilot) -------------------------------------

func _move_input() -> Vector3:
	if Game.autopilot:
		var m := Vector3(ai_move.x, 0, ai_move.z)
		return m.limit_length(1.0)
	var v := Input.get_vector("move_left", "move_right", "move_forward", "move_back")
	var basis_yaw := Basis(Vector3.UP, yaw)
	var dir := basis_yaw * Vector3(v.x, 0, v.y)
	return dir.limit_length(1.0)


func _jump_pressed() -> bool:
	if Game.autopilot:
		var j := ai_jump
		ai_jump = false
		return j
	return Input.is_action_just_pressed("jump")


func _jump_held() -> bool:
	return ai_jump_held if Game.autopilot else Input.is_action_pressed("jump")


func _dash_pressed() -> bool:
	if Game.autopilot:
		var d := ai_dash
		ai_dash = false
		return d
	return Input.is_action_just_pressed("dash")


func _cast_pressed() -> String:
	if Game.autopilot:
		var k := ai_cast
		ai_cast = ""
		return k
	if Input.is_action_pressed("cast_fire"):
		return "fire"
	if Input.is_action_pressed("cast_frost"):
		return "frost"
	return ""


# --- spells -----------------------------------------------------------------------------------

func _spend(kind: String) -> bool:
	var cost: float = SPELLS[kind].mana
	if mana < cost:
		return false
	mana -= cost
	since_cast = 0.0
	cooldown = SPELLS[kind].cooldown
	mana_changed.emit(mana, MAX_MANA)
	return true


## Where the crosshair points: a ray from the camera through the screen centre.
func aim_point() -> Vector3:
	if Game.autopilot:
		return ai_aim
	var from := camera.global_position
	var fwd := -camera.global_basis.z
	# Start past the mage, so nothing between the camera and the mage blocks the ray.
	var skip := maxf(0.0, (global_position + Vector3(0, 1.2, 0) - from).dot(fwd))
	var q := PhysicsRayQueryParameters3D.create(from + fwd * skip, from + fwd * 80.0, AIM_MASK, [get_rid()])
	var hit := get_world_3d().direct_space_state.intersect_ray(q)
	return hit.position if hit else from + fwd * 80.0


func _cast(kind: String) -> void:
	_set_orb(kind)
	var origin := orb.global_position
	var target := aim_point()
	var dir := (target - origin).normalized()
	if dir.length() < 0.5:
		dir = face_dir
	face_dir = Vector3(dir.x, 0, dir.z).normalized()
	face_lock = 0.35
	model.rotation.y = atan2(-face_dir.x, -face_dir.z)
	var bolt = BOLT.instantiate()
	bolt.kind = kind
	bolt.direction = dir
	bolt.shooter = self
	get_parent().add_child(bolt)
	bolt.global_position = origin
	cast_anim = 1.0
	cast.emit(kind)


func _set_orb(kind: String) -> void:
	orb_kind = kind
	var c: Color = SPELLS[kind].color
	orb.set_instance_shader_parameter("tint", c)
	orb_light.light_color = c


# --- health -----------------------------------------------------------------------------------

func take_damage(amount: int, from_dir: Vector3 = Vector3.ZERO) -> void:
	if invulnerable > 0.0 or frozen:
		return
	if not Game.god_mode:
		hearts = maxi(0, hearts - amount)
		var push := Vector3(from_dir.x, 0, from_dir.z).normalized() * 8.0
		velocity = Vector3(push.x, 6.0, push.z)
		stun = 0.35
	invulnerable = 1.2
	hearts_changed.emit(hearts, MAX_HEARTS)
	damaged.emit()
	if hearts <= 0 and level:
		level.player_fell("hearts")


func heal(amount: int) -> void:
	hearts = mini(MAX_HEARTS, hearts + amount)
	hearts_changed.emit(hearts, MAX_HEARTS)


func respawn(xform: Transform3D, full_health: bool) -> void:
	global_transform = Transform3D(Basis(), xform.origin)
	yaw = xform.basis.get_euler().y
	face_dir = Vector3.FORWARD.rotated(Vector3.UP, yaw)
	model.rotation.y = yaw
	velocity = Vector3.ZERO
	stun = 0.0
	dash_left = 0.0
	updrafts.clear()
	invulnerable = 1.5
	if full_health:
		hearts = MAX_HEARTS
	mana = MAX_MANA
	hearts_changed.emit(hearts, MAX_HEARTS)
	mana_changed.emit(mana, MAX_MANA)
	rig.global_position = global_position + Vector3(0, 1.4, 0)


func enter_updraft(area: Area3D) -> void:
	if area not in updrafts:
		updrafts.append(area)


func exit_updraft(area: Area3D) -> void:
	updrafts.erase(area)


# --- camera, animation, shadow ----------------------------------------------------------------

func _camera(delta: float) -> void:
	if not Game.autopilot:
		var look := Input.get_vector("look_left", "look_right", "look_up", "look_down")
		yaw -= look.x * 2.6 * delta
		pitch = clampf(pitch - look.y * 1.8 * delta * (-1.0 if Game.invert_y else 1.0), -1.25, 0.55)
	elif not frozen:
		# The autopilot's camera swings behind the direction of travel (for captures).
		var hv := Vector3(velocity.x, 0, velocity.z)
		if hv.length() > 1.0:
			var want := atan2(-hv.x, -hv.z)
			yaw = lerp_angle(yaw, want, 1.0 - exp(-1.6 * delta))
		pitch = lerpf(pitch, -0.38, 1.0 - exp(-2.0 * delta))
	var target := global_position + Vector3(0, 1.4, 0)
	rig.global_position = rig.global_position.lerp(target, 1.0 - exp(-14.0 * delta))
	rig.rotation = Vector3(0, yaw, 0)
	pitch_node.rotation = Vector3(pitch, 0, 0)


func _animate(delta: float) -> void:
	var hv := Vector3(velocity.x, 0, velocity.z)
	var speed := hv.length()
	var want := atan2(-face_dir.x, -face_dir.z)
	model.rotation.y = lerp_angle(model.rotation.y, want, 1.0 - exp(-14.0 * delta))
	anim_t += delta * (2.0 + speed * 1.6)
	var on_floor := is_on_floor()
	var bob := sin(anim_t * 2.0) * 0.05 * minf(speed / RUN_SPEED, 1.0) if on_floor else 0.0
	squash = move_toward(squash, 0.0, delta * 3.0)
	var s := 1.0 - squash
	body.scale = Vector3(1.0 / sqrt(maxf(s, 0.3)), s, 1.0 / sqrt(maxf(s, 0.3)))
	body.position.y = bob
	# Lean into the run; in the air, lean back when rising and forward when falling.
	var lean := -minf(speed / RUN_SPEED, 1.0) * 0.16
	if not on_floor:
		lean = clampf(velocity.y * 0.02, -0.2, 0.25)
	if dash_left > 0.0:
		lean = -0.55
	body.rotation.x = lerpf(body.rotation.x, lean, 1.0 - exp(-10.0 * delta))
	hat.rotation.x = lerpf(hat.rotation.x, -lean * 1.4 + sin(anim_t) * 0.05, 1.0 - exp(-8.0 * delta))
	cast_anim = move_toward(cast_anim, 0.0, delta * 4.0)
	staff.rotation.x = -cast_anim * 1.2 + sin(anim_t) * 0.08 * minf(speed / RUN_SPEED, 1.0)
	# Blink while invulnerable.
	model.visible = invulnerable <= 0.0 or int(invulnerable * 14.0) % 2 == 0 or frozen
	orb_light.light_energy = 1.4 + cast_anim * 3.0


func _shadow() -> void:
	floor_ray.force_raycast_update()
	if floor_ray.is_colliding():
		var p := floor_ray.get_collision_point()
		var h := global_position.y - p.y
		shadow.visible = true
		shadow.global_position = p + Vector3(0, 0.03, 0)
		var s := clampf(1.0 - h / 14.0, 0.35, 1.0)
		shadow.scale = Vector3(s, 1, s)
	else:
		shadow.visible = false


func _spawn_puff(at: Vector3, color: Color) -> void:
	var p = PUFF.instantiate()
	get_parent().add_child(p)
	p.global_position = at
	p.tint(color)
