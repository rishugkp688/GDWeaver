extends Camera3D
## Slow orbit around the showcase car.

@export var center := Vector3.ZERO
@export var radius := 7.5
@export var height := 1.7
@export var speed := 0.12

var angle := 2.2


func _process(delta: float) -> void:
	angle += delta * speed
	var bob := sin(angle * 1.7) * 0.25
	position = center + Vector3(cos(angle) * radius, height + bob, sin(angle) * radius)
	look_at(center + Vector3(0, 0.55, 0), Vector3.UP)
