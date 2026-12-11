extends StaticBody3D
## The sky lake's surface. Only spells collide with it (layer 4): Frost freezes an ice floe
## where it lands. The Splash area below the surface sends the mage back to a checkpoint.

const FLOE := preload("res://scenes/spells/ice_floe.tscn")

@export var max_floes := 5

@onready var splash: Area3D = $Splash


func _ready() -> void:
	splash.body_entered.connect(func(b: Node3D) -> void:
		var level = get_tree().get_first_node_in_group("level")
		if b.is_in_group("player") and level:
			level.player_fell("water"))


func hit_by_spell(kind: String, point: Vector3, _normal: Vector3) -> void:
	if kind != "frost":
		return
	var at := Vector3(point.x, global_position.y, point.z)
	var floes: Array = get_tree().get_nodes_in_group("floes")
	for f in floes:
		if (f as Node3D).global_position.distance_to(at) < 1.8:
			f.refresh()
			return
	if floes.size() >= max_floes:
		floes[0].melt()
	var floe := FLOE.instantiate() as Node3D
	get_parent().add_child(floe)
	floe.global_position = at
	floe.rotation.y = randf() * TAU
