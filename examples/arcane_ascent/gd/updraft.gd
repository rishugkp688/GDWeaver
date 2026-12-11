extends Area3D
## A column of rising wind. While inside, the mage is carried up to `lift_top` metres
## above the vent and floats there; double jump and dash refresh.

@export var lift_top := 14.0


func _ready() -> void:
	body_entered.connect(func(b) -> void:
		if b.has_method("enter_updraft"):
			b.enter_updraft(self))
	body_exited.connect(func(b) -> void:
		if b.has_method("exit_updraft"):
			b.exit_updraft(self))
