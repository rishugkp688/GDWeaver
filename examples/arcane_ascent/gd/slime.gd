extends CharacterBody3D
## A bouncy slime. It hops after the mage when it is near, but never strays far from home.
## Firebolt destroys it. Frost freezes it into an ice block (a platform) for a while.

signal died

const Flash := preload("res://scripts/flash.gd")
const POOF := preload("res://scenes/fx/poof.tscn")
const GRAVITY := 24.0

@export var home_radius := 4.0
@export var aggro := 10.0
@export var color := Color("#7ad65a")
@export var freeze_time := 6.0

var home := Vector3.ZERO
var hop_timer := 1.0
var frozen_t := 0.0
var dead := false
var squash := 0.0
var t := 0.0

@onready var model: Node3D = $Model
@onready var ice: Node3D = $Ice
@onready var hurt: Area3D = $Hurt


func _ready() -> void:
	add_to_group("enemies")
	home = global_position
	ice.visible = false
	hop_timer = randf_range(0.4, 1.4)
	t = randf() * TAU
	Flash.tint(model, color)


func is_frozen() -> bool:
	return frozen_t > 0.0


func _physics_process(delta: float) -> void:
	if dead:
		return
	if not is_on_floor():
		velocity.y -= GRAVITY * delta
	if frozen_t > 0.0:
		frozen_t -= delta
		velocity.x = 0.0
		velocity.z = 0.0
		if frozen_t <= 0.0:
			_thaw()
	elif is_on_floor():
		velocity.x = move_toward(velocity.x, 0.0, 30.0 * delta)
		velocity.z = move_toward(velocity.z, 0.0, 30.0 * delta)
		hop_timer -= delta
		if hop_timer <= 0.0:
			_hop()
	var was_air := not is_on_floor()
	move_and_slide()
	if was_air and is_on_floor():
		squash = 0.45
	if global_position.y < home.y - 30.0:
		queue_free()
		return
	if frozen_t <= 0.0:
		for b in hurt.get_overlapping_bodies():
			if b.has_method("take_damage"):
				b.take_damage(1, b.global_position - global_position)


func _hop() -> void:
	var p := get_tree().get_first_node_in_group("player") as Node3D
	var dir := Vector3.ZERO
	if p and p.global_position.distance_to(global_position) < aggro \
			and p.global_position.distance_to(home) < home_radius + 4.0:
		dir = p.global_position - global_position
	else:
		dir = home + Vector3(randf_range(-1, 1), 0, randf_range(-1, 1)) * home_radius * 0.7 - global_position
	dir.y = 0.0
	dir = dir.normalized()
	# Stay on the island: never hop out of the home circle.
	if (global_position + dir * 2.0 - home).length() > home_radius:
		dir = (home - global_position)
		dir.y = 0.0
		dir = dir.normalized()
	velocity = dir * 3.6 + Vector3.UP * 6.5
	hop_timer = randf_range(0.9, 1.6)
	squash = -0.4
	if dir.length() > 0.1:
		model.rotation.y = atan2(-dir.x, -dir.z)


func _process(delta: float) -> void:
	t += delta
	squash = move_toward(squash, 0.0, delta * 2.5)
	var wobble := sin(t * 9.0) * squash * 0.4 if frozen_t <= 0.0 else 0.0
	var s := 1.0 - squash + wobble
	model.scale = Vector3(1.0 / sqrt(maxf(s, 0.3)), s, 1.0 / sqrt(maxf(s, 0.3)))


func hit_by_spell(kind: String, _point: Vector3, _normal: Vector3) -> void:
	if dead:
		return
	if kind == "fire":
		_die()
	elif kind == "frost":
		frozen_t = freeze_time
		ice.visible = true
		ice.scale = Vector3.ONE * 0.6
		create_tween().tween_property(ice, "scale", Vector3.ONE, 0.18).set_trans(Tween.TRANS_BACK)
		Flash.tint(model, color.lerp(Color("#bfe9ff"), 0.7))
		Flash.pulse(model, 0.6)


func _thaw() -> void:
	ice.visible = false
	Flash.tint(model, color)
	Flash.pulse(model, 0.5)


func _die() -> void:
	dead = true
	var fx = POOF.instantiate()
	get_parent().add_child(fx)
	fx.global_position = global_position + Vector3(0, 0.5, 0)
	fx.tint(color)
	var level = get_tree().get_first_node_in_group("level")
	if level:
		level.enemy_defeated(self)
	died.emit()
	queue_free()
