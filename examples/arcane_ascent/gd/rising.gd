extends AnimatableBody3D
## A stone that waits below the clouds until its key opens, then rises into place.

@export var key := ""
@export var drop := 16.0
@export var delay := 0.0

var home := Vector3.ZERO


func _ready() -> void:
	home = position
	var level = get_tree().get_first_node_in_group("level")
	if key == "" or level == null:
		return  # the main menu shows the finished level
	position = home - Vector3(0, drop, 0)
	visible = false
	_collide(false)
	level.key_opened.connect(_on_key)


func _on_key(opened: String, instant: bool) -> void:
	if opened != key:
		return
	visible = true
	_collide(true)
	if instant:
		position = home
		return
	await get_tree().create_timer(delay).timeout
	var tween := create_tween()
	tween.tween_property(self, "position", home, 1.5).set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)


func _collide(on: bool) -> void:
	for c in get_children():
		if c is CollisionShape3D:
			c.set_deferred("disabled", not on)
