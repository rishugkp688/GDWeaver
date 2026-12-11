extends Node3D
## One-shot particle effect: starts every CPUParticles3D child, then frees itself.
## tint(color) recolours it before it starts.

@export var lifetime := 1.2


func _ready() -> void:
	# Deferred: whoever spawned this places it right after add_child, and particles live
	# in world space, so emitting now would start them at the origin.
	_start.call_deferred()
	get_tree().create_timer(lifetime).timeout.connect(queue_free)


func tint(c: Color) -> void:
	for child in get_children():
		if child is CPUParticles3D:
			child.color = c
		elif child is OmniLight3D:
			child.light_color = c


func _start() -> void:
	for child in get_children():
		if child is CPUParticles3D:
			child.restart()
		elif child is OmniLight3D:
			var l: OmniLight3D = child
			create_tween().tween_property(l, "light_energy", 0.0, lifetime * 0.6)
