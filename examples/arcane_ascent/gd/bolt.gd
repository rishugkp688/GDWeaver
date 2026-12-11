extends Node3D
## A spell projectile (Firebolt or Frost). It moves by ray casts, so fast bolts never pass
## through thin things, and calls hit_by_spell(kind, point, normal) on whatever it hits.

const MASK := 1 | 4 | 8  # world, enemies, water
const COLORS := {"fire": Color("#ff7a2a"), "frost": Color("#8fe3ff")}
const IMPACTS := {"fire": preload("res://scenes/fx/impact_fire.tscn"),
	"frost": preload("res://scenes/fx/impact_frost.tscn")}

@export var kind := "fire"
@export var speed := 34.0
var direction := Vector3.FORWARD
var shooter: CollisionObject3D = null
var life := 2.4

@onready var core: MeshInstance3D = $Core
@onready var light: OmniLight3D = $Light
@onready var trail: CPUParticles3D = $Trail


func _ready() -> void:
	var c: Color = COLORS[kind]
	core.set_instance_shader_parameter("tint", c)
	light.light_color = c
	trail.color = c
	if kind == "frost":
		speed = 28.0
		core.scale = Vector3(0.8, 0.8, 1.4)
	look_at(global_position + direction, Vector3.UP if absf(direction.y) < 0.99 else Vector3.RIGHT)


func _physics_process(delta: float) -> void:
	life -= delta
	if life <= 0.0:
		_end()
		return
	var from := global_position
	var to := from + direction * speed * delta
	var exclude: Array[RID] = []
	if is_instance_valid(shooter):
		exclude.append(shooter.get_rid())
	var q := PhysicsRayQueryParameters3D.create(from, to, MASK, exclude)
	var hit := get_world_3d().direct_space_state.intersect_ray(q)
	if hit:
		global_position = hit.position
		var col = hit.collider
		if col and col.has_method("hit_by_spell"):
			col.hit_by_spell(kind, hit.position, hit.normal)
		var fx := IMPACTS[kind].instantiate() as Node3D
		get_parent().add_child(fx)
		fx.global_position = hit.position + hit.normal * 0.1
		_end()
		return
	global_position = to
	core.rotate_object_local(Vector3.FORWARD, delta * 12.0)


func _end() -> void:
	set_physics_process(false)
	core.visible = false
	light.visible = false
	trail.emitting = false
	get_tree().create_timer(trail.lifetime + 0.1).timeout.connect(queue_free)
