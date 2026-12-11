extends StaticBody3D
## A raft of ice frozen on the lake. It lasts a few seconds, cracks, then melts away.

@export var lifetime := 9.0

var left := 0.0
var melting := false

@onready var mesh: Node3D = $Mesh


func _ready() -> void:
	add_to_group("floes")
	left = lifetime
	mesh.scale = Vector3(0.2, 0.2, 0.2)
	create_tween().tween_property(mesh, "scale", Vector3.ONE, 0.22).set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)


func refresh() -> void:
	if not melting:
		left = lifetime


func _process(delta: float) -> void:
	if melting:
		return
	left -= delta
	if left < 1.8:
		var blink := 0.5 + 0.5 * sin(left * 18.0)
		for m in mesh.find_children("*", "MeshInstance3D", true, false):
			(m as MeshInstance3D).set_instance_shader_parameter("flash", blink * 0.5)
	if left <= 0.0:
		melt()


func melt() -> void:
	if melting:
		return
	melting = true
	remove_from_group("floes")
	for c in get_children():
		if c is CollisionShape3D:
			c.set_deferred("disabled", true)
	var tween := create_tween()
	tween.tween_property(mesh, "scale", Vector3(0.6, 0.05, 0.6), 0.5)
	tween.parallel().tween_property(mesh, "position:y", -0.3, 0.5)
	tween.tween_callback(queue_free)
