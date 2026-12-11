extends Camera3D
## Slow drift past the sky isles behind the main menu.

@export var center := Vector3(0, 6, -60)
@export var radius := 70.0
@export var height := 22.0
@export var speed := 0.03

var t := 0.6


func _process(delta: float) -> void:
	t += delta * speed
	position = center + Vector3(cos(t) * radius, height + sin(t * 2.0) * 4.0, sin(t) * radius * 1.2)
	look_at(center + Vector3(0, -4, 0), Vector3.UP)
