extends VehicleBody3D
## A race car. `driver` is "player" (keyboard or gamepad), "ai" (follows the track's racing
## line) or "none" (parked, for the menu). VehicleBody3D drives towards +Z.
##
## The handling is arcade: engine force falls to zero at top speed, drag and downforce grow
## with speed, and a grip assist removes most sideways slide unless the handbrake is held.

signal lap_completed(car: VehicleBody3D, lap: int, lap_time: float)
signal finished_race(car: VehicleBody3D)

@export var driver := "ai"
@export var driver_name := "Driver"
@export var number := 1
@export var paint := Color(0.8, 0.1, 0.1)
@export var stripe := Color(0.95, 0.95, 0.95)
@export var stripe_width := 0.0
@export var pace := 0.95
@export var max_force := 5200.0
@export var top_speed := 74.0
@export var drag := 0.5
@export var downforce := 1.4
@export var brake_force := 34.0
@export var grip_assist := 2.4
@export var front_slip := 3.4
@export var rear_slip := 3.2
## Roll stabiliser (per kg of mass): a spring and damper about the forward axis.
@export var roll_stiffness := 30.0
@export var roll_damping := 8.0

const GEARS := [0.0, 13.0, 23.0, 33.0, 44.0, 56.0, 80.0]
const WHEELBASE := 2.76
const LATERAL_GRIP := 19.0

var track = null
var controls_enabled := false
var total_laps := 3
var race_time := 0.0

var throttle := 0.0
var braking := 0.0
var steer_input := 0.0
var handbrake := false
var speed := 0.0
var gear := 1
var rpm := 0.0
var grounded := true
var drifting := false
var wrong_way := false

var index := 0
var crossings := 0
var checkpoint := true
var last_cross := 0.0
var lap_times: Array[float] = []
var best_lap := 0.0
var finished := false
var finish_time := 0.0
var progress := 0.0
var position_in_race := 1

var lane := 0.0
var lane_target := 0.0
var stuck := 0.0
var flipped := 0.0
var respawn_cooldown := 0.0

@onready var wheels: Array[VehicleWheel3D] = [$WheelFL, $WheelFR, $WheelRL, $WheelRR]


func _ready() -> void:
	add_to_group("cars")
	apply_paint()
	for w in wheels:
		w.wheel_friction_slip = front_slip if w.use_as_steering else rear_slip
	if driver == "none":
		freeze = true
	if track != null:
		index = track.nearest(global_position)
		progress = track.progress_at(global_position, index)
	lane = randf_range(-1.5, 1.5)
	lane_target = lane


func apply_paint() -> void:
	for mesh in find_children("Paint*", "MeshInstance3D", true, false):
		mesh.set_instance_shader_parameter("paint", paint)
		mesh.set_instance_shader_parameter("stripe", stripe)
		mesh.set_instance_shader_parameter("stripe_width", stripe_width)
	for label in find_children("Number*", "Label3D", true, false):
		label.text = str(number)
		label.modulate = stripe if stripe_width > 0.0 else Color(0.97, 0.97, 0.97)
		label.outline_modulate = paint.darkened(0.6)


func _physics_process(delta: float) -> void:
	if driver == "none" or track == null:
		return
	var fwd := global_basis.z
	speed = linear_velocity.dot(fwd)
	grounded = false
	for w in wheels:
		if w.is_in_contact():
			grounded = true
	if driver == "ai" or Game.autopilot or finished:
		_drive_ai(delta)
	else:
		_drive_player()
	if not controls_enabled:
		throttle = 0.0
		braking = 1.0
		handbrake = false
	_apply_forces(delta)
	_stabilize()
	_track_progress()
	_recover(delta)
	_update_gauges()
	_update_effects()


func _drive_player() -> void:
	throttle = Input.get_action_strength("accelerate")
	braking = Input.get_action_strength("brake")
	steer_input = Input.get_axis("steer_right", "steer_left")
	handbrake = Input.is_action_pressed("handbrake")
	if Input.is_action_just_pressed("respawn") and controls_enabled:
		respawn()


func _drive_ai(delta: float) -> void:
	var n: int = track.count()
	var p := pace * (0.8 if finished else 1.0)
	# Keep out of the way of the car ahead: shift the lane sideways.
	lane_target = move_toward(lane_target, lane, delta * 0.6)
	for other in get_tree().get_nodes_in_group("cars"):
		if other == self:
			continue
		var rel := to_local(other.global_position)
		if rel.z > 1.0 and rel.z < 16.0 and absf(rel.x) < 2.6:
			# +x is to our left; the lane is measured to the right.
			lane_target = clampf(lane_target + (1.0 if rel.x > 0.0 else -1.0) * delta * 6.0, -4.5, 4.5)
	var look := int((8.0 + maxf(speed, 0.0) * 0.4) / track.step)
	var ti := index + maxi(look, 3)
	var side: float = clampf(track.lines[ti % n] + lane_target, -5.0, 5.0)
	var target: Vector3 = track.point(ti) + track.right(ti) * side
	var local := to_local(target)
	var ang := atan2(local.x, local.z)
	steer_input = clampf(ang * 2.4, -1.0, 1.0)
	var tv: float = track.speeds[(index + 2) % n] * p
	throttle = clampf((tv - speed) * 0.35 + 0.2, 0.0, 1.0) if speed < tv else 0.0
	braking = clampf((speed - tv) * 0.2, 0.0, 1.0) if speed > tv + 1.0 else 0.0
	handbrake = false


