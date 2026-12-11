extends Area3D
## A rune stone. Touching it makes it the respawn point. `spells` and `keys` are what the
## mage must already have here: starting a run at this checkpoint grants them.

const Flash := preload("res://scripts/flash.gd")

@export var index := 0
@export var spells := PackedStringArray()
@export var keys := PackedStringArray()

var active := false

@onready var spawn: Marker3D = $Spawn
@onready var rune: Node3D = $Rune
@onready var light: OmniLight3D = $Light


func _ready() -> void:
	add_to_group("checkpoints")
	set_active(false)
	body_entered.connect(func(b: Node3D) -> void:
		var level = get_tree().get_first_node_in_group("level")
		if b.is_in_group("player") and level:
			level.reach_checkpoint(self))


func set_active(on: bool) -> void:
	active = on
	Flash.tint(rune, Color.WHITE if on else Color(0.18, 0.2, 0.26))
	light.visible = on
	if on:
		Flash.pulse(rune, 1.0, 0.6)


func _process(delta: float) -> void:
	rune.rotate_y(delta * (1.6 if active else 0.3))
