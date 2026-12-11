extends Camera3D
## Orbits the summit when the level is complete.

@export var center := Vector3.ZERO
@export var radius := 11.0
@export var height := 4.0
var t := 0.0


func _ready() -> void:
	set_process(false)


func _process(delta: float) -> void:
	t += delta * 0.3
	position = center + Vector3(sin(t) * radius, height, cos(t) * radius)
	look_at(center, Vector3.UP)
