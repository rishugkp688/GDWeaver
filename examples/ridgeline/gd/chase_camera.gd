extends Camera3D
## Follows a car. Views: chase, far chase, bumper. Before the start it swings in from a crane shot.

const Car := preload("res://scripts/car.gd")

const VIEWS := [
	{"dist": 6.2, "height": 2.0, "look": 1.0, "fov": 68.0},
	{"dist": 9.0, "height": 3.1, "look": 0.8, "fov": 62.0},
	{"dist": 0.0, "height": 1.36, "look": 1.0, "fov": 76.0},
]

var target: Car = null
var view := 0
var intro := 0.0           # seconds left of the intro swing
var intro_length := 3.0
var shake := 0.0
var _vel := Vector3.ZERO
var _yaw_dir := Vector3.FORWARD


func _ready() -> void:
	current = true


func start_intro(seconds: float) -> void:
	intro = seconds
	intro_length = seconds


func cycle_view() -> void:
	view = (view + 1) % VIEWS.size()


func _physics_process(delta: float) -> void:
	if target == null:
		return
	var v: Dictionary = VIEWS[view]
	var fwd := target.global_basis.z
	fwd.y = 0.0
	fwd = fwd.normalized()
	# Follow the direction of travel when moving fast, so slides swing the camera less.
	var vel := target.linear_velocity
	vel.y = 0.0
	var dir := fwd
	if vel.length() > 8.0 and vel.normalized().dot(fwd) > 0.3:
		dir = fwd.lerp(vel.normalized(), 0.35).normalized()
	_yaw_dir = _yaw_dir.slerp(dir, 1.0 - exp(-delta * (7.0 if view < 2 else 30.0))).normalized()
	var car_pos := target.global_position
	var speed := absf(target.speed)
	var want: Vector3
	var look: Vector3
	if view == 2:
		want = car_pos + target.global_basis * Vector3(0, v.height, 0.3)
		look = want + target.global_basis.z * 12.0 - target.global_basis.y * 0.9
		global_position = want
	else:
		var dist: float = v.dist + speed * 0.025
		want = car_pos - _yaw_dir * dist + Vector3.UP * v.height
		look = car_pos + _yaw_dir * 3.0 + Vector3.UP * v.look
		if intro > 0.0:
			# Crane shot from high and ahead, easing into the chase position.
			var k := clampf(intro / intro_length, 0.0, 1.0)
			k = k * k * (3.0 - 2.0 * k)
			var crane := car_pos + _yaw_dir * 18.0 + target.global_basis.x * 9.0 + Vector3.UP * 7.0
			want = want.lerp(crane, k)
			look = look.lerp(car_pos + Vector3.UP * 0.5, k)
			intro -= delta
			global_position = want
		else:
			global_position = global_position.lerp(want, 1.0 - exp(-delta * 10.0))
	look_at(look, Vector3.UP)
	fov = lerpf(fov, v.fov + clampf(speed - 15.0, 0.0, 55.0) * 0.22, 1.0 - exp(-delta * 3.0))
	# A little shake at high speed and on hard landings.
	shake = maxf(shake - delta * 2.0, 0.0)
	var s := clampf((speed - 40.0) / 40.0, 0.0, 1.0) * 0.012 + shake * 0.05
	if s > 0.0:
		h_offset = randf_range(-s, s)
		v_offset = randf_range(-s, s)