func _apply_forces(delta: float) -> void:
	var fwd := global_basis.z
	# Full lock is limited by speed to what the tyres can hold (about 1.9 g), so a keyboard
	# tap never spins the car; the handbrake is the way to rotate it harder.
	var v2 := maxf(speed * speed, 1.0)
	var max_steer := clampf(atan(WHEELBASE * LATERAL_GRIP / v2), 0.02, 0.55)
	if handbrake:
		max_steer = minf(max_steer * 1.6, 0.55)
	steering = move_toward(steering, steer_input * max_steer, delta * 2.8)
	if braking > 0.2 and speed < 1.5 and throttle < 0.1 and controls_enabled:
		engine_force = -max_force * 0.6 * braking
		brake = 0.0
	else:
		var x := clampf(speed / top_speed, 0.0, 1.0)
		engine_force = throttle * max_force * (1.0 - x * x)
		brake = braking * brake_force
	if handbrake:
		brake = maxf(brake, brake_force * 0.3)
	var v := linear_velocity
	apply_central_force(-v * v.length() * drag)
	if not grounded:
		return
	apply_central_force(-global_basis.y * downforce * speed * speed)
	# Grip assist: damp the sideways slide; the handbrake lets the rear go.
	var right := global_basis.x
	var lat := v.dot(right)
	var assist := grip_assist * (0.2 if handbrake else 1.0)
	apply_central_force(-right * lat * mass * assist)
	drifting = absf(lat) > 4.0 and absf(speed) > 8.0
	if braking > 0.0 and speed > 2.0:
		apply_central_force(-fwd * mass * 8.0 * braking)
	for w in wheels:
		if not w.use_as_steering:
			w.wheel_friction_slip = rear_slip * (0.45 if handbrake else 1.0)


func _stabilize() -> void:
	# An arcade anti-roll bar. A rigid box on four raycast wheels has nothing that resists roll,
	# so a barrier striking the body above the centre of mass tipped the car onto two wheels
	# (up to about 55 degrees in glancing hits at 70-110 km/h; about 17 at most with this).
	# It pulls the car back level and damps the roll rate. Upside down is left to _recover().
	var up := global_basis.y
	if up.y < 0.3:
		return
	var fwd := global_basis.z
	var roll := up.cross(Vector3.UP).dot(fwd)      # sin(roll angle), signed
	var rate := angular_velocity.dot(fwd)
	apply_torque(fwd * (roll * roll_stiffness - rate * roll_damping) * mass)


func _track_progress() -> void:
	var n: int = track.count()
	var i: int = track.nearest(global_position, index)
	var d := i - index
	if d < -n / 2:
		if checkpoint:
			_cross_line()
		checkpoint = false
	elif d > n / 2:
		crossings -= 1
		checkpoint = true
	index = i
	if index > n / 2 - 10 and index < n / 2 + 10:
		checkpoint = true
	progress = crossings * n + track.progress_at(global_position, index)
	wrong_way = speed > 3.0 and global_basis.z.dot(track.tangent(index)) < -0.4


func _cross_line() -> void:
	crossings += 1
	if crossings == 1:
		return  # leaving the grid: lap 1 is timed from the start signal
	if finished:
		return
	var lap := crossings - 1
	var t := race_time - last_cross
	last_cross = race_time
	lap_times.append(t)
	if best_lap == 0.0 or t < best_lap:
		best_lap = t
	lap_completed.emit(self, lap, t)
	if lap >= total_laps:
		finished = true
		finish_time = race_time
		finished_race.emit(self)


func _recover(delta: float) -> void:
	respawn_cooldown = maxf(respawn_cooldown - delta, 0.0)
	flipped = flipped + delta if global_basis.y.y < 0.3 else 0.0
	var trying := throttle > 0.4 and controls_enabled
	stuck = stuck + delta if trying and absf(speed) < 1.0 else 0.0
	var fell: bool = global_position.y < track.point(index).y - 10.0
	if fell or flipped > 2.0 or (stuck > 3.5 and driver == "ai") or (stuck > 3.5 and Game.autopilot):
		respawn()


func respawn() -> void:
	if respawn_cooldown > 0.0:
		return
	respawn_cooldown = 1.5
	var side := clampf(track.lateral(global_position, index), -4.0, 4.0)
	global_transform = track.transform_at(index - 2, side, 0.6)
	linear_velocity = track.tangent(index) * 8.0
	angular_velocity = Vector3.ZERO
	steering = 0.0
	flipped = 0.0
	stuck = 0.0
	print("RESPAWN ", driver_name)


func _update_gauges() -> void:
	var s := absf(speed)
	gear = 1
	while gear < GEARS.size() - 2 and s > GEARS[gear]:
		gear += 1
	var lo: float = GEARS[gear - 1] * 0.8 if gear > 1 else 0.0
	var hi: float = GEARS[gear]
	rpm = clampf(0.25 + 0.75 * (s - lo) / maxf(hi - lo, 1.0), 0.15, 1.0)
	if speed < -0.5:
		gear = -1


func _update_effects() -> void:
	var glow := 7.0 if braking > 0.05 and speed > 0.5 else 1.6
	for lamp in find_children("Tail*", "MeshInstance3D", true, false):
		lamp.set_instance_shader_parameter("energy", glow)
	var smoke := grounded and (drifting or (handbrake and absf(speed) > 6.0) or (throttle > 0.9 and speed < 6.0 and controls_enabled))
	$SmokeL.emitting = smoke
	$SmokeR.emitting = smoke


func freeze_for_menu() -> void:
	driver = "none"
	freeze = true
