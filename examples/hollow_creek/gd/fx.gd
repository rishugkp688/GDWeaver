extends Node3D
## One-shot particle effect: starts every CPUParticles3D child, then frees itself.

@export var lifetime := 1.2


func _ready() -> void:
	# Deferred: whoever spawned this places and orients it right after add_child, and
	# particles live in world space, so emitting now would start them at the origin.
	_start.call_deferred()
	get_tree().create_timer(lifetime).timeout.connect(queue_free)


func _start() -> void:
	for child in get_children():
		if child is CPUParticles3D:
			child.restart()
