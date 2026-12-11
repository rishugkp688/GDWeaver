extends Node3D
## A sentinel's slow magic orb. Hurts the mage on contact; breaks on scenery.

const MASK := 1 | 2  # world, player
const POP := preload("res://scenes/fx/impact_orb.tscn")

@export var speed := 9.0
var direction := Vector3.FORWARD
var shooter: CollisionObject3D = null
var life := 4.0


func _physics_process(delta: float) -> void:
	life -= delta
	if life <= 0.0:
		queue_free()
		return
	var from := global_position
	var to := from + direction * speed * delta
	var exclude: Array[RID] = []
	if is_instance_valid(shooter):
		exclude.append(shooter.get_rid())
	var q := PhysicsRayQueryParameters3D.create(from, to, MASK, exclude)
	q.hit_from_inside = true
	var hit := get_world_3d().direct_space_state.intersect_ray(q)
	if hit:
		var col = hit.collider
		if col and col.has_method("take_damage"):
			col.take_damage(1, direction)
		var fx := POP.instantiate() as Node3D
		get_parent().add_child(fx)
		fx.global_position = hit.position
		queue_free()
		return
	global_position = to
	rotate_y(delta * 5.0)


## A firebolt or frost bolt hitting an orb does nothing: orbs are not on the spell mask.
