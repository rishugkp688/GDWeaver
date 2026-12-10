extends Node3D
## Native gameplay script attached by the SDK. Rotates and reports once.

signal spun(angle: float)

@export var speed: float = 1.0

var _frames := 0


func _process(delta: float) -> void:
	rotate_y(speed * delta)
	_frames += 1
	if _frames == 30:
		print("PLAYER_ROTATION ", rotation.y)
		spun.emit(rotation.y)
