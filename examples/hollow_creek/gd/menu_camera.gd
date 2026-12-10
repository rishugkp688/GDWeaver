extends Camera3D
## Slow orbit around the crossroads behind the main menu.

@export var center := Vector3(0, 1.5, 0)
@export var radius := 30.0
@export var height := 15.0
@export var speed := 0.035

var t := 0.9


func _process(delta: float) -> void:
	t += delta * speed
	position = center + Vector3(cos(t) * radius, height, sin(t) * radius)
	look_at(center + Vector3(sin(t) * 6.0, 0.0, -cos(t) * 6.0), Vector3.UP)
