extends StaticBody3D
## A stone brazier. A Firebolt lights it; when every brazier with the same key is lit, the
## level opens that key (stones rise, a bridge forms).

signal lit_up

@export var key := ""
var lit := false

@onready var flame: Node3D = $Flame
@onready var light: OmniLight3D = $Flame/Light


func _ready() -> void:
	add_to_group("braziers")
	flame.visible = false
	for p in flame.get_children():
		if p is CPUParticles3D:
			p.emitting = false


func hit_by_spell(kind: String, _point: Vector3, _normal: Vector3) -> void:
	if kind == "fire" and not lit:
		ignite()


func ignite(silent := false) -> void:
	if lit:
		return
	lit = true
	flame.visible = true
	for p in flame.get_children():
		if p is CPUParticles3D:
			p.emitting = true
	var energy := light.light_energy
	light.light_energy = 0.0
	create_tween().tween_property(light, "light_energy", energy, 0.6)
	lit_up.emit()
	var level = get_tree().get_first_node_in_group("level")
	if level and not silent:
		level.brazier_lit(self)
