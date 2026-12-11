extends AnimatableBody3D
## A floating platform that glides back and forth along `offset`, easing at each end.

@export var offset := Vector3(8, 0, 0)
@export var period := 6.0
@export var phase := 0.0

var home := Vector3.ZERO
var t := 0.0


func _ready() -> void:
	home = position
	t = phase * period


func _physics_process(delta: float) -> void:
	t += delta
	position = home + offset * (0.5 - 0.5 * cos(t / period * TAU))
