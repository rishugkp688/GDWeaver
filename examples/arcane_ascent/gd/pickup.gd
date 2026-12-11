extends Area3D
## Collectables: gems, hearts, spell tomes and the Dawn Crystal at the summit.

const SPARKLE := preload("res://scenes/fx/sparkle.tscn")
const COLORS := {"gem": Color("#ff5fd2"), "heart": Color("#ff4d6a"), "tome_frost": Color("#7fdcff"),
	"tome_wind": Color("#9dffc2"), "crystal": Color("#ffe27a")}

@export var kind := "gem"
@export var spin := 1.8

var t := 0.0
var taken := false

@onready var model: Node3D = $Model


func _ready() -> void:
	t = randf() * TAU
	if kind == "gem":
		add_to_group("gems")
	body_entered.connect(_on_body)


func _process(delta: float) -> void:
	t += delta
	model.rotation.y += spin * delta
	model.position.y = sin(t * 2.2) * 0.15


func _on_body(b) -> void:
	if taken or not b.is_in_group("player"):
		return
	var level = get_tree().get_first_node_in_group("level")
	if level == null:
		return
	if kind == "heart" and b.hearts >= b.MAX_HEARTS:
		return
	taken = true
	var fx = SPARKLE.instantiate()
	get_parent().add_child(fx)
	fx.global_position = global_position + Vector3(0, 0.6, 0)
	fx.tint(COLORS.get(kind, Color.WHITE))
	level.collect(self)
	if kind == "crystal":
		return
	var tween := create_tween()
	tween.tween_property(model, "scale", Vector3.ONE * 0.01, 0.18).set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_IN)
	tween.tween_callback(queue_free)
