extends Node3D
## A bullet tracer: a thin glowing streak from the muzzle to the impact point.

@onready var streak: MeshInstance3D = $Streak


func setup(from: Vector3, to: Vector3) -> void:
	var d := from.distance_to(to)
	if d < 0.5:
		queue_free()
		return
	global_position = from
	var up := Vector3.UP if absf((to - from).normalized().dot(Vector3.UP)) < 0.99 else Vector3.FORWARD
	look_at(to, up)
	streak.scale = Vector3(1.0, 1.0, d)
	streak.position = Vector3(0, 0, -d * 0.5)
	var tween := create_tween()
	tween.tween_property(streak, "scale:x", 0.0, 0.07)
	tween.parallel().tween_property(streak, "scale:y", 0.0, 0.07)
	tween.tween_callback(queue_free)
