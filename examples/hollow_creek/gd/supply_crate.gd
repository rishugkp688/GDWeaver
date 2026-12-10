extends StaticBody3D
## One full resupply per wave: refills every magazine and tops up reserves. Restocked by
## the director after each cleared wave; its light shows whether it is stocked.

var stocked := true

@onready var light: OmniLight3D = $Light
@onready var lamp: MeshInstance3D = $Lamp


func _ready() -> void:
	add_to_group("supply_crate")
	_update()


func available() -> bool:
	return stocked


func get_prompt() -> String:
	return "[E]  RESUPPLY AMMO" if stocked else "SUPPLY CRATE EMPTY  ·  restocks after this wave"


func interact(player: Node) -> void:
	if not stocked:
		return
	stocked = false
	player.resupply()
	print("RESUPPLIED")
	Game.score_popup.emit("AMMO RESUPPLIED", 0)
	_update()


func restock() -> void:
	stocked = true
	_update()


func _update() -> void:
	var c := Color("#5dff8a") if stocked else Color("#ff4a3a")
	light.light_color = c
	light.light_energy = 1.6 if stocked else 0.7
	lamp.set_instance_shader_parameter("tint", c * 1.0)
