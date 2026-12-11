extends StaticBody3D
## A stone sentinel: its eye tracks the mage and lobs slow magic orbs when it has a clear
## line of sight. Three firebolts break it; frost seals its eye for a few seconds.

signal died

const Flash := preload("res://scripts/flash.gd")
const ORB := preload("res://scenes/spells/orb.tscn")
const POOF := preload("res://scenes/fx/poof.tscn")

@export var reach := 20.0
@export var interval := 2.6
@export var health := 3

var cooldown := 1.5
var frozen_t := 0.0
var dead := false

@onready var head: Node3D = $Head
@onready var eye: MeshInstance3D = $Head/Eye
@onready var muzzle: Marker3D = $Head/Muzzle
@onready var ice: Node3D = $Ice


func _ready() -> void:
	add_to_group("enemies")
	ice.visible = false
	cooldown = randf_range(1.0, interval)


func is_frozen() -> bool:
	return frozen_t > 0.0


func _physics_process(delta: float) -> void:
	if dead:
		return
	if frozen_t > 0.0:
		frozen_t -= delta
		if frozen_t <= 0.0:
			ice.visible = false
			eye.set_instance_shader_parameter("tint", Color.WHITE)
		return
	var p := get_tree().get_first_node_in_group("player") as Node3D
	if p == null:
		head.rotate_y(delta * 0.4)
		return
	var target := p.global_position + Vector3(0, 1.0, 0)
	var to := target - muzzle.global_position
	if to.length() > reach:
		head.rotate_y(delta * 0.4)
		cooldown = maxf(cooldown, 0.8)
		return
	var want := atan2(-to.x, -to.z) - global_rotation.y
	head.rotation.y = lerp_angle(head.rotation.y, want, 1.0 - exp(-5.0 * delta))
	cooldown -= delta
	var charge := clampf(1.0 - cooldown / 0.7, 0.0, 1.0)
	eye.set_instance_shader_parameter("flash", charge * 0.8)
	if cooldown <= 0.0:
		cooldown = interval
		if _can_see(target):
			var orb = ORB.instantiate()
			orb.direction = to.normalized()
			orb.shooter = self
			get_parent().add_child(orb)
			orb.global_position = muzzle.global_position


func _can_see(target: Vector3) -> bool:
	var q := PhysicsRayQueryParameters3D.create(muzzle.global_position, target, 1, [get_rid()])
	return get_world_3d().direct_space_state.intersect_ray(q).is_empty()


func hit_by_spell(kind: String, _point: Vector3, _normal: Vector3) -> void:
	if dead:
		return
	if kind == "fire":
		health -= 1
		Flash.pulse(self, 1.0, 0.3)
		if health <= 0:
			_die()
	elif kind == "frost":
		frozen_t = 4.0
		ice.visible = true
		eye.set_instance_shader_parameter("tint", Color(0.3, 0.5, 0.7))
		eye.set_instance_shader_parameter("flash", 0.0)


func _die() -> void:
	dead = true
	var fx = POOF.instantiate()
	get_parent().add_child(fx)
	fx.global_position = global_position + Vector3(0, 1.2, 0)
	fx.tint(Color("#a49ab8"))
	var level = get_tree().get_first_node_in_group("level")
	if level:
		level.enemy_defeated(self)
	died.emit()
	queue_free()
