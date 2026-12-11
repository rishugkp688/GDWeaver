extends AnimatableBody3D
## A cracked stone: it shakes when stood on, falls away, and grows back a few seconds later.

@export var shake_time := 0.6
@export var respawn_time := 3.0

enum { IDLE, SHAKING, GONE }
var state := IDLE
var timer := 0.0
var home := Vector3.ZERO

@onready var mesh: Node3D = $Mesh


func _ready() -> void:
	home = position


func stepped_on(_who: Node) -> void:
	if state == IDLE:
		state = SHAKING
		timer = shake_time


func _process(delta: float) -> void:
	match state:
		SHAKING:
			timer -= delta
			mesh.position = Vector3(randf_range(-0.06, 0.06), 0, randf_range(-0.06, 0.06))
			if timer <= 0.0:
				_fall()
		GONE:
			timer -= delta
			if timer <= 0.0:
				_restore()


func _fall() -> void:
	state = GONE
	timer = respawn_time
	mesh.position = Vector3.ZERO
	_collide(false)
	var tween := create_tween()
	tween.tween_property(self, "position", home - Vector3(0, 14, 0), 1.2).set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_IN)
	tween.tween_callback(func() -> void: visible = false)


func _restore() -> void:
	state = IDLE
	position = home
	visible = true
	mesh.scale = Vector3.ONE * 0.1
	_collide(true)
	create_tween().tween_property(mesh, "scale", Vector3.ONE, 0.35).set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)


func _collide(on: bool) -> void:
	for c in get_children():
		if c is CollisionShape3D:
			c.set_deferred("disabled", not on)
