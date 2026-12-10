extends Area3D
## Ammo or a medkit dropped by a zombie. Bobs and spins, blinks before it expires, and is
## taken when the player touches it and can use it.

@export_enum("ammo", "health") var kind := "ammo"
@export var lifetime := 25.0

var t := 0.0
var check := 0.0

@onready var model: Node3D = $Model


func _process(delta: float) -> void:
	t += delta
	lifetime -= delta
	model.rotation.y += delta * 2.0
	model.position.y = 0.45 + sin(t * 3.0) * 0.1
	if lifetime < 5.0:
		model.visible = fmod(lifetime, 0.3) > 0.1
	if lifetime <= 0.0:
		queue_free()
		return
	check -= delta
	if check <= 0.0:
		check = 0.1
		for body in get_overlapping_bodies():
			if body.is_in_group("player") and not body.dead:
				_take(body)
				return


func _take(player: Node) -> void:
	var used: bool = player.add_ammo_pack() if kind == "ammo" else player.heal(40.0)
	if used:
		print("PICKUP ", kind)
		Game.score_popup.emit("+AMMO" if kind == "ammo" else "+40 HEALTH", 0)
		queue_free()
